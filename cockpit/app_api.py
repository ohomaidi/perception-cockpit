"""Backend for the customer app: Today, Results, To do and Run an agent."""
import hashlib
import json
import time
from datetime import datetime, timedelta, timezone

from . import briefing, config, schedule, schedule_api

TODO_SCHEMA = """CREATE TABLE IF NOT EXISTS todo(
  id TEXT PRIMARY KEY, session_id TEXT, title TEXT, detail TEXT, owner TEXT, status TEXT DEFAULT 'open',
  created_at TEXT, updated_at TEXT, note TEXT);"""
_CACHE = {}


def init(store):
    with store.lock:
        store.db.executescript(TODO_SCHEMA)


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def brief(store, sid):
    s = store.q("SELECT * FROM sessions WHERE id=?", (sid,))
    if not s:
        return None
    s = dict(s[0])
    key = (sid, s.get("updated_at"), s.get("summary") and len(s["summary"]))
    if key in _CACHE:
        return _CACHE[key]
    outs = [(r["path"], r["text"]) for r in store.q("SELECT path, text FROM outputs WHERE session_id=?", (sid,))]
    runs = [dict(r) for r in store.q("SELECT agent, status FROM runs WHERE session_id=?", (sid,))]
    inc = None
    try:
        inp = (json.loads(s.get("raw") or "{}").get("inputs") or [{}])[0]
        if inp.get("type") in ("defenderIncidentId", None) and str(inp.get("value", "")).isdigit():
            r = store.q("SELECT title FROM incidents WHERE id=?", (str(inp["value"]),))
            inc = r[0]["title"] if r else None
    except (ValueError, IndexError):
        pass
    b = briefing.build(s, outs, runs, inc)
    b["running"] = s.get("status") not in ("succeeded", "failed", "cancelled", "canceled") and not s.get("finalized")
    _CACHE[key] = b
    if s.get("finalized"):
        _sync_todo(store, b)
    return b


def _sync_todo(store, b):
    for a in b["actions"]:
        tid = hashlib.sha1((b["id"] + a["title"]).encode()).hexdigest()[:12]
        if not store.q("SELECT 1 FROM todo WHERE id=?", (tid,)):
            store.x("INSERT INTO todo(id, session_id, title, detail, owner, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (tid, b["id"], a["title"], a["detail"], a["owner"], "open", b.get("finished") or _now(), _now()))


def results(store, category=None, q=None, limit=60):
    rows = store.q("SELECT id FROM sessions ORDER BY created_at DESC LIMIT 200")
    out = []
    for r in rows:
        b = brief(store, r["id"])
        if not b or (category and category != "all" and b["category"] != category):
            continue
        if q and q.lower() not in (b["title"] + " " + b["headline"]).lower():
            continue
        out.append({k: b[k] for k in ("id", "title", "headline", "verdict", "category", "health", "problem", "playbook", "started", "finished", "running")}
                   | {"n_actions": len(b["actions"]), "n_findings": len(b["findings"]), "n_risks": len(b["risks"])})
        if len(out) >= limit:
            break
    return {"results": out}


def todo(store, status="open"):
    for r in store.q("SELECT id FROM sessions WHERE finalized=1"):
        brief(store, r["id"])
    rows = store.q("SELECT * FROM todo WHERE status=? ORDER BY created_at DESC", (status,)) if status != "all" else store.q("SELECT * FROM todo ORDER BY created_at DESC")
    titles = {}
    groups = {}
    for r in rows:
        r = dict(r)
        if r["session_id"] not in titles:
            b = brief(store, r["session_id"])
            titles[r["session_id"]] = b["title"] if b else ""
        r["source"] = titles[r["session_id"]]
        groups.setdefault(r["owner"], []).append(r)
    counts = {s: store.q("SELECT COUNT(*) n FROM todo WHERE status=?", (s,))[0]["n"] for s in ("open", "done", "dismissed")}
    return {"groups": [{"owner": k, "items": v} for k, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))], "counts": counts}


def set_todo(store, tid, status, note=None):
    if status not in ("open", "done", "dismissed"):
        raise ValueError("status must be open, done or dismissed")
    store.x("UPDATE todo SET status=?, note=COALESCE(?, note), updated_at=? WHERE id=?", (status, note, _now(), tid))
    return {"ok": True}


# ---------------------------------------------------------------- today
def _next_runs(plan, n=4):
    if not plan or plan.get("version") != 2:
        return []
    from .actions import local_now
    now = local_now()
    out = []
    for e in plan["playbooks"]:
        if e.get("mode") != "schedule" or e.get("status") != "ready":
            continue
        hh, mm = map(int, e["when"]["time"].split(":"))
        for d in range(0, 35):
            day = now + timedelta(days=d)
            t = day.replace(hour=hh, minute=mm, second=0, microsecond=0)
            if t <= now or (day.isoweekday() % 7) not in e["when"]["days"] or day.isocalendar()[1] % int(e["when"].get("every_weeks") or 1):
                continue
            out.append({"playbook": e["playbook"], "unique": e["unique"], "at": t.strftime("%Y-%m-%d %H:%M"),
                        "label": ("Today" if d == 0 else "Tomorrow" if d == 1 else t.strftime("%a %d %b")) + " " + t.strftime("%H:%M")})
            break
    return sorted(out, key=lambda x: x["at"])[:n]


def today(store, mcp):
    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    needs = []
    # 1. plans waiting for a person (Perception pauses for approval)
    for s in store.q("SELECT id, playbook, title, status_detail, raw FROM sessions WHERE finalized=0"):
        waiting = "wait" in (s["status_detail"] or "").lower() or store.q(
            "SELECT 1 FROM events WHERE session_id=? AND kind='needs_input' AND t >= COALESCE((SELECT MAX(t) FROM events WHERE session_id=? AND kind IN ('step','activity') ), '') LIMIT 1", (s["id"], s["id"]))
        if waiting:
            url = (json.loads(s["raw"] or "{}")).get("webUrl")
            b = brief(store, s["id"])
            needs.append({"kind": "approve", "level": 1, "title": "Approve the agent's plan", "text": b["title"] if b else s["playbook"],
                          "session": s["id"], "url": url, "cta": "Review in Perception"})
    # 2. real threats found
    for r in store.q("SELECT id FROM sessions WHERE finalized=1 AND created_at>=?", (since,)):
        b = brief(store, r["id"])
        if b and b["verdict"] and "true" in b["verdict"]["label"].lower():
            needs.append({"kind": "threat", "level": 1, "title": "Real threat confirmed", "text": b["title"], "session": b["id"], "cta": "Read the briefing"})
    # 3. incidents nobody has
    unc = store.q("SELECT id, title, severity FROM incidents WHERE (covered_by IS NULL OR covered_by='[]') AND status IN ('active','inProgress') ORDER BY created_at DESC")
    if unc:
        needs.append({"kind": "uncovered", "level": 2, "title": f"{len(unc)} incident{'s' if len(unc) > 1 else ''} with no agent",
                      "text": ", ".join(f"#{i['id']} {i['title'][:50]}" for i in unc[:3]) + (" …" if len(unc) > 3 else ""),
                      "incidents": [dict(i) for i in unc[:20]], "cta": "Investigate"})
    # 4. runs that failed
    fails = [brief(store, r["id"]) for r in store.q("SELECT id FROM sessions WHERE finalized=1 AND created_at>=? AND health IN ('failed','failed_inside')", (since,))]
    if fails:
        by = {}
        for b in fails:
            by.setdefault(b["playbook"], []).append(b)
        for pb, bs in by.items():
            needs.append({"kind": "failed", "level": 3, "title": f"{pb} didn't complete" + (f" ({len(bs)} times)" if len(bs) > 1 else ""),
                          "text": bs[0]["problem"] or bs[0]["headline"][:160], "session": bs[0]["id"], "cta": "See why"})
    # 5. schedule items waiting for the customer
    try:
        plan = schedule_api.current(mcp)
        for e in plan["playbooks"]:
            if e.get("status") in ("needs_input", "needs_setup"):
                needs.append({"kind": "schedule", "level": 3, "title": f"{e['playbook']} can't run yet", "text": e["status_text"], "cta": "Open the schedule", "unique": e["unique"]})
    except Exception:
        plan = None
    running = []
    for s in store.q("SELECT id FROM sessions WHERE finalized=0 ORDER BY created_at DESC"):
        b = brief(store, s["id"])
        step = store.q("SELECT body FROM events WHERE session_id=? AND kind='step' ORDER BY t DESC LIMIT 1", (s["id"],))
        running.append({"id": s["id"], "title": b["title"] if b else "", "playbook": b["playbook"] if b else "",
                        "step": json.loads(step[0]["body"]).get("text", "") if step else "", "started": b["started"] if b else ""})
    recent = [r for r in results(store, limit=8)["results"] if not r["running"]][:6]
    auto = config.load_profile().get("automation", {})
    counts = {"todo_open": store.q("SELECT COUNT(*) n FROM todo WHERE status='open'")[0]["n"],
              "runs_7d": store.q("SELECT COUNT(*) n FROM sessions WHERE created_at>=?", (since,))[0]["n"],
              "incidents_active": store.q("SELECT COUNT(*) n FROM incidents WHERE status IN ('active','inProgress')")[0]["n"]}
    return {"needs": sorted(needs, key=lambda n: n["level"]), "running": running, "next": _next_runs(plan), "recent": recent,
            "counts": counts, "mode": "dry_run" if auto.get("dry_run", True) else "live",
            "account": config.load_profile().get("account", ""), "tz": config.load_profile().get("tz_name", "")}


# ---------------------------------------------------------------- run an agent
TASKS = [
    {"id": "investigate", "title": "Investigate an incident", "sub": "Full attack story: timeline, techniques, affected assets and a verdict.", "playbook": "Investigate attack", "pick": "incident"},
    {"id": "triage", "title": "Triage an alert", "sub": "Real or false positive, with the evidence.", "playbook": "Triage alert", "pick": "alert"},
    {"id": "protect", "title": "Are we protected against a threat?", "sub": "Checks an actor or tool against your estate and drafts detections and fixes.", "playbook": "Protect against a threat", "pick": "threat"},
    {"id": "intel", "title": "Analyse a threat article", "sub": "Indicators, techniques and next steps from one article.", "playbook": "Extract threat intelligence", "pick": "article"},
    {"id": "posture", "title": "What should we fix first?", "sub": "Prioritised posture fixes across cloud, devices and AI.", "playbook": "Plan for posture remediation", "pick": None},
    {"id": "recon", "title": "Map attack paths in Azure", "sub": "How an attacker could move through a subscription. Changes nothing.", "playbook": "Identify attack paths", "pick": "subscription"},
    {"id": "identity", "title": "Check a managed identity", "sub": "Risks and fixes for one user-assigned managed identity.", "playbook": "Assess identity risks", "pick": "identity"},
    {"id": "phishing", "title": "Reduce credential phishing risk", "sub": "Phishing-resistant sign-in for admins, proposed for approval.", "playbook": "Reduce credential phishing risk", "pick": None},
    {"id": "idpaths", "title": "Close identity attack paths", "sub": "Conditional Access fixes for attack paths seen in your tenant (report-only).", "playbook": "Close identity attack paths used in your environment", "pick": None},
    {"id": "pentest", "title": "Test a website", "sub": "Outside-in penetration test of a verified domain.", "playbook": "Run web pen test", "pick": "domain"},
    {"id": "webfix", "title": "Find and fix website risks", "sub": "Pen test plus proposed WAF fixes, for approval.", "playbook": "Protect web app", "pick": "domain"},
]


def tasks(mcp):
    cs = {c["displayName"]: c for c in schedule_api.contracts(mcp)}
    out = []
    for t in TASKS:
        c = cs.get(t["playbook"])
        if not c:
            continue
        ready = c.get("setupStatus", "ready") == "ready"
        out.append({**t, "ready": ready, "why_not": None if ready else "Set this agent up in Perception first (Defender → Perception → Agents)."})
    return {"tasks": out}


def run(store, actions, mcp, body):
    from . import ti_lookup
    t = next((x for x in TASKS if x["id"] == body.get("task")), None)
    if not t:
        return {"status": "refused", "detail": "unknown task"}
    pb, v, label = t["playbook"], body.get("value"), body.get("label") or ""
    ins = []
    if t["pick"] == "incident":
        ins = [{"key": "incidentOrAlert", "type": "defenderIncidentId", "values": [str(v)]}]
    elif t["pick"] == "alert":
        ins = [{"key": "triage-alert", "type": "defenderTriageAlertId", "values": [str(v)]}]
    elif t["pick"] in ("threat", "article"):
        if body.get("article_id"):
            ins = ti_lookup.article_input({"id": body["article_id"], "title": label})
        elif str(v or "").startswith("https://"):
            ins = [{"key": "article", "type": "defenderThreatIntelligenceId", "values": [v]}]
        else:
            art, why = ti_lookup.newest_for(store, v) if t["pick"] == "threat" else (None, "pick an article")
            if not art:
                arts = ti_lookup.search_articles(v or "", top=5) if v else []
                if not arts:
                    return {"status": "refused", "detail": why or "no article found"}
                art = arts[0]
            ins, label = ti_lookup.article_input(art), art["title"]
            ti_lookup.mark_seen(store, art["id"])
    elif t["pick"] == "subscription":
        ins = [{"key": "subscription", "type": "azureSubscriptionId", "values": [v]}]
    elif t["pick"] == "identity":
        ins = [{"key": "subscription", "type": "azureSubscriptionId", "values": [body.get("subscription_id")]},
               {"key": "identity", "type": "azureIdentityId", "values": [v]}]
    elif t["pick"] == "domain":
        ins = [{"key": "target", "type": "target", "values": [v]}]
        if pb == "Run web pen test":
            ins.append({"key": "action-approval", "type": "actionApproval", "values": ["required"]})
    if t["pick"] and not v and not body.get("article_id"):
        return {"status": "refused", "detail": "choose what to run it on"}
    r = actions.start("manual", pb, ins, f"run:{t['id']}:{v or ''}:{int(time.time() // 60)}", reason=f"Started by hand: {label or v or t['title']}"[:160])
    return r


def pick_articles(q=None):
    from . import ti_lookup
    try:
        arts = ti_lookup.search_articles(q or "Microsoft Threat Intelligence", top=12)
        return {"articles": [{"id": a["id"], "title": a["title"], "date": (a.get("createdDateTime") or "")[:10]} for a in arts]}
    except Exception as e:
        return {"articles": [], "error": str(e)[:200]}
