#!/usr/bin/env python3
"""Run fuel-state analysis over captured frames -> data/fuel_observed.geojson

Closes the loop. Each frame from `simulate_capture.py` is passed through
`fuel_state.py`, the result is tagged with the frame's ground footprint, and
the per-frame results are aggregated onto the same 2 km grid the gap layer
uses -- so what the drone saw can be compared directly with what the historical
model predicted.

Validation, not just computation
--------------------------------
The synthetic frames are sampled from a texture whose true cured fraction and
true temperature field are both known. That makes this a test with an answer:
the recovered figures are compared against ground truth computed straight from
the source rasters over the same footprints, and the error is reported. A
pipeline that cannot recover a field it was handed has no business being
pointed at real imagery.
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np

from common import DATA, fail, log

import fuel_state
from simulate_capture import sample_footprint


def sample_position(frame, src_rgb, src_thermal, bounds):
    """Rebuild a frame's view straight from the source rasters."""
    fb = frame["bounds_osgb"]
    e = (fb["east_min"] + fb["east_max"]) / 2.0
    n = (fb["north_min"] + fb["north_max"]) / 2.0
    w = fb["east_max"] - fb["east_min"]
    h = fb["north_max"] - fb["north_min"]
    rgb = sample_footprint(src_rgb, bounds, e, n, w, h, 256, 192)
    tc = sample_footprint(src_thermal, bounds, e, n, w, h, 256, 192)
    return rgb, tc

CAPTURE = os.path.join(DATA, "capture")
TEX_DIR = os.path.join(DATA, "unreal", "terrain", "textures")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--band", default="15min")
    args = parser.parse_args()

    from PIL import Image

    wide_path = os.path.join(CAPTURE, "wide", "frames.json")
    if not os.path.exists(wide_path):
        fail("no captured frames -- run simulate_capture.py first")
    wide = json.load(open(wide_path))
    thermal = json.load(open(os.path.join(CAPTURE, "thermal", "frames.json")))
    enc = thermal["thermal_encoding"]

    tex = json.load(open(os.path.join(TEX_DIR, "textures.json")))
    src_rgb = np.asarray(Image.open(os.path.join(TEX_DIR, tex["albedo_png"])
                                    ).convert("RGB"))
    _traw = np.asarray(Image.open(os.path.join(TEX_DIR, tex["thermal_png"])
                                  ).convert("L")).astype(np.float32)
    src_thermal = enc["min_c"] + (_traw / 255.0) * (enc["max_c"] - enc["min_c"])
    bounds = tex["bounds_osgb"]

    results = []
    truth_err = []

    # Coverage must be a UNION, not a sum. At thermal along-track spacing the
    # RGB frames overlap heavily, so adding 370 footprints of 170 x 127 m gives
    # 8 km2 over ground that is only a fraction of that. The union is
    # accumulated as the sortie proceeds so the ops view can show real
    # cumulative coverage.
    from shapely.geometry import box
    from shapely.ops import unary_union
    covered = None
    pending = []

    for wf, tf in zip(wide["frames"], thermal["frames"]):
        if wf.get("file"):
            rgb = np.asarray(Image.open(os.path.join(CAPTURE, "wide", wf["file"])
                                        ).convert("RGB"))
            traw = np.asarray(Image.open(os.path.join(CAPTURE, "thermal", tf["file"])
                                         ).convert("L")).astype(np.float32)
            tc = enc["min_c"] + (traw / 255.0) * (enc["max_c"] - enc["min_c"])
        else:
            # No image written for this position; sample the same footprint
            # from the source rasters so every position is still analysed.
            rgb, tc = sample_position(wf, src_rgb, src_thermal, bounds)

        assessment = fuel_state.assess(rgb, tc)
        cured = assessment["rgb"]["cured_fraction"]

        fb = wf["bounds_osgb"]
        pending.append(box(fb["east_min"], fb["north_min"],
                           fb["east_max"], fb["north_max"]))
        if len(pending) >= 25:
            covered = unary_union(pending + ([covered] if covered else []))
            pending = []
        running = (unary_union(pending + ([covered] if covered else []))
                   if pending else covered)
        covered_km2 = (running.area / 1e6) if running is not None else 0.0

        # Ground truth over the same footprint, straight from the source
        # raster. The frame is a resample of this, so a correct pipeline
        # should recover the same cured fraction.
        b = wf["bounds_osgb"]
        rows, cols = src_rgb.shape[:2]
        e0 = int((b["east_min"] - bounds["east_min"]) /
                 (bounds["east_max"] - bounds["east_min"]) * cols)
        e1 = int((b["east_max"] - bounds["east_min"]) /
                 (bounds["east_max"] - bounds["east_min"]) * cols)
        n0 = int((bounds["north_max"] - b["north_max"]) /
                 (bounds["north_max"] - bounds["north_min"]) * rows)
        n1 = int((bounds["north_max"] - b["north_min"]) /
                 (bounds["north_max"] - bounds["north_min"]) * rows)
        patch = src_rgb[max(n0, 0):max(n1, 1), max(e0, 0):max(e1, 1)]
        if patch.size:
            truth = fuel_state.cured_fraction(patch)["cured_fraction"]
            if truth is not None and cured is not None:
                truth_err.append(abs(cured - truth))
        else:
            truth = None

        results.append({
            "index": wf["index"],
            "easting": wf["easting"], "northing": wf["northing"],
            "t_s": wf["t_s"], "agl_m": wf["agl_m"], "gsd_cm": wf["gsd_cm"],
            "footprint_m": wf["footprint_m"],
            "cured_fraction": cured,
            "truth_cured_fraction": truth,
            "mean_ngrdi": assessment["rgb"]["mean_ngrdi"],
            "thermal_excess_c": assessment["thermal"]["excess_c"],
            "thermal_mean_c": assessment["thermal"]["mean_c"],
            "fuel_state": assessment["fuel_state"]["score"],
            "image_saved": bool(wf.get("file")),
            "file": wf.get("file"),
            "covered_km2": round(covered_km2, 4),
        })

    cured_vals = [r["cured_fraction"] for r in results if r["cured_fraction"] is not None]
    log("%d frames analysed" % len(results))
    log("cured fraction %.3f to %.3f, mean %.3f"
        % (min(cured_vals), max(cured_vals), float(np.mean(cured_vals))))
    log("fuel state     %.3f to %.3f, mean %.3f"
        % (min(r["fuel_state"] for r in results),
           max(r["fuel_state"] for r in results),
           float(np.mean([r["fuel_state"] for r in results]))))
    log("thermal        %.1f to %.1f C mean, excess %.1f to %.1f C"
        % (min(r["thermal_mean_c"] for r in results),
           max(r["thermal_mean_c"] for r in results),
           min(r["thermal_excess_c"] for r in results),
           max(r["thermal_excess_c"] for r in results)))
    if truth_err:
        log("RECOVERY vs ground truth: mean abs error %.4f, worst %.4f"
            % (float(np.mean(truth_err)), float(max(truth_err))))
        if max(truth_err) > 0.05:
            log("WARNING: recovery error above 5%% -- the pipeline is not "
                "reproducing a field it was handed")

    # --- aggregate onto the gap grid --------------------------------------
    import geopandas as gpd
    gap_path = os.path.join(DATA, "gap_layer_%s.geojson" % args.band)
    gap = gpd.read_file(gap_path).to_crs("EPSG:27700")
    gx = gap.geometry.centroid.x.to_numpy()
    gy = gap.geometry.centroid.y.to_numpy()

    per_cell = {}
    for r in results:
        d = np.hypot(gx - r["easting"], gy - r["northing"])
        k = int(np.argmin(d))
        if d[k] > 1500:      # outside any 2 km cell
            continue
        per_cell.setdefault(k, []).append(r)

    cells = []
    for k, rs in sorted(per_cell.items()):
        observed = float(np.mean([x["fuel_state"] for x in rs]))
        cells.append({
            "cell_index": k,
            "historical_score": round(float(gap.iloc[k]["score"]), 4),
            "observed_fuel_state": round(observed, 4),
            "frames": len(rs),
            "observed_cured": round(float(np.mean([x["cured_fraction"] for x in rs])), 4),
            "mean_thermal_c": round(float(np.mean([x["thermal_mean_c"] for x in rs])), 2),
            "easting": round(float(gx[k]), 1), "northing": round(float(gy[k]), 1),
        })
    log("aggregated onto %d gap cells (of %d in the layer)" % (len(cells), len(gap)))
    for c in cells:
        log("  cell %4d: historical %.2f, observed %.2f from %d frames"
            % (c["cell_index"], c["historical_score"],
               c["observed_fuel_state"], c["frames"]))

    # --- output -----------------------------------------------------------
    features = []
    for r in results:
        w, h = r["footprint_m"]
        e, n = r["easting"], r["northing"]
        ring = [[e - w / 2, n - h / 2], [e + w / 2, n - h / 2],
                [e + w / 2, n + h / 2], [e - w / 2, n + h / 2],
                [e - w / 2, n - h / 2]]
        features.append({"type": "Feature", "properties": r,
                         "geometry": {"type": "Polygon", "coordinates": [ring]}})

    fc = gpd.GeoDataFrame.from_features(features, crs="EPSG:27700").to_crs("EPSG:4326")
    out = json.loads(fc.to_json(drop_id=True))
    out["provenance"] = {
        "source": "fuel_state.py over frames from simulate_capture.py",
        "texture_date": tex["date"],
        "recovery_mean_abs_error": (round(float(np.mean(truth_err)), 4)
                                    if truth_err else None),
        "caveat": ("frames are geometrically drone-scale but their content "
                   "derives from %.2f m/px satellite imagery, so this "
                   "validates the pipeline, not cm-scale perception"
                   % tex["metres_per_pixel"]),
        "cells": cells,
    }
    with open(os.path.join(DATA, "fuel_observed.geojson"), "w") as fh:
        json.dump(out, fh, indent=1)
    total_cov = results[-1]["covered_km2"] if results else 0.0
    log("cumulative UNION coverage: %.3f km2 = %.1f%% of one 2 km cell"
        % (total_cov, 100 * total_cov / 4.0))
    naive = sum(r["footprint_m"][0] * r["footprint_m"][1] for r in results) / 1e6
    log("(naive sum of footprints would claim %.2f km2 -- %.1fx too much, "
        "because frames overlap)" % (naive, naive / max(total_cov, 1e-9)))
    log("wrote data/fuel_observed.geojson")


if __name__ == "__main__":
    main()
