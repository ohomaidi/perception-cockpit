"""Incident watchdog (read-only in Phase 1).

Reads Defender incidents through Graph (app-only) and checks whether a Perception session covers
each one (incident id or any of its alert ids appears in a session's inputs). Active incidents with
no session after UNCOVERED_AFTER_MIN raise an 'uncovered' event. Phase 3 adds starting a session.
"""
import json
import logging
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from . import auth, config, sources, triage

log = logging.getLogger("watchdog")
GRAPH = "https://graph.microsoft.com/v1.0/security/incidents"


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _times(inc):
    """The clock points the response-time metrics need: first malicious activity in any alert, and when it was resolved."""
    al = inc.get("alerts") or []
    first = min([a.get("firstActivityDateTime") for a in al if a.get("firstActivityDateTime")] or [None], key=lambda x: x or "")
    resolved = None
    if inc.get("status") == "resolved":
        rs = [a.get("resolvedDateTime") for a in al if a.get("resolvedDateTime")]
        resolved = max(rs) if rs else inc.get("lastUpdateDateTime")
    found = _assets(al)
    more = {"assets_left_out": len(found) - MOST_ASSETS} if len(found) > MOST_ASSETS else {}
    return {"first_activity": first, "resolved_at": resolved, "assets": found[:MOST_ASSETS], **more}


MOST_ASSETS = 100        # kept per incident; devices and accounts first, IP addresses last
_FIRST = ("device", "identity", "workload", "ip")


def _assets(alerts):
    """The endpoints, identities and workloads in an incident's alert evidence: their names (for highlighting in reports), and
    what a step about them needs: what people call them, Defender's IDs, tags, and the part each one played in the attack."""
    out = {}
    for a in alerts:
        for e in a.get("evidence") or []:
            t = (e.get("@odata.type") or "").rsplit(".", 1)[-1]
            ua, app = e.get("userAccount") or {}, t in ("cloudApplicationEvidence", "servicePrincipalEvidence")
            machine, account = [e.get("mdeDeviceId"), e.get("azureAdDeviceId"), (e.get("vmMetadata") or {}).get("resourceId")], [ua.get("azureAdUserId"), ua.get("userSid")]
            for name, kind, ids in ((e.get("deviceDnsName") or e.get("hostName"), "device", machine), (ua.get("userPrincipalName"), "identity", account),
                                    (ua.get("accountName") if t == "userEvidence" else None, "identity", account), (e.get("resourceName"), "workload", [e.get("resourceId")]),
                                    (e.get("mailboxPrimaryAddress"), "identity", account), (e.get("ipAddress"), "ip", []), (e.get("displayName") if app else None, "workload", [e.get("servicePrincipalObjectId")])):
                if not name or len(str(name)) < 3:
                    continue
                x = out.setdefault(str(name), {"n": str(name), "t": kind})
                x["t"] = min(x["t"], kind, key=_FIRST.index)            # a virtual machine can be both a cloud resource and a device
                own = kind != "identity" or t in ("userEvidence", "mailboxEvidence")     # a process also names an account: its tags and role are not the account's
                for k, new in (("ids", ids), ("tags", e.get("tags") if own else None), ("roles", e.get("roles") if own else None), ("what", ["app"] if app else None),
                               ("called", [ua.get("displayName")] if kind == "identity" else None)):
                    new = [str(v) for v in new or [] if v and str(v) not in x.get(k, [])]
                    if new:
                        x[k] = (x.get(k, []) + new)[:12]
    return sorted(out.values(), key=lambda x: _FIRST.index(x["t"]))


def _parse(ts):
    """Graph timestamps are UTC with up to 7 fractional digits; Python 3.9 can't parse those directly."""
    return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


def _taken(inc):
    """Assigned to a person. Defender's own automation can be an owner too, but it has no sign-in name."""
    return "@" in str(inc.get("assignedTo") or "")


class Watchdog:
    def __init__(self, store):
        self.store = store
        self.status = {"last_poll": None, "last_error": None, "incidents": 0, "uncovered": 0, "auto_started": 0}
        self.actions = None  # set by run.py; starts agents on uncovered incidents when automation allows

    def _get(self, url):
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + auth.graph_token.get()})
        return json.load(urllib.request.urlopen(req, timeout=60))

    def fetch(self):
        since = datetime.now(timezone.utc) - timedelta(days=config.INCIDENT_LOOKBACK_DAYS)
        q = urllib.parse.urlencode({"$filter": f"createdDateTime ge {_iso(since)}", "$expand": "alerts",
                                    "$top": "50", "$orderby": "createdDateTime desc"})
        url, out = f"{GRAPH}?{q}", []
        while url:
            d = self._get(url)
            out += d.get("value", [])
            url = d.get("@odata.nextLink")
        return out

    def _session_inputs(self):
        """value -> [session ids] for every input of every known session, and of runs started here but not collected yet."""
        idx = {}
        rows = [(r["id"], json.loads(r["raw"] or "{}").get("inputs") or []) for r in self.store.q("SELECT id, raw FROM sessions")]
        rows += [(r["session_id"], json.loads(r["inputs"] or "[]")) for r in
                 self.store.q("SELECT session_id, inputs FROM actions WHERE status='started' AND session_id IS NOT NULL AND session_id NOT IN (SELECT id FROM sessions)")]
        for sid, inputs in rows:
            for i in inputs:
                vals = i.get("values") or [i.get("value")]
                for v in vals:
                    if v:
                        idx.setdefault(str(v), []).append(sid)
        return idx

    @staticmethod
    def in_business_hours():
        from .actions import profile
        from .scheduler import local_now
        plan = profile().get("plan") or {}
        if not plan.get("business_hours"):
            return True
        now, (opens, closes) = local_now(), plan["business_hours"][:2]
        hm, work = now.strftime("%H:%M"), plan.get("workdays", [1, 2, 3, 4, 5])
        today, yesterday = now.isoweekday() % 7, (now.isoweekday() - 1) % 7
        if opens < closes:
            return today in work and opens <= hm < closes
        if opens == closes:                                       # 00:00 to 00:00: open all day
            return today in work
        return (today in work and hm >= opens) or (yesterday in work and hm < closes)      # past midnight

    @staticmethod
    def mentions(terms, text):
        """Does the text name one of these? Whole words, so 'lab' is not found in 'available'; 'lab*' takes any ending."""
        for t in terms or []:
            t = str(t).lower().split(":")[-1].strip()
            end = "" if t.endswith("*") else r"(?![a-z0-9])"
            if t.strip("*") and re.search(r"(?<![a-z0-9])" + re.escape(t.rstrip("*")) + end, text):
                return True
        return False

    def covered_since(self, wd, dry):
        """What the rules cover, with the moment each part was switched on: incidents from before it are left alone, so
        switching on (or going live) never starts agents on everything that happened to be open."""
        low = lambda xs: {str(x).lower() for x in xs or []}
        inv = low(wd.get("severities", ["high", "medium"])) | low(wd.get("after_hours_severities")) | ({"jewel"} if wd.get("crown_jewels") else set())
        tri = wd.get("triage") or {}
        now, saved = _iso(datetime.now(timezone.utc) - timedelta(minutes=2)), json.loads(self.store.meta("wd_covers") or "null")
        if saved is None:                                         # an earlier version kept one time for everything
            old = self.store.meta("wd_enabled_at")
            saved = {"dry": dry, **({"any": old} if old else {})}
        same = saved.get("dry") == dry
        out = {"dry": dry}
        if wd.get("enabled"):
            for part, on in (("inv", inv), ("tri", low(tri.get("severities")) if tri.get("enabled") else set())):
                out[part] = {s: ((saved.get(part) or {}).get(s) or saved.get("any") or now) if same else now for s in on}
            was = saved.get("src")                                # none yet: the sources worked before this choice existed
            out["src"] = {s: ((was or {}).get(s) or (now if was else "0")) if same else now for s in sources.clean(wd.get("sources"))}
        if out != saved:
            self.store.meta("wd_covers", json.dumps(out))
        return out

    @staticmethod
    def triable(inc, wd):
        """The alerts worth starting the Triage Agent on: ones it supports and may read, and still open (it leaves resolved ones alone)."""
        return [a for a in inc.get("alerts") or [] if triage.supported(a) and not sources.blocked([a], wd.get("sources")) and str(a.get("status") or "").lower() != "resolved"]

    def auto_start(self, inc, age):
        from .actions import automation
        a = automation()
        wd = a.get("watchdog", {})
        since = self.covered_since(wd, bool(a.get("dry_run")))
        if not wd.get("enabled") or sources.blocked(inc.get("alerts"), wd.get("sources")):
            return                                                # the agent could not read it: a paid run that ends with 403
        severity = (inc.get("severity") or "").lower()
        low = lambda xs: [str(x).lower() for x in xs or []]
        day_sev, late = low(wd.get("severities", ["high", "medium"])), wd.get("after_hours_severities")
        closed = late is not None and not self.in_business_hours()
        sev = low(late) if closed else day_sev                    # [] after hours = wait until business hours
        text = " ".join(str(inc.get(k) or "") for k in ("displayName", "tags", "customTags", "systemTags")).lower()
        assets = _assets(inc.get("alerts") or [])
        tags = " ".join(str(e.get("tags") or "") for al in inc.get("alerts") or [] for e in al.get("evidence") or []).lower()
        everything = " ".join([text, tags, *(x["n"].lower() for x in assets)])
        jewel = self.mentions(wd.get("crown_jewels"), everything)       # always investigated
        machines = [x["n"].lower() for x in assets if x["t"] == "device"]
        labs = wd.get("exclusions")
        # a lab machine next to a real one is still a real incident: skipped only when the lab is all there is
        if not jewel and (self.mentions(labs, text) or (machines and all(self.mentions(labs, m) for m in machines))):
            return
        if not jewel and _taken(inc):                             # a person has it: agents take what nobody picked up
            return
        fresh = lambda part, what: wd.get("include_backlog") or inc["createdDateTime"][:19] >= (since.get(part, {}).get(what) or "9")[:19]
        src = sources.keys(inc.get("alerts")) & {*sources.clean(wd.get("sources")), "other"}
        if "other" not in src and not any(fresh("src", k) for k in src):
            return                                                # its source was selected after this incident came in
        if age < timedelta(minutes=wd.get("after_min", 15)) or age > timedelta(hours=wd.get("max_age_hours", 48)):
            return
        pb, tri = wd.get("playbook", "Investigate attack"), wd.get("triage") or {}
        if not ((jewel and fresh("inv", "jewel")) or severity in sev):
            waiting = closed and not late and day_sev             # the customer asked agents to wait until they open
            if tri.get("enabled") and severity in low(tri.get("severities")) and severity not in day_sev and not waiting and fresh("tri", severity):
                for a in self.triable(inc, wd)[:int(tri.get("max_alerts_per_incident", 5))]:
                    self.actions.start("watchdog", "Triage alert", self.actions.inputs_for("Triage alert", a["id"]), f"wd:alert:{a['id']}",
                                       reason=f"Triage: no agent on #{inc['id']} ({inc.get('severity')})")
            return
        if not (jewel and fresh("inv", "jewel")) and not fresh("inv", severity):
            return
        most = int(wd.get("max_per_day") or 0)                    # set to fit the budget; never holds back what matters most
        if most and severity != "high" and not jewel and self.actions.today_count("watchdog", pb) >= most:
            return
        if pb == "Triage alert":
            for a in self.triable(inc, wd):
                self.actions.start("watchdog", pb, self.actions.inputs_for(pb, a["id"]), f"wd:alert:{a['id']}",
                                   reason=f"No agent on #{inc['id']} after {int(age.total_seconds() // 60)} min")
        else:
            r = self.actions.start("watchdog", pb, self.actions.inputs_for(pb, inc["id"], kind="defenderIncidentId"), f"wd:incident:{inc['id']}",
                                   reason=f"No agent on #{inc['id']} ({inc.get('severity')}) after {int(age.total_seconds() // 60)} min")
            if r.get("status") == "started":
                self.status["auto_started"] += 1

    def poll(self):
        incidents = self.fetch()
        idx = self._session_inputs()
        now = datetime.now(timezone.utc)
        if self.actions:                                          # the count starts at going live, not at the first incident after it
            from .actions import automation
            a = automation()
            self.covered_since(a.get("watchdog", {}), bool(a.get("dry_run")))
        uncovered = 0
        for inc in incidents:
            iid = str(inc["id"])
            alert_ids = [a["id"] for a in inc.get("alerts", [])]
            covered = sorted({s for k in [iid] + alert_ids for s in idx.get(k, [])})
            known = self.store.q("SELECT id FROM incidents WHERE id=?", (iid,))
            self.store.x("""INSERT OR REPLACE INTO incidents VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                         (iid, inc.get("displayName"), inc.get("severity"), inc.get("status"),
                          inc.get("classification"), inc.get("createdDateTime"), inc.get("lastUpdateDateTime"),
                          json.dumps(alert_ids), json.dumps(covered), inc.get("incidentWebUrl"),
                          json.dumps({**{k: inc.get(k) for k in ("determination", "assignedTo", "tags")}, **_times(inc),
                                      "alerts": [{k: a.get(k) for k in ("id", "title", "serviceSource", "detectionSource")} for a in inc.get("alerts", [])]})))
            base = {"session": None, "incident": iid, "title": inc.get("displayName"),
                    "severity": inc.get("severity"), "url": inc.get("incidentWebUrl")}
            evs = []
            if not known:
                evs.append({**base, "id": f"i:{iid}:new", "t": inc["createdDateTime"], "kind": "incident_new",
                            "alerts": len(alert_ids)})
            created = _parse(inc["createdDateTime"])
            if (not covered and inc.get("status") in ("active", "inProgress")
                    and now - created > timedelta(minutes=config.UNCOVERED_AFTER_MIN)):
                uncovered += 1
                evs.append({**base, "id": f"i:{iid}:uncovered",
                            "t": _iso(created + timedelta(minutes=config.UNCOVERED_AFTER_MIN)),
                            "kind": "uncovered",
                            "text": f"No agent has picked this up after {config.UNCOVERED_AFTER_MIN} minutes"})
            # auto_start applies the wait set on the Schedule page (after_min), not the 'uncovered' warning time above
            if self.actions and not covered and inc.get("status") in ("active", "inProgress"):
                try:
                    self.auto_start(inc, now - created)
                except Exception as e:      # one incident that cannot be handled must not stop the ones after it
                    log.warning("incident %s: %s", iid, e)
                    self.status["last_error"] = f"{type(e).__name__}: {e}"[:300]
            for s in covered:
                evs.append({**base, "id": f"i:{iid}:cov:{s}", "t": inc["createdDateTime"], "kind": "covered",
                            "session_id": s})
            self.store.add_events(evs)
        self.status.update(last_poll=time.time(), incidents=len(incidents), uncovered=uncovered)
