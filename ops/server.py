#!/usr/bin/env python3
"""Live operations view -- replays a sortie in real time.

    python3 ops/server.py            # then open http://127.0.0.1:8810/

Why this is separate from the map
---------------------------------
CLAUDE.md requires the public map to be static, serverless and to work with no
network at judging. A live feed needs a running process, so the two are kept
apart: `web/` stays a static artefact that deploys to GitHub Pages, and this is
a local application for the demo. Nothing here is required for the map to work.

What it does
------------
Walks the planned sortie on its real timeline, using the `t_s` stamps the
planner computed from cruise speed and turn penalties. At each waypoint it
serves the captured RGB and thermal frames and the fuel-state reading derived
from them, so you watch coverage and evidence accumulate at the rate the
aircraft would actually produce them -- including the part where a 36-minute
endurance buys you a third of one 2 km cell.

Stdlib only: no Flask, no websockets, no build step.
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import os
import posixpath
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OPS = os.path.dirname(os.path.abspath(__file__))


class Sortie:
    """Replay clock and state for one sortie."""

    def __init__(self, speed=8.0):
        self.speed = speed
        self.lock = threading.Lock()
        self.started = None
        self.playing = False

        route = json.load(open(os.path.join(DATA, "unreal", "patrol_route.json")))
        self.origin = route["origin_osgb"]
        observed = json.load(open(os.path.join(DATA, "fuel_observed.geojson")))
        self.frames = sorted(
            (f["properties"] for f in observed["features"]),
            key=lambda p: p["t_s"])
        self.provenance = observed.get("provenance", {})

        drone = json.load(open(os.path.join(DATA, "drone_profiles.json")))
        self.endurance_min = drone["endurance"]["usable_min"]
        self.airframe = drone["airframe"]["model"]

        geo = json.load(open(os.path.join(DATA, "patrol_route.geojson")))
        line = next(f for f in geo["features"]
                    if f["properties"].get("kind") == "survey_route")
        hub = next(f for f in geo["features"]
                   if f["properties"].get("kind") == "hub")
        self.route_lonlat = line["geometry"]["coordinates"]
        self.route_meta = line["properties"]
        self.hub_lonlat = hub["geometry"]["coordinates"]

        # Frame footprints in lon/lat for the map.
        self.footprints = [f["geometry"]["coordinates"][0]
                           for f in observed["features"]]

    def start(self):
        with self.lock:
            self.started = time.time()
            self.playing = True

    def reset(self):
        with self.lock:
            self.started = None
            self.playing = False

    def state(self):
        with self.lock:
            if not self.playing or self.started is None:
                elapsed = 0.0
            else:
                elapsed = (time.time() - self.started) * self.speed

            done = [f for f in self.frames if f["t_s"] <= elapsed]
            current = done[-1] if done else None
            # Only some positions have a written image; show the most recent
            # one that does, while the numbers come from every position.
            shown = None
            for f in reversed(done):
                if f.get("image_saved"):
                    shown = f
                    break
            total = self.frames[-1]["t_s"] if self.frames else 1.0
            finished = elapsed >= total

            # Cumulative UNION area, precomputed per frame by
            # analyse_capture.py. Summing footprints here would overstate
            # coverage 5.9x, because frames overlap heavily at thermal
            # along-track spacing.
            covered_km2 = done[-1]["covered_km2"] if done else 0.0

            cured = [f["cured_fraction"] for f in done
                     if f["cured_fraction"] is not None]
            thermal = [f["thermal_mean_c"] for f in done]

            return {
                "playing": self.playing and not finished,
                "finished": finished,
                "elapsed_s": round(elapsed, 1),
                "elapsed_min": round(elapsed / 60.0, 2),
                "endurance_min": self.endurance_min,
                "total_s": total,
                "frames_done": len(done),
                "frames_total": len(self.frames),
                "current": current,
                "shown": shown,
                "current_index": (len(done) - 1) if done else -1,
                "covered_km2": round(covered_km2, 4),
                "mean_cured": round(sum(cured) / len(cured), 4) if cured else None,
                "mean_thermal_c": (round(sum(thermal) / len(thermal), 2)
                                   if thermal else None),
                "footprints_done": self.footprints[:len(done)],
            }

    def config(self):
        return {
            "airframe": self.airframe,
            "endurance_min": self.endurance_min,
            "route": self.route_lonlat,
            "route_meta": self.route_meta,
            "hub": self.hub_lonlat,
            "speed": self.speed,
            "provenance": self.provenance,
            "frames": [{"index": f["index"], "t_s": f["t_s"],
                        "gsd_cm": f["gsd_cm"], "agl_m": f["agl_m"]}
                       for f in self.frames],
        }


SORTIE = None


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # the console is for the operator, not the access log

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path, ctype=None):
        if not os.path.isfile(path):
            self._send(404, {"error": "not found", "path": path})
            return
        with open(path, "rb") as fh:
            body = fh.read()
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        self._send(200, body, ctype)

    def do_GET(self):
        route = self.path.split("?", 1)[0]

        if route in ("/", "/index.html"):
            return self._file(os.path.join(OPS, "ops.html"), "text/html")
        if route == "/api/config":
            return self._send(200, SORTIE.config())
        if route == "/api/state":
            return self._send(200, SORTIE.state())
        if route == "/api/start":
            SORTIE.start()
            return self._send(200, {"ok": True})
        if route == "/api/reset":
            SORTIE.reset()
            return self._send(200, {"ok": True})

        # Vendored Leaflet, reused from the static site rather than duplicated.
        if route.startswith("/vendor/"):
            rel = posixpath.normpath(route[len("/vendor/"):]).lstrip("/")
            base = os.path.join(ROOT, "web", "vendor")
            full = os.path.normpath(os.path.join(base, rel))
            if not full.startswith(os.path.abspath(base) + os.sep):
                return self._send(403, {"error": "outside the vendor directory"})
            return self._file(full)

        # Frames and any data file, path-checked so this cannot serve the disk.
        if route.startswith("/data/"):
            rel = posixpath.normpath(route[len("/data/"):]).lstrip("/")
            full = os.path.normpath(os.path.join(DATA, rel))
            if not full.startswith(os.path.abspath(DATA) + os.sep):
                return self._send(403, {"error": "outside the data directory"})
            return self._file(full)

        self._send(404, {"error": "no such route", "path": route})


def main():
    global SORTIE
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8810)
    parser.add_argument("--speed", type=float, default=8.0,
                        help="replay multiplier; 1.0 is the real 35-minute "
                             "sortie, 8 fits a demo")
    args = parser.parse_args()

    SORTIE = Sortie(speed=args.speed)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print("ops view on http://127.0.0.1:%d/  (replay x%.0f, %d frames, "
          "%.1f min sortie)" % (args.port, args.speed, len(SORTIE.frames),
                                SORTIE.frames[-1]["t_s"] / 60.0))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")


if __name__ == "__main__":
    main()
