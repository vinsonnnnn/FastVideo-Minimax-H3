const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function installFramePicker({modal,toast}){
 async function request(path,options={},sendRequest=fetch){const response=await sendRequest('/studio-api'+path,options);const data=await response.json();if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'参考帧设置失败');return data;}
 const send=(body,method='POST')=>({method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
 async function open({projectId,nodeId,onSaved,native=false}){
  if(native)await window.lichtvCanvasDraft.flush();
  const sendMutation = native ? window.lichtvCanvasDraft.mutate : fetch;
  const base='/production/projects/'+projectId+'/shots/'+nodeId;
  const [sources,canvas]=await Promise.all([request(base+'/reference-sources'),fetch('/api/h3-canvas').then(r=>r.json())]);
  const project=canvas.files.canvas.projects.find(p=>p.id===projectId),node=project?.nodes.find(n=>n.id===nodeId);if(!node)throw Error('镜头不存在，请重新打开画布');
  let uploaded=node.continuity?.frame==='upload'?node.continuity.reference_asset_id:null;
  const items=sources.items;const preferred=items.findIndex(i=>i.job_id===node.continuity?.source_job_id||i.scene_id===node.continuity?.source_node_id);let current=Math.max(0,preferred>=0?preferred:items.length-1);
  const dialog=modal('选一帧，让镜头自然衔接。',`<p class="ws-helper">从本项目已完成的前序镜头中选取任意时刻，也可上传自己的图片。保存占用第9参考图槽，不启动视频生成。</p><label class="ws-label">来源镜头<select name="source" ${!items.length?'disabled':''}>${items.map((i,index)=>`<option value="${index}" ${index===current?'selected':''}>${esc(i.title)} · ${i.seconds}秒</option>`).join('')||'<option>还没有已完成的前序镜头</option>'}</select></label><div class="fp-video" ${!items.length?'hidden':''}><video controls preload="auto" playsinline></video><div class="fp-scrub"><input name="time" type="range" min="0" max="1" step="0.001" value="0" aria-label="选择参考帧时间"><output>0.00 秒</output></div><div class="pd-actions"><button type="button" class="ws-button" data-fp-random>随机看一帧</button><button type="button" class="ws-button" data-fp-video>使用视频当前帧</button></div></div><div class="fp-upload"><label class="ws-button pd-file">上传自己的参考图片<input name="image" type="file" hidden accept="image/png,image/jpeg,image/webp"></label><img ${uploaded?'src="'+esc(node.continuity_frame?.url||'')+'"':'hidden'} alt="自选参考图"><small data-fp-mode>${uploaded?'当前使用上传图片':items.length?'当前使用视频选帧':'请先上传图片'}</small></div><footer><button type="submit" class="ws-button ws-primary">保存为镜头参考</button></footer>`,async form=>{
   const source=items[Number(form.elements.source.value)];if(!uploaded&&!source)throw Error('请选择已完成的视频或上传图片');
   const video=dialog.querySelector('video');const timestamp=Number(form.elements.time.value);if(!uploaded&&(!Number.isFinite(video.duration)||video.duration<=0))throw Error('视频尚未加载完成，请稍候');
   const link=uploaded?{enabled:true,frame:'upload',reference_asset_id:uploaded}:{enabled:true,frame:'at',source_node_id:source.scene_id,source_job_id:source.job_id,timestamp};
   await request(base+'/continuity',send(link,'PUT'),sendMutation);const data=await request(base+'/prepare-reference',send({}),sendMutation);await onSaved?.(data.project);window.dispatchEvent(new CustomEvent('lichtv:reference-saved',{detail:{projectId,nodeId}}));toast('参考帧已保存，可继续编辑或生成');
  });
  const video=dialog.querySelector('video'),slider=dialog.querySelector('[name=time]'),label=dialog.querySelector('output'),mode=dialog.querySelector('[data-fp-mode]'),preview=dialog.querySelector('.fp-upload img');
  function selectVideo(){uploaded=null;preview.hidden=true;mode.textContent='当前使用视频选帧';}
  function seek(value){const max=Math.max(0,(video.duration||1)-.001);value=Math.min(max,Math.max(0,value));slider.value=value;video.currentTime=value;label.textContent=value.toFixed(2)+' / '+(video.duration||0).toFixed(2)+' 秒';}
  function loadSource(){if(!items.length)return;const source=items[current];video.src=source.url;video.addEventListener('loadedmetadata',()=>{slider.max=Math.max(0,video.duration-.001);seek(node.continuity?.source_job_id===source.job_id?node.continuity.timestamp||0:0);},{once:true});}
  dialog.querySelector('[name=source]').addEventListener('change',e=>{current=Number(e.target.value);selectVideo();loadSource();});
  slider.addEventListener('input',()=>{video.pause();selectVideo();seek(Number(slider.value));});video.addEventListener('seeked',()=>{label.textContent=Number(slider.value).toFixed(2)+' / '+(video.duration||0).toFixed(2)+' 秒';});
  dialog.querySelector('[data-fp-random]').addEventListener('click',()=>{if(!Number.isFinite(video.duration))return;selectVideo();video.pause();seek(Math.random()*Math.max(0,video.duration-.001));});
  dialog.querySelector('[data-fp-video]').addEventListener('click',()=>{selectVideo();video.pause();seek(video.currentTime);});
  dialog.querySelector('[name=image]').addEventListener('change',async e=>{const file=e.target.files[0];if(!file)return;const submit=dialog.querySelector('[type=submit]');submit.disabled=true;try{const body=new FormData();body.append('file',file);const image=await request('/accounts/upload',{method:'POST',body});uploaded=image.asset_id;preview.src=image.url;preview.hidden=false;mode.textContent='当前使用上传图片';}catch(error){toast(error.message,true);}finally{submit.disabled=false;}});
  loadSource();
 }
 window.addEventListener('lichtv:choose-reference',e=>open(e.detail).catch(error=>toast(error.message,true)));
 return {open};
}
