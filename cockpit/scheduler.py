"""Runs each agent's playbook at its schedule slots (account local time), through Actions.

Inputs per playbook come from profile.json > automation > scheduler:
  Plan for posture remediation  -> none
  Identify attack paths         -> each of recon_subscriptions
  Extract threat intelligence / Protect against a threat -> newest unprocessed post from ti_feeds (an HTTP(S) URL is accepted)
  Assess identity risks         -> identity_targets [{subscription, identity}]
  Web pen test / Protect web app -> never scheduled (needs an approved test window)
A slot fires once, within window_min minutes after its time; missed slots are not back-filled.
"""
import logging
import urllib.request
import xml.etree.ElementTree as ET

from . import config
from .actions import automation, local_now

log = logging.getLogger("scheduler")
NEVER = {"pentest", "remediation"}


def newest_feed_item(store, feeds):
    seen = set(filter(None, (store.meta("ti_seen") or "").split("\n")))
    for url in feeds:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "perception-cockpit/0.1"})
            root = ET.fromstring(urllib.request.urlopen(req, timeout=20).read())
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

    def tick_v2(self, p):
        """Plan v2: one entry per playbook; each due entry takes the next item in its rotation."""
        from . import schedule
        p = schedule.finish(p)
        win = automation().get("scheduler", {}).get("window_min", 10)
        day = local_now().strftime("%Y-%m-%d")
        for e in schedule.due(p, local_now(), win):
            key = f"plan:{e['unique']}:{day}:{e['when']['time']}"
            if self.actions.started_before(key):
                continue
            item, inputs, mark, problem = schedule.runnable(self.store, e, peek=True)
            mark = mark if inputs is not None else problem
            label = (item or {}).get("name") or (item or {}).get("domain") or (item or {}).get("label") or ""
            if inputs is None:
                self.actions._refuse("scheduler", key, e["playbook"], [], f"{e['playbook']} {label}".strip(), mark or "no input")
                continue
            r = self.actions.start("scheduler", e["playbook"], inputs, key, reason=(f"Scheduled: {label}" if label else "Scheduled")[:160])
            if r["status"] not in ("refused", "duplicate"):       # refused by a limit: the same item is still next
                schedule.advance(self.store, e, item)
            if isinstance(mark, tuple) and r["status"] in ("started", "dry_run"):
                from . import ti_lookup
                ti_lookup.mark_seen(self.store, mark[1])
            self.status["fired"] += 1

    def tick(self):
        import time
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
