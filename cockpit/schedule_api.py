"""Backend for the schedule editor (setup wizard review step and the Schedule page)."""
import json
import logging
import subprocess
import time
import urllib.parse
import urllib.request

from . import config, presets, schedule

log = logging.getLogger("schedule")
_CONTRACTS = {"t": 0, "v": None}


def contracts(mcp):
    """Perception's own list of playbooks. While it cannot be reached (the sign-in ended, or nobody has signed in yet): the
    last one read, or the standard playbooks, so the schedule can still be opened and changed."""
    if not _CONTRACTS["v"] or time.time() - _CONTRACTS["t"] > 600:
        try:
            got = mcp.call("list_playbooks").get("value", [])
        except Exception as e:  # noqa: BLE001 - Today and Setup say what is wrong with the connection
            log.warning("list of playbooks: %s", e)
            _CONTRACTS["t"] = time.time() - 540               # the last list serves for another minute before the next try
            return _CONTRACTS["v"] or schedule.STANDARD
        _mark_no_role(got)
        _CONTRACTS["v"], _CONTRACTS["t"] = got, time.time()
    return _CONTRACTS["v"]


def _mark_no_role(got):
    """Perception calls a playbook ready even when one of its agents has no role in Defender, and every run then fails."""
    from . import onboard
    if not any(c.get("agents") for c in got):
        return
    try:
        bad = onboard.without_role()
    except Exception as e:  # noqa: BLE001 - not allowed to look yet: do not hold anything back on a guess
        log.warning("agent roles: %s", str(e)[:200])
        return
    for c in got:
        names = [onboard.REQ[k]["names"][0] for k in (onboard._agent_of(a["name"]) for a in c.get("agents") or []) if k in bad]
        if names:
            c["setupStatus"] = "no_role:" + ", ".join(names)


def look_again():
    """Read the playbooks and their agents' roles anew at the next question (something was just fixed)."""
    _CONTRACTS["t"] = 0


def _contract_view(c):
    return {"name": c["displayName"], "unique": c.get("uniqueName"), "description": c.get("description"),
            "setup": c.get("setupStatus"), "agents": [a["name"] for a in c.get("agents", [])],
            "inputs": [i for t in c.get("triggers", []) for i in t.get("inputs", [])], "url": c.get("webUrl")}


def current(mcp, answers=None):
    """The saved plan (v2), or a fresh suggestion when there is none yet or it is the older format."""
    p = config.load_profile()
    cs = contracts(mcp)
    plan = p.get("plan")
    if answers is not None or not plan or plan.get("version") != 2:
        plan = schedule.suggest(answers if answers is not None else (p.get("answers") or {}), cs)
    else:
        known = {e["unique"] for e in plan["playbooks"]}
        fresh = [e for e in schedule.suggest(p.get("answers") or {}, cs)["playbooks"] if e["unique"] not in known]
        plan["playbooks"] += fresh            # a playbook Perception added since onboarding shows up, off by default
        for e in fresh:
            e["enabled"] = False
            e["why"] = "New in Perception since onboarding. " + e.get("why", "")
        if "test_windows" not in plan:                        # saved by 1.0.0
            plan["test_windows"] = presets.clean(p.get("answers"))["webapp.test_windows"]
        plan = schedule.finish(plan, cs)
    plan["contracts"] = {c.get("uniqueName"): _contract_view(c) for c in cs}
    return plan


def review(mcp, answers, fresh=False):
    """The wizard's review step. Same answers as last time: the schedule in use, with the customer's own changes.
    New answers (or fresh): a new suggestion."""
    p = config.load_profile()
    saved = p.get("plan") or {}
    same = p.get("onboarded") and saved.get("version") == 2 and presets.made_from(saved, answers)
    edited = any(not e.get("suggested", True) for e in saved.get("playbooks", []))
    if p.get("onboarded") and saved.get("version") == 2 and not same and not edited:          # the daily limit is an edit too
        edited = saved.get("daily_cap") != schedule.suggest(p.get("answers") or {}, contracts(mcp))["daily_cap"]
    plan = current(mcp) if same and not fresh else current(mcp, answers=answers)
    return {"plan": plan, "kept": bool(same and not fresh), "replaces_edits": bool(p.get("onboarded") and edited and not same)}


@config.one_at_a_time
def save(mcp, plan, mode=None):
    """Persist a plan (v2) and sync the watchdog and daily cap it drives."""
    plan = schedule.finish(plan, contracts(mcp))
    p = config.load_profile()
    if p.get("answers") and "budget_usd" in plan and p["answers"].get("platform.scu_budget") != plan["budget_usd"]:
        same = presets.made_from(plan, p["answers"])
        p["answers"]["platform.scu_budget"] = plan["budget_usd"]       # one budget, wherever it was changed
        if p.get("answers_draft"):
            p["answers_draft"]["platform.scu_budget"] = plan["budget_usd"]
        if same:
            plan["answers_key"] = presets.key(p["answers"])
    p["plan"] = schedule.strip({k: v for k, v in plan.items() if k != "contracts"})
    auto = p.setdefault("automation", {})
    auto["daily_cap"] = plan.get("daily_cap", auto.get("daily_cap", 6))
    auto["watchdog"] = {**auto.get("watchdog", {}), **schedule.watchdog_rules(plan)}
    auto.setdefault("scheduler", {}).update({"enabled": True, "window_min": auto.get("scheduler", {}).get("window_min", 10)})
    if mode in ("live", "dry_run"):
        auto["dry_run"] = mode != "live"
    config.save_profile(p)
    return plan


@config.one_at_a_time
def update(mcp, changes):
    plan = current(mcp)
    plan = schedule.update(plan, changes)
    return save(mcp, plan)


def reset(mcp, unique):
    """Put one playbook back to its suggested schedule."""
    p = config.load_profile()
    sug = {e["unique"]: e for e in schedule.suggest(p.get("answers") or {}, contracts(mcp))["playbooks"]}
    plan = current(mcp)
    plan["playbooks"] = [sug.get(e["unique"], e) if e["unique"] == unique else e for e in plan["playbooks"]]
    return save(mcp, plan)


# ---------------------------------------------------------------- pickers
def _arm(path):
    if config.AUTH_MODE == "cli":
        tok = subprocess.check_output(["az", "account", "get-access-token", "--resource", "https://management.azure.com",
                                       "--tenant", config.TENANT_ID, "--query", "accessToken", "-o", "tsv"], text=True,
                                      stderr=subprocess.DEVNULL).strip()
    else:
        from .auth import _app_token
        tok, _ = _app_token("https://management.azure.com/.default")
    req = urllib.request.Request("https://management.azure.com" + path, headers={"Authorization": "Bearer " + tok})
    return json.load(urllib.request.urlopen(req, timeout=30))


def pick_subscriptions():
    from . import setup_api
    return setup_api.discover_subscriptions()


def pick_identities(subscription_id):
    """User-assigned managed identities in a subscription (needs Reader on it)."""
    try:
        d = _arm(f"/subscriptions/{subscription_id}/providers/Microsoft.ManagedIdentity/userAssignedIdentities?api-version=2023-01-31")
        return {"identities": [{"subscription_id": subscription_id, "identity_resource_id": x["id"], "label": x["name"],
                                "resource_group": (__import__("re").search(r"/resourcegroups/([^/]+)", x["id"], __import__("re").I) or [None, ""])[1]} for x in d.get("value", [])]}
    except Exception as e:
        return {"identities": [], "error": "Could not list managed identities (" + str(e)[:120] + "). The cockpit needs Reader on the subscription, or add them by resource ID."}


def pick_threats(q):
    """Actors and tools from Microsoft threat intelligence, for the 'runs on' list."""
    from . import ti_lookup
    try:
        qq = urllib.parse.quote(f'"{q}"')
        d = ti_lookup._get(f"/intelProfiles?$search={qq}&$select=id,title,kind,aliases&$top=15") or {}
        return {"results": [{"kind": x.get("kind", "actor"), "name": x["title"], "aliases": (x.get("aliases") or [])[:4]}
                            for x in d.get("value", []) if x.get("kind") in ("actor", "tool")]}
    except Exception as e:
        return {"results": [], "error": str(e)[:200]}
