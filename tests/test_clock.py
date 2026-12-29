"""The schedule and the budget on a simulated clock: every playbook, every frequency, restarts, failures and limits.

Nothing here talks to Perception or Microsoft: a stand-in records what would have been started, and when.
"""
import json
import os
import tempfile
import threading
import time as real_time
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("COCKPIT_DATA_DIR", tempfile.mkdtemp())          # never the real database

from cockpit import actions, app_api, config, schedule, schedule_api, scheduler, setup_api, store, ti_lookup, watchdog  # noqa: E402

UTC = timezone.utc
SUBS = [{"kind": "subscription", "subscription_id": f"{i}" * 8 + "-0000-0000-0000-000000000000", "name": f"Sub {i}"} for i in (1, 2, 3)]
IDS = [{"kind": "identity", "subscription_id": SUBS[0]["subscription_id"], "identity_resource_id": f"/subscriptions/{SUBS[0]['subscription_id']}/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/id{i}", "label": f"id{i}"} for i in range(4)]
ITEMS = {"articles": [{"kind": "newest", "name": "Newest"}, {"kind": "actor", "name": "Mint Sandstorm"}], "subscriptions": SUBS, "identities": IDS,
         "targets": [{"kind": "target", "domain": "a.example.com", "every_weeks": 0}]}
SCHEDULED = [c for c in schedule.STANDARD if c["uniqueName"] not in schedule.REACTIVE]
OFFSET = {"GST": 4, "AST": 3, "UTC": 0}


class Clock:
    """Stands in for datetime and time in the modules under test."""
    now_ = datetime(2026, 12, 1, tzinfo=UTC)

    class DT(datetime):
        @classmethod
        def now(cls, tz=None):
            n = Clock.now_
            return cls(n.year, n.month, n.day, n.hour, n.minute, n.second, tzinfo=UTC)

    @staticmethod
    def time():
        return Clock.now_.timestamp()


class Simulated(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.st = store.Store(Path(self.dir.name) / "t.sqlite")
        self.profile, self.started, self.sessions, self.fail, self.article = {}, [], [], None, 0
        test = self

        class MCP:
            def call(self, tool, args=None, **k):
                if tool == "list_playbooks":
                    return {"value": [{**c, "id": c["uniqueName"]} for c in schedule.STANDARD]}
                if tool == "list_sessions":
                    return {"value": test.sessions[:50]}
                if test.fail:
                    e, test.lost = test.fail
                    if test.lost:                 # Perception did start it; only the answer got lost
                        test.session(args["playbookId"], args["inputs"])
                    raise e
                test.started.append((args["playbookId"], Clock.now_, args["inputs"]))
                return {"id": test.session(args["playbookId"], args["inputs"])}
        self.mcp = MCP()
        patches = [mock.patch.object(config, "load_profile", lambda: json.loads(json.dumps(self.profile))), mock.patch.object(config, "save_profile", self.saved),
                   mock.patch.object(actions, "datetime", Clock.DT), mock.patch.object(scheduler, "datetime", Clock.DT), mock.patch.object(watchdog, "datetime", Clock.DT),
                   mock.patch.object(app_api, "datetime", Clock.DT), mock.patch.object(schedule, "time", Clock),
                   mock.patch.object(ti_lookup, "newest_articles", self.articles), mock.patch.object(ti_lookup, "newest_for", lambda s, n, who="": (self.articles()[0], None)),
                   mock.patch.object(ti_lookup, "newest_exploited_cve_article", lambda s, who="": (self.articles()[0], None)),
                   mock.patch.object(ti_lookup, "_get", side_effect=AssertionError("a test reached for the network"))]
        for m in patches:
            m.start()
            self.addCleanup(m.stop)
        self.addCleanup(self.dir.cleanup)
        self.at("2026-12-01 00:00")
        self.actions = actions.Actions(self.st, self.mcp)
        self.boot()

    def boot(self):
        self.actions = actions.Actions(self.st, self.mcp)
        self.sch = scheduler.Scheduler(self.st, self.actions)
        self.wd = watchdog.Watchdog(self.st)
        self.wd.actions = self.actions

    def saved(self, p):
        self.profile = json.loads(json.dumps(p))

    def articles(self, *a):
        self.article += 1
        return [{"id": f"art{self.article}", "title": f"Mint Sandstorm {self.article}", "createdDateTime": "2026-12-01T00:00:00Z"}]

    def session(self, playbook, inputs, at=None, collected=False):
        sid = f"s{len(self.sessions) + 1}"
        t = (at or Clock.now_).strftime("%Y-%m-%dT%H:%M:%SZ")
        name = next(c["displayName"] for c in schedule.STANDARD if c["uniqueName"] == playbook)
        self.sessions.insert(0, {"id": sid, "createdAt": t, "inputs": inputs, "playbook": {"displayName": name}, "displayName": name})
        if collected:
            self.st.x("INSERT INTO sessions(id, playbook, created_at) VALUES(?,?,?)", (sid, name, t))
        return sid

    def at(self, text, tz=4):
        """Set the clock to a local time."""
        Clock.now_ = (datetime.strptime(text, "%Y-%m-%d %H:%M") - timedelta(hours=tz)).replace(tzinfo=UTC)

    def plan(self, on, mode="live", cap=99, budget=None, tz="GST", work=(1, 2, 3, 4, 5), hours=("08:00", "17:00")):
        """on: {unique: {"when": ..., ...}}. Everything else is off."""
        schedule_api._CONTRACTS.update(t=9e12, v=schedule.STANDARD)
        p = schedule.suggest({}, schedule.STANDARD)
        for e in p["playbooks"]:
            e["enabled"] = e["unique"] in on
            e.update(on.get(e["unique"], {}))
            if e["unique"] in on and not e["items"]:
                e["items"] = ITEMS.get(schedule.KIND.get(e["unique"]), [])
        p.update(daily_cap=cap, budget_usd=budget, tz_name=tz, tz_offset_h=OFFSET[tz], workdays=list(work), business_hours=list(hours))
        schedule_api.save(self.mcp, p, mode=mode)
        self.profile.update(tz_name=tz, tz_offset_h=OFFSET[tz])

    def change(self, unique, **fields):
        self.profile["plan"] = schedule.strip(schedule.update(self.profile["plan"], {"playbooks": {unique: fields}}))

    def run_until(self, end, tz=4, step=1):
        stop = (datetime.strptime(end, "%Y-%m-%d %H:%M") - timedelta(hours=tz)).replace(tzinfo=UTC)
        while Clock.now_ <= stop:
            self.sch.tick()
            Clock.now_ += timedelta(minutes=step)

    def log(self, status):
        return self.st.q("SELECT * FROM actions WHERE status=? ORDER BY id", (status,))


class EverySchedule(Simulated):
    FREQ = {"every working day": ([1, 2, 3, 4, 5], 1), "chosen days": ([0, 3, 6], 1), "weekly": ([2], 1), "every 2 weeks": ([4], 2), "every 4 weeks": ([1], 4)}

    def test_every_playbook_at_every_frequency_starts_exactly_when_it_should(self):
        """Three months over New Year, all nine scheduled playbooks at once, each on its own minute."""
        for tz in ("GST", "UTC"):
            for name, (days, every) in self.FREQ.items():
                if tz == "UTC" and every != 2:
                    continue
                with self.subTest(frequency=name, zone=tz):
                    self.doCleanups()
                    self.setUp()
                    off = OFFSET[tz]
                    self.at("2026-11-30 00:00", off)
                    times = {c["uniqueName"]: f"{(5 + 2 * i) % 24:02d}:{(7 * i) % 60:02d}" for i, c in enumerate(SCHEDULED)}
                    times[SCHEDULED[0]["uniqueName"]] = "23:58"                 # late enough to cross midnight
                    times[SCHEDULED[1]["uniqueName"]] = "00:00"
                    self.plan({u: {"when": {"days": days, "time": t, "every_weeks": every}} for u, t in times.items()}, tz=tz)
                    self.sch.tick()
                    d, last = date(2026, 11, 30), date(2027, 2, 28)
                    minutes = sorted({(int(t[:2]) * 60 + int(t[3:]) + x) % 1440 for t in times.values() for x in (0, 2)})
                    while d <= last:
                        for m in minutes:
                            Clock.now_ = datetime(d.year, d.month, d.day, tzinfo=UTC) + timedelta(minutes=m) - timedelta(hours=off)
                            self.sch.tick()
                        d += timedelta(days=1)
                    for u, t in times.items():
                        got = [x + timedelta(hours=off) for p, x, _ in self.started if p == u]
                        self.assertTrue(got, u)
                        self.assertEqual({f"{x:%H:%M}" for x in got}, {t}, u)                       # on the minute
                        self.assertEqual(len({x.date() for x in got}), len(got), u)                 # never twice a day
                        self.assertTrue({x.isoweekday() % 7 for x in got} <= set(days), u)
                        gaps = {(b - a).days for a, b in zip(got, got[1:])}
                        if every > 1:
                            self.assertEqual(gaps, {7 * every}, u)                                  # the same over New Year
                        else:
                            want = sum(1 for i in range((last - date(2026, 11, 30)).days + 1) if (date(2026, 11, 30) + timedelta(i)).isoweekday() % 7 in days)
                            self.assertIn(len(got), (want, want - 1), u)      # the very first may lie before the schedule was switched on
                    self.assertEqual(self.log("failed") + self.log("refused"), [])

    def test_each_run_takes_the_next_item(self):
        self.plan({"run-reconnaissance": {"when": {"days": list(range(7)), "time": "09:00", "every_weeks": 1}},
                   "assess-identity-risk": {"when": {"days": list(range(7)), "time": "10:00", "every_weeks": 1}}})
        self.run_until("2026-12-08 12:00", step=5)
        subs = [i[0]["values"][0][0] for p, _, i in self.started if p == "run-reconnaissance"]
        self.assertEqual("".join(subs), "12312312")
        ids = [i[1]["values"][0][-1] for p, _, i in self.started if p == "assess-identity-risk"]
        self.assertEqual("".join(ids), "01230123")

    def test_next_run_shown_is_the_run_that_happens(self):
        self.plan({"prioritize-posture": {"when": {"days": [3], "time": "13:30", "every_weeks": 4}}})
        shown = app_api._next_runs(schedule.finish(self.profile["plan"]))[0]["at"]
        prev = schedule.preview(self.st, schedule.finish(self.profile["plan"]))["prioritize-posture"]["at"]
        self.run_until("2027-01-05 00:00", step=5)
        self.assertEqual([f"{t + timedelta(hours=4):%Y-%m-%d %H:%M}" for _, t, _ in self.started], [shown])
        self.assertTrue(prev.endswith("13:30"))

    def test_the_clock_follows_summer_time_in_london(self):
        mock.patch.stopall()
        f = Path(self.dir.name) / "profile.json"
        f.write_text(json.dumps({"tz_name": "UK", "tz_offset_h": 0}))
        for when, hours in ((datetime(2027, 1, 10, tzinfo=UTC), 0), (datetime(2027, 7, 10, tzinfo=UTC), 1)):
            class DT(datetime):
                @classmethod
                def now(cls, tz=None):
                    return when.astimezone(tz)
            with mock.patch.object(config, "PROFILE_PATH", f), mock.patch.object(config, "datetime", DT):
                self.assertEqual(REAL_LOAD()["tz_offset_h"], hours)


class Trouble(Simulated):
    DAILY = {"when": {"days": list(range(7)), "time": "09:00", "every_weeks": 1}}

    def names(self):
        return [p for p, _, _ in self.started]

    def test_a_restart_during_the_start_time_only_delays_the_run(self):
        self.plan({"prioritize-posture": self.DAILY, "find-fix-web-app-security-risks": self.DAILY})
        self.run_until("2026-12-02 08:50")
        n = len(self.started)
        self.at("2026-12-02 09:40")
        self.boot()
        self.run_until("2026-12-02 09:50")
        self.assertEqual(self.names()[n:], ["prioritize-posture"])          # a website test never starts outside its time
        self.run_until("2026-12-02 23:00", step=5)
        self.assertEqual(len(self.started), n + 1)
        self.assertEqual(self.log("refused"), self.log("refused")[:1])

    def test_a_missed_run_is_reported_once(self):
        app_api.init(self.st)
        self.plan({"prioritize-posture": self.DAILY})
        self.run_until("2026-12-02 08:50", step=5)
        self.at("2026-12-02 15:00")
        self.boot()
        self.run_until("2026-12-02 16:00")
        self.assertEqual([r["detail"] for r in self.log("refused")], ["missed at 09:00: the cockpit was not running"])
        card = [n for n in app_api.today(self.st, self.mcp)["needs"] if n["kind"] == "stopped"]
        self.assertEqual([c["title"] for c in card], ["Plan for posture remediation did not start"])

    def test_a_time_that_has_passed_is_not_run_when_it_is_set(self):
        self.plan({"prioritize-posture": self.DAILY})
        self.at("2026-12-01 14:00")
        self.sch.tick()
        self.assertEqual(self.started, [])                                   # set up in the afternoon: starts tomorrow
        self.change("prioritize-posture", when={"days": [2], "time": "13:30", "every_weeks": 1})
        self.run_until("2026-12-01 14:30")
        self.assertEqual(self.started, [])
        self.change("prioritize-posture", when={"days": [2], "time": "14:33", "every_weeks": 1})
        self.run_until("2026-12-01 14:40")
        self.assertEqual(len(self.started), 1)

    def test_going_live_does_not_replay_the_morning(self):
        self.plan({"prioritize-posture": self.DAILY}, mode="dry_run")
        self.run_until("2026-12-01 10:00")
        self.assertEqual((len(self.log("dry_run")), self.started), (1, []))
        self.profile["automation"]["dry_run"] = False
        self.run_until("2026-12-02 08:59")
        self.assertEqual(self.started, [])
        self.run_until("2026-12-02 09:01")
        self.assertEqual(len(self.started), 1)

    def test_a_failed_start_waits_longer_each_time_and_then_stops(self):
        self.plan({"prioritize-posture": self.DAILY})
        self.fail = (actions.MCPError("HTTP 500"), False)
        self.run_until("2026-12-01 20:00")
        t = [r["t"][11:16] for r in self.log("failed")]
        self.assertEqual(len(t), 4)
        self.assertEqual(t[0], "05:00")
        self.assertIn("four tries", self.log("refused")[0]["detail"])

    def test_a_lost_answer_never_pays_twice(self):
        self.plan({"prioritize-posture": self.DAILY, "run-reconnaissance": self.DAILY})
        self.fail = (TimeoutError("timed out"), True)
        self.run_until("2026-12-01 09:01")
        self.assertEqual(len(self.sessions), 2)
        self.fail = None
        self.run_until("2026-12-01 23:00", step=2)
        self.assertEqual((len(self.sessions), self.started), (2, []))       # both recognised as already running
        self.assertEqual(len(self.log("started")), 2)

    def test_a_restart_that_forgot_the_run_does_not_repeat_it(self):
        self.plan({"prioritize-posture": self.DAILY})
        self.run_until("2026-12-01 09:00")
        self.st.x("DELETE FROM actions")                                      # restored from a snapshot taken before the start
        self.boot()
        self.run_until("2026-12-01 10:00")
        self.assertEqual(len(self.started), 1)

    def test_one_broken_playbook_does_not_hold_up_the_others(self):
        self.plan({u: self.DAILY for u in ("proactive-protection", "prioritize-posture", "run-reconnaissance")})
        with mock.patch.object(ti_lookup, "newest_for", side_effect=RuntimeError("Graph 503")), \
                mock.patch.object(ti_lookup, "newest_exploited_cve_article", side_effect=RuntimeError("Graph 503")), mock.patch.object(ti_lookup, "newest_articles", side_effect=OSError("no network")):
            self.run_until("2026-12-01 09:05")
            self.assertEqual(sorted(self.names()), ["prioritize-posture", "run-reconnaissance"])
        self.run_until("2026-12-01 09:30")
        self.assertIn("proactive-protection", self.names())                   # back once the lookup works again

    def test_bad_values_from_a_page_cannot_stop_the_scheduler(self):
        self.plan({"prioritize-posture": self.DAILY, "run-reconnaissance": self.DAILY})
        for bad in ({"time": "", "days": [2]}, {"time": "25:99", "days": ["x", 9, 2]}, {"time": None, "days": None}, {}):
            for e in self.profile["plan"]["playbooks"]:
                if e["unique"] == "run-reconnaissance":
                    e["when"] = bad
                if e["unique"] == "investigate-incident":
                    e.update(enabled=True, rules={"after_min": None, "max_per_day": "", "severities": ["HIGH", "nonsense"], "crown_jewels": [None, " "]})
            self.sch.tick()
            schedule_api.save(self.mcp, self.profile["plan"])
        self.run_until("2026-12-01 09:05")
        self.assertIn("prioritize-posture", self.names())

    def test_a_link_is_analysed_once(self):
        self.plan({"analyze-article": {**self.DAILY, "items": [{"kind": "url", "url": "https://www.microsoft.com/a", "name": "a"}]}})
        self.run_until("2026-12-05 12:00", step=5)
        self.assertEqual(len(self.started), 1)

    def test_a_website_test_started_by_hand_keeps_the_exclusions(self):
        self.plan({"red-web-pentest": {**self.DAILY, "options": {"exclusions": ["/admin"], "autonomous": True}}})
        app_api.run(self.st, self.actions, self.mcp, {"task": "pentest", "value": "a.example.com"})
        sent = {i["key"]: i["values"] for i in self.started[0][2]}
        self.assertEqual((sent["target-exclusions"], sent["action-approval"]), (["/admin"], ["required"]))


class Budget(Simulated):
    DAILY = {"when": {"days": list(range(7)), "time": "09:00", "every_weeks": 1}}

    def test_the_cap_holds_all_month_and_opens_again_on_the_first(self):
        self.plan({"run-reconnaissance": self.DAILY}, budget=950)
        self.run_until("2027-01-03 12:00", step=5)
        days = [f"{t + timedelta(hours=4):%m-%d}" for _, t, _ in self.started]
        self.assertEqual(days, [f"12-{d:02d}" for d in range(1, 11)] + ["01-01", "01-02", "01-03"])       # 10 x $94.76
        items = "".join(i[0]["values"][0][0] for _, _, i in self.started)
        self.assertEqual(items, "1231231231231")                             # refused days did not skip a subscription

    def test_no_next_run_is_promised_while_the_budget_is_used_up(self):
        self.plan({"run-reconnaissance": self.DAILY}, budget=950)
        self.at("2026-12-20 12:00")
        first = lambda left: app_api._next_runs(schedule.finish(json.loads(json.dumps(self.profile["plan"])), schedule.STANDARD), left=left)[0]["at"]
        self.assertEqual({first(None), first(94.76)}, {"2026-12-21 09:00"})
        self.assertEqual(first(94.75), "2027-01-01 09:00")                     # the budget starts again on the 1st

    def test_never_over_whatever_the_budget(self):
        for budget in (0, 6, 94, 95, 189, 190, 1000, 2999):
            with self.subTest(budget):
                self.doCleanups()
                self.setUp()
                self.plan({"run-reconnaissance": self.DAILY}, budget=budget)
                self.run_until("2026-12-31 12:00", step=30)
                self.assertEqual(len(self.started), min(31, int(budget // 94.76)))
                self.assertLessEqual(self.actions.month()["used_usd"], budget)

    def test_every_automatic_way_stops_and_people_can_still_start(self):
        self.plan({"run-reconnaissance": self.DAILY, "investigate-incident": {}, "triage-security-copilot": {}}, budget=0)
        self.at("2026-12-01 08:58")
        self.run_until("2026-12-01 09:05")
        inc = lambda n, sev: {"id": n, "severity": sev, "displayName": "Something", "createdDateTime": Clock.now_.strftime("%Y-%m-%dT%H:%M:%SZ"), "alerts": [{"id": f"al{n}", "title": "Password spray"}]}
        for n, sev in enumerate(("high", "medium", "low")):
            self.wd.auto_start(inc(n, sev), timedelta(hours=1))
        self.assertEqual(self.started, [])
        self.assertTrue(all("monthly budget" in r["detail"] for r in self.log("refused")))
        r = app_api.run(self.st, self.actions, self.mcp, {"task": "investigate", "value": "1"})
        self.assertEqual(r["status"], "started")

    def test_raising_the_budget_starts_the_run_that_was_held_back(self):
        self.plan({"run-reconnaissance": self.DAILY}, budget=0)
        self.run_until("2026-12-01 09:30")
        self.assertEqual(self.started, [])
        self.profile["plan"]["budget_usd"] = 100
        self.run_until("2026-12-01 09:45")
        self.assertEqual(len(self.started), 1)

    def test_runs_from_perception_itself_and_from_people_use_the_same_budget(self):
        self.plan({"run-reconnaissance": self.DAILY}, budget=700)          # nine posture reports leave room for one $94.76 run
        for i in range(9):
            self.session("prioritize-posture", [], collected=True)
        self.run_until("2026-12-10 12:00", step=5)
        self.assertEqual(len(self.started), 1)

    def test_a_run_is_counted_once_before_and_after_it_is_collected(self):
        self.plan({"run-reconnaissance": self.DAILY}, budget=100)
        self.run_until("2026-12-01 09:01")
        self.assertEqual(self.actions.month()["runs"], 1)
        s = self.sessions[0]
        self.st.x("INSERT INTO sessions(id, created_at) VALUES(?,?)", (s["id"], s["createdAt"]))
        self.assertEqual(self.actions.month()["runs"], 1)

    def test_the_month_turns_at_local_midnight(self):
        self.plan({"run-reconnaissance": self.DAILY}, budget=60)
        self.at("2026-12-31 23:30")
        self.session("prioritize-posture", [], collected=True)
        self.assertEqual((self.actions.month()["runs"], self.actions.month()["resets"]), (1, "1 January"))
        self.at("2027-01-01 00:10")
        self.assertEqual((self.actions.month()["runs"], self.actions.month()["resets"]), (0, "1 February"))

    def test_many_at_once_cannot_slip_under_the_limits(self):
        for limit in ({"budget": 12}, {"cap": 2}):
            with self.subTest(limit):
                self.doCleanups()
                self.setUp()
                self.plan({"investigate-incident": {}}, **limit)
                slow = self.mcp.call

                def call(tool, args=None, **k):
                    real_time.sleep(.005)
                    return slow(tool, args, **k)
                with mock.patch.object(self.mcp, "call", call):
                    ts = [threading.Thread(target=self.actions.start, args=("watchdog", "Investigate attack", self.actions.inputs_for("Investigate attack", n), f"k{n}")) for n in range(12)]
                    [t.start() for t in ts]
                    [t.join() for t in ts]
                self.assertEqual(len(self.started), 2)

    def test_the_daily_limit_holds_and_opens_again_at_local_midnight(self):
        self.plan({u: {"when": {"days": list(range(7)), "time": f"{9 + i:02d}:00", "every_weeks": 1}} for i, u in enumerate(
            ("prioritize-posture", "run-reconnaissance", "assess-identity-risk", "phishing-resistant-authentication"))}, cap=3)
        self.assertIn("more than the daily limit of 3", schedule.finish(self.profile["plan"])["limit_note"])
        self.run_until("2026-12-02 20:00", step=5)
        self.assertEqual([f"{t + timedelta(hours=4):%d}" for _, t, _ in self.started], ["01"] * 3 + ["02"] * 3)
        app_api.init(self.st)
        cards = [n["text"] for n in app_api.today(self.st, self.mcp)["needs"] if n["kind"] == "stopped"]
        self.assertTrue(any("daily limit of 3" in c for c in cards), cards)


class Incidents(Simulated):
    """What the watchdog picks up, and what it leaves alone."""

    def use(self, mode="live", **rules):
        self.plan({"investigate-incident": {"rules": {"severities": ["high"], "after_hours_severities": ["high"], "after_min": 2, **rules}}}, mode=mode)

    def look(self, n, severity="high", title="Something", devices=(), age=5, tags=()):
        at = (Clock.now_ - timedelta(minutes=age)).strftime("%Y-%m-%dT%H:%M:%SZ")
        ev = [{"@odata.type": "#microsoft.graph.security.deviceEvidence", "deviceDnsName": d, "tags": list(tags)} for d in devices]
        self.wd.auto_start({"id": n, "severity": severity, "displayName": title, "createdDateTime": at, "alerts": [{"id": f"al{n}", "title": "Password spray", "evidence": ev}]}, timedelta(minutes=age))
        return any(i[0]["values"] == [str(n)] for _, _, i in self.started)

    def test_switching_on_leaves_older_incidents_alone(self):
        self.plan({})
        self.look(1)
        self.use()
        self.assertFalse(self.look(1, age=600))
        self.at("2026-12-01 01:00")
        self.assertTrue(self.look(2))
        self.use(severities=["high", "medium"], after_hours_severities=["high", "medium"])
        self.assertFalse(self.look(3, "medium", age=55))                     # medium was added just now
        self.assertTrue(self.look(4, "high", age=50))                        # high was covered all along
        self.at("2026-12-01 02:00")
        self.assertTrue(self.look(5, "medium"))

    def test_going_live_leaves_the_dry_run_incidents_alone(self):
        self.use(mode="dry_run")
        self.look(0)
        self.at("2026-12-01 03:00")
        self.look(1)
        self.assertEqual(len(self.log("dry_run")), 1)
        self.use()
        self.assertFalse(self.look(1, age=6))
        self.at("2026-12-01 04:00")
        self.assertTrue(self.look(2))

    def test_names_match_whole_words(self):
        self.use(exclusions=["lab", "test*"], crown_jewels=["tag:Tier0", "dc01"])
        self.look(0)
        self.at("2026-12-01 03:00")
        self.assertTrue(self.look(1, title="Suspicious label made available to a collaborator"))
        self.assertFalse(self.look(2, title="Malware in the lab"))
        self.assertFalse(self.look(3, devices=["testing-7.contoso.com"]))
        self.assertTrue(self.look(4, devices=["testing-7.contoso.com", "hr-pc.contoso.com"]))          # a real machine is hit too
        self.assertTrue(self.look(5, "low", devices=["DC01.contoso.com"]))                              # a crown jewel, at any severity
        self.assertTrue(self.look(6, "informational", devices=["srv9"], tags=["Tier0"]))
        self.assertFalse(self.look(7, "low", devices=["dc011.contoso.com"]))

    def test_crown_jewels_do_not_bring_back_a_playbook_that_is_off(self):
        self.use(crown_jewels=["dc01"])
        for e in self.profile["plan"]["playbooks"]:
            e["enabled"] = e["unique"] == "triage-security-copilot"
        schedule_api.save(self.mcp, self.profile["plan"])
        self.look(0)
        self.at("2026-12-01 03:00")
        self.look(1, "low", title="dc01")
        self.assertEqual([p for p, _, _ in self.started], ["triage-security-copilot"])

    def test_opening_hours_past_midnight_and_all_day(self):
        inside = lambda t: (self.at(t), watchdog.Watchdog.in_business_hours())[1]
        self.plan({}, hours=("20:00", "06:00"))
        self.assertEqual([inside(f"2026-12-{t}") for t in ("01 19:59", "01 20:00", "02 05:59", "02 06:00", "05 05:00", "05 21:00")], [False, True, True, False, True, False])
        self.plan({}, hours=("00:00", "00:00"))
        self.assertTrue(inside("2026-12-01 03:00"))

    def test_one_bad_incident_does_not_stop_the_rest(self):
        self.use()
        at = lambda m: (Clock.now_ - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.look(0)
        self.at("2026-12-01 03:00")
        good = {"id": 9, "severity": "high", "status": "active", "displayName": "x", "createdDateTime": at(5), "alerts": [{"id": "a9"}]}
        with mock.patch.object(self.wd, "fetch", lambda: [{**good, "id": 8}, good]), \
                mock.patch.object(self.actions, "inputs_for", side_effect=[RuntimeError("bad"), [{"key": "incidentOrAlert", "type": "defenderIncidentId", "values": ["9"]}]]):
            self.wd.poll()
        self.assertEqual(self.started[-1][2][0]["values"], ["9"])


class SavingTogether(unittest.TestCase):
    """The real settings file: several people saving at the same moment."""
    def test_no_save_fails_or_undoes_another(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, "PROFILE_PATH", Path(d) / "profile.json"):
            config.save_profile({"n": 0, "answers": {}})
            errors = []

            def person(i):
                try:
                    for _ in range(20):
                        with config.changing:
                            p = config.load_profile()
                            p["n"] += 1
                            config.save_profile(p)
                        setup_api.save_answers({"account.name": f"P{i}"})
                        config.load_profile()
                except Exception as e:
                    errors.append(e)
            people = [threading.Thread(target=person, args=(i,)) for i in range(8)]
            [t.start() for t in people]
            [t.join() for t in people]
            self.assertEqual(errors, [])
            self.assertEqual(config.load_profile()["n"], 160)

    def test_a_file_that_is_no_setup_is_refused_in_plain_words(self):
        for doc in (None, [], {}, "x", {"kind": "perception-cockpit-setup"}, {"kind": "perception-cockpit-setup", "setup": 3}):
            with self.assertRaisesRegex(ValueError, "not a Perception Cockpit setup file"):
                setup_api.import_setup(doc)


REAL_LOAD = config.load_profile

if __name__ == "__main__":
    unittest.main()
