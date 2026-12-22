"""Cloudflare Access in front of the cockpit (option for hosted test deployments).

Every request through Access carries Cf-Access-Jwt-Assertion, an RS256 JWT signed by the Access team domain.
We verify signature, audience (the Access application's AUD tag), issuer and expiry with the standard library only:
RSA PKCS#1 v1.5 verification is modular exponentiation plus a fixed DigestInfo prefix.

  COCKPIT_CF_ACCESS_TEAM  e.g. zaatarlabs  (team domain zaatarlabs.cloudflareaccess.com)
  COCKPIT_CF_ACCESS_AUD   the Access application's Application Audience (AUD) tag
"""
import base64
import hashlib
import json
import threading
import time
import urllib.request

from . import config

TEAM = config.ENV.get("COCKPIT_CF_ACCESS_TEAM", "")
AUD = config.ENV.get("COCKPIT_CF_ACCESS_AUD", "")
ENABLED = bool(TEAM and AUD)
_KEYS = {"t": 0, "keys": {}}
_LOCK = threading.Lock()
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")


def _b64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _keys(force=False):
    with _LOCK:
        if force or time.time() - _KEYS["t"] > 3600 or not _KEYS["keys"]:
            d = json.load(urllib.request.urlopen(f"https://{TEAM}.cloudflareaccess.com/cdn-cgi/access/certs", timeout=10))
            _KEYS["keys"] = {k["kid"]: (int.from_bytes(_b64(k["n"]), "big"), int.from_bytes(_b64(k["e"]), "big"))
                             for k in d.get("keys", []) if k.get("kty") == "RSA"}
            _KEYS["t"] = time.time()
        return _KEYS["keys"]


def _rsa_ok(n, e, signed, sig):
    k = (n.bit_length() + 7) // 8
    if len(sig) != k:
        return False
    em = pow(int.from_bytes(sig, "big"), e, n).to_bytes(k, "big")
    digest = SHA256_PREFIX + hashlib.sha256(signed).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(digest) - 3) + b"\x00" + digest
    return em == expected


import logging
log = logging.getLogger("cf_access")
_LAST = {"t": 0}


def _why(reason):
    if time.time() - _LAST["t"] > 30:          # at most one line every 30 s
        _LAST["t"] = time.time()
        log.warning("Access token rejected: %s", reason)
    return None


def verify(token):
    """The signed-in email, or None when the token is missing or invalid (the reason is logged, never the token)."""
    if not token:
        return _why("no Cf-Access-Jwt-Assertion header or CF_Authorization cookie")
    if token.count(".") != 2:
        return _why("malformed token")
    try:
        h64, p64, s64 = token.split(".")
        head, claims = json.loads(_b64(h64)), json.loads(_b64(p64))
        if head.get("alg") != "RS256":
            return _why(f"alg {head.get('alg')}")
        keys = _keys()
        if head.get("kid") not in keys:
            keys = _keys(force=True)
        if head.get("kid") not in keys:
            return _why(f"unknown key id {str(head.get('kid'))[:12]}")
        n, e = keys[head["kid"]]
        if not _rsa_ok(n, e, f"{h64}.{p64}".encode(), _b64(s64)):
            return _why("bad signature")
        aud = claims.get("aud")
        if AUD not in (aud if isinstance(aud, list) else [aud]):
            return _why(f"audience mismatch (token {str(aud)[:20]}…, expected {AUD[:12]}…)")
        if claims.get("iss") != f"https://{TEAM}.cloudflareaccess.com":
            return _why(f"issuer {claims.get('iss')}")
        if claims.get("exp", 0) < time.time():
            return _why("expired")
        return claims.get("email") or _why("no email: a service token, not a person")
    except Exception as ex:
        return _why(f"{type(ex).__name__}: {str(ex)[:160]}")
