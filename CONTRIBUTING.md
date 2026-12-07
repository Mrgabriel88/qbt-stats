# Contributing to qbt-stats

Thanks for helping! This page covers how to run it, test it, and get a change into `main`.

## How changes reach `main`

`main` only changes through **pull requests**, and only after CI passes:

1. Make a branch: `git switch -c fix-windows-toast`.
2. Commit and push it: `git push -u origin fix-windows-toast`.
3. Open a pull request on GitHub (or `gh pr create`).
4. CI then tests it on Linux, macOS and Windows. When it's green and the change looks good, it can be merged.

Small, focused pull requests are easiest to review. For bigger ideas, open an issue first so we can talk about them.

### Commit messages

Start the first line with the part you changed, then what changed:

- `updates.py: delete stale .pyc files after an install or rollback`
- `dashboard: no axis labels over the disk space card`
- `install.py: …`, `tests: …`, `docs: …`

GitHub shows only this first line, next to the files and folders it touched.
Make it say where to look; explain the why in the lines below it.

## The code

| File | What it is |
|---|---|
| `qbt_stats.py` | starts the service; lists every setting (environment variables) at the top |
| `qbtstats/` | the service, one module per job (Python standard library only); `qbtstats/__init__.py` has the version and a map of the modules |
| `dashboard.html` | the whole page: HTML, CSS and JavaScript in one file, no build step |
| `install.py` | installer for launchd (macOS), systemd (Linux) and Task Scheduler (Windows) |
| `installers/` | the double-click `.command` and `.bat` files that ship in the release zip |
| `world.json` | the map, made by `scripts/build_world.py` |
| `static/` | the app icon (`icon.svg`, PNGs made from `icon-full.svg`) and the web-app manifest |
| `tests/smoke.py` | starts the service without qBittorrent and checks it answers |
| `tests/instances.py`, `tests/ten.py`, `tests/compare.py`, `tests/upgrade.py`, `tests/update.py`, `tests/backoff.py` | end to end: several instances, ten at once, same answers as the last release, statistics from every release carry over (and back), the in-app update and betas, fewer checks while qBittorrent is away (`tests/harness.py` holds the shared parts) |
| `scripts/demo_data.py`, `scripts/fake_qbittorrent.py` | made-up data and a pretend qBittorrent, for trying things and for screenshots |
| `packaging/qbt-stats.rb` | Homebrew formula template |
| `.github/workflows/` | CI (`ci.yml`) and releases (`release.yml`) |
| `.claude-plugin/`, `skills/` | the Claude Code plugin |

Please keep it dependency-free: Python 3.9+ standard library only, and plain JavaScript in the page.

## Running it while you work

Don't touch your installed copy: run a second one from the repository on another port with its own data folder.

With made-up data (no qBittorrent needed):

```bash
python scripts/demo_data.py demo-data
python scripts/fake_qbittorrent.py demo-data          # in a second terminal
```

Then, in a third terminal (on Windows, set the variables with `set NAME=value` first):

```bash
QBT_STATS_DIR=demo-data QBT_STATS_PORT=8897 QBT_URL=http://127.0.0.1:18080 QBT_STATS_NOTIFY=0 python qbt_stats.py
```

Open http://localhost:8897. To use your real qBittorrent instead, leave out `QBT_URL` and point `QBT_STATS_DIR` at an empty folder.

`dashboard.html` is read on every page load, so a browser reload shows your changes. Changes to the Python code need a restart.

A new module in `qbtstats/` must also be added to `FILES` in `install.py`: the installer and the in-app update install exactly that list (`tests/smoke.py` checks it).

Tests (CI runs them all on every pull request):

```bash
python tests/smoke.py        # a few seconds
python tests/instances.py    # about a minute: several pretend qBittorrents, logins, recording, All, actions
python tests/ten.py          # about a minute: ten instances at once, and an eleventh refused
python tests/compare.py      # one instance answers exactly like the last release (needs the git tags)
python tests/upgrade.py      # about a minute: every release's statistics carry over, and going back works (git tags)
python tests/update.py       # in-app update and betas against a pretend GitHub (macOS and Linux, needs ssh-keygen)
python tests/backoff.py      # half a minute: the speed check waits longer while qBittorrent doesn't answer
```

They use test ports from 18120 up and temporary folders, never your installed copy or your qBittorrent.

## Testing on Windows

Windows support is the least tried part, so this is especially welcome. Things to check:

- **Double-click installer:** unzip a release, run `Install qbt-stats.bat`, and try every branch: no login, API key, user name and password, and qBittorrent not running.
- **Service:** after a restart or logoff/logon, it should come back (Task Scheduler task `qbt-stats`). The log is in `%LOCALAPPDATA%\qbt-stats\qbt-stats.log`.
- **Notifications:** at the bottom of the Overview tab, "Send this week's summary now" should show a Windows toast.
- **Blocking** (⚙︎ → Blocking): block a small country you get no upload from, and check that qBittorrent's *Options → Connection → IP filtering* points at `ipfilter-a.dat` or `ipfilter-b.dat` in `%LOCALAPPDATA%\qbt-stats`. Unblock it, and the setting should be back to what it was.
- **Settings page** (⚙︎): change the port and save. qbt-stats should restart on the new port within a few seconds, and the page should follow it. Then change it back.
- **Disk space** on the Health tab should match the drive qBittorrent downloads to.
- **Other devices:** a phone on the same Wi-Fi should open `http://<pc-name>.local:8899` or `http://<pc-ip>:8899` read-only (Windows Firewall may ask first).
- **Uninstall:** `Uninstall qbt-stats.bat` removes the task, and `--purge` also removes the data.

Please report findings as issues with the Windows version, the Python version (`py --version`) and the relevant lines from the log.

**Don't** pause, limit or remove real torrents while testing, unless they're torrents you made for testing.

## Releasing a version

1. Bump the version in `qbtstats/__init__.py` (`__version__`) and `.claude-plugin/plugin.json`, and add a section to `CHANGELOG.md`. Changes merged before a release wait under `## Unreleased`: rename that heading to the version (the release notes are taken from the section called exactly `## <version>`).
2. Merge that to `main`.
3. Tag it: `git tag -a v0.2.0 -m "qbt-stats 0.2.0" && git push origin v0.2.0`.

The release workflow then builds the zip, the Docker image and the Homebrew formula. The tag must match `__version__`, or the workflow stops.

4. Sign it, once the workflow is done: `python3 scripts/sign_release.py`. It downloads the release, checks that every file in the zip and tar.gz is exactly the file in your tag, signs `SHA256SUMS` with the release key (`ssh-keygen` asks for its passphrase) and uploads `SHA256SUMS.sig`. Only then can installed copies update from the app: they refuse a release that isn't signed with the key in `RELEASE_KEY`.

**A beta** works the same way, with a version like `0.6.0-beta.1` (in `__version__`, the tag `v0.6.0-beta.1` and a `## 0.6.0-beta.1` section in the changelog). The workflow makes it a GitHub pre-release, never "latest": only copies with *Get beta versions* on are offered it, Docker gets the `beta` tag instead of `latest`, and Homebrew is skipped. Sign it like any release. When the full version is out, testers move on to it by themselves.

The release key (`~/.ssh/qbt-stats-release`) stays on the maintainer's computer, never on GitHub, so a stolen GitHub login or a changed workflow can't publish an update that installs. Keep a backup of it somewhere safe: without it, the next release needs a new key, and copies with the old key have to be updated by hand once.

## Never commit

- `stats.db`, `settings.json` or logs: they hold real statistics, and possibly an API key or password. `.gitignore` already skips the usual names.
- Anything with real IP addresses, torrent names or account details. Use the demo data for screenshots.
