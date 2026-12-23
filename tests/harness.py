"""Shared pieces for the end-to-end tests: a qbt-stats on a test port with a temporary data folder, pretend
qBittorrents (scripts/fake_qbittorrent.py), demo statistics, and checks that report and count failures.
Nothing here touches a real qBittorrent or a real data folder."""
import atexit
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FAILS = []
_procs = []
atexit.register(lambda: stop_all())   # also when a test stops with an error: leave nothing running


def check(name, ok, info=""):
    print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   {str(info)[:700]}"), flush=True)
    if not ok:
        FAILS.append(name)
    return ok


def finish():
    stop_all()
    print(f"\n{len(FAILS)} failed: {FAILS}" if FAILS else "\nall passed", flush=True)
    sys.exit(1 if FAILS else 0)


def tmpdir(prefix):
    d = Path(tempfile.mkdtemp(prefix=f"qbt-stats-{prefix}-"))
    return d


_demo = {}


def demo_data():
    """A folder with made-up statistics (scripts/demo_data.py), made once per test run."""
    if "dir" not in _demo:
        d = tmpdir("demo")
        subprocess.run([sys.executable, str(ROOT / "scripts/demo_data.py"), str(d)], check=True,
                       stdout=subprocess.DEVNULL)
        _demo["dir"] = d
    return _demo["dir"]


def copy_db(src, dst):
    s, d = sqlite3.connect(src), sqlite3.connect(dst)
    with d:
        s.backup(d)
    s.close()
    d.close()


def fake_qbt(port, data=None, **env):
    """A pretend qBittorrent on this port; env: FAKE_QBT_PREFIX, _USER, _PASS, _KEY, _BASIC, _TAG, _VERSION."""
    p = subprocess.Popen([sys.executable, str(ROOT / "scripts/fake_qbittorrent.py"), str(data or demo_data())],
                         env={**os.environ, "FAKE_QBT_PORT": str(port), **{k: str(v) for k, v in env.items()}},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _procs.append(p)
    wait_for(lambda: urllib.request.urlopen(f"http://127.0.0.1:{port}/fake/logins", timeout=2), 20)
    return p


def fake_get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return json.loads(r.read() or b"null")


def fake_logins(port):
    return fake_get(port, "/fake/logins")


def stop(p):
    if p.poll() is None:
        p.send_signal(signal.SIGTERM)
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()


def stop_all():
    for p in _procs:
        stop(p)


def wait_for(fn, seconds=30, every=0.3):
    end = time.time() + seconds
    while True:
        try:
            r = fn()
            if r:
                return r
        except Exception:
            pass
        if time.time() > end:
            return None
        time.sleep(every)


def stub_lists(data):
    """Empty ISP and VPN lists, fresh, so a test run doesn't download them from the internet."""
    data = Path(data)
    if not (data / "asn.db").exists():
        con = sqlite3.connect(data / "asn.db")
        con.execute("CREATE TABLE ranges(start BLOB PRIMARY KEY, end BLOB, asn INTEGER) WITHOUT ROWID")
        con.execute("CREATE TABLE names(asn INTEGER PRIMARY KEY, name TEXT, cc TEXT)")
        con.commit()
        con.close()
    for n in ("vpn-ipv4.txt", "datacenter-ipv4.txt"):
        if not (data / n).exists():
            (data / n).write_text("")


class App:
    """qbt-stats (this checkout, or `code`) on a port, with its own data folder. `ready`: the address that answers
    once it runs (very old versions have no /api/version)."""

    def __init__(self, port, data=None, code=None, ready="/api/version", **env):
        self.port, self.data = port, Path(data or tmpdir("data"))
        self.data.mkdir(parents=True, exist_ok=True)
        stub_lists(self.data)
        # like on a user's computer: Python keeps compiled copies of the modules (a shell may turn that off)
        e = {k: v for k, v in os.environ.items() if not k.startswith("QBT_") and k != "PYTHONDONTWRITEBYTECODE"}
        e.update(QBT_STATS_DIR=str(self.data), QBT_STATS_PORT=str(port), QBT_STATS_NOTIFY="0", QBT_STATS_ALERTS="0",
                 QBT_STATS_LAN="0", QBT_STATS_UPDATE_CHECK="0", QBT_URL="http://127.0.0.1:9")
        e.update(env)   # None: leave this one out, so settings.json decides
        e = {k: str(v) for k, v in e.items() if v is not None}
        self.log = self.data / "test.log"
        self.proc = subprocess.Popen([sys.executable, str(code or ROOT / "qbt_stats.py")], env=e,
                                     stdout=open(self.log, "w"), stderr=subprocess.STDOUT)
        _procs.append(self.proc)
        if not wait_for(lambda: self.call(ready)[0] == 200, 60):
            print(self.log.read_text()[-2000:])
            raise SystemExit("qbt-stats didn't start")

    def call(self, path, body=None):
        """GET (or POST with a body, as the page does) -> (status, JSON or text)."""
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=json.dumps(body).encode() if body is not None else None,
            headers={"Host": f"localhost:{self.port}", "X-QBT-Stats": "1", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
                return r.status, json.loads(raw) if r.headers.get_content_type() == "application/json" else raw.decode()
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, raw.decode(errors="replace")

    def get(self, path):
        code, r = self.call(path)
        if code != 200:
            raise AssertionError(f"{path}: HTTP {code} {r}")
        return r

    def log_text(self):
        return self.log.read_text(errors="replace")

    def stop(self):
        stop(self.proc)


def q(path, sql, args=()):
    con = sqlite3.connect(path)
    try:
        r = con.execute(sql, args).fetchone()
        return r[0] if r else None
    finally:
        con.close()


def close(a, b, tol=0.02):
    return abs(a - b) <= tol * max(abs(a), abs(b), 1)


def rmtree(p):
    shutil.rmtree(p, ignore_errors=True)
