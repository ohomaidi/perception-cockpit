/* Perception Cockpit event engine.
 * Owns data, agent state, replay and live streaming, narration. Emits semantic events on a bus.
 * Knows nothing about how things look: themes and the HUD subscribe to the bus. See THEMES.md.
 */
(function () {
'use strict';
const $ = s => document.querySelector(s);

/* ---------- model ---------- */
const M = {
  state: null, profile: { tz_name: 'UTC', tz_offset_h: 0, handovers: [], account: '' },
  teams: {}, agents: {}, order: [], mission: {}, needs: [],
  mode: 'live', focused: null, fastForward: false,
  settings: { sound: false, voice: false, wall: false },  // the Live view is silent: no speech, music or effects
  replay: { evs: [], i: 0, clock: 0, speed: 60, playing: false, sid: null, t0: 0, t1: 0 },
  theme: null, themeId: null, layout: { top: 76, right: 412, bottom: 0, left: 0, wall: false }
};

/* ---------- utils (shared with HUD and themes) ---------- */
const U = {
  $, rand: (a, b) => a + Math.random() * (b - a), clamp: (v, a = 0, b = 1) => Math.max(a, Math.min(b, v)), lerp: (a, b, t) => a + (b - a) * t,
  esc: s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])),
  reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
  parseT(t) { const m = String(t).match(/^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?(Z|[+-]\d\d:\d\d)?/); if (!m) return Date.parse(t); return Date.parse(m[1] + (m[2] ? m[2].slice(0, 4) : '') + (m[3] || 'Z')); },
  localDate: ms => new Date(ms + (M.profile.tz_offset_h || 0) * 3600e3),
  hhmm(ms) { const d = U.localDate(ms); return String(d.getUTCHours()).padStart(2, '0') + ':' + String(d.getUTCMinutes()).padStart(2, '0'); },
  hhmmss(ms) { const d = U.localDate(ms); return U.hhmm(ms) + ':' + String(d.getUTCSeconds()).padStart(2, '0'); },
  dayLbl(ms) { const d = U.localDate(ms); return d.getUTCDate() + ' ' + ['JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC'][d.getUTCMonth()]; },
  ago(ms) { const m = Math.max(0, Math.round((Date.now() - ms) / 60000)); if (m < 60) return m + ' min'; const h = Math.floor(m / 60); if (h < 24) return h + ' h ' + (m % 60) + ' min'; return Math.floor(h / 24) + ' d ' + (h % 24) + ' h'; },
  fmtDur(ms) { const s = Math.round(ms / 1000); return s < 60 ? s + ' s' : Math.floor(s / 60) + ' min ' + (s % 60) + ' s'; },
  localHours() { const d = U.localDate(Date.now()); return d.getUTCHours() + d.getUTCMinutes() / 60 + d.getUTCSeconds() / 3600; },
  headline(sum) { if (!sum) return 'Session complete.'; const f = sum.split(/\n/).find(l => l.trim() && !l.startsWith('#')) || ''; return f.replace(/\*\*/g, '').trim(); },
  bullets(sum) { return (sum || '').split('\n').filter(l => /^\s*-\s+\*\*/.test(l)).map(l => l.replace(/^\s*-\s+/, '').replace(/\*\*/g, '')).slice(0, 3); },
  shortErr(t) { t = String(t || ''); if (/investigation graph/.test(t)) return 'HTTP 403 Forbidden while fetching the investigation graph. Check the agent identity permissions.';
    if (/Denied by preToolUse/.test(t)) return 'A tool was denied by policy: ' + t.replace(/.*Denied by preToolUse hook:\s*/, '').slice(0, 120);
    const m = t.match(/HTTP \d{3}[^.:\n]*/); return (m ? m[0] + '. ' : '') + t.replace(/\[Tool Error\]\s*/, '').slice(0, 140); },
  nextHandover() { const h = U.localHours(); const hs = (M.profile.handovers || []).slice().sort((a, b) => a - b); if (!hs.length) return null;
    const n = hs.find(x => x > h) ?? hs[0]; const mins = Math.round(((n - h + 24) % 24) * 60); return { h: n, lbl: String(n).padStart(2, '0') + ':00', mins }; },
  activeIncidents: () => ((M.state && M.state.incidents) || []).filter(i => i.status === 'active' || i.status === 'inProgress'),
  uncovered: () => U.activeIncidents().filter(i => !(i.covered_by || []).length),
  // incidents that pass the Live view's filters (severity, where the agents are, age); the 3D scenes draw only these
  shownIncidents() { const f = M.incFilter || {}, now = Date.now(); return U.activeIncidents().filter(i => {
    if (f.sev && f.sev !== 'all' && String(i.severity || '').toLowerCase() !== f.sev) return false;
    const k = (i.agent && i.agent.k) || ((i.covered_by || []).length ? 'working' : 'none'); if (f.st && f.st !== 'all' && k !== f.st) return false;
    if (f.age && f.age !== 'all' && now - Date.parse(i.created_at) > (+f.age) * 36e5) return false; return true; }); }
};
const SHORT = { orchestrator: 'Main Agent', triage: 'Triage', investigation: 'Investigation', threat_intel: 'Threat Intel', detection: 'Detection', recon: 'Recon', pentest: 'Pen Test', posture: 'Posture', identity: 'Identity', remediation: 'Risk Reduction' };
const ACT = { hunting: 'HUNTING QUERY', intel: 'THREAT INTEL LOOKUP', recon: 'CLOUD RESOURCE SCAN', posture: 'POSTURE CHECK', reading: 'READING EVIDENCE', writing: 'WRITING REPORT', analysing: 'ANALYSING' };

/* ---------- bus ---------- */
const BUS = {};
const on = (k, f) => { (BUS[k] = BUS[k] || []).push(f); };
function emit(k, p) { for (const f of (BUS[k] || [])) { try { f(p, M); } catch (e) { console.error('[cockpit:' + k + ']', e); } }
  if (k !== 'frame') for (const f of (BUS['*'] || [])) { try { f(k, p, M); } catch (e) { console.error(e); } } }

/* ---------- voice (generic; a theme may tune it with theme.voice) ---------- */
const VO = { v: null, last: 0,
  pick() { if (!('speechSynthesis' in window)) return; const vs = speechSynthesis.getVoices(); const pref = (M.theme && M.theme.voice && M.theme.voice.prefer) || /Daniel|Arthur|UK English Male/i;
    this.v = vs.find(v => pref.test(v.name)) || vs.find(v => v.lang === (M.profile.locale || 'en-GB')) || vs.find(v => /^en/.test(v.lang)) || null; },
  say(text, prio = 1) { return; if (!M.settings.voice || !M.settings.sound || M.fastForward || !('speechSynthesis' in window)) return; const n = performance.now();
    if (prio < 2 && (speechSynthesis.speaking || n - this.last < 3500)) return; if (prio >= 2) speechSynthesis.cancel(); if (!this.v) this.pick();
    const u = new SpeechSynthesisUtterance(text); const tv = (M.theme && M.theme.voice) || {}; if (this.v) u.voice = this.v; u.rate = tv.rate || 1.03; u.pitch = tv.pitch || .92; u.volume = .95;
    this.last = n; speechSynthesis.speak(u); emit('speech', { text }); } };


/* ---------- data ---------- */
const api = p => fetch(p, { cache: 'no-store' }).then(r => r.json());
function buildAgents(list) { list.forEach(a => { M.agents[a.key] = { ...a, short: SHORT[a.key] || a.name, st: 'idle', step: '', tools: 0, blockedSaid: false }; if (a.key !== 'orchestrator') M.order.push(a.key); }); }
async function refreshState() { const st = await api('/api/state'); M.state = st; M.profile = st.profile || M.profile; M.teams = st.teams || {};
  if (!M.order.length) buildAgents(st.agents); (st.agents || []).forEach(a => { const A = M.agents[a.key]; if (A) { A.live = a; if (M.mode !== 'replay') setSt(a.key, a.state === 'working' ? 'working' : 'idle'); } }); emit('state', st); return st; }

/* ---------- dispatch: raw collector events -> agent state + semantic events ---------- */
function setSt(k, st) { const A = M.agents[k]; if (!A || A.st === st) return; A.st = st; emit('agent_state', { agent: k, st }); }
function addNeed(n) { M.needs.unshift(n); M.needs = M.needs.slice(0, 5); emit('needs', n); }
function resetAgents() { M.order.forEach(k => { const A = M.agents[k]; A.tools = 0; A.step = ''; A.blockedSaid = false; setSt(k, 'idle'); }); emit('reset'); }
function dispatch(e, mode) { const k = e.agent, A = M.agents[k], t = U.parseT(e.t);
  switch (e.kind) {
  case 'session_start': M.mission = { session: e.session, title: e.title || '', playbook: e.playbook || '', t, url: e.url }; resetAgents();
    emit('mission_start', { ...M.mission, mode }); VO.say('New mission. ' + (M.mission.playbook || 'Session started') + '.', 2); break;
  case 'agent_start': if (k === 'orchestrator') emit('core', { energy: 1 }); else setSt(k, 'working'); break;
  case 'handoff': if (!M.agents[e.to]) break; emit('handoff', { from: 'orchestrator', to: e.to, t }); VO.say(M.agents[e.to].short + ' engaged.'); break;
  case 'step': { const text = e.text || ''; if (k === 'orchestrator') M.mission.step = text; else if (A) { setSt(k, 'working'); A.step = text; }
    emit('step', { agent: k, text, t }); break; }
  case 'activity': if (A) { A.tools++; emit('activity', { agent: k, cat: e.cat, label: ACT[e.cat] || 'WORKING', count: A.tools, t }); } else emit('core', { pulse: .4 }); break;
  case 'blocked': { const hard = /HTTP 40[13]|Forbidden|Failed to fetch/.test(e.text || ''); if (A && hard) { setSt(k, 'blocked');
      if (!A.blockedSaid) { A.blockedSaid = true; VO.say(A.short + ' is blocked.'); addNeed({ a: A.name + ' hit a wall', b: U.shortErr(e.text), tag: mode === 'replay' ? 'REPLAY' : '' }); } }
    emit('blocked', { agent: k, text: e.text, hard, t }); break; }
  case 'needs_input': addNeed({ a: 'Session is waiting for you', b: e.text || '', tag: mode === 'replay' ? 'REPLAY' : '', url: e.url }); emit('needs_input', { text: e.text, url: e.url }); VO.say('A session needs your input.', 2); break;
  case 'agent_done': if (k === 'orchestrator') { emit('core', { energy: .45 }); break; } if (A) { if (A.st !== 'blocked') setSt(k, 'done'); emit('agent_done', { agent: k, durationMs: e.ms, status: e.status, t }); } break;
  case 'session_done': { const v = { session: e.session, health: e.health || 'clean', summary: e.summary, headline: U.headline(e.summary), bullets: U.bullets(e.summary), url: e.url, mode, playbook: M.mission.playbook };
    emit('mission_done', v); VO.say('Mission complete. ' + v.headline, 2); break; }
  case 'incident_new': case 'uncovered': case 'covered': if (mode === 'live') refreshState(); break;
  case 'action': emit('action', { ...e, mode }); if (e.status === 'started') VO.say((e.source === 'watchdog' ? 'Watchdog' : e.source === 'scheduler' ? 'Scheduler' : 'Starting') + ': ' + e.playbook + '.', 2); break;
  } }

/* ---------- replay + live ---------- */
const RP = M.replay; let ES = null;
function setMode(m) { M.mode = m; emit('mode', { mode: m }); }
async function startReplay(id) { if (!id) return; const d = await api('/api/sessions/' + id); const evs = (d.events || []).map(e => ({ ...e, _ms: U.parseT(e.t) })).sort((a, b) => a._ms - b._ms); if (!evs.length) return;
  Object.assign(RP, { evs, sid: id, i: 0, t0: evs[0]._ms, t1: evs[evs.length - 1]._ms, playing: true }); RP.clock = RP.t0 - 1500;
  M.needs = M.needs.filter(n => n.tag !== 'REPLAY'); if (M.focused) home(); setMode('replay'); emit('replay', { session: id, playing: true }); }
function tickReplay(dt) { if (M.mode !== 'replay' || !RP.playing) return; RP.clock += dt * RP.speed * 1000;
  while (RP.i < RP.evs.length && RP.evs[RP.i]._ms <= RP.clock) { dispatch(RP.evs[RP.i], 'replay'); RP.i++; }
  if (RP.i < RP.evs.length) { const gap = RP.evs[RP.i]._ms - RP.clock; if (gap > 2500 * RP.speed) RP.clock = RP.evs[RP.i]._ms - 400 * RP.speed; }
  else { RP.playing = false; emit('replay', { session: RP.sid, playing: false, ended: true });
    setTimeout(() => { if (M.mode === 'replay' && !RP.playing) { emit('caption', { k: 'Replay finished', t: 'Back to live in a moment' }); setTimeout(() => { if (M.mode === 'replay' && !RP.playing) goLive(); }, 6000); } }, 4000); } }
function goLive() { RP.playing = false; M.needs = M.needs.filter(n => n.tag !== 'REPLAY'); M.mission = {};
  M.order.forEach(k => { const l = M.agents[k].live || {}; setSt(k, l.state === 'working' ? 'working' : 'idle'); }); setMode('live'); emit('replay', { playing: false }); }
function togglePlay() { if (M.mode !== 'replay') return startReplay(RP.sid || defaultSession()); if (!RP.playing && RP.i >= RP.evs.length) return startReplay(RP.sid); RP.playing = !RP.playing; emit('replay', { session: RP.sid, playing: RP.playing }); }
function setSpeed(s) { RP.speed = s; emit('replay', { session: RP.sid, playing: RP.playing, speed: s }); }
async function seek(frac) { if (M.mode !== 'replay') return; const target = RP.t0 + frac * (RP.t1 - RP.t0); if (target < RP.clock) { await startReplay(RP.sid); }
  RP.clock = target; M.fastForward = true; while (RP.i < RP.evs.length && RP.evs[RP.i]._ms <= RP.clock) { const e = RP.evs[RP.i]; if (e.kind !== 'activity') dispatch(e, 'replay'); RP.i++; } M.fastForward = false; emit('seeked', {}); }
setInterval(() => { if (M.mode !== 'replay' && typeof refreshState === 'function') refreshState(); }, 20000);
function connectLive() { if (ES) ES.close(); ES = new EventSource('/stream'); ES.addEventListener('ev', m => { const e = JSON.parse(m.data); if (M.mode === 'live') dispatch(e, 'live'); else if (/incident|uncovered|covered/.test(e.kind)) refreshState(); }); }
function defaultSession() { const s = ((M.state && M.state.sessions) || []).slice().sort((a, b) => b.agents.length - a.agents.length)[0]; return s && s.id; }
function liveLine() { const w = M.order.filter(k => M.agents[k].st === 'working').length; const u = U.uncovered().length; return w ? w + (w === 1 ? ' agent working' : ' agents working') : (u ? 'All agents idle · ' + u + ' incidents waiting for an agent' : 'All quiet'); }

/* ---------- interactions ---------- */
function focus(k) { if (!M.agents[k] || k === 'orchestrator') return; M.focused = k; emit('focus', { agent: k }); }
function home() { M.focused = null; emit('home', {}); }
function setSetting(k, v) { if (k === 'sound' || k === 'voice') v = false; M.settings[k] = v; if (k === 'voice' || k === 'sound') { if (!v && 'speechSynthesis' in window) speechSynthesis.cancel(); } emit('settings', { ...M.settings }); }
function brief() { if (!M.state) return; const incs = U.activeIncidents(), unc = U.uncovered(); const top = incs.find(i => (i.severity || '').toLowerCase() === 'high') || incs[0];
  const last = (M.state.sessions || [])[0]; const nh = U.nextHandover();
  const txt = [`It is ${U.hhmm(Date.now())}.`, incs.length ? `${incs.length} active incidents, ${unc.length ? unc.length + ' without an agent' : 'all covered by agents'}.` : 'No active incidents.',
    top ? `Highest priority: incident ${top.id}, ${top.title}, ${top.severity} severity.` : '',
    last ? `Last mission: ${last.playbook}, ${last.health === 'clean' ? 'done' : last.health === 'issues' ? 'results to review' : "didn't complete"}. ${U.headline(last.summary_head).split(/[;.]/)[0]}.` : '',
    nh ? `Next handover at ${nh.lbl}.` : ''].filter(Boolean).join(' ');
  emit('brief', { text: txt }); }

/* ---------- themes ---------- */
let themeReady = null;
function registerTheme(t) { M.theme = t; if (themeReady) themeReady(t); }
function loadTheme(id) { return new Promise((res, rej) => { themeReady = res; const link = document.createElement('link'); link.rel = 'stylesheet'; link.href = `themes/${id}/theme.css?v=${window.COCKPIT_V || ''}`; document.head.appendChild(link);
  const s = document.createElement('script'); s.src = `themes/${id}/theme.js?v=${window.COCKPIT_V || ''}`; s.onerror = () => rej(new Error('theme ' + id + ' not found')); document.head.appendChild(s); }); }
async function themeList() { try { return await api('themes/themes.json'); } catch (e) { return [{ id: 'holo', name: 'Hologram' }]; } }
const THEME_KEY = 'cockpit.theme';  // the theme a person picked, remembered in their browser
const savedTheme = () => { try { return localStorage.getItem(THEME_KEY); } catch (e) { return null; } };
const saveTheme = id => { try { localStorage.setItem(THEME_KEY, id); } catch (e) { } };
function switchTheme(id) { saveTheme(id); const u = new URL(location.href); u.searchParams.delete('theme'); location.href = u.toString(); }

/* ---------- boot + loop ---------- */
let health = {};
function canDraw3D() { try { const c = document.createElement('canvas'), g = c.getContext('webgl2') || c.getContext('webgl'); if (!g) return false; const x = g.getExtension('WEBGL_lose_context'); if (x) x.loseContext(); return true; } catch (e) { return false; } }
async function boot() {
  let st; try { [st, health] = await Promise.all([refreshState(), api('/api/health')]); } catch (e) { emit('boot_error', { error: String(e) }); return; }
  let want = new URL(location.href).searchParams.get('theme') || savedTheme() || M.profile.theme_id || 'holo'; const picked = want;
  const no3d = want !== 'radar' && !canDraw3D(); if (no3d) want = 'radar';                       // virtual desktops and some wall screens have no 3D graphics
  try { await loadTheme(want); M.themeId = want; } catch (e) { console.warn(e.message, '- falling back to holo'); if (want !== 'holo') { await loadTheme('holo'); M.themeId = 'holo'; } }
  document.body.dataset.theme = M.themeId; saveTheme(no3d ? picked : M.themeId); M.no3d = no3d;
  M.theme.init({ Cockpit: API, M, U, on, stage: $('#stage'), labels: $('#labels') }); M.themeLive = true;
  emit('state', st); emit('ready', { health, themes: await themeList() });
}
function enter() { emit('enter', {}); VO.pick(); connectLive(); setInterval(() => M.mode === 'live' && refreshState(), 30000);
  const incs = U.activeIncidents(), unc = U.uncovered().length;
  setTimeout(() => { emit('caption', M.no3d ? { k: 'Showing the Radar theme', t: 'This computer has no 3D graphics' } : { k: (M.profile.account || 'Cockpit') + ' · online', t: liveLine() });
    VO.say(`Cockpit online. ${incs.length} active incidents${unc ? ', ' + unc + ' still waiting for an agent' : ''}.` + (document.body.classList.contains('wall') ? ' Replaying the last mission.' : ''), 3); }, 2200);
  setTimeout(() => { if (document.body.classList.contains('wall')) startReplay(defaultSession()); }, 7000); }
let last = performance.now();
function loop(now) { const dt = Math.min(.05, (now - last) / 1000); last = now; tickReplay(dt); emit('frame', dt); if (M.themeLive && M.theme.frame) { try { M.theme.frame(dt, M); } catch (e) { console.error(e); } } requestAnimationFrame(loop); }

async function runAction(body) { const r = await fetch('/api/actions/run', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cockpit': '1' }, body: JSON.stringify(body) }).then(r => r.json()).catch(e => ({ status: 'failed', detail: String(e) }));
  emit('action_result', r); return r; }
const API = { M, U, on, emit, runAction, registerTheme, boot, enter, refreshState, startReplay, goLive, togglePlay, setSpeed, seek, focus, home, brief, setSetting, say: (t, p) => VO.say(t, p), switchTheme, themeList, defaultSession, liveLine, ACT, SHORT };
window.Cockpit = API;
addEventListener('DOMContentLoaded', () => { requestAnimationFrame(loop); boot(); });
})();
