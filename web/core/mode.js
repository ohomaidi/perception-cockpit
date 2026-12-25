/* Dark or light, chosen by each person and remembered in their browser. Loaded in <head>, so a page never flashes the other one.
   Any element with data-modebtn becomes the switch. */
(function () {
  'use strict';
  const KEY = 'cockpitMode', root = document.documentElement;
  const read = () => { try { return localStorage.getItem(KEY) === 'light' ? 'light' : 'dark'; } catch (e) { return 'dark'; } };
  const SUN = '<circle cx="12" cy="12" r="4.2"/><path d="M12 2.5v2.4M12 19.1v2.4M2.5 12h2.4M19.1 12h2.4M5.3 5.3L7 7M17 17l1.7 1.7M18.7 5.3L17 7M7 17l-1.7 1.7"/>', MOON = '<path d="M20 14.2A8.3 8.3 0 0 1 9.8 4 8.3 8.3 0 1 0 20 14.2z"/>';
  function paint() { document.querySelectorAll('[data-modebtn]').forEach(b => { const to = api.mode === 'light' ? 'dark' : 'light', t = 'Switch to ' + to + ' mode';
    b.title = t; b.setAttribute('aria-label', t); b.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${to === 'light' ? SUN : MOON}</svg>` + (b.dataset.lookbtn === 'text' ? ' ' + to[0].toUpperCase() + to.slice(1) + ' mode' : ''); }); }
  function apply(m) { const was = api.mode; api.mode = m; root.dataset.look = m; paint(); if (was !== m) dispatchEvent(new CustomEvent('cockpitmode', { detail: m })); }
  const api = window.CockpitMode = { mode: read(), get light() { return api.mode === 'light'; }, paint, set(m) { try { localStorage.setItem(KEY, m); } catch (e) { } apply(m); } };
  root.dataset.look = api.mode;
  addEventListener('DOMContentLoaded', paint);
  addEventListener('storage', e => { if (e.key === KEY) apply(read()); });       // the other open tabs follow
  document.addEventListener('click', e => { const b = e.target.closest && e.target.closest('[data-modebtn]'); if (b) api.set(api.light ? 'dark' : 'light'); });
})();
