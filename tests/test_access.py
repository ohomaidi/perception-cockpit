"""Who may do what: every route with every role, in each way of signing in, and the rules for people.

python3 -m unittest discover tests
"""
import base64
import http.client
import json
import os
import re
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

os.environ.setdefault("COCKPIT_DATA_DIR", tempfile.mkdtemp())          # never the real database

from cockpit import access, actions, app_api, bootstrap, cf_access, config, schedule, server, setup_api, store, updates, watchdog  # noqa: E402

SERVER = (Path(server.__file__)).read_text()
GETS = {  # every GET route server.py answers, and the lowest role that may use it
    "/": "viewer", "/today": "viewer", "/results": "viewer", "/todo": "viewer", "/run": "viewer", "/schedule": "viewer", "/summary": "viewer",
    "/people": "viewer", "/app": "viewer", "/live": "viewer", "/setup": "admin",
    "/api/app/today": "viewer", "/api/app/results": "viewer", "/api/app/results/x": "viewer", "/api/app/summary": "viewer", "/api/app/assets": "viewer",
    "/api/app/todo": "viewer", "/api/app/todo/x": "viewer", "/api/app/todo/x/activity": "viewer", "/api/app/tasks": "viewer", "/api/app/incidents": "viewer", "/api/app/articles": "analyst",
    "/api/schedule": "viewer", "/api/schedule/preview": "viewer", "/api/schedule/pick?kind=none": "analyst",
    "/api/state": "viewer", "/api/events": "viewer", "/api/actions": "viewer", "/api/onboarding": "viewer",
    "/api/sessions/x": "viewer", "/api/sessions/x/output?path=y": "viewer", "/replay/x": "viewer", "/stream": "viewer",
    "/api/setup": "admin", "/api/setup/export": "admin", "/api/setup/subscriptions": "admin", "/setup/login": "admin", "/api/bootstrap": "admin",
    "/api/people": "admin", "/api/people/find?q=ab": "admin", "/api/activity": "admin", "/api/made-up": "admin", "/feed.html": "admin",
    "/updates": "viewer", "/api/updates": "viewer",
    "/api/me": "none", "/core/me.js": "none", "/api/health": "open", "/core/palette.css": "open", "/core/mode.js": "open",
}
POSTS = {
    "/api/actions/run": "analyst", "/api/app/ack": "analyst", "/api/app/run": "analyst", "/api/app/todo/x": "analyst", "/api/schedule/run": "analyst",
    "/api/app/mode": "admin", "/api/schedule": "admin", "/api/schedule/evaluate": "admin", "/api/schedule/reset": "admin",
    "/api/setup/import": "admin", "/api/setup/answers": "admin", "/api/setup/plan": "admin", "/api/setup/apply": "admin",
    "/api/updates/check": "viewer", "/api/updates/install": "admin",
    "/api/people/add": "admin", "/api/people/change": "admin", "/api/people/remove": "admin", "/api/people/default": "admin", "/api/made-up": "admin",
}
LEVEL = {"open": 0, "none": 1, "viewer": 2, "analyst": 3, "admin": 4}


class MCP:
    def call(self, *a, **k):
        return {"value": [{**c, "id": c["uniqueName"], "triggers": [], "agents": []} for c in schedule.STANDARD]}


class Collector:
    mcp, status = MCP(), {"last_error": "secret detail", "last_poll": 1}


def principal(email, oid=None, roles=(), name="", role_typ="roles"):
    claims = [{"typ": "preferred_username", "val": email}, {"typ": "name", "val": name}] + [{"typ": role_typ, "val": r} for r in roles]
    if oid:
        claims.append({"typ": "http://schemas.microsoft.com/identity/claims/objectidentifier", "val": oid})
    return {"X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps({"auth_typ": "aad", "claims": claims, "role_typ": role_typ}).encode()).decode(),
            "X-MS-CLIENT-PRINCIPAL-NAME": email}


class Base(unittest.TestCase):
    easyauth, onboarded, offline = True, True, True          # offline: never look for a new version on GitHub

    def setUp(self):
        d = tempfile.mkdtemp()
        self.profile = {"account": "Test", "onboarded": self.onboarded, "automation": {"dry_run": True}}

        def save(p):
            self.profile = json.loads(json.dumps(p))
        self.store = store.Store(Path(d) / "t.db")
        for p in (mock.patch.object(config, "load_profile", lambda: json.loads(json.dumps(self.profile))), mock.patch.object(config, "save_profile", save),
                  mock.patch.object(config, "TRUST_EASYAUTH", self.easyauth), mock.patch.object(config, "BACKUP_DIR", ""),
                  mock.patch.dict(config.ENV, {"COCKPIT_ADMINS": ""}), mock.patch.object(cf_access, "ENABLED", False),
                  mock.patch.object(bootstrap, "needed", lambda: False), mock.patch.object(server, "onboarding", lambda **k: {}),
                  mock.patch.object(setup_api, "status", lambda mcp: {}), mock.patch.object(setup_api, "export_setup", lambda: {}),
                  mock.patch.object(setup_api, "discover_subscriptions", lambda: {}), mock.patch.object(app_api, "pick_articles", lambda q=None: {}),
                  mock.patch.object(app_api, "tasks", lambda mcp: {}), mock.patch.object(schedule, "preview", lambda *a: {}),
                  mock.patch.object(updates, "check", lambda *a: None) if self.offline else mock.patch.object(access, "who", access.who),
                  mock.patch.object(access, "find", lambda q: {"people": []})):
            p.start()
            self.addCleanup(p.stop)
        acts, wd = actions.Actions(self.store, Collector.mcp), watchdog.Watchdog(self.store)
        app_api.init(self.store)
        access.init(self.store)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.store, Collector, wd, acts))
        self.srv.daemon_threads = True
        self.srv.handle_error = lambda *a: None                 # the stream tests hang up on purpose
        threading.Thread(target=self.srv.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ask(self, method, path, headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
        c.request(method, path, json.dumps(body or {}) if method == "POST" else None, {**({"X-Cockpit": "1"} if method == "POST" else {}), **(headers or {})})
        r = c.getresponse()
        out = r.status, b"" if path.startswith(("/stream", "/replay")) and r.status == 200 else r.read()
        c.close()
        return out

    def give(self, email, role, **k):
        self.store.x("INSERT INTO people(email,role,active,source,oid,last_seen) VALUES(?,?,?,?,?,?)", (email, role, k.get("active", 1), k.get("source", "people"), k.get("oid"), k.get("seen")))
        self.store.meta("access:claimed", "1")

    def role(self, email, **k):
        return access.resolve(self.store, {"email": email, **k})["role"]


class Routes(Base):
    def test_every_route_with_every_role(self):
        for r in access.ROLES:
            self.give(f"{r}@x.com", r)
        self.give("off@x.com", "admin", active=0)
        who = [(None, 0), ("new@x.com", 1), ("off@x.com", 1)] + [(f"{r}@x.com", LEVEL[r]) for r in access.ROLES]
        for method, routes in (("GET", GETS), ("POST", POSTS)):
            for path, need in routes.items():
                for email, level in who:
                    with self.subTest(f"{method} {path} as {email}"), mock.patch.object(actions.Actions, "start", lambda *a, **k: {"status": "refused"}):
                        code, body = self.ask(method, path, principal(email) if email else {})
                        if level >= LEVEL[need]:
                            self.assertNotIn(code, (401, 403), body[:200])
                        else:
                            self.assertEqual(code, 403 if email else 401, body[:200])
                            self.assertNotIn(b"Test", body)

    def test_browser_protection_on_every_answer(self):
        self.give("viewer@x.com", "viewer")
        nonces = set()
        for path, who in (("/", "viewer@x.com"), ("/live", "viewer@x.com"), ("/", "new@x.com"), ("/api/app/today", "viewer@x.com"), ("/core/me.js", "viewer@x.com"), ("/nothing", "viewer@x.com"), ("/api/state", None)):
            c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=10)
            c.request("GET", path, headers=principal(who) if who else {})
            r = c.getresponse()
            body, csp = r.read().decode(errors="replace"), r.getheader("Content-Security-Policy")
            with self.subTest(path=path, who=who):
                self.assertIn("frame-ancestors 'none'", csp)
                self.assertEqual((r.getheader("X-Content-Type-Options"), r.getheader("X-Frame-Options")), ("nosniff", "DENY"))
                self.assertNotIn("Python", r.getheader("Server"))
                if "text/html" in r.getheader("Content-Type"):
                    nonce = re.search(r"script-src 'self' 'nonce-([^']+)'", csp).group(1)
                    self.assertEqual(body.count("<script"), body.count(f'<script nonce="{nonce}"'))
                    self.assertNotIn("unsafe-inline", csp.split("style-src")[0])
                    self.assertNotIn(nonce, nonces)                # a new one every time
                    nonces.add(nonce)
            c.close()
        self.assertEqual(len(nonces), 4)              # an unknown address is for admins: a page says so

    def test_the_list_covers_the_server(self):
        """A route added to server.py must be added to access.py and to the table above."""
        in_server = set(re.findall(r'(?:p|u\.path) (?:==|in) \(?"(/[^"]*)"', SERVER)) | set(re.findall(r'"(/(?:app|today|results|todo|run|schedule|summary|people|updates))"', SERVER))
        known = {k.split("?")[0] for k in {**GETS, **POSTS}} | {"/api/bootstrap/start", "/api/bootstrap/manual"}    # first run only
        self.assertEqual(in_server - known, set())
        for path, need in GETS.items():
            self.assertEqual({"open": "open", "none": "signed_in"}.get(need, need), access.needs("GET", path.split("?")[0]), path)
        for path, need in POSTS.items():
            self.assertEqual(need, access.needs("POST", path), path)

    def test_odd_paths_stay_closed(self):
        self.give("viewer@x.com", "viewer")
        for p in ("//api/setup", "/api//setup", "/API/setup", "/api/setup/", "/core/../setup.html", "/api/app/../people", "/api/people%2f", "/core/../../cockpit/profile.json"):
            code, body = self.ask("GET", p, principal("viewer@x.com"))
            self.assertIn(code, (403, 404), p)
        self.assertEqual(self.ask("POST", "/api/app/mode/", principal("viewer@x.com"), {"mode": "live"})[0], 403)

    def test_writes_need_the_cockpit_header(self):
        self.give("admin@x.com", "admin")
        self.assertEqual(self.ask("POST", "/api/app/mode", {**principal("admin@x.com"), "X-Cockpit": "0"}, {"mode": "live"})[0], 403)
        self.assertTrue(self.profile["automation"]["dry_run"])

    def test_a_refusal_leaves_the_connection_usable(self):
        self.give("v@x.com", "viewer")
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_port, timeout=5)
        for want in (403, 403, 200):
            m = "POST" if want == 403 else "GET"
            c.request(m, "/api/app/mode" if m == "POST" else "/api/me", '{"mode": "live"}' if m == "POST" else None, {"X-Cockpit": "1", **principal("v@x.com")})
            r = c.getresponse()
            r.read()
            self.assertEqual(r.status, want)
        c.close()

    def raw(self, data):
        import socket
        with socket.create_connection(("127.0.0.1", self.srv.server_port), timeout=2) as s:
            s.sendall(data)
            out = b""
            try:
                while chunk := s.recv(65536):
                    out += chunk
            except socket.timeout:
                pass
        return out

    def test_a_second_request_cannot_hide_in_the_first(self):
        self.give("boss@x.com", "admin")
        evil = b'{"email":"evil@x.com","role":"admin"}'
        inner = b"POST /api/people/add HTTP/1.1\r\nHost: x\r\nX-Cockpit: 1\r\nX-MS-CLIENT-PRINCIPAL-NAME: boss@x.com\r\nConnection: close\r\nContent-Length: %d\r\n\r\n%s" % (len(evil), evil)
        n = str(len(inner)).encode()
        for method in (b"GET /api/health", b"POST /api/app/ack", b"HEAD /api/health", b"PUT /x"):
            for framing in (b"Content-Length: " + n, b"Content-Length : " + n, b"Transfer-Encoding: chunked", b"Content-Length: 0\r\nContent-Length: " + n,
                            b"Content-Length: +" + n, b"Content-Length: -1", b"junk line\r\nContent-Length: " + n):
                if method.startswith(b"POST") and framing == b"Content-Length: " + n:
                    continue                                   # an ordinary post: its body is read
                with self.subTest(method=method, framing=framing):
                    out = self.raw(method + b" HTTP/1.1\r\nHost: x\r\n" + framing + b"\r\n\r\n" + inner)
                    self.assertEqual(out.count(b"HTTP/1.1 "), 1, out[:300])
                    self.assertEqual(self.store.q("SELECT * FROM people WHERE email='evil@x.com'"), [])

    def test_ordinary_bodies_are_read(self):
        """Proxies may send a body in chunks, or an empty one on a plain read; the next request must still work."""
        self.give("a@x.com", "admin")
        h = "".join(f"{k}: {v}\r\n" for k, v in principal("a@x.com").items()).encode() + b"Host: x\r\nX-Cockpit: 1\r\n"
        out = self.raw(b"GET /api/me HTTP/1.1\r\n" + h + b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n"
                       + b"POST /api/app/mode HTTP/1.1\r\n" + h + b"Transfer-Encoding: chunked\r\n\r\n7\r\n{\"mode\"\r\n9\r\n: \"live\"}\r\n0\r\n\r\n"
                       + b"GET /api/me HTTP/1.1\r\n" + h + b"Content-Length: 0\r\nConnection: close\r\n\r\n")
        self.assertEqual(out.count(b"HTTP/1.1 200"), 3, out[:600])
        self.assertFalse(self.profile["automation"]["dry_run"])

    def test_streams_end_when_access_does(self):
        self.give("admin@x.com", "admin")
        self.give("v@x.com", "viewer")
        evs = [{"t": f"2026-01-01T00:0{i}:00Z", "cursor": i} for i in range(5)]
        n = []

        def session_events(sid):
            self.store.x("UPDATE people SET active=0 WHERE email='v@x.com'")       # turned off just as the replay starts
            n.append(sid)
            return evs
        with mock.patch.object(self.store, "session_events", session_events):
            h = "".join(f"{k}: {v}\r\n" for k, v in principal("v@x.com").items()).encode()
            out = self.raw(b"GET /replay/x?speed=1000 HTTP/1.1\r\nHost: x\r\n" + h + b"\r\n")
        self.assertEqual((n, out.count(b"event: ev"), b"event: hello" in out), (["x"], 0, True))

    def test_health_says_that_not_what(self):
        self.assertNotIn(b"secret detail", self.ask("GET", "/api/health")[1])

    def test_pages_say_who_is_signed_in_safely(self):
        self.give("v@x.com", "viewer")
        code, body = self.ask("GET", "/", principal("v@x.com", name="</script><script>alert(1)//"))
        self.assertEqual(code, 200)
        self.assertNotIn(b"</script><script>alert", body)
        self.assertIn(b'"role": "viewer"', body)
        code, body = self.ask("GET", "/", principal("new@x.com"))
        self.assertEqual(code, 403)
        self.assertIn(b'"kind": "waiting"', body)

    def test_what_people_do_is_logged(self):
        self.give("admin@x.com", "admin")
        self.give("viewer@x.com", "viewer")
        self.ask("POST", "/api/app/mode", principal("admin@x.com"), {"mode": "live"})
        self.ask("POST", "/api/app/mode", principal("viewer@x.com"), {"mode": "dry_run"})
        log = [(a["who"], a["action"]) for a in access.activity(self.store)]
        self.assertIn(("admin@x.com", "Went live"), log)
        self.assertIn(("viewer@x.com", "Was refused"), log)
        self.assertFalse(self.profile["automation"]["dry_run"])

    def test_a_run_carries_the_name_of_who_started_it(self):
        self.give("ana@x.com", "analyst")
        code, body = self.ask("POST", "/api/actions/run", principal("ana@x.com"), {"incident": "42"})
        self.assertEqual(json.loads(body)["status"], "dry_run")
        self.assertEqual(self.store.q("SELECT who FROM actions")[0]["who"], "ana@x.com")
        actions.Actions(self.store, Collector.mcp)._record("watchdog", "k", "p", [], "refused")
        self.assertEqual(self.store.q("SELECT who FROM actions ORDER BY id DESC")[0]["who"], "")

    def test_a_ticked_step_carries_a_name(self):
        self.give("ana@x.com", "analyst")
        self.store.x("INSERT INTO todo(id,session_id,title,status) VALUES('t1','s','Reset the password','open')")
        self.ask("POST", "/api/app/todo/t1", principal("ana@x.com"), {"status": "done"})
        self.assertEqual(self.store.q("SELECT who, status FROM todo"), [{"who": "ana@x.com", "status": "done"}])

    def test_admins_see_who_is_waiting(self):
        self.give("admin@x.com", "admin")
        self.give("viewer@x.com", "viewer")
        self.ask("GET", "/", principal("new@x.com"))
        kinds = lambda e: [n["kind"] for n in json.loads(self.ask("GET", "/api/app/today", principal(e))[1])["needs"]]
        self.assertIn("people", kinds("admin@x.com"))
        self.assertNotIn("people", kinds("viewer@x.com"))


class Unfinished(Base):
    onboarded = False

    def test_only_admins_reach_setup(self):
        self.give("admin@x.com", "admin")
        self.give("viewer@x.com", "viewer")
        self.assertEqual(self.ask("GET", "/", principal("admin@x.com"))[0], 302)
        code, body = self.ask("GET", "/", principal("viewer@x.com"))
        self.assertEqual(code, 403)
        self.assertIn(b'"kind": "setup"', body)


class Laptop(Base):
    easyauth = False

    def test_no_sign_in_means_admin_and_headers_are_ignored(self):
        self.give("viewer@x.com", "viewer")
        code, body = self.ask("GET", "/api/me", principal("viewer@x.com"))
        self.assertEqual((json.loads(body)["role"], json.loads(body)["mode"]), ("admin", "local"))
        self.assertEqual(self.ask("GET", "/api/setup")[0], 200)

    def test_cloudflare_goes_by_its_own_token(self):
        self.give("v@x.com", "viewer")
        with mock.patch.object(cf_access, "ENABLED", True), mock.patch.object(cf_access, "verify", lambda t: {"good": "V@x.com"}.get(t)):
            self.assertEqual(self.ask("GET", "/api/state", principal("admin@x.com", roles=["Cockpit.Admin"]))[0], 401)
            self.assertEqual(self.ask("GET", "/api/state", {"Cf-Access-Jwt-Assertion": "good"})[0], 200)
            self.assertEqual(self.ask("GET", "/api/setup", {"Cf-Access-Jwt-Assertion": "good", **principal("a@x.com", roles=["Cockpit.Admin"])})[0], 403)

    def test_first_run_shows_only_setup(self):
        with mock.patch.object(bootstrap, "needed", lambda: True):
            self.assertEqual(self.ask("GET", "/setup")[0], 200)
            self.assertEqual(self.ask("GET", "/api/health")[0], 200)
            self.assertEqual(self.ask("GET", "/api/bootstrap")[0], 200)
            self.assertEqual(self.ask("GET", "/")[0], 302)
            for p in ("/api/people", "/api/state", "/api/me"):
                self.assertEqual(self.ask("GET", p)[0], 403, p)
            self.assertEqual(self.ask("POST", "/api/people/add", {}, {"email": "a@x.com", "role": "admin"})[0], 403)


class People(Base):
    def test_only_the_very_first_person_becomes_admin(self):
        self.assertEqual(self.role("first@x.com"), "admin")
        self.assertIsNone(self.role("second@x.com"))
        self.store.x("DELETE FROM people")                       # even with an empty list, that door stays shut
        self.assertIsNone(self.role("third@x.com"))

    def test_named_admins(self):
        with mock.patch.dict(config.ENV, {"COCKPIT_ADMINS": "Boss@x.com, 0000-oid"}):
            self.assertIsNone(self.role("early@x.com"))          # being first does not count when admins are named
            self.assertEqual(self.role("boss@x.com"), "admin")
            self.assertEqual(self.role("other@x.com", oid="0000-OID"), "admin")
            pid = self.store.q("SELECT id FROM people WHERE email='boss@x.com'")[0]["id"]
            for f in (lambda: access.change(self.store, pid, role="viewer"), lambda: access.change(self.store, pid, active=False), lambda: access.remove(self.store, pid)):
                self.assertRaises(access.Refused, f)
        self.assertIsNone(self.role("boss@x.com"))               # taken out of the setting: the role goes too
        self.assertIsNone(self.role("early@x.com"))

    def test_named_admin_gets_back_in(self):
        self.give("boss@x.com", "viewer", active=0)
        with mock.patch.dict(config.ENV, {"COCKPIT_ADMINS": "boss@x.com"}):
            self.assertEqual(self.role("boss@x.com"), "admin")

    def test_entra_role(self):
        self.give("admin@x.com", "admin")
        me = access.from_easyauth(principal("e@x.com", "o1", ["Cockpit.Viewer", "Cockpit.Analyst", "Other.Admin"]))
        self.assertEqual(access.resolve(self.store, me)["role"], "analyst")
        pid = self.store.q("SELECT id FROM people WHERE oid='o1'")[0]["id"]
        self.assertRaises(access.Refused, access.change, self.store, pid, role="admin")
        access.change(self.store, pid, active=False)             # turned off here wins over Entra
        self.assertIsNone(access.resolve(self.store, me)["role"])
        access.change(self.store, pid, active=True)
        self.assertEqual(access.resolve(self.store, me)["role"], "analyst")
        self.assertIsNone(access.resolve(self.store, access.from_easyauth(principal("e@x.com", "o1")))["role"])        # role removed in Entra

    def test_entra_role_in_the_long_claim_name(self):
        got = access.from_easyauth(principal("e@x.com", "o1", ["Cockpit.Admin"], role_typ="http://schemas.microsoft.com/ws/2008/06/identity/claims/role"))
        self.assertEqual(got["entra_role"], "admin")

    def test_last_entra_admin_leaving_does_not_open_the_door(self):
        self.assertEqual(self.role("e@x.com", oid="o1", entra_role="admin"), "admin")
        self.assertIsNone(self.role("e@x.com", oid="o1"))
        self.assertIsNone(self.role("stranger@x.com", oid="o2"))

    def test_broken_principal_is_nobody(self):
        self.give("admin@x.com", "admin")
        for raw in ("%%%", base64.b64encode(b"[1]").decode(), base64.b64encode(b"\xff\xfe").decode()):
            self.assertEqual(self.ask("GET", "/api/setup", {"X-MS-CLIENT-PRINCIPAL": raw})[0], 401, raw)

    def test_same_address_on_a_new_account_starts_over(self):
        self.give("sara@x.com", "admin", oid="old")
        self.give("admin@x.com", "admin")
        self.assertIsNone(self.role("sara@x.com", oid="new"))
        self.assertIsNone(self.role("sara@x.com", oid="old"))

    def test_renamed_account_keeps_its_role(self):
        self.give("sara@x.com", "analyst", oid="o1")
        self.assertEqual(self.role("sara.new@x.com", oid="o1"), "analyst")
        self.assertIsNone(self.role("sara@x.com", oid="o2"))      # someone else given the old address
        self.assertEqual(self.role("sara.new@x.com", oid="o1"), "analyst")

    def test_invite_is_taken_up_at_first_sign_in(self):
        self.give("admin@x.com", "admin")
        access.add(self.store, " Ana@X.com ", "analyst")
        self.assertEqual(self.role("ana@x.com", oid="o9", name="Ana"), "analyst")
        self.assertRaises(access.Refused, access.add, self.store, "ana@x.com", "admin")
        for bad in ("", "ana", "a@b", "a b@x.com", "<img@x.com>"):
            self.assertRaises(access.Refused, access.add, self.store, bad, "viewer")
        self.assertRaises(access.Refused, access.add, self.store, "z@x.com", "owner")

    def test_an_invite_under_a_new_address_counts(self):
        self.give("admin@x.com", "admin")
        self.assertIsNone(self.role("old@x.com", oid="o5"))
        access.add(self.store, "new@x.com", "analyst")
        self.assertEqual(self.role("new@x.com", oid="o5"), "analyst")
        self.assertEqual(len(self.store.q("SELECT * FROM people WHERE oid='o5'")), 1)

    def test_a_typed_address_becomes_the_sign_in_name(self):
        self.give("admin@x.com", "admin")
        hit = [{"oid": "O7", "name": "Sara", "email": "SK123@x.com"}]
        with mock.patch.object(access, "_users", lambda *a: hit):
            access.add(self.store, "sara.k@x.com", "analyst", directory=True)
        self.assertEqual(self.role("sk123@x.com", oid="o7"), "analyst")
        with mock.patch.object(access, "_users", lambda *a: []):
            self.assertRaises(access.Refused, access.add, self.store, "typo@x.com", "admin", directory=True)
        with mock.patch.object(access, "_users", mock.Mock(side_effect=OSError)):
            access.add(self.store, "guess@x.com", "viewer", directory=True)       # directory not readable: as typed

    def test_removing_someone_who_left_entra(self):
        self.give("admin@x.com", "admin")
        self.role("e@x.com", oid="o1", entra_role="analyst")
        access.remove(self.store, self.store.q("SELECT id FROM people WHERE oid='o1'")[0]["id"])
        self.assertEqual(self.store.q("SELECT * FROM people WHERE oid='o1'"), [])

    def test_the_last_admin_stays(self):
        self.give("a@x.com", "admin")
        self.give("off@x.com", "admin", active=0)
        pid = self.store.q("SELECT id FROM people WHERE email='a@x.com'")[0]["id"]
        for f in (lambda: access.change(self.store, pid, role="viewer"), lambda: access.change(self.store, pid, active=False), lambda: access.remove(self.store, pid)):
            self.assertRaises(access.Refused, f)
        for k in ({}, {"source": "azure", "seen": "2999"}, {"source": "entra", "seen": "2001"}):      # invited only, no longer named, long gone from Entra
            self.give("c@x.com", "admin", **k)
            self.assertRaises(access.Refused, access.change, self.store, pid, role="viewer")
            self.store.x("DELETE FROM people WHERE email='c@x.com'")
        self.give("b@x.com", "admin", seen="2999")
        access.change(self.store, pid, role="viewer")
        self.assertEqual(self.role("a@x.com"), "viewer")

    def test_everyone_else(self):
        self.give("admin@x.com", "admin")
        self.give("off@x.com", None, active=0)
        self.assertIsNone(self.role("n@x.com"))
        self.assertEqual(access.waiting(self.store), 1)
        access.set_default(self.store, "viewer")
        self.assertEqual((self.role("n@x.com"), self.role("off@x.com"), access.waiting(self.store)), ("viewer", None, 0))
        access.set_default(self.store, "none")
        self.assertIsNone(self.role("n@x.com"))

    def test_turning_off_works_on_open_connections(self):
        self.give("admin@x.com", "admin")
        self.give("v@x.com", "viewer")
        p = access.resolve(self.store, {"email": "v@x.com"})
        self.assertTrue(access.still_allowed(self.store, p))
        access.change(self.store, self.store.q("SELECT id FROM people WHERE email='v@x.com'")[0]["id"], active=False)
        self.assertFalse(access.still_allowed(self.store, p))

    def test_a_tenant_full_of_strangers_does_not_fill_the_list(self):
        self.give("admin@x.com", "admin")
        with mock.patch.object(access, "MAX_WAITING", 5):
            for i in range(9):
                self.assertIsNone(self.role(f"p{i}@x.com"))
        self.assertEqual(access.waiting(self.store), 5)

    def test_older_database_gets_the_new_columns(self):
        d = tempfile.mkdtemp()
        s = store.Store(Path(d) / "old.db")
        s.db.executescript(actions.SCHEMA.replace(", who TEXT", "") + app_api.TODO_SCHEMA.replace(", who TEXT", ""))
        actions.Actions(s, None)._record("manual", "k", "p", [], "started")
        app_api.init(s)
        app_api.set_todo(s, "x", "done")
        self.assertEqual(s.q("SELECT who FROM actions"), [{"who": ""}])


class FirstRun(unittest.TestCase):
    def test_the_admin_who_sets_it_up_is_named(self):
        tok = "x." + base64.urlsafe_b64encode(json.dumps({"preferred_username": "Boss@x.com"}).encode()).decode().rstrip("=") + ".y"
        self.assertEqual(bootstrap._signed_in(tok), "boss@x.com")
        self.assertEqual(bootstrap._signed_in(None), "")
        for signin, want in (("entra", "old@x.com,boss@x.com"), ("cloudflareAccess", "old@x.com")):
            sent = []
            res = {"properties": {"configuration": {}, "template": {"containers": [{"env": [{"name": "COCKPIT_ADMINS", "value": "old@x.com"}, {"name": "CLIENT_ID", "value": "unset"}]}]}}}
            with mock.patch.object(bootstrap, "_kv_put", lambda *a: None), mock.patch.object(bootstrap, "_req", lambda *a, **k: (sent.append(a), (200, {}))[1]), \
                    mock.patch.dict(config.ENV, {"COCKPIT_SIGNIN": signin}):
                bootstrap.apply("cid", "sec", "/x", "arm", res, "boss@x.com")
            env = {e["name"]: e["value"] for e in sent[-1][3]["properties"]["template"]["containers"][0]["env"]}
            self.assertEqual(env["COCKPIT_ADMINS"], want)
            self.assertEqual(env["CLIENT_ID"], "cid")

    def test_the_typed_admin_is_looked_up(self):
        seen = []
        with mock.patch.object(bootstrap, "needed", lambda: True), mock.patch.object(bootstrap, "apply", lambda *a, **k: seen.append(k["admin"])):
            for users, want in (({"value": [{"id": "g", "userPrincipalName": "SK1@x.com"}]}, "sk1@x.com"), ({"value": [{"id": "g", "userPrincipalName": "a_b.com#EXT#@x.com"}]}, "g"),
                                ({"value": []}, None), (None, "sara@x.com")):
                seen.clear()
                with mock.patch.object(bootstrap, "_req", lambda m, *a, **k: (200, {"access_token": "t"}) if m == "POST" else (200, users) if users else (403, {})):
                    r = bootstrap.manual("c", "s", "Sara@x.com")
                self.assertEqual(seen, [want] if want else [])
                self.assertTrue(want or "Nobody" in r["error"])

    def test_a_service_token_is_not_a_person(self):
        import time as t
        part = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).decode().rstrip("=")
        for claims, want in (({"common_name": "monitor"}, None), ({"email": "a@x.com"}, "a@x.com")):
            tok = part({"alg": "RS256", "kid": "k"}) + "." + part({"aud": "A", "iss": "https://T.cloudflareaccess.com", "exp": t.time() + 60, **claims}) + ".AA"
            with mock.patch.multiple(cf_access, AUD="A", TEAM="T", _keys=lambda force=False: {"k": (1, 1)}, _rsa_ok=lambda *a: True):
                self.assertEqual(cf_access.verify(tok), want)

    def test_roles_are_the_same_in_the_script(self):
        script = (config.ROOT / "deploy" / "register-app.sh")
        if script.exists():
            for r in bootstrap.APP_ROLES:
                self.assertIn(f'"id": "{r["id"]}", "value": "{r["value"]}"', script.read_text())


if __name__ == "__main__":
    unittest.main()
