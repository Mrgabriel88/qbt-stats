"""Make a data folder full of made-up statistics, for screenshots and for trying the dashboard.

    python3 scripts/demo_data.py /tmp/qbt-demo
    python3 scripts/fake_qbittorrent.py &            # optional: a pretend qBittorrent for the Live tab
    QBT_STATS_DIR=/tmp/qbt-demo QBT_STATS_PORT=8897 QBT_URL=http://127.0.0.1:18080 QBT_STATS_NOTIFY=0 \\
        python3 qbt_stats.py

Everything is invented: torrents are freely shareable files (Linux images, open movies, data dumps),
peers, traffic and IP addresses are random (addresses from the documentation ranges).
"""
import hashlib
import math
import random
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DAYS = 75
GB = 1024 ** 3
rnd = random.Random(42)

# name, size GB, category, tags, tracker, popularity, days ago added
TORRENTS = [
    ("ubuntu-24.04.3-desktop-amd64.iso", 6.0, "Linux", "iso", "torrent.ubuntu.com", 10, 70),
    ("debian-13.2.0-amd64-DVD-1.iso", 3.9, "Linux", "iso", "bttracker.debian.org", 6, 66),
    ("Fedora-Workstation-Live-43-1.6.x86_64.iso", 2.3, "Linux", "iso", "torrent.fedoraproject.org", 5, 40),
    ("archlinux-2026.12.01-x86_64.iso", 1.3, "Linux", "iso", "tracker.archlinux.org", 4, 3),
    ("linuxmint-22.2-cinnamon-64bit.iso", 2.9, "Linux", "iso", "torrents.linuxmint.com", 5, 55),
    ("Big Buck Bunny (2008) 4K 60fps", 7.1, "Movies", "blender,open-movie", "tracker.opentrackr.org", 7, 72),
    ("Sintel (2010) 1080p", 1.2, "Movies", "blender,open-movie", "tracker.opentrackr.org", 4, 72),
    ("Tears of Steel (2012) 4K", 6.3, "Movies", "blender,open-movie", "tracker.opentrackr.org", 4, 60),
    ("Cosmos Laundromat (2015) 2K", 3.4, "Movies", "blender,open-movie", "tracker.opentrackr.org", 3, 30),
    ("Elephants Dream (2006) 1080p", 0.8, "Movies", "blender,open-movie", "tracker.opentrackr.org", 2, 72),
    ("enwiki-20261101-pages-articles-multistream.xml.bz2", 24.8, "Data", "wikipedia", "academictorrents.com", 3, 25),
    ("NASA Apollo 11 restored footage", 11.6, "Data", "archive,space", "bt1.archive.org", 3, 50),
    ("Project Gutenberg DVD (2010)", 7.9, "Data", "archive,books", "bt1.archive.org", 1, 68),
    ("LibreOffice_25.8_Win_x86-64.msi", 0.4, "Software", "", "tracker.opentrackr.org", 2, 15),
    ("blender-5.0-macos-arm64.dmg", 0.5, "Software", "", "tracker.opentrackr.org", 2, 12),
]

COUNTRIES = [("us", 22), ("de", 14), ("gb", 8), ("fr", 7), ("nl", 6), ("ca", 5), ("jp", 4), ("br", 4),
             ("au", 3), ("se", 3), ("pl", 3), ("es", 3), ("it", 3), ("kr", 2), ("in", 2), ("ch", 2),
             ("fi", 1.5), ("no", 1.5), ("at", 1.2), ("mx", 1), ("ar", 1), ("za", 0.8), ("nz", 0.8),
             ("ie", 0.7), ("pt", 0.7), ("dk", 0.7), ("be", 0.7), ("cz", 0.6), ("sg", 0.6), ("tw", 0.5),
             ("??", 0.3)]

# ASN, name, kind (home / vpn / dc), countries it serves
ISPS = [
    ("7922", "Comcast Cable Communications", "home", ["us"]),
    ("701", "Verizon Business", "home", ["us"]),
    ("16509", "Amazon.com", "dc", ["us", "de", "jp", "gb"]),
    ("3320", "Deutsche Telekom AG", "home", ["de"]),
    ("3209", "Vodafone GmbH", "home", ["de"]),
    ("24940", "Hetzner Online GmbH", "dc", ["de", "fi"]),
    ("2856", "British Telecommunications PLC", "home", ["gb"]),
    ("5089", "Virgin Media Limited", "home", ["gb"]),
    ("3215", "Orange S.A.", "home", ["fr", "es", "pl"]),
    ("12322", "Free SAS", "home", ["fr"]),
    ("16276", "OVH SAS", "dc", ["fr", "ca", "pl"]),
    ("1136", "KPN B.V.", "home", ["nl"]),
    ("60068", "Datacamp Limited", "vpn", ["nl", "gb", "us", "ch", "se"]),
    ("9009", "M247 Europe SRL", "vpn", ["nl", "se", "it", "es", "ch", "at"]),
    ("812", "Rogers Communications", "home", ["ca"]),
    ("2516", "KDDI Corporation", "home", ["jp"]),
    ("28573", "Claro NXT Telecomunicacoes", "home", ["br"]),
    ("1221", "Telstra Limited", "home", ["au", "nz"]),
    ("3301", "Telia Company AB", "home", ["se", "fi", "no", "dk"]),
    ("12874", "Fastweb SpA", "home", ["it"]),
    ("4766", "Korea Telecom", "home", ["kr"]),
    ("24560", "Bharti Airtel Ltd.", "home", ["in"]),
    ("3303", "Swisscom (Schweiz) AG", "home", ["ch"]),
    ("8447", "A1 Telekom Austria AG", "home", ["at"]),
    ("8151", "Uninet S.A. de C.V.", "home", ["mx", "ar"]),
    ("5432", "Proximus NV", "home", ["be", "cz", "pt", "ie", "za", "sg", "tw"]),
]
KIND_NAMES = {"home": "Home or mobile ISP", "vpn": "Known VPN provider", "dc": "Datacenter / server", "?": "Unknown"}
SOURCES = [("incoming", 38), ("pex", 27), ("dht", 18), ("tracker", 16), ("lsd", 1)]
SOURCE_NAMES = {"tracker": "Tracker", "dht": "DHT", "pex": "PEX (from other peers)",
                "lsd": "Local network (LSD)", "incoming": "Incoming (they connected to you)"}
CLIENTS = [("qBittorrent", 46), ("Transmission", 21), ("Deluge", 9), ("libtorrent (Rasterbar)", 8),
           ("BiglyBT", 5), ("rTorrent", 4), ("µTorrent", 4), ("Unknown", 3)]


def pick(weights, n):
    """Split n into parts proportional to the weights, with some noise."""
    w = [x * rnd.uniform(0.6, 1.4) for _, x in weights]
    s = sum(w)
    return {k: int(n * x / s) for (k, _), x in zip(weights, w)}


def main(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    db = out / "stats.db"
    for f in out.glob("stats.db*"):
        f.unlink()
    import os
    os.environ["QBT_STATS_DIR"] = str(out)
    from qbtstats import database, peerinfo   # creates the tables exactly as the service does
    con = sqlite3.connect(db)
    database.migrate(con)

    now = int(time.time())
    hour_now = now - now % 3600
    start = hour_now - DAYS * 86400
    hashes = [hashlib.sha1(t[0].encode()).hexdigest() for t in TORRENTS]
    def ins(table, rows):   # rows fill the table's first columns; later columns keep their defaults
        if rows:
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")][:len(rows[0])]
            con.executemany(f"INSERT OR REPLACE INTO {table}({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                            rows)

    th, dh, sh, ph, uh, tdd, cdd, sd, bh, sm = {}, {}, [], [], [], {}, {}, {}, {}, []
    totals = {h: [0, 0, 0] for h in hashes}
    fd = {}   # (day, dim, key) -> [fastest upload to one peer, when, fastest download from one peer, when]

    def fastest(day, hour, dim, k, u, d):
        f = fd.setdefault((day, dim, k), [0, None, 0, None])
        su, sdl, t = u / 3600 * rnd.uniform(0.15, 0.5), d / 3600 * rnd.uniform(0.2, 0.6), hour + rnd.randrange(3600)
        if su > f[0]:
            f[0], f[1] = su, t
        if sdl > f[2]:
            f[2], f[3] = sdl, t

    for hour in range(start, hour_now + 3600, 3600):
        lt = time.localtime(hour)
        day = hour - hour % 86400
        age_days = (hour_now - hour) / 86400
        # the computer sleeps some nights, and was off for a weekend
        off = (lt.tm_hour in (3, 4, 5) and lt.tm_mday % 3 == 0) or (18 < age_days < 20.5)
        if off:
            continue
        daily = 0.75 + 0.35 * math.sin((lt.tm_hour - 15) / 24 * 2 * math.pi)   # busier in the evening
        weekly = 1.2 if lt.tm_wday >= 5 else 1.0
        growth = 0.55 + 0.45 * (1 - age_days / DAYS)                             # more seeds, more upload
        hour_up = hour_down = 0
        for (name, size, cat, tags, tracker, pop, added), h in zip(TORRENTS, hashes):
            a = added * 86400
            if hour < hour_now - a:
                continue
            since_add = (hour - (hour_now - a)) / 3600
            fresh = 3.0 if since_add < 48 else 1.0
            up = int(pop * 190e6 * daily * weekly * growth * fresh * rnd.uniform(0.3, 1.7))
            down = int(size * GB / 6 * rnd.uniform(0.7, 1.3)) if since_add < 6 else 0
            if rnd.random() < 0.1:
                up = 0
            th[(hour, h)] = (up, down)
            hour_up += up
            hour_down += down
            totals[h][0] += up
            totals[h][1] += down
            totals[h][2] += 3600
            sd[(day, h)] = sd.get((day, h), 0) + 3600
            # per torrent, per day: country / client / isp
            for dim, parts in (("country", pick(COUNTRIES[:14], up)), ("client", pick(CLIENTS, up))):
                for k, v in parts.items():
                    key = (day, h, dim, k)
                    tdd[key] = tdd.get(key, 0) + v
        if not hour_up and not hour_down:
            continue
        # traffic by country, and inside each country by ISP / kind / client / source
        by_cc = pick(COUNTRIES, hour_up)
        down_cc = pick(COUNTRIES, hour_down)
        for cc, up in by_cc.items():
            down = down_cc.get(cc, 0)
            conns = max(1, up // 40_000_000) if up else 0
            add = lambda dim, k, u, d, c: dh.__setitem__((hour, dim, k), tuple(
                a + b for a, b in zip(dh.get((hour, dim, k), (0, 0, 0)), (u, d, c))))
            add("country", cc, up, down, conns)
            if cc != "??":
                fastest(day, hour, "country", cc, up, down)
            isps = [x for x in ISPS if cc in x[3]] or [("?", "Unknown", "?", [])]
            for (asn, _, kind, _), part in zip(isps, pick([(i[0], 1 + (i[2] == "home")) for i in isps], up).values()):
                dpart = int(down * part / up) if up else 0
                c = max(1, part // 40_000_000)
                add("isp", asn, part, dpart, c)
                if asn != "?":
                    fastest(day, hour, "isp", asn, part, dpart)
                add("kind", kind, part, dpart, c)
                for dim, k in (("isp", asn), ("kind", kind)):
                    key = (day, cc, dim, k)
                    cdd[key] = tuple(a + b for a, b in zip(cdd.get(key, (0, 0, 0)), (part, dpart, c)))
                for (_, (name, size, cat, tags, tracker, pop, added)), h in zip(enumerate(TORRENTS), hashes):
                    if (hour, h) in th and rnd.random() < 0.25:
                        key = (day, h, "isp", asn)
                        tdd[key] = tdd.get(key, 0) + part // 6
            for dim, weights in (("client", CLIENTS), ("source", SOURCES)):
                for k, v in pick(weights, up).items():
                    add(dim, k, v, int(down * v / up) if up else 0, max(1, v // 40_000_000) if v else 0)
                    key = (day, cc, dim, k)
                    cdd[key] = tuple(a + b for a, b in zip(cdd.get(key, (0, 0, 0)), (v, 0, 1)))
        for (name, size, cat, tags, tracker, pop, added), h in zip(TORRENTS, hashes):
            if (hour, h) in th:
                k = (hour, "tracker", tracker)
                u, d, c = dh.get(k, (0, 0, 0))
                dh[k] = (u + th[(hour, h)][0], d + th[(hour, h)][1], c + 3)
        # speeds: average of the hour, peaks a few times higher, at a random minute
        avg_up, avg_dl = hour_up / 3600, hour_down / 3600
        up_max = int(avg_up * rnd.uniform(1.8, 3.2))
        dl_max = int(avg_dl * rnd.uniform(1.5, 2.5))
        tot_max = int(max(up_max, dl_max) + min(up_max, dl_max) * rnd.uniform(0.3, 0.8))
        at = hour + rnd.randrange(60) * 60
        sh.append((hour, 3600, int(hour_up), up_max, int(hour_down), dl_max, 0, 0, 0,
                   tot_max, at, hour + rnd.randrange(60) * 60 if hour_down else None, at))
        if age_days <= 35:   # per-minute speed for the zoomable speed chart: wobbling around the hour's average
            for m in range(60):
                f = max(0.0, 1 + 0.45 * math.sin(m / 7 + hour / 3600) + rnd.uniform(-0.35, 0.35))
                u, dn = avg_up * f, avg_dl * f
                sm.append((hour + m * 60, 60, u * 60, dn * 60, int(u * rnd.uniform(1.1, 1.6)), int(dn * 1.2)))
        peers = int(40 + 90 * daily * growth * weekly * rnd.uniform(0.8, 1.2))
        ph.append((hour, 360, peers * 360, int(peers * rnd.uniform(1.2, 1.5)), hour + rnd.randrange(60) * 60))
        uh.append((hour, 3600, 0, 0, 0) if rnd.random() > 0.03 else (hour, 3000, 600, 0, 0))
        if rnd.random() < 0.15:
            cc = rnd.choice(["cn", "ru", "ir", "kp", "il", "vn"])
            bh[(hour, cc)] = bh.get((hour, cc), 0) + rnd.randint(1, 30)

    ins("torrent_hour", [(hr, h, u, d) for (hr, h), (u, d) in th.items()])
    ins("dim_hour", [(hr, dim, k, u, d, c) for (hr, dim, k), (u, d, c) in dh.items()])
    ins("speed_hour", sh)
    ins("speed_min", sm)
    ins("peers_hour", ph)
    ins("uptime_hour", uh)
    ins("seed_day", [(d, h, min(86400, s)) for (d, h), s in sd.items()])
    ins("td_day", [(d, h, dim, k, v, 0) for (d, h, dim, k), v in tdd.items()])
    ins("cd_day", [(d, cc, dim, k, u, dn, c) for (d, cc, dim, k), (u, dn, c) in cdd.items()])
    ins("fast_day", [(d, dim, k, u, ua, dl, da) for (d, dim, k), (u, ua, dl, da) in fd.items()])
    ins("blocked_hour", [(hr, cc, n) for (hr, cc), n in bh.items()])
    ins("blocked_ip_day", [(hour_now - hour_now % 86400 - d * 86400, f"203.0.113.{rnd.randint(1, 254)}")
                           for d in range(14) for _ in range(rnd.randint(3, 12))])

    # disk: 4 TB, slowly filling up
    total = 4 * 1000 ** 4
    ins("disk_hour", [(hr, int(total * (0.42 - 0.0012 * (hr - start) / 86400) + rnd.randint(0, GB)), total,
                       "/srv/torrents") for hr in range(start, hour_now + 3600, 3600 * 6)])

    trackers = sorted({t[4] for t in TORRENTS})
    ins("tracker_hour", [(hr, t, 4, 1 if t == "bttracker.debian.org" and rnd.random() < 0.2 else 0, 0)
                         for hr in range(start, hour_now + 3600, 3600) for t in trackers])
    ins("tracker_now", [(t, sum(1 for x in TORRENTS if x[4] == t), sum(1 for x in TORRENTS if x[4] == t), 0, "",
                         rnd.randint(40, 4000), rnd.randint(2, 300), now) for t in trackers])

    cols = [r[1] for r in con.execute("PRAGMA table_info(torrents)")]
    rows = []
    for (name, size, cat, tags, tracker, pop, added), h in zip(TORRENTS, hashes):
        up, down, secs = totals[h]
        down = down or int(size * GB)
        v = {"hash": h, "name": name, "size": int(size * GB), "added_on": now - added * 86400, "uploaded": up,
             "downloaded": down, "seeding_time": secs, "ratio": round(up / down, 3),
             "state": "uploading" if pop > 3 else "stalledUP", "last_seen": now, "category": cat, "tags": tags,
             "last_activity": now - rnd.randint(0, 3600), "num_complete": pop * rnd.randint(30, 90),
             "num_incomplete": pop * rnd.randint(2, 9), "total_wasted": rnd.randint(0, 40) * 1024 ** 2,
             "tracker": tracker}
        rows.append(tuple(v.get(c) for c in cols))
    ins("torrents", rows)

    names = peerinfo.COUNTRY_NAMES
    labels = [("country", cc, names.get(cc, "Unknown"), None) for cc, _ in COUNTRIES]
    labels += [("isp", a, n, k) for a, n, k, _ in ISPS] + [("kind", k, n, None) for k, n in KIND_NAMES.items()]
    labels += [("source", k, SOURCE_NAMES[k], None) for k, _ in SOURCES] + [("client", k, k, None) for k, _ in CLIENTS]
    labels += [("tracker", t, t, None) for t in trackers]
    ins("labels", labels)
    for k, v in {"since": start, "uptime_since": start, "detail_since": start, "fame_since": start, "fast_since": start, "v3_since": start,
                 "samples_are_seconds": 1, "last_ok": now, "blocked_ts": now, "weekly_sent": time.strftime("%G-W%V")}.items():
        database.meta_set(con, k, v)
    con.commit()
    con.close()
    print(f"demo data for {len(TORRENTS)} torrents over {DAYS} days in {db}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo-data")
