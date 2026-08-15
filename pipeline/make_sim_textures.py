#!/usr/bin/env python3
"""Textures for the Unreal scene -> data/unreal/terrain/textures/

Produces two rasters aligned exactly to the terrain's OSGB bounds:

  `albedo_<date>.png`   true colour, what the drone's RGB camera sees
  `thermal_<date>.png`  a synthetic surface-temperature field

Reprojection, not resampling
----------------------------
Sentinel-2 COGs are on a UTM grid (EPSG:32630 here) and the terrain is OSGB
(EPSG:27700). Those grids are rotated relative to each other by grid
convergence -- a degree or two across the UK. Cropping the UTM array and
stretching it onto an OSGB mesh would smear every feature sideways by tens of
metres, which is more than the drone's entire 69 m thermal swath. So the bands
are warped into an OSGB grid that matches the terrain bounds cell for cell.

The synthetic thermal field
---------------------------
There is no thermal satellite imagery at this resolution to drape, so the
thermal channel is *modelled*, and the model is the same physics the analysis
relies on: dry fuel has little water to evaporate, so under the same sun it
runs hotter than green vegetation. Temperature is therefore driven by NDVI --
low NDVI (cured, dead, bare) reads hot, high NDVI (green, transpiring) reads
cool -- plus a terrain aspect term, because a south-facing slope in the
northern hemisphere absorbs more insolation than a north-facing one.

This is explicitly a model, not a measurement. It exists so the capture and
analysis loop can be exercised end to end against a field whose ground truth
is known. Nothing derived from it should be presented as observed temperature.
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np

from common import DATA, fail, log

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OUT_DIR = os.path.join(TERRAIN_DIR, "textures")
OSGB = "EPSG:27700"

# Plausible clear-day surface temperatures for a UK upland in spring. The
# spread matters for the analysis, not the absolute values.
T_GREEN_C = 14.0      # transpiring vegetation, evaporative cooling
T_CURED_C = 32.0      # dead litter, dry, no evaporation
ASPECT_SWING_C = 4.0  # south-facing versus north-facing
T_WATER_C = 11.0      # reservoirs: high thermal mass, evaporatively cooled
WATER_NIR_MAX = 0.03  # water absorbs NIR; vegetation here medians at 0.22


def warp_to_osgb(url, bounds, size):
    """Read a remote band and warp it onto the terrain's OSGB grid."""
    import rasterio
    from rasterio.warp import calculate_default_transform, reproject, Resampling
    from rasterio.transform import from_bounds as transform_from_bounds
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds as window_from_bounds

    dst_transform = transform_from_bounds(bounds[0], bounds[1], bounds[2],
                                          bounds[3], size, size)
    dst = np.zeros((size, size), dtype=np.float32)

    with rasterio.open(url) as src:
        left, bottom, right, top = transform_bounds(
            OSGB, src.crs, *bounds, densify_pts=21)
        # Pad the source window so warping has data at the edges.
        pad = 200.0
        window = window_from_bounds(left - pad, bottom - pad, right + pad,
                                    top + pad, src.transform)
        data = src.read(1, window=window).astype(np.float32)
        src_transform = src.window_transform(window)
        reproject(source=data, destination=dst,
                  src_transform=src_transform, src_crs=src.crs,
                  dst_transform=dst_transform, dst_crs=OSGB,
                  resampling=Resampling.bilinear)
    return dst


def terrain_aspect(elevation, metres_per_sample):
    """Cosine of how south-facing each cell is, in -1..1."""
    gy, gx = np.gradient(elevation.astype(np.float64), metres_per_sample)
    # Row 0 is north, so +gy points south.
    slope = np.hypot(gx, gy)
    with np.errstate(invalid="ignore", divide="ignore"):
        southness = np.where(slope > 1e-9, gy / np.maximum(slope, 1e-9), 0.0)
    return np.clip(southness, -1, 1)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default=None,
                        help="scene date from sentinel.json; default = the "
                             "lowest-NDVI clean scene, i.e. peak fuel dryness")
    parser.add_argument("--size", type=int, default=2048)
    args = parser.parse_args()

    tmeta = json.load(open(os.path.join(TERRAIN_DIR, "terrain.json")))
    b = tmeta["bounds_osgb"]
    bounds = (b["east_min"], b["north_min"], b["east_max"], b["north_max"])

    spath = os.path.join(TERRAIN_DIR, "sentinel", "sentinel.json")
    if not os.path.exists(spath):
        fail("sentinel.json missing -- run fetch_sentinel.py first")
    smeta = json.load(open(spath))

    clean = [s for s in smeta["scenes"]
             if (s.get("window_cloud_pct") or 0) < 10.0]
    if not clean:
        fail("no scene in sentinel.json has a clear window")
    if args.date:
        chosen = next((s for s in clean if s["date"] == args.date), None)
        if chosen is None:
            fail("date %s not among the clean scenes: %s"
                 % (args.date, [s["date"] for s in clean]))
    else:
        # Lowest NDVI = most cured = the state that matters for fire risk.
        chosen = min(clean, key=lambda s: s["ndvi_mean"])
    log("using %s (NDVI mean %.3f, window cloud %.2f%%)"
        % (chosen["date"], chosen["ndvi_mean"], chosen.get("window_cloud_pct")))

    # Re-read the bands so they can be warped rather than stretched.
    import requests
    from common import USER_AGENT
    body = {"collections": ["sentinel-2-l2a"], "ids": [chosen["scene_id"]],
            "limit": 1}
    resp = requests.post("https://earth-search.aws.element84.com/v1/search",
                         json=body, timeout=180,
                         headers={"User-Agent": USER_AGENT})
    resp.raise_for_status()
    feats = resp.json().get("features", [])
    if not feats:
        fail("could not re-resolve scene %s" % chosen["scene_id"])
    assets = feats[0]["assets"]

    size = args.size
    bands = {}
    for band in ("red", "green", "blue", "nir"):
        bands[band] = warp_to_osgb(assets[band]["href"], bounds, size)
        log("warped %-5s to %dx%d on the OSGB grid" % (band, size, size))

    red = bands["red"] / 10000.0
    nir = bands["nir"] / 10000.0
    denom = nir + red
    ndvi = np.where(np.abs(denom) > 1e-6, (nir - red) / denom, 0.0)
    log("warped NDVI %.3f to %.3f, mean %.3f"
        % (ndvi.min(), ndvi.max(), ndvi.mean()))

    os.makedirs(OUT_DIR, exist_ok=True)
    from PIL import Image

    # Albedo. Fixed stretch, matching fetch_sentinel, so dates stay comparable.
    STRETCH = 0.3
    rgb = np.dstack([bands["red"], bands["green"], bands["blue"]]) / 10000.0
    rgb8 = (np.power(np.clip(rgb / STRETCH, 0, 1), 1 / 2.2) * 255).astype(np.uint8)
    albedo_path = os.path.join(OUT_DIR, "albedo_%s.png" % chosen["date"])
    Image.fromarray(rgb8).save(albedo_path)
    log("wrote %s" % os.path.basename(albedo_path))

    # Thermal. NDVI drives it; terrain aspect modulates it.
    raw = np.asarray(Image.open(os.path.join(TERRAIN_DIR, "heightmap.png"))
                     ).astype(np.float64)
    e = tmeta["elevation_m"]
    per_m = 128.0 / (tmeta["unreal_landscape"]["scale_z"] / 100.0)
    elevation = (raw - 32768) / per_m + e["mid"]
    if elevation.shape[0] != size:
        idx = np.linspace(0, elevation.shape[0] - 1, size).astype(int)
        elevation = elevation[np.ix_(idx, idx)]
    southness = terrain_aspect(elevation, tmeta["metres_per_sample"])

    # Water first, or it poisons everything downstream. Open water has
    # NEGATIVE NDVI, so a naive dryness = f(-NDVI) rates the reservoirs as the
    # driest, hottest ground in the scene -- this catchment holds Dovestone,
    # Chew and Yeoman Hey, so the model would have put maximum fire risk on
    # several square kilometres of water. NDWI separates it properly.
    # NDWI was tried first and fails on this scene: over the reservoirs green
    # reads 0.0053 and NIR 0.0117, so NDWI is -0.36, not positive. At half a
    # percent reflectance the index is dominated by atmospheric-correction
    # residuals rather than physics, and NDWI > 0 caught 0.00% of the water.
    #
    # Low NIR is the robust test. Water absorbs near-infrared almost
    # completely; vegetation here sits at a 0.22 median. Validated on this
    # scene: NIR < 0.03 captures 98.8% of the darkest 1% of pixels (the
    # reservoirs) and covers 1.05% of the scene, which is the right order for
    # this catchment -- Dovestone, Chew and Yeoman Hey.
    water = nir < WATER_NIR_MAX
    log("water: %.2f%% of the scene (NIR < %.2f)"
        % (100.0 * water.sum() / water.size, WATER_NIR_MAX))

    # NDVI 0.1 (cured) .. 0.8 (lush) spans the temperature range.
    dryness = np.clip((0.8 - ndvi) / 0.7, 0.0, 1.0)
    dryness = np.where(water, 0.0, dryness)
    temp_c = (T_GREEN_C + dryness * (T_CURED_C - T_GREEN_C)
              + southness * (ASPECT_SWING_C / 2.0))
    # Water has enormous thermal mass and evaporative cooling; it is the
    # coldest thing in a daytime thermal image, not the hottest.
    temp_c = np.where(water, T_WATER_C, temp_c)
    log("modelled surface temperature %.1f to %.1f C, mean %.1f"
        % (temp_c.min(), temp_c.max(), temp_c.mean()))

    # Encode linearly so the analysis can decode exact temperatures.
    T_LO, T_HI = 0.0, 60.0
    enc = np.clip((temp_c - T_LO) / (T_HI - T_LO), 0, 1)
    thermal_path = os.path.join(OUT_DIR, "thermal_%s.png" % chosen["date"])
    Image.fromarray((enc * 255).astype(np.uint8)).save(thermal_path)
    log("wrote %s" % os.path.basename(thermal_path))

    manifest = {
        "date": chosen["date"],
        "scene_id": chosen["scene_id"],
        "bounds_osgb": b,
        "size_px": size,
        "metres_per_pixel": round((b["east_max"] - b["east_min"]) / size, 3),
        "albedo_png": os.path.basename(albedo_path),
        "thermal_png": os.path.basename(thermal_path),
        "thermal_encoding": {
            "min_c": T_LO, "max_c": T_HI,
            "decode": "celsius = min_c + (pixel/255) * (max_c - min_c)",
        },
        "water_fraction": round(float(water.mean()), 4),
        "thermal_model": {
            "t_water_c": T_WATER_C,
            "t_green_c": T_GREEN_C, "t_cured_c": T_CURED_C,
            "aspect_swing_c": ASPECT_SWING_C,
            "basis": "NDVI-driven: dry fuel cannot evaporate so it runs hotter; "
                     "terrain aspect modulates insolation; open water "
                     "(NIR < 0.03) is forced cool and excluded from dryness, "
                     "since negative NDVI over water would otherwise rate the "
                     "reservoirs as the driest ground in the scene",
            "warning": "MODELLED, not measured. Do not present as observed "
                       "temperature.",
        },
        "reprojection": "Sentinel-2 UTM bands warped to the OSGB terrain grid, "
                        "bilinear; cropping instead would smear features by "
                        "tens of metres via grid convergence",
    }
    with open(os.path.join(OUT_DIR, "textures.json"), "w") as fh:
        json.dump(manifest, fh, indent=2)
    log("wrote textures.json")


if __name__ == "__main__":
    main()
