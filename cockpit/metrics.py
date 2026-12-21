"""Response-time metrics for the SOC, from the incidents and agent sessions the cockpit already collects.

MTTD  mean time to detect: first malicious activity in an incident's alerts -> Defender opened the incident.
MTTA  mean time to acknowledge: incident opened -> the first agent session on it started (watchdog or by hand).
MTTR  mean time to resolve: incident opened -> resolved in Defender.
Each is over incidents opened in the window, with the count it rests on and the same figure for the window before."""
import json
from datetime import datetime, timedelta, timezone


def _p(t):
    if not t:
        return None
    try:
        return datetime.strptime(str(t)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _stat(xs):
    xs = sorted(x.total_seconds() / 60 for x in xs if x is not None and x.total_seconds() >= 0)
    if not xs:
        return {"avg_min": None, "median_min": None, "n": 0}
    m = len(xs) // 2
    return {"avg_min": round(sum(xs) / len(xs), 1), "median_min": round(xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2, 1), "n": len(xs)}


def window(store, start, end):
    rows = store.q("SELECT id, status, created_at, updated_at, covered_by, raw FROM incidents WHERE created_at>=? AND created_at<?",
                   (start.strftime("%Y-%m-%dT%H:%M:%S"), end.strftime("%Y-%m-%dT%H:%M:%S")))
    starts = {r["id"]: _p(r["created_at"]) for r in store.q("SELECT id, created_at FROM sessions")}
    det, ack, res = [], [], []
    for r in rows:
        c, raw = _p(r["created_at"]), json.loads(r["raw"] or "{}")
        fa = _p(raw.get("first_activity"))
        if c and fa:
            det.append(c - fa)
        picked = [starts[s] for s in json.loads(r["covered_by"] or "[]") if starts.get(s)]
        if c and picked:
            ack.append(max(timedelta(0), min(picked) - c))
        if r["status"] == "resolved":
            ra = _p(raw.get("resolved_at")) or _p(r["updated_at"])
            if c and ra:
                res.append(ra - c)
    return {"incidents": len(rows), "mttd": _stat(det), "mtta": _stat(ack), "mttr": _stat(res)}


def summary(store, days=7, now=None):
    now = now or datetime.now(timezone.utc)
    cur, prev = window(store, now - timedelta(days=days), now), window(store, now - timedelta(days=2 * days), now - timedelta(days=days))
    for k in ("mttd", "mtta", "mttr"):
        cur[k]["prev_avg_min"] = prev[k]["avg_min"]
    cur["days"] = days
    return cur
