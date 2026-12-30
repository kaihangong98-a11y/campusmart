// 买家 · 售后与退款列表
import { get } from '../../api.js';
import { esc, money, icon, stateBadge, emptyBlock, spinnerBlock, pagerHtml, bindPager, fmtDt } from '../../ui.js';

const TABS = [
  { v: '', label: '全部', k: 'all' },
  { v: 'active', label: '进行中', k: 'active' },
  { v: 'pending_review', label: '待审核', k: 'pending_review' },
  { v: 'approved', label: '待退货', k: 'approved' },
  { v: 'received', label: '待退款', k: 'received' },
  { v: 'reviewing', label: '复核中', k: 'reviewing' },
  { v: 'rejected', label: '已拒绝', k: 'rejected' },
  { v: 'refunded', label: '已退款', k: 'refunded' },
];

export async function mount(root, ctx) {
  const state = { status: ctx.query.status || '', page: parseInt(ctx.query.page || '1', 10) || 1 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">售后与退款</div>
        <div class="page-desc">退货退款分步可查：申请 → 商家审核 → 确认收货 → 退款；被拒绝后可申请平台复核，改判沿用原申请、不新增售后单。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/buyer/orders">${icon('receipt', 15)} 我的订单</a></div>
    </div>
    <div class="card" style="margin-bottom:14px;padding:12px 14px"><div class="seg" id="as-tabs"></div></div>
    <div id="as-list">${spinnerBlock()}</div>`;

  const tabsEl = root.querySelector('#as-tabs');
  const listEl = root.querySelector('#as-list');

  async function load() {
    ctx.setQuery({ status: state.status, page: state.page > 1 ? state.page : '' });
    listEl.innerHTML = spinnerBlock();
    let data;
    try { data = await get('/api/after-sales', { status: state.status || undefined, page: state.page, size: 10 }); }
    catch (err) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="as-retry">重新加载</button>`)}</div>`;
      const b = listEl.querySelector('#as-retry'); if (b) b.onclick = load; return;
    }
    const c = data.counts || {};
    tabsEl.innerHTML = TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-st="${t.v}">${t.label}${c[t.k] !== undefined ? `<span class="n">${c[t.k]}</span>` : ''}</button>`).join('');
    tabsEl.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { state.status = b.dataset.st; state.page = 1; load(); });

    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('暂无售后记录', '已交付的商品如有问题，可在订单详情对应订单行点击「申请售后」', 'refund', `<a class="btn btn-primary" href="#/buyer/orders">查看我的订单</a>`)}</div>`;
      return;
    }
    listEl.innerHTML = `<div class="stack" style="gap:12px">
      ${items.map(a => `<a class="card" href="#/buyer/after-sale/${esc(a.after_sale_id)}" style="display:block;text-decoration:none;color:inherit">
        <div class="card-body" style="display:flex;gap:16px;flex-wrap:wrap;align-items:center">
          <div style="flex:1;min-width:240px">
            <div class="row" style="gap:8px">
              ${stateBadge('as', a.status, a.status_label)}
              <span class="mono small muted">${esc(a.after_sale_id)}</span>
              <span class="small muted">${esc(fmtDt(a.applied_at || a.created_at))}</span>
            </div>
            <div class="strong" style="margin-top:8px">${esc(a.line_snapshot && a.line_snapshot.name || '订单行')} <span class="muted small">${esc(a.line_snapshot && a.line_snapshot.attrs_text || '')} × ${esc(a.line_snapshot && a.line_snapshot.qty || 1)}</span></div>
            <div class="small muted" style="margin-top:3px">${icon('store', 12)} ${esc(a.store_name || '')} · 原因：${esc(a.reason || '—')}${a.reject_reason ? ` · 拒绝原因：${esc(a.reject_reason)}` : ''}</div>
          </div>
          <div class="right" style="min-width:150px">
            <div class="small muted">申请金额 / 退款金额</div>
            <div class="price" style="font-weight:700">${money(a.refund_amount !== undefined ? a.refund_amount : a.apply_amount)}</div>
            <div style="margin-top:8px"><span class="btn btn-sm btn-soft">查看进度 ${icon('arrow-right', 13)}</span></div>
          </div>
        </div>
      </a>`).join('')}
    </div>
    ${pagerHtml(data.page, data.pages, data.total)}`;
    bindPager(listEl, (p) => { state.page = p; load(); });
  }

  await load();
}
