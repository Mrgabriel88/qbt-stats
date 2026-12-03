# qbt-stats

![version 0.1](https://img.shields.io/badge/version-0.1-257de0) ![license MIT](https://img.shields.io/badge/license-MIT-338ced) ![macOS · Linux · Windows · Docker](https://img.shields.io/badge/runs_on-macOS_·_Linux_·_Windows_·_Docker-555)

A small background service that records your [qBittorrent](https://www.qbittorrent.org/) traffic and shows it on a local dashboard. It covers daily, weekly, monthly and yearly statistics, a world map of your peers, ISPs and VPNs, and a hall of fame of your best days.

It is one Python file plus one HTML page. It needs no dependencies beyond Python 3.9+, and your data stays on your computer.

## Quick start

1. In qBittorrent, turn on **Tools → Options → Web UI**.
2. Install qbt-stats in one of these ways:

   | How | Command | Good for |
   |---|---|---|
   | **Claude Code** | `/plugin install qbt-stats --marketplace Mrgabriel88/qbt-stats`, then ask *"Install qbt-stats"* | letting Claude check and set everything up |
   | **Installer** | `git clone https://github.com/Mrgabriel88/qbt-stats.git && cd qbt-stats && python3 install.py` | macOS, Linux, Windows desktops |
   | **Docker** | `git clone https://github.com/Mrgabriel88/qbt-stats.git && cd qbt-stats && docker compose up -d --build` | servers and NAS boxes |

3. Open **http://localhost:8899**.

Details for each option follow [below](#install).

## Features

- **Overview**: upload, download and ratio for any period (day, week, month, year, all time or custom dates), compared with the period before. Drag across a chart to zoom in.
- **Live**: current speeds, peers and torrents, updated every 2 seconds.
- **Map**: an interactive, zoomable world map of where your upload goes. Click a country to see its ISPs, torrents and clients.
- **Peers**: countries, ISPs, home connections vs. VPNs vs. data centers, BitTorrent clients, and how peers found you (tracker, DHT, PeX, incoming).
- **Library**: every torrent with its upload, ratio and seeding time. Sort, search and filter by category, tag or tracker. Pause, resume, set limits or remove torrents (removal asks for confirmation).
- **Health**: uptime, tracker status, blocked IPs, disk space with a fill-up forecast, and wasted data.
- **Hall of Fame**: your top days, weeks and months for upload, download, peak speeds, peers and more. It shows the top 10, expandable to the top 100.
- **Peak speeds** are measured every 1.5 seconds and stored to the exact minute.
- **Notifications** (optional): a weekly summary every Monday, and a warning before the download disk fills up.
- **Read-only access from other devices at home**, such as a phone or tablet. Only the computer running qBittorrent can change anything.
- Light, dark and automatic themes, and a customizable layout.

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

There are three ways to install it: let Claude Code do it, use the installer yourself, or run it in Docker.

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

In the Claude desktop app, the same works in the **Code** tab.

Claude never asks for your qBittorrent password. If the Web UI needs a login, Claude gives you the installer command to run in your own terminal, where the password is entered hidden.

### With the installer

```bash
git clone https://github.com/Mrgabriel88/qbt-stats.git
cd qbt-stats
python3 install.py
```

Then open **http://localhost:8899**. On Windows, use `py install.py`.

The installer copies the program to your data folder and starts it automatically when you log in:

| | Runs as | Data folder | Log |
|---|---|---|---|
| macOS | launchd agent `local.qbt-stats` | `~/Library/Application Support/qbt-stats` | `~/Library/Logs/qbt-stats.log` |
| Linux | systemd user service `qbt-stats` | `~/.local/share/qbt-stats` | `journalctl --user -u qbt-stats` |
| Windows | scheduled task `qbt-stats` (at logon) | `%LOCALAPPDATA%\qbt-stats` | `qbt-stats.log` in the data folder |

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

```bash
git clone https://github.com/Mrgabriel88/qbt-stats.git
cd qbt-stats
docker compose up -d --build
```

Before starting it, open [`docker-compose.yml`](docker-compose.yml) and check these settings:

- **`QBT_URL`**: `http://host.docker.internal:8080` when qBittorrent runs on the same computer. If qBittorrent is in the same Compose file, use its service name instead, e.g. `http://qbittorrent:8080`.
- **Login**: qBittorrent sees the container as another computer. Do one of these:
  - Set `QBT_API_KEY` (qBittorrent 5.2+).
  - Tick *Bypass authentication for clients in whitelisted IP subnets* and add your Docker network (e.g. `172.16.0.0/12`).
  - Set `QBT_USER` and `QBT_PASS`.
- **`TZ`**: your time zone, so days and weeks start at your midnight.
- **Disk statistics** (optional): mount qBittorrent's download folder read-only, at the same path qBittorrent uses.
- **`QBT_STATS_HOSTNAME`** (optional): the machine's name, so other devices can open `http://<name>.local:8899`.

The statistics are kept in the `qbt-stats-data` volume. To update, run `git pull`, then `docker compose up -d --build`.

In Docker, the dashboard is **read-only** by default: inside a container, every browser looks like another device. To pause, limit and remove torrents from the page, set `QBT_STATS_ACT_FROM` to the IP addresses that may do so.

On Docker Desktop, every visitor shows up with the same address. Allowing that address allows everyone on your network.

Notifications and the qBittorrent start time aren't available in Docker.

### Without installing

You can also run it directly: `python3 qbt_stats.py`. It is configured with the environment variables listed at the top of [`qbt_stats.py`](qbt_stats.py).

## Port 8899

The dashboard uses port **8899**, which is free on most computers.

- IANA registered 8899 in 2008 for *ospf-lite*, an experimental routing protocol that home computers don't run.
- On **QNAP NAS** boxes, the Real-Time Remote Replication (RTRR) service also uses 8899.

The installer checks the port first. If another program uses it, choose another one, e.g. `python3 install.py --port 8900`. In Docker, change the left number in `ports:`.

## Opening it from other devices

By default, phones, tablets and other computers on your home network can **read** the dashboard. They open it at `http://<computer-name>.local:8899` or `http://<computer-ip>:8899`.

They can't pause, limit or remove torrents. Those controls are hidden and the server refuses them.

The server only answers to IP addresses and `.local` names from your own network, and refuses other host names. Use `--no-lan` to turn this off.

If another device can't connect, allow incoming connections for Python in the firewall:

- **macOS**: System Settings → Network → Firewall → Options.
- **Windows**: Windows Defender Firewall.

## Privacy

- Peer IP addresses never leave your computer.
  - ISP, VPN and country lookups use offline databases, downloaded once a week into the data folder.
  - These are [iptoasn.com](https://iptoasn.com/) (ISP), and [X4BNet/lists_vpn](https://github.com/X4BNet/lists_vpn) (VPN and data center ranges).
- Nothing else is downloaded, and there is no telemetry.
- All statistics are kept in one SQLite file, `stats.db`, in the data folder.

## Platform status

The project was developed and tested on **macOS**.

Linux, Windows and Docker support has been written but not yet tested on those systems. That covers the installer, notifications, disk space and the process start time on Linux and Windows, and the Docker image. Bug reports are welcome.

## Credits

- Map: [Natural Earth](https://www.naturalearthdata.com/) 1:50m countries (public domain), converted with [`scripts/build_world.py`](scripts/build_world.py).
- ISP data: [iptoasn.com](https://iptoasn.com/) (public domain / PDDL).
- VPN and data center ranges: [X4BNet/lists_vpn](https://github.com/X4BNet/lists_vpn).

## License

[MIT](LICENSE)
