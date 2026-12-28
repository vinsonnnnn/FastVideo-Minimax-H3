import {createImageTasks, resultImages} from '/studio-image-tasks.js';
/* Document-first creation workspace; existing GPU APIs remain authoritative. */
export function createStudioWorkspace({icon, toast, modal, refresh, go, openCanvas, openAssets, openStoryboard, projectId=()=>""}) {
  const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const state = {novels:[],scripts:[],providers:[],defaults:{},workflows:[],novel:null,script:null,
    exportProjectId:'',exportProjectTitle:'',imageMode:'local',workflow:null,workflowConfig:null,imagePrompt:'',imageRefs:[],uploadingRefs:false,imageURL:sessionStorage.getItem('lichtv-last-image')||'',
    apiImageCount:1,imageResults:[],imageStyles:[],imageStyle:'',imageStyleReady:false,appliedStyle:'',skillBusy:false,originalPrompt:null,selectedVideos:[],videos:[],manualVideos:[],videoURL:'',busy:'',imageStatus:'',draft:null,providerId:null,model:null,imageRatio:'16:9',imageQuality:'0.4',draftTitle:'LichTV短剧',draftRoot:localStorage.getItem('lichtv-draft-root')||'C:\\Users\\Administrator\\AppData\\Local\\JianyingPro\\User Data\\Projects\\com.lveditor.draft',draftRatio:'portrait',view:'home'};
  const service = '/studio-api';
  async function request(path, options={}) {
    const response = await fetch(service + path, {cache:'no-store',...options});
    let data;
    try {data=await response.json();} catch {throw new Error('工作室服务未就绪，请稍后重试');}
    if (!response.ok) throw new Error(typeof data.detail==='string'?data.detail:`请求失败（${response.status}）`);
    return data;
  }
  const json = (method, body) => ({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  const options=window.__LICHTV_RATIOS__;
  const tabs=Object.fromEntries(options.map(option=>[option.key.split(' ')[0],option.label]));
  const ratios = {'16:9':'16:9 (Widescreen)','9:16':'9:16 (Portrait Widescreen)','1:1':'1:1 (Square)'};
  const taskBoard = createImageTasks({request,json,modal,toast,edit:restoreImageJob});
  let imageTimer;
  function availableMatrix(){
    const rows=state.workflow?.size_matrix||[];
    const short=ratio=>ratio.split(' ')[0];
    return rows.map(r=>({...r,ratio:short(r.aspect_ratio)}));
  }
  function allowedRatios(){
    return state.imageMode==='api'?Object.keys(tabs):[...new Set(availableMatrix().map(r=>r.ratio))];
  }
  function allowedQualities(){
    return state.imageMode==='api'?[]:[...new Set(availableMatrix().filter(r=>r.ratio===state.imageRatio).map(r=>String(r.megapixels)))];
  }
  function sizeLabel(value){
    const size=availableMatrix().find(row=>row.ratio===state.imageRatio&&String(row.megapixels)===value);
    return size?.width?`${value} MP · ${size.width} × ${size.height}`:`${value} MP`;
  }
  function fitOptions(){
    const options=allowedRatios();
    if(!options.includes(state.imageRatio))state.imageRatio=options[0]||'';
    const sizes=allowedQualities();
    if(!sizes.includes(state.imageQuality))state.imageQuality=sizes[0]||'';
  }
  function preference(save=false){
    const id=projectId()||'standalone', key='lichtv:image-preference:'+id;
    if(save){
      localStorage.setItem(key,JSON.stringify([state.imageRatio,state.imageQuality]));
      const ratio=options.find(option=>option.key.split(' ')[0]===state.imageRatio);
      if(ratio)localStorage.setItem('lichtv-ratio-'+id,JSON.stringify(ratio.key));
    }
    if(!save&&state.imagePreference!==id){
      state.imagePreference=id;
      try {
        const shared=JSON.parse(localStorage.getItem('lichtv-ratio-'+id))?.split(' ')[0];
        [state.imageRatio,state.imageQuality]=JSON.parse(localStorage.getItem(key))||[shared||'16:9','0.4'];
      }
      catch { [state.imageRatio,state.imageQuality]=['16:9','0.4']; }
    }
    fitOptions();
  }
  const promptLimit=()=>state.imageMode==='api'?10000:20000;
  async function load() {
    const data=await request('/library');
    const previousImage=JSON.stringify(state.defaults?.image);
    Object.assign(state,data);
    if(previousImage!==JSON.stringify(data.defaults.image)){
      state.workflow=null;state.providerId='';state.model='';state.imageMode='local';
    }
    state.workflows=(await request('/production/image-workflows')).items;
    if(!state.workflows.some(w=>w.id===state.workflow?.id))state.workflow=null;
    if(!state.workflow){const selected=state.defaults.image;state.workflow=state.workflows.find(w=>selected?.provider_id==='comfyui'&&w.id===selected.model)||state.workflows.find(w=>w.id.startsWith('API-B18'))||state.workflows[0]||null;if(selected&&selected.provider_id!=='comfyui'){state.imageMode='api';state.providerId=selected.provider_id;state.model=selected.model;}}
    if(state.view==='images')preference();
    refresh();
  }
  function count(value){return Number(value||0).toLocaleString('zh-CN');}
  function heading(label,title,description,actions=''){
    return `<header class="ws-heading"><div><span class="ws-eyebrow">${label}</span><h1>${title}</h1><p>${description}</p></div><div class="ws-heading-actions">${actions}</div></header>`;
  }
  function button(label,action,symbol='plus',primary=false,extra=''){
    return `<button class="ws-button ${primary?'ws-primary':''}" data-ws-action="${action}" ${extra}>${icon(symbol)}${label}</button>`;
  }
  function empty(symbol,title,description,action=''){
    return `<div class="ws-empty"><span class="ws-empty-icon">${icon(symbol)}</span><h3>${title}</h3><p>${description}</p>${action}</div>`;
  }
  function novelView(){
    const novel=state.novel;
    return heading('STORY LIBRARY','先让一个好故事，住进来。','导入和管理原著，在准备好之后，单独进入剧本创作。',
      button('AI 写小说','generate-novel','sparkle')+imports('novel'))+
      `${importInputs('novel')}
      <section class="ws-split ws-library-layout"><aside class="ws-panel ws-library"><div class="ws-panel-title"><h2>我的原著 <span>${state.novels.length}</span></h2><span class="ws-soft">当前账号</span></div>
      <div class="ws-dropzone" data-ws-drop="novel">${icon('upload')}<strong>${state.busy==='upload'?'正在解析文档…':'拖入文件，或点击上传'}</strong><span>TXT / MD / DOCX / PDF · 最大20MiB</span></div>
      <div class="ws-document-list">${state.novels.map(n=>`<button class="ws-document ${novel?.id===n.id?'selected':''}" data-ws-action="open-novel" data-id="${n.id}"><span class="ws-document-icon">${icon('book')}</span><span><strong>${esc(n.title)}</strong><small>${count(n.characters)} 字 · ${n.chapters} 章 · ${esc(n.filename.split('.').pop().toUpperCase())}</small></span>${icon('chevron')}</button>`).join('')||'<p class="ws-list-empty">还没有上传原著</p>'}</div></aside>
      <article class="ws-panel ws-reader">${novel?`<header class="ws-reader-header"><div><span class="ws-tag">原著正文</span><h2>${esc(novel.title)}</h2><p>${count(novel.characters)} 字 · ${novel.chapters} 章</p></div><div>${button('Skill生成剧本','novel-adapt','sparkle',true)}${button('手动带入剧本 →','novel-to-script','arrow',true)}${button('删除原著','delete-novel','trash')}</div></header><pre class="ws-novel-text">${esc(novel.text)}</pre><footer class="ws-reader-footer"><span>原文和改编剧本分别保存</span>${button('移除这份原著','delete-novel','trash')}</footer>`:
        empty('book','每一个镜头，都从故事开始','上传小说后可在这里阅读原文。扫描版PDF请先识别文字。',button('选择原著文件','upload-novel','upload',true))}</article></section>`;
  }
  function sceneRows(text){
    return String(text||'').split(/\n\s*\n/).map(s=>s.trim()).filter(Boolean).map((s,i)=>({index:i+1,text:s}));
  }
  function scriptView(){
    const script=state.script;
    return heading('SCRIPT ROOM','把文字，写成看得见的场景。','原著导入与剧本创作分开；可独立写作，也可选择原著建立改编草稿。',
      button('下一步：风格 →','script-assets','arrow',true,script?'':'disabled')+imports('script')+button('新建剧本','new-script','plus',true))+
      `${importInputs('script')}<section class="ws-split ws-script-layout"><aside class="ws-panel ws-script-rail"><div class="ws-panel-title"><h2>剧本库 <span>${state.scripts.length}</span></h2></div>
      <label class="ws-label">从原著开始<select id="ws-source-novel"><option value="">选择一份已上传的小说</option>${state.novels.map(n=>`<option value="${n.id}" ${state.novel?.id===n.id?'selected':''}>${esc(n.title)}</option>`).join('')}</select></label>
      <div class="ws-rail-actions">${button('建立改编草稿','seed-script','book')}${button('Skill生成剧本','adapt-script','sparkle',false,state.busy==='adapt'?'disabled':'')}</div>
      <p class="ws-helper">已接入：家庭短剧·表情渐变与台词语气 Skill。生成剧本使用已配置的文本API；长篇按章节选取原文。</p>
      <div class="ws-document-list">${state.scripts.map(s=>`<button class="ws-document ${script?.id===s.id?'selected':''}" data-ws-action="open-script" data-id="${s.id}"><span class="ws-document-icon">${icon('script')}</span><span><strong>${esc(s.title)}</strong><small>${count(s.text.length)} 字 · ${new Date(s.updated_at).toLocaleDateString('zh-CN')}</small></span></button>`).join('')||'<p class="ws-list-empty">还没有保存的剧本</p>'}</div>
      ${button('配置文本模型','text-models','settings')}</aside>
      <article class="ws-panel ws-editor">${script?`<header class="ws-editor-header"><div class="ws-editor-title"><span class="ws-tag">${script.source_kind==='novel_copy_draft'?'原文草稿 · 待改编':script.source_kind==='creative_brief'?'创意草稿 · 待完善':script.source_kind==='editable_case_template'?'案例副本 · 可编辑':'剧本正文'}</span>${script.visual_style?`<small class="ws-tag">风格 · ${esc(script.visual_style.name)}</small>`:''}<input id="ws-script-title" aria-label="剧本名称" maxlength="120" value="${esc(script.title)}"></div><div>${button(state.busy==='save'?'保存中…':'保存剧本','save-script','save',true,state.busy==='save'?'disabled':'')}</div></header>
      <div class="ws-writing-bar"><span>场次 · 内外景 · 动作 · 对白 · 镜头建议</span><span id="ws-script-count">${count(script.text.length)} 字</span></div>
      <textarea id="ws-script-text" class="ws-script-text" spellcheck="false" placeholder="在这里写下第一场戏…">${esc(script.text)}</textarea>
      <footer class="ws-editor-footer"><div>${button('导出TXT','download-script','download')}${button('导出分镜CSV','download-scenes','grid')}${button('删除','delete-script','trash')}</div><div>${button('AI 建资产并拆分镜','script-chain','sparkle',true)}${button('手动制作','script-assets','image')}${button('分镜编辑','open-batch','grid')}</div></footer><p class="ws-helper ws-editor-tip">先建立角色、场景和道具资产图，再将剧本拆为分镜；分镜会携带已关联的参考图进入H3视频画布。</p>`:
      empty('script','给你的故事，写下第一场戏','新建空白剧本，或从左侧选取原著建立草稿。',button('新建剧本','new-script','plus',true))}</article></section>`;
  }
  function imageReferences(workflow) {
    const limit=workflow?.reference_slots||0;
    if (state.imageMode!=='local'||!limit) return '';
    const disabled=state.uploadingRefs||state.busy==='image'?'disabled':'';
    return `<section class="ws-image-references" aria-label="生图参考图">
      <div class="ws-panel-title"><strong>参考图</strong><span>${state.imageRefs.slice(0,limit).filter(Boolean).length} / ${limit} · ${workflow.reference_required?'必填':'可选'}</span></div>
      <label class="ws-button pd-file">批量上传参考图<input id="ws-image-reference" type="file" accept="image/png,image/jpeg,image/webp" multiple hidden ${disabled}></label>
      <div class="ws-image-ref-grid">${Array.from({length:limit},(_,index)=>{
        const image=state.imageRefs[index];
        return `<div class="ws-image-ref-slot"><label class="ws-image-ref-upload">${image?`<img src="${esc(image.url)}" alt="图 ${index+1}">`:'＋'}<span>图 ${index+1}${image?' · 更换':''}</span><input type="file" data-ws-image-slot="${index}" aria-label="上传图 ${index+1}" accept="image/png,image/jpeg,image/webp" hidden ${disabled}></label>
          <button class="ws-button ws-image-ref-pick" data-ws-action="image-pick" data-slot="${index}" ${disabled}>素材库</button>
          ${image?`<button class="ws-image-ref-remove" data-ws-action="image-remove" data-slot="${index}" aria-label="移除图 ${index+1}" ${disabled}>×</button>`:''}</div>`;
      }).join('')}</div>
      <small class="ws-helper">${state.uploadingRefs?'正在上传参考图…':'按图槽顺序传给工作流。更换工作流时，仅提交当前可见图槽。'}</small>
      ${workflow.reference_strength?`<label class="ws-label">参考强度 <output id="ws-image-strength-value">${state.referenceStrength??'工作流默认'}</output><input id="ws-image-strength" type="range" min="0" max="1" step="0.05" value="${state.referenceStrength??0.5}"></label><button type="button" class="ws-button" data-ws-action="image-strength-reset">恢复工作流默认强度</button>`:''}
    </section>`;
  }
  async function pickImageReference(slot) {
    const {items}=await request('/canvas/assets');
    const dialog=modal('从素材库选择图 '+(slot+1),`<div class="pd-picker">${items.map(item=>`<button type="button" class="pd-reference" data-ws-pick-ref="${esc(item.id)}"><img src="${esc(item.url)}" alt="" loading="lazy"><span class="pd-img-fallback" hidden>预览不可用</span><small>${esc(item.name)}</small></button>`).join('')||'<p>素材库还没有图片，请先上传。</p>'}</div>`);
    dialog.addEventListener('click',event=>{
      const selected=items.find(item=>item.id===event.target.closest('[data-ws-pick-ref]')?.dataset.wsPickRef);
      if(!selected)return;
      state.imageRefs[slot]=selected;dialog.close();refresh();
    });
  }
  async function uploadImageReferences(files,slot) {
    if(!files.length||state.uploadingRefs||state.busy==='image')return;
    const limit=state.workflow?.reference_slots||0;
    const available=slot===undefined?Array.from({length:limit},(_,index)=>index).filter(index=>!state.imageRefs[index]):[slot];
    if(files.length>available.length)throw Error('超过当前工作流的参考图空槽，请先移除图片');
    state.uploadingRefs=true;refresh();
    try {
      for(const [index,file] of files.entries()) {
        const body=new FormData();body.append('file',file);
        state.imageRefs[available[index]]=await request('/accounts/upload',{method:'POST',body});
      }
    } finally {state.uploadingRefs=false;refresh();}
  }
  function workflowOptions(current){
    const groups=new Map();
    for(const w of state.workflows){
      if(!groups.has(w.group))groups.set(w.group,[]);
      groups.get(w.group).push(w);
    }
    return [...groups].map(([name,items])=>`<optgroup label="${esc(name||'生图')}">${items.map(w=>`<option value="${esc(w.id)}" ${current?.id===w.id?'selected':''}>${esc(w.title||w.id)} · ${esc(w.status||'')}</option>`).join('')}</optgroup>`).join('');
  }
  function alternativeSize(current){
    return state.workflows.find(w=>w.id!==current?.id&&!w.reference_required&&(w.aspect_ratios?.length||0)>=8&&w.qualities?.length);
  }
  async function loadImageStyles(){
    const data=await request('/production/styles');
    state.imageStyles=data.items;
    if(!state.imageStyleReady){
      state.imageStyleReady=true;
      state.imageStyle=data.preferences?.style_recent?.find(id=>state.imageStyles.some(style=>style.id===id))||'';
    }
  }
  function matchStyle(){
    if(!state.imageStyle||state.imageMode!=='local'||state.workflow?.style_support||!state.workflows.length)return;
    const hasRef=state.imageRefs.some(Boolean);
    const choice=state.workflows.find(w=>w.style_support&&w.id.startsWith(hasRef?'API-B20':'API-B18'))||
      state.workflows.find(w=>w.style_support&&w.reference_required===hasRef);
    if(!choice)throw Error('没有可接收该风格提示词的工作流');
    state.workflow=choice;fitOptions();
    toast('已匹配 '+(choice.title||choice.id)+'，原提示词已保留');
  }
  function selectImageStyle(identifier){
    const prior=state.imageStyle;
    state.imageStyle=identifier;
    try{matchStyle();}catch(error){state.imageStyle=prior;throw error;}
    finally{refresh();}
  }
  function imageStylePicker(){
    const dialog=modal('选择生图风格',`<div class="ws-inline-fields"><input name="search" type="search" placeholder="搜索名称或风格特征"><select name="category" aria-label="分类"><option value="">全部分类</option>${[...new Set(state.imageStyles.map(s=>s.category))].map(name=>`<option>${esc(name)}</option>`).join('')}</select>
      <button type="button" class="ws-button" data-new-image-style>新建我的风格</button></div><div data-image-style-tiles class="dc-styles"></div>`);
    const form=dialog.querySelector('form');
    const tiles=form.querySelector('[data-image-style-tiles]');
    const paint=()=>{
      const query=form.elements.search.value.toLowerCase();
      tiles.innerHTML=state.imageStyles.filter(s=>(!form.elements.category.value||s.category===form.elements.category.value)&&
        (s.name+' '+s.prompt).toLowerCase().includes(query)).map(s=>`<button type="button" class="dc-style dc-style-select-card" data-image-style="${esc(s.id)}"><img class="dc-style-cover" src="${esc(s.preview_url)}" alt="" loading="lazy"><span class="dc-style-caption"><strong>${esc(s.name)}</strong><small>${esc(s.prompt)}</small></span></button>`).join('');
    };
    form.elements.search.addEventListener('input',paint);
    form.elements.category.addEventListener('change',paint);
    dialog.addEventListener('click',event=>{
      const option=event.target.closest('[data-image-style]');
      if(option){try{selectImageStyle(option.dataset.imageStyle);dialog.close();}catch(error){toast(error.message);}}
      if(event.target.closest('[data-new-image-style]')){
        dialog.close();
        modal('新建我的风格',`<label class="ws-label">名称<input name="name" required maxlength="60"></label><label class="ws-label">风格特征<textarea name="prompt" rows="4" required maxlength="2000"></textarea></label><footer><button class="ws-button ws-primary" type="submit">保存风格</button></footer>`,async data=>{
          const style=await request('/production/styles/custom',json('POST',Object.fromEntries(new FormData(data))));
          await loadImageStyles();selectImageStyle(style.id);
        });
      }
    });
    paint();
  }
  async function optimizeImage(custom){
    if(state.skillBusy)return;
    const original=state.imagePrompt;
    if(!original.trim())throw Error('请先填写画面描述');
    state.skillBusy=true;state.imageStatus='提交提示词优化…';refresh();
    try{
      const result=await window.lichtvRunPromptSkill('image',{prompt:original,style_id:state.imageStyle||null,custom},message=>{
        const label=document.querySelector('.ws-generation-state');if(label)label.textContent=message;
      });
      if(state.imagePrompt===original){state.originalPrompt=original;state.imagePrompt=result.content;}
      state.imageStatus='提示词优化完成';
    }catch(error){state.imageStatus=error.message;throw error;}
    finally{state.skillBusy=false;if(state.view==='images')refresh();}
  }
  function imageView(){
    const current=state.workflow;
    const providers=state.providers.filter(p=>p.kind==='image');
    const selected=state.defaults.image;
    const provider=providers.find(p=>p.id===(state.providerId||selected?.provider_id));
    return heading('VISUAL STUDIO','让角色与场景，先有一个模样。','本机ComfyUI工作流与外部API分开选择，模型来源与配置状态清晰可见。',
      button('生图任务 <span class="ws-image-job-count" hidden></span>','image-tasks','clock')+button('模型与API分组','image-models','settings'))+
      `<section class="ws-panel ws-image-studio"><div class="ws-image-toolbar"><div class="ws-segment"><button data-ws-action="image-local" class="${state.imageMode==='local'?'selected':''}">${icon('layers')}ComfyUI 工作流</button><button data-ws-action="image-api" class="${state.imageMode==='api'?'selected':''}">${icon('cloud')}API 生图</button></div><span class="ws-tag ${state.imageMode==='local'?'ws-green':''}">${state.imageMode==='local'?'本机工作流':provider?'已配置API分组':'尚未配置API'}</span></div>
      <div class="ws-image-grid"><aside class="ws-image-controls">${state.imageMode==='local'?`<label class="ws-label">选择生图工作流<select id="ws-image-workflow" ${state.uploadingRefs||state.busy==='image'?'disabled':''}>${workflowOptions(current)}</select></label><p class="ws-helper">图片任务进入 GPU 队列。生成后可在「我的图片素材」中复用。</p>`:
      `<label class="ws-label">API分组<select id="ws-image-provider"><option value="">请选择已配置分组</option>${providers.map(p=>`<option value="${p.id}" ${provider?.id===p.id?'selected':''}>${esc(p.name)}</option>`).join('')}</select></label><label class="ws-label">图像模型<select id="ws-image-model">${(provider?.models||[]).map(m=>`<option ${m===(state.model||selected?.model)?'selected':''}>${esc(m)}</option>`).join('')}</select></label>${providers.length?'':button('添加API分组','image-models','plus')}<label class="ws-label">出图数量<select id="ws-image-count">${[1,2,3,4].map(value=>`<option ${value===state.apiImageCount?'selected':''}>${value}</option>`).join('')}</select></label>`}
      <div class="ws-inline-fields"><label class="ws-label">风格<select id="ws-image-style"><option value="">沿用工作流风格</option>${state.imageStyles.map(style=>`<option value="${esc(style.id)}" ${style.id===state.imageStyle?'selected':''}>${esc(style.name)}</option>`).join('')}</select></label>${button('浏览风格','image-style-picker','sparkle')}</div>
      <div class="ws-image-task-actions">${button('Skill 优化','image-skill','sparkle',false,state.skillBusy?'disabled':'')}${button('自定义 Skill','image-custom-skill','sparkle',false,state.skillBusy||!window.lichtvPromptPresets?.image?'disabled title="未配置"':'')}${button('配置 Skill','image-skill-config','settings')}${state.originalPrompt!=null?button('恢复原描述','image-skill-undo','undo'):''}</div>
      <label class="ws-label">画面描述<textarea id="ws-image-prompt" rows="7" maxlength="${promptLimit()}" placeholder="${current?.supports_prompt===false&&state.imageMode==='local'?'固定工作流根据参考图出图':'描述人物、场景、构图与光线…'}" ${current?.supports_prompt===false&&state.imageMode==='local'?'disabled':''}>${esc(state.imagePrompt)}</textarea></label>
      <div class="ws-image-task-actions">${button('清空','image-clear','trash')}${button('撤销清空','image-undo','undo',false,state.previousImagePrompt?'':'disabled')}${button('历史和示例','image-prompts','book')}<small id="ws-image-char-count">${state.imagePrompt.length} / ${promptLimit()}</small></div>
      <div class="ws-inline-fields"><label class="ws-label">${current?.size_mode==='delivery'&&state.imageMode==='local'?'交付画幅':'画幅'}<select id="ws-image-ratio" ${allowedRatios().length?'':'disabled'}>${state.imageRatio?'':'<option value="">工作流默认</option>'}${Object.entries(tabs).filter(([value])=>allowedRatios().includes(value)).map(([value,label])=>`<option value="${value}" ${state.imageRatio===value?'selected':''}>${label}</option>`).join('')}</select></label><label class="ws-label">${current?.size_mode==='delivery'&&state.imageMode==='local'?'交付尺寸':'基础尺寸'}<select id="ws-image-quality" ${allowedQualities().length?'':'disabled'}>${state.imageQuality?'':'<option value="">模型默认</option>'}${allowedQualities().map(value=>`<option value="${value}" ${state.imageQuality===value?'selected':''}>${sizeLabel(value)}</option>`).join('')}</select></label></div>
      <p class="ws-helper">${state.imageMode==='local'?esc([current?.execution,current?.billing,current?.estimated_seconds==null?'耗时待测速':('历史约 '+current.estimated_seconds+' 秒')].filter(Boolean).join(' · ')):'外部 API 是否接受该尺寸取决于供应商。'}</p>
      ${state.imageMode==='local'&&allowedRatios().length<8&&alternativeSize(current)?`<p class="ws-helper">当前模板仅开放所列尺寸。<button type="button" class="ws-button" data-ws-action="image-switch-size" data-id="${esc(alternativeSize(current).id)}">切到 ${esc(alternativeSize(current).title)} 保留提示词</button></p>`:''}
      ${current?.size_mode==='delivery'&&state.imageMode==='local'?'<p class="ws-helper">此模板保留原采样尺寸，交付文件按所选尺寸居中裁切和缩放。</p>':''}
      ${current?.default_width&&state.imageMode==='local'?'<p class="ws-helper">模板基础默认 '+current.default_width+' × '+current.default_height+'</p>':''}
      ${imageReferences(current)}
      <button class="ws-button ws-primary ws-generate" data-ws-action="generate-image" ${state.uploadingRefs||state.busy==='image'||state.imageMode==='local'&&(!current||current.reference_required&&!state.imageRefs.slice(0,current.reference_slots).some(Boolean))?'disabled':''}>${icon('sparkle')}${state.busy==='image'?'正在生成…':'生成图像'}</button><p class="ws-helper">${state.imageMode==='local'?'生成会占用当前5090；二采或放大可能改变最终尺寸。':'外部API费用按供应商规则结算。'}</p></aside>
      <article class="ws-image-preview">${state.imageURL?`<img src="${esc(state.imageURL)}" alt="生成结果">${state.appliedStyle?`<p class="ws-helper">实际提交风格 · ${esc(state.appliedStyle)}</p>`:''}<a class="ws-button" href="${esc(state.imageURL)}" target="_blank" rel="noopener">${icon('download')}打开原图</a>${(state.imageResults?.length||state.imageURL.includes('/studio-api/'))?`<div class="ws-image-thumbnails">${state.imageResults.map((url,i)=>`<button type="button" data-ws-action="image-result" data-index="${i}" aria-label="查看结果 ${i+1}"><img src="${esc(url)}" alt="结果 ${i+1}"></button>`).join('')}</div><div class="ws-image-task-actions">${button('保存到我的图片素材','image-save','save')}${button('下载当前','image-download','download')}${button('下载本次全部','image-download-all','download',false,state.imageResults.length>1?'':'disabled')}</div>`:''}`:empty('image','把想象，变成第一张参考图','角色设定、分镜静帧、服装与场景，都可以从这里开始。')}<div class="ws-generation-state" role="status">${esc(state.imageStatus||'等待生成')}</div></article></div></section>`;
  }
  function exportView(){
    return heading('EDITING HANDOFF','让生成的镜头，走进剪辑时间线。',state.exportProjectId?'当前项目：'+esc(state.exportProjectTitle)+' · 按分镜顺序选择成片':'按选取顺序生成可编辑的剪映草稿包，保留视频素材和原音轨。',button('刷新成片','refresh-videos','refresh'))+
      `<section class="ws-split ws-export-layout"><article class="ws-panel ws-video-library"><div class="ws-panel-title"><h2>已有成片 <span>${state.videos.length}</span></h2><span class="ws-soft">已选 ${state.selectedVideos.length} / 12</span></div>
      ${state.videos.length?`<div class="ws-video-grid">${state.videos.map(v=>{const index=state.selectedVideos.indexOf(v.url);return `<button class="ws-video-card ${index>=0?'selected':''}" data-ws-action="select-video" data-url="${esc(v.url)}"><span class="ws-video-thumb">${icon('film')}<b>${index>=0?index+1:icon('plus')}</b></span><strong>${esc(v.filename)}</strong><small>${esc(v.title||'生成视频')}</small></button>`;}).join('')}</div>`:empty('film','这里会出现你已完成的镜头','先生成一个视频，再刷新成片列表。也可以粘贴本平台的视频产出路径。')}
      <div class="ws-manual-media"><input id="ws-video-url" value="${esc(state.videoURL)}" placeholder="本平台路径，例如 /output/…/镜头.mp4" aria-label="视频产出路径">${button('添加镜头','add-video','plus')}</div></article>
      <aside class="ws-panel ws-export-settings"><span class="ws-eyebrow">JIAN YING DRAFT</span><h2>导出到剪映</h2><label class="ws-label">草稿名称<input id="ws-draft-title" maxlength="80" value="${esc(state.draftTitle)}"></label>
      <label class="ws-label">本机剪映草稿目录<input id="ws-draft-root" value="${esc(state.draftRoot)}" placeholder="C:\\…\\剪映草稿目录"></label><p class="ws-helper">在剪映「设置 → 草稿位置」核对实际目录。素材路径会按此目录写入草稿。</p>
      <label class="ws-label">时间线画幅<select id="ws-draft-ratio"><option value="portrait" ${state.draftRatio==='portrait'?'selected':''}>9:16 · 1080×1920</option><option value="landscape" ${state.draftRatio==='landscape'?'selected':''}>16:9 · 1920×1080</option></select></label>
      <ol class="ws-export-steps"><li>选择镜头，按编号顺序排列</li><li>生成并下载草稿ZIP</li><li>解压，将项目文件夹复制到草稿目录</li><li>在剪映中刷新草稿列表并打开</li></ol>
      <button class="ws-button ws-primary ws-generate" data-ws-action="export-draft" ${state.busy==='export'||!state.selectedVideos.length?'disabled':''}>${icon('download')}${state.busy==='export'?'正在准备素材与草稿…':'生成剪映草稿包'}</button>
      ${state.draft?`<a class="ws-button ws-ready-download" href="${state.draft.download_url}" download>${icon('check')}下载草稿包 · ${state.draft.clips}个镜头</a><p class="ws-helper">项目文件夹：${esc(state.draft.project_folder)}</p>`:''}
      <p class="ws-export-note">云端网页无法直接写入你的电脑。此处导出可编辑草稿包；导入后的兼容性需以你的剪映专业版为准。</p></aside></section>`;
  }
  function render(view){
    state.view=view;
    return `<div class="ws-workspace">${view==='novels'?novelView():view==='scripts'?scriptView():view==='images'?imageView():exportView()}</div>`;
  }
  function imports(kind){return `<div class="ws-import-actions">${button('导入文件','import-'+kind,'upload')}${button('导入文件夹','folder-'+kind,'folder')}${button('粘贴正文','paste-'+kind,'script',true)}</div>`;}
  function importInputs(kind){return `<input type="file" id="ws-${kind}-file" accept=".txt,.md,.docx,.pdf" multiple hidden><input type="file" id="ws-${kind}-folder" accept=".txt,.md,.docx,.pdf" webkitdirectory multiple hidden>`;}
  async function importFiles(kind,allFiles,folder=false){
    const files=[...allFiles].filter(f=>/\.(txt|md|docx|pdf)$/i.test(f.name));
    if(!files.length)throw Error('请选择TXT、MD、DOCX或可提取文字的PDF');
    if(files.length>100||files.some(f=>f.size>20*1024*1024)||files.reduce((sum,f)=>sum+f.size,0)>100*1024*1024)throw Error('每批最多100份文档、总计100MiB，单文件20MiB');
    const title=folder?(files[0].webkitRelativePath.split('/')[0]):files[0].name.replace(/\.[^.]+$/,'');
    modal('导入'+(kind==='novel'?'小说':'剧本'),`<p class="ws-helper">已选择 ${files.length} 份文档，按文件名中的数字顺序导入。${allFiles.length-files.length?'已跳过 '+(allFiles.length-files.length)+' 个不支持的文件。':''}</p><label class="ws-label">导入方式<select name="mode"><option value="merge" ${kind==='novel'?'selected':''}>按章节顺序合并为一份</option><option value="separate" ${kind==='script'?'selected':''}>每个文件单独保存</option></select></label><label class="ws-label">合并后的名称<input name="title" maxlength="120" value="${esc(title)}"></label><ul class="ws-import-preview">${files.slice(0,12).map(f=>`<li>${esc(f.webkitRelativePath||f.name)}</li>`).join('')}</ul><footer><button type="submit" class="ws-button ws-primary">确认导入</button></footer>`,async form=>{
      const body=new FormData();body.append('kind',kind);body.append('mode',form.elements.mode.value);body.append('title',form.elements.title.value);for(const file of files)body.append('files',file,file.webkitRelativePath||file.name);
      const result=await request('/documents/import',{method:'POST',body});
      if(kind==='novel')state.novel=result.items[0];else state.script=result.items[0];await load();go(kind==='novel'?'novels':'scripts');toast(`已导入 ${result.files} 份文件，保存为 ${result.imported} 份${kind==='novel'?'小说':'剧本'}`);
    });
  }
  function paste(kind){modal('粘贴'+(kind==='novel'?'小说':'剧本'),`<label class="ws-label">名称<input name="title" required maxlength="120" placeholder="输入作品名称"></label><label class="ws-label">正文<textarea name="text" rows="14" required maxlength="${kind==='novel'?2000000:500000}" placeholder="直接粘贴完整正文；小说最多200万字，剧本最多50万字。"></textarea></label><footer><button type="submit" class="ws-button ws-primary">保存${kind==='novel'?'小说':'剧本'}</button></footer>`,async form=>{const item=await request('/documents/paste',json('POST',{kind,title:form.elements.title.value,text:form.elements.text.value}));if(kind==='novel')state.novel=item;else state.script=item;await load();go(kind==='novel'?'novels':'scripts');toast('正文已保存');});}
  async function adaptDialog(){
    if(!state.novel)throw Error('请先选择原著');
    const selected=state.stage_models?.script||state.defaults.text;if(!selected){modelDialog('text');toast('请配置文本模型并设为默认，再用 Skill 改编',true);return;}
    const length=state.novel.text.length;
    const styles=await styleChoices();
    const dialog=modal('Skill · 小说生成剧本',`<p class="ws-skill-badge">家庭短剧 · 表情渐变与台词语气</p><p class="ws-helper">已读取Skill原文与表演参考。保留人物关系与剧情因果，强调倾听反应、自然语气与情绪连续性。使用模型：${esc(selected.model)}。参数超限时会自动修正并提醒，输出截断时自动缩减集数/原文重试。</p>${styles}<label class="ws-label">自定义编剧 Skill（可选）<textarea name="custom_skill" maxlength="3000" rows="3"></textarea></label><div class="ws-inline-fields"><label class="ws-label">原文起始字（含）<input name="start" type="number" min="1" max="${length}" value="1" required></label><label class="ws-label">原文结束字（含）<input name="end" type="number" min="1" max="${length}" value="${Math.min(30000,length)}" required></label></div><p class="ws-helper">全文 ${count(length)} 字；每批最多3万字，长篇可按章节或范围分批改编。</p><div class="ws-inline-fields"><label class="ws-label">本批集数<input name="episodes" type="number" min="1" max="10" value="1" required></label><label class="ws-label">每集目标秒数<input name="seconds" type="number" min="15" max="300" value="90" required></label></div><p class="ws-helper" data-adapt-notice hidden></p><label class="ws-label">改编要求<textarea name="instructions" rows="3" maxlength="4000" placeholder="例如保留原剧情，强化母亲强撑后的失望与儿子的倾听反应"></textarea></label><footer><button type="submit" class="ws-button ws-primary">调用文本模型生成剧本</button></footer>`,async form=>{
      const {values,notes}=normalizeAdapt(true);
      if(notes.length)toast('已自动修正参数：'+notes.join('；'));
      const result=await request('/adapt',json('POST',{novel_id:state.novel.id,provider_id:selected.provider_id,model:selected.model,skill_id:'family-drama-expressive-script',style_id:form.elements.style_id.value||null,custom_skill:form.elements.custom_skill.value,source_start:values.start-1,source_end:values.end,episodes:values.episodes,episode_seconds:values.seconds,instructions:form.elements.instructions.value}));
      state.script=result;await load();go('scripts');
      const allNotes=[...notes,...(result.adjustments||[])];
      toast(allNotes.length?'剧本已生成（'+allNotes.join('；')+'）':'剧本已生成并关联原著，可继续建立资产图');
    });
    const form=dialog.querySelector('form'),fields=form.elements,noticeEl=form.querySelector('[data-adapt-notice]');
    form.noValidate=true;
    const clampInt=(raw,min,max,fallback)=>{const n=Math.round(Number(raw));return Number.isFinite(n)?Math.max(min,Math.min(max,n)):fallback;};
    const normalizeAdapt=(writeBack=true)=>{
      const notes=[];
      const rawStart=String(fields.start.value??'').trim();
      const start=clampInt(rawStart,1,Math.max(1,length),1);
      if(String(start)!==rawStart)notes.push(`原文起始字已修正为 ${start}`);
      const rawEnd=String(fields.end.value??'').trim();
      let end=clampInt(rawEnd,start,Math.max(start,length),Math.min(length,start+29999));
      if(end-start+1>30000){
        end=Math.min(length,start+29999);
        notes.push(`单次原文上限 30,000 字，结束字已自动调整为 ${end}`);
      }else if(String(end)!==rawEnd){
        notes.push(`原文结束字已修正为 ${end}`);
      }
      const rawEp=String(fields.episodes.value??'').trim();
      const episodes=clampInt(rawEp,1,10,1);
      if(String(episodes)!==rawEp)notes.push(`本批集数已修正为 ${episodes}（允许 1–10）`);
      const rawSec=String(fields.seconds.value??'').trim();
      const seconds=clampInt(rawSec,15,300,90);
      if(String(seconds)!==rawSec)notes.push(`每集目标秒数已修正为 ${seconds} 秒（允许 15–300 秒）`);
      if(writeBack){
        fields.start.value=String(start);fields.end.value=String(end);
        fields.episodes.value=String(episodes);fields.seconds.value=String(seconds);
      }
      if(noticeEl){
        noticeEl.hidden=!notes.length;
        noticeEl.textContent=notes.length?'已自动修正参数：'+notes.join('；'):'';
      }
      return {values:{start,end,episodes,seconds},notes};
    };
    ['start','end','episodes','seconds'].forEach(name=>fields[name]?.addEventListener('change',()=>normalizeAdapt(true)));
  }
  async function saveScript(){
    if(!state.script)return;
    state.busy='save';refresh();
    try {state.script=await request('/scripts/'+state.script.id,json('PUT',{title:state.script.title,text:state.script.text,novel_id:state.script.novel_id}));await load();toast('剧本已保存');}
    finally {state.busy='';refresh();}
  }
  async function continueNovel(force=false){
    if(!state.novel)throw Error('请先选择一份小说');
    const finish=async body=>{const result=await request('/novels/'+state.novel.id+'/continue',json('POST',{...body,force_new:force}));state.script=result.script;await load();go('scripts');toast(result.created?'原文已带入草稿，可手动改编或配置文本模型':'已打开这份原著关联的剧本');};
    if(!force&&state.scripts.some(s=>s.novel_id===state.novel.id)){await finish({});return;}
    if(state.novel.text.length>500000){modal('选择带入剧本的原文范围',`<p class="ws-helper">原著超过单份剧本50万字，请明确选择范围；不会自动截断。</p><label class="ws-label">从第几个字开始<input name="start" type="number" min="1" value="1" required></label><label class="ws-label">到第几个字<input name="end" type="number" min="1" max="${state.novel.text.length}" value="30000" required></label><footer><button type="submit" class="ws-button ws-primary">带入所选原文</button></footer>`,async form=>finish({source_start:Number(form.elements.start.value)-1,source_end:Number(form.elements.end.value)}));return;}
    await finish({});
  }
  async function styleChoices(){
    const {items}=await request('/production/styles');
    return `<label class="ws-label">剧本风格<select name="style_id"><option value="">稍后选风格</option>${items.map(style=>`<option value="${esc(style.id)}">${esc(style.name)}</option>`).join('')}</select></label>`;
  }
  async function createScript(novel=null){
    if(novel){state.novel=novel;await continueNovel(true);return;}
    const options=await styleChoices();
    modal('新建剧本',`<label class="ws-label">剧本名称<input name="title" required maxlength="120" value="未命名剧本"></label>${options}<footer><button type="submit" class="ws-button ws-primary">创建剧本</button></footer>`,async form=>{
      state.script=await request('/scripts',json('POST',{title:form.elements.title.value,text:'',novel_id:null,style_id:form.elements.style_id.value||null}));
      await load();go('scripts');
    });
  }
  function downloadText(filename,text,type='text/plain;charset=utf-8'){
    const url=URL.createObjectURL(new Blob([text],{type}));const a=document.createElement('a');a.href=url;a.download=filename;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  const deepseekModels={'deepseek-flash':'1M 上下文 · 高峰 ¥2 输入 / ¥8 输出（每百万 Token，输入未命中缓存）· 日常润色，支持图片',
    'deepseek-v4-pro':'1M 上下文 · 高峰 ¥9 输入 / ¥27 输出（每百万 Token，输入未命中缓存）· 复杂剧本，纯文本'};
  function modelDialog(kind){
    let group, choice;
    const dialog=modal(kind==='image'?'选择默认图片模型':'选择文本模型',`<div class="ws-model-dialog"><p role="status">正在读取模型列表…</p></div>`);
    dialog.classList.add('ws-model-modal');dialog.querySelector('form').addEventListener('submit',event=>event.preventDefault());
    const container=dialog.querySelector('.ws-model-dialog');
    function paint(){
      const providers=state.providers.filter(p=>p.kind===kind);
      const provider=providers.find(p=>p.id===group);
      const models=group==='comfyui'?state.workflows.map(w=>({id:w.id,label:w.name||w.id})):provider?.models.map(m=>({id:m,label:m}))||[];
      container.innerHTML=`<p class="ws-helper">共享文本模型仅在主动选择后使用。<button type="button" class="ws-button" data-cx-config="${kind}">系统与接口设置 · 用量与备用线路</button></p><div class="ws-model-layout"><nav class="ws-model-groups">${kind==='image'?`<button type="button" data-group="comfyui" class="${group==='comfyui'?'selected':''}">${icon('layers')}本机ComfyUI <small>${state.workflows.length}个工作流</small></button>`:''}${providers.map(p=>`<button type="button" data-group="${p.id}" class="${group===p.id?'selected':''}">${icon('cloud')}${esc(p.name)}<small>${p.models.length}个模型 · ${p.configured?'已存密钥':'未存密钥'}</small></button>`).join('')}<button type="button" data-add-provider>${icon('plus')}添加API分组</button></nav><div class="ws-model-options"><div class="ws-model-search"><input placeholder="搜索模型名称…" aria-label="搜索模型">${provider&&!provider.shared?'<button type="button" data-refresh-models>拉取模型</button>':''}</div><div class="ws-model-list">${models.map(m=>`<button type="button" data-model="${esc(m.id)}" class="${m.id===choice?'selected':''}"><span>${icon(group==='comfyui'?'layers':'cloud')}</span><strong>${esc(m.label)}</strong><small>${group==='comfyui'?'本机工作流 · 占用5090':deepseekModels[m.id]||'外部 API · 以供应商计费为准'}</small>${m.id===choice?icon('check'):''}</button>`).join('')||'<div class="ws-list-empty">这个分组没有模型。请添加模型ID或点击拉取模型。</div>'}</div>${provider&&!provider.shared?'<button type="button" class="ws-remove-provider" data-remove-provider>删除这个API分组</button>':''}</div></div><button type="button" class="ws-button ws-primary ws-model-confirm" data-confirm-model ${!choice?'disabled':''}>设为默认分组和模型</button>`;
      container.querySelectorAll('[data-group]').forEach(button=>button.onclick=()=>{group=button.dataset.group;choice='';paint();});
      container.querySelectorAll('[data-model]').forEach(button=>button.onclick=()=>{choice=button.dataset.model;paint();});
      container.querySelector('.ws-model-search input').oninput=event=>container.querySelectorAll('[data-model]').forEach(button=>button.hidden=!button.textContent.toLowerCase().includes(event.target.value.toLowerCase()));
      container.querySelector('[data-add-provider]').onclick=()=>{dialog.close();providerDialog(kind);};
      const fetchModels=container.querySelector('[data-refresh-models]');
      if(fetchModels)fetchModels.onclick=async()=>{fetchModels.disabled=true;try{await request('/providers/'+group+'/models',{method:'POST'});await load();choice='';paint();}catch(error){toast(error.message);fetchModels.disabled=false;}};
      const remove=container.querySelector('[data-remove-provider]');
      if(remove)remove.onclick=async()=>{if(!confirm('删除此API分组和保存的密钥？'))return;await request('/providers/'+group,{method:'DELETE'});await load();group=kind==='image'?'comfyui':null;choice='';paint();};
      container.querySelector('[data-confirm-model]').onclick=async()=>{try{await request('/defaults',json('PUT',{kind,provider_id:group,model:choice}));if(kind==='image'){state.providerId=group;state.model=choice;state.imageMode=group==='comfyui'?'local':'api';if(group==='comfyui')state.workflow=state.workflows.find(w=>w.id===choice);}await load();dialog.close();toast('默认模型已保存');}catch(error){toast(error.message);}};
    }
    const requests=[request('/library')];
    if(kind==='image')requests.push(request('/production/image-workflows'));
    Promise.all(requests).then(([library,workflows])=>{
      if(!dialog.open)return;
      state.providers=library.providers;
      state.defaults=library.defaults;
      if(workflows)state.workflows=workflows.items;
      group=state.defaults[kind]?.provider_id||(kind==='image'?'comfyui':state.providers.find(p=>p.kind===kind)?.id);
      choice=state.defaults[kind]?.model||'';
      paint();
    }).catch(error=>{
      if(dialog.open)container.textContent='无法读取模型列表，请关闭后重试。'+error.message;
    });
  }
  function providerDialog(kind){
    const dialog=modal('添加'+(kind==='image'?'图像':'文本')+'API分组',`<p class="ws-dialog-intro">接口需兼容 ${kind==='image'?'images/generations':'chat/completions'}。填写供应商实际提供的地址和模型ID。</p><label class="ws-label">分组名称<input name="name" required maxlength="60" placeholder="例如：我的图像API"></label><label class="ws-label">API基础地址<input name="base_url" type="url" required placeholder="https://供应商域名/v1"></label><label class="ws-label">API Key<input name="api_key" type="password" autocomplete="new-password" placeholder="仅保存在服务端，不在列表中返回"></label><label class="ws-label">模型ID（每行一个）<textarea name="models" rows="3" placeholder="填写你有权限使用的模型ID，或保存后拉取列表"></textarea></label><footer><button type="submit" class="ws-button ws-primary">保存API分组</button></footer>`,async form=>{
      await request('/providers',json('POST',{name:form.elements.name.value,kind,base_url:form.elements.base_url.value.trim(),api_key:form.elements.api_key.value.trim(),models:form.elements.models.value.split(/[\n,]/).map(x=>x.trim()).filter(Boolean)}));await load();setTimeout(()=>modelDialog(kind),50);
    });
    dialog.classList.add('ws-provider-dialog');
  }
  async function localGenerate(){
    const workflow=state.workflow;
    if(!workflow)throw Error('请先选择生图工作流');
    const images=Array.from({length:Math.min(state.imageRefs.length,workflow.reference_slots||0)},(_,i)=>state.imageRefs[i]?.url||'');
    while(images.length&&!images.at(-1))images.pop();
    if(workflow.reference_required&&!images.some(Boolean))throw Error('此工作流需要先上传参考图片');
    preference();
    const body={workflow_id:workflow.id,style_id:state.imageStyle||null,prompt:workflow.supports_prompt===false?'依参考图套用固定工作流':state.imagePrompt,images,
      ...(projectId()?{project_id:projectId()}:{}),
      ...(state.imageRatio?{aspect_ratio:ratios[state.imageRatio]||state.imageRatio}:{}),
      ...(state.imageQuality?{megapixels:Number(state.imageQuality)}:{}),
      ...(workflow.reference_strength&&state.referenceStrength!=null?{reference_strength:state.referenceStrength}:{})};
    const fingerprint=JSON.stringify(body);
    if(state.imageSubmission?.fingerprint!==fingerprint)state.imageSubmission={fingerprint,key:globalThis.crypto.randomUUID?.()||Date.now()+'-'+Math.random().toString(36).slice(2)};
    const task=await request('/accounts/jobs',json('POST',{...body,idempotency_key:state.imageSubmission.key}));
    state.imageSubmission=null;
    state.lastImageJob=task.id;
    state.imageStatus='已提交，可继续编辑下一张图片。进度见「生图任务」。';
  }
  function displayImageJob(job){
    state.appliedStyle=job.context?.image_style||'';
    state.imageResults=resultImages(job.result);
    state.imageURL=state.imageResults[0]||'';
    state.imageContext=job.context||{};
    if(state.imageURL)sessionStorage.setItem('lichtv-last-image',state.imageURL);
    state.imageStatus=state.imageURL?'图像已生成':job.error||'任务已结束，未返回图片';
  }
  async function pollImages(){
    if(state.view!=='images')return;
    const items=await taskBoard.load();
    const job=items.find(item=>item.id===state.lastImageJob);
    if(job&&['done','failed','cancelled'].includes(job.status)){
      state.lastImageJob=null;displayImageJob(job);
      const status=document.querySelector('.ws-generation-state');
      if(status)status.textContent=state.imageStatus;
      if(document.activeElement?.id==='ws-image-prompt'){
        document.activeElement.addEventListener('blur',()=>{if(state.view==='images')refresh();},{once:true});
      }else refresh();
    }
  }
  const apiImageSizes={'16:9':'1536x1024','9:16':'1024x1536','1:1':'1024x1024',
    '4:3':'1024x768','3:4':'768x1024','2:3':'1024x1536','3:2':'1536x1024','21:9':'1792x768'};
  async function restoreImageJob(job,action){
    if(state.view!=='images'){go('images');await Promise.all([load(),loadImageStyles()]);}
    if(action==='result'){displayImageJob(job);refresh();return;}
    const params=job.parameters||{};
    if(job.context?.image_external){
      if(!state.providers.some(p=>p.id===params.provider_id&&p.models.includes(params.model)))throw Error('请先恢复历史任务使用的 API 分组和模型');
      state.imageMode='api';state.providerId=params.provider_id;state.model=params.model;state.apiImageCount=params.count||1;
    }else{
      const workflow=state.workflows.find(w=>w.id===job.workflow);
      if(!workflow)throw Error('历史任务使用的工作流当前不可用');
      state.imageMode='local';state.workflow=workflow;
    }
    state.imagePrompt=params.prompt||'';
    state.imageRatio=params.aspect_ratio?.split(' ')[0]||Object.keys(apiImageSizes).find(key=>apiImageSizes[key]===params.size)||'';
    state.imageQuality=params.megapixels==null?'':String(params.megapixels);
    state.referenceStrength=params.reference_strength;
    state.imageStyle=params.style_id||'';
    if(state.imageStyle&&!state.imageStyles.some(style=>style.id===state.imageStyle)){
      state.imageStyle='';
      if(action==='retry')throw Error('原风格已移除，请重新选择后生成');
      toast('原风格已移除，请重新选择',true);
    }
    state.imageRefs=(params.images?.length?params.images:params.image?[params.image]:[]).map(url=>url?{url}:null);
    fitOptions();refresh();
    if(action==='retry')await generateImage();
    else toast('已恢复提示词、参数和参考图，可继续编辑');
  }
  async function generateImage(){
    if(state.busy==='image'||state.uploadingRefs)return;
    if(state.imageMode==='local')matchStyle();
    if(!state.imagePrompt.trim()&&(state.imageMode==='api'||state.workflow?.supports_prompt!==false))throw Error('请先填写画面描述');
    if(state.imagePrompt.length>promptLimit())throw Error('提示词超过当前模型允许的字符数');
    state.busy='image';state.imageStatus='正在提交生成任务…';refresh();
    try{
      if(state.imageMode==='local')await localGenerate();
      else{
        const providerId=state.providerId||state.defaults.image?.provider_id;
        const model=state.model||document.querySelector('#ws-image-model')?.value||state.defaults.image?.model;
        if(!providerId||!model)throw Error('请先配置API分组并选择图像模型');
        const size=apiImageSizes[state.imageRatio]||apiImageSizes['1:1'];
        const project_id=projectId()||undefined;
        const result=await request('/image',json('POST',{provider_id:providerId,model,prompt:state.imagePrompt,size,project_id,
          aspect_ratio:state.imageRatio||null,count:state.apiImageCount,style_id:state.imageStyle||null}));
        state.appliedStyle=result.image_style||'';
        state.imageURL=result.url;
        state.imageResults=(result.items||[result]).map(item=>item.url);
        if(project_id){
          const files=await fetch('/api/h3-canvas').then(response=>response.json()).catch(()=>null);
          state.imageContext={project_title:files?.files?.canvas?.projects?.find(project=>project.id===project_id)?.title};
        }else state.imageContext={};
        state.lastImageJob=null;
        sessionStorage.setItem('lichtv-last-image',state.imageURL);state.imageStatus='图像已生成';
      }
    }catch(error){state.imageStatus=error.message;throw error;}
    finally{state.busy='';refresh();pollImages().catch(()=>{});}
  }
  async function imagePrompts(){
    const items=await taskBoard.load();
    const examples=['人物设定图，角色正面、侧面和背面，统一服装和配色，纯色背景。','环境概念图，雨后的老街，暖色窗光，固定机位，广角构图。','道具设定，带磨损的黄铜钥匙，近景，柔光，纯色背景。'];
    const history=[...new Set(items.filter(job=>!job.seconds).map(job=>job.parameters?.prompt).filter(Boolean))].slice(0,20);
    const prompts=[...examples,...history];
    const dialog=modal('提示词示例和历史',prompts.map((prompt,index)=>`<button type="button" class="ws-button ws-history-prompt" data-ws-prompt="${index}">${index<examples.length?'示例':'历史'} · ${esc(prompt.slice(0,180))}</button>`).join(''));
    dialog.addEventListener('click',event=>{
      const index=event.target.closest('[data-ws-prompt]')?.dataset.wsPrompt;
      if(index===undefined)return;
      state.imagePrompt=prompts[Number(index)];dialog.close();refresh();
    });
  }
  async function imageOutput(action){
    const images=action==='image-download'||!state.imageResults.length?[state.imageURL]:state.imageResults;
    if(!images?.length)throw Error('暂无可保存的生成结果');
    const body={images,title:state.imageContext?.project_title||'LichTV 生图',shot:state.imageContext?.label||''};
    if(action==='image-save'){
      const result=await request('/image-jobs/save',json('POST',body));
      toast('已在「我的图片素材」中保留 '+result.items.length+' 张图');return;
    }
    const response=await fetch(service+'/image-jobs/download',json('POST',body));
    if(!response.ok)throw Error((await response.json()).detail||'下载失败');
    const filename=decodeURIComponent(response.headers.get('content-disposition')?.split("UTF-8''").at(-1)||'LichTV');
    const blob=await response.blob();
    if(window.showSaveFilePicker&&window.isSecureContext){
      try {const file=await window.showSaveFilePicker({suggestedName:filename});const writer=await file.createWritable();await writer.write(blob);await writer.close();return;}
      catch(error){if(error.name==='AbortError')return;}
    }
    const url=URL.createObjectURL(blob), link=document.createElement('a');
    link.download=filename;link.href=url;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async function refreshVideos(){const found=(await request(state.exportProjectId?'/production/projects/'+state.exportProjectId+'/videos':'/videos')).items;const seen=new Set();state.videos=[...state.manualVideos,...found].filter(item=>{if(seen.has(item.url))return false;seen.add(item.url);return true;});refresh();}
  async function action(name,element){
    switch(name){
      case 'upload-novel':
      case 'import-novel':document.querySelector('#ws-novel-file').click();break;
      case 'import-script':document.querySelector('#ws-script-file').click();break;
      case 'folder-novel':document.querySelector('#ws-novel-folder').click();break;
      case 'folder-script':document.querySelector('#ws-script-folder').click();break;
      case 'generate-novel': {
        if(!state.stage_models?.novel&&!state.defaults.text){modelDialog('text');toast('保存并设为默认后，即可生成小说',true);break;}
        modal('AI 写小说',`<label class="ws-label">标题（可选）<input name="title" maxlength="120"></label><label class="ws-label">故事创意<textarea name="idea" rows="6" maxlength="4000" required placeholder="写下人物、冲突与结局方向"></textarea></label><footer><button class="ws-button ws-primary" type="submit">生成并保存小说</button></footer>`,async form=>{
          state.novel=await request('/novels/generate',json('POST',{title:form.elements.title.value,idea:form.elements.idea.value}));
          await load();go('novels');toast('小说已保存，可继续改编剧本');
        });break;
      }
      case 'paste-novel':paste('novel');break;
      case 'paste-script':paste('script');break;
      case 'novel-adapt':await adaptDialog();break;
      case 'open-novel':state.novel=await request('/novels/'+element.dataset.id);refresh();break;
      case 'delete-novel':if(confirm('删除这份原著？已有剧本和项目保留，并解除原著关联。')){await request('/novels/'+state.novel.id+'?detach=true',{method:'DELETE'});state.novel=null;await load();refresh();toast('原著已删除，已有剧本与项目已保留');}break;
      case 'novel-to-script':await continueNovel();break;
      case 'new-script':await createScript();break;
      case 'seed-script':{const id=document.querySelector('#ws-source-novel').value;if(!id)throw new Error('请先选择一份原著');state.novel=await request('/novels/'+id);await createScript(state.novel);break;}
      case 'open-script':state.script={...state.scripts.find(s=>s.id===element.dataset.id)};refresh();break;
      case 'save-script':await saveScript();break;
      case 'delete-script':if(confirm('删除当前剧本？')){await request('/scripts/'+state.script.id,{method:'DELETE'});state.script=null;await load();}break;
      case 'download-script':downloadText(state.script.title+'.txt',state.script.text);break;
      case 'download-scenes':{const rows=sceneRows(state.script.text);const cell=s=>'"'+String(s).replaceAll('"','""')+'"';downloadText(state.script.title+'-分镜.csv','\uFEFF序号,镜头描述,建议秒数\n'+rows.map(row=>[row.index,cell(row.text),5].join(',')).join('\n'),'text/csv;charset=utf-8');break;}
      case 'script-chain':{
        if(!state.script?.text.trim())throw Error('请先填写剧本正文');
        await saveScript();
        const {project}=await request('/canvas/import-script',json('POST',{script_id:state.script.id}));
        if(project.storyboard_ready)throw Error('该项目已有正式分镜，请从分镜页明确选择是否重新生成');
        const key=globalThis.crypto?.randomUUID?.()||'script-chain-'+Date.now();
        modal('从剧本自动建立资产和分镜',`<p class="ws-helper">来源：${esc(state.script.title)}。先提取人物、场景、道具，再安排分镜并关联资产条目。可选先生成缺失的资产图，再进入分镜。</p><label class="ws-helper"><input type="checkbox" name="asset_images"> 先生成缺失的资产图</label>${project.visual_style?'':await styleChoices()}<label class="ws-label">自定义资产 Skill（可选）<textarea name="asset_skill" maxlength="3000" rows="2"></textarea></label><label class="ws-label">自定义分镜 Skill（可选）<textarea name="storyboard_skill" maxlength="3000" rows="2"></textarea></label><footer><button type="submit" class="ws-button ws-primary">启动后台制作</button></footer>`,async form=>{
          await request('/production/runs',json('POST',{project_id:project.id,style_id:project.visual_style?.id||form.elements.style_id?.value||'cinematic',
            stop_after:'storyboard',render_asset_images:form.elements.asset_images.checked,asset_skill:form.elements.asset_skill.value,storyboard_skill:form.elements.storyboard_skill.value,idempotency_key:key}));
          go('production-run');
        });break;
      }
      case 'script-assets':
      case 'open-batch':{if(!state.script)throw Error('请先选择剧本');await saveScript();const result=await request('/canvas/import-script',json('POST',{script_id:state.script.id}));if(name==='script-assets')await openAssets(state.script.id);else await openStoryboard(state.script.id);break;}
      case 'text-models':modelDialog('text');break;
      case 'image-style-picker':await loadImageStyles();imageStylePicker();break;
      case 'image-skill':await optimizeImage(false);break;
      case 'image-custom-skill':await optimizeImage(true);break;
      case 'image-skill-config':await window.lichtvOpenPromptSkill('image');break;
      case 'image-skill-undo':state.imagePrompt=state.originalPrompt;state.originalPrompt=null;refresh();break;
      case 'image-models':modelDialog('image');break;
      case 'image-pick':await pickImageReference(Number(element.dataset.slot));break;
      case 'image-remove':state.imageRefs[Number(element.dataset.slot)]=null;refresh();break;
      case 'image-switch-size':state.workflow=state.workflows.find(w=>w.id===element.dataset.id);fitOptions();refresh();break;
      case 'image-local':state.imageMode='local';fitOptions();refresh();break;
      case 'image-api':state.imageMode='api';fitOptions();refresh();break;
      case 'image-tasks':taskBoard.open();break;
      case 'image-strength-reset':state.referenceStrength=null;refresh();break;
      case 'image-result':state.imageURL=state.imageResults[Number(element.dataset.index)];refresh();break;
      case 'image-save':
      case 'image-download':
      case 'image-download-all':await imageOutput(name);break;
      case 'image-clear':state.previousImagePrompt=state.imagePrompt;state.imagePrompt='';refresh();break;
      case 'image-undo':state.imagePrompt=state.previousImagePrompt;state.previousImagePrompt='';refresh();break;
      case 'image-prompts':await imagePrompts();break;
      case 'generate-image':await generateImage();break;
      case 'adapt-script':{const id=document.querySelector('#ws-source-novel').value;if(!id)throw Error('请先选择原著');state.novel=await request('/novels/'+id);await adaptDialog();break;}
      case 'refresh-videos':await refreshVideos();break;
      case 'select-video':{const url=element.dataset.url;const index=state.selectedVideos.indexOf(url);if(index>=0)state.selectedVideos.splice(index,1);else if(state.selectedVideos.length<12)state.selectedVideos.push(url);else throw new Error('单次最多导出12个镜头');state.draft=null;refresh();break;}
      case 'add-video':{const url=state.videoURL.trim();if(!url.startsWith('/output/')&&!url.startsWith('/api/comfy/view?'))throw new Error('请粘贴当前面板的 /output/ 路径或产出预览地址');if(!state.videos.some(v=>v.url===url)){const clip={url,filename:decodeURIComponent(url.split('?')[0].split('/').pop()),title:'手动加入的成片'};state.manualVideos.unshift(clip);state.videos.unshift(clip);}state.videoURL='';if(state.selectedVideos.length<12&&!state.selectedVideos.includes(url))state.selectedVideos.push(url);refresh();break;}
      case 'export-draft':{const draftRoot=state.draftRoot.trim();const title=state.draftTitle.trim();const landscape=state.draftRatio==='landscape';localStorage.setItem('lichtv-draft-root',draftRoot);state.busy='export';refresh();try{state.draft=await request('/drafts',json('POST',{title,urls:state.selectedVideos,draft_root:draftRoot,width:landscape?1920:1080,height:landscape?1080:1920}));toast('草稿包已准备好，点击下载后按说明复制到剪映目录');}finally{state.busy='';refresh();}break;}
    }
  }
  document.addEventListener('click',event=>{
    const target=event.target.closest('[data-ws-action]');
    if(target){event.preventDefault();action(target.dataset.wsAction,target).catch(error=>toast(error.message));}
    if(event.target.closest('[data-ws-drop="novel"]'))document.querySelector('#ws-novel-file')?.click();
  });
  document.addEventListener('input',event=>{
    if(event.target.id==='ws-script-title'&&state.script)state.script.title=event.target.value;
    if(event.target.id==='ws-script-text'&&state.script){state.script.text=event.target.value;const counter=document.querySelector('#ws-script-count');if(counter)counter.textContent=count(event.target.value.length)+' 字';}
    if(event.target.id==='ws-image-prompt'){state.imagePrompt=event.target.value;document.querySelector('#ws-image-char-count').textContent=state.imagePrompt.length+' / '+promptLimit();}
    if(event.target.id==='ws-image-strength'){state.referenceStrength=Number(event.target.value);document.querySelector('#ws-image-strength-value').textContent=state.referenceStrength;}
    if(event.target.id==='ws-draft-root')state.draftRoot=event.target.value;
    if(event.target.id==='ws-draft-title')state.draftTitle=event.target.value;
    if(event.target.id==='ws-video-url')state.videoURL=event.target.value;
  });
  document.addEventListener('change',async event=>{
    try{
      for(const kind of ['novel','script'])for(const type of ['file','folder'])if(event.target.id===`ws-${kind}-${type}`)await importFiles(kind,event.target.files,type==='folder');
      if(event.target.id==='ws-image-workflow'){state.workflow=state.workflows.find(w=>w.id===event.target.value);
        if(!state.workflow?.style_support)state.imageStyle='';state.referenceStrength=null;state.imagePreference=null;preference();refresh();}
      if(event.target.id==='ws-image-provider'){state.providerId=event.target.value;state.model=null;refresh();}
      if(event.target.id==='ws-image-count')state.apiImageCount=Number(event.target.value);
      if(event.target.id==='ws-image-model')state.model=event.target.value;
      if(event.target.id==='ws-image-style')selectImageStyle(event.target.value);
      if(event.target.id==='ws-image-ratio'){state.imageRatio=event.target.value;fitOptions();preference(true);refresh();}
      if(event.target.id==='ws-image-quality'){state.imageQuality=event.target.value;preference(true);}
      if(event.target.id==='ws-draft-ratio')state.draftRatio=event.target.value;
      if(event.target.id==='ws-image-reference'||event.target.dataset.wsImageSlot!==undefined){
        await uploadImageReferences([...event.target.files],event.target.dataset.wsImageSlot===undefined?undefined:Number(event.target.dataset.wsImageSlot));
      }
    }catch(error){toast(error.message);}
  });
  document.addEventListener('dragover',event=>{if(event.target.closest('[data-ws-drop]'))event.preventDefault();});
  document.addEventListener('drop',event=>{if(event.target.closest('[data-ws-drop="novel"]')){event.preventDefault();importFiles('novel',event.dataTransfer.files).catch(error=>toast(error.message));}});
  document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='s'&&state.view==='scripts'){event.preventDefault();saveScript().catch(error=>toast(error.message));}});
  window.addEventListener('lichtv:routes-changed',()=>{
    load().catch(error=>toast(error.message));
  });
  window.lichtvOpenImageRecord=id=>taskBoard.open(id);
  return {render,load,refreshSkills:()=>{if(state.view==='images')refresh();},continueNovel,currentScriptId:()=>state.script?.id,currentNovelId:()=>state.novel?.id,saveScript,modelDialog,async openScript(id){await load();state.script={...state.scripts.find(s=>s.id===id)};if(!state.script.id)throw Error('剧本不存在');go('scripts');},async exportProject(projectId){const data=projectId?await request('/production/projects/'+projectId+'/videos'):{items:[],project:{title:'LichTV短剧'}};state.exportProjectId=projectId||'';state.exportProjectTitle=projectId?data.project.title:'';state.draftTitle=data.project.title;state.manualVideos=[];state.videos=data.items;state.selectedVideos=data.items.slice(0,12).map(v=>v.url);state.draft=null;go('export');if(data.items.length>12)toast('已按分镜顺序预选前12段，其余可分批导出');},enter(view){state.view=view;clearInterval(imageTimer);if(view==='images'){
      Promise.all([loadImageStyles(),request('/prompt-skills').then(data=>{window.lichtvPromptPresets=data.items;})])
        .then(()=>{if(state.view==='images'){matchStyle();refresh();}}).catch(()=>{});preference();refresh();pollImages().catch(()=>{});imageTimer=setInterval(()=>pollImages().catch(()=>{}),5000);}if(view==='export')refreshVideos().catch(error=>toast(error.message));}};
}
