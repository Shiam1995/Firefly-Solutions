#!/usr/bin/env python3
"""Two drone flight shots over real terrain -> data/video/*.mp4

Shot A -- military-grade UAV over forest.
    High altitude, long lens, slow steady track. ISR-style green HUD with a
    reticle and live telemetry. Long lenses at altitude are what surveillance
    UAVs actually fly: narrow field of view, high standoff, minimal motion.

Shot B -- enterprise drone over a field.
    Low altitude, wide lens, slow descending pass. Survey-style overlay showing
    the numbers a mapping drone reports: AGL, ground sample distance, swath.

Both fly over genuine ground: EA 1 m LIDAR for the surface, Sentinel-2 for
colour. The forest and field are not chosen by eye -- the script picks them
from the imagery, the forest being the densest-canopy window by NDVI and the
field the flattest low-relief window with agricultural signature.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess

import numpy as np

from common import DATA, fail, log
from render_flight import Renderer, load_scene, overlay

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OUT = os.path.join(DATA, "video")


def find_sites(meta, height, albedo):
    """Pick a forest window and a field window from the imagery itself."""
    b = meta["bounds_osgb"]
    n = albedo.shape[0]
    r = albedo[:, :, 0].astype(np.float32)
    g = albedo[:, :, 1].astype(np.float32)
    bl = albedo[:, :, 2].astype(np.float32)

    # No NIR in the 8-bit albedo, so use a visible greenness proxy. Conifer
    # plantation is dark and green; arable in spring is brighter and flatter.
    tot = np.maximum(r + g + bl, 1e-6)
    greenness = (g - r) / np.maximum(g + r, 1e-6)
    darkness = 1.0 - (tot / (3 * 255.0))

    step = max(n // 32, 1)
    hstep = max(height.shape[0] // 32, 1)
    best_forest = best_field = None
    for i in range(0, n - step, step):
        for j in range(0, n - step, step):
            gwin = greenness[i:i + step, j:j + step]
            dwin = darkness[i:i + step, j:j + step]
            hi = int(i / n * height.shape[0])
            hj = int(j / n * height.shape[1])
            hwin = height[hi:hi + hstep, hj:hj + hstep]
            if hwin.size == 0 or gwin.size == 0:
                continue
            relief = float(hwin.max() - hwin.min())

            # Forest: green and dark canopy.
            fscore = float(gwin.mean()) * 2.0 + float(dwin.mean())
            # Field: green but bright and very flat.
            pscore = float(gwin.mean()) - float(dwin.mean()) - relief / 40.0

            cx = b["east_min"] + (j + step / 2) / n * (b["east_max"] - b["east_min"])
            cy = b["north_max"] - (i + step / 2) / n * (b["north_max"] - b["north_min"])
            if best_forest is None or fscore > best_forest[0]:
                best_forest = (fscore, cx, cy, relief)
            if best_field is None or pscore > best_field[0]:
                best_field = (pscore, cx, cy, relief)

    log("forest site: E%.0f N%.0f (relief %.1f m)"
        % (best_forest[1], best_forest[2], best_forest[3]))
    log("field  site: E%.0f N%.0f (relief %.1f m)"
        % (best_field[1], best_field[2], best_field[3]))
    return best_forest[1:3], best_field[1:3]


def encode(frame_dir, out_path, fps=24):
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps),
           "-i", os.path.join(frame_dir, "f_%04d.png"),
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
           "-movflags", "+faststart", out_path]
    subprocess.run(cmd, check=True)
    return os.path.getsize(out_path)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", default=TERRAIN_DIR)
    parser.add_argument("--frames", type=int, default=96)
    parser.add_argument("--width", type=int, default=960)
    parser.add_argument("--height", type=int, default=540)
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument("--label", default="")
    args = parser.parse_args()

    meta, height, albedo, tex = load_scene(args.terrain)
    log("terrain %s, elevation %.0f-%.0f m, imagery %s"
        % (height.shape, height.min(), height.max(), tex.get("date")))
    rend = Renderer(meta, height, albedo, args.width, args.height)
    forest, field = find_sites(meta, height, albedo)
    os.makedirs(OUT, exist_ok=True)

    place = args.label or "OSGB %.0f %.0f" % (
        meta["centre_osgb"]["easting"], meta["centre_osgb"]["northing"])

    # ---------------- Shot A: military UAV over forest -------------------
    fe, fn = forest
    ground_f = float(rend.ground(fe, fn))
    ALT_A = 520.0
    track = 2400.0

    def shot_a(u):
        # Long slow track past the site, camera slewed onto it.
        e = fe - track / 2 + track * u
        nn = fn - 1500.0
        z = ground_f + ALT_A
        yaw = math.degrees(math.atan2(fe - e, fn - nn))
        return {"e": e, "n": nn, "z": z, "yaw": yaw, "pitch": -14.0,
                "hfov": 34.0, "haze": 0.00006}

    def hud_a(u, cam):
        agl = cam["z"] - float(rend.ground(cam["e"], cam["n"]))
        gsd = 100.0 * (2 * agl * math.tan(math.radians(cam["hfov"] / 2))) / args.width
        lines = [
            "UAV-ISR  //  MQ-CLASS  //  EO NARROW",
            "ALT %5.0f m AGL      HDG %03.0f" % (agl, cam["yaw"] % 360),
            "FOV %.1f deg          GSD %.1f cm/px" % (cam["hfov"], gsd),
            "TGT  E%.0f  N%.0f" % (fe, fn),
        ]
        corner = [
            "SENSOR: EO/IR  TRACK: AUTO",
            "TERRAIN: EA LIDAR 1m   IMAGERY: SENTINEL-2 %s" % tex.get("date"),
            "T+%04.1fs" % (u * args.frames / float(args.fps)),
        ]
        return lines, corner, True, (130, 255, 150)

    dir_a = os.path.join(OUT, "frames_uav_forest")
    log("rendering shot A: UAV over forest, %d frames" % args.frames)
    render_shot(rend, shot_a, hud_a, args.frames, dir_a)
    mp4_a = os.path.join(OUT, "uav_forest.mp4")
    log("encoded %s (%.1f MB)" % (mp4_a, encode(dir_a, mp4_a, args.fps) / 1e6))

    # ---------------- Shot B: enterprise drone over a field --------------
    pe, pn = field
    ground_b = float(rend.ground(pe, pn))

    def shot_b(u):
        # Low, slow pass across the field, easing down from 120 m to 55 m.
        run = 900.0
        e = pe - run / 2 + run * u
        nn = pn - 420.0
        z = ground_b + 120.0 - 65.0 * (u * u * (3 - 2 * u))
        yaw = math.degrees(math.atan2(pe - e, pn - nn)) * 0.35
        return {"e": e, "n": nn, "z": z, "yaw": yaw, "pitch": -19.0,
                "hfov": 70.5, "haze": 0.00004}

    def hud_b(u, cam):
        agl = cam["z"] - float(rend.ground(cam["e"], cam["n"]))
        swath = 2 * agl * math.tan(math.radians(cam["hfov"] / 2))
        gsd = 100.0 * swath / args.width
        lines = [
            "ENTERPRISE UAS  //  M350 RTK  //  H20T WIDE",
            "AGL %5.1f m        SWATH %5.1f m" % (agl, swath),
            "GSD %5.2f cm/px    MODE: SURVEY" % gsd,
        ]
        corner = [
            "SITE  E%.0f  N%.0f" % (pe, pn),
            "TERRAIN: EA LIDAR 1m   IMAGERY: SENTINEL-2 %s" % tex.get("date"),
            "T+%04.1fs" % (u * args.frames / float(args.fps)),
        ]
        return lines, corner, False, (255, 190, 90)

    dir_b = os.path.join(OUT, "frames_drone_field")
    log("rendering shot B: enterprise drone over field, %d frames" % args.frames)
    render_shot(rend, shot_b, hud_b, args.frames, dir_b)
    mp4_b = os.path.join(OUT, "drone_field.mp4")
    log("encoded %s (%.1f MB)" % (mp4_b, encode(dir_b, mp4_b, args.fps) / 1e6))

    # ---------------- combined ------------------------------------------
    combined = os.path.join(OUT, "drone_flights.mp4")
    lst = os.path.join(OUT, "concat.txt")
    with open(lst, "w") as fh:
        fh.write("file '%s'\nfile '%s'\n" % (mp4_a, mp4_b))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat",
                    "-safe", "0", "-i", lst, "-c", "copy", combined], check=True)
    log("combined -> %s (%.1f MB)" % (combined, os.path.getsize(combined) / 1e6))


def render_shot(rend, shot, hud, frames, out_dir):
    from PIL import Image
    os.makedirs(out_dir, exist_ok=True)
    for old in os.listdir(out_dir):
        if old.endswith(".png"):
            os.remove(os.path.join(out_dir, old))
    for i in range(frames):
        u = i / float(max(frames - 1, 1))
        cam = shot(u)
        img = rend.render(cam["e"], cam["n"], cam["z"], cam["yaw"],
                          cam["pitch"], hfov_deg=cam.get("hfov", 70.0),
                          haze=cam.get("haze", 0.00008))
        lines, corner, reticle, tint = hud(u, cam)
        img = overlay(img, lines, corner, reticle=reticle, tint=tint)
        Image.fromarray(img).save(os.path.join(out_dir, "f_%04d.png" % i))
        if i % 24 == 0:
            log("  %d/%d" % (i, frames))


if __name__ == "__main__":
    main()
