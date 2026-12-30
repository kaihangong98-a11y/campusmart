// 买家 · 商品大厅：跨店检索在售规格，加入购物车
import { get, post, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, emptyBlock, spinnerBlock, pagerHtml, bindPager, debounce, stateBadge } from '../../ui.js';

const SORTS = [
  { v: 'hot', label: '综合热度' },
  { v: 'new', label: '最新上架' },
  { v: 'price_asc', label: '价格从低到高' },
  { v: 'price_desc', label: '价格从高到低' },
];

export async function mount(root, ctx) {
  const state = {
    q: ctx.query.q || '',
    category: ctx.query.category || '',
    store_id: ctx.query.store_id || '',
    sort: ctx.query.sort || 'hot',
    page: parseInt(ctx.query.page || '1', 10) || 1,
  };
  let data = null;
  let seq = 0;

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">商品大厅</div>
        <div class="page-desc">东、西、南校区多家店铺的商品在这里统一选购；支持跨店合并付款，优惠按行分摊。</div>
      </div>
      <div class="page-actions">
        <a class="btn btn-soft" href="#/buyer/after-sales">${icon('refund', 16)} 售后与退款</a>
        <a class="btn btn-primary" href="#/buyer/cart">${icon('cart', 16)} 去购物车结算</a>
      </div>
    </div>
    <div class="card card-pad" style="margin-bottom:16px">
      <div class="filter-bar">
        <div class="field grow">
          <label>搜索商品</label>
          <div class="input-affix"><span class="affix">${icon('search', 15)}</span><input class="input" id="f-q" value="${esc(state.q)}" placeholder="搜索名称、规格、分类或店铺，例如：高数、蓝牙耳机" /></div>
        </div>
        <div class="field"><label>校区</label>
          <select class="select" id="f-campus"><option value="">全部校区</option><option>东校区</option><option>西校区</option><option>南校区</option></select>
        </div>
        <div class="field"><label>店铺</label><select class="select" id="f-store"><option value="">全部店铺</option></select></div>
        <div class="field"><label>排序</label>
          <select class="select" id="f-sort">${SORTS.map(s => `<option value="${s.v}" ${s.v === state.sort ? 'selected' : ''}>${s.label}</option>`).join('')}</select>
        </div>
      </div>
      <div id="cat-chips" class="row" style="margin-top:12px;gap:6px"></div>
    </div>
    <div id="cat-list">${spinnerBlock()}</div>`;

  const listEl = root.querySelector('#cat-list');
  const chipsEl = root.querySelector('#cat-chips');
  const qInput = root.querySelector('#f-q');
  const storeSel = root.querySelector('#f-store');
  const campusSel = root.querySelector('#f-campus');
  const sortSel = root.querySelector('#f-sort');

  if (state.campus) campusSel.value = state.campus;

  function syncQuery() {
    ctx.setQuery({ q: state.q, category: state.category, store_id: state.store_id, sort: state.sort === 'hot' ? '' : state.sort, page: state.page > 1 ? state.page : '', campus: state.campus || '' });
  }

  async function load(showSpinner = true) {
    const my = ++seq;
    if (showSpinner) listEl.innerHTML = spinnerBlock();
    try {
      const res = await get('/api/catalog/skus', {
        q: state.q || undefined, category: state.category || undefined, store_id: state.store_id || undefined,
        campus: state.campus || undefined, sort: state.sort, page: state.page, size: 24,
      });
      if (my !== seq) return;
      data = res;
      syncQuery();
      render();
    } catch (err) {
      if (my !== seq) return;
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '请稍后重试', 'alert', `<button class="btn btn-primary" data-retry>重新加载</button>`)}</div>`;
      const b = listEl.querySelector('[data-retry]'); if (b) b.onclick = () => load();
    }
  }

  function render() {
    // 店铺下拉
    const stores = data.stores || [];
    storeSel.innerHTML = `<option value="">全部店铺</option>` + stores.map(s => `<option value="${esc(s.store_id)}" ${s.store_id === state.store_id ? 'selected' : ''}>${esc(s.name)}（${esc(s.campus || '')}）</option>`).join('');
    // 分类胶囊
    const cats = data.categories || [];
    chipsEl.innerHTML = `<button class="chip-btn ${!state.category ? 'active' : ''}" data-cat="" style="${!state.category ? 'background:var(--brand);color:#fff;border-color:var(--brand)' : ''}">全部（${data.total}）</button>` +
      cats.map(c => `<button class="chip-btn" data-cat="${esc(c)}" style="${c === state.category ? 'background:var(--brand);color:#fff;border-color:var(--brand)' : ''}">${esc(c)}</button>`).join('');
    chipsEl.querySelectorAll('[data-cat]').forEach(b => b.onclick = () => { state.category = b.dataset.cat; state.page = 1; load(); });

    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('没有找到符合条件的商品', '换个关键词，或清空筛选条件再试试', 'search', `<button class="btn btn-soft" data-act="clear-filter">清空筛选</button>`)}</div>`;
      const b = listEl.querySelector('[data-act="clear-filter"]');
      if (b) b.onclick = () => { Object.assign(state, { q: '', category: '', store_id: '', sort: 'hot', page: 1 }); qInput.value = ''; load(); };
      return;
    }
    listEl.innerHTML = `
      <div class="row-between" style="margin-bottom:12px">
        <div class="muted small">共 <b style="color:var(--ink)">${data.total}</b> 款在售规格 · 第 ${data.page}/${Math.max(1, data.pages)} 页</div>
        <div class="small muted">${icon('info', 13)} 库存与可售状态以主记录为准，售罄商品会实时标记</div>
      </div>
      <div class="sku-grid">
        ${items.map(sku => skuCard(sku)).join('')}
      </div>
      ${pagerHtml(data.page, data.pages, data.total)}`;
    bindPager(listEl, (p) => { state.page = p; load(true); window.scrollTo({ top: 0, behavior: 'smooth' }); });
  }

  function skuCard(sku) {
    const soldOut = Number(sku.stock) <= 0 || sku.status !== 'on_sale';
    const suspended = sku.store_status && sku.store_status !== 'open';
    const cover = sku.cover_media_id || (sku.media_ids && sku.media_ids[0]);
    return `<article class="sku-card ${soldOut ? 'soldout' : ''}" data-sku="${esc(sku.sku_id)}">
      ${suspended ? `<span class="sku-flag">${badge('店铺暂停营业', 'danger')}</span>` : ''}
      <a class="sku-thumb" href="#/buyer/sku/${esc(sku.sku_id)}" style="text-decoration:none">
        ${cover ? `<img src="${mediaUrl(cover, { withToken: false })}" alt="${esc(sku.name)}" loading="lazy" />` : `<span class="ph">${icon('image', 34)}</span>`}
      </a>
      <div class="sku-body">
        <div class="sku-store">${icon('store', 13)} ${esc(sku.store_name || '')} · ${esc(sku.store_campus || '')}</div>
        <a class="sku-name" href="#/buyer/sku/${esc(sku.sku_id)}" style="color:inherit;text-decoration:none">${esc(sku.name)}</a>
        <div class="sku-attrs">${esc(sku.attrs_text || '默认规格')}</div>
        <div class="sku-foot">
          <span class="price"><small>¥</small>${esc((Number(sku.price) / 100).toFixed(2))}</span>
          <span class="stock ${Number(sku.stock) <= 3 && Number(sku.stock) > 0 ? 'low' : ''}">${soldOut ? '已售罄' : `库存 ${sku.stock}`}</span>
        </div>
        <div class="sku-actions">
          <a class="btn btn-sm btn-soft" style="flex:1" href="#/buyer/sku/${esc(sku.sku_id)}">查看详情</a>
          <button class="btn btn-sm btn-primary" style="flex:1" data-add="${esc(sku.sku_id)}" ${soldOut || suspended ? 'disabled' : ''}>${icon('cart', 14)} 加购</button>
        </div>
      </div>
    </article>`;
  }

  // 事件
  const debouncedSearch = debounce(() => { state.q = qInput.value.trim(); state.page = 1; load(false); }, 320);
  qInput.oninput = debouncedSearch;
  qInput.onkeydown = (e) => { if (e.key === 'Enter') { state.q = qInput.value.trim(); state.page = 1; load(); } };
  storeSel.onchange = () => { state.store_id = storeSel.value; state.page = 1; load(); };
  campusSel.onchange = () => { state.campus = campusSel.value; state.store_id = ''; state.page = 1; load(); };
  sortSel.onchange = () => { state.sort = sortSel.value; state.page = 1; load(); };

  listEl.addEventListener('click', async (e) => {
    const btn = e.target.closest('[data-add]');
    if (!btn) return;
    const skuId = btn.dataset.add;
    const old = btn.innerHTML;
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span>';
    try {
      await post('/api/cart/items', { sku_id: skuId, qty: 1 });
      toast('已加入购物车', 'ok', 1800);
      btn.innerHTML = `${icon('check', 14)} 已加购`;
      setTimeout(() => { btn.disabled = false; btn.innerHTML = old; }, 1100);
    } catch (err) {
      toastError(err);
      btn.disabled = false; btn.innerHTML = old;
    }
  });

  await load();
}
