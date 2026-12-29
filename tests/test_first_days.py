"""What goes wrong in a cockpit's first days: agents set up late, answers typed the way people type, tight budgets,
outages, an ended sign-in, and what each of them shows.

python3 -m unittest discover tests
"""
import io
import json
import time
import unittest
import urllib.error
from datetime import datetime, timedelta
from unittest import mock

from cockpit import actions, app_api, auth, bootstrap, config, presets, prices, schedule, schedule_api, secret_store, server, setup_api, ti_lookup, watchdog
from cockpit.mcp_client import MCPError
from tests.test_clock import Clock, Simulated, UTC
from tests.test_schedule import FIND, SUBS, entry, plan, site

WEEKDAYS = {"days": [1, 2, 3, 4, 5], "time": "09:00", "every_weeks": 1}


class Answers(unittest.TestCase):
    def test_times_the_way_people_type_them(self):
        for typed, want in ((["09:00-18:00"], ["09:00", "18:00"]), (["9am", "6pm"], ["09:00", "18:00"]), (["09.00", "18.00"], ["09:00", "18:00"]),
                            (["00:00", "24:00"], ["00:00", "00:00"]), (["0900", "1800"], ["09:00", "18:00"]), (["8 to 17"], ["08:00", "17:00"])):
            self.assertEqual(presets.clean({"org.business_hours": typed})["org.business_hours"], want, typed)
            self.assertEqual(presets.unread({"org.business_hours": typed}), [], typed)

    def test_a_time_that_cannot_be_read_is_said(self):
        for typed in (["morning", "evening"], ["08:00"], ["08:00", "12:00", "13:00", "17:00"], ["25:00", "26:00"]):
            self.assertEqual(presets.clean({"org.business_hours": typed})["org.business_hours"], ["08:00", "17:00"], typed)
            self.assertTrue(any("Business hours could not be read" in n for n in plan(org__business_hours=typed)["notes"]), typed)
        self.assertEqual(presets.clean({"org.handovers": []})["org.handovers"], [])

    def test_names_on_one_line_are_separate_names(self):
        rules = entry(plan(reactive__crown_jewels=["DC01, DC02, ceo@contoso.com"]), "investigate-incident")["rules"]
        self.assertEqual(rules["crown_jewels"], ["DC01", "DC02", "ceo@contoso.com"])
        self.assertTrue(watchdog.Watchdog.mentions(rules["crown_jewels"], "malware on dc01.contoso.com"))
        self.assertEqual(presets.clean({"threat.actors": ["Mint Sandstorm", " mint sandstorm ", ""]})["threat.actors"], ["Mint Sandstorm"])

    def test_addresses_become_domains_and_ids_are_checked(self):
        e = entry(plan(webapp__sites=[site("https://Portal.contoso.com/login")]), "find-fix-web-app-security-risks")
        self.assertEqual((e["items"][0]["domain"], e["status"]), ("portal.contoso.com", "ready"))
        e = entry(plan(webapp__sites=[site("our intranet")]), "find-fix-web-app-security-risks")
        self.assertEqual(e["status"], "needs_input")
        e = entry(plan(exposure__subscriptions=[{"subscription_id": "Production", "name": "Prod"}]), "run-reconnaissance")
        self.assertEqual(e["status"], "needs_input")
        self.assertIn("Prod has no valid subscription ID", e["status_text"])

    def test_identities_from_a_pasted_resource_id(self):
        rid = f"/subscriptions/{SUBS[0]['subscription_id']}/resourceGroups/rg/providers/Microsoft.ManagedIdentity/userAssignedIdentities/app-id"
        e = entry(plan(identity__managed_identities=[{"subscription_id": "", "identity_resource_id": rid, "label": ""}, {"subscription_id": "", "identity_resource_id": "", "label": ""}]), "assess-identity-risk")
        self.assertEqual((len(e["items"]), e["status"], e["items"][0]["label"], e["items"][0]["subscription_id"]), (1, "ready", "app-id", SUBS[0]["subscription_id"]))

    def test_a_new_name_or_theme_is_not_a_new_schedule(self):
        p = plan(threat__actors=["X"])
        self.assertTrue(presets.made_from(p, {"threat.actors": ["X"], "account.name": "Contoso", "cockpit.theme": "radar"}))
        self.assertFalse(presets.made_from(p, {"threat.actors": ["Y"]}))
        old = {"answers_key": presets._print(presets.clean({"threat.actors": ["X"], "account.name": "Contoso"}))}      # saved by 1.0.0
        self.assertTrue(presets.made_from(old, {"threat.actors": ["X"], "account.name": "Contoso"}))


class Limits(unittest.TestCase):
    def test_a_tight_budget_counts_high_severity_on_top(self):
        for budget in (900, 1000, 1500):
            p = plan(platform__scu_budget=budget, exposure__subscriptions=SUBS)
            r = entry(p, "investigate-incident")["rules"]
            high = p["incidents_per_day"] * presets.SEV_SHARE["high"]
            usd = (r["max_per_day"] + high) * 7 * prices.AGENT["investigation"] + sum(schedule.runs_per_week(e) * prices.of_playbook(e["unique"]) for e in p["playbooks"] if e["mode"] == "schedule")
            if not any("does not cover every high" in n for n in p["notes"]):
                self.assertLessEqual(usd * schedule.WEEKS_PER_MONTH, budget + 1, budget)
            self.assertAlmostEqual(p["estimate"]["cost_per_month_usd"], usd * schedule.WEEKS_PER_MONTH, delta=30)

    def test_what_waits_for_opening_time_fits_the_daily_limit(self):
        same, wait = plan(platform__scu_budget=None), plan(platform__scu_budget=None, reactive__after_hours=presets.AFTER_WAIT)
        self.assertGreater(wait["daily_cap"], same["daily_cap"])
        self.assertEqual(wait["limit_note"], "")
        wait["daily_cap"] = same["daily_cap"]
        self.assertIn("On Mondays", schedule.finish(wait)["limit_note"])

    def test_weekend_incidents_stay_young_enough_when_only_some_wait(self):
        p = plan()
        r = entry(p, "investigate-incident")["rules"]
        r.update(severities=["high", "medium"], after_hours_severities=["high"])
        self.assertEqual(schedule.watchdog_rules(p)["max_age_hours"], 96)
        r.update(after_hours_severities=["high", "medium"])
        self.assertEqual(schedule.watchdog_rules(p)["max_age_hours"], 48)


class Windows(unittest.TestCase):
    def test_a_site_added_later_is_tested_inside_the_window(self):
        for mode, u in ((FIND, "red-web-pentest"), ("Find and fix (Protect web app)", "find-fix-web-app-security-risks")):
            p = plan(webapp__test_windows=["Sat 01:00-04:00"], webapp__sites=[site("a.example.com", verified=False)], webapp__mode=mode)
            e = entry(p, u)
            self.assertEqual((e["when"]["days"], e["when"]["time"]), ([6], "01:00"))
            self.assertEqual([x["unique"] for x in p["playbooks"] if x["unique"] in schedule.WEB and not x.get("spare")], [u])

    def test_a_time_outside_the_window_is_said(self):
        p = plan(webapp__test_windows=["Tue 20:00-23:00", "Fri 22:00-02:00"], webapp__sites=[site("a.example.com")])
        e = entry(p, "find-fix-web-app-security-risks")
        self.assertEqual(schedule.finish(p) and e["warning"], "")
        e["when"] = {"days": [6], "time": "01:00", "every_weeks": 1}               # Friday's window runs past midnight
        self.assertEqual(schedule.finish(p) and e["warning"], "")
        e["when"] = {"days": [2, 3], "time": "20:00", "every_weeks": 1}
        self.assertIn("Wednesday", schedule.finish(p) and e["warning"])
        self.assertNotIn("Tuesday", e["warning"].split(" is outside")[0])


class Running(Simulated):
    def incident(self, n, severity="high", minutes=60, **more):
        at = (Clock.now_ - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.wd.auto_start({"id": n, "severity": severity, "displayName": "Something", "createdDateTime": at, "alerts": [], **more}, timedelta(minutes=minutes))

    def watching(self, **rules):
        self.plan({"investigate-incident": {"rules": {"severities": ["high", "medium"], "after_hours_severities": ["high", "medium"], "after_min": 15, "max_per_day": 0,
                                                      "crown_jewels": [], "exclusions": [], **rules}}})
        self.wd.covered_since(self.profile["automation"]["watchdog"], False)
        Clock.now_ += timedelta(days=1)

    def test_an_agent_set_up_after_the_schedule_was_saved_starts(self):
        late = [{**c, "assumed": False, "setupStatus": "needsSetup" if c["uniqueName"] == "run-reconnaissance" else "ready"} for c in schedule.STANDARD]
        with mock.patch.object(schedule, "STANDARD", late):
            self.plan({"run-reconnaissance": {"when": WEEKDAYS}})
        self.run_until("2026-12-02 12:00", step=5)
        self.assertEqual(self.started, [])
        schedule_api._CONTRACTS["v"] = [{**c, "setupStatus": "ready"} for c in late]
        self.run_until("2026-12-04 12:00", step=5)
        self.assertEqual(len(self.started), 2)

    def test_perception_out_of_reach_does_not_say_every_agent_is_ready(self):
        p = plan(exposure__subscriptions=SUBS)
        entry(p, "run-reconnaissance")["setup"] = "needsSetup"
        self.assertEqual(entry(schedule.finish(p, schedule.STANDARD), "run-reconnaissance")["status"], "needs_setup")

    def test_a_renamed_playbook_still_starts(self):
        self.plan({"prioritize-posture": {"when": WEEKDAYS}})
        new = [{**c, "displayName": c["displayName"] + " (new)", "assumed": False, "id": c["uniqueName"]} for c in schedule.STANDARD]
        schedule_api._CONTRACTS["v"] = new
        real = self.mcp.call
        with mock.patch.object(self.mcp, "call", lambda tool, args=None, **k: {"value": new} if tool == "list_playbooks" else real(tool, args, **k)):
            self.run_until("2026-12-01 12:00", step=5)
            self.assertEqual(self.actions.playbook_id("Investigate attack"), "investigate-incident")
            self.assertEqual(len(app_api.tasks(self.mcp)["tasks"]), len(app_api.TASKS))
        self.assertEqual([u for u, _, _ in self.started], ["prioritize-posture"])

    def test_an_incident_a_person_took_is_left_to_them(self):
        self.watching(crown_jewels=["VIP"])
        self.incident(1, assignedTo="analyst@contoso.com")
        self.assertEqual(self.started, [])
        self.incident(2, assignedTo="Automation")
        self.incident(3, assignedTo="analyst@contoso.com", displayName="VIP laptop")
        self.incident(1, assignedTo=None)                                        # given back
        self.assertEqual(len(self.started), 3)

    def test_crown_jewels_do_not_release_the_backlog(self):
        self.plan({"investigate-incident": {"rules": {"severities": ["high", "medium"], "after_hours_severities": ["high", "medium"], "after_min": 15, "max_per_day": 0,
                                                      "crown_jewels": ["Something"], "exclusions": []}}})
        for n in range(5):
            self.incident(n, "medium", minutes=600)
        self.assertEqual(self.started, [])

    def test_the_first_incident_after_going_live_counts(self):
        self.plan({"investigate-incident": {"rules": {"severities": ["high"], "after_hours_severities": ["high"], "after_min": 15, "max_per_day": 0, "crown_jewels": [], "exclusions": []}}})
        inc = []
        with mock.patch.object(self.wd, "fetch", lambda: inc):
            self.wd.poll()                                                      # quiet at first
            Clock.now_ += timedelta(hours=3)
            inc.append({"id": 1, "severity": "high", "status": "active", "displayName": "X", "alerts": [], "createdDateTime": (Clock.now_ - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")})
            self.wd.poll()
        self.assertEqual(len(self.started), 1)

    def test_a_long_outage_gives_up_on_nothing(self):
        self.watching()
        real = self.mcp.call
        with mock.patch.object(self.mcp, "call", side_effect=auth.SignInEnded("The Perception sign-in has ended.")):
            for _ in range(36):                                                 # six hours
                self.incident(1, minutes=60)
                Clock.now_ += timedelta(minutes=10)
        self.assertEqual(self.started, [])
        self.assertLess(len(self.log("failed")), 16)
        Clock.now_ += timedelta(minutes=31)
        self.assertEqual(self.mcp.call.__func__, real.__func__)
        self.incident(1, minutes=60)
        self.assertEqual(len(self.started), 1)

    def test_starts_without_an_answer_count_towards_the_daily_limit(self):
        self.watching()
        self.profile["automation"]["daily_cap"] = 3
        real = self.mcp.call
        def call(tool, args=None, **k):
            if tool == "start_session":
                raise TimeoutError()
            return real(tool, args, **k)
        with mock.patch.object(self.mcp, "call", call):
            for n in range(10):
                self.incident(n)
        self.assertEqual(len({r["key"] for r in self.log("failed")}), 3)

    def test_a_late_website_test_starts_only_early_in_its_window(self):
        when = {"when": {"days": [2], "time": "20:00", "every_weeks": 1}}
        for down_until, starts in (("2026-12-01 20:14", 1), ("2026-12-01 21:10", 0)):
            self.doCleanups()
            self.setUp()
            self.plan({"red-web-pentest": when})
            self.profile["plan"]["test_windows"] = ["Tue 20:00-23:00"]
            self.run_until("2026-12-01 19:55")
            self.at(down_until)
            self.run_until("2026-12-01 22:00")
            self.assertEqual(len(self.started), starts, down_until)

    def test_after_a_website_test_the_next_one_is_shown(self):
        self.plan({"red-web-pentest": {"when": {"days": [2], "time": "20:00", "every_weeks": 1}, "items": [{"kind": "target", "domain": "a.example.com", "every_weeks": 1}]}})
        self.run_until("2026-12-01 20:30")
        with mock.patch.object(schedule, "time", Clock):
            pv = schedule.preview(self.st, schedule.finish(self.profile["plan"]))["red-web-pentest"]
        self.assertEqual((pv["problem"], pv["uses"], pv["at"]), (None, "a.example.com", "Tue 8 Dec 20:00"))


class Articles(Simulated):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(config, "load_profile", lambda: self.profile)
        p.start()
        self.addCleanup(p.stop)

    def test_a_dry_run_and_the_other_playbook_leave_articles_alone(self):
        self.profile = {"automation": {"dry_run": True}}
        ti_lookup.mark_seen(self.st, "a1", "proactive-protection")
        self.assertIn("a1", ti_lookup._seen(self.st, "proactive-protection"))
        self.assertNotIn("a1", ti_lookup._seen(self.st, "analyze-article"))
        self.profile = {"automation": {"dry_run": False}}
        self.assertNotIn("a1", ti_lookup._seen(self.st, "proactive-protection"))
        ti_lookup.mark_seen(self.st, "a2", "analyze-article")
        self.st.meta(ti_lookup.SEEN_KEY, "old")                                 # used by 1.0.0
        self.assertEqual(ti_lookup._seen(self.st, "analyze-article"), {"a2", "old"})
        self.assertEqual(ti_lookup._seen(self.st, "proactive-protection"), {"old"})


class Setup(unittest.TestCase):
    def setUp(self):
        self.profile = {}
        for m in (mock.patch.object(config, "load_profile", lambda: json.loads(json.dumps(self.profile))), mock.patch.object(config, "save_profile", self.keep)):
            m.start()
            self.addCleanup(m.stop)
        schedule_api._CONTRACTS.update(t=9e12, v=schedule.STANDARD)

    def keep(self, p):
        self.profile = json.loads(json.dumps(p))

    def test_answers_left_half_way_do_not_change_a_schedule_in_use(self):
        setup_api.apply_v2(None, {"threat.actors": ["A"]}, plan(threat__actors=["A"]), "live")
        setup_api.save_answers({"threat.actors": ["B"]})
        self.assertEqual(self.profile["answers"]["threat.actors"], ["A"])
        self.assertEqual(self.profile["answers_draft"]["threat.actors"], ["B"])
        setup_api.apply_v2(None, {"threat.actors": ["B"]}, plan(threat__actors=["B"]), "live")
        self.assertNotIn("answers_draft", self.profile)

    def test_half_finished_answers_stay_with_admins(self):
        import inspect
        setup_api.apply_v2(None, {"reactive.crown_jewels": ["DC01"]}, plan(), "live")
        setup_api.save_answers({"reactive.crown_jewels": ["SECRET-DC"], "platform.scu_budget": 3000})
        kept_back = inspect.getsource(server)
        self.assertIn('"plan", "answers", "answers_draft")', kept_back)            # what /api/state leaves out of the profile
        schedule_api.save(None, {**self.profile["plan"], "budget_usd": 900})
        self.assertEqual(self.profile["answers_draft"]["platform.scu_budget"], 900)

    def test_a_changed_daily_limit_is_an_edit(self):
        p = plan()
        p["daily_cap"] += 7
        setup_api.apply_v2(None, {}, p, "live")
        self.assertTrue(schedule_api.review(None, {"threat.actors": ["New"]})["replaces_edits"])
        self.assertTrue(schedule_api.review(None, {"account.name": "New name"})["kept"])

    def test_a_damaged_setup_file_changes_nothing(self):
        self.profile = {"account": "Contoso"}
        for bad in ({"plan": {"version": 2}}, {"plan": {"playbooks": "x"}}, {"plan": {"version": 2, "playbooks": [{}]}}, {"answers": ["x"]}, {"automation": 5}, {"tz_offset_h": "four"}):
            with self.assertRaises(ValueError, msg=bad):
                setup_api.import_setup({"kind": "perception-cockpit-setup", "setup": bad})
            self.assertEqual(self.profile, {"account": "Contoso"})
        setup_api.import_setup({"kind": "perception-cockpit-setup", "setup": {"answers": {}, "plan": schedule.strip(plan())}})
        self.assertTrue(self.profile["automation"]["dry_run"])


class Connections(unittest.TestCase):
    def test_cards_say_what_is_not_answering(self):
        now, up = time.time(), {"last_poll": time.time(), "last_error": None}
        with mock.patch.object(server, "_BORN", now - 7200):
            self.assertEqual(server.connection_cards(up, up, True), [])
            ended = {"last_poll": now - 60, "last_error": "SignInEnded: The Perception sign-in has ended. AADSTS50173"}
            quiet = {"last_poll": now - 3600, "last_error": "HTTPError: 503"}
            cards = server.connection_cards(ended, quiet, True)
            self.assertEqual(len(cards), 2)
            self.assertIn("sign-in has ended", cards[0]["title"])
            self.assertIn("Defender has not answered", cards[1]["title"])
            self.assertEqual(server.connection_cards(up, {"last_poll": now - 120, "last_error": "HTTPError: 503"}, True), [])       # a short hiccup

    def test_a_vault_that_does_not_answer_is_not_somebody_signed_out(self):
        with mock.patch.object(config, "AUTH_MODE", "app"), mock.patch.object(secret_store, "get", side_effect=RuntimeError("Key Vault did not answer")):
            with self.assertRaisesRegex(RuntimeError, "Key Vault"):
                auth._perception()

    def test_the_reason_microsoft_gives_is_passed_on(self):
        body = json.dumps({"error": "invalid_grant", "error_description": "AADSTS50173: The grant has expired. Trace ID: x"}).encode()
        with mock.patch.object(auth.urllib.request, "urlopen", side_effect=urllib.error.HTTPError("u", 400, "Bad", {}, io.BytesIO(body))):
            with self.assertRaisesRegex(auth.SignInEnded, "AADSTS50173"):
                auth._renew({"grant_type": "refresh_token"})

    def test_playbooks_stay_known_while_perception_is_away(self):
        away = mock.Mock(call=mock.Mock(side_effect=MCPError("no")))
        with mock.patch.dict(schedule_api._CONTRACTS, {"t": 0, "v": None}):
            self.assertIs(schedule_api.contracts(away), schedule.STANDARD)
        with mock.patch.dict(schedule_api._CONTRACTS, {"t": 0, "v": [{"uniqueName": "x"}]}):
            self.assertEqual(schedule_api.contracts(away), [{"uniqueName": "x"}])


if __name__ == "__main__":
    unittest.main()
