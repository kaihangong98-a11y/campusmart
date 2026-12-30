// 商家 · 库存盘点列表与新建盘点
import { get, post } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, emptyBlock, spinnerBlock, pagerHtml, bindPager, openModal, fmtDt } from '../../ui.js';

export async function mount(root, ctx) {
  const state = { page: parseInt(ctx.query.page || '1', 10) || 1 };

  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">库存盘点</div>
        <div class="page-desc">期初数量 + 期间变动 = 当前账面；提交盘点时须按最新账面实物复点，差异需填写原因并写入台账。</div>
      </div>
      <div class="page-actions"><button class="btn btn-primary" id="st-new">${icon('plus', 16)} 开始盘点</button></div>
    </div>
    <div id="st-list">${spinnerBlock()}</div>`;

  const listEl = root.querySelector('#st-list');

  async function load() {
    listEl.innerHTML = spinnerBlock();
    let data;
    try { data = await get('/api/merchant/stocktakes', { page: state.page, size: 10 }); }
    catch (err) { listEl.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="st-retry">重新加载</button>`)}</div>`; const b = listEl.querySelector('#st-retry'); if (b) b.onclick = load; return; }
    const items = data.items || [];
    if (!items.length) {
      listEl.innerHTML = `<div class="card card-pad">${emptyBlock('还没有盘点单', '点击右上角「开始盘点」，选择要盘点的商品规格', 'chart', `<button class="btn btn-primary" id="st-new2">${icon('plus', 15)} 开始盘点</button>`)}</div>`;
      const b2 = listEl.querySelector('#st-new2'); if (b2) b2.onclick = openPicker; return;
    }
    listEl.innerHTML = `<div class="card">
      <div class="table-wrap"><table class="tbl">
        <thead><tr><th>盘点单号</th><th>商品规格</th><th class="num">期初</th><th class="num">当前账面</th><th class="num">实盘</th><th class="num">差异</th><th>状态</th><th>原因</th><th>开始 / 确认</th><th></th></tr></thead>
        <tbody>${items.map(s => `<tr>
          <td class="mono small">${esc(s.stocktake_id)}</td>
          <td><div class="strong small">${esc(s.sku_name)}</div><div class="small muted">${esc(s.attrs_text || '')}</div></td>
          <td class="num">${s.start_stock}</td>
          <td class="num strong">${s.current_book}</td>
          <td class="num">${s.physical_qty === null || s.physical_qty === undefined ? '—' : s.physical_qty}</td>
          <td class="num">${s.diff === null || s.diff === undefined ? '—' : `<span style="color:${s.diff < 0 ? 'var(--danger)' : s.diff > 0 ? 'var(--ok)' : 'var(--muted)'};font-weight:700">${s.diff > 0 ? '+' : ''}${s.diff}</span>`}</td>
          <td>${s.status === 'pending' ? badge('待确认', 'warn', 'dot') : badge('已确认', 'ok', 'dot')}</td>
          <td class="small muted" style="max-width:180px">${esc(s.reason || '—')}</td>
          <td class="small muted">${esc(fmtDt(s.created_at))}<br/>${s.confirmed_at ? esc(fmtDt(s.confirmed_at)) : '待确认'}</td>
          <td class="right"><a class="btn btn-sm ${s.status === 'pending' ? 'btn-primary' : ''}" href="#/merchant/stocktake/${esc(s.stocktake_id)}">${s.status === 'pending' ? '去盘点' : '查看'}</a></td>
        </tr>`).join('')}</tbody>
      </table></div>
      <div style="padding:0 16px 14px">${pagerHtml(data.page, data.pages, data.total)}</div>
    </div>`;
    bindPager(listEl, (p) => { state.page = p; load(); });
  }

  root.querySelector('#st-new').onclick = openPicker;

  async function openPicker() {
    openModal({
      title: '开始盘点 · 选择商品规格',
      wide: true,
      body: `<div class="stack">
        ${alertBox('盘点以当前可售数量为「期初数量」。盘点期间如又发生销售或退货入库，提交时系统会要求按最新账面重新复点，避免把期间销售重复计入损耗。', 'info')}
        <div class="input-affix"><span class="affix">${icon('search', 15)}</span><input class="input" id="pk-q" placeholder="搜索本店商品名称、规格或分类" /></div>
        <div id="pk-list" style="max-height:340px;overflow:auto">${spinnerBlock()}</div>
      </div>`,
      footer: `<button class="btn" data-modal-close>取消</button>`,
      onMount(el, close) {
        const listEl2 = el.querySelector('#pk-list');
        let timer = null;
        const search = async () => {
          const q = el.querySelector('#pk-q').value.trim();
          listEl2.innerHTML = spinnerBlock();
          try {
            const res = await get('/api/merchant/skus', { q: q || undefined, page: 1, size: 30 });
            const items = res.items || [];
            if (!items.length) { listEl2.innerHTML = `<div class="empty" style="padding:24px">没有找到商品规格</div>`; return; }
            listEl2.innerHTML = `<div class="table-wrap"><table class="tbl"><thead><tr><th>商品规格</th><th class="num">可售</th><th class="num">售价</th><th>状态</th><th></th></tr></thead><tbody>${items.map(s => `<tr>
              <td><div class="strong small">${esc(s.name)}</div><div class="small muted">${esc(s.attrs_text || '')} · ${esc(s.sku_id)}</div></td>
              <td class="num strong">${s.stock}</td>
              <td class="num">${money(s.price)}</td>
              <td>${stateBadge('sku', s.status, s.status_label)}</td>
              <td class="right"><button class="btn btn-sm btn-primary" data-pick="${esc(s.sku_id)}">选择</button></td>
            </tr>`).join('')}</tbody></table></div>`;
            listEl2.querySelectorAll('[data-pick]').forEach(b => b.onclick = async () => {
              b.disabled = true; b.innerHTML = '<span class="spin"></span>';
              try {
                const r = await post('/api/merchant/stocktakes', { sku_id: b.dataset.pick });
                close();
                if (r.already) toast('该规格已有一张待确认盘点单，已为你打开', 'info');
                location.hash = `#/merchant/stocktake/${r.stocktake_id}`;
              } catch (err) { toastError(err); b.disabled = false; b.textContent = '选择'; }
            });
          } catch (err) { listEl2.innerHTML = `<div class="empty">${esc(err.message || '加载失败')}</div>`; }
        };
        el.querySelector('#pk-q').oninput = () => { clearTimeout(timer); timer = setTimeout(search, 300); };
        search();
      },
    });
  }

  await load();
}
