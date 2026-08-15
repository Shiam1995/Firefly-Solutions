#!/usr/bin/env python3
"""Survey flight plan over the highest-risk ground -> data/patrol_route.*

Plans a real sortie: launch from a hub, transit to the worst gap cell in range,
fly a lawnmower pattern at thermal-sensor spacing, and return -- all inside the
usable endurance from drone_model.py.

Terrain following
-----------------
Altitude is AGL, not a flat ceiling. Every waypoint samples the 1 m LIDAR
heightmap and sits at terrain + AGL, because the UK CAA open-category limit of
120 m is measured above the surface, and this ground climbs 407 m across 8 km.
A constant-altitude plan would be 120 m over the valley and skimming the ridge.

Why the lawnmower is spaced on thermal
--------------------------------------
The H20T thermal swath is 69 m at 120 m altitude against the wide camera's
170 m. A survey that must produce thermal coverage flies to the thermal
footprint, so the RGB pass is heavily overlapped and the sortie takes about
2.5x longer than an RGB-only plan would suggest. Sidelap is applied on top,
because adjacent strips must overlap or the "coverage" has gaps in it.

Output
------
`data/patrol_route.geojson`  WGS84, for the web map
`data/unreal/patrol_route.json`  metres from the shared origin, X=north Y=east,
                                 with absolute altitudes, for the simulation
"""

from __future__ import annotations

import argparse
import json
import math
import os

import numpy as np

from common import DATA, WGS84, fail, log

import drone_model

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OSGB = "EPSG:27700"

AGL_M = 120.0          # UK CAA open-category ceiling, above the surface
SIDELAP = 0.20         # strips must overlap or coverage has holes in it
TURN_PENALTY_S = 6.0   # decelerate, yaw 180, accelerate at each strip end


def load_terrain():
    path = os.path.join(TERRAIN_DIR, "terrain.json")
    if not os.path.exists(path):
        fail("terrain.json missing -- run fetch_terrain.py first")
    meta = json.load(open(path))
    from PIL import Image
    raw = np.asarray(Image.open(os.path.join(TERRAIN_DIR, "heightmap.png"))
                     ).astype(np.float64)
    e = meta["elevation_m"]
    per_m = 128.0 / (meta["unreal_landscape"]["scale_z"] / 100.0)
    elevation = (raw - 32768) / per_m + e["mid"]
    return meta, elevation


def sample_elevation(elevation, meta, easting, northing) -> float:
    """Nearest-sample terrain height at an OSGB coordinate."""
    b = meta["bounds_osgb"]
    n = elevation.shape[0]
    fx = (easting - b["east_min"]) / (b["east_max"] - b["east_min"])
    fy = (b["north_max"] - northing) / (b["north_max"] - b["north_min"])
    j = int(round(np.clip(fx, 0, 1) * (n - 1)))
    i = int(round(np.clip(fy, 0, 1) * (n - 1)))
    return float(elevation[i, j])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--band", default="15min")
    parser.add_argument("--agl", type=float, default=AGL_M)
    parser.add_argument("--sensor", default="thermal", choices=("thermal", "wide"))
    args = parser.parse_args()

    import geopandas as gpd

    meta, elevation = load_terrain()
    b = meta["bounds_osgb"]

    # --- what we can fly -------------------------------------------------
    end = drone_model.usable_endurance_min()
    cruise = end["effective_cruise_ms"]
    budget_s = end["usable_min"] * 60.0
    fp = drone_model.sensor_footprint(drone_model.SENSORS[args.sensor], args.agl)
    spacing = fp["swath_m"] * (1.0 - SIDELAP)
    log("%s at %.0f m AGL: swath %.1f m, GSD %.2f cm/px, strip spacing %.1f m"
        % (fp["sensor"], args.agl, fp["swath_m"], fp["gsd_cm"], spacing))
    log("budget %.1f min at %.2f m/s effective" % (end["usable_min"], cruise))

    # --- pick the target: worst gap cell inside the terrain --------------
    gap = gpd.read_file(os.path.join(DATA, "gap_layer_%s.geojson" % args.band)
                        ).to_crs(OSGB)
    cx = gap.geometry.centroid.x.to_numpy()
    cy = gap.geometry.centroid.y.to_numpy()
    inside = ((cx >= b["east_min"]) & (cx <= b["east_max"]) &
              (cy >= b["north_min"]) & (cy <= b["north_max"]))
    if not inside.any():
        fail("no gap cells inside the terrain area")
    sub = gap[inside].copy()
    sub["cx"], sub["cy"] = cx[inside], cy[inside]
    target = sub.loc[sub["score"].idxmax()]
    log("target cell: score %.2f at E%.0f N%.0f (%d candidates in area)"
        % (target["score"], target["cx"], target["cy"], len(sub)))

    # Hub: the lowest ground within 3 km of the target. Valley floors are
    # where the access roads and power are; nobody sites a hangar on a summit.
    ring = sub[(np.hypot(sub["cx"] - target["cx"], sub["cy"] - target["cy"])
                <= 3000)]
    candidates = [(target["cx"], target["cy"])] + [
        (r["cx"], r["cy"]) for _, r in ring.iterrows()]
    hub_e, hub_n = min(candidates,
                       key=lambda p: sample_elevation(elevation, meta, *p))
    hub_z = sample_elevation(elevation, meta, hub_e, hub_n)
    log("hub at E%.0f N%.0f, ground %.0f m (lowest of %d nearby candidates)"
        % (hub_e, hub_n, hub_z, len(candidates)))

    # --- lawnmower over the target cell ----------------------------------
    half = 1000.0     # 2 km cell
    e0, e1 = target["cx"] - half, target["cx"] + half
    n0, n1 = target["cy"] - half, target["cy"] + half

    strips = max(int(math.ceil((n1 - n0) / spacing)), 1)
    log("lawnmower: %d strips of %.0f m at %.0f m spacing"
        % (strips, e1 - e0, spacing))

    transit = math.hypot(target["cx"] - hub_e, target["cy"] - hub_n)
    transit_s = 2.0 * transit / cruise
    log("transit %.2f km each way, %.1f min round trip"
        % (transit / 1000.0, transit_s / 60.0))

    survey_budget = budget_s - transit_s
    if survey_budget <= 0:
        fail("no endurance left after transit -- the target is out of range")

    waypoints = []
    elapsed = transit_s / 2.0
    flown = 0.0
    truncated = False

    for s in range(strips):
        north = n0 + (s + 0.5) * spacing
        if north > n1:
            break
        leg = [(e0, north), (e1, north)] if s % 2 == 0 else [(e1, north), (e0, north)]
        leg_s = (e1 - e0) / cruise + TURN_PENALTY_S
        if elapsed + leg_s + transit_s / 2.0 > budget_s:
            truncated = True
            break
        for east, nth in leg:
            ground = sample_elevation(elevation, meta, east, nth)
            waypoints.append({
                "easting": round(east, 1), "northing": round(nth, 1),
                "ground_m": round(ground, 1),
                "altitude_m": round(ground + args.agl, 1),
                "t_s": round(elapsed, 1),
            })
        elapsed += leg_s
        flown += (e1 - e0)

    if not waypoints:
        fail("endurance does not allow even one survey strip")

    covered_km2 = flown * fp["swath_m"] / 1e6
    cell_km2 = (2 * half) ** 2 / 1e6
    log("%d waypoints, %d strips flown, %.2f km2 imaged of a %.0f km2 cell "
        "(%.0f%%)%s" % (len(waypoints), len(waypoints) // 2, covered_km2,
                        cell_km2, 100 * covered_km2 / cell_km2,
                        " -- TRUNCATED by endurance" if truncated else ""))
    log("sortie %.1f min of %.1f usable" % ((elapsed + transit_s / 2) / 60.0,
                                            end["usable_min"]))

    grounds = [w["ground_m"] for w in waypoints]
    log("terrain under route: %.0f to %.0f m, so a flat-altitude plan would "
        "vary %.0f m AGL" % (min(grounds), max(grounds), max(grounds) - min(grounds)))

    # --- outputs ----------------------------------------------------------
    pts = gpd.GeoSeries(
        gpd.points_from_xy([w["easting"] for w in waypoints],
                           [w["northing"] for w in waypoints]),
        crs=OSGB).to_crs(WGS84)
    hub_wgs = gpd.GeoSeries(gpd.points_from_xy([hub_e], [hub_n]),
                            crs=OSGB).to_crs(WGS84)

    coords = [[round(p.x, 6), round(p.y, 6), w["altitude_m"]]
              for p, w in zip(pts, waypoints)]
    features = [{
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": coords},
        "properties": {"kind": "survey_route", "sensor": fp["sensor"],
                       "agl_m": args.agl, "strips": len(waypoints) // 2,
                       "sortie_min": round((elapsed + transit_s / 2) / 60.0, 1),
                       "covered_km2": round(covered_km2, 3),
                       "truncated_by_endurance": truncated},
    }, {
        "type": "Feature",
        "geometry": {"type": "Point",
                     "coordinates": [round(hub_wgs.x.iloc[0], 6),
                                     round(hub_wgs.y.iloc[0], 6)]},
        "properties": {"kind": "hub", "ground_m": round(hub_z, 1)},
    }]
    out = {"type": "FeatureCollection", "features": features,
           "provenance": {
               "route": "computed by patrol_planner.py",
               "airframe": drone_model.AIRFRAME["model"],
               "sensor": fp,
               "endurance": end,
               "terrain": "EA LIDAR Composite DTM 1m, altitudes are AGL over "
                          "sampled ground elevation"}}
    with open(os.path.join(DATA, "patrol_route.geojson"), "w") as fh:
        json.dump(out, fh, indent=1)
    log("wrote data/patrol_route.geojson")

    # Unreal space: metres from the shared origin, X=north Y=east Z=up.
    origin = json.load(open(os.path.join(DATA, "unreal", "manifest.json"))
                       )["origin_osgb"]
    sim = {
        "origin_osgb": origin,
        "axis_mapping": "X = north, Y = east, Z = up; metres",
        "uu_per_metre": 100.0,
        "agl_m": args.agl,
        "sensor": fp,
        "hub": {"x": round(hub_n - origin["northing"], 2),
                "y": round(hub_e - origin["easting"], 2),
                "z": round(hub_z, 2)},
        "waypoints": [{"x": round(w["northing"] - origin["northing"], 2),
                       "y": round(w["easting"] - origin["easting"], 2),
                       "z": round(w["altitude_m"], 2),
                       "ground_z": round(w["ground_m"], 2),
                       "t_s": w["t_s"]} for w in waypoints],
    }
    with open(os.path.join(DATA, "unreal", "patrol_route.json"), "w") as fh:
        json.dump(sim, fh, indent=1)
    log("wrote data/unreal/patrol_route.json")


if __name__ == "__main__":
    main()
