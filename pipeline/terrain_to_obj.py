#!/usr/bin/env python3
"""Turn the LIDAR heightmap into a mesh Unreal can import -> data/unreal/terrain/

Why a mesh and not a Landscape
------------------------------
A Landscape actor is the right Unreal representation for terrain, but this
build's Python API only exposes `landscape_import_heightmap_from_render_target`,
which needs an existing Landscape and a render target populated by other means.
Scripting around that is fighting the tool. Importing a mesh through
AssetImportTask is a path already proven to work in this project, so that is
what this produces. `unreal/README.md` documents the Landscape route as the
higher-fidelity manual alternative -- it takes the PNG directly and keeps the
full 1.98 m sampling.

Geolocation
-----------
Vertices are in metres relative to the same origin the rest of the Unreal
export uses, with the same X=north / Y=east / Z=up axis mapping, so the terrain
lands in the correct place relative to the stations, gap cells and burn scars
already exported. Z is true elevation above Ordnance Datum, so a drone at
"120 m AGL" can be flown at terrain height plus 120.
"""

from __future__ import annotations

import argparse
import json
import os

import numpy as np
from PIL import Image

from common import DATA, fail, log

TERRAIN_DIR = os.path.join(DATA, "unreal", "terrain")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--grid", type=int, default=513,
                        help="vertices per side; 513 gives ~15.6 m quads over "
                             "8 km, 1025 gives ~7.8 m at 4x the file size")
    parser.add_argument("--out", default="terrain.obj")
    args = parser.parse_args()

    manifest_path = os.path.join(TERRAIN_DIR, "terrain.json")
    if not os.path.exists(manifest_path):
        fail("terrain.json missing -- run fetch_terrain.py first")
    terrain = json.load(open(manifest_path))

    heights = np.asarray(Image.open(os.path.join(TERRAIN_DIR, "heightmap.png"))
                         ).astype(np.float64)
    elev = terrain["elevation_m"]
    z_scale = terrain["unreal_landscape"]["scale_z"]
    per_metre = 128.0 / (z_scale / 100.0)
    elevation = (heights - 32768) / per_metre + elev["mid"]

    # Decimate to the requested grid.
    n = args.grid
    idx = np.linspace(0, elevation.shape[0] - 1, n).astype(int)
    z = elevation[np.ix_(idx, idx)]

    bounds = terrain["bounds_osgb"]
    east = np.linspace(bounds["east_min"], bounds["east_max"], n)
    north = np.linspace(bounds["north_max"], bounds["north_min"], n)  # row 0 = north

    # Same origin and axis mapping as export_unreal.py.
    export_manifest = os.path.join(DATA, "unreal", "manifest.json")
    if os.path.exists(export_manifest):
        origin = json.load(open(export_manifest))["origin_osgb"]
        ox, oy = origin["easting"], origin["northing"]
        log("using the shared export origin: E %.1f N %.1f" % (ox, oy))
    else:
        ox, oy = terrain["centre_osgb"]["easting"], terrain["centre_osgb"]["northing"]
        log("no shared export manifest; using the terrain centre as origin")

    # X = north, Y = east, Z = up. Metres.
    xs = north - oy
    ys = east - ox

    # Unreal's OBJ importer negates Y to convert from OBJ's right-handed
    # convention into Unreal's left-handed one. Measured, not assumed: an
    # earlier export landed at Y = -34330 when the OBJ said +34330, with X and
    # Z correct. Pre-negating here means the asset arrives geolocated instead
    # of mirrored across the north axis -- which is the failure that looks
    # plausible and is completely wrong, since a mirrored Pennine moor still
    # looks like a Pennine moor.
    ys = -ys

    path = os.path.join(TERRAIN_DIR, args.out)
    tmp = path + ".tmp"
    log("writing %d x %d vertices (%.1f m spacing)"
        % (n, n, (bounds["east_max"] - bounds["east_min"]) / (n - 1)))

    with open(tmp, "w") as fh:
        fh.write("# UK Wildfire Response Gap Map -- terrain mesh\n")
        fh.write("# EA LIDAR Composite DTM 1m, OGL. Metres, X=north Y=east Z=up.\n")
        fh.write("# origin OSGB E %.2f N %.2f\n" % (ox, oy))
        fh.write("# elevation is true metres above Ordnance Datum\n")
        for i in range(n):
            row = z[i]
            xi = xs[i]
            # Build each row as one join rather than n writes.
            fh.write("".join("v %.2f %.2f %.2f\n" % (xi, ys[j], row[j])
                             for j in range(n)))
        # Texture coordinates so a vegetation material can be draped later.
        for i in range(n):
            v = 1.0 - i / (n - 1.0)
            fh.write("".join("vt %.6f %.6f\n" % (j / (n - 1.0), v)
                             for j in range(n)))
        fh.write("g terrain\n")
        # Winding is reversed relative to the obvious order because negating Y
        # above mirrors the surface, and mirroring reverses triangle winding.
        # Left as-is, every normal points down and the terrain is invisible
        # from above -- Nanite backface-culls it and you get an empty sky with
        # the overlay markers floating in it.
        for i in range(n - 1):
            base = i * n
            nxt = base + n
            fh.write("".join(
                "f {2}/{2} {1}/{1} {0}/{0}\nf {0}/{0} {3}/{3} {2}/{2}\n".format(
                    base + j + 1, base + j + 2, nxt + j + 2, nxt + j + 1)
                for j in range(n - 1)))
    os.replace(tmp, path)

    size_mb = os.path.getsize(path) / 1e6
    log("wrote %s (%.1f MB, %d verts, %d tris)"
        % (path, size_mb, n * n, (n - 1) * (n - 1) * 2))
    log("elevation in mesh: %.2f to %.2f m above Ordnance Datum"
        % (z.min(), z.max()))
    log("mesh extent: X %.0f..%.0f  Y %.0f..%.0f m from origin"
        % (xs.min(), xs.max(), ys.min(), ys.max()))


if __name__ == "__main__":
    main()
