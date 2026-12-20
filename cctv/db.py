"""SQLite storage. One short-lived connection per call keeps threads safe."""
import sqlite3
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, pw_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('admin','operator','viewer')),
  active INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS cameras(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, location TEXT DEFAULT '',
  driver TEXT NOT NULL DEFAULT 'sim', url TEXT DEFAULT '',
  username TEXT DEFAULT '', password TEXT DEFAULT '',
  enabled INTEGER NOT NULL DEFAULT 1,
  record_mode TEXT NOT NULL DEFAULT 'motion' CHECK(record_mode IN ('off','continuous','motion')),
  motion_sensitivity INTEGER NOT NULL DEFAULT 5,
  retention_days INTEGER NOT NULL DEFAULT 14, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS recordings(
  id INTEGER PRIMARY KEY, camera_id INTEGER NOT NULL REFERENCES cameras(id) ON DELETE CASCADE,
  path TEXT NOT NULL, started REAL NOT NULL, ended REAL, size INTEGER DEFAULT 0,
  trigger TEXT DEFAULT 'continuous', locked INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS rec_cam_time ON recordings(camera_id, started);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, camera_id INTEGER REFERENCES cameras(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, detail TEXT DEFAULT '', ts REAL NOT NULL,
  snapshot TEXT DEFAULT '', ack_by TEXT, ack_ts REAL);
CREATE INDEX IF NOT EXISTS ev_ts ON events(ts);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, username TEXT, action TEXT NOT NULL, detail TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


class DB:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path, timeout=15)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        c.execute("PRAGMA journal_mode=WAL")
        try:
            yield c
            c.commit()
        finally:
            c.close()

    def init(self):
        with self.conn() as c:
            c.executescript(SCHEMA)

    def q(self, sql, args=()):
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql, args=()):
        with self.conn() as c:
            cur = c.execute(sql, args)
            return cur.lastrowid

    # ---- convenience helpers ----
    def audit(self, username, action, detail=""):
        self.x("INSERT INTO audit(ts,username,action,detail) VALUES(?,?,?,?)",
               (time.time(), username, action, detail))

    def add_event(self, camera_id, kind, detail="", snapshot=""):
        return self.x("INSERT INTO events(camera_id,kind,detail,ts,snapshot) VALUES(?,?,?,?,?)",
                      (camera_id, kind, detail, time.time(), snapshot))

    def get_setting(self, key, default=""):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set_setting(self, key, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, value))
