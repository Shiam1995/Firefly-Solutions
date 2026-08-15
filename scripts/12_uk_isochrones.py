"""Step 12: drive-time isochrones for every UK fire station -> Research/cache/uk_isochrones.geojson

~1,950 stations. Cached per rounded coordinate so the batch is resumable and a
rerun costs nothing, and paced so we stay a good citizen on a free community
routing server.

Output goes to the cache, NOT to web/data: 1,950 stations x 3 bands is ~60 MB of
polygons. The browser never sees them - they are an input to the national grid
(13_uk_grid.py), which is what actually gets shipped.
"""
import json, time, urllib.parse, urllib.request
from config import OUT, CACHE, VALHALLA_URL, ISOCHRONE_MINUTES

SPACING_S = 1.3
stations = json.loads((OUT / "uk_stations.geojson").read_text())["features"]
cache_dir = CACHE / "iso_uk"; cache_dir.mkdir(parents=True, exist_ok=True)

def key(lon, lat):
    return f"{lat:.5f}_{lon:.5f}".replace("-", "m")

def fetch(lat, lon):
    q = {"locations": [{"lat": lat, "lon": lon}], "costing": "auto",
         "contours": [{"time": m} for m in ISOCHRONE_MINUTES],
         "polygons": True, "denoise": 0.4, "generalize": 60}
    url = VALHALLA_URL + "?json=" + urllib.parse.quote(json.dumps(q))
    req = urllib.request.Request(url, headers={"User-Agent": "firefly-survey-hackathon/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)

feats, failed, fetched = [], [], 0
t0 = time.time()
for n, st in enumerate(stations, 1):
    p = st["properties"]
    lon, lat = st["geometry"]["coordinates"]
    cf = cache_dir / (key(lon, lat) + ".json")
    if cf.exists():
        data = json.loads(cf.read_text())
    else:
        for attempt in range(4):
            try:
                data = fetch(lat, lon)
                cf.write_text(json.dumps(data))
                fetched += 1
                time.sleep(SPACING_S)
                break
            except Exception as e:
                print(f"  retry {attempt+1} #{p['id']} {p['name']}: {e}", flush=True)
                time.sleep(6 * (attempt + 1))
        else:
            failed.append(p["name"]); continue
    for f in data.get("features", []):
        if "Polygon" not in f["geometry"]["type"]:
            continue
        feats.append({"type": "Feature", "geometry": f["geometry"], "properties": {
            "station_id": p["id"], "crew": p["crew"], "country": p["country"],
            "minutes": int(f["properties"]["contour"])}})
    if n % 50 == 0 or n == len(stations):
        el = time.time() - t0
        rate = fetched / el if el else 0
        left = (len(stations) - n) * (SPACING_S if rate else 0)
        print(f"{n}/{len(stations)} stations | {fetched} fetched, "
              f"{n-fetched-len(failed)} cached | ~{left/60:.0f} min left", flush=True)

(CACHE / "uk_isochrones.geojson").write_text(json.dumps(
    {"type": "FeatureCollection", "features": feats}))
print(f"done: {len(feats)} bands from {len(stations)-len(failed)} stations; failed: {len(failed)}")
if failed:
    print("  failed:", failed[:20])
