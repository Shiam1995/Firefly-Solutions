"""Step 8: drone-scan scene -> web/data/scene.json

A 16 x 10 km window over Wareham Forest, Dorset - the site of the 2020 fire,
and exactly the lowland-heath fuel this project is about. Each 500 m cell is
classified from the same real layers the gap map uses (OSM land cover, OSM
water, ONS built-up areas), so the drone in the prototype patrols a real place.

The NDVI values are SYNTHETIC and labelled as such in the UI. Real Sentinel-2
NDVI for two dates is Job 1 in the spec and needs a Copernicus Data Space
account (OAuth, not keyless), so it is not wired up here. The prototype's job
is to pin down the loop - scan, detect, compare, flag - which is what the
Unreal/AirSim build replicates with real rasters and real YOLO inference.
"""
import json, math, time, urllib.parse, urllib.request
from config import OUT, CACHE
from geom import bbox_of, point_in_polygon, Index

CENTRE = (50.7200, -2.1600)      # Wareham Forest
NX, NY = 32, 20
CELL_M = 500

lat0, lon0 = CENTRE
dlat = (CELL_M / 1000.0) / 110.574
dlon = (CELL_M / 1000.0) / (111.320 * math.cos(math.radians(lat0)))
W = lon0 - NX / 2 * dlon; S = lat0 - NY / 2 * dlat
E = W + NX * dlon; N = S + NY * dlat
print(f"scene bbox {W:.4f},{S:.4f},{E:.4f},{N:.4f}  ({NX}x{NY} cells of {CELL_M} m)")

def overpass_water():
    cf = CACHE / "osm_water_scene.json"
    if cf.exists():
        return json.loads(cf.read_text())
    q = (f'[out:json][timeout:180];(way["natural"="water"]({S},{W},{N},{E});'
         f'rel["natural"="water"]({S},{W},{N},{E});way["natural"="wetland"]({S},{W},{N},{E}););out geom;')
    for ep in ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]:
        for attempt in range(3):
            try:
                req = urllib.request.Request(ep, data=urllib.parse.urlencode({"data": q}).encode(),
                                             headers={"User-Agent": "firefly-survey-hackathon/0.1"})
                with urllib.request.urlopen(req, timeout=200) as r:
                    d = json.load(r)
                cf.write_text(json.dumps(d)); return d
            except Exception as e:
                print(f"  water {ep} attempt {attempt+1}: {e}", flush=True); time.sleep(10)
    print("  water unavailable - continuing without it")
    return {"elements": []}

def polys_from(elements):
    out = []
    for el in elements:
        rings = []
        if el["type"] == "way":
            g = el.get("geometry") or []
            if len(g) >= 4:
                rings = [[[p["lon"], p["lat"]] for p in g]]
        else:
            for m in el.get("members", []):
                if m.get("role") in ("outer", ""):
                    g = m.get("geometry") or []
                    if len(g) >= 4:
                        rings.append([[p["lon"], p["lat"]] for p in g])
        for r in rings:
            if r[0] != r[-1]:
                r.append(r[0])
            out.append({"type": "Polygon", "coordinates": [r]})
    return out

water = polys_from(overpass_water().get("elements", []))
fuel = json.loads((CACHE / "fuel_full.geojson").read_text())["features"]
urban = json.loads((OUT / "urban.geojson").read_text())["features"]

def clip(feats, getg, getw):
    out = []
    for f in feats:
        g = getg(f); b = bbox_of(g)
        if b[2] < W or b[0] > E or b[3] < S or b[1] > N:
            continue
        out.append({"bbox": b, "g": g, "w": getw(f)})
    return out

fuel_ix = Index(clip(fuel, lambda f: f["geometry"], lambda f: f["properties"]["w"]), cell=0.01)
urban_ix = Index(clip(urban, lambda f: f["geometry"], lambda f: 0), cell=0.02)
water_ix = Index(clip(water, lambda g: g, lambda g: 0), cell=0.01)
print(f"in-window: fuel {len(fuel_ix.buckets)} buckets, water polys {len(water)}")

cells = []
for iy in range(NY):
    for ix in range(NX):
        x0 = W + ix * dlon; y0 = S + iy * dlat
        cx, cy = x0 + dlon / 2, y0 + dlat / 2
        nwater = nurban = 0; wsum = 0.0; n = 0
        for sy in range(3):
            py = y0 + dlat * (sy + 0.5) / 3
            for sx in range(3):
                px = x0 + dlon * (sx + 0.5) / 3
                n += 1
                if any(point_in_polygon(px, py, w["g"]) for w in water_ix.near(px, py)):
                    nwater += 1; continue
                if any(point_in_polygon(px, py, u["g"]) for u in urban_ix.near(px, py)):
                    nurban += 1; continue
                w = 0.0
                for c in fuel_ix.near(px, py):
                    if c["w"] > w and point_in_polygon(px, py, c["g"]):
                        w = c["w"]
                wsum += w
        if nwater >= 5:
            kind = "water"
        elif nurban >= 5:
            kind = "urban"
        else:
            kind = "veg" if wsum / n > 0.15 else "bare"
        cells.append({"x": ix, "y": iy, "k": kind, "w": round(wsum / n, 3)})

scene = {"centre": [lat0, lon0], "bbox": [W, S, E, N], "nx": NX, "ny": NY,
         "cell_m": CELL_M, "place": "Wareham Forest, Dorset",
         "cells": cells}
(OUT / "scene.json").write_text(json.dumps(scene))
from collections import Counter
print("cell classes:", Counter(c["k"] for c in cells))
print(f"wrote scene.json ({len(cells)} cells)")
