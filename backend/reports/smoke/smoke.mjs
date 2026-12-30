// CDP 冒烟测试：以真实登录态逐页打开前端路由，检查是否渲染成功、是否有控制台错误
const BASE = 'http://127.0.0.1:8000';
const CDP = 'http://127.0.0.1:9333';

async function login(username, password) {
  const r = await fetch(BASE + '/api/auth/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ username, password }) });
  const j = await r.json();
  if (!r.ok) throw new Error('login fail ' + username + ' ' + JSON.stringify(j));
  return j.token;
}
async function apiGet(path, token) {
  const r = await fetch(BASE + path, { headers: { Authorization: 'Bearer ' + token } });
  const j = await r.json();
  if (!r.ok) throw new Error('GET ' + path + ' -> ' + JSON.stringify(j).slice(0, 200));
  return j;
}

const sleep = (ms) => new Promise(r => setTimeout(r, ms));

async function main() {
  // 1) 收集真实 ID
  const tBuyer = await login('buyer1', 'Buyer@123');
  const tMerch = await login('shopA', 'Shop@123');
  const tOps = await login('ops', 'Ops@123');

  const ids = {};
  try { const o = await apiGet('/api/orders?page=1&size=1', tBuyer); ids.buyOrder = (o.items || [])[0] && o.items[0].order_id; } catch (e) { console.log('WARN', e.message); }
  try { const a = await apiGet('/api/after-sales?status=all&size=1', tBuyer); ids.buyAs = (a.items || [])[0] && a.items[0].after_sale_id; } catch (e) { console.log('WARN', e.message); }
  try { const c = await apiGet('/api/catalog/skus?page=1&size=1&sort=hot', tBuyer); ids.sku = ids.sku || ((c.items || [])[0] && (c.items[0].sku_id || c.items[0]._id)); } catch (e) { console.log('WARN', e.message); }
  try { const m = await apiGet('/api/merchant/skus?page=1&size=1', tMerch); ids.mSku = (m.items || [])[0] && (m.items[0].sku_id || m.items[0]._id); } catch (e) { console.log('WARN', e.message); }
  try { const m = await apiGet('/api/merchant/orders?page=1&size=1', tMerch); ids.sub = (m.items || [])[0] && m.items[0].sub_id; } catch (e) { console.log('WARN', e.message); }
  try { const m = await apiGet('/api/merchant/after-sales?status=all&size=1', tMerch); ids.mAs = (m.items || [])[0] && m.items[0].after_sale_id; } catch (e) { console.log('WARN', e.message); }
  try { const m = await apiGet('/api/merchant/stocktakes?page=1&size=1', tMerch); ids.stake = (m.items || [])[0] && m.items[0].stocktake_id; } catch (e) { console.log('WARN', e.message); }
  try { const r = await apiGet('/api/ops/reconcile?page=1&size=1', tOps); ids.recOrder = (r.rows || [])[0] && r.rows[0].order_id; } catch (e) { console.log('WARN', e.message); }
  try { const d = await apiGet('/api/ops/disputes?status=all&size=1', tOps); ids.dispute = (d.items || [])[0] && d.items[0].after_sale_id; } catch (e) { console.log('WARN', e.message); }
  ids.dispute = ids.dispute || ids.mAs;
  // 为买家种子一条购物车数据，便于验证购物车与结算台有数据时的渲染
  try {
    const cat = await apiGet('/api/catalog/skus?page=1&size=8&sort=hot', tBuyer);
    const pick = (cat.items || []).find(s => (s.stock ?? 0) > 0 && s.status === 'on_sale') || (cat.items || [])[0];
    if (pick) {
      const r = await fetch(BASE + '/api/cart/items', { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + tBuyer }, body: JSON.stringify({ sku_id: pick.sku_id, qty: 1 }) });
      if (!r.ok) console.log('WARN cart seed', (await r.text()).slice(0, 160));
      else ids.cartSku = pick.sku_id;
    }
  } catch (e) { console.log('WARN cart seed', e.message); }

  // 额外造数：一张待确认盘点单 + 一笔已交付订单及其售后申请，用于验证盘点详情与买家售后详情页
  const postJson = async (path, token, body, method = 'POST') => {
    const r = await fetch(BASE + path, { method, headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) }, body: JSON.stringify(body || {}) });
    const j = await r.json().catch(() => null);
    if (!r.ok) throw new Error(method + ' ' + path + ' -> ' + r.status + ' ' + JSON.stringify(j).slice(0, 200));
    return j;
  };
  const attempt = async (label, fn) => { try { const v = await fn(); if (v) ids[label] = v; } catch (e) { console.log('WARN ' + label + ': ' + e.message); } };

  await attempt('stake', async () => {
    const m = await apiGet('/api/merchant/skus?page=1&size=50', tMerch);
    const cand = (m.items || []).find(s => s.status === 'on_sale' && (s.stock ?? 0) > 0 && !s.has_pending_stocktake) || (m.items || [])[0];
    if (!cand) return null;
    const st = await postJson('/api/merchant/stocktakes', tMerch, { sku_id: cand.sku_id });
    return st.stocktake_id || (st.stocktake && st.stocktake.stocktake_id) || st._id || null;
  });

  await attempt('afterSale', async () => {
    const m = await apiGet('/api/merchant/skus?page=1&size=50', tMerch);
    const cand = (m.items || []).find(s => s.status === 'on_sale' && (s.stock ?? 0) > 0);
    if (!cand) return null;
    await postJson('/api/cart/items', tBuyer, { sku_id: cand.sku_id, qty: 1 });
    const pv = await postJson('/api/checkout/preview', tBuyer, { items: [{ sku_id: cand.sku_id, qty: 1 }], promo_id: null });
    const q = pv.quote || pv;
    const sub = await postJson('/api/orders/submit', tBuyer, {
      submit_id: 'smoke' + Date.now() + Math.random().toString(36).slice(2, 8),
      items: (q.lines || []).map(l => ({ sku_id: l.sku_id, qty: l.qty })),
      quote_hash: q.quote_hash, promo_id: null, delivery_choices: q.delivery_choices || null,
    });
    const oid = sub.order_id;
    await postJson('/api/orders/' + oid + '/pay', tBuyer, { simulate_pay: 'success' }, 'PATCH');
    const od = await apiGet('/api/orders/' + oid, tBuyer);
    const so = (od.sub_orders || [])[0];
    if (!so) throw new Error('no sub order in detail');
    const sd = await apiGet('/api/merchant/suborders/' + so.sub_id, tMerch);
    const lineIds = ((sd.pending_lines && sd.pending_lines.length ? sd.pending_lines : (sd.lines || so.lines || []))).map(l => l.line_id || l._id).filter(Boolean);
    if (so.pickup_code) {
      await postJson('/api/merchant/suborders/' + so.sub_id + '/deliver', tMerch, { line_ids: lineIds, pickup_code: so.pickup_code, checklist_version: sd.checklist_version });
    } else {
      throw new Error('no pickup_code in buyer order detail');
    }
    const as = await postJson('/api/after-sales/apply', tBuyer, { line_id: lineIds[0], reason: '商品存在质量问题，申请退货' });
    return as.after_sale_id || null;
  });

  console.log('IDS', JSON.stringify(ids));

  const cases = [
    ['登录页', null, null, 'login', { clearFirst: true }],
    ['买家·商品大厅', 'buyer1', 'Buyer@123', 'buyer/catalog'],
    ['买家·商品详情', 'buyer1', 'Buyer@123', ids.sku ? `buyer/sku/${ids.sku}` : null],
    ['买家·购物车', 'buyer1', 'Buyer@123', 'buyer/cart'],
    ['买家·结算台', 'buyer1', 'Buyer@123', 'buyer/checkout'],
    ['买家·我的订单', 'buyer1', 'Buyer@123', 'buyer/orders'],
    ['买家·订单详情', 'buyer1', 'Buyer@123', ids.buyOrder ? `buyer/order/${ids.buyOrder}` : null],
    ['买家·售后列表', 'buyer1', 'Buyer@123', 'buyer/after-sales'],
    ['买家·售后详情', 'buyer1', 'Buyer@123', (ids.afterSale || ids.buyAs) ? `buyer/after-sale/${ids.afterSale || ids.buyAs}` : null],
    ['商家·工作台', 'shopA', 'Shop@123', 'merchant/dashboard'],
    ['商家·规格列表', 'shopA', 'Shop@123', 'merchant/skus'],
    ['商家·规格新建', 'shopA', 'Shop@123', 'merchant/sku/new'],
    ['商家·规格编辑', 'shopA', 'Shop@123', ids.mSku ? `merchant/sku/${ids.mSku}` : null],
    ['商家·订单列表', 'shopA', 'Shop@123', 'merchant/orders'],
    ['商家·子单交付', 'shopA', 'Shop@123', ids.sub ? `merchant/suborder/${ids.sub}` : null],
    ['商家·售后列表', 'shopA', 'Shop@123', 'merchant/after-sales'],
    ['商家·售后详情', 'shopA', 'Shop@123', ids.mAs ? `merchant/after-sale/${ids.mAs}` : null],
    ['商家·退款记录', 'shopA', 'Shop@123', 'merchant/refunds'],
    ['商家·盘点列表', 'shopA', 'Shop@123', 'merchant/stocktakes'],
    ['商家·盘点详情', 'shopA', 'Shop@123', (ids.stake || ids.stake0) ? `merchant/stocktake/${ids.stake || ids.stake0}` : null],
    ['运营·平台总览', 'ops', 'Ops@123', 'ops/overview'],
    ['运营·店铺管理', 'ops', 'Ops@123', 'ops/stores'],
    ['运营·分店对账', 'ops', 'Ops@123', 'ops/reconcile'],
    ['运营·订单追溯', 'ops', 'Ops@123', ids.recOrder ? `ops/reconcile/order/${ids.recOrder}` : null],
    ['运营·争议复核', 'ops', 'Ops@123', 'ops/disputes'],
    ['运营·争议详情', 'ops', 'Ops@123', ids.dispute ? `ops/dispute/${ids.dispute}` : null],
    ['运营·业务时钟', 'ops', 'Ops@123', 'ops/clock'],
    ['运营·数据统计', 'ops', 'Ops@123', 'ops/stats'],
  ];

  // 2) 连接 CDP
  const created = await (await fetch(`${CDP}/json/new?about:blank`, { method: 'PUT' })).json();
  const ws = new WebSocket(created.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let msgId = 0;
  const pending = new Map();
  let curConsole = [];
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p.rej(new Error(m.error.message)) : p.res(m.result); return; }
    if (m.method === 'Runtime.exceptionThrown') {
      const d = m.params.exceptionDetails;
      curConsole.push('EXCEPTION: ' + ((d.exception && (d.exception.description || d.exception.value)) || d.text || ''));
    } else if (m.method === 'Runtime.consoleAPICalled' && m.params.type === 'error') {
      curConsole.push('CONSOLE.ERROR: ' + (m.params.args || []).map(a => a.value || a.description || '').join(' ').slice(0, 300));
    } else if (m.method === 'Log.entryAdded' && m.params.entry && m.params.entry.level === 'error') {
      curConsole.push('LOG: ' + m.params.entry.text.slice(0, 300));
    }
  };
  const send = (method, params = {}) => new Promise((res, rej) => { const id = ++msgId; pending.set(id, { res, rej }); ws.send(JSON.stringify({ id, method, params })); });
  await send('Page.enable'); await send('Runtime.enable'); await send('Log.enable');
  const evaluate = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error('eval error ' + JSON.stringify(r.exceptionDetails).slice(0, 200));
    return r.result && r.result.value;
  };

  const results = [];
  for (const [name, u, p, route, opts] of cases) {
    if (!route) { results.push({ name, ok: true, skipped: true }); continue; }
    curConsole = [];
    try {
      if (opts && opts.clearFirst) {
        await send('Page.navigate', { url: BASE + '/' });
        await sleep(1200);
        await evaluate(`localStorage.clear(); location.hash = '#/login'; 'ok'`);
      } else {
        const url = `${BASE}/_smoke.html?u=${encodeURIComponent(u)}&p=${encodeURIComponent(p)}&r=${encodeURIComponent(route)}`;
        await send('Page.navigate', { url });
      }
      // 轮询等待主区域渲染完成
      let state = '';
      let waited = 0;
      while (waited < 15000) {
        await sleep(350);
        waited += 350;
        try {
          state = await evaluate(`(() => {
            const path = (location.hash || '').slice(1).split('?')[0];
            const root = document.getElementById('main') || document.getElementById('app');
            if (!root) return 'NO_MAIN|' + (document.body ? document.body.innerText.slice(0, 120) : '');
            const t = (root.innerText || '').trim();
            if (!t || t === '加载中…' || t.startsWith('加载中')) return 'LOADING';
            if (root.querySelector('.loading-block') && t.length < 60) return 'LOADING';
            return 'READY|' + path + '|' + t.length + '|' + t.slice(0, 200).replace(/\\s+/g, ' ');
          })()`);
        } catch (e) { state = 'EVALERR|' + e.message.slice(0, 100); }
        if (typeof state === 'string' && state.startsWith('READY')) break;
      }
      await sleep(600);
      const info = await evaluate(`(() => {
        const path = (location.hash || '').slice(1).split('?')[0];
        const root = document.getElementById('main') || document.getElementById('app');
        const t = root ? (root.innerText || '') : '';
        const titleEl = root && (root.querySelector('.page-title') || root.querySelector('.detail-hero h2') || root.querySelector('.auth-card h2, .auth-hero h1, h1, h2'));
        const bad = ['页面加载失败', '页面不存在', '加载失败', '无法查看', '无法追溯', '无法加载'].filter(k => t.includes(k));
        return JSON.stringify({ path, title: titleEl ? titleEl.innerText.trim() : '', len: t.length, bad, head: t.slice(0, 140).replace(/\\s+/g, ' ') });
      })()`);
      const infoObj = JSON.parse(info || '{}');
      const errs = curConsole.filter(x => !/favicon/i.test(x));
      const expPath = '/' + route;
      const ok = !String(state).startsWith('NO_MAIN') && !String(state).startsWith('EVALERR') && infoObj.len > 30 && infoObj.bad.length === 0 && errs.length === 0 && infoObj.path === expPath;
      results.push({ name, route, ok, path: infoObj.path, title: infoObj.title, len: infoObj.len, bad: infoObj.bad, errs: errs.slice(0, 4), state: ok ? undefined : String(state).slice(0, 160) });
    } catch (e) {
      results.push({ name, route, ok: false, err: e.message.slice(0, 300) });
    }
    const r = results[results.length - 1];
    console.log(`${r.ok ? 'PASS' : 'FAIL'} | ${name} | ${r.route || ''} | title=${r.title || ''} len=${r.len ?? ''}${r.skipped ? ' (skipped)' : ''}`);
    if (!r.ok && !r.skipped) console.log('   detail:', JSON.stringify(r).slice(0, 700));
  }
  ws.close();
  const failed = results.filter(r => !r.ok && !r.skipped);
  console.log(`\nSUMMARY total=${results.length} skip=${results.filter(r => r.skipped).length} pass=${results.filter(r => r.ok && !r.skipped).length} fail=${failed.length}`);
  process.exit(failed.length ? 1 : 0);
}
main().catch(e => { console.error('FATAL', e); process.exit(2); });
