"""The customer's schedule: one entry per Perception playbook, suggested from the onboarding answers,
then kept, changed or switched off by the customer (setup wizard, and the Schedule page afterwards).

Entry
  playbook, unique         Perception display name and uniqueName
  enabled                  on/off
  mode                     schedule | reactive (incidents/alerts) | manual (runs only when someone clicks Run now)
  when                     {"days": [0-6, 0=Sun], "time": "HH:MM", "every_weeks": 1|2|4}   (schedule mode)
  rules                    reactive mode: severities, after-hours severities, delay, crown jewels, exclusions
  items                    what it runs on; each scheduled run takes the next item (rotation)
  options                  extra inputs (web pen test exclusions, test categories, autonomous mode)
  why, owner, suggested    plain-language reason, who reviews the output, whether it is the suggested value
"""
import json
import math
from datetime import timedelta

from . import config

DAYN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
COST_PER_SESSION = 6.0

# What each playbook runs on, derived from its Perception input contract (list_playbooks), plus guidance.
KIND = {
    "analyze-article": "articles", "proactive-protection": "articles",
    "run-reconnaissance": "subscriptions", "assess-identity-risk": "identities",
    "red-web-pentest": "targets", "find-fix-web-app-security-risks": "targets",
    "investigate-incident": "incidents", "triage-security-copilot": "alerts",
}
REACTIVE = {"investigate-incident", "triage-security-copilot"}
HELP = {
    "articles": "Each run analyses one threat intelligence article. Add the actors and tools you track: every run takes the next one and uses the newest article about it that has not been run yet.",
    "subscriptions": "Each run maps attack paths in one Azure subscription. Runs rotate through the list.",
    "identities": "Each run assesses one user-assigned managed identity (and the subscription it lives in). Runs rotate through the list.",
    "targets": "Each run tests one verified domain, only at the scheduled time. Domains must be verified in Perception's Web App Pen Test agent first.",
    "incidents": "Starts an investigation on incidents no agent has picked up, by the rules below.",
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
                           "Runs safely: nothing is changed or left behind."],
    "assess-identity-risk": ["Needs the Recon Agent set up with roles on the identity's subscription.",
                             "Rerun after material identity or configuration changes."],
    "investigate-incident": ["Incidents up to 30 days old.",
                             "The agent identity must be in the device groups it investigates (the setup wizard checks this)."],
    "triage-security-copilot": ["Perception can triage supported alert types automatically (Perception → Agents → Triage → Edit supported alerts). This rule covers alerts that are left uncovered.",
                                "Supported: user-reported phishing, many identity, cloud, container and OAuth alerts, one endpoint alert type. Resolved alerts are not triaged."],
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
def suggest(answers, contracts):
    """A complete schedule across every playbook in the tenant, from the onboarding answers."""
    from . import presets
    a = {**presets.defaults(), **(answers or {})}
    names = [c["displayName"] for c in contracts]
    base = presets.build(a, names)          # sizing rules (capacity, budget) live in presets.py
    by_pb = {}
    for s in base["schedules"]:
        by_pb.setdefault(s["playbook"], []).append(s)
    t = a["org.team"]
    work = base["workdays"]
    start = presets.h_of(a["org.business_hours"][0])
    out = []

    def when(days, time_h, every=1):
        return {"days": sorted(set(days)), "time": presets.hhmm(time_h), "every_weeks": every}

    for c in contracts:
        u, name = c.get("uniqueName"), c["displayName"]
        e = {"playbook": name, "unique": u, "enabled": False, "mode": "schedule", "when": when(work[:1], start),
             "items": [], "options": {}, "why": "", "owner": "", "suggested": True, "setup": c.get("setupStatus", "ready")}
        rows = by_pb.get(name, [])
        if u == "investigate-incident":
            w = base["watchdog"]
            e.update(mode="reactive", enabled=True, why=w["why"], owner="SOC analysts",
                     rules={k: w[k] for k in ("severities", "after_hours_severities", "after_min", "crown_jewels", "exclusions")},
                     est_per_day=w["est_per_day"])
        elif u == "triage-security-copilot":
            e.update(mode="reactive", enabled=False, owner="L1 analysts",
                     rules={"severities": ["low", "medium"], "after_min": 5, "max_alerts_per_incident": 5},
                     est_per_day=round(presets.INCIDENTS_MID[a["reactive.incidents_per_day"]] * .7, 1),
                     why="Off until the Triage Agent is confirmed working in this tenant. When on, alerts in incidents no agent "
                         "has picked up get a verdict, and Investigate attack keeps handling the severities it covers.")
        elif u == "proactive-protection":
            rot = next((r for r in rows if r["id"] == "actors"), None)
            cve = next((r for r in rows if r["id"] == "cves"), None)
            items = (rot["resolver"]["items"] if rot else []) + ([{"kind": "cves", "name": "Newest actively exploited CVE"}] if cve else [])
            days = (rot["days"] if rot else []) + (cve["days"] if cve else [])
            e.update(enabled=bool(items), items=items, owner=(rot or cve or {}).get("owner", "Detection engineers"),
                     when=when(days or work[:1], start + 1),
                     why=" ".join(x["why"] for x in (rot, cve) if x) or "Add the actors and tools you track to start.")
        elif u == "analyze-article":
            r = next((r for r in rows if r["id"] == "new_intel"), None)
            e.update(enabled=bool(r), items=[{"kind": "newest", "name": "Newest Microsoft threat intelligence"}], owner="Threat intelligence analysts",
                     when=when(r["days"], start) if r else when(work[:1], start),
                     why=r["why"] if r else "Weekly analysis of the newest Microsoft threat intelligence.")
        elif u == "run-reconnaissance":
            subs = a["exposure.subscriptions"] or []
            items = [{"kind": "subscription", "subscription_id": s["subscription_id"], "name": s.get("name") or s["subscription_id"][:8],
                      "critical": bool(s.get("critical"))} for s in sorted(subs, key=lambda s: not s.get("critical"))]
            n = max(1, min(len(items), len(work), 2 if t["exposure_analysts"] >= 2 else 1 if t["exposure_analysts"] else 1))
            e.update(enabled=bool(items), items=items, owner="Cloud exposure analysts", when=when(presets.spread(work, n), start + 1.5),
                     why=(f"{len(items)} subscriptions, critical ones first; {n} a week, so each is covered every "
                          f"{math.ceil(len(items) / n)} week(s).") if items else "Add the Azure subscriptions to map.")
        elif u == "assess-identity-risk":
            ids = a["identity.managed_identities"] or []
            r = rows[0] if rows else None
            e.update(enabled=bool(ids and t["identity_engineers"]), owner="Identity security engineers",
                     items=[{"kind": "identity", **x} for x in ids], when=when(r["days"], start + 2) if r else when(work[:1], start + 2),
                     why=r["why"] if r else "Add the user-assigned managed identities to assess.")
        elif u in ("red-web-pentest", "find-fix-web-app-security-risks"):
            web = [r for r in base["schedules"] if r["id"].startswith("web_")]
            mine = [r for r in web if r["playbook"] == name]
            sites = [{"kind": "target", "domain": r["resolver"]["target"]} for r in mine]
            first = mine[0]["resolver"] if mine else {}
            e.update(enabled=bool(mine), items=sites, owner="Web application security testers",
                     when=when(sorted({d for r in mine for d in r["days"]}) or work[1:2], presets.h_of(mine[0]["time"]) if mine else 20),
                     options={"exclusions": first.get("exclusions") or [], "attack_categories": [],
                              "autonomous": first.get("action_approval") == "not required"} if u == "red-web-pentest" else {},
                     why=" ".join(r["why"] for r in mine) or ("Pen test only: finds issues and reports them." if u == "red-web-pentest"
                                                              else "Finds issues and proposes WAF fixes for approval."))
        elif u == "prioritize-posture":
            r = rows[0] if rows else None
            e.update(enabled=bool(r), owner="Exposure management lead", when=when(r["days"], presets.h_of(r["time"])) if r else when(work[:1], start),
                     why=r["why"] if r else "Weekly re-prioritisation of posture issues.")
        elif u == "phishing-resistant-authentication":
            on = bool(a["identity.ca_mfa_programme"] or t["identity_engineers"])
            e.update(enabled=on, owner="Identity security engineers", when=when(work[-1:], start + 2, 1 if a["identity.ca_mfa_programme"] else 4),
                     why=("Weekly alongside your Conditional Access / MFA programme." if a["identity.ca_mfa_programme"]
                          else "Monthly review of where credentials can still be phished."))
        elif u == "threat-informed-posture-hardening":
            on = bool(t["identity_engineers"])
            e.update(enabled=on, owner="Identity security engineers", when=when(work[-2:-1] or work[:1], start + 2, 2),
                     why="Every two weeks: closes identity attack paths that threat actors are using in your environment.")
        else:   # a playbook this cockpit does not know yet: offered for manual runs
            e.update(mode="manual", why="New playbook: run it manually from the cockpit until a schedule is agreed.")
        e["_inputs"] = [i for t_ in c.get("triggers", []) for i in t_.get("inputs", [])]
        out.append(e)
    plan = {"version": 2, "tz_name": base["tz_name"], "tz_offset_h": base["tz_offset_h"], "workdays": work,
            "business_hours": base["business_hours"], "handovers": base["handovers"], "daily_cap": base["daily_cap"],
            "budget_usd": a["platform.scu_budget"], "notes": base["notes"], "playbooks": out}
    return finish(plan, contracts)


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


def status(e):
    """(code, text) for one entry."""
    k = KIND.get(e.get("unique"), "none")
    if not e.get("enabled"):
        return "off", "Off"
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
    if k == "identities" and any(not (i.get("subscription_id") and i.get("identity_resource_id")) for i in e["items"]):
        return "needs_input", "Every identity needs its subscription and resource ID."
    return "ready", "Ready"


def describe_when(e):
    if e["mode"] == "reactive":
        r = e.get("rules") or {}
        return f"When an incident is uncovered for {r.get('after_min', 15)} min · {', '.join(r.get('severities') or [])}"
    if e["mode"] == "manual":
        return "Manual"
    w = e.get("when") or {}
    days, every = w.get("days") or [], int(w.get("every_weeks") or 1)
    if not days:
        return "No days chosen"
    freq = {1: "", 2: "Every 2 weeks · ", 4: "Monthly · "}.get(every, f"Every {every} weeks · ")
    return f"{freq}{', '.join(DAYN[d] for d in days)} at {w.get('time', '09:00')}"


def finish(plan, contracts=None):
    """Recompute status, estimate and the cockpit-facing summary after any change."""
    setup = {c.get("uniqueName"): c.get("setupStatus", "ready") for c in (contracts or [])}
    for e in plan["playbooks"]:
        if e.get("unique") in setup:
            e["setup"] = setup[e["unique"]]
        e["kind"] = KIND.get(e.get("unique"), "none")
        e["help"] = HELP.get(e["kind"], "")
        e["notes"] = NOTES.get(e.get("unique"), [])
        e["status"], e["status_text"] = status(e)
        e["when_text"] = describe_when(e)
        e["runs_per_week"] = round(runs_per_week(e), 1)
        n = len(e.get("items") or [])
        e["coverage"] = (f"each of the {n} is covered every {math.ceil(n / e['runs_per_week'])} week(s)"
                         if e["mode"] == "schedule" and n > 1 and e["runs_per_week"] else "")
    wk = sum(e["runs_per_week"] for e in plan["playbooks"] if e["status"] == "ready")
    plan["estimate"] = {"sessions_per_week": round(wk, 1), "cost_per_month_usd": round(wk * 4.3 * COST_PER_SESSION),
                        "budget_usd": plan.get("budget_usd"),
        "assumption": f"planning figure of ${COST_PER_SESSION:.0f} a session; Perception bills per agent outcome (see aka.ms/perceptioncostestimator)"}
    plan["counts"] = {s: sum(1 for e in plan["playbooks"] if e["status"] == s) for s in ("ready", "needs_input", "needs_setup", "off")}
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
        w = e.get("when") or {}
        w["days"] = sorted({int(d) for d in w.get("days") or [] if 0 <= int(d) <= 6})
        w["every_weeks"] = int(w.get("every_weeks") or 1) if int(w.get("every_weeks") or 1) in (1, 2, 4) else 1
        hh, mm = (str(w.get("time") or "09:00").split(":") + ["0"])[:2]
        w["time"] = f"{min(23, max(0, int(hh))):02d}:{min(59, max(0, int(mm))):02d}"
        e["when"] = w
    if "daily_cap" in changes:
        plan["daily_cap"] = max(1, int(changes["daily_cap"]))
    return finish(plan)


# ---------------------------------------------------------------- running
def due(plan, now, window_min=10):
    """Entries whose scheduled time is within the window right now (account local time)."""
    dow = now.isoweekday() % 7
    week = now.isocalendar()[1]
    h = now.hour + now.minute / 60
    for e in plan.get("playbooks", []):
        if e.get("mode") != "schedule" or e.get("status") != "ready":
            continue
        w = e["when"]
        hh, mm = w["time"].split(":")
        if dow in w["days"] and week % int(w.get("every_weeks") or 1) == 0 and 0 <= (h - (int(hh) + int(mm) / 60)) * 60 < window_min:
            yield e


def next_item(store, e, peek=False):
    items = e.get("items") or []
    if not items:
        return None
    key = f"rot:{e['unique']}"
    i = int(store.meta(key) or 0)
    if not peek:
        store.meta(key, str(i + 1))
    return items[i % len(items)]


def runnable(store, e, peek=False):
    """(item, inputs, mark, problem): the next item in the rotation that has something to run on.
    An actor with no new article is skipped for this run, so the rotation keeps moving."""
    items = e.get("items") or []
    if KIND.get(e["unique"], "none") == "none":
        ins, mark = inputs_for(store, e, None)
        return None, ins, mark, None
    if not items:
        return None, None, None, "nothing to run on yet"
    key = f"rot:{e['unique']}"
    start = int(store.meta(key) or 0)
    problems = []
    for n in range(len(items)):
        item = items[(start + n) % len(items)]
        ins, mark = inputs_for(store, e, item)
        if ins is not None:
            if not peek:
                store.meta(key, str(start + n + 1))
            return item, ins, mark, None
        problems.append(f"{(item.get('name') or item.get('domain') or '?')}: {mark}")
    return None, None, None, "; ".join(problems[:3])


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
                art, why = ti_lookup.newest_for(store, item["name"])
            elif item["kind"] == "cves":
                art, why = ti_lookup.newest_exploited_cve_article(store)
            elif item["kind"] == "url":
                return [{"key": "article", "type": "defenderThreatIntelligenceId", "values": [item["url"]]}], None
            else:
                arts = [x for x in ti_lookup.search_articles("Microsoft Threat Intelligence", top=10)]
                seen = ti_lookup._seen(store)
                art = next((x for x in arts if x["id"] not in seen), None)
                why = None if art else "no new threat intelligence article since the last run"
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
            ins.append({"key": "action-approval", "type": "actionApproval", "values": ["not-required" if o.get("autonomous") else "required"]})
        return ins, None
    return None, "this playbook starts from incidents or alerts, not a schedule"


def preview(store, plan):
    """What the next scheduled run of each ready entry would use, without starting anything."""
    out = {}
    for e in plan.get("playbooks", []):
        if e.get("mode") != "schedule" or e.get("status") != "ready":
            continue
        k = KIND.get(e["unique"], "none")
        item, ins, mark, why = runnable(store, e, peek=True)
        if ins is None:
            out[e["unique"]] = {"item": item, "uses": None, "problem": why}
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
        out[e["unique"]] = {"item": item, "uses": label, "problem": None}
    return out


def legacy_schedules(plan):
    """Plan v2 -> the old flat 'schedules' list some views still read (agent slots on the dial)."""
    out = []
    for e in plan.get("playbooks", []):
        if e.get("mode") == "schedule" and e.get("status") == "ready":
            out.append({"id": e["unique"], "playbook": e["playbook"], "days": e["when"]["days"], "time": e["when"]["time"],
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
            "after_hours_severities": r.get("after_hours_severities") or r.get("severities", []) if inv and inv.get("enabled") else [],
            "crown_jewels": r.get("crown_jewels", []), "exclusions": r.get("exclusions", []),
            "triage": ({**(tri.get("rules") or {}), "enabled": True} if tri and tri.get("enabled") else {"enabled": False}),
            "max_age_hours": 48, "include_backlog": False}


def strip(plan):
    """Drop computed and private fields before saving."""
    keep = json.loads(json.dumps(plan))
    for e in keep.get("playbooks", []):
        for k in ("_inputs", "help", "notes", "status", "status_text", "when_text", "runs_per_week", "coverage", "kind"):
            e.pop(k, None)
    for k in ("estimate", "counts"):
        keep.pop(k, None)
    return keep
