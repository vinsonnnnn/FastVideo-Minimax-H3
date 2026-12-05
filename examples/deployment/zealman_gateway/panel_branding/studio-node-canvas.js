const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const types = {character:'角色',location:'场景',prop:'道具',image:'图片',style:'风格',shot:'视频'};
const statusNames = {queued:'排队中',preparing:'准备中',submitting:'提交中',running:'生成中',review:'待核对',done:'已完成',failed:'失败',cancelled:'已取消'};
const newId = () => [...crypto.getRandomValues(new Uint8Array(16))].map(byte=>byte.toString(16).padStart(2,'0')).join('');
const defaults = {workflow:null,ratio:null,seconds:5,quality:null};
const size = node => node.kind==='shot'?{w:520,h:500}:{w:195,h:159};

export function createNodeCanvas({toast,modal,refresh}) {
  const state={active:false,items:[],assets:[],styles:[],projects:[],workflows:[],graph:null,selected:new Set(),
    jobs:[],zoom:1,panning:false,source:null,dirty:false,status:'',busy:false,search:'',expanded:new Set(),
    libraryHidden:localStorage.getItem('lichtv-node-library-hidden')==='1',highlight:null};
  let saveTimer, writing, dragging=false, loadSequence=0;
  async function request(path,body,method='POST') {
    const res=await fetch(path,body===undefined?{cache:'no-store'}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data=await res.json();
    if(!res.ok)throw Error(typeof data.detail==='string'?data.detail:'节点画布请求失败');
    return data;
  }
  const graphs='/studio-api/node-canvas';
  const route=id=>graphs+'/'+id;
  const jobFor=id=>state.jobs.find(job=>job.context?.node_shot_id===id);
  const workspace=()=>document.querySelector('.nc-workspace');
  const viewport=()=>document.querySelector('.nc-viewport');
  const graphNodes=()=>state.graph?.nodes||[];
  const byId=id=>graphNodes().find(n=>n.id===id);
  function setStatus(message) {
    state.status=message;
    const label=workspace()?.querySelector('.nc-status');
    if(label)label.textContent=message;
  }
  async function load(id) {
    const sequence=++loadSequence;
    await save();
    const value=await request(route(id));
    if(sequence!==loadSequence||!state.active)return;
    state.jobs=value.jobs;
    window.lichtvDiagnostic?.('打开节点画布',value.id);
    state.graph=value;
    state.selected.clear();state.expanded.clear();
    state.source=null;state.highlight=null;
    state.status='已同步';
    localStorage.setItem('lichtv-node-graph',id);
    refresh();restoreView();
  }
  async function enter() {
    state.active=true;
    const [items, assets, styles, projects, workflows]=await Promise.all([
      request(graphs),request('/studio-api/canvas/assets'),request('/studio-api/production/styles'),
      request('/api/h3-canvas'),request('/studio-api/accounts/workflows')
    ]);
    state.items=items.items;
    state.assets=assets.items;
    state.styles=styles.items;
    state.projects=projects.files.canvas.projects;
    state.workflows=workflows.items.filter(w=>w.credits_per_second>0);
    const id=localStorage.getItem('lichtv-node-graph');
    if(!state.graph&&state.items.length)await load(state.items.find(item=>item.id===id)?.id||state.items[0].id);
    if(state.active){rerender();restoreView();}
  }
  async function save() {
    if(writing)await writing;
    if(!state.dirty||!state.graph)return;
    clearTimeout(saveTimer);
    const graph=state.graph;
    const payload={title:graph.title,nodes:graph.nodes,edges:graph.edges,revision:graph.revision,video_defaults:graph.video_defaults};
    state.dirty=false;
    setStatus('保存中…');
    writing=request(route(graph.id),payload,'PUT');
    try {
      graph.revision=(await writing).revision;
      setStatus(state.dirty?'有改动待保存':'已同步');
    } catch(error) {
      state.dirty=true;
      setStatus(error.message);
      throw error;
    } finally {writing=null;}
  }
  function changed() {
    state.dirty=true;
    setStatus('待保存');
    clearTimeout(saveTimer);
    saveTimer=setTimeout(()=>save().catch(error=>toast(error.message,true)),550);
  }
  function rerender() {
    const old=viewport();
    const x=old?.scrollLeft||0,y=old?.scrollTop||0;
    refresh();
    if(viewport()){viewport().scrollLeft=x;viewport().scrollTop=y;}
  }
  function newGraph(importing) {
    const choices=state.projects.map(p=>`<option value="${esc(p.id)}">${esc(p.title)}</option>`).join('');
    if(importing&&!choices){toast('批量生成板还没有项目',true);return;}
    modal(importing?'从批量生成板导入':'新建节点画布',importing?
      `<label class="ws-label">批量生成板项目<select name="source_project_id">${choices}</select></label><p>镜头和可访问的素材会复制成独立节点。</p><footer><button class="ws-button ws-primary" type="submit">导入</button></footer>`:
      '<label class="ws-label">画布名称<input name="title" value="未命名节点画布" required maxlength="120"></label><footer><button class="ws-button ws-primary" type="submit">创建</button></footer>',async form=>{
        await save();
        const graph=await request(graphs,importing?{source_project_id:form.elements.source_project_id.value}:{title:form.elements.title.value});
        state.items.unshift(graph);
        await load(graph.id);
      });
  }
  function add(kind,details={},point) {
    if(!state.graph)return;
    if(graphNodes().length>=350){toast('当前画布已达节点上限',true);return;}
    const area=viewport();
    const shot=kind==='shot';
    const count=graphNodes().filter(node=>(node.kind==='shot')===shot).length;
    const x=Math.min(19500,Math.round((area?.scrollLeft||0)/state.zoom)+(shot?275+(count%3)*545:40));
    const y=Math.min(19500,Math.round((area?.scrollTop||0)/state.zoom)+40+(shot?Math.floor(count/3)*575:count*179));
    const node={id:newId(),kind,name:shot?`视频 ${count+1}`:types[kind],...defaults,prompt:'',x,y,
      ...(shot?{independent:false,references:[],excluded_refs:[],continuity:'off'}:{}),...details,...point};
    state.graph.nodes.push(node);changed();rerender();return node;
  }
  function focusMode(enabled=!document.body.classList.contains('nc-is-fullscreen')){
    document.body.classList.toggle('nc-is-fullscreen',enabled&&state.active);
    const button=workspace()?.querySelector('[data-nc-action=fullscreen]');
    if(button)button.textContent=enabled?'退出全屏':'画布全屏';
  }
  document.addEventListener('keydown',event=>{
    if(!state.active||document.querySelector('dialog[open]'))return;
    if(event.key==='Escape'&&document.body.classList.contains('nc-is-fullscreen'))focusMode(false);
    if(event.altKey&&event.key.toLowerCase()==='f'){event.preventDefault();focusMode();}
    if(event.altKey&&event.key.toLowerCase()==='m'){event.preventDefault();toggleLibrary();}
  });
  document.addEventListener('dblclick',event=>{
    if(!state.active||!state.graph||!event.target.closest('.nc-viewport')||event.target.closest('.nc-node,button'))return;
    const at=point(event);
    const dialog=modal('在这里新建节点',`<div class="pd-actions">${Object.entries(types).filter(([kind])=>kind!=='style').map(([kind,label])=>`<button type="button" class="ws-button ${kind==='shot'?'ws-primary':''}" data-create-node="${kind}">${label}</button>`).join('')}</div>`);
    dialog.addEventListener('click',e=>{
      const type=e.target.closest('[data-create-node]')?.dataset.createNode;
      if(!type)return;
      dialog.close();
      const node=add(type,{},at);
      if(node){const input=workspace()?.querySelector(`[data-nc-node="${node.id}"] [data-nc-field="name"]`);input?.focus();input?.select();}
    });
  });
  document.addEventListener('paste',event=>{
    const node=byId(event.target.closest('[data-nc-node]')?.dataset.ncNode);
    const file=[...(event.clipboardData?.files||[])].find(f=>f.type.startsWith('image/'));
    if(!node||!file||['style','shot'].includes(node.kind))return;
    event.preventDefault();
    const form=new FormData();form.append('file',file);
    fetch('/studio-api/accounts/upload',{method:'POST',body:form}).then(async response=>{
      const data=await response.json();
      if(!response.ok)throw Error(data.detail||'粘贴失败');
      state.assets.push({id:data.asset_id,name:data.name,url:data.url});node.image_id=data.asset_id;changed();rerender();
    }).catch(error=>toast(error.message,true));
  });
  const viewKey=()=> 'lichtv-node-view:'+state.graph?.id;
  function rememberView(){
    const board=viewport();if(board&&state.graph)localStorage.setItem(viewKey(),JSON.stringify([state.zoom,board.scrollLeft,board.scrollTop]));
  }
  function restoreView(){
    if(!state.graph)return;
    try{
      const [zoom,x,y]=JSON.parse(localStorage.getItem(viewKey()))||[1,0,0];
      if(state.zoom!==zoom){state.zoom=zoom;refresh();}
      if(viewport()){viewport().scrollLeft=x;viewport().scrollTop=y;}
    }catch{}
  }
  function toggleLibrary(){
    state.libraryHidden=!state.libraryHidden;localStorage.setItem('lichtv-node-library-hidden',state.libraryHidden?'1':'0');
    rerender();
  }
  const connections=new Set(['character:location','location:prop','character:image','image:location','image:prop',
    'location:style','location:shot','image:shot','prop:shot','shot:style']);
  function canConnect(a,b){return a&&b&&a.id!==b.id&&connections.has([a.kind,b.kind].sort().join(':'));}
  function neighbors(node){
    return [...new Map(state.graph.edges.filter(e=>e.target===node.id||e.source===node.id)
      .map(e=>byId(e.target===node.id?e.source:e.target)).filter(Boolean).map(item=>[item.id,item])).values()];
  }
  function materials(shot){
    if(!shot)return [];
    const direct=neighbors(shot);
    return [...new Map([...direct,...direct.filter(n=>n.kind==='location').flatMap(scene=>
      neighbors(scene).filter(n=>['character','prop','image','style'].includes(n.kind)))].map(n=>[n.id,n])).values()];
  }
  function addEdge(source,target) {
    if(!canConnect(byId(source),byId(target))){toast('素材与视频节点可双向连线，角色可先连接场景',true);return;}
    if(state.graph.edges.some(e=>e.source===source&&e.target===target||e.source===target&&e.target===source))return;
    if(state.graph.edges.length>=1800){toast('当前画布已达连线上限',true);return;}
    state.graph.edges.push({source,target});state.source=null;state.highlight=target;changed();rerender();
  }
  function assetEntries() {
    const mapped=state.projects.flatMap(p=>(p.production_assets||[]).flatMap(asset=>(asset.image_ids||[]).map((id,i)=>
      ({id,kind:asset.kind,name:asset.name,version:'v'+(i+1)}))));
    const seen=new Set();
    return [...mapped,...state.assets.map(a=>({id:a.id,kind:'image',name:a.name}))].filter(a=>{
      const key=a.kind==='image'?a.id:a.id+'|'+a.name;
      if(seen.has(key)||a.kind==='image'&&mapped.some(m=>m.id===a.id))return false;
      seen.add(key);
      return true;
    }).slice(0,100);
  }
  function chooseImage(node) {
    modal('选择素材图',`<div class="pd-picker">${state.assets.map(a=>`<button class="pd-reference" type="button" data-nc-image="${esc(a.id)}"><img src="${esc(a.url)}" alt="" loading="lazy"><small>${esc(a.name)}</small></button>`).join('')||'<p>素材库暂无图片</p>'}</div>`).addEventListener('click',event=>{
      const button=event.target.closest('[data-nc-image]');
      if(!button)return;
      node.image_id=button.dataset.ncImage;
      button.closest('dialog').close();changed();rerender();
    });
  }
  function edges() {
    return state.graph.edges.map(edge=>{
      const a=byId(edge.source),b=byId(edge.target);
      if(!a||!b)return '';
      const x=a.x+size(a).w,y=a.y+32,z=b.x,t=b.y+32;
      const bend=Math.max(60,Math.abs(z-x)/2);
      const kind=[a.kind,b.kind].includes('character')?'character':[a.kind,b.kind].includes('prop')?'prop':'shot';
      const active=[a.id,b.id].some(id=>id===state.highlight||state.selected.has(id));
      return `<path class="nc-edge-${kind} ${active?'is-highlighted':''}" d="M${x} ${y} C${x+bend} ${y} ${z-bend} ${t} ${z} ${t}"/>`;
    }).join('');
  }
  function resultVideo(value){
    if(!value||typeof value!=='object')return '';
    if(value.type==='video'&&typeof value.url==='string'&&value.url.startsWith('/studio-api/'))return value.url;
    return Object.values(value).map(resultVideo).find(Boolean)||'';
  }
  function jobMarkup(job,node){
    const video=resultVideo(job?.result)||resultVideo(state.jobs.find(item=>item.context?.node_shot_id===node?.id&&item.status==='done')?.result);
    return `<small>${job?statusNames[job.status]||'':''} ${job?.queue_position?'第 '+job.queue_position+' 位':''}</small>${video?`<a class="ws-button" href="${esc(video)}" target="_blank" rel="noopener">查看成片</a><button type="button" class="ws-button" data-nc-export="${esc(node.id)}">回填批量生成板</button><video class="nc-preview" src="${esc(video)}" controls preload="metadata"></video>`:''}`;
  }
  function paintJobs(){
    for(const target of workspace()?.querySelectorAll('[data-nc-job]')||[]){
      const job=jobFor(target.dataset.ncJob);
      const key=[job?.id,job?.status,job?.queue_position,resultVideo(job?.result)].join('|');
      if(target.dataset.rendered!==key){target.innerHTML=jobMarkup(job,byId(target.dataset.ncJob));target.dataset.rendered=key;}
    }
  }
  function effectiveSettings(node){
    return node.independent?node:state.graph.video_defaults||defaults;
  }
  function materialImage(item){
    return item.image_id||neighbors(item).find(other=>other.kind==='image'&&other.image_id)?.image_id;
  }
  function references(node){
    const slots=Array.from({length:9},(_,index)=>(node.locked_refs||node.references)?.[index]||null);
    if(node.locked_refs)return slots;
    if(node.continuity!=='off'&&node.frame_id)slots[8]={id:node.frame_id,continuity:true};
    for(const item of materials(node)){
      const image=materialImage(item);
      if(!image||node.excluded_refs?.includes(item.id))continue;
      const existing=slots.findIndex(ref=>ref?.id===image);
      const target=existing<0?slots.findIndex((ref,index)=>!ref&&(index!==8||node.continuity==='off')):existing;
      if(target>=0)slots[target]=slots[target]?{...slots[target],source:slots[target].source||item.id}:{id:image,subject:item.name.slice(0,40),source:item.id,linked:true};
    }
    return slots;
  }
  function videoSettings(settings,disabled=false,hasRefs=null){
    const marker=disabled?'disabled':'';
    const available=state.workflows.filter(w=>hasRefs===null||w.id===settings.workflow||!(w.reference_required&&!hasRefs)&&(!hasRefs||w.reference_slots>0));
    const chosen=available.find(w=>w.id===settings.workflow);
    const qualities=chosen?chosen.video_qualities||[]:[.4,.9,2];
    return `<div class="nc-video-options">
      <label>工作流<select data-nc-setting="workflow" aria-label="工作流" ${marker}><option value="">自动选择</option>${available.map(w=>`<option value="${esc(w.id)}" ${w.id===settings.workflow?'selected':''}>${esc(w.title||w.id)}</option>`).join('')}</select></label>
      <label>画幅<select data-nc-setting="ratio" aria-label="画幅" ${marker}><option value="">工作流默认</option>${window.__LICHTV_RATIOS__.map(({key,label})=>`<option value="${esc(key)}" ${key===settings.ratio?'selected':''}>${esc(label)}</option>`).join('')}</select></label>
      <label>时长<select data-nc-setting="seconds" aria-label="时长" ${marker}>${Array.from({length:15},(_,i)=>i+1).map(n=>`<option value="${n}" ${n===settings.seconds?'selected':''}>${n} 秒</option>`).join('')}</select></label>
      <label>基础分辨率<select data-nc-setting="quality" aria-label="基础分辨率" ${marker}><option value="">工作流默认</option>${qualities.map(q=>`<option value="${q}" ${q===settings.quality?'selected':''}>${({.4:'480p',.9:'720p',2:'1080p'})[q]||q+' MP'}</option>`).join('')}</select></label>
    </div>`;
  }
  function videoPanel(node,status){
    const refs=references(node);
    const locked=!!node.locked_refs;
    const control=locked?'disabled':'';
    const settings=effectiveSettings(node);
    const panelOpen=state.expanded.has(node.id);
    const id=esc(node.id);
    const options=[['off','关闭接续'],['last','上一镜头尾帧'],['random','上一镜头随机帧'],['selected','自选视频帧／图片']];
    const video=resultVideo(status?.result)||resultVideo(state.jobs.find(item=>item.context?.node_shot_id===node.id&&item.status==='done')?.result);
    return `<div class="nc-video-panel">
      ${video&&!panelOpen?`<a class="nc-folded-preview" href="${esc(video)}" target="_blank" rel="noopener"><video src="${esc(video)}#t=0.1" muted playsinline preload="metadata"></video><span>查看成片</span></a>`:''}
      <details class="nc-video-details" ${panelOpen?'open':''}>
        <summary>接续参考、参考图与独立配置</summary>
        <div class="nc-continuity"><label>镜头接续参考<select data-nc-continuity aria-label="镜头接续参考" ${control}>${options.map(([key,label])=>`<option value="${key}" ${node.continuity===key?'selected':''}>${label}</option>`).join('')}</select></label>
          <button type="button" class="ws-button" data-nc-frame="prepare" ${locked||!['last','random'].includes(node.continuity)?'disabled':''}>预提参考帧</button>
          <button type="button" class="ws-button" data-nc-frame="choose" ${control}>自由选帧 / 上传图片</button>
          <small>${node.continuity!=='off'?(refs[8]?'已接续 · 图9':'待提帧 · 提交时自动带入上一镜头尾帧'):'未接续 · 可选上一镜头尾帧或自选图片'}</small></div>
        <div class="nc-reference-slots">${refs.map((ref,index)=>{
          const asset=state.assets.find(a=>a.id===ref?.id);
          const src=asset?.url||(ref?'/studio-api/canvas/assets/'+encodeURIComponent(ref.id)+'/content':'');
          const reserved=index===8&&node.continuity!=='off';
          return `<div class="nc-reference-slot">
            <button type="button" data-nc-ref="${index}" aria-label="选择图 ${index+1}" title="${esc(asset?.name||'选择参考图')}" ${locked||reserved?'disabled':''}>${ref?`<img src="${esc(src)}" alt="">`:'＋'}<small>图 ${index+1}</small></button>
            ${ref?.job_id?`<button type="button" class="ws-style-tag" data-nc-record="${esc(ref.job_id)}">生图</button>`:''}
            ${ref?.source?`<button type="button" class="nc-ref-source" data-nc-locate="${esc(ref.source)}" title="定位来源节点">${esc(byId(ref.source)?.name)}</button>`:''}
            ${ref&&!locked&&!reserved?`<input data-nc-subject="${index}" aria-label="图 ${index+1} 主体名称" placeholder="主体名" maxlength="40" value="${esc(ref.subject||'')}"><button type="button" data-nc-unref="${index}" aria-label="解除图 ${index+1} 引用">解除</button>`:''}
          </div>`;
        }).join('')}</div>
        <label class="nc-independent"><input type="checkbox" data-nc-independent ${node.independent?'checked':''}> 独立配置 <small>${node.independent?'仅作用于本视频节点':'跟随项目全局参数'}</small></label>
        ${videoSettings(settings,!node.independent,refs.some(Boolean))}
      </details>
      <div class="nc-prompt-tools"><strong>提示词</strong><small data-nc-count>${node.prompt.length} 字</small>
        <select data-nc-skill-version aria-label="Skill 版本">${[['server','线上'],['1023','V1'],['1102','V2']].map(([key,label])=>`<option value="${key}" ${node.prompt_skill_version===key?'selected':''}>${label}</option>`).join('')}</select>
        <button type="button" class="ws-button" data-nc-prompt="optimize">Skill 优化</button>
        <button type="button" class="ws-button" data-nc-prompt="custom">自定义 Skill</button>
        <button type="button" class="ws-button" data-nc-prompt="configure">配置 Skill</button>
        <button type="button" class="ws-button" data-nc-prompt="lock" aria-pressed="${locked}">${locked?'解锁参考图':'参考图锁定 · 文案驱动'}</button>
        <button type="button" class="ws-button" data-nc-prompt="skeleton">插入骨架</button>
      </div>
      <textarea rows="3" data-nc-field="prompt" maxlength="18000" aria-label="视频提示词" placeholder="输入镜头说明，可用 @素材名 或 &lt;Picture 1&gt;">${esc(node.prompt)}</textarea>
      <footer><label><input type="checkbox" data-nc-select ${state.selected.has(node.id)?'checked':''}> 批量</label><button type="button" class="ws-button ws-primary" data-nc-generate="${id}" ${state.busy?'disabled':''}>${status?.status==='done'?'重新生成':'生成视频'}</button></footer>
      <div data-nc-job="${id}">${jobMarkup(status,node)}</div>
    </div>`;
  }
  function renderNode(node,index) {
    const id=esc(node.id), generates=node.kind==='shot';
    const asset=node.image_id?state.assets.find(a=>a.id===node.image_id):null;
    const status=jobFor(node.id);
    const linked=state.graph.edges.filter(e=>e.target===node.id||e.source===node.id).map(edge=>{
      const out=edge.source===node.id, other=byId(out?edge.target:edge.source);
      return other?`<button type="button" class="nc-chip" data-nc-unlink="${esc(other.id)}" data-direction="${out?'out':'in'}" title="断开这条连线">${out?'→':'←'} ${esc(other.name)} ×</button>`:'';
    }).join('');
    const ports=`<button class="nc-port in" type="button" data-nc-in="${id}" aria-label="连接到${esc(node.name)}"></button><button class="nc-port out ${state.source===node.id?'active':''}" type="button" data-nc-out="${id}" aria-label="从${esc(node.name)}连线"></button>`;
    const configured=generates?videoPanel(node,status):
       `<div class="nc-thumb">${asset?`<img src="${esc(asset.url)}" alt="">`:node.kind==='style'?'<span>风格提示词</span>':'<span>缺参考图</span>'}</div><footer><input data-nc-field="version" maxlength="40" aria-label="素材版本" placeholder="版本" value="${esc(node.version)}">${node.kind!=='style'?'<button type="button" data-nc-choose>选图</button><label class="nc-upload">上传<input type="file" data-nc-upload accept="image/png,image/jpeg,image/webp" hidden></label>':''}</footer>`;
    return `<article class="nc-node ${generates?'nc-shot':''} ${state.selected.has(node.id)||state.highlight===node.id?'is-selected':''}" data-nc-node="${id}" style="left:${node.x}px;top:${node.y}px;width:${size(node).w}px">
      <header data-nc-move><small>${generates?`视频 ${index+1} · ${statusNames[status?.status]||'待生成'}`:types[node.kind]}</small><input data-nc-field="name" maxlength="120" aria-label="节点名称" value="${esc(node.name)}"><button type="button" data-nc-remove aria-label="移除节点">×</button></header>
      ${ports}<div class="nc-links">${linked}</div>${configured}
    </article>`;
  }
  function exportVideo(node){
    if(!state.projects.length){toast('请先创建一个批量生成板项目',true);return;}
    modal('回填成片',`<label class="ws-label">目标批量生成板项目<select name="project">${state.projects.map(p=>`<option value="${esc(p.id)}">${esc(p.title)}</option>`).join('')}</select></label><footer><button type="submit" class="ws-button ws-primary">回填成片</button></footer>`,async form=>{
      await request(route(state.graph.id)+'/video/'+node.id+'/export',{source_project_id:form.elements.project.value});
      toast('成片已回填到批量生成板项目');
    });
  }
  function render() {
    const graph=state.graph;
    const nodes=graphNodes();
    const videos=nodes.filter(node=>node.kind==='shot');
    const done=new Set(state.jobs.filter(job=>job.status==='done'&&resultVideo(job.result)).map(job=>job.context?.node_shot_id));
    const width=Math.max(1200,...nodes.map(n=>n.x+size(n).w+200));
    const height=Math.max(600,...nodes.map(n=>n.y+size(n).h+180));
    return `<section class="nc-workspace"><header class="ws-heading"><div><h1>节点画布</h1><p>每个视频节点可编辑提示词、引用素材、生成并查看成片。</p></div></header>
      <div class="nc-toolbar"><button class="ws-button" data-nc-action="fullscreen">${document.body.classList.contains('nc-is-fullscreen')?'退出全屏':'画布全屏'}</button><select data-nc-open aria-label="打开节点画布"><option value="">选择画布</option>${state.items.map(p=>`<option value="${esc(p.id)}" ${p.id===graph?.id?'selected':''}>${esc(p.title)}</option>`).join('')}</select><button class="ws-button ws-primary" data-nc-action="new">新建画布</button><button class="ws-button" data-nc-action="import">导入批量生成板</button>${graph?`<input data-nc-title maxlength="120" aria-label="画布名称" value="${esc(graph.title)}"><button class="ws-button" data-nc-action="save">保存</button><span class="nc-status" role="status">${esc(state.status)}</span>`:''}</div>
      ${graph?`<div class="nc-toolbar"><button class="ws-button" data-nc-action="shot">＋ 视频节点</button><button class="ws-button" data-nc-action="defaults">视频全局配置</button>${['character','location','prop','image'].map(k=>`<button class="ws-button" data-nc-action="${k}">＋ ${types[k]}</button>`).join('')}<button class="ws-button" data-nc-action="zoom-out" aria-label="缩小">−</button><output>${Math.round(state.zoom*100)}%</output><button class="ws-button" data-nc-action="zoom-in" aria-label="放大">＋</button><button class="ws-button" data-nc-action="pan" aria-pressed="${state.panning}">${state.panning?'切到框选':'切到平移'}</button><button class="ws-button ws-primary" data-nc-action="batch" ${state.selected.size&&!state.busy?'':'disabled'}>生成选中镜头</button></div>
      <div class="nc-layout ${state.libraryHidden?'nc-library-hidden':''}"><aside class="nc-library"><button class="ws-button nc-library-toggle" data-nc-action="library" aria-expanded="${!state.libraryHidden}" title="${state.libraryHidden?'展开素材库':'收起素材库'}（Alt+M）">${state.libraryHidden?'素材库':'收起素材库'}</button><div class="nc-library-content" ${state.libraryHidden?'hidden':''}><input type="search" data-nc-search value="${esc(state.search)}" placeholder="查找人物、场景、道具"><div class="nc-palette">${assetEntries().map(a=>`<button type="button" draggable="true" ${a.name.toLowerCase().includes(state.search)?'':'hidden'} data-nc-palette="${esc(JSON.stringify(a))}"><small>${types[a.kind]}</small> ${esc(a.name)} ${esc(a.version)}</button>`).join('')}</div><h2>风格</h2><div class="nc-palette">${state.styles.map(s=>`<button type="button" draggable="true" data-nc-palette="${esc(JSON.stringify({id:s.id,kind:'style',name:s.name}))}">${esc(s.name)}</button>`).join('')}</div></div></aside>
      <div class="nc-viewport ${state.panning?'is-panning':''}" tabindex="0" aria-label="可缩放节点画布"><div class="nc-scaler" style="width:${width*state.zoom}px;height:${height*state.zoom}px"><div class="nc-world" style="width:${width}px;height:${height}px;transform:scale(${state.zoom})"><svg class="nc-edges" width="${width}" height="${height}" aria-hidden="true">${edges()}</svg>${nodes.map(n=>renderNode(n,videos.indexOf(n))).join('')}</div></div></div></div>
      <footer class="nc-stats">素材 ${nodes.length-videos.length} · 视频 ${videos.length}（已出片 ${videos.filter(node=>done.has(node.id)).length}） · 连线 ${graph.edges.length} · 缺图 ${nodes.filter(n=>!['shot','style'].includes(n.kind)&&!n.image_id&&graph.edges.some(e=>e.source===n.id||e.target===n.id)).length} · 未使用 ${nodes.filter(n=>n.kind!=='shot'&&!graph.edges.some(e=>e.source===n.id)).length} · 选中 ${state.selected.size} <small>· 素材↔视频节点 / 角色↔场景</small><button class="ws-button" data-nc-action="restore-view">恢复上一次视图</button></footer>`:'<p class="ws-helper">先新建画布，或导入批量生成板的镜头和素材。</p>'}</section>`;
  }
  function point(event) {
    const r=viewport().querySelector('.nc-world').getBoundingClientRect();
    return {x:Math.max(0,Math.round((event.clientX-r.left)/state.zoom)),y:Math.max(0,Math.round((event.clientY-r.top)/state.zoom))};
  }
  function addPalette(item,where) {
    add(item.kind,{name:item.name,version:item.version||'',...(item.kind==='style'?{style_id:item.id}:{image_id:item.id})},where);
  }
  function generate(ids) {
    if(!ids.length||state.busy)return;
    const cost=ids.reduce((n,id)=>n+effectiveSettings(byId(id)).seconds*2,0);
    modal('确认生成',`<p>${ids.length} 个镜头，预计 ${cost} 积分。每次最多提交 20 个。</p><footer><button class="ws-button ws-primary" type="submit">提交生成</button></footer>`,async ()=>{
      if(ids.length>20)throw Error('请按最多 20 个镜头分批提交');
      state.busy=true;
      try {
        await save();
        const graph=state.graph;
        const data=await request(route(graph.id)+'/generate',{shots:ids,request_id:newId(),revision:graph.revision});
        state.jobs=[...data.jobs.reverse(),...state.jobs];
        rerender();
        toast(`已提交 ${data.jobs.length} 条${data.errors.length?'。'+data.errors.map(e=>e.name+'：'+e.detail).join('；'):''}`,!data.jobs.length);
      } finally {state.busy=false;rerender();}
    });
  }
  function updateNode(node, values){
    if(byId(node.id)!==node)throw Error('当前画布已切换，请重新选择视频节点');
    Object.assign(node,values);changed();rerender();
  }
  function selectVideoReferences(node,index){
    if(node.locked_refs)return;
    const graph=state.graph;
    const apply=(target,refs,slot)=>{
      if(target.locked_refs)return false;
      const available=references(target);
      const placement=window.lichtvPlaceVideoReferences(available,refs,slot,target.continuity==='off'?[]:[8]);
      if(!placement)return false;
      const direct=Array.from({length:9},(_,i)=>target.references?.[i]||null);
      for(const [position,ref] of placement){
        if(available[position]?.source)excludeMaterialReference(target,available[position].id);
        direct[position]={id:ref.id,job_id:ref.job_id,subject:''};
        if(!state.assets.some(asset=>asset.id===ref.id))state.assets.unshift(ref);
      }
      target.references=direct;
      return true;
    };
    const check=()=>{if(state.graph!==graph||byId(node.id)!==node)throw Error('画布已切换，请重新选图');};
    window.lichtvVideoReferences.open({apply:refs=>{
      check();if(!apply(node,refs,index))throw Error('当前视频节点的可用槽位不足');
      changed();rerender();
    },applyAll:refs=>{
      check();const count=graphNodes().filter(n=>n.kind==='shot'&&apply(n,refs,-1)).length;
      if(!count)throw Error('没有可接收的槽位，请解锁或清理部分参考图');
      changed();rerender();toast('已发送到 '+count+' 个可接收的视频节点');
    }});
  }
  function excludeMaterialReference(node,imageId){
    const linked=materials(node).filter(item=>item.kind!=='style'&&materialImage(item)===imageId).map(item=>item.id);
    node.excluded_refs=[...new Set([...(node.excluded_refs||[]),...linked])];
  }
  function openVideoDefaults(){
    const graph=state.graph;
    modal('视频全局配置',`<p class="ws-helper">应用于跟随全局配置的视频节点。</p>${videoSettings(graph.video_defaults||defaults)}
      <footer><button type="submit" class="ws-button ws-primary">保存全局配置</button></footer>`,async form=>{
      if(state.graph!==graph)throw Error('当前画布已切换');
      const fields=Object.fromEntries([...form.querySelectorAll('[data-nc-setting]')].map(el=>[el.dataset.ncSetting,settingValue(el)]));
      graph.video_defaults=fields;changed();rerender();await save();
    });
  }
  function settingValue(el){
    return el.value?(['seconds','quality'].includes(el.dataset.ncSetting)?Number(el.value):el.value):null;
  }
  async function videoFrame(node,action){
    if(node.locked_refs)return;
    if(node.references?.[8])throw Error('图9已占用，请解除后再设置接续');
    const videos=graphNodes().filter(n=>n.kind==='shot');
    const earlier=videos.slice(0,videos.indexOf(node));
    const sources=earlier.map(n=>({node:n,job:state.jobs.find(j=>j.context?.node_shot_id===n.id&&j.status==='done'&&resultVideo(j.result))})).filter(s=>s.job);
    async function extract(source,frame,timestamp=0){
      const data=await request('/studio-api/production/jobs/'+source.job.id+'/frame',{frame,timestamp,seed:crypto.getRandomValues(new Uint32Array(1))[0]>>>1});
      return data.asset.id;
    }
    if(action==='prepare'){
      const source=sources.find(s=>s.node===earlier.at(-1));
      if(!source)throw Error('请先生成上一视频节点，再预提参考帧');
      const frame=node.continuity;
      const id=await extract(source,frame);
      if(node.continuity===frame&&!node.locked_refs)updateNode(node,{frame_id:id});
      return;
    }
    const dialog=modal('选择接续参考帧',`<p class="ws-helper">选取本画布前序视频的任意帧，或上传图片。图9将用于接续。</p>
      <label class="ws-label">来源视频<select name="source" ${sources.length?'':'disabled'}>${sources.map((s,i)=>`<option value="${i}" ${i===sources.length-1?'selected':''}>${esc(s.node.name)}</option>`).join('')}</select></label>
      <video controls playsinline preload="metadata" ${sources.length?'':'hidden'}></video>
      <label class="ws-label">上传接续图片<input type="file" name="frameFile" accept="image/png,image/jpeg,image/webp"></label>
      <footer><button type="submit" class="ws-button ws-primary">保存接续图</button></footer>`,async form=>{
      if(node.locked_refs)throw Error('请先解锁参考图');
      const file=form.elements.frameFile.files[0];
      let frame_id;
      if(file){
        const body=new FormData();body.append('file',file);
        const response=await fetch('/studio-api/accounts/upload',{method:'POST',body});const asset=await response.json();
        if(!response.ok)throw Error(asset.detail||'上传失败');
        frame_id=asset.asset_id;
      }else{
        const source=sources[Number(form.elements.source.value)];
        const video=dialog.querySelector('video');
        if(!source||!Number.isFinite(video.duration))throw Error('请选择已完成的视频等候预览加载，或上传图片');
        frame_id=await extract(source,'at',Math.max(0,Math.min(video.currentTime,video.duration-.01)));
      }
      updateNode(node,{continuity:'selected',frame_id});
    });
    const select=dialog.querySelector('select');
    const seek=()=>{const source=sources[Number(select.value)];if(source)dialog.querySelector('video').src=resultVideo(source.job.result);};
    select.addEventListener('change',seek);seek();
  }
  async function promptTool(node,button){
    const action=button.dataset.ncPrompt;
    if(action==='configure'){await window.lichtvOpenPromptSkill('video');return;}
    if(action==='lock'){
      const refs=references(node).map(ref=>ref?{id:ref.id,subject:ref.subject||'',job_id:ref.job_id}:null);
      if(!node.locked_refs&&!refs.some(Boolean))throw Error('请先放入一张参考图');
      if(!node.locked_refs&&node.continuity!=='off'&&!refs[8])throw Error('请先准备图9的接续参考帧');
      updateNode(node,{locked_refs:node.locked_refs?null:refs});return;
    }
    const original=node.prompt;
    const version=button.closest('.nc-video-panel').querySelector('[data-nc-skill-version]').value;
    if(action!=='skeleton'&&!original.trim())throw Error('请先填写提示词');
    if(action==='skeleton'&&original.trim()&&!confirm('插入骨架将替换当前提示词，继续吗？'))return;
    const label=button.textContent;button.disabled=true;
    try{
      const progress=message=>{button.textContent=message;};
      const tools=action==='custom'?null:await window.lichtvLoadCanvasTools();
      const seconds=effectiveSettings(node).seconds;
      const images=references(node).map(ref=>ref?{...ref,name:ref.subject||state.assets.find(a=>a.id===ref.id)?.name||'参考图',url:'/studio-api/canvas/assets/'+ref.id+'/content'}:null);
      const prompt=action==='skeleton'?tools.skeleton(seconds):action==='custom'?
        (await window.lichtvRunPromptSkill('video',{prompt:original,custom:true},progress)).content:
        (await tools.optimize({prompt:original,seconds,images,version},progress)).prompt;
      if(node.prompt!==original)throw Error('提示词已编辑，已保留当前内容');
      if(!prompt?.trim()||prompt.length>18000)throw Error('返回的提示词为空或超过长度限制');
      updateNode(node,{prompt});
    }finally{button.disabled=false;button.textContent=label;}
  }
  document.addEventListener('click',event=>{
    const part=event.target.closest('.nc-workspace button');
    if(!part)return;
    const node=byId(part.closest('[data-nc-node]')?.dataset.ncNode);
    const action=part.dataset.ncAction;
    if(part.dataset.ncPalette)addPalette(JSON.parse(part.dataset.ncPalette));
    else if(part.dataset.ncOut){state.source=part.dataset.ncOut;rerender();}
    else if(part.dataset.ncIn&&state.source)addEdge(state.source,part.dataset.ncIn);
    else if(part.dataset.ncGenerate)generate([part.dataset.ncGenerate]);
    else if(node&&part.dataset.ncRecord)window.lichtvOpenImageRecord?.(part.dataset.ncRecord);
    else if(node&&part.dataset.ncLocate){
      [...workspace().querySelectorAll('[data-nc-node]')].find(el=>el.dataset.ncNode===part.dataset.ncLocate)?.scrollIntoView({block:'nearest',inline:'nearest'});
    }
    else if(node&&part.dataset.ncRef!==undefined)selectVideoReferences(node,Number(part.dataset.ncRef));
    else if(node&&part.dataset.ncUnref!==undefined&&!node.locked_refs){
      const index=Number(part.dataset.ncUnref),reference=references(node)[index];
      if(reference?.source)excludeMaterialReference(node,reference.id);
      if(node.references)node.references[index]=null;
      changed();rerender();
    }
    else if(node&&part.dataset.ncFrame)videoFrame(node,part.dataset.ncFrame).catch(error=>toast(error.message,true));
    else if(node&&part.dataset.ncPrompt)promptTool(node,part).catch(error=>toast(error.message,true));
    else if(node&&part.dataset.ncExport)exportVideo(node);
    else if(node&&part.hasAttribute('data-nc-choose'))chooseImage(node);
    else if(node&&part.dataset.ncUnlink){const pair=part.dataset.direction==='out'?[node.id,part.dataset.ncUnlink]:[part.dataset.ncUnlink,node.id];
      state.graph.edges=state.graph.edges.filter(e=>e.source!==pair[0]||e.target!==pair[1]);changed();rerender();}
    else if(node&&part.hasAttribute('data-nc-remove')&&confirm('移除此节点及其连线？')){
      state.graph.edges=state.graph.edges.filter(e=>e.source!==node.id&&e.target!==node.id);
      state.graph.nodes=graphNodes().filter(n=>n.id!==node.id);state.selected.delete(node.id);changed();rerender();
    } else if(action==='new'||action==='import')newGraph(action==='import');
    else if(action==='defaults')openVideoDefaults();
    else if(action==='save')save().catch(e=>toast(e.message,true));
    else if(action==='batch')generate([...state.selected]);
    else if(action==='fullscreen')focusMode();
    else if(action==='library')toggleLibrary();
    else if(action==='restore-view')restoreView();
    else if(action==='pan'){state.panning=!state.panning;rerender();}
    else if(action?.startsWith('zoom-')){state.zoom=Math.min(2,Math.max(.35,state.zoom+(action==='zoom-in'?.15:-.15)));rerender();rememberView();}
    else if(types[action])add(action);
  });
  document.addEventListener('input',event=>{
    const el=event.target;
    if(!el.closest('.nc-workspace'))return;
    if(el.hasAttribute('data-nc-title')){state.graph.title=el.value;changed();}
    if(el.hasAttribute('data-nc-search')){
      state.search=el.value.trim().toLowerCase();
      const panel=workspace().querySelector('.nc-palette');
      for(const button of panel.children)button.hidden=!JSON.parse(button.dataset.ncPalette).name.toLowerCase().includes(state.search);
    }
    if(el.dataset.ncField){
      const node=byId(el.closest('[data-nc-node]')?.dataset.ncNode);
      const key=el.dataset.ncField;
      if(node){node[key]=el.value;changed();if(key==='prompt')el.closest('.nc-video-panel').querySelector('[data-nc-count]').textContent=el.value.length+' 字';}
    }
  });
  document.addEventListener('change',async event=>{
    const el=event.target;
    if(!el.closest('.nc-workspace'))return;
    const node=byId(el.closest('[data-nc-node]')?.dataset.ncNode);
    try {
      if(el.hasAttribute('data-nc-open')&&el.value)await load(el.value);
      if(node&&el.hasAttribute('data-nc-select')){el.checked?state.selected.add(node.id):state.selected.delete(node.id);rerender();}
      if(node&&el.hasAttribute('data-nc-independent'))updateNode(node,{independent:el.checked});
      if(node&&el.hasAttribute('data-nc-skill-version')){node.prompt_skill_version=el.value;changed();}
      if(node&&el.dataset.ncSetting){
        const values={[el.dataset.ncSetting]:settingValue(el)};
        if(el.dataset.ncSetting==='workflow')values.quality=null;
        updateNode(node,values);
      }
      if(node&&el.hasAttribute('data-nc-continuity')){
        if(el.value!=='off'&&node.references?.[8]){el.value=node.continuity;throw Error('图9已占用，请解除后再设置接续');}
        if(el.value==='selected')await videoFrame(node,'choose');else updateNode(node,{continuity:el.value,frame_id:null});
        if(el.isConnected)el.value=node.continuity;
      }
      if(node&&el.dataset.ncSubject!==undefined&&!node.locked_refs){
        const index=Number(el.dataset.ncSubject),source=references(node)[index];
        if(source){
          node.references=Array.from({length:9},(_,i)=>node.references?.[i]||null);
          node.references[index]={id:source.id,job_id:source.job_id,subject:el.value.trim()};
          changed();
        }
      }
      if(node&&el.hasAttribute('data-nc-upload')&&el.files.length){
        const form=new FormData();form.append('file',el.files[0]);
        const res=await fetch('/studio-api/accounts/upload',{method:'POST',body:form});
        const data=await res.json();
        if(!res.ok)throw Error(data.detail||'上传失败');
        state.assets.unshift({id:data.asset_id,url:data.url,name:data.name||el.files[0].name});
        node.image_id=data.asset_id;changed();rerender();
      }
    } catch(e){toast(e.message,true);}
  });
  document.addEventListener('toggle',event=>{
    if(!event.target.matches?.('.nc-video-details')||!event.target.isConnected)return;
    const id=event.target.closest('[data-nc-node]').dataset.ncNode;
    if(event.target.open)state.expanded.add(id);else state.expanded.delete(id);
  },true);
  document.addEventListener('dragstart',e=>{const p=e.target.closest('[data-nc-palette]');if(p)e.dataTransfer.setData('application/x-lichtv-node',p.dataset.ncPalette);});
  document.addEventListener('dragover',e=>{if(e.target.closest('.nc-viewport')&&e.dataTransfer.types.includes('application/x-lichtv-node'))e.preventDefault();});
  document.addEventListener('drop',e=>{
    if(!e.target.closest('.nc-viewport'))return;
    const value=e.dataTransfer.getData('application/x-lichtv-node');
    if(value){e.preventDefault();addPalette(JSON.parse(value),point(e));}
  });
  document.addEventListener('pointerdown',event=>{
    const board=event.target.closest('.nc-viewport');
    if(!board||event.button!==0)return;
    const port=event.target.closest('[data-nc-out],[data-nc-in]');
    const card=event.target.closest('[data-nc-node]');
    if(!port&&(event.target.closest('input,button,textarea,select,label,details')||card&&!event.target.closest('[data-nc-move]')))return;
    const start=point(event), originX=board.scrollLeft,originY=board.scrollTop;
    const node=card?byId(card.dataset.ncNode):null;
    const home=node?{x:node.x,y:node.y}:null;
    const pan=!port&&!node&&state.panning;
    const world=board.querySelector('.nc-world');
    const box=document.createElement('div');
    box.className='nc-selection-box';
    let moved=false;dragging=true;
    function move(e){
      const now=point(e), dx=now.x-start.x, dy=now.y-start.y;
      if(!moved&&Math.abs(e.clientX-event.clientX)+Math.abs(e.clientY-event.clientY)<5)return;
      moved=true;
      if(port){
        const x=node.x+(port.dataset.ncOut?size(node).w:0),y=node.y+32;
        const linkDrag=`<path class="nc-ghost" d="M${x} ${y} L${now.x} ${now.y}"/>`;
        world.querySelector('svg').innerHTML=edges()+linkDrag;
      } else if(node){
        node.x=Math.max(0,Math.min(100000,home.x+dx));node.y=Math.max(0,Math.min(100000,home.y+dy));
        card.style.left=node.x+'px';card.style.top=node.y+'px';world.querySelector('svg').innerHTML=edges();
      } else if(pan){
        board.scrollLeft=originX+event.clientX-e.clientX;board.scrollTop=originY+event.clientY-e.clientY;
      } else {
        if(!box.parentNode)world.append(box);
        Object.assign(box.style,{left:Math.min(start.x,now.x)+'px',top:Math.min(start.y,now.y)+'px',width:Math.abs(dx)+'px',height:Math.abs(dy)+'px'});
      }
    }
    function end(e){
      document.removeEventListener('pointermove',move);
      document.removeEventListener('pointerup',end);
      document.removeEventListener('pointercancel',end);
      box.remove();dragging=false;
      if(!moved){
        if(card&&!port){state.highlight=node.id;world.querySelector('svg').innerHTML=edges();}
        return;
      }
      if(port){
        const target=document.elementFromPoint(e.clientX,e.clientY)?.closest('[data-nc-node]');
        if(target&&e.type==='pointerup'){
          const other=target.dataset.ncNode;
          if(port.dataset.ncOut)addEdge(node.id,other);else addEdge(other,node.id);
        }
        world.querySelector('svg').innerHTML=edges();
        return;
      }
      if(node){changed();rerender();return;}
      if(pan){rememberView();return;}
      const now=point(e), left=Math.min(start.x,now.x),top=Math.min(start.y,now.y),right=Math.max(start.x,now.x),bottom=Math.max(start.y,now.y);
      if(!e.shiftKey)state.selected.clear();
      for(const shot of graphNodes())if(shot.kind==='shot'&&shot.x<=right&&shot.x+size(shot).w>=left&&shot.y<=bottom&&shot.y+size(shot).h>=top)state.selected.add(shot.id);
      rerender();
    }
    document.addEventListener('pointermove',move);document.addEventListener('pointerup',end);document.addEventListener('pointercancel',end);
  });
  setInterval(async ()=>{
    if(!state.active||!state.graph||state.dirty||writing||dragging||document.activeElement?.closest('.nc-workspace input,.nc-workspace textarea,.nc-workspace select'))return;
    const id=state.graph.id;
    try {
      const graph=await request(route(id));
      if(state.active&&state.graph.id===id&&!state.dirty&&!writing&&!dragging&&!document.activeElement?.closest('.nc-workspace video')&&!document.querySelector('dialog[open]')&&JSON.stringify(graph.jobs.map(j=>[j.id,j.status,j.result,j.error,j.queue_position]))!==JSON.stringify(state.jobs.map(j=>[j.id,j.status,j.result,j.error,j.queue_position]))){
        state.jobs=graph.jobs;paintJobs();
      }
    } catch {}
  },6000);
  document.addEventListener('scroll',event=>{if(event.target===viewport())rememberView();},true);
  window.addEventListener('beforeunload',event=>{if(state.dirty||writing){event.preventDefault();event.returnValue='';}});
  return {state,enter,render};
}
