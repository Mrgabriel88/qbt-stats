"""Several qBittorrent instances: the instances list, adding, changing, removing and deleting them."""

import ipaddress
import json
import os
import platform
import re
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from .config import DATA_DIR, INST_STATE, IS_MAC, log, RUNNING
from . import qbittorrent

# Instance 1 is the qBittorrent from the settings above and records into stats.db, as always. Every added instance
# records into its own file (stats-2.db …) with the same tables, so stats.db is never rewritten. instances.json
# (readable only by you) keeps the added ones, with their logins, and the names and colours of all.
# Removing an instance only stops it recording: its file stays and keeps counting in "All". Up to MAX_INSTANCES
# files, the most SQLite opens together for the combined view.
INSTANCES_FILE = DATA_DIR / "instances.json"
MAX_INSTANCES = 10
INSTANCE_COLORS = ["#257de0", "#e8702a", "#12a37f", "#7a5ae0", "#d6457f", "#b58b00", "#1597b5", "#8c6a46",
                   "#5f6f80", "#c43d3d"]
INST_LOCK = threading.Lock()
INSTANCE_LISTENERS = []   # called after any change (the collectors start and stop with it)


def default_instance_name():
    if IS_MAC:
        try:
            n = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=5).stdout.strip()
            if n:
                return " ".join(n.split())[:40]
        except Exception:
            pass
    if Path("/.dockerenv").exists():
        return "qBittorrent"
    n = (socket.gethostname() or platform.node() or "").split(".")[0]
    return n[:1].upper() + n[1:40] if n else "This computer"


def _read_inst_file():
    try:
        d = json.loads(INSTANCES_FILE.read_text())
        return d if isinstance(d, dict) and isinstance(d.get("instances"), list) else {"instances": []}
    except (OSError, ValueError):
        return {"instances": []}


def _write_inst_file(d):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INSTANCES_FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=2)
    os.replace(tmp, INSTANCES_FILE)


def instances():
    """Every instance, recording or removed, instance 1 first: {id, name, color, db, active, removed, conn …}."""
    saved = {i.get("id"): i for i in _read_inst_file()["instances"] if isinstance(i, dict)}
    one = saved.get(1) or {}
    out = [{"id": 1, "name": one.get("name") or default_instance_name(), "color": one.get("color") or INSTANCE_COLORS[0],
            "db": "stats.db", "active": True, "removed": None, "added": one.get("added"), "conn": qbittorrent.env_conn()}]
    for i in sorted((v for k, v in saved.items() if isinstance(k, int) and k > 1), key=lambda v: v["id"]):
        conn = {k: i.get(k, "") for k in ("url", "key", "user", "pass", "basic_user", "basic_pass")}
        conn["insecure"] = bool(i.get("insecure"))
        out.append({"id": i["id"], "name": i.get("name") or f"qBittorrent {i['id']}",
                    "color": i.get("color") or INSTANCE_COLORS[(i["id"] - 1) % len(INSTANCE_COLORS)],
                    "db": f"stats-{i['id']}.db", "active": bool(i.get("active", True)), "removed": i.get("removed"),
                    "added": i.get("added"), "conn": conn})
    return out


def instance(iid):
    for i in instances():
        if i["id"] == iid:
            return i
    raise ValueError("There's no such qBittorrent instance.")


def instance_public(i, full=False):
    """What the page may see: never a key or password, and the address only where settings can be changed."""
    out = {k: i[k] for k in ("id", "name", "color", "active", "removed", "added")}
    st = INST_STATE.get(i["id"])
    out["recording"] = i["id"] in RUNNING
    out["ok"] = bool(st and st.get("last_ok") and not st.get("error"))
    if full:
        out["error"] = st.get("error") if st else None
        c = i["conn"]
        out.update(url=c["url"], login="key" if c.get("key") else "user" if c.get("user") else "none",
                   user=c.get("user", ""), basic=bool(c.get("basic_user")), basic_user=c.get("basic_user", ""),
                   insecure=bool(c.get("insecure")), plain_http=plain_http_warning(c["url"]))
    return out


def plain_http_warning(url):
    """A password sent over plain http to something outside this computer and the home network can be read
    on its way."""
    u = urllib.parse.urlparse(url)
    if u.scheme != "http":
        return False
    host = (u.hostname or "").lower()
    if host in ("localhost",) or host.endswith(".local") or "." not in host and ":" not in host:
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_loopback or ip.is_private or ip.is_link_local)
    except ValueError:
        return True   # a name on the internet


def has_stats(path):
    """Worth keeping: some upload or download recorded, or recording for over an hour. A just-added instance
    that's removed again (a typo, the wrong one) leaves nothing behind."""
    if not path.exists():
        return False
    try:
        con = sqlite3.connect(path, timeout=30)
        traffic = con.execute("SELECT COALESCE(SUM(up + down), 0) FROM torrent_hour").fetchone()[0]
        since = con.execute("SELECT value FROM meta WHERE key = 'since'").fetchone()
        con.close()
        return traffic > 0 or bool(since and time.time() - int(since[0]) > 3600)
    except sqlite3.OperationalError:
        return False   # no tables yet: nothing was recorded
    except sqlite3.Error:
        return True    # can't tell: keep it


def conn_from(body, old=None, keep_saved=True):
    """An instance's connection from the page's form. An empty key or password keeps the saved one, but only for
    the same address: a saved secret is never sent to an address it wasn't saved for."""
    url = qbittorrent.check_url(body.get("url"))
    old = old or {}
    same = keep_saved and old.get("url") == url
    kind = body.get("login")
    c = {"url": url, "key": "", "user": "", "pass": "", "insecure": bool(body.get("insecure"))}
    if kind == "key":
        c["key"] = (body.get("key") or "").strip() or (old.get("key", "") if same else "")
        if not c["key"]:
            raise ValueError("Enter the API key from qBittorrent (Options → Web UI → API key).")
    elif kind == "user":
        c["user"] = (body.get("user") or "").strip()
        if not c["user"]:
            raise ValueError("Enter the qBittorrent user name.")
        c["pass"] = body.get("pass") or (old.get("pass", "") if same and c["user"] == old.get("user") else "")
        if not c["pass"]:
            raise ValueError("Enter the qBittorrent password.")
    elif kind != "none":
        raise ValueError("unknown login type")
    c["basic_user"] = (body.get("basic_user") or "").strip()
    c["basic_pass"] = body.get("basic_pass") or (old.get("basic_pass", "") if same and c["basic_user"] == old.get("basic_user") else "")
    if c["basic_user"] and c["key"]:
        raise ValueError("An API key and a login in front of the Web UI can't be used together (both use the same "
                         "header); sign in with the qBittorrent user name and password instead.")
    return c


def _name(body, default):
    n = " ".join(str(body.get("name") or "").split())[:40]
    return n or default


def _color(body, default):
    c = str(body.get("color") or "")
    return c if c in INSTANCE_COLORS or re.fullmatch(r"#[0-9a-fA-F]{6}", c) else default


def _changed():
    for f in INSTANCE_LISTENERS:
        try:
            f()
        except Exception as e:
            log("instances: couldn't apply the change:", e)


def instance_test(body, local=True):
    old = instance(int(body["id"]))["conn"] if body.get("id") else None
    c = conn_from(body, old, local)
    return {**qbittorrent.probe(c), "plain_http": plain_http_warning(c["url"])}


def instance_add(body, local=True):
    c = conn_from(body, None, local)
    with INST_LOCK:
        all_ = instances()
        if len(all_) >= MAX_INSTANCES:
            raise ValueError(f"qbt-stats keeps up to {MAX_INSTANCES} instances, including removed ones that still "
                             "have statistics. Delete the statistics of one you don't need any more first.")
        norm = lambda u: u.rstrip("/").lower()
        if any(norm(i["conn"]["url"]) == norm(c["url"]) for i in all_):
            raise ValueError("This qBittorrent is already added.")
        p = qbittorrent.probe(c)
        if p["result"] != "ok":
            raise ValueError({"login": "qBittorrent didn't accept the login.", "banned": "qBittorrent has blocked "
                              "this computer for a while after failed logins; try again later.",
                              "cert": "The address's certificate isn't trusted. If it's your own seedbox with a "
                              "self-signed certificate, tick “Trust its certificate”.",
                              }.get(p["result"], "qBittorrent didn't answer at this address."))
        d = _read_inst_file()
        iid = max(i["id"] for i in all_) + 1
        used = {i["color"] for i in all_}
        color = next((x for x in INSTANCE_COLORS if x not in used), INSTANCE_COLORS[(iid - 1) % len(INSTANCE_COLORS)])
        host = urllib.parse.urlparse(c["url"]).hostname or "qBittorrent"
        entry = {"id": iid, "name": _name(body, host), "color": _color(body, color), "active": True, "removed": None,
                 "added": int(time.time()), **c}
        stale = DATA_DIR / f"stats-{iid}.db"   # left over from a deleted instance with this number: start clean
        if stale.exists():
            _set_aside(stale)
        d["instances"].append(entry)
        _write_inst_file(d)
    log(f"instances: added {entry['name']} ({c['url']})")
    _changed()
    return instance_public(instance(iid), True)


def instance_update(body, local=True):
    """Rename, recolour, or (instances 2 and up) change the address or login."""
    iid = int(body["id"])
    with INST_LOCK:
        cur = instance(iid)
        d = _read_inst_file()
        e = next((i for i in d["instances"] if i.get("id") == iid), None)
        if e is None:
            e = {"id": iid}
            d["instances"].append(e)
        e["name"] = _name(body, cur["name"]) if "name" in body else cur["name"]
        e["color"] = _color(body, cur["color"]) if "color" in body else cur["color"]
        if iid > 1 and body.get("url"):
            c = conn_from(body, cur["conn"], local)
            if c != cur["conn"]:
                if qbittorrent.probe(c)["result"] != "ok":
                    raise ValueError("qBittorrent didn't accept this address or login; nothing was changed.")
                e.update(c)
        _write_inst_file(d)
    _changed()
    return instance_public(instance(iid), True)


def instance_remove(body, local=True):
    """Stop recording an instance. Its statistics stay and keep counting; one that never recorded anything is
    removed completely."""
    iid = int(body["id"])
    if iid == 1:
        raise ValueError("The first instance can't be removed; change its address in the settings instead.")
    with INST_LOCK:
        cur = instance(iid)
        d = _read_inst_file()
        path = DATA_DIR / cur["db"]
        if has_stats(path):
            for e in d["instances"]:
                if e.get("id") == iid:
                    e.update(active=False, removed=int(time.time()))
            gone = False
        else:
            d["instances"] = [e for e in d["instances"] if e.get("id") != iid]
            gone = True
        _write_inst_file(d)
    if gone:
        _changed()   # the collector lets go of the file first
        for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
            try:
                f.unlink()
            except FileNotFoundError:
                pass
    else:
        _changed()
    log(f"instances: removed {cur['name']}" + (" (it had no statistics)" if gone else "; its statistics stay"))
    return {"removed": iid, "deleted": gone}


def instance_reconnect(body, local=True):
    iid = int(body["id"])
    with INST_LOCK:
        d = _read_inst_file()
        for e in d["instances"]:
            if e.get("id") == iid:
                e.update(active=True, removed=None)
        _write_inst_file(d)
    _changed()
    return instance_public(instance(iid), True)


def _set_aside(path):
    """Never delete statistics outright: move the file to deleted/ in the data folder."""
    dest = DATA_DIR / "deleted"
    dest.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for f in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if f.exists():
            os.replace(f, dest / f"{path.stem}-{stamp}{f.name[len(path.stem):]}")   # stats-2-<time>.db(-wal)


def instance_delete(body, local=True):
    """Delete a removed instance's statistics: they no longer count in "All". The file is moved to deleted/ in
    the data folder, so a mistake can still be undone by hand. Needs its name typed as confirmation."""
    iid = int(body["id"])
    if iid == 1:
        raise ValueError("The first instance's statistics can't be deleted here.")
    with INST_LOCK:
        cur = instance(iid)
        if cur["active"]:
            raise ValueError("Remove the instance first.")
        if (body.get("confirm") or "").strip() != cur["name"]:
            raise ValueError(f"Type the instance's name, {cur['name']}, to confirm.")
        d = _read_inst_file()
        d["instances"] = [e for e in d["instances"] if e.get("id") != iid]
        _write_inst_file(d)
    _changed()
    _set_aside(DATA_DIR / cur["db"])
    log(f"instances: deleted the statistics of {cur['name']}")
    return {"deleted": iid}
