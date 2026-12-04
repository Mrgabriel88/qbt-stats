# Changelog

## Unreleased

- Zoom the overview charts with the mouse wheel, a trackpad pinch or two fingers on a touchscreen; the page's period follows.
- The live speed chart reaches from 5 minutes back to a year: zoom it, or pick 5 min, 1 hour, 1 day, 1 week or 1 month. Speed is now stored per minute for 35 days, and per hour beyond that.
- The By category and By tag tables fit without sideways scrolling.

## 0.1.0

First release.

- Records qBittorrent traffic every 30 seconds, speeds every 1.5 seconds and peers every 10 seconds.
- Dashboard tabs: Overview, Live, Map, Peers, Library, Health and Hall of Fame.
- Signs in to qBittorrent with no login (localhost bypass), an API key (qBittorrent 5.2+), or a user name and password.
- Installer for macOS (launchd), Linux (systemd) and Windows (Task Scheduler); Docker image and Compose file.
- Claude Code plugin that installs, updates and troubleshoots it.
- Downloads: double-click installers for macOS and Windows, a Homebrew tap, and a Docker image for amd64 and arm64.
