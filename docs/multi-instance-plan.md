# Several qBittorrent instances: build plan (0.6.0-beta.1)

Decided with the maintainer (December 2026):

- One qbt-stats watches up to **10** qBittorrent instances at the same time (SQLite attaches at most 10 databases
  to one connection in the Python builds we checked).
- **stats.db is never rewritten.** Instance 1 keeps writing to `stats.db` exactly as today; every added instance gets
  its own file (`stats-2.db`, `stats-3.db` …) with the same tables. Going back to 0.5.x keeps working: it reads
  `stats.db` and ignores the rest.
- **Removing an instance only stops collecting.** Its file stays and still counts in *All*; it shows under
  "Past instances". Deleting its statistics is a separate action with a clear confirmation. An instance that never
  recorded anything is removed outright.
- **Header picker**: *All instances*, each instance (name + colour dot), *＋ Add qBittorrent…*, *Rename*,
  *Manage…*. Click the name to rename it in place. The browser tab title follows ("qbt-stats · Seedbox").
  With one instance, only its name shows (plus *＋ Add* in its menu).
- ***All*** is the default with 2+ instances: totals, charts, map and records add up; a card shows each instance's
  share. Status, disk space and alerts stay per instance.
- Ships as **0.6.0-beta.1** first (pre-release; only "Get beta versions" sees it).

## How it's built

### 1. Instances and settings
- `instances.json` in the data folder (mode 0600): `[{id, name, color, url, login…, db, active, added, removed}]`.
  Instance 1 is created from today's settings (QBT_URL + login), `db: "stats.db"`, named after the computer.
- Logins per instance: none (localhost only), API key, user + password, plus optional HTTP basic auth in front
  (seedbox reverse proxies). URLs may carry a path (`https://box.example.com/qbittorrent/`).
- After one failed login: stop retrying that instance and show "check the password" (qBittorrent bans an address
  after repeated failures).
- Warn about passwords over plain `http://` to anything not on the home network. Self-signed certificates only
  with an explicit "trust this certificate" switch.
- Environment variables (QBT_URL …) keep configuring instance 1, for Docker and Homebrew setups.

### 2. Collecting
- One `QBT` client, `Collector` and `Sampler` per active instance, each with its own database path and threads.
  One unreachable instance never stops the others.
- Global pieces become per instance or combined:
  - per instance: connection status, alerts ("Seedbox can't be reached"), disk space, tracker polls, IP blocking
    (only for a qBittorrent on this computer; it writes that qBittorrent's filter file);
  - combined: data cap, ratio goals, the weekly summary, /metrics (with an `instance` label).
- Actions (pause, resume, limit, remove) go to the instance that has the torrent (`?i=<id>` on every action).

### 3. Reading: one view over all files
- `db(view)` opens a connection for a view: one instance → its file, as today; *All* → an in-memory connection
  that ATTACHes every instance file (≤ 10) and creates TEMP VIEWs with the real table names, so the existing SQL
  runs unchanged:
  - counters (`torrent_hour`, `dim_hour`, `td_day`, `cd_day`, `blocked_hour` …): `UNION ALL`, the queries already
    `SUM … GROUP BY`;
  - one-row-per-time tables (`speed_hour`, `speed_min`, `peers_hour`, `uptime_hour`, `disk_hour`): aggregated
    per time slot in the view (speeds and peers add up; peaks add up per slot as an estimate; uptime counts an hour
    as connected when any instance was);
  - `speed_raw` (1.5 s samples, not aligned between instances): summed per 3-second slot;
  - `torrents`: one row per (instance, hash); the same torrent in two instances (cross-seeding) appears once per
    instance in lists, labelled with its instance;
  - `meta`: `since` = the earliest of all, other keys from instance 1;
  - `labels`, `fast_day`: union, MAX where it's a record.
- Every API call takes `?i=all|<id>`; the page sends the picker's choice.

### 4. Page
- The picker and rename in the header; *Add qBittorrent* dialog with **Test connection** before saving;
  *Manage* (rename, colour, pause collecting, remove, delete statistics).
- *All*: a "By instance" card (share of upload/download, status dot each); instance dots in the Live list and the
  torrent details.

### 5. Safety and tests
- Before the first 0.6 start: a full copy of `stats.db` (SQLite backup API) next to it, kept until deleted.
  `stats.db` itself is only ever written by instance 1's collector, as today.
- Tests:
  - copies of real databases (several months) and of databases made by 0.1 – 0.5;
  - 1, 2 and 10 instances with `scripts/fake_qbittorrent.py` on different ports; one going down and coming back;
  - *All* equals the sum of the single views (totals, map, records);
  - remove / reconnect / delete an instance; going back to 0.5.1 on the same data folder;
  - the updater from 0.5.1 with betas on → 0.6.0-beta.1, then → 0.6.0.
- CHANGELOG: rename `## Unreleased` to `## 0.6.0-beta.1`; the release-notes change is listed there as stable.
