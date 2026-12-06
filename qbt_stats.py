#!/usr/bin/env python3
"""qBittorrent statistics: records transfer history and serves a local dashboard.

Run:  python3 qbt_stats.py          then open http://localhost:8899
qBittorrent's Web UI must be enabled. Settings via environment variables:
  QBT_URL   (default http://localhost:8080)
  QBT_API_KEY   qBittorrent 5.2+ API key (Options → Web UI → API key), instead of a user name and password
  QBT_USER / QBT_PASS   only needed if the Web UI asks for a login and there's no API key
  QBT_STATS_DIR  data folder (default: ~/Library/Application Support/qbt-stats on macOS,
                 ~/.local/share/qbt-stats on Linux, %LOCALAPPDATA%\\qbt-stats on Windows)
  QBT_STATS_PORT (default 8899)   QBT_STATS_INTERVAL seconds (default 30)
  QBT_STATS_LAN=0      only answer this computer (default: devices on the home network may read)
  QBT_STATS_NOTIFY=0   turn off all notifications (Monday summary, low disk, problems)
  QBT_STATS_ALERTS=0   no notifications when qBittorrent is unreachable or firewalled for a while
  QBT_STATS_REMOTE_SETTINGS=1  devices on the home network may also change the settings and blocking
                       (default: only this computer)
  QBT_STATS_UPDATE_CHECK=0     don't look for a new qbt-stats version once a day (the settings' button still can)
  QBT_STATS_BETA=1             also offer beta versions (test versions of the next release)
  QBT_STATS_CAP_GB=2000        a monthly data cap in GB (1 GB = 10^9 bytes, as providers count): a card and alerts
  QBT_STATS_CAP_COUNT=both     what the cap counts: up, down or both     QBT_STATS_CAP_DAY=1  the day its month starts
All of these can also be kept in settings.json in the data folder; environment variables win.
Mostly for Docker:
  QBT_STATS_PUBLIC_PORT  the port browsers use, if it differs from QBT_STATS_PORT (port mapping)
  QBT_STATS_HOSTNAME     this machine's name, so http://<name>.local works (a container can't see it)
  QBT_STATS_HOSTS        more names other devices may use to open the page, comma-separated (e.g. a reverse proxy's).
                         The computer's own name already works bare and with .local, .lan, .home, .home.arpa,
                         .internal and .localdomain
  QBT_STATS_ACT_FROM     comma-separated IPs or networks that may also pause, limit and remove torrents
                         (default: only this computer itself)
  QBT_STATS_DISK_PATH    folder to measure free space for (default: qBittorrent's download folder)

ISP data: iptoasn.com (ip2asn-combined), VPN/datacenter ranges: github.com/X4BNet/lists_vpn.
Both are downloaded into the data folder and refreshed weekly; peer IPs never leave this computer.
Map: Natural Earth 1:50m countries (public domain), pre-converted into world.json.
"""
__version__ = "0.6.0-beta.1"   # keep .claude-plugin/plugin.json and CHANGELOG.md in step
INST_STATE = {}   # instance id -> {"error": the collector's last problem talking to qBittorrent}, shown on the page

import ast
import base64
import bisect
import datetime
import gzip
import hashlib
import http.cookiejar
import io
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

IS_MAC, IS_WIN = sys.platform == "darwin", os.name == "nt"


def default_data_dir():
    if IS_MAC:
        return Path.home() / "Library/Application Support/qbt-stats"
    if IS_WIN:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "qbt-stats"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "qbt-stats"


DATA_DIR = Path(os.environ.get("QBT_STATS_DIR", default_data_dir()))


ENV_FIXED = {k for k in os.environ if k.startswith("QBT_")}   # set outside settings.json: these win


def load_settings():
    """settings.json in the data folder (written by install.py, readable only by you) fills in any setting
    that isn't set as an environment variable."""
    try:
        for k, v in json.loads((DATA_DIR / "settings.json").read_text()).items():
            if k.startswith("QBT_") and v is not None:
                os.environ.setdefault(k, str(v))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        print("settings.json ignored:", e, file=sys.stderr)


load_settings()
QBT_URL = os.environ.get("QBT_URL", "http://localhost:8080").rstrip("/")
DB_PATH = DATA_DIR / "stats.db"
PORT = int(os.environ.get("QBT_STATS_PORT", "8899"))
INTERVAL = int(os.environ.get("QBT_STATS_INTERVAL", "30"))
SPEED_EVERY = float(os.environ.get("QBT_STATS_SPEED_EVERY", "1.5"))   # one tiny request
SPEED_MIN_DAYS = 35     # per-minute speed history; older speed comes from the hourly table
BACKOFF = (5, 10, 30, 60)   # extra seconds between speed checks after 1, 2, 3, 4+ failures in a row
RAW_KEEP = 3600         # every 1.5-second speed sample is kept this long (~2,400 rows, ~100 KB)
PEERS_EVERY = float(os.environ.get("QBT_STATS_PEERS_EVERY", "10"))    # only changes since the last call
NOTIFY = os.environ.get("QBT_STATS_NOTIFY", "1") != "0"
ALERTS = os.environ.get("QBT_STATS_ALERTS", "1") != "0"     # notify when qBittorrent is unreachable or firewalled
LAN = os.environ.get("QBT_STATS_LAN", "1") != "0"
UPDATE_CHECK = os.environ.get("QBT_STATS_UPDATE_CHECK", "1") != "0"   # once a day: is there a newer release?
BETA = os.environ.get("QBT_STATS_BETA", "0") == "1"   # also offer pre-releases (0.6.0-beta.1 …)


def _env_num(k, default, cast=float):
    try:
        return cast(os.environ.get(k) or default)
    except ValueError:
        return cast(default)


CAP_GB = max(0.0, _env_num("QBT_STATS_CAP_GB", 0))                    # monthly data cap; 0 = none
CAP_COUNT = os.environ.get("QBT_STATS_CAP_COUNT", "both") if os.environ.get("QBT_STATS_CAP_COUNT") in ("up", "down", "both") else "both"
CAP_DAY = min(28, max(1, _env_num("QBT_STATS_CAP_DAY", 1, int)))      # the day of the month it starts again
REMOTE_SETTINGS = LAN and os.environ.get("QBT_STATS_REMOTE_SETTINGS", "0") == "1"
PUBLIC_PORT = int(os.environ.get("QBT_STATS_PUBLIC_PORT") or PORT)
ACT_FROM = [ipaddress.ip_network(n.strip(), strict=False)
            for n in os.environ.get("QBT_STATS_ACT_FROM", "").split(",") if n.strip()]
DISK_PATH = os.environ.get("QBT_STATS_DISK_PATH")
HERE = Path(__file__).parent
TRACKER_EVERY = 15 * 60
DISK_EVERY = 10 * 60

ASN_URL = "https://iptoasn.com/data/ip2asn-combined.tsv.gz"
VPN_URL = "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/vpn/ipv4.txt"
DC_URL = "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/datacenter/ipv4.txt"
REFRESH_EVERY = 7 * 86400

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
    if path is None and getattr(VIEW, "sel", None) is not None:
        return view_db(VIEW.sel)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path or DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    return con


# ---------------------------------------------------------------- the combined view ("All")
# The page shows one instance (its file, as it is) or All: then an in-memory connection attaches every instance's
# file read-only and puts views with the real table names in front of them, so every query runs unchanged.
# Counters are simply put together; tables with one row per time slot are combined per slot: speeds and peers
# add up (each instance's average for that slot), and so do the peaks (an estimate: they needn't have been at
# the same moment). Removed instances keep counting.
VIEW = threading.local()   # .sel: "all" or an instance id, for the request this thread is answering

_SUM_SLOTS = {
    "speed_hour": ("hour", "samples", ["up_sum", "dl_sum"], ["up_max", "dl_max", "tot_max", "up_limit"],
                   ["limited", "at_limit", "up_max_at", "dl_max_at", "tot_max_at"]),
    "speed_min": ("minute", "secs", ["up_sum", "dl_sum"], ["up_max", "dl_max"], []),
    "peers_hour": ("hour", "samples", ["peers_sum"], ["peers_max"], ["peers_max_at"]),
}


def view_files():
    """(id, file) of every instance with statistics, recording or removed; instance 1 always."""
    return [(i["id"], DATA_DIR / i["db"]) for i in instances() if i["id"] == 1 or (DATA_DIR / i["db"]).exists()]


def resolve_view(sel):
    """The page's choice ("all", "1", "2" …, or nothing) -> "all" or an instance id. Nothing means All when there
    are several, so other programs reading the API (/metrics, exports) get everything."""
    ids = [iid for iid, _ in view_files()]
    if sel in (None, "", "all"):
        return "all" if len(ids) > 1 else 1
    try:
        iid = int(sel)
    except ValueError:
        raise ValueError("unknown instance") from None
    if iid not in ids:
        raise ValueError("There's no such qBittorrent instance.")
    return iid


def view_db(sel):
    if sel != "all":
        con = sqlite3.connect(DATA_DIR / instance(sel)["db"], timeout=30)
        con.row_factory = sqlite3.Row
        return con
    con = sqlite3.connect("file::memory:", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    files = view_files()[:MAX_INSTANCES]
    cols = {}   # table -> {instance id: its columns}
    for iid, path in files:
        con.execute(f"ATTACH DATABASE ? AS i{iid}", (f"file:{urllib.parse.quote(str(path))}?mode=ro",))
        for (t,) in con.execute(f"SELECT name FROM i{iid}.sqlite_master WHERE type = 'table'"):
            cols.setdefault(t, {})[iid] = [r[1] for r in con.execute(f"PRAGMA i{iid}.table_info({t})")]
    for t, per in cols.items():
        want = cols[t].get(1) or next(iter(per.values()))
        union = " UNION ALL ".join(
            f"SELECT {iid} AS inst, " + ", ".join(c if c in have else f"NULL AS {c}" for c in want) + f" FROM i{iid}.{t}"
            for iid, have in per.items())
        u = f"({union})"
        c = ", ".join(want)
        if t in _SUM_SLOTS:
            key, secs, avg, add, mx = _SUM_SLOTS[t]
            parts = {key: key, secs: f"MAX({secs})"}
            parts.update({a: f"SUM({a} * 1.0 / NULLIF({secs}, 0)) * MAX({secs})" for a in avg})
            parts.update({a: f"SUM({a})" for a in add})
            parts.update({a: f"MAX({a})" for a in mx})
            sel_ = ", ".join(f"{parts.get(x, 'MAX(' + x + ')')} AS {x}" for x in want)
            sql = f"SELECT {sel_} FROM {u} GROUP BY {key}"
        elif t == "uptime_hour":   # instance-hours: each instance's time counts
            sql = ("SELECT hour, " + ", ".join(f"SUM({x}) AS {x}" for x in want if x != "hour") + f" FROM {u} GROUP BY hour")
        elif t == "disk_hour":
            sql = f"SELECT hour, SUM(free) AS free, SUM(total) AS total, group_concat(path, ' + ') AS path FROM {u} GROUP BY hour"
        elif t == "tracker_now":
            sql = ("SELECT host, SUM(torrents) AS torrents, SUM(working) AS working, SUM(failing) AS failing, "
                   f"MAX(msg) AS msg, SUM(seeds) AS seeds, SUM(leeches) AS leeches, MAX(ts) AS ts FROM {u} GROUP BY host")
        elif t == "labels":
            sql = f"SELECT dim, key, MAX(name) AS name, MAX(extra) AS extra FROM {u} GROUP BY dim, key"
        elif t == "blocked_ip_day":
            sql = f"SELECT DISTINCT {c} FROM {u}"
        elif t == "torrents":   # one row per torrent: the instance that saw it last (a torrent in two: the newer)
            sel_ = ", ".join("MAX(last_seen) AS last_seen" if x == "last_seen" else x for x in want)
            sql = f"SELECT {sel_}, inst FROM {u} GROUP BY hash"
        elif t == "meta":   # when recording began: the earliest; the newest success; anything else: instance 1's
            sql = (f"SELECT key, CASE WHEN key LIKE '%since' THEN CAST(MIN(CAST(value AS INTEGER)) AS TEXT) "
                   f"WHEN key = 'last_ok' THEN CAST(MAX(CAST(value AS INTEGER)) AS TEXT) "
                   f"ELSE (SELECT value FROM {u} m2 WHERE m2.key = m.key ORDER BY inst LIMIT 1) END AS value "
                   f"FROM {u} m GROUP BY key")
        else:   # counters per time and key: the queries add them up
            sql = f"SELECT {c}, inst FROM {u}"
        con.execute(f"CREATE TEMP VIEW {t} AS {sql}")
    return con


def view_ids():
    """The instances the current request shows."""
    sel = getattr(VIEW, "sel", None)
    if sel is None:
        return [1]
    return [iid for iid, _ in view_files()] if sel == "all" else [sel]


def view_error():
    """The collectors' problems for the instances shown: one text, the instance named when there are several."""
    ids = [i for i in view_ids() if i in RUNNING]
    errs = [(i, INST_STATE.get(i, {}).get("error")) for i in ids]
    errs = [(i, e) for i, e in errs if e]
    if not errs:
        return None
    if len(ids) == 1:
        return errs[0][1]
    return " · ".join(f"{instance(i)['name']}: {e}" for i, e in errs)


def view_samplers():
    return [RUNNING[i][1] for i in view_ids() if i in RUNNING]


def client(iid):
    """The qBittorrent client of a recording instance (None for a removed one)."""
    r = RUNNING.get(iid)
    return r[1].qbt if r else None


def torrent_client(h):
    """The client of the instance that has this torrent: in All, the one that saw it last."""
    ids = view_ids()
    if len(ids) > 1:
        for iid in ids:
            p = DATA_DIR / instance(iid)["db"]
            try:
                con = sqlite3.connect(f"file:{urllib.parse.quote(str(p))}?mode=ro", uri=True, timeout=30)
                found = con.execute("SELECT 1 FROM torrents WHERE hash = ?", (h,)).fetchone()
                con.close()
            except sqlite3.Error:
                found = None
            if found:
                return client(iid)
        return None
    return client(ids[0])


def combine_raw(lists, slot=3):
    """Speed samples of several instances -> one series: each instance's average per `slot` seconds, added up. The
    samples (1.5 s apart) aren't taken at the same moments and slip when a computer is busy, so a slot can miss an
    instance: it then counts with its value from the slot before (at most 6 s back), instead of as 0."""
    if len(lists) == 1:
        return lists[0]
    slots = {}
    for k, raw in enumerate(lists):
        for t, u, d in raw:
            a = slots.setdefault(t - t % slot, {}).setdefault(k, [0, 0, 0])
            a[0] += 1; a[1] += u; a[2] += d
    out, last = [], {}   # instance -> (slot, up, down)
    for b, per in sorted(slots.items()):
        for k, a in per.items():
            last[k] = (b, a[1] / a[0], a[2] / a[0])
        now = [v for v in last.values() if b - v[0] <= max(6, slot)]
        out.append((b, sum(v[1] for v in now), sum(v[2] for v in now)))
    return out


def combine_minutes(dicts):
    """Pending per-minute speed of several instances, combined like the speed_min view."""
    if len(dicts) == 1:
        return dicts[0]
    out = {}
    for d in dicts:
        for m, (secs, us, ds, um, dm) in d.items():
            a = out.setdefault(m, [0, 0.0, 0.0, 0, 0])
            a[0] = max(a[0], secs)
            a[1] += us / secs if secs else 0
            a[2] += ds / secs if secs else 0
            a[3] += um
            a[4] += dm
    return {m: [a[0], a[1] * a[0], a[2] * a[0], a[3], a[4]] for m, a in out.items()}


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, file=sys.stderr, flush=True)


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


def notify(title, text):
    if not NOTIFY:
        return
    try:
        if IS_MAC:
            q = lambda s: '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'
            cmd = ["osascript", "-e", f"display notification {q(text)} with title {q(title)}"]
        elif IS_WIN:
            # a Windows toast; title and text arrive as environment variables, never as code
            ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                  "ContentType=WindowsRuntime] > $null;"
                  "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
                  "$t = $x.GetElementsByTagName('text');"
                  "$t.Item(0).AppendChild($x.CreateTextNode($env:QBT_T)) > $null;"
                  "$t.Item(1).AppendChild($x.CreateTextNode($env:QBT_B)) > $null;"
                  "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
                  "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)"
                  ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=30,
                           capture_output=True, env={**os.environ, "QBT_T": str(title), "QBT_B": str(text)},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        else:
            cmd = ["notify-send", "--app-name=qBittorrent stats", str(title), str(text)]
        subprocess.run(cmd, timeout=15, capture_output=True)
    except Exception as e:
        log("notification failed:", e)


# ---------------------------------------------------------------- IP -> ISP / VPN / country
VPN_WORDS = re.compile(r"\bvpn\b|proton|mullvad|nordvpn|packethub|surfshark|expressvpn|private internet access|"
                       r"\bivpn\b|windscribe|airvpn|cyberghost|torguard|hide\.me", re.I)
DC_WORDS = re.compile(r"hosting|datacenter|data center|data-center|\bserver|cloud|\bcolo|\bvps\b|m247|leaseweb|"
                      r"\bovh|hetzner|datacamp|cdn77|digitalocean|linode|akamai|vultr|choopa|contabo|amazon|"
                      r"microsoft|oracle|scaleway|online s\.a\.s|feral|seedhost|whatbox|ultra\.cc|psychz|"
                      r"servers\.com|serverion|worldstream|clouvider|frantech|buyvm", re.I)
KIND_NAMES = {"vpn": "Known VPN provider", "dc": "Datacenter / server", "home": "Home or mobile ISP",
              "?": "Unknown"}


def _key16(ip):
    a = ipaddress.ip_address(ip)
    if a.version == 4:
        a = ipaddress.IPv6Address("::ffff:" + str(a))
    return a.packed


def _ranges(path):
    """CIDR list file -> sorted, merged (starts, ends) of IPv4 ints."""
    rs = []
    for line in open(path, encoding="utf-8", errors="ignore"):
        line = line.split("#")[0].strip()
        if not line:
            continue
        try:
            n = ipaddress.ip_network(line, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            rs.append((int(n[0]), int(n[-1])))
    rs.sort()
    starts, ends = [], []
    for a, b in rs:
        if ends and a <= ends[-1] + 1:
            ends[-1] = max(ends[-1], b)
        else:
            starts.append(a)
            ends.append(b)
    return starts, ends


class IPInfo:
    def __init__(self):
        self.asn_db = DATA_DIR / "asn.db"
        self.con = None
        self.vpn = self.dc = ([], [])
        self.cache = {}
        self.next_check = 0
        self.lock = threading.Lock()   # shared by every instance's collector and the page

    def _download(self, url, dest):
        tmp = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": "qbt-stats"})
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 16):
                f.write(chunk)
        return tmp

    def _build_asn(self):
        gz = self._download(ASN_URL, DATA_DIR / "ip2asn.tsv.gz")
        new = DATA_DIR / "asn.db.new"
        new.unlink(missing_ok=True)
        c = sqlite3.connect(new)
        c.execute("CREATE TABLE ranges(start BLOB PRIMARY KEY, end BLOB, asn INTEGER) WITHOUT ROWID")
        c.execute("CREATE TABLE names(asn INTEGER PRIMARY KEY, name TEXT, cc TEXT)")
        names, rows = {}, []
        with gzip.open(gz, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) < 5 or p[2] == "0":
                    continue
                try:
                    rows.append((_key16(p[0]), _key16(p[1]), int(p[2])))
                except ValueError:
                    continue
                names[int(p[2])] = (p[4], p[3].lower() if len(p[3]) == 2 else "??")
                if len(rows) >= 50000:
                    c.executemany("INSERT OR REPLACE INTO ranges VALUES(?,?,?)", rows)
                    rows = []
        c.executemany("INSERT OR REPLACE INTO ranges VALUES(?,?,?)", rows)
        c.executemany("INSERT INTO names VALUES(?,?,?)", [(a, n, cc) for a, (n, cc) in names.items()])
        c.commit()
        c.close()
        gz.unlink()
        if self.con:
            self.con.close()
            self.con = None
        os.replace(new, self.asn_db)

    def _asn_outdated(self):
        if not self.asn_db.exists() or time.time() - self.asn_db.stat().st_mtime > REFRESH_EVERY:
            return True
        c = sqlite3.connect(self.asn_db)
        cols = {r[1] for r in c.execute("PRAGMA table_info(names)")}
        c.close()
        return "cc" not in cols  # built by an older version

    def refresh(self):
        """Download missing or week-old lists. Runs inside the collector loop."""
        if time.time() < self.next_check:
            return
        self.next_check = time.time() + 6 * 3600
        stale = lambda p: not p.exists() or time.time() - p.stat().st_mtime > REFRESH_EVERY
        try:
            if self._asn_outdated():
                log("downloading ISP database from iptoasn.com ...")
                self._build_asn()
                log("ISP database ready")
            for url, name in ((VPN_URL, "vpn-ipv4.txt"), (DC_URL, "datacenter-ipv4.txt")):
                dest = DATA_DIR / name
                if stale(dest):
                    os.replace(self._download(url, dest), dest)
        except Exception as e:
            log("could not update ISP/VPN lists:", e)
        try:
            v, d = DATA_DIR / "vpn-ipv4.txt", DATA_DIR / "datacenter-ipv4.txt"
            self.vpn = _ranges(v) if v.exists() else ([], [])
            self.dc = _ranges(d) if d.exists() else ([], [])
        except Exception as e:
            log("could not read VPN lists:", e)
        self.cache.clear()

    @staticmethod
    def _in(ranges, n):
        starts, ends = ranges
        i = bisect.bisect_right(starts, n) - 1
        return i >= 0 and n <= ends[i]

    def lookup(self, ip):
        """-> (asn key, ISP name, kind, country code of the network)"""
        if ip in self.cache:
            return self.cache[ip]
        asn, name, cc = "?", "Unknown", "??"
        try:
            with self.lock:
                if self.con is None and self.asn_db.exists():
                    self.con = sqlite3.connect(self.asn_db, check_same_thread=False)
                if self.con:
                    k = _key16(ip)
                    r = self.con.execute("SELECT end, asn FROM ranges WHERE start <= ? ORDER BY start DESC LIMIT 1",
                                         (k,)).fetchone()
                    if r and k <= r[0]:
                        asn = str(r[1])
                        raw, cc = self.con.execute("SELECT name, cc FROM names WHERE asn = ?", (r[1],)).fetchone()
                        name = raw.split(" - ", 1)[1] if " - " in raw else raw
        except (ValueError, sqlite3.Error, TypeError):
            pass
        try:
            a = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            a = None
        n = int(a) if a and a.version == 4 else None
        if n is not None and self._in(self.vpn, n):
            kind = "vpn"
        elif n is not None and self._in(self.dc, n):
            kind = "dc"
        elif VPN_WORDS.search(name):
            kind = "vpn"
        elif DC_WORDS.search(name):
            kind = "dc"
        else:
            kind = "home" if asn != "?" else "?"
        if len(self.cache) > 50000:
            self.cache.clear()
        self.cache[ip] = (asn, name, kind, cc or "??")
        return self.cache[ip]


# ---------------------------------------------------------------- peer properties
def peer_source(flags):
    f = set((flags or "").split())
    if "L" in f:
        return "lsd"
    if "H" in f:
        return "dht"
    if "X" in f:
        return "pex"
    if "I" in f:
        return "incoming"
    return "tracker"


SOURCE_NAMES = {"tracker": "Tracker", "dht": "DHT", "pex": "PEX (from other peers)",
                "lsd": "Local network (LSD)", "incoming": "Incoming (they connected to you)"}

# peer-ID prefix -> client family
ID_FAMILY = {"qB": "qBittorrent", "TR": "Transmission", "DE": "Deluge", "UT": "μTorrent", "UW": "μTorrent",
             "UM": "μTorrent", "BT": "BitTorrent", "AZ": "Vuze", "BI": "BiglyBT", "LT": "libtorrent",
             "lt": "rTorrent", "BC": "BitComet", "TX": "Tixati", "KT": "KTorrent", "PI": "PicoTorrent",
             "FD": "Free Download Manager", "WW": "WebTorrent", "FL": "Folx", "XL": "Xunlei",
             "SD": "Xunlei (Thunder)", "XF": "Xfplay", "QD": "QQDownload", "BN": "Baidu Netdisk"}
LEECH_IDS = {"XL", "SD", "XF", "QD", "BN"}
LEECH_WORDS = re.compile(r"xunlei|thunder|xfplay|qqdownload|baidu|dandanplay|offline download", re.I)
NAME_ALIASES = {"azureus": "Vuze", "vuze": "Vuze", "µtorrent": "μTorrent", "utorrent": "μTorrent",
                "μtorrent": "μTorrent"}
# families whose name and peer-ID should agree (libtorrent-based names are excluded: many clients report it)
CHECKED = {"qbittorrent", "transmission", "deluge", "μtorrent", "bittorrent", "vuze", "biglybt"}


def peer_client(name, peer_id):
    """-> (dim key, flag) where flag is None, 'leech' or 'spoofed'."""
    name = (name or "").strip()
    fam = re.sub(r"[\s/]*v?\d[\w.\-]*$", "", name).strip() or ""
    fam = re.sub(r"\s*\(.*\)$", "", fam) or fam
    fam = NAME_ALIASES.get(fam.lower(), fam)
    pid = (peer_id or "")
    idf = ID_FAMILY.get(pid[1:3]) if pid.startswith("-") and len(pid) >= 3 else None
    if not fam or fam.lower().startswith("unknown"):
        # qBittorrent writes "Unknown [<raw peer ID>]" when it can't read the ID: one group, not one per peer
        fam = idf or "Unknown"
    if (pid[1:3] in LEECH_IDS) or LEECH_WORDS.search(name):
        return (idf if idf and pid[1:3] in LEECH_IDS else fam), "leech"
    if idf and fam.lower() in CHECKED and idf.lower() in CHECKED and fam.lower() != idf.lower():
        return f"{fam} (fake – really {idf})", "spoofed"
    return fam, None


# a personal key in a tracker's address (/announce/<key>, /<key>/announce, ?passkey=...): the sign of a tracker
# that knows who you are. Only *whether* there is one is kept, never the key.
TRACKER_KEY = re.compile(r"(?:passkey|authkey|torrent_pass|apikey)=|(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{16,}", re.I)


def tracker_has_key(url):
    if not url:
        return False
    u = urllib.parse.urlparse(url)
    return bool(TRACKER_KEY.search(u.path + "?" + u.query))


# qBittorrent's states of a torrent that is complete (seeding, or stopped / queued after it finished)
SEEDING_STATES = {"uploading", "stalledUP", "pausedUP", "stoppedUP", "queuedUP", "forcedUP", "checkingUP"}


def tracker_host(url):
    if not url:
        return "(no working tracker)"
    return urllib.parse.urlparse(url).hostname or url


# ---------------------------------------------------------------- collector
class QBT:
    """qBittorrent Web API client for one instance. Signs in with an API key (qBittorrent 5.2+, sent with every
    request), with a user name and password (a session cookie, renewed when it expires), or not at all when the
    Web UI lets this computer in without a login. Seedboxes: the address may include a path
    (https://box.example.com/qbittorrent), a login in front of the Web UI (HTTP basic auth) is sent along, and a
    self-signed certificate is accepted only when the instance says so.

    A rejected password isn't tried again: qBittorrent bans an address after a few failed logins, so the client
    stops and says so until the login is changed."""

    def __init__(self, conn=None):
        c = conn or env_conn()
        self.url = c["url"].rstrip("/")
        self.key, self.user, self.password = c.get("key") or "", c.get("user") or "", c.get("pass") or ""
        handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())]
        if c.get("insecure"):
            import ssl
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.opener = urllib.request.build_opener(*handlers)
        self.opener.addheaders = [("User-Agent", f"qbt-stats/{__version__}")]
        if self.key:
            self.opener.addheaders.append(("Authorization", f"Bearer {self.key}"))
        elif c.get("basic_user"):
            tok = base64.b64encode(f"{c['basic_user']}:{c.get('basic_pass') or ''}".encode()).decode()
            self.opener.addheaders.append(("Authorization", f"Basic {tok}"))
        self.can_login = bool(self.user) and not self.key
        self.login_refused = None   # why the last login failed; no more tries until the login changes
        self.banned = False

    def login(self):
        if self.login_refused:
            raise PermissionError(self.login_refused)
        data = urllib.parse.urlencode({"username": self.user, "password": self.password}).encode()
        req = urllib.request.Request(self.url + "/api/v2/auth/login", data=data, headers={"Referer": self.url})
        try:
            r = self.opener.open(req, timeout=15)
            ok = r.status == 204 or r.read().strip() == b"Ok."
        except urllib.error.HTTPError as e:
            if e.code != 403:
                raise
            ok, self.banned = False, True   # 403 here: qBittorrent has banned this address for a while
        if not ok:
            self.login_refused = (
                "qBittorrent has blocked this computer for a while after failed logins; check the login in the "
                "settings, and try again later" if self.banned else
                "qBittorrent rejected the user name or password. qbt-stats stopped trying, so qBittorrent doesn't "
                "ban this computer; check the login in the settings")
            raise PermissionError(self.login_refused)

    def _open(self, req, timeout):
        try:
            try:
                return self.opener.open(req, timeout=timeout).read()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403) and self.can_login:   # not signed in yet, or the session expired
                    self.login()
                    return self.opener.open(req, timeout=timeout).read()
                raise
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise PermissionError(self.login_hint()) from e
            raise

    def login_hint(self):
        if self.login_refused:
            return self.login_refused
        if self.key:
            return "qBittorrent rejected the API key; check it, or make a new one under Options → Web UI"
        if self.can_login:
            return "qBittorrent rejected the user name or password"
        return ("qBittorrent asks for a login: tick 'Bypass authentication for clients on localhost' "
                "under Options → Web UI, or give qbt-stats an API key")

    def post(self, path, **data):
        return self._open(urllib.request.Request(self.url + "/api/v2/" + path,
                                                 data=urllib.parse.urlencode(data).encode()), 60)

    def get(self, path, **params):
        url = self.url + "/api/v2/" + path + ("?" + urllib.parse.urlencode(params) if params else "")
        return json.loads(self._open(url, 30))


def qbt_is_local(url):
    """Is this qBittorrent on this computer (so its download folder's disk can be checked here)?"""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("localhost", f"{HOST_NAME}.local", HOST_NAME):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def env_conn():
    """Instance 1's connection, from the settings (settings.json or environment variables)."""
    g = os.environ.get
    return {"url": QBT_URL, "key": g("QBT_API_KEY", "").strip(), "user": g("QBT_USER", ""), "pass": g("QBT_PASS", ""),
            "basic_user": g("QBT_BASIC_USER", ""), "basic_pass": g("QBT_BASIC_PASS", ""),
            "insecure": g("QBT_INSECURE", "0") == "1"}


def _country_names():
    try:
        # some codes have several shapes (Australia and its islands): the biggest one names the country
        out, size = {}, {}
        for c in json.loads((HERE / "world.json").read_text())["countries"]:
            if len(c.get("d", "")) > size.get(c["cc"], -1):
                out[c["cc"]], size[c["cc"]] = c["name"], len(c.get("d", ""))
        return out
    except (OSError, ValueError, KeyError):
        return {}


COUNTRY_NAMES = _country_names()


class Sampler:
    """Light checks between the 30-second collections: the speed every 1.5 s (a 300-byte request) and the number of
    connected peers every 10 s (qBittorrent then sends only what changed). Each value is weighted by the seconds it
    stands for, so averages stay right. The collector writes the results to the database every 30 seconds."""

    def __init__(self, inst=None, stop=None):
        self.inst = inst or instance(1)
        self.qbt = QBT(self.inst["conn"])   # the collector uses the same client: one session, one login
        self.stop = stop or threading.Event()
        self.lock = threading.Lock()
        self.speed, self.peers = {}, {}   # hour -> running totals
        self.minutes = {}                 # minute -> running totals (not yet written to the database)
        self.recent = []                  # (time, up, down) of the last hour; kept after they're written, so a
        self.written = 0                  # reader never misses those still being saved; `written`: the newest saved
        self.last = None                  # the newest (time, up, down, upload limit), for /metrics
        self.connected = 0                # connected peers at the last check
        self.rid, self.tor = 0, {}        # sync/maindata state: hash -> [connected seeds, connected leechers]
        self.next_peers = 0
        self.fails = 0                    # checks failed in a row: wait longer between them (BACKOFF)

    @staticmethod
    def peak(a, key, v, now):
        if v > a[key]:
            a[key], a[key + "_at"] = v, now

    def sample_speed(self, now):
        info = self.qbt.get("transfer/info")
        up, dl, lim = info.get("up_info_speed", 0), info.get("dl_info_speed", 0), info.get("up_rate_limit", 0)
        w = SPEED_EVERY
        with self.lock:
            a = self.speed.setdefault(now - now % 3600, {"secs": 0, "up_sum": 0, "dl_sum": 0, "limited": 0, "at_limit": 0,
                                                         "up_max": -1, "dl_max": -1, "tot_max": -1, "up_limit": 0})
            a["secs"] += w
            a["up_sum"] += up * w
            a["dl_sum"] += dl * w
            a["limited"] += w if lim else 0
            a["at_limit"] += w if lim and up >= 0.9 * lim else 0
            a["up_limit"] = lim
            self.peak(a, "up_max", up, now)
            self.peak(a, "dl_max", dl, now)
            self.peak(a, "tot_max", up + dl, now)
            m = self.minutes.setdefault(now - now % 60, [0, 0, 0, 0, 0])
            m[0] += w
            m[1] += up * w
            m[2] += dl * w
            m[3] = max(m[3], up)
            m[4] = max(m[4], dl)
            self.recent.append((now, up, dl))
            self.last = (now, up, dl, lim)
            del self.recent[:-int(RAW_KEEP / SPEED_EVERY)]   # the database is out of reach: don't grow forever

    def pending_minutes(self):
        with self.lock:
            return {k: list(v) for k, v in self.minutes.items()}

    def sample_peers(self, now):
        d = self.qbt.get("sync/maindata", rid=self.rid)
        self.rid = d.get("rid", 0)
        if d.get("full_update"):
            self.tor = {}
        for h, t in (d.get("torrents") or {}).items():
            cur = self.tor.setdefault(h, [0, 0])
            cur[0] = t.get("num_seeds", cur[0])
            cur[1] = t.get("num_leechs", cur[1])
        for h in d.get("torrents_removed") or []:
            self.tor.pop(h, None)
        n = sum(max(0, a) + max(0, b) for a, b in self.tor.values())
        self.connected = n
        with self.lock:
            a = self.peers.setdefault(now - now % 3600, {"secs": 0, "sum": 0, "peers_max": -1})
            a["secs"] += PEERS_EVERY
            a["sum"] += n * PEERS_EVERY
            self.peak(a, "peers_max", n, now)

    def flush(self, con):
        with self.lock:
            speed, self.speed = self.speed, {}
            peers, self.peers = self.peers, {}
            minutes, self.minutes = self.minutes, {}
            raw = [x for x in self.recent if x[0] > self.written - 60]   # again the last minute: harmless, and
            self.written = raw[-1][0] if raw else self.written            # covers a save that didn't go through
        con.executemany("INSERT OR REPLACE INTO speed_raw VALUES(?,?,?)", raw)
        con.execute("DELETE FROM speed_raw WHERE t < ?", (int(time.time()) - RAW_KEEP,))
        con.executemany(
            "INSERT INTO speed_min VALUES(?,?,?,?,?,?) ON CONFLICT(minute) DO UPDATE SET secs=secs+excluded.secs, "
            "up_sum=up_sum+excluded.up_sum, dl_sum=dl_sum+excluded.dl_sum, up_max=MAX(up_max, excluded.up_max), "
            "dl_max=MAX(dl_max, excluded.dl_max)", [(k, *v) for k, v in minutes.items()])
        con.execute("DELETE FROM speed_min WHERE minute < ?", (int(time.time()) - SPEED_MIN_DAYS * 86400,))
        for hour, a in speed.items():
            con.execute(
                "INSERT INTO speed_hour(hour, samples, up_sum, up_max, dl_sum, dl_max, limited, at_limit, up_limit, "
                "tot_max, up_max_at, dl_max_at, tot_max_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(hour) DO UPDATE "
                "SET samples=samples+excluded.samples, up_sum=up_sum+excluded.up_sum, dl_sum=dl_sum+excluded.dl_sum, "
                "up_max_at=CASE WHEN excluded.up_max > up_max THEN excluded.up_max_at ELSE up_max_at END, "
                "up_max=MAX(up_max, excluded.up_max), "
                "dl_max_at=CASE WHEN excluded.dl_max > dl_max THEN excluded.dl_max_at ELSE dl_max_at END, "
                "dl_max=MAX(dl_max, excluded.dl_max), "
                "tot_max_at=CASE WHEN excluded.tot_max > COALESCE(tot_max, 0) THEN excluded.tot_max_at ELSE tot_max_at END, "
                "tot_max=MAX(COALESCE(tot_max, 0), excluded.tot_max), "
                "limited=limited+excluded.limited, at_limit=at_limit+excluded.at_limit, up_limit=excluded.up_limit",
                (hour, a["secs"], a["up_sum"], a["up_max"], a["dl_sum"], a["dl_max"], a["limited"], a["at_limit"],
                 a["up_limit"], a["tot_max"], a.get("up_max_at"), a.get("dl_max_at"), a.get("tot_max_at")))
        for hour, a in peers.items():
            con.execute(
                "INSERT INTO peers_hour VALUES(?,?,?,?,?) ON CONFLICT(hour) DO UPDATE SET samples=samples+excluded.samples, "
                "peers_sum=peers_sum+excluded.peers_sum, "
                "peers_max_at=CASE WHEN excluded.peers_max > peers_max THEN excluded.peers_max_at ELSE peers_max_at END, "
                "peers_max=MAX(peers_max, excluded.peers_max)",
                (hour, a["secs"], a["sum"], a["peers_max"], a.get("peers_max_at")))

    def run(self):
        while not self.stop.is_set():
            if PAUSED.is_set():   # an update hands over to the new version, which records from then on
                time.sleep(1)
                continue
            t0 = int(time.time() * 1000) / 1000
            try:
                self.sample_speed(int(t0))
                if t0 >= self.next_peers:
                    self.next_peers = t0 + PEERS_EVERY
                    self.sample_peers(int(t0))
                self.fails = 0
            except Exception:    # qBittorrent not running: the 30-second collection logs and records that
                self.rid = 0
                self.fails += 1  # ask less and less often while it stays away; back to normal once it answers
                self.stop.wait(BACKOFF[min(self.fails, len(BACKOFF)) - 1])
            self.stop.wait(max(0.05, SPEED_EVERY - (time.time() - t0)))


class Collector:
    """Records one qBittorrent instance into its own database file (instance 1: stats.db) every 30 seconds.
    Instance 1's collector also runs the shared jobs: the weekly summary, the update check, the data cap and ratio
    goals, and the IP filter."""

    def __init__(self, sampler=None, inst=None, ipinfo=None, stop=None):
        self.sampler = sampler
        self.inst = inst or instance(1)
        self.iid = self.inst["id"]
        self.path = DATA_DIR / self.inst["db"]
        self.qbt = sampler.qbt if sampler else QBT(self.inst["conn"])
        self.stop = stop or threading.Event()
        self.ipinfo = ipinfo or IPInfo()
        self.prev = {}        # hash -> (uploaded, downloaded, seeding_time, wasted)
        self.peers = {}       # hash -> {peer_key: (uploaded, downloaded)}
        self.last_tick = None
        self.session_up = None
        self.blk_id = -1
        self.next_trackers = 0
        self.next_disk = 0
        self.save_path = None
        self.torrent_hosts = {}  # hash -> tracker host (for the tracker poll)
        self.problem = None      # (kind, since): "down" = qBittorrent unreachable, "firewalled"
        self.alerted = None      # the problem we already sent a notification about
        self.state = INST_STATE.setdefault(self.iid, {"error": None})
        con = self.db()
        migrate(con)
        now = str(int(time.time()))
        for k in ("since", "uptime_since", "v3_since", "detail_since"):
            con.execute("INSERT OR IGNORE INTO meta VALUES(?, ?)", (k, now))
        for r in con.execute("SELECT hash, uploaded, downloaded, seeding_time, total_wasted FROM torrents"):
            self.prev[r["hash"]] = (r["uploaded"], r["downloaded"], r["seeding_time"], r["total_wasted"])
        con.commit()
        con.close()

    def db(self):
        return db(self.path)

    def title(self, text):
        """Notifications name the instance once there are several."""
        return f"{self.inst['name']}: {text}" if len(RUNNING) > 1 or self.iid > 1 else text

    # -- uptime ------------------------------------------------------------
    def credit_uptime(self, now, state):
        """Add the time since the last check to `state`. Long gaps mean the computer slept: not counted."""
        last, self.last_tick = self.last_tick, now
        if last is None:
            return
        secs = now - last
        if secs > INTERVAL * 3:
            secs = INTERVAL
        hour = now - now % 3600
        con = self.db()
        with con:
            con.execute(f"INSERT INTO uptime_hour(hour, {state}) VALUES(?, ?) "
                        f"ON CONFLICT(hour) DO UPDATE SET {state} = {state} + excluded.{state}", (hour, secs))
        con.close()

    # -- blocked connections (IP filter) ------------------------------------
    def collect_blocked(self, con):
        events = self.qbt.get("log/peers", last_known_id=self.blk_id)
        if not events:
            return
        last_ts = int(meta_get(con, "blocked_ts", 0))
        rows, ips = {}, set()
        for e in events:
            self.blk_id = max(self.blk_id, e.get("id", -1))
            ts = int(e.get("timestamp", 0))
            if ts > 1e11:   # some versions log milliseconds
                ts //= 1000
            if not e.get("blocked") or ts <= last_ts:
                continue
            cc = self.ipinfo.lookup(e.get("ip", ""))[3]
            k = (ts - ts % 3600, cc)
            rows[k] = rows.get(k, 0) + 1
            ips.add((ts - ts % 86400, e.get("ip", "")))
        new_ts = max([last_ts] + [int(e.get("timestamp", 0)) // (1000 if e.get("timestamp", 0) > 1e11 else 1)
                                  for e in events])
        con.executemany("INSERT INTO blocked_hour VALUES(?,?,?) ON CONFLICT(hour,cc) DO UPDATE SET n=n+excluded.n",
                        [(h, cc, n) for (h, cc), n in rows.items()])
        con.executemany("INSERT OR IGNORE INTO blocked_ip_day VALUES(?,?)", list(ips))
        meta_set(con, "blocked_ts", new_ts)

    # -- trackers ------------------------------------------------------------
    def collect_trackers(self, torrents, now):
        hour = now - now % 3600
        counts, latest = {}, {}
        for t in torrents:
            try:
                trs = self.qbt.get("torrents/trackers", hash=t["hash"])
            except Exception:
                continue
            for tr in trs:
                url = tr.get("url", "")
                if url.startswith("**"):
                    continue  # DHT / PeX / LSD pseudo-entries
                host = tracker_host(url)
                st = tr.get("status")
                c = counts.setdefault(host, [0, 0, 0])
                l = latest.setdefault(host, {"torrents": set(), "working": 0, "failing": 0, "msg": "", "seeds": 0,
                                             "leeches": 0})
                l["torrents"].add(t["hash"])
                if st == 2:
                    c[0] += 1
                    l["working"] += 1
                    l["seeds"] += max(0, tr.get("num_seeds", 0))
                    l["leeches"] += max(0, tr.get("num_leeches", 0))
                elif st == 4:
                    c[1] += 1
                    l["failing"] += 1
                    if tr.get("msg"):
                        l["msg"] = tr["msg"]
                else:
                    c[2] += 1
        con = self.db()
        with con:
            con.executemany(
                "INSERT INTO tracker_hour VALUES(?,?,?,?,?) ON CONFLICT(hour,host) DO UPDATE SET "
                "working=working+excluded.working, failing=failing+excluded.failing, other=other+excluded.other",
                [(hour, h, *c) for h, c in counts.items()])
            con.execute("DELETE FROM tracker_now")
            con.executemany("INSERT INTO tracker_now VALUES(?,?,?,?,?,?,?,?)",
                            [(h, len(l["torrents"]), l["working"], l["failing"], l["msg"], l["seeds"], l["leeches"], now)
                             for h, l in latest.items()])
        con.close()

    # -- disk ------------------------------------------------------------------
    def collect_disk(self, now):
        if not self.save_path:
            self.save_path = (DISK_PATH if self.iid == 1 else "") or self.qbt.get("app/preferences").get("save_path")
        if not (self.iid == 1 and DISK_PATH) and not qbt_is_local(self.qbt.url):
            # a seedbox, or qBittorrent in another container: its disk isn't here; qBittorrent says how much is free
            free = (self.qbt.get("sync/maindata", rid=0).get("server_state") or {}).get("free_space_on_disk")
            if free is None:
                return
            con = self.db()
            with con:
                con.execute("INSERT OR REPLACE INTO disk_hour VALUES(?,?,?,?)", (now - now % 3600, free, 0, self.save_path))
            con.close()
            return
        try:
            du = shutil.disk_usage(self.save_path)
        except OSError:
            self.save_path = None
            return
        free, total = du.free, du.total
        con = self.db()
        with con:
            con.execute("INSERT OR REPLACE INTO disk_hour VALUES(?,?,?,?)", (now - now % 3600, free, total,
                                                                             self.save_path))
            # low-disk warning, at most once a day
            days = disk_forecast(con)
            low = total and free / total < 0.05
            if (low or (days is not None and days < 14)) and now - int(meta_get(con, "disk_warned", 0)) > 86400:
                meta_set(con, "disk_warned", now)
                why = f"only {fmt_bytes(free)} free" + (f", full in about {days:.0f} days" if days else "")
                notify(self.title("qBittorrent: disk almost full"), f"{self.save_path}: {why}")
        con.close()

    # -- alerts ----------------------------------------------------------------
    ALERT_AFTER = {"down": 15 * 60, "offline": 15 * 60, "firewalled": 60 * 60}
    ALERT_TEXT = {
        "down": ("qBittorrent isn't reachable", "For {m} minutes now. Is qBittorrent running, with its Web UI on?"),
        "offline": ("qBittorrent has no connection", "For {m} minutes now: no peers can reach you, nothing uploads."),
        "firewalled": ("qBittorrent is firewalled", "For over an hour: other peers can't connect to you, so you "
                       "upload much less. Check port forwarding or your VPN's port."),
    }

    def watch_problem(self, kind):
        """Notify once when a problem lasts (see ALERT_AFTER), and once when it's over."""
        now = time.time()
        if kind is None:
            if self.alerted and ALERTS:
                notify(self.title("qBittorrent is fine again"), "The problem from earlier is gone.")
            self.problem = self.alerted = None
            return
        if not self.problem or self.problem[0] != kind:
            self.problem = (kind, now)
        since = now - self.problem[1]
        if self.alerted != kind and since >= self.ALERT_AFTER[kind]:
            self.alerted = kind
            if ALERTS:
                title, text = self.ALERT_TEXT[kind]
                notify(self.title(title), text.format(m=round(since / 60)))

    # -- main tick -------------------------------------------------------------
    def tick(self):
        now = int(time.time())
        hour, day = now - now % 3600, now - now % 86400
        try:
            info = self.qbt.get("transfer/info")
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            self.credit_uptime(now, "stopped")
            raise
        status = info.get("connection_status", "connected")
        self.credit_uptime(now, status if status in ("connected", "firewalled", "disconnected") else "connected")
        self.watch_problem("firewalled" if status == "firewalled" else "offline" if status == "disconnected" else None)
        # qBittorrent restarted? its log ids start again from 0
        if self.session_up is not None and info.get("up_info_data", 0) < self.session_up:
            self.blk_id = -1
        self.session_up = info.get("up_info_data", 0)

        torrents = self.qbt.get("torrents/info")

        t_rows, s_rows, dims, labels, td, cd = [], [], {}, {}, {}, {}
        fast = {}   # (dim, key) -> [fastest upload to one peer, fastest download from one peer]

        def add(dim, key, up=0, down=0, conns=0):
            a = dims.setdefault((dim, key), [0, 0, 0])
            a[0] += up
            a[1] += down
            a[2] += conns

        def add_detail(h, keys, up=0, down=0, conns=0):
            """Per-torrent and per-country breakdowns of one peer's share."""
            cc = keys[0][1]
            for dim, key in keys:
                if dim in TD_DIMS and (up or down):
                    a = td.setdefault((h, dim, key), [0, 0])
                    a[0] += up
                    a[1] += down
                if dim in CD_DIMS:
                    a = cd.setdefault((cc, dim, key), [0, 0, 0])
                    a[0] += up
                    a[1] += down
                    a[2] += conns

        live = set()
        for t in torrents:
            h = t["hash"]
            live.add(h)
            cur = (t["uploaded"], t["downloaded"], t["seeding_time"], t.get("total_wasted", 0))
            p = self.prev.get(h)
            du = dd = ds = dw = 0
            if p:
                du, dd, ds, dw = (max(0, c - o) if o is not None else 0 for c, o in zip(cur, p))
            self.prev[h] = cur
            if du or dd or dw:
                t_rows.append((hour, h, du, dd, dw))
            if du or dd:
                host = tracker_host(t.get("tracker"))
                add("tracker", host, du, dd)
                labels[("tracker", host)] = (host, None)
            if ds:
                s_rows.append((day, h, ds))

            if not (t["upspeed"] or t["dlspeed"] or du or dd):
                self.peers.pop(h, None)
                continue
            try:
                peers = self.qbt.get("sync/torrentPeers", hash=h).get("peers", {})
            except Exception:
                continue
            first = h not in self.peers
            old = self.peers.get(h, {})
            new, plist = {}, []
            for key, pr in peers.items():
                cu, cdn = pr.get("uploaded", 0), pr.get("downloaded", 0)
                ip = pr.get("ip") or key.rsplit(":", 1)[0].strip("[]")
                cc = (pr.get("country_code") or "??").lower()
                asn, isp, kind, net_cc = self.ipinfo.lookup(ip)
                if cc == "??" and net_cc not in ("??", "", None, "None"):
                    cc = net_cc.lower()   # qBittorrent didn't know: use the country the IP's network is registered in
                    labels[("country", cc)] = (COUNTRY_NAMES.get(cc, cc.upper()), None)
                src = peer_source(pr.get("flags"))
                client, cflag = peer_client(pr.get("client"), pr.get("peer_id_client"))
                keys = (("country", cc), ("isp", asn), ("kind", kind), ("source", src), ("client", client))
                if pr.get("country") or ("country", cc) not in labels:
                    labels[("country", cc)] = (pr.get("country") or COUNTRY_NAMES.get(cc, "Unknown"), None)
                labels[("isp", asn)] = (isp, kind)
                labels[("kind", kind)] = (KIND_NAMES[kind], None)
                labels[("source", src)] = (SOURCE_NAMES[src], None)
                labels[("client", client)] = (client, cflag)
                known = not first and key in old
                if not first and not known:
                    for k in keys:
                        add(*k, conns=1)  # a newly seen connection
                    add_detail(h, keys, conns=1)
                mu = max(0, cu - old[key][0]) if known else 0
                md = max(0, cdn - old[key][1]) if known else 0
                plist.append((keys, mu, md, pr.get("up_speed", 0), pr.get("dl_speed", 0)))
                for dim, k in keys[:2]:   # country, isp
                    if k not in ("??", "?") and (pr.get("up_speed") or pr.get("dl_speed")):
                        f = fast.setdefault((dim, k), [0, 0])
                        f[0], f[1] = max(f[0], pr.get("up_speed") or 0), max(f[1], pr.get("dl_speed") or 0)
                new[key] = (cu, cdn, keys, pr.get("up_speed", 0), pr.get("dl_speed", 0))
            # peers seen at the last check that are gone now: they may have taken data before leaving
            gone = [v for k, v in old.items() if k not in new]
            self.peers[h] = new
            # The torrent's own counters are the truth. Peers still connected get what their own counters moved;
            # what's left went to peers that disconnected since the last check (split by their last speed).
            # Without either, current speeds decide; only if nothing at all fits is it "unknown".
            for idx, total in ((0, du), (1, dd)):
                if not total:
                    continue
                moved = [p[1 + idx] for p in plist]
                msum = sum(moved)
                if gone and msum < total:
                    gw = [g[3 + idx] for g in gone]
                    gw = gw if sum(gw) else [1] * len(gone)
                    rest, gsum = total - msum, sum(gw)
                    for g, w in zip(gone, gw):
                        if w:
                            share = round(rest * w / gsum)
                            for k in g[2]:
                                add(*k, **{("up", "down")[idx]: share})
                            add_detail(h, g[2], **{("up", "down")[idx]: share})
                    total = msum
                    if not total:
                        continue
                weights = moved if msum else [p[3 + idx] for p in plist]
                wsum = sum(weights)
                if not wsum:
                    unknown = (("country", "??"), ("isp", "?"), ("kind", "?"), ("source", "?"), ("client", "Unknown"))
                    for k in unknown:
                        add(*k, **{("up", "down")[idx]: total})
                        labels[k] = ("Unknown", None)
                    add_detail(h, unknown, **{("up", "down")[idx]: total})
                    continue
                for p, w in zip(plist, weights):
                    if w:
                        share = round(total * w / wsum)
                        for k in p[0]:
                            add(*k, **{("up", "down")[idx]: share})
                        add_detail(h, p[0], **{("up", "down")[idx]: share})
        for h in list(self.peers):
            if h not in live:
                del self.peers[h]

        con = self.db()
        with con:
            con.executemany(
                "INSERT INTO torrent_hour(hour, hash, up, down, wasted) VALUES(?,?,?,?,?) ON CONFLICT(hour,hash) "
                "DO UPDATE SET up=up+excluded.up, down=down+excluded.down, wasted=wasted+excluded.wasted", t_rows)
            con.executemany(
                "INSERT INTO seed_day VALUES(?,?,?) ON CONFLICT(day,hash) DO UPDATE SET seed=seed+excluded.seed",
                s_rows)
            con.executemany(
                "INSERT INTO dim_hour VALUES(?,?,?,?,?,?) ON CONFLICT(hour,dim,key) DO UPDATE SET "
                "up=up+excluded.up, down=down+excluded.down, conns=conns+excluded.conns",
                [(hour, d, k, u, dn, c) for (d, k), (u, dn, c) in dims.items()])
            con.executemany(
                "INSERT INTO td_day VALUES(?,?,?,?,?,?) ON CONFLICT(day,hash,dim,key) DO UPDATE SET "
                "up=up+excluded.up, down=down+excluded.down", [(day, *k, u, d) for k, (u, d) in td.items()])
            con.executemany(
                "INSERT INTO cd_day VALUES(?,?,?,?,?,?,?) ON CONFLICT(day,cc,dim,key) DO UPDATE SET "
                "up=up+excluded.up, down=down+excluded.down, conns=conns+excluded.conns",
                [(day, *k, u, d, c) for k, (u, d, c) in cd.items()])
            con.executemany("INSERT OR REPLACE INTO labels VALUES(?,?,?,?)",
                            [(d, k, n, e) for (d, k), (n, e) in labels.items()])
            # SET reads the old values, so each *_at moves only when its speed beats the day's best so far
            con.executemany(
                "INSERT INTO fast_day VALUES(?,?,?,?,?,?,?) ON CONFLICT(day,dim,key) DO UPDATE SET "
                "up_at = CASE WHEN excluded.up_max > up_max THEN excluded.up_at ELSE up_at END, "
                "up_max = MAX(up_max, excluded.up_max), "
                "dl_at = CASE WHEN excluded.dl_max > dl_max THEN excluded.dl_at ELSE dl_at END, "
                "dl_max = MAX(dl_max, excluded.dl_max)",
                [(day, d, k, u, now if u else None, dl, now if dl else None) for (d, k), (u, dl) in fast.items()])
            if self.sampler:
                self.sampler.flush(con)
            con.executemany(
                "INSERT OR REPLACE INTO torrents(hash, name, size, added_on, uploaded, downloaded, seeding_time, "
                "ratio, state, last_seen, category, tags, last_activity, num_complete, num_incomplete, "
                "total_wasted, tracker, private, tracker_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(t["hash"], t["name"], t["size"], t["added_on"], t["uploaded"], t["downloaded"],
                  t["seeding_time"], t["ratio"], t["state"], now, t.get("category", ""), t.get("tags", ""),
                  t.get("last_activity", 0), t.get("num_complete", -1), t.get("num_incomplete", -1),
                  t.get("total_wasted", 0), tracker_host(t.get("tracker")) if t.get("tracker") else "",
                  int(bool(t.get("private"))), int(tracker_has_key(t.get("tracker"))))
                 for t in torrents])
            con.execute("DELETE FROM torrents WHERE last_seen < ?", (now - 3600,))  # removed from qBittorrent
            meta_set(con, "last_ok", now)
            try:
                self.collect_blocked(con)
            except Exception as e:
                log("blocked-peer log failed:", e)
        con.close()

        if now >= self.next_disk:
            self.next_disk = now + DISK_EVERY
            try:
                self.collect_disk(now)
            except Exception as e:
                log("disk check failed:", e)
        if now >= self.next_trackers:
            self.next_trackers = now + TRACKER_EVERY
            try:
                self.collect_trackers(torrents, now)
            except Exception as e:
                log("tracker check failed:", e)

    def weekly_summary(self):
        lt = time.localtime()
        week = time.strftime("%G-W%V", lt)
        con = self.db()
        sent = meta_get(con, "weekly_sent")
        if sent is None:  # first run: start with next Monday
            meta_set(con, "weekly_sent", week)
            con.commit()
        con.close()
        if sent is None or sent == week or lt.tm_wday != 0 or lt.tm_hour < 9:
            return
        title, text = summary_text()
        notify(title, text)
        con = self.db()
        with con:
            meta_set(con, "weekly_sent", week)
        con.close()

    def run(self):
        primary = self.iid == 1
        while not self.stop.is_set():
            if primary:
                self.ipinfo.refresh()
                try:
                    refresh_blocks(self.qbt)
                except Exception as e:
                    log("block list not rebuilt:", e)
            if PAUSED.is_set():
                time.sleep(1)
                continue
            try:
                with COLLECT_LOCK:
                    self.tick()
                self.state.update(error=None, last_ok=int(time.time()))
            except Exception as e:  # qBittorrent closed, network hiccup, ...
                self.state["error"] = str(e)
                log(f"collect failed{'' if primary else ' (' + self.inst['name'] + ')'}:", e)
                if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError, OSError)) \
                        and not isinstance(e, PermissionError):
                    self.watch_problem("down")
            if primary:
                try:
                    self.weekly_summary()
                except Exception as e:
                    log("weekly summary failed:", e)
                if UPDATE_CHECK:
                    check_release(86400)
                try:   # the data cap and ratio goals count every instance
                    con, store = view_db(resolve_view(None)), self.db()
                    cap_watch(con, store)
                    goals_watch(con)
                    con.close()
                    store.close()
                except Exception as e:
                    log("data cap check failed:", e)
            self.stop.wait(INTERVAL)


# ---------------------------------------------------------------- queries
PERIODS = {"day": 1, "week": 7, "month": 30, "year": 365}


def fmt_bytes(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def disk_forecast(con):
    """Days until the disk is full at the trend of the last 7 days, or None if not shrinking."""
    now = time.time()
    pts = con.execute("SELECT hour, free FROM disk_hour WHERE hour >= ? ORDER BY hour", (now - 7 * 86400,)).fetchall()
    if len(pts) < 6 or pts[-1][0] - pts[0][0] < 12 * 3600:
        return None
    n = len(pts)
    mx = sum(p[0] for p in pts) / n
    my = sum(p[1] for p in pts) / n
    sxx = sum((p[0] - mx) ** 2 for p in pts)
    slope = sum((p[0] - mx) * (p[1] - my) for p in pts) / sxx if sxx else 0
    if slope >= 0:
        return None
    return pts[-1][1] / (-slope * 86400)


def qbt_started():
    """Start time of the running qBittorrent process, or None."""
    if IS_WIN:
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "(Get-Process qbittorrent -ErrorAction SilentlyContinue | Select-Object -First 1)"
                 ".StartTime.ToUniversalTime().ToString('o')"],
                capture_output=True, text=True, timeout=15,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout.strip()
            if not out:
                return None
            from datetime import datetime
            return int(datetime.fromisoformat(out[:19] + "+00:00").timestamp())
        except Exception:
            return None
    try:
        out = subprocess.run(["ps", "-axo", "lstart=,comm="], capture_output=True, text=True, timeout=5,
                             env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"}).stdout
    except Exception:
        return None
    for line in out.splitlines():
        name = line.lower().rstrip().rsplit("/", 1)[-1].split()[-1] if line.strip() else ""
        if name in ("qbittorrent", "qbittorrent-nox"):
            try:
                return int(time.mktime(time.strptime(" ".join(line.split()[:5]), "%a %b %d %H:%M:%S %Y")))
            except ValueError:
                return None
    return None


class Range:
    """The time window a request asks for: a named period or from/to (unix seconds)."""

    def __init__(self, q, since):
        now = int(time.time())
        self.now = now
        period = q.get("period", "week")
        if q.get("from") and q.get("to"):
            self.start = max(0, int(q["from"]))
            self.end = max(self.start + 3600, min(now, int(q["to"])))
            self.period = "custom"
        else:
            self.period = period if period in PERIODS or period == "all" else "week"
            self.start = since if self.period == "all" else now - PERIODS[self.period] * 86400
            self.end = now
        self.span = self.end - self.start
        # charts start where recording began: no empty days before it
        self.shown = min(self.end, max(self.start, since - since % 3600))
        self.hourly = self.end - self.shown <= 2.1 * 86400
        if q.get("gran") in ("hour", "day"):   # zooming asks for its buckets (hours only for up to 8 days)
            self.hourly = q["gran"] == "hour" and self.span <= 8 * 86400
        self.h0 = self.start - self.start % 3600          # first hour bucket
        self.d0 = self.start - self.start % 86400         # first day bucket
        self.fmt = "%Y-%m-%d %H:00" if self.hourly else "%Y-%m-%d"

    def labels(self, fmt=None, hourly=None):
        fmt = fmt or self.fmt
        hourly = self.hourly if hourly is None else hourly
        out, t = [], self.shown
        while t <= self.end:
            b = time.strftime(fmt, time.localtime(t))
            if not out or out[-1] != b:
                out.append(b)
            t += 3600 if hourly else 3 * 3600
        return out


def torrent_filter(q):
    """SQL condition on a table's `hash` column for a category / tag / tracker filter."""
    f = q.get("f", "")
    kind, _, val = f.partition(":")
    if kind == "cat":
        return " AND hash IN (SELECT hash FROM torrents WHERE category = ?)", [val]
    if kind == "tag":
        return " AND hash IN (SELECT hash FROM torrents WHERE ', ' || tags || ', ' LIKE ?)", [f"%, {val}, %"]
    if kind == "tracker":
        return " AND hash IN (SELECT hash FROM torrents WHERE tracker = ?)", [val]
    return "", []


def bucketed(con, r, sql_select, table, where, args, key_cols=("up", "down")):
    """Sum `key_cols` per local-time bucket of the range; fills empty buckets with 0."""
    got = {x["b"]: x for x in con.execute(
        f"SELECT strftime('{r.fmt}', hour, 'unixepoch', 'localtime') b, {sql_select} FROM {table} "
        f"WHERE hour >= ? AND hour <= ?{where} GROUP BY b", [r.h0, r.end] + list(args))}
    return [{"b": b, **{k: (got[b][k] or 0) if b in got else 0 for k in key_cols}} for b in r.labels()]


def chart_series(q):
    """Only the two overview charts, for zooming: a few KB instead of the whole page's statistics.
    gran=hour|day picks the buckets (hours only for up to 8 days)."""
    con = db()
    since = int(meta_get(con, "since", time.time()))
    r = Range(q, since)
    fsql, fargs = torrent_filter(q)
    out = {"hourly": r.hourly, "start": r.start, "end": r.end,
           "series": bucketed(con, r, "SUM(up) up, SUM(down) down", "torrent_hour", fsql, fargs),
           "speed": bucketed(con, r, "SUM(up_sum) * 1.0 / SUM(samples) avg, MAX(up_max) peak", "speed_hour", "", [],
                             ("avg", "peak"))}
    con.close()
    return out


def dim_search(q):
    """Providers (or countries) of the period matching a search, each with its rank by upload or download:
    for the lists' search boxes, which reach beyond the top 15 the page loads."""
    dim, f, text = q.get("dim"), q.get("f"), (q.get("q") or "").strip().lower()
    if dim not in ("isp", "country") or f not in ("up", "down"):
        raise ValueError("dim must be isp or country, f up or down")
    con = db()
    r = Range(q, int(meta_get(con, "since", time.time())))
    rows = [dict(x) for x in con.execute(
        "SELECT h.key, COALESCE(l.name, h.key) name, l.extra, SUM(h.up) up, SUM(h.down) down, SUM(h.conns) conns "
        "FROM dim_hour h LEFT JOIN labels l ON l.dim = h.dim AND l.key = h.key WHERE h.dim = ? AND h.hour >= ? "
        f"AND h.hour <= ? GROUP BY h.key HAVING SUM(h.{f}) > 0 ORDER BY SUM(h.{f}) DESC", (dim, r.h0, r.end))]
    con.close()
    num = text.removeprefix("as")
    out = [{**x, "rank": i + 1} for i, x in enumerate(rows)
           if text and (text in (x["name"] or "").lower() or x["key"].lower() == text or (num.isdigit() and x["key"] == num))]
    return {"results": out[:50], "more": max(0, len(out) - 50), "of": len(rows)}


def stats(q):
    con = db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    since = int(meta.get("since", time.time()))
    r = Range(q, since)
    now = r.now
    fsql, fargs = torrent_filter(q)
    out = {"period": r.period, "start": r.start, "end": r.end, "hourly": r.hourly, "since": since, "cap": cap_status(con),
           "last_ok": int(meta.get("last_ok", 0)), "qbt_error": view_error(), "now": now, "qbt_started": qbt_started(),
           "detail_since": int(meta.get("detail_since", now)), "filtered": bool(fsql)}
    H = [r.h0, r.end]

    # -- transfer totals, chart, and the same totals for the previous period of equal length -----
    def totals(a, b):
        x = con.execute(f"SELECT SUM(up) up, SUM(down) down, SUM(wasted) wasted, COUNT(DISTINCT hash) n "
                        f"FROM torrent_hour WHERE hour >= ? AND hour < ?{fsql}", [a, b] + fargs).fetchone()
        return {k: x[k] or 0 for k in ("up", "down", "wasted", "n")}
    out["totals"] = totals(r.h0, r.end + 1)
    if r.period == "all" and not fsql:
        x = con.execute("SELECT SUM(uploaded) up, SUM(downloaded) down, SUM(total_wasted) wasted, COUNT(*) n "
                        "FROM torrents").fetchone()
        out["totals"] = {k: x[k] or 0 for k in ("up", "down", "wasted", "n")}
    if getattr(VIEW, "sel", None) == "all":   # the "By instance" card: what each instance did in the period
        if r.period == "all" and not fsql:
            rows = con.execute("SELECT inst, SUM(uploaded) up, SUM(downloaded) down, COUNT(*) n FROM torrents GROUP BY inst")
        else:
            rows = con.execute(f"SELECT inst, SUM(up) up, SUM(down) down, COUNT(DISTINCT hash) n FROM torrent_hour "
                               f"WHERE hour >= ? AND hour < ?{fsql} GROUP BY inst", [r.h0, r.end + 1] + fargs)
        got = {x["inst"]: x for x in rows}
        out["by_instance"] = [{"id": i, "up": (got[i]["up"] or 0) if i in got else 0, "down": (got[i]["down"] or 0) if i in got else 0,
                               "n": got[i]["n"] if i in got else 0} for i in view_ids()]
    out["series"] = bucketed(con, r, "SUM(up) up, SUM(down) down", "torrent_hour", fsql, fargs)
    prev = None
    if r.period != "all":
        p0, p1 = r.h0 - r.span, r.h0
        if p0 >= since - 3600:   # only compare when the previous period was recorded
            prev = totals(p0, p1)
            x = con.execute("SELECT SUM(up_sum) * 1.0 / SUM(samples) FROM speed_hour WHERE hour >= ? AND hour < ?",
                            (p0, p1)).fetchone()
            prev["avg_up"] = x[0]  # None when speed was not sampled then
            prev["blocked"] = con.execute("SELECT SUM(n) FROM blocked_hour WHERE hour >= ? AND hour < ?",
                                          (p0, p1)).fetchone()[0] or 0
    out["prev"] = prev

    # -- every torrent, with its numbers for the range (the page filters, searches and sorts) -------
    per = {x["hash"]: x for x in con.execute(
        "SELECT hash, SUM(up) up, SUM(down) down, SUM(wasted) wasted FROM torrent_hour WHERE hour >= ? AND hour <= ? "
        "GROUP BY hash", H)}
    seed = {x["hash"]: x["seed"] for x in con.execute(
        "SELECT hash, SUM(seed) seed FROM seed_day WHERE day >= ? AND day <= ? GROUP BY hash", (r.d0, r.end))}
    out["torrents"] = []
    for t in con.execute("SELECT * FROM torrents"):
        p = per.get(t["hash"])
        # a torrent you have completely counts you as a seeder: 0 seeders means its tracker didn't say (seedpool.org
        # answers 0 / 0 for everything), so the swarm is unknown (-1), not dead
        unknown = (t["num_complete"] or 0) == 0 and (t["state"] or "") in SEEDING_STATES
        out["torrents"].append({
            "hash": t["hash"], "name": t["name"], "size": t["size"], "cat": t["category"] or "", "tags": t["tags"] or "",
            "up": p["up"] if p else 0, "down": p["down"] if p else 0, "wasted": p["wasted"] if p else 0,
            "seed": seed.get(t["hash"], 0), "up_all": t["uploaded"], "down_all": t["downloaded"],
            "seed_all": t["seeding_time"], "ratio": t["ratio"], "wasted_all": t["total_wasted"] or 0,
            "last_activity": t["last_activity"] or 0, "added_on": t["added_on"], "seeds": -1 if unknown else t["num_complete"],
            "leeches": -1 if unknown else t["num_incomplete"], "state": t["state"], "tracker": t["tracker"] or "",
            "private": bool(t["private"]), "tracker_key": bool(t["tracker_key"]),
            **({"inst": t["inst"]} if "inst" in t.keys() else {})})

    # -- peer properties --------------------------------------------------------------------------
    def dim(name, order, limit):
        return [dict(x) for x in con.execute(
            "SELECT h.key, COALESCE(l.name, h.key) name, l.extra, SUM(h.up) up, SUM(h.down) down, "
            "SUM(h.conns) conns FROM dim_hour h LEFT JOIN labels l ON l.dim = h.dim AND l.key = h.key "
            f"WHERE h.dim = ? AND h.hour >= ? AND h.hour <= ? GROUP BY h.key HAVING {order} > 0 "
            f"ORDER BY {order} DESC LIMIT ?", (name, *H, limit))]

    out["dims"] = {}
    for name in ("country", "isp"):
        out["dims"][name] = {"up": dim(name, "SUM(h.up)", 15), "down": dim(name, "SUM(h.down)", 15)}
    for name in ("kind", "source", "tracker", "client"):
        out["dims"][name] = {"all": dim(name, "SUM(h.up) + SUM(h.down) + SUM(h.conns)", 60)}
    out["dims"]["country"]["map"] = dim("country", "SUM(h.up) + SUM(h.down) + SUM(h.conns)", 400)
    out["isp_cc"] = isp_countries(con)
    out["dim_totals"] = {x["dim"]: {"up": x["up"], "down": x["down"], "conns": x["conns"]} for x in con.execute(
        "SELECT dim, SUM(up) up, SUM(down) down, SUM(conns) conns FROM dim_hour WHERE hour >= ? AND hour <= ? "
        "GROUP BY dim", H)}

    # -- IP filter ------------------------------------------------------------------------------------
    bs = bucketed(con, r, "SUM(n) n", "blocked_hour", "", [], ("n",))
    out["blocked"] = {
        "series": bs, "total": sum(x["n"] for x in bs),
        "ips": con.execute("SELECT COUNT(DISTINCT ip) FROM blocked_ip_day WHERE day >= ? AND day <= ?",
                           (r.d0, r.end)).fetchone()[0],
        "countries": [dict(x) for x in con.execute(
            "SELECT b.cc, SUM(b.n) n, COALESCE(l.name, b.cc) name FROM blocked_hour b LEFT JOIN labels l "
            "ON l.dim = 'country' AND l.key = b.cc WHERE b.hour >= ? AND b.hour <= ? GROUP BY b.cc ORDER BY n DESC",
            H)],
        "since": con.execute("SELECT MIN(hour) FROM blocked_hour").fetchone()[0]}

    # -- speed ----------------------------------------------------------------------------------------
    x = con.execute("SELECT SUM(samples) n, SUM(up_sum) us, MAX(up_max) um, SUM(dl_sum) ds, MAX(dl_max) dm, "
                    "SUM(limited) lim, SUM(at_limit) atl FROM speed_hour WHERE hour >= ? AND hour <= ?", H).fetchone()
    peak = con.execute("SELECT hour, up_max_at FROM speed_hour WHERE hour >= ? AND hour <= ? ORDER BY up_max DESC "
                       "LIMIT 1", H).fetchone()
    dpeak = con.execute("SELECT hour, dl_max_at FROM speed_hour WHERE hour >= ? AND hour <= ? AND dl_max > 0 "
                        "ORDER BY dl_max DESC LIMIT 1", H).fetchone()
    cur = con.execute("SELECT up_limit FROM speed_hour ORDER BY hour DESC LIMIT 1").fetchone()
    sp = bucketed(con, r, "SUM(up_sum) * 1.0 / SUM(samples) avg, MAX(up_max) peak", "speed_hour", "", [],
                  ("avg", "peak"))
    out["speed"] = {
        "avg_up": (x["us"] or 0) / x["n"] if x["n"] else 0, "peak_up": x["um"] or 0, "peak_at": peak[0] if peak else None,
        "peak_exact": peak[1] if peak else None, "peak_dl_at": dpeak[1] or dpeak[0] if dpeak else None,
        "peak_dl_exact": bool(dpeak and dpeak[1]),
        "avg_dl": (x["ds"] or 0) / x["n"] if x["n"] else 0, "peak_dl": x["dm"] or 0,
        "at_limit_share": (x["atl"] or 0) / x["lim"] if x["lim"] else None,
        "limit_now": cur[0] if cur else 0, "series": sp}

    # -- busiest times (weekday x hour, local time) ------------------------------------------------------
    out["heatmap"] = [dict(x) for x in con.execute(
        "SELECT CAST(strftime('%w', hour, 'unixepoch', 'localtime') AS INTEGER) wd, "
        "CAST(strftime('%H', hour, 'unixepoch', 'localtime') AS INTEGER) h, SUM(up) up, SUM(down) down, "
        f"COUNT(DISTINCT hour) hours FROM torrent_hour WHERE hour >= ? AND hour <= ?{fsql} GROUP BY wd, h",
        H + fargs)]

    # -- trackers ----------------------------------------------------------------------------------------
    hist = {x["host"]: dict(x) for x in con.execute(
        "SELECT host, SUM(working) working, SUM(failing) failing FROM tracker_hour WHERE hour >= ? AND hour <= ? "
        "GROUP BY host", H)}
    out["trackers"] = []
    for x in con.execute("SELECT * FROM tracker_now ORDER BY (working + failing > 0) DESC, torrents DESC"):
        h = hist.get(x["host"], {})
        polls = (h.get("working") or 0) + (h.get("failing") or 0)
        out["trackers"].append({**dict(x), "ok_share": (h.get("working") or 0) / polls if polls else None})

    # -- disk --------------------------------------------------------------------------------------------
    d = con.execute("SELECT free, total, path FROM disk_hour ORDER BY hour DESC LIMIT 1").fetchone()
    dfmt = "%Y-%m-%d %H:00" if r.span <= 8 * 86400 else "%Y-%m-%d"
    out["disk"] = {
        "free": d["free"] if d else None, "total": d["total"] if d else None, "path": d["path"] if d else None,
        "forecast_days": disk_forecast(con), "hourly": r.span <= 8 * 86400,
        "series": [dict(x) for x in con.execute(
            f"SELECT strftime('{dfmt}', hour, 'unixepoch', 'localtime') b, MIN(free) free FROM disk_hour "
            "WHERE hour >= ? AND hour <= ? GROUP BY b ORDER BY b", H)]}

    # -- uptime ------------------------------------------------------------------------------------------
    up_since = int(meta.get("uptime_since", since))
    w0 = max(r.start, up_since)
    uh = r.span <= 8 * 86400
    ufmt = "%Y-%m-%d %H:00" if uh else "%Y-%m-%d"
    got = {x["b"]: x for x in con.execute(
        f"SELECT strftime('{ufmt}', hour, 'unixepoch', 'localtime') b, SUM(connected) c, SUM(firewalled) f, "
        "SUM(disconnected) d, SUM(stopped) s FROM uptime_hour WHERE hour >= ? AND hour <= ? GROUP BY b",
        (w0 - w0 % 3600, r.end))}
    timeline, t = [], w0 - (w0 % 3600 if uh else 0)
    while t <= r.end:
        b = time.strftime(ufmt, time.localtime(t))
        if not timeline or timeline[-1]["b"] != b:
            x = got.get(b)
            if uh:
                b0 = t - t % 3600
                b1 = b0 + 3600
            else:
                lt = time.localtime(t)
                b0 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1)))
                b1 = int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, 0, 0, 0, 0, 0, -1)))
            span = max(0, min(b1, r.end) - max(b0, up_since))
            vals = {k: (x[k[0]] or 0) if x else 0 for k in ("connected", "firewalled", "disconnected", "stopped")}
            vals["off"] = max(0, span - sum(vals.values()))
            timeline.append({"b": b, **vals})
        t += 3600 if uh else 3 * 3600
    tot = {k: sum(x[k] for x in timeline) for k in ("connected", "firewalled", "disconnected", "stopped", "off")}
    out["uptime"] = {"totals": tot, "timeline": timeline, "hourly": uh, "since": up_since}

    out["records"] = records(con, fsql, fargs)
    out["categories"] = sorted({t["cat"] for t in out["torrents"] if t["cat"]})
    out["tags"] = sorted({x.strip() for t in out["torrents"] for x in t["tags"].split(",") if x.strip()})
    out["tracker_hosts"] = sorted({t["tracker"] for t in out["torrents"] if t["tracker"]})
    kinds = {}   # private (a torrent has the private flag) > semi (a personal key in the address) > public
    for t in out["torrents"]:
        if t["tracker"]:
            k = "private" if t["private"] else "semi" if t["tracker_key"] else "public"
            if ("private", "semi", "public").index(k) < ("private", "semi", "public").index(kinds.get(t["tracker"], "public")):
                kinds[t["tracker"]] = k
            kinds.setdefault(t["tracker"], k)
    out["tracker_kinds"] = kinds
    wk = int(time.time()) - 7 * 86400
    out["revived"] = [r[0] for r in con.execute(
        "SELECT r.hash FROM (SELECT hash, MIN(hour) first FROM torrent_hour WHERE up > 0 AND hour >= ? GROUP BY hash) r "
        "WHERE (SELECT MAX(hour) FROM torrent_hour WHERE hash = r.hash AND up > 0 AND hour < r.first) < r.first - 365 * 86400",
        (wk,))]
    lib = read_library()
    out["goals"], out["followed"] = lib["goals"], lib["trackers"]
    con.close()
    return out


# ---------------------------------------------------------------- detail panels
def _labelled(con, rows, dim):
    names = {x["key"]: (x["name"], x["extra"]) for x in con.execute(
        "SELECT key, name, extra FROM labels WHERE dim = ?", (dim,))}
    return [{**dict(x), "name": names.get(x["key"], (x["key"], None))[0], "extra": names.get(x["key"], (0, None))[1]}
            for x in rows]


def torrent_detail(q, qbt):
    h = q.get("hash", "")
    con = db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    r = Range(q, int(meta.get("since", time.time())))
    t = con.execute("SELECT * FROM torrents WHERE hash = ?", (h,)).fetchone()
    if not t:
        con.close()
        return None
    out = {"torrent": dict(t), "detail_since": int(meta.get("detail_since", r.now)), "hourly": r.hourly,
           "start": r.start, "end": r.end}
    out["series"] = bucketed(con, r, "SUM(up) up, SUM(down) down", "torrent_hour", " AND hash = ?", [h])
    out["seed"] = con.execute("SELECT SUM(seed) FROM seed_day WHERE hash = ? AND day >= ? AND day <= ?",
                              (h, r.d0, r.end)).fetchone()[0] or 0
    for dim in TD_DIMS:
        out[dim] = _labelled(con, con.execute(
            "SELECT key, SUM(up) up, SUM(down) down FROM td_day WHERE hash = ? AND dim = ? AND day >= ? AND day <= ? "
            "GROUP BY key ORDER BY SUM(up) + SUM(down) DESC LIMIT 15", (h, dim, r.d0, r.end)), dim)
    con.close()
    # live state straight from qBittorrent
    try:
        info = qbt.get("torrents/info", hashes=h)
        out["live"] = info[0] if info else None
        out["props"] = qbt.get("torrents/properties", hash=h)
        out["trackers"] = [{"host": tracker_host(x["url"]), "url_is_pseudo": x["url"].startswith("**"),
                            "status": x.get("status"), "msg": x.get("msg", ""), "seeds": x.get("num_seeds", -1),
                            "leeches": x.get("num_leeches", -1), "peers": x.get("num_peers", -1)}
                           for x in qbt.get("torrents/trackers", hash=h) if not x["url"].startswith("**")]
        peers = qbt.get("sync/torrentPeers", hash=h).get("peers", {})
        out["peers"] = [{"ip": p.get("ip"), "cc": (p.get("country_code") or "").lower(), "country": p.get("country"),
                         "client": peer_client(p.get("client"), p.get("peer_id_client"))[0], "up_speed": p.get("up_speed", 0), "dl_speed": p.get("dl_speed", 0),
                         "progress": p.get("progress", 0), "source": SOURCE_NAMES[peer_source(p.get("flags"))],
                         **peer_kind(p.get("ip"))}
                        for p in peers.values()]
    except Exception as e:
        out["live_error"] = str(e)
    return out


def dim_ranks(con, dim, key, h0, end):
    """Where a country or provider stands among all of them in the period: {"up": [rank, of], "down": [...]}.
    The rank is None when it got nothing that way."""
    rows = con.execute("SELECT key, SUM(up), SUM(down) FROM dim_hour WHERE dim = ? AND hour >= ? AND hour <= ? "
                       "GROUP BY key", (dim, h0, end)).fetchall()
    out = {}
    for i, f in ((1, "up"), (2, "down")):
        vals = {r[0]: r[i] or 0 for r in rows if (r[i] or 0) > 0}
        mine = vals.get(key)
        out[f] = [1 + sum(1 for v in vals.values() if v > mine) if mine else None, len(vals)]
    return out


def country_detail(q):
    cc = q.get("cc", "").lower()
    con = db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    r = Range(q, int(meta.get("since", time.time())))
    name = con.execute("SELECT name FROM labels WHERE dim = 'country' AND key = ?", (cc,)).fetchone()
    out = {"cc": cc, "name": name[0] if name else cc.upper(), "hourly": r.hourly, "start": r.start, "end": r.end,
           "detail_since": int(meta.get("detail_since", r.now))}
    x = con.execute("SELECT SUM(up) up, SUM(down) down, SUM(conns) conns FROM dim_hour WHERE dim = 'country' AND key = ? "
                    "AND hour >= ? AND hour <= ?", (cc, r.h0, r.end)).fetchone()
    out["totals"] = {k: x[k] or 0 for k in ("up", "down", "conns")}
    out["all"] = dict(con.execute("SELECT SUM(up) up, SUM(down) down FROM dim_hour WHERE dim = 'country' "
                                  "AND hour >= ? AND hour <= ?", (r.h0, r.end)).fetchone())
    out["ranks"] = dim_ranks(con, "country", cc, r.h0, r.end)
    out["blocked"] = con.execute("SELECT SUM(n) FROM blocked_hour WHERE cc = ? AND hour >= ? AND hour <= ?",
                                 (cc, r.h0, r.end)).fetchone()[0] or 0
    out["series"] = bucketed(con, r, "SUM(up) up, SUM(down) down", "dim_hour", " AND dim = 'country' AND key = ?", [cc])
    for dim in CD_DIMS:
        out[dim] = _labelled(con, con.execute(
            "SELECT key, SUM(up) up, SUM(down) down, SUM(conns) conns FROM cd_day WHERE cc = ? AND dim = ? "
            "AND day >= ? AND day <= ? GROUP BY key ORDER BY SUM(up) + SUM(down) + SUM(conns) DESC LIMIT 15",
            (cc, dim, r.d0, r.end)), dim)
    out["torrents"] = [dict(x) for x in con.execute(
        "SELECT d.hash, t.name, SUM(d.up) up, SUM(d.down) down FROM td_day d JOIN torrents t USING(hash) "
        "WHERE d.dim = 'country' AND d.key = ? AND d.day >= ? AND d.day <= ? GROUP BY d.hash "
        "ORDER BY SUM(d.up) + SUM(d.down) DESC LIMIT 20", (cc, r.d0, r.end))]
    con.close()
    return out


# A sentence about some well-known networks, matched on their registered name. Only facts that are well known.
ISP_NOTES = [
    (r"space exploration|starlink", "SpaceX's Starlink: internet by satellite."),
    (r"datacamp|cdn77", "Runs the CDN77 network and rents out servers, which many VPN services use."),
    (r"\bm247\b", "A hosting company whose servers many VPN services rent."),
    (r"packethub", "Runs servers for NordVPN, among others."),
    (r"proton", "Proton AG, the Swiss company behind Proton VPN."),
    (r"31173 services|mullvad", "Mullvad VPN."),
    (r"hetzner", "A German hosting company; many seedboxes run there."),
    (r"\bovh", "A French hosting company; many seedboxes run there."),
    (r"leaseweb", "A Dutch hosting company."),
    (r"amazon", "Amazon Web Services: rented cloud servers."),
    (r"google fiber", "Google's fiber internet for homes in the US."),
    (r"comcast", "Comcast (Xfinity), the largest home internet provider in the US."),
    (r"deutsche telekom", "Germany's largest internet provider."),
    (r"swisscom", "Switzerland's largest telecom company."),
    (r"\binit7\b", "A Swiss fiber provider, known for symmetric connections up to 25 Gbit/s."),
    (r"korea telecom|\bkt corp", "KT, South Korea's largest telecom company."),
    (r"philippine long distance|\bpldt\b", "PLDT, the Philippines' largest telecom company."),
    (r"t-mobile|vodafone|telefonica|movistar", "Also a mobile network: some of these peers may be on phones or mobile hotspots."),
    (r"seedhost|whatbox|ultra\.cc|feral hosting|seedbox", "A seedbox provider: servers rented to run torrent clients."),
]
ISP_SIZES = {}   # asn -> (IPv4 addresses, IPv6 ranges), from the ISP database; cleared when it's rebuilt


def isp_size(asn):
    asn_db = DATA_DIR / "asn.db"
    if not asn_db.exists():
        return None
    key = (asn, asn_db.stat().st_mtime)
    if key not in ISP_SIZES:
        c = sqlite3.connect(asn_db)
        v4 = v6 = 0
        for start, end in c.execute("SELECT start, end FROM ranges WHERE asn = ?", (asn,)):
            a, b = ipaddress.IPv6Address(start), ipaddress.IPv6Address(end)
            if a.ipv4_mapped:
                v4 += int(b) - int(a) + 1
            else:
                v6 += 1
        c.close()
        ISP_SIZES[key] = (v4, v6)
    return ISP_SIZES[key]


def isp_info(q):
    """The facts behind a provider's ⓘ: who it is, how big, where its peers are, what you exchanged with it."""
    asn = q.get("asn", "")
    if not asn.isdigit():
        return None
    out = {"asn": asn}
    x = None
    if (DATA_DIR / "asn.db").exists():   # connecting would create an empty file when it's not downloaded yet
        try:
            a = sqlite3.connect(DATA_DIR / "asn.db")
            x = a.execute("SELECT name, cc FROM names WHERE asn = ?", (int(asn),)).fetchone()
            a.close()
        except sqlite3.Error:
            pass
    con = db()
    lab = con.execute("SELECT name, extra FROM labels WHERE dim = 'isp' AND key = ?", (asn,)).fetchone()
    raw = x[0] if x else lab[0] if lab else "AS" + asn
    out.update(name=raw, cc=(x[1] if x else "??").lower(), kind=lab[1] if lab else None,
               kind_name=KIND_NAMES.get(lab[1] if lab else "?", "Unknown"))
    out["country"] = COUNTRY_NAMES.get(out["cc"], "")
    try:
        size = isp_size(int(asn))
    except sqlite3.Error:
        size = None
    out["ipv4"], out["ipv6_ranges"] = size if size else (None, None)
    t = con.execute("SELECT SUM(up) up, SUM(down) down, SUM(conns) conns, MIN(hour) first FROM dim_hour "
                    "WHERE dim = 'isp' AND key = ?", (asn,)).fetchone()
    out["totals"] = {k: t[k] or 0 for k in ("up", "down", "conns")}
    out["first_seen"] = t["first"]
    ups = [r[0] or 0 for r in con.execute("SELECT SUM(up) FROM dim_hour WHERE dim = 'isp' GROUP BY key")]
    mine = out["totals"]["up"]
    out["rank"] = 1 + sum(1 for u in ups if u > mine) if mine else None
    out["of"] = sum(1 for u in ups if u > 0)
    out["peer_countries"] = [{"cc": r[0], "name": COUNTRY_NAMES.get(r[0], r[0].upper())} for r in con.execute(
        "SELECT cc FROM cd_day WHERE dim = 'isp' AND key = ? AND cc != '??' GROUP BY cc "
        "ORDER BY SUM(up) + SUM(down) + SUM(conns) DESC LIMIT 3", (asn,))]
    out["torrents"] = con.execute("SELECT COUNT(DISTINCT hash) FROM td_day WHERE dim = 'isp' AND key = ?",
                                  (asn,)).fetchone()[0]
    con.close()
    out["note"] = next((n for pat, n in ISP_NOTES if re.search(pat, raw, re.I)), None)
    out["blocked"] = int(asn) in read_blocks()["asns"]
    return out


def isp_detail(q):
    asn = q.get("asn", "")
    con = db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    r = Range(q, int(meta.get("since", time.time())))
    lab = con.execute("SELECT name, extra FROM labels WHERE dim = 'isp' AND key = ?", (asn,)).fetchone()
    out = {"asn": asn, "name": lab[0] if lab else "Unknown", "kind": lab[1] if lab else None,
           "kind_name": KIND_NAMES.get(lab[1] if lab else "?", "Unknown"), "hourly": r.hourly,
           "start": r.start, "end": r.end, "detail_since": int(meta.get("detail_since", r.now))}
    try:
        if (DATA_DIR / "asn.db").exists():   # connecting would create an empty file
            a = sqlite3.connect(DATA_DIR / "asn.db")
            x = a.execute("SELECT name, cc FROM names WHERE asn = ?", (int(asn),)).fetchone()
            a.close()
            if x:
                out["as_name"], out["as_cc"] = x
    except (ValueError, sqlite3.Error):
        pass
    x = con.execute("SELECT SUM(up) up, SUM(down) down, SUM(conns) conns FROM dim_hour WHERE dim = 'isp' AND key = ? "
                    "AND hour >= ? AND hour <= ?", (asn, r.h0, r.end)).fetchone()
    out["totals"] = {k: x[k] or 0 for k in ("up", "down", "conns")}
    out["all"] = dict(con.execute("SELECT SUM(up) up, SUM(down) down FROM dim_hour WHERE dim = 'isp' "
                                  "AND hour >= ? AND hour <= ?", (r.h0, r.end)).fetchone())
    out["ranks"] = dim_ranks(con, "isp", asn, r.h0, r.end)
    out["series"] = bucketed(con, r, "SUM(up) up, SUM(down) down", "dim_hour", " AND dim = 'isp' AND key = ?", [asn])
    out["countries"] = _labelled(con, con.execute(
        "SELECT cc key, SUM(up) up, SUM(down) down, SUM(conns) conns FROM cd_day WHERE dim = 'isp' AND key = ? "
        "AND day >= ? AND day <= ? GROUP BY cc ORDER BY SUM(up) + SUM(down) DESC LIMIT 10", (asn, r.d0, r.end)), "country")
    out["torrents"] = [dict(x) for x in con.execute(
        "SELECT d.hash, t.name, SUM(d.up) up, SUM(d.down) down FROM td_day d JOIN torrents t USING(hash) "
        "WHERE d.dim = 'isp' AND d.key = ? AND d.day >= ? AND d.day <= ? GROUP BY d.hash "
        "ORDER BY SUM(d.up) + SUM(d.down) DESC LIMIT 20", (asn, r.d0, r.end))]
    con.close()
    return out


def live(qbt=None):
    """What's happening right now: from qBittorrent itself. In All, every recording instance's, added up."""
    if qbt is None:
        ids = [i for i in view_ids() if client(i)]
        if not ids:
            raise ConnectionError("this instance isn't recording")
        if len(ids) == 1:
            return {**live(client(ids[0])), "inst": ids[0]}
        parts, errors = [], {}
        for iid in ids:
            try:
                parts.append((iid, live(client(iid))))
            except Exception as e:
                errors[iid] = str(e)
        if not parts:
            raise ConnectionError("; ".join(errors.values()))
        out = {"now": time.time(), "instances": {iid: {"status": p["status"], "up": p["up"], "down": p["down"]}
                                                 for iid, p in parts}, "errors": errors}
        for k in ("up", "down", "up_limit", "down_limit", "dht", "peers"):
            out[k] = sum(p[k] or 0 for _, p in parts)
        states = [p["status"] for _, p in parts]
        out["status"] = next((x for x in ("disconnected", "firewalled") if x in states), "connected")
        out["torrents"] = [{**t, "inst": iid} for iid, p in parts for t in p["torrents"]]
        return out
    info = qbt.get("transfer/info")
    act = qbt.get("torrents/info", filter="active")
    return {"now": time.time(), "up": info.get("up_info_speed", 0), "down": info.get("dl_info_speed", 0),
            "up_limit": info.get("up_rate_limit", 0), "down_limit": info.get("dl_rate_limit", 0),
            "status": info.get("connection_status"), "dht": info.get("dht_nodes", 0),
            "peers": sum(t.get("num_seeds", 0) + t.get("num_leechs", 0) for t in act),
            "torrents": [{"hash": t["hash"], "name": t["name"], "up": t["upspeed"], "down": t["dlspeed"],
                          "seeds": t.get("num_seeds", 0), "leeches": t.get("num_leechs", 0),
                          "progress": t.get("progress", 0), "state": t.get("state"), "cat": t.get("category", ""),
                          "ratio": t.get("ratio", 0)} for t in act]}


# ---------------------------------------------------------------- settings page (this computer only)
SETTINGS_FILE = DATA_DIR / "settings.json"
LOGIN_KEYS = ("QBT_API_KEY", "QBT_USER", "QBT_PASS")
RESTART = threading.Event()


def read_settings_file():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def current_settings():
    """What the settings page shows. Secrets are never sent back: only whether one is saved."""
    g = os.environ.get
    return {"qbt_url": QBT_URL, "login": "key" if g("QBT_API_KEY") else "user" if g("QBT_USER") else "none",
            "user": g("QBT_USER", ""), "port": PORT, "lan": LAN, "notify": NOTIFY, "alerts": ALERTS,
            "remote_settings": REMOTE_SETTINGS, "update_check": UPDATE_CHECK, "beta": BETA,
            "cap_gb": CAP_GB, "cap_count": CAP_COUNT, "cap_day": CAP_DAY,
            "hosts": ", ".join(sorted(EXTRA_HOSTS)), "host_name": HOST_NAME,
            "fixed": sorted(ENV_FIXED), "data_dir": str(DATA_DIR), "in_docker": Path("/.dockerenv").exists(),
            "version": __version__}


def probe(conn):
    """Try a qBittorrent address and login: {"result": "ok" | "login" | "banned" | "cert" | "down", "version"}.
    One login at most, so a wrong password doesn't count towards qBittorrent's ban."""
    q = QBT(conn)
    try:
        if q.can_login:
            q.login()
        return {"result": "ok", "version": q._open(q.url + "/api/v2/app/version", 8).decode()[:40]}
    except PermissionError:
        return {"result": "banned" if q.banned else "login"}
    except urllib.error.HTTPError as e:
        if e.code == 403:
            try:
                if b"banned" in e.read().lower():
                    return {"result": "banned"}
            except OSError:
                pass
        return {"result": "login" if e.code in (401, 403) else "down", "code": e.code}
    except urllib.error.URLError as e:
        if "CERTIFICATE" in str(e.reason).upper():
            return {"result": "cert"}
        return {"result": "down"}
    except (OSError, ValueError):
        return {"result": "down"}


def probe_qbt(url, login):
    """The settings page's test, with its QBT_* login."""
    return probe({**env_conn(), "url": url, "key": login.get("QBT_API_KEY", ""), "user": login.get("QBT_USER", ""),
                  "pass": login.get("QBT_PASS", "")})


def login_from(body, keep_saved=True):
    """The login the settings page asks for. An empty key or password keeps the saved one, unless
    `keep_saved` is False: another device asked for a new qBittorrent address, and a saved key or password
    must not be sent to an address it wasn't saved for."""
    kind = body.get("login")
    if not keep_saved and kind in ("key", "user") and not (body.get("key") if kind == "key" else body.get("pass")):
        raise ValueError("For a new qBittorrent address, enter the " + ("API key" if kind == "key" else "password") +
                         " again: a saved one is only sent to the address it was saved for.")
    if kind == "key":
        key = (body.get("key") or "").strip() or os.environ.get("QBT_API_KEY", "")
        if not key:
            raise ValueError("Enter the API key from qBittorrent (Options → Web UI → API key).")
        return {"QBT_API_KEY": key}
    if kind == "user":
        user = (body.get("user") or "").strip()
        if not user:
            raise ValueError("Enter the qBittorrent user name.")
        pw = body.get("pass") or ""
        if not pw and user == os.environ.get("QBT_USER"):
            pw = os.environ.get("QBT_PASS", "")
        return {"QBT_USER": user, "QBT_PASS": pw}
    if kind == "none":
        return {}
    raise ValueError("unknown login type")


def check_url(url):
    u = urllib.parse.urlparse((url or "").strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError("The qBittorrent address should look like http://localhost:8080")
    return url.strip().rstrip("/")


# ---------------------------------------------------------------- instances (several qBittorrents)
# Instance 1 is the qBittorrent from the settings above and records into stats.db, as always. Every added instance
# records into its own file (stats-2.db …) with the same tables, so stats.db is never rewritten. instances.json
# (readable only by you) keeps the added ones, with their logins, and the names and colours of all.
# Removing an instance only stops it recording: its file stays and keeps counting in "All". Up to MAX_INSTANCES
# files, the most SQLite opens together for the combined view.
INSTANCES_FILE = DATA_DIR / "instances.json"
MAX_INSTANCES = 10
INSTANCE_COLORS = ["#257de0", "#e8702a", "#12a37f", "#7a5ae0", "#d6457f", "#b58b00", "#1597b5", "#8c6a46",
                   "#5f6f80", "#c43d3d"]
INST_LOCK = threading.Lock()
INSTANCE_LISTENERS = []   # called after any change (the collectors start and stop with it)


def default_instance_name():
    if IS_MAC:
        try:
            n = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=5).stdout.strip()
            if n:
                return " ".join(n.split())[:40]
        except Exception:
            pass
    if Path("/.dockerenv").exists():
        return "qBittorrent"
    n = (socket.gethostname() or platform.node() or "").split(".")[0]
    return n[:1].upper() + n[1:40] if n else "This computer"


def _read_inst_file():
    try:
        d = json.loads(INSTANCES_FILE.read_text())
        return d if isinstance(d, dict) and isinstance(d.get("instances"), list) else {"instances": []}
    except (OSError, ValueError):
        return {"instances": []}


def _write_inst_file(d):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INSTANCES_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, INSTANCES_FILE)


def instances():
    """Every instance, recording or removed, instance 1 first: {id, name, color, db, active, removed, conn …}."""
    saved = {i.get("id"): i for i in _read_inst_file()["instances"] if isinstance(i, dict)}
    one = saved.get(1) or {}
    out = [{"id": 1, "name": one.get("name") or default_instance_name(), "color": one.get("color") or INSTANCE_COLORS[0],
            "db": "stats.db", "active": True, "removed": None, "added": one.get("added"), "conn": env_conn()}]
    for i in sorted((v for k, v in saved.items() if isinstance(k, int) and k > 1), key=lambda v: v["id"]):
        conn = {k: i.get(k, "") for k in ("url", "key", "user", "pass", "basic_user", "basic_pass")}
        conn["insecure"] = bool(i.get("insecure"))
        out.append({"id": i["id"], "name": i.get("name") or f"qBittorrent {i['id']}",
                    "color": i.get("color") or INSTANCE_COLORS[(i["id"] - 1) % len(INSTANCE_COLORS)],
                    "db": f"stats-{i['id']}.db", "active": bool(i.get("active", True)), "removed": i.get("removed"),
                    "added": i.get("added"), "conn": conn})
    return out


def instance(iid):
    for i in instances():
        if i["id"] == iid:
            return i
    raise ValueError("There's no such qBittorrent instance.")


def instance_public(i, full=False):
    """What the page may see: never a key or password, and the address only where settings can be changed."""
    out = {k: i[k] for k in ("id", "name", "color", "active", "removed", "added")}
    st = INST_STATE.get(i["id"])
    out["recording"] = i["id"] in RUNNING
    out["ok"] = bool(st and st.get("last_ok") and not st.get("error"))
    if full:
        out["error"] = st.get("error") if st else None
        c = i["conn"]
        out.update(url=c["url"], login="key" if c.get("key") else "user" if c.get("user") else "none",
                   user=c.get("user", ""), basic=bool(c.get("basic_user")), basic_user=c.get("basic_user", ""),
                   insecure=bool(c.get("insecure")), plain_http=plain_http_warning(c["url"]))
    return out


def plain_http_warning(url):
    """A password sent over plain http to something outside this computer and the home network can be read
    on its way."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "http":
        return False
    host = (u.hostname or "").lower()
    if host in ("localhost",) or host.endswith(".local") or "." not in host and ":" not in host:
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_loopback or ip.is_private or ip.is_link_local)
    except ValueError:
        return True   # a name on the internet


def has_stats(path):
    """Worth keeping: some upload or download recorded, or recording for over an hour. A just-added instance
    that's removed again (a typo, the wrong one) leaves nothing behind."""
    if not path.exists():
        return False
    try:
        con = sqlite3.connect(path, timeout=30)
        traffic = con.execute("SELECT COALESCE(SUM(up + down), 0) FROM torrent_hour").fetchone()[0]
        since = con.execute("SELECT value FROM meta WHERE key = 'since'").fetchone()
        con.close()
        return traffic > 0 or bool(since and time.time() - int(since[0]) > 3600)
    except sqlite3.OperationalError:
        return False   # no tables yet: nothing was recorded
    except sqlite3.Error:
        return True    # can't tell: keep it


def conn_from(body, old=None, keep_saved=True):
    """An instance's connection from the page's form. An empty key or password keeps the saved one, but only for
    the same address: a saved secret is never sent to an address it wasn't saved for."""
    url = check_url(body.get("url"))
    old = old or {}
    same = keep_saved and old.get("url") == url
    kind = body.get("login")
    c = {"url": url, "key": "", "user": "", "pass": "", "insecure": bool(body.get("insecure"))}
    if kind == "key":
        c["key"] = (body.get("key") or "").strip() or (old.get("key", "") if same else "")
        if not c["key"]:
            raise ValueError("Enter the API key from qBittorrent (Options → Web UI → API key).")
    elif kind == "user":
        c["user"] = (body.get("user") or "").strip()
        if not c["user"]:
            raise ValueError("Enter the qBittorrent user name.")
        c["pass"] = body.get("pass") or (old.get("pass", "") if same and c["user"] == old.get("user") else "")
        if not c["pass"]:
            raise ValueError("Enter the qBittorrent password.")
    elif kind != "none":
        raise ValueError("unknown login type")
    c["basic_user"] = (body.get("basic_user") or "").strip()
    c["basic_pass"] = body.get("basic_pass") or (old.get("basic_pass", "") if same and c["basic_user"] == old.get("basic_user") else "")
    if c["basic_user"] and c["key"]:
        raise ValueError("An API key and a login in front of the Web UI can't be used together (both use the same "
                         "header); sign in with the qBittorrent user name and password instead.")
    return c


def _name(body, default):
    n = " ".join(str(body.get("name") or "").split())[:40]
    return n or default


def _color(body, default):
    c = str(body.get("color") or "")
    return c if c in INSTANCE_COLORS or re.fullmatch(r"#[0-9a-fA-F]{6}", c) else default


def _changed():
    for f in INSTANCE_LISTENERS:
        try:
            f()
        except Exception as e:
            log("instances: couldn't apply the change:", e)


def instance_test(body, local=True):
    old = instance(int(body["id"]))["conn"] if body.get("id") else None
    c = conn_from(body, old, local)
    return {**probe(c), "plain_http": plain_http_warning(c["url"])}


def instance_add(body, local=True):
    c = conn_from(body, None, local)
    with INST_LOCK:
        all_ = instances()
        if len(all_) >= MAX_INSTANCES:
            raise ValueError(f"qbt-stats keeps up to {MAX_INSTANCES} instances, including removed ones that still "
                             "have statistics. Delete the statistics of one you don't need any more first.")
        norm = lambda u: u.rstrip("/").lower()
        if any(norm(i["conn"]["url"]) == norm(c["url"]) for i in all_):
            raise ValueError("This qBittorrent is already added.")
        p = probe(c)
        if p["result"] != "ok":
            raise ValueError({"login": "qBittorrent didn't accept the login.", "banned": "qBittorrent has blocked "
                              "this computer for a while after failed logins; try again later.",
                              "cert": "The address's certificate isn't trusted. If it's your own seedbox with a "
                              "self-signed certificate, tick “Trust its certificate”.",
                              }.get(p["result"], "qBittorrent didn't answer at this address."))
        d = _read_inst_file()
        iid = max(i["id"] for i in all_) + 1
        used = {i["color"] for i in all_}
        color = next((x for x in INSTANCE_COLORS if x not in used), INSTANCE_COLORS[(iid - 1) % len(INSTANCE_COLORS)])
        host = urllib.parse.urlparse(c["url"]).hostname or "qBittorrent"
        entry = {"id": iid, "name": _name(body, host), "color": _color(body, color), "active": True, "removed": None,
                 "added": int(time.time()), **c}
        stale = DATA_DIR / f"stats-{iid}.db"   # left over from a deleted instance with this number: start clean
        if stale.exists():
            _set_aside(stale)
        d["instances"].append(entry)
        _write_inst_file(d)
    log(f"instances: added {entry['name']} ({c['url']})")
    _changed()
    return instance_public(instance(iid), True)


def instance_update(body, local=True):
    """Rename, recolour, or (instances 2 and up) change the address or login."""
    iid = int(body["id"])
    with INST_LOCK:
        cur = instance(iid)
        d = _read_inst_file()
        e = next((i for i in d["instances"] if i.get("id") == iid), None)
        if e is None:
            e = {"id": iid}
            d["instances"].append(e)
        e["name"] = _name(body, cur["name"]) if "name" in body else cur["name"]
        e["color"] = _color(body, cur["color"]) if "color" in body else cur["color"]
        if iid > 1 and body.get("url"):
            c = conn_from(body, cur["conn"], local)
            if c != cur["conn"]:
                if probe(c)["result"] != "ok":
                    raise ValueError("qBittorrent didn't accept this address or login; nothing was changed.")
                e.update(c)
        _write_inst_file(d)
    _changed()
    return instance_public(instance(iid), True)


def instance_remove(body, local=True):
    """Stop recording an instance. Its statistics stay and keep counting; one that never recorded anything is
    removed completely."""
    iid = int(body["id"])
    if iid == 1:
        raise ValueError("The first instance can't be removed; change its address in the settings instead.")
    with INST_LOCK:
        cur = instance(iid)
        d = _read_inst_file()
        path = DATA_DIR / cur["db"]
        if has_stats(path):
            for e in d["instances"]:
                if e.get("id") == iid:
                    e.update(active=False, removed=int(time.time()))
            gone = False
        else:
            d["instances"] = [e for e in d["instances"] if e.get("id") != iid]
            gone = True
        _write_inst_file(d)
    if gone:
        _changed()   # the collector lets go of the file first
        for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            try:
                f.unlink()
            except FileNotFoundError:
                pass
    else:
        _changed()
    log(f"instances: removed {cur['name']}" + (" (it had no statistics)" if gone else "; its statistics stay"))
    return {"removed": iid, "deleted": gone}


def instance_reconnect(body, local=True):
    iid = int(body["id"])
    with INST_LOCK:
        d = _read_inst_file()
        for e in d["instances"]:
            if e.get("id") == iid:
                e.update(active=True, removed=None)
        _write_inst_file(d)
    _changed()
    return instance_public(instance(iid), True)


def _set_aside(path):
    """Never delete statistics outright: move the file to deleted/ in the data folder."""
    dest = DATA_DIR / "deleted"
    dest.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if f.exists():
            os.replace(f, dest / f"{path.stem}-{stamp}{f.name[len(path.stem):]}")   # stats-2-<time>.db(-wal)


def instance_delete(body, local=True):
    """Delete a removed instance's statistics: they no longer count in "All". The file is moved to deleted/ in
    the data folder, so a mistake can still be undone by hand. Needs its name typed as confirmation."""
    iid = int(body["id"])
    if iid == 1:
        raise ValueError("The first instance's statistics can't be deleted here.")
    with INST_LOCK:
        cur = instance(iid)
        if cur["active"]:
            raise ValueError("Remove the instance first.")
        if (body.get("confirm") or "").strip() != cur["name"]:
            raise ValueError(f"Type the instance's name, {cur['name']}, to confirm.")
        d = _read_inst_file()
        d["instances"] = [e for e in d["instances"] if e.get("id") != iid]
        _write_inst_file(d)
    _changed()
    _set_aside(DATA_DIR / cur["db"])
    log(f"instances: deleted the statistics of {cur['name']}")
    return {"deleted": iid}


def test_settings(body, local=True):
    url = check_url(body.get("qbt_url"))
    return probe_qbt(url, login_from(body, local or url == QBT_URL))


def save_settings(body, local=True):
    """Write settings.json (readable only by you) and restart with it. Settings fixed by environment
    variables stay as they are. From another device (`local` False) a few can't change: whether other devices
    may open the page or change the settings, so it can't lock itself out or hand the settings to others."""
    cfg = read_settings_file()
    new = {"QBT_URL": check_url(body.get("qbt_url"))}
    port = int(body.get("port") or PORT)
    if not 1024 <= port <= 65535:
        raise ValueError("Choose a port between 1024 and 65535.")
    if port != PORT:
        with socket.socket() as sk:
            try:
                sk.bind(("0.0.0.0" if LAN else "127.0.0.1", port))
            except OSError:
                raise ValueError(f"Port {port} is used by another program.")
    new["QBT_STATS_PORT"] = port
    for k, f in (("QBT_STATS_LAN", "lan"), ("QBT_STATS_NOTIFY", "notify"), ("QBT_STATS_ALERTS", "alerts"),
                 ("QBT_STATS_REMOTE_SETTINGS", "remote_settings"), ("QBT_STATS_UPDATE_CHECK", "update_check"),
                 ("QBT_STATS_BETA", "beta")):
        new[k] = "1" if body.get(f) else "0"
    if body.get("cap_gb") is not None:
        try:
            cap = float(body.get("cap_gb") or 0)
            day = int(body.get("cap_day") or 1)
        except (TypeError, ValueError):
            raise ValueError("The data cap should be a number of GB.") from None
        if cap < 0 or not 1 <= day <= 28 or body.get("cap_count") not in ("up", "down", "both"):
            raise ValueError("Check the data cap: a number of GB, what it counts, and a day from 1 to 28.")
        new.update(QBT_STATS_CAP_GB=f"{cap:g}", QBT_STATS_CAP_COUNT=body["cap_count"], QBT_STATS_CAP_DAY=str(day))
    if body.get("hosts") is not None:
        new["QBT_STATS_HOSTS"] = ",".join(parse_hosts(body["hosts"]))
    if not local:
        new["QBT_STATS_LAN"] = "1" if LAN else "0"
        new["QBT_STATS_REMOTE_SETTINGS"] = "1" if REMOTE_SETTINGS else "0"
        new["QBT_STATS_HOSTS"] = ",".join(sorted(EXTRA_HOSTS))
    if body.get("login") is not None:
        login = login_from(body, local or new["QBT_URL"] == QBT_URL)
        for k in LOGIN_KEYS:
            cfg.pop(k, None)
        new.update(login)
    for k, v in new.items():
        if k not in ENV_FIXED:
            cfg[k] = v
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)
    new_port = PORT if "QBT_STATS_PORT" in ENV_FIXED else port
    threading.Timer(0.5, lambda: (RESTART.set(), SERVER.shutdown())).start()
    log("settings changed on the settings page; restarting")
    return {"saved": True, "port": new_port if PUBLIC_PORT == PORT else PUBLIC_PORT}


# ---------------------------------------------------------------- new versions
# One request to GitHub's API for the newest release: when the settings' button asks, and once a day unless
# QBT_STATS_UPDATE_CHECK=0. Nothing else is sent; the answer is kept in memory.
# Betas (0.6.0-beta.1 …) are GitHub pre-releases. GitHub's "latest" release is never a pre-release, so only copies
# with QBT_STATS_BETA=1 ask for the list of releases and see them; versions before 0.5.1 only ever ask for "latest".
RELEASES_API = "https://api.github.com/repos/Mrgabriel88/qbt-stats/releases/latest"
RELEASES_LIST_API = "https://api.github.com/repos/Mrgabriel88/qbt-stats/releases?per_page=20"
RELEASE = {"at": 0, "info": None, "error": None, "beta": None}


def version_tuple(v):
    """Comparable versions: 0.5.1 < 0.6.0-beta.1 < 0.6.0-beta.2 < 0.6.0."""
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?", v or "")
    if not m:
        return (0, 0, 0, 0, 0)
    a, b, c, beta = m.groups()
    return (int(a), int(b), int(c), 0, int(beta)) if beta else (int(a), int(b), int(c), 1, 0)


def is_beta(v):
    return "-beta." in (v or "")


def betas_wanted():
    """Homebrew has no betas, so a Homebrew copy only ever gets full releases."""
    return BETA and install_kind() != "homebrew"


def _release_info(j):
    return {"version": j["tag_name"].lstrip("v"), "url": j.get("html_url"), "beta": bool(j.get("prerelease")),
            "published": j.get("published_at"), "notes": (j.get("body") or "").strip()[:20000],
            "assets": {a["name"]: a["browser_download_url"] for a in j.get("assets") or []
                       if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")}}


def pick_release(j, beta):
    """The release to offer from GitHub's answer: `j` is one release ("latest") or, with betas, a list of them."""
    if not beta:
        if not isinstance(j, dict) or j.get("prerelease") or j.get("draft") \
                or not VERSION_RE.match(str(j.get("tag_name", "")).lstrip("v")) or is_beta(j.get("tag_name")):
            raise ValueError("The newest release has an unexpected version name, so it was ignored.")
        return _release_info(j)
    ok = [r for r in (j if isinstance(j, list) else []) if isinstance(r, dict) and not r.get("draft")
          and VERSION_RE.match(str(r.get("tag_name", "")).lstrip("v"))
          and bool(r.get("prerelease")) == is_beta(r.get("tag_name"))]   # a beta must be a pre-release, and back
    if not ok:
        raise ValueError("GitHub listed no release with a version name qbt-stats expects.")
    return _release_info(max(ok, key=lambda r: version_tuple(r["tag_name"])))


def install_kind():
    """How this copy was installed, for the update instructions."""
    if Path("/.dockerenv").exists():
        return "docker"
    if "/Cellar/" in str(HERE.resolve()) or "/homebrew/" in str(HERE.resolve()).lower():
        return "homebrew"
    if (HERE / ".git").exists():
        return "git"
    return "installer"


def check_release(max_age):
    """The newest release, fetched again when the last answer is older than `max_age` seconds."""
    beta = betas_wanted()
    if time.time() - RELEASE["at"] > max_age or RELEASE["beta"] != beta:
        RELEASE["at"], RELEASE["beta"] = time.time(), beta
        try:
            req = urllib.request.Request(RELEASES_LIST_API if beta else RELEASES_API,
                                         headers={"User-Agent": f"qbt-stats/{__version__}",
                                                  "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=10) as r:
                j = json.loads(r.read())
            RELEASE["info"] = pick_release(j, beta)
            RELEASE["error"] = None
        except Exception as e:
            RELEASE["error"] = "GitHub couldn't be reached" if isinstance(e, (OSError, urllib.error.URLError)) else str(e)
    info = RELEASE["info"]
    return {"current": __version__, "kind": install_kind(), "checked": int(RELEASE["at"]) or None, "beta": beta,
            "error": RELEASE["error"], "latest": info,
            "newer": bool(info and version_tuple(info["version"]) > version_tuple(__version__)),
            "can_install": can_self_update() and bool(RELEASE_KEY and info and
                                                      {"SHA256SUMS", "SHA256SUMS.sig"} <= set(info.get("assets") or {})),
            "install": update_status()}


# ---------------------------------------------------------------- update from inside the app (installer installs)
# Only on a click, and only from this project's GitHub releases. Step by step, and nothing changes until the new
# version has proven it starts:
#   1. download the release's .tar.gz and its SHA256SUMS, and check the download against it;
#   2. unpack only the program files the new install.py lists (by name, nothing outside this folder);
#   3. dry run: start the new version on a spare port with an empty data folder; it must answer with its version;
#   4. back up the current program files (update/previous) and the statistics (update/stats-before-<v>.db);
#   5. put the new files in place and restart: this (old) program starts the new one on the real port and waits
#      for it to answer. If it does, the new version takes over; if not, the old files go back and the old
#      version starts again, and the settings say why.
# Settings, statistics and lists are never touched.
RELEASE_DL = "https://github.com/Mrgabriel88/qbt-stats/releases/download/"
# GitHub sends release downloads on to its file servers; a redirect anywhere else is refused
RELEASE_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}(-beta\.\d{1,3})?$")
# The key releases are signed with (scripts/sign_release.py). It never leaves the maintainer's computer, so someone
# who gets into the GitHub account or the release workflow still can't publish an update that installs.
RELEASE_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBgDMtZ072hOthNnISclQwAy5uczY+HUtVK50IKvfBzy qbt-stats release signing"
RELEASE_SIG_NAMESPACE = "qbt-stats-release"
UPDATE_DIR = DATA_DIR / "update"
UPDATE = {"state": "idle", "message": "", "to": None}   # idle, downloading, verifying, testing, installing, restarting, failed
UPDATE_LOCK = threading.Lock()
UPDATE_RESTART = threading.Event()
PAUSED = threading.Event()        # set while an update hands over: the collector and sampler stop recording
COLLECT_LOCK = threading.Lock()   # held while the collector writes, so a handover waits for it to finish


def can_self_update():
    return install_kind() == "installer" and os.access(HERE, os.W_OK)


def update_status():
    try:
        last = json.loads((UPDATE_DIR / "result.json").read_text())
    except (OSError, ValueError):
        last = None
    return {**UPDATE, "current": __version__, "last": last}


def update_step(state, message):
    UPDATE.update(state=state, message=message)
    log("update:", message)


class _GitHubOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        same = u.hostname == urllib.parse.urlsplit(RELEASE_DL).hostname and u.scheme == urllib.parse.urlsplit(RELEASE_DL).scheme
        if not same and (u.scheme != "https" or u.hostname not in RELEASE_HOSTS):
            raise ValueError(f"The download was sent on to {u.hostname}, which isn't GitHub, so it wasn't used.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, limit):
    if not url.startswith(RELEASE_DL):
        raise ValueError("The download isn't from qbt-stats' GitHub releases, so it wasn't used.")
    req = urllib.request.Request(url, headers={"User-Agent": f"qbt-stats/{__version__}"})
    with urllib.request.build_opener(_GitHubOnly).open(req, timeout=60) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The download is much bigger than expected, so it wasn't used.")
    return data


# Ed25519 signature check (RFC 8032), for the release signature. Python has none built in; checking is all it needs.
_P = 2 ** 255 - 19
_L = 2 ** 252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_SQRT_M1 = pow(2, (_P - 1) // 4, _P)


def _ed_x(y, sign):
    if y >= _P:
        return None
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    if x2 == 0:
        return None if sign else 0
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P:
        x = x * _SQRT_M1 % _P
    if (x * x - x2) % _P:
        return None
    return _P - x if (x & 1) != sign else x


def _ed_point(b):
    y = int.from_bytes(b, "little")
    x = _ed_x(y & ((1 << 255) - 1), y >> 255)
    return None if x is None else (x, y & ((1 << 255) - 1), 1, x * (y & ((1 << 255) - 1)) % _P)


def _ed_add(a, b):
    p1 = (a[1] - a[0]) * (b[1] - b[0]) % _P
    p2 = (a[1] + a[0]) * (b[1] + b[0]) % _P
    p3 = 2 * a[3] * b[3] * _D % _P
    p4 = 2 * a[2] * b[2] % _P
    e, f, g, h = p2 - p1, p4 - p3, p4 + p3, p2 + p1
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _ed_mul(n, pt):
    q = (0, 1, 1, 0)
    while n:
        if n & 1:
            q = _ed_add(q, pt)
        pt, n = _ed_add(pt, pt), n >> 1
    return q


_ED_G = _ed_point((4 * pow(5, _P - 2, _P) % _P).to_bytes(32, "little"))


def ed25519_ok(public, message, signature):
    if len(public) != 32 or len(signature) != 64:
        return False
    a, r = _ed_point(public), _ed_point(signature[:32])
    s = int.from_bytes(signature[32:], "little")
    if not a or not r or s >= _L:
        return False
    h = int.from_bytes(hashlib.sha512(signature[:32] + public + message).digest(), "little") % _L
    left, right = _ed_mul(s, _ED_G), _ed_add(r, _ed_mul(h, a))
    return (left[0] * right[2] - right[0] * left[2]) % _P == 0 and (left[1] * right[2] - right[1] * left[2]) % _P == 0


def _ssh_strings(b):
    out = []
    while b:
        n = int.from_bytes(b[:4], "big")
        if len(b) < 4 + n:
            raise ValueError("short")
        out.append(b[4:4 + n])
        b = b[4 + n:]
    return out


def ssh_signature_ok(message, armored, public_key, namespace):
    """Check an `ssh-keygen -Y sign` signature (an Ed25519 key) of `message` against this public key."""
    try:
        lines = [ln.strip() for ln in armored.strip().splitlines()]
        if lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
            return False
        blob = base64.b64decode("".join(lines[1:-1]), validate=True)
        if blob[:6] != b"SSHSIG" or int.from_bytes(blob[6:10], "big") != 1:
            return False
        key, ns, reserved, alg, sig = _ssh_strings(blob[10:])
        if key != base64.b64decode(public_key.split()[1]) or ns != namespace.encode() or alg not in (b"sha512", b"sha256"):
            return False
        (ktype, kraw), (stype, sraw) = _ssh_strings(key), _ssh_strings(sig)
        if ktype != b"ssh-ed25519" or stype != b"ssh-ed25519":
            return False
        signed = b"SSHSIG" + b"".join(len(x).to_bytes(4, "big") + x for x in
                                      (ns, reserved, alg, hashlib.new(alg.decode(), message).digest()))
        return ed25519_ok(kraw, signed, sraw)
    except Exception:
        return False


def release_files(install_py):
    """The program files a release installs: the FILES list in its install.py (read, never run)."""
    for node in ast.parse(install_py).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "FILES" for t in node.targets):
            files = ast.literal_eval(node.value)
            ok = [f for f in files if isinstance(f, str) and f and not f.startswith(("/", "\\"))
                  and ".." not in Path(f).parts and ":" not in f]
            if "qbt_stats.py" in ok and len(ok) == len(files):
                return ok
    return None


def free_port():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


def wait_for_version(port, version, proc, seconds):
    """Wait for qbt-stats on this port to answer with this version; False when it stops or takes too long."""
    end = time.time() + seconds
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/version", headers={"Host": f"localhost:{port}"})
            with urllib.request.urlopen(req, timeout=3) as r:
                if json.loads(r.read()).get("version") == version:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def dry_run(folder, version):
    """Start the new version from `folder` on a spare port with an empty data folder: it must answer."""
    with tempfile.TemporaryDirectory(prefix="qbt-stats-test-") as tmp:
        for name in ("asn.db", "vpn-ipv4.txt", "datacenter-ipv4.txt"):   # saves it downloading the lists again
            if (DATA_DIR / name).exists():
                try:
                    os.link(DATA_DIR / name, Path(tmp) / name)
                except OSError:
                    shutil.copy2(DATA_DIR / name, Path(tmp) / name)
        port = free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("QBT_")}
        env.update(QBT_STATS_DIR=tmp, QBT_STATS_PORT=str(port), QBT_STATS_NOTIFY="0", QBT_STATS_ALERTS="0",
                   QBT_STATS_UPDATE_CHECK="0", QBT_STATS_LAN="0", QBT_URL="http://127.0.0.1:9")
        logf = open(Path(tmp) / "test.log", "w+")
        proc = subprocess.Popen([sys.executable, str(folder / "qbt_stats.py")], env=env, cwd=tmp,
                                stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            ok = wait_for_version(port, version, proc, 60)
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        logf.seek(0)
        tail = logf.read()[-600:].strip()
        logf.close()
        if not ok:
            raise ValueError(f"qbt-stats {version} didn't start in a test run, so nothing was changed." +
                             (f" Its last words: {tail}" if tail else ""))


def start_update():
    with UPDATE_LOCK:
        if UPDATE["state"] not in ("idle", "failed"):
            raise ValueError("An update is already running.")
        if not can_self_update():
            raise ValueError("This copy can't update itself (installed with Homebrew, Docker or git). "
                             "Update it the way it was installed.")
        info = check_release(300)
        if not info["newer"]:
            raise ValueError("You already have the newest version.")
        rel = info["latest"]
        UPDATE.update(state="downloading", message=f"Getting qbt-stats {rel['version']} …", to=rel["version"])
    threading.Thread(target=run_update, args=(rel,), daemon=True, name="update").start()
    return update_status()


def run_update(rel):
    try:
        install_update(rel)
    except Exception as e:
        UPDATE.update(state="failed", message=str(e))
        log("update failed:", e)
        shutil.rmtree(UPDATE_DIR / "new", ignore_errors=True)


def install_update(rel):
    v, assets = rel["version"], rel.get("assets") or {}
    name = f"qbt-stats-{v}"
    if not VERSION_RE.match(v):
        raise ValueError("The release has an unexpected version name, so it wasn't used.")
    if not RELEASE_KEY or "SHA256SUMS" not in assets or "SHA256SUMS.sig" not in assets:
        raise ValueError(f"qbt-stats {v} isn't signed (yet), so it can't be checked. "
                         "Try again later, or update the usual way.")
    if f"{name}.tar.gz" not in assets:
        raise ValueError(f"qbt-stats {v} has no download to update from.")
    update_step("downloading", f"Downloading qbt-stats {v} …")
    data = _download(assets[f"{name}.tar.gz"], 50_000_000)
    sums_raw = _download(assets["SHA256SUMS"], 100_000)
    sig = _download(assets["SHA256SUMS.sig"], 10_000).decode("ascii", "replace")

    update_step("verifying", "Checking the release's signature and the download's checksum …")
    if not ssh_signature_ok(sums_raw, sig, RELEASE_KEY, RELEASE_SIG_NAMESPACE):
        raise ValueError(f"qbt-stats {v} isn't signed with the qbt-stats release key, so it wasn't used. "
                         "If this keeps happening, tell the project on GitHub.")
    sums = sums_raw.decode("utf-8", "replace")
    want = next((ln.split()[0].lower() for ln in sums.splitlines()
                 if ln.split() and ln.split()[-1].lstrip("*") == f"{name}.tar.gz"), None)
    if not want or hashlib.sha256(data).hexdigest() != want:
        raise ValueError("The download doesn't match the release's checksum, so it wasn't used.")
    stage = UPDATE_DIR / "new"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = {m.name: m for m in tar.getmembers() if m.isfile()}
        inst = members.get(f"{name}/install.py")
        files = release_files(tar.extractfile(inst).read().decode()) if inst else None
        if not files:
            raise ValueError(f"qbt-stats {v} doesn't list its program files, so it wasn't installed.")
        for f in files:
            m = members.get(f"{name}/{f}")
            if not m:
                raise ValueError(f"{f} is missing from qbt-stats {v}, so it wasn't installed.")
            (stage / f).parent.mkdir(parents=True, exist_ok=True)
            (stage / f).write_bytes(tar.extractfile(m).read())

    update_step("testing", f"Test run of qbt-stats {v} …")
    dry_run(stage, v)

    update_step("installing", "Backing up and putting the new files in place …")
    back = UPDATE_DIR / "previous"
    shutil.rmtree(back, ignore_errors=True)
    mine = {str(p.relative_to(HERE)) for p in [HERE / "qbt_stats.py", HERE / "dashboard.html", HERE / "world.json",
                                               *(HERE / "static").glob("**/*")] if p.is_file()}
    for f in sorted(mine | set(files)):
        if (HERE / f).is_file():
            (back / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(HERE / f, back / f)
    for old in UPDATE_DIR.glob("stats-before-*.db"):
        old.unlink()
    src, dst = sqlite3.connect(DB_PATH, timeout=30), sqlite3.connect(UPDATE_DIR / f"stats-before-{v}.db")
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    (UPDATE_DIR / "pending.json").write_text(json.dumps({"from": __version__, "to": v, "at": int(time.time()),
                                                          "backup": sorted(mine | set(files))}))
    for f in files:
        (HERE / f).parent.mkdir(parents=True, exist_ok=True)
        tmp = (HERE / f).with_name((HERE / f).name + ".new")
        shutil.copy2(stage / f, tmp)
        os.replace(tmp, HERE / f)
    shutil.rmtree(stage, ignore_errors=True)
    update_step("restarting", f"Starting qbt-stats {v} …")
    threading.Timer(0.5, lambda: (UPDATE_RESTART.set(), RESTART.set(), SERVER.shutdown())).start()


def hand_over():
    """After the web server stopped: start the new version on the real port and keep it if it answers; else
    put the old files back. Either way restart_process() then starts the version that stays."""
    try:
        job = json.loads((UPDATE_DIR / "pending.json").read_text())
    except (OSError, ValueError):
        return
    PAUSED.set()
    with COLLECT_LOCK:   # the old collector finishes what it was writing, then stops
        pass
    env = {k: v for k, v in os.environ.items() if not k.startswith("QBT_") or k in ENV_FIXED}
    proc = subprocess.Popen([sys.executable] + sys.argv, env=env, stdin=subprocess.DEVNULL,
                            stdout=sys.stdout, stderr=sys.stderr)
    ok = wait_for_version(PORT, job["to"], proc, 90)
    proc.terminate()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()
    result = {"from": job["from"], "to": job["to"], "at": int(time.time()), "ok": ok}
    if not ok:
        back = UPDATE_DIR / "previous"
        for f in job.get("backup", []):
            if (back / f).is_file():
                tmp = (HERE / f).with_name((HERE / f).name + ".old")
                shutil.copy2(back / f, tmp)
                os.replace(tmp, HERE / f)
        result["error"] = f"qbt-stats {job['to']} didn't answer after the restart, so {job['from']} was put back."
        log("update:", result["error"])
    else:
        log(f"update: qbt-stats {job['to']} answers; it takes over")
    (UPDATE_DIR / "result.json").write_text(json.dumps(result))
    (UPDATE_DIR / "pending.json").unlink(missing_ok=True)


# ---------------------------------------------------------------- data cap
def cap_status(con):
    """The month of the data cap so far: what it counts, used, the forecast for the whole month. None without a cap."""
    if CAP_GB <= 0:
        return None
    now = time.time()
    lt = time.localtime(now)
    y, m = lt.tm_year, lt.tm_mon - (1 if lt.tm_mday < CAP_DAY else 0)
    start = int(time.mktime((y, m, CAP_DAY, 0, 0, 0, 0, 0, -1)))
    end = int(time.mktime((y, m + 1, CAP_DAY, 0, 0, 0, 0, 0, -1)))
    up, down = con.execute("SELECT SUM(up), SUM(down) FROM torrent_hour WHERE hour >= ?", (start,)).fetchone()
    used = {"up": up or 0, "down": down or 0, "both": (up or 0) + (down or 0)}[CAP_COUNT]
    elapsed = now - start
    return {"limit": CAP_GB * 1e9, "count": CAP_COUNT, "day": CAP_DAY, "start": start, "end": end, "used": used,
            "forecast": used / elapsed * (end - start) if elapsed >= 86400 else None}


def cap_watch(con, store=None):
    """Notify once a month at 80% and at 100% of the data cap. `con` reads the traffic (All: every instance's,
    since one connection counts against one cap); `store` (stats.db) remembers what was announced."""
    c = cap_status(con)
    if not c or not ALERTS:
        return
    store = store or con
    level = 100 if c["used"] >= c["limit"] else 80 if c["used"] >= 0.8 * c["limit"] else 0
    seen = meta_get(store, "cap_alert", "0:0").split(":")
    done = int(seen[1]) if seen[0] == str(c["start"]) else 0
    if level > done:
        meta_set(store, "cap_alert", f"{c['start']}:{level}")
        store.commit()
        what = {"up": "upload", "down": "download", "both": "traffic"}[c["count"]]
        notify(f"Data cap: {level}% used" if level < 100 else "Data cap reached",
               f"{c['used'] / 1e9:,.0f} GB of {CAP_GB:,.0f} GB {what} this month." +
               (" Consider an upload limit until it starts again." if level < 100 else
                " Set an upload limit or pause torrents to stay within it."))


# ---------------------------------------------------------------- /metrics (Prometheus, Grafana, Home Assistant)
def metrics():
    """Current values in Prometheus' text format. Counters are totals since recording began."""
    con = db()
    up, down = con.execute("SELECT SUM(up), SUM(down) FROM torrent_hour").fetchone()
    torrents = con.execute("SELECT COUNT(*) FROM torrents").fetchone()[0]
    disk = con.execute("SELECT free, total FROM disk_hour ORDER BY hour DESC LIMIT 1").fetchone()
    cap = cap_status(con)
    con.close()
    lasts = [(sm.last, sm.connected) for sm in view_samplers() if sm.last and time.time() - sm.last[0] < 30]
    fresh = bool(lasts)
    last = (0, sum(x[0][1] for x in lasts), sum(x[0][2] for x in lasts), sum(x[0][3] for x in lasts)) if lasts else None
    peers_now = sum(x[1] for x in lasts)
    rows = [
        ("qbt_stats_up", "gauge", "1 if qBittorrent answered in the last 30 seconds", int(fresh)),
        ("qbt_stats_upload_speed_bytes", "gauge", "Upload speed now, bytes per second", last[1] if fresh else 0),
        ("qbt_stats_download_speed_bytes", "gauge", "Download speed now, bytes per second", last[2] if fresh else 0),
        ("qbt_stats_upload_limit_bytes", "gauge", "Global upload limit, bytes per second (0 = none)", last[3] if fresh else 0),
        ("qbt_stats_peers_connected", "gauge", "Connected peers", peers_now if fresh else 0),
        ("qbt_stats_uploaded_bytes_total", "counter", "Uploaded since recording began", up or 0),
        ("qbt_stats_downloaded_bytes_total", "counter", "Downloaded since recording began", down or 0),
        ("qbt_stats_torrents", "gauge", "Torrents in qBittorrent", torrents),
    ]
    if disk and disk[0] is not None:
        rows += [("qbt_stats_disk_free_bytes", "gauge", "Free space on the download disk", disk[0]),
                 ("qbt_stats_disk_size_bytes", "gauge", "Size of the download disk", disk[1] or 0)]
    if cap:
        rows += [("qbt_stats_data_cap_bytes", "gauge", "Monthly data cap", cap["limit"]),
                 ("qbt_stats_data_cap_used_bytes", "gauge", "Used of the data cap this month", cap["used"])]
    out = []
    for name, kind, text, value in rows:
        out += [f"# HELP {name} {text}", f"# TYPE {name} {kind}", f"{name} {float(value):.0f}"]
    out += ['# HELP qbt_stats_info qbt-stats version', '# TYPE qbt_stats_info gauge', f'qbt_stats_info{{version="{__version__}"}} 1']
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- ratio goals and followed trackers
# library.json: {"goals": {"default": 2.0, "cats": {"Linux": 5}}, "trackers": ["seedpool.org", ...] or null,
# "reached": [hashes already announced]}. trackers null = the trackers of private torrents.
LIBRARY_FILE = DATA_DIR / "library.json"


def read_library():
    try:
        lib = json.loads(LIBRARY_FILE.read_text())
    except (OSError, ValueError):
        lib = {}
    g = lib.get("goals") or {}
    lib["goals"] = {"default": float(g.get("default") or 0), "cats": {k: float(v) for k, v in (g.get("cats") or {}).items() if v}}
    lib.setdefault("trackers", None)
    lib.setdefault("reached", [])
    return lib


def write_library(lib):
    tmp = LIBRARY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(lib, indent=2))
    os.replace(tmp, LIBRARY_FILE)


def goal_of(lib, cat):
    return lib["goals"]["cats"].get(cat or "", lib["goals"]["default"])


def library_change(body):
    """{"goals": {"default": 2, "cats": {...}}} and/or {"trackers": [...] or null}."""
    lib = read_library()
    if "goals" in body:
        g = body["goals"] or {}
        try:
            goals = {"default": float(g.get("default") or 0),
                     "cats": {str(k)[:200]: float(v) for k, v in (g.get("cats") or {}).items() if v not in (None, "", 0)}}
        except (TypeError, ValueError):
            raise ValueError("A ratio goal should be a number, like 2 or 1.5.") from None
        if goals["default"] < 0 or any(v < 0 or v > 1000 for v in [goals["default"], *goals["cats"].values()]):
            raise ValueError("A ratio goal should be between 0 (none) and 1000.")
        lib["goals"] = goals
        con = db()   # torrents already past their new goal aren't announced again
        lib["reached"] = [h for h, cat, ratio in con.execute("SELECT hash, category, ratio FROM torrents")
                          if goal_of(lib, cat) and (ratio or 0) >= goal_of(lib, cat)]
        con.close()
    if "trackers" in body:
        t = body["trackers"]
        if t is not None and (not isinstance(t, list) or not all(isinstance(x, str) for x in t)):
            raise ValueError("trackers should be a list of tracker names, or null")
        lib["trackers"] = None if t is None else sorted({x.strip()[:200] for x in t if x.strip()})
    write_library(lib)
    return {"goals": lib["goals"], "trackers": lib["trackers"]}


def goals_watch(con):
    """Announce torrents that reached their ratio goal, once each."""
    lib = read_library()
    if not (lib["goals"]["default"] or lib["goals"]["cats"]):
        return
    seen = set(lib["reached"])
    new = [(h, name) for h, name, cat, ratio in con.execute("SELECT hash, name, category, ratio FROM torrents")
           if h not in seen and goal_of(lib, cat) and (ratio or 0) >= goal_of(lib, cat)]
    if not new:
        return
    lib["reached"] = sorted(seen | {h for h, _ in new})
    write_library(lib)
    names = ", ".join(n for _, n in new[:3]) + (f" and {len(new) - 3} more" if len(new) > 3 else "")
    notify("Ratio goal reached", f"{names} reached {'its' if len(new) == 1 else 'their'} ratio goal.")


def update_badge():
    """The newer version for the page's header, from the daily check (never fetches)."""
    info = RELEASE["info"]
    return info["version"] if UPDATE_CHECK and info and version_tuple(info["version"]) > version_tuple(__version__) else None


def restart_process():
    """Start again with the new settings: the same program, the same arguments."""
    for k in [k for k in os.environ if k.startswith("QBT_") and k not in ENV_FIXED]:
        del os.environ[k]   # loaded from the old settings.json: the new copy reads the file again
    args = [sys.executable] + sys.argv
    if IS_WIN:   # Windows has no real exec: start a new copy, then leave
        subprocess.Popen(args, stdout=sys.stdout, stderr=sys.stderr, close_fds=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os._exit(0)
    os.execv(sys.executable, args)


# ---------------------------------------------------------------- blocking (settings page, this computer only)
# Countries and providers (ASNs) become an IP filter file that qBittorrent loads: their address ranges from the
# ISP database, plus the ranges of any blocklist file qBittorrent already used (kept and merged, never lost).
# Single IP addresses go into qBittorrent's own list of banned IPs, next to any already there.
BLOCKS_FILE = DATA_DIR / "blocks.json"
FILTER_NAMES = ("ipfilter-a.dat", "ipfilter-b.dat")   # alternated, so qBittorrent sees a new path and reloads
BLOCK_LOCK = threading.Lock()


def _ip_text(packed):
    a = ipaddress.IPv6Address(packed)
    return str(a.ipv4_mapped) if a.ipv4_mapped else str(a)


def read_blocks():
    try:
        b = json.loads(BLOCKS_FILE.read_text())
    except (OSError, ValueError):
        b = {}
    b.setdefault("countries", [])
    b.setdefault("asns", [])
    return b


def write_blocks(b):
    tmp = BLOCKS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(b, indent=2))
    os.replace(tmp, BLOCKS_FILE)


def filter_file_ok():
    """qBittorrent has to be able to read the file qbt-stats writes: same computer, not inside Docker."""
    host = (urllib.parse.urlparse(QBT_URL).hostname or "").lower()
    if Path("/.dockerenv").exists():
        return False, "qbt-stats runs in Docker, so qBittorrent can't read the filter file it would write."
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False, "qBittorrent runs on another computer, so it can't read the filter file qbt-stats would write."
    return True, ""


def ours(path):
    return bool(path) and Path(path).name in FILTER_NAMES and Path(path).parent == DATA_DIR


def norm_desc(d):
    """A blocklist entry's description, as it's grouped and matched ("Israel")."""
    return re.sub(r"\s+", " ", d or "").strip()[:60]


def _ip_norm(x):
    """Blocklists often pad IPv4 addresses with zeros (001.002.003.004)."""
    x = x.strip()
    if "." in x and ":" not in x:
        x = ".".join(str(int(o)) for o in x.split("."))
    return str(ipaddress.ip_address(x))


def parse_blocklist(path):
    """Ranges from an eMule .dat or PeerGuardian .p2p blocklist: [(start, end, description)]."""
    out, p = [], Path(path)
    if p.suffix.lower() == ".p2b":
        raise ValueError("the .p2b format can't be merged; use a .dat or .p2p version of the list")
    p2p = re.compile(r"^(.*):\s*([0-9a-fA-F.:]+)\s*-\s*([0-9a-fA-F.:]+)\s*$")
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line[0] in "#;/":
                continue
            try:
                if p.suffix.lower() == ".dat" or line.count(",") >= 2:
                    rng, level, *desc = [x.strip() for x in line.split(",")]
                    if int(level or 0) > 127:     # eMule: 128 and up means "allowed"
                        continue
                    a, b = [x.strip() for x in rng.split("-", 1)]
                    out.append((_ip_norm(a), _ip_norm(b), ",".join(desc)))
                else:
                    m = p2p.match(line)
                    if m:
                        out.append((_ip_norm(m[2]), _ip_norm(m[3]), m[1]))
            except ValueError:
                continue
    return out


def build_filter(b):
    """Write the filter file for the blocked countries and providers (plus the kept blocklist). -> path, ranges"""
    asn_db = DATA_DIR / "asn.db"
    if not asn_db.exists():
        raise ValueError("The ISP database isn't downloaded yet. Try again in a minute.")
    con = sqlite3.connect(asn_db)
    clean = lambda s: re.sub(r"[,\r\n]", " ", s)[:80]
    lines, ccs, asns, vpn = [], set(b["countries"]), {int(a) for a in b["asns"]}, bool(b.get("vpn"))
    for start, end, asn, name, cc in con.execute(
            "SELECT r.start, r.end, r.asn, n.name, n.cc FROM ranges r JOIN names n ON n.asn = r.asn"):
        # VPNs as the dashboard recognizes them: the VPN address list below, and providers named like one
        if cc in ccs or asn in asns or (vpn and VPN_WORDS.search(name)):
            why = COUNTRY_NAMES.get(cc, cc.upper()) if cc in ccs else f"AS{asn} {name}" if asn in asns else "VPN"
            lines.append(f"{_ip_text(start)} - {_ip_text(end)} , 000 , qbt-stats: {clean(why)}")
    con.close()
    if vpn and (DATA_DIR / "vpn-ipv4.txt").exists():
        for line in open(DATA_DIR / "vpn-ipv4.txt", encoding="utf-8", errors="ignore"):
            try:
                net = ipaddress.ip_network(line.strip(), strict=False)
            except ValueError:
                continue
            lines.append(f"{net[0]} - {net[-1]} , 000 , qbt-stats: VPN")
    kept, skip = 0, set(b.get("base_skip") or [])
    if b.get("base"):
        try:
            for a, z, desc in parse_blocklist(b["base"]["path"]):
                if norm_desc(desc) in skip:   # taken over by a block made here ("Manage it here")
                    continue
                lines.append(f"{a} - {z} , 000 , {clean(desc) or 'your blocklist'}")
                kept += 1
        except (OSError, ValueError) as e:   # never drop the user's own list without a word
            raise ValueError(f"Your existing blocklist ({b['base']['path']}) couldn't be read, so nothing was "
                             f"changed: {e}")
    name = FILTER_NAMES[1] if b.get("file") == FILTER_NAMES[0] else FILTER_NAMES[0]
    path = DATA_DIR / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for other in FILTER_NAMES:
        if other != name:
            (DATA_DIR / other).unlink(missing_ok=True)
    b["file"] = name
    return path, len(lines) - kept, kept


def apply_blocks(b, qbt):
    """Point qBittorrent at a fresh filter file, or give it back its own settings when nothing is blocked."""
    prefs = qbt.get("app/preferences")
    cur_path, cur_on = prefs.get("ip_filter_path", ""), bool(prefs.get("ip_filter_enabled"))
    if "original" not in b:   # the first time: remember qBittorrent's own filter, to merge it and to restore it
        b["original"] = {"enabled": cur_on, "path": cur_path}
    elif cur_path and not ours(cur_path) and cur_path != (b.get("base") or {}).get("path"):
        b["original"] = {"enabled": cur_on, "path": cur_path}   # changed in qBittorrent since: keep the new one
        b["base_skip"] = []
    orig = b["original"]
    b["base"] = {"path": orig["path"]} if orig["enabled"] and orig["path"] and not ours(orig["path"]) else None
    if not b["base"]:
        b["base_skip"] = []
    if b["countries"] or b["asns"] or b.get("vpn") or b.get("base_skip"):
        ok, why = filter_file_ok()
        if not ok:
            raise ValueError(why)
        path, n, kept = build_filter(b)
        if n + kept:
            qbt.post("app/setPreferences", json=json.dumps({"ip_filter_enabled": True, "ip_filter_path": str(path)}))
        else:   # everything unblocked, and what's left of your own list is nothing: filtering off
            qbt.post("app/setPreferences", json=json.dumps({"ip_filter_enabled": False, "ip_filter_path": orig["path"]}))
            for f in FILTER_NAMES:
                (DATA_DIR / f).unlink(missing_ok=True)
            b.pop("file", None)
        b["ranges"], b["kept"] = n, kept
    else:
        qbt.post("app/setPreferences", json=json.dumps({"ip_filter_enabled": orig["enabled"],
                                                        "ip_filter_path": orig["path"]}))
        for f in FILTER_NAMES:
            (DATA_DIR / f).unlink(missing_ok=True)
        b.pop("file", None)
        b["ranges"], b["kept"] = 0, 0
    b["asn_db_mtime"] = (DATA_DIR / "asn.db").stat().st_mtime if (DATA_DIR / "asn.db").exists() else 0
    b["vpn_mtime"] = (DATA_DIR / "vpn-ipv4.txt").stat().st_mtime if (DATA_DIR / "vpn-ipv4.txt").exists() else 0
    write_blocks(b)


def refresh_blocks(qbt):
    """After the weekly ISP database and VPN list updates the ranges change: write the filter file again."""
    b = read_blocks()
    if not (b["countries"] or b["asns"] or b.get("vpn")) or not (DATA_DIR / "asn.db").exists():
        return
    vpn_list = DATA_DIR / "vpn-ipv4.txt"
    if (DATA_DIR / "asn.db").stat().st_mtime != b.get("asn_db_mtime") or \
            (b.get("vpn") and vpn_list.exists() and vpn_list.stat().st_mtime != b.get("vpn_mtime")):
        with BLOCK_LOCK:
            apply_blocks(b, qbt)
        log("block list rebuilt from the updated ISP database")


def upload_shares(con, dim, keys, days=30):
    """Each key's share of all upload in the last `days` days (what blocking it would have cost)."""
    since = int(time.time()) - days * 86400
    total = con.execute("SELECT SUM(up) FROM dim_hour WHERE dim = ? AND hour >= ?", (dim, since)).fetchone()[0] or 0
    if not keys:
        return {}, total
    q = ",".join("?" * len(keys))
    got = dict(con.execute(f"SELECT key, SUM(up) FROM dim_hour WHERE dim = ? AND hour >= ? AND key IN ({q}) "
                           "GROUP BY key", [dim, since, *keys]).fetchall())
    return {k: (got.get(k) or 0) / total if total else 0 for k in keys}, total


ISP_CC = {"n": -1, "map": {}}


def isp_countries(con):
    """Where each provider seen so far is registered (its ASN's country), for a flag next to its name.
    Worked out again only when new providers turn up."""
    keys = [r[0] for r in con.execute("SELECT key FROM labels WHERE dim = 'isp'") if str(r[0]).isdigit()]
    if len(keys) != ISP_CC["n"]:
        ISP_CC["map"] = {}
        for i in range(0, len(keys), 900):   # SQLite's limit on ? per query
            ISP_CC["map"].update({a: cc.lower() for a, (_, cc) in asn_names(keys[i:i + 900]).items()
                                  if cc and len(cc) == 2 and cc.isalpha()})
        ISP_CC["n"] = len(keys)
    return ISP_CC["map"]


def asn_names(asns):
    if not asns or not (DATA_DIR / "asn.db").exists():
        return {}
    c = sqlite3.connect(DATA_DIR / "asn.db")
    q = ",".join("?" * len(asns))
    out = {str(a): (n.split(" - ", 1)[1] if " - " in n else n, cc)
           for a, n, cc in c.execute(f"SELECT asn, name, cc FROM names WHERE asn IN ({q})", [int(a) for a in asns])}
    c.close()
    return out


BASE_SUMMARY = {}   # (path, mtime) -> what a blocklist of your own blocks


def base_summary(path):
    """What a blocklist qBittorrent already used blocks, grouped by the descriptions in it ("Israel"):
    {"file", "ranges", "groups": [{"name", "cc", "ranges"}], "more"}. Descriptions that are a country's name
    get its code, so the settings can show its flag and what it received of your upload."""
    try:
        key = (path, Path(path).stat().st_mtime)
    except OSError:
        return None
    if key not in BASE_SUMMARY:
        try:
            ranges = parse_blocklist(path)
        except (OSError, ValueError):
            return None
        by_name = {n.lower(): c for c, n in COUNTRY_NAMES.items()}
        counts = {}
        for _, _, desc in ranges:
            d = norm_desc(desc)
            counts[d] = counts.get(d, 0) + 1
        groups = sorted(counts.items(), key=lambda x: -x[1])
        BASE_SUMMARY.clear()
        BASE_SUMMARY[key] = {"file": Path(path).name, "ranges": len(ranges), "more": max(0, len(groups) - 12),
                             "groups": [{"name": d, "cc": by_name.get(d.lower()), "ranges": n} for d, n in groups[:12]]}
    return BASE_SUMMARY[key]


def blocks_state(qbt):
    b = read_blocks()
    ok, why = filter_file_ok()
    con = db()
    csh, _ = upload_shares(con, "country", b["countries"])
    vsh, _ = upload_shares(con, "kind", ["vpn"])
    ash, _ = upload_shares(con, "isp", [str(a) for a in b["asns"]])
    blocked = con.execute("SELECT SUM(n) FROM blocked_hour WHERE hour >= ?", (int(time.time()) - 86400,)).fetchone()[0]
    con.close()
    names = asn_names(b["asns"])
    try:
        prefs = qbt.get("app/preferences")
        ips = [x.strip() for x in (prefs.get("banned_IPs") or "").splitlines() if x.strip()]
        qbt_filter = {"enabled": bool(prefs.get("ip_filter_enabled")), "path": prefs.get("ip_filter_path", "")}
        qbt_error = None
    except Exception as e:
        ips, qbt_filter, qbt_error = [], None, str(e)
    base = (b.get("base") or {}).get("path") if b.get("base") else \
        (qbt_filter["path"] if qbt_filter and qbt_filter["enabled"] and not ours(qbt_filter["path"]) else None)
    summary = base_summary(base) if base else None
    if summary:
        skip = set(b.get("base_skip") or [])
        summary = {**summary, "groups": [g for g in summary["groups"] if g["name"] not in skip],
                   "taken": len(skip & {g["name"] for g in summary["groups"]})}
        ccs = [g["cc"] for g in summary["groups"] if g["cc"]]
        con = db()
        bsh, _ = upload_shares(con, "country", ccs)
        con.close()
        summary = {**summary, "groups": [{**g, "share": bsh.get(g["cc"], 0) if g["cc"] else None} for g in summary["groups"]]}
    return {
        "countries": [{"key": c, "name": COUNTRY_NAMES.get(c, c.upper()), "share": csh.get(c, 0)} for c in b["countries"]],
        "providers": [{"key": str(a), "name": names.get(str(a), ("AS" + str(a), "??"))[0],
                       "cc": names.get(str(a), ("", "??"))[1], "share": ash.get(str(a), 0)} for a in b["asns"]],
        "ips": ips, "file_ok": ok, "why_not": why, "ranges": b.get("ranges", 0), "kept": b.get("kept", 0),
        "base": base, "base_summary": summary, "vpn": bool(b.get("vpn")), "vpn_share": vsh.get("vpn", 0),
        "blocked_24h": blocked or 0, "qbt_error": qbt_error}


def ever_seen(con, dim, keys):
    """The keys that ever had a peer connect or exchange data, since recording began."""
    if not keys:
        return set()
    q = ",".join("?" * len(keys))
    return {r[0] for r in con.execute(f"SELECT key FROM dim_hour WHERE dim = ? AND key IN ({q}) GROUP BY key "
                                      "HAVING SUM(conns) + SUM(up) + SUM(down) > 0", [dim, *keys])}


def block_search(q):
    """Countries or providers to block, with what they received of your upload in the last 30 days, and
    whether they ever connected at all."""
    kind, text = q.get("kind"), (q.get("q") or "").strip().lower()
    con = db()
    if kind == "country":
        cands = [c for c, n in COUNTRY_NAMES.items() if not text or text in n.lower() or text == c]
        sh, _ = upload_shares(con, "country", cands)
        rows = sorted(cands, key=lambda c: (-sh.get(c, 0), COUNTRY_NAMES[c]))[:25]
        seen = ever_seen(con, "country", rows)
        con.close()
        return {"results": [{"key": c, "name": COUNTRY_NAMES[c], "share": sh.get(c, 0), "seen": c in seen}
                            for c in rows]}
    if kind != "isp":
        con.close()
        raise ValueError("kind must be country or isp")
    seen = [r[0] for r in con.execute("SELECT key FROM dim_hour WHERE dim = 'isp' AND hour >= ? GROUP BY key "
                                      "ORDER BY SUM(up) DESC LIMIT 400", (int(time.time()) - 30 * 86400,))]
    found = []
    if (DATA_DIR / "asn.db").exists() and text:
        c = sqlite3.connect(DATA_DIR / "asn.db")
        num = text.removeprefix("as")
        found = [str(r[0]) for r in c.execute("SELECT asn FROM names WHERE lower(name) LIKE ? OR asn = ? LIMIT 200",
                                              (f"%{text}%", int(num) if num.isdigit() else -1))]
        c.close()
    cands = list(dict.fromkeys(([k for k in seen if k in set(found)] if text else seen[:25]) + found))
    cands = [k for k in cands if k.isdigit()]
    sh, _ = upload_shares(con, "isp", cands)
    names = asn_names(cands)
    rows = sorted(cands, key=lambda k: -sh.get(k, 0))[:25]
    met = ever_seen(con, "isp", rows)
    con.close()
    return {"results": [{"key": k, "name": names.get(k, ("AS" + k, "??"))[0], "cc": names.get(k, ("", "??"))[1],
                         "share": sh.get(k, 0), "seen": k in met} for k in rows]}


def adopt_base(qbt):
    """"Manage it here": the countries in your own blocklist become blocks made here, which can be unblocked one by
    one. Their ranges from the list are left out from then on; the rest of the list stays as it is. The file itself
    is never changed."""
    with BLOCK_LOCK:
        b = read_blocks()
        prefs = qbt.get("app/preferences")
        path = (b.get("base") or {}).get("path") if b.get("base") else \
            (prefs.get("ip_filter_path") if prefs.get("ip_filter_enabled") and not ours(prefs.get("ip_filter_path")) else None)
        summary = base_summary(path) if path else None
        if not summary:
            raise ValueError("There's no blocklist of your own to take over.")
        # every group, not only the 12 shown
        by_name = {n.lower(): c for c, n in COUNTRY_NAMES.items()}
        groups = {norm_desc(d) for _, _, d in parse_blocklist(path)}
        done = set(b.get("base_skip") or [])
        found = {d: by_name[d.lower()] for d in groups - done if d.lower() in by_name}
        if not found:
            raise ValueError("Your blocklist has no countries in it that could be managed here.")
        before = json.loads(json.dumps(b))
        for d, cc in found.items():
            if cc not in b["countries"]:
                b["countries"].append(cc)
        b["base_skip"] = sorted(set(b.get("base_skip") or []) | set(found))
        try:
            apply_blocks(b, qbt)
        except Exception:
            write_blocks(before) if BLOCKS_FILE.exists() else None
            raise
    log("block: took over", len(found), "countries from your own blocklist")
    return blocks_state(qbt)


def block_change(body, qbt):
    """{"do": "add" | "remove", "kind": "country" | "isp" | "ip", "key": ...}"""
    do, kind, key = body.get("do"), body.get("kind"), str(body.get("key") or "").strip()
    if do == "adopt":
        return adopt_base(qbt)
    if do not in ("add", "remove"):
        raise ValueError("do must be add, remove or adopt")
    if kind == "ip":
        try:
            ip = str(ipaddress.ip_address(key))
        except ValueError:
            raise ValueError(f"“{key[:60]}” isn't an IP address, like 203.0.113.5.") from None
        prefs = qbt.get("app/preferences")
        ips = [x.strip() for x in (prefs.get("banned_IPs") or "").splitlines() if x.strip()]
        ips = [x for x in ips if x != ip] + ([ip] if do == "add" else [])
        qbt.post("app/setPreferences", json=json.dumps({"banned_IPs": "\n".join(ips)}))
        if do == "add":   # also drop it right now if it's connected
            try:
                qbt.post("transfer/banPeers", peers=f"[{ip}]:1" if ":" in ip else f"{ip}:1")
            except Exception:
                pass
        log("block:", do, "IP")
        return blocks_state(qbt)
    with BLOCK_LOCK:
        b = read_blocks()
        if kind == "vpn":   # all known VPN services: one switch
            before = b.get("vpn", False)
            b["vpn"] = do == "add"
            try:
                apply_blocks(b, qbt)
            except Exception:
                b["vpn"] = before
                raise
            log("block:", do, "VPNs")
            return blocks_state(qbt)
        if kind == "country":
            if key not in COUNTRY_NAMES:
                raise ValueError("unknown country")
            lst = b["countries"]
        elif kind == "isp":
            if not key.removeprefix("AS").isdigit():
                raise ValueError("unknown provider")
            key, lst = int(key.removeprefix("AS")), b["asns"]
        else:
            raise ValueError("kind must be country, isp, vpn or ip")
        if do == "add" and key not in lst:
            lst.append(key)
        if do == "remove" and key in lst:
            lst.remove(key)
        try:
            apply_blocks(b, qbt)
        except Exception:
            if do == "add" and key in lst:   # nothing changed in qBittorrent: don't keep it in the list either
                lst.remove(key)
            raise
    log("block:", do, kind, key)
    return blocks_state(qbt)


SPEED_STEPS = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 2 * 86400, 7 * 86400)
SAMPLER = None


def speed_history(q):
    """Upload and download speed for the last `span` seconds (up to a year), at most ~400 points.
    Up to 15 minutes: every sample (1.5 s apart); up to RAW_KEEP: those samples per 10 seconds. Up to SPEED_MIN_DAYS
    days: per-minute data, else per hour. Each point is the average over the time measured in its bucket, with the
    bucket's peaks; gaps are left out."""
    now = int(time.time())
    span = max(60, min(366 * 86400, int(float(q.get("span") or 300))))
    t0 = now - span
    first = speed_first()
    if span <= RAW_KEEP:
        con = db()
        several = len(view_ids()) > 1
        per = {}   # instance -> {time: sample}: from the database, and those in memory (partly the same ones)
        for r in con.execute(f"SELECT t, up, dl{', inst' if several else ', 0'} FROM speed_raw WHERE t >= ?", (t0,)):
            per.setdefault(r[3], {})[r[0]] = (r[0], r[1], r[2])
        con.close()
        for sm in view_samplers():
            with sm.lock:
                mine = per.setdefault(sm.inst["id"] if several else 0, {})
                mine.update((x[0], x) for x in sm.recent if x[0] >= t0)
        lists = [sorted(d.values()) for d in per.values()]
        if span <= 900:
            raw = combine_raw(lists) if lists else []
            return {"now": now, "span": span, "step": SPEED_EVERY if len(view_ids()) == 1 else 3, "first": first,
                    "points": [{"t": t, "up": u, "down": d} for t, u, d in raw]}
        # 10-second points: the average from each instance's own 10 seconds, added up (exact); the peak from
        # the 3-second slots, as the short view shows them
        step, rows = 10, {}
        for t, u, d in (combine_raw(lists, step) if len(lists) > 1 else lists[0] if lists else []):
            a = rows.setdefault(t - t % step, [0, 0, 0, 0, 0])
            a[0] += 1; a[1] += u; a[2] += d
        for t, u, d in (combine_raw(lists) if lists else []):
            a = rows.get(t - t % step)
            if a:
                a[3] = max(a[3], u); a[4] = max(a[4], d)
        return {"now": now, "span": span, "step": step, "first": first, "points": [
            {"t": b, "up": a[1] / a[0], "down": a[2] / a[0], "up_max": a[3], "down_max": a[4]} for b, a in sorted(rows.items())]}
    step = next((s for s in SPEED_STEPS if span / s <= 400), SPEED_STEPS[-1])
    off = time.localtime(now).tm_gmtoff   # buckets of an hour or more start at local round times
    rows = {}
    con = db()
    if span <= SPEED_MIN_DAYS * 86400:
        src = [tuple(r) for r in con.execute("SELECT minute, secs, up_sum, dl_sum, up_max, dl_max FROM speed_min "
                                             "WHERE minute >= ?", (t0 - t0 % 60,))]
        src += [(k, *v) for k, v in combine_minutes([sm.pending_minutes() for sm in view_samplers()] or [{}]).items()]
    else:
        step = max(step, 3600)
        src = [tuple(r) for r in con.execute("SELECT hour, samples, up_sum, dl_sum, up_max, dl_max FROM speed_hour "
                                             "WHERE hour >= ?", (t0 - t0 % 3600,))]
    con.close()
    for t, secs, us, ds, um, dm in src:
        b = (t + off) - (t + off) % step - off
        a = rows.setdefault(b, [0, 0, 0, 0, 0])
        a[0] += secs or 0
        a[1] += us or 0
        a[2] += ds or 0
        a[3] = max(a[3], um or 0)
        a[4] = max(a[4], dm or 0)
    pts = [{"t": b, "up": a[1] / a[0], "down": a[2] / a[0], "up_max": a[3], "down_max": a[4]}
           for b, a in sorted(rows.items()) if a[0] > 0]
    return {"now": now, "span": span, "step": step, "first": first, "points": pts}


def speed_first():
    """When the speed history begins: the Live chart zooms out no further."""
    con = db()
    h = con.execute("SELECT MIN(hour) FROM speed_hour WHERE samples > 0").fetchone()[0]
    m = con.execute("SELECT MIN(minute) FROM speed_min").fetchone()[0]
    con.close()
    if m is not None and (h is None or m - h < 3600):   # the minutes go back as far: they say it to the minute
        return m
    return h


# ---------------------------------------------------------------- hall of fame
FAME_UNITS = {"day": "%Y-%m-%d", "week": "%Y-W%W", "month": "%Y-%m"}


def fame_period(p):
    """'all', a year ('2026') or a month ('2026-11') -> (the period, its first hour, its end) in local time."""
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?", p or "")
    if not m or not 1 <= int(m[2] or 1) <= 12:
        return "all", 0, 1 << 40
    y, mo = int(m[1]), int(m[2]) if m[2] else None
    ny, nm = (y + 1, 1) if not mo or mo == 12 else (y, mo + 1)
    t = lambda yy, mm: int(time.mktime((yy, mm, 1, 0, 0, 0, 0, 0, -1)))
    return m[0], t(y, mo or 1), t(ny, nm)


def hall_of_fame(q):
    """Top 100 days (or weeks / months) for each record, plus where the current one stands; the top torrents,
    countries and providers; and a recap. All for a period: all time, a year or a month."""
    unit = q.get("unit") if q.get("unit") in FAME_UNITS else "day"
    fmt = FAME_UNITS[unit]
    period, p0, p1 = fame_period(q.get("period"))
    fsql, fargs = torrent_filter(q)
    con = db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    now = int(time.time())
    cur = time.strftime(fmt, time.localtime(now))
    k = f"strftime('{fmt}', hour, 'unixepoch', 'localtime')"
    W = "hour >= ? AND hour < ?"   # every query: inside the period
    P = [p0, p1]

    def rank(sql, args=(), at=None):
        # at: an SQL column with the moment the value happened (for peaks); SQLite takes it from the MAX() row
        rows = [dict(x) for x in con.execute(sql.format(k=k, at=at or "NULL", W=W), P + list(args))]
        rows = [r for r in rows if r["v"]]
        rows.sort(key=lambda r: -r["v"])
        pos = next((i for i, r in enumerate(rows) if r["k"] == cur), None)
        return {"top": rows[:100], "count": len(rows),
                "current": {"rank": pos + 1, "v": rows[pos]["v"]} if pos is not None else None}

    months = [r[0] for r in con.execute("SELECT DISTINCT strftime('%Y-%m', hour, 'unixepoch', 'localtime') m "
                                        "FROM torrent_hour ORDER BY m DESC")]
    out = {"unit": unit, "current": cur, "now": now, "since": int(meta.get("since", now)),
           "fame_since": int(meta.get("fame_since", now)), "filtered": bool(fsql), "period": period,
           "p0": p0, "p1": p1, "months": months}
    th = f"FROM torrent_hour WHERE {{W}}{fsql} GROUP BY k"
    out["upload"] = rank(f"SELECT {{k}} k, MIN(hour) t0, SUM(up) v {th}", fargs)
    out["download"] = rank(f"SELECT {{k}} k, MIN(hour) t0, SUM(down) v {th}", fargs)
    out["transfer"] = rank(f"SELECT {{k}} k, MIN(hour) t0, SUM(up) + SUM(down) v {th}", fargs)
    out["torrents_active"] = rank(f"SELECT {{k}} k, MIN(hour) t0, COUNT(DISTINCT hash) v FROM torrent_hour "
                                  f"WHERE {{W}} AND up > 0{fsql} GROUP BY k", fargs)
    out["peers_peak"] = rank("SELECT {k} k, hour t0, MAX(peers_max) v, {at} at, hour h FROM peers_hour "
                             "WHERE {W} GROUP BY k", at="peers_max_at")
    out["peers_new"] = rank("SELECT {k} k, MIN(hour) t0, SUM(conns) v FROM dim_hour WHERE {W} AND dim = 'kind' GROUP BY k")
    out["countries"] = rank("SELECT {k} k, MIN(hour) t0, COUNT(DISTINCT key) v FROM dim_hour "
                            "WHERE {W} AND dim = 'country' AND up > 0 AND key != '??' GROUP BY k")
    for name, col in (("up_peak", "up_max"), ("dl_peak", "dl_max"), ("tot_peak", "tot_max")):
        out[name] = rank(f"SELECT {{k}} k, hour t0, MAX({col}) v, {{at}} at, hour h FROM speed_hour WHERE {{W}} GROUP BY k",
                         at=f"{col}_at")
    # average speed only counts time qBittorrent was running; skip units with under an hour of samples
    out["up_avg"] = rank("SELECT {k} k, MIN(hour) t0, SUM(up_sum) * 1.0 / SUM(samples) v, SUM(samples) n "
                         "FROM speed_hour WHERE {W} GROUP BY k HAVING SUM(samples) >= 3600")
    out["blocked"] = rank("SELECT {k} k, MIN(hour) t0, SUM(n) v FROM blocked_hour WHERE {W} GROUP BY k")

    # top torrents: all time = qBittorrent's own totals (also from before qbt-stats); a year or month = recorded
    ft, fa = (fsql.replace(" AND hash", " WHERE hash"), fargs) if fsql else ("", [])
    if period == "all":
        out["top_torrents"] = [dict(x) for x in con.execute(
            f"SELECT hash, name, size, uploaded v, ratio FROM torrents{ft} ORDER BY uploaded DESC LIMIT 100", fa)]
    else:
        out["top_torrents"] = [dict(x) for x in con.execute(
            f"SELECT h.hash, COALESCE(t.name, 'A removed torrent') name, t.size, SUM(h.up) v, t.ratio FROM torrent_hour h "
            f"LEFT JOIN torrents t ON t.hash = h.hash WHERE h.{W}{fsql.replace(' AND hash', ' AND h.hash')} "
            "GROUP BY h.hash HAVING SUM(h.up) > 0 ORDER BY v DESC LIMIT 100", P + list(fargs))]
    out["top_ratio"] = [dict(x) for x in con.execute(
        f"SELECT hash, name, size, uploaded, ratio v FROM torrents{ft}{' AND' if ft else ' WHERE'} size > 0 "
        "ORDER BY ratio DESC LIMIT 100", fa)]
    # top countries and providers, by upload and by download
    for dim, name in (("country", "countries"), ("isp", "isps")):
        for f in ("up", "down"):
            rows = con.execute(f"SELECT key, SUM(up) up, SUM(down) down, SUM(conns) conns FROM dim_hour "
                               f"WHERE {W} AND dim = ? AND key NOT IN ('??', '?') GROUP BY key HAVING SUM({f}) > 0 "
                               f"ORDER BY SUM({f}) DESC LIMIT 100", P + [dim]).fetchall()
            out[f"top_{name}_{f}"] = _labelled(con, rows, dim)

    # the fastest single connections of the period: to which country / provider, and from which
    for dim, name in (("country", "countries"), ("isp", "isps")):
        for f in ("up", "dl"):
            rows = con.execute(f"SELECT key, MAX({f}_max) v, {f}_at at FROM fast_day WHERE {f}_at >= ? AND {f}_at < ? "
                               f"AND dim = ? AND {f}_max > 0 GROUP BY key ORDER BY v DESC LIMIT 100", P + [dim]).fetchall()
            out[f"fast_{name}_{f}"] = _labelled(con, rows, dim)
    out["fast_since"] = int(meta.get("fast_since", now))

    # the recap: the period in a few numbers
    tot = con.execute(f"SELECT SUM(up), SUM(down), COUNT(DISTINCT CASE WHEN up > 0 THEN hash END) FROM torrent_hour "
                      f"WHERE {W}{fsql}", P + list(fargs)).fetchone()
    day = con.execute(f"SELECT date(hour, 'unixepoch', 'localtime') d, MIN(hour) t0, SUM(up) v FROM torrent_hour "
                      f"WHERE {W}{fsql} GROUP BY d ORDER BY v DESC LIMIT 1", P + list(fargs)).fetchone()
    days = con.execute(f"SELECT COUNT(DISTINCT date(hour, 'unixepoch', 'localtime')) FROM torrent_hour "
                       f"WHERE {W} AND up > 0{fsql}", P + list(fargs)).fetchone()[0]
    peak = con.execute(f"SELECT up_max, up_max_at, hour FROM speed_hour WHERE {W} ORDER BY up_max DESC LIMIT 1", P).fetchone()
    dims = {d: con.execute(f"SELECT COUNT(DISTINCT key) FROM dim_hour WHERE {W} AND dim = ? AND up > 0 "
                           "AND key NOT IN ('??', '?')", P + [d]).fetchone()[0] for d in ("country", "isp")}
    conns = con.execute(f"SELECT SUM(conns) FROM dim_hour WHERE {W} AND dim = 'kind'", P).fetchone()[0]
    first = con.execute(f"SELECT MIN(hour), MAX(hour) FROM torrent_hour WHERE {W}", P).fetchone()
    streak = streaks(con, p0, p1)[0]
    hr = con.execute(f"SELECT CAST(strftime('%H', hour, 'unixepoch', 'localtime') AS INTEGER) h, SUM(up) v FROM torrent_hour "
                     f"WHERE {W}{fsql} GROUP BY h ORDER BY v DESC LIMIT 1", P + list(fargs)).fetchone()
    out["recap"] = {"up": tot[0] or 0, "down": tot[1] or 0, "torrents": tot[2] or 0, "active_days": days,
                    "best_day": dict(day) if day and day["v"] else None,
                    "peak": {"v": peak[0], "at": peak[1] or peak[2]} if peak and peak[0] else None,
                    "countries": dims["country"], "isps": dims["isp"], "conns": conns or 0,
                    "first": first[0], "last": first[1], "streak": streak,
                    "peak_hour": hr[0] if hr and hr[1] else None}
    con.close()
    return out


# ---------------------------------------------------------------- actions (change things in qBittorrent)
HASH_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def instance_of(h, among):
    """Which of these instances has this torrent (the one that saw it last)."""
    best = None
    for iid in among:
        try:
            con = sqlite3.connect(f"file:{urllib.parse.quote(str(DATA_DIR / instance(iid)['db']))}?mode=ro", uri=True, timeout=30)
            r = con.execute("SELECT last_seen FROM torrents WHERE hash = ?", (h,)).fetchone()
            con.close()
        except sqlite3.Error:
            r = None
        if r and (best is None or (r[0] or 0) > best[1]):
            best = (iid, r[0] or 0)
    return best[0] if best else None


def do_action(body, qbt=None):
    """Pause, resume, remove or limit torrents, or set the upload limit. Each torrent goes to the instance that has
    it; the upload limit to the instance the page shows (in All, the page asks for one)."""
    if qbt is not None:
        return _do_action(body, qbt, None)
    recording = [i for i in RUNNING]
    sel = resolve_view(body.get("i")) if body.get("i") is not None else ("all" if len(recording) > 1 else 1)
    act = body.get("action")
    if act == "set_up_limit":
        if sel == "all":
            raise ValueError("Choose one qBittorrent instance at the top to change its upload limit.")
        if not client(sel):
            raise ValueError("This instance isn't recording, so it can't be changed.")
        return _do_action(body, client(sel), sel)
    among = recording if sel == "all" else [sel]
    groups = {}
    for h in body.get("hashes", []):
        iid = instance_of(h, among) if isinstance(h, str) else None
        if iid is not None and client(iid):
            groups.setdefault(iid, []).append(h)
    if not groups:
        raise ValueError("no torrents selected" if not body.get("hashes") else "These torrents aren't in a recording instance.")
    res = {"ok": True, "count": 0}
    for iid, hs in groups.items():
        res["count"] += _do_action({**body, "hashes": hs}, client(iid), iid)["count"]
    return res


def _do_action(body, qbt, iid):
    act = body.get("action")
    hashes = [h for h in body.get("hashes", []) if isinstance(h, str) and HASH_RE.fullmatch(h)]
    joined = "|".join(hashes)
    if act in ("stop", "start", "delete", "set_torrent_up_limit") and not hashes:
        raise ValueError("no torrents selected")
    if act in ("stop", "start"):
        try:
            qbt.post(f"torrents/{act}", hashes=joined)
        except urllib.error.HTTPError as e:   # qBittorrent 4.x calls these pause / resume
            if e.code != 404:
                raise
            qbt.post("torrents/" + {"stop": "pause", "start": "resume"}[act], hashes=joined)
    elif act == "delete":
        files = bool(body.get("delete_files"))
        qbt.post("torrents/delete", hashes=joined, deleteFiles="true" if files else "false")
        con = db(DATA_DIR / instance(iid or 1)["db"])
        with con:
            con.executemany("DELETE FROM torrents WHERE hash = ?", [(h,) for h in hashes])
        con.close()
    elif act == "set_up_limit":
        qbt.post("transfer/setUploadLimit", limit=max(0, int(body.get("limit", 0))))
    elif act == "set_torrent_up_limit":
        qbt.post("torrents/setUploadLimit", hashes=joined, limit=max(0, int(body.get("limit", 0))))
    else:
        raise ValueError("unknown action")
    log("action:", act, f"{len(hashes)} torrent(s)" if hashes else "",
        "with files" if act == "delete" and body.get("delete_files") else "",
        f"limit={body.get('limit')}" if "limit" in body else "")
    return {"ok": True, "count": len(hashes)}


def streaks(con, p0=0, p1=1 << 40):
    """The seeding streak in days -> (longest, current). It keeps going while qBittorrent runs, with or without
    upload, and only breaks after 24 hours or more without qBittorrent running. Hours from before uptime was
    recorded count as running when something was uploaded."""
    hours = {h for (h,) in con.execute("SELECT hour FROM uptime_hour WHERE hour >= ? AND hour < ? "
                                       "AND connected + firewalled + disconnected > 0", (p0, p1))}
    first_up = con.execute("SELECT MIN(hour) FROM uptime_hour").fetchone()[0]
    hours |= {h for (h,) in con.execute("SELECT DISTINCT hour FROM torrent_hour WHERE hour >= ? AND hour < ? AND up > 0 "
                                        "AND hour < ?", (p0, p1, first_up if first_up is not None else 1 << 40))}
    if not hours:
        return 0, 0
    day = lambda t: datetime.date.fromtimestamp(t)
    runs, start, prev = [], None, None
    for h in sorted(hours):
        if start is None or h - prev - 3600 >= 86400:   # 24 h or more without qBittorrent: a new streak
            if start is not None:
                runs.append((start, prev))
            start = h
        prev = h
    runs.append((start, prev))
    length = lambda a, b: (day(b) - day(a)).days + 1
    best = max(length(a, b) for a, b in runs)
    a, b = runs[-1]
    now = time.time()
    current = length(a, now) if now - (b + 3600) < 86400 and p1 > now else 0
    return best, current


def records(con, fsql="", fargs=()):
    """All-time bests from the recorded history (not limited to the selected period)."""
    out = {}
    day = con.execute(f"SELECT date(hour, 'unixepoch', 'localtime') d, SUM(up) v FROM torrent_hour WHERE 1{fsql} "
                      "GROUP BY d ORDER BY v DESC LIMIT 1", list(fargs)).fetchone()
    out["best_day"] = dict(day) if day else None
    hr = con.execute(f"SELECT hour, SUM(up) v FROM torrent_hour WHERE 1{fsql} GROUP BY hour ORDER BY v DESC LIMIT 1",
                     list(fargs)).fetchone()
    out["best_hour"] = dict(hr) if hr else None
    wk = con.execute(f"SELECT strftime('%Y-%W', hour, 'unixepoch', 'localtime') w, MIN(hour) first, SUM(up) v "
                     f"FROM torrent_hour WHERE 1{fsql} GROUP BY w ORDER BY v DESC LIMIT 1", list(fargs)).fetchone()
    out["best_week"] = dict(wk) if wk else None
    sp = con.execute("SELECT hour, up_max, up_max_at FROM speed_hour ORDER BY up_max DESC LIMIT 1").fetchone()
    out["peak_speed"] = dict(sp) if sp else None
    dl = con.execute("SELECT hour, dl_max, dl_max_at FROM speed_hour WHERE dl_max > 0 ORDER BY dl_max DESC LIMIT 1").fetchone()
    out["peak_dl"] = dict(dl) if dl else None
    top = con.execute("SELECT hash, name, uploaded, ratio FROM torrents ORDER BY uploaded DESC LIMIT 1").fetchone()
    out["top_torrent"] = dict(top) if top else None
    ratio = con.execute("SELECT hash, name, ratio FROM torrents WHERE size > 0 ORDER BY ratio DESC LIMIT 1").fetchone()
    out["top_ratio"] = dict(ratio) if ratio else None
    out["streak_best"], out["streak_now"] = streaks(con)
    country = con.execute("SELECT h.key, COALESCE(l.name, h.key) name, SUM(h.up) v FROM dim_hour h LEFT JOIN labels l "
                          "ON l.dim = h.dim AND l.key = h.key WHERE h.dim = 'country' AND h.key NOT IN ('??') "
                          "GROUP BY h.key ORDER BY v DESC LIMIT 1").fetchone()
    out["top_country"] = dict(country) if country else None
    return out


def summary_text():
    """Text of the weekly summary notification: the last 7 days vs the 7 before, of every instance."""
    con = view_db(resolve_view(None))
    now = int(time.time())
    a, b = now - 7 * 86400, now - 14 * 86400
    this = con.execute("SELECT SUM(up), SUM(down) FROM torrent_hour WHERE hour >= ?", (a - a % 3600,)).fetchone()
    last = con.execute("SELECT SUM(up) FROM torrent_hour WHERE hour >= ? AND hour < ?",
                       (b - b % 3600, a - a % 3600)).fetchone()
    top = con.execute("SELECT t.name, SUM(h.up) v FROM torrent_hour h JOIN torrents t USING(hash) WHERE h.hour >= ? "
                      "GROUP BY h.hash ORDER BY v DESC LIMIT 1", (a - a % 3600,)).fetchone()
    cty = con.execute("SELECT COALESCE(l.name, h.key), SUM(h.up) v FROM dim_hour h LEFT JOIN labels l ON l.dim = h.dim "
                      "AND l.key = h.key WHERE h.dim = 'country' AND h.hour >= ? AND h.key != '??' GROUP BY h.key "
                      "ORDER BY v DESC LIMIT 1", (a - a % 3600,)).fetchone()
    u = con.execute("SELECT SUM(connected + firewalled + disconnected), SUM(stopped) FROM uptime_hour WHERE hour >= ?",
                    (a - a % 3600,)).fetchone()
    window = now - max(a, int(meta_get(con, "uptime_since", a)))
    con.close()
    up, down = this[0] or 0, this[1] or 0
    change = ""
    if last[0]:
        pct = (up - last[0]) / last[0] * 100
        change = f" ({'+' if pct >= 0 else ''}{pct:.0f}% vs the week before)"
    parts = [f"Uploaded {fmt_bytes(up)}{change}, downloaded {fmt_bytes(down)}."]
    if top:
        parts.append(f"Top torrent: {top[0][:60]}.")
    if cty:
        parts.append(f"Top country: {cty[0]}.")
    if u[0] and window > 0:
        span = ("the week" if window >= 7 * 86400 - 3600 else f"the last {window / 86400:.1f} days"
                if window >= 86400 else "the last hour" if window < 5400 else f"the last {round(window / 3600)} hours")
        parts.append(f"qBittorrent ran {min(100, u[0] / window * 100):.0f}% of {span}.")
    return "qBittorrent: your week", " ".join(parts)


# ---------------------------------------------------------------- web server
SERVER_QBT = QBT()
ALLOWED_HOSTS = {f"{h}:{p}" for h in ("localhost", "127.0.0.1", "[::1]") for p in {PORT, PUBLIC_PORT}}
def local_name():
    """This computer's name on the home network, without .local (macOS: its Bonjour name)."""
    if IS_MAC:
        try:
            name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                                  timeout=5).stdout.strip()
            if name:
                return name.lower()
        except Exception:
            pass
    return (socket.gethostname() or platform.node()).split(".")[0].lower()


HOST_NAME = (os.environ.get("QBT_STATS_HOSTNAME") or local_name()).lower().removesuffix(".local")
# Endings home routers give their devices' names. None of them can be registered on the internet, so a website
# can't own e.g. "mac-studio.lan" and point it at this computer.
HOME_SUFFIXES = ("", ".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
HOSTNAME_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")


def parse_hosts(text):
    """QBT_STATS_HOSTS: names separated by commas or spaces, without http:// or a port. Raises ValueError."""
    names = []
    for n in re.split(r"[,\s]+", (text or "").strip().lower()):
        n = n.removeprefix("http://").removeprefix("https://").rstrip("/").rstrip(".")
        if not n:
            continue
        if not HOSTNAME_RE.fullmatch(n):
            raise ValueError(f"“{n[:60]}” isn't a host name (letters, digits, - and dots, without a port).")
        if n not in names:
            names.append(n)
    return names


try:
    EXTRA_HOSTS = set(parse_hosts(os.environ.get("QBT_STATS_HOSTS")))
except ValueError as e:
    print("QBT_STATS_HOSTS ignored:", e, file=sys.stderr)
    EXTRA_HOSTS = set()
OWN_NAMES = {n for n in {HOST_NAME, (socket.gethostname() or "").split(".")[0].lower()} if n and n != "localhost"}
HOME_HOSTS = {n + s for n in OWN_NAMES for s in HOME_SUFFIXES} | EXTRA_HOSTS


def lan_host_ok(host):
    """Hosts other devices at home may use to read the dashboard: this computer's IP address, its own name (bare or
    with a home ending such as .local or .lan), or a name from QBT_STATS_HOSTS. Other domain names are refused, so a
    website can't point its own name at this server (DNS rebinding)."""
    name, _, port = host.rpartition(":")
    if port not in (str(PORT), str(PUBLIC_PORT)):
        return False
    name = name.strip("[]").lower().rstrip(".")
    if name in HOME_HOSTS:
        return True
    try:
        return ipaddress.ip_address(name).is_private
    except ValueError:
        return False


STATIC = {"icon.svg": "image/svg+xml", "icon-192.png": "image/png", "icon-512.png": "image/png",
          "apple-touch-icon.png": "image/png", "favicon-64.png": "image/png",
          "manifest.webmanifest": "application/manifest+json"}


INSTANCE_ROUTES = {"/api/instances/test": instance_test, "/api/instances/add": instance_add,
                   "/api/instances/update": instance_update, "/api/instances/remove": instance_remove,
                   "/api/instances/reconnect": instance_reconnect, "/api/instances/delete": instance_delete}


class Handler(BaseHTTPRequestHandler):
    def is_local(self):
        """May this request change anything? Only from this computer itself, or from QBT_STATS_ACT_FROM."""
        client = ipaddress.ip_address(self.client_address[0].removeprefix("::ffff:"))
        host = self.headers.get("Host", "")
        if client.is_loopback and host in ALLOWED_HOSTS:
            return True
        return any(client in n for n in ACT_FROM) and (host in ALLOWED_HOSTS or lan_host_ok(host))

    def can_configure(self):
        """May this request open and change the settings and blocking? This computer, or with
        QBT_STATS_REMOTE_SETTINGS any device on the home network."""
        return self.is_local() or (REMOTE_SETTINGS and self.host_ok())

    def host_ok(self):
        # Reading is allowed from this computer and from devices on the home network, by IP or .local name.
        # Other host names are refused, so websites can't reach this server through DNS rebinding.
        client = ipaddress.ip_address(self.client_address[0].removeprefix("::ffff:"))
        if not (client.is_private or client.is_loopback or client.is_link_local):
            return False
        host = self.headers.get("Host", "")
        return host in ALLOWED_HOSTS or lan_host_ok(host)

    def do_GET(self):
        if not self.host_ok():
            return self.send(403, "text/plain", b"forbidden")
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self.send(200, "text/html; charset=utf-8", (HERE / "dashboard.html").read_bytes())
            if u.path == "/world.json":
                return self.send(200, "application/json", (HERE / "world.json").read_bytes(), cache=True)
            name = "favicon-64.png" if u.path == "/favicon.ico" else u.path.removeprefix("/static/")
            if name in STATIC and (u.path.startswith("/static/") or u.path == "/favicon.ico"):
                return self.send(200, STATIC[name], (HERE / "static" / name).read_bytes(), cache=True)
            if u.path == "/metrics":   # everything (All), or ?i=<id> for one instance
                VIEW.sel = resolve_view(q.get("i"))
                return self.send(200, "text/plain; version=0.0.4; charset=utf-8", metrics().encode())
            if u.path == "/api/backup":   # a consistent copy of the statistics, also while they're written to
                if not self.can_configure():
                    return self.send(403, "text/plain", b"only on the computer qbt-stats runs on")
                tmp = DATA_DIR / f"backup-{os.getpid()}-{threading.get_ident()}.tmp"
                try:
                    src, dst = sqlite3.connect(DB_PATH, timeout=30), sqlite3.connect(tmp)
                    with dst:
                        src.backup(dst)
                    src.close()
                    dst.close()
                    body = tmp.read_bytes()
                finally:
                    tmp.unlink(missing_ok=True)
                name = time.strftime("qbt-stats-backup-%Y-%m-%d.db")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.sqlite3")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/instances":   # names and colours for everyone; addresses only where settings can change
                full = self.can_configure()
                return self.send(200, "application/json", json.dumps(
                    {"instances": [instance_public(i, full) for i in instances()], "max": MAX_INSTANCES,
                     "can_manage": full}).encode())
            if u.path in ("/api/settings", "/api/blocks", "/api/blocks/search"):
                if not self.can_configure():
                    return self.send(403, "application/json", b'{"error": "only on the computer qbt-stats runs on"}')
                res = current_settings() if u.path == "/api/settings" else \
                    blocks_state(SERVER_QBT) if u.path == "/api/blocks" else block_search(q)
                return self.send(200, "application/json", json.dumps(res).encode())
            VIEW.sel = resolve_view(q.get("i"))   # the instance the page shows, or All
            routes = {"/api/stats": lambda: stats(q), "/api/torrent": lambda: torrent_detail(q, torrent_client(q.get("hash", ""))),
                      "/api/country": lambda: country_detail(q), "/api/isp": lambda: isp_detail(q),
                      "/api/live": lambda: live(), "/api/speed": lambda: speed_history(q), "/api/series": lambda: chart_series(q), "/api/ispinfo": lambda: isp_info(q), "/api/dimsearch": lambda: dim_search(q), "/api/update": lambda: check_release(60 if q.get("force") else 3600), "/api/update/status": update_status, "/api/fame": lambda: hall_of_fame(q),
                      "/api/version": lambda: {"version": __version__}}
            if u.path not in routes:
                return self.send(404, "text/plain", b"not found")
            res = routes[u.path]()
            if res is None:
                return self.send(404, "text/plain", b"not found")
            if u.path == "/api/stats":
                res["can_act"] = self.is_local()   # other devices get a read-only page
                res["can_configure"] = self.can_configure()
                res["update"] = update_badge()
                res["version"] = __version__
            self.send(200, "application/json", json.dumps(res).encode())
        except PermissionError as e:
            self.send(502, "application/json", json.dumps({"error": str(e)}).encode())
        except ValueError as e:
            self.send(400, "application/json", json.dumps({"error": str(e)}).encode())
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            self.send(502, "application/json", json.dumps({"error": f"qBittorrent not reachable: {e}"}).encode())
        except Exception as e:   # a bug: answer with it instead of dropping the connection
            log("request failed:", self.path.split("?")[0], repr(e))
            self.send(500, "application/json", json.dumps({"error": "internal error"}).encode())
        finally:
            VIEW.sel = None

    def do_POST(self):
        # Only the dashboard itself may change things: same host, same origin, and a custom header that
        # other websites can't send without the browser asking this server first (which it never allows).
        origin = self.headers.get("Origin")
        local = self.is_local()
        allowed = self.can_configure() if self.path in ("/api/settings/test", "/api/settings", "/api/blocks", "/api/library",
                                                        "/api/update/install") or self.path in INSTANCE_ROUTES else local
        if (not allowed or self.headers.get("X-QBT-Stats") != "1"
                or (origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"))):
            return self.send(403, "text/plain", b"forbidden")
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 1 << 20)
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/send-summary":
                title, text = summary_text()
                notify(title, text)
                res = {"title": title, "text": text}
            elif self.path == "/api/action":
                res = do_action(body)
            elif self.path == "/api/settings/test":
                res = test_settings(body, local)
            elif self.path == "/api/settings":
                res = save_settings(body, local)
            elif self.path == "/api/blocks":
                res = block_change(body, SERVER_QBT)
            elif self.path == "/api/library":
                res = library_change(body)
            elif self.path == "/api/update/install":
                res = start_update()
            elif self.path in INSTANCE_ROUTES:
                res = INSTANCE_ROUTES[self.path](body, local)
            else:
                return self.send(404, "text/plain", b"not found")
            self.send(200, "application/json", json.dumps(res).encode())
        except (ValueError, KeyError) as e:
            self.send(400, "application/json", json.dumps({"error": str(e)}).encode())
        except urllib.error.HTTPError as e:
            self.send(502, "application/json", json.dumps({"error": f"qBittorrent refused: HTTP {e.code}"}).encode())
        except PermissionError as e:
            self.send(502, "application/json", json.dumps({"error": str(e)}).encode())
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            self.send(502, "application/json", json.dumps({"error": f"qBittorrent not reachable: {e}"}).encode())

    def send(self, code, ctype, body, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


SERVER = None
IPINFO = None   # the collector's ISP/VPN lookup, shared with the torrent details


def peer_kind(ip):
    """A connected peer's provider and connection type (vpn / dc / home / ?), for the torrent details."""
    if not IPINFO or not ip:
        return {"kind": "?", "isp": ""}
    try:
        _, name, kind, _ = IPINFO.lookup(ip)
        return {"kind": kind, "isp": name}
    except Exception:
        return {"kind": "?", "isp": ""}


# ---------------------------------------------------------------- running the instances
RUNNING = {}   # instance id -> (collector, sampler, stop event, connection it runs with)
RUN_LOCK = threading.Lock()


def start_instance(inst):
    stop = threading.Event()
    sampler = Sampler(inst, stop)
    col = Collector(sampler, inst, IPINFO, stop)
    RUNNING[inst["id"]] = (col, sampler, stop, inst["conn"])
    threading.Thread(target=col.run, daemon=True, name=f"collect-{inst['id']}").start()
    threading.Thread(target=sampler.run, daemon=True, name=f"sample-{inst['id']}").start()
    if inst["id"] > 1:
        log(f"recording {inst['name']} ({inst['conn']['url']}) into {inst['db']}")
    return col, sampler


def stop_instance(iid):
    """Stop recording an instance: its threads finish what they're doing, and the last samples are saved."""
    col, sampler, stop, _ = RUNNING.pop(iid)
    stop.set()
    with COLLECT_LOCK:   # a collection in progress finishes first
        try:
            con = col.db()
            with con:
                sampler.flush(con)
            con.close()
        except Exception as e:
            log("couldn't save the last speed samples:", e)
    INST_STATE.pop(iid, None)


def sync_instances():
    """Start recording new instances, stop removed ones, and restart one whose address or login changed.
    Instance 1 runs for as long as the program does."""
    with RUN_LOCK:
        want = {i["id"]: i for i in instances() if i["active"]}
        for iid in [k for k in RUNNING if k != 1 and (k not in want or RUNNING[k][3] != want[k]["conn"])]:
            stop_instance(iid)
        for iid, inst in want.items():
            if iid not in RUNNING:
                start_instance(inst)
            else:
                RUNNING[iid][0].inst["name"] = inst["name"]   # a rename only changes how notifications call it


INSTANCE_LISTENERS.append(lambda: sync_instances() if 1 in RUNNING else None)


def save_pending():
    """Write the speed samples not yet in the database, so a restart leaves no gap in the Live chart."""
    for iid, (col, sampler, _, _) in list(RUNNING.items()):
        try:
            con = col.db()
            with con:
                sampler.flush(con)
            con.close()
        except Exception as e:
            log("couldn't save the last speed samples:", e)


def stop(*_):
    raise KeyboardInterrupt   # the service manager stops it (SIGTERM): leave like Ctrl+C, saving first


def backup_before_upgrade():
    """The first time a new series (0.6, 0.7 …) starts on statistics from an older one, keep a copy of stats.db as it
    was, in update/ (where Update now keeps its own copy, so an in-app update doesn't make a second one). Covers
    updates by git, Docker and Homebrew too. A new data folder gets no copy; only the series is noted."""
    series = ".".join(__version__.split("-")[0].split(".")[:2])
    new = not DB_PATH.exists()
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(DB_PATH, timeout=30)
        con.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        row = con.execute("SELECT value FROM meta WHERE key = 'series'").fetchone()
        if row and row[0] == series:
            con.close()
            return
        dest = UPDATE_DIR / f"stats-before-{__version__}.db"
        if not new and not dest.exists():
            UPDATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            try:
                out = sqlite3.connect(tmp)
                with out:
                    con.backup(out)
                out.close()
                os.replace(tmp, dest)
                log(f"kept a copy of the statistics from before {__version__}: {dest}")
            except (OSError, sqlite3.Error) as e:
                tmp.unlink(missing_ok=True)
                log("couldn't keep a copy of the statistics before the update:", e)
                con.close()
                return   # try again at the next start
        with con:
            con.execute("INSERT OR REPLACE INTO meta VALUES('series', ?)", (series,))
        con.close()
    except sqlite3.Error as e:
        log("statistics not checked before starting:", e)


def main():
    global SAMPLER, SERVER, IPINFO
    backup_before_upgrade()
    IPINFO = IPInfo()
    _, SAMPLER = start_instance(instance(1))   # instance 1 (stats.db): the speed history and /metrics read it
    sync_instances()
    # home network can read; only this computer can act
    try:
        srv = SERVER = ThreadingHTTPServer(("0.0.0.0" if LAN else "127.0.0.1", PORT), Handler)
    except OSError as e:
        sys.exit(f"qbt-stats can't use port {PORT}: {e.strerror}. Another program uses it; "
                 f"pick another port with QBT_STATS_PORT (installer: --port).")
    lan = f"  (also http://{HOST_NAME}.local:{PORT} at home, " \
          f"{'settings can be changed there too' if REMOTE_SETTINGS else 'read-only'})" if LAN else ""
    print(f"qbt-stats {__version__}: http://localhost:{PORT}{lan}  data: {DATA_DIR}", flush=True)
    signal.signal(signal.SIGTERM, stop)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        save_pending()
        return
    save_pending()
    if RESTART.is_set():
        srv.server_close()
        if UPDATE_RESTART.is_set():
            hand_over()
        restart_process()


if __name__ == "__main__":
    if "--version" in sys.argv[1:]:
        print(f"qbt-stats {__version__}")
    else:
        main()
