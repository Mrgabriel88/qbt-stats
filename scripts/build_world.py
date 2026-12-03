"""Rebuild world.json (the dashboard map) from Natural Earth's 1:50m countries.

    curl -LO https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_50m_admin_0_countries.geojson
    python3 scripts/build_world.py ne_50m_admin_0_countries.geojson world.json

Projects every country to Equal Earth, 1000 px wide, as SVG paths. Natural Earth is public domain.
"""
import json, math, sys
src, out = sys.argv[1], sys.argv[2]
A1, A2, A3, A4, M = 1.340264, -0.081106, 0.000893, 0.003796, math.sqrt(3) / 2
def proj(lon, lat):  # Equal Earth
    l, p = math.radians(lon), math.radians(lat)
    t = math.asin(M * math.sin(p)); t2 = t * t; t6 = t2 ** 3
    x = l * math.cos(t) / (M * (A1 + 3 * A2 * t2 + t6 * (7 * A3 + 9 * A4 * t2)))
    y = t * (A1 + A2 * t2 + t6 * (A3 + A4 * t2))
    return x, y
xmax, _ = proj(180, 0); _, ymax = proj(0, 90)
W = 1000; S = W / (2 * xmax); H = round(2 * ymax * S)
def ring(r):
    pts, last = [], None
    for lon, lat in r:
        x, y = proj(lon, lat); p = (round((x + xmax) * S, 1), round((ymax - y) * S, 1))
        if last is None or abs(p[0] - last[0]) + abs(p[1] - last[1]) >= 0.25: pts.append(p); last = p
    if len(pts) < 3: return ""
    return "M" + "L".join(f"{a:g},{b:g}" for a, b in pts) + "Z"
feats = []
for f in json.load(open(src))["features"]:
    pr, g = f["properties"], f["geometry"]
    cc = pr.get("ISO_A2_EH") or pr.get("ISO_A2")
    if cc in (None, "-99"): cc = pr.get("ADM0_A3", "")[:2]
    polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
    d = "".join(ring(r) for poly in polys for r in poly)
    lon, lat = pr.get("LABEL_X", 0), pr.get("LABEL_Y", 0); x, y = proj(lon, lat)
    feats.append({"cc": cc.lower(), "name": pr["NAME"], "d": d, "c": [round((x + xmax) * S, 1), round((ymax - y) * S, 1)]})
# graticule outline (sphere edge)
edge = [proj(-180, la) for la in range(-90, 91)] + [proj(180, la) for la in range(90, -91, -1)]
sphere = "M" + "L".join(f"{round((x + xmax) * S, 1):g},{round((ymax - y) * S, 1):g}" for x, y in edge) + "Z"
json.dump({"w": W, "h": H, "sphere": sphere, "countries": feats}, open(out, "w"), separators=(",", ":"))
print(len(feats), "countries", W, "x", H)
