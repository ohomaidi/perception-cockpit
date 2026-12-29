/* Shared HUD: top bar (KPIs), inbox drawer, caption, replay transport, readers, boot. Listens to engine events only. */
(function () {
'use strict';
const C = window.Cockpit, { M, U, on, emit } = C, $ = U.$, esc = U.esc;
const HL = { clean: 'Completed', issues: 'Results to review', failed_inside: "Didn't complete", failed: "Didn't complete" };      // how the run went, not what it found
const DAY = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const colOf = k => (M.theme && M.theme.colorOf && M.theme.colorOf(k)) || '#A8AEC8';
const nameOf = k => (M.agents[k] ? M.agents[k].name : k);
let ONB = null, THEMES = [], tab = 'needs', userPickedTab = false, AUTO = null;
let TASKS = null;  // the app's 'Run an agent' tasks, with Perception's readiness
const loadTasks = () => TASKS ? Promise.resolve(TASKS) : fetch('/api/app/tasks').then(r => r.json()).then(d => (TASKS = d.tasks || [])).catch(() => []);
const NEED = { incident: 'pick an incident', alert: 'enter an alert', threat: 'pick a threat', article: 'pick an article', subscription: 'pick a subscription', identity: 'pick an identity', domain: 'pick a website' };
function runButtons(A) { const pbs = A.live && A.live.playbooks || A.playbooks || [A.playbook];
  const ts = pbs.map(pb => (TASKS || []).find(t => t.playbook === pb)).filter(Boolean);
  if (!TASKS) return '<span class="muted" style="font-size:12px">Loading…</span>';
  if (!ts.length) return '<span class="muted" style="font-size:12px">No playbook starts this agent directly.</span>';
  return ts.map(t => !t.ready ? `<button class="btn" disabled title="${esc(t.why_not || 'Not ready in Perception')}">${esc(t.title)}</button>`
    : t.pick ? `<a class="btn" href="/?run=${esc(t.id)}#/today" title="Opens the run dialog to ${NEED[t.pick] || 'choose what to run it on'}">${esc(t.title)} →</a>`
    : `<button class="btn primary" data-runtask="${esc(t.id)}">${esc(t.title)}</button>`).join(''); }
document.addEventListener('click', async e => { const b = e.target.closest('[data-runtask]'); if (!b || !b.closest('#focus')) return; e.preventDefault(); b.disabled = true; const was = b.textContent; b.textContent = 'Starting…';
  const r = await fetch('/api/app/run', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cockpit': '1' }, body: JSON.stringify({ task: b.dataset.runtask }) }).then(x => x.json()).catch(() => ({ status: 'error' }));
  caption(r.status === 'started' ? 'Started' : r.status === 'dry_run' ? 'Dry run' : 'Not started', r.status === 'started' ? was + ' is running.' : r.status === 'dry_run' ? 'Logged, not started. Go live on the Schedule page.' : (r.detail || r.status));
  b.textContent = was; b.disabled = false; });

/* ---------- layout: tell themes how much of the screen the HUD covers ---------- */
function applyLayout() { const wall = M.settings.wall; document.body.classList.toggle('wall', wall); $('#optWall').checked = wall;
  const dw = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--drawer')) || 380;
  M.layout = { top: 76, right: wall ? 0 : dw + 32, bottom: 0, left: 0, wall }; emit('layout', M.layout); }
addEventListener('resize', applyLayout);

/* ---------- caption + log ---------- */
let capT; function caption(k, t) { const c = $('#cap'); c.classList.remove('off'); clearTimeout(capT); if (M.mode !== 'replay') capT = setTimeout(() => c.classList.add('off'), 9000); $('#capK').textContent = k; $('#capT').innerHTML = String(t).split(/\s+/).map((w, i) => `<span style="animation-delay:${i * 30}ms">${esc(w)}</span> `).join(''); }
function logLine(ms, col, text) { const L = $('#log'); const e = L.querySelector('.empty'); if (e) e.remove(); const d = document.createElement('div'); d.className = 'log';
  d.innerHTML = `<span class="tm">${U.hhmm(ms)}</span><span class="dot" style="background:${col}"></span><span>${esc(text)}</span>`; L.prepend(d); while (L.children.length > 60) L.lastChild.remove(); }

/* ---------- derived lists ---------- */
// Needs you = the same list as Today in the app (server rules), plus agents missing permissions
let APP = null, needsT = 0;
async function loadNeeds(force) { if (!force && Date.now() - needsT < 20000) return; needsT = Date.now(); try { APP = await fetch('/api/app/today').then(r => r.json()); } catch (e) { } renderNeeds(); }
const postJ = (u, b) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cockpit': '1' }, body: JSON.stringify(b) }).then(r => r.json());
function needsList() { const out = ((APP && APP.needs) || []).map(n => ({ ...n }));
  (ONB && ONB.agents || []).filter(r => r.status === 'needs_fix').forEach(r => out.push({ kind: 'perm', level: 3, title: (M.agents[r.agent] || {}).name + ' is missing permissions', text: r.problems.join(' '), fixable: true }));
  return out; }
const paused = () => (M.state && M.state.autopilot) || null;
function nextRun() { if (paused()) return null; const now = U.localHours(), dow = U.localDate(Date.now()).getUTCDay(); let best = null;
  M.order.forEach(k => (M.agents[k].slots || []).forEach(s => { for (let d = 0; d < 8; d++) { const day = (dow + d) % 7; if (s.days && !s.days.includes(day)) continue; if (d === 0 && s.h <= now) continue;
    const t = d * 24 + s.h; if (!best || t < best.t) best = { t, k, h: s.h, d, day }; break; } }));
  return best; }
const hm = h => String(Math.floor(h)).padStart(2, '0') + ':' + String(Math.round((h % 1) * 60)).padStart(2, '0');

/* ---------- render ---------- */
function renderKpis() { const needs = needsList(), unc = U.uncovered().length, work = M.order.filter(k => ['working', 'blocked'].includes(M.agents[k].st)).length;
  $('#kNeeds').textContent = needs.length; $('#kNeedsW').className = 'kpi' + (needs.length ? ' warn' : '');
  $('#kUnc').textContent = unc; $('#kUncW').className = 'kpi' + (unc ? ' bad' : '');
  $('#kWork').textContent = work; $('#kWorkW').className = 'kpi' + (work ? ' on' : ''); $('#kWorkL').textContent = M.mode === 'replay' ? 'Agents working (replay)' : 'Agents working';
  const n = nextRun(); $('#kNext').textContent = n ? hm(n.h) : '--:--'; $('#kNextL').textContent = n ? (M.agents[n.k].short + (n.d === 0 ? ' today' : n.d === 1 ? ' tomorrow' : ' ' + DAY[n.day])) : paused() ? paused().label : 'No schedule';
  $('#tNeeds').textContent = needs.length; $('#tNeeds').className = needs.length ? 'warn' : '';
  const inc = U.activeIncidents().length; $('#tInc').textContent = inc; $('#tInc').className = unc ? 'bad' : '';
  $('#tFind').textContent = ((M.state && M.state.sessions) || []).length; }
function needAct(btn, n, primary) { if (!btn) return ''; const cls = 'btn sm' + (primary ? ' primary' : '');
  if (btn.href && btn.href.startsWith('#/results/')) return `<button class="${cls}" data-ses="${esc(btn.href.split('/').pop())}">${esc(btn.label)}</button>`;
  if (btn.url) return `<a class="${cls}" href="${esc(btn.url)}" target="_blank" rel="noopener">${esc(btn.label)}</a>`;
  return btn.href ? `<a class="${cls}" href="/${esc(btn.href)}">${esc(btn.label)}</a>` : ''; }
function renderNeeds() { const L = needsList(), clearable = L.filter(n => n.ack);
  $('#needList').innerHTML = (L.length ? `<div class="needbar"><span>${L.length} item${L.length === 1 ? '' : 's'} · the same list as Today in the app</span>${clearable.length ? `<button class="btn sm ghost" data-ackall>Clear all</button>` : ''}</div>` : '')
    + (L.length ? L.map(n => `<div class="item need-i l${n.level}"><div class="h">${esc(n.title)}</div><div class="b">${esc(n.text)}</div>
    ${(n.incidents || []).length ? `<div class="nincs">${n.incidents.map(i => `<div class="ni"><span class="pill p-${esc(String(i.severity || '').toLowerCase())}">${esc(i.severity)}</span><span class="mono">#${esc(i.id)}</span><span class="ell">${esc(i.title)}</span><button class="btn sm" data-investigate="${esc(i.id)}">Investigate</button></div>`).join('')}${n.more ? `<div class="muted" style="font-size:11.5px">and ${n.more} more in the Incidents tab</div>` : ''}</div>` : ''}
    <div class="act">${needAct(n.primary, n, true)}${needAct(n.secondary, n)}${n.fixable ? `<span class="muted" style="font-size:12px">${Me.can('admin') ? 'Fix it in Setup → Agent permissions' : 'An admin can fix this in Setup'}</span>` : ''}${n.ack ? `<button class="btn sm ghost" data-ack="${esc(n.ack)}">${n.kind === 'threat' ? 'Mark handled' : 'Dismiss'}</button>` : ''}</div></div>`).join('')
    : '<div class="empty">Nothing needs you right now. Dismissed items come back only if something new happens.</div>'); renderKpis(); }
const AGC = { none: ['var(--red-ink)', 'red'], working: ['var(--blue)', 'blue'], needs_you: ['var(--amber)', 'amber'], report: ['var(--green)', 'green'], failed: ['var(--red-ink)', 'red'] };
function agentTag(i) { const a = i.agent || { k: (i.covered_by || []).length ? 'working' : 'none', label: (i.covered_by || []).length ? 'Agent investigating' : 'No agent yet' }; const [col, dot] = a.why ? ['var(--amber)', 'amber'] : AGC[a.k] || AGC.none;
  return `<span style="margin-left:auto;display:inline-flex;align-items:center;gap:6px;color:${col}"><span class="dot ${dot}${a.k === 'working' ? ' pulse' : ''}"></span>${esc(a.label)}</span>`; }
const INCF = { sev: [['all', 'Any severity'], ['high', 'High'], ['medium', 'Medium'], ['low', 'Low'], ['informational', 'Informational']],
  st: [['all', 'Any agent status'], ['none', 'No agent yet'], ['working', 'Agent investigating'], ['needs_you', 'Waiting for you'], ['report', 'Report ready'], ['failed', 'Could not finish']],
  age: [['all', 'Any age'], ['24', 'Last 24 hours'], ['72', 'Last 3 days'], ['168', 'Last 7 days']] };
M.incFilter = M.incFilter || { sev: 'all', st: 'all', age: 'all' };
function incFilterBar(shown, total) { const f = M.incFilter, sel = (k) => `<select data-incf="${k}">${INCF[k].map(([v, t]) => `<option value="${v}" ${f[k] === v ? 'selected' : ''}>${t}</option>`).join('')}</select>`;
  const on = f.sev !== 'all' || f.st !== 'all' || f.age !== 'all';
  return `<div class="incf">${sel('sev')}${sel('st')}${sel('age')}<div class="incf-n">${on ? `Showing ${shown} of ${total} · <a href="#" data-incf-clear>Clear filters</a>` : `${total} active incident${total === 1 ? '' : 's'}`}</div></div>`; }
document.addEventListener('click', async e => { const a = e.target.closest('[data-ack],[data-ackall]'); if (!a) return; e.preventDefault(); e.stopPropagation(); a.disabled = true;
  await postJ('/api/app/ack', a.dataset.ack ? { key: a.dataset.ack } : { keys: needsList().filter(n => n.ack).map(n => n.ack) }); loadNeeds(true); }, true);
document.addEventListener('change', e => { const s = e.target.closest('[data-incf]'); if (!s) return; M.incFilter[s.dataset.incf] = s.value; renderIncoming(); if (M.state) emit('state', M.state); });
document.addEventListener('click', e => { if (!e.target.closest('[data-incf-clear]')) return; e.preventDefault(); M.incFilter = { sev: 'all', st: 'all', age: 'all' }; renderIncoming(); if (M.state) emit('state', M.state); });
function renderIncoming() { const all = U.activeIncidents(), incs = U.shownIncidents();
  $('#incList').innerHTML = incFilterBar(incs.length, all.length) + (incs.length ? incs.slice(0, 40).map(i => { const c = (i.covered_by || []).length; return `<div class="item" data-inc="${esc(i.id)}">
    <div class="h">${esc(i.title)}</div><div class="m"><span class="pill p-${esc((i.severity || 'unknown').toLowerCase())}">${esc(i.severity)}</span><span style="font-family:var(--mono)">#${esc(i.id)}</span><span>${U.ago(U.parseT(i.created_at))} ago</span>
    ${agentTag(i)}</div></div>`; }).join('')
    : `<div class="empty">${all.length ? 'No incidents match these filters.' : 'No active incidents.'}</div>`); renderKpis(); }
function renderFindings() { const S = (M.state && M.state.sessions) || [];
  $('#findList').innerHTML = S.length ? S.slice(0, 30).map(s => `<div class="item" data-ses="${esc(s.id)}"><div class="h">${esc(s.playbook)}</div>
    <div class="m"><span class="pill h-${s.health || 'running'}">${HL[s.health] || 'Running'}</span><span>${U.dayLbl(U.parseT(s.created_at))} ${U.hhmm(U.parseT(s.created_at))}</span><span>${s.agents.length} agent runs</span></div>
    <div class="b">${esc(U.headline(s.summary_head).slice(0, 150))}</div></div>`).join('') : '<div class="empty">No finished sessions yet.</div>'; renderKpis(); }
function renderSessions() { const sel = $('#ses'); if (sel.options.length) return; sel.innerHTML = ((M.state && M.state.sessions) || []).map(s => `<option value="${s.id}">${esc(s.playbook)} · ${U.dayLbl(U.parseT(s.created_at))} ${U.hhmm(U.parseT(s.created_at))}</option>`).join('');
  const d = C.defaultSession(); if (d) sel.value = d; }
function setTab(t, user) { tab = t; if (user) userPickedTab = true; document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === t)); document.querySelectorAll('.pane').forEach(p => p.classList.toggle('on', p.dataset.pane === t)); }
function idleLine() { const n = nextRun(), u = U.uncovered().length; const parts = []; if (u) parts.push(u + ' incidents waiting for an agent'); else parts.push('All quiet');
  if (paused()) parts.push(paused().text); if (n) parts.push('next: ' + M.agents[n.k].short + ' at ' + hm(n.h)); return parts.join(' · '); }
function focusCard(k) { const A = M.agents[k]; const st = A.live || {}; const team = (M.teams[A.team] || {}).name || A.team;
  $('#focus').innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center"><span class="team" style="color:color-mix(in srgb,${colOf(k)} var(--keep,62%),var(--ink))">${esc(team).toUpperCase()}</span><button class="lnk" data-home>Close</button></div>
  <div class="n">${esc(A.name)}</div><div class="muted" style="font-size:12.5px">Works with the ${esc((A.human || '').toLowerCase())}</div>
  <div class="kv"><span>Now</span><span>${esc(A.st)}${A.step ? ': ' + esc(A.step) : ''}</span><span>Playbooks</span><span>${esc(((A.live && A.live.playbooks) || [A.playbook]).filter(Boolean).join(', ') || 'n/a')}</span><span>Schedule</span><span>${esc(A.schedule || 'n/a')}</span>
  <span>Runs</span><span>${st.runs_total ?? 0}${st.started_at ? ' · last ' + U.dayLbl(U.parseT(st.started_at)) + ' ' + U.hhmm(U.parseT(st.started_at)) : ''}</span>${A.tools ? `<span>Tool calls</span><span>${A.tools} this session</span>` : ''}</div>
  <div class="muted" data-min="analyst" style="font-size:11.5px;margin:12px 0 6px;letter-spacing:.06em">RUN NOW</div><div class="row runrow">${runButtons(A)}${st.session ? `<button class="btn" data-ses="${esc(st.session)}">Last session</button>` : ''}</div>`;
  $('#focus').classList.add('on'); if (!TASKS) loadTasks().then(() => { if (M.focused === k) focusCard(k); }); }

/* ---------- readers ---------- */
function openReader(html) { $('#reader').classList.remove('wide'); $('#reader').innerHTML = html; $('#reader').classList.add('on'); $('#scrim').classList.add('on'); }
const closeReader = () => { $('#reader').classList.remove('on', 'wide'); $('#scrim').classList.remove('on'); };
async function openSession(id) {
  const [d, b] = await Promise.all([fetch('/api/sessions/' + id).then(r => r.json()), fetch('/api/app/results/' + id).then(r => r.json()).catch(() => null)]); const s = d.session;
  const v = b && b.verdict, vc = v ? (/true/i.test(v.label) ? 'tp' : /false|benign/i.test(v.label) ? 'fp' : 'other') : '';
  const vt = v ? (vc === 'tp' ? 'A real threat. Work through the steps below.' : vc === 'fp' ? 'Not malicious. Nothing to fix; the notes explain why.' : 'Review the evidence below.') : '';
  const li = arr => arr.map(f => `<li><b>${esc(f.title)}</b>${f.detail ? '. ' + esc(f.detail) : ''}</li>`).join('');
  openReader(`<button class="btn x" data-close>Close</button><div class="rd-k">${esc(s.playbook || '')}</div>
  <div class="rd-t">${esc(b ? b.title : s.title)}</div>
  <div class="rd-m"><span class="pill h-${s.health}">${esc(HL[s.health] || s.health || 'Running')}</span>
    <span>${U.dayLbl(U.parseT(s.created_at))} ${U.hhmm(U.parseT(s.created_at))} to ${U.hhmm(U.parseT(s.updated_at))} ${esc(M.profile.tz_name)}</span>${b && b.agents.length ? `<span>${esc(b.agents.join(', '))}</span>` : ''}</div>
  <div class="rd-acts"><a class="btn primary" href="/#/results/${esc(id)}">Open in the app (tick off steps)</a><button class="btn" data-dvprint>Export PDF</button><button class="btn" data-replay="${id}">Replay</button>${s.raw && s.raw.webUrl ? `<a class="btn" href="${esc(s.raw.webUrl)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}</div>
  ${b && b.running ? '<div class="rd-v other"><b>Still running</b><span>The verdict and steps appear when the agents finish.</span></div>' : ''}
  ${v ? `<div class="rd-v ${vc}"><div><b>${esc(v.label)}</b>${v.confidence ? `<small>${esc(v.confidence)} confidence</small>` : ''}</div><span>${vt}</span></div>` : ''}
  ${b && b.problem ? `<div class="rd-v bad"><b>Didn't complete</b><span>${esc(b.problem)}</span></div>` : ''}
  ${b && b.headline ? `<p class="rd-lead">${esc(b.headline)}</p>` : ''}
  ${b && b.actions.length ? `<div class="rd-h">What to do · ${b.actions.length}</div><div class="legend"><span><span class="asset a-device">asset name</span></span><span><span class="asset crown">👑 crown jewel</span></span><span><span class="bang">!</span>critical step, do first</span></div><ol class="rd-steps">${b.actions.map(a => `<li class="${a.todo_status !== 'open' ? 'done' : ''} ${a.critical && a.todo_status === 'open' ? 'crit' : ''}"><b>${a.critical && a.todo_status === 'open' ? `<span class="bang" title="Critical: ${esc(a.critical)}">!</span>` : ''}${b.running ? esc(a.title) : `<a href="/#/todo/${esc(a.todo)}">${esc(a.title)}</a>`}</b>${a.critical && a.todo_status === 'open' ? `<span class="whyc">Critical: ${esc(a.critical)}</span>` : ''}${a.detail ? `<span>${esc(a.detail)}</span>` : ''}<em>${esc(a.owner)}${a.todo_status !== 'open' ? ' · ' + (a.todo_status === 'done' ? 'done' : 'not needed') : ''}</em></li>`).join('')}</ol>` : ''}
  ${b && b.findings.length ? `<div class="rd-h">What the agents found</div><ul class="rd-list">${li(b.findings)}</ul>` : ''}
  ${b && b.risks.length ? `<div class="rd-h">Risks to keep in mind</div><ul class="rd-list">${li(b.risks)}</ul>` : ''}
  ${d.outputs.length ? `<div class="rd-h">Full agent reports</div><div class="rd-tabs">${d.outputs.map((o, i) => `<button class="btn sm" data-out="${esc(o.path)}" data-sid="${id}">${esc(o.path.split('/').pop().replace(/\.md$/, '').replace(/[-_]/g, ' '))}</button>`).join('')}</div><div id="rdTxt" class="md rd-md"><span class="muted">Choose a report to read it here.</span></div>` : ''}`); MD.decorate($('#reader')); }
async function readOut(id, path) { const d = await fetch('/api/sessions/' + id + '/output?path=' + encodeURIComponent(path)).then(r => r.json());
  document.querySelectorAll('.rd-tabs .btn').forEach(x => x.classList.toggle('on', x.dataset.out === path));
  $('#rdTxt').innerHTML = d.text ? MD.render(d.text) : '<span class="muted">This output can only be opened in Defender.</span>'; MD.markCritical($('#rdTxt')); MD.decorate($('#rdTxt')); }
function openIncident(id) { const i = ((M.state && M.state.incidents) || []).find(x => String(x.id) === String(id)); if (!i) return; const c = (i.covered_by || []).length;
  openReader(`<button class="btn x" data-close>Close</button><div class="muted" style="font-size:11px;font-weight:700;letter-spacing:.18em">INCIDENT #${esc(i.id)}</div>
  <div style="font-size:20px;font-weight:700;margin:6px 0 10px">${esc(i.title)}</div>
  <div style="display:flex;gap:10px;align-items:center;font-size:13px;color:var(--ink2);flex-wrap:wrap"><span class="pill p-${esc((i.severity || '').toLowerCase())}">${esc(i.severity)}</span>
  <span>Created ${U.dayLbl(U.parseT(i.created_at))} ${U.hhmm(U.parseT(i.created_at))} ${esc(M.profile.tz_name)} · ${U.ago(U.parseT(i.created_at))} ago</span>
  ${agentTag(i).replace('margin-left:auto;', '')}</div>
  <div class="muted" style="font-size:13px;margin-top:10px">${(i.agent || {}).why ? esc(i.agent.why) : { none: 'No agent has looked at this yet.', working: 'An agent is investigating this now. The report appears here when it is done.', needs_you: 'The agent paused and needs an answer from you in Defender.', report: 'The agent finished. Read its report, then close or act on the incident in Defender: the agent does not close incidents.', failed: 'The agent stopped before it finished. Run it again, or investigate in Defender.' }[(i.agent || {}).k || (c ? 'working' : 'none')]}</div>
  <div style="display:flex;gap:8px;margin-top:16px">${(i.agent || {}).sid ? `<button class="btn primary" data-ses="${esc(i.agent.sid)}">${i.agent.k === 'working' ? 'Follow the agent' : i.agent.k === 'needs_you' ? 'See what it needs' : "Read the agent's report"}</button>` : ''}<button class="btn ${(i.agent || {}).sid ? '' : 'primary'}" data-investigate="${esc(i.id)}">${(i.agent || {}).sid ? 'Investigate again' : 'Investigate now'}</button>${i.url ? `<a class="btn" href="${esc(i.url)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}</div>`); }


/* ---------- response times (MTTD, MTTA, MTTR) ---------- */
const RT = [['mttd', 'MTTD', 'Mean time to detect', 'First malicious activity in the alerts until Defender opened the incident.'],
  ['mtta', 'MTTA', 'Mean time to acknowledge', 'Incident opened until an agent picked it up (watchdog or by hand).'],
  ['mttr', 'MTTR', 'Mean time to resolve', 'Incident opened until it was resolved in Defender.']];
const fmtMin = m => m == null ? '–' : m < 1 ? '<1 min' : m < 60 ? Math.round(m) + ' min' : m < 2880 ? (m / 60).toFixed(1) + ' h' : (m / 1440).toFixed(1) + ' d';
function rtTrend(x) { if (x.avg_min == null || x.prev_avg_min == null) return ''; const d = x.avg_min - x.prev_avg_min; if (Math.abs(d) < .05 * x.prev_avg_min) return '<span class="rt-tr same">→ same as week before</span>';
  return `<span class="rt-tr ${d < 0 ? 'good' : 'bad'}">${d < 0 ? '↓' : '↑'} from ${fmtMin(x.prev_avg_min)}</span>`; }
function renderRT() { const m = M.state && M.state.metrics; let el = $('#rtChip'); if (!m) return;
  if (!el) { el = document.createElement('button'); el.id = 'rtChip'; el.className = 'panel'; el.title = 'Response times over the last 7 days. Click for the Data view.'; el.onclick = () => dataView(); document.body.appendChild(el); }
  el.innerHTML = RT.map(([k, s]) => `<span class="rt-i"><b>${s}</b><span>${fmtMin(m[k].avg_min)}</span></span>`).join('') + `<span class="rt-w">last ${m.days} days</span>`; }
function rtSection() { const m = M.state && M.state.metrics; if (!m) return '';
  return `<div class="rd-h">Response times · last ${m.days} days · ${m.incidents} incident${m.incidents === 1 ? '' : 's'} opened</div><div class="dv-kpis rt3">${RT.map(([k, s, long, def]) => { const x = m[k];
    return `<div><span class="rt-k">${s} · ${long}</span><b>${fmtMin(x.avg_min)}</b><span>${x.n ? `median ${fmtMin(x.median_min)} · ${x.n} incident${x.n === 1 ? '' : 's'}` : k === 'mttr' ? 'No incident resolved in this window' : 'No data in this window'}</span>${rtTrend(x)}<span class="rt-def">${def}</span></div>`; }).join('')}</div>`; }
on('state', () => renderRT());

/* ---------- data view: the same facts the scene draws, as tables (printable) ---------- */
const OUTC = { clean: ['#3DDC84', 'Completed'], issues: ['#FFB020', 'Results to review'], failed: ['#FF4D5E', "Didn't complete"], running: ['#4DA3FF', 'Running'] };
function dataView() { const c = (M.state && M.state.counters) || {}, unc = U.uncovered(), all = U.activeIncidents(), incs = U.shownIncidents(), W_ = window.World;
  const tone = W_ ? W_.tone(M, U) : 'ok', toneTxt = { ok: 'Every incident has an agent and nothing waits on a person.', attention: 'Some incidents have no agent.', urgent: 'A person is needed: an agent is waiting or a high incident has no agent.' }[tone];
  const f = M.incFilter || {}, filtered = f.sev !== 'all' || f.st !== 'all' || f.age !== 'all';
  const ageOf = i => { const h = (Date.now() - Date.parse(i.created_at)) / 36e5; return h < 1 ? Math.max(1, Math.round(h * 60)) + ' min' : h < 48 ? Math.round(h) + ' h' : Math.round(h / 24) + ' d'; };
  const agentRows = M.order.map(k => { const A = M.agents[k], l = A.live || {}, hist = (l.history || []).slice(0, 10), nx = W_ ? W_.nextRun(A, U) : null;
    const st = A.st === 'working' ? 'Working' : A.st === 'blocked' ? 'Blocked' : A.st === 'done' ? 'Report in' : 'Idle';
    const ok = hist.filter(r => r.h === 'clean').length, bad = hist.filter(r => r.h === 'failed').length;
    return `<tr><td><b>${esc(A.name)}</b><div class="dv-s">${esc((M.teams[A.team] || {}).name || A.team)}</div></td><td>${st}</td><td class="n">${l.runs_7d || 0}</td>
      <td>${hist.length ? `<div class="dv-runs">${hist.map(r => `<span class="dv-run" data-ses="${esc(r.session)}" title="${esc((OUTC[r.h] || ['', r.h])[1])} · ${esc(U.dayLbl(U.parseT(r.t)))} ${U.hhmm(U.parseT(r.t))}" style="background:${(OUTC[r.h] || ['#888'])[0]}"></span>`).join('')}</div><div class="dv-s">${[[ok, 'completed'], [hist.filter(r => r.h === 'issues').length, 'results to review'], [bad, "didn't complete"], [hist.filter(r => r.h === 'running').length, 'running']].filter(([n]) => n).map(([n, t]) => n + ' ' + t).join(' · ')}</div>` : '<span class="dv-s">No runs yet</span>'}</td>
      <td class="n">${l.open_steps || 0}</td><td>${nx ? esc(nx) : `<span class="dv-s">${(A.slots || []).length && paused() ? paused().label : 'Not scheduled'}</span>`}</td></tr>`; }).join('');
  const incRows = incs.map(i => { const a = W_ ? W_.agentOf(i) : { k: 'none', label: '' }, col = W_ ? (W_.incident[a.k] || W_.incident.none)[0] : '#888';
    return `<tr data-inc="${esc(i.id)}" class="dv-click"><td class="n">#${esc(i.id)}</td><td>${esc(i.title)}</td><td><span class="pill p-${esc(String(i.severity || '').toLowerCase())}">${esc(i.severity)}</span></td><td>${ageOf(i)}</td><td><span class="dv-dot" style="background:${col}"></span>${esc(a.label)}</td></tr>`; }).join('');
  openReader(`<button class="btn x" data-close>Close</button><div class="rd-k">Data view · ${esc(M.profile.account || '')} · ${new Date().toLocaleString(undefined, { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</div>
  <div class="rd-t">What the agents are doing</div>
  <div class="rd-acts"><button class="btn" data-dvprint>Export PDF</button><a class="btn" href="/#/today">Open Today in the app</a></div>
  <div class="dv-kpis"><div><b>${c.running || 0}</b><span>agent runs in progress</span></div><div><b>${c.needs_input || 0}</b><span>waiting for you</span></div><div><b>${unc.length}</b><span>incidents with no agent</span></div><div><b>${all.length}</b><span>active incidents</span></div></div>
  <div class="rd-v ${tone === 'ok' ? 'fp' : tone === 'urgent' ? 'tp' : 'other'}"><span>${toneTxt}</span></div>
  ${rtSection()}
  <div class="rd-h">Agents</div><div class="tblw"><table class="dv"><tr><th>Agent</th><th>Now</th><th class="n">Runs this week</th><th>Last 10 runs (newest on the right)</th><th class="n">Open steps</th><th>Next run</th></tr>${agentRows}</table></div>
  <div class="dv-legend">${Object.values(OUTC).map(([c2, t]) => `<span><span class="dv-run" style="background:${c2}"></span>${t}</span>`).join('')}<span>Click a square to open that run's report.</span></div>
  <div class="rd-h">Incidents${filtered ? ` · filtered: showing ${incs.length} of ${all.length}` : ''}</div>
  ${incs.length ? `<div class="tblw"><table class="dv"><tr><th class="n">ID</th><th>Incident</th><th>Severity</th><th>Age</th><th>Agents</th></tr>${incRows}</table></div>` : '<div class="dv-s">No incidents match.</div>'}`);
  $('#reader').classList.add('wide'); MD.decorate($('#reader')); }
document.addEventListener('click', e => { if (e.target.closest('#dataBtn')) { e.preventDefault(); dataView(); } if (e.target.closest('[data-dvprint]')) { const done = () => document.body.classList.remove('printing-reader'); addEventListener('afterprint', done, { once: true }); document.body.classList.add('printing-reader'); window.print(); } });
addEventListener('keydown', e => { if (/input|textarea|select/i.test(e.target.tagName)) return; if ((e.key === 'd' || e.key === 'D') && !e.metaKey && !e.ctrlKey) dataView(); });

Object.assign(C, { openSession, openIncident, closeReader, caption, dataView });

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
  if (e.code === 'Space') { e.preventDefault(); C.togglePlay(); }
  else if (k === 'b') C.brief(); else if (k === 'w') C.setSetting('wall', !M.settings.wall); else if (k === 't') cycleTheme();
  else if (k === 'escape') { if ($('#reader').classList.contains('on')) closeReader(); else if (M.focused) C.home(); else toggleMenu(false); } });
function cycleTheme() { if (THEMES.length < 2) return; const i = THEMES.findIndex(t => t.id === M.themeId); C.switchTheme(THEMES[(i + 1) % THEMES.length].id); }

/* ---------- engine events ---------- */
async function loadOnboarding() { try { ONB = await fetch('/api/onboarding').then(r => r.json()); } catch (e) { ONB = null; } renderNeeds(); }
on('ready', async ({ health, themes }) => { $('#meRow').innerHTML = Me.chip(); $('#meRow').style.display = Me.mode === 'local' ? 'none' : 'block'; THEMES = themes || []; applyLayout(); await loadOnboarding(); loadAuto();
  $('#themeSel').innerHTML = THEMES.map(t => `<option value="${t.id}" ${t.id === M.themeId ? 'selected' : ''}>${esc(t.name)}</option>`).join('');
  $('#acct').textContent = (M.profile.account || '') + (M.profile.subtitle ? ' · ' + M.profile.subtitle : ''); $('#bootSub').textContent = $('#acct').textContent + ' · agentic SOC command view';
  const st = M.state, incs = U.activeIncidents(), unc = U.uncovered().length, okP = health.collector && health.collector.last_poll && !health.collector.last_error;
  const L = [['Perception link', okP ? 'ONLINE' : 'CHECK', okP], ['Agents in roster', String(M.order.length), true], ['Agent permissions', ONB ? (ONB.ok ? 'COMPLETE' : ONB.ok === false ? 'NEED FIX' : 'CHECK') : 'CHECK', !!(ONB && ONB.ok)],
    ['Active incidents', String(incs.length), true], ['Incidents without an agent', String(unc), !unc], ['Sessions not clean', String(st.counters.not_clean), !st.counters.not_clean]];
  const box = $('#bootLines'); for (const [k, v, ok] of L) { if (!document.body.contains(box)) break; const d = document.createElement('div'); d.className = 'ln'; box.appendChild(d); const full = k + ' ' + '.'.repeat(Math.max(3, 36 - k.length)) + ' ';
    await new Promise(r => { let i = 0; const t = setInterval(() => { i += 3; d.textContent = full.slice(0, i); if (i >= full.length) { clearInterval(t); d.innerHTML = esc(full) + `<span class="${ok ? 'ok' : 'warn'}">${esc(v)}</span>`; r(); } }, U.reduced ? 0 : 14); }); }
  const en = $('#enter'); if (en) en.classList.add('on'); });
on('boot_error', () => { $('#bootLines').innerHTML = '<div class="ln warn">Cannot reach the cockpit service.</div>'; });
on('state', () => { renderIncoming(); loadNeeds(); renderNeeds(); renderFindings(); renderSessions(); if (!userPickedTab) setTab(needsList().length ? 'needs' : 'incidents'); });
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
on('needs', () => { loadNeeds(true); if (!userPickedTab) setTab('needs'); });
const DONE = { clean: 'finished', issues: 'finished: results to review', failed_inside: 'did not finish', failed: 'did not finish' };
let noteT; const noteOff = ms => { clearTimeout(noteT); noteT = setTimeout(() => $('#note').classList.remove('on'), ms); };
on('mission_done', v => { if (M.fastForward) return; if (v.mode !== 'replay') $('#cap').classList.add('off'); const N = $('#note'), what = (M.mission && M.mission.playbook) || 'Agent run', title = `${what} ${DONE[v.health] || 'finished'}`;
  logLine(Date.now(), { clean: '#34D399', issues: '#FFC46B' }[v.health] || '#FF6B7A', title);
  N.innerHTML = `<div class="nk"><span>${esc(title)}${v.mode === 'replay' ? ' <span class="tag">REPLAY</span>' : ''}</span><button class="nx" aria-label="Dismiss">✕</button></div><div class="nt">${esc(v.headline)}</div>
  <div class="na">${v.session ? `<button class="lnk" data-ses="${esc(v.session)}">Open the report</button>` : ''}${v.url ? `<a class="lnk" href="${esc(v.url)}" target="_blank" rel="noopener">Open in Defender</a>` : ''}</div>`;
  N.className = 'panel ' + (v.health || 'clean'); void N.offsetWidth; N.classList.add('on'); noteOff(10000); N.onmouseenter = () => clearTimeout(noteT); N.onmouseleave = () => noteOff(4000);
  N.querySelector('.nx').onclick = () => N.classList.remove('on'); });
on('focus', p => { if (M.settings.wall) C.setSetting('wall', false); focusCard(p.agent); }); on('home', () => $('#focus').classList.remove('on'));
on('settings', () => applyLayout());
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
