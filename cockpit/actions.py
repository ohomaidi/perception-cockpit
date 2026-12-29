"""The only place the cockpit starts Perception sessions.

Every start goes through Actions.start(), which enforces, in order:
  1. the automation switch for that source (manual / watchdog / scheduler) in profile.json, read fresh each time
  2. de-duplication: one start per key (incident, alert, schedule slot) unless forced
  3. after a failed start, a growing wait; after four, it gives up and leaves it to a person. Automatic runs also stop
     while an agent has no role in Defender, or after three failed runs in a row
  4. the monthly budget (automatic runs only) and the daily limit (all sources together, local day of the account)
  5. dry-run mode (logs what it would do, starts nothing)
  6. a last look in Perception: a run that already exists for the same thing is never paid for twice
One start is decided at a time, so two that arrive together cannot both slip under a limit.
Every attempt, started or refused, is written to the actions table with the person who asked for it, and emitted as
an 'action' event.
"""
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from . import access, config, prices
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


def _why(e):
    if isinstance(e, MCPError):
        return str(e)
    return (NO_ANSWER + " The run may still have started: look in Results in a minute before you try again."
            if isinstance(e, (TimeoutError, OSError)) else f"{type(e).__name__}: {e}")


AWAY = "Perception could not be reached: "        # nothing was started, so it is safe to keep trying
NO_ANSWER = "Perception did not answer in time."


class Actions:
    def __init__(self, store, mcp):
        self.store, self.mcp = store, mcp
        with store.lock:
            store.db.executescript(SCHEMA)
        store.add_column("actions", "who")
        self._pb, self._pb_at, self.gate, self._away = None, 0, threading.RLock(), None

    # ---------- helpers
    def playbook_id(self, name):
        if not (self._pb or {}).get(name) and time.time() - self._pb_at > 60:       # new or renamed since the last look
            from .schedule import STANDARD
            got, usual = self.mcp.call("list_playbooks").get("value", []), {c["uniqueName"]: c["displayName"] for c in STANDARD}
            self._pb = {**{usual.get(p.get("uniqueName")): p["id"] for p in got}, **{p["displayName"]: p["id"] for p in got}}     # also after a rename
            self._pb_at = time.time()
        return (self._pb or {}).get(name)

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
        """This calendar month's runs and what they cost at Microsoft's typical prices, against the budget. Every Perception
        session counts, including ones people start and ones Perception starts itself: they are paid from the same budget."""
        plan = profile().get("plan") or {}
        now = local_now()
        first = (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=profile().get("tz_offset_h", 0))).strftime("%Y-%m-%dT%H:%M:%S")
        cost = list(prices.of_sessions(self.store, first, plan=plan).values())
        # started a moment ago and not collected yet, or only pretended in a dry run
        cost += [prices.of_name(r["playbook"], plan) for r in self.store.q(
            "SELECT playbook FROM actions WHERE t>=? AND status IN (?,?) AND (session_id IS NULL OR session_id NOT IN (SELECT id FROM sessions))",
            (first, *self._counted()))]
        budget, used = plan.get("budget_usd"), round(sum(cost), 2)
        left = None if budget is None else round(max(0, budget - used), 2)
        # what starts by itself: some of it may no longer fit while cheaper work still does
        auto = [(e["playbook"], prices.of_playbook(e["unique"])) for e in plan.get("playbooks") or [] if e.get("enabled") and e.get("mode") != "manual"]
        held = [] if left is None else [n for n, usd in auto if usd > left]
        nxt = (now.replace(day=1) + timedelta(days=32)).replace(day=1)
        used_up = left is not None and (len(held) == len(auto) if auto else left < prices.of_playbook("investigate-incident"))
        return {"runs": len(cost), "used_usd": used, "budget_usd": budget, "left_usd": left, "held": held, "used_up": used_up, "resets": f"1 {nxt:%B}"}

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

    RETRY_MIN = (5, 15, 30)

    def _waits(self, key):
        """After a failed start: 'wait' until the next try is due, 'stop' after the last one, otherwise None. Tries made
        while Perception could not be reached at all do not count towards the last one."""
        if self._away and datetime.now(timezone.utc) < self._away:      # one look every two minutes is enough while it is away
            return "wait"
        rows = self.store.q("SELECT t, detail FROM actions WHERE key=? AND status='failed' ORDER BY id DESC", (key,))
        if not rows:
            return None
        if sum(not (r["detail"] or "").startswith(AWAY) for r in rows) > len(self.RETRY_MIN):
            return "stop"
        last = datetime.strptime(rows[0]["t"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return "wait" if datetime.now(timezone.utc) - last < timedelta(minutes=self.RETRY_MIN[min(len(rows), len(self.RETRY_MIN)) - 1]) else None

    def not_ready(self, playbook):
        """Why automatic runs of this playbook would only fail, or None. Every failed run costs money and uses up the daily limit."""
        from . import schedule_api
        c = next((c for c in schedule_api._CONTRACTS["v"] or [] if c["displayName"] == playbook), None)
        if c and str(c.get("setupStatus") or "").startswith("no_role:"):
            return f"{c['setupStatus'].split(':', 1)[1]} has no role in Defender yet, so the run would fail. An admin can fix it in Setup"
        rows = self.store.q("SELECT health, updated_at FROM sessions WHERE playbook=? AND finalized=1 ORDER BY created_at DESC LIMIT 3", (playbook,))
        if len(rows) == 3 and all(r["health"] in ("failed", "failed_inside") for r in rows):
            since = (datetime.now(timezone.utc) - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%S")
            if (rows[0]["updated_at"] or "")[:19] > since:                 # after six quiet hours one may try again
                return ("the last three runs failed, so automatic runs are paused. See why in Results, fix it in Defender, then start one by hand: "
                        "when it works, automatic runs carry on")
        return None

    def _already_there(self, playbook, inputs, since):
        """The session Perception already has for this: a start whose answer got lost, one made just before a restart, or
        the same incident taken by someone else a moment ago."""
        from . import normalize
        want = sorted(str(v) for i in inputs or [] for v in i.get("values") or [])
        for s in self.mcp.call("list_sessions", {"pageSize": 50}).get("value", []):
            have = sorted(str(v) for i in s.get("inputs") or [] for v in (i.get("values") or [i.get("value")]) if v)
            if since:
                same = (s.get("createdAt") or "")[:19] >= since and normalize.playbook_of(s) == playbook and (not want or set(want) & set(have))
            else:
                same = bool(set(want) & set(have))
            if same:
                return s["id"]
        return None

    # ---------- the gate
    def start(self, source, playbook, inputs, key, reason="", force=False, since=None):
        """since: for a scheduled run, its start time (UTC). A run of the same playbook created after it is this one."""
        with self.gate:
            return self._start(source, playbook, inputs, key, reason, force, since)

    def _start(self, source, playbook, inputs, key, reason, force, since):
        a = automation()
        allowed = {"manual": a.get("manual_actions", True),
                   "watchdog": a.get("watchdog", {}).get("enabled", False),
                   "scheduler": a.get("scheduler", {}).get("enabled", False)}.get(source, False)
        if not allowed:
            return self._refuse(source, key, playbook, inputs, reason, {"manual": "starting runs by hand is switched off for this cockpit", "watchdog": "the incident watchdog is off"}.get(source, "the schedule is off"))
        if not force and self.started_before(key):
            return {"status": "duplicate", "reason": reason, "detail": "This was already started a moment ago."}
        wait = self._waits(key) if source != "manual" else None
        if wait == "stop":
            return self._refuse(source, key, playbook, inputs, reason, "it could not be started after four tries: start it by hand")
        if wait:
            return {"status": "waiting", "session_id": None, "reason": reason, "detail": "The last start failed; it is tried again in a few minutes."}
        if source != "manual":            # people can always start one themselves
            why = self.not_ready(playbook)
            if why:
                return self._refuse(source, key, playbook, inputs, reason, why)
            m, usd = self.month(), prices.of_name(playbook, profile().get("plan"))
            if m["left_usd"] is not None and usd > m["left_usd"]:
                return self._refuse(source, key, playbook, inputs, reason,
                                    f"monthly budget of ${m['budget_usd']:,} used up: automatic runs start again on {m['resets']}" if m["used_up"] else
                                    f"not enough left of the monthly budget of ${m['budget_usd']:,}: this run costs about {prices.money(usd)}. It starts again on {m['resets']}")
        cap = int(a.get("daily_cap", 6))
        unsure = self.store.q("""SELECT COUNT(DISTINCT key) AS n FROM actions WHERE local_day=? AND status='failed' AND key!=? AND detail LIKE ?
                                 AND key NOT IN (SELECT key FROM actions WHERE status='started')""",
                              (local_now().strftime("%Y-%m-%d"), key, NO_ANSWER + "%"))[0]["n"]          # these may be running
        if self.today_count() + unsure >= cap:
            return self._refuse(source, key, playbook, inputs, reason, f"the daily limit of {cap} runs is reached")
        try:
            pid = self.playbook_id(playbook)
        except Exception as e:                  # Perception could not be reached at all
            return self._unreached(source, key, playbook, inputs, reason, e)
        if not pid:
            return self._refuse(source, key, playbook, inputs, reason, "playbook not found in this tenant")
        if a.get("dry_run"):
            return self._record(source, key, playbook, inputs, "dry_run", reason=reason, detail="dry run: nothing started")
        method = {"manual": "manual", "watchdog": "automatic", "scheduler": "scheduled"}[source]
        try:
            there = self._already_there(playbook, inputs, since) if source != "manual" else None
        except Exception as e:
            return self._unreached(source, key, playbook, inputs, reason, e)
        try:
            sid = there or self.mcp.call("start_session", {"playbookId": pid, "inputs": inputs, "method": method}, _write=True).get("id")
        except Exception as e:                  # refused, timed out, or the connection dropped: never retried blindly
            return self._record(source, key, playbook, inputs, "failed", reason=reason, detail=_why(e))
        out = self._record(source, key, playbook, inputs, "started", session_id=sid, reason=reason,
                           detail="already running in Perception, so it was not started again" if there else "")
        self._link(inputs, sid)
        threading.Thread(target=self._keep, daemon=True).start()
        return out

    def _unreached(self, source, key, playbook, inputs, reason, e):
        self._away = datetime.now(timezone.utc) + timedelta(minutes=2)
        why = "it did not answer in time." if isinstance(e, (TimeoutError, OSError)) else _why(e)
        return self._record(source, key, playbook, inputs, "failed", reason=reason, detail=AWAY + why)

    def _keep(self):
        """Save the run at once: a restart must not forget it and start it again."""
        try:
            self.store.backup()
        except Exception as e:  # noqa: BLE001 - the regular snapshot follows
            log.warning("snapshot after a start: %s", e)

    def _link(self, inputs, sid):
        """Show the agent on its incident at once: the next look at Defender is up to a minute away."""
        given = {str(v) for i in inputs or [] for v in (i.get("values") or [i.get("value")]) if v}
        if not (sid and given):
            return
        for r in self.store.q("SELECT id, title, severity, url, created_at, alert_ids, covered_by FROM incidents"):
            if not given & {str(r["id"]), *map(str, json.loads(r["alert_ids"] or "[]"))}:
                continue
            covered = json.loads(r["covered_by"] or "[]")
            if sid not in covered:
                self.store.x("UPDATE incidents SET covered_by=? WHERE id=?", (json.dumps(covered + [sid]), r["id"]))
            self.store.add_events([{"id": f"i:{r['id']}:cov:{sid}", "session": None, "t": r["created_at"], "kind": "covered", "incident": r["id"],
                                    "title": r["title"], "severity": r["severity"], "url": r["url"], "session_id": sid}])
