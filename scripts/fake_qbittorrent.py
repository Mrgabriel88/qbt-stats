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
         "ip_filter_path": "", "banned_IPs": ""}
rnd = random.Random()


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
                    "save_path": "/srv/torrents", "up_limit": -1, "dl_limit": -1, "amount_left": 0})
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
            return self.reply({"rid": 1, "peers": {}})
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
