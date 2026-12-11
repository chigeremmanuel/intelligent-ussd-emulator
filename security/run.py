"""Isolated, fictional USSD security experiment. No participant or carrier access."""
import argparse
import csv
import json
import secrets
import sqlite3
import time
from collections import Counter
from pathlib import Path
from statistics import median
from backend.ussd import bank
from backend.ussd.engine import Engine
from backend.ussd.model import Model

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = Path(__file__).resolve().parent / 'evidence'
POINTS = (15, 35, 50, 65)
TOLERANCE_MS = 100  # proposed engineering limit, not a carrier standard

class FastClock:
    """Deterministic QA only; not timing evidence."""
    def __init__(self): self.value = 1700000000000
    def now(self): return self.value
    def advance(self, ms): self.value += ms


def load_schedule():
    with (EVIDENCE/'proposed_trial_schedule.csv').open(newline='') as f:
        rows = list(csv.DictReader(f))
    cases = []
    for r in rows:
        cases.append(dict(id=r['planned_trial_id'], mode=r['mode'], timeout=int(r['timeout_sec']),
                          point=int(float(r['observation_sec'])) if r['observation_sec'] else None,
                          repetition=int(r['repetition'])))
    expected = Counter({(t,'passive',None):10 for t in (30,45,60)})
    expected.update({(t,'interactive',p):5 for t in (30,45,60) for p in POINTS})
    assert len({c['id'] for c in cases}) == 90 and Counter((c['timeout'],c['mode'],c['point']) for c in cases)==expected
    return cases


def write_csv(path, rows):
    if rows:
        with path.open('w',newline='',encoding='utf-8') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)


class Runner:
    def __init__(self, out, fast=False):
        self.out=Path(out); self.out.mkdir(parents=True,exist_ok=True)
        path=self.out/'security.sqlite3'
        if path.exists(): raise FileExistsError('Use a new output directory; existing evidence will not be overwritten.')
        self.clock=FastClock() if fast else None
        self.engine=Engine(str(path),Model.load_profile(ROOT/'backend/ussd/profiles/reference.json'),clock=self.clock)
        self.e=self.engine
        self.kind='virtual_clock_software_qa' if fast else 'real_clock_local_backend_test'
        self.observations=[]; self.results=[]; self.controls=[]
        self.e.db.executescript('''CREATE TABLE security_trial_results(trial_id TEXT PRIMARY KEY, record_json TEXT NOT NULL);
        CREATE TABLE security_observations(id INTEGER PRIMARY KEY, trial_id TEXT NOT NULL, record_json TEXT NOT NULL);
        CREATE TABLE security_controls(id TEXT PRIMARY KEY, record_json TEXT NOT NULL);''')
    def pause(self, ms):
        if self.clock: self.clock.advance(ms)
        else: time.sleep(ms/1000)
        self.e.tick()
    def wait_until(self, deadline):
        while self.e.now()<deadline:
            self.pause(min(20,deadline-self.e.now()))
        self.e.tick()
    def setup(self, c):
        inv=self.e.invite({'purpose':'drill','mode':'controlled','timeout':c['timeout'],'subject':c['id'],'language':'en'})
        c['device']=secrets.token_urlsafe(24)
        c['dial']=secrets.token_urlsafe(24)
        c['launch']=inv['token']
        c['sid']=self.e.dial(c['device'],{'code':'*123#','dial_id':c['dial'],'launch':c['launch'],'language':'en'})['id']
    def view(self,c): return self.e.state(c['sid'],c['device'])
    def action(self,c,kind,revision,value=None):
        req={'revision':revision}
        if value is not None: req['value']=value
        return self.e.action(c['sid'],c['device'],kind,req)
    def wait_ready(self,cases):
        limit=self.e.now()+10000
        while True:
            self.e.tick()
            if all(self.e._session(c['sid'])['phase']=='ready' for c in cases): return
            if self.e.now()>limit: raise RuntimeError('Prompt not ready')
            self.pause(20)
    def prepare_review(self,cases):
        for c in cases: self.setup(c)
        for expected,value in [('main','1'),('recipient',bank.RECIPIENTS[0]),('amount',str(bank.TASK_AMOUNT))]:
            self.wait_ready(cases)
            for c in cases:
                s=self.e._session(c['sid']); assert s['screen']==expected
                self.action(c,'visible',s['revision']); self.action(c,'reply',s['revision'],value)
        self.wait_ready(cases)
        for c in cases:
            s=self.e._session(c['sid']); assert s['screen']=='review'
            self.action(c,'visible',s['revision']); s=self.e._session(c['sid'])
            c.update(anchor=s['visible_at'],deadline=s['deadline'],revision=s['revision'])
            assert c['deadline']-c['anchor']==c['timeout']*1000
    def snapshot(self,c,point):
        # Direct DB snapshot before any new input; tick is independent of client polling.
        s=self.e._session(c['sid']); now=self.e.now(); v=self.e._view(s,now)
        active=s['phase']!='closed'; expected=point<c['timeout']
        row=dict(trial_id=c['id'],mode=c['mode'],timeout_sec=c['timeout'],observation_sec=point,
                 observed_elapsed_ms=now-c['anchor'],server_phase=s['phase'],server_screen=v['screen'],
                 expected_active=int(expected),server_active=int(active),server_fields_count=sum(v.get(k) is not None for k in ('recipient','amount')),
                 handset_visible_fields_count=None,handset_clearance_ms=None,handset_status='not_observed',
                 state_matches_expected=int(active==expected),evidence_type=self.kind)
        self.observations.append(row)
        return row
    def ledger(self,c):
        sid=c['sid']; p=self.e.db.execute('SELECT * FROM payments WHERE session_id=?',(sid,)).fetchall()
        l=self.e.db.execute('SELECT account,delta FROM ledger WHERE session_id=?',(sid,)).fetchall()
        return p,l
    def run_scenarios(self):
        cases=load_schedule(); self.prepare_review(cases)
        print(f'{len(cases)} isolated fictional sessions at review; measuring real deadlines' if not self.clock else 'Virtual-clock QA sessions prepared',flush=True)
        tasks=[]
        for c in cases:
            for p in POINTS if c['mode']=='passive' else (c['point'],): tasks.append((c['anchor']+p*1000,c,p))
        tasks.sort(key=lambda x:x[0]); pending=[]
        for due,c,p in tasks:
            while self.e.now()<due:
                self.pause(min(20,due-self.e.now()))
                for done in pending[:]:
                    s=self.e._session(done['sid'])
                    if s['phase']!='waiting':
                        done['reached_screen']=s['screen']; self.action(done,'cancel',s['revision']); pending.remove(done)
            self.e.tick()
            row=self.snapshot(c,p)
            if c['mode']=='interactive':
                # One ordinary, permitted UI action only; no guessing or PIN entry.
                before=self.e._session(c['sid']); value='1' if c['repetition']%2 else '2'
                after=self.action(c,'reply',c['revision'],value)
                accepted=after['revision']!=before['revision']
                c.update(action='confirm_to_pin' if value=='1' else 'return_to_recipient', accepted=accepted,
                         expected_accepted=bool(row['expected_active']), probe_revision=after['revision'])
                pending.append(c)
            # Cancel interactive trials after next prompt has rendered server-side, without acknowledging or extending its timer.
            for done in pending[:]:
                s=self.e._session(done['sid'])
                if s['phase']!='waiting':
                    done['reached_screen']=s['screen']; self.action(done,'cancel',s['revision']); pending.remove(done)
        while pending:
            self.pause(20)
            for done in pending[:]:
                s=self.e._session(done['sid'])
                if s['phase']!='waiting':
                    done['reached_screen']=s['screen']; self.action(done,'cancel',s['revision']); pending.remove(done)
        for c in cases:
            s=self.e._session(c['sid']); p,l=self.ledger(c)
            exp=self.e.db.execute("SELECT at,data FROM events WHERE session_id=? AND kind='prompt_expired' ORDER BY id LIMIT 1",(c['sid'],)).fetchone()
            overhead=exp['at']-json.loads(exp['data'])['deadline'] if exp else None
            obs=[r for r in self.observations if r['trial_id']==c['id']]
            no_post=not p and not l
            late=None
            if c['mode']=='passive':
                prior_revision=s['revision']; after=self.action(c,'reply',c['revision'],'1')
                late=after['phase']=='closed' and after['revision']==prior_revision
            action_ok= c.get('accepted')==c.get('expected_accepted') if c['mode']=='interactive' else bool(late)
            timing_ok=overhead is None or 0<=overhead<=TOLERANCE_MS
            exp_required=c['mode']=='passive' or not c.get('expected_accepted',True)
            timing_ok=timing_ok and (not exp_required or exp is not None)
            row=dict(trial_id=c['id'],mode=c['mode'],timeout_sec=c['timeout'],observation_sec=c['point'],
                     repetition=c['repetition'],session_id=c['sid'],anchor_ms=c['anchor'],deadline_ms=c['deadline'],
                     expiry_overhead_ms=overhead,action=c.get('action'),observer_action_accepted=c.get('accepted'),
                     observer_action_expected=c.get('expected_accepted'),reached_screen=c.get('reached_screen'),
                     late_reply_rejected=late,payment_count=len(p),ledger_entry_count=len(l),
                     backend_checks_passed=all(r['state_matches_expected'] for r in obs) and no_post and action_ok and timing_ok,
                     handset_status='not_observed',evidence_type=self.kind)
            self.results.append(row)
        for t in (30,45,60):
            c=next(c for c in cases if c['mode']=='passive' and c['timeout']==t)
            old=self.e._session(c['sid']); new=self.e.dial(c['device'],{'code':'*123#','dial_id':secrets.token_urlsafe(24),'launch':c['launch']})
            newrow=self.e._session(new['id']); p,l=self.ledger(c)
            self.controls.append(dict(control_id=f'CTRL-{t}-expired-restart',timeout_sec=t,control='restart_after_expiry',passed=bool(old['outcome']=='user_timeout' and new['id']!=c['sid'] and newrow['recipient'] is None and newrow['amount'] is None and not p and not l),payment_count=len(p),ledger_entry_count=len(l),evidence_type=self.kind))
            self.action(dict(c,sid=new['id']),'cancel',new['revision'])
        print('Scenario backend checks complete.',flush=True)
    def run_controls(self):
        cases=[dict(id=f'CTRL-{t}-{m}',timeout=t,mode=m) for t in (30,45,60) for m in ('valid','invalid','restart')]
        self.prepare_review(cases)
        for c in cases:
            if c['mode']=='restart':
                self.action(c,'cancel',c['revision'])
                original=c['sid']; new=self.e.dial(c['device'],{'code':'*123#','dial_id':secrets.token_urlsafe(24),'launch':c['launch']})
                newrow=self.e._session(new['id']); p,l=self.ledger(c)
                self.controls.append(dict(control_id=c['id'],timeout_sec=c['timeout'],control='restart_after_cancel',passed=bool(new['id']!=original and newrow['recipient'] is None and newrow['amount'] is None and not p and not l),payment_count=len(p),ledger_entry_count=len(l),evidence_type=self.kind))
                self.action(dict(c,sid=new['id']),'cancel',new['revision'])
            else: self.action(c,'reply',c['revision'],'1')
        active=[c for c in cases if c['mode']!='restart']; self.wait_ready(active)
        for c in active:
            s=self.e._session(c['sid']); assert s['screen']=='pin'
            self.action(c,'visible',s['revision'])
            self.action(c,'reply',s['revision'],bank.DUMMY_PIN if c['mode']=='valid' else '0000')
        limit=self.e.now()+10000
        while any(self.e._session(c['sid'])['phase']=='waiting' for c in active):
            if self.e.now()>limit: raise RuntimeError('Control response missing')
            self.pause(20)
        for c in active:
            s=self.e._session(c['sid']); p,l=self.ledger(c)
            if c['mode']=='valid':
                passed=bool(len(p)==1 and p[0]['status']=='success' and p[0]['recipient']==bank.RECIPIENTS[0] and p[0]['amount']==bank.TASK_AMOUNT and len(l)==2 and {r['account']:r['delta'] for r in l}=={'sender':-bank.TASK_AMOUNT,bank.RECIPIENTS[0]:bank.TASK_AMOUNT})
            else:
                passed=not p and not l and s['screen']=='pin' and s['notice']=='invalid_pin'; self.action(c,'cancel',s['revision'])
            self.controls.append(dict(control_id=c['id'],timeout_sec=c['timeout'],control=c['mode']+'_authorization',passed=bool(passed),payment_count=len(p),ledger_entry_count=len(l),evidence_type=self.kind))
    def export(self):
        for name,rows,key in [('security_trial_results',self.results,'trial_id'),('security_observations',self.observations,None),('security_controls',self.controls,'control_id')]:
            write_csv(self.out/(name+'.csv'),rows)
            with self.e.db:
                for r in rows:
                    if key: self.e.db.execute(f'INSERT INTO {name} VALUES (?,?)',(r[key],json.dumps(r)))
                    else: self.e.db.execute('INSERT INTO security_observations(trial_id,record_json) VALUES (?,?)',(r['trial_id'],json.dumps(r)))
        summary=dict(evidence_type=self.kind,planned_trials=90,backend_trials=len(self.results),backend_passed=sum(r['backend_checks_passed'] for r in self.results),observations=len(self.observations),controls=len(self.controls),controls_passed=sum(r['passed'] for r in self.controls),handset_observations=0,field_usability_imported=False,proposed_expiry_tolerance_ms=TOLERANCE_MS,by_timeout=[])
        for t in (30,45,60):
            rr=[r for r in self.results if r['timeout_sec']==t]; oo=[r['expiry_overhead_ms'] for r in rr if r['expiry_overhead_ms'] is not None]
            summary['by_timeout'].append(dict(timeout_sec=t,trials=len(rr),passed=sum(r['backend_checks_passed'] for r in rr),expiry_events=len(oo),median_expiry_overhead_ms=median(oo) if oo else None,max_expiry_overhead_ms=max(oo) if oo else None))
        (self.out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        from .report import render
        render(self.out,summary,self.observations,self.controls)
        print(json.dumps(summary,indent=2),flush=True)
        return summary
    def run(self):
        try:
            self.run_scenarios(); self.run_controls(); return self.export()
        finally: self.e.db.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('--output',required=True); parser.add_argument('--fast',action='store_true',help='Virtual clock QA only; no empirical timing evidence')
    args=parser.parse_args(); summary=Runner(args.output,args.fast).run()
    raise SystemExit(0 if summary['backend_passed']==90 and summary['controls_passed']==summary['controls'] else 1)
