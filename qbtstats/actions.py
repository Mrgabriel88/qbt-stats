"""Changing things in qBittorrent: pause, resume, upload and share limits, remove."""

import re
import urllib.request

from .config import DATA_DIR, log, RUNNING
from . import database, instances, library, view

HASH_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def target_instance(h, among, shown):
    """The instance to change this torrent in, or None. The same torrent can be in several: then it's the one whose
    row the page showed (`shown`), and never another one instead. Without `shown`, it's refused rather than guessed."""
    have = view.instances_with(h, among)
    if shown is not None:
        return shown if shown in have else None
    if len(have) > 1:
        names = ", ".join(instances.instance(i)["name"] for i in sorted(have))
        raise ValueError(f"This torrent is in several instances ({names}). Choose one of them at the top first.")
    return have[0] if have else None


def do_action(body, qbt=None):
    """Pause, resume, remove or limit torrents, or set the upload limit. Each torrent goes to the instance that has
    it ("insts": {hash: id} says whose row the page showed, for a torrent that's in several); the upload limit to
    the instance the page shows (in All, the page asks for one)."""
    if qbt is not None:
        return _do_action(body, qbt, None)
    recording = [i for i in RUNNING]
    sel = view.resolve_view(body.get("i")) if body.get("i") is not None else ("all" if len(recording) > 1 else 1)
    act = body.get("action")
    if act == "set_up_limit":
        if sel == "all":
            raise ValueError("Choose one qBittorrent instance at the top to change its upload limit.")
        if not view.client(sel):
            raise ValueError("This instance isn't recording, so it can't be changed.")
        return _do_action(body, view.client(sel), sel)
    among = recording if sel == "all" else [sel]
    shown = body.get("insts") if isinstance(body.get("insts"), dict) else {}
    groups = {}
    for h in body.get("hashes", []):
        iid = target_instance(h, among, shown.get(h)) if isinstance(h, str) else None
        if iid is not None and view.client(iid):
            groups.setdefault(iid, []).append(h)
    if not groups:
        raise ValueError("no torrents selected" if not body.get("hashes") else "These torrents aren't in a recording instance.")
    res = {"ok": True, "count": 0}
    for iid, hs in groups.items():
        res["count"] += _do_action({**body, "hashes": hs}, view.client(iid), iid)["count"]
    return res


def _do_action(body, qbt, iid):
    act = body.get("action")
    hashes = [h for h in body.get("hashes", []) if isinstance(h, str) and HASH_RE.fullmatch(h)]
    joined = "|".join(hashes)
    if act in ("stop", "start", "delete", "set_torrent_up_limit", "set_share_limit") and not hashes:
        raise ValueError("no torrents selected")
    if act in ("stop", "start"):
        try:
            qbt.post(f"torrents/{act}", hashes=joined)
        except urllib.error.HTTPError as e:   # qBittorrent 4.x calls these pause / resume
            if e.code != 404:
                raise
            qbt.post("torrents/" + {"stop": "pause", "start": "resume"}[act], hashes=joined)
    elif act == "delete":
        files = bool(body.get("delete_files"))
        qbt.post("torrents/delete", hashes=joined, deleteFiles="true" if files else "false")
        con = database.db(DATA_DIR / instances.instance(iid or 1)["db"])
        with con:
            con.executemany("DELETE FROM torrents WHERE hash = ?", [(h,) for h in hashes])
        con.close()
    elif act == "set_up_limit":
        qbt.post("transfer/setUploadLimit", limit=max(0, int(body.get("limit", 0))))
    elif act == "set_torrent_up_limit":
        qbt.post("torrents/setUploadLimit", hashes=joined, limit=max(0, int(body.get("limit", 0))))
    elif act == "set_share_limit":
        library.set_share_limits(qbt, hashes, share_ratio(body.get("ratio")))
    else:
        raise ValueError("unknown action")
    log("action:", act, f"{len(hashes)} torrent(s)" if hashes else "",
        "with files" if act == "delete" and body.get("delete_files") else "",
        f"limit={body.get('limit')}" if "limit" in body else "",
        f"ratio={body.get('ratio')}" if "ratio" in body else "")
    return {"ok": True, "count": len(hashes)}


def share_ratio(v):
    """A share limit from the page: -2 (like the global limit), -1 (none) or a ratio."""
    try:
        ratio = float(v)
    except (TypeError, ValueError):
        raise ValueError("A share limit should be a ratio, like 2 or 1.5.") from None
    if ratio not in (-2, -1) and not 0 <= ratio <= 9998:
        raise ValueError("A share limit should be a ratio from 0 to 9998.")
    return ratio
