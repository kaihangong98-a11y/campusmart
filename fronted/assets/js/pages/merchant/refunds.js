// 商家 · 退款记录：失败退款可重试（复用原记录，不重复退款）
import { get, post } from '../../api.js';
import { esc, money, icon, toast, toastError, stateBadge, badge, emptyBlock, spinnerBlock, pagerHtml, bindPager, fmtDt } from '../../ui.js';

const TABS = [{ v: '', label: '全部' }, { v: 'success', label: '退款成功' }, { v: 'failed', label: '退款失败' }];

export async function mount(root, ctx) {
  const state = { status: ctx.query.status || '', page: parseInt(ctx.query.page || '1', 10) || 1 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">退款记录</div>
        <div class="page-desc">缺货撤销与退货退款都会生成退款记录；同一订单行至多一条，失败退款不冲减净额，重试成功后才冲减。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/merchant/after-sales">${icon('refund', 15)} 售后处理</a></div>
    </div>
    <div class="card card-pad" style="margin-bottom:14px"><div class="row-between"><div class="seg" id="fr-tabs"></div><div class="small muted" id="fr-failed"></div></div></div>
    <div id="fr-list">${spinnerBlock()}</div>`;

  const tabsEl = root.querySelector('#fr-tabs');
  const listEl = root.querySelector('#fr-list');

  async function load() {
    ctx.setQuery({ status: state.status, page: state.page > 1 ? state.page : '' });
    listEl.innerHTML = spinnerBlock();
    let data;
    try { data = await get('/api/merchant/refunds', { status: state.status || undefined, page: state.page, size: 10 }); }
    catch (err) { listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="fr-retry">重新加载</button>`)}</div>`; const b = listEl.querySelector('#fr-retry'); if (b) b.onclick = load; return; }
    tabsEl.innerHTML = TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-st="${t.v}">${t.label}</button>`).join('');
    tabsEl.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { state.status = b.dataset.st; state.page = 1; load(); });
    root.querySelector('#fr-failed').innerHTML = data.failed_count ? `当前有 <b style="color:var(--danger)">${data.failed_count}</b> 笔失败退款待重试` : '暂无失败退款';

    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('暂无退款记录', '缺货撤销或退货退款完成后会显示在这里', 'wallet')}</div>`;
      return;
    }
    listEl.innerHTML = `<div class="card">
      <div class="table-wrap"><table class="tbl">
        <thead><tr><th>退款单号</th><th>类型</th><th class="num">金额</th><th>状态</th><th>业务日期</th><th>说明</th><th>经办 / 尝试</th><th></th></tr></thead>
        <tbody>${items.map(r => `<tr class="${r.status === 'failed' ? 'hl' : ''}">
          <td><span class="mono small strong">${esc(r.refund_id)}</span><div class="small muted mono">订单 ${esc(r.order_id)}</div></td>
          <td>${esc(r.kind_label || r.kind)}</td>
          <td class="num strong">${money(r.amount)}</td>
          <td>${stateBadge('refund', r.status, r.status_label)}</td>
          <td class="small">${esc(r.biz_date || fmtDt(r.created_at))}</td>
          <td class="small muted" style="max-width:220px">${esc(r.note || r.reason || '—')}${r.retried_at ? `<div>重试于 ${esc(fmtDt(r.retried_at))}</div>` : ''}</td>
          <td class="small muted">${esc(r.operator_name || '—')}<div>第 ${r.attempt || 1} 次</div></td>
          <td class="right">${r.status === 'failed' ? `<button class="btn btn-sm btn-amber" data-retry="${esc(r.refund_id)}">${icon('refresh', 13)} 重试退款</button>` : ''}</td>
        </tr>`).join('')}</tbody>
      </table></div>
      <div style="padding:0 16px 14px">${pagerHtml(data.page, data.pages, data.total)}</div>
    </div>`;
    bindPager(listEl, (p) => { state.page = p; load(); });

    listEl.querySelectorAll('[data-retry]').forEach(btn => btn.onclick = async () => {
      const old = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spin"></span>重试中…';
      try {
        const res = await post(`/api/merchant/refunds/${encodeURIComponent(btn.dataset.retry)}/retry`);
        toast(res.already ? '该退款已成功，返回原结果，未产生新退款' : '重试退款成功：复用原退款记录，已冲减主单净额', 'ok', 3200);
        await load();
      } catch (err) { toastError(err); btn.disabled = false; btn.innerHTML = old; }
    });
  }

  await load();
}
