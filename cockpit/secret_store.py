"""Where the cockpit keeps the one secret it creates itself: the Perception refresh token.

Azure: Key Vault (COCKPIT_KEYVAULT_URI), reached with the container app's managed identity.
Local: a chmod-600 file in the data folder (git-ignored).
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import config

NAME = "perception-refresh-token"


def _mi_token():
    ep, hdr = os.environ.get("IDENTITY_ENDPOINT"), os.environ.get("IDENTITY_HEADER")
    q = {"resource": "https://vault.azure.net", "api-version": "2019-08-01"}
    if os.environ.get("AZURE_CLIENT_ID"):
        q["client_id"] = os.environ["AZURE_CLIENT_ID"]
    req = urllib.request.Request(ep + "?" + urllib.parse.urlencode(q), headers={"X-IDENTITY-HEADER": hdr})
    return json.load(urllib.request.urlopen(req, timeout=15))["access_token"]


def _kv(method, body=None):
    uri = config.ENV["COCKPIT_KEYVAULT_URI"].rstrip("/") + f"/secrets/{NAME}?api-version=7.4"
    req = urllib.request.Request(uri, data=json.dumps(body).encode() if body else None, method=method,
                                 headers={"Authorization": "Bearer " + _mi_token(), "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req, timeout=15))
    except urllib.error.HTTPError as e:
        if e.code == 404:                 # nothing saved yet. Any other answer is a problem, never "nobody has signed in"
            return None
        raise RuntimeError(f"The cockpit could not open its Key Vault (HTTP {e.code}). It tries again by itself.") from None


def _file():
    return config.DATA_DIR / ".perception_token.json"


def get():
    """{'refresh_token', 'confidential', 'user'} or None."""
    if config.ENV.get("COCKPIT_KEYVAULT_URI"):
        r = _kv("GET")
        return json.loads(r["value"]) if r else None
    f = _file()
    return json.loads(f.read_text()) if f.exists() else None


def put(value):
    if config.ENV.get("COCKPIT_KEYVAULT_URI"):
        return _kv("PUT", {"value": json.dumps(value), "contentType": "application/json"})
    f = _file()
    f.write_text(json.dumps(value))
    os.chmod(f, 0o600)
