"""/metrics in Prometheus' format (Grafana, Home Assistant)."""

import time

from .config import __version__
from . import database, datacap, view

def metrics():
    """Current values in Prometheus' text format. Counters are totals since recording began."""
    con = database.db()
    up, down = con.execute("SELECT SUM(up), SUM(down) FROM torrent_hour").fetchone()
    torrents = con.execute("SELECT COUNT(*) FROM torrents").fetchone()[0]
    disk = con.execute("SELECT free, total FROM disk_hour ORDER BY hour DESC LIMIT 1").fetchone()
    cap = datacap.cap_status(con)
    con.close()
    lasts = [(sm.last, sm.connected) for sm in view.view_samplers() if sm.last and time.time() - sm.last[0] < 30]
    fresh = bool(lasts)
    last = (0, sum(x[0][1] for x in lasts), sum(x[0][2] for x in lasts), sum(x[0][3] for x in lasts)) if lasts else None
    peers_now = sum(x[1] for x in lasts)
    rows = [
        ("qbt_stats_up", "gauge", "1 if qBittorrent answered in the last 30 seconds", int(fresh)),
        ("qbt_stats_upload_speed_bytes", "gauge", "Upload speed now, bytes per second", last[1] if fresh else 0),
        ("qbt_stats_download_speed_bytes", "gauge", "Download speed now, bytes per second", last[2] if fresh else 0),
        ("qbt_stats_upload_limit_bytes", "gauge", "Global upload limit, bytes per second (0 = none)", last[3] if fresh else 0),
        ("qbt_stats_peers_connected", "gauge", "Connected peers", peers_now if fresh else 0),
        ("qbt_stats_uploaded_bytes_total", "counter", "Uploaded since recording began", up or 0),
        ("qbt_stats_downloaded_bytes_total", "counter", "Downloaded since recording began", down or 0),
        ("qbt_stats_torrents", "gauge", "Torrents in qBittorrent", torrents),
    ]
    if disk and disk[0] is not None:
        rows += [("qbt_stats_disk_free_bytes", "gauge", "Free space on the download disk", disk[0]),
                 ("qbt_stats_disk_size_bytes", "gauge", "Size of the download disk", disk[1] or 0)]
    if cap:
        rows += [("qbt_stats_data_cap_bytes", "gauge", "Monthly data cap", cap["limit"]),
                 ("qbt_stats_data_cap_used_bytes", "gauge", "Used of the data cap this month", cap["used"])]
    out = []
    for name, kind, text, value in rows:
        out += [f"# HELP {name} {text}", f"# TYPE {name} {kind}", f"{name} {float(value):.0f}"]
    out += ['# HELP qbt_stats_info qbt-stats version', '# TYPE qbt_stats_info gauge', f'qbt_stats_info{{version="{__version__}"}} 1']
    return "\n".join(out) + "\n"
