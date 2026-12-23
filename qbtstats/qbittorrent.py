"""Talking to qBittorrent's Web API: logins (with ban safety), requests, and testing a connection."""

import base64
import http.cookiejar
import ipaddress
import json
import os
import threading
import urllib.request

from .config import HOST_NAME, QBT_URL, __version__

class QBT:
    """qBittorrent Web API client for one instance. Signs in with an API key (qBittorrent 5.2+, sent with every
    request), with a user name and password (a session cookie, renewed when it expires), or not at all when the
    Web UI lets this computer in without a login. Seedboxes: the address may include a path
    (https://box.example.com/qbittorrent), a login in front of the Web UI (HTTP basic auth) is sent along, and a
    self-signed certificate is accepted only when the instance says so.

    A rejected password isn't tried again: qBittorrent bans an address after a few failed logins, so the client
    stops and says so until the login is changed."""

    def __init__(self, conn=None):
        c = conn or env_conn()
        self.url = c["url"].rstrip("/")
        self.key, self.user, self.password = c.get("key") or "", c.get("user") or "", c.get("pass") or ""
        handlers = [urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())]
        if c.get("insecure"):
            import ssl
            ctx = ssl.create_default_context()
            ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.opener = urllib.request.build_opener(*handlers)
        self.opener.addheaders = [("User-Agent", f"qbt-stats/{__version__}")]
        if self.key:
            self.opener.addheaders.append(("Authorization", f"Bearer {self.key}"))
        elif c.get("basic_user"):
            tok = base64.b64encode(f"{c['basic_user']}:{c.get('basic_pass') or ''}".encode()).decode()
            self.opener.addheaders.append(("Authorization", f"Basic {tok}"))
        self.can_login = bool(self.user) and not self.key
        self.login_refused = None   # why the last login failed; no more tries until the login changes
        self.banned = False
        self.login_lock = threading.Lock()   # the collector, the speed check and the page share this client

    def login(self):
        with self.login_lock:   # one at a time: the others then see that it was refused, and don't try too
            self._login()

    def _login(self):
        if self.login_refused:
            raise PermissionError(self.login_refused)
        data = urllib.parse.urlencode({"username": self.user, "password": self.password}).encode()
        req = urllib.request.Request(self.url + "/api/v2/auth/login", data=data, headers={"Referer": self.url})
        try:
            r = self.opener.open(req, timeout=15)
            ok = r.status == 204 or r.read().strip() == b"Ok."
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403):
                raise
            # 401: a wrong user name or password (since qBittorrent 5.2; before, it answered 200 "Fails.").
            # 403: qBittorrent has banned this address for a while.
            ok, self.banned = False, e.code == 403
        if not ok:
            self.login_refused = (
                "qBittorrent has blocked this computer for a while after failed logins; check the login in the "
                "settings, and try again later" if self.banned else
                "qBittorrent rejected the user name or password. qbt-stats stopped trying, so qBittorrent doesn't "
                "ban this computer; check the login in the settings")
            raise PermissionError(self.login_refused)

    def _open(self, req, timeout):
        try:
            try:
                return self.opener.open(req, timeout=timeout).read()
            except urllib.error.HTTPError as e:
                if e.code in (401, 403) and self.can_login:   # not signed in yet, or the session expired
                    self.login()
                    return self.opener.open(req, timeout=timeout).read()
                raise
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise PermissionError(self.login_hint()) from e
            raise

    def login_hint(self):
        if self.login_refused:
            return self.login_refused
        if self.key:
            return "qBittorrent rejected the API key; check it, or make a new one under Options → Web UI"
        if self.can_login:
            return "qBittorrent rejected the user name or password"
        return ("qBittorrent asks for a login: tick 'Bypass authentication for clients on localhost' "
                "under Options → Web UI, or give qbt-stats an API key")

    def post(self, path, **data):
        return self._open(urllib.request.Request(self.url + "/api/v2/" + path,
                                                 data=urllib.parse.urlencode(data).encode()), 60)

    def get(self, path, **params):
        url = self.url + "/api/v2/" + path + ("?" + urllib.parse.urlencode(params) if params else "")
        return json.loads(self._open(url, 30))


def qbt_is_local(url):
    """Is this qBittorrent on this computer (so its download folder's disk can be checked here)?"""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("localhost", f"{HOST_NAME}.local", HOST_NAME):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def env_conn():
    """Instance 1's connection, from the settings (settings.json or environment variables)."""
    g = os.environ.get
    return {"url": QBT_URL, "key": g("QBT_API_KEY", "").strip(), "user": g("QBT_USER", ""), "pass": g("QBT_PASS", ""),
            "basic_user": g("QBT_BASIC_USER", ""), "basic_pass": g("QBT_BASIC_PASS", ""),
            "insecure": g("QBT_INSECURE", "0") == "1"}


def probe(conn):
    """Try a qBittorrent address and login: {"result": "ok" | "login" | "banned" | "cert" | "down", "version"}.
    One login at most, so a wrong password doesn't count towards qBittorrent's ban."""
    q = QBT(conn)
    try:
        if q.can_login:
            q.login()
        return {"result": "ok", "version": q._open(q.url + "/api/v2/app/version", 8).decode()[:40]}
    except PermissionError:
        return {"result": "banned" if q.banned else "login"}
    except urllib.error.HTTPError as e:
        if e.code == 403:
            try:
                if b"banned" in e.read().lower():
                    return {"result": "banned"}
            except OSError:
                pass
        return {"result": "login" if e.code in (401, 403) else "down", "code": e.code}
    except urllib.error.URLError as e:
        if "CERTIFICATE" in str(e.reason).upper():
            return {"result": "cert"}
        return {"result": "down"}
    except (OSError, ValueError):
        return {"result": "down"}


def probe_qbt(url, login, keep_basic=True):
    """The settings page's test, with its QBT_* login. keep_basic: also send the saved login in front of the
    Web UI, which must not go to an address it wasn't saved for."""
    conn = {**env_conn(), "url": url, "key": login.get("QBT_API_KEY", ""), "user": login.get("QBT_USER", ""),
            "pass": login.get("QBT_PASS", "")}
    if not keep_basic:
        conn.update(basic_user="", basic_pass="")
    return probe(conn)


def check_url(url):
    u = urllib.parse.urlparse((url or "").strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError("The qBittorrent address should look like http://localhost:8080")
    return url.strip().rstrip("/")
