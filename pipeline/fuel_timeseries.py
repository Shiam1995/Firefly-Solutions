#!/usr/bin/env python3
"""Fuel-state trajectory per gap cell -> data/fuel_timeseries.json

Takes every clean monthly Sentinel-2 scene over the terrain area, computes
NDVI on the OSGB grid, and reduces it to a per-gap-cell time series. That turns
the gap layer's score from a purely historical statistic into something with a
current value and a direction of travel.

Why a trajectory rather than a snapshot
---------------------------------------
One NDVI reading says almost nothing on its own -- 0.48 is alarming in July and
unremarkable in March. The signal is the shape: how far a cell has dropped from
its own green-season peak, and whether it is drying or recovering. That is
exactly what repeat drone survey would give at metre scale, and what a single
satellite pass cannot.

Cured fraction here uses the same NGRDI rule as `fuel_state.py` so the
satellite series and the drone frames are measured the same way and can be
compared without a units argument. NDVI is reported alongside because the
satellite has a NIR band and is the better instrument when it is available.

Cloud and snow are excluded per pixel via SCL, and a cell with too little clear
ground in a month is reported as null rather than as a number derived from four
valid pixels.
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np

from common import DATA, fail, log
from make_sim_textures import warp_to_osgb

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OSGB = "EPSG:27700"
GRID = 1024
MIN_CLEAR_FRAC = 0.5     # a cell needs half its pixels clear to be reported
WATER_NIR_MAX = 0.03


def scene_assets(scene_id):
    import requests
    from common import USER_AGENT
    resp = requests.post("https://earth-search.aws.element84.com/v1/search",
                         json={"collections": ["sentinel-2-l2a"],
                               "ids": [scene_id], "limit": 1},
                         timeout=180, headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    feats = resp.json().get("features", [])
    if not feats:
        fail("could not resolve scene %s" % scene_id)
    return feats[0]["assets"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--band", default="15min")
    args = parser.parse_args()

    import geopandas as gpd

    tmeta = json.load(open(os.path.join(TERRAIN_DIR, "terrain.json")))
    b = tmeta["bounds_osgb"]
    bounds = (b["east_min"], b["north_min"], b["east_max"], b["north_max"])

    smeta = json.load(open(os.path.join(TERRAIN_DIR, "sentinel", "sentinel.json")))
    scenes = sorted(smeta["scenes"], key=lambda s: s["date"])
    log("%d scenes in the series" % len(scenes))

    # Gap cells inside the window.
    gap = gpd.read_file(os.path.join(DATA, "gap_layer_%s.geojson" % args.band)
                        ).to_crs(OSGB)
    gx = gap.geometry.centroid.x.to_numpy()
    gy = gap.geometry.centroid.y.to_numpy()
    inside = np.where((gx >= b["east_min"]) & (gx <= b["east_max"]) &
                      (gy >= b["north_min"]) & (gy <= b["north_max"]))[0]
    if not len(inside):
        fail("no gap cells inside the terrain window")
    log("%d gap cells inside the window" % len(inside))

    # Which grid pixel belongs to which cell.
    east = np.linspace(b["east_min"], b["east_max"], GRID)
    north = np.linspace(b["north_max"], b["north_min"], GRID)
    EE, NN = np.meshgrid(east, north)
    cell_of = np.full((GRID, GRID), -1, dtype=int)
    for k in inside:
        m = (np.abs(EE - gx[k]) <= 1000) & (np.abs(NN - gy[k]) <= 1000)
        cell_of[m] = k

    series = {int(k): {"cell_index": int(k),
                       "historical_score": round(float(gap.iloc[k]["score"]), 4),
                       "easting": round(float(gx[k]), 1),
                       "northing": round(float(gy[k]), 1),
                       "months": []} for k in inside}

    for scene in scenes:
        assets = scene_assets(scene["scene_id"])
        red = warp_to_osgb(assets["red"]["href"], bounds, GRID) / 10000.0
        nir = warp_to_osgb(assets["nir"]["href"], bounds, GRID) / 10000.0
        green = warp_to_osgb(assets["green"]["href"], bounds, GRID) / 10000.0
        scl = warp_to_osgb(assets["scl"]["href"], bounds, GRID)

        bad = np.isin(np.rint(scl).astype(int), (3, 8, 9, 10, 11))
        water = nir < WATER_NIR_MAX
        usable = ~bad & ~water

        ndvi = np.where(np.abs(nir + red) > 1e-6, (nir - red) / (nir + red), np.nan)
        # Same NGRDI rule as the drone-frame analysis.
        ngrdi = np.where(np.abs(green + red) > 1e-6,
                         (green - red) / (green + red), np.nan)
        cured = ngrdi <= 0.02

        log("%s: %.1f%% usable (%.1f%% cloud/snow, %.1f%% water)"
            % (scene["date"], 100 * usable.mean(), 100 * bad.mean(),
               100 * water.mean()))

        for k in inside:
            m = (cell_of == k)
            clear = m & usable
            frac = clear.sum() / max(m.sum(), 1)
            if frac < MIN_CLEAR_FRAC:
                series[int(k)]["months"].append(
                    {"date": scene["date"], "ndvi": None, "cured": None,
                     "clear_frac": round(float(frac), 3),
                     "note": "too little clear ground to report"})
                continue
            series[int(k)]["months"].append({
                "date": scene["date"],
                "ndvi": round(float(np.nanmean(ndvi[clear])), 4),
                "cured": round(float(cured[clear].mean()), 4),
                "clear_frac": round(float(frac), 3),
            })

    # --- trajectory per cell ---------------------------------------------
    for k, rec in series.items():
        vals = [(m["date"], m["ndvi"]) for m in rec["months"] if m["ndvi"] is not None]
        if len(vals) < 2:
            rec["peak_ndvi"] = rec["latest_ndvi"] = rec["drop_from_peak"] = None
            rec["trend"] = "insufficient clear data"
            continue
        peak_date, peak = max(vals, key=lambda v: v[1])
        latest_date, latest = vals[-1]
        rec["peak_ndvi"] = peak
        rec["peak_date"] = peak_date
        rec["latest_ndvi"] = latest
        rec["latest_date"] = latest_date
        rec["drop_from_peak"] = round(peak - latest, 4)
        recent = [v for _, v in vals[-3:]]
        slope = (recent[-1] - recent[0]) / max(len(recent) - 1, 1)
        rec["recent_slope"] = round(float(slope), 4)
        rec["trend"] = ("drying" if slope < -0.01
                        else "greening" if slope > 0.01 else "stable")

    trends = {}
    for rec in series.values():
        trends[rec["trend"]] = trends.get(rec["trend"], 0) + 1
    log("trend across %d cells: %s" % (len(series), trends))

    ndvis = [r["latest_ndvi"] for r in series.values() if r.get("latest_ndvi")]
    if ndvis:
        log("latest NDVI %.3f to %.3f, mean %.3f"
            % (min(ndvis), max(ndvis), float(np.mean(ndvis))))
    drops = [r["drop_from_peak"] for r in series.values()
             if r.get("drop_from_peak") is not None]
    if drops:
        log("drop from own peak: %.3f to %.3f, mean %.3f"
            % (min(drops), max(drops), float(np.mean(drops))))

    payload = {
        "band": args.band,
        "grid": GRID,
        "bounds_osgb": b,
        "method": {
            "ndvi": "Sentinel-2 (nir - red)/(nir + red)",
            "cured": "NGRDI <= 0.02, the same rule fuel_state.py applies to "
                     "drone frames, so the two are comparable",
            "masking": "SCL cloud/shadow/cirrus/snow plus NIR < %.2f water"
                       % WATER_NIR_MAX,
            "min_clear_frac": MIN_CLEAR_FRAC,
        },
        "note": "a single NDVI value means little; the trajectory is the "
                "signal -- how far a cell has fallen from its own green-season "
                "peak and which way it is moving",
        "cells": [series[int(k)] for k in inside],
    }
    with open(os.path.join(DATA, "fuel_timeseries.json"), "w") as fh:
        json.dump(payload, fh, indent=1)
    log("wrote data/fuel_timeseries.json")


if __name__ == "__main__":
    main()
