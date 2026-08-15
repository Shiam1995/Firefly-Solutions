"""Step 3: urban exclusion mask -> web/data/urban.geojson

ONS Built-Up Areas (Dec 2024), Open Government Licence. Wildfire risk score is
forced to 0 inside these polygons: this project is about *rural* fire cover, and
without the mask every risk metric is dominated by towns that already have
wholetime stations.
"""
import json, urllib.parse, urllib.request
from config import OUT

SVC = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
       "main_ONS_BUA_2024_EW_V2/FeatureServer/0/query")
bbox = json.loads((OUT / "stations.geojson").read_text())["bbox"]

def page(offset):
    q = {
        "geometry": ",".join(map(str, bbox)), "geometryType": "esriGeometryEnvelope",
        "inSR": "4326", "outSR": "4326", "spatialRel": "esriSpatialRelIntersects",
        "outFields": "BUA24CD,BUA24NM,areahectar", "returnGeometry": "true",
        "f": "geojson", "resultRecordCount": "1000", "resultOffset": str(offset),
    }
    req = urllib.request.Request(SVC + "?" + urllib.parse.urlencode(q),
                                 headers={"User-Agent": "firefly-survey-hackathon/0.1"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)

feats, offset = [], 0
while True:
    d = page(offset)
    got = d.get("features", [])
    feats += got
    print(f"  +{len(got)} (total {len(feats)})", flush=True)
    if len(got) < 1000 or not d.get("properties", {}).get("exceededTransferLimit"):
        break
    offset += 1000

for f in feats:
    p = f["properties"]
    f["properties"] = {"name": p.get("BUA24NM"), "ha": round(p.get("areahectar") or 0, 1)}

(OUT / "urban.geojson").write_text(json.dumps(
    {"type": "FeatureCollection",
     "attribution": "ONS Built-Up Areas (Dec 2024), Crown copyright, OGL v3.0",
     "features": feats}))
ha = sum(f["properties"]["ha"] for f in feats)
print(f"urban mask: {len(feats)} built-up areas, {ha:,.0f} ha")
