"""Settings. Standard library only.

Local (Mac):   secrets in .env, data in ./var, Perception token from the Azure CLI sign-in.
Azure:         secrets as environment variables (Key Vault references), data in COCKPIT_DATA_DIR,
               Perception and Graph tokens from the app registration (client credentials).
"""
import functools
import json
import os
import shutil
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env(path):
    env = {}
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


_KEYS = ("TENANT_ID", "CLIENT_ID", "CLIENT_SECRET", "PERCEPTION_MCP_URL", "PERCEPTION_SCOPE", "GRAPH_SCOPE")
ENV = {**_load_env(ROOT / ".env"), **{k: v for k, v in os.environ.items() if k.startswith("COCKPIT_") or k in _KEYS}}

TENANT_ID = ENV.get("TENANT_ID", "")
CLIENT_ID = "" if ENV.get("CLIENT_ID") == "unset" else ENV.get("CLIENT_ID", "")   # "unset" until the cockpit creates its app (bootstrap.py)
CLIENT_SECRET = "" if ENV.get("CLIENT_SECRET") == "unset" else ENV.get("CLIENT_SECRET", "")
MCP_URL = ENV.get("PERCEPTION_MCP_URL", "https://perception.microsoft.com/mcp")
PERCEPTION_SCOPE = ENV.get("PERCEPTION_SCOPE", "https://api.securitycopilot.microsoft.com/Perception.Operate.All")
GRAPH_SCOPE = ENV.get("GRAPH_SCOPE", "https://graph.microsoft.com/.default")

# cli = Azure CLI sign-in (local), app = the app registration's own identity (Azure / unattended)
AUTH_MODE = ENV.get("COCKPIT_AUTH", "cli" if shutil.which("az") else "app")

DATA_DIR = Path(ENV.get("COCKPIT_DATA_DIR", str(ROOT / "var")))
DATA_DIR.mkdir(parents=True, exist_ok=True)
VAR = DATA_DIR
DB_PATH = Path(ENV.get("COCKPIT_DB_PATH", str(DATA_DIR / "cockpit.db")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
BACKUP_DIR = ENV.get("COCKPIT_BACKUP_DIR", "")          # Azure: NFS share; SQLite snapshots every BACKUP_EVERY_S
BACKUP_EVERY_S = int(ENV.get("COCKPIT_BACKUP_EVERY_S", "300"))

BIND = ENV.get("COCKPIT_BIND", "127.0.0.1")
PORT = int(ENV.get("COCKPIT_PORT", "8787"))
TRUST_EASYAUTH = ENV.get("COCKPIT_TRUST_EASYAUTH", "0") == "1"   # Azure Container Apps authentication in front
SESSION_POLL_S = int(ENV.get("COCKPIT_SESSION_POLL_S", "15"))
INCIDENT_POLL_S = int(ENV.get("COCKPIT_INCIDENT_POLL_S", "60"))
UNCOVERED_AFTER_MIN = int(ENV.get("COCKPIT_UNCOVERED_AFTER_MIN", "15"))
INCIDENT_LOOKBACK_DAYS = int(ENV.get("COCKPIT_INCIDENT_LOOKBACK_DAYS", "14"))  # two weeks, so response times can compare to the week before

ROSTER = json.loads((ROOT / "cockpit" / "roster.json").read_text())

# The account profile lives with the data (persisted); first run copies the shipped template.
# Azure: on the persistent share (BACKUP_DIR); the local data disk is wiped on every restart.
PROFILE_PATH = Path(ENV.get("COCKPIT_PROFILE_PATH", str(Path(BACKUP_DIR or DATA_DIR) / "profile.json")))
if not PROFILE_PATH.exists():
    legacy = ROOT / "cockpit" / "profile.json"          # pre-refactor local location
    shutil.copy(legacy if legacy.exists() else ROOT / "cockpit" / "profile.example.json", PROFILE_PATH)


# Zones whose clock moves in summer; the others keep the offset they were saved with.
SUMMER_TIME = {"UK": "Europe/London"}


def load_profile():
    p = json.loads(PROFILE_PATH.read_text())
    zone = SUMMER_TIME.get(p.get("tz_name"))
    if zone:
        try:
            from zoneinfo import ZoneInfo
            p["tz_offset_h"] = datetime.now(ZoneInfo(zone)).utcoffset().total_seconds() / 3600
        except Exception:       # no time zone data on this machine: the saved offset stands
            pass
    return p


changing = threading.RLock()     # hold it from load_profile to save_profile, so two people saving at once never undo each other


def one_at_a_time(f):
    @functools.wraps(f)
    def g(*a, **k):
        with changing:
            return f(*a, **k)
    return g


@one_at_a_time
def save_profile(p):
    tmp = PROFILE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1))
    tmp.replace(PROFILE_PATH)


PROFILE = load_profile()
