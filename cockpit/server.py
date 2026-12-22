"""HTTP API + Server-Sent Events.

GET /api/health                 collector and watchdog status
GET /api/state                  roster with live agent state, sessions, incidents, counters
GET /api/sessions/<id>          session, runs, events, outputs list
GET /api/sessions/<id>/output?path=...   one output's text
GET /api/events?since=N         events after cursor N
GET /stream?since=N             live SSE of new events (default: only new from now)
GET /replay/<session>?speed=60  SSE replay of a recorded session, time-compressed (labelled replay)
GET /                           web/ (cockpit UI)
"""
import json
import mimetypes
import os
import re
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, metrics

ASSET_VERSION = os.environ.get("COCKPIT_VERSION") or str(int(time.time()))  # stamps script URLs per build

WEB = config.ROOT / "web"


def _ts(t):
    try:
        return datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return 0.0


def plan_slots():
    """Agent -> slots from the applied plan (setup wizard); None when no plan, so roster defaults apply."""
    plan = config.load_profile().get("plan")
    if not plan:
        return None
    if plan.get("version") == 2:
        from . import schedule
        plan = {"schedules": schedule.legacy_schedules(schedule.finish(json.loads(json.dumps(plan))))}
    by_pb = {}
    for a in config.ROSTER["agents"]:
        for pb in (a.get("playbooks") or [a.get("playbook")]):
            if pb and pb not in by_pb and (pb == a.get("playbook") or not any(x.get("playbook") == pb for x in config.ROSTER["agents"])):
                by_pb[pb] = a["key"]
    out = {}
    for e in plan.get("schedules", []):
        k = by_pb.get(e["playbook"])
        if k:
            hh, mm = e["time"].split(":")
            out.setdefault(k, []).append({"h": int(hh) + int(mm) / 60, "days": e["days"], "label": e["why"][:80]})
    return out


def agent_states(store):
    runs = store.q("SELECT * FROM runs ORDER BY started_at DESC")
    ps = plan_slots()
    sessions = {s["id"]: s for s in store.q("SELECT id,title,playbook,health,status FROM sessions")}
    try:
        open_by_session = {r["session_id"]: r["n"] for r in store.q("SELECT session_id, COUNT(*) n FROM todo WHERE status='open' GROUP BY session_id")}
    except Exception:  # todo table not created yet
        open_by_session = {}
    week_ago = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 7 * 86400))
    out = []
    for a in config.ROSTER["agents"]:
        mine = [r for r in runs if r["agent"] == a["key"]]
        live = [r for r in mine if r["status"] not in ("succeeded", "failed")]
        st = {"key": a["key"], "team": a["team"], "name": a["name"], "human": a.get("human"),
              "schedule": a.get("schedule"), "playbook": a.get("playbook"), "playbooks": a.get("playbooks") or [a.get("playbook")], "slots": (ps.get(a["key"], []) if ps is not None else a.get("slots", [])),
              "state": "working" if live else "idle", "runs_total": len(mine)}
        cur = live[0] if live else (mine[0] if mine else None)
        if cur:
            evs = store.q("""SELECT kind, body FROM events WHERE session_id=? AND agent=? AND kind IN
                             ('step','activity','blocked') ORDER BY t DESC, rowid DESC LIMIT 1""",
                          (cur["session_id"], a["key"]))
            last_step = store.q("""SELECT body FROM events WHERE session_id=? AND agent=? AND kind='step'
                                   ORDER BY t DESC, rowid DESC LIMIT 1""", (cur["session_id"], a["key"]))
            s = sessions.get(cur["session_id"], {})
            st.update(session=cur["session_id"], session_title=s.get("title"), session_health=s.get("health"),
                      run_status=cur["status"], started_at=cur["started_at"], completed_at=cur["completed_at"],
                      duration_ms=cur["duration_ms"],
                      step=json.loads(last_step[0]["body"]).get("text") if last_step else None,
                      last=json.loads(evs[0]["body"]) if evs else None)
            if live and evs and evs[0]["kind"] == "blocked":
                st["state"] = "blocked"
        # facts the 3D themes draw: each recent run and how it ended, and the steps its reports left open
        hist = []
        for r in mine[:12]:
            ses = sessions.get(r["session_id"], {})
            h = ("running" if r["status"] not in ("succeeded", "failed") else "failed" if r["status"] == "failed"
                 else ses.get("health") or "clean")
            hist.append({"h": "failed" if h == "failed_inside" else h, "t": r["started_at"], "session": r["session_id"]})
        st["history"] = hist
        st["runs_7d"] = sum(1 for r in mine if (r["started_at"] or "") >= week_ago)
        st["open_steps"] = sum(open_by_session.get(sid, 0) for sid in {r["session_id"] for r in mine})
        out.append(st)
    return out


def incident_agent(store, sids):
    """Where the agents are on one incident, in words a SOC lead reads at a glance.
    k: none | working | needs_you | report | failed. The newest covering session decides."""
    if not sids:
        return {"k": "none", "label": "No agent yet"}
    q = ",".join("?" * len(sids))
    rows = store.q(f"SELECT id,status,status_detail,health,summary FROM sessions WHERE id IN ({q}) ORDER BY created_at DESC", tuple(sids))
    if not rows:
        return {"k": "working", "label": "Agent starting", "sid": sids[-1]}
    s = rows[0]
    if s["status_detail"] == "waitingForInput":
        return {"k": "needs_you", "label": "Agent waiting for you", "sid": s["id"]}
    if s["status"] not in ("succeeded", "failed"):
        return {"k": "working", "label": "Agent investigating", "sid": s["id"]}
    if s["status"] == "failed" or s["health"] in ("failed", "failed_inside"):
        return {"k": "failed", "label": "Agent could not finish", "sid": s["id"]}
    from . import app_api
    b = app_api.brief(store, s["id"])  # same verdict the Results page shows (read from the agent's report)
    v = b.get("verdict") if b else None
    lbl = "Report ready" + (": " + v["label"].lower() if v else "")
    return {"k": "report", "label": lbl, "sid": s["id"], "verdict": v}


def state(store, collector, watchdog):
    sessions = store.q("""SELECT id,title,playbook,status,status_detail,created_at,updated_at,health,
                          substr(summary,1,600) AS summary_head FROM sessions ORDER BY created_at DESC LIMIT 100""")
    for s in sessions:
        iss = store.q("""SELECT agent, body FROM events WHERE session_id=? AND kind='blocked'
                         AND (body LIKE '%403%' OR body LIKE '%Forbidden%' OR body LIKE '%Denied%') ORDER BY t LIMIT 1""", (s["id"],))
        s["issue"] = {"agent": iss[0]["agent"], "text": json.loads(iss[0]["body"]).get("text")} if iss else None
        s["agents"] = [r["agent"] for r in store.q("SELECT agent FROM runs WHERE session_id=? ORDER BY started_at",
                                                    (s["id"],))]
    incidents = store.q("""SELECT id,title,severity,status,classification,created_at,covered_by,url
                           FROM incidents ORDER BY created_at DESC LIMIT 200""")
    for i in incidents:
        i["covered_by"] = json.loads(i["covered_by"] or "[]")
        i["agent"] = incident_agent(store, i["covered_by"])
    active = [i for i in incidents if i["status"] in ("active", "inProgress")]
    return {
        "generated_at": time.time(), "cursor": store.max_cursor(),
        "teams": config.ROSTER["teams"], "agents": agent_states(store),
        "profile": {k: v for k, v in config.load_profile().items() if k not in ("_note", "tenant_id", "automation", "plan", "answers")},
        "sessions": sessions, "incidents": incidents,
        "counters": {
            "sessions": len(sessions),
            "running": sum(1 for s in sessions if s["status"] not in ("succeeded", "failed")),
            "needs_input": sum(1 for s in sessions if s["status_detail"] == "waitingForInput"),
            "not_clean": sum(1 for s in sessions if s["health"] in ("issues", "failed_inside", "failed")),
            "incidents_active": len(active),
            "incidents_uncovered": sum(1 for i in active if not i["covered_by"]),
        },
        "health": {"collector": collector.status, "watchdog": watchdog.status},
        "metrics": metrics.summary(store),
    }


_ONB = {"at": 0, "data": None}


def onboarding(force=False):
    """Agent identity check (read-only), cached for 10 minutes."""
    import threading
    from . import onboard
    if force or not _ONB["data"] or time.time() - _ONB["at"] > 600:
        try:
            rep = onboard.check()
            _ONB["data"] = {"ok": not any(r["status"] == "needs_fix" for r in rep["agents"]), "checked_at": time.time(), **rep}
        except Exception as e:  # surface, never crash the cockpit
            _ONB["data"] = {"ok": None, "error": str(e)[:300], "checked_at": time.time(), "agents": []}
        _ONB["at"] = time.time()
    return _ONB["data"]


def manual_action(actions, store, body):
    """Run now (agent) or Investigate now (incident), started by a person in the cockpit."""
    from .scheduler import newest_feed_item, mark_seen
    from .actions import automation
    if body.get("incident"):
        iid = str(body["incident"])
        return actions.start("manual", "Investigate attack", actions.inputs_for("Investigate attack", iid, kind="defenderIncidentId"),
                             f"manual:incident:{iid}:{int(time.time() // 60)}", reason=f"Investigate #{iid} (clicked in cockpit)")
    agent = next((a for a in config.ROSTER["agents"] if a["key"] == body.get("agent")), None)
    if not agent or not agent.get("playbook"):
        return {"status": "refused", "detail": "unknown agent"}
    pb, sched, key = agent["playbook"], automation().get("scheduler", {}), f"manual:{agent['key']}:{int(time.time() // 60)}"
    if pb == "Plan for posture remediation":
        return actions.start("manual", pb, [], key, reason="Run now (clicked in cockpit)")
    if pb == "Identify attack paths" and sched.get("recon_subscriptions"):
        return actions.start("manual", pb, actions.inputs_for(pb, sched["recon_subscriptions"][0]), key, reason="Run now (clicked in cockpit)")
    if pb in ("Extract threat intelligence", "Protect against a threat"):
        link, title = newest_feed_item(store, sched.get("ti_feeds", []))
        if not link:
            return {"status": "refused", "detail": "no new article in the threat feeds"}
        r = actions.start("manual", pb, actions.inputs_for(pb, link, display=title), key, reason=f"Run now: {title[:80]}")
        if r["status"] in ("started", "dry_run"):
            mark_seen(store, link)
        return r
    return {"status": "refused", "detail": f"{pb} needs an input the cockpit cannot pick for you (alert, incident, target or identity)"}


def run_now(actions, store, mcp, body):
    """Run one playbook now with the next item in its rotation (or a chosen item), through the actions gate."""
    from . import schedule, schedule_api, ti_lookup
    plan = schedule_api.current(mcp)
    e = next((x for x in plan["playbooks"] if x["unique"] == body.get("unique")), None)
    if not e:
        return {"status": "refused", "detail": "unknown playbook"}
    if e["kind"] in ("incidents", "alerts"):
        return {"status": "refused", "detail": "starts from an incident or alert: use Investigate now on one"}
    if body.get("item"):
        item = body["item"]
        ins, mark = schedule.inputs_for(store, e, item)
    else:
        item, ins, mark, problem = schedule.runnable(store, e, peek=True)
        mark = mark if ins is not None else problem
    if ins is None:
        return {"status": "refused", "detail": mark}
    label = (item or {}).get("name") or (item or {}).get("domain") or (item or {}).get("label") or ""
    r = actions.start("manual", e["playbook"], ins, f"manual:{e['unique']}:{int(time.time() // 60)}", reason=f"Run now: {label}".strip(": "))
    if r["status"] not in ("refused", "duplicate") and (not body.get("item") or e["unique"] in schedule.WEB):
        schedule.advance(store, e, item)
    if isinstance(mark, tuple) and r["status"] in ("started", "dry_run"):
        ti_lookup.mark_seen(store, mark[1])
    return r


# The only paths served before the cockpit has its app registration (and so before sign-in is on).
FIRST_RUN_PATHS = {"/setup", "/api/health", "/api/bootstrap", "/core/schedule-editor.css", "/core/schedule-editor.js"}


def make_handler(store, collector, watchdog, actions=None):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def _redirect(self, url):
            self.send_response(302)
            self.send_header("Location", url)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _json(self, obj, code=200):
            b = json.dumps(obj, default=str).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b)

        def _sse_start(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

        def _sse(self, obj, event="ev"):
            self.wfile.write(f"event: {event}\ndata: {json.dumps(obj, default=str)}\n\n".encode())
            self.wfile.flush()

        def _cf_user(self):
            from . import cf_access
            tok = self.headers.get("Cf-Access-Jwt-Assertion")
            if not tok:
                import http.cookies
                c = http.cookies.SimpleCookie(self.headers.get("Cookie") or "")
                tok = c["CF_Authorization"].value if "CF_Authorization" in c else None
            return cf_access.verify(tok)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            p = u.path.rstrip("/") or "/"
            from . import cf_access
            if cf_access.ENABLED and p != "/api/health" and not self._cf_user():
                return self._json({"error": "sign in through perception.zaatarlabs.com"}, 403)
            from . import bootstrap
            if bootstrap.needed() and p not in FIRST_RUN_PATHS:   # before sign-in exists, nothing but the first-run page
                return self._json({"error": "first run: open /setup"}, 403) if p.startswith("/api/") else self._redirect("/setup")
            try:
                if p == "/api/health":
                    return self._json({"collector": collector.status, "watchdog": watchdog.status,
                                       "cursor": store.max_cursor(), "first_run": bootstrap.needed()})
                if p == "/api/bootstrap":
                    from . import bootstrap
                    return self._json(bootstrap.status())
                if p == "/api/setup":
                    from . import setup_api
                    return self._json({**setup_api.status(collector.mcp), "questionnaire": json.loads((config.ROOT / "cockpit" / "onboarding" / "questionnaire.json").read_text()),
                                       "defaults": __import__("cockpit.presets", fromlist=["defaults"]).defaults(), "last_fix": (self.server.__dict__.pop("last_fix", None))})
                if p.startswith("/api/app/"):
                    from . import app_api
                    if p == "/api/app/today":
                        return self._json(app_api.today(store, collector.mcp))
                    if p == "/api/app/results":
                        return self._json(app_api.results(store, qs.get("category"), qs.get("q")))
                    if p.startswith("/api/app/results/"):
                        b = app_api.brief(store, p.rsplit("/", 1)[1])
                        if not b:
                            return self._json({"error": "not found"}, 404)
                        import hashlib
                        st = {r["id"]: r["status"] for r in store.q("SELECT id, status FROM todo WHERE session_id=?", (b["id"],))}
                        b = {**b, "actions": [{**a, "todo": (tid := hashlib.sha1((b["id"] + a["title"]).encode()).hexdigest()[:12]), "todo_status": st.get(tid, "open")} for a in b["actions"]]}
                        return self._json(b)
                    if p == "/api/app/summary":
                        from . import summary
                        from datetime import datetime, timedelta, timezone
                        wk = int(qs.get("weeks_ago", "0") or 0)
                        return self._json(summary.weekly(store, end=datetime.now(timezone.utc) - timedelta(days=7 * wk)))
                    if p == "/api/app/assets":
                        from . import assets
                        return self._json(assets.catalog(store))
                    if p == "/api/app/todo":
                        return self._json(app_api.todo(store, qs.get("status", "open"), qs.get("owner") or None))
                    if p == "/api/app/tasks":
                        return self._json(app_api.tasks(collector.mcp))
                    if p == "/api/app/articles":
                        return self._json(app_api.pick_articles(qs.get("q")))
                    if p == "/api/app/incidents":
                        return self._json({"incidents": [dict(r) for r in store.q("SELECT id, title, severity, status, created_at, covered_by FROM incidents WHERE status IN ('active','inProgress') ORDER BY created_at DESC LIMIT 60")]})
                if p in ("/app", "/today", "/results", "/todo", "/run", "/schedule", "/summary"):
                    return self.static("/app.html")
                if p == "/live":
                    return self.static("/show.html")
                if p == "/api/schedule":
                    from . import schedule_api
                    return self._json({**schedule_api.current(collector.mcp), "month": actions.month() if actions else None})
                if p == "/api/schedule/preview":
                    from . import schedule_api, schedule
                    return self._json(schedule.preview(store, schedule_api.current(collector.mcp)))
                if p == "/api/schedule/pick":
                    from . import schedule_api
                    k = qs.get("kind")
                    if k == "subscriptions":
                        return self._json(schedule_api.pick_subscriptions())
                    if k == "identities":
                        return self._json(schedule_api.pick_identities(qs.get("subscription", "")))
                    if k == "threats":
                        return self._json(schedule_api.pick_threats(qs.get("q", "")))
                    return self._json({"error": "unknown picker"}, 400)
                if p == "/api/setup/export":
                    from . import setup_api
                    body_ = json.dumps(setup_api.export_setup(), indent=1).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Disposition", 'attachment; filename="cockpit-setup.json"')
                    self.send_header("Content-Length", str(len(body_)))
                    self.end_headers()
                    self.wfile.write(body_)
                    return
                if p == "/api/setup/subscriptions":
                    from . import setup_api
                    return self._json(setup_api.discover_subscriptions())
                if p == "/setup/login":
                    from . import setup_api
                    return self._redirect(setup_api.login_url(self, qs.get("for", "fix")))
                if p == "/" and "code" in qs and "state" in qs:
                    from . import setup_api
                    try:
                        self.server.last_fix = setup_api.callback(qs)
                    except Exception as e:
                        self.server.last_fix = {"ok": False, "detail": str(e)[:300]}
                    return self._redirect("/setup#checks")
                if p == "/setup":
                    return self.static("/setup.html")
                if p == "/" and not config.load_profile().get("onboarded"):
                    return self._redirect("/setup")
                if p == "/":
                    return self.static("/app.html")
                if p == "/api/actions":
                    from .actions import automation
                    a = automation()
                    return self._json({"automation": {k: v for k, v in a.items() if k != "_note"},
                                       "today": actions.today_count() if actions else 0, "history": actions.history(40) if actions else []})
                if p == "/api/onboarding":
                    return self._json(onboarding(force=qs.get("refresh") == "1"))
                if p == "/api/state":
                    return self._json(state(store, collector, watchdog))
                if p == "/api/events":
                    return self._json(store.events_since(int(qs.get("since", 0)), int(qs.get("limit", 500))))
                if p.startswith("/api/sessions/"):
                    parts = p.split("/")
                    sid = parts[3]
                    if len(parts) > 4 and parts[4] == "output":
                        r = store.q("SELECT text FROM outputs WHERE session_id=? AND path=?", (sid, qs.get("path")))
                        return self._json({"text": r[0]["text"] if r else None})
                    s = store.q("SELECT * FROM sessions WHERE id=?", (sid,))
                    if not s:
                        return self._json({"error": "not found"}, 404)
                    s = s[0]
                    s["raw"] = json.loads(s["raw"] or "{}")
                    return self._json({"session": s,
                                       "runs": store.q("SELECT id,agent,team,status,started_at,completed_at,duration_ms FROM runs WHERE session_id=? ORDER BY started_at", (sid,)),
                                       "outputs": store.q("SELECT path,type,size FROM outputs WHERE session_id=?", (sid,)),
                                       "events": store.session_events(sid)})
                if p == "/stream":
                    return self.stream(int(qs.get("since", store.max_cursor())))
                if p.startswith("/replay/"):
                    return self.replay(p.split("/")[2], float(qs.get("speed", 60)), float(qs.get("maxgap", 2.5)))
                return self.static(p)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _allowed(self):
            """Writes need the cockpit header plus either a local caller or a user signed in through
            Azure Container Apps authentication (Easy Auth injects X-MS-CLIENT-PRINCIPAL)."""
            if self.headers.get("X-Cockpit") != "1":
                return False
            from . import cf_access
            if cf_access.ENABLED:
                return bool(self._cf_user())
            if self.client_address[0] in ("127.0.0.1", "::1") and not config.TRUST_EASYAUTH:
                return True
            return config.TRUST_EASYAUTH and bool(self.headers.get("X-MS-CLIENT-PRINCIPAL-NAME") or self.headers.get("X-MS-CLIENT-PRINCIPAL"))

        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            if u.path.startswith("/api/bootstrap/"):
                # First run on Azure, before the cockpit has an app registration (so before sign-in exists).
                # Only an account in this tenant can finish the device-code sign-in, and pasted values are
                # proven against this tenant first; once the app has its identity these routes close.
                from . import bootstrap
                if not bootstrap.needed() or self.headers.get("X-Cockpit") != "1":
                    return self._json({"error": "forbidden"}, 403)
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}") if n else {}
                if u.path == "/api/bootstrap/start":
                    return self._json(bootstrap.start())
                if u.path == "/api/bootstrap/manual":
                    return self._json(bootstrap.manual(str(body.get("client_id", "")), str(body.get("secret", ""))))
                return self._json({"error": "not found"}, 404)
            from . import bootstrap
            if bootstrap.needed() or not self._allowed():
                return self._json({"error": "forbidden"}, 403)
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n else {}
            if u.path == "/api/actions/run" and actions:
                return self._json(manual_action(actions, store, body))
            if u.path.startswith("/api/app/"):
                from . import app_api
                try:
                    if u.path == "/api/app/ack":
                        return self._json(app_api.ack(store, body.get("keys") or str(body.get("key", ""))[:120]))
                    if u.path.startswith("/api/app/todo/"):
                        return self._json(app_api.set_todo(store, u.path.rsplit("/", 1)[1], body.get("status"), body.get("note")))
                    if u.path == "/api/app/mode":
                        p_ = config.load_profile()
                        p_.setdefault("automation", {})["dry_run"] = body.get("mode") != "live"
                        config.save_profile(p_)
                        return self._json({"mode": "dry_run" if p_["automation"]["dry_run"] else "live"})
                    if u.path == "/api/app/run" and actions:
                        return self._json(app_api.run(store, actions, collector.mcp, body))
                except Exception as e:
                    return self._json({"error": str(e)[:300]}, 400)
            if u.path.startswith("/api/schedule"):
                from . import schedule_api
                try:
                    if u.path == "/api/schedule":
                        if body.get("plan"):
                            return self._json(schedule_api.save(collector.mcp, body["plan"]))
                        return self._json(schedule_api.update(collector.mcp, body))
                    if u.path == "/api/schedule/evaluate":      # the wizard: recompute status without saving
                        from . import schedule
                        return self._json(schedule.finish(body["plan"], schedule_api.contracts(collector.mcp)))
                    if u.path == "/api/schedule/reset":
                        return self._json(schedule_api.reset(collector.mcp, body.get("unique")))
                    if u.path == "/api/schedule/run":
                        return self._json(run_now(actions, store, collector.mcp, body))
                except Exception as e:
                    return self._json({"error": str(e)[:300]}, 400)
            if u.path.startswith("/api/setup/"):
                from . import setup_api
                try:
                    if u.path == "/api/setup/import":
                        return self._json(setup_api.import_setup(body.get("doc"), body.get("mode", "dry_run")))
                    if u.path == "/api/setup/answers":
                        return self._json(setup_api.save_answers(body.get("answers", {})))
                    if u.path == "/api/setup/plan":
                        from . import schedule_api
                        setup_api.save_answers(body.get("answers", {}))
                        return self._json(schedule_api.review(collector.mcp, body.get("answers", {}), fresh=bool(body.get("fresh"))))
                    if u.path == "/api/setup/apply":
                        return self._json(setup_api.apply_v2(collector.mcp, body.get("answers", {}), body["plan"], body.get("mode", "dry_run")))
                except Exception as e:
                    return self._json({"error": str(e)[:300]}, 400)
            return self._json({"error": "not found"}, 404)

        def stream(self, cursor):
            self._sse_start()
            self._sse({"cursor": cursor, "mode": "live"}, "hello")
            last_beat = time.time()
            while True:
                evs = store.events_since(cursor)
                for e in evs:
                    self._sse(e)
                    cursor = e["cursor"]
                if time.time() - last_beat > 15:
                    self.wfile.write(b": beat\n\n")
                    self.wfile.flush()
                    last_beat = time.time()
                time.sleep(1)

        def replay(self, sid, speed, maxgap):
            evs = store.session_events(sid)
            self._sse_start()
            self._sse({"session": sid, "mode": "replay", "speed": speed, "events": len(evs)}, "hello")
            prev = None
            for e in evs:
                t = _ts(e["t"])
                if prev is not None:
                    time.sleep(min(max(t - prev, 0) / speed, maxgap))
                prev = t
                self._sse({**e, "replay": True})
            self._sse({"session": sid}, "end")

        def static(self, p):
            f = (WEB / ("show.html" if p == "/" else p.lstrip("/"))).resolve()
            if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
                return self._json({"error": "not found"}, 404)
            b = f.read_bytes()
            if f.suffix == ".html":  # stamp local scripts and styles with the build, so a deploy is never hidden by a cached copy
                v = ASSET_VERSION.encode()
                b = re.sub(rb'((?:src|href)="(?!https?:|//|#|data:)[^"?]+\.(?:js|css))"', rb'\1?v=' + v + rb'"', b)
                b = b.replace(b"<head>", b'<head><script>window.COCKPIT_V="' + v + b'"</script>', 1)
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(str(f))[0] or "application/octet-stream")
            self.send_header("Cache-Control", "no-store" if f.suffix in (".html", ".js", ".css", ".json") else "no-cache")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

    return H


def serve(store, collector, watchdog, port=None, actions=None):
    from . import app_api
    app_api.init(store)
    srv = ThreadingHTTPServer((config.BIND, port or config.PORT), make_handler(store, collector, watchdog, actions))
    srv.daemon_threads = True
    return srv
