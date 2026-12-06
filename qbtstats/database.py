"""The statistics database: its tables, opening it, upgrading older files, and small stored values."""

import sqlite3
import time

from .config import DATA_DIR, DB_PATH
from . import view

SCHEMA = """
CREATE TABLE IF NOT EXISTS torrent_hour(hour INTEGER, hash TEXT, up INTEGER DEFAULT 0, down INTEGER DEFAULT 0,
  PRIMARY KEY(hour, hash));
CREATE TABLE IF NOT EXISTS seed_day(day INTEGER, hash TEXT, seed INTEGER DEFAULT 0, PRIMARY KEY(day, hash));
-- traffic split by a peer property: dim is country | isp | kind | source | tracker | client
CREATE TABLE IF NOT EXISTS dim_hour(hour INTEGER, dim TEXT, key TEXT, up INTEGER DEFAULT 0, down INTEGER DEFAULT 0,
  conns INTEGER DEFAULT 0, PRIMARY KEY(hour, dim, key));
CREATE TABLE IF NOT EXISTS labels(dim TEXT, key TEXT, name TEXT, extra TEXT, PRIMARY KEY(dim, key));
-- seconds per hour in each state; time not covered at all = computer off or asleep
CREATE TABLE IF NOT EXISTS uptime_hour(hour INTEGER PRIMARY KEY, connected INTEGER DEFAULT 0,
  firewalled INTEGER DEFAULT 0, disconnected INTEGER DEFAULT 0, stopped INTEGER DEFAULT 0);
-- speed (bytes/s), weighted by time: samples = seconds measured, up_sum / dl_sum = bytes/s x seconds;
-- limited / at_limit = seconds an upload limit was set / reached
CREATE TABLE IF NOT EXISTS speed_hour(hour INTEGER PRIMARY KEY, samples INTEGER DEFAULT 0, up_sum INTEGER DEFAULT 0,
  up_max INTEGER DEFAULT 0, dl_sum INTEGER DEFAULT 0, dl_max INTEGER DEFAULT 0, limited INTEGER DEFAULT 0,
  at_limit INTEGER DEFAULT 0, up_limit INTEGER DEFAULT 0);
-- the same per minute, for zooming into the speed chart; kept for SPEED_MIN_DAYS days
CREATE TABLE IF NOT EXISTS speed_min(minute INTEGER PRIMARY KEY, secs REAL DEFAULT 0, up_sum REAL DEFAULT 0,
  dl_sum REAL DEFAULT 0, up_max INTEGER DEFAULT 0, dl_max INTEGER DEFAULT 0);
-- every speed sample (1.5 s apart) for the last RAW_KEEP seconds: the Live chart's short views, across restarts
CREATE TABLE IF NOT EXISTS speed_raw(t INTEGER PRIMARY KEY, up REAL, dl REAL);
CREATE TABLE IF NOT EXISTS disk_hour(hour INTEGER PRIMARY KEY, free INTEGER, total INTEGER, path TEXT);
-- tracker announces seen per poll: working / failing / other (not contacted yet, updating, disabled)
CREATE TABLE IF NOT EXISTS tracker_hour(hour INTEGER, host TEXT, working INTEGER DEFAULT 0, failing INTEGER DEFAULT 0,
  other INTEGER DEFAULT 0, PRIMARY KEY(hour, host));
CREATE TABLE IF NOT EXISTS tracker_now(host TEXT PRIMARY KEY, torrents INTEGER, working INTEGER, failing INTEGER,
  msg TEXT, seeds INTEGER, leeches INTEGER, ts INTEGER);
-- connection attempts refused by the IP filter, by the country of the IP's network
CREATE TABLE IF NOT EXISTS blocked_hour(hour INTEGER, cc TEXT, n INTEGER DEFAULT 0, PRIMARY KEY(hour, cc));
CREATE TABLE IF NOT EXISTS blocked_ip_day(day INTEGER, ip TEXT, PRIMARY KEY(day, ip));
CREATE TABLE IF NOT EXISTS torrents(hash TEXT PRIMARY KEY, name TEXT, size INTEGER, added_on INTEGER,
  uploaded INTEGER, downloaded INTEGER, seeding_time INTEGER, ratio REAL, state TEXT, last_seen INTEGER);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
-- per torrent, per day: traffic by peer country / client / ISP (for the torrent and ISP detail panels)
CREATE TABLE IF NOT EXISTS td_day(day INTEGER, hash TEXT, dim TEXT, key TEXT, up INTEGER DEFAULT 0,
  down INTEGER DEFAULT 0, PRIMARY KEY(day, hash, dim, key));
-- per country, per day: traffic by ISP / connection type / client / peer source (for the country panel)
CREATE TABLE IF NOT EXISTS cd_day(day INTEGER, cc TEXT, dim TEXT, key TEXT, up INTEGER DEFAULT 0,
  down INTEGER DEFAULT 0, conns INTEGER DEFAULT 0, PRIMARY KEY(day, cc, dim, key));
CREATE INDEX IF NOT EXISTS td_dim ON td_day(dim, key, day);
-- the fastest single connection per day to / from each country and provider (dim: country | isp), and when
CREATE TABLE IF NOT EXISTS fast_day(day INTEGER, dim TEXT, key TEXT, up_max REAL DEFAULT 0, up_at INTEGER,
  dl_max REAL DEFAULT 0, dl_at INTEGER, PRIMARY KEY(day, dim, key));
-- peers connected at the same time (sum over all torrents), sampled every check
CREATE TABLE IF NOT EXISTS peers_hour(hour INTEGER PRIMARY KEY, samples INTEGER DEFAULT 0, peers_sum INTEGER DEFAULT 0,
  peers_max INTEGER DEFAULT 0, peers_max_at INTEGER);
"""
TD_DIMS = ("country", "client", "isp")
CD_DIMS = ("isp", "kind", "client", "source")
TORRENT_COLS = {"category": "TEXT", "tags": "TEXT", "last_activity": "INTEGER", "num_complete": "INTEGER",
                "num_incomplete": "INTEGER", "total_wasted": "INTEGER", "tracker": "TEXT", "private": "INTEGER",
                "tracker_key": "INTEGER"}


def db(path=None):
    """A database connection. Without a path, inside a page request: the instance (or All) the page shows;
    otherwise stats.db, instance 1's file."""
    if path is None and getattr(view.VIEW, "sel", None) is not None:
        return view.view_db(view.VIEW.sel)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path or DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def migrate(con):
    con.executescript(SCHEMA)
    has = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "country_hour" in has:  # version 1 stored countries in their own table
        con.execute("INSERT OR IGNORE INTO dim_hour SELECT hour, 'country', cc, up, down, 0 FROM country_hour")
        con.execute("INSERT OR IGNORE INTO labels SELECT 'country', cc, name, NULL FROM countries")
        con.execute("DROP TABLE country_hour")
        con.execute("DROP TABLE IF EXISTS countries")
    cols = {r[1] for r in con.execute("PRAGMA table_info(torrents)")}
    for c, t in TORRENT_COLS.items():
        if c not in cols:
            con.execute(f"ALTER TABLE torrents ADD COLUMN {c} {t}")
    if "wasted" not in {r[1] for r in con.execute("PRAGMA table_info(torrent_hour)")}:
        con.execute("ALTER TABLE torrent_hour ADD COLUMN wasted INTEGER DEFAULT 0")
    # one "Unknown" client: unreadable peer IDs ("Unknown [...]"), no ID, and traffic not matched to a peer ("?")
    odd = "dim = 'client' AND (key LIKE 'Unknown [%' OR key = '?')"
    if con.execute(f"SELECT 1 FROM dim_hour WHERE {odd} LIMIT 1").fetchone() or \
            con.execute(f"SELECT 1 FROM cd_day WHERE {odd} LIMIT 1").fetchone():
        con.execute(f"INSERT INTO dim_hour(hour, dim, key, up, down, conns) SELECT hour, 'client', 'Unknown', SUM(up), "
                    f"SUM(down), SUM(conns) FROM dim_hour WHERE {odd} GROUP BY hour ON CONFLICT(hour, dim, key) DO UPDATE "
                    "SET up = up + excluded.up, down = down + excluded.down, conns = conns + excluded.conns")
        con.execute(f"INSERT INTO td_day(day, hash, dim, key, up, down) SELECT day, hash, 'client', 'Unknown', SUM(up), "
                    f"SUM(down) FROM td_day WHERE {odd} GROUP BY day, hash ON CONFLICT(day, hash, dim, key) DO UPDATE "
                    "SET up = up + excluded.up, down = down + excluded.down")
        con.execute(f"INSERT INTO cd_day(day, cc, dim, key, up, down, conns) SELECT day, cc, 'client', 'Unknown', "
                    f"SUM(up), SUM(down), SUM(conns) FROM cd_day WHERE {odd} GROUP BY day, cc ON CONFLICT(day, cc, dim, key) "
                    "DO UPDATE SET up = up + excluded.up, down = down + excluded.down, conns = conns + excluded.conns")
        for t in ("dim_hour", "td_day", "cd_day"):
            con.execute(f"DELETE FROM {t} WHERE {odd}")
        con.execute("DELETE FROM labels WHERE dim = 'client' AND (key LIKE 'Unknown [%' OR key = '?')")
        con.execute("INSERT OR REPLACE INTO labels VALUES('client', 'Unknown', 'Unknown', NULL)")
    if "tot_max" in {r[1] for r in con.execute("PRAGMA table_info(speed_hour)")}:
        # hours from before the combined speed was measured: upload + download was at least the bigger peak
        con.execute("UPDATE speed_hour SET "
                    "tot_max_at = CASE WHEN up_max > COALESCE(tot_max, 0) AND up_max >= dl_max THEN up_max_at "
                    "WHEN dl_max > COALESCE(tot_max, 0) THEN dl_max_at ELSE tot_max_at END, "
                    "tot_max = MAX(COALESCE(tot_max, 0), up_max, dl_max) "
                    "WHERE COALESCE(tot_max, 0) < MAX(up_max, dl_max)")
    if meta_get(con, "samples_are_seconds") is None:
        con.execute("UPDATE speed_hour SET samples = samples * 30, up_sum = up_sum * 30, dl_sum = dl_sum * 30, "
                    "limited = limited * 30, at_limit = at_limit * 30")
        con.execute("UPDATE peers_hour SET samples = samples * 30, peers_sum = peers_sum * 30")
        meta_set(con, "samples_are_seconds", 1)
    if "tot_max" not in {r[1] for r in con.execute("PRAGMA table_info(speed_hour)")}:
        # fastest moment with upload and download together, and when the upload / download peaks happened
        for c in ("tot_max INTEGER DEFAULT 0", "up_max_at INTEGER", "dl_max_at INTEGER", "tot_max_at INTEGER"):
            con.execute(f"ALTER TABLE speed_hour ADD COLUMN {c}")
        meta_set(con, "fame_since", int(time.time()))
    if meta_get(con, "fast_since") is None:   # fast_day starts empty: say from when the fastest connections count
        meta_set(con, "fast_since", int(time.time()))
    con.commit()


def meta_get(con, key, default=None):
    r = con.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return r[0] if r else default


def meta_set(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (key, str(value)))
