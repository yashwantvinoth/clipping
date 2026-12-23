"""SQLite storage for accounts, sources, clips, posts, stats and settings."""
import json
import sqlite3
import threading
import time
from typing import Any

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS accounts (
  id INTEGER PRIMARY KEY, platform TEXT NOT NULL, remote_id TEXT NOT NULL, name TEXT, handle TEXT,
  avatar TEXT, access_token TEXT, refresh_token TEXT, expires_at REAL, data TEXT DEFAULT '{}',
  followers INTEGER, status TEXT DEFAULT 'ok', error TEXT, created REAL,
  UNIQUE(platform, remote_id)
);

CREATE TABLE IF NOT EXISTS sources (
  id INTEGER PRIMARY KEY, platform TEXT NOT NULL, url TEXT NOT NULL, remote_id TEXT NOT NULL, name TEXT,
  avatar TEXT, enabled INTEGER DEFAULT 1, options TEXT DEFAULT '{}', account_ids TEXT DEFAULT '[]',
  auto_approve INTEGER DEFAULT 0, last_checked REAL, last_error TEXT, created REAL,
  UNIQUE(platform, remote_id)
);

CREATE TABLE IF NOT EXISTS videos (
  id INTEGER PRIMARY KEY, source_id INTEGER, remote_id TEXT NOT NULL, url TEXT, title TEXT,
  published REAL, status TEXT, job_id TEXT, note TEXT, created REAL, updated REAL,
  UNIQUE(source_id, remote_id)
);

CREATE TABLE IF NOT EXISTS clips (
  id INTEGER PRIMARY KEY, job_id TEXT, source_id INTEGER, video_title TEXT, video_url TEXT, idx INTEGER,
  file TEXT, thumb TEXT, title TEXT, caption TEXT, transcript TEXT, duration REAL, score REAL,
  start REAL, status TEXT DEFAULT 'pending', account_ids TEXT DEFAULT '[]', created REAL, decided REAL
);

CREATE TABLE IF NOT EXISTS posts (
  id INTEGER PRIMARY KEY, clip_id INTEGER, account_id INTEGER, platform TEXT, status TEXT,
  scheduled_at REAL, posted_at REAL, remote_id TEXT, publish_id TEXT, url TEXT, privacy TEXT,
  error TEXT, attempts INTEGER DEFAULT 0, views INTEGER DEFAULT 0, likes INTEGER DEFAULT 0,
  comments INTEGER DEFAULT 0, shares INTEGER DEFAULT 0, stats_at REAL
);

CREATE TABLE IF NOT EXISTS stats (
  id INTEGER PRIMARY KEY, post_id INTEGER, at REAL, views INTEGER, likes INTEGER, comments INTEGER, shares INTEGER
);
CREATE INDEX IF NOT EXISTS stats_post ON stats(post_id, at);

CREATE TABLE IF NOT EXISTS account_stats (id INTEGER PRIMARY KEY, account_id INTEGER, at REAL, followers INTEGER);

CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY, at REAL, level TEXT, kind TEXT, message TEXT, ref TEXT
);
CREATE INDEX IF NOT EXISTS activity_at ON activity(at);

CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY, at REAL, kind TEXT, title TEXT, body TEXT, url TEXT, read INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS push_subs (
  id INTEGER PRIMARY KEY, endpoint TEXT UNIQUE, data TEXT, agent TEXT, created REAL
);

CREATE TABLE IF NOT EXISTS topics (
  id INTEGER PRIMARY KEY, title TEXT, highlight TEXT DEFAULT '[]', query TEXT, links TEXT DEFAULT '[]',
  status TEXT DEFAULT 'queued', origin TEXT, pos REAL DEFAULT 0, job_id TEXT, ranking_job_id TEXT, clip_id INTEGER,
  note TEXT, created REAL, updated REAL, started REAL, made REAL
);

CREATE TABLE IF NOT EXISTS ap_channels (account_id INTEGER PRIMARY KEY, config TEXT, created REAL);

CREATE TABLE IF NOT EXISTS used_media (remote_id TEXT PRIMARY KEY, topic_id INTEGER, at REAL);

CREATE TABLE IF NOT EXISTS earnings (
  id INTEGER PRIMARY KEY, at REAL, source TEXT, amount REAL, note TEXT, created REAL
);
"""

# Columns added after the first release (added with ALTER TABLE if missing).
MIGRATIONS = {
    "activity": {"actor": "TEXT", "platform": "TEXT", "detail": "TEXT"},
    "sources": {"backfill": "TEXT", "permission": "TEXT"},
    "clips": {"credit_name": "TEXT", "credit_url": "TEXT"},
    "posts": {"avd": "REAL", "avd_pct": "REAL", "swipe_pct": "REAL"},
    "topics": {"account_id": "INTEGER", "subject": "TEXT"},
}

JSON_COLS = {"data", "options", "account_ids", "backfill", "highlight", "links"}
_local = threading.local()
_write_lock = threading.RLock()


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    path = str(config.DATA_DIR / "clipper.db")
    if c is None or getattr(_local, "path", None) != path:
        config.DATA_DIR.mkdir(parents=True, exist_ok=True)
        c = sqlite3.connect(path, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn, _local.path = c, path
    return c


def init() -> None:
    with _write_lock:
        conn().executescript(SCHEMA)
        for table, cols in MIGRATIONS.items():
            have = {r[1] for r in conn().execute(f"PRAGMA table_info({table})")}
            for col, typ in cols.items():
                if col not in have:
                    conn().execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
        conn().execute("CREATE INDEX IF NOT EXISTS activity_kind ON activity(kind, at)")
        conn().commit()


def _row(r: sqlite3.Row | None) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_COLS & d.keys():
        try:
            d[k] = json.loads(d[k]) if d[k] else ({} if k in ("data", "options") else [])
        except (TypeError, ValueError):
            pass
    return d


def all(sql: str, args: tuple | list = ()) -> list[dict]:  # noqa: A001
    return [_row(r) for r in conn().execute(sql, args).fetchall()]


def one(sql: str, args: tuple | list = ()) -> dict | None:
    return _row(conn().execute(sql, args).fetchone())


def scalar(sql: str, args: tuple | list = ()) -> Any:
    r = conn().execute(sql, args).fetchone()
    return r[0] if r else None


def execute(sql: str, args: tuple | list = ()) -> int:
    with _write_lock:
        cur = conn().execute(sql, args)
        conn().commit()
        return cur.lastrowid


def _enc(v):
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def insert(table: str, **fields) -> int:
    keys = list(fields)
    return execute(f"INSERT INTO {table} ({','.join(keys)}) VALUES ({','.join('?' * len(keys))})",
                   [_enc(fields[k]) for k in keys])


def update(table: str, id_: int, **fields) -> None:
    if not fields:
        return
    sets = ",".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {sets} WHERE id=?", [_enc(v) for v in fields.values()] + [id_])


def log(message: str, level: str = "info", kind: str = "general", ref: str | None = None,
        actor: str = "system", platform: str | None = None, detail: dict | str | None = None) -> None:
    """Record something in History.

    kind: source | account | clip | post | job | settings | automation | stats | money | security | general
    actor: "you" for things a person did in the app, "system" for automatic actions.
    """
    if isinstance(detail, dict):
        detail = json.dumps(detail, default=str)
    insert("activity", at=time.time(), level=level, kind=kind, message=message, ref=ref, actor=actor,
           platform=platform, detail=detail)
    print(f"[{level}] {message}", flush=True)


PLATFORM_NAMES = {"youtube": "YouTube", "tiktok": "TikTok", "instagram": "Instagram", "twitch": "Twitch"}


def pname(platform: str | None) -> str:
    """Display name for a platform key ("youtube" -> "YouTube")."""
    return PLATFORM_NAMES.get(platform or "", (platform or "").title())
