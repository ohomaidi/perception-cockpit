"""First run on Azure: the cockpit creates its own app registration (no form fields, no scripts).

The Deploy to Azure button deploys the infrastructure only. On first visit the setup page offers
"Create for me": an admin of this tenant signs in once with a device code (Microsoft's public
Graph Command Line Tools client, so no app registration is needed to start). With that one-time
token the cockpit:
  1. creates (or reuses) its app registration, with every permission it uses and both redirect URIs,
  2. creates its service principal and a client secret,
  3. grants admin consent (application roles and delegated scopes) when the admin may,
  4. stores the secret in Key Vault,
  5. switches on Entra sign-in in front of the app and restarts it with the new identity.
The admin who did this is the cockpit's first admin (COCKPIT_ADMINS on the container); everyone else in the tenant who
signs in waits until an admin gives them a role (access.py).
The token is used for these calls only and never stored.

Only an account in this deployment's own tenant can complete it: the device code is issued by that
tenant's authority, so a stranger who finds the URL first cannot bind it to another directory.
"""
import base64
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from . import config

GRAPH_CLI = "14d82eec-204b-4c2f-b7e8-296a70dab67e"          # Microsoft Graph Command Line Tools (public client)
BOOT_SCOPES = ["https://graph.microsoft.com/Application.ReadWrite.All",
               "https://graph.microsoft.com/AppRoleAssignment.ReadWrite.All",
               "https://graph.microsoft.com/DelegatedPermissionGrant.ReadWrite.All",
               "openid", "profile"]                        # who is signing in: they become the cockpit's first admin
GRAPH = "00000003-0000-0000-c000-000000000000"
SECCOPILOT = "bb3d68c2-d09e-4455-94a0-e323996dbaa3"         # Security Copilot API (Perception)
# Same permissions as deploy/register-app.sh
GRAPH_ROLES = ["SecurityIncident.Read.All", "RoleManagement.Read.Defender", "User.ReadBasic.All",
               "GroupMember.Read.All", "ThreatIntelligence.Read.All", "ThreatHunting.Read.All"]
GRAPH_DELEGATED = ["RoleManagement.ReadWrite.Defender", "GroupMember.ReadWrite.All", "User.Read", "offline_access", "openid", "profile"]
COPILOT_DELEGATED = ["Perception.Operate.All", "Medeina.Access"]
# Roles a customer can also give in Entra (enterprise application, Users and groups). Same IDs in deploy/register-app.sh
APP_ROLES = [{"id": i, "value": "Cockpit." + n, "displayName": "Cockpit " + n, "description": d, "allowedMemberTypes": ["User"], "isEnabled": True}
             for i, n, d in (("7d1f0b52-3c0e-4c0a-9a53-0c1f6a2b1a01", "Admin", "Runs the cockpit: schedule, budget, live or dry run, setup and people."),
                             ("7d1f0b52-3c0e-4c0a-9a53-0c1f6a2b1a02", "Analyst", "Works in the cockpit: starts agents and settles to-do steps."),
                             ("7d1f0b52-3c0e-4c0a-9a53-0c1f6a2b1a03", "Viewer", "Reads everything in the cockpit and changes nothing."))]
ARM_API = "2024-10-02-preview"
CONTRIBUTOR = "b24988ac-6180-42a0-ab88-20f7382dd24c"

STATE = {"phase": "idle"}      # idle | waiting | working | restarting | done | failed
_lock = threading.Lock()


def needed():
    """True on Azure until the cockpit has its own app registration."""
    return bool(config.ENV.get("COCKPIT_ARM_APP_ID")) and not config.CLIENT_ID


def status():
    return {"needed": needed(), **{k: v for k, v in STATE.items() if k != "_dc"}}


# ---------- HTTP helpers ----------
def _req(method, url, token=None, body=None, form=None, headers=None):
    h = dict(headers or {})
    data = None
    if token:
        h["Authorization"] = "Bearer " + token
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        h["Content-Type"] = "application/x-www-form-urlencoded"
    elif body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"error": {"message": raw.decode(errors="replace")[:300]}}


def _err(d):
    e = d.get("error")
    if isinstance(e, dict):
        return e.get("message") or e.get("code") or str(e)
    return d.get("error_description") or str(e or d)[:300]


def _mi(resource):
    ep, hdr = os.environ.get("IDENTITY_ENDPOINT"), os.environ.get("IDENTITY_HEADER")
    q = {"resource": resource, "api-version": "2019-08-01"}
    if os.environ.get("AZURE_CLIENT_ID"):
        q["client_id"] = os.environ["AZURE_CLIENT_ID"]
    req = urllib.request.Request(ep + "?" + urllib.parse.urlencode(q), headers={"X-IDENTITY-HEADER": hdr})
    return json.load(urllib.request.urlopen(req, timeout=15))["access_token"]


def _log(msg):  # shown on the setup page while it works
    STATE.setdefault("log", []).append(msg)


# ---------- device code ----------
def start():
    with _lock:
        if not needed():
            return {"error": "This cockpit already has its app registration."}
        if STATE.get("phase") in ("working", "restarting"):
            return status()
        tenant = config.TENANT_ID
        code, d = _req("POST", f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/devicecode",
                       form={"client_id": GRAPH_CLI, "scope": " ".join(BOOT_SCOPES)})
        if code != 200:
            STATE.clear(); STATE.update(phase="failed", error="Could not start the sign-in: " + _err(d))
            return status()
        gen = STATE.get("gen", 0) + 1          # a new code replaces any earlier one
        STATE.clear()
        STATE.update(gen=gen, phase="waiting", user_code=d["user_code"], verification_uri=d["verification_uri"],
                     expires_at=int(time.time()) + int(d.get("expires_in", 900)), log=[])
        threading.Thread(target=_poll, args=(d, gen), daemon=True).start()
        return status()


def _poll(dc, gen):
    tenant, interval = config.TENANT_ID, int(dc.get("interval", 5))
    deadline = time.time() + int(dc.get("expires_in", 900))
    while time.time() < deadline:
        time.sleep(interval)
        if STATE.get("gen") != gen:
            return
        code, d = _req("POST", f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                       form={"client_id": GRAPH_CLI, "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                             "device_code": dc["device_code"]})
        if code == 200:
            STATE.update(phase="working", user_code=None)
            try:
                provision(d["access_token"], _signed_in(d.get("id_token")))
            except Exception as e:
                STATE.update(phase="failed", error=str(e)[:400])
            return
        err = d.get("error")
        if err == "authorization_pending":
            continue
        if err == "slow_down":
            interval += 5
            continue
        STATE.update(phase="failed", error=("Sign-in was declined." if err == "authorization_declined"
                                            else "Sign-in did not complete: " + (d.get("error_description") or err or "")[:300]))
        return
    if STATE.get("gen") == gen:
        STATE.update(phase="failed", error="The sign-in code expired. Start again.")


def _signed_in(id_token):
    """The admin's sign-in name, from the token Microsoft just returned to us over TLS."""
    try:
        c = json.loads(base64.urlsafe_b64decode(id_token.split(".")[1] + "=="))
        return (c.get("preferred_username") or c.get("oid") or "").strip().lower()
    except Exception:
        return ""


# ---------- the work ----------
class _Graph:
    def __init__(self, token):
        self.t = token

    def __call__(self, method, path, body=None, ok=(200, 201, 204)):
        code, d = _req(method, "https://graph.microsoft.com/v1.0" + path, self.t, body)
        if code not in ok:
            raise RuntimeError(f"{method} {path.split('?')[0]}: {_err(d)}")
        return d


def _sp(g, app_id, tries=1):
    for i in range(tries):
        code, d = _req("GET", f"https://graph.microsoft.com/v1.0/servicePrincipals(appId='{app_id}')", g.t)
        if code == 200:
            return d
        time.sleep(5)
    return None


def _soon(call, tries=6):
    """A new app registration takes a moment to be known everywhere in Entra: "does not exist" right after creating it means wait."""
    for i in range(tries):
        try:
            return call()
        except RuntimeError as e:
            if i == tries - 1 or not re.search(r"does not exist|not found|does not reference a valid", str(e), re.I):
                raise
            time.sleep(5)


ROLE_TRIES, ROLE_WAIT_S = 31, 10


def _patch_app(rid, arm, body, tries=6):
    """Azure refuses a change while it is still busy with the one before (sign-in was switched on a second ago): try again shortly."""
    for i in range(tries):
        code, d = _req("PATCH", f"https://management.azure.com{rid}?api-version={ARM_API}", arm, body)
        if code not in (409, 429, 500, 502, 503, 504) or i == tries - 1:
            return code, d
        time.sleep(10)


def _arm_app():
    """The container app's ARM resource. The deployment gives the cockpit's identity its role on the app as the last step, and
    Azure can take a few minutes to apply it, so wait for that instead of failing."""
    rid = config.ENV["COCKPIT_ARM_APP_ID"]
    tok = _mi("https://management.azure.com/")
    for i in range(ROLE_TRIES):
        code, d = _req("GET", f"https://management.azure.com{rid}?api-version={ARM_API}", tok)
        if code != 403 or i == ROLE_TRIES - 1:
            break
        if i == 0:
            _log("Waiting for Azure to apply the cockpit's own role (up to five minutes)")
        time.sleep(ROLE_WAIT_S)
    if code != 200:
        raise RuntimeError("Could not read this container app in Azure (" + _err(d) + "). The deployment gives the cockpit's identity "
                           "Container Apps Contributor on it; a new role can take a few minutes to apply. Try again shortly.")
    return rid, tok, d


def _kv_put(name, value):
    uri = config.ENV["COCKPIT_KEYVAULT_URI"].rstrip("/") + f"/secrets/{name}?api-version=7.4"
    code, d = _req("PUT", uri, _mi("https://vault.azure.net"), {"value": value})
    if code != 200:
        raise RuntimeError("Could not store the secret in Key Vault: " + _err(d))


def manifest(graph_sp, cop_sp):
    gr = {r["value"]: r["id"] for r in graph_sp.get("appRoles", [])}
    gs = {s["value"]: s["id"] for s in graph_sp.get("oauth2PermissionScopes", [])}
    cs = {s["value"]: s["id"] for s in cop_sp.get("oauth2PermissionScopes", [])}
    return [
        {"resourceAppId": GRAPH, "resourceAccess": [{"id": gr[r], "type": "Role"} for r in GRAPH_ROLES if r in gr] +
                                                   [{"id": gs[s], "type": "Scope"} for s in GRAPH_DELEGATED if s in gs]},
        {"resourceAppId": SECCOPILOT, "resourceAccess": [{"id": cs[s], "type": "Scope"} for s in COPILOT_DELEGATED if s in cs]},
    ]


def grant_consent(g, sp_id, graph_sp, cop_sp):
    """Admin consent through Graph: application roles, then delegated scopes for all users."""
    gr = {r["value"]: r["id"] for r in graph_sp.get("appRoles", [])}
    have = {a["appRoleId"] for a in g("GET", f"/servicePrincipals/{sp_id}/appRoleAssignments").get("value", [])}
    for r in GRAPH_ROLES:
        if r in gr and gr[r] not in have:
            g("POST", f"/servicePrincipals/{graph_sp['id']}/appRoleAssignedTo",
              {"principalId": sp_id, "resourceId": graph_sp["id"], "appRoleId": gr[r]})
    for res, scopes in ((graph_sp, GRAPH_DELEGATED), (cop_sp, COPILOT_DELEGATED)):
        flt = urllib.parse.quote(f"clientId eq '{sp_id}' and resourceId eq '{res['id']}' and consentType eq 'AllPrincipals'")
        cur = g("GET", f"/oauth2PermissionGrants?$filter={flt}").get("value", [])
        if cur:
            g("PATCH", f"/oauth2PermissionGrants/{cur[0]['id']}", {"scope": " ".join(scopes)})
        else:
            g("POST", "/oauth2PermissionGrants", {"clientId": sp_id, "consentType": "AllPrincipals",
                                                  "resourceId": res["id"], "scope": " ".join(scopes)})


def provision(token, admin=""):
    g = _Graph(token)
    rid, arm, app_res = _arm_app()
    host = "https://" + app_res["properties"]["configuration"]["ingress"]["fqdn"]
    _log("Signed in. Setting up the cockpit for " + host)

    graph_sp = _sp(g, GRAPH)
    cop_sp = _sp(g, SECCOPILOT)
    if not cop_sp:
        raise RuntimeError("Perception (Security Copilot) is not set up in this tenant yet. Set it up first, then start again.")
    name = (config.ENV.get("COCKPIT_APP_REGISTRATION") or "").strip()[:120] or "Perception Cockpit (" + host.split("//", 1)[1].split(".", 1)[0] + ")"
    redirects = [host + "/.auth/login/aad/callback", host + "/"]
    body = {"requiredResourceAccess": manifest(graph_sp, cop_sp),
            "web": {"redirectUris": redirects, "implicitGrantSettings": {"enableIdTokenIssuance": True}}}
    flt = urllib.parse.quote("displayName eq '" + name.replace("'", "''") + "'")
    # the name alone proves nothing: another cockpit, or another app altogether, may have it. Ours is the one with this address.
    found = [a for a in g("GET", f"/applications?$filter={flt}&$select=id,appId,appRoles,web").get("value", [])
             if redirects[0] in ((a.get("web") or {}).get("redirectUris") or [])]
    if found:
        app = found[0]
        body["appRoles"] = APP_ROLES + [r for r in app.get("appRoles") or [] if r["id"] not in {x["id"] for x in APP_ROLES}]
        g("PATCH", f"/applications/{app['id']}", body)
        _log("Reused the app registration " + name)
    else:
        app = g("POST", "/applications", {"displayName": name, "signInAudience": "AzureADMyOrg", "appRoles": APP_ROLES, **body})
        _log("Created the app registration " + name)
    sp = _sp(g, app["appId"]) or _soon(lambda: g("POST", "/servicePrincipals", {"appId": app["appId"]}))
    end = (datetime.now(timezone.utc) + timedelta(days=730)).strftime("%Y-%m-%dT%H:%M:%SZ")
    secret = _soon(lambda: g("POST", f"/applications/{app['id']}/addPassword",
                             {"passwordCredential": {"displayName": "cockpit", "endDateTime": end}}))["secretText"]
    _log("Created its client secret (valid two years)")

    consent_url = f"https://login.microsoftonline.com/{config.TENANT_ID}/adminconsent?client_id={app['appId']}&redirect_uri={urllib.parse.quote(host + '/', safe='')}"
    for i in range(6):                     # a brand-new service principal takes a moment to be usable
        try:
            grant_consent(g, sp["id"], graph_sp, cop_sp)
            _log("Granted admin consent")
            STATE["consent_url"] = None
            break
        except RuntimeError as e:
            if "does not exist" in str(e) or "not found" in str(e).lower():
                time.sleep(5)
                continue
            STATE["consent_url"] = consent_url
            _log("Admin consent needs a Global Administrator: " + str(e)[:160])
            break
    else:                                  # still not usable after half a minute: say so, and leave the link
        STATE["consent_url"] = consent_url
        _log("Admin consent could not be granted yet. Setup shows a button for it after the restart.")

    apply(app["appId"], secret, rid, arm, app_res, admin)


def apply(client_id, secret, rid=None, arm=None, app_res=None, admin=""):
    """Store the secret, switch on sign-in, restart the app with its new identity."""
    if not rid:
        rid, arm, app_res = _arm_app()
    _kv_put("client-secret", secret)
    entra = config.ENV.get("COCKPIT_SIGNIN", "entra") == "entra"
    if entra:
        code, d = _req("PUT", f"https://management.azure.com{rid}/authConfigs/current?api-version={ARM_API}", arm, {"properties": {
            "platform": {"enabled": True},
            "globalValidation": {"requireAuthentication": True, "unauthenticatedClientAction": "RedirectToLoginPage",
                                 "excludedPaths": ["/api/health"]},
            "identityProviders": {"azureActiveDirectory": {"enabled": True, "registration": {
                "clientId": client_id, "clientSecretSettingName": "client-secret",
                "openIdIssuer": f"https://login.microsoftonline.com/{config.TENANT_ID}/v2.0"},
                "validation": {"allowedAudiences": [client_id, "api://" + client_id]}}},
            "login": {"preserveUrlFragmentsForLogins": True}}})
        if code not in (200, 201):
            raise RuntimeError("Could not switch on sign-in: " + _err(d))
        _log("Switched on Microsoft Entra sign-in")
    # New revision with the identity: the app restarts, so this is the last step.
    props = app_res["properties"]
    conf = dict(props["configuration"])
    conf["secrets"] = [{"name": "client-secret", "value": secret}]
    tmpl = props["template"]
    from . import updates
    for c in tmpl["containers"]:
        if c.get("image") == updates.IMAGE + ":latest":      # stay on this version until an admin updates; "latest" would change at any restart
            c["image"] = f"{updates.IMAGE}:{updates.VERSION}"
        env = [e for e in c.get("env", []) if e["name"] not in ("CLIENT_ID", "COCKPIT_TRUST_EASYAUTH")]
        if admin and entra:       # with another sign-in in front (Cloudflare) the address may differ: there the first person in is the admin
            had = next((e.get("value") or "" for e in env if e["name"] == "COCKPIT_ADMINS"), "")
            env = [e for e in env if e["name"] != "COCKPIT_ADMINS"] + [{"name": "COCKPIT_ADMINS", "value": ",".join(dict.fromkeys(x for x in [*had.split(","), admin] if x))}]
        env += [{"name": "CLIENT_ID", "value": client_id}, {"name": "COCKPIT_TRUST_EASYAUTH", "value": "1" if entra else "0"}]
        c["env"] = env
    if admin and entra:
        _log("You are this cockpit's first admin")
    STATE.update(phase="restarting", client_id=client_id)
    _log("Restarting with the new sign-in (about a minute)")
    try:
        code, d = _patch_app(rid, arm, {"properties": {"configuration": conf, "template": tmpl}})
        why = "" if code in (200, 201, 202) else _err(d)
    except OSError as e:
        why = str(e)
    if why:
        if entra:                 # sign-in is on but the app has no secret for it: nobody could get in, not even to try again
            _req("PUT", f"https://management.azure.com{rid}/authConfigs/current?api-version={ARM_API}", arm, {"properties": {"platform": {"enabled": False}}})
        raise RuntimeError("Could not restart the app with its new identity: " + why)
    return status()


def manual(client_id, secret, admin=""):
    """For tenants that block device-code sign-in: an admin pastes values from deploy/register-app.sh."""
    if not needed():
        return {"error": "This cockpit already has its app registration."}
    if not (client_id and secret):
        return {"error": "Both the client ID and the secret are needed."}
    client_id, secret, admin = client_id.strip(), secret.strip(), admin.strip().lower()
    if admin and not re.fullmatch(r"[^@\s,;]+@[^@\s,;]+", admin):
        return {"error": "Enter one sign-in name for the first admin, such as sara@contoso.com."}
    # Prove the pair is a working app registration in THIS tenant before switching sign-in over to it.
    code, d = _req("POST", f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/token",
                   form={"client_id": client_id, "client_secret": secret, "grant_type": "client_credentials",
                         "scope": "https://graph.microsoft.com/.default"})
    if code != 200:
        return {"error": "That client ID and secret do not work in this tenant: " + _err(d)[:200]}
    if admin:                    # people often type their mail address; Entra signs them in by user principal name
        v = admin.replace("'", "''")
        flt = urllib.parse.quote(f"userPrincipalName eq '{v}' or mail eq '{v}'")
        code, u = _req("GET", f"https://graph.microsoft.com/v1.0/users?$filter={flt}&$select=id,userPrincipalName", d.get("access_token"))
        if code == 200:          # otherwise consent is still missing: keep what was typed
            if len(u.get("value", [])) != 1:
                return {"error": f"Nobody in this tenant signs in as {admin}. Check the spelling, or leave it empty."}
            admin = u["value"][0]["id"] if "#EXT#" in u["value"][0]["userPrincipalName"] else u["value"][0]["userPrincipalName"].lower()
    STATE.clear(); STATE.update(phase="working", log=["Using the app registration you entered"])
    try:
        return apply(client_id, secret, admin=admin)
    except Exception as e:
        STATE.update(phase="failed", error=str(e)[:400])
        return status()
