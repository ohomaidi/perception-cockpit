/* Heist City: a neon city at night where every object is a fact.
   - Districts are the three agent teams. Each agent has a tower; each floor is one of its recent runs, newest on top,
     coloured by how it ended (green completed, amber results to review, red didn't complete, blue running).
   - Crates on a roof are that agent's open steps. The label adds runs this week and the next scheduled run.
   - HQ in the middle is the main agent. Its crown is the overall status: green fine, amber an incident has no agent, red a person is needed.
   - Roads run from HQ to each tower. Cars on them are real hand-offs; green cars coming back are reports.
   - Incidents stand on the perimeter as a 7-day clock (newest on the right, a week old on the left).
     Pylon height is severity, colour is where the agents are on it, and a beam ties it to the tower investigating it.
   - The sky follows the account's local time.
   Free camera: drag to orbit, right-drag or two fingers to pan, scroll or pinch to zoom, double-click to recentre.
   Style only: no real game names, art, fonts or music. */
(function () {
'use strict';
let C, M, U, on, stage, labels, W, cam;
const V3 = THREE.Vector3, BLEND = THREE.AdditiveBlending, R = 175, FLOOR = 7, PERIM = 330;
const col = h => new THREE.Color(h);
const COL = { pink: col('#FF4FA3'), teal: col('#2DE2E6'), orange: col('#FF9F43'), yellow: col('#FFE066'), red: col('#FF3B5C'), blue: col('#3B82FF'), green: col('#3DFF9A'), white: col('#ffffff') };
const TEAMC = { blue: col('#2DE2E6'), red: col('#FF4FA3'), green: col('#3DFF9A') };
const ANG = { triage: -150, investigation: -118, threat_intel: -86, detection: -54, recon: 8, pentest: 42, posture: 102, identity: 138, remediation: 174 };
const SECTOR = { blue: [-168, -36], red: [-10, 60], green: [84, 192] };

/* ---------- sound ---------- */
const AU = { ctx: null, on: true,
  init() { return; /* the Live view is silent */ if (this.ctx) return; try { const c = this.ctx = new (window.AudioContext || window.webkitAudioContext)(); this.master = c.createGain(); this.master.gain.value = 0; this.master.connect(c.destination);
    const comp = c.createDynamicsCompressor(); comp.connect(this.master); this.out = comp; const lp = c.createBiquadFilter(); lp.type = 'lowpass'; lp.frequency.value = 700; const pg = c.createGain(); pg.gain.value = .05; lp.connect(pg); pg.connect(comp);
    [55, 110, 164.8, 220, 261.6].forEach((f, i) => { const o = c.createOscillator(); o.type = i ? 'sawtooth' : 'triangle'; o.frequency.value = f; o.detune.value = U.rand(-10, 10); const g = c.createGain(); g.gain.value = [.9, .35, .25, .2, .12][i]; o.connect(g); g.connect(lp); o.start(); });
    const lfo = c.createOscillator(); lfo.frequency.value = .08; const lg = c.createGain(); lg.gain.value = 380; lfo.connect(lg); lg.connect(lp.frequency); lfo.start();
    this.noise = c.createBuffer(1, c.sampleRate, c.sampleRate); const d = this.noise.getChannelData(0); for (let i = 0; i < d.length; i++) d[i] = Math.random() * 2 - 1;
    this.master.gain.linearRampToValueAtTime(this.on ? .8 : 0, c.currentTime + 3); } catch (e) { this.ctx = null; } },
  set(on) { this.on = on; if (this.ctx) this.master.gain.linearRampToValueAtTime(on ? .8 : 0, this.ctx.currentTime + .4); },
  ok() { return this.ctx && this.on && !M.fastForward; },
  tone(f, dur, amp, type = 'sine', at = 0, f2) { if (!this.ok()) return; const c = this.ctx, t = c.currentTime + at, o = c.createOscillator(), g = c.createGain(); o.type = type; o.frequency.setValueAtTime(f, t); if (f2) o.frequency.exponentialRampToValueAtTime(f2, t + dur);
    g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(amp, t + .02); g.gain.exponentialRampToValueAtTime(.0008, t + dur); o.connect(g); g.connect(this.out); o.start(t); o.stop(t + dur + .05); },
  engine(dur = 1.4) { if (!this.ok()) return; const c = this.ctx, t = c.currentTime, s = c.createBufferSource(); s.buffer = this.noise; s.loop = true; const f = c.createBiquadFilter(); f.type = 'lowpass'; f.frequency.setValueAtTime(120, t); f.frequency.exponentialRampToValueAtTime(900, t + dur * .6); f.frequency.exponentialRampToValueAtTime(160, t + dur);
    const g = c.createGain(); g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(.12, t + .15); g.gain.linearRampToValueAtTime(0, t + dur); s.connect(f); f.connect(g); g.connect(this.out); s.start(t); s.stop(t + dur); },
  siren() { for (let i = 0; i < 4; i++) this.tone(i % 2 ? 640 : 880, .3, .035, 'square', i * .3); },
  fanfare(good) { (good ? [261.6, 329.6, 392, 523.3] : [220, 261.6, 311.1, 370]).forEach((f, i) => { this.tone(f, 1.8, .045, 'sawtooth', i * .12); this.tone(f / 2, 2, .04, 'triangle', i * .12); }); }
};

/* ---------- scene ---------- */
let renderer, scene, camera, GLOW, WIN, crown, crownHalo, hqLbl, tip, banner, PT, pMeta, pNext = 0, skyTex, skyCtx;
const AG = {}, CARS = [], INC = {}, ROADS = {}, PICK = [], SCRL = [];
const domLbl = (cls, text, color) => { const e = document.createElement('div'); e.className = cls; e.textContent = text; e.style.color = color; labels.appendChild(e); return e; };
const hq = { flash: 0 };
const posOf = k => { const a = ANG[k] * Math.PI / 180; return new V3(Math.cos(a) * R, 0, Math.sin(a) * R); };
const sprite = (c, s, op = 1) => { const m = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color: c, transparent: true, opacity: op, depthWrite: false, blending: BLEND })); m.scale.set(s, s, 1); return m; };
function canvasTex(w, h, draw) { const c = document.createElement('canvas'); c.width = w; c.height = h; const x = c.getContext('2d'); draw(x, w, h); const t = new THREE.CanvasTexture(c); t.anisotropy = 4; t._ctx = x; return t; }
function groundText(text, size, color) { const t = canvasTex(512, 96, (x, w, h) => { x.font = 'italic 900 64px Impact, "Arial Narrow Bold", sans-serif'; x.fillStyle = color; x.textAlign = 'center'; x.textBaseline = 'middle'; x.globalAlpha = .6; x.fillText(text.toUpperCase(), w / 2, h / 2); });
  const m = new THREE.Mesh(new THREE.PlaneGeometry(size, size * 96 / 512), new THREE.MeshBasicMaterial({ map: t, transparent: true, depthWrite: false })); m.rotation.x = -Math.PI / 2; return m; }

function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  const L = M.layout || { right: 0, top: 76 }; const free = Math.max(360, innerWidth - L.right - 48);
  if (cam) cam.fit = U.clamp(innerWidth / free, .9, 2.2); camera.setViewOffset(innerWidth, innerHeight, L.right / 2, -(L.top || 0) / 3, innerWidth, innerHeight); }
function sky(h) { const night = ['#05030F', '#120A2E', '#1E0F3A'], dusk = ['#120A2E', '#7A1E6B', '#FF7A4F'], day = ['#1C2A6B', '#5A4FB0', '#E08AB8'];
  const p = h < 5 || h > 20 ? night : (h < 7.5 || h > 17.5) ? dusk : day; const g = skyCtx.createLinearGradient(0, 0, 0, 512); g.addColorStop(0, p[0]); g.addColorStop(.6, p[1]); g.addColorStop(1, p[2]); skyCtx.fillStyle = g; skyCtx.fillRect(0, 0, 4, 512); skyTex.needsUpdate = true; scene.fog.color.set(p[1]); }

function buildScene() {
  const canvas = document.createElement('canvas'); stage.appendChild(canvas);
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true }); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  scene = new THREE.Scene(); camera = new THREE.PerspectiveCamera(46, 1, 4, 6000);
  skyTex = canvasTex(4, 512, () => { }); skyCtx = skyTex._ctx; scene.background = skyTex; scene.fog = new THREE.Fog(0x3A1250, 800, 2200);
  GLOW = canvasTex(128, 128, x => { const g = x.createRadialGradient(64, 64, 0, 64, 64, 64); g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(.2, 'rgba(255,255,255,.8)'); g.addColorStop(.5, 'rgba(255,255,255,.18)'); g.addColorStop(1, 'rgba(255,255,255,0)'); x.fillStyle = g; x.fillRect(0, 0, 128, 128); });
  WIN = canvasTex(32, 16, (x, w, h) => { x.fillStyle = '#3a3a3a'; x.fillRect(0, 0, w, h); for (let i = 2; i < w; i += 5) { x.fillStyle = '#fff'; x.fillRect(i, 4, 3, 8); } }); WIN.wrapS = THREE.RepeatWrapping; WIN.repeat.set(4, 1);
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(5000, 5000), new THREE.MeshBasicMaterial({ color: 0x0A0714 })); ground.rotation.x = -Math.PI / 2; ground.position.y = -.5; scene.add(ground);
  { const g = new THREE.GridHelper(1400, 70, 0x2a1a44, 0x1a1030); g.position.y = -.3; scene.add(g); }
  Object.entries(SECTOR).forEach(([team, [a0, a1]]) => { const c = TEAMC[team], t0 = a0 * Math.PI / 180, tl = (a1 - a0) * Math.PI / 180;
    const w = new THREE.Mesh(new THREE.RingGeometry(70, 262, 48, 1, t0, tl), new THREE.MeshBasicMaterial({ color: c, transparent: true, opacity: .07, side: THREE.DoubleSide, depthWrite: false })); w.rotation.x = Math.PI / 2; w.position.y = .6; scene.add(w);
    const edge = new THREE.Mesh(new THREE.RingGeometry(258, 262, 48, 1, t0, tl), new THREE.MeshBasicMaterial({ color: c, transparent: true, opacity: .5, side: THREE.DoubleSide })); edge.rotation.x = Math.PI / 2; edge.position.y = .9; scene.add(edge);
    const mid = (a0 + a1) / 2 * Math.PI / 180; SCRL.push({ el: domLbl('distLbl', W.TEAM[team] + ' district', '#' + c.getHexString()), p: new V3(Math.cos(mid) * 266, 0, Math.sin(mid) * 266) }); });
  { const pts = []; for (let i = 0; i <= 80; i++) { const a = (-20 - i * 140 / 80) * Math.PI / 180; pts.push(new V3(Math.cos(a) * PERIM, .4, Math.sin(a) * PERIM)); }
    scene.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), new THREE.LineBasicMaterial({ color: COL.yellow, transparent: true, opacity: .45 })));
    [[0, 'now'], [24, '1 day'], [72, '3 days'], [168, '7 days']].forEach(([h, t]) => { const a = (-20 - Math.min(1, h / 168) * 140) * Math.PI / 180; SCRL.push({ el: domLbl('clkLbl', t, '#FFE066'), p: new V3(Math.cos(a) * (PERIM - 22), 0, Math.sin(a) * (PERIM - 22)) });
      const tick = new THREE.Mesh(new THREE.BoxGeometry(2, .5, 16), new THREE.MeshBasicMaterial({ color: COL.yellow })); tick.position.set(Math.cos(a) * PERIM, .4, Math.sin(a) * PERIM); tick.lookAt(0, .4, 0); scene.add(tick); });
    SCRL.push({ el: domLbl('clkLbl title', 'Incidents · last 7 days', '#FFE066'), p: new V3(0, 0, -PERIM + 30) }); }
  const HQ = new THREE.Group(); scene.add(HQ);
  const tower = new THREE.Mesh(new THREE.BoxGeometry(40, 120, 40), new THREE.MeshBasicMaterial({ color: 0x1a1030 })); tower.position.y = 60; HQ.add(tower);
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(41, 121, 41)), new THREE.LineBasicMaterial({ color: COL.pink })); edges.position.y = 60; HQ.add(edges);
  crown = new THREE.Mesh(new THREE.TorusGeometry(22, 2.4, 8, 64), new THREE.MeshBasicMaterial({ color: COL.green })); crown.rotation.x = Math.PI / 2; crown.position.y = 126; HQ.add(crown);
  crownHalo = sprite(COL.green, 130, .45); crownHalo.position.y = 130; HQ.add(crownHalo); PICK.push({ obj: tower, kind: 'hq' });
  hqLbl = document.createElement('div'); hqLbl.className = 'hqLbl'; hqLbl.innerHTML = '<div class="nm">HQ · main agent</div><div class="sum"></div><div class="cap"></div><div class="ses"></div>'; labels.appendChild(hqLbl);
  PT = { p: new Float32Array(1200 * 3), c: new Float32Array(1200 * 3) }; const pg = new THREE.BufferGeometry(); pg.setAttribute('position', new THREE.BufferAttribute(PT.p, 3)); pg.setAttribute('color', new THREE.BufferAttribute(PT.c, 3)); PT.g = pg;
  scene.add(new THREE.Points(pg, new THREE.PointsMaterial({ size: 5, map: GLOW, vertexColors: true, transparent: true, depthWrite: false, blending: BLEND }))); pMeta = [...Array(1200)].map(() => ({ life: 0 }));
  tip = document.createElement('div'); tip.id = 'heistTip'; document.body.appendChild(tip);
  banner = document.createElement('div'); banner.id = 'heistBanner'; banner.innerHTML = '<div class="b1"></div><div class="b2"></div>'; document.body.appendChild(banner);
  cam = W.OrbitCam(camera, renderer.domElement, { target: [0, 20, -30], dist: 560, yaw: 0, pitch: .8, min: 80, max: 1600 });
  addEventListener('resize', resize); resize(); sky(U.localHours());
}
function buildAgents() {
  M.order.forEach(k => { const a = M.agents[k]; if (ANG[k] == null) return; const c = TEAMC[a.team] || COL.white, pos = posOf(k);
    const g = new THREE.Group(); g.position.copy(pos); scene.add(g);
    const plinth = new THREE.Mesh(new THREE.BoxGeometry(36, 4, 36), new THREE.MeshBasicMaterial({ color: 0x140c24 })); plinth.position.y = 2; g.add(plinth); PICK.push({ obj: plinth, kind: 'agent', k });
    const rim = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(37, 4.5, 37)), new THREE.LineBasicMaterial({ color: c })); rim.position.y = 2; g.add(rim);
    const floors = new THREE.Group(); floors.position.y = 4; g.add(floors); const crates = new THREE.Group(); g.add(crates); const beacon = sprite(c, 60, 0); g.add(beacon);
    const road = new THREE.Mesh(new THREE.PlaneGeometry(10, R - 40), new THREE.MeshBasicMaterial({ color: c, transparent: true, opacity: .12, depthWrite: false }));
    road.rotation.x = -Math.PI / 2; road.rotation.z = -Math.atan2(pos.z, pos.x) - Math.PI / 2; road.position.set(pos.x * .52, .2, pos.z * .52); scene.add(road); ROADS[k] = road;
    const el = document.createElement('div'); el.className = 'agl'; el.innerHTML = `<button class="nm" title="${U.esc(a.name)}">${U.esc(a.short)}</button><div class="facts"></div><div class="hu">with ${U.esc(a.human || '')}</div><div class="st"></div><div class="cap"><span class="tx"></span><span class="ac"></span></div>`;
    labels.appendChild(el); el.querySelector('.nm').onclick = () => C.focus(k);
    AG[k] = { pos, g, floors, crates, beacon, col: c, hex: '#' + c.getHexString(), el, flash: 0, sig: '', h: 4 }; });
  syncAgents();
}
// floors = recent runs (newest on top, coloured by outcome); crates = open steps
function syncAgents() { M.order.forEach(k => { const A = AG[k]; if (!A) return; const f = W.facts(M.agents[k]), nx = W.nextRun(M.agents[k], U);
    A.el.querySelector('.facts').textContent = `${f.runs7} run${f.runs7 === 1 ? '' : 's'} this week · ${f.open} open step${f.open === 1 ? '' : 's'}${nx ? ' · next ' + nx : ''}`;
    const sig = f.hist.map(x => x.h + x.session).join() + '|' + f.open; if (sig === A.sig) return; A.sig = sig;
    A.floors.clear(); for (let i = PICK.length - 1; i >= 0; i--) if (PICK[i].kind === 'run' && PICK[i].k === k) PICK.splice(i, 1);
    const hist = f.hist.slice().reverse();
    hist.forEach((r, i) => { const m = new THREE.Mesh(new THREE.BoxGeometry(30, FLOOR - 1, 30), new THREE.MeshBasicMaterial({ map: WIN, color: col(W.outcome[r.h] || W.outcome.clean) }));
      m.position.y = i * FLOOR + FLOOR / 2; m.userData.pulse = r.h === 'running'; A.floors.add(m); PICK.push({ obj: m, kind: 'run', k, run: r, idx: hist.length - i });
      const slab = new THREE.Mesh(new THREE.BoxGeometry(31, 1, 31), new THREE.MeshBasicMaterial({ color: 0x0b0716 })); slab.position.y = i * FLOOR + FLOOR - .5; A.floors.add(slab); });
    A.h = 4 + hist.length * FLOOR; A.crates.clear();
    for (let i = 0; i < Math.min(f.open, 16); i++) { const cr = new THREE.Mesh(new THREE.BoxGeometry(5, 5, 5), new THREE.MeshBasicMaterial({ color: COL.orange })); cr.position.set(-10.5 + (i % 4) * 7, A.h + 2.5, -10.5 + Math.floor(i / 4) * 7); A.crates.add(cr); }
    A.beacon.position.y = A.h + 16; }); }
function syncIncidents() { const act = U.shownIncidents().slice(0, 24), keep = new Set(act.map(i => String(i.id)));
  Object.keys(INC).forEach(id => { if (!keep.has(id)) { scene.remove(INC[id].g); if (INC[id].beam) scene.remove(INC[id].beam); INC[id].el.remove(); for (let i = PICK.length - 1; i >= 0; i--) if (PICK[i].id === id) PICK.splice(i, 1); delete INC[id]; } });
  W.layoutIncidents(act).forEach(sp => { const inc = sp.inc, sev = W.sevRank(inc.severity), ag = W.agentOf(inc), hexc = (W.incident[ag.k] || W.incident.none)[0], c = col(hexc);
    let I = INC[inc.id];
    if (!I) { const g = new THREE.Group(); scene.add(g); const ht = 14 + sev * 16; const pole = new THREE.Mesh(new THREE.CylinderGeometry(1.4, 2.4, ht, 8), new THREE.MeshBasicMaterial({ color: c })); pole.position.y = ht / 2; g.add(pole);
      const head = new THREE.Mesh(new THREE.OctahedronGeometry(sev === 3 ? 8 : 6, 0), new THREE.MeshBasicMaterial({ color: c })); head.position.y = ht + 8; g.add(head); const halo = sprite(c, 46, .5); halo.position.y = ht + 8; g.add(halo);
      const el = document.createElement('div'); el.className = 'wantedLbl'; labels.appendChild(el); I = INC[inc.id] = { g, pole, head, halo, el, ht, ph: U.rand(0, 6) };
      PICK.push({ obj: head, kind: 'inc', id: String(inc.id) }, { obj: pole, kind: 'inc', id: String(inc.id) }); }
    const r = PERIM - 10 + sp.row * 46; I.g.position.set(Math.cos(sp.ang) * r, 0, Math.sin(sp.ang) * r);
    I.pole.material.color.copy(c); I.head.material.color.copy(c); I.halo.material.color.copy(c); I.inc = inc; I.k = ag.k;
    const age = sp.ageH < 1 ? Math.max(1, Math.round(sp.ageH * 60)) + ' min' : sp.ageH < 48 ? Math.round(sp.ageH) + ' h' : Math.round(sp.ageH / 24) + ' d';
    I.el.innerHTML = `<span class="stars">${'★'.repeat(sev)}<i>${'★'.repeat(3 - sev)}</i></span><span class="dotk" style="background:${hexc}"></span>#${U.esc(inc.id)} <small>${age}</small>`;
    if (ag.k === 'working' && AG.investigation && !I.beam) { const to = AG.investigation, a = I.g.position.clone().setY(I.ht + 8), b = to.pos.clone().setY(to.h + 6);
      const curve = new THREE.QuadraticBezierCurve3(a, a.clone().lerp(b, .5).setY(130), b);
      I.beam = new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(40)), new THREE.LineDashedMaterial({ color: W.outcome.running, dashSize: 6, gapSize: 4, transparent: true, opacity: .9 })); I.beam.computeLineDistances(); scene.add(I.beam); }
    if (ag.k !== 'working' && I.beam) { scene.remove(I.beam); I.beam = null; } }); }
function hqSummary() { const c = (M.state && M.state.counters) || {}, unc = U.uncovered().length, t = W.tone(M, U);
  crown.material.color.set(W.toneColor[t]); crownHalo.material.color.set(W.toneColor[t]);
  hqLbl.querySelector('.sum').textContent = [c.running ? c.running + ' running' : 'nothing running', c.needs_input ? c.needs_input + ' waiting for you' : '', unc ? unc + ' incident' + (unc > 1 ? 's' : '') + ' with no agent' : 'every incident has an agent'].filter(Boolean).join(' · '); }

/* ---------- effects ---------- */
function car(k, c, back, onArrive) { const A = AG[k]; if (M.fastForward || CARS.length > 14 || !A) { if (!M.fastForward && onArrive) onArrive(); return; }
  const g = new THREE.Group(); const body = new THREE.Mesh(new THREE.BoxGeometry(8, 4, 15), new THREE.MeshBasicMaterial({ color: c })); body.position.y = 3; const hl = sprite(COL.white, 16, .9); hl.position.set(0, 3, 8); const tl = sprite(COL.red, 10, .9); tl.position.set(0, 3, -8); g.add(body, hl, tl); scene.add(g);
  const a = A.pos.clone().multiplyScalar(26 / R), b = A.pos.clone().multiplyScalar((R - 22) / R);
  CARS.push({ g, from: back ? b : a, to: back ? a : b, t: 0, dur: U.reduced ? .01 : 1.6, c, onArrive, tail: 0 }); ROADS[k].material.opacity = .55; AU.engine(1.6); }
function burst(p, c, n = 10, up = 30) { if (M.fastForward) return; for (let i = 0; i < n; i++) { const k = pNext = (pNext + 1) % 1200; Object.assign(pMeta[k], { life: 1, x: p.x + U.rand(-5, 5), y: p.y + U.rand(0, 6), z: p.z + U.rand(-5, 5), vx: U.rand(-14, 14), vy: U.rand(8, up), vz: U.rand(-14, 14), c, dec: .9 }); } }
function typeInto(el, text) { clearInterval(el._ti); if (U.reduced || M.fastForward) { el.textContent = text; return; } let i = 0; el.textContent = ''; el._ti = setInterval(() => { i += 2; el.textContent = text.slice(0, i); if (i >= text.length) clearInterval(el._ti); }, 26); }
let bannerT; function showBanner(t1, t2, cls) { if (M.fastForward) return; clearTimeout(bannerT); banner.className = 'on ' + (cls || ''); banner.querySelector('.b1').textContent = t1; banner.querySelector('.b2').textContent = t2 || ''; bannerT = setTimeout(() => banner.className = '', 5200); }
function focusOn(k, byUser) { const A = AG[k]; if (!A) return; cam.flyTo({ target: [A.pos.x, A.h / 2 + 10, A.pos.z], dist: 200, yaw: Math.atan2(A.pos.x, A.pos.z), pitch: .5 }, byUser); }
function director(k) { if (M.focused || U.reduced || M.fastForward || cam.idle() < 25) return; const A = AG[k]; if (A) cam.flyTo({ target: [A.pos.x * .45, 30, A.pos.z * .45], dist: 430 }); }

/* ---------- engine events ---------- */
function wire() {
  on('state', () => { syncAgents(); syncIncidents(); hqSummary(); });
  on('enter', () => { AU.init(); hq.flash = 1; });
  on('settings', s => AU.set(s.sound)); on('layout', () => resize());
  on('mission_start', p => { hq.flash = 1; burst(new V3(0, 126, 0), COL.pink, 40, 60); hqLbl.querySelector('.ses').textContent = (p.title || '').slice(0, 90); hqLbl.querySelector('.cap').textContent = '';
    showBanner(p.playbook || 'New mission', (p.title || '').slice(0, 80), 'start'); AU.tone(196, .9, .06, 'sawtooth', 0, 392); });
  on('reset', () => M.order.forEach(k => { const A = AG[k]; if (A) { A.el.querySelector('.tx').textContent = ''; A.el.querySelector('.ac').textContent = ''; } }));
  on('agent_state', ({ agent, st }) => { const A = AG[agent]; if (!A) return; A.el.classList.toggle('working', st === 'working'); A.el.classList.toggle('blocked', st === 'blocked'); const s = A.el.querySelector('.st'); s.textContent = st === 'idle' ? '' : st === 'done' ? 'report in' : st;
    s.style.color = st === 'working' ? A.hex : st === 'blocked' ? '#FFB347' : st === 'done' ? '#7BFFC0' : ''; if (st === 'working') A.flash = 1; });
  on('core', p => { if (p.pulse) hq.flash = Math.max(hq.flash, p.pulse); });
  on('handoff', p => { const A = AG[p.to]; if (!A) return; car(p.to, A.col, false, () => { A.flash = 1; burst(A.pos.clone().setY(A.h + 10), A.col, 24); AU.tone(1180, .25, .05); }); director(p.to); });
  on('step', p => { if (p.agent === 'orchestrator') typeInto(hqLbl.querySelector('.cap'), p.text); else if (AG[p.agent]) { typeInto(AG[p.agent].el.querySelector('.tx'), p.text); AG[p.agent].flash = .8; } });
  on('activity', p => { const A = AG[p.agent]; if (!A) return; A.el.querySelector('.ac').textContent = p.label + ' · ' + p.count + ' tool calls'; burst(A.pos.clone().setY(A.h), A.col, p.cat === 'hunting' ? 8 : 4, 24); A.flash = Math.max(A.flash, .5); });
  on('blocked', p => { const A = AG[p.agent]; if (!A) return; if (p.hard) { A.siren = 4; A.flash = 1; AU.siren(); } else { A.flash = Math.max(A.flash, .6); burst(A.pos.clone().setY(A.h), COL.orange, 6); } });
  on('needs_input', () => AU.siren());
  on('agent_done', p => { const A = AG[p.agent]; if (!A) return; A.flash = 1; burst(A.pos.clone().setY(A.h + 10), COL.green, 26); car(p.agent, COL.green, true, () => { hq.flash = .8; AU.tone(880, .3, .05); }); });
  on('mission_done', v => { hq.flash = 1; showBanner(v.health === 'clean' ? 'Mission complete' : v.health === 'issues' ? 'Mission complete · results to review' : 'Mission failed', U.headline(v.headline || '').slice(0, 110), v.health === 'clean' ? 'good' : v.health === 'issues' ? 'warn' : 'bad'); AU.fanfare(v.health !== 'failed' && v.health !== 'failed_inside'); });
  on('mode', ({ mode }) => { if (mode === 'live') { hqLbl.querySelector('.ses').textContent = ''; hqLbl.querySelector('.cap').textContent = ''; } });
  on('focus', ({ agent }) => { focusOn(agent, true); M.order.forEach(x => AG[x] && AG[x].el.classList.toggle('dim', x !== agent)); AU.tone(1500, .1, .04); });
  on('home', () => { M.order.forEach(k => AG[k] && AG[k].el.classList.remove('dim')); cam.flyHome(); });
}

/* ---------- pointer: hover explains, click opens ---------- */
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2(-9, -9);
function hit() { ray.setFromCamera(mouse, camera); const h = ray.intersectObjects(PICK.map(p => p.obj), false)[0]; return h && PICK.find(p => p.obj === h.object); }
function pointer() { const dom = renderer.domElement; dom.style.cursor = 'grab';
  dom.addEventListener('pointerup', e => { if (cam.moved || e.button !== 0) return; const p = hit(); if (!p) return;
    if (p.kind === 'inc') C.openIncident(p.id); else if (p.kind === 'run') C.openSession(p.run.session); else if (p.kind === 'agent') C.focus(p.k); else if (p.kind === 'hq') C.home(); });
  dom.addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth * 2 - 1; mouse.y = -(e.clientY / innerHeight) * 2 + 1; if (e.buttons) { tip.style.display = 'none'; dom.style.cursor = 'grabbing'; return; }
    const p = hit(); dom.style.cursor = p ? 'pointer' : 'grab'; if (!p) { tip.style.display = 'none'; return; } let h = '';
    if (p.kind === 'inc') { const I = INC[p.id], ag = W.agentOf(I.inc); h = `<b>#${U.esc(I.inc.id)} · ${U.esc(I.inc.severity)}</b><br>${U.esc(I.inc.title)}<br><span style="color:${(W.incident[ag.k] || W.incident.none)[0]}">${U.esc(ag.label)}</span><br><i>Click to open</i>`; }
    else if (p.kind === 'run') h = `<b>${U.esc(M.agents[p.k].short)}: run ${p.idx} of the last ${W.facts(M.agents[p.k]).hist.length}</b><br>${U.esc(W.outcomeText[p.run.h] || p.run.h)} · ${U.esc(U.dayLbl(U.parseT(p.run.t)))} ${U.hhmm(U.parseT(p.run.t))}<br><i>Click to open the report</i>`;
    else if (p.kind === 'agent') h = `<b>${U.esc(M.agents[p.k].name)}</b><br>Each floor is one recent run, newest on top. Crates are open steps.<br><i>Click to focus</i>`;
    else h = '<b>HQ · main agent</b><br>Crown: green all covered, amber an incident has no agent, red someone is needed.<br><i>Click to recentre</i>';
    tip.innerHTML = h; tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 14) + 'px'; });
  dom.addEventListener('pointerleave', () => { tip.style.display = 'none'; }); }

/* ---------- frame ---------- */
const proj = new V3();
function place(el, p, disp = 'block') { proj.copy(p).project(camera); el.style.left = ((proj.x * .5 + .5) * innerWidth) + 'px'; el.style.top = ((-proj.y * .5 + .5) * innerHeight) + 'px'; el.style.display = proj.z < 1 && Math.abs(proj.x) < 1.2 && Math.abs(proj.y) < 1.2 ? disp : 'none'; }
let T = 0, skyT = 0, declT = 0;
function frame(dt) { T += dt; cam.update(dt, U.reduced); if ((skyT -= dt) < 0) { skyT = 60; sky(U.localHours()); }
  hq.flash = Math.max(0, hq.flash - dt * .9); crown.rotation.z += dt * (.5 + hq.flash * 3); crownHalo.scale.setScalar(110 + hq.flash * 60 + Math.sin(T * 2) * 8);
  M.order.forEach(k => { const A = AG[k]; if (!A) return; const st = M.agents[k].st; A.flash = Math.max(0, A.flash - dt * 1.2); A.siren = Math.max(0, (A.siren || 0) - dt);
    A.floors.children.forEach(m => { if (m.userData.pulse) m.material.color.set(W.outcome.running).multiplyScalar(.6 + Math.abs(Math.sin(T * 3)) * .4); });
    A.beacon.material.opacity = st === 'working' ? .55 + Math.sin(T * 4) * .2 : st === 'blocked' || A.siren > 0 ? (Math.floor(T * 6) % 2 ? .8 : .1) : A.flash * .6;
    A.beacon.material.color.copy(st === 'blocked' || A.siren > 0 ? (Math.floor(T * 8) % 2 ? COL.red : COL.blue) : A.col);
    ROADS[k].material.opacity = Math.max(st === 'working' ? .3 : .1, ROADS[k].material.opacity - dt * .3);
    const toCam = camera.position.clone().sub(A.pos).setY(0), behind = toCam.dot(A.pos) < 0 && A.pos.length() > 1; A.el.classList.toggle('up', behind);
    place(A.el, A.pos.clone().setY(behind ? A.h + 30 : -4), 'flex'); });
  place(hqLbl, new V3(0, -6, 0)); SCRL.forEach(L => place(L.el, L.p));
  if ((declT -= dt) < 0) { declT = .25; W.declutter([{ el: hqLbl, pri: 100, nudge: true }, ...M.order.filter(k => AG[k]).map(k => ({ el: AG[k].el, pri: M.agents[k].st === 'working' ? 90 : 50 + W.facts(M.agents[k]).runs7, nudge: true })),
    ...Object.values(INC).map(I => ({ el: I.el, pri: I.k === 'none' ? 40 : 20 })), ...SCRL.map(L => ({ el: L.el, pri: 10 }))]); }
  for (let n = CARS.length - 1; n >= 0; n--) { const K = CARS[n]; K.t += dt / K.dur; const u = Math.min(1, K.t), e = u < .5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2; K.g.position.lerpVectors(K.from, K.to, e); K.g.lookAt(K.to.x, 0, K.to.z);
    K.tail += dt; if (K.tail > .02) { K.tail = 0; const k = pNext = (pNext + 1) % 1200; Object.assign(pMeta[k], { life: .7, x: K.g.position.x, y: 3, z: K.g.position.z, vx: 0, vy: 0, vz: 0, c: K.c, dec: 1.6 }); }
    if (u >= 1) { scene.remove(K.g); CARS.splice(n, 1); K.onArrive && K.onArrive(); } }
  for (let i = 0; i < 1200; i++) { const m = pMeta[i]; if (m.life <= 0) { PT.p[i * 3 + 1] = -9999; continue; } m.life -= dt * m.dec; m.x += m.vx * dt; m.y += m.vy * dt; m.z += m.vz * dt; m.vy -= dt * 20; const k = Math.max(0, m.life);
    PT.p[i * 3] = m.x; PT.p[i * 3 + 1] = Math.max(.5, m.y); PT.p[i * 3 + 2] = m.z; PT.c[i * 3] = m.c.r * k; PT.c[i * 3 + 1] = m.c.g * k; PT.c[i * 3 + 2] = m.c.b * k; }
  PT.g.attributes.position.needsUpdate = true; PT.g.attributes.color.needsUpdate = true;
  Object.values(INC).forEach(I => { I.ph += dt; I.head.rotation.y += dt; I.halo.material.opacity = I.k === 'none' ? .3 + Math.abs(Math.sin(I.ph * 3)) * .5 : .3; I.head.position.y = I.ht + 8 + Math.sin(I.ph) * 2;
    if (I.beam) I.beam.material.dashOffset = (I.beam.material.dashOffset || 0) - dt * 20; place(I.el, I.g.position.clone().setY(I.ht + 20)); });
  renderer.render(scene, camera); }

window.Cockpit.registerTheme({
  id: 'heist', name: 'Heist City (3D)', voice: { rate: 1.0, pitch: .85 },
  colorOf: k => k === 'orchestrator' ? '#FF4FA3' : ({ blue: '#2DE2E6', red: '#FF4FA3', green: '#3DFF9A' }[(M.agents[k] || {}).team] || '#B8A9E0'),
  init(ctx) { ({ Cockpit: C, M, U, on, stage, labels } = ctx); W = window.World; buildScene(); buildAgents(); wire(); pointer(); },
  frame
});
})();
