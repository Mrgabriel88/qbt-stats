"""Ten qBittorrents at once, the most qbt-stats takes: all record, All adds them up and stays quick, an eleventh
is refused, and nothing goes wrong in the log."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from harness import App, check, fake_qbt, finish  # noqa: E402

FAKES = range(18200, 18211)   # ten, plus one for the eleventh
for n, port in enumerate(FAKES):
    fake_qbt(port, **({} if n == 0 else {"FAKE_QBT_TAG": f"Q{n + 1}"}))
app = App(18199, QBT_URL=f"http://127.0.0.1:{FAKES[0]}", QBT_STATS_INTERVAL="5")
for n, port in enumerate(FAKES[1:10], start=2):
    code, r = app.call("/api/instances/add", {"url": f"http://127.0.0.1:{port}", "login": "none", "name": f"Box {n}"})
    check(f"add instance {n}", code == 200 and r.get("id") == n, r)
code, r = app.call("/api/instances/add", {"url": f"http://127.0.0.1:{FAKES[10]}", "login": "none", "name": "Eleven"})
check("an eleventh is refused", code == 400 and "10" in str(r), (code, r))

print("ten recording for 45 s …", flush=True)
time.sleep(45)
inst = app.get("/api/instances")["instances"]
check("all ten record", len(inst) == 10 and all(i.get("recording") and i.get("ok") for i in inst),
      [(i["id"], i.get("recording"), i.get("ok"), i.get("error")) for i in inst])

# They keep recording while we read, and upload only grows: All read before the ten and All read after them
# must take the sum of the ten between them (a little room for rounding).
up = lambda r: sum(t.get("up") or 0 for t in r["torrents"])
before = up(app.get("/api/stats?period=day&i=all"))
S = {i: app.get(f"/api/stats?period=day&i={i}") for i in range(1, 11)}
t0 = time.time()
S["all"] = app.get("/api/stats?period=day&i=all")
took = time.time() - t0
parts = [up(S[i]) for i in range(1, 11)]
after = up(S["all"])
check("each of them recorded traffic", all(p > 0 for p in parts), parts)
check("All = the sum of the ten", before * 0.99 <= sum(parts) <= after * 1.01, (before, sum(parts), after))
check("All lists every torrent", len(S["all"]["torrents"]) == sum(len(S[i]["torrents"]) for i in range(1, 11)))
check(f"All for the day answers quickly ({took:.2f} s)", took < 5, took)
for p in ("/api/stats?period=all", "/api/stats?period=week", "/api/fame", "/api/speed?span=86400", "/api/speed?span=300",
          "/api/live", "/metrics"):
    t0 = time.time()
    code, r = app.call(p + ("&" if "?" in p else "?") + "i=all")
    took = time.time() - t0
    check(f"{p} for All ({took:.2f} s)", code == 200 and took < 10, (code, took, str(r)[:200]))
lv = app.get("/api/live?i=all")
check("live for All shows all ten", {t["inst"] for t in lv["torrents"]} == set(range(1, 11)))
log = app.log_text()
check("no errors in the log", "Traceback" not in log and "request failed" not in log, log[-1500:])
finish()
