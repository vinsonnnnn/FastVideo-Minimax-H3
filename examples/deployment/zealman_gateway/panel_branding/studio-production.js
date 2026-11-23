import {createVisualAssets} from '/studio-visual-assets.js';
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const kinds={character:'角色',location:'场景',prop:'道具'};
const statuses={queued:'排队中',preparing:'准备素材',submitting:'正在提交',running:'生成中',done:'已完成',failed:'失败 · 已退款',cancelled:'已取消',review:'待管理员核对'};
export function createProduction({toast,modal,refresh,go,openCanvas,openExport,textModels}) {
 const state={view:'asset-plan',active:false,projects:[],projectId:'',scripts:[],assets:[],workflows:[],items:[],shots:[],jobs:[],videos:null,selected:new Set(),dirty:false,busy:false,workflow:'',shotPage:0,descending:localStorage.getItem('lichtv-shot-order')!=='asc',ratio:'1:1 (Square)',megapixels:1};
 const send=(body,method='POST')=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 async function request(path,options={}){const response=await fetch(path,{cache:'no-store',...options});const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'内容格式不正确，请检查后重试');return data;}
 const project=()=>state.projects.find(p=>p.id===state.projectId);
 const visualAssets=createVisualAssets({state,project,request,send,modal,load,refresh,toast,saveAssets,action});
 async function load(){
  const [canvas,library,images,workflows,jobs,videoWorkflows]=await Promise.all([request('/api/h3-canvas'),request('/studio-api/library'),request('/studio-api/canvas/assets'),request('/studio-api/production/image-workflows'),request('/studio-api/accounts/jobs'),request('/studio-api/accounts/workflows')]);
  state.projects=canvas.files.canvas.projects;state.scripts=library.scripts;state.items=images.items;state.jobs=jobs.items;state.defaults=library.defaults;state.platformTextReady=library.platform_text_ready;
  state.videoWorkflows=videoWorkflows.items.filter(w=>w.credits_per_second>0);state.workflows=workflows.items;if(!state.workflows.some(w=>w.id===state.workflow))state.workflow=state.workflows.find(w=>w.id.startsWith('API-B18'))?.id||state.workflows[0]?.id||'';
  if(!project())state.projectId=canvas.files.canvas.activeId||state.projects[0]?.id||'';
  state.assets=(project()?.production_assets||[]).map(a=>({...a}));
  state.shots=(project()?.nodes||[]).filter(n=>n.type==='api').map((n,i)=>({id:n.id,title:n.title||'镜头'+(i+1),prompt:n.prompt||'',seconds:n.api?.duration||5,continuity:n.continuity||{enabled:false,frame:'last'},workflow:n.api?.workflowId,ratio:n.api?.aspectRatio,quality:n.api?.megapixels,images:[...(n.images||[])],asset_keys:[...(n.asset_keys||[])]}));
  state.shotPage=Math.min(state.shotPage,Math.max(0,Math.ceil(state.shots.length/8)-1));
  state.videos=state.projectId?await request('/studio-api/production/projects/'+state.projectId+'/videos'):null;state.dirty=false;if(state.active)refresh();
 }
 async function open(view,scriptId){
  if(state.dirty&&!confirm('有未保存的编辑，是否离开并重新读取？'))return;
  if(scriptId){const data=await request('/studio-api/canvas/import-script',send({script_id:scriptId}));state.projectId=data.project.id;}
  state.view=view;state.selected.clear();state.shotPage=0;go(view);
 }
 function modelReady(){if(state.defaults?.text||state.platformTextReady)return true;textModels();toast('请配置文本模型并设为默认，AI步骤会使用该模型',true);return false;}
 function chooser(){return `<section class="ws-panel pd-chooser"><label class="ws-label">当前项目<select data-pd-project><option value="">请选择项目</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${p.id===state.projectId?'selected':''}>${esc(p.title)}</option>`).join('')}</select></label><label class="ws-label">从剧本继续<select data-pd-script><option value="">选择剧本，建立关联项目</option>${state.scripts.map(s=>`<option value="${s.id}">${esc(s.title)}</option>`).join('')}</select></label><span class="pd-save-state">${state.dirty?'有未保存编辑':'已同步到当前账号'}</span></section>`;}
 function button(label,action,primary=false,disabled=false){return `<button class="ws-button ${primary?'ws-primary':''}" data-pd="${action}" ${disabled?'disabled':''}>${label}</button>`;}
 function heading(title,description,actions){return `<header class="ws-heading"><div><span class="ws-eyebrow">STORY PRODUCTION</span><h1>${title}</h1><p>${description}</p></div><div class="pd-actions">${actions}</div></header>`;}
 function assetView(){return visualAssets.render();}
 function shotMedia(shot){
  const cards=shot.images.map((image,index)=>{
   if(!image)return '';
   const frozen=shot.continuity.enabled&&index===8;
   const controls=frozen?'':`<button type="button" data-pd-replace="${esc(shot.id)}" data-slot="${index}">替换</button><button type="button" data-pd-shift="${esc(shot.id)}" data-slot="${index}" data-target="${index-1}" ${index===0?'disabled':''} aria-label="向前移动">←</button><button type="button" data-pd-shift="${esc(shot.id)}" data-slot="${index}" data-target="${index+1}" ${index>=(shot.continuity.enabled?7:8)?'disabled':''} aria-label="向后移动">→</button>`;
   return `<figure class="pd-reference"><a href="${esc(image.path||image.url)}" target="_blank" rel="noopener"><img src="${esc(image.path||image.url)}" alt="图${index+1}" loading="lazy"><span class="pd-img-fallback" hidden>预览不可用</span></a><figcaption>图${index+1}${frozen?' · 接续':''}</figcaption><div>${controls}<button type="button" data-pd-clear-image="${esc(shot.id)}" data-slot="${index}">移除</button></div></figure>`;
  }).join('');
  return `<div class="pd-shot-media">${cards||'<span class="pd-asset-empty">此镜头还没有参考图</span>'}</div><div class="pd-actions"><label class="ws-button pd-file">上传镜头参考图<input type="file" data-pd-shot-upload="${esc(shot.id)}" accept="image/png,image/jpeg,image/webp" multiple hidden></label><button class="ws-button" data-pd-pick-image="${esc(shot.id)}">从素材库选图</button><small class="ws-helper">图槽对应提示词中的 Picture 编号。调整后请核对引用。</small></div>`;
 }
 async function changeReference(shotId,body){
  if(state.dirty)await saveShots();
  await request(`/studio-api/production/projects/${state.projectId}/shots/${shotId}/reference`,send(body,'PUT'));
  await load();
 }
 function chooseShotImage(shotId,slot){
  const shot=state.shots.find(s=>s.id===shotId);
  const end=shot.continuity.enabled?8:9;
  if(slot===undefined)slot=Array.from({length:end},(_,i)=>i).find(i=>!shot.images[i]);
  if(slot===undefined)throw Error('参考图槽已满，请先移除或替换一张');
  const dialog=modal('选择参考图 · 图'+(slot+1),`<div class="pd-picker">${state.items.map(image=>`<button type="button" class="pd-reference" data-pd-choose="${esc(image.id)}" title="${esc(image.name)}"><img src="${esc(image.url)}" alt="" loading="lazy"><span class="pd-img-fallback" hidden>预览不可用</span><small>${esc(image.name)}</small></button>`).join('')||'<p>暂无素材，可先在镜头上上传图片。</p>'}</div>`);
  dialog.addEventListener('click',async event=>{
   const button=event.target.closest('[data-pd-choose]');
   if(!button||dialog.dataset.saving)return;
   dialog.dataset.saving='true';button.disabled=true;
   try{await changeReference(shotId,{slot,image_id:button.dataset.pdChoose});dialog.close();}
   catch(error){toast(error.message,true);button.disabled=false;}
   finally{delete dialog.dataset.saving;}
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
  const shot=state.shots.find(s=>s.id===shotId);
  if(!shot?.prompt.trim())throw Error('请先填写镜头描述');
  if(state.dirty)await saveShots();
  const hasRefs=shot.images.some(Boolean)||shot.continuity.enabled||shot.asset_keys.some(key=>state.assets.find(a=>a.key===key)?.image_ids?.length);
  const candidates=state.videoWorkflows.filter(w=>Boolean(w.reference_required)===hasRefs);
  if(!candidates.length)throw Error('没有匹配当前参考图设置的视频工作流');
  const initial=candidates.find(w=>w.id===shot.workflow)||candidates[0];
  const projectId=state.projectId;
  const dialog=modal('生成此镜头视频',`<p class="ws-helper">${esc(shot.title)} · ${shot.seconds} 秒 · 预计 ${shot.seconds*2} 积分</p><label class="ws-label">工作流<select name="workflow">${candidates.map(w=>`<option value="${esc(w.id)}" ${w.id===initial.id?'selected':''}>${esc(w.id.replace(/^API-/,''))}</option>`).join('')}</select></label><label class="ws-label">画幅<select name="ratio">${[['16:9 (Widescreen)','横屏 16:9'],['9:16 (Portrait Widescreen)','竖屏 9:16'],['1:1 (Square)','方形 1:1']].map(([v,t])=>`<option value="${v}" ${v===shot.ratio?'selected':''}>${t}</option>`).join('')}</select></label><label class="ws-label">基础分辨率<select name="quality"></select></label><p class="ws-helper">高清档耗时和显存需求更高。生成结果会出现在此镜头及视频制作页。</p><footer><button type="submit" class="ws-button ws-primary">提交生成任务</button></footer>`,async form=>{
   const body={workflow_id:form.elements.workflow.value,aspect_ratio:form.elements.ratio.value};
   if(form.elements.quality.value)body.megapixels=Number(form.elements.quality.value);
   const fingerprint=JSON.stringify([projectId,shotId,shot.prompt,shot.seconds,body]);
   if(state.shotSubmission?.fingerprint!==fingerprint)state.shotSubmission={fingerprint,key:crypto.randomUUID()};
   await request('/studio-api/canvas/checkpoint',send({}));
   await request(`/studio-api/production/projects/${projectId}/shots/${shotId}/video`,send({...body,idempotency_key:state.shotSubmission.key}));
   state.shotSubmission=null;
   toast('镜头已入队，可在此查看状态');
   await load();
  });
  const workflow=dialog.querySelector('[name=workflow]'),quality=dialog.querySelector('[name=quality]');
  function updateQuality(){
   const options=candidates.find(w=>w.id===workflow.value)?.video_qualities||[];
   quality.innerHTML=options.map(q=>`<option value="${q}" ${q===shot.quality?'selected':''}>${({0.4:'480p 级',0.9:'720p 级',2:'1080p 级 · 试用'})[q]}</option>`).join('')||'<option value="">工作流预设</option>';
  }
  workflow.addEventListener('change',updateQuality);updateQuality();
 }
 function storyboard(){return heading('把剧本，拆成连续的镜头。','每个镜头独立编辑时长、表演与关联资产，保存后同步到原H3画布。',button('从分镜拆解资产','plan-story-assets',false,state.busy||!project())+button('AI拆分分镜','plan-shots',false,state.busy||!project())+button('去画布精修','canvas',false,!state.shots.length))+
  chooser()+`<div class="pd-actions pd-toolbar">${button('保存分镜','save-shots',true,!state.shots.length)}${button('添加镜头','add-shot',false,!project())+button(state.descending?'倒序显示 ↓':'正序显示 ↑','toggle-order')}${button('返回资产图','assets')}<span class="ws-helper">${state.shots.length} 个镜头 · 约 ${state.shots.reduce((n,s)=>n+Number(s.seconds),0)} 秒 · 预计 ${state.shots.reduce((n,s)=>n+2*Number(s.seconds),0)} 视频积分</span></div>${shotPager()}<div class="pd-shots">${(state.descending?[...state.shots].reverse():state.shots).slice(state.shotPage*pageSize,(state.shotPage+1)*pageSize).map(shot=>{const index=state.shots.indexOf(shot);return`<article class="ws-panel pd-shot"><header><strong>镜头 ${index+1}</strong><input data-pd-shot="${shot.id}" data-field="title" aria-label="镜头名称" value="${esc(shot.title)}" maxlength="120"><label>秒 <input data-pd-shot="${shot.id}" data-field="seconds" type="number" min="1" max="15" value="${shot.seconds}"></label><button class="ws-button" data-pd-move="${shot.id}" data-offset="-1" ${index===0?'disabled':''}>↑</button><button class="ws-button" data-pd-move="${shot.id}" data-offset="1" ${index===state.shots.length-1?'disabled':''}>↓</button><button class="ws-button" data-pd-delete-shot="${shot.id}">移除</button></header>${shotMedia(shot)}<button class="ws-button" data-pd-pick-frame="${shot.id}">自由选帧 / 上传参考图片</button><div class="dc-continuity"><label><input type="checkbox" data-pd-continuity="${shot.id}" ${shot.continuity.enabled?'checked':''} ${index===0?'disabled':''}>镜头接续参考</label><select data-pd-frame="${shot.id}"><option value="last" ${shot.continuity.frame==='last'?'selected':''}>上一镜头尾帧</option><option value="random" ${shot.continuity.frame==='random'?'selected':''}>上一镜头随机帧</option>${shot.continuity.frame==='at'?'<option value="at" selected>已选视频帧</option>':''}${shot.continuity.frame==='upload'?'<option value="upload" selected>自选图片</option>':''}</select><small>提示词构图参考 · 占1个参考图槽</small></div><label class="ws-label">视频描述 · 动作 / 景别 / 对白 / 情绪渐变<textarea data-pd-shot="${shot.id}" data-field="prompt" rows="6" maxlength="18000">${esc(shot.prompt)}</textarea></label><div class="pd-shot-refs">${state.assets.map(a=>`<label><input type="checkbox" data-pd-shot-asset="${shot.id}" value="${a.key}" ${shot.asset_keys.includes(a.key)?'checked':''}>${esc(a.name)} <small>${(a.image_ids||[]).length?'有参考图':'待生图'}</small></label>`).join('')||'<p class="ws-helper">还没有统一资产，可先返回资产图建立清单；也可使用U03纯文生视频。</p>'}</div>${shotVideo(shot)}</article>`;}).join('')||'<div class="ws-empty"><h3>还没有分镜</h3><p>先关联剧本，再使用AI拆分或手动添加。</p></div>'}</div>`;}
 function videoView(){const p=project(),done=new Map((state.videos?.items||[]).map(v=>[v.scene_id,v]));return heading('让每个分镜，都成为成片。','进入原画布提交H3任务；完成视频按分镜顺序汇总，再交给剪映。',button('进入H3批量画布','canvas',true,!p)+button('按分镜顺序导出 →','export',false,!done.size))+chooser()+`<p class="ws-helper">已完成 ${done.size} / ${state.videos?.total_shots||0} 个分镜 · 单卡按队列执行 · 每秒2积分，生成失败退回。</p><div class="pd-videos">${(p?.nodes||[]).map((node,index)=>{const video=done.get(node.id),job=state.jobs.find(j=>j.seconds>0&&j.context?.project_id===p.id&&j.context.scene_id===node.id);return `<article class="ws-panel pd-video"><header><strong>${index+1}. ${esc(node.title||'镜头')}</strong><span>${video?'已完成':job?statuses[job.status]||esc(job.status):'待生成'}</span></header>${video?`<video src="${esc(video.url)}" controls preload="metadata"></video><a class="ws-button" href="${esc(video.url)}" target="_blank" rel="noopener">打开成片</a><button class="ws-button" data-pd-extract="${video.job_id}" data-mode="last">保存尾帧</button><button class="ws-button" data-pd-extract="${video.job_id}" data-mode="random">保存随机帧</button>`:'<div class="pd-asset-empty">等待本镜头成片</div>'}<p>${esc(node.prompt?.slice(0,180))}</p></article>`;}).join('')||'<p class="ws-helper">请先选择项目并创建分镜。</p>'}</div>`;}
 function render(view){state.view=view;return `<div class="pd-workspace">${view==='asset-plan'?assetView():view==='storyboard'?storyboard():videoView()}</div>`;}
 async function saveAssets(){if(!state.projectId)throw Error('请先选择项目');await request('/studio-api/production/projects/'+state.projectId+'/assets',send({items:state.assets},'PUT'));state.dirty=false;}
 async function saveShots(){if(!state.shots.length)throw Error('请至少保留一个镜头');await request('/studio-api/production/projects/'+state.projectId+'/shots',send({shots:state.shots},'PUT'));for(const shot of state.shots)await request('/studio-api/production/projects/'+state.projectId+'/shots/'+shot.id+'/continuity',send(shot.continuity||{enabled:false,frame:'last'},'PUT'));state.dirty=false;}
 async function action(name){
  if(name==='toggle-order'){state.descending=!state.descending;localStorage.setItem('lichtv-shot-order',state.descending?'desc':'asc');state.shotPage=0;refresh();return;}
  if(name==='prev-page'||name==='next-page'){state.shotPage+=name==='prev-page'?-1:1;refresh();return;}
  if(name==='models'){textModels();return;}
  if(name==='assets'||name==='storyboard'){if(state.dirty){if(state.view==='asset-plan')await saveAssets();else if(state.view==='storyboard')await saveShots();}await open(name==='assets'?'asset-plan':'storyboard');return;}
  if(name==='canvas'){if(state.view==='storyboard')await saveShots();if(state.view==='asset-plan')await saveAssets();await openCanvas(state.projectId);return;}
  if(name==='export'){await openExport(state.projectId);return;}
  if(name==='select-all'){state.selected=state.selected.size===state.assets.length?new Set():new Set(state.assets.map(a=>a.key));refresh();return;}
  if(name==='save-assets'){await saveAssets();await load();toast('资产清单已保存');return;}
  if(name==='save-shots'){await saveShots();await load();toast('分镜已保存，关联资产图已带入镜头');return;}
  if(name==='add-shot'){state.shotPage=state.descending?0:Math.floor(state.shots.length/pageSize);state.shots.push({id:'shot_'+crypto.randomUUID().replaceAll('-',''),title:'新镜头',prompt:'',seconds:5,images:[],continuity:{enabled:false,frame:'last'},asset_keys:[]});state.dirty=true;refresh();return;}
  if(name==='add-asset'){modal('添加角色 / 场景 / 道具',`<label class="ws-label">类型<select name="kind">${Object.entries(kinds).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')}</select></label><label class="ws-label">名称<input name="name" required maxlength="120"></label><label class="ws-label">统一外观描述<textarea name="description" rows="5" maxlength="6000" required></textarea></label><footer><button type="submit" class="ws-button ws-primary">添加并保存</button></footer>`,async form=>{state.assets.push({key:'asset_'+crypto.randomUUID().replaceAll('-',''),kind:form.elements.kind.value,name:form.elements.name.value,description:form.elements.description.value,image_ids:[]});await saveAssets();await load();});return;}
  if(name==='plan-assets'||name==='plan-story-assets'){
   if(state.busy)return;
   if(!project()?.script_id)throw Error('请先选择关联剧本的项目');if(!modelReady())return;if(state.dirty){if(name==='plan-story-assets')await saveShots();else await saveAssets();}
   if(state.assets.length&&!confirm('Skill将合并同名设定并更新描述，保留已有图片、其他资产与分镜。是否继续？'))return;
   state.busy=true;refresh();try{await request('/studio-api/production/assets',send({script_id:project().script_id,project_id:state.projectId,source:name==='plan-story-assets'?'storyboard':'script'}));await load();if(name==='plan-story-assets')go('asset-plan');toast('已提取角色、场景与道具，原分镜已保留');}finally{state.busy=false;refresh();}return;
  }
  if(name==='generate-assets'){
   if(state.busy)return;if(!state.selected.size||state.selected.size>20)throw Error('每批请选择1–20项资产');state.busy=true;refresh();
   const selection={project_id:state.projectId,asset_keys:[...state.selected],workflow_id:state.workflow,aspect_ratio:state.ratio,megapixels:state.megapixels};
   const fingerprint=JSON.stringify([selection,state.assets]);
   if(state.assetSubmission?.fingerprint!==fingerprint)state.assetSubmission={fingerprint,key:crypto.randomUUID()};
   try{await saveAssets();await request('/studio-api/production/asset-jobs',send({...selection,idempotency_key:state.assetSubmission.key}));state.assetSubmission=null;state.selected.clear();toast('资产图任务已入队，成功后自动关联分镜');await load();}finally{state.busy=false;refresh();}return;
  }
  if(name==='plan-shots'){
   if(!modelReady())return;if(!state.assets.length)throw Error('请先建立资产清单');if(state.dirty)await saveShots();
   modal('AI拆分分镜',`<p class="ws-helper">使用H3全参考导演Skill和默认文本模型 ${esc(state.defaults.text?.model||'平台默认文本模型')}，输出英文六段提示词，保留原对白。重新生成会替换当前分镜，服务端保留最近3版。</p><label class="ws-label">本批镜头上限<input name="count" type="number" min="1" max="20" value="12" required></label><label class="ws-label">每镜头目标秒数<input name="seconds" type="number" min="1" max="15" value="5" required></label><footer><button type="submit" class="ws-button ws-primary">生成分镜正文</button></footer>`,async form=>{await request('/studio-api/production/storyboard',send({project_id:state.projectId,shot_count:Number(form.elements.count.value),seconds:Number(form.elements.seconds.value),skill_id:'h3-storyboard-director'}));await load();toast('分镜已生成，参考资产图自动带入镜头');});
  }
 }
 document.addEventListener('click',e=>{const target=e.target.closest('[data-pd-pick-image],[data-pd-clear-image],[data-pd-shift],[data-pd-replace],[data-pd-generate-shot],[data-pd-pick-frame],[data-pd],[data-pd-remove],[data-pd-delete-shot],[data-pd-move],[data-pd-extract]');if(!target)return;(async()=>{
  if(target.dataset.pdPickImage||target.dataset.pdReplace){chooseShotImage(target.dataset.pdPickImage||target.dataset.pdReplace,target.dataset.slot===undefined?undefined:Number(target.dataset.slot));return;}
  if(target.dataset.pdClearImage){if(confirm('移除这张镜头参考图？素材库中的原图会保留。'))await changeReference(target.dataset.pdClearImage,{slot:Number(target.dataset.slot)});return;}
  if(target.dataset.pdShift){await changeReference(target.dataset.pdShift,{slot:Number(target.dataset.slot),target:Number(target.dataset.target)});return;}
  if(target.dataset.pdGenerateShot){await generateShot(target.dataset.pdGenerateShot);return;}
  if(target.dataset.pdPickFrame){if(state.dirty)await saveShots();window.dispatchEvent(new CustomEvent('lichtv:choose-reference',{detail:{projectId:state.projectId,nodeId:target.dataset.pdPickFrame,onSaved:()=>load()}}));return;}
  if(target.dataset.pdExtract){await request('/studio-api/production/jobs/'+target.dataset.pdExtract+'/frame',send({frame:target.dataset.mode,seed:0}));toast('参考帧已保存到我的素材库，可用于后续镜头');await load();return;}
  if(target.dataset.pdRemove){state.assets=state.assets.filter(a=>a.key!==target.dataset.pdRemove);state.selected.delete(target.dataset.pdRemove);state.dirty=true;refresh();return;}
  if(target.dataset.pdDeleteShot){state.shots=state.shots.filter(s=>s.id!==target.dataset.pdDeleteShot);state.shotPage=Math.min(state.shotPage,Math.max(0,Math.ceil(state.shots.length/pageSize)-1));state.dirty=true;refresh();return;}
  if(target.dataset.pdMove){const i=state.shots.findIndex(s=>s.id===target.dataset.pdMove),j=i+Number(target.dataset.offset);if(j>=0&&j<state.shots.length){[state.shots[i],state.shots[j]]=[state.shots[j],state.shots[i]];state.dirty=true;refresh();}return;}
  await action(target.dataset.pd);
 })().catch(error=>toast(error.message));});
 document.addEventListener('input',e=>{
  if(e.target.dataset.pdAsset){const item=state.assets.find(a=>a.key===e.target.dataset.pdAsset);if(item){item[e.target.dataset.field]=e.target.value;state.dirty=true;}}
  if(e.target.dataset.pdShot){const item=state.shots.find(s=>s.id===e.target.dataset.pdShot);if(item){item[e.target.dataset.field]=e.target.dataset.field==='seconds'?Number(e.target.value):e.target.value;state.dirty=true;}}
  if(state.dirty){const label=document.querySelector('.pd-save-state');if(label)label.textContent='有未保存编辑';}
 });
 document.addEventListener('change',e=>{(async()=>{
  if(e.target.matches('[data-pd-project]')){if(state.dirty&&!confirm('放弃未保存编辑并切换项目？'))return;state.projectId=e.target.value;state.shotPage=0;state.selected.clear();await load();}
  if(e.target.matches('[data-pd-script]')&&e.target.value)await open(state.view,e.target.value);
  if(e.target.dataset.pdContinuity){const shot=state.shots.find(s=>s.id===e.target.dataset.pdContinuity);shot.continuity={...shot.continuity,enabled:e.target.checked};state.dirty=true;}
  if(e.target.dataset.pdFrame){const shot=state.shots.find(s=>s.id===e.target.dataset.pdFrame);shot.continuity={...shot.continuity,frame:e.target.value};state.dirty=true;}
  if(e.target.dataset.pdSelect){e.target.checked?state.selected.add(e.target.dataset.pdSelect):state.selected.delete(e.target.dataset.pdSelect);refresh();}
  if(e.target.matches('[data-pd-workflow]'))state.workflow=e.target.value;
  if(e.target.dataset.pdShotAsset){const shot=state.shots.find(s=>s.id===e.target.dataset.pdShotAsset);shot.asset_keys=e.target.checked?[...new Set([...shot.asset_keys,e.target.value])]:shot.asset_keys.filter(key=>key!==e.target.value);state.dirty=true;refresh();}
  if(e.target.dataset.pdImage&&e.target.value){if(state.dirty)await saveAssets();await request('/studio-api/production/projects/'+state.projectId+'/bind-asset',send({image_id:e.target.value,asset_key:e.target.dataset.pdImage}));await load();}
  if(e.target.dataset.pdShotUpload&&e.target.files.length){
   const id=e.target.dataset.pdShotUpload,files=[...e.target.files];
   const shot=state.shots.find(s=>s.id===id),count=shot.continuity.enabled?8:9;
   const slots=Array.from({length:count},(_,i)=>i).filter(i=>!shot.images[i]);
   if(files.length>slots.length)throw Error('参考图空槽不足，请移除图片或分批上传');
   if(state.dirty)await saveShots();
   for(const [index,file] of files.entries()){
    const body=new FormData();body.append('file',file);
    const image=await request('/studio-api/accounts/upload',{method:'POST',body});
    await request(`/studio-api/production/projects/${state.projectId}/shots/${id}/reference`,send({slot:slots[index],image_id:image.asset_id},'PUT'));
   }
   await load();toast('镜头参考图已保存');
  }
  if(e.target.dataset.pdAssetUpload&&e.target.files.length){if(state.dirty)await saveAssets();const body=new FormData();body.append('file',e.target.files[0]);const image=await request('/studio-api/accounts/upload',{method:'POST',body});await request('/studio-api/production/projects/'+state.projectId+'/bind-asset',send({image_id:image.asset_id,asset_key:e.target.dataset.pdAssetUpload}));await load();toast('参考图已关联该资产');}
 })().catch(error=>toast(error.message));});
 setInterval(()=>{if(state.active&&!state.dirty&&!state.busy&&!document.querySelector('dialog[open]')&&!document.activeElement?.closest('.pd-workspace input,.pd-workspace textarea,.pd-workspace select'))load().catch(()=>{});},6000);
 return {state,render,open,projectId:()=>state.projectId,async enter(view){state.view=view;state.active=true;await load();}};
}
