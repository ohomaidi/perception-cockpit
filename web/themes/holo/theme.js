/* Hologram theme: 3D holographic SOC (three.js + GSAP). Subscribes to engine events only.
   Every object is a fact: around each agent a ring of segments shows its last 10 runs by outcome (newest at the top,
   clockwise), its label adds runs this week, open steps and next run; the core's colour is the overall status;
   incidents float on a 7-day clock behind the agents, coloured by where the agents are on them, with a beam to the
   Investigation agent while it works one. The 24-hour dial on the floor is the schedule.
   Free camera (shared): drag to orbit, right-drag or two fingers to pan, scroll or pinch to zoom, double-click to recentre. */
(function () {
'use strict';
let C, M, U, on, stage, labels, W, cam;
const V3 = THREE.Vector3, BLEND = THREE.AdditiveBlending;
const COL = { violet: new THREE.Color('#B794FF'), blue: new THREE.Color('#4C9BFF'), red: new THREE.Color('#FF6B7A'), green: new THREE.Color('#34D399'), amber: new THREE.Color('#FFC46B'), white: new THREE.Color('#ffffff'), slate: new THREE.Color('#5A6488') };
const TEAMC = { blue: COL.blue, red: COL.red, green: COL.green, core: COL.violet };

/* ---------- sound (from the story kit) ---------- */
const AU = { ctx: null, on: true,
  init() { return; /* the Live view is silent */ if (this.ctx) return; try { const c = this.ctx = new (window.AudioContext || window.webkitAudioContext)();
    this.master = c.createGain(); this.master.gain.value = 0; this.master.connect(c.destination); const comp = c.createDynamicsCompressor(); comp.connect(this.master); this.out = comp;
    const d = c.createDelay(1.5); d.delayTime.value = .42; const fb = c.createGain(); fb.gain.value = .35; const dl = c.createBiquadFilter(); dl.type = 'lowpass'; dl.frequency.value = 1800; d.connect(fb); fb.connect(dl); dl.connect(d); d.connect(comp); this.fx = d;
    const pf = c.createBiquadFilter(); pf.type = 'lowpass'; pf.frequency.value = 420; const pg = c.createGain(); pg.gain.value = .09; pf.connect(pg); pg.connect(comp);
    [55, 82.41, 110, 164.81, 220.5].forEach((f, i) => { const o = c.createOscillator(); o.type = i < 2 ? 'sawtooth' : 'triangle'; o.frequency.value = f; o.detune.value = U.rand(-8, 8); const g = c.createGain(); g.gain.value = [.5, .32, .28, .16, .1][i]; o.connect(g); g.connect(pf); o.start(); });
    const lfo = c.createOscillator(); lfo.frequency.value = .06; const lg = c.createGain(); lg.gain.value = 200; lfo.connect(lg); lg.connect(pf.frequency); lfo.start();
    this.noise = c.createBuffer(1, c.sampleRate * 2, c.sampleRate); const nd = this.noise.getChannelData(0); for (let i = 0; i < nd.length; i++) nd[i] = Math.random() * 2 - 1;
    this.master.gain.linearRampToValueAtTime(this.on ? .85 : 0, c.currentTime + 3); } catch (e) { this.ctx = null; } },
  set(on) { this.on = on; if (!this.ctx) return; this.master.gain.cancelScheduledValues(this.ctx.currentTime); this.master.gain.linearRampToValueAtTime(on ? .85 : 0, this.ctx.currentTime + .4); },
  ok() { return this.ctx && this.on && !M.fastForward; },
  whoosh(dur = 1.6, amp = .2) { if (!this.ok()) return; const c = this.ctx, s = c.createBufferSource(); s.buffer = this.noise; const f = c.createBiquadFilter(); f.type = 'bandpass'; f.Q.value = 1.4; const g = c.createGain(); const t = c.currentTime;
    f.frequency.setValueAtTime(180, t); f.frequency.exponentialRampToValueAtTime(2400, t + dur * .55); f.frequency.exponentialRampToValueAtTime(300, t + dur); g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(amp, t + dur * .45); g.gain.linearRampToValueAtTime(0, t + dur); s.connect(f); f.connect(g); g.connect(this.out); g.connect(this.fx); s.start(t); s.stop(t + dur); },
  boom(amp = .5) { if (!this.ok()) return; const c = this.ctx, t = c.currentTime, o = c.createOscillator(), g = c.createGain(); o.frequency.setValueAtTime(110, t); o.frequency.exponentialRampToValueAtTime(32, t + 1.2); g.gain.setValueAtTime(amp, t); g.gain.exponentialRampToValueAtTime(.001, t + 1.6); o.connect(g); g.connect(this.out); o.start(t); o.stop(t + 1.7); },
  ping(freq = 1320, amp = .05) { if (!this.ok()) return; const c = this.ctx, t = c.currentTime, o = c.createOscillator(); o.frequency.value = freq; const g = c.createGain(); g.gain.setValueAtTime(amp, t); g.gain.exponentialRampToValueAtTime(.0008, t + .35); o.connect(g); g.connect(this.out); g.connect(this.fx); o.start(t); o.stop(t + .4); },
  tick() { const n = performance.now(); if (n - (this._t || 0) < 110) return; this._t = n; this.ping(U.rand(2200, 3200), .008); },
  alarm() { if (!this.ok()) return; const c = this.ctx, t = c.currentTime; [0, .18].forEach(d => { const o = c.createOscillator(); o.type = 'square'; o.frequency.value = 440; const f = c.createBiquadFilter(); f.type = 'lowpass'; f.frequency.value = 1200; const g = c.createGain(); g.gain.setValueAtTime(.045, t + d); g.gain.exponentialRampToValueAtTime(.001, t + d + .15); o.connect(f); f.connect(g); g.connect(this.out); o.start(t + d); o.stop(t + d + .16); }); },
  chord(fr, amp = .05, dur = 4) { if (!this.ok()) return; const c = this.ctx, t = c.currentTime; fr.forEach(f => { const o = c.createOscillator(); o.type = 'triangle'; o.frequency.value = f; const g = c.createGain(); g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(amp, t + .6); g.gain.exponentialRampToValueAtTime(.0008, t + dur); o.connect(g); g.connect(this.out); g.connect(this.fx); o.start(t); o.stop(t + dur); }); }
};

/* ---------- scene ---------- */
let renderer, scene, camera, GLOW; const HOME = { px: 0, py: 250, pz: 400, tx: 0, ty: -14, tz: 0 }; const rig = { px: 0, py: 900, pz: 1700, tx: 0, ty: 0, tz: 0 };
let FIT = 1, drift = 0, userYaw = 0, userPitch = 0, T = 0;
const R = 150, FLOOR_Y = -64, DIAL_R = 212;
const LAYOUT = { triage: [116, 8], investigation: [146, 8], threat_intel: [176, 8], detection: [206, 8], recon: [318, 30], pentest: [292, 30], posture: [62, -2], identity: [34, -2], remediation: [6, -2] };
const ICON = { triage: 'M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9M10.3 21a1.94 1.94 0 0 0 3.4 0', investigation: 'M11 3a8 8 0 1 0 0 16 8 8 0 0 0 0-16zM21 21l-4.3-4.3',
  threat_intel: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20', detection: 'M16 18l6-6-6-6M8 6l-6 6 6 6',
  recon: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20zM12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM22 12h-5M7 12H2M12 7V2M12 22v-5', pentest: 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10zM12 8v4M12 16h.01',
  posture: 'M4 20V10M10 20V4M16 20v-8M22 20H2', identity: 'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8zM16 11l2 2 4-4',
  remediation: 'M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.8-3.8a6 6 0 0 1-7.9 7.9l-6.9 6.9a2.1 2.1 0 0 1-3-3l6.9-6.9a6 6 0 0 1 7.9-7.9z' };
const AG = {}, SHARDS = {}, SLOTS = [], DIALLBL = [], COMETS = [], TEAMFLOW = [];
let CORE, coreBall, coreW1, coreW2, coreRings, coreH1, coreH2, corePillar, DIAL, nowHand, HZ, TF, tfMeta, TRAIL, BP, bMeta, bNext = 0, coreLbl, tip;
const coreState = { energy: .3, flash: 0, color: COL.violet.clone() };

const sprite = (color, scale, op = 1) => { const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: GLOW, color, transparent: true, opacity: op, depthWrite: false, blending: BLEND })); s.scale.set(scale, scale, 1); return s; };
const lineMat = (color, op = .4) => new THREE.LineBasicMaterial({ color, transparent: true, opacity: op, depthWrite: false, blending: BLEND });
const basic = (color, op, wire) => new THREE.MeshBasicMaterial({ color, transparent: true, opacity: op, wireframe: !!wire, depthWrite: false, blending: BLEND });
function mkPts(n, size, op = 1) { const p = new Float32Array(n * 3), c = new Float32Array(n * 3); const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); g.setAttribute('color', new THREE.BufferAttribute(c, 3));
  const o = new THREE.Points(g, new THREE.PointsMaterial({ size, map: GLOW, transparent: true, opacity: op, depthWrite: false, blending: BLEND, vertexColors: true, sizeAttenuation: true })); return { p, c, g, o }; }
function iconTex(d, color) { const c = document.createElement('canvas'); c.width = c.height = 128; const x = c.getContext('2d'); x.translate(16, 16); x.scale(4, 4); x.strokeStyle = color; x.lineWidth = 1.6; x.lineCap = 'round'; x.lineJoin = 'round'; x.shadowColor = color; x.shadowBlur = 3; x.stroke(new Path2D(d)); const t = new THREE.CanvasTexture(c); t.anisotropy = 8; return t; }
const ang = h => (270 + h * 15) * Math.PI / 180; const onDial = (h, r) => new V3(Math.cos(ang(h)) * r, 0, Math.sin(ang(h)) * r);
function ring(r, color, op, seg = 256, dash) { const pts = []; for (let i = 0; i <= seg; i++) { const a = i / seg * Math.PI * 2; pts.push(new V3(Math.cos(a) * r, 0, Math.sin(a) * r)); } const g = new THREE.BufferGeometry().setFromPoints(pts);
  const l = dash ? new THREE.Line(g, new THREE.LineDashedMaterial({ color, transparent: true, opacity: op, dashSize: dash, gapSize: dash, depthWrite: false, blending: BLEND })) : new THREE.Line(g, lineMat(color, op)); if (dash) l.computeLineDistances(); return l; }

function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  const L = M.layout || { right: 0, top: 76 }; const free = Math.max(360, innerWidth - L.right - 48); const halfW = Math.tan(camera.fov * Math.PI / 360) * camera.aspect;
  FIT = U.clamp(((R + 70) / ((free / innerWidth) * halfW)) / Math.hypot(HOME.py - HOME.ty, HOME.pz), .8, 2.2); if (cam) cam.fit = FIT;
  camera.setViewOffset(innerWidth, innerHeight, L.right / 2, -(L.top || 0) / 3, innerWidth, innerHeight); }
function camTo(c, dur = 2.6) { if (U.reduced) dur = .01; gsap.to(rig, { ...c, duration: dur, ease: 'power3.inOut', overwrite: 'auto' }); AU.whoosh(Math.max(.6, dur * .8), .18); }

function buildScene() {
  const canvas = document.createElement('canvas'); stage.appendChild(canvas);
  renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' }); renderer.setPixelRatio(Math.min(devicePixelRatio, 2)); renderer.setClearColor(0x03050B, 1);
  scene = new THREE.Scene(); scene.fog = new THREE.FogExp2(0x03050B, .0011); camera = new THREE.PerspectiveCamera(48, 1, .1, 5000);
  GLOW = (() => { const c = document.createElement('canvas'); c.width = c.height = 128; const x = c.getContext('2d'); const g = x.createRadialGradient(64, 64, 0, 64, 64, 64); g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(.18, 'rgba(255,255,255,.85)'); g.addColorStop(.42, 'rgba(255,255,255,.22)'); g.addColorStop(1, 'rgba(255,255,255,0)'); x.fillStyle = g; x.fillRect(0, 0, 128, 128); return new THREE.CanvasTexture(c); })();
  // stars
  { const n = 2400, s = mkPts(n, 5, .8); for (let i = 0; i < n; i++) { const r = U.rand(1200, 2400), th = U.rand(0, 6.283), ph = Math.acos(U.rand(-.2, 1)); s.p[i * 3] = r * Math.sin(ph) * Math.cos(th); s.p[i * 3 + 1] = r * Math.cos(ph) * .7 - 100; s.p[i * 3 + 2] = r * Math.sin(ph) * Math.sin(th); const k = U.rand(.3, 1); s.c[i * 3] = k * .8; s.c[i * 3 + 1] = k * .82; s.c[i * 3 + 2] = k; } s.o.material.fog = false; scene.add(s.o); }
  // data horizon
  { const nx = 150, nz = 60, s = mkPts(nx * nz, 3.2, .75); const base = []; let i = 0; for (let z = 0; z < nz; z++) for (let x = 0; x < nx; x++) { const px = (x / (nx - 1) - .5) * 2600, pz = -260 - z * 22; base.push([px, pz]); s.p[i * 3] = px; s.p[i * 3 + 2] = pz; const c = COL.violet.clone().lerp(COL.blue, x / nx); const k = .25 + .5 * (1 - z / nz); s.c[i * 3] = c.r * k; s.c[i * 3 + 1] = c.g * k; s.c[i * 3 + 2] = c.b * k; i++; } scene.add(s.o); HZ = { s, base }; }
  // dial
  DIAL = new THREE.Group(); DIAL.position.y = FLOOR_Y; scene.add(DIAL);
  [[DIAL_R, .35], [DIAL_R - 18, .18], [150, .12], [70, .1]].forEach(([r, o]) => DIAL.add(ring(r, COL.violet, o))); DIAL.add(ring(DIAL_R + 22, COL.blue, .22, 256, 4));
  { const pos = []; for (let h = 0; h < 24; h += .25) { const a = ang(h), r1 = DIAL_R - (h % 1 === 0 ? (h % 3 === 0 ? 16 : 10) : 5); pos.push(Math.cos(a) * r1, 0, Math.sin(a) * r1, Math.cos(a) * DIAL_R, 0, Math.sin(a) * DIAL_R); }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); DIAL.add(new THREE.LineSegments(g, lineMat(COL.violet, .45))); }
  nowHand = new THREE.Group(); DIAL.add(nowHand); nowHand.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([new V3(0, 0, 0), new V3(DIAL_R + 26, 0, 0)]), lineMat(COL.white, .85)));
  for (let k = 1; k <= 14; k++) { const a = -k * .012; nowHand.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints([new V3(40, 0, 0), new V3(Math.cos(a) * DIAL_R, 0, Math.sin(a) * DIAL_R)]), lineMat(COL.violet, .22 * (1 - k / 15)))); }
  { const t = sprite(COL.white, 22, .9); t.position.set(DIAL_R + 26, 0, 0); nowHand.add(t); }
  // core
  CORE = new THREE.Group(); CORE.position.y = 14; scene.add(CORE);
  coreBall = new THREE.Mesh(new THREE.SphereGeometry(8, 32, 32), new THREE.MeshBasicMaterial({ color: 0xEDE4FF, transparent: true, opacity: .95 }));
  coreW1 = new THREE.Mesh(new THREE.IcosahedronGeometry(14, 1), basic(COL.violet, .55, true)); coreW2 = new THREE.Mesh(new THREE.IcosahedronGeometry(21, 0), basic(COL.blue, .22, true));
  coreRings = [26, 33, 41].map((r, i) => { const m = new THREE.Mesh(new THREE.TorusGeometry(r, .35, 8, 180), basic(i === 1 ? COL.blue : COL.violet, .55)); m.rotation.set(U.rand(0, 3), U.rand(0, 3), 0); CORE.add(m); return m; });
  coreH1 = sprite(COL.violet, 90, .65); coreH2 = sprite(COL.blue, 200, .22); CORE.add(coreBall, coreW1, coreW2, coreH1, coreH2);
  corePillar = new THREE.Mesh(new THREE.CylinderGeometry(2.2, 9, 84, 24, 1, true), basic(COL.violet, .12)); corePillar.position.y = (FLOOR_Y - 14) / 2 - 4; CORE.add(corePillar);
  coreLbl = document.createElement('div'); coreLbl.id = 'coreLbl'; coreLbl.innerHTML = '<div class="nm">MAIN AGENT · ORCHESTRATOR</div><div class="cap"></div><div class="ses"></div>'; labels.appendChild(coreLbl);
  // fx pools
  TF = mkPts(180, 3.4, .9); scene.add(TF.o); tfMeta = [...Array(180)].map((_, i) => ({ team: i % 3, u: Math.random(), sp: U.rand(.02, .06) }));
  TRAIL = mkPts(40 * 24, 4.2, 1); scene.add(TRAIL.o); BP = mkPts(900, 3.6, 1); scene.add(BP.o); bMeta = [...Array(900)].map(() => ({ life: 0 }));
  tip = document.createElement('div'); tip.id = 'holoTip'; tip.className = 'glass'; document.body.appendChild(tip);
  cam = W.OrbitCam(camera, renderer.domElement, { target: [HOME.tx, HOME.ty, HOME.tz], dist: Math.hypot(HOME.py - HOME.ty, HOME.pz - HOME.tz), yaw: 0, pitch: Math.atan2(HOME.py - HOME.ty, HOME.pz - HOME.tz), min: 60, max: 2000 });
  cam.dist = 1900; renderer.domElement.style.cursor = 'grab';
  addEventListener('resize', resize); resize();
}
function buildAgents() {
  M.order.forEach(k => { const a = M.agents[k]; if (!LAYOUT[k]) return; const [deg, y] = LAYOUT[k]; const th = deg * Math.PI / 180; const pos = new V3(Math.cos(th) * R, y, Math.sin(th) * R);
    const col = TEAMC[a.team] || COL.slate; const hex = '#' + col.getHexString(); const g = new THREE.Group(); g.position.copy(pos); scene.add(g);
    const hexPts = []; for (let i = 0; i <= 6; i++) { const t = i / 6 * Math.PI * 2 + Math.PI / 6; hexPts.push(new V3(Math.cos(t) * 15, 0, Math.sin(t) * 15)); }
    const plate = new THREE.Line(new THREE.BufferGeometry().setFromPoints(hexPts), lineMat(col, .7)); plate.position.y = -11; g.add(plate);
    const plate2 = new THREE.Mesh(new THREE.CircleGeometry(14, 6), basic(col, .08)); plate2.rotation.x = -Math.PI / 2; plate2.position.y = -11; g.add(plate2);
    const icon = new THREE.Sprite(new THREE.SpriteMaterial({ map: iconTex(ICON[k], hex), transparent: true, depthWrite: false, opacity: .95 })); icon.scale.set(19, 19, 1); g.add(icon);
    const halo = sprite(col, 46, .35); g.add(halo);
    const ringM = new THREE.Mesh(new THREE.TorusGeometry(15, .45, 8, 120, Math.PI * 1.4), basic(col, 0)); ringM.rotation.x = Math.PI / 2; ringM.position.y = -11; g.add(ringM);
    const ring2 = new THREE.Mesh(new THREE.TorusGeometry(19, .25, 8, 120, Math.PI * .7), basic(col, 0)); ring2.rotation.x = Math.PI / 2; ring2.position.y = -11; g.add(ring2);
    const pillar = new THREE.Mesh(new THREE.CylinderGeometry(1.2, 6, y - FLOOR_Y, 16, 1, true), basic(col, 0)); pillar.position.y = -(y - FLOOR_Y) / 2 - 11; g.add(pillar);
    const link = new THREE.Line(new THREE.BufferGeometry().setFromPoints(new THREE.QuadraticBezierCurve3(CORE.position.clone(), new V3(pos.x * .5, Math.max(pos.y, CORE.position.y) + 70, pos.z * .5), pos).getPoints(40)), lineMat(col, 0)); scene.add(link);
    const runs = new THREE.Group(); runs.position.y = -11; g.add(runs); PICK.push({ obj: plate2, kind: 'agent', k });
    const el = document.createElement('div'); el.className = 'agl'; el.innerHTML = `<button class="nm" title="${U.esc(a.name)}">${U.esc(a.short)}</button><div class="facts"></div><div class="hu">with ${U.esc(a.human || '')}</div><div class="st"></div><div class="cap"><span class="tx"></span><span class="ac"></span></div>`;
    labels.appendChild(el); el.querySelector('.nm').onclick = () => C.focus(k);
    AG[k] = { pos, g, icon, halo, ringM, ring2, pillar, link, col, hex, el, energy: 0, flash: 0, runs, sig: '' };
    gsap.from(g.scale, { x: .001, y: .001, z: .001, duration: U.reduced ? .01 : 1.4, delay: .6 + Math.random() * .8, ease: 'back.out(1.6)' }); });
  ['blue', 'red', 'green'].forEach(t => { const ks = M.order.filter(k => AG[k] && M.agents[k].team === t); if (ks.length < 2) return; const d = ks.map(k => LAYOUT[k][0]); const lo = Math.min(...d) - 10, hi = Math.max(...d) + 10, y = LAYOUT[ks[0]][1] - 11;
    const pts = []; for (let i = 0; i <= 80; i++) { const a = (lo + (hi - lo) * i / 80) * Math.PI / 180; pts.push(new V3(Math.cos(a) * R, y, Math.sin(a) * R)); }
    scene.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lineMat(TEAMC[t], .35))); TEAMFLOW.push({ lo, hi, y, col: TEAMC[t] }); });
}
let dialBuilt = false;
function buildDial() { if (dialBuilt || !M.state) return; dialBuilt = true;
  for (let h = 0; h < 24; h += 6) { const el = document.createElement('div'); el.className = 'dialLbl'; el.textContent = String(h).padStart(2, '0'); labels.appendChild(el); DIALLBL.push({ el, p: onDial(h, DIAL_R + 40).add(new V3(0, FLOOR_Y, 0)) }); }
  M.order.forEach(k => (M.agents[k].slots || []).forEach(s => { const col = TEAMC[M.agents[k].team] || COL.slate; const p = onDial(s.h, DIAL_R - 30); const g = new THREE.Group(); g.position.copy(p); DIAL.add(g);
    const stem = new THREE.Line(new THREE.BufferGeometry().setFromPoints([new V3(0, 0, 0), new V3(0, 16, 0)]), lineMat(col, .8)); const t = sprite(col, 14, .9); t.position.y = 16; const base = new THREE.Mesh(new THREE.RingGeometry(3, 4.5, 24), basic(col, .6)); base.rotation.x = -Math.PI / 2; g.add(stem, t, base);
    SLOTS.push({ g, tip: t, stem, a: M.agents[k], s }); }));
  (M.profile.handovers || []).forEach(h => { const a0 = ang(h) - .05, a1 = ang(h) + .05; const pts = []; for (let i = 0; i <= 20; i++) { const a = a0 + (a1 - a0) * i / 20; pts.push(new V3(Math.cos(a) * (DIAL_R + 12), 0, Math.sin(a) * (DIAL_R + 12))); }
    DIAL.add(new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts), lineMat(COL.violet, .95))); const gate = new THREE.Mesh(new THREE.PlaneGeometry(18, 26), basic(COL.violet, .12)); gate.position.copy(onDial(h, DIAL_R + 12)).setY(13); gate.lookAt(0, 13, 0); DIAL.add(gate);
    const el = document.createElement('div'); el.className = 'dialLbl ho'; el.textContent = 'HANDOVER ' + String(h).padStart(2, '0') + ':00'; labels.appendChild(el); DIALLBL.push({ el, p: onDial(h, DIAL_R + 70).add(new V3(0, FLOOR_Y, 0)) }); });
  const nl = document.createElement('div'); nl.className = 'dialLbl now'; nl.textContent = 'NOW'; labels.appendChild(nl); DIALLBL.push({ el: nl, now: true, p: new V3() }); }
const PICK = [];
// a ring of up to 10 segments per agent: its last runs by outcome, newest at the top, older clockwise
function syncAgents() { M.order.forEach(k => { const A = AG[k]; if (!A) return; const f = W.facts(M.agents[k]), nx = W.nextRun(M.agents[k], U);
    A.el.querySelector('.facts').textContent = `${f.runs7} run${f.runs7 === 1 ? '' : 's'} this week · ${f.open} open step${f.open === 1 ? '' : 's'}${nx ? ' · next ' + nx : ''}`;
    const sig = f.hist.map(x => x.h + x.session).join(); if (sig === A.sig) return; A.sig = sig; A.runs.clear();
    for (let i = PICK.length - 1; i >= 0; i--) if (PICK[i].kind === 'run' && PICK[i].k === k) PICK.splice(i, 1);
    f.hist.forEach((r, i) => { const t = -Math.PI / 2 + i * (Math.PI * 2 / 10), m = new THREE.Mesh(new THREE.BoxGeometry(9, 3, 3.4), new THREE.MeshBasicMaterial({ color: W.outcome[r.h] || W.outcome.clean }));
      m.position.set(Math.cos(t) * 26, 0, Math.sin(t) * 26); m.rotation.y = -t + Math.PI / 2; m.userData.pulse = r.h === 'running'; A.runs.add(m); PICK.push({ obj: m, kind: 'run', k, run: r, idx: i + 1 }); }); }); }
function hubSummary() { const c = (M.state && M.state.counters) || {}, unc = U.uncovered().length, t = W.tone(M, U);
  if (M.mode === 'live') coreState.color = new THREE.Color(W.toneColor[t]);
  let sum = coreLbl.querySelector('.sum'); if (!sum) { sum = document.createElement('div'); sum.className = 'sum'; coreLbl.insertBefore(sum, coreLbl.querySelector('.cap')); }
  sum.textContent = [c.running ? c.running + ' running' : 'nothing running', c.needs_input ? c.needs_input + ' waiting for you' : '', unc ? unc + ' incident' + (unc > 1 ? 's' : '') + ' with no agent' : 'every incident has an agent'].filter(Boolean).join(' · '); }
// incidents: a 7-day clock behind the agents (newest on the right), height by severity, colour by where the agents are
function syncShards() { const act = U.shownIncidents().slice(0, 24); const keep = new Set(act.map(i => String(i.id)));
  Object.keys(SHARDS).forEach(id => { if (!keep.has(id)) { scene.remove(SHARDS[id].m); if (SHARDS[id].beam) scene.remove(SHARDS[id].beam); SHARDS[id].el.remove(); for (let i = PICK.length - 1; i >= 0; i--) if (PICK[i].id === id) PICK.splice(i, 1); delete SHARDS[id]; } });
  W.layoutIncidents(act).forEach((sp, k) => { const inc = sp.inc, id = String(inc.id), sev = W.sevRank(inc.severity), ag = W.agentOf(inc), hexc = (W.incident[ag.k] || W.incident.none)[0], col = new THREE.Color(hexc); let S = SHARDS[id];
    if (!S) { const m = new THREE.Group(); const o = new THREE.Mesh(new THREE.OctahedronGeometry(sev === 3 ? 9 : 6.5, 0), basic(col, .85, true)); const h = sprite(col, 34, .45); m.add(o, h); scene.add(m);
      const el = document.createElement('div'); el.className = 'shardLbl'; labels.appendChild(el);
      S = SHARDS[id] = { m, o, h, el, ph: U.rand(0, 6), base: new V3() }; PICK.push({ obj: o, kind: 'inc', id }); gsap.from(m.scale, { x: .01, y: .01, z: .01, duration: 1.2, delay: .6 + k * .05, ease: 'back.out(2)' }); }
    const r = 300 + sp.row * 40; S.base.set(Math.cos(sp.ang) * r, 14 + sev * 14, Math.sin(sp.ang) * r); S.m.position.copy(S.base); S.o.material.color.copy(col); S.h.material.color.copy(col); S.inc = inc; S.k = ag.k;
    const age = sp.ageH < 1 ? Math.max(1, Math.round(sp.ageH * 60)) + ' min' : sp.ageH < 48 ? Math.round(sp.ageH) + ' h' : Math.round(sp.ageH / 24) + ' d';
    S.el.innerHTML = `<span class="dotk" style="background:${hexc}"></span>#${U.esc(inc.id)} <small>${age}</small>`;
    if (ag.k === 'working' && AG.investigation && !S.beam) { const to = AG.investigation.pos, curve = new THREE.QuadraticBezierCurve3(S.base.clone(), S.base.clone().lerp(to, .5).setY(110), to.clone());
      S.beam = new THREE.Line(new THREE.BufferGeometry().setFromPoints(curve.getPoints(40)), new THREE.LineDashedMaterial({ color: W.outcome.running, dashSize: 6, gapSize: 4, transparent: true, opacity: .85 })); S.beam.computeLineDistances(); scene.add(S.beam); }
    if (ag.k !== 'working' && S.beam) { scene.remove(S.beam); S.beam = null; } }); }

/* ---------- effects ---------- */
function comet(from, to, col, dur = 1.3, onArrive) { if (COMETS.length > 22 || M.fastForward) { onArrive && !M.fastForward && onArrive(); return; } const mid = from.clone().lerp(to, .5); mid.y = Math.max(from.y, to.y) + 60 + U.rand(0, 30);
  const head = sprite(col, 26, 1); scene.add(head); COMETS.push({ curve: new THREE.QuadraticBezierCurve3(from.clone(), mid, to.clone()), head, col, t: 0, dur: U.reduced ? .01 : dur, onArrive }); }
function burst(pos, col, n = 8) { if (M.fastForward) return; for (let i = 0; i < n; i++) { const k = bNext = (bNext + 1) % 900; Object.assign(bMeta[k], { life: 1, x: pos.x + U.rand(-6, 6), y: pos.y + U.rand(-6, 4), z: pos.z + U.rand(-6, 6), vx: U.rand(-8, 8), vy: U.rand(10, 34), vz: U.rand(-8, 8), c: col }); } }
function typeInto(el, text) { clearInterval(el._ti); if (U.reduced || M.fastForward) { el.textContent = text; return; } let i = 0; el.textContent = ''; el._ti = setInterval(() => { i += 2; el.textContent = text.slice(0, i); if (i >= text.length) clearInterval(el._ti); }, 28); }
let dirKey = null, dirUntil = 0;
function director(k) { if (M.focused || U.reduced || M.fastForward || cam.idle() < 25) return; const A = AG[k]; if (A) cam.flyTo({ target: [A.pos.x * .32, A.pos.y * .3 - 6, A.pos.z * .32] }); }

/* ---------- engine events ---------- */
function wire() {
  on('state', () => { syncShards(); buildDial(); syncAgents(); hubSummary(); });
  on('enter', () => { cam.flyHome(); coreState.flash = 1; });
  on('settings', s => AU.set(s.sound));
  on('layout', () => resize());
  on('mission_start', p => { coreState.flash = 1; coreState.energy = 1; coreState.color = COL.violet.clone(); AU.boom(.5); burst(CORE.position, COL.violet, 40); coreLbl.querySelector('.ses').textContent = (p.title || '').slice(0, 90); coreLbl.querySelector('.cap').textContent = ''; });
  on('reset', () => M.order.forEach(k => { const A = AG[k]; if (A) { A.el.querySelector('.tx').textContent = ''; A.el.querySelector('.ac').textContent = ''; } }));
  on('agent_state', ({ agent, st }) => { const A = AG[agent]; if (!A) return; A.el.classList.toggle('working', st === 'working'); A.el.classList.toggle('blocked', st === 'blocked'); const s = A.el.querySelector('.st'); s.textContent = st === 'idle' ? '' : st;
    s.style.color = st === 'working' ? A.hex : st === 'blocked' ? '#FFC46B' : st === 'done' ? '#7BEBC0' : ''; if (st === 'working') A.flash = 1; });
  on('core', p => { if (p.energy != null) coreState.energy = p.energy; if (p.pulse) coreState.flash = Math.max(coreState.flash, p.pulse); });
  on('handoff', p => { const A = AG[p.to]; if (!A) return; comet(CORE.position, A.pos, A.col, 1.4, () => { A.flash = 1; burst(A.pos, A.col, 24); AU.ping(1180, .06); }); director(p.to, 5); });
  on('step', p => { if (p.agent === 'orchestrator') typeInto(coreLbl.querySelector('.cap'), p.text); else if (AG[p.agent]) { typeInto(AG[p.agent].el.querySelector('.tx'), p.text); AG[p.agent].flash = .8; director(p.agent, 4); } });
  on('activity', p => { const A = AG[p.agent]; if (!A) return; A.el.querySelector('.ac').textContent = p.label + ' · ' + p.count + ' TOOL CALLS'; burst(A.pos, A.col, p.cat === 'hunting' ? 10 : 5); A.flash = Math.max(A.flash, .5); if (Math.random() < .18) comet(CORE.position, A.pos, A.col, .9); AU.tick(); });
  on('blocked', p => { const A = AG[p.agent]; if (!A) return; if (p.hard) { A.flash = 1; burst(A.pos, COL.amber, 30); AU.alarm(); } else { A.flash = Math.max(A.flash, .6); burst(A.pos, COL.amber, 6); } });
  on('needs_input', () => AU.alarm());
  on('agent_done', p => { const A = AG[p.agent]; if (!A) return; A.flash = 1; burst(A.pos, COL.green, 26); comet(A.pos, CORE.position, A.col, 1.2, () => { coreState.flash = .8; AU.ping(880, .05); }); });
  on('mission_done', v => { coreState.color = v.health === 'clean' ? COL.green.clone() : v.health === 'issues' ? COL.amber.clone() : COL.red.clone(); coreState.flash = 1; coreState.energy = .35; AU.chord(v.health === 'clean' ? [261.6, 329.6, 392, 523.3] : [220, 261.6, 329.6, 415.3], .05, 5); });
  on('mode', ({ mode }) => { if (mode === 'live') { coreState.color = COL.violet.clone(); coreLbl.querySelector('.ses').textContent = ''; coreLbl.querySelector('.cap').textContent = ''; } });
  on('focus', ({ agent }) => { const A = AG[agent]; if (!A) return; cam.flyTo({ target: [A.pos.x, A.pos.y - 4, A.pos.z], dist: 200, yaw: Math.atan2(A.pos.x, A.pos.z), pitch: .45 }, true);
    M.order.forEach(x => AG[x] && AG[x].el.classList.toggle('dim', x !== agent)); AU.ping(1500, .04); });
  on('home', () => { M.order.forEach(k => AG[k] && AG[k].el.classList.remove('dim')); cam.flyHome(); });
}

/* ---------- pointer: hover explains, click opens ---------- */
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2(-9, -9);
function hit() { if (!camera) return null; ray.setFromCamera(mouse, camera); const objs = [...PICK.map(p => p.obj), ...SLOTS.map(s => s.tip)]; const h = ray.intersectObjects(objs, false)[0]; if (!h) return null;
  return PICK.find(p => p.obj === h.object) || { kind: 'slot', L: SLOTS.find(s => s.tip === h.object) }; }
function pointer() { const dom = renderer.domElement;
  dom.addEventListener('pointerup', e => { if (cam.moved || e.button !== 0) return; const p = hit(); if (!p) return;
    if (p.kind === 'inc') C.openIncident(p.id); else if (p.kind === 'run') C.openSession(p.run.session); else if (p.kind === 'agent') C.focus(p.k); });
  dom.addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth * 2 - 1; mouse.y = -(e.clientY / innerHeight) * 2 + 1; if (e.buttons) { tip.style.display = 'none'; dom.style.cursor = 'grabbing'; return; }
    const p = hit(); dom.style.cursor = p ? 'pointer' : 'grab'; if (!p) { tip.style.display = 'none'; return; } let h = '';
    if (p.kind === 'inc') { const S = SHARDS[p.id], ag = W.agentOf(S.inc); h = `<b>#${U.esc(S.inc.id)} · ${U.esc(S.inc.severity)}</b><br>${U.esc(S.inc.title)}<br><span style="color:${(W.incident[ag.k] || W.incident.none)[0]}">${U.esc(ag.label)}</span><br><i>Click to open</i>`; }
    else if (p.kind === 'run') h = `<b>${U.esc(M.agents[p.k].short)}: run ${p.idx} of the last ${W.facts(M.agents[p.k]).hist.length} (1 = newest)</b><br>${U.esc(W.outcomeText[p.run.h] || p.run.h)} · ${U.esc(U.dayLbl(U.parseT(p.run.t)))} ${U.hhmm(U.parseT(p.run.t))}<br><i>Click to open the report</i>`;
    else if (p.kind === 'agent') h = `<b>${U.esc(M.agents[p.k].name)}</b><br>The ring shows its last 10 runs: green completed, amber results to review, red didn't complete, blue running.<br><i>Click to focus</i>`;
    else { const L = p.L; h = `<b>${U.esc(L.a.name)}</b><br>Scheduled ${String(Math.floor(L.s.h)).padStart(2, '0')}:${String(Math.round((L.s.h % 1) * 60)).padStart(2, '0')} ${U.esc(M.profile.tz_name)}${L.s.days ? ' · ' + L.s.days.map(d => ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][d]).join(', ') : ''}`; }
    tip.innerHTML = h; tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 14) + 'px'; });
  dom.addEventListener('pointerleave', () => { tip.style.display = 'none'; }); }

/* ---------- frame ---------- */
const proj = new V3(), scr = {};
function toScreen(p) { proj.copy(p).project(camera); scr.x = (proj.x * .5 + .5) * innerWidth; scr.y = (-proj.y * .5 + .5) * innerHeight; scr.vis = proj.z < 1; return scr; }
function place(el, p, disp = 'block') { toScreen(p); el.style.left = scr.x + 'px'; el.style.top = scr.y + 'px'; el.style.display = scr.vis ? disp : 'none'; }
let declT = 0;
function frame(dt) { T += dt;
  cam.update(dt, U.reduced);
  coreState.flash = Math.max(0, coreState.flash - dt * .9); const en = coreState.energy + coreState.flash * .8;
  coreRings.forEach((r, i) => { r.rotation.x += dt * (.2 + i * .15) * (1 + en * 2); r.rotation.y += dt * (.3 - i * .1) * (1 + en * 2); r.material.opacity = .3 + en * .4; });
  coreW1.rotation.y += dt * .4 * (1 + en); coreW1.rotation.x += dt * .15; coreW2.rotation.y -= dt * .2 * (1 + en);
  coreH1.material.color.lerp(coreState.color, dt * .8); coreH1.scale.setScalar(80 + en * 50 + Math.sin(T * 2) * 6); coreH1.material.opacity = .5 + en * .3; coreH2.scale.setScalar(180 + en * 80); corePillar.material.opacity = .06 + en * .12; coreBall.scale.setScalar(1 + coreState.flash * .35 + Math.sin(T * 3) * .03);
  M.order.forEach(k => { const A = AG[k]; if (!A) return; const st = M.agents[k].st; A.flash = Math.max(0, A.flash - dt * 1.2); const w = st === 'working', b = st === 'blocked';
    A.energy = U.lerp(A.energy, w ? 1 : b ? .7 : st === 'done' ? .35 : 0, dt * 2.5); const c = b ? COL.amber : A.col;
    A.ringM.material.color.copy(c); A.ring2.material.color.copy(c); A.halo.material.color.copy(c); A.ringM.material.opacity = A.energy * .9; A.ring2.material.opacity = A.energy * .6;
    A.ringM.rotation.z += dt * (b ? 0 : 3.2) * A.energy; A.ring2.rotation.z -= dt * (b ? 0 : 2) * A.energy; A.pillar.material.opacity = A.energy * .16 + A.flash * .15;
    A.link.material.opacity = w ? .35 + Math.sin(T * 5) * .12 : (b ? .25 : 0); A.link.material.color.copy(c);
    A.halo.scale.setScalar(40 + A.energy * 30 + A.flash * 40 + (b ? Math.sin(T * 14) * 6 : 0)); A.halo.material.opacity = .25 + A.energy * .4 + A.flash * .3; A.icon.position.y = Math.sin(T * 1.6 + A.pos.x) * 1.2;
    if (w && Math.random() < dt * .9) comet(CORE.position, A.pos, A.col, 1.1);
    const behind = camera.position.clone().sub(A.pos).setY(0).dot(A.pos.clone().setY(0)) < 0; A.el.classList.toggle('up', behind); place(A.el, A.g.position.clone().add(new V3(0, behind ? 22 : -26, 0)), 'flex');
    A.runs.children.forEach(m => { if (m.userData.pulse) m.material.color.set(W.outcome.running).multiplyScalar(.6 + Math.abs(Math.sin(T * 3)) * .4); }); });
  if ((declT -= dt) < 0) { declT = .25; W.declutter([{ el: coreLbl, pri: 100, nudge: true }, ...M.order.filter(k => AG[k]).map(k => ({ el: AG[k].el, pri: M.agents[k].st === 'working' ? 90 : 50 + W.facts(M.agents[k]).runs7, nudge: true })),
    ...Object.values(SHARDS).map(S => ({ el: S.el, pri: S.k === 'none' ? 40 : 20 })), ...DIALLBL.map(L => ({ el: L.el, pri: 5 }))]); }
  place(coreLbl, CORE.position.clone().add(new V3(0, -48, 0)));
  tfMeta.forEach((m, i) => { const fl = TEAMFLOW[m.team]; if (!fl) { TF.p[i * 3 + 1] = -9999; return; } m.u = (m.u + dt * m.sp) % 1; const a = (fl.lo + (fl.hi - fl.lo) * m.u) * Math.PI / 180;
    TF.p[i * 3] = Math.cos(a) * R; TF.p[i * 3 + 1] = fl.y + Math.sin(m.u * 40 + i) * 1.2; TF.p[i * 3 + 2] = Math.sin(a) * R; const k = .6 + .4 * Math.sin(m.u * Math.PI); TF.c[i * 3] = fl.col.r * k; TF.c[i * 3 + 1] = fl.col.g * k; TF.c[i * 3 + 2] = fl.col.b * k; });
  TF.g.attributes.position.needsUpdate = true; TF.g.attributes.color.needsUpdate = true;
  let ti = 0; for (let n = COMETS.length - 1; n >= 0; n--) { const Cm = COMETS[n]; Cm.t += dt / Cm.dur; const u = Math.min(1, Cm.t); const e = u < .5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2; Cm.head.position.copy(Cm.curve.getPoint(e));
    for (let j = 0; j < 24 && ti < 40 * 24; j++, ti++) { const p = Cm.curve.getPoint(Math.max(0, e - j * .012)); TRAIL.p[ti * 3] = p.x; TRAIL.p[ti * 3 + 1] = p.y; TRAIL.p[ti * 3 + 2] = p.z; const k = 1 - j / 24; TRAIL.c[ti * 3] = Cm.col.r * k; TRAIL.c[ti * 3 + 1] = Cm.col.g * k; TRAIL.c[ti * 3 + 2] = Cm.col.b * k; }
    if (Cm.t >= 1) { scene.remove(Cm.head); Cm.head.material.dispose(); COMETS.splice(n, 1); Cm.onArrive && Cm.onArrive(); } }
  for (; ti < 40 * 24; ti++) TRAIL.p[ti * 3 + 1] = -9999; TRAIL.g.attributes.position.needsUpdate = true; TRAIL.g.attributes.color.needsUpdate = true;
  for (let i = 0; i < 900; i++) { const m = bMeta[i]; if (m.life <= 0) { BP.p[i * 3 + 1] = -9999; continue; } m.life -= dt * .9; m.x += m.vx * dt; m.y += m.vy * dt; m.z += m.vz * dt; m.vy *= .985; BP.p[i * 3] = m.x; BP.p[i * 3 + 1] = m.y; BP.p[i * 3 + 2] = m.z; const k = Math.max(0, m.life); BP.c[i * 3] = m.c.r * k; BP.c[i * 3 + 1] = m.c.g * k; BP.c[i * 3 + 2] = m.c.b * k; }
  BP.g.attributes.position.needsUpdate = true; BP.g.attributes.color.needsUpdate = true;
  const hp = HZ.s.p; for (let i = 0; i < HZ.base.length; i++) { const [x, z] = HZ.base[i]; hp[i * 3 + 1] = -90 + Math.sin(x * .004 + T * .35) * 14 + Math.cos(z * .012 + T * .25) * 10; } HZ.s.g.attributes.position.needsUpdate = true;
  const hNow = U.localHours(); nowHand.rotation.y = -ang(hNow); const dow = U.localDate(Date.now()).getUTCDay();
  SLOTS.forEach(S => { const today = !S.s.days || S.s.days.includes(dow); const upcoming = today && S.s.h > hNow, due = upcoming && S.s.h - hNow < 1; S.tip.material.opacity = today ? (upcoming ? .95 : .3) : .12; S.stem.material.opacity = today ? (upcoming ? .8 : .25) : .1; S.tip.scale.setScalar(14 + (due ? Math.sin(T * 6) * 5 + 6 : 0)); });
  DIALLBL.forEach(L => { if (L.now) L.p.copy(onDial(hNow, DIAL_R + 46)).setY(FLOOR_Y); place(L.el, L.p); });
  Object.values(SHARDS).forEach(S => { S.ph += dt; S.m.position.y = S.base.y + Math.sin(S.ph * .8) * 4; S.o.rotation.y += dt * .6; S.o.rotation.x += dt * .3; S.h.material.opacity = S.k === 'none' ? .3 + Math.abs(Math.sin(S.ph * 2.4)) * .5 : .25;
    if (S.beam) S.beam.material.dashOffset = (S.beam.material.dashOffset || 0) - dt * 20; place(S.el, S.m.position.clone().add(new V3(0, 14, 0))); });
  renderer.render(scene, camera); }

window.Cockpit.registerTheme({
  id: 'holo', name: 'Hologram (3D)', voice: { rate: 1.03, pitch: .92 },
  colorOf: k => k === 'orchestrator' ? '#B794FF' : ({ blue: '#4C9BFF', red: '#FF6B7A', green: '#34D399' }[(M.agents[k] || {}).team] || '#A8AEC8'),
  init(ctx) { ({ Cockpit: C, M, U, on, stage, labels } = ctx); W = window.World; buildScene(); buildAgents(); wire(); pointer(); },
  frame
});
})();
