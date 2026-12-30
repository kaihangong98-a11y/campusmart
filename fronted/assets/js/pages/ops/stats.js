// 平台运营 · 数据与统计：数据规模核验、导入批次、履约统计、审计日志
import { get } from '../../api.js';
import { esc, money, icon, toast, toastError, badge, stateBadge, spinnerBlock, emptyBlock, alertBox, fmtDt, fmtDtSec, fmtDate, todayStr } from '../../ui.js';

const OBJ_TYPES = [
  ['', '全部对象'],
  ['order', '订单（主单）'],
  ['order_line', '订单行'],
  ['sub_order', '子单'],
  ['refund', '退款单'],
  ['after_sale', '售后单'],
  ['sku', '商品规格'],
  ['store', '店铺'],
  ['clock', '业务时钟'],
  ['media', '媒体文件'],
  ['user', '用户'],
];
const OBJ_LABELS = Object.fromEntries(OBJ_TYPES.filter(([k]) => k));
const AUDIT_LABELS = {
  submit: '提交订单', pay: '支付成功', pay_fail: '支付失败', close: '关闭订单', cancel_line: '缺货撤销行', deliver: '交付核销', deliver_suborder: '子单交付',
  create: '创建', update: '更新', sku_create: '发布规格', sku_update: '修改规格', create_demo: '生成演示规格',
  apply: '买家申请售后', review: '商家审核售后', review_approve: '商家同意退货', review_reject: '商家拒绝申请',
  appeal: '买家申请平台复核', ops_overturn: '平台改判同意退货', ops_uphold: '平台维持拒绝',
  buyer_return_shipped: '买家标记已寄回', receive: '商家确认收货验收', refund: '商家发起退款', refund_success: '退款成功', refund_failed: '退款失败', retry_refund: '重试退款',
  status_change: '店铺状态变更', set_clock: '调整业务时钟', stocktake_start: '开始盘点', stocktake_confirm: '提交盘点',
};

export async function mount(root, ctx) {
  let scale = null;
  let ful = null;
  let aud = null;
  const fstate = { store_id: '', date_from: '', date_to: '' };
  const astate = { obj_type: '', limit: 50 };

  async function loadAll() {
    root.innerHTML = spinnerBlock('正在核验数据规模…');
    try {
      const [s, f, a] = await Promise.all([
        get('/api/ops/stats/data-scale'),
        get('/api/ops/stats/fulfillment', { store_id: fstate.store_id || undefined, date_from: fstate.date_from || undefined, date_to: fstate.date_to || undefined }),
        get('/api/ops/audit', { obj_type: astate.obj_type || undefined, limit: astate.limit }),
      ]);
      scale = s; ful = f; aud = a;
      if (!fstate.date_from && f.params) { fstate.date_from = f.params.date_from; fstate.date_to = f.params.date_to; }
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('统计数据加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="st-retry">重新加载</button>`)}</div>`;
      const b = root.querySelector('#st-retry');
      if (b) b.onclick = loadAll;
    }
  }

  async function reloadFul() {
    try {
      ful = await get('/api/ops/stats/fulfillment', { store_id: fstate.store_id || undefined, date_from: fstate.date_from || undefined, date_to: fstate.date_to || undefined });
      render();
    } catch (err) { toastError(err); }
  }
  async function reloadAud() {
    try {
      aud = await get('/api/ops/audit', { obj_type: astate.obj_type || undefined, limit: astate.limit });
      render();
    } catch (err) { toastError(err); }
  }

  function render() {
    const c = (scale && scale.counts) || {};
    const batches = (scale && scale.import_batches) || [];
    const byBatch = (scale && scale.orders_by_batch) || {};
    const fp = (ful && ful.params) || {};
    const fs = (ful && ful.summary) || {};
    const frows = (ful && ful.rows) || [];
    const peak = fs.peak_pending;
    const maxRows = 300;
    const shownRows = frows.length > maxRows ? frows.slice(0, maxRows) : frows;
    const auditItems = (aud && aud.items) || [];

    root.innerHTML = `
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">数据与统计</div>
          <div class="page-desc">以订单为主要计数单位核验数据库规模（相同记录的备份、缓存键与重复副本不计入）；履约统计按支付日与店铺比较待交付量；审计日志记录关键状态流转。</div>
        </div>
        <div class="page-actions">
          <button class="btn" id="st-refresh">${icon('refresh', 15)} 刷新全部</button>
        </div>
      </div>

      <div class="grid grid-4" style="margin-bottom:16px">
        <div class="stat-card"><div class="st-label">订单 / 已支付</div><div class="st-value">${c.orders ?? 0} <span class="muted" style="font-size:14px;font-weight:500">/ ${c.paid_orders ?? 0}</span></div><div class="st-sub">订单行 ${c.order_lines ?? 0} · 子单 ${c.sub_orders ?? 0}</div><div class="st-ico">${icon('receipt', 18)}</div></div>
        <div class="stat-card ok"><div class="st-label">退款记录 / 成功退款</div><div class="st-value">${c.refunds ?? 0} <span class="muted" style="font-size:14px;font-weight:500">/ ${c.refunds_success ?? 0}</span></div><div class="st-sub">失败退款不冲减净额</div><div class="st-ico">${icon('refund', 18)}</div></div>
        <div class="stat-card accent"><div class="st-label">售后单</div><div class="st-value">${c.after_sales ?? 0}</div><div class="st-sub">含审核、退货、复核与退款全流程</div><div class="st-ico">${icon('shield', 18)}</div></div>
        <div class="stat-card hl"><div class="st-label">库存台账流水</div><div class="st-value">${c.stock_movements ?? 0}</div><div class="st-sub">期初 + 期间变动 = 当前账面</div><div class="st-ico">${icon('box', 18)}</div></div>
      </div>

      <div class="grid grid-side" style="margin-bottom:16px">
        <div class="card">
          <div class="card-head"><h3>${icon('box', 16)} 全量集合计数</h3><span class="ch-sub">MongoDB 各集合文档数</span></div>
          <div class="card-body">
            <div class="grid grid-3" style="gap:10px 18px">
              <div class="row-between"><span class="small muted">注册用户 users</span><span class="strong mono">${c.users ?? 0}</span></div>
              <div class="row-between"><span class="small muted">商品规格 skus</span><span class="strong mono">${c.skus ?? 0}</span></div>
              <div class="row-between"><span class="small muted">店铺 stores</span><span class="strong mono">${c.stores ?? 0}</span></div>
              <div class="row-between"><span class="small muted">媒体文件 media</span><span class="strong mono">${c.media ?? 0}</span></div>
              <div class="row-between"><span class="small muted">通知 notifications</span><span class="strong mono">${c.notifications ?? 0}</span></div>
              <div class="row-between"><span class="small muted">审计日志 audit_logs</span><span class="strong mono">${c.audit_logs ?? 0}</span></div>
              <div class="row-between"><span class="small muted">订单 orders</span><span class="strong mono">${c.orders ?? 0}</span></div>
              <div class="row-between"><span class="small muted">订单行 order_lines</span><span class="strong mono">${c.order_lines ?? 0}</span></div>
              <div class="row-between"><span class="small muted">子单 sub_orders</span><span class="strong mono">${c.sub_orders ?? 0}</span></div>
            </div>
            <div class="small muted" style="margin-top:12px">${esc((scale && scale.note) || '')}</div>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>${icon('chart', 16)} 订单批次分布</h3><span class="ch-sub">历史导入批次与现场新建数据按 batch 区分</span></div>
          <div class="card-body" style="padding:0">
            ${Object.keys(byBatch).length ? `<div class="table-wrap"><table class="tbl">
              <thead><tr><th>批次 batch</th><th class="num">订单数</th><th class="num">已支付金额</th></tr></thead>
              <tbody>${Object.entries(byBatch).sort((a, b) => b[1].orders - a[1].orders).map(([k, v]) => `<tr>
                <td>${k === 'live' ? badge('live 现场数据', 'info') : badge(k, 'violet')}</td>
                <td class="num strong">${v.orders ?? 0}</td>
                <td class="num">${money(v.paid_amount ?? 0)}</td>
              </tr>`).join('')}</tbody>
            </table></div>` : emptyBlock('暂无订单数据', '', 'receipt')}
          </div>
        </div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><h3>${icon('file', 16)} 历史导入批次</h3><span class="ch-sub">${batches.length} 个批次 · expected / inserted / rejected 用于核验导入规模与拒绝原因</span></div>
        <div class="card-body" style="padding:0">
          ${batches.length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>批次编号</th><th>类型 / 说明</th><th>参数</th><th class="num">预期</th><th class="num">写入</th><th class="num">拒绝</th><th>拒绝原因</th><th class="num">耗时</th><th>导入时间</th></tr></thead>
            <tbody>${batches.map(b => `<tr>
              <td class="mono small">${esc(b.batch_id)}</td>
              <td><div class="strong">${esc(b.kind || '—')}</div><div class="small muted">${esc(b.description || '')}</div></td>
              <td class="small mono" style="max-width:220px;word-break:break-all">${esc(b.params ? JSON.stringify(b.params) : '—')}</td>
              <td class="num">${b.expected ?? '—'}</td>
              <td class="num strong">${b.inserted ?? '—'}</td>
              <td class="num">${b.rejected ?? 0}</td>
              <td class="small">${(b.reasons || []).length ? (b.reasons || []).slice(0, 4).map(r => `<div>${esc(typeof r === 'string' ? r : JSON.stringify(r))}</div>`).join('') + ((b.reasons || []).length > 4 ? `<div class="muted">… 共 ${b.reasons.length} 条</div>` : '') : '<span class="muted">—</span>'}</td>
              <td class="num small">${b.duration_ms != null ? b.duration_ms + ' ms' : '—'}</td>
              <td class="small muted">${esc(fmtDt(b.created_at))}</td>
            </tr>`).join('')}</tbody>
          </table></div>` : `<div class="card-body"><div class="small muted">尚无导入批次记录（当前数据由种子脚本直接生成或为现场新建数据）。</div></div>`}
        </div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="card-head"><h3>${icon('clipboard', 16)} 履约统计（按支付日 × 店铺）</h3><span class="ch-sub">${esc(fp.date_from || '—')} 至 ${esc(fp.date_to || '—')} · 共 ${fp.days ?? fs.days ?? 0} 天</span></div>
        <div class="card-body">
          <div class="filter-bar" style="margin-bottom:14px">
            <div class="field">
              <label>店铺</label>
              <select class="input input-sm" id="st-store">
                <option value="">全部店铺</option>
                ${((ful && ful.stores) || []).map(s => `<option value="${esc(s.store_id)}" ${fstate.store_id === s.store_id ? 'selected' : ''}>${esc(s.name || s.store_id)}</option>`).join('')}
              </select>
            </div>
            <div class="field"><label>支付开始日期</label><input type="date" class="input input-sm" id="st-from" value="${esc(fstate.date_from)}" /></div>
            <div class="field"><label>支付结束日期</label><input type="date" class="input input-sm" id="st-to" value="${esc(fstate.date_to)}" /></div>
            <button class="btn btn-primary" id="st-ful-query">${icon('search', 15)} 查询</button>
            <button class="btn" id="st-ful-reset">重置</button>
          </div>

          <div class="grid grid-4" style="margin-bottom:14px">
            <div class="stat-card"><div class="st-label">子单总数</div><div class="st-value">${fs.suborders ?? 0}</div><div class="st-sub">实收合计 ${money(fs.paid || 0)}</div></div>
            <div class="stat-card hl"><div class="st-label">待交付子单</div><div class="st-value">${fs.pending_delivery ?? 0}</div><div class="st-sub">日均 ${fs.avg_pending_per_day ?? 0}${peak ? ` · 峰值 ${peak.pending_delivery}（${esc(peak.date)} · ${esc(peak.store_name || peak.store_id)}）` : ''}</div></div>
            <div class="stat-card ok"><div class="st-label">已交付</div><div class="st-value">${fs.delivered ?? 0}</div><div class="st-sub">已核销交付的子单</div></div>
            <div class="stat-card accent"><div class="st-label">已取消（缺货撤销）</div><div class="st-value">${fs.cancelled ?? 0}</div><div class="st-sub">按行退款并回补库存</div></div>
          </div>

          ${frows.length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>支付日</th><th>店铺</th><th class="num">子单数</th><th class="num">待交付</th><th class="num">已交付</th><th class="num">已取消</th><th class="num">其他</th><th class="num">实付金额</th></tr></thead>
            <tbody>${shownRows.map(r => `<tr>
              <td class="small mono">${esc(r.date)}</td>
              <td>${esc(r.store_name || r.store_id)}</td>
              <td class="num">${r.total}</td>
              <td class="num strong" style="${r.pending_delivery > 0 ? 'color:var(--warn-600, var(--brand-600))' : ''}">${r.pending_delivery}</td>
              <td class="num">${r.delivered}</td>
              <td class="num">${r.cancelled}</td>
              <td class="num">${r.other}</td>
              <td class="num">${money(r.paid)}</td>
            </tr>`).join('')}</tbody>
          </table></div>
          ${frows.length > maxRows ? `<div class="small muted" style="margin-top:8px">仅展示前 ${maxRows} 行（共 ${frows.length} 行），请缩小日期范围或选择单个店铺。</div>` : ''}` : `<div class="small muted">该区间暂无子单数据。</div>`}
        </div>
      </div>

      <div class="card">
        <div class="card-head"><h3>${icon('file', 16)} 审计日志</h3><span class="ch-sub">共 ${aud && aud.total != null ? aud.total : 0} 条 · 最近 ${auditItems.length} 条</span></div>
        <div class="card-body">
          <div class="filter-bar" style="margin-bottom:14px">
            <div class="field">
              <label>对象类型</label>
              <select class="input input-sm" id="st-obj">
                ${OBJ_TYPES.map(([v, l]) => `<option value="${v}" ${astate.obj_type === v ? 'selected' : ''}>${l}</option>`).join('')}
              </select>
            </div>
            <div class="field" style="max-width:120px">
              <label>条数</label>
              <select class="input input-sm" id="st-limit">
                ${[50, 100, 200].map(n => `<option value="${n}" ${Number(astate.limit) === n ? 'selected' : ''}>最近 ${n} 条</option>`).join('')}
              </select>
            </div>
            <button class="btn btn-primary" id="st-aud-query">${icon('search', 15)} 查询</button>
          </div>
          ${auditItems.length ? `<div class="table-wrap"><table class="tbl">
            <thead><tr><th>时间</th><th>对象</th><th>动作</th><th>状态变化</th><th>操作人</th><th>原因 / 备注</th></tr></thead>
            <tbody>${auditItems.map(g => `<tr>
              <td class="small" style="white-space:nowrap">${esc(fmtDtSec(g.at))}</td>
              <td class="small"><span class="tag">${esc(OBJ_LABELS[g.obj_type] || g.obj_type || '—')}</span><div class="mono small muted" style="margin-top:3px">${esc(g.obj_id || '')}</div></td>
              <td class="small">${esc(AUDIT_LABELS[g.action] || g.action || '—')}<div class="small muted mono">${esc(g.action || '')}</div></td>
              <td class="small">${g.from_status || g.to_status ? `${esc(g.from_status || '—')} → ${esc(g.to_status || '—')}` : '<span class="muted">—</span>'}</td>
              <td class="small">${esc(g.operator_name || '系统')}<div class="small muted">${esc((({ buyer: '买家', merchant: '商家', ops: '平台运营' })[g.role] || g.role || ''))}</div></td>
              <td class="small">${esc(g.reason || '—')}${g.extra ? `<div class="small muted mono" style="max-width:320px;word-break:break-all">${esc(JSON.stringify(g.extra))}</div>` : ''}</td>
            </tr>`).join('')}</tbody>
          </table></div>` : emptyBlock('暂无审计日志', '', 'file')}
        </div>
      </div>`;

    bindEvents();
  }

  function bindEvents() {
    const r = root.querySelector('#st-refresh');
    if (r) r.onclick = async () => { await loadAll(); toast('已刷新', 'ok', 1200); };

    const q = root.querySelector('#st-ful-query');
    if (q) q.onclick = () => {
      fstate.store_id = root.querySelector('#st-store').value;
      fstate.date_from = root.querySelector('#st-from').value;
      fstate.date_to = root.querySelector('#st-to').value;
      reloadFul();
    };
    const rz = root.querySelector('#st-ful-reset');
    if (rz) rz.onclick = () => {
      fstate.store_id = ''; fstate.date_from = ''; fstate.date_to = '';
      reloadFul();
    };
    const qa = root.querySelector('#st-aud-query');
    if (qa) qa.onclick = () => {
      astate.obj_type = root.querySelector('#st-obj').value;
      astate.limit = parseInt(root.querySelector('#st-limit').value, 10) || 50;
      reloadAud();
    };
  }

  await loadAll();
}
