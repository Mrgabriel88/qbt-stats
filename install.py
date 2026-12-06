#!/usr/bin/env python3
"""Install qbt-stats as a background service that starts when you log in.

    python3 install.py                 install, or update an existing install
    python3 install.py --uninstall     stop and remove the service (your statistics are kept)
    python3 install.py --uninstall --purge   also delete the statistics and downloaded lists
    python3 install.py --guided        step by step: checks qBittorrent and asks about its login
    python3 install.py --settings-only --api-key   only save settings (Homebrew and Docker installs)

macOS: a launchd agent.  Linux: a systemd user service.  Windows: a Task Scheduler task at logon, or, where
Windows allows that only to administrators, an entry in the user's own startup list (the registry's Run key).
Run it as yourself, not with sudo. On Windows, "Run as administrator" from your own account is fine and lets
the scheduled task be created. Only the Python standard library is needed.
"""
import argparse
import getpass
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Every file of the program. A plain list: older versions' in-app update reads it (never runs it) to know what to
# install, so a new module must be added here (tests/smoke.py checks).
FILES = ("qbt_stats.py", "dashboard.html", "world.json", "static/icon.svg", "static/icon-192.png", "static/icon-512.png",
         "static/apple-touch-icon.png", "static/favicon-64.png", "static/manifest.webmanifest",
         "qbtstats/__init__.py", "qbtstats/actions.py", "qbtstats/blocking.py", "qbtstats/collector.py",
         "qbtstats/config.py", "qbtstats/database.py", "qbtstats/datacap.py", "qbtstats/details.py",
         "qbtstats/fame.py", "qbtstats/instances.py", "qbtstats/iplists.py", "qbtstats/library.py",
         "qbtstats/metrics.py", "qbtstats/peerinfo.py", "qbtstats/qbittorrent.py", "qbtstats/queries.py",
         "qbtstats/runner.py", "qbtstats/server.py", "qbtstats/settings.py", "qbtstats/signature.py",
         "qbtstats/updates.py", "qbtstats/view.py")
IS_MAC, IS_WIN = sys.platform == "darwin", os.name == "nt"


def data_dir():
    if os.environ.get("QBT_STATS_DIR"):
        return Path(os.environ["QBT_STATS_DIR"])
    if IS_MAC:
        return Path.home() / "Library/Application Support/qbt-stats"
    if IS_WIN:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "qbt-stats"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "qbt-stats"


def python():
    """This Python, by a path that survives upgrades (e.g. Homebrew's python3 link, not its versioned folder)."""
    for cand in (shutil.which("python3"), shutil.which("python")):
        if cand and os.path.realpath(cand) == os.path.realpath(sys.executable):
            return cand
    return sys.executable


def version():
    f = HERE / "qbtstats" / "__init__.py"
    m = re.search(r'^__version__ = "([^"]+)"', (f if f.exists() else HERE / "qbt_stats.py").read_text(), re.M)
    return m.group(1) if m else "?"


def run(cmd, check=True, **kw):
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if check and r.returncode:
        sys.exit(f"failed: {' '.join(map(str, cmd))}\n{(r.stderr or r.stdout).strip()}")
    return r


def private_write(path, data):
    """Write a file only this user can read (it may hold the qBittorrent password)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    with open(path, mode) as f:
        f.write(data)
    if not IS_WIN:
        os.chmod(path, 0o600)


# ---------------------------------------------------------------- macOS: launchd
def mac_paths(name):
    label = f"local.{name}"
    return label, Path.home() / f"Library/LaunchAgents/{label}.plist"


def mac_install(name, script, env):
    label, plist = mac_paths(name)
    log = Path.home() / f"Library/Logs/{name}.log"
    mac_uninstall(name, quiet=True)
    private_write(plist, plistlib.dumps({
        "Label": label,
        "ProgramArguments": [python(), str(script)],
        "EnvironmentVariables": env,
        "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 30,
        "StandardOutPath": str(log), "StandardErrorPath": str(log),
    }))
    # unloading the old agent finishes in the background; loading too early fails with error 5
    for attempt in range(20):
        r = run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(plist)], check=False)
        if r.returncode == 0:
            break
        time.sleep(0.5)
    else:
        sys.exit(f"failed: launchctl bootstrap {plist}\n{(r.stderr or r.stdout).strip()}")
    return f"launchd agent {label} (log: {log})"


def mac_uninstall(name, quiet=False):
    label, plist = mac_paths(name)
    run(["launchctl", "bootout", f"gui/{os.getuid()}/{label}"], check=False)
    for _ in range(20):   # wait until it's really gone
        if run(["launchctl", "print", f"gui/{os.getuid()}/{label}"], check=False).returncode:
            break
        time.sleep(0.5)
    if plist.exists():
        plist.unlink()
    elif not quiet:
        print(f"no launchd agent {label} found")


# ---------------------------------------------------------------- Linux: systemd --user
def linux_unit(name):
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / f"systemd/user/{name}.service"


def linux_install(name, script, env):
    if not shutil.which("systemctl"):
        sys.exit("systemd was not found. Start it yourself instead, e.g. from your desktop's autostart:\n"
                 f"  {python()} {script}")
    q = lambda s: '"' + str(s).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%") + '"'
    lines = ["[Unit]", "Description=qBittorrent statistics dashboard", "After=network-online.target", "",
             "[Service]", f"ExecStart={q(python())} {q(script)}", "Restart=always", "RestartSec=30"]
    lines += [f"Environment={q(f'{k}={v}')}" for k, v in env.items()]
    lines += ["", "[Install]", "WantedBy=default.target", ""]
    private_write(linux_unit(name), "\n".join(lines))
    run(["systemctl", "--user", "daemon-reload"])
    run(["systemctl", "--user", "enable", f"{name}.service"])
    run(["systemctl", "--user", "restart", f"{name}.service"])
    note = ""
    linger = run(["loginctl", "show-user", getpass.getuser(), "-p", "Linger"], check=False).stdout.strip()
    if linger == "Linger=no":
        note = (f"\n  It runs while you are logged in. To keep it running after logout (e.g. on a server "
                f"with qbittorrent-nox): sudo loginctl enable-linger {getpass.getuser()}")
    return f"systemd user service {name} (log: journalctl --user -u {name}){note}"


def linux_uninstall(name, quiet=False):
    unit = linux_unit(name)
    run(["systemctl", "--user", "disable", "--now", f"{name}.service"], check=False)
    if unit.exists():
        unit.unlink()
        run(["systemctl", "--user", "daemon-reload"], check=False)
    elif not quiet:
        print(f"no systemd user service {name} found")


# ---------------------------------------------------------------- Windows: Task Scheduler, or the Run key
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def win_run_key(name, command=None):
    """Start at logon through this user's Run key, which needs no administrator rights.
    command None: remove the entry; returns whether there was one."""
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if command is None:
            try:
                winreg.DeleteValue(k, name)
                return True
            except FileNotFoundError:
                return False
        winreg.SetValueEx(k, name, 0, winreg.REG_SZ, command)
        return True


def win_install(name, script, env, ddir):
    # Task Scheduler can't set environment variables, so a small launcher sets them, sends the
    # output to a log file (pythonw has no console) and starts the service.
    launcher = ddir / f"{name}-launcher.pyw"
    log = ddir / f"{name}.log"
    private_write(launcher, "\n".join([
        "import os, runpy, sys",
        f"os.environ.update({env!r})",
        f"log = {str(log)!r}",
        "if os.path.exists(log) and os.path.getsize(log) > 5_000_000:",
        "    os.replace(log, log + '.old')",
        "sys.stdout = sys.stderr = open(log, 'a', buffering=1, encoding='utf-8')",
        f"runpy.run_path({str(script)!r}, run_name='__main__')", ""]))
    pyw = Path(sys.executable).with_name("pythonw.exe")
    if not pyw.exists():
        pyw = Path(sys.executable)
    win_uninstall(name, quiet=True)
    command = f'"{pyw}" "{launcher}"'
    r = run(["schtasks", "/Create", "/TN", name, "/SC", "ONLOGON", "/RL", "LIMITED", "/F", "/TR", command], check=False)
    if r.returncode:
        # Many Windows setups let only administrators create a task that starts at logon ("Access is denied").
        # The user's own startup list needs no such rights; it just doesn't restart qbt-stats after a crash.
        win_run_key(name, command)
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(pyw), str(launcher)], cwd=str(ddir), creationflags=flags, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"starts when you log in, from your startup list (Windows didn't allow a scheduled task; log: {log})"
    # the task gives up after 3 days by default; a service should run until logoff
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
         f"$s = New-ScheduledTaskSettingsSet -ExecutionTimeLimit 0 -RestartCount 999 "
         f"-RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
         f"Set-ScheduledTask -TaskName '{name}' -Settings $s"], check=False)
    run(["schtasks", "/Run", "/TN", name])
    return f"scheduled task {name}, runs at logon (log: {log})"


def win_uninstall(name, quiet=False):
    run(["schtasks", "/End", "/TN", name], check=False)
    r = run(["schtasks", "/Delete", "/TN", name, "/F"], check=False)
    try:
        had_key = win_run_key(name, None)
    except OSError:
        had_key = False
    # the running pythonw may outlive the task; stop the one running our launcher
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | "
         f"Where-Object {{ $_.CommandLine -like '*{name}-launcher.pyw*' }} | "
         "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"], check=False)
    if r.returncode and not had_key and not quiet:
        print(f"no scheduled task or startup entry {name} found")


def port_ok(port):
    """Free, or used by qbt-stats itself (then this is an update)."""
    import socket
    with socket.socket() as s:
        s.settimeout(1)
        if s.connect_ex(("127.0.0.1", port)):
            return True
    try:
        body = urllib.request.urlopen(f"http://localhost:{port}/", timeout=3).read(4000).decode("utf-8", "replace")
        return "qBittorrent stats" in body or "qbt-stats" in body
    except Exception:
        return False


def check_qbt(url, key):
    """Try the API key once, so a typo shows up now rather than as an empty dashboard."""
    req = urllib.request.Request(url.rstrip("/") + "/api/v2/app/version", headers={"Authorization": f"Bearer {key}"})
    try:
        version = urllib.request.urlopen(req, timeout=5).read().decode()
        print(f"API key works (qBittorrent {version}).")
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            sys.exit("qBittorrent rejected this API key. Copy it again from Options → Web UI → API key.")
        print(f"Warning: qBittorrent answered HTTP {e.code}; installing anyway.")
    except OSError as e:
        print(f"Warning: qBittorrent isn't reachable at {url} ({e}); installing anyway.")


def probe(url, login):
    """'ok', 'login' (qBittorrent wants one, or rejected ours) or 'down'."""
    base = url.rstrip("/") + "/api/v2/"
    headers = {"Authorization": f"Bearer {login['QBT_API_KEY']}"} if login.get("QBT_API_KEY") else {}
    try:
        if login.get("QBT_USER"):
            data = urllib.parse.urlencode({"username": login["QBT_USER"],
                                           "password": login.get("QBT_PASS", "")}).encode()
            r = urllib.request.urlopen(urllib.request.Request(base + "auth/login", data=data,
                                                              headers={"Referer": url}), timeout=5)
            return "ok" if r.status == 204 or r.read().strip() == b"Ok." else "login"
        urllib.request.urlopen(urllib.request.Request(base + "app/version", headers=headers), timeout=5).read()
        return "ok"
    except urllib.error.HTTPError as e:
        return "login" if e.code in (401, 403) else "down"
    except OSError:
        return "down"


def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        sys.exit("\nCancelled.")


def guided(cfg):
    """Check that qBittorrent answers and settle how to sign in. Returns the new login settings,
    or None to keep the saved ones."""
    saved = {k: cfg[k] for k in ("QBT_API_KEY", "QBT_USER", "QBT_PASS") if k in cfg}
    login, new = saved, False
    print(f"Checking qBittorrent at {cfg['QBT_URL']} ...")
    while True:
        state = probe(cfg["QBT_URL"], login)
        if state == "ok":
            how = "API key" if login.get("QBT_API_KEY") else "user name" if login.get("QBT_USER") else "no login"
            print(f"✓ qBittorrent answers ({how}).\n")
            return login if new else None
        if state == "down":
            print(f"\nqBittorrent's Web UI doesn't answer at {cfg['QBT_URL']}.\n"
                  "Start qBittorrent and turn on Tools → Options → Web UI (on macOS: qBittorrent → Settings).")
            c = ask("Press Return to check again, type another address (e.g. http://localhost:8081), "
                    "or s to install anyway: ")
            if c.lower() == "s":
                return login if new else None
            if c:
                cfg["QBT_URL"] = c if "://" in c else "http://" + c
            continue
        print("\nqBittorrent wants a login" + (" and rejected the saved one." if login else ".") +
              "\n  1  I'll tick \"Bypass authentication for clients on localhost\" in Options → Web UI "
              "(easiest; then press 1)\n  2  Use an API key (qBittorrent 5.2+: Options → Web UI → API key)"
              "\n  3  Use my Web UI user name and password")
        c = ask("Choose 1, 2 or 3: ")
        if c == "1":
            login, new = {}, True
        elif c == "2":
            key = getpass.getpass("API key (paste it; it isn't shown): ").strip()
            login, new = ({"QBT_API_KEY": key}, True) if key else (login, new)
        elif c == "3":
            user = ask("User name: ")
            login, new = {"QBT_USER": user, "QBT_PASS": getpass.getpass("Password (not shown): ")}, True


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Install qbt-stats as a background service.")
    ap.add_argument("--uninstall", action="store_true", help="stop and remove the service")
    ap.add_argument("--purge", action="store_true", help="with --uninstall: also delete all statistics")
    ap.add_argument("--qbt-url", help="qBittorrent Web UI address (default http://localhost:8080)")
    ap.add_argument("--api-key", action="store_true",
                    help="sign in with a qBittorrent 5.2+ API key (you'll be asked for it; it isn't shown)")
    ap.add_argument("--qbt-user", help="Web UI user name, only needed if it asks for a login from this "
                                       "computer (you'll be asked for the password)")
    ap.add_argument("--no-login", action="store_true", help="forget a saved API key or password")
    ap.add_argument("--port", type=int, help="dashboard port (default 8899)")
    ap.add_argument("--no-lan", dest="lan", action="store_false", default=None,
                    help="don't let other devices at home read the dashboard")
    ap.add_argument("--lan", dest="lan", action="store_true", help="let them read it again (the default)")
    ap.add_argument("--no-notify", dest="notify", action="store_false", default=None,
                    help="no weekly summary or low-disk notifications")
    ap.add_argument("--notify", dest="notify", action="store_true", help="turn them back on (the default)")
    ap.add_argument("--guided", action="store_true",
                    help="check qBittorrent first and ask how to sign in (used by the double-click installers)")
    ap.add_argument("--settings-only", action="store_true",
                    help="only save settings; don't install a service (for Homebrew or a service you run yourself)")
    ap.add_argument("--name", default="qbt-stats", help=argparse.SUPPRESS)   # for side-by-side test installs
    a = ap.parse_args()

    if not IS_WIN and os.geteuid() == 0:
        sys.exit("Run this as your own user, not with sudo.")
    if sys.version_info < (3, 9):
        sys.exit("Python 3.9 or newer is needed.")
    ddir = data_dir()

    if a.uninstall:
        (mac_uninstall if IS_MAC else win_uninstall if IS_WIN else linux_uninstall)(a.name)
        if a.purge and ddir.exists():
            shutil.rmtree(ddir)
            print(f"deleted {ddir}")
        else:
            print(f"Service removed. Your statistics are still in {ddir}")
        return

    # settings from an earlier install are kept unless an option changes them
    settings_file = ddir / "settings.json"
    try:
        cfg = json.loads(settings_file.read_text())
    except (OSError, ValueError):
        cfg = {}
    cfg.setdefault("QBT_URL", "http://localhost:8080")
    cfg.setdefault("QBT_STATS_PORT", 8899)
    if a.qbt_url:
        cfg["QBT_URL"] = a.qbt_url
    if a.port:
        cfg["QBT_STATS_PORT"] = a.port
    if a.lan is not None:
        cfg["QBT_STATS_LAN"] = "1" if a.lan else "0"
    if a.notify is not None:
        cfg["QBT_STATS_NOTIFY"] = "1" if a.notify else "0"
    port = int(cfg["QBT_STATS_PORT"])
    if not a.settings_only and not port_ok(port):
        sys.exit(f"Port {port} is used by another program. Choose another one, e.g. --port {port + 1}")

    logins = ("QBT_API_KEY", "QBT_USER", "QBT_PASS")
    if a.guided:
        login = guided(cfg)
        if login is not None:   # None: the saved login (or none) already works
            for k in logins:
                cfg.pop(k, None)
            cfg.update(login)
    elif a.no_login or a.api_key or a.qbt_user:
        for k in logins:
            cfg.pop(k, None)
    if a.guided:
        pass
    elif a.api_key:
        key = getpass.getpass("qBittorrent API key (Options → Web UI → API key): ").strip()
        if not key:
            sys.exit("No API key entered.")
        check_qbt(cfg["QBT_URL"], key)
        cfg["QBT_API_KEY"] = key
    elif a.qbt_user:
        cfg["QBT_USER"] = a.qbt_user
        cfg["QBT_PASS"] = getpass.getpass(f"qBittorrent Web UI password for {a.qbt_user}: ")
    private_write(settings_file, json.dumps(cfg, indent=2) + "\n")
    if a.settings_only:
        print(f"Settings saved in {settings_file}. Restart qbt-stats to use them "
              f"(Homebrew: brew services restart qbt-stats).")
        return

    missing = [f for f in FILES if not (HERE / f).exists()]
    if missing:
        sys.exit(f"missing next to install.py: {', '.join(missing)}")
    ddir.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        (ddir / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(HERE / f, ddir / f)
    script = ddir / "qbt_stats.py"

    # the service itself only needs to know where the data folder is, when it isn't the usual one
    env = {"QBT_STATS_DIR": str(ddir)} if os.environ.get("QBT_STATS_DIR") else {}

    if IS_MAC:
        what = mac_install(a.name, script, env)
    elif IS_WIN:
        what = win_install(a.name, script, env, ddir)
    else:
        what = linux_install(a.name, script, env)

    url = f"http://localhost:{port}"
    for _ in range(20):
        try:
            urllib.request.urlopen(url + "/api/version", timeout=2).read()
            break
        except Exception:
            time.sleep(0.5)
    else:
        print("The service was installed but isn't answering yet; check the log below.")
    login = ("API key" if cfg.get("QBT_API_KEY") else f"user {cfg['QBT_USER']}" if cfg.get("QBT_USER")
             else "none (localhost bypass)")
    if a.guided:   # the double-click installers: show the result right away
        import webbrowser
        webbrowser.open(url)
    print(f"Installed qbt-stats {version()}: {what}\nProgram and data: {ddir}\n"
          f"qBittorrent: {cfg['QBT_URL']}, login: {login}\nDashboard: {url}")


if __name__ == "__main__":
    main()
