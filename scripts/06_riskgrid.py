"""Step 6: risk grid -> web/data/riskgrid.geojson

A 2 km grid over the region. Each cell carries `r`, its fuel-weighted at-risk
hectares, split across the drive-time bands that actually reach it (b5/b10/b15;
the remainder is unreached).

The split is computed per sample point, not from the cell centroid. Isochrones
are thin road-following tendrils, often narrower than a 2 km cell, so a
centroid test throws away most of the road coverage - which would understate
existing fire cover and flatter the drone case. This is the number the whole
argument rests on, so it is measured at sample resolution.

Doing the point-in-polygon work offline is what keeps the browser fast: at demo
time the map only has to score the handful of cells a user-placed hub reaches.

Risk model, stated plainly so it can be defended on stage:
  r = sum over 25 sample points of (cell_ha / 25) * fuel_weight(point)
  fuel_weight = highest-hazard OSM land cover at that point (heath 1.0 ... meadow 0.45)
  points inside an ONS built-up area score 0 - this is about rural fire cover
"""
import json, math
from config import OUT, CACHE
from geom import bbox_of, point_in_polygon, Index

CELL_KM = 2.0
SAMPLES = 5  # 5x5 per cell

bbox = json.loads((OUT / "stations.geojson").read_text())["bbox"]
fuel = json.loads((CACHE / "fuel_full.geojson").read_text())["features"]
urban = json.loads((OUT / "urban.geojson").read_text())["features"]
iso = json.loads((OUT / "isochrones.geojson").read_text())["features"]
print(f"fuel {len(fuel)} | urban {len(urban)} | isochrone bands {len(iso)}")

def prep(feats, keep):
    out = []
    for f in feats:
        out.append({"bbox": bbox_of(f["geometry"]), "g": f["geometry"], **keep(f)})
    return out

fuel_ix = Index(prep(fuel, lambda f: {"w": f["properties"]["w"]}), cell=0.02)
urban_ix = Index(prep(urban, lambda f: {}), cell=0.05)
iso_ix = Index(prep(iso, lambda f: {"m": f["properties"]["minutes"]}), cell=0.05)

lat0 = (bbox[1] + bbox[3]) / 2
dlat = CELL_KM / 110.574
dlon = CELL_KM / (111.320 * math.cos(math.radians(lat0)))
cell_ha = CELL_KM * CELL_KM * 100.0
per_sample_ha = cell_ha / (SAMPLES * SAMPLES)

nx = int((bbox[2] - bbox[0]) / dlon) + 1
ny = int((bbox[3] - bbox[1]) / dlat) + 1
print(f"grid {nx} x {ny} = {nx*ny} cells of {CELL_KM} km ({cell_ha:.0f} ha each)")

feats, done = [], 0
for iy in range(ny):
    for ix in range(nx):
        x0 = bbox[0] + ix * dlon
        y0 = bbox[1] + iy * dlat
        cx, cy = x0 + dlon / 2, y0 + dlat / 2

        r = 0.0
        bands = {5: 0.0, 10: 0.0, 15: 0.0}
        for sy in range(SAMPLES):
            py = y0 + dlat * (sy + 0.5) / SAMPLES
            for sx in range(SAMPLES):
                px = x0 + dlon * (sx + 0.5) / SAMPLES
                if any(point_in_polygon(px, py, u["g"]) for u in urban_ix.near(px, py)):
                    continue
                w = 0.0
                for c in fuel_ix.near(px, py):
                    if c["w"] > w and point_in_polygon(px, py, c["g"]):
                        w = c["w"]
                if w <= 0:
                    continue
                ha = w * per_sample_ha
                r += ha
                b = None
                for c in iso_ix.near(px, py):
                    if (b is None or c["m"] < b) and point_in_polygon(px, py, c["g"]):
                        b = c["m"]
                if b is not None:
                    bands[b] += ha

        done += 1
        if done % 500 == 0:
            print(f"  {done}/{nx*ny} cells", flush=True)
        if r < 1.0:
            continue   # nothing at risk here - don't ship the cell

        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [round(cx, 4), round(cy, 4)]},
            "properties": {"r": round(r, 1), "b5": round(bands[5], 1),
                           "b10": round(bands[10], 1), "b15": round(bands[15], 1)},
        })

(OUT / "riskgrid.geojson").write_text(json.dumps(
    {"type": "FeatureCollection", "cell_km": CELL_KM, "features": feats}))

tot = sum(f["properties"]["r"] for f in feats)
byb = {b: sum(f["properties"][f"b{b}"] for f in feats) for b in (5, 10, 15)}
byb[None] = tot - sum(byb.values())
print(f"\nrisk cells: {len(feats)} | at-risk land: {tot:,.0f} ha")
for b in (5, 10, 15, None):
    v = byb[b]
    print(f"  {'unreached' if b is None else str(b)+' min':>10}: {v:>10,.0f} ha  ({v/tot*100:5.1f}%)")
cov = byb[5] + byb[10]
print(f"\nwithin 10 min: {cov/tot*100:.1f}%  |  gap: {tot-cov:,.0f} ha")
