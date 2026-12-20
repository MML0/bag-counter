// Bag counter — Persian dashboard (vanilla JS, no build step).
import { ICONS } from './icons.js';

const $ = (s, el = document) => el.querySelector(s);
const icon = (n, cls = 'i') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ''}</svg>`;
const num = (v) => (v == null ? '—' : Math.round(v).toLocaleString('en-US'));     // Persian glyphs via font ss01
const dec = (v) => (v == null ? '—' : v.toLocaleString('en-US', { maximumFractionDigits: 1, minimumFractionDigits: 1 }));
const fa = (opts) => new Intl.DateTimeFormat('fa-IR-u-ca-persian-nu-latn', opts);
const fmtDay = (iso, o = { weekday: 'short', day: 'numeric', month: 'long' }) => fa(o).format(new Date(iso + 'T12:00:00'));
const fmtTime = (ts) => fa({ hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(ts * 1000));
const hh = (h) => String(h).padStart(2, '0');
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
function ago(ts, now) {
  if (!ts) return '—'; const s = Math.max(0, Math.round(now - ts));
  if (s < 60) return `${s} ثانیه پیش`; if (s < 3600) return `${Math.round(s / 60)} دقیقه پیش`; return `${Math.round(s / 3600)} ساعت پیش`;
}

const ROUTES = {
  overview: { title: 'نمای کلی', icon: 'layout-dashboard', render: renderOverview },
  reports: { title: 'گزارش‌ها', icon: 'chart-column', render: renderReports },
  anomalies: { title: 'ناهنجاری‌ها', icon: 'triangle-exclamation-point', render: renderAnomalies },
  admin: { title: 'مدیریت', icon: 'settings', render: renderAdmin },
};
const SEV = { critical: 'بحرانی', serious: 'مهم', warning: 'توجه' };
const SEV_TONE = { critical: 't-bad', serious: 't-warn', warning: 't-sky' };
const WHY = { backward: 'به عقب برگشت', off_lane: 'از مسیر نوار بیرون برده شد', jump: 'ناگهان جابه‌جا شد' };
const KIND = {
  covered_exit: { t: 'پوشیده شدن انتهای نوار', i: 'eye-off', d: (m) => `کیسه‌ها از حدود ${num(m.exit_now)} به بعد دیده نمی‌شوند (معمولاً تا ${num(m.exit_was)}) — خط شمارش به بخش دیدنی منتقل شد` },
  covered_entry: { t: 'پوشیده شدن ابتدای نوار', i: 'eye-off', d: (m) => `کیسه‌ها دیرتر دیده می‌شوند: از حدود ${num(m.entry_now)} (معمولاً از ${num(m.entry_was)})` },
  occluded_middle: { t: 'پوشیده شدن میانهٔ نوار', i: 'eye-off', d: (m) => `کیسه‌ها بین ${num(m.from)} تا ${num(m.to)} پشت چیزی پنهان می‌شوند — خط شمارش از آن ناحیه دور شد` },
  lane_blocked: { t: 'مسیر کیسه‌ها دیده نمی‌شود', i: 'ban', d: () => 'فقط تکه‌های کوتاهی از مسیر دیده می‌شود؛ شمارش ممکن است ناقص باشد' },
  object_on_line: { t: 'جسم روی خط شمارش', i: 'octagon-exclamation-point', d: () => 'چیزی روی خط شمارش ثابت ماند؛ خط به جای خالی منتقل شد' },
  handled: { t: 'جابه‌جایی دستی کیسه', i: 'hand', d: (m) => `یک کیسه روی نوار در حال کار ${WHY[m.why] || 'جابه‌جا شد'}` },
  vanished: { t: 'ناپدید شدن کیسه', i: 'circle-x', d: (m) => `کیسه‌ای وسط مسیر ناپدید شد (${num(m.n || 2)} بار در ۱۰ دقیقه)` },
  jam: { t: 'گیر کردن کیسه', i: 'circle-pause', d: (m) => `یک کیسه ${num(m.sec)} ثانیه ثابت ماند در حالی که بقیه حرکت می‌کردند` },
  camera_moved: { t: 'جابه‌جا شدن دوربین', i: 'cctv', d: () => 'زاویهٔ دوربین با حالت آموخته‌شده فرق دارد؛ ناحیهٔ شمارش را بررسی کنید' },
  camera_blocked: { t: 'مسدود شدن دید دوربین', i: 'camera-off', d: () => 'تصویر یکنواخت یا تاریک شده است' },
  belt_hidden: { t: 'نوار دیده نمی‌شود', i: 'eye-off', d: () => 'بیشتر سطح نوار پوشیده شده و هیچ کیسه‌ای حرکت نمی‌کند' },
  stream_offline: { t: 'قطع تصویر دوربین', i: 'camera-off', d: (m) => `اتصال دوربین ${num(m.min)} دقیقه قطع بود و دوباره برقرار شد` },
};
const BELT = { RUNNING: 'در حال کار', STOPPED: 'متوقف', EMPTY: 'خالی' };
const STATUS = { running: 'در حال شمارش', connecting: 'در حال اتصال…', reconnecting: 'اتصال دوباره…', error: 'خطا', starting: 'در حال راه‌اندازی…' };

let LIVE = null, SUM = null, route = 'overview', anomFilter = 'all';
let lastSession = null;

/* ---------- shell ---------- */
document.querySelectorAll('[data-icon]').forEach((el) => (el.innerHTML = icon(el.dataset.icon)));
function navHTML() {
  return Object.entries(ROUTES).map(([k, r]) => `<a href="#${k}" data-r="${k}" ${k === route ? 'aria-current="page"' : ''}>${icon(r.icon)}<span>${r.title}</span>${k === 'anomalies' ? '<span class="count" hidden></span>' : ''}</a>`).join('');
}
function drawNav() {
  $('#side-nav').innerHTML = navHTML(); $('#tabbar').innerHTML = navHTML(); paintBadges();
}
function go() {
  route = (location.hash.slice(1) || 'overview').split('?')[0];
  if (!ROUTES[route]) route = 'overview';
  drawNav();
  $('#page-title').textContent = ROUTES[route].title;
  const v = $('#view'); v.dataset.title = ROUTES[route].title; v.style.animation = 'none'; v.offsetHeight; v.style.animation = '';
  ROUTES[route].render(v);
}
addEventListener('hashchange', go);

function paintBadges() {
  if (!LIVE) return;
  const b = $('#mode-badge');
  if (LIVE.mode === 'test') { b.className = 'badge'; b.innerHTML = ''; }
  else if (LIVE.status === 'running') { b.className = 'badge t-bad live'; b.innerHTML = `<span class="dot"></span> زنده`; }
  else { b.className = 'badge t-warn'; b.innerHTML = `${icon('wifi-off')} ${STATUS[LIVE.status] || LIVE.status}`; }
  $('#side-source').innerHTML = `<b>خط ۱ · دوربین ۵</b>${STATUS[LIVE.status] || LIVE.status} · ${dec(LIVE.fps)} فریم/ثانیه`;
  const n = SUM && SUM.anom_week ? SUM.anom_week.critical + SUM.anom_week.serious : 0;
  document.querySelectorAll('.count').forEach((c) => { c.hidden = !n; c.textContent = n; });
  $('#clock').textContent = fa({ weekday: 'long', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date());
}

/* ---------- data ---------- */
async function getJSON(u, opt) { const r = await fetch(u, opt); return r.json(); }
async function pollLive() {
  try {
    LIVE = await getJSON('/api/live'); paintBadges();
    if (route === 'overview') updateLiveCard();
  } catch { /* server restarting */ }
}
async function pollSummary() {
  try { SUM = await getJSON('/api/summary'); paintBadges(); if (route !== 'admin') ROUTES[route].render($('#view'), true); } catch { }
}
setInterval(pollLive, 1000); setInterval(pollSummary, 10000);

/* ---------- live player (shared MJPEG; paused when the tab is hidden) ---------- */
function attachStream(img) {
  const ph = img.parentElement.querySelector('.ph');
  const start = () => { img.src = '/stream.mjpg?t=' + Date.now(); };
  img.onload = () => { ph.hidden = true; };
  // multipart streams don't fire 'load' in every browser: watch for the first decoded frame instead
  const chk = setInterval(() => { if (!document.contains(img)) return clearInterval(chk);
    const ok = img.naturalWidth > 0 && !!img.getAttribute('src'); ph.hidden = ok; img.style.visibility = ok ? 'visible' : 'hidden'; }, 300);
  img.onerror = () => { ph.hidden = false; setTimeout(() => document.contains(img) && !document.hidden && start(), 2500); };
  start();
}
document.addEventListener('visibilitychange', () => {
  const img = $('#stream'); if (!img) return;
  if (document.hidden) img.removeAttribute('src'); else img.src = '/stream.mjpg?t=' + Date.now();   // stop streaming while hidden
});

function liveCardHTML() {
  return `<section class="card live span-8" id="live">
    <div class="player">
      <img id="stream" alt="تصویر زنده نوار نقاله با کادر کیسه‌ها و خط شمارش">
      <div class="ph">${icon('cctv')}در حال دریافت تصویر…</div>
      <div class="ov ov-top"><span id="live-badge" class="badge glass"></span><span class="grow"></span>
        <button class="btn btn-icon glass" id="fs" aria-label="تمام‌صفحه">${icon('maximize-2')}</button></div>
      <div class="ov ov-bot"><div class="glass countchip" id="countchip"><small>کیسه‌های امروز</small><b id="live-today">—</b></div>
        <div class="glass countchip"><small>از شروع این پخش</small><b id="live-session" style="font-size:22px">—</b></div></div>
    </div>
    <div class="live-meta" id="live-meta"></div>
  </section>`;
}
/* fullscreen: native API where available, CSS overlay fallback (iPhone Safari has no element fullscreen) */
const fsElement = () => document.fullscreenElement || document.webkitFullscreenElement;
function syncFsIcon() {
  const c = $('#live'), btn = $('#fs'); if (!c || !btn) return;
  const on = fsElement() === c || c.classList.contains('fs');
  btn.innerHTML = icon(on ? 'minimize-2' : 'maximize-2'); btn.setAttribute('aria-label', on ? 'خروج از تمام‌صفحه' : 'تمام‌صفحه');
}
function toggleFullscreen() {
  const c = $('#live'); if (!c) return;
  if (fsElement()) { (document.exitFullscreen || document.webkitExitFullscreen).call(document); return; }
  if (c.classList.contains('fs')) { c.classList.remove('fs'); document.body.classList.remove('fs-lock'); return syncFsIcon(); }
  const req = c.requestFullscreen || c.webkitRequestFullscreen;
  if (req) { Promise.resolve(req.call(c)).catch(() => { c.classList.add('fs'); document.body.classList.add('fs-lock'); syncFsIcon(); }); }
  else { c.classList.add('fs'); document.body.classList.add('fs-lock'); syncFsIcon(); }
}
document.addEventListener('fullscreenchange', syncFsIcon); document.addEventListener('webkitfullscreenchange', syncFsIcon);
addEventListener('keydown', (e) => { const c = $('#live'); if (e.key === 'Escape' && c && c.classList.contains('fs')) { c.classList.remove('fs'); document.body.classList.remove('fs-lock'); syncFsIcon(); } });
addEventListener('hashchange', () => { document.body.classList.remove('fs-lock'); if (fsElement()) (document.exitFullscreen || document.webkitExitFullscreen).call(document); });

function updateLiveCard() {
  if (!LIVE || !$('#live')) return;
  const b = $('#live-badge');
  if (LIVE.mode === 'test') { b.className = 'badge'; b.innerHTML = ''; }
  else if (LIVE.status === 'running') { b.className = 'badge glass live'; b.innerHTML = `<span class="dot" style="color:#ff6b66"></span> زنده`; }
  else { b.className = 'badge glass'; b.innerHTML = `${icon('wifi-off')} ${STATUS[LIVE.status] || ''}`; }
  $('#live-today').textContent = num(LIVE.today);
  $('#live-session').textContent = num(LIVE.session_count);
  if (lastSession != null && LIVE.session_count > lastSession) { const c = $('#countchip'); c.classList.remove('bump'); c.offsetWidth; c.classList.add('bump'); }
  lastSession = LIVE.session_count;
  $('#live-meta').innerHTML = `<span>${icon('activity')} ${STATUS[LIVE.status] || LIVE.status}${LIVE.lane ? ' · نوار ' + (BELT[LIVE.lane.state] || '') : ''}</span>
    <span>${icon('timer')} آخرین کیسه: ${ago(LIVE.last_count, LIVE.now)}</span>
    <span>${icon('gauge')} <span class="ltr">${dec(LIVE.fps)}</span> فریم/ثانیه · <span class="ltr">${num(LIVE.infer_ms)}</span> میلی‌ثانیه پردازش</span>
    <span>${icon('eye')} ${num(LIVE.viewers)} بیننده</span>
    ${LIVE.error ? `<span style="color:var(--bad)">${icon('circle-x')} ${errHtml(LIVE)}</span>` : ''}
    ${LIVE.temp_home ? `<span style="color:var(--bad)">${icon('triangle-exclamation-point')} برنامه از داخل فایل فشرده (zip/rar) اجرا شده و هر چیزی که ذخیره کند با بستن آن پاک می‌شود. ابتدا پوشهٔ BagCounter را از فایل فشرده بیرون بکشید (Extract) و از آنجا اجرا کنید.</span>` : ''}`;
}

/* ---------- charts ---------- */
const tip = $('#tip');
function bindTips(root) {
  root.querySelectorAll('[data-tip]').forEach((el) => {
    el.onmousemove = (e) => { tip.innerHTML = el.dataset.tip; tip.style.opacity = 1; const r = tip.getBoundingClientRect();
      let x = e.clientX - r.width / 2, y = e.clientY - r.height - 12; x = Math.max(8, Math.min(innerWidth - r.width - 8, x)); if (y < 8) y = e.clientY + 16;
      tip.style.left = x + 'px'; tip.style.top = y + 'px'; };
    el.onmouseleave = () => (tip.style.opacity = 0);
  });
}
function niceStep(v) { const p = 10 ** Math.floor(Math.log10(Math.max(v, 1e-9))); for (const m of [1, 2, 2.5, 5, 10]) if (m * p >= v) return m * p; return 10 * p; }
function short(v) { return v >= 1e6 ? (v / 1e6).toFixed(1).replace(/\.0$/, '') + 'M' : v >= 1e3 ? (v / 1e3).toFixed(v >= 1e4 ? 0 : 1).replace(/\.0$/, '') + 'k' : String(v); }
/** RTL bar chart: items[i] = {v, label, tip, hl, part, typ, mk} — first item renders on the right. */
function barsHTML(items, { height = 200, axis = true, marks = false, xcap = '' } = {}) {
  const top = Math.max(1, ...items.map((d) => Math.max(d.v || 0, d.typ || 0))) * 1.06;
  const step = niceStep(top / 4), vmax = step * Math.ceil(top / step);
  let grid = '';
  if (axis) for (let v = step; v <= vmax + 1e-9; v += step) grid += `<div class="grid-y" style="bottom:${(v / vmax) * 100}%"><span class="ltr">${short(v)}</span></div>`;
  const cols = items.map((d) => `<div class="col ${d.hl ? 'hl' : ''} ${d.part ? 'part' : ''}" data-tip="${esc(d.tip)}">
      ${d.v ? `<div class="bar" style="height:${(d.v / vmax) * 100}%"></div>` : ''}
      ${d.typ ? `<div class="typ" style="bottom:${(d.typ / vmax) * 100}%"></div>` : ''}
      ${d.mk ? `<div class="mk" style="background:var(--${d.mk === 'critical' ? 'bad' : d.mk === 'serious' ? 'warn' : 'sky-500'})"></div>` : ''}
    </div>`).join('');
  return `<div class="${marks ? 'with-marks' : ''}"><div class="bars ${axis ? 'has-axis' : ''}" style="height:${height}px">${grid}${cols}</div>
    <div class="xlab">${items.map((d) => `<span class="${d.tick ? 'tk' : ''}">${d.label ?? ''}</span>`).join('')}</div>${xcap ? `<div class="xcap">${xcap}</div>` : ''}</div>`;
}

function statCard(lbl, val, hint, ic, tone, hero) {
  return `<div class="card stat ${hero ? 'hero' : ''}"><div class="stat-top"><span class="lbl">${lbl}</span><span class="icon-tile ${tone}">${icon(ic)}</span></div>
    <div class="val">${val}</div><div class="hint">${hint}</div></div>`;
}
function delta(a, b, what) {
  if (!b) return `<span class="mute">${what}</span>`;
  const p = (100 * (a - b)) / b; return `<span class="${p >= 0 ? 'delta-up' : 'delta-down'}">${p >= 0 ? '▲' : '▼'} ${Math.abs(p).toFixed(1)}٪</span> ${what}`;
}

function hourlyCard(span = 'span-8') {
  const S = SUM, ch = S.current_hour;
  const items = S.hours_today.map((v, h) => ({ v: h > ch ? 0 : v, typ: S.typical_h[h], hl: h === ch, part: h === ch, mk: S.hour_marks[h],
    label: h % 3 === 0 ? `${h}:00` : '', tick: h % 3 === 0, tip: `<b>ساعت ${hh(h)}:00 تا ${hh(h + 1)}:00</b><br>${h > ch ? 'هنوز نرسیده' : num(v) + ' کیسه' + (h === ch ? ' (در جریان)' : '')}<br>معمول: ${num(S.typical_h[h])}` }));
  return `<section class="card ${span}"><div class="card-h"><span class="icon-tile t-sky">${icon('clock')}</span><div><h2>عبور ساعتی امروز</h2><div class="sub">تعداد کیسه‌هایی که در هر ساعت از خط شمارش گذشتند</div></div>
      <div class="end legend"><span><i class="sw"></i>امروز</span><span><i class="sw part"></i>ساعت جاری</span><span><i class="sw typ"></i>معمول (میانه ۲۸ روز)</span></div></div>
    ${barsHTML(items, { height: 210, marks: true, xcap: 'ساعت روز' })}
    <details class="tbl"><summary>نمایش جدول</summary><div class="wrap"><table><tr><th>ساعت</th><th>امروز</th><th>معمول</th></tr>
      ${S.hours_today.map((v, h) => `<tr><td>${hh(h)}:00</td><td>${h > ch ? '—' : num(v)}</td><td>${num(S.typical_h[h])}</td></tr>`).join('')}</table></div></details></section>`;
}
function anomItem(a) {
  const k = KIND[a.kind] || { t: a.kind, i: 'info', d: () => '' };
  const dur = Math.round((a.end - a.ts) / 60);
  const when = `${fmtDay(new Date(a.ts * 1000).toLocaleDateString('sv'), { weekday: 'short', day: 'numeric', month: 'short' })} · ${fmtTime(a.ts)}`;
  const media = a.thumb ? `<button class="thumb" data-clip="${esc(a.clip || '')}" data-img="${esc(a.thumb)}" data-title="${esc(k.t)}" aria-label="نمایش ${esc(k.t)}">
      <img src="/evidence/${esc(a.thumb)}" alt="" loading="lazy">${a.clip ? `<span class="play">${icon('circle-play')}</span>` : ''}</button>` : '';
  return `<li class="${a.thumb ? 'has-thumb' : ''}"><span class="icon-tile ${SEV_TONE[a.severity]}">${icon(k.i)}</span>
    <span class="t">${k.t}<span class="sev sev-${a.severity}">${SEV[a.severity]}</span>${a.n > 1 ? `<span class="sev sev-warning">×${num(a.n)}</span>` : ''}</span>
    <span class="when">${when}${dur ? ` · ${dur >= 60 ? (dur / 60).toFixed(1) + ' ساعت' : dur + ' دقیقه'}` : ''}</span>
    <span class="d">${k.d(a.meta || {})}</span>${media}</li>`;
}
function bindThumbs(root) {
  root.querySelectorAll('.thumb').forEach((b) => (b.onclick = () => {
    const m = document.createElement('div'); m.className = 'modal';
    m.innerHTML = `<div class="modal-box"><div class="card-h"><h2>${b.dataset.title}</h2><button class="end btn btn-ghost btn-icon" aria-label="بستن">${icon('circle-x')}</button></div>
      ${b.dataset.clip ? `<video src="/evidence/${b.dataset.clip}" controls autoplay muted playsinline poster="/evidence/${b.dataset.img}"></video>` : `<img src="/evidence/${b.dataset.img}" alt="">`}
      <p class="help">تصویر و ویدیوی کوتاه هر ناهنجاری ۳۰ روز نگه داشته می‌شود و سپس خودکار پاک می‌شود.</p></div>`;
    const close = () => m.remove();
    m.onclick = (e) => { if (e.target === m) close(); }; m.querySelector('button').onclick = close;
    addEventListener('keydown', function esc_(e) { if (e.key === 'Escape') { close(); removeEventListener('keydown', esc_); } });
    document.body.appendChild(m);
  }));
}
function demoBanner() {
  return '';  // test-data banner removed at the client's request (admin page still shows the source)
  return SUM && SUM.demo ? `<div class="banner">${icon('info')} داده‌های این صفحه آزمایشی است: سابقه شبیه‌سازی‌شده به‌همراه شمارش زنده از ویدیوی آزمایشی. پس از اتصال دوربین واقعی، آمار واقعی نمایش داده می‌شود.</div>` : '';
}
function noData(v) {
  v.innerHTML = `<div class="card empty">${icon('info')}<br>${SUM && SUM.error === 'no_db' ? 'هنوز داده‌ای ثبت نشده است. پس از اولین کیسهٔ شمرده‌شده، آمار اینجا نمایش داده می‌شود.' : 'در حال بارگذاری…'}</div>`;
}

/* ---------- pages ---------- */
function renderOverview(v, refresh) {
  if (!refresh || !$('#live')) {
    v.innerHTML = `${'<div id="ov-banner"></div>'}<div class="grid">${liveCardHTML()}<div class="stats span-4" id="ov-stats"></div><div class="span-12 grid" id="ov-rest" style="gap:inherit"></div></div>`;
    attachStream($('#stream'));
    $('#fs').onclick = toggleFullscreen;
    updateLiveCard();
  }
  if (!SUM || SUM.error) { $('#ov-stats').innerHTML = ''; return; }
  const S = SUM, ch = S.current_hour;
  $('#ov-banner').innerHTML = demoBanner();
  $('#ov-stats').innerHTML =
    statCard('کیسه‌های امروز', num(S.today), delta(S.today, S.yday_same, `نسبت به دیروز تا همین ساعت`), 'package', 't-brand', true) +
    statCard('این ساعت', num(S.this_hour), `از ${hh(ch)}:00 · ساعت معمول ${num(S.typical_h[ch])}`, 'clock', 't-sky') +
    statCard('نرخ ۱۵ دقیقه اخیر', `${dec(S.rate15)} <small>کیسه/دقیقه</small>`, `معمول این ساعت ${dec(S.typical_h[ch] / 60)}`, 'gauge', 't-ok') +
    statCard('نوار نقاله', BELT[(LIVE && LIVE.lane && LIVE.lane.state) || S.belt_state] || '—', `کار امروز: ${num(S.belt_running_min_today)} دقیقه`, 'activity', 't-sky');
  const top = S.anomalies.slice(0, 5);
  $('#ov-rest').innerHTML = hourlyCard('span-8') +
    `<section class="card span-4"><div class="card-h"><span class="icon-tile t-bad">${icon('triangle-exclamation-point')}</span><div><h2>آخرین ناهنجاری‌ها</h2><div class="sub">۳۰ روز اخیر · ${num(S.anom_total_30d)} مورد</div></div>
      <a class="end link" href="#anomalies">همه ←</a></div><ul class="alist">${top.map(anomItem).join('') || '<li class="empty">موردی نیست</li>'}</ul></section>`;
  bindTips(v); bindThumbs(v);
}

function renderReports(v) {
  if (!SUM || SUM.error) return noData(v);
  const S = SUM, last = S.daily.length - 1;
  const perDay = {}; S.anomalies.forEach((a) => { const k = new Date(a.ts * 1000).toLocaleDateString('sv'); perDay[k] = (perDay[k] || 0) + 1; });
  const daily = S.daily.map((d, i) => { const dt = new Date(d.date + 'T12:00:00');
    return { v: d.n, hl: i === last, part: i === last, mk: S.day_worst[d.date], label: dt.getDay() === 6 ? fmtDay(d.date, { day: 'numeric', month: 'short' }) : '',
      tip: `<b>${fmtDay(d.date)}</b><br>${num(d.n)} کیسه${i === last ? ' (تا این لحظه)' : ''}${perDay[d.date] ? `<br>${num(perDay[d.date])} ناهنجاری` : ''}` }; });
  const monthly = S.monthly_fa.map((m) => ({ v: m.n, hl: m.partial, part: m.partial, label: m.name, tip: `<b>${m.name} ${m.y}</b><br>${num(m.n)} کیسه${m.partial ? ' (تا امروز)' : ''}` }));
  const vmax = Math.max(1, ...S.heat.flatMap((r) => r.h));
  let heat = `<div></div>${Array.from({ length: 24 }, (_, h) => `<div class="hx">${h % 3 === 0 ? `${h}:00` : ''}</div>`).join('')}`;
  S.heat.forEach((r, ri) => { const dt = new Date(r.date + 'T12:00:00'); const lab = ri === S.heat.length - 1 ? 'امروز' : dt.getDay() === 6 ? fmtDay(r.date, { day: 'numeric', month: 'short' }) : '';
    heat += `<div class="rl">${lab}</div>` + r.h.map((n, h) => `<div class="c" data-tip="<b>${esc(fmtDay(r.date))} · ${hh(h)}:00</b><br>${num(n)} کیسه" style="${n ? `background:color-mix(in oklab, var(--sky-500) ${Math.round(12 + 88 * n / vmax)}%, #fff)` : ''}"></div>`).join(''); });
  v.innerHTML = demoBanner() + `<div class="grid">
    <div class="stats span-12" style="grid-template-columns:repeat(auto-fit,minmax(170px,1fr))">
      ${statCard('روز معمول', num(S.typical_day), 'میانه ۲۸ روز اخیر', 'calendar-range', 't-sky')}
      ${statCard('دیروز', num(S.daily[last - 1].n), fmtDay(S.daily[last - 1].date), 'calendar-days', 't-brand')}
      ${statCard('این ماه شمسی', num(S.monthly_fa.at(-1).n), `${S.monthly_fa.at(-1).name} تا امروز`, 'chart-column', 't-ok')}
      ${statCard('ناهنجاری ۷ روز', num(S.anom_week.critical + S.anom_week.serious + S.anom_week.warning), `${num(S.anom_week.critical)} بحرانی · ${num(S.anom_week.serious)} مهم`, 'triangle-exclamation-point', 't-bad')}
    </div>
    <section class="card span-12"><div class="card-h"><span class="icon-tile t-sky">${icon('calendar-days')}</span><div><h2>عبور روزانه — ۶۰ روز اخیر</h2><div class="sub">نقطهٔ زیر ستون = شدیدترین ناهنجاری آن روز</div></div>
      <div class="end legend"><span><i class="sw"></i>کیسه در روز</span><span><i class="sw part"></i>امروز (ناقص)</span></div></div>
      ${barsHTML(daily, { height: 220, marks: true })}
      <details class="tbl"><summary>نمایش جدول</summary><div class="wrap"><table><tr><th>تاریخ</th><th>کیسه</th><th>ناهنجاری</th></tr>${S.daily.slice().reverse().map((d) => `<tr><td>${fmtDay(d.date, { weekday: 'short', day: 'numeric', month: 'long', year: 'numeric' })}</td><td>${num(d.n)}</td><td>${perDay[d.date] ? num(perDay[d.date]) : ''}</td></tr>`).join('')}</table></div></details></section>
    <section class="card span-5"><div class="card-h"><span class="icon-tile t-brand">${icon('chart-column')}</span><div><h2>عبور ماهانه — ۱۲ ماه شمسی</h2><div class="sub">ماه جاری تا امروز</div></div></div>
      ${barsHTML(monthly, { height: 220 })}
      <details class="tbl"><summary>نمایش جدول</summary><div class="wrap"><table><tr><th>ماه</th><th>کیسه</th></tr>${S.monthly_fa.slice().reverse().map((m) => `<tr><td>${m.name} ${m.y}${m.partial ? ' (تا امروز)' : ''}</td><td>${num(m.n)}</td></tr>`).join('')}</table></div></details></section>
    <section class="card span-7"><div class="card-h"><span class="icon-tile t-sky">${icon('grid-3x3')}</span><div><h2>عبور ساعت به ساعت — ۵ هفته اخیر</h2><div class="sub">رنگ تیره‌تر = کیسهٔ بیشتر در آن ساعت</div></div></div>
      <div class="heat">${heat}</div></section>
  </div>`;
  bindTips(v);
}

function renderAnomalies(v) {
  if (!SUM || SUM.error) return noData(v);
  const list = SUM.anomalies.filter((a) => anomFilter === 'all' || a.kind === anomFilter);
  const kinds = ['all', ...Object.keys(KIND).filter((k) => SUM.anomalies.some((a) => a.kind === k))];
  v.innerHTML = demoBanner() + `<div class="grid"><section class="card span-12">
    <div class="card-h"><span class="icon-tile t-bad">${icon('triangle-exclamation-point')}</span><div><h2>ناهنجاری‌ها — ۳۰ روز اخیر</h2><div class="sub">${num(SUM.anom_total_30d)} مورد · ${num(SUM.anom_week.critical)} بحرانی، ${num(SUM.anom_week.serious)} مهم و ${num(SUM.anom_week.warning)} توجه در ۷ روز اخیر</div></div></div>
    <div class="chips" style="margin-bottom:6px">${kinds.map((k) => `<button class="chip" data-k="${k}" aria-pressed="${k === anomFilter}">${k === 'all' ? 'همه' : KIND[k].t} ${num(k === 'all' ? SUM.anomalies.length : SUM.anomalies.filter((a) => a.kind === k).length)}</button>`).join('')}</div>
    <ul class="alist" id="alist-full">${list.map(anomItem).join('') || '<li class="empty">موردی نیست</li>'}</ul>
    <p class="help" style="margin-top:14px">${icon('info')} توقف یا خالی بودن نوار ناهنجاری نیست. ناهنجاری‌ها فقط وقتی ثبت می‌شوند که نوار در حال کار است: پوشیده شدن بخشی از نوار، جسم روی خط شمارش، جابه‌جایی دستی یا ناپدید شدن کیسه، گیر کردن یک کیسه در حالی که بقیه حرکت می‌کنند، و مشکلات دوربین. برای هر مورد یک تصویر و ویدیوی کوتاه ذخیره می‌شود.</p>
  </section></div>`;
  v.querySelectorAll('.chip').forEach((b) => (b.onclick = () => { anomFilter = b.dataset.k; renderAnomalies(v); })); bindThumbs(v);
}

const ERRS = { no_video: 'ویدیوی آزمایشی پیدا نشد — یک فایل mp4 در پوشهٔ <code class="latin">data/videos</code> کنار برنامه بگذارید، یا در «مدیریت» دوربین زنده (RTSP) را انتخاب کنید.' };
const errHtml = (st) => (st.error_code && ERRS[st.error_code]) || `<span class="ltr latin" style="word-break:break-all">${esc(st.error)}</span>`;
const fmtBytes = (b) => { if (b == null) return '—'; const u = ['بایت', 'کیلوبایت', 'مگابایت', 'گیگابایت', 'ترابایت']; let i = 0; while (b >= 1024 && i < 4) { b /= 1024; i++; }
  return `<span class="ltr">${b.toLocaleString('en-US', { maximumFractionDigits: i >= 3 ? 1 : 0 })}</span> ${u[i]}`; };

/* ---------- admin ---------- */
const PW = () => sessionStorage.getItem('adminpw') || '';
async function adminGet(url) {
  const r = await fetch(url, { headers: { 'X-Admin-Password': PW() } });
  if (r.status === 401) { sessionStorage.removeItem('adminpw'); renderAdmin($('#view')); throw new Error('unauthorized'); }
  return r.json();
}
async function adminFetch(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Admin-Password': PW() }, body: JSON.stringify(body || {}) });
  if (r.status === 401) { sessionStorage.removeItem('adminpw'); renderAdmin($('#view')); throw new Error('unauthorized'); }
  return r.json();
}
async function renderAdmin(v) {
  if (!PW()) {
    v.innerHTML = `<div class="grid"><section class="card span-5"><div class="card-h"><span class="icon-tile t-brand">${icon('lock')}</span><div><h2>ورود مدیر</h2><div class="sub">برای تغییر منبع تصویر، رمز مدیر را وارد کنید</div></div></div>
      <form id="login"><div class="field"><label for="pw">رمز مدیر</label><input id="pw" type="password" inputmode="numeric" autocomplete="current-password" class="ltr" required></div>
      <button class="btn btn-primary" style="width:100%">${icon('log-in')} ورود</button><div class="result" id="login-res"></div>
      <p class="help">رمز هنگام اجرای سرور در ترمینال نمایش داده می‌شود و در <code>data/settings.json</code> ذخیره است.</p></form></section></div>`;
    $('#login').onsubmit = async (e) => {
      e.preventDefault(); const pw = $('#pw').value;
      const r = await fetch('/api/admin/login', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ password: pw }) });
      if (r.ok) { sessionStorage.setItem('adminpw', pw); renderAdmin(v); } else { const res = $('#login-res'); res.className = 'result bad'; res.innerHTML = `${icon('circle-x')} رمز نادرست است`; }
    };
    return;
  }
  const cfg = await getJSON('/api/admin/source');
  let mode = cfg.mode;
  v.innerHTML = `<div class="grid">
    <section class="card span-7"><div class="card-h"><span class="icon-tile t-sky">${icon('cctv')}</span><div><h2>منبع تصویر</h2><div class="sub">جابه‌جایی بین ویدیوی آزمایشی و دوربین زنده، بدون توقف سرور</div></div></div>
      <div class="seg" role="group" aria-label="نوع منبع" style="margin-bottom:16px">
        <button data-m="test" aria-pressed="${mode === 'test'}">${icon('film')} ویدیوی آزمایشی</button>
        <button data-m="live" aria-pressed="${mode === 'live'}">${icon('radio')} دوربین زنده (RTSP)</button></div>
      <div id="m-test" ${mode === 'test' ? '' : 'hidden'}>
        <div class="field"><label for="video">فایل ویدیو</label><select id="video" class="latin">${cfg.videos.map((p) => `<option value="${esc(p)}" ${p === cfg.video ? 'selected' : ''}>${esc(p.split('/').pop())}</option>`).join('')}</select></div>
        <p class="help">ویدیو به‌صورت حلقه‌ای و با سرعت واقعی پخش می‌شود تا مثل دوربین رفتار کند. شمارش‌های این حالت فقط در پایگاه دادهٔ آزمایشی ذخیره می‌شود و با آمار واقعی قاطی نمی‌شود.</p></div>
      <div id="m-live" ${mode === 'live' ? '' : 'hidden'}>
        <div class="field"><label for="rtsp">آدرس RTSP دوربین</label><input id="rtsp" class="ltr" placeholder="rtsp://user:pass@192.168.1.124:554/..." autocomplete="off" spellcheck="false" value="">
          ${cfg.has_rtsp ? `<span class="help">آدرس ذخیره‌شده: <code>${esc(cfg.rtsp_masked)}</code> — برای استفاده از همان، خالی بگذارید.</span>` : ''}</div>
        <p class="help">نمونه برای کانال ۵ (جریان اصلی ۱۹۲۰×۱۰۸۰):<br>هایک‌ویژن <code>rtsp://user:pass@192.168.1.124:554/Streaming/Channels/501</code><br>داهوا <code>rtsp://user:pass@192.168.1.124:554/cam/realmonitor?channel=5&amp;subtype=0</code></p></div>
      <div class="row" style="margin-top:6px">
        <button class="btn btn-soft" id="b-test" ${mode === 'live' ? '' : 'hidden'}>${icon('wifi')} آزمایش اتصال</button>
        <button class="btn btn-primary" id="b-apply">${icon('circle-check')} اعمال و شروع</button></div>
      <div class="result" id="src-res"></div>
    </section>
    <section class="card span-5"><div class="card-h"><span class="icon-tile t-ok">${icon('activity')}</span><div><h2>وضعیت فعلی</h2></div></div>
      <dl class="kv" id="state-kv"></dl></section>
    <section class="card span-7"><div class="card-h"><span class="icon-tile t-brand">${icon('eye')}</span><div><h2>بررسی زاویهٔ دوربین</h2><div class="sub">کادر آبی = ناحیهٔ شمارش، مسیر زرد = مسیر کیسه‌ها، خط آبی یا نارنجی = خط شمارش. اگر دوربین جابه‌جا شده، این ناحیه را در <code class="latin">config/camera.yaml</code> اصلاح کنید.</div></div>
      <button class="end btn btn-ghost btn-icon" id="b-snap" aria-label="تازه‌سازی">${icon('refresh-cw')}</button></div>
      <img class="snap" id="snap" alt="نمای کامل دوربین با ناحیهٔ شمارش"></section>
    <section class="card span-7"><div class="card-h"><span class="icon-tile t-sky">${icon('move-horizontal')}</span><div><h2>خط شمارش شناور</h2><div class="sub">خط خودکار در وسط بخشی از نوار قرار می‌گیرد که کیسه‌ها در آن دیده می‌شوند</div></div></div>
      <div class="lane-bar" id="lane-bar"></div><div class="help" id="lane-info"></div>
      <div class="row" style="margin-top:10px">
        <button class="btn btn-ghost" id="ln-lock">${icon('lock')} قفل خط</button>
        <div class="field" style="margin:0;flex:0 0 120px"><input id="ln-x" class="ltr" type="number" min="20" max="620" placeholder="x"></div>
        <button class="btn btn-soft" id="ln-set">${icon('move-horizontal')} تنظیم دستی</button>
        <button class="btn btn-ghost" id="ln-relearn">${icon('refresh-cw')} یادگیری دوبارهٔ مسیر</button></div>
      <div class="result" id="ln-res"></div>
      <details class="tbl"><summary>تاریخچهٔ جابه‌جایی خط</summary><div class="wrap" id="ln-moves"></div></details></section>
    <section class="card span-12"><div class="card-h"><span class="icon-tile t-brand">${icon('wifi')}</span><div><h2>تنظیمات سرور</h2><div class="sub">درگاه (پورت) داشبورد و دسترسی از گوشی و تبلت؛ در <code class="latin">data/settings.json</code> هم ذخیره می‌شود</div></div></div>
      <div class="row" style="align-items:flex-end">
        <div class="field" style="margin:0;flex:0 0 160px"><label for="srv-port">پورت</label><input id="srv-port" class="ltr" type="number" min="1024" max="65535"></div>
        <label class="row" style="gap:8px;margin-bottom:10px"><input id="srv-lan" type="checkbox" style="width:18px;height:18px"> دسترسی از شبکه (رایانه‌ها، گوشی و تبلت)</label>
        <button class="btn btn-primary" id="srv-save">${icon('circle-check')} ذخیره و اعمال</button></div>
      <div class="help" id="srv-urls" style="margin-top:8px"></div><div class="result" id="srv-res"></div></section>
    <section class="card span-12"><div class="card-h"><span class="icon-tile t-sky">${icon('hard-drive')}</span><div><h2>فضای دیسک و پاک‌سازی</h2><div class="sub">فضای دیسکی که برنامه روی آن است، حجم داده‌ها، و پاک کردن ویدیوها، تصاویر و هشدارهای قدیمی</div></div>
      <button class="end btn btn-ghost btn-icon" id="st-refresh" aria-label="تازه‌سازی">${icon('refresh-cw')}</button></div>
      <div id="st-disk"></div>
      <div class="grid st-grid">
        <div><h3 class="st-h">${icon('film')} ویدیوهای آزمایشی</h3><div id="st-videos"></div></div>
        <div><h3 class="st-h">${icon('camera-off')} تصاویر و کلیپ‌های ناهنجاری</h3><div id="st-evidence"></div>
          <div class="row st-row"><span>پاک کردن فایل‌های قدیمی‌تر از</span><input id="st-ev-days" class="ltr st-num" type="number" min="0" max="3650" value="7"><span>روز</span>
            <button class="btn btn-soft" id="st-ev-del">${icon('trash-2')} پاک کن</button></div>
          <p class="help">خود ناهنجاری‌ها در فهرست می‌مانند، فقط تصویر و کلیپشان پاک می‌شود.</p></div>
        <div><h3 class="st-h">${icon('triangle-exclamation-point')} هشدارهای قدیمی</h3><div id="st-incidents"></div>
          <div class="row st-row"><span>پاک کردن هشدارهای قدیمی‌تر از</span><input id="st-in-days" class="ltr st-num" type="number" min="0" max="3650" value="30"><span>روز</span>
            <button class="btn btn-soft" id="st-in-del">${icon('trash-2')} پاک کن</button></div>
          <p class="help">هشدار و تصویر و کلیپش با هم پاک می‌شوند. شمارش کیسه‌ها دست نمی‌خورد.</p></div>
        <div><h3 class="st-h">${icon('settings')} پاک‌سازی خودکار</h3>
          <div class="row st-row"><span>نگه‌داشتن تصاویر و کلیپ‌ها</span><input id="st-days" class="ltr st-num" type="number" min="1" max="3650"><span>روز</span></div>
          <div class="row st-row"><span>حداکثر حجم تصاویر و کلیپ‌ها</span><input id="st-maxgb" class="ltr st-num" type="number" min="0.1" step="0.1"><span>گیگابایت</span></div>
          <div class="row st-row"><span>همیشه آزاد نگه دار روی دیسک</span><input id="st-free" class="ltr st-num" type="number" min="0" step="0.5"><span>گیگابایت</span></div>
          <button class="btn btn-primary" id="st-save" style="margin-top:6px">${icon('circle-check')} ذخیره</button>
          <p class="help">هر ساعت بررسی می‌شود؛ وقتی حد پر شود قدیمی‌ترین فایل‌ها اول پاک می‌شوند.</p></div>
      </div>
      <div class="result" id="st-res"></div></section>
    <section class="card span-12"><div class="card-h"><span class="icon-tile t-ok">${icon('archive')}</span><div><h2>پشتیبان‌گیری، خروجی و ورود داده</h2><div class="sub">هر روز خودکار یک پشتیبان از پایگاه داده‌ها گرفته می‌شود (۱۴ روز آخر نگه داشته می‌شود). فایل پشتیبان را دانلود کنید تا روی دستگاه دیگری هم بماند.</div></div>
      <button class="end btn btn-ghost btn-icon" id="bk-refresh" aria-label="تازه‌سازی">${icon('refresh-cw')}</button></div>
      <div class="grid st-grid">
        <div><h3 class="st-h">${icon('archive')} پشتیبان تازه</h3>
          <label class="row st-row"><input type="checkbox" id="bk-live" checked> داده‌های واقعی</label>
          <label class="row st-row"><input type="checkbox" id="bk-test"> داده‌های آزمایشی</label>
          <label class="row st-row"><input type="checkbox" id="bk-ev"> همراه با تصاویر و کلیپ‌های ناهنجاری (حجم بیشتر)</label>
          <button class="btn btn-primary" id="bk-create" style="margin-top:10px">${icon('archive')} تهیهٔ پشتیبان</button>
          <p class="help">رمزها و تنظیمات در فایل پشتیبان نیستند.</p></div>
        <div><h3 class="st-h">${icon('upload')} ورود داده از فایل</h3>
          <div class="field" style="margin:8px 0"><input type="file" id="im-file" accept=".zip,.db,.sqlite"></div>
          <div class="field" style="margin:8px 0"><label for="im-mode">روش</label><select id="im-mode">
            <option value="merge">افزودن به داده‌های فعلی (تکراری‌ها نادیده گرفته می‌شوند)</option>
            <option value="replace">جایگزینی کامل داده‌های فعلی</option></select></div>
          <div class="field" style="margin:8px 0" id="im-target-f" hidden><label for="im-target">این فایل .db مال کدام داده است؟</label><select id="im-target">
            <option value="live">داده‌های واقعی</option><option value="test">داده‌های آزمایشی</option></select></div>
          <button class="btn btn-soft" id="im-go" disabled>${icon('upload')} ورود داده</button>
          <p class="help">فایل .zip پشتیبان همین برنامه، یا فایل پایگاه دادهٔ قدیمی (<span class="latin">counts.db</span>). پیش از ورود، خودکار یک پشتیبان از وضعیت فعلی گرفته می‌شود.</p></div>
      </div>
      <h3 class="st-h" style="margin-top:18px">${icon('clock')} پشتیبان‌های ذخیره‌شده</h3>
      <div class="wrap" id="bk-list"></div><div class="help" id="bk-folder"></div>
      <div class="result" id="bk-res"></div></section>
    <section class="card span-12 danger"><div class="card-h"><span class="icon-tile t-bad">${icon('rotate-ccw')}</span><div><h2>شروع از صفر</h2><div class="sub">پس از پایان آزمایش‌ها، شمارش‌ها و هشدارها را صفر کنید تا آمار واقعی از امروز شروع شود</div></div></div>
      <div class="row" style="align-items:flex-end;gap:14px">
        <div class="field" style="margin:0;flex:1 1 220px"><label for="rs-target">کدام داده</label><select id="rs-target">
          <option value="live">داده‌های واقعی (دوربین زنده)</option><option value="test">داده‌های آزمایشی (ویدیو و سابقهٔ نمونه)</option></select></div>
        <div class="field" style="margin:0;flex:1 1 220px"><label for="rs-confirm">برای تأیید بنویسید <b class="latin">RESET</b></label><input id="rs-confirm" class="ltr" autocomplete="off" spellcheck="false"></div>
        <button class="btn btn-danger" id="rs-go" disabled>${icon('rotate-ccw')} صفر کن</button></div>
      <div class="help" id="rs-info" style="margin-top:8px"></div>
      <p class="help">همهٔ شمارش‌ها، آمار ساعتی و روزانه، هشدارها و تصاویر و کلیپ‌هایشان پاک می‌شوند و برنمی‌گردند. تنظیمات، رمز، خط شمارش و مسیر آموخته‌شده می‌مانند.</p>
      <div class="result" id="rs-res"></div></section>
    <section class="card span-5"><div class="card-h"><span class="icon-tile t-sky">${icon('settings')}</span><div><h2>تنظیمات شمارش</h2><div class="sub">از <code class="latin">config/camera.yaml</code></div></div></div>
      <dl class="kv"><dt>مدل</dt><dd class="ltr latin">kise_crop_v2 · YOLO26n</dd><dt>ناحیهٔ تصویر</dt><dd class="ltr latin">x 448–1088, y 340–700</dd><dt>جهت حرکت</dt><dd>چپ به راست تصویر</dd><dt>ردیاب</dt><dd>ByteTrack · نگه‌داشت شناسه حدود ۸ ثانیه</dd></dl>
      <button class="btn btn-ghost" style="margin-top:16px" id="b-logout">${icon('lock')} خروج از مدیریت</button></section>
  </div>`;
  const paintState = (st) => { $('#state-kv').innerHTML = `<dt>منبع</dt><dd>${st.mode === 'test' ? 'ویدیوی آزمایشی' : 'دوربین زنده'}</dd><dt>آدرس / فایل</dt><dd class="ltr latin" style="word-break:break-all">${esc(st.source)}</dd>
      <dt>وضعیت</dt><dd>${STATUS[st.status] || st.status}</dd><dt>سرعت</dt><dd><span class="ltr">${dec(st.fps)}</span> فریم/ثانیه · <span class="ltr">${num(st.infer_ms)}</span> میلی‌ثانیه</dd>
      <dt>شمارش این پخش</dt><dd>${num(st.session_count)}</dd>${st.error ? `<dt>خطا</dt><dd style="color:var(--bad)">${errHtml(st)}</dd>` : ''}`; };
  paintState(cfg.state);
  const snap = () => ($('#snap').src = '/api/admin/snapshot?t=' + Date.now()); snap();
  $('#b-snap').onclick = snap;
  const st = setInterval(() => { if (route !== 'admin' || !$('#state-kv')) return clearInterval(st); if (LIVE) paintState(LIVE); }, 1000);
  v.querySelectorAll('[data-m]').forEach((b) => (b.onclick = () => { mode = b.dataset.m;
    v.querySelectorAll('[data-m]').forEach((x) => x.setAttribute('aria-pressed', x.dataset.m === mode));
    $('#m-test').hidden = mode !== 'test'; $('#m-live').hidden = mode !== 'live'; $('#b-test').hidden = mode !== 'live'; }));
  const res = (ok, html) => { const r = $('#src-res'); r.className = 'result ' + (ok ? 'ok' : 'bad'); r.innerHTML = `${icon(ok ? 'circle-check' : 'circle-x')} ${html}`; };
  const MSG = { open_failed: 'اتصال برقرار نشد (آدرس، نام کاربری/رمز یا شبکه را بررسی کنید)', no_frames: 'اتصال برقرار شد ولی تصویری دریافت نشد', bad_url: 'آدرس باید با rtsp:// شروع شود', bad_video: 'فایل ویدیو معتبر نیست', bad_mode: 'حالت نامعتبر' };
  $('#b-test').onclick = async () => {
    const b = $('#b-test'); b.disabled = true; b.innerHTML = `${icon('refresh-cw')} در حال آزمایش…`;
    try { const r = await adminFetch('/api/admin/test', { url: $('#rtsp').value.trim() });
      res(r.ok, r.ok ? `اتصال برقرار است — تصویر <span class="ltr">${r.size[0]}×${r.size[1]}</span>${r.size[0] < 1920 ? ' (برای دقت بهتر از جریان اصلی ۱۹۲۰×۱۰۸۰ استفاده کنید)' : ''}` : MSG[r.message] || r.message);
    } finally { b.disabled = false; b.innerHTML = `${icon('wifi')} آزمایش اتصال`; }
  };
  $('#b-apply').onclick = async () => {
    const body = mode === 'test' ? { mode, video: $('#video').value } : { mode, rtsp: $('#rtsp').value.trim() };
    if (mode === 'live' && !body.rtsp && !cfg.has_rtsp) return res(false, 'آدرس RTSP را وارد کنید');
    const r = await adminFetch('/api/admin/source', body);
    res(r.ok, r.ok ? (mode === 'test' ? 'ویدیوی آزمایشی در حال پخش است' : 'منبع به دوربین زنده تغییر کرد — وضعیت را در کادر کناری دنبال کنید') : MSG[r.message] || r.message);
    if (r.ok) { lastSession = null; setTimeout(snap, 3000); setTimeout(pollSummary, 1500); }
  };
  $('#b-logout').onclick = () => { sessionStorage.removeItem('adminpw'); renderAdmin(v); };
  // ---- server settings (port / LAN): the web server moves, counting keeps running
  const paintSrv = async () => { const d = await getJSON('/api/admin/server'); $('#srv-port').value = d.port; $('#srv-lan').checked = d.lan;
    $('#srv-urls').innerHTML = (d.lan ? 'نشانی‌ها — روی هر دستگاهی که به همین شبکه وصل است باز می‌شود:' : 'فقط روی همین رایانه: «دسترسی از شبکه» را روشن کنید تا دیگران هم ببینند.')
      + `<ul class="st-list plain">${d.urls.map((u, i) => `<li><a class="ltr latin" href="${esc(u)}" target="_blank">${esc(u)}</a>${i === 0 ? ' <span class="mute">(همین رایانه)</span>' : ''}</li>`).join('')}</ul>`
      + (d.lan ? '<span class="mute">اگر دستگاه دیگری باز نکرد: در ویندوز، به BagCounter در پنجرهٔ دیوار آتش (Firewall) اجازهٔ «شبکهٔ خصوصی» بدهید.</span>' : ''); };
  paintSrv();
  $('#srv-save').onclick = async () => {
    const port = Number($('#srv-port').value), lan = $('#srv-lan').checked, r0 = $('#srv-res');
    const r = await adminFetch('/api/admin/server', { port, lan });
    if (!r.ok) { r0.className = 'result bad'; r0.innerHTML = `${icon('circle-x')} ${r.message === 'port_in_use' ? 'این پورت را برنامهٔ دیگری استفاده می‌کند' : 'پورت باید بین ۱۰۲۴ و ۶۵۵۳۵ باشد'}`; return; }
    r0.className = 'result ok'; r0.innerHTML = `${icon('circle-check')} ذخیره شد — انتقال به پورت <span class="ltr">${port}</span>…`;
    if (port !== Number(location.port || 80)) setTimeout(() => { location.href = `${location.protocol}//${location.hostname}:${port}/#admin`; }, 1600);
    else setTimeout(paintSrv, 1500);
  };
  const WHYL = { coverage: 'پوشیده شدن بخشی از نوار', lane_center: 'تنظیم با مسیر کیسه‌ها', object_on_line: 'جسم روی خط', admin: 'دستی (مدیر)' };
  const paintLane = async () => {
    if (route !== 'admin' || !$('#lane-bar')) return;
    const d = await getJSON('/api/lane'); const L = d.lane; if (!L) return;
    const [lo, hi] = L.recent_seg || L.seg;
    const [a, b] = L.yfit || [0, 197.5];
    const y = x => a * x + b;
    const [[x1, y1], [x2, y2]] = L.gate;
    const color = Object.keys(L.active).length ? '#ff842e' : '#32baff';
    $('#lane-bar').innerHTML = `<svg viewBox="0 0 640 360" role="img" aria-label="مسیر نوار و خط شمارش" stroke-linecap="round">
      <path d="M${L.seg[0]} ${y(L.seg[0])} L${L.seg[1]} ${y(L.seg[1])}" stroke="#cbd5e1" stroke-width="4" stroke-dasharray="7 9"/>
      <path d="M${lo} ${y(lo)} L${hi} ${y(hi)}" stroke="#ffe044" stroke-width="7"/>
      <path d="M${x1} ${y1} L${x2} ${y2}" stroke="${color}" stroke-width="6"/>
    </svg>`;
    $('#lane-info').innerHTML = `خط در x = <b class="ltr">${num(L.line)}</b> از ۶۴۰ · بخش دیدنی مسیر <span class="ltr">${num(lo)}–${num(hi)}</span> · ${L.learned ? 'مسیر آموخته شده' : 'در حال یادگیری مسیر…'} · نوار ${BELT[L.state] || ''}${L.locked ? ' · <b>قفل است</b>' : ''}`;
    $('#ln-lock').innerHTML = L.locked ? `${icon('lock-open')} آزاد کردن خط` : `${icon('lock')} قفل خط`; $('#ln-lock').dataset.locked = L.locked ? '1' : '';
    $('#ln-moves').innerHTML = d.moves.length ? `<table><tr><th>زمان</th><th>از</th><th>به</th><th>دلیل</th></tr>${d.moves.map((m) => `<tr><td>${fmtTime(m.ts)}</td><td>${num(m.from)}</td><td>${num(m.to)}</td><td>${WHYL[m.why] || m.why}</td></tr>`).join('')}</table>` : '<span class="mute">هنوز جابه‌جایی‌ای ثبت نشده</span>';
  };
  paintLane(); const lt = setInterval(() => { if (route !== 'admin' || !$('#lane-bar')) return clearInterval(lt); paintLane(); }, 3000);
  const lres = (ok, html) => { const r = $('#ln-res'); r.className = 'result ' + (ok ? 'ok' : 'bad'); r.innerHTML = `${icon(ok ? 'circle-check' : 'circle-x')} ${html}`; };
  $('#ln-lock').onclick = async () => { const r = await adminFetch('/api/admin/lane', { action: $('#ln-lock').dataset.locked ? 'unlock' : 'lock' }); lres(r.ok, r.ok ? 'انجام شد' : r.message); setTimeout(paintLane, 1200); };
  $('#ln-set').onclick = async () => { const x = Number($('#ln-x').value); const r = await adminFetch('/api/admin/lane', { action: 'set', x }); lres(r.ok, r.ok ? 'خط تنظیم و قفل شد' : 'عدد باید بین ۲۰ و ۶۲۰ باشد'); setTimeout(paintLane, 1200); };
  $('#ln-relearn').onclick = async () => { const r = await adminFetch('/api/admin/lane', { action: 'relearn' }); lres(r.ok, r.ok ? 'مسیر از نو یاد گرفته می‌شود (چند دقیقه کار نوار لازم است)' : r.message); setTimeout(paintLane, 1200); };
  // ---- storage + cleanup
  const sres = (ok, html) => { const r = $('#st-res'); r.className = 'result ' + (ok ? 'ok' : 'bad'); r.innerHTML = `${icon(ok ? 'circle-check' : 'circle-x')} ${html}`; };
  let ST = null;
  const paintStorage = async () => {
    const d = ST = await adminGet('/api/admin/storage'); const k = d.disk, pct = Math.round(100 * k.used / k.total);
    const lvl = k.free < d.retention.min_free_gb * 1024 ** 3 ? 'bad' : pct >= 85 ? 'warn' : 'ok';
    $('#st-disk').innerHTML = `<div class="st-meter ${lvl}"><i style="width:${pct}%"></i></div>
      <div class="st-legend"><span>دیسک <span class="ltr latin">${esc(k.path)}</span>: ${fmtBytes(k.used)} از ${fmtBytes(k.total)} پر (${num(pct)}٪)</span>
        <b>${fmtBytes(k.free)} آزاد</b><span>داده‌های برنامه: ${fmtBytes(d.total_bytes)}</span></div>
      ${lvl === 'bad' ? `<div class="result bad">${icon('triangle-exclamation-point')} فضای دیسک کم است؛ کلیپ‌های تازه ذخیره نمی‌شوند تا جا باز شود.</div>` : ''}`;
    $('#st-videos').innerHTML = d.videos.length ? `<ul class="st-list">${d.videos.map((x) => `<li><span class="ltr latin st-name" title="${esc(x.name)}">${esc(x.name)}</span><span>${fmtBytes(x.bytes)}</span>
      ${x.in_use ? '<span class="badge">در حال پخش</span>' : `<button class="btn btn-ghost btn-icon" data-del="${esc(x.path)}" aria-label="پاک کردن ${esc(x.name)}">${icon('trash-2')}</button>`}</li>`).join('')}</ul>`
      : '<span class="mute">ویدیویی در <code class="latin">data/videos</code> نیست</span>';
    const e = d.evidence;
    $('#st-evidence').innerHTML = `<p>${num(e.files)} فایل · ${fmtBytes(e.bytes)}${e.oldest ? ` · قدیمی‌ترین: ${fmtDay(e.oldest)}` : ''}</p>`;
    const db = (x, t) => x ? `<li>${t}: ${num(x.counts)} کیسه${x.first ? ` از ${fmtDay(x.first)}` : ''} · ${num(x.incidents)} هشدار · ${fmtBytes(x.bytes)}</li>` : '';
    $('#st-incidents').innerHTML = `<ul class="st-list plain">${db(d.dbs.live, 'واقعی')}${db(d.dbs.test, 'آزمایشی')}</ul>`;
    $('#st-days').value = d.retention.evidence_days; $('#st-maxgb').value = d.retention.evidence_max_gb; $('#st-free').value = d.retention.min_free_gb;
    paintReset();
    v.querySelectorAll('[data-del]').forEach((b) => (b.onclick = async () => {
      const name = b.dataset.del.split('/').pop();
      if (!confirm(`ویدیوی «${name}» برای همیشه پاک شود؟`)) return;
      const r = await adminFetch('/api/admin/storage', { action: 'video', path: b.dataset.del });
      sres(r.ok, r.ok ? `پاک شد — ${fmtBytes(r.bytes)} آزاد شد` : r.message === 'in_use' ? 'این ویدیو در حال پخش است؛ اول ویدیوی دیگری را انتخاب کنید' : 'پاک نشد'); paintStorage();
    }));
  };
  const fmtDay = (ts) => fa({ year: 'numeric', month: 'long', day: 'numeric' }).format(new Date(ts * 1000));
  paintStorage(); $('#st-refresh').onclick = paintStorage;
  const cleanup = (action, days, what) => async () => {
    const n = Number($(days).value); if (!(n >= 0)) return sres(false, 'عدد روز را درست وارد کنید');
    if (!confirm(`${what} قدیمی‌تر از ${n} روز برای همیشه پاک شوند؟`)) return;
    const r = await adminFetch('/api/admin/storage', { action, days: n });
    sres(r.ok, r.ok ? (action === 'evidence' ? `${num(r.files)} فایل پاک شد — ${fmtBytes(r.bytes)} آزاد شد` : `${num(r.rows)} هشدار و ${num(r.files)} فایل پاک شد`) : 'انجام نشد');
    paintStorage(); pollSummary();
  };
  $('#st-ev-del').onclick = cleanup('evidence', '#st-ev-days', 'تصاویر و کلیپ‌های');
  $('#st-in-del').onclick = cleanup('incidents', '#st-in-days', 'هشدارهای');
  $('#st-save').onclick = async () => {
    const r = await adminFetch('/api/admin/storage', { action: 'retention', evidence_days: Number($('#st-days').value), evidence_max_gb: Number($('#st-maxgb').value), min_free_gb: Number($('#st-free').value) });
    sres(r.ok, r.ok ? 'ذخیره شد و پاک‌سازی اجرا شد' : 'مقدارها معتبر نیستند'); setTimeout(paintStorage, 1500);
  };
  // ---- backups, export, import
  const bres = (ok, html) => { const r = $('#bk-res'); r.className = 'result ' + (ok ? 'ok' : 'bad'); r.innerHTML = `${icon(ok ? 'circle-check' : 'circle-x')} ${html}`; };
  const CONT = { 'counts.db': 'واقعی', 'counts_demo.db': 'آزمایشی', evidence: 'تصاویر و کلیپ‌ها' };
  const LBL = { manual: 'دستی', auto: 'خودکار روزانه', 'before-import': 'پیش از ورود داده' };
  const fmtFull = (ts) => fa({ year: 'numeric', month: 'long', day: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(ts * 1000));
  const paintBackups = async () => {
    const d = await adminGet('/api/admin/backups');
    $('#bk-folder').innerHTML = `پوشه: <span class="ltr latin">${esc(d.folder)}</span>`;
    $('#bk-list').innerHTML = d.backups.length ? `<table><tr><th>زمان</th><th>نوع</th><th>محتوا</th><th>حجم</th><th></th></tr>${d.backups.map((b) => `<tr>
      <td>${fmtFull(b.created)}</td><td>${LBL[b.label] || esc(b.label)}</td><td>${b.contents.map((c) => CONT[c] || esc(c)).join('، ')}</td><td>${fmtBytes(b.bytes)}</td>
      <td class="bk-acts"><button class="btn btn-ghost btn-icon" data-dl="${esc(b.name)}" aria-label="دانلود" title="دانلود">${icon('download')}</button>
        <button class="btn btn-ghost btn-icon" data-rs="${esc(b.name)}" aria-label="بازگردانی" title="بازگردانی">${icon('rotate-ccw')}</button>
        <button class="btn btn-ghost btn-icon" data-rm="${esc(b.name)}" aria-label="پاک کردن" title="پاک کردن">${icon('trash-2')}</button></td></tr>`).join('')}</table>`
      : '<span class="mute">هنوز پشتیبانی نیست</span>';
    v.querySelectorAll('[data-dl]').forEach((b) => (b.onclick = async () => { const r = await adminFetch('/api/admin/backups', { action: 'token', name: b.dataset.dl }); if (r.ok) location.href = r.url; }));
    v.querySelectorAll('[data-rm]').forEach((b) => (b.onclick = async () => { if (!confirm('این پشتیبان پاک شود؟')) return;
      const r = await adminFetch('/api/admin/backups', { action: 'delete', name: b.dataset.rm }); bres(r.ok, r.ok ? 'پاک شد' : 'انجام نشد'); paintBackups(); }));
    v.querySelectorAll('[data-rs]').forEach((b) => (b.onclick = async () => {
      if (!confirm('داده‌های فعلی با این پشتیبان جایگزین شوند؟ (پیش از آن خودکار از وضعیت فعلی پشتیبان گرفته می‌شود)')) return;
      const r = await adminFetch('/api/admin/backups', { action: 'restore', name: b.dataset.rs, mode: 'replace' });
      bres(r.ok, r.ok ? 'بازگردانی شد' : IMSG[r.message] || esc(r.message)); paintBackups(); paintStorage(); pollSummary(); }));
  };
  const IMSG = { bad_db: 'فایل، پایگاه دادهٔ این برنامه نیست', no_db: 'در فایل zip پایگاه داده‌ای نیست', need_target: 'مشخص کنید فایل مال کدام داده است', bad_request: 'فایل یا تنظیمات نامعتبر است' };
  paintBackups(); $('#bk-refresh').onclick = paintBackups;
  $('#bk-create').onclick = async () => {
    const kinds = [$('#bk-live').checked && 'live', $('#bk-test').checked && 'test'].filter(Boolean);
    if (!kinds.length) return bres(false, 'دست‌کم یکی از داده‌ها را انتخاب کنید');
    const b = $('#bk-create'); b.disabled = true;
    try { const r = await adminFetch('/api/admin/backups', { action: 'create', kinds, evidence: $('#bk-ev').checked });
      bres(r.ok, r.ok ? `پشتیبان ساخته شد (${fmtBytes(r.bytes)}) — برای نگه‌داشتن روی دستگاه دیگر، دانلودش کنید` : 'انجام نشد'); paintBackups(); }
    finally { b.disabled = false; }
  };
  $('#im-file').onchange = () => { const f = $('#im-file').files[0]; $('#im-go').disabled = !f; $('#im-target-f').hidden = !f || /\.zip$/i.test(f.name); };
  $('#im-go').onclick = () => {
    const f = $('#im-file').files[0]; if (!f) return; const mode = $('#im-mode').value;
    if (mode === 'replace' && !confirm('داده‌های فعلی کاملاً جایگزین شوند؟ (پیش از آن خودکار از وضعیت فعلی پشتیبان گرفته می‌شود)')) return;
    const q = new URLSearchParams({ mode }); if (!/\.zip$/i.test(f.name)) q.set('target', $('#im-target').value);
    const x = new XMLHttpRequest(), b = $('#im-go'); b.disabled = true;
    x.open('POST', '/api/admin/import?' + q); x.setRequestHeader('X-Admin-Password', PW()); x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.upload.onprogress = (e) => { if (e.lengthComputable) bres(true, `در حال ارسال… ${num(100 * e.loaded / e.total)}٪`); };
    x.onload = () => { b.disabled = false; let r = {}; try { r = JSON.parse(x.responseText); } catch { }
      if (r.ok) { const t = Object.entries(r.result).map(([k, v]) => `${k === 'live' ? 'واقعی' : 'آزمایشی'}: ${num(v.counts)} کیسه${v.events != null ? ` و ${num(v.events)} رویداد/هشدار` : ''}`).join(' · ');
        bres(true, `${mode === 'merge' ? 'افزوده شد' : 'جایگزین شد'} — ${t}${r.evidence_files ? ` · ${num(r.evidence_files)} فایل تصویر/کلیپ` : ''}`); }
      else bres(false, IMSG[r.message] || esc(r.message || 'انجام نشد'));
      paintBackups(); paintStorage(); pollSummary(); };
    x.onerror = () => { b.disabled = false; bres(false, 'ارسال ناموفق بود'); };
    x.send(f);
  };
  // ---- reset
  const paintReset = () => { if (!ST) return; const x = ST.dbs[$('#rs-target').value];
    $('#rs-info').innerHTML = x ? `اکنون: ${num(x.counts)} کیسه و ${num(x.incidents)} هشدار${x.first ? ` (از ${fmtDay(x.first)})` : ''}` : 'هنوز داده‌ای ثبت نشده'; };
  $('#rs-target').onchange = paintReset;
  $('#rs-confirm').oninput = () => ($('#rs-go').disabled = $('#rs-confirm').value.trim() !== 'RESET');
  $('#rs-go').onclick = async () => {
    const target = $('#rs-target').value, label = target === 'live' ? 'داده‌های واقعی' : 'داده‌های آزمایشی';
    if (!confirm(`همهٔ ${label} پاک شود؟ این کار برگشت‌پذیر نیست.`)) return;
    const r = await adminFetch('/api/admin/reset', { target, confirm: 'RESET' }); const o = $('#rs-res');
    o.className = 'result ' + (r.ok ? 'ok' : 'bad');
    o.innerHTML = r.ok ? `${icon('circle-check')} صفر شد: ${num(r.counts)} کیسه، ${num(r.incidents)} هشدار و ${num(r.files)} فایل پاک شد` : `${icon('circle-x')} انجام نشد`;
    $('#rs-confirm').value = ''; $('#rs-go').disabled = true; lastSession = null; paintStorage(); pollSummary();
  };
}

/* ---------- boot ---------- */
await pollLive(); await pollSummary(); go();
