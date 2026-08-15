#!/usr/bin/env python3
"""Place felled logs in the scene and render them with the terrain.

Logs are drawn as capsule-ish cylinders lying on the ground, rasterised after
the terrain pass using the same camera model, so they sit at the correct scale
and position for the altitude they are viewed from. Each one is projected to a
2-D box at render time, which gives exact ground-truth labels for free -- and
ground truth is the whole point: without it a detector can be demonstrated but
not scored.

Sizes are realistic for UK forestry. A Sitka spruce thinning stem cut to
standard length is around 3-5 m long and 0.25-0.45 m across; stacked roadside
timber runs longer. At 60 m AGL on the wide lens the ground sample is about
5 cm, so a 4 m log is roughly 80 px across the frame -- comfortably detectable.
At 500 m on the narrow lens it is about 12 px, which is where detection starts
to fail, and that contrast is worth showing.
"""

from __future__ import annotations

import math

import numpy as np


class Log:
    """A felled log: position on the ground, heading, length, diameter."""

    def __init__(self, east, north, heading_deg, length=4.2, diameter=0.38,
                 shade=1.0):
        self.e = east
        self.n = north
        self.heading = math.radians(heading_deg)
        self.length = length
        self.diameter = diameter
        self.shade = shade

    def endpoints(self):
        dx = math.sin(self.heading) * self.length / 2.0
        dy = math.cos(self.heading) * self.length / 2.0
        return (self.e - dx, self.n - dy), (self.e + dx, self.n + dy)


def scatter_logs(rng, centre_e, centre_n, count=14, spread=55.0,
                 stack_frac=0.45):
    """A plausible felled-timber layout: a roadside stack plus singles.

    Real harvesting leaves both -- neatly stacked cordwood at the extraction
    point and individual stems dropped where they fell. A detector that only
    ever sees tidy stacks learns the wrong thing.
    """
    logs = []
    n_stack = int(count * stack_frac)

    # Stack: parallel logs, tight spacing, common heading.
    stack_head = rng.uniform(0, 180)
    sx = centre_e + rng.uniform(-spread * 0.5, spread * 0.5)
    sy = centre_n + rng.uniform(-spread * 0.5, spread * 0.5)
    perp = math.radians(stack_head + 90)
    for i in range(n_stack):
        off = (i - n_stack / 2.0) * 0.55
        logs.append(Log(sx + math.sin(perp) * off, sy + math.cos(perp) * off,
                        stack_head + rng.uniform(-4, 4),
                        length=rng.uniform(3.6, 5.0),
                        diameter=rng.uniform(0.30, 0.45),
                        shade=rng.uniform(0.85, 1.15)))

    # Singles: scattered, random headings.
    for _ in range(count - n_stack):
        logs.append(Log(centre_e + rng.uniform(-spread, spread),
                        centre_n + rng.uniform(-spread, spread),
                        rng.uniform(0, 360),
                        length=rng.uniform(2.8, 5.4),
                        diameter=rng.uniform(0.24, 0.44),
                        shade=rng.uniform(0.8, 1.2)))
    return logs


def _project(rend, cam, pe, pn, pz):
    """World point -> (col, row, range). None if behind the camera."""
    yaw = math.radians(cam["yaw"])
    pitch = math.radians(cam["pitch"])
    focal = (rend.W / 2.0) / math.tan(math.radians(cam.get("hfov", 70.0)) / 2.0)

    de = pe - cam["e"]
    dn = pn - cam["n"]
    # Rotate into camera frame: +forward along yaw, +right perpendicular.
    fwd = de * math.sin(yaw) + dn * math.cos(yaw)
    right = de * math.cos(yaw) - dn * math.sin(yaw)
    if fwd <= 1.0:
        return None

    col = rend.W / 2.0 + focal * (right / fwd)
    rel = (cam["z"] - pz) / fwd
    row = rend.H / 2.0 + focal * (rel + math.tan(pitch))
    return col, row, fwd


def draw_logs(frame, rend, cam, logs, haze=0.00008):
    """Rasterise logs over the terrain frame. Returns ground-truth boxes."""
    H, W = frame.shape[:2]
    out = frame.copy()
    boxes = []

    # Far to near, so nearer logs overwrite farther ones.
    order = sorted(logs, key=lambda L: -((L.e - cam["e"]) ** 2 +
                                         (L.n - cam["n"]) ** 2))
    for log in order:
        (ae, an), (be, bn) = log.endpoints()
        az = float(rend.ground(ae, an)) + log.diameter / 2.0
        bz = float(rend.ground(be, bn)) + log.diameter / 2.0
        pa = _project(rend, cam, ae, an, az)
        pb = _project(rend, cam, be, bn, bz)
        if pa is None or pb is None:
            continue
        (ca, ra, da), (cb, rb, db) = pa, pb
        rng_m = (da + db) / 2.0

        # On-screen thickness from the true diameter at this range.
        focal = (W / 2.0) / math.tan(math.radians(cam.get("hfov", 70.0)) / 2.0)
        thick = max(focal * log.diameter / max(rng_m, 1.0), 1.0)
        if thick < 1.2:
            continue                      # smaller than a pixel: not drawn

        # Bark colour, darkened with distance haze like the terrain.
        fog = math.exp(-haze * rng_m)
        base = np.array([118.0, 88.0, 58.0]) * log.shade
        cut = np.array([196.0, 168.0, 124.0]) * log.shade   # pale sawn end
        sky = rend.sky_hor
        base = base * fog + sky * (1 - fog)
        cut = cut * fog + sky * (1 - fog)

        n_steps = max(int(math.hypot(cb - ca, rb - ra)) * 2, 8)
        half = thick / 2.0
        for s in range(n_steps + 1):
            t = s / float(n_steps)
            cc = ca + (cb - ca) * t
            rr = ra + (rb - ra) * t
            c0, c1 = int(cc - half), int(cc + half) + 1
            r0, r1 = int(rr - half), int(rr + half) + 1
            if c1 < 0 or c0 >= W or r1 < 0 or r0 >= H:
                continue
            c0, c1 = max(c0, 0), min(c1, W)
            r0, r1 = max(r0, 0), min(r1, H)
            # Cylindrical shading: bright along the top, dark at the edges.
            hgt = r1 - r0
            if hgt <= 0 or c1 <= c0:
                continue
            grad = np.linspace(-1, 1, hgt)[:, None]
            shade = (1.15 - 0.55 * np.abs(grad))
            patch = np.clip(base[None, None, :] * shade[:, :, None], 0, 255)
            out[r0:r1, c0:c1] = patch
            if s in (0, n_steps):
                out[r0:r1, c0:c1] = np.clip(
                    cut[None, None, :] * shade[:, :, None], 0, 255)

        x0, x1 = sorted((ca, cb))
        y0, y1 = sorted((ra, rb))
        x0, x1 = x0 - half, x1 + half
        y0, y1 = y0 - half, y1 + half
        if x1 < 0 or x0 >= W or y1 < 0 or y0 >= H:
            continue
        boxes.append({
            "x0": max(x0, 0), "y0": max(y0, 0),
            "x1": min(x1, W - 1), "y1": min(y1, H - 1),
            "range_m": round(rng_m, 1), "length_m": round(log.length, 2),
            "px_length": round(math.hypot(cb - ca, rb - ra), 1),
            "px_thick": round(thick, 1),
            "east": round(log.e, 2), "north": round(log.n, 2),
        })
    return out, boxes
