"""IP address -> ISP, VPN / data center, and country, from offline lists refreshed weekly."""

import bisect
import gzip
import ipaddress
import os
import re
import sqlite3
import threading
import time
import urllib.request

from .config import ASN_URL, DATA_DIR, DC_URL, log, REFRESH_EVERY, VPN_URL

VPN_WORDS = re.compile(r"\bvpn\b|proton|mullvad|nordvpn|packethub|surfshark|expressvpn|private internet access|"
                       r"\bivpn\b|windscribe|airvpn|cyberghost|torguard|hide\.me", re.I)
DC_WORDS = re.compile(r"hosting|datacenter|data center|data-center|\bserver|cloud|\bcolo|\bvps\b|m247|leaseweb|"
                      r"\bovh|hetzner|datacamp|cdn77|digitalocean|linode|akamai|vultr|choopa|contabo|amazon|"
                      r"microsoft|oracle|scaleway|online s\.a\.s|feral|seedhost|whatbox|ultra\.cc|psychz|"
                      r"servers\.com|serverion|worldstream|clouvider|frantech|buyvm", re.I)
KIND_NAMES = {"vpn": "Known VPN provider", "dc": "Datacenter / server", "home": "Home or mobile ISP",
              "?": "Unknown"}


def _key16(ip):
    a = ipaddress.ip_address(ip)
    if a.version == 4:
        a = ipaddress.IPv6Address("::ffff:" + str(a))
    return a.packed


def _ranges(path):
    """CIDR list file -> sorted, merged (starts, ends) of IPv4 ints."""
    rs = []
    for line in open(path, encoding="utf-8", errors="ignore"):
        line = line.split("#")[0].strip()
        if not line:
            continue
        try:
            n = ipaddress.ip_network(line, strict=False)
        except ValueError:
            continue
        if n.version == 4:
            rs.append((int(n[0]), int(n[-1])))
    rs.sort()
    starts, ends = [], []
    for a, b in rs:
        if ends and a <= ends[-1] + 1:
            ends[-1] = max(ends[-1], b)
        else:
            starts.append(a)
            ends.append(b)
    return starts, ends


class IPInfo:
    def __init__(self):
        self.asn_db = DATA_DIR / "asn.db"
        self.con = None
        self.vpn = self.dc = ([], [])
        self.cache = {}
        self.next_check = 0
        self.lock = threading.Lock()   # shared by every instance's collector and the page

    def _download(self, url, dest):
        tmp = dest.with_suffix(dest.suffix + ".part")
        req = urllib.request.Request(url, headers={"User-Agent": "qbt-stats"})
        with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
            while chunk := r.read(1 << 16):
                f.write(chunk)
        return tmp

    def _build_asn(self):
        gz = self._download(ASN_URL, DATA_DIR / "ip2asn.tsv.gz")
        new = DATA_DIR / "asn.db.new"
        new.unlink(missing_ok=True)
        c = sqlite3.connect(new)
        c.execute("CREATE TABLE ranges(start BLOB PRIMARY KEY, end BLOB, asn INTEGER) WITHOUT ROWID")
        c.execute("CREATE TABLE names(asn INTEGER PRIMARY KEY, name TEXT, cc TEXT)")
        names, rows = {}, []
        with gzip.open(gz, "rt", encoding="utf-8", errors="replace") as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) < 5 or p[2] == "0":
                    continue
                try:
                    rows.append((_key16(p[0]), _key16(p[1]), int(p[2])))
                except ValueError:
                    continue
                names[int(p[2])] = (p[4], p[3].lower() if len(p[3]) == 2 else "??")
                if len(rows) >= 50000:
                    c.executemany("INSERT OR REPLACE INTO ranges VALUES(?,?,?)", rows)
                    rows = []
        c.executemany("INSERT OR REPLACE INTO ranges VALUES(?,?,?)", rows)
        c.executemany("INSERT INTO names VALUES(?,?,?)", [(a, n, cc) for a, (n, cc) in names.items()])
        c.commit()
        c.close()
        gz.unlink()
        with self.lock:   # not while another collector looks something up
            if self.con:
                self.con.close()
                self.con = None
            os.replace(new, self.asn_db)

    def _asn_outdated(self):
        if not self.asn_db.exists() or time.time() - self.asn_db.stat().st_mtime > REFRESH_EVERY:
            return True
        c = sqlite3.connect(self.asn_db)
        cols = {r[1] for r in c.execute("PRAGMA table_info(names)")}
        c.close()
        return "cc" not in cols  # built by an older version

    def refresh(self):
        """Download missing or week-old lists. Runs inside the collector loop."""
        if time.time() < self.next_check:
            return
        self.next_check = time.time() + 6 * 3600
        stale = lambda p: not p.exists() or time.time() - p.stat().st_mtime > REFRESH_EVERY
        try:
            if self._asn_outdated():
                log("downloading ISP database from iptoasn.com ...")
                self._build_asn()
                log("ISP database ready")
            for url, name in ((VPN_URL, "vpn-ipv4.txt"), (DC_URL, "datacenter-ipv4.txt")):
                dest = DATA_DIR / name
                if stale(dest):
                    os.replace(self._download(url, dest), dest)
        except Exception as e:
            log("could not update ISP/VPN lists:", e)
        try:
            v, d = DATA_DIR / "vpn-ipv4.txt", DATA_DIR / "datacenter-ipv4.txt"
            self.vpn = _ranges(v) if v.exists() else ([], [])
            self.dc = _ranges(d) if d.exists() else ([], [])
        except Exception as e:
            log("could not read VPN lists:", e)
        self.cache.clear()

    @staticmethod
    def _in(ranges, n):
        starts, ends = ranges
        i = bisect.bisect_right(starts, n) - 1
        return i >= 0 and n <= ends[i]

    def lookup(self, ip):
        """-> (asn key, ISP name, kind, country code of the network)"""
        known = self.cache.get(ip)
        if known:
            return known
        asn, name, cc = "?", "Unknown", "??"
        try:
            with self.lock:
                if self.con is None and self.asn_db.exists():
                    self.con = sqlite3.connect(self.asn_db, check_same_thread=False)
                if self.con:
                    k = _key16(ip)
                    r = self.con.execute("SELECT end, asn FROM ranges WHERE start <= ? ORDER BY start DESC LIMIT 1",
                                         (k,)).fetchone()
                    if r and k <= r[0]:
                        asn = str(r[1])
                        raw, cc = self.con.execute("SELECT name, cc FROM names WHERE asn = ?", (r[1],)).fetchone()
                        name = raw.split(" - ", 1)[1] if " - " in raw else raw
        except (ValueError, sqlite3.Error, TypeError):
            pass
        try:
            a = ipaddress.ip_address(ip.split("%")[0])
        except ValueError:
            a = None
        n = int(a) if a and a.version == 4 else None
        if n is not None and self._in(self.vpn, n):
            kind = "vpn"
        elif n is not None and self._in(self.dc, n):
            kind = "dc"
        elif VPN_WORDS.search(name):
            kind = "vpn"
        elif DC_WORDS.search(name):
            kind = "dc"
        else:
            kind = "home" if asn != "?" else "?"
        if len(self.cache) > 50000:
            self.cache.clear()
        found = self.cache[ip] = (asn, name, kind, cc or "??")
        return found
