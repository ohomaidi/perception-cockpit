"""Triage starts only on alerts the Triage Agent supports."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from cockpit import actions, app_api, config, triage, watchdog
from cockpit.store import Store

A = lambda i, title, src="microsoftDefenderForCloud", det="microsoftDefenderForCloud", **k: {"id": i, "title": title, "serviceSource": src, "detectionSource": det, "status": "new", **k}


class Supported(unittest.TestCase):
    def test_the_list_is_complete_enough(self):
        self.assertGreater(len(triage.NAMES), 100)
        self.assertRegex(triage.LIST["updated"], r"^\d{4}-\d\d-\d\d$")

    def test_microsofts_own_alerts(self):
        for t in ("Password spray", "Suspicious PowerShell command line", "Email reported by user as malware or phish", "Atypical travel", "Atypical travel (Preview)",
                  "Email reported by user as malware or phish involving one user", "Kubernetes CPU optimization detected", "SUSPICIOUS OAUTH APP REGISTRATION"):
            self.assertTrue(triage.supported(A("1", t)), t)

    def test_everything_else(self):
        for a in (A("1", "Suspicious run command extension behavior"), A("1", ""), A("1", None), {}, A("1", "Password spray on the VPN"), A("1", "DB - High - Destructive DDL"),
                  A("1", "Password spray", "microsoftSentinel", "scheduledAlerts"), A("1", "Password spray", "microsoft365Defender", "customDetection")):
            self.assertFalse(triage.supported(a), a)

    def test_reading_the_page(self):
        page = ("x\r\n## Supported alerts\r\n| Alert type | Alert name |\r\n| --- | --- |\r\n| **Identity alerts** | View all identity alerts<br><br>- Password spray<br>- Default third\\_party method (preview) |\r\n"
                "| **Endpoint alerts** | Suspicious PowerShell command line |\r\n\r\n## Before you begin\r\n| **Identity alerts** | Alerts (manage) |\r\n")
        self.assertEqual(triage.parse(page), {"Identity alerts": ["Password spray", "Default third_party method (preview)"], "Endpoint alerts": ["Suspicious PowerShell command line"]})


class Starts(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store = Store(Path(d.name) / "t.db")
        self.prof = {"tz_offset_h": 0, "automation": {"dry_run": False, "watchdog": {"enabled": True, "severities": ["high"], "after_min": 1, "triage": {"enabled": True, "severities": ["low"], "max_alerts_per_incident": 2}}}}
        p = mock.patch.object(config, "load_profile", lambda: json.loads(json.dumps(self.prof)))
        p.start()
        self.addCleanup(p.stop)
        self.store.db.executescript(actions.SCHEMA)
        self.wd = watchdog.Watchdog(self.store)
        self.wd.actions = mock.Mock()
        self.wd.actions.inputs_for = lambda pb, v, **k: [{"values": [v]}]
        self.wd.actions.start.return_value = {"status": "started"}
        self.wd.covered_since(self.prof["automation"]["watchdog"], False)

    def inc(self, *alerts, severity="low"):
        at = datetime.now(timezone.utc) + timedelta(minutes=1)
        return {"id": "7", "severity": severity, "status": "active", "displayName": "x", "createdDateTime": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "lastUpdateDateTime": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "alerts": list(alerts)}

    def started(self, *alerts, **k):
        self.wd.auto_start(self.inc(*alerts, **k), timedelta(minutes=5))
        return [c.args[2][0]["values"][0] for c in self.wd.actions.start.call_args_list]

    def test_only_supported_open_alerts(self):
        self.assertEqual(self.started(A("a", "Own rule"), A("b", "Another rule"), A("c", "Password spray"), A("d", "Password spray", status="resolved"),
                                      A("e", "Password spray", "microsoftSentinel"), A("f", "Atypical travel")), ["c", "f"])      # and the limit of two counts these only

    def test_nothing_supported_starts_nothing(self):
        self.assertEqual(self.started(A("a", "Own rule")), [])

    def test_investigations_do_not_need_the_list(self):
        self.assertEqual(self.started(A("a", "Own rule"), severity="high"), ["7"])

    def test_a_person_is_told_why(self):
        with mock.patch.object(self.wd, "fetch", lambda: [self.inc(A("al1", "Own rule"), A("al2", "Password spray"))]), mock.patch.object(self.wd, "auto_start"):
            self.wd.poll()
        acts = mock.Mock()
        acts.start.return_value = {"status": "started"}
        got = app_api.run(self.store, acts, None, {"task": "triage", "value": "al1"})
        self.assertEqual(got["status"], "refused")
        self.assertIn("does not support this alert (Own rule)", got["detail"])
        self.assertIn("#7", got["detail"])
        for v in ("al2", "never-seen"):
            self.assertEqual(app_api.run(self.store, acts, None, {"task": "triage", "value": v})["status"], "started")


if __name__ == "__main__":
    unittest.main()
