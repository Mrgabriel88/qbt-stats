"""What a peer is: how it found us, its BitTorrent app, its country's name, trackers."""

import json
import re
import urllib.request

from .config import HERE
from . import runner

def peer_source(flags):
    f = set((flags or "").split())
    if "L" in f:
        return "lsd"
    if "H" in f:
        return "dht"
    if "X" in f:
        return "pex"
    if "I" in f:
        return "incoming"
    return "tracker"


SOURCE_NAMES = {"tracker": "Tracker", "dht": "DHT", "pex": "PEX (from other peers)",
                "lsd": "Local network (LSD)", "incoming": "Incoming (they connected to you)"}

# peer-ID prefix -> client family
ID_FAMILY = {"qB": "qBittorrent", "TR": "Transmission", "DE": "Deluge", "UT": "μTorrent", "UW": "μTorrent",
             "UM": "μTorrent", "BT": "BitTorrent", "AZ": "Vuze", "BI": "BiglyBT", "LT": "libtorrent",
             "lt": "rTorrent", "BC": "BitComet", "TX": "Tixati", "KT": "KTorrent", "PI": "PicoTorrent",
             "FD": "Free Download Manager", "WW": "WebTorrent", "FL": "Folx", "XL": "Xunlei",
             "SD": "Xunlei (Thunder)", "XF": "Xfplay", "QD": "QQDownload", "BN": "Baidu Netdisk"}
LEECH_IDS = {"XL", "SD", "XF", "QD", "BN"}
LEECH_WORDS = re.compile(r"xunlei|thunder|xfplay|qqdownload|baidu|dandanplay|offline download", re.I)
NAME_ALIASES = {"azureus": "Vuze", "vuze": "Vuze", "µtorrent": "μTorrent", "utorrent": "μTorrent",
                "μtorrent": "μTorrent"}
# families whose name and peer-ID should agree (libtorrent-based names are excluded: many clients report it)
CHECKED = {"qbittorrent", "transmission", "deluge", "μtorrent", "bittorrent", "vuze", "biglybt"}


def peer_client(name, peer_id):
    """-> (dim key, flag) where flag is None, 'leech' or 'spoofed'."""
    name = (name or "").strip()
    fam = re.sub(r"[\s/]*v?\d[\w.\-]*$", "", name).strip() or ""
    fam = re.sub(r"\s*\(.*\)$", "", fam) or fam
    fam = NAME_ALIASES.get(fam.lower(), fam)
    pid = (peer_id or "")
    idf = ID_FAMILY.get(pid[1:3]) if pid.startswith("-") and len(pid) >= 3 else None
    if not fam or fam.lower().startswith("unknown"):
        # qBittorrent writes "Unknown [<raw peer ID>]" when it can't read the ID: one group, not one per peer
        fam = idf or "Unknown"
    if (pid[1:3] in LEECH_IDS) or LEECH_WORDS.search(name):
        return (idf if idf and pid[1:3] in LEECH_IDS else fam), "leech"
    if idf and fam.lower() in CHECKED and idf.lower() in CHECKED and fam.lower() != idf.lower():
        return f"{fam} (fake – really {idf})", "spoofed"
    return fam, None


# a personal key in a tracker's address (/announce/<key>, /<key>/announce, ?passkey=...): the sign of a tracker
# that knows who you are. Only *whether* there is one is kept, never the key.
TRACKER_KEY = re.compile(r"(?:passkey|authkey|torrent_pass|apikey)=|(?=[A-Za-z0-9]*\d)[A-Za-z0-9]{16,}", re.I)


def tracker_has_key(url):
    if not url:
        return False
    u = urllib.parse.urlparse(url)
    return bool(TRACKER_KEY.search(u.path + "?" + u.query))


# qBittorrent's states of a torrent that is complete (seeding, or stopped / queued after it finished)
SEEDING_STATES = {"uploading", "stalledUP", "pausedUP", "stoppedUP", "queuedUP", "forcedUP", "checkingUP"}


def tracker_host(url):
    if not url:
        return "(no working tracker)"
    return urllib.parse.urlparse(url).hostname or url


def _country_names():
    try:
        # some codes have several shapes (Australia and its islands): the biggest one names the country
        out, size = {}, {}
        for c in json.loads((HERE / "world.json").read_text())["countries"]:
            if len(c.get("d", "")) > size.get(c["cc"], -1):
                out[c["cc"]], size[c["cc"]] = c["name"], len(c.get("d", ""))
        return out
    except (OSError, ValueError, KeyError):
        return {}


COUNTRY_NAMES = _country_names()


def peer_kind(ip):
    """A connected peer's provider and connection type (vpn / dc / home / ?), for the torrent details."""
    if not runner.IPINFO or not ip:
        return {"kind": "?", "isp": ""}
    try:
        _, name, kind, _ = runner.IPINFO.lookup(ip)
        return {"kind": kind, "isp": name}
    except Exception:
        return {"kind": "?", "isp": ""}
