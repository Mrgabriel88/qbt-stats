"""Which instance a request shows, and the combined view ("All") over every instance's file."""

import sqlite3
import threading
import urllib.request

from .config import DATA_DIR, INST_STATE, RUNNING
from . import instances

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
    return [(i["id"], DATA_DIR / i["db"]) for i in instances.instances() if i["id"] == 1 or (DATA_DIR / i["db"]).exists()]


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


_SHARED = {}   # the last answer of _shared_disks: {what it's from: pairs}


def _shared_disks(con, ids):
    """Which instances save to the same disk: [(instance, its folder, other instance, its folder)].

    Often only qBittorrent can say how much is free (Docker, a NAS, a seedbox), and never on which disk. But
    a shared disk has the same free space in both, hour after hour. So: two folders are on the same disk if their
    readings agree in most of the last 48 hours that have both. The two are read up to a minute apart, so a
    download may come between them: they agree within 1 GB, or 0.1% on a big disk. Different sizes: never."""
    newest = lambda iid: con.execute(f"SELECT MAX(hour) FROM i{iid}.disk_hour").fetchone()[0]
    key = tuple((iid, newest(iid)) for iid in ids)   # looked at again when there's a new hour or instance
    pairs = _SHARED.get(key)
    if pairs is not None:
        return pairs
    pairs = []
    for n, a in enumerate(ids):
        for b in ids[n + 1:]:
            both = f"FROM i{a}.disk_hour a JOIN i{b}.disk_hour b ON b.hour = a.hour"
            for pa, pb in con.execute(f"SELECT DISTINCT a.path, b.path {both}").fetchall():
                rows = con.execute(f"SELECT a.free, b.free, a.total, b.total {both} WHERE a.path = ? AND b.path = ? "
                                   "ORDER BY a.hour DESC LIMIT 48", (pa, pb)).fetchall()
                agree = sum(abs(fa - fb) <= max(10**9, min(fa, fb) / 1000) and (ta == tb or not ta or not tb)
                            for fa, fb, ta, tb in rows)
                if agree * 2 > len(rows):
                    pairs.append((a, pa, b, pb))
    _SHARED.clear()
    _SHARED[key] = pairs
    return pairs


def _disk_sql(con, ids):
    """Free space of all disks per hour, a disk shared by several instances once (its newest reading). An instance
    without a reading for an hour (away, or not yet asked) counts with its last one, or the sum would drop by its
    whole disk. A removed one stops at its last reading. The size is 0 (unknown) unless every disk's is known."""
    def last(iid, col):
        until = "" if instances.instance(iid)["active"] else f" AND h.hour <= (SELECT MAX(hour) FROM i{iid}.disk_hour)"
        return f"(SELECT {col} FROM i{iid}.disk_hour WHERE hour <= h.hour{until} ORDER BY hour DESC LIMIT 1)"

    text = lambda x: "'" + str(x).replace("'", "''") + "'"
    skip = {iid: [] for iid in ids}   # instance -> when another one already counts its disk
    for a, pa, b, pb in _shared_disks(con, ids):
        same = f"{last(a, 'path')} = {text(pa)} AND {last(b, 'path')} = {text(pb)}"
        skip[a].append(f"({same} AND {last(b, 'hour')} > {last(a, 'hour')})")
        skip[b].append(f"({same} AND {last(a, 'hour')} >= {last(b, 'hour')})")

    def counted(iid, col):
        """This instance's last value, or NULL if another one counts its disk."""
        return f"CASE WHEN {' OR '.join(skip[iid])} THEN NULL ELSE {last(iid, col)} END" if skip[iid] else last(iid, col)

    hours = " UNION ".join(f"SELECT hour FROM i{iid}.disk_hour" for iid in ids)
    free = " + ".join(f"COALESCE({counted(iid, 'free')}, 0)" for iid in ids)
    total = " + ".join(f"COALESCE({counted(iid, 'total')}, 0)" for iid in ids)
    unknown = " OR ".join(f"COALESCE({counted(iid, 'total')}, 1) = 0" for iid in ids)
    paths = " || ".join(f"COALESCE(' + ' || {counted(iid, 'path')}, '')" for iid in ids)
    return (f"SELECT h.hour AS hour, {free} AS free, CASE WHEN {unknown} THEN 0 ELSE {total} END AS total, "
            f"SUBSTR({paths}, 4) AS path FROM ({hours}) h")


def view_db(sel):
    if sel != "all":
        con = sqlite3.connect(DATA_DIR / instances.instance(sel)["db"], timeout=30)
        con.row_factory = sqlite3.Row
        return con
    con = sqlite3.connect("file::memory:", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    files = view_files()[:instances.MAX_INSTANCES]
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
            sql = _disk_sql(con, sorted(per))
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
    return " · ".join(f"{instances.instance(i)['name']}: {e}" for i, e in errs)


def view_samplers():
    return [RUNNING[i][1] for i in view_ids() if i in RUNNING]


def client(iid):
    """The qBittorrent client of a recording instance (None for a removed one)."""
    r = RUNNING.get(iid)
    return r[1].qbt if r else None


def instances_with(h, among):
    """Which of these instances have this torrent, the one that saw it last first (All shows that one's row)."""
    found = []
    for iid in among:
        p = DATA_DIR / instances.instance(iid)["db"]
        try:
            con = sqlite3.connect(f"file:{urllib.parse.quote(str(p))}?mode=ro", uri=True, timeout=30)
            r = con.execute("SELECT last_seen FROM torrents WHERE hash = ?", (h,)).fetchone()
            con.close()
        except sqlite3.Error:
            r = None
        if r:
            found.append((r[0] or 0, iid))
    return [iid for _, iid in sorted(found, key=lambda x: -x[0])]


def torrent_client(h):
    """The client of the instance that has this torrent: in All, the one that saw it last."""
    ids = view_ids()
    if len(ids) > 1:
        ids = instances_with(h, ids)
    return client(ids[0]) if ids else None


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
