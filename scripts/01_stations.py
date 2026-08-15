"""Step 1: fire stations -> web/data/stations.geojson

Source: MHCLG fire station list (as at end Sept 2025), reformatted by Owen
Boswarva. Open Government Licence v3.0.
"""
import csv, json
from config import RAW, OUT, CORE_FRS, BUFFER_DEG

rows = list(csv.DictReader(open(RAW / "FRS_STATIONS_ENG_202509.csv")))
for r in rows:
    r["LAT"], r["LNG"] = float(r["LAT"]), float(r["LNG"])
    r["STNTYPE"] = r["STNTYPE"].strip().title()   # source has 'Mixed ', 'MIxed'

core = [r for r in rows if r["FRSNM"] == CORE_FRS]
lons = [r["LNG"] for r in core]; lats = [r["LAT"] for r in core]
bbox = [min(lons) - BUFFER_DEG, min(lats) - BUFFER_DEG,
        max(lons) + BUFFER_DEG, max(lats) + BUFFER_DEG]

sel = [r for r in rows if bbox[0] <= r["LNG"] <= bbox[2] and bbox[1] <= r["LAT"] <= bbox[3]]

feats = []
for i, r in enumerate(sorted(sel, key=lambda r: (r["FRSNM"], r["STNNM"]))):
    feats.append({
        "type": "Feature",
        "id": i,
        "geometry": {"type": "Point", "coordinates": [r["LNG"], r["LAT"]]},
        "properties": {
            "id": i, "name": r["STNNM"], "frs": r["FRSNM"], "type": r["STNTYPE"],
            "address": r["STNADDR"], "postcode": r["STNPC"],
            "core": r["FRSNM"] == CORE_FRS,
        },
    })

fc = {"type": "FeatureCollection", "bbox": bbox,
      "attribution": "Crown copyright 2026, MHCLG / Owen Boswarva, OGL v3.0",
      "features": feats}
(OUT / "stations.geojson").write_text(json.dumps(fc))
print(f"stations: {len(feats)} ({sum(f['properties']['core'] for f in feats)} core {CORE_FRS})")
print("bbox: %.3f,%.3f,%.3f,%.3f" % tuple(bbox))
