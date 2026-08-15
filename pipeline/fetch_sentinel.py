#!/usr/bin/env python3
"""Sentinel-2 over the terrain area -> data/unreal/terrain/sentinel/

Provenance
----------
Source   : Copernicus Sentinel-2 L2A (surface reflectance), via the Earth
           Search STAC API and the AWS Open Data COG mirror. No account or key.
STAC     : https://earth-search.aws.element84.com/v1
Licence  : Copernicus open data, free use with attribution
Bands    : B02 blue, B03 green, B04 red, B08 NIR, all 10 m; SCL 20 m for cloud

Two jobs
--------
**1. Something real for the drone to look at.** The Unreal terrain is bare
LIDAR. Draping real imagery means the simulated drone images real vegetation
patterns, so the fuel-state analysis measures something that exists rather than
something painted in.

**2. The satellite baseline.** This is the comparison that makes "more detailed
than satellite" concrete rather than rhetorical. Same ground, three scales:

    Sentinel-2   10 m   this file
    EA LIDAR      1 m   fetch_terrain.py
    drone        ~cm    what the project proposes

Sentinel-2 also carries NIR, so this gives **real NDVI** -- not the RGB proxy
that fuel_state.py has to fall back on when only a consumer camera is
available. That makes it independent ground truth for the drone-derived
figures rather than a second opinion from the same method.

Dates are chosen for the curing story: a spring scene and a mid-summer scene
over the same moor, both near-cloudless, so the change is vegetation rather
than weather.
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np

from common import DATA, fail, log

STAC = "https://earth-search.aws.element84.com/v1/search"
COLLECTION = "sentinel-2-l2a"
TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OUT_DIR = os.path.join(TERRAIN_DIR, "sentinel")

BANDS = ("red", "green", "blue", "nir")


def find_scenes(bbox, start, end, max_cloud, limit=60):
    import requests
    from common import USER_AGENT
    body = {
        "collections": [COLLECTION],
        "bbox": list(bbox),
        "datetime": "%sT00:00:00Z/%sT00:00:00Z" % (start, end),
        "query": {"eo:cloud_cover": {"lt": max_cloud}},
        "limit": limit,
        "sortby": [{"field": "properties.eo:cloud_cover", "direction": "asc"}],
    }
    try:
        response = requests.post(STAC, json=body, timeout=180,
                                 headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
    except Exception as exc:
        fail("STAC search failed -- %s" % exc)
    return response.json().get("features", [])


def read_window(url, bounds_osgb):
    """Windowed read of a remote COG over the OSGB bounding box."""
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds

    with rasterio.open(url) as src:
        left, bottom, right, top = transform_bounds(
            "EPSG:27700", src.crs, *bounds_osgb, densify_pts=21)
        window = from_bounds(left, bottom, right, top, src.transform)
        data = src.read(1, window=window)
        return data, src.crs, src.window_transform(window)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2026-04-01")
    parser.add_argument("--end", default="2026-08-15")
    parser.add_argument("--max-cloud", type=float, default=15.0)
    parser.add_argument("--series", action="store_true",
                        help="keep the cleanest scene per month, not just a pair")
    args = parser.parse_args()

    manifest_path = os.path.join(TERRAIN_DIR, "terrain.json")
    if not os.path.exists(manifest_path):
        fail("terrain.json missing -- run fetch_terrain.py first")
    terrain = json.load(open(manifest_path))
    b = terrain["bounds_osgb"]
    bounds = (b["east_min"], b["north_min"], b["east_max"], b["north_max"])

    # STAC wants WGS84; convert the OSGB box.
    from rasterio.warp import transform_bounds
    wgs = transform_bounds("EPSG:27700", "EPSG:4326", *bounds, densify_pts=21)
    log("searching Sentinel-2 over %.3f,%.3f .. %.3f,%.3f" % wgs)

    scenes = find_scenes(wgs, args.start, args.end, args.max_cloud)
    if not scenes:
        fail("no Sentinel-2 scenes matched -- widen the dates or cloud limit")
    log("%d candidate scenes" % len(scenes))

    # Early scene: the cleanest available, as the green-season reference.
    # Late scene: the MOST RECENT under the cloud limit, not the cleanest.
    # Picking the cleanest late scene chose 12 July over 13 August and missed
    # a month of drying -- for "how cured is it now", recency beats tidiness.
    scenes.sort(key=lambda s: s["properties"]["datetime"])
    midpoint = scenes[len(scenes) // 2]["properties"]["datetime"]
    early = [s for s in scenes if s["properties"]["datetime"] <= midpoint]
    late = [s for s in scenes if s["properties"]["datetime"] > midpoint]

    if args.series:
        # One scene per month, the cleanest available, to build a seasonal
        # curve. A pair cannot show that UK moorland greenness bottoms out in
        # March and peaks in July, which is the whole point once the burn data
        # shows 63% of burned area falls in March-May.
        by_month = {}
        for scene in scenes:
            month = scene["properties"]["datetime"][:7]
            best = by_month.get(month)
            if (best is None or scene["properties"]["eo:cloud_cover"]
                    < best["properties"]["eo:cloud_cover"]):
                by_month[month] = scene
        chosen = [(month, by_month[month]) for month in sorted(by_month)]
    else:
        chosen = []
        if early:
            chosen.append(("early", min(
                early, key=lambda s: s["properties"]["eo:cloud_cover"])))
        if late:
            chosen.append(("late", max(
                late, key=lambda s: s["properties"]["datetime"])))
    if not chosen:
        fail("no scenes selected")

    os.makedirs(OUT_DIR, exist_ok=True)
    index = []

    for label, scene in chosen:
        date = scene["properties"]["datetime"][:10]
        cloud = scene["properties"]["eo:cloud_cover"]
        log("%s: %s, %.2f%% cloud, %s" % (label, date, cloud, scene["id"]))

        arrays = {}
        for band in BANDS:
            asset = scene["assets"].get(band)
            if asset is None:
                fail("scene %s has no %r asset" % (scene["id"], band))
            data, crs, _ = read_window(asset["href"], bounds)
            arrays[band] = data.astype(np.float32)
            log("  %-6s %s from %s" % (band, data.shape, crs))

        shapes = {a.shape for a in arrays.values()}
        if len(shapes) != 1:
            fail("bands came back at different sizes: %r" % shapes)

        # Scene-level cloud cover describes the whole 110 km tile and says
        # nothing about this 8 km window. SCL is the per-pixel classification,
        # so check the window itself: 8/9 cloud, 10 cirrus, 3 shadow, 11 snow.
        # Snow matters here: this Pennine moor under January snow returned a
        # mean NDVI of 0.033 with values to -0.99. That is snow, not bare fuel,
        # and unmasked it reads as an extreme dryness signal in exactly the
        # wrong direction.
        window_cloud = None
        if "scl" in scene["assets"]:
            scl, _, _ = read_window(scene["assets"]["scl"]["href"], bounds)
            bad = np.isin(scl, (3, 8, 9, 10, 11))
            window_cloud = 100.0 * bad.sum() / bad.size
            log("  window cloud/shadow/snow: %.2f%% (scene-wide %.2f%%)"
                % (window_cloud, cloud))
            if window_cloud > 20.0:
                log("  WARNING: this window is %.0f%% cloud -- NDVI here is "
                    "unreliable" % window_cloud)
            # Exclude cloudy pixels rather than averaging cloud brightness into
            # a vegetation figure. SCL is 20 m and the bands are 10 m, so the
            # mask must be resampled -- an equality guard here silently skipped
            # masking entirely and let cloud into the NDVI statistics.
            target = arrays["red"].shape
            if bad.shape != target:
                yi = (np.arange(target[0]) * bad.shape[0] // target[0]).clip(
                    0, bad.shape[0] - 1)
                xi = (np.arange(target[1]) * bad.shape[1] // target[1]).clip(
                    0, bad.shape[1] - 1)
                bad = bad[np.ix_(yi, xi)]
            for band in arrays:
                arrays[band] = np.where(bad, np.nan, arrays[band])

        # L2A surface reflectance is scaled by 10000.
        red = arrays["red"] / 10000.0
        nir = arrays["nir"] / 10000.0
        denom = nir + red
        ndvi = np.where(np.abs(denom) > 1e-6, (nir - red) / denom, np.nan)

        valid = np.isfinite(ndvi)
        log("  NDVI %.3f to %.3f, mean %.3f over %d px"
            % (np.nanmin(ndvi), np.nanmax(ndvi), np.nanmean(ndvi), valid.sum()))

        # True-colour texture for draping. Reflectance rarely exceeds ~0.3 over
        # vegetation, so a fixed stretch keeps the two dates comparable --
        # per-image autocontrast would hide the very change we are looking for.
        from PIL import Image
        STRETCH = 0.3
        rgb = np.dstack([arrays["red"], arrays["green"], arrays["blue"]]) / 10000.0
        rgb8 = np.clip(rgb / STRETCH, 0, 1)
        rgb8 = (np.power(rgb8, 1 / 2.2) * 255).astype(np.uint8)
        rgb_path = os.path.join(OUT_DIR, "rgb_%s.png" % date)
        Image.fromarray(rgb8).save(rgb_path)

        np.save(os.path.join(OUT_DIR, "ndvi_%s.npy" % date),
                ndvi.astype(np.float32))

        # NDVI visualisation, brown to green on a fixed scale.
        norm = np.clip((np.nan_to_num(ndvi, nan=0.0) + 0.1) / 0.9, 0, 1)
        vis = np.dstack([
            (200 - 140 * norm), (120 + 100 * norm), (60 + 30 * norm)
        ]).astype(np.uint8)
        Image.fromarray(vis).save(os.path.join(OUT_DIR, "ndvi_%s.png" % date))

        index.append({
            "window_cloud_pct": (round(window_cloud, 2) if window_cloud is not None else None),
            "label": label,
            "date": date,
            "scene_id": scene["id"],
            "cloud_cover": cloud,
            "shape": list(arrays["red"].shape),
            "metres_per_pixel": 10,
            "ndvi_mean": round(float(np.nanmean(ndvi)), 4),
            "ndvi_min": round(float(np.nanmin(ndvi)), 4),
            "ndvi_max": round(float(np.nanmax(ndvi)), 4),
            "rgb_png": os.path.basename(rgb_path),
            "ndvi_npy": "ndvi_%s.npy" % date,
            "ndvi_png": "ndvi_%s.png" % date,
        })

    if len(index) == 2:
        delta = index[1]["ndvi_mean"] - index[0]["ndvi_mean"]
        log("mean NDVI %s -> %s: %+.4f"
            % (index[0]["date"], index[1]["date"], delta))

    payload = {
        "source": "Copernicus Sentinel-2 L2A via Earth Search / AWS Open Data",
        "stac": STAC,
        "licence": "Copernicus open data, free use with attribution",
        "bounds_osgb": b,
        "resolution_note": ("Sentinel-2 is 10 m per pixel. The EA LIDAR terrain "
                            "in the parent directory is 1 m. That ratio is the "
                            "resolution argument, on the same ground."),
        "scenes": index,
    }
    with open(os.path.join(OUT_DIR, "sentinel.json"), "w") as fh:
        json.dump(payload, fh, indent=2)
    log("wrote %s" % os.path.join(OUT_DIR, "sentinel.json"))


if __name__ == "__main__":
    main()
