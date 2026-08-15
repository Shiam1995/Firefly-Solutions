"""Step 10: UK land mask / country boundaries -> web/data/uk_land.geojson

ONS Countries (Dec 2021) UK, BGC = generalised and clipped to the coastline.
Used to (a) keep the national grid on land, and (b) tell which country a station
is in, which decides whether authoritative crewing data exists for it.
"""
import json, urllib.parse, urllib.request
from config import OUT, CACHE
from simplify import simplify_geom

SVC = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/"
       "Countries_December_2021_UK_BGC_2022/FeatureServer/0/query")

q = {"where": "1=1", "outFields": "CTRY21CD,CTRY21NM", "outSR": "4326",
     "returnGeometry": "true", "f": "geojson", "resultRecordCount": "100"}
req = urllib.request.Request(SVC + "?" + urllib.parse.urlencode(q),
                             headers={"User-Agent": "firefly-survey-hackathon/0.1"})
with urllib.request.urlopen(req, timeout=300) as r:
    d = json.load(r)
(CACHE / "uk_countries_raw.geojson").write_text(json.dumps(d))
print("countries:", [f["properties"]["CTRY21NM"] for f in d["features"]])

feats = []
for f in d["features"]:
    g = simplify_geom(f["geometry"], eps=0.002, nd=4)   # ~200 m: a national mask
    if g:
        feats.append({"type": "Feature", "geometry": g,
                      "properties": {"name": f["properties"]["CTRY21NM"],
                                     "code": f["properties"]["CTRY21CD"]}})

(OUT / "uk_land.geojson").write_text(json.dumps(
    {"type": "FeatureCollection",
     "attribution": "ONS Countries (Dec 2021), Crown copyright, OGL v3.0",
     "features": feats}))
print(f"wrote uk_land.geojson: {len(feats)} countries")
