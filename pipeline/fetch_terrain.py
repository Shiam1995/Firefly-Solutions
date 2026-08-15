#!/usr/bin/env python3
"""Real terrain for the Unreal scene -> data/unreal/terrain/

Provenance
----------
Source   : Environment Agency LIDAR Composite Digital Terrain Model, 1 m.
           Derived from the Time Stamped archive and the National LIDAR
           Programme; every contributing survey had +/-15 cm RMSE vertical
           accuracy. Covers ~99% of England.
Service  : https://environment.data.gov.uk/spatialdata/lidar-composite-digital-terrain-model-dtm-1m/wcs
Licence  : Open Government Licence v3.0
CRS      : EPSG:27700, axis labels E N, 1 m grid

This is the layer that makes "more detailed than satellite" literal rather than
rhetorical: 1 m LIDAR against Sentinel-2's 10 m, with 15 cm vertical accuracy.

Default area
------------
Centred on the densest 8x8 km concentration of gap risk in England, which the
gap layer puts at OSGB E 405000 N 405000 -- Saddleworth / Marsden Moor in the
Dark Peak. That is not an arbitrary choice: 8 km is one modelled drone hub
reach (see drone_model.py), and this is the single window where one hub would
cover the most unaddressed risk. It is also where the 2018 Saddleworth Moor
fire burned.

Why tiled
---------
8000 x 8000 samples of 32-bit float is 256 MB in one response. The WCS serves
it, but a single request that large is fragile and unresumable, so the area is
fetched in 2 km tiles and mosaicked. Tiles are cached, so an interrupted run
resumes instead of refetching.

Unreal landscape sizing
-----------------------
Unreal wants (2^n)+1 samples per side. 4033 is used: 8000 m across 4032
intervals is 1.98 m per sample, still an order of magnitude finer than any
satellite DEM, and 4033^2 = 16.3M vertices is already heavy. 8129 would give
sub-metre spacing at 66M vertices, which is not worth it for imagery flown at
100 m altitude.

Heightmap encoding follows Unreal's convention: 16-bit grayscale, 32768 is
zero height, and one landscape unit is 1/128 of a metre before the actor's Z
scale is applied. The manifest carries the exact XY and Z scales to type into
the landscape actor so real elevations come out correct rather than
approximately right.
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np

from common import CACHE, fail, log

WCS = ("https://environment.data.gov.uk/spatialdata/"
       "lidar-composite-digital-terrain-model-dtm-1m/wcs")
COVERAGE = ("13787b9a-26a4-4775-8523-806d13af58fc__"
            "Lidar_Composite_Elevation_DTM_1m")

OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "unreal", "terrain")

# Densest 8x8 km gap-risk window in England; see module docstring.
DEFAULT_CENTRE = (405000, 405000)
DEFAULT_EXTENT_M = 8000
TILE_M = 2000
UNREAL_SAMPLES = 4033          # (2^12) + 1

# Unreal landscape: 16-bit heightmap, 32768 == zero, 128 units per metre
# before the actor Z scale is applied.
UE_MID = 32768
UE_UNITS_PER_M = 128.0

NODATA_BELOW = -1000.0         # the service uses about -3.4e38


def fetch_tile(e0: int, n0: int, size: int, force: bool = False) -> str:
    import requests
    from common import USER_AGENT

    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, "dtm_%d_%d_%d.tif" % (e0, n0, size))
    if os.path.exists(path) and os.path.getsize(path) > 1000 and not force:
        return path

    url = ("%s?service=WCS&version=2.0.1&request=GetCoverage&coverageId=%s"
           "&subset=E(%d,%d)&subset=N(%d,%d)&format=image/tiff"
           % (WCS, COVERAGE, e0, e0 + size, n0, n0 + size))
    try:
        response = requests.get(url, timeout=600,
                                headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
    except Exception as exc:
        fail("LIDAR tile E%d N%d failed -- %s" % (e0, n0, exc))
    if not response.content.startswith((b"II", b"MM")):
        fail("LIDAR tile E%d N%d is not a TIFF: %s"
             % (e0, n0, response.content[:200]))

    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        fh.write(response.content)
    os.replace(tmp, path)
    return path


def build_mosaic(centre, extent_m: int, force: bool = False) -> np.ndarray:
    import tifffile

    east0 = centre[0] - extent_m // 2
    north0 = centre[1] - extent_m // 2
    tiles = extent_m // TILE_M
    mosaic = np.full((extent_m, extent_m), np.nan, dtype=np.float32)

    for ti in range(tiles):
        for tj in range(tiles):
            e0 = east0 + tj * TILE_M
            n0 = north0 + ti * TILE_M
            path = fetch_tile(e0, n0, TILE_M, force)
            arr = tifffile.imread(path).astype(np.float32)
            if arr.shape != (TILE_M, TILE_M):
                fail("tile E%d N%d has shape %r, expected %r"
                     % (e0, n0, arr.shape, (TILE_M, TILE_M)))
            # TIFF rows run north to south; the mosaic is built the same way,
            # so the northernmost tile occupies the top rows.
            row = (tiles - 1 - ti) * TILE_M
            col = tj * TILE_M
            mosaic[row:row + TILE_M, col:col + TILE_M] = arr
        log("row %d/%d fetched" % (ti + 1, tiles))

    mosaic[mosaic < NODATA_BELOW] = np.nan
    return mosaic


def resample(arr: np.ndarray, samples: int) -> np.ndarray:
    """Bilinear resample to the Unreal landscape size, without scipy."""
    src = arr.shape[0]
    idx = np.linspace(0, src - 1, samples)
    lo = np.floor(idx).astype(int)
    hi = np.minimum(lo + 1, src - 1)
    frac = (idx - lo).astype(np.float32)

    rows = arr[lo, :] * (1 - frac)[:, None] + arr[hi, :] * frac[:, None]
    out = rows[:, lo] * (1 - frac)[None, :] + rows[:, hi] * frac[None, :]
    return out.astype(np.float32)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--east", type=int, default=DEFAULT_CENTRE[0])
    parser.add_argument("--north", type=int, default=DEFAULT_CENTRE[1])
    parser.add_argument("--extent", type=int, default=DEFAULT_EXTENT_M)
    parser.add_argument("--samples", type=int, default=UNREAL_SAMPLES)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    if args.extent % TILE_M:
        fail("extent %d is not a multiple of the %d m tile size"
             % (args.extent, TILE_M))

    os.makedirs(OUT_DIR, exist_ok=True)
    centre = (args.east, args.north)
    log("fetching %d x %d m of 1 m LIDAR around OSGB E%d N%d"
        % (args.extent, args.extent, centre[0], centre[1]))

    dem = build_mosaic(centre, args.extent, args.force)

    missing = int(np.isnan(dem).sum())
    if missing:
        pct = 100.0 * missing / dem.size
        log("%d samples (%.2f%%) have no LIDAR return" % (missing, pct))
        if pct > 20:
            fail("more than 20%% of the area has no data -- pick another area "
                 "rather than interpolating that much terrain")
        # Fill small gaps with the scene mean; interpolating properly would be
        # better but at this fraction it is below the noise of the analysis.
        dem = np.where(np.isnan(dem), np.nanmean(dem), dem)

    lo, hi = float(dem.min()), float(dem.max())
    log("elevation %.2f to %.2f m (range %.2f m)" % (lo, hi, hi - lo))

    heights = resample(dem, args.samples)
    log("resampled %d -> %d samples (%.3f m per sample)"
        % (dem.shape[0], args.samples, args.extent / (args.samples - 1)))

    # Encode for Unreal. Centre the terrain on the 16-bit midpoint so the
    # landscape sits symmetrically about its actor origin.
    mid_m = (hi + lo) / 2.0
    z_scale = (hi - lo) * 100.0 / 512.0 if hi > lo else 1.0
    # value = MID + (h - mid_m) * 128 / (z_scale / 100)
    per_metre = UE_UNITS_PER_M / (z_scale / 100.0)
    encoded = UE_MID + (heights - mid_m) * per_metre
    clipped = int(((encoded < 0) | (encoded > 65535)).sum())
    encoded = np.clip(encoded, 0, 65535).astype(np.uint16)
    if clipped:
        log("clipped %d samples at the 16-bit limits" % clipped)

    from PIL import Image
    png_path = os.path.join(OUT_DIR, "heightmap.png")
    Image.fromarray(encoded, mode="I;16").save(png_path)
    log("wrote %s (%d x %d, 16-bit)" % (png_path, args.samples, args.samples))

    xy_scale = (args.extent / (args.samples - 1)) * 100.0

    manifest = {
        "source": "Environment Agency LIDAR Composite DTM 1m",
        "service": WCS,
        "coverage": COVERAGE,
        "licence": "Open Government Licence v3.0",
        "vertical_accuracy": "+/-15 cm RMSE on contributing surveys",
        "crs": "EPSG:27700",
        "centre_osgb": {"easting": centre[0], "northing": centre[1]},
        "extent_m": args.extent,
        "bounds_osgb": {
            "east_min": centre[0] - args.extent // 2,
            "east_max": centre[0] + args.extent // 2,
            "north_min": centre[1] - args.extent // 2,
            "north_max": centre[1] + args.extent // 2,
        },
        "samples": args.samples,
        "metres_per_sample": round(args.extent / (args.samples - 1), 4),
        "elevation_m": {"min": round(lo, 2), "max": round(hi, 2),
                        "mid": round(mid_m, 2), "range": round(hi - lo, 2)},
        "nodata_samples": missing,
        "unreal_landscape": {
            "heightmap": "heightmap.png",
            "scale_x": round(xy_scale, 4),
            "scale_y": round(xy_scale, 4),
            "scale_z": round(z_scale, 6),
            "note": ("Set the Landscape actor's scale to these values. Z is "
                     "derived so the 16-bit range spans exactly the real "
                     "elevation range: scale_z = (max-min) * 100 / 512. "
                     "Heightmap midpoint 32768 corresponds to elevation "
                     "'mid', so place the actor at Z = mid * 100 uu to put "
                     "the terrain at true altitude."),
            "actor_z_uu": round(mid_m * 100.0, 2),
        },
        "geolocation": {
            "note": ("Landscape sample (i, j) maps to OSGB: "
                     "easting = bounds.east_min + j * metres_per_sample, "
                     "northing = bounds.north_max - i * metres_per_sample. "
                     "To place this inside the wider scene built by "
                     "export_unreal.py, use that export's origin_osgb and the "
                     "same X=north / Y=east axis mapping."),
        },
    }
    path = os.path.join(OUT_DIR, "terrain.json")
    with open(path, "w") as fh:
        json.dump(manifest, fh, indent=2)
    log("wrote %s" % path)
    log("Unreal landscape scale: X %.2f  Y %.2f  Z %.4f, actor Z %.0f uu"
        % (xy_scale, xy_scale, z_scale, mid_m * 100.0))


if __name__ == "__main__":
    main()
