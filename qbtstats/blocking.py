"""Blocking countries, providers and addresses through qBittorrent's IP filter."""

import ipaddress
import json
import os
import re
import sqlite3
import threading
import time
import urllib.request
from pathlib import Path

from .config import DATA_DIR, log, QBT_URL
from . import database, iplists, peerinfo

# Countries and providers (ASNs) become an IP filter file that qBittorrent loads: their address ranges from the
# ISP database, plus the ranges of any blocklist file qBittorrent already used (kept and merged, never lost).
# Single IP addresses go into qBittorrent's own list of banned IPs, next to any already there.
BLOCKS_FILE = DATA_DIR / "blocks.json"
FILTER_NAMES = ("ipfilter-a.dat", "ipfilter-b.dat")   # alternated, so qBittorrent sees a new path and reloads
BLOCK_LOCK = threading.Lock()


def _ip_text(packed):
    a = ipaddress.IPv6Address(packed)
    return str(a.ipv4_mapped) if a.ipv4_mapped else str(a)


def read_blocks():
    try:
        b = json.loads(BLOCKS_FILE.read_text())
    except (OSError, ValueError):
        b = {}
    b.setdefault("countries", [])
    b.setdefault("asns", [])
    return b


def write_blocks(b):
    tmp = BLOCKS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(b, indent=2))
    os.replace(tmp, BLOCKS_FILE)


def filter_file_ok():
    """qBittorrent has to be able to read the file qbt-stats writes: same computer, not inside Docker."""
    host = (urllib.parse.urlparse(QBT_URL).hostname or "").lower()
    if Path("/.dockerenv").exists():
        return False, "qbt-stats runs in Docker, so qBittorrent can't read the filter file it would write."
    if host not in ("localhost", "127.0.0.1", "::1"):
        return False, "qBittorrent runs on another computer, so it can't read the filter file qbt-stats would write."
    return True, ""


def ours(path):
    return bool(path) and Path(path).name in FILTER_NAMES and Path(path).parent == DATA_DIR


def norm_desc(d):
    """A blocklist entry's description, as it's grouped and matched ("Israel")."""
    return re.sub(r"\s+", " ", d or "").strip()[:60]


def _ip_norm(x):
    """Blocklists often pad IPv4 addresses with zeros (001.002.003.004)."""
    x = x.strip()
    if "." in x and ":" not in x:
        x = ".".join(str(int(o)) for o in x.split("."))
    return str(ipaddress.ip_address(x))


def parse_blocklist(path):
    """Ranges from an eMule .dat or PeerGuardian .p2p blocklist: [(start, end, description)]."""
    out, p = [], Path(path)
    if p.suffix.lower() == ".p2b":
        raise ValueError("the .p2b format can't be merged; use a .dat or .p2p version of the list")
    p2p = re.compile(r"^(.*):\s*([0-9a-fA-F.:]+)\s*-\s*([0-9a-fA-F.:]+)\s*$")
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line or line[0] in "#;/":
                continue
            try:
                if p.suffix.lower() == ".dat" or line.count(",") >= 2:
                    rng, level, *desc = [x.strip() for x in line.split(",")]
                    if int(level or 0) > 127:     # eMule: 128 and up means "allowed"
                        continue
                    a, b = [x.strip() for x in rng.split("-", 1)]
                    out.append((_ip_norm(a), _ip_norm(b), ",".join(desc)))
                else:
                    m = p2p.match(line)
                    if m:
                        out.append((_ip_norm(m[2]), _ip_norm(m[3]), m[1]))
            except ValueError:
                continue
    return out


def build_filter(b):
    """Write the filter file for the blocked countries and providers (plus the kept blocklist). -> path, ranges"""
    asn_db = DATA_DIR / "asn.db"
    if not asn_db.exists():
        raise ValueError("The ISP database isn't downloaded yet. Try again in a minute.")
    con = sqlite3.connect(asn_db)
    clean = lambda s: re.sub(r"[,\r\n]", " ", s)[:80]
    lines, ccs, asns, vpn = [], set(b["countries"]), {int(a) for a in b["asns"]}, bool(b.get("vpn"))
    for start, end, asn, name, cc in con.execute(
            "SELECT r.start, r.end, r.asn, n.name, n.cc FROM ranges r JOIN names n ON n.asn = r.asn"):
        # VPNs as the dashboard recognizes them: the VPN address list below, and providers named like one
        if cc in ccs or asn in asns or (vpn and iplists.VPN_WORDS.search(name)):
            why = peerinfo.COUNTRY_NAMES.get(cc, cc.upper()) if cc in ccs else f"AS{asn} {name}" if asn in asns else "VPN"
            lines.append(f"{_ip_text(start)} - {_ip_text(end)} , 000 , qbt-stats: {clean(why)}")
    con.close()
    if vpn and (DATA_DIR / "vpn-ipv4.txt").exists():
        for line in open(DATA_DIR / "vpn-ipv4.txt", encoding="utf-8", errors="ignore"):
            try:
                net = ipaddress.ip_network(line.strip(), strict=False)
            except ValueError:
                continue
            lines.append(f"{net[0]} - {net[-1]} , 000 , qbt-stats: VPN")
    kept, skip = 0, set(b.get("base_skip") or [])
    if b.get("base"):
        try:
            for a, z, desc in parse_blocklist(b["base"]["path"]):
                if norm_desc(desc) in skip:   # taken over by a block made here ("Manage it here")
                    continue
                lines.append(f"{a} - {z} , 000 , {clean(desc) or 'your blocklist'}")
                kept += 1
        except (OSError, ValueError) as e:   # never drop the user's own list without a word
            raise ValueError(f"Your existing blocklist ({b['base']['path']}) couldn't be read, so nothing was "
                             f"changed: {e}")
    name = FILTER_NAMES[1] if b.get("file") == FILTER_NAMES[0] else FILTER_NAMES[0]
    path = DATA_DIR / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for other in FILTER_NAMES:
        if other != name:
            (DATA_DIR / other).unlink(missing_ok=True)
    b["file"] = name
    return path, len(lines) - kept, kept


def apply_blocks(b, qbt):
    """Point qBittorrent at a fresh filter file, or give it back its own settings when nothing is blocked."""
    prefs = qbt.get("app/preferences")
    cur_path, cur_on = prefs.get("ip_filter_path", ""), bool(prefs.get("ip_filter_enabled"))
    if "original" not in b:   # the first time: remember qBittorrent's own filter, to merge it and to restore it
        b["original"] = {"enabled": cur_on, "path": cur_path}
    elif cur_path and not ours(cur_path) and cur_path != (b.get("base") or {}).get("path"):
        b["original"] = {"enabled": cur_on, "path": cur_path}   # changed in qBittorrent since: keep the new one
        b["base_skip"] = []
    orig = b["original"]
    b["base"] = {"path": orig["path"]} if orig["enabled"] and orig["path"] and not ours(orig["path"]) else None
    if not b["base"]:
        b["base_skip"] = []
    if b["countries"] or b["asns"] or b.get("vpn") or b.get("base_skip"):
        ok, why = filter_file_ok()
        if not ok:
            raise ValueError(why)
        path, n, kept = build_filter(b)
        if n + kept:
            qbt.post("app/setPreferences", json=json.dumps({"ip_filter_enabled": True, "ip_filter_path": str(path)}))
        else:   # everything unblocked, and what's left of your own list is nothing: filtering off
            qbt.post("app/setPreferences", json=json.dumps({"ip_filter_enabled": False, "ip_filter_path": orig["path"]}))
            for f in FILTER_NAMES:
                (DATA_DIR / f).unlink(missing_ok=True)
            b.pop("file", None)
        b["ranges"], b["kept"] = n, kept
    else:
        qbt.post("app/setPreferences", json=json.dumps({"ip_filter_enabled": orig["enabled"],
                                                        "ip_filter_path": orig["path"]}))
        for f in FILTER_NAMES:
            (DATA_DIR / f).unlink(missing_ok=True)
        b.pop("file", None)
        b["ranges"], b["kept"] = 0, 0
    b["asn_db_mtime"] = (DATA_DIR / "asn.db").stat().st_mtime if (DATA_DIR / "asn.db").exists() else 0
    b["vpn_mtime"] = (DATA_DIR / "vpn-ipv4.txt").stat().st_mtime if (DATA_DIR / "vpn-ipv4.txt").exists() else 0
    write_blocks(b)


def refresh_blocks(qbt):
    """After the weekly ISP database and VPN list updates the ranges change: write the filter file again."""
    b = read_blocks()
    if not (b["countries"] or b["asns"] or b.get("vpn")) or not (DATA_DIR / "asn.db").exists():
        return
    vpn_list = DATA_DIR / "vpn-ipv4.txt"
    if (DATA_DIR / "asn.db").stat().st_mtime != b.get("asn_db_mtime") or \
            (b.get("vpn") and vpn_list.exists() and vpn_list.stat().st_mtime != b.get("vpn_mtime")):
        with BLOCK_LOCK:
            apply_blocks(b, qbt)
        log("block list rebuilt from the updated ISP database")


def upload_shares(con, dim, keys, days=30):
    """Each key's share of all upload in the last `days` days (what blocking it would have cost)."""
    since = int(time.time()) - days * 86400
    total = con.execute("SELECT SUM(up) FROM dim_hour WHERE dim = ? AND hour >= ?", (dim, since)).fetchone()[0] or 0
    if not keys:
        return {}, total
    q = ",".join("?" * len(keys))
    got = dict(con.execute(f"SELECT key, SUM(up) FROM dim_hour WHERE dim = ? AND hour >= ? AND key IN ({q}) "
                           "GROUP BY key", [dim, since, *keys]).fetchall())
    return {k: (got.get(k) or 0) / total if total else 0 for k in keys}, total


ISP_CC = {"n": -1, "map": {}}


def isp_countries(con):
    """Where each provider seen so far is registered (its ASN's country), for a flag next to its name.
    Worked out again only when new providers turn up."""
    keys = [r[0] for r in con.execute("SELECT key FROM labels WHERE dim = 'isp'") if str(r[0]).isdigit()]
    if len(keys) != ISP_CC["n"]:
        ISP_CC["map"] = {}
        for i in range(0, len(keys), 900):   # SQLite's limit on ? per query
            ISP_CC["map"].update({a: cc.lower() for a, (_, cc) in asn_names(keys[i:i + 900]).items()
                                  if cc and len(cc) == 2 and cc.isalpha()})
        ISP_CC["n"] = len(keys)
    return ISP_CC["map"]


def asn_names(asns):
    if not asns or not (DATA_DIR / "asn.db").exists():
        return {}
    c = sqlite3.connect(DATA_DIR / "asn.db")
    q = ",".join("?" * len(asns))
    out = {str(a): (n.split(" - ", 1)[1] if " - " in n else n, cc)
           for a, n, cc in c.execute(f"SELECT asn, name, cc FROM names WHERE asn IN ({q})", [int(a) for a in asns])}
    c.close()
    return out


BASE_SUMMARY = {}   # (path, mtime) -> what a blocklist of your own blocks


def base_summary(path):
    """What a blocklist qBittorrent already used blocks, grouped by the descriptions in it ("Israel"):
    {"file", "ranges", "groups": [{"name", "cc", "ranges"}], "more"}. Descriptions that are a country's name
    get its code, so the settings can show its flag and what it received of your upload."""
    try:
        key = (path, Path(path).stat().st_mtime)
    except OSError:
        return None
    if key not in BASE_SUMMARY:
        try:
            ranges = parse_blocklist(path)
        except (OSError, ValueError):
            return None
        by_name = {n.lower(): c for c, n in peerinfo.COUNTRY_NAMES.items()}
        counts = {}
        for _, _, desc in ranges:
            d = norm_desc(desc)
            counts[d] = counts.get(d, 0) + 1
        groups = sorted(counts.items(), key=lambda x: -x[1])
        BASE_SUMMARY.clear()
        BASE_SUMMARY[key] = {"file": Path(path).name, "ranges": len(ranges), "more": max(0, len(groups) - 12),
                             "groups": [{"name": d, "cc": by_name.get(d.lower()), "ranges": n} for d, n in groups[:12]]}
    return BASE_SUMMARY[key]


def blocks_state(qbt):
    b = read_blocks()
    ok, why = filter_file_ok()
    con = database.db()
    csh, _ = upload_shares(con, "country", b["countries"])
    vsh, _ = upload_shares(con, "kind", ["vpn"])
    ash, _ = upload_shares(con, "isp", [str(a) for a in b["asns"]])
    blocked = con.execute("SELECT SUM(n) FROM blocked_hour WHERE hour >= ?", (int(time.time()) - 86400,)).fetchone()[0]
    con.close()
    names = asn_names(b["asns"])
    try:
        prefs = qbt.get("app/preferences")
        ips = [x.strip() for x in (prefs.get("banned_IPs") or "").splitlines() if x.strip()]
        qbt_filter = {"enabled": bool(prefs.get("ip_filter_enabled")), "path": prefs.get("ip_filter_path", "")}
        qbt_error = None
    except Exception as e:
        ips, qbt_filter, qbt_error = [], None, str(e)
    base = (b.get("base") or {}).get("path") if b.get("base") else \
        (qbt_filter["path"] if qbt_filter and qbt_filter["enabled"] and not ours(qbt_filter["path"]) else None)
    summary = base_summary(base) if base else None
    if summary:
        skip = set(b.get("base_skip") or [])
        summary = {**summary, "groups": [g for g in summary["groups"] if g["name"] not in skip],
                   "taken": len(skip & {g["name"] for g in summary["groups"]})}
        ccs = [g["cc"] for g in summary["groups"] if g["cc"]]
        con = database.db()
        bsh, _ = upload_shares(con, "country", ccs)
        con.close()
        summary = {**summary, "groups": [{**g, "share": bsh.get(g["cc"], 0) if g["cc"] else None} for g in summary["groups"]]}
    return {
        "countries": [{"key": c, "name": peerinfo.COUNTRY_NAMES.get(c, c.upper()), "share": csh.get(c, 0)} for c in b["countries"]],
        "providers": [{"key": str(a), "name": names.get(str(a), ("AS" + str(a), "??"))[0],
                       "cc": names.get(str(a), ("", "??"))[1], "share": ash.get(str(a), 0)} for a in b["asns"]],
        "ips": ips, "file_ok": ok, "why_not": why, "ranges": b.get("ranges", 0), "kept": b.get("kept", 0),
        "base": base, "base_summary": summary, "vpn": bool(b.get("vpn")), "vpn_share": vsh.get("vpn", 0),
        "blocked_24h": blocked or 0, "qbt_error": qbt_error}


def ever_seen(con, dim, keys):
    """The keys that ever had a peer connect or exchange data, since recording began."""
    if not keys:
        return set()
    q = ",".join("?" * len(keys))
    return {r[0] for r in con.execute(f"SELECT key FROM dim_hour WHERE dim = ? AND key IN ({q}) GROUP BY key "
                                      "HAVING SUM(conns) + SUM(up) + SUM(down) > 0", [dim, *keys])}


def block_search(q):
    """Countries or providers to block, with what they received of your upload in the last 30 days, and
    whether they ever connected at all."""
    kind, text = q.get("kind"), (q.get("q") or "").strip().lower()
    con = database.db()
    if kind == "country":
        cands = [c for c, n in peerinfo.COUNTRY_NAMES.items() if not text or text in n.lower() or text == c]
        sh, _ = upload_shares(con, "country", cands)
        rows = sorted(cands, key=lambda c: (-sh.get(c, 0), peerinfo.COUNTRY_NAMES[c]))[:25]
        seen = ever_seen(con, "country", rows)
        con.close()
        return {"results": [{"key": c, "name": peerinfo.COUNTRY_NAMES[c], "share": sh.get(c, 0), "seen": c in seen}
                            for c in rows]}
    if kind != "isp":
        con.close()
        raise ValueError("kind must be country or isp")
    seen = [r[0] for r in con.execute("SELECT key FROM dim_hour WHERE dim = 'isp' AND hour >= ? GROUP BY key "
                                      "ORDER BY SUM(up) DESC LIMIT 400", (int(time.time()) - 30 * 86400,))]
    found = []
    if (DATA_DIR / "asn.db").exists() and text:
        c = sqlite3.connect(DATA_DIR / "asn.db")
        num = text.removeprefix("as")
        found = [str(r[0]) for r in c.execute("SELECT asn FROM names WHERE lower(name) LIKE ? OR asn = ? LIMIT 200",
                                              (f"%{text}%", int(num) if num.isdigit() else -1))]
        c.close()
    cands = list(dict.fromkeys(([k for k in seen if k in set(found)] if text else seen[:25]) + found))
    cands = [k for k in cands if k.isdigit()]
    sh, _ = upload_shares(con, "isp", cands)
    names = asn_names(cands)
    rows = sorted(cands, key=lambda k: -sh.get(k, 0))[:25]
    met = ever_seen(con, "isp", rows)
    con.close()
    return {"results": [{"key": k, "name": names.get(k, ("AS" + k, "??"))[0], "cc": names.get(k, ("", "??"))[1],
                         "share": sh.get(k, 0), "seen": k in met} for k in rows]}


def adopt_base(qbt):
    """"Manage it here": the countries in your own blocklist become blocks made here, which can be unblocked one by
    one. Their ranges from the list are left out from then on; the rest of the list stays as it is. The file itself
    is never changed."""
    with BLOCK_LOCK:
        b = read_blocks()
        prefs = qbt.get("app/preferences")
        path = (b.get("base") or {}).get("path") if b.get("base") else \
            (prefs.get("ip_filter_path") if prefs.get("ip_filter_enabled") and not ours(prefs.get("ip_filter_path")) else None)
        summary = base_summary(path) if path else None
        if not summary:
            raise ValueError("There's no blocklist of your own to take over.")
        # every group, not only the 12 shown
        by_name = {n.lower(): c for c, n in peerinfo.COUNTRY_NAMES.items()}
        groups = {norm_desc(d) for _, _, d in parse_blocklist(path)}
        done = set(b.get("base_skip") or [])
        found = {d: by_name[d.lower()] for d in groups - done if d.lower() in by_name}
        if not found:
            raise ValueError("Your blocklist has no countries in it that could be managed here.")
        before = json.loads(json.dumps(b))
        for d, cc in found.items():
            if cc not in b["countries"]:
                b["countries"].append(cc)
        b["base_skip"] = sorted(set(b.get("base_skip") or []) | set(found))
        try:
            apply_blocks(b, qbt)
        except Exception:
            write_blocks(before) if BLOCKS_FILE.exists() else None
            raise
    log("block: took over", len(found), "countries from your own blocklist")
    return blocks_state(qbt)


def block_change(body, qbt):
    """{"do": "add" | "remove", "kind": "country" | "isp" | "ip", "key": ...}"""
    do, kind, key = body.get("do"), body.get("kind"), str(body.get("key") or "").strip()
    if do == "adopt":
        return adopt_base(qbt)
    if do not in ("add", "remove"):
        raise ValueError("do must be add, remove or adopt")
    if kind == "ip":
        try:
            ip = str(ipaddress.ip_address(key))
        except ValueError:
            raise ValueError(f"“{key[:60]}” isn't an IP address, like 203.0.113.5.") from None
        prefs = qbt.get("app/preferences")
        ips = [x.strip() for x in (prefs.get("banned_IPs") or "").splitlines() if x.strip()]
        ips = [x for x in ips if x != ip] + ([ip] if do == "add" else [])
        qbt.post("app/setPreferences", json=json.dumps({"banned_IPs": "\n".join(ips)}))
        if do == "add":   # also drop it right now if it's connected
            try:
                qbt.post("transfer/banPeers", peers=f"[{ip}]:1" if ":" in ip else f"{ip}:1")
            except Exception:
                pass
        log("block:", do, "IP")
        return blocks_state(qbt)
    with BLOCK_LOCK:
        b = read_blocks()
        if kind == "vpn":   # all known VPN services: one switch
            before = b.get("vpn", False)
            b["vpn"] = do == "add"
            try:
                apply_blocks(b, qbt)
            except Exception:
                b["vpn"] = before
                raise
            log("block:", do, "VPNs")
            return blocks_state(qbt)
        if kind == "country":
            if key not in peerinfo.COUNTRY_NAMES:
                raise ValueError("unknown country")
            lst = b["countries"]
        elif kind == "isp":
            if not key.removeprefix("AS").isdigit():
                raise ValueError("unknown provider")
            key, lst = int(key.removeprefix("AS")), b["asns"]
        else:
            raise ValueError("kind must be country, isp, vpn or ip")
        if do == "add" and key not in lst:
            lst.append(key)
        if do == "remove" and key in lst:
            lst.remove(key)
        try:
            apply_blocks(b, qbt)
        except Exception:
            if do == "add" and key in lst:   # nothing changed in qBittorrent: don't keep it in the list either
                lst.remove(key)
            raise
    log("block:", do, kind, key)
    return blocks_state(qbt)
