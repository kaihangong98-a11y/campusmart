// 商家 · 盘点单详情：期初 + 期间变动 = 当前账面；按最新账面复点并记录差异
import { get, post } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, spinnerBlock, emptyBlock, alertBox, confirmDialog, fmtDt } from '../../ui.js';

export async function mount(root, ctx) {
  const stId = ctx.params.id;
  let d = null;
  let flash = null;

  async function load() {
    try { d = await get(`/api/merchant/stocktakes/${encodeURIComponent(stId)}`); render(); }
    catch (err) { root.innerHTML = `<div class="card card-pad">${emptyBlock('无法查看盘点单', err.message || '', 'alert', `<a class="btn btn-primary" href="#/merchant/stocktakes">返回盘点列表</a>`)}</div>`; }
  }

  function render() {
    const pending = d.status === 'pending';
    const ps = d.period_summary || {};
    root.innerHTML = `
      <div class="crumb"><a href="#/merchant/stocktakes">库存盘点</a> ${icon('arrow-right', 12)} <span class="mono">${esc(d.stocktake_id)}</span></div>
      <div class="detail-hero" style="margin-bottom:16px">
        <div class="dh-top">
          <h2 style="font-size:18px">盘点单</h2>
          ${pending ? badge('待确认', 'warn', 'dot') : badge('已确认', 'ok', 'dot')}
          <span class="dh-id">${esc(d.stocktake_id)}</span>
          <span class="spacer"></span>
          <button class="btn btn-sm" id="std-refresh">${icon('refresh', 14)} 刷新</button>
        </div>
        <div class="row small muted" style="margin-top:8px;gap:14px">
          <span>${icon('box', 13)} ${esc(d.sku_name || '')} · ${esc(d.attrs_text || '默认规格')}</span>
          <span>开始时间 ${esc(fmtDt(d.start_at))}</span>
          ${d.confirmed_at ? `<span>确认时间 ${esc(fmtDt(d.confirmed_at))} · ${esc(d.confirmed_by_name || '')}</span>` : ''}
        </div>
        <div class="amount-grid">
          <div class="amount-cell"><div class="ac-label">期初数量</div><div class="ac-val">${d.start_stock}</div></div>
          <div class="amount-cell"><div class="ac-label">期间净变动</div><div class="ac-val" style="color:${ps.net_change > 0 ? 'var(--ok)' : ps.net_change < 0 ? 'var(--danger)' : 'var(--ink)'}">${ps.net_change > 0 ? '+' : ''}${ps.net_change || 0}</div></div>
          <div class="amount-cell hl"><div class="ac-label">当前账面数量</div><div class="ac-val">${d.current_book}</div></div>
          <div class="amount-cell"><div class="ac-label">${pending ? '请填写实盘数量' : '实盘数量'}</div><div class="ac-val">${d.physical_qty === null || d.physical_qty === undefined ? '—' : d.physical_qty}</div></div>
          <div class="amount-cell ${d.diff ? (d.diff < 0 ? 'disc' : 'hl') : ''}"><div class="ac-label">${d.diff < 0 ? '盘亏' : d.diff > 0 ? '盘盈' : '差异'}</div><div class="ac-val">${d.diff === null || d.diff === undefined ? '—' : (d.diff > 0 ? '+' : '') + d.diff}</div></div>
        </div>
      </div>

      ${flash ? `<div style="margin-bottom:14px">${flash}</div>` : ''}
      ${pending ? alertBox(`盘点计算：期初 <b>${d.start_stock}</b> 件 ${ps.net_change >= 0 ? '+' : '−'} 期间变动 <b>${Math.abs(ps.net_change || 0)}</b> 件 = 当前账面 <b>${d.current_book}</b> 件。请到货架实物清点后填写「实盘数量」；差异不为 0 时必须填写原因（如柜台破损、丢失），系统会自动调整账面并写入盘亏/盘盈台账。`, 'info') : ''}

      <div class="grid grid-side">
        <div class="stack">
          ${pending ? `<div class="card">
            <div class="card-head"><h3>${icon('clipboard', 16)} 提交盘点结果</h3><span class="ch-sub">按当前账面 ${d.current_book} 件复点</span></div>
            <div class="card-body stack">
              <div class="form-grid">
                <div class="field"><label>实盘数量（实物清点结果）</label><input class="input" id="std-physical" inputmode="numeric" value="${d.current_book}" /><div class="hint">请填写实际清点到的可售数量（非负整数）。</div></div>
                <div class="field"><label>账面基准数量</label><input class="input" id="std-based" value="${d.current_book}" disabled /><div class="hint">提交时系统会再次校验账面是否变化；若盘点期间有新交易，会要求按最新账面重新复点。</div></div>
              </div>
              <div class="field"><label>差异原因（有差异时必填）</label><textarea class="textarea" id="std-reason" placeholder="例如：柜台展示样品破损一件 / 账实相符无需说明"></textarea></div>
              <div class="row">
                <button class="btn btn-primary btn-lg" id="std-submit">${icon('check', 17)} 确认盘点</button>
                <span class="small muted" id="std-preview"></span>
              </div>
              <div id="std-msg"></div>
            </div>
          </div>` : `<div class="card">
            <div class="card-head"><h3>${icon('check', 16)} 盘点结果</h3></div>
            <div class="card-body"><dl class="kv">
              <dt>期初数量</dt><dd>${d.start_stock} 件</dd>
              <dt>确认时账面</dt><dd>${d.book_before === null || d.book_before === undefined ? d.current_book : d.book_before} 件</dd>
              <dt>实盘数量</dt><dd>${d.physical_qty} 件</dd>
              <dt>差异</dt><dd class="strong">${d.diff === 0 ? '账实相符，无差异' : (d.diff < 0 ? `盘亏 ${Math.abs(d.diff)} 件` : `盘盈 ${d.diff} 件`)}</dd>
              <dt>原因说明</dt><dd>${esc(d.reason || '—')}</dd>
              <dt>调整台账</dt><dd>${d.movement_id ? `<span class="mono small">${esc(d.movement_id)}</span>（已写入库存变动记录）` : '无差异，未产生调整记录'}</dd>
              <dt>经办人</dt><dd>${esc(d.created_by_name || '—')} 创建 · ${esc(d.confirmed_by_name || '—')} 确认</dd>
            </dl></div>
          </div>`}

          <div class="card">
            <div class="card-head"><h3>盘点期间库存变动</h3><span class="ch-sub">销售 ${ps.sold_qty || 0} 件 · 回补 ${ps.restock_qty || 0} 件 · 共 ${ps.count || 0} 条</span></div>
            <div class="card-body" style="padding:0">
              ${(d.period_movements || []).length ? `<div class="table-wrap"><table class="tbl">
                <thead><tr><th>时间</th><th>类型</th><th class="num">变动</th><th>关联单据</th><th>说明</th><th>经办人</th></tr></thead>
                <tbody>${d.period_movements.map(m => `<tr>
                  <td class="small muted nowrap">${esc(fmtDt(m.created_at))}</td>
                  <td>${badge(m.type_label || m.type, m.qty > 0 ? 'ok' : 'warn')}</td>
                  <td class="num strong" style="color:${m.qty > 0 ? 'var(--ok)' : 'var(--danger)'}">${m.qty > 0 ? '+' : ''}${m.qty}</td>
                  <td class="mono small muted">${esc(m.ref_order_id || m.ref_line_id || '—')}</td>
                  <td class="small">${esc(m.note || '—')}</td>
                  <td class="small muted">${esc(m.operator_name || '—')}</td>
                </tr>`).join('')}</tbody></table></div>` : `<div class="card-body small muted">盘点开始后暂无新的库存变动。如果随后发生销售、退货入库或回补，会实时显示在这里，并在提交时用于校验。</div>`}
            </div>
          </div>
        </div>

        <div class="stack">
          <div class="card">
            <div class="card-head"><h3>盘点规则</h3></div>
            <div class="card-body small muted" style="line-height:1.75">
              · 盘点开始时的账面数量记为「期初数量」，之后的销售、回补、退货入库都算「期间变动」。<br/>
              · 提交盘点时必须按<b>最新账面</b>重新实物复点：如果页面打开后账面变了（例如又卖出一件），提交会被拦截并返回最新账面与期间变动。<br/>
              · 期间销售只在原销售时扣减一次；复点时以最新账面为基准，不会重复计入损耗。<br/>
              · 差异（盘亏/盘盈）提交后立即调整可售数量并留下台账；已确认的盘点单重复确认不会重复调整。
            </div>
          </div>
        </div>
      </div>`;

    const refresh = root.querySelector('#std-refresh');
    if (refresh) refresh.onclick = async () => { flash = null; await load(); toast('已刷新', 'ok', 1300); };

    if (pending) {
      const phInput = root.querySelector('#std-physical');
      const reasonInput = root.querySelector('#std-reason');
      const preview = root.querySelector('#std-preview');
      const paintPreview = () => {
        const v = parseInt(phInput.value.replace(/\D/g, ''), 10);
        if (!Number.isFinite(v)) { preview.textContent = ''; return; }
        const diff = v - Number(d.current_book);
        preview.innerHTML = diff === 0 ? '账实相符：不会调整库存' : diff < 0 ? `将记录 <b style="color:var(--danger)">盘亏 ${Math.abs(diff)} 件</b>，可售数量由 ${d.current_book} 调整为 ${v}` : `将记录 <b style="color:var(--ok)">盘盈 ${diff} 件</b>，可售数量由 ${d.current_book} 调整为 ${v}`;
      };
      phInput.oninput = paintPreview;
      paintPreview();
      const btn = root.querySelector('#std-submit');
      btn.onclick = async () => {
        const msgEl = root.querySelector('#std-msg');
        const physical = parseInt(phInput.value.replace(/\D/g, ''), 10);
        if (!Number.isFinite(physical) || physical < 0) { msgEl.innerHTML = alertBox('实盘数量必须为非负整数', 'warn'); return; }
        const reason = reasonInput.value.trim();
        const diff = physical - Number(d.current_book);
        if (diff !== 0 && reason.length < 2) { msgEl.innerHTML = alertBox('存在盘点差异，必须填写原因（至少 2 个字）后才能提交调整', 'warn'); reasonInput.focus(); return; }
        const ok = await confirmDialog({
          title: '确认提交盘点结果',
          body: diff === 0 ? '账实相符，本次提交不会调整库存。' : `将记录 <b>${diff < 0 ? '盘亏 ' + Math.abs(diff) + ' 件' : '盘盈 ' + diff + ' 件'}</b>，库存将由 ${d.current_book} 件调整为 <b>${physical}</b> 件。<br/>原因：${esc(reason)}`,
          okText: '确认提交', danger: diff < 0,
        });
        if (!ok) return;
        const old = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spin"></span>提交中…';
        try {
          const res = await post(`/api/merchant/stocktakes/${encodeURIComponent(stId)}/confirm`, { physical_qty: physical, based_on_book_qty: Number(d.current_book), reason });
          toast(res.message || '盘点已确认', 'ok', 3200);
          flash = null;
          await load();
        } catch (err) {
          btn.disabled = false; btn.innerHTML = old;
          if (err.code === 'STOCK_CHANGED' && err.data && err.data.stocktake) {
            d = err.data.stocktake;
            flash = alertBox(`盘点期间账面已变化：由 <b>${err.data.submitted_book_qty}</b> 件变为 <b>${d.current_book}</b> 件。已为你刷新最新账面与期间变动，请按最新账面重新实物复点后再提交（该期间销售不重复计入损耗）。`, 'warn');
            toast('账面数量已变化，请按最新账面重新复点', 'warn', 4200);
            render();
          } else {
            msgEl.innerHTML = alertBox(esc(err.message || '提交失败'), 'danger');
            toastError(err);
          }
        }
      };
    }
  }

  await load();
}
