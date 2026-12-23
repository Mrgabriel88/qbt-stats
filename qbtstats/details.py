"""The detail panels (a torrent, a country, an ISP) and the Live tab."""

import ipaddress
import re
import sqlite3
import time

from .config import DATA_DIR
from . import blocking, database, iplists, peerinfo, queries, view

def _labelled(con, rows, dim):
    names = {x["key"]: (x["name"], x["extra"]) for x in con.execute(
        "SELECT key, name, extra FROM labels WHERE dim = ?", (dim,))}
    return [{**dict(x), "name": names.get(x["key"], (x["key"], None))[0], "extra": names.get(x["key"], (0, None))[1]}
            for x in rows]


def torrent_detail(q):
    """One torrent: its recorded statistics, and its state now from the qBittorrent this row is from."""
    h = q.get("hash", "")
    con = database.db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    since = int(meta.get("since", time.time()))
    r = queries.Range(q, since)
    t = con.execute("SELECT * FROM torrents WHERE hash = ?", (h,)).fetchone()
    if not t:
        con.close()
        return None
    out = {"torrent": dict(t), "detail_since": int(meta.get("detail_since", r.now)), "hourly": r.hourly,
           "start": r.start, "end": r.end}
    out["series"] = queries.bucketed(con, r, "SUM(up) up, SUM(down) down", "torrent_hour", " AND hash = ?", [h])
    out["seed"] = con.execute(f"SELECT {r.seed_sum(since)} FROM seed_day WHERE hash = ? AND day >= ? AND day <= ?",
                              (h, r.d0, r.end)).fetchone()[0] or 0
    for dim in database.TD_DIMS:
        out[dim] = _labelled(con, con.execute(
            "SELECT key, SUM(up) up, SUM(down) down FROM td_day WHERE hash = ? AND dim = ? AND day >= ? AND day <= ? "
            "GROUP BY key ORDER BY SUM(up) + SUM(down) DESC LIMIT 15", (h, dim, r.d0, r.end)), dim)
    con.close()
    # live state straight from qBittorrent; in All the row says which instance's ("inst")
    try:
        qbt = view.client(t["inst"] if "inst" in t.keys() else view.view_ids()[0])
        if qbt is None:
            raise ConnectionError("this instance isn't recording")
        info = qbt.get("torrents/info", hashes=h)
        out["live"] = info[0] if info else None
        out["props"] = qbt.get("torrents/properties", hash=h)
        out["trackers"] = [{"host": peerinfo.tracker_host(x["url"]), "url_is_pseudo": x["url"].startswith("**"),
                            "status": x.get("status"), "msg": x.get("msg", ""), "seeds": x.get("num_seeds", -1),
                            "leeches": x.get("num_leeches", -1), "peers": x.get("num_peers", -1)}
                           for x in qbt.get("torrents/trackers", hash=h) if not x["url"].startswith("**")]
        peers = qbt.get("sync/torrentPeers", hash=h).get("peers", {})
        out["peers"] = [{"ip": p.get("ip"), "cc": (p.get("country_code") or "").lower(), "country": p.get("country"),
                         "client": peerinfo.peer_client(p.get("client"), p.get("peer_id_client"))[0], "up_speed": p.get("up_speed", 0), "dl_speed": p.get("dl_speed", 0),
                         "progress": p.get("progress", 0), "source": peerinfo.SOURCE_NAMES[peerinfo.peer_source(p.get("flags"))],
                         **peerinfo.peer_kind(p.get("ip"))}
                        for p in peers.values()]
    except Exception as e:
        out["live_error"] = str(e)
    return out


def dim_ranks(con, dim, key, h0, end):
    """Where a country or provider stands among all of them in the period: {"up": [rank, of], "down": [...]}.
    The rank is None when it got nothing that way."""
    rows = con.execute("SELECT key, SUM(up), SUM(down) FROM dim_hour WHERE dim = ? AND hour >= ? AND hour <= ? "
                       "GROUP BY key", (dim, h0, end)).fetchall()
    out = {}
    for i, f in ((1, "up"), (2, "down")):
        vals = {r[0]: r[i] or 0 for r in rows if (r[i] or 0) > 0}
        mine = vals.get(key)
        out[f] = [1 + sum(1 for v in vals.values() if v > mine) if mine else None, len(vals)]
    return out


def country_detail(q):
    cc = q.get("cc", "").lower()
    con = database.db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    r = queries.Range(q, int(meta.get("since", time.time())))
    name = con.execute("SELECT name FROM labels WHERE dim = 'country' AND key = ?", (cc,)).fetchone()
    out = {"cc": cc, "name": name[0] if name else cc.upper(), "hourly": r.hourly, "start": r.start, "end": r.end,
           "detail_since": int(meta.get("detail_since", r.now))}
    x = con.execute("SELECT SUM(up) up, SUM(down) down, SUM(conns) conns FROM dim_hour WHERE dim = 'country' AND key = ? "
                    "AND hour >= ? AND hour <= ?", (cc, r.h0, r.end)).fetchone()
    out["totals"] = {k: x[k] or 0 for k in ("up", "down", "conns")}
    out["all"] = dict(con.execute("SELECT SUM(up) up, SUM(down) down FROM dim_hour WHERE dim = 'country' "
                                  "AND hour >= ? AND hour <= ?", (r.h0, r.end)).fetchone())
    out["ranks"] = dim_ranks(con, "country", cc, r.h0, r.end)
    out["blocked"] = con.execute("SELECT SUM(n) FROM blocked_hour WHERE cc = ? AND hour >= ? AND hour <= ?",
                                 (cc, r.h0, r.end)).fetchone()[0] or 0
    out["series"] = queries.bucketed(con, r, "SUM(up) up, SUM(down) down", "dim_hour", " AND dim = 'country' AND key = ?", [cc])
    for dim in database.CD_DIMS:
        out[dim] = _labelled(con, con.execute(
            "SELECT key, SUM(up) up, SUM(down) down, SUM(conns) conns FROM cd_day WHERE cc = ? AND dim = ? "
            "AND day >= ? AND day <= ? GROUP BY key ORDER BY SUM(up) + SUM(down) + SUM(conns) DESC LIMIT 15",
            (cc, dim, r.d0, r.end)), dim)
    # Top ISPs: the page sorts them by upload, by download or by both, so the top 15 for each
    orders = (("up", "SUM(up)"), ("down", "SUM(down)"), ("both", "SUM(up) + SUM(down)"))
    out["isp_by"] = {by: _labelled(con, con.execute(
        "SELECT key, SUM(up) up, SUM(down) down, SUM(conns) conns FROM cd_day WHERE cc = ? AND dim = 'isp' "
        f"AND day >= ? AND day <= ? GROUP BY key ORDER BY {order} DESC LIMIT 15", (cc, r.d0, r.end)), "isp")
        for by, order in orders}
    out["torrents"] = [dict(x) for x in con.execute(
        "SELECT d.hash, t.name, SUM(d.up) up, SUM(d.down) down FROM td_day d JOIN torrents t USING(hash) "
        "WHERE d.dim = 'country' AND d.key = ? AND d.day >= ? AND d.day <= ? GROUP BY d.hash "
        "ORDER BY SUM(d.up) + SUM(d.down) DESC LIMIT 20", (cc, r.d0, r.end))]
    con.close()
    return out


# A sentence about some well-known networks, matched on their registered name. Only facts that are well known.
ISP_NOTES = [
    (r"space exploration|starlink", "SpaceX's Starlink: internet by satellite."),
    (r"datacamp|cdn77", "Runs the CDN77 network and rents out servers, which many VPN services use."),
    (r"\bm247\b", "A hosting company whose servers many VPN services rent."),
    (r"packethub", "Runs servers for NordVPN, among others."),
    (r"proton", "Proton AG, the Swiss company behind Proton VPN."),
    (r"31173 services|mullvad", "Mullvad VPN."),
    (r"hetzner", "A German hosting company; many seedboxes run there."),
    (r"\bovh", "A French hosting company; many seedboxes run there."),
    (r"leaseweb", "A Dutch hosting company."),
    (r"amazon", "Amazon Web Services: rented cloud servers."),
    (r"google fiber", "Google's fiber internet for homes in the US."),
    (r"comcast", "Comcast (Xfinity), the largest home internet provider in the US."),
    (r"deutsche telekom", "Germany's largest internet provider."),
    (r"swisscom", "Switzerland's largest telecom company."),
    (r"\binit7\b", "A Swiss fiber provider, known for symmetric connections up to 25 Gbit/s."),
    (r"shenzhen tencent|tencent cloud", "Tencent Cloud, China: rented cloud servers, not homes."),
    (r"\bkpn\b", "The largest telecom company in the Netherlands."),
    (r"orange s\.a", "France's largest telecom company, also in many other countries in Europe and Africa."),
    (r"telecom argentina", "One of Argentina's largest internet providers (brands Personal and Fibertel)."),
    (r"verizon", "Verizon, one of the largest internet and mobile providers in the US."),
    # home and mobile providers
    (r"charter comm", "Charter (Spectrum), the second-largest cable internet provider in the US."),
    (r"at&t|\batt-internet", "AT&T, a large US internet and mobile provider."),
    (r"cox communications", "Cox, a US cable internet provider."),
    (r"rogers comm", "Rogers, a large Canadian cable and mobile provider."),
    (r"bell canada", "Bell, Canada's largest telecom company."),
    (r"british telecom", "BT, the UK's largest internet provider."),
    (r"virgin media", "Virgin Media O2, a UK cable and mobile provider."),
    (r"sky uk|bskyb", "Sky, a UK internet and TV provider."),
    (r"\bfree sas|proxad", "Free (Iliad), a French internet and mobile provider."),
    (r"\bsfr\b", "SFR, a French internet and mobile provider."),
    (r"bouygues", "Bouygues Telecom, a French internet and mobile provider."),
    (r"telecom italia", "TIM, Italy's largest telecom company."),
    (r"fastweb", "Fastweb, an Italian fiber and mobile provider, owned by Swisscom."),
    (r"proximus|belgacom", "Proximus, Belgium's largest telecom company."),
    (r"\btelia", "Telia, a large telecom company in Sweden, Finland and the Baltics."),
    (r"telenor", "Telenor, Norway's largest telecom company."),
    (r"sunrise (gmbh|communications|upc)", "Sunrise, Switzerland's second-largest telecom company."),
    (r"a1 telekom|telekom austria", "A1, Austria's largest telecom company."),
    (r"ionos", "IONOS, a German web hosting company."),
    (r"versatel", "1&1, a German internet provider."),
    (r"rostelecom", "Rostelecom, Russia's largest internet provider."),
    (r"kyivstar", "Kyivstar, Ukraine's largest mobile network."),
    (r"turk telekom|türk telekom", "Türk Telekom, Turkey's largest internet provider."),
    (r"chinanet|china telecom", "China Telecom, China's largest home internet provider."),
    (r"china unicom|china169", "China Unicom, a large Chinese internet and mobile provider."),
    (r"china mobile", "China Mobile, the world's largest mobile network by customers."),
    (r"\bntt\b", "NTT, Japan's largest telecom company."),
    (r"chunghwa|\bhinet\b", "Chunghwa Telecom (HiNet), Taiwan's largest telecom company."),
    (r"reliance ?jio", "Jio, India's largest mobile network, also home fiber."),
    (r"bharti", "Airtel, a large Indian mobile and internet provider."),
    (r"viettel (group|corp)", "Viettel, Vietnam's largest telecom company."),
    (r"vnpt corp|vietnam posts", "VNPT, a large Vietnamese telecom company."),
    (r"telstra", "Telstra, Australia's largest telecom company."),
    (r"\bclaro\b", "Claro, a large internet and mobile provider in Latin America."),
    # Europe
    (r"telenet bv", "Telenet, a Belgian cable internet provider."),
    (r"liberty global", "Liberty Global, owner of cable networks in several European countries (Telenet, Sunrise, Virgin Media O2)."),
    (r"digi (romania|spain)|rcs ?& ?rds", "Digi, a low-cost Romanian provider known for fast fiber; it also runs a network in Spain."),
    (r"orange polska", "Orange Polska, Poland's largest telecom company."),
    (r"\bnetia\b", "Netia, a Polish internet provider."),
    (r"magyar telekom", "Magyar Telekom, Hungary's largest telecom company."),
    (r"hellenic telecommunications org", "OTE (Cosmote), Greece's largest telecom company."),
    (r"\belisa (oyj|eesti)", "Elisa, a large Finnish internet and mobile provider."),
    (r"\bdna oyj", "DNA, a Finnish internet and mobile provider, owned by Telenor."),
    (r"\btele2\b", "Tele2, a Swedish internet and mobile provider, also in the Baltics."),
    (r"bahnhof", "Bahnhof, a Swedish provider known for standing up for its customers' privacy."),
    (r"tdc holding|nuuday", "TDC (YouSee), Denmark's largest telecom company."),
    (r"\bnos comunica", "NOS, a large Portuguese cable and mobile provider."),
    (r"meo - servi|\bpt portugal", "MEO, Portugal's largest telecom company."),
    (r"masmovil|xfera", "MásMóvil, a Spanish internet and mobile provider."),
    (r"wind tre", "WindTre, a large Italian mobile provider."),
    (r"netcologne", "NetCologne, an internet provider in and around Cologne."),
    (r"m-net telekom", "M-net, an internet provider in Bavaria."),
    (r"ewe tel", "EWE TEL, an internet provider in north-west Germany."),
    (r"deutsche glasfaser", "Deutsche Glasfaser, which builds fiber to homes in rural Germany."),
    (r"tele columbus|pyur", "PŸUR (Tele Columbus), a German cable provider."),
    (r"\bsalt mobile", "Salt, a Swiss mobile and fiber provider."),
    (r"quickline", "Quickline, a Swiss cable internet provider."),
    (r"eircom|\beir\b", "eir, Ireland's largest telecom company."),
    (r"hutchison (drei|3g)|three ireland|hutchison telephone", "Three (CK Hutchison): a mobile network, so these peers are likely on phones or mobile hotspots."),
    (r"talktalk", "TalkTalk, a UK internet provider."),
    (r"hyperoptic", "Hyperoptic, a UK fiber provider for apartment buildings."),
    (r"community fibre", "Community Fibre, a fiber provider in London."),
    (r"mobile telesystems|\bmts pjsc", "MTS, Russia's largest mobile network."),
    (r"vimpelcom|beeline", "Beeline (VimpelCom), a large Russian mobile and internet provider."),
    (r"megafon", "MegaFon, a large Russian mobile network."),
    (r"er-telecom", "ER-Telecom (Dom.ru), a large Russian home internet provider."),
    (r"ukrtelecom", "Ukrtelecom, Ukraine's largest fixed-line provider."),
    (r"kazakhtelecom", "Kazakhtelecom, Kazakhstan's largest telecom company."),
    # Middle East and Africa
    (r"saudi telecom", "stc, Saudi Arabia's largest telecom company."),
    (r"etisalat|emirates telecom", "e& (Etisalat), the largest telecom company in the UAE."),
    (r"bezeq", "Bezeq, Israel's largest telecom company."),
    (r"\bmtn\b", "MTN, one of Africa's largest mobile networks."),
    (r"safaricom", "Safaricom, Kenya's largest mobile network (M-Pesa)."),
    # Asia and Oceania
    (r"pt telekomunikasi indonesia|telkom indonesia", "Telkom Indonesia, Indonesia's largest telecom company."),
    (r"optus", "Optus, Australia's second-largest telecom company."),
    (r"singtel|singapore telecom", "Singtel, Singapore's largest telecom company."),
    (r"starhub", "StarHub, a Singapore telecom company."),
    (r"true internet|true move", "True, a large Thai internet and mobile provider."),
    (r"advanced info service|advanced wireless network", "AIS, Thailand's largest mobile network."),
    (r"globe telecom", "Globe, a large Philippine mobile and internet provider."),
    (r"converge ict", "Converge, a Philippine fiber provider."),
    (r"hong kong broadband|\bhkbn", "HKBN, a Hong Kong fiber provider."),
    (r"pccw|netvigator", "PCCW (Netvigator), Hong Kong's largest telecom company."),
    (r"sk broadband|sk telecom", "SK, a large South Korean internet and mobile provider."),
    (r"lg powercomm|lg dacom|lg u\+", "LG U+, a South Korean internet and mobile provider."),
    (r"softbank", "SoftBank, a large Japanese internet and mobile provider."),
    (r"\bkddi", "KDDI (au), a large Japanese telecom company."),
    (r"sakura internet", "Sakura Internet, a Japanese hosting company."),
    (r"\bso-net\b|sony network", "So-net, a Japanese internet provider from Sony."),
    (r"aussie broadband", "Aussie Broadband, an Australian internet provider."),
    (r"tpg telecom|tpg internet", "TPG, a large Australian internet and mobile provider."),
    (r"spark new zealand|telecom new zealand", "Spark, New Zealand's largest telecom company."),
    # Americas
    (r"\bshaw (communications|telecom|cablesystems)", "Shaw, a Canadian cable provider, now part of Rogers."),
    (r"videotron", "Vidéotron, a cable provider in Quebec."),
    (r"\btelus\b", "Telus, a large Canadian internet and mobile provider."),
    (r"frontier comm", "Frontier, a US internet provider, much of it fiber."),
    (r"centurylink|\blumen\b|qwest|level 3", "Lumen (formerly CenturyLink and Level 3): a big US backbone and home internet provider."),
    (r"windstream", "Windstream (Kinetic), a US internet provider in rural areas."),
    (r"mediacom communications", "Mediacom, a US cable provider in smaller towns."),
    (r"cablevision systems|optimum online|suddenlink|altice usa", "Optimum (Altice USA), a US cable provider."),
    (r"sonic telecom|sonic\.net", "Sonic, a fiber provider in California."),
    (r"wideopenwest", "WOW!, a US cable provider."),
    (r"telmex|uninet s\.?a", "Telmex, part of América Móvil; in Mexico the largest home internet provider (Infinitum)."),
    (r"total ?play", "Totalplay, a Mexican fiber provider."),
    (r"\bvtr\b", "VTR, a Chilean cable provider."),
    (r"brisanet", "Brisanet, a fiber provider in north-east Brazil."),
    (r"\bcantv", "CANTV, Venezuela's state telecom company."),
    # satellite, universities, community networks
    (r"viasat|hughes network", "Satellite internet from far above the equator: slow to respond, as the signal travels about 36,000 km up and back down."),
    (r"oneweb", "OneWeb (Eutelsat): internet by satellite."),
    (r"freifunk", "Freifunk: a free Wi-Fi network run by volunteers in Germany."),
    (r"universit|\bcollege\b|\bdfn\b|\bjanet\b|renater|\bgarr\b|rediris|\bgeant\b|internet2|\bsurfnet|\bswitch switch\b",
     "A university or research network."),
    # rented servers
    (r"cloudflare", "Cloudflare: a network in front of many websites, and the WARP VPN app."),
    (r"digitalocean", "DigitalOcean: rented cloud servers."),
    (r"linode|akamai", "Akamai (which bought Linode): rented cloud servers and a content network."),
    (r"vultr|choopa", "Vultr: rented cloud servers."),
    (r"google", "Google: mostly rented Google Cloud servers."),
    (r"microsoft", "Microsoft, mostly its Azure cloud: rented servers."),
    (r"oracle", "Oracle Cloud: rented servers."),
    (r"alibaba cloud|aliyun|alibaba \(us\) tech", "Alibaba Cloud, from China: rented cloud servers."),
    (r"contabo", "A German hosting company with low-cost servers."),
    (r"scaleway|online s\.a\.s", "Scaleway, a French hosting company."),
    (r"worldstream", "A Dutch hosting company."),
    (r"clouvider", "A British hosting company."),
    (r"hurricane electric", "Hurricane Electric: one of the largest internet backbones, known for its free IPv6 tunnels."),
    (r"\bcogent", "Cogent, a big internet backbone that also sells to data centers."),
    (r"fastly", "Fastly: a content network in front of websites."),
    (r"\bapple inc", "Apple: probably iCloud Private Relay or Apple's own servers."),
    (r"huawei cloud", "Huawei Cloud: rented cloud servers."),
    (r"\bgcore|\bg-core labs", "Gcore, a hosting and content-delivery company from Luxembourg."),
    (r"netcup", "netcup, a German hosting company with low-cost servers."),
    (r"\bupcloud", "UpCloud, a Finnish cloud hosting company."),
    (r"hostinger", "Hostinger, a web hosting company."),
    (r"colocrossing", "ColoCrossing (now part of HostPapa), a US hosting company with low-cost servers."),
    (r"psychz", "Psychz, a US hosting company."),
    (r"zenlayer", "Zenlayer, a hosting company with servers in many countries."),
    (r"frantech|buyvm", "BuyVM (Frantech): low-cost rented servers."),
    (r"korea telecom|\bkt corp", "KT, South Korea's largest telecom company."),
    (r"philippine long distance|\bpldt\b", "PLDT, the Philippines' largest telecom company."),
    (r"t-mobile|vodafone|telefonica|movistar", "Also a mobile network: some of these peers may be on phones or mobile hotspots."),
    (r"seedhost|whatbox|ultra\.cc|feral hosting|seedbox", "A seedbox provider: servers rented to run torrent clients."),
]
ISP_SIZES = {}   # asn -> (IPv4 addresses, IPv6 ranges), from the ISP database; cleared when it's rebuilt


def isp_size(asn):
    asn_db = DATA_DIR / "asn.db"
    if not asn_db.exists():
        return None
    key = (asn, asn_db.stat().st_mtime)
    if key not in ISP_SIZES:
        c = sqlite3.connect(asn_db)
        v4 = v6 = 0
        for start, end in c.execute("SELECT start, end FROM ranges WHERE asn = ?", (asn,)):
            a, b = ipaddress.IPv6Address(start), ipaddress.IPv6Address(end)
            if a.ipv4_mapped:
                v4 += int(b) - int(a) + 1
            else:
                v6 += 1
        c.close()
        ISP_SIZES[key] = (v4, v6)
    return ISP_SIZES[key]


def isp_info(q):
    """The facts behind a provider's ⓘ: who it is, how big, where its peers are, what you exchanged with it."""
    asn = q.get("asn", "")
    if not asn.isdigit():
        return None
    out = {"asn": asn}
    x = None
    if (DATA_DIR / "asn.db").exists():   # connecting would create an empty file when it's not downloaded yet
        try:
            a = sqlite3.connect(DATA_DIR / "asn.db")
            x = a.execute("SELECT name, cc FROM names WHERE asn = ?", (int(asn),)).fetchone()
            a.close()
        except sqlite3.Error:
            pass
    con = database.db()
    lab = con.execute("SELECT name, extra FROM labels WHERE dim = 'isp' AND key = ?", (asn,)).fetchone()
    raw = x[0] if x else lab[0] if lab else "AS" + asn
    out.update(name=raw, cc=(x[1] if x else "??").lower(), kind=lab[1] if lab else None,
               kind_name=iplists.KIND_NAMES.get(lab[1] if lab else "?", "Unknown"))
    out["country"] = peerinfo.COUNTRY_NAMES.get(out["cc"], "")
    try:
        size = isp_size(int(asn))
    except sqlite3.Error:
        size = None
    out["ipv4"], out["ipv6_ranges"] = size if size else (None, None)
    t = con.execute("SELECT SUM(up) up, SUM(down) down, SUM(conns) conns, MIN(hour) first FROM dim_hour "
                    "WHERE dim = 'isp' AND key = ?", (asn,)).fetchone()
    out["totals"] = {k: t[k] or 0 for k in ("up", "down", "conns")}
    out["first_seen"] = t["first"]
    ups = [r[0] or 0 for r in con.execute("SELECT SUM(up) FROM dim_hour WHERE dim = 'isp' GROUP BY key")]
    mine = out["totals"]["up"]
    out["rank"] = 1 + sum(1 for u in ups if u > mine) if mine else None
    out["of"] = sum(1 for u in ups if u > 0)
    out["peer_countries"] = [{"cc": r[0], "name": peerinfo.COUNTRY_NAMES.get(r[0], r[0].upper())} for r in con.execute(
        "SELECT cc FROM cd_day WHERE dim = 'isp' AND key = ? AND cc != '??' GROUP BY cc "
        "ORDER BY SUM(up) + SUM(down) + SUM(conns) DESC LIMIT 3", (asn,))]
    out["torrents"] = con.execute("SELECT COUNT(DISTINCT hash) FROM td_day WHERE dim = 'isp' AND key = ?",
                                  (asn,)).fetchone()[0]
    con.close()
    out["note"] = next((n for pat, n in ISP_NOTES if re.search(pat, raw, re.I)), None)
    out["blocked"] = int(asn) in blocking.read_blocks()["asns"]
    return out


def isp_detail(q):
    asn = q.get("asn", "")
    con = database.db()
    meta = {x["key"]: x["value"] for x in con.execute("SELECT * FROM meta")}
    r = queries.Range(q, int(meta.get("since", time.time())))
    lab = con.execute("SELECT name, extra FROM labels WHERE dim = 'isp' AND key = ?", (asn,)).fetchone()
    out = {"asn": asn, "name": lab[0] if lab else "Unknown", "kind": lab[1] if lab else None,
           "kind_name": iplists.KIND_NAMES.get(lab[1] if lab else "?", "Unknown"), "hourly": r.hourly,
           "start": r.start, "end": r.end, "detail_since": int(meta.get("detail_since", r.now))}
    try:
        if (DATA_DIR / "asn.db").exists():   # connecting would create an empty file
            a = sqlite3.connect(DATA_DIR / "asn.db")
            x = a.execute("SELECT name, cc FROM names WHERE asn = ?", (int(asn),)).fetchone()
            a.close()
            if x:
                out["as_name"], out["as_cc"] = x
    except (ValueError, sqlite3.Error):
        pass
    x = con.execute("SELECT SUM(up) up, SUM(down) down, SUM(conns) conns FROM dim_hour WHERE dim = 'isp' AND key = ? "
                    "AND hour >= ? AND hour <= ?", (asn, r.h0, r.end)).fetchone()
    out["totals"] = {k: x[k] or 0 for k in ("up", "down", "conns")}
    out["all"] = dict(con.execute("SELECT SUM(up) up, SUM(down) down FROM dim_hour WHERE dim = 'isp' "
                                  "AND hour >= ? AND hour <= ?", (r.h0, r.end)).fetchone())
    out["ranks"] = dim_ranks(con, "isp", asn, r.h0, r.end)
    out["series"] = queries.bucketed(con, r, "SUM(up) up, SUM(down) down", "dim_hour", " AND dim = 'isp' AND key = ?", [asn])
    out["countries"] = _labelled(con, con.execute(
        "SELECT cc key, SUM(up) up, SUM(down) down, SUM(conns) conns FROM cd_day WHERE dim = 'isp' AND key = ? "
        "AND day >= ? AND day <= ? GROUP BY cc ORDER BY SUM(up) + SUM(down) DESC LIMIT 10", (asn, r.d0, r.end)), "country")
    out["torrents"] = [dict(x) for x in con.execute(
        "SELECT d.hash, t.name, SUM(d.up) up, SUM(d.down) down FROM td_day d JOIN torrents t USING(hash) "
        "WHERE d.dim = 'isp' AND d.key = ? AND d.day >= ? AND d.day <= ? GROUP BY d.hash "
        "ORDER BY SUM(d.up) + SUM(d.down) DESC LIMIT 20", (asn, r.d0, r.end))]
    con.close()
    return out


def live(qbt=None):
    """What's happening right now: from qBittorrent itself. In All, every recording instance's, added up."""
    if qbt is None:
        ids = [i for i in view.view_ids() if view.client(i)]
        if not ids:
            raise ConnectionError("this instance isn't recording")
        if len(ids) == 1:
            return {**live(view.client(ids[0])), "inst": ids[0]}
        parts, errors = [], {}
        for iid in ids:
            try:
                parts.append((iid, live(view.client(iid))))
            except Exception as e:
                errors[iid] = str(e)
        if not parts:
            raise ConnectionError("; ".join(errors.values()))
        out = {"now": time.time(), "instances": {iid: {"status": p["status"], "up": p["up"], "down": p["down"]}
                                                 for iid, p in parts}, "errors": errors}
        for k in ("up", "down", "up_limit", "down_limit", "dht", "peers"):
            out[k] = sum(p[k] or 0 for _, p in parts)
        states = [p["status"] for _, p in parts]
        out["status"] = next((x for x in ("disconnected", "firewalled") if x in states), "connected")
        out["torrents"] = [{**t, "inst": iid} for iid, p in parts for t in p["torrents"]]
        return out
    info = qbt.get("transfer/info")
    act = qbt.get("torrents/info", filter="active")
    return {"now": time.time(), "up": info.get("up_info_speed", 0), "down": info.get("dl_info_speed", 0),
            "up_limit": info.get("up_rate_limit", 0), "down_limit": info.get("dl_rate_limit", 0),
            "status": info.get("connection_status"), "dht": info.get("dht_nodes", 0),
            "peers": sum(t.get("num_seeds", 0) + t.get("num_leechs", 0) for t in act),
            "torrents": [{"hash": t["hash"], "name": t["name"], "up": t["upspeed"], "down": t["dlspeed"],
                          "seeds": t.get("num_seeds", 0), "leeches": t.get("num_leechs", 0),
                          "progress": t.get("progress", 0), "state": t.get("state"), "cat": t.get("category", ""),
                          "ratio": t.get("ratio", 0)} for t in act]}
