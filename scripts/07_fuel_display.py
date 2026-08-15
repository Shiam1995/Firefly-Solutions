"""Step 7: display-weight fuel layer -> web/data/fuel.geojson

The full OSM fuel layer is ~42 MB / 132k polygons. That is the right input for
the risk grid but far too heavy to ship to a browser. Here we drop polygons
below a minimum area and simplify harder: the map only needs to *show* where the
fuel is, and the numbers come from the precomputed grid either way.
"""
import json, math
from config import OUT, CACHE
from geom import ring_area_deg
from simplify import simplify_geom

MIN_HA = 8.0
src = json.loads((CACHE / "fuel_full.geojson").read_text())
lat0 = 51.0
deg2_to_ha = (111.320 * math.cos(math.radians(lat0))) * 110.574 * 100

out = []
for f in src["features"]:
    rings = f["geometry"]["coordinates"]
    if not rings:
        continue
    if ring_area_deg(rings[0]) * deg2_to_ha < MIN_HA:
        continue
    g = simplify_geom(f["geometry"], eps=0.0008, nd=5)
    if g:
        out.append({"type": "Feature", "geometry": g,
                    "properties": {"w": f["properties"]["w"]}})

src["features"] = out
(OUT / "fuel.geojson").write_text(json.dumps(src))
print(f"fuel display: {len(out)} of {len(json.loads((CACHE/'fuel_full.geojson').read_text())['features'])} polygons (>= {MIN_HA} ha)")
