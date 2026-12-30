// 商家 · 售后处理详情：审核 / 确认收货验收 / 退款（可模拟失败并重试）
import { get, post, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, openModal, reasonDialog, confirmDialog, fmtDt, fmtDtSec } from '../../ui.js';

export async function mount(root, ctx) {
  const asId = ctx.params.id;
  let d = null;

  async function load() {
    try { d = await get(`/api/merchant/after-sales/${encodeURIComponent(asId)}`); render(); }
    catch (err) { root.innerHTML = `<div class="card card-pad">${emptyBlock('无法查看该售后单', err.message || '', 'alert', `<a class="btn btn-primary" href="#/merchant/after-sales">返回售后列表</a>`)}</div>`; }
  }

  async function reloadQuiet() { try { d = await get(`/api/merchant/after-sales/${encodeURIComponent(asId)}`); } catch (_) { /* ignore */ } render(); }

  function render() {
    const acts = d.actions || {};
    const line = d.line || d.line_snapshot || {};
    const media = d.media || [];
    const refund = d.refund;
    root.innerHTML = `
      <div class="crumb"><a href="#/merchant/after-sales">售后处理</a> ${icon('arrow-right', 12)} <span class="mono">${esc(d.after_sale_id)}</span></div>
      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">售后处理</h2>
          ${stateBadge('as', d.status, d.status_label)}
          <span class="dh-id">${esc(d.after_sale_id)}</span>
          <span class="spacer"></span>
          <button class="btn btn-sm" id="mreload">${icon('refresh', 14)} 刷新</button>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px">
          <span>买家 ${esc(d.buyer_name || '')}</span>
          <span>申请时间 ${esc(fmtDt(d.applied_at))}</span>
          ${d.reviewed_at ? `<span>审核时间 ${esc(fmtDt(d.reviewed_at))}</span>` : ''}
          ${d.received_at ? `<span>收货时间 ${esc(fmtDt(d.received_at))}</span>` : ''}
          ${d.refunded_at ? `<span>退款时间 ${esc(fmtDt(d.refunded_at))}</span>` : ''}
        </div>
        <div class="amount-grid">
          <div class="amount-cell"><div class="ac-label">申请退款金额</div><div class="ac-val">${money(d.apply_amount)}</div></div>
          <div class="amount-cell hl"><div class="ac-label">应退金额（原实付整行）</div><div class="ac-val">${money(d.refund_amount)}</div></div>
          <div class="amount-cell"><div class="ac-label">订单行实付</div><div class="ac-val">${money(line.paid_amount || 0)}</div></div>
          <div class="amount-cell"><div class="ac-label">优惠分摊</div><div class="ac-val">-${money(line.discount_share || 0)}</div></div>
        </div>
        ${d.status === 'pending_review' ? alertBox('买家已提交退货申请，请审核是否同意。拒绝时必须填写原因；同意后进入「待退货」，此时退款金额与可售库存都不变化。', 'warn') : ''}
        ${d.status === 'approved' ? alertBox(`已同意退货，等待买家寄回/送回商品${d.buyer_returned_at ? `（买家已于 ${esc(fmtDt(d.buyer_returned_at))} 标记寄回）` : ''}。收到商品后请在此确认收货并验收。`, 'info') : ''}
        ${d.status === 'received' ? alertBox('已确认收到退货。验收完好会在收货时回补可售库存；破损件不增加可售。请点击「确认退款」按原实付整行退款。', 'violet') : ''}
        ${d.status === 'refunded' ? alertBox('退款已完成，订单行已标记为已退款，主单净额已按实收 − 累计成功退款重算。', 'ok') : ''}
        ${d.status === 'rejected' ? alertBox(`已拒绝买家申请：${esc(d.reject_reason || '')}。买家可在规定时间内提出异议，由平台运营复核。`, 'danger') : ''}
        ${d.status === 'reviewing' ? alertBox(`买家已提出异议，平台运营正在复核：${esc(d.appeal && d.appeal.reason || '')}。复核期间请保持凭证完整。`, 'violet') : ''}
        ${d.status === 'rejected_final' ? alertBox(`平台复核已维持拒绝：${esc(d.reject_reason || '')}。该售后单已终结。`, 'danger') : ''}
        <div class="row" style="margin-top:14px">
          ${acts.can_review ? `<button class="btn btn-primary" data-act="approve">${icon('check', 15)} 同意退货</button><button class="btn btn-danger-soft" data-act="reject">${icon('x', 15)} 拒绝申请</button>` : ''}
          ${acts.can_receive ? `<button class="btn btn-primary" data-act="receive">${icon('clipboard', 15)} 确认收到退货并验收</button>` : ''}
          ${acts.can_refund ? `<button class="btn btn-primary" data-act="refund">${icon('wallet', 15)} 确认退款 ${money(d.refund_amount)}</button>` : ''}
          <a class="btn" href="#/merchant/orders" style="margin-left:auto">订单列表</a>
        </div>
        <div id="as-act-msg" style="margin-top:12px"></div>
      </div>

      <div class="grid grid-side">
        <div class="stack">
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

          ${d.review ? `<div class="card">
            <div class="card-head"><h3>${icon('shield', 16)} 平台复核结果</h3></div>
            <div class="card-body"><dl class="kv">
              <dt>复核结论</dt><dd>${d.review.decision === 'overturn' ? badge('改判：同意退货', 'ok') : badge('维持拒绝', 'danger')}</dd>
              <dt>复核理由</dt><dd>${esc(d.review.reason || '—')}</dd>
              <dt>复核人</dt><dd>${esc(d.review.by_name || '平台运营')} · ${esc(fmtDt(d.review.at))}</dd>
              <dt>说明</dt><dd class="small muted">${d.review.decision === 'overturn' ? '改判沿用原申请与金额，售后单转回「待退货」，需要你按正常流程确认收货并退款。' : '维持拒绝后售后单终结，不会产生退款。'}</dd>
            </dl></div>
          </div>` : ''}

          ${refund ? `<div class="card">
            <div class="card-head"><h3>${icon('refund', 16)} 退款记录</h3><span class="ch-sub">同一订单行至多一条退款记录，重试复用原记录</span></div>
            <div class="card-body"><dl class="kv">
              <dt>退款单号</dt><dd class="mono">${esc(refund.refund_id)}</dd>
              <dt>金额</dt><dd class="strong">${money(refund.amount)}</dd>
              <dt>状态</dt><dd>${stateBadge('refund', refund.status, refund.status_label)} ${refund.attempt > 1 ? `<span class="small muted">已尝试 ${refund.attempt} 次</span>` : ''}</dd>
              <dt>说明</dt><dd>${esc(refund.note || '—')}</dd>
            </dl>
            ${refund.status === 'failed' ? `<div class="row" style="margin-top:12px"><button class="btn btn-amber" data-act="retry" data-refund="${esc(refund.refund_id)}">${icon('refresh', 15)} 重试退款</button><span class="small muted">重试成功后才冲减主单净额，不重复回补库存</span></div>` : ''}
            </div>
          </div>` : ''}
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>售后商品与订单</h3></div>
            <div class="card-body">
              <div class="strong">${esc(line.name || '—')}</div>
              <div class="small muted" style="margin-top:3px">${esc(line.attrs_text || '')} · ${money(line.unit_price || 0)} × ${line.qty || 1}</div>
              <div class="small muted" style="margin-top:2px">行实付 ${money(line.paid_amount || 0)}</div>
              <div class="row small muted" style="margin-top:8px;gap:6px"><span>订单</span><span class="mono">${esc(d.order_id)}</span></div>
              ${d.order && d.order.pay_date ? `<div class="small muted">支付日 ${esc(d.order.pay_date)}</div>` : ''}
              ${d.delivery ? `<div class="small muted" style="margin-top:6px">${icon('clipboard', 12)} 交付：${esc(fmtDt(d.delivery.at))} · ${esc(d.delivery.operator_name || '')} · ${d.delivery.mode === 'pickup' ? '自提核销' : '送货到楼'}</div>` : ''}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>买家申请原因与凭证</h3><span class="ch-sub">${media.length} 项</span></div>
            <div class="card-body stack" style="gap:10px">
              <div>${esc(d.reason || '—')}</div>
              ${d.appeal ? `<div class="alert violet"><span class="a-ico">${icon('chat', 15)}</span><div><b>异议理由：</b>${esc(d.appeal.reason || '')}</div></div>` : ''}
              ${media.length ? `<div class="evidence-grid">${media.map(m => `<div class="evidence-item" data-open="${esc(m.media_id)}"><img src="${mediaUrl(m.media_id)}" alt="" /><div class="ev-cap">${esc(m.title || '凭证')}</div></div>`).join('')}</div>` : `<div class="small muted">买家未上传凭证图片。</div>`}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>处理要点</h3></div>
            <div class="card-body small muted" style="line-height:1.75">
              · 审核同意时只改变售后状态，不退款、不改库存；确认收货并验收时才决定是否回补可售。<br/>
              · 验收「完好」→ 可售库存 +qty；验收「破损」→ 记录处置台账但不增加可售。<br/>
              · 退款按订单行实付金额（含优惠分摊后的金额）整行退回，不按当前售价重算。
            </div>
          </div>
        </div>
      </div>`;

    root.querySelectorAll('[data-open]').forEach(el => el.onclick = () => window.open(mediaUrl(el.dataset.open), '_blank'));
    const reload = root.querySelector('#mreload'); if (reload) reload.onclick = async () => { await load(); toast('已刷新', 'ok', 1300); };
    root.querySelectorAll('[data-act]').forEach(b => b.onclick = () => onAct(b.dataset.act, b));
  }

  function setMsg(html) { const el = root.querySelector('#as-act-msg'); if (el) el.innerHTML = html; }

  async function onAct(act, btn) {
    if (act === 'approve') {
      const ok = await confirmDialog({ title: '同意退货申请', body: `同意后售后单进入「待退货」，买家会收到通知并寄回商品；此时退款金额与可售库存都<b>不会变化</b>，须在确认收货并验收后才能退款。`, okText: '同意退货' });
      if (!ok) return;
      await run(btn, () => post(`/api/merchant/after-sales/${encodeURIComponent(asId)}/review`, { decision: 'approve' }), '已同意退货，等待买家退回商品');
      return;
    }
    if (act === 'reject') {
      const res = await reasonDialog({ title: '拒绝退货申请', desc: '拒绝必须填写原因，买家可以看到并据此申请平台复核。', label: '拒绝原因', placeholder: '例如：已拆封使用，影响二次销售（至少 2 个字）', okText: '确认拒绝', danger: true });
      if (!res) return;
      await run(btn, () => post(`/api/merchant/after-sales/${encodeURIComponent(asId)}/review`, { decision: 'reject', reason: res.value }), '已拒绝申请，等待买家确认');
      return;
    }
    if (act === 'receive') {
      openReceiveModal();
      return;
    }
    if (act === 'refund') {
      openRefundModal();
      return;
    }
    if (act === 'retry') {
      await run(btn, () => post(`/api/merchant/refunds/${encodeURIComponent(btn.dataset.refund)}/retry`), '重试退款成功');
    }
  }

  async function run(btn, fn, okMsg) {
    const old = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spin"></span>处理中…';
    try {
      const res = await fn();
      toast(okMsg || res.message || '操作成功', 'ok', 2800);
      await reloadQuiet();
    } catch (err) {
      btn.disabled = false; btn.innerHTML = old;
      setMsg(alertBox(esc(err.message || '操作失败'), 'danger'));
      toastError(err);
    }
  }

  function openReceiveModal() {
    openModal({
      title: '确认收到退货并验收',
      body: `<div class="stack">
        ${alertBox('请确认已实际收到买家退回的商品。验收结论决定是否增加可售库存：完好 → 可售 +' + (d.line_snapshot ? d.line_snapshot.qty || 1 : 1) + '；破损 → 仅记录处置台账，不增加可售。', 'info')}
        <div class="field"><label>验收结论</label>
          <div class="stack" style="gap:8px">
            <label class="checkbox-row" style="padding:10px 12px;border:1px solid var(--line);border-radius:10px"><input type="radio" class="cb" name="insp" value="good" checked /> <span><b>完好可再售</b>：验收入库时可售库存 +数量</span></label>
            <label class="checkbox-row" style="padding:10px 12px;border:1px solid var(--line);border-radius:10px"><input type="radio" class="cb" name="insp" value="damaged" /> <span><b>破损/不可再售</b>：不增加可售库存，记录破损处置台账</span></label>
          </div>
        </div>
        <div class="field"><label>验收说明（选填）</label><textarea class="textarea" id="insp-note" placeholder="例如：外箱压损、灯罩破裂 / 包装完好，不影响二次销售"></textarea></div>
        <div class="small" style="color:var(--danger)" id="insp-err"></div>
      </div>`,
      footer: `<button class="btn" data-modal-close>取消</button><button class="btn btn-primary" id="insp-ok">确认收货</button>`,
      onMount(el, close) {
        el.querySelector('#insp-ok').onclick = async () => {
          const inspection = el.querySelector('input[name="insp"]:checked').value;
          const note = el.querySelector('#insp-note').value.trim();
          const errEl = el.querySelector('#insp-err');
          const btn = el.querySelector('#insp-ok'); btn.disabled = true; btn.innerHTML = '<span class="spin"></span>提交中…';
          try {
            const res = await post(`/api/merchant/after-sales/${encodeURIComponent(asId)}/receive`, { inspection, note });
            close();
            toast(res.restocked ? '已确认收货并验收完好，可售库存已回补' : '已确认收货，验收为破损，不增加可售库存', 'ok', 3200);
            await reloadQuiet();
          } catch (err) { errEl.textContent = err.message || '提交失败'; btn.disabled = false; btn.innerHTML = '确认收货'; }
        };
      },
    });
  }

  function openRefundModal() {
    openModal({
      title: '确认退款',
      body: `<div class="stack">
        ${alertBox(`将按该订单行实付金额 <b>${money(d.refund_amount)}</b> 原路退回。同一订单行只保留一条退款记录；若退款失败，不冲减主单净额，售后单保持「已收到退货」，可稍后重试。`, 'info')}
        <label class="checkbox-row"><input type="checkbox" class="cb" id="rf-fail" /> 模拟退款失败（演练失败处理：净额暂不冲减、可重试退款）</label>
        <div class="small" style="color:var(--danger)" id="rf-err"></div>
      </div>`,
      footer: `<button class="btn" data-modal-close>取消</button><button class="btn btn-primary" id="rf-ok">确认退款 ${money(d.refund_amount)}</button>`,
      onMount(el, close) {
        el.querySelector('#rf-ok').onclick = async () => {
          const simulate = el.querySelector('#rf-fail').checked;
          const errEl = el.querySelector('#rf-err');
          const btn = el.querySelector('#rf-ok'); btn.disabled = true; btn.innerHTML = '<span class="spin"></span>退款处理中…';
          try {
            const res = await post(`/api/merchant/after-sales/${encodeURIComponent(asId)}/refund`, { simulate_fail: simulate });
            close();
            toast(res.already ? '该售后单已退款，返回原结果，未重复退款' : '退款成功，已按原实付金额退回', 'ok', 3000);
            await reloadQuiet();
          } catch (err) {
            if (err.code === 'REFUND_FAILED') {
              close();
              toast('模拟退款失败：未冲减净额，售后单保持「已收到退货」', 'warn', 4200);
              await reloadQuiet();
              setMsg(alertBox(`模拟退款失败：退款记录为「失败」，主单净额未冲减。可点击「重试退款」复用原退款记录重试。`, 'warn'));
            } else {
              errEl.textContent = err.message || '退款失败';
              btn.disabled = false; btn.innerHTML = `确认退款 ${money(d.refund_amount)}`;
            }
          }
        };
      },
    });
  }

  await load();
}
