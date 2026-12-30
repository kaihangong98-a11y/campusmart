// 买家 · 购物车：勾选、改数量、删除；只结算勾选行
import { get, post, patch, del, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, stateBadge, badge, emptyBlock, spinnerBlock, alertBox } from '../../ui.js';

export async function mount(root, ctx) {
  let data = null;
  let busy = false;

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">购物车</div>
        <div class="page-desc">只结算勾选的商品；结算预览会按最新库存与价格重新核算，未勾选的商品保持原数量与库存不变。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/buyer/catalog">${icon('store', 16)} 继续逛逛</a></div>
    </div>
    <div id="cart-body">${spinnerBlock()}</div>
    <div id="cart-bar"></div>`;

  const bodyEl = root.querySelector('#cart-body');
  const barEl = root.querySelector('#cart-bar');

  async function load() {
    try {
      data = await get('/api/cart');
      render();
    } catch (err) {
      bodyEl.innerHTML = `<div class="card card-pad">${emptyBlock('购物车加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="reload-cart">重新加载</button>`)}</div>`;
      const b = bodyEl.querySelector('#reload-cart'); if (b) b.onclick = load;
    }
  }

  function itemIssues(it) {
    const arr = [];
    if (it.store_status && it.store_status !== 'open') arr.push('店铺暂停营业');
    if (it.sku_status && it.sku_status !== 'on_sale') arr.push('商品已下架');
    if (Number(it.stock) <= 0) arr.push('已售罄');
    return arr;
  }

  function render() {
    const items = data.items || [];
    if (!items.length) {
      bodyEl.innerHTML = `<div class="card card-pad">${emptyBlock('购物车还是空的', '去商品大厅挑选几件商品吧', 'cart', `<a class="btn btn-primary" href="#/buyer/catalog">去商品大厅</a>`)}</div>`;
      barEl.innerHTML = '';
      return;
    }
    const selected = items.filter(i => i.selected);
    const allChecked = items.length > 0 && selected.length === items.length;
    const est = selected.reduce((s, i) => s + Number(i.price || 0) * Number(i.qty || 0), 0);

    bodyEl.innerHTML = `<div class="card">
      <div class="card-head">
        <label class="checkbox-row"><input type="checkbox" class="cb" id="check-all" ${allChecked ? 'checked' : ''} /> 全选</label>
        <span class="ch-sub">共 ${data.count || items.length} 种商品，已勾选 ${selected.length} 种</span>
        <div class="ch-right"><button class="btn btn-sm btn-ghost" id="clear-cart">${icon('trash', 14)} 清空购物车</button></div>
      </div>
      <div>
        ${items.map(it => {
          const issues = itemIssues(it);
          const invalid = issues.length > 0 || it.valid === false;
          const img = it.image_media_id;
          return `<div class="cart-row" data-sku="${esc(it.sku_id)}">
            <input type="checkbox" class="cb" data-check ${it.selected ? 'checked' : ''} aria-label="选择 ${esc(it.name)}" />
            <a class="cart-thumb" href="#/buyer/sku/${esc(it.sku_id)}" style="text-decoration:none">${img ? `<img src="${mediaUrl(img, { withToken: false })}" alt="" />` : icon('image', 22)}</a>
            <div class="cart-info">
              <a class="ci-name" href="#/buyer/sku/${esc(it.sku_id)}" style="color:inherit;text-decoration:none">${esc(it.name)}</a>
              <div class="ci-meta">${esc(it.attrs_text || '默认规格')} · ${icon('store', 12)} ${esc(it.store_name || '')}</div>
              <div class="ci-meta row" style="gap:6px;margin-top:4px">
                <span class="price">${money(it.price)}</span>
                ${it.price_changed ? badge('价格已变动', 'warn') : ''}
                ${Number(it.stock) <= 3 && Number(it.stock) > 0 ? badge(`仅剩 ${it.stock} 件`, 'warn') : ''}
                ${invalid ? issues.map(x => badge(x, 'danger')).join('') : ''}
              </div>
            </div>
            <div class="stepper sm">
              <button type="button" data-qty="-1" aria-label="减少">−</button>
              <input value="${esc(it.qty)}" data-qty-input inputmode="numeric" aria-label="数量" />
              <button type="button" data-qty="1" aria-label="增加">+</button>
            </div>
            <div class="right" style="min-width:86px"><div class="strong money">${money(Number(it.price || 0) * Number(it.qty || 0))}</div><div class="small muted">小计</div></div>
            <button class="top-btn" data-del title="移除" aria-label="移除">${icon('trash', 16)}</button>
          </div>`;
        }).join('')}
      </div>
    </div>`;

    barEl.innerHTML = `<div class="cart-bar" style="margin-top:16px">
      <div><div class="small muted">已勾选 ${selected.length} 种商品，共 ${selected.reduce((s, i) => s + Number(i.qty || 0), 0)} 件</div>
        <div style="font-size:13px">预估合计 <span class="price-lg" style="font-size:20px">${money(est)}</span> <span class="small muted">（未计入优惠，最终以结算核价为准）</span></div></div>
      <div class="spacer"></div>
      <button class="btn btn-primary btn-lg" id="go-checkout" ${selected.length ? '' : 'disabled'}>${icon('arrow-right', 16)} 去结算（${selected.length}）</button>
    </div>`;

    // 事件绑定
    const checkAll = bodyEl.querySelector('#check-all');
    checkAll.onchange = async () => {
      const val = checkAll.checked;
      try {
        await Promise.all(items.map(it => patch(`/api/cart/items/${encodeURIComponent(it.sku_id)}`, { selected: val })));
        await load();
      } catch (err) { toastError(err); await load(); }
    };
    bodyEl.querySelector('#clear-cart').onclick = async () => {
      try { await del('/api/cart'); toast('已清空购物车', 'ok'); await load(); } catch (err) { toastError(err); }
    };
    const go = barEl.querySelector('#go-checkout');
    if (go) go.onclick = () => { location.hash = '#/buyer/checkout'; };

    bodyEl.querySelectorAll('.cart-row').forEach(row => {
      const skuId = row.dataset.sku;
      const it = items.find(x => x.sku_id === skuId);
      const chk = row.querySelector('[data-check]');
      chk.onchange = async () => { try { await patch(`/api/cart/items/${encodeURIComponent(skuId)}`, { selected: chk.checked }); } catch (err) { toastError(err); } await load(); };
      const inp = row.querySelector('[data-qty-input]');
      const commitQty = async (q) => {
        q = Math.max(1, Math.min(999, parseInt(q, 10) || 1));
        try { await patch(`/api/cart/items/${encodeURIComponent(skuId)}`, { qty: q }); } catch (err) { toastError(err); }
        await load();
      };
      row.querySelectorAll('[data-qty]').forEach(b => b.onclick = () => commitQty((parseInt(inp.value, 10) || 1) + Number(b.dataset.qty)));
      inp.onchange = () => commitQty(inp.value);
      row.querySelector('[data-del]').onclick = async () => {
        try { await del(`/api/cart/items/${encodeURIComponent(skuId)}`); toast('已移除', 'ok', 1600); } catch (err) { toastError(err); }
        await load();
      };
    });
  }

  await load();
}
