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
            ok = times(v)[0]
            a[i] = (ok if len(ok) == 2 else a[i]) if q.get("min") else ok if ok or not v else a[i]
        elif t in ("choice", "band"):
            a[i] = v if v in q["options"] or (v is None and q.get("default") is None) else a[i]
        elif t == "multi":                # only answers the question offers
            a[i] = [x for x in v if x in q["options"]] or None if isinstance(v, list) else a[i]
        elif t == "list":
            a[i] = _names(v) if isinstance(v, list) else [] if v is None else a[i]
        elif t == "table":
            a[i] = [x for x in v if isinstance(x, dict)] if isinstance(v, list) else [] if v is None else a[i]
        elif v is not None:
            a[i] = v
    if str(got.get("reactive.after_hours", "")).startswith("Agents only recommend"):
        a["reactive.after_hours"] = AFTER_WAIT
    a["webapp.sites"] = [{"domain": domain_of(s["domain"]), "verified": bool(s.get("verified")),
                          "critical": bool(s.get("critical")) or str(s.get("criticality", "")).lower() in ("high", "critical"),
                          "staging": bool(s.get("staging")) or str(s.get("environment", "")).lower() == "staging"}
                         for s in a["webapp.sites"] if isinstance(s.get("domain"), str) and domain_of(s["domain"])]
    a["exposure.subscriptions"] = [{**s, "subscription_id": s["subscription_id"].strip()} for s in a["exposure.subscriptions"]
                                   if isinstance(s.get("subscription_id"), str) and s["subscription_id"].strip()]
    # a row somebody added and left empty is not an answer; a pasted resource ID already holds its subscription
    a["identity.managed_identities"] = [_identity(x) for x in a["identity.managed_identities"] if any(str(v or "").strip() for v in x.values())]
    return a


GUID = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
IDENTITY = re.compile(rf"/subscriptions/({GUID})/resourceGroups/[^/]+/providers/Microsoft\.ManagedIdentity/userAssignedIdentities/([^/]+)/?", re.I)


def _names(v):
    """Names as typed, without blanks and repeats (whatever their capitals)."""
    out = {}
    for x in (part for line in v if isinstance(line, str) for part in re.split(r"[\n,;]", line)):       # typed on one line or several
        if x.strip():
            out.setdefault(x.strip().lower(), x.strip())
    return list(out.values())


def domain_of(v):
    """'https://www.contoso.com/login' -> 'www.contoso.com': people paste addresses, Perception wants the domain."""
    return re.sub(r"^[a-z]+://", "", v.strip(), flags=re.I).split("/")[0].split("?")[0].rstrip(".").lower()


def _identity(x):
    rid = str(x.get("identity_resource_id") or "").strip()
    m = IDENTITY.fullmatch(rid)
    return {**x, "identity_resource_id": rid, "subscription_id": m[1] if m else str(x.get("subscription_id") or "").strip(),
            "label": str(x.get("label") or "").strip() or (m[2] if m else "")}


def times(v):
    """(times read, pieces not understood) from what people type: 08:00, 8, 8am, 08.00, 0800, or a range like 08:00-17:00."""
    ok, bad = [], []
    for x in (p.strip() for line in (v if isinstance(v, list) else []) for p in re.split(r"[\n,;\u2013-]|\bto\b", str(line)) if p.strip()):
        m = re.fullmatch(r"(\d{1,2})(?:[:.]?([0-5]\d))?\s*([ap])?\.?(?:m\.?)?", x.lower())
        h = int(m[1]) if m else 99
        if m and m[3] and 1 <= h <= 12:
            h = h % 12 + (12 if m[3] == "p" else 0)
        elif m and m[3]:
            h = 99
        if h > 24 or (h == 24 and m[2] not in (None, "00")):
            bad.append(x)
        else:
            ok.append(f"{h % 24:02d}:{m[2] or '00'}")
    return ok, bad


def unread(answers):
    """Answers that could not be read and were replaced by the default, in words. The review step shows them."""
    a, got, out = clean(answers), dict(answers or {}), []
    for i, what in (("org.business_hours", "Business hours"), ("org.handovers", "Handover times")):
        v = got.get(i)
        ok, bad = times(v)
        if v and (bad or QUESTIONS[i].get("min") and len(ok) != 2):
            out.append(f"{what} could not be read in full, so {' and '.join(a[i]) if len(a[i]) == 2 else ', '.join(a[i])} {'is' if len(a[i]) == 1 else 'are'} used. Write times like 08:00.")
    return out


LOOKS = ("account.name", "account.subtitle", "cockpit.theme")         # answers that do not touch the schedule


def _print(a):
    return hashlib.sha256(json.dumps(a, sort_keys=True).encode()).hexdigest()[:16]


def key(answers):
    """A fingerprint of the answers, to tell whether a saved schedule was built from the ones given now."""
    return _print({k: v for k, v in clean(answers).items() if k not in LOOKS})


def made_from(plan, answers):
    """Was this saved schedule built from these answers? Up to 1.0.0 the fingerprint also covered the name and the theme."""
    return (plan or {}).get("answers_key") in (key(answers), _print(clean(answers)))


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
