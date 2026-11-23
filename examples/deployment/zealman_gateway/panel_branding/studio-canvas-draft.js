const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function installCanvasDraft({modal, toast}) {
  let revision = null, pending = null, timer, inflight, conflict = false, localError = false;
  let phase = '等待编辑', recovered = null;
  const key = () => window.__LICHTV_USER_ID__ ? 'lichtv-canvas-recovery:' + window.__LICHTV_USER_ID__ : null;
  const read = () => {try {return key() ? JSON.parse(localStorage.getItem(key())) : null;} catch {return null;}};
  function status(message) {
    phase = message;
    document.querySelectorAll('.lc-save-status').forEach(el => {el.textContent = phase;});
  }
  async function request(path, data, method = 'POST', headers = {}) {
    const response = await fetch(path, data === undefined ? {cache:'no-store'} : {method,headers:{'Content-Type':'application/json',...headers},body:JSON.stringify(data)});
    const result = await response.json();
    if (!response.ok) {
      const error = Error(result.detail || '保存失败');
      error.status = response.status;
      throw error;
    }
    return result;
  }
  function stage(value) {
    if (!key() || !Array.isArray(value?.projects)) return;
    if(recovered){
      status('先恢复本机草稿，再继续编辑');
      return;
    }
    pending = {value:JSON.parse(JSON.stringify(value)), at:Date.now()};
    const previous = read();
    if (previous?.dirty && !inflight && previous.base !== revision) conflict = true;
    if (!conflict) {
      try {localStorage.setItem(key(), JSON.stringify({...pending, dirty:true, base:revision}));localError = false;}
      catch {localError = true;}
    }
    status(conflict ? '待恢复 · 云端已有更新' : localError ? '本地副本空间不足 · 等待云端保存' : '待保存 · 已备份到本机');
    clearTimeout(timer);
    timer = setTimeout(() => flush().catch(() => {}), 550);
  }
  function flush() {
    if (inflight) return inflight.then(() => pending ? flush() : undefined);
    if (recovered) return Promise.reject(Error('请先在「草稿与历史」处理本机未同步草稿'));
    if (conflict) return Promise.reject(Error('云端已有更新。请在「草稿与历史」中恢复本机副本'));
    if (!pending) return Promise.resolve();
    if (revision === null) return Promise.reject(Error('尚未读取云端版本，请先恢复网络'));
    const writing = pending;
    status('正在保存…');
    inflight = request('/api/h3-canvas/canvas', writing.value, 'PUT', {'X-LichTV-Canvas-Revision':revision}).then(result => {
      revision = result.revision;
      if (pending === writing) pending = null;
      try {
        if (key()) localStorage.setItem(key(), JSON.stringify({...(pending || writing),dirty:Boolean(pending),base:revision}));
      } catch {}
      status(pending ? '待保存' : '已保存 ' + new Date().toLocaleTimeString());
    }).catch(error => {
      conflict = error.status === 409;
      if (conflict) recovered = pending || writing;
      status(conflict ? '保存冲突 · 请恢复副本' : '保存失败 · 点击草稿与历史重试');
      throw error;
    }).finally(() => {inflight = null;});
    return inflight;
  }
  async function mutate(path, options) {
    await flush();
    while (inflight) await flush();
    const headers = new Headers(options.headers);
    headers.set('X-LichTV-Canvas-Revision', revision);
    const operation = fetch(path, {...options, headers}).then(async response => {
      if (response.ok) {
        const result = await response.clone().json();
        revision = result.revision;
      }
      return response;
    }).finally(() => {inflight = null;});
    inflight = operation;
    return operation;
  }
  async function checkpoint() {
    await flush();
    await request('/studio-api/canvas/checkpoint', {});
  }
  async function history() {
    const local = recovered || pending || read();
    let versions = [], offline = false;
    try {versions = (await request('/studio-api/canvas/versions')).items;}
    catch {offline = true;}
    const localOptions = (local?.value?.projects || []).map(p => `<option value="local|${esc(p.id)}">本机 · ${esc(p.title||'未命名项目')}</option>`);
    const cloudOptions = versions.flatMap(v => v.projects.map(p => `<option value="${v.id}|${esc(p.id)}">${new Date(v.created_at*1000).toLocaleString()} · ${esc(p.title)}</option>`));
    const dialog = modal('画布草稿与历史', `<p class="ws-helper">${esc(phase)}${offline?' · 暂时无法读取云端历史':''}。恢复将创建独立副本。</p><label class="ws-label">恢复来源<select name="revision" required><option value="">选择本机草稿或云端版本</option>${localOptions.join('')}${cloudOptions.join('')}</select></label><footer><button class="ws-button" type="button" data-draft-retry>重试保存</button><button class="ws-button" type="button" data-draft-export ${local?'':'disabled'}>下载本机草稿</button><button class="ws-button ws-primary" type="submit">恢复为副本</button></footer>`,async form => {
      const [version_id,project_id] = form.elements.revision.value.split('|');
      const payload = version_id === 'local' ? {project:local.value.projects.find(p => p.id === project_id)} : {version_id,project_id};
      await (inflight || Promise.resolve()).catch(() => {});
      await request('/studio-api/canvas/restore-copy', payload);
      if (version_id === 'local') {
        try {localStorage.setItem(key(), JSON.stringify({...local,dirty:false}));} catch {}
        pending = null; recovered = null; conflict = false;
      }
      toast('恢复副本已创建');
      location.reload();
    });
    dialog.querySelector('[data-draft-retry]').onclick = () => {
      if(recovered&&recovered.base===revision){
        pending=recovered;recovered=null;conflict=false;
        flush().then(()=>location.reload()).catch(error=>toast(error.message,true));
      }else if(recovered)toast('云端版本已变化，请恢复为副本',true);
      else flush().then(()=>toast(phase)).catch(error=>toast(error.message,true));
    };
    dialog.querySelector('[data-draft-export]').onclick = () => {
      const url=URL.createObjectURL(new Blob([JSON.stringify(local.value)],{type:'application/json'}));
      const link=document.createElement('a');link.href=url;link.download='LichTV-画布草稿.json';link.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    };
  }
  setInterval(()=>{
    document.querySelectorAll('.lc-save-status').forEach(el=>{if(el.textContent!==phase)el.textContent=phase;});
    document.body.classList.toggle('lc-draft-recovery',Boolean(recovered));
    document.querySelectorAll('.cv-title,.cv-board,.cv-cast').forEach(el=>{el.inert=Boolean(recovered);});
  },400);
  window.addEventListener('beforeunload', event => {
    if (pending || recovered || inflight || read()?.dirty) {event.preventDefault();event.returnValue='';}
  });
  window.addEventListener('offline',()=>{if(pending)status('网络断开 · 稍后重试');});
  window.addEventListener('online',()=>flush().catch(()=>{}));
  window.lichtvCanvasDraft = {stage, checkpoint, flush, mutate, blocked:()=>Boolean(recovered), loaded(value) {
    if (pending || inflight) return;
    revision = value ?? null;
    const local=read();
    if (local?.dirty) {
      recovered=local;
      conflict = local.base !== revision;
      status(conflict ? '发现待恢复草稿' : '发现未同步草稿');
      toast('发现本机草稿，请先在「草稿与历史」中恢复或重试');
    } else checkpoint().catch(()=>{});
  }, history:()=>history().catch(error=>toast(error.message,true)),
    leaving:()=>!pending || confirm('画布改动尚未保存到云端。现在离开？')};
}
