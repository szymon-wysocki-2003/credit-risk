// Shared left navigation for the analyst pages: links, current user and theme.
(function () {
  const USERS = { analyst_1: 'Analyst (L1)', senior_1: 'Senior analyst (L2)', manager_1: 'Credit manager (L3)', committee_1: 'Committee (L4)' };
  const LINKS = [
    ['/panel', 'Queue', 'Claim and work on cases'],
    ['/case', 'Case', 'Review one application'],
    ['/qc', 'Quality control', 'Check automatic decisions'],
    ['/dashboard', 'Dashboard', 'Portfolio figures'],
  ];
  let user = 'analyst_1', theme = 'light';
  try { if (USERS[localStorage.getItem('cr-user')]) user = localStorage.getItem('cr-user'); } catch (e) {}
  try { theme = localStorage.getItem('cr-theme') || 'light'; } catch (e) {}
  window.CR_USER = user;
  const app = document.querySelector('.app');
  if (app) app.dataset.theme = theme;
  const nav = document.getElementById('nav');
  if (!nav) return;
  const path = location.pathname === '/' ? '/case' : location.pathname;
  nav.innerHTML = `
    <div class="nav-brand">Credit Risk<br><span class="mut">Decision Engine</span></div>
    <nav class="nav-links" aria-label="Main">
      ${LINKS.map(([href, label, hint]) => `<a href="${href}" class="${path === href ? 'on' : ''}" ${path === href ? 'aria-current="page"' : ''}>
        <span>${label}</span><small>${hint}</small></a>`).join('')}
    </nav>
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
})();
