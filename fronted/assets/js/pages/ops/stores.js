// 平台运营 · 店铺管理：营业 / 暂停营业（附原因与历史记录）
import { get, post } from '../../api.js';
import { esc, money, icon, toast, toastError, stateBadge, spinnerBlock, emptyBlock, alertBox, reasonDialog, confirmDialog, fmtDt } from '../../ui.js';

export async function mount(root, ctx) {
  root.innerHTML = spinnerBlock();
  let items = [];

  async function load() {
    try { items = (await get('/api/ops/stores')).items || []; render(); }
    catch (err) { root.innerHTML = `<div class="card card-pad">${emptyBlock('加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="os-retry">重新加载</button>`)}</div>`; const b = root.querySelector('#os-retry'); if (b) b.onclick = load; }
  }

  function render() {
    root.innerHTML = `
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">店铺管理</div>
          <div class="page-desc">暂停营业只阻止新交易（新结算、加入购物车、新支付），不取消已付款订单；恢复营业后立即开放新交易。</div>
        </div>
        <div class="page-actions"><a class="btn" href="#/ops/overview">${icon('home', 15)} 返回总览</a></div>
      </div>
      ${alertBox('经营状态调整会写入审计日志并通知店铺；暂停原因至少 2 个字，且会展示在买家端的店铺与商品信息中。', 'info')}
      <div class="grid grid-3" style="margin-top:16px">
        ${items.map(s => `<div class="card">
          <div class="card-head">
            <h3>${icon('store', 16)} ${esc(s.name)}</h3>
            <div class="ch-right">${stateBadge('store', s.status, s.status_label)}</div>
          </div>
          <div class="card-body stack" style="gap:10px">
            <div class="small muted">${esc(s.description || '')}</div>
            <dl class="kv">
              <dt>店铺编号</dt><dd class="mono">${esc(s.store_id)}</dd>
              <dt>校区</dt><dd>${esc(s.campus || '—')}</dd>
              <dt>自提点</dt><dd>${esc(s.pickup_point || '—')}</dd>
              <dt>交付方式</dt><dd>${(s.delivery_modes || ['pickup']).map(m => m === 'pickup' ? '校园自提' : '送货到楼').join('、')}</dd>
              <dt>规格数量</dt><dd>${s.sku_count} 个</dd>
              <dt>待交付子单</dt><dd>${s.pending_suborders} 单</dd>
              <dt>处理中售后</dt><dd>${s.open_after_sales} 张</dd>
              ${s.status_reason ? `<dt>状态说明</dt><dd>${esc(s.status_reason)}${s.status_changed_at ? `<div class="small muted">${esc(fmtDt(s.status_changed_at))}</div>` : ''}</dd>` : ''}
            </dl>
            <div class="row" style="margin-top:4px">
              ${s.status === 'open'
        ? `<button class="btn btn-danger-soft" data-store="${esc(s.store_id)}" data-name="${esc(s.name)}" data-st="open">${icon('alert', 15)} 暂停营业</button>`
        : `<button class="btn btn-primary" data-store="${esc(s.store_id)}" data-name="${esc(s.name)}" data-st="suspended">${icon('check', 15)} 恢复营业</button>`}
              <a class="btn btn-sm btn-ghost" href="#/ops/reconcile?campus=${encodeURIComponent(s.campus || '')}" style="margin-left:auto">按校区对账</a>
            </div>
          </div>
        </div>`).join('')}
      </div>`;

    root.querySelectorAll('[data-store]').forEach(btn => btn.onclick = async () => {
      if (btn.dataset.st === 'open') {
        const res = await reasonDialog({ title: `暂停营业 · ${btn.dataset.name}`, desc: '暂停后买家无法将本店商品加入购物车或结算，已支付订单仍可交付与售后。', label: '暂停原因', placeholder: '例如：期末盘点暂停营业（至少 2 个字）', okText: '确认暂停营业', danger: true });
        if (!res) return;
        try { await post(`/api/ops/stores/${encodeURIComponent(btn.dataset.store)}/status`, { status: 'suspended', reason: res.value }); toast('已暂停营业', 'ok'); await load(); } catch (err) { toastError(err); }
      } else {
        const ok = await confirmDialog({ title: `恢复营业 · ${btn.dataset.name}`, body: '恢复后本店商品重新开放检索、加购与结算。', okText: '确认恢复营业' });
        if (!ok) return;
        try { await post(`/api/ops/stores/${encodeURIComponent(btn.dataset.store)}/status`, { status: 'open', reason: '恢复营业' }); toast('已恢复营业', 'ok'); await load(); } catch (err) { toastError(err); }
      }
    });
  }

  await load();
}
