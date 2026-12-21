/* Heist City theme: a neon city at night. The main agent runs HQ; each agent works out of its own safehouse.
   Hand-offs are cars driving the streets, incidents are wanted markers. Style only: no real game names, art, fonts or music. */
(function () {
'use strict';
let C, M, U, on, stage, labels;
const V3 = THREE.Vector3, BLEND = THREE.AdditiveBlending, CELL = 80, ST = 40;
const COL = { pink: new THREE.Color('#FF4FA3'), teal: new THREE.Color('#2DE2E6'), orange: new THREE.Color('#FF9F43'), yellow: new THREE.Color('#FFE066'),
  red: new THREE.Color('#FF3B5C'), blue: new THREE.Color('#3B82FF'), green: new THREE.Color('#3DFF9A'), white: new THREE.Color('#ffffff'), slate: new THREE.Color('#7A6E9E') };
const TEAMC = { blue: COL.teal, red: COL.pink, green: COL.green };
const BLOCK = { triage: [-2, -1], investigation: [-1, -2], threat_intel: [1, -2], detection: [2, -1], recon: [2, 1], pentest: [1, 2], remediation: [0, 2], posture: [-1, 2], identity: [-2, 1] };

/* ---------- sound: synth pad, engine, siren, fanfare ---------- */
const AU = { ctx: null, on: true,
  init() { if (this.ctx) return; try { const c = this.ctx = new (window.AudioContext || window.webkitAudioContext)(); this.master = c.createGain(); this.master.gain.value = 0; this.master.connect(c.destination);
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
let renderer, scene, camera, GLOW, HQ, hqRing, hqBeams = [], hqLbl, tip, banner, PT, pMeta, pNext = 0;
const HOME = { px: 0, py: 300, pz: 430, tx: 0, ty: 0, tz: -10 }, rig = { px: 0, py: 1000, pz: 1500, tx: 0, ty: 0, tz: 0 };
let FIT = 1, drift = 0, userYaw = 0, T = 0; const R = 220;
const AG = {}, CARS = [], WANTED = {}; const hq = { energy: .3, flash: 0, color: COL.pink.clone() };
const cpos = (bx, bz) => new V3(bx * CELL, 0, bz * CELL);
const sprite = (col, s, op = 1) => { const m = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color: col, transparent: true, opacity: op, depthWrite: false, blending: BLEND })); m.scale.set(s, s, 1); return m; };
const add = (col, op) => new THREE.MeshBasicMaterial({ color: col, transparent: true, opacity: op, depthWrite: false, blending: BLEND });
function canvasTex(w, h, draw) { const c = document.createElement('canvas'); c.width = w; c.height = h; draw(c.getContext('2d'), w, h); const t = new THREE.CanvasTexture(c); t.anisotropy = 4; return t; }
function windows(rep) { const t = canvasTex(64, 128, (x, w, h) => { x.fillStyle = '#0d0a1a'; x.fillRect(0, 0, w, h); for (let y = 6; y < h; y += 12) for (let i = 4; i < w; i += 10) { const r = Math.random(); x.fillStyle = r < .55 ? '#140f26' : r < .8 ? '#FFD38A' : r < .92 ? '#FF7FC0' : '#7DF3FF'; x.globalAlpha = r < .55 ? 1 : U.rand(.5, 1); x.fillRect(i, y, 6, 7); } x.globalAlpha = 1; });
  t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(1, rep); return t; }

function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  const L = M.layout || { right: 0, top: 76 }; const free = Math.max(360, innerWidth - L.right - 48); const halfW = Math.tan(camera.fov * Math.PI / 360) * camera.aspect;
  FIT = U.clamp(((R + 60) / ((free / innerWidth) * halfW)) / Math.hypot(HOME.py - HOME.ty, HOME.pz - HOME.tz), .8, 2.4); camera.setViewOffset(innerWidth, innerHeight, L.right / 2, -(L.top || 0) / 3, innerWidth, innerHeight); }
function camTo(c, dur = 2.4) { if (U.reduced) dur = .01; gsap.to(rig, { ...c, duration: dur, ease: 'power3.inOut', overwrite: 'auto' }); }

function buildScene() {
  const canvas = document.createElement('canvas'); stage.appendChild(canvas);
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true }); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  scene = new THREE.Scene(); camera = new THREE.PerspectiveCamera(46, 1, .5, 6000);
  scene.background = canvasTex(4, 512, (x, w, h) => { const g = x.createLinearGradient(0, 0, 0, h); g.addColorStop(0, '#07041A'); g.addColorStop(.45, '#2B0F4A'); g.addColorStop(.72, '#8A1E6B'); g.addColorStop(.86, '#FF5E5B'); g.addColorStop(1, '#FFB36B'); x.fillStyle = g; x.fillRect(0, 0, w, h); });
  scene.fog = new THREE.Fog(0x3A1250, 500, 1500);
  GLOW = canvasTex(128, 128, x => { const g = x.createRadialGradient(64, 64, 0, 64, 64, 64); g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(.2, 'rgba(255,255,255,.8)'); g.addColorStop(.5, 'rgba(255,255,255,.18)'); g.addColorStop(1, 'rgba(255,255,255,0)'); x.fillStyle = g; x.fillRect(0, 0, 128, 128); });
  // ground + streets
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(4000, 4000), new THREE.MeshBasicMaterial({ color: 0x0A0714 })); ground.rotation.x = -Math.PI / 2; ground.position.y = -.5; scene.add(ground);
  const N = 6, pos = [], dash = [];
  for (let k = -N; k < N; k++) { const s = k * CELL + ST; pos.push(s - 9, 0, -N * CELL, s - 9, 0, N * CELL, s + 9, 0, -N * CELL, s + 9, 0, N * CELL, -N * CELL, 0, s - 9, N * CELL, 0, s - 9, -N * CELL, 0, s + 9, N * CELL, 0, s + 9);
    for (let d = -N * CELL; d < N * CELL; d += 16) dash.push(s, .1, d, s, .1, d + 7, d, .1, s, d + 7, .1, s); }
  const lg = new THREE.BufferGeometry(); lg.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); scene.add(new THREE.LineSegments(lg, new THREE.LineBasicMaterial({ color: COL.teal, transparent: true, opacity: .32 })));
  const dg = new THREE.BufferGeometry(); dg.setAttribute('position', new THREE.Float32BufferAttribute(dash, 3)); scene.add(new THREE.LineSegments(dg, new THREE.LineBasicMaterial({ color: COL.yellow, transparent: true, opacity: .25 })));
  { const lamps = []; for (let a = -N; a < N; a++) for (let b = -N; b < N; b++) lamps.push(a * CELL + ST + 11, 9, b * CELL + 20, b * CELL + 20, 9, a * CELL + ST - 11);
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(lamps, 3)); scene.add(new THREE.Points(g, new THREE.PointsMaterial({ size: 9, map: GLOW, color: COL.orange, transparent: true, opacity: .8, depthWrite: false, blending: BLEND }))); }
  // skyline: random towers in every block that is not HQ or a safehouse
  const taken = new Set(Object.values(BLOCK).map(b => b.join())); taken.add('0,0');
  const mats = [1, 2, 3, 5, 7].map(r => new THREE.MeshBasicMaterial({ map: windows(r), color: 0xffffff }));
  const roofM = new THREE.MeshBasicMaterial({ color: 0x120c22 });
  for (let bx = -N; bx < N; bx++) for (let bz = -N; bz < N; bz++) { if (taken.has(bx + ',' + bz)) continue; const far = Math.hypot(bx, bz); const n = far < 3.2 ? 1 : 1 + Math.floor(Math.random() * 3);
    for (let i = 0; i < n; i++) { const w = n === 1 ? U.rand(36, 54) : U.rand(18, 26), d = n === 1 ? U.rand(36, 54) : U.rand(18, 26), h = far < 3.2 ? U.rand(8, 22) : U.rand(30, 40 + far * 22);
      const mi = Math.min(4, Math.floor(h / 40)); const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), [mats[mi], mats[mi], roofM, roofM, mats[mi], mats[mi]]);
      m.position.set(bx * CELL + (n === 1 ? 0 : U.rand(-14, 14)), h / 2, bz * CELL + (n === 1 ? 0 : U.rand(-14, 14))); scene.add(m);
      if (Math.random() < .12) { const s = sprite(Math.random() < .5 ? COL.red : COL.pink, 10, .9); s.position.set(m.position.x, h + 4, m.position.z); scene.add(s); } } }
  // HQ tower
  HQ = new THREE.Group(); scene.add(HQ);
  const tower = new THREE.Mesh(new THREE.BoxGeometry(46, 150, 46), [mats[4], mats[4], roofM, roofM, mats[4], mats[4]]); tower.position.y = 75; HQ.add(tower);
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(47, 151, 47)), new THREE.LineBasicMaterial({ color: COL.pink, transparent: true, opacity: .9 })); edges.position.y = 75; HQ.add(edges); HQ.edges = edges;
  hqRing = new THREE.Mesh(new THREE.TorusGeometry(20, 1.2, 8, 64), add(COL.pink, .8)); hqRing.rotation.x = Math.PI / 2; hqRing.position.y = 154; HQ.add(hqRing);
  HQ.halo = sprite(COL.pink, 120, .5); HQ.halo.position.y = 160; HQ.add(HQ.halo);
  [0, 1].forEach(i => { const b = new THREE.Mesh(new THREE.ConeGeometry(28, 420, 24, 1, true), add(i ? COL.teal : COL.pink, .07)); b.geometry.translate(0, -210, 0); b.position.y = 156; HQ.add(b); hqBeams.push(b); });
  hqLbl = document.createElement('div'); hqLbl.className = 'hqLbl'; hqLbl.innerHTML = '<div class="nm">HQ · MAIN AGENT</div><div class="cap"></div><div class="ses"></div>'; labels.appendChild(hqLbl);
  // particles (bursts and tail lights)
  PT = { p: new Float32Array(1200 * 3), c: new Float32Array(1200 * 3) }; const pg = new THREE.BufferGeometry(); pg.setAttribute('position', new THREE.BufferAttribute(PT.p, 3)); pg.setAttribute('color', new THREE.BufferAttribute(PT.c, 3)); PT.g = pg;
  scene.add(new THREE.Points(pg, new THREE.PointsMaterial({ size: 5, map: GLOW, vertexColors: true, transparent: true, depthWrite: false, blending: BLEND }))); pMeta = [...Array(1200)].map(() => ({ life: 0 }));
  tip = document.createElement('div'); tip.id = 'heistTip'; document.body.appendChild(tip);
  banner = document.createElement('div'); banner.id = 'heistBanner'; banner.innerHTML = '<div class="b1"></div><div class="b2"></div>'; document.body.appendChild(banner);
  addEventListener('resize', resize); resize();
}
function buildAgents() {
  M.order.forEach(k => { const a = M.agents[k], b = BLOCK[k]; if (!b) return; const col = TEAMC[a.team] || COL.slate, hex = '#' + col.getHexString(), pos = cpos(b[0], b[1]); const g = new THREE.Group(); g.position.copy(pos); scene.add(g);
    const h = 58; const body = new THREE.Mesh(new THREE.BoxGeometry(40, h, 40), new THREE.MeshBasicMaterial({ map: windows(2), color: col.clone().lerp(COL.white, .55) })); body.position.y = h / 2; g.add(body);
    const edge = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(41, h + 1, 41)), new THREE.LineBasicMaterial({ color: col, transparent: true, opacity: .55 })); edge.position.y = h / 2; g.add(edge);
    const sign = new THREE.Mesh(new THREE.PlaneGeometry(30, 6), add(col, .7)); sign.position.set(0, h - 8, 20.6); g.add(sign);
    const column = new THREE.Mesh(new THREE.CylinderGeometry(9, 9, 46, 32, 1, true), add(col, 0)); column.position.set(0, 23, 30); g.add(column);
    const chevron = new THREE.Mesh(new THREE.ConeGeometry(6, 12, 4), add(col, .9)); chevron.rotation.x = Math.PI; chevron.position.y = h + 22; g.add(chevron);
    const halo = sprite(col, 50, .25); halo.position.y = h + 22; g.add(halo);
    const s1 = sprite(COL.red, 26, 0), s2 = sprite(COL.blue, 26, 0); s1.position.set(-14, h + 4, 0); s2.position.set(14, h + 4, 0); g.add(s1, s2);
    const el = document.createElement('div'); el.className = 'agl'; el.innerHTML = `<button class="nm" title="${U.esc(a.name)}">${U.esc(a.short)}</button><div class="hu">with ${U.esc(a.human || '')}</div><div class="st"></div><div class="cap"><span class="tx"></span><span class="ac"></span></div>`;
    labels.appendChild(el); el.querySelector('.nm').onclick = () => C.focus(k);
    AG[k] = { pos, g, h, body, edge, sign, column, chevron, halo, s1, s2, col, hex, el, energy: 0, flash: 0, door: pos.clone().add(new V3(Math.sign(b[0]) * -ST || -ST, 0, Math.sign(b[1]) * -ST || -ST)) };
    gsap.from(g.scale, { y: .01, duration: U.reduced ? .01 : 1.2, delay: .4 + Math.random() * .8, ease: 'power3.out' }); });
}
function syncWanted() { const act = U.activeIncidents().slice(0, 12), keep = new Set(act.map(i => String(i.id)));
  Object.keys(WANTED).forEach(id => { if (!keep.has(id)) { scene.remove(WANTED[id].m); WANTED[id].el.remove(); delete WANTED[id]; } });
  act.forEach((inc, k) => { const sev = (inc.severity || '').toLowerCase(), stars = sev === 'high' ? 3 : sev === 'medium' ? 2 : 1, col = sev === 'high' ? COL.red : sev === 'medium' ? COL.orange : COL.yellow; let W = WANTED[inc.id];
    if (!W) { const m = new THREE.Group(); const o = new THREE.Mesh(new THREE.OctahedronGeometry(sev === 'high' ? 10 : 7, 0), new THREE.MeshBasicMaterial({ color: col, wireframe: true })); const h = sprite(col, 44, .5); m.add(o, h);
      const a = (-150 + k * (120 / Math.max(1, act.length - 1))) * Math.PI / 180, r = 330 + (k % 3) * 40; m.position.set(Math.cos(a) * r, 120 + (k % 4) * 18, Math.sin(a) * r); scene.add(m);
      const el = document.createElement('div'); el.className = 'wantedLbl'; labels.appendChild(el); W = WANTED[inc.id] = { m, o, h, el, ph: U.rand(0, 6), y: m.position.y };
      gsap.from(m.scale, { x: .01, y: .01, z: .01, duration: 1, delay: .6 + k * .08, ease: 'back.out(2)' }); }
    W.inc = inc; W.uncovered = !(inc.covered_by || []).length; W.el.innerHTML = `<span class="stars">${'★'.repeat(stars)}<i>${'★'.repeat(3 - stars)}</i></span>#${U.esc(inc.id)}`; W.el.classList.toggle('hunted', !W.uncovered); }); }

/* ---------- effects ---------- */
function route(toK, back) { const A = AG[toK]; const b = BLOCK[toK]; const sx = Math.sign(b[0]) || 1, sz = Math.sign(b[1]) || 1;
  const pts = [new V3(ST * sx, 0, ST * sz), new V3(b[0] * CELL - ST * sx, 0, ST * sz), new V3(b[0] * CELL - ST * sx, 0, b[1] * CELL - ST * sz)];
  if (pts[1].distanceTo(pts[0]) < 1) pts.splice(1, 1); return back ? pts.reverse() : pts; }
function car(toK, col, back, onArrive) { if (M.fastForward || CARS.length > 14) { if (!M.fastForward && onArrive) onArrive(); return; }
  const g = new THREE.Group(); const body = new THREE.Mesh(new THREE.BoxGeometry(9, 4, 16), new THREE.MeshBasicMaterial({ color: col })); body.position.y = 3; const cab = new THREE.Mesh(new THREE.BoxGeometry(8, 3, 7), new THREE.MeshBasicMaterial({ color: 0x1a1030 })); cab.position.set(0, 6.5, -1);
  const hl = sprite(COL.white, 18, .9); hl.position.set(0, 3, 9); const tl = sprite(COL.red, 12, .9); tl.position.set(0, 3, -9); g.add(body, cab, hl, tl); scene.add(g);
  const pts = route(toK, back); let len = 0; const seg = pts.slice(1).map((p, i) => { const l = p.distanceTo(pts[i]); len += l; return l; });
  CARS.push({ g, pts, seg, len, d: 0, speed: U.reduced ? 1e5 : Math.max(220, len / 1.6), col, onArrive, tail: 0 }); AU.engine(Math.min(2, len / 220 + .4)); }
function burst(p, col, n = 10, up = 30) { if (M.fastForward) return; for (let i = 0; i < n; i++) { const k = pNext = (pNext + 1) % 1200; Object.assign(pMeta[k], { life: 1, x: p.x + U.rand(-5, 5), y: p.y + U.rand(0, 6), z: p.z + U.rand(-5, 5), vx: U.rand(-14, 14), vy: U.rand(8, up), vz: U.rand(-14, 14), c: col, dec: .9 }); } }
function trail(p, col) { const k = pNext = (pNext + 1) % 1200; Object.assign(pMeta[k], { life: .7, x: p.x, y: p.y + 3, z: p.z, vx: 0, vy: 0, vz: 0, c: col, dec: 1.6 }); }
function typeInto(el, text) { clearInterval(el._ti); if (U.reduced || M.fastForward) { el.textContent = text; return; } let i = 0; el.textContent = ''; el._ti = setInterval(() => { i += 2; el.textContent = text.slice(0, i); if (i >= text.length) clearInterval(el._ti); }, 26); }
let bannerT; function showBanner(t1, t2, cls) { if (M.fastForward) return; clearTimeout(bannerT); banner.className = 'on ' + (cls || ''); banner.querySelector('.b1').textContent = t1; banner.querySelector('.b2').textContent = t2 || ''; bannerT = setTimeout(() => banner.className = '', 5200); }
let dirKey = null, dirUntil = 0;
function director(k, hold) { if (M.focused || U.reduced || M.fastForward) return; const n = performance.now(); if (dirKey === k && n < dirUntil) { dirUntil = n + hold * 1000; return; } if (n < dirUntil - 1500) return; dirKey = k; dirUntil = n + hold * 1000; const A = AG[k]; if (!A) return;
  gsap.to(rig, { tx: A.pos.x * .35, tz: A.pos.z * .35 - 10, px: HOME.px + A.pos.x * .3, duration: 3, ease: 'power2.inOut', overwrite: 'auto' }); }

/* ---------- engine events ---------- */
function wire() {
  on('state', () => syncWanted());
  on('enter', () => { AU.init(); camTo(HOME, U.reduced ? .01 : 5); hq.flash = 1; });
  on('settings', s => AU.set(s.sound)); on('layout', () => resize());
  on('mission_start', p => { hq.flash = 1; hq.energy = 1; hq.color = COL.pink.clone(); burst(new V3(0, 156, 0), COL.pink, 40, 60); hqLbl.querySelector('.ses').textContent = (p.title || '').slice(0, 90); hqLbl.querySelector('.cap').textContent = '';
    showBanner(p.playbook || 'New mission', (p.title || '').slice(0, 80), 'start'); AU.tone(196, .9, .06, 'sawtooth', 0, 392); });
  on('reset', () => M.order.forEach(k => { const A = AG[k]; if (A) { A.el.querySelector('.tx').textContent = ''; A.el.querySelector('.ac').textContent = ''; } }));
  on('agent_state', ({ agent, st }) => { const A = AG[agent]; if (!A) return; A.el.classList.toggle('working', st === 'working'); A.el.classList.toggle('blocked', st === 'blocked'); const s = A.el.querySelector('.st'); s.textContent = st === 'idle' ? '' : st === 'done' ? 'report in' : st;
    s.style.color = st === 'working' ? A.hex : st === 'blocked' ? '#FFB347' : st === 'done' ? '#7BFFC0' : ''; if (st === 'working') A.flash = 1; });
  on('core', p => { if (p.energy != null) hq.energy = p.energy; if (p.pulse) hq.flash = Math.max(hq.flash, p.pulse); });
  on('handoff', p => { const A = AG[p.to]; if (!A) return; car(p.to, A.col, false, () => { A.flash = 1; burst(A.pos.clone().setY(A.h + 20), A.col, 24); AU.tone(1180, .25, .05); }); director(p.to, 5); });
  on('step', p => { if (p.agent === 'orchestrator') typeInto(hqLbl.querySelector('.cap'), p.text); else if (AG[p.agent]) { typeInto(AG[p.agent].el.querySelector('.tx'), p.text); AG[p.agent].flash = .8; director(p.agent, 4); } });
  on('activity', p => { const A = AG[p.agent]; if (!A) return; A.el.querySelector('.ac').textContent = p.label + ' · ' + p.count + ' tool calls'; burst(A.pos.clone().setY(A.h), A.col, p.cat === 'hunting' ? 8 : 4, 24); A.flash = Math.max(A.flash, .5); if (Math.random() < .5) AU.tone(U.rand(1800, 2600), .06, .01, 'square'); });
  on('blocked', p => { const A = AG[p.agent]; if (!A) return; if (p.hard) { A.siren = 4; A.flash = 1; AU.siren(); } else { A.flash = Math.max(A.flash, .6); burst(A.pos.clone().setY(A.h), COL.orange, 6); } });
  on('needs_input', () => AU.siren());
  on('agent_done', p => { const A = AG[p.agent]; if (!A) return; A.flash = 1; burst(A.pos.clone().setY(A.h + 20), COL.green, 26); car(p.agent, COL.green, true, () => { hq.flash = .8; AU.tone(880, .3, .05); }); });
  on('mission_done', v => { hq.color = v.health === 'clean' ? COL.green.clone() : v.health === 'issues' ? COL.orange.clone() : COL.red.clone(); hq.flash = 1; hq.energy = .35;
    showBanner(v.health === 'clean' ? 'Mission complete' : v.health === 'issues' ? 'Mission complete · results to review' : 'Mission failed', U.headline(v.headline || '').slice(0, 110), v.health === 'clean' ? 'good' : v.health === 'issues' ? 'warn' : 'bad'); AU.fanfare(v.health !== 'failed' && v.health !== 'failed_inside'); });
  on('mode', ({ mode }) => { if (mode === 'live') { hq.color = COL.pink.clone(); hqLbl.querySelector('.ses').textContent = ''; hqLbl.querySelector('.cap').textContent = ''; } });
  on('focus', ({ agent }) => { const A = AG[agent]; if (!A) return; camTo({ px: A.pos.x + 70, py: 150, pz: A.pos.z + 190, tx: A.pos.x, ty: 30, tz: A.pos.z }, 2); M.order.forEach(x => AG[x] && AG[x].el.classList.toggle('dim', x !== agent)); AU.tone(1500, .1, .04); });
  on('home', () => { M.order.forEach(k => AG[k] && AG[k].el.classList.remove('dim')); camTo(HOME, 2); });
}

/* ---------- pointer ---------- */
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2(-9, -9); let drag = null;
function hits() { if (!camera) return null; ray.setFromCamera(mouse, camera); return ray.intersectObjects([...Object.values(WANTED).map(w => w.o), ...Object.values(AG).map(a => a.body)], false)[0]; }
function pointer() {
  stage.addEventListener('pointerdown', e => { drag = { x: e.clientX, yaw: userYaw, moved: false }; });
  addEventListener('pointerup', () => { if (drag && !drag.moved) { const h = hits(); const W = h && Object.values(WANTED).find(w => w.o === h.object); const k = h && Object.keys(AG).find(x => AG[x].body === h.object); if (W) C.openIncident(W.inc.id); else if (k) C.focus(k); } drag = null; });
  addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth * 2 - 1; mouse.y = -(e.clientY / innerHeight) * 2 + 1; if (drag) { const dx = e.clientX - drag.x; if (Math.abs(dx) > 4) drag.moved = true; userYaw = drag.yaw + dx * .004; }
    const h = hits(); const W = h && Object.values(WANTED).find(w => w.o === h.object); stage.style.cursor = h ? 'pointer' : ''; if (!W) { tip.style.display = 'none'; return; }
    tip.innerHTML = `<b>#${U.esc(W.inc.id)} · ${U.esc(W.inc.severity)}</b><br>${U.esc(W.inc.title)}<br><span>${W.uncovered ? 'No agent on it yet' : 'An agent is on it'}</span>`; tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 14) + 'px'; });
}

/* ---------- frame ---------- */
const proj = new V3(), scr = {};
function place(el, p, disp = 'block') { proj.copy(p).project(camera); scr.x = (proj.x * .5 + .5) * innerWidth; scr.y = (-proj.y * .5 + .5) * innerHeight; el.style.left = scr.x + 'px'; el.style.top = scr.y + 'px'; el.style.display = proj.z < 1 ? disp : 'none'; }
function frame(dt) { T += dt;
  drift += dt * (U.reduced ? 0 : .03); const yaw = Math.sin(drift) * .14 + userYaw, f = M.focused ? 1 : FIT; const ox = rig.px - rig.tx, oz = rig.pz - rig.tz, oy = rig.py - rig.ty, cy = Math.cos(yaw), sy = Math.sin(yaw);
  camera.position.set(rig.tx + (ox * cy - oz * sy) * f, rig.ty + oy * f, rig.tz + (ox * sy + oz * cy) * f); camera.lookAt(rig.tx, rig.ty, rig.tz);
  hq.flash = Math.max(0, hq.flash - dt * .9); const en = hq.energy + hq.flash * .8;
  hqRing.rotation.z += dt * (.6 + en * 3); hqRing.material.color.lerp(hq.color, dt * 2); HQ.edges.material.color.lerp(hq.color, dt * 2); HQ.halo.material.color.lerp(hq.color, dt * 2); HQ.halo.scale.setScalar(100 + en * 70 + Math.sin(T * 2) * 8);
  hqBeams.forEach((b, i) => { b.rotation.z = .5 + Math.sin(T * .5 + i * 2.2) * .35; b.rotation.x = Math.cos(T * .4 + i) * .3; b.material.opacity = .04 + en * .07; });
  M.order.forEach(k => { const A = AG[k]; if (!A) return; const st = M.agents[k].st, w = st === 'working', b = st === 'blocked'; A.flash = Math.max(0, A.flash - dt * 1.2); A.energy = U.lerp(A.energy, w ? 1 : b ? .7 : st === 'done' ? .35 : 0, dt * 2.5);
    const c = b ? COL.orange : st === 'done' ? COL.green : A.col; A.column.material.color.copy(c); A.chevron.material.color.copy(c); A.halo.material.color.copy(c); A.edge.material.color.copy(c); A.sign.material.color.copy(c);
    A.column.material.opacity = A.energy * (.22 + Math.sin(T * 4) * .06) + A.flash * .2; A.edge.material.opacity = .7 + A.energy * .3; A.sign.material.opacity = .6 + A.energy * .4 + (b ? Math.sin(T * 12) * .3 : 0);
    A.chevron.rotation.y += dt * (1 + A.energy * 3); A.chevron.position.y = A.h + 22 + Math.sin(T * 2 + A.pos.x) * 3; A.halo.scale.setScalar(36 + A.energy * 30 + A.flash * 40); A.halo.material.opacity = .15 + A.energy * .45 + A.flash * .3;
    A.siren = Math.max(0, (A.siren || 0) - dt); const ph = Math.floor(T * 8) % 2; A.s1.material.opacity = A.siren > 0 ? (ph ? .95 : .1) : 0; A.s2.material.opacity = A.siren > 0 ? (ph ? .1 : .95) : 0;
    const up = A.pos.z < -40; A.el.classList.toggle('up', up); place(A.el, A.g.position.clone().add(new V3(0, up ? A.h + 36 : -6, 0)), 'flex'); });
  place(hqLbl, new V3(0, -8, 0));
  for (let n = CARS.length - 1; n >= 0; n--) { const K = CARS[n]; K.d += dt * K.speed; let d = Math.min(K.d, K.len), i = 0; while (i < K.seg.length - 1 && d > K.seg[i]) { d -= K.seg[i]; i++; }
    const a = K.pts[i], b = K.pts[i + 1], u = Math.min(1, d / K.seg[i]); K.g.position.lerpVectors(a, b, u); K.g.lookAt(b.x, 0, b.z); K.tail += dt; if (K.tail > .02) { K.tail = 0; trail(K.g.position, K.col); }
    if (K.d >= K.len) { scene.remove(K.g); CARS.splice(n, 1); K.onArrive && K.onArrive(); } }
  for (let i = 0; i < 1200; i++) { const m = pMeta[i]; if (m.life <= 0) { PT.p[i * 3 + 1] = -9999; continue; } m.life -= dt * m.dec; m.x += m.vx * dt; m.y += m.vy * dt; m.z += m.vz * dt; m.vy -= dt * 20; const k = Math.max(0, m.life);
    PT.p[i * 3] = m.x; PT.p[i * 3 + 1] = Math.max(.5, m.y); PT.p[i * 3 + 2] = m.z; PT.c[i * 3] = m.c.r * k; PT.c[i * 3 + 1] = m.c.g * k; PT.c[i * 3 + 2] = m.c.b * k; }
  PT.g.attributes.position.needsUpdate = true; PT.g.attributes.color.needsUpdate = true;
  Object.values(WANTED).forEach(W => { W.ph += dt; W.m.position.y = W.y + Math.sin(W.ph) * 5; W.o.rotation.y += dt; W.h.material.opacity = W.uncovered ? .3 + Math.abs(Math.sin(W.ph * 3)) * .5 : .25; place(W.el, W.m.position.clone().add(new V3(0, 16, 0))); });
  renderer.render(scene, camera); }

window.Cockpit.registerTheme({
  id: 'heist', name: 'Heist City (3D)', voice: { rate: 1.0, pitch: .85 },
  colorOf: k => k === 'orchestrator' ? '#FF4FA3' : ({ blue: '#2DE2E6', red: '#FF4FA3', green: '#3DFF9A' }[(M.agents[k] || {}).team] || '#B8A9E0'),
  init(ctx) { ({ Cockpit: C, M, U, on, stage, labels } = ctx); buildScene(); buildAgents(); wire(); pointer(); },
  frame
});
})();
