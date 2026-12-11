const $=s=>document.querySelector(s);
const fmt=(v,d=1)=>v==null?'—':Number(v).toFixed(d);
const sec=v=>v==null?'—':fmt(v/1000,2);
function table(target,heads,rows){
 const el=$(target);const t=document.createElement('table');const h=t.createTHead().insertRow();heads.forEach(x=>{const c=document.createElement('th');c.textContent=x;h.append(c);});const b=t.createTBody();
 for(const row of rows){const tr=b.insertRow();row.forEach(x=>{tr.insertCell().textContent=x??'—';});}el.replaceChildren(t);
 if(!rows.length){const p=document.createElement('p');p.textContent='No registered observations yet.';el.append(p);}
}
function metric(label,value){const d=document.createElement('div');const s=document.createElement('span');s.textContent=label;const v=document.createElement('strong');v.textContent=value;d.append(s,v);return d;}
function chart(rows,field,title,unit){
 const f=document.createElement('figure');const cap=document.createElement('figcaption');cap.textContent=title;f.append(cap);
 const canvas=document.createElement('canvas');canvas.width=600;canvas.height=230;canvas.setAttribute('aria-label',title);f.append(canvas);
 const ctx=canvas.getContext('2d');const values=rows.filter(r=>r[field]!=null);const xmax=Math.max(1,...rows.map(r=>r.sequence));const ymax=unit==='%'?100:Math.max(1,...values.map(r=>r[field]/1000))*1.1;
 ctx.font='12px sans-serif';ctx.fillStyle='#52635b';ctx.strokeStyle='#ccd5cf';
 for(let i=0;i<=4;i++){let y=195-i*40;ctx.beginPath();ctx.moveTo(50,y);ctx.lineTo(580,y);ctx.stroke();ctx.fillText((ymax*i/4).toFixed(1),4,y+4);}
 ctx.fillText(unit,8,15);ctx.fillText('Closed trial sequence',235,224);
 [30,45,60].forEach((timeout,i)=>{ctx.strokeStyle=['#246e63','#93682d','#526eb1'][i];ctx.fillStyle=ctx.strokeStyle;ctx.fillText(timeout+'s',65+i*60,15);let started=false;ctx.beginPath();
 for(const r of rows.filter(r=>r.timeout_s===timeout)){if(r[field]==null){started=false;continue;}const x=50+(r.sequence-1)/Math.max(1,xmax-1)*530;const y=195-(unit==='%'?r[field]:r[field]/1000)/ymax*160;if(!started){ctx.moveTo(x,y);started=true;}else ctx.lineTo(x,y);}ctx.stroke();
 for(const r of values.filter(r=>r.timeout_s===timeout)){ctx.beginPath();ctx.arc(50+(r.sequence-1)/Math.max(1,xmax-1)*530,195-(unit==='%'?r[field]:r[field]/1000)/ymax*160,3,0,Math.PI*2);ctx.fill();}});
 if(!values.length){const p=document.createElement('p');p.textContent='No eligible observations yet.';f.append(p);}return f;
}
export function setupStudy(api){let latest=null;let busy=false;let generation=0;
 function render(){if(!latest)return;const o=latest.overall;$('#study-metrics').replaceChildren(metric('Participants',o.participants),metric('Assigned / started / closed',`${o.assigned} / ${o.started} / ${o.closed}`),metric('Correct completion',o.completion_pct==null?'—':`${fmt(o.completion_pct)}% (${o.completed}/${o.closed})`),metric('Median successful time',o.successful_time.median==null?'—':sec(o.successful_time.median)+' s'),metric('Timeouts / cancelled',`${o.timeouts} / ${o.cancelled}`),metric('Feedback received',`${o.feedback_n} / ${o.closed}`));
 const groups=latest.groups.filter(g=>g.dimension===$('#study-dimension').value);
 table('#study-groups',['Group','People','Assigned','Started','Closed','Correct','Completion %','Timeout','Cancelled','Wrong transfer','Active','Not started'],groups.map(g=>[g.group,g.participants,g.assigned,g.started,g.closed,g.completed,fmt(g.completion_pct),g.timeouts,g.cancelled,g.wrong_transfers,g.active,g.not_started]));
 table('#study-timings',['Group','Success time n','Mean s','Median s','SD s','IQR s','P90 s','P95 s','All closed median s','Submitted prompt total median s','Delivered infra total median s','Mean errors','Rejected replies %','Review restarts','Mean observed corrections (n)','Ease median (n)','Pressure median (n)','Confidence median (n)'],groups.map(g=>[g.group,g.successful_time.n,sec(g.successful_time.mean),sec(g.successful_time.median),sec(g.successful_time.sd),sec(g.successful_time.iqr),sec(g.successful_time.p90),sec(g.successful_time.p95),sec(g.session_time.median),sec(g.prompt_time_total.median),sec(g.infrastructure_time.median),fmt(g.errors.mean),fmt(g.error_rate_pct),g.review_restarts,`${fmt(g.corrections.mean)} (${g.corrections.n})`,`${fmt(g.ease.median)} (${g.ease.n})`,`${fmt(g.pressure.median)} (${g.pressure.n})`,`${fmt(g.confidence.median)} (${g.confidence.n})`]));
 const trendRows=latest.trends.filter(r=>r.cohort===$('#study-trend-cohort').value);
 $('#study-trends').replaceChildren(chart(trendRows,'completion_moving_pct','Rolling correct completion','%'),chart(trendRows,'successful_time_moving_ms','Rolling successful session time','s'));
 table('#study-prompts',['Timeout / experience / prompt','Replies','Rejected replies','Timeouts','Mean response s','Median s','P90 s'],latest.prompts.map(p=>[p.group,p.replies,p.errors,p.timeouts,sec(p.response.mean),sec(p.response.median),sec(p.response.p90)]));
 table('#study-paired',['Experience','Complete sets','30 → 45 pp','45 → 60 pp','30 → 60 pp'],latest.paired.map(p=>[p.group,p.n,fmt(p.gain_30_45_pp),fmt(p.gain_45_60_pp),fmt(p.gain_30_60_pp)]));
 table('#study-records',['Participant','Age','Experience','Position','Timeout s','Phase','Outcome','Correct','Session s','Transaction ref','Payment status','Amount RWF','Feedback'],latest.trials.map(r=>[r.participant_id,r.age_group,r.experience,r.position,r.timeout_s,r.phase??'not started',r.outcome,r.completed==null?'—':r.completed?'yes':'no',sec(r.session_ms),r.payment_reference,r.payment_status,r.paid_amount,r.feedback_at?'recorded':'—']));
 table('#study-drills',['Timeout / screen','Completed exposure marks','Mean s','Median s','Max s'],latest.drills.map(g=>[g.group,g.observed_exposure.n,sec(g.observed_exposure.mean),sec(g.observed_exposure.median),sec(g.observed_exposure.max)]));
 $('#study-quality').textContent=JSON.stringify({terminal_outcomes:latest.outcomes,skipped_feedback:o.feedback_skipped,missing_feedback:o.closed-o.feedback_n-o.feedback_skipped,observed_correction_replies:o.correction_observations,total_submitted_replies:o.submitted_replies,excluded_sessions_by_purpose:latest.exclusions},null,2);
 }
 async function update(){if(busy)return;busy=true;const current=generation;try{const data=await api('study');if(current!==generation)return;latest=data;render();$('#study-status').textContent='Statistics refreshed from SQLite.';}catch(e){if(current===generation)$('#study-status').textContent='Unable to load study statistics: '+e.message;}finally{busy=false;}}
 $('#study-refresh').addEventListener('click',update);$('#study-dimension').addEventListener('change',render);$('#study-trend-cohort').addEventListener('change',render);
 $('#study-entry-form').addEventListener('submit',async e=>{e.preventDefault();const f=e.currentTarget;try{const r=await api('study/entry',{protocol_confirmed:f.elements.protocol.checked});$('#study-entry-url').value=location.origin+'/register#'+new URLSearchParams({entry:r.entry});$('#study-entry-message').textContent='Copy this private registration link for one participant.';}catch(error){$('#study-entry-message').textContent=error.message;}});
 return {update,clear(){generation++;latest=null;$('#study-entry-url').value='';$('#study-entry-message').textContent='';for(const id of ['study-metrics','study-groups','study-timings','study-trends','study-prompts','study-paired','study-records','study-drills','study-quality'])$('#'+id).replaceChildren();}};
}
