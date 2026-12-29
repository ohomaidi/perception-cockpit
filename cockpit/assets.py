"""The tenant's assets: names to highlight in reports, how critical each one is, and how busy it is.

Sources, best first:
- Defender Exposure Management critical asset ratings (advanced hunting, needs ThreatHunting.Read.All): assets rated
  Very high or High criticality are crown jewels; the rest are known assets.
- The crown jewels named during onboarding (Schedule, Investigate rules: "Always investigate").
- Endpoints, identities and workloads named in incident alert evidence.
Reports also mark user names (UPNs) and IP addresses by pattern in the browser.

Defender numbers its ratings from 0 (Very high) to 3 (Low). People see levels 5 to 2, where 5 is the highest.
How busy an asset is gets measured when someone opens a step about it: Defender counts last week's sign-ins and connections,
and only the counts come here, never the names behind them.
"""
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from . import auth, config
from .watchdog import Watchdog

log = logging.getLogger("assets")
_CACHE = {"until": 0, "public": None, "rows": None, "read_at": 0}
_ONE = threading.Lock()      # several pages opened at once wait for one answer from Defender
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)  # raw object IDs read as noise in a report
# never an asset someone could act on: accounts that every machine has, and words that stand for nothing
NOBODY = {"system", "local service", "network service", "localsystem", "anonymous logon", "127.0.0.1", "0.0.0.0", "::1", "localhost",
          "unknown", "none", "null", "n/a", "sample", "default"}
# names too generic to highlight wherever they appear in a report
GENERIC = NOBODY | {"root", "admin", "administrator", "guest", "user", "users", "backup", "mail", "email", "test", "service", "services",
                    "security", "support", "server", "portal", "scan", "sync", "info", "help"}
MOST = 3000                 # critical assets read from Defender, the most critical first
HUNT = ("ExposureGraphNodes | where isnotnull(NodeProperties.rawData.criticalityLevel) "
        "| extend rated = NodeProperties.rawData.criticalityLevel | extend lvl = toint(rated.criticalityLevel) "
        "| project NodeName, NodeLabel, lvl, rules = tostring(rated.ruleNames), ids = tostring(EntityIds) "
        f"| where isnotempty(NodeName) | order by lvl asc nulls last | take {MOST}")
RATING = {0: (5, "Very high"), 1: (4, "High"), 2: (3, "Medium"), 3: (2, "Low")}      # Defender's number: the level people see, and Defender's word for it
KIND = {"device": "device", "microsoft.compute/virtualmachines": "workload", "user": "identity", "group": "identity",
        "serviceprincipal": "workload", "managedidentity": "identity"}
MACHINE = ("device", "workload")
WHAT = [(re.compile(rx), name) for rx, name in (
    (r"virtualmachines?\b|ec2\.instance|compute\.instance", "Virtual machine"), (r"managedidentit|userassignedidentit", "Managed identity"),
    (r"\bapp\b|serviceprincipal|application", "App"), (r"storageaccount|\bs3\.|storage\.bucket", "Storage account"), (r"keyvault|/vaults/", "Key vault"),
    (r"\bgroup\b", "Group"), (r"/providers/|^(microsoft|aws|gcp)\.", "Cloud resource"))]


class NoAnswer(Exception):
    """Defender did not give the data. The text is the reason, for the page."""

    def __init__(self, why, code=None):
        super().__init__(why)
        self.code = code


def _hunt(query):
    """Rows of an advanced hunting query."""
    try:
        req = urllib.request.Request("https://graph.microsoft.com/v1.0/security/runHuntingQuery", data=json.dumps({"Query": query}).encode(),
                                     headers={"Authorization": "Bearer " + auth.graph_token.get(), "Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(req, timeout=60)).get("results") or []
    except urllib.error.HTTPError as e:
        log.warning("hunting query: HTTP %s %s", e.code, e.read()[:300])
        raise NoAnswer({401: "the cockpit isn't allowed to ask Defender (ThreatHunting.Read.All)", 403: "the cockpit isn't allowed to ask Defender (ThreatHunting.Read.All)",
                        429: "Defender has answered too many questions for now, try again in 15 minutes"}.get(e.code, "Defender didn't answer"), e.code) from None
    except Exception as e:  # noqa: BLE001 - no network, no sign-in, no JSON: all the same to the reader
        log.warning("hunting query: %s: %s", type(e).__name__, e)
        raise NoAnswer("Defender didn't answer") from None


# ---------------------------------------------------------------- one asset, however a source writes it
def _first(name, kind):
    """dc01 for dc01.contoso.com, svc-backup for svc-backup@contoso.com."""
    return name.split("@")[0] if kind == "identity" else name.split(".")[0] if kind in MACHINE and " " not in name else name


def _is(a, names, ids=()):
    """Whether these names and IDs mean this asset: the same ID, the same whole name, or the same first part of the name
    when one of the two was never written in full."""
    if any(i in a["ids"] for i in ids) or any(n in a["names"] for n in names):
        return True
    whole = lambda ns: any(_first(n, a["kind"]) != n for n in ns)
    return bool({_first(n, a["kind"]) for n in names} & {_first(n, a["kind"]) for n in a["names"]}) and not (whole(names) and whole(a["names"]))


def _spots(text):
    """The words of a text, each with the place where it starts."""
    return [(m.start() + m.group().index(w), w) for m in re.finditer(r"[\w.@$#+-]+", text or "") if (w := m.group().strip(".-+"))]


def _words(text):
    return [w for _, w in _spots(text)]


def _tells(n):
    """A name worth finding in a text."""
    return len(n) >= 4 and n.lower() not in GENERIC and not GUID.match(n) and not n.lower().startswith(("microsoft ", "azure ", "office 365"))


def _called(name, kind, said=()):
    """What people call an account, in lower case: 'Cole, Dana (Finance)' and dana.cole@contoso.com are both 'dana cole'.
    Not what could be anything, such as 'IT Support'."""
    said = [re.split(r"\s[-–|/]\s", re.sub(r"[(\[].*?[)\]]", " ", str(x)))[0] for x in said or ()]
    said = [" ".join(reversed(x.split(","))) if x.count(",") == 1 else x for x in said]
    if kind == "identity" and re.fullmatch(r"[^\W\d_]{2,}([._][^\W\d_]{2,}){1,2}", name.split("@")[0]):
        said.append(re.sub(r"[._]", " ", name.split("@")[0]))
    return [k for k in (" ".join(_words(x)).lower() for x in said) if " " in k and not GENERIC & set(k.split())]


class Known:
    """Assets, each of them once."""

    def __init__(self):
        self.all, self.id, self.name, self.first, self.words, self.people, self.longest = [], {}, {}, {}, {}, {}, 1

    def said(self, k, ws):
        """The asset these words name; k is the same in lower case. A name of several words needs its capitals: 'Dana Cole' is
        someone, 'service account' isn't."""
        if k not in self.words and k not in self.people:
            return None
        a, name = self.words.get(k) or (self.people[k], k.title().split())
        return None if len(ws) > 1 and any(w[0].islower() and n[0].isupper() for w, n in zip(ws, name)) else a

    def find(self, kind, names, ids=()):
        g = "machine" if kind in MACHINE else kind
        for a in [self.id.get(i) for i in ids] + [self.name.get((g, n)) for n in names]:
            if a:
                return a
        return next((a for n in names for a in self.first.get((g, _first(n, kind)), ()) if _is(a, names)), None)

    def add(self, kind, name, ids=(), tags=(), roles=(), what="", called=(), **rating):
        ids, low = [str(i).lower() for i in ids or [] if i], name.lower()
        a, people = self.find(kind, [low], ids), _called(low, kind, called)
        if not a:
            a = {"kind": kind, "name": name, "names": [], "called": [], "ids": [], "tags": [], "roles": [], "what": what, **rating}
            self.all.append(a)
        a["kind"], a["what"] = "device" if "device" in (kind, a["kind"]) else a["kind"], a["what"] or what
        if _first(a["name"].lower(), kind) == a["name"].lower() and _first(low, kind) != low:
            a["name"] = name                                      # the whole name says more
        for k, new in (("names", [low]), ("called", people), ("ids", ids), ("tags", tags or []), ("roles", roles or [])):
            a[k] += [x for x in new if x not in a[k]]
        g = "machine" if kind in MACHINE else kind
        self.id.update((i, a) for i in ids if i not in self.id)
        if (g, low) not in self.name:
            self.name[g, low] = a
            self.first.setdefault((g, _first(low, kind)), []).append(a)
            if _tells(name):
                w = _words(name)
                self.words.setdefault(" ".join(w).lower(), (a, w))
                self.longest = max(self.longest, min(len(w), 8))
        for p in people:
            self.people[p] = a if self.people.get(p, a) is a else None      # two people with one name: it could be either
            self.longest = max(self.longest, min(len(p.split()), 8))
        return a


def _named(text, books):
    """The assets a text names, in order, with the way each is written there. Whole names only, so 'mail' is not found in
    'email'. The first part of a name counts when it can't be an ordinary word: dc01 does, portal doesn't. The first book holds
    the incident's own assets."""
    at = _spots(text)
    ws, out, i, most = [w for _, w in at], [], 0, max(b.longest for b in books)
    while i < len(ws):
        a, n, w = None, 0, ws[i].lower()
        for n in range(min(most, len(ws) - i), 0, -1):
            k = " ".join(ws[i:i + n]).lower()
            a = next((x for b in books if (x := b.said(k, ws[i:i + n]))), None)
            if a:
                break
        if not a and re.fullmatch(r"(\d{1,3}\.){3}\d{1,3}", w):
            a = next(filter(None, (b.find("ip", [w]) for b in books)), None) or (Known().add("ip", w) if w not in NOBODY else None)
        elif not a:
            for kind in ("device", "identity"):
                if len(_first(w, kind)) >= 3 and re.search(r"[\d_$-]|\.", _first(w, kind)):
                    a = a or next(filter(None, (b.find(kind, [w]) for b in books)), None)
            if not a and re.fullmatch(r"[^@]+@[\w-]+(\.[\w-]+)+", w):
                a = next(filter(None, (b.find("identity", [w]) for b in books)), None) or Known().add("identity", ws[i])
        if a:
            a = books[0].find(a["kind"], a["names"], a["ids"]) or a          # another source can know the same one by a different name
            if not any(a is x for x, _ in out):
                said = text[at[i][0]:at[i + n - 1][0] + len(ws[i + n - 1])]
                out.append((a, re.sub(r"\s+", " ", said) if re.fullmatch(r"[\w\s.@$#+'’-]+", said) else " ".join(ws[i:i + n])))
        i += n if a else 1
    return out


# ---------------------------------------------------------------- the catalogue
def _ids(text):
    """Every identifier in Defender's EntityIds: a list of {type, id}, or one object. The tenant's own ID is left out."""
    try:
        v = json.loads(text or "[]")
    except ValueError:
        return []
    pairs = [(x.get("type"), x.get("id")) for x in v if isinstance(x, dict)] if isinstance(v, list) else list(v.items()) if isinstance(v, dict) else []
    out = []
    for kind, i in pairs:
        i = str(i or "").lower()
        obj = re.search(r"objectid=([0-9a-f-]{36})", i)              # accounts come as tenantid=...;objectid=...
        if i and "tenant" not in str(kind).lower():
            out.append(obj.group(1) if obj else i)
    return out


def _rules(text):
    try:
        v = json.loads(text or "[]")
    except ValueError:
        v = [text]
    return [str(x) for x in (v if isinstance(v, list) else [v]) if x]


def _load(store):
    with _ONE:
        return _read(store)


def _read(store, ttl=900):
    now = time.time()
    if _CACHE["public"] and now < _CACHE["until"]:
        return _CACHE
    try:
        rows, why = _hunt(HUNT), None
        _CACHE.update(rows=rows, read_at=now)
    except NoAnswer as e:           # yesterday's ratings are better than forgetting which assets are critical
        rows, why = (_CACHE["rows"], None) if now - _CACHE["read_at"] < 86400 else (None, str(e))
    items, source, seen, rated = {}, [], Known(), Known()
    for r in store.q("SELECT raw FROM incidents"):
        for a in (json.loads(r["raw"] or "{}").get("assets") or []):
            items.setdefault(a["n"], {"t": a["t"], "crown": False})
            seen.add(a["t"], a["n"], a.get("ids"), what=" ".join(a.get("what") or []), called=a.get("called"))
    if items:
        source.append("incident evidence")
    if rows is not None:
        best, lvl = {}, None
        for r in rows:
            n, lbl = str(r["NodeName"]), str(r.get("NodeLabel") or "").lower()
            lvl = None if r.get("lvl") is None else int(r["lvl"])
            level, word = RATING.get(lvl, (0, ""))
            kind = KIND.get(lbl, "device" if "device" in lbl else "identity" if "user" in lbl or "identity" in lbl else "workload")
            rated.add(kind, n, _ids(r.get("ids")), what=lbl, level=level, rating=word, rules=_rules(r.get("rules")))
            best.setdefault(n, {"t": kind, "crown": level >= 4, **({"level": level, "rating": word} if level else {})})
        for n, v in best.items():
            items[n] = {**items.get(n, {}), **v}
        source.append("Exposure Management criticality")
    cut = bool(rows) and len(rows) >= MOST and lvl in RATING          # even the last one is rated: there are more
    terms = [x.strip() for x in ((config.load_profile().get("automation") or {}).get("watchdog") or {}).get("crown_jewels") or [] if x and x.strip()]
    for x in terms:
        n = x.split(":", 1)[-1].strip()
        items.setdefault(n, {"t": "workload"}).update(crown=True, level=5, rating="named in Setup")
        if n and "*" not in n and not x.lower().startswith("tag:"):
            seen.add("identity" if "@" in n else "workload", n)
    if terms:
        source.append("crown jewels named in setup")
    _CACHE.update(until=now + (ttl if _CACHE["read_at"] == now else 120), seen=seen, rated=rated if rows is not None else None, why=why, cut=cut, terms=terms,
                  public={"assets": [{"n": n, **d} for n, d in items.items() if _tells(n)], "sources": source, "critical_ratings": rows is not None})
    return _CACHE


def catalog(store):
    """For the browser: the names to highlight, which are crown jewels, and the level of each critical asset."""
    return _load(store)["public"]


def of_incident(store, iid):
    """The assets in an incident's evidence, and how many more there were than the cockpit keeps."""
    r = store.q("SELECT raw FROM incidents WHERE id=?", (str(iid),)) if iid else []
    raw, k = json.loads(r[0]["raw"] or "{}") if r else {}, Known()
    for a in raw.get("assets") or []:
        n = a["n"].lower()
        if n not in NOBODY and not GUID.match(n) and not n.startswith(("microsoft ", "azure ", "office 365")):
            k.add(a["t"], a["n"], a.get("ids"), a.get("tags"), a.get("roles"), " ".join(a.get("what") or []), a.get("called"))
    return k, raw.get("assets_left_out") or 0


def named(store, text, own):
    """The assets a text names. The incident's own come first: two machines can share the first part of their name."""
    c = _load(store)
    return _named(text, [b for b in (own, c["rated"], c["seen"]) if b])


def what(a):
    """The kind of asset, in a word people know."""
    known = next((name for rx, name in WHAT if rx.search(" ".join([a["what"], *a["ids"]]))), None)
    return {"device": "Device", "ip": "IP address"}.get(a["kind"]) or (known if known in ("Managed identity", "Group") else "Account" if a["kind"] == "identity" else known or "Workload")


def group(a):
    """What an action can be about: a machine, an identity, or something else."""
    return {"Device": "machine", "Virtual machine": "machine", "Workload": "machine", "Account": "identity", "Managed identity": "identity", "App": "identity", "Group": "identity"}.get(what(a), "other")


def short(a):
    """The name people use: DC01 for dc01.contoso.com. Accounts keep theirs, because the part after the @ matters."""
    return a["name"].split(".")[0] if a["kind"] == "device" and " " not in a["name"] else a["name"]


def forms(a):
    """Every way to write its name, in lower case."""
    return {f for n in a["names"] for f in (n, _first(n, a["kind"]))} | set(a["called"])


def rate(store, a):
    """How critical an asset is: {level: 5 to 2, 0 when Defender hasn't rated it, None when that can't be read; rating; why}."""
    c = _load(store)
    r = c["rated"].find(a["kind"], a["names"] + ([] if a["ids"] else a["called"]), a["ids"]) if c["rated"] else None      # an ID says more than a person's name
    level = r["level"] if r else 0
    by = [x for x in (r or {}).get("rules") or [] if x.lower() != "manually assigned"]
    why = ("Rated by Defender as: " + ", ".join(by[:3]) if by else "Rated by hand in Defender" if (r or {}).get("rules") else "Rated in Defender") if level else ""
    if Watchdog.mentions(c["terms"], " ".join(a["names"] + a["called"] + [t.lower() for t in a["tags"]])):        # the same rule that makes agents always investigate it
        return {"level": 5, "rating": "Very high", "why": "You named it as a crown jewel in Setup" + (f". Defender rates it {r['rating']}" if 0 < level < 5 else "")}
    if level:
        return {"level": level, "rating": r["rating"], "why": why}
    if a["kind"] == "ip":
        return {"level": 0, "rating": "", "why": "Defender doesn't rate IP addresses"}
    if c["rated"] is None or (c["cut"] and not r):
        return {"level": None, "rating": "", "why": c["why"] or f"Defender rates more assets than the {MOST:,} most critical ones the cockpit reads, and this isn't one of those"}
    return {"level": 0, "rating": "", "why": "Defender hasn't rated it. That doesn't mean it isn't important"}


# ---------------------------------------------------------------- how busy an asset is
BUSY = 10                   # this many others used it on its busiest day of the last week
_USE = {}                   # asset -> (when it was measured, what was found)
# Asset names come from alerts, and an attacker picks the name of his own machine: only these characters ever get into a query.
SAFE = re.compile(r"[\w.@$#+' /:-]{1,300}")
ENDPOINTS = """let T = ago(7d); let ids = %(ids)s; let names = %(names)s; let hosts = %(hosts)s; let azure = %(azure)s; let sids = %(sids)s; let accounts = %(accounts)s;
let devs = materialize(DeviceInfo | where Timestamp > T
  | where DeviceId in~ (ids) or DeviceName in~ (names) or tostring(split(DeviceName, ".")[0]) in~ (hosts) or AzureResourceId in~ (azure)
  | summarize arg_max(Timestamp, DeviceName, AzureResourceId, OnboardingStatus, SensorHealthState, MitigationStatus) by DeviceId);
let mine = devs | project DeviceId;
let logons = materialize(DeviceLogonEvents | where Timestamp > T and ActionType == "LogonSuccess"
  | where DeviceId in (mine) or AccountSid in~ (sids) or AccountName in~ (accounts)
  | project Timestamp, DeviceId, LogonType, AccountDomain, AccountName, AccountSid, RemoteIP);
let uses = union
  (logons | where DeviceId in (mine) and LogonType !in~ ("Network", "NetworkCleartext", "Batch", "Service") and AccountName !endswith "$"
    | where AccountDomain !in~ ("NT AUTHORITY", "NT SERVICE", "Window Manager", "Font Driver Host") | project Timestamp, DeviceId, person = tolower(AccountName), machine = ""),
  (logons | where DeviceId in (mine) and LogonType in~ ("Network", "NetworkCleartext") | project Timestamp, DeviceId, person = "", machine = RemoteIP),
  (DeviceNetworkEvents | where Timestamp > T and ActionType == "InboundConnectionAccepted" and DeviceId in (mine) and RemoteIP != LocalIP
    | project Timestamp, DeviceId, person = "", machine = RemoteIP)
  | extend machine = replace_string(machine, "::ffff:", "") | where isnotempty(person) or (isnotempty(machine) and machine !in ("-", "::1", "127.0.0.1"));
union
  (devs | project part = "device", asset = DeviceId, title = DeviceName, azure = AzureResourceId, seen = Timestamp, onboarded = OnboardingStatus, health = SensorHealthState, mitigation = tostring(MitigationStatus)),
  (uses | summarize people = dcountif(person, isnotempty(person)), machines = dcountif(machine, isnotempty(machine)), seen = max(Timestamp) by asset = DeviceId, day = bin(Timestamp, 1d) | extend part = "use"),
  (logons | where AccountSid in~ (sids) or AccountName in~ (accounts)
    | summarize machines = dcount(DeviceId), seen = max(Timestamp) by asset = AccountSid, title = AccountName, day = bin(Timestamp, 1d) | extend part = "account")"""
SIGN_INS = """let T = ago(7d); let ids = %(ids)s; let names = %(names)s;
union
  (EntraIdSignInEvents | where Timestamp > T and ErrorCode == 0 and (AccountObjectId in~ (ids) or AccountUpn in~ (names))
    | extend machine = case(isnotempty(EntraIdDeviceId), EntraIdDeviceId, isnotempty(DeviceName), DeviceName, IPAddress)
    | summarize machines = dcount(machine), seen = max(Timestamp) by asset = AccountObjectId, title = AccountUpn, day = bin(Timestamp, 1d) | extend part = "account"),
  (EntraIdSignInEvents | where Timestamp > ago(1d) | take 1 | project part = "alive")"""


def _list(values):
    return "dynamic([" + ", ".join(f'"{v}"' for v in dict.fromkeys(values) if SAFE.fullmatch(v)) + "])"


def _measurable(a):
    return what(a) in ("Device", "Account", "Virtual machine", "Workload")


def _key(a):
    return a["kind"] == "identity", (a["ids"] or a["names"])[0]


def _seconds(t):
    try:
        return datetime.strptime(str(t)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def _found(a, state, rows, why="", **more):
    top = max(rows, key=lambda r: (r.get("people") or 0) + (r.get("machines") or 0), default={})
    last = max([_seconds(r.get("seen")) for r in rows] + [_seconds(more.pop("seen", ""))])
    return {"state": state, "people": top.get("people") or 0, "machines": top.get("machines") or 0, "why": why,
            "seen": datetime.fromtimestamp(last, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if last else None, **more}


def _machine(a, rows, no, now):
    devs = [r for r in rows if r.get("part") == "device"]
    mine = [r for r in devs if {str(r.get("asset")).lower(), str(r.get("azure")).lower()} & set(a["ids"])] or [r for r in devs if _is(a, [str(r.get("title")).lower()])]
    if not mine:
        return _found(a, "unknown", [], "this tenant has no data from Defender for Endpoint" if no and no.code == 400 else str(no) if no else "no Defender sensor on it", failed=bool(no))
    d, ids = max(mine, key=lambda r: _seconds(r.get("seen"))), {r["asset"] for r in mine}
    uses, seen = [r for r in rows if r.get("part") == "use" and r["asset"] in ids], _seconds(d.get("seen"))
    # Microsoft doesn't document this field. Isolated is only said when it is there, and never that a device is not isolated.
    more = {"seen": d.get("seen"), **({"isolated": True} if re.search(r'"isolated"\s*:\s*"?true', d.get("mitigation") or "", re.I) else {})}
    if any((r.get("people") or 0) + (r.get("machines") or 0) >= BUSY for r in uses):
        return _found(a, "busy", uses, **more)
    if not str(d.get("onboarded") or "").lower().startswith("onboarded"):
        return _found(a, "unknown", uses, "no Defender sensor on it", **more)
    if now - seen > 86400:
        at = datetime.fromtimestamp(seen, timezone.utc)
        return _found(a, "unknown", uses, f"no data from its sensor since {at.day} {at:%b}", **more)
    if not str(d.get("health") or "active").lower().startswith("active"):
        return _found(a, "unknown", uses, "its sensor has a problem", **more)
    return _found(a, "in_use" if any(now - _seconds(r.get("seen")) < 86400 for r in uses) else "quiet", uses, **more)


def _account(a, ends, no_ends, signs, no_signs, now):
    mine = [r for r in ends + signs if r.get("part") == "account" and _is(a, [str(r.get("title")).lower()], [str(r.get("asset")).lower()])]
    cloud = any("@" in n for n in a["names"]) or any(GUID.match(i) for i in a["ids"])
    if any((r.get("machines") or 0) >= BUSY for r in mine):
        return _found(a, "busy", mine)
    if no_ends and not (cloud and no_ends.code == 400):                  # 400: the tenant has no such data, so nothing is missing
        return _found(a, "unknown", mine, str(no_ends), failed=True)
    if cloud and (no_signs or not any(r.get("part") == "alive" for r in signs)):
        gone = no_signs and no_signs.code != 400
        return _found(a, "unknown", mine, str(no_signs) if gone else "sign-ins from Entra ID need an Entra ID P2 license", failed=bool(gone))
    if any(now - _seconds(r.get("seen")) < 86400 for r in mine):
        return _found(a, "in_use", mine)
    return _found(a, "quiet", mine) if mine or cloud else _found(a, "unknown", mine, "Defender hasn't seen it sign in for a week")


def measure(found, ask=True, fresh=900):
    """Put how busy each asset is on it, as 'use'. Without ask, only what was measured in the last `fresh` seconds; the rest gets None."""
    now, open_ = time.time(), []
    for a in found:
        at, u = _USE.get(_key(a), (0, None))
        a["use"] = u if u and now - at < (60 if u.get("failed") else fresh) else None if _measurable(a) else _found(a, "unknown", [], "this kind of asset isn't measured")
        if a["use"] is None:
            open_.append(a)
    if not (ask and open_):
        return
    ms, who = [a for a in open_ if a["kind"] in MACHINE], [a for a in open_ if a["kind"] == "identity"]
    every = lambda xs, k: [x for a in xs for x in a[k]]
    bare = {n for n in every(who, "names") if "@" not in n} | {f for f in (_first(n, "identity") for n in every(who, "names")) if f not in GENERIC}
    ask_ends = ENDPOINTS % {"ids": _list(i for i in every(ms, "ids") if re.fullmatch(r"[0-9a-f]{40}", i)), "names": _list(every(ms, "names")),
                            "hosts": _list(_first(n, "device") for n in every(ms, "names")), "azure": _list(i for i in every(ms, "ids") if i.startswith("/")),
                            "sids": _list(i for i in every(who, "ids") if i.startswith("s-1-")), "accounts": _list(sorted(bare))}
    ask_signs = SIGN_INS % {"ids": _list(i for i in every(who, "ids") if GUID.match(i)), "names": _list(n for n in every(who, "names") if "@" in n)}

    def answer(q):
        try:
            return _hunt(q), None
        except NoAnswer as e:
            return [], e
    with ThreadPoolExecutor(2) as pool:
        ends, signs = pool.submit(answer, ask_ends), pool.submit(answer, ask_signs) if who else None
        (ends, no_ends), (signs, no_signs) = ends.result(), signs.result() if signs else ([], None)
    if len(_USE) > 5000:
        _USE.clear()
    for a in open_:
        a["use"] = _machine(a, ends, no_ends, now) if a["kind"] in MACHINE else _account(a, ends, no_ends, signs, no_signs, now)
        _USE[_key(a)] = (now, a["use"])
