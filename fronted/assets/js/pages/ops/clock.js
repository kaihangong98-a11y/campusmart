// 平台运营 · 业务时钟：把业务时间固定到指定时刻或偏移若干小时，用于跨日退款、截止时点对账等场景复现
import { get, post } from '../../api.js';
import { store } from '../../store.js';
import { esc, icon, toast, toastError, badge, spinnerBlock, emptyBlock, alertBox, confirmDialog, fmtDt, fmtDtSec } from '../../ui.js';

const TZ = 'Asia/Shanghai';
function partsOf(date) {
  const p = {};
  new Intl.DateTimeFormat('zh-CN', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(date).forEach(x => { p[x.type] = x.value; });
  return p;
}
function toLocalInput(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const p = partsOf(d);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
}
function localInputToIso(v) {
  if (!v) return '';
  const d = new Date(`${v}:00+08:00`);
  return Number.isNaN(d.getTime()) ? '' : d.toISOString();
}
function localInputPlus(v, deltaMs) {
  const iso = localInputToIso(v);
  if (!iso) return '';
  return toLocalInput(new Date(new Date(iso).getTime() + deltaMs).toISOString());
}
function dateStrOf(date) {
  const p = partsOf(date);
  return `${p.year}-${p.month}-${p.day}`;
}

export async function mount(root, ctx) {
  let d = null;
  let tick = null;

  function stopTick() {
    if (tick) { clearInterval(tick); tick = null; }
  }

  // 每秒刷新时钟显示：真实/偏移模式随时间推进；固定模式保持不变（只更新服务器真实时间）
  function startTick() {
    stopTick();
    if (!d) return;
    const fixed = (d.mode || 'real') === 'fixed';
    const baseBiz = new Date(d.now).getTime();
    const baseSrv = new Date(d.server_now || d.now).getTime();
    const t0 = Date.now();
    const elBiz = root.querySelector('#ck-now');
    const elSrv = root.querySelector('#ck-server-now');
    if (!elBiz) return;
    tick = setInterval(() => {
      if (!elBiz.isConnected) { stopTick(); return; }
      const elapsed = Date.now() - t0;
      elBiz.textContent = fmtDtSec(new Date(fixed ? baseBiz : baseBiz + elapsed).toISOString());
      if (elSrv && elSrv.isConnected) elSrv.textContent = fmtDtSec(new Date(baseSrv + elapsed).toISOString());
    }, 1000);
  }

  async function load(silent = false) {
    stopTick();
    if (!silent) root.innerHTML = spinnerBlock('正在读取业务时钟…');
    try {
      d = await get('/api/ops/clock');
      render();
    } catch (err) {
      root.innerHTML = `<div class="card card-pad">${emptyBlock('业务时钟加载失败', err.message || '', 'alert', `<button class="btn btn-primary" id="ck-retry">重新加载</button>`)}</div>`;
      const b = root.querySelector('#ck-retry');
      if (b) b.onclick = () => load();
    }
  }

  function render() {
    const mode = d.mode || 'real';
    const virtual = mode !== 'real';
    const now = new Date(d.now);
    const fixedInput = d.fixed_at ? toLocalInput(d.fixed_at) : toLocalInput(d.now);
    const offsetHours = (Number(d.offset_seconds || 0) / 3600);

    root.innerHTML = `
      <div class="page-head">
        <div class="ph-titles">
          <div class="page-title">业务时钟</div>
          <div class="page-desc">业务时钟决定订单支付时间、退款发生时间（业务日）、对账统计时点与统计默认日期。可临时固定到某一时刻或偏移若干小时，用于复现「当日支付、次日退款」以及「按统计时点截止」的对账场景；调整后新产生的业务记录按模拟时间写入，已有记录不变。</div>
        </div>
        <div class="page-actions">
          <button class="btn" id="ck-refresh">${icon('refresh', 15)} 刷新</button>
        </div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <div class="card-body">
          <div class="row-between" style="flex-wrap:wrap;gap:14px">
            <div>
              <div class="small muted">当前业务时间（UTC+8）</div>
              <div class="mono" id="ck-now" style="font-size:28px;font-weight:700;letter-spacing:.5px;margin-top:4px">${esc(fmtDtSec(d.now))}</div>
              <div class="row small muted" style="margin-top:6px;gap:10px;flex-wrap:wrap">
                <span>${badge(mode === 'real' ? '真实时间' : mode === 'fixed' ? '固定到指定时刻' : '偏移模式', mode === 'real' ? 'ok' : 'violet', 'dot')}</span>
                ${mode === 'fixed' && d.fixed_at ? `<span>固定于 ${esc(fmtDt(d.fixed_at))}</span>` : ''}
                ${mode === 'offset' ? `<span>偏移 ${esc(String(d.offset_seconds))} 秒（${offsetHours >= 0 ? '+' : ''}${offsetHours} 小时）</span>` : ''}
              </div>
            </div>
            <div class="stack" style="gap:4px;min-width:240px">
              <div class="small muted">服务器真实时间：<span class="mono" id="ck-server-now">${esc(fmtDtSec(d.server_now))}</span></div>
              <div class="small muted">最近调整：${esc(d.updated_by || '—')}${d.updated_at ? ' · ' + esc(fmtDt(d.updated_at)) : ''}</div>
              <div class="small muted">时区口径：${esc(d.timezone || 'UTC+8')}</div>
            </div>
          </div>
        </div>
      </div>

      ${virtual ? `<div style="margin-bottom:16px">${alertBox(`业务时钟当前处于模拟状态（${mode === 'fixed' ? '固定时间 ' + esc(fmtDt(d.fixed_at)) : '偏移 ' + esc(String(d.offset_seconds)) + ' 秒'}）。新产生的支付、退款、交付将按模拟时间记账；验收完成后建议恢复真实时间。`, 'violet')}</div>` : ''}

      <div class="grid grid-3">
        <div class="card">
          <div class="card-head"><h3>${icon('clock', 16)} 固定到指定时刻</h3></div>
          <div class="card-body stack" style="gap:10px">
            <div class="small muted">把业务时间固定为某个具体时刻（按 UTC+8 解释），不论真实时间如何流逝，业务时间保持不动。</div>
            <div class="field">
              <label>模拟时刻（UTC+8）</label>
              <input type="datetime-local" class="input" id="ck-fixed" value="${esc(fixedInput)}" />
            </div>
            <div class="row" style="gap:6px;flex-wrap:wrap">
              <button class="btn btn-sm btn-soft" data-preset="now">当前业务时间</button>
              <button class="btn btn-sm btn-soft" data-preset="next-day">+1 天</button>
              <button class="btn btn-sm btn-soft" data-preset="next-10">次日 10:00</button>
              <button class="btn btn-sm btn-soft" data-preset="next-00">次日 00:00</button>
            </div>
            <div class="row" style="gap:6px;flex-wrap:wrap">
              <button class="btn btn-sm" data-preset="today-23-59">今天 23:59</button>
              <button class="btn btn-sm" data-preset="next-23-59">明天 23:59</button>
            </div>
            <button class="btn btn-primary" id="ck-fixed-apply">${icon('check', 15)} 应用固定时间</button>
            <div class="small muted">适用场景：把时间调到「次日」，再让商家撤销缺货或确认退货退款，用于验证跨日退款与「当日支付、次日退款」的对账口径。</div>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h3>${icon('swap', 16)} 偏移若干小时</h3></div>
          <div class="card-body stack" style="gap:10px">
            <div class="small muted">业务时间 = 服务器真实时间 + 偏移量，时间会继续正常流逝。</div>
            <div class="field">
              <label>偏移小时数（可为小数或负数）</label>
              <input type="number" class="input" id="ck-offset" step="0.5" value="${offsetHours}" placeholder="例如 24 表示快 1 天，-12 表示慢 12 小时" />
            </div>
            <div class="row" style="gap:6px;flex-wrap:wrap">
              <button class="btn btn-sm btn-soft" data-offset="1">+1 小时</button>
              <button class="btn btn-sm btn-soft" data-offset="12">+12 小时</button>
              <button class="btn btn-sm btn-soft" data-offset="24">+1 天</button>
              <button class="btn btn-sm btn-soft" data-offset="-24">−1 天</button>
            </div>
            <button class="btn btn-primary" id="ck-offset-apply">${icon('check', 15)} 应用偏移</button>
            <div class="small muted">偏移量为 0 等价于恢复真实时间。</div>
          </div>
        </div>

        <div class="card">
          <div class="card-head"><h3>${icon('refresh', 16)} 恢复真实时间</h3></div>
          <div class="card-body stack" style="gap:10px">
            <div class="small muted">清除固定时刻与偏移量，业务时间与服务器真实时间一致。建议在验收或演示结束后恢复。</div>
            <div class="small">${mode === 'real' ? badge('当前已是真实时间', 'ok', 'dot') : badge('当前为模拟时间', 'violet', 'dot')}</div>
            <button class="btn btn-danger-soft" id="ck-real" ${mode === 'real' ? 'disabled' : ''}>${icon('refresh', 15)} 恢复真实时间</button>
            <div class="small muted">恢复后不会修改已生成订单、退款与台账的业务时间；仅影响之后新产生的记录与统计默认值。</div>
          </div>
        </div>
      </div>

      <div class="card" style="margin-top:16px">
        <div class="card-head"><h3>${icon('info', 16)} 调整记录说明</h3></div>
        <div class="card-body small muted" style="line-height:1.8">
          · 业务时钟由数据库 settings 集合的 clock 文档持久化（fixed_at / offset_seconds / updated_by / updated_at），服务重启后仍生效。<br/>
          · 每次调整都会写入审计日志（对象类型 clock，动作 set_clock），记录调整前后业务时间。<br/>
          · 固定模式（fixed）：业务时间停在指定时刻；偏移模式（offset）：真实时间 + 偏移秒数；真实模式（real）：无模拟。<br/>
          · 对账的截止时点（cutoff）独立于业务时钟，可在分店对账页单独指定，用于复算任一时刻的累计退款与净额。
        </div>
      </div>`;

    const fixedEl = root.querySelector('#ck-fixed');
    const offsetEl = root.querySelector('#ck-offset');

    root.querySelectorAll('[data-preset]').forEach(b => b.onclick = () => {
      const base = new Date(d.now);
      const key = b.dataset.preset;
      const p = partsOf(base);
      const tomorrow = dateStrOf(new Date(base.getTime() + 86400e3));
      const today = `${p.year}-${p.month}-${p.day}`;
      if (key === 'now') fixedEl.value = toLocalInput(d.now);
      else if (key === 'next-day') fixedEl.value = localInputPlus(toLocalInput(d.now), 86400e3);
      else if (key === 'next-10') fixedEl.value = `${tomorrow}T10:00`;
      else if (key === 'next-00') fixedEl.value = `${tomorrow}T00:00`;
      else if (key === 'today-23-59') fixedEl.value = `${today}T23:59`;
      else if (key === 'next-23-59') fixedEl.value = `${tomorrow}T23:59`;
    });

    root.querySelectorAll('[data-offset]').forEach(b => b.onclick = () => {
      const cur = Number(offsetEl.value || 0);
      offsetEl.value = String(Math.round((cur + Number(b.dataset.offset)) * 100) / 100);
    });

    root.querySelector('#ck-fixed-apply').onclick = async (e) => {
      const v = fixedEl.value;
      if (!v) { toast('请选择要固定的时刻', 'warn'); return; }
      const iso = localInputToIso(v);
      if (!iso) { toast('时间格式不正确', 'warn'); return; }
      const ok = await confirmDialog({ title: '应用固定业务时间', body: `业务时间将被固定为 <b>${esc(fmtDt(iso))}</b>（UTC+8）。之后新产生的支付、退款与交付都按该时间记录，直到恢复真实时间或重新调整。`, okText: '确认应用' });
      if (!ok) return;
      await apply(e.currentTarget, { mode: 'fixed', value: iso });
    };

    root.querySelector('#ck-offset-apply').onclick = async (e) => {
      const h = Number(offsetEl.value);
      if (!Number.isFinite(h)) { toast('请输入有效的偏移小时数', 'warn'); return; }
      const seconds = Math.round(h * 3600);
      const ok = await confirmDialog({ title: '应用业务时间偏移', body: seconds === 0 ? '偏移量为 0，将恢复为真实时间。' : `业务时间将偏移 <b>${seconds >= 0 ? '+' : ''}${seconds} 秒</b>（约 ${Math.round(seconds / 360) / 10} 小时），并随时间继续流逝。`, okText: '确认应用' });
      if (!ok) return;
      await apply(e.currentTarget, { mode: seconds === 0 ? 'real' : 'offset', offset_seconds: seconds });
    };

    root.querySelector('#ck-real').onclick = async (e) => {
      const ok = await confirmDialog({ title: '恢复真实时间', body: '将清除固定时刻与偏移量，业务时间与服务器真实时间一致。已生成记录的业务时间不会被修改。', okText: '确认恢复' });
      if (!ok) return;
      await apply(e.currentTarget, { mode: 'real' }, '已恢复真实时间');
    };

    root.querySelector('#ck-refresh').onclick = async () => { await load(true); toast('已刷新', 'ok', 1200); };
    startTick();
  }

  async function apply(btn, body, okMsg) {
    const old = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<span class="spin"></span>应用…';
    try {
      const res = await post('/api/ops/clock', body);
      store.clockFixed = (res.mode || body.mode) !== 'real';
      toast(okMsg || res.message || '业务时间已更新', 'ok', 3000);
      await load(true);
      if (ctx.refreshMeta) await ctx.refreshMeta();
    } catch (err) {
      btn.disabled = false;
      btn.innerHTML = old;
      toastError(err);
    }
  }

  await load();
}
