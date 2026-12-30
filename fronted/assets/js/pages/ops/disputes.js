// 平台运营 · 争议复核列表：待复核（买家对商家拒绝提出异议）/ 已复核 / 全部
import { get } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, pagerHtml, bindPager, fmtDt, relTime } from '../../ui.js';

const TABS = [
  { v: 'reviewing', label: '待复核' },
  { v: 'resolved', label: '已复核' },
  { v: 'all', label: '全部' },
];

export async function mount(root, ctx) {
  const q = ctx.query || {};
  const state = {
    status: TABS.some(t => t.v === q.status) ? q.status : 'reviewing',
    page: Math.max(1, parseInt(q.page || '1', 10) || 1),
    size: 10,
  };
  let d = null;

  function syncQuery() {
    ctx.setQuery({
      status: state.status === 'reviewing' ? undefined : state.status,
      page: state.page > 1 ? state.page : undefined,
    });
  }

  async function load() {
    if (!d) root.innerHTML = spinnerBlock('正在加载争议列表…');
    try {
      d = await get('/api/ops/disputes', { status: state.status, page: state.page, size: state.size });
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('争议列表加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="dp-retry">重新加载</button>`)}</div>`;
      const b = root.querySelector('#dp-retry');
      if (b) b.onclick = () => { d = null; load(); };
    }
  }

  function render() {
    const items = d.items || [];
    const counts = d.counts || {};
    const pg = { page: d.page, pages: d.pages, total: d.total };

    root.innerHTML = `
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">争议复核</div>
          <div class="page-desc">买家对商家拒绝的售后申请提出异议后进入平台复核。运营只做复核结论：改判同意退货（沿用原申请与金额，转回「待退货」，不立即退款、不新建售后单）或维持拒绝（售后单终结）。</div>
        </div>
        <div class="page-actions">
          <button class="btn" id="dp-refresh">${icon('refresh', 15)} 刷新</button>
        </div>
      </div>

      <div class="row-between" style="margin-bottom:14px;flex-wrap:wrap;gap:10px">
        <div class="seg" id="dp-tabs">
          ${TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-tab="${t.v}">${t.label}${t.v === 'reviewing' ? `<span class="n">${counts.reviewing ?? 0}</span>` : t.v === 'resolved' ? `<span class="n">${counts.resolved ?? 0}</span>` : ''}</button>`).join('')}
        </div>
        <div class="small muted">待复核 <b>${counts.reviewing ?? 0}</b> 件 · 已复核 <b>${counts.resolved ?? 0}</b> 件</div>
      </div>

      <div class="card">
        <div class="card-body" style="padding:0">
          ${items.length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>售后单 / 订单</th><th>买家 / 店铺</th><th class="num">应退金额</th><th>商家拒绝原因</th><th>买家异议理由</th><th>状态</th><th>最近更新</th><th></th></tr></thead>
            <tbody>${items.map(a => `<tr>
              <td>
                <a class="mono small strong" href="#/ops/dispute/${esc(a.after_sale_id)}">${esc(a.after_sale_id)}</a>
                <div class="small muted mono">${esc(a.order_id)}</div>
              </td>
              <td>${esc(a.buyer_name || '—')}<div class="small muted">${esc(a.store_name || a.store_id || '')}</div></td>
              <td class="num strong">${money(a.refund_amount)}<div class="small muted">申请 ${money(a.apply_amount)}</div></td>
              <td class="small" style="max-width:200px">${esc(a.reject_reason || '—')}</td>
              <td class="small" style="max-width:220px">${a.appeal && a.appeal.reason ? esc(a.appeal.reason) : '<span class="muted">—</span>'}${a.appeal && a.appeal.at ? `<div class="small muted">${esc(fmtDt(a.appeal.at))}</div>` : ''}</td>
              <td>${stateBadge('as', a.status, a.status_label)}${a.review ? `<div style="margin-top:4px">${a.review.decision === 'overturn' ? badge('改判同意', 'ok') : badge('维持拒绝', 'danger')}</div>` : ''}</td>
              <td class="small muted">${esc(relTime(a.updated_at || a.created_at))}<div class="small">${esc(fmtDt(a.updated_at || a.created_at))}</div></td>
              <td class="right"><a class="btn btn-sm ${state.status === 'reviewing' ? 'btn-primary' : ''}" href="#/ops/dispute/${esc(a.after_sale_id)}">${a.status === 'reviewing' ? '进入复核' : '查看'}</a></td>
            </tr>`).join('')}</tbody>
          </table></div>
          ${pagerHtml(pg.page, pg.pages, pg.total)}`
          : emptyBlock(state.status === 'reviewing' ? '当前没有待复核的争议' : '暂无售后记录', state.status === 'reviewing' ? '买家对商家拒绝提出异议后会出现在这里；可切换到「已复核」或「全部」查看历史。' : '', 'shield')}
        </div>
      </div>`;

    root.querySelector('#dp-refresh').onclick = async () => { await load(); toast('已刷新', 'ok', 1200); };
    root.querySelectorAll('[data-tab]').forEach(b => b.onclick = () => {
      if (state.status === b.dataset.tab) return;
      state.status = b.dataset.tab;
      state.page = 1;
      syncQuery();
      d = null;
      load();
    });
    bindPager(root, (p) => { state.page = p; syncQuery(); load(); });
  }

  await load();
}
