"""Setup wizard backend: questionnaire, answers, plan, apply, discovery, and the admin sign-in that runs onboarding fixes.

The admin sign-in uses the authorization-code flow with PKCE against this app's own URL:
  local  http://localhost:<port>/setup/callback  (public client, no secret)
  Azure  https://<app>/setup/callback             (confidential client, uses the app secret)
"""
import base64
import hashlib
import json
import os
import secrets
import subprocess
import time
import urllib.parse
import urllib.request

from . import config, onboard, presets

PENDING = {}  # state -> {verifier, redirect, purpose, t}
FIX_SCOPES = ["https://graph.microsoft.com/RoleManagement.ReadWrite.Defender", "https://graph.microsoft.com/GroupMember.ReadWrite.All"]
SCOPES = {"fix": FIX_SCOPES, "perception": [config.PERCEPTION_SCOPE, "https://api.securitycopilot.microsoft.com/Medeina.Access", "offline_access"]}


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def base_url(handler):
    explicit = config.ENV.get("COCKPIT_BASE_URL")
    if explicit:
        return explicit.rstrip("/")
    host = handler.headers.get("X-Forwarded-Host") or handler.headers.get("Host") or f"localhost:{config.PORT}"
    proto = handler.headers.get("X-Forwarded-Proto") or ("https" if not host.startswith(("localhost", "127.")) else "http")
    return f"{proto}://{host.replace('127.0.0.1', 'localhost')}"


# ---------- status + discovery ----------
def status(mcp):
    p = config.load_profile()
    out = {"onboarded": p.get("onboarded", False), "account": p.get("account", ""), "tenant_id": config.TENANT_ID, "client_id": config.CLIENT_ID,
           "auth_mode": config.AUTH_MODE, "answers": p.get("answers"), "plan_applied": bool(p.get("plan")), "checks": []}
    def check(name, fn):
        try:
            detail = fn()
            out["checks"].append({"name": name, "ok": True, "detail": detail})
        except Exception as e:
            out["checks"].append({"name": name, "ok": False, "detail": str(e)[:240]})
    check("App registration configured", lambda: (config.TENANT_ID and config.CLIENT_ID) and "tenant and app found" or (_ for _ in ()).throw(RuntimeError("TENANT_ID or CLIENT_ID missing")))
    def pb():
        from . import auth
        try:
            names = [x["displayName"] for x in mcp.call("list_playbooks").get("value", [])]
        except Exception as e:
            if "403" in str(e) and auth.perception_identity() == "app":
                raise RuntimeError("Not connected yet: use 'Sign in to Perception' below.")
            raise
        out["playbooks"] = names
        ident = auth.perception_identity()
        if ident == "app":
            raise RuntimeError("Not connected yet: the app's own identity can list playbooks but not see or run sessions. Use 'Sign in to Perception' below.")
        who = {"signed-in": "the admin sign-in from this wizard", "cli": "your Azure CLI sign-in"}[ident]
        return f"{len(names)} playbooks available, using {who}"
    check("Perception connection", pb)
    def incidents():
        from . import auth
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/security/incidents?$top=1", headers={"Authorization": "Bearer " + auth.graph_token.get()})
        urllib.request.urlopen(req, timeout=30).read()
        return "incidents readable"
    check("Defender incidents (Graph)", incidents)
    def agents():
        rep = onboard.check()
        try:
            rep["device_access"] = onboard.check_device_access(rep)
        except Exception as e:
            rep["device_access"] = {"error": str(e)[:160]}
        out["agents"] = rep
        bad = [r["agent"] for r in rep["agents"] if r["status"] == "needs_fix"]
        if bad:
            raise RuntimeError("needs fix: " + ", ".join(bad))
        return "all agent roles complete"
    check("Agent permissions", agents)
    def ti():
        from . import ti_lookup
        return ti_lookup.check() + ": actor, tool and CVE runs use it"
    check("Threat intelligence (actor and CVE runs)", ti)
    def agents_ready():
        from . import agents_setup, auth
        st = agents_setup.status(auth.copilot_token())
        out["perception_agents"] = st
        missing = [a["name"] for a in st if not a["set_up"]]
        if missing:
            raise RuntimeError(f"{len(st) - len(missing)} of {len(st)} set up. Missing: {', '.join(missing)}.")
        return f"all {len(st)} set up"
    check("Perception agents", agents_ready)
    try:
        from . import secret_store
        out["perception_user"] = (secret_store.get() or {}).get("user")
    except Exception:
        out["perception_user"] = None
    out["consent_url"] = f"https://login.microsoftonline.com/{config.TENANT_ID or 'organizations'}/adminconsent?client_id={config.CLIENT_ID}" if config.CLIENT_ID else None
    return out


def discover_subscriptions():
    """Subscriptions the operator (local) or the app (Azure, needs Reader) can see."""
    try:
        if config.AUTH_MODE == "cli":
            out = subprocess.check_output(["az", "account", "list", "--all", "--query", f"[?tenantId=='{config.TENANT_ID}'].{{id:id,name:name}}", "-o", "json"], text=True)
            subs = json.loads(out)
        else:
            from .auth import _app_token
            tok, _ = _app_token("https://management.azure.com/.default")
            req = urllib.request.Request("https://management.azure.com/subscriptions?api-version=2022-12-01", headers={"Authorization": "Bearer " + tok})
            subs = [{"id": s["subscriptionId"], "name": s["displayName"]} for s in json.load(urllib.request.urlopen(req, timeout=30)).get("value", [])]
        return {"subscriptions": [{"subscription_id": s["id"], "name": s["name"], "critical": False} for s in subs]}
    except Exception as e:
        return {"subscriptions": [], "error": "Could not list subscriptions (" + str(e)[:120] + "). Add them by hand."}


# ---------- answers, plan, apply ----------
def save_answers(answers):
    p = config.load_profile()
    p["answers"] = answers
    config.save_profile(p)
    return {"saved": True}


def make_plan(answers, available):
    plan = presets.build(answers, available)
    return {"plan": plan, "summary": presets.summary(plan)}


def apply(answers, plan, mode, disabled):
    p = config.load_profile()
    plan["schedules"] = [s for s in plan["schedules"] if s["id"] not in set(disabled or [])]
    a = {**presets.defaults(), **answers}
    w = plan["watchdog"]
    p.update({"answers": answers, "plan": plan, "onboarded": True,
              "account": answers.get("account.name") or p.get("account") or "Perception Cockpit",
              "subtitle": answers.get("account.subtitle", p.get("subtitle", "")),
              "tz_name": plan["tz_name"], "tz_offset_h": plan["tz_offset_h"], "handovers": plan["handovers"],
              "theme_id": a.get("cockpit.theme", "holo")})
    auto = p.setdefault("automation", {})
    auto.update({"dry_run": mode != "live", "daily_cap": plan["daily_cap"], "manual_actions": True})
    auto["watchdog"] = {"enabled": True, "playbook": w["playbook"], "after_min": w["after_min"], "severities": w["severities"],
                        "after_hours_severities": w["after_hours_severities"], "max_age_hours": 48, "include_backlog": False,
                        "crown_jewels": w.get("crown_jewels", []), "exclusions": w.get("exclusions", [])}
    sch = auto.setdefault("scheduler", {})
    sch.update({"enabled": True, "window_min": sch.get("window_min", 10)})
    config.save_profile(p)
    return {"applied": True, "mode": "dry_run" if mode != "live" else "live", "schedules": len(plan["schedules"])}


def apply_v2(mcp, answers, plan, mode):
    """Save the customer's reviewed schedule (one entry per playbook) and finish onboarding."""
    from . import schedule_api
    plan = schedule_api.save(mcp, plan, mode=mode)
    p = config.load_profile()
    a = {**presets.defaults(), **answers}
    p.update({"answers": answers, "onboarded": True,
              "account": answers.get("account.name") or p.get("account") or "Perception Cockpit",
              "subtitle": answers.get("account.subtitle", p.get("subtitle", "")),
              "tz_name": plan["tz_name"], "tz_offset_h": plan["tz_offset_h"], "handovers": plan["handovers"],
              "theme_id": a.get("cockpit.theme", "holo")})
    config.save_profile(p)
    return {"applied": True, "mode": "dry_run" if mode != "live" else "live", "schedules": plan["counts"]["ready"]}


PORTABLE = ("account", "subtitle", "tz_name", "tz_offset_h", "handovers", "locale", "theme_id", "answers", "plan", "automation", "onboarded")


def export_setup():
    """The account's setup without anything tenant- or secret-specific, to move it to another cockpit."""
    p = config.load_profile()
    return {"kind": "perception-cockpit-setup", "version": 1, "exported": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "setup": {k: p[k] for k in PORTABLE if k in p}}


def import_setup(doc, mode="dry_run"):
    if (doc or {}).get("kind") != "perception-cockpit-setup":
        raise ValueError("That is not a Perception Cockpit setup file.")
    p = config.load_profile()
    for k, v in doc["setup"].items():
        if k in PORTABLE:
            p[k] = v
    p.setdefault("automation", {})["dry_run"] = mode != "live"     # an imported setup always starts in dry run unless asked
    config.save_profile(p)
    return {"imported": True, "mode": "dry_run" if mode != "live" else "live", "account": p.get("account")}


# ---------- admin sign-in for onboarding fixes ----------
def login_url(handler, purpose="fix"):
    verifier = _b64(os.urandom(40))
    state = secrets.token_urlsafe(16)
    redirect = base_url(handler) + "/"      # registered redirect: http://localhost (local) and https://<app>/ (Azure)
    PENDING[state] = {"verifier": verifier, "redirect": redirect, "purpose": purpose, "t": time.time()}
    q = {"client_id": config.CLIENT_ID, "response_type": "code", "redirect_uri": redirect, "response_mode": "query",
         "scope": " ".join(SCOPES[purpose]), "state": state, "prompt": "select_account",
         "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256"}
    return f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/authorize?" + urllib.parse.urlencode(q)


def callback(query):
    st = PENDING.pop(query.get("state", ""), None)
    if not st or "code" not in query:
        return {"ok": False, "detail": query.get("error_description", "sign-in did not complete")}
    confidential = st["redirect"].startswith("https://") and bool(config.CLIENT_SECRET)
    body = {"client_id": config.CLIENT_ID, "grant_type": "authorization_code", "code": query["code"], "redirect_uri": st["redirect"],
            "code_verifier": st["verifier"], "scope": " ".join(SCOPES[st["purpose"]])}
    if confidential:
        body["client_secret"] = config.CLIENT_SECRET
    d = json.load(urllib.request.urlopen(f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/token",
                                         urllib.parse.urlencode(body).encode(), timeout=30))
    tok = d["access_token"]
    if st["purpose"] == "perception":
        from . import auth, secret_store
        claims = json.loads(base64.urlsafe_b64decode(tok.split(".")[1] + "=="))
        user = claims.get("upn") or claims.get("unique_name") or ""
        secret_store.put({"refresh_token": d["refresh_token"], "confidential": confidential, "user": user, "created": int(time.time())})
        auth.perception_token.get(force=True)
        msgs = [f"Perception connected as {user}."]
        try:                                  # onboarding sets up every Perception agent the tenant doesn't have yet
            from . import agents_setup
            made = agents_setup.setup_missing(auth.copilot_token())
            ok = [m["name"] for m in made if m["ok"]]
            bad = [f"{m['name']} ({m['detail']})" for m in made if not m["ok"]]
            if ok:
                msgs.append("Set up: " + ", ".join(ok) + ".")
            if bad:
                msgs.append("Could not set up: " + "; ".join(bad))
            if not made:
                msgs.append("All Perception agents were already set up.")
        except Exception as e:
            msgs.append("Agent setup skipped: " + str(e)[:160])
        return {"ok": True, "fixed": msgs}
    rep = onboard.check()
    done = [f"{d['agent']}: added {', '.join(d['added'])}" for d in onboard.fix(rep, tok)]
    try:
        dev = onboard.check_device_access(rep, tok)
        done += [f"{m['name']}: added to device-access group" for m in onboard.fix_device_access(dev, tok)]
    except Exception as e:
        done.append("device-access check skipped: " + str(e)[:120])
    return {"ok": True, "fixed": done or ["nothing needed fixing"]}
