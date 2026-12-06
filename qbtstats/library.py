"""Ratio goals and followed trackers."""

import json
import os

from .config import DATA_DIR, notify
from . import database

# library.json: {"goals": {"default": 2.0, "cats": {"Linux": 5}}, "trackers": ["seedpool.org", ...] or null,
# "reached": [hashes already announced]}. trackers null = the trackers of private torrents.
LIBRARY_FILE = DATA_DIR / "library.json"


def read_library():
    try:
        lib = json.loads(LIBRARY_FILE.read_text())
    except (OSError, ValueError):
        lib = {}
    g = lib.get("goals") or {}
    lib["goals"] = {"default": float(g.get("default") or 0), "cats": {k: float(v) for k, v in (g.get("cats") or {}).items() if v}}
    lib.setdefault("trackers", None)
    lib.setdefault("reached", [])
    return lib


def write_library(lib):
    tmp = LIBRARY_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(lib, indent=2))
    os.replace(tmp, LIBRARY_FILE)


def goal_of(lib, cat):
    return lib["goals"]["cats"].get(cat or "", lib["goals"]["default"])


def library_change(body):
    """{"goals": {"default": 2, "cats": {...}}} and/or {"trackers": [...] or null}."""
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
        con = database.db()   # torrents already past their new goal aren't announced again
        lib["reached"] = [h for h, cat, ratio in con.execute("SELECT hash, category, ratio FROM torrents")
                          if goal_of(lib, cat) and (ratio or 0) >= goal_of(lib, cat)]
        con.close()
    if "trackers" in body:
        t = body["trackers"]
        if t is not None and (not isinstance(t, list) or not all(isinstance(x, str) for x in t)):
            raise ValueError("trackers should be a list of tracker names, or null")
        lib["trackers"] = None if t is None else sorted({x.strip()[:200] for x in t if x.strip()})
    write_library(lib)
    return {"goals": lib["goals"], "trackers": lib["trackers"]}


def goals_watch(con):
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
