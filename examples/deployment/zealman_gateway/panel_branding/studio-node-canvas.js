const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const types = {character:'角色',location:'场景',prop:'道具',image:'图片',style:'风格',shot:'镜头',video:'视频'};
const statusNames = {queued:'排队中',preparing:'准备中',submitting:'提交中',running:'生成中',review:'待核对',done:'已完成',failed:'失败',cancelled:'已取消'};
const newId = () => [...crypto.getRandomValues(new Uint8Array(16))].map(byte=>byte.toString(16).padStart(2,'0')).join('');
const size = node => ['shot','video'].includes(node.kind)?{w:320,h:node.kind==='video'?355:258}:{w:195,h:159};

export function createNodeCanvas({toast,modal,refresh}) {
  const state={active:false,items:[],assets:[],styles:[],projects:[],workflows:[],graph:null,selected:new Set(),
    jobs:[],zoom:1,panning:false,source:null,dirty:false,status:'',busy:false,search:'',libraryHidden:localStorage.getItem('lichtv-node-library-hidden')==='1',highlight:null};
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
    state.selected.clear();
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
    const payload={title:graph.title,nodes:graph.nodes,edges:graph.edges,revision:graph.revision};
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
    const shot=['shot','video'].includes(kind);
    const count=graphNodes().filter(node=>['shot','video'].includes(node.kind)===shot).length;
    const x=Math.min(19500,Math.round((area?.scrollLeft||0)/state.zoom)+(shot?275+(count%3)*320:40));
    const y=Math.min(19500,Math.round((area?.scrollTop||0)/state.zoom)+40+(shot?Math.floor(count/3)*275:count*179));
    const node={id:newId(),kind,name:types[kind],seconds:5,prompt:'',x,y,...details,...point};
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
    if(!node||!file||['style','shot','video'].includes(node.kind))return;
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
    'location:style','location:shot','image:shot','prop:shot','shot:style','shot:video']);
  function canConnect(a,b){return a&&b&&a.id!==b.id&&connections.has([a.kind,b.kind].sort().join(':'));}
  function neighbors(node){
    return [...new Map(state.graph.edges.filter(e=>e.target===node.id||e.source===node.id)
      .map(e=>byId(e.target===node.id?e.source:e.target)).filter(Boolean).map(item=>[item.id,item])).values()];
  }
  function materials(shot){
    if(!shot)return [];
    const direct=neighbors(shot).filter(n=>n.kind!=='video');
    return [...direct,...direct.filter(n=>n.kind==='location').flatMap(scene=>
      neighbors(scene).filter(n=>['character','prop','image','style'].includes(n.kind)))];
  }
  function addEdge(source,target) {
    if(!canConnect(byId(source),byId(target))){toast('角色请先连场景。视频需连镜头。素材关系支持双向',true);return;}
    if(state.graph.edges.some(e=>e.source===source&&e.target===target))return;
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
      const kind=a.kind==='video'||b.kind==='video'?'video':
        [a.kind,b.kind].includes('character')?'character':[a.kind,b.kind].includes('prop')?'prop':'shot';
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
    return `<small>${job?statusNames[job.status]||'':''} ${job?.queue_position?'第 '+job.queue_position+' 位':''}</small>${video?`<a class="ws-button" href="${esc(video)}" target="_blank" rel="noopener">查看成片</a>${node?.kind==='video'?`<button type="button" class="ws-button" data-nc-export="${esc(node.id)}">回填批量生成板</button><video class="nc-preview" src="${esc(video)}" controls preload="metadata"></video>`:''}`:''}`;
  }
  function paintJobs(){
    for(const target of workspace()?.querySelectorAll('[data-nc-job]')||[]){
      const job=jobFor(target.dataset.ncJob);
      const key=[job?.id,job?.status,job?.queue_position,resultVideo(job?.result)].join('|');
      if(target.dataset.rendered!==key){target.innerHTML=jobMarkup(job,byId(target.dataset.ncJob));target.dataset.rendered=key;}
    }
  }
  function renderNode(node,index) {
    const id=esc(node.id), video=node.kind==='video', shot=node.kind==='shot', generates=shot||video;
    const asset=node.image_id?state.assets.find(a=>a.id===node.image_id):null;
    const direct=neighbors(node);
    const upstream=video?direct.filter(n=>n.kind==='shot'):[];
    const status=jobFor(node.id);
    const related=materials(video?upstream[0]:node);
    const limited=related.some(n=>n.image_id||neighbors(n).some(m=>m.kind==='image'&&m.image_id));
    const options=state.workflows.filter(w=>Boolean(w.reference_required)===limited);
    const workflow=options.find(w=>w.id===node.workflow)||options[0];
    const total=graphNodes().filter(n=>n.kind==='shot').slice(0,index).reduce((n,s)=>n+s.seconds,0);
    const time=String(Math.floor(total/60)).padStart(2,'0')+':'+String(total%60).padStart(2,'0');
    const linked=state.graph.edges.filter(e=>e.target===node.id||e.source===node.id).map(edge=>{
      const out=edge.source===node.id, other=byId(out?edge.target:edge.source);
      return other?`<button type="button" class="nc-chip" data-nc-unlink="${esc(other.id)}" data-direction="${out?'out':'in'}" title="断开这条连线">${out?'→':'←'} ${esc(other.name)} ×</button>`:'';
    }).join('');
    const ports=`<button class="nc-port in" type="button" data-nc-in="${id}" aria-label="连接到${esc(node.name)}"></button><button class="nc-port out ${state.source===node.id?'active':''}" type="button" data-nc-out="${id}" aria-label="从${esc(node.name)}连线"></button>`;
    const bits=`<div class="nc-links">${linked||(video?'<small>连接一个镜头作为视频输入</small>':shot?'<small>连入场景或素材</small>':'')}</div>`;
    const configured=generates?`
       <div class="nc-options"><select data-nc-field="workflow" aria-label="工作流"><option value="">自动选择</option>${options.map(w=>`<option value="${esc(w.id)}" ${w.id===node.workflow?'selected':''}>${esc(w.title||w.id)}</option>`).join('')}</select><input type="number" data-nc-field="seconds" aria-label="秒数" min="1" max="15" value="${node.seconds}"></div>
       <details><summary>画幅和清晰度</summary><select data-nc-field="ratio" aria-label="画幅">${window.__LICHTV_RATIOS__.map(({key:k,label:v})=>`<option value="${k}" ${k===node.ratio?'selected':''}>${v}</option>`).join('')}</select> <select data-nc-field="quality" aria-label="清晰度"><option value="">默认</option>${(workflow?.video_qualities||[]).map(q=>`<option value="${q}" ${q===node.quality?'selected':''}>${({.4:'480p',.9:'720p',2:'1080p'})[q]}</option>`).join('')}</select></details>
       <footer><label><input type="checkbox" data-nc-select ${state.selected.has(node.id)?'checked':''}> 批量</label><button type="button" class="ws-button ws-primary" data-nc-generate="${id}" ${state.busy?'disabled':''}>${status?.status==='done'?'重新生成':'生成'}</button></footer>
       <div data-nc-job="${id}">${jobMarkup(status,node)}</div>`:
       `<div class="nc-thumb">${asset?`<img src="${esc(asset.url)}" alt="">`:node.kind==='style'?'<span>风格提示词</span>':'<span>缺参考图</span>'}</div><footer><input data-nc-field="version" maxlength="40" aria-label="素材版本" placeholder="版本" value="${esc(node.version)}">${node.kind!=='style'?'<button type="button" data-nc-choose>选图</button><label class="nc-upload">上传<input type="file" data-nc-upload accept="image/png,image/jpeg,image/webp" hidden></label>':''}</footer>`;
    return `<article class="nc-node ${generates?'nc-shot':''} ${state.selected.has(node.id)||state.highlight===node.id?'is-selected':''}" data-nc-node="${id}" style="left:${node.x}px;top:${node.y}px;width:${size(node).w}px">
      <header data-nc-move><small>${types[node.kind]}${shot?' · '+time:''}</small><input data-nc-field="name" maxlength="120" aria-label="节点名称" value="${esc(node.name)}"><button type="button" data-nc-remove aria-label="移除节点">×</button></header>
      ${ports}${bits}${shot?`<textarea rows="3" data-nc-field="prompt" aria-label="镜头提示词" placeholder="输入镜头提示词，例如 @角色名">${esc(node.prompt)}</textarea>`:''}${configured}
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
    const width=Math.max(1200,...nodes.map(n=>n.x+size(n).w+200));
    const height=Math.max(600,...nodes.map(n=>n.y+size(n).h+180));
    return `<section class="nc-workspace"><header class="ws-heading"><div><h1>节点画布</h1><p>素材节点可双向连接。镜头连到视频节点后，可独立生成成片。</p></div></header>
      <div class="nc-toolbar"><button class="ws-button" data-nc-action="fullscreen">${document.body.classList.contains('nc-is-fullscreen')?'退出全屏':'画布全屏'}</button><select data-nc-open aria-label="打开节点画布"><option value="">选择画布</option>${state.items.map(p=>`<option value="${esc(p.id)}" ${p.id===graph?.id?'selected':''}>${esc(p.title)}</option>`).join('')}</select><button class="ws-button ws-primary" data-nc-action="new">新建画布</button><button class="ws-button" data-nc-action="import">导入批量生成板</button>${graph?`<input data-nc-title maxlength="120" aria-label="画布名称" value="${esc(graph.title)}"><button class="ws-button" data-nc-action="save">保存</button><span class="nc-status" role="status">${esc(state.status)}</span>`:''}</div>
      ${graph?`<div class="nc-toolbar"><button class="ws-button" data-nc-action="shot">＋ 镜头</button>${['character','location','prop','image','video'].map(k=>`<button class="ws-button" data-nc-action="${k}">＋ ${types[k]}</button>`).join('')}<button class="ws-button" data-nc-action="zoom-out" aria-label="缩小">−</button><output>${Math.round(state.zoom*100)}%</output><button class="ws-button" data-nc-action="zoom-in" aria-label="放大">＋</button><button class="ws-button" data-nc-action="pan" aria-pressed="${state.panning}">${state.panning?'切到框选':'切到平移'}</button><button class="ws-button ws-primary" data-nc-action="batch" ${state.selected.size&&!state.busy?'':'disabled'}>生成选中镜头</button></div>
      <div class="nc-layout ${state.libraryHidden?'nc-library-hidden':''}"><aside class="nc-library"><button class="ws-button nc-library-toggle" data-nc-action="library" aria-expanded="${!state.libraryHidden}" title="${state.libraryHidden?'展开素材库':'收起素材库'}（Alt+M）">${state.libraryHidden?'素材库':'收起素材库'}</button><div class="nc-library-content" ${state.libraryHidden?'hidden':''}><input type="search" data-nc-search value="${esc(state.search)}" placeholder="查找人物、场景、道具"><div class="nc-palette">${assetEntries().map(a=>`<button type="button" draggable="true" ${a.name.toLowerCase().includes(state.search)?'':'hidden'} data-nc-palette="${esc(JSON.stringify(a))}"><small>${types[a.kind]}</small> ${esc(a.name)} ${esc(a.version)}</button>`).join('')}</div><h2>风格</h2><div class="nc-palette">${state.styles.map(s=>`<button type="button" draggable="true" data-nc-palette="${esc(JSON.stringify({id:s.id,kind:'style',name:s.name}))}">${esc(s.name)}</button>`).join('')}</div></div></aside>
      <div class="nc-viewport ${state.panning?'is-panning':''}" tabindex="0" aria-label="可缩放节点画布"><div class="nc-scaler" style="width:${width*state.zoom}px;height:${height*state.zoom}px"><div class="nc-world" style="width:${width}px;height:${height}px;transform:scale(${state.zoom})"><svg class="nc-edges" width="${width}" height="${height}" aria-hidden="true">${edges()}</svg>${nodes.map(n=>renderNode(n,nodes.filter(s=>s.kind==='shot').indexOf(n))).join('')}</div></div></div></div>
      <footer class="nc-stats">素材 ${nodes.filter(n=>!['shot','video'].includes(n.kind)).length} · 视频 ${nodes.filter(n=>n.kind==='video').length} · 分镜 ${nodes.filter(n=>n.kind==='shot').length} · 连线 ${graph.edges.length} · 缺图 ${nodes.filter(n=>!['shot','style','video'].includes(n.kind)&&!n.image_id&&graph.edges.some(e=>e.source===n.id||e.target===n.id)).length} · 未使用 ${nodes.filter(n=>n.kind!=='shot'&&!graph.edges.some(e=>e.source===n.id)).length} · 选中 ${state.selected.size} <small>· 角色↔场景 / 素材↔镜头 / 镜头→视频</small><button class="ws-button" data-nc-action="restore-view">恢复上一次视图</button></footer>`:'<p class="ws-helper">先新建画布，或导入批量生成板的镜头和素材。</p>'}</section>`;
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
    const cost=ids.reduce((n,id)=>n+byId(id).seconds*2,0);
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
  document.addEventListener('click',event=>{
    const part=event.target.closest('.nc-workspace button');
    if(!part)return;
    const node=byId(part.closest('[data-nc-node]')?.dataset.ncNode);
    const action=part.dataset.ncAction;
    if(part.dataset.ncPalette)addPalette(JSON.parse(part.dataset.ncPalette));
    else if(part.dataset.ncOut){state.source=part.dataset.ncOut;rerender();}
    else if(part.dataset.ncIn&&state.source)addEdge(state.source,part.dataset.ncIn);
    else if(part.dataset.ncGenerate)generate([part.dataset.ncGenerate]);
    else if(node&&part.dataset.ncExport)exportVideo(node);
    else if(node&&part.hasAttribute('data-nc-choose'))chooseImage(node);
    else if(node&&part.dataset.ncUnlink){const pair=part.dataset.direction==='out'?[node.id,part.dataset.ncUnlink]:[part.dataset.ncUnlink,node.id];
      state.graph.edges=state.graph.edges.filter(e=>e.source!==pair[0]||e.target!==pair[1]);changed();rerender();}
    else if(node&&part.hasAttribute('data-nc-remove')&&confirm('移除此节点及其连线？')){
      state.graph.edges=state.graph.edges.filter(e=>e.source!==node.id&&e.target!==node.id);
      state.graph.nodes=graphNodes().filter(n=>n.id!==node.id);state.selected.delete(node.id);changed();rerender();
    } else if(action==='new'||action==='import')newGraph(action==='import');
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
      if(node){node[key]=key==='seconds'?Number(el.value)||5:key==='quality'?Number(el.value)||null:el.value;changed();}
    }
  });
  document.addEventListener('change',async event=>{
    const el=event.target;
    if(!el.closest('.nc-workspace'))return;
    const node=byId(el.closest('[data-nc-node]')?.dataset.ncNode);
    try {
      if(el.hasAttribute('data-nc-open')&&el.value)await load(el.value);
      if(node&&el.hasAttribute('data-nc-select')){el.checked?state.selected.add(node.id):state.selected.delete(node.id);rerender();}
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
      for(const shot of graphNodes())if(['shot','video'].includes(shot.kind)&&shot.x<=right&&shot.x+size(shot).w>=left&&shot.y<=bottom&&shot.y+size(shot).h>=top)state.selected.add(shot.id);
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
