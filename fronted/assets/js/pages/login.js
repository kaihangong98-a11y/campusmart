// 登录 / 注册（邮箱验证码存 Redis，5 分钟有效、验证成功即失效）
import { post } from '../api.js';
import { setLogin } from '../store.js';
import { api } from '../api.js';
import { icon, esc, toast, toastError, toastLoading } from '../ui.js';

const DEMOS = [
  { u: 'buyer1', p: 'Buyer@123', label: '买家 · 林小满' },
  { u: 'shopA', p: 'Shop@123', label: '商家 · 知行书店' },
  { u: 'ops', p: 'Ops@123', label: '平台运营 · 韩清' },
  { u: 'multi', p: 'Multi@123', label: '双重身份 · 张知行' },
];

export async function mount(root, ctx) {
  let mode = 'login';
  let cooldown = 0;
  let timer = null;
  let lastDevCode = '';

  root.innerHTML = `
  <div class="auth-wrap">
    <section class="auth-hero">
      <div class="ah-brand">
        <span class="brand-logo" style="width:40px;height:40px"><svg viewBox="0 0 64 64" width="40" height="40"><rect width="64" height="64" rx="16" fill="#0f5e57" stroke="rgba(255,255,255,.25)"/><path d="M18 22h28l-3 24H21z" fill="#f4c76b"/><path d="M25 22a7 7 0 0 1 14 0" fill="none" stroke="#fff" stroke-width="3.5" stroke-linecap="round"/></svg></span>
        <span>学苑集市 <span style="font-weight:400;opacity:.65;font-size:14px">CampusMart</span></span>
      </div>
      <h1 class="ah-title">一个校园，<br/>多家小店，<em>一次付款</em>。</h1>
      <p class="ah-desc">跨店选购统一核价与优惠分摊，付款时按店铺分别记账；自提交付、缺货撤销、退货售后与平台对账全流程可追溯。</p>
      <div class="auth-feats">
        <div class="auth-feat"><b>一次付款 · 分店记账</b><span>优惠按行原价占比分摊到分，余数归最后一行，行实付合计恒等于实收。</span></div>
        <div class="auth-feat"><b>售罄唯一结果</b><span>并发付款仅一单生效，重试按提交标识找回原单，不重复扣款。</span></div>
        <div class="auth-feat"><b>缺货 / 交付互斥</b><span>未交付可缺货撤销并原路退款，已交付自动引导至售后流程。</span></div>
        <div class="auth-feat"><b>净额可复算</b><span>按支付批次与截止时点核对实收、期内退款、累计退款与净额。</span></div>
      </div>
    </section>
    <section class="auth-panel"><div class="auth-card" id="auth-card"></div></section>
  </div>`;

  const card = root.querySelector('#auth-card');

  function paint() {
    if (timer) { clearInterval(timer); timer = null; }
    if (mode === 'login') {
      card.innerHTML = `
        <h2>欢迎回来</h2>
        <p class="sub">登录后进入「学苑集市」，买家、商家与平台运营使用同一入口。</p>
        <div class="auth-tabs"><button class="active" data-mode="login">登录</button><button data-mode="register">注册新账号</button></div>
        <form class="auth-form" id="login-form" autocomplete="on">
          <div class="field"><label>用户名或邮箱</label><input class="input" name="username" placeholder="例如 buyer1" autocomplete="username" required /></div>
          <div class="field"><label>密码</label><input class="input" type="password" name="password" placeholder="请输入密码" autocomplete="current-password" required /></div>
          <button class="btn btn-primary btn-lg btn-block" type="submit" id="login-btn">登录</button>
        </form>
        <div class="demo-accounts">
          <div class="da-title">演示账号（点击自动填入）</div>
          <div class="demo-chips">${DEMOS.map((d, i) => `<button class="chip-btn" data-demo="${i}">${esc(d.label)}</button>`).join('')}</div>
        </div>
        <div class="auth-foot"><span>演示账号密码见左侧默认值</span><span id="auth-biz-time"></span></div>`;
      card.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => { mode = 'register'; paint(); });
      const form = card.querySelector('#login-form');
      const btn = card.querySelector('#login-btn');
      card.querySelectorAll('[data-demo]').forEach(b => b.onclick = () => {
        const d = DEMOS[Number(b.dataset.demo)];
        form.username.value = d.u; form.password.value = d.p;
        toast(`已填入 ${d.label}（${d.u}）`, 'info', 1600);
      });
      form.onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const username = String(fd.get('username') || '').trim();
        const password = String(fd.get('password') || '');
        if (!username || !password) { toast('请输入用户名和密码', 'warn'); return; }
        btn.disabled = true; btn.innerHTML = '<span class="spin"></span>登录中…';
        try {
          const res = await post('/api/auth/login', { username, password }, { auth: false });
          setLogin(res);
          toast(`欢迎，${res.user.name || res.user.username}`, 'ok');
          ctx.onLogin();
        } catch (err) {
          toastError(err);
          btn.disabled = false; btn.innerHTML = '登录';
        }
      };
    } else {
      card.innerHTML = `
        <h2>注册新账号</h2>
        <p class="sub">验证码通过「模拟邮件」发送，保存在 Redis 中 5 分钟有效，验证成功立即失效。</p>
        <div class="auth-tabs"><button data-mode="login">登录</button><button class="active" data-mode="register">注册新账号</button></div>
        <form class="auth-form" id="reg-form" autocomplete="off">
          <div class="form-grid">
            <div class="field"><label>用户名</label><input class="input" name="username" placeholder="2–20 位字母/数字/下划线/中文" required /></div>
            <div class="field"><label>姓名</label><input class="input" name="name" placeholder="用于订单与交付显示" /></div>
          </div>
          <div class="form-grid">
            <div class="field"><label>邮箱</label><input class="input" name="email" type="email" placeholder="name@campusmart.test" required /></div>
            <div class="field"><label>校区</label>
              <select class="select" name="campus"><option>东校区</option><option>西校区</option><option>南校区</option></select>
            </div>
          </div>
          <div class="field"><label>邮箱验证码</label>
            <div class="input-group">
              <input class="input" name="code" placeholder="6 位数字验证码" maxlength="6" inputmode="numeric" required />
              <button class="btn" type="button" id="send-code-btn" style="white-space:nowrap">获取验证码</button>
            </div>
            <div class="hint" id="code-hint">点击后模拟发送验证码邮件，可重复使用新验证码（旧验证码会被覆盖）</div>
          </div>
          <div class="field"><label>密码</label><input class="input" type="password" name="password" placeholder="至少 6 位" autocomplete="new-password" required /></div>
          <button class="btn btn-primary btn-lg btn-block" type="submit" id="reg-btn">注册并登录</button>
        </form>`;
      card.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => { mode = 'login'; paint(); });
      const form = card.querySelector('#reg-form');
      const sendBtn = card.querySelector('#send-code-btn');
      const hint = card.querySelector('#code-hint');
      const regBtn = card.querySelector('#reg-btn');

      const paintCooldown = () => {
        if (cooldown > 0) { sendBtn.disabled = true; sendBtn.textContent = `${cooldown}s 后重发`; }
        else { sendBtn.disabled = false; sendBtn.textContent = '获取验证码'; }
      };
      sendBtn.onclick = async () => {
        const email = form.email.value.trim().toLowerCase();
        if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) { toast('请先填写正确的邮箱', 'warn'); form.email.focus(); return; }
        sendBtn.disabled = true; sendBtn.textContent = '发送中…';
        try {
          const res = await post('/api/auth/send-code', { email, purpose: 'register' }, { auth: false });
          lastDevCode = res.dev_code || '';
          hint.innerHTML = `模拟邮件已发送至 <b>${esc(email)}</b>，<b>${Math.round((res.expires_in || 300) / 60)} 分钟内有效</b>、验证成功即失效。${lastDevCode ? `演示环境验证码：<span class="mono" style="color:var(--brand-600);font-weight:700;letter-spacing:.08em">${esc(lastDevCode)}</span>` : ''}`;
          toast('验证码已发送（模拟邮件）', 'ok');
          cooldown = 30; paintCooldown();
          timer = setInterval(() => { cooldown -= 1; if (cooldown <= 0) { cooldown = 0; paintCooldown(); clearInterval(timer); timer = null; } else paintCooldown(); }, 1000);
        } catch (err) {
          toastError(err); paintCooldown();
        }
      };
      form.onsubmit = async (e) => {
        e.preventDefault();
        const fd = new FormData(form);
        const payload = {
          username: String(fd.get('username') || '').trim(),
          name: String(fd.get('name') || '').trim(),
          email: String(fd.get('email') || '').trim().toLowerCase(),
          campus: String(fd.get('campus') || '东校区'),
          code: String(fd.get('code') || '').trim(),
          password: String(fd.get('password') || ''),
        };
        if (!payload.code) { toast('请先获取并填写邮箱验证码', 'warn'); return; }
        regBtn.disabled = true; regBtn.innerHTML = '<span class="spin"></span>注册中…';
        try {
          const res = await post('/api/auth/register', payload, { auth: false });
          setLogin(res);
          toast('注册成功，已为你登录', 'ok');
          ctx.onLogin();
        } catch (err) {
          toastError(err);
          regBtn.disabled = false; regBtn.innerHTML = '注册并登录';
        }
      };
    }
  }
  paint();

  // 顶栏展示当前业务时间，方便演示时确认时钟
  try {
    const meta = await api('GET', '/api/meta', { auth: false });
    const el = root.querySelector('#auth-biz-time');
    if (el) el.textContent = `业务时间 ${new Date(meta.biz_time).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })}`;
  } catch (_) { /* 忽略 */ }
}
