import {requestId} from '/studio-request-id.js';
/* Script-linked image assets and the installed multi-shot canvas share one owner. */
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function createStudioAssets({toast,refresh,openView,openCanvas}) {
  const state={active:false,projects:[],scripts:[],items:[],jobs:[],projectId:'',selected:new Set(),workflow:'',workflows:[],busy:false,loading:false};
  const post=body=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  async function request(path,options={}){const response=await fetch(path,{cache:'no-store',...options});const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'操作失败，请稍后重试');return data;}
  const project=()=>state.projects.find(p=>p.id===state.projectId);
  async function load(){
    const [library,assets,canvas,jobs,workflows]=await Promise.all([request('/studio-api/library'),request('/studio-api/canvas/assets'),request('/api/h3-canvas'),request('/studio-api/accounts/jobs'),request('/studio-api/accounts/workflows')]);
    state.scripts=library.scripts;state.items=assets.items;state.projects=canvas.files.canvas.projects;state.jobs=jobs.items;
    state.workflows=workflows.items.filter(w=>w.credits_per_second===0&&!w.reference_required);
    if(!state.workflow)state.workflow=state.workflows.find(w=>w.id.startsWith('API-B18'))?.id||state.workflows[0]?.id||'';
    if(!project())state.projectId=state.projects[0]?.id||'';
    state.loading=false;if(state.active)refresh();
  }
  async function fromScript(scriptId){
    const data=await request('/studio-api/canvas/import-script',post({script_id:scriptId}));state.projectId=data.project.id;state.selected.clear();openView();
  }
  function render(){
    const p=project();const nodes=(p?.nodes||[]).filter(n=>n.type==='api');
    const source=state.scripts.find(s=>s.id===p?.script_id);
    return `<div class="ca-workspace"><header class="ws-heading"><div><span class="ws-eyebrow">STORY ASSETS</span><h1>故事里的每一帧，都有归属。</h1><p>剧本 → 镜头 → 资产图 → 批量生成板。生成的图片自动回填到对应镜头。</p></div><div class="ca-actions"><label class="ws-button ca-upload">上传参考图<input data-ca-upload type="file" accept="image/png,image/jpeg,image/webp" multiple hidden></label><button class="ws-button" data-ca="refresh">刷新</button></div></header>
      <section class="ws-panel ca-toolbar"><label class="ws-label">从剧本导入<select data-ca-script><option value="">选择剧本，生成镜头资产清单</option>${state.scripts.map(s=>`<option value="${esc(s.id)}">${esc(s.title)}</option>`).join('')}</select></label><label class="ws-label">当前画布<select data-ca-project><option value="">选择画布</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${p.id===state.projectId?'selected':''}>${esc(p.title)}</option>`).join('')}</select></label><button class="ws-button ws-primary" data-ca="canvas" ${!p?'disabled':''}>进入批量生成板 →</button></section>
      <header class="ca-section"><div><h2>${esc(p?.title||'镜头资产清单')}</h2><p>${source?'关联剧本：'+esc(source.title):'选择剧本或画布后，查看每个镜头的参考图片。'}</p></div><div class="ca-actions"><button class="ws-button" data-ca="select-all" ${!nodes.length?'disabled':''}>${state.selected.size===nodes.length&&nodes.length?'取消全选':'全选镜头'}</button><select data-ca-workflow aria-label="资产图工作流">${state.workflows.map(w=>`<option value="${esc(w.id)}" ${state.workflow===w.id?'selected':''}>${esc(w.id.replace(/^API-/,''))}</option>`).join('')}</select><button class="ws-button ws-primary" data-ca="generate" ${state.busy||!state.selected.size||!state.workflow?'disabled':''}>为选中 ${state.selected.size} 个镜头生成资产图</button></div></header>
      <p class="ws-helper">选择1–20个镜头批量生图，使用当前5090队列；完成后自动成为该镜头的参考图。视频生成仍为每秒2积分。</p>
      <div class="ca-scenes">${nodes.map((n,index)=>{const images=state.items.filter(a=>a.links.some(l=>l.project_id===p.id&&l.scene_id===n.id));const jobs=state.jobs.filter(j=>j.context?.project_id===p.id&&j.context.scene_id===n.id);const pending=jobs.filter(j=>['queued','submitting','running'].includes(j.status));const error=jobs.find(j=>j.status==='failed');return `<article class="ca-scene ${state.selected.has(n.id)?'selected':''}"><label class="ca-scene-title"><input type="checkbox" data-ca-select="${esc(n.id)}" ${state.selected.has(n.id)?'checked':''}><strong>镜头 ${index+1}</strong><span>${pending.length?'生图排队 / 生成中':images.length?images.length+' 张资产图':'待生成资产图'}</span></label><p class="ca-prompt">${esc(n.prompt)}</p><div class="ca-scene-images">${images.map(a=>`<a href="${esc(a.url)}" target="_blank" rel="noopener"><img src="${esc(a.url)}" loading="lazy" alt="${esc(a.name)}"></a>`).join('')||'<div class="ca-placeholder">资产图完成后自动关联到这里<br>也可从下方素材库选择参考图</div>'}</div>${error&&!pending.length?`<p class="mb-error">${esc(error.error||'生成失败，请重试')}</p>`:''}</article>`;}).join('')||`<div class="ws-empty"><h3>${state.loading?'正在读取素材…':'先选择一份剧本'}</h3><p>按场景标题或空行拆分多个镜头，保留各镜头的描述和参考图。</p></div>`}</div>
      <header class="ca-section"><div><h2>我的参考图素材库 <small>${state.items.length}</small></h2><p>上传图、工作流产出和API生成图统一保存在当前账号。</p></div><label class="ws-label">放入镜头<select data-ca-bind-scene><option value="">选择当前画布的镜头</option>${nodes.map((n,i)=>`<option value="${esc(n.id)}">镜头 ${i+1} · ${esc(n.prompt.slice(0,22))}</option>`).join('')}</select></label></header>
      <div class="ca-assets">${state.items.map(a=>`<article><a href="${esc(a.url)}" target="_blank" rel="noopener"><img src="${esc(a.url)}" alt="${esc(a.name)}" loading="lazy"></a><strong title="${esc(a.name)}">${esc(a.name)}</strong><button class="ws-button" data-ca-bind="${a.id}" ${!nodes.length?'disabled':''}>放入所选镜头</button></article>`).join('')||'<p class="ws-helper">还没有参考图。拖入图片、点击上传，或为剧本镜头生成资产图。</p>'}</div></div>`;
  }
  async function upload(files){if(!files.length)return;if(files.length>20)throw Error('每次最多上传20张图片');state.busy=true;try{for(const file of files){const body=new FormData();body.append('file',file);await request('/studio-api/accounts/upload',{method:'POST',body});}await load();toast(`已保存 ${files.length} 张参考图，可放入镜头`);}finally{state.busy=false;}}
  document.addEventListener('change',async e=>{if(!e.target.closest('.ca-workspace'))return;try{
    if(e.target.matches('[data-ca-script]')&&e.target.value)await fromScript(e.target.value);
    if(e.target.matches('[data-ca-project]')){state.projectId=e.target.value;state.selected.clear();refresh();}
    if(e.target.matches('[data-ca-select]')){e.target.checked?state.selected.add(e.target.dataset.caSelect):state.selected.delete(e.target.dataset.caSelect);refresh();}
    if(e.target.matches('[data-ca-workflow]'))state.workflow=e.target.value;
    if(e.target.matches('[data-ca-upload]'))await upload([...e.target.files]);
  }catch(error){toast(error.message);}});
  document.addEventListener('click',async e=>{const button=e.target.closest('[data-ca],[data-ca-bind]');if(!button)return;try{
    if(button.dataset.caBind){const scene=document.querySelector('[data-ca-bind-scene]').value;if(!scene)throw Error('请先在“放入镜头”选择镜头');await request('/studio-api/canvas/bind',post({asset_id:button.dataset.caBind,project_id:state.projectId,scene_id:scene}));await load();toast('参考图已放入镜头，进入批量生成板即可看到');return;}
    if(button.dataset.ca==='refresh')await load();
    if(button.dataset.ca==='canvas')await openCanvas(state.projectId);
    if(button.dataset.ca==='select-all'){const nodes=(project()?.nodes||[]).filter(n=>n.type==='api');state.selected=state.selected.size===nodes.length?new Set():new Set(nodes.map(n=>n.id));refresh();}
    if(button.dataset.ca==='generate'){
      if(state.busy)return;if(!state.selected.size||state.selected.size>20)throw Error('请选择1–20个镜头');
      state.busy=true;button.disabled=true;state.retryKey ||= requestId();
      try{const result=await request('/studio-api/canvas/image-jobs',post({project_id:state.projectId,workflow_id:state.workflow,scene_ids:[...state.selected],idempotency_key:state.retryKey}));state.retryKey=null;state.selected.clear();toast(`已提交 ${result.items.length} 个资产图任务，完成后自动关联镜头`);await load();}finally{state.busy=false;refresh();}
    }
  }catch(error){toast(error.message);}});
  document.addEventListener('dragover',e=>{if(e.target.closest('.ca-workspace'))e.preventDefault();});
  document.addEventListener('drop',e=>{if(!e.target.closest('.ca-workspace'))return;e.preventDefault();upload([...e.dataTransfer.files]).catch(error=>toast(error.message));});
  setInterval(()=>{if(state.active&&!state.busy&&!document.querySelector('dialog[open]')&&!document.activeElement?.closest('.ca-workspace select'))load().catch(()=>{});},6000);
  return {state,render,fromScript,async enter(){state.active=true;state.loading=true;await load();}};
}
