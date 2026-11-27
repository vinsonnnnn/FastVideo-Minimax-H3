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
    reference=[]
    for workflow,label in [('API-U00-闹闹版_s','U00 · H3多参考'),('API-U06V9-9图3音','U06V9 · H3多参考'),('API-U22-9图3音','U22 · H3多参考'),('API-U30','U30 · H3多参考'),('API-U08','U08 · H3 多参考二采'),('API-U32','U32 · H3 多参考')]:
        reference.append({**common,'id':workflow,'label':label,'images':9,'requireImage':True,'durationKey':'seconds','sizeMode':'aspect','aspectKey':'aspect_ratio','megapixelsKey':'megapixels'})
    reference.append({**common,'id':'API-U06-9图版API-V5','label':'U06 V5 · H3 多图参考','images':9,'requireImage':True,
                      'durationKey':'value','sizeMode':'wh','widthKey':'param_4','heightKey':'param_5'})
    for workflow,label in [('API-U03-minimax_h3_light2v-文生视频加速版API-V2','U03 · H3文生视频加速'),('API-U03-minimax_h3_文生视频基础版API-V2','U03 · H3文生视频基础')]:
        reference.append({**common,'id':workflow,'label':label,'images':0,'durationKey':'value','sizeMode':'wh','widthKey':'param_4','heightKey':'param_5'})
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
    batch='''n.jsx("button",{type:"button",className:"h3-btn lc-batch-start",onClick:async()=>{try{await window.lichtvCanvasDraft?.checkpoint();const shots=_.current.filter(node=>node.type==="api");if(!shots.length||shots.length>20)throw new Error("每次批量请选择1–20个视频节点；更多镜头请拆分项目");const snapshots=shots.map(node=>{const api=$s(v==="global"?N:node.api),wf=Gn(api.workflowId),media=Pc(node);if(!wf)throw new Error("请选择已开放的H3工作流");if(!media.prompt.trim())throw new Error("请为每个镜头填写描述");if(wf.requireImage&&!media.images.some(Boolean)&&!node.continuity?.enabled)throw new Error("部分图生视频镜头缺少参考图");if(ba(node.id))throw new Error("部分镜头已在队列中，请等待完成");return{...dt(api,wf),...media,workflowId:wf.id,ownerId:node.id,clipNo:node.clipNo,folderName:node.folderName,canvasContext:{project_id:t.id,script_id:t.script_id,scene_id:node.id}}});const cost=snapshots.reduce((total,shot)=>total+2*Number(shot.duration||5),0);const response=await fetch("/studio-api/accounts/me"),account=await response.json();if(!response.ok)throw new Error("请重新登录");if(account.user.credits<cost)throw new Error("积分不足，本次预计消耗"+cost+"积分");if(!window.confirm("批量生成 "+shots.length+" 个镜头，预计消耗 "+cost+" 积分。按队列逐镜头生成，失败退回积分。请保持画布页面打开。"))return;let count=0;for(const snapshot of snapshots){const result=ya(snapshot,"host-self");if(!result.ok)throw new Error("已入队"+count+"个镜头；"+result.reason);count++}X("已将"+count+"个镜头加入画布队列，逐镜头生成","success",6000)}catch(error){X(error.message||"批量提交失败","warn",6000)}},children:"批量生成全部镜头"}),n.jsx("span",{className:"lc-batch-price",children:"2积分 / 视频秒"}),n.jsx("span",{className:"lc-save-status",role:"status",children:"等待编辑"}),n.jsx("button",{className:"h3-btn",onClick:()=>window.lichtvCanvasDraft?.history(),children:"草稿与历史"}),'''
    if source.count(marker)!=1:raise ValueError('Canvas toolbar changed')
    context_badge = ('n.jsx("span",{className:"lc-canvas-context",title:"当前项目与风格",'
                     'children:[t.title,t.visual_style?.name||"风格未设置",t.script_id?"已关联剧本":""].filter(Boolean).join(" · ")}),')
    source=source.replace(marker,marker+batch+context_badge+'n.jsx("button",{type:"button",className:"h3-btn",onClick:()=>window.dispatchEvent(new CustomEvent("lichtv:export-project",{detail:{projectId:t.id}})),children:"导出本项目成片 →"}),')
    # Place the continuity switch beside each native node's prompt controls.
    marker='n.jsxs("div",{className:"cv-studio",children:[i?null:n.jsx("aside"'
    controls='''e.imported_video_url?n.jsx("video",{className:"lc-imported-video",src:e.imported_video_url,controls:!0,preload:"metadata"}):null,!g&&!f&&!i?n.jsxs("div",{className:"dc-continuity",onPointerDown:e=>e.stopPropagation(),children:[n.jsxs("label",{children:[n.jsx("input",{type:"checkbox",checked:Boolean(e.continuity?.enabled),onChange:async event=>{try{const link={...e.continuity,enabled:event.target.checked,frame:e.continuity?.frame||"last",seed:e.continuity?.seed||0},response=await window.lichtvCanvasDraft.mutate("/studio-api/production/projects/"+window.__LICHTV_CANVAS_PROJECT__.id+"/shots/"+e.id+"/continuity",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(link)}),data=await response.json();if(!response.ok)throw new Error(data.detail||"保存失败");const saved=data.project.nodes.find(node=>node.id===e.id);v(old=>({...old,continuity:saved.continuity,images:saved.images,continuity_frame:saved.continuity_frame}))}catch(error){window.dispatchEvent(new CustomEvent("lichtv:toast",{detail:error.message}))}}})," 镜头接续参考"]}),n.jsx("select",{value:e.continuity?.frame||"last",onChange:async event=>{const frame=event.target.value;try{const link={...e.continuity,enabled:Boolean(e.continuity?.enabled),frame},response=await window.lichtvCanvasDraft.mutate("/studio-api/production/projects/"+window.__LICHTV_CANVAS_PROJECT__.id+"/shots/"+e.id+"/continuity",{method:"PUT",headers:{"Content-Type":"application/json"},body:JSON.stringify(link)}),data=await response.json();if(!response.ok)throw new Error(data.detail||"保存失败");const saved=data.project.nodes.find(node=>node.id===e.id);v(old=>({...old,continuity:saved.continuity,images:saved.images,continuity_frame:saved.continuity_frame}))}catch(error){window.dispatchEvent(new CustomEvent("lichtv:toast",{detail:error.message}))}},children:[n.jsx("option",{value:"last",children:"上一镜头尾帧"}),n.jsx("option",{value:"random",children:"上一镜头随机帧"}),e.continuity?.frame==="at"?n.jsx("option",{value:"at",children:"已选视频帧"}):null,e.continuity?.frame==="upload"?n.jsx("option",{value:"upload",children:"自选图片"}):null]}),n.jsx("button",{type:"button",className:"h3-btn",disabled:!e.continuity?.enabled,onClick:async()=>{try{const response=await window.lichtvCanvasDraft.mutate("/studio-api/production/projects/"+window.__LICHTV_CANVAS_PROJECT__.id+"/shots/"+e.id+"/prepare-reference",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"}),data=await response.json();if(!response.ok)throw new Error(data.detail||"提帧失败");const saved=data.project.nodes.find(node=>node.id===e.id);v(old=>({...old,images:saved.images,continuity_frame:saved.continuity_frame,api:saved.api}))}catch(error){window.dispatchEvent(new CustomEvent("lichtv:toast",{detail:error.message}))}},children:"预提参考帧"}),e.continuity_frame?n.jsx("img",{src:e.continuity_frame.url,style:{width:60,height:36,objectFit:"cover"},alt:"接续参考帧"}):null,n.jsx("button",{type:"button",className:"h3-btn fp-launch",onClick:()=>window.dispatchEvent(new CustomEvent("lichtv:choose-reference",{detail:{native:true,projectId:window.__LICHTV_CANVAS_PROJECT__.id,nodeId:e.id,onSaved:project=>{const saved=project.nodes.find(node=>node.id===e.id);v(old=>({...old,continuity:saved.continuity,images:saved.images,continuity_frame:saved.continuity_frame,api:saved.api}))}}})),children:"自由选帧 / 上传图片"}),n.jsx("small",{children:"构图参考 · 占1个图片槽"})]}):null,'''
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
    return patch_canvas_text(source)
