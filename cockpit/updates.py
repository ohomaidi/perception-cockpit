"""New versions: finding them, and installing one when an admin asks.

releases.json lists every version, newest first; the first entry is the version this code is. When a new entry reaches the
main branch, the release workflow builds its image, then publishes a GitHub release with the same file attached. The cockpit
reads that file from the latest release, so it only ever offers a version whose image exists.

Installing (Azure only): the cockpit's managed identity puts the new version's image on its own container app. Azure starts
it next to the running one and switches over once it is ready. During the switch both run, so this one stops starting
agents and accepting changes, after a last snapshot for the new one to begin from. If the new one does not start, the
version that was running is put back.

Two permissions decide whether it works: the person needs the Admin role in the cockpit (access.py), and the cockpit's
identity needs Container Apps Contributor on that app (deploy/build_template.py). Each has its own message when it is missing.
"""
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

from . import access, bootstrap, config

log = logging.getLogger("updates")
RELEASES = json.loads((config.ROOT / "cockpit" / "releases.json").read_text())
VERSION = RELEASES[0]["version"]
IMAGE = "ghcr.io/ohomaidi/perception-cockpit"
REPO = "https://github.com/ohomaidi/perception-cockpit"
FEED = REPO + "/releases/latest/download/releases.json"
CHECK_EVERY_S, AGAIN_AFTER_S = 6 * 3600, 30      # by itself; and at most this often when people press Check now
START_LIMIT_S, POLL_S = 600, 5                   # a new version normally takes one to two minutes

STATE = {"phase": "idle"}                        # idle | preparing | starting | undoing
FOUND = {"at": 0.0, "releases": None, "error": None}
_lock, _check_lock = threading.Lock(), threading.Lock()


class Problem(Exception):
    """Why an update cannot go ahead, in words for the person who asked. command: what someone with Azure access can run."""

    def __init__(self, kind, title, text, command=None, status=409):
        super().__init__(text)
        self.kind, self.title, self.text, self.command, self.status = kind, title, text, command, status


def number(v):
    """'1.10.2' -> (1, 10, 2), or None for anything that is not a version."""
    m = re.fullmatch(r"(\d{1,6})\.(\d{1,6})\.(\d{1,6})", str(v or ""))
    return tuple(map(int, m.groups())) if m else None


# ---------------------------------------------------------------- finding
def _fetch():
    req = urllib.request.Request(FEED, headers={"User-Agent": "perception-cockpit"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.loads(r.read(500_000))
    out = [{"version": x["version"], "date": str(x.get("date") or "")[:10], "notes": [str(n)[:400] for n in x.get("notes") or []][:20]}
           for x in d if number(x["version"])]
    if not out:
        raise ValueError("no versions in the list")
    return sorted(out, key=lambda x: number(x["version"]), reverse=True)


def check(max_age=CHECK_EVERY_S):
    """Look for the latest version, unless that was done less than max_age seconds ago. A failed look keeps what was known."""
    with _check_lock:
        if time.time() - FOUND["at"] < (min(max_age, 1800) if FOUND["error"] else max_age):
            return
        try:
            FOUND.update(releases=_fetch(), error=None)
        except urllib.error.HTTPError as e:
            FOUND["error"] = "No version has been published yet." if e.code == 404 else f"GitHub answered with an error ({e.code}). Try again later."
        except (ValueError, KeyError, TypeError, AttributeError):
            FOUND["error"] = "The list of versions on GitHub could not be read. Try again later."
        except OSError as e:
            log.warning("looking for a new version: %s", e)
            FOUND["error"] = "The cockpit could not reach github.com. If your network blocks it, allow github.com and release-assets.githubusercontent.com."
        FOUND["at"] = time.time()


def newer():
    """The versions after this one, newest first."""
    return [r for r in FOUND["releases"] or [] if number(r["version"]) > number(VERSION)]


# ---------------------------------------------------------------- what the Updates page shows
def busy():
    return STATE["phase"] != "idle"


def in_azure():
    return bool(config.ENV.get("COCKPIT_ARM_APP_ID"))


def _names(store):
    who = [a["name"] or a["email"] for a in access.admins(store)]
    return " or ".join([", ".join(who[:-1]), who[-1]] if len(who) > 1 else who) or "an admin of this cockpit"


def status(store, person):
    new, admin = newer(), person.get("role") == "admin"
    failed = json.loads(store.meta("update:failed") or "null")
    return {"version": VERSION, "date": RELEASES[0]["date"], "notes": RELEASES[0]["notes"], "latest": new[0]["version"] if new else None, "new": new,
            "checked": datetime.fromtimestamp(FOUND["at"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if FOUND["at"] else None,
            "error": FOUND["error"], "in_azure": in_azure(), "admin": admin, "ask": _names(store), "all_versions": REPO + "/releases",
            "state": {k: v for k, v in STATE.items() if k != "app"},
            "failed": failed if failed and new and failed["to"] == new[0]["version"] else None}


def not_allowed(store, person):
    """For the person who presses Install without the Admin role."""
    return {"error": "needs_role", "status": "refused", "need": "admin", "have": person["role"], "kind": "role",
            "title": "You don't have permission to install updates",
            "detail": f"Your role is {access.LABEL.get(person['role'], 'none')}. Only an Admin can update the cockpit. Ask {_names(store)}. Nothing was changed."}


# ---------------------------------------------------------------- Azure
def _names_in_azure(rid):
    p = rid.strip("/").split("/")
    return p[3], p[-1]                               # resource group, container app


def _azure(method, path, body=None):
    """(status, answer) from Azure as the cockpit's own identity."""
    try:
        token = bootstrap._mi("https://management.azure.com/")
    except Exception as e:
        log.warning("identity token: %s", e)
        group, app = _names_in_azure(config.ENV["COCKPIT_ARM_APP_ID"])
        raise Problem("identity", "The cockpit could not sign in to Azure", f"Azure did not accept the cockpit's identity. In the Azure portal, open the container app {app}, "
                      "choose Identity, and check that its user-assigned identity is still there. Nothing was changed.", status=502)
    try:
        return bootstrap._req(method, f"https://management.azure.com{path}?api-version={bootstrap.ARM_API}", token, body)
    except OSError as e:
        log.warning("azure: %s", e)
        raise Problem("network", "Azure could not be reached", "The cockpit could not reach management.azure.com. Try again in a few minutes.", status=502)


def _refused(code, d, to):
    """Azure's refusal, in words that say who can fix it."""
    rid = config.ENV["COCKPIT_ARM_APP_ID"]
    group, app = _names_in_azure(rid)
    err = d.get("error") if isinstance(d.get("error"), dict) else {}
    why = err.get("code") or ""
    by_hand = f"az containerapp update -g {group} -n {app} --image {IMAGE}:{to}"
    if why == "RequestDisallowedByPolicy":
        return Problem("policy", "An Azure policy blocked the update", "Your organisation's Azure policy does not allow this change. Ask whoever manages Azure Policy to allow images "
                       f"from ghcr.io on {app}. Nothing was changed. Azure said: {str(err.get('message') or '')[:300]}", status=403)
    if why == "ScopeLocked":
        return Problem("lock", "The cockpit is locked in Azure", f"The resource group {group} or the app {app} has a lock that stops changes. Ask an Azure owner to remove it, then try again. "
                       "Nothing was changed.", status=409)
    if code in (401, 403):
        return Problem("azure_role", "The cockpit doesn't have permission to update itself in Azure",
                       f"You are allowed to update, but the cockpit's own identity is not: it needs the Container Apps Contributor role on the container app {app}. "
                       "Ask an Owner of that resource group to run this, wait five minutes, and try again. Nothing was changed.",
                       f"az role assignment create --assignee {os.environ.get('AZURE_CLIENT_ID') or '<identity client ID>'} "
                       f"--role 'Container Apps Contributor' --scope '{rid}'", 403)
    return Problem("azure", "Azure did not accept the update", f"Nothing was changed. Azure said: {bootstrap._err(d)[:300]}", by_hand, 502)


def _with_image(app, image):
    """The app's template with the cockpit's image replaced; other containers are left alone. None when it runs another image."""
    t = json.loads(json.dumps(app["properties"]["template"]))
    ours = [c for c in t["containers"] if re.match(re.escape(IMAGE) + r"[:@]", c.get("image") or "")]
    for c in ours:
        c["image"] = image
    if t.get("revisionSuffix"):
        t["revisionSuffix"] = None                   # a fixed name would clash with the revision that has it now
    return t if ours else None


# ---------------------------------------------------------------- installing
def install(store, want):
    """Start installing the latest version. Raises Problem. Returns once Azure has accepted it; the rest happens in _follow."""
    if not in_azure():
        raise Problem("local", "This cockpit can't update itself", "It does not run in Azure. Get the new version the way you installed this one: git pull, or docker pull "
                      f"{IMAGE}:latest, then start it again.")
    with _lock:
        if busy():
            raise Problem("busy", "An update is already on its way", f"{STATE.get('by') or 'Someone'} started it. This page shows how it is going.")
        check(AGAIN_AFTER_S)
        new = newer()
        if not new:
            raise Problem("check" if FOUND["error"] else "current", "The latest version could not be found" if FOUND["error"] else "This is already the latest version",
                          FOUND["error"] or f"The cockpit runs {VERSION}.", status=502 if FOUND["error"] else 409)
        to = new[0]["version"]
        if want != to:                               # published while the page was open: they agreed to another version
            raise Problem("changed", f"Version {to} has just come out", "Read what is new in it, then install it.")
        STATE.clear()
        STATE.update(phase="preparing", to=to, by=access.who(), since=time.time())
    try:
        rid = config.ENV["COCKPIT_ARM_APP_ID"]
        code, app = _azure("GET", rid)
        if code != 200:
            raise _refused(code, app, to)
        template = _with_image(app, f"{IMAGE}:{to}")
        if not template:
            raise Problem("image", "This cockpit runs an image from somewhere else", f"Updates come from {IMAGE}, and this app uses another image. Whoever set that up in Azure has to update it there. "
                          "Nothing was changed.")
        before = {"revision": app["properties"].get("latestRevisionName"), "image": next(c["image"] for c in app["properties"]["template"]["containers"] if c["image"].startswith(IMAGE))}
        store.meta("update:failed", "")
        access.record(store, "Started an update", f"{VERSION} to {to}")
        _hand_over(store)
        code, d = _azure("PATCH", rid, {"properties": {"template": template}})
        if code not in (200, 201, 202):
            raise _refused(code, d, to)
    except BaseException as e:
        _resume(store)
        if isinstance(e, Problem):
            access.record(store, "The update did not start", e.title)
        raise
    STATE["phase"] = "starting"
    threading.Thread(target=_follow, args=(store, to, before), daemon=True).start()
    return {"ok": True, "to": to}


def _hand_over(store):
    """The last snapshot from this version: whatever starts next begins from it, and nothing here writes over it."""
    try:
        store.backup()
    except Exception as e:
        log.warning("snapshot before the update: %s", e)
        raise Problem("data", "The cockpit could not save its data first", "It saves everything before it updates, and the storage share did not answer. Nothing was changed. Try again in a few minutes.", status=502)
    store.frozen = True


def _resume(store):
    store.frozen = False
    STATE.clear()
    STATE["phase"] = "idle"


def _follow(store, to, before):
    """Watch the new version start. Normally Azure stops this process as soon as it has. If it does not start, go back."""
    rid, end, why = config.ENV["COCKPIT_ARM_APP_ID"], time.monotonic() + START_LIMIT_S, f"It was not ready after {START_LIMIT_S // 60} minutes."
    ready = False
    while time.monotonic() < end:
        time.sleep(POLL_S)
        try:
            code, app = _azure("GET", rid)
            p = app.get("properties") or {}
            name = p.get("latestRevisionName")
            if code != 200:
                continue
            if name == before["revision"]:
                if p.get("provisioningState") == "Failed":
                    why = "Azure could not create it."
                    break
                continue
            ready = p.get("latestReadyRevisionName") == name
            if ready:
                continue                             # Azure is switching over; this process is about to be stopped
            code, r = _azure("GET", f"{rid}/revisions/{name}")
            r = (r.get("properties") or {}) if code == 200 else {}
            if r.get("provisioningState") == "Failed":
                why = "Azure said: " + str(r.get("provisioningError") or "the new version could not be started")[:300]
                break
        except Exception as e:                       # one missed look is nothing: keep watching
            log.warning("following the update: %s", e)
    if ready:                                        # the new version runs, yet this one was not stopped: do not undo a good update
        log.warning("version %s is ready but this one is still running", to)
        return _resume(store)
    _undo(store, to, before, why)


def _undo(store, to, before, why):
    log.warning("version %s did not start: %s", to, why)
    by = STATE.get("by") or ""
    _resume(store)
    STATE.update(phase="undoing", to=to, by=by)
    store.meta("update:failed", json.dumps({"to": to, "why": why, "t": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}))
    access.record(store, "The update was undone", f"{to} did not start. Still on {VERSION}. {why}", by="The cockpit", role="")
    _hand_over(store)
    back = f"{IMAGE}:{VERSION}" if before["image"] == IMAGE + ":latest" else before["image"]      # latest is the new version by now
    try:
        code, app = _azure("GET", config.ENV["COCKPIT_ARM_APP_ID"])
        template = _with_image(app, back) if code == 200 else None
        code, d = _azure("PATCH", config.ENV["COCKPIT_ARM_APP_ID"], {"properties": {"template": template}}) if template else (code, app)
        if code in (200, 201, 202):
            time.sleep(START_LIMIT_S)                # Azure replaces this process with the same version, started fresh
        else:
            log.warning("going back to %s: %s", back, bootstrap._err(d))
    except Exception as e:
        log.warning("going back to %s: %s", back, e)
    _resume(store)


# ---------------------------------------------------------------- the rest of the cockpit
def unless_updating(fn):
    """For the loops that start agents: skip a turn during the switch, or the old and the new version could both start one."""
    return lambda: None if busy() else fn()


def started(store):
    """At start: note a change of version in the activity log."""
    was = store.meta("version")
    if was == VERSION:
        return
    failed = json.loads(store.meta("update:failed") or "null")
    if was:
        access.record(store, "Updated the cockpit" if number(VERSION) > (number(was) or (0,)) else "Went back to an earlier version", f"{was} to {VERSION}", by="The cockpit", role="")
    if failed and failed["to"] == VERSION:
        store.meta("update:failed", "")
    store.meta("version", VERSION)


def card(store):
    """For admins, on Today: a new version is ready."""
    new = newer()
    if not new or not in_azure() or busy() or store.meta("ack:update:" + new[0]["version"]) == "1":
        return []
    return [{"kind": "update", "level": 3, "ack": "update:" + new[0]["version"], "title": f"Version {new[0]['version']} of the cockpit is ready",
             "text": (new[0]["notes"] or ["See what is new."])[0], "primary": {"label": "See what's new", "href": "#/updates"}}]
