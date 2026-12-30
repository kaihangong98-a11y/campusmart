// 商家 · 发布 / 编辑商品规格（版本乐观锁）+ 本店库存台账 + 开始盘点
import { get, post, put, uploadMedia, mediaUrl } from '../../api.js';
import { store } from '../../store.js';
import { esc, money, yuan, toCents, icon, toast, toastError, badge, stateBadge, emptyBlock, spinnerBlock, alertBox, confirmDialog, openModal, fmtDt } from '../../ui.js';

const CATS = ['教材', '教辅资料', '文具', '数码配件', '生活用品', '零食饮品', '运动户外', '测试商品'];
const STATUS_OPTS = [{ v: 'on_sale', label: '在售（买家可见）' }, { v: 'off_shelf', label: '已下架（买家不可见）' }, { v: 'draft', label: '草稿（仅自己可见）' }];

export async function mount(root, ctx) {
  const isNew = ctx.params.id === 'new';
  const skuId = ctx.params.id;
  const st = { sku: null, media: [], mediaIds: [], attrs: [{ k: '', v: '' }], saving: false, inv: null };

  root.innerHTML = spinnerBlock();

  if (isNew) {
    st.sku = { sku_id: null, name: '', category: '', attrs: {}, attrs_text: '', price: null, stock: 0, status: 'on_sale', version: 1, sold_count: 0, store_id: store.actor.store_id };
    render();
  } else {
    await loadExisting();
  }

  async function loadExisting() {
    try {
      const detail = await get(`/api/catalog/skus/${encodeURIComponent(skuId)}`);
      if (detail.sku.store_id !== store.actor.store_id) {
        root.innerHTML = `<div class="card card-pad">${emptyBlock('无权编辑该商品', '只能编辑本店商品规格', 'shield', `<a class="btn btn-primary" href="#/merchant/skus">返回商品列表</a>`)}</div>`;
        return;
      }
      st.sku = detail.sku;
      st.media = detail.media || [];
      st.mediaIds = [...(detail.sku.media_ids || [])];
      const entries = Object.entries(detail.sku.attrs || {});
      st.attrs = entries.length ? entries.map(([k, v]) => ({ k, v })) : [{ k: '', v: '' }];
      try { st.inv = await get(`/api/merchant/skus/${encodeURIComponent(skuId)}/inventory`, { limit: 50 }); } catch (_) { st.inv = null; }
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('商品不存在', err.message || '', 'box', `<a class="btn btn-primary" href="#/merchant/skus">返回商品列表</a>`)}</div>`;
    }
  }

  function attrsToObject() {
    const out = {};
    st.attrs.forEach(({ k, v }) => { const kk = (k || '').trim(); if (kk) out[kk] = (v || '').trim(); });
    return out;
  }

  function render() {
    const s = st.sku;
    const soldCount = Number(s.sold_count || 0);
    const stockLocked = !isNew && soldCount > 0;
    root.innerHTML = `
      <div class="crumb"><a href="#/merchant/skus">商品与规格</a> ${icon('arrow-right', 12)} <span>${isNew ? '发布新规格' : esc(s.name)}</span></div>
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">${isNew ? '发布新规格' : '编辑商品规格'}</div>
          <div class="page-desc">${isNew ? '同一店铺下「名称 + 规格属性」不能重复；价格以元填写，提交时换算为分存储。' : `规格编号 ${esc(s.sku_id)} · 当前版本 v${s.version || 1}${s.updated_by ? ' · 最近由 ' + esc(s.updated_by) + ' 更新' : ''}`}</div>
        </div>
        <div class="page-actions">
          ${!isNew ? `<a class="btn" href="#/buyer/sku/${esc(s.sku_id)}" target="_blank" rel="noopener">${icon('eye', 15)} 买家视角</a>` : ''}
          <a class="btn" href="#/merchant/skus">返回列表</a>
        </div>
      </div>

      <div class="grid grid-side">
        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>基本信息</h3>${!isNew ? stateBadge('sku', s.status, s.status_label) : ''}</div>
            <div class="card-body">
              <div class="form-grid">
                <div class="field span-2"><label>商品名称</label><input class="input" id="f-name" value="${esc(s.name)}" placeholder="2–60 个字，例如：高等数学（第八版）上册" maxlength="60" /><div class="hint">同一店铺下名称与规格属性完全相同会被拒绝（避免重复规格）。</div></div>
                <div class="field"><label>分类</label><input class="input" id="f-category" list="cat-list" value="${esc(s.category || '')}" placeholder="例如：教材 / 文具 / 数码配件" maxlength="12" />
                  <datalist id="cat-list">${CATS.map(c => `<option value="${c}"></option>`).join('')}</datalist></div>
                <div class="field"><label>状态</label><select class="select" id="f-status">${STATUS_OPTS.map(o => `<option value="${o.v}" ${s.status === o.v ? 'selected' : ''}>${o.label}</option>`).join('')}</select></div>
              </div>
              <div style="margin-top:16px">
                <div class="row-between" style="margin-bottom:8px"><span class="field-label">规格属性（如 颜色=蓝色、版本=第八版）</span><button class="btn btn-sm btn-soft" id="add-attr">${icon('plus', 13)} 添加属性</button></div>
                <div id="attr-rows" class="stack" style="gap:8px"></div>
                <div class="hint" style="margin-top:6px">规格属性用于区分同款不同规格；不同颜色的售价相互独立，互不影响。</div>
              </div>
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>价格与库存</h3></div>
            <div class="card-body">
              <div class="form-grid">
                <div class="field"><label>售价（元）</label>
                  <div class="input-affix"><span class="affix">¥</span><input class="input" id="f-price" inputmode="decimal" value="${isNew ? '' : yuan(s.price)}" placeholder="例如 30.00" /></div>
                  <div class="hint">保存时以「分」为整数存储，最多两位小数，必须大于 0。改价仅影响之后的新订单。</div>
                </div>
                <div class="field"><label>库存数量</label>
                  <input class="input" id="f-stock" inputmode="numeric" value="${s.stock}" ${stockLocked ? 'disabled' : ''} />
                  <div class="hint">${stockLocked ? `该规格已有成交记录（已售 ${soldCount} 件），库存不能直接改写；请使用下方「库存盘点」以盘盈/盘亏调整。` : '未售出规格可直接设置库存；保存后会记录一条调整台账。'}</div>
                </div>
              </div>
              ${!isNew && storageWarn(s) ? `<div style="margin-top:12px">${storageWarn(s)}</div>` : ''}
            </div>
          </div>

          <div class="card">
            <div class="card-head"><h3>商品图集</h3><span class="ch-sub">最多 9 张，首张作为封面；支持图片与短视频</span>
              <div class="ch-right"><label class="btn btn-sm btn-soft" style="cursor:pointer">${icon('upload', 14)} 上传图片<input type="file" id="f-media" accept="image/*" multiple class="hidden" /></label></div>
            </div>
            <div class="card-body">
              <div class="evidence-grid" id="media-grid"></div>
              ${st.mediaIds.length === 0 ? `<div class="small muted" id="media-empty">尚未上传图片，商品将以占位图展示。</div>` : ''}
            </div>
          </div>

          ${!isNew ? `<div class="card">
            <div class="card-head"><h3>${icon('chart', 16)} 库存台账</h3><span class="ch-sub">销售扣减 / 缺货回补 / 退货入库 / 盘点调整全记录</span>
              <div class="ch-right"><button class="btn btn-sm btn-primary" id="start-stocktake">${icon('clipboard', 14)} 开始盘点</button></div>
            </div>
            <div class="card-body" style="padding:0">
              ${st.inv ? `<div class="row" style="padding:12px 18px;gap:18px;flex-wrap:wrap;border-bottom:1px solid var(--line)">
                  <span class="small muted">当前可售 <b style="color:var(--ink);font-size:15px">${st.inv.sku.stock}</b> 件</span>
                  <span class="small muted">累计销售 <b style="color:var(--ink)">${st.inv.totals.sale_qty}</b></span>
                  <span class="small muted">回补入库 <b style="color:var(--ink)">${st.inv.totals.restock_qty}</b></span>
                  <span class="small muted">盘亏 <b style="color:var(--ink)">${st.inv.totals.loss_qty}</b></span>
                  <span class="small muted">盘盈 <b style="color:var(--ink)">${st.inv.totals.gain_qty}</b></span>
                </div>
                ${(st.inv.movements || []).length ? `<div class="table-wrap"><table class="tbl">
                  <thead><tr><th>时间</th><th>类型</th><th class="num">变动</th><th>说明</th><th>经办人</th></tr></thead>
                  <tbody>${st.inv.movements.map(m => `<tr>
                    <td class="small muted nowrap">${esc(fmtDt(m.created_at))}</td>
                    <td>${badge(m.type_label || m.type, m.qty > 0 ? 'ok' : m.qty < 0 ? 'warn' : '')}</td>
                    <td class="num strong" style="color:${m.qty > 0 ? 'var(--ok)' : m.qty < 0 ? 'var(--danger)' : 'var(--muted)'}">${m.qty > 0 ? '+' : ''}${m.qty}</td>
                    <td class="small">${esc(m.note || '—')}</td>
                    <td class="small muted">${esc(m.operator_name || '—')}</td>
                  </tr>`).join('')}</tbody></table></div>` : `<div class="card-body small muted">暂无库存变动记录。</div>`}` : `<div class="card-body small muted">台账加载失败。</div>`}
            </div>
          </div>` : ''}
        </div>

        <div class="stack" style="position:sticky;top:78px">
          <div class="card">
            <div class="card-head"><h3>${isNew ? '发布' : '保存修改'}</h3></div>
            <div class="card-body stack">
              ${!isNew ? alertBox(`提交时会携带页面加载时的版本号 <b>v${s.version || 1}</b>。若其他人已先保存（版本号递增），本次提交会被拒绝并返回最新数据，不会覆盖他人修改。`, 'info') : alertBox('发布后规格立即进入买家商品大厅（草稿状态除外）。', 'info')}
              <button class="btn btn-primary btn-lg btn-block" id="btn-save">${isNew ? `${icon('check', 17)} 发布规格` : `${icon('check', 17)} 保存修改`}</button>
              <a class="btn btn-block" href="#/merchant/skus">取消</a>
            </div>
          </div>
          ${!isNew ? `<div class="card">
            <div class="card-head"><h3>版本信息</h3></div>
            <div class="card-body"><dl class="kv">
              <dt>规格编号</dt><dd class="mono">${esc(s.sku_id)}</dd>
              <dt>当前版本</dt><dd>v${s.version || 1}</dd>
              <dt>已售数量</dt><dd>${soldCount} 件</dd>
              <dt>最近更新</dt><dd>${esc(fmtDt(s.updated_at))}${s.updated_by ? '<br/>' + esc(s.updated_by) : ''}</dd>
            </dl></div>
          </div>` : ''}
        </div>
      </div>`;

    renderAttrs();
    renderMedia();
    bind();
  }

  function storageWarn(s) {
    if (Number(s.sold_count || 0) > 0 && Number(s.stock) <= 2) return alertBox('该规格已有成交且库存偏低；如需修正库存差异，请使用「库存盘点」而不是直接改库存。', 'warn');
    return '';
  }

  function renderAttrs() {
    const el = root.querySelector('#attr-rows');
    if (!el) return;
    el.innerHTML = st.attrs.map((a, i) => `<div class="row" style="gap:8px;flex-wrap:nowrap" data-attr="${i}">
      <input class="input input-sm" data-ak placeholder="属性名，如 颜色" value="${esc(a.k)}" style="flex:0 0 34%" />
      <input class="input input-sm" data-av placeholder="属性值，如 蓝色" value="${esc(a.v)}" style="flex:1" />
      <button class="top-btn" data-attr-del title="删除属性" aria-label="删除属性">${icon('trash', 15)}</button>
    </div>`).join('');
    el.querySelectorAll('[data-attr]').forEach(row => {
      const i = Number(row.dataset.attr);
      row.querySelector('[data-ak]').oninput = (e) => { st.attrs[i].k = e.target.value; };
      row.querySelector('[data-av]').oninput = (e) => { st.attrs[i].v = e.target.value; };
      row.querySelector('[data-attr-del]').onclick = () => {
        if (st.attrs.length <= 1) { st.attrs = [{ k: '', v: '' }]; } else { st.attrs.splice(i, 1); }
        renderAttrs();
      };
    });
  }

  function renderMedia() {
    const grid = root.querySelector('#media-grid');
    if (!grid) return;
    const byId = Object.fromEntries(st.media.map(m => [m.media_id, m]));
    grid.innerHTML = st.mediaIds.map((mid, idx) => {
      const m = byId[mid] || { media_id: mid, title: '' };
      return `<div class="evidence-item" style="position:relative;cursor:default">
        <img src="${mediaUrl(mid, { withToken: false })}" alt="${esc(m.title || '')}" onerror="this.style.opacity=.3" />
        <div class="ev-cap">${idx === 0 ? '封面' : '图 ' + (idx + 1)} · ${esc(m.title || mid)}</div>
        <button class="top-btn" data-mdel="${esc(mid)}" title="移除" style="position:absolute;top:4px;right:4px;background:rgba(255,255,255,.9);width:26px;height:26px" aria-label="移除图片">${icon('x', 13)}</button>
      </div>`;
    }).join('');
    const emptyEl = root.querySelector('#media-empty');
    if (emptyEl) emptyEl.classList.toggle('hidden', st.mediaIds.length > 0);
    grid.querySelectorAll('[data-mdel]').forEach(b => b.onclick = async () => {
      const mid = b.dataset.mdel;
      st.mediaIds = st.mediaIds.filter(x => x !== mid);
      renderMedia();
    });
  }

  function collectPayload() {
    const name = root.querySelector('#f-name').value.trim();
    const category = root.querySelector('#f-category').value.trim();
    const status = root.querySelector('#f-status').value;
    const priceCents = toCents(root.querySelector('#f-price').value);
    const stockVal = root.querySelector('#f-stock');
    const stock = parseInt(String(stockVal.value).trim(), 10);
    if (name.length < 2 || name.length > 60) return { error: '商品名称需为 2–60 个字' };
    if (!category) return { error: '请填写商品分类（1–12 个字）' };
    if (!Number.isFinite(priceCents) || priceCents <= 0) return { error: '价格必须为大于 0 的金额，最多两位小数（例如 30.00）' };
    if (!Number.isFinite(stock) || stock < 0) return { error: '库存必须为非负整数' };
    const attrs = attrsToObject();
    const payload = { name, category, attrs, price: priceCents, status, media_ids: st.mediaIds };
    if (isNew) payload.stock = stock;
    else if (stock !== Number(st.sku.stock) && !stockVal.disabled) payload.stock = stock;
    return { payload };
  }

  function bind() {
    root.querySelector('#add-attr').onclick = () => { st.attrs.push({ k: '', v: '' }); renderAttrs(); };

    const fMedia = root.querySelector('#f-media');
    if (fMedia) fMedia.onchange = async (e) => {
      const files = Array.from(e.target.files || []).slice(0, 9 - st.mediaIds.length);
      for (const f of files) {
        try {
          const res = await uploadMedia(f, { purpose: 'sku', title: f.name.replace(/\.[^.]+$/, '') });
          const m = res.media;
          st.media.push(m);
          st.mediaIds.push(m.media_id);
        } catch (err) { toastError(err); }
      }
      e.target.value = '';
      renderMedia();
    };

    const stocktakeBtn = root.querySelector('#start-stocktake');
    if (stocktakeBtn) stocktakeBtn.onclick = async () => {
      const ok = await confirmDialog({ title: '开始盘点', body: `将对「${esc(st.sku.name)}」创建一张待确认的盘点单，期初账面数量为 <b>${st.sku.stock}</b> 件。盘点期间若发生新的销售，提交时须按最新账面重新复点。`, okText: '开始盘点' });
      if (!ok) return;
      try {
        const res = await post('/api/merchant/stocktakes', { sku_id: st.sku.sku_id });
        location.hash = `#/merchant/stocktake/${res.stocktake_id}`;
      } catch (err) { toastError(err); }
    };

    const saveBtn = root.querySelector('#btn-save');
    saveBtn.onclick = async () => {
      if (st.saving) return;
      const { payload, error } = collectPayload();
      if (error) { toast(error, 'warn', 3200); return; }
      st.saving = true; saveBtn.disabled = true; const old = saveBtn.innerHTML; saveBtn.innerHTML = '<span class="spin"></span>保存中…';
      try {
        if (isNew) {
          const res = await post('/api/merchant/skus', payload);
          toast(res.message || '规格已发布', 'ok');
          location.hash = '#/merchant/skus';
        } else {
          payload.version = Number(st.sku.version || 1);
          const res = await put(`/api/merchant/skus/${encodeURIComponent(st.sku.sku_id)}`, payload);
          st.sku = res.sku;
          toast(res.message || '保存成功', 'ok', 3200);
          st.saving = false; saveBtn.disabled = false; saveBtn.innerHTML = old;
          try { st.inv = await get(`/api/merchant/skus/${encodeURIComponent(skuId)}/inventory`, { limit: 50 }); } catch (_) { /* ignore */ }
          render();
        }
      } catch (err) {
        st.saving = false; saveBtn.disabled = false; saveBtn.innerHTML = old;
        if (err.code === 'STALE_VERSION' && err.data && err.data.current) {
          const cur = err.data.current;
          openModal({
            title: '保存被拒绝：数据已被他人修改',
            body: `<div class="stack">
              ${alertBox('你页面加载后，该规格已被其他操作修改（版本号已递增）。为避免覆盖他人的修改，本次保存未生效。', 'warn')}
              <dl class="kv">
                <dt>页面版本</dt><dd>v${esc(st.sku.version || 1)}</dd>
                <dt>最新版本</dt><dd class="strong">v${esc(cur.version)}</dd>
                <dt>最新价格</dt><dd class="strong">${money(cur.price)}</dd>
                <dt>最新库存</dt><dd>${esc(cur.stock)} 件</dd>
                <dt>最新状态</dt><dd>${esc(cur.status_label || cur.status || '')}</dd>
              </dl>
              <div class="small muted">选择「载入最新数据」后，页面会刷新为最新版本，你可以核对后重新填写再保存。</div>
            </div>`,
            footer: `<button class="btn" data-modal-close>留在当前页面</button><button class="btn btn-primary" id="stale-reload">载入最新数据</button>`,
            onMount(el, close) {
              el.querySelector('#stale-reload').onclick = () => { close(); loadExisting(); };
            },
          });
        } else if (err.code === 'STOCK_EDIT_NOT_ALLOWED' && err.data && err.data.current) {
          toast('该规格已有成交记录，不能直接改写库存，请使用库存盘点', 'warn', 4200);
          st.sku = err.data.current;
          const stockEl = root.querySelector('#f-stock'); if (stockEl) stockEl.value = st.sku.stock;
        } else if (err.code === 'DUPLICATE_SPEC') {
          toast(err.message || '同款同规格已存在', 'warn', 3600);
        } else {
          toastError(err, '保存失败');
        }
      }
    };
  }
}
