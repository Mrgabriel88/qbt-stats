"""A pretend qBittorrent Web API for screenshots and demos: serves the torrents of a demo data folder
(see demo_data.py) with made-up live speeds. Nothing is downloaded or uploaded.

    python3 scripts/fake_qbittorrent.py /tmp/qbt-demo      (listens on http://127.0.0.1:18080)
"""
import json
import random
import sqlite3
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DB = sys.argv[1] + "/stats.db" if len(sys.argv) > 1 else "demo-data/stats.db"
START = time.time()
# preferences the dashboard may change (IP filter, banned IPs); kept in memory only
PREFS = {"save_path": "/srv/torrents", "up_limit": 0, "dl_limit": 0, "ip_filter_enabled": False,
         "ip_filter_path": "", "banned_IPs": "", "max_ratio_enabled": True, "max_ratio": 2, "max_ratio_act": 0}
# share limits per torrent (ratio, seeding time, inactive seeding time): -2 = like the global limit
LIMITS = {}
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
                    **dict(zip(("ratio_limit", "seeding_time_limit", "inactive_seeding_time_limit"),
                               LIMITS.get(r["hash"], (-2, -2, -2))))})
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, obj):
        body = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = u.path.removeprefix("/api/v2/")
        q = dict(urllib.parse.parse_qsl(u.query))
        ts = torrents()
        if p == "app/version":
            return self.reply("v5.2.3")
        if p == "app/webapiVersion":
            return self.reply("2.15.1")
        if p == "app/preferences":
            return self.reply(PREFS)
        if p == "app/setPreferences":
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
            PREFS.update(json.loads(form.get("json", "{}")))
            return self.reply("")
        if p == "torrents/setShareLimits":
            n = int(self.headers.get("Content-Length") or 0)
            form = dict(urllib.parse.parse_qsl(self.rfile.read(n).decode()))
            for h in form["hashes"].split("|"):
                LIMITS[h] = (float(form["ratioLimit"]), int(form["seedingTimeLimit"]),
                             int(form["inactiveSeedingTimeLimit"]))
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
            return self.reply([{"url": t["tracker"], "status": 2, "msg": "", "num_seeds": t["num_complete"],
                                "num_leeches": t["num_incomplete"]}] if t else [])
        if p == "torrents/properties":
            return self.reply({"save_path": "/srv/torrents", "comment": "", "piece_size": 4194304})
        if p == "log/peers":
            return self.reply([])
        return self.reply({})

    do_POST = do_GET


ThreadingHTTPServer(("127.0.0.1", 18080), H).serve_forever()
