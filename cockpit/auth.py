"""Token providers with caching. Secrets and tokens are never logged or written to disk.

- Perception (delegated): Azure CLI sign-in for the local build (`az account get-access-token`).
  Phase 5 swaps this for the cockpit app's own sign-in or app-only roles.
- Graph (app-only): client credentials of the "Perception Cockpit" app (SecurityIncident.Read.All).
"""
import base64
import json
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config


class _Cached:
    def __init__(self, fetch):
        self._fetch, self._tok, self._exp, self._lock = fetch, None, 0, threading.Lock()

    def get(self, force=False):
        with self._lock:
            if force or not self._tok or time.time() > self._exp - 300:
                self._tok, self._exp = self._fetch()
            return self._tok


def _app_token(scope):
    body = urllib.parse.urlencode({"client_id": config.CLIENT_ID, "client_secret": config.CLIENT_SECRET,
                                   "scope": scope, "grant_type": "client_credentials"}).encode()
    d = json.load(urllib.request.urlopen(f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/token", body, timeout=30))
    return d["access_token"], time.time() + int(d.get("expires_in", 3600))


class SignInEnded(RuntimeError):
    """Microsoft no longer accepts the Perception sign-in: a person has to sign in again."""


def _renew(body):
    """A new token from the saved sign-in. Microsoft's own reason when it refuses, not just "Bad Request"."""
    url = f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/token"
    try:
        return json.load(urllib.request.urlopen(url, urllib.parse.urlencode(body).encode(), timeout=30))
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read())
        except ValueError:
            raise e
        why = (d.get("error_description") or d.get("error") or "").split("Trace ID")[0].strip()[:240]
        if d.get("error") in ("invalid_grant", "interaction_required", "login_required", "consent_required"):
            raise SignInEnded("The Perception sign-in has ended. Sign in to Perception again in Setup. Microsoft says: " + why) from None
        raise RuntimeError("Microsoft could not renew the Perception sign-in: " + why) from None


def _refresh_perception(saved):
    """Delegated token from the refresh token an admin created in the setup wizard (rotated on every use)."""
    from . import secret_store
    body = {"client_id": config.CLIENT_ID, "grant_type": "refresh_token", "refresh_token": saved["refresh_token"],
            "scope": config.PERCEPTION_SCOPE + " offline_access"}
    if saved.get("confidential"):
        body["client_secret"] = config.CLIENT_SECRET
    d = _renew(body)
    if d.get("refresh_token"):
        secret_store.put({**saved, "refresh_token": d["refresh_token"], "renewed": int(time.time())})
    return d["access_token"], time.time() + int(d.get("expires_in", 3600))


COPILOT_SCOPE = "https://api.securitycopilot.microsoft.com/Medeina.Access"


def copilot_token():
    """Delegated token for the Security Copilot agents API (setting up Perception agents)."""
    from . import secret_store
    saved = secret_store.get()
    if saved:
        body = {"client_id": config.CLIENT_ID, "grant_type": "refresh_token", "refresh_token": saved["refresh_token"],
                "scope": COPILOT_SCOPE + " offline_access"}
        if saved.get("confidential"):
            body["client_secret"] = config.CLIENT_SECRET
        d = _renew(body)
        if d.get("refresh_token"):
            secret_store.put({**saved, "refresh_token": d["refresh_token"], "renewed": int(time.time())})
        return d["access_token"]
    if config.AUTH_MODE == "cli":
        return subprocess.check_output(["az", "account", "get-access-token", "--resource", "https://api.securitycopilot.microsoft.com",
                                        "--tenant", config.TENANT_ID, "--query", "accessToken", "-o", "tsv"], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    raise RuntimeError("Sign in to Perception first: setting up agents needs an administrator's sign-in.")


def perception_identity():
    """Which identity the cockpit uses for Perception: 'signed-in' (wizard sign-in), 'cli' or 'app'."""
    from . import secret_store
    return "signed-in" if secret_store.get() else config.AUTH_MODE


def _perception():
    from . import secret_store
    saved = secret_store.get()       # None when nobody has signed in. A vault that does not answer is an error, not "nobody":
    if saved:                        # an admin connected Perception in the setup wizard
        return _refresh_perception(saved)
    if config.AUTH_MODE == "app":    # app-only: needs Perception application roles granted to the app
        return _app_token("https://api.securitycopilot.microsoft.com/.default")
    return _az_perception()          # local: the operator's Azure CLI sign-in


def _az_perception():
    out = subprocess.check_output(
        ["az", "account", "get-access-token", "--scope", config.PERCEPTION_SCOPE,
         "--tenant", config.TENANT_ID, "--query", "{t:accessToken,e:expires_on}", "-o", "json"],
        text=True, stderr=subprocess.PIPE)
    d = json.loads(out)
    return d["t"], int(d["e"])


def _graph_app():
    body = urllib.parse.urlencode({
        "client_id": config.CLIENT_ID, "client_secret": config.CLIENT_SECRET,
        "scope": config.GRAPH_SCOPE, "grant_type": "client_credentials"}).encode()
    url = f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/token"
    d = json.load(urllib.request.urlopen(url, body, timeout=30))
    # A token lists what was approved when it was made, and lasts an hour. Until everything is approved, ask for a new one
    # every minute, so the cockpit starts working soon after the approval instead of up to an hour later.
    keep = int(d.get("expires_in", 3600))
    return d["access_token"], time.time() + (min(keep, 360) if missing_permissions(d["access_token"]) else keep)


def missing_permissions(token):
    """The application permissions of the cockpit that nobody has approved yet, read from its own Graph token."""
    from .bootstrap import GRAPH_ROLES
    try:
        part = token.split(".")[1]
        have = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("roles") or []
    except (IndexError, ValueError, AttributeError):
        return []                        # not readable: the other checks still say what does not work
    return [r for r in GRAPH_ROLES if r not in have]


perception_token = _Cached(_perception)
graph_token = _Cached(_graph_app)
