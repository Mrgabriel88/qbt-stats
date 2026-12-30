# Changelog

## Unreleased

### Fixed

- **Several instances on one disk**: *All* counts its free space once, also in the chart and the forecast. Before, two instances on the same disk showed twice the free space. qbt-stats notices by itself that the disk is the same, because both always have the same free space, also with Docker or a NAS.
- **Used disk space in *All*** could be a negative percentage when only some of the disks say how big they are. Now it's left out then.
- **Several tabs or devices at once**: when many requests came at the same moment, some were refused.
- ***Check for updates* right after a start** could say there was no new version, because qbt-stats' own check was still running.

## 0.6.1

Bug fixes, above all for qBittorrent 5.2 and newer: share limits work there again, and a wrong password no longer gets the computer blocked. There are also links and more notes on the ISP cards.

### New

- **More about each ISP**: its ⓘ card has links to bgp.tools, PeeringDB and Hurricane Electric, which show more about the network. Nothing is looked up until you click one.
- **Notes for 140 more ISPs**, such as AT&T, BT, Orange, Telia, SoftBank, Telmex, Cloudflare and Google, and for satellite, university and Freifunk networks: a sentence on who they are, at the bottom of the ⓘ card.

### Fixed

- **Share limits with qBittorrent 5.2 and newer**: *Share limit…* and *Use my ratio goals as qBittorrent's limit* failed there, because these versions ask for more details. What a torrent does at its limit, if you chose that in qBittorrent, stays as it is.
- **A wrong password with qBittorrent 5.2 and newer** is tried only once again. These versions refuse it in a new way, so qbt-stats kept trying until qBittorrent blocked the computer.
- **The same torrent in several instances**: in *All*, pausing, limiting or removing it now goes to the instance whose row you see, and *Remove* says which one that is. Before, it could go to the other one.
- **Fast downloads count**: what a torrent moved before qbt-stats first saw it was left out, so one that finished within 30 seconds counted as nothing, also for the data cap.
- **A saved login stays with its address**: another device allowed to change the settings could point qbt-stats at a new address without entering the API key or password again, and the saved one was then sent there.
- **Trackers that don't work, with qBittorrent 5.2 and newer**: *Tracker error* and *Unreachable*, which these versions tell apart, count as failing and show in red. Before, they were in neither *ok* nor *failing*.
- **One slow instance no longer holds up the others**: while a seedbox didn't answer, the other instances were checked only every 30 seconds or more.
- **Ratio goals can be saved while an instance is offline**, also as qBittorrent's limits. The offline one gets its limits (or gives them back) as soon as it answers, and the page says which one that is.
- **No false *Ratio goal reached***: after changing a goal, torrents in a second instance that were already past it were announced as if they had just reached it.
- **Reverse proxies on port 80 or 443** (addresses without a port) were refused, also with their name under *Other names*.
- **The Hall of Fame's weeks around New Year**: 28 December to 3 January counts as one week, not as two.
- **Free disk space in *All*** no longer drops by a whole disk when one instance has no reading for an hour; its last one counts.
- **Seeding time of the period** no longer includes the whole first day: *24 h* could show up to 47 hours.
- **Charts in *All* show today right after midnight**, not only from around 3:00.
- **No error reports in the log** when a browser tab is closed while the page loads.
- **A quick start on every network**: on a Mac whose network didn't answer a lookup of the computer's name, the page could take over a minute to open after qbt-stats started. The name isn't looked up anymore.
- **Links in an ⓘ card** (such as an app's download page) can be clicked and tapped, also on an iPad. Before, the click went through the card to what was underneath.
- **Release notes in the app**: the paragraph at the top no longer shows with a bullet, as if it were one of the changes.
- **A quieter log while qBittorrent can't be reached**: the same error is written once, then once an hour with how often it happened, and one line when it works again. Before, it wrote a line every 30 seconds, hundreds a day.

## 0.6.0

Several qBittorrent instances in one dashboard, your own emoji for each torrent, share limits from qbt-stats, sizes in KiB and more. The first time it starts, it keeps a copy of your statistics as they were (in the `update` folder of the data folder), and going back to 0.5.1 works on the same data.

> **Several qBittorrent instances is still new.** It has been tested on macOS, Linux (ARM64 and x86-64) and Docker, with test setups rather than many real ones, so it's marked *beta* in the app. With one qBittorrent, nothing changes. If you add a seedbox or a NAS, please tell us how it goes in the [feedback thread](https://github.com/Mrgabriel88/qbt-stats/issues/14).

### New

- **Several qBittorrent instances in one dashboard** (beta), such as your computer and a seedbox or a NAS: choose *＋ Add qBittorrent…* in the picker at the top. ([#6](https://github.com/Mrgabriel88/qbt-stats/issues/6))
  - *All* adds them up: totals, charts, the map, peers, the Library and the Hall of Fame. Each one can also be looked at on its own.
  - Each records into its own file next to `stats.db`, which stays as it is. Up to 10 at the same time.
  - Logins: none, user name and password, or an API key, also behind a reverse proxy with a path and its own password. A wrong password is tried only once, so qBittorrent doesn't ban you.
  - Rename an instance right in the header, and give it a colour. Removing one keeps its statistics in *All*; deleting them asks for its name first, and moves the file to `deleted/` instead of erasing it.
  - A seedbox's free disk space comes from qBittorrent itself.
  - Pausing, limits and removing go to the qBittorrent that has the torrent. Ratio goals, share limits and chosen emoji count for all of them.
  - Since it has been tested on few real setups, the first start of 0.6 says so once, and *Settings → qBittorrent instances* says it too, with *Add or manage…* and the feedback thread.
- **Choose a torrent's emoji** in emoji mode: right-click a torrent's name (press and hold on a phone), or *Emoji…* in its details, and pick 📺 🎬 🎵 🎧 🎙 📖 🎮 🍥 🐧 💿 📷 or *Automatic*. ([#17](https://github.com/Mrgabriel88/qbt-stats/issues/17))
  - *For every torrent in …* chooses for a whole category, e.g. 🎬 for all of *radarr*. A torrent's own choice wins over its category's, in every instance.
  - Kept in the data folder (`library.json`), so every device shows the same. Devices that can only look may change it too: it only changes how the page looks.
  - New: 🎙 podcasts and 📷 photos, also guessed from the category.
- **Share limits from qbt-stats**: *Share limit…* next to *Upload limit…*, for selected torrents and in a torrent's details. Choose qBittorrent's global limit, no limit, or a ratio of your own. The dialog says what qBittorrent does when a torrent reaches it (stop it, remove it, or remove it with its files), as set in that torrent's qBittorrent.
- **Ratio goals as qBittorrent's limits**: in *Set goals…*, *Use my ratio goals as qBittorrent's limit* gives each torrent its goal as its share limit, also new torrents later, in every qBittorrent. Off unless you turn it on, and turning it on or off first lists the torrents that change. Limits you set yourself, here or in qBittorrent, stay as they are; turning it off gives the others back to qBittorrent's global limit.
- **A country's top ISPs, by upload, download or both**: in a country's details, a menu next to *Top ISPs* sorts them like the Hall of Fame's lists. *Both* shows each provider's upload and download side by side in its bar. The choice is kept per browser.
- **Sizes in KiB, MiB, GiB** like qBittorrent, if you like: *Settings → Display → Sizes in*. The same amounts, only named differently; KB, MB, GB stays the default. The data cap stays in GB as providers count them.
- **Your router's names work**: other devices can open the dashboard by the computer's name without an ending, or with `.lan`, `.home`, `.home.arpa`, `.internal` or `.localdomain`, not only `.local`. Other names, such as a reverse proxy's, can be added in the settings (*Other names*, or `QBT_STATS_HOSTS`).

### Changed

- **The code is split into modules**: `qbt_stats.py` still starts qbt-stats and lists every setting, and the service itself is now in the `qbtstats/` folder, one module per job (recording, database, the combined view, updates, the signature check, the web server …). Nothing changes in how it works or how it's installed; updating from 0.5.1 and 0.6.0-beta.1 is tested.
- **A copy of the statistics before a new version**: the first time a new version series starts (0.6, 0.7 …), `stats.db` is copied to the `update` folder first, also when updating with git, Docker or Homebrew.
- **Fewer requests while qBittorrent is away**: the speed check, normally every 1.5 seconds, waits longer each time qBittorrent doesn't answer (5, 10, 30, then 60 seconds), and is back to normal as soon as it answers.
- **Easier to read release notes** in *Settings → Updates*: what's new comes as **New**, **Changed** and **Fixed** lists, one line per change, and a click opens its details. Long lists show the first 5 with *Show more*.
- **Trend arrows in emoji mode**: ↗️, ↘️ and ➡️ instead of ▲ and ▼ for the comparisons with the period before.
- **Busiest times is always filled in**: for periods shorter than a week (such as 24 h), it shows all recorded time instead of black blocks, and its subtitle says so. The rest of the page still follows the period.
- **README**: troubleshooting, what's stored and for how long, and settings for slow hardware.

### Fixed

- **Long release notes were cut off** after 4,000 characters in the settings; they're now shown in full.

## 0.6.0-beta.1

A test version of 0.6.0, for those with *Get beta versions* on. The first time it starts, it keeps a copy of your statistics as they were (in the `update` folder of the data folder), and going back to 0.5.1 works on the same data. The clearer release notes, the emoji trend arrows and the fix for long notes were finished before the beta and are stable; the rest is what the beta tests. Please tell us how it goes in the [feedback thread](https://github.com/Mrgabriel88/qbt-stats/issues/14).

### New

- **Several qBittorrents in one dashboard** (beta), such as your computer and a seedbox or a NAS: choose *＋ Add qBittorrent…* in the picker at the top. ([#6](https://github.com/Mrgabriel88/qbt-stats/issues/6))
  - *All* adds them up: totals, charts, the map, peers, the Library and the Hall of Fame. Each one can also be looked at on its own.
  - Each records into its own file next to `stats.db`, which stays as it is. Up to 10 at the same time.
  - Logins: none, user name and password, or an API key, also behind a reverse proxy with a path and its own password. A wrong password is tried only once, so qBittorrent doesn't ban you.
  - Rename an instance right in the header, and give it a colour. Removing one keeps its statistics in *All*; deleting them asks for its name first, and moves the file to `deleted/` instead of erasing it.
  - A seedbox's free disk space comes from qBittorrent itself.
- **Your router's names work**: other devices can open the dashboard by the computer's name without an ending, or with `.lan`, `.home`, `.home.arpa`, `.internal` or `.localdomain`, not only `.local`. Other names, such as a reverse proxy's, can be added in the settings (*Other names*, or `QBT_STATS_HOSTS`).

### Changed

- **Fewer requests while qBittorrent is away**: the speed check, normally every 1.5 seconds, waits longer each time qBittorrent doesn't answer (5, 10, 30, then 60 seconds), and is back to normal as soon as it answers.
- **A copy of the statistics before a new version**: the first time a new version series starts (0.6, 0.7 …), `stats.db` is copied to the `update` folder first, also when updating with git, Docker or Homebrew.
- **README**: troubleshooting, what's stored and for how long, and settings for slow hardware.
- **Easier to read release notes** in *Settings → Updates*: what's new comes as **New**, **Changed** and **Fixed** lists, one line per change, and a click opens its details. Long lists show the first 5 with *Show more*. The release date and install steps are left out (the settings show both already), and formatting such as bold text, keys and links displays properly.
- **Trend arrows in emoji mode**: the comparisons with the period before (the totals, the average and peak upload speed, blocked connections) show ↗️ and ↘️ instead of ▲ and ▼, and ➡️ for no change. They show the direction only: more isn't always better.

### Fixed

- **Long release notes were cut off** after 4,000 characters in the settings; they're now shown in full.

## 0.5.1

Released December 5, 2026.

### New

- **Beta versions, for anyone who wants to try new features early**: turn on *Get beta versions* in the settings (or set `QBT_STATS_BETA=1`). The update check then also offers test versions of the next release, such as 0.6.0-beta.1, and *Update now* installs them, signed and checked like every release, with your statistics backed up first. Off unless you turn it on.
  - When the full release comes out, beta testers get it automatically, and from then on only what they've chosen.
  - Turn it off on a beta, and you stay on that beta until the full release is out.
  - Docker: betas use the `beta` tag; `latest` stays on full releases. Homebrew only gets full releases.
  - Copies on 0.5.0 or older are never offered a beta: they only ask GitHub for its newest *full* release.

## 0.5.0

Released December 5, 2026.

### New

- **Update from inside the app**: when a new version is out, the settings show an *Update now* button (for copies installed with the installer; Homebrew, Docker and git keep their usual steps). Nothing happens without the click. qbt-stats then:
  1. downloads the release from this project's GitHub releases only (a download sent on anywhere but GitHub is refused), checks that the release is signed with the qbt-stats release key, and checks the download against the signed checksums. The key never leaves the maintainer's computer, so even someone who got into the GitHub account couldn't publish an update that installs;
  2. starts the new version in a test run, on a spare port with an empty data folder, and stops if it doesn't answer;
  3. backs up the current program files and the statistics database (in the data folder, under `update/`);
  4. puts the new files in place and restarts. If the new version doesn't answer within 90 seconds, the old files go back and the old version starts again; the settings say what happened.

  Settings and statistics are never changed by an update. The page follows each step and reloads when the new version runs. Coming from 0.4.0 or older, install 0.5.0 the usual way once; from then on, updates work from the app.
- **Recap of a year or month** in the Hall of Fame (the "Wrapped" idea): choose *All time*, a year or a month at the top. A recap shows the upload and download, the best day, the fastest upload, the days uploading, how many countries and providers you reached, the top country and torrent, and the top provider you uploaded to and the one you downloaded from. Every list below follows the chosen period.
- **Share the recap as an image**: *Share as image* on the Hall of Fame recap makes a picture (1080 × 1350, the 4:5 format Reddit and Instagram show best) of the chosen year, month or all time, to save, copy or share from a phone. Type a name to show on it, so your friends know whose it is; without one it says *Anonymous seeder*. The name stays in your browser. The top torrent's name is left out unless you tick it, since a name says what you share. The picture is made in your browser; nothing is uploaded.
- **Find a torrent** (🔍 in the header, or press `/` or ⌘K / Ctrl+K): type part of a name, pick a torrent, and its statistics open, from any tab.
- **Fastest connections** in the Hall of Fame: the fastest single peer per country and per provider, with its speed and when, in a small menu: upload to a country, download from a country, upload to a provider, download from a provider. Follows the chosen period. qBittorrent reports each peer's speed, but it wasn't kept before, so this list fills up from this version on.
- **A flag next to every provider**: the country its network is registered in (from the ISP database), in every list, the Hall of Fame, the details panel and the recap picture. Point at it for the country's name.
- **Top providers** and **top countries downloaded from** in the Hall of Fame: who received the most of your upload, and who you downloaded the most from.

- **More emoji mode**, all off unless you turn on emoji mode:
  - 🧛 leechers and 🥸 apps pretending to be another one (Peers); 🔒 private, 🗝 semi-private and 🌍 public trackers.
  - Live: the upload speed as a vehicle compared with your fastest ever (🐌 🚲 🚗 🚀, 🔥 for a new record), and the connection as weather (☀️ ⛅ ⛈ 😴), also in the uptime of the Health tab.
  - What a torrent is, before its name: 🎬 movie, 📺 TV show, 🎵 music, 🎧 audiobook, 📖 book, 🎮 game, 🍥 anime, 🐧 Linux, 💿 software. Guessed from the category (radarr, sonarr, lidarr, readarr, or names like Movies and TV) or else from the name (S01E05, 2160p, FLAC …); no emoji when it can't tell.
  - Library: 🐘 your biggest torrent, 🎯 reached its ratio goal, 🌱 🌳 🏆 by ratio, 🕸 no activity for over a year, 🧟 uploading again after more than a year.
  - Overview totals: ⬆️ uploaded, ⬇️ downloaded, 📊 ratio, 🚦 torrents with traffic.
  - Every tab (🏠 Overview, 📡 Live, 🌍 Map, 👥 Peers, 📚 Library, 🩺 Health, 🏆 Hall of Fame), card title, details panel and settings section gets its own emoji, such as 🏋️‍♀️ busiest times, 🗂️ by category, 🏷️ by tag, 🪦 dead weight and 🧢 data cap.
  - Upload speed: ➡️ average, 🏔️ peak, and the upload limit as 🚧 (a limit is set) or ♾️ (none).
  - Hall of Fame: an emoji on every recap tile, in the menus (⬆️ uploaded, 🚀 upload, 🤝 new connections …) and the period list (♾️ all time, 📆 a year, ❄️ 💝 🌷 … 🎄 for each month), 🎉 for a new record, 🥈 🥉 when today is close to the top, and 🌳 🏆 for ratios.
  - Records and recap: 👑 best day, ⚡ best hour, 📅 best week, 🚀 fastest upload, 🛬 fastest download, 💎 most uploaded torrent, 🏆 highest ratio, 🔥 seeding streak (🧊 when it's frozen), the longest streak and busiest hour of a year or month (🦉 night owl, 🐓 early bird), and confetti 🎉 when a day becomes your best ever.
  - 🔋 🪫 🚨 for the data cap, friendlier empty lists, and a seasonal touch next to the title (🎄 🎆 🎃).
  - In dark mode, tonight's moon next to the title, in its real phase (🌑 🌒 🌓 🌔 🌕 🌖 🌗 🌘); point at it for the phase and how much is lit.
  - Emoji stay out of CSV exports.
- **Torrent birthdays** in emoji mode: 🎂 next to a torrent on the day it was added one or more years ago. Point at it or click it for its age. On a birthday, the Library also shows a *Torrent birthdays* card.

- **Fastest download** in the Overview's records, next to the fastest upload.

### Changed

- **The torrent search only shows where it does something**: on the Library and Live tabs, where it filters every torrent list. Elsewhere it's gone, as it never changed the charts or totals there; use 🔍 to open one torrent's statistics instead. On small phones the header fits on one line again, with the version shown only when an update is available.
- **One rule for charts: bars for amounts, lines for speeds.** How much was uploaded, downloaded or blocked per hour, day, week or month is now always shown as bars, on the Overview, in the details of a torrent, country or provider, and for blocked attempts. Before, *Transfer over time* switched from bars to a line from 30 days on. Speeds, Live and free disk space stay lines. With many bars, they're grouped into days, weeks or months (at most 120 bars; the corner says *per day*, *per week* …); click a grouped bar or zoom in for the finer view.
- **Darker blue means more on the map in dark mode too** (it was the other way round there), as in light mode and the busiest-times grid. Thanks to [u/SilverGospel003](https://www.reddit.com/user/SilverGospel003) on Reddit for the idea.
- **The streak is now a seeding streak**: it keeps going while qBittorrent runs, with or without upload, and only breaks after 24 hours or more without qBittorrent running. Before, a day without upload ended it.
- **Trackers in the filter menu** are grouped into private, semi-private and public. Private: the torrents carry qBittorrent's private flag. Semi-private: no private flag, but a personal key in the tracker's address (qbt-stats only notes that there is one, never the key). Public: neither.
- **A tidier Hall of Fame**: 15 cards became 7, each with a small menu, such as *Most data* (uploaded, downloaded, both), *Fastest* (upload, download, both, average) and *Busiest* (peers at once, new connections, countries, torrents, blocked attempts). The menus remember your choice.
- **A smaller Tracker health card** (Health tab): a menu picks private, semi-private, public or all trackers (private first, as those matter most; the choice is remembered), it shows 10 trackers with *Show all* for the rest, *Working now* and *Failing now* became one *Now* column, and the last error stays on one line (point at it for the whole message).
- **Traffic per tracker** shows the top 10, with *Show all* for the rest.
- **Ships at sea** now shows only in emoji mode, in place of the *Connected peers right now* table. Without emoji mode a torrent's details show the table, as before; the two showed the same peers.

### Fixed

- **ⓘ popups on an iPad or phone** showed up in the wrong place when the page was zoomed in with two fingers, and stayed behind when the page scrolled. They now open right next to their ⓘ, stay with it while you scroll, and are kept inside the part of the page you're looking at. Also, the newest versions in an app's ⓘ read on one line again.
- **Torrents you keep alive** listed torrents as having 0 seeders when their tracker simply doesn't say (seedpool.org answers 0 for everything). A torrent you have completely always has at least one seeder, you, so these now count as unknown: they're left out of the list, and a note names the tracker. In emoji mode, 💀 marks the torrents only you still seed.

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
