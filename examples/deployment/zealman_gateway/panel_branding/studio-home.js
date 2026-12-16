import {createNodeCanvas} from '/studio-node-canvas.js';
import {installCanvasDraft} from '/studio-canvas-draft.js';
import {installFramePicker} from '/studio-frame-picker.js';
import {createLab} from '/studio-lab.js';
import {createReleasePanel} from '/studio-releases.js';
import {createStudioWorkspace} from '/studio-workspace.js';
import {createStudioAssets} from '/studio-assets.js';
import {createProduction} from '/studio-production.js';
import {createDirectorPanel} from '/studio-director.js';
import {createMembership} from '/studio-members.js';
import {installVideoReferences, placeVideoReferences} from '/studio-image-tasks.js';

const $ = (selector, root = document) => root.querySelector(selector);
const escapeHTML = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const icons = {
  upload: '<path d="M12 16V3m-5 5 5-5 5 5M4 14v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5"/>',
  download: '<path d="M12 3v13m-5-5 5 5 5-5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
  book: '<path d="M12 5c-3-2-6-2-10-1v15c4-1 7-1 10 1 3-2 6-2 10-1V4c-4-1-7-1-10 1Zm0 0v15"/>',
  script: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Zm0 0v6h6M8 12h8m-8 4h6"/>',
  cloud: '<path d="M7 18a5 5 0 1 1 1-10 6 6 0 0 1 11 2 4 4 0 0 1-1 8ZM9 13l3-3 3 3m-3-3v10"/>',
  save: '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h12l4 4v12a2 2 0 0 1-2 2ZM7 3v6h10V3M7 21v-8h10v8"/>',
  trash: '<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>',
  refresh: '<path d="M20 7v5h-5M4 17v-5h5M5 8a8 8 0 0 1 13-3l2 2M4 17l2 2a8 8 0 0 0 13-3"/>',
  check: '<path d="m4 12 5 5L20 6"/>',
  home: '<path d="m3 10 9-7 9 7v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1Z"/><path d="M9 21v-8h6v8"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/>',
  image: '<rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8" cy="8" r="1.5"/><path d="m21 15-5-5L5 21"/>',
  canvas: '<rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/><path d="M14 6h4v8M6 10v8h8"/>',
  video: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 8 6 4-6 4Z"/>',
  film: '<rect x="3" y="3" width="18" height="18" rx="3"/><path d="M7 3v18M17 3v18M3 8h4m-4 8h4m10-8h4m-4 8h4"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/>',
  audio: '<path d="M3 10v4m4-8v12m5-16v20m5-16v12m4-8v4"/>',
  grid: '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
  sparkle: '<path d="m12 3 2.6 6.4L21 12l-6.4 2.6L12 21l-2.6-6.4L3 12l6.4-2.6Z"/>',
  layers: '<path d="m12 3 10 6-10 6L2 9Z"/><path d="m2 14 10 6 10-6"/>',
  search: '<circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/>',
  arrow: '<path d="M5 12h14m-6-6 6 6-6 6"/>',
  plus: '<path d="M12 4v16M4 12h16"/>',
  chevron: '<path d="m9 5 7 7-7 7"/>',
  contrast: '<circle cx="12" cy="12" r="8"/><path d="M12 4a8 8 0 0 1 0 16Z" fill="currentColor" stroke="none"/>',
  settings: '<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="3"/><circle cx="16" cy="17" r="3"/>',
  help: '<circle cx="12" cy="12" r="9"/><path d="M9.5 9a2.5 2.5 0 1 1 4.1 1.9c-1.1.6-1.6 1-1.6 2.6M12 17h.01"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
};
const icon = (name, cls = "") => `<svg class="st-icon ${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${icons[name] || icons.sparkle}</svg>`;
const tools = [
  {id:"video", label:"视频生成", symbol:"video", view:"video-create", hint:"用 H3 生成单镜头或批量视频"},
  {id:"character", label:"角色设定", symbol:"person", view:"asset-plan", hint:"管理角色、场景和物件"},
  {id:"image", label:"独立生图", symbol:"image", view:"images", hint:"生成图片并保存到素材库"},
  {id:"storyboard", label:"分镜创作", symbol:"grid", view:"storyboard", hint:"编排镜头与参考素材"},
];
const productionSteps = [
  ["novels","小说","book","原著导入与阅读"],
  ["scripts","剧本","script","场次、对白与镜头"],
  ["visual-style","风格","sparkle","统一整部短剧画风"],
  ["asset-plan","资产图","image","固定角色、场景和道具"],
  ["storyboard","分镜","grid","拆分镜头、关联资产"],
  ["video-render","视频","film","H3 批量生成与成片"],
  ["export","导出","film","按分镜顺序交给剪映"],
];
const nativePages = new Set(["zealman-h3canvas", "basic-tutorial", "api-docs"]);
const state = {view:"home", projects:[], connected:null, count:0, requested:null, lastPage:null};
installCanvasDraft({modal,toast});
const framePicker=installFramePicker({modal,toast});
window.lichtvVideoReferences=installVideoReferences({modal,toast});
window.lichtvPlaceVideoReferences=placeVideoReferences;
let nativeVideoTools;
window.lichtvLoadCanvasTools=()=>window.lichtvNativeVideoTools|| (nativeVideoTools??=fetch(new URL('release.json',document.baseURI))
  .then(response=>response.json()).then(release=>{
    const file=Object.entries(release.assets).find(([name])=>/^VideoCanvasPage-.+\.js$/.test(name))?.[1];
    if(!file)throw Error('画布工具暂不可用');
    return import(new URL('assets/'+file,document.baseURI).href);
  }).then(()=>window.lichtvNativeVideoTools).catch(error=>{nativeVideoTools=null;throw error;}));
const workspaceViews = new Set(['novels','scripts','images','export']);
const workspace = createStudioWorkspace({icon,toast,modal,
  refresh:()=>{if(state.view!=='native')renderSurface();},go:view=>setView(view),openCanvas:id=>canvas('open',{id}),openAssets:async id=>{const response=await fetch('/studio-api/canvas/import-script',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({script_id:id})});const data=await response.json();if(!response.ok)throw Error(data.detail);production.state.projectId=data.project.id;setView('visual-style');},openStoryboard:id=>production.open('storyboard',id),projectId:()=>production.projectId()});
const nodeCanvas=createNodeCanvas({toast,modal,refresh:()=>{if(state.view==='node-canvas')renderSurface();}});
const memberViews = new Set(['wallet','video-create','member-jobs','members-admin']);
const membership = createMembership({toast,modal,refresh:()=>{if(state.view!=='native')renderSurface();},openView:view=>setView(view)});
const assets=createStudioAssets({toast,refresh:()=>{if(state.view==='assets')renderSurface();},openView:()=>setView('assets'),openCanvas:id=>canvas('open',{id})});
window.lichtvOptimizeText=async(body,onProgress,submitPath='/studio-api/canvas/text/jobs')=>{
  const read=async(path,init)=>{
    const response=await fetch(path?'/studio-api/canvas/text/jobs'+path:submitPath,init);
    const data=await response.json();
    if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'模型请求失败');
    return data;
  };
  let task=await read('',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const until=Date.now()+900000;
  while(!['done','failed'].includes(task.status)&&Date.now()<until){
    onProgress?.(task.status==='retrying'?'模型繁忙 · 已排队重试':task.status==='queued'
      ?'排队第 '+(task.position||1)+(task.estimated_wait_seconds?' · 预计 '+task.estimated_wait_seconds+' 秒':''):'优化中…');
    await new Promise(resolve=>setTimeout(resolve,1200));
    task=await read('/'+task.id,{cache:'no-store'});
  }
  if(task.status!=='done')throw Error(task.error||'优化任务等待超时，原提示词已保留');
  return task.result;
};
window.lichtvPromptPresets={};
async function reloadPromptSkills(){
  const config=await getJSON('/studio-api/prompt-skills');
  window.lichtvPromptPresets=config.items;
  for(const button of document.querySelectorAll('.lc-video-custom-skill')){
    button.disabled=!config.items.video;
    button.title=config.items.video?.name||'未配置';
  }
  return config.items;
}
window.lichtvOpenPromptSkill=async medium=>{
  const skills=await reloadPromptSkills(), current=skills[medium];
  modal((medium==='image'?'图片':'视频')+'自定义 Skill',`<p class="ws-helper">输入为当前提示词，输出为可编辑的纯文本提示词。Skill 使用当前账号的文本模型配置。</p>
  <label class="ws-label">名称<input name="name" required maxlength="100" value="${escapeHTML(current?.name||'')}"></label>
  <label class="ws-label">说明<input name="description" maxlength="500" value="${escapeHTML(current?.description||'')}"></label>
  <label class="ws-label">优化指令<textarea name="instructions" required rows="5" maxlength="3000">${escapeHTML(current?.instructions||'')}</textarea></label>
  <footer><button type="submit" class="ws-button ws-primary">保存 Skill</button></footer>`,async form=>{
    const response=await fetch('/studio-api/prompt-skills/'+medium,{method:'PUT',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(Object.fromEntries(new FormData(form)))});
    const data=await response.json();if(!response.ok)throw Error(data.detail||'保存失败');
    await reloadPromptSkills();workspace.refreshSkills();
    toast('自定义 Skill 已保存');
  });
};
window.lichtvRunPromptSkill=(medium,body,onProgress)=>window.lichtvOptimizeText(body,onProgress,'/studio-api/prompt-skills/'+medium+'/jobs');
window.lichtvOneClick=()=>document.querySelector('#studio-sidebar [data-flow=production-run]')?.click();
window.lichtvPromptError=message=>toast(message,true);
const productionViews=new Set(['asset-plan','storyboard','video-render']);
const production=createProduction({toast,modal,refresh:()=>{if(productionViews.has(state.view))renderSurface();},go:view=>setView(view),openCanvas:id=>canvas('open',{id}),openExport:id=>workspace.exportProject(id),textModels:()=>workspace.modelDialog('text'),imageModels:()=>workspace.modelDialog('image')});
const directorViews=new Set(['visual-style','production-run','software-admin']);
const directorPanel=createDirectorPanel({toast,modal,refresh:()=>{if(directorViews.has(state.view))renderSurface();},go:view=>setView(view),openProduction:async(view,id)=>{production.state.projectId=id;await production.open(view);},currentNovelId:()=>workspace.currentNovelId(),refreshModels:()=>workspace.load(),selectProject:id=>{production.state.projectId=id;},openScript:id=>workspace.openScript(id)});
const lab=createLab({toast,modal,refresh:()=>{if(state.view==='lab')renderSurface();},go:view=>setView(view),openScript:async(id,projectId)=>{if(projectId)production.state.projectId=projectId;await workspace.openScript(id);},openProject:id=>canvas('open',{id})});
const releasePanel=createReleasePanel({toast,refresh:()=>{if(state.view==='releases')renderSurface();}});
let toastTimer;
function toast(message,isError=false) {
  const dialog=[...document.querySelectorAll("dialog[open]")].at(-1);if(dialog){let box=dialog.querySelector(".st-dialog-feedback");if(!box){box=document.createElement("div");box.className="st-dialog-feedback";box.setAttribute("role","alert");dialog.querySelector("form").append(box);}box.classList.toggle("is-error",isError);box.hidden=false;box.textContent=String(message);box.scrollIntoView({block:"nearest"});}
  let el = $("#studio-toast");
  if (!el) { el = document.createElement("div"); el.id="studio-toast"; el.setAttribute("role","status"); document.body.append(el); }
  el.textContent=message;el.classList.add("show");clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove("show"),4500);
}
async function getJSON(path) {
  const r=await fetch(path,{cache:"no-store"});
  if (!r.ok) throw new Error(`服务暂不可用（${r.status}）`);
  return r.json();
}
async function waitFor(predicate, timeout=20000) {
  const start=Date.now();
  while (!predicate()) { if (Date.now()-start>timeout) throw new Error("工作台连接超时，请稍后重试"); await new Promise(r=>setTimeout(r,100)); }
}
const diagnosticsKey='lichtv-workspace-events';
window.lichtvDiagnostic=(event,message='')=>{
  try{
    const entries=JSON.parse(sessionStorage.getItem(diagnosticsKey)||'[]');
    entries.push({at:new Date().toISOString(),event,view:state.view,detail:String(message).slice(0,200)});
    sessionStorage.setItem(diagnosticsKey,JSON.stringify(entries.slice(-80)));
  }catch{}
};
const applicationFetch=window.fetch.bind(window);
window.fetch=async (...args)=>{
  const response=await applicationFetch(...args);
  if(response.status>=500){
    const url=new URL(typeof args[0]==='string'?args[0]:args[0].url||args[0],location.href);
    if(url.origin===location.origin&&(url.pathname.includes('/studio-api/')||url.pathname.includes('/api/')))
      window.lichtvDiagnostic('API '+response.status,url.pathname);
  }
  return response;
};
function setView(view, nativePage) {
  if(!['home','releases'].includes(view) && !membership.requireLogin())return;
  if(state.view!==view)window.lichtvDiagnostic('页面切换',state.view+' → '+view);
  state.view=view;
  document.body.classList.toggle("studio-native",view==="native");
  document.body.classList.toggle("studio-home-active",view!=="native");
  document.body.classList.remove("studio-menu-open");
  $("#studio-surface").hidden=view==="native";
  $("#studio-mobile-menu").setAttribute("aria-expanded","false");
  document.querySelectorAll(".st-nav-button").forEach(el=>el.classList.toggle("is-active",el.dataset.view===view || el.dataset.flow===view || (view==="native"&&el.dataset.page===nativePage)));
  if (view!=="native") { renderSurface(); $("#studio-surface").scrollTop=0; }
  nodeCanvas.state.active=view==='node-canvas';
  if(!nodeCanvas.state.active)document.body.classList.remove('nc-is-fullscreen');
  if(nodeCanvas.state.active){nodeCanvas.enter().catch(error=>toast(error.message,true));reloadPromptSkills().catch(()=>{});}
  lab.state.active=view==='lab';if(view==='lab')lab.enter().catch(error=>toast(error.message));
  releasePanel.state.active=view==='releases';if(view==='releases')releasePanel.enter();
  if(view==='developer'&&membership.requireLogin())loadDeveloper().catch(error=>toast(error.message,true));
  directorPanel.state.active=directorViews.has(view);
  if(directorViews.has(view))directorPanel.enter(view,production.projectId()).catch(error=>toast(error.message));
  production.state.active=productionViews.has(view);
  if(productionViews.has(view))production.enter(view).catch(error=>toast(error.message));
  assets.state.active=view==='assets';
  if(view==='assets')assets.enter().catch(error=>toast(error.message));
  workspace.enter(view);
  if(memberViews.has(view))membership.enter(view).catch(error=>toast(error.message));
  else membership.state.view='';
}
async function navigate(page, subPage) {
  if(!membership.requireLogin())return;
  if(!nativePages.has(page))throw Error("此工具已从工作台下架");
  if(page==='zealman-h3canvas'){
    window.lichtvRecentWorkflowKey='lichtv:recent-video-workflow:'+(membership.state.user?.id||'guest');
    await Promise.all([reloadPromptSkills().catch(()=>{}),getJSON('/studio-api/accounts/video-workflows')
      .then(data=>{window.lichtvVideoWorkflows=data.items;}).catch(()=>{})]);
  }
  state.requested=page;
  setView("native",page);
  await waitFor(()=>window.__LIANCHENG_NAV_READY__);
  window.dispatchEvent(new CustomEvent("liancheng:navigate",{detail:{page,subPage}}));
}
async function canvas(action="open", detail={}) {
  const root = $("#root");
  if (root) root.inert = true;
  try {
    await navigate("zealman-h3canvas");
    await waitFor(()=>window.__LIANCHENG_CANVAS_READY__);
    await new Promise((resolve,reject)=>{
      const requestId=globalThis.crypto?.randomUUID?.() || String(Date.now());
      const timer=setTimeout(()=>{window.removeEventListener("liancheng:canvas-result",done);reject(new Error("画布未响应，请重新打开"));},15000);
      function done(e) {
        if (e.detail.requestId!==requestId) return;
        clearTimeout(timer);window.removeEventListener("liancheng:canvas-result",done);
        e.detail.error?reject(new Error(e.detail.error)):resolve(e.detail);
      }
      window.addEventListener("liancheng:canvas-result",done);
      window.dispatchEvent(new CustomEvent("liancheng:canvas-project",{detail:{action,...detail,requestId}}));
    });
    await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
  } finally {
    if (root) root.inert = false;
  }
}
function modal(title, content, onSubmit) {
  const dialog=document.createElement("dialog");dialog.className="st-dialog";
  dialog.setAttribute("aria-label",title);
  dialog.innerHTML=`<form method="dialog"><header><h2>${escapeHTML(title)}</h2><button type="button" data-dismiss aria-label="关闭">${icon("close")}</button></header>${content}</form>`;
  dialog.querySelector("[data-dismiss]").onclick=()=>dialog.close();
  dialog.addEventListener("click",e=>{if(e.target===dialog)dialog.close();});
  dialog.addEventListener("close",()=>dialog.remove());
  const form=dialog.querySelector("form");
  form.addEventListener("submit",async e=>{
    if (!onSubmit) return;
    e.preventDefault();const submit=form.querySelector('[type="submit"]');submit.disabled=true;const feedback=dialog.querySelector('.st-dialog-feedback');if(feedback)feedback.hidden=true;
    try {await onSubmit(form);dialog.close();} catch(error){toast(error.message,true);submit.disabled=false;}
  });
  document.body.append(dialog);dialog.showModal();
  return dialog;
}
function createProject() {if(!membership.requireLogin())return;modal('新建生成板项目','<label class="st-field">项目名称<input name="title" required maxlength="120" placeholder="例如：第一集分镜"></label><footer><button type="submit" class="ws-button ws-primary">创建画布</button></footer>',async form=>{await canvas('create',{title:form.elements.title.value});});}
function dateLabel(timestamp) {
  const d=new Date(Number(timestamp)||timestamp);return Number.isNaN(d.valueOf())?"尚未更新":d.toLocaleDateString("zh-CN",{year:"numeric",month:"2-digit",day:"2-digit"}).replaceAll("/","-");
}
function projectCard(p) {
  const count=Array.isArray(p.nodes)?p.nodes.length:0;
  return `<button class="st-project-card" data-open-project="${escapeHTML(p.id)}"><span class="st-project-thumb">${icon("canvas")}</span><span class="st-project-meta"><strong>${escapeHTML(p.title || "未命名项目")}</strong><span>${dateLabel(p.updatedAt)} <i>·</i> ${count} 个节点</span></span><span class="st-card-arrow">${icon("arrow")}</span></button>`;
}
const features=[
  {tool:"video",cover:"scene",title:"一个角色，无限种故事",desc:"多图参考 · H3 镜头创作",badge:"视频创作"},
  {tool:"storyboard",cover:"story",title:"让每一格，都有叙事",desc:"角色设定 · 多角度分镜",badge:"角色与分镜"},
  {tool:"image",cover:"detail",title:"为故事准备图片素材",desc:"独立生图 · 统一画面风格",badge:"视觉资产"},
];
function header() {
  return `<header class="st-topbar"><span class="st-top-badge">${icon("sparkle")} 让创作回到想象本身</span><div class="st-top-actions"><button class="ws-button" data-view="lab">短剧工厂</button><button class="ws-button" data-flow="production-run">一键创作</button><button class="ws-button ws-primary" data-view="members-admin" data-members-admin hidden>管理员控制台</button><button class="st-search-trigger" data-action="search" aria-label="搜索项目和工具">${icon("search")}<span>搜索</span><kbd>⌘ K</kbd></button><button class="st-connection" data-action="service-status"><i class="${state.connected===true?"online":state.connected===false?"offline":""}"></i><span>${state.connected===true?"推理服务已连接":state.connected===false?"服务未连接":"正在连接服务"}</span></button><button class="st-avatar" data-action="account" aria-label="工作台信息">Lich</button></div></header>`;
}
function journey() {
  return `<nav class="pd-flow" aria-label="完整制作流程">${productionSteps.map(([view,label],index)=>`<button data-flow="${view}" class="${state.view===view?'active':''}" ${state.view===view?'aria-current="step"':''}><small>0${index+1}</small>${label}</button>`).join('')}</nav>${stepKeys[state.view]?`<div class="st-step-api"><button class="ws-button" data-step-model="${stepKeys[state.view]}">本环节文本模型</button></div>`:''}`;
}
const assetAreas = new Set(['asset-plan','assets','images','visual-style','lab']);
function assetTabs() {
  if(!assetAreas.has(state.view))return '';
  return `<nav class="st-asset-tabs" aria-label="资产库子栏目">${[['asset-plan','人物 / 场景 / 物件','flow'],['assets','图片素材','view'],['images','独立生图','view'],['visual-style','风格','flow'],['lab','案例模板','view']].map(([id,label,kind])=>`<button class="ws-button ${state.view===id?'ws-primary':''}" data-${kind}="${id}">${label}</button>`).join('')}</nav>`;
}
async function developerRequest(path, body, method='POST') {
  const response=await fetch('/studio-api/developer/'+path,body===undefined?{cache:'no-store'}:{method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'操作失败');return data;
}
async function loadDeveloper(){
  state.apiApplications=(await developerRequest('applications')).items;
  state.apiReview=['admin','software_admin'].includes(membership.state.user?.role)?(await developerRequest('review')).items:[];
  if(state.view==='developer')renderSurface();
}
function developerView(){
  const status={pending:'待审核',approved:'已通过',rejected:'未通过'};
  return `<section class="ws-panel st-developer"><h1>API 接入</h1><p>提交用途与项目后，可在这里查看审核结果和拟开通额度。</p><div class="pd-actions"><button class="ws-button ws-primary" data-action="api-apply" ${state.apiApplications?.some(x=>x.status==='pending')?'disabled':''}>申请 API Key</button><button class="ws-button" data-action="api-refresh">刷新申请</button><button class="ws-button" data-page="api-docs">接口文档</button></div><h2>快速开始</h2><p>先检查网关版本。登录后可查询可用的图像、视频工作流，再参照接口文档确认提交参数。申请时请填写调用场景，实际日额度在开通时确认。</p><pre>GET /lichtv/studio-api/version
GET /lichtv/studio-api/accounts/workflows</pre><h2>我的申请</h2>${(state.apiApplications||[]).map(x=>`<article><b>${status[x.status]}</b> · ${escapeHTML(x.purpose)}${x.quota?' · '+x.quota+' 请求/日（拟开通）':''}${x.review_note?`<p>${escapeHTML(x.review_note)}</p>`:''}</article>`).join('')||'<p>暂无申请</p>'}${state.apiReview?.length?`<h2>待审核</h2>${state.apiReview.map(x=>`<article>${escapeHTML(x.username)} · ${escapeHTML(x.purpose)} <button class="ws-button" data-action="api-review" data-application="${x.id}">审核</button></article>`).join('')}`:''}</section>`;
}
async function applyAPI(){
  if(!membership.requireLogin())return;
  await loadProjects();
  modal('申请 API Key',`<label class="ws-label">账号<input value="${escapeHTML(membership.state.user.username)}" readonly></label><label class="ws-label">关联项目<select name="project_id"><option value="">暂不关联</option>${state.projects.map(p=>`<option value="${escapeHTML(p.id)}" ${p.id===production.projectId()?'selected':''}>${escapeHTML(p.title)}</option>`).join('')}</select></label><label class="ws-label">用途<textarea name="purpose" required maxlength="1000" rows="5"></textarea></label><footer><button type="submit" class="ws-button ws-primary">提交申请</button></footer>`,async form=>{
    await developerRequest('applications',{project_id:form.elements.project_id.value||null,purpose:form.elements.purpose.value});
    await loadDeveloper();toast('已提交审核');
  });
}
function reviewAPI(id){
  modal('审核 API 接入',`<label class="ws-label">结论<select name="decision"><option value="yes">通过</option><option value="no">拒绝</option></select></label><label class="ws-label">拟开通日额度<input name="quota" type="number" min="1" max="100000"></label><label class="ws-label">审核说明<textarea name="note" maxlength="500"></textarea></label><footer><button type="submit" class="ws-button ws-primary">保存结论</button></footer>`,async form=>{
    await developerRequest('review/'+id,{approved:form.elements.decision.value==='yes',quota:Number(form.elements.quota.value)||null,note:form.elements.note.value},'PUT');
    await loadDeveloper();
  });
}
const flowArt=['documentary','period','anime','toon3d','noir','cinematic','retro'];
const toolArt={video:'cinematic',character:'period',image:'watercolor',storyboard:'noir'};
function renderSurface() {
  if(state.view==='node-canvas'){ $('#studio-surface').innerHTML=`<div class="st-container">${header()}${nodeCanvas.render()}</div>`;membership.renderAccount();return; }
  if(state.view==='developer'){ $('#studio-surface').innerHTML=`<div class="st-container">${header()}${developerView()}</div>`;membership.renderAccount();return; }
  if(state.view==='lab'){$('#studio-surface').innerHTML=`<div class="st-container">${header()}${assetTabs()}${lab.render()}</div>`;membership.renderAccount();return;}
  if(state.view==='releases'){$('#studio-surface').innerHTML=`<div class="st-container">${header()}${releasePanel.render()}</div>`;membership.renderAccount();return;}
  if(directorViews.has(state.view)){$('#studio-surface').innerHTML=`<div class="st-container">${header()}${assetTabs()}${journey()}${directorPanel.render(state.view)}</div>`;membership.renderAccount();return;}
  if(productionViews.has(state.view)){
    const surface=$('#studio-surface');
    const previousDetail=surface.querySelector('.va-detail');
    const scrollTop=surface.scrollTop, detailTop=previousDetail?.scrollTop||0;
    const activeCard=previousDetail&&[...surface.querySelectorAll('[data-va-card]')].find(card=>{
      const rect=card.getBoundingClientRect();
      return rect.bottom>surface.getBoundingClientRect().top&&rect.top<surface.getBoundingClientRect().bottom;
    });
    const anchor=activeCard&&{key:activeCard.dataset.vaCard,top:activeCard.getBoundingClientRect().top};
    surface.innerHTML=`<div class="st-container">${header()}${assetTabs()}${journey()}${production.render(state.view)}</div>`;
    surface.scrollTop=scrollTop;
    if(anchor){
      const next=[...surface.querySelectorAll('[data-va-card]')].find(card=>card.dataset.vaCard===anchor.key);
      if(next)surface.scrollTop+=next.getBoundingClientRect().top-anchor.top;
    }
    const detail=surface.querySelector('.va-detail');
    if(detail)detail.scrollTop=detailTop;
    membership.renderAccount();return;
  }
  if(state.view==='assets'){$('#studio-surface').innerHTML=`<div class="st-container">${header()}${assetTabs()}${journey()}${assets.render()}</div>`;membership.renderAccount();return;}
  if(memberViews.has(state.view)) {$("#studio-surface").innerHTML=`<div class="st-container">${header()}${membership.render(state.view)}</div>`;membership.renderAccount();return;}
  if (workspaceViews.has(state.view)) {
    $("#studio-surface").innerHTML=`<div class="st-container">${header()}${assetTabs()}${journey()}${workspace.render(state.view)}</div>`;
    membership.renderAccount();return;
  }
  const projects=state.view==="projects";
  const cards=(projects?state.projects:state.projects.slice(0,3)).map(projectCard).join("");
  $("#studio-surface").innerHTML=`<div class="st-container">${header()}
    ${projects?'<div class="st-page-heading"><div><span class="st-eyebrow">YOUR STORIES</span><h1>我的项目</h1><p>每一个想法，都可以在这里继续。</p></div><button class="st-button st-button-white" data-action="new-project">'+icon("plus")+' 新建生成板项目</button></div>':`<section class="ws-home-hero"><div class="ws-hero-copy"><span class="ws-eyebrow">LICHTV · STORY TO SCREEN</span><h1>让好故事，<br><em>成为好镜头。</em></h1><p>从一页原著，到一场好戏。把人物、分镜与声音，<br class="ws-desktop-break">连接成属于你的短剧。</p><div class="ws-hero-actions"><button class="ws-button ws-primary" data-view="novels">${icon("upload")}上传小说</button><button class="ws-button" data-view="scripts">${icon("script")}剧本创作</button><button class="ws-hero-link" data-action="new-project">新建生成板项目 ${icon("arrow")}</button></div><span class="ws-hero-footnote">原著与剧本分别管理 · 连接现有5090工作流</span></div><div class="ws-story-art" aria-hidden="true"><div class="ws-art-orbit"></div><div class="ws-art-page ws-art-page-back"><span>SCENE 01</span><i></i><i></i><i></i><i></i><b>一切，从一个故事开始。</b></div><div class="ws-art-frame"><img class="ws-art-photo" src="style-previews/noir.webp" alt=""><span>LIGHTS. CAMERA. IMAGINATION.</span><b>${icon("film")}第一场 · 雨夜来信</b></div><div class="ws-art-label">${icon("sparkle")}你的下一个故事，正在成形</div></div></section>
    <section class="ws-flow" aria-label="短剧创作流程">${productionSteps.map(([view,label,symbol,hint],i)=>`<button data-flow="${view}"><span class="ws-flow-number">0${i+1}</span><span class="ws-flow-icon"><img src="style-previews/${flowArt[i]}.webp" alt="" loading="lazy"></span><span><strong>${label}</strong><small>${hint}</small></span>${icon('chevron')}</button>`).join('')}</section>
    <section class="st-tools" aria-label="创作工具">${tools.map(t=>`<button class="st-tool" data-tool="${t.id}" title="${escapeHTML(t.hint)}"><span class="st-tool-icon">${toolArt[t.id]?`<img src="style-previews/${toolArt[t.id]}.webp" alt="" loading="lazy">`:icon(t.symbol)}</span><strong>${t.label}</strong></button>`).join("")}</section>`}
    <section class="st-project-section"><div class="st-section-heading"><h2>${projects?"全部项目":"最近项目"}<span class="st-count">${state.projects.length}</span></h2>${projects?'':`<button class="st-text-button" data-view="projects">查看全部 ${icon("chevron")}</button>`}</div><div class="st-project-grid">${cards}<button class="st-project-card st-new-project" data-action="new-project"><span class="st-project-thumb">${icon("plus")}</span><span class="st-project-meta"><strong>${state.projects.length?"开启新的故事":"创建你的第一个项目"}</strong><span>在画布里组织角色、场景和镜头</span></span></button></div></section>
    ${projects?"":`<section class="st-feature-section"><div class="st-section-heading"><h2>为你的下一部作品</h2><span class="st-section-note">创作能力，触手可及</span></div><div class="st-feature-grid">${features.map(f=>`<button class="st-feature-card" data-tool="${f.tool}"><span class="st-cover st-cover-${f.cover}"><svg viewBox="0 0 400 225" aria-hidden="true"><use href="/studio-covers.svg#${f.cover}"></use></svg><span class="st-cover-label">LichTV</span><span class="st-cover-arrow">${icon("arrow")}</span></span><span class="st-feature-title">${f.title}<span>${f.badge}</span></span><span class="st-feature-desc">${f.desc}</span></button>`).join("")}</div></section>
    <section class="st-process"><div><span class="st-eyebrow">CREATE YOUR WAY</span><h2>把想法，留在作品里。</h2></div><button data-tool="character"><span>01</span><strong>建立角色</strong><small>角色与场景参考</small>${icon("arrow")}</button><button data-action="canvas"><span>02</span><strong>编排镜头</strong><small>画布与分镜创作</small>${icon("arrow")}</button><button data-view="member-jobs"><span>03</span><strong>查看成片</strong><small>任务进度与产出</small>${icon("arrow")}</button></section>`}
    <footer class="st-home-footer"><span>LichTV · 创作工作台</span><button class="st-text-button" data-page="basic-tutorial">使用指南 ${icon("arrow")}</button></footer></div>`;
  membership.renderAccount();
}
async function loadProjects() {
  if(!membership.state.user)return;
  try {
    const d=await getJSON("/api/h3-canvas");
    const list=d.files?.canvas?.projects;
    state.projects=Array.isArray(list)?[...list].sort((a,b)=>(b.updatedAt||0)-(a.updatedAt||0)):[];
    if(state.view!=="native")renderSurface();
  } catch(error) {toast("项目列表暂时无法加载，请重新打开项目页");}
}
async function loadStatus() {
  try { const d=await getJSON("/api/comfy/status");state.connected=Boolean(d.running); }
  catch {state.connected=false;}
  document.querySelectorAll(".st-connection").forEach(el=>{el.innerHTML=`<i class="${state.connected?"online":"offline"}"></i><span>${state.connected?"推理服务已连接":"服务未连接"}</span>`;});
  $("#st-sidebar-status").innerHTML=`<i class="${state.connected?"online":"offline"}"></i>${state.connected?"计算服务已连接":"计算服务未连接"}`;
}
function search() {
  const dialog=modal("搜索工作台",'<label class="st-search-field">'+icon("search")+'<input autofocus aria-label="搜索项目或工具" placeholder="搜索项目或创作工具…"></label><div class="st-search-results"></div>');
  const input=dialog.querySelector("input"),results=dialog.querySelector(".st-search-results");
  function render() {
    const query=input.value.trim().toLowerCase();
    const found=[...tools.filter(t=>(t.label+t.hint).toLowerCase().includes(query)).map(t=>({kind:"tool",id:t.id,title:t.label,desc:t.hint})),...state.projects.filter(p=>(p.title||"").toLowerCase().includes(query)).map(p=>({kind:"project",id:p.id,title:p.title||"未命名项目",desc:"画布项目"}))].slice(0,10);
    results.innerHTML=found.length?found.map(x=>`<button type="button" data-result-kind="${x.kind}" data-result-id="${escapeHTML(x.id)}">${icon(x.kind==="project"?"folder":"sparkle")}<span><strong>${escapeHTML(x.title)}</strong><small>${escapeHTML(x.desc)}</small></span>${icon("arrow")}</button>`).join(""):'<p class="st-empty">没有找到匹配的项目或工具</p>';
  }
  input.oninput=render;render();input.focus();
  results.onclick=async e=>{
    const result=e.target.closest("[data-result-kind]");if(!result)return;dialog.close();
    try {if(result.dataset.resultKind==="project")await canvas("open",{id:result.dataset.resultId});else await launchTool(result.dataset.resultId);}catch(error){toast(error.message);}
  };
}
async function launchTool(id) {
  const tool = tools.find(item => item.id === id);
  if (!tool) throw Error("此工具已从工作台下架");
  if (!membership.requireLogin()) return;
  if (tool.view === "storyboard") {
    await production.open(tool.view, workspace.currentScriptId());
    return;
  }
  setView(tool.view);
}
async function showServiceStatus() {
  if (!membership.requireLogin()) return;
  const dialog = modal("服务状态", '<p class="ws-helper" role="status">正在读取 GPU 队列状态…</p><footer><button type="button" class="ws-button" data-refresh-service>刷新状态</button><button type="button" class="ws-button" data-download-diagnostics>导出本次工作台诊断</button></footer>');
  const details = dialog.querySelector('[role="status"]');
  const refresh = dialog.querySelector("[data-refresh-service]");
  async function update() {
    refresh.disabled = true;
    try {
      const status = await getJSON("/studio-api/scheduler/status");
      const count = value => Number(value).toLocaleString("zh-CN");
      details.textContent = `在线 GPU 节点 ${count(status.healthy_nodes)} 个 · 空闲槽位 ${count(status.free_slots)} 个 · 排队 ${count(status.queued)} 个`;
    } catch {
      details.textContent = "暂时无法读取 GPU 队列状态，请重试。";
    } finally {
      refresh.disabled = false;
    }
  }
  dialog.querySelector('[data-download-diagnostics]').onclick=()=>{
    const href=URL.createObjectURL(new Blob([sessionStorage.getItem(diagnosticsKey)||'[]'],{type:'application/json'}));
    const link=document.createElement('a');link.href=href;link.download='LichTV-工作台诊断.json';link.click();
    setTimeout(()=>URL.revokeObjectURL(href),1000);
  };
  refresh.onclick = update;
  await update();
}
const stepKeys={'novels':'novel','scripts':'script','visual-style':'style','asset-plan':'assets','storyboard':'storyboard','video-render':'video'};
const stepLabels={novel:'小说',script:'剧本',style:'风格',assets:'资产图',storyboard:'分镜',video:'视频'};
async function configureStep(step){
  const library=await getJSON('/studio-api/library');
  const providers=library.providers.filter(p=>p.kind==='text');
  const custom=library.stage_models?.[step], configured=custom||library.defaults.text;
  const choices=providers.flatMap(p=>p.models.map(model=>({provider_id:p.id,model,label:p.name+' · '+model})));
  const path='/studio-api/settings/stage-models/'+step;
  const inherited=Object.entries(stepLabels).filter(([k])=>!library.stage_models?.[k]).map(([,label])=>label).join('、');
  const mutate=async (url,method,body)=>{
    const response=await fetch(url,{method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body)});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'保存失败');
    toast('模型配置已更新');await workspace.load();
  };
  const dialog=modal(stepLabels[step]+' · 文本模型',`<p>${custom?'本环节自定义':'使用全局默认'} · ${escapeHTML(configured?.model||'待配置')}</p>
    <label class="ws-label">提供方和模型<select name="selection" required><option value="">请选择</option>${choices.map((entry,index)=>`<option value="${index}" ${entry.provider_id===configured?.provider_id&&entry.model===configured?.model?'selected':''}>${escapeHTML(entry.label)}</option>`).join('')}</select></label>
    <p class="ws-helper">密钥由所选 API 分组提供。可先在全局文本模型中添加带独立密钥的分组。</p>
    <div class="ws-inline-fields"><label class="ws-label">并发上限<input name="concurrency" type="number" min="1" max="8" value="${custom?.concurrency||2}" required></label><label class="ws-label">超时（秒）<input name="timeout" type="number" min="10" max="300" value="${custom?.timeout||180}" required></label></div>
    <p class="ws-helper">全局默认变更影响：${inherited||'当前没有继承环节'}。${step==='video'?' 视频文本配置用于镜头 Skill，GPU 工作流仍在镜头卡配置。':''}</p>
    <footer><button type="button" class="ws-button" data-edit-global>全局文本模型</button>${custom?'<button type="button" class="ws-button" data-reset-stage>恢复全局</button><button type="button" class="ws-button" data-promote-stage>同步到全局</button>':''}<button class="ws-button ws-primary" type="submit">保存环节配置</button></footer>`,async form=>{
    const entry=choices[Number(form.elements.selection.value)];
    await mutate(path,'PUT',{kind:'text',provider_id:entry.provider_id,model:entry.model,
      concurrency:Number(form.elements.concurrency.value),timeout:Number(form.elements.timeout.value)});
  });
  dialog.querySelector('[data-edit-global]').onclick=()=>{dialog.close();workspace.modelDialog('text');};
  dialog.querySelector('[data-reset-stage]')?.addEventListener('click',()=>mutate(path,'DELETE').then(()=>dialog.close()).catch(e=>toast(e.message,true)));
  dialog.querySelector('[data-promote-stage]')?.addEventListener('click',()=>{
    if(confirm('同步后使用全局默认的环节将切换：'+(inherited||'无')+'。继续？'))mutate(path+'/promote','POST',{}).then(()=>dialog.close()).catch(e=>toast(e.message,true));
  });
}
function sidebarCollapsed(value){
  document.documentElement.classList.toggle('st-rail-collapsed',value);
  localStorage.setItem('lichtv-rail-collapsed',value?'1':'0');
  const control=document.querySelector('[data-action="collapse-rail"]');
  if(control){control.textContent=value?'展开':'收起导航';control.setAttribute('aria-expanded',String(!value));}
}
async function followFlow(view) {
  if (!membership.requireLogin() || state.view===view) return;
  if (view==='scripts') {
    if (state.view==='novels' && workspace.currentNovelId()) return await workspace.continueNovel();
    const p=production.state.projects.find(p=>p.id===production.projectId())||directorPanel.state.projects.find(p=>p.id===production.projectId());
    if (p?.script_id) return await workspace.openScript(p.script_id);
  }
  await production.saveCurrent();
  const scriptId=state.view==='scripts'?workspace.currentScriptId():null;
  if (scriptId) {
    await workspace.saveScript();
    if (view==='visual-style' || view==='export' || view==='production-run') {
      const project=await getJSON('/api/h3-canvas');
      const linked=project.files.canvas.projects.find(p=>p.script_id===scriptId);
      if (view==='visual-style' || !linked) {
        const response=await fetch('/studio-api/canvas/import-script',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({script_id:scriptId})});
        const result=await response.json();
        if(!response.ok)throw Error(typeof result.detail==='string'?result.detail:'无法建立剧本项目');
        production.state.projectId=result.project.id;
      } else production.state.projectId=linked.id;
    }
  }
  if (view==='production-run') directorPanel.state.preferNovel=state.view==='novels'?workspace.currentNovelId():null;
  if (productionViews.has(view)) return await production.open(view, scriptId);
  if (view==='export') return await workspace.exportProject(production.projectId());
  setView(view);
}
async function handle(e) {
  const button=e.target.closest("[data-action],[data-tool],[data-page],[data-view],[data-open-project],[data-flow]");
  if(!button || (!button.closest("#studio-sidebar,#studio-surface,#studio-mobile-menu,#studio-scrim,#st-announcement")))return;
  try {
    if(button.dataset.stepModel&&membership.requireLogin())return await configureStep(button.dataset.stepModel);
    if(button.dataset.action==="collapse-rail"){sidebarCollapsed(!document.documentElement.classList.contains("st-rail-collapsed"));return;}
    if(button.dataset.action==="appearance"){
      const mode=document.documentElement.dataset.lichtvTheme==='light'?'dark':'light';
      applyAppearance(mode);
      window.dispatchEvent(new CustomEvent('lichtv:appearance',{detail:mode}));
      return;
    }
    if(state.view==="native" && button.closest("#studio-sidebar") && !window.lichtvCanvasDraft.leaving())return;
    if(button.dataset.flow) return await followFlow(button.dataset.flow);
    if(button.dataset.openProject)return await canvas("open",{id:button.dataset.openProject});
    if(button.dataset.tool)return await launchTool(button.dataset.tool);
    if(button.dataset.page)return await navigate(button.dataset.page);
    if(button.dataset.view){setView(button.dataset.view);if(membership.state.user)await loadProjects();return;}
    switch(button.dataset.action){
      case "api-apply":await applyAPI();break;
      case "api-refresh":if(membership.requireLogin())await loadDeveloper();break;
      case "api-review":reviewAPI(button.dataset.application);break;
      case "new-project":createProject();break;
      case "announcement-start":setView('novels');break;
      case "announcement-close":document.body.classList.remove('studio-banner-on');$("#st-announcement").hidden=true;sessionStorage.setItem('lichtv-banner-hidden','1');break;
      case "canvas":await navigate("zealman-h3canvas");break;
      case "search":search();break;
      case "service-status":await showServiceStatus();break;
      case "menu":document.body.classList.toggle("studio-menu-open");$("#studio-mobile-menu").setAttribute("aria-expanded",String(document.body.classList.contains("studio-menu-open")));break;
      case "close-menu":document.body.classList.remove("studio-menu-open");$("#studio-mobile-menu").setAttribute("aria-expanded","false");break;
      case "account":if(membership.state.user)setView('wallet');else membership.auth();break;
    }
  } catch(error){toast(error.message);}
}
const appearanceKey = 'h3-canvas-theme';
function applyAppearance(theme, persist = true) {
  const mode = theme === 'light' ? 'light' : 'dark';
  document.documentElement.dataset.lichtvTheme = mode;
  if (persist) {
    try {localStorage.setItem(appearanceKey, mode);} catch {}
  }
  const button = $('.lc-appearance-toggle');
  if (!button) return;
  const label = mode === 'light' ? '切换深色主题' : '切换浅色主题';
  button.title = label;
  button.setAttribute('aria-label', label);
  button.querySelector('span').textContent = label;
}
window.addEventListener('lichtv:native-appearance', event => applyAppearance(event.detail));
async function start() {
  document.documentElement.classList.add("liancheng-creator");
  applyAppearance(localStorage.getItem(appearanceKey), false);
  const sidebar=document.createElement("aside");sidebar.id="studio-sidebar";sidebar.setAttribute("aria-label","工作台导航");
  const nav=(label,symbol,attrs)=>`<button class="st-nav-button" ${attrs}>${icon(symbol)}<span>${label}</span></button>`;
  sidebar.innerHTML=`<button class="st-brand" data-view="home" aria-label="LichTV 首页"><span class="st-brand-mark">Lich</span><strong>LichTV<span>AI STUDIO</span></strong></button>
  <button class="st-rail-toggle" data-action="collapse-rail" aria-label="切换导航" type="button">收起导航</button><nav><input id="st-nav-search" type="search" placeholder="查找功能…" aria-label="搜索导航">
  ${nav('首页','home','data-view="home"')}${nav('项目','folder','data-view="projects"')}${nav('批量生成板','canvas','data-action="canvas" data-page-nav="zealman-h3canvas"')}${nav('节点画布','layers','data-view="node-canvas"')}${nav('短剧工厂','layers','data-view="lab"')}${nav('视觉资产库','image','data-flow="asset-plan"')}${nav('独立生图','image','data-view="images" title="独立生图"')}
  ${nav('一键创作','sparkle','data-flow="production-run"')}
  ${nav('管理员控制台','person','data-view="members-admin" data-members-admin hidden')}
  <details class="st-nav-more" id="st-production-steps"><summary>制作流程</summary>${productionSteps.map(([view,label,symbol])=>nav(label,symbol,`data-flow="${view}"`)).join('')}</details>
  <details class="st-nav-more"><summary>更多工具</summary>${nav('任务列表','clock','data-view="member-jobs"')}${nav('视频生成','video','data-view="video-create"')}${nav('API 接入','layers','data-view="developer"')}${nav('使用指南','help','data-page="basic-tutorial"')}</details>
  <details class="st-nav-more"><summary>账号</summary>${nav('我的积分','sparkle','data-view="wallet"')}${nav('软件管理','settings','data-view="software-admin" data-software-admin hidden')}${nav('成员与任务管理','person','data-view="members-admin" data-members-admin hidden')}</details></nav>
  <footer><button type="button" class="lc-appearance-toggle" data-action="appearance">${icon("contrast")}<span></span></button><button id="st-sidebar-status" class="st-sidebar-status" aria-label="服务状态" data-action="service-status"><i></i>正在连接计算服务</button><button class="st-release-button" data-view="releases">LichTV v${escapeHTML(document.querySelector('meta[name="product-version"]')?.content||'1.0.0')} · 更新记录 →</button></footer>`;
  sidebar.querySelector('#st-nav-search').addEventListener('input',event=>{
    const query=event.target.value.trim().toLowerCase();
    sidebar.querySelectorAll('nav .st-nav-button').forEach(button=>button.classList.toggle('st-nav-filtered',!button.textContent.toLowerCase().includes(query)));
    sidebar.querySelectorAll('nav details').forEach(section=>{
      if(query)section.open=[...section.querySelectorAll('button')].some(button=>!button.hidden&&!button.classList.contains('st-nav-filtered'));
    });
  });

  const surface=document.createElement("div");surface.id="studio-surface";
  const mobile=document.createElement("button");mobile.id="studio-mobile-menu";mobile.dataset.action="menu";mobile.setAttribute("aria-label","打开导航");mobile.setAttribute("aria-expanded","false");mobile.innerHTML=icon("menu");
  const scrim=document.createElement("button");scrim.id="studio-scrim";scrim.dataset.action="close-menu";scrim.setAttribute("aria-label","关闭导航");
  document.body.append(sidebar,surface,mobile,scrim);
  applyAppearance(document.documentElement.dataset.lichtvTheme, false);
  sidebarCollapsed(localStorage.getItem('lichtv-rail-collapsed')==='1');
  if(sessionStorage.getItem('lichtv-banner-hidden')!=='1'){
    const banner=document.createElement('div');banner.id='st-announcement';
    banner.innerHTML=`<span class="ws-announcement-brand">LICHTV STUDIO</span><span>好故事，不止于文字。<b>从原著到镜头，在一个工作室继续创作。</b></span><button data-action="announcement-start">开启创作 ${icon('arrow')}</button><button class="ws-announcement-close" data-action="announcement-close" aria-label="关闭宣传栏">${icon('close')}</button>`;
    document.body.append(banner);document.body.classList.add('studio-banner-on');
  }
  document.addEventListener("click",handle);
  document.addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="k"){e.preventDefault();search();}if(e.key==="Escape"){document.body.classList.remove("studio-menu-open");$("#studio-mobile-menu").setAttribute("aria-expanded","false");}});
  document.addEventListener('click',event=>{
    if(event.target.closest('[data-lichtv-api-apply]'))setView('developer');
  });
  window.addEventListener("liancheng:page",e=>{
    if(e.detail.page==='api-docs'){
      const attach=()=>{const root=document.querySelector('#root');if(root&&!root.querySelector('[data-lichtv-api-apply]')){
        const button=document.createElement('button');button.type='button';button.className='ws-button ws-primary st-api-entry';button.dataset.lichtvApiApply='';button.textContent='申请 API Key';root.append(button);
      }};
      attach();
    }else document.querySelector('[data-lichtv-api-apply]')?.remove();
    const page=e.detail.page,previous=state.lastPage;state.lastPage=page;
    if(state.view==="native"&&previous==="zealman-h3canvas"&&page!=="zealman-h3canvas"&&state.requested!==page){
      window.lichtvDiagnostic('原生画布路由变化',page);
      if(page==='system-management'&&window.lichtvCanvasDraft.leaving()){setView("home");loadProjects();}
      return;
    }
    if(state.requested===page)state.requested=null;
    if(state.view==="native")document.querySelectorAll(".st-nav-button").forEach(el=>el.classList.toggle("is-active",el.dataset.page===page||el.dataset.pageNav===page));
  });
  window.addEventListener('lichtv:toast',event=>toast(event.detail));
  window.addEventListener('lichtv:export-project',event=>{workspace.exportProject(event.detail.projectId).catch(error=>toast(error.message));});
  setView("home");
  try{await membership.bootstrap();if(membership.state.user){await loadProjects();workspace.load().catch(error=>toast(error.message));}}catch(error){toast(error.message);}
  loadStatus();
  setInterval(loadStatus,30000);
  window.addEventListener("focus",()=>{if(state.view==='home'||state.view==='projects')loadProjects();});
}
start();
