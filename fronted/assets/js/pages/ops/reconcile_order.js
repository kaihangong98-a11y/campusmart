// 平台运营 · 支付批次行级追溯：每行实收、优惠分摊、截至统计时点已退、净额及退款来源
import { get } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, fmtDt, fmtDtSec, fmtDate } from '../../ui.js';

export async function mount(root, ctx) {
  const orderId = ctx.params.id;
  const cutoff = (ctx.query && ctx.query.cutoff) || '';
  let d = null;

  async function load() {
    root.innerHTML = spinnerBlock('正在追溯订单行级分摊…');
    try {
      d = await get(`/api/ops/reconcile/orders/${encodeURIComponent(orderId)}`, cutoff ? { cutoff } : null);
      render();
    } catch (err) {
      const extra = err.code === 'NOT_PAID_ORDER' ? '该订单未完成支付，不纳入实收对账。' : (err.message || '');
      root.innerHTML = `<div class="card card-pad">${emptyBlock('无法追溯该订单', extra, 'alert', `<a class="btn btn-primary" href="#/ops/reconcile">返回分店对账</a>`)}</div>`;
    }
  }

  function render() {
    const stores = d.stores || [];
    const lines = d.lines || [];
    const refunds = d.refunds || [];
    const afterSales = d.after_sales || [];
    const filters = (d.promo && d.promo.filters) ? d.promo.filters : null;

    root.innerHTML = `
      <div class="crumb"><a href="#/ops/reconcile">分店对账</a> ${icon('arrow-right', 12)} <span class="mono">${esc(d.order_id)}</span></div>

      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">订单行级追溯</h2>
          ${stateBadge('order', d.order_status)}
          <span class="dh-id mono">${esc(d.order_id)}</span>
          <span class="spacer"></span>
          <a class="btn btn-sm" href="#/ops/reconcile">${icon('arrow-left', 14)} 返回对账</a>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px;flex-wrap:wrap">
          <span>买家 ${esc(d.buyer_name || '—')}</span>
          <span>校区 ${esc(d.campus || '—')}</span>
          <span>支付日 ${esc(d.pay_date || fmtDate(d.pay_time))}（${esc(fmtDt(d.pay_time))}）</span>
          <span>统计时点 <b>${esc(fmtDtSec(d.cutoff))}</b></span>
        </div>
        <div class="amount-grid">
          <div class="amount-cell"><div class="ac-label">实付金额</div><div class="ac-val">${money(d.paid_amount)}</div></div>
          <div class="amount-cell"><div class="ac-label">原始总额 / 优惠合计</div><div class="ac-val">${money(d.total_original)}<span class="small muted" style="font-size:12px"> / -${money(d.discount_total)}</span></div></div>
          <div class="amount-cell"><div class="ac-label">截至时点累计退款</div><div class="ac-val">-${money(d.refunded_cum)}</div></div>
          <div class="amount-cell hl"><div class="ac-label">净额（实付 − 累计退款）</div><div class="ac-val" style="color:var(--brand-600)">${money(d.net_amount)}</div></div>
        </div>
        ${d.promo ? `<div class="row small" style="margin-top:10px;gap:8px;flex-wrap:wrap"><span class="tag">${icon('tag', 12)} ${esc(d.promo.name || d.promo.promo_id || '优惠')}</span><span class="tag">满 ${money(d.promo.threshold ?? 0)} 减 ${money(d.promo.reduce ?? 0)}</span><span class="small muted">本单优惠合计 ${money(d.discount_total)}（已按行分摊）</span></div>` : `<div class="small muted" style="margin-top:10px">本单未使用优惠。</div>`}
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><h3>${icon('box', 16)} 订单行分摊与退款来源</h3><span class="ch-sub">优惠按行原价占比分摊（向下取整到分，余数归最后一行）· 行序固定</span></div>
        <div class="card-body" style="padding:0">
          ${lines.length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>#</th><th>规格</th><th>店铺</th><th class="num">单价 × 数量</th><th class="num">原价</th><th class="num">优惠分摊</th><th class="num">行实付</th><th class="num">截至时点已退</th><th class="num">行净额</th><th>履约 / 售后</th><th>退款来源</th></tr></thead>
            <tbody>${lines.map(l => `<tr>
              <td class="mono small">${l.seq ?? ''}</td>
              <td><div class="strong">${esc(l.name || '—')}</div><div class="small muted">${esc(l.attrs_text || '')}${l.store_id === stores[0]?.store_id && stores.length > 1 ? '' : ''}</div><div class="small muted mono">${esc(l.line_id)}</div></td>
              <td>${esc(l.store_name || l.store_id || '')}</td>
              <td class="num">${money(l.unit_price)} × ${l.qty}</td>
              <td class="num">${money(l.original_amount)}</td>
              <td class="num">-${money(l.discount_share)}</td>
              <td class="num strong">${money(l.paid_amount)}</td>
              <td class="num">${l.refunded_cum ? `-${money(l.refunded_cum)}` : money(0)}</td>
              <td class="num strong" style="color:var(--brand-600)">${money(l.net)}</td>
              <td>
                ${badge(l.fulfill_status_label || l.fulfill_status || '—', l.fulfill_status === 'delivered' ? 'ok' : l.fulfill_status === 'cancelled' ? '' : l.fulfill_status === 'pending_delivery' ? 'info' : '')}
                ${l.after_sale_status ? `<div style="margin-top:4px">${stateBadge('as', l.after_sale_status, l.after_sale_status_label)}</div>` : ''}
              </td>
              <td>
                ${(l.refund_sources || []).length ? `<div class="stack" style="gap:6px">${l.refund_sources.map(r => `<div class="small">
                  <span class="mono">${esc(r.refund_id)}</span>
                  <span class="strong"> ${money(r.amount)}</span>
                  ${badge(r.kind_label || r.kind || '退款', r.kind === 'return' ? 'violet' : 'info')}
                  ${stateBadge('refund', r.status, r.status_label)}
                  ${r.counted ? badge('计入', 'ok') : badge('不计入', '')}
                  <div class="muted">${esc(fmtDt(r.created_at))} · 业务日 ${esc(r.biz_date || '')}</div>
                  ${r.after_sale_id ? `<a href="#/ops/dispute/${esc(r.after_sale_id)}">售后单 ${esc(r.after_sale_id)}</a>` : ''}
                </div>`).join('')}</div>` : `<span class="small muted">无退款记录</span>`}
              </td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyBlock('没有订单行', '', 'box')}
        </div>
      </div>

      <div class="grid grid-side">
        <div class="card">
          <div class="card-head"><h3>${icon('refund', 16)} 全部退款记录</h3><span class="ch-sub">${refunds.length} 条 · 「计入」= 成功且发生时间不晚于统计时点</span></div>
          <div class="card-body" style="padding:0">
            ${refunds.length ? `<div class="table-wrap"><table class="tbl">
              <thead><tr><th>退款单号</th><th>类型</th><th class="num">金额</th><th>状态</th><th>是否计入</th><th>发生时间</th><th>业务日</th><th>关联售后</th></tr></thead>
              <tbody>${refunds.map(r => `<tr>
                <td class="mono small">${esc(r.refund_id)}<div class="small muted">行 ${esc(r.line_id || '—')}</div></td>
                <td>${esc(r.kind_label || r.kind || '—')}</td>
                <td class="num strong">${money(r.amount)}</td>
                <td>${stateBadge('refund', r.status, r.status_label)}</td>
                <td>${r.counted ? badge('计入', 'ok') : badge('不计入', '')}</td>
                <td class="small">${esc(fmtDtSec(r.created_at))}</td>
                <td class="small">${esc(r.biz_date || '—')}</td>
                <td>${r.after_sale_id ? `<a class="mono small" href="#/ops/dispute/${esc(r.after_sale_id)}">${esc(r.after_sale_id)}</a><div class="small muted">${esc((({ pending_review: '待商家审核', approved: '待退货', received: '已收货待退款', reviewing: '平台复核中', rejected: '商家已拒绝', rejected_final: '维持拒绝', refunded: '已退款' })[r.after_sale_status] || r.after_sale_status || ''))}</div>` : '—'}</td>
              </tr>`).join('')}</tbody>
            </table></div>` : emptyBlock('本单暂无退款记录', '', 'refund')}
          </div>
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>${icon('store', 16)} 店铺实付拆分</h3></div>
            <div class="card-body">
              <dl class="kv">
                ${stores.map(s => `<dt>${esc(s.store_name || s.store_id)}</dt><dd>${money(s.paid_amount ?? 0)}<span class="small muted">（${s.delivery_mode === 'delivery' ? '送货到楼' : '校园自提'}）</span></dd>`).join('')}
                ${stores.length ? '' : '<dt>—</dt><dd>—</dd>'}
              </dl>
            </div>
          </div>
          ${afterSales.length ? `<div class="card">
            <div class="card-head"><h3>${icon('shield', 16)} 关联售后单</h3></div>
            <div class="card-body stack" style="gap:8px">
              ${afterSales.map(a => `<a href="#/ops/dispute/${esc(a.after_sale_id)}" class="line-row" style="text-decoration:none;color:inherit">
                <div><div class="mono small strong">${esc(a.after_sale_id)}</div><div class="small muted">订单行 ${esc(a.line_id)} · 应退 ${money(a.refund_amount)}${a.refunded_at ? ' · 退款于 ' + esc(fmtDt(a.refunded_at)) : ''}</div></div>
                ${stateBadge('as', a.status, a.status_label)}
              </a>`).join('')}
            </div>
          </div>` : ''}
          ${alertBox('口径：净额 = 行实付 − 截至统计时点已成功的退款；缺货撤销按行实付整行退回，售后退款按原实付整行退回，不按当前售价重算；失败退款不计入。', 'info')}
        </div>
      </div>`;

    root.querySelectorAll('[data-refresh]').forEach(b => b.onclick = () => load());
  }

  await load();
}
