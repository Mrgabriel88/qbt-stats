"""Statistics recorded by every earlier release survive this version, and going back to the last release works.

1. Every release from 0.1.0 on (taken from its git tag) records from a pretend qBittorrent for a while, at the
   same time, each into its own data folder.
2. This version starts on each folder: no errors, every view answers, the upload totals are unchanged, and a copy
   of stats.db from before is kept in update/ (for an older series only: 0.6.0 → 0.6.1 needs none).
3. The last release starts on the same folder again (going back after trying the beta): no errors, same totals.
   With a second instance added in this version, the last release just ignores it, and this version still has it
   when it comes back.

    python tests/upgrade.py
"""
import json
import re
import subprocess
import sys
import tarfile
import io
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import ROOT, App, check, demo_data, fake_qbt, finish, q, tmpdir, close  # noqa: E402

sys.path.insert(0, str(ROOT))
from qbtstats import __version__  # noqa: E402

# qbt-stats keeps a copy of stats.db only when a new series (0.6, 0.7 …) starts on older statistics,
# so a release of this version's own series (0.6.0 for 0.6.1) gets none
series = lambda v: ".".join(v.lstrip("v").split("-")[0].split(".")[:2])
copies_for = lambda t: 0 if series(t) == series(__version__) else 1

FAKE = 18170
PORT = 18171   # each release records on the next port up; this version and the last release check on 18190, 18191


def releases():
    tags = subprocess.run(["git", "-C", str(ROOT), "tag", "--list", "v*"], capture_output=True, text=True).stdout.split()
    tags = sorted((t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)),
                  key=lambda t: tuple(int(x) for x in t[1:].split(".")))
    if not tags:
        raise SystemExit("no release tags: check out with the tags (fetch-depth: 0)")
    return tags


def unpack(tag, dest):
    """The release's files as they were at its tag."""
    raw = subprocess.run(["git", "-C", str(ROOT), "archive", tag], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        tar.extractall(dest)
    return dest / "qbt_stats.py"


def uploaded(path):
    return q(path, "SELECT COALESCE(SUM(up), 0) FROM torrent_hour") or 0


def api_total(app, extra=""):
    return sum(t.get("up") or 0 for t in app.get(f"/api/stats?period=all{extra}")["torrents"])


def clean(app):
    log = app.log_text()
    return "Traceback" not in log and "request failed" not in log, log[-1500:]


tags = releases()
last = tags[-1]
base = tmpdir("upgrade")
fake_qbt(FAKE, demo_data())
code = {t: unpack(t, base / f"code-{t}") for t in tags}

# 1. every release records at the same time
recording = {}
for n, t in enumerate(tags):
    data = base / f"data-{t}"
    recording[t] = App(PORT + n, data, code=code[t], QBT_URL=f"http://127.0.0.1:{FAKE}", QBT_STATS_INTERVAL="5")
print(f"{', '.join(tags)} recording for 40 s …", flush=True)
time.sleep(40)
for t, app in recording.items():
    ok, log = clean(app)
    check(f"{t} recorded without errors", ok, log)
    app.stop()
before = {}
for t in tags:
    before[t] = uploaded(base / f"data-{t}" / "stats.db")
    check(f"{t} recorded traffic", before[t] > 0, before[t])

# 2. this version on each, without a qBittorrent so nothing new is added
for t in tags:
    data = base / f"data-{t}"
    app = App(18190, data)
    try:
        for p in ("/api/stats?period=all", "/api/stats?period=week", "/api/stats?period=day", "/api/fame",
                  "/api/speed?span=86400", "/api/speed?span=2592000", "/api/live", "/api/instances", "/metrics"):
            code_, r = app.call(p)
            check(f"{t} → this version: {p}", code_ in (200, 502), (code_, str(r)[:300]))   # live: 502 without qBittorrent
        check(f"{t} → this version: same upload total", close(api_total(app), before[t], 1e-9),
              (api_total(app), before[t]))
        ok, log = clean(app)
        check(f"{t} → this version: no errors", ok, log)
    finally:
        app.stop()
    copies = list((data / "update").glob("stats-before-*.db"))
    if copies_for(t):
        check(f"{t} → this version: a copy from before is kept", len(copies) == 1 and uploaded(copies[0]) == before[t],
              copies)
    else:
        check(f"{t} → this version: same series, no copy needed", not copies, copies)
    check(f"{t} → this version: the database still has its traffic", uploaded(data / "stats.db") == before[t])

# 3. back to the last release, with a second instance added in this version
data = base / f"data-{last}"
(data / "instances.json").write_text(json.dumps({"instances": [
    {"id": 2, "name": "Seedbox", "url": "http://127.0.0.1:9", "active": True, "added": int(time.time())}]}))
new = App(18190, data)
two = len(new.get("/api/instances")["instances"])
new.stop()
check("this version with a second instance", two == 2, two)
old = App(18191, data, code=code[last])
try:
    check(f"back to {last}: the page and statistics answer", old.call("/")[0] == 200 and
          close(api_total(old), before[last], 1e-9), (api_total(old), before[last]))
    ok, log = clean(old)
    check(f"back to {last}: no errors", ok, log)
finally:
    old.stop()
again = App(18190, data)
try:
    check("and forward again: the second instance is still there", len(again.get("/api/instances")["instances"]) == 2)
    check("  ... and the totals are unchanged", close(api_total(again, "&i=1"), before[last], 1e-9))
    copies = list((data / "update").glob("stats-before-*.db"))
    check("  ... no second copy made", len(copies) == copies_for(last), copies)
finally:
    again.stop()
finish()
