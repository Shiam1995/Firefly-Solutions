"""Step 2: drive-time isochrones per station -> web/data/isochrones.geojson

Real road-network routing via the public FOSSGIS Valhalla instance (no API key).
Cached per station so reruns are free; rate-limited so we stay a good citizen.

Caveat stated in the README and on stage: these are pure *drive* times. Real
FRS response time (GOV.UK FIRE1001) also includes call handling and turnout,
roughly 1.5-2 min on top.
"""
import json, sys, time, urllib.parse, urllib.request
from config import OUT, CACHE, VALHALLA_URL, ISOCHRONE_MINUTES, REQUEST_SPACING_S

stations = json.loads((OUT / "stations.geojson").read_text())["features"]
cache_dir = CACHE / "isochrones"; cache_dir.mkdir(parents=True, exist_ok=True)

def fetch(lat, lon):
    q = {
        "locations": [{"lat": lat, "lon": lon}],
        "costing": "auto",
        "contours": [{"time": m} for m in ISOCHRONE_MINUTES],
        "polygons": True,
        "denoise": 0.4,      # drop ragged slivers
        "generalize": 60,    # metres of simplification - keeps the payload small
    }
    url = VALHALLA_URL + "?json=" + urllib.parse.quote(json.dumps(q))
    req = urllib.request.Request(url, headers={"User-Agent": "firefly-survey-hackathon/0.1"})
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)

feats, failed = [], []
for n, st in enumerate(stations, 1):
    p = st["properties"]
    cf = cache_dir / f"{p['id']:04d}.json"
    if cf.exists():
        data = json.loads(cf.read_text())
    else:
        for attempt in range(3):
            try:
                lon, lat = st["geometry"]["coordinates"]
                data = fetch(lat, lon)
                cf.write_text(json.dumps(data))
                time.sleep(REQUEST_SPACING_S)
                break
            except Exception as e:
                print(f"  retry {attempt+1} station {p['id']} {p['name']}: {e}", flush=True)
                time.sleep(4 * (attempt + 1))
        else:
            failed.append(p["name"]); continue
    for f in data.get("features", []):
        if f["geometry"]["type"] not in ("Polygon", "MultiPolygon"):
            continue
        feats.append({"type": "Feature", "geometry": f["geometry"], "properties": {
            "station_id": p["id"], "station": p["name"], "frs": p["frs"],
            "core": p["core"], "minutes": int(f["properties"]["contour"]),
        }})
    if n % 10 == 0 or n == len(stations):
        print(f"{n}/{len(stations)} stations, {len(feats)} bands", flush=True)

# Largest band first so 5-min draws on top of 15-min in the map.
feats.sort(key=lambda f: -f["properties"]["minutes"])
(OUT / "isochrones.geojson").write_text(json.dumps(
    {"type": "FeatureCollection", "attribution": "Isochrones: Valhalla (FOSSGIS) on OpenStreetMap data, ODbL",
     "features": feats}))
print(f"done: {len(feats)} bands from {len(stations)-len(failed)} stations; failed: {failed}")
