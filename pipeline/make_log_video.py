#!/usr/bin/env python3
"""Drone pass over felled logs, with YOLO-format labels -> data/logs_scene/

Renders a low, slow survey pass over a clearing where timber has been felled,
and writes a YOLO label file beside every frame. The labels are exact, not
annotated by hand: the logs are placed in world coordinates and projected
through the same camera used to render, so the box is known to the pixel.

That matters twice over. It makes the detector trainable without anyone
labelling anything, and it makes the detector *scorable* -- a demo that shows
boxes appearing is worth much less than one that can state its recall.

Two splits are produced from different random seeds and different clearings:
`train` for fitting and `val` for the flight that gets rendered to video, so
the reported numbers are not measured on the frames the model was fitted to.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random

import numpy as np

from common import DATA, log
from render_flight import Renderer, load_scene, overlay
from scene_objects import scatter_logs, draw_logs

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OUT = os.path.join(DATA, "logs_scene")


def clearing_site(meta, height, albedo, seed=0):
    """Pick a flat, open spot -- a clearing or field edge, not dense canopy."""
    b = meta["bounds_osgb"]
    n = albedo.shape[0]
    g = albedo[:, :, 1].astype(np.float32)
    r = albedo[:, :, 0].astype(np.float32)
    tot = np.maximum(albedo.sum(axis=2).astype(np.float32), 1e-6)
    bright = tot / (3 * 255.0)

    step = max(n // 40, 1)
    hstep = max(height.shape[0] // 40, 1)
    cands = []
    for i in range(0, n - step, step):
        for j in range(0, n - step, step):
            hi, hj = int(i / n * height.shape[0]), int(j / n * height.shape[1])
            hwin = height[hi:hi + hstep, hj:hj + hstep]
            if hwin.size == 0:
                continue
            relief = float(hwin.max() - hwin.min())
            openness = float(bright[i:i + step, j:j + step].mean())
            if relief > 6.0:
                continue                      # want flat ground for logs
            cx = b["east_min"] + (j + step / 2) / n * (b["east_max"] - b["east_min"])
            cy = b["north_max"] - (i + step / 2) / n * (b["north_max"] - b["north_min"])
            cands.append((openness, cx, cy, relief))
    cands.sort(reverse=True)
    pick = cands[seed % max(len(cands) // 8, 1)]
    log("clearing: E%.0f N%.0f (relief %.1f m, openness %.2f)"
        % (pick[1], pick[2], pick[3], pick[0]))
    return pick[1], pick[2]


def render_pass(rend, meta, logs, site, frames, out_dir, hud=True,
                width=960, height=540, fps=24, jitter=None, label_hud=True):
    from PIL import Image
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.join(out_dir, "images"), exist_ok=True)
    os.makedirs(os.path.join(out_dir, "labels"), exist_ok=True)

    pe, pn = site
    ground = float(rend.ground(pe, pn))
    manifest = []

    for i in range(frames):
        u = i / float(max(frames - 1, 1))
        # Low pass: 62 m down to 34 m AGL. At 95 m a 4 m log was only ~30 px
        # on the long axis, which is marginal both for the eye and for a
        # detector; halving the altitude doubles it.
        run = 150.0
        e = pe - run / 2 + run * u
        nn = pn - 95.0
        z = ground + 62.0 - 28.0 * (u * u * (3 - 2 * u))
        cam = {"e": e, "n": nn, "z": z, "yaw": 0.0, "pitch": -26.0,
               "hfov": 70.5, "haze": 0.00003}
        if jitter:
            cam["yaw"] += jitter.uniform(-3, 3)
            cam["pitch"] += jitter.uniform(-2, 2)
            cam["z"] += jitter.uniform(-4, 4)

        frame = rend.render(cam["e"], cam["n"], cam["z"], cam["yaw"],
                            cam["pitch"], hfov_deg=cam["hfov"],
                            haze=cam["haze"])
        frame, boxes = draw_logs(frame, rend, cam, logs, haze=cam["haze"])

        agl = cam["z"] - float(rend.ground(cam["e"], cam["n"]))
        gsd = 100.0 * (2 * agl * math.tan(math.radians(cam["hfov"] / 2))) / width

        img_path = os.path.join(out_dir, "images", "f_%04d.png" % i)
        Image.fromarray(frame).save(img_path)

        with open(os.path.join(out_dir, "labels", "f_%04d.txt" % i), "w") as fh:
            for bx in boxes:
                # YOLO: class cx cy w h, all normalised.
                cx = (bx["x0"] + bx["x1"]) / 2.0 / width
                cy = (bx["y0"] + bx["y1"]) / 2.0 / height
                bw = (bx["x1"] - bx["x0"]) / width
                bh = (bx["y1"] - bx["y0"]) / height
                if bw <= 0 or bh <= 0:
                    continue
                fh.write("0 %.6f %.6f %.6f %.6f\n" % (cx, cy, bw, bh))

        manifest.append({"frame": i, "file": "f_%04d.png" % i,
                         "agl_m": round(agl, 2), "gsd_cm": round(gsd, 2),
                         "boxes": boxes, "cam": cam})
        if i % 24 == 0:
            log("  %d/%d  (%d logs in frame)" % (i, frames, len(boxes)))

    with open(os.path.join(out_dir, "manifest.json"), "w") as fh:
        json.dump({"frames": manifest, "width": width, "height": height,
                   "fps": fps, "class_names": ["log"]}, fh, indent=1)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frames", type=int, default=120)
    parser.add_argument("--train-frames", type=int, default=160)
    parser.add_argument("--logs", type=int, default=16)
    args = parser.parse_args()

    meta, height, albedo, tex = load_scene(TERRAIN_DIR)
    rend = Renderer(meta, height, albedo, 960, 540)
    log("terrain elevation %.0f-%.0f m, imagery %s"
        % (height.min(), height.max(), tex.get("date")))

    # Validation flight: the one that becomes the video.
    rng_val = random.Random(7)
    site_val = clearing_site(meta, height, albedo, seed=3)
    logs_val = scatter_logs(rng_val, site_val[0], site_val[1],
                            count=args.logs, spread=45.0)
    log("rendering VAL pass (%d frames, %d logs)" % (args.frames, len(logs_val)))
    render_pass(rend, meta, logs_val, site_val, args.frames,
                os.path.join(OUT, "val"))

    # Training flight: different clearing, different layout, jittered camera.
    rng_tr = random.Random(101)
    site_tr = clearing_site(meta, height, albedo, seed=11)
    logs_tr = scatter_logs(rng_tr, site_tr[0], site_tr[1],
                           count=args.logs + 4, spread=50.0)
    log("rendering TRAIN pass (%d frames, %d logs)"
        % (args.train_frames, len(logs_tr)))
    render_pass(rend, meta, logs_tr, site_tr, args.train_frames,
                os.path.join(OUT, "train"), jitter=random.Random(5))

    # Dataset descriptor for ultralytics.
    with open(os.path.join(OUT, "data.yaml"), "w") as fh:
        fh.write("path: %s\ntrain: train/images\nval: val/images\n"
                 "names:\n  0: log\n" % os.path.abspath(OUT))
    log("wrote %s/data.yaml" % OUT)


if __name__ == "__main__":
    main()
