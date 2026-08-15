"""Step 5: live VIIRS hotspots -> web/data/hotspots.geojson

NASA FIRMS near-real-time active fire detections, 375 m VIIRS, Europe 7-day
feed (open, no key). Filtered to the region bbox.

Caveat to state on stage: FIRMS detects *heat*, not "wildfire" - industrial
flares, kilns and bonfires appear too, and at 375 m a pixel is ~14 ha. That
coarseness is precisely the gap this project argues for closing.
"""
import csv, io, json, urllib.request
from config import OUT, CACHE

URL = ("https://firms.modaps.eosdis.nasa.gov/data/active_fire/"
       "suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Europe_7d.csv")
bbox = json.loads((OUT / "stations.geojson").read_text())["bbox"]

req = urllib.request.Request(URL, headers={"User-Agent": "firefly-survey-hackathon/0.1"})
with urllib.request.urlopen(req, timeout=180) as r:
    raw = r.read().decode()
(CACHE / "firms_europe_7d.csv").write_text(raw)

rows = list(csv.DictReader(io.StringIO(raw)))
UK = [-8.7, 49.8, 2.0, 61.0]

def inside(r, b):
    return b[0] <= float(r["longitude"]) <= b[2] and b[1] <= float(r["latitude"]) <= b[3]

uk = [r for r in rows if inside(r, UK)]
reg = [r for r in uk if inside(r, bbox)]

feats = [{
    "type": "Feature",
    "geometry": {"type": "Point", "coordinates": [round(float(r["longitude"]), 5),
                                                  round(float(r["latitude"]), 5)]},
    "properties": {"date": r["acq_date"], "time": r["acq_time"],
                   "conf": r["confidence"], "frp": float(r["frp"]),
                   "daynight": r["daynight"]},
} for r in reg]

(OUT / "hotspots.geojson").write_text(json.dumps(
    {"type": "FeatureCollection",
     "attribution": "NASA FIRMS VIIRS S-NPP, 7-day near-real-time",
     "features": feats}))
dates = sorted({r["acq_date"] for r in reg})
print(f"FIRMS Europe 7d: {len(rows)} rows | UK: {len(uk)} | region: {len(reg)}")
print(f"region dates: {dates[0] if dates else '-'} .. {dates[-1] if dates else '-'}")
