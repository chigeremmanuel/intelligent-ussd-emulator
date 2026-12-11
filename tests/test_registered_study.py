"""Research workflow: deterministic manual-clock tests, no human observations."""
import tempfile
import unittest
from pathlib import Path
from backend.ussd.engine import Engine, Problem, token_hash
from backend.ussd.model import Model
from backend.ussd.research import COLLECTIONS, launch_at, stats

PROFILE=Path(__file__).resolve().parents[1]/'backend/ussd/profiles/reference.json'
DEVICE='registered_device_0000000000000000000'
OTHER='registered_device_0000000000000000001'
class Clock:
    value=1800000000000
    def now(self):return self.value
class StudyTests(unittest.TestCase):
    def setUp(self):
        self.clock=Clock();self.e=Engine(':memory:',Model.load_profile(PROFILE),self.clock);self.addCleanup(self.e.db.close);self.i=0
    def entry(self):
        with self.e.lock,self.e.db:return self.e.research.entry({'protocol_confirmed':True})['entry']
    def register(self,entry,experience='experienced',device=DEVICE,**extra):
        with self.e.lock,self.e.db:return self.e.research.register(entry,token_hash(device),{'age_group':'25-34','experience':experience,'language':'en','adult':True,'consent':True,**extra})
    def dial(self,launch='',device=DEVICE):
        self.i+=1;return self.e.dial(device,{'launch':launch,'dial_id':f'study_test_dial_{self.i:020d}','code':'*123#','language':'en'})
    def action(self,s,kind,**extra):return self.e.action(s['id'],DEVICE,kind,{'revision':s['revision'],**extra})
    def wait(self,s):
        self.clock.value+=1500;self.e.tick();s=self.e.state(s['id'],DEVICE)
        return self.action(s,'visible') if s['phase']=='ready' else s
    def transfer(self,s,correct=True):
        s=self.wait(s);t=s['study_trial'];values=['1',t['expected_recipient'],str(t['expected_amount'] if correct else 1111),'1','2468']
        for i,v in enumerate(values):
            self.clock.value+=500+i*100;s=self.wait(self.action(s,'reply',value=v,corrections=i,browser_ms=400+i*100))
        return s
    def feedback(self,s,skip=False):
        with self.e.lock,self.e.db:return self.e.research.feedback(s['id'],token_hash(DEVICE),{'skip':skip,'ease':4,'pressure':2,'confidence':5})
    def test_entry_and_eligibility_and_ownership(self):
        with self.assertRaises(ValueError):self.e.research.entry({})
        entry=self.entry()
        for changes in ({'consent':False},{'adult':False},{'experience':'never'},{'age_group':'12-17'}):
            with self.assertRaises(ValueError):self.register(entry,**changes)
        self.assertEqual(self.e.research.dashboard()['overall']['participants'],0)
        p=self.register(entry)
        self.assertEqual(p,self.register(entry))
        with self.assertRaises(Problem):self.register(entry,device=OTHER)
        with self.assertRaises(Problem):self.dial(p['launch'],OTHER)
        self.assertEqual(self.e.research.dashboard()['overall']['assigned'],3)
    def test_counterbalanced_quota(self):
        for group in ('experienced','less_experienced'):
            for i in range(15):self.register(self.entry(),experience=group,device=f'device_{group}_{i:030d}')
            with self.assertRaises(ValueError):self.register(self.entry(),experience=group)
        rows=list(self.e.db.execute('SELECT order_code,COUNT(*) FROM study_participants GROUP BY order_code'))
        self.assertEqual(len(rows),6);self.assertTrue(all(r[1]==5 for r in rows))
        cells=list(self.e.db.execute('SELECT experience,order_code,COUNT(*) FROM study_participants GROUP BY experience,order_code'))
        self.assertTrue(all(r[2] in (2,3) for r in cells));self.assertEqual(self.e.research.dashboard()['overall']['assigned'],90)
    def test_three_trials_feedback_correct_transfer_and_timeout(self):
        entry=self.entry();p=self.register(entry)
        with self.assertRaises(Problem):self.dial(launch_at(entry,2))
        first=self.transfer(self.dial(p['launch']));self.assertEqual(first['screen'],'payment')
        self.assertEqual(self.dial(p['launch'])['id'],first['id'])
        with self.assertRaises(Problem):self.dial(launch_at(entry,2))
        self.feedback(first);self.feedback(first,True) # idempotent; original ratings preserved
        second=self.transfer(self.dial(launch_at(entry,2)),False);self.feedback(second,True)
        third=self.wait(self.dial(launch_at(entry,3)));self.clock.value+=60000;self.e.tick();third=self.e.state(third['id'],DEVICE);self.feedback(third,True)
        self.assertTrue(self.register(entry)['complete'])
        rows,prompts=self.e.research.rows()
        self.assertEqual([r['completed'] for r in rows],[1,0,0]);self.assertEqual([r['wrong_transfer'] for r in rows],[0,1,0]);self.assertEqual(rows[0]['session_ms'],12500) # 6*1500 + 3500
        self.assertEqual(rows[0]['prompt_response_ms'],3500);self.assertEqual(rows[0]['infrastructure_ms'],9000);self.assertEqual(rows[0]['corrections'],10)
        self.assertEqual(rows[0]['ease'],4);self.assertEqual(rows[1]['skipped'],1);self.assertEqual(prompts[-1]['result'],'timeout');self.assertIsNone(prompts[-1]['response_ms'])
        snap=self.e.research.dashboard();self.assertEqual(snap['overall']['closed'],3);self.assertEqual(snap['overall']['completed'],1);self.assertEqual(snap['overall']['timeouts'],1);self.assertAlmostEqual(snap['overall']['completion_pct'],100/3);self.assertEqual(snap['paired'][0]['n'],1)
        practice=self.dial();self.action(practice,'cancel');self.assertEqual(self.e.research.dashboard()['exclusions']['practice'],1)
        for c in COLLECTIONS:
            header,data=self.e.records(c);self.assertTrue(header);self.assertTrue(all(set(r)==set(header) for r in data));self.assertFalse({'owner','token_hash','invitation'}&set(header))
    def test_open_and_missing_are_not_zero_or_failure(self):
        p=self.register(self.entry());s=self.dial(p['launch']);o=self.e.research.dashboard()['overall']
        self.assertEqual(o['active'],1);self.assertEqual(o['not_started'],2);self.assertIsNone(o['completion_pct']);self.assertIsNone(o['successful_time']['median']);self.assertIsNone(stats([])['mean'])
        with self.assertRaises(Problem):self.feedback(s)
        with self.assertRaises(Problem):
            with self.e.db:self.e.research.feedback(s['id'],token_hash(OTHER),{'skip':True})
    def test_statistics(self):
        s=stats([1,2,3,4]);self.assertEqual(s['median'],2.5);self.assertEqual(s['mean'],2.5);self.assertEqual(s['iqr'],1.5);self.assertIsNone(s['p90'])
    def test_persistence_additive_schema(self):
        with tempfile.TemporaryDirectory() as folder:
            db=str(Path(folder)/'study.sqlite3');e=Engine(db,Model.load_profile(PROFILE),self.clock)
            with e.db: entry=e.research.entry({'protocol_confirmed':True})['entry'];p=e.research.register(entry,token_hash(DEVICE),{'age_group':'18-24','experience':'less_experienced','language':'rw','adult':True,'consent':True})
            e.db.close();e=Engine(db,Model.load_profile(PROFILE),self.clock)
            try:
                self.assertEqual(e.research.dashboard()['overall']['participants'],1)
                with e.db:self.assertEqual(e.research.register(entry,token_hash(DEVICE),{}),p)
            finally:e.db.close()
