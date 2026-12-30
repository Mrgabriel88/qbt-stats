"""A pretend qBittorrent Web API for screenshots and demos: serves the torrents of a demo data folder
(see demo_data.py) with made-up live speeds. Nothing is downloaded or uploaded.

    python3 scripts/fake_qbittorrent.py /tmp/qbt-demo      (listens on http://127.0.0.1:18080)

For testing several instances and seedbox logins, environment variables change how it answers:
    FAKE_QBT_PORT=18081        another port
    FAKE_QBT_PREFIX=/qbittorrent   the Web UI under a path, as behind a seedbox's reverse proxy
    FAKE_QBT_USER / FAKE_QBT_PASS  require a login (a session cookie); after 5 failed logins it bans, like qBittorrent
    FAKE_QBT_KEY=...           require this API key (Authorization: Bearer)
    FAKE_QBT_BASIC=user:pass   require a login in front of the Web UI (HTTP basic auth), as some seedboxes do
    FAKE_QBT_TAG=Seedbox       put this before every torrent name (and hash), to tell instances apart
    FAKE_QBT_VERSION=5.1.4     answer like this version (default 5.2.3). 5.2 answers a wrong login with 401 and needs
                               shareLimitAction in torrents/setShareLimits; 5.3 needs shareLimitsMode too

    FAKE_QBT_SAVE_PATH=/tmp    the download folder it reports, for the free disk space (default /srv/torrents)
    FAKE_QBT_TRACKER_STATUS=6  what every tracker's status is (default 2, working; 5.2 added 5 error, 6 unreachable)

For tests: GET /fake/logins counts the logins, /fake/actions lists the changes asked for, and
/fake/add?hash=…&downloaded=… adds a finished torrent, as if it had just been added and downloaded;
/fake/away?seconds=N lets every request hang for N seconds and then closes it without an answer; without seconds, it
answers again.
"""
import base64
import os
import json
import random
import socketserver
import sqlite3
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = sys.argv[1] + "/stats.db" if len(sys.argv) > 1 else "demo-data/stats.db"
E = os.environ.get
PORT, PREFIX = int(E("FAKE_QBT_PORT", "18080")), E("FAKE_QBT_PREFIX", "").rstrip("/")
USER, PASS, KEY, BASIC = E("FAKE_QBT_USER"), E("FAKE_QBT_PASS", ""), E("FAKE_QBT_KEY"), E("FAKE_QBT_BASIC")
VERSION = E("FAKE_QBT_VERSION", "5.2.3")
V = tuple(int(x) for x in VERSION.split(".")[:2])
SESSIONS, FAILED = set(), {"n": 0}
AWAY = {"seconds": None}
ADDED, ACTIONS = [], []   # torrents added with /fake/add; changes asked for: [path, form]
CHANGES = {"torrents/stop", "torrents/start", "torrents/delete", "torrents/setUploadLimit", "torrents/setShareLimits"}
TAG = E("FAKE_QBT_TAG", "")
LOGINS = {"ok": 0, "failed": 0}   # counted for tests: GET /fake/logins
START = time.time()
# preferences the dashboard may change (IP filter, banned IPs); kept in memory only
PREFS = {"save_path": E("FAKE_QBT_SAVE_PATH", "/srv/torrents"), "up_limit": 0, "dl_limit": 0, "ip_filter_enabled": False,
         "ip_filter_path": "", "banned_IPs": "", "max_ratio_enabled": True, "max_ratio": 2, "max_ratio_act": 0}
# share limits per torrent (ratio, seeding time, inactive seeding time): -2 = like the global limit;
# then what happens at a limit (5.2) and how the limits combine (5.3)
LIMITS = {}
NO_LIMITS = (-2, -2, -2, "Default", "Default")
LIMIT_KEYS = ("ratio_limit", "seeding_time_limit", "inactive_seeding_time_limit", "share_limit_action",
              "share_limits_mode")[:5 if V >= (5, 3) else 4 if V >= (5, 2) else 3]
rnd = random.Random()
# made-up peers: a mix of home providers, VPN exits and servers, so the torrent drawer has a crowd
DEMO_PEERS = [("83.77.12.40", "ch", "Switzerland"), ("178.197.230.9", "ch", "Switzerland"),
              ("88.27.104.5", "es", "Spain"), ("79.116.40.21", "es", "Spain"), ("2.26.8.14", "es", "Spain"),
              ("91.64.88.3", "de", "Germany"), ("185.220.101.7", "de", "Germany"), ("1.12.4.4", "cn", "China"),
              ("73.162.9.200", "us", "United States"), ("98.207.11.4", "us", "United States"),
              ("2.26.89.30", "nl", "Netherlands"), ("86.81.20.17", "nl", "Netherlands"),
              ("81.13.70.2", "fr", "France"), ("190.18.4.9", "", "")]


def torrents():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("SELECT * FROM torrents ORDER BY uploaded DESC")]
    if TAG:
        for r in rows:
            r["name"], r["hash"] = f"{TAG} {r['name']}", (TAG.encode().hex() + r["hash"])[:40]
    con.close()
    out = []
    t = time.time()
    for i, r in enumerate(rows):
        speed = int(max(0, 9e6 / (i + 1) * (0.6 + 0.4 * rnd.random()))) if i < 9 else 0
        out.append({"hash": r["hash"], "name": r["name"], "size": r["size"], "added_on": r["added_on"],
                    "uploaded": r["uploaded"] + int(9e6 / (i + 1) * (t - START)), "downloaded": r["downloaded"],
                    "seeding_time": r["seeding_time"] + int(t - START), "ratio": r["ratio"],
                    "state": "uploading" if speed else "stalledUP", "upspeed": speed, "dlspeed": 0,
                    "num_seeds": rnd.randint(0, 3), "num_leechs": rnd.randint(1, 25) if speed else 0,
                    "num_complete": r["num_complete"], "num_incomplete": r["num_incomplete"],
                    "category": r["category"], "tags": r["tags"], "progress": 1, "total_wasted": r["total_wasted"],
                    "last_activity": int(t), "tracker": "https://" + (r["tracker"] or "") + "/announce",
                    "save_path": "/srv/torrents", "up_limit": -1, "dl_limit": -1, "amount_left": 0,
                    **dict(zip(LIMIT_KEYS, LIMITS.get(r["hash"], NO_LIMITS)))})
    return out + [{**out[-1], **a} for a in ADDED]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        body = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def deny(self, code, text=""):
        self.send_response(code)
        if code == 401 and BASIC:
            self.send_header("WWW-Authenticate", 'Basic realm="seedbox"')
        self.end_headers()
        self.wfile.write(text.encode())

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/fake/logins":
            return self.reply(LOGINS)
        if u.path == "/fake/actions":
            return self.reply(ACTIONS)
        if u.path == "/fake/add":
            a = dict(urllib.parse.parse_qsl(u.query))
            ADDED.append({"hash": a["hash"], "name": "Just added", "added_on": int(time.time()), "uploaded": 0,
                          "downloaded": int(a["downloaded"]), "seeding_time": 0, "ratio": 0, "total_wasted": 0,
                          "upspeed": 0, "dlspeed": 0, "state": "stalledUP"})
            return self.reply("")
        if u.path == "/fake/away":
            n = dict(urllib.parse.parse_qsl(u.query)).get("seconds")
            AWAY["seconds"] = None if n is None else float(n)
            return self.reply("")
        if AWAY["seconds"] is not None:
            time.sleep(AWAY["seconds"])
            self.close_connection = True
            return None
        if PREFIX:
            if not u.path.startswith(PREFIX + "/"):
                return self.deny(404, "Not Found")
            u = u._replace(path=u.path[len(PREFIX):])
        auth = self.headers.get("Authorization", "")
        if BASIC and auth != "Basic " + base64.b64encode(BASIC.encode()).decode():
            return self.deny(401, "Unauthorized")
        p = u.path.removeprefix("/api/v2/")
        if p == "auth/login":
            if FAILED["n"] >= 5:
                return self.deny(403, "Your IP address has been banned after too many failed authentication attempts.")
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
            if USER and form.get("username") == USER and form.get("password") == PASS:
                sid = f"{random.getrandbits(64):x}"
                SESSIONS.add(sid)
                LOGINS["ok"] += 1
                self.send_response(204 if V >= (5, 2) else 200)
                self.send_header("Set-Cookie", f"SID={sid}; HttpOnly; path=/")
                self.end_headers()
                return self.wfile.write(b"" if V >= (5, 2) else b"Ok.")
            FAILED["n"] += 1
            LOGINS["failed"] += 1
            return self.deny(401, "Unauthorized") if V >= (5, 2) else self.reply("Fails.")
        if KEY and auth != f"Bearer {KEY}":
            return self.deny(401, "Unauthorized")
        if USER and not KEY:
            sid = next((c.split("=", 1)[1] for c in self.headers.get("Cookie", "").split("; ") if c.startswith("SID=")), None)
            if sid not in SESSIONS:
                return self.deny(403, "Forbidden")
        q = dict(urllib.parse.parse_qsl(u.query))
        ts = torrents()
        if p == "app/version":
            return self.reply("v" + VERSION)
        if p == "app/webapiVersion":
            return self.reply("2.15.1")
        if p == "app/preferences":
            return self.reply(PREFS)
        if p == "app/setPreferences":
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
            PREFS.update(json.loads(form.get("json", "{}")))
            return self.reply("")
        if p in CHANGES:
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
            ACTIONS.append([p, form])
        if p == "torrents/setShareLimits":
            need = ["shareLimitAction"] * (V >= (5, 2)) + ["shareLimitsMode"] * (V >= (5, 3))
            missing = [k for k in need if k not in form]
            if missing:
                return self.deny(400, "Missing required parameters: " + ", ".join(missing))
            for h in form["hashes"].split("|"):
                LIMITS[h] = (float(form["ratioLimit"]), int(form["seedingTimeLimit"]),
                             int(form["inactiveSeedingTimeLimit"]), form.get("shareLimitAction", "Default"),
                             form.get("shareLimitsMode", "Default"))
            return self.reply("")
        if p == "transfer/banPeers":
            return self.reply("")
        if p == "transfer/info":
            return self.reply({"up_info_speed": sum(t["upspeed"] for t in ts), "dl_info_speed": 0,
                               "up_rate_limit": 0, "dl_rate_limit": 0, "connection_status": "connected",
                               "dht_nodes": 412, "up_info_data": 0, "dl_info_data": 0})
        if p == "torrents/info":
            if q.get("hashes"):
                ts = [t for t in ts if t["hash"] in q["hashes"].split("|")]
            if q.get("filter") == "active":
                ts = [t for t in ts if t["upspeed"]]
            return self.reply(ts)
        if p == "sync/maindata":
            return self.reply({"rid": int(time.time()), "full_update": True,
                               "torrents": {t["hash"]: t for t in ts}, "server_state": {"connection_status": "connected"}})
        if p in ("sync/torrentPeers",):
            t = next((t for t in ts if t["hash"] == q.get("hash")), None)
            if not t or not t["upspeed"]:
                return self.reply({"rid": 1, "peers": {}})
            r = random.Random(q.get("hash"))   # the same made-up crowd for a torrent each time
            peers = {}
            for ip, cc, country in r.sample(DEMO_PEERS, r.randint(6, len(DEMO_PEERS))):
                up = r.choice([0, 0, r.randint(20_000, 3_000_000)])
                peers[f"{ip}:{r.randint(1024, 65000)}"] = {
                    "ip": ip, "port": 6881, "country_code": cc, "country": country,
                    "client": r.choice(["qBittorrent/5.1.2", "Transmission 4.0.6", "Deluge 2.1.1", "libtorrent/2.0.11"]),
                    "up_speed": up, "dl_speed": r.choice([0, r.randint(5_000, 400_000)]), "progress": r.random(),
                    "flags": r.choice(["D U", "u I", "X H"]), "connection": "BT"}
            return self.reply({"rid": 1, "peers": peers})
        if p in ("torrents/trackers",):
            t = next((t for t in ts if t["hash"] == q.get("hash")), None)
            return self.reply([{"url": t["tracker"], "status": int(E("FAKE_QBT_TRACKER_STATUS", "2")), "msg": "",
                                "num_seeds": t["num_complete"], "num_leeches": t["num_incomplete"]}] if t else [])
        if p == "torrents/properties":
            return self.reply({"save_path": "/srv/torrents", "comment": "", "piece_size": 4194304})
        if p == "log/peers":
            return self.reply([])
        return self.reply({})

    do_POST = do_GET


class Server(ThreadingHTTPServer):
    def server_bind(self):   # without Python's lookup of the computer's name, which can take a minute on macOS
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


Server(("127.0.0.1", PORT), H).serve_forever()
