// 本地会话与全局状态（localStorage 持久化，刷新不掉线）
const LS_SESSION = 'cm_session_v1';
const LS_BASE = 'cm_api_base';

export const store = {
  token: null,
  user: null,
  actor: null,
  available_roles: [],
  meta: null,
  base: localStorage.getItem(LS_BASE) || '',
  unread: 0,
};

const listeners = new EventTarget();
export function on(evt, fn) { listeners.addEventListener(evt, fn); }
export function emit(evt, detail) { listeners.dispatchEvent(new CustomEvent(evt, { detail })); }

export function loadSession() {
  try {
    const raw = localStorage.getItem(LS_SESSION);
    if (!raw) return;
    const s = JSON.parse(raw);
    store.token = s.token || null;
    store.user = s.user || null;
    store.actor = s.actor || null;
    store.available_roles = s.available_roles || [];
  } catch (_) { /* 忽略损坏的本地缓存 */ }
}

export function saveSession() {
  try {
    localStorage.setItem(LS_SESSION, JSON.stringify({
      token: store.token, user: store.user, actor: store.actor, available_roles: store.available_roles,
    }));
  } catch (_) { /* 隐私模式等场景忽略 */ }
}

export function clearSession() {
  store.token = null; store.user = null; store.actor = null; store.available_roles = [];
  try { localStorage.removeItem(LS_SESSION); } catch (_) { /* ignore */ }
}

export function setLogin(res) {
  store.token = res.token;
  store.user = res.user || null;
  store.actor = res.actor || null;
  store.available_roles = res.available_roles || [];
  saveSession();
}

export function setSwitch(res) {
  if (res.token) store.token = res.token;
  if (res.user) store.user = res.user;
  if (res.actor) store.actor = res.actor;
  if (res.available_roles) store.available_roles = res.available_roles;
  saveSession();
}

export function setBase(base) {
  store.base = (base || '').replace(/\/+$/, '');
  if (store.base) localStorage.setItem(LS_BASE, store.base);
  else localStorage.removeItem(LS_BASE);
}

export function roleLabel(role) {
  return { buyer: '买家', merchant: '商家', ops: '平台运营' }[role] || role;
}

export function roleHome(role) {
  if (role === 'merchant') return '#/merchant/dashboard';
  if (role === 'ops') return '#/ops/overview';
  return '#/buyer/catalog';
}

export function currentRole() { return store.actor ? store.actor.role : null; }
