"""Offline, read-only security report; no live services or external dependencies."""
from html import escape

def table(rows,cols):
    return '<table><thead><tr>'+''.join('<th>'+escape(c.replace('_',' '))+'</th>' for c in cols)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+escape(str(r.get(c,'')))+'</td>' for c in cols)+'</tr>' for r in rows)+'</tbody></table>'

def render(out,summary,obs,controls):
    grouped=[]
    for t in (30,45,60):
        for p in (15,35,50,65):
            rows=[r for r in obs if r['timeout_sec']==t and r['observation_sec']==p and r['mode']=='passive']
            grouped.append(dict(timeout_sec=t,observation_sec=p,n=len(rows),server_active=sum(r['server_active'] for r in rows),server_payload_has_fields=sum(r['server_fields_count']>0 for r in rows),handset_observations=0))
    body='''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>USSD security verification</title><style>body{font:16px system-ui,sans-serif;max-width:960px;margin:40px auto;padding:0 20px;color:#172b3d;background:#f5f7fa}h1{font-size:28px}section{background:white;padding:20px;margin:20px 0;border-radius:8px;overflow:auto}table{width:100%;border-collapse:collapse;font-size:14px}th,td{padding:9px;text-align:left;border-bottom:1px solid #ddd}th{background:#e8eff6}small{color:#526479}</style><h1>USSD security verification</h1>'''
    body+=f'<p>Evidence type: {escape(summary["evidence_type"])}. Backend checks: {summary["backend_passed"]}/{summary["backend_trials"]}; authorization and restart controls: {summary["controls_passed"]}/{summary["controls"]}.</p><p><strong>Handset visibility has not been observed.</strong> Server payload is not evidence of screen clearance. No field usability data have been imported. No combined optimum is inferred.</p>'
    body+='<section><h2>Backend timing</h2>'+table(summary['by_timeout'],list(summary['by_timeout'][0]))+'</section>'
    body+='<section><h2>Passive observations</h2>'+table(grouped,list(grouped[0]))+'</section>'
    body+='<section><h2>Additional controls</h2>'+table(controls,list(controls[0]))+'</section>'
    (out/'dashboard.html').write_text(body+'</html>',encoding='utf-8')
