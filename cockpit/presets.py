"""Onboarding answers -> schedule plan, using only Perception's built-in playbooks.

python3 -m cockpit.presets answers.json [--playbooks playbooks.json] [--out plan.json]

Principles
  * Capacity before coverage: every proactive schedule is sized to what the people who review its output can absorb.
  * Built-in playbooks only; a playbook the tenant lacks is skipped or swapped for its fallback, with a note.
  * Budget-aware: the plan's expected sessions are compared with the monthly budget and trimmed lowest-value first.
  * Every entry explains itself ("why"), so the customer can review the plan before anything runs.
Days are 0=Sun .. 6=Sat in the account's local time.
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
Q = json.loads((ROOT / "onboarding" / "questionnaire.json").read_text())
WEEK = {"Mon-Fri": [1, 2, 3, 4, 5], "Sun-Thu": [0, 1, 2, 3, 4], "Mon-Sat": [1, 2, 3, 4, 5, 6], "7 days": [0, 1, 2, 3, 4, 5, 6]}
TZ = {"Asia/Dubai (GST, UTC+4)": ("GST", 4), "Asia/Riyadh (UTC+3)": ("AST", 3), "Europe/London": ("UK", 0), "UTC": ("UTC", 0)}
DAYN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
INCIDENTS_MID = {"<5": 3, "5-20": 12, "20-100": 50, "100+": 150}
SEV_SHARE = {"High": .2, "Medium": .4, "Low": .3, "Informational": .1}
COST_PER_SESSION = 6.0  # USD, rough planning figure for an average session; replace with the tenant's real average after a week
ALL_PLAYBOOKS = ["Triage alert", "Investigate attack", "Extract threat intelligence", "Detect emerging threats", "Protect against a threat",
                 "Identify attack paths", "Assess identity risks", "Plan for posture remediation", "Reduce exposures risk",
                 "Run web pen test", "Protect web app"]


def defaults():
    """Answers with every question at its default (the wizard starts from this)."""
    a = {}
    for s in Q["sections"]:
        for q in s["questions"]:
            if q["type"] == "table" and q.get("rows"):
                a[q["id"]] = {r["id"]: r["default"] for r in q["rows"]}
            else:
                a[q["id"]] = q.get("default")
    return a


def hhmm(h):
    return f"{int(h):02d}:{int(round((h % 1) * 60)):02d}"


def h_of(t):
    hh, mm = t.split(":")
    return int(hh) + int(mm) / 60


def spread(days, n):
    """Pick n days spread across the working week."""
    if n <= 0:
        return []
    if n >= len(days):
        return list(days)
    step = len(days) / n
    return [days[int(i * step)] for i in range(n)]


def parse_window(w):
    """'Tue 20:00-23:00' -> (2, 20.0, 23.0); 'Thu 22:00' -> (4, 22.0, 23.0)"""
    d, rng = w.split()[0], w.split()[1]
    s, e = (rng.split("-") + [None])[:2]
    return DAYN.index(d[:3]), h_of(s), h_of(e) if e else h_of(s) + 1


def build(answers, available=None):
    a = {**defaults(), **answers}
    av = set(available or ALL_PLAYBOOKS)
    t = a["org.team"]
    tz_name, tz_off = TZ.get(a["org.timezone"], ("UTC", 0))
    days = WEEK.get(a["org.workweek"], WEEK["Mon-Fri"])
    start, end = h_of(a["org.business_hours"][0]), h_of(a["org.business_hours"][1])
    plan = {"tz_name": tz_name, "tz_offset_h": tz_off, "workdays": days, "business_hours": a["org.business_hours"],
            "handovers": [int(h_of(x)) for x in (a.get("org.handovers") or [])] if a["org.coverage"] != "Business hours only" else [],
            "schedules": [], "notes": [], "skipped": []}

    def pb(name, fallback=None):
        if name in av:
            return name
        if fallback and fallback in av:
            plan["notes"].append(f"'{name}' is not available in this tenant; using '{fallback}' instead.")
            return fallback
        plan["skipped"].append(f"'{name}' is not available in this tenant.")
        return None

    def add(sid, playbook, agent, why, run_days, time_h, resolver, owner, runs_week, priority):
        if not playbook or runs_week <= 0:
            return
        plan["schedules"].append({"id": sid, "playbook": playbook, "agent": agent, "why": why, "days": run_days, "time": hhmm(time_h),
                                  "resolver": resolver, "owner": owner, "runs_per_week": round(runs_week, 2), "priority": priority})

    # ---------- reactive: watchdog ----------
    band = a["reactive.incidents_per_day"]
    sev = a.get("reactive.auto_severities") or {"<5": ["High", "Medium", "Low"], "5-20": ["High", "Medium"],
                                                 "20-100": ["High"], "100+": ["High"]}[band]
    after_sev = ["High", "Medium"] if a["reactive.after_hours"].startswith("Investigate everything") else sev
    delay = max(5, min(int(a["reactive.first_look_sla_min"]) // 2, 30))
    inv_day = INCIDENTS_MID[band] * sum(SEV_SHARE[s] for s in sev)
    plan["watchdog"] = {"enabled": True, "playbook": pb("Investigate attack"), "severities": [s.lower() for s in sev],
                        "after_hours_severities": [s.lower() for s in after_sev], "after_min": delay,
                        "crown_jewels": a["reactive.crown_jewels"], "exclusions": a["reactive.exclusions"],
                        "include_backlog": False, "why": f"{band} incidents a day and a {a['reactive.first_look_sla_min']}-minute first-look target: "
                        f"an agent investigates {', '.join(sev).lower()} incidents no one has picked up after {delay} minutes"
                        + (f", and {', '.join(after_sev).lower()} outside business hours." if after_sev != sev else "."),
                        "est_per_day": round(inv_day, 1)}
    if a["reactive.alerts_per_day"] in ("<50", "50-500") and "Triage alert" in av:
        plan["notes"].append("Per-alert triage is suitable at your alert volume; it is switched on per account once the Triage Agent is verified in the tenant.")
    if a["platform.keep_native_auto"]:
        plan["notes"].append("Perception's own automatic triggers stay on; the watchdog only acts on incidents they leave uncovered.")

    # ---------- threat intelligence and detection ----------
    actors = list(dict.fromkeys(a["threat.actors"] + (Q["sector_actor_suggestions"].get(a["org.sector"], []) if a["threat.use_sector_suggestions"] else [])))
    tools = list(a["threat.tools"])
    targets = [{"kind": "actor", "name": n} for n in actors] + [{"kind": "tool", "name": n} for n in tools]
    if a["threat.rule_maturity"] == "None":
        plan["notes"].append("No detections exist yet for your actors, so each actor's first run will produce a larger package for review.")
    if targets:
        if t["detection_engineers"] > 0:
            cap = t["detection_engineers"] * a["threat.reviews_per_engineer_week"]
            playbook, owner, unit = pb("Protect against a threat"), "Detection engineers", "detection package"
        else:
            cap = max(1, t["ti_analysts"] * 3)
            playbook, owner, unit = pb("Extract threat intelligence"), "Threat intelligence analysts", "intelligence report"
            plan["notes"].append("No detection engineers: actors get intelligence reports only (no detection proposals).")
        n = min(len(targets), cap, len(days))
        cycle = math.ceil(len(targets) / n) if n else 0
        add("actors", playbook, "Threat Intel → Recon → Detection → Posture", f"{len(targets)} tracked actors and tools; your team can review about {cap} "
            f"{unit}s a week, so {n} run{'s' if n > 1 else ''} a week, each actor every {cycle} week{'s' if cycle > 1 else ''}.",
            spread(days, n), start + 1, {"kind": "rotation", "items": targets}, owner, n, 2)
    cad = a.get("threat.new_intel_cadence") or ("Daily" if t["ti_analysts"] >= 2 else "Twice a week" if t["ti_analysts"] == 1 else "Weekly")
    nd = {"Daily": len(days), "Twice a week": 2, "Weekly": 1}[cad]
    add("new_intel", pb("Detect emerging threats", "Extract threat intelligence"), "Threat Intel (+ Detection)",
        f"{cad} analysis of new intelligence from {' and '.join(a['threat.sources'])}.", spread(days, nd), start,
        {"kind": "feed", "sources": a["threat.sources"], "urls": a["threat.feed_urls"]}, "Threat intelligence analysts", nd, 3)
    if a["threat.cve_policy"] != "None" and t["detection_engineers"] + t["exposure_analysts"] > 0:
        add("cves", pb("Protect against a threat"), "Threat Intel → Recon → Detection → Posture",
            f"Weekly check of {a['threat.cve_policy'][0].lower() + a['threat.cve_policy'][1:]}: is the newest one reachable in your estate and covered by detections?",
            spread(days, 3)[1:2] or days[:1], start + 2, {"kind": "feed", "sources": ["exploited_cves"], "policy": a["threat.cve_policy"]},
            "Exposure and detection", 1, 3)

    # ---------- exposure ----------
    subs = a["exposure.subscriptions"] or []
    crit = [s for s in subs if s.get("critical")]
    other = [s for s in subs if not s.get("critical")]
    per_crit = 2 if t["exposure_analysts"] >= 2 else 1 if t["exposure_analysts"] >= 1 else 0.25
    for i, s in enumerate(crit):
        add(f"recon_{i}", pb("Identify attack paths"), "Recon", f"Critical subscription {s.get('name') or s['subscription_id'][:8]}: attack paths "
            f"{'twice a week' if per_crit == 2 else 'weekly' if per_crit == 1 else 'monthly (no exposure analyst)'}.",
            spread(days, max(1, int(per_crit)))[:max(1, int(per_crit))], start + 1.5 + i * .25, {"kind": "static", "subscription": s["subscription_id"]},
            "Cloud exposure analysts", per_crit, 2)
    if other:
        add("recon_other", pb("Identify attack paths"), "Recon", f"{len(other)} other subscriptions: one each in rotation, monthly coverage.",
            spread(days, 1), start + 3, {"kind": "rotation", "items": [{"kind": "subscription", "subscription": s["subscription_id"], "name": s.get("name")} for s in other]},
            "Cloud exposure analysts", min(len(other), 4) / 4 * 1, 4)
    if not subs:
        plan["notes"].append("No subscriptions listed yet: the wizard lists your subscriptions so Recon can map attack paths.")
    pcad = a.get("exposure.posture_cadence") or ("Daily" if t["exposure_lead"] >= 1 and t["exposure_analysts"] >= 1 else "Weekly")
    pd = {"Daily": len(days), "Weekly": 1, "Every two weeks": .5}[pcad]
    add("posture", pb("Plan for posture remediation"), "Posture Prioritization", f"{pcad} re-prioritisation of posture issues for the exposure lead.",
        spread(days, max(1, int(pd))), start - .5 if pd > 1 else start, {"kind": "none"}, "Exposure management lead", pd, 2)
    if a["exposure.remediation_appetite"] != "Recommend only" and t["remediation_engineers"] >= 1:
        cw = parse_window(a["exposure.change_windows"][0]) if a["exposure.change_windows"] else (days[-1], 22, 23)
        add("reduce_risk", pb("Reduce exposures risk"), "Risk Reduction", f"Weekly remediation plan, ready the working day before your change window ({a['exposure.change_windows'][0] if a['exposure.change_windows'] else 'end of week'}).",
            [(cw[0] - 1) % 7], start + 2, {"kind": "exposure_recommendations"}, "Remediation engineers", 1, 3)

    # ---------- identity ----------
    ids = a["identity.managed_identities"] or []
    if ids and t["identity_engineers"] >= 1:
        cap = t["identity_engineers"] * a["identity.identities_per_engineer_week"]
        n = min(len(ids), cap)
        add("identity", pb("Assess identity risks"), "Recon", f"{len(ids)} managed identities; your identity team can act on about {cap} findings a week, so {n} assessed per week in rotation.",
            spread(days, min(n, len(days))), start + 2, {"kind": "rotation", "items": [{"kind": "identity", **x} for x in ids]}, "Identity security engineers", n, 3)
    elif not ids:
        plan["notes"].append("No managed identities listed yet: the wizard can list high-privilege identities to assess.")
    if a["identity.ca_mfa_programme"]:
        plan["notes"].append("Conditional Access / MFA programme in progress: the Identity Risk Reduction agent is recommended weekly alongside it (approved by " + a["identity.approval"] + ").")

    # ---------- web apps ----------
    sites = [s for s in (a["webapp.sites"] or []) if s.get("verified")]
    for s in a["webapp.sites"] or []:
        if not s.get("verified"):
            plan["skipped"].append(f"{s['domain']}: not verified, so it cannot be tested yet.")
    windows = [parse_window(w) for w in a["webapp.test_windows"]] or [(days[1], 20, 23)]
    cap = t["appsec_testers"] * 4
    wplay = pb("Protect web app" if a["webapp.mode"].startswith("Find and fix") else "Run web pen test", "Run web pen test")
    weekly = []
    for s in sites:
        crit_s = (s.get("criticality") or "").lower() in ("high", "critical")
        staging = (s.get("environment") or "").lower() == "staging"
        per = 1 if (crit_s or staging) else .25
        weekly.append((s, per))
    total = sum(p for _, p in weekly)
    scale = min(1, cap / total) if total else 1
    for i, (s, per) in enumerate(weekly):
        w = windows[i % len(windows)]
        auto = a["webapp.autonomous"] == "Yes" or (a["webapp.autonomous"] == "Staging only" and (s.get("environment") or "").lower() == "staging")
        add(f"web_{i}", wplay, "Web App Pen Test" + (" + Web App Risk Reduction" if wplay == "Protect web app" else ""),
            f"{s['domain']} ({s.get('environment', 'prod')}, {s.get('criticality', 'normal')}): "
            f"{'weekly' if per * scale >= 1 else 'every ' + str(round(1 / (per * scale))) + ' weeks'}, only inside the {DAYN[w[0]]} test window"
            + (", autonomous" if auto else ", each action approved") + ".", [w[0]], w[1] + (i // len(windows)) * .5,
            {"kind": "static", "target": s["domain"], "exclusions": a["webapp.exclusions"], "action_approval": "not required" if auto else "required",
             "header": a["webapp.header"], "authenticated": a["webapp.authenticated"],
             "code_findings_source": a["webapp.code_findings_source"] if a["webapp.mdash"] else None}, "Web application security testers", per * scale, 3)
    if total > cap:
        plan["notes"].append(f"Your sites need about {total:.1f} tests a week but your testers can review {cap}; non-critical sites were spaced out.")

    # ---------- budget ----------
    weekly_sessions = sum(x["runs_per_week"] for x in plan["schedules"]) + plan["watchdog"]["est_per_day"] * 7
    budget_week = a["platform.scu_budget"] / 4.3
    afford = budget_week / COST_PER_SESSION
    order = sorted(plan["schedules"], key=lambda x: -x["priority"])
    trimmed = []
    while weekly_sessions > afford and order:
        x = order.pop(0)
        if x["runs_per_week"] > .25:
            cut = x["runs_per_week"] / 2
            x["runs_per_week"] = round(cut, 2)
            if len(x["days"]) > 1:
                x["days"] = x["days"][::2]
            weekly_sessions -= cut
            trimmed.append(x["id"])
    if trimmed:
        plan["notes"].append(f"Budget: the full plan needed more sessions than ${a['platform.scu_budget']:,}/month covers, so these were halved: {', '.join(trimmed)}.")
    plan["daily_cap"] = max(3, math.ceil(plan["watchdog"]["est_per_day"] * 1.5 + max((len(x["days"]) for x in plan["schedules"]), default=0)))
    plan["estimate"] = {"sessions_per_week": round(weekly_sessions, 1), "cost_per_month_usd": round(weekly_sessions * 4.3 * COST_PER_SESSION),
                        "budget_usd": a["platform.scu_budget"], "assumption": f"${COST_PER_SESSION:.0f} per session on average"}
    return plan


def summary(plan):
    out = [f"Schedule plan · {plan['tz_name']} · working days {', '.join(DAYN[d] for d in plan['workdays'])}", ""]
    w = plan["watchdog"]
    out += ["REACTIVE", f"  Watchdog → {w['playbook']}: {w['why']} (~{w['est_per_day']} a day)", "", "PROACTIVE"]
    for s in sorted(plan["schedules"], key=lambda x: (x["priority"], x["id"])):
        out.append(f"  {s['playbook']:<30} {','.join(DAYN[d] for d in s['days']):<20} {s['time']}  ~{s['runs_per_week']}/wk  [{s['owner']}]")
        out.append(f"      {s['why']}")
    e = plan["estimate"]
    out += ["", f"ESTIMATE  ~{e['sessions_per_week']} sessions/week · ~${e['cost_per_month_usd']:,}/month against ${e['budget_usd']:,} ({e['assumption']}) · daily cap {plan['daily_cap']}"]
    for n in plan["notes"]:
        out.append("  note: " + n)
    for n in plan["skipped"]:
        out.append("  skipped: " + n)
    return "\n".join(out)


if __name__ == "__main__":
    args = sys.argv[1:]
    answers = json.load(open(args[0])) if args and not args[0].startswith("--") else {}
    avail = None
    if "--playbooks" in args:
        d = json.load(open(args[args.index("--playbooks") + 1]))
        avail = [p["displayName"] for p in d.get("value", d)]
    p = build(answers, avail)
    if "--out" in args:
        json.dump(p, open(args[args.index("--out") + 1], "w"), indent=1)
    print(summary(p))
