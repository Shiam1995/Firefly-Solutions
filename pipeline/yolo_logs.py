#!/usr/bin/env python3
"""YOLO on the log footage -> data/logs_scene/detect/

Three stages, in this order deliberately.

1. **Off-the-shelf YOLOv8 on COCO.** Run first because it is what everyone
   reaches for, and it will not work: COCO's 80 classes contain no felled
   timber. Whatever it reports is a false positive dressed as a detection.
   Showing that is more useful than quietly skipping it.

2. **Train on the synthetic labels.** The renderer knows where every log is, so
   the training set is exactly labelled at zero annotation cost. YOLOv8n on a
   couple of hundred frames converges in minutes on CPU.

3. **Score on a held-out flight.** Different clearing, different log layout,
   different camera jitter. Precision, recall and mAP are reported on frames
   the model never saw, because a detector that is only ever shown its own
   training frames tells you nothing.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil

import numpy as np

from common import DATA, fail, log

SCENE = os.path.join(DATA, "logs_scene")
OUT = os.path.join(SCENE, "detect")


def pretrained_check(limit=12):
    """Stage 1: what does a COCO-pretrained YOLO make of felled timber?"""
    from ultralytics import YOLO
    model = YOLO("yolov8n.pt")
    names = model.names
    log("COCO classes: %d. Any timber-related? %s"
        % (len(names),
           [n for n in names.values()
            if any(k in n for k in ("log", "wood", "tree", "branch", "trunk"))]
           or "NONE"))

    img_dir = os.path.join(SCENE, "val", "images")
    files = sorted(f for f in os.listdir(img_dir) if f.endswith(".png"))[:limit]
    total = 0
    seen = {}
    for f in files:
        res = model.predict(os.path.join(img_dir, f), conf=0.25, verbose=False)[0]
        for c in res.boxes.cls.tolist():
            seen[names[int(c)]] = seen.get(names[int(c)], 0) + 1
            total += 1
    log("pretrained YOLOv8n over %d frames: %d detections %s"
        % (len(files), total, seen if seen else "(nothing)"))
    return {"frames": len(files), "detections": total, "classes": seen,
            "conclusion": ("COCO has no log class, so an off-the-shelf model "
                           "cannot do this job -- anything it fires on here is "
                           "a false positive")}


def train(epochs=40, imgsz=640):
    """Stage 2: fit YOLOv8n on the exactly-labelled synthetic frames."""
    from ultralytics import YOLO
    model = YOLO("yolov8n.pt")          # start from COCO weights, then adapt
    model.train(data=os.path.join(SCENE, "data.yaml"),
                epochs=epochs, imgsz=imgsz, batch=8, workers=2,
                project=OUT, name="train", exist_ok=True,
                verbose=False, plots=False, val=True, seed=0)
    return os.path.join(OUT, "train", "weights", "best.pt")


def evaluate(weights):
    """Stage 3: score on the held-out flight."""
    from ultralytics import YOLO
    model = YOLO(weights)
    m = model.val(data=os.path.join(SCENE, "data.yaml"), split="val",
                  project=OUT, name="val", exist_ok=True, verbose=False,
                  plots=False)
    box = m.box
    return {"precision": round(float(box.mp), 4),
            "recall": round(float(box.mr), 4),
            "mAP50": round(float(box.map50), 4),
            "mAP50_95": round(float(box.map), 4)}


def annotate(weights, conf=0.35):
    """Draw detections on the val flight and report per-frame counts."""
    from ultralytics import YOLO
    from PIL import Image, ImageDraw
    model = YOLO(weights)

    man = json.load(open(os.path.join(SCENE, "val", "manifest.json")))
    img_dir = os.path.join(SCENE, "val", "images")
    out_dir = os.path.join(OUT, "annotated")
    os.makedirs(out_dir, exist_ok=True)

    rows = []
    for rec in man["frames"]:
        path = os.path.join(img_dir, rec["file"])
        res = model.predict(path, conf=conf, verbose=False)[0]
        img = Image.open(path).convert("RGB")
        d = ImageDraw.Draw(img)

        boxes = res.boxes.xyxy.tolist() if res.boxes is not None else []
        scores = res.boxes.conf.tolist() if res.boxes is not None else []
        for (x0, y0, x1, y1), sc in zip(boxes, scores):
            d.rectangle([x0, y0, x1, y1], outline=(0, 255, 140), width=2)
            d.text((x0 + 2, max(y0 - 11, 0)), "log %.2f" % sc,
                   fill=(0, 255, 140))

        truth = len(rec["boxes"])
        d.text((12, 12), "ENTERPRISE UAS  //  FELLED TIMBER DETECTION",
               fill=(0, 255, 140))
        d.text((12, 27), "AGL %5.1f m    GSD %.2f cm/px"
               % (rec["agl_m"], rec["gsd_cm"]), fill=(0, 255, 140))
        d.text((12, 42), "YOLOv8n  conf>%.2f    DETECTED %d / %d actual"
               % (conf, len(boxes), truth), fill=(0, 255, 140))
        d.text((12, img.height - 26),
               "terrain: EA LIDAR 1m   imagery: Sentinel-2   logs: simulated",
               fill=(0, 255, 140))

        img.save(os.path.join(out_dir, rec["file"]))
        rows.append({"frame": rec["frame"], "detected": len(boxes),
                     "actual": truth, "agl_m": rec["agl_m"]})
    return out_dir, rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--conf", type=float, default=0.35)
    parser.add_argument("--skip-pretrained", action="store_true")
    args = parser.parse_args()

    os.makedirs(OUT, exist_ok=True)
    report = {}

    if not args.skip_pretrained:
        log("STAGE 1: off-the-shelf COCO YOLOv8n")
        report["pretrained"] = pretrained_check()

    log("STAGE 2: training YOLOv8n on synthetic labels (%d epochs)"
        % args.epochs)
    weights = train(epochs=args.epochs)
    log("weights: %s" % weights)

    log("STAGE 3: evaluating on the held-out flight")
    report["trained"] = evaluate(weights)
    log("precision %.3f  recall %.3f  mAP50 %.3f  mAP50-95 %.3f"
        % (report["trained"]["precision"], report["trained"]["recall"],
           report["trained"]["mAP50"], report["trained"]["mAP50_95"]))

    out_dir, rows = annotate(weights, conf=args.conf)
    det = sum(r["detected"] for r in rows)
    act = sum(r["actual"] for r in rows)
    log("annotated %d frames: %d detections against %d labelled instances"
        % (len(rows), det, act))
    report["annotation"] = {"frames": len(rows), "detections": det,
                            "labelled": act, "conf": args.conf}

    with open(os.path.join(OUT, "report.json"), "w") as fh:
        json.dump(report, fh, indent=2)
    log("wrote %s/report.json" % OUT)


if __name__ == "__main__":
    main()
