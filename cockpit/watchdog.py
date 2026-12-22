"""Incident watchdog (read-only in Phase 1).

Reads Defender incidents through Graph (app-only) and checks whether a Perception session covers
each one (incident id or any of its alert ids appears in a session's inputs). Active incidents with
no session after UNCOVERED_AFTER_MIN raise an 'uncovered' event. Phase 3 adds starting a session.
"""
import json
import logging
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from . import auth, config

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
    return {"first_activity": first, "resolved_at": resolved, "assets": _assets(al)}


def _assets(alerts):
    """Names of the endpoints, identities and workloads in an incident's alert evidence (for highlighting in reports)."""
    out = {}
    for a in alerts:
        for e in a.get("evidence") or []:
            t = (e.get("@odata.type") or "").rsplit(".", 1)[-1]
            ua = e.get("userAccount") or {}
            for name, kind in ((e.get("deviceDnsName") or e.get("hostName"), "device"), (ua.get("userPrincipalName"), "identity"),
                               (ua.get("accountName") if t == "userEvidence" else None, "identity"), (e.get("resourceName"), "workload"),
                               (e.get("mailboxPrimaryAddress"), "identity"), (e.get("ipAddress"), "ip"), (e.get("displayName") if t in ("cloudApplicationEvidence", "servicePrincipalEvidence") else None, "workload")):
                if name and len(str(name)) >= 3:
                    out[str(name)] = kind
    return [{"n": k, "t": v} for k, v in list(out.items())[:40]]


def _parse(ts):
    """Graph timestamps are UTC with up to 7 fractional digits; Python 3.9 can't parse those directly."""
    return datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)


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
        """value -> [session ids] for every input of every known session."""
        idx = {}
        for r in self.store.q("SELECT id, raw FROM sessions"):
            for i in json.loads(r["raw"] or "{}").get("inputs", []):
                vals = i.get("values") or [i.get("value")]
                for v in vals:
                    if v:
                        idx.setdefault(str(v), []).append(r["id"])
        return idx

    @staticmethod
    def in_business_hours():
        from .actions import profile
        from .scheduler import local_now
        plan = profile().get("plan") or {}
        if not plan.get("business_hours"):
            return True
        now = local_now()
        hm = now.strftime("%H:%M")
        return (now.isoweekday() % 7) in plan.get("workdays", [1, 2, 3, 4, 5]) and plan["business_hours"][0] <= hm < plan["business_hours"][1]

    def auto_start(self, inc, age):
        from .actions import automation
        wd = automation().get("watchdog", {})
        if not wd.get("enabled"):
            return
        severity = (inc.get("severity") or "").lower()
        low = lambda xs: [str(x).lower() for x in xs or []]
        day_sev, late = low(wd.get("severities", ["high", "medium"])), wd.get("after_hours_severities")
        closed = late is not None and not self.in_business_hours()
        sev = low(late) if closed else day_sev                    # [] after hours = wait until business hours
        text = " ".join(str(inc.get(k) or "") for k in ("displayName", "tags", "customTags")).lower()
        if any(x.lower().split(":")[-1] in text for x in wd.get("exclusions", []) if x):
            return
        jewel = any(x.lower().split(":")[-1] in text for x in wd.get("crown_jewels", []) if x)   # always investigated
        # backlog guard: by default only incidents created after the watchdog was first switched on
        since = self.store.meta("wd_enabled_at")
        if not since:
            since = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            self.store.meta("wd_enabled_at", since)
        if not wd.get("include_backlog") and inc["createdDateTime"][:19] < since[:19]:
            return
        if age < timedelta(minutes=wd.get("after_min", 15)) or age > timedelta(hours=wd.get("max_age_hours", 48)):
            return
        pb, tri = wd.get("playbook", "Investigate attack"), wd.get("triage") or {}
        if not (jewel or severity in sev):
            waiting = closed and not late and day_sev             # the customer asked agents to wait until they open
            if tri.get("enabled") and severity in low(tri.get("severities")) and severity not in day_sev and not waiting:
                for a in inc.get("alerts", [])[:int(tri.get("max_alerts_per_incident", 5))]:
                    self.actions.start("watchdog", "Triage alert", self.actions.inputs_for("Triage alert", a["id"]), f"wd:alert:{a['id']}",
                                       reason=f"Triage: no agent on #{inc['id']} ({inc.get('severity')})")
            return
        most = int(wd.get("max_per_day") or 0)                    # set to fit the budget; never holds back what matters most
        if most and severity != "high" and not jewel and self.actions.today_count("watchdog", pb) >= most:
            return
        if pb == "Triage alert":
            for a in inc.get("alerts", []):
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
                          json.dumps({**{k: inc.get(k) for k in ("determination", "assignedTo", "tags")}, **_times(inc)})))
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
            if (self.actions and not covered and inc.get("status") in ("active", "inProgress")
                    and now - created > timedelta(minutes=config.UNCOVERED_AFTER_MIN)):
                self.auto_start(inc, now - created)
            for s in covered:
                evs.append({**base, "id": f"i:{iid}:cov:{s}", "t": inc["createdDateTime"], "kind": "covered",
                            "session_id": s})
            self.store.add_events(evs)
        self.status.update(last_poll=time.time(), incidents=len(incidents), uncovered=uncovered)
