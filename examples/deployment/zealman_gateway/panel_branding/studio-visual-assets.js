const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const categories={all:'全部设定',character:'人物设定',location:'空间设定',prop:'物件设定'};
const views={front:'正面',side:'侧面',back:'背面',closeup:'头部特写'};
const stageSizes={'16:9':'1536x1024','9:16':'1024x1536','1:1':'1024x1024','4:3':'1024x768','3:4':'768x1024','2:3':'1024x1536','3:2':'1536x1024','21:9':'1792x768'};
const pending=new Set(['queued','preparing','submitting','running']);
export function createVisualAssets({state,project,request,send,modal,load,refresh,toast,saveAssets,action,imageModels}){
 const ui={category:'all',filter:'all',query:'',detail:'',layout:'grid',sort:'default',inspect:{},external:{},source:'gpu'};
 let imageMap=new Map();
 const item=()=>state.assets.find(a=>a.key===ui.detail);
 const image=id=>id?(imageMap.get(id)||state.items.find(i=>i.id===id)):undefined;
 const count=a=>(project()?.nodes||[]).filter(n=>(n.asset_keys||[]).includes(a.key)).length;
 const jobs=a=>state.jobs.filter(j=>j.context?.project_id===state.projectId&&j.context.asset_key===a.key);
 const selectedAll=rows=>rows.length>0&&rows.every(row=>state.selected.has(row.key));
 function show(){const q=ui.query.toLowerCase();let rows=state.assets.filter(a=>(ui.category==='all'||a.kind===ui.category)&&(!q||(a.name+' '+a.description+' '+(a.aliases||[]).join(' ')).toLowerCase().includes(q))&&(ui.filter==='all'||(ui.filter==='ready'?a.image_ids?.length:!a.image_ids?.length)));if(ui.sort==='name')rows.sort((a,b)=>a.name.localeCompare(b.name,'zh'));if(ui.sort==='used')rows.sort((a,b)=>count(b)-count(a));return rows;}
 const label=(job)=>job?.status==='queued'?('排队 '+(job.queue_position??job.position??'')+(Number.isFinite(job.estimated_wait_seconds)?' · 约 '+job.estimated_wait_seconds+' 秒':'')):
  ({running:'出图中',preparing:'准备中',submitting:'提交中',retrying:'限流重试中',done:'已完成',failed:'失败'})[job?.status]||'';
 function options(){
  const groups=new Map();
  for(const workflow of state.workflows){
   if(!groups.has(workflow.group))groups.set(workflow.group,[]);
   groups.get(workflow.group).push(workflow);
  }
  return '<option value="">按资产类型选择（角色默认 T4）</option>'+[...groups].map(([group,workflows])=>`<optgroup label="${esc(group||'生图')}">${workflows.map(w=>`<option value="${esc(w.id)}" ${state.workflow===w.id?'selected':''}>${esc(w.title||w.id)} · ${esc(w.status||'')} · ${w.estimated_seconds!=null?w.estimated_seconds+' 秒':'待测速'}</option>`).join('')}</optgroup>`).join('');
 }
 function focusAsset(kind,key){
  ui.category=kind||'all';ui.query='';ui.filter='all';ui.detail=key||'';
  refresh();
  if(!key){document.querySelector('[data-pd=add-asset]')?.focus();return;}
  [...document.querySelectorAll('[data-va-card]')].find(el=>el.dataset.vaCard===key)?.scrollIntoView({block:'nearest'});
 }
 function externalImage(a){
  const source=state.imageProviders||[];
  if(!source.length){imageModels?.();toast('请先添加一个外部图像 API 分组',true);return;}
  const projectId=state.projectId, key=projectId+':'+a.key;
  const dialog=modal('API 生图 · '+a.name,`<p class="ws-helper">生成结果直接保存到当前设定卡。费用由所选供应商结算。</p>
    <label class="ws-label">API 模型<select name="selection">${source.flatMap((p,i)=>p.models.map((m,j)=>`<option value="${i}:${j}">${esc(p.name+' · '+m)}</option>`)).join('')}</select></label>
    <label class="ws-label">画幅<select name="ratio">${window.__LICHTV_RATIOS__.map(r=>`<option value="${r.w}:${r.h}" ${r.w===r.h?'selected':''}>${esc(r.label)}</option>`).join('')}</select></label>
    <label class="ws-label">自定义画面描述<textarea name="prompt" rows="4" maxlength="10000" placeholder="留空使用资产设定、项目风格及角色三视图要求"></textarea></label>
    <footer><button type="submit" class="ws-button ws-primary">提交 API 生图</button></footer>`,async form=>{
    if(state.projectId!==projectId)throw Error('请先回到原项目');
    if(state.dirty)await saveAssets();
    const [i,j]=form.elements.selection.value.split(':').map(Number);
    const provider=source[i], model=provider?.models[j];
    if(!model)throw Error('请选择 API 模型');
    const job=await request('/studio-api/production/external-asset-jobs',send({project_id:projectId,asset_key:a.key,
     provider_id:provider.id,model,size:stageSizes[form.elements.ratio.value],prompt:form.elements.prompt.value}));
    ui.external[key]=job;refresh();
    toast('已提交到外部生图队列');
    pollExternal(key,job.id);
  });
  return dialog;
 }
 async function pollExternal(key,id){
  for(let i=0;i<180;i++){
   await new Promise(resolve=>setTimeout(resolve,3500));
   if(ui.external[key]?.id!==id)return;
   let job;
   try{job=await request('/studio-api/production/external-asset-jobs/'+id);}
   catch(error){if(i<3)continue;ui.external[key]={id,status:'failed',error:error.message};break;}
   const old=ui.external[key];ui.external[key]=job;
   const update=state.active&&state.view==='asset-plan'&&key.startsWith(state.projectId+':')&&!state.dirty&&!document.querySelector('dialog[open]')&&!document.activeElement?.closest('.va-studio input,.va-studio textarea,.va-studio select');
   if(update&&(old.status!==job.status||old.position!==job.position)){
    if(job.status==='done')await load(true).catch(()=>{});
    else refreshPolling();
   }
   if(job.status==='done'||job.status==='failed')return;
  }
  if(state.active&&state.view==='asset-plan'&&!state.dirty)refreshPolling();
 }
 function render(){
  imageMap=new Map((state.items||[]).map(i=>[i.id,i]));
  const p=project(),ready=state.assets.filter(a=>a.image_ids?.length).length,missingCount=state.assets.length-ready,rows=show();if(!rows.some(a=>a.key===ui.detail))ui.detail=rows[0]?.key||'';const a=item();
  return `<div class="va-studio"><header class="ws-heading"><div><span class="ws-eyebrow">VISUAL ATELIER</span><h1>让故事，有自己的面孔。</h1><p>剧本拆成设定，也可以从一张图、几句话开始。</p></div><div class="pd-actions"><button class="ws-button" data-va="new-project">新建图片空间</button><button class="ws-button" data-pd="models">文本模型设置</button><button class="ws-button ws-primary" data-pd="storyboard" ${!p?'disabled':''}>继续编排镜头 →</button></div></header>
  <div class="ws-panel va-project"><label class="ws-label">工作项目<select data-pd-project><option value="" ${state.projects.length?'disabled':''}>${state.projects.length?'选择项目':'暂无项目'}</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${p.id===state.projectId?'selected':''}>${esc(p.title||'未命名项目')}</option>`).join('')}</select></label><label class="ws-label">导入剧本设定<select data-pd-script><option value="">选择剧本，带入对应项目</option>${state.scripts.map(s=>`<option value="${esc(s.id)}" ${s.id===p?.script_id?'selected':''}>${esc(s.title||'未命名剧本')}</option>`).join('')}</select></label><span><b>${esc(p?.visual_style?.name||'写实电影')}</b><small class="pd-save-state">${state.dirty?'有未保存编辑':'已同步到当前账号'}</small></span></div>
  <div class="va-layout"><aside class="va-categories"><span class="ws-eyebrow">设定档案</span><h2>视觉资产库</h2>${Object.entries(categories).map(([key,label])=>`<button class="${ui.category===key?'active':''}" data-va-category="${key}">${label}<span>${key==='all'?state.assets.length:state.assets.filter(a=>a.kind===key).length}</span></button>`).join('')}<section class="va-progress"><span>参考图就绪</span><strong>${state.assets.length?Math.round(ready/state.assets.length*100):0}%</strong><progress max="${state.assets.length||1}" value="${ready}"></progress><small>${ready} / ${state.assets.length} 项已配图</small></section><button class="ws-button ws-primary" data-pd="plan-assets" ${state.busy||!p?.script_id?'disabled':''}>Skill 拆解剧本</button><button class="ws-button" data-va="generate-missing" ${state.busy||!p||!missingCount?'disabled':''} title="${state.busy?'任务正在提交，请稍候':!missingCount&&state.assets.length?'全部设定已有参考图':''}">${state.busy?'提交中…':!missingCount&&state.assets.length?'已全部配图':`补齐待出图设定${missingCount?` (${missingCount})`:''}`}</button><small>拆解文字不会自动生图。图片任务使用现有GPU队列。</small></aside>
  <main class="va-catalog"><div class="va-search"><input data-va-search placeholder="查找名称、别称、外观描述…" value="${esc(ui.query)}" aria-label="搜索视觉资产"><select data-va-sort aria-label="资产排序"><option value="default" ${ui.sort==='default'?'selected':''}>默认顺序</option><option value="name" ${ui.sort==='name'?'selected':''}>按名称</option><option value="used" ${ui.sort==='used'?'selected':''}>按引用次数</option></select><button class="ws-button" data-va="layout">${ui.layout==='grid'?'列表':'网格'}</button></div><div class="va-filters">${[['all','全部'],['ready','已配参考'],['missing','待配参考']].map(([key,name])=>`<button data-va-filter="${key}" class="${ui.filter===key?'active':''}">${name}</button>`).join('')}<button class="ws-button" data-pd="add-asset" ${!p?'disabled':''}>＋ 新建设定</button></div><div class="va-batch"><button class="ws-button" data-va="select-visible" ${rows.length?'':'disabled'}>${selectedAll(rows)?'取消勾选当前结果':'勾选当前结果'}</button><button class="ws-button" data-pd="save-assets" ${!p?'disabled':''}>保存编辑</button><button class="ws-button ws-primary" data-pd="generate-assets" ${state.busy||!state.selected.size?'disabled':''} title="${state.busy?'任务正在提交，请稍候':!state.selected.size?'请先勾选要生成的设定':''}">${state.busy?'正在提交任务…':`生成已选 ${state.selected.size} 项`}</button></div>
  <div class="va-grid ${ui.layout==='list'?'va-list':''}">${rows.map(a=>{const im=image(a.view_images?.turnaround||a.image_ids?.at(-1)),job=jobs(a).find(j=>pending.has(j.status));return `<article data-va-card="${esc(a.key)}" class="va-card ${ui.detail===a.key?'active':''}"><button class="va-cover" data-va-detail="${a.key}">${im?`<img src="${esc(im.url)}" alt="${esc(a.name)}" loading="lazy">`:`<div class="va-placeholder"><span>${a.kind==='character'?'◉':a.kind==='location'?'⌂':'◇'}</span>等待第一张设定图</div>`}<small>${job?(job.status==='queued'?(job.queue_position?'排队 '+job.queue_position:'排队中'):'生成中'):im?'已有参考':'尚未配图'}</small></button><div class="va-card-body"><label><input type="checkbox" data-pd-select="${a.key}" ${state.selected.has(a.key)?'checked':''}><b>${esc(a.name)}</b></label><span>${count(a)} 镜头引用</span><p>${esc(a.description)}</p><button class="ws-button" data-va-detail="${a.key}">查看与编辑 →</button></div></article>`;}).join('')||`<div class="ws-empty"><h3>${state.assets.length?'没有匹配的设定':'先为故事建立设定'}</h3><p>选择剧本用Skill拆解，或新建图片空间，直接添加人物、空间与物件。</p><button class="ws-button" data-va="new-project">从空白开始</button></div>`}</div></main>
  <aside class="va-detail">${a?details(a):'<h3>设定详情</h3><p>选择一项，编辑提示词和参考图。</p>'}</aside></div></div>`;
 }
 function details(a){const current=image(ui.inspect[a.key]||a.view_images?.turnaround||a.image_ids?.at(-1)),history=jobs(a),external=ui.external[state.projectId+':'+a.key],uniqueIds=[...new Set([...(a.image_ids||[])].reverse())].slice(0,40);return `<header><span class="ws-eyebrow">${categories[a.kind]}</span><b>${count(a)} 个镜头引用</b></header>${current?`<a href="${esc(current.url)}" target="_blank" rel="noopener"><img class="va-detail-cover" src="${esc(current.url)}" alt="${esc(a.name)}"></a>`:'<div class="va-detail-cover va-placeholder">你的第一张设定图</div>'}<label class="ws-label">设定名称<input data-pd-asset="${a.key}" data-field="name" value="${esc(a.name)}" maxlength="120"></label><label class="ws-label">外观设定<textarea data-pd-asset="${a.key}" data-field="description" rows="5" maxlength="6000">${esc(a.description)}</textarea></label><label class="ws-label">静态生图提示词<textarea data-pd-asset="${a.key}" data-field="prompt" rows="5" maxlength="12000" placeholder="留空则使用外观设定；项目画风自动加入">${esc(a.prompt||'')}</textarea></label><div class="pd-actions"><button class="ws-button" data-va="copy">复制描述</button><button class="ws-button" data-pd="save-assets">保存</button><button class="ws-button" data-pd-remove="${a.key}">移除此项</button></div>
 <h3>输入参考 · ${(a.reference_ids||[]).length} / 9</h3><div class="va-reference">${(a.reference_ids||[]).map(id=>{const im=image(id);return im?`<div><img src="${esc(im.url)}" alt="参考图"><button data-va-remove-ref="${id}" aria-label="移除输入参考">×</button></div>`:'';}).join('')}</div><label class="ws-button pd-file">上传输入参考<input type="file" multiple hidden data-va-upload-reference accept="image/png,image/jpeg,image/webp"></label><select data-va-reference aria-label="复用素材作为输入参考"><option value="">从我的图片中选择</option>${state.items.map(i=>`<option value="${i.id}">${esc(i.name)}</option>`).join('')}</select>
 <div class="pd-actions"><button type="button" class="ws-button ${ui.source==='gpu'?'ws-primary':''}" data-va="mode-gpu">ComfyUI 工作流</button><button type="button" class="ws-button ${ui.source==='api'?'ws-primary':''}" data-va="mode-api">API 生图</button></div>
 <div ${ui.source==='api'?'hidden':''}><label class="ws-label">图片工作流<select data-pd-workflow>${options()}</select></label><div class="va-size"><label>画幅<select data-va-ratio>${window.__LICHTV_RATIOS__.map(({key,label})=>`<option value="${key}" ${state.ratio===key?'selected':''}>${esc(label)}</option>`).join('')}</select></label><label>基础像素<select data-va-size>${[.4,1,2].map(n=>`<option value="${n}" ${state.megapixels===n?'selected':''}>${n} MP</option>`).join('')}</select></label></div>
 <small class="ws-helper">固定尺寸工作流使用其模板尺寸。角色三视图使用横向合图。</small><div class="pd-actions"><button type="button" class="ws-button ws-primary" data-va="generate-one" ${state.busy?'disabled':''}>${state.busy?'正在提交…':a.kind==='character'?'生成人物设定':'生成当前资产'}</button></div>
 <p class="ws-helper" role="status">${history.length?esc(label(history[0])||history[0].error||''):''}</p></div>
 <div ${ui.source==='gpu'?'hidden':''}><button type="button" class="ws-button ws-primary" data-va="external-one" ${external&&['queued','running','retrying'].includes(external.status)?'disabled':''}>提交外部 API 出图</button><p class="ws-helper" role="status">${esc(external?.error||label(external))}</p></div>
 ${a.kind==='character'?`<h3>角色视角</h3><div class="pd-actions">${a.view_images?.turnaround?`<button type="button" class="ws-button" data-va-look="${a.view_images.turnaround}">查看合图</button>`:''}${Object.entries(views).map(([key,title])=>a.view_images?.[key]?`<button type="button" class="ws-button" data-va-look="${a.view_images[key]}">${title}</button>`:`<button type="button" class="ws-button" data-va="view-${key}" ${!a.image_ids?.length?'disabled':''}>补 ${title}</button>`).join('')}</div>`:''}
 <h3>图片版本 · ${uniqueIds.length}</h3><div class="va-history">${uniqueIds.map(id=>{const im=image(id);return im?`<button data-va-primary="${id}" class="${id===a.image_ids.at(-1)?'active':''}"><img src="${esc(im.url)}" alt="历史设定图"><small>${id===a.view_images?.turnaround?'三视图':id===a.view_images?.side?'侧面':id===a.view_images?.back?'背面':id===a.image_ids.at(-1)?'当前参考':'设为当前'}</small></button>`:'';}).join('')}</div><label class="ws-button pd-file">上传成品设定<input data-pd-asset-upload="${a.key}" type="file" accept="image/png,image/jpeg,image/webp" hidden></label><select data-pd-image="${a.key}" aria-label="选择已有成品设定"><option value="">将已有图片设为成品参考</option>${state.items.map(i=>`<option value="${i.id}">${esc(i.name)}</option>`).join('')}</select><h3>生成记录</h3><div class="va-job-list">${history.slice(0,8).map(j=>`<div class="va-job"><b>${esc(j.workflow||'图片任务')}</b><small>${esc(({done:'已完成',queued:'排队中',running:'生成中',failed:'失败',cancelled:'已取消',review:'待核对',preparing:'准备参考',submitting:'提交中'})[j.status]||j.status)} · ${new Date(j.created_at*1000).toLocaleString()}</small>${j.error?`<p class="mb-error">${esc(j.error)}</p>`:''}</div>`).join('')||'<small>还没有生成任务</small>'}</div>`;}
 async function newProject(){const data=await request('/studio-api/production/styles');modal('创建图片空间',`<label class="ws-label">名称<input name="title" required maxlength="120" value="新的视觉设定"></label><label class="ws-label">画风<select name="style_id">${data.items.map(s=>`<option value="${s.id}">${esc(s.name)}</option>`).join('')}</select></label><p class="ws-helper">无需剧本即可创作图片；后续可在同一账号素材中复用。</p><footer><button type="submit" class="ws-button ws-primary">创建</button></footer>`,async form=>{const data=await request('/studio-api/production/image-project',send({title:form.elements.title.value,style_id:form.elements.style_id.value}));state.projectId=data.project.id;state.selected.clear();ui.detail='';await load();});}
 document.addEventListener('click',e=>{const el=e.target.closest('[data-va],[data-va-category],[data-va-filter],[data-va-detail],[data-va-primary],[data-va-look],[data-va-remove-ref]');if(!el)return;(async()=>{
  if(el.dataset.vaCategory){ui.category=el.dataset.vaCategory;refresh();return;}if(el.dataset.vaFilter){ui.filter=el.dataset.vaFilter;refresh();return;}if(el.dataset.vaDetail){ui.detail=el.dataset.vaDetail;refresh();return;}
  if(el.dataset.vaLook){ui.inspect[item().key]=el.dataset.vaLook;refresh();return;}
  if(el.dataset.va==='mode-api'||el.dataset.va==='mode-gpu'){ui.source=el.dataset.va.slice(5);refresh();return;}
  if(el.dataset.va==='external-one'){externalImage(item());return;}
  if(el.dataset.vaPrimary){if(state.dirty)await saveAssets();await request(`/studio-api/production/projects/${state.projectId}/assets/${item().key}/primary`,send({image_id:el.dataset.vaPrimary},'PUT'));await load();return;}
  if(el.dataset.vaRemoveRef){item().reference_ids=item().reference_ids.filter(id=>id!==el.dataset.vaRemoveRef);state.dirty=true;refresh();return;}
  if(el.dataset.va==='new-project'){await newProject();return;}if(el.dataset.va==='layout'){ui.layout=ui.layout==='grid'?'list':'grid';refresh();return;}if(el.dataset.va==='select-visible'){
   const rows=show(),remove=selectedAll(rows);
   for(const row of rows)if(remove)state.selected.delete(row.key);else state.selected.add(row.key);
   refresh();return;
  }
  if(el.dataset.va==='copy'){const text=item().prompt||item().description;if(navigator.clipboard)await navigator.clipboard.writeText(text);else{const input=document.createElement('textarea');input.value=text;document.body.append(input);input.select();document.execCommand('copy');input.remove();}toast('描述已复制');return;}
  if((el.dataset.va==='generate-one'||el.dataset.va?.startsWith('view-'))){const current=item();state.selected=new Set([current.key]);await action('generate-assets',el.dataset.va.startsWith('view-')?el.dataset.va.slice(5):current.kind==='character'&&(!state.workflow||/^API-(T4|C19)/.test(state.workflow))?'turnaround':undefined);return;}
  if(el.dataset.va==='generate-missing'){
   if(state.busy)return;
   const missing=state.assets.filter(a=>!a.image_ids?.length).map(a=>a.key);
   if(!missing.length){toast('所有设定已有参考图');return;}
   const batch=missing.slice(0,20);
   state.selected=new Set(batch);
   await action('generate-assets');
   if(missing.length>20)toast(`待出图设定共 ${missing.length} 项，已先提交前 20 项入队，剩余 ${missing.length-20} 项可继续点击补齐`);
  }
 })().catch(error=>toast(error.message,true));});
 document.addEventListener('input',e=>{if(!e.target.matches('[data-va-search]'))return;ui.query=e.target.value;const start=e.target.selectionStart;refresh();const field=document.querySelector('[data-va-search]');field?.focus();field?.setSelectionRange(start,start);});
 document.addEventListener('change',e=>{(async()=>{
  if(e.target.matches('[data-va-sort]')){ui.sort=e.target.value;refresh();}if(e.target.matches('[data-va-ratio]'))state.ratio=e.target.value;if(e.target.matches('[data-va-size]'))state.megapixels=Number(e.target.value);
  if(e.target.matches('[data-va-reference]')&&e.target.value){const a=item();a.reference_ids=[...new Set([...(a.reference_ids||[]),e.target.value])];if(a.reference_ids.length>9){a.reference_ids.pop();throw Error('最多9张输入参考');}state.dirty=true;refresh();}
  if(e.target.matches('[data-va-upload-reference]')){const key=item().key,files=[...e.target.files];if(files.length+(item().reference_ids||[]).length>9)throw Error('最多9张输入参考');state.busy=true;try{for(const file of files){const body=new FormData();body.append('file',file);const image=await request('/studio-api/accounts/upload',{method:'POST',body});const a=state.assets.find(a=>a.key===key);a.reference_ids=[...new Set([...(a.reference_ids||[]),image.asset_id])];state.dirty=true;}await saveAssets();await load();}finally{state.busy=false;refresh();}}
 })().catch(error=>toast(error.message,true));});
 function refreshPolling(){
  const current=document.querySelector('.va-studio');
  if(!current)return false;
  const template=document.createElement('template');
  template.innerHTML=render().trim();
  const next=template.content.firstElementChild;
  const detail=current.querySelector('.va-detail'), detailScroll=detail.scrollTop;
  for(const selector of ['.va-project','.va-categories','.va-batch']){
   const before=current.querySelector(selector),after=next.querySelector(selector);
   if(!before||!after)continue;
   if(selector==='.va-project'&&before.contains(document.activeElement))continue;
   if(before.outerHTML!==after.outerHTML)before.replaceWith(after.cloneNode(true));
  }
  const grid=current.querySelector('.va-grid'), desired=next.querySelector('.va-grid');
  const cards=new Map([...grid.children].map(el=>[el.dataset.vaCard,el]));
  for(const [index, updated] of [...desired.children].entries()){
   let card=cards.get(updated.dataset.vaCard);
   if(card&&updated.dataset.vaCard){
    card.className=updated.className;
    const cover=card.querySelector('.va-cover'),newCover=updated.querySelector('.va-cover');
    if(cover.firstElementChild.outerHTML!==newCover.firstElementChild.outerHTML){
     cover.firstElementChild.replaceWith(newCover.firstElementChild.cloneNode(true));
    }
    if(cover.lastElementChild.textContent!==newCover.lastElementChild.textContent){
     cover.lastElementChild.textContent=newCover.lastElementChild.textContent;
    }
    const body=card.querySelector('.va-card-body'),newBody=updated.querySelector('.va-card-body');
    if(body.outerHTML!==newBody.outerHTML)body.replaceWith(newBody.cloneNode(true));
   }else if(!card||card.outerHTML!==updated.outerHTML){
    const replacement=updated.cloneNode(true);
    if(card)card.replaceWith(replacement);
    card=replacement;
   }
   if(card!==grid.children[index])grid.insertBefore(card,grid.children[index]||null);
   cards.delete(updated.dataset.vaCard);
  }
  for(const card of cards.values())card.remove();
  const desiredDetail=next.querySelector('.va-detail');
  if(detail.children.length===desiredDetail.children.length){
   [...desiredDetail.children].forEach((after,index)=>{
    const before=detail.children[index];
    if(before.outerHTML!==after.outerHTML)before.replaceWith(after.cloneNode(true));
   });
  }else if(detail.innerHTML!==desiredDetail.innerHTML)detail.replaceChildren(...desiredDetail.children);
  detail.scrollTop=detailScroll;
  return true;
 }
 return {render,refreshPolling,focusAsset};
}
