#!/usr/bin/env python3
"""Sign a published qbt-stats release, so copies installed with the installer can update themselves.

Run it after the release workflow has published a release:

    python3 scripts/sign_release.py            # the version in qbtstats/__init__.py
    python3 scripts/sign_release.py 0.5.0

It downloads the release's zip, tar.gz and SHA256SUMS with `gh`, checks that the checksums match and that every
file in both downloads is exactly the file in your local git tag (so a changed build is never signed), then signs
SHA256SUMS with your release key (`ssh-keygen` asks for its passphrase) and uploads SHA256SUMS.sig.

The key: ~/.ssh/qbt-stats-release (another with --key). Its public half must be RELEASE_KEY in qbtstats/updates.py.
Make it once with:  ssh-keygen -t ed25519 -f ~/.ssh/qbt-stats-release -C "qbt-stats release signing"
"""
import argparse
import hashlib
import importlib.util
import re
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAMESPACE = "qbt-stats-release"


def run(*cmd, **kw):
    return subprocess.run(cmd, check=True, cwd=ROOT, **kw)


def out(*cmd):
    return run(*cmd, capture_output=True).stdout


def fail(msg):
    sys.exit(f"Not signed: {msg}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("version", nargs="?")
    ap.add_argument("--key", default=str(Path.home() / ".ssh/qbt-stats-release"))
    ap.add_argument("--check-only", action="store_true", help="check the downloads against the tag, don't sign")
    a = ap.parse_args()
    vf = ROOT / "qbtstats" / "__init__.py"
    v = a.version or re.search(r'^__version__ = "([^"]+)"', (vf if vf.exists() else ROOT / "qbt_stats.py").read_text(),
                               re.M).group(1)
    tag, name = f"v{v}", f"qbt-stats-{v}"

    # the tag here is the one on GitHub, and its code carries the key we sign with
    local = out("git", "rev-parse", f"refs/tags/{tag}^{{commit}}").decode().strip()
    remote = out("git", "ls-remote", "origin", f"refs/tags/{tag}^{{}}", f"refs/tags/{tag}").decode().split()
    if local not in remote:
        fail(f"the tag {tag} on GitHub isn't the one in this folder ({local[:10]}).")
    # the key is in qbtstats/updates.py from 0.6.0-beta.2 on, in qbt_stats.py before
    tagged = subprocess.run(["git", "show", f"{tag}:qbtstats/updates.py"], cwd=ROOT, capture_output=True).stdout.decode() \
        or out("git", "show", f"{tag}:qbt_stats.py").decode()
    found = re.search(r'^RELEASE_KEY = "([^"]*)"', tagged, re.M)
    key_line = found.group(1) if found else ""
    pub = Path(a.key + ".pub")
    if a.check_only:
        pass
    elif not key_line:
        fail(f"{tag}'s code has no RELEASE_KEY, so the app couldn't check a signature anyway.")
    elif not pub.exists():
        fail(f"no key at {a.key}. Make one: ssh-keygen -t ed25519 -f {a.key} -C \"qbt-stats release signing\"")
    elif key_line.split()[:2] != pub.read_text().split()[:2]:
        fail(f"RELEASE_KEY in {tag}'s code isn't the public key {pub}.")

    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        run("gh", "release", "download", tag, "-D", tmp, "-p", f"{name}.zip", "-p", f"{name}.tar.gz")
        if subprocess.run(["gh", "release", "download", tag, "-D", tmp, "-p", "SHA256SUMS"], cwd=ROOT).returncode:
            if not a.check_only:
                fail(f"{tag} has no SHA256SUMS (releases from 0.5.0 on have one).")
            print("  (no SHA256SUMS on this release)")
        else:
            sums = {ln.split()[-1].lstrip("*"): ln.split()[0] for ln in (t / "SHA256SUMS").read_text().splitlines() if ln.strip()}
            for f in (f"{name}.zip", f"{name}.tar.gz"):
                if sums.get(f) != hashlib.sha256((t / f).read_bytes()).hexdigest():
                    fail(f"{f} doesn't match SHA256SUMS.")
            print("  SHA256SUMS matches both downloads")

        def git_file(rel):   # the release puts installers/* at the top
            for path in (rel, f"installers/{rel}"):
                r = subprocess.run(["git", "cat-file", "--filters", f"{tag}:{path}"], cwd=ROOT, capture_output=True)   # as checked out (.bat: CRLF)
                if r.returncode == 0:
                    return r.stdout
            return None

        def check(files, what):
            if "qbt_stats.py" not in files:
                fail(f"{what} has no qbt_stats.py.")
            for rel, data in files.items():
                if git_file(rel) != data:
                    fail(f"{rel} in {what} isn't the file in {tag}.")
            print(f"  {what}: {len(files)} files, all identical to {tag}")

        with tarfile.open(t / f"{name}.tar.gz") as tar:
            check({m.name[len(name) + 1:]: tar.extractfile(m).read() for m in tar.getmembers()
                   if m.isfile() and m.name.startswith(name + "/")}, f"{name}.tar.gz")
        with zipfile.ZipFile(t / f"{name}.zip") as z:
            check({i.filename[len(name) + 1:]: z.read(i) for i in z.infolist()
                   if not i.is_dir() and i.filename.startswith(name + "/")}, f"{name}.zip")

        if a.check_only:
            print(f"{tag} checks out; not signed (--check-only).")
            return
        run("ssh-keygen", "-Y", "sign", "-f", a.key, "-n", NAMESPACE, str(t / "SHA256SUMS"))
        # the same check the app makes, before uploading
        sig_file = ROOT / "qbtstats" / "signature.py"
        spec = importlib.util.spec_from_file_location("qbt_signature", sig_file if sig_file.exists() else ROOT / "qbt_stats.py")
        q = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(q)
        if not q.ssh_signature_ok((t / "SHA256SUMS").read_bytes(), (t / "SHA256SUMS.sig").read_text(), key_line, NAMESPACE):
            fail("the new signature doesn't check out.")
        run("gh", "release", "upload", tag, str(t / "SHA256SUMS.sig"), "--clobber")
    print(f"Signed {tag}: SHA256SUMS.sig is on the release. Installed copies can now update to {v} from the app.")


if __name__ == "__main__":
    main()
