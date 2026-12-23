"""What differs between qBittorrent versions, and what must not go wrong with any of them, end to end against
pretend qBittorrents that answer like 5.1, 5.2 and 5.3:

  1. a wrong password is tried once, so qBittorrent doesn't ban this computer; the right one works;
  2. share limits are set, and a torrent keeps what it does at its limit;
  3. a torrent that was added and finished between two checks counts; older ones aren't counted as new;
  4. the same torrent in two instances: details and actions use the one whose row All shows;
  5. another device can't have a saved login sent to a new address.

    python tests/versions.py        (about half a minute; ports 18160-18169)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from harness import App, check, fake_get, fake_logins, fake_qbt, finish, q, tmpdir, wait_for

VERSIONS = ("5.1.4", "5.2.3", "5.3.1")
AP, BAD, GOOD = 18160, 18161, 18165   # BAD, GOOD: one port per version from here

for n, v in enumerate(VERSIONS):   # all at once: they mostly wait
    fake_qbt(GOOD + n, FAKE_QBT_VERSION=v, FAKE_QBT_USER="me", FAKE_QBT_PASS="right")
fake_qbt(BAD, FAKE_QBT_VERSION="5.1.4", FAKE_QBT_USER="me", FAKE_QBT_PASS="right")
fake_qbt(BAD + 1, FAKE_QBT_VERSION="5.2.3", FAKE_QBT_USER="me", FAKE_QBT_PASS="right")
LOGIN = {"QBT_USER": "me", "QBT_STATS_INTERVAL": "3"}
wrong = [App(AP, QBT_URL=f"http://127.0.0.1:{BAD}", QBT_PASS="wrong", **LOGIN),
         App(AP + 3, QBT_URL=f"http://127.0.0.1:{BAD + 1}", QBT_PASS="wrong", **LOGIN)]
started = time.time()
main = App(AP + 4, QBT_URL=f"http://127.0.0.1:{GOOD}", QBT_PASS="right", **LOGIN)

print("— the same torrents in three instances, one per version")
for n, v in enumerate(VERSIONS[1:], 1):
    code, r = main.call("/api/instances/add", {"url": f"http://127.0.0.1:{GOOD + n}", "login": "user", "user": "me",
                                               "pass": "right", "name": f"v{v}"})
    check(f"{v}: the right password works", code == 200, r)
insts = lambda: main.get("/api/instances")["instances"]
check("all three record", wait_for(lambda: len(insts()) == 3 and all(i["ok"] for i in insts()), 30), insts())
actions = lambda i: fake_get(GOOD + i - 1, "/fake/actions")

h = main.get("/api/stats?i=1")["torrents"][0]["hash"]
for i in (3, 1, 2):   # whichever checked last, the instance shown gets it, and no other
    before = {k: len(actions(k)) for k in (1, 2, 3)}
    code, r = main.call("/api/action", {"action": "stop", "hashes": [h], "i": "all", "insts": {h: i}})
    got = [k for k in (1, 2, 3) if len(actions(k)) > before[k]]
    check(f"pausing the row of instance {i} goes to it alone", code == 200 and got == [i], (code, r, got))
before = {k: len(actions(k)) for k in (1, 2, 3)}
code, r = main.call("/api/action", {"action": "delete", "hashes": [h], "i": "all"})
check("without saying which one, nothing is guessed", code == 400 and "several instances" in r["error"], r)
code, r = main.call("/api/action", {"action": "delete", "hashes": [h], "i": "all", "insts": {h: 9}})
check("an instance that doesn't have it: no other one instead", code == 400, r)
check("  … and nothing was removed", all(len(actions(k)) == before[k] for k in (1, 2, 3)))
d = main.get(f"/api/torrent?hash={h}&i=all")
check("details say which instance they're from, and reach it", d["torrent"].get("inst") in (1, 2, 3) and "live" in d
      and "live_error" not in d, d.get("live_error"))

print("— share limits")
for i, v in enumerate(VERSIONS, 1):
    port = GOOD + i - 1
    code, r = main.call("/api/action", {"action": "set_share_limit", "ratio": 1.5, "hashes": [h], "i": str(i)})
    form = actions(i)[-1][1]
    check(f"{v}: a share limit is set", code == 200 and form.get("ratioLimit") == "1.5", (code, r))
    now = main.get(f"/api/torrent?hash={h}&i={i}")["live"]
    check(f"{v}:   … and qBittorrent has it", now["ratio_limit"] == 1.5, now)

print("— each torrent keeps what it does at its limit")
os.environ["QBT_STATS_DIR"] = str(tmpdir("unit"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from qbtstats import library  # noqa: E402


class Q:
    sent = []

    def get(self, path, **_):
        return [{"hash": "a", "seeding_time_limit": 60, "share_limit_action": "Remove",
                 "share_limits_mode": "MatchAll"},
                {"hash": "b"}]

    def post(self, path, **form):
        self.sent.append(form)


library.set_share_limits(Q(), ["a", "b"], 2)
kept = {f["hashes"]: (f["seedingTimeLimit"], f["shareLimitAction"], f["shareLimitsMode"]) for f in Q.sent}
check("its action, mode and time limit are sent back", kept == {"a": (60, "Remove", "MatchAll"),
                                                                "b": (-2, "Default", "Default")}, kept)

print("— a torrent added and finished between two checks")
db = main.data / "stats.db"
old = q(db, "SELECT COALESCE(SUM(down), 0) FROM torrent_hour")
check("torrents from before aren't counted as new", old < 10**9, old)
new = "c" * 40
fake_get(GOOD, f"/fake/add?hash={new}&downloaded=4000000000")
down = lambda: q(db, "SELECT SUM(down) FROM torrent_hour WHERE hash = ?", (new,))
check("all of its download counts", wait_for(lambda: down() == 4 * 10**9, 20), down())
time.sleep(7)
check("  … once", down() == 4 * 10**9, down())
by_isp = q(db, "SELECT SUM(down) FROM td_day WHERE hash = ? AND dim = 'isp'", (new,))
check("  … also in the countries and providers", by_isp == 4 * 10**9, by_isp)

print("— a wrong password")
time.sleep(max(0, 20 - (time.time() - started)))   # several collections and speed checks
for a, port, v in zip(wrong, (BAD, BAD + 1), VERSIONS):
    check(f"{v}: tried once", fake_logins(port)["failed"] == 1, fake_logins(port))
    check(f"{v}:   … and the page says so", "check the login" in (a.get("/api/stats")["qbt_error"] or ""))

print("— another device and the saved login")


def remote(app, path, body):
    """The page on another device: the same request, by the computer's address instead of localhost."""
    req = urllib.request.Request(f"http://127.0.0.1:{app.port}{path}", data=json.dumps(body).encode(), headers={
        "Host": f"192.168.1.5:{app.port}", "X-QBT-Stats": "1", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def with_settings(port, saved, **env):
    d = tmpdir("remote")
    (d / "settings.json").write_text(json.dumps({"QBT_URL": "http://127.0.0.1:9", **saved}))
    return App(port, data=d, QBT_URL=None, QBT_STATS_REMOTE_SETTINGS="1", QBT_STATS_LAN="1", **env)


saved = lambda a: json.loads((a.data / "settings.json").read_text())
NEW = {"qbt_url": "http://127.0.0.1:10", "port": AP + 8}
a = with_settings(AP + 8, {"QBT_API_KEY": "k3y", "QBT_BASIC_USER": "box", "QBT_BASIC_PASS": "gate"})
code, r = remote(a, "/api/settings", NEW)
check("a new address without a login: refused", code == 400 and "choose the login again" in r["error"], (code, r))
code, r = remote(a, "/api/settings", {**NEW, "login": "key"})
check("a new address with the saved key: refused", code == 400 and "enter the API key again" in r["error"], (code, r))
check("  … nothing was changed", saved(a)["QBT_URL"] == "http://127.0.0.1:9" and saved(a)["QBT_API_KEY"] == "k3y",
      saved(a))
fixed = with_settings(AP + 9, {}, QBT_API_KEY="k3y")
code, r = remote(fixed, "/api/settings", {**NEW, "port": AP + 9, "login": "key", "key": "other"})
check("a login set outside the settings: refused", code == 400 and "outside these settings" in r["error"], (code, r))
code, r = remote(a, "/api/settings", {"qbt_url": "http://127.0.0.1:9", "port": AP + 8, "alerts": True})
check("the same address keeps the login", code == 200 and saved(a)["QBT_API_KEY"] == "k3y"
      and saved(a)["QBT_BASIC_PASS"] == "gate", (code, r))
time.sleep(1)
wait_for(lambda: a.call("/api/version")[0] == 200, 30)   # it restarts with the new settings
code, r = remote(a, "/api/settings", {**NEW, "login": "key", "key": "other"})
check("a new address with a new key: saved, without the old logins", code == 200 and saved(a)["QBT_API_KEY"] == "other"
      and "QBT_BASIC_PASS" not in saved(a), (code, r, sorted(saved(a))))

for a in (main, *wrong, fixed):
    log = a.log_text()
    check("no errors in the log", "Traceback" not in log and "request failed" not in log, log[-1500:])
finish()
