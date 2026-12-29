"""Who may open the cockpit, and what each person may do.

Three roles, each including the one before:
  viewer   reads everything: Today, Results, To do, Weekly summary, Schedule, Live view
  analyst  also works: starts agents, ticks to-do steps, dismisses cards
  admin    also decides: schedule, budget, live or dry run, setup, people

Where a person's role comes from, first match wins:
  1. COCKPIT_ADMINS (emails or Entra object IDs on the container): always admin. The way back in if everyone is locked out.
     The first-run page puts the admin who created the app registration here.
  2. An Entra app role on the cockpit's enterprise application (Cockpit.Admin, Cockpit.Analyst, Cockpit.Viewer).
  3. The People page.
  4. Nobody has ever been an admin: the first person to sign in becomes one.
  5. The setting for everyone else on the People page: no access until an admin approves (default), or viewer.
Turning someone off on the People page wins over 2 to 5.

Every route is listed in GET_RULES or POST_RULES. A route that is not listed needs an admin, so a new one is
closed until someone decides who it is for (tests/test_access.py checks the list against server.py).
"""
import base64
import json
import logging
import re
import threading
from datetime import datetime, timedelta, timezone

from . import config

log = logging.getLogger("access")
ROLES = ("viewer", "analyst", "admin")
LABEL = {"viewer": "Viewer", "analyst": "Analyst", "admin": "Admin"}
ENTRA_ROLES = {"cockpit.viewer": "viewer", "cockpit.analyst": "analyst", "cockpit.admin": "admin"}
MAX_WAITING = 200                     # people who signed in and are not approved yet: enough for a SOC, not for a whole tenant

SCHEMA = """
CREATE TABLE IF NOT EXISTS people(
  id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT UNIQUE, name TEXT, oid TEXT, role TEXT, active INTEGER DEFAULT 1,
  source TEXT, added_by TEXT, added_at TEXT, last_seen TEXT);
CREATE TABLE IF NOT EXISTS activity(
  id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT, who TEXT, role TEXT, action TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS activity_t ON activity(t);"""

# ---------------------------------------------------------------- which role each route needs
OPEN, SIGNED_IN = "open", "signed_in"       # open: no sign-in at all; signed_in: any signed-in person, even without a role
GET_RULES = [
    (r"/api/health", OPEN),
    (r"/core/(palette\.css|mode\.js)", OPEN),      # colours and the dark/light switch: the "no access" page uses them too
    (r"/api/me", SIGNED_IN),
    (r"/api/app/articles", "analyst"),
    (r"/api/app/(today|results(/[^/]+)?|summary|assets|todo(/[^/]+(/activity)?)?|tasks|incidents)", "viewer"),
    (r"/api/schedule/pick", "analyst"),
    (r"/api/schedule(/preview)?", "viewer"),
    (r"/api/(state|events|onboarding|actions)", "viewer"),
    (r"/api/sessions/[^/]+(/output)?", "viewer"),
    (r"/stream|/replay/[^/]+", "viewer"),
    (r"/api/setup(/export|/subscriptions)?|/api/bootstrap", "admin"),
    (r"/api/updates", "viewer"),
    (r"/api/people(/find)?|/api/activity", "admin"),
    (r"/setup|/setup/login|/setup\.html", "admin"),
    (r"/|/app|/today|/results|/todo|/run|/schedule|/summary|/people|/updates|/live|/app\.html|/show\.html", "viewer"),
    (r"/(core|lib|themes)/[\w./-]+", SIGNED_IN),     # scripts, styles, theme files: the same in every deployment, no data
    (r"/favicon\.ico", SIGNED_IN),
]
POST_RULES = [
    (r"/api/actions/run", "analyst"),
    (r"/api/app/(ack|run)", "analyst"),
    (r"/api/app/todo/[^/]+", "analyst"),
    (r"/api/schedule/run", "analyst"),
    (r"/api/app/mode", "admin"),
    (r"/api/schedule(/evaluate|/reset)?", "admin"),
    (r"/api/setup/(import|answers|plan|apply)", "admin"),
    (r"/api/updates/check", "viewer"),              # looks on GitHub; changes nothing
    (r"/api/updates/install", "admin"),
    (r"/api/people(/add|/change|/remove|/default)", "admin"),
]
_GET = [(re.compile(p), r) for p, r in GET_RULES]
_POST = [(re.compile(p), r) for p, r in POST_RULES]


def needs(method, path):
    """The role a route needs. Not listed: admin."""
    if ".." in path:
        return "admin"
    for rx, role in (_GET if method == "GET" else _POST):
        if rx.fullmatch(path):
            return role
    return "admin"


def allows(role, need):
    if need == OPEN:
        return True
    if need == SIGNED_IN:
        return True            # the caller has already established that someone is signed in
    return role in ROLES and ROLES.index(role) >= ROLES.index(need)


# ---------------------------------------------------------------- the person behind the current request
_here = threading.local()


def set_current(person):
    _here.person = person


def who():
    """Who is behind this request; empty for the scheduler and the watchdog."""
    p = getattr(_here, "person", None)
    return (p.get("email") or p.get("name") or "") if p else ""


def _role_here():
    p = getattr(_here, "person", None)
    return (p or {}).get("role") or ""


# ---------------------------------------------------------------- storage
def init(store):
    with store.lock:
        store.db.executescript(SCHEMA)


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _keep(store):
    """Snapshot at once: a crash must not bring back access that was just taken away."""
    try:
        store.backup()
    except Exception as e:
        log.warning("snapshot after a change to people: %s", e)


def record(store, action, detail="", by=None, role=None):
    """One line in the activity log. Never deleted."""
    store.x("INSERT INTO activity(t,who,role,action,detail) VALUES(?,?,?,?,?)",
            (_now(), (who() if by is None else by) or "The cockpit", _role_here() if role is None else role, action[:200], str(detail)[:500]))


def activity(store, limit=200):
    return store.q("SELECT t, who, role, action, detail FROM activity ORDER BY id DESC LIMIT ?", (limit,))


# ---------------------------------------------------------------- sign-in: identity from the request
_EMAIL = ("preferred_username", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/upn", "upn")
_OID = ("http://schemas.microsoft.com/identity/claims/objectidentifier", "oid")
_ROLE = ("roles", "http://schemas.microsoft.com/ws/2008/06/identity/claims/role")


def from_easyauth(headers):
    """{'email','name','oid','entra_role'} from the headers Azure's sign-in adds, or None. Only read when that sign-in is on:
    it removes any copy a caller sends (config.TRUST_EASYAUTH)."""
    raw, login = headers.get("X-MS-CLIENT-PRINCIPAL"), headers.get("X-MS-CLIENT-PRINCIPAL-NAME")
    claims = {}
    role_type = None
    if raw:
        try:
            d = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)))
            role_type = d.get("role_typ")
            for c in d.get("claims") or []:
                claims.setdefault(c.get("typ"), []).append(str(c.get("val", "")))
        except (ValueError, AttributeError, TypeError):
            return None
    first = lambda keys: next((claims[k][0] for k in keys if claims.get(k)), "")
    email = (first(_EMAIL) or login or "").strip().lower()
    oid = (first(_OID) or headers.get("X-MS-CLIENT-PRINCIPAL-ID") or "").strip().lower()
    if not (email or oid):
        return None
    given = [ENTRA_ROLES.get(v.strip().lower()) for k in {*_ROLE, role_type} - {None} for v in claims.get(k, [])]
    given = [r for r in given if r]
    return {"email": email or oid, "name": first(("name",)), "oid": oid,
            "entra_role": max(given, key=ROLES.index) if given else None}


def named_admins():
    return {x.strip().lower() for x in re.split(r"[,;\s]+", config.ENV.get("COCKPIT_ADMINS", "")) if x.strip()}


def default_role(store):
    return "viewer" if store.meta("access:default") == "viewer" else None


_lock = threading.Lock()


def resolve(store, ident):
    """The person with their role now: {'email','name','role','active','source',...}. role None means no access."""
    email, oid = ident["email"].strip().lower(), (ident.get("oid") or "").lower()
    with _lock:
        row = None
        if oid:
            row = (store.q("SELECT * FROM people WHERE oid=?", (oid,)) or [None])[0]
            if row and not row["role"] and row["active"] and row["email"] != email:
                invite = store.q("SELECT id FROM people WHERE email=? AND oid IS NULL AND role IS NOT NULL", (email,))
                if invite:                # renamed while waiting, then added under the new address: the invite counts
                    store.x("DELETE FROM people WHERE id=?", (row["id"],))
                    row = None
        if not row:
            row = (store.q("SELECT * FROM people WHERE email=?", (email,)) or [None])[0]
            if row and oid and row["oid"] and row["oid"] != oid:
                # The same address on a different Entra account: a new person. Nothing carries over.
                store.x("UPDATE people SET oid=?, name=?, role=NULL, active=1, source='signed_in', added_by=NULL, added_at=? WHERE id=?",
                        (oid, ident.get("name"), _now(), row["id"]))
                record(store, "New account with a known address", f"{email}: earlier access was not carried over", by="The cockpit", role="")
                row = store.q("SELECT * FROM people WHERE id=?", (row["id"],))[0]
        pinned = bool({email, oid} & named_admins())
        ever_admin = bool(named_admins()) or store.meta("access:claimed") == "1"
        if pinned:
            role, source = "admin", "azure"
        elif row and not row["active"]:
            role, source = row["role"], row["source"]
        elif ident.get("entra_role"):
            role, source = ident["entra_role"], "entra"
        elif row and row["source"] in ("people", "first") and row["role"]:
            role, source = row["role"], row["source"]
        elif not ever_admin:
            role, source = "admin", "first"
        else:                                     # never given a role here, or the Entra role or COCKPIT_ADMINS entry is gone
            role, source = None, "signed_in"
        if role == "admin" and store.meta("access:claimed") != "1":
            store.meta("access:claimed", "1")     # from now on nobody becomes admin just by being first
        if not row:
            n = store.q("SELECT COUNT(*) n FROM people WHERE role IS NULL")[0]["n"]
            if role or n < MAX_WAITING:
                store.x("INSERT INTO people(email,name,oid,role,active,source,added_at,last_seen) VALUES(?,?,?,?,1,?,?,?)",
                        (email, ident.get("name"), oid or None, role, source, _now(), _now()))
                record(store, "First sign-in", LABEL[role] if role else "waiting for access", by=email, role=role or "")
                if role:
                    _keep(store)
            row = {"email": email, "name": ident.get("name"), "oid": oid, "active": 1, "last_seen": _now()}
        else:
            changed = (row["role"], row["source"]) != (role, source)
            stale = (row["last_seen"] or "") < (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
            if changed or stale or (oid and not row["oid"]) or (ident.get("name") and not row["name"]):
                store.x("UPDATE people SET oid=COALESCE(?,oid), name=COALESCE(NULLIF(?,''),name), role=?, source=?, active=?, last_seen=? WHERE id=?",
                        (oid or None, ident.get("name") or "", role, source, 1 if pinned else row["active"], _now(), row["id"]))
            if oid and row["oid"] == oid and email != row["email"] and not store.q("SELECT 1 FROM people WHERE email=?", (email,)):
                store.x("UPDATE people SET email=? WHERE id=?", (email, row["id"]))      # same account, renamed
                row["email"] = email
            action = "Role now " + (LABEL[role] if role else "none")
            hour = (datetime.now(timezone.utc) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
            # two browsers can hold an old and a new Entra role for a while: one line an hour is enough
            if changed and not store.q("SELECT 1 FROM activity WHERE who=? AND action=? AND t>? LIMIT 1", (row["email"], action, hour)):
                record(store, action,
                       {"azure": "named in COCKPIT_ADMINS", "entra": "from Entra", "first": "first admin"}.get(source, "no longer given by Entra or COCKPIT_ADMINS"),
                       by=row["email"], role=role or "")
                _keep(store)
    active = bool(row["active"]) or pinned
    if active and role is None:
        role = default_role(store)
    return {"email": row["email"], "name": ident.get("name") or row.get("name") or "", "role": role if active else None,
            "active": active, "source": source}


def still_allowed(store, person):
    """For connections that stay open: whether this person may still read. The sign-in is not checked again."""
    if person.get("source") == "local" or {person["email"]} & named_admins():
        return True
    r = store.q("SELECT role, active FROM people WHERE email=?", (person["email"],))
    return bool(r and r[0]["active"] and (r[0]["role"] or default_role(store))) or bool(not r and default_role(store))


def admins(store):
    """Up to three admins to ask: those who have signed in, otherwise the ones named in COCKPIT_ADMINS."""
    return store.q("SELECT email, name FROM people WHERE role='admin' AND active=1 ORDER BY last_seen DESC LIMIT 3") \
        or [{"email": a, "name": ""} for a in sorted(named_admins()) if "@" in a][:3]


# ---------------------------------------------------------------- the People page
def people(store):
    rows = store.q("SELECT id, email, name, role, active, source, added_by, added_at, last_seen FROM people")
    seen = {r["email"] for r in rows}
    rows += [{"id": None, "email": a, "name": "", "role": "admin", "active": 1, "source": "azure", "added_by": None, "added_at": None, "last_seen": None}
             for a in sorted(named_admins()) if "@" in a and a not in seen]
    order = {"admin": 0, "analyst": 1, "viewer": 2}
    for r in rows:
        r["state"] = "off" if not r["active"] else ("everyone" if default_role(store) else "waiting") if r["role"] is None else "active" if r["last_seen"] else "invited"
    rows.sort(key=lambda r: (r["state"] == "off", order.get(r["role"], 3), r["email"]))
    return {"people": rows, "default": default_role(store) or "none"}


def waiting(store):
    if default_role(store):
        return 0
    return store.q("SELECT COUNT(*) n FROM people WHERE role IS NULL AND active=1")[0]["n"]


class Refused(ValueError):
    pass


def _row(store, pid):
    r = store.q("SELECT * FROM people WHERE id=?", (pid,))
    if not r:
        raise Refused("That person is no longer in the list.")
    return r[0]


def _keep_an_admin(store, row, becomes):
    """The last admin cannot be removed, turned off or given a lower role. Only admins who have signed in count: an address
    with a typing mistake never will. Someone from COCKPIT_ADMINS counts while still named there, and an admin from Entra
    when they were here in the last 30 days, because the cockpit is not told when Entra takes a role away."""
    if row["role"] != "admin" or not row["active"] or becomes == "admin":
        return
    month = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in store.q("SELECT * FROM people WHERE role='admin' AND active=1 AND last_seen IS NOT NULL AND id!=?", (row["id"],)):
        if r["source"] in ("people", "first") or (r["source"] == "azure" and {r["email"], r["oid"]} & named_admins()) \
                or (r["source"] == "entra" and r["last_seen"] > month):
            return
    raise Refused("No other admin has signed in yet. Make someone else an admin, and let them sign in first.")


def _role(v):
    if v not in ROLES:
        raise Refused("Choose Viewer, Analyst or Admin.")
    return v


def add(store, email, role, name="", oid="", directory=False):
    email, role = str(email or "").strip().lower(), _role(role)
    if not re.fullmatch(r"[^@\s,;<>\"']+@[^@\s,;<>\"']+\.[^@\s,;<>\"']+", email) or len(email) > 254:
        raise Refused("Enter a work email address, such as sara@contoso.com.")
    if directory and not oid:
        u = exact(email)
        if u is None:
            raise Refused(f"Nobody in your directory has the address {email}. Check the spelling, or search by name.")
        if u:
            email, name, oid = u["email"].lower(), u["name"], u["oid"]
    with _lock:
        have = store.q("SELECT * FROM people WHERE email=? OR (oid IS NOT NULL AND oid=?)", (email, (oid or "-").lower()))
        if have and (have[0]["role"] or not have[0]["active"]):
            raise Refused(f"{have[0]['email']} is already in the list. Change the role there.")
        if have:
            store.x("UPDATE people SET role=?, source='people', added_by=?, added_at=? WHERE id=?", (role, who(), _now(), have[0]["id"]))
        else:
            store.x("INSERT INTO people(email,name,oid,role,active,source,added_by,added_at) VALUES(?,?,?,?,1,'people',?,?)",
                    (email, name or "", (oid or "").lower() or None, role, who(), _now()))
    record(store, "Gave access", f"{email} as {LABEL[role]}")
    _keep(store)
    return people(store)


def change(store, pid, role=None, active=None):
    with _lock:
        r = _row(store, pid)
        if {r["email"], r["oid"]} & named_admins():
            raise Refused("This admin is set in Azure (COCKPIT_ADMINS on the container app). Change it there.")
        if role is not None:
            _role(role)
            if r["source"] == "entra":
                raise Refused("This role comes from Entra. Change it on the cockpit's enterprise application, under Users and groups.")
            _keep_an_admin(store, r, role)
            store.x("UPDATE people SET role=?, source='people', added_by=COALESCE(added_by,?) WHERE id=?", (role, who(), pid))
            record(store, "Changed a role", f"{r['email']}: {LABEL.get(r['role'], 'no access')} to {LABEL[role]}")
        if active is not None:
            if not active:
                _keep_an_admin(store, r, None)
            store.x("UPDATE people SET active=? WHERE id=?", (1 if active else 0, pid))
            record(store, "Turned access back on" if active else "Turned access off", r["email"])
    _keep(store)
    return people(store)


def remove(store, pid):
    with _lock:
        r = _row(store, pid)
        if {r["email"], r["oid"]} & named_admins():
            raise Refused("This admin is set in Azure (COCKPIT_ADMINS on the container app). Change it there.")
        _keep_an_admin(store, r, None)
        store.x("DELETE FROM people WHERE id=?", (pid,))
        record(store, "Removed a person", f"{r['email']} ({LABEL.get(r['role'], 'no access')})")
    _keep(store)
    return people(store)


def set_default(store, value):
    if value not in ("none", "viewer"):
        raise Refused("Choose no access or Viewer.")
    store.meta("access:default", value)
    record(store, "Changed access for everyone else", "Anyone who signs in is a Viewer" if value == "viewer" else "No access until an admin approves")
    _keep(store)
    return people(store)


def _users(flt, top):
    import urllib.parse
    import urllib.request
    from . import auth
    url = "https://graph.microsoft.com/v1.0/users?" + urllib.parse.urlencode({"$filter": flt, "$select": "id,displayName,mail,userPrincipalName", "$top": top})
    r = urllib.request.Request(url, headers={"Authorization": "Bearer " + auth.graph_token.get()})
    with urllib.request.urlopen(r, timeout=15) as resp:
        got = json.load(resp).get("value", [])
    # people sign in with their user principal name, which can differ from their mail address; guests with their own address
    return [{"oid": u.get("id"), "name": u.get("displayName") or "",
             "email": (u.get("mail") or u["userPrincipalName"]) if "#EXT#" in u["userPrincipalName"] else u["userPrincipalName"]} for u in got if u.get("userPrincipalName")]


def find(q):
    """People in the customer's directory, for the add box (Entra sign-in only)."""
    v = str(q or "").strip()[:60].replace("'", "''")
    if len(v) < 2:
        return {"people": []}
    try:
        return {"people": _users(" or ".join(f"startswith({f},'{v}')" for f in ("displayName", "mail", "userPrincipalName")), 8)}
    except Exception as e:
        log.warning("directory search: %s", e)
        return {"people": [], "error": "The directory could not be searched. Type the full sign-in name instead, such as sara@contoso.com."}


def exact(email):
    """The directory's entry for one address: a person, None when nobody has it, False when the directory cannot be read."""
    v = email.replace("'", "''")
    try:
        got = _users(f"userPrincipalName eq '{v}' or mail eq '{v}'", 5)
    except Exception as e:
        log.warning("directory lookup: %s", e)
        return False
    return next((u for u in got if u["email"].lower() == email), got[0] if len(got) == 1 else None)
