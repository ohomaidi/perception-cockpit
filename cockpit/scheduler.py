"""Runs each agent's playbook at its schedule slots (account local time), through Actions.

Inputs per playbook come from profile.json > automation > scheduler:
  Plan for posture remediation  -> none
  Identify attack paths         -> each of recon_subscriptions
  Extract threat intelligence / Protect against a threat -> newest unprocessed post from ti_feeds (an HTTP(S) URL is accepted)
  Assess identity risks         -> identity_targets [{subscription, identity}]
  Web pen test / Protect web app -> never scheduled (needs an approved test window)
With a plan from the setup wizard (tick_v2, every current cockpit) each playbook has one entry; see schedule.py. A run
missed while the cockpit was down still starts up to three hours late (website tests never do), and one that was missed
altogether is logged and shown on Today. Changing an entry, or going live, never starts a time that has already passed.
"""
import ipaddress
import json
import logging
import socket
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from datetime import datetime, timedelta, timezone

from . import config
from .actions import automation, local_now

log = logging.getLogger("scheduler")
NEVER = {"pentest", "remediation"}


def _public(url):
    """Only https, and never an address inside a private network or on this machine (file://, the vault, Azure's own endpoints)."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname:
        raise ValueError("a feed address must start with https://")
    for *_, addr in socket.getaddrinfo(u.hostname, u.port or 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(addr[0].split("%")[0]).is_global:
            raise ValueError("a feed address must be on the public internet")


class _PublicRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_feed(url):
    _public(url)
    req = urllib.request.Request(url, headers={"User-Agent": "perception-cockpit"})
    with urllib.request.build_opener(_PublicRedirects).open(req, timeout=20) as r:
        return r.read(5_000_000)


def newest_feed_item(store, feeds):
    seen = set(filter(None, (store.meta("ti_seen") or "").split("\n")))
    for url in feeds:
        try:
            root = ET.fromstring(_read_feed(url))
        except Exception as e:
            log.warning("feed %s: %s", url, e)
            continue
        for item in root.iter("item"):
            link, title = (item.findtext("link") or "").strip(), (item.findtext("title") or "").strip()
            if link and link not in seen:
                return link, title
    return None, None


def mark_seen(store, link):
    seen = [s for s in (store.meta("ti_seen") or "").split("\n") if s][-200:]
    store.meta("ti_seen", "\n".join(seen + [link]))


def plan():
    from .actions import profile
    return profile().get("plan")


class Scheduler:
    def __init__(self, store, actions):
        self.store, self.actions = store, actions
        self.status = {"last_tick": None, "last_error": None, "fired": 0}
        self.later = {}         # key -> local time of the next try, after a run that had nothing to run on or hit a limit

    def due(self):
        """(agent_key, slot_hour) pairs whose slot is within the window right now."""
        win = automation().get("scheduler", {}).get("window_min", 10)
        now = local_now()
        h = now.hour + now.minute / 60
        out = []
        for a in config.ROSTER["agents"]:
            for s in a.get("slots", []):
                if s.get("days") and now.isoweekday() % 7 not in s["days"]:
                    continue
                if 0 <= (h - s["h"]) * 60 < win:
                    out.append((a, s["h"]))
        return out

    # ---------- plan mode: schedules generated from the onboarding questionnaire (cockpit/presets.py) ----------
    def plan_due(self, p):
        win = automation().get("scheduler", {}).get("window_min", 10)
        now = local_now()
        h = now.hour + now.minute / 60
        dow = now.isoweekday() % 7
        for e in p.get("schedules", []):
            hh, mm = e["time"].split(":")
            if dow in e["days"] and 0 <= (h - (int(hh) + int(mm) / 60)) * 60 < win:
                yield e

    def resolve(self, e):
        """Inputs for one plan entry right now, or (None, reason)."""
        from .actions import Actions
        r, pbn = e.get("resolver", {}), e["playbook"]
        kind = r.get("kind")
        if kind == "none":
            return [], None
        if kind == "static":
            if r.get("subscription"):
                return Actions.inputs_for(pbn, r["subscription"]), None
            if r.get("target"):
                inputs = [{"key": "target", "type": "target", "values": [r["target"]]}]
                if pbn == "Run web pen test" and r.get("exclusions"):
                    inputs.append({"key": "target-exclusions", "type": "targetExclusions", "values": r["exclusions"]})
                return inputs, None
        if kind == "rotation":
            items = r.get("items", [])
            if not items:
                return None, "rotation is empty"
            week = local_now().isocalendar()[1]
            slot = sorted(e["days"]).index(local_now().isoweekday() % 7) if (local_now().isoweekday() % 7) in e["days"] else 0
            it = items[(week * max(1, len(e["days"])) + slot) % len(items)]
            if it.get("kind") in ("actor", "tool"):
                from . import ti_lookup
                try:
                    art, why = ti_lookup.newest_for(self.store, it["name"])
                except ti_lookup.TIUnavailable as e:
                    return None, str(e)
                if not art:
                    return None, why
                return ti_lookup.article_input(art), ("ti", art["id"])
            if it.get("kind") == "subscription":
                return Actions.inputs_for(pbn, it["subscription"]), None
            if it.get("kind") == "identity":
                return [{"key": "subscription", "type": "azureSubscriptionId", "values": [it["subscription_id"]]},
                        {"key": "identity", "type": "azureIdentityId", "values": [it["identity_resource_id"]]}], None
        if kind == "feed":
            if "exploited_cves" in r.get("sources", []):
                from . import ti_lookup
                try:
                    art, why = ti_lookup.newest_exploited_cve_article(self.store)
                except ti_lookup.TIUnavailable as e:
                    return None, str(e)
                if not art:
                    return None, why
                return ti_lookup.article_input(art), ("ti", art["id"])
            feeds = list(r.get("urls") or [])
            if "Microsoft Security blog" in r.get("sources", []):
                feeds.append("https://www.microsoft.com/en-us/security/blog/feed/")
            link, title = newest_feed_item(self.store, feeds)
            if not link:
                return None, "no new article in the feeds"
            return Actions.inputs_for(pbn, link, display=title), ("mark", link)
        return None, f"no resolver for {kind}"

    def tick_plan(self, p):
        day = local_now().strftime("%Y-%m-%d")
        for e in self.plan_due(p):
            key = f"plan:{e['id']}:{day}:{e['time']}"
            if self.actions.started_before(key):
                continue
            inputs, extra = self.resolve(e)
            if inputs is None:
                self.actions._record("scheduler", key, e["playbook"], [], "refused", reason=e["why"][:120], detail=extra or "no input")
                continue
            r = self.actions.start("scheduler", e["playbook"], inputs, key, reason=e["why"][:160])
            if isinstance(extra, tuple) and r["status"] in ("started", "dry_run"):
                if extra[0] == "ti":
                    from . import ti_lookup
                    ti_lookup.mark_seen(self.store, extra[1])
                else:
                    mark_seen(self.store, extra[1])
            self.status["fired"] += 1

    AGAIN_MIN = 10

    def _in_force_since(self, p, now):
        """entry -> local time from which its current settings count. A change (or going live) starts a new count, so a
        start time that had already passed when the change was made is not run."""
        dry, out = bool(automation().get("dry_run")), {}
        saved = json.loads(self.store.meta("sched_since") or "{}")
        for e in p["playbooks"]:
            sig = json.dumps([dry, e["enabled"], e["mode"], e["when"]], sort_keys=True)
            old = saved.get(e["unique"])
            out[e["unique"]] = old if old and old[0] == sig else [sig, (now - timedelta(seconds=90)).isoformat()]
        if out != saved:
            self.store.meta("sched_since", json.dumps(out))
        return {u: datetime.fromisoformat(v[1]) for u, v in out.items()}

    def tick_v2(self, p):
        """Plan v2: one entry per playbook; each due entry takes the next item in its rotation."""
        from . import schedule, schedule_api
        p, now = schedule.finish(p, schedule_api.contracts(self.actions.mcp)), local_now()      # an agent set up since the last save counts at once
        win = automation().get("scheduler", {}).get("window_min", 10)
        since = self._in_force_since(p, now)
        starting = list(schedule.due(p, now, win))
        for e, t in starting:
            if t >= since[e["unique"]]:
                key = f"plan:{e['unique']}:{t:%Y-%m-%d}:{e['when']['time']}"
                try:
                    self._run(schedule, e, key, t, now)
                except Exception as ex:           # one playbook that fails must not hold up the others
                    log.warning("%s: %s", key, ex)
                    self.actions._refuse("scheduler", key, e["playbook"], [], "Scheduled", f"could not prepare it: {str(ex)[:200]}")
                    self.later[key] = now + timedelta(minutes=self.AGAIN_MIN)
        for e, t in schedule.recent(p, now):
            key = f"plan:{e['unique']}:{t:%Y-%m-%d}:{e['when']['time']}"
            if (e, t) not in starting and t >= since[e["unique"]] and not self.store.q("SELECT 1 FROM actions WHERE key=? LIMIT 1", (key,)):
                self.actions._refuse("scheduler", key, e["playbook"], [], "Scheduled", f"missed at {t:%H:%M}: the cockpit was not running")
        self.later = {k: t for k, t in self.later.items() if t > now}

    def _run(self, schedule, e, key, t, now):
        if self.actions.started_before(key) or self.later.get(key, now) > now:
            return
        item, inputs, mark, problem = schedule.runnable(self.store, e, peek=True)
        label = (item or {}).get("name") or (item or {}).get("domain") or (item or {}).get("label") or ""
        if inputs is None:
            self.actions._refuse("scheduler", key, e["playbook"], [], f"{e['playbook']} {label}".strip(), problem or "no input")
            self.later[key] = now + timedelta(minutes=self.AGAIN_MIN)
            return
        utc = datetime.now(timezone.utc) - (now - t) - timedelta(minutes=1)
        r = self.actions.start("scheduler", e["playbook"], inputs, key, reason=(f"Scheduled: {label}" if label else "Scheduled")[:160],
                               since=utc.strftime("%Y-%m-%dT%H:%M:%S"))
        if r["status"] not in ("started", "dry_run"):       # the same item is still next
            self.later[key] = now + timedelta(minutes=5)
            return
        schedule.advance(self.store, e, item)
        if isinstance(mark, tuple):
            from . import ti_lookup
            ti_lookup.mark_seen(self.store, mark[1], e["unique"])
        self.status["fired"] += 1

    def tick(self):
        self.status["last_tick"] = time.time()
        p = plan()
        if p and p.get("version") == 2:
            return self.tick_v2(p)
        if p:
            return self.tick_plan(p)
        sched = automation().get("scheduler", {})
        day = local_now().strftime("%Y-%m-%d")
        for a, h in self.due():
            k, pb = a["key"], a.get("playbook")
            if k in NEVER or not pb:
                continue
            base = f"sched:{k}:{day}:{h}"
            if pb == "Plan for posture remediation":
                self.actions.start("scheduler", pb, [], base, reason=f"{a['name']} scheduled at {h:05.2f}")
            elif pb == "Identify attack paths":
                for sub in sched.get("recon_subscriptions", []):
                    self.actions.start("scheduler", pb, self.actions.inputs_for(pb, sub), f"{base}:{sub}", reason=f"Recon scheduled, subscription {sub[:8]}")
            elif pb in ("Extract threat intelligence", "Protect against a threat"):
                if self.actions.started_before(base):
                    continue
                link, title = newest_feed_item(self.store, sched.get("ti_feeds", []))
                if not link:
                    continue
                r = self.actions.start("scheduler", pb, self.actions.inputs_for(pb, link, display=title), base, reason=f"{a['name']}: {title[:80]}")
                if r["status"] in ("started", "dry_run"):
                    mark_seen(self.store, link)
                    self.status["fired"] += 1
            elif pb == "Assess identity risks":
                for t in sched.get("identity_targets", []):
                    inputs = [{"key": "subscription", "type": "azureSubscriptionId", "values": [t["subscription"]]},
                              {"key": "identity", "type": "azureIdentityId", "values": [t["identity"]]}]
                    self.actions.start("scheduler", pb, inputs, f"{base}:{t['identity']}", reason="Identity risk scheduled")
