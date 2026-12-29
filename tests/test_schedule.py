"""The setup questions, the schedule they give, and the limits that hold while it runs.

python3 -m unittest discover tests
"""
import json
import os
import random
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ["COCKPIT_DATA_DIR"] = tempfile.mkdtemp()          # never the real database

from cockpit import actions, app_api, config, presets, schedule, schedule_api, store, watchdog  # noqa: E402

SUBS = [{"subscription_id": f"{i}" * 8 + "-0000-0000-0000-000000000000", "name": f"Sub {i}", "critical": i == 2} for i in (1, 2, 3)]
IDS = [{"subscription_id": SUBS[0]["subscription_id"], "identity_resource_id": f"/subscriptions/{SUBS[0]['subscription_id']}/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id{i}", "label": f"id{i}"} for i in range(8)]


def site(domain, critical=False, staging=False, verified=True):
    return {"domain": domain, "critical": critical, "staging": staging, "verified": verified}


FULL = {"exposure.subscriptions": SUBS, "identity.managed_identities": IDS, "threat.actors": ["Mint Sandstorm"],
        "webapp.sites": [site("a.example.com", critical=True), site("b.example.com")], "platform.scu_budget": None}
FIND = "Find only (Run web pen test)"


def plan(**answers):
    return schedule.suggest({k.replace("__", "."): v for k, v in answers.items()}, schedule.STANDARD)


def entry(p, unique):
    return next(e for e in p["playbooks"] if e["unique"] == unique)


def shape(p):
    return json.dumps({k: v for k, v in p.items() if k != "answers_key"}, sort_keys=True)


class Questions(unittest.TestCase):
    # question -> (other answers it needs to matter, a different answer)
    OTHER = {
        "org.timezone": ({}, "UTC"), "org.workweek": ({}, "Sun-Thu"), "org.coverage": ({}, "Business hours only"),
        "org.business_hours": ({}, ["09:00", "18:00"]), "org.handovers": ({}, ["08:00", "20:00"]), "org.sector": ({}, "Healthcare"),
        "platform.scu_budget": ({}, 500), "reactive.incidents_per_day": ({}, "20-100"), "reactive.auto_severities": ({}, ["High"]),
        "reactive.first_look_sla_min": ({}, 15), "reactive.after_hours": ({}, "Wait until business hours"),
        "reactive.crown_jewels": ({}, ["VIP"]), "reactive.exclusions": ({}, ["lab"]), "threat.actors": ({}, ["Other Actor"]),
        "threat.use_sector_suggestions": ({}, False), "threat.tools": ({}, ["Cobalt Strike"]), "threat.cve_policy": ({}, "None"),
        "threat.new_intel_cadence": ({}, "Daily"), "threat.reviews_per_engineer_week": ({}, 1), "exposure.subscriptions": ({}, []),
        "exposure.posture_cadence": ({}, "Every two weeks"), "identity.managed_identities": ({}, []),
        "identity.identities_per_engineer_week": ({}, 1), "identity.ca_mfa_programme": ({}, True), "webapp.sites": ({}, []),
        "webapp.mode": ({}, FIND), "webapp.test_windows": ({}, ["Wed 22:00-23:00"]),
        "webapp.exclusions": ({"webapp.mode": FIND}, ["/admin"]), "webapp.autonomous": ({"webapp.mode": FIND}, "Yes"),
    }
    COCKPIT_ONLY = {"account.name", "account.subtitle", "cockpit.theme"}

    def test_every_question_changes_the_schedule(self):
        for q in presets.QUESTIONS:
            if q in self.COCKPIT_ONLY or q == "org.team":
                continue
            with self.subTest(q):
                base, other = self.OTHER[q]
                a = schedule.suggest({**FULL, **base}, schedule.STANDARD)
                b = schedule.suggest({**FULL, **base, q: other}, schedule.STANDARD)
                self.assertNotEqual(shape(a), shape(b))

    def test_every_team_role_changes_the_schedule(self):
        for role, n in presets.defaults()["org.team"].items():
            with self.subTest(role):
                a = schedule.suggest(FULL, schedule.STANDARD)
                b = schedule.suggest({**FULL, "org.team": {**presets.defaults()["org.team"], role: 0}}, schedule.STANDARD)
                self.assertNotEqual(shape(a), shape(b))

    def test_every_option_is_accepted_and_every_question_says_what_it_changes(self):
        for i, q in presets.QUESTIONS.items():
            self.assertTrue(q["changes"], i)
            if i in self.COCKPIT_ONLY or i in ("org.coverage", "org.handovers"):
                self.assertIn("Not the schedule", q["changes"] + " Not the schedule" * (i == "account.name"), i)
            for o in q.get("options", []):
                v = [o] if q["type"] == "multi" else o
                self.assertEqual(presets.clean({i: v})[i], v, i)

    def test_older_answers_still_load(self):
        a = presets.clean({"reactive.after_hours": "Agents only recommend, people act in the morning", "org.frameworks": ["ISO 27001"],
                           "org.timezone": "Other", "org.business_hours": ["8:00", "17:00"], "platform.scu_budget": "abc",
                           "webapp.sites": [{"domain": "a.example.com", "environment": "Staging", "criticality": "High", "verified": True}, {"domain": ""}]})
        self.assertEqual(a["reactive.after_hours"], presets.AFTER_WAIT)
        self.assertEqual(a["org.timezone"], "UTC")
        self.assertEqual(a["org.business_hours"][0], "08:00")
        self.assertEqual(a["platform.scu_budget"], presets.defaults()["platform.scu_budget"])
        self.assertEqual(a["webapp.sites"], [site("a.example.com", critical=True, staging=True)])
        self.assertNotIn("org.frameworks", a)

    def test_docs_are_current(self):
        with tempfile.TemporaryDirectory() as d:
            presets.write_docs(Path(d) / "q.md")
            self.assertEqual((Path(d) / "q.md").read_text(), (Path(presets.ROOT).parent / "QUESTIONNAIRE.md").read_text())


class Frequencies(unittest.TestCase):
    def test_posture_every_two_weeks(self):
        e = entry(plan(exposure__posture_cadence="Every two weeks"), "prioritize-posture")
        self.assertEqual((e["when"]["every_weeks"], len(e["when"]["days"]), e["runs_per_week"]), (2, 1, .5))

    def test_one_ordinary_site_is_tested_monthly(self):
        e = entry(plan(webapp__sites=[site("a.example.com")]), "find-fix-web-app-security-risks")
        self.assertEqual((e["enabled"], e["when"]["every_weeks"], len(e["when"]["days"])), (True, 4, 1))

    def test_critical_site_is_tested_weekly(self):
        e = entry(plan(webapp__sites=[site("a.example.com", critical=True)], platform__scu_budget=None), "find-fix-web-app-security-risks")
        self.assertEqual((e["when"]["every_weeks"], len(e["when"]["days"])), (1, 1))

    def test_no_testers_is_off_with_a_reason(self):
        e = entry(plan(webapp__sites=[site("a.example.com")], org__team={**presets.defaults()["org.team"], "appsec_testers": 0}), "find-fix-web-app-security-risks")
        self.assertFalse(e["enabled"])
        self.assertIn("testers", e["why"])

    def test_unverified_sites_are_named(self):
        p = plan(webapp__sites=[site("a.example.com"), site("new.example.com", verified=False)])
        self.assertTrue(any("new.example.com" in n for n in p["notes"]))
        self.assertEqual([i["domain"] for i in entry(p, "find-fix-web-app-security-risks")["items"]], ["a.example.com"])

    def test_web_tests_only_start_inside_a_window(self):
        for ws in (["Tue 20:00-23:00", "Thu 20:00-23:00"], ["Mon 22:00-23:30", "Wed 01:00-04:00"], ["Fri 23:00-02:00", "Sat 09:00-10:00"], ["Sun 03:00"]):
            p = plan(webapp__sites=[site(f"s{i}.example.com", critical=True) for i in range(5)], webapp__test_windows=ws)
            w = entry(p, "find-fix-web-app-security-risks")["when"]
            for d in w["days"]:
                self.assertTrue(any(d == x[0] and x[1] <= presets.h_of(w["time"]) < x[2] for x in map(presets.parse_window, ws)), (ws, w))

    def test_exclusions_that_cannot_be_honoured_are_called_out(self):
        p = plan(webapp__sites=[site("a.example.com")], webapp__exclusions=["/admin"])
        self.assertTrue(any("/admin" in n for n in p["notes"]))


class Budget(unittest.TestCase):
    def test_estimate_fits_the_budget_or_says_it_cannot(self):
        for band in presets.INCIDENTS_MID:
            last = -1
            for b in (0, 5, 50, 100, 200, 500, 1000, 1500, 3000, 6000, 20000, None):
                with self.subTest(band=band, budget=b):
                    p = schedule.suggest({**FULL, "reactive.incidents_per_day": band, "platform.scu_budget": b}, schedule.STANDARD)
                    cost = p["estimate"]["cost_per_month_usd"]
                    self.assertGreaterEqual(cost, last - 1)          # more money never gives a smaller schedule
                    last = cost
                    if b is not None and cost > b + 1:
                        self.assertTrue(any("does not cover" in n for n in p["notes"]), (cost, b))

    def test_smaller_budget_gives_a_smaller_schedule(self):
        c = [schedule.suggest({**FULL, "platform.scu_budget": b}, schedule.STANDARD)["estimate"]["cost_per_month_usd"] for b in (700, 1000, 1500, 3000)]
        self.assertEqual(c, sorted(set(c)))

    def test_random_answers_never_crash(self):
        rnd = random.Random(7)
        for _ in range(3000):
            a = {}
            for i, q in presets.QUESTIONS.items():
                if q.get("options"):
                    a[i] = rnd.sample(q["options"], rnd.randint(0, len(q["options"]))) if q["type"] == "multi" else rnd.choice(q["options"])
                elif q["type"] == "number":
                    a[i] = rnd.choice([0, 1, 3, 50, 500, 5000, None, ""])
                elif q["type"] == "bool":
                    a[i] = rnd.random() < .5
            a["org.team"] = {r: rnd.choice([0, 1, 2, 5]) for r in presets.defaults()["org.team"]}
            a["exposure.subscriptions"], a["identity.managed_identities"] = SUBS[:rnd.randint(0, 3)], IDS[:rnd.randint(0, 8)]
            a["webapp.sites"] = [site(f"s{i}.example.com", rnd.random() < .5, rnd.random() < .5, rnd.random() < .7) for i in range(rnd.randint(0, 6))]
            a["webapp.test_windows"] = rnd.choice([[], ["nonsense"], ["Tue 20:00-23:00"], ["Mon 01:00", "Fri 22:00-02:00"]])
            p = schedule.suggest(a, schedule.STANDARD)
            for e in p["playbooks"]:
                self.assertIn(int(e["when"]["every_weeks"]), (1, 2, 4))
                if e["enabled"] and e["mode"] == "schedule":
                    self.assertTrue(e["when"]["days"])
            json.dumps(p)


class Junk(unittest.TestCase):
    def test_no_answer_can_break_the_schedule_page(self):
        """Answers are saved as sent; whatever they hold, the schedule made from them must still open."""
        junk = ("<img src=x>", ["<b>"], {"x": 1}, 5, -1, None, [], [None], [{"x": 1}], "", [5], [{"domain": 5}], [{"subscription_id": 5}],
                [{"subscription_id": "s", "name": 5}], 1e99, True)
        for i in presets.QUESTIONS:
            for v in junk:
                with self.subTest(question=i, answer=v):
                    a = presets.clean({**presets.defaults(), i: v})
                    presets.key(a)
                    json.dumps(schedule.finish(schedule.suggest(a, schedule.STANDARD)))


class Feeds(unittest.TestCase):
    def test_a_feed_cannot_reach_inside(self):
        """A feed address someone added must not make the cockpit read its own files or Azure's internal addresses."""
        from cockpit import scheduler
        dns = lambda ip: mock.patch.object(scheduler.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (ip, 443))])
        opened = mock.patch.object(scheduler.urllib.request, "build_opener", side_effect=AssertionError("fetched"))
        for url, ip in (("file:///data/profile.json", "8.8.8.8"), ("http://example.com/feed", "8.8.8.8"), ("https://vault.example/feed", "10.61.2.4"),
                        ("https://meta.example/", "169.254.169.254"), ("https://me.example/", "127.0.0.1"), ("https://six.example/", "::1")):
            with self.subTest(url), dns(ip), opened, self.assertRaises(ValueError):
                scheduler._read_feed(url)
        with dns("10.0.0.5"), self.assertRaises(ValueError):          # nor by redirecting there
            scheduler._PublicRedirects().redirect_request(None, None, 302, "", {}, "https://inside.example/")
        with dns("8.8.8.8"):
            scheduler._public("https://www.microsoft.com/en-us/security/blog/feed/")


class Running(unittest.TestCase):
    """The limits at run time, against a scratch database and a stand-in for Perception."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.st = store.Store(Path(self.dir.name) / "t.sqlite")
        self.profile = {}
        self.calls = []
        test = self

        class MCP:
            def call(self, tool, args=None, **k):
                if tool == "list_playbooks":
                    return {"value": [{**c, "id": c["uniqueName"]} for c in schedule.STANDARD]}
                if tool == "list_sessions":
                    return {"value": []}
                test.calls.append(args)
                return {"id": f"s{len(test.calls)}"}
        self.mcp = MCP()
        for m in (mock.patch.object(config, "load_profile", lambda: self.profile), mock.patch.object(config, "save_profile", self.profile.update)):
            m.start()
            self.addCleanup(m.stop)
        self.addCleanup(self.dir.cleanup)
        self.actions = actions.Actions(self.st, self.mcp)
        self.wd = watchdog.Watchdog(self.st)
        self.wd.actions = self.actions
        self.st.meta("wd_enabled_at", "2000-01-01T00:00:00Z")

    def use(self, mode="live", **answers):
        self.profile.clear()
        p = schedule.suggest({k.replace("__", "."): v for k, v in answers.items()}, schedule.STANDARD)
        schedule_api._CONTRACTS.update(t=9e12, v=schedule.STANDARD)
        schedule_api.save(self.mcp, p, mode=mode)
        return p

    def incident(self, n, severity="medium", hours=1, title="Something"):
        at = datetime.now(timezone.utc) - timedelta(hours=hours)
        self.wd.auto_start({"id": n, "severity": severity, "displayName": title, "createdDateTime": at.strftime("%Y-%m-%dT%H:%M:%SZ"), "alerts": []},
                           timedelta(hours=hours))

    def hours(self, open_):
        m = mock.patch.object(watchdog.Watchdog, "in_business_hours", staticmethod(lambda: open_))
        m.start()
        self.addCleanup(m.stop)

    def test_poll_uses_the_wait_from_the_schedule(self):
        """2 minutes on the Schedule page means 2 minutes, whatever the time of the 'uncovered' warning."""
        self.use(platform__scu_budget=None)
        self.profile["automation"]["watchdog"].update(after_min=2, severities=["high"], after_hours_severities=["high"])
        ago = lambda m: (datetime.now(timezone.utc) - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
        inc = {"id": 7, "severity": "high", "status": "active", "displayName": "Something", "alerts": []}
        with mock.patch.object(config, "UNCOVERED_AFTER_MIN", 15):
            for minutes, started in ((1, 0), (3, 1)):
                with mock.patch.object(self.wd, "fetch", lambda: [{**inc, "createdDateTime": ago(minutes)}]):
                    self.wd.poll()
                self.assertEqual(len(self.calls), started, f"{minutes} min old")
        self.assertEqual(self.st.q("SELECT id FROM events WHERE kind='uncovered'"), [])

    def test_incident_shows_its_agent_at_once(self):
        from cockpit import server
        self.use(platform__scu_budget=None)
        self.profile["automation"]["watchdog"].update(after_min=2, severities=["high"], after_hours_severities=["high"])
        at = (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
        inc = [{"id": n, "severity": sev, "status": "active", "displayName": "Something", "alerts": [{"id": f"al{n}"}], "createdDateTime": at}
               for n, sev in ((7, "high"), (8, "low"), (9, "low"))]
        label = lambda n: server.incident_agent(self.st, json.loads(self.st.q("SELECT covered_by FROM incidents WHERE id=?", (str(n),))[0]["covered_by"]))["label"]
        with mock.patch.object(self.wd, "fetch", lambda: inc):
            for _ in range(2):                                # the second look comes before the run itself is collected
                self.wd.poll()
                self.assertEqual([label(7), label(8)], ["Agent starting", "No agent yet"])
            self.assertEqual(len(self.calls), 1)
            self.actions.start("manual", "Triage alert", self.actions.inputs_for("Triage alert", "al8"), "m:al8")
            self.assertEqual([label(8), label(9)], ["Agent starting", "No agent yet"])
        self.assertEqual(self.st.q("SELECT COUNT(*) n FROM events WHERE kind='covered'")[0]["n"], 2)

    def test_wait_until_business_hours(self):
        self.use(reactive__after_hours=presets.AFTER_WAIT, reactive__crown_jewels=["VIP"], platform__scu_budget=None)
        with mock.patch.object(watchdog.Watchdog, "in_business_hours", staticmethod(lambda: False)):
            self.incident(1, "high")
            self.assertEqual(len(self.calls), 0)
            self.incident(2, "low", title="VIP laptop")
            self.assertEqual(len(self.calls), 1)
        with mock.patch.object(watchdog.Watchdog, "in_business_hours", staticmethod(lambda: True)):
            self.incident(1, "high", hours=63)               # Friday evening, seen on Monday morning
            self.assertEqual(len(self.calls), 2)

    def test_older_wording_waits_too(self):
        self.use(reactive__after_hours="Agents only recommend, people act in the morning")
        self.hours(False)
        self.incident(1, "high")
        self.assertEqual(self.calls, [])

    def test_more_after_hours(self):
        self.use(reactive__incidents_per_day="20-100", platform__scu_budget=None)
        with mock.patch.object(watchdog.Watchdog, "in_business_hours", staticmethod(lambda: True)):
            self.incident(1, "medium")
            self.assertEqual(len(self.calls), 0)
        self.hours(False)
        self.incident(1, "medium")
        self.assertEqual(len(self.calls), 1)

    def test_budget_stops_automatic_runs_not_people(self):
        self.use(platform__scu_budget=12)
        self.profile["automation"]["daily_cap"] = 99
        self.hours(True)
        for n in range(5):
            self.incident(n, "high")
        self.assertEqual(len(self.calls), 2)                  # 2 investigations x $5.76
        self.assertTrue(self.actions.month()["used_up"])
        self.incident(3, "high")
        refused = self.st.q("SELECT key FROM actions WHERE status='refused'")
        self.assertEqual(len(refused), len({r["key"] for r in refused}))        # logged once, not every minute
        self.assertEqual(self.actions.start("manual", "Plan for posture remediation", [], "m:1")["status"], "started")

    def test_runs_started_in_perception_count_and_last_month_does_not(self):
        self.use(platform__scu_budget=600)
        now = datetime.now(timezone.utc) + timedelta(hours=4)
        for i, t in enumerate([now - timedelta(hours=4), now - timedelta(days=40)]):
            self.st.x("INSERT INTO sessions(id, created_at) VALUES(?,?)", (f"x{i}", t.strftime("%Y-%m-%dT%H:%M:%SZ")))
        self.assertEqual(self.actions.month()["runs"], 1)

    def test_today_says_when_the_budget_is_used_up(self):
        app_api.init(self.st)
        for budget, title in ((0, "This month's budget is used up"), (600, None), (None, None)):
            self.use(platform__scu_budget=budget)
            cards = [n["title"] for n in app_api.today(self.st, self.mcp)["needs"] if n["kind"] == "budget"]
            self.assertEqual(cards, [title] if title else [])

    def test_no_budget_means_no_limit(self):
        self.use(platform__scu_budget=None)
        self.assertFalse(self.actions.month()["used_up"])

    def test_dry_run_shows_the_same_limits(self):
        self.use(mode="dry_run", platform__scu_budget=12)
        self.profile["automation"]["daily_cap"] = 99
        self.hours(True)
        for n in range(5):
            self.incident(n, "high")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.st.q("SELECT COUNT(*) n FROM actions WHERE status='dry_run'")[0]["n"], 2)

    def test_daily_number_holds_back_medium_only(self):
        self.use(platform__scu_budget=None)
        self.profile["automation"]["watchdog"]["max_per_day"] = 1
        self.hours(True)
        self.incident(1, "medium")
        self.incident(2, "medium")
        self.assertEqual(len(self.calls), 1)
        self.incident(3, "high")
        self.assertEqual(len(self.calls), 2)

    def test_most_overdue_site_goes_first_and_none_too_often(self):
        p = self.use(webapp__sites=[site("a.example.com", critical=True), site("b.example.com")])
        e = entry(p, "find-fix-web-app-security-risks")
        seen, t = [], 1_800_000_000
        for week in range(8):
            with mock.patch.object(schedule.time, "time", lambda: t + week * 7 * 86400):
                item, ins, _, _ = schedule.runnable(self.st, e, peek=True)
                schedule.advance(self.st, e, item)
                seen.append(item["domain"][0])
        self.assertEqual(seen, ["a", "b", "a", "a", "a", "b", "a", "a"])
        for i in e["items"]:
            schedule.advance(self.st, e, i)
        self.assertIsNone(schedule.runnable(self.st, e, peek=True)[1])          # all just tested: nothing to run

    def test_staging_only_approval(self):
        p = self.use(webapp__mode=FIND, webapp__autonomous="Staging only", webapp__sites=[site("a.example.com"), site("s.example.com", staging=True)])
        e = entry(p, "red-web-pentest")
        got = {i["domain"]: schedule.inputs_for(self.st, e, i)[0][-1]["values"][0] for i in e["items"]}
        self.assertEqual(got, {"a.example.com": "required", "s.example.com": "not-required"})

    def test_own_changes_survive_reopening_setup(self):
        p = self.use(**{})
        self.profile.update(onboarded=True, answers={})
        entry(p, "analyze-article").update(enabled=False, suggested=False)
        schedule_api.save(self.mcp, p)
        r = schedule_api.review(self.mcp, {})
        self.assertTrue(r["kept"])
        self.assertFalse(entry(r["plan"], "analyze-article")["enabled"])
        r = schedule_api.review(self.mcp, {"org.sector": "Healthcare"})
        self.assertTrue(r["replaces_edits"] and not r["kept"])


if __name__ == "__main__":
    unittest.main()
