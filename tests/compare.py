"""Nothing changes for people with one qBittorrent, and All adds nothing that isn't there.

On made-up statistics (scripts/demo_data.py):
 1. this version with one instance answers exactly like the last release (taken from its git tag);
 2. All over stats.db plus an empty, removed second instance answers exactly like stats.db alone.
Fields that change by the second (the time now, qBittorrent's start, update status) are left out.

    python tests/compare.py            against the newest release tag
    python tests/compare.py v0.5.0     against another one
"""
import io
import json
import re
import subprocess
import sys
import tarfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import ROOT, App, check, copy_db, demo_data, finish, tmpdir  # noqa: E402

VOLATILE = {"now", "qbt_started", "update", "last_ok", "qbt_error", "can_act", "can_configure", "version", "end", "speed",
            "start", "by_instance", "inst"}
# Answers 0.6.0 adds (until 0.6.0 is the last release): new may have them, old needn't.
ADDED = {"emoji", "goal_limits", "heatmap_all"}
# Answers that were wrong in 0.6.0 (tests/regressions.py checks them; until 0.6.0 isn't the last release):
#   best_week split the week at New Year; seed ("24 h") covered whole days, so it can only have become less;
#   charts could miss today just after midnight, so new may have one more slot at the end.
FIXED = {"best_week"}
PATHS = ["/api/stats?period=day", "/api/stats?period=week", "/api/stats?period=month", "/api/stats?period=all",
         "/api/stats?period=month&f=cat:Linux", "/api/fame", "/api/fame?p=all",
         "/api/speed?span=86400", "/api/speed?span=2592000", "/api/speed?span=31536000",
         "/api/series?dim=country&key=de&period=month"]


def last_release():
    tags = subprocess.run(["git", "-C", str(ROOT), "tag", "--list", "v*"], capture_output=True, text=True).stdout.split()
    tags = [t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)]   # full releases only
    if not tags:
        raise SystemExit("no release tags: check out with the tags (fetch-depth: 0)")
    return max(tags, key=lambda t: tuple(int(x) for x in t[1:].split(".")))


def strip(x):
    if isinstance(x, dict):
        return {k: strip(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        x = [strip(v) for v in x]
        for k in ("hash", "host"):   # lists whose order has ties (torrents, trackers): compare the content
            if x and all(isinstance(v, dict) and k in v for v in x):
                x.sort(key=lambda v: str(v[k]))
                break
        return x
    if isinstance(x, float):
        return round(x, 3)
    return x


def diff_release(a, b, path=""):
    """What differs between the last release (a) and this version (b), apart from what was fixed on purpose."""
    return diff(a, b, path, release=True)


def diff(a, b, path="", release=False):
    if type(a) is not type(b):
        return f"{path}: {type(a).__name__} vs {type(b).__name__}"
    if isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a and k in ADDED:
                continue
            if release and k in FIXED:
                continue
            if release and k == "seed" and k in a and k in b and b[k] <= a[k]:
                continue
            if k == "heatmap" and b.get("heatmap_all"):
                continue   # under a week, new shows all recorded time (as period=all, which is compared)
            if k not in a or k not in b:
                return f"{path}.{k}: only in {'new' if k in b else 'old'}"
            d = diff(a[k], b[k], f"{path}.{k}", release)
            if d:
                return d
        return None
    if isinstance(a, list):
        if release and path.endswith(("series", "timeline")) and len(b) == len(a) + 1:
            b = b[:-1]
        if len(a) != len(b):
            return f"{path}: {len(a)} vs {len(b)} items"
        for i, (x, y) in enumerate(zip(a, b)):
            d = diff(x, y, f"{path}[{i}]", release)
            if d:
                return d
        return None
    if (".uptime" in path or path.endswith(".seed")) and isinstance(a, (int, float)) and abs(a - b) <= 2:
        return None   # seconds of a period that ends now, asked for a moment apart
    if isinstance(a, float):
        return None if abs(a - b) <= 1e-6 * max(abs(a), abs(b), 1) else f"{path}: {a} vs {b}"
    return None if a == b else f"{path}: {a!r} vs {b!r}"


tag = sys.argv[1] if len(sys.argv) > 1 else last_release()
print(f"comparing with {tag}", flush=True)
base = tmpdir("compare")
old_code = base / "old" / "qbt_stats.py"   # the release's own files, as at its tag (one file, or the qbtstats/ package)
old_code.parent.mkdir()
with tarfile.open(fileobj=io.BytesIO(subprocess.run(["git", "-C", str(ROOT), "archive", tag], capture_output=True,
                                                    check=True).stdout)) as tar:
    tar.extractall(old_code.parent)

dirs = {}
for n in ("old", "new", "all"):
    dirs[n] = base / f"data-{n}"
    dirs[n].mkdir()
    copy_db(demo_data() / "stats.db", dirs[n] / "stats.db")
# All: a second instance, removed, whose file has this version's tables and no rows
(dirs["all"] / "instances.json").write_text(json.dumps({"instances": [
    {"id": 2, "name": "Empty", "url": "http://127.0.0.1:9", "active": False, "removed": int(time.time()), "added": 1}]}))
subprocess.run([sys.executable, "-c", "import sqlite3, sys; sys.path.insert(0, sys.argv[1]); from qbtstats import database; "
                "c = sqlite3.connect(sys.argv[2]); database.migrate(c); c.commit()", str(ROOT), str(dirs["all"] / "stats-2.db")],
               check=True, env={"QBT_STATS_DIR": str(base / "scratch"), "PATH": ""})

slow = {"QBT_STATS_INTERVAL": "3600"}   # nothing new gets recorded while comparing
old = App(18140, dirs["old"], code=old_code, **slow)
new = App(18141, dirs["new"], **slow)
both = App(18142, dirs["all"], **slow)
for p in PATHS:
    sep = "&" if "?" in p else "?"
    try:
        d = diff_release(strip(old.get(p)), strip(new.get(p)))
        check(f"one instance = {tag}: {p}", d is None, d)
    except Exception as e:
        check(f"one instance = {tag}: {p}", False, e)
    try:
        d = diff(strip(both.get(p + sep + "i=1")), strip(both.get(p + sep + "i=all")))
        check(f"All (with an empty 2nd) = stats.db alone: {p}", d is None, d)
    except Exception as e:
        check(f"All (with an empty 2nd) = stats.db alone: {p}", False, e)
for name, app in (("old", old), ("new", new), ("all", both)):
    log = app.log_text()
    check(f"no errors in {name}'s log", "Traceback" not in log and "request failed" not in log, log[-1200:])
finish()
