"""Onboarding checks and fixes for Perception agent identities.

python3 -m cockpit.onboard agents            check every agent identity's Defender role (read-only, app permission)
python3 -m cockpit.onboard agents --fix      add missing documented permissions (admin signs in in the browser)
python3 -m cockpit.onboard agents --json     machine-readable report (used by the setup wizard and /api/onboarding)

Reads: Graph beta roleManagement/defender (RoleManagement.Read.Defender, application) + directory objects.
Writes (only with --fix, delegated RoleManagement.ReadWrite.Defender): PATCH role definitions to ADD missing actions, and
create and assign the role of an agent that has none.
It never removes permissions, never deletes roles or assignments; stale items are reported for a person to clean up.
"""
import json
import logging
import shutil
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

from . import auth, config

log = logging.getLogger("onboard")
GRAPH = "https://graph.microsoft.com/beta"
REQ = json.loads((config.ROOT / "cockpit" / "agent_requirements.json").read_text())["agents"]
CATALOG = json.loads((config.ROOT / "cockpit" / "xdr_permission_catalog.json").read_text())["permissions"]


def _deps_closure(actions):
    """Every action the given actions depend on (transitively), per the Defender permission catalogue.
    The portal role editor adds these automatically; roles created through the API (as Perception setup does) may not."""
    need, stack = set(), list(actions)
    while stack:
        a = stack.pop()
        for dep in CATALOG.get(a, {}).get("dependencies", []):
            if dep not in need:
                need.add(dep)
                stack.append(dep)
    return need


def _call(token, method, path, body=None):
    req = urllib.request.Request(GRAPH + path, json.dumps(body).encode() if body is not None else None,
                                 {"Authorization": "Bearer " + token, "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{method} {path}: HTTP {e.code} {e.read().decode()[:300]}")


def _norm(s):
    return re.sub(r"[^a-z]", "", (s or "").lower().replace("(security copilot)", ""))


def _agent_of(name):
    n = _norm(name)
    for key, r in REQ.items():
        if n in {_norm(x) for x in r["names"]}:
            return key
    return None


def _covers(held, action):
    """True if any held action (wildcards allowed) grants `action`."""
    for h in held:
        if h == action or re.fullmatch(re.escape(h).replace(r"\*", "[^/]+"), action):
            return True
    return False


SELECT = "?$select=id,displayName,userPrincipalName,accountEnabled"


def _resolve(token, ids):
    """Directory objects for role assignees. App permission User.ReadBasic.All is enough; until it is consented,
    fall back to the operator's Azure CLI sign-in (delegated) so onboarding still works."""
    if not ids:
        return {}
    try:
        # $select: Graph beta fails mid-response serialising agentUser.identityParent (returns broken JSON) without it
        return {o["id"]: o for o in _call(token, "POST", "/directoryObjects/getByIds" + SELECT, {"ids": ids}).get("value", [])}
    except RuntimeError as e:
        if "403" not in str(e):
            raise
    import subprocess
    try:
        cli = subprocess.check_output(["az", "account", "get-access-token", "--tenant", config.TENANT_ID, "--resource",
                                       "https://graph.microsoft.com", "--query", "accessToken", "-o", "tsv"], text=True,
                                      stderr=subprocess.DEVNULL).strip()
        return {o["id"]: o for o in _call(cli, "POST", "/directoryObjects/getByIds" + SELECT, {"ids": ids}).get("value", [])}
    except Exception:
        raise RuntimeError("Can't read agent identities yet: grant admin consent (it includes User.ReadBasic.All), then re-check.")


def _all(token, path):
    """Every page of a list."""
    out = []
    while path:
        d = _call(token, "GET", path)
        out += d.get("value", [])
        path = (d.get("@odata.nextLink") or "").replace(GRAPH, "")
    return out


def set_up_agents():
    """{agent key: {id, name}}: the identity of every agent that is set up, from Perception itself. Empty when it cannot be asked."""
    from . import agents_setup
    out = {}
    try:
        for a in agents_setup.status(auth.copilot_token()):
            key = _agent_of(a["name"])
            if key and a.get("identity"):
                out[key] = {"id": a["identity"], "name": a["name"]}
    except Exception as e:  # noqa: BLE001 - nobody has signed in to Perception yet, or it does not answer: another step says so
        log.warning("agents that are set up: %s", str(e)[:200])
    return out


def _no_role(row, r, known, defs):
    """This agent exists but may read nothing in Defender: every run ends with 403. (Agents created outside Defender's own
    setup page, as this cockpit does, start like that.)"""
    row["status"] = "no_role"
    row["identities"] = {known["id"]: {"name": known["name"], "upn": None, "enabled": None}}
    row["problems"].append("It has no role in Defender, so its runs fail with 403.")
    want = r["role"] + [x for x in sorted(_deps_closure(r["role"])) if x not in r["role"]]
    ready = next((d["id"] for d in defs.values() if d.get("displayName") == known["name"] and
                  all(_covers([x for rp in d.get("rolePermissions", []) for x in rp.get("allowedResourceActions", [])], w) for w in want)), None)
    row["fixes"].append({"assign": known, "roleId": ready, "roleName": known["name"], "add": want, "current": []})


def without_role():
    """Keys of the agents that are set up but have no Defender role."""
    return {r["agent"] for r in check()["agents"] if r["status"] == "no_role" and r.get("identities")}


def check(token=None):
    token = token or auth.graph_token.get()
    defs = {d["id"]: d for d in _all(token, "/roleManagement/defender/roleDefinitions")}
    assigns = _all(token, "/roleManagement/defender/roleAssignments")
    ids = sorted({p for a in assigns for p in a.get("principalIds", [])})
    objs = _resolve(token, ids)

    agents, stale = {}, []
    for a in assigns:
        role = defs.get(a["roleDefinitionId"], {})
        actions = [x for rp in role.get("rolePermissions", []) for x in rp.get("allowedResourceActions", [])]
        live = [p for p in a.get("principalIds", []) if p in objs]
        if not live:
            stale.append({"assignment": a["id"], "role": role.get("displayName"), "roleId": a["roleDefinitionId"],
                          "missing_principals": a.get("principalIds", [])})
        for p in live:
            o = objs[p]
            if "agentUser" not in o.get("@odata.type", "") and "agentIdentity" not in o.get("@odata.type", ""):
                continue
            key = _agent_of(o.get("displayName"))
            if not key:
                continue
            ent = agents.setdefault(key, {"agent": key, "identities": {}, "roles": {}})
            ent["identities"][p] = {"name": o.get("displayName"), "upn": o.get("userPrincipalName"), "enabled": o.get("accountEnabled")}
            ent["roles"][role.get("id")] = {"name": role.get("displayName"), "actions": actions, "scopes": a.get("appScopeIds")}

    report, there = [], set_up_agents()
    assigned = {p for a in assigns for p in a.get("principalIds", [])}
    for key, r in REQ.items():
        ent = agents.get(key)
        row = {"agent": key, "documented": r.get("documented", []), "status": "ok", "problems": [], "fixes": []}
        if r.get("role") and key in there and there[key]["id"] not in assigned:      # also when an identity from before a rebuild has one
            _no_role(row, r, there[key], defs)
            report.append(row)
            continue
        if not ent:
            row["status"] = "no_role" if r.get("documented") else "not_set_up"
            if r.get("documented"):
                row["problems"].append("No Defender role is assigned to any identity of this agent.")
            report.append(row)
            continue
        row["identities"] = ent["identities"]
        row["roles"] = ent["roles"]
        for pid, ident in ent["identities"].items():
            if ident.get("enabled") is False:
                row["problems"].append(f"Identity {ident['name']} is disabled.")
        held = [x for rr in ent["roles"].values() for x in rr["actions"]]
        missing = [x for x in r.get("documented", []) if not _covers(held, x)]
        # unmet dependencies of what each role already grants (setup-created roles skip these)
        for rr in ent["roles"].values():
            for dep in sorted(_deps_closure(rr["actions"])):
                if not _covers(held, dep) and dep not in missing:
                    missing.append(dep)
        if missing:
            row["problems"].append("Missing permissions (documented or required by granted ones): " + ", ".join(missing))
            for rid, rr in ent["roles"].items():
                add = [x for x in missing if not _covers(rr["actions"], x)]
                add += [x for x in sorted(_deps_closure(rr["actions"] + add)) if not _covers(rr["actions"] + add, x)]
                row["fixes"].append({"roleId": rid, "roleName": rr["name"], "add": add, "current": rr["actions"]})
        if row["problems"]:
            row["status"] = "needs_fix" if missing else "attention"
        report.append(row)
    used = {a["roleDefinitionId"] for a in assigns if any(p in objs for p in a.get("principalIds", []))}
    unused = [{"roleId": d["id"], "name": d["displayName"]} for d in defs.values() if d["id"] not in used and _agent_of(d["displayName"])]
    return {"agents": report, "stale_assignments": stale, "unused_agent_roles": unused}


DEVICE_GROUP_NAME = "Perception agent device access"


def _cli_graph():
    import subprocess
    return subprocess.check_output(["az", "account", "get-access-token", "--tenant", config.TENANT_ID, "--resource",
                                    "https://graph.microsoft.com", "--query", "accessToken", "-o", "tsv"], text=True).strip()


def check_device_access(report, token=None):
    """Endpoint alerts need the agent user in the Entra group Perception setup assigns to every MDE device group.
    Agents set up before setup created that group (or after a rebuild) are often missing from it.
    Reads with the app's own identity (GroupMember.Read.All); falls back to the operator's Azure CLI sign-in locally."""
    if token is None:
        try:
            return check_device_access(report, auth.graph_token.get())
        except RuntimeError as e:
            if "403" not in str(e) or not shutil.which("az"):
                raise RuntimeError("Can't read the device-access group yet: grant admin consent (it includes GroupMember.Read.All), then re-check.")
            token = _cli_graph()
    groups = _call(token, "GET", "/groups?$filter=" + urllib.parse.quote(f"displayName eq '{DEVICE_GROUP_NAME}'") + "&$select=id,displayName,createdDateTime").get("value", [])
    if not groups:
        return {"group": None, "missing": [], "note": "No device-access group: either the tenant has no MDE device groups, or setup could not create one (Users can create security groups = No)."}
    grp = sorted(groups, key=lambda g: g.get("createdDateTime") or "")[-1]
    members = {m["id"] for m in _call(token, "GET", f"/groups/{grp['id']}/members?$select=id&$top=999").get("value", [])}
    missing = []
    for row in report["agents"]:
        for pid, ident in (row.get("identities") or {}).items():
            if pid not in members:
                missing.append({"agent": row["agent"], "id": pid, "name": ident["name"]})
                row["problems"].append(f"{ident['name']} is not in the '{DEVICE_GROUP_NAME}' group: endpoint alerts and incidents will fail with 'couldn't access'.")
                row["status"] = "no_role" if row["status"] == "no_role" else "needs_fix"
    return {"group": grp, "missing": missing, "all_groups": len(groups)}


def fix_device_access(dev, token=None):
    token = token or _cli_graph()
    done = []
    for m in dev.get("missing", []):
        _call(token, "POST", f"/groups/{dev['group']['id']}/members/$ref", {"@odata.id": f"https://graph.microsoft.com/v1.0/directoryObjects/{m['id']}"})
        done.append(m)
    return done


def fix(report, admin_tok):
    done = []
    for row in report["agents"]:
        for f in row.get("fixes", []):
            if not f["add"]:
                continue
            if f.get("assign"):
                role = f["roleId"] or _call(admin_tok, "POST", "/roleManagement/defender/roleDefinitions", {
                    "displayName": f["roleName"], "description": "Created by Perception Cockpit for " + f["roleName"], "isEnabled": True,
                    "rolePermissions": [{"allowedResourceActions": f["add"]}]})["id"]
                f["roleId"] = role                       # a second try after a half-finished one uses the same role
                _call(admin_tok, "POST", "/roleManagement/defender/roleAssignments", {
                    "displayName": "Agent", "roleDefinitionId": role, "principalIds": [f["assign"]["id"]], "directoryScopeIds": ["/"], "appScopeIds": ["/"]})
                done.append({"agent": f["roleName"], "role": f["roleName"], "roleId": role, "assigned": True, "added": f["add"]})
                continue
            new = f["current"] + [x for x in f["add"] if x not in f["current"]]
            _call(admin_tok, "PATCH", f"/roleManagement/defender/roleDefinitions/{f['roleId']}",
                  {"rolePermissions": [{"allowedResourceActions": new}]})
            done.append({"agent": row["agent"], "role": f["roleName"], "roleId": f["roleId"], "added": f["add"]})
    return done


def _print(rep):
    for r in rep["agents"]:
        mark = {"ok": "OK ", "needs_fix": "FIX", "attention": "!! ", "no_role": "!! ", "not_set_up": " - "}[r["status"]]
        ids = ", ".join(i["name"] for i in r.get("identities", {}).values()) or "no identity with a role"
        print(f"[{mark}] {r['agent']:14} {ids}")
        for p in r["problems"]:
            print("        " + p)
    if rep["stale_assignments"]:
        print(f"\n{len(rep['stale_assignments'])} role assignments point to identities that no longer exist (left by removed agents):")
        for s in rep["stale_assignments"]:
            print(f"   assignment {s['assignment']} · role '{s['role']}'")
    if rep["unused_agent_roles"]:
        print(f"{len(rep['unused_agent_roles'])} agent roles have no live assignee: " + ", ".join(f"{u['name']} ({u['roleId'][:8]})" for u in rep["unused_agent_roles"]))
    print("\nStale items are reported only; remove them in Defender > Permissions > Roles if you want a clean list.")


def main(argv):
    if not argv or argv[0] != "agents":
        print(__doc__)
        return 2
    rep = check()
    try:
        rep["device_access"] = check_device_access(rep)
    except Exception as e:
        rep["device_access"] = {"error": str(e)[:200]}
    if "--json" in argv:
        print(json.dumps(rep, indent=1))
        return 0
    _print(rep)
    dev = rep.get("device_access", {})
    if dev.get("missing") and "--fix" in argv:
        for m in fix_device_access(dev):
            print(f"Fixed: added {m['name']} to '{DEVICE_GROUP_NAME}'")
    elif dev.get("missing"):
        print(f"\n{len(dev['missing'])} agent identities are missing from '{DEVICE_GROUP_NAME}'. Run with --fix.")
    todo = [f for r in rep["agents"] for f in r.get("fixes", []) if f["add"]]
    if not todo:
        print("\nNo missing documented permissions.")
        return 0
    if "--fix" not in argv:
        print(f"\n{len(todo)} role(s) need permissions added. Run with --fix to apply (admin sign-in required).")
        return 1
    from .auth_interactive import admin_token
    tok = admin_token(["https://graph.microsoft.com/RoleManagement.ReadWrite.Defender"])
    for d in fix(rep, tok):
        print(f"Fixed: role '{d['role']}' ({d['roleId'][:8]}) for {d['agent']} now also has " + ", ".join(d["added"]))
    after = check()
    bad = [r["agent"] for r in after["agents"] if r["status"] == "needs_fix"]
    print("Verified: all documented permissions present." if not bad else "Still missing for: " + ", ".join(bad))
    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
