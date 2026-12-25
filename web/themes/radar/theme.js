/* Radar theme: 2D phosphor scope on a canvas, where every mark is a fact.
   - Each agent is a blip. The dots around it are its last 10 runs (newest at the top, clockwise): green completed,
     amber results to review, red didn't complete, blue running. Its text adds runs this week, open steps and next run.
   - The centre is the main agent; its colour is the overall status (green fine, amber an incident has no agent, red a person is needed).
   - Incidents are contacts on the outer band as a 7-day clock: newest on the right, a week old on the left. Size is severity,
     colour is where the agents are on it, and a dashed line ties it to the Investigation blip while an agent works it.
   - The bezel is the 24-hour schedule: dots are scheduled runs, purple marks are handovers, the white hand is now.
   Drag to pan, scroll or pinch to zoom, double-click to reset. Hover explains any mark; click opens it. The Live view is silent. */
(function () {
'use strict';
let C, M, U, on, stage, cv, g, WD, W = 0, H = 0, cx = 0, cy = 0, RR = 100, T = 0, sweep = 0, hover = null, tip;
const TEAM = { blue: '#5CC8FF', red: '#FF6B7A', green: '#39FF9C', core: '#C8FFE0' }, AMBER = '#FFC46B';
const BEAR = { triage: 200, investigation: 222, threat_intel: 244, detection: 266, recon: 312, pentest: 346, posture: 40, identity: 62, remediation: 84 }; // degrees, 0 = up, clockwise
const A = {}, FX = [], typed = {}, view = { s: 1, x: 0, y: 0 };
let marks = [], lastView = '';  // hit targets in world coordinates, rebuilt every frame
const pos = (bearing, r) => { const a = (bearing - 90) * Math.PI / 180; return { x: cx + Math.cos(a) * r, y: cy + Math.sin(a) * r }; };
const txt = (t, x, y) => { const c = g.strokeStyle, w = g.lineWidth; g.lineJoin = 'round'; g.strokeStyle = 'rgba(1,8,5,.9)'; g.lineWidth = 4 / view.s; g.strokeText(t, x, y); g.strokeStyle = c; g.lineWidth = w; g.fillText(t, x, y); };      // readable over any line
const font = (w, px) => `${w} ${px}px ` + getComputedStyle(document.body).getPropertyValue('--font');
function resize() { const dpr = Math.min(devicePixelRatio, 2); W = innerWidth; H = innerHeight; cv.width = W * dpr; cv.height = H * dpr;
  const L = M.layout || { right: 0, top: 76 }; const left = 40, right = L.right + 40, top = L.top || 0; cx = left + (W - left - right) / 2; cy = top + (H - top) / 2; RR = Math.min((W - left - right) / 2 - 70, (H - top) / 2 - 90); }
function typeTo(k, text) { typed[k] = { text, n: M.fastForward ? text.length : 0 }; }
function fx(kind, o) { if (M.fastForward) return; FX.push({ kind, t: 0, ...o }); if (FX.length > 120) FX.shift(); }
const toWorld = (x, y) => ({ x: (x - cx) / view.s + cx - view.x, y: (y - cy) / view.s + cy - view.y });
const ageTxt = h => h < 1 ? Math.max(1, Math.round(h * 60)) + 'm' : h < 48 ? Math.round(h) + 'h' : Math.round(h / 24) + 'd';

function draw(dt) { T += dt; sweep = (sweep + dt * (U.reduced ? 0 : 70)) % 360; const dpr = Math.min(devicePixelRatio, 2); marks = [];
  g.setTransform(dpr, 0, 0, dpr, 0, 0); const vk = view.s + ',' + view.x + ',' + view.y; g.fillStyle = vk === lastView ? 'rgba(1,8,5,.32)' : 'rgb(1,8,5)'; g.fillRect(0, 0, W, H); lastView = vk; // phosphor persistence, cleared when the view moves
  g.save(); g.translate(cx, cy); g.scale(view.s, view.s); g.translate(-cx + view.x, -cy + view.y); g.lineWidth = 1 / view.s;
  for (let i = 1; i <= 4; i++) { g.strokeStyle = `rgba(57,255,156,${i === 4 ? .45 : .16})`; g.beginPath(); g.arc(cx, cy, RR * i / 4, 0, Math.PI * 2); g.stroke(); }
  g.strokeStyle = 'rgba(57,255,156,.12)'; g.beginPath(); g.moveTo(cx - RR, cy); g.lineTo(cx + RR, cy); g.moveTo(cx, cy - RR); g.lineTo(cx, cy + RR); g.stroke();
  // 24h bezel: bearing = hour * 15
  g.font = font(400, 11); g.textAlign = 'center'; g.textBaseline = 'middle';
  for (let h = 0; h < 24; h++) { const a = pos(h * 15, RR), b = pos(h * 15, RR + (h % 3 ? 6 : 12)); g.strokeStyle = 'rgba(57,255,156,.5)'; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke();
    if (h % 3 === 0) { const l = pos(h * 15, RR + 26); g.fillStyle = 'rgba(111,214,160,.8)'; txt(String(h).padStart(2, '0'), l.x, l.y); } }
  (M.profile.handovers || []).forEach(h => { const a = pos(h * 15, RR - 4), b = pos(h * 15, RR + 18); g.strokeStyle = '#B794FF'; g.lineWidth = 3 / view.s; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke(); g.lineWidth = 1 / view.s;
    const l = pos(h * 15, RR + 46); g.fillStyle = '#C9BAFF'; txt('HANDOVER ' + String(h).padStart(2, '0'), l.x, l.y); });
  const hNow = U.localHours(), dow = U.localDate(Date.now()).getUTCDay();
  M.order.forEach(k => (M.agents[k].slots || []).forEach(s => { const today = !s.days || s.days.includes(dow); const p = pos(s.h * 15, RR - 12); g.fillStyle = TEAM[M.agents[k].team]; g.globalAlpha = today ? (s.h > hNow ? 1 : .35) : .15; g.beginPath(); g.arc(p.x, p.y, 3.5, 0, Math.PI * 2); g.fill(); g.globalAlpha = 1;
    marks.push({ x: p.x, y: p.y, r: 7, kind: 'slot', k, s }); }));
  { const a = pos(hNow * 15, RR - 20), b = pos(hNow * 15, RR + 14); g.strokeStyle = '#fff'; g.lineWidth = 2 / view.s; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke(); g.lineWidth = 1 / view.s; }
  // sweep
  const sg = g.createConicGradient ? g.createConicGradient((sweep - 90 - 40) * Math.PI / 180, cx, cy) : null;
  if (sg) { sg.addColorStop(0, 'rgba(57,255,156,0)'); sg.addColorStop(40 / 360, 'rgba(57,255,156,.18)'); sg.addColorStop(40.5 / 360, 'rgba(57,255,156,0)'); g.fillStyle = sg; g.beginPath(); g.moveTo(cx, cy); g.arc(cx, cy, RR, 0, Math.PI * 2); g.fill(); }
  // incident clock: outer band, newest at +60°, a week old at -60°
  { const a0 = pos(-62, RR * .9), a1 = pos(62, RR * .9); g.fillStyle = 'rgba(255,224,102,.75)'; g.font = font(600, 11); txt('7 DAYS', a0.x - 4, a0.y - 16); txt('NOW', a1.x + 30, a1.y + 4);
    const t = pos(0, RR * .78); txt('INCIDENTS · LAST 7 DAYS', t.x, t.y); }
  const INV = A.investigation, tags = [];
  WD.layoutIncidents(U.shownIncidents().slice(0, 24)).forEach(sp => { const inc = sp.inc, sev = WD.sevRank(inc.severity), ag = WD.agentOf(inc), col = (WD.incident[ag.k] || WD.incident.none)[0];
    const b = 60 - ((-20 - sp.deg) / 140) * 120, p = pos(b, RR * (.9 + sp.row * .06)), z = 4 + sev * 2;
    if (ag.k === 'working' && INV) { g.strokeStyle = WD.outcome.running; g.setLineDash([4 / view.s, 5 / view.s]); g.lineDashOffset = -T * 20; g.globalAlpha = .7; g.beginPath(); g.moveTo(p.x, p.y); g.lineTo(INV.x, INV.y); g.stroke(); g.setLineDash([]); g.globalAlpha = 1; }
    const lit = Math.max(0, 1 - (((sweep - ((b + 360) % 360)) + 360) % 360) / 120);
    g.globalAlpha = .55 + lit * .45; g.strokeStyle = col; g.fillStyle = col; g.lineWidth = 1.5 / view.s; g.beginPath(); g.moveTo(p.x, p.y - z - 2); g.lineTo(p.x + z, p.y + z * .8); g.lineTo(p.x - z, p.y + z * .8); g.closePath(); ag.k === 'none' ? g.stroke() : g.fill();
    if (ag.k === 'none') { g.beginPath(); g.arc(p.x, p.y, z + 6 + Math.sin(T * 4 + sp.u * 9) * 2, 0, Math.PI * 2); g.stroke(); } g.lineWidth = 1 / view.s;
    g.globalAlpha = 1; tags.push({ t: '#' + inc.id + ' ' + ageTxt(sp.ageH), x: p.x, y: p.y, z, col, w: (ag.k === 'none' ? 100 : 0) + sev * 10 - sp.ageH / 100 }); marks.push({ x: p.x, y: p.y, r: z + 6, kind: 'inc', inc }); });
  // names go outward from the band, the ones that need someone first; a name with no room is left to the hover card
  { g.font = font(600, 11); const placed = tags.map(t => [t.x - t.z, t.y - t.z, t.x + t.z, t.y + t.z]); tags.sort((a, b) => b.w - a.w).forEach(t => { const w = g.measureText(t.t).width + 6, own = placed.findIndex(q => q[0] === t.x - t.z && q[1] === t.y - t.z);
      for (const [dx, dy] of [[t.z + 6 + w / 2, 0], [0, -t.z - 12], [0, t.z + 12], [-t.z - 6 - w / 2, 0]]) { const x = t.x + dx, y = t.y + dy, r = [x - w / 2, y - 7, x + w / 2, y + 7]; if (placed.some((q, i) => i !== own && r[0] < q[2] && r[2] > q[0] && r[1] < q[3] && r[3] > q[1])) continue; placed.push(r); g.fillStyle = t.col; txt(t.t, x, y); break; } }); }
  // core: colour is the overall status
  const tone = WD.toneColor[WD.tone(M, U)], c = (M.state && M.state.counters) || {}, unc = U.uncovered().length;
  const pulse = 1 + Math.sin(T * 3) * .15; g.fillStyle = tone; g.beginPath(); g.arc(cx, cy, 7 * pulse, 0, Math.PI * 2); g.fill(); g.strokeStyle = tone; g.beginPath(); g.arc(cx, cy, 15, 0, Math.PI * 2); g.stroke();
  g.font = font(600, 12); g.fillStyle = 'rgba(200,255,224,.95)'; txt('MAIN AGENT', cx, cy + 30); g.font = font(400, 11); g.fillStyle = 'rgba(111,214,160,.95)';
  txt([c.running ? c.running + ' running' : 'nothing running', c.needs_input ? c.needs_input + ' waiting for you' : '', unc ? unc + ' with no agent' : 'all incidents covered'].filter(Boolean).join(' · '), cx, cy + 45);
  if (typed.orchestrator) { g.fillStyle = '#C8FFE0'; txt(typed.orchestrator.text.slice(0, typed.orchestrator.n).slice(0, 70), cx, cy + 60); }
  marks.push({ x: cx, y: cy, r: 16, kind: 'core' });
  // fx: hand-off tracers, returns, pings
  for (let i = FX.length - 1; i >= 0; i--) { const f = FX[i]; f.t += dt; const P = A[f.agent]; if (!P) { FX.splice(i, 1); continue; }
    if (f.kind === 'tracer' || f.kind === 'return') { const u = Math.min(1, f.t / .9); const from = f.kind === 'tracer' ? { x: cx, y: cy } : P, to = f.kind === 'tracer' ? P : { x: cx, y: cy };
      const x = from.x + (to.x - from.x) * u, y = from.y + (to.y - from.y) * u; g.strokeStyle = f.col; g.setLineDash([4, 6]); g.globalAlpha = 1 - u * .5; g.beginPath(); g.moveTo(from.x, from.y); g.lineTo(x, y); g.stroke(); g.setLineDash([]);
      g.fillStyle = '#fff'; g.beginPath(); g.arc(x, y, 3, 0, Math.PI * 2); g.fill(); g.globalAlpha = 1; if (u >= 1) { FX.splice(i, 1); if (f.kind === 'tracer') fx('ping', { agent: f.agent, col: f.col, big: true }); } }
    else if (f.kind === 'ping') { const u = f.t / (f.big ? 1.2 : .7); g.strokeStyle = f.col; g.globalAlpha = Math.max(0, 1 - u); g.beginPath(); g.arc(P.x, P.y, 8 + u * (f.big ? 46 : 22), 0, Math.PI * 2); g.stroke(); g.globalAlpha = 1; if (u >= 1) FX.splice(i, 1); } }
  // agents: blip, ring of last runs, facts
  M.order.forEach(k => { const a = M.agents[k], P = A[k]; if (!P) return; const col = a.st === 'blocked' ? AMBER : TEAM[a.team]; const w = a.st === 'working', dim = M.focused && M.focused !== k, f = WD.facts(a);
    g.globalAlpha = dim ? .35 : 1; g.strokeStyle = col; g.fillStyle = col;
    if (a.st === 'blocked') { if (Math.floor(T * 4) % 2) g.fillRect(P.x - 7, P.y - 7, 14, 14); g.strokeRect(P.x - 10, P.y - 10, 20, 20); }
    else { g.beginPath(); g.arc(P.x, P.y, w ? 7 + Math.sin(T * 8) * 1.5 : 5, 0, Math.PI * 2); w || a.st === 'done' ? g.fill() : g.stroke(); }
    if (w) { g.beginPath(); g.arc(P.x, P.y, 26, T * 4, T * 4 + 1.2); g.stroke(); }
    f.hist.forEach((r, i) => { const t = -Math.PI / 2 + i * (Math.PI * 2 / 10), x = P.x + Math.cos(t) * 17, y = P.y + Math.sin(t) * 17; g.fillStyle = WD.outcome[r.h] || WD.outcome.clean;
      g.globalAlpha = (dim ? .35 : 1) * (r.h === 'running' ? .6 + Math.abs(Math.sin(T * 3)) * .4 : 1); g.beginPath(); g.arc(x, y, 2.8, 0, Math.PI * 2); g.fill(); marks.push({ x, y, r: 5, kind: 'run', k, run: r, idx: i + 1 }); });
    g.globalAlpha = dim ? .35 : 1;
    if (M.focused === k || (hover && hover.k === k && hover.kind === 'agent')) { g.strokeStyle = col; g.lineWidth = 2 / view.s; const s = 30; [[-1, -1], [1, -1], [1, 1], [-1, 1]].forEach(([sx, sy]) => { g.beginPath(); g.moveTo(P.x + sx * s, P.y + sy * (s - 8)); g.lineTo(P.x + sx * s, P.y + sy * s); g.lineTo(P.x + sx * (s - 8), P.y + sy * s); g.stroke(); }); g.lineWidth = 1 / view.s; }
    // labels sit toward the inside of the scope, so the left-hand agents never run off the screen
    // labels point outward, and turn inward only where outward would run off the screen
    const nx = WD.nextRun(a, U), factTxt = a.st === 'idle' ? `${f.runs7} ${f.runs7 === 1 ? 'run' : 'runs'} · ${f.open} open ${f.open === 1 ? 'step' : 'steps'}` : a.st.toUpperCase() + (a.tools ? ' · ' + a.tools + ' CALLS' : '') + (a.st === 'done' ? ' · REPORT IN' : '');
    g.font = font(400, 11); const tw = Math.max(g.measureText(factTxt).width, 120) + 30, sx = x0 => (x0 - cx + view.x) * view.s + cx, Lr = (M.layout || {}).right || 0;
    let right = P.x >= cx; if (right && sx(P.x + tw) > W - Lr - 8) right = false; else if (!right && sx(P.x - tw) < 8) right = true;
    g.textAlign = right ? 'left' : 'right'; const tx = P.x + (right ? 28 : -28);
    g.font = font(600, 13); g.fillStyle = col; txt(a.short.toUpperCase(), tx, P.y - 8);
    g.font = font(400, 11); g.fillStyle = 'rgba(111,214,160,.9)';
    txt(factTxt, tx, P.y + 7);
    const ty = typed[k]; if (ty && (w || a.st === 'blocked')) { g.fillStyle = '#C8FFE0'; txt(ty.text.slice(0, ty.n).slice(0, 46), tx, P.y + 22); }
    g.textAlign = 'center'; g.globalAlpha = 1; marks.push({ x: P.x, y: P.y, r: 12, kind: 'agent', k }); });
  Object.values(typed).forEach(t => { if (t.n < t.text.length) t.n += dt * 60; });
  g.restore();
  // legend in screen space, bottom left
  g.font = font(400, 11); g.textAlign = 'left'; let lx = 24; const ly = H - 20;
  [[WD.outcome.clean, 'completed'], [WD.outcome.issues, 'to review'], [WD.outcome.failed, "didn't complete"], [WD.outcome.running, 'running']].forEach(([c2, t]) => { g.fillStyle = c2; g.beginPath(); g.arc(lx + 4, ly, 4, 0, Math.PI * 2); g.fill(); g.fillStyle = 'rgba(111,214,160,.85)'; txt(t, lx + 12, ly + 1); lx += g.measureText(t).width + 28; }); }

function wire() {
  on('layout', resize);
  on('mission_start', () => { Object.keys(typed).forEach(k => delete typed[k]); });
  on('handoff', p => fx('tracer', { agent: p.to, col: TEAM[M.agents[p.to].team] }));
  on('step', p => typeTo(p.agent, p.text));
  on('activity', p => { if (Math.random() < .5) fx('ping', { agent: p.agent, col: TEAM[M.agents[p.agent].team] }); });
  on('blocked', p => { if (p.hard) fx('ping', { agent: p.agent, col: AMBER, big: true }); });
  on('agent_done', p => fx('return', { agent: p.agent, col: '#C8FFE0' }));
  on('focus', ({ agent }) => { const P = A[agent]; if (P) { view.s = 1.8; view.x = cx - P.x; view.y = cy - P.y; } });
  on('home', () => { view.s = 1; view.x = 0; view.y = 0; });
}
function nearest(x, y) { const w = toWorld(x, y); let best = null, bd = 1e9;
  marks.forEach(m => { const d = Math.hypot(m.x - w.x, m.y - w.y); if (d < m.r / Math.min(1, view.s) + 2 && d < bd) { bd = d; best = m; } }); return best; }
function explain(m) { if (m.kind === 'inc') { const ag = WD.agentOf(m.inc); return `<b>#${U.esc(m.inc.id)} · ${U.esc(m.inc.severity)}</b><br>${U.esc(m.inc.title)}<br><span style="color:${(WD.incident[ag.k] || WD.incident.none)[0]}">${U.esc(ag.label)}</span><br><i>Click to open</i>`; }
  if (m.kind === 'run') return `<b>${U.esc(M.agents[m.k].short)}: run ${m.idx} of the last ${WD.facts(M.agents[m.k]).hist.length} (1 = newest)</b><br>${U.esc(WD.outcomeText[m.run.h] || m.run.h)} · ${U.esc(U.dayLbl(U.parseT(m.run.t)))} ${U.hhmm(U.parseT(m.run.t))}<br><i>Click to open the report</i>`;
  if (m.kind === 'agent') { const f = WD.facts(M.agents[m.k]), nx = WD.nextRun(M.agents[m.k], U); return `<b>${U.esc(M.agents[m.k].name)}</b><br>${f.runs7} runs this week · ${f.open} open steps · ${nx ? 'next run ' + nx : 'not scheduled'}<br>Dots around it are its last 10 runs, newest at the top.<br><i>Click to focus</i>`; }
  if (m.kind === 'slot') return `<b>${U.esc(M.agents[m.k].name)}</b><br>Scheduled ${String(Math.floor(m.s.h)).padStart(2, '0')}:${String(Math.round((m.s.h % 1) * 60)).padStart(2, '0')} ${U.esc(M.profile.tz_name)}${m.s.days ? ' · ' + m.s.days.map(d => ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d]).join(', ') : ''}`;
  return '<b>Main agent</b><br>Colour: green all covered, amber an incident has no agent, red someone is needed.<br><i>Click to reset the view</i>'; }
function input() { let drag = null;
  cv.style.cursor = 'grab'; cv.style.touchAction = 'none'; cv.addEventListener('contextmenu', e => e.preventDefault());
  cv.addEventListener('pointerdown', e => { drag = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false }; cv.setPointerCapture && cv.setPointerCapture(e.pointerId); });
  cv.addEventListener('pointermove', e => { if (drag) { const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (drag.moved) { view.x = drag.vx + dx / view.s; view.y = drag.vy + dy / view.s; tip.style.display = 'none'; cv.style.cursor = 'grabbing'; return; } }
    hover = nearest(e.clientX, e.clientY); cv.style.cursor = hover ? 'pointer' : 'grab';
    if (hover) { tip.innerHTML = explain(hover); tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 14) + 'px'; } else tip.style.display = 'none'; });
  cv.addEventListener('pointerup', e => { const was = drag; drag = null; cv.style.cursor = 'grab'; if (!was || was.moved) return; const m = nearest(e.clientX, e.clientY); if (!m) return;
    if (m.kind === 'inc') C.openIncident(m.inc.id); else if (m.kind === 'run') C.openSession(m.run.session); else if (m.kind === 'agent') C.focus(m.k); else if (m.kind === 'core') C.home(); });
  cv.addEventListener('pointerleave', () => { tip.style.display = 'none'; });
  cv.addEventListener('wheel', e => { e.preventDefault(); const trackpadPan = !e.ctrlKey && (Math.abs(e.deltaX) > .5 || (e.deltaMode === 0 && Math.abs(e.deltaY) < 40 && !Number.isInteger(e.deltaY / 4)));
    if (trackpadPan) { view.x -= e.deltaX / view.s; view.y -= e.deltaY / view.s; return; }
    const f = Math.exp(-(e.ctrlKey ? e.deltaY * .01 : Math.sign(e.deltaY) * Math.min(Math.abs(e.deltaY), 120) * .0015)), w = toWorld(e.clientX, e.clientY);
    view.s = U.clamp(view.s * f, .5, 4); const w2 = toWorld(e.clientX, e.clientY); view.x += w2.x - w.x; view.y += w2.y - w.y; }, { passive: false });
  cv.addEventListener('dblclick', () => { view.s = 1; view.x = 0; view.y = 0; }); }

window.Cockpit.registerTheme({
  id: 'radar', name: 'Radar (2D)',
  colorOf: k => k === 'orchestrator' ? '#C8FFE0' : TEAM[(M.agents[k] || {}).team] || '#39FF9C',
  init(ctx) { ({ Cockpit: C, M, U, on, stage } = ctx); WD = window.World; cv = document.createElement('canvas'); stage.appendChild(cv); g = cv.getContext('2d'); addEventListener('resize', resize); resize();
    tip = document.createElement('div'); tip.id = 'radarTip'; document.body.appendChild(tip); input(); wire(); },
  frame(dt) { M.order.forEach(k => { A[k] = pos(BEAR[k] ?? 0, RR * .58); }); draw(dt); }
});
})();
