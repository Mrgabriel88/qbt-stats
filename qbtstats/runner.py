"""Starting and stopping the instances' recording, and running the service."""

import os
import signal
import socketserver
import sqlite3
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer

from .config import (DATA_DIR, DB_PATH, ENV_FIXED, HOST_NAME, INST_STATE, IS_WIN, LAN, log, PORT, REMOTE_SETTINGS,
    RUNNING, __version__)
from . import collector, instances, iplists, server, settings, updates

def restart_process():
    """Start again with the new settings: the same program, the same arguments."""
    for k in [k for k in os.environ if k.startswith("QBT_") and k not in ENV_FIXED]:
        del os.environ[k]   # loaded from the old settings.json: the new copy reads the file again
    args = [sys.executable] + sys.argv
    if IS_WIN:   # Windows has no real exec: start a new copy, then leave
        subprocess.Popen(args, stdout=sys.stdout, stderr=sys.stderr, close_fds=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        os._exit(0)
    os.execv(sys.executable, args)
SAMPLER = None


SERVER = None
IPINFO = None   # the collector's ISP/VPN lookup, shared with the torrent details
RUN_LOCK = threading.Lock()


def start_instance(inst):
    stop = threading.Event()
    sampler = collector.Sampler(inst, stop)
    col = collector.Collector(sampler, inst, IPINFO, stop)
    RUNNING[inst["id"]] = (col, sampler, stop, inst["conn"])
    threading.Thread(target=col.run, daemon=True, name=f"collect-{inst['id']}").start()
    threading.Thread(target=sampler.run, daemon=True, name=f"sample-{inst['id']}").start()
    if inst["id"] > 1:
        log(f"recording {inst['name']} ({inst['conn']['url']}) into {inst['db']}")
    return col, sampler


def stop_instance(iid):
    """Stop recording an instance: its threads finish what they're doing, and the last samples are saved."""
    col, sampler, stop, _ = RUNNING.pop(iid)
    stop.set()
    with col.lock:   # a collection in progress finishes first
        try:
            con = col.db()
            with con:
                sampler.flush(con)
            con.close()
        except Exception as e:
            log("couldn't save the last speed samples:", e)
    INST_STATE.pop(iid, None)


def sync_instances():
    """Start recording new instances, stop removed ones, and restart one whose address or login changed.
    Instance 1 runs for as long as the program does."""
    with RUN_LOCK:
        want = {i["id"]: i for i in instances.instances() if i["active"]}
        for iid in [k for k in RUNNING if k != 1 and (k not in want or RUNNING[k][3] != want[k]["conn"])]:
            stop_instance(iid)
        for iid, inst in want.items():
            if iid not in RUNNING:
                start_instance(inst)
            else:
                RUNNING[iid][0].inst["name"] = inst["name"]   # a rename only changes how notifications call it


instances.INSTANCE_LISTENERS.append(lambda: sync_instances() if 1 in RUNNING else None)


def save_pending():
    """Write the speed samples not yet in the database, so a restart leaves no gap in the Live chart."""
    for iid, (col, sampler, _, _) in list(RUNNING.items()):
        try:
            con = col.db()
            with con:
                sampler.flush(con)
            con.close()
        except Exception as e:
            log("couldn't save the last speed samples:", e)


def stop(*_):
    raise KeyboardInterrupt   # the service manager stops it (SIGTERM): leave like Ctrl+C, saving first


def backup_before_upgrade():
    """The first time a new series (0.6, 0.7 …) starts on statistics from an older one, keep a copy of stats.db as it
    was, in update/ (where Update now keeps its own copy, so an in-app update doesn't make a second one). Covers
    updates by git, Docker and Homebrew too. A new data folder gets no copy; only the series is noted."""
    series = ".".join(__version__.split("-")[0].split(".")[:2])
    new = not DB_PATH.exists()
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(DB_PATH, timeout=30)
        con.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
        row = con.execute("SELECT value FROM meta WHERE key = 'series'").fetchone()
        if row and row[0] == series:
            con.close()
            return
        dest = updates.UPDATE_DIR / f"stats-before-{__version__}.db"
        if not new and not dest.exists():
            updates.UPDATE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(".tmp")
            try:
                out = sqlite3.connect(tmp)
                with out:
                    con.backup(out)
                out.close()
                os.replace(tmp, dest)
                log(f"kept a copy of the statistics from before {__version__}: {dest}")
            except (OSError, sqlite3.Error) as e:
                tmp.unlink(missing_ok=True)
                log("couldn't keep a copy of the statistics before the update:", e)
                con.close()
                return   # try again at the next start
        with con:
            con.execute("INSERT OR REPLACE INTO meta VALUES('series', ?)", (series,))
        con.close()
    except sqlite3.Error as e:
        log("statistics not checked before starting:", e)


class Server(ThreadingHTTPServer):
    """The web server, without Python's lookup of the computer's full network name at the start: nothing uses the
    name, and the lookup can take over a minute (macOS, when the network's DNS doesn't answer)."""
    request_queue_size = 64   # Python's 5 are too few when several tabs load at once: the others were refused

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main():
    global SAMPLER, SERVER, IPINFO
    backup_before_upgrade()
    IPINFO = iplists.IPInfo()
    _, SAMPLER = start_instance(instances.instance(1))   # instance 1 (stats.db): the speed history and /metrics read it
    sync_instances()
    # home network can read; only this computer can act
    try:
        srv = SERVER = Server(("0.0.0.0" if LAN else "127.0.0.1", PORT), server.Handler)
    except OSError as e:
        sys.exit(f"qbt-stats can't use port {PORT}: {e.strerror}. Another program uses it; "
                 f"pick another port with QBT_STATS_PORT (installer: --port).")
    lan = f"  (also http://{HOST_NAME}.local:{PORT} at home, " \
          f"{'settings can be changed there too' if REMOTE_SETTINGS else 'read-only'})" if LAN else ""
    print(f"qbt-stats {__version__}: http://localhost:{PORT}{lan}  data: {DATA_DIR}", flush=True)
    signal.signal(signal.SIGTERM, stop)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        save_pending()
        return
    save_pending()
    if settings.RESTART.is_set():
        srv.server_close()
        if updates.UPDATE_RESTART.is_set():
            updates.hand_over()
        restart_process()
