# qbt-stats

A small background service that records your [qBittorrent](https://www.qbittorrent.org/) traffic and shows it on a local dashboard. It covers daily, weekly, monthly and yearly statistics, a world map of your peers, ISPs and VPNs, and a hall of fame of your best days.

It is one Python file plus one HTML page. It needs no dependencies beyond Python 3.9+, and your data stays on your computer.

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
  - Easiest: tick **"Bypass authentication for clients on localhost"**.
  - Otherwise, pass `--qbt-user` to the installer and it will ask for the password.
- Python 3.9 or newer:
  - macOS: included with the Xcode command line tools, or from Homebrew or python.org.
  - Linux: usually preinstalled.
  - Windows: from python.org or the Microsoft Store.

## Install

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
| `--qbt-user NAME` | Web UI login, if it asks for one from this computer; the password is prompted for |
| `--port N` | dashboard port (default `8899`) |
| `--no-lan` | only this computer can open the dashboard |
| `--no-notify` | no weekly summary or low-disk notifications |

To update, run `git pull` and then `python3 install.py` again. Your statistics are kept.

To uninstall, run `python3 install.py --uninstall`. Add `--purge` to also delete the statistics.

You can also run it without installing: `python3 qbt_stats.py`. It is configured with the environment variables listed at the top of [`qbt_stats.py`](qbt_stats.py).

### Linux notes

- Notifications use `notify-send` (package `libnotify-bin` or `libnotify`).
- On a headless server with `qbittorrent-nox`, run `sudo loginctl enable-linger $USER` so the service keeps running after you log out.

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

Linux and Windows support (installer, notifications, disk space, process start time) is written but has not been tested on those systems yet. Bug reports are welcome.

## Credits

- Map: [Natural Earth](https://www.naturalearthdata.com/) 1:50m countries (public domain), converted with [`scripts/build_world.py`](scripts/build_world.py).
- ISP data: [iptoasn.com](https://iptoasn.com/) (public domain / PDDL).
- VPN and data center ranges: [X4BNet/lists_vpn](https://github.com/X4BNet/lists_vpn).

## License

[MIT](LICENSE)
