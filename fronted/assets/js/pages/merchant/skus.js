// 商家 · 商品与规格列表：发布、改价（版本乐观锁）、上下架
import { get, put, mediaUrl } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, emptyBlock, spinnerBlock, pagerHtml, bindPager, debounce, confirmDialog, fmtDt } from '../../ui.js';

const TABS = [
  { v: '', label: '全部', k: 'all' },
  { v: 'on_sale', label: '在售', k: 'on_sale' },
  { v: 'off_shelf', label: '已下架', k: 'off_shelf' },
  { v: 'draft', label: '草稿', k: 'draft' },
];

export async function mount(root, ctx) {
  const state = { status: ctx.query.status || '', q: ctx.query.q || '', page: parseInt(ctx.query.page || '1', 10) || 1 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">商品与规格</div>
        <div class="page-desc">改价只影响新订单，历史订单保留成交时快照；页面提交携带版本号，旧编辑页无法覆盖他人刚保存的修改。</div>
      </div>
      <div class="page-actions"><a class="btn btn-primary" href="#/merchant/sku/new">${icon('plus', 16)} 发布新规格</a></div>
    </div>
    <div class="card card-pad" style="margin-bottom:14px">
      <div class="row" style="gap:12px;align-items:center;justify-content:space-between">
        <div class="seg" id="sku-tabs"></div>
        <div class="input-affix" style="min-width:220px;flex:0 1 300px"><span class="affix">${icon('search', 15)}</span><input class="input input-sm" id="sku-q" value="${esc(state.q)}" placeholder="搜索本店商品名称、规格、分类" /></div>
      </div>
    </div>
    <div id="sku-list">${spinnerBlock()}</div>`;

  const tabsEl = root.querySelector('#sku-tabs');
  const listEl = root.querySelector('#sku-list');
  const qInput = root.querySelector('#sku-q');

  async function load(showSpin = true) {
    ctx.setQuery({ status: state.status, q: state.q, page: state.page > 1 ? state.page : '' });
    if (showSpin) listEl.innerHTML = spinnerBlock();
    let data;
    try { data = await get('/api/merchant/skus', { status: state.status || undefined, q: state.q || undefined, page: state.page, size: 10 }); }
    catch (err) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="ml-retry">重新加载</button>`)}</div>`;
      const b = listEl.querySelector('#ml-retry'); if (b) b.onclick = () => load(); return;
    }
    const c = data.counts || {};
    tabsEl.innerHTML = TABS.map(t => `<button class="${state.status === t.v ? 'active' : ''}" data-st="${t.v}">${t.label}${c[t.k] !== undefined ? `<span class="n">${c[t.k]}</span>` : ''}</button>`).join('');
    tabsEl.querySelectorAll('[data-st]').forEach(b => b.onclick = () => { state.status = b.dataset.st; state.page = 1; load(); });

    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('暂无商品规格', state.q ? '换个关键词试试' : '发布第一个商品规格，开始营业', 'box', `<a class="btn btn-primary" href="#/merchant/sku/new">${icon('plus', 15)} 发布新规格</a>`)}</div>`;
      return;
    }
    listEl.innerHTML = `<div class="card">
      <div class="table-wrap"><table class="tbl">
        <thead><tr><th>商品规格</th><th>分类</th><th class="num">售价</th><th class="num">库存</th><th class="num">已售</th><th>状态</th><th>版本 / 更新</th><th style="width:170px">操作</th></tr></thead>
        <tbody>${items.map(s => `<tr>
          <td>
            <div class="row" style="gap:10px;flex-wrap:nowrap">
              <span class="cart-thumb" style="width:42px;height:42px;border-radius:9px;flex:none">${s.cover_media_id ? `<img src="${mediaUrl(s.cover_media_id, { withToken: false })}" alt="" />` : icon('image', 16)}</span>
              <span style="min-width:0"><a class="strong" href="#/merchant/sku/${esc(s.sku_id)}" style="color:inherit">${esc(s.name)}</a><div class="small muted">${esc(s.attrs_text || '默认规格')} · <span class="mono">${esc(s.sku_id)}</span></div></span>
            </div>
          </td>
          <td><span class="tag">${esc(s.category || '—')}</span></td>
          <td class="num strong price">${money(s.price)}</td>
          <td class="num"><span class="${Number(s.stock) <= 2 ? 'strong' : ''}" style="${Number(s.stock) <= 0 ? 'color:var(--danger);font-weight:700' : Number(s.stock) <= 2 ? 'color:var(--warn)' : ''}">${s.stock}</span></td>
          <td class="num">${s.sold_count || 0}</td>
          <td>${stateBadge('sku', s.status, s.status_label)}</td>
          <td class="small muted">v${s.version || 1}${s.updated_by ? `<br/>${esc(s.updated_by)}` : ''}</td>
          <td>
            <div class="row" style="gap:6px;flex-wrap:nowrap">
              <a class="btn btn-sm btn-soft" href="#/merchant/sku/${esc(s.sku_id)}">${icon('edit', 13)} 编辑 / 台账</a>
              <button class="btn btn-sm" data-toggle="${esc(s.sku_id)}" data-v="${s.version || 1}" data-to="${s.status === 'on_sale' ? 'off_shelf' : 'on_sale'}">${s.status === 'on_sale' ? '下架' : '上架'}</button>
            </div>
          </td>
        </tr>`).join('')}</tbody>
      </table></div>
      <div style="padding:0 16px 14px">${pagerHtml(data.page, data.pages, data.total)}</div>
    </div>`;
    bindPager(listEl, (p) => { state.page = p; load(); });

    listEl.querySelectorAll('[data-toggle]').forEach(btn => btn.onclick = async () => {
      const to = btn.dataset.to;
      const label = to === 'on_sale' ? '上架' : '下架';
      const ok = await confirmDialog({ title: `${label}商品`, body: to === 'on_sale' ? '上架后买家可在商品大厅检索并购买该规格。' : '下架后买家无法检索和结算该规格，历史订单不受影响。', okText: `确认${label}`, danger: to !== 'on_sale' });
      if (!ok) return;
      try {
        await put(`/api/merchant/skus/${encodeURIComponent(btn.dataset.toggle)}`, { version: Number(btn.dataset.v), status: to });
        toast(`已${label}`, 'ok');
        load(false);
      } catch (err) {
        if (err.code === 'STALE_VERSION') { toast('该规格已被修改，已刷新列表，请核对后再操作', 'warn', 3600); load(false); }
        else toastError(err);
      }
    });
  }

  qInput.oninput = debounce(() => { state.q = qInput.value.trim(); state.page = 1; load(false); }, 320);
  qInput.onkeydown = (e) => { if (e.key === 'Enter') { state.q = qInput.value.trim(); state.page = 1; load(false); } };

  await load();
}
