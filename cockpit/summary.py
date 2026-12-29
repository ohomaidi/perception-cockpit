"""Weekly summary for a CISO: coverage, what was found, what is being fixed, effort saved, and what needs a decision."""
import re
from datetime import datetime, timedelta, timezone

from . import config, prices

# Analyst time a person would spend on the same work, for the "effort saved" estimate (shown with these assumptions).
MANUAL_MIN = {"Investigate attack": 60, "Triage alert": 15, "Extract threat intelligence": 90, "Protect against a threat": 240,
              "Plan for posture remediation": 120, "Identify attack paths": 180, "Assess identity risks": 90,
              "Reduce credential phishing risk": 120, "Close identity attack paths used in your environment": 120,
              "Run web pen test": 480, "Protect web app": 600, "Detect emerging threats": 120}


def _iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def weekly(store, end=None, days=7):
    from . import app_api
    end = end or datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    s0, s1 = _iso(start), _iso(end)
    sess = store.q("SELECT id, playbook, health, finalized FROM sessions WHERE created_at>=? AND created_at<?", (s0, s1))
    briefs = [b for b in (app_api.brief(store, r["id"]) for r in sess) if b]
    done = [b for b in briefs if not b["running"]]
    ok = [b for b in done if b["health"] not in ("failed", "failed_inside")]
    failed = [b for b in done if b["health"] in ("failed", "failed_inside")]
    # one incident investigated twice counts once, by its newest run that reached a verdict
    per_inc = {}
    for b in sorted(ok, key=lambda x: x.get("finished") or x.get("started") or ""):
        if b["category"] != "incidents":
            continue
        m = re.search(r"#(\d+)", b["title"])
        k = m.group(1) if m else b["id"]
        if b["verdict"] or k not in per_inc:
            per_inc[k] = b
    investigated = sorted(per_inc.values(), key=lambda x: x.get("finished") or "", reverse=True)
    tp = [b for b in investigated if b["verdict"] and "true" in b["verdict"]["label"].lower()]
    fp = [b for b in investigated if b["verdict"] and ("false" in b["verdict"]["label"].lower() or "benign" in b["verdict"]["label"].lower())]
    dets = [d | {"source": b["title"], "session": b["id"]} for b in ok for d in (b.get("detections") or [])]

    incs = store.q("SELECT id, title, severity, covered_by, status FROM incidents WHERE created_at>=? AND created_at<?", (s0, s1))
    covered = [i for i in incs if (i["covered_by"] or "[]") not in ("[]", "")]

    acts = store.q("SELECT t.*, s.created_at sc FROM todo t JOIN sessions s ON s.id=t.session_id WHERE s.created_at>=? AND s.created_at<?", (s0, s1))
    act_done = [a for a in acts if a["status"] == "done"]
    act_open = [a for a in acts if a["status"] == "open"]
    by_owner = {}
    for a in act_open:
        by_owner.setdefault(a["owner"], []).append(dict(a))

    saved_min = sum(MANUAL_MIN.get(b["playbook"], 60) for b in ok)
    agent_min = sum((r["duration_ms"] or 0) for r in store.q(
        "SELECT r.duration_ms FROM runs r JOIN sessions s ON s.id=r.session_id WHERE s.created_at>=? AND s.created_at<?", (s0, s1))) / 60000

    threats = [b for b in ok if b["category"] == "threats"]
    exposure = [b for b in ok if b["category"] in ("exposure", "identity", "web")]
    decisions = []
    fail_by = {}
    for b in failed:
        fail_by.setdefault(b["playbook"], []).append(b)
    for pb, bs in fail_by.items():
        decisions.append({"title": f"{pb} is not completing ({len(bs)} of {len(bs) + sum(1 for x in ok if x['playbook'] == pb)} runs)",
                          "detail": bs[0]["problem"] or bs[0]["headline"], "ask": "Ask the SOC lead to fix the agent's access, or switch it off until fixed."})
    if len(covered) < len(incs):
        decisions.append({"title": f"{len(incs) - len(covered)} incidents this week had no agent",
                          "detail": "They arrived before the watchdog was on, or fell outside its severity rules.",
                          "ask": "Decide whether the watchdog should also cover these severities."})
    stale = [a for a in act_open if a["created_at"] and a["created_at"] < _iso(end - timedelta(days=5))]
    if stale:
        decisions.append({"title": f"{len(stale)} recommended actions open for more than 5 days",
                          "detail": ", ".join(sorted({a['owner'] for a in stale})), "ask": "Confirm owners and due dates."})

    p = config.load_profile()
    plan = p.get("plan") or {}
    next_week = None
    if plan.get("version") == 2:
        from . import schedule
        next_week = round(sum(e["runs_per_week"] for e in schedule.finish(__import__("json").loads(__import__("json").dumps(plan)))["playbooks"]
                              if e.get("status") == "ready" and e.get("mode") == "schedule"))
    costs = prices.of_sessions(store, s0, s1, plan)
    budget = plan["budget_usd"] if "budget_usd" in plan else (p.get("answers") or {}).get("platform.scu_budget")

    headline = (f"The agents completed {len(ok)} pieces of work this week"
                + (f", covered {len(covered)} of {len(incs)} new incidents" if incs else "")
                + (f", confirmed {len(tp)} real threat{'s' if len(tp) != 1 else ''}" if tp else ", and found no confirmed threats")
                + (f", and drafted {len(dets)} detection{'s' if len(dets) != 1 else ''}" if dets else "") + ".")

    return {
        "account": p.get("account", ""), "tz": p.get("tz_name", ""),
        "period": {"start": s0, "end": s1, "label": f"{(start + timedelta(hours=p.get('tz_offset_h', 0))).strftime('%d %b')} to {(end + timedelta(hours=p.get('tz_offset_h', 0))).strftime('%d %b %Y')}"},
        "headline": headline,
        "kpis": {"work_done": len(ok), "didnt_complete": len(failed), "incidents": len(incs), "incidents_covered": len(covered),
                 "real_threats": len(tp), "cleared": len(fp), "detections": len(dets),
                 "actions_total": len(acts), "actions_done": len(act_done), "actions_open": len(act_open),
                 "hours_saved": round(saved_min / 60, 1), "agent_hours": round(agent_min / 60, 1),
                 "cost_usd": round(sum(costs.get(b["id"], 0) for b in done)), "budget_usd": budget, "next_week_runs": next_week},
        "real_threats": [{"id": b["id"], "title": b["title"], "headline": b["headline"], "actions": len(b["actions"])} for b in tp],
        "threats_checked": [{"id": b["id"], "title": b["title"], "headline": b["headline"], "actions": len(b["actions"]),
                             "detections": len(b.get("detections") or [])} for b in threats],
        "exposure": [{"id": b["id"], "title": b["title"], "headline": b["headline"], "actions": len(b["actions"])} for b in exposure],
        "detections": [{"name": d["name"], "group": d["group"], "techniques": d["techniques"], "source": d["source"], "session": d["session"]} for d in dets],
        "open_by_owner": [{"owner": k, "count": len(v), "top": [x["title"] for x in v[:3]]} for k, v in sorted(by_owner.items(), key=lambda kv: -len(kv[1]))],
        "decisions": decisions,
        "response": __import__("cockpit.metrics", fromlist=["summary"]).summary(store, days, now=end),
        "activity": [{"playbook": pb, "runs": sum(1 for b in done if b["playbook"] == pb), "ok": sum(1 for b in ok if b["playbook"] == pb),
                      "failed": sum(1 for b in failed if b["playbook"] == pb), "open_actions": sum(1 for a in act_open for b in done if b["playbook"] == pb and a["session_id"] == b["id"])}
                     for pb in sorted({b["playbook"] for b in done}, key=lambda x: -sum(1 for b in done if b["playbook"] == x))],
        "investigations": [{"id": b["id"], "title": b["title"], "verdict": b["verdict"], "headline": b["headline"]} for b in investigated],
        "assumptions": "Effort saved counts the analyst time the same work usually takes by hand (investigation 1 h, triage 15 min, "
                       "threat protection check 4 h, posture plan 2 h, attack-path mapping 3 h, article analysis 1.5 h). "
                       f"Cost: {prices.ASSUMPTION}. Your invoice can be higher.",
    }
