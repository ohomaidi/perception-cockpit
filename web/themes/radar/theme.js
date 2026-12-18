/* Radar theme: 2D phosphor scope on a canvas. Same engine events as every theme; nothing shared with holo. */
(function () {
'use strict';
let C, M, U, on, stage, cv, g, W = 0, H = 0, cx = 0, cy = 0, RR = 100, T = 0, sweep = 0, hoverK = null;
const GREEN = '#39FF9C', TEAM = { blue: '#5CC8FF', red: '#FF6B7A', green: '#39FF9C', core: '#C8FFE0' }, AMBER = '#FFC46B';
const BEAR = { triage: 200, investigation: 222, threat_intel: 244, detection: 266, recon: 318, pentest: 340, posture: 40, identity: 62, remediation: 84 }; // degrees, 0 = up, clockwise
const A = {}, FX = [], typed = {};
let ctxA = null, sOn = true;
function snd(freq, dur = .12, amp = .04, type = 'sine') { if (!ctxA || !sOn || M.fastForward) return; const t = ctxA.currentTime, o = ctxA.createOscillator(), gn = ctxA.createGain(); o.type = type; o.frequency.setValueAtTime(freq, t); o.frequency.exponentialRampToValueAtTime(freq * .6, t + dur); gn.gain.setValueAtTime(amp, t); gn.gain.exponentialRampToValueAtTime(.0005, t + dur); o.connect(gn); gn.connect(ctxA.destination); o.start(t); o.stop(t + dur + .02); }
const pos = (bearing, r) => { const a = (bearing - 90) * Math.PI / 180; return { x: cx + Math.cos(a) * r, y: cy + Math.sin(a) * r }; };
function resize() { const dpr = Math.min(devicePixelRatio, 2); W = innerWidth; H = innerHeight; cv.width = W * dpr; cv.height = H * dpr; g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const L = M.layout || { right: 0, top: 76 }; const left = 40, right = L.right + 40, top = L.top || 0; cx = left + (W - left - right) / 2; cy = top + (H - top) / 2; RR = Math.min((W - left - right) / 2 - 70, (H - top) / 2 - 90); }
function typeTo(k, text) { typed[k] = { text, n: M.fastForward ? text.length : 0 }; }
function fx(kind, o) { if (M.fastForward) return; FX.push({ kind, t: 0, ...o }); if (FX.length > 120) FX.shift(); }

function draw(dt) { T += dt; sweep = (sweep + dt * 70) % 360;
  g.fillStyle = 'rgba(1,8,5,.32)'; g.fillRect(0, 0, W, H); // phosphor persistence
  g.save(); g.lineWidth = 1;
  for (let i = 1; i <= 4; i++) { g.strokeStyle = `rgba(57,255,156,${i === 4 ? .45 : .16})`; g.beginPath(); g.arc(cx, cy, RR * i / 4, 0, Math.PI * 2); g.stroke(); }
  g.strokeStyle = 'rgba(57,255,156,.12)'; g.beginPath(); g.moveTo(cx - RR, cy); g.lineTo(cx + RR, cy); g.moveTo(cx, cy - RR); g.lineTo(cx, cy + RR); g.stroke();
  // 24h bezel: bearing = hour * 15
  g.font = '11px ' + getComputedStyle(document.body).getPropertyValue('--font'); g.textAlign = 'center'; g.textBaseline = 'middle';
  for (let h = 0; h < 24; h++) { const a = pos(h * 15, RR), b = pos(h * 15, RR + (h % 3 ? 6 : 12)); g.strokeStyle = 'rgba(57,255,156,.5)'; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke();
    if (h % 3 === 0) { const l = pos(h * 15, RR + 26); g.fillStyle = 'rgba(111,214,160,.8)'; g.fillText(String(h).padStart(2, '0'), l.x, l.y); } }
  (M.profile.handovers || []).forEach(h => { const a = pos(h * 15, RR - 4), b = pos(h * 15, RR + 18); g.strokeStyle = '#B794FF'; g.lineWidth = 3; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke(); g.lineWidth = 1;
    const l = pos(h * 15, RR + 46); g.fillStyle = '#C9BAFF'; g.fillText('HANDOVER ' + String(h).padStart(2, '0'), l.x, l.y); });
  const hNow = U.localHours(), dow = U.localDate(Date.now()).getUTCDay();
  M.order.forEach(k => (M.agents[k].slots || []).forEach(s => { const today = !s.days || s.days.includes(dow); const p = pos(s.h * 15, RR - 12); g.fillStyle = TEAM[M.agents[k].team]; g.globalAlpha = today ? (s.h > hNow ? 1 : .35) : .15; g.beginPath(); g.arc(p.x, p.y, 3.5, 0, Math.PI * 2); g.fill(); g.globalAlpha = 1; }));
  { const a = pos(hNow * 15, RR - 20), b = pos(hNow * 15, RR + 14); g.strokeStyle = '#fff'; g.lineWidth = 2; g.beginPath(); g.moveTo(a.x, a.y); g.lineTo(b.x, b.y); g.stroke(); g.lineWidth = 1; }
  // sweep
  const sg = g.createConicGradient ? g.createConicGradient((sweep - 90 - 40) * Math.PI / 180, cx, cy) : null;
  if (sg) { sg.addColorStop(0, 'rgba(57,255,156,0)'); sg.addColorStop(40 / 360, 'rgba(57,255,156,.22)'); sg.addColorStop(40.5 / 360, 'rgba(57,255,156,0)'); g.fillStyle = sg; g.beginPath(); g.moveTo(cx, cy); g.arc(cx, cy, RR, 0, Math.PI * 2); g.fill(); }
  { const e = pos(sweep, RR); g.strokeStyle = 'rgba(57,255,156,.8)'; g.beginPath(); g.moveTo(cx, cy); g.lineTo(e.x, e.y); g.stroke(); }
  // incidents: contacts on the outer band, upper arc
  const incs = U.activeIncidents().slice(0, 14);
  incs.forEach((inc, i) => { const b = -60 + i * (120 / Math.max(1, incs.length - 1)); const p = pos(b, RR * .9); const sev = (inc.severity || '').toLowerCase(); const col = sev === 'high' ? '#FF6B7A' : sev === 'medium' ? AMBER : '#9FB0A8';
    const lit = Math.max(0, 1 - (((sweep - ((b + 360) % 360)) + 360) % 360) / 120); const unc = !(inc.covered_by || []).length;
    g.globalAlpha = .35 + lit * .65; g.strokeStyle = col; g.lineWidth = 1.5; g.beginPath(); g.moveTo(p.x, p.y - 7); g.lineTo(p.x + 6, p.y + 5); g.lineTo(p.x - 6, p.y + 5); g.closePath(); g.stroke();
    if (unc) { g.beginPath(); g.arc(p.x, p.y, 10 + Math.sin(T * 4 + i) * 2, 0, Math.PI * 2); g.stroke(); } g.fillStyle = col; g.fillText('#' + inc.id, p.x, p.y - 18); g.globalAlpha = 1; inc._p = p; });
  // core
  const pulse = 1 + Math.sin(T * 3) * .15; g.fillStyle = M.mission.step ? '#C8FFE0' : 'rgba(200,255,224,.7)'; g.beginPath(); g.arc(cx, cy, 6 * pulse, 0, Math.PI * 2); g.fill();
  g.strokeStyle = 'rgba(200,255,224,.5)'; g.beginPath(); g.arc(cx, cy, 14, 0, Math.PI * 2); g.stroke();
  g.fillStyle = 'rgba(200,255,224,.9)'; g.fillText('MAIN AGENT', cx, cy + 28); if (typed.orchestrator) { g.fillStyle = 'rgba(111,214,160,.9)'; g.fillText(typed.orchestrator.text.slice(0, typed.orchestrator.n), cx, cy + 44); }
  // fx: handoff tracers, returns, pings
  for (let i = FX.length - 1; i >= 0; i--) { const f = FX[i]; f.t += dt; const P = A[f.agent]; if (!P) { FX.splice(i, 1); continue; }
    if (f.kind === 'tracer' || f.kind === 'return') { const u = Math.min(1, f.t / .9); const from = f.kind === 'tracer' ? { x: cx, y: cy } : P, to = f.kind === 'tracer' ? P : { x: cx, y: cy };
      const x = from.x + (to.x - from.x) * u, y = from.y + (to.y - from.y) * u; g.strokeStyle = f.col; g.setLineDash([4, 6]); g.globalAlpha = 1 - u * .5; g.beginPath(); g.moveTo(from.x, from.y); g.lineTo(x, y); g.stroke(); g.setLineDash([]);
      g.fillStyle = '#fff'; g.beginPath(); g.arc(x, y, 3, 0, Math.PI * 2); g.fill(); g.globalAlpha = 1; if (u >= 1) { FX.splice(i, 1); if (f.kind === 'tracer') { fx('ping', { agent: f.agent, col: f.col, big: true }); snd(1250, .2, .05); } } }
    else if (f.kind === 'ping') { const u = f.t / (f.big ? 1.2 : .7); g.strokeStyle = f.col; g.globalAlpha = Math.max(0, 1 - u); g.beginPath(); g.arc(P.x, P.y, 8 + u * (f.big ? 46 : 22), 0, Math.PI * 2); g.stroke(); g.globalAlpha = 1; if (u >= 1) FX.splice(i, 1); } }
  // agents
  M.order.forEach(k => { const a = M.agents[k], P = A[k]; if (!P) return; const col = a.st === 'blocked' ? AMBER : TEAM[a.team]; const w = a.st === 'working', dim = M.focused && M.focused !== k;
    g.globalAlpha = dim ? .35 : 1; g.strokeStyle = col; g.fillStyle = col;
    if (a.st === 'blocked') { if (Math.floor(T * 4) % 2) g.fillRect(P.x - 7, P.y - 7, 14, 14); g.strokeRect(P.x - 10, P.y - 10, 20, 20); }
    else { g.beginPath(); g.arc(P.x, P.y, w ? 7 + Math.sin(T * 8) * 1.5 : 5, 0, Math.PI * 2); w || a.st === 'done' ? g.fill() : g.stroke(); }
    if (w) { g.beginPath(); g.arc(P.x, P.y, 16, T * 4, T * 4 + 4); g.stroke(); }
    if (M.focused === k || hoverK === k) { g.lineWidth = 2; const s = 24; [[-1, -1], [1, -1], [1, 1], [-1, 1]].forEach(([sx, sy]) => { g.beginPath(); g.moveTo(P.x + sx * s, P.y + sy * (s - 8)); g.lineTo(P.x + sx * s, P.y + sy * s); g.lineTo(P.x + sx * (s - 8), P.y + sy * s); g.stroke(); }); g.lineWidth = 1; }
    const right = P.x >= cx; g.textAlign = right ? 'left' : 'right'; const tx = P.x + (right ? 22 : -22);
    g.font = '600 13px ' + getComputedStyle(document.body).getPropertyValue('--font'); g.fillStyle = col; g.fillText(a.short.toUpperCase(), tx, P.y - 6);
    g.font = '11px ' + getComputedStyle(document.body).getPropertyValue('--font'); g.fillStyle = 'rgba(111,214,160,.85)';
    g.fillText(a.st === 'idle' ? (a.schedule || '').slice(0, 30) : a.st.toUpperCase() + (a.tools ? ' · ' + a.tools + ' CALLS' : '') + (a.st === 'done' ? ' · REPORT IN' : ''), tx, P.y + 9);
    const ty = typed[k]; if (ty && (w || a.st === 'blocked')) { g.fillStyle = '#C8FFE0'; g.fillText(ty.text.slice(0, ty.n).slice(0, 46), tx, P.y + 24); }
    g.textAlign = 'center'; g.globalAlpha = 1; });
  Object.values(typed).forEach(t => { if (t.n < t.text.length) t.n += dt * 60; });
  g.restore(); }

function wire() {
  on('enter', () => { try { ctxA = new (window.AudioContext || window.webkitAudioContext)(); } catch (e) { } snd(660, .3, .05); });
  on('settings', s => { sOn = s.sound; }); on('layout', resize);
  on('mission_start', () => { Object.keys(typed).forEach(k => delete typed[k]); snd(330, .5, .06, 'triangle'); });
  on('handoff', p => fx('tracer', { agent: p.to, col: TEAM[M.agents[p.to].team] }));
  on('step', p => typeTo(p.agent, p.text));
  on('activity', p => { if (Math.random() < .5) fx('ping', { agent: p.agent, col: TEAM[M.agents[p.agent].team] }); });
  on('blocked', p => { if (p.hard) { fx('ping', { agent: p.agent, col: AMBER, big: true }); snd(220, .25, .06, 'square'); } });
  on('agent_done', p => { fx('return', { agent: p.agent, col: '#C8FFE0' }); snd(880, .15, .04); });
  on('mission_done', v => { [523, 659, 784].forEach((f, i) => setTimeout(() => snd(f, .5, .04, 'triangle'), i * 140)); });
  on('focus', () => snd(1500, .08, .04)); on('home', () => { });
}
function nearest(x, y) { let best = null, bd = 28; M.order.forEach(k => { const P = A[k]; if (!P) return; const d = Math.hypot(P.x - x, P.y - y); if (d < bd) { bd = d; best = { k }; } });
  U.activeIncidents().forEach(i => { if (i._p && Math.hypot(i._p.x - x, i._p.y - y) < 16) best = { inc: i.id }; }); return best; }

window.Cockpit.registerTheme({
  id: 'radar', name: 'Radar (2D)', voice: { rate: 1.08, pitch: .78 },
  colorOf: k => k === 'orchestrator' ? '#C8FFE0' : TEAM[(M.agents[k] || {}).team] || GREEN,
  init(ctx) { ({ Cockpit: C, M, U, on, stage } = ctx); cv = document.createElement('canvas'); stage.appendChild(cv); g = cv.getContext('2d'); addEventListener('resize', resize); resize();
    cv.addEventListener('click', e => { const n = nearest(e.clientX, e.clientY); if (!n) return; if (n.k) C.focus(n.k); else C.openIncident(n.inc); });
    cv.addEventListener('mousemove', e => { const n = nearest(e.clientX, e.clientY); hoverK = n && n.k; cv.style.cursor = n ? 'pointer' : ''; }); wire(); },
  frame(dt) { M.order.forEach(k => { A[k] = pos(BEAR[k] ?? 0, RR * .62); }); draw(dt); }
});
})();
