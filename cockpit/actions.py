"""The only place the cockpit starts Perception sessions.

Every start goes through Actions.start(), which enforces, in order:
  1. the automation switch for that source (manual / watchdog / scheduler) in profile.json, read fresh each time
  2. de-duplication: one start per key (incident, alert, schedule slot) unless forced
  3. the daily cap (all sources together, local day of the account)
  4. dry-run mode (logs what it would do, starts nothing)
Every attempt, started or refused, is written to the actions table with the person who asked for it, and emitted as
an 'action' event.
"""
import json
import logging
import time
from datetime import datetime, timedelta, timezone

from . import access, config
from .mcp_client import MCPError

log = logging.getLogger("actions")

SCHEMA = """CREATE TABLE IF NOT EXISTS actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT, local_day TEXT, source TEXT, key TEXT, playbook TEXT, inputs TEXT,
  status TEXT, session_id TEXT, reason TEXT, detail TEXT, who TEXT);
CREATE INDEX IF NOT EXISTS act_key ON actions(key);"""

# MCP input shapes per playbook input type
INPUT_KEYS = {"Investigate attack": ("incidentOrAlert", None), "Triage alert": ("triage-alert", "defenderTriageAlertId"),
              "Identify attack paths": ("subscription", "azureSubscriptionId"), "Plan for posture remediation": (None, None),
              "Extract threat intelligence": ("article", "defenderThreatIntelligenceId"),
              "Protect against a threat": ("article", "defenderThreatIntelligenceId")}


def profile():
    return config.load_profile()


def automation():
    return profile().get("automation", {})


def local_now():
    return datetime.now(timezone.utc) + timedelta(hours=profile().get("tz_offset_h", 0))


class Actions:
    def __init__(self, store, mcp):
        self.store, self.mcp = store, mcp
        with store.lock:
            store.db.executescript(SCHEMA)
        store.add_column("actions", "who")
        self._pb = None

    # ---------- helpers
    def playbook_id(self, name):
        if not self._pb:
            self._pb = {p["displayName"]: p["id"] for p in self.mcp.call("list_playbooks").get("value", [])}
        return self._pb.get(name)

    @staticmethod
    def inputs_for(playbook, value=None, kind=None, display=None):
        key, typ = INPUT_KEYS.get(playbook, (None, None))
        if key is None:
            return []
        typ = kind or typ
        item = {"key": key, "type": typ, "values": [str(value)]}
        if display:
            item["displayName"] = display[:200]
        return [item]

    def started_before(self, key, dry=None):
        dry = automation().get("dry_run") if dry is None else dry
        return bool(self.store.q("SELECT 1 FROM actions WHERE key=? AND status=? LIMIT 1", (key, "dry_run" if dry else "started")))

    @staticmethod
    def _counted():
        """A dry run counts its own would-be runs, so the limits behave there as they will live."""
        return ("started", "dry_run") if automation().get("dry_run") else ("started", "started")

    def today_count(self, source=None, playbook=None):
        q, args = "SELECT COUNT(*) AS n FROM actions WHERE local_day=? AND status IN (?,?)", [local_now().strftime("%Y-%m-%d"), *self._counted()]
        for col, v in (("source", source), ("playbook", playbook)):
            if v:
                q, args = f"{q} AND {col}=?", args + [v]
        return self.store.q(q, tuple(args))[0]["n"]

    def month(self):
        """This calendar month's runs and their planning cost, against the budget. Every Perception session counts,
        including ones people start and ones Perception starts itself: they are paid from the same budget."""
        from .schedule import COST_PER_SESSION
        now = local_now()
        first = (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=profile().get("tz_offset_h", 0))).strftime("%Y-%m-%dT%H:%M:%S")
        n = self.store.q("SELECT COUNT(*) AS n FROM sessions WHERE created_at>=?", (first,))[0]["n"]
        # started a moment ago and not collected yet, or only pretended in a dry run
        n += self.store.q("SELECT COUNT(*) AS n FROM actions WHERE t>=? AND status IN (?,?) AND (session_id IS NULL OR session_id NOT IN (SELECT id FROM sessions))",
                          (first, *self._counted()))[0]["n"]
        budget, used = (profile().get("plan") or {}).get("budget_usd"), round(n * COST_PER_SESSION)
        nxt = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
        return {"runs": n, "used_usd": used, "budget_usd": budget, "used_up": budget is not None and used + COST_PER_SESSION > budget,
                "resets": f"1 {nxt:%B}"}

    def history(self, limit=50):
        return self.store.q("SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,))

    def _record(self, source, key, playbook, inputs, status, session_id=None, reason="", detail=""):
        now = datetime.now(timezone.utc)
        self.store.x("""INSERT INTO actions(t,local_day,source,key,playbook,inputs,status,session_id,reason,detail,who)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (now.strftime("%Y-%m-%dT%H:%M:%SZ"), local_now().strftime("%Y-%m-%d"),
                                                          source, key, playbook, json.dumps(inputs), status, session_id, reason, detail[:500], access.who()))
        self.store.add_events([{"id": f"a:{key}:{int(time.time() * 1000)}", "session": session_id, "t": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "kind": "action", "status": status, "source": source, "playbook": playbook, "reason": reason,
                                "detail": detail[:300], "key": key}])
        log.info("%s %s %s -> %s %s", source, playbook, key, status, reason)
        return {"status": status, "session_id": session_id, "reason": reason, "detail": detail}

    def _refuse(self, source, key, playbook, inputs, reason, detail):
        """Log a refusal once a day: the watchdog asks again every minute."""
        if not self.store.q("SELECT 1 FROM actions WHERE key=? AND local_day=? AND status='refused' AND detail=? LIMIT 1",
                            (key, local_now().strftime("%Y-%m-%d"), detail[:500])):
            self._record(source, key, playbook, inputs, "refused", reason=reason, detail=detail)
        return {"status": "refused", "session_id": None, "reason": reason, "detail": detail}

    # ---------- the gate
    def start(self, source, playbook, inputs, key, reason="", force=False):
        a = automation()
        allowed = {"manual": a.get("manual_actions", True),
                   "watchdog": a.get("watchdog", {}).get("enabled", False),
                   "scheduler": a.get("scheduler", {}).get("enabled", False)}.get(source, False)
        if not allowed:
            return self._refuse(source, key, playbook, inputs, reason, f"{source} automation is turned off in profile.json")
        if not force and self.started_before(key):
            return {"status": "duplicate", "reason": reason, "detail": "already started for " + key}
        if source != "manual":            # people can always start one themselves
            m = self.month()
            if m["used_up"]:
                return self._refuse(source, key, playbook, inputs, reason,
                                    f"monthly budget of ${m['budget_usd']:,} used up: automatic runs start again on {m['resets']}")
        cap = int(a.get("daily_cap", 6))
        if self.today_count() >= cap:
            return self._refuse(source, key, playbook, inputs, reason, f"daily cap of {cap} reached")
        pid = self.playbook_id(playbook)
        if not pid:
            return self._refuse(source, key, playbook, inputs, reason, "playbook not found in this tenant")
        if a.get("dry_run"):
            return self._record(source, key, playbook, inputs, "dry_run", reason=reason, detail="dry run: nothing started")
        method = {"manual": "manual", "watchdog": "automatic", "scheduler": "scheduled"}[source]
        try:
            res = self.mcp.call("start_session", {"playbookId": pid, "inputs": inputs, "method": method}, _write=True)
        except MCPError as e:
            return self._record(source, key, playbook, inputs, "failed", reason=reason, detail=str(e))
        return self._record(source, key, playbook, inputs, "started", session_id=res.get("id"), reason=reason)
