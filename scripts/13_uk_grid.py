"""Step 13: national fire-cover gap grid -> web/data/uk_grid.geojson

A ~5 km grid over UK land. For every cell we measure two different gaps:

  "no service"      - no fire station of any kind reaches it inside 15 minutes
  "no full-time crew" - no wholetime/mixed-crewed station reaches it inside 10
                      minutes. On-call crews respond from home or work, which
                      adds roughly 5 minutes before the appliance even moves,
                      so "there is a station" and "there is an engine ready"
                      are not the same claim.

Crewing is only known for England (official MHCLG data). Scotland, Wales and NI
stations come from OSM without a crewing model, so the second gap is reported
as unavailable there rather than guessed.

Reads the per-station isochrone cache directly, so it can be run against a
partial batch while 12_uk_isochrones.py is still going.
"""
import json, math, sys
from config import OUT, CACHE
from geom import bbox_of, point_in_polygon, Index

CELL_KM = 5.0
SAMPLES = 4                     # 4x4 per cell
FULLTIME = {"Wholetime", "Mixed"}

# ---------- land mask via per-row scanline (a point-in-polygon per cell would
# ---------- mean hundreds of millions of edge tests; this is ~10 million) ----
land = json.loads((OUT / "uk_land.geojson").read_text())["features"]
edges = []                      # (y0, y1, x0, x1) per polygon edge
for f in land:
    polys = ([f["geometry"]["coordinates"]] if f["geometry"]["type"] == "Polygon"
             else f["geometry"]["coordinates"])
    for rings in polys:
        for ring in rings:
            for i in range(len(ring) - 1):
                (x0, y0), (x1, y1) = ring[i], ring[i + 1]
                if y0 != y1:
                    edges.append((y0, y1, x0, x1))
print(f"land edges: {len(edges)}")

def land_spans(y):
    """x-intervals where latitude y is inside land."""
    xs = []
    for y0, y1, x0, x1 in edges:
        if (y0 > y) != (y1 > y):
            xs.append(x0 + (x1 - x0) * (y - y0) / (y1 - y0))
    xs.sort()
    return [(xs[i], xs[i + 1]) for i in range(0, len(xs) - 1, 2)]

def in_spans(x, spans):
    for a, b in spans:
        if a <= x <= b:
            return True
        if x < a:
            return False
    return False

country_ix = Index([{"bbox": bbox_of(f["geometry"]), "g": f["geometry"],
                     "n": f["properties"]["name"]} for f in land], cell=0.5)

# ---------- isochrones from the per-station cache ----------
stations = json.loads((OUT / "uk_stations.geojson").read_text())["features"]
cache_dir = CACHE / "iso_uk"
items, have = [], 0
for st in stations:
    lon, lat = st["geometry"]["coordinates"]
    cf = cache_dir / (f"{lat:.5f}_{lon:.5f}".replace("-", "m") + ".json")
    if not cf.exists():
        continue
    have += 1
    crew = st["properties"]["crew"]
    try:
        data = json.loads(cf.read_text())
    except Exception:
        continue
    for f in data.get("features", []):
        if "Polygon" not in f["geometry"]["type"]:
            continue
        items.append({"bbox": bbox_of(f["geometry"]), "g": f["geometry"],
                      "m": int(f["properties"]["contour"]),
                      "ft": crew in FULLTIME, "known": crew != "Unknown"})
print(f"stations with isochrones: {have}/{len(stations)}  ({len(items)} bands)")
if have < len(stations):
    print(f"  NOTE: partial batch - {len(stations)-have} stations still fetching", file=sys.stderr)

items.sort(key=lambda i: i["m"])
iso_ix = Index(items, cell=0.05)

# ---------- grid ----------
bbox = json.loads((OUT / "uk_stations.geojson").read_text())["bbox"]
W, S, E, N = bbox[0] - 0.3, bbox[1] - 0.2, bbox[2] + 0.3, bbox[3] + 0.2
dlat = CELL_KM / 110.574

feats = []
row = 0
y = S
while y < N:
    ymid = y + dlat / 2
    dlon = CELL_KM / (111.320 * math.cos(math.radians(ymid)))
    spans = land_spans(ymid)
    sub_spans = [land_spans(y + dlat * (k + 0.5) / SAMPLES) for k in range(SAMPLES)]
    x = W
    while x < E:
        cx = x + dlon / 2
        if not in_spans(cx, spans):
            x += dlon; continue

        n_any = {5: 0, 10: 0, 15: 0}
        n_ft10 = 0
        n_land = 0
        for sy in range(SAMPLES):
            py = y + dlat * (sy + 0.5) / SAMPLES
            sp = sub_spans[sy]
            for sx in range(SAMPLES):
                px = x + dlon * (sx + 0.5) / SAMPLES
                if not in_spans(px, sp):
                    continue
                n_land += 1
                best = None
                best_ft = None
                for c in iso_ix.near(px, py):
                    m = c["m"]
                    if best is not None and m >= best and (best_ft is not None or not c["ft"]):
                        continue
                    b = c["bbox"]
                    if not (b[0] <= px <= b[2] and b[1] <= py <= b[3]):
                        continue
                    if not point_in_polygon(px, py, c["g"]):
                        continue
                    if best is None or m < best:
                        best = m
                    if c["ft"] and (best_ft is None or m < best_ft):
                        best_ft = m
                if best is not None:
                    for k in (5, 10, 15):
                        if best <= k:
                            n_any[k] += 1
                if best_ft is not None and best_ft <= 10:
                    n_ft10 += 1
        if n_land == 0:
            x += dlon; continue

        ctry = None
        for c in country_ix.near(cx, ymid):
            if point_in_polygon(cx, ymid, c["g"]):
                ctry = c["n"]; break

        feats.append({
            "type": "Feature",
            "geometry": {"type": "Polygon", "coordinates": [[
                [round(x, 4), round(y, 4)], [round(x + dlon, 4), round(y, 4)],
                [round(x + dlon, 4), round(y + dlat, 4)], [round(x, 4), round(y + dlat, 4)],
                [round(x, 4), round(y, 4)]]]},
            "properties": {
                "a5": round(n_any[5] / n_land, 2), "a10": round(n_any[10] / n_land, 2),
                "a15": round(n_any[15] / n_land, 2), "f10": round(n_ft10 / n_land, 2),
                "c": {"England": "E", "Scotland": "S", "Wales": "W",
                      "Northern Ireland": "N"}.get(ctry, "?"),
                "x": round(cx, 3), "y": round(ymid, 3),
            },
        })
        x += dlon
    row += 1
    if row % 40 == 0:
        print(f"  row {row}, lat {ymid:.2f}, cells so far {len(feats)}", flush=True)
    y += dlat

(OUT / "uk_grid.geojson").write_text(json.dumps(
    {"type": "FeatureCollection", "cell_km": CELL_KM,
     "stations_covered": have, "stations_total": len(stations),
     "attribution": "Coverage derived from Valhalla/OSM routing; stations MHCLG (England, OGL) + OSM",
     "features": feats}))

n = len(feats)
noserv = sum(1 for f in feats if f["properties"]["a15"] < 0.5)
eng = [f for f in feats if f["properties"]["c"] == "E"]
noft = sum(1 for f in eng if f["properties"]["f10"] < 0.5)
print(f"\nland cells: {n}")
print(f"no service (under half the cell reached in 15 min): {noserv} ({noserv/n*100:.1f}%)")
print(f"England cells: {len(eng)} | no full-time crew in 10 min: {noft} ({noft/max(len(eng),1)*100:.1f}%)")
