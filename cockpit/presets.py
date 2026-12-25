"""The setup questions: defaults, cleaning up saved answers, and the small helpers the schedule is built from.

cockpit/schedule.py turns the answers into the schedule. Every question must change something: tests/test_schedule.py
fails if one does not.

python3 -m cockpit.presets answers.json     print the schedule those answers give
python3 -m cockpit.presets --docs           rewrite QUESTIONNAIRE.md from questionnaire.json
Days are 0=Sun .. 6=Sat in the account's local time.
"""
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
Q = json.loads((ROOT / "onboarding" / "questionnaire.json").read_text())
QUESTIONS = {q["id"]: q for s in Q["sections"] for q in s["questions"]}
WEEK = {"Mon-Fri": [1, 2, 3, 4, 5], "Sun-Thu": [0, 1, 2, 3, 4], "Mon-Sat": [1, 2, 3, 4, 5, 6], "7 days": [0, 1, 2, 3, 4, 5, 6]}
TZ = {"Asia/Dubai (GST, UTC+4)": ("GST", 4), "Asia/Riyadh (UTC+3)": ("AST", 3), "Europe/London": ("UK", 0), "UTC": ("UTC", 0)}
DAYN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
INCIDENTS_MID = {"<5": 3, "5-20": 12, "20-100": 50, "100+": 150}
SEV_SHARE = {"high": .2, "medium": .4, "low": .3, "informational": .1}
AFTER_SAME, AFTER_MORE, AFTER_WAIT = QUESTIONS["reactive.after_hours"]["options"]


def defaults():
    """Answers with every question at its default (the wizard starts from this)."""
    a = {}
    for q in QUESTIONS.values():
        a[q["id"]] = {r["id"]: r["default"] for r in q["rows"]} if q["type"] == "table" and q.get("rows") else q.get("default")
    return json.loads(json.dumps(a))


def _num(v, default):
    try:
        return max(0, int(float(v)))
    except (TypeError, ValueError):
        return default


def clean(answers):
    """Every question answered, in today's form: retired questions dropped, older wording mapped, blanks and typos defaulted."""
    a, got = defaults(), dict(answers or {})
    if got.get("org.timezone") == "Other":
        got["org.timezone"] = "UTC"
    for i, q in QUESTIONS.items():
        if i not in got:
            continue
        v, t = got[i], q["type"]
        if t == "number":
            a[i] = None if q.get("blank_ok") and v in (None, "") else _num(v, a[i])
        elif t == "table" and q.get("rows"):
            a[i] = {k: _num(v.get(k, d), 0) for k, d in a[i].items()} if isinstance(v, dict) else a[i]
        elif t == "times":
            ok = [x for x in (v if isinstance(v, list) else []) if re.fullmatch(r"([01]?\d|2[0-3]):[0-5]\d", str(x))]
            a[i] = [f"{int(x.split(':')[0]):02d}:{x.split(':')[1]}" for x in ok] if len(ok) >= q.get("min", 0) else a[i]
        elif t in ("choice", "band"):
            a[i] = v if v in q["options"] or (v is None and q.get("default") is None) else a[i]
        elif t == "multi":                # only answers the question offers
            a[i] = [x for x in v if x in q["options"]] or None if isinstance(v, list) else a[i]
        elif t == "list":
            a[i] = [x for x in v if isinstance(x, str)] if isinstance(v, list) else [] if v is None else a[i]
        elif t == "table":
            a[i] = [x for x in v if isinstance(x, dict)] if isinstance(v, list) else [] if v is None else a[i]
        elif v is not None:
            a[i] = v
    if str(got.get("reactive.after_hours", "")).startswith("Agents only recommend"):
        a["reactive.after_hours"] = AFTER_WAIT
    a["webapp.sites"] = [{"domain": s["domain"].strip(), "verified": bool(s.get("verified")),
                          "critical": bool(s.get("critical")) or str(s.get("criticality", "")).lower() in ("high", "critical"),
                          "staging": bool(s.get("staging")) or str(s.get("environment", "")).lower() == "staging"}
                         for s in a["webapp.sites"] if isinstance(s.get("domain"), str) and s["domain"].strip()]
    a["exposure.subscriptions"] = [s for s in a["exposure.subscriptions"] if isinstance(s.get("subscription_id"), str) and s["subscription_id"]]
    return a


def key(answers):
    """A fingerprint of the answers, to tell whether a saved schedule was built from the ones given now."""
    return hashlib.sha256(json.dumps(clean(answers), sort_keys=True).encode()).hexdigest()[:16]


def hhmm(h):
    m = int(round(h * 60)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def h_of(t):
    hh, mm = t.split(":")
    return int(hh) + int(mm) / 60


def spread(days, n):
    """Pick n days spread across the working week."""
    if n <= 0:
        return []
    if n >= len(days):
        return list(days)
    step = len(days) / n
    return [days[int(i * step)] for i in range(n)]


def parse_window(w):
    """'Tue 20:00-23:00' -> (2, 20.0, 23.0); None when it cannot be read."""
    m = re.fullmatch(r"\s*([A-Za-z]{3})[a-z]*\s+(\d{1,2}:\d{2})(?:\s*[-\u2013]\s*(\d{1,2}:\d{2}))?\s*", str(w))
    if not m or m[1].title() not in DAYN:
        return None
    s = h_of(m[2])
    e = h_of(m[3]) if m[3] else s + 1
    return (DAYN.index(m[1].title()), s, e if e > s else e + 24) if s < 24 else None


def write_docs(path=ROOT.parent / "QUESTIONNAIRE.md"):
    out = ["# Setup questions", "", "Generated from `cockpit/onboarding/questionnaire.json` by `python3 -m cockpit.presets --docs`. "
           "Quick setup asks the ones marked ★; Detailed setup asks them all. The answers give a suggested schedule, which the customer "
           "reviews and can change before anything runs.", ""]
    n = 0
    for s in Q["sections"]:
        out += [f"## {s['title']}", "", f"*{s['why']}*", ""]
        for q in s["questions"]:
            n += 1
            star = "★ " if q.get("essential") else ""
            opts = f" Options: {' / '.join(str(q.get('labels', {}).get(str(o), o)) for o in q['options'])}." if q.get("options") else ""
            out.append(f"{n}. {star}**{q['text']}**{opts}{' ' + q['help'] if q.get('help') else ''} → {q['changes']}")
        out.append("")
    Path(path).write_text("\n".join(out))
    return n


if __name__ == "__main__":
    if "--docs" in sys.argv:
        print(write_docs(), "questions written")
    else:
        from . import schedule
        answers = json.load(open(sys.argv[1])) if len(sys.argv) > 1 else {}
        print(schedule.summary(schedule.suggest(answers, schedule.STANDARD)))
