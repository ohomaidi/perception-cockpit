/* Shared HUD: top bar (KPIs), inbox drawer, caption, replay transport, readers, boot. Listens to engine events only. */
(function () {
'use strict';
const C = window.Cockpit, { M, U, on, emit } = C, $ = U.$, esc = U.esc;
const HL = { clean: 'Clean', issues: 'Issues', failed_inside: 'Failed inside', failed: 'Failed' };
const DAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const colOf = k => (M.theme && M.theme.colorOf && M.theme.colorOf(k)) || '#A8AEC8';
const nameOf = k => (M.agents[k] ? M.agents[k].name : k);
let ONB = null, THEMES = [], tab = 'needs', userPickedTab = false, AUTO = null;
const RUNNABLE = ['posture', 'recon', 'threat_intel', 'detection'];

/* ---------- layout: tell themes how much of the screen the HUD covers ---------- */
function applyLayout() { const wall = M.settings.wall; document.body.classList.toggle('wall', wall); $('#optWall').checked = wall;
  const dw = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--drawer')) || 380;
  M.layout = { top: 76, right: wall ? 0 : dw + 32, bottom: 0, left: 0, wall }; emit('layout', M.layout); }
addEventListener('resize', applyLayout);

/* ---------- caption + log ---------- */
function caption(k, t) { $('#capK').textContent = k; $('#capT').innerHTML = String(t).split(/\s+/).map((w, i) => `<span style="animation-delay:${i * 30}ms">${esc(w)}</span> `).join(''); }
function logLine(ms, col, text) { const L = $('#log'); const e = L.querySelector('.empty'); if (e) e.remove(); const d = document.createElement('div'); d.className = 'log';
  d.innerHTML = `<span class="tm">${U.hhmm(ms)}</span><span class="dot" style="background:${col}"></span><span>${esc(text)}</span>`; L.prepend(d); while (L.children.length > 60) L.lastChild.remove(); }

/* ---------- derived lists ---------- */
function needsList() { const out = [...M.needs];
  (ONB && ONB.agents || []).filter(r => r.status === 'needs_fix').forEach(r => out.push({ a: (M.agents[r.agent] || {}).name + ' is missing permissions', b: r.problems.join(' '), fixable: true }));
  const grouped = {};
  ((M.state && M.state.sessions) || []).filter(s => ['issues', 'failed_inside', 'failed'].includes(s.health)).forEach(s => {
    const b = s.issue && /40[13]|Forbidden/.test(s.issue.text) ? U.shortErr(s.issue.text) : U.headline(s.summary_head).slice(0, 160);
    const key = s.playbook + '|' + s.health + '|' + b; (grouped[key] = grouped[key] || { s, b, n: 0 }).n++; });
  Object.values(grouped).slice(0, 4).forEach(({ s, b, n }) => out.push({
    a: s.playbook + (s.health === 'failed_inside' || s.health === 'failed' ? " didn't complete" : ': results to review') + (n > 1 ? ' · ' + n + ' runs' : ''), b, sid: s.id }));
  const unc = U.uncovered().length; if (unc) out.push({ a: unc + (unc === 1 ? ' incident has' : ' incidents have') + ' no agent', b: (M.auto && M.auto.watchdog === false ? 'No agent has picked these up and the watchdog is off.' : 'No agent has picked these up. The watchdog starts Investigate attack on new ones that match its rules; use Investigate now for the rest.'), tab: 'incidents' });
  return out; }
function nextRun() { const now = U.localHours(), dow = U.localDate(Date.now()).getUTCDay(); let best = null;
  M.order.forEach(k => (M.agents[k].slots || []).forEach(s => { for (let d = 0; d < 8; d++) { const day = (dow + d) % 7; if (s.days && !s.days.includes(day)) continue; if (d === 0 && s.h <= now) continue;
    const t = d * 24 + s.h; if (!best || t < best.t) best = { t, k, h: s.h, d, day }; break; } }));
  return best; }
const hm = h => String(Math.floor(h)).padStart(2, '0') + ':' + String(Math.round((h % 1) * 60)).padStart(2, '0');

/* ---------- render ---------- */
function renderKpis() { const needs = needsList(), unc = U.uncovered().length, work = M.order.filter(k => ['working', 'blocked'].includes(M.agents[k].st)).length;
  $('#kNeeds').textContent = needs.length; $('#kNeedsW').className = 'kpi' + (needs.length ? ' warn' : '');
  $('#kUnc').textContent = unc; $('#kUncW').className = 'kpi' + (unc ? ' bad' : '');
  $('#kWork').textContent = work; $('#kWorkW').className = 'kpi' + (work ? ' on' : ''); $('#kWorkL').textContent = M.mode === 'replay' ? 'Agents working (replay)' : 'Agents working';
  const n = nextRun(); $('#kNext').textContent = n ? hm(n.h) : '--:--'; $('#kNextL').textContent = n ? (M.agents[n.k].short + (n.d === 0 ? ' today' : n.d === 1 ? ' tomorrow' : ' ' + DAY[n.day])) : 'No schedule';
  $('#tNeeds').textContent = needs.length; $('#tNeeds').className = needs.length ? 'warn' : '';
  const inc = U.activeIncidents().length; $('#tInc').textContent = inc; $('#tInc').className = unc ? 'bad' : '';
  $('#tFind').textContent = ((M.state && M.state.sessions) || []).length; }
function renderNeeds() { const L = needsList();
  $('#needList').innerHTML = L.length ? L.map(n => `<div class="item" ${n.sid ? `data-ses="${n.sid}"` : n.tab ? `data-goto="${n.tab}"` : ''}>
    <div class="h">${esc(n.a)} ${n.tag ? `<span class="tag">${n.tag}</span>` : ''}</div><div class="b">${esc(n.b)}</div>
    <div class="act">${n.sid ? '<span class="lnk">Read the report</span>' : ''}${n.tab ? '<span class="lnk">Show incidents</span>' : ''}${n.url ? `<a class="lnk" href="${esc(n.url)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}${n.fixable ? '<span class="muted" style="font-size:12px">Fix: python3 -m cockpit.onboard agents --fix</span>' : ''}</div></div>`).join('')
    : '<div class="empty">Nothing needs you right now.</div>'; renderKpis(); }
const AGC = { none: ['#FF9AA5', 'red'], working: ['var(--blue)', 'blue'], needs_you: ['var(--amber)', 'amber'], report: ['var(--green)', 'green'], failed: ['#FF9AA5', 'red'] };
function agentTag(i) { const a = i.agent || { k: (i.covered_by || []).length ? 'working' : 'none', label: (i.covered_by || []).length ? 'Agent investigating' : 'No agent yet' }; const [col, dot] = AGC[a.k] || AGC.none;
  return `<span style="margin-left:auto;display:inline-flex;align-items:center;gap:6px;color:${col}"><span class="dot ${dot}${a.k === 'working' ? ' pulse' : ''}"></span>${esc(a.label)}</span>`; }
function renderIncoming() { const incs = U.activeIncidents();
  $('#incList').innerHTML = incs.length ? incs.slice(0, 40).map(i => { const c = (i.covered_by || []).length; return `<div class="item" data-inc="${esc(i.id)}">
    <div class="h">${esc(i.title)}</div><div class="m"><span class="pill p-${esc((i.severity || 'unknown').toLowerCase())}">${esc(i.severity)}</span><span style="font-family:var(--mono)">#${esc(i.id)}</span><span>${U.ago(U.parseT(i.created_at))} ago</span>
    ${agentTag(i)}</div></div>`; }).join('')
    : '<div class="empty">No active incidents.</div>'; renderKpis(); }
function renderFindings() { const S = (M.state && M.state.sessions) || [];
  $('#findList').innerHTML = S.length ? S.slice(0, 30).map(s => `<div class="item" data-ses="${s.id}"><div class="h">${esc(s.playbook)}</div>
    <div class="m"><span class="pill h-${s.health || 'running'}">${HL[s.health] || 'Running'}</span><span>${U.dayLbl(U.parseT(s.created_at))} ${U.hhmm(U.parseT(s.created_at))}</span><span>${s.agents.length} agent runs</span></div>
    <div class="b">${esc(U.headline(s.summary_head).slice(0, 150))}</div></div>`).join('') : '<div class="empty">No finished sessions yet.</div>'; renderKpis(); }
function renderSessions() { const sel = $('#ses'); if (sel.options.length) return; sel.innerHTML = ((M.state && M.state.sessions) || []).map(s => `<option value="${s.id}">${esc(s.playbook)} · ${U.dayLbl(U.parseT(s.created_at))} ${U.hhmm(U.parseT(s.created_at))}</option>`).join('');
  const d = C.defaultSession(); if (d) sel.value = d; }
function setTab(t, user) { tab = t; if (user) userPickedTab = true; document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === t)); document.querySelectorAll('.pane').forEach(p => p.classList.toggle('on', p.dataset.pane === t)); }
function idleLine() { const n = nextRun(), u = U.uncovered().length; const parts = []; if (u) parts.push(u + ' incidents waiting for an agent'); else parts.push('All quiet');
  if (n) parts.push('next: ' + M.agents[n.k].short + ' at ' + hm(n.h)); return parts.join(' · '); }
function focusCard(k) { const A = M.agents[k]; const st = A.live || {}; const team = (M.teams[A.team] || {}).name || A.team;
  $('#focus').innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center"><span class="team" style="color:${colOf(k)}">${esc(team).toUpperCase()}</span><button class="lnk" data-home>Close</button></div>
  <div class="n">${esc(A.name)}</div><div class="muted" style="font-size:12.5px">Works with the ${esc((A.human || '').toLowerCase())}</div>
  <div class="kv"><span>Now</span><span>${esc(A.st)}${A.step ? ': ' + esc(A.step) : ''}</span><span>Playbook</span><span>${esc(A.playbook || 'n/a')}</span><span>Schedule</span><span>${esc(A.schedule || 'n/a')}</span>
  <span>Runs</span><span>${st.runs_total ?? 0}${st.started_at ? ' · last ' + U.dayLbl(U.parseT(st.started_at)) + ' ' + U.hhmm(U.parseT(st.started_at)) : ''}</span>${A.tools ? `<span>Tool calls</span><span>${A.tools} this session</span>` : ''}</div>
  <div class="row">${RUNNABLE.includes(k) ? `<button class="btn primary" data-run="${k}">Run now</button>` : `<button class="btn" disabled title="${k === 'triage' || k === 'investigation' ? 'Runs on alerts and incidents' : 'Needs an approved target'}">Run now</button>`}${st.session ? `<button class="btn" data-ses="${st.session}">Last session</button>` : ''}</div>`;
  $('#focus').classList.add('on'); }

/* ---------- readers ---------- */
function openReader(html) { $('#reader').innerHTML = html; $('#reader').classList.add('on'); $('#scrim').classList.add('on'); }
const closeReader = () => { $('#reader').classList.remove('on'); $('#scrim').classList.remove('on'); };
async function openSession(id) { const d = await fetch('/api/sessions/' + id).then(r => r.json()); const s = d.session;
  openReader(`<button class="btn x" data-close>Close</button><div class="muted" style="font-size:11px;font-weight:700;letter-spacing:.18em">SESSION · ${esc((s.playbook || '').toUpperCase())}</div>
  <div style="font-size:20px;font-weight:700;margin:6px 0">${esc(s.title)}</div>
  <div class="m" style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;font-size:12.5px;color:var(--ink2);margin-bottom:14px"><span class="pill h-${s.health}">${esc(HL[s.health] || s.health || 'Running')}</span>
  <span>${U.dayLbl(U.parseT(s.created_at))} ${U.hhmm(U.parseT(s.created_at))} to ${U.hhmm(U.parseT(s.updated_at))} ${esc(M.profile.tz_name)}</span><span>${d.runs.length} agent runs</span>
  ${s.raw && s.raw.webUrl ? `<a class="lnk" href="${esc(s.raw.webUrl)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}</div>
  <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px"><a class="btn primary" href="/#/results/${id}">Open the briefing</a><button class="btn" data-replay="${id}">Replay</button>${d.outputs.map(o => `<button class="btn" data-out="${esc(o.path)}" data-sid="${id}">${esc(o.path.split('/').pop())}</button>`).join('')}</div>
  <pre id="rdTxt">${esc(s.summary || 'No summary.')}</pre>`); }
async function readOut(id, path) { const d = await fetch('/api/sessions/' + id + '/output?path=' + encodeURIComponent(path)).then(r => r.json()); $('#rdTxt').textContent = d.text || 'This output can only be opened in Defender.'; }
function openIncident(id) { const i = ((M.state && M.state.incidents) || []).find(x => String(x.id) === String(id)); if (!i) return; const c = (i.covered_by || []).length;
  openReader(`<button class="btn x" data-close>Close</button><div class="muted" style="font-size:11px;font-weight:700;letter-spacing:.18em">INCIDENT #${esc(i.id)}</div>
  <div style="font-size:20px;font-weight:700;margin:6px 0 10px">${esc(i.title)}</div>
  <div style="display:flex;gap:10px;align-items:center;font-size:13px;color:var(--ink2);flex-wrap:wrap"><span class="pill p-${esc((i.severity || '').toLowerCase())}">${esc(i.severity)}</span>
  <span>Created ${U.dayLbl(U.parseT(i.created_at))} ${U.hhmm(U.parseT(i.created_at))} ${esc(M.profile.tz_name)} · ${U.ago(U.parseT(i.created_at))} ago</span>
  ${agentTag(i).replace('margin-left:auto;', '')}</div>
  <div class="muted" style="font-size:13px;margin-top:10px">${{ none: 'No agent has looked at this yet.', working: 'An agent is investigating this now. The report appears here when it is done.', needs_you: 'The agent paused and needs an answer from you in Defender.', report: 'The agent finished. Read its report, then close or act on the incident in Defender: the agent does not close incidents.', failed: 'The agent stopped before it finished. Run it again, or investigate in Defender.' }[(i.agent || {}).k || (c ? 'working' : 'none')]}</div>
  <div style="display:flex;gap:8px;margin-top:16px">${(i.agent || {}).sid ? `<button class="btn primary" data-ses="${esc(i.agent.sid)}">${i.agent.k === 'working' ? 'Follow the agent' : i.agent.k === 'needs_you' ? 'See what it needs' : "Read the agent's report"}</button>` : ''}<button class="btn ${(i.agent || {}).sid ? '' : 'primary'}" data-investigate="${esc(i.id)}">${(i.agent || {}).sid ? 'Investigate again' : 'Investigate now'}</button>${i.url ? `<a class="btn" href="${esc(i.url)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}</div>`); }
Object.assign(C, { openSession, openIncident, closeReader, caption });

/* ---------- input ---------- */
document.addEventListener('click', e => {
  const t = e.target.closest('[data-ses],[data-inc],[data-close],[data-home],[data-replay],[data-out],[data-goto],[data-tab],[data-run],[data-investigate]');
  if (!e.target.closest('#menu') && !e.target.closest('#menuBtn')) toggleMenu(false);
  if (!t) return;
  if (t.dataset.run || t.dataset.investigate) { t.disabled = true; t.textContent = 'Starting…'; C.runAction(t.dataset.run ? { agent: t.dataset.run } : { incident: t.dataset.investigate }); return; }
  if (t.dataset.ses) openSession(t.dataset.ses); else if (t.dataset.inc) openIncident(t.dataset.inc); else if ('close' in t.dataset) closeReader();
  else if ('home' in t.dataset) C.home(); else if (t.dataset.replay) { C.startReplay(t.dataset.replay); closeReader(); } else if (t.dataset.out) readOut(t.dataset.sid, t.dataset.out);
  else if (t.dataset.goto) setTab(t.dataset.goto, true); else if (t.dataset.tab) { if (M.settings.wall) C.setSetting('wall', false); setTab(t.dataset.tab, true); } });
$('#scrim').onclick = closeReader;
function toggleMenu(v) { const on = v ?? !$('#menu').classList.contains('on'); $('#menu').classList.toggle('on', on); $('#menuBtn').setAttribute('aria-expanded', on); }
$('#menuBtn').onclick = () => toggleMenu();
$('#optSound').onchange = e => C.setSetting('sound', e.target.checked); $('#optVoice').onchange = e => C.setSetting('voice', e.target.checked);
$('#optWall').onchange = e => C.setSetting('wall', e.target.checked); $('#wallBtn').onclick = () => C.setSetting('wall', !M.settings.wall);
$('#themeSel').onchange = e => C.switchTheme(e.target.value);
$('#pp').onclick = () => C.togglePlay(); $('#ses').onchange = e => C.startReplay(e.target.value); $('#goLive').onclick = () => C.goLive();
$('#replayBtn').onclick = () => C.startReplay($('#ses').value || C.defaultSession());
$('#mode').onclick = () => M.mode === 'live' ? C.startReplay($('#ses').value) : C.goLive();
$('#sp').onclick = e => { const b = e.target.closest('button'); if (!b) return; C.setSpeed(+b.dataset.s); [...$('#sp').children].forEach(x => x.classList.toggle('on', x === b)); };
$('#bar').onclick = e => { const r = e.currentTarget.getBoundingClientRect(); C.seek((e.clientX - r.left) / r.width); };
$('#brief').onclick = () => C.brief();
$('#enter').onclick = () => { $('#boot').style.opacity = 0; setTimeout(() => $('#boot').remove(), 1300); C.enter(); };
addEventListener('keydown', e => { if (/SELECT|INPUT|TEXTAREA/.test(e.target.tagName)) return; const k = e.key.toLowerCase();
  if (e.code === 'Space') { e.preventDefault(); C.togglePlay(); } else if (k === 'm') C.setSetting('sound', !M.settings.sound); else if (k === 'v') C.setSetting('voice', !M.settings.voice);
  else if (k === 'b') C.brief(); else if (k === 'w') C.setSetting('wall', !M.settings.wall); else if (k === 't') cycleTheme();
  else if (k === 'escape') { if ($('#reader').classList.contains('on')) closeReader(); else if (M.focused) C.home(); else toggleMenu(false); } });
function cycleTheme() { if (THEMES.length < 2) return; const i = THEMES.findIndex(t => t.id === M.themeId); C.switchTheme(THEMES[(i + 1) % THEMES.length].id); }

/* ---------- engine events ---------- */
async function loadOnboarding() { try { ONB = await fetch('/api/onboarding').then(r => r.json()); } catch (e) { ONB = null; } renderNeeds(); }
on('ready', async ({ health, themes }) => { THEMES = themes || []; applyLayout(); await loadOnboarding(); loadAuto();
  $('#themeSel').innerHTML = THEMES.map(t => `<option value="${t.id}" ${t.id === M.themeId ? 'selected' : ''}>${esc(t.name)}</option>`).join('');
  $('#acct').textContent = (M.profile.account || '') + (M.profile.subtitle ? ' · ' + M.profile.subtitle : ''); $('#bootSub').textContent = $('#acct').textContent + ' · agentic SOC command view';
  const st = M.state, incs = U.activeIncidents(), unc = U.uncovered().length, okP = health.collector && health.collector.last_poll && !health.collector.last_error;
  const L = [['Perception link', okP ? 'ONLINE' : 'CHECK', okP], ['Agents in roster', String(M.order.length), true], ['Agent permissions', ONB ? (ONB.ok ? 'COMPLETE' : ONB.ok === false ? 'NEED FIX' : 'CHECK') : 'CHECK', !!(ONB && ONB.ok)],
    ['Active incidents', String(incs.length), true], ['Incidents without an agent', String(unc), !unc], ['Sessions not clean', String(st.counters.not_clean), !st.counters.not_clean]];
  const box = $('#bootLines'); for (const [k, v, ok] of L) { if (!document.body.contains(box)) break; const d = document.createElement('div'); d.className = 'ln'; box.appendChild(d); const full = k + ' ' + '.'.repeat(Math.max(3, 36 - k.length)) + ' ';
    await new Promise(r => { let i = 0; const t = setInterval(() => { i += 3; d.textContent = full.slice(0, i); if (i >= full.length) { clearInterval(t); d.innerHTML = esc(full) + `<span class="${ok ? 'ok' : 'warn'}">${esc(v)}</span>`; r(); } }, U.reduced ? 0 : 14); }); }
  const en = $('#enter'); if (en) en.classList.add('on'); });
on('boot_error', () => { $('#bootLines').innerHTML = '<div class="ln warn">Cannot reach the cockpit service.</div>'; });
on('state', () => { renderIncoming(); renderNeeds(); renderFindings(); renderSessions(); if (!userPickedTab) setTab(needsList().length ? 'needs' : 'incidents'); });
on('mode', ({ mode }) => { $('#mode').classList.toggle('replay', mode === 'replay'); document.body.classList.toggle('replaying', mode === 'replay');
  if (mode === 'live') { $('#modeTxt').textContent = 'LIVE'; $('#modeClk').textContent = ''; $('#barI').style.width = '0'; caption('Live', idleLine()); } renderNeeds(); });
on('replay', p => { $('#ppI').innerHTML = M.replay.playing && M.mode === 'replay' ? '<path d="M6 4h4v16H6zM14 4h4v16h-4z"/>' : '<path d="M7 4l13 8-13 8z"/>'; if (p.session) $('#ses').value = p.session;
  if (p.playing && p.session && M.replay.i === 0) $('#log').innerHTML = ''; });
on('caption', p => caption(p.k, p.t));
on('mission_start', p => { caption('Mission started · ' + U.hhmm(p.t), p.playbook || 'Session'); logLine(p.t, colOf('orchestrator'), 'Mission: ' + (p.playbook || p.title)); });
on('handoff', p => { logLine(p.t, colOf(p.to), 'Main Agent hands off to ' + nameOf(p.to)); caption('Handoff · ' + U.hhmm(p.t), nameOf(p.to) + ' engaged'); });
on('step', p => { logLine(p.t, colOf(p.agent), p.text); caption(nameOf(p.agent) + ' · ' + U.hhmm(p.t), p.text); });
on('agent_done', p => logLine(p.t, '#34D399', nameOf(p.agent) + ' delivered its report' + (p.durationMs ? ' · ' + U.fmtDur(p.durationMs) : '')));
on('agent_state', renderKpis);
on('needs', () => { renderNeeds(); if (!userPickedTab) setTab('needs'); });
on('mission_done', v => { const hl = { clean: 'CLEAN', issues: 'ISSUES', failed_inside: 'FAILED INSIDE', failed: 'FAILED' }[v.health] || v.health; const V = $('#verdict');
  V.innerHTML = `<div class="k">MISSION COMPLETE <span class="pill h-${v.health}">${hl}</span>${v.mode === 'replay' ? '<span class="tag">REPLAY</span>' : ''}<button class="lnk" style="margin-left:auto" data-close-verdict>Dismiss</button></div>
  <div class="h">${esc(v.headline)}</div><ul>${v.bullets.map(b => `<li>${esc(b)}</li>`).join('')}</ul>
  <div class="row"><button class="btn primary" data-ses="${v.session}">Open reports</button>${v.url ? `<a class="btn" href="${esc(v.url)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}</div>`;
  V.classList.remove('on'); void V.offsetWidth; V.classList.add('on'); clearTimeout(V._t); V._t = setTimeout(() => V.classList.remove('on'), 16000);
  V.querySelector('[data-close-verdict]').onclick = () => V.classList.remove('on'); caption('Mission complete', v.headline.split(/[;.]/)[0]); });
on('focus', p => { if (M.settings.wall) C.setSetting('wall', false); focusCard(p.agent); }); on('home', () => $('#focus').classList.remove('on'));
on('settings', s => { $('#optSound').checked = s.sound; $('#optVoice').checked = s.voice; applyLayout(); });
const SRC = { manual: 'You', watchdog: 'Watchdog', scheduler: 'Scheduler' };
function actionText(a) { return a.status === 'started' ? `${SRC[a.source] || a.source} started ${a.playbook}` : a.status === 'dry_run' ? `Dry run: would start ${a.playbook}` :
  a.status === 'duplicate' ? `${a.playbook} already started for this` : `${a.playbook} not started: ${a.detail || a.status}`; }
on('action', a => { logLine(U.parseT(a.t), a.status === 'started' ? '#B794FF' : '#FFC46B', actionText(a) + (a.reason ? ' · ' + a.reason : '')); caption(SRC[a.source] || 'Action', actionText(a)); loadAuto(); });
on('action_result', r => { if (r.status !== 'started') caption('Not started', r.detail || r.status); document.querySelectorAll('[data-run],[data-investigate]').forEach(b => { b.disabled = false; b.textContent = b.dataset.run ? 'Run now' : 'Investigate now'; });
  if (r.status === 'started') { closeReader(); caption('Started', 'Session ' + (r.session_id || '').slice(0, 8) + ' · watch it arrive live'); } });
async function loadAuto() { try { AUTO = await fetch('/api/actions').then(r => r.json()); } catch (e) { return; } const a = AUTO.automation || {};
  $('#autoState').innerHTML = `Watchdog <b>${a.watchdog && a.watchdog.enabled ? 'on' : 'off'}</b> · Scheduler <b>${a.scheduler && a.scheduler.enabled ? 'on' : 'off'}</b>${a.dry_run ? ' · <b>dry run</b>' : ''}<br>Started today: ${AUTO.today} of ${a.daily_cap ?? '?'}`; }
on('brief', p => caption('Briefing', p.text.split('.').slice(0, 2).join('.') + '.'));
let acc = 0; on('frame', dt => { acc += dt; if (acc < .25) return; acc = 0; $('#clk').innerHTML = U.hhmm(Date.now()) + '<small>' + esc(M.profile.tz_name) + '</small>';
  const nh = U.nextHandover(); $('#hand').textContent = nh ? 'Handover ' + nh.lbl + ' · ' + (nh.mins >= 60 ? Math.floor(nh.mins / 60) + 'h ' : '') + (nh.mins % 60) + 'm' : '';
  if (M.mode === 'replay') { const R = M.replay; $('#modeTxt').textContent = 'REPLAY'; $('#modeClk').textContent = ''; $('#tpClk').textContent = U.dayLbl(R.clock) + ' · ' + U.hhmm(R.clock) + ' ' + M.profile.tz_name;
    $('#barI').style.width = U.clamp((R.clock - R.t0) / Math.max(1, R.t1 - R.t0)) * 100 + '%'; } });
setInterval(() => { if (M.state) renderKpis(); }, 30000);
})();
