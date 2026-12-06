#!/usr/bin/env python3
"""qBittorrent statistics: records transfer history and serves a local dashboard.

Run:  python3 qbt_stats.py          then open http://localhost:8899
qBittorrent's Web UI must be enabled. Settings via environment variables:
  QBT_URL   (default http://localhost:8080)
  QBT_API_KEY   qBittorrent 5.2+ API key (Options → Web UI → API key), instead of a user name and password
  QBT_USER / QBT_PASS   only needed if the Web UI asks for a login and there's no API key
  QBT_STATS_DIR  data folder (default: ~/Library/Application Support/qbt-stats on macOS,
                 ~/.local/share/qbt-stats on Linux, %LOCALAPPDATA%\\qbt-stats on Windows)
  QBT_STATS_PORT (default 8899)   QBT_STATS_INTERVAL seconds (default 30)
  QBT_STATS_LAN=0      only answer this computer (default: devices on the home network may read)
  QBT_STATS_NOTIFY=0   turn off all notifications (Monday summary, low disk, problems)
  QBT_STATS_ALERTS=0   no notifications when qBittorrent is unreachable or firewalled for a while
  QBT_STATS_REMOTE_SETTINGS=1  devices on the home network may also change the settings and blocking
                       (default: only this computer)
  QBT_STATS_UPDATE_CHECK=0     don't look for a new qbt-stats version once a day (the settings' button still can)
  QBT_STATS_BETA=1             also offer beta versions (test versions of the next release)
  QBT_STATS_CAP_GB=2000        a monthly data cap in GB (1 GB = 10^9 bytes, as providers count): a card and alerts
  QBT_STATS_CAP_COUNT=both     what the cap counts: up, down or both     QBT_STATS_CAP_DAY=1  the day its month starts
All of these can also be kept in settings.json in the data folder; environment variables win.
Mostly for Docker:
  QBT_STATS_PUBLIC_PORT  the port browsers use, if it differs from QBT_STATS_PORT (port mapping)
  QBT_STATS_HOSTNAME     this machine's name, so http://<name>.local works (a container can't see it)
  QBT_STATS_HOSTS        more names other devices may use to open the page, comma-separated (e.g. a reverse proxy's).
                         The computer's own name already works bare and with .local, .lan, .home, .home.arpa,
                         .internal and .localdomain
  QBT_STATS_ACT_FROM     comma-separated IPs or networks that may also pause, limit and remove torrents
                         (default: only this computer itself)
  QBT_STATS_DISK_PATH    folder to measure free space for (default: qBittorrent's download folder)

ISP data: iptoasn.com (ip2asn-combined), VPN/datacenter ranges: github.com/X4BNet/lists_vpn.
Both are downloaded into the data folder and refreshed weekly; peer IPs never leave this computer.
Map: Natural Earth 1:50m countries (public domain), pre-converted into world.json.
"""
import sys

from qbtstats import __version__

if __name__ == "__main__":
    if "--version" in sys.argv[1:]:
        print(f"qbt-stats {__version__}")
    else:
        from qbtstats.runner import main
        main()
