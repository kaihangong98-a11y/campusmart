// 平台运营 · 争议复核详情：核对拒绝原因、买家异议与凭证后，改判同意退货或维持拒绝
import { get, post, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, reasonDialog, confirmDialog, fmtDt, fmtDtSec } from '../../ui.js';

export async function mount(root, ctx) {
  const asId = ctx.params.id;
  let d = null;

  async function load(silent = false) {
    if (!silent) root.innerHTML = spinnerBlock('正在加载争议详情…');
    try {
      d = await get(`/api/ops/after-sales/${encodeURIComponent(asId)}`);
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('无法查看该售后单', err.message || '', 'alert', `<a class="btn btn-primary" href="#/ops/disputes">返回争议复核</a>`)}</div>`;
    }
  }

  function render() {
    const acts = d.actions || {};
    const line = d.line || d.line_snapshot || {};
    const media = d.media || [];
    const refund = d.refund;
    const appeal = d.appeal || null;
    const review = d.review || null;
    const appealIds = (appeal && appeal.evidence_ids) || [];
    const canReview = !!acts.can_review_dispute;

    root.innerHTML = `
      <div class="crumb"><a href="#/ops/disputes">争议复核</a> ${icon('arrow-right', 12)} <span class="mono">${esc(d.after_sale_id)}</span></div>

      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">争议复核</h2>
          ${stateBadge('as', d.status, d.status_label)}
          <span class="dh-id mono">${esc(d.after_sale_id)}</span>
          <span class="spacer"></span>
          <button class="btn btn-sm" id="dd-refresh">${icon('refresh', 14)} 刷新</button>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px;flex-wrap:wrap">
          <span>买家 ${esc(d.buyer_name || '—')}</span>
          <span>店铺 ${esc(d.store_name || d.store_id || '—')}</span>
          <span>申请时间 ${esc(fmtDt(d.applied_at))}</span>
          ${appeal && appeal.at ? `<span>提出异议 ${esc(fmtDt(appeal.at))}</span>` : ''}
          ${review && review.at ? `<span>复核时间 ${esc(fmtDt(review.at))}</span>` : ''}
        </div>
        <div class="amount-grid">
          <div class="amount-cell"><div class="ac-label">申请退款金额</div><div class="ac-val">${money(d.apply_amount)}</div></div>
          <div class="amount-cell hl"><div class="ac-label">应退金额（原实付整行）</div><div class="ac-val">${money(d.refund_amount)}</div></div>
          <div class="amount-cell"><div class="ac-label">订单行实付</div><div class="ac-val">${money(line.paid_amount || 0)}</div></div>
          <div class="amount-cell"><div class="ac-label">优惠分摊</div><div class="ac-val">-${money(line.discount_share || 0)}</div></div>
        </div>

        ${d.status === 'reviewing' ? alertBox('买家对商家的拒绝提出异议，等待平台复核。请核对商家拒绝原因、买家异议理由与凭证后作出结论：<b>改判同意退货</b>（沿用原申请与退款金额，售后单转回「待退货」，此时<b>不立即退款</b>、<b>不新建售后单</b>，仍需买家退货、商家确认收货并退款）或 <b>维持拒绝</b>（售后单终结，原拒绝意见保留）。', 'violet') : ''}
        ${d.status === 'approved' && review && review.decision === 'overturn' ? alertBox('平台已改判：同意退货，售后单已转回「待退货」，沿用原申请与退款金额，未立即退款、未新建售后单。后续由买家退回商品、商家确认收货并验收后退款。', 'ok') : ''}
        ${d.status === 'rejected_final' ? alertBox('平台已复核并维持商家拒绝，售后单已终结，不会产生退款。原拒绝意见与退款金额保持不变。', 'danger') : ''}
        ${d.status === 'rejected' && !review ? alertBox('商家已拒绝该申请，买家尚未提出异议。若买家提出异议并由平台受理后会进入「复审」状态。', 'info') : ''}
        ${['pending_review', 'received', 'refunded'].includes(d.status) ? alertBox('该售后单当前不在平台复核环节，仅可查看处理记录；如后续进入争议复核会在此显示操作按钮。', 'info') : ''}

        <div class="row" style="margin-top:14px">
          ${canReview ? `<button class="btn btn-primary" data-act="overturn">${icon('check', 15)} 改判：同意退货</button>
            <button class="btn btn-danger-soft" data-act="uphold">${icon('x', 15)} 维持商家拒绝</button>` : ''}
          <a class="btn" href="#/ops/disputes" style="margin-left:auto">返回列表</a>
          <a class="btn" href="#/ops/reconcile/order/${esc(d.order_id)}">查看订单对账追溯</a>
        </div>
        <div id="dd-msg" style="margin-top:12px"></div>
      </div>

      <div class="grid grid-side">
        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>${icon('chat', 16)} 商家拒绝原因</h3><span class="ch-sub">${d.reviewed_by_name ? '审核人 ' + esc(d.reviewed_by_name) : ''}${d.reviewed_at ? ' · ' + esc(fmtDt(d.reviewed_at)) : ''}</span></div>
            <div class="card-body">
              ${d.reject_reason ? `<div class="alert danger"><span class="a-ico">${icon('x', 15)}</span><div>${esc(d.reject_reason)}</div></div>` : `<div class="small muted">${d.reviewed_at ? '商家未填写拒绝原因' : '商家尚未审核'}</div>`}
              ${d.conclusion ? `<div class="small muted" style="margin-top:8px">结论：${esc(d.conclusion)}</div>` : ''}
            </div>
          </div>

          ${appeal ? `<div class="card">
            <div class="card-head"><h3>${icon('shield', 16)} 买家异议（申请平台复核）</h3><span class="ch-sub">${esc(appeal.by_name || d.buyer_name || '')} · ${esc(fmtDt(appeal.at))}</span></div>
            <div class="card-body">
              <div class="alert violet"><span class="a-ico">${icon('info', 15)}</span><div>${esc(appeal.reason || '—')}</div></div>
              ${appealIds.length ? `<div class="small muted" style="margin-top:8px">异议时补充凭证 ${appealIds.length} 项（在右侧凭证区以「异议补充」标记）</div>` : ''}
            </div>
          </div>` : ''}

          ${review ? `<div class="card">
            <div class="card-head"><h3>${icon('shield', 16)} 平台复核结果</h3></div>
            <div class="card-body"><dl class="kv">
              <dt>复核结论</dt><dd>${review.decision === 'overturn' ? badge('改判：同意退货', 'ok') : badge('维持拒绝', 'danger')}</dd>
              <dt>复核理由</dt><dd>${esc(review.reason || '—')}</dd>
              <dt>复核人</dt><dd>${esc(review.reviewer_name || review.by_name || '平台运营')} · ${esc(fmtDt(review.at))}</dd>
              <dt>后续影响</dt><dd class="small muted">${review.decision === 'overturn' ? '沿用原申请与退款金额，转回「待退货」；不立即退款、不新建售后单。' : '售后单终结，原拒绝意见保留，不产生退款。'}</dd>
            </dl></div>
          </div>` : ''}

          ${refund ? `<div class="card">
            <div class="card-head"><h3>${icon('refund', 16)} 退款记录</h3><span class="ch-sub">同一订单行至多一条退款记录</span></div>
            <div class="card-body"><dl class="kv">
              <dt>退款单号</dt><dd class="mono">${esc(refund.refund_id)}</dd>
              <dt>金额</dt><dd class="strong">${money(refund.amount)}</dd>
              <dt>状态</dt><dd>${stateBadge('refund', refund.status, refund.status_label)} ${refund.attempt > 1 ? `<span class="small muted">已尝试 ${refund.attempt} 次</span>` : ''}</dd>
              <dt>说明</dt><dd>${esc(refund.note || '—')}</dd>
            </dl></div>
          </div>` : ''}

          <div class="card">
            <div class="card-head"><h3>${icon('clipboard', 16)} 处理历史</h3></div>
            <div class="card-body"><ul class="timeline">
              ${(d.history || []).map(h => `<li>
                <div class="tl-title">${esc(h.status_label || h.status)} ${h.role ? `<span class="tag">${h.role === 'buyer' ? '买家' : h.role === 'merchant' ? '商家' : '平台运营'}</span>` : ''}</div>
                <div class="tl-meta">${esc(fmtDtSec(h.at))} · ${esc(h.by_name || '系统')}</div>
                ${h.note ? `<div class="tl-reason">${esc(h.note)}</div>` : ''}
              </li>`).join('')}
              ${d.buyer_returned_at ? `<li><div class="tl-title">买家已寄回/送回商品</div><div class="tl-meta">${esc(fmtDtSec(d.buyer_returned_at))}</div></li>` : ''}
            </ul></div>
          </div>

          ${(d.audit || []).length ? `<div class="card">
            <div class="card-head"><h3>${icon('file', 16)} 审计记录</h3><span class="ch-sub">${d.audit.length} 条</span></div>
            <div class="card-body" style="padding:0">
              <div class="table-wrap"><table class="tbl">
                <thead><tr><th>时间</th><th>动作</th><th>状态变化</th><th>操作人</th><th>原因 / 备注</th></tr></thead>
                <tbody>${d.audit.map(g => `<tr>
                  <td class="small">${esc(fmtDtSec(g.at))}</td>
                  <td class="small">${esc(AUDIT_ACTIONS[g.action] || g.action || '—')}</td>
                  <td class="small">${g.from_status || g.to_status ? `${esc((({ reviewing: '平台复核中', approved: '待退货', rejected: '商家已拒绝', rejected_final: '维持拒绝', pending_review: '待商家审核', received: '已收货待退款', refunded: '已退款', success: '退款成功', failed: '退款失败' })[g.from_status] || g.from_status || '—'))} → ${esc((({ reviewing: '平台复核中', approved: '待退货', rejected: '商家已拒绝', rejected_final: '维持拒绝', pending_review: '待商家审核', received: '已收货待退款', refunded: '已退款', success: '退款成功', failed: '退款失败' })[g.to_status] || g.to_status || '—'))}` : '—'}</td>
                  <td class="small">${esc(g.operator_name || '系统')}<div class="small muted">${esc((({ buyer: '买家', merchant: '商家', ops: '平台运营' })[g.role] || g.role || ''))}</div></td>
                  <td class="small">${esc(g.reason || '—')}</td>
                </tr>`).join('')}</tbody>
              </table></div>
            </div>
          </div>` : ''}
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>售后商品与订单</h3></div>
            <div class="card-body">
              <div class="strong">${esc(line.name || '—')}</div>
              <div class="small muted" style="margin-top:3px">${esc(line.attrs_text || '')} · ${money(line.unit_price || 0)} × ${line.qty || 1}</div>
              <div class="small muted" style="margin-top:2px">行实付 ${money(line.paid_amount || 0)}（原价 ${money(line.original_amount || 0)}，优惠分摊 ${money(line.discount_share || 0)}）</div>
              <div class="row small muted" style="margin-top:8px;gap:6px;flex-wrap:wrap"><span>订单</span><span class="mono">${esc(d.order_id)}</span>${d.order && d.order.pay_date ? `<span>支付日 ${esc(d.order.pay_date)}</span>` : ''}</div>
              ${d.order && d.order.campus ? `<div class="small muted">校区 ${esc(d.order.campus)}</div>` : ''}
              ${d.delivery ? `<div class="small muted" style="margin-top:6px">${icon('clipboard', 12)} 已交付：${esc(fmtDt(d.delivery.at))} · ${esc(d.delivery.operator_name || '')} · ${d.delivery.mode === 'pickup' ? '自提核销' : '送货到楼'}${d.delivery.pickup_verified ? ' · 取货凭证已核验' : ''}</div>` : `<div class="small muted" style="margin-top:6px">尚无交付记录</div>`}
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>买家申请原因与凭证</h3><span class="ch-sub">${media.length} 项</span></div>
            <div class="card-body stack" style="gap:10px">
              <div>${esc(d.reason || '—')}</div>
              ${media.length ? `<div class="evidence-grid">${media.map(m => `<div class="evidence-item" data-open="${esc(m.media_id)}"><img src="${mediaUrl(m.media_id)}" alt="" /><div class="ev-cap">${esc(m.title || '凭证')}${appealIds.includes(m.media_id) ? ' · 异议补充' : ''}</div></div>`).join('')}</div>` : `<div class="small muted">双方均未上传凭证图片。</div>`}
              <div class="small muted">点击凭证可放大查看；平台运营可查看全部受限凭证。</div>
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>复核要点</h3></div>
            <div class="card-body small muted" style="line-height:1.75">
              · 复核前请核对：买家申请原因、凭证与交付记录；商家拒绝原因是否成立。<br/>
              · 改判同意：沿用原申请与退款金额，售后单转回「待退货」；<b>不立即退款、不新建售后单、不新增退款记录</b>。<br/>
              · 维持拒绝：售后单转为「维持拒绝」并终结，原拒绝意见与金额均保留。<br/>
              · 复核人不得同时是涉事店铺的经办人；复核结论会通知买家与商家并写入审计日志。
            </div>
          </div>
        </div>
      </div>`;

    root.querySelectorAll('[data-open]').forEach(el => el.onclick = () => window.open(mediaUrl(el.dataset.open), '_blank'));
    root.querySelector('#dd-refresh').onclick = async () => { await load(true); toast('已刷新', 'ok', 1200); };
    root.querySelectorAll('[data-act]').forEach(b => b.onclick = () => onAct(b.dataset.act, b));
  }

  function setMsg(html) { const el = root.querySelector('#dd-msg'); if (el) el.innerHTML = html; }

  async function onAct(act, btn) {
    if (act === 'overturn') {
      const res = await reasonDialog({
        title: '改判：同意退货',
        desc: '改判后售后单转回「待退货」，沿用原申请与退款金额 <b>' + money(d.refund_amount) + '</b>；<b>不会立即退款</b>，也不会新建售后单或新退款记录。需买家退回商品、商家确认收货并验收后由商家发起退款。',
        label: '复核理由',
        placeholder: '请说明改判依据，例如：商品存在质量问题，买家提供的凭证可以证明（至少 2 个字）',
        okText: '确认改判同意退货',
        minLen: 2,
      });
      if (!res) return;
      await run(btn, () => post(`/api/ops/disputes/${encodeURIComponent(asId)}/review`, { decision: 'overturn', reason: res.value }));
      return;
    }
    if (act === 'uphold') {
      const res = await reasonDialog({
        title: '维持商家拒绝',
        desc: '维持拒绝后售后单转为「维持拒绝」并终结，<b>不产生退款</b>；原拒绝意见与退款金额均保持不变，双方会收到复核结果通知。',
        label: '复核理由',
        placeholder: '请说明维持拒绝的依据，例如：超出售后期限且无质量问题的证据（至少 2 个字）',
        okText: '确认维持拒绝',
        danger: true,
        minLen: 2,
      });
      if (!res) return;
      await run(btn, () => post(`/api/ops/disputes/${encodeURIComponent(asId)}/review`, { decision: 'uphold', reason: res.value }));
      return;
    }
  }

  async function run(btn, fn) {
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spin"></span>处理中…';
    try {
      const res = await fn();
      toast(res.message || '复核完成', 'ok', 3600);
      await load(true);
      const st = res.status === 'approved' ? '改判完成：售后单已转回「待退货」，未立即退款、未新建售后单' : '复核完成：维持商家拒绝，售后单已终结';
      setMsg(alertBox(st, res.status === 'approved' ? 'ok' : 'warn'));
    } catch (err) {
      btn.disabled = false;
      btn.innerHTML = old;
      setMsg(alertBox(esc(err.message || '复核失败'), 'danger'));
      toastError(err);
      if (err.code === 'INVALID_AFTER_SALE_STATE') await load(true);
    }
  }

  await load();
}

const AUDIT_ACTIONS = {
  apply: '买家申请售后',
  review_approve: '商家同意退货',
  review_reject: '商家拒绝申请',
  appeal: '买家申请平台复核',
  ops_overturn: '平台改判同意退货',
  ops_uphold: '平台维持拒绝',
  buyer_return_shipped: '买家标记已寄回',
  receive: '商家确认收货验收',
  refund: '商家发起退款',
  refund_success: '退款成功',
  refund_failed: '退款失败',
  refund_retry: '重试退款',
  retry_refund: '重试退款',
};
