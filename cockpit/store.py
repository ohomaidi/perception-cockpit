"""SQLite store. The events table's rowid is the cursor for live streaming."""
import json
import sqlite3
import threading

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(
  id TEXT PRIMARY KEY, title TEXT, playbook TEXT, status TEXT, status_detail TEXT,
  created_at TEXT, updated_at TEXT, finalized INTEGER DEFAULT 0, health TEXT,
  summary TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS runs(
  id TEXT, session_id TEXT, agent TEXT, team TEXT, status TEXT, status_detail TEXT,
  started_at TEXT, completed_at TEXT, duration_ms INTEGER, updated_at TEXT, raw TEXT,
  PRIMARY KEY(session_id, id));
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, session_id TEXT, run_id TEXT, seq INTEGER, t TEXT, type TEXT, content TEXT);
CREATE TABLE IF NOT EXISTS events(
  id TEXT PRIMARY KEY, session_id TEXT, t TEXT, kind TEXT, agent TEXT, team TEXT, body TEXT);
CREATE INDEX IF NOT EXISTS ev_session ON events(session_id, t);
CREATE TABLE IF NOT EXISTS outputs(
  session_id TEXT, path TEXT, type TEXT, size INTEGER, text TEXT, PRIMARY KEY(session_id, path));
CREATE TABLE IF NOT EXISTS incidents(
  id TEXT PRIMARY KEY, title TEXT, severity TEXT, status TEXT, classification TEXT,
  created_at TEXT, updated_at TEXT, alert_ids TEXT, covered_by TEXT, url TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def restore_if_needed(path=config.DB_PATH):
    """Azure: the live DB sits on fast local disk; a new revision restores the latest snapshot from the share."""
    import shutil
    from pathlib import Path
    if config.BACKUP_DIR and not Path(path).exists():
        snap = Path(config.BACKUP_DIR) / Path(path).name
        if snap.exists():
            shutil.copy(snap, path)


class Store:
    frozen = False      # during an update: the next version starts from the last snapshot (updates.py)

    def backup(self):
        """Atomic snapshot to BACKUP_DIR (NFS share in Azure)."""
        from pathlib import Path
        if not config.BACKUP_DIR or self.frozen:
            return
        import os
        dst = Path(config.BACKUP_DIR) / Path(config.DB_PATH).name
        tmp = dst.with_name(f".{dst.name}.{os.getpid()}.tmp")
        with self.lock:                      # one snapshot at a time; written whole, then swapped in
            out = sqlite3.connect(str(tmp))
            self.db.backup(out)
            out.execute("PRAGMA journal_mode=DELETE")
            out.close()
            tmp.replace(dst)
            for leftover in dst.parent.glob(f".{dst.name}.*.tmp-*"):
                leftover.unlink(missing_ok=True)

    def __init__(self, path=config.DB_PATH):
        restore_if_needed(path)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
            self.db.execute("PRAGMA journal_mode=WAL")

    # ---- generic
    def q(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def add_column(self, table, col):
        """Databases made by an earlier version get the column added; new ones already have it."""
        with self.lock:
            if col not in [r[1] for r in self.db.execute(f"PRAGMA table_info({table})")]:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
                self.db.commit()

    def meta(self, k, v=None):
        if v is None:
            r = self.q("SELECT v FROM meta WHERE k=?", (k,))
            return r[0]["v"] if r else None
        self.x("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, str(v)))

    # ---- events
    def add_events(self, events):
        """Insert events; returns how many were new."""
        n = 0
        with self.lock:
            for e in events:
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO events(id,session_id,t,kind,agent,team,body) VALUES(?,?,?,?,?,?,?)",
                    (e["id"], e.get("session"), e["t"], e["kind"], e.get("agent"), e.get("team"), json.dumps(e)))
                n += cur.rowcount
            self.db.commit()
        return n

    def events_since(self, rowid, limit=500):
        rows = self.q("SELECT rowid AS cursor, body FROM events WHERE rowid>? ORDER BY rowid LIMIT ?", (rowid, limit))
        return [{**json.loads(r["body"]), "cursor": r["cursor"]} for r in rows]

    def session_events(self, sid):
        return [json.loads(r["body"]) for r in
                self.q("SELECT body FROM events WHERE session_id=? ORDER BY t, rowid", (sid,))]

    def max_cursor(self):
        return self.q("SELECT IFNULL(MAX(rowid),0) AS m FROM events")[0]["m"]
