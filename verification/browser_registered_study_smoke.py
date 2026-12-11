"""Optional Chromium UI smoke test; install Playwright and browser on a permitted local machine.
Run from project root. Uses a disposable SQLite database and automated fixture only.
"""
import os,sys,subprocess,tempfile,time,json,urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright,expect
with tempfile.TemporaryDirectory() as tmp:
    env=dict(os.environ,USSD_RESEARCHER_PASSWORD='disposable-browser-password')
    server=subprocess.Popen([sys.executable,'-B','-m','backend.ussd','--port','18765','--db',tmp+'/test.sqlite3'],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    try:
        base='http://127.0.0.1:18765'
        for _ in range(80):
            try:urllib.request.urlopen(base+'/register',timeout=.4);break
            except Exception:time.sleep(.1)
        with sync_playwright() as pw:
            browser_path=os.environ.get('USSD_TEST_CHROMIUM')
            browser=pw.chromium.launch(**({'executable_path':browser_path} if browser_path else {}))
            ctx=browser.new_context(viewport={'width':1440,'height':1000});r=ctx.new_page(); errors=[]
            r.on('pageerror',lambda err:errors.append(str(err)))
            r.goto(base+'/researcher');r.locator('#password').fill('disposable-browser-password');r.locator('#login-form button').click();expect(r.locator('#study-status')).to_have_text('Statistics refreshed from SQLite.',timeout=10000)
            r.locator('#study-statistics details summary').first.click();r.locator('#study-entry-form input').check();r.locator('#study-entry-form button').click();expect(r.locator('#study-entry-url')).not_to_have_value('');url=r.locator('#study-entry-url').input_value()
            p=ctx.new_page();p.on('pageerror',lambda err:errors.append(str(err)));p.goto(url)
            p.locator('select[name=age_group]').select_option('25-34');p.locator('select[name=experience]').select_option('experienced');p.locator('input[name=adult]').check();p.locator('input[name=consent]').check();p.locator('#registration button').click();expect(p.locator('#study-position')).to_have_text('Task 1 of 3',timeout=10000)
            def dial():
                p.locator('#digits').fill('*123#');p.locator('#send').click();expect(p.locator('#digits')).to_be_enabled(timeout=12000)
            def reply(v):
                p.locator('#digits').fill(v);p.locator('#send').click();expect(p.locator('#digits')).to_be_enabled(timeout=12000)
            dial()
            for v in ('1','0000000123','1500','1'):reply(v)
            p.locator('#digits').fill('2468');p.locator('#send').click();expect(p.locator('#study-feedback')).to_be_visible(timeout=12000)
            for name,v in [('ease','4'),('pressure','2'),('confidence','5')]:p.locator(f'#study-feedback-form select[name={name}]').select_option(v)
            p.locator('#study-feedback-form button[type=submit]').click();expect(p.locator('#study-position')).to_have_text('Task 2 of 3',timeout=10000)
            dial();p.locator('#end').click();expect(p.locator('#study-feedback')).to_be_visible(timeout=10000);p.locator('#feedback-skip').click();expect(p.locator('#study-position')).to_have_text('Task 3 of 3',timeout=10000)
            dial();p.locator('#end').click();expect(p.locator('#study-feedback')).to_be_visible(timeout=10000);p.locator('#feedback-skip').click();expect(p.locator('#feedback-message')).to_have_text('Study complete. Thank you.',timeout=10000)
            r.locator('#study-refresh').click();expect(r.locator('#study-metrics')).to_contain_text('33.3% (1/3)',timeout=10000)
            r.locator('#study-dimension').select_option('age_experience_timeout');expect(r.locator('#study-groups')).to_contain_text('25-34 / experienced');expect(r.locator('#study-paired')).to_contain_text('experienced')
            token=r.evaluate("sessionStorage.getItem('luma.researcher')");response=ctx.request.get(base+'/api/researcher/study',headers={'Authorization':'Bearer '+token});d=response.json();assert d['overall']['completed']==1 and d['overall']['closed']==3,d
            assert not errors,errors
            evidence_dir=Path('verification')/'browser-study-smoke';evidence_dir.mkdir(exist_ok=True)
            r.locator('#study-statistics').screenshot(path=str(evidence_dir/'registered-study-dashboard.png'))
            result={'browser':'Chromium headless','registered_participants':d['overall']['participants'],'assigned':d['overall']['assigned'],'closed':d['overall']['closed'],'correct':d['overall']['completed'],'cancelled':d['overall']['cancelled'],'feedback_n':d['overall']['feedback_n'],'skipped':d['overall']['feedback_skipped'],'errors':errors,'note':'Disposable automated browser fixture; not research data.'};print(json.dumps(result));(evidence_dir/'study-browser-evidence.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
            browser.close()
    finally:
        server.terminate();server.wait(timeout=5)
        print(server.stdout.read().decode()[-2000:])
