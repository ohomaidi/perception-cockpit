"""Which alerts Perception's Triage Agent accepts. It works on a fixed set and turns every other alert down, so the cockpit
must not start it on them. Perception does not publish the set in its API: triage_alerts.json is taken from Microsoft's page.

Refresh it when that page changes:  python3 -m cockpit.triage
"""
import html
import json
import re
import urllib.request
from pathlib import Path

FILE = Path(__file__).with_name("triage_alerts.json")
PAGE = "https://learn.microsoft.com/en-us/security/agentic-security/triage-agent"
LIST = json.loads(FILE.read_text(encoding="utf-8"))


def _norm(title):
    t = re.sub(r"\s*\(preview\)\s*$", "", str(title or "").strip(), flags=re.I)
    return re.sub(r"\s+", " ", t).rstrip(".").lower()


NAMES = {_norm(n) for names in LIST["alerts"].values() for n in names}


def supported(alert):
    """Does the Triage Agent take this alert (as Microsoft Graph gives it)? A customer's own rule never counts, not even one
    named like a Microsoft alert."""
    own = f"{alert.get('serviceSource')} {alert.get('detectionSource')}".lower()
    if "sentinel" in own or "customdetection" in own or "customti" in own:
        return False
    t = _norm(alert.get("title"))
    return t in NAMES or t.split(" involving ")[0] in NAMES          # "... involving one user" is added by Defender


def why_not(store, alert_id):
    """For a person who picks an alert: why the Triage Agent would turn it down, or None. An alert not seen yet may be tried."""
    for r in store.q("SELECT id, raw FROM incidents WHERE alert_ids LIKE ?", (f"%{alert_id}%",)):
        for a in json.loads(r["raw"] or "{}").get("alerts") or []:
            if str(a.get("id")) == str(alert_id) and not supported(a):
                return (f"The Triage Agent does not support this alert ({a.get('title') or 'no title'}). "
                        f"Investigate its incident #{r['id']} instead: the Attack Investigation Agent has no fixed list.")
    return None


def parse(page):
    """{family: [alert names]} from the page's table of supported alerts."""
    part, out = page.split("## Supported alerts", 1)[1].split("\n## ", 1)[0], {}
    for line in part.splitlines():
        m = re.match(r"\|\s*\*\*(.+?)\*\*\s*\|(.*)\|\s*$", line)
        if m:
            items = [html.unescape(x).replace("\\", "").strip(" -") for x in re.split(r"<br\s*/?>", m[2])]
            out[m[1]] = [i for i in items if i and not i.lower().startswith("view all")]
    return out


def refresh():
    with urllib.request.urlopen(urllib.request.Request(PAGE + "?accept=text/markdown", headers={"User-Agent": "perception-cockpit"}), timeout=40) as r:
        page = r.read().decode("utf-8")
    got = parse(page)
    n = sum(map(len, got.values()))
    if len(got) < 3 or n < len(NAMES) // 2:
        raise SystemExit(f"The page looks different: only {n} alerts found. Nothing was changed.")
    day = re.search(r"updated_at: (\d{4}-\d\d-\d\d)", page)
    FILE.write_text(json.dumps({"source": PAGE, "updated": day[1] if day else "", "alerts": got}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    return n


if __name__ == "__main__":
    print(refresh(), "alerts saved")
