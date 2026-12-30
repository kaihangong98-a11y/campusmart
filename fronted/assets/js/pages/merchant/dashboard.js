// 商家 · 店铺工作台
import { get } from '../../api.js';
import { esc, money, icon, stateBadge, badge, spinnerBlock, emptyBlock, fmtDt, fmtTime } from '../../ui.js';

export async function mount(root, ctx) {
  root.innerHTML = spinnerBlock();
  let d;
  try { d = await get('/api/merchant/dashboard'); }
  catch (err) { root.innerHTML = `<div class="card card-pad">${emptyBlock('工作台加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="ds-retry">重新加载</button>`)}</div>`; const b = root.querySelector('#ds-retry'); if (b) b.onclick = () => mount(root, ctx); return; }

  const st = d.stats || {};
  const store = d.store || {};
  root.innerHTML = `
    <div class="page-head">
      <div class="ph-titles">
        <div class="page-title">${esc(store.name || '')} · 店铺工作台</div>
        <div class="page-desc">${esc(store.campus || '')} · ${esc(store.pickup_point || '')} · 营业状态 ${esc(store.status_label || '')} · 今日 ${esc(d.today || '')}</div>
      </div>
      <div class="page-actions">
        <a class="btn" href="#/merchant/skus">${icon('box', 15)} 商品管理</a>
        <button class="btn btn-primary" data-go="new-sku">${icon('plus', 16)} 发布新规格</button>
      </div>
    </div>

    ${store.status !== 'open' ? `<div class="alert warn" style="margin-bottom:16px"><span class="a-ico">${icon('alert', 16)}</span><div>店铺当前为「${esc(store.status_label || '暂停营业')}」：买家无法将本店商品加入购物车或结算，但已有订单仍可继续交付与售后处理。</div></div>` : ''}

    <div class="grid grid-4" style="margin-bottom:16px">
      <a class="stat-card accent stat-link" href="#/merchant/orders?status=pending_delivery" style="text-decoration:none;color:inherit">
        <div class="st-label">待交付子单</div><div class="st-value">${st.pending_suborders ?? 0}</div><div class="st-sub">待交付订单行 ${st.pending_lines ?? 0} 行 · 今日新增 ${st.today_suborders ?? 0} 单</div>
        <div class="st-ico">${icon('clipboard', 18)}</div>
      </a>
      <a class="stat-card stat-link" href="#/merchant/after-sales?status=pending_review" style="text-decoration:none;color:inherit">
        <div class="st-label">待处理售后</div><div class="st-value">${st.pending_after_sales ?? 0}</div><div class="st-sub">待审核 / 待收货 / 待退款</div>
        <div class="st-ico">${icon('refund', 18)}</div>
      </a>
      <a class="stat-card ${st.failed_refunds ? 'danger' : 'ok'} stat-link" href="#/merchant/refunds?status=failed" style="text-decoration:none;color:inherit">
        <div class="st-label">失败的退款</div><div class="st-value">${st.failed_refunds ?? 0}</div><div class="st-sub">${st.failed_refunds ? '需重试退款，期间净额不冲减' : '暂无失败退款'}</div>
        <div class="st-ico">${icon('wallet', 18)}</div>
      </a>
      <a class="stat-card violet stat-link" href="#/merchant/skus" style="text-decoration:none;color:inherit">
        <div class="st-label">在售规格</div><div class="st-value">${st.skus_on_sale ?? 0}</div><div class="st-sub">共 ${st.skus_total ?? 0} 个规格 · 今日待交付 ${st.today_pending ?? 0} 单</div>
        <div class="st-ico">${icon('box', 18)}</div>
      </a>
    </div>

    <div class="grid grid-side">
      <div class="stack">
        <div class="card">
          <div class="card-head"><h3>${icon('clock', 16)} 最近待交付子单</h3><span class="ch-sub">付款后进入待交付，请核对取货凭证与清单后交付</span>
            <div class="ch-right"><a class="btn btn-sm btn-soft" href="#/merchant/orders?status=pending_delivery">全部待交付 ${icon('arrow-right', 13)}</a></div>
          </div>
          <div class="card-body" style="padding:0">
            ${(d.recent_pending || []).length ? `<div class="table-wrap"><table class="tbl">
              <thead><tr><th>子单号</th><th>买家</th><th>交付方式</th><th class="num">本店实付</th><th>行数</th><th>支付时间</th><th>状态</th><th></th></tr></thead>
              <tbody>${d.recent_pending.map(s => `<tr>
                <td class="mono small">${esc(s.sub_id)}</td>
                <td>${esc(s.buyer_name || '')}</td>
                <td>${s.delivery_mode === 'delivery' ? '送货到楼' : '校园自提'}</td>
                <td class="num strong">${money(s.paid_amount)}</td>
                <td>${s.line_count}</td>
                <td class="small muted">${esc(fmtDt(s.pay_time))}</td>
                <td>${stateBadge('sub', s.fulfill_status, s.fulfill_status_label)}</td>
                <td class="right"><a class="btn btn-sm btn-primary" href="#/merchant/suborder/${esc(s.sub_id)}">去交付</a></td>
              </tr>`).join('')}</tbody></table></div>` : emptyBlock('暂无待交付子单', '买家付款后，子单会出现在这里', 'clipboard')}
          </div>
        </div>
      </div>

      <div class="stack">
        <div class="card">
          <div class="card-head"><h3>${icon('alert', 16)} 低库存预警</h3><span class="ch-sub">可售 ≤ 2 件</span></div>
          <div class="card-body">
            ${(d.low_stock || []).length ? `<div class="stack" style="gap:8px">${d.low_stock.map(s => `
              <div class="row-between" style="gap:8px">
                <div style="min-width:0"><div class="strong small" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(s.name)}</div><div class="small muted">${esc(s.attrs_text || '')} · ${money(s.price)}</div></div>
                <div class="row" style="gap:6px;flex:none">${badge(s.stock > 0 ? `余 ${s.stock}` : '已售罄', s.stock > 0 ? 'warn' : 'danger')}<a class="btn btn-sm" href="#/merchant/sku/${esc(s.sku_id)}">处理</a></div>
              </div>`).join('')}</div>` : `<div class="muted small">库存充足，暂无低库存规格。</div>`}
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>快捷入口</h3></div>
          <div class="card-body stack" style="gap:8px">
            <a class="btn btn-soft" href="#/merchant/stocktakes" style="justify-content:flex-start">${icon('chart', 16)} 库存盘点（盘亏/盘盈留痕）</a>
            <a class="btn btn-soft" href="#/merchant/after-sales" style="justify-content:flex-start">${icon('refund', 16)} 售后处理（审核 / 收货 / 退款）</a>
            <a class="btn btn-soft" href="#/merchant/orders" style="justify-content:flex-start">${icon('clipboard', 16)} 全部订单与交付</a>
            <a class="btn btn-soft" href="#/merchant/refunds" style="justify-content:flex-start">${icon('wallet', 16)} 退款记录与重试</a>
          </div>
        </div>
        <div class="card">
          <div class="card-head"><h3>经营规则提示</h3></div>
          <div class="card-body small muted" style="line-height:1.75">
            · 改价只影响新订单，历史订单保留成交时快照；旧编辑页提交会因版本号过期被拒绝。<br/>
            · 备货期间清单变化（如某行缺货撤销）后，旧页面不能交付，需刷新确认剩余行。<br/>
            · 已交付的订单行不能缺货撤销，应引导买家申请售后。
          </div>
        </div>
      </div>
    </div>`;

  root.querySelector('[data-go="new-sku"]').onclick = () => { location.hash = '#/merchant/sku/new'; };
}
