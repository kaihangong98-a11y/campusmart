// 商家 · 子单交付页：核对取货凭证与清单版本，逐行确认交付；备货期间可缺货撤销
import { get, post } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, confirmDialog, openModal, reasonDialog, fmtDt, fmtDtSec } from '../../ui.js';

export async function mount(root, ctx) {
  const subId = ctx.params.id;
  let d = null;        // deliverable payload
  let order = null;    // 本店视角订单详情（用于展示本店退款/售后）
  let selected = new Set();
  let firstLoad = true;

  root.innerHTML = spinnerBlock('正在加载交付清单…');

  async function load(keepSelection = false) {
    try {
      d = await get(`/api/merchant/suborders/${encodeURIComponent(subId)}`);
      try { order = await get(`/api/orders/${encodeURIComponent(d.order_id)}`); } catch (_) { order = null; }
      if (!keepSelection || firstLoad) {
        selected = new Set((d.pending_lines || []).map(l => l.line_id));
        firstLoad = false;
      } else {
        const valid = new Set((d.pending_lines || []).map(l => l.line_id));
        selected = new Set([...selected].filter(id => valid.has(id)));
      }
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('无法打开子单', err.message || '', 'alert', `<a class="btn btn-primary" href="#/merchant/orders">返回订单列表</a>`)}</div>`;
    }
  }

  function render() {
    const pending = d.pending_lines || [];
    const cancelled = d.cancelled_lines || [];
    const delivered = d.delivered_lines || [];
    const isPending = d.fulfill_status === 'pending_delivery';
    const refunds = (order && order.refunds) || [];
    const afterSales = (order && order.after_sales) || [];
    const canDeliver = isPending && pending.length > 0;

    root.innerHTML = `
      <div class="crumb"><a href="#/merchant/orders">订单与交付</a> ${icon('arrow-right', 12)} <span class="mono">${esc(d.sub_id)}</span></div>
      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">交付清单</h2>
          ${stateBadge('sub', d.fulfill_status, d.fulfill_status_label)}
          <span class="dh-id">子单 ${esc(d.sub_id)} · 主单 ${esc(d.order_id)}</span>
          <span class="spacer"></span>
          <button class="btn btn-sm" id="sb-refresh">${icon('refresh', 14)} 刷新清单</button>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px">
          <span>${icon('users', 13)} 买家 ${esc(d.buyer_name || '—')}</span>
          <span>${d.delivery_mode === 'delivery' ? '送货到楼' : '校园自提'}${d.pickup_point ? ' · ' + esc(d.pickup_point) : ''}</span>
          <span>支付时间 ${esc(fmtDt(d.pay_time))}</span>
          ${d.delivered_at ? `<span>交付时间 ${esc(fmtDt(d.delivered_at))}</span>` : ''}
          <span class="mono">清单版本 v${esc(d.checklist_version)}</span>
        </div>
        <div class="amount-grid">
          <div class="amount-cell hl"><div class="ac-label">本店分摊实付</div><div class="ac-val">${money(d.paid_amount)}</div></div>
          <div class="amount-cell"><div class="ac-label">待交付</div><div class="ac-val">${pending.length} 行</div></div>
          <div class="amount-cell"><div class="ac-label">已交付</div><div class="ac-val">${delivered.length} 行</div></div>
          <div class="amount-cell"><div class="ac-label">已缺货撤销</div><div class="ac-val">${cancelled.length} 行</div></div>
        </div>
      </div>

      ${d.notice ? `<div style="margin-bottom:14px">${alertBox(`<b>清单变化提示：</b>${esc(d.notice)}`, cancelled.length ? 'warn' : 'info')}</div>` : ''}

      <div class="grid grid-side">
        <div class="stack">
          ${canDeliver ? `<div class="card">
            <div class="card-head"><h3>${icon('shield', 16)} 交付核对</h3><span class="ch-sub">交接前请核对买家出示的凭证与商品清单</span></div>
            <div class="card-body stack">
              ${d.pickup_code_required ? `<div class="field">
                <label>买家取货凭证码（6 位数字）</label>
                <div class="input-group" style="max-width:280px">
                  <input class="input mono" id="pickup-code" inputmode="numeric" maxlength="6" placeholder="请输入买家出示的 6 位凭证码" autocomplete="off" style="font-size:18px;letter-spacing:.2em;font-weight:700" />
                </div>
                <div class="hint" id="pickup-hint">凭证码错误或缺失时不能交付；请让买家打开订单详情出示凭证码。</div>
              </div>` : `<div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>该子单为「送货到楼」，交付时无需取货凭证码，但仍需核对清单并确认交付。</div></div>`}
              <div class="row">
                <button class="btn btn-primary btn-lg" id="btn-deliver" ${selected.size ? '' : 'disabled'}>${icon('check', 17)} 确认交付所选 ${selected.size} 行</button>
                <button class="btn" id="btn-select-all">全选 / 取消全选</button>
                <span class="small muted">交付后订单行变为「已交付」，买家会收到通知；重复核销不会增加交付数。</span>
              </div>
              <div id="deliver-msg"></div>
            </div>
          </div>` : ''}

          <div class="card">
            <div class="card-head"><h3>待交付订单行（${pending.length}）</h3><span class="ch-sub">勾选确认要交接的商品；缺货的行请撤销而不是交付</span></div>
            <div class="card-body" style="padding:0">
              ${pending.length ? pending.map(l => `
                <div class="line-row" style="align-items:center">
                  <input type="checkbox" class="cb" data-pick="${esc(l.line_id)}" ${selected.has(l.line_id) ? 'checked' : ''} style="margin-top:2px" aria-label="选择 ${esc(l.name)}" />
                  <div class="lr-main">
                    <div class="lr-name">${esc(l.name)}</div>
                    <div class="lr-meta">
                      <span>${esc(l.attrs_text || '默认规格')}</span><span>${money(l.unit_price)} × ${l.qty}</span>
                      <span class="mono small faint">${esc(l.line_id)}</span>
                    </div>
                    <div class="lr-meta" style="margin-top:5px">
                      ${stateBadge('line', l.fulfill_status, l.fulfill_status_label)}
                      ${l.after_sale_status ? badge('售后：' + (l.after_sale_status_label || l.after_sale_status), 'violet') : ''}
                    </div>
                  </div>
                  <div class="lr-side">
                    <div class="amt">${money(l.paid_amount)}</div>
                    <div class="small muted">行实付</div>
                    <div class="lr-actions" style="justify-content:flex-end">
                      <button class="btn btn-sm btn-danger-soft" data-cancel="${esc(l.line_id)}" data-name="${esc(l.name)}">${icon('alert', 13)} 缺货撤销</button>
                    </div>
                  </div>
                </div>`).join('') : `<div class="card-body">${d.fulfill_status === 'cancelled' ? alertBox('该子单的订单行已全部缺货撤销并退款，无可交付商品。', 'info') : `<div class="muted small">没有待交付的订单行。</div>`}</div>`}
            </div>
          </div>

          ${cancelled.length ? `<div class="card">
            <div class="card-head"><h3>已缺货撤销的订单行（${cancelled.length}）</h3><span class="ch-sub">已按行实付原路退款并回补库存，不可再交付</span></div>
            <div class="card-body" style="padding:0">
              ${cancelled.map(l => `<div class="line-row" style="align-items:center">
                <div class="lr-main">
                  <div class="lr-name">${esc(l.name)} <span class="muted small">${esc(l.attrs_text || '')} × ${l.qty}</span></div>
                  <div class="lr-meta"><span>${esc(fmtDt(l.cancelled_at))} 撤销</span><span>原因：${esc(l.cancel_reason || '—')}</span>${l.cancelled_by_name ? `<span>经办：${esc(l.cancelled_by_name)}</span>` : ''}</div>
                </div>
                <div class="lr-side"><div class="amt strike">${money(l.paid_amount)}</div><div class="small muted">已撤销 · 按实付退款</div></div>
              </div>`).join('')}
            </div>
          </div>` : ''}

          ${delivered.length ? `<div class="card">
            <div class="card-head"><h3>已交付订单行（${delivered.length}）</h3><span class="ch-sub">已交付的行不能按未发货状态缺货撤销</span></div>
            <div class="card-body" style="padding:0">
              ${delivered.map(l => `<div class="line-row" style="align-items:center">
                <div class="lr-main">
                  <div class="lr-name">${esc(l.name)} <span class="muted small">${esc(l.attrs_text || '')} × ${l.qty}</span></div>
                  <div class="lr-meta"><span>${esc(fmtDt(l.delivered_at))} 交付</span>${l.delivered_by_name ? `<span>经办：${esc(l.delivered_by_name)}</span>` : ''}<span class="mono small faint">${esc(l.line_id)}</span></div>
                  <div class="lr-meta" style="margin-top:5px">${stateBadge('line', l.fulfill_status, l.fulfill_status_label)} ${l.after_sale_status ? badge('售后：' + (l.after_sale_status_label || l.after_sale_status), 'violet') : ''}</div>
                </div>
                <div class="lr-side"><div class="amt">${money(l.paid_amount)}</div><div class="small muted">行实付</div></div>
              </div>`).join('')}
            </div>
          </div>` : ''}
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>本店退款记录</h3><span class="ch-sub">${refunds.length} 笔</span></div>
            <div class="card-body">
              ${refunds.length ? `<div class="stack" style="gap:10px">${refunds.map(r => `<div>
                <div class="row-between"><span class="strong">${money(r.amount)} ${stateBadge('refund', r.status, r.status_label)}</span><span class="small muted">${esc(fmtDt(r.created_at))}</span></div>
                <div class="small muted">${esc(r.kind_label || r.kind)} · ${esc(r.line_id)} · ${esc(r.note || r.reason || '')}</div>
                ${r.status === 'failed' ? `<div class="small" style="color:var(--danger)">退款失败，净额暂未冲减，可到 <a href="#/merchant/refunds?status=failed">退款记录</a> 重试</div>` : ''}
              </div>`).join('')}</div>` : `<div class="small muted">本店在该订单中暂无退款记录。</div>`}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>本店售后</h3><span class="ch-sub">${afterSales.length} 张</span></div>
            <div class="card-body">
              ${afterSales.length ? `<div class="stack" style="gap:8px">${afterSales.map(a => `<a class="promo-opt" href="#/merchant/after-sale/${esc(a.after_sale_id)}" style="text-decoration:none;color:inherit;align-items:center;padding:9px 11px">
                <div class="po-main"><div class="po-name" style="font-size:13px">${esc(a.reason || '售后申请')}</div><div class="po-desc">${money(a.refund_amount)} · ${esc(fmtDt(a.applied_at))}</div></div>
                ${stateBadge('as', a.status, a.status_label)}
              </a>`).join('')}</div>` : `<div class="small muted">买家尚未对本店订单行提交售后申请。</div>`}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>交付规则</h3></div>
            <div class="card-body small muted" style="line-height:1.75">
              · 核销须凭买家订单中的 6 位取货凭证码（自提）；凭证错误或缺失时不能交付。<br/>
              · 交付前如清单发生变化（某行已取消），旧页面提交会被拦截，需刷新确认剩余行后交付。<br/>
              · 缺货撤销会按该行实付金额原路退款并回补库存；已交付后再申请缺货撤销会被拒绝，需引导买家提交售后申请。
            </div>
          </div>
        </div>
      </div>`;

    bind();
  }

  function bind() {
    const refresh = root.querySelector('#sb-refresh');
    if (refresh) refresh.onclick = async () => { await load(false); toast('清单已刷新', 'ok', 1400); };

    root.querySelectorAll('[data-pick]').forEach(cb => cb.onchange = () => {
      if (cb.checked) selected.add(cb.dataset.pick); else selected.delete(cb.dataset.pick);
      const btn = root.querySelector('#btn-deliver');
      if (btn) { btn.disabled = selected.size === 0; btn.innerHTML = `${icon('check', 17)} 确认交付所选 ${selected.size} 行`; }
    });

    const selBtn = root.querySelector('#btn-select-all');
    if (selBtn) selBtn.onclick = () => {
      const ids = (d.pending_lines || []).map(l => l.line_id);
      if (selected.size === ids.length) selected.clear(); else selected = new Set(ids);
      root.querySelectorAll('[data-pick]').forEach(cb => { cb.checked = selected.has(cb.dataset.pick); });
      const btn = root.querySelector('#btn-deliver');
      if (btn) { btn.disabled = selected.size === 0; btn.innerHTML = `${icon('check', 17)} 确认交付所选 ${selected.size} 行`; }
    };

    root.querySelectorAll('[data-cancel]').forEach(btn => btn.onclick = () => doCancel(btn.dataset.cancel, btn.dataset.name));

    const deliverBtn = root.querySelector('#btn-deliver');
    if (deliverBtn) deliverBtn.onclick = () => doDeliver(deliverBtn);
  }

  async function doDeliver(btn) {
    const codeInput = root.querySelector('#pickup-code');
    const msg = root.querySelector('#deliver-msg');
    const pickupCode = codeInput ? codeInput.value.trim() : null;
    if (d.pickup_code_required && !/^\d{6}$/.test(pickupCode || '')) {
      if (msg) msg.innerHTML = alertBox('请输入买家出示的 6 位取货凭证码后再确认交付。', 'warn');
      if (codeInput) codeInput.focus();
      return;
    }
    const lineIds = [...selected];
    const ok = await confirmDialog({
      title: '确认交付',
      body: `将交付以下 <b>${lineIds.length}</b> 行商品给买家「${esc(d.buyer_name || '')}」，交付后不可撤销：<br/><span class="small muted">${(d.pending_lines || []).filter(l => selected.has(l.line_id)).map(l => esc(l.name) + ' ×' + l.qty).join('、')}</span>`,
      okText: '确认交付',
    });
    if (!ok) return;
    const old = btn.innerHTML;
    btn.disabled = true; btn.innerHTML = '<span class="spin"></span>交付处理中…';
    try {
      const res = await post(`/api/merchant/suborders/${encodeURIComponent(subId)}/deliver`, {
        line_ids: lineIds, pickup_code: pickupCode || undefined, checklist_version: d.checklist_version,
      });
      if (res.already) toast('该子单已完成交付，重复核销不会增加交付数', 'info', 3200);
      else toast('交付成功，已记录经办人与时间', 'ok');
      firstLoad = true;
      await load(false);
    } catch (err) {
      btn.disabled = false; btn.innerHTML = old;
      if (err.code === 'PICKUP_CODE_INVALID') {
        if (msg) msg.innerHTML = alertBox('取货凭证不符，无法交付；请核对买家订单中出示的 6 位取货凭证码。', 'danger');
        if (codeInput) { codeInput.select(); codeInput.focus(); }
      } else if (err.code === 'CHECKLIST_CHANGED' || err.code === 'LINE_CANCELLED' || err.code === 'LINE_STATE_CHANGED') {
        toast(err.message || '交付清单已变化，已为你刷新', 'warn', 4200);
        firstLoad = true;
        await load(false);
        const m = root.querySelector('#deliver-msg');
        if (m) m.innerHTML = alertBox('清单已更新（可能有订单行被取消或已交付），请核对最新清单后确认剩余项目。', 'warn');
      } else if (err.code === 'SUB_NOT_DELIVERABLE' || err.code === 'NOTHING_TO_DELIVER') {
        toast(err.message || '该子单无可交付商品', 'warn', 3600);
        await load(false);
      } else {
        if (msg) msg.innerHTML = alertBox(esc(err.message || '交付失败'), 'danger');
        toastError(err);
      }
    }
  }

  async function doCancel(lineId, name) {
    const res = await reasonDialog({
      title: '缺货撤销该订单行',
      desc: `订单行：<b>${esc(name)}</b>。撤销后将按该行实付金额原路退款、回补该规格库存；同一订单行只会产生一笔退款，重复操作不会重复退款；若商品已交付则不能撤销。`,
      label: '缺货原因',
      placeholder: '例如：盘点后发现该批次缺货（至少 2 个字）',
      okText: '确认缺货撤销',
      danger: true,
      extraHtml: `<label class="checkbox-row"><input type="checkbox" class="cb" id="rd-check" /> 模拟退款失败（用于演练失败处理与重试退款，净额暂不冲减）</label>`,
    });
    if (!res) return;
    try {
      const r = await post(`/api/merchant/lines/${encodeURIComponent(lineId)}/cancel`, { reason: res.value, simulate_refund_fail: res.checked });
      if (r.already) toast('该订单行此前已撤销，返回原退款结果，未产生第二笔退款', 'info', 3200);
      else if (res.checked) toast('缺货撤销成功；模拟退款失败，可到「退款记录」重试', 'warn', 4200);
      else toast(`缺货撤销成功，已退款 ${money(r.refund && r.refund.amount || 0)} 并回补库存`, 'ok', 3200);
      firstLoad = true;
      await load(false);
    } catch (err) {
      if (err.code === 'ALREADY_DELIVERED') {
        openModal({
          title: '该订单行已交付，不能缺货撤销',
          body: `<div class="stack">${alertBox('已交付的订单行不能再按未发货状态撤销，主单净额不变，也不会自动退款。', 'warn')}
            <div class="small muted">请引导买家在订单详情对应订单行提交「售后申请」，由商家审核、确认收货并验收后按原实付金额退款。</div></div>`,
          footer: `<button class="btn btn-primary" data-modal-close>我知道了</button>`,
        });
      } else if (err.code === 'LINE_STATE_CHANGED' || err.code === 'LINE_NOT_CANCELLABLE') {
        toast(err.message || '订单行状态已变化，请刷新后重试', 'warn', 3600);
        await load(false);
      } else toastError(err);
    }
  }

  await load();
}
