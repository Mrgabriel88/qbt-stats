# qbt-stats

[![latest version](https://img.shields.io/github/v/release/Mrgabriel88/qbt-stats?label=version&color=257de0)](https://github.com/Mrgabriel88/qbt-stats/releases/latest) ![license MIT](https://img.shields.io/badge/license-MIT-338ced) ![macOS · Linux · Windows · Docker](https://img.shields.io/badge/runs_on-macOS_·_Linux_·_Windows_·_Docker-555)

A small background service that records your [qBittorrent](https://www.qbittorrent.org/) traffic and shows it on a local dashboard. It covers daily, weekly, monthly and yearly statistics, a world map of your peers, ISPs and VPNs, and a hall of fame of your best days.

It is one Python file plus one HTML page. It needs no dependencies beyond Python 3.9+, and your data stays on your computer.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/overview-dark.png">
  <img alt="The Overview tab: upload and download for the last 30 days, speeds and records" src="docs/screenshots/overview.png">
</picture>

<table>
  <tr>
    <td width="50%"><img alt="World map of upload by country" src="docs/screenshots/map.png"><br><b>Map</b>: where your upload goes</td>
    <td width="50%"><img alt="Hall of Fame with the top days" src="docs/screenshots/fame.png"><br><b>Hall of Fame</b>: your best days, weeks and months</td>
  </tr>
  <tr>
    <td><img alt="Peers by ISP, connection type and client" src="docs/screenshots/peers.png"><br><b>Peers</b>: ISPs, VPNs and data centers, clients</td>
    <td><img alt="Library of torrents with upload and ratio" src="docs/screenshots/library.png"><br><b>Library</b>: every torrent's upload, ratio and seeding time</td>
  </tr>
  <tr>
    <td><img alt="Health: uptime, disk space and trackers" src="docs/screenshots/health.png"><br><b>Health</b>: uptime, disk space and trackers</td>
    <td><img alt="The Overview tab in dark mode" src="docs/screenshots/overview-dark.png"><br>Light, dark and automatic themes</td>
  </tr>
</table>

<sub>Screenshots show made-up demo data (see <a href="#trying-it-with-demo-data">below</a>).</sub>

## Quick start

1. In qBittorrent, turn on **Tools → Options → Web UI**.
2. Install qbt-stats in one of these ways:

   | How | What to do | Good for |
   |---|---|---|
   | **Double-click** | Download the zip from the [latest release](https://github.com/Mrgabriel88/qbt-stats/releases/latest), unzip it, open **Install qbt-stats** (`.command` on macOS, `.bat` on Windows) | no Terminal needed |
   | **Homebrew** | `brew install mrgabriel88/tap/qbt-stats` then `brew services start qbt-stats` | Mac and Linux users with Homebrew |
   | **Docker** | `docker run -d --name qbt-stats -p 8899:8899 -v qbt-stats-data:/data ghcr.io/mrgabriel88/qbt-stats` | servers and NAS boxes |
   | **Claude Code** | `/plugin install qbt-stats --marketplace Mrgabriel88/qbt-stats`, then ask *"Install qbt-stats"* | letting Claude check and set everything up |
   | **From source** | `git clone https://github.com/Mrgabriel88/qbt-stats.git && cd qbt-stats && python3 install.py` | developers |

3. Open **http://localhost:8899**.
4. **Give it some time.** qbt-stats can only count what happens after it starts, so on the first day most of the
   page is still empty. Live speeds show right away; the charts, map and peers fill in within minutes, as your
   torrents upload; records and the Hall of Fame take a few days. The page updates by itself, and reinstalling
   doesn't speed it up (your data is kept).

Details for each option follow [below](#install).

## Features

- **Overview**: upload, download and ratio for any period (day, week, month, year, all time or custom dates), compared with the period before. Zoom with the mouse wheel or by pinching, or drag across a chart to pick a range.
- **Live**: current speeds, peers and torrents, updated every 2 seconds, and a speed chart from the last 5 minutes back to a year.
- **Map**: an interactive, zoomable world map of where your upload goes. Click a country to see its ISPs, torrents and clients.
- **Peers**: countries, ISPs, home connections vs. VPNs vs. data centers, BitTorrent clients, and how peers found you (tracker, DHT, PeX, incoming).
- **Library**: every torrent with its upload, ratio and seeding time. Sort, search and filter by category, tag or tracker. Pause, resume, set limits or remove torrents (removal asks for confirmation).
- **Health**: uptime, tracker status, blocked IPs, disk space with a fill-up forecast, and wasted data.
- **Hall of Fame**: a recap of all time, a year or a month, which you can share as a picture, and your top days, weeks and months for upload, download, peak speeds, peers and more. It shows the top 10, expandable to the top 100.
- **Peak speeds** are measured every 1.5 seconds and stored to the exact minute.
- **Notifications** (optional): a weekly summary every Monday, a warning before the download disk fills up, and an alert when qBittorrent can't be reached or has no connection for 15 minutes, or is firewalled for an hour.
- **Read-only access from other devices at home**, such as a phone or tablet. Only the computer running qBittorrent can change anything, unless you turn on *…and change these settings* in the settings: then other devices at home can change the settings and blocking too (`QBT_STATS_REMOTE_SETTINGS=1`). Pausing, limiting and removing torrents stays on that computer either way.
- **Several qBittorrent instances** (beta), such as your computer and a seedbox: *＋ Add qBittorrent…* in the picker at the top. *All* adds them up, and each can be looked at on its own. Up to 10. Still new: it has been tested with test setups on macOS, Linux and Docker, but not yet with many real seedboxes and NAS. Please tell us how it goes in the [feedback thread](https://github.com/Mrgabriel88/qbt-stats/issues/14).
- **Ratio goals** per category, with progress in the Library and a notification when torrents reach theirs.
- **Your trackers**: ratio and buffer for the trackers you follow, private ones by default.
- **Data cap**: set a monthly limit in the settings, and a card on the Overview shows what's used and where the month is heading, with warnings at 80% and 100%.
- **Grafana and Home Assistant**: `http://localhost:8899/metrics` has the current speeds, peers, totals, disk space and data cap in Prometheus' format. *Not tested with Prometheus, Grafana or Home Assistant yet; reports are welcome.*
- **Export**: every table downloads as CSV, and the settings offer a backup of all statistics in one file.
- **Settings in the app** (⚙︎ at the top right): the qBittorrent address and login, the port, access from other devices and notifications. For each browser: the theme, MB/s or Mbit/s, and how dates and times are written (British by default, American with AM/PM, Swiss with numbers like 1'000'123, or the device's own format). Saving restarts qbt-stats with the new settings.
- **Blocking** in the settings: block countries, providers or single IP addresses. qbt-stats shows how much of your upload each one received before you confirm, and keeps any blocklist you already use in qBittorrent. See [Blocking peers](#blocking-peers).
- **Made for phones too**: a compact header, tables as cards, and *Add to Home Screen* for an app icon.
- Light, dark and automatic themes, speeds in MB/s or Mbit/s, and a customizable layout.

## Requirements

- qBittorrent with the **Web UI** turned on: *Tools → Options → Web UI*. The default address `http://localhost:8080` works out of the box.
- A way for qbt-stats to sign in to qBittorrent. Pick one:
  - **No login** (easiest): tick **"Bypass authentication for clients on localhost"** in the Web UI options.
  - **API key** (qBittorrent 5.2 or newer): create one under *Options → Web UI → API key*, then run `python3 install.py --api-key`. The installer asks for the key, checks that it works and keeps it in a private settings file. Unlike your password, the key can be replaced at any time, which locks out the old one.
  - **User name and password**: `python3 install.py --qbt-user NAME`. The installer asks for the password.
- Python 3.9 or newer:
  - macOS: included with the Xcode command line tools, or from Homebrew or python.org.
  - Linux: usually preinstalled.
  - Windows: from python.org or the Microsoft Store.

## Install

Whichever way you install, the dashboard starts mostly empty and fills in while qbt-stats runs: see step 4 of the
[Quick start](#quick-start).

### Double-click installer

1. Download `qbt-stats-<version>.zip` from the [latest release](https://github.com/Mrgabriel88/qbt-stats/releases/latest) and unzip it.
2. Open **`Install qbt-stats.command`** (macOS) or **`Install qbt-stats.bat`** (Windows).
   - **Windows:** right-click **`Install qbt-stats.bat`** and choose **Run as administrator**. qbt-stats then
     starts as a scheduled task, which also restarts it if it ever crashes. Without administrator rights it
     still installs: it then starts from your startup list when you log in.
3. A window checks that qBittorrent answers. If qBittorrent asks for a login, the window lets you choose:
   - tick "Bypass authentication for clients on localhost" in qBittorrent;
   - paste an API key;
   - enter your Web UI user name and password.
4. The dashboard opens in your browser when it's done.

To update, click *Update now* in the settings when a new version is out (from 0.5.0 on), or download the new zip and open the installer again; your statistics and settings are kept either way. **`Uninstall qbt-stats`** removes it again.

Python 3.9 or newer must be installed. If it's missing, the installer says so and opens python.org. On Windows, tick *Add python.exe to PATH* when installing Python.

**If macOS says it can't check the file for malicious software:** the installer isn't signed with a paid Apple certificate. Go to **System Settings → Privacy & Security**, scroll down and click **Open Anyway** next to "Install qbt-stats.command". You only need to do this once per file. Windows may show a similar SmartScreen warning: click **More info → Run anyway**.

### With Homebrew

```bash
brew install mrgabriel88/tap/qbt-stats
brew services start qbt-stats
```

Then open **http://localhost:8899**.

- **Updates:** `brew upgrade qbt-stats` gets the new version; Homebrew restarts the service for you.
- **Login and settings:** run `qbt-stats-config --api-key` (or `--qbt-user NAME`, `--port N`, …), then `brew services restart qbt-stats`. See `qbt-stats-config --help`.
- **Log:** `$(brew --prefix)/var/log/qbt-stats.log`.

### With Claude Code

This repository is also a [Claude Code](https://claude.com/claude-code) plugin. Claude checks that qBittorrent's Web UI is reachable, runs the installer, and can update, uninstall or troubleshoot it later.

In Claude Code, run this command:

```
/plugin install qbt-stats --marketplace Mrgabriel88/qbt-stats
```

On Claude Code versions before 2.1.275, use these two steps instead:

```
/plugin marketplace add Mrgabriel88/qbt-stats
/plugin install qbt-stats@qbt-stats
```

Then ask: **"Install qbt-stats"**. Later you can say things like *"update qbt-stats"*, *"set up qbt-stats in Docker"* or *"my iPad can't open the qbt-stats dashboard"*.

**Checking for updates:** the settings have a *Check for updates* button, and the header says *update available* when there's a new version, with the steps for how you installed it. For copies installed with the installer, *Update now* installs it from inside the app: qbt-stats downloads the release from GitHub, checks that the release is signed with the qbt-stats release key and matches its checksums, tries the new version in a test run, backs up the program and your statistics, and goes back to the old version by itself if the new one doesn't start. To try new features before everyone else, turn on *Get beta versions*.

**Updating with Claude Code:** ask *"Update qbt-stats"* (or *"Is there a new version of qbt-stats?"*). Claude compares the version you run with the newest release on GitHub and updates it the way it was installed: the installer, Homebrew or Docker. Your statistics and settings are kept. If the plugin itself is older than the newest release, Claude asks before downloading the release from this repository. To bring the plugin's own instructions up to date too, run `claude plugin marketplace update qbt-stats` and `claude plugin update qbt-stats@qbt-stats` in a terminal, then restart Claude Code.

In the Claude desktop app, the same works in the **Code** tab.

Claude never asks for your qBittorrent password. If the Web UI needs a login, Claude gives you the installer command to run in your own terminal, where the password is entered hidden.

### From source

```bash
git clone https://github.com/Mrgabriel88/qbt-stats.git
cd qbt-stats
python3 install.py
```

Then open **http://localhost:8899**. On Windows, use `py install.py`, best in a terminal opened with **Run as administrator** (see the double-click installer above).

The installer copies the program to your data folder and starts it automatically when you log in:

| | Runs as | Data folder | Log |
|---|---|---|---|
| macOS | launchd agent `local.qbt-stats` | `~/Library/Application Support/qbt-stats` | `~/Library/Logs/qbt-stats.log` |
| Linux | systemd user service `qbt-stats` | `~/.local/share/qbt-stats` | `journalctl --user -u qbt-stats` |
| Windows | scheduled task `qbt-stats` (at logon), or a `qbt-stats` entry in your startup list when Windows allows that task only to administrators | `%LOCALAPPDATA%\qbt-stats` | `qbt-stats.log` in the data folder |

Installer options:

| Option | |
|---|---|
| `--qbt-url URL` | qBittorrent Web UI address (default `http://localhost:8080`) |
| `--api-key` | sign in with a qBittorrent API key; you're asked for it, and it isn't shown |
| `--qbt-user NAME` | sign in with a user name; you're asked for the password |
| `--no-login` | forget a saved API key or password |
| `--port N` | dashboard port (default `8899`) |
| `--no-lan` / `--lan` | only this computer can open the dashboard / other devices at home may read it (default) |
| `--no-notify` / `--notify` | turn the weekly summary and low-disk notifications off / on |

The installer saves these settings in `settings.json` in the data folder, readable only by you.

To update, run `git pull` and then `python3 install.py` again. Your statistics and settings are kept. Only the options you give again are changed.

To uninstall, run `python3 install.py --uninstall`. Add `--purge` to also delete the statistics.

### Linux notes

- Notifications use `notify-send` (package `libnotify-bin` or `libnotify`).
- On a headless server with `qbittorrent-nox`, run `sudo loginctl enable-linger $USER` so the service keeps running after you log out.

### With Docker

A ready-made image for amd64 and arm64 (Raspberry Pi and many NAS boxes) is at `ghcr.io/mrgabriel88/qbt-stats`.

The easiest way is with [`docker-compose.yml`](docker-compose.yml): download it, adjust it, then run `docker compose up -d`. Without Compose:

```bash
docker run -d --name qbt-stats --restart unless-stopped -p 8899:8899 \
  -v qbt-stats-data:/data -e TZ=Europe/Berlin \
  -e QBT_URL=http://host.docker.internal:8080 --add-host host.docker.internal:host-gateway \
  ghcr.io/mrgabriel88/qbt-stats:latest
```

Check these settings first:

- **`QBT_URL`**: `http://host.docker.internal:8080` when qBittorrent runs on the same computer. If qBittorrent is in the same Compose file, use its service name instead, e.g. `http://qbittorrent:8080`.
- **Login**: qBittorrent sees the container as another computer. Do one of these:
  - Set `QBT_API_KEY` (qBittorrent 5.2+).
  - Tick *Bypass authentication for clients in whitelisted IP subnets* and add your Docker network (e.g. `172.16.0.0/12`).
  - Set `QBT_USER` and `QBT_PASS`.
- **`TZ`**: your time zone, so days and weeks start at your midnight.
- **Disk statistics** (optional): mount qBittorrent's download folder read-only, at the same path qBittorrent uses.
- **`QBT_STATS_HOSTNAME`** (optional): the machine's name, so other devices can open `http://<name>.local:8899`.

The statistics are kept in the `qbt-stats-data` volume. To update, run `docker compose pull && docker compose up -d`. Tags `latest`, `0.5` and `0.5.1` are available (older versions too, e.g. `0.4.0`), and `beta` for test versions of the next release.

In Docker, the dashboard is **read-only** by default: inside a container, every browser looks like another device. To pause, limit and remove torrents from the page, set `QBT_STATS_ACT_FROM` to the IP addresses that may do so.

On Docker Desktop, every visitor shows up with the same address. Allowing that address allows everyone on your network.

Notifications and the qBittorrent start time aren't available in Docker.

### Without installing

You can also run it directly: `python3 qbt_stats.py`. It is configured with the environment variables listed at the top of [`qbt_stats.py`](qbt_stats.py).

## Port 8899

The dashboard uses port **8899**, which is free on most computers.

- IANA registered 8899 in 2008 for *ospf-lite*, an experimental routing protocol that home computers don't run.
- On **QNAP NAS** boxes, the Real-Time Remote Replication (RTRR) service also uses 8899.

The installer checks the port first. If another program uses it, choose another one in the settings, or with e.g. `python3 install.py --port 8900`. In Docker, change the left number in `ports:`.

## Opening it from other devices

By default, phones, tablets and other computers on your home network can **read** the dashboard. They open it at `http://<computer-name>.local:8899` or `http://<computer-ip>:8899`.

The computer's name also works without an ending and with the endings home routers use: `.lan`, `.home`, `.home.arpa`, `.internal` and `.localdomain` (e.g. `http://mac-studio.lan:8899`). For any other name, such as one from a reverse proxy, add it under ⚙︎ → *Other names*, or with `QBT_STATS_HOSTS=qbt.example.home,nas`. A name you add works with any port, so also behind a proxy on port 80 or 443. qbt-stats then sees the proxy's address instead of the visitor's, so everyone who reaches the proxy counts as a device at home: don't open it to the internet without a login in the proxy.

They can't pause, limit or remove torrents, or change settings. Those controls are hidden and the server refuses them.

To put it on a phone's home screen like an app: in Safari, tap Share → *Add to Home Screen*; in Chrome, ⋮ → *Add to Home screen*.

The server only answers to IP addresses and `.local` names from your own network, and refuses other host names. To turn this off, untick *Other devices at home may open it* in the settings, or use `--no-lan`.

If another device can't connect, allow incoming connections for Python in the firewall:

- **macOS**: System Settings → Network → Firewall → Options.
- **Windows**: Windows Defender Firewall.

## Blocking peers

In the settings (⚙︎), under **Blocking**, you can block:

- **Countries and providers.** qbt-stats writes their address ranges, from its ISP database, into an IP filter file in its data folder and tells qBittorrent to use it. The file is rebuilt when the ISP database updates each week.
- **All known VPN services**, with one switch. These are the peers the dashboard marks as a VPN: addresses on the [X4BNet](https://github.com/X4BNet/lists_vpn) VPN list, and providers named like a VPN service. Small or new VPN services aren't recognized.
- **Single IP addresses.** These go into qBittorrent's own list of banned IPs (*Options → Connection → Manually banned IP addresses*), next to any already there.

If qBittorrent already uses an IP filter file (a blocklist in `.dat` or `.p2p` format), its ranges are copied into the file qbt-stats writes, so they keep working. Remove all blocks and qBittorrent gets its own file and setting back. Lists in `.p2b` format can't be merged; use a `.dat` or `.p2p` version.

The settings show what that list blocks, marked *Your list*. To unblock its entries one by one, press **Manage it here**: the countries in the list become blocks made in qbt-stats, and their ranges then come from qbt-stats' ISP database instead of the list. Other entries stay as they are, and the list file itself is never changed.

Good to know:

- A country is where each network is registered, so peers using a VPN show up where the VPN is.
- Every block costs upload. The settings show what each country or provider received of yours in the last 30 days.
- Countries and providers only work when qBittorrent runs on the same computer as qbt-stats, outside Docker, because qBittorrent has to read the filter file. Single IP addresses always work.
- Blocking only works from the computer qbt-stats runs on, unless other devices may change the settings (*…and change these settings*).

## Privacy

- Peer IP addresses never leave your computer.
  - ISP, VPN and country lookups use offline databases, downloaded once a week into the data folder.
  - These are [iptoasn.com](https://iptoasn.com/) (ISP), and [X4BNet/lists_vpn](https://github.com/X4BNet/lists_vpn) (VPN and data center ranges).
- Once a day, qbt-stats asks GitHub's API for the newest qbt-stats release, to show *update available*. Only that request is made, with nothing about you or your torrents in it. Turn it off in the settings or with `QBT_STATS_UPDATE_CHECK=0`; the *Check for updates* button in the settings still works. *Update now* downloads the release from github.com, only when you click it. With *Get beta versions* on, the daily request asks for the list of recent releases instead, to find betas too.
- Nothing else is downloaded, and there is no telemetry.
- All statistics are kept in one SQLite file, `stats.db`, in the data folder.

## What's stored, and for how long

Everything is in the data folder (see the table under [From source](#from-source); `/data` in Docker):

| File | What's in it |
|---|---|
| `stats.db` | all statistics, in one SQLite file: usually a few MB, a few tens of MB after years with many torrents |
| `stats-2.db`, `stats-3.db`, … and `instances.json` | with several qBittorrent instances: each added one's statistics, and their addresses and logins (readable only by you) |
| `deleted/` | the statistics of qBittorrent instances you deleted, kept here until you remove the folder yourself |
| `settings.json` | your settings and the qBittorrent login, readable only by you |
| `asn.db`, `vpn-ipv4.txt`, `datacenter-ipv4.txt` | the offline ISP and VPN lists, refreshed weekly |
| `update/` | the previous version, kept by *Update now* so it can go back if the new one doesn't start |

How long each kind of data is kept:

| | Kept |
|---|---|
| Upload and download per torrent, country, ISP, client and tracker (per hour and per day) | forever |
| Average and peak speed per hour, peers, uptime, disk space | forever |
| Speed per minute (the zoomed-in speed chart) | 35 days |
| Every speed sample, 1.5 seconds apart (the Live chart's last hour) | 1 hour |
| Torrents you've removed from qBittorrent | their traffic forever; the torrent itself leaves the list after an hour |

Nothing is ever sent anywhere (see [Privacy](#privacy)).

**Backups:** ⚙︎ → *Download a backup* saves a consistent copy of `stats.db`, also while qbt-stats is running. To restore it, stop qbt-stats, put the file in the data folder as `stats.db`, and start it again. Copying `stats.db` itself while qbt-stats runs can give a broken copy.

## Slow hardware (Raspberry Pi, NAS)

qbt-stats asks qBittorrent for three things, at these intervals:

| Setting | Default | What it does |
|---|---|---|
| `QBT_STATS_SPEED_EVERY` | `1.5` s | the current speed: one tiny request, for the Live chart |
| `QBT_STATS_PEERS_EVERY` | `10` s | the connected peers: only what changed since the last time |
| `QBT_STATS_INTERVAL` | `30` s | the torrent list and traffic per torrent |

On a small machine with thousands of torrents, raising them takes load off both qBittorrent and qbt-stats, for example `QBT_STATS_SPEED_EVERY=5`, `QBT_STATS_PEERS_EVERY=30` and `QBT_STATS_INTERVAL=60`. The totals stay exact: traffic is counted from qBittorrent's own counters, so a longer interval only makes the charts less fine-grained.

Set them as environment variables (`-e` in Docker), or add them to `settings.json` in the data folder, e.g. `"QBT_STATS_INTERVAL": 60`, and restart qbt-stats.

## Troubleshooting

| What you see | What to do |
|---|---|
| The dashboard is empty, or shows only a few minutes | That's normal on the first day: statistics build up while qBittorrent runs. Reload the page after an hour or so. |
| *qBittorrent rejected the user name or password* (HTTP 401/403) | Check the user name and password, or the API key, in ⚙︎ → Settings. qbt-stats tries a wrong password only once and then waits for you to change it, so it doesn't get you banned. |
| *qBittorrent has blocked this computer for a while* | After too many wrong passwords qBittorrent bans the address for a while (*Options → Web UI → Ban client after consecutive failures*). Wait for the ban to end, or restart qBittorrent, then enter the right login. |
| *Can't reach qBittorrent* | Check that the Web UI is on (*Options → Web UI*) and that `QBT_URL` has the right address and port. Open that address in a browser on the same machine. |
| In Docker, qBittorrent can't be reached | Inside a container, `localhost` is the container itself. Use `http://host.docker.internal:8080` with `--add-host host.docker.internal:host-gateway` (as in the example above), the Compose service name, or run qbt-stats with `--network host` and `http://localhost:8080`. |
| In Docker, the login fails although it's right | qBittorrent sees the container as another computer, so *Bypass authentication for clients on localhost* doesn't apply. Use an API key, a user name and password, or add the Docker network to the whitelisted subnets. |
| Another device can't open the dashboard | See [Opening it from other devices](#opening-it-from-other-devices): the firewall, or *Other devices at home may open it* in the settings. |
| Something else | Look at the log: `~/Library/Logs/qbt-stats.log` on macOS, `journalctl --user -u qbt-stats` on Linux, `qbt-stats.log` in the data folder on Windows, `docker logs qbt-stats` in Docker. Then [open an issue](https://github.com/Mrgabriel88/qbt-stats/issues) with the lines around the error (they contain no passwords). |

## Platform status

The project was developed and is used daily on **macOS**.

GitHub Actions tests every change on real machines:
- **Linux, macOS and Windows:** the service starts, answers and guards itself.
- **Windows:** the installer sets up the scheduled task (or the startup-list entry) and removes it again.
- **Docker:** the image builds and starts.

Notifications on Linux and Windows haven't been tested yet, and neither has `/metrics` with a real Prometheus, Grafana or Home Assistant. Bug reports are welcome.

## Trying it with demo data

To look around without qBittorrent, or to make screenshots, generate made-up statistics and run the dashboard on them:

```bash
python3 scripts/demo_data.py /tmp/qbt-demo
python3 scripts/fake_qbittorrent.py /tmp/qbt-demo &    # a pretend qBittorrent for the Live tab
QBT_STATS_DIR=/tmp/qbt-demo QBT_STATS_PORT=8897 QBT_URL=http://127.0.0.1:18080 QBT_STATS_NOTIFY=0 python3 qbt_stats.py
```

Then open http://localhost:8897. All torrents in it are freely shareable files, such as Linux images and open movies, and all traffic is invented. Dates and numbers are in British English (24-hour clock); add `?lang=en-US` or another language to the address (e.g. `http://localhost:8897/?lang=de-CH`) to show them differently.

## Roadmap

Planned, roughly in this order. 👍 an issue to show it matters to you.

- **Several qBittorrent instances in one dashboard**, such as a home computer and a seedbox, and maybe other BitTorrent apps too ([#6](https://github.com/Mrgabriel88/qbt-stats/issues/6)): an *All* view that adds them up, and each one on its own. Up to 10 at the same time, the most the database library Python uses can open together. Your existing statistics stay as they are. **In 0.6.0, marked beta**: tell us how it goes in the [feedback thread](https://github.com/Mrgabriel88/qbt-stats/issues/14).
- **Share limits**: set qBittorrent's ratio limit per torrent, or from your ratio goals per category ([#7](https://github.com/Mrgabriel88/qbt-stats/issues/7)).
- **Notifications on your phone** through ntfy, Telegram or Discord: alerts, data cap warnings and the weekly summary when you're away from the computer.
- **Search as a filter for the whole dashboard**: type part of a name, and the charts, totals, map and Hall of Fame show only the matching torrents, like choosing a category does today. Pick one torrent, and every tab follows it: its live speed and peers, its countries on the map, its providers and apps, its best days.

Ideas and requests are welcome as [issues](https://github.com/Mrgabriel88/qbt-stats/issues).

## Contributing

Bug reports, Windows and Linux test results, and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits

- Map: [Natural Earth](https://www.naturalearthdata.com/) 1:50m countries (public domain), converted with [`scripts/build_world.py`](scripts/build_world.py).
- ISP data: [iptoasn.com](https://iptoasn.com/) (public domain / PDDL).
- VPN and data center ranges: [X4BNet/lists_vpn](https://github.com/X4BNet/lists_vpn).

## License

[MIT](LICENSE)
