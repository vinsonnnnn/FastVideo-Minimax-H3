const labels={queued:'排队中',preparing:'准备素材',submitting:'提交中',running:'生成中',review:'需人工核对',done:'已完成',failed:'失败',cancelled:'已取消'};
const pending=new Set(['queued','preparing','submitting','running','review']);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const duration=seconds=>seconds<60?Math.max(0,Math.round(seconds))+' 秒':Math.floor(seconds/60)+' 分 '+Math.floor(seconds%60)+' 秒';
const styleName=job=>job.parameters?.style_name||(job.parameters?.style_id?'旧记录 · 风格名未保存':'默认');

export function resultImages(data){
  const images=new Set();
  function visit(value){
    if(!value||typeof value!=='object')return;
    if(value.type==='image'&&typeof value.url==='string'&&value.url.startsWith('/'))images.add(value.url);
    for(const child of Object.values(value))visit(child);
  }
  visit(data);
  return [...images];
}

export function createImageTasks({request,json,modal,toast,edit}){
  let items=[],dialog,polling=false,interval;
  let focusedRecord=null;
  async function load(){
    if(polling)return items;
    polling=true;
    try {
      ({items}=await request('/image-jobs'));
      if(focusedRecord&&!items.some(item=>item.id===focusedRecord.id))items.unshift(focusedRecord);
      const active=items.filter(job=>!job.seconds&&pending.has(job.status)).length;
      for(const count of document.querySelectorAll('.ws-image-job-count')){
        count.textContent=active||'';
        count.hidden=!active;
      }
      paint();
      return items;
    } finally {polling=false;}
  }
  function paint(){
    if(!dialog?.open)return;
    const list=dialog.querySelector('.ws-image-tasks-list');
    if(!list)return;
    const expanded=new Set([...list.querySelectorAll('details[open]')].map(el=>el.dataset.job));
    const work=items.find(job=>['preparing','submitting','running','review'].includes(job.status));
    const rows=items.filter(job=>!job.seconds);
    list.innerHTML=rows.map(job=>{
      const data=job.parameters||{};
      const thumbnail=resultImages(job.result)[0];
      const active=pending.has(job.status);
      const status=job.cancel_requested&&active?'取消处理中 · 等待节点确认':labels[job.status];
      const ended=active?Date.now()/1000:job.updated_at;
      const refs=(data.images?.length?data.images:data.image?[data.image]:[]).filter(Boolean);
      const line=job.status==='queued'?[
        job.queue_position?'队列第 '+job.queue_position+' 位':'正在确认队列位置',
        job.estimated_wait_seconds==null?'暂无足够样本估算':'预计 '+duration(job.estimated_wait_seconds),
        work?'本账号占用中的任务：'+(work.parameters?.prompt||work.workflow).slice(0,65):job.wait_reason
      ].filter(Boolean).join(' · '):job.progress==null?'':'节点已报告 '+Math.round(job.progress)+'%';
      const elapsed=duration(ended-(job.submitted_at||job.created_at));
      const dimensions=data.size||`${data.aspect_ratio||'工作流默认'} / ${data.megapixels?data.megapixels+' MP':'工作流默认'}`;
      return `<details data-job="${esc(job.id)}" ${expanded.has(job.id)?'open':''}><summary>${thumbnail?`<img src="${esc(thumbnail)}" alt="" loading="lazy">`:''}<span><strong>${esc((data.prompt||job.workflow).slice(0,90))} <span class="ws-style-tag">${esc(styleName(job))}</span></strong><small>${esc(status)} · ${new Date(job.created_at*1000).toLocaleString('zh-CN')} · ${elapsed}</small></span></summary>
        <p>${esc(line||job.error||job.wait_reason||'')}</p><dl><dt>提交人</dt><dd>${esc(job.username)}</dd><dt>模型／工作流</dt><dd>${esc(job.workflow)}</dd><dt>风格</dt><dd>${esc(styleName(job))}</dd><dt>画幅／基础分辨率</dt><dd>${esc(dimensions)}</dd><dt>提示词</dt><dd>${esc(data.prompt||'')}</dd><dt>参考图</dt><dd>${refs.length?refs.map((reference,index)=>/^\/(?:lichtv\/)?studio-api\//.test(reference)?`<a href="${esc(reference)}" target="_blank" rel="noopener">图 ${index+1}</a>`:`图 ${index+1}`).join(' · '):'无'}</dd><dt>耗时／状态</dt><dd>${elapsed} · ${esc(status)}</dd></dl>
        <div class="ws-image-task-actions"><button type="button" class="ws-button" data-it-action="copy">复制参数 JSON</button>${active&&!job.cancel_requested&&job.status!=='review'?'<button type="button" class="ws-button" data-it-action="cancel">取消</button>':''}${active?'':`<button type="button" class="ws-button" data-it-action="edit">复用参数</button><button type="button" class="ws-button" data-it-action="retry">重新生成</button><button type="button" class="ws-button" data-it-action="hide">移除记录</button>`}${thumbnail?'<button type="button" class="ws-button" data-it-action="result">查看产出</button>':''}</div></details>`;
    }).join('')||'<p>暂无生图任务。</p>';
  }
  async function open(jobId){
    focusedRecord=null;
    dialog=modal('生图任务',`<p class="ws-helper">排队任务可立即取消。已开始的任务在节点确认前仍占用 GPU。历史清理保留图片素材。</p>
      <div class="ws-image-task-actions"><button type="button" class="ws-button" data-it-action="refresh">刷新</button><button type="button" class="ws-button" data-it-action="failed">清理失败记录</button><button type="button" class="ws-button" data-it-action="expired">清理 30 天前记录</button></div>
      <div class="ws-image-tasks-list">加载中…</div>`);
    dialog.addEventListener('click',async event=>{
      const action=event.target.closest('[data-it-action]')?.dataset.itAction;
      if(!action)return;
      const job=items.find(row=>row.id===event.target.closest('[data-job]')?.dataset.job);
      try {
        if(action==='copy'){
          const value=JSON.stringify({workflow_id:job.workflow,...job.parameters},null,2);
          try{await navigator.clipboard.writeText(value);toast('参数 JSON 已复制');}
          catch{const copy=modal('参数 JSON','<textarea rows="12" readonly aria-label="参数 JSON"></textarea>');const field=copy.querySelector('textarea');field.value=value;field.select();}
          return;
        }
        if(action==='cancel'){
          const status=await request('/accounts/jobs/'+job.id+'/cancel',json('POST',{}));
          toast(status.released===false?'已发出取消请求，等待节点确认':'已取消，排队占用已释放');
        }
        if(action==='hide'&&confirm('从生图历史中移除这条记录？')){
          await request('/image-jobs/'+job.id,{method:'DELETE'});
          if(focusedRecord?.id===job.id)focusedRecord=null;
        }
        if(['failed','expired'].includes(action)&&confirm('清理所选范围内已结束的记录？')){
          const result=await request('/image-jobs/cleanup',json('POST',{failed:action==='failed',older_than_days:action==='expired'?30:null}));
          toast('已清理 '+result.removed+' 条记录');
        }
        if(['edit','retry','result'].includes(action)){dialog.close();await edit(job,action);return;}
        await load();
      }catch(error){toast(error.message,true);}
    });
    dialog.addEventListener('close',()=>clearInterval(interval),{once:true});
    clearInterval(interval);
    interval=setInterval(()=>load().catch(()=>{}),5000);
    try{
      await load();
      if(jobId){
        if(!items.some(item=>item.id===jobId)){
          focusedRecord=await request('/image-jobs/'+encodeURIComponent(jobId));items=[focusedRecord,...items];paint();
        }
        const row=[...dialog.querySelectorAll('details')].find(item=>item.dataset.job===jobId);
        if(row){row.open=true;row.scrollIntoView({block:'nearest'});}
      }
    }catch(error){toast(error.message,true);}
  }
  return {open,load};
}

export function placeVideoReferences(slots, references, start=-1, reserved=[]){
  const targets=slots.map((slot,index)=>!slot&&!reserved.includes(index)?index:-1)
    .filter(index=>index>=0&&index!==start);
  if(start>=0&&!reserved.includes(start))targets.unshift(start);
  if(targets.length<references.length)return null;
  return references.map((reference,index)=>[targets[index],reference]);
}

export function installVideoReferences({modal,toast}){
  const send=(body)=>({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
  async function request(path,init){
    const response=await fetch('/studio-api'+path,init);
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||'无法载入参考图');
    return data;
  }
  function open({apply,applyAll,limit=9}){
    let tab='history', assets, jobs=[], offset=0, more=true, busy=false;
    const selected=new Map();
    const dialog=modal('选择视频参考图',`
      <nav class="ws-image-task-actions" aria-label="参考图来源">
        <button type="button" class="ws-button" data-ref-tab="history">生图历史</button>
        <button type="button" class="ws-button" data-ref-tab="library">视觉资产库</button>
        <button type="button" class="ws-button" data-ref-tab="file">本地文件</button>
      </nav>
      <div data-ref-filters class="ws-inline-fields">
        <input type="search" name="search" placeholder="搜索提示词、风格、角色或场景" aria-label="搜索参考图">
        <select name="project" aria-label="筛选项目"></select>
        <select name="role" aria-label="筛选角色或场景"></select>
        <select name="date" aria-label="筛选时间"><option value="0">不限时间</option><option value="1">最近一天</option><option value="7">最近一周</option><option value="30">最近一月</option></select>
      </div>
      <label data-ref-files class="ws-label" hidden>选择图片<input type="file" name="references" multiple accept="image/png,image/jpeg,image/webp"></label>
      <div data-ref-results class="lc-reference-grid"></div>
      <button type="button" class="ws-button" data-ref-more hidden>加载更早记录</button>
      <footer><small data-ref-count role="status"></small><button type="button" class="ws-button ws-primary" data-ref-apply>发送到当前镜头</button>
      ${applyAll?'<button type="button" class="ws-button" data-ref-apply="all">发送到全部镜头</button>':''}</footer>`);
    const form=dialog.querySelector('form');
    form.addEventListener('submit',event=>event.preventDefault());
    const list=form.querySelector('[data-ref-results]');
    const safe=url=>typeof url==='string'&&/^\/(?:lichtv\/)?studio-api\//.test(url);
    function syncSelection(){
      const count=tab==='file'?form.elements.references.files.length:selected.size;
      form.querySelector('[data-ref-count]').textContent=`已选 ${count} / ${limit}`;
      for(const button of form.querySelectorAll('[data-ref-apply]'))button.disabled=!count||count>limit||busy;
    }
    function options(field, rows, label){
      const current=field.value;
      field.replaceChildren(new Option(label,''),...rows.map(([key,name])=>new Option(name,key)));
      if(rows.some(([key])=>key===current))field.value=current;
    }
    function paint(){
      for(const button of form.querySelectorAll('[data-ref-tab]'))button.setAttribute('aria-pressed',String(button.dataset.refTab===tab));
      form.querySelector('[data-ref-filters]').hidden=tab==='file';
      form.querySelector('[data-ref-files]').hidden=tab!=='file';
      for(const key of ['project','role','date'])form.elements[key].hidden=tab!=='history';
      form.querySelector('[data-ref-more]').hidden=tab!=='history'||!more;
      form.querySelector('[data-ref-more]').disabled=busy;
      options(form.elements.project,[...new Map(jobs.filter(j=>j.context?.project_id).map(j=>[j.context.project_id,j.context.project_title||'原项目']))],'全部项目');
      options(form.elements.role,[...new Set(jobs.map(j=>j.context?.label).filter(Boolean))].map(name=>[name,name]),'全部角色／场景');
      const search=form.elements.search.value.trim().toLowerCase();
      const cards=tab==='history'?jobs.filter(j=>{
        const context=j.context||{};
        const days=Number(form.elements.date.value);
        return (!form.elements.project.value||context.project_id===form.elements.project.value)&&
          (!form.elements.role.value||context.label===form.elements.role.value)&&
          (!days||Date.now()/1000-j.created_at<=days*86400)&&
          [j.parameters?.prompt,styleName(j),context.label,context.project_title].join(' ').toLowerCase().includes(search);
      }).flatMap(j=>resultImages(j.result).map((url,index)=>({
        url,job_id:j.id,name:j.context?.label||`生图 ${index+1}`,prompt:j.parameters?.prompt,
        info:[styleName(j),j.parameters?.aspect_ratio||j.parameters?.size,j.context?.project_title,
          j.context?.asset_kind,new Date(j.created_at*1000).toLocaleString('zh-CN')].filter(Boolean).join(' · ')
      }))):tab==='library'?(assets||[]).filter(a=>a.name.toLowerCase().includes(search)): [];
      list.innerHTML=cards.filter(a=>safe(a.url)).map((a,index)=>`<div class="lc-reference-choice"><label><input type="checkbox" value="${esc(a.url)}" ${selected.has(a.url)?'checked':''}><img src="${esc(a.url)}" alt="" loading="lazy"><strong>${esc(a.name)}</strong><small>${esc(a.info||'')}</small><small title="${esc(a.prompt||'')}">${esc(a.prompt||'')}</small></label>${a.job_id&&cards[index-1]?.job_id!==a.job_id&&cards[index+1]?.job_id===a.job_id?`<button type="button" class="ws-button" data-ref-whole="${esc(a.job_id)}">选本条全部产出</button>`:''}</div>`).join('')||
        (tab==='file'?'':`<p>${busy?'加载中…':'没有符合条件的图片'}</p>`);
      visible.clear();
      for(const a of cards.filter(a=>safe(a.url)))visible.set(a.url,a);
      syncSelection();
    }
    const visible=new Map();
    async function load(){
      if(busy)return;
      busy=true;paint();
      try{
        if(tab==='history'&&more){
          const result=await request('/image-jobs?completed=true&offset='+offset);
          jobs.push(...result.items);offset+=result.items.length;more=result.items.length===100;
        }else if(tab==='library'&&!assets){assets=(await request('/canvas/assets')).items;}
      }catch(error){toast(error.message,true);}
      finally{busy=false;paint();}
    }
    form.addEventListener('input',event=>{if(event.target.name==='search')paint();});
    form.addEventListener('change',event=>{
      const field=event.target;
      if(field.matches('[data-ref-results] input')){
        if(field.checked&&selected.size>=limit){field.checked=false;toast(`最多选择 ${limit} 张`,true);return;}
        if(field.checked)selected.set(field.value,visible.get(field.value));else selected.delete(field.value);
        syncSelection();
      }else if(field.name==='references'){syncSelection();}else paint();
    });
    form.addEventListener('click',async event=>{
      const source=event.target.closest('[data-ref-tab]')?.dataset.refTab;
      if(source){tab=source;selected.clear();paint();if(source==='library'||source==='history'&&!offset)await load();return;}
      const whole=event.target.closest('[data-ref-whole]')?.dataset.refWhole;
      if(whole){
        const images=[...visible.values()].filter(image=>image.job_id===whole);
        if(new Set([...selected.keys(),...images.map(image=>image.url)]).size>limit){toast('所选记录的产出超出可用槽位，请减少已选图片',true);return;}
        for(const image of images)selected.set(image.url,image);
        paint();return;
      }
      if(event.target.closest('[data-ref-more]')){await load();return;}
      const button=event.target.closest('[data-ref-apply]');
      if(!button||busy)return;
      busy=true;syncSelection();
      try{
        let picked=[...selected.values()];
        if(tab==='file'){
          picked=[];
          for(const file of form.elements.references.files){
            const data=new FormData();data.append('file',file);
            const image=await request('/accounts/upload',{method:'POST',body:data});
            picked.push({id:image.asset_id,url:image.url,name:image.name||file.name});
          }
        }else if(tab==='history'){
          const result=await request('/image-jobs/save',send({images:picked.map(a=>a.url)}));
          picked=result.items.map((a,index)=>({...a,job_id:picked[index].job_id}));
        }
        if(!picked.length||!dialog.open)return;
        await (button.dataset.refApply==='all'?applyAll:apply)(picked);
        dialog.close();
      }catch(error){toast(error.message,true);}
      finally{busy=false;syncSelection();}
    });
    load();
  }
  return {open};
}
