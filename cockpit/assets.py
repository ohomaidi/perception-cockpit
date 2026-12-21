"""The tenant's asset catalogue, so reports can highlight asset names and crown jewels.

Sources, best first:
- Defender Exposure Management critical asset ratings (advanced hunting, needs ThreatHunting.Read.All): assets rated
  Very high or High criticality are crown jewels; the rest are known assets.
- The crown jewels named during onboarding (Schedule, Investigate rules: "Always investigate").
- Endpoints, identities and workloads named in incident alert evidence.
Reports also mark user names (UPNs) and IP addresses by pattern in the browser."""
import json
import re
import time
import urllib.request

from . import auth, config

_CACHE = {"t": 0, "v": None}
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)  # raw object IDs read as noise in a report
# names too generic to highlight wherever they appear in a report
GENERIC = {"system", "local service", "network service", "localsystem", "root", "admin", "administrator", "guest", "user", "users",
           "127.0.0.1", "0.0.0.0", "localhost", "unknown", "none", "null", "n/a", "sample", "default"}
HUNT = ("ExposureGraphNodes | where isnotnull(NodeProperties.rawData.criticalityLevel) "
        "| extend lvl = toint(NodeProperties.rawData.criticalityLevel.criticalityLevel) "
        "| project NodeName, NodeLabel, lvl | where isnotempty(NodeName) | order by lvl asc | take 3000")
KIND = {"device": "device", "microsoft.compute/virtualmachines": "workload", "user": "identity", "group": "identity",
        "serviceprincipal": "workload", "managedidentity": "identity"}


def _critical():
    """Exposure Management criticality, or None when the permission or the feature is missing."""
    try:
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/security/runHuntingQuery", data=json.dumps({"Query": HUNT}).encode(),
                                     headers={"Authorization": "Bearer " + auth.graph_token.get(), "Content-Type": "application/json"})
        rows = json.load(urllib.request.urlopen(req, timeout=60)).get("results", [])
    except Exception:  # noqa: BLE001 - permission not granted or feature not in the tenant: fall back to the other sources
        return None
    out = {}
    for r in rows:
        lbl = str(r.get("NodeLabel") or "").lower()
        out[str(r["NodeName"])] = {"t": KIND.get(lbl, "device" if "device" in lbl else "identity" if "user" in lbl or "identity" in lbl else "workload"),
                                   "crown": r.get("lvl") is not None and int(r["lvl"]) <= 1, "level": r.get("lvl")}
    return out


def catalog(store, ttl=900):
    if _CACHE["v"] and time.time() - _CACHE["t"] < ttl:
        return _CACHE["v"]
    items, source = {}, []
    for r in store.q("SELECT raw FROM incidents"):
        for a in (json.loads(r["raw"] or "{}").get("assets") or []):
            items.setdefault(a["n"], {"t": a["t"], "crown": False})
    if items:
        source.append("incident evidence")
    crit = _critical()
    if crit is not None:
        for n, v in crit.items():
            items[n] = {**items.get(n, {}), **v}
        source.append("Exposure Management criticality")
    prof = config.load_profile()
    named = [x.split(":", 1)[-1].strip() for x in ((prof.get("automation") or {}).get("watchdog") or {}).get("crown_jewels", []) if x and x.strip()]
    for n in named:
        items.setdefault(n, {"t": "workload"})["crown"] = True
    if named:
        source.append("crown jewels named in setup")
    keep = lambda n: len(n) >= 4 and n.lower() not in GENERIC and not GUID.match(n) and not n.lower().startswith(("microsoft ", "azure ", "office 365"))
    v = {"assets": [{"n": n, **d} for n, d in items.items() if keep(n)], "sources": source, "critical_ratings": crit is not None}
    _CACHE.update(t=time.time(), v=v)
    return v
