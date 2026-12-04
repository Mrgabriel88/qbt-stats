# Changelog

## 0.4.0

Released December 4, 2026.

### New

- **Check for updates** in the settings: shows the newest release, what's new in it, and how to update the way you installed qbt-stats. Once a day it also checks by itself and shows *update available* next to the version in the header; turn that off in the settings or with `QBT_STATS_UPDATE_CHECK=0`.
- **Ranks and search in the country and provider lists** (Map and Peers tabs): the top 15 are numbered, and the search boxes find any country or provider with its rank, also beyond the top 15.
- **Ranks in the details** of a country or provider: "34% of all your upload · #1 of 136 countries", for upload and download, in the chosen period.
- **Data cap**: for providers or VPNs with a monthly limit. Set it in the settings (amount, upload, download or both, and the day the month starts again). A card on the Overview shows what's used, where the month is heading, and warns at 80% and 100% (also `QBT_STATS_CAP_GB`, `QBT_STATS_CAP_COUNT`, `QBT_STATS_CAP_DAY`).
- **Ratio goals** (Library tab): a goal for all torrents and one per category, such as 2 for everything and 5 for Linux ISOs. The Library shows each torrent's progress and what it still has to upload. Torrents that reached their goal are listed by size, ready to remove when space is short, and a notification says when torrents reach theirs.
- **Your trackers** (Health tab): torrents, size, upload in the period and all time, download, ratio and buffer for each tracker you follow. Private trackers are followed until you choose your own with *Choose trackers…*.
- **Ships at sea** (a little joke in an active torrent's details): the peers connected right now, grouped by the flag they sail under, as 🛡 shielded ships (a known VPN), 🏠 home ships (a home or mobile provider) or 🚢 freighters (a server or seedbox).
- **Emoji mode** (Settings › Extras, off by default): 🛡 for VPNs, 🚢 for servers and seedboxes and 🏠 for home connections, next to peers and providers.
- **ⓘ for BitTorrent apps** (Peers › Peer software and the details): what each app is, the systems it runs on, its newest version, whether it's free or has ads, whether it's open source, and where to download it. The list is built in, so it sends no web requests.
- **`/metrics`** for Prometheus, Grafana and Home Assistant: speeds, connected peers, totals, disk space and the data cap, in Prometheus' text format. Not tested with a real Prometheus, Grafana or Home Assistant yet: reports are welcome.
- **Export**: every table has a *CSV* button, for Excel, Numbers or Google Sheets, with the numbers behind sizes and times in extra columns. *Show as table* under the charts makes them exportable too. The settings have *Download a backup* of all statistics.

### Fixed

- **The world map** ranks a country by upload, download, new connections and blocked attempts when you point at it. Before, it only showed the rank of what the map was colored by.
- **The settings window** no longer scrolls sideways (the date format menu was wider than the window); it's also a bit wider now, and the backup button has room above its explanation.

## 0.3.1

Released December 4, 2026.

### New

- **Update with Claude Code**: ask *"Update qbt-stats"*. Claude compares your version with the newest release and updates it with the installer, Homebrew or Docker, keeping your statistics and settings.

### Fixed

- **Installing on Windows** stopped with *Access is denied* (*Zugriff verweigert*) on computers where only administrators may create a task that starts at login. The installer now adds qbt-stats to your own startup list instead, which needs no administrator rights, and starts it right away. The installation guide now says to right-click the installer and choose *Run as administrator* on Windows, which sets up the scheduled task that also restarts qbt-stats after a crash. Thanks to [@stefanrickenbach1-ship-it](https://github.com/stefanrickenbach1-ship-it) for reporting it.

## 0.3.0

Released December 4, 2026.

### New

- **Settings in the app.** The ⚙︎ button opens them.
  - **Service:** the qBittorrent address and login (with a *Test connection* button), the port, access from other devices, notifications and alerts. Saving restarts qbt-stats, and the page follows it to a new port. API keys and passwords are never shown again.
  - **Display, for each browser:** the theme, speeds in MB/s or Mbit/s (the unit internet plans use), and how dates and times are written. The choices are British (the default), American (Dec 3, 2026, 8:31 PM), a 12- or 24-hour clock with either order, Swiss numbers (1'000'123) with English or Swiss German dates, or the device's own format.
- **Change the settings from your phone or tablet**, if you allow it. Turn on *…and change these settings* on the computer qbt-stats runs on, or set `QBT_STATS_REMOTE_SETTINGS=1`.
  - Other devices at home can then change everything in the settings, blocking included, except who may open and change them.
  - A saved API key or password is never sent to a new qBittorrent address entered on another device; it has to be typed again.
  - Pausing, limiting and removing torrents still only works on that computer.
- **Blocking**, in the settings:
  - **What you can block:** countries, providers, all known VPN services, or single IP addresses. Each choice shows what it received of your upload in the last 30 days, or that it never connected at all.
  - **How it works:** countries, providers and VPNs become an IP filter file for qBittorrent. Single IP addresses go into qBittorrent's own list of banned IPs.
  - **Your own blocklist:** a `.dat` or `.p2p` list qBittorrent already uses is merged, not replaced. The settings show what it blocks, marked *Your list*. **Manage it here** turns its countries into blocks you can unblock one by one; the list file itself is never changed. Unblocking everything gives qBittorrent its own settings back.
  - **VPN recognition:** "All known VPN services" uses the same recognition as the VPN badges, so small or new VPN services still get through. Its list is updated weekly.
- **Alerts** when qBittorrent can't be reached or has no connection for 15 minutes, or is firewalled for an hour, and when it's fine again. Turn them off in the settings or with `QBT_STATS_ALERTS=0`.
- **An ⓘ card for every provider**:
  - who it is: where it's registered, and whether it's a VPN, a data center or a home provider;
  - its size: how many addresses it has;
  - what you exchanged with it: where its peers were, the totals, and its rank among providers;
  - a short note for well-known networks (Starlink, Proton, M247, Hetzner and others).
- **An app icon**: torrent pieces stacking up like a bar chart, with the piece being uploaded on top. Phones and tablets can add the dashboard to the home screen.
- **Pinch and wheel zoom** in a torrent's, country's or provider's details, like on the Overview charts.
- **↺ Back to …** after zooming into a chart, or press Esc.
- A note on the first day that explains why many cards are still empty.

### Changed

- **Shorter provider names**: "CDNEXT Datacamp Limited" is now *Datacamp*, "BANDWIDTH-AS Hydra Communications Ltd" *Hydra Communications*. Networks with the same short name show their AS number.
- **Bar lists give names more room**: the name column is as wide as the longest name needs, up to about half the card, and the bars take the rest.
- **Charts start where recording began**, instead of showing empty days before it. Zooming out stops there, and on the Live tab the *1 week* and *1 month* buttons wait until that much speed is recorded.
- **Dates and numbers are in English** everywhere ("3 Dec", "6,282", 24-hour clock), like the rest of the page, instead of the device's language. Pick another format in the settings.
- **The Live chart's 1-hour view** shows the speed per 10 seconds instead of per minute.
- **A compact header on phones**: tabs and periods in one swipeable row each, the filter and search behind a *Filter* button. The theme and *Customize* moved into the settings.
- **Tables become cards on phones**, with the column headers as sort buttons, so nothing scrolls sideways.
- Controls that do nothing on a tab are hidden there, such as the period on Live and Hall of Fame.
- *Transfer over time* shows bars for up to 120 days or hours, and a line beyond that.
- Tooltips close when you scroll or tap elsewhere, and keyboard focus is clearly outlined.

### Fixed

- **Pinch to zoom** follows your fingers for the whole gesture and draws once per screen frame. Before, it stopped after the first step on iPads and phones, zooming out lagged, and new data only loaded once you paused.
- **The Live chart keeps its last hour after a restart.** The speed samples taken every 1.5 seconds were only kept in memory, so after an update or a reboot the 5-minute view started empty. They are now saved for an hour, about 100 KB.
- The settings no longer open the theme menu by themselves on iPads.
- Australia, Cyprus and Somalia were sometimes named after a small territory that shares their code.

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
