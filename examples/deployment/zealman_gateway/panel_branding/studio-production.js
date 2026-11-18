const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const kinds={character:'角色',location:'场景',prop:'道具'};
const statuses={queued:'排队中',submitting:'正在提交',running:'生成中',done:'已完成',failed:'失败 · 已退款',cancelled:'已取消',review:'待管理员核对'};
export function createProduction({toast,modal,refresh,go,openCanvas,openExport,textModels}) {
 const state={view:'asset-plan',active:false,projects:[],projectId:'',scripts:[],assets:[],workflows:[],items:[],shots:[],jobs:[],videos:null,selected:new Set(),dirty:false,busy:false,workflow:''};
 const send=(body,method='POST')=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 async function request(path,options={}){const response=await fetch(path,{cache:'no-store',...options});const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'内容格式不正确，请检查后重试');return data;}
 const project=()=>state.projects.find(p=>p.id===state.projectId);
 async function load(){
  const [canvas,library,images,workflows,jobs]=await Promise.all([request('/api/h3-canvas'),request('/studio-api/library'),request('/studio-api/canvas/assets'),request('/studio-api/accounts/workflows'),request('/studio-api/accounts/jobs')]);
  state.projects=canvas.files.canvas.projects;state.scripts=library.scripts;state.items=images.items;state.jobs=jobs.items;state.defaults=library.defaults;
  state.workflows=workflows.items.filter(w=>!w.credits_per_second&&!w.reference_required);if(!state.workflow)state.workflow=state.workflows.find(w=>w.id.startsWith('API-B18'))?.id||state.workflows[0]?.id||'';
  if(!project())state.projectId=state.projects[0]?.id||'';
  state.assets=(project()?.production_assets||[]).map(a=>({...a}));
  state.shots=(project()?.nodes||[]).filter(n=>n.type==='api').map((n,i)=>({id:n.id,title:n.title||'镜头'+(i+1),prompt:n.prompt||'',seconds:n.api?.duration||5,continuity:n.continuity||{enabled:false,frame:'last'},asset_keys:[...(n.asset_keys||[])]}));
  state.videos=state.projectId?await request('/studio-api/production/projects/'+state.projectId+'/videos'):null;state.dirty=false;if(state.active)refresh();
 }
 async function open(view,scriptId){
  if(state.dirty&&!confirm('有未保存的编辑，是否离开并重新读取？'))return;
  if(scriptId){const data=await request('/studio-api/canvas/import-script',send({script_id:scriptId}));state.projectId=data.project.id;}
  state.view=view;state.selected.clear();go(view);await load();
 }
 function modelReady(){if(state.defaults?.text)return true;toast('请配置文本模型并设为默认，AI步骤会使用该模型');textModels();return false;}
 function chooser(){return `<section class="ws-panel pd-chooser"><label class="ws-label">当前项目<select data-pd-project><option value="">请选择项目</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${p.id===state.projectId?'selected':''}>${esc(p.title)}</option>`).join('')}</select></label><label class="ws-label">从剧本继续<select data-pd-script><option value="">选择剧本，建立关联项目</option>${state.scripts.map(s=>`<option value="${s.id}">${esc(s.title)}</option>`).join('')}</select></label><span class="pd-save-state">${state.dirty?'有未保存编辑':'已同步到当前账号'}</span></section>`;}
 function button(label,action,primary=false,disabled=false){return `<button class="ws-button ${primary?'ws-primary':''}" data-pd="${action}" ${disabled?'disabled':''}>${label}</button>`;}
 function heading(title,description,actions){return `<header class="ws-heading"><div><span class="ws-eyebrow">STORY PRODUCTION</span><h1>${title}</h1><p>${description}</p></div><div class="pd-actions">${actions}</div></header>`;}
 function assetView(){
  const p=project();
  return heading('先固定人物，再让故事发生。','角色、场景和道具各自生成资产图；后续分镜复用同一组参考。',button('文本模型设置','models')+button('下一步：分镜 →','storyboard',true,!p))+
   chooser()+`<div class="pd-actions pd-toolbar">${button('AI提取资产清单','plan-assets',false,state.busy||!p)}${button('手动添加资产','add-asset',false,!p)}${button('保存清单','save-assets',false,!p)}${button('全选资产','select-all',false,!state.assets.length)}<select data-pd-workflow aria-label="资产图生图工作流">${state.workflows.map(w=>`<option value="${esc(w.id)}" ${w.id===state.workflow?'selected':''}>${esc(w.id.replace(/^API-/,''))}</option>`).join('')}</select>${button(`生成选中 ${state.selected.size} 项资产图`,'generate-assets',true,state.busy||!state.selected.size||!state.workflow)}</div><p class="ws-helper">AI步骤调用你的文本API；生图进入5090队列。仅建立清单不会发起生图，完成后自动关联资产与使用该资产的分镜。</p>
   <div class="pd-assets">${state.assets.map(a=>{const pending=state.jobs.some(j=>j.context?.project_id===state.projectId&&j.context.asset_key===a.key&&['queued','running','submitting'].includes(j.status));return `<article class="ws-panel pd-asset"><header><label><input type="checkbox" data-pd-select="${a.key}" ${state.selected.has(a.key)?'checked':''}>${kinds[a.kind]}</label><span>${pending?'生图排队 / 生成中':(a.image_ids||[]).length+' 张图'}</span></header><label class="ws-label">名称<input data-pd-asset="${a.key}" data-field="name" value="${esc(a.name)}" maxlength="120"></label><label class="ws-label">统一外观描述<textarea data-pd-asset="${a.key}" data-field="description" rows="5" maxlength="6000">${esc(a.description)}</textarea></label><div class="pd-asset-images">${(a.image_ids||[]).map(id=>state.items.find(image=>image.id===id)).filter(Boolean).map(image=>`<a href="${esc(image.url)}" target="_blank" rel="noopener"><img src="${esc(image.url)}" alt="${esc(a.name)}"></a>`).join('')||'<span class="pd-asset-empty">待生成资产图<br>也可上传已有设定图</span>'}</div><label class="ws-button pd-file">上传此资产参考图<input data-pd-asset-upload="${a.key}" type="file" accept="image/png,image/jpeg,image/webp" hidden></label><label class="ws-label">复用我的素材<select data-pd-image="${a.key}"><option value="">选择已有图片</option>${state.items.map(i=>`<option value="${i.id}">${esc(i.name)}</option>`).join('')}</select></label><button class="ws-button" data-pd-remove="${a.key}">移除此项</button></article>`;}).join('')||'<div class="ws-empty"><h3>建立角色、场景与道具清单</h3><p>选择剧本后，使用AI提取或手动添加；已有图片可以直接上传关联。</p></div>'}</div>`;
 }
 function storyboard(){return heading('把剧本，拆成连续的镜头。','每个镜头独立编辑时长、表演与关联资产，保存后同步到原H3画布。',button('AI拆分分镜','plan-shots',false,state.busy||!project())+button('下一步：H3视频 →','canvas',true,!state.shots.length))+
  chooser()+`<div class="pd-actions pd-toolbar">${button('保存分镜','save-shots',true,!state.shots.length)}${button('添加镜头','add-shot',false,!project())}${button('返回资产图','assets')}<span class="ws-helper">${state.shots.length} 个镜头 · 约 ${state.shots.reduce((n,s)=>n+Number(s.seconds),0)} 秒 · 预计 ${state.shots.reduce((n,s)=>n+2*Number(s.seconds),0)} 视频积分</span></div><div class="pd-shots">${state.shots.map((shot,index)=>`<article class="ws-panel pd-shot"><header><strong>镜头 ${index+1}</strong><input data-pd-shot="${shot.id}" data-field="title" aria-label="镜头名称" value="${esc(shot.title)}" maxlength="120"><label>秒 <input data-pd-shot="${shot.id}" data-field="seconds" type="number" min="1" max="15" value="${shot.seconds}"></label><button class="ws-button" data-pd-move="${shot.id}" data-offset="-1" ${index===0?'disabled':''}>↑</button><button class="ws-button" data-pd-move="${shot.id}" data-offset="1" ${index===state.shots.length-1?'disabled':''}>↓</button><button class="ws-button" data-pd-delete-shot="${shot.id}">移除</button></header><div class="dc-continuity"><label><input type="checkbox" data-pd-continuity="${shot.id}" ${shot.continuity.enabled?'checked':''} ${index===0?'disabled':''}>关联前镜头首帧参考</label><select data-pd-frame="${shot.id}"><option value="last" ${shot.continuity.frame==='last'?'selected':''}>上一镜头尾帧</option><option value="random" ${shot.continuity.frame==='random'?'selected':''}>上一镜头随机帧</option></select><small>提示词构图参考 · 占1个参考图槽</small></div><label class="ws-label">视频描述 · 动作 / 景别 / 对白 / 情绪渐变<textarea data-pd-shot="${shot.id}" data-field="prompt" rows="6" maxlength="18000">${esc(shot.prompt)}</textarea></label><div class="pd-shot-refs">${state.assets.map(a=>`<label><input type="checkbox" data-pd-shot-asset="${shot.id}" value="${a.key}" ${shot.asset_keys.includes(a.key)?'checked':''}>${esc(a.name)} <small>${(a.image_ids||[]).length?'有参考图':'待生图'}</small></label>`).join('')||'<p class="ws-helper">还没有统一资产，可先返回资产图建立清单；也可使用U03纯文生视频。</p>'}</div></article>`).join('')||'<div class="ws-empty"><h3>还没有分镜</h3><p>先关联剧本，再使用AI拆分或手动添加。</p></div>'}</div>`;}
 function videoView(){const p=project(),done=new Map((state.videos?.items||[]).map(v=>[v.scene_id,v]));return heading('让每个分镜，都成为成片。','进入原画布提交H3任务；完成视频按分镜顺序汇总，再交给剪映。',button('进入H3批量画布','canvas',true,!p)+button('按分镜顺序导出 →','export',false,!done.size))+chooser()+`<p class="ws-helper">已完成 ${done.size} / ${state.videos?.total_shots||0} 个分镜 · 单卡按队列执行 · 每秒2积分，生成失败退回。</p><div class="pd-videos">${(p?.nodes||[]).map((node,index)=>{const video=done.get(node.id),job=state.jobs.find(j=>j.seconds>0&&j.context?.project_id===p.id&&j.context.scene_id===node.id);return `<article class="ws-panel pd-video"><header><strong>${index+1}. ${esc(node.title||'镜头')}</strong><span>${video?'已完成':job?statuses[job.status]||esc(job.status):'待生成'}</span></header>${video?`<video src="${esc(video.url)}" controls preload="metadata"></video><a class="ws-button" href="${esc(video.url)}" target="_blank" rel="noopener">打开成片</a><button class="ws-button" data-pd-extract="${video.job_id}" data-mode="last">保存尾帧</button><button class="ws-button" data-pd-extract="${video.job_id}" data-mode="random">保存随机帧</button>`:'<div class="pd-asset-empty">等待本镜头成片</div>'}<p>${esc(node.prompt?.slice(0,180))}</p></article>`;}).join('')||'<p class="ws-helper">请先选择项目并创建分镜。</p>'}</div>`;}
 function render(view){state.view=view;return `<div class="pd-workspace">${view==='asset-plan'?assetView():view==='storyboard'?storyboard():videoView()}</div>`;}
 async function saveAssets(){if(!state.projectId)throw Error('请先选择项目');await request('/studio-api/production/projects/'+state.projectId+'/assets',send({items:state.assets},'PUT'));state.dirty=false;}
 async function saveShots(){if(!state.shots.length)throw Error('请至少保留一个镜头');await request('/studio-api/production/projects/'+state.projectId+'/shots',send({shots:state.shots},'PUT'));for(const shot of state.shots)await request('/studio-api/production/projects/'+state.projectId+'/shots/'+shot.id+'/continuity',send(shot.continuity,'PUT'));state.dirty=false;}
 async function action(name){
  if(name==='models'){textModels();return;}
  if(name==='assets'||name==='storyboard'){if(state.dirty){if(state.view==='asset-plan')await saveAssets();else if(state.view==='storyboard')await saveShots();}await open(name==='assets'?'asset-plan':'storyboard');return;}
  if(name==='canvas'){if(state.view==='storyboard')await saveShots();if(state.view==='asset-plan')await saveAssets();await openCanvas(state.projectId);return;}
  if(name==='export'){await openExport(state.projectId);return;}
  if(name==='select-all'){state.selected=state.selected.size===state.assets.length?new Set():new Set(state.assets.map(a=>a.key));refresh();return;}
  if(name==='save-assets'){await saveAssets();await load();toast('资产清单已保存');return;}
  if(name==='save-shots'){await saveShots();await load();toast('分镜已保存，关联资产图已带入镜头');return;}
  if(name==='add-shot'){state.shots.push({id:'shot_'+crypto.randomUUID().replaceAll('-',''),title:'新镜头',prompt:'',seconds:5,asset_keys:[]});state.dirty=true;refresh();return;}
  if(name==='add-asset'){modal('添加角色 / 场景 / 道具',`<label class="ws-label">类型<select name="kind">${Object.entries(kinds).map(([key,label])=>`<option value="${key}">${label}</option>`).join('')}</select></label><label class="ws-label">名称<input name="name" required maxlength="120"></label><label class="ws-label">统一外观描述<textarea name="description" rows="5" maxlength="6000" required></textarea></label><footer><button type="submit" class="ws-button ws-primary">添加并保存</button></footer>`,async form=>{state.assets.push({key:'asset_'+crypto.randomUUID().replaceAll('-',''),kind:form.elements.kind.value,name:form.elements.name.value,description:form.elements.description.value,image_ids:[]});await saveAssets();await load();});return;}
  if(name==='plan-assets'){
   if(!project()?.script_id)throw Error('请先选择关联剧本的项目');if(!modelReady())return;
   if(state.assets.length&&!confirm('重新提取会更新资产描述；保留同标识图片。是否继续？'))return;
   state.busy=true;refresh();try{await request('/studio-api/production/assets',send({script_id:project().script_id}));await load();toast('已从剧本提取资产清单，勾选后生成图片');}finally{state.busy=false;refresh();}return;
  }
  if(name==='generate-assets'){
   if(state.busy)return;if(!state.selected.size||state.selected.size>20)throw Error('每批请选择1–20项资产');await saveAssets();state.busy=true;refresh();state.retryKey ||= crypto.randomUUID();
   try{await request('/studio-api/production/asset-jobs',send({project_id:state.projectId,asset_keys:[...state.selected],workflow_id:state.workflow,idempotency_key:state.retryKey}));state.retryKey=null;state.selected.clear();toast('资产图任务已入队，成功后自动关联分镜');await load();}finally{state.busy=false;refresh();}return;
  }
  if(name==='plan-shots'){
   if(!modelReady())return;if(!state.assets.length)throw Error('请先建立资产清单');if(state.dirty)await saveShots();
   modal('AI拆分分镜',`<p class="ws-helper">使用H3全参考导演Skill和默认文本模型 ${esc(state.defaults.text.model)}，输出英文六段提示词，保留原对白。重新生成会替换当前分镜，服务端保留最近3版。</p><label class="ws-label">本批镜头上限<input name="count" type="number" min="1" max="20" value="12" required></label><label class="ws-label">每镜头目标秒数<input name="seconds" type="number" min="1" max="15" value="5" required></label><footer><button type="submit" class="ws-button ws-primary">生成分镜正文</button></footer>`,async form=>{await request('/studio-api/production/storyboard',send({project_id:state.projectId,shot_count:Number(form.elements.count.value),seconds:Number(form.elements.seconds.value),skill_id:'h3-storyboard-director'}));await load();toast('分镜已生成，参考资产图自动带入镜头');});
  }
 }
 document.addEventListener('click',e=>{const target=e.target.closest('[data-pd],[data-pd-remove],[data-pd-delete-shot],[data-pd-move],[data-pd-extract]');if(!target)return;(async()=>{
  if(target.dataset.pdExtract){await request('/studio-api/production/jobs/'+target.dataset.pdExtract+'/frame',send({frame:target.dataset.mode,seed:0}));toast('参考帧已保存到我的素材库，可用于后续镜头');await load();return;}
  if(target.dataset.pdRemove){state.assets=state.assets.filter(a=>a.key!==target.dataset.pdRemove);state.selected.delete(target.dataset.pdRemove);state.dirty=true;refresh();return;}
  if(target.dataset.pdDeleteShot){state.shots=state.shots.filter(s=>s.id!==target.dataset.pdDeleteShot);state.dirty=true;refresh();return;}
  if(target.dataset.pdMove){const i=state.shots.findIndex(s=>s.id===target.dataset.pdMove),j=i+Number(target.dataset.offset);if(j>=0&&j<state.shots.length){[state.shots[i],state.shots[j]]=[state.shots[j],state.shots[i]];state.dirty=true;refresh();}return;}
  await action(target.dataset.pd);
 })().catch(error=>toast(error.message));});
 document.addEventListener('input',e=>{
  if(e.target.dataset.pdAsset){const item=state.assets.find(a=>a.key===e.target.dataset.pdAsset);if(item){item[e.target.dataset.field]=e.target.value;state.dirty=true;}}
  if(e.target.dataset.pdShot){const item=state.shots.find(s=>s.id===e.target.dataset.pdShot);if(item){item[e.target.dataset.field]=e.target.dataset.field==='seconds'?Number(e.target.value):e.target.value;state.dirty=true;}}
  if(state.dirty){const label=document.querySelector('.pd-save-state');if(label)label.textContent='有未保存编辑';}
 });
 document.addEventListener('change',e=>{(async()=>{
  if(e.target.matches('[data-pd-project]')){if(state.dirty&&!confirm('放弃未保存编辑并切换项目？'))return;state.projectId=e.target.value;state.selected.clear();await load();}
  if(e.target.matches('[data-pd-script]')&&e.target.value)await open(state.view,e.target.value);
  if(e.target.dataset.pdContinuity){const shot=state.shots.find(s=>s.id===e.target.dataset.pdContinuity);shot.continuity={...shot.continuity,enabled:e.target.checked};state.dirty=true;}
  if(e.target.dataset.pdFrame){const shot=state.shots.find(s=>s.id===e.target.dataset.pdFrame);shot.continuity={...shot.continuity,frame:e.target.value};state.dirty=true;}
  if(e.target.dataset.pdSelect){e.target.checked?state.selected.add(e.target.dataset.pdSelect):state.selected.delete(e.target.dataset.pdSelect);refresh();}
  if(e.target.matches('[data-pd-workflow]'))state.workflow=e.target.value;
  if(e.target.dataset.pdShotAsset){const shot=state.shots.find(s=>s.id===e.target.dataset.pdShotAsset);shot.asset_keys=e.target.checked?[...new Set([...shot.asset_keys,e.target.value])]:shot.asset_keys.filter(key=>key!==e.target.value);state.dirty=true;}
  if(e.target.dataset.pdImage&&e.target.value){if(state.dirty)await saveAssets();await request('/studio-api/production/projects/'+state.projectId+'/bind-asset',send({image_id:e.target.value,asset_key:e.target.dataset.pdImage}));await load();}
  if(e.target.dataset.pdAssetUpload&&e.target.files.length){if(state.dirty)await saveAssets();const body=new FormData();body.append('file',e.target.files[0]);const image=await request('/studio-api/accounts/upload',{method:'POST',body});await request('/studio-api/production/projects/'+state.projectId+'/bind-asset',send({image_id:image.asset_id,asset_key:e.target.dataset.pdAssetUpload}));await load();toast('参考图已关联该资产');}
 })().catch(error=>toast(error.message));});
 setInterval(()=>{if(state.active&&!state.dirty&&!state.busy&&!document.querySelector('dialog[open]')&&!document.activeElement?.closest('.pd-workspace input,.pd-workspace textarea,.pd-workspace select'))load().catch(()=>{});},6000);
 return {state,render,open,projectId:()=>state.projectId,async enter(view){state.view=view;state.active=true;await load();}};
}
