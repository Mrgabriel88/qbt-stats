"""What the dashboard shows: totals, charts, top lists and the speed history."""

import subprocess
import time

from .config import IS_WIN, RAW_KEEP, SPEED_EVERY, SPEED_MIN_DAYS
from . import blocking, database, datacap, fame, library, peerinfo, view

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


def time_steps(start, end, step):
    """start, start + step … and always end itself: the last day or hour has just begun when it's between two steps."""
    t = start
    while t < end:
        yield t
        t += step
    if start <= end:
        yield end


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
        out = []
        for t in time_steps(self.shown, self.end, 3600 if hourly else 3 * 3600):
            b = time.strftime(fmt, time.localtime(t))
            if not out or out[-1] != b:
                out.append(b)
        return out

    def seed_sum(self, since):
        """SQL for the seeding time in the range. It's recorded per day, so of the first and last day, the part inside
        the range counts, as if the torrent had seeded evenly while recording: "24 h" isn't yesterday and today."""
        def share(day):
            a, b = max(day, since), min(day + 86400, self.now)
            return max(0, min(b, self.end) - max(a, self.start)) / (b - a) if b > a else 1

        last = self.end - self.end % 86400
        return (f"CAST(ROUND(SUM(seed * CASE day WHEN {self.d0} THEN {share(self.d0):.6f} "
                f"WHEN {last} THEN {share(last):.6f} ELSE 1 END)) AS INTEGER)")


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
    con = database.db()
    since = int(database.meta_get(con, "since", time.time()))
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
    con = database.db()
    r = Range(q, int(database.meta_get(con, "since", time.time())))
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
    con = database.db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    since = int(meta.get("since", time.time()))
    r = Range(q, since)
    now = r.now
    fsql, fargs = torrent_filter(q)
    out = {"period": r.period, "start": r.start, "end": r.end, "hourly": r.hourly, "since": since, "cap": datacap.cap_status(con),
           "last_ok": int(meta.get("last_ok", 0)), "qbt_error": view.view_error(), "now": now, "qbt_started": qbt_started(),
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
    if getattr(view.VIEW, "sel", None) == "all":   # the "By instance" card: what each instance did in the period
        if r.period == "all" and not fsql:
            rows = con.execute("SELECT inst, SUM(uploaded) up, SUM(downloaded) down, COUNT(*) n FROM torrents GROUP BY inst")
        else:
            rows = con.execute(f"SELECT inst, SUM(up) up, SUM(down) down, COUNT(DISTINCT hash) n FROM torrent_hour "
                               f"WHERE hour >= ? AND hour < ?{fsql} GROUP BY inst", [r.h0, r.end + 1] + fargs)
        got = {x["inst"]: x for x in rows}
        out["by_instance"] = [{"id": i, "up": (got[i]["up"] or 0) if i in got else 0, "down": (got[i]["down"] or 0) if i in got else 0,
                               "n": got[i]["n"] if i in got else 0} for i in view.view_ids()]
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
        f"SELECT hash, {r.seed_sum(since)} seed FROM seed_day WHERE day >= ? AND day <= ? GROUP BY hash", (r.d0, r.end))}
    out["torrents"] = []
    for t in con.execute("SELECT * FROM torrents"):
        p = per.get(t["hash"])
        # a torrent you have completely counts you as a seeder: 0 seeders means its tracker didn't say (seedpool.org
        # answers 0 / 0 for everything), so the swarm is unknown (-1), not dead
        unknown = (t["num_complete"] or 0) == 0 and (t["state"] or "") in peerinfo.SEEDING_STATES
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
    out["isp_cc"] = blocking.isp_countries(con)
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
    # a weekday x hour average needs a week: shorter periods use all recorded time
    out["heatmap_all"] = r.span < 7 * 86400
    HM = [0, now] if out["heatmap_all"] else H
    out["heatmap"] = [dict(x) for x in con.execute(
        "SELECT CAST(strftime('%w', hour, 'unixepoch', 'localtime') AS INTEGER) wd, "
        "CAST(strftime('%H', hour, 'unixepoch', 'localtime') AS INTEGER) h, SUM(up) up, SUM(down) down, "
        f"COUNT(DISTINCT hour) hours FROM torrent_hour WHERE hour >= ? AND hour <= ?{fsql} GROUP BY wd, h",
        HM + fargs)]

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
    timeline = []
    for t in time_steps(w0 - (w0 % 3600 if uh else 0), r.end, 3600 if uh else 3 * 3600):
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
    tot = {k: sum(x[k] for x in timeline) for k in ("connected", "firewalled", "disconnected", "stopped", "off")}
    out["uptime"] = {"totals": tot, "timeline": timeline, "hourly": uh, "since": up_since}

    out["records"] = fame.records(con, fsql, fargs)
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
    lib = library.read_library()
    out["goals"], out["followed"], out["emoji"] = lib["goals"], lib["trackers"], lib["emoji"]
    out["goal_limits"] = lib["goal_limits"]
    con.close()
    return out


SPEED_STEPS = (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 2 * 86400, 7 * 86400)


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
        con = database.db()
        several = len(view.view_ids()) > 1
        per = {}   # instance -> {time: sample}: from the database, and those in memory (partly the same ones)
        for r in con.execute(f"SELECT t, up, dl{', inst' if several else ', 0'} FROM speed_raw WHERE t >= ?", (t0,)):
            per.setdefault(r[3], {})[r[0]] = (r[0], r[1], r[2])
        con.close()
        for sm in view.view_samplers():
            with sm.lock:
                mine = per.setdefault(sm.inst["id"] if several else 0, {})
                mine.update((x[0], x) for x in sm.recent if x[0] >= t0)
        lists = [sorted(d.values()) for d in per.values()]
        if span <= 900:
            raw = view.combine_raw(lists) if lists else []
            return {"now": now, "span": span, "step": SPEED_EVERY if len(view.view_ids()) == 1 else 3, "first": first,
                    "points": [{"t": t, "up": u, "down": d} for t, u, d in raw]}
        # 10-second points: the average from each instance's own 10 seconds, added up (exact); the peak from
        # the 3-second slots, as the short view shows them
        step, rows = 10, {}
        for t, u, d in (view.combine_raw(lists, step) if len(lists) > 1 else lists[0] if lists else []):
            a = rows.setdefault(t - t % step, [0, 0, 0, 0, 0])
            a[0] += 1; a[1] += u; a[2] += d
        for t, u, d in (view.combine_raw(lists) if lists else []):
            a = rows.get(t - t % step)
            if a:
                a[3] = max(a[3], u); a[4] = max(a[4], d)
        return {"now": now, "span": span, "step": step, "first": first, "points": [
            {"t": b, "up": a[1] / a[0], "down": a[2] / a[0], "up_max": a[3], "down_max": a[4]} for b, a in sorted(rows.items())]}
    step = next((s for s in SPEED_STEPS if span / s <= 400), SPEED_STEPS[-1])
    off = time.localtime(now).tm_gmtoff   # buckets of an hour or more start at local round times
    rows = {}
    con = database.db()
    if span <= SPEED_MIN_DAYS * 86400:
        src = [tuple(r) for r in con.execute("SELECT minute, secs, up_sum, dl_sum, up_max, dl_max FROM speed_min "
                                             "WHERE minute >= ?", (t0 - t0 % 60,))]
        src += [(k, *v) for k, v in view.combine_minutes([sm.pending_minutes() for sm in view.view_samplers()] or [{}]).items()]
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
    con = database.db()
    h = con.execute("SELECT MIN(hour) FROM speed_hour WHERE samples > 0").fetchone()[0]
    m = con.execute("SELECT MIN(minute) FROM speed_min").fetchone()[0]
    con.close()
    if m is not None and (h is None or m - h < 3600):   # the minutes go back as far: they say it to the minute
        return m
    return h


def summary_text():
    """Text of the weekly summary notification: the last 7 days vs the 7 before, of every instance."""
    con = view.view_db(view.resolve_view(None))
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
    window = now - max(a, int(database.meta_get(con, "uptime_since", a)))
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
