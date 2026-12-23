"""The web server: which hosts and devices may read or act, and the API routes."""

import ipaddress
import json
import os
import re
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler

from .config import (ACT_FROM, DATA_DIR, DB_PATH, HERE, HOST_NAME, log, notify, PORT, PUBLIC_PORT, REMOTE_SETTINGS,
    __version__)
from . import actions, blocking, details, fame, instances, library, metrics, qbittorrent, queries, settings, updates, view

SERVER_QBT = qbittorrent.QBT()
ALLOWED_HOSTS = {f"{h}:{p}" for h in ("localhost", "127.0.0.1", "[::1]") for p in {PORT, PUBLIC_PORT}}
# Endings home routers give their devices' names. None of them can be registered on the internet, so a website
# can't own e.g. "mac-studio.lan" and point it at this computer.
HOME_SUFFIXES = ("", ".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")
HOSTNAME_RE = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*")


def parse_hosts(text):
    """QBT_STATS_HOSTS: names separated by commas or spaces, without http:// or a port. Raises ValueError."""
    names = []
    for n in re.split(r"[,\s]+", (text or "").strip().lower()):
        n = n.removeprefix("http://").removeprefix("https://").rstrip("/").rstrip(".")
        if not n:
            continue
        if not HOSTNAME_RE.fullmatch(n):
            raise ValueError(f"“{n[:60]}” isn't a host name (letters, digits, - and dots, without a port).")
        if n not in names:
            names.append(n)
    return names


try:
    EXTRA_HOSTS = set(parse_hosts(os.environ.get("QBT_STATS_HOSTS")))
except ValueError as e:
    print("QBT_STATS_HOSTS ignored:", e, file=sys.stderr)
    EXTRA_HOSTS = set()
OWN_NAMES = {n for n in {HOST_NAME, (socket.gethostname() or "").split(".")[0].lower()} if n and n != "localhost"}
HOME_HOSTS = {n + s for n in OWN_NAMES for s in HOME_SUFFIXES} | EXTRA_HOSTS


def lan_host_ok(host):
    """Hosts other devices at home may use to read the dashboard: this computer's IP address, its own name (bare or
    with a home ending such as .local or .lan), or a name from QBT_STATS_HOSTS. Other domain names are refused, so a
    website can't point its own name at this server (DNS rebinding)."""
    name, _, port = host.rpartition(":")
    if not port.isdigit():   # no port: browsers leave out 80 and 443
        name, port = host, ""
    if name.strip("[]").lower().rstrip(".") in EXTRA_HOSTS:
        return True   # with any port: a reverse proxy has its own, usually 80 or 443
    if port not in (str(PORT), str(PUBLIC_PORT)):
        return False
    name = name.strip("[]").lower().rstrip(".")
    if name in HOME_HOSTS:
        return True
    try:
        return ipaddress.ip_address(name).is_private
    except ValueError:
        return False


STATIC = {"icon.svg": "image/svg+xml", "icon-192.png": "image/png", "icon-512.png": "image/png",
          "apple-touch-icon.png": "image/png", "favicon-64.png": "image/png",
          "manifest.webmanifest": "application/manifest+json"}


INSTANCE_ROUTES = {"/api/instances/test": instances.instance_test, "/api/instances/add": instances.instance_add,
                   "/api/instances/update": instances.instance_update, "/api/instances/remove": instances.instance_remove,
                   "/api/instances/reconnect": instances.instance_reconnect, "/api/instances/delete": instances.instance_delete}


class Handler(BaseHTTPRequestHandler):
    def is_local(self):
        """May this request change anything? Only from this computer itself, or from QBT_STATS_ACT_FROM."""
        client = ipaddress.ip_address(self.client_address[0].removeprefix("::ffff:"))
        host = self.headers.get("Host", "")
        if client.is_loopback and host in ALLOWED_HOSTS:
            return True
        return any(client in n for n in ACT_FROM) and (host in ALLOWED_HOSTS or lan_host_ok(host))

    def can_configure(self):
        """May this request open and change the settings and blocking? This computer, or with
        QBT_STATS_REMOTE_SETTINGS any device on the home network."""
        return self.is_local() or (REMOTE_SETTINGS and self.host_ok())

    def host_ok(self):
        # Reading is allowed from this computer and from devices on the home network, by IP or .local name.
        # Other host names are refused, so websites can't reach this server through DNS rebinding.
        client = ipaddress.ip_address(self.client_address[0].removeprefix("::ffff:"))
        if not (client.is_private or client.is_loopback or client.is_link_local):
            return False
        host = self.headers.get("Host", "")
        return host in ALLOWED_HOSTS or lan_host_ok(host)

    def handle(self):
        try:
            super().handle()
        except ConnectionError:   # the browser closed the tab or left the page before the answer was sent
            self.close_connection = True

    def do_GET(self):
        if not self.host_ok():
            return self.send(403, "text/plain", b"forbidden")
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self.send(200, "text/html; charset=utf-8", (HERE / "dashboard.html").read_bytes())
            if u.path == "/world.json":
                return self.send(200, "application/json", (HERE / "world.json").read_bytes(), cache=True)
            name = "favicon-64.png" if u.path == "/favicon.ico" else u.path.removeprefix("/static/")
            if name in STATIC and (u.path.startswith("/static/") or u.path == "/favicon.ico"):
                return self.send(200, STATIC[name], (HERE / "static" / name).read_bytes(), cache=True)
            if u.path == "/metrics":   # everything (All), or ?i=<id> for one instance
                view.VIEW.sel = view.resolve_view(q.get("i"))
                return self.send(200, "text/plain; version=0.0.4; charset=utf-8", metrics.metrics().encode())
            if u.path == "/api/backup":   # a consistent copy of the statistics, also while they're written to
                if not self.can_configure():
                    return self.send(403, "text/plain", b"only on the computer qbt-stats runs on")
                tmp = DATA_DIR / f"backup-{os.getpid()}-{threading.get_ident()}.tmp"
                try:
                    src, dst = sqlite3.connect(DB_PATH, timeout=30), sqlite3.connect(tmp)
                    with dst:
                        src.backup(dst)
                    src.close()
                    dst.close()
                    body = tmp.read_bytes()
                finally:
                    tmp.unlink(missing_ok=True)
                name = time.strftime("qbt-stats-backup-%Y-%m-%d.db")
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.sqlite3")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return
            if u.path == "/api/instances":   # names and colours for everyone; addresses only where settings can change
                full = self.can_configure()
                return self.send(200, "application/json", json.dumps(
                    {"instances": [instances.instance_public(i, full) for i in instances.instances()], "max": instances.MAX_INSTANCES,
                     "can_manage": full}).encode())
            if u.path in ("/api/settings", "/api/blocks", "/api/blocks/search"):
                if not self.can_configure():
                    return self.send(403, "application/json", b'{"error": "only on the computer qbt-stats runs on"}')
                res = settings.current_settings() if u.path == "/api/settings" else \
                    blocking.blocks_state(SERVER_QBT) if u.path == "/api/blocks" else blocking.block_search(q)
                return self.send(200, "application/json", json.dumps(res).encode())
            view.VIEW.sel = view.resolve_view(q.get("i"))   # the instance the page shows, or All
            routes = {"/api/stats": lambda: queries.stats(q),
                      "/api/torrent": lambda: details.torrent_detail(q),
                      "/api/country": lambda: details.country_detail(q),
                      "/api/isp": lambda: details.isp_detail(q),
                      "/api/ispinfo": lambda: details.isp_info(q),
                      "/api/dimsearch": lambda: queries.dim_search(q),
                      "/api/live": lambda: details.live(),
                      "/api/speed": lambda: queries.speed_history(q),
                      "/api/series": lambda: queries.chart_series(q),
                      "/api/fame": lambda: fame.hall_of_fame(q),
                      "/api/update": lambda: updates.check_release(60 if q.get("force") else 3600),
                      "/api/update/status": updates.update_status,
                      "/api/version": lambda: {"version": __version__},
                      # qBittorrent's global ratio limit; with goals=1 or 0 what the goals switch would change
                      "/api/share-limits": lambda: library.share_preview(q)}
            if u.path not in routes:
                return self.send(404, "text/plain", b"not found")
            res = routes[u.path]()
            if res is None:
                return self.send(404, "text/plain", b"not found")
            if u.path == "/api/stats":
                res["can_act"] = self.is_local()   # other devices get a read-only page
                res["can_configure"] = self.can_configure()
                res["update"] = updates.update_badge()
                res["version"] = __version__
            self.send(200, "application/json", json.dumps(res).encode())
        except PermissionError as e:
            self.send(502, "application/json", json.dumps({"error": str(e)}).encode())
        except ValueError as e:
            self.send(400, "application/json", json.dumps({"error": str(e)}).encode())
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            self.send(502, "application/json", json.dumps({"error": f"qBittorrent not reachable: {e}"}).encode())
        except Exception as e:   # a bug: answer with it instead of dropping the connection
            log("request failed:", self.path.split("?")[0], repr(e))
            self.send(500, "application/json", json.dumps({"error": "internal error"}).encode())
        finally:
            view.VIEW.sel = None

    def do_POST(self):
        # Only the dashboard itself may change things: same host, same origin, and a custom header that
        # other websites can't send without the browser asking this server first (which it never allows).
        origin = self.headers.get("Origin")
        local = self.is_local()
        configure = ("/api/settings/test", "/api/settings", "/api/blocks", "/api/library", "/api/update/install")
        if self.path in configure or self.path in INSTANCE_ROUTES:
            allowed = self.can_configure()
        elif self.path == "/api/emoji":   # emoji: only the look, like reading
            allowed = self.host_ok()
        else:
            allowed = local
        if (not allowed or self.headers.get("X-QBT-Stats") != "1"
                or (origin and urllib.parse.urlparse(origin).netloc != self.headers.get("Host"))):
            return self.send(403, "text/plain", b"forbidden")
        try:
            n = min(int(self.headers.get("Content-Length", 0)), 1 << 20)
            body = json.loads(self.rfile.read(n) or b"{}")
            if self.path == "/api/send-summary":
                title, text = queries.summary_text()
                notify(title, text)
                res = {"title": title, "text": text}
            elif self.path == "/api/action":
                res = actions.do_action(body)
            elif self.path == "/api/settings/test":
                res = settings.test_settings(body, local)
            elif self.path == "/api/settings":
                res = settings.save_settings(body, local)
            elif self.path == "/api/blocks":
                res = blocking.block_change(body, SERVER_QBT)
            elif self.path == "/api/library":
                res = library.library_change(body)
            elif self.path == "/api/emoji":
                res = library.emoji_change(body)
            elif self.path == "/api/update/install":
                res = updates.start_update()
            elif self.path in INSTANCE_ROUTES:
                res = INSTANCE_ROUTES[self.path](body, local)
            else:
                return self.send(404, "text/plain", b"not found")
            self.send(200, "application/json", json.dumps(res).encode())
        except (ValueError, KeyError) as e:
            self.send(400, "application/json", json.dumps({"error": str(e)}).encode())
        except urllib.error.HTTPError as e:
            self.send(502, "application/json", json.dumps({"error": f"qBittorrent refused: HTTP {e.code}"}).encode())
        except PermissionError as e:
            self.send(502, "application/json", json.dumps({"error": str(e)}).encode())
        except (urllib.error.URLError, ConnectionError, OSError) as e:
            self.send(502, "application/json", json.dumps({"error": f"qBittorrent not reachable: {e}"}).encode())

    def send(self, code, ctype, body, cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass
