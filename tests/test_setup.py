"""The setup wizard's Connect step: what it says about the approval of the cockpit's permissions."""
import base64
import io
import json
import time
import unittest
from unittest import mock

from cockpit import agents_setup, auth, config, onboard, secret_store, setup_api, ti_lookup
from cockpit.bootstrap import GRAPH_ROLES
from tests.test_access import Base, principal


def token(roles):
    part = lambda o: base64.urlsafe_b64encode(json.dumps(o).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'none'})}.{part({'roles': roles})}.x"


class Consent(unittest.TestCase):
    def setUp(self):
        self.approved, self.asked = [], 0
        agents = {"agents": [{"agent": "triage", "status": "needs_fix", "problems": ["x"], "fixes": []}]}
        for p in (mock.patch.object(auth.urllib.request, "urlopen", self.answer), mock.patch.object(auth, "graph_token", auth._Cached(auth._graph_app)),
                  mock.patch.object(config, "load_profile", lambda: {}), mock.patch.object(onboard, "check", lambda *a: agents),
                  mock.patch.object(onboard, "check_device_access", lambda *a: {}), mock.patch.object(ti_lookup, "check", lambda: "ok"),
                  mock.patch.object(agents_setup, "status", lambda t: []), mock.patch.object(auth, "copilot_token", lambda: "t"),
                  mock.patch.object(secret_store, "get", lambda: None)):
            p.start()
            self.addCleanup(p.stop)

    def answer(self, req, *a, **k):
        if isinstance(req, str):               # the sign-in service: a token holds what is approved right now
            self.asked += 1
            return io.BytesIO(json.dumps({"access_token": token(self.approved), "expires_in": 3599}).encode())
        return io.BytesIO(b"{}")

    def step(self):
        s = setup_api.status(mock.Mock(call=lambda *a: {"value": []}))
        return next(c for c in s["checks"] if c["name"] == "Admin consent"), s

    def test_approval_is_seen_at_once_even_while_an_agent_needs_a_fix(self):
        """Issue 1: approved, and still yellow."""
        check, s = self.step()
        self.assertFalse(check["ok"])
        self.assertEqual(s["consent_missing"], GRAPH_ROLES)
        self.approved = list(GRAPH_ROLES)      # a Global Administrator approves, seconds after the last token
        check, s = self.step()
        self.assertTrue(check["ok"], check)
        self.assertFalse(next(c for c in s["checks"] if c["name"] == "Agent permissions")["ok"])

    def test_it_names_what_is_missing(self):
        self.approved = GRAPH_ROLES[:-1]
        check, s = self.step()
        self.assertEqual((check["ok"], s["consent_missing"]), (False, GRAPH_ROLES[-1:]))
        self.assertIn(GRAPH_ROLES[-1], check["detail"])

    def test_a_token_from_before_the_approval_is_not_kept_for_an_hour(self):
        auth.graph_token.get()
        self.assertLess(auth.graph_token._exp - time.time(), 361)          # renewed 5 minutes before this: within a minute
        self.approved = list(GRAPH_ROLES)
        auth.graph_token.get(force=True)
        self.assertGreater(auth.graph_token._exp - time.time(), 3000)
        n = self.asked
        auth.graph_token.get()
        self.assertEqual(self.asked, n)

    def test_an_unreadable_token_is_no_reason_to_fail(self):
        for t in ("", "abc", "a.b.c", "a.!!!.c"):
            self.assertEqual(auth.missing_permissions(t), [])


class Return(Base):
    """Back from Microsoft's approval page, which adds its answer to the cockpit's address."""

    def setUp(self):
        super().setUp()
        self.give("admin@x.com", "admin")

    def fix(self):
        return json.loads(self.ask("GET", "/api/setup", principal("admin@x.com"))[1])["last_fix"]

    def test_approved(self):
        self.assertEqual(self.ask("GET", "/?tenant=t&admin_consent=True", principal("admin@x.com"))[0], 302)
        self.assertTrue(self.fix()["consent"])

    def test_declined(self):
        for q in ("error=access_denied&error_description=The+admin+said+no.+Trace+ID%3A+1", "admin_consent=True&error=access_denied"):
            self.assertEqual(self.ask("GET", "/?" + q, principal("admin@x.com"))[0], 302)
            f = self.fix()
            self.assertFalse(f["ok"])
            self.assertNotIn("Trace", f["detail"])

    def test_a_cancelled_sign_in_says_so(self):
        self.assertEqual(self.ask("GET", "/?state=s&error=access_denied&error_description=Cancelled", principal("admin@x.com"))[0], 302)
        self.assertEqual(self.fix()["detail"], "Cancelled")

    def test_an_approver_without_a_role_changes_nothing(self):
        code, body = self.ask("GET", "/?admin_consent=True", principal("ga@x.com"))
        self.assertEqual(code, 403)
        self.assertIsNone(self.fix())
