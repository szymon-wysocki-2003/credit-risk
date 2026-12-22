// Stroke icons (Lucide, ISC licence) used across the pages: window.ICON('wallet')
(function () {
  const P = {
    wallet: '<path d="M19 7V4a1 1 0 0 0-1-1H5a2 2 0 0 0 0 4h15a1 1 0 0 1 1 1v4h-3a2 2 0 0 0 0 4h3a1 1 0 0 0 1-1v-2a1 1 0 0 0-1-1"/><path d="M3 5v14a2 2 0 0 0 2 2h15a1 1 0 0 0 1-1v-4"/>',
    calc: '<rect x="4" y="2" width="16" height="20" rx="2"/><path d="M8 6h8M8 14h.01M12 14h.01M16 14h.01M8 18h.01M12 18h.01M16 18h.01M8 10h.01M12 10h.01M16 10h.01"/>',
    hand: '<path d="M11 15h2a2 2 0 1 0 0-4h-3c-.6 0-1.1.2-1.4.6L3 17"/><path d="m7 21 1.6-1.4c.3-.4.8-.6 1.4-.6h4c1.1 0 2.1-.4 2.8-1.2l4.6-4.4a2 2 0 0 0-2.75-2.91l-4.2 3.9"/><path d="m2 16 6 6"/><circle cx="16" cy="9" r="2.9"/><circle cx="6" cy="5" r="3"/>',
    info: '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    gauge: '<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>',
    receipt: '<path d="M4 2v20l2-1 2 1 2-1 2 1 2-1 2 1 2-1 2 1V2l-2 1-2-1-2 1-2-1-2 1-2-1-2 1Z"/><path d="M16 8h-6a2 2 0 1 0 0 4h4a2 2 0 1 1 0 4H8M12 17.5v-11"/>',
    users: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
    alert: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
    cpu: '<rect x="4" y="4" width="16" height="16" rx="2"/><rect x="9" y="9" width="6" height="6"/><path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2"/>',
    file: '<path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z"/><path d="M14 2v4a2 2 0 0 0 2 2h4"/>',
    card: '<rect x="2" y="5" width="20" height="14" rx="2"/><path d="M2 10h20"/>',
    history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5M12 7v5l4 2"/>',
    sliders: '<path d="M21 4h-7M10 4H3M21 12h-9M8 12H3M21 20h-5M12 20H3M14 2v4M8 10v4M16 18v4"/>',
    check: '<path d="M20 6 9 17l-5-5"/>',
    list: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
    shield: '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="m9 12 2 2 4-4"/>',
    chart: '<path d="M3 3v16a2 2 0 0 0 2 2h16"/><path d="M18 17V9M13 17V5M8 17v-3"/>',
    inbox: '<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
    phone: '<path d="M22 16.92v3a2 2 0 0 1-2.18 2 19.79 19.79 0 0 1-8.63-3.07 19.5 19.5 0 0 1-6-6 19.79 19.79 0 0 1-3.07-8.67A2 2 0 0 1 4.11 2h3a2 2 0 0 1 2 1.72c.13.96.36 1.9.7 2.81a2 2 0 0 1-.45 2.11L8.09 9.91a16 16 0 0 0 6 6l1.27-1.27a2 2 0 0 1 2.11-.45c.91.34 1.85.57 2.81.7A2 2 0 0 1 22 16.92z"/>',
    upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
    car: '<path d="M19 17h2c.6 0 1-.4 1-1v-3c0-.9-.7-1.7-1.5-1.9L18.4 10.5 16 7H8L5.6 10.5 3.5 11.1C2.7 11.3 2 12.1 2 13v3c0 .6.4 1 1 1h2"/><circle cx="7" cy="17" r="2"/><circle cx="17" cy="17" r="2"/><path d="M9 17h6"/>',
    hammer: '<path d="m15 12-8.4 8.4a2 2 0 1 1-3-3L12 9M17.64 15 22 10.64"/><path d="m20.91 11.7-1.25-1.25c-.6-.6-.93-1.4-.93-2.25v-.86L16.01 4.6a5.56 5.56 0 0 0-3.94-1.64H9l.92.82A6.18 6.18 0 0 1 12 8.4v1.56l2 2h2.47l2.26 1.91"/>',
    swap: '<path d="m16 3 4 4-4 4M20 7H4M8 21l-4-4 4-4M4 17h16"/>',
    cart: '<circle cx="8" cy="21" r="1"/><circle cx="19" cy="21" r="1"/><path d="M2.05 2.05h2l2.66 12.42a2 2 0 0 0 2 1.58h9.78a2 2 0 0 0 1.95-1.57l1.65-7.43H5.12"/>',
    home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h5v-6h4v6h5V9.5"/>',
    banknote: '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2"/><path d="M6 12h.01M18 12h.01"/>',
    arrow: '<path d="M5 12h14M12 5l7 7-7 7"/>',
  };
  // the server stores UTC ('YYYY-MM-DD HH:MM:SS'); every page shows the local time
  window.localTime = (t) => {
    if (!t) return '';
    const d = new Date(String(t).replace(' ', 'T') + (/[zZ]|[+-]\d\d:?\d\d$/.test(t) ? '' : 'Z'));
    if (isNaN(d)) return String(t);
    const p = (n) => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  };
  window.localToday = () => window.localTime(new Date().toISOString().slice(0, 19).replace('T', ' ')).slice(0, 10);
  window.ICON = (n, cls = 'ico') => `<svg class="${cls}" viewBox="0 0 24 24" aria-hidden="true">${P[n] || ''}</svg>`;
})();

// Shared left navigation for the analyst pages: links, current user and theme.
(function () {
  const USERS = { analyst_1: 'Risk analyst', approver_1: 'Risk approver' };
  const LINKS = [
    ['/panel', 'Queue', 'Claim and work on cases', 'inbox'],
    ['/case', 'Case', 'Review one application', 'file'],
    ['/qc', 'Quality control', 'Check automatic decisions', 'shield'],
    ['/lists', 'Client lists', 'Whitelist and blacklist', 'list'],
    ['/dashboard', 'Dashboard', 'Portfolio figures', 'chart'],
  ];
  let user = 'analyst_1', theme = 'light';
  const qsUser = new URLSearchParams(location.search).get('user');
  if (USERS[qsUser]) { try { localStorage.setItem('cr-user', qsUser); } catch (e) {} }
  try { if (USERS[localStorage.getItem('cr-user')]) user = localStorage.getItem('cr-user'); } catch (e) {}
  if (USERS[qsUser]) user = qsUser;
  try { theme = localStorage.getItem('cr-theme') || 'light'; } catch (e) {}
  window.CR_USER = user;
  // Staff API needs the signed-in user on every same-origin request.
  const _fetch = window.fetch.bind(window);
  window.fetch = (url, opt) => {
    const u = typeof url === 'string' ? url : url.url;
    if (u.startsWith('/')) { opt = { ...(opt || {}), headers: { ...((opt || {}).headers || {}), 'X-User': user } }; }
    return _fetch(url, opt);
  };
  // Cases for the queue and the case picker: the latest 200 plus every open case, however old
  // (a plain latest-200 list silently dropped older open cases from "My cases" and the queue).
  window.fetchCases = async () => {
    const open = ['NEW', 'IN_REVIEW', 'ESCALATED', 'AWAITING_SECOND_APPROVAL', 'WAITING_FOR_ADDITIONAL_DOCUMENTS'];
    const lists = await Promise.all(['/decisions?limit=200', ...open.map((s) => `/decisions?limit=200&status=${s}`)]
      .map((u) => window.fetch(u).then((r) => r.json())));
    const byId = new Map();
    lists.forEach((l) => (l.items || []).forEach((d) => byId.set(d.id, d)));
    return [...byId.values()].sort((a, b) => b.id - a.id);
  };
  const app = document.querySelector('.app');
  if (app) app.dataset.theme = theme;
  const nav = document.getElementById('nav');
  if (!nav) return;
  const path = location.pathname === '/' ? '/case' : location.pathname;
  nav.innerHTML = `
    <div class="nav-top"><div class="nav-brand">Credit Risk<br><span class="mut">Decision Engine</span></div>
      <div class="nav-online" hidden title="Time logged in today: all statuses added together, from your first status of the day"><span>Logged in</span><b id="nav-online">0:00:00</b></div></div>
    <a href="/" class="nav-home" title="Back to the start page (client or analyst)">${window.ICON('home')}<span>Home</span></a>
    <nav class="nav-links" aria-label="Main">
      ${LINKS.map(([href, label, hint, ic]) => `<a href="${href}" class="${path === href ? 'on' : ''}" ${path === href ? 'aria-current="page"' : ''}>
        ${window.ICON(ic)}<span><span>${label}</span><small>${hint}</small></span></a>`).join('')}
    </nav>
    <section class="nav-status" aria-label="My status"><div class="nav-status-h">My status</div>
      <div id="nav-st"></div><div class="nav-status-note" id="nav-st-note"></div></section>
    <div class="nav-foot">
      <label>Signed in as<select id="nav-user">${Object.entries(USERS).map(([k, v]) => `<option value="${k}" ${k === user ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
      <label>Theme<select id="nav-theme">${['light', 'gray', 'dark'].map((t) => `<option value="${t}" ${t === theme ? 'selected' : ''}>${t[0].toUpperCase() + t.slice(1)}</option>`).join('')}</select></label>
      <a href="/client" target="_blank" rel="noopener" class="mut">Client portal ↗</a>
    </div>`;
  document.getElementById('nav-user').onchange = (e) => { try { localStorage.setItem('cr-user', e.target.value); } catch (x) {} location.reload(); };
  document.getElementById('nav-theme').onchange = (e) => {
    try { localStorage.setItem('cr-theme', e.target.value); } catch (x) {}
    if (app) app.dataset.theme = e.target.value;
  };

  // Work status (Available, Break, ...) with today's time in each, on every staff page.
  // Pages that depend on it (the queue: only an Available analyst may claim) listen to 'cr-status'.
  const STATUSES = [['avail', 'Available', '#16a34a'], ['break', 'Break', '#d97706'], ['meet', 'Meeting', '#2563eb'], ['train', 'Training', '#7c3aed'], ['admin', 'Admin tasks', '#6b7280']];
  let current = 'avail', events = [];
  const evTime = (e) => new Date(e.created_at.replace(' ', 'T') + 'Z').getTime();
  const hms = (ms) => { const t = Math.floor(ms / 1000); return `${Math.floor(t / 3600)}:${String(Math.floor(t / 60) % 60).padStart(2, '0')}:${String(t % 60).padStart(2, '0')}`; };
  function totals(now) {
    const start = new Date(now); start.setHours(0, 0, 0, 0);
    const today = events.filter((e) => evTime(e) >= start.getTime());
    const tot = {};
    today.forEach((e, i) => {
      const end = i + 1 < today.length ? evTime(today[i + 1]) : now;
      tot[e.status_key] = (tot[e.status_key] || 0) + Math.max(0, end - evTime(e));
    });
    return { tot, since: today.length ? evTime(today[0]) : null };
  }
  function tick() {
    const { tot, since } = totals(Date.now());
    document.querySelectorAll('[data-st-time]').forEach((el) => { el.textContent = hms(tot[el.dataset.stTime] || 0); });
    document.getElementById('nav-online').textContent = hms(Object.values(tot).reduce((a, b) => a + b, 0));
    document.querySelector('.nav-online').hidden = !since;   // shown once the first status of the day is set
    document.getElementById('nav-st-note').textContent = !since ? 'Pick a status to start today\'s time.'
      : (current === 'avail' ? 'You can claim cases.' : 'Set yourself to Available to claim cases.') + ` Today since ${new Date(since).toTimeString().slice(0, 5)}.`;
  }
  function draw() {
    const box = document.getElementById('nav-st');
    box.innerHTML = STATUSES.map(([k, l, c]) => `<button type="button" class="nav-st ${k === current ? 'on' : ''}" data-st="${k}" aria-pressed="${k === current}">`
      + `<span class="dot" style="background:${c}"></span><span class="nav-st-l">${l}</span><span class="nav-st-t" data-st-time="${k}">0:00:00</span></button>`).join('');
    box.querySelectorAll('[data-st]').forEach((b) => b.onclick = async () => {
      if (b.dataset.st === current && totals(Date.now()).since) return;      // already in this status
      const r = await window.fetch('/analyst/status', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ analyst: user, status_key: b.dataset.st }) });
      if (!r.ok) return;
      events.push(await r.json());
      current = b.dataset.st; window.CR_STATUS = current; draw();
      document.querySelector(`#nav-st [data-st="${current}"]`)?.focus();
      document.dispatchEvent(new CustomEvent('cr-status', { detail: current }));
    });
    tick();
  }
  window.CR_STATUS = current;
  draw();
  setInterval(tick, 1000);
  window.fetch(`/analyst/status?analyst=${user}`).then((r) => r.json()).then((s) => {
    current = s.current || 'avail'; events = s.events || []; window.CR_STATUS = current; draw();
    document.dispatchEvent(new CustomEvent('cr-status', { detail: current }));
  }).catch(() => {});
})();

// Card titles with icons: <h2 class="ctitle" data-ic="chart">Title</h2>
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('h2.ctitle[data-ic]').forEach((h) => h.insertAdjacentHTML('afterbegin', window.ICON(h.dataset.ic)));
});
