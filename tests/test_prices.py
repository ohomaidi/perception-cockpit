"""What runs cost: Microsoft's price for each agent, in the cap, the schedule, Today and the weekly summary."""
import json
import re
import unittest
from datetime import timedelta
from pathlib import Path

from cockpit import app_api, prices, schedule, summary
from tests.test_clock import Clock, Simulated

ROOT = Path(__file__).resolve().parent.parent
RECON, INV, THREAT = "Identify attack paths", "Investigate attack", "Protect against a threat"


class Prices(unittest.TestCase):
    def test_every_playbook_has_a_price_and_none_is_free(self):
        for c in schedule.STANDARD:
            self.assertGreater(prices.of_playbook(c["uniqueName"]), 0, c)
            self.assertIn(c["uniqueName"], prices.PLAYBOOK)
        self.assertGreater(prices.of_playbook("something-new"), 50)
        self.assertFalse(prices.listed("something-new") or prices.listed("red-web-pentest"))

    def test_a_playbook_costs_all_its_agents(self):
        self.assertEqual(prices.of_name(THREAT), 237.18)
        self.assertEqual((prices.of_name(INV), prices.of_name("Triage alert"), prices.of_name(RECON)), (5.76, .5, 94.76))

    def test_a_playbook_perception_renamed_keeps_its_price(self):
        plan = {"playbooks": [{"unique": "run-reconnaissance", "playbook": "Map attack paths"}]}
        self.assertEqual(prices.of_name("Map attack paths", plan), 94.76)

    def test_money_reads_well(self):
        self.assertEqual([prices.money(v) for v in (0, .5, 5.76, 6, 63.54, 1030.6)], ["$0", "$0.50", "$5.76", "$6", "$64", "$1,031"])

    def test_no_flat_price_is_left_anywhere(self):
        for f in [*ROOT.glob("cockpit/*.py"), *ROOT.glob("web/core/*.js"), ROOT / "web/app.html", *ROOT.glob("docs/*.md"), ROOT / "deploy/README.md",
                  ROOT / "QUESTIONNAIRE.md", ROOT / "cockpit/onboarding/questionnaire.json"]:
            self.assertFalse(re.search(r"COST_PER_|\$6 a run|used_usd \+ 6", f.read_text()), f.name)


class Spent(Simulated):
    WHEN = {"when": {"days": list(range(7)), "time": "09:00", "every_weeks": 1}}

    def ran(self, unique, agents, done=True, status="succeeded"):
        sid = self.session(unique, [], collected=True)
        self.st.x("UPDATE sessions SET finalized=?, status=? WHERE id=?", (int(done), status, sid))
        for i, a in enumerate(agents):
            self.st.x("INSERT INTO runs(id, session_id, agent, status) VALUES(?,?,?,?)", (f"r{i}", sid, a, status))
        return sid

    def used(self):
        return self.actions.month()["used_usd"]

    def test_a_finished_run_counts_the_agents_that_worked(self):
        self.plan({"investigate-incident": {}}, budget=5000)
        self.at("2026-12-02 12:00")
        self.ran("proactive-protection", ["orchestrator", "threat_intel", "detection"])
        self.assertEqual(self.used(), 78.88)
        self.ran("investigate-incident", ["orchestrator", "investigation", "investigation"])      # asked twice, one report
        self.assertEqual(self.used(), 84.64)

    def test_a_run_still_going_counts_in_full(self):
        self.plan({"investigate-incident": {}}, budget=5000)
        self.at("2026-12-02 12:00")
        self.ran("proactive-protection", ["orchestrator", "threat_intel"], done=False, status="running")
        self.assertEqual(self.used(), 237.18)

    def test_a_failed_run_counts(self):
        self.plan({"investigate-incident": {}}, budget=5000)
        self.at("2026-12-02 12:00")
        self.ran("run-reconnaissance", ["recon"], status="failed")
        self.assertEqual(self.used(), 94.76)

    def test_dear_work_waits_and_cheap_work_carries_on(self):
        self.plan({"run-reconnaissance": {"when": {**self.WHEN["when"], "time": "10:00"}}, "analyze-article": self.WHEN}, budget=98)
        self.run_until("2026-12-04 12:00", step=5)
        names = [p for p, _, _ in self.started]
        self.assertEqual((names.count("run-reconnaissance"), names.count("analyze-article")), (0, 4))
        self.assertLessEqual(self.used(), 98)
        self.assertTrue(all("monthly budget" in r["detail"] for r in self.log("refused")))

    def test_what_no_longer_fits_is_named_everywhere(self):
        self.plan({"run-reconnaissance": self.WHEN, "investigate-incident": {}}, budget=100)
        self.at("2026-12-02 12:00")
        self.ran("prioritize-posture", ["posture"])
        m = self.actions.month()
        self.assertEqual((m["left_usd"], m["held"], m["used_up"]), (36.46, [RECON], False))
        app_api.init(self.st)
        card = next(n for n in app_api.today(self.st, self.mcp)["needs"] if n["kind"] == "budget")
        self.assertIn("no longer fits", card["title"])
        self.assertTrue("$36 is left" in card["text"] and RECON in card["text"], card["text"])
        nxt = app_api._next_runs(schedule.finish(json.loads(json.dumps(self.profile["plan"])), schedule.STANDARD), left=m["left_usd"])
        self.assertEqual(nxt[0]["at"], "2027-01-01 09:00")
        r = self.actions.start("scheduler", RECON, [], "k:1")
        self.assertEqual(r["status"], "refused")
        self.assertIn("costs about $95", r["detail"])
        self.assertEqual(self.actions.start("watchdog", INV, [], "k:2")["status"], "started")
        self.assertEqual(self.actions.start("manual", RECON, [], "k:3")["status"], "started")                # people are never held back

    def test_the_budget_is_used_up_when_nothing_fits(self):
        self.plan({"run-reconnaissance": self.WHEN, "investigate-incident": {}}, budget=100)
        self.at("2026-12-02 12:00")
        self.ran("run-reconnaissance", ["recon"])
        self.assertTrue(self.actions.month()["used_up"])                    # $5.24 left, an investigation costs $5.76

    def test_the_weekly_summary_adds_up_real_prices(self):
        self.plan({"investigate-incident": {}}, budget=5000)
        app_api.init(self.st)
        self.at("2026-12-02 12:00")
        self.ran("run-reconnaissance", ["recon"])
        self.ran("investigate-incident", ["orchestrator", "investigation"])
        w = summary.weekly(self.st, end=Clock.now_ + timedelta(hours=1))
        self.assertEqual(w["kpis"]["cost_usd"], 101)
        self.assertIn("typical price", w["assumptions"])

    def test_computed_prices_are_not_saved(self):
        self.plan({"investigate-incident": {}}, budget=5000)
        self.assertFalse({"price_usd", "price_listed", "cost_per_month_usd"} & set(self.profile["plan"]["playbooks"][0]))


class Fit(unittest.TestCase):
    def test_a_cheap_report_gives_way_last(self):
        p = schedule.suggest({"platform.scu_budget": 1000}, schedule.STANDARD)
        ti = next(e for e in p["playbooks"] if e["unique"] == "analyze-article")
        self.assertTrue(ti["enabled"] and ti["runs_per_week"] >= 1)

    def test_the_estimate_is_the_sum_of_the_playbooks(self):
        p = schedule.suggest({"platform.scu_budget": None}, schedule.STANDARD)
        self.assertAlmostEqual(p["estimate"]["cost_per_month_usd"], sum(e["cost_per_month_usd"] for e in p["playbooks"] if e["status"] == "ready"), delta=1)


if __name__ == "__main__":
    unittest.main()
