"""Recording: the light speed and peer checks (Sampler) and the 30-second collection (Collector)."""

import shutil
import threading
import time
import urllib.request

from .config import (ALERTS, BACKOFF, DATA_DIR, DISK_EVERY, DISK_PATH, INST_STATE, INTERVAL, log, notify,
    PEERS_EVERY, RAW_KEEP, RUNNING, SPEED_EVERY, SPEED_MIN_DAYS, TRACKER_EVERY, UPDATE_CHECK)
from . import blocking, database, datacap, instances, iplists, library, peerinfo, qbittorrent, queries, updates, view

class Sampler:
    """Light checks between the 30-second collections: the speed every 1.5 s (a 300-byte request) and the number of
    connected peers every 10 s (qBittorrent then sends only what changed). Each value is weighted by the seconds it
    stands for, so averages stay right. The collector writes the results to the database every 30 seconds."""

    def __init__(self, inst=None, stop=None):
        self.inst = inst or instances.instance(1)
        self.qbt = qbittorrent.QBT(self.inst["conn"])   # the collector uses the same client: one session, one login
        self.stop = stop or threading.Event()
        self.lock = threading.Lock()
        self.speed, self.peers = {}, {}   # hour -> running totals
        self.minutes = {}                 # minute -> running totals (not yet written to the database)
        self.recent = []                  # (time, up, down) of the last hour; kept after they're written, so a
        self.written = 0                  # reader never misses those still being saved; `written`: the newest saved
        self.last = None                  # the newest (time, up, down, upload limit), for /metrics
        self.connected = 0                # connected peers at the last check
        self.rid, self.tor = 0, {}        # sync/maindata state: hash -> [connected seeds, connected leechers]
        self.next_peers = 0
        self.fails = 0                    # checks failed in a row: wait longer between them (BACKOFF)

    @staticmethod
    def peak(a, key, v, now):
        if v > a[key]:
            a[key], a[key + "_at"] = v, now

    def sample_speed(self, now):
        info = self.qbt.get("transfer/info")
        up, dl, lim = info.get("up_info_speed", 0), info.get("dl_info_speed", 0), info.get("up_rate_limit", 0)
        w = SPEED_EVERY
        with self.lock:
            a = self.speed.setdefault(now - now % 3600, {"secs": 0, "up_sum": 0, "dl_sum": 0, "limited": 0, "at_limit": 0,
                                                         "up_max": -1, "dl_max": -1, "tot_max": -1, "up_limit": 0})
            a["secs"] += w
            a["up_sum"] += up * w
            a["dl_sum"] += dl * w
            a["limited"] += w if lim else 0
            a["at_limit"] += w if lim and up >= 0.9 * lim else 0
            a["up_limit"] = lim
            self.peak(a, "up_max", up, now)
            self.peak(a, "dl_max", dl, now)
            self.peak(a, "tot_max", up + dl, now)
            m = self.minutes.setdefault(now - now % 60, [0, 0, 0, 0, 0])
            m[0] += w
            m[1] += up * w
            m[2] += dl * w
            m[3] = max(m[3], up)
            m[4] = max(m[4], dl)
            self.recent.append((now, up, dl))
            self.last = (now, up, dl, lim)
            del self.recent[:-int(RAW_KEEP / SPEED_EVERY)]   # the database is out of reach: don't grow forever

    def pending_minutes(self):
        with self.lock:
            return {k: list(v) for k, v in self.minutes.items()}

    def sample_peers(self, now):
        d = self.qbt.get("sync/maindata", rid=self.rid)
        self.rid = d.get("rid", 0)
        if d.get("full_update"):
            self.tor = {}
        for h, t in (d.get("torrents") or {}).items():
            cur = self.tor.setdefault(h, [0, 0])
            cur[0] = t.get("num_seeds", cur[0])
            cur[1] = t.get("num_leechs", cur[1])
        for h in d.get("torrents_removed") or []:
            self.tor.pop(h, None)
        n = sum(max(0, a) + max(0, b) for a, b in self.tor.values())
        self.connected = n
        with self.lock:
            a = self.peers.setdefault(now - now % 3600, {"secs": 0, "sum": 0, "peers_max": -1})
            a["secs"] += PEERS_EVERY
            a["sum"] += n * PEERS_EVERY
            self.peak(a, "peers_max", n, now)

    def flush(self, con):
        with self.lock:
            speed, self.speed = self.speed, {}
            peers, self.peers = self.peers, {}
            minutes, self.minutes = self.minutes, {}
            raw = [x for x in self.recent if x[0] > self.written - 60]   # again the last minute: harmless, and
            self.written = raw[-1][0] if raw else self.written            # covers a save that didn't go through
        con.executemany("INSERT OR REPLACE INTO speed_raw VALUES(?,?,?)", raw)
        con.execute("DELETE FROM speed_raw WHERE t < ?", (int(time.time()) - RAW_KEEP,))
        con.executemany(
            "INSERT INTO speed_min VALUES(?,?,?,?,?,?) ON CONFLICT(minute) DO UPDATE SET secs=secs+excluded.secs, "
            "up_sum=up_sum+excluded.up_sum, dl_sum=dl_sum+excluded.dl_sum, up_max=MAX(up_max, excluded.up_max), "
            "dl_max=MAX(dl_max, excluded.dl_max)", [(k, *v) for k, v in minutes.items()])
        con.execute("DELETE FROM speed_min WHERE minute < ?", (int(time.time()) - SPEED_MIN_DAYS * 86400,))
        for hour, a in speed.items():
            con.execute(
                "INSERT INTO speed_hour(hour, samples, up_sum, up_max, dl_sum, dl_max, limited, at_limit, up_limit, "
                "tot_max, up_max_at, dl_max_at, tot_max_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(hour) DO UPDATE "
                "SET samples=samples+excluded.samples, up_sum=up_sum+excluded.up_sum, dl_sum=dl_sum+excluded.dl_sum, "
                "up_max_at=CASE WHEN excluded.up_max > up_max THEN excluded.up_max_at ELSE up_max_at END, "
                "up_max=MAX(up_max, excluded.up_max), "
                "dl_max_at=CASE WHEN excluded.dl_max > dl_max THEN excluded.dl_max_at ELSE dl_max_at END, "
                "dl_max=MAX(dl_max, excluded.dl_max), "
                "tot_max_at=CASE WHEN excluded.tot_max > COALESCE(tot_max, 0) THEN excluded.tot_max_at ELSE tot_max_at END, "
                "tot_max=MAX(COALESCE(tot_max, 0), excluded.tot_max), "
                "limited=limited+excluded.limited, at_limit=at_limit+excluded.at_limit, up_limit=excluded.up_limit",
                (hour, a["secs"], a["up_sum"], a["up_max"], a["dl_sum"], a["dl_max"], a["limited"], a["at_limit"],
                 a["up_limit"], a["tot_max"], a.get("up_max_at"), a.get("dl_max_at"), a.get("tot_max_at")))
        for hour, a in peers.items():
            con.execute(
                "INSERT INTO peers_hour VALUES(?,?,?,?,?) ON CONFLICT(hour) DO UPDATE SET samples=samples+excluded.samples, "
                "peers_sum=peers_sum+excluded.peers_sum, "
                "peers_max_at=CASE WHEN excluded.peers_max > peers_max THEN excluded.peers_max_at ELSE peers_max_at END, "
                "peers_max=MAX(peers_max, excluded.peers_max)",
                (hour, a["secs"], a["sum"], a["peers_max"], a.get("peers_max_at")))

    def run(self):
        while not self.stop.is_set():
            if updates.PAUSED.is_set():   # an update hands over to the new version, which records from then on
                time.sleep(1)
                continue
            t0 = int(time.time() * 1000) / 1000
            try:
                self.sample_speed(int(t0))
                if t0 >= self.next_peers:
                    self.next_peers = t0 + PEERS_EVERY
                    self.sample_peers(int(t0))
                self.fails = 0
            except Exception:    # qBittorrent not running: the 30-second collection logs and records that
                self.rid = 0
                self.fails += 1  # ask less and less often while it stays away; back to normal once it answers
                self.stop.wait(BACKOFF[min(self.fails, len(BACKOFF)) - 1])
            self.stop.wait(max(0.05, SPEED_EVERY - (time.time() - t0)))


class Collector:
    """Records one qBittorrent instance into its own database file (instance 1: stats.db) every 30 seconds.
    Instance 1's collector also runs the shared jobs: the weekly summary, the update check, the data cap and ratio
    goals, and the IP filter."""

    def __init__(self, sampler=None, inst=None, ipinfo=None, stop=None):
        self.sampler = sampler
        self.inst = inst or instances.instance(1)
        self.iid = self.inst["id"]
        self.path = DATA_DIR / self.inst["db"]
        self.qbt = sampler.qbt if sampler else qbittorrent.QBT(self.inst["conn"])
        self.stop = stop or threading.Event()
        self.ipinfo = ipinfo or iplists.IPInfo()
        self.prev = {}        # hash -> (uploaded, downloaded, seeding_time, wasted)
        self.peers = {}       # hash -> {peer_key: (uploaded, downloaded)}
        self.last_tick = None
        self.session_up = None
        self.blk_id = -1
        self.next_trackers = 0
        self.next_disk = 0
        self.lock = threading.Lock()   # held while collecting; each instance has its own, so a slow one delays no other
        self.save_path = None
        self.torrent_hosts = {}  # hash -> tracker host (for the tracker poll)
        self.problem = None      # (kind, since): "down" = qBittorrent unreachable, "firewalled"
        self.alerted = None      # the problem we already sent a notification about
        self.state = INST_STATE.setdefault(self.iid, {"error": None})
        con = self.db()
        database.migrate(con)
        now = str(int(time.time()))
        for k in ("since", "uptime_since", "v3_since", "detail_since"):
            con.execute("INSERT OR IGNORE INTO meta VALUES(?, ?)", (k, now))
        self.listed_at = int(database.meta_get(con, "last_ok", 0))   # when all torrents were last seen; 0: never
        for r in con.execute("SELECT hash, uploaded, downloaded, seeding_time, total_wasted FROM torrents"):
            self.prev[r["hash"]] = (r["uploaded"], r["downloaded"], r["seeding_time"], r["total_wasted"])
        con.commit()
        con.close()

    def db(self):
        return database.db(self.path)

    def title(self, text):
        """Notifications name the instance once there are several."""
        return f"{self.inst['name']}: {text}" if len(RUNNING) > 1 or self.iid > 1 else text

    # -- uptime ------------------------------------------------------------
    def credit_uptime(self, now, state):
        """Add the time since the last check to `state`. Long gaps mean the computer slept: not counted."""
        last, self.last_tick = self.last_tick, now
        if last is None:
            return
        secs = now - last
        if secs > INTERVAL * 3:
            secs = INTERVAL
        hour = now - now % 3600
        con = self.db()
        with con:
            con.execute(f"INSERT INTO uptime_hour(hour, {state}) VALUES(?, ?) "
                        f"ON CONFLICT(hour) DO UPDATE SET {state} = {state} + excluded.{state}", (hour, secs))
        con.close()

    # -- blocked connections (IP filter) ------------------------------------
    def collect_blocked(self, con):
        events = self.qbt.get("log/peers", last_known_id=self.blk_id)
        if not events:
            return
        last_ts = int(database.meta_get(con, "blocked_ts", 0))
        rows, ips = {}, set()
        for e in events:
            self.blk_id = max(self.blk_id, e.get("id", -1))
            ts = int(e.get("timestamp", 0))
            if ts > 1e11:   # some versions log milliseconds
                ts //= 1000
            if not e.get("blocked") or ts <= last_ts:
                continue
            cc = self.ipinfo.lookup(e.get("ip", ""))[3]
            k = (ts - ts % 3600, cc)
            rows[k] = rows.get(k, 0) + 1
            ips.add((ts - ts % 86400, e.get("ip", "")))
        new_ts = max([last_ts] + [int(e.get("timestamp", 0)) // (1000 if e.get("timestamp", 0) > 1e11 else 1)
                                  for e in events])
        con.executemany("INSERT INTO blocked_hour VALUES(?,?,?) ON CONFLICT(hour,cc) DO UPDATE SET n=n+excluded.n",
                        [(h, cc, n) for (h, cc), n in rows.items()])
        con.executemany("INSERT OR IGNORE INTO blocked_ip_day VALUES(?,?)", list(ips))
        database.meta_set(con, "blocked_ts", new_ts)

    # -- trackers ------------------------------------------------------------
    TRACKER_FAILING = {4, 5, 6}   # not working; since qBittorrent 5.2 also: the tracker's own error, unreachable

    def collect_trackers(self, torrents, now):
        hour = now - now % 3600
        counts, latest = {}, {}
        for t in torrents:
            try:
                trs = self.qbt.get("torrents/trackers", hash=t["hash"])
            except Exception:
                continue
            for tr in trs:
                url = tr.get("url", "")
                if url.startswith("**"):
                    continue  # DHT / PeX / LSD pseudo-entries
                host = peerinfo.tracker_host(url)
                st = tr.get("status")
                c = counts.setdefault(host, [0, 0, 0])
                l = latest.setdefault(host, {"torrents": set(), "working": 0, "failing": 0, "msg": "", "seeds": 0,
                                             "leeches": 0})
                l["torrents"].add(t["hash"])
                if st == 2:
                    c[0] += 1
                    l["working"] += 1
                    l["seeds"] += max(0, tr.get("num_seeds", 0))
                    l["leeches"] += max(0, tr.get("num_leeches", 0))
                elif st in self.TRACKER_FAILING:
                    c[1] += 1
                    l["failing"] += 1
                    if tr.get("msg"):
                        l["msg"] = tr["msg"]
                else:
                    c[2] += 1
        con = self.db()
        with con:
            con.executemany(
                "INSERT INTO tracker_hour VALUES(?,?,?,?,?) ON CONFLICT(hour,host) DO UPDATE SET "
                "working=working+excluded.working, failing=failing+excluded.failing, other=other+excluded.other",
                [(hour, h, *c) for h, c in counts.items()])
            con.execute("DELETE FROM tracker_now")
            con.executemany("INSERT INTO tracker_now VALUES(?,?,?,?,?,?,?,?)",
                            [(h, len(l["torrents"]), l["working"], l["failing"], l["msg"], l["seeds"], l["leeches"], now)
                             for h, l in latest.items()])
        con.close()

    # -- disk ------------------------------------------------------------------
    def collect_disk(self, now):
        if not self.save_path:
            self.save_path = (DISK_PATH if self.iid == 1 else "") or self.qbt.get("app/preferences").get("save_path")
        if not (self.iid == 1 and DISK_PATH) and not qbittorrent.qbt_is_local(self.qbt.url):
            # a seedbox, or qBittorrent in another container: its disk isn't here; qBittorrent says how much is free
            free = (self.qbt.get("sync/maindata", rid=0).get("server_state") or {}).get("free_space_on_disk")
            if free is None:
                return
            con = self.db()
            with con:
                con.execute("INSERT OR REPLACE INTO disk_hour VALUES(?,?,?,?)", (now - now % 3600, free, 0, self.save_path))
            con.close()
            return
        try:
            du = shutil.disk_usage(self.save_path)
        except OSError:
            self.save_path = None
            return
        free, total = du.free, du.total
        con = self.db()
        with con:
            con.execute("INSERT OR REPLACE INTO disk_hour VALUES(?,?,?,?)", (now - now % 3600, free, total,
                                                                             self.save_path))
            # low-disk warning, at most once a day
            days = queries.disk_forecast(con)
            low = total and free / total < 0.05
            if (low or (days is not None and days < 14)) and now - int(database.meta_get(con, "disk_warned", 0)) > 86400:
                database.meta_set(con, "disk_warned", now)
                why = f"only {queries.fmt_bytes(free)} free" + (f", full in about {days:.0f} days" if days else "")
                notify(self.title("qBittorrent: disk almost full"), f"{self.save_path}: {why}")
        con.close()

    # -- alerts ----------------------------------------------------------------
    ALERT_AFTER = {"down": 15 * 60, "offline": 15 * 60, "firewalled": 60 * 60}
    ALERT_TEXT = {
        "down": ("qBittorrent isn't reachable", "For {m} minutes now. Is qBittorrent running, with its Web UI on?"),
        "offline": ("qBittorrent has no connection", "For {m} minutes now: no peers can reach you, nothing uploads."),
        "firewalled": ("qBittorrent is firewalled", "For over an hour: other peers can't connect to you, so you "
                       "upload much less. Check port forwarding or your VPN's port."),
    }

    def watch_problem(self, kind):
        """Notify once when a problem lasts (see ALERT_AFTER), and once when it's over."""
        now = time.time()
        if kind is None:
            if self.alerted and ALERTS:
                notify(self.title("qBittorrent is fine again"), "The problem from earlier is gone.")
            self.problem = self.alerted = None
            return
        if not self.problem or self.problem[0] != kind:
            self.problem = (kind, now)
        since = now - self.problem[1]
        if self.alerted != kind and since >= self.ALERT_AFTER[kind]:
            self.alerted = kind
            if ALERTS:
                title, text = self.ALERT_TEXT[kind]
                notify(self.title(title), text.format(m=round(since / 60)))

    # -- main tick -------------------------------------------------------------
    NEW_SLACK = 300   # a seedbox's clock may be behind this computer's by this many seconds

    def is_new(self, t):
        """Was this torrent added since the last check? Then everything it moved so far happened since, too: a fast
        download can be finished before it's seen for the first time. Never at the very first check, when every
        torrent is one qbt-stats hasn't seen, nor for one that was added earlier: its totals are from before."""
        return (self.listed_at > 0 and t["hash"] not in self.prev
                and t.get("added_on", 0) >= self.listed_at - self.NEW_SLACK)

    def tick(self):
        now = int(time.time())
        hour, day = now - now % 3600, now - now % 86400
        try:
            info = self.qbt.get("transfer/info")
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            self.credit_uptime(now, "stopped")
            raise
        status = info.get("connection_status", "connected")
        self.credit_uptime(now, status if status in ("connected", "firewalled", "disconnected") else "connected")
        self.watch_problem("firewalled" if status == "firewalled" else "offline" if status == "disconnected" else None)
        # qBittorrent restarted? its log ids start again from 0
        if self.session_up is not None and info.get("up_info_data", 0) < self.session_up:
            self.blk_id = -1
        self.session_up = info.get("up_info_data", 0)

        torrents = self.qbt.get("torrents/info")

        t_rows, s_rows, dims, labels, td, cd = [], [], {}, {}, {}, {}
        fast = {}   # (dim, key) -> [fastest upload to one peer, fastest download from one peer]

        def add(dim, key, up=0, down=0, conns=0):
            a = dims.setdefault((dim, key), [0, 0, 0])
            a[0] += up
            a[1] += down
            a[2] += conns

        def add_detail(h, keys, up=0, down=0, conns=0):
            """Per-torrent and per-country breakdowns of one peer's share."""
            cc = keys[0][1]
            for dim, key in keys:
                if dim in database.TD_DIMS and (up or down):
                    a = td.setdefault((h, dim, key), [0, 0])
                    a[0] += up
                    a[1] += down
                if dim in database.CD_DIMS:
                    a = cd.setdefault((cc, dim, key), [0, 0, 0])
                    a[0] += up
                    a[1] += down
                    a[2] += conns

        live = set()
        for t in torrents:
            h = t["hash"]
            live.add(h)
            cur = (t["uploaded"], t["downloaded"], t["seeding_time"], t.get("total_wasted", 0))
            new_torrent = self.is_new(t)
            p = (0, 0, 0, 0) if new_torrent else self.prev.get(h)
            du = dd = ds = dw = 0
            if p:
                du, dd, ds, dw = (max(0, c - o) if o is not None else 0 for c, o in zip(cur, p))
            self.prev[h] = cur
            if du or dd or dw:
                t_rows.append((hour, h, du, dd, dw))
            if du or dd:
                host = peerinfo.tracker_host(t.get("tracker"))
                add("tracker", host, du, dd)
                labels[("tracker", host)] = (host, None)
            if ds:
                s_rows.append((day, h, ds))

            if not (t["upspeed"] or t["dlspeed"] or du or dd):
                self.peers.pop(h, None)
                continue
            try:
                peers = self.qbt.get("sync/torrentPeers", hash=h).get("peers", {})
            except Exception:
                continue
            first = h not in self.peers
            old = self.peers.get(h, {})
            new, plist = {}, []
            for key, pr in peers.items():
                cu, cdn = pr.get("uploaded", 0), pr.get("downloaded", 0)
                ip = pr.get("ip") or key.rsplit(":", 1)[0].strip("[]")
                cc = (pr.get("country_code") or "??").lower()
                asn, isp, kind, net_cc = self.ipinfo.lookup(ip)
                if cc == "??" and net_cc not in ("??", "", None, "None"):
                    cc = net_cc.lower()   # qBittorrent didn't know: use the country the IP's network is registered in
                    labels[("country", cc)] = (peerinfo.COUNTRY_NAMES.get(cc, cc.upper()), None)
                src = peerinfo.peer_source(pr.get("flags"))
                client, cflag = peerinfo.peer_client(pr.get("client"), pr.get("peer_id_client"))
                keys = (("country", cc), ("isp", asn), ("kind", kind), ("source", src), ("client", client))
                if pr.get("country") or ("country", cc) not in labels:
                    labels[("country", cc)] = (pr.get("country") or peerinfo.COUNTRY_NAMES.get(cc, "Unknown"), None)
                labels[("isp", asn)] = (isp, kind)
                labels[("kind", kind)] = (iplists.KIND_NAMES[kind], None)
                labels[("source", src)] = (peerinfo.SOURCE_NAMES[src], None)
                labels[("client", client)] = (client, cflag)
                known = not first and key in old
                if not first and not known:
                    for k in keys:
                        add(*k, conns=1)  # a newly seen connection
                    add_detail(h, keys, conns=1)
                # with a new torrent, all its peers have moved so far counts
                was = old[key] if known else (0, 0) if new_torrent else (cu, cdn)
                mu, md = max(0, cu - was[0]), max(0, cdn - was[1])
                plist.append((keys, mu, md, pr.get("up_speed", 0), pr.get("dl_speed", 0)))
                for dim, k in keys[:2]:   # country, isp
                    if k not in ("??", "?") and (pr.get("up_speed") or pr.get("dl_speed")):
                        f = fast.setdefault((dim, k), [0, 0])
                        f[0], f[1] = max(f[0], pr.get("up_speed") or 0), max(f[1], pr.get("dl_speed") or 0)
                new[key] = (cu, cdn, keys, pr.get("up_speed", 0), pr.get("dl_speed", 0))
            # peers seen at the last check that are gone now: they may have taken data before leaving
            gone = [v for k, v in old.items() if k not in new]
            self.peers[h] = new
            # The torrent's own counters are the truth. Peers still connected get what their own counters moved;
            # what's left went to peers that disconnected since the last check (split by their last speed).
            # Without either, current speeds decide; only if nothing at all fits is it "unknown".
            for idx, total in ((0, du), (1, dd)):
                if not total:
                    continue
                moved = [p[1 + idx] for p in plist]
                msum = sum(moved)
                if gone and msum < total:
                    gw = [g[3 + idx] for g in gone]
                    gw = gw if sum(gw) else [1] * len(gone)
                    rest, gsum = total - msum, sum(gw)
                    for g, w in zip(gone, gw):
                        if w:
                            share = round(rest * w / gsum)
                            for k in g[2]:
                                add(*k, **{("up", "down")[idx]: share})
                            add_detail(h, g[2], **{("up", "down")[idx]: share})
                    total = msum
                    if not total:
                        continue
                weights = moved if msum else [p[3 + idx] for p in plist]
                wsum = sum(weights)
                if not wsum:
                    unknown = (("country", "??"), ("isp", "?"), ("kind", "?"), ("source", "?"), ("client", "Unknown"))
                    for k in unknown:
                        add(*k, **{("up", "down")[idx]: total})
                        labels[k] = ("Unknown", None)
                    add_detail(h, unknown, **{("up", "down")[idx]: total})
                    continue
                for p, w in zip(plist, weights):
                    if w:
                        share = round(total * w / wsum)
                        for k in p[0]:
                            add(*k, **{("up", "down")[idx]: share})
                        add_detail(h, p[0], **{("up", "down")[idx]: share})
        for h in list(self.peers):
            if h not in live:
                del self.peers[h]

        con = self.db()
        with con:
            con.executemany(
                "INSERT INTO torrent_hour(hour, hash, up, down, wasted) VALUES(?,?,?,?,?) ON CONFLICT(hour,hash) "
                "DO UPDATE SET up=up+excluded.up, down=down+excluded.down, wasted=wasted+excluded.wasted", t_rows)
            con.executemany(
                "INSERT INTO seed_day VALUES(?,?,?) ON CONFLICT(day,hash) DO UPDATE SET seed=seed+excluded.seed",
                s_rows)
            con.executemany(
                "INSERT INTO dim_hour VALUES(?,?,?,?,?,?) ON CONFLICT(hour,dim,key) DO UPDATE SET "
                "up=up+excluded.up, down=down+excluded.down, conns=conns+excluded.conns",
                [(hour, d, k, u, dn, c) for (d, k), (u, dn, c) in dims.items()])
            con.executemany(
                "INSERT INTO td_day VALUES(?,?,?,?,?,?) ON CONFLICT(day,hash,dim,key) DO UPDATE SET "
                "up=up+excluded.up, down=down+excluded.down", [(day, *k, u, d) for k, (u, d) in td.items()])
            con.executemany(
                "INSERT INTO cd_day VALUES(?,?,?,?,?,?,?) ON CONFLICT(day,cc,dim,key) DO UPDATE SET "
                "up=up+excluded.up, down=down+excluded.down, conns=conns+excluded.conns",
                [(day, *k, u, d, c) for k, (u, d, c) in cd.items()])
            con.executemany("INSERT OR REPLACE INTO labels VALUES(?,?,?,?)",
                            [(d, k, n, e) for (d, k), (n, e) in labels.items()])
            # SET reads the old values, so each *_at moves only when its speed beats the day's best so far
            con.executemany(
                "INSERT INTO fast_day VALUES(?,?,?,?,?,?,?) ON CONFLICT(day,dim,key) DO UPDATE SET "
                "up_at = CASE WHEN excluded.up_max > up_max THEN excluded.up_at ELSE up_at END, "
                "up_max = MAX(up_max, excluded.up_max), "
                "dl_at = CASE WHEN excluded.dl_max > dl_max THEN excluded.dl_at ELSE dl_at END, "
                "dl_max = MAX(dl_max, excluded.dl_max)",
                [(day, d, k, u, now if u else None, dl, now if dl else None) for (d, k), (u, dl) in fast.items()])
            if self.sampler:
                self.sampler.flush(con)
            con.executemany(
                "INSERT OR REPLACE INTO torrents(hash, name, size, added_on, uploaded, downloaded, seeding_time, "
                "ratio, state, last_seen, category, tags, last_activity, num_complete, num_incomplete, "
                "total_wasted, tracker, private, tracker_key) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [(t["hash"], t["name"], t["size"], t["added_on"], t["uploaded"], t["downloaded"],
                  t["seeding_time"], t["ratio"], t["state"], now, t.get("category", ""), t.get("tags", ""),
                  t.get("last_activity", 0), t.get("num_complete", -1), t.get("num_incomplete", -1),
                  t.get("total_wasted", 0), peerinfo.tracker_host(t.get("tracker")) if t.get("tracker") else "",
                  int(bool(t.get("private"))), int(peerinfo.tracker_has_key(t.get("tracker"))))
                 for t in torrents])
            con.execute("DELETE FROM torrents WHERE last_seen < ?", (now - 3600,))  # removed from qBittorrent
            database.meta_set(con, "last_ok", now)
            try:
                self.collect_blocked(con)
            except Exception as e:
                log("blocked-peer log failed:", e)
        con.close()
        self.listed_at = now

        if now >= self.next_disk:
            # all instances at the same time, so a disk they share shows the same free space in each (view.py)
            self.next_disk = now - now % DISK_EVERY + DISK_EVERY
            try:
                self.collect_disk(now)
            except Exception as e:
                log("disk check failed:", e)
        if now >= self.next_trackers:
            self.next_trackers = now + TRACKER_EVERY
            try:
                self.collect_trackers(torrents, now)
            except Exception as e:
                log("tracker check failed:", e)

    def weekly_summary(self):
        lt = time.localtime()
        week = time.strftime("%G-W%V", lt)
        con = self.db()
        sent = database.meta_get(con, "weekly_sent")
        if sent is None:  # first run: start with next Monday
            database.meta_set(con, "weekly_sent", week)
            con.commit()
        con.close()
        if sent is None or sent == week or lt.tm_wday != 0 or lt.tm_hour < 9:
            return
        title, text = queries.summary_text()
        notify(title, text)
        con = self.db()
        with con:
            database.meta_set(con, "weekly_sent", week)
        con.close()

    FAIL_REPEAT = 3600   # the same collect error goes to the log again at most once an hour

    def failure_logged(self, primary, e):
        """Log a failed collect: the first one, a different error, and then the same error once an hour,
        with how often it happened. (While qBittorrent is closed it fails every interval: a line each time
        filled the log with hundreds of lines.)"""
        f, now, msg = getattr(self, "fail", None), time.time(), str(e)
        who = "" if primary else " (" + self.inst["name"] + ")"
        if f is None or f["msg"] != msg:
            log(f"collect failed{who}:", e)
            self.fail = {"msg": msg, "since": f["since"] if f else now, "count": (f["count"] if f else 0) + 1,
                         "logged": now, "quiet": 0}
            return
        f["count"] += 1
        f["quiet"] += 1
        if now - f["logged"] >= self.FAIL_REPEAT:
            log(f"collect still failing{who}, {f['quiet']} more times since "
                f"{time.strftime('%H:%M', time.localtime(f['logged']))}:", e)
            f.update(logged=now, quiet=0)

    def failure_ended(self, primary):
        f = getattr(self, "fail", None)
        if f is None:
            return
        self.fail = None
        mins = round((time.time() - f["since"]) / 60)
        log(f"collect works again{'' if primary else ' (' + self.inst['name'] + ')'} after "
            f"{f['count']} failed {'try' if f['count'] == 1 else 'tries'} in {mins} min")

    def run(self):
        primary = self.iid == 1
        while not self.stop.is_set():
            if primary:
                self.ipinfo.refresh()
                try:
                    blocking.refresh_blocks(self.qbt)
                except Exception as e:
                    log("block list not rebuilt:", e)
            if updates.PAUSED.is_set():
                time.sleep(1)
                continue
            ok = False
            try:
                with self.lock:
                    if updates.PAUSED.is_set() or self.stop.is_set():   # meanwhile: an update takes over, or removed
                        continue
                    self.tick()
                self.state.update(error=None, last_ok=int(time.time()))
                ok = True
                self.failure_ended(primary)
            except Exception as e:  # qBittorrent closed, network hiccup, ...
                self.state["error"] = str(e)
                self.failure_logged(primary, e)
                if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError, OSError)) \
                        and not isinstance(e, PermissionError):
                    self.watch_problem("down")
            try:   # each instance's own torrents get their goal as their share limit
                if ok:
                    library.goal_limits_watch(self.qbt, self.iid)
            except Exception as e:
                log("ratio goals as limits failed:", e)
            if primary:
                try:
                    self.weekly_summary()
                except Exception as e:
                    log("weekly summary failed:", e)
                if UPDATE_CHECK:
                    updates.check_release(86400)
                try:   # the data cap and ratio goals count every instance
                    con, store = view.view_db(view.resolve_view(None)), self.db()
                    datacap.cap_watch(con, store)
                    library.goals_watch(con)
                    con.close()
                    store.close()
                except Exception as e:
                    log("data cap check failed:", e)
            self.stop.wait(INTERVAL)
