// 接口请求封装：统一鉴权头、错误解析、Token 失效处理
import { store, clearSession, emit } from './store.js';

export class ApiError extends Error {
  constructor(status, code, message, data) {
    super(message || '请求失败');
    this.status = status;
    this.code = code || 'ERROR';
    this.data = data;
    this.isBiz = status >= 400 && status < 500;
  }
}

export function apiBase() {
  if (store.base) return store.base;
  if (location.protocol === 'file:') return 'http://127.0.0.1:8000';
  return '';
}

function buildQuery(params) {
  if (!params) return '';
  const sp = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v === undefined || v === null || v === '') return;
    sp.append(k, v);
  });
  const q = sp.toString();
  return q ? `?${q}` : '';
}

export async function api(method, path, { body, params, auth = true, signal } = {}) {
  const url = apiBase() + path + buildQuery(params);
  const headers = { Accept: 'application/json' };
  const opts = { method, headers, signal };
  if (body !== undefined && body !== null) {
    headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  if (auth && store.token) headers.Authorization = 'Bearer ' + store.token;

  let resp;
  try {
    resp = await fetch(url, opts);
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    throw new ApiError(0, 'NETWORK_ERROR', '无法连接服务器，请检查网络或后端服务是否已启动');
  }
  let payload = null;
  const text = await resp.text();
  if (text) {
    try { payload = JSON.parse(text); } catch (_) { payload = null; }
  }
  if (!resp.ok) {
    const code = (payload && payload.code) || `HTTP_${resp.status}`;
    const message = (payload && payload.message) || `请求失败（${resp.status}）`;
    const data = payload && Object.prototype.hasOwnProperty.call(payload, 'data') ? payload.data : payload;
    if (resp.status === 401 && auth && store.token) {
      clearSession();
      emit('session-expired');
    }
    throw new ApiError(resp.status, code, message, data);
  }
  return payload;
}

export const get = (path, params, opts = {}) => api('GET', path, { params, ...opts });
export const post = (path, body, opts = {}) => api('POST', path, { body: body ?? {}, ...opts });
export const patch = (path, body, opts = {}) => api('PATCH', path, { body: body ?? {}, ...opts });
export const put = (path, body, opts = {}) => api('PUT', path, { body: body ?? {}, ...opts });
export const del = (path, opts = {}) => api('DELETE', path, opts);

// 图片/视频地址：商品公开图可直接访问；受限媒体通过 ?t= 附带令牌
export function mediaUrl(mediaId, { withToken = true } = {}) {
  if (!mediaId) return '';
  const base = `${apiBase()}/api/media/${encodeURIComponent(mediaId)}`;
  if (withToken && store.token) return `${base}?t=${encodeURIComponent(store.token)}`;
  return base;
}

export async function uploadMedia(file, { purpose, title = '', ownerId = null } = {}) {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('purpose', purpose);
  if (title) fd.append('title', title);
  if (ownerId) fd.append('owner_id', ownerId);
  const url = apiBase() + '/api/media/upload';
  const headers = {};
  if (store.token) headers.Authorization = 'Bearer ' + store.token;
  let resp;
  try {
    resp = await fetch(url, { method: 'POST', headers, body: fd });
  } catch (_) {
    throw new ApiError(0, 'NETWORK_ERROR', '上传失败：无法连接服务器');
  }
  const payload = await resp.json().catch(() => null);
  if (!resp.ok) {
    throw new ApiError(resp.status, (payload && payload.code) || 'UPLOAD_FAILED', (payload && payload.message) || '上传失败', payload && payload.data);
  }
  return payload;
}
