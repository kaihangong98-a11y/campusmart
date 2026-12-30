// 商家 · 订单与交付列表（本店子单）
import { get } from '../../api.js';
import { esc, money, icon, stateBadge, emptyBlock, spinnerBlock, pagerHtml, bindPager, debounce, fmtDt } from '../../ui.js';

const TABS = [{ v: '', label: '全部' }, { v: 'pending_delivery', label: '待交付' }, { v: 'delivered', label: '已交付' }, { v: 'cancelled', label: '已取消' }];

export async function mount(root, ctx) {
  const state = { status: ctx.query.status || '', q: ctx.query.q || '', pay_from: ctx.query.pay_from || '', pay_to: ctx.query.pay_to || '', page: parseInt(ctx.query.page || '1', 10) || 1 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">订单与交付</div>
        <div class="page-desc">这里只显示本店参与的子单与本店分摊实付；交付前请核对取货凭证码与最新清单。</div>
      </div>
      <div class="page-actions"><a class="btn" href="#/merchant/dashboard">${icon('home', 15)} 返回工作台</a></div>
    </div>
    <div class="card card-pad" style="margin-bottom:14px">
      <div class="filter-bar">
        <div class="field grow"><label>搜索</label><div class="input-affix"><span class="affix">${icon('search', 15)}</span><input class="input" id="mo-q" value="${esc(state.q)}" placeholder="子单号 / 订单号 / 买家姓名" /></div></div>
        <div class="field"><label>支付日期从</label><input class="input" type="date" id="mo-from" value="${esc(state.pay_from)}" /></div>
        <div class="field"><label>至</label><input class="input" type="date" id="mo-to" value="${esc(state.pay_to)}" /></div>
        <button class="btn" id="mo-clear">重置</button>
      </div>
      <div class="seg" id="mo-tabs" style="margin-top:12px"></div>
    </div>
    <div id="mo-list">${spinnerBlock()}</div>`;

  const listEl = root.querySelector('#mo-list');
  const tabsEl = root.querySelector('#mo-tabs');

  async function load(showSpin = true) {
    ctx.setQuery({ status: state.status, q: state.q, pay_from: state.pay_from, pay_to: state.pay_to, page: state.page > 1 ? state.page : '' });
    if (showSpin) listEl.innerHTML = spinnerBlock();
    let data;
    try {
      data = await get('/api/merchant/orders', { status: state.status || undefined, q: state.q || undefined, pay_from: state.pay_from || undefined, pay_to: state.pay_to || undefined, page: state.page, size: 10 });
    } catch (err) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="mo-retry">重新加载</button>`)}</div>`;
      const b = listEl.querySelector('#mo-retry'); if (b) b.onclick = () => load(); return;
    }
    tabsEl.innerHTML = TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-st="${t.v}">${t.label}</button>`).join('');
    tabsEl.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { state.status = b.dataset.st; state.page = 1; load(); });

    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('没有符合条件的子单', '调整筛选条件试试', 'clipboard')}</div>`;
      return;
    }
    listEl.innerHTML = `<div class="card">
      <div class="table-wrap"><table class="tbl">
        <thead><tr><th>子单号 / 主单号</th><th>买家</th><th>交付方式</th><th class="num">本店实付</th><th>行数</th><th>支付日</th><th>状态</th><th>清单版本</th><th></th></tr></thead>
        <tbody>${items.map(s => `<tr>
          <td><a class="mono small strong" href="#/merchant/suborder/${esc(s.sub_id)}" style="color:var(--brand-600)">${esc(s.sub_id)}</a><div class="small muted mono">${esc(s.order_id)}</div></td>
          <td>${esc(s.buyer_name || '')}<div class="small muted">${esc(s.campus || '')}</div></td>
          <td>${s.delivery_mode === 'delivery' ? '送货到楼' : '校园自提'}<div class="small muted">${esc(s.pickup_point || '')}</div></td>
          <td class="num strong">${money(s.paid_amount)}</td>
          <td>${s.line_count}</td>
          <td class="small">${esc(s.pay_date || '—')}<div class="muted">${esc(fmtDt(s.pay_time))}</div></td>
          <td>${stateBadge('sub', s.fulfill_status, s.fulfill_status_label)}</td>
          <td class="small muted">v${s.version || 1}</td>
          <td class="right">${s.fulfill_status === 'pending_delivery' ? `<a class="btn btn-sm btn-primary" href="#/merchant/suborder/${esc(s.sub_id)}">${icon('clipboard', 13)} 去交付</a>` : `<a class="btn btn-sm" href="#/merchant/suborder/${esc(s.sub_id)}">查看</a>`}</td>
        </tr>`).join('')}</tbody>
      </table></div>
      <div style="padding:0 16px 14px">${pagerHtml(data.page, data.pages, data.total)}</div>
    </div>`;
    bindPager(listEl, (p) => { state.page = p; load(); });
  }

  const q = root.querySelector('#mo-q');
  q.oninput = debounce(() => { state.q = q.value.trim(); state.page = 1; load(false); }, 320);
  root.querySelector('#mo-from').onchange = (e) => { state.pay_from = e.target.value; state.page = 1; load(); };
  root.querySelector('#mo-to').onchange = (e) => { state.pay_to = e.target.value; state.page = 1; load(); };
  root.querySelector('#mo-clear').onclick = () => { Object.assign(state, { q: '', pay_from: '', pay_to: '', status: '', page: 1 }); q.value = ''; root.querySelector('#mo-from').value = ''; root.querySelector('#mo-to').value = ''; load(); };

  await load();
}
