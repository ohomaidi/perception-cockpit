"""An agent that is set up but has no role in Defender: found, fixed, and held back until then.
Before, the wizard had created the agents without their Defender roles and showed green; every investigation ended with 403."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cockpit import actions, agents_setup, auth, config, normalize, onboard, schedule, schedule_api, setup_api
from cockpit.store import Store

NAMES = {"investigation": "Attack Investigation Agent", "threat_intel": "Threat Intelligence Agent", "detection": "Detection Authoring Agent",
         "posture": "Posture Prioritization Agent", "triage": "Triage Agent"}
PLAYBOOKS = [{"id": "p1", "uniqueName": "investigate-incident", "displayName": "Investigate attack", "setupStatus": "ready", "agents": [{"name": "Main Agent"}, {"name": "Investigation"}]},
             {"id": "p2", "uniqueName": "prioritize-posture", "displayName": "Plan for posture remediation", "setupStatus": "ready", "agents": [{"name": "Main Agent"}, {"name": "Posture Prioritization"}]}]


class Defender:
    """Roles and assignments, the way Graph keeps them."""
    def __init__(self, with_role):
        self.defs, self.assigns, self.refuse = [], [], ()
        for k in with_role:
            self.defs.append({"id": "r-" + k, "displayName": NAMES[k], "rolePermissions": [{"allowedResourceActions": onboard.REQ[k]["role"] + sorted(onboard._deps_closure(onboard.REQ[k]["role"]))}]})
            self.assigns.append({"id": "a-" + k, "roleDefinitionId": "r-" + k, "principalIds": ["u-" + k], "appScopeIds": ["/"]})

    def call(self, token, method, path, body=None):
        if method == "GET" and "roleDefinitions" in path:
            return {"value": self.defs}
        if method == "GET" and "roleAssignments" in path:
            return {"value": self.assigns}
        if path.startswith("/directoryObjects"):
            return {"value": [{"id": i, "@odata.type": "#microsoft.graph.agentUser", "displayName": NAMES[i[2:]]} for i in body["ids"] if i[2:] in NAMES]}
        if method == "POST" and path.endswith("/roleDefinitions"):
            if body["displayName"] in self.refuse:
                raise RuntimeError("HTTP 403 not allowed")
            self.defs.append({"id": f"new{len(self.defs)}", **body})
            return self.defs[-1]
        if method == "POST" and path.endswith("/roleAssignments"):
            self.assigns.append({"id": f"n{len(self.assigns)}", **body})
            return self.assigns[-1]
        if path.startswith("/groups?"):
            return {"value": []}
        raise AssertionError(f"{method} {path}")


class Base(unittest.TestCase):
    WITH_ROLE = ("triage", "threat_intel", "detection", "posture")

    def setUp(self):
        self.d = Defender(self.WITH_ROLE)
        there = [{"name": n, "set_up": True, "identity": "u-" + k} for k, n in NAMES.items()] + [{"name": "Recon Agent", "set_up": True, "identity": "u-recon"}, {"name": "Main Agent", "set_up": True, "identity": "u-main"}]
        schedule_api._CONTRACTS.update(t=0, v=None)
        self.addCleanup(schedule_api._CONTRACTS.update, t=0, v=None)
        for p in (mock.patch.object(onboard, "_call", self.d.call), mock.patch.object(agents_setup, "status", lambda t: there), mock.patch.object(auth, "copilot_token", lambda: "t"),
                  mock.patch.object(auth.graph_token, "get", lambda *a, **k: "t")):
            p.start()
            self.addCleanup(p.stop)
        self.mcp = mock.Mock(call=lambda name, *a, **k: {"list_playbooks": {"value": json.loads(json.dumps(PLAYBOOKS))}, "list_sessions": {"value": []}, "start_session": {"id": "s-new"}}[name])

    def row(self, key):
        return next(r for r in onboard.check()["agents"] if r["agent"] == key)


class Role(Base):
    def test_an_agent_without_a_role_is_found(self):
        r = self.row("investigation")
        self.assertEqual(r["status"], "no_role")
        self.assertIn("403", r["problems"][0])
        self.assertEqual(onboard.without_role(), {"investigation"})
        self.assertEqual(self.row("posture")["status"], "ok")

    def test_agents_that_need_no_role_are_left_alone(self):
        self.assertEqual(self.row("recon")["status"], "not_set_up")

    def test_a_role_of_the_identity_from_before_a_rebuild_does_not_count(self):
        self.d.assigns.append({"id": "old", "roleDefinitionId": "r-posture", "principalIds": ["gone"], "appScopeIds": ["/"]})
        self.assertEqual(self.row("investigation")["status"], "no_role")

    def test_setup_is_red_and_names_the_agent(self):
        s = setup_api.status(self.mcp)
        c = next(c for c in s["checks"] if c["name"] == "Agent permissions")
        self.assertEqual((c["ok"], "investigation" in c["detail"]), (False, True))

    def sign_in(self):
        setup_api.PENDING["s"] = {"verifier": "v", "redirect": "http://localhost/", "purpose": "fix", "t": 0}
        import io
        with mock.patch.object(setup_api.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b'{"access_token":"admin"}')):
            return setup_api.callback({"state": "s", "code": "c"})

    def test_sign_in_and_fix_gives_the_role(self):
        got = self.sign_in()
        self.assertTrue(got["ok"], got)
        self.assertIn("Attack Investigation Agent: role assigned in Defender", got["fixed"])
        role, a = self.d.defs[-1], self.d.assigns[-1]
        self.assertEqual((role["displayName"], a["principalIds"], a["appScopeIds"]), ("Attack Investigation Agent", ["u-investigation"], ["/"]))
        self.assertTrue({"microsoft.xdr/secops/securitydata/basics/read", "microsoft.xdr/secops/securitydata/copilot/read", "microsoft.xdr/secops/rawdata/emailwithalertcontent/read"}
                        <= set(role["rolePermissions"][0]["allowedResourceActions"]))
        self.assertEqual((self.row("investigation")["status"], onboard.without_role()), ("ok", set()))
        n = len(self.d.assigns)
        self.sign_in()                                                       # a second click changes nothing
        self.assertEqual(len(self.d.assigns), n)

    def test_a_role_that_is_already_there_is_used(self):
        self.d.defs.append({"id": "made-before", "displayName": NAMES["investigation"], "rolePermissions": [{"allowedResourceActions": ["microsoft.xdr/secops/*/*/read"]}]})
        n = len(self.d.defs)
        self.sign_in()
        self.assertEqual((len(self.d.defs), self.d.assigns[-1]["roleDefinitionId"]), (n, "made-before"))

    def test_a_refusal_says_what_to_do_and_does_not_stop_the_others(self):
        self.d.assigns = [a for a in self.d.assigns if a["id"] != "a-posture"]
        self.d.defs = [x for x in self.d.defs if x["id"] != "r-posture"]
        self.d.refuse = (NAMES["investigation"],)
        got = self.sign_in()
        self.assertFalse(got["ok"])
        self.assertIn("Edit agent", got["detail"])
        self.assertIn("Posture Prioritization Agent: role assigned", got["detail"])
        self.assertEqual(onboard.without_role(), {"investigation"})


class HeldBack(Base):
    def setUp(self):
        super().setUp()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = Store(Path(d.name) / "t.db")
        prof = {"onboarded": True, "tz_offset_h": 0, "automation": {"dry_run": False, "daily_cap": 20, "watchdog": {"enabled": True}, "scheduler": {"enabled": True}}}
        for p in (mock.patch.object(config, "load_profile", lambda: json.loads(json.dumps(prof))), mock.patch.object(actions.Actions, "_keep")):
            p.start()
            self.addCleanup(p.stop)
        self.a = actions.Actions(self.store, self.mcp)

    def start(self, source="watchdog", key="i1", playbook="Investigate attack"):
        return self.a.start(source, playbook, [], key)

    def ended(self, *health, hours=1, playbook="Investigate attack"):
        for i, h in enumerate(health):
            t = (datetime.now(timezone.utc) - timedelta(hours=hours, minutes=-i)).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.store.x("INSERT OR REPLACE INTO sessions(id,playbook,status,created_at,updated_at,finalized,health) VALUES(?,?,?,?,?,1,?)", (f"s{hours}-{i}", playbook, "succeeded", t, t, h))

    def test_nothing_starts_by_itself_while_the_agent_has_no_role(self):
        schedule_api.contracts(self.mcp)
        got = self.start()
        self.assertEqual(got["status"], "refused")
        self.assertIn("Attack Investigation Agent has no role in Defender", got["detail"])
        self.assertEqual(self.start(playbook="Plan for posture remediation", key="p")["status"], "started")
        self.assertEqual(self.start("manual")["status"], "started")          # a person may still try

    def test_it_starts_once_the_role_is_there(self):
        schedule_api.contracts(self.mcp)
        self.start()
        self.d.assigns.append({"id": "x", "roleDefinitionId": "r-posture", "principalIds": ["u-investigation"], "appScopeIds": ["/"]})
        schedule_api.look_again()
        schedule_api.contracts(self.mcp)
        self.assertEqual(self.start()["status"], "started")

    def test_the_schedule_says_so(self):
        plan = schedule.suggest({}, schedule_api.contracts(self.mcp))
        e = next(e for e in plan["playbooks"] if e["unique"] == "investigate-incident")
        self.assertEqual(e["status"], "needs_setup")
        self.assertIn("Attack Investigation Agent has no role in Defender", e["status_text"])

    def test_not_allowed_to_look_holds_nothing_back(self):
        with mock.patch.object(onboard, "check", side_effect=RuntimeError("403")):
            schedule_api.contracts(self.mcp)
        self.assertEqual(self.start()["status"], "started")

    def test_three_failures_in_a_row_pause_the_playbook(self):
        self.ended("failed", "failed_inside")
        self.assertEqual(self.start(key="a")["status"], "started")
        self.ended("failed", "failed_inside", "failed")
        got = self.start(key="b")
        self.assertEqual(got["status"], "refused")
        self.assertIn("last three runs failed", got["detail"])
        self.assertEqual(self.start("manual", key="c")["status"], "started")
        self.assertEqual(self.start(key="d", playbook="Plan for posture remediation")["status"], "started")

    def test_one_success_ends_the_pause_and_so_do_six_hours(self):
        self.ended("failed", "failed", "failed", "clean")
        self.assertEqual(self.start(key="a")["status"], "started")
        self.store.x("DELETE FROM sessions")
        self.ended("failed", "failed", "failed", hours=7)
        self.assertEqual(self.start(key="b")["status"], "started")

    def test_a_refused_incident_is_a_failure_though_perception_says_succeeded(self):
        """Seen on a Sentinel workspace that was connected to Defender but not active in unified RBAC."""
        msg = lambda t, c: normalize.message_events("s", "r", "investigation", "blue", {"messageId": c[:9], "timestamp": "2026-12-28T09:15:36Z", "type": t, "content": c})
        ev = (msg("toolOutput", '[Tool Error] investigation-sentinel-triage-get_incident: MCP server: {"ok":false,"error":"#### The agent couldn\'t access this incident or alert"}')
              + msg("agentMessage", "### The agent couldn\u2019t access incident 7") + msg("agentMessage", "Agent failed: The agent stopped due to an unexpected error."))
        self.assertEqual(len(ev), 3)
        for e in ev[:2]:
            self.assertEqual(normalize.health({"status": "succeeded"}, [e], "No findings to summarize yet", ["No findings to summarize yet"]), "failed_inside")
        self.assertEqual(normalize.health({"status": "succeeded"}, ev[2:], "", []), "issues")
        self.assertNotEqual(normalize.health({"status": "succeeded"}, ev[:1], "Fine.", ["# Investigation Report\n" + "x" * 600]), "failed_inside")

    def test_perceptions_own_words_count_as_a_failure(self):
        s = "The investigation could not proceed because Microsoft Sentinel denied access to incident 1; no investigation was performed."
        self.assertEqual(normalize.health({"status": "succeeded"}, [], s, []), "failed_inside")
        s = "The investigation was blocked by 403 Forbidden; incident 1 was not investigated or classified."
        self.assertEqual(normalize.health({"status": "succeeded"}, [], s, []), "failed_inside")
        self.assertEqual(normalize.health({"status": "succeeded"}, [], "The investigation shows the sign-in was blocked by Conditional Access.", []), "issues")
        self.assertEqual(normalize.health({"status": "succeeded"}, [], "The investigation found a phishing email.", []), "clean")


if __name__ == "__main__":
    unittest.main()
