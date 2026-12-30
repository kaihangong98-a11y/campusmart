// 平台运营 · 分店对账：按支付日期范围取支付批次，按统计时点复算期内退款、累计退款与净额
import { get } from '../../api.js';
import { store } from '../../store.js';
import { esc, money, icon, toastError, stateBadge, spinnerBlock, emptyBlock, alertBox, pagerHtml, bindPager, fmtDt, fmtDate, todayStr, shiftDate } from '../../ui.js';

function toLocalInput(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const p = {};
  new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(d).forEach(x => { p[x.type] = x.value; });
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}
function localInputToIso(v) {
  if (!v) return '';
  const d = new Date(`${v}:00+08:00`);
  return Number.isNaN(d.getTime()) ? '' : d.toISOString();
}

export async function mount(root, ctx) {
  const q = ctx.query || {};
  const state = {
    campus: q.campus || '',
    pay_from: q.pay_from || '',
    pay_to: q.pay_to || '',
    cutoff: q.cutoff || '',
    page: Math.max(1, parseInt(q.page || '1', 10) || 1),
    size: 10,
  };
  let d = null;
  const campuses = (store.meta && store.meta.campuses) || ['东校区', '西校区', '南校区'];

  function syncQuery() {
    ctx.setQuery({
      campus: state.campus || undefined,
      pay_from: state.pay_from || undefined,
      pay_to: state.pay_to || undefined,
      cutoff: state.cutoff || undefined,
      page: state.page > 1 ? state.page : undefined,
    });
  }

  async function load() {
    if (!d) root.innerHTML = spinnerBlock('正在汇总对账数据…');
    try {
      d = await get('/api/ops/reconcile', null, {
        params: {
          campus: state.campus || undefined,
          pay_from: state.pay_from || undefined,
          pay_to: state.pay_to || undefined,
          cutoff: state.cutoff || undefined,
          page: state.page,
          size: state.size,
        },
      });
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('对账数据加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="rc-retry">重新加载</button>`)}</div>`;
      const b = root.querySelector('#rc-retry');
      if (b) b.onclick = load;
    }
  }

  function render() {
    const p = d.params || {};
    const s = d.summary || {};
    const rows = d.rows || [];
    const pg = d.pagination || {};
    if (!state.pay_from) state.pay_from = p.pay_from || '';
    if (!state.pay_to) state.pay_to = p.pay_to || '';
    const cutoffQs = state.cutoff ? `?cutoff=${encodeURIComponent(state.cutoff)}` : '';

    root.innerHTML = `
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">分店对账</div>
          <div class="page-desc">按支付日期取支付批次（主单），按统计时点复算：净额 = 原始实收 − 截至统计时点已成功的累计退款；期内退款 = 退款发生时间落在支付日期范围内的成功退款。失败的退款与被拒绝的申请不冲减净额。</div>
        </div>
        <div class="page-actions">
          <button class="btn" id="rc-refresh">${icon('refresh', 15)} 刷新</button>
        </div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="card-body">
          <div class="filter-bar">
            <div class="field">
              <label>校区</label>
              <select class="input input-sm" id="rc-campus">
                <option value="">全部校区</option>
                ${campuses.map(c => `<option value="${esc(c)}" ${state.campus === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
              </select>
            </div>
            <div class="field">
              <label>支付开始日期</label>
              <input type="date" class="input input-sm" id="rc-from" value="${esc(state.pay_from)}" />
            </div>
            <div class="field">
              <label>支付结束日期</label>
              <input type="date" class="input input-sm" id="rc-to" value="${esc(state.pay_to)}" />
            </div>
            <div class="field" style="min-width:210px">
              <label>统计时点（UTC+8，选填）</label>
              <input type="datetime-local" class="input input-sm" id="rc-cutoff" value="${esc(toLocalInput(state.cutoff))}" />
            </div>
            <button class="btn btn-primary" id="rc-query">${icon('search', 15)} 查询</button>
            <button class="btn" id="rc-reset">重置</button>
          </div>
          <div class="small muted" style="margin-top:10px">
            当前口径：校区 <b>${esc(p.campus || '全部')}</b> · 支付日期 <b>${esc(p.pay_from || '—')}</b> 至 <b>${esc(p.pay_to || '—')}</b> · 统计时点 <b>${esc(fmtDt(p.cutoff))}</b>
            ${state.cutoff ? '' : '（未指定时点，按当前业务时间）'} · 生成于 ${esc(fmtDt(p.generated_at))}
          </div>
        </div>
      </div>

      <div class="grid grid-4" style="margin-bottom:16px">
        <div class="stat-card"><div class="st-label">支付批次订单数</div><div class="st-value">${s.order_count ?? 0}</div><div class="st-sub">按支付日期范围取已支付主单</div><div class="st-ico">${icon('receipt', 18)}</div></div>
        <div class="stat-card ok"><div class="st-label">原始实收</div><div class="st-value" style="color:var(--ok)">${money(s.paid_total)}</div><div class="st-sub">统计范围内已支付订单的实付合计</div><div class="st-ico">${icon('wallet', 18)}</div></div>
        <div class="stat-card accent"><div class="st-label">期内退款</div><div class="st-value">${money(s.period_refund_total)}</div><div class="st-sub">退款时间落在支付日期范围内的成功退款</div><div class="st-ico">${icon('refund', 18)}</div></div>
        <div class="stat-card hl"><div class="st-label">净额（实收 − 累计退款）</div><div class="st-value" style="color:var(--brand-600)">${money(s.net_total)}</div><div class="st-sub">累计退款 ${money(s.cum_refund_total)}（截至统计时点）</div><div class="st-ico">${icon('chart', 18)}</div></div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><h3>${icon('store', 16)} 分店汇总</h3><span class="ch-sub">按店铺汇总，与订单行归属店铺一致</span></div>
        <div class="card-body" style="padding:0">
          ${(s.by_store || []).length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>店铺</th><th class="num">订单数</th><th class="num">原始实收</th><th class="num">期内退款</th><th class="num">累计退款</th><th class="num">净额</th></tr></thead>
            <tbody>${s.by_store.map(x => `<tr>
              <td><div class="strong">${esc(x.store_name)}</div><div class="small muted mono">${esc(x.store_id)}</div></td>
              <td class="num">${x.order_count}</td>
              <td class="num strong">${money(x.paid)}</td>
              <td class="num">${money(x.refund_period)}</td>
              <td class="num">${money(x.refund_cum)}</td>
              <td class="num strong" style="color:var(--brand-600)">${money(x.net)}</td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyBlock('该范围内没有已支付订单', '可调整支付日期范围或校区后重试', 'wallet')}
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${icon('clipboard', 16)} 支付批次明细</h3><span class="ch-sub">共 ${pg.total ?? 0} 笔 · 点击「追溯」查看行级分摊与退款来源</span></div>
        <div class="card-body" style="padding:0">
          ${rows.length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>订单号</th><th>支付时间</th><th>买家 / 校区</th><th class="num">实付</th><th class="num">期内退款</th><th class="num">累计退款</th><th class="num">净额</th><th>状态</th><th></th></tr></thead>
            <tbody>${rows.map(o => `<tr>
              <td><a class="mono small strong" href="#/ops/reconcile/order/${esc(o.order_id)}${cutoffQs}">${esc(o.order_id)}</a>
                <div class="small muted">${o.line_count ?? 0} 行${o.promo_name ? ' · ' + esc(o.promo_name) : ''}</div></td>
              <td class="small">${esc(fmtDt(o.pay_time))}<div class="small muted">支付日 ${esc(o.pay_date || fmtDate(o.pay_time))}</div></td>
              <td>${esc(o.buyer_name || '—')}<div class="small muted">${esc(o.campus || '')}</div></td>
              <td class="num">
                <div class="strong">${money(o.paid_amount)}</div>
                <div class="small muted">原价 ${money(o.total_original)}${o.discount_total ? ' / 优惠 ' + money(o.discount_total) : ''}</div>
              </td>
              <td class="num">${money(o.refund_period)}</td>
              <td class="num">${money(o.refund_cum)}${o.refund_count ? `<div class="small muted">${o.refund_count} 笔记录</div>` : ''}</td>
              <td class="num strong" style="color:var(--brand-600)">${money(o.net)}</td>
              <td>${stateBadge('order', o.order_status)}</td>
              <td class="right"><a class="btn btn-sm" href="#/ops/reconcile/order/${esc(o.order_id)}${cutoffQs}">追溯</a></td>
            </tr>`).join('')}</tbody>
          </table></div>
          ${pagerHtml(pg.page, pg.pages, pg.total)}` : emptyBlock('暂无符合条件的支付记录', '可调整筛选条件', 'receipt')}
        </div>
      </div>

      <div class="small muted" style="margin-top:12px;line-height:1.7">
        口径说明：原始实收按订单行归属店铺拆分；累计退款仅统计状态为「成功」且退款发生时间不晚于统计时点的退款；失败退款、被拒绝或复核中的售后不冲减净额；改判同意后也不会立即退款，需商家确认收货并退款成功后才会进入净额扣减。
      </div>`;

    root.querySelector('#rc-refresh').onclick = async () => { await load(); toast('已刷新', 'ok', 1200); };
    root.querySelector('#rc-query').onclick = () => {
      state.campus = root.querySelector('#rc-campus').value;
      state.pay_from = root.querySelector('#rc-from').value;
      state.pay_to = root.querySelector('#rc-to').value;
      const cv = root.querySelector('#rc-cutoff').value;
      state.cutoff = cv ? localInputToIso(cv) : '';
      state.page = 1;
      syncQuery();
      load();
    };
    root.querySelector('#rc-reset').onclick = () => {
      state.campus = ''; state.pay_from = ''; state.pay_to = ''; state.cutoff = ''; state.page = 1;
      syncQuery();
      d = null;
      load();
    };
    bindPager(root, (p) => { state.page = p; syncQuery(); load(); });
  }

  await load();
}
