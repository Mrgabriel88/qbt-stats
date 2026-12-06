"""While qBittorrent doesn't answer, the speed check asks less and less often, and goes back to every 1.5 s as soon
as it answers again. Runs the real Sampler against a tiny pretend qBittorrent that can be switched off and on.
The waits are shortened (BACKOFF) so the test takes seconds."""
import http.server
import json
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import ROOT, check, finish, tmpdir  # noqa: E402

PORT = 18150
os.environ["QBT_STATS_DIR"] = str(tmpdir("backoff"))
sys.path.insert(0, str(ROOT))
from qbtstats import collector as Q  # noqa: E402   (the Sampler and the settings it reads)

state = {"up": False, "hits": []}


class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if "transfer/info" in self.path:
            state["hits"].append(time.time())
        if not state["up"]:
            self.send_response(503)
            self.end_headers()
            return
        body = json.dumps({"up_info_speed": 1000, "dl_info_speed": 0, "up_rate_limit": 0} if "transfer/info" in self.path
                          else {"rid": 1, "full_update": True, "torrents": {}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()

Q.BACKOFF = (2, 3, 4, 5)   # the real ones: 5, 10, 30, 60 seconds
Q.PEERS_EVERY = 1000
stop = threading.Event()
s = Q.Sampler({"id": 1, "name": "test", "conn": {"url": f"http://127.0.0.1:{PORT}"}, "db": "stats.db"}, stop)
threading.Thread(target=s.run, daemon=True).start()

time.sleep(25)   # down
down = state["hits"][:]
gaps = [round(b - a, 1) for a, b in zip(down, down[1:])]
print("    gaps while down:", gaps)
check("while down, the checks get further apart", len(gaps) >= 4 and gaps[0] < gaps[1] < gaps[2] < gaps[3], gaps)
check("  ... up to the longest wait, and no further", all(g <= 5 + 0.5 for g in gaps) and gaps[-1] >= 4.8, gaps)
check("  ... far fewer than every 1.5 s", len(down) <= 8, len(down))

state["up"] = True
t_up = time.time()
time.sleep(10)
after = [t for t in state["hits"] if t > t_up]
check("once it answers, back to normal within the longest wait", after and after[0] - t_up <= 5 + 0.5,
      after[:1])
gaps = [b - a for a, b in zip(after, after[1:])][1:]
check("  ... and every 1.5 s again", gaps and all(abs(g - Q.SPEED_EVERY) < 0.5 for g in gaps), gaps)
check("  ... speeds are recorded again", s.last and s.last[1] == 1000, s.last)
stop.set()
srv.shutdown()
finish()
