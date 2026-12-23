"""The settings page: reading and saving settings.json, and testing the qBittorrent login."""

import json
import os
import socket
import threading
from pathlib import Path

from .config import (ALERTS, BETA, CAP_COUNT, CAP_DAY, CAP_GB, DATA_DIR, ENV_FIXED, HOST_NAME, LAN, log, NOTIFY,
    PORT, PUBLIC_PORT, QBT_URL, REMOTE_SETTINGS, UPDATE_CHECK, __version__)
from . import qbittorrent, runner, server

SETTINGS_FILE = DATA_DIR / "settings.json"
LOGIN_KEYS = ("QBT_API_KEY", "QBT_USER", "QBT_PASS")
BASIC_KEYS = ("QBT_BASIC_USER", "QBT_BASIC_PASS")   # the login in front of the Web UI
SECRETS = ("QBT_API_KEY", "QBT_PASS", "QBT_BASIC_PASS")
RESTART = threading.Event()


def read_settings_file():
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def current_settings():
    """What the settings page shows. Secrets are never sent back: only whether one is saved."""
    g = os.environ.get
    return {"qbt_url": QBT_URL, "login": "key" if g("QBT_API_KEY") else "user" if g("QBT_USER") else "none",
            "user": g("QBT_USER", ""), "port": PORT, "lan": LAN, "notify": NOTIFY, "alerts": ALERTS,
            "remote_settings": REMOTE_SETTINGS, "update_check": UPDATE_CHECK, "beta": BETA,
            "cap_gb": CAP_GB, "cap_count": CAP_COUNT, "cap_day": CAP_DAY,
            "hosts": ", ".join(sorted(server.EXTRA_HOSTS)), "host_name": HOST_NAME,
            "fixed": sorted(ENV_FIXED), "data_dir": str(DATA_DIR), "in_docker": Path("/.dockerenv").exists(),
            "version": __version__}


def login_from(body, keep_saved=True):
    """The login the settings page asks for. An empty key or password keeps the saved one, unless
    `keep_saved` is False: another device asked for a new qBittorrent address, and a saved key or password
    must not be sent to an address it wasn't saved for."""
    kind = body.get("login")
    if not keep_saved and kind in ("key", "user") and not (body.get("key") if kind == "key" else body.get("pass")):
        raise ValueError("For a new qBittorrent address, enter the " + ("API key" if kind == "key" else "password") +
                         " again: a saved one is only sent to the address it was saved for.")
    if kind == "key":
        key = (body.get("key") or "").strip() or os.environ.get("QBT_API_KEY", "")
        if not key:
            raise ValueError("Enter the API key from qBittorrent (Options → Web UI → API key).")
        return {"QBT_API_KEY": key}
    if kind == "user":
        user = (body.get("user") or "").strip()
        if not user:
            raise ValueError("Enter the qBittorrent user name.")
        pw = body.get("pass") or ""
        if not pw and user == os.environ.get("QBT_USER"):
            pw = os.environ.get("QBT_PASS", "")
        return {"QBT_USER": user, "QBT_PASS": pw}
    if kind == "none":
        return {}
    raise ValueError("unknown login type")


def test_settings(body, local=True):
    url = qbittorrent.check_url(body.get("qbt_url"))
    keep_saved = local or url == QBT_URL
    return qbittorrent.probe_qbt(url, login_from(body, keep_saved), keep_saved)


def check_new_address(body):
    """Another device wants a new qBittorrent address. A saved login must not go there with it: the request has to
    say which login to use, and one that's set outside settings.json (so it would stay) can't be used at all."""
    if any(k in ENV_FIXED and os.environ.get(k) for k in SECRETS):
        raise ValueError("The qBittorrent login is set outside these settings, so its address can only be changed "
                         "on the computer qbt-stats runs on.")
    if body.get("login") is None and any(os.environ.get(k) for k in SECRETS):
        raise ValueError("For a new qBittorrent address, choose the login again: a saved one is only sent to the "
                         "address it was saved for.")


def save_settings(body, local=True):
    """Write settings.json (readable only by you) and restart with it. Settings fixed by environment
    variables stay as they are. From another device (`local` False) a few can't change: whether other devices
    may open the page or change the settings, so it can't lock itself out or hand the settings to others."""
    cfg = read_settings_file()
    new = {"QBT_URL": qbittorrent.check_url(body.get("qbt_url"))}
    port = int(body.get("port") or PORT)
    if not 1024 <= port <= 65535:
        raise ValueError("Choose a port between 1024 and 65535.")
    if port != PORT:
        with socket.socket() as sk:
            try:
                sk.bind(("0.0.0.0" if LAN else "127.0.0.1", port))
            except OSError:
                raise ValueError(f"Port {port} is used by another program.")
    new["QBT_STATS_PORT"] = port
    for k, f in (("QBT_STATS_LAN", "lan"), ("QBT_STATS_NOTIFY", "notify"), ("QBT_STATS_ALERTS", "alerts"),
                 ("QBT_STATS_REMOTE_SETTINGS", "remote_settings"), ("QBT_STATS_UPDATE_CHECK", "update_check"),
                 ("QBT_STATS_BETA", "beta")):
        new[k] = "1" if body.get(f) else "0"
    if body.get("cap_gb") is not None:
        try:
            cap = float(body.get("cap_gb") or 0)
            day = int(body.get("cap_day") or 1)
        except (TypeError, ValueError):
            raise ValueError("The data cap should be a number of GB.") from None
        if cap < 0 or not 1 <= day <= 28 or body.get("cap_count") not in ("up", "down", "both"):
            raise ValueError("Check the data cap: a number of GB, what it counts, and a day from 1 to 28.")
        new.update(QBT_STATS_CAP_GB=f"{cap:g}", QBT_STATS_CAP_COUNT=body["cap_count"], QBT_STATS_CAP_DAY=str(day))
    if body.get("hosts") is not None:
        new["QBT_STATS_HOSTS"] = ",".join(server.parse_hosts(body["hosts"]))
    if not local:
        new["QBT_STATS_LAN"] = "1" if LAN else "0"
        new["QBT_STATS_REMOTE_SETTINGS"] = "1" if REMOTE_SETTINGS else "0"
        new["QBT_STATS_HOSTS"] = ",".join(sorted(server.EXTRA_HOSTS))
    keep_saved = local or new["QBT_URL"] == QBT_URL or "QBT_URL" in ENV_FIXED
    if not keep_saved:
        check_new_address(body)
        for k in BASIC_KEYS:
            cfg.pop(k, None)
    if body.get("login") is not None:
        login = login_from(body, keep_saved)
        for k in LOGIN_KEYS:
            cfg.pop(k, None)
        new.update(login)
    for k, v in new.items():
        if k not in ENV_FIXED:
            cfg[k] = v
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)
    new_port = PORT if "QBT_STATS_PORT" in ENV_FIXED else port
    threading.Timer(0.5, lambda: (RESTART.set(), runner.SERVER.shutdown())).start()
    log("settings changed on the settings page; restarting")
    return {"saved": True, "port": new_port if PUBLIC_PORT == PORT else PUBLIC_PORT}
