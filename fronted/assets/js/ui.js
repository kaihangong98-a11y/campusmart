// 通用 UI 工具：转义、金额/时间格式、图标、徽标、Toast、弹窗、分页
import { store } from './store.js';

export function esc(v) {
  if (v === null || v === undefined) return '';
  return String(v)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// ---------- 金额（后端以“分”为整数存储，展示为元） ----------
export function money(cents) {
  const n = Number(cents || 0);
  const sign = n < 0 ? '-' : '';
  return `${sign}¥${(Math.abs(n) / 100).toFixed(2)}`;
}
export function yuan(cents) { return (Number(cents || 0) / 100).toFixed(2); }
export function toCents(val) {
  const s = String(val ?? '').trim();
  if (!/^\d+(\.\d{1,2})?$/.test(s)) return NaN;
  const [a, b = ''] = s.split('.');
  return parseInt(a, 10) * 100 + parseInt((b + '00').slice(0, 2), 10);
}

// ---------- 时间（后端统一返回 UTC ISO，界面按 UTC+8 展示） ----------
const TZ = 'Asia/Shanghai';
const fmtDateTime = new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
const fmtDateOnly = new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' });
const fmtTimeOnly = new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });

function parts(iso) {
  if (!iso) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const p = {};
  fmtDateTime.formatToParts(d).forEach(x => { p[x.type] = x.value; });
  return { d, p };
}
export function fmtDt(iso) {
  const r = parts(iso);
  if (!r) return '—';
  return `${r.p.year}-${r.p.month}-${r.p.day} ${r.p.hour}:${r.p.minute}`;
}
export function fmtDtSec(iso) {
  const r = parts(iso);
  if (!r) return '—';
  return `${r.p.year}-${r.p.month}-${r.p.day} ${r.p.hour}:${r.p.minute}:${r.p.second}`;
}
export function fmtDate(iso) {
  const r = parts(iso);
  if (!r) return '—';
  return `${r.p.year}-${r.p.month}-${r.p.day}`;
}
export function fmtTime(iso) {
  const r = parts(iso);
  if (!r) return '—';
  return fmtTimeOnly.format(r.d);
}
export function relTime(iso) {
  if (!iso) return '';
  const d = new Date(iso).getTime();
  if (Number.isNaN(d)) return '';
  const diff = Date.now() - d;
  const abs = Math.abs(diff);
  if (abs < 60e3) return '刚刚';
  if (abs < 3600e3) return `${Math.floor(abs / 60e3)} 分钟${diff > 0 ? '前' : '后'}`;
  if (abs < 86400e3) return `${Math.floor(abs / 3600e3)} 小时${diff > 0 ? '前' : '后'}`;
  if (abs < 30 * 86400e3) return `${Math.floor(abs / 86400e3)} 天${diff > 0 ? '前' : '后'}`;
  return fmtDate(iso);
}
export function todayStr() {
  const p = {};
  fmtDateOnly.formatToParts(new Date()).forEach(x => { p[x.type] = x.value; });
  return `${p.year}-${p.month}-${p.day}`;
}
export function shiftDate(dateStr, deltaDays) {
  const d = new Date(dateStr + 'T00:00:00+08:00');
  d.setUTCDate(d.getUTCDate() + deltaDays);
  const p = {};
  fmtDateOnly.formatToParts(d).forEach(x => { p[x.type] = x.value; });
  return `${p.year}-${p.month}-${p.day}`;
}

// ---------- 图标 ----------
const ICONS = {
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h5v-6h4v6h5V9.5"/>',
  store: '<path d="M3.5 9 5 4h14l1.5 5"/><path d="M4.5 9v11h15V9"/><path d="M3.5 9a2.6 2.6 0 0 0 5.2 0 2.6 2.6 0 0 0 5.2 0 2.6 2.6 0 0 0 5.2 0"/><path d="M9.5 20v-5.5h5V20"/>',
  cart: '<circle cx="9.5" cy="20" r="1.3"/><circle cx="17.5" cy="20" r="1.3"/><path d="M3 4h2.2l2.3 11.2a1.4 1.4 0 0 0 1.4 1.1h8.3a1.4 1.4 0 0 0 1.4-1.1L21 8H6.2"/>',
  box: '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="M3 8l9 5 9-5"/><path d="M12 13v8"/>',
  receipt: '<path d="M6 2h12v20l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6M9 16h4"/>',
  wrench: '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.4-2.4z"/>',
  refund: '<path d="M3 12a9 9 0 1 0 3-6.7"/><path d="M3 4v5h5"/><path d="M12 8v8M9.5 10.5h5M9.5 13.5h5"/>',
  chat: '<path d="M21 12a8 8 0 0 1-8 8H4l2-3a8 8 0 1 1 15-5z"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/>',
  bell: '<path d="M18 8a6 6 0 1 0-12 0c0 7-3 8-3 8h18s-3-1-3-8"/><path d="M10.3 21a2 2 0 0 0 3.4 0"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  trash: '<path d="M3 6h18M8 6V3h8v3M6 6l1 15h10l1-15"/><path d="M10 11v6M14 11v6"/>',
  edit: '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L8 18l-4 1 1-4z"/>',
  check: '<path d="m4 12.5 5 5L20 6.5"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  alert: '<path d="M12 3 2.5 20h19z"/><path d="M12 10v5M12 17.6v.4"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.6v.4"/>',
  'arrow-right': '<path d="M5 12h14M13 6l6 6-6 6"/>',
  'arrow-left': '<path d="M19 12H5M11 6l-6 6 6 6"/>',
  upload: '<path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><path d="M16 17l5-5-5-5"/><path d="M21 12H9"/>',
  swap: '<path d="M7 4 3 8l4 4"/><path d="M3 8h14a4 4 0 0 1 0 8h-1"/><path d="m17 20 4-4-4-4"/><path d="M21 16H7a4 4 0 0 1 0-8h1"/>',
  users: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.8a3.4 3.4 0 0 1 0 6.4M18 14.5a5.5 5.5 0 0 1 3.5 5.5"/>',
  shield: '<path d="M12 2 4 5v6c0 5 3.4 8.6 8 11 4.6-2.4 8-6 8-11V5z"/><path d="m8.5 12 2.4 2.4 4.6-4.8"/>',
  file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h6"/>',
  menu: '<path d="M3 6h18M3 12h18M3 18h18"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-2.6-6.4"/><path d="M21 3v6h-6"/>',
  tag: '<path d="M3 3h8l10 10-8 8L3 11z"/><circle cx="7.5" cy="7.5" r="1.3"/>',
  truck: '<path d="M2 6h12v11H2z"/><path d="M14 9h4l3 3v5h-7z"/><circle cx="6.5" cy="18.5" r="1.6"/><circle cx="17.5" cy="18.5" r="1.6"/>',
  eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
  wallet: '<path d="M3 7a2 2 0 0 1 2-2h13v4"/><path d="M3 7v11a2 2 0 0 0 2 2h16V9H5a2 2 0 0 1-2-2z"/><circle cx="16.5" cy="14.5" r="1.2"/>',
  image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.6"/><path d="m21 16-5-5-8 8"/>',
  clipboard: '<rect x="5" y="4" width="14" height="18" rx="2"/><path d="M9 4V2.8h6V4"/><path d="M9 10h6M9 14h6M9 18h4"/>',
  download: '<path d="M12 4v12M7 11l5 5 5-5"/><path d="M4 20h16"/>',
};
export function icon(name, size = 18) {
  const inner = ICONS[name] || ICONS.info;
  return `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${inner}</svg>`;
}

// ---------- 徽标与标签 ----------
export const LABELS = {
  order: { pending_payment: '待付款', paid: '已付款', partially_refunded: '部分退款', refunded: '已全额退款', closed: '已关闭' },
  pay: { unpaid: '未付款', paid: '已付款', failed: '付款失败', closed: '已关闭' },
  sub: { pending_payment: '待付款', pending_delivery: '待交付', delivered: '已交付', cancelled: '已取消', closed: '已关闭' },
  line: { pending_payment: '待付款', pending_delivery: '待交付', delivered: '已交付', completed: '已完成', cancelled: '已缺货撤销', closed: '已关闭' },
  as: { pending_review: '待商家审核', approved: '待退货', received: '已收货待退款', reviewing: '平台复核中', rejected: '商家已拒绝', rejected_final: '维持拒绝', refunded: '已退款' },
  refund: { success: '退款成功', failed: '退款失败' },
  sku: { on_sale: '在售', off_shelf: '已下架', draft: '草稿' },
  store: { open: '营业中', suspended: '暂停营业' },
  movement: { sale: '销售扣减', restock_cancel: '缺货回补', restock_return: '退货入库', damage: '破损处置', count_loss: '盘亏调整', count_gain: '盘盈调整', init: '期初建账', adjust: '手工调整' },
  closeReason: { payment_failed: '支付失败关闭', buyer_closed: '买家放弃支付', stock_failed: '库存不足关闭' },
};
const TONES = {
  order: { pending_payment: 'warn', paid: 'info', partially_refunded: 'violet', refunded: 'ok', closed: '' },
  pay: { unpaid: 'warn', paid: 'ok', failed: 'danger', closed: '' },
  sub: { pending_payment: 'warn', pending_delivery: 'info', delivered: 'ok', cancelled: '', closed: '' },
  line: { pending_payment: 'warn', pending_delivery: 'info', delivered: 'ok', completed: 'ok', cancelled: '', closed: '' },
  as: { pending_review: 'warn', approved: 'info', received: 'violet', reviewing: 'violet', rejected: 'danger', rejected_final: 'danger', refunded: 'ok' },
  refund: { success: 'ok', failed: 'danger' },
  sku: { on_sale: 'ok', off_shelf: '', draft: 'warn' },
  store: { open: 'ok', suspended: 'danger' },
};
export function badge(text, tone = '', extra = '') {
  return `<span class="badge ${tone} ${extra}">${esc(text)}</span>`;
}
export function stateBadge(kind, status, fallbackLabel) {
  const label = (LABELS[kind] && LABELS[kind][status]) || fallbackLabel || status || '—';
  const tone = (TONES[kind] && TONES[kind][status]) || '';
  return badge(label, tone, 'dot');
}
export function roleLabel(role) {
  return { buyer: '买家', merchant: '商家', ops: '平台运营' }[role] || role;
}

// ---------- Toast ----------
function toastNode() {
  let root = document.getElementById('toast-root');
  if (!root) { root = document.createElement('div'); root.id = 'toast-root'; root.className = 'toast-root'; document.body.appendChild(root); }
  return root;
}
export function toast(message, type = 'info', ms = 2800) {
  const root = toastNode();
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.innerHTML = `<span style="margin-top:1px;flex:none">${icon(type === 'ok' ? 'check' : type === 'error' ? 'alert' : type === 'warn' ? 'alert' : 'info', 16)}</span><div>${esc(message)}</div>`;
  root.appendChild(el);
  setTimeout(() => { el.style.transition = 'opacity .2s'; el.style.opacity = '0'; setTimeout(() => el.remove(), 220); }, ms);
  return el;
}
export function toastError(err, fallback = '操作失败') {
  if (!err) return toast(fallback, 'error');
  if (err.name === 'AbortError') return null;
  const msg = err.message || fallback;
  return toast(msg, 'error', 4200);
}
export function toastLoading(message) {
  const root = toastNode();
  const el = document.createElement('div');
  el.className = 'toast';
  el.innerHTML = `<span class="spin"></span><div>${esc(message)}</div>`;
  root.appendChild(el);
  return { close: () => el.remove(), update: (m, type = 'ok') => { el.className = `toast ${type}`; el.innerHTML = `<span style="margin-top:1px">${icon(type === 'error' ? 'alert' : 'check', 16)}</span><div>${esc(m)}</div>`; setTimeout(() => el.remove(), 2400); } };
}

// ---------- 弹窗 ----------
let modalStack = [];
export function openModal({ title, body, footer = '', wide = false, onMount = null, dismissible = true }) {
  const root = document.getElementById('modal-root');
  const mask = document.createElement('div');
  mask.className = 'modal-mask';
  mask.innerHTML = `<div class="modal ${wide ? 'wide' : ''}" role="dialog" aria-modal="true">
    <div class="modal-head"><h3>${esc(title)}</h3><button class="modal-x" data-modal-close aria-label="关闭">${icon('x', 16)}</button></div>
    <div class="modal-body">${body}</div>
    ${footer ? `<div class="modal-foot">${footer}</div>` : ''}
  </div>`;
  const close = () => {
    if (!mask.isConnected) return;
    mask.remove();
    modalStack = modalStack.filter(m => m !== close);
    if (!modalStack.length) document.body.style.overflow = '';
  };
  root.appendChild(mask);
  modalStack.push(close);
  document.body.style.overflow = 'hidden';
  mask.addEventListener('click', (e) => { if (e.target === mask && dismissible) close(); });
  mask.querySelectorAll('[data-modal-close]').forEach(b => b.addEventListener('click', close));
  if (onMount) onMount(mask, close);
  return { el: mask, close };
}
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && modalStack.length) modalStack[modalStack.length - 1]();
});

// 确认对话框
export function confirmDialog({ title = '请确认', body = '', okText = '确定', cancelText = '取消', danger = false }) {
  return new Promise((resolve) => {
    let done = false;
    const m = openModal({
      title,
      body: `<div style="font-size:14px;color:var(--ink-2);line-height:1.65">${body}</div>`,
      footer: `<button class="btn" data-cx>${esc(cancelText)}</button><button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-ok>${esc(okText)}</button>`,
      onMount(el, close) {
        el.querySelector('[data-cx]').onclick = () => { close(); resolve(false); done = true; };
        el.querySelector('[data-ok]').onclick = () => { close(); resolve(true); done = true; };
        el.querySelector('.modal-x').addEventListener('click', () => { if (!done) { resolve(false); done = true; } });
      },
    });
    m.el.addEventListener('click', (e) => { if (e.target === m.el && !done) { resolve(false); done = true; } });
  });
}

// 原因输入对话框：resolve({ value, checked }) 或 null
export function reasonDialog({ title, desc = '', label = '原因说明', placeholder = '请填写原因（至少 2 个字）', okText = '提交', danger = false, minLen = 2, required = true, extraHtml = '', defaultValue = '', wide = false }) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (v) => { if (!settled) { settled = true; resolve(v); } };
    openModal({
      title, wide,
      body: `<div class="stack">
        ${desc ? `<div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>${desc}</div></div>` : ''}
        <div class="field"><label>${esc(label)}${required ? '' : '（选填）'}</label>
          <textarea class="textarea" data-rd-input placeholder="${esc(placeholder)}">${esc(defaultValue)}</textarea>
          <div class="hint" data-rd-err style="color:var(--danger)"></div>
        </div>
        ${extraHtml}
      </div>`,
      footer: `<button class="btn" data-rd-cancel>取消</button><button class="btn ${danger ? 'btn-danger' : 'btn-primary'}" data-rd-ok>${esc(okText)}</button>`,
      onMount(el, close) {
        const inp = el.querySelector('[data-rd-input]');
        const err = el.querySelector('[data-rd-err]');
        const submit = () => {
          const value = inp.value.trim();
          if (required && value.length < minLen) {
            err.textContent = `请填写至少 ${minLen} 个字的原因`;
            inp.focus();
            return;
          }
          const cb = el.querySelector('[data-rd-check]');
          close(); finish({ value, checked: cb ? cb.checked : false });
        };
        el.querySelector('[data-rd-ok]').onclick = submit;
        el.querySelector('[data-rd-cancel]').onclick = () => { close(); finish(null); };
        el.querySelector('.modal-x').addEventListener('click', () => finish(null));
        setTimeout(() => inp.focus(), 30);
      },
    }).el.addEventListener('click', (e) => { if (e.target.classList.contains('modal-mask') && !settled) finish(null); });
  });
}

// ---------- 通用片段 ----------
export function spinnerBlock(text = '加载中…') {
  return `<div class="loading-block"><span class="spinner"></span><span>${esc(text)}</span></div>`;
}
export function emptyBlock(title = '暂无数据', desc = '', iconName = 'box', actionHtml = '') {
  return `<div class="empty"><div class="e-ico">${icon(iconName, 26)}</div><h4>${esc(title)}</h4>${desc ? `<div class="small">${esc(desc)}</div>` : ''}${actionHtml ? `<div style="margin-top:14px">${actionHtml}</div>` : ''}</div>`;
}
export function alertBox(text, type = 'info', ico = null) {
  const ic = ico || (type === 'danger' || type === 'warn' ? 'alert' : type === 'ok' ? 'check' : 'info');
  return `<div class="alert ${type}"><span class="a-ico">${icon(ic, 16)}</span><div>${text}</div></div>`;
}
export function pagerHtml(page, pages, total = null) {
  pages = Math.max(0, Number(pages) || 0);
  page = Math.max(1, Number(page) || 1);
  if (pages <= 1) return total !== null ? `<div class="pager"><span class="pg-info">共 ${total} 条</span></div>` : '';
  const items = [];
  const push = (p, label = p, active = false, disabled = false) => items.push(`<button data-page="${p}" class="${active ? 'active' : ''}" ${disabled ? 'disabled' : ''}>${label}</button>`);
  push(1, '«', false, page === 1);
  push(page - 1, '‹', false, page === 1);
  const win = 2;
  let start = Math.max(2, page - win), end = Math.min(pages - 1, page + win);
  if (start > 2) items.push('<span class="pg-info">…</span>');
  for (let p = start; p <= end; p++) push(p, p, p === page);
  if (end < pages - 1) items.push('<span class="pg-info">…</span>');
  if (pages > 1) push(pages, pages, page === pages);
  push(page + 1, '›', false, page === pages);
  push(pages, '»', false, page === pages);
  return `<div class="pager">${items.join('')}${total !== null ? `<span class="pg-info">共 ${total} 条</span>` : ''}</div>`;
}
export function bindPager(root, onPage) {
  root.querySelectorAll('.pager [data-page]').forEach(b => {
    b.addEventListener('click', () => { if (!b.disabled) onPage(parseInt(b.dataset.page, 10)); });
  });
}

// 事件委托：为带 data-act 的元素绑定点击处理
export function bindActions(root, handlers) {
  const listener = (e) => {
    const el = e.target.closest('[data-act]');
    if (!el || !root.contains(el)) return;
    const act = el.dataset.act;
    const fn = handlers[act];
    if (!fn) return;
    if (el.disabled || el.classList.contains('busy')) return;
    e.preventDefault();
    fn(el, e);
  };
  root.addEventListener('click', listener);
  return () => root.removeEventListener('click', listener);
}

export function debounce(fn, ms = 300) {
  let t = null;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

export function setHashQuery(query) {
  const sp = new URLSearchParams();
  Object.entries(query || {}).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') sp.set(k, v); });
  const q = sp.toString();
  const base = location.hash.split('?')[0] || '';
  const target = base + (q ? `?${q}` : '');
  if (location.hash !== target) { history.replaceState(null, '', target); }
}

export function readHash() {
  const raw = location.hash.slice(1) || '/';
  const [path, qs = ''] = raw.split('?');
  const query = {};
  new URLSearchParams(qs).forEach((v, k) => { query[k] = v; });
  return { path: path || '/', query };
}

export async function withBusy(btn, fn) {
  if (!btn) return fn();
  const old = btn.innerHTML;
  btn.classList.add('busy');
  btn.disabled = true;
  btn.innerHTML = `<span class="spin"></span>${old.includes('<') ? '' : ''}<span>处理中…</span>`;
  try { return await fn(); }
  finally { btn.classList.remove('busy'); btn.disabled = false; btn.innerHTML = old; }
}

// 生成随机提交标识（每个结算会话唯一）
export function genSubmitId() {
  if (window.crypto && crypto.randomUUID) return crypto.randomUUID().replace(/-/g, '');
  return 's' + Date.now().toString(36) + Math.random().toString(36).slice(2, 12);
}

export function imgTag(mediaId, cls = '', alt = '') {
  if (!mediaId) return `<div class="${cls} ph">${icon('image', 22)}</div>`;
  return `<div class="${cls}"><img src="${mediaUrlSafe(mediaId)}" alt="${esc(alt)}" loading="lazy" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'ph',innerHTML:'⛶'}))" /></div>`;
}
import { mediaUrl as _mediaUrl } from './api.js';
function mediaUrlSafe(id) { return _mediaUrl(id); }
export { _mediaUrl as mediaUrl };
