"""Perception MCP client (streamable HTTP, JSON-RPC). Read tools only are used in Phase 1."""
import json
import threading
import urllib.error
import urllib.request

from . import auth, config

READ_TOOLS = {"list_playbooks", "list_sessions", "get_session", "list_agent_runs", "get_agent_run",
              "get_agent_run_messages", "get_session_summary", "list_outputs", "read_output"}


WRITE_TOOLS = {"start_session", "stop_session"}  # only cockpit/actions.py may use these


class MCPError(Exception):
    pass


class PerceptionMCP:
    def __init__(self):
        self.sid, self.n, self.lock = None, 0, threading.Lock()

    def _post(self, msg, retry=True):
        h = {"Authorization": "Bearer " + auth.perception_token.get(),
             "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": "2025-06-18"}
        if self.sid:
            h["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(config.MCP_URL, json.dumps(msg).encode(), h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                self.sid = r.headers.get("Mcp-Session-Id") or self.sid
                body, ctype = r.read().decode(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            detail = e.read().decode()[:300]
            if retry and e.code in (401, 404):  # token expired or MCP session dropped: re-initialise once
                auth.perception_token.get(force=e.code == 401)
                self.sid = None
                self._init()
                return self._post(msg, retry=False)
            raise MCPError(f"HTTP {e.code}: {detail}")
        if "event-stream" in ctype:
            datas = [l[5:].strip() for l in body.splitlines() if l.startswith("data:")]
            body = datas[-1] if datas else ""
        return json.loads(body) if body.strip() else {}

    def _init(self):
        self.n += 1
        self._post({"jsonrpc": "2.0", "id": self.n, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "perception-cockpit", "version": "0.1"}}}, retry=False)
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, retry=False)

    def call(self, tool, args=None, _write=False):
        if tool not in READ_TOOLS and not (_write and tool in WRITE_TOOLS):
            raise MCPError(f"{tool} is not enabled in read-only mode")
        with self.lock:
            if not self.sid:
                self._init()
            self.n += 1
            res = self._post({"jsonrpc": "2.0", "id": self.n, "method": "tools/call",
                              "params": {"name": tool, "arguments": args or {}}})
        if "error" in res:
            raise MCPError(json.dumps(res["error"])[:300])
        r = res.get("result", {})
        if r.get("isError"):
            raise MCPError(" ".join(c.get("text", "") for c in r.get("content", []))[:300])
        if r.get("structuredContent") is not None:
            return r["structuredContent"]
        texts = [c.get("text", "") for c in r.get("content", [])]
        try:
            return json.loads(texts[0]) if len(texts) == 1 else texts
        except ValueError:
            return texts[0]
