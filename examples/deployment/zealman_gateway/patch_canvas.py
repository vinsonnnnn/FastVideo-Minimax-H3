"""Adapt the installed canvas to the account-owned local gateway.

Keep the upstream editor and interaction model. Only storage, supported
presets and the local application bridge change; no private graph is exposed.
"""
import json

from studio_ratios import RATIO_OPTIONS


def presets():
    common={'provider':'mirror','audios':0,'videos':0,'durationDefault':5,'durationOptions':list(range(1,16)),
            'megapixelsOptions':[.4,.9,2],'megapixelsDefault':.4,'megapixelsLabel':'基础分辨率','sizeMultiple':32,
            'note':'GPU资源池账号队列 · 每秒2积分 · 生成失败退回积分'}
    reference=[
        {**common,'id':'API-U24-文武双修','label':'01 · H3-Hybrid(文武双修) · 推荐默认/15s多参考最稳','images':9,'requireImage':True,
         'new':True,'durationKey':'value','sizeMode':'aspect','aspectKey':'aspect_ratio','megapixelsKey':'megapixels'},
        {**common,'id':'API-U06V9-9图3音','label':'02 · H3-Singularity(U06V9) · 多图多音极速短镜头','images':9,'requireImage':True,
         'durationKey':'seconds','sizeMode':'aspect','aspectKey':'aspect_ratio','megapixelsKey':'megapixels'},
        {**common,'id':'API-U03-minimax_h3_light2v-文生视频加速版API-V2','label':'03 · H3-FL2VA(U03加速) · 纯文案快速试镜唯一选','images':0,
         'durationKey':'value','sizeMode':'wh','widthKey':'param_4','heightKey':'param_5'},
        {**common,'id':'API-U00-闹闹版_s','label':'04 · H3-封装版(U00) · 9图1视频3音全模态兜底','images':9,'requireImage':True,
         'durationKey':'seconds','sizeMode':'aspect','aspectKey':'aspect_ratio','megapixelsKey':'megapixels'},
        {**common,'id':'API-U30','label':'05 · H3-Singularity二采(U30) · 高精二采精修镜头','images':9,'requireImage':True,
         'durationKey':'seconds','sizeMode':'aspect','aspectKey':'aspect_ratio','megapixelsKey':'megapixels'},
    ]
    return reference


def patch_canvas_text(source):
    def replace_range(start, end, content):
        nonlocal source
        if source.count(start) != 1:
            raise ValueError('Canvas text model integration changed: ' + start)
        first = source.index(start)
        last = source.index(end, first + len(start))
        source = source[:first] + content + source[last:]

    replace_range('Tl=[', 'const Gl=',
                  'Tl=["inherit","platform-deepseek","platform-deepseek-pro","platform-kimi"],Hl={"inherit":{channel:"设置",name:"跟随视频环节 / 全局默认",price:""},'
                  '"platform-deepseek":{channel:"平台",name:"DeepSeek Flash",price:""},'
                  '"platform-deepseek-pro":{channel:"平台",name:"DeepSeek V4 Pro",price:""},'
                  '"platform-kimi":{channel:"平台",name:"Kimi",price:""}};'
                  'function Vl(model){return Tl.includes(model)?model:"inherit"}'
                  'function Jl(model){return Hl[Vl(model)].name}')
    replace_range('function Ql(){', 'const nu=', 'function Ql(){const config=x(Gl,{});'
                  'return{model:Vl(config.model),systemPrompt:String(config.systemPrompt||""),skillVersion:Xl(config.skillVersion)}}')
    source = source.replace('apiKey:We(e.apiKey||""),deepseekApiKey:We(e.deepseekApiKey||""),', '')
    replace_range('function uu(e){', 'function gu(e){', '')
    replace_range('async function bu(e){', 'const o=String(e.userPrompt',
                  'async function bu(e){const n=Ql();')
    source = source.replace('s?await tu():iu(n.skillVersion)', 's?await tu().catch(()=>iu("1102")):iu(n.skillVersion)')
    source = source.replace('if(!n)throw new Error("skill-canvas.json 是空的")',
                            'if(!n||n.startsWith("<"))throw new Error("线上 Skill 不可用")')
    replace_range(',u=await async function(e,n,t,i,o=!0)', ';let d;try{',
                  ',u=await window.lichtvOptimizeText({provider_id:n.model==="inherit"?null:n.model==="platform-deepseek-pro"?"platform-deepseek":n.model,model:n.model==="platform-deepseek-pro"?"deepseek-v4-pro":n.model==="platform-deepseek"?"deepseek-flash":null,instructions:l,parts:r},e.onProgress)')
    source=source.replace('},Y=async()=>{const e=V();','},[_lcProgress,_lcSetProgress]=e.useState(""),Y=async()=>{const e=V();_lcSetProgress("");')
    source=source.replace('userPrompt:e,durationSeconds:r,maxDurationSeconds:', 'userPrompt:e,onProgress:_lcSetProgress,durationSeconds:r,maxDurationSeconds:')
    source=source.replace('model:Jl(n.model)}}const yu=', 'model:u.model,usage:u.usage,estimatedCost:u.estimated_cost_cny}}const yu=')
    source=source.replace('已用 ${a.model} 写好多参提示词','本次实际使用：${a.model}${a.usage?.total_tokens?" · "+a.usage.total_tokens+" tokens":""}${a.estimatedCost!=null?" · 估算最高 ¥"+a.estimatedCost:""}')
    source=source.replace('children:C?"优化中…":"Skill 优化"', 'children:C?_lcProgress||"优化中…":"Skill 优化"')
    custom = ('n.jsx("button",{type:"button",className:"h3-link lc-video-custom-skill",'
              'disabled:!window.lichtvPromptPresets?.video,title:window.lichtvPromptPresets?.video?.name||"未配置",'
              'onClick:async event=>{const button=event.currentTarget,current=V();if(!current.trim())return;'
              'button.disabled=true;try{const result=await window.lichtvRunPromptSkill("video",{prompt:current,custom:true},'
              'message=>{button.textContent=message});if(V()===current)J(result.content);'
              'else window.lichtvPromptError("提示词有新编辑，已保留当前内容")}catch(error){window.lichtvPromptError(error.message)}'
              'finally{button.textContent="自定义 Skill";button.disabled=!window.lichtvPromptPresets?.video}},children:"自定义 Skill"}),'
              'n.jsx("button",{type:"button",className:"h3-link",title:"配置视频自定义 Skill",'
              'onClick:()=>window.lichtvOpenPromptSkill("video").catch(error=>window.lichtvPromptError(error.message)),children:"配置 Skill"}),')
    marker='children:C?_lcProgress||"优化中…":"Skill 优化"}),'
    if source.count(marker)!=1:raise ValueError('Canvas Skill toolbar changed')
    source=source.replace(marker,marker+custom)
    source = source.replace('const n=Yl(b);if(!n)return X(eu(b.model),"warn"),void u();', '')
    source = source.replace('apiKey:n,assets:o.map', 'assets:o.map')
    source = source.replace(':Yl(b)?`${Jl(b.model)}', ':`${Jl(b.model)}').replace('`:eu(b.model),onClick', '`,onClick')
    source = source.replace('label:"语言模型 API Key"', 'label:"语言模型"')
    replace_range('function Hd(){', 'const Rd=', '')
    replace_range('"llm"===E&&', '"diag"===E&&',
                  '"llm"===E&&n.jsxs("div",{className:"h3-section h3-section-skill",children:['
                  'n.jsx("div",{className:"h3-section-title",children:"平台文本模型"}),'
                  'n.jsx("p",{className:"h3-section-desc",children:"此选择用于画布中所有镜头的 Skill 优化，可跟随视频环节或单独覆盖。'
                  '提示词与所选参考图由平台发送给对应模型，密钥由管理员在软件管理中配置。"}),'
                  'n.jsx("div",{className:"h3-row",children:n.jsx(Xd,{value:p,onChange:f})})]}),')
    source = source.replace('[u,d]=e.useState(r.apiKey),[h,m]=e.useState(r.deepseekApiKey),', '')
    source = source.replace('D=We(u)!==r.apiKey||We(h)!==r.deepseekApiKey||p!==r.model', 'D=p!==r.model')
    source = source.replace('apiKey:u,deepseekApiKey:h,model:p', 'model:p')
    source = source.replace('d(e.apiKey),m(e.deepseekApiKey),f(e.model)', 'f(e.model)')
    if any(stale in source for stale in ('Yl(', 'eu(b.model)', 'gpt-5.6-luna', 'https://api.deepseek.com')):
        raise ValueError('Legacy canvas text provider was not fully replaced')
    return source


def patch_canvas(source):
    marker='function Ii(e){const n=Ge(e||qe().apiUrl);if(!n)throw new Pi("尚未配置远程 API 地址");return n}'
    if source.count(marker)!=1:raise ValueError('Canvas API boundary changed')
    source=source.replace(marker,'function Ii(e){return window.location.origin}')
    start=source.index('Rn=[{id:');end=source.index('],Kn=Rn[0]',start)+1
    source=source[:start]+'Rn='+json.dumps(presets(),ensure_ascii=False,separators=(',',':'))+source[end:]
    source=source.replace('const _e="API-U08";','const _e="API-U00-闹闹版_s";')
    save_marker = 'function en(e,n){if(Qe||"undefined"==typeof window)return;'
    read_marker = 'const n=await e.json();return n?.files&&"object"==typeof n.files?n.files:null'
    if source.count(save_marker)!=1 or source.count(read_marker)!=1:
        raise ValueError('Native canvas persistence boundary changed')
    source=source.replace(save_marker,save_marker+'if(e==="canvas"&&window.lichtvCanvasDraft){window.lichtvCanvasDraft.stage(n);return;}')
    source=source.replace(read_marker,'const n=await e.json();window.lichtvCanvasDraft?.loaded(n.canvas_revision);return n?.files&&"object"==typeof n.files?n.files:null')
    # Native workers still batch tasks; each dispatch goes through the same
    # metered canonical workflow endpoint as the account form.
    source=source.replace('async function Fi(e,n,t,i){','async function Fi(e,n,t,i,_lcContext,_lcIdem){if(_lcContext?.project_id)await window.lichtvCanvasDraft?.checkpoint();')
    source=source.replace('{workflow_id:e,input_values:n,client_id:t}',
                          '{workflow_id:e,input_values:n,client_id:t,canvas_context:_lcContext,idempotency_key:_lcIdem}')
    source=source.replace('Fi(s.workflowId,h,a,r)','Fi(s.workflowId,h,a,r,e.snapshot.canvasContext,e.id)')
    source=source.replace('function ya(e,n="",t=""){','function ya(e,n="",t=""){e={...e,canvasContext:e.canvasContext||(window.__LICHTV_CANVAS_PROJECT__?{project_id:window.__LICHTV_CANVAS_PROJECT__.id,scene_id:e.ownerId||undefined}:undefined)};')
    marker='function jd({project:t,onCommit:i,onClose:o,onOpenSettings:r,onGoHistory:a}){'
    if source.count(marker)!=1:raise ValueError('Canvas project component changed')
    source=source.replace(marker,marker+'e.useEffect(()=>{window.__LICHTV_CANVAS_PROJECT__={id:t.id,script_id:t.script_id,title:t.title,style:t.visual_style?.name};return()=>{if(window.__LICHTV_CANVAS_PROJECT__?.id===t.id)window.__LICHTV_CANVAS_PROJECT__=null}},[t.id]);')
    delayed_commit = ('),e.useEffect(()=>{const e=window.setTimeout(()=>B.current({title:g,view:b,apiMode:v,apiGlobal:N,'
                      'nodes:_.current.map(e=>({...e,type:xd(e.type)})),edges:[]}),360);return()=>window.clearTimeout(e)},[g,b,x,v,N])')
    commit_edits = (');const _lcCommitted=e.useRef([g,b,x,v,N]);e.useEffect(()=>{const parts=[g,b,x,v,N];'
                    'if(parts.every((part,index)=>Object.is(part,_lcCommitted.current[index])))return;'
                    '_lcCommitted.current=parts;B.current({title:g,view:b,apiMode:v,apiGlobal:N,'
                    'nodes:_.current.map(node=>({...node,type:xd(node.type)})),edges:[]})},[g,b,x,v,N])')
    if source.count(delayed_commit)!=1:raise ValueError('Canvas project commit changed')
    source=source.replace(delayed_commit, commit_edits)
    shelf='n.jsxs("div",{className:"cv-cast-tools",children:['
    if source.count(shelf)!=1:raise ValueError('Canvas asset shelf changed')
    source=source.replace(shelf,shelf+'n.jsx("span",{className:"lc-cast-label",title:"项目共用素材；点击空格添加，拖到镜头参考区使用。编号是素材格，不是镜头顺序。",children:"项目素材架 · 拖入镜头引用"}),')
    # The starter video node only stores its workflow ID. Normalize existing
    # node settings before the first render in independent mode, as on reload.
    independent_mode = 'e.api?e:{...e,api:Ss()}:e.api?e:{...e,api:{...N}}))'
    if source.count(independent_mode) != 1:
        raise ValueError('Canvas independent configuration switch changed')
    source = source.replace(independent_mode, 'e.api?e:{...e,api:Ss()}:{...e,api:$s(e.api||N)}))')
    # The canonical graph already accepts empty optional reference slots.
    # Sending manufactured blank uploads would add unrelated subjects.
    blank='if(!n){const n=await Fa("image"),t=await c("image-mirror",n.bytes,async()=>({name:n.name,bytes:n.bytes,mime:n.mime}));a[ji[f]]=t.name,Fr(e,"info",`${l(t.cached)}空白图 → ${ji[f]}（图${f+1}空位）`);continue}'
    if source.count(blank)!=1:raise ValueError('Canvas reference uploader changed')
    source=source.replace(blank,'if(!n){a[ji[f]]="";continue}')
    # This hash only indexes an upload cache; authorization stays on the server.
    # WebCrypto is unavailable on the public HTTP IP preview.
    source=source.replace('const n=await crypto.subtle.digest("SHA-256",e);return Array.from',
        'if(!crypto.subtle){let a=2166136261,b=5381;for(const v of e){a=Math.imul(a^v,16777619);b=Math.imul(b,33)^v}return e.length+":"+(a>>>0).toString(16)+":"+(b>>>0).toString(16)}const n=await crypto.subtle.digest("SHA-256",e);return Array.from')
    # Keep the original per-node queue and result rendering, with one action
    # to enqueue all configured shots, including offscreen/parked cards.
    marker='n.jsxs("div",{className:"cv-bar",children:['
    batch='''n.jsx("button",{type:"button",className:"h3-btn lc-batch-start",onClick:async()=>{try{await window.lichtvCanvasDraft?.checkpoint();const shots=_.current.filter(node=>node.type==="api");if(!shots.length||shots.length>20)throw new Error("每次批量请选择1–20个视频节点；更多镜头请拆分项目");const snapshots=shots.map(node=>{const api=$s(v==="global"?N:node.api),wf=Gn(api.workflowId),media=Pc(node);if(!wf)throw new Error("请选择已开放的H3工作流");if(!media.prompt.trim())throw new Error("请为每个镜头填写描述");if(wf.requireImage&&!media.images.some(Boolean)&&!node.continuity?.enabled)throw new Error("部分图生视频镜头缺少参考图");if(ba(node.id))throw new Error("部分镜头已在队列中，请等待完成");return{...dt(api,wf),...media,workflowId:wf.id,referenceLock:node.reference_lock===true,ownerId:node.id,clipNo:node.clipNo,folderName:node.folderName,canvasContext:{project_id:t.id,script_id:t.script_id,scene_id:node.id}}});const cost=snapshots.reduce((total,shot)=>total+2*Number(shot.duration||5),0);const response=await fetch("/studio-api/accounts/me"),account=await response.json();if(!response.ok)throw new Error("请重新登录");if(account.user.credits<cost)throw new Error("积分不足，本次预计消耗"+cost+"积分");if(!window.confirm("批量生成 "+shots.length+" 个镜头，预计消耗 "+cost+" 积分。按队列逐镜头生成，失败退回积分。请保持画布页面打开。"))return;let count=0;for(const snapshot of snapshots){const result=ya(snapshot,"host-self");if(!result.ok)throw new Error("已入队"+count+"个镜头；"+result.reason);count++}X("已将"+count+"个镜头加入画布队列，逐镜头生成","success",6000)}catch(error){X(error.message||"批量提交失败","warn",6000)}},children:"批量生成全部镜头"}),n.jsx("span",{className:"lc-batch-price",children:"2积分 / 视频秒"}),n.jsx("span",{className:"lc-save-status",role:"status",children:"等待编辑"}),n.jsx("button",{className:"h3-btn",onClick:()=>window.lichtvCanvasDraft?.history(),children:"草稿与历史"}),'''
    if source.count(marker)!=1:raise ValueError('Canvas toolbar changed')
    context_badge = ('n.jsx("span",{className:"lc-canvas-context",title:"当前项目与风格",'
                     'children:[t.title,t.visual_style?.name||"风格未设置",t.script_id?"已关联剧本":""].filter(Boolean).join(" · ")}),')
    source=source.replace(marker,marker+batch+context_badge+'n.jsx("button",{type:"button",className:"h3-btn",onClick:()=>window.dispatchEvent(new CustomEvent("lichtv:export-project",{detail:{projectId:t.id}})),children:"导出本项目成片 →"}),')
    # Place the continuity switch beside each native node's prompt controls.
    marker='n.jsxs("div",{className:"cv-studio",children:[i?null:n.jsx("aside"'
    controls='''e.imported_video_url?n.jsx("video",{className:"lc-imported-video",src:e.imported_video_url,controls:!0,preload:"metadata"}):null,!g&&!f&&!i?n.jsxs("div",{className:"dc-continuity",onPointerDown:e=>e.stopPropagation(),children:[n.jsxs("label",{children:[n.jsx("input",{type:"checkbox",checked:Boolean(e.continuity?.enabled),onChange:async event=>{try{const link={...e.continuity,enabled:event.target.checked,frame:e.continuity?.frame||"last",seed:e.continuity?.seed||0},response=await window.lichtvCanvasDraft.mutate("/studio-api/production/projects/"+window.__LICHTV_CANVAS_PROJECT__.id+"/shots/"+e.id+"/continuity",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(link)}),data=await response.json();if(!response.ok)throw new Error(data.detail||"保存失败");const saved=data.project.nodes.find(node=>node.id===e.id);v(old=>({...old,continuity:saved.continuity,images:saved.images,continuity_frame:saved.continuity_frame}))}catch(error){window.dispatchEvent(new CustomEvent("lichtv:toast",{detail:error.message}))}}})," 镜头接续参考"]}),n.jsx("select",{value:e.continuity?.frame||"last",onChange:async event=>{const frame=event.target.value;try{const link={...e.continuity,enabled:true,source_node_id:null,source_job_id:null,reference_asset_id:null,timestamp:0,frame},response=await window.lichtvCanvasDraft.mutate("/studio-api/production/projects/"+window.__LICHTV_CANVAS_PROJECT__.id+"/shots/"+e.id+"/continuity",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(link)}),data=await response.json();if(!response.ok)throw new Error(data.detail||"保存失败");const saved=data.project.nodes.find(node=>node.id===e.id);v(old=>({...old,continuity:saved.continuity,images:saved.images,continuity_frame:saved.continuity_frame}))}catch(error){window.dispatchEvent(new CustomEvent("lichtv:toast",{detail:error.message}))}},children:[n.jsx("option",{value:"last",children:"上一镜头尾帧"}),n.jsx("option",{value:"random",children:"上一镜头随机帧"}),e.continuity?.frame==="at"?n.jsx("option",{value:"at",children:"已选视频帧"}):null,e.continuity?.frame==="upload"?n.jsx("option",{value:"upload",children:"自选图片"}):null]}),n.jsx("button",{type:"button",className:"h3-btn",disabled:!e.continuity?.enabled,onClick:async()=>{try{const response=await window.lichtvCanvasDraft.mutate("/studio-api/production/projects/"+window.__LICHTV_CANVAS_PROJECT__.id+"/shots/"+e.id+"/prepare-reference",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}),data=await response.json();if(!response.ok)throw new Error(data.detail||"提帧失败");const saved=data.project.nodes.find(node=>node.id===e.id);v(old=>({...old,images:saved.images,continuity_frame:saved.continuity_frame,api:saved.api}))}catch(error){window.dispatchEvent(new CustomEvent("lichtv:toast",{detail:error.message}))}},children:"预提参考帧"}),e.continuity_frame?n.jsx("img",{src:e.continuity_frame.url,style:{width:60,height:36,objectFit:"cover"},alt:"接续参考帧"}):null,n.jsx("button",{type:"button",className:"h3-btn fp-launch",onClick:()=>window.dispatchEvent(new CustomEvent("lichtv:choose-reference",{detail:{native:true,projectId:window.__LICHTV_CANVAS_PROJECT__.id,nodeId:e.id,onSaved:project=>{const saved=project.nodes.find(node=>node.id===e.id);v(old=>({...old,continuity:saved.continuity,images:saved.images,continuity_frame:saved.continuity_frame,api:saved.api}))}}})),children:"自由选帧 / 上传图片"}),n.jsx("small",{children:"构图参考 · 占1个图片槽"})]}):null,'''
    if source.count(marker)!=1:raise ValueError('Canvas node control layout changed')
    source=source.replace(marker,controls+'n.jsxs("div",{className:"cv-studio",children:[i?null:n.jsx("aside"')
    # Limit canvas aspect choices to the layouts supported by the server.
    start=source.index('const ln=[');end=source.index('],un=ln[0].key',start)+1
    source=source[:start]+'const ln='+json.dumps(RATIO_OPTIONS,ensure_ascii=False,separators=(',',':'))+source[end:]
    source=source.replace('aspectRatio:un,megapixels:', 'aspectRatio:dn(x("lichtv-ratio-"+(window.__LICHTV_CANVAS_PROJECT__?.id||""),un)).key,megapixels:')
    source=source.replace('onChange:e=>p({aspectRatio:e})','onChange:e=>{M("lichtv-ratio-"+(window.__LICHTV_CANVAS_PROJECT__?.id||""),e);p({aspectRatio:e})}')
    source = source.replace('function hn(e,n,t=32){const i=dn(e),',
                            'function hn(e,n,t=32){const i=dn(e);if(Number(n)===.4){'
                            'if(i.key==="4:3 (Standard)")return{width:640,height:480};'
                            'if(i.key==="3:4 (Portrait Standard)")return{width:480,height:640}}const ')
    marker='function cn(){sn("studio-light"===an.get().theme?"studio-dark":"studio-light")}'
    if source.count(marker)!=1:
        raise ValueError('Native theme toggle changed')
    source=source.replace(marker,
        marker+'window.addEventListener("lichtv:appearance",event=>{const next=event.detail==="light"?"studio-light":"studio-dark";'
        'if(an.get().theme!==next)sn(next)});'
        'an.subscribe(state=>window.dispatchEvent(new CustomEvent("lichtv:native-appearance",{detail:rn(state.theme)})));')
    source=source.replace('sn("light"===e.theme?"studio-light":"studio-dark")',
                          'sn("light"===(localStorage.getItem(on)||e.theme)?"studio-light":"studio-dark")')
    return patch_canvas_workspace(patch_video_revision(patch_canvas_text(source)))


def patch_canvas_workspace(source):
    def replace(before, after):
        nonlocal source
        if source.count(before) != 1:
            raise ValueError('Canvas workspace anchor changed: ' + before)
        source = source.replace(before, after, 1)

    bridge = '''
function lcReferenceBundle(bundle,refs,start,reserved=[]){
  const placement=window.lichtvPlaceVideoReferences(bundle.images,refs,start,reserved);
  if(!placement)return null;
  let {images,prompt}=bundle;
  for(const [index,ref] of placement){
    const media={...Ft(ref.url),id:ref.id,name:ref.name,history_job_id:ref.job_id};
    ({images,prompt}=Bt(images,index,media,prompt));
  }
  return {...bundle,images,prompt};
}
function lcPromptReferences(images){
  const named=new Map();
  const assets=images.flatMap((image,index)=>{
    if(!image)return [];
    const token=`<Picture ${index+1}>`,subjectName=image.subject||"";
    if(subjectName){
      if(!named.has(subjectName))named.set(subjectName,{ordinal:named.size+1,name:subjectName,tokens:[]});
      named.get(subjectName).tokens.push(token);
    }
    return [{kind:"image",name:image.name,subjectName,token,path:image.url}];
  });
  return {assets,subjects:[...named.values()]};
}
window.lichtvNativeVideoTools={
  skeleton:seconds=>Ar([],[],seconds),
  optimize:async({prompt,seconds,version,images},onProgress)=>{
    const {assets,subjects}=lcPromptReferences(images);
    return bu({userPrompt:prompt,durationSeconds:seconds,maxDurationSeconds:15,assets,subjects,images:assets,skillVersion:version,onProgress});
  }
};
'''
    replace('let Ic="";', bridge+'let Ic="";')
    replace('async function bu(e){const n=Ql();', 'async function bu(e){const n={...Ql(),...(e.skillVersion?{skillVersion:Xl(e.skillVersion)}:{})};')
    replace('if(u.current)return;if(n.target?.closest(".cv-studio, .cv-minimap, .cv-arrange-dock, textarea, select, input"))',
            'if(u.current||e.classList.contains("is-single"))return;if(n.target?.closest(".cv-studio, .cv-minimap, .cv-arrange-dock, textarea, select, input"))')
    replace('apiMode:l,apiGlobal:u,actions:d}){const h=',
            'apiMode:l,apiGlobal:u,actions:d}){const [lcFold,lcSetFold]=lcReact.useState(false);const h=')
    # The node component has a shadowing `e` prop, so use the vendor React alias.
    replace('import{ax as e,j as n,ay as t,aB as i}', 'import{ax as e,ax as lcReact,j as n,ay as t,aB as i}')
    replace('return ke.current={openSettings:r,', 'return ke.current={getNodes:()=>_.current,openSettings:r,')
    replace('className:`cv-node is-api ${g?', 'className:`cv-node is-api ${o&&lcFold?"lc-solo-folded":""} ${g?')
    replace('!g&&!f&&!i?n.jsxs("div",{className:"dc-continuity"',
            'o&&!g&&!f?n.jsx("button",{type:"button",className:"h3-btn lc-solo-toggle","aria-expanded":!lcFold,'
            'onClick:()=>lcSetFold(value=>!value),children:lcFold?"展开参数区":"收缩参数区"}):null,'
            '!g&&!f&&!i&&(!o||!lcFold)?n.jsxs("div",{className:"dc-continuity"')
    replace('bundle:g?void 0:Pc(e),referenceLock:',
            'bundle:g?void 0:Pc(e),lcReferenceControls:g||f?null:{reserved:e.continuity?.enabled?[8]:[],applyAll:refs=>{'
            'let changed=0;const next=h.getNodes().map(node=>{if(node.type!=="api"||node.reference_lock)return node;'
            'const setup="global"===l?u:$s(node.api||u),workflow=Gn(setup.workflowId);if(!workflow?.images)return node;'
            'const blocked=[...(node.continuity?.enabled?[8]:[]),...Array.from({length:Math.max(0,9-workflow.images)},(_,i)=>workflow.images+i)];'
            'const updated=lcReferenceBundle(Pc(node),refs,-1,blocked);if(!updated)return node;'
            'changed++;return {...node,...updated}});if(!changed)throw Error("没有可放入所选图片的镜头，请检查工作流、锁定状态和空槽");'
            'h.setNodes(next);X("已发送到 "+changed+" 个可接收的镜头","success");}},referenceLock:')
    replace('promptExpand:p,referenceLock:lcLocked', 'promptExpand:p,lcReferenceControls,referenceLock:lcLocked')
    replace('bundle:h,commit:e=>m(e)}:null', 'bundle:h,commit:e=>m(e),lcReferenceControls,lcLocked}:null')
    replace('const re=e.useCallback(e=>O(e),[]);', '''const re=e.useCallback(index=>{
      const current=y.current;
      if(!current?.lcReferenceControls||!window.lichtvVideoReferences)return O(index);
      if(current.lcLocked)return window.lichtvPromptError("请先解锁参考图");
      const {reserved,applyAll}=current.lcReferenceControls;
      if(reserved.includes(index))return window.lichtvPromptError("图9用于镜头接续，请在接续参考区更换");
      window.lichtvVideoReferences.open({applyAll,apply:refs=>{
        const latest=y.current;
        if(!latest||latest.nodeId!==current.nodeId||latest.lcLocked)throw Error("镜头已切换或参考图已锁定");
        const blocked=[...latest.lcReferenceControls.reserved,...Array.from({length:9-s},(_,i)=>s+i)];
        if(!lcReferenceBundle(latest.bundle,refs,index,blocked))throw Error("当前镜头没有足够的参考图槽");
        latest.commit(bundle=>lcReferenceBundle(bundle,refs,index,blocked)||bundle);
      }});
    },[s]);''')
    replace('n.jsx("img",{src:Ne(e.path,e.v),alt:e.name,className:"h3-slot-img"}),',
            'n.jsx("img",{src:Ne(e.path,e.v),alt:e.name,className:"h3-slot-img"}),'
            'e.history_job_id?n.jsx("button",{type:"button",className:"lc-history-source",'
            'onClick:event=>{event.stopPropagation();window.lichtvOpenImageRecord?.(e.history_job_id)},children:"生图"}):null,')
    return source


def patch_video_revision(source):
    def replace(old, new):
        nonlocal source
        if source.count(old)!=1:
            raise ValueError('Video canvas integration changed: '+old)
        source=source.replace(old,new)

    replace('className:"h3-wf-name-text",children:qn(e)',
            'className:"h3-wf-name-text",children:[qn(e),e.new?" · 新":"",'
            'e.id===x(window.lichtvRecentWorkflowKey||"lichtv-recent-workflow","")?" · 最近使用":"",e.status?" · "+e.status:""]')
    replace('nodes:[{id:ks(),type:"api",x:32,y:24,status:"idle",folderName:"1"}]',
            'nodes:[{id:ks(),type:"api",x:32,y:24,status:"idle",folderName:"1",api:{workflowId:Zn().id}}]')
    replace('const i=s.remotePromptId,o=function(e){return/缺少键：',
            'const i=s.remotePromptId,o=lcErrors.has(t)||function(e){return/缺少键：')
    replace('i.interpolate||i.subtitle||i.migrate||(l.prompt=function(e)',
            't.referenceLock||i.interpolate||i.subtitle||i.migrate||(l.prompt=function(e)')
    replace('workflowId:S.id,prompt:S.subtitle?"":b,title:t',
            'workflowId:S.id,referenceLock:lcLocked,prompt:S.subtitle?"":b,title:t')
    replace('workflowId:n.id,prompt:String(e.prompt||""),images:Array.isArray(e.images)',
            'workflowId:n.id,referenceLock:e.referenceLock===true,canvasContext:e.canvasContext,prompt:String(e.prompt||""),images:Array.isArray(e.images)')
    replace('K=a&&!t&&!I&&!B;return n.jsxs("div",{className:`h3-stage',
            'K=a&&!t&&!I&&!B&&!z;return n.jsxs("div",{className:`h3-stage')
    # Bootstrap from the public dispatch registry. The inline presets only
    # keep old drafts readable when the registry request cannot be reached.
    first=source.index('Rn=[{')
    end=source.index('],Kn=Rn[0]',first)+1
    source=source[:first]+'Rn=(window.lichtvVideoWorkflows?.length?window.lichtvVideoWorkflows:'+source[first+3:end]+')'+source[end:]
    replace('function Zn(){const e=Gn(qe().workflowId)',
            'function Zn(){const e=Gn(x(window.lichtvRecentWorkflowKey||"lichtv-recent-workflow",""))||Gn(qe().workflowId)')
    replace('className:"h3-wf-label",children:w','className:"h3-wf-label",children:[w,g?.new?" · 新":""]')
    replace('title:a.note})),"mirror"===a.provider',
            'title:a.note})),a.note?n.jsx("small",{className:"lc-workflow-use",children:a.note}):null,"mirror"===a.provider')
    replace('const r=Boolean(o?.success),a=String(o?.prompt_id',
            'if(o?.success)M(window.lichtvRecentWorkflowKey||"lichtv-recent-workflow",e);const r=Boolean(o?.success),a=String(o?.prompt_id')

    helper=r"""
const lcVideoState=new S({}),lcErrors=new Map();
const lcLockCopy="人物在戏台上完成武松打虎的演绎，动态自然生动，伴有镜头切换。";
function lcRefreshVideoState(project){
  return fetch("/studio-api/production/projects/"+encodeURIComponent(project)+"/continuity-status",{cache:"no-store"})
    .then(response=>response.ok?response.json():null)
    .then(data=>{if(data&&window.__LICHTV_CANVAS_PROJECT__?.id===project)lcVideoState.set(data.items)})
    .catch(()=>{});
}
function lcSourceButton(source,submit=false){
  const card=[...document.querySelectorAll("[data-node-id]")].find(el=>el.dataset.nodeId===source);
  if(!card)return;
  card.scrollIntoView({block:"nearest",inline:"nearest"});
  const button=card.querySelector("[data-lc-generate] button");
  if(submit&&button&&!button.disabled)button.click();
  else if(button&&!button.disabled)button.focus();
  else window.lichtvPromptError("已定位来源镜头，请检查来源卡片的提示词和参考素材");
}
function lcUserError(path,status,raw){
  let detail;try{detail=JSON.parse(raw).detail}catch{}
  const summary=status===401?"登录已失效，请重新登录后提交":
    (typeof detail==="string"?detail:detail?.message)||
    (status===403?"当前账号无权使用这个接口，请检查登录状态与权限":"提交未通过校验，请检查提示词、素材和生成参数");
  if(lcErrors.size>=30)lcErrors.delete(lcErrors.keys().next().value);
  lcErrors.set(summary,{status,path,raw,source:detail?.source_id});
  return summary;
}
"""
    replace('function Gn(e){',helper+'function Gn(e){')
    replace('n&&Rn.find(e=>Wn(e.id)===n)', 'n&&(window.lichtvVideoWorkflows||Rn).find(e=>Wn(e.id)===n)')
    replace('()=>Rn.filter(e=>!e.interpolate&&!e.subtitle&&!e.migrate),[]',
            '()=>(window.lichtvVideoWorkflows||Rn).filter(e=>!e.interpolate&&!e.subtitle&&!e.migrate),[window.lichtvVideoWorkflows]')

    replace('if(!t.ok){const e=(new TextDecoder).decode(i.slice(0,400));throw new Pi',
            'if(!t.ok){const e=(new TextDecoder).decode(i.slice(0,1200));if(t.status>=400&&t.status<500)throw new Pi(lcUserError(n,t.status,e),t.status);throw new Pi')
    replace('children:z}),n.jsx("button",{type:"button",className:"h3-link",onClick:()=>{Z(z,"已复制错误信息")}',
            'children:[z,lcErrors.get(z)?n.jsxs("details",{children:[n.jsx("summary",{children:"查看详情"}),'
            'n.jsx("pre",{children:lcErrors.get(z).status+" "+lcErrors.get(z).path+"\\n"+lcErrors.get(z).raw})]}):null]}),'
            'lcErrors.get(z)?.source?n.jsx("button",{type:"button",className:"h3-link",onClick:()=>lcSourceButton(lcErrors.get(z).source,true),children:"提交来源镜头"}):null,'
            'lcErrors.get(z)?.source?n.jsx("button",{type:"button",className:"h3-link",onClick:()=>window.lichtvOneClick?.(),children:"改用一键制作"}):null,'
            'n.jsx("button",{type:"button",className:"h3-link",onClick:()=>{Z(lcErrors.get(z)?.raw||z,"已复制错误信息")}')
    replace('},[t.id]);const s=e.useRef(null)',
            '},[t.id]);e.useEffect(()=>{lcVideoState.set({});lcRefreshVideoState(t.id);'
            'const timer=setInterval(()=>lcRefreshVideoState(t.id),5000);return()=>clearInterval(timer)},[t.id]);const s=e.useRef(null)')
    replace('onClearMaterials:p,expand:f},g)',
            'onClearMaterials:p,expand:f,referenceLock:lcLocked,onReferenceLock:lcToggle},g)')
    replace('children:"配置 Skill"}),!m&&',
            'children:"配置 Skill"}),lcToggle?n.jsx("button",{type:"button",className:"h3-link lc-fixed-skill",'
            '"aria-pressed":Boolean(lcLocked),title:lcLocked?"点击解锁后可替换图片":"保留参考图和文案原文，锁定后再生成",'
            'onClick:lcToggle,children:lcLocked?"参考图已锁定 · 解锁":"参考图锁定 · 文案驱动"}):null,!m&&')
    replace('onHistoryChange:x,attachmentsVersion:N}',
            'onHistoryChange:x,attachmentsVersion:N,placeholder:lcLocked?lcLockCopy:undefined}')
    replace('placeholder:"代码视图直接编辑标签原文。切回「标签」后恢复芯片。@ 菜单只在标签视图里出现。"',
            'placeholder:lcLocked?lcLockCopy:"代码视图直接编辑标签原文。切回「标签」后恢复芯片。@ 菜单只在标签视图里出现。"')
    replace('onBundleChange:m,promptExpand:p}){const f=',
            'onBundleChange:m,promptExpand:p,referenceLock:lcLocked,onReferenceLock:lcToggle,videoState:lcState}){const f=')
    replace('bundle:g?void 0:Pc(e),onBundleChange:',
            'bundle:g?void 0:Pc(e),referenceLock:e.reference_lock===true,onReferenceLock:g||f?void 0:()=>{'
            'if(!e.reference_lock&&!Pc(e).images.some(Boolean)){window.lichtvPromptError("请先放入至少一张参考图");return}'
            'v(old=>({...old,reference_lock:!old.reference_lock}))},'
            'videoState:$(lcVideoState)[e.id],onBundleChange:')
    # Read the state store at the card component's top level, including when collapsed.
    anchor=source.index('const Ed=i.memo(')
    i=source.index('return n.jsxs("article",{"data-node-id":e.id',anchor)
    source=source[:i]+'const lcState=$(lcVideoState)[e.id];'+source[i:]
    replace('videoState:$(lcVideoState)[e.id]', 'videoState:lcState')
    replace('const t="function"==typeof e?e(Pc(n)):e;return{...n,images:t.images,audios:t.audios,videos:t.videos,prompt:t.prompt}',
            'const t="function"==typeof e?e(Pc(n)):e;const images=n.reference_lock?Pc(n).images:t.images;'
            'return{...n,images,audios:t.audios,videos:t.videos,prompt:t.prompt}')
    replace('def:S,images:g.images,audios:g.audios,onOpenSettings:t,onClearMaterials:g.images.some(Boolean)||g.audios.some(Boolean)?',
            'def:S,images:g.images,audios:g.audios,onOpenSettings:t,referenceLock:lcLocked,onReferenceLock:lcToggle,'
            'onClearMaterials:!lcLocked&&(g.images.some(Boolean)||g.audios.some(Boolean))?')
    replace('n.jsx("div",{className:"h3-compose",children:',
            'n.jsx("div",{className:"h3-compose","data-lc-generate":true,children:')
    replace('disabled:Boolean(W)||!he,onClick:',
            'disabled:Boolean(W)||!he||(lcLocked&&(!S.images||!b.trim()||!ue))||(["missing","retry"].includes(lcState?.state)&&!ue),onClick:')
    replace('type:"checkbox",checked:Boolean(e.continuity?.enabled),onChange:',
            'type:"checkbox",disabled:Boolean(e.reference_lock),checked:Boolean(e.continuity?.enabled),onChange:')
    replace('n.jsx("select",{value:e.continuity?.frame||"last",onChange:',
            'n.jsx("select",{disabled:Boolean(e.reference_lock),value:e.continuity?.frame||"last",onChange:')
    replace('disabled:!e.continuity?.enabled,onClick:', 'disabled:!e.continuity?.enabled||e.reference_lock,onClick:')
    replace('className:"h3-btn fp-launch",onClick:', 'className:"h3-btn fp-launch",disabled:Boolean(e.reference_lock),onClick:')
    replace('n.jsx("small",{children:"构图参考 · 占1个图片槽"})',
            'n.jsx("small",{children:"构图参考 · 占1个图片槽"}),'
            'lcState?.source_id?n.jsx("button",{type:"button",className:"h3-btn",onClick:()=>lcSourceButton(lcState.source_id),'
            'children:"来源："+lcState.source_title+" · "+({ready:"已接续 · 图9",done:"提交时提取尾帧",queued:"已提交",missing:"未提交",retry:"需重跑"}[lcState.state]||"")}):null,'
            '["missing","retry"].includes(lcState?.state)?n.jsxs("div",{className:"lc-continuity-repair",children:['
            'n.jsx("small",{children:"来源未就绪：提交来源镜头，或关闭接续单镜生成"}),'
            'lcState.source_id?n.jsx("button",{type:"button",className:"h3-btn",onClick:()=>lcSourceButton(lcState.source_id,true),children:"提交来源镜头"}):null,'
            'n.jsx("button",{type:"button",className:"h3-btn",onClick:()=>window.lichtvOneClick?.(),children:"改用一键制作"})]}):null')
    replace('n.jsxs("div",{className:"cv-studio",children:[i?null:n.jsx("aside"',
            'e.reference_lock?n.jsxs("div",{className:"lc-fixed-indicator",children:['
            'n.jsx("strong",{children:"已锁定 · "+Pc(e).images.map((img,index)=>img?"图"+(index+1):"").filter(Boolean).join("、")}),'
            'n.jsx("span",{children:" 解锁后可更换参考图，切换工作流不会解除锁定。"}),'
            'lcState?.consistency?n.jsx("small",{children:"参考图一致度："+lcState.consistency.level+"（"+lcState.consistency.method+"）"+'
            '(lcState.consistency.level==="低"?"，可补充参考图或尝试其他工作流。":"")}):null]}):null,'
            'n.jsxs("div",{className:"cv-studio",children:[i?null:n.jsx("aside"')
    return source
