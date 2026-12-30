// 应用入口：登录态引导、外壳（顶栏/侧栏/通知/身份切换）、哈希路由
import { store, loadSession, clearSession, setSwitch, roleLabel, roleHome, currentRole, on, setBase } from './store.js';
import { get, post, apiBase } from './api.js';
import { icon, esc, toast, toastError, openModal, fmtDt, fmtDate, relTime, spinnerBlock, emptyBlock, bindActions, readHash, stateBadge, alertBox } from './ui.js';

const appEl = document.getElementById('app');
let currentCleanup = null;
let navCleanup = null;
let notifTimer = null;
let notifItems = [];

// ---------------- 路由表 ----------------
const ROUTES = [
  { re: /^\/buyer\/catalog$/, role: 'buyer', nav: '#/buyer/catalog', load: () => import('./pages/buyer/catalog.js') },
  { re: /^\/buyer\/sku\/([^/]+)$/, role: 'buyer', nav: '#/buyer/catalog', load: () => import('./pages/buyer/sku.js'), keys: ['id'] },
  { re: /^\/buyer\/cart$/, role: 'buyer', nav: '#/buyer/cart', load: () => import('./pages/buyer/cart.js') },
  { re: /^\/buyer\/checkout$/, role: 'buyer', nav: '#/buyer/cart', load: () => import('./pages/buyer/checkout.js') },
  { re: /^\/buyer\/orders$/, role: 'buyer', nav: '#/buyer/orders', load: () => import('./pages/buyer/orders.js') },
  { re: /^\/buyer\/order\/([^/]+)$/, role: 'buyer', nav: '#/buyer/orders', load: () => import('./pages/buyer/order.js'), keys: ['id'] },
  { re: /^\/buyer\/after-sales$/, role: 'buyer', nav: '#/buyer/after-sales', load: () => import('./pages/buyer/after_sales.js') },
  { re: /^\/buyer\/after-sale\/([^/]+)$/, role: 'buyer', nav: '#/buyer/after-sales', load: () => import('./pages/buyer/after_sale_detail.js'), keys: ['id'] },

  { re: /^\/merchant\/dashboard$/, role: 'merchant', nav: '#/merchant/dashboard', load: () => import('./pages/merchant/dashboard.js') },
  { re: /^\/merchant\/skus$/, role: 'merchant', nav: '#/merchant/skus', load: () => import('./pages/merchant/skus.js') },
  { re: /^\/merchant\/sku\/([^/]+)$/, role: 'merchant', nav: '#/merchant/skus', load: () => import('./pages/merchant/sku_edit.js'), keys: ['id'] },
  { re: /^\/merchant\/orders$/, role: 'merchant', nav: '#/merchant/orders', load: () => import('./pages/merchant/orders.js') },
  { re: /^\/merchant\/suborder\/([^/]+)$/, role: 'merchant', nav: '#/merchant/orders', load: () => import('./pages/merchant/suborder.js'), keys: ['id'] },
  { re: /^\/merchant\/after-sales$/, role: 'merchant', nav: '#/merchant/after-sales', load: () => import('./pages/merchant/after_sales.js') },
  { re: /^\/merchant\/after-sale\/([^/]+)$/, role: 'merchant', nav: '#/merchant/after-sales', load: () => import('./pages/merchant/after_sale_detail.js'), keys: ['id'] },
  { re: /^\/merchant\/refunds$/, role: 'merchant', nav: '#/merchant/refunds', load: () => import('./pages/merchant/refunds.js') },
  { re: /^\/merchant\/stocktakes$/, role: 'merchant', nav: '#/merchant/stocktakes', load: () => import('./pages/merchant/stocktakes.js') },
  { re: /^\/merchant\/stocktake\/([^/]+)$/, role: 'merchant', nav: '#/merchant/stocktakes', load: () => import('./pages/merchant/stocktake_detail.js'), keys: ['id'] },

  { re: /^\/ops\/overview$/, role: 'ops', nav: '#/ops/overview', load: () => import('./pages/ops/overview.js') },
  { re: /^\/ops\/stores$/, role: 'ops', nav: '#/ops/stores', load: () => import('./pages/ops/stores.js') },
  { re: /^\/ops\/reconcile$/, role: 'ops', nav: '#/ops/reconcile', load: () => import('./pages/ops/reconcile.js') },
  { re: /^\/ops\/reconcile\/order\/([^/]+)$/, role: 'ops', nav: '#/ops/reconcile', load: () => import('./pages/ops/reconcile_order.js'), keys: ['id'] },
  { re: /^\/ops\/disputes$/, role: 'ops', nav: '#/ops/disputes', load: () => import('./pages/ops/disputes.js') },
  { re: /^\/ops\/dispute\/([^/]+)$/, role: 'ops', nav: '#/ops/disputes', load: () => import('./pages/ops/dispute_detail.js'), keys: ['id'] },
  { re: /^\/ops\/clock$/, role: 'ops', nav: '#/ops/clock', load: () => import('./pages/ops/clock.js') },
  { re: /^\/ops\/stats$/, role: 'ops', nav: '#/ops/stats', load: () => import('./pages/ops/stats.js') },
];

export const NAV = {
  buyer: [
    { hash: '#/buyer/catalog', label: '商品大厅', icon: 'store' },
    { hash: '#/buyer/cart', label: '购物车', icon: 'cart' },
    { hash: '#/buyer/orders', label: '我的订单', icon: 'receipt' },
    { hash: '#/buyer/after-sales', label: '售后与退款', icon: 'refund' },
  ],
  merchant: [
    { hash: '#/merchant/dashboard', label: '店铺工作台', icon: 'home' },
    { hash: '#/merchant/skus', label: '商品与规格', icon: 'box' },
    { hash: '#/merchant/orders', label: '订单与交付', icon: 'clipboard' },
    { hash: '#/merchant/after-sales', label: '售后处理', icon: 'refund' },
    { hash: '#/merchant/refunds', label: '退款记录', icon: 'wallet' },
    { hash: '#/merchant/stocktakes', label: '库存盘点', icon: 'chart' },
  ],
  ops: [
    { hash: '#/ops/overview', label: '平台总览', icon: 'home' },
    { hash: '#/ops/stores', label: '店铺管理', icon: 'store' },
    { hash: '#/ops/reconcile', label: '分店对账', icon: 'wallet' },
    { hash: '#/ops/disputes', label: '争议复核', icon: 'shield' },
    { hash: '#/ops/clock', label: '业务时钟', icon: 'clock' },
    { hash: '#/ops/stats', label: '数据与统计', icon: 'chart' },
  ],
};

// ---------------- 元信息（业务时间 / 运行模式） ----------------
async function refreshMeta() {
  try {
    const meta = await get('/api/meta', null, { auth: false });
    store.meta = meta;
    paintPills();
  } catch (_) { /* 后端不可达时由页面提示 */ }
}
function paintPills() {
  const m = store.meta;
  const biz = document.getElementById('pill-biz');
  if (biz && m) {
    const clock = (m.clock_mode === 'fixed' || m.clock_mode === 'offset') || store.clockFixed;
    biz.className = `top-pill hide-sm ${clock ? 'clock-fixed' : ''}`;
    biz.innerHTML = `<span class="dot"></span><span>业务时间 ${fmtDt(m.biz_time)}${clock ? '（模拟）' : ''}</span>`;
  }
  const mode = document.getElementById('pill-mode');
  if (mode) {
    if (m && m.memory_mode) { mode.classList.remove('hidden'); }
    else { mode.classList.add('hidden'); }
  }
}

// ---------------- 外壳 ----------------
function shellHtml() {
  const a = store.actor;
  const role = a.role;
  const nav = NAV[role] || [];
  const initial = (a.name || a.username || '?').slice(0, 1);
  return `
  <header class="topbar">
    <button class="top-btn hamburger" data-nav-toggle aria-label="打开菜单">${icon('menu', 20)}</button>
    <a class="brand" href="#/">
      <span class="brand-logo"><svg viewBox="0 0 64 64" width="34" height="34"><rect width="64" height="64" rx="16" fill="#0f5e57"/><path d="M18 22h28l-3 24H21z" fill="#f4c76b"/><path d="M25 22a7 7 0 0 1 14 0" fill="none" stroke="#fff" stroke-width="3.5" stroke-linecap="round"/></svg></span>
      <span><span class="brand-name">学苑集市</span><span class="brand-sub">CampusMart</span></span>
    </a>
    <span class="top-pill hide-sm" id="pill-biz"><span class="dot"></span><span>业务时间 —</span></span>
    <span class="top-pill mem hidden" id="pill-mode"><span class="dot"></span><span>内存演示模式</span></span>
    <div class="topbar-spacer"></div>
    <div class="menu-wrap">
      <button class="top-btn" data-act="toggle-notif" aria-label="通知" title="通知">${icon('bell', 19)}<span class="badge-dot hidden" id="notif-dot">0</span></button>
      <div id="notif-pop"></div>
    </div>
    <button class="top-btn hide-sm" data-act="api-setting" title="接口地址设置" aria-label="接口地址设置">${icon('settings', 19)}</button>
    <div class="menu-wrap">
      <button class="user-chip" data-act="toggle-user">
        <span class="avatar">${esc(initial)}</span>
        <span class="u-meta"><span class="u-name">${esc(a.name || a.username)}</span><span class="u-role">${esc(roleLabel(role))}${a.store_name ? ' · ' + esc(a.store_name) : (a.campus ? ' · ' + esc(a.campus) : '')}</span></span>
      </button>
      <div id="user-pop"></div>
    </div>
  </header>
  <div class="shell" id="shell">
    <aside class="sidebar">
      <div class="side-title">${esc(roleLabel(role))}工作区</div>
      ${nav.map(n => `<a class="side-link" href="${n.hash}" data-nav="${n.hash}"><span class="s-ico">${icon(n.icon, 18)}</span><span>${esc(n.label)}</span></a>`).join('')}
      ${role === 'merchant' ? `<div class="side-store"><b>${esc(a.store_name || '')}</b>店铺编号 ${esc(a.store_id || '')}${a.campus ? ' · ' + esc(a.campus) : ''}<div style="margin-top:4px" class="small muted">仅可管理本店商品、子单与售后，页面不会展示其他店铺的金额。</div></div>` : ''}
      ${role === 'buyer' ? `<div class="side-store"><b>${esc(a.name || a.username)}</b>${esc(a.campus || '')} · 校园自提<div style="margin-top:4px" class="small muted">下单后可查看取货凭证码，缺货与退货退款进度均可在订单中查询。</div></div>` : ''}
      ${role === 'ops' ? `<div class="side-store"><b>平台运营 · 只读视图</b>可复核争议、核对净额、调整业务时钟与店铺营业状态。<div style="margin-top:4px" class="small muted">结算、交付、退款均由买卖双方完成，运营不代操作。</div></div>` : ''}
      <div class="side-foot">学苑集市 CampusMart<br/>数据库：MongoDB + Redis</div>
    </aside>
    <div class="side-mask" data-nav-toggle></div>
    <main class="main" id="main"></main>
  </div>`;
}

function closePopups() {
  document.querySelectorAll('.menu-pop').forEach(p => p.remove());
}

function bindShellEvents() {
  const top = document.querySelector('.topbar');
  const shell = document.getElementById('shell');
  if (navCleanup) navCleanup();

  const onTop = (e) => {
    const toggle = e.target.closest('[data-nav-toggle]');
    if (toggle) { shell.classList.toggle('nav-open'); return; }
    const link = e.target.closest('.side-link');
    if (link) { shell.classList.remove('nav-open'); return; }
    const act = e.target.closest('[data-act]');
    if (!act) { if (!e.target.closest('.menu-pop')) closePopups(); return; }
    const name = act.dataset.act;
    if (name === 'toggle-notif') { e.stopPropagation(); toggleNotifPop(); }
    else if (name === 'toggle-user') { e.stopPropagation(); toggleUserPop(); }
    else if (name === 'api-setting') { e.stopPropagation(); openApiSetting(); }
  };
  top.addEventListener('click', onTop);
  const onDoc = (e) => { if (!e.target.closest('.menu-pop') && !e.target.closest('.topbar')) closePopups(); };
  document.addEventListener('click', onDoc);
  navCleanup = () => { top.removeEventListener('click', onTop); document.removeEventListener('click', onDoc); };
}

function toggleUserPop() {
  const pop = document.getElementById('user-pop');
  if (pop.innerHTML) { pop.innerHTML = ''; return; }
  closePopups();
  const a = store.actor;
  const roles = store.available_roles || [];
  pop.innerHTML = `<div class="menu-pop" id="user-menu">
    <div class="menu-title">当前账号</div>
    <div style="padding:4px 10px 10px">
      <div class="strong">${esc(a.name || a.username)} <span class="muted small">@${esc(a.username || '')}</span></div>
      <div class="small muted">${esc(store.user && store.user.email || '')}</div>
      <div class="small muted">${esc(roleLabel(a.role))}${a.store_name ? ' · ' + esc(a.store_name) : ''}${a.campus ? ' · ' + esc(a.campus) : ''}</div>
    </div>
    ${roles.length > 1 ? `<div class="menu-sep"></div><div class="menu-title">切换身份</div>${roles.map(r => {
      const active = r.role === a.role && (r.store_id || null) === (a.store_id || null);
      return `<button class="menu-item ${active ? 'active' : ''}" data-switch-role="${esc(r.role)}" data-switch-store="${esc(r.store_id || '')}"><span class="s-ico">${icon(r.role === 'buyer' ? 'cart' : r.role === 'merchant' ? 'store' : 'shield', 16)}</span><span>${esc(r.label || roleLabel(r.role))}${r.store_name ? ' · ' + esc(r.store_name) : ''}${active ? '（当前）' : ''}</span></button>`;
    }).join('')}` : ''}
    <div class="menu-sep"></div>
    <button class="menu-item" data-act="api-setting"><span class="s-ico">${icon('settings', 16)}</span><span>接口地址设置</span></button>
    <button class="menu-item" data-act="logout"><span class="s-ico">${icon('logout', 16)}</span><span>退出登录</span></button>
  </div>`;
  pop.querySelectorAll('[data-switch-role]').forEach(btn => btn.addEventListener('click', async () => {
    const role = btn.dataset.switchRole;
    const storeId = btn.dataset.switchStore || null;
    if (role === store.actor.role && (storeId || null) === (store.actor.store_id || null)) { closePopups(); return; }
    try {
      const res = await post('/api/auth/switch-role', { role, store_id: storeId });
      setSwitch(res);
      toast(`已切换为${roleLabel(role)}${res.actor && res.actor.store_name ? ' · ' + res.actor.store_name : ''}`, 'ok');
      closePopups();
      buildShell();
      location.hash = roleHome(role);
      if (location.hash === roleHome(role)) renderRoute();
    } catch (err) { toastError(err); }
  }));
  pop.querySelectorAll('[data-act="logout"]').forEach(btn => btn.addEventListener('click', logout));
  pop.querySelectorAll('[data-act="api-setting"]').forEach(btn => btn.addEventListener('click', () => { closePopups(); openApiSetting(); }));
}

function logout() {
  closePopups();
  clearSession();
  if (notifTimer) { clearInterval(notifTimer); notifTimer = null; }
  location.hash = '#/login';
}

function openApiSetting() {
  const cur = apiBase();
  openModal({
    title: '接口地址设置',
    body: `<div class="stack">
      <div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>默认使用与当前页面同源的地址（后端已托管本前端页面）。如果前端单独部署在其他端口，请填写后端地址，例如 <span class="mono">http://127.0.0.1:8000</span>。</div></div>
      <div class="field"><label>后端接口地址</label><input class="input" id="api-base-input" value="${esc(store.base || '')}" placeholder="留空表示同源（推荐）" /><div class="hint">当前生效：<span class="mono">${esc(cur || location.origin)}</span></div></div>
    </div>`,
    footer: `<button class="btn" data-modal-close>取消</button><button class="btn btn-primary" id="api-base-save">保存并刷新</button>`,
    onMount(el, close) {
      el.querySelector('#api-base-save').onclick = () => {
        const v = el.querySelector('#api-base-input').value.trim();
        if (v && !/^https?:\/\//.test(v)) { toast('地址需以 http:// 或 https:// 开头', 'warn'); return; }
        setBase(v);
        close();
        location.reload();
      };
    },
  });
}

// ---------------- 通知 ----------------
async function refreshNotif() {
  if (!store.token) return;
  try {
    const res = await get('/api/notifications', null);
    notifItems = res.items || [];
    const dot = document.getElementById('notif-dot');
    if (dot) {
      if (res.unread > 0) { dot.textContent = res.unread > 99 ? '99+' : String(res.unread); dot.classList.remove('hidden'); }
      else dot.classList.add('hidden');
    }
    const pop = document.getElementById('notif-pop');
    if (pop && pop.innerHTML) renderNotifPop();
  } catch (_) { /* 忽略轮询失败 */ }
}
function notifLink(link) {
  if (!link) return null;
  const role = currentRole();
  let m = link.match(/^#\/orders\/(.+)$/);
  if (m) return role === 'buyer' ? `#/buyer/order/${m[1]}` : role === 'merchant' ? '#/merchant/orders' : '#/ops/overview';
  m = link.match(/^#\/after-sales\/(.+)$/);
  if (m) return role === 'buyer' ? `#/buyer/after-sale/${m[1]}` : role === 'merchant' ? `#/merchant/after-sale/${m[1]}` : `#/ops/dispute/${m[1]}`;
  return link;
}
function renderNotifPop() {
  const pop = document.getElementById('notif-pop');
  if (!pop) return;
  const items = notifItems.slice(0, 15);
  pop.innerHTML = `<div class="menu-pop wide">
    <div class="row-between" style="padding:8px 10px 6px"><div class="menu-title" style="padding:0">消息通知</div><button class="btn-link small" data-notif-readall>全部标为已读</button></div>
    <div class="notif-list">
      ${items.length ? items.map(n => `<a class="notif-item ${n.read ? '' : 'unread'}" data-notif-id="${esc(n.notification_id)}" data-notif-link="${esc(notifLink(n.link) || '')}" href="javascript:void(0)">
        <div class="n-title">${n.read ? '' : '<span style="width:7px;height:7px;border-radius:50%;background:var(--brand);display:inline-block"></span>'}${esc(n.title)}</div>
        <div class="n-body">${esc(n.body || '')}</div>
        <div class="n-time">${esc(relTime(n.created_at))}</div>
      </a>`).join('') : `<div class="empty" style="padding:24px 10px">${icon('bell', 22)}<div class="small" style="margin-top:6px">暂时没有新消息</div></div>`}
    </div>
  </div>`;
  pop.querySelectorAll('[data-notif-id]').forEach(el => el.addEventListener('click', async () => {
    const id = el.dataset.notifId;
    const link = el.dataset.notifLink;
    try { await post(`/api/notifications/${id}/read`); } catch (_) { /* ignore */ }
    closePopups();
    if (link) location.hash = link;
    refreshNotif();
  }));
  const readall = pop.querySelector('[data-notif-readall]');
  if (readall) readall.addEventListener('click', async () => {
    try { await post('/api/notifications/read-all'); toast('已全部标为已读', 'ok'); } catch (err) { toastError(err); }
    closePopups(); refreshNotif();
  });
}
function toggleNotifPop() {
  const pop = document.getElementById('notif-pop');
  if (pop.innerHTML) { pop.innerHTML = ''; return; }
  closePopups();
  renderNotifPop();
  refreshNotif();
}

// ---------------- 渲染与路由 ----------------
function setActiveNav(hash) {
  document.querySelectorAll('.sidebar .side-link').forEach(a => {
    a.classList.toggle('active', a.dataset.nav === hash);
  });
}

function buildShell() {
  if (!store.actor) return;
  appEl.innerHTML = shellHtml();
  bindShellEvents();
  refreshMeta();
  refreshNotif();
  if (notifTimer) clearInterval(notifTimer);
  notifTimer = setInterval(() => { refreshNotif(); refreshMeta(); }, 45000);
}

function matchRoute(path) {
  for (const r of ROUTES) {
    const m = path.match(r.re);
    if (m) {
      const params = {};
      (r.keys || []).forEach((k, i) => { params[k] = decodeURIComponent(m[i + 1]); });
      return { route: r, params };
    }
  }
  return null;
}

let renderSeq = 0;
export async function renderRoute() {
  const seq = ++renderSeq;
  const { path, query } = readHash();
  if (path === '/login') {
    if (currentCleanup) { try { currentCleanup(); } catch (_) { /* ignore */ } currentCleanup = null; }
    if (notifTimer) { clearInterval(notifTimer); notifTimer = null; }
    const mod = await import('./pages/login.js');
    if (seq !== renderSeq) return;
    appEl.innerHTML = '';
    await mod.mount(appEl, {
      onLogin() { buildShell(); const home = roleHome(currentRole()); if (location.hash === home) renderRoute(); else location.hash = home; },
    });
    return;
  }
  if (!store.token || !store.actor) {
    if (location.hash !== '#/login') location.hash = '#/login';
    return;
  }
  if (path === '/' || path === '') {
    location.hash = roleHome(currentRole());
    return;
  }
  const matched = matchRoute(path);
  let main = document.getElementById('main');
  if (!document.getElementById('shell')) {
    buildShell();
    main = document.getElementById('main');
  }
  if (!matched) {
    if (main) main.innerHTML = `<div class="card card-pad">${emptyBlock('页面不存在', '请从左侧导航进入对应功能', 'alert', `<a class="btn btn-primary" href="${roleHome(currentRole())}">返回首页</a>`)}</div>`;
    return;
  }
  const role = matched.route.role;
  if (role !== currentRole()) {
    location.hash = roleHome(currentRole());
    return;
  }
  setActiveNav(matched.route.nav);
  document.querySelectorAll('.sidebar .side-link').forEach(a => a.classList.remove('active'));
  const active = document.querySelector(`.sidebar .side-link[data-nav="${matched.route.nav}"]`);
  if (active) active.classList.add('active');
  const shell = document.getElementById('shell');
  if (shell) shell.classList.remove('nav-open');
  if (currentCleanup) { try { currentCleanup(); } catch (_) { /* ignore */ } currentCleanup = null; }
  main.innerHTML = spinnerBlock();
  try {
    const mod = await matched.route.load();
    if (seq !== renderSeq) return;
    main.innerHTML = '';
    const maybeCleanup = await mod.mount(main, {
      params: matched.params, query, path,
      refresh: () => renderRoute(),
      refreshMeta,
      setQuery: (q) => { const base = location.hash.split('?')[0]; const sp = new URLSearchParams(); Object.entries(q || {}).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') sp.set(k, v); }); const qs = sp.toString(); history.replaceState(null, '', base + (qs ? '?' + qs : '')); },
      go: (hash) => { location.hash = hash; },
    });
    if (typeof maybeCleanup === 'function') currentCleanup = maybeCleanup;
  } catch (err) {
    if (seq !== renderSeq) return;
    console.error(err);
    main.innerHTML = `<div class="card card-pad">${emptyBlock('页面加载失败', err && err.message ? err.message : '请稍后重试', 'alert', `<button class="btn btn-primary" onclick="location.reload()">重新加载</button>`)}</div>`;
  }
}

// ---------------- 启动 ----------------
loadSession();
on('session-expired', () => { toast('登录已失效，请重新登录', 'warn'); if (location.hash !== '#/login') location.hash = '#/login'; else renderRoute(); });
window.addEventListener('hashchange', () => renderRoute());
if (!location.hash) location.hash = store.token ? roleHome(currentRole() || 'buyer') : '#/login';
renderRoute();

// 兼容浏览器前进/后退时的弹层清理
window.addEventListener('popstate', closePopups);
