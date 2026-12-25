"""Updates: finding a version, who may install it, every way Azure can refuse, and going back when a version does not start.

Azure is played by FakeAzure below. python3 -m unittest discover tests
"""
import io
import json
import os
import time
import urllib.error
from types import SimpleNamespace
from unittest import mock

from tests.test_access import Base, principal

from cockpit import access, bootstrap, config, updates

RID = "/subscriptions/sub-1/resourceGroups/rg-cockpit/providers/Microsoft.App/containerApps/cockpit-app"
IMG = updates.IMAGE


class FakeAzure:
    """One container app. starts: what becomes of a new revision: ready, failed, never, or refused at creation."""

    def __init__(self, image=IMG + ":latest", starts="ready"):
        self.image, self.starts, self.n, self.ready, self.patches, self.deny = image, starts, 1, 1, [], {}
        self.containers = [{"name": "cockpit", "image": image, "env": [{"name": "A", "value": "1"}]}, {"name": "side", "image": "other/thing:1"}]

    def __call__(self, method, url, token=None, body=None, **k):
        assert token == "mi", "Azure is only ever called as the cockpit's identity"
        path = url.split("https://management.azure.com", 1)[1].split("?")[0]
        if method in self.deny:
            code, err = self.deny[method]
            return code, {"error": {"code": err, "message": err + " (from Azure)"}}
        if method == "PATCH":
            self.patches.append(body)
            self.containers = body["properties"]["template"]["containers"]
            if self.starts != "uncreated":
                self.n += 1
                if self.starts == "ready":
                    self.ready = self.n
            return 202, {}
        if "/revisions/" in path:
            return 200, {"properties": {"provisioningState": "Failed" if self.starts == "failed" else "Provisioning", "provisioningError": "no such image"}}
        return 200, {"properties": {"provisioningState": "Failed" if self.starts == "uncreated" and self.patches else "Succeeded", "latestRevisionName": f"r{self.n}", "latestReadyRevisionName": f"r{self.ready}",
                                    "configuration": {"secrets": [{"name": "client-secret"}]}, "template": {"containers": self.containers, "revisionSuffix": "v1", "scale": {"maxReplicas": 1}}}}


def release(v, *notes):
    return {"version": v, "date": "2027-01-05", "notes": list(notes) or [f"Better in {v}"]}


class Updates(Base):
    offline = False

    def setUp(self):
        super().setUp()
        self.azure, self.feed, self.backups = FakeAzure(), [release("9.1.0"), release("9.0.0"), release("0.0.1")], []
        self.thread = mock.Mock()                    # the watching is run by hand in the tests that need it
        ticks = iter(range(0, 10 ** 6, 60))          # a minute passes at every look
        self.clock = SimpleNamespace(time=time.time, sleep=lambda s: None, monotonic=lambda: next(ticks))
        updates.STATE.clear()
        updates.STATE["phase"] = "idle"
        updates.FOUND.update(at=0.0, releases=None, error=None)
        for p in (mock.patch.dict(config.ENV, {"COCKPIT_ARM_APP_ID": RID}), mock.patch.dict(os.environ, {"AZURE_CLIENT_ID": "id-1"}),
                  mock.patch.object(bootstrap, "_req", lambda *a, **k: self.azure(*a, **k)), mock.patch.object(bootstrap, "_mi", lambda r: "mi"),
                  mock.patch.object(updates.urllib.request, "urlopen", self.github), mock.patch.object(updates, "time", self.clock), mock.patch.object(updates, "threading", SimpleNamespace(Thread=self.thread)),
                  mock.patch.object(self.store, "backup", lambda: self.backups.append(self.store.frozen))):
            p.start()
            self.addCleanup(p.stop)
        for r in access.ROLES:
            self.store.x("INSERT INTO people(email,name,role,active,source,last_seen) VALUES(?,?,?,1,'people','2026-12-01')", (f"{r}@x.com", r.title() + " Person", r))
        self.store.meta("access:claimed", "1")

    def github(self, req, timeout=None):
        self.assertEqual(req.full_url, updates.FEED)
        if isinstance(self.feed, Exception):
            raise self.feed
        return io.BytesIO(self.feed if isinstance(self.feed, bytes) else json.dumps(self.feed).encode())

    def as_(self, role, method, path, body=None):
        code, b = self.ask(method, path, principal(f"{role}@x.com"), body)
        return code, json.loads(b)

    def install(self, role="admin", version="9.1.0"):
        return self.as_(role, "POST", "/api/updates/install", {"version": version})

    def log(self):
        return [a["action"] for a in access.activity(self.store)]

    # ---- finding
    def test_finds_newer_versions_newest_first(self):
        self.feed = [release("9.2.0"), release("9.10.0"), release("0.0.1"), {"version": "9.9.9; rm -rf /"}, {"version": "latest"}]
        code, d = self.as_("viewer", "POST", "/api/updates/check")
        self.assertEqual((code, d["latest"], [r["version"] for r in d["new"]]), (200, "9.10.0", ["9.10.0", "9.2.0"]))

    def test_nothing_newer(self):
        self.feed = [release(updates.VERSION), release("0.0.1")]
        d = self.as_("viewer", "POST", "/api/updates/check")[1]
        self.assertEqual((d["latest"], d["error"], d["version"]), (None, None, updates.VERSION))
        self.assertEqual(self.install()[1]["title"], "This is already the latest version")

    def test_a_failed_look_is_never_called_up_to_date(self):
        for bad, words in ((urllib.error.HTTPError("u", 404, "", {}, None), "No version has been published"), (urllib.error.HTTPError("u", 503, "", {}, None), "503"),
                           (urllib.error.URLError("blocked"), "github.com"), (TimeoutError(), "github.com"), (b"<html>", "could not be read"), (b"{}", "could not be read"), (b"[1]", "could not be read")):
            with self.subTest(words):
                updates.FOUND.update(at=0.0, releases=None, error=None)
                self.feed = bad
                self.assertIn(words, self.as_("viewer", "POST", "/api/updates/check")[1]["error"])
                code, d = self.install()
                self.assertEqual((code, d["title"]), (502, "The latest version could not be found"))
                self.assertEqual(self.azure.patches, [])

    def test_looks_rarely(self):
        updates.check()
        self.feed = AssertionError("looked again")
        updates.check()
        self.as_("viewer", "POST", "/api/updates/check")

    # ---- who may
    def test_only_an_admin_can_install(self):
        updates.check()
        for role in ("viewer", "analyst"):
            code, d = self.install(role)
            self.assertEqual((code, d["title"]), (403, "You don't have permission to install updates"))
            self.assertIn(f"Your role is {role.title()}.", d["detail"])
            self.assertIn("Ask Admin Person.", d["detail"])
            self.assertNotIn("command", d)
        self.assertEqual(self.azure.patches, [])
        self.assertEqual(self.log().count("Was refused"), 2)
        self.assertEqual(self.ask("POST", "/api/updates/install", {}, {"version": "9.1.0"})[0], 401)
        self.assertEqual(self.ask("POST", "/api/updates/install", principal("new@x.com"), {"version": "9.1.0"})[0], 403)
        self.assertEqual(self.ask("POST", "/api/updates/install", {**principal("admin@x.com"), "X-Cockpit": "0"}, {})[0], 403)
        self.assertEqual(self.install()[0], 202)

    def test_a_role_taken_away_counts_at_once(self):
        updates.check()
        self.store.x("UPDATE people SET role='viewer' WHERE email='admin@x.com'")
        self.assertEqual(self.install()[0], 403)

    # ---- installing
    def test_installs_only_the_image(self):
        code, d = self.install()
        self.assertEqual((code, d), (202, {"ok": True, "to": "9.1.0"}))
        sent = self.azure.patches[0]
        self.assertEqual(list(sent["properties"]), ["template"])             # secrets and sign-in settings are not touched
        t = sent["properties"]["template"]
        self.assertEqual([c["image"] for c in t["containers"]], [IMG + ":9.1.0", "other/thing:1"])
        self.assertEqual((t["containers"][0]["env"], t["scale"], t["revisionSuffix"]), ([{"name": "A", "value": "1"}], {"maxReplicas": 1}, None))
        self.assertEqual(self.backups[-1:], [False])                          # saved first, then frozen
        self.assertTrue(self.store.frozen)
        self.assertIn("Started an update", self.log())

    def test_nothing_is_lost_or_started_twice_during_the_switch(self):
        self.install()
        code, d = self.as_("admin", "POST", "/api/app/mode", {"mode": "live"})
        self.assertEqual((code, d["error"]), (503, "updating"))
        self.assertTrue(self.profile["automation"]["dry_run"])
        ran = []
        updates.unless_updating(lambda: ran.append(1))()
        self.assertEqual(ran, [])
        code, d = self.install()
        self.assertEqual((code, d["kind"]), (409, "busy"))
        self.assertIn("admin@x.com", d["detail"])
        self.assertEqual(len(self.azure.patches), 1)
        self.assertEqual(self.as_("viewer", "GET", "/api/updates")[1]["state"]["phase"], "starting")

    def test_the_version_you_read_about_is_the_one_installed(self):
        code, d = self.install(version="9.0.0")
        self.assertEqual((code, d["kind"], self.azure.patches), (409, "changed", []))

    def test_outside_azure(self):
        with mock.patch.dict(config.ENV, {"COCKPIT_ARM_APP_ID": ""}):
            self.assertEqual(self.install()[1]["kind"], "local")
            self.assertFalse(self.as_("admin", "GET", "/api/updates")[1]["in_azure"])

    # ---- Azure says no
    def test_every_refusal_says_what_to_do_and_changes_nothing(self):
        for method, code, err, kind, words in (("GET", 403, "AuthorizationFailed", "azure_role", "Contributor role on the resource group rg-cockpit"), ("PATCH", 403, "LinkedAuthorizationFailed", "azure_role", "Contributor"),
                                               ("PATCH", 401, "InvalidAuthenticationToken", "azure_role", "Contributor"), ("PATCH", 403, "RequestDisallowedByPolicy", "policy", "Azure Policy"),
                                               ("PATCH", 409, "ScopeLocked", "lock", "has a lock"), ("PATCH", 409, "ContainerAppOperationInProgress", "azure", "from Azure")):
            with self.subTest(f"{method} {err}"):
                self.azure = FakeAzure()
                self.azure.deny = {method: (code, err)}
                c, d = self.install()
                self.assertEqual(d["kind"], kind)
                self.assertGreaterEqual(c, 400)
                self.assertIn(words, d["detail"])
                self.assertIn("Nothing was changed", d["detail"])
                self.assertEqual((updates.busy(), self.store.frozen, self.azure.patches), (False, False, []))
                if kind == "azure_role":
                    self.assertEqual(d["command"], "az role assignment create --assignee id-1 --role Contributor --scope /subscriptions/sub-1/resourceGroups/rg-cockpit")
        self.assertEqual(self.log().count("The update did not start"), 6)
        self.azure = FakeAzure()
        self.assertEqual(self.install()[0], 202)                              # and it works once it is fixed

    def test_other_reasons(self):
        self.azure = FakeAzure(image="contoso.azurecr.io/cockpit:1")
        self.assertEqual(self.install()[1]["kind"], "image")
        self.azure = FakeAzure()
        with mock.patch.object(bootstrap, "_mi", side_effect=TypeError("no identity")):
            self.assertEqual(self.install()[1]["kind"], "identity")
        with mock.patch.object(bootstrap, "_req", side_effect=urllib.error.URLError("down")):
            self.assertEqual(self.install()[1]["kind"], "network")
        with mock.patch.object(self.store, "backup", side_effect=OSError("share")):
            self.assertEqual(self.install()[1]["kind"], "data")
        self.assertEqual((updates.busy(), self.store.frozen, self.azure.patches), (False, False, []))

    # ---- after Azure said yes
    def follow_it(self):
        self.thread.call_args.kwargs["target"](*self.thread.call_args.kwargs["args"])

    def test_goes_back_when_the_new_version_does_not_start(self):
        for starts, was, back, why in (("failed", IMG + ":latest", f"{IMG}:{updates.VERSION}", "no such image"), ("never", IMG + ":sha-abc", IMG + ":sha-abc", "10 minutes"), ("uncreated", IMG + ":0.9.0", IMG + ":0.9.0", "could not create")):
            with self.subTest(starts):
                self.azure = FakeAzure(image=was, starts=starts)
                self.assertEqual(self.install()[0], 202)
                self.follow_it()
                self.assertEqual([p["properties"]["template"]["containers"][0]["image"] for p in self.azure.patches], [IMG + ":9.1.0", back])
                d = self.as_("viewer", "GET", "/api/updates")[1]
                self.assertEqual((d["failed"]["to"], d["state"]["phase"]), ("9.1.0", "idle"))
                self.assertIn(why, d["failed"]["why"])
                self.assertFalse(self.store.frozen)
                self.assertIn("The update was undone", self.log())
        self.azure = FakeAzure()
        self.assertEqual(self.install()[0], 202)                              # trying again is allowed, and clears the message
        self.assertIsNone(self.as_("viewer", "GET", "/api/updates")[1]["failed"])

    def test_a_good_update_is_never_undone(self):
        self.install()
        self.follow_it()
        self.assertEqual(len(self.azure.patches), 1)
        self.assertFalse(updates.busy())

    # ---- the new version's first start, and Today
    def test_the_log_shows_the_change_of_version(self):
        self.store.meta("version", "0.0.1")
        updates.started(self.store)
        updates.started(self.store)
        self.assertEqual([(a["action"], a["detail"]) for a in access.activity(self.store)], [("Updated the cockpit", f"0.0.1 to {updates.VERSION}")])

    def test_card_on_today_for_admins(self):
        updates.check()
        cards = lambda role: [n for n in self.as_(role, "GET", "/api/app/today")[1]["needs"] if n["kind"] == "update"]
        self.assertEqual([c["title"] for c in cards("admin")], ["Version 9.1.0 of the cockpit is ready"])
        self.assertEqual((cards("viewer"), cards("analyst")), ([], []))
        self.as_("admin", "POST", "/api/app/ack", {"key": "update:9.1.0"})
        self.assertEqual(cards("admin"), [])

    def test_first_run_pins_the_version(self):
        for image, after in ((IMG + ":latest", f"{IMG}:{updates.VERSION}"), (IMG + ":sha-abc", IMG + ":sha-abc")):
            sent, res = [], {"properties": {"configuration": {}, "template": {"containers": [{"image": image, "env": []}]}}}
            with mock.patch.object(bootstrap, "_kv_put", lambda *a: None), mock.patch.object(bootstrap, "_req", lambda *a, **k: (sent.append(a), (200, {}))[1]):
                bootstrap.apply("cid", "sec", RID, "arm", res, "boss@x.com")
            self.assertEqual(sent[-1][3]["properties"]["template"]["containers"][0]["image"], after)

    def test_the_list_of_versions(self):
        nums = [updates.number(r["version"]) for r in updates.RELEASES]
        self.assertEqual(nums, sorted(set(nums), reverse=True))
        self.assertTrue(all(r["notes"] and r["date"] for r in updates.RELEASES))


del Base        # its own tests belong to test_access
