"""The in-app update and the beta channel, end to end, against a pretend GitHub served locally.

Each case installs a copy of qbt-stats in a temporary folder, publishes made-up releases signed with a throwaway key
(made here with ssh-keygen; the copy is patched to trust that key and the local "GitHub"), and checks what is offered
and, where the case says so, that "Update now" installs it or refuses it and keeps running the old version.
Old releases are taken from their git tags (CI checks out with fetch-depth: 0).

    python tests/update.py            all cases
    python tests/update.py on_install beta_to_beta    some of them
"""
import ast
import functools
import hashlib
import http.server
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import ROOT, App, check, finish, tmpdir, wait_for  # noqa: E402

if os.name == "nt" or not shutil.which("ssh-keygen"):
    print("skipped: needs ssh-keygen with -Y sign (macOS, Linux)")
    sys.exit(0)

RP = 18130      # the pretend GitHub
AP = 18131      # qbt-stats; each case gets the next port

# Which release is offered:
# name: (code the installed copy runs, its version, betas on?, releases [(version, pre-release?)], what "latest" points
#        at, the offer expected, install it?)
OFFERS = {
    # 0.5.0 as released only asks for "latest", which GitHub never makes a pre-release
    "old050": ("v0.5.0", "0.5.0", False, [("0.5.1", False), ("0.6.0-beta.1", True)], "0.5.1", "0.5.1", False),
    # even if "latest" were a beta (it can't be), 0.5.0 refuses its version name
    "old050_forced": ("v0.5.0", "0.5.0", False, [("0.6.0-beta.1", True)], "0.6.0-beta.1", None, False),
    # betas off: no beta, even though the list has one
    "off": ("HEAD", "0.5.1", False, [("0.5.1", False), ("0.6.0-beta.1", True)], "0.5.1", None, False),
    # betas on: offered the beta, and Update now installs it
    "on_install": ("HEAD", "0.5.1", True, [("0.5.1", False), ("0.6.0-beta.1", True)], "0.5.1", "0.6.0-beta.1", True),
    # a beta tester gets the next beta
    "beta_to_beta": ("HEAD", "0.6.0-beta.1", True, [("0.6.0-beta.2", True), ("0.6.0-beta.1", True), ("0.5.1", False)],
                     "0.5.1", "0.6.0-beta.2", False),
    # the full release wins over the last beta
    "beta_to_final_on": ("HEAD", "0.6.0-beta.2", True, [("0.6.0", False), ("0.6.0-beta.2", True)], "0.6.0", "0.6.0", True),
    # betas turned off on a beta: it stays until the full release, then gets it
    "beta_off_waits": ("HEAD", "0.6.0-beta.2", False, [("0.6.0-beta.2", True), ("0.5.1", False)], "0.5.1", None, False),
    "beta_off_final": ("HEAD", "0.6.0-beta.2", False, [("0.6.0", False), ("0.6.0-beta.2", True)], "0.6.0", "0.6.0", True),
    # the releases people have installed today update to this version's layout (the code split into qbtstats/):
    # the beta and the last full release, each with its own code from its tag
    "beta1_to_this": ("v0.6.0-beta.1", "0.6.0-beta.1", True, [("0.6.0-beta.2", True), ("0.5.1", False)], "0.5.1",
                      "0.6.0-beta.2", True),
    "v051_to_this": ("v0.5.1", "0.5.1", False, [("0.6.0", False), ("0.6.0-beta.2", True)], "0.6.0", "0.6.0", True),
    # a "beta" not marked as a pre-release (or the other way round) is ignored
    "mismarked": ("HEAD", "0.5.1", True, [("0.6.0-beta.1", False), ("0.6.1", True), ("0.5.1", False)], "0.5.1", None, False),
}
# What a bad release does to Update now: (installed afterwards?, what's wrong with the release)
SAFETY = {
    "good": True,         # a proper release installs
    "badsum": False,      # the archive doesn't match SHA256SUMS
    "unsigned": False,    # no SHA256SUMS.sig
    "forged": False,      # signed with another key
    "redirect": False,    # the download is sent to another address
    "badtest": False,     # the new code crashes at once: the dry run catches it
    "badstart": False,    # starts in the dry run, fails on the real data folder: rolled back
}

KEYS = tmpdir("keys")
for k in ("testkey", "otherkey"):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", k, "-f", str(KEYS / k)], check=True)
TESTKEY = (KEYS / "testkey.pub").read_text().strip()


def program(ref):
    """The program's files at `ref` (HEAD: this checkout), as install.py there lists them: {path: bytes}."""
    def read(path):
        if ref == "HEAD":
            return (ROOT / path).read_bytes()
        return subprocess.run(["git", "-C", str(ROOT), "show", f"{ref}:{path}"], capture_output=True, check=True).stdout
    tree = ast.parse(read("install.py").decode())
    files = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                 and any(getattr(t, "id", None) == "FILES" for t in n.targets))
    return {f: read(f) for f in files}


def patch(files, version, broken=None):
    """Point the code at the pretend GitHub and the throwaway key, give it a version, and spoil it if asked
    (badtest: crashes at once; badstart: starts, but not on a data folder that has statistics)."""
    out = {}
    for f, data in files.items():
        if f.endswith(".py"):
            code = patch_code(data.decode(), version)
            if broken in ("badtest", "badstart") and re.search(r'^__version__ = ', code, re.M):
                bad = 'raise SystemExit("boom")' if broken == "badtest" else (
                    'import os as _o\nif _o.path.exists(_o.path.join(_o.environ.get("QBT_STATS_DIR", ""), "stats.db")): '
                    'raise SystemExit("boom")')
                code = re.sub(r'^(__version__ = .*)$', lambda m: m.group(1) + "\n" + bad, code, count=1, flags=re.M)
            data = code.encode()
        out[f] = data
    return out


def version_file(folder):
    f = folder / "qbtstats" / "__init__.py"
    return f if f.exists() else folder / "qbt_stats.py"


def patch_code(code, version):
    code = re.sub(r'^RELEASES_API = ".*"$', f'RELEASES_API = "http://127.0.0.1:{RP}/latest.json"', code, count=1, flags=re.M)
    code = re.sub(r'^RELEASES_LIST_API = ".*"$', f'RELEASES_LIST_API = "http://127.0.0.1:{RP}/list.json"', code, count=1,
                  flags=re.M)
    code = re.sub(r'^RELEASE_DL = ".*"$', f'RELEASE_DL = "http://127.0.0.1:{RP}/dl/"', code, count=1, flags=re.M)
    code = re.sub(r'^RELEASE_KEY = ".*"$', f'RELEASE_KEY = "{TESTKEY}"', code, count=1, flags=re.M)
    return re.sub(r'^__version__ = "[^"]*"', f'__version__ = "{version}"', code, count=1, flags=re.M)


def publish(rel, v, pre, files, broken=None):
    """A signed release of these files as version v; `broken` spoils it in one of the SAFETY ways."""
    d = rel / "dl" / f"v{v}"
    d.mkdir(parents=True)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        def add(name, data):
            ti = tarfile.TarInfo(f"qbt-stats-{v}/{name}")
            ti.size = len(data)
            tar.addfile(ti, io.BytesIO(data))
        for f, data in files.items():
            add(f, data)
        add("install.py", (ROOT / "install.py").read_bytes())
    tgz = buf.getvalue()
    (d / f"qbt-stats-{v}.tar.gz").write_bytes(tgz)
    digest = "0" * 64 if broken == "badsum" else hashlib.sha256(tgz).hexdigest()
    (d / "SHA256SUMS").write_text(f"{digest}  qbt-stats-{v}.tar.gz\n")
    names = [f"qbt-stats-{v}.tar.gz", "SHA256SUMS"]
    if broken != "unsigned":
        key = KEYS / ("otherkey" if broken == "forged" else "testkey")
        subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(key), "-n", "qbt-stats-release", str(d / "SHA256SUMS")],
                       check=True, capture_output=True)
        names.append("SHA256SUMS.sig")
    dl = f"http://127.0.0.1:{RP}/dl/{'redir' if broken == 'redirect' else 'v' + v}/"
    return {"tag_name": f"v{v}", "html_url": "x", "body": f"notes {v}", "prerelease": pre, "draft": False,
            "assets": [{"name": n, "browser_download_url": dl + n} for n in names]}


class GitHub(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/dl/redir/"):   # a hijacked download sent somewhere else
            target = next((self.directory_path / "dl").iterdir()).name
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{RP}/dl/{target}/" + self.path.split("/")[-1])
            self.end_headers()
            return
        super().do_GET()


def kill_leftovers(folder):
    """An update hands over to a new process of its own; stop whatever still runs from this case's folder."""
    try:
        out = subprocess.run(["ps", "-eo", "pid=,args="], capture_output=True, text=True).stdout
    except OSError:
        return
    for line in out.splitlines():
        pid, _, args = line.strip().partition(" ")
        if str(folder) in args and pid.isdigit() and int(pid) != os.getpid():
            try:
                os.kill(int(pid), 15)
            except OSError:
                pass


def run_case(name, port, ref, cur, beta, rels, latest, expect, do_install, broken=None):
    base = tmpdir(f"update-{name}")
    app_dir, data, rel = base / "app", base / "data", base / "rel"
    for d in (app_dir, data, rel):
        d.mkdir()
    for f, blob in patch(program(ref), cur).items():   # the installed copy
        (app_dir / f).parent.mkdir(parents=True, exist_ok=True)
        (app_dir / f).write_bytes(blob)

    listing = []
    for v, pre in rels:   # the releases: this checkout's code
        listing.append(publish(rel, v, pre, patch(program("HEAD"), v, broken), broken))
    (rel / "list.json").write_text(json.dumps(listing))
    (rel / "latest.json").write_text(json.dumps(next(r for r in listing if r["tag_name"] == f"v{latest}")))

    handler = functools.partial(GitHub, directory=str(rel))
    GitHub.directory_path = rel
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", RP), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    app = None
    try:
        app = App(port, data, code=app_dir / "qbt_stats.py", QBT_STATS_BETA="1" if beta else "0",
                  QBT_STATS_UPDATE_CHECK="1")
        # versions up to 0.6.1 answer "nothing new" while their own check at the start is still running
        u = wait_for(lambda: (a := app.get("/api/update?force=1")) and (a["latest"] or a["error"]) and a, 15) or {}
        offered = u["latest"]["version"] if u.get("newer") else None if u else "no answer"
        label = f"{name}: {cur} ({'betas on' if beta else 'betas off'}, code {ref})"
        if not check(f"{label} is offered {expect}", offered == expect, (offered, u.get("error"))):
            return
        if not do_install:
            return
        code, r = app.call("/api/update/install", {})
        s = {}

        def settled():
            nonlocal s
            code, s = app.call("/api/update/status")
            return code == 200 and (s["state"] == "failed" or (s.get("last") and s["state"] == "idle"))
        wait_for(settled, 240, 0.5)
        wait_for(lambda: app.call("/api/version")[0] == 200, 60)
        now = app.get("/api/version").get("version")
        installed = bool((s.get("last") or {}).get("ok")) and now == expect
        if broken is None:
            check(f"{label}: Update now installs {expect}", installed, (now, s.get("message"), s.get("last")))
            if installed:
                check(f"{label}:   ... every file of the new version is in place", all(
                    (app_dir / f).read_bytes() == blob for f, blob in patch(program("HEAD"), expect).items()))
        else:
            check(f"{label}: Update now refuses it and keeps {cur}", not installed and now == cur,
                  (now, s.get("state"), s.get("message")))
            check(f"{label}:   ... the installed files are untouched", f'__version__ = "{cur}"' in
                  version_file(app_dir).read_text())
    except Exception as e:
        check(f"{name}: ran", False, repr(e))
    finally:
        if app:
            app.stop()
        srv.shutdown()
        srv.server_close()
        kill_leftovers(app_dir)
        if app and any(f.startswith(name) for f in __import__("harness").FAILS):
            print(app.log_text()[-1500:])


want = set(sys.argv[1:])
port = AP
for name, args in OFFERS.items():
    if not want or name in want:
        run_case(name, port, *args)
        port += 1
for name, ok in SAFETY.items():
    if not want or name in want:
        # installed 0.5.1 with betas off, one release 0.5.2 spoiled in this way
        run_case(name, port, "HEAD", "0.5.1", False, [("0.5.2", False)], "0.5.2", "0.5.2", True,
                 None if name == "good" else name)
        port += 1
finish()
