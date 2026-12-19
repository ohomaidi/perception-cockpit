"""Turn a finished Perception session into a briefing a customer can act on.

Perception writes markdown reports (summary.md plus one per specialist agent). They follow a consistent shape:
a one-line summary, Key findings (Observations, Potential risks), Verdict for investigations, and Next steps or
Recommended actions. This module pulls those out so the cockpit can lead with the verdict and what to do, and keeps
every specialist report underneath, properly named.
"""
import json
import re

OWNERS = [  # first match wins; keywords are matched on the action's title and detail
    ("Detection engineering", r"\bdetection|\brule\b|hunting|kql|analytic"),
    ("Endpoint team", r"network protection|device|endpoint|sensor|antivirus|defender for endpoint|\basr\b|edr"),
    ("Email security", r"\bmail|e-?mail|phish|safe links|link protection|attachment"),
    ("Identity team", r"identit|consent|conditional access|\bmfa\b|authenticat|app registration|application|permission|entra|oauth|sign-?in|privileged|role"),
    ("Exposure and infrastructure", r"posture|subscription|storage|key vault|\bvm\b|virtual machine|patch|vulnerab|cve-|update|firewall|exposure|internet-facing|waf"),
    ("SOC analysts", r"incident|contain|isolat|reset|investigat|classif|escalat|triage"),
]
ACTION_HEADS = ("next steps", "recommended actions", "recommendations", "remediation", "actions")
FINDING_HEADS = ("observations", "key findings", "findings")
RISK_HEADS = ("potential risks", "risks", "impact")
LABELS = {"summary": "Summary", "report": "Investigation report", "threat_intelligence_report": "Threat intelligence report",
          "reconnaissance_report": "Reconnaissance report", "detection_report": "Detection proposals",
          "prioritization_response": "Posture priorities", "threat_intelligence_audit_logs": "Sources checked"}


def _sections(md):
    """[(heading_lower, level, body)] for every markdown heading; text before the first heading is ('', 0, text)."""
    out, cur, lvl, buf = [], "", 0, []
    for line in (md or "").splitlines():
        m = re.match(r"^(#{1,4})\s+(.*)$", line)
        if m:
            out.append((cur, lvl, "\n".join(buf).strip()))
            cur, lvl, buf = re.sub(r"[\d\.\)]+\s*", "", m.group(2).strip()).lower(), len(m.group(1)), []
        else:
            buf.append(line)
    out.append((cur, lvl, "\n".join(buf).strip()))
    return out


def _bullets(text):
    items = []
    for line in text.splitlines():
        m = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.*)$", line)
        if m:
            items.append(m.group(1).strip())
        elif items and line.startswith("  ") and line.strip():
            items[-1] += " " + line.strip()
    return items


def _split(b):
    """'**Title.** detail' -> (title, detail)."""
    m = re.match(r"^\*\*(.+?)\*\*[:.]?\s*(.*)$", b)
    if m:
        return m.group(1).rstrip(".:"), m.group(2).strip()
    first, _, rest = b.partition(". ")
    return (first.rstrip("."), rest) if rest and len(first) < 120 else (b, "")


def _plain(s):
    return re.sub(r"\*\*|__|`", "", re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s or "")).strip()


def owner_of(text):
    t = (text or "").lower()
    for name, rx in OWNERS:
        if re.search(rx, t):
            return name
    return "Security team"


def _collect(docs, heads):
    seen, out = set(), []
    for md in docs:
        secs = _sections(md)
        for i, (h, lvl, body) in enumerate(secs):
            if any(h == x or h.startswith(x) for x in heads):
                body_all = body
                for h2, l2, b2 in secs[i + 1:]:      # include nested subsections (e.g. Key findings > Observations)
                    if l2 <= lvl:
                        break
                    if not any(h2.startswith(x) for x in RISK_HEADS + ACTION_HEADS) or heads is RISK_HEADS or heads is ACTION_HEADS:
                        body_all += "\n" + b2
                for b in _bullets(body_all):
                    key = _plain(b)[:80].lower()
                    if key not in seen:
                        seen.add(key)
                        out.append(b)
        if out:
            break      # the summary carries the curated list; specialist reports are the fallback
    return out


def verdict_of(docs):
    text = "\n".join(docs)
    cls = re.search(r"(?:Incident|Alert)?\s*Classification:?\**\s*\**\s*([A-Za-z][A-Za-z ]+?)\s*(?:\n|\*|$)", text)
    conf = re.search(r"Confidence:?\**\s*\**\s*(High|Medium|Low)", text, re.I)
    if not cls:
        m = re.search(r"classified (?:as )?\**(True Positive|False Positive|Benign Positive|Informational)\**(?: with (High|Medium|Low) confidence)?", text, re.I)
        if m:
            return {"label": m.group(1).title(), "confidence": (m.group(2) or (conf.group(1) if conf else "")).title()}
        return None
    label = cls.group(1).strip().title()
    if not re.search(r"positive|benign|informational|malicious|suspicious", label, re.I):
        return None
    return {"label": label, "confidence": conf.group(1).title() if conf else ""}


def _headline(docs, summary):
    for md in docs:
        for h, lvl, body in _sections(md):
            if h in ("", "summary", "executive summary") and body and not body.lstrip().startswith(("-", "|", "**Input", "**Report")):
                return _plain(body.split("\n\n")[0])[:400]
    return _plain((summary or "").split("\n\n")[0])[:400]


def _input(raw):
    try:
        ins = (json.loads(raw) if isinstance(raw, str) else raw or {}).get("inputs") or []
    except ValueError:
        ins = []
    return ins[0] if ins else {}


def category(playbook):
    p = playbook or ""
    if p in ("Investigate attack", "Triage alert"):
        return "incidents"
    if p in ("Protect against a threat", "Extract threat intelligence", "Detect emerging threats"):
        return "threats"
    if p in ("Plan for posture remediation", "Identify attack paths", "Reduce exposures risk"):
        return "exposure"
    if p in ("Assess identity risks", "Reduce credential phishing risk", "Close identity attack paths used in your environment"):
        return "identity"
    if p in ("Run web pen test", "Protect web app"):
        return "web"
    return "other"


def _doc_title(docs):
    for md in docs:
        m = re.search(r"^#\s+(.+)$", md, re.M)
        if m:
            t = re.sub(r"^(Threat Intelligence Report|Investigation Report|Detection Proposal Report)\s*[:—–-]\s*", "", m.group(1).strip(), flags=re.I)
            if t and not re.match(r"^(summary|incident \d+)$", t, re.I):
                return t
    return ""


def title_of(session, inp, incident=None, verdict=None, docs=()):
    pb, name = session.get("playbook") or "", inp.get("displayName") or ""
    if not name or name == "EXTERNAL" or name.startswith("http"):
        name = _doc_title(docs) or name
    v = f": {verdict['label']}" if verdict else ""
    if pb == "Protect against a threat":
        return f"Are we protected? {name}" if name and name != "EXTERNAL" else "Are we protected against this threat?"
    if pb in ("Extract threat intelligence", "Detect emerging threats"):
        return f"Threat intelligence: {name if name and not name.startswith('http') else 'new article'}"
    if pb == "Investigate attack":
        iid = inp.get("value") or ""
        if inp.get("type") == "defenderAlertId" or not str(iid).isdigit():
            return f"Alert investigation{v}" + (f" · {incident}" if incident else "")
        return f"Incident #{iid}{v}" + (f" · {incident}" if incident else "")
    if pb == "Triage alert":
        return f"Alert triage{v}"
    if pb == "Identify attack paths":
        return "Attack paths in your Azure subscription"
    if pb == "Assess identity risks":
        return "Identity risk: " + (inp.get("value", "").split("/")[-1] or "managed identity")
    if pb == "Plan for posture remediation":
        return "Posture: what to fix first"
    return pb or session.get("title") or "Agent report"


def clean(md):
    """Perception wraps parts of reports in quote blocks and HTML <details>; flatten them to plain markdown."""
    out = []
    for line in (md or "").splitlines():
        line = re.sub(r"^(\s*>\s?)+", "", line)
        line = re.sub(r"<a id=[^>]*></a>", "", line)
        line = re.sub(r"</?details[^>]*>", "", line)
        line = re.sub(r"<summary>\s*(?:<strong>)?(.*?)(?:</strong>)?\s*</summary>", r"**\1**", line)
        line = re.sub(r"<br\s*/?>", "; ", line)
        out.append(line)
    return "\n".join(out)


def detections(docs):
    """Detection proposals: [{name, group, techniques, wizard_url, query, frequency}] from the Detection Authoring report."""
    out = []
    for md in docs:
        if "Detection Wizard" not in md and "Detection Query" not in md:
            continue
        txt = clean(md)
        sec = re.split(r"^##\s+\d*\.?\s*Detections\s*$", txt, flags=re.M | re.I)
        if len(sec) < 2:
            continue
        body = re.split(r"^##\s+", sec[1], maxsplit=1, flags=re.M)[0]
        group = ""
        for chunk in re.split(r"(?=^\*\*(?:\d+\.\s|[A-Z][^*]*\(\d+\)\*\*))", body, flags=re.M):
            g = re.match(r"^\*\*([A-Z][^*]*?)\s*\((\d+)\)\*\*", chunk)
            if g:
                group = g.group(1).strip()
                continue
            m = re.match(r"^\*\*\d+\.\s+(.+?)\*\*", chunk)
            if not m:
                continue
            name = m.group(1).strip()
            tech = re.findall(r"T\d{4}(?:\.\d{3})?", name)
            url = re.search(r"\[Review in Detection Wizard\]\((https://[^)]+)\)", chunk)
            q = re.search(r"```kql\n([\s\S]*?)```", chunk)
            fr = re.search(r"\|\s*Frequency\s*\|\s*([^|]+)\|", chunk)
            out.append({"name": re.sub(r"\s*\((T\d{4}[^)]*)\)\s*$", "", name), "group": group, "techniques": tech,
                        "wizard_url": url.group(1) if url else None, "query": q.group(1).strip() if q else "",
                        "frequency": fr.group(1).strip() if fr else ""})
    return out


def build(session, outputs, runs, incident_title=None):
    """session row (dict), outputs [(path, text)], runs [dict] -> briefing dict."""
    texts = {p: t for p, t in outputs if t}
    order = sorted(texts, key=lambda p: (not p.endswith("summary.md"), not p.endswith("report.md"), p))
    docs = [texts[p] for p in order if "log" not in p.lower()]
    if docs and docs[0].strip().lower().startswith("no findings to summarize"):
        docs = docs[1:]
    inp = _input(session.get("raw"))
    verdict = verdict_of(docs)
    actions = [dict(zip(("title", "detail"), map(_plain, _split(b)))) for b in _collect(docs, ACTION_HEADS)]
    for a in actions:
        a["owner"] = owner_of(a["title"] + " " + a["detail"])
    dets = detections(docs)
    for d in dets:
        if "ready" in (d["group"] or "").lower():
            actions.append({"title": f"Deploy detection: {d['name']}", "owner": "Detection engineering",
                            "detail": "Validated and ready. Open it in Defender's Detection Wizard, review the exclusions, then save."})
    findings = [dict(zip(("title", "detail"), map(_plain, _split(b)))) for b in _collect(docs, FINDING_HEADS)]
    risks = [dict(zip(("title", "detail"), map(_plain, _split(b)))) for b in _collect(docs, RISK_HEADS)]
    labels = {}
    for md in docs[:1]:
        for m in re.finditer(r"\[([^\]]+)\]\(([^)]+)\)\s*[-–]\s*(.+)", md):
            labels[m.group(2).split("/")[-1]] = (m.group(1), m.group(3).strip())
    reports = []
    for p in order:
        fn = p.split("/")[-1]
        stem = re.sub(r"_\d{4}-\d{2}-\d{2}$", "", fn.rsplit(".", 1)[0])
        lab, agent = labels.get(fn, (LABELS.get(stem) or stem.replace("_", " ").capitalize(), ""))
        if texts[p].strip().lower().startswith("no findings to summarize"):
            continue
        reports.append({"path": p, "label": lab, "agent": agent, "chars": len(texts[p])})
    from . import config
    names = {a["key"]: a["name"].replace(" Agent", "") for a in config.ROSTER["agents"]}
    agents = sorted({names.get(r.get("agent"), r.get("agent")) for r in runs if r.get("agent") and r.get("agent") != "orchestrator"})
    health = session.get("health") or ""
    problem = None
    if health in ("failed", "failed_inside"):
        problem = session.get("issue") or _headline(docs, session.get("summary")) or "Part of this run did not complete. The full detail is in Defender."
    return {"id": session["id"], "playbook": session.get("playbook"), "title": title_of(session, inp, incident_title, verdict, docs), "category": category(session.get("playbook")),
            "headline": _headline(docs, session.get("summary")), "verdict": verdict, "actions": actions, "findings": findings,
            "risks": risks, "reports": reports, "detections": dets, "agents": agents, "input": {k: inp.get(k) for k in ("displayName", "value", "entityUrl", "type")},
            "health": health, "problem": problem, "status": session.get("status"),
            "started": session.get("created_at"), "finished": session.get("updated_at"), "url": (json.loads(session["raw"]) if session.get("raw") else {}).get("webUrl")}
