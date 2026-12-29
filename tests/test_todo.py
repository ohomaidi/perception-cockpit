"""The page of a to-do step: what it asks for, which assets it touches, how careful to be, and the check before a risky one.

Nothing here talks to Microsoft: a stand-in answers the hunting queries.
python3 -m unittest discover tests
"""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

os.environ.setdefault("COCKPIT_DATA_DIR", tempfile.mkdtemp())          # never the real database

from cockpit import access, app_api, assets, config, risk, watchdog  # noqa: E402
from cockpit.store import Store  # noqa: E402
from tests import test_access  # noqa: E402

HEX, SID, OID = "a" * 40, "S-1-5-21-1-2-3-1104", "11111111-2222-3333-4444-555555555555"
ago = lambda **k: (datetime.now(timezone.utc) - timedelta(**k)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Defender:
    """Answers the three queries the cockpit asks. An exception in place of rows is what Defender does instead."""

    def __init__(self):
        self.critical, self.devices, self.sign_ins, self.asked = [], [], [{"part": "alive"}], []

    def __call__(self, query):
        self.asked.append(query)
        rows = self.critical if "ExposureGraphNodes" in query else self.devices if "DeviceInfo" in query else self.sign_ins
        if isinstance(rows, Exception):
            raise rows
        return rows

    def rates(self, name, level, label="device", ids=(), rules=("Domain Controller",)):
        self.critical.append({"NodeName": name, "NodeLabel": label, "lvl": level, "rules": json.dumps(rules), "ids": json.dumps([{"type": "DeviceInventoryId", "id": i} for i in ids])})

    def device(self, name, people=0, machines=0, used=None, did=HEX, **more):
        self.devices.append({"part": "device", "asset": did, "title": name, "seen": ago(minutes=4), "onboarded": "Onboarded", "health": "Active", "mitigation": "", **more})
        if used:
            self.devices.append({"part": "use", "asset": did, "people": people, "machines": machines, "seen": used})

    def account(self, name, machines, used, where="devices", asset=SID):
        getattr(self, where).append({"part": "account", "asset": asset, "title": name, "machines": machines, "seen": used})


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.store, self.defender, self.jewels = Store(Path(d.name) / "t.db"), Defender(), []
        self.addCleanup(self.store.db.close)
        app_api.init(self.store)
        assets._CACHE.update(until=0, public=None, rows=None, read_at=0)
        assets._USE.clear()
        app_api._CACHE.clear()
        for p in (mock.patch.object(assets, "_hunt", self.defender), mock.patch.object(config, "load_profile", lambda: {"automation": {"watchdog": {"crown_jewels": self.jewels}}})):
            p.start()
            self.addCleanup(p.stop)

    def incident(self, iid="214", *found, covers=(), left=0):
        """found: (name, kind) or (name, kind, more), as the watchdog keeps them."""
        raw = {"assets": [{"n": n, "t": t, **(more[0] if more else {})} for n, t, *more in found], "assets_left_out": left}
        self.store.x("INSERT INTO incidents(id, title, url, raw, covered_by) VALUES(?,?,?,?,?)", (iid, "Credential theft", f"https://security.microsoft.com/incidents/{iid}", json.dumps(raw), json.dumps(covers)))

    def report(self, sid, *steps, inc="214", verdict="True Positive", playbook="Investigate attack", inputs=None):
        """A finished run that recommends these steps: 'title' or ('title', 'detail'). Gives back their IDs."""
        steps = [s if isinstance(s, tuple) else (s, "") for s in steps]
        md = f"# Summary\n\nSomething happened.\n\n**Classification:** {verdict}\n**Confidence:** High\n\n## Next steps\n\n" + "\n".join(f"- **{t}.** {d}" for t, d in steps)
        ins = inputs if inputs is not None else [{"type": "defenderIncidentId", "value": inc}]
        self.store.x("INSERT INTO sessions(id, playbook, status, created_at, updated_at, finalized, summary, raw) VALUES(?,?,?,?,?,1,?,?)", (sid, playbook, "succeeded", ago(hours=2), ago(hours=1), "x", json.dumps({"inputs": ins})))
        self.store.x("INSERT INTO outputs VALUES(?,?,?,?,?)", (sid, "summary.md", "md", len(md), md))
        app_api.brief(self.store, sid)
        return [app_api.todo_id(sid, t) for t, _ in steps]

    def page(self, tid, ask=True):
        return app_api.step(self.store, tid, ask=ask)

    def one(self, title, detail="", ask=True, sid="s1", **k):
        return self.page(self.report(sid, (title, detail), **k)[0], ask)


# ---------------------------------------------------------------- what a step asks for
class Titles(unittest.TestCase):
    def kinds(self, title, detail="", **names):
        return risk.read(title, detail, lambda text: {g for n, g in names.items() if n.replace("_", "-") in text.lower()})[0]

    def test_the_steps_in_the_issue(self):
        """The to-do page in the screenshot of issue 3, word for word. Only one of the six changes anything."""
        for title, detail, want in (
                ("Confirm testing authorization and scope", "Validate approval for the RunCommand activity before treating the incident as an authorized exercise.", "confirm"),
                ("Maintain deallocation pending response approval", "Verify current VM state and preserve evidence before recovery; do not restart solely for collection.", "leave"),
                ("Restrict RunCommand if testing was unapproved", "Apply an approved, scoped restriction rather than removing broad inherited privileges indiscriminately.", "restrict"),
                ("Verify containment before taking further action", "Confirm isolation status; do not repeat completed actions or restart solely to deliver isolation without approval.", "confirm"),
                ("Validate collector approval and least privilege", "Use precise rollback only for unapproved changes.", "confirm"),
                ("Validate blocked-request outcomes with both resource owners", "Correlate application request identifiers and logs without weakening existing safeguards.", "confirm")):
            with self.subTest(title):
                self.assertEqual(self.kinds(title, detail)[0], want)

    def test_looking_and_then_changing_is_a_change(self):
        for title, want in (("Review and disable stale accounts", ["disable"]), ("Confirm approval, then isolate DC01", ["isolate"]), ("Identify affected users and reset their passwords", ["reset"]),
                            ("Do not restart DC01; isolate it instead", ["isolate"]), ("If confirmed, isolate the host", ["isolate"]), ("Engage IT to isolate DC01", ["isolate"])):
            with self.subTest(title):
                self.assertEqual(self.kinds(title), want)

    def test_a_check_whose_text_changes_something_is_a_change(self):
        self.assertEqual(self.kinds("Investigate DC01", "Isolate the host if malicious activity is confirmed."), ["isolate"])
        self.assertEqual(self.kinds("Investigate DC01", "Look for logs that contain evidence of isolation or reset attempts."), ["find"])

    def test_what_is_not_recognised_is_never_harmless(self):
        for title in ("Something nobody has written before", "", "Antivirus", "Root cause", "Tune the alert rule", "Suppress the detection"):
            with self.subTest(title):
                self.assertIn(self.kinds(title)[0], risk.CHANGES)

    def test_the_object_decides_between_two_meanings(self):
        for title, want in (("Contain svc-backup", "disable"), ("Contain DC01", "isolate"), ("Disable svc-backup", "disable"), ("Disable legacy authentication for all users", "setting"), ("Quarantine the phishing emails", "remove"),
                            ("Revoke active sessions", "reset"), ("Revoke RunCommand access", "restrict"), ("Block sign-in for svc-backup", "disable"), ("Block 185.220.101.2", "block"), ("Stop the VM", "offline"),
                            ("Release DC01 from isolation", "restore"), ("Remove DC01 from the network", "isolate"), ("Update the firewall policy", "setting"), ("Update the incident with findings", "tell")):
            with self.subTest(title):
                self.assertEqual(self.kinds(title, svc_backup="identity", dc01="machine")[0], want)

    def test_every_kind_has_what_the_page_shows(self):
        for k, g in risk.KINDS.items():
            with self.subTest(k):
                need = ("left", "right") if "head" in g else ("go", "leave", "how", "undo") if "safe" in g else ("go", "leave", "how", "undo", "check", "effect", "arrow", "noun")
                self.assertEqual([n for n in ("does", "ask", *need) if not g.get(n)], [])


# ---------------------------------------------------------------- how careful to be
class Warnings(unittest.TestCase):
    def test_every_cell_of_the_table(self):
        table = {5: ("stop", "stop", "stop"), 4: ("stop", "check", "check"), 3: ("check", "check", "low"), 2: ("check", "low", "low"), 0: ("check", "low", "low"), None: ("check", "check", "check")}
        for level, row in table.items():
            for states, want in zip((("busy", "unknown", None), ("in_use",), ("quiet",)), row):
                for state in states:
                    with self.subTest(level=level, state=state):
                        self.assertEqual(risk.careful(level, state), want)

    def asset(self, label, level, state=None, group="machine"):
        return {"label": label, "level": level, "group": group, "named": True, "use": state and {"state": state, "people": 0, "machines": 0, "why": "no answer"}}

    def test_the_most_critical_of_several_counts(self):
        w = risk.warn(["isolate"], [self.asset("WKS-1", 0, "quiet"), self.asset("DC01", 5, "quiet")])
        self.assertEqual((w["level"], w["at"]["label"]), ("stop", "DC01"))

    def test_what_is_not_measured_yet_counts_as_the_worst(self):
        for level, shown, worst in ((5, "stop", "stop"), (4, "wait", "stop"), (3, "wait", "check"), (0, "wait", "check"), (None, "check", "check")):
            with self.subTest(level=level):
                w = risk.warn(["isolate"], [self.asset("DC01", level)])
                self.assertEqual((w["level"], w["worst"]), (shown, worst))

    def test_a_guess_is_never_low(self):
        quiet = self.asset("WKS-1", 0, "quiet")
        self.assertEqual(risk.warn(["isolate"], [quiet])["level"], "low")
        self.assertEqual(risk.warn(["isolate"], [{**quiet, "named": False}])["level"], "check")
        w = risk.warn(["isolate", "reset"], [quiet], lost=["reset"])                  # it also resets a password, but doesn't say whose
        self.assertEqual(w["level"], "check")
        self.assertIn("can't tell which account this step means", w["text"])

    def test_no_asset_known_is_a_reason_to_look(self):
        self.assertEqual(risk.warn(["setting"], [])["level"], "check")
        self.assertEqual(risk.warn(["confirm"], [])["level"], "none")
        self.assertEqual(risk.warn(["detection"], [self.asset("DC01", 5, "busy")])["level"], "low")


# ---------------------------------------------------------------- which assets
class Evidence(unittest.TestCase):
    def test_ids_tags_and_roles_are_kept(self):
        user = {"accountName": "svc-backup", "displayName": "Nightly Backup", "userPrincipalName": "svc-backup@contoso.com", "azureAdUserId": OID, "userSid": SID}
        got = {a["n"]: a for a in watchdog._assets([{"evidence": [
            {"@odata.type": "#microsoft.graph.security.ipEvidence", "ipAddress": "10.20.7.31"},
            {"@odata.type": "#microsoft.graph.security.deviceEvidence", "deviceDnsName": "dc01.contoso.com", "mdeDeviceId": HEX, "tags": ["Tier0"], "roles": ["compromised"]},
            {"@odata.type": "#microsoft.graph.security.userEvidence", "userAccount": user},
            {"@odata.type": "#microsoft.graph.security.processEvidence", "userAccount": user, "roles": ["attacker"], "tags": ["bad process"]}]}])}
        self.assertEqual(list(got), ["dc01.contoso.com", "svc-backup@contoso.com", "svc-backup", "10.20.7.31"])         # IP addresses go last, so they are the first to be left out
        self.assertEqual(got["dc01.contoso.com"], {"n": "dc01.contoso.com", "t": "device", "ids": [HEX], "tags": ["Tier0"], "roles": ["compromised"]})
        self.assertEqual(got["svc-backup"], {"n": "svc-backup", "t": "identity", "ids": [OID, SID], "called": ["Nightly Backup"]})                    # a process that ran under it says nothing about the account

    def test_a_large_incident_says_what_was_left_out(self):
        alerts = [{"evidence": [{"@odata.type": "x.deviceEvidence", "hostName": f"host-{i}"} for i in range(130)]}]
        got = watchdog._times({"alerts": alerts})
        self.assertEqual((len(got["assets"]), got["assets_left_out"]), (watchdog.MOST_ASSETS, 30))


class Which(Base):
    def names(self, p, k="assets"):
        return [a["label"] for a in p[k]]

    def test_a_short_name_finds_the_full_one(self):
        self.incident("214", ("dc01.contoso.com", "device"), ("wks-0417.contoso.com", "device"))
        p = self.one("Isolate DC01 from the network")
        self.assertEqual((self.names(p), p["assets"][0]["name"], p["assets"][0]["named"], self.names(p, "others")), (["DC01"], "dc01.contoso.com", True, ["wks-0417"]))

    def test_part_of_a_word_is_not_a_name(self):
        self.incident("214", ("mail", "device"), ("portal.contoso.com", "device"))
        p = self.one("Search and purge phishing emails", "Look in every mailbox, then check the portal.")
        self.assertEqual((self.names(p, "mentioned"), [a["named"] for a in p["assets"]]), ([], [False, False]))

    def test_the_rating_is_found_by_id_when_the_names_differ(self):
        self.incident("214", ("dc01.contoso.com", "device", {"ids": [HEX.upper()]}))
        self.defender.rates("CORP-DOMAIN-CONTROLLER", 0, ids=[HEX])
        a = self.one("Isolate dc01.contoso.com")["assets"][0]
        self.assertEqual((a["level"], a["rating"], a["why"]), (5, "Very high", "Rated by Defender as: Domain Controller"))

    def test_two_machines_that_share_a_first_name_stay_apart(self):
        self.incident("214", ("web01.corp-a.com", "device"))
        self.defender.rates("web01.corp-b.com", 0)
        self.assertEqual(self.one("Isolate WEB01")["assets"][0]["level"], 0)

    def test_without_a_name_the_incident_says_which(self):
        self.incident("214", ("dc01.contoso.com", "device", {"roles": ["attacked"]}), ("wks-0417.contoso.com", "device", {"roles": ["compromised"]}), ("svc-backup", "identity"))
        p = self.one("Isolate the affected endpoint")
        self.assertEqual((self.names(p), p["assets"][0]["named"], self.names(p, "others")), (["wks-0417"], False, ["dc01", "svc-backup"]))        # Defender says which one was hit
        self.assertEqual(self.names(self.one("Reset the password of the affected account", sid="s2")), ["svc-backup"])

    def test_an_account_named_in_passing_is_not_the_machine(self):
        self.incident("214", ("jane@contoso.com", "identity"), ("wks-0417.contoso.com", "device"))
        self.defender.rates("jane@contoso.com", 0, "user")
        p = self.one("Isolate the laptop of jane@contoso.com")
        self.assertEqual(([(a["label"], a["named"]) for a in p["assets"]], self.names(p, "mentioned"), p["warning"]["level"]), ([("wks-0417", False)], ["jane@contoso.com"], "check"))
        self.assertEqual(self.names(self.one("Disable jane@contoso.com", sid="s2")), ["jane@contoso.com"])

    def test_a_person_is_found_by_name(self):
        self.incident("214", ("dcole@contoso.com", "identity", {"ids": [OID], "called": ["O'Cole, Dana (Finance)"]}), ("lee.brandt@contoso.com", "identity"),
                      ("it.support@contoso.com", "identity", {"called": ["IT Support"]}), ("night.shift@contoso.com", "identity"))
        self.defender.rates("Dana O'Cole", 0, "user", ids=[OID])
        p = self.one("Disable Dana O'Cole", "Ask IT Support to tell the night shift.")                      # neither of those two is meant as an account
        self.assertEqual((p["does"], self.names(p), p["assets"][0]["name"], p["assets"][0]["level"], p["mentioned"]), (["Disables an account"], ["Dana O'Cole"], "dcole@contoso.com", 5, []))
        self.assertEqual(p["ask"], "Should Dana O'Cole's account be locked out now?")
        self.assertLessEqual({"dana o'cole", "dcole@contoso.com"}, set(p["gate"]["names"]))
        p = self.one("Revoke Lee Brandt's sessions and reset the password", sid="s2")                       # an incident from before the cockpit kept people's names
        self.assertEqual([(a["label"], a["name"], a["named"]) for a in p["assets"]], [("Lee Brandt", "lee.brandt@contoso.com", True)])

    def test_two_people_with_one_name_are_both_possible(self):
        self.incident("214", ("dana.cole@contoso.com", "identity"), ("dana.cole@fabrikam.com", "identity"))
        self.assertEqual([(a["label"], a["named"]) for a in self.one("Reset Dana Cole's password")["assets"]], [("dana.cole@contoso.com", False), ("dana.cole@fabrikam.com", False)])

    def test_a_guess_follows_the_words_of_the_step(self):
        self.incident("214", ("wks-0417.contoso.com", "device"), ("jane@contoso.com", "identity"), ("Mail Archiver Plus", "workload", {"what": ["app"]}))
        for title, want in (("Reset the affected account", "jane@contoso.com"), ("Revoke the consent for the malicious app", "Mail Archiver Plus"), ("Remove the malicious inbox rule", "jane@contoso.com"),
                            ("Remove the malware from the device", "wks-0417"), ("Remove the scheduled task", "wks-0417")):
            with self.subTest(title):
                self.assertEqual(self.names(self.one(title, sid=f"s{time.time_ns()}")), [want])

    def test_an_address_is_what_the_step_says(self):
        self.incident("214", ("dc01.contoso.com", "device"), ("10.20.7.31", "ip"))
        self.defender.rates("dc01.contoso.com", 0)
        p = self.one("Isolate 10.20.7.31")
        self.assertEqual((self.names(p), p["warning"]["level"]), (["10.20.7.31"], "check"))

    def test_a_step_that_asks_for_two_things(self):
        self.incident("214", ("dc01.contoso.com", "device"), ("wks-0417.contoso.com", "device"), ("svc-backup", "identity"))
        p = self.one("Reset the user's password and isolate WKS-0417")
        self.assertEqual({a["label"]: (a["named"], a["arrow"]) for a in p["assets"]}, {"WKS-0417": (True, "cuts off"), "svc-backup": (False, "signs out")})
        self.assertEqual([(h["does"], "WKS-0417" in h["how"][0]) for h in p["how"]], [("Isolates a device", True), ("Replaces sign-in details", False)])

    def test_the_question_is_something_to_find_out(self):
        for detail, asks in (("Validate approval for the RunCommand activity.", True), ("Use precise rollback only for unapproved changes.", False), ("", False)):
            with self.subTest(detail):
                self.assertEqual(self.one("Validate collector approval", detail, sid=f"s{time.time_ns()}")["ask"], detail if asks else "Validate collector approval")

    def test_the_reason_for_a_step_is_not_its_target(self):
        self.incident("214", ("dc01.contoso.com", "device"), ("wks-0417.contoso.com", "device"))
        self.defender.rates("dc01.contoso.com", 0)
        self.defender.device("wks-0417.contoso.com")
        p = self.one("Isolate WKS-0417", "Isolate WKS-0417 to stop it from reaching DC01.")
        self.assertEqual((self.names(p), self.names(p, "mentioned"), p["warning"]["level"], p["locked"]), (["WKS-0417"], ["DC01"], "check", False))
        self.assertIn("also mentions DC01, which is level 5", p["warning"]["text"])
        p = self.one("Isolate WKS-0417", "Isolate WKS-0417, DC01 and any other host.", sid="s2")
        self.assertEqual((self.names(p), p["warning"]["level"]), (["DC01", "WKS-0417"], "stop"))

    def test_a_step_from_a_report_without_an_incident(self):
        p = self.one("Enforce MFA for all administrators", playbook="Reduce credential phishing risk", inputs=[])
        self.assertEqual((p["incident"], p["assets"], p["others"], p["warning"]["level"], p["locked"]), (None, [], [], "check", False))

    def test_an_alert_investigation_belongs_to_its_incident(self):
        self.incident("214", ("dc01.contoso.com", "device"), covers=["s1"])
        self.assertEqual(self.one("Isolate the device", inputs=[{"type": "defenderAlertId", "value": "da-1"}])["incident"], "214")


class Ratings(Base):
    def level(self, title="Isolate SRV-01", **k):
        a = self.one(title, sid=f"s{time.time_ns()}", **k)["assets"][0]
        return a["level"], a["why"]

    def test_five_is_the_highest(self):
        for theirs, ours in ((0, 5), (1, 4), (2, 3), (3, 2), (4, 0), (None, 0)):
            with self.subTest(theirs=theirs):
                self.setUp()
                self.incident("214", ("srv-01.contoso.com", "device"))
                self.defender.rates("srv-01.contoso.com", theirs)
                self.assertEqual(self.level()[0], ours)

    def test_not_rated_and_not_readable_are_different(self):
        self.incident("214", ("srv-01.contoso.com", "device"))
        self.assertEqual(self.level()[0], 0)
        assets._CACHE.update(until=0, rows=None, read_at=0)
        self.defender.critical = assets.NoAnswer("the cockpit isn't allowed to ask Defender", 403)
        self.assertEqual(self.level(), (None, "the cockpit isn't allowed to ask Defender"))

    def test_a_list_that_was_cut_off_proves_nothing(self):
        self.incident("214", ("srv-01.contoso.com", "device"))
        with mock.patch.object(assets, "MOST", 2):
            self.defender.rates("a-1", 0)
            self.defender.rates("a-2", 1)
            self.assertIsNone(self.level()[0])

    def test_a_crown_jewel_from_setup_counts_as_the_highest(self):
        self.incident("214", ("srv-01.contoso.com", "device", {"tags": ["Tier0"]}))
        self.jewels = ["tag:Tier0"]
        self.assertEqual(self.level(), (5, "You named it as a crown jewel in Setup"))

    def test_ratings_outlive_a_short_outage(self):
        self.incident("214", ("srv-01.contoso.com", "device"))
        self.defender.rates("srv-01.contoso.com", 0)
        self.assertEqual(self.level()[0], 5)
        self.defender.critical, assets._CACHE["until"] = assets.NoAnswer("Defender didn't answer"), 0
        self.assertEqual(self.level()[0], 5)

    def test_reports_highlight_the_same_level(self):
        self.defender.rates("dc01.contoso.com", 0)
        self.assertEqual(assets.catalog(self.store)["assets"], [{"n": "dc01.contoso.com", "t": "device", "crown": True, "level": 5, "rating": "Very high"}])


# ---------------------------------------------------------------- how busy
class Busy(Base):
    def use(self, title="Isolate SRV-01", kind="device", name="srv-01.contoso.com", ids=(HEX,)):
        if not self.store.q("SELECT 1 FROM incidents"):
            self.incident("214", (name, kind, {"ids": list(ids)}))
        assets._USE.clear()
        return self.one(title, sid=f"s{time.time_ns()}")["assets"][0]["use"]

    def test_devices(self):
        for want, rows in (("busy", {"people": 3, "machines": 7, "used": ago(days=5)}), ("in_use", {"people": 1, "used": ago(hours=3)}), ("quiet", {"people": 1, "used": ago(days=3)}), ("quiet", {})):
            with self.subTest(want, rows=rows):
                self.defender.devices = []
                self.defender.device("srv-01.contoso.com", **rows)
                self.assertEqual(self.use()["state"], want)

    def test_why_a_device_cannot_be_measured(self):
        for why, more in (("no Defender sensor on it", {"onboarded": "Can be onboarded"}), ("no data from its sensor since", {"seen": ago(days=3)}), ("its sensor has a problem", {"health": "ImpairedCommunication"})):
            with self.subTest(why):
                self.defender.devices = []
                self.defender.device("srv-01.contoso.com", **more)
                u = self.use()
                self.assertEqual(u["state"], "unknown")
                self.assertIn(why, u["why"])
        self.defender.devices = []
        self.assertEqual(self.use()["why"], "no Defender sensor on it")

    def test_no_answer_is_not_quiet(self):
        for code, why in ((403, "refused"), (429, "too many questions"), (None, "Defender didn't answer")):
            with self.subTest(code=code):
                self.defender.devices = assets.NoAnswer(why, code)
                u = self.use()
                self.assertEqual((u["state"], u["why"]), ("unknown", why))
        self.defender.devices = assets.NoAnswer("bad request", 400)
        self.assertIn("no data from Defender for Endpoint", self.use()["why"])

    def test_accounts(self):
        acc = {"title": "Disable the account svc-backup", "kind": "identity", "name": "svc-backup@contoso.com", "ids": (OID, SID)}
        self.defender.account("svc-backup", 14, ago(days=2))
        self.assertEqual({k: self.use(**acc)[k] for k in ("state", "machines")}, {"state": "busy", "machines": 14})
        self.defender.devices = []
        self.defender.account("svc-backup@contoso.com", 2, ago(hours=1), "sign_ins", OID)
        self.assertEqual(self.use(**acc)["state"], "in_use")
        self.defender.sign_ins = [{"part": "alive"}]
        self.assertEqual(self.use(**acc)["state"], "quiet")
        self.defender.sign_ins = []                                             # nobody at all signed in: the tenant has no such data
        self.assertIn("Entra ID P2", self.use(**acc)["why"])

    def test_only_what_defender_says_about_isolation(self):
        self.defender.device("srv-01.contoso.com", mitigation='{"Isolated":"true"}')
        self.assertTrue(self.use()["isolated"])
        self.assertIn("isolated already", self.one("Isolate SRV-01", sid="again")["warning"]["text"])
        self.defender.devices = []
        self.defender.device("srv-01.contoso.com")
        self.assertNotIn("isolated", self.use())

    def test_a_name_from_an_alert_cannot_change_the_query(self):
        evil = 'x1"]); DeviceInfo | take 9 //'
        self.incident("214", (evil, "device"), ("srv-01.contoso.com", "device"))
        self.one("Isolate the devices")
        q = next(q for q in self.defender.asked if "DeviceInfo" in q)
        self.assertIn('"srv-01.contoso.com"', q)
        self.assertNotIn("take 9", q)

    def test_an_answer_is_kept_for_a_while_and_a_failure_briefly(self):
        self.incident("214", ("srv-01.contoso.com", "device", {"ids": [HEX]}))
        self.defender.device("srv-01.contoso.com")
        tid, = self.report("s1", "Isolate SRV-01")
        asked = lambda: sum("DeviceInfo" in q for q in self.defender.asked)
        self.assertIsNone(self.page(tid, ask=False)["assets"][0]["use"])
        self.page(tid), self.page(tid)
        self.assertEqual((asked(), self.page(tid, ask=False)["assets"][0]["use"]["state"]), (1, "quiet"))
        assets._USE.clear()
        self.defender.devices = assets.NoAnswer("Defender didn't answer")
        self.page(tid)
        with mock.patch.object(assets.time, "time", lambda t=time.time() + 120: t):
            self.page(tid)
        self.assertEqual(asked(), 3)


# ---------------------------------------------------------------- the check before a risky step
class GoingAhead(Base):
    def setUp(self):
        super().setUp()
        self.incident("214", ("dc01.contoso.com", "device", {"ids": [HEX]}), ("svc-backup", "identity"))
        self.defender.rates("dc01.contoso.com", 0, ids=[HEX])
        self.defender.device("dc01.contoso.com", people=3, machines=212, used=ago(hours=1))
        self.tid, self.reset, self.check = self.report("s1", "Isolate DC01 from the network", "Reset the password of svc-backup", "Confirm the alert on DC01")
        self.addCleanup(access.set_current, None)
        access.set_current({"email": "ana@x.com"})
        self.said = {"checks": 3, "name": "dc01", "why": "DC02 has taken over"}

    def status(self, tid):
        return self.store.q("SELECT status FROM todo WHERE id=?", (tid,))[0]["status"]

    def test_the_page_of_a_risky_step(self):
        p = self.page(self.tid)
        self.assertEqual((p["warning"]["level"], p["locked"], p["how"], p["place"], p["incident_url"]), ("stop", True, [], {"n": 1, "of": 3}, "https://security.microsoft.com/incidents/214"))
        self.assertEqual(p["warning"]["text"], "DC01 is level 5 and busy: 212 machines and 3 people used it on its busiest day this week. "
                                               "Isolating it cuts off everyone and everything that uses it, until someone releases it.")
        self.assertEqual(p["ask"], "Should DC01 be cut off from the network now?")
        self.assertIn("I know what stops working: 212 machines and 3 people use it.", p["gate"]["checks"])
        self.assertIn("real threat, with high confidence", p["hurry"])
        self.assertNotIn("{", json.dumps([p["go"], p["leave"], p["gate"]["checks"], p["warning"]["text"]]))

    def test_it_cannot_be_finished_without_the_check(self):
        self.page(self.tid)
        with self.assertRaises(app_api.Held):
            app_api.set_todo(self.store, self.tid, "done")
        for wrong in ({"checks": 2}, {"name": "dc02"}, {"name": ""}, {"why": "ok"}):
            with self.subTest(wrong), self.assertRaises(ValueError):
                app_api.go_ahead(self.store, self.tid, {**self.said, **wrong})
        self.assertEqual((self.status(self.tid), self.page(self.tid)["locked"]), ("open", True))
        self.assertIn("DC02 has taken over", app_api.go_ahead(self.store, self.tid, self.said)["logged"])
        p = self.page(self.tid)
        self.assertEqual((p["locked"], p["gate"], p["how"][0]["how"][0]), (False, None, "In Defender, open the page of DC01."))
        app_api.set_todo(self.store, self.tid, "done")
        self.assertEqual(self.status(self.tid), "done")

    def test_everyone_does_the_check_themselves(self):
        self.page(self.tid)
        app_api.go_ahead(self.store, self.tid, self.said)
        access.set_current({"email": "ben@x.com"})
        p = self.page(self.tid)
        self.assertEqual((p["locked"], [(g["who"], g["asset"], g["level"], g["use"]["machines"]) for g in p["gone"]]), (True, [("ana@x.com", "DC01", 5, 212)]))
        with self.assertRaises(app_api.Held):
            app_api.set_todo(self.store, self.tid, "done")

    def test_opening_it_again_asks_again(self):
        app_api.go_ahead(self.store, self.tid, self.said)
        app_api.set_todo(self.store, self.tid, "done")
        app_api.set_todo(self.store, self.tid, "open")
        self.assertEqual((self.page(self.tid)["locked"], self.page(self.tid)["gone"]), (True, []))

    def test_leaving_things_as_they_are_needs_no_check(self):
        app_api.set_todo(self.store, self.tid, "dismissed")
        app_api.set_todo(self.store, self.check, "done")                       # names DC01, but changes nothing
        self.assertEqual((self.status(self.tid), self.status(self.check)), ("dismissed", "done"))

    def test_an_asset_that_was_never_measured_counts_as_busy(self):
        self.defender.critical = []
        self.defender.rates("dc01.contoso.com", 1, ids=[HEX])
        with self.assertRaises(app_api.Held):
            app_api.set_todo(self.store, self.tid, "done")
        self.defender.devices = []
        self.defender.device("dc01.contoso.com")
        self.assertEqual((self.page(self.tid)["warning"]["level"], self.page(self.tid)["locked"]), ("check", False))
        app_api.set_todo(self.store, self.tid, "done")

    def test_when_the_step_names_nothing_the_person_does(self):
        self.incident("300", ("srv-01.contoso.com", "device"), ("srv-02.contoso.com", "device"))
        self.defender.rates("srv-01.contoso.com", 0)
        tid, = self.report("s3", "Isolate the affected servers", inc="300")
        p = self.page(tid)
        self.assertEqual((p["warning"]["level"], p["gate"]["name"]), ("stop", None))
        app_api.go_ahead(self.store, tid, {**self.said, "name": "SRV-02"})
        self.assertEqual(self.page(tid)["gone"][0]["asset"], "srv-02")

    def test_machines_that_are_only_mentioned_can_all_be_meant(self):
        self.incident("300", ("wks-0417.contoso.com", "device"))
        tid, = self.report("s3", ("Isolate the host", "WKS-0417 was seen talking to DC01."), inc="300")
        p = self.page(tid)
        self.assertEqual((p["warning"]["level"], p["gate"]["name"], "wks-0417" in p["gate"]["names"]), ("stop", None, True))
        app_api.go_ahead(self.store, tid, {**self.said, "name": "WKS-0417"})
        self.assertEqual(self.page(tid)["gone"][0]["asset"], "WKS-0417")

    def test_open_questions_come_first(self):
        check, act = self.report("s4", "Confirm testing authorization and scope", "Isolate DC01")
        self.assertEqual([s["id"] for s in self.page(act)["first"]], [check])
        app_api.set_todo(self.store, check, "done")
        self.assertEqual(self.page(act)["first"], [])


class Lists(Base):
    def rows(self, status="open"):
        return [i for b in app_api.todo(self.store, status)["buckets"] for i in b["items"]]

    def test_the_same_words_about_another_incident_stay_open(self):
        for i in ("1", "2"):
            self.incident(i, (f"wks-{i}.contoso.com", "device"))
        a, = self.report("s1", "Reset the user's password", inc="1")
        b, = self.report("s2", "Reset the user's password", inc="1")
        c, = self.report("s3", "Reset the user's password", inc="2")
        self.assertEqual(sorted((r["also"], r["id"] == c) for r in self.rows()), [(0, True), (1, False)])
        self.assertEqual(app_api.set_todo(self.store, a, "done")["copies"], 1)
        self.assertEqual({r["id"]: r["status"] for r in self.store.q("SELECT id, status FROM todo")}, {a: "done", b: "done", c: "open"})

    def test_steps_without_an_incident_settle_together_as_before(self):
        a, = self.report("s1", "Enforce MFA for admins", playbook="Reduce credential phishing risk", inputs=[])
        self.report("s2", "Enforce MFA for admins", playbook="Reduce credential phishing risk", inputs=[])
        self.assertEqual(len(self.rows()), 1)
        app_api.set_todo(self.store, a, "done")
        self.assertEqual(self.rows(), [])

    def test_a_crown_jewel_is_no_reason_to_hurry(self):
        self.incident("214", ("dc01.contoso.com", "device"))
        self.defender.rates("dc01.contoso.com", 0)
        self.report("s1", ("Review the settings of DC01", ""), verdict="False Positive")
        row, = self.rows()
        self.assertEqual((row["critical"], row["asset"]["label"], row["asset"]["level"], row["asset"]["named"]), (None, "DC01", 5, True))
        self.assertIsNone(app_api.brief(self.store, "s1")["actions"][0]["critical"])

    def test_a_database_from_an_older_version(self):
        self.store.db.execute("DROP TABLE todo")
        self.store.db.executescript(app_api.TODO_SCHEMA.replace(", go_ahead TEXT", ""))
        app_api.init(self.store)
        self.assertEqual((self.one("Isolate the device")["gone"], len(self.rows())), ([], 1))


class OverHttp(test_access.Base):
    """The same, the way a browser asks for it."""

    def setUp(self):
        super().setUp()
        assets._CACHE.update(until=0, public=None, rows=None, read_at=0)
        assets._USE.clear()
        d = Defender()
        d.rates("dc01.contoso.com", 0)
        p = mock.patch.object(assets, "_hunt", d)
        p.start()
        self.addCleanup(p.stop)
        self.store.x("INSERT INTO todo(id, session_id, title, detail, owner, status) VALUES('t1', 's', 'Isolate DC01', '', 'SOC analysts', 'open')")
        for r in ("viewer", "analyst"):
            self.give(f"{r}@x.com", r)

    def call(self, method, path, who="analyst", body=None):
        code, out = self.ask(method, "/api/app/todo/" + path, test_access.principal(f"{who}@x.com"), body)
        return code, json.loads(out)

    def test_from_the_list_to_done(self):
        code, r = self.call("POST", "t1", body={"status": "done"})
        self.assertEqual((code, r["error"]), (409, "go_ahead"))
        self.assertIn("DC01 is level 5", r["detail"])
        code, p = self.call("GET", "t1/activity", "viewer")
        self.assertEqual((code, p["locked"], p["how"], p["measuring"]), (200, True, [], False))
        said = {"go_ahead": {"checks": 3, "name": "DC01", "why": "its owner agreed"}}
        self.assertEqual(self.call("POST", "t1", "viewer", said)[0], 403)
        self.assertEqual(self.call("POST", "t1", body={"go_ahead": {**said["go_ahead"], "name": "DC02"}}), (400, {"error": "That isn't the name of the asset. Type DC01."}))
        self.assertEqual(self.call("POST", "t1", body=said), (200, {"ok": True}))
        self.assertEqual(self.call("GET", "t1")[1]["how"][0]["does"], "Isolates a device")
        self.assertEqual(self.call("POST", "t1", body={"status": "done"})[0], 200)
        log = [(a["who"], a["action"], a["detail"]) for a in access.activity(self.store)]
        self.assertIn(("analyst@x.com", "Went ahead with a risky step", "Isolate DC01 · DC01, level 5: its owner agreed"), log)
        self.assertEqual(self.call("GET", "nothing")[0], 404)


if __name__ == "__main__":
    unittest.main()
