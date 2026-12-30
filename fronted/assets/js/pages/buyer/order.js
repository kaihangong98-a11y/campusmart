// 买家 · 订单详情：取货凭证码、售后申请、退款记录、开箱记录与全流程时间线
import { get, post, patch, uploadMedia, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, emptyBlock, spinnerBlock, alertBox, openModal, confirmDialog, fmtDt, fmtDtSec, mediaUrl as mUrl } from '../../ui.js';

const ACTION_LABELS = {
  submit: '提交订单', pay_success: '支付成功', pay_failed: '支付失败', close: '关闭订单', confirm: '确认收货',
  deliver: '商家交付', cancel_out_of_stock: '商家缺货撤销', refund_applied: '退款记录更新', refund_success: '退款成功', refund_failed: '退款失败',
  after_sale_apply: '提交售后申请', after_sale_review: '商家审核售后', after_sale_receive: '商家确认收到退货', after_sale_refund: '售后退款',
  after_sale_appeal: '买家提出异议', ops_review: '平台复核争议', upsert: '保存商品', price_change: '调整价格', stock_change: '调整库存',
  buyer_return_shipped: '买家已寄回商品', stocktake_start: '开始盘点', stocktake_confirm: '确认盘点', retry_refund: '重试退款',
};

export async function mount(root, ctx) {
  const orderId = ctx.params.id;
  let detail = null;
  let orderMedia = [];

  root.innerHTML = spinnerBlock('正在加载订单…');

  async function load() {
    try {
      detail = await get(`/api/orders/${encodeURIComponent(orderId)}`);
      try { orderMedia = (await get(`/api/orders/${encodeURIComponent(orderId)}/media`)).items || []; } catch (_) { orderMedia = []; }
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('无法查看该订单', err.message || '', 'alert', `<a class="btn btn-primary" href="#/buyer/orders">返回我的订单</a>`)}</div>`;
    }
  }

  function lineCanApply(line) {
    return (line.fulfill_status === 'delivered' || line.fulfill_status === 'completed') && !line.after_sale_id && !line.after_sale_status;
  }

  function render() {
    const o = detail;
    const acts = o.actions || {};
    root.innerHTML = `
      <div class="crumb"><a href="#/buyer/orders">我的订单</a> ${icon('arrow-right', 12)} <span class="mono">${esc(o.order_id)}</span></div>
      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">订单详情</h2>
          ${stateBadge('order', o.status, o.status_label)}
          ${stateBadge('pay', o.pay_status, o.pay_status_label)}
          <span class="dh-id">${esc(o.order_id)}</span>
          <span class="spacer"></span>
          ${acts.can_pay ? `<button class="btn btn-primary" data-act="pay">${icon('wallet', 15)} 立即支付 ${money(o.paid_amount)}</button>` : ''}
          ${acts.can_close ? `<button class="btn" data-act="close">关闭订单</button>` : ''}
          ${acts.can_confirm ? `<button class="btn btn-soft" data-act="confirm">${icon('check', 15)} 确认收货</button>` : ''}
          <button class="btn btn-ghost" data-act="reload" title="刷新订单">${icon('refresh', 15)} 刷新</button>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px">
          <span>下单时间 ${esc(fmtDt(o.created_at))}</span>
          ${o.pay_time ? `<span>支付时间 ${esc(fmtDt(o.pay_time))}（业务日 ${esc(o.pay_date || '—')}）</span>` : ''}
          ${o.promo ? `<span>${icon('tag', 12)} ${esc(o.promo.name || '优惠')}</span>` : '<span>未使用优惠</span>'}
          <span>${esc(o.line_count || 0)} 个订单行</span>
        </div>
        ${o.status === 'pending_payment' && o.last_pay_error ? `<div style="margin-top:12px">${alertBox(`上次支付未成功：${esc(o.last_pay_error)}。订单仍为待付款，可重新支付或关闭订单。`, 'warn')}</div>` : ''}
        ${o.status === 'closed' ? `<div style="margin-top:12px">${alertBox(`订单已关闭：${esc(o.close_reason_detail || o.close_reason_label || '—')}。未产生扣款与退款，库存未扣减。`, 'info')}</div>` : ''}
        <div class="amount-grid">
          <div class="amount-cell"><div class="ac-label">商品原价</div><div class="ac-val">${money(o.total_original)}</div></div>
          <div class="amount-cell disc"><div class="ac-label">优惠减免</div><div class="ac-val">-${money(o.discount_total)}</div></div>
          <div class="amount-cell"><div class="ac-label">实付金额</div><div class="ac-val">${money(o.paid_amount)}</div></div>
          <div class="amount-cell"><div class="ac-label">已退款</div><div class="ac-val" style="color:var(--ok)">${money(o.refunded_total)}</div></div>
          <div class="amount-cell hl"><div class="ac-label">当前净额（实付 − 已退）</div><div class="ac-val">${money(o.net_amount)}</div></div>
        </div>
      </div>

      <div class="grid grid-side">
        <div class="stack">
          <div>
            <div class="row-between" style="margin-bottom:10px"><h3 style="font-size:15px">子单与订单行（按店铺）</h3><span class="small muted">各店独立履约：交付、缺货撤销互不影响</span></div>
            ${(o.sub_orders || []).map(sub => subCard(sub)).join('')}
          </div>

          <div class="card">
            <div class="card-head"><h3>${icon('refund', 16)} 退款记录</h3><span class="ch-sub">同一订单行至多一条退款；失败退款不冲减净额</span></div>
            <div class="card-body" style="padding:0">
              ${(o.refunds || []).length ? `<div class="table-wrap"><table class="tbl">
                <thead><tr><th>退款单号</th><th>订单行</th><th>类型</th><th class="num">金额</th><th>状态</th><th>业务日期</th><th>说明</th></tr></thead>
                <tbody>${o.refunds.map(r => {
                  const ln = findLine(r.line_id);
                  return `<tr><td class="mono">${esc(r.refund_id)}</td><td>${esc(ln ? ln.name : r.line_id)}</td><td>${esc(r.kind_label || r.kind || '—')}</td><td class="num strong">${money(r.amount)}</td><td>${stateBadge('refund', r.status, r.status_label)}</td><td>${esc(r.biz_date || '—')}</td><td class="small muted">${esc(r.note || r.reason || '—')}</td></tr>`;
                }).join('')}</tbody></table></div>` : `<div class="card-body muted small">暂无退款记录。缺货撤销或退货退款完成后会在这里显示明细。</div>`}
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>${icon('chat', 16)} 售后申请</h3><span class="ch-sub">已交付的订单行可申请退货退款</span></div>
            <div class="card-body">
              ${(o.after_sales || []).length ? `<div class="stack" style="gap:8px">${o.after_sales.map(a => `
                <a class="promo-opt" href="#/buyer/after-sale/${esc(a.after_sale_id)}" style="text-decoration:none;color:inherit;align-items:center">
                  <div class="po-main">
                    <div class="po-name">${esc(a.line_snapshot && a.line_snapshot.name || '订单行')} <span class="small muted">${esc(a.reason || '')}</span></div>
                    <div class="po-desc">申请于 ${esc(fmtDt(a.applied_at || a.created_at))}${a.reject_reason ? ` · 拒绝原因：${esc(a.reject_reason)}` : ''}${a.conclusion ? ` · ${esc(a.conclusion)}` : ''}</div>
                  </div>
                  ${stateBadge('as', a.status, a.status_label)}
                  <span class="btn btn-sm btn-soft">查看进度</span>
                </a>`).join('')}</div>` : `<div class="muted small">暂无售后申请。商品交付后如有质量问题或不喜欢，可在对应订单行点击「申请售后」。</div>`}
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>${icon('image', 16)} 开箱记录</h3><span class="ch-sub">仅本人与平台运营可见，商家和其他买家无权查看</span>
              <div class="ch-right"><label class="btn btn-sm btn-soft" style="cursor:pointer">${icon('upload', 14)} 上传开箱记录<input type="file" id="unbox-file" accept="image/*,video/*" class="hidden" /></label></div>
            </div>
            <div class="card-body">
              ${orderMedia.length ? `<div class="evidence-grid">${orderMedia.map(m => `<div class="evidence-item" data-open="${esc(m.media_id)}"><img src="${mediaUrl(m.media_id)}" alt="${esc(m.title || '开箱记录')}" /><div class="ev-cap">${esc(m.title || '开箱记录')} · ${esc(fmtDt(m.created_at))}</div></div>`).join('')}</div>` : `<div class="muted small">还没有开箱记录。收到商品后可拍照或录像上传，作为售后凭证的一部分。</div>`}
            </div>
          </div>
        </div>

        <div class="stack">
          ${(o.timeline || []).length ? `<div class="card">
            <div class="card-head"><h3>${icon('clock', 16)} 处理时间线</h3><span class="ch-sub">${o.timeline.length} 条</span></div>
            <div class="card-body"><ul class="timeline">
              ${[...o.timeline].reverse().map(t => `<li>
                <div class="tl-title">${esc(ACTION_LABELS[t.action] || t.action)} ${t.to_status && t.to_status !== t.from_status ? `<span class="tag">${esc(statusLabelOf(t.obj_type, t.to_status))}</span>` : ''}</div>
                <div class="tl-meta">${esc(fmtDtSec(t.at))} · ${esc(t.operator_name || '系统')}${t.role ? '（' + roleName(t.role) + '）' : ''}</div>
                ${t.reason ? `<div class="tl-reason">${esc(t.reason)}</div>` : ''}
              </li>`).join('')}
            </ul></div>
          </div>` : ''}
          <div class="card">
            <div class="card-head"><h3>本单说明</h3></div>
            <div class="card-body small muted" style="line-height:1.75">
              <p>· 取货凭证码仅支付成功后生成，请到店出示；商家核销后子单变为已交付。</p>
              <p>· 商家备货期间若缺货撤销某行，会按该行实付金额原路退回并回补库存，主单净额相应减少。</p>
              <p>· 已交付的订单行不能再按缺货撤销，如有问题请提交售后申请；商家拒绝后可申请平台复核。</p>
            </div>
          </div>
        </div>
      </div>`;

    // 事件
    root.querySelectorAll('[data-act]').forEach(b => b.onclick = () => handleAct(b.dataset.act, b));
    root.querySelectorAll('[data-apply]').forEach(b => b.onclick = () => openApplyModal(b.dataset.apply, b.dataset.name || ''));
    root.querySelectorAll('[data-open]').forEach(el => el.onclick = () => window.open(mUrl(el.dataset.open), '_blank'));
    const file = root.querySelector('#unbox-file');
    if (file) file.onchange = async () => {
      const f = file.files && file.files[0];
      if (!f) return;
      try {
        const res = await uploadMedia(f, { purpose: 'unboxing', title: '开箱记录', ownerId: orderId });
        toast('开箱记录已上传', 'ok');
        await load();
        void res;
      } catch (err) { toastError(err); }
      file.value = '';
    };
  }

  function roleName(r) { return { buyer: '买家', merchant: '商家', ops: '平台运营' }[r] || r; }
  function statusLabelOf(objType, st) {
    const maps = {
      order: { pending_payment: '待付款', paid: '已付款', partially_refunded: '部分退款', refunded: '已退款', closed: '已关闭' },
      order_line: { pending_delivery: '待交付', delivered: '已交付', cancelled: '已取消', completed: '已完成' },
      sub_order: { pending_delivery: '待交付', delivered: '已交付', cancelled: '已取消' },
      after_sale: { pending_review: '待审核', approved: '待退货', received: '已收货', reviewing: '复核中', refunded: '已退款', rejected: '已拒绝', rejected_final: '维持拒绝' },
      refund: { success: '成功', failed: '失败' },
    };
    return (maps[objType] && maps[objType][st]) || st || '';
  }
  function findLine(lineId) {
    for (const s of detail.sub_orders || []) for (const l of s.lines || []) if (l.line_id === lineId) return l;
    return null;
  }

  function subCard(sub) {
    return `<div class="sub-card">
      <div class="sub-head">
        <div class="sh-store">${icon('store', 16)} ${esc(sub.store_name)} ${stateBadge('sub', sub.fulfill_status, sub.fulfill_status_label)}</div>
        <span class="tag">${sub.delivery_mode === 'delivery' ? '送货到楼' : '校园自提'}</span>
        ${sub.pickup_point ? `<span class="small muted">${esc(sub.pickup_point)}</span>` : ''}
        <div class="sh-right">
          <span class="small muted">本店实付</span><b class="price">${money(sub.paid_amount)}</b>
        </div>
      </div>
      ${sub.pickup_code && sub.fulfill_status === 'pending_delivery' ? `
        <div class="pickup-box">
          <span class="badge warn">自提取货凭证</span>
          <span class="pb-code">${esc(sub.pickup_code)}</span>
          <span class="pb-label">到「${esc(sub.pickup_point || sub.store_name)}」出示给店员核销；未交付前请勿向他人泄露。</span>
        </div>` : ''}
      <div class="sub-body">
        ${(sub.lines || []).map(l => `
          <div class="line-row">
            <div class="lr-thumb">${l.image_media_id ? `<img src="${mediaUrl(l.image_media_id, { withToken: false })}" alt="" />` : icon('image', 20)}</div>
            <div class="lr-main">
              <div class="lr-name">${esc(l.name)}</div>
              <div class="lr-meta">
                <span>${esc(l.attrs_text || '默认规格')}</span>
                <span>${money(l.unit_price)} × ${l.qty}</span>
                ${l.discount_share > 0 ? `<span style="color:var(--ok)">优惠 -${money(l.discount_share)}</span>` : ''}
                <span class="mono small faint">${esc(l.line_id)}</span>
              </div>
              <div class="lr-meta" style="margin-top:5px">
                ${stateBadge('line', l.fulfill_status, l.fulfill_status_label)}
                ${l.after_sale_status ? `<a href="#/buyer/after-sale/${esc(l.after_sale_id)}" class="badge violet">售后：${esc(l.after_sale_status_label || l.after_sale_status)}</a>` : ''}
                ${l.cancelled_at ? `<span class="small muted">${esc(fmtDt(l.cancelled_at))} 缺货撤销：${esc(l.cancel_reason || '')}</span>` : ''}
                ${l.delivered_at ? `<span class="small muted">${esc(fmtDt(l.delivered_at))} 由 ${esc(l.delivered_by_name || '店员')} 交付</span>` : ''}
              </div>
              <div class="lr-actions">
                ${lineCanApply(l) ? `<button class="btn btn-sm btn-soft" data-apply="${esc(l.line_id)}" data-name="${esc(l.name)}">${icon('chat', 13)} 申请售后</button>` : ''}
                ${l.after_sale_id ? `<a class="btn btn-sm" href="#/buyer/after-sale/${esc(l.after_sale_id)}">查看售后进度</a>` : ''}
              </div>
            </div>
            <div class="lr-side">
              <div class="amt">${money(l.paid_amount)}</div>
              <div class="small muted">行实付（原价 ${money(l.original_amount)}）</div>
              ${l.refunded_amount > 0 ? `<div class="small" style="color:var(--ok);margin-top:2px">已退 ${money(l.refunded_amount)}</div>` : ''}
            </div>
          </div>`).join('')}
        ${(sub.deliveries || []).length ? `<div style="padding:10px 16px;background:var(--surface-2);border-top:1px solid var(--line)" class="small muted">
          ${icon('clipboard', 13)} 交付记录：${sub.deliveries.map(d => `${esc(fmtDt(d.at))} · ${esc(d.operator_name || '')} · ${d.mode === 'pickup' ? '自提核销' : '送货到楼'}`).join('；')}
        </div>` : ''}
      </div>
    </div>`;
  }

  async function handleAct(act, btn) {
    if (act === 'reload') { await load(); toast('已刷新订单', 'ok', 1400); return; }
    if (act === 'pay') { openPayModal(); return; }
    if (act === 'close') {
      const ok = await confirmDialog({ title: '关闭订单', body: `关闭后订单不可恢复，不产生退款，也不会改变库存。<br/>订单号：<span class="mono">${esc(orderId)}</span>`, okText: '确认关闭', danger: true });
      if (!ok) return;
      try { await post(`/api/orders/${encodeURIComponent(orderId)}/close`); toast('订单已关闭', 'ok'); load(); } catch (err) { toastError(err); }
      return;
    }
    if (act === 'confirm') {
      try { await post(`/api/orders/${encodeURIComponent(orderId)}/confirm`); toast('已确认收货', 'ok'); load(); } catch (err) { toastError(err); }
    }
  }

  function openPayModal() {
    openModal({
      title: '收银台 · 模拟支付',
      dismissible: false,
      body: `<div class="stack">
        <div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>订单 <span class="mono">${esc(orderId)}</span> 应付 <b>${money(detail.paid_amount)}</b>。仅支付成功才扣减库存；若商品已售罄则整笔失败并关闭订单。</div></div>
        <div id="pay-msg"></div>
      </div>`,
      footer: `<button class="btn" id="pay-later">稍后支付</button><button class="btn btn-danger-soft" id="pay-fail">模拟支付失败</button><button class="btn btn-primary" id="pay-ok">${icon('check', 16)} 模拟支付成功</button>`,
      onMount(el, close) {
        const msg = el.querySelector('#pay-msg');
        const okBtn = el.querySelector('#pay-ok'); const failBtn = el.querySelector('#pay-fail'); const laterBtn = el.querySelector('#pay-later');
        laterBtn.onclick = () => close();
        const doPay = async (mode) => {
          okBtn.disabled = true; failBtn.disabled = true;
          const html = okBtn.innerHTML; okBtn.innerHTML = '<span class="spin"></span>支付处理中…';
          try {
            const res = await patch(`/api/orders/${encodeURIComponent(orderId)}/pay`, { simulate_pay: mode });
            toast(res.idempotent ? '订单已支付过，返回原结果' : '支付成功', 'ok');
            close(); await load();
          } catch (err) {
            okBtn.disabled = false; failBtn.disabled = false; okBtn.innerHTML = html;
            if (err.code === 'PAYMENT_FAILED') { msg.innerHTML = alertBox('模拟支付失败：未产生扣款，库存未变动，订单仍为待付款，可重新支付。', 'warn'); await load2(); }
            else if (err.code === 'STOCK_UNAVAILABLE') {
              msg.innerHTML = alertBox('商品可售量不足，整笔支付失败并关闭订单：未扣款，也未扣减任何一行库存。', 'danger');
              failBtn.classList.add('hidden');
              await load2();
            } else { msg.innerHTML = alertBox(esc(err.message || '支付失败'), 'danger'); }
          }
        };
        okBtn.onclick = () => doPay('success');
        failBtn.onclick = () => doPay('fail');
      },
    });
  }
  async function load2() { try { detail = await get(`/api/orders/${encodeURIComponent(orderId)}`); } catch (_) { /* ignore */ } }

  function openApplyModal(lineId, name) {
    let evidence = [];
    openModal({
      title: '申请退货售后',
      wide: true,
      body: `<div class="stack">
        <div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>订单行：<b>${esc(name)}</b>。提交后由商家审核；审核同意后请将商品退回，商家确认收货并验收后按该行实付金额退款。破损退回不增加可售库存。</div></div>
        <div class="field"><label>申请原因</label><textarea class="textarea" id="as-reason" placeholder="请描述问题，例如：灯罩有划痕，申请退货（至少 2 个字）"></textarea></div>
        <div class="field"><label>凭证图片（选填，最多 6 张）</label>
          <div class="row" style="gap:8px;align-items:center">
            <label class="btn btn-sm btn-soft" style="cursor:pointer">${icon('upload', 14)} 上传凭证<input type="file" id="as-file" accept="image/*" multiple class="hidden" /></label>
            <span class="small muted">仅本人、涉事店铺与平台运营可见</span>
          </div>
          <div class="evidence-grid" id="as-evidence" style="margin-top:8px"></div>
        </div>
        <div class="small" style="color:var(--danger)" id="as-err"></div>
      </div>`,
      footer: `<button class="btn" data-modal-close>取消</button><button class="btn btn-primary" id="as-submit">提交申请</button>`,
      onMount(el, close) {
        const evEl = el.querySelector('#as-evidence');
        const paintEv = () => {
          evEl.innerHTML = evidence.map(m => `<div class="evidence-item"><img src="${mediaUrl(m.media_id)}" alt="" /><div class="ev-cap">${esc(m.title || '凭证')}</div></div>`).join('');
        };
        el.querySelector('#as-file').onchange = async (e) => {
          const files = Array.from(e.target.files || []).slice(0, 6 - evidence.length);
          for (const f of files) {
            try {
              const res = await uploadMedia(f, { purpose: 'after_sale', title: f.name.replace(/\.[^.]+$/, '') });
              evidence.push(res.media);
            } catch (err) { toastError(err); }
          }
          e.target.value = '';
          paintEv();
        };
        el.querySelector('#as-submit').onclick = async () => {
          const reason = el.querySelector('#as-reason').value.trim();
          const errEl = el.querySelector('#as-err');
          if (reason.length < 2) { errEl.textContent = '请填写至少 2 个字的申请原因'; return; }
          const btn = el.querySelector('#as-submit');
          btn.disabled = true; btn.innerHTML = '<span class="spin"></span>提交中…';
          try {
            const res = await post('/api/after-sales/apply', { line_id: lineId, reason, evidence_ids: evidence.map(m => m.media_id) });
            close();
            toast(res.already ? '该订单行已有进行中的售后申请，已为你打开' : '售后申请已提交，等待商家审核', 'ok');
            location.hash = `#/buyer/after-sale/${res.after_sale_id}`;
          } catch (err) {
            errEl.textContent = err.message || '提交失败';
            btn.disabled = false; btn.innerHTML = '提交申请';
          }
        };
      },
    });
  }

  await load();
}
