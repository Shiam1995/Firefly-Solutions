"""Step 4: wildfire fuel-load layer -> web/data/fuel.geojson

OpenStreetMap landcover via Overpass (free, no key, ODbL). These classes are the
actual UK wildfire fuel: lowland heath, scrub, moor, grassland, forest. Dorset
heathland is one of the most fire-prone landscapes in the country - Wareham
Forest (2020) and Canford Heath both burned in exactly this land cover.

EFFIS burnt-area polygons were the spec's first choice for the risk layer; the
EFFIS WFS backend is returning an Oracle connection failure (server-side outage),
so fuel load stands in as the grounded risk driver. 05_effis.py retries it.
"""
import json, time, urllib.parse, urllib.request
from config import OUT, CACHE
from simplify import simplify_geom

bbox = json.loads((OUT / "stations.geojson").read_text())["bbox"]
S, W, N, E = bbox[1], bbox[0], bbox[3], bbox[2]

# weight = relative fuel hazard (dry, fast-spreading fuels score highest)
CLASSES = [
    ('natural=heath',      'heath',     1.00),
    ('natural=scrub',      'scrub',     0.85),
    ('natural=moor',       'moor',      0.95),
    ('natural=grassland',  'grassland', 0.70),
    ('natural=wood',       'wood',      0.60),
    ('landuse=forest',     'forest',    0.60),
    ('landuse=meadow',     'meadow',    0.45),
]
ENDPOINTS = ["https://overpass-api.de/api/interpreter",
             "https://overpass.kumi.systems/api/interpreter"]

def overpass(tag):
    k, v = tag.split("=")
    q = f'[out:json][timeout:300];(way["{k}"="{v}"]({S},{W},{N},{E});rel["{k}"="{v}"]({S},{W},{N},{E}););out geom;'
    last = None
    for ep in ENDPOINTS:
        for attempt in range(3):
            try:
                req = urllib.request.Request(ep, data=urllib.parse.urlencode({"data": q}).encode(),
                                             headers={"User-Agent": "firefly-survey-hackathon/0.1"})
                with urllib.request.urlopen(req, timeout=320) as r:
                    return json.load(r)
            except Exception as e:
                last = e
                print(f"  {ep} attempt {attempt+1}: {e}", flush=True)
                time.sleep(15 * (attempt + 1))
    raise RuntimeError(f"overpass failed for {tag}: {last}")

def rings_from(el):
    """Way -> one ring. Relation (multipolygon) -> outer rings only."""
    if el["type"] == "way":
        g = el.get("geometry") or []
        if len(g) < 4:
            return []
        return [[[p["lon"], p["lat"]] for p in g]]
    out = []
    for m in el.get("members", []):
        if m.get("role") not in ("outer", ""):
            continue
        g = m.get("geometry") or []
        if len(g) >= 4:
            out.append([[p["lon"], p["lat"]] for p in g])
    return out

feats = []
for tag, label, weight in CLASSES:
    cf = CACHE / f"osm_{label}.json"
    if cf.exists():
        data = json.loads(cf.read_text())
    else:
        data = overpass(tag)
        cf.write_text(json.dumps(data))
        time.sleep(6)
    n = 0
    for el in data.get("elements", []):
        for ring in rings_from(el):
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            g = simplify_geom({"type": "Polygon", "coordinates": [ring]}, eps=0.0004, nd=5)
            if g:
                feats.append({"type": "Feature", "geometry": g,
                              "properties": {"cls": label, "w": weight}})
                n += 1
    print(f"{label}: {n} polygons (total {len(feats)})", flush=True)

(CACHE / "fuel_full.geojson").write_text(json.dumps(
    {"type": "FeatureCollection",
     "attribution": "Land cover (c) OpenStreetMap contributors, ODbL",
     "features": feats}))
print(f"fuel: {len(feats)} polygons")
