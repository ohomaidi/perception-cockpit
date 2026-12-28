"""Agents start only on incidents from sources they can read (Defender's unified permissions).
Before, incidents from custom Microsoft Sentinel rules ended with 403 again and again."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cockpit import actions, app_api, config, schedule, server, sources, watchdog
from cockpit.store import Store

SEN, MDE, MDC, XDR, DLP = "microsoftSentinel", "microsoftDefenderForEndpoint", "microsoftDefenderForCloud", "microsoft365Defender", "dataLossPrevention"
al = lambda *src: [{"id": f"a{n}", "title": "Something", "serviceSource": s, "status": "new"} for n, s in enumerate(src)]


class Rules(unittest.TestCase):
    def test_sentinel_is_off_until_it_is_chosen(self):
        self.assertEqual(sources.blocked(al(SEN), None), ["Microsoft Sentinel"])
        self.assertEqual(sources.blocked(al(SEN), sources.DEFAULT + ["sentinel"]), [])

    def test_one_readable_alert_is_enough(self):
        self.assertEqual(sources.blocked(al(SEN, MDE), None), [])
        self.assertEqual(sources.blocked(al(SEN, XDR), None), [])

    def test_defender_products_and_unknown_ones_work(self):
        for s in (MDE, MDC, XDR, "microsoftDefenderForOffice365", "microsoftDefenderForIdentity", "azureAdIdentityProtection", "microsoftDefenderForCloudApps", "microsoftSecurityForAI", "somethingNew", None):
            self.assertEqual(sources.blocked(al(s), None), [], s)
        self.assertEqual(sources.blocked([], None), [])

    def test_sources_with_permissions_of_their_own_never_do(self):
        self.assertEqual(sources.blocked(al(DLP, SEN), sources.KEYS), [])          # the Sentinel alert is readable
        self.assertEqual(sources.blocked(al(DLP), sources.KEYS), ["Data loss prevention"])

    def test_the_schedule_keeps_the_choice(self):
        plan = schedule.finish(schedule.suggest({}, schedule.STANDARD), schedule.STANDARD)
        e = next(e for e in plan["playbooks"] if e["unique"] == "investigate-incident")
        self.assertEqual(e["rules"]["sources"], sources.DEFAULT)
        self.assertEqual([k for k, _ in e["source_names"]], sources.KEYS)
        for given, want in ((["sentinel", "endpoint", "nonsense"], ["endpoint", "sentinel"]), ([], [])):
            plan = schedule.update(plan, {"playbooks": {"investigate-incident": {"enabled": True, "rules": {**e["rules"], "sources": given}}}})
            self.assertEqual(schedule.watchdog_rules(plan)["sources"], want)
        self.assertNotIn("source_names", next(x for x in schedule.strip(plan)["playbooks"] if x["unique"] == "investigate-incident"))


class Starts(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = Store(Path(d.name) / "t.db")
        self.store.db.executescript(actions.SCHEMA)
        self.store.db.executescript(app_api.TODO_SCHEMA)
        self.watch = {"enabled": True, "severities": ["high"], "after_min": 1, "crown_jewels": ["dc01"]}
        p = mock.patch.object(config, "load_profile", lambda: json.loads(json.dumps({"tz_offset_h": 0, "automation": {"dry_run": False, "watchdog": self.watch}})))
        p.start()
        self.addCleanup(p.stop)
        self.wd = watchdog.Watchdog(self.store)
        self.wd.actions = mock.Mock()
        self.wd.actions.start.return_value = {"status": "started"}
        self.at = datetime.now(timezone.utc)

    def started(self, alerts, title="x", minutes=1):
        self.wd.covered_since(self.watch, False)
        self.wd.actions.start.reset_mock()
        t = (self.at + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.wd.auto_start({"id": "7", "severity": "high", "displayName": title, "createdDateTime": t, "alerts": alerts}, timedelta(minutes=5))
        return self.wd.actions.start.called

    def test_a_cockpit_from_before_the_choice(self):
        self.assertFalse(self.started(al(SEN)))
        self.assertFalse(self.started(al(SEN), title="dc01"))              # not even a crown jewel: it could only fail
        self.assertTrue(self.started(al(MDE)))
        self.assertTrue(self.started(al(SEN, MDE)))

    def test_an_update_leaves_no_incident_out(self):
        self.store.meta("wd_covers", json.dumps({"dry": False, "inv": {"high": "2026-01-01T00:00:00Z", "jewel": "2026-01-01T00:00:00Z"}}))
        self.assertTrue(self.started(al(MDE), minutes=-10))

    def test_selecting_sentinel_covers_new_incidents_only(self):
        self.store.meta("wd_covers", json.dumps({"dry": False, "inv": {"high": "2026-01-01T00:00:00Z"}, "src": {k: "2026-01-01T00:00:00Z" for k in sources.DEFAULT}}))
        self.watch["sources"] = sources.KEYS
        self.assertFalse(self.started(al(SEN), minutes=-30))
        self.assertTrue(self.started(al(SEN), minutes=5))
        self.assertTrue(self.started(al(MDE), minutes=-30))

    def test_the_screens_say_why(self):
        t = (self.at - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        inc = lambda i, a: {"id": i, "severity": "high", "status": "active", "displayName": "x", "createdDateTime": t, "lastUpdateDateTime": t, "alerts": a}
        with mock.patch.object(self.wd, "fetch", lambda: [inc("1", al(SEN)), inc("2", al(MDE))]):
            self.wd.poll()
        st = {i["id"]: i for i in server.state(self.store, mock.Mock(status={}), mock.Mock(status={}))["incidents"]}
        self.assertEqual((st["1"]["agent"]["label"], st["1"]["agent"]["k"], st["2"]["agent"]["label"]), ("Not covered: Microsoft Sentinel", "none", "No agent yet"))
        self.assertIn("start one by hand", st["1"]["agent"]["why"])
        self.assertNotIn("raw", st["1"])
        card = next(c for c in app_api.today(self.store, mock.Mock(call=lambda *a, **k: {"value": []}))["needs"] if c["kind"] == "uncovered")
        self.assertIn("1 of them comes only from Microsoft Sentinel", card["text"])
        self.assertNotIn("raw", card["incidents"][0])


if __name__ == "__main__":
    unittest.main()
