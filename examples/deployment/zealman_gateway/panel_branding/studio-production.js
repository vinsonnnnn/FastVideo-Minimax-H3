import {requestId} from '/studio-request-id.js';
import {createVisualAssets} from '/studio-visual-assets.js';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const kinds={character:'角色',location:'场景',prop:'道具'};
const statuses={queued:'排队中',preparing:'准备素材',submitting:'正在提交',running:'生成中',done:'已完成',failed:'失败 · 已退款',cancelled:'已取消',review:'待管理员核对'};
export function createProduction({toast,modal,refresh,go,openCanvas,openExport,textModels,imageModels}) {
 const state={view:'asset-plan',active:false,projects:[],projectId:'',scripts:[],assets:[],workflows:[],items:[],shots:[],jobs:[],videos:null,selected:new Set(),dirty:false,busy:false,workflow:'',shotPage:0,descending:localStorage.getItem('lichtv-shot-order')!=='asc',ratio:'1:1 (Square)',megapixels:1};
 const send=(body,method='POST')=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 async function request(path,options={}){const response=await fetch(path,{cache:'no-store',...options});const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'内容格式不正确，请检查后重试');return data;}
 const project=()=>state.projects.find(p=>p.id===state.projectId);
 const visualAssets=createVisualAssets({state,project,request,send,modal,load,refresh,toast,saveAssets,action,imageModels});
 let loadVersion=0, foregroundLoads=0, lastSelectInteract=0, renderedData='', guideStoryboard=false;
 const linkedDrafts=new Set();
 document.addEventListener('pointerdown',e=>{if(e.target?.closest?.('.pd-workspace select,.pd-workspace label:has(select)'))lastSelectInteract=Date.now();},true);
 const editorFocused=()=>Boolean(document.activeElement?.closest('.pd-workspace input,.pd-workspace textarea,.pd-workspace select')||Date.now()-lastSelectInteract<1500);
 function syncProjectState(){
  const current=project();
  state.assets=(current?.production_assets||[]).map(a=>({...a}));
  state.shots=(current?.nodes||[]).filter(n=>n.type==='api').map((n,i)=>({id:n.id,title:n.title||'镜头'+(i+1),prompt:n.prompt||'',sourceDraft:Boolean(n.source_prompt&&n.prompt===n.source_prompt),durationReason:n.duration_reason,seconds:n.api?.duration||5,continuity:n.continuity||{enabled:false,frame:'last'},workflow:n.api?.workflowId,ratio:n.api?.aspectRatio,quality:n.api?.megapixels,images:[...(n.images||[])],asset_keys:[...(n.asset_keys||[])]}));
  state.shotPage=Math.min(state.shotPage,Math.max(0,Math.ceil(state.shots.length/8)-1));
 }
 async function load(background=false){
  if(background&&foregroundLoads)return;
  const version=++loadVersion;
  if(!background)foregroundLoads++;
  try{
   const [canvas,library,images,workflows,jobs,videoWorkflows]=await Promise.all([request('/api/h3-canvas'),request('/studio-api/library'),request('/studio-api/canvas/assets'),request('/studio-api/production/image-workflows'),request('/studio-api/accounts/jobs'),request('/studio-api/accounts/workflows')]);
   const projects=canvas.files.canvas.projects||[];
   const hasProject=id=>Boolean(id)&&projects.some(p=>p.id===id);
   const projectId=hasProject(state.projectId)?state.projectId:hasProject(canvas.files.canvas.activeId)?canvas.files.canvas.activeId:projects[0]?.id||'';
   const videos=projectId&&state.view!=='asset-plan'
    ?await request('/studio-api/production/projects/'+projectId+'/videos').catch(error=>{
     window.lichtvDiagnostic?.('分镜视频列表',error.message);return state.projectId===projectId?state.videos:null;
    }):null;
   if(version!==loadVersion||background&&(!state.active||state.dirty||state.busy||foregroundLoads||editorFocused()||document.querySelector('dialog[open]')))return;
   const visibleJobs=state.view==='asset-plan'
    ?jobs.items.filter(job=>job.context?.project_id===projectId&&job.context.asset_key)
    :jobs.items.filter(job=>job.context?.project_id===projectId);
   const snapshot=JSON.stringify([state.view,projectId,projects,library.scripts,images.items,
    workflows.items,videoWorkflows.items,library.defaults,library.platform_text_ready,videos,
    visibleJobs.map(job=>[job.id,job.status,job.error,job.result])]);
   if(background&&snapshot===renderedData)return;
   renderedData=snapshot;
   if(state.projectId!==projectId)state.selected.clear();
   state.projectId=projectId;
   state.projects=projects;state.scripts=library.scripts;state.items=images.items;state.jobs=jobs.items;state.defaults=library.defaults;state.platformTextReady=library.platform_text_ready;
   state.imageProviders=library.providers.filter(p=>p.kind==='image');state.stageModels=library.stage_models;
   state.videoWorkflows=videoWorkflows.items.filter(w=>w.credits_per_second>0);state.videoTools=videoWorkflows.items.filter(w=>w.postprocess);state.workflows=workflows.items;if(!state.workflows.some(w=>w.id===state.workflow))state.workflow='';
   syncProjectState();
   state.videos=videos;state.dirty=false;
   if(state.active&&!(background&&state.view==='asset-plan'&&visualAssets.refreshPolling()))refresh();
  }finally{
   if(!background)foregroundLoads--;
  }
 }
 async function open(view,scriptId){
  if(state.dirty){if(state.view==='asset-plan')await saveAssets();else if(state.view==='storyboard')await saveShots();}
  if(scriptId){const data=await request('/studio-api/canvas/import-script',send({script_id:scriptId}));state.projectId=data.project.id;}
  guideStoryboard=view==='storyboard'&&Boolean(scriptId||state.view==='asset-plan');
  if(view==='storyboard'&&state.active&&state.view==='asset-plan'&&state.projectId){
   let missing;
   try {({missing}=await request('/studio-api/production/projects/'+state.projectId+'/storyboard-readiness'));}
   catch(error){
    window.lichtvDiagnostic?.('资产到分镜校验',error.message);
    missing=[{label:'就绪检查暂时不可用，仍可手动进入分镜'}];
   }
   if(missing.length){
    const dialog=modal('进入分镜前检查资产',`<ul>${missing.map((item,i)=>`<li>${esc(item.label)} ${item.kind?`<button type="button" class="ws-button" data-pd-fix="${i}">去设定</button>`:''}</li>`).join('')}</ul><footer><button type="button" class="ws-button ws-primary" data-pd-skip>跳过缺图，进入分镜</button></footer>`);
    dialog.addEventListener('click',e=>{
     const fix=e.target.closest('[data-pd-fix]');
     if(fix){const row=missing[Number(fix.dataset.pdFix)];dialog.close();visualAssets.focusAsset(row.kind,row.key);}
     if(e.target.closest('[data-pd-skip]')){guideStoryboard=false;dialog.close();switchView(view);}
    });
    return;
   }
  }
  switchView(view);
 }
 function switchView(view){
  state.view=view;state.selected.clear();state.shotPage=0;go(view);
 }
 function modelReady(stage){if(state.stageModels?.[stage]||state.defaults?.text)return true;textModels();toast('请配置文本模型并设为默认，AI步骤会使用该模型',true);return false;}
 function chooser(){return `<section class="ws-panel pd-chooser"><label class="ws-label">当前项目<select data-pd-project><option value="" ${state.projects.length?'disabled':''}>${state.projects.length?'请选择项目':'暂无项目'}</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${p.id===state.projectId?'selected':''}>${esc(p.title||'未命名项目')}</option>`).join('')}</select></label><label class="ws-label">从剧本继续<select data-pd-script><option value="">选择剧本，建立关联项目</option>${state.scripts.map(s=>`<option value="${esc(s.id)}">${esc(s.title||'未命名剧本')}</option>`).join('')}</select></label><span class="pd-save-state">${state.dirty?'有未保存编辑':'已同步到当前账号'}</span></section>`;}
 function button(label,action,primary=false,disabled=false){return `<button class="ws-button ${primary?'ws-primary':''}" data-pd="${action}" ${disabled?'disabled':''}>${label}</button>`;}
 function heading(title,description,actions){return `<header class="ws-heading"><div><span class="ws-eyebrow">STORY PRODUCTION</span><h1>${title}</h1><p>${description}</p></div><div class="pd-actions">${actions}</div></header>`;}
 function assetView(){return visualAssets.render();}
 function shotHasReferences(shot){
  return shot.images.some(Boolean)||shot.continuity.enabled||
    shot.asset_keys.some(key=>state.assets.find(asset=>asset.key===key)?.image_ids?.length);
 }
 function shotOptions(shot){
  const available=state.videoWorkflows.filter(w=>Boolean(w.reference_required)===shotHasReferences(shot));
  const workflow=available.find(w=>w.id===shot.workflow)||available[0];
  const ratio=videoRatios.some(([value])=>value===shot.ratio)?shot.ratio:videoRatios[0][0];
  const qualities=workflow?.video_qualities||[];
  return {available,workflow,ratio,qualities,quality:qualities.includes(shot.quality)?shot.quality:qualities[0]};
 }
 const videoRatios=window.__LICHTV_RATIOS__.map(({key,label})=>[key,label]);
 const videoQualityLabels={0.4:'480p 级',0.9:'720p 级',2:'1080p 级 · 试用'};
 function shotMedia(shot){
  const id=esc(shot.id);
  const cards=Array.from({length:9},(_,index)=>{
   const image=shot.images[index];
   const frozen=shot.continuity.enabled&&index===8;
   const label='图'+(index+1);
   if(!image){
    return `<figure class="pd-reference pd-empty-reference">${frozen?
      '<button type="button" data-pd-pick-frame="'+id+'" aria-label="设置图9接续参考">接续</button>':
      '<button type="button" data-pd-pick-image="'+id+'" data-slot="'+index+'" aria-label="添加'+label+'">＋</button>'}<figcaption>${label}${frozen?' · 接续':''}</figcaption></figure>`;
   }
   const controls=frozen?'':`<button type="button" data-pd-replace="${id}" data-slot="${index}">替换</button><button type="button" data-pd-shift="${id}" data-slot="${index}" data-target="${index-1}" ${index===0?'disabled':''} aria-label="${label}向前移动">←</button><button type="button" data-pd-shift="${id}" data-slot="${index}" data-target="${index+1}" ${index>=(shot.continuity.enabled?7:8)?'disabled':''} aria-label="${label}向后移动">→</button>`;
   return `<figure class="pd-reference"><a href="${esc(image.path||image.url)}" target="_blank" rel="noopener"><img src="${esc(image.path||image.url)}" alt="${label}" loading="lazy"><span class="pd-img-fallback" hidden>预览不可用</span></a><figcaption>${label}${frozen?' · 接续':''}</figcaption><div>${controls}<button type="button" data-pd-clear-image="${id}" data-slot="${index}">移除</button></div></figure>`;
  }).join('');
  return `<section aria-label="镜头参考图"><div class="pd-shot-media">${cards}</div><div class="pd-actions"><label class="ws-button pd-file">批量上传参考图<input type="file" data-pd-shot-upload="${id}" accept="image/png,image/jpeg,image/webp" multiple hidden></label><button type="button" class="ws-button" data-pd-pick-image="${id}">从素材库选图</button><small class="ws-helper">图槽对应提示词中的 Picture 编号。调整后请核对引用。</small></div></section>`;
 }
 async function changeReference(shotId,body){
  if(state.dirty)await saveShots();
  await request(`/studio-api/production/projects/${state.projectId}/shots/${shotId}/reference`,send(body,'PUT'));
  await load();
 }
 async function chooseShotImage(shotId,slot){
  if(state.dirty){await saveShots();await load();}
  const shot=state.shots.find(s=>s.id===shotId);
  if(!shot)throw Error('镜头不存在，请重新打开分镜');
  const end=shot.continuity.enabled?8:9;
  if(slot===undefined)slot=Array.from({length:end},(_,i)=>i).find(i=>!shot.images[i]);
  if(slot===undefined||slot>=end)throw Error('参考图槽已满或已留给接续');
  const dialog=modal('选择参考图 · 图'+(slot+1),`<div class="pd-actions"><label class="ws-button pd-file">上传到图 ${slot+1}<input type="file" data-pd-slot-upload accept="image/png,image/jpeg,image/webp" hidden></label></div><div class="pd-picker">${state.items.map(image=>`<button type="button" class="pd-reference" data-pd-choose="${esc(image.id)}" title="${esc(image.name)}"><img src="${esc(image.url)}" alt="" loading="lazy"><span class="pd-img-fallback" hidden>预览不可用</span><small>${esc(image.name)}</small></button>`).join('')||'<p>素材库暂无图片，可直接上传。</p>'}</div>`);
  async function save(getImageId){
   if(dialog.dataset.saving)return;
   dialog.dataset.saving='true';
   try{await changeReference(shotId,{slot,image_id:await getImageId()});dialog.close();}
   catch(error){toast(error.message,true);}
   finally{delete dialog.dataset.saving;}
  }
  dialog.addEventListener('click',event=>{
   const button=event.target.closest('[data-pd-choose]');
   if(button)save(()=>button.dataset.pdChoose);
  });
  dialog.querySelector('[data-pd-slot-upload]').addEventListener('change',event=>{
   const file=event.target.files[0];if(!file)return;
   event.target.value='';
   save(async()=>{const body=new FormData();body.append('file',file);return (await request('/studio-api/accounts/upload',{method:'POST',body})).asset_id;});
  });
 }
 document.addEventListener('error',event=>{
  if(!event.target.matches?.('.pd-reference img'))return;
  event.target.hidden=true;
  event.target.nextElementSibling.hidden=false;
 },true);
 const pageSize=8;
 function shotPager(){
  const pages=Math.ceil(state.shots.length/pageSize);
  if(pages<2)return '';
  return `<div class="pd-actions pd-pages">${button('上一页','prev-page',false,state.shotPage===0)}<span>第 ${state.shotPage+1} / ${pages} 页</span>${button('下一页','next-page',false,state.shotPage>=pages-1)}</div>`;
 }
 function shotVideo(shot){
  const job=state.jobs.find(j=>j.seconds>0&&j.context?.project_id===state.projectId&&j.context?.scene_id===shot.id);
  const output=state.videos?.items.find(v=>v.scene_id===shot.id);
  return `<div class="pd-actions"><button class="ws-button ws-primary" data-pd-generate-shot="${esc(shot.id)}" ${!shot.prompt.trim()||job&&['queued','preparing','submitting','running','review'].includes(job.status)?'disabled':''}>生成此镜头视频</button>${job?`<small>${statuses[job.status]||esc(job.status)}${job.queue_position?' · 预计第 '+job.queue_position+' 位':''}${job.status==='running'&&job.progress!=null?' · '+Math.round(job.progress)+'%':''}</small>`:''}${output?`<a class="ws-button" href="${esc(output.url)}" target="_blank" rel="noopener">查看成片</a>`:''}${job?.error?`<span class="mb-error">${esc(job.error)}</span>`:''}</div>`;
 }
 async function generateShot(shotId){
  if(state.busy)return;
  const shot=state.shots.find(s=>s.id===shotId);
  if(!shot?.prompt.trim())throw Error('请先填写镜头描述');
  const choice=shotOptions(shot);
  await window.lichtvConnectors.load();
  const projectId=state.projectId;
  modal('确认生成此镜头',`${window.lichtvConnectors.routeBox(projectId)}<p class="ws-helper">${esc(shot.title)} · ${shot.seconds} 秒 · H3 预计 ${shot.seconds*2} 积分</p><p>${shot.continuity.enabled?(shot.images[8]?'已接续 · 将提交图9':'将等待上一镜头并使用图9接续'):'未接续 · 按当前素材生成'}</p><p>${esc(choice.workflow?.id.replace(/^API-/,'')||'无匹配 H3 工作流')} · ${esc(videoRatios.find(([value])=>value===choice.ratio)?.[1])} · ${videoQualityLabels[choice.quality]||'工作流预设'}</p><footer><button type="submit" class="ws-button ws-primary">提交生成任务</button></footer>`,async form=>{
   if(state.dirty)await saveShots();
   const route=window.lichtvConnectors.choice(form,'single');
   if(route.video_provider!=='h3'){
     if(shot.continuity?.enabled)throw Error('请先将接续帧保存为普通参考图，或选择 H3');
     const latest=await request('/api/h3-canvas');
     const p=latest.files.canvas.projects.find(item=>item.id===projectId);
     const n=p?.nodes.find(item=>item.id===shotId);
     if(!n)throw Error('镜头有更新，请刷新后重试');
     await window.lichtvConnectors.generate(route,window.lichtvConnectors.shotPayload(p,n),requestId(),message=>toast(message));
     await load();return;
   }
   if(!choice.workflow)throw Error('没有匹配当前参考图设置的视频工作流');
   const body={workflow_id:choice.workflow.id,aspect_ratio:choice.ratio};
   if(choice.quality)body.megapixels=choice.quality;
   const fingerprint=JSON.stringify([projectId,shotId,shot.prompt,shot.seconds,shot.images,shot.continuity,body]);
   if(state.shotSubmission?.fingerprint!==fingerprint)state.shotSubmission={fingerprint,key:requestId()};
   await request('/studio-api/canvas/checkpoint',send({}));
   await request(`/studio-api/production/projects/${projectId}/shots/${shotId}/video`,send({...body,idempotency_key:state.shotSubmission.key}));
   state.shotSubmission=null;
   toast('镜头已入队，可在此查看状态');
   await load();
  });
 }
 function shotCard(shot,index){
  const id=esc(shot.id);
  const choice=shotOptions(shot);
  return `<article class="ws-panel pd-shot" data-shot-card="${id}">
    <header class="pd-shot-heading"><strong>${shot.sourceDraft?'原文草稿':'镜头'} ${index+1}</strong><input data-pd-shot="${id}" data-field="title" aria-label="镜头名称" value="${esc(shot.title)}" maxlength="120"><button class="ws-button" data-pd-move="${id}" data-offset="-1" ${index===0?'disabled':''} aria-label="镜头向前">↑</button><button class="ws-button" data-pd-move="${id}" data-offset="1" ${index===state.shots.length-1?'disabled':''} aria-label="镜头向后">↓</button><button class="ws-button" data-pd-delete-shot="${id}">移除镜头</button><button class="ws-button" data-pd-divide="${id}">再拆两镜</button><button class="ws-button" data-pd-combine="${id}" ${index?'':'disabled'}>合并上一镜</button></header>
    <section class="dc-continuity"><label><input type="checkbox" data-pd-continuity="${id}" ${shot.continuity.enabled?'checked':''} ${index===0&&!shot.continuity.enabled?'disabled':''}>镜头接续参考</label><select aria-label="接续方式" data-pd-frame="${id}" ${index===0?'disabled':''}><option value="last" ${shot.continuity.frame==='last'?'selected':''}>上一镜头尾帧</option><option value="random" ${shot.continuity.frame==='random'?'selected':''}>上一镜头随机帧</option>${shot.continuity.frame==='at'?'<option value="at" selected>已选视频帧</option>':''}${shot.continuity.frame==='upload'?'<option value="upload" selected>自选图片</option>':''}</select><button class="ws-button" data-pd-pick-frame="${id}">自由选帧 / 上传接续图</button><small>${shot.continuity.enabled?(shot.images[8]?`已接续 · 图9`:`待提帧 · 生成时自动挂载图9`):"未接续"}</small></section>
    <div class="pd-shot-settings">
      <label class="ws-label">工作流<select data-pd-shot-option="${id}" data-field="workflow">${choice.available.map(w=>`<option value="${esc(w.id)}" ${w.id===choice.workflow?.id?'selected':''}>${esc(w.title||w.id.replace(/^API-/,''))} · ${esc(w.status||'')}</option>`).join('')||'<option value="">无可用工作流</option>'}</select></label>
      <label class="ws-label">画幅<select data-pd-shot-option="${id}" data-field="ratio">${videoRatios.map(([value,label])=>`<option value="${value}" ${value===choice.ratio?'selected':''}>${label}</option>`).join('')}</select></label>
      <label class="ws-label">时长（秒）<input data-pd-shot="${id}" data-field="seconds" type="number" min="1" max="15" value="${shot.seconds}"></label>
      <label class="ws-label">分辨率<select data-pd-shot-option="${id}" data-field="quality" ${choice.qualities.length?'':'disabled'}>${choice.qualities.map(q=>`<option value="${q}" ${q===choice.quality?'selected':''}>${videoQualityLabels[q]}</option>`).join('')||'<option value="">工作流预设</option>'}</select></label>
    </div>
    ${shot.durationReason?'<p class="ws-helper">'+esc(shot.durationReason)+'</p>':''}${shotMedia(shot)}
    <label class="ws-label">${shot.sourceDraft?'剧本原文 · 使用 AI拆分分镜生成 H3 六段提示词':'镜头提示词 · 动作 / 景别 / 对白 / 音效'}<textarea data-pd-shot="${id}" data-field="prompt" rows="6" maxlength="18000">${esc(shot.prompt)}</textarea></label>
    <label class="ws-label">从资产库插入 @ 引用<select data-pd-mention="${id}"><option value="">选择人物、场景或道具</option>${state.assets.map(a=>`<option value="${esc(a.key)}">${esc(a.name)} · ${kinds[a.kind]||""}</option>`).join("")}</select></label><div class="pd-shot-refs">${state.assets.map(a=>`<label><input type="checkbox" data-pd-shot-asset="${id}" value="${esc(a.key)}" ${shot.asset_keys.includes(a.key)?'checked':''}>${esc(a.name)} <small>${(a.image_ids||[]).length?'有参考图':'待生图'}</small></label>`).join('')||'<span class="ws-helper">可从资产图建立角色、场景和物件。</span>'}</div>
    ${shotVideo(shot)}
  </article>`;
 }
 function storyboard(){
  const displayed=state.descending?[...state.shots].reverse():state.shots;
  const cards=displayed.slice(state.shotPage*pageSize,(state.shotPage+1)*pageSize)
    .map(shot=>shotCard(shot,state.shots.indexOf(shot))).join('');
  return heading('把剧本，拆成连续的镜头。','每张镜头卡片独立配置，保存后同步到批量生成板。',
    button('从分镜拆解资产','plan-story-assets',false,state.busy||!project())+button('AI拆分分镜','plan-shots',false,state.busy||!project())+button('去画布精修','canvas',false,!state.shots.length))+
    chooser()+`<div class="pd-actions pd-toolbar">${button('保存分镜','save-shots',true,!state.shots.length)}${button('添加镜头','add-shot',false,!project())}${button(state.descending?'倒序显示 ↓':'正序显示 ↑','toggle-order')}${button('返回资产图','assets')}<span class="ws-helper">${state.shots.length} 个镜头 · 约 ${state.shots.reduce((n,s)=>n+Number(s.seconds),0)} 秒</span></div>${shotPager()}<nav class="pd-shot-jump" aria-label="镜头导航">${displayed.map((shot,i)=>{const job=state.jobs.find(j=>j.seconds>0&&j.context?.scene_id===shot.id&&j.context?.project_id===state.projectId);return `<button class="ws-button" type="button" data-pd-jump="${esc(shot.id)}" title="${esc(shot.title)} · ${statuses[job?.status]||'待生成'}" aria-current="${state.shotFocus===shot.id?"true":"false"}">${state.shots.indexOf(shot)+1} · ${statuses[job?.status]||"待生成"}</button>`;}).join("")}</nav><div class="pd-shots">${cards||'<div class="ws-empty"><h3>还没有分镜</h3><p>先关联剧本，再使用AI拆分或手动添加。</p></div>'}</div>`;
 }
 function videoPostMarkup(video){
  const items=state.jobs.filter(job=>job.context?.project_id===state.projectId&&job.context.scene_id===video.scene_id&&job.context.video_media_id);
  return `<div class="pd-actions"><button type="button" class="ws-button" data-pd-postprocess="${esc(video.scene_id)}">视频补帧 / 超分</button>${items.map(job=>{
   const uri=job.result?.results?.find(row=>row.url?.startsWith('/studio-api/accounts/media/'))?.url;
   return uri?`<a class="ws-button" href="${esc(uri)}" target="_blank" rel="noopener">查看${job.workflow.startsWith('API-Z10')?'补帧':'超分'}成片</a>`:`<small>${esc(statuses[job.status]||'')} ${job.queue_position?'第 '+job.queue_position+' 位':''}</small>`;
  }).join('')}</div>`;
 }
 function videoPostprocess(sceneId){
  const video=state.videos?.items.find(v=>v.scene_id===sceneId), tools=state.videoTools||[];
  if(!video||!tools.length)throw Error('没有可用的后期工作流');
  const projectId=state.projectId;
  modal('处理当前镜头成片',`<label class="ws-label">工作流<select name="tool">${tools.map(w=>`<option value="${esc(w.id)}">${esc(w.title)} · ${esc(w.status)}</option>`).join('')}</select></label><p class="ws-helper">对当前 MP4 做后期处理，成片会在本镜头下方显示。默认导出仍使用原片。</p><footer><button type="submit" class="ws-button ws-primary">提交后期任务</button></footer>`,async form=>{
   const mediaId=new URL(video.url,location.href).pathname.split('/').at(-1);
   await request('/studio-api/accounts/jobs',send({workflow_id:form.elements.tool.value,prompt:'处理已生成的镜头成片',
    video_media_id:mediaId,project_id:projectId,scene_id:sceneId,idempotency_key:requestId()}));
   await load();toast('视频后期任务已加入 GPU 队列');
  });
 }
 document.addEventListener('click',async e=>{
   const target=e.target.closest('[data-cx-generate]');
   if(!target||state.busy||!state.active)return;
   const p=project(),root=target.closest('.pd-workspace'),output=root.querySelector('[data-cx-progress]');
   const all=target.dataset.cxGenerate==='all',done=new Set((state.videos?.items||[]).map(v=>v.scene_id));
   for(const j of state.jobs)if(j.context?.project_id===p.id&&!['failed','cancelled'].includes(j.status))done.add(j.context.scene_id);
   const nodes=p.nodes.filter(n=>n.type==='api'&&(all?!done.has(n.id):n.id===target.dataset.cxGenerate));
   state.busy=true;target.disabled=true;
   try{
     await window.lichtvConnectors.projectGenerate(root,p,nodes,all?'batch':'single',msg=>output.textContent=msg);
     if(output.textContent)toast(output.textContent);
     await load();
   }catch(err){toast(err.message,true);output.textContent=err.message;}
   finally{state.busy=false;target.disabled=false;}
 });
 function videoView(){const p=project(),done=new Map((state.videos?.items||[]).map(v=>[v.scene_id,v]));return heading('让每个分镜，都成为成片。','选择本项目的单镜头和批量线路，成片自动按分镜顺序汇总。',button('进入批量生成板','canvas',true,!p)+button('按分镜顺序导出 →','export',false,!done.size))+chooser()+`<p class="ws-helper">已完成 ${done.size} / ${state.videos?.total_shots||0} 个分镜 · H3 每秒 2 积分，外部模型由服务商计费。</p>
    ${p?`<section class="ws-panel cx-project"><div class="cx-grid">${window.lichtvConnectors.routeBox(p.id)}${window.lichtvConnectors.routeBox(p.id,'batch')}</div>
    <div class="cx-actions"><button class="ws-button ws-primary" data-cx-generate="all">一键补齐未生成镜头</button><button class="ws-button" data-cx-config="video">接口与插件</button><button class="ws-button" data-cx-speak>配音台</button>当前使用　${esc(window.lichtvConnectors.voiceLabel())}</div><output data-cx-progress></output></section>`:''}<div class="pd-videos">${(p?.nodes||[]).map((node,index)=>{const video=done.get(node.id),job=state.jobs.find(j=>j.seconds>0&&j.context?.project_id===p.id&&j.context.scene_id===node.id);return `<article class="ws-panel pd-video"><header><strong>${index+1}. ${esc(node.title||'镜头')}</strong><span>${video?'已完成':job?statuses[job.status]||esc(job.status):'待生成'}</span></header>${video?`<video src="${esc(video.url)}" controls preload="metadata"></video><a class="ws-button" href="${esc(video.url)}" target="_blank" rel="noopener">打开成片</a><button class="ws-button" data-pd-extract="${video.job_id}" data-mode="last">保存尾帧</button><button class="ws-button" data-pd-extract="${video.job_id}" data-mode="random">保存随机帧</button>${videoPostMarkup(video)}`:'<div class="pd-asset-empty">等待本镜头成片</div>'}${node.type==='api'?`<button type="button" class="ws-button" data-cx-generate="${esc(node.id)}">${video?'重新生成':'生成此镜头'}</button>`:''}
    ${video?`<button type="button" class="ws-button" data-cx-speak="${esc(video.job_id)}">视频重配音</button>`:''}<p>${esc(node.prompt?.slice(0,180))}</p></article>`;}).join('')||'<p class="ws-helper">请先选择项目并创建分镜。</p>'}</div>`;}
 function render(view){state.view=view;return `<div class="pd-workspace">${view==='asset-plan'?assetView():view==='storyboard'?storyboard():videoView()}</div>`;}
 async function saveAssets(){if(!state.projectId)throw Error('请先选择项目');await request('/studio-api/production/projects/'+state.projectId+'/assets',send({items:state.assets},'PUT'));state.dirty=false;}
 async function saveShots(){
  if(!state.shots.length)throw Error('请至少保留一个镜头');
  const shots=state.shots.map(shot=>{
   const choice=shotOptions(shot);
   return {id:shot.id,title:shot.title,prompt:shot.prompt,seconds:shot.seconds,duration_reason:shot.durationReason,asset_keys:shot.asset_keys,
    workflow:choice.workflow?.id,ratio:choice.ratio,quality:choice.quality,continuity:shot.continuity};
  });
  await request('/studio-api/production/projects/'+state.projectId+'/shots',send({shots},'PUT'));
  state.dirty=false;
 }
 async function action(name,view){
  if(name==='toggle-order'){state.descending=!state.descending;localStorage.setItem('lichtv-shot-order',state.descending?'desc':'asc');state.shotPage=0;refresh();return;}
  if(name==='prev-page'||name==='next-page'){state.shotPage+=name==='prev-page'?-1:1;refresh();return;}
  if(name==='models'){textModels();return;}
  if(name==='assets'||name==='storyboard'){if(state.dirty){if(state.view==='asset-plan')await saveAssets();else if(state.view==='storyboard')await saveShots();}await open(name==='assets'?'asset-plan':'storyboard');return;}
  if(name==='canvas'){if(state.view==='storyboard')await saveShots();if(state.view==='asset-plan')await saveAssets();await openCanvas(state.projectId);return;}
  if(name==='export'){await openExport(state.projectId);return;}
  if(name==='select-all'){state.selected=state.selected.size===state.assets.length?new Set():new Set(state.assets.map(a=>a.key));refresh();return;}
  if(name==='save-assets'){await saveAssets();await load();toast('资产清单已保存');return;}
  if(name==='save-shots'){await saveShots();await load();toast('分镜已保存，关联资产图已带入镜头');return;}
  if(name==='add-shot'){state.shotPage=state.descending?0:Math.floor(state.shots.length/pageSize);state.shots.push({id:'shot_'+requestId(),title:'新镜头',prompt:'',seconds:5,images:[],continuity:{enabled:false,frame:'last'},asset_keys:[]});state.dirty=true;refresh();return;}
  if(name==='add-asset'){modal('添加角色 / 场景 / 道具',`<label class="ws-label">类型<select name="kind">${Object.entries(kinds).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')}</select></label><label class="ws-label">名称<input name="name" required maxlength="120"></label><label class="ws-label">统一外观描述<textarea name="description" rows="5" maxlength="6000" required></textarea></label><footer><button type="submit" class="ws-button ws-primary">添加并保存</button></footer>`,async form=>{state.assets.push({key:'asset_'+requestId(),kind:form.elements.kind.value,name:form.elements.name.value,description:form.elements.description.value,image_ids:[]});await saveAssets();await load();});return;}
  if(name==='plan-assets'||name==='plan-story-assets'){
   if(state.busy)return;
   if(!project()?.script_id)throw Error('请先选择关联剧本的项目');if(!modelReady('assets'))return;if(state.dirty){if(name==='plan-story-assets')await saveShots();else await saveAssets();}
   if(state.assets.length&&!confirm('Skill将合并同名设定并更新描述，保留已有图片、其他资产与分镜。是否继续？'))return;
   modal('资产设计 Skill',`<p class="ws-helper">内置剧本视觉资产设计 Skill · 来源：${esc(project().title)}</p><label class="ws-label">自定义补充 Skill（可选）<textarea name="custom_skill" maxlength="3000" rows="3"></textarea></label><footer><button type="submit" class="ws-button ws-primary">提取资产</button></footer>`,async form=>{
    state.busy=true;refresh();try{await request('/studio-api/production/assets',send({script_id:project().script_id,project_id:state.projectId,source:name==='plan-story-assets'?'storyboard':'script',custom_skill:form.elements.custom_skill.value}));await load();if(name==='plan-story-assets')go('asset-plan');toast('已提取角色、场景与道具，原分镜已保留');}finally{state.busy=false;refresh();}
   });return;
  }
  if(name==='generate-assets'){
   if(state.busy)return;
   const keys=[...state.selected].filter(k=>state.assets.some(a=>a.key===k));
   if(!keys.length)throw Error('请先勾选至少 1 项资产');
   state.busy=true;refresh();
   const baseSelection={project_id:state.projectId,asset_keys:keys,workflow_id:state.workflow,aspect_ratio:state.ratio,megapixels:state.megapixels,...(view?{view}:{})};
   const fingerprint=JSON.stringify([baseSelection,state.assets.map(a=>[a.key,a.name,a.description,a.prompt,a.reference_ids])]);
   if(state.assetSubmission?.fingerprint!==fingerprint)state.assetSubmission={fingerprint,key:requestId()};
   let submitted=0;
   try{
    if(state.dirty)await saveAssets();
    for(let offset=0;offset<keys.length;offset+=20){
     const chunk=keys.slice(offset,offset+20);
     const idem=offset===0?state.assetSubmission.key:`${state.assetSubmission.key}:b${offset/20}`;
     await request('/studio-api/production/asset-jobs',send({...baseSelection,asset_keys:chunk,idempotency_key:idem}));
     for(const k of chunk)state.selected.delete(k);
     submitted+=chunk.length;
    }
    state.assetSubmission=null;
    toast(`已提交 ${submitted} 项资产图任务入队，成功后自动关联分镜`);
    await load().catch(error=>toast('任务已入队，刷新列表失败：'+error.message,true));
   }catch(error){
    if(submitted>0){
     toast(`已提交 ${submitted} 项，剩余 ${keys.length-submitted} 项暂未提交：${error.message}`,true);
     await load().catch(()=>{});
    }else throw error;
   }finally{state.busy=false;refresh();}
   return;
  }
  if(name==='plan-shots'){
   if(!modelReady('storyboard'))return;if(!state.assets.length)throw Error('请先建立资产清单');if(state.dirty)await saveShots();
   await storyboardDialog(state.projectId);

  }
 }
 const storyboardModes={semantic:'按语义段（推荐）',sentence:'按句',time:'按单镜时长上限',count:'按目标镜头数'};
 async function storyboardDialog(projectId){
  const presetsPath='/studio-api/production/storyboard-presets';
  const [source,catalog]=await Promise.all([
   request('/studio-api/production/projects/'+encodeURIComponent(projectId)+'/storyboard-source'),request(presetsPath)
  ]);
  let presets=catalog.items;
  const settings=source.settings;
  const modes=Object.entries(storyboardModes).map(([key,label])=>`<option value="${key}">${label}</option>`).join('');
  const sourceNote={current:'资产已按当前剧本提取',script_changed:'剧本在资产提取后有修改，生成前可回资产图更新设定',derived_from_storyboard:'资产清单源于既有分镜',unrecorded:'沿用现有项目资产清单'}[source.assets.origin];
  const labels={script:'家庭短剧 · 表情渐变与台词语气',assets:'剧本视觉资产设计',director:'H3 全参考导演'};
  const dialog=modal('AI拆分分镜',`<div class="pd-storyboard-source"><strong>${esc(source.script.title)}</strong>
    <p class="ws-helper">${source.script.skill?labels.script:'已保存剧本'} → ${source.assets.skill?labels.assets:'当前资产清单'} → ${labels.director}</p>
    <p class="ws-helper">${esc(source.style.name)} · ${source.assets.count} 项资产，${source.assets.illustrated} 项有参考图 · ${esc(sourceNote)}</p>
    ${source.last_plan?.preset?.name?`<p class="ws-helper">上次使用方案：${esc(source.last_plan.preset.name)}</p>`:''}
    ${source.script.target_seconds?`<p class="ws-helper">编剧阶段预计 ${source.script.target_seconds} 秒${source.script.target_seconds>300?'，请拆批设置时间':''}。</p>`:''}
    </div><p class="ws-helper">继续使用本项目的剧本、人物、场景和道具设定。参数超出范围或冲突时会自动修正为合规值并提醒；若输出超长将自动缩减镜头数重试。</p>
    <label class="ws-label">拆分方式 / 已存方案<select name="mode"><optgroup label="内置拆分方式">${modes}</optgroup><optgroup label="我的分镜 Skill 方案"></optgroup></select></label>
    <label class="ws-label" data-preset-base hidden>方案的拆分方式<select name="base_mode">${modes}</select></label>
    <label class="ws-label">镜头数上限／目标<input name="count" type="number" min="1" max="20" value="${settings.shot_count}" required></label>
    <label class="ws-label">平均镜头时长／单镜上限（秒）<input name="seconds" type="number" min="1" max="15" value="${settings.seconds}" required></label>
    <label class="ws-label">全段总时长（秒，可留空）<input name="total" type="number" min="1" max="300" value="${settings.total_seconds??''}"></label>
    <p class="ws-helper" data-plan-notice hidden></p>
    <label class="ws-label">自定义分镜 Skill（可选）<textarea name="custom_skill" maxlength="3000" rows="3"></textarea></label>
    <label class="ws-label">方案名称<input name="preset_name" maxlength="64" placeholder="仅保存方案时填写"></label>
    <div class="pd-actions"><button class="ws-button" type="button" data-preset-action="create">另存为方案</button>
      <button class="ws-button" type="button" data-preset-action="update" disabled>更新 / 改名</button>
      <button class="ws-button" type="button" data-preset-action="delete" disabled>删除方案</button></div>
    <footer><button type="submit" class="ws-button ws-primary">生成分镜正文</button></footer>`,async ()=>{
      if(state.projectId!==projectId)throw Error('当前项目已切换，请重新打开分镜设置');
      const {plan,notes}=normalizePlan(true);
      if(notes.length)toast('已自动修正参数：'+notes.join('；'));
      const submitBtn=form.querySelector('[type="submit"]'),origLabel=submitBtn?.textContent;
      if(submitBtn)submitBtn.textContent='正在拆镜…';
      try{
       const res=await request('/studio-api/production/storyboard',send({project_id:projectId,skill_id:'h3-storyboard-director',
        ...plan,preset_id:active()?.id||null}));
       await load();
       const allNotes=[...notes,...(res.adjustments||[])];
       toast(allNotes.length?'六段式分镜已生成（'+allNotes.join('；')+'）':'六段式分镜已生成，项目节奏和来源已登记');
      }finally{if(submitBtn&&origLabel)submitBtn.textContent=origLabel;}
    });
  const form=dialog.querySelector('form'),fields=form.elements;
  form.noValidate=true;
  const noticeEl=form.querySelector('[data-plan-notice]');
  const actions=[...form.querySelectorAll('[data-preset-action]')];
  const active=()=>presets.find(item=>'preset:'+item.id===fields.mode.value);
  const clampInt=(raw,min,max,fallback)=>{const n=Math.round(Number(raw));return Number.isFinite(n)?Math.max(min,Math.min(max,n)):fallback;};
  const normalizePlan=(writeBack=true)=>{
   const mode=active()?fields.base_mode.value:fields.mode.value;
   const notes=[];
   const rawCount=String(fields.count.value??'').trim();
   const shot_count=rawCount===''?12:clampInt(rawCount,1,20,12);
   if(rawCount===''||String(shot_count)!==rawCount)notes.push(`镜头数上限已修正为 ${shot_count}（允许 1–20）`);
   const rawSec=String(fields.seconds.value??'').trim();
   const seconds=rawSec===''?5:clampInt(rawSec,1,15,5);
   if(rawSec===''||String(seconds)!==rawSec)notes.push(`单镜时长已修正为 ${seconds} 秒（允许 1–15 秒）`);
   const maxSec=mode==='time'?seconds:15;
   const rawTotal=String(fields.total.value??'').trim();
   let total_seconds=null;
   if(rawTotal!==''){
    const parsed=clampInt(rawTotal,1,300,null);
    if(parsed===null){
     notes.push('全段总时长格式无效，已自动留空');
    }else{
     total_seconds=parsed;
     if(String(parsed)!==rawTotal)notes.push(`全段总时长已修正为 ${parsed} 秒（允许 1–300 秒）`);
     const upper=shot_count*maxSec;
     if(total_seconds>upper){
      notes.push(`全段总时长 ${total_seconds} 秒超出 ${shot_count} 镜×${maxSec} 秒上限，已自动调整为 ${upper} 秒`);
      total_seconds=upper;
     }else if(mode==='count'&&total_seconds<shot_count){
      notes.push(`全段总时长 ${total_seconds} 秒小于目标镜头数 ${shot_count}，已自动调整为 ${shot_count} 秒`);
      total_seconds=shot_count;
     }
    }
   }
   if(writeBack){
    fields.count.value=String(shot_count);
    fields.seconds.value=String(seconds);
    fields.total.value=total_seconds===null?'':String(total_seconds);
   }
   if(noticeEl){
    noticeEl.hidden=!notes.length;
    noticeEl.textContent=notes.length?'已自动修正参数：'+notes.join('；'):'';
   }
   return {plan:{mode,shot_count,seconds,total_seconds,custom_skill:fields.custom_skill.value},notes};
  };
  const readPlan=()=>normalizePlan(false).plan;
  const fillOptions=value=>{
   const group=fields.mode.querySelector('optgroup:last-child');
   group.replaceChildren(...presets.map(item=>new Option(item.name,'preset:'+item.id)));
   group.hidden=!presets.length;
   fields.mode.value=value;
  };
  const showButtons=()=>{
   const saved=Boolean(active());
   form.querySelector('[data-preset-base]').hidden=!saved;
   actions.forEach(button=>button.disabled=button.dataset.presetAction!=='create'&&!saved);
  };
  fillOptions(settings.mode);showButtons();
  ['count','seconds','total','base_mode'].forEach(name=>fields[name]?.addEventListener('change',()=>normalizePlan(true)));
  fields.mode.addEventListener('change',()=>{
   const item=active();
   if(item){
    fields.base_mode.value=item.mode;
    fields.count.value=item.shot_count;
    fields.seconds.value=item.seconds;
    fields.total.value=item.total_seconds??'';
    fields.preset_name.value=item.name;
    fields.custom_skill.value=item.custom_skill;
   } else fields.preset_name.value='';
   showButtons();
   normalizePlan(true);
  });
  actions.forEach(button=>button.addEventListener('click',async ()=>{
   const action=button.dataset.presetAction,item=active();
   if(action==='delete'&&(!item||!confirm('删除分镜方案「'+item.name+'」？')))return;
   const {plan,notes}=normalizePlan(true);
   if(action!=='delete'&&notes.length)toast('已自动修正参数：'+notes.join('；'));
   actions.forEach(control=>control.disabled=true);
   try {
    if(action==='delete'){
     await request(presetsPath+'/'+item.id,{method:'DELETE'});
     presets=presets.filter(saved=>saved.id!==item.id);
     fillOptions(plan.mode);fields.preset_name.value='';toast('已删除分镜方案');
    }else{
     const body={...plan,name:fields.preset_name.value,custom_skill:fields.custom_skill.value};
     if(!body.name.trim()||!body.custom_skill.trim())throw Error('请填写方案名称和自定义分镜 Skill');
     const saved=await request(presetsPath+(action==='update'?'/'+item.id:''),send(body,action==='update'?'PUT':'POST'));
     presets=[saved,...presets.filter(current=>current.id!==saved.id)];
     fillOptions('preset:'+saved.id);fields.base_mode.value=saved.mode;fields.preset_name.value=saved.name;
     toast('已保存分镜方案');
    }
   }catch(error){toast(error.message);}
   finally{showButtons();}
  }));
 }
 function shotParts(prompt){
  const headings=[...prompt.matchAll(/^(subject_definitions|summary|retention_analysis|detailed_description|overall_soundscape|non_diegetic_music):/gm)];
  return Object.fromEntries(headings.map((match,index)=>[match[1],prompt.slice(match.index+match[0].length,headings[index+1]?.index).trim()]));
 }
 const compose=sections=>Object.entries(sections).map(([key,text])=>key+':\n'+text).join('\n\n');
 function reviseShot(id, merge){
  const index=state.shots.findIndex(shot=>shot.id===id),shot=state.shots[index];
  if(!shot)return;
  const sections=shotParts(shot.prompt);
  const detail=sections.detailed_description||shot.prompt;
  if(merge){
   const previous=state.shots[index-1];
   if(!previous||previous.seconds+shot.seconds>15)throw Error('合并镜头最多 15 秒');
   const before=shotParts(previous.prompt);
   const original=before.detailed_description||previous.prompt;
   const referenceKeys=[...new Set([...previous.asset_keys,...shot.asset_keys])];
   if(referenceKeys.length>9)throw Error('合并后的镜头最多支持 9 项资产关联');
   if(Object.keys(before).length!==Object.keys(sections).length)throw Error('请先将两张镜头统一为相同格式');
   if(!confirm('将此镜头内容和资产关联并入上一镜？'))return;
   const combined=original+'\n'+detail.replace(/\[Shot \d+\]/g,(_,offset)=>'[Shot '+(2+(detail.slice(0,offset).match(/\[Shot \d+\]/g)||[]).length)+']');
   previous.prompt=before.detailed_description?compose({...before,detailed_description:combined}):combined;
   previous.seconds+=shot.seconds;previous.asset_keys=referenceKeys;previous.durationReason='手工合并两镜';
   state.shots.splice(index,1);
  }else{
   if(shot.seconds<2)throw Error('至少 2 秒的镜头才可拆分');
   const chunks=detail.match(/[^。！？.!?\n]+[。！？.!?]?/g)?.map(str=>str.trim()).filter(str=>str&&!/^Visual style:/.test(str))||[];
   if(chunks.length<2)throw Error('镜头描述不足两段，请先补充镜头动作或对白');
   const cut=Math.ceil(chunks.length/2);
   const build=parts=>sections.detailed_description?compose({...sections,detailed_description:'[Shot 1] '+parts.join(' ').replace(/\[Shot \d+\]/g,'').trim()}):parts.join(' ');
   const first=Math.floor(shot.seconds/2);
   const next={...shot,id:'shot_'+requestId(),title:shot.title+'（续）',
    prompt:build(chunks.slice(cut)),seconds:shot.seconds-first,durationReason:'手工拆分原镜头',images:[],continuity:{enabled:false,frame:'last'}};
   shot.prompt=build(chunks.slice(0,cut));shot.seconds=first;shot.durationReason='手工拆分原镜头';
   state.shots.splice(index+1,0,next);
  }
  state.dirty=true;refresh();
 }
 document.addEventListener('click',event=>{
  const button=event.target.closest('[data-pd-postprocess]');
  if(button)try{videoPostprocess(button.dataset.pdPostprocess);}catch(error){toast(error.message,true);}
 });
 document.addEventListener('click',e=>{const target=e.target.closest('[data-pd-pick-image],[data-pd-clear-image],[data-pd-shift],[data-pd-replace],[data-pd-generate-shot],[data-pd-pick-frame],[data-pd],[data-pd-remove],[data-pd-jump],[data-pd-divide],[data-pd-combine],[data-pd-delete-shot],[data-pd-move],[data-pd-extract]');if(!target)return;(async()=>{
  if(target.dataset.pdPickImage||target.dataset.pdReplace){await chooseShotImage(target.dataset.pdPickImage||target.dataset.pdReplace,target.dataset.slot===undefined?undefined:Number(target.dataset.slot));return;}
  if(target.dataset.pdClearImage){if(confirm('移除这张镜头参考图？素材库中的原图会保留。'))await changeReference(target.dataset.pdClearImage,{slot:Number(target.dataset.slot)});return;}
  if(target.dataset.pdShift){await changeReference(target.dataset.pdShift,{slot:Number(target.dataset.slot),target:Number(target.dataset.target)});return;}
  if(target.dataset.pdGenerateShot){await generateShot(target.dataset.pdGenerateShot);return;}
  if(target.dataset.pdPickFrame){if(state.dirty)await saveShots();window.dispatchEvent(new CustomEvent('lichtv:choose-reference',{detail:{projectId:state.projectId,nodeId:target.dataset.pdPickFrame,onSaved:()=>load()}}));return;}
  if(target.dataset.pdExtract){await request('/studio-api/production/jobs/'+target.dataset.pdExtract+'/frame',send({frame:target.dataset.mode,seed:0}));toast('参考帧已保存到我的素材库，可用于后续镜头');await load();return;}
  if(target.dataset.pdJump){
   const displayed=state.descending?[...state.shots].reverse():state.shots;
   state.shotFocus=target.dataset.pdJump;
   state.shotPage=Math.floor(displayed.findIndex(s=>s.id===state.shotFocus)/pageSize);refresh();
   document.querySelector('[data-shot-card="'+CSS.escape(state.shotFocus)+'"]')?.scrollIntoView({block:'start'});
   return;
  }
  if(target.dataset.pdRemove){state.assets=state.assets.filter(a=>a.key!==target.dataset.pdRemove);state.selected.delete(target.dataset.pdRemove);state.dirty=true;refresh();return;}
  if(target.dataset.pdDivide||target.dataset.pdCombine){reviseShot(target.dataset.pdDivide||target.dataset.pdCombine,Boolean(target.dataset.pdCombine));return;}
  if(target.dataset.pdDeleteShot){if(state.shots.length===1)throw Error('请至少保留一个镜头');if(!confirm('移除该镜头？已有成片仍可在任务列表查看。'))return;state.shots=state.shots.filter(s=>s.id!==target.dataset.pdDeleteShot);state.shotPage=Math.min(state.shotPage,Math.max(0,Math.ceil(state.shots.length/pageSize)-1));state.dirty=true;refresh();return;}
  if(target.dataset.pdMove){const i=state.shots.findIndex(s=>s.id===target.dataset.pdMove),j=i+Number(target.dataset.offset);if(j>=0&&j<state.shots.length){[state.shots[i],state.shots[j]]=[state.shots[j],state.shots[i]];state.dirty=true;refresh();}return;}
  await action(target.dataset.pd);
 })().catch(error=>toast(error.message));});
 document.addEventListener('input',e=>{
  if(e.target.dataset.pdAsset){const item=state.assets.find(a=>a.key===e.target.dataset.pdAsset);if(item){item[e.target.dataset.field]=e.target.value;state.dirty=true;}}
  if(e.target.dataset.pdShot){const item=state.shots.find(s=>s.id===e.target.dataset.pdShot);if(item){item[e.target.dataset.field]=e.target.dataset.field==='seconds'?Number(e.target.value):e.target.value;state.dirty=true;}}
  if(state.dirty){const label=document.querySelector('.pd-save-state');if(label)label.textContent='有未保存编辑';}
 });
 document.addEventListener('change',e=>{(async()=>{
  if(e.target.matches('[data-pd-project]')){
   const nextId=e.target.value;
   if(!nextId){e.target.value=state.projectId||'';return;}
   if(nextId===state.projectId)return;
   if(state.dirty&&!confirm('放弃未保存编辑并切换项目？')){e.target.value=state.projectId||'';return;}
   state.projectId=nextId;state.shotPage=0;state.selected.clear();state.dirty=false;state.videos=null;
   syncProjectState();
   renderedData='';
   if(state.active)refresh();
   await load();
   return;
  }
  if(e.target.matches('[data-pd-script]')&&e.target.value){
   try{await open(state.view,e.target.value);}
   catch(error){e.target.value=project()?.script_id||'';throw error;}
  }
  if(e.target.dataset.pdShotOption){
   const shot=state.shots.find(s=>s.id===e.target.dataset.pdShotOption);
   const field=e.target.dataset.field;
   shot[field]=field==='quality'?Number(e.target.value):e.target.value;
   if(field==='workflow'&&!shotOptions(shot).qualities.includes(shot.quality))shot.quality=undefined;
   state.dirty=true;refresh();
  }
  if(e.target.dataset.pdContinuity){
   const shot=state.shots.find(s=>s.id===e.target.dataset.pdContinuity);
   if(e.target.checked&&shot.images[8]&&!shot.continuity.enabled){
    e.target.checked=false;throw Error('图9已存有普通参考图，请先移到其他槽位');
   }
   if(!e.target.checked&&shot.continuity.enabled)shot.images[8]=null;
   shot.continuity=e.target.checked?{enabled:true,frame:shot.continuity.frame}:{enabled:false,frame:'last'};
   state.dirty=true;refresh();
  }
  if(e.target.dataset.pdMention&&e.target.value){
   const shot=state.shots.find(s=>s.id===e.target.dataset.pdMention);
   const asset=state.assets.find(a=>a.key===e.target.value);
   if(!asset||!shot)return;
   if(!shot.asset_keys.includes(asset.key)&&shot.asset_keys.length>=9)throw Error('单镜头最多关联 9 项资产');
   const input=e.target.closest('[data-shot-card]').querySelector('textarea');
   const index=input.selectionStart??shot.prompt.length,end=input.selectionEnd??index;
   const start=index&&shot.prompt[index-1]==='@'?index-1:index;
   const handle=!/[{}]/.test(asset.name)&&state.assets.filter(item=>item.name===asset.name).length===1?asset.name:asset.key;
   shot.prompt=shot.prompt.slice(0,start)+'@{'+handle+'} '+shot.prompt.slice(end);
   shot.asset_keys=[...new Set([...shot.asset_keys,asset.key])];state.dirty=true;refresh();return;
  }
  if(e.target.dataset.pdFrame){
   const shot=state.shots.find(s=>s.id===e.target.dataset.pdFrame);
   const frame=e.target.value;
   if(!shot.continuity.enabled&&shot.images[8]){refresh();throw Error('图9已存有普通参考图，请先移到其他槽位');}
   shot.continuity={enabled:true,frame};
   shot.images[8]=null;
   state.dirty=true;refresh();
  }
  if(e.target.dataset.pdSelect){e.target.checked?state.selected.add(e.target.dataset.pdSelect):state.selected.delete(e.target.dataset.pdSelect);refresh();}
  if(e.target.matches('[data-pd-workflow]'))state.workflow=e.target.value;
  if(e.target.dataset.pdShotAsset){const shot=state.shots.find(s=>s.id===e.target.dataset.pdShotAsset);shot.asset_keys=e.target.checked?[...new Set([...shot.asset_keys,e.target.value])]:shot.asset_keys.filter(key=>key!==e.target.value);state.dirty=true;refresh();}
  if(e.target.dataset.pdImage&&e.target.value){if(state.dirty)await saveAssets();await request('/studio-api/production/projects/'+state.projectId+'/bind-asset',send({image_id:e.target.value,asset_key:e.target.dataset.pdImage}));await load();}
  if(e.target.dataset.pdShotUpload&&e.target.files.length){
   const id=e.target.dataset.pdShotUpload,files=[...e.target.files];
   if(state.dirty){await saveShots();await load();}
   const shot=state.shots.find(s=>s.id===id),count=shot.continuity.enabled?8:9;
   const slots=Array.from({length:count},(_,i)=>i).filter(i=>!shot.images[i]);
   if(files.length>slots.length)throw Error('参考图空槽不足，请先移除图片');
   for(const [index,file] of files.entries()){
    const body=new FormData();body.append('file',file);
    const image=await request('/studio-api/accounts/upload',{method:'POST',body});
    await request(`/studio-api/production/projects/${state.projectId}/shots/${id}/reference`,send({slot:slots[index],image_id:image.asset_id},'PUT'));
   }
   await load();toast('镜头参考图已保存');
  }
  if(e.target.dataset.pdAssetUpload&&e.target.files.length){if(state.dirty)await saveAssets();const body=new FormData();body.append('file',e.target.files[0]);const image=await request('/studio-api/accounts/upload',{method:'POST',body});await request('/studio-api/production/projects/'+state.projectId+'/bind-asset',send({image_id:image.asset_id,asset_key:e.target.dataset.pdAssetUpload}));await load();toast('参考图已关联该资产');}
 })().catch(error=>toast(error.message));});
 setInterval(()=>{if(state.active&&!state.dirty&&!state.busy&&!foregroundLoads&&!document.querySelector('dialog[open]')&&!editorFocused())load(true).catch(()=>{});},6000);
 return {state,render,open,projectId:()=>state.projectId,async saveCurrent(){if(!state.active||!state.dirty)return;if(state.view==='storyboard')await saveShots();if(state.view==='asset-plan')await saveAssets();},async enter(view){
  const guide=guideStoryboard;
  guideStoryboard=false;
  state.view=view;state.active=true;if(view==='video-render')await window.lichtvConnectors.load();await load();
  if(state.view==='storyboard'&&state.active&&project()?.script_id&&state.assets.length){
   const current=state.projectId;
   const key=JSON.stringify([current,state.assets.map(a=>[a.key,a.name,a.aliases,a.image_ids])]);
   const missing=state.shots.some(shot=>shot.asset_keys.some(key=>{
    const id=state.assets.find(asset=>asset.key===key)?.image_ids?.at(-1);
    return id&&!shot.images.some(image=>image?.id===id);
   }));
   if(!linkedDrafts.has(key)&&(missing||state.shots.some(shot=>shot.sourceDraft))){
    try{
     await request('/studio-api/production/projects/'+current+'/sync-storyboard-assets',send({}));
     linkedDrafts.add(key);
     if(state.active&&state.view==='storyboard'&&state.projectId===current&&!state.dirty)await load();
    }catch(error){
     window.lichtvDiagnostic?.('分镜自动关联',error.message);
     toast('资产自动关联暂未完成，仍可编辑和保存分镜。'+error.message,true);
    }
   }
  }
  if(guide&&state.view==='storyboard'&&state.active&&project()?.script_id&&
     (!state.shots.length||state.shots.every(shot=>shot.sourceDraft))){
   if(state.assets.some(asset=>asset.image_ids?.length)&&(state.defaults?.text||state.stageModels?.storyboard))await action('plan-shots');
  }
 }};
}
