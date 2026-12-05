import {requestId} from '/studio-request-id.js';
import {createCheckout} from '/studio-checkout.js';
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = value => Number(value || 0).toLocaleString('zh-CN');
const money = cents => '¥' + (cents / 100).toFixed(2);
const stamp = value => new Date(value * 1000).toLocaleString('zh-CN');
const creditRoles=['admin','operations_admin','support'];
const creditKinds={signup_bonus:'注册赠送',internal_grant:'内部加分',internal_reclaim:'内部回收',grant_expired:'赠送到期',topup:'充值',generation:'生成扣费',refund:'退款',admin_adjustment:'历史调整'};
const creditOptions=Object.entries(creditKinds).map(([value,label])=>`<option value="${value}">${label}</option>`).join('');
const videoTime=value=>{const seconds=Math.floor(value/2);return (seconds>=60?Math.floor(seconds/60)+' 分 ':'')+seconds%60+' 秒';};
const expiry=value=>{const hours=Math.max(0,Math.ceil((value-Date.now()/1000)/3600));return hours?`剩余 ${Math.floor(hours/24)} 天 ${hours%24} 小时`:'已到期';};
const dateFilter=(form,keys)=>{const params=new URLSearchParams();for(const key of keys){const value=form.elements[key]?.value;if(value)params.set(key,['after','before'].includes(key)?new Date(value).getTime()/1000:value);}return params;};
const labels = {queued:'排队中',preparing:'准备素材',submitting:'正在提交',running:'生成中',done:'已完成',failed:'失败 · 已退款',cancelled:'已取消 · 已退款',review:'待管理员核对'};

export function createMembership({toast, modal, refresh, openView}) {
  const state = {user:null, csrf:'', config:null, wallet:null, jobs:[], workflows:[], admin:null, view:'wallet', image:null, references:[], draft:{prompt:'',seconds:5,quality:'0.4',ratio:'16:9 (Widescreen)',mode:'single',workflow:''}, busy:false, lastOrder:null};
  const baseFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const url = new URL(input instanceof Request ? input.url : input, location.href);
    const method = (init.method || (input instanceof Request ? input.method : 'GET')).toUpperCase();
    if (url.origin === location.origin && !['GET','HEAD','OPTIONS'].includes(method)) {
      const headers = new Headers(init.headers || (input instanceof Request ? input.headers : undefined));
      if(state.csrf) headers.set('X-LichTV-CSRF', state.csrf);
      init = {...init, headers};
    }
    return baseFetch(input, init);
  };
  const originalOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function(method,url,...args) {this.__lichtvSameOrigin=new URL(url,location.href).origin===location.origin;return originalOpen.call(this,method,url,...args);};
  const originalSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function(...args) {
    if(state.csrf && this.__lichtvSameOrigin) this.setRequestHeader('X-LichTV-CSRF', state.csrf);
    return originalSend.apply(this,args);
  };
  async function api(path, body) {
    const response = await fetch('/studio-api/accounts' + path, body === undefined ? {} : {method:'POST', headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    const data = await response.json();
    if(!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求内容不正确，请检查后重试');
    return data;
  }
  function renderAccount() {
    document.querySelectorAll('[data-action="account"]').forEach(el => {
      el.textContent = state.user ? `${fmt(state.user.credits)} 积分 · ${state.user.username}${state.unread?' · '+state.unread+' 条积分提醒':''}` : '登录 / 注册';
      el.classList.add('mb-account');el.setAttribute('aria-label','账号与积分');
    });
    document.querySelectorAll('[data-software-admin]').forEach(el=>el.hidden=!['admin','software_admin'].includes(state.user?.role));
    document.body.classList.toggle('member-admin', creditRoles.includes(state.user?.role));
    document.querySelectorAll('[data-members-admin]').forEach(el => el.hidden=!creditRoles.includes(state.user?.role));
  }
  function isolateCanvas(userId) {
    const previous=localStorage.getItem('lichtv-canvas-owner');
    if(previous!==userId){state.references=[];state.image=null;}
    if(previous!==userId)for(const storage of [localStorage,sessionStorage])for(const key of Object.keys(storage))if(key.startsWith('h3-')||key.startsWith('h3file:')||key==='lichtv-last-image')storage.removeItem(key);
    if(userId)localStorage.setItem('lichtv-canvas-owner',userId);else localStorage.removeItem('lichtv-canvas-owner');
    window.__LICHTV_USER_ID__=userId||null;
  }
  async function bootstrap() {
    state.config = await api('/public');
    try {const data=await api('/me');state.user=data.user;state.csrf=data.csrf;state.unread=data.credit_notifications||0;} catch {state.user=null;state.csrf='';}
    isolateCanvas(state.user?.id||'');renderAccount();return state.user;
  }
  function auth(register=false) {
    const dialog=modal(register?'创建 LichTV 账号':'欢迎回到 LichTV',`<p class="st-dialog-note">${register?'符合条件的新用户注册即到账 1,000 积分，有效期 5 天。每个设备仅限一次，发放以服务端校验为准。':'登录后管理你的作品、任务与积分。'}</p><label class="st-field">账号<input name="username" autocomplete="username" minlength="3" maxlength="32" required placeholder="3–32位字母、数字或中文"></label><label class="st-field">密码<input name="password" type="password" autocomplete="${register?'new-password':'current-password'}" minlength="10" maxlength="128" required placeholder="至少10位"></label><p class="st-dialog-note">视频生成按提交时长计费：每秒2积分；执行失败自动退回。</p><footer><button type="button" class="st-button" data-switch>${register?'已有账号，去登录':'创建账号'}</button><button type="submit" class="st-button st-button-white">${register?'创建账号':'登录'}</button></footer>`, async form => {
      const data=await api(register?'/register':'/login',{username:form.elements.username.value,password:form.elements.password.value});
      state.user=data.user;state.csrf=data.csrf;location.reload();
    });
    dialog.querySelector('[data-switch]').onclick=()=>{dialog.close();auth(!register);};
  }
  function requireLogin() {if(state.user)return true;auth();return false;}
  async function enter(view) {
    state.view=view;
    if(!requireLogin())return;
    if(view==='wallet'){state.wallet=await api('/wallet');state.user=state.wallet.user;if(state.unread){await api('/wallet/notifications/read',{});state.unread=0;}}
    else if(view==='members-admin'){if(!creditRoles.includes(state.user.role))throw Error('需要积分管理权限');state.admin=await api('/admin');}
    else {const [jobs,workflows]=await Promise.all([api('/jobs'),api('/workflows')]);state.jobs=jobs.items;state.queue=jobs.queue_size;state.userConcurrency=jobs.user_concurrency;state.workflows=workflows.items;}
    renderAccount();refresh();
  }
  const checkout=createCheckout({toast,modal,onUpdate:async order=>{state.lastOrder=order;await enter('wallet');}});
  function wallet() {
    const data=state.wallet;
    if(!data)return '<p class="mb-empty">正在读取积分账户…</p>';
    return `<div class="mb-heading"><div><span class="ws-eyebrow">YOUR ACCOUNT</span><h1>我的积分</h1><p>${esc(state.user.username)} · ${state.user.internal?'内部账号':'LichTV 账号'}</p></div><div><button class="ws-button" data-mb="password">修改密码</button> <button class="ws-button" data-mb="logout">退出登录</button></div></div><section class="mb-balance"><div><span>可用积分</span><strong>${fmt(state.user.credits)}</strong><p>每秒2积分 · 5秒视频消耗10积分 · 1分钟消耗120积分</p></div><span class="mb-balance-mark">L</span></section>${walletLots(data.wallet)}<p class="mb-note">注册赠送仅用于生成，不可转让、提现或开票，不计入充值活动。</p><h2>积分套餐</h2><div class="mb-packages">${data.packages.map(p=>`<button data-mb-package="${p.id}"><span>${fmt(p.credits)} <small>积分</small></span><strong>${money(p.price_cents)}</strong><em>创建充值订单 →</em></button>`).join('')}</div><p class="mb-note">套餐积分为付费积分，永不过期。支付宝、微信扫码订单在支付确认后自动到账。待配置渠道暂不可付款；人工订单仍由管理员核实收款。</p>${state.lastOrder?`<div class="mb-order-notice">${esc(state.lastOrder.message)}<br>订单号：<code>${esc(state.lastOrder.id)}</code> · ${money(state.lastOrder.price_cents)} / ${fmt(state.lastOrder.credits)}积分</div>`:''}<h2>充值订单</h2><div class="mb-table-wrap"><table><thead><tr><th>订单号 / 时间</th><th>积分</th><th>金额</th><th>方式 / 状态</th><th>操作</th></tr></thead><tbody>${data.orders.map(o=>`<tr><td><code>${esc(o.id)}</code><small>${stamp(o.created_at)}</small></td><td>${fmt(o.credits)}</td><td>${money(o.price_cents)}</td><td>${({alipay:'支付宝',wechatpay:'微信支付',manual:'人工核实'})[o.channel||'manual']} · ${o.status==='paid'?'已到账':o.status==='closed'?'已关闭':o.channel==='manual'?'待核实收款':'待付款'}</td><td><button class="ws-button" data-payment-order="${o.id}">${o.status==='paid'?'查看订单':'付款 / 查单'}</button></td></tr>`).join('')||'<tr><td colspan="5">暂无订单</td></tr>'}</tbody></table></div><h2>积分明细</h2>${ledgerFilter(false)}<div class="mb-table-wrap"><table><thead><tr><th>时间</th><th>说明</th><th>变动</th><th>余额</th></tr></thead><tbody>${data.ledger.map(l=>`<tr><td>${stamp(l.created_at)}</td><td>${esc(l.reason)}</td><td class="${l.delta>0?'mb-positive':''}">${l.delta>0?'+':''}${fmt(l.delta)}</td><td>${fmt(l.balance)}</td></tr>`).join('')||'<tr><td colspan="4">暂无积分明细</td></tr>'}</tbody></table></div>`;
  }
  function walletLots(wallet={}) {
    const names={signup:'注册赠送',paid:'充值积分',internal:'内部赠送'};
    const cards=Object.entries(names).map(([source,name])=>{
      const lot=wallet.lots?.find(item=>item.source===source);
      const ttl=lot?.next_expiry?expiry(lot.next_expiry):source==='paid'||lot?.permanent?'永久有效':source==='signup'?'到账起 5 天':'按发放批次';
      const permanent=lot?.next_expiry&&lot?.permanent?` · 其中 ${fmt(lot.permanent)} 永久有效`:'';
      return `<article><span>${name}</span><strong>${fmt(lot?.credits)}</strong><small>${ttl}${permanent}</small><p>约可生成 ${videoTime(lot?.credits||0)} 视频</p></article>`;
    }).join('');
    return `<div class="mb-credit-pools">${cards}</div>${wallet.historical?`<p class="mb-note">历史余额 ${fmt(wallet.historical)} 积分 · 原有效期保留</p>`:''}${wallet.notifications?.map(n=>`<p class="mb-order-notice">${stamp(n.created_at)} · ${names[n.source]}到期提醒 · 当时剩余 ${fmt(n.credits)} 积分，可生成约 ${videoTime(n.credits)} 视频 · 到期时间 ${stamp(n.expires_at)}</p>`).join('')||''}`;
  }
  function ledgerFilter(admin) {
    const filter=admin?state.creditFilter:state.walletFilter;
    const fields=admin?`<label>账号 <input name="account" value="${esc(filter?.get('account'))}"></label><label>操作人 <input name="actor" value="${esc(filter?.get('actor'))}"></label>`:'';
    const dates=['after','before'].map((key,i)=>{
      const value=filter?.get(key);
      const date=value?new Date(+value*1000-new Date(+value*1000).getTimezoneOffset()*60000).toISOString().slice(0,16):'';
      return `<label>${i?'至':'从'} <input type="datetime-local" name="${key}" value="${date}"></label>`;
    }).join('');
    return `<form class="mb-credit-filter" data-credit-filter="${admin?'admin':'wallet'}">${fields}<label>类型 <select name="kind"><option value="">全部</option>${creditOptions.replace(`value="${filter?.get('kind')}"`,`value="${filter?.get('kind')}" selected`)}</select></label>${dates}<button class="ws-button">筛选</button>${admin?`<a class="ws-button" href="/studio-api/accounts/admin/credits/ledger?export=true&${esc(filter?.toString()||'')}">导出 CSV</a>`:''}</form>`;
  }
  function resultLinks(result) {
    const links=new Set();
    function walk(value) {if(typeof value==='string'&&value.startsWith('/studio-api/accounts/media/'))links.add(value);else if(Array.isArray(value))value.forEach(walk);else if(value&&typeof value==='object')Object.values(value).forEach(walk);}
    walk(result);
    return [...links].map((url,i)=>`<a class="ws-button" href="${esc(url)}" target="_blank" rel="noopener">查看产出 ${i+1} ↗</a>`).join('');
  }
  function jobProgress(job){
    if(job.status==='queued'){
      const position=job.queue_position?'预计第 '+job.queue_position+' 位':'等待派发资格';
      const seconds=job.estimated_wait_seconds;
      const estimate=seconds==null?'等待时间暂无估计':seconds===0?'预计即将派发':'历史耗时估计约 '+Math.max(1,Math.ceil(seconds/60))+' 分钟';
      return `<p>${position} · ${estimate}</p>`;
    }
    if(job.status!=='running')return '';
    const elapsed=job.submitted_at?Math.max(0,Math.round(Date.now()/1000-job.submitted_at)):null;
    return `<p>${job.progress==null?'GPU 执行中':`<progress max="100" value="${job.progress}"></progress> ${Math.round(job.progress)}%`}${elapsed==null?'':' · 已运行 '+elapsed+' 秒'}</p>`;
  }
  function queueSummary() {
    return `<aside class="mb-queue-info"><span>GPU QUEUE</span><strong>${fmt(state.queue)}</strong><p>全站待处理任务</p><p>每个账号同时执行 ${state.userConcurrency||1} 个任务。位次随兼容节点和轮转变化。</p><hr><p>每个人拥有独立的任务和产出。排队期间可以取消，积分原路退回；已开始的任务将继续执行。</p><button class="ws-button" data-mb="wallet">查看我的积分</button></aside>`;
  }
  function jobList() {
    return `<div class="mb-jobs">${state.jobs.map(j=>`<article><header><strong>${esc(j.workflow.replace(/^API-/,''))}</strong><span class="mb-status">${labels[j.status]||esc(j.status)}</span></header><p>${stamp(j.created_at)} · ${j.seconds?j.seconds+'秒 · ':''}${j.cost}积分</p>${j.node_id?`<p>执行节点：${esc(j.node_id)}</p>`:''}${jobProgress(j)}${j.wait_reason?`<p>${esc(j.wait_reason)}</p>`:''}${j.error?`<p class="mb-error">${esc(j.error)}</p>`:''}<div>${resultLinks(j.result)}${j.status==='queued'?`<button class="ws-button" data-mb-cancel="${j.id}">取消并退回积分</button>`:''}</div></article>`).join('')||'<p class="mb-empty">暂无生成任务。</p>'}</div>`;
  }
  function jobs() {
    return `<div class="mb-heading"><div><h1>任务列表</h1><p>查看生成进度、结果和积分扣退记录。</p></div><div><button class="ws-button" data-mb="reload">刷新任务</button> <button class="ws-button ws-primary" data-mb="create">视频生成</button></div></div><div class="mb-create-grid"><section aria-label="我的生成记录">${jobList()}</section>${queueSummary()}</div>`;
  }
  function createVideo() {
    const video=state.workflows.filter(w=>w.credits_per_second===2).sort((a,b)=>Number(a.reference_required)-Number(b.reference_required));
    const workflow=video.find(w=>w.id===state.draft.workflow)||video[0];
    const qualityOptions=workflow?.video_qualities||[];
    if(!qualityOptions.includes(Number(state.draft.quality)))state.draft.quality=String(qualityOptions[0]||0.4);
    return `<div class="mb-heading"><div><h1>视频生成</h1><p>每秒 2 积分，支持单镜头和批量提交。</p></div><button class="ws-button" data-mb="jobs">查看任务列表</button></div><div class="mb-create-grid"><form id="mb-generation"><label class="st-field">工作流<select name="workflow">${video.map(w=>`<option value="${esc(w.id)}" ${workflow?.id===w.id?'selected':''}>${esc(w.id.replace(/^API-/,''))}${w.reference_required?'（需参考图）':''}</option>`).join('')}</select></label><div class="mb-input-row"><label class="st-field">画幅<select name="ratio">${[['16:9 (Widescreen)','横屏 16:9'],['9:16 (Portrait Widescreen)','竖屏 9:16'],['1:1 (Square)','方形 1:1']].map(([v,t])=>`<option value="${v}" ${v===state.draft.ratio?'selected':''}>${t}</option>`).join('')}</select></label><label class="st-field">基础分辨率<select name="quality" ${qualityOptions.length?'':'disabled'}>${qualityOptions.map(q=>`<option value="${q}" ${Number(state.draft.quality)===q?'selected':''}>${({0.4:'480p 级',0.9:'720p 级',2:'1080p 级 · 试用'})[q]}</option>`).join('')||'<option>工作流预设</option>'}</select></label></div><label class="st-field">镜头描述<textarea name="prompt" rows="5" required maxlength="20000" placeholder="描述人物、场景、动作与声音；批量时每行一个镜头。">${esc(state.draft.prompt)}</textarea></label><div class="mb-input-row"><label class="st-field">每段时长（秒）<input name="seconds" type="number" min="1" max="15" value="${state.draft.seconds}" required></label><label class="st-field">提交模式<select name="mode"><option value="single" ${state.draft.mode==='single'?'selected':''}>单镜头</option><option value="batch" ${state.draft.mode==='batch'?'selected':''}>批量：每行一个镜头</option></select></label></div><label class="st-field">镜头参考图</label><div class="mb-reference-slots">${Array.from({length:9},(_,i)=>{const ref=state.references[i];return `<div class="mb-ref-slot" role="button" tabindex="0" data-mb-ref-pick="${i}" aria-label="图片${i+1}">${ref?`<img src="${esc(ref.url)}" alt="图片${i+1} ${esc(ref.name||'参考图')}"><button type="button" data-mb-ref-remove="${i}" aria-label="移除图片${i+1}">×</button>`:'＋'}<small>图${i+1}</small></div>`;}).join('')}</div><div class="pd-actions"><label class="ws-button">上传参考图<input type="file" name="reference" accept="image/png,image/jpeg,image/webp" multiple hidden></label><button type="button" class="ws-button" data-mb="choose-reference">从我的素材选择</button></div><small>支持最多9张参考图，可在描述中用 &lt;Picture 1&gt; 等标记引用。参考图会随任务一起保存。</small><div class="mb-estimate">预计 <strong id="mb-cost">${Number(state.draft.seconds)*2*(state.draft.mode==='batch'?Math.max(1,state.draft.prompt.split('\n').filter(x=>x.trim()).length):1)}</strong> 积分 <span>余额 ${fmt(state.user?.credits)}</span></div><button class="ws-button ws-primary" type="submit" ${state.busy||!video.length?'disabled':''}>提交生成任务 →</button><p class="mb-note">每段1–15秒，高清档耗时和显存需求更高，实际成片尺寸以工作流输出为准。批量最多20段，逐条入队；余额不足时保留已经提交的任务。</p></form>${queueSummary()}</div>`;
  }
  function admin() {
    const data=state.admin;if(!data)return '<p class="mb-empty">正在加载用户管理…</p>';
    const superuser=state.user.role==='admin';
    if(state.user.role==='support')return `<h1>积分流水</h1>${ledgerFilter(true)}${creditLedger(data.ledger)}`;
    return `<div class="mb-heading"><div><span class="ws-eyebrow">ADMINISTRATION</span><h1>用户管理</h1><p>账号、积分调整与人工收款核验，操作均保留积分流水。</p></div><div><button class="ws-button" data-payment-setup>支付配置状态</button> <button class="ws-button" data-mb="reload">刷新</button></div></div><div class="pd-actions"><button class="ws-button" data-mb="credit-batch">CSV 批量加分</button> <button class="ws-button" data-mb="credit-internal">导入内部账号</button> <button class="ws-button" data-mb="credit-report">积分成本与转化</button> ${superuser?'<button class="ws-button" data-mb="credit-audit">审计与风控告警</button>':''}</div><h2>用户账号</h2><div class="mb-table-wrap"><table><thead><tr><th>账号 / 角色</th><th>积分余额</th><th>状态</th><th>管理</th></tr></thead><tbody>${data.users.map(u=>`<tr><td>${esc(u.username)}<small>${u.internal?'内部账号':esc(u.role)}</small></td><td>${fmt(u.credits)}</td><td>${u.status==='active'?'正常':'已停用'}</td><td><button class="ws-button" data-mb-adjust="${u.id}">调整积分</button> ${superuser&&['member','operations_admin','support'].includes(u.role)?`<button class="ws-button" data-credit-staff="${u.id}">员工权限</button>`: ''} ${superuser&&u.role==='member'?`<button class="ws-button" data-mb-user="${u.id}" data-status="${u.status==='active'?'disabled':'active'}">${u.status==='active'?'停用':'启用'}</button>`:''}</td></tr>`).join('')}</tbody></table></div><div ${superuser?'':'hidden'}><h2>充值核验</h2><div class="mb-table-wrap"><table><thead><tr><th>账号 / 订单</th><th>套餐</th><th>金额</th><th>操作</th></tr></thead><tbody>${data.orders.map(o=>`<tr><td>${esc(o.username)}<small><code>${o.id}</code></small></td><td>${fmt(o.credits)}积分</td><td>${money(o.price_cents)}</td><td>${o.status==='paid'?'已入账':o.channel&&o.channel!=='manual'?`<span>${o.channel==='alipay'?'支付宝':'微信支付'}</span> <button class="ws-button" data-payment-admin-refresh="${o.id}">向平台查单</button>`:`<button class="ws-button ws-primary" data-mb-confirm="${o.id}">核实收款并入账</button>`}</td></tr>`).join('')||'<tr><td colspan="4">暂无充值订单</td></tr>'}</tbody></table></div>${data.review_jobs.length?`<h2>需核对的GPU任务</h2><p class="mb-note">提交响应中断的任务不会自动重试或退款。先核对GPU队列和历史，避免重复生成。</p>${data.review_jobs.map(j=>`<article class="mb-review"><code>${j.id}</code><p>执行节点：${esc(j.node_id||'primary')} · GPU任务号：${esc(j.prompt_id||'未确认')}</p><p>${esc(j.error)}</p><button class="ws-button" data-mb-resolve="${j.id}">登记GPU任务号 / 核实退款</button></article>`).join('')}`:''}</div><h2>积分流水</h2>${ledgerFilter(true)}<div class="mb-table-wrap"><table><thead><tr><th>账号</th><th>说明</th><th>变动</th><th>时间</th></tr></thead><tbody>${data.ledger.map(l=>`<tr><td>${esc(l.username)}</td><td>${esc(l.reason)}</td><td>${l.delta>0?'+':''}${fmt(l.delta)}</td><td>${stamp(l.created_at)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  function render(view) {state.view=view;return `<div class="mb-workspace">${view==='wallet'?wallet():view==='members-admin'?admin():view==='video-create'?createVideo():jobs()}</div>`;}
  setInterval(async()=>{
    const view=state.view;
    if(!state.user||!['video-create','member-jobs'].includes(view)||state.busy||document.querySelector('dialog[open]'))return;
    try {
      const [jobs,account]=await Promise.all([api('/jobs'),api('/me')]);
      if(state.view!==view||state.busy)return;
      state.jobs=jobs.items;state.queue=jobs.queue_size;state.userConcurrency=jobs.user_concurrency;state.user=account.user;renderAccount();
      const balance=document.querySelector('.mb-estimate span');if(balance)balance.textContent='余额 '+fmt(state.user.credits);
      const current=document.querySelector('.mb-jobs');
      if(current){
        const template=document.createElement('template');
        template.innerHTML=jobList();
        current.replaceWith(template.content.firstElementChild);
      }
      const counter=document.querySelector('.mb-queue-info strong');
      if(counter)counter.textContent=fmt(state.queue);
    }catch {}
  },5000);
  function preferReferenceWorkflow(){if(state.references.some(Boolean)&&!state.workflows.find(w=>w.id===state.draft.workflow)?.reference_required){const ref=state.workflows.find(w=>w.reference_required&&w.credits_per_second===2);if(ref)state.draft.workflow=ref.id;}}
  async function chooseReference(){const response=await fetch('/studio-api/canvas/assets'),data=await response.json();if(!response.ok)throw Error(data.detail||'素材读取失败');modal('选择我的参考图',`<div class="mb-reference-slots">${data.items.map(i=>`<button type="button" class="mb-ref-slot" data-mb-use-asset="${i.id}" data-url="${esc(i.url)}" data-name="${esc(i.name)}"><img src="${esc(i.url)}" alt="${esc(i.name)}"><small>${esc(i.name)}</small></button>`).join('')||'<p class="ws-helper">还没有素材，可以先上传参考图。</p>'}</div>`);}
  document.addEventListener('click',event=>{const remove=event.target.closest('[data-mb-ref-remove]');if(remove){event.stopPropagation();state.references[Number(remove.dataset.mbRefRemove)]=null;refresh();return;}const pick=event.target.closest('[data-mb-ref-pick]');if(pick){state.refSlot=Number(pick.dataset.mbRefPick);document.querySelector('#mb-generation [name=reference]')?.click();return;}const use=event.target.closest('[data-mb-use-asset]');if(use){const index=state.references.findIndex(r=>!r),slot=index>=0?index:state.references.length;if(slot>=9){toast('最多9张参考图');return;}state.references[slot]={id:use.dataset.mbUseAsset,url:use.dataset.url,name:use.dataset.name};preferReferenceWorkflow();use.closest('dialog')?.close();refresh();}if(event.target.closest('[data-mb="choose-reference"]'))chooseReference().catch(error=>toast(error.message));});
  document.addEventListener('keydown',event=>{const target=event.target.closest('[data-mb-ref-pick]');if(target&&['Enter',' '].includes(event.key)){event.preventDefault();target.click();}});
  document.addEventListener('change',event=>{if(event.target.name!=='reference'||!event.target.closest('#mb-generation')||!event.target.files.length)return;const files=[...event.target.files];(async()=>{const available=9-state.references.filter(Boolean).length+(state.references[state.refSlot]?1:0);if(files.length>available)throw Error('参考图合计最多9张，请减少文件或先移除图片');state.busy=true;toast('正在保存参考图…');for(const file of files){const body=new FormData();body.append('file',file);const response=await fetch('/studio-api/accounts/upload',{method:'POST',body});const data=await response.json();if(!response.ok)throw Error(data.detail||'参考图上传失败');let slot=state.refSlot;if(slot==null){slot=state.references.findIndex(r=>!r);if(slot<0)slot=state.references.length;}state.references[slot]={id:data.asset_id,url:data.url,name:data.name};state.refSlot=null;}preferReferenceWorkflow();toast('参考图已保存');})().catch(error=>toast(error.message)).finally(()=>{state.busy=false;refresh();});});
  function estimate(form) {
    const count=form.elements.mode.value==='batch'?form.elements.prompt.value.split('\n').filter(x=>x.trim()).length:1;
    const cost=(Number(form.elements.seconds.value)||0)*2*Math.max(1,count);
    document.querySelector('#mb-cost').textContent=fmt(cost);return cost;
  }
  document.addEventListener('input',e=>{const form=e.target.closest('#mb-generation');if(form){for(const key of ['prompt','seconds','mode','workflow','quality','ratio'])state.draft[key]=form.elements[key].value;estimate(form);if(e.target.name==='workflow')refresh();}});
  function creditLedger(rows) {
    return `<div class="mb-table-wrap"><table><thead><tr><th>账号</th><th>操作人</th><th>说明</th><th>变动</th><th>时间</th></tr></thead><tbody>${rows.map(l=>`<tr><td>${esc(l.username)}</td><td>${esc(l.operator||'系统')}</td><td>${esc(l.reason)}</td><td>${l.delta>0?'+':''}${fmt(l.delta)}</td><td>${stamp(l.created_at)}</td></tr>`).join('')}</tbody></table></div>`;
  }
  document.addEventListener('submit',async e=>{
    const form=e.target;
    if(!form.dataset.creditFilter)return;
    e.preventDefault();
    try {
      const admin=form.dataset.creditFilter==='admin';
      const filter=dateFilter(form,['account','actor','kind','after','before']);
      if(admin){state.creditFilter=filter;state.admin.ledger=(await api('/admin/credits/ledger?'+filter)).items;}
      else{state.walletFilter=filter;state.wallet=await api('/wallet?'+filter);}
      refresh();
    }catch(error){toast(error.message);}
  });
  document.addEventListener('submit',async e=>{
    if(e.target.id!=='mb-generation')return;e.preventDefault();
    if(state.busy)return;
    const form=e.target, button=form.querySelector('[type="submit"]');
    try {
      const prompts=form.elements.mode.value==='batch'?form.elements.prompt.value.split('\n').map(x=>x.trim()).filter(Boolean):[form.elements.prompt.value.trim()];
      if(!prompts.length||prompts.length>20)throw Error('请填写1–20段镜头描述');
      if(estimate(form)>state.user.credits)throw Error('积分不足，请先充值');
      state.busy=true;button.disabled=true;button.textContent='正在提交…';
      const images=Array.from({length:state.references.length},(_,i)=>state.references[i]?.url||'');
      const selected=state.workflows.find(w=>w.id===form.elements.workflow.value);if(selected?.reference_required&&!images.some(Boolean))throw Error('此工作流需要参考图，请上传或选择U03文生视频');
      if(images.some(Boolean)&&!selected?.reference_required)throw Error('当前是文生视频工作流，请切换U00等参考生视频工作流，或移除参考图');
      let submitted=0;state.retryKeys ||= new Map();
      for(const [index,prompt] of prompts.entries()){const payload={workflow_id:form.elements.workflow.value,prompt,seconds:Number(form.elements.seconds.value),images,aspect_ratio:form.elements.ratio.value,...(selected?.video_qualities?.length?{megapixels:Number(form.elements.quality.value)}:{})};const fingerprint=JSON.stringify([index,payload]);if(!state.retryKeys.has(fingerprint))state.retryKeys.set(fingerprint,requestId());await api('/jobs',{...payload,idempotency_key:state.retryKeys.get(fingerprint)});state.retryKeys.delete(fingerprint);submitted++;}
      toast(`已提交${submitted}个任务，按队列顺序生成`);await bootstrap();await enter(state.view);
    } catch(error){toast(error.message);}
    finally{state.busy=false;button.disabled=false;button.textContent='提交生成任务 →';}
  });
  document.addEventListener('click',async e=>{
    const target=e.target.closest('[data-mb],[data-mb-package],[data-mb-cancel],[data-mb-adjust],[data-mb-user],[data-mb-confirm],[data-mb-resolve],[data-credit-staff]');
    if(!target)return;
    try {
      if(target.dataset.mb==='logout'){await api('/logout',{});isolateCanvas('');localStorage.removeItem('lichtv-last-image');sessionStorage.removeItem('lichtv-last-image');location.reload();return;}
      if(target.dataset.mb==='password'){modal('修改密码','<label class="st-field">当前密码<input name="current" type="password" minlength="10" required autocomplete="current-password"></label><label class="st-field">新密码<input name="next" type="password" minlength="10" maxlength="128" required autocomplete="new-password"></label><footer><button type="submit" class="ws-button ws-primary">修改并重新登录</button></footer>',async form=>{await api('/password',{current_password:form.elements.current.value,new_password:form.elements.next.value});location.reload();});return;}
      if(target.dataset.mb==='jobs'){openView('member-jobs');return;}
      if(target.dataset.mb==='create'){openView('video-create');return;}
      if(target.dataset.mb==='wallet'){openView('wallet');return;}
      if(target.dataset.mb==='reload'){await enter(state.view);return;}
      if(target.dataset.mbPackage){const packageInfo=state.wallet.packages.find(p=>p.id===target.dataset.mbPackage);checkout.choose(packageInfo,state.wallet.payment_channels||state.config.payment_channels||[]);return;}
      if(target.dataset.mbCancel){await api('/jobs/'+target.dataset.mbCancel+'/cancel',{});await bootstrap();await enter(state.view);return;}
      if(target.dataset.mbUser){await api('/admin/users/'+target.dataset.mbUser+'/status',{status:target.dataset.status});await enter('members-admin');return;}
      if(target.dataset.mb==='credit-internal'){
        modal('导入内部账号','<label class="st-field">每行一个用户 ID 或账号（手机号形式的账号可填手机号）<textarea name="rows" required></textarea></label><footer><button class="ws-button">标记内部账号</button></footer>',async form=>{
          await api('/admin/credits/internal',{accounts:form.elements.rows.value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean)});await enter('members-admin');
        });return;
      }
      if(target.dataset.mb==='credit-batch'){
        const key=requestId();
        modal('CSV 批量加分','<p>列顺序为账号、额度、有效期、理由。有效期留空为永久，日期使用带时区的 ISO 8601 格式。</p><label class="st-field">CSV 文件<input type="file" name="file" accept=".csv,text/csv" required></label><footer><button class="ws-button">预校验</button></footer>',async form=>{
          const file=form.elements.file.files[0];if(!file||file.size>350000)throw Error('请选择有效的 CSV 文件');
          const csv_text=await file.text(), summary=await api('/admin/credits/batch',{csv_text});
          if(!window.confirm(`确认发放 ${summary.count} 条、合计 ${fmt(summary.credits)} 积分？按套餐参考价折合 ${money(summary.estimated_cents)}。`))return;
          await api('/admin/credits/batch',{csv_text,confirmation:summary.confirmation,idempotency_key:key});await enter('members-admin');
        });return;
      }
      if(target.dataset.creditStaff){
        modal('设置员工权限','<label class="st-field">角色<select name="role"><option value="member">普通用户</option><option value="support">客服（只能查流水）</option><option value="operations_admin">运营管理员</option></select></label><footer><button class="ws-button">保存权限</button></footer>',async form=>{
          await api('/admin/credits/staff/'+target.dataset.creditStaff,{role:form.elements.role.value});await enter('members-admin');
        });return;
      }
      if(target.dataset.mb==='credit-report'){
        const data=await api('/admin/credits/report');
        modal('积分成本与转化',`<p>内部发放 ${fmt(data.internal.issued)} · 回收 ${fmt(data.internal.reclaimed)} · 已完成任务消耗 ${fmt(data.internal.consumed)} 积分</p><p>消耗按套餐参考价折合 ${money(data.internal.estimated_cents)}。</p><p>对外注册 ${fmt(data.funnel.registrations)} 人 · 已付费 ${fmt(data.funnel.paid_users)} 人</p>`);return;
      }
      if(target.dataset.mb==='credit-audit'){
        const data=await api('/admin/credits/audit');
        modal('积分审计与风控告警',`<div class="mb-table-wrap"><table><thead><tr><th>时间</th><th>账号 / 操作人</th><th>变动</th><th>用途</th><th>IP</th></tr></thead><tbody>${data.items.map(l=>`<tr><td>${stamp(l.created_at)}</td><td>${esc(l.username)} / ${esc(l.operator)}</td><td>${fmt(l.delta)}</td><td>${l.alert?'⚠ 超阈值 · ':''}${esc(l.reason)}</td><td>${esc(l.ip)}</td></tr>`).join('')}</tbody></table></div>`);return;
      }
      if(target.dataset.mbAdjust){
        const id=target.dataset.mbAdjust,key=requestId();
        modal('调整内部赠送积分','<label class="st-field">积分变动（正数增加，负数回收）<input name="delta" type="number" min="-1000000" max="1000000" required></label><label class="st-field">有效期（留空为永久）<input name="expiry" type="datetime-local"></label><label class="st-field">用途理由<input name="reason" minlength="4" maxlength="200" required></label><footer><button class="ws-button ws-primary">预览并确认</button></footer>',async form=>{
          const delta=Number(form.elements.delta.value), expiry=form.elements.expiry.value;
          if(!window.confirm(`确认${delta>0?'发放':'回收'} ${fmt(Math.abs(delta))} 积分？`))return;
          await api('/admin/users/'+id+'/adjust',{delta,reason:form.elements.reason.value,expires_at:expiry?new Date(expiry).toISOString():null,confirmed:true,idempotency_key:key});await enter('members-admin');
        });return;
      }
      if(target.dataset.mbConfirm){const id=target.dataset.mbConfirm;modal('核实收款并充值','<p class="st-dialog-note">仅在实际收款且金额与订单一致时确认。不可用同一笔收款为多个订单充值。</p><label class="st-field">实际收款流水号<input name="receipt" minlength="4" maxlength="120" required></label><label class="mb-checkbox"><input name="verified" type="checkbox" required> 已核实实际到账金额与订单一致</label><footer><button type="submit" class="ws-button ws-primary">确认入账</button></footer>',async form=>{await api('/admin/orders/'+id+'/confirm',{receipt:form.elements.receipt.value,verified_received:form.elements.verified.checked});await enter('members-admin');});return;}
      if(target.dataset.mbResolve){const id=target.dataset.mbResolve;modal('核对GPU任务','<label class="st-field">GPU prompt_id（已实际提交时填写）<input name="prompt"></label><label class="mb-checkbox"><input type="checkbox" name="notrunning"> 已核实GPU队列和历史，确认该任务没有执行，允许退款</label><footer><button type="submit" class="ws-button ws-primary">保存核对结果</button></footer>',async form=>{await api('/admin/jobs/'+id+'/resolve',{prompt_id:form.elements.prompt.value,confirmed_not_running:form.elements.notrunning.checked});await enter('members-admin');});}
    }catch(error){toast(error.message);}
  });

  return {state,bootstrap,auth,requireLogin,enter,render,renderAccount};
}
