"""qbt-stats, the service behind the dashboard. Start it with qbt_stats.py (the settings are listed there).

Modules, roughly in the order data flows through them:
  config       settings, paths, constants, logging, notifications, shared state
  qbittorrent  talking to qBittorrent's Web API
  collector    recording: speed and peer checks, the 30-second collection
  database     the statistics file: tables, upgrades, stored values
  view         which instance a request shows, and the combined view ("All")
  iplists, peerinfo                 what a peer is: ISP, VPN, country, app, how it found us
  queries, details, fame, metrics   what the dashboard and /metrics show
  instances, settings, library, datacap, blocking, actions   what can be changed
  updates, signature                new versions and installing them, checked against the release key
  server       the web server, and who may read or act
  runner       starting the instances and running the service

config, qbittorrent, instances, view and database only use the modules before them; the others may use each
other, but only inside functions (module.name), so the order they load in doesn't matter.
"""
__version__ = "0.6.0-beta.1"   # keep .claude-plugin/plugin.json and CHANGELOG.md in step
