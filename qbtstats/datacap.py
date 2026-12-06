"""The monthly data cap."""

import time

from .config import ALERTS, CAP_COUNT, CAP_DAY, CAP_GB, notify
from . import database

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
    seen = database.meta_get(store, "cap_alert", "0:0").split(":")
    done = int(seen[1]) if seen[0] == str(c["start"]) else 0
    if level > done:
        database.meta_set(store, "cap_alert", f"{c['start']}:{level}")
        store.commit()
        what = {"up": "upload", "down": "download", "both": "traffic"}[c["count"]]
        notify(f"Data cap: {level}% used" if level < 100 else "Data cap reached",
               f"{c['used'] / 1e9:,.0f} GB of {CAP_GB:,.0f} GB {what} this month." +
               (" Consider an upload limit until it starts again." if level < 100 else
                " Set an upload limit or pause torrents to stay within it."))
