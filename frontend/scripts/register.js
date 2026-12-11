const $=s=>document.querySelector(s);
const entry=new URLSearchParams(location.hash.slice(1)).get('entry');
const device=localStorage.getItem('luma.device')||crypto.randomUUID();
localStorage.setItem('luma.device',device);
const form=$('#registration');
async function submit(payload){
  $('#registration-message').textContent='';
  const buttons=[...document.querySelectorAll('button')]; buttons.forEach(b=>b.disabled=true);
  try{
    const response=await fetch('/api/study/register',{method:'POST',headers:{'Content-Type':'application/json','X-USSD-Device':device},body:JSON.stringify({entry,...payload})});
    const data=await response.json();if(!response.ok)throw new Error(data.message||data.error);
    sessionStorage.setItem('luma.study.entry',entry);
    if(data.complete){form.hidden=true;$('#resume').hidden=true;$('#registration-message').textContent='Study complete. Thank you. / Murakoze.';return;}
    location.assign('/#'+new URLSearchParams({launch:data.launch}));
  }catch(error){$('#registration-message').textContent=error.message;}finally{buttons.forEach(b=>b.disabled=false);}
}
if(entry){form.hidden=false;$('#resume').hidden=false;$('#entry-info').textContent='Complete this form once, or resume an existing registration on this browser.';}
form.addEventListener('submit',e=>{e.preventDefault();const f=form.elements;submit({age_group:f.age_group.value,experience:f.experience.value,language:f.language.value,adult:f.adult.checked,consent:f.consent.checked});});
$('#resume').addEventListener('click',()=>submit({}));
