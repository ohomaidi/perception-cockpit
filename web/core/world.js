/* Shared by the 3D themes: a free camera (orbit, pan, zoom, recentre) and the rules that turn cockpit data into a scene.
   Every rule here maps one real fact to one visual property, so the themes stay functional, not decorative. */
(function () {
'use strict';

/* ---------- free camera ----------
   Left-drag or one finger: orbit in any direction. Right-drag, Shift-drag, two-finger trackpad scroll or two fingers: pan.
   Mouse wheel, pinch or +/-: zoom. Arrow keys: pan. Double-click or Home: back to the overview. */
function OrbitCam(camera, dom, o) {
  const V3 = THREE.Vector3;
  const S = { target: new V3(...o.target), dist: o.dist, yaw: o.yaw || 0, pitch: o.pitch || .8, min: o.min || 40, max: o.max || 3000,
    vy: 0, vp: 0, goal: null, lastUser: -1e9, moved: false, fit: 1, home: null };
  S.home = { target: S.target.clone(), dist: S.dist, yaw: S.yaw, pitch: S.pitch };
  const clampP = p => Math.max(.08, Math.min(1.5, p));
  const touch = () => { S.lastUser = performance.now(); S.goal = null; };
  function pan(dx, dy) { const k = S.dist * S.fit * .0016, cy = Math.cos(S.yaw), sy = Math.sin(S.yaw);
    // screen right = (cos yaw, 0, -sin yaw); screen up on the ground = toward the camera's look direction
    S.target.x += (-dx * cy - dy * sy) * k; S.target.z += (dx * sy - dy * cy) * k; }
  function zoom(f) { S.dist = Math.max(S.min, Math.min(S.max, S.dist * f)); }
  let drag = null; const pts = new Map();
  dom.addEventListener('contextmenu', e => e.preventDefault());
  dom.addEventListener('pointerdown', e => { dom.setPointerCapture && dom.setPointerCapture(e.pointerId); pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    drag = { x: e.clientX, y: e.clientY, mode: (e.button === 2 || e.button === 1 || e.shiftKey || e.metaKey || e.ctrlKey) ? 'pan' : 'orbit', d: 0 }; S.moved = false; });
  dom.addEventListener('pointermove', e => { if (!drag) return; const p = pts.get(e.pointerId); if (!p) return;
    if (pts.size === 2) { // two fingers: pinch to zoom, move to pan
      const [a, b] = [...pts.values()], d0 = Math.hypot(a.x - b.x, a.y - b.y); pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const [c, d] = [...pts.values()], d1 = Math.hypot(c.x - d.x, c.y - d.y); if (d0 > 0) zoom(d0 / d1); pan((e.clientX - p.x) / 2, (e.clientY - p.y) / 2); touch(); S.moved = true; return; }
    const dx = e.clientX - p.x, dy = e.clientY - p.y; pts.set(e.pointerId, { x: e.clientX, y: e.clientY }); drag.d += Math.abs(dx) + Math.abs(dy); if (drag.d > 4) S.moved = true; if (!S.moved) return; touch();
    if (drag.mode === 'pan') pan(dx, dy); else { S.yaw -= dx * .006; S.pitch = clampP(S.pitch - dy * .004); S.vy = -dx * .006; S.vp = -dy * .004; } });
  const up = e => { pts.delete(e.pointerId); if (!pts.size) drag = null; };
  dom.addEventListener('pointerup', up); dom.addEventListener('pointercancel', up);
  dom.addEventListener('wheel', e => { e.preventDefault(); touch();
    const trackpadPan = !e.ctrlKey && (Math.abs(e.deltaX) > .5 || (e.deltaMode === 0 && Math.abs(e.deltaY) < 40 && !Number.isInteger(e.deltaY / 4)));
    if (e.ctrlKey) zoom(Math.exp(e.deltaY * .01)); else if (trackpadPan) pan(-e.deltaX, -e.deltaY); else zoom(Math.exp(Math.sign(e.deltaY) * Math.min(Math.abs(e.deltaY), 120) * .0015)); }, { passive: false });
  dom.addEventListener('dblclick', () => S.flyHome());
  addEventListener('keydown', e => { if (/input|textarea|select/i.test((e.target.tagName || ''))) return; const k = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
    if (k) { touch(); pan(...k); e.preventDefault(); } else if (e.key === '+' || e.key === '=') { touch(); zoom(.85); } else if (e.key === '-') { touch(); zoom(1.18); } else if (e.key === 'Home') S.flyHome(); });
  S.flyTo = (g, byUser) => { S.goal = { target: g.target ? new V3(...g.target) : S.target.clone(), dist: g.dist ?? S.dist, yaw: g.yaw ?? S.yaw, pitch: g.pitch ?? S.pitch }; if (byUser) S.lastUser = performance.now(); };
  S.flyHome = () => { S.flyTo({ target: S.home.target.toArray(), dist: S.home.dist, yaw: S.home.yaw, pitch: S.home.pitch }); S.lastUser = -1e9; };
  S.idle = () => (performance.now() - S.lastUser) / 1000;
  S.update = (dt, reduced) => {
    if (S.goal) { const k = reduced ? 1 : 1 - Math.exp(-dt * 3.2); S.target.lerp(S.goal.target, k); S.dist += (S.goal.dist - S.dist) * k;
      let dyaw = S.goal.yaw - S.yaw; dyaw = Math.atan2(Math.sin(dyaw), Math.cos(dyaw)); S.yaw += dyaw * k; S.pitch += (S.goal.pitch - S.pitch) * k;
      if (Math.abs(dyaw) < .001 && Math.abs(S.goal.dist - S.dist) < .5 && S.target.distanceTo(S.goal.target) < .5) S.goal = null; }
    else if (!drag) { S.yaw += S.vy; S.pitch = clampP(S.pitch + S.vp); S.vy *= .9; S.vp *= .9; }
    const d = S.dist * S.fit, cp = Math.cos(S.pitch);
    camera.position.set(S.target.x + Math.sin(S.yaw) * cp * d, S.target.y + Math.sin(S.pitch) * d, S.target.z + Math.cos(S.yaw) * cp * d); camera.lookAt(S.target); };
  return S;
}

/* ---------- data rules ---------- */
const W = {
  OrbitCam,
  // how a run ended -> colour
  outcome: { clean: '#3DDC84', issues: '#FFB020', failed: '#FF4D5E', running: '#4DA3FF' },
  outcomeText: { clean: 'completed', issues: 'completed, results to review', failed: "didn't complete", running: 'running now' },
  // where the agents stand on an incident -> colour and words
  incident: { none: ['#FF4D5E', 'No agent yet'], working: ['#4DA3FF', 'Agent investigating'], needs_you: ['#FFB020', 'Agent waiting for you'], report: ['#3DDC84', 'Report ready'], failed: ['#B0647A', 'Agent could not finish'] },
  sevRank: s => ({ high: 3, medium: 2, low: 1 }[String(s || '').toLowerCase()] || 0),
  // incidents laid out as a 7-day clock: newest at the right end of the arc, a week old at the left end.
  // Incidents of the same age are spread apart (min gap) so none hides another; overflow goes to an outer row.
  layoutIncidents(list) { const now = Date.now(), A0 = -20, SPAN = 140, GAP = 7;
    const rows = list.map(inc => ({ inc, ageH: Math.max(0, (now - Date.parse(inc.created_at)) / 36e5) })).sort((a, b) => a.ageH - b.ageH);
    let last = -1e9, row = 0;
    rows.forEach(r => { let d = Math.min(1, r.ageH / 168) * SPAN; if (d < last + GAP) d = last + GAP; if (d > SPAN) { row++; d = (row * 3) % SPAN; } last = d; r.deg = A0 - d; r.ang = r.deg * Math.PI / 180; r.row = row; });
    return rows; },
  agentOf: inc => inc.agent || { k: (inc.covered_by || []).length ? 'working' : 'none', label: (inc.covered_by || []).length ? 'Agent investigating' : 'No agent yet' },
  // overall tone for the hub: red if anything waits on a person or a high incident has no agent, amber if anything has no agent, else green
  tone(M, U) { const c = (M.state && M.state.counters) || {}; const unc = U.uncovered(); if (c.needs_input || unc.some(i => W.sevRank(i.severity) === 3)) return 'urgent'; return unc.length ? 'attention' : 'ok'; },
  toneColor: { ok: '#3DDC84', attention: '#FFB020', urgent: '#FF4D5E' },
  // next scheduled run for an agent, from its slots
  nextRun(A, U) { const slots = A.slots || [], s = window.Cockpit && window.Cockpit.M.state; if (!slots.length || (s && s.autopilot)) return null; const now = U.localHours(), dow = U.localDate(Date.now()).getUTCDay();
    for (let d = 0; d < 8; d++) { const day = (dow + d) % 7; const c = slots.filter(s => (!s.days || s.days.includes(day)) && (d > 0 || s.h > now)).sort((a, b) => a.h - b.h)[0];
      if (c) { const hh = String(Math.floor(c.h)).padStart(2, '0') + ':' + String(Math.round((c.h % 1) * 60)).padStart(2, '0'); return (d === 0 ? 'today ' : d === 1 ? 'tomorrow ' : ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][day] + ' ') + hh; } } return null; },
  facts(A) { const l = A.live || {}; return { hist: (l.history || []).slice(0, 10), runs7: l.runs_7d || 0, open: l.open_steps || 0 }; },
  TEAM: { blue: 'Response', red: 'Offensive testing', green: 'Hardening' },
  // keep screen labels from landing on each other: higher priority keeps its details, the other drops to its name, then fades
  declutter(items) { const placed = ['#rtChip', '#note.on', '#cap:not(.off) .in', '#replayBtn', '#tp'].map(q => document.querySelector(q)).filter(e => e && e.offsetWidth).map(e => e.getBoundingClientRect()), hit = r => placed.some(p => r.left < p.right && r.right > p.left && r.top < p.bottom && r.bottom > p.top);
    items.filter(x => x.el.style.display !== 'none').sort((a, b) => b.pri - a.pri).forEach(x => { x.el.classList.remove('compact', 'faded'); x.el.style.marginTop = '';
      let r = x.el.getBoundingClientRect(); if (hit(r)) { x.el.classList.add('compact'); r = x.el.getBoundingClientRect(); }
      if (hit(r) && x.nudge) { for (const dy of [22, -22, 44, -44, 66, -66, 88, -88]) { x.el.style.marginTop = dy + 'px'; r = x.el.getBoundingClientRect(); if (!hit(r)) break; } }
      if (hit(r)) { if (x.nudge) x.el.style.marginTop = ''; else { x.el.classList.add('faded'); return; } r = x.el.getBoundingClientRect(); }
      placed.push(r); }); }
};
window.World = W;
})();
