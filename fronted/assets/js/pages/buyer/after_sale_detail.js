// 买家 · 售后详情：分步进度、凭证、异议申请、标记已寄回
import { get, post, mediaUrl, uploadMedia } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, openModal, reasonDialog, fmtDt, fmtDtSec } from '../../ui.js';

export async function mount(root, ctx) {
  const asId = ctx.params.id;
  let d = null;

  async function load() {
    root.innerHTML = spinnerBlock();
    try { d = await get(`/api/after-sales/${encodeURIComponent(asId)}`); render(); }
    catch (err) { root.innerHTML = `<div class="card card-pad">${emptyBlock('无法查看该售后单', err.message || '', 'alert', `<a class="btn btn-primary" href="#/buyer/after-sales">返回售后列表</a>`)}</div>`; }
  }

  function render() {
    const acts = d.actions || {};
    const line = d.line || (d.line_snapshot || {});
    const media = d.media || [];
    root.innerHTML = `
      <div class="crumb"><a href="#/buyer/after-sales">售后与退款</a> ${icon('arrow-right', 12)} <span class="mono">${esc(d.after_sale_id)}</span></div>
      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">售后进度</h2>
          ${stateBadge('as', d.status, d.status_label)}
          <span class="dh-id">${esc(d.after_sale_id)}</span>
          <span class="spacer"></span>
          <a class="btn btn-sm" href="#/buyer/order/${esc(d.order_id)}">${icon('receipt', 14)} 查看订单</a>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px">
          <span>${icon('store', 12)} ${esc(d.store_name || '')}</span>
          <span>申请时间 ${esc(fmtDt(d.applied_at || d.created_at))}</span>
          ${d.reviewed_at ? `<span>审核时间 ${esc(fmtDt(d.reviewed_at))}</span>` : ''}
          ${d.refunded_at ? `<span>退款时间 ${esc(fmtDt(d.refunded_at))}</span>` : ''}
        </div>
        <div class="amount-grid">
          <div class="amount-cell"><div class="ac-label">申请退款金额</div><div class="ac-val">${money(d.apply_amount)}</div></div>
          <div class="amount-cell hl"><div class="ac-label">当前退款金额（沿用原申请）</div><div class="ac-val">${money(d.refund_amount)}</div></div>
          <div class="amount-cell"><div class="ac-label">实付行金额</div><div class="ac-val">${money(line.paid_amount || 0)}</div></div>
        </div>
        ${d.status === 'rejected' ? alertBox(`商家已拒绝：${esc(d.reject_reason || '—')}。${acts.can_appeal ? '如不认可，可点击下方「提出异议」申请平台复核。' : ''}`, 'danger') : ''}
        ${d.status === 'approved' ? alertBox(`商家已同意退货，请将商品退回「${esc(d.store_name)}」${d.buyer_returned_at ? `（你已于 ${esc(fmtDt(d.buyer_returned_at))} 标记寄回）` : '，并点击「我已完成寄回/送回」告知商家'}。商家确认收货并验收后才会退款。`, 'info') : ''}
        ${d.status === 'received' ? alertBox('商家已确认收到退货，正在处理退款；若退款失败，商家可重试，期间净额不冲减。', 'violet') : ''}
        ${d.status === 'reviewing' ? alertBox(`已提交平台复核：${esc(d.appeal && d.appeal.reason || '')}。复核改判沿用原申请金额，不会立即退款，也不会生成第二张售后单。`, 'violet') : ''}
        ${d.status === 'refunded' ? alertBox(`退款已完成：${esc(d.conclusion || '按原实付金额退回')}。${d.refund ? `退款单号 ${esc(d.refund.refund_id)}，退款时间 ${esc(fmtDt(d.refunded_at))}。` : ''}`, 'ok') : ''}
        ${d.status === 'rejected_final' ? alertBox(`平台复核维持商家拒绝：${esc(d.reject_reason || '')}。该售后单已终结，不能重复申请。`, 'danger') : ''}
        <div class="row" style="margin-top:14px">
          ${acts.can_appeal ? `<button class="btn btn-amber" data-act="appeal">${icon('chat', 15)} 提出异议，申请平台复核</button>` : ''}
          ${acts.can_return_shipped ? `<button class="btn btn-primary" data-act="return-ship">${icon('truck', 15)} 我已完成寄回 / 送回商品</button>` : ''}
          ${d.status === 'approved' && !acts.can_return_shipped && !d.buyer_returned_at ? `<button class="btn btn-primary" data-act="return-ship">${icon('truck', 15)} 我已完成寄回 / 送回商品</button>` : ''}
          <a class="btn" href="#/buyer/order/${esc(d.order_id)}">查看订单详情</a>
        </div>
      </div>

      <div class="grid grid-side">
        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>${icon('clipboard', 16)} 处理进度</h3><span class="ch-sub">各步骤时间与经办人</span></div>
            <div class="card-body"><ul class="timeline">
              ${(d.history || []).map(h => `<li>
                <div class="tl-title">${esc(h.status_label || h.status)} ${h.role ? `<span class="tag">${h.role === 'buyer' ? '买家' : h.role === 'merchant' ? '商家' : '平台运营'}</span>` : ''}</div>
                <div class="tl-meta">${esc(fmtDtSec(h.at))} · ${esc(h.by_name || '系统')}</div>
                ${h.note ? `<div class="tl-reason">${esc(h.note)}</div>` : ''}
              </li>`).join('')}
              ${d.buyer_returned_at ? `<li><div class="tl-title">买家已寄回商品</div><div class="tl-meta">${esc(fmtDtSec(d.buyer_returned_at))}</div></li>` : ''}
            </ul></div>
          </div>

          ${d.inspection || d.reject_reason || d.review ? `<div class="card">
            <div class="card-head"><h3>审核与验收意见</h3></div>
            <div class="card-body"><dl class="kv">
              ${d.reason ? `<dt>申请原因</dt><dd>${esc(d.reason)}</dd>` : ''}
              ${d.reject_reason ? `<dt>拒绝原因</dt><dd>${esc(d.reject_reason)}</dd>` : ''}
              ${d.inspection ? `<dt>验收结论</dt><dd>${d.inspection === 'good' ? badge('商品完好，已回补可售库存', 'ok') : badge('商品破损，不增加可售库存', 'danger')} ${esc(d.inspection_note || '')}</dd>` : ''}
              ${d.review ? `<dt>平台复核</dt><dd>${d.review.decision === 'overturn' ? badge('改判：支持买家退货', 'ok') : badge('维持商家拒绝', 'danger')} ${esc(d.review.reason || '')} <span class="muted small">· ${esc(d.review.by_name || '')} ${esc(fmtDt(d.review.at))}</span></dd>` : ''}
              ${d.conclusion ? `<dt>处理结论</dt><dd>${esc(d.conclusion)}</dd>` : ''}
            </dl></div>
          </div>` : ''}

          ${d.refund ? `<div class="card">
            <div class="card-head"><h3>${icon('refund', 16)} 退款记录</h3></div>
            <div class="card-body"><dl class="kv">
              <dt>退款单号</dt><dd class="mono">${esc(d.refund.refund_id)}</dd>
              <dt>金额</dt><dd class="strong">${money(d.refund.amount)}（${esc(d.refund.kind_label || d.refund.kind)}）</dd>
              <dt>状态</dt><dd>${stateBadge('refund', d.refund.status, d.refund.status_label)} ${d.refund.attempt > 1 ? `<span class="small muted">第 ${d.refund.attempt} 次尝试</span>` : ''}</dd>
              <dt>说明</dt><dd>${esc(d.refund.note || '—')}</dd>
              ${d.refund.biz_date ? `<dt>业务日期</dt><dd>${esc(d.refund.biz_date)}</dd>` : ''}
            </dl></div>
          </div>` : ''}
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>售后商品</h3></div>
            <div class="card-body">
              <div class="strong">${esc(line.name || line.name_snapshot || '—')}</div>
              <div class="small muted" style="margin-top:3px">${esc(line.attrs_text || '')} · ${money(line.unit_price || 0)} × ${line.qty || 1}</div>
              <div class="small muted" style="margin-top:2px">行实付 ${money(line.paid_amount || 0)}${line.discount_share ? `（含优惠分摊 ${money(line.discount_share)}）` : ''}</div>
              <div class="small muted mono" style="margin-top:6px">订单 ${esc(d.order_id)}</div>
              ${d.order && d.order.pay_date ? `<div class="small muted">支付日 ${esc(d.order.pay_date)}</div>` : ''}
              ${d.delivery ? `<div class="small muted" style="margin-top:6px">${icon('clipboard', 12)} 交付：${esc(fmtDt(d.delivery.at))} · ${esc(d.delivery.operator_name || '')} · ${d.delivery.mode === 'pickup' ? '自提核销' : '送货到楼'}</div>` : ''}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>凭证与开箱记录</h3><span class="ch-sub">${media.length} 项</span></div>
            <div class="card-body">
              ${media.length ? `<div class="evidence-grid">${media.map(m => `<div class="evidence-item" data-open="${esc(m.media_id)}"><img src="${mediaUrl(m.media_id)}" alt="" /><div class="ev-cap">${esc(m.title || '凭证')}</div></div>`).join('')}</div>` : `<div class="small muted">未上传凭证。${acts.can_appeal ? '申请异议时可补充凭证。' : ''}</div>`}
            </div>
          </div>
        </div>
      </div>`;

    root.querySelectorAll('[data-open]').forEach(el => el.onclick = () => window.open(mediaUrl(el.dataset.open), '_blank'));
    const appealBtn = root.querySelector('[data-act="appeal"]');
    if (appealBtn) appealBtn.onclick = openAppeal;
    const shipBtn = root.querySelector('[data-act="return-ship"]');
    if (shipBtn) shipBtn.onclick = async () => {
      try { await post(`/api/after-sales/${encodeURIComponent(asId)}/return-ship`); toast('已标记寄回，等待商家确认收货', 'ok'); load(); } catch (err) { toastError(err); }
    };
  }

  function openAppeal() {
    let evidence = [];
    openModal({
      title: '提出异议，申请平台复核',
      wide: true,
      body: `<div class="stack">
        <div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>复核由平台运营独立判断：改判同意退货时沿用原申请与金额、转回「待退货」，不会立即退款，也不会新增售后单；维持拒绝则售后单终结。</div></div>
        <div class="field"><label>异议理由</label><textarea class="textarea" id="ap-reason" placeholder="请说明不认可商家拒绝的理由（至少 2 个字）"></textarea></div>
        <div class="field"><label>补充凭证（选填）</label>
          <label class="btn btn-sm btn-soft" style="cursor:pointer;align-self:flex-start">${icon('upload', 14)} 上传图片<input type="file" id="ap-file" accept="image/*" multiple class="hidden" /></label>
          <div class="evidence-grid" id="ap-evidence"></div>
        </div>
        <div class="small" style="color:var(--danger)" id="ap-err"></div>
      </div>`,
      footer: `<button class="btn" data-modal-close>取消</button><button class="btn btn-amber" id="ap-submit">提交复核申请</button>`,
      onMount(el, close) {
        const evEl = el.querySelector('#ap-evidence');
        el.querySelector('#ap-file').onchange = async (e) => {
          for (const f of Array.from(e.target.files || []).slice(0, 5)) {
            try { const res = await uploadMedia(f, { purpose: 'after_sale', title: '异议补充凭证' }); evidence.push(res.media); } catch (err) { toastError(err); }
          }
          e.target.value = '';
          evEl.innerHTML = evidence.map(m => `<div class="evidence-item"><img src="${mediaUrl(m.media_id)}" alt="" /><div class="ev-cap">${esc(m.title || '')}</div></div>`).join('');
        };
        el.querySelector('#ap-submit').onclick = async () => {
          const reason = el.querySelector('#ap-reason').value.trim();
          const errEl = el.querySelector('#ap-err');
          if (reason.length < 2) { errEl.textContent = '请填写至少 2 个字的异议理由'; return; }
          const btn = el.querySelector('#ap-submit'); btn.disabled = true; btn.innerHTML = '<span class="spin"></span>提交中…';
          try {
            await post(`/api/after-sales/${encodeURIComponent(asId)}/appeal`, { reason, evidence_ids: evidence.map(m => m.media_id) });
            close(); toast('已提交平台复核', 'ok'); load();
          } catch (err) { errEl.textContent = err.message || '提交失败'; btn.disabled = false; btn.innerHTML = '提交复核申请'; }
        };
      },
    });
  }

  await load();
}
