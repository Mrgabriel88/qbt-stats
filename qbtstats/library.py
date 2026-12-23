"""Ratio goals, followed trackers, chosen emoji and share limits."""

import json
import os
import re
import threading

from .config import DATA_DIR, INST_STATE, log, notify, RUNNING
from . import instances, view

# library.json, one for every instance:
# {"goals": {"default": 2.0, "cats": {"Linux": 5}}, "trackers": ["seedpool.org", ...] or null,
#  "reached": [hashes already announced], "emoji": {"torrents": {hash: kind}, "cats": {category: kind}},
#  "goal_limits": false, "limit_applied": {hash: ratio}, "limit_applied_more": {"2": {hash: ratio}, ...}}.
# trackers null = the trackers of private torrents. limit_applied: the ratio limits the goals gave instance 1's
# torrents (where 0.5.2 keeps them, so going back works); limit_applied_more: the other instances'.
LIBRARY_FILE = DATA_DIR / "library.json"
LIBRARY_LOCK = threading.RLock()   # the collectors and the web server all change library.json

# Emoji mode: the kinds a torrent's emoji can be chosen from (the page has the emoji themselves, in TT)
EMOJI_KINDS = {"tv", "movie", "music", "audiobook", "podcast", "book", "game", "anime", "linux", "software", "photo"}


def read_library():
    try:
        lib = json.loads(LIBRARY_FILE.read_text())
    except (OSError, ValueError):
        lib = {}
    g = lib.get("goals") or {}
    lib["goals"] = {"default": float(g.get("default") or 0), "cats": {k: float(v) for k, v in (g.get("cats") or {}).items() if v}}
    lib.setdefault("trackers", None)
    lib.setdefault("reached", [])
    e = lib.get("emoji") if isinstance(lib.get("emoji"), dict) else {}
    lib["emoji"] = {k: {str(n): v for n, v in (e.get(k) or {}).items() if v in EMOJI_KINDS}
                    for k in ("torrents", "cats")}
    lib["goal_limits"] = bool(lib.get("goal_limits"))
    lib["limit_applied"] = _applied(lib)
    lib.pop("limit_applied_more", None)
    return lib


def _ratios(d):
    d = d if isinstance(d, dict) else {}
    return {str(h): float(v) for h, v in d.items() if isinstance(v, (int, float))}


def _applied(lib):
    """In memory, limit_applied is {instance id: {hash: ratio}}."""
    more = lib.get("limit_applied_more")
    more = more if isinstance(more, dict) else {}
    out = {int(i): _ratios(d) for i, d in more.items() if str(i).isdigit() and int(i) != 1}
    out[1] = _ratios(lib.get("limit_applied"))
    return out


def write_library(lib):
    data = dict(lib)
    applied = lib.get("limit_applied") or {}
    data["limit_applied"] = applied.get(1, {})
    data["limit_applied_more"] = {str(i): d for i, d in sorted(applied.items()) if i != 1 and d}
    tmp = LIBRARY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, LIBRARY_FILE)


def goal_of(lib, cat):
    return lib["goals"]["cats"].get(cat or "", lib["goals"]["default"])


def library_change(body):
    with LIBRARY_LOCK:
        return _library_change(body)


def _library_change(body):
    """{"goals": {"default": 2, "cats": {...}}}, {"trackers": [...] or null} and/or {"goal_limits": true}."""
    lib = read_library()
    if "goals" in body:
        g = body["goals"] or {}
        try:
            goals = {"default": float(g.get("default") or 0),
                     "cats": {str(k)[:200]: float(v) for k, v in (g.get("cats") or {}).items() if v not in (None, "", 0)}}
        except (TypeError, ValueError):
            raise ValueError("A ratio goal should be a number, like 2 or 1.5.") from None
        if goals["default"] < 0 or any(v < 0 or v > 1000 for v in [goals["default"], *goals["cats"].values()]):
            raise ValueError("A ratio goal should be between 0 (none) and 1000.")
        lib["goals"] = goals
        # torrents already past their new goal aren't announced again: every instance's, as goals_watch looks at all
        con = view.view_db(view.resolve_view(None))
        lib["reached"] = [h for h, cat, ratio in con.execute("SELECT hash, category, ratio FROM torrents")
                          if goal_of(lib, cat) and (ratio or 0) >= goal_of(lib, cat)]
        con.close()
    if "trackers" in body:
        t = body["trackers"]
        if t is not None and (not isinstance(t, list) or not all(isinstance(x, str) for x in t)):
            raise ValueError("trackers should be a list of tracker names, or null")
        lib["trackers"] = None if t is None else sorted({x.strip()[:200] for x in t if x.strip()})
    if "goal_limits" in body:
        lib["goal_limits"] = bool(body["goal_limits"])
    write_library(lib)   # before asking any qBittorrent: one that's offline doesn't stop goals from being saved
    later = []
    if "goal_limits" in body or ("goals" in body and lib["goal_limits"]):
        later = _limits_now(lib)
        write_library(lib)
    return {"goals": lib["goals"], "trackers": lib["trackers"], "goal_limits": lib["goal_limits"], "later": later}


def _limits_now(lib):
    """Bring every recording instance's limits in line at once, not only at its next collection. -> the names of
    those that can't be changed now; goal_limits_watch does them as soon as they answer."""
    later = []
    for iid, qbt in [(i, view.client(i)) for i in list(RUNNING)]:
        if qbt is None:
            continue
        try:
            if INST_STATE.get(iid, {}).get("error"):   # don't let the page wait for one known to be away
                raise ConnectionError("not reachable at the last check")
            apply_goal_limits(qbt, iid, lib)
        except Exception as e:
            name = instances.instance(iid)["name"]
            log(f"ratio goals as limits: {name} follows later:", e)
            later.append(name)
    return later


# ---------------------------------------------------------------- share limits
# A torrent's share limit is qBittorrent's own: when its ratio reaches it, qBittorrent does what its global
# setting says (Options → BitTorrent → Seeding limits): stop the torrent, remove it, remove it with its files,
# or super-seed. ratioLimit: -2 = like the global limit, -1 = no limit, else the ratio.
# Each instance has its own limits; a torrent in two instances can have a different limit in each.
SHARE_ACTIONS = {0: "stop", 1: "remove", 2: "super_seed", 3: "remove_files"}


def share_global(qbt):
    """qBittorrent's global ratio limit, and what it does with a torrent that reaches any ratio limit."""
    p = qbt.get("app/preferences")
    return {"enabled": bool(p.get("max_ratio_enabled")), "ratio": p.get("max_ratio", -1),
            "action": SHARE_ACTIONS.get(p.get("max_ratio_act"), "stop")}


def set_share_limits(qbt, hashes, ratio, done=lambda hashes: None):
    """Set the ratio limit of these torrents. The call also sets the seeding time limits, what happens at a limit
    (required since qBittorrent 5.2) and how the limits combine (since 5.3), so each torrent keeps its own:
    torrents are sent in groups that share them. Older versions ignore the parameters they don't know.
    done: called with each group that was set, so what was done is known if a later one fails."""
    if not hashes:
        return
    groups = {}
    for t in qbt.get("torrents/info", hashes="|".join(hashes)):
        k = (t.get("seeding_time_limit", -2), t.get("inactive_seeding_time_limit", -2),
             t.get("share_limit_action") or "Default", t.get("share_limits_mode") or "Default")
        groups.setdefault(k, []).append(t["hash"])
    for (seed, idle, action, mode), hs in groups.items():
        qbt.post("torrents/setShareLimits", hashes="|".join(hs), ratioLimit=f"{ratio:g}",
                 seedingTimeLimit=seed, inactiveSeedingTimeLimit=idle,
                 shareLimitAction=action, shareLimitsMode=mode)
        done(hs)


def goal_limit_changes(torrents, lib, iid, on):
    """With "Use my ratio goals as qBittorrent's limit": each torrent's goal becomes its ratio limit. Only
    torrents that follow the global limit (-2), or still have the limit this switch gave them, are changed:
    a limit set by hand, here or in qBittorrent, stays. Turned off, the limits it gave go back to the global one.
    -> [(hash, name, category, limit now, new limit)]"""
    applied = lib["limit_applied"].get(iid, {})
    out = []
    for t in torrents:
        h, now = t["hash"], t.get("ratio_limit", -2)
        given = applied.get(h)
        ours = given is not None and abs(now - given) < 0.005
        if on and (now == -2 or ours):
            goal = goal_of(lib, t.get("category"))
            new = goal if goal > 0 else -2
        elif not on and ours:
            new = -2
        else:
            continue
        if abs(new - now) >= 0.005:
            out.append((h, t.get("name", h), t.get("category") or "", now, new))
    return out


def apply_goal_limits(qbt, iid, lib, torrents=None):
    """Bring one instance's ratio limits in line with the switch and the goals. Notes in lib what it set, also when
    it fails halfway: a limit that isn't noted would count as set by hand from then on."""
    if torrents is None:
        torrents = qbt.get("torrents/info")
    changes = goal_limit_changes(torrents, lib, iid, lib["goal_limits"])
    applied = lib["limit_applied"].setdefault(iid, {})
    for new in {c[4] for c in changes}:
        def note(hashes, new=new):
            for h in hashes:
                if new == -2:
                    applied.pop(h, None)
                else:
                    applied[h] = new
        set_share_limits(qbt, [c[0] for c in changes if c[4] == new], new, note)
    if not lib["goal_limits"]:
        applied.clear()   # all given back; what's left was changed by hand or is gone
    if changes:
        log("ratio goals as limits:", len(changes), "torrent(s) changed")
    return changes


def goal_limits_watch(qbt, iid):
    """With the switch on: new torrents, and goals changed, get their limit at the next collection. Also gives the
    limits back if the switch was turned off while this instance was away."""
    lib = read_library()
    if not (lib["goal_limits"] or lib["limit_applied"].get(iid)):
        return
    torrents = qbt.get("torrents/info")   # before taking the lock: the other instances don't wait for this one
    with LIBRARY_LOCK:
        lib = read_library()
        before = dict(lib["limit_applied"].get(iid, {}))
        try:
            apply_goal_limits(qbt, iid, lib, torrents)
        finally:
            if lib["limit_applied"].get(iid, {}) != before:
                write_library(lib)


def share_preview(q):
    """For the page: qBittorrent's global limit, and with goals=1 or 0 which torrents the switch would change.
    The global limit is that of the instance with ?hash=, or of the first instance shown. The switch is for
    every instance, so its changes are listed for each recording one (with its name when there are several);
    "away" names those that can't be asked now, and follow later."""
    if q.get("goals") in ("0", "1"):
        return _switch_preview(q["goals"] == "1")
    rec = [i for i in RUNNING if view.client(i)]
    if q.get("hash"):
        qbt = view.torrent_client(q["hash"].lower())
    else:
        shown = [i for i in view.view_ids() if i in rec]
        qbt = view.client(shown[0]) if shown else None
    if qbt is None:
        raise ValueError("This instance isn't recording, so its limits can't be read.")
    return {"global": share_global(qbt)}


def _switch_preview(on):
    lib, rec = read_library(), [i for i in RUNNING if view.client(i)]
    out = {"changes": [], "globals": [], "away": []}
    for iid in rec:
        c, name = view.client(iid), instances.instance(iid)["name"]
        inst = name if len(rec) > 1 else ""
        try:
            if len(rec) > 1 and INST_STATE.get(iid, {}).get("error"):
                raise ConnectionError("not reachable at the last check")
            limits, changes = share_global(c), goal_limit_changes(c.get("torrents/info"), lib, iid, on)
        except OSError:
            if len(rec) == 1:
                raise
            out["away"].append(name)
            continue
        out["globals"].append({**limits, "inst": inst})
        out["changes"] += [{"hash": h, "name": n, "cat": cat, "from": a, "to": b, "inst": inst}
                           for h, n, cat, a, b in changes]
    if not out["globals"]:
        raise ConnectionError("none of the instances answers")
    return {"global": out["globals"][0], **out}


# ---------------------------------------------------------------- emoji
def emoji_change(body):
    """Emoji mode: choose the emoji of one torrent ({"hash": ...}) or of a whole category ({"cat": ...}).
    {"kind": "movie"} chooses one of EMOJI_KINDS; {"kind": null} goes back to the automatic one. A torrent's own
    choice wins over its category's, in every instance. Read-only devices may change it: it only changes the look."""
    kind = body.get("kind")
    if kind is not None and kind not in EMOJI_KINDS:
        raise ValueError("Unknown emoji kind.")
    h = body.get("hash")
    if isinstance(h, str) and re.fullmatch(r"[0-9a-fA-F]{40}|[0-9a-fA-F]{64}", h):
        part, key = "torrents", h.lower()
    elif isinstance(body.get("cat"), str) and body["cat"].strip():
        part, key = "cats", body["cat"][:200]
    else:
        raise ValueError("Say which torrent (hash) or category (cat).")
    with LIBRARY_LOCK:
        lib = read_library()
        if kind:
            lib["emoji"][part][key] = kind
        else:
            lib["emoji"][part].pop(key, None)
        write_library(lib)
    return {"emoji": lib["emoji"]}


# ---------------------------------------------------------------- ratio goals reached
def goals_watch(con):
    with LIBRARY_LOCK:
        _goals_watch(con)


def _goals_watch(con):
    """Announce torrents that reached their ratio goal, once each."""
    lib = read_library()
    if not (lib["goals"]["default"] or lib["goals"]["cats"]):
        return
    seen = set(lib["reached"])
    new = [(h, name) for h, name, cat, ratio in con.execute("SELECT hash, name, category, ratio FROM torrents")
           if h not in seen and goal_of(lib, cat) and (ratio or 0) >= goal_of(lib, cat)]
    if not new:
        return
    lib["reached"] = sorted(seen | {h for h, _ in new})
    write_library(lib)
    names = ", ".join(n for _, n in new[:3]) + (f" and {len(new) - 3} more" if len(new) > 3 else "")
    notify("Ratio goal reached", f"{names} reached {'its' if len(new) == 1 else 'their'} ratio goal.")
