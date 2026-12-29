"""The customer's schedule: one entry per Perception playbook, suggested from the onboarding answers,
then kept, changed or switched off by the customer (setup wizard, and the Schedule page afterwards).

Entry
  playbook, unique         Perception display name and uniqueName
  enabled                  on/off
  mode                     schedule | reactive (incidents/alerts) | manual (runs only when someone clicks Run now)
  when                     {"days": [0-6, 0=Sun], "time": "HH:MM", "every_weeks": 1|2|4}   (schedule mode)
  rules                    reactive mode: severities, after-hours severities ([] = wait until business hours), delay,
                           max_per_day (0 = no limit), crown jewels, exclusions
  items                    what it runs on; each scheduled run takes the next item (rotation)
  options                  extra inputs (web pen test exclusions, test categories, autonomous mode)
  why, owner, suggested    plain-language reason, who reviews the output, whether it is the suggested value
"""
import json
import math
import re
import time
from datetime import timedelta

from . import config, presets, prices, sources

DAYN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
DAYFULL = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
WEEKS_PER_MONTH = 4.345
SEVS = ["high", "medium", "low", "informational"]

# What each playbook runs on, derived from its Perception input contract (list_playbooks), plus guidance.
KIND = {
    "analyze-article": "articles", "proactive-protection": "articles",
    "run-reconnaissance": "subscriptions", "assess-identity-risk": "identities",
    "red-web-pentest": "targets", "find-fix-web-app-security-risks": "targets",
    "investigate-incident": "incidents", "triage-security-copilot": "alerts",
}
REACTIVE = {"investigate-incident", "triage-security-copilot"}
WEB = {"red-web-pentest", "find-fix-web-app-security-risks"}
HELP = {
    "articles": "Each run analyses one threat intelligence article. Add the actors and tools you track: every run takes the next one and uses the newest article about it that has not been run yet.",
    "subscriptions": "Each run maps attack paths in one Azure subscription. Runs rotate through the list.",
    "identities": "Each run assesses one user-assigned managed identity (and the subscription it lives in). Runs rotate through the list.",
    "targets": "Each run tests one verified domain, only at the scheduled time. Domains must be verified in Perception's Web App Pen Test agent first.",
    "incidents": "Starts an investigation on incidents nobody has picked up, by the rules below. An incident assigned to a person in Defender is left to them, unless it names a crown jewel.",
    "alerts": "Triages alerts in incidents no agent has picked up, by the rules below.",
    "none": "Needs no input: it works across the whole tenant.",
}


# From Microsoft Learn (Perception docs, Dec 2026): what each playbook needs before it can run, and how it behaves.
NOTES = {
    "analyze-article": ["Each run pauses for a person to approve the agent's plan; it waits under Needs you.",
                        "External article URLs must come from Microsoft's allowlist of about 70 sources (microsoft.com, cisa.gov and similar)."],
    "proactive-protection": ["Uses four agents: Threat Intelligence, Reconnaissance, Detection Authoring and Posture Prioritization. All four must be set up.",
                             "Each run pauses for plan approval. New detections go live only when an engineer saves them."],
    "run-reconnaissance": ["Only subscriptions the Recon Agent was granted roles on during its setup can be mapped (Reader, Key Vault Reader, Log Analytics Reader, Security Reader).",
                           "The account that signed in to Perception also needs Azure Reader on the whole subscription.",
                           "Runs safely: nothing is changed or left behind."],
    "assess-identity-risk": ["Needs the Recon Agent set up with roles on the identity's subscription.",
                             "Rerun after material identity or configuration changes."],
    "investigate-incident": ["Agents only work on sources that use Defender's unified permissions (Defender → Settings → Microsoft Defender → Permissions and roles). An incident is skipped when all its alerts come from sources that are not selected here.",
                             "Select Microsoft Sentinel once its workspace is Active on that page (Manage workspaces). Being connected to Defender is not enough. Try one Sentinel incident by hand first.",
                             "Covers incidents created from the moment you switch it on, not older ones.",
                             "The agent identity must be in the device groups it investigates (the setup wizard checks this)."],
    "triage-security-copilot": ["Perception starts this by itself as well, and that is on by default. Look at Perception → Agents → Triage first, so the same kind of alert is not paid for twice.",
                                "Perception can triage supported alert types automatically (Perception → Agents → Triage → Edit supported alerts). This rule covers alerts that are left uncovered.",
                                "Only starts on alerts the Triage Agent supports: reported phishing, many identity, cloud, container and OAuth alerts, one endpoint alert type. Your own rules and Microsoft Sentinel rules are not among them. Resolved alerts are not triaged."],
    "prioritize-posture": ["Needs Defender CSPM on subscriptions, Microsoft 365 E5 device posture, or both."],
    "red-web-pentest": ["Preview. Domains must be verified first: Perception → Agents → Web App Pen Test Agent → Approved targets (a DNS TXT record).",
                        "Each run pauses for plan approval and can take more than an hour. Start with non-production sites, inside an agreed test window."],
    "find-fix-web-app-security-risks": ["Needs the Web App Pen Test Agent (verified domains) and the Web App Risk Reduction Agent. WAF changes are proposed for approval, never applied directly."],
    "phishing-resistant-authentication": ["Covers users with built-in Entra admin roles. Exclude break-glass accounts in the playbook's settings in Perception first.",
                                          "Changes are proposed for approval. Needs Entra ID P1 and Microsoft 365 E5 or E7."],
    "threat-informed-posture-hardening": ["Uses Entra ID Protection detections (device code phishing, AiTM). With none, it finishes with no recommendation.",
                                          "Approved changes create Conditional Access policies in report-only mode. Needs Entra ID P2."],
}


def kind_of(entry):
    return KIND.get(entry.get("unique"), "none" if not entry.get("_inputs") else "custom")


# ---------------------------------------------------------------- suggestion from answers
STANDARD = [{"uniqueName": u, "displayName": n, "setupStatus": "ready", "assumed": True} for u, n in (
    ("investigate-incident", "Investigate attack"), ("triage-security-copilot", "Triage alert"),
    ("analyze-article", "Extract threat intelligence"), ("proactive-protection", "Protect against a threat"),
    ("run-reconnaissance", "Identify attack paths"), ("assess-identity-risk", "Assess identity risks"),
    ("prioritize-posture", "Plan for posture remediation"), ("red-web-pentest", "Run web pen test"),
    ("find-fix-web-app-security-risks", "Protect web app"), ("phishing-resistant-authentication", "Reduce credential phishing risk"),
    ("threat-informed-posture-hardening", "Close identity attack paths used in your environment"))]     # Perception's playbooks, Dec 2026

# Which scheduled runs give way first when the budget is tight (highest number first).
GIVE_WAY = {"analyze-article": 4, "red-web-pentest": 3, "find-fix-web-app-security-risks": 3, "assess-identity-risk": 3,
            "phishing-resistant-authentication": 3, "threat-informed-posture-hardening": 3,
            "run-reconnaissance": 2, "prioritize-posture": 2, "proactive-protection": 1}


def _s(n, word, many=None):
    return f"{n:g} {word if n == 1 else many or word + 's'}"


def _often(e):
    w = e["when"]
    n, every = len(w["days"]), int(w["every_weeks"])
    return "monthly" if every == 4 else "every two weeks" if every == 2 else "once a week" if n == 1 else f"{n} times a week"


def suggest(answers, contracts):
    """A complete schedule across every playbook in the tenant, from the onboarding answers."""
    a = presets.clean(answers)
    t, work = a["org.team"], presets.WEEK.get(a["org.workweek"], presets.WEEK["Mon-Fri"])
    tz_name, tz_off = presets.TZ.get(a["org.timezone"], ("UTC", 0))
    start = presets.h_of(a["org.business_hours"][0])
    inc = presets.INCIDENTS_MID[a["reactive.incidents_per_day"]]
    names, notes, out = {c.get("uniqueName") for c in contracts}, presets.unread(answers), []

    def when(days, time_h, every=1):
        return {"days": sorted(set(days)), "time": presets.hhmm(time_h), "every_weeks": every}

    actors = presets._names(a["threat.actors"] + (presets.Q["sector_actor_suggestions"].get(a["org.sector"], []) if a["threat.use_sector_suggestions"] else []))
    threats = [{"kind": "actor", "name": n} for n in actors] + [{"kind": "tool", "name": n} for n in a["threat.tools"] if n.lower() not in {x.lower() for x in actors}]
    cve = [{"kind": "cves", "name": "Newest actively exploited CVE"}] if a["threat.cve_policy"] != "None" else []

    for c in contracts:
        u, name = c.get("uniqueName"), c["displayName"]
        e = {"playbook": name, "unique": u, "enabled": False, "mode": "schedule", "when": when(work[:1], start),
             "items": [], "options": {}, "why": "", "owner": "", "suggested": True, "setup": c.get("setupStatus", "ready")}
        if u == "investigate-incident":
            band = a["reactive.incidents_per_day"]
            sev = [s.lower() for s in a["reactive.auto_severities"] or {"<5": ["High", "Medium", "Low"], "5-20": ["High", "Medium"]}.get(band, ["High"])]
            mode = a["reactive.after_hours"]
            after = [] if mode == presets.AFTER_WAIT else [s for s in SEVS if s in sev or s in ("high", "medium")] if mode == presets.AFTER_MORE else list(sev)
            delay = max(5, min(int(a["reactive.first_look_sla_min"]) // 2, 30))
            e.update(mode="reactive", enabled=True, owner="SOC analysts",
                     rules={"severities": sev, "after_hours_severities": after, "after_min": delay, "max_per_day": 0,
                            "crown_jewels": a["reactive.crown_jewels"], "exclusions": a["reactive.exclusions"]},
                     why=f"{band} incidents a day and a {a['reactive.first_look_sla_min']}-minute first-look target: an agent takes "
                         f"{', '.join(sev)} incidents no one has picked up after {delay} minutes"
                         + (". Outside business hours only crown jewels start; the rest wait until you open." if not after
                            else f", and {', '.join(after)} ones outside business hours." if after != sev else "."))
        elif u == "triage-security-copilot":
            e.update(mode="reactive", enabled=False, owner="L1 analysts",
                     rules={"severities": ["low", "medium"], "after_min": 5, "max_alerts_per_incident": 5},
                     est_per_day=round(inc * .7, 1),
                     why="Off until the Triage Agent is confirmed working in this tenant. When on, alerts in incidents no agent "
                         "has picked up get a verdict, and Investigate attack keeps handling the severities it covers.")
        elif u == "proactive-protection":
            eng, cap = t["detection_engineers"], t["detection_engineers"] * a["threat.reviews_per_engineer_week"]
            items = threats + cve if eng else cve if t["exposure_analysts"] else []
            n = min(len(items), cap if eng else 1, len(work))
            e.update(enabled=n > 0, items=items, owner="Detection engineers" if eng else "Cloud exposure analysts", when=when(presets.spread(work, n) or work[:1], start + 1))
            e["why"] = ("Add the actors and tools you track to start." if not items and (eng or t["exposure_analysts"]) else
                        "Off: no detection engineers or exposure analysts to review the results." if not items else
                        "Off: your engineers have no time to review detections." if not n else
                        (f"{_s(len(threats), 'tracked threat') if threats else ''}{' and the ' if threats and cve else 'The ' if cve else ''}{'newest exploited vulnerability' if cve else ''}. "
                         f"Your team can review about {cap} a week, so it runs {_often(e)}.") if eng else
                        "No detection engineers, so only the newest exploited vulnerability is checked, weekly.")
        elif u == "analyze-article":
            cad = a["threat.new_intel_cadence"] or ("Daily" if t["ti_analysts"] >= 2 else "Twice a week" if t["ti_analysts"] else "Weekly")
            n = {"Daily": len(work), "Twice a week": 2, "Weekly": 1}[cad]
            extra = threats if not t["detection_engineers"] else []     # nobody to review detections: reports on them instead
            e.update(enabled=True, items=[{"kind": "newest", "name": "Newest Microsoft threat intelligence"}] + extra, owner="Threat intelligence analysts",
                     when=when(presets.spread(work, n), start))
            e["why"] = (f"{cad} analysis of the newest Microsoft threat intelligence"
                        + (f" and, in turn, reports on your {_s(len(extra), 'tracked threat')} (no detection engineers, so no detections are drafted)." if extra else "."))
        elif u == "run-reconnaissance":
            subs = sorted(a["exposure.subscriptions"], key=lambda s: not s.get("critical"))
            items = [{"kind": "subscription", "subscription_id": s["subscription_id"], "name": s.get("name") or s["subscription_id"][:8],
                      "critical": bool(s.get("critical"))} for s in subs]
            n = min(len(items), 2 if t["exposure_analysts"] >= 2 else 1)
            e.update(enabled=bool(items), items=items, owner="Cloud exposure analysts",
                     when=when(presets.spread(work, max(1, n)), start + 1.5, 1 if t["exposure_analysts"] else 4))
            e["why"] = (f"{_s(len(items), 'subscription')}, critical ones first: {_often(e)}"
                        + ("." if t["exposure_analysts"] else ", because no exposure analyst is there to review it.")) if items else "Add the Azure subscriptions to map."
        elif u == "assess-identity-risk":
            ids, cap = a["identity.managed_identities"], t["identity_engineers"] * a["identity.identities_per_engineer_week"]
            n = min(len(ids), cap, len(work))
            e.update(enabled=n > 0, owner="Identity security engineers", items=[{"kind": "identity", **x} for x in ids],
                     when=when(presets.spread(work, n) or work[:1], start + 2))
            e["why"] = ("Add the user-assigned managed identities to assess." if not ids else "Off: no identity engineers to act on the findings." if not n
                        else f"{_s(len(ids), 'managed identity', 'managed identities')}; your team can act on about {cap} findings a week, so it runs {_often(e)}.")
        elif u in ("red-web-pentest", "find-fix-web-app-security-risks"):
            _web(e, u, a, t, names, when, notes)
        elif u == "prioritize-posture":
            cad = a["exposure.posture_cadence"] or ("Daily" if t["exposure_lead"] and t["exposure_analysts"] else "Weekly")
            e.update(enabled=True, owner="Exposure management lead", why=f"{cad.replace('Daily', 'Every working day')}: what to fix first, re-ranked for the exposure lead.",
                     when=when(work, max(0, start - .5)) if cad == "Daily" else when(work[:1], start, 2 if cad == "Every two weeks" else 1))
        elif u == "phishing-resistant-authentication":
            prog = a["identity.ca_mfa_programme"]
            e.update(enabled=bool(prog or t["identity_engineers"]), owner="Identity security engineers", when=when(work[-1:], start + 2, 1 if prog else 4),
                     why="Weekly alongside your Conditional Access / MFA programme." if prog else "Monthly review of where credentials can still be phished.")
        elif u == "threat-informed-posture-hardening":
            e.update(enabled=bool(t["identity_engineers"]), owner="Identity security engineers", when=when(work[-2:-1] or work[:1], start + 2, 2),
                     why="Every two weeks: closes identity attack paths that threat actors are using in your environment.")
        else:   # a playbook this cockpit does not know yet: offered for manual runs
            e.update(mode="manual", why="New playbook: run it manually from the cockpit until a schedule is agreed.")
        e["_inputs"] = [i for t_ in c.get("triggers", []) for i in t_.get("inputs", [])]
        out.append(e)
    plan = {"version": 2, "tz_name": tz_name, "tz_offset_h": tz_off, "workdays": work, "business_hours": a["org.business_hours"],
            "handovers": [int(presets.h_of(x)) for x in a["org.handovers"]] if a["org.coverage"] != "Business hours only" else [],
            "answers_key": presets.key(answers), "test_windows": a["webapp.test_windows"], "incidents_per_day": inc, "budget_usd": a["platform.scu_budget"], "notes": notes, "playbooks": out}
    fit_budget(plan)
    inv = next((e for e in out if e["unique"] == "investigate-incident"), None)
    on = [e for e in out if e["enabled"]]
    if inv:
        inv["est_per_day"] = investigations_per_day(plan, inv)
    scheduled = max(sum(1 for e in on if e["mode"] == "schedule" and d in e["when"]["days"]) for d in range(7))
    plan["daily_cap"] = max(3, math.ceil((inv["est_per_day"] if inv else 0) * 1.5) + scheduled, math.ceil(busiest_day(plan, on)[1] * 1.25))
    return finish(plan, contracts)


def _web(e, u, a, t, names, when, notes):
    """Website tests: only verified sites, only inside the approved windows, critical and staging sites more often."""
    fix = a["webapp.mode"].startswith("Find and fix")
    mine = "find-fix-web-app-security-risks" if fix and "find-fix-web-app-security-risks" in names else "red-web-pentest"
    e.update(owner="Web application security testers", when={"days": [2], "time": "20:00", "every_weeks": 1},
             why="Finds issues and proposes WAF fixes for approval." if u != "red-web-pentest" else "Pen test only: finds issues and reports them.")
    windows = [w for w in map(presets.parse_window, a["webapp.test_windows"]) if w]
    if windows:                                            # also while it is off: a site added later is tested inside them
        e["when"] = {"days": [windows[0][0]], "time": presets.hhmm(windows[0][1]), "every_weeks": 1}
    if u != mine:
        e["spare"] = True                                  # the other of the two: one website playbook is enough
        return
    sites = [s for s in a["webapp.sites"] if s["verified"]]
    skipped = [s["domain"] for s in a["webapp.sites"] if not s["verified"]]
    if skipped:
        notes.append(f"Not verified, so not tested yet: {', '.join(skipped)}.")
    if u != "red-web-pentest" and a["webapp.exclusions"]:
        notes.append(f"Protect web app cannot be told what to stay away from, so {', '.join(a['webapp.exclusions'])} would not be left out. Choose Find only to keep them out of tests.")
    if u == "red-web-pentest":
        e["options"] = {"exclusions": a["webapp.exclusions"], "attack_categories": [], "autonomous": a["webapp.autonomous"] == "Yes",
                        "autonomous_staging": a["webapp.autonomous"] == "Staging only"}
    e["items"] = [{"kind": "target", "domain": s["domain"], "staging": s["staging"], "every_weeks": 1 if s["critical"] or s["staging"] else 4} for s in sites]
    if not sites:
        return
    if len(windows) < len(a["webapp.test_windows"]):
        notes.append("A website test window could not be read, so it is ignored. Write it like Tue 20:00-23:00.")
    if not windows:
        e["why"] = "Off: add an approved test window, for example Tue 20:00-23:00."
        return
    if not t["appsec_testers"]:
        e["why"] = "Off: no application security testers to review the findings."
        return
    at = windows[0][1]                                     # one start time, so only the days whose window covers it
    days = sorted({d for d, s, end in windows if s <= at < end})
    if len(days) < len({w[0] for w in windows}):
        notes.append(f"Website tests start at {presets.hhmm(at)}, so test windows that do not include that time are not used.")
    need = sum(1 / i["every_weeks"] for i in e["items"])
    want = min(need, t["appsec_testers"] * 4, len(days))
    e.update(enabled=True, when=when(presets.spread(days, max(1, round(want))), at, 1 if want >= .75 else 2 if want >= .4 else 4))
    e["why"] = (f"{_s(len(sites), 'verified site')}, tested {_often(e)}, only inside your test windows. Critical and staging sites are due weekly, others monthly.")
    if need > want + .01:
        notes.append(f"Your sites are due about {need:.1f} tests a week, but your testers and test windows allow {want:g}. The most overdue site always goes first.")


# ---------------------------------------------------------------- volumes and budget
def investigations_per_day(plan, e):
    """Expected investigations a day, from the rules as they are now (including the customer's own changes)."""
    if not e or not plan.get("incidents_per_day"):
        return (e or {}).get("est_per_day") or 0
    r = e.get("rules") or {}
    day, after = r.get("severities") or [], r.get("after_hours_severities")
    # an incident nobody took by day is still waiting when the after-hours rule starts, and the other way round
    vol = plan["incidents_per_day"] * sum(presets.SEV_SHARE[s] for s in set(day) | set(after or []))
    if r.get("max_per_day"):       # high severity is never held back by the daily number, so it comes on top
        vol = min(vol, int(r["max_per_day"]) + (plan["incidents_per_day"] * presets.SEV_SHARE["high"] if "high" in set(day) | set(after or []) else 0))
    return vol


def held_until_open(plan, e):
    """Incidents a day that wait for business hours: after days off they all start on the first morning."""
    r = (e or {}).get("rules") or {}
    after = r.get("after_hours_severities")
    if not e or after is None or not plan.get("incidents_per_day"):
        return 0
    held = set(r.get("severities") or []) - set(after)
    n = plan["incidents_per_day"] * sum(presets.SEV_SHARE[s] for s in held)
    if r.get("max_per_day"):
        n = min(n, plan["incidents_per_day"] * presets.SEV_SHARE["high"] if "high" in held else 0)
    return n


def busiest_day(plan, entries):
    """(day of the week, runs that can be due on it), counting what waited over the days off before it."""
    work = plan.get("workdays") or [1, 2, 3, 4, 5]
    inv = next((e for e in entries if e["mode"] == "reactive" and e["unique"] == "investigate-incident"), None)
    daily, held = sum(e.get("est_per_day") or 0 for e in entries if e["mode"] == "reactive"), held_until_open(plan, inv)
    def need(d):
        off = next((n for n in range(7) if (d - 1 - n) % 7 in work), 0) if d in work else 0
        return sum(1 for e in entries if e["mode"] == "schedule" and d in e["when"]["days"]) + daily + held * off
    d = max(range(7), key=need)
    return d, need(d)


def fit_budget(plan):
    """Shape the suggestion to the monthly budget, in dollars a week: scheduled runs give way first (the ones that cost most
    for what they bring, always keeping up to a quarter of the budget), then the number of investigations a day."""
    if plan.get("budget_usd") is None:
        return
    afford, each = plan["budget_usd"] / WEEKS_PER_MONTH, prices.of_playbook("investigate-incident")
    inv = next((e for e in plan["playbooks"] if e["unique"] == "investigate-incident" and e["enabled"]), None)
    rows = [e for e in plan["playbooks"] if e["enabled"] and e["mode"] == "schedule"]
    vol = investigations_per_day(plan, inv) * 7 * each
    sched = lambda: sum(map(cost_per_week, rows))
    gives_way = lambda e: cost_per_week(e) * GIVE_WAY.get(e["unique"], 2)
    if vol + sched() <= afford:
        return
    high = plan["incidents_per_day"] * presets.SEV_SHARE["high"] * 7 * each if inv else 0
    target = max(0, min(max(.25 * afford, afford - vol), afford - min(vol, high)))
    before = {e["unique"]: runs_per_week(e) for e in rows}
    def fit(some, limit):
        while sum(map(cost_per_week, some)) > limit + 1e-9:
            live = [e for e in some if e["enabled"]]
            e = max((e for e in live if runs_per_week(e) > .25), key=gives_way, default=None)
            if e:
                d = e["when"]["days"]
                e["when"] = {**e["when"], **({"days": presets.spread(d, len(d) // 2)} if len(d) > 1 else {"every_weeks": 2 * int(e["when"]["every_weeks"])})}
            else:
                e = max(live, key=gives_way)
                e["enabled"], e["why"] = False, "Off: it does not fit the monthly budget. " + e["why"]
    cheap = [e for e in rows if prices.of_playbook(e["unique"]) < 10]      # cutting a $5 report saves next to nothing
    fit(cheap, min(.1 * afford, target))
    fit([e for e in rows if e not in cheap], target - sum(map(cost_per_week, cheap)))
    cut = [e for e in rows if runs_per_week(e) < before[e["unique"]]]
    for e in cut:
        if e["enabled"]:
            e["why"] += f" Reduced to {_often(e)} to fit the budget."
    if cut:
        plan["notes"].append(f"To fit ${plan['budget_usd']:,} a month, these run less often or are off: {', '.join(e['playbook'] for e in cut)}.")
    left = (afford - sched()) / 7 / each
    if inv and investigations_per_day(plan, inv) > left + 1e-9:
        always = high / 7 / each if "high" in set(inv["rules"]["severities"]) | set(inv["rules"]["after_hours_severities"] or []) else 0
        n = inv["rules"]["max_per_day"] = max(1, int(left - always))
        inv["why"] += f" Limited to {n} a day to fit the budget; high severity and crown jewels are not held back by that."
        plan["notes"].append(f"To fit the budget, investigations stop at {n} a day. High severity incidents and crown jewels still get an agent after that.")
    if inv and investigations_per_day(plan, inv) * 7 * each + sched() > afford + 1e-6:
        plan["notes"].append(f"${plan['budget_usd']:,} a month does not cover every high severity incident you expect. "
                             "Automatic runs stop when it is used up, so consider a higher budget.")


# ---------------------------------------------------------------- status, estimate, validation
def runs_per_week(e):
    if not e.get("enabled"):
        return 0
    if e["mode"] == "reactive":
        return (e.get("est_per_day") or 0) * 7
    if e["mode"] == "manual":
        return 0
    w = e.get("when") or {}
    return len(w.get("days") or []) / max(1, int(w.get("every_weeks") or 1))


def cost_per_week(e):
    return runs_per_week(e) * prices.of_playbook(e.get("unique"))


def status(e):
    """(code, text) for one entry."""
    k = KIND.get(e.get("unique"), "none")
    if not e.get("enabled"):
        return "off", "Off"
    if str(e.get("setup") or "").startswith("no_role:"):
        who = e["setup"].split(":", 1)[1]
        return "needs_setup", (f"{who} {'have' if ', ' in who else 'has'} no role in Defender, so every run would fail. An admin opens Setup and clicks Sign in and fix, "
                               "or opens the agent in Defender (Perception → Agents) and clicks Edit agent.")
    if e.get("setup") and e["setup"] != "ready":
        return "needs_setup", "Set this agent up in Perception first (Defender → Perception → Agents)" + (
            ": verify the domains it may test." if k == "targets" else ".")
    if e["mode"] == "schedule" and not (e.get("when") or {}).get("days"):
        return "needs_input", "Pick at least one day."
    if k in ("articles", "subscriptions", "identities", "targets") and not e.get("items"):
        return "needs_input", {"articles": "Add at least one actor, tool or the exploited-CVE feed.",
                               "subscriptions": "Add at least one Azure subscription.",
                               "identities": "Add at least one managed identity (with its subscription).",
                               "targets": "Add at least one verified domain."}[k]
    if e["mode"] == "schedule" and any(i.get("required") for i in e.get("_inputs") or []) and e.get("unique") not in KIND:
        return "needs_input", "The cockpit does not know this new playbook yet and cannot give it what it runs on. Start it in Defender."
    guid = lambda v: re.fullmatch(presets.GUID, str(v or ""))
    if k == "subscriptions":
        bad = [i for i in e["items"] if not guid(i.get("subscription_id"))]
        if bad:
            return "needs_input", f"{bad[0].get('name') or bad[0].get('subscription_id') or 'One entry'} has no valid subscription ID. It looks like 00000000-0000-0000-0000-000000000000."
    if k == "identities":
        bad = [i for i in e["items"] if not guid(i.get("subscription_id")) or not presets.IDENTITY.fullmatch(str(i.get("identity_resource_id") or ""))]
        if bad:
            return "needs_input", f"{bad[0].get('label') or 'One identity'} needs its full resource ID: /subscriptions/…/userAssignedIdentities/name."
    if k == "targets":
        bad = [i for i in e["items"] if not re.fullmatch(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]+", str(i.get("domain") or ""), re.I)]
        if bad:
            return "needs_input", f"{bad[0].get('domain') or 'One entry'} is not a domain name. It looks like app.contoso.com."
    return "ready", "Ready"


def window_of(plan, day, time):
    """Minutes left in the approved test window that a website test starting then falls in, or None when it is in none."""
    h = presets.h_of(time)
    for d, s, end in filter(None, map(presets.parse_window, plan.get("test_windows") or [])):
        for at in ((h,) if day == d else ()) + ((h + 24,) if day == (d + 1) % 7 else ()):
            if s <= at < end:
                return round((end - at) * 60)
    return None


def outside_windows(plan, e):
    """A plain warning when a website test would start outside the windows given in Setup."""
    if e["unique"] not in WEB or e["mode"] != "schedule" or not e.get("enabled") or not any(map(presets.parse_window, plan.get("test_windows") or [])):
        return ""
    out = [d for d in e["when"]["days"] if window_of(plan, d, e["when"]["time"]) is None]
    return (f"{' and '.join(DAYFULL[d] for d in out)} at {e['when']['time']} is outside the test windows you gave in Setup ({', '.join(plan['test_windows'])})."
            if out else "")


def describe_when(e):
    if e["mode"] == "reactive":
        r = e.get("rules") or {}
        day, after = r.get("severities") or [], r.get("after_hours_severities")
        return (f"When an incident is uncovered for {r.get('after_min', 15)} min · {', '.join(day) or 'crown jewels only'}"
                + ("" if after is None or set(after) == set(day) else f" · after hours: {', '.join(after) or 'crown jewels only'}")
                + (f" · up to {r['max_per_day']} a day" if r.get("max_per_day") else ""))
    if e["mode"] == "manual":
        return "Manual"
    w = e.get("when") or {}
    days, every = w.get("days") or [], int(w.get("every_weeks") or 1)
    if not days:
        return "No days chosen"
    freq = "" if every == 1 else f"Every {every} weeks · "
    return f"{freq}{', '.join(DAYN[d] for d in days)} at {w.get('time', '09:00')}"


def tidy(plan):
    """Whatever a page or an imported file sent, every entry ends up with values the scheduler can read. One bad value
    (a cleared time, an empty number) must never stop the other playbooks."""
    if plan.get("budget_usd") is not None:
        plan["budget_usd"] = presets._num(plan["budget_usd"], None)
    plan["daily_cap"] = max(1, presets._num(plan.get("daily_cap"), 6))
    num = lambda v, d, lo, hi: min(hi, max(lo, presets._num(v, d)))
    for e in plan["playbooks"]:
        w = dict(e.get("when") or {})
        w["days"] = sorted({int(d) for d in w.get("days") or [] if str(d).isdigit() and int(d) <= 6})
        w["every_weeks"] = w.get("every_weeks") if w.get("every_weeks") in (1, 2, 4) else 1
        t = re.fullmatch(r"(\d{1,2}):(\d{2})(:\d{2})?", str(w.get("time") or ""))
        w["time"] = f"{int(t[1]):02d}:{t[2]}" if t and int(t[1]) < 24 and int(t[2]) < 60 else "09:00"
        e["when"] = w
        e["items"] = [i for i in e.get("items") or [] if isinstance(i, dict)]
        r = e.get("rules")
        if e.get("mode") == "reactive" or r:
            r = e["rules"] = dict(r or {})
            for k in ("severities", "after_hours_severities"):
                if r.get(k) is not None:
                    r[k] = [s for s in SEVS if s in [str(x).lower() for x in r[k]]]
            for k in ("crown_jewels", "exclusions"):
                if r.get(k) is not None:
                    r[k] = [str(x).strip() for x in r[k] if str(x or "").strip()]
            if e.get("unique") == "investigate-incident":
                r["sources"] = sources.clean(r.get("sources"))
            r["after_min"] = num(r.get("after_min"), 15, 1, 240)
            for k, d, lo, hi in (("max_per_day", 0, 0, 500), ("max_alerts_per_incident", 5, 1, 20)):
                if k in r:
                    r[k] = num(r[k], d, lo, hi)
    return plan


def over_daily_limit(plan):
    """A plain warning when the daily limit is lower than what the schedule asks for on its busiest day."""
    ready = [e for e in plan["playbooks"] if e["status"] == "ready"]
    (d, need), cap = busiest_day(plan, ready), plan["daily_cap"]
    need = math.ceil(need)
    if need <= cap:
        return ""
    return (f"On {DAYFULL[d]}s about {_s(need, 'run')} can be due, more than the daily limit of {cap}. "
            "Once the limit is reached, the rest do not start that day.") if any(e["mode"] == "schedule" for e in ready) or held_until_open(plan, next((e for e in ready if e["unique"] == "investigate-incident"), None)) else \
        f"About {_s(need, 'investigation')} a day are expected, more than the daily limit of {cap}. Once it is reached, the rest do not start that day."


def finish(plan, contracts=None):
    """Recompute status, estimate and the cockpit-facing summary after any change."""
    tidy(plan)
    for e in plan["playbooks"]:
        if e.get("unique") == "investigate-incident" and plan.get("incidents_per_day"):
            e["est_per_day"] = round(investigations_per_day(plan, e), 2)
    setup = {c.get("uniqueName"): c.get("setupStatus", "ready") for c in (contracts or []) if not c.get("assumed")}
    name = {c.get("uniqueName"): c["displayName"] for c in (contracts or [])}
    wants = {c.get("uniqueName"): [i for t in c.get("triggers", []) for i in t.get("inputs", [])] for c in (contracts or [])}
    for e in plan["playbooks"]:
        if e.get("unique") in wants:
            e["_inputs"] = wants[e["unique"]]
        if e.get("unique") in setup:
            e["setup"], e["playbook"] = setup[e["unique"]], name[e["unique"]]          # Perception renames playbooks now and then
        e["kind"] = KIND.get(e.get("unique"), "none")
        if e.get("unique") == "investigate-incident":
            e["source_names"] = [[k, name] for k, name, _ in sources.SOURCES]
        e["help"] = HELP.get(e["kind"], "")
        e["notes"] = NOTES.get(e.get("unique"), [])
        e["status"], e["status_text"] = status(e)
        e["when_text"] = describe_when(e)
        e["warning"] = outside_windows(plan, e)
        e["runs_per_week"] = round(runs_per_week(e), 1)
        e["price_usd"], e["price_listed"] = prices.of_playbook(e.get("unique")), prices.listed(e.get("unique"))
        e["cost_per_month_usd"] = round(cost_per_week(e) * WEEKS_PER_MONTH, 2)
        n = len(e.get("items") or [])
        rate = runs_per_week(e)
        cyc = math.ceil(n / rate) if rate else 0
        e["coverage"] = ("" if e["mode"] != "schedule" or n < 2 or not rate else "the most overdue site is tested first" if e["kind"] == "targets"
                         else f"each of the {n} is covered every {'week' if cyc == 1 else str(cyc) + ' weeks'}")
    ready = [e for e in plan["playbooks"] if e["status"] == "ready"]
    plan["estimate"] = {"sessions_per_week": round(sum(map(runs_per_week, ready)), 1), "cost_per_month_usd": round(sum(map(cost_per_week, ready)) * WEEKS_PER_MONTH),
                        "budget_usd": plan.get("budget_usd"), "assumption": prices.ASSUMPTION}
    plan["counts"] = {s: sum(1 for e in plan["playbooks"] if e["status"] == s) for s in ("ready", "needs_input", "needs_setup", "off")}
    plan["limit_note"] = over_daily_limit(plan)
    return plan


EDITABLE = {"enabled", "mode", "when", "rules", "items", "options"}


def update(plan, changes):
    """Apply edits from the editor: {unique: {field: value}} plus optional daily_cap. Returns the finished plan."""
    by = {e["unique"]: e for e in plan["playbooks"]}
    for u, ch in (changes.get("playbooks") or {}).items():
        e = by.get(u)
        if not e:
            continue
        for k, v in ch.items():
            if k in EDITABLE:
                e[k] = v
                e["suggested"] = False
    if "budget_usd" in changes:
        plan["budget_usd"] = None if changes["budget_usd"] in (None, "") else changes["budget_usd"]
    if "daily_cap" in changes:
        plan["daily_cap"] = changes["daily_cap"]
    return finish(plan)


# ---------------------------------------------------------------- running
CATCH_UP_MIN = 180      # a run missed while the cockpit was restarting still starts, up to three hours late


def slot_on(plan, e, day):
    """The entry's start time on this day (account local time), or None when it does not run that day. Weeks are counted
    on one unbroken line, so every two or four weeks stays that way over New Year."""
    w, work = e["when"], plan.get("workdays") or []
    if day.isoweekday() % 7 not in w["days"]:
        return None
    sunday_first = 0 in work and 5 not in work                # a Sunday to Thursday week starts on Sunday
    if (day.toordinal() - 1 + sunday_first) // 7 % int(w.get("every_weeks") or 1):
        return None
    hh, mm = map(int, w["time"].split(":"))
    return day.replace(hour=hh, minute=mm, second=0, microsecond=0)


def _scheduled(plan):
    return [e for e in plan.get("playbooks", []) if e.get("mode") == "schedule" and e.get("status") == "ready"]


def next_time(plan, e, now):
    return next((t for t in (slot_on(plan, e, now + timedelta(days=d)) for d in range(36)) if t and t > now), None)


def recent(plan, now, hours=24):
    """(entry, start time) for every scheduled start in the last hours, newest first (account local time)."""
    for e in _scheduled(plan):
        for d in range(int(hours // 24) + 2):
            t = slot_on(plan, e, now - timedelta(days=d))
            if t and t <= now < t + timedelta(hours=hours):
                yield e, t


def due(plan, now, window_min=10):
    """(entry, start time) for what should start now. A website test starts late only in the first half of its test
    window (an hour at most), so it still ends inside it."""
    for e, t in recent(plan, now):
        late = max(window_min, CATCH_UP_MIN)
        if e["unique"] in WEB:
            left = window_of(plan, t.isoweekday() % 7, e["when"]["time"])
            late = max(window_min, min(60, (left or 0) // 2))
        if now - t < timedelta(minutes=late):
            yield e, t


def _dry():
    """A dry run keeps its own memory of what it "used", so going live starts with everything still to do."""
    return "dry" if (config.load_profile().get("automation") or {}).get("dry_run") else ""


def _site_key(e, item):
    """When a site was last tested."""
    return f"{_dry()}site:{e['unique']}:{item['domain']}"


def advance(store, e, item):
    """A run was attempted on this item: the next run takes the one after it."""
    if not item:
        return
    if e.get("unique") in WEB:
        store.meta(_site_key(e, item), str(time.time()))
    elif item in (e.get("items") or []):
        store.meta(f"{_dry()}rot:{e['unique']}", str(e["items"].index(item) + 1))


def runnable(store, e, peek=False, at=None):
    """(item, inputs, mark, problem): the next item in the rotation that has something to run on (at: as it will be then).
    An actor with no new article is skipped for this run, so the rotation keeps moving."""
    items = e.get("items") or []
    if KIND.get(e["unique"], "none") == "none":
        ins, mark = inputs_for(store, e, None)
        return None, ins, mark, None
    if not items:
        return None, None, None, "nothing to run on yet"
    if e.get("unique") in WEB:
        return _next_site(store, e, items, peek, at)
    key = f"{_dry()}rot:{e['unique']}"
    start = int(store.meta(key) or 0)
    problems = []
    for n in range(len(items)):
        item = items[(start + n) % len(items)]
        ins, mark = inputs_for(store, e, item)
        if ins is not None:
            if not peek:
                advance(store, e, item)
            return item, ins, mark, None
        problems.append(f"{(item.get('name') or item.get('domain') or '?')}: {mark}")
    return None, None, None, "; ".join(problems[:3])


def _next_site(store, e, items, peek, at=None):
    """The most overdue website. A site is due again after its own interval (weekly or monthly)."""
    now = at or time.time()
    def wait(it):         # (days until due, last tested); negative = overdue; a site without an interval is always due
        last = float(store.meta(_site_key(e, it)) or 0)
        return round((last - now) / 86400 + 7 * int(it.get("every_weeks") or 0)), last
    it = min(items, key=wait)
    if wait(it)[0] > 1:
        return None, None, None, "every website was tested recently enough"
    ins, mark = inputs_for(store, e, it)
    if ins is not None and not peek:
        advance(store, e, it)
    return (it, ins, mark, None) if ins is not None else (None, None, None, mark)


def inputs_for(store, e, item):
    """Perception inputs for one run of an entry, or (None, reason). Returns (inputs, mark) where mark records what to
    remember once the run starts (an article ID already used)."""
    k = KIND.get(e["unique"], "none")
    if k == "none":
        return [], None
    if k == "articles":
        from . import ti_lookup
        try:
            if item["kind"] in ("actor", "tool"):
                art, why = ti_lookup.newest_for(store, item["name"], e["unique"])
            elif item["kind"] == "cves":
                art, why = ti_lookup.newest_exploited_cve_article(store, e["unique"])
            elif item["kind"] == "url":
                if item["url"] in ti_lookup._seen(store, e["unique"]):
                    return None, "this article has already been analysed"
                return [{"key": "article", "type": "defenderThreatIntelligenceId", "values": [item["url"]]}], ("ti", item["url"])
            else:
                art, why = ti_lookup.newest_article(store, e["unique"])
        except ti_lookup.TIUnavailable as ex:
            return None, str(ex)
        return (ti_lookup.article_input(art), ("ti", art["id"])) if art else (None, why)
    if k == "subscriptions":
        return [{"key": "subscription", "type": "azureSubscriptionId", "values": [item["subscription_id"]]}], None
    if k == "identities":
        return [{"key": "subscription", "type": "azureSubscriptionId", "values": [item["subscription_id"]]},
                {"key": "identity", "type": "azureIdentityId", "values": [item["identity_resource_id"]]}], None
    if k == "targets":
        ins = [{"key": "target", "type": "target", "values": [item["domain"]]}]
        o = e.get("options") or {}
        if e["unique"] == "red-web-pentest":
            if o.get("exclusions"):
                ins.append({"key": "target-exclusions", "type": "targetExclusions", "values": o["exclusions"]})
            if o.get("attack_categories"):
                ins.append({"key": "attack-category", "type": "attackCategory", "values": o["attack_categories"]})
            ins.append({"key": "action-approval", "type": "actionApproval", "values": ["not-required" if o.get("autonomous") or (o.get("autonomous_staging") and item.get("staging")) else "required"]})
        return ins, None
    return None, "this playbook starts from incidents or alerts, not a schedule"


def day_label(t, now):
    d = (t.date() - now.date()).days
    return ("Today" if d == 0 else "Tomorrow" if d == 1 else f"{t:%a} {t.day} {t:%b}") + f" {t:%H:%M}"


def preview(store, plan):
    """When the next scheduled run of each ready entry is and what it would use, without starting anything."""
    from .actions import local_now
    out, now = {}, local_now()
    for e in _scheduled(plan):
        k = KIND.get(e["unique"], "none")
        t = next_time(plan, e, now)
        try:
            item, ins, mark, why = runnable(store, e, peek=True)
            if e["unique"] in WEB and t:        # a site tested today is due again by a later start time: say which one
                slots = [s for s in (slot_on(plan, e, now + timedelta(days=d)) for d in range(64)) if s and s > now]
                for s in slots:
                    item, ins, mark, why = runnable(store, e, peek=True, at=time.time() + (s - now).total_seconds())
                    if ins is not None:
                        t = s
                        break
        except Exception as ex:             # one lookup that fails must not hide the others
            item, ins, why = None, None, f"could not look it up now ({str(ex)[:120]})"
        at = day_label(t, now) if t else ""
        if ins is None:
            out[e["unique"]] = {"item": item, "uses": None, "problem": why, "at": at}
            continue
        who = (item or {}).get("name") or (item or {}).get("label") or (item or {}).get("domain") or ""
        if k == "none":
            label = "the whole tenant"
        elif k == "articles" and item.get("kind") in ("actor", "tool", "cves"):
            label = f"{who}: \u201c{ins[0].get('displayName', '')}\u201d"
        elif k == "articles":
            label = ins[0].get("displayName") or ins[0]["values"][0]
        else:
            label = who or ins[0]["values"][0]
        out[e["unique"]] = {"item": item, "uses": label, "problem": None, "at": at}
    return out


def legacy_schedules(plan):
    """Plan v2 -> the old flat 'schedules' list some views still read (agent slots on the dial)."""
    from .actions import local_now
    out, now = [], local_now()
    for e in _scheduled(plan):               # only the days it really runs in the coming week
        days = sorted({t.isoweekday() % 7 for t in (slot_on(plan, e, now + timedelta(days=d)) for d in range(7)) if t})
        if days:
            out.append({"id": e["unique"], "playbook": e["playbook"], "days": days, "time": e["when"]["time"],
                        "why": e.get("why", ""), "owner": e.get("owner", ""), "runs_per_week": e.get("runs_per_week", 0)})
    return out


def watchdog_rules(plan):
    """automation.watchdog values from the reactive entries (Investigate attack, Triage alert)."""
    by = {e["unique"]: e for e in plan.get("playbooks", [])}
    inv, tri = by.get("investigate-incident"), by.get("triage-security-copilot")
    r = (inv or {}).get("rules") or {}
    return {"enabled": bool(inv and inv.get("enabled")) or bool(tri and tri.get("enabled")),
            "playbook": "Investigate attack", "after_min": int(r.get("after_min", 15)),
            "severities": r.get("severities", ["high", "medium"]) if inv and inv.get("enabled") else [],
            "after_hours_severities": (r["after_hours_severities"] if r.get("after_hours_severities") is not None else r.get("severities", [])) if inv and inv.get("enabled") else [],
            "max_per_day": int(r.get("max_per_day") or 0), "sources": sources.clean(r.get("sources")),
            "crown_jewels": r.get("crown_jewels", []) if inv and inv.get("enabled") else [], "exclusions": r.get("exclusions", []),
            "triage": ({**(tri.get("rules") or {}), "enabled": True} if tri and tri.get("enabled") else {"enabled": False}),
            # when agents wait for business hours, a Friday evening incident must still be young enough on Monday morning
            "max_age_hours": 96 if inv and inv.get("enabled") and r.get("after_hours_severities") is not None and set(r.get("severities") or []) - set(r["after_hours_severities"]) else 48, "include_backlog": False}


def strip(plan):
    """Drop computed and private fields before saving."""
    keep = json.loads(json.dumps(plan))
    for e in keep.get("playbooks", []):
        for k in ("_inputs", "help", "notes", "status", "status_text", "when_text", "runs_per_week", "price_usd", "price_listed", "cost_per_month_usd", "coverage", "kind", "warning", "source_names"):
            e.pop(k, None)
    for k in ("estimate", "counts", "month", "limit_note"):
        keep.pop(k, None)
    return keep


def summary(plan):
    """The schedule as plain text (command line)."""
    e_ = plan["estimate"]
    out = [f"{plan['tz_name']} · working days {', '.join(DAYN[d] for d in plan['workdays'])} · daily limit {plan['daily_cap']}", ""]
    for e in plan["playbooks"]:
        out += [f"{e['playbook']:<34}{e['when_text'] if e['enabled'] else 'Off'}", f"    {e['why']}"]
    out += ["", f"About {e_['sessions_per_week']} runs a week, ${e_['cost_per_month_usd']:,} a month"
            + (f" of ${plan['budget_usd']:,}" if plan.get("budget_usd") is not None else " (no budget set)")]
    return "\n".join(out + ["  note: " + n for n in plan["notes"]])
