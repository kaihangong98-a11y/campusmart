// 买家 · 结算核价与提交支付：库存不足提示、优惠选择、按店分组、提交标识与核价指纹
import { get, post, patch, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, emptyBlock, spinnerBlock, alertBox, genSubmitId, openModal, fmtDt, stateBadge } from '../../ui.js';

const MODE_LABEL = { pickup: '校园自提', delivery: '送货到楼' };

export async function mount(root, ctx) {
  const only = ctx.query.only || '';
  const state = {
    only,
    onlyItems: null,
    promoId: null,
    delivery: {},
    quote: null,
    quoteError: null,
    submitId: genSubmitId(),
    submitting: false,
    lastOrderId: null,
    recovered: false,
  };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="crumb"><a href="#/buyer/cart">购物车</a> ${icon('arrow-right', 12)} <span>确认订单</span></div>
        <div class="page-title">确认订单</div>
        <div class="page-desc">提交前会按最新价格、库存与优惠重新核价；支付成功后生成待交付子单与取货凭证码。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/buyer/cart">${icon('arrow-left', 15)} 返回购物车</a></div>
    </div>
    <div id="co-root">${spinnerBlock('正在核价…')}</div>`;

  const rootEl = root.querySelector('#co-root');

  async function loadOnly() {
    if (!only) return null;
    const cart = await get('/api/cart');
    const it = (cart.items || []).find(i => i.sku_id === only);
    if (!it) throw new Error('购物车中没有该商品，可能已结算或被移除');
    return [{ sku_id: only, qty: it.qty }];
  }

  async function preview(showLoading = false) {
    if (showLoading) {
      const summary = rootEl.querySelector('#co-summary');
      if (summary) summary.style.opacity = '.55';
    }
    try {
      const body = { promo_id: state.promoId || null, delivery_choices: Object.keys(state.delivery).length ? state.delivery : null };
      if (state.only) body.items = state.onlyItems || (state.onlyItems = await loadOnly());
      const res = await post('/api/checkout/preview', body);
      state.quote = res.quote;
      state.quoteError = null;
      // 服务端未选择但默认交付方式回填到本地，便于下拉框展示
      const dc = state.quote.delivery_choices || {};
      Object.entries(dc).forEach(([sid, mode]) => { if (!state.delivery[sid]) state.delivery[sid] = mode; });
      // 若所选优惠不再可用（金额变化等），自动取消
      if (state.promoId && !(state.quote.available_promos || []).some(p => (p.promo_id || p._id) === state.promoId)) {
        state.promoId = state.quote.promo ? (state.quote.promo.promo_id || state.quote.promo._id) : null;
      }
      render();
    } catch (err) {
      state.quoteError = err;
      const summary = rootEl.querySelector('#co-summary');
      if (summary) summary.style.opacity = '1';
      renderError(err);
    }
  }

  function renderError(err) {
    rootEl.innerHTML = `<div class="card card-pad">${emptyBlock('核价失败', err.message || '请稍后重试', 'alert',
      `<div class="row" style="justify-content:center"><button class="btn btn-primary" id="co-retry">重新核价</button><a class="btn" href="#/buyer/cart">返回购物车</a></div>`)}</div>`;
    const b = rootEl.querySelector('#co-retry'); if (b) b.onclick = () => { rootEl.innerHTML = spinnerBlock('正在核价…'); preview(); };
  }

  function render() {
    const q = state.quote;
    const lines = q.lines || [];
    const issues = q.issues || [];
    if (!lines.length && !issues.length) {
      rootEl.innerHTML = `<div class="card card-pad">${emptyBlock('没有可结算的商品', '请先在购物车勾选要结算的商品', 'cart', `<a class="btn btn-primary" href="#/buyer/cart">返回购物车</a>`)}</div>`;
      return;
    }
    const blocking = issues.filter(i => i.blocking);
    const warnings = issues.filter(i => !i.blocking);
    const promos = q.available_promos || [];
    const promo = q.promo;
    const groups = q.groups || [];

    rootEl.innerHTML = `
      <div class="grid grid-side">
        <div class="stack">
          ${blocking.length ? alertBox(`<b>以下商品当前无法结算：</b><ul style="margin:6px 0 0;padding-left:18px">${blocking.map(i => `<li>${esc(i.message || i.code)}</li>`).join('')}</ul><div class="small" style="margin-top:6px">可取消勾选或删除这些商品后重新核价；仅核价不会创建订单、不会扣减库存。</div>`, 'danger') : ''}
          ${warnings.length ? alertBox(`<b>核价提示：</b><ul style="margin:6px 0 0;padding-left:18px">${warnings.map(i => `<li>${esc(i.message || i.code)}${i.available_qty !== undefined && i.requested_qty !== undefined ? `（希望购买 ${i.requested_qty} 件，当前可结算 ${i.available_qty} 件）` : ''}</li>`).join('')}</ul><div class="small" style="margin-top:6px">为不创建超卖订单，系统按当前可售数量计入本次结算；如不接受可返回购物车调整数量。</div>`, 'warn') : ''}

          <div>
            <div class="row-between" style="margin-bottom:10px"><h3 style="font-size:15px">商品清单（按店铺分组）</h3><span class="small muted">共 ${groups.length} 家店铺 · ${q.totals.qty} 件</span></div>
            ${groups.map(g => `
              <div class="checkout-store">
                <div class="co-store-head">
                  <span class="cs-name">${icon('store', 15)} ${esc(g.store_name)}</span>
                  <span class="tag">${esc(g.campus || '')}</span>
                  <span class="small muted">${esc(g.pickup_point || '')}</span>
                  <span class="spacer"></span>
                  <label class="small muted">交付方式</label>
                  <select class="select select-sm" data-delivery="${esc(g.store_id)}" style="width:auto">
                    ${(g.delivery_modes || g.available_modes || ['pickup']).map(m => `<option value="${esc(m)}" ${state.delivery[g.store_id] === m ? 'selected' : ''}>${MODE_LABEL[m] || esc(m)}</option>`).join('')}
                  </select>
                </div>
                ${g.lines.map(l => `
                  <div class="co-line">
                    <div class="cl-thumb">${l.image_media_id ? `<img src="${mediaUrl(l.image_media_id, { withToken: false })}" alt="" />` : icon('image', 20)}</div>
                    <div class="cl-main">
                      <div class="cl-name">${esc(l.name)} ${l.price_changed ? badge('价格已更新', 'warn') : ''} ${l.status === 'clamped' ? badge(`库存仅余 ${l.qty} 件`, 'warn') : ''}</div>
                      <div class="cl-meta">${esc(l.attrs_text || '默认规格')} · 单价 ${money(l.unit_price)} × ${l.qty} 件${l.requested_qty > l.qty ? `（原选 ${l.requested_qty} 件）` : ''}</div>
                      <div class="cl-meta">原价小计 ${money(l.original_amount)}${l.discount_share > 0 ? ` · 优惠分摊 <span style="color:#b03a2e">-${money(l.discount_share)}</span>` : ''}</div>
                    </div>
                    <div class="cl-amt"><div class="strong">${money(l.paid_amount)}</div><div class="small muted">实付</div></div>
                  </div>`).join('')}
                <div class="row-between" style="padding:10px 16px;background:var(--surface-2);font-size:12.5px;color:var(--muted)">
                  <span>本店小计：原价 ${money(g.subtotal_original)} − 优惠 ${money(g.subtotal_discount)}</span>
                  <span>本店实付 <b class="price" style="font-size:14px">${money(g.subtotal_paid)}</b></span>
                </div>
              </div>`).join('')}
          </div>

          <div class="card">
            <div class="card-head"><h3>${icon('tag', 16)} 优惠活动</h3><span class="ch-sub">优惠不会自动生效，需要你主动选择；每次只能选一项</span></div>
            <div class="card-body">
              <div class="promo-list">
                <div class="promo-opt ${!state.promoId ? 'active' : ''}" data-promo="">
                  <input type="radio" class="cb" name="promo" ${!state.promoId ? 'checked' : ''} />
                  <div class="po-main"><div class="po-name">不使用优惠</div><div class="po-desc">按原价结算${promos.length ? `，当前订单可使用 ${promos.length} 个优惠活动` : ''}</div></div>
                  <div class="po-amt" style="color:var(--muted)">-¥0.00</div>
                </div>
                ${promos.map(p => {
                  const pid = p.promo_id || p._id;
                  const active = state.promoId === pid || (promo && (promo.promo_id || promo._id) === pid && !state.promoId);
                  return `<div class="promo-opt ${state.promoId === pid ? 'active' : ''}" data-promo="${esc(pid)}">
                    <input type="radio" class="cb" name="promo" ${state.promoId === pid ? 'checked' : ''} />
                    <div class="po-main"><div class="po-name">${esc(p.name)}</div><div class="po-desc">满 ${money(p.threshold)} 减 ${money(p.reduce)}，优惠按各订单行原价占比分摊到分</div></div>
                    <div class="po-amt">-${money(p.reduce)}</div>
                  </div>`;
                }).join('')}
              </div>
              ${!promos.length ? `<div class="small muted" style="margin-top:8px">当前订单金额未达到任何优惠门槛，或活动不在有效期内。</div>` : ''}
            </div>
          </div>

          <div class="card">
            <div class="card-body row" style="gap:8px;color:var(--muted);font-size:12.5px">
              ${icon('shield', 15)} <span>核价结果生成于 ${esc(fmtDt(q.generated_at))}，指纹 <span class="mono">${esc((q.quote_hash || '').slice(0, 16))}…</span>。提交时如价格、库存或优惠发生变化，系统会拒绝并返回最新核价结果，原订单不会被创建。</span>
            </div>
          </div>
        </div>

        <div class="stack" id="co-summary" style="position:sticky;top:78px;transition:opacity .15s">
          <div class="card">
            <div class="card-head"><h3>金额明细</h3></div>
            <div class="card-body">
              <div class="summary-row"><span>商品原价合计</span><span class="sr-val">${money(q.totals.original)}</span></div>
              <div class="summary-row"><span>优惠减免${promo ? `（${esc(promo.name)}）` : ''}</span><span class="sr-val" style="color:#b03a2e">-${money(q.totals.discount)}</span></div>
              <div class="summary-row"><span>商品件数</span><span class="sr-val">${q.totals.qty} 件 / ${q.totals.line_count} 行</span></div>
              <div class="summary-row total"><span>应付金额</span><span class="sr-val">${money(q.totals.payable)}</span></div>
              <div style="margin-top:14px" class="stack" >
                <button class="btn btn-primary btn-lg btn-block" id="co-submit" ${state.submitting || blocking.length ? 'disabled' : ''}>${state.submitting ? '<span class="spin"></span>提交中…' : `${icon('check', 17)} 提交订单并支付`}</button>
                ${blocking.length ? `<div class="small" style="color:var(--danger)">存在无法结算的商品，请先返回购物车处理。</div>` : ''}
                <div class="small muted">提交后创建「待付款」订单，支付成功后才会扣减库存并生成取货凭证码。</div>
              </div>
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>分摊说明</h3></div>
            <div class="card-body small muted" style="line-height:1.7">
              优惠金额按每个订单行的原价占比分摊，先向下取整到分，余数归最后一行；三行各 10 元共减 1 元时分为 0.33 / 0.33 / 0.34 元。<br/>
              后续某一行缺货撤销或退货时，按该行「实付金额」原路退款，因此各行实付之和恒等于整单实收。
            </div>
          </div>
        </div>
      </div>`;

    // 交付方式
    rootEl.querySelectorAll('[data-delivery]').forEach(sel => sel.onchange = () => {
      state.delivery[sel.dataset.delivery] = sel.value;
      preview();
    });
    // 优惠选择
    rootEl.querySelectorAll('[data-promo]').forEach(el => el.onclick = () => {
      const pid = el.dataset.promo || null;
      if (pid === state.promoId) return;
      state.promoId = pid;
      preview();
    });
    const submitBtn = rootEl.querySelector('#co-submit');
    if (submitBtn) submitBtn.onclick = () => doSubmit(submitBtn);
  }

  async function doSubmit(btn) {
    if (state.submitting) return;
    state.submitting = true; btn.disabled = true; btn.innerHTML = '<span class="spin"></span>提交中…';
    const q = state.quote;
    const payload = {
      submit_id: state.submitId,
      items: (q.lines || []).map(l => ({ sku_id: l.sku_id, qty: l.qty })),
      quote_hash: q.quote_hash,
      promo_id: state.promoId || null,
      delivery_choices: state.delivery,
    };
    try {
      const res = await post('/api/orders/submit', payload);
      state.lastOrderId = res.order_id;
      state.submitting = false;
      if (res.idempotent) toast('该提交标识已处理，已找回原订单', 'info');
      openPayModal(res.order_id, res.order);
    } catch (err) {
      state.submitting = false;
      if (err.code === 'REQUOTE_REQUIRED' && err.data && err.data.quote) {
        state.quote = err.data.quote;
        toast('价格、库存或优惠已变化，已刷新为最新核价结果，请确认后重新提交', 'warn', 3800);
        render();
        return;
      }
      if (err.code === 'SUBMIT_ID_CONFLICT') {
        state.submitId = genSubmitId();
        toast('提交标识冲突，已生成新的提交标识，请重新提交', 'warn', 3200);
        render();
        return;
      }
      toastError(err);
      render();
    }
  }

  function openPayModal(orderId, order) {
    const payable = order ? order.paid_amount : (state.quote ? state.quote.totals.payable : 0);
    let closed = false;
    openModal({
      title: '收银台 · 模拟支付',
      dismissible: false,
      body: `<div class="stack">
        <div class="alert info"><span class="a-ico">${icon('info', 16)}</span><div>订单 <span class="mono">${esc(orderId)}</span> 已创建，等待支付。课程环境使用模拟支付网关：只有支付成功才扣减库存，失败不会产生扣款。</div></div>
        <div style="text-align:center;padding:8px 0 4px"><div class="muted small">应付金额</div><div class="price-lg" style="font-size:34px">${money(payable)}</div></div>
        <div id="pay-msg"></div>
        <div class="small muted">支付成功后，各店铺会生成「待交付」子单与 6 位取货凭证码；若商品售罄，将整笔失败并关闭订单，不留下部分扣减。</div>
      </div>`,
      footer: `<button class="btn" id="pay-later">稍后支付</button><button class="btn btn-danger-soft" id="pay-fail">模拟支付失败</button><button class="btn btn-primary" id="pay-ok">${icon('check', 16)} 模拟支付成功</button>`,
      onMount(el, close) {
        const msg = el.querySelector('#pay-msg');
        const okBtn = el.querySelector('#pay-ok');
        const failBtn = el.querySelector('#pay-fail');
        const laterBtn = el.querySelector('#pay-later');
        laterBtn.onclick = () => { close(); location.hash = `#/buyer/order/${orderId}`; };
        const doPay = async (mode) => {
          okBtn.disabled = true; failBtn.disabled = true;
          const html = okBtn.innerHTML;
          okBtn.innerHTML = '<span class="spin"></span>支付处理中…';
          try {
            await patch(`/api/orders/${orderId}/pay`, { simulate_pay: mode });
            msg.innerHTML = alertBox('支付成功！正在跳转订单详情…', 'ok');
            toast('支付成功', 'ok');
            close();
            location.hash = `#/buyer/order/${orderId}`;
          } catch (err) {
            okBtn.disabled = false; failBtn.disabled = false; okBtn.innerHTML = html;
            if (err.code === 'PAYMENT_FAILED') {
              msg.innerHTML = alertBox('模拟支付失败：网关拒绝，未产生扣款，库存未变动，订单仍为待付款，可重新发起支付。', 'warn');
            } else if (err.code === 'STOCK_UNAVAILABLE') {
              const fails = (err.data && err.data.failures) || [];
              msg.innerHTML = alertBox(`支付失败：部分商品可售量不足，整笔订单已关闭且未扣减任何库存。<ul style="margin:6px 0 0;padding-left:18px">${fails.map(f => `<li>${esc(f.message || f.sku_id || JSON.stringify(f))}</li>`).join('')}</ul>`, 'danger');
              failBtn.classList.add('hidden');
              laterBtn.textContent = '查看订单';
              laterBtn.onclick = () => { close(); location.hash = `#/buyer/order/${orderId}`; };
            } else {
              msg.innerHTML = alertBox(esc(err.message || '支付失败'), 'danger');
            }
          }
        };
        okBtn.onclick = () => doPay('success');
        failBtn.onclick = () => doPay('fail');
      },
    });
  }

  // 首次载入：带回执找回（同一提交标识在本页内重复进入时不重复创建）
  await preview();
}
