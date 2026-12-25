/* Who is signed in and what they may do. The server checks every request (cockpit/access.py); this only keeps
   buttons a person cannot use out of their way. COCKPIT_ME is written into each page by the server. */
(function () {
  'use strict';
  const me = window.COCKPIT_ME || { role: null, mode: 'local' }, rank = { viewer: 1, analyst: 2, admin: 3 };
  const can = need => (rank[me.role] || 0) >= rank[need];
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  // controls by what they do, wherever a page or theme draws them
  const ANALYST = ['[data-min=analyst]', '#runBtn', '[data-runtask]', 'a[href^="/?run="]', '[data-inv]', '[data-investigate]', '[data-ack]', '[data-ackall]', '.btn[data-todo]', '[data-run]'];
  const ADMIN = ['[data-min=admin]', 'button[data-mode]', 'a[href="/setup"]', 'a[href^="/setup#"]', 'a[href^="//setup"]'];
  const css = [];
  if (!can('analyst')) css.push(ANALYST.join(',') + '{display:none!important}', '.chk[data-todo]{pointer-events:none;opacity:.45}');
  if (!can('admin')) css.push(ADMIN.join(',') + '{display:none!important}');
  if (can('admin')) css.push('[data-notfor=admin]{display:none!important}');
  css.push('.me b{display:block}.me a{color:inherit}', '#signedout{position:fixed;left:50%;top:18px;transform:translateX(-50%);z-index:99;display:flex;gap:14px;align-items:center;padding:12px 16px;border-radius:12px;background:var(--panel2);border:1px solid rgba(var(--a),.5);color:var(--ink);font:14px/1.4 "Segoe UI",-apple-system,system-ui,sans-serif;box-shadow:0 12px 40px var(--shadow);pointer-events:auto}',
    '#signedout button{font:inherit;font-weight:600;padding:7px 14px;border-radius:9px;border:0;background:var(--accent);color:var(--on-accent);cursor:pointer}');
  const st = document.createElement('style'); st.textContent = css.join('\n'); document.head.appendChild(st);

  // A sign-in that ran out: say so and offer the way back, instead of a page that quietly stops updating.
  function signedOut() { if (document.getElementById('signedout') || !document.body) return;
    const d = document.createElement('div'); d.id = 'signedout'; d.setAttribute('role', 'alert');
    d.innerHTML = '<span>Your sign-in has ended.</span><button>Sign in again</button>'; d.querySelector('button').onclick = () => location.reload(); document.body.appendChild(d); }
  const raw = window.fetch.bind(window); let fails = 0;
  if (me.mode !== 'local' && me.role) window.fetch = async (u, o) => { const api = String(u).startsWith('/api/') && !String(u).startsWith('/api/health') && !String(u).startsWith('/api/bootstrap');
    try { const r = await raw(u, o);
      if (api) { fails = 0; if (r.status === 401 || (r.ok && !(r.headers.get('content-type') || '').includes('json'))) signedOut(); else if (r.status === 403) r.clone().json().then(d => { if (d.error === 'needs_role' && !d.have) location.reload(); }).catch(() => {}); }
      return r; }
    catch (e) { // Cloudflare answers an ended sign-in with a redirect the browser blocks; a restart fails the same way, so ask before saying so
      if (api && e.name !== 'AbortError' && ++fails >= 2) raw('/api/health', { cache: 'no-store', redirect: 'manual' }).then(h => { if (h.type === 'opaqueredirect' || h.ok) signedOut(); }).catch(() => {});
      throw e; } };

  const chip = () => me.mode === 'local' ? '' : `<div class="me"><b title="${esc(me.email)}">${esc(me.name || me.email)}</b><span>${esc(me.label)}${me.sign_out ? ` · <a href="${esc(me.sign_out)}">Sign out</a>` : ''}</span></div>`;
  window.Me = { ...me, can, chip };
})();
