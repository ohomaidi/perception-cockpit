"""Interactive admin sign-in (authorization code + PKCE, localhost redirect) for onboarding steps that change
the tenant. The token lives only in memory for the one operation; nothing is written to disk."""
import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import config


def _b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def admin_token(scopes, login_hint=None, timeout=300):
    verifier = _b64(os.urandom(40))
    challenge = _b64(hashlib.sha256(verifier.encode()).digest())
    state = secrets.token_urlsafe(16)
    got = {}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(self.path).query))
            if q.get("state") == state:
                got.update(q)
            ok = "code" in q
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(("<html><body style='font:16px system-ui;background:#03050B;color:#F2F3FA;padding:40px'>"
                              + ("Signed in. You can close this tab and return to the cockpit." if ok else
                                 "Sign-in did not complete: " + q.get("error_description", "unknown error"))
                              + "</body></html>").encode())

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.timeout = timeout
    redirect = f"http://localhost:{srv.server_port}"
    params = {"client_id": config.CLIENT_ID, "response_type": "code", "redirect_uri": redirect, "response_mode": "query",
              "scope": " ".join(scopes), "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
              "prompt": "select_account"}
    if login_hint:
        params["login_hint"] = login_hint
    url = f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/authorize?" + urllib.parse.urlencode(params)
    print("Opening the browser for an admin sign-in. If it does not open, visit:\n" + url, file=sys.stderr)
    subprocess.run(["open", url], check=False)
    while "code" not in got and "error" not in got:
        srv.handle_request()
        if not got:
            break
    srv.server_close()
    if "code" not in got:
        raise RuntimeError("Admin sign-in failed: " + got.get("error_description", got.get("error", "timed out")))
    body = urllib.parse.urlencode({"client_id": config.CLIENT_ID, "grant_type": "authorization_code", "code": got["code"],
                                   "redirect_uri": redirect, "code_verifier": verifier, "scope": " ".join(scopes)}).encode()
    tok = json.load(urllib.request.urlopen(f"https://login.microsoftonline.com/{config.TENANT_ID}/oauth2/v2.0/token", body, timeout=30))
    return tok["access_token"]
