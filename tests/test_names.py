"""The names in deploy/azuredeploy.json: whatever somebody types, Azure must accept the result.
The template's own expressions are worked out here the way Azure does it (compared with real deployments, 28 Dec 2026)."""
import json
import random
import re
import unittest
from pathlib import Path
from unittest import mock

from cockpit import bootstrap, config

T = json.loads((Path(__file__).parent.parent / "deploy" / "azuredeploy.json").read_text())
RULES = {      # Azure's resource name rules
    "appName": r"(?=.{2,32}$)(?!.*--)[a-z][a-z0-9-]*[a-z0-9]",
    "envName": r"(?=.{2,32}$)(?!.*--)[A-Za-z][A-Za-z0-9-]*[A-Za-z0-9]",
    "kvName": r"(?=.{3,24}$)(?!.*--)[A-Za-z][A-Za-z0-9-]*[A-Za-z0-9]",
    "stName": r"[a-z0-9]{3,24}",
    "uamiName": r"[A-Za-z0-9][A-Za-z0-9_-]{2,127}",
    "lawName": r"[A-Za-z0-9][A-Za-z0-9-]{2,61}[A-Za-z0-9]",
    "vnetName": r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}[A-Za-z0-9_]",
    "peFileName": r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}[A-Za-z0-9_]",
    "peKvName": r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}[A-Za-z0-9_]",
    "groupName": r"|[A-Za-z0-9_.()-]{0,89}[A-Za-z0-9_()-]"}


def parse(s):
    """An expression as nested tuples: ('call', name, args) or ('text', value) or ('number', value)."""
    toks, i = re.findall(r"'(?:[^']|'')*'|[A-Za-z]\w*|-?\d+|[(),.]", s), 0

    def one():
        nonlocal i
        t = toks[i]
        i += 1
        if t[0] == "'":
            return "text", t[1:-1].replace("''", "'")
        if t.lstrip("-").isdigit():
            return "number", int(t)
        args = []
        i += 1                                                          # (
        while toks[i] != ")":
            args.append(one())
            i += toks[i] == ","
        i += 1
        while i < len(toks) and toks[i] == ".":                         # resourceGroup().name
            args, i = [("text", toks[i + 1])], i + 2
        return "call", t, args
    return one()


def names(sfx="abc123", group="rg-soc", **typed):
    given = {**{k: v.get("defaultValue") for k, v in T["parameters"].items()}, **typed}
    done = {"sfx": sfx}

    def var(n):
        if n not in done:
            done[n] = ev(parse(T["variables"][n][1:-1]), {})
        return done[n]

    def sub(s, at, n):
        if at < 0 or at + n > len(s):
            raise ValueError("substring out of range")                  # Azure stops the deployment
        return s[at:at + n]

    def ev(e, lam):
        if e[0] != "call":
            return e[1]
        f, raw = e[1], e[2]
        if f == "if":
            return ev(raw[1] if ev(raw[0], lam) else raw[2], lam)
        if f == "lambda":
            return lambda x: ev(raw[1], {**lam, raw[0][1]: x})
        a = [ev(x, lam) for x in raw]
        return {"variables": lambda n: var(n), "parameters": lambda n: given[n], "lambdaVariables": lambda n: lam[n],
                "resourceGroup": lambda _: group, "concat": lambda *x: "".join(x), "replace": lambda s, o, n: s.replace(o, n),
                "toLower": lambda s: s.lower(), "length": len, "empty": lambda s: not s, "contains": lambda s, x: x in s,
                "substring": sub, "take": lambda s, n: s[:max(n, 0)], "skip": lambda s, n: s[max(n, 0):], "range": lambda s, n: list(range(s, s + n)),
                "filter": lambda x, g: [i for i in x if g(i)], "map": lambda x, g: [g(i) for i in x], "join": lambda x, d: d.join(x),
                "first": lambda x: x[0], "last": lambda x: x[-1], "sub": lambda x, y: x - y, "add": lambda x, y: x + y, "not": lambda x: not x, "or": lambda *x: any(x), "less": lambda x, y: x < y,
                "equals": lambda x, y: x == y, "startsWith": lambda s, x: s.lower().startswith(x.lower()),
                "endsWith": lambda s, x: s.lower().endswith(x.lower())}[f](*a)
    return {n: var(n) for n in RULES}


class Names(unittest.TestCase):
    def ok(self, **typed):
        got = names(**typed)
        for n, rule in RULES.items():
            self.assertRegex(got[n], f"^(?:{rule})$", f"{n} from {typed}")
            self.assertNotRegex(got[n].lower(), "microsoft|windows|^login", f"{n} from {typed}")
        self.assertNotEqual(got["peFileName"].lower(), got["peKvName"].lower())
        return got

    def test_nothing_typed_keeps_the_names_of_earlier_versions(self):
        self.assertEqual(self.ok(), {"appName": "pcockpit-app-abc123", "envName": "pcockpit-env-abc123", "kvName": "pcockpitkvabc123", "stName": "pcockpitstabc123",
                                     "uamiName": "pcockpit-id-abc123", "lawName": "pcockpit-logs-abc123", "vnetName": "pcockpit-vnet-abc123",
                                     "peFileName": "pcockpit-pe-file-abc123", "peKvName": "pcockpit-pe-kv-abc123", "groupName": ""})

    def test_a_company_convention(self):
        """What Azure itself made of these, in a real deployment."""
        got = self.ok(containerAppName="Contoso_PROD--Cockpit!", environmentName="CAE-Contoso_Prod.01", keyVaultName="28-Jul--KV_Contoso", storageAccountName="St-Contoso_Prod.01",
                      identityName="ID_Contoso Prod", logsName="_LAW Contoso/Prod_", networkName=".VNET_Contoso.Prod-", storageEndpointName="PE Contoso",
                      keyVaultEndpointName="pe-contoso", managedGroupName="RG Contoso (infra).")
        self.assertEqual(got, {"appName": "contoso-prod-cockpit", "envName": "CAE-Contoso-Prod-01", "groupName": "RG-Contoso-(infra)", "kvName": "kv-28-Jul-KV-Contoso",
                               "lawName": "LAW-Contoso-Prod", "peFileName": "PE-Contoso", "peKvName": "pe-contoso-kv", "stName": "stcontosoprod01",
                               "uamiName": "ID_Contoso-Prod", "vnetName": "VNET_Contoso.Prod"})

    def test_prefixes(self):
        for typed, app, kv in (("Contoso SOC", "contoso-soc-app-abc123", "contososockvabc123"), ("28jul", "p28jul-app-abc123", "p28julkvabc123"),
                               ("dm-Prod_cockpit.uae", "dm-prod-cockpit-uae-app-abc123", "dmprodcockpituaekvabc123"),
                               ("شركة", "pcockpit-app-abc123", "pcockpitkvabc123"), ("---", "pcockpit-app-abc123", "pcockpitkvabc123"), ("", "pcockpit-app-abc123", "pcockpitkvabc123"),
                               ("Windows-SOC", "pcockpit-app-abc123", "pcockpitkvabc123")):
            got = self.ok(namePrefix=typed)
            self.assertEqual((got["appName"], got["kvName"]), (app, kv), typed)

    def test_a_long_prefix_never_costs_the_unique_part(self):
        got = self.ok(namePrefix="abcdefghijklmnopqrst")
        for n in ("appName", "envName", "kvName", "stName"):
            self.assertTrue(got[n].endswith("abc123"), got[n])

    def test_what_is_left_of_a_name_must_be_enough(self):
        got = self.ok(containerAppName="Microsoft SOC", keyVaultName="é", storageAccountName="--A--", identityName="id", logsName="abc", networkName="x", storageEndpointName="_-_a_-_")
        self.assertEqual((got["appName"], got["kvName"], got["stName"], got["uamiName"], got["lawName"], got["vnetName"], got["peFileName"]),
                         ("pcockpit-app-abc123", "pcockpitkvabc123", "pcockpitstabc123", "pcockpit-id-abc123", "pcockpit-logs-abc123", "pcockpit-vnet-abc123", "pcockpit-pe-file-abc123"))

    def test_the_second_group_is_never_the_cockpits_own(self):
        self.assertEqual(self.ok(managedGroupName="RG-SOC")["groupName"], "RG-SOC-infra")

    def test_a_group_name_never_ends_with_a_period(self):
        for typed, want in (("RG-Contoso...", "RG-Contoso"), ("...", ""), ("rg.a", "rg.a"), (". .", ".-"), ("شركة", "")):
            self.assertEqual(self.ok(managedGroupName=typed)["groupName"], want, typed)

    def test_anything_at_all(self):
        rnd = random.Random(28)
        chars = "abzABZ019" * 3 + "----__.. ()/\\'\"[]{}!@#$%^&*+=,;:?<>|~`éßİشقкиア😀\u200b\u00ad\t"
        fields = [k for k in T["parameters"] if k.endswith("Name") and k != "appRegistrationName"] + ["namePrefix"]
        for _ in range(400):
            self.ok(**{f: "".join(rnd.choice(chars) for _ in range(rnd.randint(0, T["parameters"][f]["maxLength"]))) for f in fields})

    def test_the_form_stops_names_that_are_too_long(self):
        for f in [k for k in T["parameters"] if k.endswith("Name")] + ["namePrefix"]:
            self.assertIn("maxLength", T["parameters"][f], f)


class Role(unittest.TestCase):
    def test_the_cockpit_can_change_its_own_app_only(self):
        given = [r for r in T["resources"] if r["type"] == "Microsoft.Authorization/roleAssignments"]
        self.assertTrue(all("scope" in r for r in given))                    # none on the whole resource group
        text = json.dumps(T)
        self.assertNotIn("b24988ac-6180-42a0-ab88-20f7382dd24c", text)       # Contributor
        self.assertIn("358470bc-b998-42bd-ab17-a7e34c199c0f", text)          # Container Apps Contributor

    def arm(self, answers):
        with mock.patch.dict(config.ENV, {"COCKPIT_ARM_APP_ID": "/subscriptions/s/resourceGroups/g/providers/Microsoft.App/containerApps/a"}), mock.patch.object(bootstrap, "_mi", return_value="t"), \
                mock.patch.object(bootstrap.time, "sleep") as slept, mock.patch.object(bootstrap, "_req", side_effect=answers), mock.patch.dict(bootstrap.STATE, {"log": []}):
            try:
                return bootstrap._arm_app(), slept.call_count, list(bootstrap.STATE["log"])
            except RuntimeError as e:
                return str(e), slept.call_count, list(bootstrap.STATE["log"])

    def test_first_run_waits_until_azure_has_applied_the_role(self):
        no = (403, {"error": {"code": "AuthorizationFailed", "message": "no"}})
        got, slept, log = self.arm([no, no, (200, {"id": "a"})])
        self.assertEqual((got[2], slept, len(log)), ({"id": "a"}, 2, 1))
        got, slept, _ = self.arm([no] * bootstrap.ROLE_TRIES)
        self.assertIn("Container Apps Contributor", got)
        self.assertEqual(slept, bootstrap.ROLE_TRIES - 1)
        got, slept, _ = self.arm([(404, {"error": {"message": "gone"}})])
        self.assertIn("gone", got)
        self.assertEqual(slept, 0)


class Registration(unittest.TestCase):
    """The app registration's own name, and never touching one that belongs to something else."""
    HOST = "contoso-cockpit.x.uaenorth.azurecontainerapps.io"

    def run_it(self, chosen, found):
        calls = []

        def graph(_self, method, path, body=None, ok=()):
            calls.append((method, path, body))
            if method == "GET" and path.startswith("/applications"):
                return {"value": found}
            return {"id": "new", "appId": "new-app", "secretText": "s"}
        with mock.patch.dict(config.ENV, {"COCKPIT_APP_REGISTRATION": chosen}), mock.patch.object(bootstrap._Graph, "__call__", graph), \
                mock.patch.object(bootstrap, "_arm_app", return_value=("r", "t", {"properties": {"configuration": {"ingress": {"fqdn": self.HOST}}}})), \
                mock.patch.object(bootstrap, "_sp", return_value={"id": "sp", "appRoles": [], "oauth2PermissionScopes": []}), mock.patch.object(bootstrap, "manifest", return_value=[]), \
                mock.patch.object(bootstrap, "grant_consent"), mock.patch.object(bootstrap, "apply") as applied, mock.patch.dict(bootstrap.STATE, {"log": []}):
            bootstrap.provision("t")
        return calls, applied.call_args[0][0]

    def test_a_chosen_name_with_special_characters(self):
        calls, _ = self.run_it(" SP-Contoso's Cockpit & Co. ", [])
        self.assertIn("SP-Contoso%27%27s%20Cockpit%20%26%20Co.%27", calls[0][1])
        self.assertEqual([b["displayName"] for m, p, b in calls if (m, p) == ("POST", "/applications")], ["SP-Contoso's Cockpit & Co."])

    def test_no_name_chosen(self):
        calls, _ = self.run_it("", [])
        self.assertEqual([b["displayName"] for m, p, b in calls if (m, p) == ("POST", "/applications")], ["Perception Cockpit (contoso-cockpit)"])

    def test_only_its_own_registration_is_reused(self):
        other = {"id": "o", "appId": "other", "web": {"redirectUris": ["https://somewhere.else/.auth/login/aad/callback"]}}
        ours = {"id": "u", "appId": "ours", "web": {"redirectUris": [f"https://{self.HOST}/.auth/login/aad/callback"]}}
        self.assertEqual(self.run_it("Cockpit", [other])[1], "new-app")
        self.assertEqual(self.run_it("Cockpit", [other, ours])[1], "ours")


if __name__ == "__main__":
    unittest.main()
