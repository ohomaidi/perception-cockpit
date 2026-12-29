"""HTTP API + Server-Sent Events.

GET /api/health                 collector and watchdog status
GET /api/state                  roster with live agent state, sessions, incidents, counters
GET /api/sessions/<id>          session, runs, events, outputs list
GET /api/sessions/<id>/output?path=...   one output's text
GET /api/events?since=N         events after cursor N
GET /stream?since=N             live SSE of new events (default: only new from now)
GET /replay/<session>?speed=60  SSE replay of a recorded session, time-compressed (labelled replay)
GET /                           web/ (cockpit UI)

Who may call what: access.py. Every request passes H._gate() first.
"""
import json
import logging
import mimetypes
import os
import re
import secrets
import time
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import access, config, metrics, sources

ASSET_VERSION = os.environ.get("COCKPIT_VERSION") or str(int(time.time()))  # stamps script URLs per build

log = logging.getLogger("server")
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


NOT_COVERED = ("No agent starts on this by itself: its alerts come from {}, which is not selected for investigations on the Schedule page. "
               "You can still start one by hand.")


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


def autopilot(store):
    """Why nothing starts by itself right now, or None: the Live view shows this instead of a next run that will not happen."""
    from .actions import Actions, automation
    if automation().get("dry_run", True):
        return {"label": "Dry run", "text": "Dry run: agents do not start by themselves"}
    m = Actions(store, None).month()
    return {"label": "Paused", "text": f"Budget used up: agents do not start by themselves until {m['resets']}"} if m["used_up"] else None


_BORN = time.time()


def connection_cards(collector, watchdog, admin=False):
    """Cards for Today when the cockpit no longer hears from Perception or Defender. Without them a cockpit that is cut off
    looks like a quiet day."""
    out = []
    fix = {"label": "Open Setup", "href": "/setup"} if admin else None
    ask = "" if admin else " Ask an admin of this cockpit."
    err = collector.get("last_error") or ""
    if "SignInEnded" in err:
        why = err.split("Microsoft says: ", 1)[-1] if "Microsoft says: " in err else ""
        out.append({"kind": "connection", "level": 1, "title": "The Perception sign-in has ended",
                    "text": "No agent can start and no new results come in until someone signs in to Perception again in Setup." + ask + (f" Microsoft says: {why}" if why and admin else ""), "primary": fix})
    for st, who, lost in ((collector, "Perception", "agents and results"), (watchdog, "Defender", "incidents")):
        quiet = time.time() - (st.get("last_poll") or _BORN)
        if st.get("last_error") and quiet > 600 and not any("sign-in" in c["title"] for c in out if who == "Perception"):
            out.append({"kind": "connection", "level": 2, "title": f"{who} has not answered for {_ago(quiet)}",
                        "text": f"What you see about {lost} may be out of date. The cockpit keeps trying." + (f" Last error: {st['last_error'][:200]}" if admin else ask), "primary": fix})
    return out


def _ago(s):
    n, w = (int(s // 60), "minute") if s < 5400 else (round(s / 3600), "hour") if s < 129600 else (round(s / 86400), "day")
    return f"{n} {w}{'s' if n != 1 else ''}"


def state(store, collector, watchdog):
    sessions = store.q("""SELECT id,title,playbook,status,status_detail,created_at,updated_at,health,
                          substr(summary,1,600) AS summary_head FROM sessions ORDER BY created_at DESC LIMIT 100""")
    for s in sessions:
        iss = store.q("""SELECT agent, body FROM events WHERE session_id=? AND kind='blocked'
                         AND (body LIKE '%403%' OR body LIKE '%Forbidden%' OR body LIKE '%Denied%') ORDER BY t LIMIT 1""", (s["id"],))
        s["issue"] = {"agent": iss[0]["agent"], "text": json.loads(iss[0]["body"]).get("text")} if iss else None
        s["agents"] = [r["agent"] for r in store.q("SELECT agent FROM runs WHERE session_id=? ORDER BY started_at",
                                                    (s["id"],))]
    on = ((config.load_profile().get("automation") or {}).get("watchdog") or {}).get("sources")
    incidents = store.q("""SELECT id,title,severity,status,classification,created_at,covered_by,url,raw
                           FROM incidents ORDER BY created_at DESC LIMIT 200""")
    for i in incidents:
        i["covered_by"] = json.loads(i["covered_by"] or "[]")
        i["agent"] = incident_agent(store, i["covered_by"])
        raw = i.pop("raw")
        off = sources.blocked(json.loads(raw or "{}").get("alerts"), on)
        if off and i["agent"]["k"] == "none":
            i["agent"].update(label="Not covered: " + ", ".join(off), why=NOT_COVERED.format(", ".join(off)))
    active = [i for i in incidents if i["status"] in ("active", "inProgress")]
    return {
        "generated_at": time.time(), "cursor": store.max_cursor(),
        "teams": config.ROSTER["teams"], "agents": agent_states(store),
        "profile": {k: v for k, v in config.load_profile().items() if k not in ("_note", "tenant_id", "automation", "plan", "answers", "answers_draft")},
        "sessions": sessions, "incidents": incidents,
        "autopilot": autopilot(store),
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
            _ONB["data"] = {"ok": not any(r["status"] in ("needs_fix", "no_role") and r.get("identities") for r in rep["agents"]), "checked_at": time.time(), **rep}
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
        ti_lookup.mark_seen(store, mark[1], e["unique"])
    return r


def _schedule_changes(old, new):
    """What a saved schedule changed, in words, for the activity log."""
    was, out = {e["unique"]: e for e in old.get("playbooks", [])}, []
    for e in new.get("playbooks", []):
        o = was.get(e["unique"]) or {}
        if bool(e.get("enabled")) != bool(o.get("enabled")):
            out.append(f"{e['playbook']} {'on' if e.get('enabled') else 'off'}")
        elif e.get("when_text") != o.get("when_text"):
            out.append(f"{e['playbook']}: {o.get('when_text')} to {e.get('when_text')}")
        elif any(e.get(k) != o.get(k) for k in ("items", "rules", "options")):
            out.append(f"{e['playbook']}: what it covers")
    money = lambda v: "no limit" if v is None else f"${v:,}"
    if new.get("budget_usd") != old.get("budget_usd"):
        out.append(f"budget {money(old.get('budget_usd'))} to {money(new.get('budget_usd'))}")
    if new.get("daily_cap") != old.get("daily_cap"):
        out.append(f"daily limit {old.get('daily_cap')} to {new.get('daily_cap')}")
    return "; ".join(out) or "no changes"


MAX_BODY = 5_000_000
LOCAL = {"email": "", "name": "This computer", "role": "admin", "active": True, "source": "local"}


# The only paths served before the cockpit has its app registration (and so before sign-in is on).
FIRST_RUN_PATHS = {"/setup", "/core/me.js", "/core/mode.js", "/core/palette.css", "/api/health", "/api/bootstrap", "/core/schedule-editor.css", "/core/schedule-editor.js"}


def make_handler(store, collector, watchdog, actions=None):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def version_string(self):
            return "cockpit"              # not which Python this is

        nonce = None                      # set for a page: only its own scripts carry it

        def end_headers(self):
            """Every answer: no framing by other sites, no guessing of file types, and only the cockpit's own scripts may run."""
            self.answered = True
            scripts = f"script-src 'self' 'nonce-{self.nonce}'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; " if self.nonce else ""
            self.nonce = None
            self.send_header("Content-Security-Policy", f"default-src 'none'; {scripts}base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            if config.ENV.get("COCKPIT_ARM_APP_ID"):       # in Azure it is only ever reached over HTTPS
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            super().end_headers()

        def parse_request(self):
            """Read the whole request, body included, whatever the method. Anything left on the connection would be taken for
            the next request: one the sign-in in front never saw, with identity headers it never checked. A request whose
            length could be read two ways is refused."""
            if not super().parse_request():
                return False
            h, self.body = self.headers, b""
            lengths, coding = h.get_all("Content-Length") or [], h.get_all("Transfer-Encoding") or []
            if h.defects or any(not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", k) for k in h.keys()) or len(lengths) + len(coding) > 1 \
                    or any(not re.fullmatch(r"[0-9]{1,12}", v.strip()) for v in lengths) or any(v.strip().lower() != "chunked" for v in coding):
                self.send_error(400)          # send_error also closes the connection
                return False
            if lengths and int(lengths[0]) > MAX_BODY:
                self.send_error(413)
                return False
            self.body = self._chunks() if coding else self.rfile.read(int(lengths[0])) if lengths else b""
            if self.body is None:
                self.send_error(400)
                return False
            return True

        def _chunks(self):
            """A chunked body, or None when it is malformed or too large."""
            out = b""
            while True:
                m = re.fullmatch(rb"([0-9A-Fa-f]{1,8})(;[^\r\n]*)?\r\n", self.rfile.readline(1024))
                n = int(m.group(1), 16) if m else -1
                if n < 0 or len(out) + n > MAX_BODY:
                    return None
                if n == 0:                    # no trailers: nothing in front of the cockpit sends any
                    return out if self.rfile.readline(1024) == b"\r\n" else None
                out += self.rfile.read(n)
                if self.rfile.read(2) != b"\r\n":
                    return None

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
            self.send_header("Connection", "close")      # no length, so the end of the connection is the end of the stream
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

        def _person(self):
            """Who is calling, with their role; None when nobody is signed in."""
            from . import cf_access
            if cf_access.ENABLED:
                email = self._cf_user()
                return access.resolve(store, {"email": email}) if email else None
            if config.TRUST_EASYAUTH:
                ident = access.from_easyauth(self.headers)
                return access.resolve(store, ident) if ident else None
            return LOCAL if self.client_address[0] in ("127.0.0.1", "::1") else None

        def _gate(self, method, path):
            """True when this person may use this route; otherwise the answer has been sent."""
            need = access.needs(method, path)
            self.person = None
            access.set_current(None)
            if need == access.OPEN:
                return True
            self.person = self._person()
            access.set_current(self.person)
            page = method == "GET" and not path.startswith(("/api/", "/stream", "/replay/"))
            if not self.person:
                at = config.ENV.get("COCKPIT_BASE_URL", "")
                self._json({"error": "sign_in", "detail": "Sign in to the cockpit" + (f" at {at}" if at else "") + "."}, 401)
                return False
            role = self.person["role"]
            if access.allows(role, need):
                return True
            if page:
                self.notice("off" if not self.person["active"] else "waiting" if not role else "role")
                return False
            if method == "POST" and role:
                access.record(store, "Was refused", f"{path} needs {access.LABEL[need]}")
            if path == "/api/updates/install" and role:
                from . import updates
                self._json(updates.not_allowed(store, self.person), 403)
                return False
            detail = f"You are a {access.LABEL[role]} here, and this needs the {access.LABEL[need]} role. An admin of this cockpit can change that on People." if role else "You don't have permission to use this cockpit yet. Ask one of its admins to give you a role on People."
            self._json({"error": "needs_role", "status": "refused", "need": need, "have": role, "detail": detail}, 403)
            return False

        def _me(self):
            from . import cf_access
            p = self.person or {}
            mode = "cloudflare" if cf_access.ENABLED else "entra" if config.TRUST_EASYAUTH else "local"
            return {"email": p.get("email", ""), "name": p.get("name", ""), "role": p.get("role"), "label": access.LABEL.get(p.get("role"), ""), "mode": mode,
                    "sign_out": {"cloudflare": "/cdn-cgi/access/logout", "entra": "/.auth/logout?post_logout_redirect_uri=/"}.get(mode),
                    "waiting": access.waiting(store) if p.get("role") == "admin" else 0}

        def _people(self, d):
            return self._json({**d, "mode": self._me()["mode"], "me": self.person["email"],
                               "address": config.ENV.get("COCKPIT_BASE_URL") or "https://" + (self.headers.get("Host") or "")})

        def notice(self, kind):
            """A page that says why there is nothing to see here, and who can change that."""
            who = [{"name": a["name"], "email": a["email"]} for a in access.admins(store)]
            return self.static("/notice.html", 403, {"kind": kind, "admins": who})

        def do_GET(self):
            self._answer(self._get)

        def do_POST(self):
            self._answer(self._post)

        def _answer(self, route):
            """Run a route. One that fails still gets an answer that says so, instead of a dropped connection."""
            self.answered = False
            try:
                route()
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as e:  # noqa: BLE001 - reported to the person and to the log
                log.warning("%s %s: %s: %s", self.command, self.path.split("?")[0], type(e).__name__, e)
                if self.answered:
                    self.close_connection = True
                else:
                    bad = isinstance(e, ValueError)              # not a number, or not JSON
                    self._json({"error": "bad_request" if bad else "failed", "status": "failed", "detail": str(e)[:300]}, 400 if bad else 500)
            finally:
                access.set_current(None)

        def _get(self):
            u = urllib.parse.urlparse(self.path)
            qs = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            p = u.path.rstrip("/") or "/"
            from . import bootstrap, cf_access
            first_run = bootstrap.needed()
            if first_run:                 # before the cockpit has an identity, nothing but the first-run page
                if cf_access.ENABLED and p != "/api/health" and not self._cf_user():
                    return self._json({"error": "sign_in"}, 401)
                if p not in FIRST_RUN_PATHS:
                    return self._json({"error": "first run: open /setup"}, 403) if p.startswith("/api/") else self._redirect("/setup")
                self.person = None
            elif not self._gate("GET", p):
                return
            onboarded = bool(config.load_profile().get("onboarded"))
            if not first_run and not onboarded and self.person and self.person["role"] != "admin" and access.needs("GET", p) == "viewer" \
                    and not p.startswith(("/api/", "/stream", "/replay/")):
                return self.notice("setup")
            try:
                if p == "/api/health":
                    # open to anyone, so it says whether something is wrong, not what (that is in /api/state)
                    brief_ = lambda s: {**s, "last_error": "see the log" if s.get("last_error") else None}
                    return self._json({"collector": brief_(collector.status), "watchdog": brief_(watchdog.status),
                                       "cursor": store.max_cursor(), "first_run": bootstrap.needed()})
                if p == "/api/me":
                    return self._json(self._me())
                if p == "/api/updates":
                    from . import updates
                    return self._json(updates.status(store, self.person))
                if p == "/api/people":
                    return self._people(access.people(store))
                if p == "/api/people/find":
                    return self._json(access.find(qs.get("q")) if config.TRUST_EASYAUTH else {"people": []})
                if p == "/api/activity":
                    return self._json({"activity": access.activity(store)})
                if p == "/api/bootstrap":
                    return self._json(bootstrap.status())
                if p == "/api/setup":
                    from . import setup_api
                    return self._json({**setup_api.status(collector.mcp), "questionnaire": json.loads((config.ROOT / "cockpit" / "onboarding" / "questionnaire.json").read_text()),
                                       "defaults": __import__("cockpit.presets", fromlist=["defaults"]).defaults(), "last_fix": (self.server.__dict__.pop("last_fix", None))})
                if p.startswith("/api/app/"):
                    from . import app_api
                    if p == "/api/app/today":
                        n = access.waiting(store) if self.person["role"] == "admin" else 0
                        ask = [{"kind": "people", "level": 2, "title": f"{n} {'person is' if n == 1 else 'people are'} waiting for access",
                                "text": "They signed in, but nobody has given them a role yet.", "primary": {"label": "Open People", "href": "#/people"}}] if n else []
                        if self.person["role"] == "admin":
                            from . import updates
                            ask += updates.card(store)
                        ask += connection_cards(collector.status, watchdog.status, self.person["role"] == "admin")
                        return self._json(app_api.today(store, collector.mcp, ask))
                    if p == "/api/app/results":
                        return self._json(app_api.results(store, qs.get("category"), qs.get("q")))
                    if p.startswith("/api/app/results/"):
                        b = app_api.brief(store, p.rsplit("/", 1)[1])
                        if not b:
                            return self._json({"error": "not found"}, 404)
                        st = {r["id"]: r["status"] for r in store.q("SELECT id, status FROM todo WHERE session_id=?", (b["id"],))}
                        b = {**b, "actions": [{**a, "todo": (tid := app_api.todo_id(b["id"], a["title"])), "todo_status": st.get(tid, "open")} for a in b["actions"]]}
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
                    if p.startswith("/api/app/todo/"):       # one step; /activity also has Defender count who uses its assets
                        s = app_api.step(store, p.split("/")[4], ask=p.endswith("/activity"))
                        return self._json(s) if s else self._json({"error": "not found"}, 404)
                    if p == "/api/app/tasks":
                        return self._json(app_api.tasks(collector.mcp))
                    if p == "/api/app/articles":
                        return self._json(app_api.pick_articles(qs.get("q")))
                    if p == "/api/app/incidents":
                        return self._json({"incidents": [dict(r) for r in store.q("SELECT id, title, severity, status, created_at, covered_by FROM incidents WHERE status IN ('active','inProgress') ORDER BY created_at DESC LIMIT 60")]})
                if p in ("/app", "/today", "/results", "/todo", "/run", "/schedule", "/summary", "/people", "/updates"):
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
                if p == "/" and "state" in qs and ("code" in qs or "error" in qs) and self.person["role"] == "admin":
                    from . import setup_api
                    try:
                        self.server.last_fix = setup_api.callback(qs)
                    except Exception as e:
                        self.server.last_fix = {"ok": False, "detail": str(e)[:300]}
                    fix = self.server.last_fix
                    access.record(store, "Signed in to connect or repair", "; ".join(map(str, fix.get("fixed") or [])) or fix.get("detail", ""))
                    return self._redirect("/setup#checks")
                if p == "/" and ("admin_consent" in qs or "error" in qs) and self.person["role"] == "admin":       # back from Microsoft's approval page
                    from . import setup_api
                    self.server.last_fix = setup_api.consent_result(qs)
                    return self._redirect("/setup#checks")
                if p == "/setup":
                    return self.static("/setup.html")
                if p == "/" and not onboarded:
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

        def _post(self):
            u = urllib.parse.urlparse(self.path)
            raw = self.body
            if u.path.startswith("/api/bootstrap/"):
                # First run on Azure, before the cockpit has an app registration (so before sign-in exists).
                # Only an account in this tenant can finish the device-code sign-in, and pasted values are
                # proven against this tenant first; once the app has its identity these routes close.
                from . import bootstrap
                if not bootstrap.needed() or self.headers.get("X-Cockpit") != "1":
                    return self._json({"error": "forbidden"}, 403)
                body = json.loads(raw or b"{}")
                if u.path == "/api/bootstrap/start":
                    return self._json(bootstrap.start())
                if u.path == "/api/bootstrap/manual":
                    return self._json(bootstrap.manual(str(body.get("client_id", "")), str(body.get("secret", "")), str(body.get("admin", ""))[:254]))
                return self._json({"error": "not found"}, 404)
            from . import bootstrap
            # the header proves the call came from the cockpit's own pages, not from another site in the same browser
            if bootstrap.needed() or self.headers.get("X-Cockpit") != "1":
                return self._json({"error": "forbidden"}, 403)
            if not self._gate("POST", u.path):
                return
            body = json.loads(raw or b"{}")
            from . import updates
            if u.path == "/api/updates/check":
                updates.check(updates.AGAIN_AFTER_S)
                return self._json(updates.status(store, self.person))
            if u.path == "/api/updates/install":
                try:
                    return self._json(updates.install(store, str(body.get("version") or "")), 202)
                except updates.Problem as e:
                    return self._json({"error": e.title, "title": e.title, "detail": e.text, "kind": e.kind, "command": e.command}, e.status)
            if updates.busy():            # the next version already has its copy of the data: a change made now would be lost
                return self._json({"error": "updating", "status": "refused", "detail": "The cockpit is being updated. Try again in a minute."}, 503)
            if u.path.startswith("/api/people/"):
                try:
                    if u.path == "/api/people/add":
                        return self._people(access.add(store, body.get("email"), body.get("role"), str(body.get("name") or "")[:120], str(body.get("oid") or "")[:60], directory=config.TRUST_EASYAUTH))
                    if u.path == "/api/people/change":
                        return self._people(access.change(store, body.get("id"), body.get("role"), body.get("active")))
                    if u.path == "/api/people/remove":
                        return self._people(access.remove(store, body.get("id")))
                    if u.path == "/api/people/default":
                        return self._people(access.set_default(store, body.get("value")))
                except access.Refused as e:
                    return self._json({"error": str(e)}, 409)
            log_run = lambda r: (r.get("status") in ("started", "dry_run") and access.record(
                store, "Started an agent" if r["status"] == "started" else "Started an agent (dry run)", r.get("reason", "")), r)[1]
            if u.path == "/api/actions/run" and actions:
                return self._json(log_run(manual_action(actions, store, body)))
            if u.path.startswith("/api/app/"):
                from . import app_api
                try:
                    if u.path == "/api/app/ack":
                        keys = body.get("keys") or [str(body.get("key", ""))[:120]]
                        for k in ([keys] if isinstance(keys, str) else keys)[:50]:
                            kind, _, ref = str(k).partition(":")
                            b = app_api.brief(store, ref) if kind in ("threat", "answer", "fail") else None
                            access.record(store, "Marked a threat as handled" if kind == "threat" else "Dismissed a card", b["title"] if b else
                                          {"unc": "Incidents with no agent", "budget": "Monthly budget", "sched": "Schedule: " + ref, "stopped": "Runs that did not start", "update": "New version " + ref}.get(kind, str(k)[:80]))
                        return self._json(app_api.ack(store, keys))
                    if u.path.startswith("/api/app/todo/"):
                        tid = u.path.rsplit("/", 1)[1]
                        if body.get("go_ahead"):
                            r = app_api.go_ahead(store, tid, body["go_ahead"])
                            if r.get("logged"):
                                access.record(store, "Went ahead with a risky step", r["logged"])
                            return self._json({"ok": True})
                        try:
                            r = app_api.set_todo(store, tid, body.get("status"), body.get("note"))
                        except app_api.Held as e:
                            return self._json({"error": "go_ahead", "detail": str(e)}, 409)
                        t_ = store.q("SELECT title FROM todo WHERE id=?", (tid,))
                        access.record(store, {"done": "Finished a step", "dismissed": "Marked a step as not needed"}.get(body.get("status"), "Reopened a step"), t_[0]["title"] if t_ else tid)
                        return self._json(r)
                    if u.path == "/api/app/mode":
                        with config.changing:
                            p_ = config.load_profile()
                            p_.setdefault("automation", {})["dry_run"] = body.get("mode") != "live"
                            config.save_profile(p_)
                        access.record(store, "Switched to dry run" if p_["automation"]["dry_run"] else "Went live")
                        return self._json({"mode": "dry_run" if p_["automation"]["dry_run"] else "live"})
                    if u.path == "/api/app/run" and actions:
                        return self._json(log_run(app_api.run(store, actions, collector.mcp, body)))
                except Exception as e:
                    return self._json({"error": str(e)[:300]}, 400)
            if u.path.startswith("/api/schedule"):
                from . import schedule_api
                try:
                    if u.path == "/api/schedule":
                        old = json.loads(json.dumps(schedule_api.current(collector.mcp)))
                        r = schedule_api.save(collector.mcp, body["plan"]) if body.get("plan") else schedule_api.update(collector.mcp, body)
                        access.record(store, "Changed the schedule", _schedule_changes(old, r))
                        return self._json(r)
                    if u.path == "/api/schedule/evaluate":      # the wizard: recompute status without saving
                        from . import schedule
                        return self._json(schedule.finish(body["plan"], schedule_api.contracts(collector.mcp)))
                    if u.path == "/api/schedule/reset":
                        r = schedule_api.reset(collector.mcp, body.get("unique"))
                        access.record(store, "Put a playbook back to the suggestion", next((e["playbook"] for e in r.get("playbooks", []) if e["unique"] == body.get("unique")), ""))
                        return self._json(r)
                    if u.path == "/api/schedule/run":
                        return self._json(log_run(run_now(actions, store, collector.mcp, body)))
                except Exception as e:
                    return self._json({"error": str(e)[:300]}, 400)
            if u.path.startswith("/api/setup/"):
                from . import setup_api
                try:
                    if u.path == "/api/setup/import":
                        r = setup_api.import_setup(body.get("doc"), body.get("mode", "dry_run"))
                        access.record(store, "Imported a setup", r.get("error") or "")
                        return self._json(r)
                    if u.path == "/api/setup/answers":
                        return self._json(setup_api.save_answers(body.get("answers", {})))
                    if u.path == "/api/setup/plan":
                        from . import schedule_api
                        setup_api.save_answers(body.get("answers", {}))
                        return self._json(schedule_api.review(collector.mcp, body.get("answers", {}), fresh=bool(body.get("fresh"))))
                    if u.path == "/api/setup/apply":
                        r = setup_api.apply_v2(collector.mcp, body.get("answers", {}), body["plan"], body.get("mode", "dry_run"))
                        access.record(store, "Applied the setup", r.get("error") or ("live" if body.get("mode") == "live" else "dry run"))
                        return self._json(r)
                except Exception as e:
                    return self._json({"error": str(e)[:300]}, 400)
            return self._json({"error": "not found"}, 404)

        def stream(self, cursor):
            self._sse_start()
            self._sse({"cursor": cursor, "mode": "live"}, "hello")
            person = self.person
            last_beat = time.time()
            while True:
                evs = store.events_since(cursor)
                for e in evs:
                    self._sse(e)
                    cursor = e["cursor"]
                if time.time() - last_beat > 15:
                    if not access.still_allowed(store, person):
                        return
                    self.wfile.write(b": beat\n\n")
                    self.wfile.flush()
                    last_beat = time.time()
                time.sleep(1)

        def replay(self, sid, speed, maxgap):
            evs = store.session_events(sid)
            self._sse_start()
            self._sse({"session": sid, "mode": "replay", "speed": speed, "events": len(evs)}, "hello")
            prev, person, speed, maxgap = None, self.person, max(speed, 1), min(max(maxgap, 0), 10)
            for e in evs:
                if not access.still_allowed(store, person):
                    return
                t = _ts(e["t"])
                if prev is not None:
                    time.sleep(min(max(t - prev, 0) / speed, maxgap))
                prev = t
                self._sse({**e, "replay": True})
            self._sse({"session": sid}, "end")

        def static(self, p, code=200, notice=None):
            f = (WEB / ("show.html" if p == "/" else p.lstrip("/"))).resolve()
            if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
                return self._json({"error": "not found"}, 404)
            b = f.read_bytes()
            if f.suffix == ".html":  # stamp local scripts and styles with the build, so a deploy is never hidden by a cached copy
                from . import updates
                v = ASSET_VERSION.encode()
                js = lambda o: json.dumps(o).replace("<", "\\u003c").encode()
                b = re.sub(rb'((?:src|href)="(?!https?:|//|#|data:)[^"?]+\.(?:js|css))"', rb'\1?v=' + v + rb'"', b)
                b = b.replace(b"<head>", b'<head><script>window.COCKPIT_V="' + v + b'";window.COCKPIT_VERSION="' + updates.VERSION.encode() + b'";window.COCKPIT_ME=' + js(self._me()) + b";window.COCKPIT_NOTICE=" + js(notice)
                              + b";document.documentElement.dataset.role=(COCKPIT_ME.role||'none')</script>", 1)
                self.nonce = secrets.token_urlsafe(18)
                b = re.sub(rb"<script(?=[ >])", b'<script nonce="' + self.nonce.encode() + b'"', b)
            self.send_response(code)
            self.send_header("Content-Type", mimetypes.guess_type(str(f))[0] or "application/octet-stream")
            self.send_header("Cache-Control", "no-store" if f.suffix in (".html", ".js", ".css", ".json") else "no-cache")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

    return H


def serve(store, collector, watchdog, port=None, actions=None):
    from . import app_api, updates
    app_api.init(store)
    access.init(store)
    updates.started(store)
    srv = ThreadingHTTPServer((config.BIND, port or config.PORT), make_handler(store, collector, watchdog, actions))
    srv.daemon_threads = True
    return srv
