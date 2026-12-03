#!/usr/bin/env python3
"""Install qbt-stats as a background service that starts when you log in.

    python3 install.py                 install, or update an existing install
    python3 install.py --uninstall     stop and remove the service (your statistics are kept)
    python3 install.py --uninstall --purge   also delete the statistics and downloaded lists

macOS: a launchd agent.  Linux: a systemd user service.  Windows: a Task Scheduler task at logon.
Run it as yourself, not as root / administrator. Only the Python standard library is needed.
"""
import argparse
import getpass
import os
import plistlib
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = ("qbt_stats.py", "dashboard.html", "world.json")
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


# ---------------------------------------------------------------- Windows: Task Scheduler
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
    run(["schtasks", "/Create", "/TN", name, "/SC", "ONLOGON", "/RL", "LIMITED", "/F",
         "/TR", f'"{pyw}" "{launcher}"'])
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
    # the running pythonw may outlive the task; stop the one running our launcher
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Get-CimInstance Win32_Process -Filter \"Name='pythonw.exe'\" | "
         f"Where-Object {{ $_.CommandLine -like '*{name}-launcher.pyw*' }} | "
         "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"], check=False)
    if r.returncode and not quiet:
        print(f"no scheduled task {name} found")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Install qbt-stats as a background service.")
    ap.add_argument("--uninstall", action="store_true", help="stop and remove the service")
    ap.add_argument("--purge", action="store_true", help="with --uninstall: also delete all statistics")
    ap.add_argument("--qbt-url", default="http://localhost:8080", help="qBittorrent Web UI address")
    ap.add_argument("--qbt-user", help="Web UI user name, only needed if it asks for a login from this "
                                       "computer (you'll be asked for the password)")
    ap.add_argument("--port", type=int, default=8899, help="dashboard port (default 8899)")
    ap.add_argument("--no-lan", action="store_true", help="don't let other devices at home read the dashboard")
    ap.add_argument("--no-notify", action="store_true", help="no weekly summary or low-disk notifications")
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

    missing = [f for f in FILES if not (HERE / f).exists()]
    if missing:
        sys.exit(f"missing next to install.py: {', '.join(missing)}")
    ddir.mkdir(parents=True, exist_ok=True)
    for f in FILES:
        shutil.copy2(HERE / f, ddir / f)
    script = ddir / "qbt_stats.py"

    env = {"QBT_URL": a.qbt_url, "QBT_STATS_PORT": str(a.port)}
    if os.environ.get("QBT_STATS_DIR"):
        env["QBT_STATS_DIR"] = str(ddir)
    if a.no_lan:
        env["QBT_STATS_LAN"] = "0"
    if a.no_notify:
        env["QBT_STATS_NOTIFY"] = "0"
    if a.qbt_user:
        env["QBT_USER"] = a.qbt_user
        env["QBT_PASS"] = getpass.getpass(f"qBittorrent Web UI password for {a.qbt_user}: ")

    if IS_MAC:
        what = mac_install(a.name, script, env)
    elif IS_WIN:
        what = win_install(a.name, script, env, ddir)
    else:
        what = linux_install(a.name, script, env)

    url = f"http://localhost:{a.port}"
    for _ in range(20):
        try:
            urllib.request.urlopen(url + "/api/live", timeout=2).read()
            break
        except Exception:
            time.sleep(0.5)
    else:
        print("The service was installed but isn't answering yet; check the log below.")
    print(f"Installed: {what}\nProgram and data: {ddir}\nDashboard: {url}")


if __name__ == "__main__":
    main()
