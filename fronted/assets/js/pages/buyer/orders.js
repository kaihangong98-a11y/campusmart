// 买家 · 我的订单列表
import { get } from '../../api.js';
import { esc, money, icon, badge, stateBadge, emptyBlock, spinnerBlock, pagerHtml, bindPager, fmtDt, fmtDate, mediaUrl } from '../../ui.js';

const TABS = [
  { v: '', label: '全部' },
  { v: 'pending_payment', label: '待付款' },
  { v: 'paid', label: '已付款' },
  { v: 'partially_refunded', label: '部分退款' },
  { v: 'refunded', label: '已退款' },
  { v: 'closed', label: '已关闭' },
];

export async function mount(root, ctx) {
  const state = { status: ctx.query.status || '', page: parseInt(ctx.query.page || '1', 10) || 1, size: 10 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">我的订单</div>
        <div class="page-desc">查看实付、退款与净额；待付款订单可继续支付或关闭；已交付的订单行可申请退货售后。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/buyer/orders?status=pending_payment">${icon('clock', 15)} 待付款订单</a><a class="btn btn-primary" href="#/buyer/catalog">${icon('store', 15)} 继续购物</a></div>
    </div>
    <div class="card" style="margin-bottom:14px;padding:12px 14px"><div class="seg" id="tabs"></div></div>
    <div id="orders-list">${spinnerBlock()}</div>`;

  const tabsEl = root.querySelector('#tabs');
  const listEl = root.querySelector('#orders-list');

  function renderTabs(total) {
    tabsEl.innerHTML = TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-st="${t.v}">${t.label}</button>`).join('');
    tabsEl.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { state.status = b.dataset.st; state.page = 1; load(); });
  }

  async function load() {
    ctx.setQuery({ status: state.status, page: state.page > 1 ? state.page : '' });
    listEl.innerHTML = spinnerBlock();
    let data;
    try {
      data = await get('/api/orders', { status: state.status || undefined, page: state.page, size: state.size });
    } catch (err) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('订单加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="od-retry">重新加载</button>`)}</div>`;
      const b = listEl.querySelector('#od-retry'); if (b) b.onclick = load;
      return;
    }
    renderTabs();
    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('还没有相关订单', state.status ? '切换其他状态查看，或去商品大厅逛逛' : '下单后可以在这里查看支付、交付与退款进度', 'receipt', `<a class="btn btn-primary" href="#/buyer/catalog">去商品大厅</a>`)}</div>`;
      return;
    }
    listEl.innerHTML = `<div class="muted small" style="margin-bottom:10px">共 ${data.total} 笔订单</div>
      <div class="stack" style="gap:12px">
      ${items.map(o => `
        <a class="card" href="#/buyer/order/${esc(o.order_id)}" style="display:block;text-decoration:none;color:inherit;transition:box-shadow .15s" onmouseover="this.style.boxShadow='var(--shadow)'" onmouseout="this.style.boxShadow='var(--shadow-sm)'">
          <div class="card-head" style="border-bottom:1px solid var(--line)">
            <div class="row" style="gap:8px">
              ${stateBadge('order', o.status, o.status_label)}
              <span class="mono small muted">${esc(o.order_id)}</span>
              <span class="small muted">${esc(fmtDt(o.created_at))}${o.pay_date ? ` · 支付日 ${esc(o.pay_date)}` : ''}</span>
            </div>
            <div class="ch-right">
              ${o.last_pay_error && o.status === 'pending_payment' ? badge('上次支付失败', 'danger') : ''}
              <span class="small muted">${o.line_count || 0} 行</span>
            </div>
          </div>
          <div class="card-body" style="display:flex;gap:18px;flex-wrap:wrap">
            <div style="flex:1;min-width:240px">
              <div class="row" style="gap:6px;margin-bottom:6px">
                ${(o.store_names || []).map(n => `<span class="tag">${icon('store', 11)} ${esc(n)}</span>`).join('')}
                ${(o.sub_statuses || []).map(s => `<span class="small muted">${esc(s.store_name)}：${esc(s.fulfill_status_label || s.fulfill_status)}</span>`).join(' ')}
              </div>
              <div class="row" style="gap:10px;align-items:flex-start">
                ${(o.lines_preview || []).slice(0, 3).map(l => `<div class="row" style="gap:6px;align-items:center">
                  <span class="cart-thumb" style="width:38px;height:38px;border-radius:8px">${l.image_media_id ? `<img src="${mediaUrl(l.image_media_id, { withToken: false })}" alt="" />` : icon('image', 16)}</span>
                  <span class="small">${esc(l.name)} <span class="muted">×${l.qty}</span></span>
                </div>`).join('')}
                ${(o.lines_preview || []).length > 3 ? `<span class="small muted">等 ${o.line_count} 行</span>` : ''}
              </div>
            </div>
            <div class="right" style="min-width:170px">
              <div class="small muted">实付 ${money(o.paid_amount)}${o.discount_total ? ` · 优惠 ${money(o.discount_total)}` : ''}</div>
              <div class="row" style="justify-content:flex-end;gap:6px;margin-top:4px">
                ${o.refunded_total > 0 ? `<span class="small" style="color:var(--ok)">已退 ${money(o.refunded_total)}</span>` : ''}
                <span class="price" style="font-weight:700">净额 ${money(o.net_amount !== undefined ? o.net_amount : (o.paid_amount - o.refunded_total))}</span>
              </div>
              <div style="margin-top:10px"><span class="btn btn-sm btn-soft">查看详情 ${icon('arrow-right', 13)}</span></div>
            </div>
          </div>
        </a>`).join('')}
      </div>
      ${pagerHtml(data.page, data.pages, data.total)}`;
    bindPager(listEl, (p) => { state.page = p; load(); window.scrollTo({ top: 0, behavior: 'smooth' }); });
  }

  await load();
}
