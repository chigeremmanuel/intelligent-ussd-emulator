"""Registered study workflow and descriptive statistics; no simulated participants."""
import hashlib
import itertools
import json
import secrets
import statistics
from collections import defaultdict

SCHEMA = """
CREATE TABLE IF NOT EXISTS study_entries (
 token_hash TEXT PRIMARY KEY, created_at INTEGER NOT NULL, participant_id TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS study_participants (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, age_group TEXT NOT NULL,
 experience TEXT NOT NULL, language TEXT NOT NULL, order_code TEXT NOT NULL,
 registered_at INTEGER NOT NULL, consent_version TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS study_trials (
 participant_id TEXT NOT NULL REFERENCES study_participants(id), position INTEGER NOT NULL,
 invitation TEXT NOT NULL UNIQUE REFERENCES invitations(token_hash), timeout_s INTEGER NOT NULL,
 expected_recipient TEXT NOT NULL, expected_amount INTEGER NOT NULL,
 session_id TEXT UNIQUE REFERENCES sessions(id), PRIMARY KEY(participant_id,position)
);
CREATE TABLE IF NOT EXISTS study_feedback (
 session_id TEXT PRIMARY KEY REFERENCES sessions(id), submitted_at INTEGER NOT NULL,
 ease INTEGER, pressure INTEGER, confidence INTEGER, skipped INTEGER NOT NULL
);
"""
AGE_GROUPS = ('18-24','25-34','35-44','45-54','55-64','65+','prefer_not_to_say')
GROUPS = ('experienced','less_experienced')
ORDERS = list(itertools.permutations((30,45,60)))
TASKS = [('0000000123',1500),('0000000456',2400),('0000000789',3200)]
CONSENT_VERSION = 'prototype-v1-requires-approved-information-sheet'
COLLECTIONS = ('study_participants','study_trials','study_feedback','study_analysis','study_prompt_analysis','study_summary','study_trends')

def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()

def launch_at(entry, position):
    return digest('registered-trial-v1:' + entry + ':' + str(position))

class Research:
    def __init__(self, engine):
        self.e = engine
        self.db = engine.db
        self.db.executescript(SCHEMA)

    def entry(self, payload):
        if payload.get('protocol_confirmed') is not True:
            raise ValueError('Researcher must confirm approved protocol and consent materials before creating study links.')
        token = secrets.token_urlsafe(32)
        self.db.execute('INSERT INTO study_entries VALUES (?,?,NULL)',(digest(token),self.e.now()))
        return {'entry':token}

    def register(self, entry, owner, spec):
        from .engine import Problem, token_hash
        row = self.db.execute('SELECT * FROM study_entries WHERE token_hash=?',(token_hash(entry),)).fetchone()
        if row is None:
            raise Problem('registration_unavailable',403)
        if row['participant_id']:
            participant = self.db.execute('SELECT * FROM study_participants WHERE id=?',(row['participant_id'],)).fetchone()
            if participant['owner'] != owner:
                raise Problem('registration_unavailable',403)
            return self.progress(entry,participant['id'])
        age,experience,language = (spec.get(k) for k in ('age_group','experience','language'))
        if spec.get('consent') is not True or spec.get('adult') is not True:
            raise ValueError('Adult eligibility and consent are required.')
        if age not in AGE_GROUPS or experience not in GROUPS or language not in ('en','rw'):
            raise ValueError('Select eligible age, prior USSD experience and language. First-time users are outside this study.')
        # Complementary quotas: five participants per permutation across both cohorts.
        counts = {r[0]:r[1] for r in self.db.execute('SELECT order_code,COUNT(*) FROM study_participants WHERE experience=? GROUP BY order_code',(experience,))}
        possible=[]
        for i,order in enumerate(ORDERS):
            key='-'.join(map(str,order)); quota=3 if (i%2==0)==(experience=='experienced') else 2
            if counts.get(key,0)<quota: possible.append((counts.get(key,0),key,order))
        if not possible:
            raise ValueError('This experience cohort is full (15 participants).')
        minimum=min(p[0] for p in possible)
        _,code,order=secrets.choice([p for p in possible if p[0]==minimum])
        pid='P-'+secrets.token_hex(8)
        self.db.execute('INSERT INTO study_participants VALUES (?,?,?,?,?,?,?,?)',(pid,owner,age,experience,language,code,self.e.now(),CONSENT_VERSION))
        self.db.execute('UPDATE study_entries SET participant_id=? WHERE token_hash=?',(pid,digest(entry)))
        for pos,timeout in enumerate(order,1):
            token=launch_at(entry,pos)
            # Keep old invitations API and protocol, but bind the three registered trials to this device.
            self.e.invite({'subject':pid,'experience':'frequent' if experience=='experienced' else 'occasional','language':language,'purpose':'study','timeout':timeout}, _token=token)
            ih=digest(token)
            self.db.execute('UPDATE invitations SET owner=? WHERE token_hash=?',(owner,ih))
            recipient,amount=TASKS[pos-1]
            self.db.execute('INSERT INTO study_trials VALUES (?,?,?,?,?,?,NULL)',(pid,pos,ih,timeout,recipient,amount))
        return self.progress(entry,pid)

    def progress(self, entry, pid):
        next_trial=self.db.execute('''SELECT t.position FROM study_trials t LEFT JOIN study_feedback f ON f.session_id=t.session_id
          WHERE t.participant_id=? AND f.session_id IS NULL ORDER BY t.position LIMIT 1''',(pid,)).fetchone()
        return {'participant_id':pid,'complete':next_trial is None,'launch':launch_at(entry,next_trial[0]) if next_trial else None}

    def trial(self, invitation):
        if not invitation: return None
        return self.db.execute('SELECT * FROM study_trials WHERE invitation=?',(invitation,)).fetchone()

    def guard_trial(self, trial):
        from .engine import Problem
        if trial['position']>1 and not self.db.execute('''SELECT 1 FROM study_trials t JOIN study_feedback f ON t.session_id=f.session_id
            WHERE t.participant_id=? AND t.position=?''',(trial['participant_id'],trial['position']-1)).fetchone():
            raise Problem('previous_trial_incomplete',409)

    def public_trial(self, trial):
        if trial is None: return None
        return {k:trial[k] for k in ('position','expected_recipient','expected_amount','session_id')}

    def feedback(self,sid,owner,spec):
        from .engine import Problem
        session=self.e._session(sid,owner)
        trial=self.trial(session['invitation'])
        if trial is None or trial['session_id']!=sid or session['phase']!='closed':
            raise Problem('feedback_unavailable',409)
        skip=spec.get('skip') is True
        values=[None if skip else spec.get(k) for k in ('ease','pressure','confidence')]
        if not skip and any(type(v) is not int or not 1<=v<=5 for v in values):
            raise ValueError('Choose a rating from 1 to 5 for each question, or skip.')
        self.db.execute('INSERT OR IGNORE INTO study_feedback VALUES (?,?,?,?,?,?)',(sid,self.e.now(),*values,int(skip)))
        return {'ok':True,'complete':trial['position']==3}

    def rows(self):
        # One row per assigned trial including never-started trials; no invitation hashes or device secrets.
        rows=[dict(r) for r in self.db.execute('''SELECT t.participant_id,t.position,t.timeout_s,t.expected_recipient,t.expected_amount,t.session_id,
          u.age_group,u.experience,u.language,u.order_code,s.started_at,s.ended_at,s.phase,s.outcome,s.screen AS terminal_screen,
          p.status AS payment_status,p.reference AS payment_reference,p.recipient AS paid_recipient,p.amount AS paid_amount,
          f.submitted_at AS feedback_at,f.ease,f.pressure,f.confidence,f.skipped
          FROM study_trials t JOIN study_participants u ON u.id=t.participant_id
          LEFT JOIN sessions s ON s.id=t.session_id LEFT JOIN payments p ON p.session_id=s.id
          LEFT JOIN study_feedback f ON f.session_id=s.id ORDER BY u.registered_at,t.position''')]
        event_map=defaultdict(list); ops=defaultdict(list)
        for r in self.db.execute('''SELECT e.* FROM events e JOIN study_trials t ON t.session_id=e.session_id ORDER BY e.id'''):
            event_map[r['session_id']].append(r)
        for r in self.db.execute('''SELECT o.* FROM operations o JOIN study_trials t ON t.session_id=o.session_id ORDER BY o.op'''):
            ops[r['session_id']].append(r)
        prompts=[]
        for r in rows:
            sid=r['session_id']; closed=r['phase']=='closed'; success=closed and r['outcome']=='payment_success' and r['payment_status']=='success' and r['paid_recipient']==r['expected_recipient'] and r['paid_amount']==r['expected_amount']
            r.update(completed=int(success) if closed else None,session_ms=r['ended_at']-r['started_at'] if closed else None,
                prompt_reply_count=0 if sid else None,input_errors=0 if sid else None,review_restarts=0 if sid else None,corrections=None,correction_observations=0 if sid else None,prompt_response_ms=None,
                infrastructure_ms=None,infra_delivered=0 if sid else None,terminal_prompt=None,wrong_transfer=int(closed and r['payment_status']=='success' and not success) if closed else None)
            replies=[]; corrections=[]
            for event in event_map[sid]:
                data=json.loads(event['data']); kind=event['kind']; rev=event['revision']; screen=event['screen']
                if kind=='reply_received':
                    replies.append(data['response_ms']); r['prompt_reply_count']+=1; r['input_errors']+=int(not data['accepted'])
                    if screen=='review' and data.get('result')=='recipient': r['review_restarts']+=1
                    if data.get('corrections') is not None: corrections.append(data['corrections']);r['correction_observations']+=1
                    prompts.append({'participant_id':r['participant_id'],'session_id':sid,'timeout_s':r['timeout_s'],'experience':r['experience'],'age_group':r['age_group'],'position':r['position'],'screen':screen,'revision':rev,'response_ms':data['response_ms'],'accepted':int(data['accepted']),'corrections':data.get('corrections'),'browser_ms':data.get('browser_ms'),'result':'reply'})
                if kind=='prompt_expired':
                    r['terminal_prompt']=screen
                    prompts.append({'participant_id':r['participant_id'],'session_id':sid,'timeout_s':r['timeout_s'],'experience':r['experience'],'age_group':r['age_group'],'position':r['position'],'screen':screen,'revision':rev,'response_ms':None,'accepted':None,'corrections':None,'browser_ms':None,'result':'timeout'})
                if kind=='session_ended': r['terminal_prompt']=data.get('previous_screen')
            if replies:r['prompt_response_ms']=sum(replies)
            if corrections:r['corrections']=sum(corrections)
            delivered=[o['actual_ms'] for o in ops[sid] if o['result']=='delivered' and o['actual_ms'] is not None]
            if delivered:r['infrastructure_ms']=sum(delivered);r['infra_delivered']=len(delivered)
        return rows,prompts

    def records(self,collection):
        queries={'study_participants':'SELECT id AS participant_id,age_group,experience,language,order_code,registered_at,consent_version FROM study_participants ORDER BY registered_at',
        'study_trials':'SELECT participant_id,position,timeout_s,expected_recipient,expected_amount,session_id FROM study_trials ORDER BY participant_id,position',
        'study_feedback':'SELECT session_id,submitted_at,ease,pressure,confidence,skipped FROM study_feedback ORDER BY submitted_at'}
        if collection in queries:
            cursor=self.db.execute(queries[collection]);return [c[0] for c in cursor.description],[dict(r) for r in cursor]
        if collection=='study_trends':
            return TREND_FIELDS,self.dashboard()['trends']
        if collection=='study_summary':
            snapshot=self.dashboard()
            data=[flatten_summary({'dimension':'overall','group':'all',**snapshot['overall']})]+[flatten_summary(g) for g in snapshot['groups']]
            return list(data[0]),data
        rows,prompts=self.rows(); data=rows if collection=='study_analysis' else prompts
        fields=list(data[0]) if data else (ANALYSIS_FIELDS if collection=='study_analysis' else PROMPT_FIELDS)
        return fields,data

    def dashboard(self):
        rows,prompts=self.rows(); closed=[r for r in rows if r['completed'] is not None]
        groups=[]
        for dimension, keys in [('timeout',('timeout_s',)),('experience_timeout',('experience','timeout_s')),('age_timeout',('age_group','timeout_s')),('age_experience_timeout',('age_group','experience','timeout_s')),('position_timeout',('position','timeout_s')),('language_timeout',('language','timeout_s')),('order',('order_code',))]:
            subsets=defaultdict(list)
            for r in rows: subsets[tuple(r[k] for k in keys)].append(r)
            for key,subset in sorted(subsets.items()): groups.append({'dimension':dimension,'group':' / '.join(map(str,key)),**summarize(subset)})
        screen_groups=defaultdict(list)
        for p in prompts:screen_groups[(p['timeout_s'],p['experience'],p['screen'])].append(p)
        screens=[{'group':' / '.join(map(str,k)),'replies':sum(p['result']=='reply' for p in v),'timeouts':sum(p['result']=='timeout' for p in v),'errors':sum(p['accepted']==0 for p in v),'response':stats([p['response_ms'] for p in v if p['response_ms'] is not None])} for k,v in sorted(screen_groups.items())]
        trends=[]
        for cohort in ('all',*GROUPS):
            for timeout in (30,45,60):
                subset=sorted([r for r in closed if r['timeout_s']==timeout and (cohort=='all' or r['experience']==cohort)],key=lambda r:(r['ended_at'],r['session_id']))
                for i,r in enumerate(subset):
                    window=subset[max(0,i-4):i+1]; times=[x['session_ms'] for x in window if x['completed']==1]
                    trends.append({'cohort':cohort,'timeout_s':timeout,'sequence':i+1,'window_n':len(window),'completion_moving_pct':100*sum(x['completed'] for x in window)/len(window),'successful_time_moving_ms':statistics.mean(times) if times else None,'successful_time_n':len(times)})
        paired=[]
        for group in ('all',*GROUPS):
            by=defaultdict(dict)
            for r in closed:
                if group=='all' or group==r['experience']:by[r['participant_id']][r['timeout_s']]=r['completed']
            complete=[v for v in by.values() if set(v)=={30,45,60}]
            paired.append({'group':group,'n':len(complete),**{f'gain_{a}_{b}_pp':100*statistics.mean([v[b]-v[a] for v in complete]) if complete else None for a,b in ((30,45),(45,60),(30,60))}})
        drills=defaultdict(list)
        for r in self.db.execute("""SELECT CAST(json_extract(s.config,'$.timeout_ms') AS INTEGER)/1000 AS timeout,e.screen,e.data FROM events e JOIN sessions s ON s.id=e.session_id WHERE s.purpose='drill' AND e.kind='unattended_ended'"""):
            data=json.loads(r['data']);drills[(r['timeout'],r['screen'])].append(data['duration_ms'])
        drill_summary=[{'group':f'{k[0]} / {k[1]}','observed_exposure':stats(v)} for k,v in sorted(drills.items())]
        trial_keys=('participant_id','age_group','experience','position','timeout_s','phase','outcome','completed','session_ms','payment_reference','payment_status','paid_amount','feedback_at')
        trial_records=[{key:r[key] for key in trial_keys} for r in rows]
        return {'trials':trial_records,'drills':drill_summary,'overall':summarize(rows),'groups':groups,'prompts':screens,'trends':trends,'paired':paired,'exclusions':dict(self.db.execute('SELECT purpose,COUNT(*) FROM sessions WHERE id NOT IN (SELECT session_id FROM study_trials WHERE session_id IS NOT NULL) GROUP BY purpose')),'outcomes':{k:sum(r['outcome']==k for r in closed) for k in sorted({r['outcome'] for r in closed if r['outcome']})}}

TREND_FIELDS='cohort timeout_s sequence window_n completion_moving_pct successful_time_moving_ms successful_time_n'.split()

def flatten_summary(row):
    out={}
    for k,v in row.items():
        if isinstance(v,dict): out.update({k+'_'+m:x for m,x in v.items()})
        else: out[k]=v
    return out

ANALYSIS_FIELDS='participant_id position timeout_s expected_recipient expected_amount session_id age_group experience language order_code started_at ended_at phase outcome terminal_screen payment_status payment_reference paid_recipient paid_amount feedback_at ease pressure confidence skipped completed session_ms prompt_reply_count input_errors review_restarts corrections correction_observations prompt_response_ms infrastructure_ms infra_delivered terminal_prompt wrong_transfer'.split()
PROMPT_FIELDS='participant_id session_id timeout_s experience age_group position screen revision response_ms accepted corrections browser_ms result'.split()

def stats(values):
    v=sorted(x for x in values if x is not None); n=len(v)
    def q(p):
        idx=(n-1)*p;lo=int(idx);hi=min(n-1,lo+1);return v[lo]+(v[hi]-v[lo])*(idx-lo)
    return {'n':n,'mean':statistics.mean(v) if n else None,'median':statistics.median(v) if n else None,'sd':statistics.stdev(v) if n>1 else None,'iqr':q(.75)-q(.25) if n>1 else None,'p90':q(.9) if n>=10 else None,'p95':q(.95) if n>=20 else None,'min':min(v) if n else None,'max':max(v) if n else None}

def summarize(rows):
    closed=[r for r in rows if r['completed'] is not None]; success=[r for r in closed if r['completed']==1]
    n=len(closed); started=sum(r['session_id'] is not None for r in rows)
    return {'participants':len({r['participant_id'] for r in rows}),'assigned':len(rows),'started':started,'closed':n,'active':started-n,'not_started':len(rows)-started,'completed':len(success),'completion_pct':100*len(success)/n if n else None,'timeouts':sum(r['outcome']=='user_timeout' for r in closed),'cancelled':sum(r['outcome']=='cancelled' for r in closed),'wrong_transfers':sum(r['wrong_transfer'] for r in closed),'feedback_n':sum(r['ease'] is not None for r in closed),'feedback_skipped':sum(r['skipped']==1 for r in closed),'session_time':stats([r['session_ms'] for r in closed]),'successful_time':stats([r['session_ms'] for r in success]),'prompt_time_total':stats([r['prompt_response_ms'] for r in closed]),'infrastructure_time':stats([r['infrastructure_ms'] for r in closed]),'errors':stats([r['input_errors'] for r in closed]),'error_rate_pct':100*sum(r['input_errors'] for r in closed)/sum(r['prompt_reply_count'] for r in closed) if sum(r['prompt_reply_count'] for r in closed) else None,'review_restarts':sum(r['review_restarts'] for r in closed),'correction_observations':sum(r['correction_observations'] for r in closed),'submitted_replies':sum(r['prompt_reply_count'] for r in closed),'corrections':stats([r['corrections'] for r in closed]),'ease':stats([r['ease'] for r in closed]),'pressure':stats([r['pressure'] for r in closed]),'confidence':stats([r['confidence'] for r in closed])}
