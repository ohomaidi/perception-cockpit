/* Blocks: a voxel island where every block is a fact.
   - Three biomes are the three agent teams: plains for Response, desert for Offensive testing, forest for Hardening.
   - Each agent has a column of blocks, one per recent run, newest on top, coloured by how it ended
     (green completed, amber results to review, red didn't complete, blue running). A tall red column is an agent that keeps failing.
   - Chests beside a column are that agent's open steps. A spinning cube above it means it is working right now.
   - The beacon in the middle is the main agent. Its beam colour is the overall status: green fine, amber an incident has no agent,
     red a person is needed. The beam is bright while any agent runs.
   - Incidents float over the sea as a 7-day clock (newest on the right, a week old on the left). Block size is severity,
     colour is where the agents are on it, and a trail of blocks links it to the Investigation column while an agent works on it.
   - The sky follows the account's local time.
   Free camera: drag to orbit, right-drag or two fingers to pan, scroll or pinch to zoom, double-click to recentre.
   Style only: no real game names, textures, characters or music. All textures are drawn here at 16x16. */
(function () {
'use strict';
let C, M, U, on, stage, labels, W, cam;
const V3 = THREE.Vector3, S = 10, N = 15, RING = 8;
const ANG = { triage: 200, investigation: 228, threat_intel: 256, detection: 284, recon: 330, pentest: 4, posture: 62, identity: 100, remediation: 138 };
const BIOME = { blue: [186, 298], red: [314, 378], green: [46, 154] };
const TEAMHEX = { blue: '#3C8DFF', red: '#E8484F', green: '#58C84A' }, VIOLET = new THREE.Color('#B98CFF');
const col = h => new THREE.Color(h);

/* ---------- sound ---------- */
const AU = { ctx: null, on: true, next: 0,
  init() { return; /* the Live view is silent */ if (this.ctx) return; try { const c = this.ctx = new (window.AudioContext || window.webkitAudioContext)(); this.master = c.createGain(); this.master.gain.value = 0; this.master.connect(c.destination);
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
function noisy(x, base, spread, y0 = 0, y1 = 16) { const b = new THREE.Color(base); for (let i = 0; i < 16; i++) for (let j = y0; j < y1; j++) { const k = 1 + U.rand(-spread, spread); x.fillStyle = `rgb(${Math.min(255, b.r * 255 * k) | 0},${Math.min(255, b.g * 255 * k) | 0},${Math.min(255, b.b * 255 * k) | 0})`; x.fillRect(i, j, 1, 1); } }
const T_ = {};
function textures() {
  const grassSide = top => tex(x => { noisy(x, '#8A6140', .16); noisy(x, top, .14, 0, 3); for (let i = 0; i < 16; i++) if (Math.random() < .5) { x.fillStyle = top; x.fillRect(i, 3, 1, 1 + (Math.random() < .4)); } });
  T_.plainsTop = tex(x => noisy(x, '#6DB540', .16)); T_.plainsSide = grassSide('#6DB540'); T_.forestTop = tex(x => noisy(x, '#3F8A2E', .18)); T_.forestSide = grassSide('#3F8A2E');
  T_.dirt = tex(x => noisy(x, '#8A6140', .16)); T_.stone = tex(x => noisy(x, '#868686', .14)); T_.sand = tex(x => noisy(x, '#DCD29C', .08)); T_.redsand = tex(x => noisy(x, '#C9824E', .1));
  T_.water = tex(x => noisy(x, '#3D70E0', .08)); T_.log = tex(x => { noisy(x, '#6E5233', .12); x.fillStyle = 'rgba(0,0,0,.18)'; for (let i = 1; i < 16; i += 4) x.fillRect(i, 0, 1, 16); });
  T_.leaves = tex(x => { noisy(x, '#2F7A22', .25); x.fillStyle = 'rgba(10,40,10,.5)'; for (let k = 0; k < 18; k++) x.fillRect(Math.random() * 16 | 0, Math.random() * 16 | 0, 1, 1); });
  T_.cactus = tex(x => { noisy(x, '#4E9A3A', .12); x.fillStyle = 'rgba(0,0,0,.25)'; for (let j = 1; j < 16; j += 3) x.fillRect(7, j, 2, 1); });
  T_.iron = tex(x => { noisy(x, '#D8D8D8', .05); x.strokeStyle = '#9A9A9A'; x.strokeRect(.5, .5, 15, 15); });
  T_.lamp = tex(x => { noisy(x, '#FFFFFF', .04); x.strokeStyle = 'rgba(0,0,0,.28)'; x.strokeRect(1.5, 1.5, 13, 13); x.strokeRect(5.5, 5.5, 5, 5); });
  T_.chest = tex(x => { noisy(x, '#A0702E', .1); x.fillStyle = '#5A3A12'; x.fillRect(0, 6, 16, 1); x.fillStyle = '#E8E0C0'; x.fillRect(7, 5, 2, 3); x.strokeStyle = '#4A2E0E'; x.strokeRect(.5, .5, 15, 15); });
}
const ore = hex => tex(x => { noisy(x, '#7A7A7A', .12); x.fillStyle = hex; [[3, 3], [4, 3], [3, 4], [10, 5], [11, 5], [11, 6], [6, 10], [7, 10], [7, 11], [12, 12], [13, 12], [2, 13], [8, 2], [9, 7]].forEach(([a, b]) => x.fillRect(a, b, 1, 1)); });
const lam = t => new THREE.MeshLambertMaterial({ map: t });

/* ---------- scene ---------- */
let renderer, scene, camera, hemi, sun, sunS, moonS, STARS, CLOUDS = [], beam, beamCore, bcLbl, tip, banner, PT, pMeta, pNext = 0, BOX;
const AG = {}, ITEMS = [], ORES = {}, PICK = [], SCRL = [];
const domLbl = (cls, text, color) => { const e = document.createElement('div'); e.className = cls; e.textContent = text; e.style.color = color; labels.appendChild(e); return e; };
const core = { flash: 0, color: VIOLET.clone(), running: 0 }, H = {};
const angDeg = (i, j) => (Math.atan2(j, i) * 180 / Math.PI + 360) % 360;
function biomeOf(i, j) { const a = angDeg(i, j); for (const [t, [a0, a1]] of Object.entries(BIOME)) if ((a >= a0 && a <= a1) || (a + 360 >= a0 && a + 360 <= a1)) return t; return null; }
function spot(k) { const a = ANG[k] * Math.PI / 180; return [Math.round(Math.cos(a) * RING), Math.round(Math.sin(a) * RING)]; }
function height(i, j) { const d = Math.hypot(i, j); if (d > 13.2) return 0; if (d < 2.6) return 3;
  for (const k in ANG) { const [ai, aj] = spot(k); if (Math.abs(i - ai) <= 1 && Math.abs(j - aj) <= 1) return 3; }
  const n = 3 + Math.round(1.1 * Math.sin(i * .45) + .9 * Math.cos(j * .38)); return d > 11.6 ? 1 : Math.max(2, Math.min(4, n)); }
function resize() { renderer.setSize(innerWidth, innerHeight, false); camera.aspect = innerWidth / innerHeight; camera.updateProjectionMatrix();
  const L = M.layout || { right: 0, top: 76 }; const free = Math.max(360, innerWidth - L.right - 48); if (cam) cam.fit = U.clamp(innerWidth / free, .9, 2.2);
  camera.setViewOffset(innerWidth, innerHeight, L.right / 2, -(L.top || 0) / 3, innerWidth, innerHeight); }
function instanced(geo, mat, list) { if (!list.length) return null; const m = new THREE.InstancedMesh(geo, mat, list.length); const o = new THREE.Object3D(); list.forEach((p, i) => { o.position.set(p[0] * S, p[1] * S + S / 2, p[2] * S); o.updateMatrix(); m.setMatrixAt(i, o.matrix); }); scene.add(m); return m; }
function sign(text, color) { const c = document.createElement('canvas'); c.width = 512; c.height = 96; const x = c.getContext('2d'); x.fillStyle = 'rgba(0,0,0,.45)'; x.fillRect(0, 0, 512, 96); x.font = 'bold 50px Menlo, monospace'; x.fillStyle = color; x.textAlign = 'center'; x.textBaseline = 'middle'; x.fillText(text, 256, 50);
  const t = new THREE.CanvasTexture(c); t.magFilter = THREE.NearestFilter; const m = new THREE.Sprite(new THREE.SpriteMaterial({ map: t, depthWrite: false })); m.scale.set(64, 12, 1); return m; }

function buildScene() {
  const canvas = document.createElement('canvas'); stage.appendChild(canvas);
  renderer = new THREE.WebGLRenderer({ canvas, antialias: false }); renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
  scene = new THREE.Scene(); scene.background = new THREE.Color('#7FB0FF'); scene.fog = new THREE.Fog(0x7FB0FF, 500, 1200); camera = new THREE.PerspectiveCamera(50, 1, .5, 4000);
  hemi = new THREE.HemisphereLight(0xffffff, 0x445566, .75); scene.add(hemi); sun = new THREE.DirectionalLight(0xffffff, .8); sun.position.set(200, 400, 150); scene.add(sun);
  textures(); BOX = new THREE.BoxGeometry(S, S, S);
  const L = { plains: [], forest: [], dirt: [], stone: [], sand: [], redsand: [], water: [], log: [], leaves: [], cactus: [] };
  for (let i = -N; i <= N; i++) for (let j = -N; j <= N; j++) { const h = height(i, j), d = Math.hypot(i, j), b = biomeOf(i, j); H[i + ',' + j] = h;
    if (h === 0) { L.water.push([i, 0, j]); continue; } const top = d > 11.6 ? 'sand' : b === 'red' ? 'redsand' : b === 'green' ? 'forest' : 'plains';
    for (let y = 0; y < h; y++) (y === h - 1 ? L[top] : y >= h - 3 ? (top === 'sand' || top === 'redsand' ? L[top] : L.dirt) : L.stone).push([i, y, j]); }
  // biome markers: trees only in the forest, cacti only in the desert
  for (let i = -12; i <= 12; i += 3) for (let j = -12; j <= 12; j += 3) { const d = Math.hypot(i, j), b = biomeOf(i, j), h = H[i + ',' + j]; if (d < 9.8 || d > 11.4 || !h) continue;
    if (b === 'green') { for (let y = 0; y < 3; y++) L.log.push([i, h + y, j]); for (let a = -1; a <= 1; a++) for (let c = -1; c <= 1; c++) L.leaves.push([i + a, h + 3, j + c]); L.leaves.push([i, h + 4, j]); }
    if (b === 'red') for (let y = 0; y < 2; y++) L.cactus.push([i, h + y, j]); }
  instanced(BOX, [lam(T_.plainsSide), lam(T_.plainsSide), lam(T_.plainsTop), lam(T_.dirt), lam(T_.plainsSide), lam(T_.plainsSide)], L.plains);
  instanced(BOX, [lam(T_.forestSide), lam(T_.forestSide), lam(T_.forestTop), lam(T_.dirt), lam(T_.forestSide), lam(T_.forestSide)], L.forest);
  instanced(BOX, lam(T_.dirt), L.dirt); instanced(BOX, lam(T_.stone), L.stone); instanced(BOX, lam(T_.sand), L.sand); instanced(BOX, lam(T_.redsand), L.redsand); instanced(BOX, lam(T_.log), L.log); instanced(BOX, lam(T_.cactus), L.cactus);
  instanced(BOX, new THREE.MeshLambertMaterial({ map: T_.leaves, transparent: true, opacity: .95 }), L.leaves);
  const wm = instanced(new THREE.BoxGeometry(S, S * .8, S), new THREE.MeshLambertMaterial({ map: T_.water, transparent: true, opacity: .78 }), L.water); if (wm) wm.position.y = -S * .1;
  { const sea = new THREE.Mesh(new THREE.PlaneGeometry(4000, 4000), new THREE.MeshLambertMaterial({ color: 0x3466C8 })); sea.rotation.x = -Math.PI / 2; sea.position.y = S * .65; scene.add(sea); }
  Object.entries(BIOME).forEach(([t, [a0, a1]]) => { const m = (a0 + a1) / 2 * Math.PI / 180; SCRL.push({ el: domLbl('bioLbl', W.TEAM[t], TEAMHEX[t]), p: new V3(Math.cos(m) * 12.6 * S, 1.5 * S, Math.sin(m) * 12.6 * S) }); });
  SCRL.push({ el: domLbl('bioLbl clk', 'Incidents · last 7 days', '#FFE066'), p: new V3(0, 1 * S, -16.5 * S) });
  [[0, 'now'], [72, '3 days'], [168, '7 days']].forEach(([h, t]) => { const a = (-20 - Math.min(1, h / 168) * 140) * Math.PI / 180; SCRL.push({ el: domLbl('bioLbl clk', t, '#FFE066'), p: new V3(Math.cos(a) * 17 * S, 1 * S, Math.sin(a) * 17 * S) }); });
  const base = []; for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) base.push([a, 3, b]); instanced(BOX, lam(T_.iron), base);
  beamCore = new THREE.Mesh(BOX, new THREE.MeshBasicMaterial({ map: T_.lamp, color: VIOLET })); beamCore.position.set(0, 4 * S + S / 2, 0); scene.add(beamCore); PICK.push({ obj: beamCore, kind: 'hq' });
  beam = new THREE.Mesh(new THREE.BoxGeometry(S * .55, 900, S * .55), new THREE.MeshBasicMaterial({ color: VIOLET, transparent: true, opacity: .5, depthWrite: false, blending: THREE.AdditiveBlending })); beam.position.set(0, 5 * S + 450, 0); scene.add(beam);
  bcLbl = document.createElement('div'); bcLbl.className = 'bcLbl'; bcLbl.innerHTML = '<div class="nm">Main agent · beacon</div><div class="sum"></div><div class="cap"></div><div class="ses"></div>'; labels.appendChild(bcLbl);
  const sq = (c, s) => { const m = new THREE.Sprite(new THREE.SpriteMaterial({ color: c, fog: false })); m.scale.set(s, s, 1); scene.add(m); return m; }; sunS = sq(0xFFF3A0, 70); moonS = sq(0xE6ECFF, 50);
  { const n = 500, p = new Float32Array(n * 3); for (let i = 0; i < n; i++) { const th = U.rand(0, 6.283), ph = U.rand(.15, 1.4), r = 1600; p[i * 3] = r * Math.cos(th) * Math.cos(ph); p[i * 3 + 1] = r * Math.sin(ph); p[i * 3 + 2] = r * Math.sin(th) * Math.cos(ph); }
    const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3)); STARS = new THREE.Points(g, new THREE.PointsMaterial({ color: 0xffffff, size: 4, sizeAttenuation: false, transparent: true, opacity: 0, fog: false })); scene.add(STARS); }
  for (let k = 0; k < 9; k++) { const c = new THREE.Mesh(new THREE.BoxGeometry(U.rand(40, 110), 8, U.rand(30, 70)), new THREE.MeshLambertMaterial({ color: 0xffffff, transparent: true, opacity: .88, emissive: 0x666666 })); c.position.set(U.rand(-600, 600), U.rand(340, 400), U.rand(-700, -100)); scene.add(c); CLOUDS.push(c); }
  PT = { p: new Float32Array(1000 * 3), c: new Float32Array(1000 * 3) }; const pg = new THREE.BufferGeometry(); pg.setAttribute('position', new THREE.BufferAttribute(PT.p, 3)); pg.setAttribute('color', new THREE.BufferAttribute(PT.c, 3)); PT.g = pg;
  scene.add(new THREE.Points(pg, new THREE.PointsMaterial({ size: 2.6, vertexColors: true }))); pMeta = [...Array(1000)].map(() => ({ life: 0 }));
  tip = document.createElement('div'); tip.id = 'blocksTip'; document.body.appendChild(tip);
  banner = document.createElement('div'); banner.id = 'blocksBanner'; banner.innerHTML = '<div class="b1"></div><div class="b2"></div>'; document.body.appendChild(banner);
  cam = W.OrbitCam(camera, renderer.domElement, { target: [0, 25, -20], dist: 330, yaw: 0, pitch: .72, min: 40, max: 1000 });
  addEventListener('resize', resize); resize();
}
function buildAgents() {
  M.order.forEach(k => { const a = M.agents[k]; if (ANG[k] == null) return; const [i, j] = spot(k), hex = TEAMHEX[a.team] || '#9A9A9A', c = col(hex);
    const g = new THREE.Group(); g.position.set(i * S, 3 * S, j * S); scene.add(g);
    const plate = new THREE.Mesh(new THREE.BoxGeometry(S * 3, S * .25, S * 3), new THREE.MeshLambertMaterial({ color: c })); plate.position.y = S * .125; g.add(plate); PICK.push({ obj: plate, kind: 'agent', k });
    const runs = new THREE.Group(); runs.position.y = S * .25; g.add(runs); const chests = new THREE.Group(); g.add(chests);
    const item = new THREE.Mesh(new THREE.BoxGeometry(4, 4, 4), new THREE.MeshBasicMaterial({ color: c })); item.visible = false; g.add(item);
    const el = document.createElement('div'); el.className = 'agl'; el.innerHTML = `<button class="nm" title="${U.esc(a.name)}">${U.esc(a.short)}</button><div class="facts"></div><div class="hu">with ${U.esc(a.human || '')}</div><div class="st"></div><div class="cap"><span class="tx"></span><span class="ac"></span></div>`;
    labels.appendChild(el); el.querySelector('.nm').onclick = () => C.focus(k);
    AG[k] = { g, pos: g.position.clone(), runs, chests, item, col: c, hex, el, flash: 0, anger: 0, sig: '', top: g.position.clone().add(new V3(0, S, 0)), h: 0 }; });
  syncAgents();
}
// one block per recent run (newest on top, coloured by outcome); one chest per four open steps
function syncAgents() { M.order.forEach(k => { const A = AG[k]; if (!A) return; const f = W.facts(M.agents[k]), nx = W.nextRun(M.agents[k], U);
    A.el.querySelector('.facts').textContent = `${f.runs7} run${f.runs7 === 1 ? '' : 's'} this week · ${f.open} open step${f.open === 1 ? '' : 's'}${nx ? ' · next ' + nx : ''}`;
    const sig = f.hist.map(x => x.h + x.session).join() + '|' + f.open; if (sig === A.sig) return; A.sig = sig;
    A.runs.clear(); for (let i = PICK.length - 1; i >= 0; i--) if ((PICK[i].kind === 'run' || PICK[i].kind === 'chest') && PICK[i].k === k) PICK.splice(i, 1);
    const hist = f.hist.slice().reverse();
    hist.forEach((r, i) => { const m = new THREE.Mesh(BOX, new THREE.MeshBasicMaterial({ map: T_.lamp, color: col(W.outcome[r.h] || W.outcome.clean) })); m.scale.setScalar(.9); m.position.y = i * S * .9 + S * .45;
      m.userData.pulse = r.h === 'running'; A.runs.add(m); PICK.push({ obj: m, kind: 'run', k, run: r, idx: hist.length - i }); });
    A.h = S * .25 + hist.length * S * .9; A.top = A.pos.clone().add(new V3(0, A.h, 0));
    A.chests.clear(); const nC = Math.min(8, Math.ceil(f.open / 4)), ring = [[-1, -1], [0, -1], [1, -1], [1, 0], [1, 1], [0, 1], [-1, 1], [-1, 0]];
    for (let i = 0; i < nC; i++) { const ch = new THREE.Mesh(new THREE.BoxGeometry(S * .6, S * .5, S * .6), lam(T_.chest)); ch.position.set(ring[i][0] * S * 1.05, S * .5, ring[i][1] * S * 1.05); A.chests.add(ch); PICK.push({ obj: ch, kind: 'chest', k }); } }); }
function syncOres() { const act = U.shownIncidents().slice(0, 24), keep = new Set(act.map(i => String(i.id)));
  Object.keys(ORES).forEach(id => { if (!keep.has(id)) { scene.remove(ORES[id].m); ORES[id].el.remove(); for (let i = PICK.length - 1; i >= 0; i--) if (PICK[i].id === id) PICK.splice(i, 1); delete ORES[id]; } });
  W.layoutIncidents(act).forEach(sp => { const inc = sp.inc, id = String(inc.id), sev = W.sevRank(inc.severity), ag = W.agentOf(inc), hexc = (W.incident[ag.k] || W.incident.none)[0]; let O = ORES[id];
    if (!O) { const el = document.createElement('div'); el.className = 'oreLbl'; labels.appendChild(el); O = ORES[id] = { el, ph: U.rand(0, 6) }; }
    if (O.hexc !== hexc) { if (O.m) { scene.remove(O.m); for (let i = PICK.length - 1; i >= 0; i--) if (PICK[i].id === id) PICK.splice(i, 1); }
      const sz = 6 + sev * 2.5; O.m = new THREE.Mesh(new THREE.BoxGeometry(sz, sz, sz), new THREE.MeshBasicMaterial({ map: ore(hexc) })); scene.add(O.m); O.hexc = hexc; PICK.push({ obj: O.m, kind: 'inc', id }); }
    const r = (19 + sp.row * 3.5) * S; O.y = 30 + sev * 6; O.m.position.set(Math.cos(sp.ang) * r, O.y, Math.sin(sp.ang) * r); O.inc = inc; O.k = ag.k;
    const age = sp.ageH < 1 ? Math.max(1, Math.round(sp.ageH * 60)) + 'm' : sp.ageH < 48 ? Math.round(sp.ageH) + 'h' : Math.round(sp.ageH / 24) + 'd';
    O.el.innerHTML = `<span class="dotk" style="background:${hexc}"></span>#${U.esc(inc.id)} <small>${age}</small>`; O.el.classList.toggle('hunted', ag.k !== 'none'); }); }
function beaconSummary() { const c = (M.state && M.state.counters) || {}, unc = U.uncovered().length, t = W.tone(M, U); core.color = col(W.toneColor[t]); core.running = c.running || 0;
  bcLbl.querySelector('.sum').textContent = [c.running ? c.running + ' running' : 'nothing running', c.needs_input ? c.needs_input + ' waiting for you' : '', unc ? unc + ' incident' + (unc > 1 ? 's' : '') + ' with no agent' : 'every incident has an agent'].filter(Boolean).join(' · '); }

/* ---------- effects ---------- */
function throwItem(from, to, c, dur, onArrive) { if (M.fastForward || ITEMS.length > 18) { if (!M.fastForward && onArrive) onArrive(); return; }
  const m = new THREE.Mesh(new THREE.BoxGeometry(4, 4, 4), new THREE.MeshBasicMaterial({ color: c })); scene.add(m); ITEMS.push({ m, from: from.clone(), to: to.clone(), t: 0, dur: U.reduced ? .01 : dur, c, onArrive, tail: 0 }); }
function puff(p, c, n = 10, up = 26) { if (M.fastForward) return; for (let i = 0; i < n; i++) { const k = pNext = (pNext + 1) % 1000; Object.assign(pMeta[k], { life: 1, x: p.x + U.rand(-5, 5), y: p.y + U.rand(-2, 5), z: p.z + U.rand(-5, 5), vx: U.rand(-12, 12), vy: U.rand(8, up), vz: U.rand(-12, 12), c, dec: 1, g: 1 }); } }
function typeInto(el, text) { clearInterval(el._ti); if (U.reduced || M.fastForward) { el.textContent = text; return; } let i = 0; el.textContent = ''; el._ti = setInterval(() => { i += 2; el.textContent = text.slice(0, i); if (i >= text.length) clearInterval(el._ti); }, 26); }
let bannerT; function showBanner(t1, t2, cls) { if (M.fastForward) return; clearTimeout(bannerT); banner.className = 'on ' + (cls || ''); banner.querySelector('.b1').textContent = t1; banner.querySelector('.b2').textContent = t2 || ''; bannerT = setTimeout(() => banner.className = '', 5000); }
const BEAM_TOP = () => new V3(0, 5 * S, 0);
const GREEN = col('#7CFF6B'), RED = col('#FF4040'), AMBER = col('#FFB020'), BLUE = col(W_RUNNING());
function W_RUNNING() { return '#4DA3FF'; }

/* ---------- engine events ---------- */
function wire() {
  on('state', () => { syncAgents(); syncOres(); beaconSummary(); });
  on('enter', () => { AU.init(); core.flash = 1; AU.note(392, 2, .05); AU.note(523.3, 2, .04, 'triangle', .25); });
  on('settings', s => AU.set(s.sound)); on('layout', () => resize());
  on('mission_start', p => { core.flash = 1; puff(BEAM_TOP(), VIOLET, 40, 50); bcLbl.querySelector('.ses').textContent = (p.title || '').slice(0, 90); bcLbl.querySelector('.cap').textContent = '';
    showBanner(p.playbook || 'New mission', (p.title || '').slice(0, 80), 'start'); [392, 523.3, 659.3].forEach((f, i) => AU.note(f, 1.5, .04, 'triangle', i * .12)); });
  on('reset', () => M.order.forEach(k => { const A = AG[k]; if (A) { A.el.querySelector('.tx').textContent = ''; A.el.querySelector('.ac').textContent = ''; } }));
  on('agent_state', ({ agent, st }) => { const A = AG[agent]; if (!A) return; A.el.classList.toggle('working', st === 'working'); A.el.classList.toggle('blocked', st === 'blocked'); const s = A.el.querySelector('.st'); s.textContent = st === 'idle' ? '' : st === 'done' ? 'report in' : st;
    s.style.color = st === 'working' ? A.hex : st === 'blocked' ? '#FFB020' : st === 'done' ? '#7CFF6B' : ''; if (st === 'working') A.flash = 1; });
  on('core', p => { if (p.pulse) core.flash = Math.max(core.flash, p.pulse); });
  on('handoff', p => { const A = AG[p.to]; if (!A) return; throwItem(BEAM_TOP(), A.top, A.col, 1.2, () => { A.flash = 1; puff(A.top, A.col, 22); AU.note(600, .25, .06, 'sine', 0, 1200); }); });
  on('step', p => { if (p.agent === 'orchestrator') typeInto(bcLbl.querySelector('.cap'), p.text); else if (AG[p.agent]) { typeInto(AG[p.agent].el.querySelector('.tx'), p.text); AG[p.agent].flash = .8; } });
  on('activity', p => { const A = AG[p.agent]; if (!A) return; A.el.querySelector('.ac').textContent = p.label + ' · ' + p.count + ' tool calls'; puff(A.top, A.col, p.cat === 'hunting' ? 8 : 4, 18); A.flash = Math.max(A.flash, .5); AU.dig(); });
  on('blocked', p => { const A = AG[p.agent]; if (!A) return; if (p.hard) { A.anger = 3; A.flash = 1; puff(A.top, RED, 26, 34); AU.note(180, .4, .07, 'square', 0, 90); } else { A.flash = Math.max(A.flash, .6); puff(A.top, AMBER, 6); } });
  on('needs_input', () => { AU.note(880, .3, .05, 'square'); AU.note(880, .3, .05, 'square', .35); });
  on('agent_done', p => { const A = AG[p.agent]; if (!A) return; A.flash = 1; puff(A.top, GREEN, 24); for (let i = 0; i < 4; i++) setTimeout(() => throwItem(A.top, BEAM_TOP(), GREEN, 1, i ? null : () => { core.flash = .8; AU.note(1046.5, .5, .04, 'sine'); AU.note(1318.5, .6, .035, 'sine', .08); }), i * 90); });
  on('mission_done', v => { core.flash = 1; showBanner(v.health === 'clean' ? 'Mission complete' : v.health === 'issues' ? 'Mission complete: results to review' : 'Mission did not complete', U.headline(v.headline || '').slice(0, 110), v.health === 'clean' ? 'good' : v.health === 'issues' ? 'warn' : 'bad');
    (v.health === 'clean' ? [523.3, 659.3, 784, 1046.5] : [440, 523.3, 622.3, 740]).forEach((f, i) => AU.note(f, 1.6, .045, 'triangle', i * .14)); });
  on('mode', ({ mode }) => { if (mode === 'live') { bcLbl.querySelector('.ses').textContent = ''; bcLbl.querySelector('.cap').textContent = ''; } });
  on('focus', ({ agent }) => { const A = AG[agent]; if (!A) return; cam.flyTo({ target: [A.pos.x, A.pos.y + A.h / 2, A.pos.z], dist: 120, yaw: Math.atan2(A.pos.x, A.pos.z), pitch: .45 }, true); M.order.forEach(x => AG[x] && AG[x].el.classList.toggle('dim', x !== agent)); AU.note(1500, .12, .04, 'sine'); });
  on('home', () => { M.order.forEach(k => AG[k] && AG[k].el.classList.remove('dim')); cam.flyHome(); });
}

/* ---------- pointer: hover explains, click opens ---------- */
const ray = new THREE.Raycaster(), mouse = new THREE.Vector2(-9, -9);
function hit() { ray.setFromCamera(mouse, camera); const h = ray.intersectObjects(PICK.map(p => p.obj), false)[0]; return h && PICK.find(p => p.obj === h.object); }
function pointer() { const dom = renderer.domElement; dom.style.cursor = 'grab';
  dom.addEventListener('pointerup', e => { if (cam.moved || e.button !== 0) return; const p = hit(); if (!p) return;
    if (p.kind === 'inc') C.openIncident(p.id); else if (p.kind === 'run') C.openSession(p.run.session); else if (p.kind === 'agent' || p.kind === 'chest') C.focus(p.k); else if (p.kind === 'hq') C.home(); });
  dom.addEventListener('pointermove', e => { mouse.x = e.clientX / innerWidth * 2 - 1; mouse.y = -(e.clientY / innerHeight) * 2 + 1; if (e.buttons) { tip.style.display = 'none'; dom.style.cursor = 'grabbing'; return; }
    const p = hit(); dom.style.cursor = p ? 'pointer' : 'grab'; if (!p) { tip.style.display = 'none'; return; } let h = '';
    if (p.kind === 'inc') { const O = ORES[p.id], ag = W.agentOf(O.inc); h = `<b>#${U.esc(O.inc.id)} · ${U.esc(O.inc.severity)}</b><br>${U.esc(O.inc.title)}<br><span style="color:${(W.incident[ag.k] || W.incident.none)[0]}">${U.esc(ag.label)}</span><br><i>Click to open</i>`; }
    else if (p.kind === 'run') h = `<b>${U.esc(M.agents[p.k].short)}: run ${p.idx} of the last ${W.facts(M.agents[p.k]).hist.length}</b><br>${U.esc(W.outcomeText[p.run.h] || p.run.h)} · ${U.esc(U.dayLbl(U.parseT(p.run.t)))} ${U.hhmm(U.parseT(p.run.t))}<br><i>Click to open the report</i>`;
    else if (p.kind === 'chest') h = `<b>${U.esc(M.agents[p.k].short)}: ${W.facts(M.agents[p.k]).open} open steps</b><br>Each chest holds up to four steps its reports recommended.`;
    else if (p.kind === 'agent') h = `<b>${U.esc(M.agents[p.k].name)}</b><br>One block per recent run, newest on top. Chests are open steps.<br><i>Click to focus</i>`;
    else h = '<b>Main agent · beacon</b><br>Beam: green all covered, amber an incident has no agent, red someone is needed.<br><i>Click to recentre</i>';
    tip.innerHTML = h; tip.style.display = 'block'; tip.style.left = (e.clientX + 14) + 'px'; tip.style.top = (e.clientY + 14) + 'px'; });
  dom.addEventListener('pointerleave', () => { tip.style.display = 'none'; }); }

/* ---------- sky by local time ---------- */
const SKY = [[0, '#0B1030'], [5, '#141A44'], [6.3, '#F2A36B'], [8, '#7FB0FF'], [16.5, '#7FB0FF'], [18.2, '#F08A5D'], [19.5, '#1A1F4E'], [24, '#0B1030']];
const skyC = new THREE.Color(), cA = new THREE.Color(), cB = new THREE.Color();
function sky(h) { let i = 0; while (i < SKY.length - 2 && h >= SKY[i + 1][0]) i++; const [h0, a] = SKY[i], [h1, b] = SKY[i + 1]; skyC.copy(cA.set(a)).lerp(cB.set(b), (h - h0) / (h1 - h0)); scene.background.copy(skyC); scene.fog.color.copy(skyC);
  const day = U.clamp(Math.sin((h - 6) / 12 * Math.PI) * 1.6, 0, 1); hemi.intensity = .35 + day * .5; sun.intensity = .15 + day * .75; STARS.material.opacity = 1 - U.clamp(day * 3, 0, 1);
  const a1 = (h - 6) / 12 * Math.PI; sunS.position.set(Math.cos(a1) * -900, Math.sin(a1) * 600, -800); moonS.position.set(Math.cos(a1) * 900, -Math.sin(a1) * 600, -800); sunS.visible = sunS.position.y > -40; moonS.visible = moonS.position.y > -40; }

/* ---------- frame ---------- */
const proj = new V3();
function place(el, p, disp = 'block') { proj.copy(p).project(camera); el.style.left = ((proj.x * .5 + .5) * innerWidth) + 'px'; el.style.top = ((-proj.y * .5 + .5) * innerHeight) + 'px'; el.style.display = proj.z < 1 && Math.abs(proj.x) < 1.2 && Math.abs(proj.y) < 1.2 ? disp : 'none'; }
let T = 0, declT = 0;
function frame(dt) { T += dt; AU.ambient(dt); cam.update(dt, U.reduced); sky(U.localHours()); CLOUDS.forEach(c => { c.position.x += dt * (U.reduced ? 0 : 6); if (c.position.x > 700) c.position.x = -700; });
  core.flash = Math.max(0, core.flash - dt * .9); beam.material.color.lerp(core.color, dt * 2); beamCore.material.color.lerp(core.color, dt * 2);
  beam.material.opacity = .12 + Math.min(3, core.running) * .15 + core.flash * .3; beam.scale.x = beam.scale.z = 1 + (core.running ? .4 : 0) + Math.sin(T * 3) * .05;
  M.order.forEach(k => { const A = AG[k]; if (!A) return; const st = M.agents[k].st, w = st === 'working'; A.flash = Math.max(0, A.flash - dt * 1.2); A.anger = Math.max(0, A.anger - dt);
    A.runs.children.forEach(m => { if (m.userData.pulse) m.material.color.copy(BLUE).multiplyScalar(.6 + Math.abs(Math.sin(T * 3)) * .4); });
    A.item.visible = w || st === 'blocked'; if (A.item.visible) { A.item.rotation.y += dt * 4; A.item.position.y = A.h + 12 + Math.sin(T * 2) * 2; A.item.material.color.copy(A.anger > 0 || st === 'blocked' ? (Math.floor(T * 6) % 2 ? RED : AMBER) : A.col); }
    if (w && Math.random() < dt * 3) puff(A.top, A.col, 1, 14);
    const behind = camera.position.clone().sub(A.pos).setY(0).dot(A.pos.clone().setY(0)) < 0; A.el.classList.toggle('up', behind); place(A.el, A.pos.clone().add(new V3(0, behind ? A.h + 30 : -4, 0)), 'flex'); });
  place(bcLbl, new V3(0, 2 * S, 0)); SCRL.forEach(L => place(L.el, L.p));
  if ((declT -= dt) < 0) { declT = .25; W.declutter([{ el: bcLbl, pri: 100, nudge: true }, ...M.order.filter(k => AG[k]).map(k => ({ el: AG[k].el, pri: M.agents[k].st === 'working' ? 90 : 50 + W.facts(M.agents[k]).runs7, nudge: true })), ...Object.values(ORES).map(O => ({ el: O.el, pri: O.k === 'none' ? 40 : 20 })), ...SCRL.map(L => ({ el: L.el, pri: 10 }))]); }
  for (let n = ITEMS.length - 1; n >= 0; n--) { const I = ITEMS[n]; I.t += dt / I.dur; const u = Math.min(1, I.t); I.m.position.lerpVectors(I.from, I.to, u); I.m.position.y += Math.sin(u * Math.PI) * 50; I.m.rotation.x += dt * 6; I.m.rotation.y += dt * 5;
    I.tail += dt; if (I.tail > .03) { I.tail = 0; const k = pNext = (pNext + 1) % 1000; Object.assign(pMeta[k], { life: .6, x: I.m.position.x, y: I.m.position.y, z: I.m.position.z, vx: 0, vy: -4, vz: 0, c: I.c, dec: 1.6, g: 0 }); }
    if (u >= 1) { scene.remove(I.m); ITEMS.splice(n, 1); I.onArrive && I.onArrive(); } }
  // a trail of blocks from each incident under investigation to the Investigation column
  const INV = AG.investigation; Object.values(ORES).forEach(O => { if (!O.m) return; O.ph += dt; O.m.position.y = O.y + Math.sin(O.ph) * 3; O.m.rotation.y += dt * .7; O.m.scale.setScalar(O.k === 'none' ? 1 + Math.abs(Math.sin(O.ph * 3)) * .15 : 1);
    if (O.k === 'working' && INV && !M.fastForward && Math.random() < dt * 4) { const u = Math.random(), p = O.m.position.clone().lerp(INV.top, u); p.y += Math.sin(u * Math.PI) * 40; const k = pNext = (pNext + 1) % 1000; Object.assign(pMeta[k], { life: .8, x: p.x, y: p.y, z: p.z, vx: 0, vy: 0, vz: 0, c: BLUE, dec: 1, g: 0 }); }
    place(O.el, O.m.position.clone().add(new V3(0, 12, 0))); });
  for (let i = 0; i < 1000; i++) { const m = pMeta[i]; if (m.life <= 0) { PT.p[i * 3 + 1] = -9999; continue; } m.life -= dt * m.dec; m.x += m.vx * dt; m.y += m.vy * dt; m.z += m.vz * dt; if (m.g) m.vy -= dt * 30; const k = Math.max(0, m.life);
    PT.p[i * 3] = m.x; PT.p[i * 3 + 1] = m.y; PT.p[i * 3 + 2] = m.z; PT.c[i * 3] = m.c.r * k; PT.c[i * 3 + 1] = m.c.g * k; PT.c[i * 3 + 2] = m.c.b * k; }
  PT.g.attributes.position.needsUpdate = true; PT.g.attributes.color.needsUpdate = true;
  renderer.render(scene, camera); }

window.Cockpit.registerTheme({
  id: 'blocks', name: 'Blocks (3D voxel)', voice: { rate: 1.02, pitch: 1.05 },
  colorOf: k => k === 'orchestrator' ? '#B98CFF' : (TEAMHEX[(M.agents[k] || {}).team] || '#9A9A9A'),
  init(ctx) { ({ Cockpit: C, M, U, on, stage, labels } = ctx); W = window.World; buildScene(); buildAgents(); wire(); pointer(); },
  frame
});
})();
