// 平台运营 · 总览：业务规模、金额、店铺状态、最近订单、演示场景与业务时钟
import { get, post } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, reasonDialog, confirmDialog, openModal, fmtDt, fmtDate } from '../../ui.js';

const SCENARIOS = [
  { v: 's6', label: 'S6 跨日退款与交付冲突', desc: '生成 60 元教材 + 40 元耳机（各 1 件），满 100 减 10' },
  { v: 'at03', label: 'AT03 优惠分摊 0.33/0.33/0.34', desc: '生成三件 10 元文具，满 30 减 1' },
  { v: 'at01', label: 'AT01 改价与历史快照', desc: '生成蓝/黑两色中性笔各 30 元' },
  { v: 'at07', label: 'AT07 整行退货', desc: '生成 27 元护眼台灯' },
  { v: 'at10', label: 'AT10 库存盘点', desc: '生成 50 元保温杯，初始库存 5 件' },
];

export async function mount(root, ctx) {
  root.innerHTML = spinnerBlock();
  let d;
  let tick = null;
  function stopTick() { if (tick) { clearInterval(tick); tick = null; } }
  function startTick() {
    stopTick();
    const clock = d && d.clock;
    if (!clock) return;
    const fixed = clock.mode === 'fixed';
    const baseBiz = new Date(clock.now).getTime();
    const baseSrv = new Date(clock.server_now || clock.now).getTime();
    const t0 = Date.now();
    const elBiz = root.querySelector('#ov-clock-now');
    const elSrv = root.querySelector('#ov-clock-srv');
    if (!elBiz) return;
    tick = setInterval(() => {
      if (!elBiz.isConnected) { stopTick(); return; }
      const elapsed = Date.now() - t0;
      elBiz.textContent = fmtDt(new Date(fixed ? baseBiz : baseBiz + elapsed).toISOString());
      if (elSrv && elSrv.isConnected) elSrv.textContent = fmtDt(new Date(baseSrv + elapsed).toISOString());
    }, 1000);
  }
  async function load() {
    stopTick();
    try { d = await get('/api/ops/overview'); render(); }
    catch (err) { root.innerHTML = `<div class="card card-pad">${emptyBlock('总览加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="ov-retry">重新加载</button>`)}</div>`; const b = root.querySelector('#ov-retry'); if (b) b.onclick = load; }
  }

  function render() {
    const c = d.counts || {};
    const a = d.amounts || {};
    const clock = d.clock || {};
    const virtual = clock.mode && clock.mode !== 'real';
    root.innerHTML = `
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">平台总览</div>
          <div class="page-desc">只读视图：核对交易规模、实收/退款/净额、店铺营业状态与待处理事项；运营不代买卖双方操作订单。</div>
        </div>
        <div class="page-actions">
          <button class="btn" id="ov-refresh">${icon('refresh', 15)} 刷新</button>
          <a class="btn btn-primary" href="#/ops/reconcile">${icon('wallet', 15)} 分店对账</a>
        </div>
      </div>

      ${virtual ? `<div style="margin-bottom:16px">${alertBox(`业务时钟当前为模拟模式（${clock.mode === 'fixed' ? '固定时间 ' + esc(fmtDt(clock.fixed_at)) : '偏移 ' + esc(clock.offset_seconds) + ' 秒'}），新产生的订单、退款与交付将按模拟时间记录。 <a href="#/ops/clock">前往业务时钟</a>`, 'violet')}</div>` : ''}

      <div class="grid grid-4" style="margin-bottom:16px">
        <div class="stat-card"><div class="st-label">订单总数 / 已支付</div><div class="st-value">${c.orders_total ?? 0} <span class="muted" style="font-size:14px;font-weight:500">/ ${c.orders_paid ?? 0}</span></div><div class="st-sub">${Object.entries(c.orders_by_batch || {}).map(([k, v]) => `${esc(k)} ${v}`).join(' · ')}</div><div class="st-ico">${icon('receipt', 18)}</div></div>
        <div class="stat-card ok"><div class="st-label">实收合计</div><div class="st-value" style="color:var(--ok)">${money(a.paid_total)}</div><div class="st-sub">成功退款 ${money(a.refunded_total)} · 共 ${c.refunds_success ?? 0} 笔</div><div class="st-ico">${icon('wallet', 18)}</div></div>
        <div class="stat-card hl"><div class="st-label">平台净额（实收 − 已退）</div><div class="st-value" style="color:var(--brand-600)">${money(a.net_total)}</div><div class="st-sub">净额随成功退款实时重算</div><div class="st-ico">${icon('chart', 18)}</div></div>
        <div class="stat-card accent"><div class="st-label">待处理事项</div><div class="st-value">${c.pending_suborders ?? 0} <span class="muted" style="font-size:13px;font-weight:500">待交付子单</span></div><div class="st-sub">待处理售后 ${c.open_after_sales ?? 0} · 待复核争议 ${c.disputes_reviewing ?? 0}</div><div class="st-ico">${icon('clipboard', 18)}</div></div>
      </div>

      <div class="grid grid-side">
        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>${icon('store', 16)} 店铺概览</h3><span class="ch-sub">${c.stores_open ?? 0}/${c.stores ?? 0} 家营业中</span>
              <div class="ch-right"><a class="btn btn-sm btn-soft" href="#/ops/stores">管理店铺状态 ${icon('arrow-right', 13)}</a></div>
            </div>
            <div class="table-wrap"><table class="tbl">
              <thead><tr><th>店铺</th><th>校区</th><th>营业状态</th><th class="num">规格数</th><th class="num">待交付</th><th class="num">处理中售后</th><th></th></tr></thead>
              <tbody>${(d.stores || []).map(s => `<tr>
                <td><div class="strong">${esc(s.name)}</div><div class="small muted">${esc(s.store_id)} · ${esc(s.description || '')}</div></td>
                <td>${esc(s.campus || '')}</td>
                <td>${stateBadge('store', s.status, s.status_label)}${s.status_reason ? `<div class="small muted">${esc(s.status_reason)}</div>` : ''}</td>
                <td class="num">${s.sku_count}</td>
                <td class="num">${s.pending_suborders}</td>
                <td class="num">${s.open_after_sales}</td>
                <td class="right"><button class="btn btn-sm ${s.status === 'open' ? 'btn-danger-soft' : 'btn-primary'}" data-store="${esc(s.store_id)}" data-name="${esc(s.name)}" data-st="${s.status}">${s.status === 'open' ? '暂停营业' : '恢复营业'}</button></td>
              </tr>`).join('')}</tbody>
            </table></div>
          </div>

          <div class="card">
            <div class="card-head"><h3>${icon('receipt', 16)} 最近订单</h3><span class="ch-sub">点击订单可查看行级分摊与退款追溯</span></div>
            <div class="card-body" style="padding:0">
              ${(d.recent_orders || []).length ? `<div class="table-wrap"><table class="tbl">
                <thead><tr><th>订单号</th><th>买家</th><th>校区</th><th class="num">实付</th><th>状态</th><th>创建 / 支付</th><th></th></tr></thead>
                <tbody>${d.recent_orders.map(o => `<tr>
                  <td class="mono small">${esc(o.order_id)}</td>
                  <td>${esc(o.buyer_name || '')}</td>
                  <td>${esc(o.campus || '')}</td>
                  <td class="num strong">${money(o.paid_amount)}</td>
                  <td>${stateBadge('order', o.status, o.status_label)}</td>
                  <td class="small muted">${esc(fmtDt(o.created_at))}${o.pay_time ? `<br/>支付 ${esc(fmtDt(o.pay_time))}` : ''}</td>
                  <td class="right"><a class="btn btn-sm" href="#/ops/reconcile/order/${esc(o.order_id)}">追溯</a></td>
                </tr>`).join('')}</tbody>
              </table></div>` : emptyBlock('还没有订单', '', 'receipt')}
            </div>
          </div>
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>${icon('clock', 16)} 业务时钟</h3><span class="ch-sub">${clock.mode === 'real' ? '真实时间' : '模拟时间'}</span></div>
            <div class="card-body stack" style="gap:8px">
              <div class="row-between"><span class="small muted">当前业务时间</span><span class="strong mono" id="ov-clock-now">${esc(fmtDt(clock.now))}</span></div>
              <div class="row-between"><span class="small muted">服务器真实时间</span><span class="small mono muted" id="ov-clock-srv">${esc(fmtDt(clock.server_now))}</span></div>
              <div class="row-between"><span class="small muted">最近调整</span><span class="small muted">${esc(clock.updated_by || '—')} · ${esc(fmtDt(clock.updated_at))}</span></div>
              <a class="btn btn-soft btn-sm" href="#/ops/clock" style="align-self:flex-start">${icon('settings', 14)} 调整业务时钟</a>
              <div class="small muted">支持固定到指定时刻或偏移若干小时，用于跨日退款、截止时点对账等验收场景复现。</div>
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>${icon('shield', 16)} 演示场景生成</h3></div>
            <div class="card-body stack" style="gap:8px">
              <div class="small muted">一键生成验收所需商品规格（幂等，重复生成不重复创建）：</div>
              ${SCENARIOS.map(s => `<button class="btn btn-sm" data-sc="${s.v}" style="justify-content:flex-start;height:auto;padding:8px 10px;text-align:left"><span style="display:flex;flex-direction:column"><b>${esc(s.label)}</b><span class="small muted" style="font-weight:400">${esc(s.desc)}</span></span></button>`).join('')}
            </div>
          </div>
          <div class="card">
            <div class="card-head"><h3>数据规模</h3></div>
            <div class="card-body">
              <dl class="kv">
                <dt>注册用户</dt><dd>${c.users ?? 0}</dd>
                <dt>商品规格</dt><dd>${c.skus ?? 0}（在售 ${c.skus_on_sale ?? 0}）</dd>
                <dt>媒体文件</dt><dd>${c.media ?? 0}</dd>
              </dl>
              <a class="btn btn-soft btn-sm" href="#/ops/stats" style="margin-top:10px">${icon('chart', 14)} 查看数据与统计</a>
            </div>
          </div>
        </div>
      </div>`;

    root.querySelector('#ov-refresh').onclick = async () => { await load(); toast('已刷新', 'ok', 1200); };
    root.querySelectorAll('[data-store]').forEach(btn => btn.onclick = () => toggleStore(btn));
    root.querySelectorAll('[data-sc]').forEach(btn => btn.onclick = () => genScenario(btn));
    startTick();
  }

  async function toggleStore(btn) {
    const cur = btn.dataset.st;
    const toSuspend = cur === 'open';
    if (toSuspend) {
      const res = await reasonDialog({ title: `暂停营业 · ${btn.dataset.name}`, desc: '暂停营业只阻止新交易（新结算、加入购物车与支付），已支付订单仍需正常交付与处理售后。', label: '暂停原因', placeholder: '例如：期末盘点暂停营业（至少 2 个字）', okText: '确认暂停营业', danger: true });
      if (!res) return;
      try { await post(`/api/ops/stores/${encodeURIComponent(btn.dataset.store)}/status`, { status: 'suspended', reason: res.value }); toast('已暂停营业', 'ok'); await load(); } catch (err) { toastError(err); }
    } else {
      const ok = await confirmDialog({ title: `恢复营业 · ${btn.dataset.name}`, body: '恢复后买家可正常检索本店商品并下单结算。', okText: '确认恢复营业' });
      if (!ok) return;
      try { await post(`/api/ops/stores/${encodeURIComponent(btn.dataset.store)}/status`, { status: 'open', reason: '恢复营业' }); toast('已恢复营业', 'ok'); await load(); } catch (err) { toastError(err); }
    }
  }

  async function genScenario(btn) {
    btn.disabled = true;
    try {
      const res = await post('/api/ops/demo/scenario', { scenario: btn.dataset.sc });
      openModal({
        title: '演示场景已生成',
        body: `<div class="stack">
          ${alertBox(esc(res.message || ''), 'ok')}
          <div class="small">${esc(res.hint || '')}</div>
          <div class="table-wrap"><table class="tbl"><thead><tr><th>规格</th><th>店铺</th><th class="num">售价</th><th class="num">库存</th></tr></thead>
          <tbody>${(res.skus || []).map(s => `<tr><td>${esc(s.name)}<div class="small muted">${esc(s.attrs_text || '')}</div></td><td>${esc(s.store_name || '')}</td><td class="num">${money(s.price)}</td><td class="num">${s.stock}</td></tr>`).join('')}</tbody></table></div>
          <div class="small muted">演示商品可在买家端「商品大厅」按名称或分类检索到。</div>
        </div>`,
        footer: `<button class="btn btn-primary" data-modal-close>知道了</button>`,
      });
    } catch (err) { toastError(err); }
    btn.disabled = false;
  }

  await load();
}
