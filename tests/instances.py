"""Several qBittorrent instances, end to end, against pretend qBittorrents:

  1. adding, testing, renaming, removing and deleting instances; logins (API key, user + password, a login in
     front of the Web UI, a path in the address) and that a wrong password is tried only once;
  2. every instance records into its own file; one going down doesn't stop the others;
  3. All adds the instances up, every page request answers for one instance and for All, actions go to the
     instance that has the torrent.

    python tests/instances.py        (about two minutes; ports 18120-18129)
"""
import json
import os
import stat
import sys
import time

from harness import App, FAILS, check, close, fake_logins, fake_qbt, finish, q, stop, wait_for

AP = 18120
A, B, C, D = 18121, 18122, 18123, 18124

fa = fake_qbt(A)
fb = fake_qbt(B, FAKE_QBT_TAG="SB", FAKE_QBT_PREFIX="/qbittorrent", FAKE_QBT_USER="seed", FAKE_QBT_PASS="right",
              FAKE_QBT_BASIC="box:gate")
fc = fake_qbt(C, FAKE_QBT_TAG="NAS", FAKE_QBT_KEY="k3y")
fd = fake_qbt(D, FAKE_QBT_TAG="TYPO")
app = App(AP, QBT_URL=f"http://127.0.0.1:{A}", QBT_STATS_INTERVAL="5")
data = app.data


def inst(iid):
    return next((i for i in app.get("/api/instances")["instances"] if i["id"] == iid), {})


print("— instances and logins")
r = app.get("/api/instances")
check("one instance at first, named after this computer", len(r["instances"]) == 1 and r["instances"][0]["name"], r)
SB = {"url": f"http://127.0.0.1:{B}/qbittorrent/", "login": "user", "user": "seed", "pass": "wrong",
      "basic_user": "box", "basic_pass": "gate", "name": "Seedbox"}
code, r = app.call("/api/instances/test", SB)
check("wrong password: 'login'", r.get("result") == "login", r)
check("  … one login attempt only", fake_logins(B)["failed"] == 1, fake_logins(B))
code, r = app.call("/api/instances/test", {**SB, "pass": "right", "basic_pass": "nope"})
check("wrong login in front of the Web UI: not ok", r.get("result") != "ok", r)
code, r = app.call("/api/instances/test", {**SB, "pass": "right"})
check("path + user + password + basic auth: ok", r.get("result") == "ok" and r.get("version"), r)
code, r = app.call("/api/instances/add", {**SB, "pass": "right"})
check("add the seedbox", code == 200 and r.get("id") == 2 and r.get("name") == "Seedbox", r)
check("  … no secret in the answer", "right" not in json.dumps(r) and "gate" not in json.dumps(r), r)
if os.name != "nt":
    mode = stat.S_IMODE((data / "instances.json").stat().st_mode)
    check("  … instances.json readable only by you", mode == 0o600, oct(mode))
code, r = app.call("/api/instances/add", {**SB, "url": f"http://127.0.0.1:{B}/qbittorrent", "pass": "right"})
check("the same one twice is refused", code == 400 and "already" in r.get("error", ""), r)
code, r = app.call("/api/instances/add", {"url": f"http://127.0.0.1:{C}", "login": "key", "key": "bad"})
check("a wrong API key is refused", code == 400, r)
code, r = app.call("/api/instances/add", {"url": f"http://127.0.0.1:{C}", "login": "key", "key": "k3y", "name": "NAS"})
check("add with an API key", code == 200 and r.get("id") == 3, r)
check("  … gets a colour of its own", r.get("color") not in (inst(1)["color"], inst(2)["color"]), r)
code, r = app.call("/api/instances/add", {"url": f"http://127.0.0.1:{D}", "login": "none", "name": "Typo"})
code, r = app.call("/api/instances/remove", {"id": 4})
check("removing one that recorded nothing deletes it", r.get("deleted") is True and not (data / "stats-4.db").exists(), r)
stop(fd)
code, r = app.call("/api/instances/update", {"id": 2, "name": "  My   seedbox ", "color": "#123456"})
check("rename and recolour", r.get("name") == "My seedbox" and r.get("color") == "#123456", r)
code, r = app.call("/api/instances/update", {"id": 1, "name": "This Mac"})
check("rename the first instance", r.get("name") == "This Mac", r)
code, r = app.call("/api/instances/update", {"id": 2, "url": f"http://127.0.0.1:{B}/qbittorrent", "login": "user",
                                             "user": "seed", "pass": "", "basic_user": "box", "basic_pass": ""})
check("editing keeps the saved secrets for the same address", code == 200, r)
code, r = app.call("/api/instances/update", {"id": 2, "url": f"http://127.0.0.1:{C}", "login": "user", "user": "seed", "pass": ""})
check("a saved password is never sent to a new address", code == 400, r)
code, r = app.call("/api/instances/remove", {"id": 1})
check("the first instance can't be removed", code == 400, r)
code, r = app.call("/api/instances/test", {"url": "http://example.com:8080", "login": "none"})
check("plain http on the internet warns", r.get("plain_http") is True, r)
code, r = app.call("/api/instances/test", {"url": "http://192.168.1.20:8080", "login": "none"})
check("plain http at home doesn't", r.get("plain_http") is False, r)

print("— recording")
ok = wait_for(lambda: all(inst(i).get("ok") for i in (1, 2, 3)), 40)
for iid, f in ((1, "stats.db"), (2, "stats-2.db"), (3, "stats-3.db")):
    check(f"instance {iid} records into {f}", (data / f).exists() and (q(data / f, "SELECT COUNT(*) FROM torrents") or 0) > 0
          and (q(data / f, "SELECT COUNT(*) FROM speed_raw") or 0) > 0, inst(iid))
check("each file has its own qBittorrent's torrents",
      (q(data / "stats-2.db", "SELECT MIN(name) FROM torrents") or "").startswith("SB ")
      and not q(data / "stats.db", "SELECT COUNT(*) FROM torrents WHERE name LIKE 'SB %'"))
wait_for(lambda: (q(data / "stats-3.db", "SELECT SUM(up) FROM torrent_hour") or 0) > 0, 30)
stop(fc)
b1, b2 = q(data / "stats.db", "SELECT MAX(t) FROM speed_raw"), q(data / "stats-2.db", "SELECT MAX(t) FROM speed_raw")
check("NAS down: shown, with the reason", wait_for(lambda: inst(3).get("ok") is False and inst(3).get("error"), 30), inst(3))
check("  … the others keep recording", wait_for(lambda: q(data / "stats.db", "SELECT MAX(t) FROM speed_raw") > b1
                                                and q(data / "stats-2.db", "SELECT MAX(t) FROM speed_raw") > b2, 30))
check("  … its downtime counts as 'stopped'", wait_for(lambda: (q(data / "stats-3.db", "SELECT SUM(stopped) FROM uptime_hour") or 0) > 0, 30))
fc = fake_qbt(C, FAKE_QBT_TAG="NAS", FAKE_QBT_KEY="k3y")
check("NAS back: fine again", wait_for(lambda: inst(3).get("ok") is True, 30), inst(3))

print("— All")
time.sleep(12)   # a few more collections, so every instance has traffic
S = {i: app.get(f"/api/stats?period=day&i={i}") for i in ("1", "2", "3", "all")}
check("no i= means All with several", len(app.get("/api/stats?period=day")["torrents"]) == len(S["all"]["torrents"]))
code, r = app.call("/api/stats?i=9")
check("an unknown instance is a 400", code == 400, r)
tot = lambda r, k: sum(t.get(k) or 0 for t in r["torrents"])
for k in ("up", "down"):
    check(f"All's torrents {k} = the instances' added up", close(tot(S["all"], k), sum(tot(S[i], k) for i in "123")),
          (tot(S["all"], k), [tot(S[i], k) for i in "123"]))
check("All's totals = the instances' added up", close(S["all"]["totals"]["up"], sum(S[i]["totals"]["up"] for i in "123")))
check("All lists every instance's torrents, with its instance", len(S["all"]["torrents"]) == sum(len(S[i]["torrents"]) for i in "123")
      and {t.get("inst") for t in S["all"]["torrents"]} == {1, 2, 3})
by = {x["id"]: x["up"] for x in S["all"].get("by_instance", [])}
check("By instance: one row each, adding up", set(by) == {1, 2, 3} and close(sum(by.values()), S["all"]["totals"]["up"]), by)
for dim in ("country", "isp"):
    rows = lambda r: r["dims"].get(dim)
    if not isinstance(rows(S["all"]), list) or not rows(S["all"]) or not isinstance(rows(S["all"])[0], dict):
        continue   # not a top list in this period's answer
    get = lambda r: {x["key"]: x.get("up") or 0 for x in (rows(r) if isinstance(rows(r), list) else [])}
    a, parts = get(S["all"]), [get(S[i]) for i in "123"]
    bad = [k for k in list(a)[:8] if not close(a[k], sum(p.get(k, 0) for p in parts))]
    check(f"{dim}: All = the instances added up", not bad, bad)
sp = {i: app.get(f"/api/speed?span=3600&i={i}") for i in ("1", "2", "3", "all")}
# point by point, where all three recorded (they start at different times): All = the three added up
pts = {i: {p["t"]: p["up"] for p in sp[i]["points"]} for i in sp}
both = sorted(set(pts["all"]).intersection(*(pts[i] for i in "123")))[1:-1]   # leave out the partly recorded ends
bad = [(t, pts["all"][t], [pts[i][t] for i in "123"]) for t in both
       if not close(pts["all"][t], sum(pts[i][t] for i in "123"), 0.05)]
check("speed history: All = the instances added up, point by point", len(both) >= 1 and not bad, (len(both), bad[:3]))
check("short speed history for All", len(app.get("/api/speed?span=300&i=all")["points"]) > 3)
lv = app.get("/api/live?i=all")
check("live for All: every instance's torrents, tagged", {t["inst"] for t in lv["torrents"]} == {1, 2, 3})
sb = next(t for t in S["all"]["torrents"] if t["name"].startswith("SB "))
for sel in ("all", "2"):
    code, d = app.call(f"/api/torrent?hash={sb['hash']}&i={sel}")
    check(f"a seedbox torrent's details from i={sel} reach the seedbox", code == 200 and "peers" in d and "error" not in d, d)
for path in ("/api/fame", "/api/fame?p=all", "/api/series?dim=country&key=ch", "/api/dimsearch?dim=country&q=sw&f=up",
             "/api/country?cc=ch", "/api/stats?period=all", "/api/stats?period=week&f=cat:Linux"):
    code, r = app.call(path + ("&" if "?" in path else "?") + "i=all")
    check(f"{path} for All", code in (200, 404) and not (isinstance(r, dict) and r.get("error") == "internal error"), (code, r))
m1, ma = app.get("/metrics?i=1"), app.get("/metrics")
val = lambda t, k: float(next(x.split()[1] for x in t.splitlines() if x.startswith(k + " ")))
check("/metrics counts All by default", val(ma, "qbt_stats_uploaded_bytes_total") > val(m1, "qbt_stats_uploaded_bytes_total"))

print("— actions")
code, r = app.call("/api/action", {"action": "stop", "hashes": [sb["hash"]], "i": "all"})
check("pausing a seedbox torrent from All goes to the seedbox", code == 200 and r.get("count") == 1, r)
code, r = app.call("/api/action", {"action": "set_up_limit", "limit": 1000, "i": "all"})
check("the upload limit needs one instance", code == 400, r)

print("— removing, and a password changed on the seedbox")
code, r = app.call("/api/instances/remove", {"id": 3})
check("removing the NAS keeps its statistics", r.get("deleted") is False and (data / "stats-3.db").exists(), r)
r = app.get("/api/stats?period=day&i=all")
check("  … they still count in All", any(t["name"].startswith("NAS ") for t in r["torrents"]))
m = q(data / "stats-3.db", "SELECT MAX(t) FROM speed_raw")
time.sleep(8)
check("  … and it no longer records", q(data / "stats-3.db", "SELECT MAX(t) FROM speed_raw") == m and not inst(3).get("recording"))
code, r = app.call("/api/instances/reconnect", {"id": 3})
check("record again", wait_for(lambda: q(data / "stats-3.db", "SELECT MAX(t) FROM speed_raw") > m, 20))
app.call("/api/instances/remove", {"id": 3})
code, r = app.call("/api/instances/delete", {"id": 3, "confirm": "nas"})
check("deleting needs the exact name", code == 400, r)
code, r = app.call("/api/instances/delete", {"id": 3, "confirm": "NAS"})
check("deleting moves the file to deleted/", code == 200 and not (data / "stats-3.db").exists()
      and list((data / "deleted").glob("stats-3-*.db")), r)
stop(fb)
fb = fake_qbt(B, FAKE_QBT_TAG="SB", FAKE_QBT_PREFIX="/qbittorrent", FAKE_QBT_USER="seed", FAKE_QBT_PASS="changed",
              FAKE_QBT_BASIC="box:gate")
check("password changed on the seedbox: tried once, then it stops",
      wait_for(lambda: "check the login" in (inst(2).get("error") or ""), 30) and (time.sleep(12) or True)
      and fake_logins(B)["failed"] == 1, (fake_logins(B), inst(2)))
log = app.log_text()
check("no errors in the log", "Traceback" not in log and "request failed" not in log, log[-1500:])
finish()
