# Changelog

## 0.2.0

Released December 4, 2026.

### New

- **Zoom the charts.** Use the mouse wheel, pinch on a trackpad, or pinch with two fingers on a touchscreen. On the Overview tab, *Transfer over time* and *Upload speed* zoom around the pointer, from 6 hours out to everything recorded, and the rest of the page follows the new period. Dragging across a chart to pick a range still works.
- **Speed over a longer time.** The Live tab's speed chart now reaches from the last 5 minutes back to a year. Zoom it, or pick 5 min, 1 hour, 1 day, 1 week or 1 month. In the longer views each point is an average, and hovering it also shows the fastest moment in that stretch. Gaps show when the computer was off.
- Speed is now kept per minute for 35 days, and per hour beyond that, as before. The history behind the new views starts when you update, so the week and month views fill in over the following days.
- `/api/speed?span=<seconds>` returns that speed history for your own scripts.

### Fixed

- The *By category* and *By tag* tables fit their boxes without sideways scrolling. On phones they leave out *Size* and *Per GB stored*.

### Updating

Your statistics and settings are kept. Update the way you installed: run the new double-click installer, `brew upgrade qbt-stats`, `docker compose pull && docker compose up -d`, or `git pull` and then `python3 install.py`.

## 0.1.0

First release.

- Records qBittorrent traffic every 30 seconds, speeds every 1.5 seconds and peers every 10 seconds.
- Dashboard tabs: Overview, Live, Map, Peers, Library, Health and Hall of Fame.
- Signs in to qBittorrent with no login (localhost bypass), an API key (qBittorrent 5.2+), or a user name and password.
- Installer for macOS (launchd), Linux (systemd) and Windows (Task Scheduler); Docker image and Compose file.
- Claude Code plugin that installs, updates and troubleshoots it.
- Downloads: double-click installers for macOS and Windows, a Homebrew tap, and a Docker image for amd64 and arm64.
