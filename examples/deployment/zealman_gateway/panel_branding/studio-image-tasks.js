const labels={queued:'排队中',preparing:'准备素材',submitting:'提交中',running:'生成中',review:'需人工核对',done:'已完成',failed:'失败',cancelled:'已取消'};
const pending=new Set(['queued','preparing','submitting','running','review']);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const duration=seconds=>seconds<60?Math.max(0,Math.round(seconds))+' 秒':Math.floor(seconds/60)+' 分 '+Math.floor(seconds%60)+' 秒';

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
  async function load(){
    if(polling)return items;
    polling=true;
    try {
      ({items}=await request('/image-jobs'));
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
      return `<details data-job="${esc(job.id)}" ${expanded.has(job.id)?'open':''}><summary>${thumbnail?`<img src="${esc(thumbnail)}" alt="" loading="lazy">`:''}<span><strong>${esc((data.prompt||job.workflow).slice(0,90))}</strong><small>${esc(status)} · ${new Date(job.created_at*1000).toLocaleString('zh-CN')} · ${duration(ended-(job.submitted_at||job.created_at))}</small></span></summary>
        <p>${esc(line||job.error||job.wait_reason||'')}</p><dl><dt>提交人</dt><dd>${esc(job.username)}</dd><dt>模型／工作流</dt><dd>${esc(job.workflow)}</dd><dt>画幅／基础分辨率</dt><dd>${esc(data.aspect_ratio||'工作流默认')} / ${data.megapixels?esc(data.megapixels)+' MP':'工作流默认'}</dd><dt>提示词</dt><dd>${esc(data.prompt||'')}</dd><dt>参考图</dt><dd>${refs.length?refs.map((reference,index)=>/^\/(?:lichtv\/)?studio-api\//.test(reference)?`<a href="${esc(reference)}" target="_blank" rel="noopener">图 ${index+1}</a>`:`图 ${index+1}`).join(' · '):'无'}</dd></dl>
        <div class="ws-image-task-actions">${active&&!job.cancel_requested&&job.status!=='review'?'<button type="button" class="ws-button" data-it-action="cancel">取消</button>':''}${active?'':`<button type="button" class="ws-button" data-it-action="edit">复用参数</button><button type="button" class="ws-button" data-it-action="retry">重新生成</button><button type="button" class="ws-button" data-it-action="hide">移除记录</button>`}${thumbnail?'<button type="button" class="ws-button" data-it-action="result">查看产出</button>':''}</div></details>`;
    }).join('')||'<p>暂无生图任务。</p>';
  }
  function open(){
    dialog=modal('生图任务',`<p class="ws-helper">排队任务可立即取消。已开始的任务在节点确认前仍占用 GPU。历史清理保留图片素材。</p>
      <div class="ws-image-task-actions"><button type="button" class="ws-button" data-it-action="refresh">刷新</button><button type="button" class="ws-button" data-it-action="failed">清理失败记录</button><button type="button" class="ws-button" data-it-action="expired">清理 30 天前记录</button></div>
      <div class="ws-image-tasks-list">加载中…</div>`);
    dialog.addEventListener('click',async event=>{
      const action=event.target.closest('[data-it-action]')?.dataset.itAction;
      if(!action)return;
      const job=items.find(row=>row.id===event.target.closest('[data-job]')?.dataset.job);
      try {
        if(action==='cancel'){
          const status=await request('/accounts/jobs/'+job.id+'/cancel',json('POST',{}));
          toast(status.released===false?'已发出取消请求，等待节点确认':'已取消，排队占用已释放');
        }
        if(action==='hide'&&confirm('从生图历史中移除这条记录？'))await request('/image-jobs/'+job.id,{method:'DELETE'});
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
    load().catch(error=>toast(error.message,true));
  }
  return {open,load};
}
