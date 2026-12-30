"""Bugs that were fixed, so they stay fixed. First parts of the code with made-up statistics and a set clock (New Year,
just after midnight), then end to end with two pretend qBittorrents, one of which goes away.

    python tests/regressions.py        (about half a minute; ports 18212-18214)
"""
import io
import json
import os
import shutil
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from harness import App, check, fake_get, fake_qbt, finish, q, tmpdir, wait_for

UNIT = tmpdir("unit")
os.environ.update(QBT_STATS_DIR=str(UNIT), QBT_STATS_NOTIFY="0", TZ="Europe/Zurich")
time.tzset()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qbtstats import database, fame, library, queries, runner, server, updates, view  # noqa: E402

HOUR, DAY, GB = 3600, 86400, 10**9
local = lambda *a: int(datetime(*a).timestamp())
utc = lambda *a: int(datetime(*a, tzinfo=timezone.utc).timestamp())


def at(now, sel, fn):
    """What fn() returns when the clock says `now` and the page shows `sel`."""
    view.VIEW.sel = sel
    try:
        with mock.patch("time.time", return_value=now):
            return fn()
    finally:
        view.VIEW.sel = None


def fill(iid, table, rows):
    con = database.db(UNIT / ("stats.db" if iid == 1 else f"stats-{iid}.db"))
    database.migrate(con)
    with con:
        con.execute(f"DELETE FROM {table}")
        con.executemany(f"INSERT INTO {table} VALUES({','.join('?' * len(rows[0]))})", rows)
    con.close()


def two_instances(active=True):
    (UNIT / "instances.json").write_text(json.dumps({"instances": [
        {"id": 1, "name": "One"}, {"id": 2, "name": "Two", "url": "http://127.0.0.1:9", "active": active}]}))


print("— starting without looking up the computer's name")
with mock.patch("socket.getfqdn", side_effect=AssertionError("looked up")) as lookup:
    for host in ("127.0.0.1", "0.0.0.0"):
        try:
            runner.Server((host, 0), server.Handler).server_close()
        except AssertionError:
            pass
    check("the web server opens its port without it", not lookup.called, lookup.call_args_list)

print("— asking for updates while the check at the start is still running")


def slow_github(req, timeout):
    time.sleep(0.5)
    return io.BytesIO(b'{"tag_name": "v99.0.0"}')


with mock.patch("urllib.request.urlopen", side_effect=slow_github) as asked:
    first = threading.Thread(target=updates.check_release, args=(86400,))
    first.start()
    wait_for(lambda: asked.called, 5, 0.01)
    u = updates.check_release(60)
    first.join()
check("it waits for the answer", u["newer"] and u["latest"]["version"] == "99.0.0" and asked.call_count == 1, u)

print("— the Hall of Fame's weeks at New Year")
up = lambda hour, n: [n if c == "up" else hour if c == "hour" else "a" * 40 if c == "hash" else 0
                      for c in ("hour", "hash", "up", "down", "wasted")]
fill(1, "meta", [("since", str(local(2026, 12, 1, 10)))])
fill(1, "torrent_hour", [up(local(2026, 12, 27, 12), 5), up(local(2026, 12, 28, 0), 10), up(local(2026, 12, 31, 12), 20),
                         up(local(2027, 1, 1, 12), 30), up(local(2027, 1, 3, 23), 40), up(local(2027, 1, 4, 0), 7)])
f = at(local(2027, 1, 2, 12), 1, lambda: fame.hall_of_fame({"unit": "week"}))["upload"]
check("28 December to 3 January is one week", [r["v"] for r in f["top"]] == [100, 7, 5], f["top"])
check("  … and the current one in it", f["current"] == {"rank": 1, "v": 100}, f["current"])
r = at(local(2027, 1, 2, 12), 1, lambda: queries.stats({"period": "all"}))["records"]["best_week"]
check("  … also as the best week", r["v"] == 100 and r["first"] == local(2026, 12, 28, 0), r)
for unit, want in (("day", "2027-01-02"), ("week", "2026-12-28"), ("month", "2027-01")):
    check(f"the current {unit} is {want}", fame.current_unit(unit, local(2027, 1, 2, 12)) == want)

print("— charts just after midnight")
for now in (local(2027, 1, 5, 0, 10), local(2027, 1, 5, 2, 50), local(2027, 1, 5, 12)):
    s = at(now, 1, lambda: queries.stats({"period": "all"}))
    for name, b in (("chart", s["series"]), ("uptime", s["uptime"]["timeline"])):
        days = [x["b"] for x in b]
        check(f"{time.strftime('%H:%M', time.localtime(now))}: the {name} ends today, each day once",
              days[-1] == "2027-01-05" and len(days) == len(set(days)), days[-3:])

print("— seeding time of part of a day")
d = utc(2027, 2, 1)
fill(1, "seed_day", [(d + i * DAY, "a" * 40, DAY) for i in range(9)] + [(d + 9 * DAY, "a" * 40, 23 * HOUR)])
now = d + 9 * DAY + 23 * HOUR   # seeding all the time, and it's 23:00 UTC


def seeded(**query):
    def run():
        con = database.db()
        r = queries.Range(query, d)
        v = con.execute(f"SELECT {r.seed_sum(d)} FROM seed_day WHERE day >= ? AND day <= ?", (r.d0, r.end)).fetchone()[0]
        con.close()
        return round(v / HOUR, 2)
    return at(now, 1, run)


check("24 h is 24 hours, not 47", seeded(period="day") == 24, seeded(period="day"))
check("7 days is 7 days", seeded(period="week") == 7 * 24, seeded(period="week"))
check("everything is everything", seeded(period="all") == 9 * 24 + 23, seeded(period="all"))
part = {"from": str(d + 2 * DAY + 6 * HOUR), "to": str(d + 2 * DAY + 9 * HOUR)}
check("3 hours of one day are 3 hours", seeded(**part) == 3, seeded(**part))

print("— free disk space of several instances")
h = local(2027, 1, 5, 10)
two_instances()
fill(1, "disk_hour", [(h - 3 * HOUR, 1000 * GB, 2000 * GB, "/a"), (h - 2 * HOUR, 900 * GB, 2000 * GB, "/a"),
                      (h, 800 * GB, 2000 * GB, "/a")])
fill(2, "disk_hour", [(h - 2 * HOUR, 3000 * GB, 0, "/b"), (h - HOUR, 3100 * GB, 0, "/b")])


def disk():
    con = view.view_db("all")
    rows = [tuple(r) for r in con.execute("SELECT hour, free / 1000000000, total / 1000000000, path FROM disk_hour ORDER BY hour")]
    con.close()
    return [(int((t - h) / HOUR), *r) for t, *r in rows]


want = [(-3, 1000, 2000, "/a"), (-2, 3900, 0, "/a + /b"), (-1, 4000, 0, "/a + /b"), (0, 3900, 0, "/a + /b")]
check("an hour without a reading counts with the last one", disk() == want, disk())
check("no size, if one of the disks doesn't say its own", disk()[-1][2] == 0, disk())
two_instances(active=False)
check("a removed instance's disk stops at its last reading", disk()[-1] == (0, 800, 2000, "/a"), disk())

print("— two instances on the same disk")
two_instances()
MB = 10**6
one = [(h - k * HOUR, (1000 + 5 * k) * GB, 2000 * GB, "/disk/tv") for k in range(6, -1, -1)]   # filling up


def second(rows):
    fill(2, "disk_hour", rows)
    view._SHARED.clear()
    return disk()


alone = [(-k, 1000 + 5 * k, 2000, "/disk/tv") for k in range(6, -1, -1)]
fill(1, "disk_hour", one)
got = second([(t, free - 300 * MB, total, "/disk/films") for t, free, total, _ in one])
check("its free space counts once", got == alone, got)
got = second([(t, free - 300 * MB, 0, "/downloads") for t, free, total, _ in one])
check("  … also if only qBittorrent can say how much is free (Docker, a NAS)", [r[1] for r in got] ==
      [r[1] for r in alone], got)
got = second([(t, free - (40 * GB if t == h - 2 * HOUR else 0), total, "/disk/films") for t, free, total, _ in one])
check("  … and in an hour when a download came between the two readings", got == alone, got)
fill(1, "disk_hour", one[:4])
got = second([(t, free, total, "/disk/films") for t, free, total, _ in one])
check("  … with the newer reading, when one of them is away", [r[1] for r in got] == [r[1] for r in alone], got)
fill(1, "disk_hour", one)
got = second([(t, free, 4000 * GB, "/other") for t, free, total, _ in one])
check("a disk of another size is another disk", got[-1][1:3] == (2000, 6000), got)
got = second([(t, free + 30 * GB, total, "/twin") for t, free, total, _ in one])
check("one of the same size with other free space, too", got[-1][1:3] == (2030, 4000), got)
got = second([(t, free + (700 * GB if t < h - 2 * HOUR else 0), total, "/old" if t < h - 2 * HOUR else "/disk/films")
              for t, free, total, _ in one])
check("moved to the same disk: two disks before, one since", [r[1] for r in got] ==
      [2760, 2750, 2740, 2730, 1010, 1005, 1000], got)

print("— ratio goals")
two_instances()
cols = [r[1] for r in database.db(UNIT / "stats.db").execute("PRAGMA table_info(torrents)")]
for iid, hashes in ((1, "ab"), (2, "cd")):
    fill(iid, "torrents", [[{"hash": x * 40, "name": x, "ratio": 3.0, "category": "", "last_seen": h}.get(c, 0)
                            for c in cols] for x in hashes])
said = []
with mock.patch.object(library, "notify", lambda *a: said.append(a)):
    library.library_change({"goals": {"default": 2}})
    con = view.view_db("all")
    library.goals_watch(con)
    con.close()
check("a changed goal announces no torrent that's already past it, in any instance", said == [], said)


class Half:
    """A qBittorrent that sets the first limit, then goes away."""
    limits = {"a" * 40: 0, "b" * 40: 60}   # different seeding time limits: two requests

    def get(self, path, **_):
        return [{"hash": x, "ratio_limit": -2, "seeding_time_limit": s} for x, s in self.limits.items()]

    def post(self, path, **form):
        if self.limits.pop("done", None):
            raise ConnectionError("gone")
        self.limits["done"] = 1


lib = {"goals": {"default": 2.0, "cats": {}}, "goal_limits": True, "limit_applied": {}}
try:
    library.apply_goal_limits(Half(), 1, lib)
except ConnectionError:
    pass
check("limits set before qBittorrent went away are remembered", len(lib["limit_applied"][1]) == 1, lib)

print("— two qBittorrents")
tv, films = tmpdir("tv"), tmpdir("films")   # two folders on this computer's disk
fake_qbt(18213, FAKE_QBT_TRACKER_STATUS="6", FAKE_QBT_SAVE_PATH=tv)
fake_qbt(18214, FAKE_QBT_TAG="Two", FAKE_QBT_SAVE_PATH=films)
app = App(18212, QBT_URL="http://127.0.0.1:18213", QBT_STATS_INTERVAL="2", QBT_STATS_HOSTS="qbt.example.home")
code, r = app.call("/api/instances/add", {"url": "http://127.0.0.1:18214", "login": "none", "name": "Two"})
state = lambda: {i["name"]: i["ok"] for i in app.get("/api/instances")["instances"]}
check("both record", code == 200 and wait_for(lambda: list(state().values()) == [True, True], 30), (r, state()))
paths = [wait_for(lambda: app.get(f"/api/stats?i={i}")["disk"]["path"], 20) for i in (1, 2)]
disk_all, real = app.get("/api/stats?i=all")["disk"], shutil.disk_usage(tv)
check("two folders on this computer's disk: All shows the disk once", paths == [str(tv), str(films)] and
      disk_all["total"] == real.total and abs(disk_all["free"] - real.free) < 5 * GB, (paths, disk_all, real))
tr = wait_for(lambda: app.get("/api/stats?i=1")["trackers"], 20)
check("an unreachable tracker (status 6) counts as failing", tr and all(t["failing"] and not t["working"] for t in tr), tr)


def status(host, path="/api/version", body=None):
    req = urllib.request.Request(f"http://127.0.0.1:18212{path}", data=body, headers={"Host": host, "X-QBT-Stats": "1"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


print("— names from a reverse proxy")
for host, want in (("qbt.example.home", 200), ("qbt.example.home:443", 200), ("QBT.example.home:8443", 200),
                   ("qbt.example.home:18212", 200), ("evil.example.com", 403), ("evil.example.com:18212", 403),
                   ("qbt.example.home.evil.com", 403), ("192.168.1.5", 403), ("192.168.1.5:18212", 200),
                   ("", 403), ("[::1]", 403)):
    check(f"{host or '(none)'}: {want}", status(host) == want, status(host))
check("through the proxy, nothing can be changed", status("qbt.example.home", "/api/action", b"{}") == 403
      and status("qbt.example.home", "/api/library", b"{}") == 403)

print("— tabs closed while loading")
for path in ("/", "/api/stats?period=all", "/world.json", "/api/fame") * 5:
    s = socket.create_connection(("127.0.0.1", 18212))
    s.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost:18212\r\n\r\n".encode())
    s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))   # close at once, with a reset
    s.close()

print("— goals as limits while one is away")
limits = lambda port: [f["ratioLimit"] for p, f in fake_get(port, "/fake/actions") if p == "torrents/setShareLimits"]
applied = lambda: json.loads((app.data / "library.json").read_text())
app.call("/api/library", {"goals": {"default": 3}})
fake_get(18214, "/fake/away?seconds=0")
wait_for(lambda: not state()["Two"], 20)
r = app.get("/api/share-limits?goals=1")
check("the preview shows the others, and who's away", r["away"] == ["Two"] and r["changes"] and r["global"], r)
code, r = app.call("/api/library", {"goals": {"default": 4}, "goal_limits": True})
check("goals are saved, and who follows later is said", code == 200 and r["later"] == ["Two"], (code, r))
check("  … the other one has them at once", set(limits(18213)) == {"4"} and applied()["limit_applied"], limits(18213))
check("  … the one away has none", limits(18214) == [])
fake_get(18214, "/fake/away")
check("  … until it's back", wait_for(lambda: set(limits(18214)) == {"4"} and applied()["limit_applied_more"], 30))
fake_get(18214, "/fake/away?seconds=0")
wait_for(lambda: not state()["Two"], 20)
code, r = app.call("/api/library", {"goal_limits": False})
check("turned off while it's away: saved", code == 200 and r["later"] == ["Two"] and not r["goal_limits"], (code, r))
fake_get(18214, "/fake/away")
check("  … its limits go back when it's back", wait_for(lambda: limits(18214)[-1] == "-2" and
                                                       not applied()["limit_applied_more"], 30), limits(18214))
code, r = app.call("/api/library", {"goals": {"default": 0}})
check("without the switch, nobody is waited for", code == 200 and r["later"] == [], r)

print("— a qBittorrent that hangs")
last_ok = lambda: int(q(app.data / "stats.db", "SELECT value FROM meta WHERE key = 'last_ok'"))
fake_get(18214, "/fake/away?seconds=15")
time.sleep(3)   # by now, collecting from it hangs
seen = set()
end = time.time() + 9
while time.time() < end:
    seen.add(last_ok())
    time.sleep(0.2)
check("the other one is still collected every 2 seconds", len(seen) >= 4, sorted(seen))
fake_get(18214, "/fake/away")

log = app.log_text()
check("no errors in the log", "Traceback" not in log and "Exception occurred" not in log and "request failed" not in log,
      log[-1500:])
finish()
