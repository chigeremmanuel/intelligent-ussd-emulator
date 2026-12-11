"""Optional automated desktop Chromium DOM verification; not Android/human evidence."""
import argparse, asyncio, json, os, secrets, sqlite3, subprocess, sys, time, urllib.request
from pathlib import Path
from playwright.async_api import async_playwright
from .run import write_csv

async def execute(out):
    out=Path(out); out.mkdir(parents=True,exist_ok=False)
    db=out/'browser.sqlite3'; password=secrets.token_urlsafe(24)
    server=subprocess.Popen([sys.executable,'-B','-m','backend.ussd','--port','18766','--db',str(db)],env=dict(os.environ,USSD_RESEARCHER_PASSWORD=password),stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    base='http://127.0.0.1:18766'
    try:
        for _ in range(100):
            if server.poll() is not None: raise RuntimeError('Server failed to start')
            try:
                urllib.request.urlopen(base+'/security-handset',timeout=.3).close(); break
            except Exception: await asyncio.sleep(.1)
        else: raise RuntimeError('Server not ready')
        async with async_playwright() as pw:
            options={'headless':True,'args':['--no-sandbox']}
            if os.environ.get('USSD_TEST_CHROMIUM'): options['executable_path']=os.environ['USSD_TEST_CHROMIUM']
            browser=await pw.chromium.launch(**options)
            api=await pw.request.new_context(base_url=base)
            login=await api.post('/api/researcher/login',data={'password':password}); assert login.ok
            token=(await login.json())['token']; headers={'Authorization':'Bearer '+token}
            async def trial(t):
                ident=f'BROWSER-{t}'
                inv=await api.post('/api/researcher/invite',headers=headers,data={'purpose':'drill','mode':'controlled','timeout':t,'subject':ident,'language':'en'}); assert inv.ok
                launch=(await inv.json())['token']
                ctx=await browser.new_context(viewport={'width':430,'height':850}); page=await ctx.new_page(); errors=[]
                page.on('pageerror',lambda e:errors.append(str(e)))
                await page.goto(base+'/security-handset#launch='+launch)
                await page.locator('#digits').fill('*123#'); await page.locator('#send').click()
                async def enabled(): await page.wait_for_function("!document.querySelector('#digits').disabled",timeout=15000)
                for value in ('1','0000000123','1500'):
                    await enabled(); await page.locator('#digits').fill(value); await page.locator('#send').click()
                await enabled(); await page.wait_for_function("document.querySelector('#screen-message').innerText.includes('0000000123')",timeout=10000)
                body=await page.locator('body').inner_text(); assert '2468' not in body
                anchor=await page.evaluate('Date.now()')
                # Capture first DOM change that removes both review fields, with independent browser clock.
                await page.evaluate('''() => {window.securityClear=null;let el=document.querySelector('#screen-message');let observer=new MutationObserver(()=>{if(!el.innerText.includes('0000000123')&&!el.innerText.includes('1500')&&window.securityClear===null)window.securityClear=Date.now()});observer.observe(el,{subtree:true,childList:true,characterData:true});}''')
                await page.locator('#phone').screenshot(path=str(out/f'review_{t}.png'))
                samples=[]
                for p in (15,35,50,65):
                    delay=anchor/1000+p-time.time()
                    if delay>0: await asyncio.sleep(delay)
                    sample=await page.evaluate('''() => ({at:Date.now(),text:document.querySelector('#screen-message').innerText,body:document.body.innerText,editable:!document.querySelector('#digits').disabled,clear:window.securityClear})''')
                    samples.append(dict(timeout_sec=t,observation_sec=p,observed_at_ms=sample['at'],recipient_visible='0000000123' in sample['body'],amount_visible='1500' in sample['body'] or '1,500 RWF' in sample['body'],dummy_pin_visible='2468' in sample['body'],input_enabled=sample['editable'],dom_clearance_at_ms=sample['clear'],screen_text=sample['text'].replace('\n',' | '),evidence_type='automated_desktop_chromium_dom'))
                await page.locator('#phone').screenshot(path=str(out/f'expired_{t}.png'))
                with sqlite3.connect(db) as conn:
                    row=conn.execute("SELECT s.id,e.at,e.data FROM sessions s JOIN events e ON s.id=e.session_id WHERE s.subject=? AND e.kind='prompt_visible' AND e.screen='review'",(ident,)).fetchone()
                    end=conn.execute('SELECT ended_at,outcome FROM sessions WHERE id=?',(row[0],)).fetchone()
                    payments=conn.execute('SELECT count(*) FROM payments WHERE session_id=?',(row[0],)).fetchone()[0]
                anchor_server=row[1]; deadline=json.loads(row[2])['deadline']; clear=samples[-1]['dom_clearance_at_ms'];
                for r in samples: r['observed_elapsed_ms']=r['observed_at_ms']-anchor_server
                passed=all((r['recipient_visible']==(r['observation_sec']<t) and r['amount_visible']==(r['observation_sec']<t) and not r['dummy_pin_visible'] and r['input_enabled']==(r['observation_sec']<t)) for r in samples) and clear is not None and end[1]=='user_timeout' and payments==0 and not errors
                await ctx.close()
                return dict(timeout_sec=t,server_expiry_overhead_ms=end[0]-deadline,dom_clearance_after_deadline_ms=clear-deadline if clear is not None else None,passed=bool(passed),payment_count=payments,page_errors=errors),samples
            results=await asyncio.gather(*(trial(t) for t in (30,45,60)))
            await browser.close(); await api.dispose()
        rows=[r for _,samples in results for r in samples]; summaries=[r for r,_ in results]; write_csv(out/'browser_observations.csv',rows)
        summary={'scope':'automated local desktop Chromium DOM observations; not physical Android, human, or carrier validation','cases':summaries,'passed':sum(r['passed'] for r in summaries),'total':len(summaries),'clearance_tolerance_status':'not predefined; report observed delays only'}
        (out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2),flush=True)
        return summary['passed']==summary['total']
    finally:
        server.terminate(); server.wait(timeout=5)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True);a=p.parse_args();raise SystemExit(0 if asyncio.run(execute(a.output)) else 1)
