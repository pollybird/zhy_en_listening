// 通用工具函数
function toast(msg){
  let t = document.getElementById('toast');
  if(!t){t=document.createElement('div');t.id='toast';t.className='toast';document.body.appendChild(t);}
  t.textContent=msg;t.classList.add('show');
  clearTimeout(t._timer);t._timer=setTimeout(()=>t.classList.remove('show'),2200);
}

async function api(url, opts={}){
  const cfg = Object.assign({headers:{}}, opts);
  if(cfg.body && !(cfg.body instanceof FormData)){
    cfg.headers['Content-Type']='application/json';
    if(typeof cfg.body!=='string') cfg.body=JSON.stringify(cfg.body);
  }
  cfg.headers['X-Requested-With']='XMLHttpRequest';
  const res = await fetch(url, cfg);
  let data={};
  try{ data = await res.json(); }catch(e){ data={code:res.status,msg:'请求异常'}; }
  if(res.status===401){ location.href='/login'; throw new Error('未登录'); }
  return {status:res.status, data};
}

async function logout(){
  await api('/api/auth/logout',{method:'POST'});
  location.href='/login';
}

function esc(s){
  if(s===null||s===undefined) return '';
  return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}
