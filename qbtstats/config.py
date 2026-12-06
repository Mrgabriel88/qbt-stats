"""Settings (environment variables and settings.json), paths, constants, logging and notifications."""

import ipaddress
import json
import os
import platform
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import __version__  # noqa: F401  (the version is in qbtstats/__init__.py)
INST_STATE = {}   # instance id -> {"error": the collector's last problem talking to qBittorrent}, shown on the page

IS_MAC, IS_WIN = sys.platform == "darwin", os.name == "nt"


def default_data_dir():
    if IS_MAC:
        return Path.home() / "Library/Application Support/qbt-stats"
    if IS_WIN:
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "qbt-stats"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "qbt-stats"


DATA_DIR = Path(os.environ.get("QBT_STATS_DIR", default_data_dir()))


ENV_FIXED = {k for k in os.environ if k.startswith("QBT_")}   # set outside settings.json: these win


def load_settings():
    """settings.json in the data folder (written by install.py, readable only by you) fills in any setting
    that isn't set as an environment variable."""
    try:
        for k, v in json.loads((DATA_DIR / "settings.json").read_text()).items():
            if k.startswith("QBT_") and v is not None:
                os.environ.setdefault(k, str(v))
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as e:
        print("settings.json ignored:", e, file=sys.stderr)


load_settings()
QBT_URL = os.environ.get("QBT_URL", "http://localhost:8080").rstrip("/")
DB_PATH = DATA_DIR / "stats.db"
PORT = int(os.environ.get("QBT_STATS_PORT", "8899"))
INTERVAL = int(os.environ.get("QBT_STATS_INTERVAL", "30"))
SPEED_EVERY = float(os.environ.get("QBT_STATS_SPEED_EVERY", "1.5"))   # one tiny request
SPEED_MIN_DAYS = 35     # per-minute speed history; older speed comes from the hourly table
BACKOFF = (5, 10, 30, 60)   # extra seconds between speed checks after 1, 2, 3, 4+ failures in a row
RAW_KEEP = 3600         # every 1.5-second speed sample is kept this long (~2,400 rows, ~100 KB)
PEERS_EVERY = float(os.environ.get("QBT_STATS_PEERS_EVERY", "10"))    # only changes since the last call
NOTIFY = os.environ.get("QBT_STATS_NOTIFY", "1") != "0"
ALERTS = os.environ.get("QBT_STATS_ALERTS", "1") != "0"     # notify when qBittorrent is unreachable or firewalled
LAN = os.environ.get("QBT_STATS_LAN", "1") != "0"
UPDATE_CHECK = os.environ.get("QBT_STATS_UPDATE_CHECK", "1") != "0"   # once a day: is there a newer release?
BETA = os.environ.get("QBT_STATS_BETA", "0") == "1"   # also offer pre-releases (0.6.0-beta.1 …)


def _env_num(k, default, cast=float):
    try:
        return cast(os.environ.get(k) or default)
    except ValueError:
        return cast(default)


CAP_GB = max(0.0, _env_num("QBT_STATS_CAP_GB", 0))                    # monthly data cap; 0 = none
CAP_COUNT = os.environ.get("QBT_STATS_CAP_COUNT", "both") if os.environ.get("QBT_STATS_CAP_COUNT") in ("up", "down", "both") else "both"
CAP_DAY = min(28, max(1, _env_num("QBT_STATS_CAP_DAY", 1, int)))      # the day of the month it starts again
REMOTE_SETTINGS = LAN and os.environ.get("QBT_STATS_REMOTE_SETTINGS", "0") == "1"
PUBLIC_PORT = int(os.environ.get("QBT_STATS_PUBLIC_PORT") or PORT)
ACT_FROM = [ipaddress.ip_network(n.strip(), strict=False)
            for n in os.environ.get("QBT_STATS_ACT_FROM", "").split(",") if n.strip()]
DISK_PATH = os.environ.get("QBT_STATS_DISK_PATH")
HERE = Path(__file__).resolve().parent.parent   # the program folder: qbt_stats.py, dashboard.html, static/
TRACKER_EVERY = 15 * 60
DISK_EVERY = 10 * 60

ASN_URL = "https://iptoasn.com/data/ip2asn-combined.tsv.gz"
VPN_URL = "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/vpn/ipv4.txt"
DC_URL = "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/datacenter/ipv4.txt"
REFRESH_EVERY = 7 * 86400


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, file=sys.stderr, flush=True)


def notify(title, text):
    if not NOTIFY:
        return
    try:
        if IS_MAC:
            q = lambda s: '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'
            cmd = ["osascript", "-e", f"display notification {q(text)} with title {q(title)}"]
        elif IS_WIN:
            # a Windows toast; title and text arrive as environment variables, never as code
            ps = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
                  "ContentType=WindowsRuntime] > $null;"
                  "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent(1);"
                  "$t = $x.GetElementsByTagName('text');"
                  "$t.Item(0).AppendChild($x.CreateTextNode($env:QBT_T)) > $null;"
                  "$t.Item(1).AppendChild($x.CreateTextNode($env:QBT_B)) > $null;"
                  "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
                  "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app)"
                  ".Show([Windows.UI.Notifications.ToastNotification]::new($x))")
            subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=30,
                           capture_output=True, env={**os.environ, "QBT_T": str(title), "QBT_B": str(text)},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return
        else:
            cmd = ["notify-send", "--app-name=qBittorrent stats", str(title), str(text)]
        subprocess.run(cmd, timeout=15, capture_output=True)
    except Exception as e:
        log("notification failed:", e)
def local_name():
    """This computer's name on the home network, without .local (macOS: its Bonjour name)."""
    if IS_MAC:
        try:
            name = subprocess.run(["scutil", "--get", "LocalHostName"], capture_output=True, text=True,
                                  timeout=5).stdout.strip()
            if name:
                return name.lower()
        except Exception:
            pass
    return (socket.gethostname() or platform.node()).split(".")[0].lower()


HOST_NAME = (os.environ.get("QBT_STATS_HOSTNAME") or local_name()).lower().removesuffix(".local")


RUNNING = {}   # instance id -> (collector, sampler, stop event, connection it runs with)
