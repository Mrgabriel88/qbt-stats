"""New versions: the update check, and installing an update from inside the app."""

import ast
import hashlib
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

from .config import BETA, DATA_DIR, DB_PATH, ENV_FIXED, HERE, log, PORT, RUNNING, UPDATE_CHECK, __version__
from . import runner, settings, signature

# One request to GitHub's API for the newest release: when the settings' button asks, and once a day unless
# QBT_STATS_UPDATE_CHECK=0. Nothing else is sent; the answer is kept in memory.
# Betas (0.6.0-beta.1 …) are GitHub pre-releases. GitHub's "latest" release is never a pre-release, so only copies
# with QBT_STATS_BETA=1 ask for the list of releases and see them; versions before 0.5.1 only ever ask for "latest".
RELEASES_API = "https://api.github.com/repos/Mrgabriel88/qbt-stats/releases/latest"
RELEASES_LIST_API = "https://api.github.com/repos/Mrgabriel88/qbt-stats/releases?per_page=20"
RELEASE = {"at": 0, "info": None, "error": None, "beta": None}
RELEASE_LOCK = threading.Lock()


def version_tuple(v):
    """Comparable versions: 0.5.1 < 0.6.0-beta.1 < 0.6.0-beta.2 < 0.6.0."""
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(?:-beta\.(\d+))?", v or "")
    if not m:
        return (0, 0, 0, 0, 0)
    a, b, c, beta = m.groups()
    return (int(a), int(b), int(c), 0, int(beta)) if beta else (int(a), int(b), int(c), 1, 0)


def is_beta(v):
    return "-beta." in (v or "")


def betas_wanted():
    """Homebrew has no betas, so a Homebrew copy only ever gets full releases."""
    return BETA and install_kind() != "homebrew"


def _release_info(j):
    return {"version": j["tag_name"].lstrip("v"), "url": j.get("html_url"), "beta": bool(j.get("prerelease")),
            "published": j.get("published_at"), "notes": (j.get("body") or "").strip()[:20000],
            "assets": {a["name"]: a["browser_download_url"] for a in j.get("assets") or []
                       if isinstance(a, dict) and a.get("name") and a.get("browser_download_url")}}


def pick_release(j, beta):
    """The release to offer from GitHub's answer: `j` is one release ("latest") or, with betas, a list of them."""
    if not beta:
        if not isinstance(j, dict) or j.get("prerelease") or j.get("draft") \
                or not VERSION_RE.match(str(j.get("tag_name", "")).lstrip("v")) or is_beta(j.get("tag_name")):
            raise ValueError("The newest release has an unexpected version name, so it was ignored.")
        return _release_info(j)
    ok = [r for r in (j if isinstance(j, list) else []) if isinstance(r, dict) and not r.get("draft")
          and VERSION_RE.match(str(r.get("tag_name", "")).lstrip("v"))
          and bool(r.get("prerelease")) == is_beta(r.get("tag_name"))]   # a beta must be a pre-release, and back
    if not ok:
        raise ValueError("GitHub listed no release with a version name qbt-stats expects.")
    return _release_info(max(ok, key=lambda r: version_tuple(r["tag_name"])))


def install_kind():
    """How this copy was installed, for the update instructions."""
    if Path("/.dockerenv").exists():
        return "docker"
    if "/Cellar/" in str(HERE.resolve()) or "/homebrew/" in str(HERE.resolve()).lower():
        return "homebrew"
    if (HERE / ".git").exists():
        return "git"
    return "installer"


def check_release(max_age):
    """The newest release, fetched again when the last answer is older than `max_age` seconds."""
    beta = betas_wanted()
    with RELEASE_LOCK:   # asked while a check is running (there's one at the start): wait for its answer
        if time.time() - RELEASE["at"] > max_age or RELEASE["beta"] != beta:
            RELEASE["at"], RELEASE["beta"] = time.time(), beta
            try:
                req = urllib.request.Request(RELEASES_LIST_API if beta else RELEASES_API,
                                             headers={"User-Agent": f"qbt-stats/{__version__}",
                                                      "Accept": "application/vnd.github+json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    j = json.loads(r.read())
                RELEASE["info"] = pick_release(j, beta)
                RELEASE["error"] = None
            except Exception as e:
                away = isinstance(e, (OSError, urllib.error.URLError))
                RELEASE["error"] = "GitHub couldn't be reached" if away else str(e)
    info = RELEASE["info"]
    return {"current": __version__, "kind": install_kind(), "checked": int(RELEASE["at"]) or None, "beta": beta,
            "error": RELEASE["error"], "latest": info,
            "newer": bool(info and version_tuple(info["version"]) > version_tuple(__version__)),
            "can_install": can_self_update() and bool(RELEASE_KEY and info and
                                                      {"SHA256SUMS", "SHA256SUMS.sig"} <= set(info.get("assets") or {})),
            "install": update_status()}


# Only on a click, and only from this project's GitHub releases. Step by step, and nothing changes until the new
# version has proven it starts:
#   1. download the release's .tar.gz and its SHA256SUMS, and check the download against it;
#   2. unpack only the program files the new install.py lists (by name, nothing outside this folder);
#   3. dry run: start the new version on a spare port with an empty data folder; it must answer with its version;
#   4. back up the current program files (update/previous) and the statistics (update/stats-before-<v>.db);
#   5. put the new files in place and restart: this (old) program starts the new one on the real port and waits
#      for it to answer. If it does, the new version takes over; if not, the old files go back and the old
#      version starts again, and the settings say why.
# Settings, statistics and lists are never touched.
RELEASE_DL = "https://github.com/Mrgabriel88/qbt-stats/releases/download/"
# GitHub sends release downloads on to its file servers; a redirect anywhere else is refused
RELEASE_HOSTS = {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
VERSION_RE = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}(-beta\.\d{1,3})?$")
# The key releases are signed with (scripts/sign_release.py). It never leaves the maintainer's computer, so someone
# who gets into the GitHub account or the release workflow still can't publish an update that installs.
RELEASE_KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBgDMtZ072hOthNnISclQwAy5uczY+HUtVK50IKvfBzy qbt-stats release signing"
RELEASE_SIG_NAMESPACE = "qbt-stats-release"
UPDATE_DIR = DATA_DIR / "update"
UPDATE = {"state": "idle", "message": "", "to": None}   # idle, downloading, verifying, testing, installing, restarting, failed
UPDATE_LOCK = threading.Lock()
UPDATE_RESTART = threading.Event()
PAUSED = threading.Event()        # set while an update hands over: the collector and sampler stop recording


def can_self_update():
    return install_kind() == "installer" and os.access(HERE, os.W_OK)


def update_status():
    try:
        last = json.loads((UPDATE_DIR / "result.json").read_text())
    except (OSError, ValueError):
        last = None
    return {**UPDATE, "current": __version__, "last": last}


def update_step(state, message):
    UPDATE.update(state=state, message=message)
    log("update:", message)


class _GitHubOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        u = urllib.parse.urlsplit(newurl)
        same = u.hostname == urllib.parse.urlsplit(RELEASE_DL).hostname and u.scheme == urllib.parse.urlsplit(RELEASE_DL).scheme
        if not same and (u.scheme != "https" or u.hostname not in RELEASE_HOSTS):
            raise ValueError(f"The download was sent on to {u.hostname}, which isn't GitHub, so it wasn't used.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url, limit):
    if not url.startswith(RELEASE_DL):
        raise ValueError("The download isn't from qbt-stats' GitHub releases, so it wasn't used.")
    req = urllib.request.Request(url, headers={"User-Agent": f"qbt-stats/{__version__}"})
    with urllib.request.build_opener(_GitHubOnly).open(req, timeout=60) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The download is much bigger than expected, so it wasn't used.")
    return data


def release_files(install_py):
    """The program files a release installs: the FILES list in its install.py (read, never run)."""
    for node in ast.parse(install_py).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "FILES" for t in node.targets):
            files = ast.literal_eval(node.value)
            ok = [f for f in files if isinstance(f, str) and f and not f.startswith(("/", "\\"))
                  and ".." not in Path(f).parts and ":" not in f]
            if "qbt_stats.py" in ok and len(ok) == len(files):
                return ok
    return None


def free_port():
    with socket.socket() as sk:
        sk.bind(("127.0.0.1", 0))
        return sk.getsockname()[1]


def wait_for_version(port, version, proc, seconds):
    """Wait for qbt-stats on this port to answer with this version; False when it stops or takes too long."""
    end = time.time() + seconds
    while time.time() < end:
        if proc.poll() is not None:
            return False
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{port}/api/version", headers={"Host": f"localhost:{port}"})
            with urllib.request.urlopen(req, timeout=3) as r:
                if json.loads(r.read()).get("version") == version:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def dry_run(folder, version):
    """Start the new version from `folder` on a spare port with an empty data folder: it must answer."""
    with tempfile.TemporaryDirectory(prefix="qbt-stats-test-") as tmp:
        for name in ("asn.db", "vpn-ipv4.txt", "datacenter-ipv4.txt"):   # saves it downloading the lists again
            if (DATA_DIR / name).exists():
                try:
                    os.link(DATA_DIR / name, Path(tmp) / name)
                except OSError:
                    shutil.copy2(DATA_DIR / name, Path(tmp) / name)
        port = free_port()
        env = {k: v for k, v in os.environ.items() if not k.startswith("QBT_")}
        env.update(QBT_STATS_DIR=tmp, QBT_STATS_PORT=str(port), QBT_STATS_NOTIFY="0", QBT_STATS_ALERTS="0",
                   QBT_STATS_UPDATE_CHECK="0", QBT_STATS_LAN="0", QBT_URL="http://127.0.0.1:9")
        logf = open(Path(tmp) / "test.log", "w+")
        proc = subprocess.Popen([sys.executable, str(folder / "qbt_stats.py")], env=env, cwd=tmp,
                                stdout=logf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            ok = wait_for_version(port, version, proc, 60)
        finally:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        logf.seek(0)
        tail = logf.read()[-600:].strip()
        logf.close()
        if not ok:
            raise ValueError(f"qbt-stats {version} didn't start in a test run, so nothing was changed." +
                             (f" Its last words: {tail}" if tail else ""))


def start_update():
    with UPDATE_LOCK:
        if UPDATE["state"] not in ("idle", "failed"):
            raise ValueError("An update is already running.")
        if not can_self_update():
            raise ValueError("This copy can't update itself (installed with Homebrew, Docker or git). "
                             "Update it the way it was installed.")
        info = check_release(300)
        if not info["newer"]:
            raise ValueError("You already have the newest version.")
        rel = info["latest"]
        UPDATE.update(state="downloading", message=f"Getting qbt-stats {rel['version']} …", to=rel["version"])
    threading.Thread(target=run_update, args=(rel,), daemon=True, name="update").start()
    return update_status()


def run_update(rel):
    try:
        install_update(rel)
    except Exception as e:
        UPDATE.update(state="failed", message=str(e))
        log("update failed:", e)
        shutil.rmtree(UPDATE_DIR / "new", ignore_errors=True)


def install_update(rel):
    v, assets = rel["version"], rel.get("assets") or {}
    name = f"qbt-stats-{v}"
    if not VERSION_RE.match(v):
        raise ValueError("The release has an unexpected version name, so it wasn't used.")
    if not RELEASE_KEY or "SHA256SUMS" not in assets or "SHA256SUMS.sig" not in assets:
        raise ValueError(f"qbt-stats {v} isn't signed (yet), so it can't be checked. "
                         "Try again later, or update the usual way.")
    if f"{name}.tar.gz" not in assets:
        raise ValueError(f"qbt-stats {v} has no download to update from.")
    update_step("downloading", f"Downloading qbt-stats {v} …")
    data = _download(assets[f"{name}.tar.gz"], 50_000_000)
    sums_raw = _download(assets["SHA256SUMS"], 100_000)
    sig = _download(assets["SHA256SUMS.sig"], 10_000).decode("ascii", "replace")

    update_step("verifying", "Checking the release's signature and the download's checksum …")
    if not signature.ssh_signature_ok(sums_raw, sig, RELEASE_KEY, RELEASE_SIG_NAMESPACE):
        raise ValueError(f"qbt-stats {v} isn't signed with the qbt-stats release key, so it wasn't used. "
                         "If this keeps happening, tell the project on GitHub.")
    sums = sums_raw.decode("utf-8", "replace")
    want = next((ln.split()[0].lower() for ln in sums.splitlines()
                 if ln.split() and ln.split()[-1].lstrip("*") == f"{name}.tar.gz"), None)
    if not want or hashlib.sha256(data).hexdigest() != want:
        raise ValueError("The download doesn't match the release's checksum, so it wasn't used.")
    stage = UPDATE_DIR / "new"
    shutil.rmtree(stage, ignore_errors=True)
    stage.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        members = {m.name: m for m in tar.getmembers() if m.isfile()}
        inst = members.get(f"{name}/install.py")
        files = release_files(tar.extractfile(inst).read().decode()) if inst else None
        if not files:
            raise ValueError(f"qbt-stats {v} doesn't list its program files, so it wasn't installed.")
        for f in files:
            m = members.get(f"{name}/{f}")
            if not m:
                raise ValueError(f"{f} is missing from qbt-stats {v}, so it wasn't installed.")
            (stage / f).parent.mkdir(parents=True, exist_ok=True)
            (stage / f).write_bytes(tar.extractfile(m).read())

    update_step("testing", f"Test run of qbt-stats {v} …")
    dry_run(stage, v)

    update_step("installing", "Backing up and putting the new files in place …")
    back = UPDATE_DIR / "previous"
    shutil.rmtree(back, ignore_errors=True)
    mine = {p.relative_to(HERE).as_posix() for p in [HERE / "qbt_stats.py", HERE / "dashboard.html", HERE / "world.json",
                                                     *(HERE / "qbtstats").glob("*.py"), *(HERE / "static").glob("**/*")]
            if p.is_file()}
    for f in sorted(mine | set(files)):
        if (HERE / f).is_file():
            (back / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(HERE / f, back / f)
    for old in UPDATE_DIR.glob("stats-before-*.db"):
        old.unlink()
    src, dst = sqlite3.connect(DB_PATH, timeout=30), sqlite3.connect(UPDATE_DIR / f"stats-before-{v}.db")
    with dst:
        src.backup(dst)
    src.close()
    dst.close()
    (UPDATE_DIR / "pending.json").write_text(json.dumps({"from": __version__, "to": v, "at": int(time.time()),
                                                          "backup": sorted(mine | set(files))}))
    for f in files:
        (HERE / f).parent.mkdir(parents=True, exist_ok=True)
        tmp = (HERE / f).with_name((HERE / f).name + ".new")
        shutil.copy2(stage / f, tmp)
        os.replace(tmp, HERE / f)
    drop_bytecode()
    shutil.rmtree(stage, ignore_errors=True)
    update_step("restarting", f"Starting qbt-stats {v} …")
    threading.Timer(0.5, lambda: (UPDATE_RESTART.set(), settings.RESTART.set(), runner.SERVER.shutdown())).start()


def drop_bytecode():
    """Delete Python's compiled copies of the program. Python reuses one when its file has the same size and the
    same modification second as when it was compiled: a new version whose module differs only in its version number,
    put in place within the same second, would otherwise start as the old one."""
    for d in (HERE / "__pycache__", HERE / "qbtstats" / "__pycache__"):
        shutil.rmtree(d, ignore_errors=True)


def hand_over():
    """After the web server stopped: start the new version on the real port and keep it if it answers; else
    put the old files back. Either way restart_process() then starts the version that stays."""
    try:
        job = json.loads((UPDATE_DIR / "pending.json").read_text())
    except (OSError, ValueError):
        return
    PAUSED.set()
    for col, *_ in list(RUNNING.values()):   # the old collectors finish what they were writing, then stop
        with col.lock:
            pass
    env = {k: v for k, v in os.environ.items() if not k.startswith("QBT_") or k in ENV_FIXED}
    proc = subprocess.Popen([sys.executable] + sys.argv, env=env, stdin=subprocess.DEVNULL,
                            stdout=sys.stdout, stderr=sys.stderr)
    ok = wait_for_version(PORT, job["to"], proc, 90)
    proc.terminate()
    try:
        proc.wait(15)
    except subprocess.TimeoutExpired:
        proc.kill()
    result = {"from": job["from"], "to": job["to"], "at": int(time.time()), "ok": ok}
    if not ok:
        back = UPDATE_DIR / "previous"
        for f in job.get("backup", []):
            if (back / f).is_file():
                tmp = (HERE / f).with_name((HERE / f).name + ".old")
                shutil.copy2(back / f, tmp)
                os.replace(tmp, HERE / f)
        drop_bytecode()
        result["error"] = f"qbt-stats {job['to']} didn't answer after the restart, so {job['from']} was put back."
        log("update:", result["error"])
    else:
        log(f"update: qbt-stats {job['to']} answers; it takes over")
    (UPDATE_DIR / "result.json").write_text(json.dumps(result))
    (UPDATE_DIR / "pending.json").unlink(missing_ok=True)


def update_badge():
    """The newer version for the page's header, from the daily check (never fetches)."""
    info = RELEASE["info"]
    return info["version"] if UPDATE_CHECK and info and version_tuple(info["version"]) > version_tuple(__version__) else None
