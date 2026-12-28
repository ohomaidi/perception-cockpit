"""Turn Perception runs and messages into cockpit events (what the animation shows).

Event kinds: session_start, agent_start, handoff, step, activity, blocked, needs_input,
agent_done, session_done, incident_new, uncovered.
Every event has a stable id so re-fetching never duplicates it.
"""
import re

from . import config

_DEF2AGENT = {}
for a in config.ROSTER["agents"]:
    for d in a["defs"]:
        _DEF2AGENT[d] = (a["key"], a["team"])

ACTIVITY = [  # tool-name pattern -> category, caption
    (r"RunAdvancedHuntingQuery|FetchAdvancedHunting|hunting", "hunting", "Running a hunting query"),
    (r"^ti-|threatintelligence", "intel", "Looking up threat intelligence"),
    (r"^recon_tools-|inspect_azure", "recon", "Inspecting cloud resources"),
    (r"^posture-", "posture", "Checking posture recommendations"),
    (r"^(view|glob|rg|read_agent|grep)$", "reading", "Reading evidence"),
    (r"^apply_patch$", "writing", "Writing the report"),
    (r"^(bash|task)$", "analysing", "Analysing"),
]
TERMINAL = {"succeeded", "failed"}


def agent_of(defname):
    suffix = (defname or "").split(".")[-1]
    return _DEF2AGENT.get(suffix, (suffix or "unknown", "unknown"))


def playbook_of(session):
    return (session.get("displayName") or "").split(" - ")[0].strip()


def message_events(session_id, run_id, agent, team, m):
    """Events for one Perception message (0 or 1 event)."""
    c = m.get("content") or ""
    if not isinstance(c, str):
        c = str(c)
    base = {"id": f"m:{m['messageId']}", "session": session_id, "run": run_id,
            "t": m["timestamp"], "agent": agent, "team": team}
    typ = m.get("type")
    if typ == "toolRequest":
        mt = re.match(r"\[Tool Call\] ([\w\-\.]+)", c)
        tool = mt.group(1) if mt else ""
        if tool == "report_intent":
            mi = re.search(r"intent=(.*)\)\s*$", c, re.S)
            return [{**base, "kind": "step", "text": (mi.group(1) if mi else c).strip()[:200]}]
        if tool.startswith("agent-bridge-invoke_agent"):
            md = re.search(r"agent_definition_name=([\w\.]+)", c)
            return [{**base, "kind": "handoff", "to": agent_of(md.group(1) if md else "")[0]}]
        for pat, cat, label in ACTIVITY:
            if re.search(pat, tool, re.I):
                return [{**base, "kind": "activity", "cat": cat, "text": label, "tool": tool}]
        return []
    if typ == "toolOutput" and ("[Tool Error]" in c[:20] or "Denied by" in c[:200]):
        return [{**base, "kind": "blocked", "text": c[:240]}]
    if typ == "agentMessage" and re.search(r"HTTP 40[13]|Forbidden|Failed to fetch|^Agent failed:|(?i:" + NO_ACCESS + ")", c[:400]):
        return [{**base, "kind": "blocked", "text": c[:240]}]
    if typ == "permissionRequest":
        return [{**base, "kind": "needs_input", "text": c[:300]}]
    return []


NO_ACCESS = r"could(n[\u2019']t| not) access (this|the) (incident|alert)|could(n[\u2019']t| not) access incident \d"
WHY_NO_ACCESS = ("The agent could not open this incident, so nothing was investigated. Its alerts come from a source the agent may not read. "
                 "For Microsoft Sentinel, the workspace must be Active in Defender > Settings > Microsoft Defender > Permissions and roles > "
                 "Manage workspaces. Being connected to Defender is not enough.")


def refused(events, outputs_text=()):
    """Perception ends such a run as 'succeeded' with no report; only the agent's own messages say it was refused.
    A run that did write a report was not refused: it only could not open something on the side."""
    return not any(len(t or "") > 500 for t in outputs_text) and any(e["kind"] == "blocked" and re.search(NO_ACCESS, e.get("text") or "", re.I) for e in events)


def health(session, events, summary_text, outputs_text):
    """clean | issues | failed_inside. Status 'succeeded' is not trusted on its own."""
    if session.get("status") == "failed":
        return "failed"
    blob = (summary_text or "") + "\n" + "\n".join(outputs_text)
    if re.search(r"classification\s*\n+\s*Not set|Triage failed|Could not classify", blob, re.I):
        return "failed_inside"
    if re.search(r"investigation (could not proceed|was blocked)|no (investigation|classification)( or classification)? was performed|incident retrieval was (denied|blocked)", blob, re.I):      # its own words when Defender or Sentinel refused it
        return "failed_inside"
    if refused(events, outputs_text):
        return "failed_inside"
    hard = [e for e in events if e["kind"] == "blocked" and re.search(r"40[13]|Forbidden|Denied|^Agent failed:", e.get("text", ""))]
    if hard or re.search(r"\bblocked\b|withheld|could not", summary_text or "", re.I):
        return "issues"
    return "clean"
