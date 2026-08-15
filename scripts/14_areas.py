"""Step 14: per-area fire cover -> Research/cache/areas_base.json

Aggregates the 5 km national gap grid up to Local Authority Districts, so the
numbers are attached to places people can name. LAD is the unit because it is
familiar, UK-wide and consistently published; fire and rescue service areas
would be the natural alternative but their boundaries are not published as one
consistent UK dataset.
"""
import json, urllib.parse, urllib.request
from config import OUT, CACHE
from geom import bbox_of, point_in_polygon, Index

SVC = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
       "Local_Authority_Districts_DEC_2025_Boundaries_UK_BGC/FeatureServer/0/query")

cf = CACHE / "lad_raw.geojson"
if cf.exists():
    d = json.loads(cf.read_text())
else:
    feats, offset = [], 0
    while True:
        q = {"where": "1=1", "outFields": "LAD25CD,LAD25NM", "outSR": "4326",
             "returnGeometry": "true", "f": "geojson",
             "resultRecordCount": "200", "resultOffset": str(offset)}
        req = urllib.request.Request(SVC + "?" + urllib.parse.urlencode(q),
                                     headers={"User-Agent": "firefly-survey-hackathon/0.1"})
        with urllib.request.urlopen(req, timeout=300) as r:
            page = json.load(r)
        got = page.get("features", [])
        feats += got
        print(f"  +{len(got)} (total {len(feats)})", flush=True)
        if len(got) < 200:
            break
        offset += 200
    d = {"type": "FeatureCollection", "features": feats}
    cf.write_text(json.dumps(d))

lads = d["features"]
print(f"LADs: {len(lads)}")

ix = Index([{"bbox": bbox_of(f["geometry"]), "g": f["geometry"],
             "cd": f["properties"]["LAD25CD"], "nm": f["properties"]["LAD25NM"]}
            for f in lads], cell=0.2)

grid = json.loads((OUT / "uk_grid.geojson").read_text())
CELL_KM2 = grid["cell_km"] ** 2

areas, unmatched = {}, 0
for f in grid["features"]:
    p = f["properties"]
    hit = None
    for c in ix.near(p["x"], p["y"]):
        if point_in_polygon(p["x"], p["y"], c["g"]):
            hit = c; break
    if hit is None:
        unmatched += 1; continue
    a = areas.setdefault(hit["cd"], {
        "code": hit["cd"], "name": hit["nm"], "country": p["c"],
        "cells": 0, "km2": 0.0, "gap15_km2": 0.0, "nocover_km2": 0.0,
        "within5_km2": 0.0, "within10_km2": 0.0, "nocrew10_km2": 0.0, "crew_known": p["c"] == "E",
    })
    a["cells"] += 1
    a["km2"] += CELL_KM2
    a["within5_km2"] += p["a5"] * CELL_KM2
    a["within10_km2"] += p["a10"] * CELL_KM2
    a["gap15_km2"] += (1 - p["a15"]) * CELL_KM2
    if (1 - p["a15"]) >= 0.85:
        a["nocover_km2"] += CELL_KM2
    if p["c"] == "E":
        a["nocrew10_km2"] += (1 - p["f10"]) * CELL_KM2

for a in areas.values():
    for k in ("km2", "gap15_km2", "nocover_km2", "within5_km2", "within10_km2", "nocrew10_km2"):
        a[k] = round(a[k], 1)
    a["gap15_pct"] = round(a["gap15_km2"] / a["km2"] * 100, 1) if a["km2"] else 0
    a["nocrew10_pct"] = (round(a["nocrew10_km2"] / a["km2"] * 100, 1)
                         if a["crew_known"] and a["km2"] else None)
    if not a["crew_known"]:
        a["nocrew10_km2"] = None

(CACHE / "areas_base.json").write_text(json.dumps(list(areas.values())))
print(f"areas with cells: {len(areas)} | grid cells unmatched (offshore/islands): {unmatched}")
worst = sorted(areas.values(), key=lambda a: -a["gap15_km2"])[:8]
print("\nlargest gap by area:")
for a in worst:
    print(f"  {a['name'][:34]:34s} {a['gap15_km2']:>8,.0f} km2  ({a['gap15_pct']:>5.1f}% of {a['km2']:,.0f})")
