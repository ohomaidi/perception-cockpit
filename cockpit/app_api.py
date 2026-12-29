"""Backend for the customer app: Today, Results, To do and its steps, and Run an agent."""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone

from . import access, assets, briefing, config, prices, risk, schedule, schedule_api, sources
from .actions import Actions

TODO_SCHEMA = """CREATE TABLE IF NOT EXISTS todo(
  id TEXT PRIMARY KEY, session_id TEXT, title TEXT, detail TEXT, owner TEXT, status TEXT DEFAULT 'open',
  created_at TEXT, updated_at TEXT, note TEXT, who TEXT, go_ahead TEXT);"""
_CACHE = {}
TERMINAL = ("succeeded", "failed", "cancelled", "canceled")
BUCKETS = [("now", "Do now", "From confirmed threats and incident investigations."),
           ("week", "This week", "Exposure, identity and website fixes the agents ranked."),
           ("later", "When you can", "Hardening ideas from threat-intelligence checks.")]


def _norm(t):
    return re.sub(r"[^a-z0-9 ]", "", (t or "").lower())[:90].strip()


def _first_sentence(t, n=170):
    t = re.sub(r"\s+", " ", t or "").strip()
    m = re.match(r"(.{20,}?[.!?])(\s|$)", t)
    t = m.group(1) if m else t
    return t if len(t) <= n else t[:n - 1].rsplit(" ", 1)[0] + "…"


def _bucket(b):
    if not b:
        return "later"
    if (b.get("verdict") and "true" in b["verdict"]["label"].lower()) or b.get("category") == "incidents":
        return "now"
    return "week" if b.get("category") in ("exposure", "identity", "web") else "later"


URGENT = re.compile(r"\b(immediately|urgent(ly)?|critical(ly)?|as soon as possible|asap|without delay|right away|before (any|further|anything)|first priority|top priority)\b", re.I)
# a containment step is one whose title IS the action (starts with the verb), not one that mentions it
CONTAIN = re.compile(r"^\s*(contain|isolate|revoke|reset|disable|block|quarantine|rotate|remove|terminate|suspend|evict|kill)\b", re.I)


def critical_of(b, text):
    """Why a recommended step comes first (shown with a red !), or None. Touching a crown jewel is no reason to hurry: such a
    step shows how critical the asset is instead, and its page slows people down."""
    if URGENT.search(text):
        return "The agent marked this as urgent"
    if b and b.get("verdict") and "true" in b["verdict"]["label"].lower() and CONTAIN.search(text.split(". ")[0]):
        return "Containment step for a confirmed threat"
    return None


def ack(store, key):
    for k in ([key] if isinstance(key, str) else key)[:50]:
        store.meta("ack:" + str(k)[:120], "1")
    return {"ok": True}


def _acked(store, key):
    return store.meta("ack:" + key) == "1"


def init(store):
    with store.lock:
        store.db.executescript(TODO_SCHEMA)
    store.add_column("todo", "who")
    store.add_column("todo", "go_ahead")


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def brief(store, sid):
    s = store.q("SELECT * FROM sessions WHERE id=?", (sid,))
    if not s:
        return None
    s = dict(s[0])
    key = (sid, s.get("updated_at"), s.get("summary") and len(s["summary"]))
    if key in _CACHE:
        return _CACHE[key]
    outs = [(r["path"], r["text"]) for r in store.q("SELECT path, text FROM outputs WHERE session_id=?", (sid,))]
    runs = [dict(r) for r in store.q("SELECT agent, status FROM runs WHERE session_id=?", (sid,))]
    inc = None
    try:
        inp = (json.loads(s.get("raw") or "{}").get("inputs") or [{}])[0]
        if inp.get("type") in ("defenderIncidentId", None) and str(inp.get("value", "")).isdigit():
            r = store.q("SELECT title FROM incidents WHERE id=?", (str(inp["value"]),))
            inc = r[0]["title"] if r else None
    except (ValueError, IndexError):
        pass
    b = briefing.build(s, outs, runs, inc)
    b["running"] = s.get("status") not in ("succeeded", "failed", "cancelled", "canceled") and not s.get("finalized")
    i = b["input"]
    b["incident"] = str(i["value"]) if i.get("type") in ("defenderIncidentId", None) and str(i.get("value") or "").isdigit() else None
    for n, a in enumerate(b["actions"], 1):
        a.update(n=n, critical=critical_of(b, a["title"] + " " + a.get("detail", "")))
    b["actions"].sort(key=lambda a: not a["critical"])  # critical steps first
    _CACHE[key] = b
    if s.get("finalized"):
        _sync_todo(store, b)
    return b


def todo_id(sid, title):
    return hashlib.sha1((sid + title).encode()).hexdigest()[:12]


def _sync_todo(store, b):
    for a in b["actions"]:
        tid = todo_id(b["id"], a["title"])
        if not store.q("SELECT 1 FROM todo WHERE id=?", (tid,)):
            store.x("INSERT INTO todo(id, session_id, title, detail, owner, status, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
                    (tid, b["id"], a["title"], a["detail"], a["owner"], "open", b.get("finished") or _now(), _now()))


def results(store, category=None, q=None, limit=60):
    rows = store.q("SELECT id FROM sessions ORDER BY created_at DESC LIMIT 200")
    out = []
    for r in rows:
        b = brief(store, r["id"])
        if not b or (category and category not in ("all", "action") and b["category"] != category):
            continue
        if q and q.lower() not in (b["title"] + " " + b["headline"]).lower():
            continue
        if category == "action" and not store.q("SELECT 1 FROM todo WHERE session_id=? AND status='open' LIMIT 1", (b["id"],)):
            continue
        n_open = store.q("SELECT COUNT(*) n FROM todo WHERE session_id=? AND status='open'", (b["id"],))[0]["n"]
        failed = b["health"] in ("failed", "failed_inside")
        out.append({k: b[k] for k in ("id", "title", "headline", "verdict", "category", "health", "problem", "playbook", "started", "finished", "running")}
                   | {"n_actions": len(b["actions"]), "n_open": n_open if b.get("running") is False else len(b["actions"]),
                      "n_findings": len(b["findings"]), "n_risks": len(b["risks"]),
                      "outcome": _first_sentence(b["problem"] if failed and b["problem"] else b["headline"])})
        if len(out) >= limit:
            break
    return {"results": out}


def todo(store, status="open", owner=None):
    """The to-do list as a SOC lead reads it: three priority buckets, filter by owner. A step several reports give for one incident is shown once."""
    for r in store.q("SELECT id FROM sessions WHERE finalized=1"):
        brief(store, r["id"])
    rows = [dict(r) for r in (store.q("SELECT * FROM todo WHERE status=? ORDER BY created_at DESC", (status,)) if status != "all"
                              else store.q("SELECT * FROM todo ORDER BY created_at DESC"))]
    owners = {}
    for r in rows:
        owners[r["owner"]] = owners.get(r["owner"], 0) + 1
    if owner:
        rows = [r for r in rows if r["owner"] == owner]
    seen, items, covers, near = {}, [], _covers(store), {}
    for r in rows:
        b = brief(store, r["session_id"])
        inc = _incident(b, covers)
        k = inc, _norm(r["title"])
        if k in seen:
            seen[k]["also"] += 1
            continue
        r.pop("go_ahead", None)
        r.update(source=b["title"] if b else "", bucket=_bucket(b), also=0, critical=critical_of(b, r["title"] + " " + (r["detail"] or "")), asset=_top(store, r, inc, near))
        seen[k] = r
        items.append(r)
    buckets = [{"key": k, "label": lbl, "hint": hint, "items": sorted([i for i in items if i["bucket"] == k], key=lambda i: not i["critical"])} for k, lbl, hint in BUCKETS]
    counts = {s_: store.q("SELECT COUNT(*) n FROM todo WHERE status=?", (s_,))[0]["n"] for s_ in ("open", "done", "dismissed")}
    return {"buckets": [b for b in buckets if b["items"]], "owners": [{"owner": k, "n": v} for k, v in sorted(owners.items(), key=lambda kv: -kv[1])],
            "counts": counts, "shown": len(items)}


def set_todo(store, tid, status, note=None):
    if status not in ("open", "done", "dismissed"):
        raise ValueError("status must be open, done or dismissed")
    page = step(store, tid, fresh=12 * 3600) if status == "done" else None      # what was measured when the page was opened still counts
    if page and page["locked"]:
        raise Held(f"{risk.TITLES['stop']}: {page['warning']['text']}")
    by = access.who() if status != "open" else None
    fields = "status=?, updated_at=?, who=?" + (", go_ahead=NULL" if status == "open" else "")
    store.x(f"UPDATE todo SET {fields}, note=COALESCE(?, note) WHERE id=?", (status, _now(), by, note, tid))
    # several reports on one incident often recommend the same step: settle its copies together. The same words about another
    # incident are about other assets, so that step stays.
    me, copies = store.q("SELECT title, session_id FROM todo WHERE id=?", (tid,)), 0
    if me:
        k, covers = _norm(me[0]["title"]), _covers(store)
        inc = _incident(brief(store, me[0]["session_id"]), covers)
        for r in store.q("SELECT id, title, session_id FROM todo WHERE status!=? AND id!=?", (status, tid)):
            if _norm(r["title"]) == k and _incident(brief(store, r["session_id"]), covers) == inc:
                store.x(f"UPDATE todo SET {fields} WHERE id=?", (status, _now(), by, r["id"]))
                copies += 1
    return {"ok": True, "copies": copies}


# ---------------------------------------------------------------- one step: what to decide, the assets it touches, how careful to be
MEASURED, SHOWN, NEARBY = 20, 6, 9      # assets of a step that are measured, that are drawn, and others from its incident


class Held(ValueError):
    """A step that can't be finished yet: it is risky, and this person hasn't gone through the check on its page."""


def _covers(store):
    """The incident each report is about, as the watchdog matched them: also reports that started from an alert."""
    return {sid: r["id"] for r in store.q("SELECT id, covered_by FROM incidents") for sid in json.loads(r["covered_by"] or "[]")}


def _incident(b, covers):
    return b["incident"] or covers.get(b["id"]) if b else None


def _likely(own, fits, title):
    """The assets of an incident that a step probably means when it names none: of the kind its words point to, and of those the
    ones that Defender says were hit."""
    means = risk.points(title)
    group = "machine" if means == "machine" else "identity" if means else None
    xs = next((xs for g in ([group] if group in fits else fits) if (xs := [a for a in own.all if assets.group(a) == g])), [])
    xs = [a for a in xs if assets.group(a) != "identity" or (assets.what(a) == "Account") != (means == "app")] or xs
    return next((hit for r in ("compromised", "attacked") if (hit := [a for a in xs if r in a["roles"]])), xs)


def _look(store, t, inc, near):
    """What a step asks for, and which assets it is about: the ones it tells the reader to act on, else the ones it names. For an
    action that fits none of them, the ones in its incident that do fit, as a guess. near: the assets of incidents already read.

    on, rest and others hold (asset, how the step writes it, whether the step names it). clear: the step says itself what to act on.
    lost: the actions no asset is known for. left: how many more assets the incident has than the cockpit keeps."""
    if inc not in near:
        near[inc] = assets.of_incident(store, inc)
    own, left = near[inc]
    find = lambda text: assets.named(store, text, own)
    there = lambda a, xs: any(a is x[0] for x in xs)
    kinds, acts = risk.read(t["title"], t["detail"] or "", lambda text: {assets.group(a) for a, _ in find(text)})
    said, fits, lost = find(f"{t['title']} . {t['detail'] or ''}"), {k: risk.KINDS[k].get("fits", ()) for k in kinds}, []
    # an address or a storage account can be what any single action is about; otherwise a machine is isolated and an account is reset
    suits = lambda a, groups: not groups or assets.group(a) in groups or (assets.group(a) == "other" and len(kinds) == 1)
    wanted = {g for f in fits.values() for g in f}
    on = [(a, w, True) for a, w in find(acts) if suits(a, wanted)]
    clear = bool(on)
    on = on or [(a, w, True) for a, w in said if not wanted or assets.group(a) in wanted]
    for k, f in fits.items():
        if not f or any(suits(a, f) for a, *_ in on):
            continue
        likely = _likely(own, f, t["title"])
        on += [(a, "", False) for a in likely if not there(a, on)]
        if not likely:
            lost.append(k)
    rest = [(a, w, True) for a, w in said if not there(a, on)]
    others = [(a, "", False) for a in own.all if not there(a, on) and not there(a, rest)]
    return {"kinds": kinds, "on": on, "clear": clear, "rest": rest, "others": others, "left": left, "lost": lost}


def _seen(store, found):
    """Assets with what the page needs to know, the most critical first. label: the name, as the step writes it. it: the same in a sentence."""
    out = []
    for a, w, named in found:
        label, kind = w if w and (" " in w or "." not in w.split("@")[0]) else assets.short(a), assets.what(a)
        out.append({**a, **assets.rate(store, a), "label": label, "it": f"{label}'s account" if kind == "Account" and " " in label else label, "named": named, "group": assets.group(a), "type": kind})
    return sorted(out, key=lambda a: -(3.5 if a["level"] is None else a["level"]))


def _top(store, t, inc, near):
    """The asset that makes a step worth a second look, for the list: level 4 or 5."""
    a = next(iter(_seen(store, _look(store, t, inc, near)["on"])), None)
    return {k: a[k] for k in ("label", "level", "type", "named", "why")} if a and (a["level"] or 0) >= 4 else None


def _join(names):
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}" if len(names) < 4 else f"{names[0]} and {len(names) - 1} others"


def _stops(a, clear):
    """The check that makes someone find out what stops working."""
    if not a or not clear or not a["named"]:
        return "I know which asset this is about, and what stops working."
    n, use = risk.crowd(a), a.get("use") or {}
    if n and a["group"] == "identity":
        return f"I know what stops working: it is used on {n}."
    if n:
        return f"I know what stops working: {n} {'use' if use['people'] + use['machines'] > 1 else 'uses'} it."
    return "I know what stops working, even though nobody used it in the last 24 hours." if use.get("state") == "quiet" else f"I found out {'where it is used' if a['group'] == 'identity' else 'who uses it'}, because the cockpit can't tell."


def step(store, tid, ask=False, fresh=900):
    """Everything the page of one step shows. ask: have Defender count who uses its assets, which takes a few seconds; without it,
    only what was measured in the last `fresh` seconds counts."""
    t = store.q("SELECT * FROM todo WHERE id=?", (tid,))
    if not t:
        return None
    t, covers, near = t[0], _covers(store), {}
    b = brief(store, t["session_id"])
    inc = _incident(b, covers)
    look = _look(store, t, inc, near)
    kinds, clear = look["kinds"], look["clear"]
    on, rest, others = (_seen(store, look[x]) for x in ("on", "rest", "others"))
    assets.measure([*on[:MEASURED], *rest, *others[:NEARBY]], ask, fresh)
    for a in on[MEASURED:]:
        a["use"] = {"state": "unknown", "why": "this step is about more assets than the cockpit measures at once"}
    w, changes = risk.warn(kinds, on, rest, bool(others), look["lost"]), kinds[0] in risk.CHANGES
    at = w.pop("at")
    g = risk.guide(kinds, at)

    def fill(text, guide=g):
        mine = [a["it"] for a in on if a["named"] and (len(kinds) == 1 or a["group"] in guide.get("fits", ()) or not guide.get("fits"))]
        return text.replace("{it}", _join(mine) if mine else guide.get("noun", "it")).replace("{step}", t["detail"] if risk.asks(t["detail"]) else t["title"]).replace("{stops}", _stops(at, clear))

    gone, risky = json.loads(t["go_ahead"] or "[]"), w["worst"] == "stop" and t["status"] == "open"
    locked = risky and not any(x["who"] == access.who() for x in gone)
    typed = [a for a in on if not clear or not a["named"] or risk.careful(a["level"], (a.get("use") or {}).get("state")) == "stop"]
    show = lambda a: {**{k: a.get(k) for k in ("label", "name", "type", "named", "level", "rating", "why", "use", "roles")}, "arrow": risk.guide(kinds, a).get("arrow")}
    v = (b or {}).get("verdict") or {}
    real = "true" in v.get("label", "").lower()
    steps, place = _steps(store, t, b, inc, covers, near)
    before = [s for s in steps if place and s["n"] and s["n"] < place["n"] and s["status"] == "open" and s["asks"]]
    where = next((r["url"] for r in store.q("SELECT url FROM incidents WHERE id=?", (inc,))), None)
    return {
        **{k: t[k] for k in ("id", "title", "detail", "owner", "status", "who", "created_at", "updated_at")}, "critical": critical_of(b, t["title"] + " " + (t["detail"] or "")),
        "report": {"id": t["session_id"], "title": b["title"] if b else ""}, "incident": inc, "incident_url": where, "url": (b or {}).get("url"), "place": place,
        "warning": w, "changes": changes, "does": [risk.KINDS[k]["does"] for k in kinds], "head": g.get("head", "What you have to decide"), "ask": fill(g["ask"]),
        "go": [fill(x) for x in g.get("go", [])], "leave": [fill(x) for x in g.get("leave", [])], "left": g.get("left"), "right": g.get("right"),
        "hurry": f"the agents confirmed this as a real threat{', with ' + v['confidence'].lower() + ' confidence' if v.get('confidence') else ''}" if real and changes else None,
        "first": [{k: s[k] for k in ("id", "title")} for s in before[:3]] if changes else [],
        "assets": [show(a) for a in on[:SHOWN]], "more_assets": len(on[SHOWN:]), "mentioned": [show(a) for a in rest],
        "others": [show(a) for a in others[:NEARBY]], "more_others": len(others[NEARBY:]) + look["left"],
        "measuring": any(a.get("use") is None for a in [*on, *rest, *others[:NEARBY]]),
        "locked": locked, "gone": gone,
        "gate": {"names": {f: a["label"] for a in typed for f in (a["label"].lower(), *assets.forms(a))}, "name": at["label"] if clear and at["named"] else None,
                 "checks": [fill(x) for x in (*risk.GUIDES["checks"], g["check"])]} if locked else None,
        "how": [] if locked or "head" in g else [{"does": x["does"], "how": [fill(s, x) for s in x["how"]], "undo": fill(x["undo"], x)} for x in (risk.KINDS[k] for k in kinds) if "how" in x],
        "steps": [{k: s[k] for k in ("id", "title", "status", "who", "asset")} for s in steps]}


def _steps(store, t, b, inc, covers, near):
    """The other steps of this report, then those of other reports on the same incident; and where this step comes in its report."""
    rows = {r["id"]: r for r in store.q("SELECT id, session_id, title, detail, status, who FROM todo ORDER BY created_at DESC")}
    mine = sorted((b or {}).get("actions") or [], key=lambda a: a["n"])
    out, had, place = [], {_norm(t["title"])}, None
    line = lambda r, n: {**r, "n": n, "asks": risk.read(r["title"], r["detail"] or "")[0][0] in ("confirm", "find"), "asset": _top(store, r, inc, near)}
    for a in mine:
        r = rows.get(todo_id(b["id"], a["title"]))
        if r and r["id"] == t["id"]:
            place = {"n": a["n"], "of": len(mine)}
        elif r:
            had.add(_norm(r["title"]))
            out.append(line(r, a["n"]))
    for r in rows.values() if inc else ():
        if r["session_id"] != t["session_id"] and _norm(r["title"]) not in had and _incident(brief(store, r["session_id"]), covers) == inc:
            had.add(_norm(r["title"]))
            out.append(line(r, None))
    return out[:30], place


def go_ahead(store, tid, said):
    """Someone went through the check of a risky step: note who, why, and what the asset looked like. It opens the step for them only."""
    page = step(store, tid, fresh=12 * 3600)
    if not page:
        raise ValueError("This step no longer exists.")
    g, name, why = page["gate"], str(said.get("name") or "").strip(), re.sub(r"\s+", " ", str(said.get("why") or "")).strip()[:300]
    if not g:
        return {"ok": True}                                       # it isn't risky any more, or this person did it already
    if said.get("checks") != len(g["checks"]):
        raise ValueError("Go through every check first.")
    if name.lower() not in g["names"]:
        raise ValueError(f"That isn't the name of the asset. Type {g['name']}." if g["name"] else "That isn't one of the assets listed here.")
    if len(why) < 5:
        raise ValueError("Say why in a few words. The next person needs to understand it.")
    asset = g["names"][name.lower()]
    a = next((a for a in page["assets"] if a["label"] == asset), {})
    level, use = a.get("level"), a.get("use") or {}
    note = {"who": access.who(), "t": _now(), "asset": asset, "why": why, "level": level, "use": {k: use.get(k) for k in ("state", "people", "machines")}}
    with store.lock:
        old = json.loads(store.q("SELECT go_ahead FROM todo WHERE id=?", (tid,))[0]["go_ahead"] or "[]")
        store.x("UPDATE todo SET go_ahead=? WHERE id=?", (json.dumps([x for x in old if x["who"] != note["who"]] + [note]), tid))
    return {"ok": True, "logged": f"{page['title']} · {asset}" + (f", level {level}" if level else "") + f": {why}"}


# ---------------------------------------------------------------- today
def _next_runs(plan, n=4, left=None):
    """The next scheduled runs. One that costs more than what is left of the budget (USD, None = no limit) waits for the 1st."""
    if not plan or plan.get("version") != 2:
        return []
    from .actions import local_now
    now = local_now()
    first = (now.replace(day=1, hour=0, minute=0, second=0, microsecond=0) + timedelta(days=32)).replace(day=1) - timedelta(minutes=1)
    out = []
    for e in schedule._scheduled(plan):
        t = schedule.next_time(plan, e, now if left is None or prices.of_playbook(e["unique"]) <= left else first)
        if t:
            out.append({"playbook": e["playbook"], "unique": e["unique"], "at": t.strftime("%Y-%m-%d %H:%M"), "label": schedule.day_label(t, now)})
    return sorted(out, key=lambda x: x["at"])[:n]


def today(store, mcp, extra=()):
    """Today, from a SOC lead's chair: one status line, what needs a person, what the agents are doing, what came back."""
    now = datetime.now(timezone.utc)
    since7, since48 = _iso_ago(now, 7 * 24), _iso_ago(now, 48)
    prof = config.load_profile()
    needs = list(extra)                # cards only this person sees, such as people waiting for access
    # 1. an agent paused for a person
    for s in store.q("SELECT id, playbook, title, status_detail, raw FROM sessions WHERE status NOT IN ('succeeded','failed','cancelled','canceled')"):
        if (s["status_detail"] or "") == "waitingForInput" and not _acked(store, "answer:" + s["id"]):
            b = brief(store, s["id"])
            needs.append({"kind": "answer", "level": 1, "ack": "answer:" + s["id"], "session": s["id"], "title": "An agent is waiting for your answer",
                          "text": f"{b['title'] if b else s['playbook']}. It paused to ask before it goes on; nothing happens until someone answers.",
                          "primary": {"label": "Answer in Defender", "url": json.loads(s["raw"] or "{}").get("webUrl")},
                          "secondary": {"label": "What it found so far", "href": f"#/results/{s['id']}"}})
    # 2. real threats confirmed this week, until someone marks them handled
    shown = set()
    for r in store.q("SELECT id FROM sessions WHERE finalized=1 AND created_at>=? ORDER BY created_at DESC", (since7,)):
        b = brief(store, r["id"])
        if b and b["verdict"] and "true" in b["verdict"]["label"].lower() and not _acked(store, "threat:" + b["id"]) and b["title"] not in shown:
            shown.add(b["title"])  # the newest investigation of an incident speaks for it
            n = store.q("SELECT COUNT(*) n FROM todo WHERE session_id=? AND status='open'", (b["id"],))[0]["n"]
            needs.append({"kind": "threat", "level": 1, "title": "Real threat confirmed", "ack": "threat:" + b["id"], "session": b["id"],
                          "text": b["title"] + (f". {n} step{'s' if n != 1 else ''} still to do." if n else ". All its steps are done."),
                          "primary": {"label": "Read the briefing", "href": f"#/results/{b['id']}"}})
    # 3. incidents nobody has
    unc = store.q("SELECT id, title, severity, url, raw FROM incidents WHERE (covered_by IS NULL OR covered_by='[]') AND status IN ('active','inProgress') ORDER BY CASE lower(severity) WHEN 'high' THEN 0 WHEN 'medium' THEN 1 WHEN 'low' THEN 2 ELSE 3 END, created_at DESC")
    unc_key = "unc:" + hashlib.sha1(",".join(str(i["id"]) for i in unc).encode()).hexdigest()[:12]
    if unc and not _acked(store, unc_key):  # dismissing hides this set; a new incident brings the card back
        wd = (prof.get("automation") or {}).get("watchdog") or {}
        day, late = wd.get("severities") or [], wd.get("after_hours_severities")
        rule = ("The watchdog is off." if not wd.get("enabled") else
                f"The watchdog takes {' and '.join(day) + ' severity' if day else 'only crown jewels'} in business hours"
                + ("." if late is None or late == day else f" and {' and '.join(late)} after hours." if late else ". After hours it leaves them for you, as you chose in setup."))
        off = [sources.blocked(json.loads(i.pop("raw") or "{}").get("alerts"), wd.get("sources")) for i in unc]
        n_off, names_off = sum(map(bool, off)), sorted({x for o in off for x in o})
        if n_off and wd.get("enabled"):
            rule += f" {n_off} of them {'comes' if n_off == 1 else 'come'} only from {', '.join(names_off)}, which is not selected for investigations on the Schedule page."
        needs.append({"kind": "uncovered", "level": 2, "ack": unc_key, "title": f"{len(unc)} incident{'s' if len(unc) != 1 else ''} with no agent",
                      "text": rule + " Start an investigation on the ones that matter.", "incidents": [dict(i) for i in unc[:6]], "more": max(0, len(unc) - 6)})
    # the month's budget
    m = Actions(store, mcp).month() if (prof.get("plan") or {}).get("budget_usd") is not None else None
    if m and (m["used_up"] or m["held"] or m["used_usd"] >= .8 * m["budget_usd"]):
        k = f"budget:{now:%Y-%m}:{'out' if m['used_up'] else 'held' + str(len(m['held'])) if m['held'] else 'low'}"
        if not _acked(store, k):
            needs.append({"kind": "budget", "level": 1 if m["used_up"] else 2, "ack": k,
                          "title": "This month's budget is used up" if m["used_up"] else "Some work no longer fits this month's budget" if m["held"] else "This month's budget is almost used up",
                          "text": f"{m['runs']} runs, about {prices.money(m['used_usd'])} of ${m['budget_usd']:,}. " + (
                              f"Agents no longer start by themselves, not even on new incidents, until {m['resets']}. You can still start one yourself, or raise the budget."
                              if m["used_up"] else f"{prices.money(m['left_usd'])} is left, less than one run of {' or '.join(filter(None, [', '.join(m['held'][:-1]), m['held'][-1]]))} costs, so {'it waits' if len(m['held']) == 1 else 'they wait'} until {m['resets']}. The rest carries on."
                              if m["held"] else f"When it is used up, agents stop starting by themselves until {m['resets']}."),
                          "primary": {"label": "Change the budget", "href": "#/schedule"}})
    # 4. playbooks that keep failing (last 48 h), once per playbook until dismissed
    by = {}
    for r in store.q("SELECT id FROM sessions WHERE finalized=1 AND created_at>=? AND health IN ('failed','failed_inside') ORDER BY created_at DESC", (since48,)):
        b = brief(store, r["id"])
        if b:
            by.setdefault(b["playbook"], []).append(b)
    for pb, bs in by.items():
        key = "fail:" + bs[0]["id"]
        if _acked(store, key):
            continue
        needs.append({"kind": "failed", "level": 3, "ack": key, "session": bs[0]["id"], "title": f"{pb} " + (f"failed {len(bs)} times" if len(bs) > 1 else "didn't complete"),
                      "text": _first_sentence(bs[0]["problem"] or bs[0]["headline"], 200), "primary": {"label": "See why", "href": f"#/results/{bs[0]['id']}"}})
    # automatic runs that did not start (last 24 h), with the reason; the budget has its own card
    stopped = {}
    for r in store.q("""SELECT id, playbook, detail, key FROM actions a WHERE source IN ('scheduler','watchdog') AND status IN ('refused','failed') AND t>=? AND detail NOT LIKE 'monthly budget%'
                        AND id=(SELECT MAX(id) FROM actions b WHERE b.key=a.key) ORDER BY id DESC""", (_iso_ago(now, 24),)):
        stopped.setdefault(r["detail"], []).append(r)
    for why, rs in list(stopped.items())[:3]:
        key = f"stopped:{rs[0]['id']}"
        if _acked(store, key) or (why or "").startswith("no new"):          # nothing new to read is not a problem
            continue
        names = list(dict.fromkeys(r["playbook"] for r in rs))
        needs.append({"kind": "stopped", "level": 2 if "limit" in why or "four tries" in why else 3, "ack": key,
                      "title": f"{names[0]} did not start" if len(rs) == 1 else f"{len(rs)} runs did not start",
                      "text": f"{', '.join(names)}: {why.rstrip('.')}." if len(rs) > 1 else f"{why[:1].upper()}{why[1:].rstrip('.')}.",
                      "primary": {"label": "Open the schedule", "href": "#/schedule"}})
    # 5. scheduled work waiting for customer input
    try:
        plan = schedule_api.current(mcp)
        for e in plan["playbooks"]:
            if e.get("status") in ("needs_input", "needs_setup") and e.get("mode") != "off" and not _acked(store, "sched:" + e["unique"]):
                needs.append({"kind": "schedule", "level": 3, "ack": "sched:" + e["unique"], "title": f"{e['playbook']} can't run yet", "text": e["status_text"],
                              "primary": {"label": "Fix in the schedule", "href": "#/schedule"}})
    except Exception:
        plan = None
    # agents at work: Perception's own status decides, never a stale flag
    working = []
    for s in store.q("SELECT id, status, status_detail, updated_at, finalized FROM sessions WHERE finalized=0 ORDER BY created_at DESC"):
        b = brief(store, s["id"])
        if s["status"] in TERMINAL:
            step, state = "Writing up the results", "finishing"
        else:
            st = store.q("SELECT body FROM events WHERE session_id=? AND kind='step' ORDER BY t DESC LIMIT 1", (s["id"],))
            step = json.loads(st[0]["body"]).get("text", "") if st else "Getting started"
            state = "waiting" if s["status_detail"] == "waitingForInput" else "stalled" if (s["updated_at"] or "") < _iso_ago(now, 6) else "working"
            if state == "waiting":
                step = "Paused. It continues once someone answers its question in Defender."
            elif state == "stalled":
                step = f"Perception has reported no progress since {(s['updated_at'] or '')[:16].replace('T', ' ')} UTC. Check it in Defender, or run it again."
        working.append({"id": s["id"], "title": b["title"] if b else "", "playbook": b["playbook"] if b else "", "step": step,
                        "state": state, "started": b["started"] if b else "", "agents": (b or {}).get("agents", [])})
    done = [r for r in results(store, limit=30)["results"] if not r["running"]]
    since = [r for r in done if (r.get("finished") or "") >= _iso_ago(now, 24)] or done[:3]
    nxt = _next_runs(plan, 3, left=m["left_usd"] if m else None)
    counts = {"todo_open": store.q("SELECT COUNT(*) n FROM todo WHERE status='open'")[0]["n"],
              "runs_7d": store.q("SELECT COUNT(*) n FROM sessions WHERE created_at>=?", (since7,))[0]["n"],
              "incidents_active": store.q("SELECT COUNT(*) n FROM incidents WHERE status IN ('active','inProgress')")[0]["n"]}
    urgent = [n for n in needs if n["level"] <= 2]
    busy = [w for w in working if w["state"] in ("working", "finishing")]
    fresh = len([r for r in since if (r.get('finished') or '') >= _iso_ago(now, 24)])
    parts = [f"{len(urgent)} thing{'s' if len(urgent) != 1 else ''} need{'s' if len(urgent) == 1 else ''} you" if urgent else "Nothing needs you right now",
             f"{len(busy)} agent run{'s' if len(busy) != 1 else ''} in progress" if busy else "no agent is running",
             f"{fresh} result{'s' if fresh != 1 else ''} in the last 24 hours"]
    status = {"text": parts[0] + ", " + parts[1] + ", " + parts[2] + ".", "tone": "urgent" if any(n["level"] == 1 for n in needs) else "attention" if urgent else "ok"}
    auto = prof.get("automation", {})
    return {"status": status, "needs": sorted(needs, key=lambda n: n["level"]), "working": working, "since": since[:8], "next": nxt,
            "counts": counts, "mode": "dry_run" if auto.get("dry_run", True) else "live",
            "account": prof.get("account", ""), "tz": prof.get("tz_name", "")}


def _iso_ago(now, hours):
    return (now - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- run an agent
TASKS = [
    {"id": "investigate", "title": "Investigate an incident", "sub": "Full attack story: timeline, techniques, affected assets and a verdict.", "playbook": "Investigate attack", "pick": "incident"},
    {"id": "triage", "title": "Triage an alert", "sub": "Real or false positive, with the evidence. Only for the alert types it supports.", "playbook": "Triage alert", "pick": "alert"},
    {"id": "protect", "title": "Are we protected against a threat?", "sub": "Checks an actor or tool against your estate and drafts detections and fixes.", "playbook": "Protect against a threat", "pick": "threat"},
    {"id": "intel", "title": "Analyse a threat article", "sub": "Indicators, techniques and next steps from one article.", "playbook": "Extract threat intelligence", "pick": "article"},
    {"id": "posture", "title": "What should we fix first?", "sub": "Prioritised posture fixes across cloud, devices and AI.", "playbook": "Plan for posture remediation", "pick": None},
    {"id": "recon", "title": "Map attack paths in Azure", "sub": "How an attacker could move through a subscription. Changes nothing.", "playbook": "Identify attack paths", "pick": "subscription"},
    {"id": "identity", "title": "Check a managed identity", "sub": "Risks and fixes for one user-assigned managed identity.", "playbook": "Assess identity risks", "pick": "identity"},
    {"id": "phishing", "title": "Reduce credential phishing risk", "sub": "Phishing-resistant sign-in for admins, proposed for approval.", "playbook": "Reduce credential phishing risk", "pick": None},
    {"id": "idpaths", "title": "Close identity attack paths", "sub": "Conditional Access fixes for attack paths seen in your tenant (report-only).", "playbook": "Close identity attack paths used in your environment", "pick": None},
    {"id": "pentest", "title": "Test a website", "sub": "Outside-in penetration test of a verified domain.", "playbook": "Run web pen test", "pick": "domain"},
    {"id": "webfix", "title": "Find and fix website risks", "sub": "Pen test plus proposed WAF fixes, for approval.", "playbook": "Protect web app", "pick": "domain"},
]


def tasks(mcp):
    usual = {c["uniqueName"]: c["displayName"] for c in schedule.STANDARD}
    got = schedule_api.contracts(mcp)
    cs = {**{usual.get(c.get("uniqueName")): c for c in got}, **{c["displayName"]: c for c in got}}          # also after a rename
    out = []
    for t in TASKS:
        c = cs.get(t["playbook"])
        if not c:
            continue
        ready = c.get("setupStatus", "ready") == "ready"
        out.append({**t, "ready": ready, "why_not": None if ready else "Set this agent up in Perception first (Defender → Perception → Agents)."})
    return {"tasks": out}


def run(store, actions, mcp, body):
    from . import ti_lookup
    t = next((x for x in TASKS if x["id"] == body.get("task")), None)
    if not t:
        return {"status": "refused", "detail": "unknown task"}
    pb, v, label = t["playbook"], body.get("value"), body.get("label") or ""
    who = next((c["uniqueName"] for c in schedule.STANDARD if c["displayName"] == pb), "")
    ins, used = [], None
    if t["pick"] == "incident":
        ins = [{"key": "incidentOrAlert", "type": "defenderIncidentId", "values": [str(v)]}]
    elif t["pick"] == "alert":
        from . import triage
        no = triage.why_not(store, str(v or "").strip())
        if no:
            return {"status": "refused", "detail": no}
        ins = [{"key": "triage-alert", "type": "defenderTriageAlertId", "values": [str(v)]}]
    elif t["pick"] in ("threat", "article"):
        if body.get("article_id"):
            ins = ti_lookup.article_input({"id": body["article_id"], "title": label})
        elif str(v or "").startswith("https://"):
            ins = [{"key": "article", "type": "defenderThreatIntelligenceId", "values": [v]}]
        else:
            art, why = ti_lookup.newest_for(store, v, who) if t["pick"] == "threat" else (None, "pick an article")
            if not art:
                arts = ti_lookup.search_articles(v or "", top=5) if v else []
                if not arts:
                    return {"status": "refused", "detail": why or "no article found"}
                art = arts[0]
            ins, label, used = ti_lookup.article_input(art), art["title"], art["id"]
    elif t["pick"] == "subscription":
        ins = [{"key": "subscription", "type": "azureSubscriptionId", "values": [v]}]
    elif t["pick"] == "identity":
        ins = [{"key": "subscription", "type": "azureSubscriptionId", "values": [body.get("subscription_id")]},
               {"key": "identity", "type": "azureIdentityId", "values": [v]}]
    elif t["pick"] == "domain":
        ins = [{"key": "target", "type": "target", "values": [v]}]
        if pb == "Run web pen test":        # what must not be tested stays that way, whoever starts it
            e = next((x for x in (config.load_profile().get("plan") or {}).get("playbooks", []) if x["unique"] == "red-web-pentest"), {})
            o = {**(e.get("options") or {}), "autonomous": False, "autonomous_staging": False}
            ins, _ = schedule.inputs_for(store, {"unique": "red-web-pentest", "options": o}, {"domain": v})
    if t["pick"] and not v and not body.get("article_id"):
        return {"status": "refused", "detail": "choose what to run it on"}
    r = actions.start("manual", pb, ins, f"run:{t['id']}:{v or ''}:{int(time.time() // 60)}", reason=f"Started by hand: {label or v or t['title']}"[:160])
    if used and r["status"] in ("started", "dry_run"):
        ti_lookup.mark_seen(store, used, who)
    return r


def pick_articles(q=None):
    from . import ti_lookup
    try:
        arts = ti_lookup.search_articles(q or "Microsoft Threat Intelligence", top=12)
        return {"articles": [{"id": a["id"], "title": a["title"], "date": (a.get("createdDateTime") or "")[:10]} for a in arts]}
    except Exception as e:
        return {"articles": [], "error": str(e)[:200]}
