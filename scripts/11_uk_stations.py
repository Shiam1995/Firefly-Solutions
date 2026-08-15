"""Step 11: UK-wide fire stations -> web/data/uk_stations.geojson

England comes from the official MHCLG list (Sept 2025) because it carries the one
field that matters for the second gap type: how the station is crewed
(Wholetime / Mixed / On-call).

Scotland, Wales and Northern Ireland come from OpenStreetMap, which has the
locations but not the crewing model. Those stations are marked crew="unknown"
and the "no full-time crew" layer is explicitly not drawn over them - guessing
would be the dishonest option.
"""
import csv, json
from config import RAW, OUT, CACHE
from geom import bbox_of, point_in_polygon, Index

land = json.loads((OUT / "uk_land.geojson").read_text())["features"]
ctry_ix = Index([{"bbox": bbox_of(f["geometry"]), "g": f["geometry"],
                  "n": f["properties"]["name"]} for f in land], cell=0.5)

def country_of(lon, lat):
    for c in ctry_ix.near(lon, lat):
        if point_in_polygon(lon, lat, c["g"]):
            return c["n"]
    return None

feats = []

# --- England: authoritative ---
for r in csv.DictReader(open(RAW / "FRS_STATIONS_ENG_202509.csv")):
    feats.append({
        "lon": float(r["LNG"]), "lat": float(r["LAT"]), "name": r["STNNM"],
        "frs": r["FRSNM"], "crew": r["STNTYPE"].strip().title(),
        "country": "England", "src": "MHCLG",
    })
print(f"England (official): {len(feats)}")

# --- Scotland / Wales / NI: OSM ---
osm = json.loads((CACHE / "osm_fire_stations_uk.json").read_text())["elements"]
added = skipped = 0
for e in osm:
    lon = e.get("lon") or (e.get("center") or {}).get("lon")
    lat = e.get("lat") or (e.get("center") or {}).get("lat")
    if lon is None or lat is None:
        skipped += 1; continue
    c = country_of(lon, lat)
    if c in (None, "England"):
        continue          # England is covered by the official list
    t = e.get("tags") or {}
    feats.append({
        "lon": lon, "lat": lat, "name": t.get("name") or "Fire station",
        "frs": t.get("operator") or f"{c} FRS", "crew": "Unknown",
        "country": c, "src": "OSM",
    })
    added += 1
print(f"OSM outside England: {added} added, {skipped} without coordinates")

# Deduplicate anything closer than ~120 m (OSM sometimes maps a site twice).
feats.sort(key=lambda f: (f["lat"], f["lon"]))
kept = []
for f in feats:
    if any(abs(f["lat"] - k["lat"]) < 0.0011 and abs(f["lon"] - k["lon"]) < 0.0018
           and f["country"] == k["country"] for k in kept[-40:]):
        continue
    kept.append(f)
print(f"after dedupe: {len(kept)}")

out = []
for i, f in enumerate(sorted(kept, key=lambda f: (f["country"], f["frs"], f["name"]))):
    out.append({"type": "Feature", "id": i,
                "geometry": {"type": "Point", "coordinates": [round(f["lon"], 5), round(f["lat"], 5)]},
                "properties": {"id": i, "name": f["name"], "frs": f["frs"],
                               "crew": f["crew"], "country": f["country"], "src": f["src"]}})

lons = [f["geometry"]["coordinates"][0] for f in out]
lats = [f["geometry"]["coordinates"][1] for f in out]
(OUT / "uk_stations.geojson").write_text(json.dumps(
    {"type": "FeatureCollection", "bbox": [min(lons), min(lats), max(lons), max(lats)],
     "attribution": "England: MHCLG/Owen Boswarva OGL v3.0. Scotland/Wales/NI: (c) OpenStreetMap contributors, ODbL",
     "features": out}))

import collections
print("by country:", collections.Counter(f["properties"]["country"] for f in out))
print("by crewing:", collections.Counter(f["properties"]["crew"] for f in out))
print("bbox: %.3f,%.3f,%.3f,%.3f" % (min(lons), min(lats), max(lons), max(lats)))
