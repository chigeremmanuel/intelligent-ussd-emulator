"""HTTP boundary and registered study integration checks."""
import json
import threading
import unittest
import urllib.request
import urllib.error
import zipfile
import io
from http.server import ThreadingHTTPServer
from pathlib import Path
from backend.ussd.__main__ import Handler
from backend.ussd.engine import Engine
from backend.ussd.model import Model

PROFILE=Path(__file__).resolve().parents[1]/'backend/ussd/profiles/reference.json'
class StudyHttpTests(unittest.TestCase):
    def test_registration_statistics_export_and_access_control(self):
        server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        server.engine=Engine(':memory:',Model.load_profile(PROFILE));server.password=b'disposable-study-password'
        worker=threading.Thread(target=server.serve_forever,daemon=True);worker.start()
        base=f'http://127.0.0.1:{server.server_port}'
        device='study_http_device_12345678901234567'
        def request(path,payload=None,token=None,raw=False,owner=device):
            headers={'X-USSD-Device':owner}
            if token:headers['Authorization']='Bearer '+token
            if payload is not None:headers['Content-Type']='application/json'
            r=urllib.request.Request(base+path,data=json.dumps(payload).encode() if payload is not None else None,headers=headers)
            with urllib.request.urlopen(r,timeout=5) as response:
                data=response.read();return data if raw else json.loads(data)
        try:
            for path in ('/register','/static/register.js','/static/study-dashboard.js'):
                self.assertTrue(request(path,raw=True))
            for path,payload in (('/api/researcher/study',None),('/api/researcher/study/entry',{'protocol_confirmed':True}),('/api/researcher/export/study_analysis.csv',None)):
                with self.assertRaises(urllib.error.HTTPError) as err:request(path,payload)
                self.assertEqual(err.exception.code,403);err.exception.close()
            token=request('/api/researcher/login',{'password':'disposable-study-password'})['token']
            self.assertEqual(request('/api/researcher/study',token=token)['overall']['participants'],0)
            entry=request('/api/researcher/study/entry',{'protocol_confirmed':True},token)['entry']
            registration=request('/api/study/register',{'entry':entry,'adult':True,'consent':True,'age_group':'35-44','experience':'less_experienced','language':'rw'})
            invite=request('/api/invite',{'launch':registration['launch']});self.assertEqual(invite['language'],'rw');self.assertEqual(invite['study_trial']['position'],1)
            self.assertNotIn('timeout_s',invite['study_trial'])
            state=request('/api/dial',{'launch':registration['launch'],'dial_id':'study_http_dial_12345678901234567','code':'*123#','language':'en'})
            self.assertEqual(state['language'],'rw')
            closed=request('/api/session/'+state['id']+'/cancel',{'revision':state['revision']});self.assertEqual(closed['phase'],'closed')
            request('/api/study/feedback/'+state['id'],{'skip':True})
            second=request('/api/study/register',{'entry':entry});self.assertNotEqual(registration['launch'],second['launch'])
            self.assertEqual(request('/api/invite',{'launch':second['launch']})['study_trial']['position'],2)
            summary=request('/api/researcher/study',token=token)['overall'];self.assertEqual(summary['participants'],1);self.assertEqual(summary['closed'],1);self.assertEqual(summary['not_started'],2);self.assertEqual(summary['cancelled'],1)
            for endpoint in ('study_participants','study_trials','study_feedback','study_analysis','study_prompt_analysis','study_summary','study_trends'):
                rows=request('/api/researcher/export/'+endpoint+'.json',token=token)
                self.assertTrue(all('owner' not in r and 'token_hash' not in r for r in rows))
            archive=request('/api/researcher/export/consolidated.zip',token=token,raw=True)
            with zipfile.ZipFile(io.BytesIO(archive)) as z:
                self.assertIn('ussd-study_analysis.csv',z.namelist());self.assertIn('ussd-study_participants.csv',z.namelist());self.assertIsNone(z.testzip())
        finally:
            server.shutdown();worker.join();server.server_close();server.engine.db.close()
