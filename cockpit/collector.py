"""Perception poller: sessions -> runs -> messages -> events, then summary and outputs when done."""
import json
import logging
import re
import time

from . import config, normalize
from .mcp_client import MCPError, PerceptionMCP

log = logging.getLogger("collector")
MAX_TEXT_OUTPUT = 400_000


PLACEHOLDER = ("no findings to summarize", "no summary")


def best_summary(summary, outputs):
    """Perception sometimes leaves a placeholder summary while report.md holds the verdict: use the report then."""
    if summary and not summary.strip().lower().startswith(PLACEHOLDER):
        return summary
    rank = lambda x: (0 if "report" in (x[0] or "").lower() else 1, -len(x[1] or ""))
    for path, text in sorted(outputs, key=rank):
        if text and (path or "").endswith(".md") and "log" not in (path or "").lower() and not text.strip().lower().startswith(PLACEHOLDER):
            lines = [l for l in text.strip().splitlines() if not l.startswith("# ")]
            return "\n".join(lines).strip()[:4000]
    return summary


class Collector:
    def __init__(self, store):
        self.store, self.mcp = store, PerceptionMCP()
        self.status = {"last_poll": None, "last_error": None, "sessions_seen": 0}

    # ---------- public
    def poll(self):
        backfill = self.store.meta("backfilled") != "1"
        sessions, tok = [], None
        while True:
            args = {"pageSize": 50}
            if tok:
                args["continuationToken"] = tok
            page = self.mcp.call("list_sessions", args)
            sessions += page.get("value", [])
            tok = page.get("continuationToken")
            if not tok:
                break
            if not backfill:             # after the first full backfill: until a page holds one we already have
                ids = [s["id"] for s in page.get("value", [])]
                if not ids or self.store.q(f"SELECT 1 FROM sessions WHERE id IN ({','.join('?' * len(ids))}) LIMIT 1", ids):
                    break
        for s in sessions:
            try:
                self.sync_session(s)
            except MCPError as e:
                log.warning("session %s: %s", s.get("id"), e)
                self.status["last_error"] = str(e)
        # safety net: anything still unfinished that the newest page did not include gets re-read on its own
        seen = {s["id"] for s in sessions}
        for r in self.store.q("SELECT id FROM sessions WHERE finalized=0"):
            if r["id"] in seen:
                continue
            try:
                one = self.mcp.call("get_session", {"sessionId": r["id"]})
                if one and one.get("id"):
                    self.sync_session(one)
            except Exception as e:  # noqa: BLE001 - one bad session must not stop the poll
                log.warning("recheck %s: %s", r["id"], e)
        if backfill:
            self.store.meta("backfilled", "1")
        self.status.update(last_poll=time.time(), sessions_seen=len(sessions))

    # ---------- per session
    def sync_session(self, s):
        sid = s["id"]
        prev = self.store.q("SELECT updated_at, finalized FROM sessions WHERE id=?", (sid,))
        if prev and prev[0]["updated_at"] == s.get("updatedAt") and prev[0]["finalized"]:
            return
        self.store.x(
            """INSERT INTO sessions(id,title,playbook,status,status_detail,created_at,updated_at,raw)
               VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,
               status_detail=excluded.status_detail, updated_at=excluded.updated_at, raw=excluded.raw""",
            (sid, s.get("displayName"), normalize.playbook_of(s), s.get("status"), s.get("statusDetail"),
             s.get("createdAt"), s.get("updatedAt"), json.dumps(s)))
        evs = [{"id": f"s:{sid}:start", "session": sid, "t": s["createdAt"], "kind": "session_start",
                "title": s.get("displayName"), "playbook": normalize.playbook_of(s),
                "inputs": s.get("inputs", []), "url": s.get("webUrl"), "initiatedBy": s.get("initiatedBy")}]
        if s.get("statusDetail") == "waitingForInput":
            evs.append({"id": f"s:{sid}:wait:{s.get('updatedAt')}", "session": sid, "t": s["updatedAt"],
                        "kind": "needs_input", "text": "Session is waiting for your input", "url": s.get("webUrl")})
        self.store.add_events(evs)

        for r in self._runs(sid):
            self.sync_run(sid, r)

        if s.get("status") in normalize.TERMINAL:
            self.finalize(s)

    def _runs(self, sid):
        runs, tok = [], None
        while True:
            args = {"sessionId": sid}
            if tok:
                args["continuationToken"] = tok
            page = self.mcp.call("list_agent_runs", args)
            runs += page.get("value", [])
            tok = page.get("continuationToken")
            if not tok:
                return runs

    def sync_run(self, sid, r):
        rid = r["id"]
        agent, team = normalize.agent_of(r.get("agent", {}).get("agentDefinitionName"))
        prev = self.store.q("SELECT updated_at, status FROM runs WHERE session_id=? AND id=?", (sid, rid))
        self.store.x(
            """INSERT OR REPLACE INTO runs(id,session_id,agent,team,status,status_detail,started_at,
               completed_at,duration_ms,updated_at,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (rid, sid, agent, team, r.get("status"), r.get("statusDetail"), r.get("startedAt"),
             r.get("completedAt"), r.get("durationMs"), r.get("updatedAt"), json.dumps(r)))
        evs = [{"id": f"r:{sid}:{rid}:start", "session": sid, "run": rid, "t": r.get("startedAt") or r["createdAt"],
                "kind": "agent_start", "agent": agent, "team": team,
                "name": r.get("agent", {}).get("displayName")}]
        if not prev or prev[0]["updated_at"] != r.get("updatedAt"):
            evs += self._new_message_events(sid, rid, agent, team)
        if r.get("status") in normalize.TERMINAL:
            evs.append({"id": f"r:{sid}:{rid}:done", "session": sid, "run": rid,
                        "t": r.get("completedAt") or r.get("updatedAt"), "kind": "agent_done",
                        "agent": agent, "team": team, "status": r.get("status"), "ms": r.get("durationMs"),
                        "failure": r.get("failureInfo")})
        self.store.add_events(evs)

    def _new_message_events(self, sid, rid, agent, team):
        """Messages come newest first; page until we reach one we already have."""
        fresh, tok = [], None
        while True:
            args = {"sessionId": sid, "agentRunId": rid, "pageSize": 200}
            if tok:
                args["continuationToken"] = tok
            page = self.mcp.call("get_agent_run_messages", args)
            batch = page.get("value", [])
            ids = [m["messageId"] for m in batch]
            known = {r["id"] for r in self.store.q(
                f"SELECT id FROM messages WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else set()
            fresh += [m for m in batch if m["messageId"] not in known]
            tok = page.get("continuationToken")
            if not tok or known:
                break
        fresh.sort(key=lambda m: (m.get("timestamp", ""), m.get("sequenceId", 0)))
        evs = []
        with self.store.lock:
            for m in fresh:
                c = m.get("content")
                self.store.db.execute("INSERT OR IGNORE INTO messages VALUES(?,?,?,?,?,?,?)",
                                      (m["messageId"], sid, rid, m.get("sequenceId"), m.get("timestamp"),
                                       m.get("type"), c if isinstance(c, str) else json.dumps(c)))
                evs += normalize.message_events(sid, rid, agent, team, m)
            self.store.db.commit()
        return evs

    def finalize(self, s):
        sid = s["id"]
        summary = None
        try:
            summary = (self.mcp.call("get_session_summary", {"sessionId": sid}) or {}).get("text")
        except MCPError:
            pass
        outputs_text = []
        try:
            outs = self.mcp.call("list_outputs", {"sessionId": sid}).get("value", [])
        except MCPError:
            outs = []
        texts = []
        for o in outs:
            text = None
            if o.get("readableAsText") and (o.get("size") or 0) <= MAX_TEXT_OUTPUT:
                try:
                    text = (self.mcp.call("read_output", {"sessionId": sid, "outputId": o["id"]}) or {}).get("text")
                except MCPError:
                    pass
            texts.append(text)
            if text:
                outputs_text.append(text)
            self.store.x("INSERT OR REPLACE INTO outputs VALUES(?,?,?,?,?)",
                         (sid, o.get("path"), o.get("type"), o.get("size"), text))
        summary = best_summary(summary, [(o.get("path"), t) for o, t in zip(outs, texts)])
        events = self.store.session_events(sid)
        h = normalize.health(s, events, summary, outputs_text)
        if normalize.refused(events, outputs_text) and re.fullmatch(r"\s*(No findings to summarize yet)?\s*", summary or ""):
            summary = normalize.WHY_NO_ACCESS
        self.store.x("UPDATE sessions SET finalized=1, health=?, summary=? WHERE id=?", (h, summary, sid))
        self.store.add_events([{
            "id": f"s:{sid}:done", "session": sid, "t": s.get("updatedAt"), "kind": "session_done",
            "status": s.get("status"), "health": h, "summary": (summary or "")[:4000],
            "outputs": [o.get("path") for o in outs], "url": s.get("webUrl")}])
