/* Blocks theme: a voxel island. The main agent is the beacon in the middle; each agent has its own build around it.
   Hand-offs are thrown blocks, incidents are glowing ore floating over the sea, and the sky follows the account's local time.
   Style only: no real game names, textures, characters or music. All textures are drawn here at 16x16. */
(function () {
'use strict';
let C, M, U, on, stage, labels;
const V3 = THREE.Vector3, S = 10, N = 15, RING = 8;
const LAYOUT = { triage: 116, investigation: 146, threat_intel: 176, detection: 206, recon: 318, pentest: 292, posture: 62, identity: 34, remediation: 6 };
const TEAMHEX = { blue: '#3C8DFF', red: '#E8484F', green: '#58C84A' }, AMBER = new THREE.Color('#FFB020'), REDC = new THREE.Color('#FF4040'), GREENC = new THREE.Color('#7CFF6B'), VIOLET = new THREE.Color('#B98CFF');

/* ---------- sound: sparse calm notes, pops, digs, chimes ---------- */
const AU = { ctx: null, on: true, next: 0,
  init() { if (this.ctx) return; try { const c = this.ctx = new (window.AudioContext || window.webkitAudioContext)(); this.master = c.createGain(); this.master.gain.value = 0; this.master.connect(c.destination);
    const d = c.createDelay(1); d.delayTime.value = .33; const fb = c.createGain(); fb.gain.value = .3; d.connect(fb); fb.connect(d); d.connect(this.master); this.out = c.createGain(); this.out.connect(this.master); this.out.connect(d);
    this.noise = c.createBuffer(1, c.sampleRate / 2, c.sampleRate); const n = this.noise.getChannelData(0); for (let i = 0; i < n.length; i++) n[i] = Math.random() * 2 - 1;
    this.master.gain.linearRampToValueAtTime(this.on ? .9 : 0, c.currentTime + 2); } catch (e) { this.ctx = null; } },
  set(on) { this.on = on; if (this.ctx) this.master.gain.linearRampToValueAtTime(on ? .9 : 0, this.ctx.currentTime + .4); },
  ok() { return this.ctx && this.on && !M.fastForward; },
  note(f, dur = 1.8, amp = .05, type = 'triangle', at = 0, f2) { if (!this.ok()) return; const c = this.ctx, t = c.currentTime + at, o = c.createOscillator(), g = c.createGain(); o.type = type; o.frequency.setValueAtTime(f, t); if (f2) o.frequency.exponentialRampToValueAtTime(f2, t + dur * .5);
    g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(amp, t + .01); g.gain.exponentialRampToValueAtTime(.0006, t + dur); o.connect(g); g.connect(this.out); o.start(t); o.stop(t + dur + .05); },
  dig() { if (!this.ok()) return; const n = performance.now(); if (n - (this._d || 0) < 140) return; this._d = n; const c = this.ctx, t = c.currentTime, s = c.createBufferSource(); s.buffer = this.noise; const f = c.createBiquadFilter(); f.type = 'bandpass'; f.frequency.value = U.rand(500, 1100); f.Q.value = 2;
    const g = c.createGain(); g.gain.setValueAtTime(.06, t); g.gain.exponentialRampToValueAtTime(.001, t + .09); s.connect(f); f.connect(g); g.connect(this.master); s.start(t); s.stop(t + .1); },
  ambient(dt) { if (!this.ok()) return; this.next -= dt; if (this.next > 0) return; this.next = U.rand(2.5, 6); const P = [261.6, 293.7, 329.6, 392, 440, 523.3, 587.3, 659.3]; const f = P[Math.floor(Math.random() * P.length)]; this.note(f, 2.6, .03); if (Math.random() < .4) this.note(f * 1.5, 2.2, .018, 'sine', .35); }
};

/* ---------- textures (drawn, 16x16, nearest filter) ---------- */
function tex(draw) { const c = document.createElement('canvas'); c.width = c.height = 16; const x = c.getContext('2d'); draw(x); const t = new THREE.CanvasTexture(c); t.magFilter = THREE.NearestFilter; t.minFilter = THREE.NearestFilter; t.generateMipmaps = false; return t; }
function noisy(x, base, spread, y0 = 0, y1 = 16) { const b = new THREE.Color(base); for (let i = 0; i < 16; i++) for (let j = y0; j < y1; j++) { const k = 1 + U.rand(-spread, spread); x.fillStyle = `rgb(${Math.min(255, b.r * 255 * k)|0},${Math.min(255, b.g * 255 * k)|0},${Math.min(255, b.b * 255 * k)|0})`; x.fillRect(i, j, 1, 1); } }
const T_ = {};
function textures() {
  T_.grassTop = tex(x => noisy(x, '#62A83A', .16)); T_.dirt = tex(x => noisy(x, '#8A6140', .16)); T_.stone = tex(x => noisy(x, '#868686', .14)); T_.sand = tex(x => noisy(x, '#DCD29C', .08));
  T_.grassSide = tex(x => { noisy(x, '#8A6140', .16); noisy(x, '#62A83A', .14, 0, 3); for (let i = 0; i < 16; i++) if (Math.random() < .5) { x.fillStyle = '#5A9A34'; x.fillRect(i, 3, 1, 1 + (Math.random() < .4)); } });
  T_.water = tex(x => noisy(x, '#3D70E0', .08)); T_.log = tex(x => { noisy(x, '#6E5233', .12); x.fillStyle = 'rgba(0,0,0,.18)'; for (let i = 1; i < 16; i += 4) x.fillRect(i, 0, 1, 16); });
  T_.leaves = tex(x => { noisy(x, '#3E8A2A', .25); x.fillStyle = 'rgba(10,40,10,.5)'; for (let k = 0; k < 18; k++) x.fillRect(Math.random() * 16 | 0, Math.random() * 16 | 0, 1, 1); });
  T_.iron = tex(x => { noisy(x, '#D8D8D8', .05); x.strokeStyle = '#9A9A9A'; x.strokeRect(.5, .5, 15, 15); }); T_.cloud = tex(x => { x.fillStyle = '#fff'; x.fillRect(0, 0, 16, 16); });
  T_.lamp = tex(x => { noisy(x, '#FFFFFF', .04); x.fillStyle = 'rgba(255,255,255,.0)'; x.strokeStyle = 'rgba(0,0,0,.25)'; x.strokeRect(1.5, 1.5, 13, 13); x.strokeRect(5.5, 5.5, 5, 5); });
}
const wool = hex => tex(x => { noisy(x, hex, .1); x.fillStyle = 'rgba(0,0,0,.08)'; for (let i = 0; i < 16; i += 2) x.fillRect(i, (i * 3) % 16, 1, 2); });
const ore = hex => tex(x => { noisy(x, '#7A7A7A', .12); x.fillStyle = hex; [[3, 3], [4, 3], [3, 4], [10, 5], [11, 5], [11, 6], [6, 10], [7, 10], [7, 11], [12, 12], [13, 12], [2, 13]].forEach(([a, b]) => x.fillRect(a, b, 1, 1)); });
const lam = t => new THREE.MeshLambertMaterial({ map: t });

/* ---------- scene ---------- */
let renderer, scene, camera, hemi, sun, sunS, moonS, STARS, CLOUDS = [], BEACON, beam, beamCore, bcLbl, tip, banner, PT, pMeta, pNext = 0;
const HOME = { px: 0, py: 190, pz: 250, tx: 0, ty: 10, tz: 0 }, rig = { px: 0, py: 700, pz: 900, tx: 0, ty: 0, tz: 0 };
let FIT = 1, drift = 0, userYaw = 0, T = 0; const R = (RING + 2) * S;
const AG = {}, ITEMS = [], ORES = {}; const core = { energy: .3, flash: 0, color: VIOLET.clone() };
const H = {};
function height(i, j) { const d = Math.hypot(i, j); if (d > 13.2) return 0; if (d < 2.6) return 3;
  for (const k in LAYOUT) { const a = LAYOUT[k] * Math.PI / 180, ai = Math.round(Math.cos(a) * RING), aj = Math.round(Math.sin(a) * RING); if (Math.abs(i - ai) <= 1 && Math.abs(j - aj) <= 1) return 3; }
  const n = 3 + Math.round(1.3 * Math.sin(i * .45) + 1.1 * Math.cos(j * .38) + .7 * Math.sin((i + j) * .23)); return d > 11.6 ? 1 : Math.max(2, Math.min(4, n)); }
function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  const L = M.layout || { right: 0, top: 76 }; const free = Math.max(360, innerWidth - L.right - 48); const halfW = Math.tan(camera.fov * Math.PI / 360) * camera.aspect;
  FIT = U.clamp(((R + 30) / ((free / innerWidth) * halfW)) / Math.hypot(HOME.py - HOME.ty, HOME.pz - HOME.tz), .8, 2.4); camera.setViewOffset(innerWidth, innerHeight, L.right / 2, -(L.top || 0) / 3, innerWidth, innerHeight); }
function camTo(c, dur = 2.2) { if (U.reduced) dur = .01; gsap.to(rig, { ...c, duration: dur, ease: 'power2.inOut', overwrite: 'auto' }); }
function instanced(geo, mat, list) { const m = new THREE.InstancedMesh(geo, mat, list.length); const o = new THREE.Object3D(); list.forEach((p, i) => { o.position.set(p[0] * S, p[1] * S + S / 2, p[2] * S); o.updateMatrix(); m.setMatrixAt(i, o.matrix); }); scene.add(m); return m; }

function buildScene() {
  const canvas = document.createElement('canvas'); stage.appendChild(canvas);
  renderer = new THREE.WebGLRenderer({ canvas, antialias: false }); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  scene = new THREE.Scene(); scene.background = new THREE.Color('#7FB0FF'); scene.fog = new THREE.Fog(0x7FB0FF, 380, 900); camera = new THREE.PerspectiveCamera(50, 1, .5, 4000);
  hemi = new THREE.HemisphereLight(0xffffff, 0x445566, .75); scene.add(hemi); sun = new THREE.DirectionalLight(0xffffff, .8); sun.position.set(200, 400, 150); scene.add(sun);
  textures(); const box = new THREE.BoxGeometry(S, S, S);
  const L = { grass: [], dirt: [], stone: [], sand: [], water: [], log: [], leaves: [] };
  for (let i = -N; i <= N; i++) for (let j = -N; j <= N; j++) { const h = height(i, j), d = Math.hypot(i, j); H[i + ',' + j] = h;
    if (h === 0) { L.water.push([i, 0, j]); continue; } for (let y = 0; y < h; y++) { const top = y === h - 1; (top ? (d > 11.6 ? L.sand : L.grass) : y >= h - 3 ? (d > 11.6 ? L.sand : L.dirt) : L.stone).push([i, y, j]); } }
  // a few trees, away from the builds and the beacon
  [[-11, 3], [11, 3], [-9, -6], [9, -6], [-11, -1], [11, -1]].forEach(([i, j]) => { const h = H[i + ',' + j]; if (!h || h < 2) return; for (let y = 0; y < 4; y++) L.log.push([i, h + y, j]); for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) for (let y = 3; y <= 4; y++) if (a || b || y === 4) L.leaves.push([i + a, h + y, j + b]); L.leaves.push([i, h + 5, j]); });
  instanced(box, [lam(T_.grassSide), lam(T_.grassSide), lam(T_.grassTop), lam(T_.dirt), lam(T_.grassSide), lam(T_.grassSide)], L.grass);
  instanced(box, lam(T_.dirt), L.dirt); instanced(box, lam(T_.stone), L.stone); instanced(box, lam(T_.sand), L.sand); instanced(box, lam(T_.log), L.log);
  instanced(box, new THREE.MeshLambertMaterial({ map: T_.leaves, transparent: true, opacity: .95 }), L.leaves);
  const wm = instanced(new THREE.BoxGeometry(S, S * .8, S), new THREE.MeshLambertMaterial({ map: T_.water, transparent: true, opacity: .78 }), L.water); wm.position.y = -S * .1;
  { const sea = new THREE.Mesh(new THREE.PlaneGeometry(4000, 4000), new THREE.MeshLambertMaterial({ color: 0x3466C8 })); sea.rotation.x = -Math.PI / 2; sea.position.y = S * .65; scene.add(sea); }
  // beacon
  BEACON = new THREE.Group(); scene.add(BEACON); const iron = lam(T_.iron), base = [];
  for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) base.push([a, 3, b]); instanced(box, iron, base);
  beamCore = new THREE.Mesh(box, new THREE.MeshBasicMaterial({ map: T_.lamp, color: VIOLET })); beamCore.position.set(0, 4 * S + S / 2, 0); BEACON.add(beamCore);
  beam = new THREE.Mesh(new THREE.BoxGeometry(S * .55, 900, S * .55), new THREE.MeshBasicMaterial({ color: VIOLET, transparent: true, opacity: .5, depthWrite: false, blending: THREE.AdditiveBlending })); beam.position.set(0, 5 * S + 450, 0); BEACON.add(beam);
  bcLbl = document.createElement('div'); bcLbl.className = 'bcLbl'; bcLbl.innerHTML = '<div class="nm">Main agent · beacon</div><div class="cap"></div><div class="ses"></div>'; labels.appendChild(bcLbl);
  // sky: sun, moon, stars, clouds
  const sq = (col, s) => { const m = new THREE.Sprite(new THREE.SpriteMaterial({ color: col, fog: false })); m.scale.set(s, s, 1); scene.add(m); return m; }; sunS = sq(0xFFF3A0, 70); moonS = sq(0xE6ECFF, 50);
  { const n = 500, p = new Float32Array(n * 3); for (let i = 0; i < n; i++) { const th = U.rand(0, 6.283), ph = U.rand(.15, 1.4), r = 1600; p[i * 3] = r * Math.cos(th) * Math.cos(ph); p[i * 3 + 1] = r * Math.sin(ph); p[i * 3 + 2] = r * Math.sin(th) * Math.cos(ph); }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); STARS = new THREE.Points(g, new THREE.PointsMaterial({ color: 0xffffff, size: 4, sizeAttenuation: false, transparent: true, opacity: 0, fog: false })); scene.add(STARS); }
  for (let k = 0; k < 9; k++) { const c = new THREE.Mesh(new THREE.BoxGeometry(U.rand(40, 110), 8, U.rand(30, 70)), new THREE.MeshLambertMaterial({ color: 0xffffff, transparent: true, opacity: .88, emissive: 0x666666 })); c.position.set(U.rand(-600, 600), U.rand(340, 400), U.rand(-700, -100)); scene.add(c); CLOUDS.push(c); }
  // square particles
  PT = { p: new Float32Array(1000 * 3), c: new Float32Array(1000 * 3) }; const pg = new THREE.BufferGeometry(); pg.setAttribute('position', new THREE.BufferAttribute(PT.p, 3)); pg.setAttribute('color', new THREE.BufferAttribute(PT.c, 3)); PT.g = pg;
  scene.add(new THREE.Points(pg, new THREE.PointsMaterial({ size: 2.6, vertexColors: true }))); pMeta = [...Array(1000)].map(() => ({ life: 0 }));
  tip = document.createElement('div'); tip.id = 'blocksTip'; document.body.appendChild(tip);
  banner = document.createElement('div'); banner.id = 'blocksBanner'; banner.innerHTML = '<div class="b1"></div><div class="b2"></div>'; document.body.appendChild(banner);
  addEventListener('resize', resize); resize();
}
function buildAgents() { const box = new THREE.BoxGeometry(S, S, S);
  M.order.forEach(k => { const a = M.agents[k]; if (LAYOUT[k] == null) return; const ang = LAYOUT[k] * Math.PI / 180, i = Math.round(Math.cos(ang) * RING), j = Math.round(Math.sin(ang) * RING), hex = TEAMHEX[a.team] || '#9A9A9A', col = new THREE.Color(hex);
    const g = new THREE.Group(); g.position.set(i * S, 3 * S, j * S); scene.add(g); const wm = lam(wool(hex));
    for (let x = -1; x <= 1; x++) for (let z = -1; z <= 1; z++) if (x || z) { const b = new THREE.Mesh(new THREE.BoxGeometry(S, S * .25, S), wm); b.position.set(x * S, S * .125, z * S); g.add(b); }
    const pil = []; for (let y = 0; y < 2; y++) { const b = new THREE.Mesh(box, wm); b.position.set(0, y * S + S / 2, 0); g.add(b); pil.push(b); }
    const lamp = new THREE.Mesh(box, new THREE.MeshBasicMaterial({ map: T_.lamp, color: col })); lamp.position.y = 2 * S + S / 2; g.add(lamp);
    const item = new THREE.Mesh(new THREE.BoxGeometry(4, 4, 4), new THREE.MeshBasicMaterial({ map: wool(hex) })); item.position.y = 4.3 * S; g.add(item);
    const el = document.createElement('div'); el.className = 'agl'; el.innerHTML = `<button class="nm" title="${U.esc(a.name)}">${U.esc(a.short)}</button><div class="hu">with ${U.esc(a.human || '')}</div><div class="st"></div><div class="cap"><span class="tx"></span><span class="ac"></span></div>`;
    labels.appendChild(el); el.querySelector('.nm').onclick = () => C.focus(k);
    AG[k] = { g, pos: g.position.clone(), top: g.position.clone().add(new V3(0, 3 * S, 0)), lamp, item, pil, col, hex, el, energy: 0, flash: 0, anger: 0 };
    if (!U.reduced) gsap.from(g.position, { y: g.position.y - 40, duration: .9, delay: .3 + Math.random() * .8, ease: 'back.out(1.4)' }); });
}
function syncOres() { const act = U.activeIncidents().slice(0, 12), keep = new Set(act.map(i => String(i.id)));
  Object.keys(ORES).forEach(id => { if (!keep.has(id)) { scene.remove(ORES[id].m); ORES[id].el.remove(); delete ORES[id]; } });
  act.forEach((inc, k) => { const sev = (inc.severity || '').toLowerCase(), hex = sev === 'high' ? '#FF3030' : sev === 'medium' ? '#FFA020' : '#FFE040'; let O = ORES[inc.id];
    if (!O) { const m = new THREE.Mesh(new THREE.BoxGeometry(sev === 'high' ? 12 : 9, sev === 'high' ? 12 : 9, sev === 'high' ? 12 : 9), new THREE.MeshBasicMaterial({ map: ore(hex) }));
      const a = (248 + k * (44 / Math.max(1, act.length - 1))) * Math.PI / 180, r = (19 + (k % 2) * 3) * S; m.position.set(Math.cos(a) * r, 46 + (k % 3) * 16, Math.sin(a) * r); scene.add(m);
      const el = document.createElement('div'); el.className = 'oreLbl'; el.textContent = '#' + inc.id; labels.appendChild(el); O = ORES[inc.id] = { m, el, ph: U.rand(0, 6), y: m.position.y, hex };
      if (!U.reduced) gsap.from(m.scale, { x: .01, y: .01, z: .01, duration: .8, delay: .5 + k * .08, ease: 'back.out(2)' }); }
    O.inc = inc; O.uncovered = !(inc.covered_by || []).length; O.el.classList.toggle('hunted', !O.uncovered); }); }

/* ---------- effects ---------- */
function throwItem(from, to, col, dur, onArrive) { if (M.fastForward || ITEMS.length > 18) { if (!M.fastForward && onArrive) onArrive(); return; }
  const m = new THREE.Mesh(new THREE.BoxGeometry(4, 4, 4), new THREE.MeshBasicMaterial({ color: col })); scene.add(m); ITEMS.push({ m, from: from.clone(), to: to.clone(), t: 0, dur: U.reduced ? .01 : dur, col, onArrive, tail: 0 }); }
function puff(p, col, n = 10, up = 26) { if (M.fastForward) return; for (let i = 0; i < n; i++) { const k = pNext = (pNext + 1) % 1000; Object.assign(pMeta[k], { life: 1, x: p.x + U.rand(-5, 5), y: p.y + U.rand(-2, 5), z: p.z + U.rand(-5, 5), vx: U.rand(-12, 12), vy: U.rand(8, up), vz: U.rand(-12, 12), c: col, dec: 1 }); } }
function typeInto(el, text) { clearInterval(el._ti); if (U.reduced || M.fastForward) { el.textContent = text; return; } let i = 0; el.textContent = ''; el._ti = setInterval(() => { i += 2; el.textContent = text.slice(0, i); if (i >= text.length) clearInterval(el._ti); }, 26); }
let bannerT; function showBanner(t1, t2, cls) { if (M.fastForward) return; clearTimeout(bannerT); banner.className = 'on ' + (cls || ''); banner.querySelector('.b1').textContent = t1; banner.querySelector('.b2').textContent = t2 || ''; bannerT = setTimeout(() => banner.className = '', 5000); }
const BEAM_TOP = () => new V3(0, 5 * S, 0);

/* ---------- engine events ---------- */
function wire() {
  on('state', () => syncOres());
  on('enter', () => { AU.init(); camTo(HOME, U.reduced ? .01 : 4.5); core.flash = 1; AU.note(392, 2, .05); AU.note(523.3, 2, .04, 'triangle', .25); });
  on('settings', s => AU.set(s.sound)); on('layout', () => resize());
  on('mission_start', p => { core.flash = 1; core.energy = 1; core.color = VIOLET.clone(); puff(BEAM_TOP(), VIOLET, 40, 50); bcLbl.querySelector('.ses').textContent = (p.title || '').slice(0, 90); bcLbl.querySelector('.cap').textContent = '';
    showBanner(p.playbook || 'New mission', (p.title || '').slice(0, 80), 'start'); [392, 523.3, 659.3].forEach((f, i) => AU.note(f, 1.5, .04, 'triangle', i * .12)); });
  on('reset', () => M.order.forEach(k => { const A = AG[k]; if (A) { A.el.querySelector('.tx').textContent = ''; A.el.querySelector('.ac').textContent = ''; } }));
  on('agent_state', ({ agent, st }) => { const A = AG[agent]; if (!A) return; A.el.classList.toggle('working', st === 'working'); A.el.classList.toggle('blocked', st === 'blocked'); const s = A.el.querySelector('.st'); s.textContent = st === 'idle' ? '' : st === 'done' ? 'report in' : st;
    s.style.color = st === 'working' ? A.hex : st === 'blocked' ? '#FFB020' : st === 'done' ? '#7CFF6B' : ''; if (st === 'working') A.flash = 1; });
  on('core', p => { if (p.energy != null) core.energy = p.energy; if (p.pulse) core.flash = Math.max(core.flash, p.pulse); });
  on('handoff', p => { const A = AG[p.to]; if (!A) return; throwItem(BEAM_TOP(), A.top, A.col, 1.2, () => { A.flash = 1; puff(A.top, A.col, 22); AU.note(600, .25, .06, 'sine', 0, 1200); }); });
  on('step', p => { if (p.agent === 'orchestrator') typeInto(bcLbl.querySelector('.cap'), p.text); else if (AG[p.agent]) { typeInto(AG[p.agent].el.querySelector('.tx'), p.text); AG[p.agent].flash = .8; } });
  on('activity', p => { const A = AG[p.agent]; if (!A) return; A.el.querySelector('.ac').textContent = p.label + ' · ' + p.count + ' tool calls'; puff(A.top, A.col, p.cat === 'hunting' ? 8 : 4, 18); A.flash = Math.max(A.flash, .5); AU.dig(); });
  on('blocked', p => { const A = AG[p.agent]; if (!A) return; if (p.hard) { A.anger = 3; A.flash = 1; puff(A.top, REDC, 26, 34); AU.note(180, .4, .07, 'square', 0, 90); } else { A.flash = Math.max(A.flash, .6); puff(A.top, AMBER, 6); } });
  on('needs_input', () => { AU.note(880, .3, .05, 'square'); AU.note(880, .3, .05, 'square', .35); });
  on('agent_done', p => { const A = AG[p.agent]; if (!A) return; A.flash = 1; puff(A.top, GREENC, 24); for (let i = 0; i < 4; i++) setTimeout(() => throwItem(A.top, BEAM_TOP(), GREENC, 1, i ? null : () => { core.flash = .8; AU.note(1046.5, .5, .04, 'sine'); AU.note(1318.5, .6, .035, 'sine', .08); }), i * 90); });
  on('mission_done', v => { core.color = v.health === 'clean' ? GREENC.clone() : v.health === 'issues' ? AMBER.clone() : REDC.clone(); core.flash = 1; core.energy = .35;
    showBanner(v.health === 'clean' ? 'Mission complete' : v.health === 'issues' ? 'Mission complete: results to review' : 'Mission did not complete', U.headline(v.headline || '').slice(0, 110), v.health === 'clean' ? 'good' : v.health === 'issues' ? 'warn' : 'bad');
    (v.health === 'clean' ? [523.3, 659.3, 784, 1046.5] : [440, 523.3, 622.3, 740]).forEach((f, i) => AU.note(f, 1.6, .045, 'triangle', i * .14)); });
  on('mode', ({ mode }) => { if (mode === 'live') { core.color = VIOLET.clone(); bcLbl.querySelector('.ses').textContent = ''; bcLbl.querySelector('.cap').textContent = ''; } });
  on('focus', ({ agent }) => { const A = AG[agent]; if (!A) return; const out = A.pos.clone().setY(0).normalize(); camTo({ px: A.pos.x + out.x * 90, py: 110, pz: A.pos.z + out.z * 90 + 70, tx: A.pos.x, ty: A.pos.y + 12, tz: A.pos.z }, 1.8); M.order.forEach(x => AG[x] && AG[x].el.classList.toggle('dim', x !== agent)); AU.note(1500, .12, .04, 'sine'); });
  on('home', () => { M.order.forEach(k => AG[k] && AG[k].el.classList.remove('dim')); camTo(HOME, 1.8); });
}

/* ---------- pointer ---------- */
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2(-9, -9); let drag = null;
function hits() { if (!camera) return null; ray.setFromCamera(mouse, camera); return ray.intersectObjects([...Object.values(ORES).map(o => o.m), ...Object.values(AG).flatMap(a => [a.lamp, ...a.pil])], false)[0]; }
function pointer() {
  stage.addEventListener('pointerdown', e => { drag = { x: e.clientX, yaw: userYaw, moved: false }; });
  addEventListener('pointerup', () => { if (drag && !drag.moved) { const h = hits(); const O = h && Object.values(ORES).find(o => o.m === h.object); const k = h && Object.keys(AG).find(x => AG[x].lamp === h.object || AG[x].pil.includes(h.object)); if (O) C.openIncident(O.inc.id); else if (k) C.focus(k); } drag = null; });
  addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth * 2 - 1; mouse.y = -(e.clientY / innerHeight) * 2 + 1; if (drag) { const dx = e.clientX - drag.x; if (Math.abs(dx) > 4) drag.moved = true; userYaw = drag.yaw + dx * .004; }
    const h = hits(); const O = h && Object.values(ORES).find(o => o.m === h.object); stage.style.cursor = h ? 'pointer' : ''; if (!O) { tip.style.display = 'none'; return; }
    tip.innerHTML = `<b>#${U.esc(O.inc.id)} · ${U.esc(O.inc.severity)}</b><br>${U.esc(O.inc.title)}<br><span>${O.uncovered ? 'No agent on it yet' : 'An agent is on it'}</span>`; tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 14) + 'px'; });
}

/* ---------- sky by local time ---------- */
const SKY = [[0, '#0B1030'], [5, '#141A44'], [6.3, '#F2A36B'], [8, '#7FB0FF'], [16.5, '#7FB0FF'], [18.2, '#F08A5D'], [19.5, '#1A1F4E'], [24, '#0B1030']];
const skyC = new THREE.Color(), cA = new THREE.Color(), cB = new THREE.Color();
function sky(h) { let i = 0; while (i < SKY.length - 2 && h >= SKY[i + 1][0]) i++; const [h0, a] = SKY[i], [h1, b] = SKY[i + 1]; skyC.copy(cA.set(a)).lerp(cB.set(b), (h - h0) / (h1 - h0)); scene.background.copy(skyC); scene.fog.color.copy(skyC);
  const day = U.clamp(Math.sin((h - 6) / 12 * Math.PI) * 1.6, 0, 1); hemi.intensity = .35 + day * .5; sun.intensity = .15 + day * .75; STARS.material.opacity = 1 - U.clamp(day * 3, 0, 1);
  const a1 = (h - 6) / 12 * Math.PI; sunS.position.set(Math.cos(a1) * -900 + camera.position.x * .2, Math.sin(a1) * 600, -800); moonS.position.set(Math.cos(a1) * 900, -Math.sin(a1) * 600, -800); sunS.visible = sunS.position.y > -40; moonS.visible = moonS.position.y > -40; }

/* ---------- frame ---------- */
const proj = new V3();
function place(el, p, disp = 'block') { proj.copy(p).project(camera); el.style.left = ((proj.x * .5 + .5) * innerWidth) + 'px'; el.style.top = ((-proj.y * .5 + .5) * innerHeight) + 'px'; el.style.display = proj.z < 1 ? disp : 'none'; }
function frame(dt) { T += dt; AU.ambient(dt);
  drift += dt * (U.reduced ? 0 : .03); const yaw = Math.sin(drift) * .2 + userYaw, f = M.focused ? 1 : FIT; const ox = rig.px - rig.tx, oz = rig.pz - rig.tz, oy = rig.py - rig.ty, cy = Math.cos(yaw), sy = Math.sin(yaw);
  camera.position.set(rig.tx + (ox * cy - oz * sy) * f, rig.ty + oy * f, rig.tz + (ox * sy + oz * cy) * f); camera.lookAt(rig.tx, rig.ty, rig.tz);
  sky(U.localHours()); CLOUDS.forEach(c => { c.position.x += dt * (U.reduced ? 0 : 6); if (c.position.x > 700) c.position.x = -700; });
  core.flash = Math.max(0, core.flash - dt * .9); const en = core.energy + core.flash * .8; beam.material.color.lerp(core.color, dt * 2); beamCore.material.color.lerp(core.color, dt * 2); beam.material.opacity = .25 + en * .45; beam.scale.x = beam.scale.z = 1 + en * .8 + Math.sin(T * 3) * .05;
  M.order.forEach(k => { const A = AG[k]; if (!A) return; const st = M.agents[k].st, w = st === 'working', b = st === 'blocked'; A.flash = Math.max(0, A.flash - dt * 1.2); A.anger = Math.max(0, A.anger - dt); A.energy = U.lerp(A.energy, w ? 1 : b ? .7 : st === 'done' ? .4 : 0, dt * 2.5);
    const blink = Math.floor(T * 6) % 2; A.lamp.material.color.copy(A.anger > 0 && blink ? REDC : b ? AMBER : st === 'done' ? GREENC : A.col).multiplyScalar(.45 + A.energy * .55 + A.flash * .3);
    A.item.rotation.y += dt * (.8 + A.energy * 4); A.item.position.y = 4.3 * S + Math.sin(T * 2 + A.pos.x) * 2 + A.energy * 4; if (w && Math.random() < dt * 3) puff(A.top, A.col, 1, 14);
    const up = A.pos.z < -30; A.el.classList.toggle('up', up); place(A.el, A.pos.clone().add(new V3(0, up ? 5.4 * S : -4, 0)), 'flex'); });
  place(bcLbl, new V3(0, 2 * S, 0));
  for (let n = ITEMS.length - 1; n >= 0; n--) { const I = ITEMS[n]; I.t += dt / I.dur; const u = Math.min(1, I.t); I.m.position.lerpVectors(I.from, I.to, u); I.m.position.y += Math.sin(u * Math.PI) * 50; I.m.rotation.x += dt * 6; I.m.rotation.y += dt * 5;
    I.tail += dt; if (I.tail > .03) { I.tail = 0; const k = pNext = (pNext + 1) % 1000; Object.assign(pMeta[k], { life: .6, x: I.m.position.x, y: I.m.position.y, z: I.m.position.z, vx: 0, vy: -4, vz: 0, c: I.col, dec: 1.6 }); }
    if (u >= 1) { scene.remove(I.m); ITEMS.splice(n, 1); I.onArrive && I.onArrive(); } }
  for (let i = 0; i < 1000; i++) { const m = pMeta[i]; if (m.life <= 0) { PT.p[i * 3 + 1] = -9999; continue; } m.life -= dt * m.dec; m.x += m.vx * dt; m.y += m.vy * dt; m.z += m.vz * dt; m.vy -= dt * 30; const k = Math.max(0, m.life);
    PT.p[i * 3] = m.x; PT.p[i * 3 + 1] = m.y; PT.p[i * 3 + 2] = m.z; PT.c[i * 3] = m.c.r * k; PT.c[i * 3 + 1] = m.c.g * k; PT.c[i * 3 + 2] = m.c.b * k; }
  PT.g.attributes.position.needsUpdate = true; PT.g.attributes.color.needsUpdate = true;
  Object.values(ORES).forEach(O => { O.ph += dt; O.m.position.y = O.y + Math.sin(O.ph) * 4; O.m.rotation.y += dt * .7; O.m.rotation.x = Math.sin(O.ph * .5) * .3; const s = O.uncovered ? 1 + Math.abs(Math.sin(O.ph * 3)) * .15 : 1; O.m.scale.setScalar(s); place(O.el, O.m.position.clone().add(new V3(0, 12, 0))); });
  renderer.render(scene, camera); }

window.Cockpit.registerTheme({
  id: 'blocks', name: 'Blocks (3D voxel)', voice: { rate: 1.02, pitch: 1.05 },
  colorOf: k => k === 'orchestrator' ? '#B98CFF' : (TEAMHEX[(M.agents[k] || {}).team] || '#9A9A9A'),
  init(ctx) { ({ Cockpit: C, M, U, on, stage, labels } = ctx); buildScene(); buildAgents(); wire(); pointer(); },
  frame
});
})();
