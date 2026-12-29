/* Schedule editor: one card per Perception playbook. Used by the setup wizard (review step) and the Schedule page.
   ScheduleEditor.mount(el, { plan, mode: 'wizard' | 'page', onChange(plan) })                                       */
(function () {
  'use strict';
  const RO = !!window.Me && !Me.can('admin');      // the server refuses changes from anyone else; here they are read-only
  const DAYN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const SEV = ['high', 'medium', 'low', 'informational'];
  const GROUPS = [
    ['Investigate what nobody picked up', ['investigate-incident', 'triage-security-copilot'], '🚨',
     'Incidents nobody has picked up get an agent and a verdict, by the rules below. One assigned to a person in Defender is left to them, unless it names a crown jewel.'],
    ['Watch the threat actors that target us', ['proactive-protection', 'analyze-article'], '🎯',
     'Each run answers "are we protected?" for one actor or tool you track, and hands your detection engineers drafted detections ready to deploy.'],
    ['Find and fix exposure', ['prioritize-posture', 'run-reconnaissance'], '🧭',
     'A prioritised list of what to fix first, and the attack paths an attacker could use through your Azure.'],
    ['Harden identities', ['assess-identity-risk', 'phishing-resistant-authentication', 'threat-informed-posture-hardening'], '🪪',
     'Risky identities and phishing-prone admin sign-ins found, with Conditional Access fixes proposed for your approval.'],
    ['Test our websites', ['red-web-pentest', 'find-fix-web-app-security-risks'], '🌐',
     'Scheduled penetration tests of your verified websites inside agreed test windows.'],
  ];
  const STATUS = { ready: ['Ready', 'ok'], needs_input: ['Needs your input', 'warn'], needs_setup: ['Needs setup in Perception', 'warn'], off: ['Off', 'off'] };
  const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
  const post = (u, b) => fetch(u, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Cockpit': '1' }, body: JSON.stringify(b) }).then(r => r.json());
  const get = u => fetch(u).then(r => r.json());

  function freqOf(e, work) {
    const w = e.when || {}, d = (w.days || []).slice().sort().join(','), every = +w.every_weeks || 1;
    if (every === 4) return 'monthly';
    if (every === 2) return 'fortnightly';
    if ((w.days || []).length === 1) return 'weekly';
    if (d === work.slice().sort().join(',')) return 'workdays';
    return 'days';
  }
  const itemLabel = it => it.name || it.label || it.domain || it.url || (it.subscription_id ? it.subscription_id.slice(0, 8) : '?');

  function mount(el, opts) {
    let gopen = new Set();
    let plan = opts.plan, open = new Set(), dirty = false, preview = {}, busy = false, msg = '', results = {}, chosen = new Set();
    const mode = opts.mode || 'page';
    const keep = () => ({ contracts: plan.contracts, month: plan.month });
    const byU = () => Object.fromEntries(plan.playbooks.map(e => [e.unique, e]));

    async function changed(e) {
      e.suggested = false; dirty = true;
      plan = { ...(await post('/api/schedule/evaluate', { plan })), ...keep() };
      if (opts.onChange) opts.onChange(plan);
      render();
    }
    async function save() {
      busy = true; render();
      const r = await post('/api/schedule', { plan });
      busy = false;
      if (r.error) { msg = 'Not saved: ' + (r.detail || r.error); } else { plan = { ...r, ...keep() }; if (plan.month) plan.month.budget_usd = plan.budget_usd; dirty = false; msg = 'Saved. The scheduler uses this from now on.'; loadPreview(); }
      render();
    }
    async function loadPreview() { if (mode !== 'page') return; try { preview = await get('/api/schedule/preview'); render(); } catch (e) { } }

    /* what is left of the budget, also while a new amount is being typed */
    const usd = v => '$' + (v > 0 && v < 10 && v % 1 ? v.toFixed(2) : Math.round(v).toLocaleString());
    const left = () => plan.budget_usd == null || !plan.month ? Infinity : Math.max(0, plan.budget_usd - plan.month.used_usd);
    const waits = e => e.enabled && e.mode !== 'manual' && e.price_usd > left() + 1e-6;

    function head() {
      const c = plan.counts || {}, est = plan.estimate || {}, by = byU();
      const goalsOn = GROUPS.filter(g => g[1].some(u => by[u] && by[u].enabled)).length, goalsAll = GROUPS.filter(g => g[1].some(u => by[u])).length;
      const waiting = (c.needs_input || 0) + (c.needs_setup || 0), over = plan.budget_usd != null && est.cost_per_month_usd > plan.budget_usd;
      const auto = plan.playbooks.filter(e => e.enabled && e.mode !== 'manual'), held = auto.filter(waits), out = auto.length > 0 && held.length === auto.length;
      return `<div class="se-head">
        <div class="se-kpi"><b>${goalsOn} of ${goalsAll}</b><span>goals on</span></div>
        ${waiting ? `<div class="se-kpi warn"><b>${waiting}</b><span>waiting for you</span></div>` : ''}
        <div class="se-kpi"><b>~${Math.round(est.sessions_per_week ?? 0)}</b><span>agent runs a week</span></div>
        <div class="se-kpi ${over ? 'warn' : ''}"><b>~$${Number(est.cost_per_month_usd || 0).toLocaleString()}</b><span>expected a month${over ? ' · over budget: automatic runs would stop before the month ends' : ''}</span></div>
        ${plan.month ? `<div class="se-kpi ${held.length ? 'warn' : ''}"><b>~${usd(plan.month.used_usd)}</b><span>used so far this month</span></div>` : ''}
        <label class="se-kpi se-cap"><span>Monthly budget ($)</span><input type="number" min="0" step="100" placeholder="no limit" value="${plan.budget_usd ?? ''}" data-budget></label>
        <label class="se-kpi se-cap"><span>Daily limit (runs)</span><input type="number" min="1" max="200" value="${plan.daily_cap || 6}" data-cap></label>
      </div><div class="se-assume">When the monthly budget is used up, automatic runs stop until next month; people can still start runs. Runs that Perception starts by itself count too, but the cockpit cannot stop those. The daily limit counts every run started here, by people too. Costs are estimates, and your invoice can be higher. ${esc(est.assumption || '')}. Times are ${esc(plan.tz_name || '')}.</div>${out ? `<div class="se-need se-limit">This month's budget is used up: nothing here starts by itself until ${esc(plan.month.resets || 'next month')}, unless you raise it.</div>` : held.length ? `<div class="se-need se-limit">${usd(left())} of this month's budget is left. That is less than one run of ${esc(held.map(e => e.playbook).join(', ').replace(/, ([^,]*)$/, ' or $1'))} costs, so ${held.length === 1 ? 'it waits' : 'they wait'} until ${esc(plan.month.resets || 'next month')}, unless you raise it. The rest carries on.</div>` : ''}${plan.limit_note ? `<div class="se-need se-limit">${esc(plan.limit_note)}</div>` : ''}`;
    }

    function whenEditor(e) {
      const work = plan.workdays || [1, 2, 3, 4, 5], w = e.when || {}, f = chosen.has(e.unique) && +w.every_weeks === 1 ? 'days' : freqOf(e, work);
      const opt = (v, t) => `<option value="${v}" ${f === v ? 'selected' : ''}>${t}</option>`;
      return `<div class="se-row"><label>How often</label><select data-freq="${esc(e.unique)}">${opt('workdays', 'Every working day')}${opt('days', 'On the days I choose')}${opt('weekly', 'Once a week')}${opt('fortnightly', 'Every two weeks')}${opt('monthly', 'Every four weeks')}</select>
        <label>at</label><input type="time" value="${esc(w.time || '09:00')}" data-time="${esc(e.unique)}"></div>
        <div class="se-row"><label>Days</label><div class="se-chips">${DAYN.map((d, i) => `<button class="se-chip ${(w.days || []).includes(i) ? 'on' : ''}" data-day="${e.unique}:${i}">${d}</button>`).join('')}</div></div>`;
    }

    function rulesEditor(e) {
      const r = e.rules || {}, inv = e.unique === 'investigate-incident';
      const chips = (field, vals) => `<div class="se-chips">${SEV.map(s => `<button class="se-chip ${(vals || []).includes(s) ? 'on' : ''}" data-sev="${e.unique}:${field}:${s}">${s}</button>`).join('')}</div>`;
      return `<div class="se-row"><label>${inv ? 'Incidents' : 'Alerts in incidents'} with severity</label>${chips('severities', r.severities)}</div>
        ${inv ? `<div class="se-row"><label>Outside business hours</label>${chips('after_hours_severities', r.after_hours_severities ?? r.severities)}${(r.after_hours_severities ?? r.severities ?? []).length ? '' : '<span class="se-dim">none: they wait until business hours</span>'}</div>
        <div class="se-row"><label>At most</label><input type="number" min="0" max="500" value="${r.max_per_day || 0}" data-rule="${e.unique}:max_per_day"> <span class="se-dim">a day (0 = no limit). High severity and crown jewels are never held back by this.</span></div>` : ''}
        <div class="se-row"><label>Start after no agent for</label><input type="number" min="1" max="240" value="${r.after_min ?? 15}" data-rule="${e.unique}:after_min"> <span class="se-dim">minutes</span>
        ${!inv ? `<label>max alerts per incident</label><input type="number" min="1" max="20" value="${r.max_alerts_per_incident ?? 5}" data-rule="${e.unique}:max_alerts_per_incident">` : ''}</div>
        ${inv ? `<div class="se-row"><label>From these sources</label><div class="se-chips">${(e.source_names || []).map(([k, n]) => `<button class="se-chip ${(r.sources || []).includes(k) ? 'on' : ''}" aria-pressed="${(r.sources || []).includes(k)}" data-src="${e.unique}:${k}">${esc(n)}</button>`).join('')}</div>${(r.sources || []).length ? '' : '<span class="se-dim">none: nothing is investigated automatically</span>'}</div>
        <div class="se-row"><span class="se-dim">${(r.sources || []).includes('sentinel') ? 'Microsoft Sentinel only works when its workspace is Active in Defender → Settings → Microsoft Defender → Permissions and roles → Manage workspaces. Being connected to Defender is not enough.' : 'Incidents with only Microsoft Sentinel alerts are not investigated automatically. Select it once the agent can read the workspace.'}</span></div>
        <div class="se-row"><label>Always investigate (crown jewels)</label><input type="text" placeholder="dc01, ceo@contoso.com, tag:Tier0" value="${esc((r.crown_jewels || []).join(', '))}" data-list="${e.unique}:crown_jewels"></div>
        <div class="se-row"><label>Never investigate</label><input type="text" placeholder="lab*, tag:Test" value="${esc((r.exclusions || []).join(', '))}" data-list="${e.unique}:exclusions"></div>` : ''}`;
    }

    function itemsEditor(e) {
      const items = e.items || [];
      const list = items.length ? `<div class="se-items">${items.map((it, i) => `<span class="se-item">${it.kind === 'subscription' && it.critical ? '★ ' : ''}${esc(itemLabel(it))}${it.kind === 'identity' && it.subscription_id ? ` <i>${esc(it.subscription_id.slice(0, 8))}</i>` : ''}${it.kind === 'target' && it.every_weeks ? ` <i>${it.every_weeks > 1 ? 'every ' + it.every_weeks + ' weeks' : 'weekly'}${it.staging ? ' · staging' : ''}</i>` : ''}<button data-del="${e.unique}:${i}" aria-label="Remove">✕</button></span>`).join('')}</div>` : `<div class="se-empty">Nothing yet.</div>`;
      let add = '';
      if (e.kind === 'articles') add = `<div class="se-row"><input type="text" placeholder="Search actors and tools, e.g. Mint Sandstorm" value="${esc(results['tq:' + e.unique] || '')}" data-tq="${esc(e.unique)}"><button class="se-btn" data-tsearch="${esc(e.unique)}">Search</button></div>
        <div class="se-results" id="se-res-${e.unique}">${results[e.unique] || ''}</div>
        <div class="se-row"><button class="se-btn" data-addk="${e.unique}:cves">+ Newest actively exploited CVE</button><button class="se-btn" data-addk="${e.unique}:newest">+ Newest Microsoft threat intelligence</button></div>
        <div class="se-row"><input type="text" placeholder="Or an article URL (allowlisted sources only)" data-url="${esc(e.unique)}"><button class="se-btn" data-addurl="${esc(e.unique)}">Add URL</button></div>`;
      if (e.kind === 'subscriptions') add = `<div class="se-row"><button class="se-btn" data-subs="${esc(e.unique)}">List my subscriptions</button><input type="text" placeholder="or a subscription ID" data-subid="${esc(e.unique)}"><button class="se-btn" data-addsub="${esc(e.unique)}">Add</button></div><div class="se-results" id="se-res-${e.unique}">${results[e.unique] || ''}</div>`;
      if (e.kind === 'identities') add = `<div class="se-row"><input type="text" placeholder="Subscription ID" value="${esc(results['isub:' + e.unique] || '')}" data-isub="${esc(e.unique)}"><button class="se-btn" data-ids="${esc(e.unique)}">List managed identities</button></div><div class="se-results" id="se-res-${e.unique}">${results[e.unique] || ''}</div>
        <div class="se-row"><input type="text" placeholder="or a full resource ID: /subscriptions/…/userAssignedIdentities/name" data-irid="${esc(e.unique)}"><button class="se-btn" data-addid="${esc(e.unique)}">Add</button></div>`;
      if (e.kind === 'targets') add = `<div class="se-row"><input type="text" placeholder="Verified domain, e.g. app.contoso.com (no https://)" data-dom="${esc(e.unique)}"><button class="se-btn" data-adddom="${esc(e.unique)}">Add</button></div>`;
      return `<div class="se-sub">Runs on${items.length > 1 ? e.kind === 'targets' ? ' (one per run, the most overdue first)' : ' (one per run, in turn)' : ''}</div>${list}${add}`;
    }

    function optionsEditor(e) {
      if (e.unique !== 'red-web-pentest') return '';
      const c = (plan.contracts || {})[e.unique] || {}, ins = c.inputs || [];
      const cats = (ins.find(i => i.key === 'attack-category') || {}).allowedValues || [];
      const o = e.options || {};
      return `<div class="se-sub">Test options</div>
        <div class="se-row"><label>Never test (paths or subdomains)</label><input type="text" placeholder="/admin, legacy.contoso.com" value="${esc((o.exclusions || []).join(', '))}" data-opt="${e.unique}:exclusions"></div>
        <div class="se-row"><label>Security tests</label><div class="se-chips">${cats.map(v => `<button class="se-chip ${(o.attack_categories || []).includes(v.value) ? 'on' : ''}" title="${esc(v.description)}" data-cat="${e.unique}:${v.value}">${esc(v.value)}</button>`).join('')}</div><span class="se-dim">${(o.attack_categories || []).length ? '' : 'none chosen = all tests'}</span></div>
        <div class="se-row"><label>Important steps</label><select data-auto="${esc(e.unique)}">${[['no', 'Always wait for approval (recommended)'], ['staging', 'Wait for approval, except on staging sites'], ['yes', 'Never wait for approval']].map(([v, t]) => `<option value="${v}" ${v === (o.autonomous ? 'yes' : o.autonomous_staging ? 'staging' : 'no') ? 'selected' : ''}>${t}</option>`).join('')}</select></div>`;
    }

    function card(e) {
      const [st, cls] = STATUS[e.status] || ['', ''];
      const isOpen = open.has(e.unique), c = (plan.contracts || {})[e.unique] || {};
      const items = e.items || [];
      const pv = preview[e.unique];
      return `<div class="se-card ${e.enabled ? '' : 'is-off'}">
        <div class="se-top">
          <button class="se-sw ${e.enabled ? 'on' : ''}" data-toggle="${esc(e.unique)}" aria-pressed="${!!e.enabled}" aria-label="${esc(e.playbook)} on or off"></button>
          <div class="se-title"><b>${esc(e.playbook)}</b><span class="se-pill ${cls}">${st}</span>${e.suggested ? '<span class="se-pill sug">Suggested</span>' : ''}
            <div class="se-when">${e.enabled ? esc(e.when_text) : 'Off'}${e.runs_per_week ? ` · ~${e.runs_per_week} a week` : ''}${e.price_usd ? ` · about ${usd(e.price_usd)} a run${e.price_listed ? '' : ' (Microsoft gives no price)'}${e.cost_per_month_usd ? `, ${usd(e.cost_per_month_usd)} a month` : ''}` : ''}${items.length ? ` · runs on ${esc(items.slice(0, 3).map(itemLabel).join(', '))}${items.length > 3 ? ' +' + (items.length - 3) : ''}` : ''}</div>
            ${e.status === 'needs_input' || e.status === 'needs_setup' ? `<div class="se-need">${esc(e.status_text)}</div>` : ''}
            ${e.warning ? `<div class="se-need">${esc(e.warning)}</div>` : ''}
            ${pv && e.enabled ? `<div class="se-next">${dirty ? 'Next run: shown again once you save' : waits(e) ? 'Next run: paused until the budget is raised or a new month starts' : `Next run: <b>${esc(pv.at || '')}</b> · ${esc(pv.uses || 'nothing to run on: ' + (pv.problem || ''))}`}</div>` : ''}
          </div>
          <div class="se-acts">${mode === 'page' && e.mode !== 'reactive' ? `<button class="se-btn" data-run="${esc(e.unique)}">Run now</button>` : ''}<button class="se-btn" data-open="${esc(e.unique)}">${isOpen ? RO ? 'Close' : 'Done' : RO ? 'Details' : 'Change'}</button></div>
        </div>
        ${isOpen ? `<div class="se-body">
          <p class="se-why">${esc(e.why)}${e.owner ? ` <span class="se-dim">· Reviewed by ${esc(e.owner)}</span>` : ''}</p>
          <p class="se-help">${esc(e.help)}</p>
          ${e.mode === 'reactive' ? rulesEditor(e) : e.mode === 'schedule' ? whenEditor(e) : '<p class="se-dim">Runs only when started from the cockpit.</p>'}
          ${['articles', 'subscriptions', 'identities', 'targets'].includes(e.kind) ? itemsEditor(e) : ''}
          ${optionsEditor(e)}
          ${(e.notes || []).length ? `<ul class="se-notes">${e.notes.map(n => `<li>${esc(n)}</li>`).join('')}</ul>` : ''}
          <div class="se-row se-foot">${c.url ? `<a class="se-link" href="${esc(c.url)}" target="_blank" rel="noopener">Open in Perception</a>` : ''}<button class="se-btn" data-reset="${esc(e.unique)}">Back to the suggestion</button>${e.coverage ? `<span class="se-dim">${esc(e.coverage)}</span>` : ''}</div>
        </div>` : ''}
      </div>`;
    }

    function goal(gi, title, es, icon, outcome) {
      const on = es.filter(e => e.enabled), ready = on.filter(e => e.status === 'ready'), waiting = on.filter(e => e.status === 'needs_input' || e.status === 'needs_setup');
      const state = !on.length ? ['Off', 'off'] : waiting.length ? ['Needs you', 'warn'] : ['On', 'ok'];
      const whens = ready.map(e => `${esc(e.playbook)}: ${esc(e.when_text)}`);
      const isOpen = gopen.has(gi);
      return `<div class="se-goal ${on.length ? '' : 'is-off'}"><div class="se-top">
        <button class="se-sw ${on.length ? 'on' : ''}" data-goal="${gi}" aria-pressed="${!!on.length}" aria-label="${esc(title)} on or off"></button>
        <div class="se-gico">${icon}</div>
        <div class="se-title"><b>${esc(title)}</b><span class="se-pill ${state[1]}">${state[0]}</span>
          <div class="se-when" style="color:var(--ink)">${esc(outcome)}</div>
          ${on.length ? `<div class="se-when">${ready.length ? whens.join(' · ') : 'Nothing running yet.'}</div>` : ''}
          ${waiting.map(e => `<div class="se-need">${esc(e.playbook)}: ${esc(e.status_text)}</div>`).join('')}${ready.filter(e => e.warning).map(e => `<div class="se-need">${esc(e.playbook)}: ${esc(e.warning)}</div>`).join('')}
        </div>
        <div class="se-acts"><button class="se-btn" data-gopen="${gi}">${isOpen ? RO ? 'Close' : 'Done' : RO ? 'Details' : 'Adjust'}</button></div></div>
        ${isOpen ? `<div class="se-gbody">${es.map(card).join('')}</div>` : ''}</div>`;
    }

    function render() {
      const by = byU(), used = new Set();
      let html = head();
      GROUPS.forEach(([title, us, icon, outcome], gi) => {
        const es = us.map(u => by[u]).filter(Boolean); es.forEach(e => used.add(e.unique));
        if (es.length) html += goal(gi, title, es, icon, outcome);
      });
      const rest = plan.playbooks.filter(e => !used.has(e.unique));
      if (rest.length) html += `<h3 class="se-group">Other playbooks</h3>${rest.map(card).join('')}`;
      if (mode === 'page') html += `<div class="se-save ${dirty || msg ? 'show' : ''}"><span>${esc(msg || 'You have unsaved changes.')}</span>${dirty ? `<button class="se-btn primary" data-save ${busy ? 'disabled' : ''}>${busy ? 'Saving…' : 'Save schedule'}</button>` : ''}</div>`;
      el.innerHTML = html;
      if (RO) el.querySelectorAll('button,input,select,textarea').forEach(b => { if (!['gopen', 'open', 'run'].some(k => k in b.dataset)) b.disabled = true; });
    }

    el.addEventListener('click', async ev => {
      const t = ev.target.closest('button'); if (!t) return;
      const d = t.dataset, by = byU();
      const pick = (k) => { const [u, x] = d[k].split(/:(.*)/s); return [by[u], x]; };
      if (d.toggle) { const e = by[d.toggle]; e.enabled = !e.enabled; return changed(e); }
      if (d.gopen) { gopen.has(+d.gopen) ? gopen.delete(+d.gopen) : gopen.add(+d.gopen); return render(); }
      if (d.goal) { const es = GROUPS[+d.goal][1].map(u => by[u]).filter(Boolean), anyOn = es.some(e => e.enabled);
        // off remembers what was on, so on again brings back exactly that; the first time it takes the suggested ones
        const set = (e, on) => { e.enabled = on; e.suggested = false; };
        if (anyOn) es.forEach(e => { e.was_on = !!e.enabled; if (e.enabled) set(e, false); });
        else { const was = es.filter(e => e.was_on), first = es.filter(e => e.unique !== 'triage-security-copilot' && !e.spare); (was.length ? was : first.length ? first : es).forEach(e => { set(e, true); delete e.was_on; }); gopen.add(+d.goal); }
        return changed({}); }
      if (d.open) { open.has(d.open) ? open.delete(d.open) : open.add(d.open); return render(); }
      if (d.day) { const [e, i] = pick('day'); const s = new Set(e.when.days); s.has(+i) ? s.delete(+i) : s.add(+i); e.when.days = [...s].sort(); return changed(e); }
      if (d.sev) { const [u, field, s] = d.sev.split(':'); const e = by[u]; e.rules = e.rules || {}; const v = new Set(e.rules[field] || []); v.has(s) ? v.delete(s) : v.add(s); e.rules[field] = SEV.filter(x => v.has(x)); return changed(e); }
      if (d.src) { const [u, k] = d.src.split(':'), e = by[u]; e.rules = e.rules || {}; const v = new Set(e.rules.sources || []); v.has(k) ? v.delete(k) : v.add(k); e.rules.sources = (e.source_names || []).map(x => x[0]).filter(x => v.has(x)); return changed(e); }
      if (d.del) { const [e, i] = pick('del'); e.items.splice(+i, 1); return changed(e); }
      if (d.addk) { const [e, k] = pick('addk'); if (!(e.items || []).some(x => x.kind === k)) (e.items = e.items || []).push({ kind: k, name: k === 'cves' ? 'Newest actively exploited CVE' : 'Newest Microsoft threat intelligence' }); return changed(e); }
      if (d.addurl) { const e = by[d.addurl], i = el.querySelector(`[data-url="${d.addurl}"]`); const u = i.value.trim(); if (!/^https:\/\//.test(u)) return alert('Use a full https:// link.'); (e.items = e.items || []).push({ kind: 'url', url: u, name: u.replace(/^https:\/\//, '').slice(0, 60) }); return changed(e); }
      if (d.tsearch) { const q = el.querySelector(`[data-tq="${d.tsearch}"]`).value.trim(); if (!q) return; results['tq:' + d.tsearch] = q; const setRes = h => { results[d.tsearch] = h; render(); }; setRes('Searching…'); const r = await get('/api/schedule/pick?kind=threats&q=' + encodeURIComponent(q));
        setRes(r.results && r.results.length ? r.results.map(x => `<button class="se-res" data-addt="${d.tsearch}" data-k="${esc(x.kind)}" data-n="${esc(x.name)}">${esc(x.name)} <i>${esc(x.kind)}${x.aliases.length ? ' · ' + esc(x.aliases.join(', ')) : ''}</i></button>`).join('') : esc(r.error || 'No actors or tools found.')); return; }
      if (d.addt) { const e = by[d.addt]; if (!(e.items || []).some(x => x.name === d.n)) (e.items = e.items || []).push({ kind: d.k, name: d.n }); return changed(e); }
      if (d.subs) { const setRes = h => { results[d.subs] = h; render(); }; setRes('Listing…'); const r = await get('/api/schedule/pick?kind=subscriptions'); const have = new Set((by[d.subs].items || []).map(x => x.subscription_id));
        setRes((r.subscriptions || []).length ? r.subscriptions.map(s => `<button class="se-res" ${have.has(s.subscription_id) ? 'disabled' : ''} data-addsubx="${d.subs}" data-id="${esc(s.subscription_id)}" data-n="${esc(s.name)}">${esc(s.name)} <i>${esc(s.subscription_id)}</i></button>`).join('') : esc(r.error || 'None found.')); return; }
      if (d.addsubx) { const e = by[d.addsubx]; (e.items = e.items || []).push({ kind: 'subscription', subscription_id: d.id, name: d.n, critical: false }); return changed(e); }
      if (d.addsub) { const e = by[d.addsub], v = el.querySelector(`[data-subid="${d.addsub}"]`).value.trim(); if (!/^[0-9a-f-]{36}$/i.test(v)) return alert('That is not a subscription ID.'); (e.items = e.items || []).push({ kind: 'subscription', subscription_id: v, name: v.slice(0, 8), critical: false }); return changed(e); }
      if (d.ids) { const sub = el.querySelector(`[data-isub="${d.ids}"]`).value.trim(); results['isub:' + d.ids] = sub; if (!sub) return; const setRes = h => { results[d.ids] = h; render(); }; setRes('Listing…'); const r = await get('/api/schedule/pick?kind=identities&subscription=' + encodeURIComponent(sub));
        setRes((r.identities || []).length ? r.identities.map(x => `<button class="se-res" data-addidx="${d.ids}" data-s="${esc(x.subscription_id)}" data-r="${esc(x.identity_resource_id)}" data-n="${esc(x.label)}">${esc(x.label)} <i>${esc(x.resource_group)}</i></button>`).join('') : esc(r.error || 'No user-assigned managed identities in that subscription.')); return; }
      if (d.addidx) { const e = by[d.addidx]; (e.items = e.items || []).push({ kind: 'identity', subscription_id: d.s, identity_resource_id: d.r, label: d.n }); return changed(e); }
      if (d.addid) { const e = by[d.addid], v = el.querySelector(`[data-irid="${d.addid}"]`).value.trim(); const m = v.match(/^\/subscriptions\/([0-9a-f-]{36})\/resourceGroups\/[^/]+\/providers\/Microsoft\.ManagedIdentity\/userAssignedIdentities\/([^/]+)$/i); if (!m) return alert('Paste the full resource ID of a user-assigned managed identity.'); (e.items = e.items || []).push({ kind: 'identity', subscription_id: m[1], identity_resource_id: v, label: m[2] }); return changed(e); }
      if (d.adddom) { const e = by[d.adddom], i = el.querySelector(`[data-dom="${d.adddom}"]`); const v = i.value.trim().replace(/^https?:\/\//, '').replace(/\/.*$/, ''); if (!/^[a-z0-9.-]+\.[a-z]{2,}$/i.test(v)) return alert('Enter a domain name only, e.g. app.contoso.com'); (e.items = e.items || []).push({ kind: 'target', domain: v, every_weeks: 1 }); return changed(e); }
      if (d.cat) { const [e, v] = pick('cat'); e.options = e.options || {}; const s = new Set(e.options.attack_categories || []); s.has(v) ? s.delete(v) : s.add(v); e.options.attack_categories = [...s]; return changed(e); }
      if (d.reset) { if (mode === 'page') { const r = await post('/api/schedule/reset', { unique: d.reset }), f = (r.playbooks || []).find(x => x.unique === d.reset); if (!f) { msg = 'Not changed: ' + (r.detail || r.error || 'try again'); return render(); }
          chosen.delete(d.reset); plan.playbooks = plan.playbooks.map(x => x.unique === d.reset ? f : x);       // edits to the other playbooks stay
          plan = { ...(await post('/api/schedule/evaluate', { plan })), ...keep() }; msg = 'Back to the suggestion and saved.' + (dirty ? ' Your other changes are not saved yet.' : ''); loadPreview(); return render(); }
        const fresh = await post('/api/setup/plan', { answers: opts.answers || {}, fresh: true }); const f = fresh.plan.playbooks.find(x => x.unique === d.reset); plan.playbooks = plan.playbooks.map(x => x.unique === d.reset ? f : x); return changed(f); }
      if (d.run) { if (dirty) return alert('Save the schedule first.'); if (!confirm('Start this playbook now? It runs once with the next item in its list and counts against the daily limit and the budget.')) return;
        const r = await post('/api/schedule/run', { unique: d.run }); msg = r.status === 'started' ? 'Started: it appears on the cockpit in a moment.' : r.status === 'dry_run' ? 'Dry run: logged, not started.' : 'Not started: ' + (r.detail || r.status); return render(); }
      if ('save' in d) return save();
    });
    el.addEventListener('change', ev => {
      const t = ev.target, d = t.dataset, by = byU();
      if ('budget' in d) { plan.budget_usd = t.value === '' ? null : Math.max(0, Math.round(+t.value) || 0); return changed({}); }
      if (d.cap !== undefined) { plan.daily_cap = Math.max(1, +t.value || 1); dirty = true; return changed({}); }
      if (d.freq) { chosen[t.value === 'days' ? 'add' : 'delete'](d.freq); const e = by[d.freq], work = plan.workdays || [1, 2, 3, 4, 5]; const first = (e.when.days || [])[0] ?? work[0];
        e.when = { ...e.when, ...({ workdays: { days: work, every_weeks: 1 }, days: { every_weeks: 1 }, weekly: { days: [first], every_weeks: 1 }, fortnightly: { days: [first], every_weeks: 2 }, monthly: { days: [first], every_weeks: 4 } }[t.value]) }; return changed(e); }
      if (d.auto) { if (t.value === 'yes' && !confirm('The agent will approve its own steps on every site, production included. Continue?')) return render(); const e = by[d.auto]; e.options = { ...(e.options || {}), autonomous: t.value === 'yes', autonomous_staging: t.value === 'staging' }; return changed(e); }
      if (d.time) { by[d.time].when.time = t.value; return changed(by[d.time]); }
      if (d.rule) { const [u, k] = d.rule.split(':'); by[u].rules[k] = +t.value; return changed(by[u]); }
      if (d.list) { const [u, k] = d.list.split(':'); by[u].rules[k] = t.value.split(',').map(x => x.trim()).filter(Boolean); return changed(by[u]); }
      if (d.opt) { const [u, k] = d.opt.split(':'); by[u].options = by[u].options || {}; by[u].options[k] = t.value.split(',').map(x => x.trim()).filter(Boolean); return changed(by[u]); }
    });
    render(); loadPreview();
    return { get plan() { return plan; } };
  }
  window.ScheduleEditor = { mount };
})();
