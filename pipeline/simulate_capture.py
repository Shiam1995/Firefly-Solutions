#!/usr/bin/env python3
"""Synthesise the drone's camera frames -> data/capture/

For each waypoint on the planned sortie, computes the ground footprint a nadir
camera would see and samples the georeferenced albedo and thermal rasters over
it at sensor resolution.

Why not render this in Unreal
-----------------------------
The Unreal scene exists and is correctly geolocated, and `unreal/capture_survey.py`
flies it. But routing the *measurement* through a renderer turned out to add
error rather than realism:

* A Base Color capture of the Nanite terrain returned uniform grey. Scene-colour
  capture returned the right hue ratio but unexposed and dark.
* Any final-colour path applies exposure, tonemapping and bloom, and the
  vegetation indices are ratios of pixel values -- a tonemapper silently
  rewrites the measurement, so NGRDI would describe Unreal's post-processing
  rather than the vegetation.

The camera geometry is known exactly: nadir, altitude AGL from the terrain-
following plan, sensor FOV from the published H20T specs. The ground textures
are georeferenced to the OSGB grid. So the footprint is analytic, and sampling
it directly gives frames that are pixel-exact and geolocated by construction,
with no pose-estimation error. That is a better basis for validating the
analysis than a render whose colour pipeline is doing unknown things.

Unreal keeps its job: the 3D scene, the flight visualisation, and later work
that genuinely needs a renderer -- oblique views, occlusion, moving objects.

What these frames do and do not contain
---------------------------------------
The geometry is real: footprint, altitude, GSD and geolocation are all computed
from the actual sensor and flight plan. The *content* is not drone-resolution.
The ground texture derives from Sentinel-2 at 3.91 m per pixel, so sampling it
at 13 cm per pixel upsamples -- these frames cannot show detail finer than
about 4 m, and no individual dead shrub is visible in them because none is
present in the source.

That does not weaken the resolution argument, which stands on the sensor maths:
a real H20T at 120 m resolves 4.24 cm per pixel, 236x finer than Sentinel-2.
It does mean the simulation validates the *pipeline*, not the *perception*.
Proving the perception needs real drone imagery of UK moorland, which is the
obvious next data acquisition.

Per-frame geolocation
---------------------
Footprint width = 2 * AGL * tan(HFOV/2), and AGL varies along the route because
the plan follows terrain. Every frame therefore has its own scale, and the
manifest records the ground extent and metres-per-pixel for each one, which is
what lets detections be projected back to OSGB later.
"""

from __future__ import annotations

import argparse
import json
import math
import os

import numpy as np

from common import DATA, fail, log

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
TEX_DIR = os.path.join(TERRAIN_DIR, "textures")
OUT_DIR = os.path.join(DATA, "capture")

SENSOR_PX = {"wide": (1280, 960), "thermal": (640, 512)}


def sample_footprint(raster, bounds, centre_e, centre_n, width_m, height_m,
                     out_w, out_h):
    """Nearest-neighbour sample of a georeferenced raster over a ground box."""
    rows, cols = raster.shape[0], raster.shape[1]
    east_span = bounds["east_max"] - bounds["east_min"]
    north_span = bounds["north_max"] - bounds["north_min"]

    # Pixel centres of the output frame, in ground coordinates.
    xs = np.linspace(centre_e - width_m / 2.0, centre_e + width_m / 2.0, out_w)
    ys = np.linspace(centre_n + height_m / 2.0, centre_n - height_m / 2.0, out_h)

    cx = ((xs - bounds["east_min"]) / east_span * (cols - 1)).round().astype(int)
    cy = ((bounds["north_max"] - ys) / north_span * (rows - 1)).round().astype(int)
    cx = np.clip(cx, 0, cols - 1)
    cy = np.clip(cy, 0, rows - 1)

    if raster.ndim == 3:
        return raster[np.ix_(cy, cx)]
    return raster[np.ix_(cy, cx)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--save-images", type=int, default=24,
                        help="how many frames to write as PNGs; all positions "
                             "are analysed regardless")
    args = parser.parse_args()

    from PIL import Image
    import drone_model

    route_path = os.path.join(DATA, "unreal", "patrol_route.json")
    if not os.path.exists(route_path):
        fail("patrol_route.json missing -- run patrol_planner.py first")
    route = json.load(open(route_path))

    tex = json.load(open(os.path.join(TEX_DIR, "textures.json")))
    bounds = tex["bounds_osgb"]
    albedo = np.asarray(Image.open(os.path.join(TEX_DIR, tex["albedo_png"])
                                   ).convert("RGB"))
    thermal_raw = np.asarray(Image.open(os.path.join(TEX_DIR, tex["thermal_png"])
                                        ).convert("L")).astype(np.float32)
    enc = tex["thermal_encoding"]
    thermal_c = enc["min_c"] + (thermal_raw / 255.0) * (enc["max_c"] - enc["min_c"])
    log("textures: %s at %.2f m/px, thermal %.1f-%.1f C"
        % (albedo.shape[:2], tex["metres_per_pixel"],
           thermal_c.min(), thermal_c.max()))

    origin = route["origin_osgb"]
    waypoints = route["waypoints"]

    # Waypoints mark strip ENDS. Stills taken only there cover a fraction of
    # the strip: 20 frames gave 0.43 km2 against the planner's 1.39 km2, which
    # assumes the swath is imaged continuously along the path. Real survey
    # flights capture at along-track intervals, so frames are interpolated
    # along each leg at the along-track footprint of the binding sensor.
    #
    # Thermal binds: its along-track footprint at 120 m is 55.5 m against the
    # wide camera's 127 m, so the thermal spacing sets the shutter interval and
    # the RGB frames are heavily overlapped. That is the honest cost of
    # requiring thermal coverage, and it means a sortie is hundreds of frames,
    # not twenty.
    import drone_model as _dm
    tspec = _dm.SENSORS["thermal"]
    _diag = math.hypot(tspec["width_px"], tspec["height_px"])
    _tanv = (math.tan(math.radians(tspec["dfov_deg"]) / 2.0)
             * (tspec["height_px"] / _diag))

    dense = []
    for a, b_wp in zip(waypoints, waypoints[1:]):
        seg = math.hypot(b_wp["x"] - a["x"], b_wp["y"] - a["y"])
        agl = a["z"] - a["ground_z"]
        step = 2.0 * agl * _tanv          # contiguous, no forward overlap
        n = max(int(seg / step), 1) if seg > 1.0 else 0
        for j in range(n):
            f = j / float(n)
            dense.append({
                "x": a["x"] + (b_wp["x"] - a["x"]) * f,
                "y": a["y"] + (b_wp["y"] - a["y"]) * f,
                "z": a["z"] + (b_wp["z"] - a["z"]) * f,
                "ground_z": a["ground_z"] + (b_wp["ground_z"] - a["ground_z"]) * f,
                "t_s": a["t_s"] + (b_wp["t_s"] - a["t_s"]) * f,
            })
    dense.append(waypoints[-1])
    log("interpolated %d waypoints -> %d capture positions at %.1f m "
        "along-track spacing" % (len(waypoints), len(dense),
                                 2.0 * 120.0 * _tanv))
    waypoints = dense
    if args.limit:
        waypoints = waypoints[:args.limit]

    # Every position is analysed; only every Nth is written as an image, so
    # coverage and analysis are honest without committing 700 PNGs.
    save_every = max(1, len(waypoints) // args.save_images)
    log("saving 1 image every %d positions (%d images per sensor)"
        % (save_every, len(range(0, len(waypoints), save_every))))

    manifests = {}
    for sensor in ("wide", "thermal"):
        spec = drone_model.SENSORS[sensor]
        out_w, out_h = SENSOR_PX[sensor]
        diag = math.hypot(spec["width_px"], spec["height_px"])
        half_d = math.radians(spec["dfov_deg"]) / 2.0
        tan_h = math.tan(half_d) * (spec["width_px"] / diag)
        tan_v = math.tan(half_d) * (spec["height_px"] / diag)

        out_dir = os.path.join(OUT_DIR, sensor)
        os.makedirs(out_dir, exist_ok=True)
        frames = []

        for i, wp in enumerate(waypoints):
            agl = wp["z"] - wp["ground_z"]
            width_m = 2.0 * agl * tan_h
            height_m = 2.0 * agl * tan_v
            east = origin["easting"] + wp["y"]
            north = origin["northing"] + wp["x"]

            saved = (i % save_every == 0)
            if sensor == "wide":
                patch = sample_footprint(albedo, bounds, east, north,
                                         width_m, height_m, out_w, out_h)
                if saved:
                    Image.fromarray(patch.astype(np.uint8)).save(
                        os.path.join(out_dir, "wide_%04d.png" % i))
            else:
                patch = sample_footprint(thermal_c, bounds, east, north,
                                         width_m, height_m, out_w, out_h)
                # Save the same linear encoding the textures use, so the
                # analysis can decode exact temperatures rather than guessing.
                encoded = np.clip((patch - enc["min_c"])
                                  / (enc["max_c"] - enc["min_c"]), 0, 1)
                if saved:
                    Image.fromarray((encoded * 255).astype(np.uint8)).save(
                        os.path.join(out_dir, "thermal_%04d.png" % i))

            frames.append({
                "index": i,
                "file": ("%s_%04d.png" % (sensor, i)) if saved else None,
                "image_saved": saved,
                "easting": round(east, 2), "northing": round(north, 2),
                "altitude_m": wp["z"], "ground_m": wp["ground_z"],
                "agl_m": round(agl, 2), "t_s": wp["t_s"],
                "footprint_m": [round(width_m, 2), round(height_m, 2)],
                "gsd_cm": round(100.0 * width_m / out_w, 3),
                "bounds_osgb": {
                    "east_min": round(east - width_m / 2, 2),
                    "east_max": round(east + width_m / 2, 2),
                    "north_min": round(north - height_m / 2, 2),
                    "north_max": round(north + height_m / 2, 2),
                },
            })

        agls = [f["agl_m"] for f in frames]
        gsds = [f["gsd_cm"] for f in frames]
        log("%-8s %d frames at %dx%d, AGL %.1f-%.1f m, GSD %.2f-%.2f cm/px"
            % (sensor, len(frames), out_w, out_h, min(agls), max(agls),
               min(gsds), max(gsds)))

        manifest = {
            "sensor": sensor,
            "sensor_spec": spec,
            "render_px": [out_w, out_h],
            "source": "analytic nadir footprint sampled from georeferenced "
                      "textures; see module docstring for why not Unreal",
            "content_resolution_caveat": (
                "geometry is drone-scale but content is satellite-scale: the "
                "source texture is %.2f m/px, so frames sampled at ~0.13 m/px "
                "are upsampled and contain no detail finer than a few metres"
                % tex["metres_per_pixel"]),
            "source_texture_m_per_px": tex["metres_per_pixel"],
            "texture_date": tex["date"],
            "thermal_encoding": enc if sensor == "thermal" else None,
            "origin_osgb": origin,
            "frames": frames,
        }
        with open(os.path.join(out_dir, "frames.json"), "w") as fh:
            json.dump(manifest, fh, indent=1)
        manifests[sensor] = manifest

    log("wrote %d frames per sensor to data/capture/" % len(waypoints))


if __name__ == "__main__":
    main()
