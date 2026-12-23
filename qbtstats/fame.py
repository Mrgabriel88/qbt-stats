"""The Hall of Fame, streaks and records, and the weekly summary."""

import datetime
import re
import time

from . import database, details, queries

# A record's day, week or month, in local time. A week goes by its Monday: week numbers start again at New Year, which
# would split the week around it in two.
FAME_UNITS = {"day": "strftime('%Y-%m-%d', hour, 'unixepoch', 'localtime')",
              "week": "date(hour, 'unixepoch', 'localtime', 'weekday 0', '-6 days')",   # to its Sunday, then back
              "month": "strftime('%Y-%m', hour, 'unixepoch', 'localtime')"}


def current_unit(unit, now):
    """The running day, week or month, as FAME_UNITS writes it."""
    d = datetime.date.fromtimestamp(now)
    if unit == "week":
        d -= datetime.timedelta(days=d.weekday())
    return d.isoformat()[:7 if unit == "month" else 10]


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
    period, p0, p1 = fame_period(q.get("period"))
    fsql, fargs = queries.torrent_filter(q)
    con = database.db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    now = int(time.time())
    cur, k = current_unit(unit, now), FAME_UNITS[unit]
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
            out[f"top_{name}_{f}"] = details._labelled(con, rows, dim)

    # the fastest single connections of the period: to which country / provider, and from which
    for dim, name in (("country", "countries"), ("isp", "isps")):
        for f in ("up", "dl"):
            rows = con.execute(f"SELECT key, MAX({f}_max) v, {f}_at at FROM fast_day WHERE {f}_at >= ? AND {f}_at < ? "
                               f"AND dim = ? AND {f}_max > 0 GROUP BY key ORDER BY v DESC LIMIT 100", P + [dim]).fetchall()
            out[f"fast_{name}_{f}"] = details._labelled(con, rows, dim)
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
    wk = con.execute(f"SELECT {FAME_UNITS['week']} w, MIN(hour) first, SUM(up) v "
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
