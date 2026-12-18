"""The only place the cockpit starts Perception sessions.

Every start goes through Actions.start(), which enforces, in order:
  1. the automation switch for that source (manual / watchdog / scheduler) in profile.json, read fresh each time
  2. de-duplication: one start per key (incident, alert, schedule slot) unless forced
  3. the daily cap (all sources together, local day of the account)
  4. dry-run mode (logs what it would do, starts nothing)
Every attempt, started or refused, is written to the actions table and emitted as an 'action' event.
"""
import json
import logging
import time
from datetime import datetime, timedelta, timezone

from . import config
from .mcp_client import MCPError

log = logging.getLogger("actions")

SCHEMA = """CREATE TABLE IF NOT EXISTS actions(
  id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT, local_day TEXT, source TEXT, key TEXT, playbook TEXT, inputs TEXT,
  status TEXT, session_id TEXT, reason TEXT, detail TEXT);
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

    def today_count(self):
        day = local_now().strftime("%Y-%m-%d")
        return self.store.q("SELECT COUNT(*) AS n FROM actions WHERE local_day=? AND status='started'", (day,))[0]["n"]

    def history(self, limit=50):
        return self.store.q("SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,))

    def _record(self, source, key, playbook, inputs, status, session_id=None, reason="", detail=""):
        now = datetime.now(timezone.utc)
        self.store.x("""INSERT INTO actions(t,local_day,source,key,playbook,inputs,status,session_id,reason,detail)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""", (now.strftime("%Y-%m-%dT%H:%M:%SZ"), local_now().strftime("%Y-%m-%d"),
                                                          source, key, playbook, json.dumps(inputs), status, session_id, reason, detail[:500]))
        self.store.add_events([{"id": f"a:{key}:{int(time.time() * 1000)}", "session": session_id, "t": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                "kind": "action", "status": status, "source": source, "playbook": playbook, "reason": reason,
                                "detail": detail[:300], "key": key}])
        log.info("%s %s %s -> %s %s", source, playbook, key, status, reason)
        return {"status": status, "session_id": session_id, "reason": reason, "detail": detail}

    # ---------- the gate
    def start(self, source, playbook, inputs, key, reason="", force=False):
        a = automation()
        allowed = {"manual": a.get("manual_actions", True),
                   "watchdog": a.get("watchdog", {}).get("enabled", False),
                   "scheduler": a.get("scheduler", {}).get("enabled", False)}.get(source, False)
        if not allowed:
            return self._record(source, key, playbook, inputs, "refused", reason=reason, detail=f"{source} automation is turned off in profile.json")
        if not force and self.started_before(key):
            return {"status": "duplicate", "reason": reason, "detail": "already started for " + key}
        cap = int(a.get("daily_cap", 6))
        if self.today_count() >= cap:
            return self._record(source, key, playbook, inputs, "refused", reason=reason, detail=f"daily cap of {cap} reached")
        pid = self.playbook_id(playbook)
        if not pid:
            return self._record(source, key, playbook, inputs, "refused", reason=reason, detail="playbook not found in this tenant")
        if a.get("dry_run"):
            return self._record(source, key, playbook, inputs, "dry_run", reason=reason, detail="dry run: nothing started")
        method = {"manual": "manual", "watchdog": "automatic", "scheduler": "scheduled"}[source]
        try:
            res = self.mcp.call("start_session", {"playbookId": pid, "inputs": inputs, "method": method}, _write=True)
        except MCPError as e:
            return self._record(source, key, playbook, inputs, "failed", reason=reason, detail=str(e))
        return self._record(source, key, playbook, inputs, "started", session_id=res.get("id"), reason=reason)
