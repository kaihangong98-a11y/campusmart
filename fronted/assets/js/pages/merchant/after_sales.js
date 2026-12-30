// 商家 · 售后处理列表（本店）
import { get } from '../../api.js';
import { esc, money, icon, stateBadge, emptyBlock, spinnerBlock, pagerHtml, bindPager, fmtDt } from '../../ui.js';

const TABS = [
  { v: '', label: '全部', k: 'all' },
  { v: 'pending_review', label: '待审核', k: 'pending_review' },
  { v: 'approved', label: '待收货', k: 'approved' },
  { v: 'received', label: '待退款', k: 'received' },
  { v: 'refunded', label: '已退款', k: 'refunded' },
  { v: 'rejected', label: '已拒绝', k: 'rejected' },
  { v: 'reviewing', label: '平台复核中', k: 'reviewing' },
];

export async function mount(root, ctx) {
  const state = { status: ctx.query.status || '', page: parseInt(ctx.query.page || '1', 10) || 1 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">售后处理</div>
        <div class="page-desc">审核退货申请 → 确认收到退货并验收（完好回补可售、破损不增加）→ 按原实付金额退款；退款失败可重试，不重复退款。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/merchant/refunds">${icon('wallet', 15)} 退款记录</a></div>
    </div>
    <div class="card" style="margin-bottom:14px;padding:12px 14px"><div class="seg" id="mas-tabs"></div></div>
    <div id="mas-list">${spinnerBlock()}</div>`;

  const tabsEl = root.querySelector('#mas-tabs');
  const listEl = root.querySelector('#mas-list');

  async function load() {
    ctx.setQuery({ status: state.status, page: state.page > 1 ? state.page : '' });
    listEl.innerHTML = spinnerBlock();
    let data;
    try { data = await get('/api/merchant/after-sales', { status: state.status || undefined, page: state.page, size: 10 }); }
    catch (err) { listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="mas-retry">重新加载</button>`)}</div>`; const b = listEl.querySelector('#mas-retry'); if (b) b.onclick = load; return; }
    const c = data.counts || {};
    tabsEl.innerHTML = TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-st="${t.v}">${t.label}${c[t.k] !== undefined ? `<span class="n">${c[t.k]}</span>` : ''}</button>`).join('');
    tabsEl.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { state.status = b.dataset.st; state.page = 1; load(); });

    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('暂无售后单', '买家对已交付商品提交退货申请后会出现在这里', 'refund')}</div>`;
      return;
    }
    listEl.innerHTML = `<div class="stack" style="gap:12px">
      ${items.map(a => `<a class="card" href="#/merchant/after-sale/${esc(a.after_sale_id)}" style="display:block;text-decoration:none;color:inherit">
        <div class="card-body" style="display:flex;gap:16px;flex-wrap:wrap;align-items:center">
          <div style="flex:1;min-width:240px">
            <div class="row" style="gap:8px">
              ${stateBadge('as', a.status, a.status_label)}
              <span class="mono small muted">${esc(a.after_sale_id)}</span>
              <span class="small muted">${esc(fmtDt(a.applied_at))}</span>
              ${a.inspection ? (a.inspection === 'good' ? '<span class="badge ok">验收完好</span>' : '<span class="badge danger">验收破损</span>') : ''}
            </div>
            <div class="strong" style="margin-top:8px">${esc(a.line_snapshot && a.line_snapshot.name || '订单行')} <span class="muted small">${esc(a.line_snapshot && a.line_snapshot.attrs_text || '')} × ${esc(a.line_snapshot && a.line_snapshot.qty || 1)}</span></div>
            <div class="small muted" style="margin-top:3px">买家 ${esc(a.buyer_name || '')} · 原因：${esc(a.reason || '—')}${a.reject_reason ? ` · 拒绝原因：${esc(a.reject_reason)}` : ''}</div>
          </div>
          <div class="right" style="min-width:150px">
            <div class="small muted">退款金额（原实付）</div>
            <div class="price" style="font-weight:700">${money(a.refund_amount !== undefined ? a.refund_amount : a.apply_amount)}</div>
            <div style="margin-top:8px"><span class="btn btn-sm ${a.status === 'pending_review' || a.status === 'approved' || a.status === 'received' ? 'btn-primary' : 'btn-soft'}">${a.status === 'pending_review' ? '去审核' : a.status === 'approved' ? '确认收货' : a.status === 'received' ? '去退款' : '查看'} ${icon('arrow-right', 13)}</span></div>
          </div>
        </div>
      </a>`).join('')}
    </div>
    ${pagerHtml(data.page, data.pages, data.total)}`;
    bindPager(listEl, (p) => { state.page = p; load(); });
  }

  await load();
}
