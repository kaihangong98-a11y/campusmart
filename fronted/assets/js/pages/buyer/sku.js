// 买家 · 商品规格详情：图集、规格属性、库存与可售状态（Redis 缓存展示）
import { get, post, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, emptyBlock, spinnerBlock, alertBox, fmtDt } from '../../ui.js';

export async function mount(root, ctx) {
  const id = ctx.params.id;
  root.innerHTML = spinnerBlock();
  let data;
  try {
    data = await get(`/api/catalog/skus/${encodeURIComponent(id)}`);
  } catch (err) {
    root.innerHTML = `<div class="card card-pad">${emptyBlock('商品不存在或已下架', err.message || '', 'box', `<a class="btn btn-primary" href="#/buyer/catalog">返回商品大厅</a>`)}</div>`;
    return;
  }
  const sku = data.sku;
  const store = data.store || {};
  const media = data.media || [];
  const soldOut = Number(sku.stock) <= 0 || sku.status !== 'on_sale';
  const suspended = store.status && store.status !== 'open';
  const cover = media.length ? media[0].media_id : (sku.cover_media_id || (sku.media_ids || [])[0]);
  const maxQty = Math.max(1, Math.min(99, Number(sku.stock) || 1));

  root.innerHTML = `
    <div class="crumb"><a href="#/buyer/catalog">商品大厅</a> ${icon('arrow-right', 12)} <span>${esc(sku.category || '商品')}</span> ${icon('arrow-right', 12)} <span>${esc(sku.name)}</span></div>
    <div class="grid grid-side">
      <div class="stack">
        <div class="card card-pad">
          <div class="grid" style="grid-template-columns: minmax(0, 1.05fr) minmax(0, .95fr);gap:24px;align-items:start" id="sku-main">
            <div>
              <div class="sku-thumb" style="border-radius:16px;aspect-ratio:1/1;border:1px solid var(--line)" id="big-img">
                ${cover ? `<img id="big-img-el" src="${mediaUrl(cover, { withToken: false })}" alt="${esc(sku.name)}" />` : `<span class="ph">${icon('image', 44)}</span>`}
              </div>
              ${media.length > 1 ? `<div class="row" style="margin-top:10px;gap:8px">${media.map((m, i) => `<button class="cart-thumb" data-thumb="${esc(m.media_id)}" style="width:58px;height:58px;border:2px solid ${i === 0 ? 'var(--brand)' : 'var(--line)'};border-radius:10px;cursor:pointer;padding:0;background:none"><img src="${mediaUrl(m.media_id, { withToken: false })}" alt="${esc(m.title || '')}" style="width:100%;height:100%;object-fit:cover;border-radius:8px" /></button>`).join('')}</div>` : ''}
            </div>
            <div>
              <div class="row" style="gap:6px">
                <span class="badge brand">${icon('store', 12)} ${esc(sku.store_name || '')} · ${esc(sku.store_campus || '')}</span>
                ${suspended ? badge('店铺暂停营业', 'danger', 'dot') : ''}
                ${sku.status !== 'on_sale' ? stateBadge('sku', sku.status, sku.status_label) : ''}
              </div>
              <h1 style="font-size:22px;margin-top:10px;line-height:1.3">${esc(sku.name)}</h1>
              <div class="muted" style="margin-top:6px">${esc(sku.attrs_text || '默认规格')} ${sku.category ? ' · ' + esc(sku.category) : ''}</div>
              <div style="margin-top:16px;display:flex;align-items:baseline;gap:10px;flex-wrap:wrap">
                <span class="price-lg">${money(sku.price)}</span>
                <span class="muted small">${sku.sold_count > 0 ? `已售 ${sku.sold_count} 件` : '新品上架'}</span>
              </div>
              <div class="alert ${soldOut ? 'warn' : suspended ? 'danger' : 'ok'}" style="margin-top:14px">
                <span class="a-ico">${icon(soldOut ? 'alert' : suspended ? 'alert' : 'check', 15)}</span>
                <div>${soldOut ? '当前库存为 0，暂不可购买；补货后可售状态会自动刷新。' : suspended ? '店铺暂停营业，暂时无法加入购物车或结算。' : `可售数量 <b>${sku.stock}</b> 件，下单支付时以主记录扣减为准。`}</div>
              </div>
              <div class="row" style="margin-top:16px;gap:12px" id="qty-row">
                <div class="stepper"><button type="button" data-step="-1" aria-label="减少">−</button><input id="qty-input" value="1" inputmode="numeric" aria-label="购买数量" /><button type="button" data-step="1" aria-label="增加">+</button></div>
                <span class="muted small">最多可买 ${maxQty} 件</span>
              </div>
              <div class="row" style="margin-top:16px;gap:10px">
                <button class="btn btn-primary btn-lg" id="add-cart" ${soldOut || suspended ? 'disabled' : ''}>${icon('cart', 17)} 加入购物车</button>
                <button class="btn btn-lg" id="buy-now" ${soldOut || suspended ? 'disabled' : ''}>立即购买</button>
              </div>
              <div class="small muted" style="margin-top:12px">${icon('info', 13)} 加入购物车不会占用库存；结算预览时会按最新库存提示不足，只有支付成功才扣减。</div>
            </div>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>规格与商品信息</h3><span class="ch-sub">下单时会把名称、规格属性与成交价写入订单快照</span></div>
          <div class="card-body">
            <dl class="kv" style="grid-template-columns: 96px minmax(0,1fr) 96px minmax(0,1fr)">
              <dt>规格编号</dt><dd class="mono">${esc(sku.sku_id)}</dd>
              <dt>所属店铺</dt><dd>${esc(sku.store_name || '')}</dd>
              <dt>分类</dt><dd>${esc(sku.category || '—')}</dd>
              <dt>规格属性</dt><dd>${esc(sku.attrs_text || '默认规格')}</dd>
              <dt>最近更新</dt><dd>${fmtDt(sku.updated_at)}${sku.updated_by ? ' · ' + esc(sku.updated_by) : ''}</dd>
              <dt>版本号</dt><dd>v${esc(sku.version || 1)}（商家改价/改库存均递增，用于防止旧页面覆盖）</dd>
            </dl>
            ${Object.keys(sku.attrs || {}).length ? `<div class="row" style="margin-top:14px;gap:8px">${Object.entries(sku.attrs).map(([k, v]) => `<span class="tag">${esc(k)}：${esc(v)}</span>`).join('')}</div>` : ''}
          </div>
        </div>
      </div>
      <div class="stack">
        <div class="card">
          <div class="card-head"><h3>${icon('store', 16)} 店铺信息</h3></div>
          <div class="card-body stack" style="gap:10px">
            <div class="row-between"><span class="strong">${esc(store.name || '')}</span>${stateBadge('store', store.status, store.status_label)}</div>
            <div class="small muted">${esc(store.description || '')}</div>
            <dl class="kv">
              <dt>校区</dt><dd>${esc(store.campus || '—')}</dd>
              <dt>自提点</dt><dd>${esc(store.pickup_point || '—')}</dd>
              <dt>交付方式</dt><dd>${(store.delivery_modes || ['pickup']).map(m => m === 'pickup' ? '校园自提' : '送货到楼').join('、')}</dd>
            </dl>
            <a class="btn btn-soft btn-sm" href="#/buyer/catalog?store_id=${esc(store.store_id || '')}" style="align-self:flex-start">查看该店全部商品</a>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>${icon('tag', 16)} 当前可用优惠</h3></div>
          <div class="card-body">
            ${(data.promotions || []).length ? `<div class="promo-list">${data.promotions.map(p => `<div class="promo-opt" style="cursor:default"><div class="po-main"><div class="po-name">${esc(p.name)}</div><div class="po-desc">满 ${money(p.threshold)} 减 ${money(p.reduce)} · 结算时由买家主动选择</div></div><div class="po-amt">-${money(p.reduce)}</div></div>`).join('')}</div>` : `<div class="muted small">暂无进行中的优惠活动；优惠不会自动生效，需在结算页勾选。</div>`}
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>${icon('clock', 16)} 可售状态缓存</h3><span class="ch-sub">Redis 加速展示</span></div>
          <div class="card-body">
            <dl class="kv">
              <dt>数据来源</dt><dd>${sku.stock_cache && sku.stock_cache.cache_hit ? badge('Redis 缓存命中', 'ok', 'dot') : badge('MongoDB 主记录回填', 'info', 'dot')}</dd>
              <dt>当前可售</dt><dd class="strong">${esc(sku.stock)} 件</dd>
              <dt>说明</dt><dd class="small muted">缓存仅用于展示可售状态；扣减、回补一律以 MongoDB 条件更新为准，库存变化后立即失效重建。</dd>
            </dl>
          </div>
        </div>
      </div>
    </div>`;

  // 响应式：小屏改为单列
  const mainGrid = root.querySelector('#sku-main');
  const applyNarrow = () => { mainGrid.style.gridTemplateColumns = window.innerWidth <= 760 ? '1fr' : 'minmax(0, 1.05fr) minmax(0, .95fr)'; };
  applyNarrow();
  window.addEventListener('resize', applyNarrow);

  const qtyInput = root.querySelector('#qty-input');
  const clampQty = () => {
    let v = parseInt(qtyInput.value.replace(/\D/g, ''), 10);
    if (!Number.isFinite(v) || v < 1) v = 1;
    if (v > maxQty) v = maxQty;
    qtyInput.value = String(v);
    return v;
  };
  root.querySelectorAll('[data-step]').forEach(b => b.onclick = () => {
    const cur = parseInt(qtyInput.value, 10) || 1;
    qtyInput.value = String(Math.min(maxQty, Math.max(1, cur + Number(b.dataset.step))));
  });
  qtyInput.onchange = clampQty;
  root.querySelectorAll('[data-thumb]').forEach(b => b.onclick = () => {
    const el = root.querySelector('#big-img-el');
    if (el) el.src = mediaUrl(b.dataset.thumb, { withToken: false });
    root.querySelectorAll('[data-thumb]').forEach(x => x.style.borderColor = 'var(--line)');
    b.style.borderColor = 'var(--brand)';
  });

  const addToCart = async (goCheckout) => {
    const qty = clampQty();
    try {
      await post('/api/cart/items', { sku_id: sku.sku_id, qty });
      if (goCheckout) {
        // 立即购买：只勾选当前规格，其他购物车条目保持原状
        location.hash = '#/buyer/checkout?only=' + encodeURIComponent(sku.sku_id);
      } else {
        toast(`已加入购物车 × ${qty}`, 'ok', 2000);
      }
    } catch (err) { toastError(err); }
  };
  root.querySelector('#add-cart').onclick = () => addToCart(false);
  root.querySelector('#buy-now').onclick = () => addToCart(true);
}
