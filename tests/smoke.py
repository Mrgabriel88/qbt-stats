"""Smoke test: start qbt-stats without qBittorrent and check the dashboard and its guards answer.

    python tests/smoke.py          (uses a temporary data folder and port 18899)
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 18899


def get(path, host=f"localhost:{PORT}"):
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", headers={"Host": host})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def install_files():
    """FILES in install.py: what the installer and the in-app update install."""
    import ast
    tree = ast.parse((ROOT / "install.py").read_text())
    return set(next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                    and any(getattr(t, "id", None) == "FILES" for t in n.targets)))


def main():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "QBT_STATS_DIR": d, "QBT_STATS_PORT": str(PORT), "QBT_STATS_NOTIFY": "0",
               "QBT_URL": "http://127.0.0.1:9",   # nothing listens there: qBittorrent "not running"
               "QBT_STATS_HOSTNAME": "testbox", "QBT_STATS_HOSTS": "qbt.example.home, nas"}
        out = subprocess.run([sys.executable, str(ROOT / "qbt_stats.py"), "--version"], capture_output=True, text=True)
        assert out.stdout.startswith("qbt-stats "), out
        proc = subprocess.Popen([sys.executable, str(ROOT / "qbt_stats.py")], env=env)
        try:
            for _ in range(60):
                try:
                    if get("/api/version")[0] == 200:
                        break
                except OSError:
                    pass
                time.sleep(0.5)
            else:
                raise SystemExit("qbt-stats didn't start")
            checks = {
                "page": get("/")[0] == 200,
                "map": get("/world.json")[0] == 200,
                "icon and web-app manifest": all(get(u)[0] == 200 for u in ("/static/icon.svg", "/static/manifest.webmanifest", "/favicon.ico")),
                "only icon files are served": get("/static/../qbt_stats.py")[0] == 404,
                "settings readable here": "qbt_url" in json.loads(get("/api/settings")[1]),
                "blocking readable here": "countries" in json.loads(get("/api/blocks")[1]),
                "network card": get("/api/ispinfo?asn=13335")[0] == 200 and get("/api/ispinfo?asn=x")[0] == 404,
                "version": json.loads(get("/api/version")[1])["version"],
                "stats": "can_act" in json.loads(get("/api/stats?period=week")[1]),
                "fame": get("/api/fame?unit=day")[0] == 200,
                "metrics": b"qbt_stats_uploaded_bytes_total" in get("/metrics")[1],
                "list search": "results" in json.loads(get("/api/dimsearch?dim=isp&f=up&q=tele&period=month")[1]),
                "backup is a database": get("/api/backup")[1][:16] == b"SQLite format 3\x00",
                "speed history": all("points" in json.loads(get(f"/api/speed?span={w}")[1]) for w in (300, 86400, 400 * 86400)),
                "update status": json.loads(get("/api/update/status")[1])["state"] == "idle",
                "live without qBittorrent is 502": get("/api/live")[0] == 502,
                "foreign host refused": get("/", host=f"evil.example:{PORT}")[0] == 403,
                "own name with home endings": all(get("/", host=f"{h}:{PORT}")[0] == 200 for h in
                                                  ("testbox", "testbox.local", "testbox.lan", "TestBox.home.arpa", "testbox.lan.")),
                "names from QBT_STATS_HOSTS": all(get("/", host=f"{h}:{PORT}")[0] == 200 for h in ("qbt.example.home", "nas")),
                "other names refused": all(get("/", host=f"{h}:{PORT}")[0] == 403 for h in
                                           ("testbox.lan.evil.example", "other.lan", "testbox.com", "example.home")),
                "own name on the wrong port refused": get("/", host="testbox.lan:9999")[0] == 403,
                "database created": (Path(d) / "stats.db").exists(),
                "install.py lists every module": install_files() >= {f"qbtstats/{p.name}" for p in (ROOT / "qbtstats").glob("*.py")},
            }
            for k, v in checks.items():
                print(f"{'ok ' if v else 'FAIL'}  {k}: {v}")
            if not all(checks.values()):
                raise SystemExit(1)
        finally:
            proc.terminate()
            proc.wait(timeout=20)


if __name__ == "__main__":
    main()
