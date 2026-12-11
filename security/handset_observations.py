"""Prepare and reconcile independent physical-device observations for isolated drills."""
import argparse, csv, json, sqlite3
from contextlib import closing
from pathlib import Path
from .run import load_schedule, POINTS, write_csv

FIELDS=['trial_id','mode','timeout_sec','observation_sec','session_id','actual_elapsed_ms','visible_recipient','visible_amount','interaction_accepted','clearance_elapsed_ms','valid_trial','notes']

def planned():
    return [dict(trial_id=c['id'],mode=c['mode'],timeout_sec=c['timeout'],observation_sec=p) for c in load_schedule() for p in (POINTS if c['mode']=='passive' else (c['point'],))]

def prepare(path):
    path=Path(path)
    with path.open('x',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=FIELDS); w.writeheader(); w.writerows(planned())

def reconcile(db, observations, out, sample_tolerance_ms):
    out=Path(out); out.mkdir(parents=True,exist_ok=False)
    with Path(observations).open(newline='',encoding='utf-8-sig') as f: rows=list(csv.DictReader(f))
    schedule={(r['trial_id'],r['observation_sec']):r for r in planned()}; seen=set(); results=[]
    with closing(sqlite3.connect(Path(db).resolve().as_uri()+'?mode=ro',uri=True)) as conn:
        conn.row_factory=sqlite3.Row
        for r in rows:
            if not r.get('valid_trial'): continue
            if r['valid_trial'] not in ('0','1'): raise ValueError('valid_trial must be 0 or 1')
            key=(r['trial_id'],int(r['observation_sec'])); spec=schedule.get(key)
            if spec is None or key in seen or r['mode']!=spec['mode'] or int(r['timeout_sec'])!=spec['timeout_sec']: raise ValueError('Invalid or duplicate planned observation: '+str(key))
            seen.add(key); issues=[]
            if r['valid_trial']=='0': issues.append('observer_marked_invalid')
            s=conn.execute('SELECT * FROM sessions WHERE id=?',(r['session_id'],)).fetchone()
            event=None; expiry=None; posting=None
            if s is None or s['purpose']!='drill' or s['subject']!=key[0]: issues.append('unlinked_drill')
            else:
                cfg=json.loads(s['config'])
                if cfg['timeout_ms']!=spec['timeout_sec']*1000 or cfg['mode']!='controlled': issues.append('wrong_configuration')
                event=conn.execute("SELECT at,data FROM events WHERE session_id=? AND kind='prompt_visible' AND screen='review' ORDER BY id LIMIT 1",(s['id'],)).fetchone()
                expiry=conn.execute("SELECT at,data FROM events WHERE session_id=? AND kind='prompt_expired' AND screen='review' ORDER BY id LIMIT 1",(s['id'],)).fetchone()
                posting=conn.execute('SELECT COUNT(*) FROM payments WHERE session_id=?',(s['id'],)).fetchone()[0]
                if event is None: issues.append('missing_review_anchor')
                if spec['mode']=='passive' and event is not None:
                    if conn.execute("SELECT count(*) FROM events WHERE session_id=? AND kind='reply_received' AND at>=?",(s['id'],event['at'])).fetchone()[0]: issues.append('passive_trial_interaction')
            def number(k, required=False):
                value=r.get(k,'').strip()
                if not value:
                    if required: issues.append('missing_'+k)
                    return None
                try:
                    n=int(value)
                    if n<0: raise ValueError
                    return n
                except ValueError: issues.append('invalid_'+k); return None
            elapsed=number('actual_elapsed_ms',True); recipient=number('visible_recipient',True); amount=number('visible_amount',True)
            accepted=number('interaction_accepted',spec['mode']=='interactive'); cleared=number('clearance_elapsed_ms')
            for k,v in [('visible_recipient',recipient),('visible_amount',amount),('interaction_accepted',accepted)]:
                if v is not None and v not in (0,1): issues.append('invalid_'+k)
            if elapsed is not None and abs(elapsed-key[1]*1000)>sample_tolerance_ms: issues.append('sample_outside_tolerance')
            if spec['mode']=='passive' and accepted is not None: issues.append('passive_interaction_field_filled')
            deadline=json.loads(event['data'])['deadline'] if event else None
            results.append(dict(**spec,session_id=r['session_id'],actual_elapsed_ms=elapsed,visible_recipient=recipient,visible_amount=amount,interaction_accepted=accepted,clearance_elapsed_ms=cleared,server_review_anchor_ms=event['at'] if event else None,server_review_deadline_ms=deadline,server_expiry_ms=expiry['at'] if expiry else None,server_payment_count=posting,valid=not issues,issues=';'.join(issues),notes=r['notes'],evidence_type='independent_handset_observation'))
    # Independent physical evidence must be from distinct sessions across planned trials, and passive points must refer to one session.
    by_trial={}; by_session={}
    for r in results:
        by_trial.setdefault(r['trial_id'],set()).add(r['session_id']);by_session.setdefault(r['session_id'],set()).add(r['trial_id'])
    for r in results:
        if len(by_trial[r['trial_id']])!=1 or len(by_session[r['session_id']])!=1:
            r['valid']=False;r['issues']+=';session_mapping_conflict'
    write_csv(out/'reconciled_handset_observations.csv',results)
    valid=[r for r in results if r['valid']]
    summary={'planned_observations':len(schedule),'submitted_observations':len(results),'valid_observations':len(valid),'valid_trial_ids':len({r['trial_id'] for r in valid}),'missing_observations':len(schedule)-len(results),'sample_tolerance_ms':sample_tolerance_ms,'clearance_acceptance_threshold':'must be approved before testing','scope':'physical observer records linked to separate local drill database; no carrier inference'}
    (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='cmd',required=True)
    a=sub.add_parser('prepare');a.add_argument('--output',required=True)
    a=sub.add_parser('reconcile');a.add_argument('--db',required=True);a.add_argument('--observations',required=True);a.add_argument('--output',required=True);a.add_argument('--sample-tolerance-ms',type=int,required=True)
    a=p.parse_args()
    if a.cmd=='prepare': prepare(a.output)
    else:
        if a.sample_tolerance_ms<0: p.error('Tolerance must be nonnegative')
        reconcile(a.db,a.observations,a.output,a.sample_tolerance_ms)
