"""What a run costs, for the budget and the estimates.

Microsoft bills each agent for each finished result: a verdict, an investigation, a report. These are the typical prices
in its own calculator (aka.ms/perceptioncostestimator, in Defender). They are estimates: the invoice can be higher.
"""
CHECKED = "29 Dec 2026"
AGENT = {"triage": 0.50, "threat_intel": 5.20, "investigation": 5.76, "posture": 63.54, "detection": 73.68, "recon": 94.76}
FREE = {"orchestrator"}        # Perception's Main Agent has no meter of its own on the invoice
UNLISTED = AGENT["posture"]    # an agent Microsoft gives no price for is counted like a posture report, never as free

# The agents each playbook runs (Perception's own playbook list, and seen in real runs).
PLAYBOOK = {
    "investigate-incident": ["investigation"], "triage-security-copilot": ["triage"], "analyze-article": ["threat_intel"],
    "proactive-protection": ["threat_intel", "recon", "detection", "posture"], "run-reconnaissance": ["recon"],
    "assess-identity-risk": ["recon"], "prioritize-posture": ["posture"], "red-web-pentest": ["pentest"],
    "find-fix-web-app-security-risks": ["pentest", "remediation"], "phishing-resistant-authentication": ["identity"],
    "threat-informed-posture-hardening": ["identity"],
}


def of_agents(agents):
    return round(sum(AGENT.get(a, UNLISTED) for a in set(agents) - FREE), 2)


def of_playbook(unique):
    """The typical price of one run. A playbook this version does not know counts as one agent without a price."""
    return of_agents(PLAYBOOK.get(unique, ["unknown"]))


def listed(unique):
    """Whether Microsoft publishes a price for every agent in this playbook."""
    return unique in PLAYBOOK and all(a in AGENT for a in PLAYBOOK[unique])


def _unique(name, plan=None):
    """A playbook's fixed name from the one people see, which Perception changes now and then."""
    from .schedule import STANDARD
    return next((e["unique"] for e in (plan or {}).get("playbooks") or [] if e.get("playbook") == name), None) or \
        next((c["uniqueName"] for c in STANDARD if c["displayName"] == name), None)


def of_name(name, plan=None):
    return of_playbook(_unique(name, plan))


def of_sessions(store, since, until="9999", plan=None):
    """{session: USD}. A finished run counts the agents that worked in it, also when it failed: Microsoft does not say that
    failed runs are free. A run still going counts in full, so the budget has room for what it has yet to do."""
    rows = store.q("""SELECT s.id, s.playbook, s.finalized, GROUP_CONCAT(DISTINCT r.agent) AS agents FROM sessions s
                      LEFT JOIN runs r ON r.session_id=s.id WHERE s.created_at>=? AND s.created_at<? GROUP BY s.id""", (since, until))
    out = {}
    for r in rows:
        ran = of_agents(r["agents"].split(",")) if r["agents"] else None
        out[r["id"]] = ran if r["finalized"] and ran is not None else max(ran or 0, of_name(r["playbook"], plan))
    return out


def money(v):
    """$0.50, $5.76, $237, $1,031: cents only where they matter."""
    return f"${v:,.2f}" if 0 < v < 10 and v != int(v) else f"${round(v):,}"


ASSUMPTION = (f"Microsoft's typical price for each agent's result, as of {CHECKED}. Agents without a published price "
              f"(web app tests, identity risk reduction) count as {money(UNLISTED)}")
