#!/usr/bin/env python3
"""Render drone flight footage over the real terrain -> data/video/

A self-contained software renderer. Unreal has the same scene and is correctly
geolocated, but it proved unreliable to drive headlessly on this machine --
windowed mode segfaults inside the NVIDIA Vulkan driver during swapchain
present, and material creation hangs the game thread. Video delivery should not
depend on that, so this renders straight from the same source data: EA 1 m
LIDAR for the surface and Sentinel-2 for the colour.

Method
------
Classic heightmap ray-marching, one ray per screen column, vectorised in numpy.
For each column the ray walks outward from the camera in ground-plane steps;
at each step the terrain height is sampled and projected to a screen row, and
the column is painted downward from the highest point reached so far. Painting
front-to-back with a running horizon gives correct occlusion for free -- ridges
hide the ground behind them without any depth buffer.

Shading multiplies the satellite albedo by a Lambertian term from the terrain
normal, plus distance haze. So the colour is real imagery and the relief is
real LIDAR; only the lighting is synthetic.
"""

from __future__ import annotations

import argparse
import json
import math
import os

import numpy as np

from common import DATA, fail, log

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")
OUT_DIR = os.path.join(DATA, "video")


def load_scene(terrain_dir):
    from PIL import Image
    meta = json.load(open(os.path.join(terrain_dir, "terrain.json")))
    raw = np.asarray(Image.open(os.path.join(terrain_dir, "heightmap.png"))
                     ).astype(np.float32)
    e = meta["elevation_m"]
    per_m = 128.0 / (meta["unreal_landscape"]["scale_z"] / 100.0)
    height = (raw - 32768.0) / per_m + e["mid"]

    tex_dir = os.path.join(terrain_dir, "textures")
    tex_json = os.path.join(tex_dir, "textures.json")
    if os.path.exists(tex_json):
        tex_meta = json.load(open(tex_json))
        albedo = np.asarray(Image.open(os.path.join(tex_dir,
                                                    tex_meta["albedo_png"])
                                       ).convert("RGB")).astype(np.float32)
    else:
        # No imagery: fall back to elevation-shaded grey so the geometry still
        # reads, rather than failing outright.
        log("no texture found -- using elevation shading")
        norm = (height - height.min()) / max(height.ptp(), 1e-6)
        albedo = np.dstack([120 + 90 * norm] * 3).astype(np.float32)
        tex_meta = {"date": "n/a"}
    return meta, height, albedo, tex_meta


def bilinear(field, x, y):
    """Sample a 2-D field at fractional grid coordinates."""
    h, w = field.shape[:2]
    x = np.clip(x, 0, w - 1.001)
    y = np.clip(y, 0, h - 1.001)
    x0 = x.astype(np.int32)
    y0 = y.astype(np.int32)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = (x - x0)[..., None] if field.ndim == 3 else (x - x0)
    fy = (y - y0)[..., None] if field.ndim == 3 else (y - y0)
    top = field[y0, x0] * (1 - fx) + field[y0, x1] * fx
    bot = field[y1, x0] * (1 - fx) + field[y1, x1] * fx
    return top * (1 - fy) + bot * fy


class Renderer:
    def __init__(self, meta, height, albedo, width=960, height_px=540):
        self.meta = meta
        self.hmap = height
        self.albedo = albedo
        self.W = width
        self.H = height_px
        b = meta["bounds_osgb"]
        self.e0, self.e1 = b["east_min"], b["east_max"]
        self.n0, self.n1 = b["north_min"], b["north_max"]
        self.hn = height.shape[0]
        self.an = albedo.shape[0]
        # Sun from the south-west, fairly low: rakes the relief.
        az, alt = math.radians(225.0), math.radians(38.0)
        self.sun = np.array([math.cos(alt) * math.sin(az),
                             math.cos(alt) * math.cos(az),
                             math.sin(alt)])
        self.sky_top = np.array([92.0, 132.0, 190.0])
        self.sky_hor = np.array([188.0, 206.0, 226.0])

    def _grid(self, east, north, n):
        gx = (east - self.e0) / (self.e1 - self.e0) * (n - 1)
        gy = (self.n1 - north) / (self.n1 - self.n0) * (n - 1)
        return gx, gy

    def ground(self, east, north):
        gx, gy = self._grid(np.asarray(east, float), np.asarray(north, float),
                            self.hn)
        return bilinear(self.hmap, gx, gy)

    def render(self, cam_e, cam_n, cam_z, yaw_deg, pitch_deg, hfov_deg=75.0,
               far=7000.0, step0=2.0, haze=0.00008):
        W, H = self.W, self.H
        frame = np.zeros((H, W, 3), np.float32)

        # Sky gradient.
        t = np.linspace(0, 1, H)[:, None]
        frame[:] = (self.sky_top * (1 - t) + self.sky_hor * t)[:, None, :]

        yaw = math.radians(yaw_deg)
        pitch = math.radians(pitch_deg)
        hfov = math.radians(hfov_deg)
        aspect = H / float(W)
        focal = (W / 2.0) / math.tan(hfov / 2.0)

        # One ray direction per column.
        col = np.arange(W) - W / 2.0
        ang = np.arctan2(col, focal)
        dir_e = np.sin(yaw + ang)
        dir_n = np.cos(yaw + ang)

        horizon = np.full(W, H, np.int32)      # highest painted row per column
        z = step0
        # Growing step: near ground needs fine sampling, distance does not.
        while z < far:
            pe = cam_e + dir_e * z
            pn = cam_n + dir_n * z

            gx, gy = self._grid(pe, pn, self.hn)
            gh = bilinear(self.hmap, gx, gy)

            # Project to a screen row. `rel` is the downward angle (small-angle
            # tangent) from the camera to this ground point; tan(pitch) shifts
            # the horizon. Pitch is positive up, so pitching DOWN (negative)
            # must move the ground UP the frame -- hence + tan(pitch), not
            # minus. Getting this backwards renders nothing but sky.
            rel = (cam_z - gh) / max(z, 1e-6)
            row = ((H / 2.0) + focal * (rel + math.tan(pitch))).astype(np.int32)

            visible = row < horizon
            if visible.any():
                ax, ay = self._grid(pe, pn, self.an)
                colr = bilinear(self.albedo, ax, ay)

                # Lambert from the local normal, sampled at one grid step.
                d = (self.e1 - self.e0) / (self.hn - 1)
                hx = bilinear(self.hmap, *self._grid(pe + d, pn, self.hn))
                hy = bilinear(self.hmap, *self._grid(pe, pn + d, self.hn))
                nx = -(hx - gh) / d
                ny = -(hy - gh) / d
                inv = 1.0 / np.sqrt(nx * nx + ny * ny + 1.0)
                lam = np.clip((nx * self.sun[0] + ny * self.sun[1] + self.sun[2])
                              * inv, 0.0, 1.0)
                shade = (0.32 + 0.68 * lam)[:, None]

                fog = np.exp(-haze * z)
                px = colr * shade * fog + self.sky_hor * (1.0 - fog)
                # Sentinel albedo is low-contrast by nature; a gentle S-curve
                # about mid-grey makes the scene read like aerial footage
                # rather than a flat map.
                px = 128.0 + (px - 128.0) * 1.28
                px = np.clip(px, 0, 255)

                cols = np.nonzero(visible)[0]
                for c in cols:
                    r = max(row[c], 0)
                    if r < horizon[c]:
                        frame[r:horizon[c], c] = px[c]
                        horizon[c] = r

            z += max(step0, z * 0.012)

        return frame.astype(np.uint8)


def overlay(frame, lines, corner_lines=None, reticle=True, tint=(120, 255, 150)):
    """Simple UAV-style HUD, drawn with numpy so there is no font dependency."""
    from PIL import Image, ImageDraw
    img = Image.fromarray(frame)
    d = ImageDraw.Draw(img)
    W, H = img.size
    col = tuple(int(c) for c in tint)

    if reticle:
        cx, cy = W // 2, H // 2
        d.line([(cx - 26, cy), (cx - 8, cy)], fill=col, width=2)
        d.line([(cx + 8, cy), (cx + 26, cy)], fill=col, width=2)
        d.line([(cx, cy - 26), (cx, cy - 8)], fill=col, width=2)
        d.line([(cx, cy + 8), (cx, cy + 26)], fill=col, width=2)
        for dx, dy in ((0, 0),):
            d.rectangle([cx - 60 + dx, cy - 42 + dy, cx + 60, cy + 42],
                        outline=col, width=1)

    y = 12
    for text in lines:
        d.text((14, y), text, fill=col)
        y += 15
    if corner_lines:
        y = H - 14 * len(corner_lines) - 10
        for text in corner_lines:
            d.text((14, y), text, fill=col)
            y += 14
    return np.asarray(img)


def fly(renderer, meta, shot, frames, out_dir, hud=None, size=(960, 540)):
    os.makedirs(out_dir, exist_ok=True)
    from PIL import Image
    b = meta["bounds_osgb"]
    written = 0
    for i in range(frames):
        u = i / float(max(frames - 1, 1))
        cam = shot(u)
        frame = renderer.render(cam["e"], cam["n"], cam["z"], cam["yaw"],
                                cam["pitch"], hfov_deg=cam.get("hfov", 70.0))
        if hud:
            frame = overlay(frame, *hud(u, cam))
        Image.fromarray(frame).save(os.path.join(out_dir, "f_%04d.png" % i))
        written += 1
        if i % 20 == 0:
            log("  frame %d/%d" % (i, frames))
    return written


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terrain", default=TERRAIN_DIR)
    parser.add_argument("--frames", type=int, default=8)
    parser.add_argument("--out", default=os.path.join(OUT_DIR, "test"))
    args = parser.parse_args()

    meta, height, albedo, tex = load_scene(args.terrain)
    log("terrain %s, elevation %.0f-%.0f m, texture %s"
        % (height.shape, height.min(), height.max(), tex.get("date")))
    r = Renderer(meta, height, albedo)
    b = meta["bounds_osgb"]
    ce = (b["east_min"] + b["east_max"]) / 2
    cn = (b["north_min"] + b["north_max"]) / 2

    def shot(u):
        return {"e": ce - 3000 + 6000 * u, "n": cn - 2500,
                "z": r.ground(ce, cn) + 400, "yaw": 0.0, "pitch": -8.0}

    n = fly(r, meta, shot, args.frames, args.out)
    log("wrote %d frames to %s" % (n, args.out))
