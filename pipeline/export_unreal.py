#!/usr/bin/env python3
"""Bake the map layers into an Unreal-ready export -> data/unreal/

CLAUDE.md calls this map the ground-truth source for a separate Unreal
simulation. Handing over raw WGS84 GeoJSON would push three easy-to-get-wrong
conversions onto the Unreal side, so they are done once, here, and documented.

1. **Projection.** Degrees are useless in a physics sim -- a degree of longitude
   is 111 km at the equator and 63 km in Scotland. Everything is projected to
   EPSG:27700 (OSGB National Grid), whose units are real metres.

2. **Origin offset.** OSGB eastings run to ~650,000 m, which is 65,000,000 Unreal
   units at the default 1 uu = 1 cm. Single-precision float carries ~7 digits,
   so geometry that far out visibly jitters. All coordinates are made relative
   to an origin (the centroid of the exported extent), keeping values inside a
   few hundred thousand uu.

3. **Handedness.** Unreal is left-handed, X forward, Y right, Z up. Mapping
   East->X and North->Y is right-handed and silently mirrors the whole country.
   This export uses **X = north, Y = east, Z = up**, which preserves handedness
   and reads north-up in the viewport.

Output is plain JSON with flat coordinate arrays -- no geo library needed on the
Unreal side, which matters because the editor's bundled Python has no geopandas.
"""

from __future__ import annotations

import argparse
import glob
import json
import os

import geopandas as gpd

from common import DATA, fail, log, read_geojson

OSGB = "EPSG:27700"
OUT_DIR = os.path.join(DATA, "unreal")
CONTRACT_VERSION = 1
UU_PER_METRE = 100.0    # Unreal default: 1 uu = 1 cm


def to_local(geom_x, geom_y, origin):
    """OSGB metres -> Unreal-space metres, relative to origin, X=north Y=east."""
    return (round(geom_y - origin[1], 2), round(geom_x - origin[0], 2))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--band", default="15min",
                        help="which gap band to export (default 15min)")
    parser.add_argument("--burn-years", default="2019,2022,2025,2026",
                        help="comma-separated years of burn scars to include")
    args = parser.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)

    stations = read_geojson("stations.geojson").to_crs(OSGB)
    gap_file = "gap_layer_%s.geojson" % args.band
    if not os.path.exists(os.path.join(DATA, gap_file)):
        fail("%s missing -- run compute_gap_layer.py --band %s first"
             % (gap_file, args.band))
    gap = read_geojson(gap_file).to_crs(OSGB)

    # Origin at the centre of the station extent: everything of interest sits
    # within a few hundred km of it, well inside float precision.
    minx, miny, maxx, maxy = stations.total_bounds
    origin = (round((minx + maxx) / 2, 2), round((miny + maxy) / 2, 2))
    log("origin (OSGB): easting %.2f, northing %.2f" % origin)

    payload = {
        "contract_version": CONTRACT_VERSION,
        "source_crs": OSGB,
        "source_units": "metres",
        "origin_osgb": {"easting": origin[0], "northing": origin[1]},
        "axis_mapping": "X = north, Y = east, Z = up (left-handed, matches Unreal)",
        "uu_per_metre": UU_PER_METRE,
        "note": ("Coordinates below are METRES relative to origin_osgb. "
                 "Multiply by uu_per_metre for Unreal units. To recover "
                 "absolute OSGB: easting = origin.easting + y, "
                 "northing = origin.northing + x."),
        "layers": {},
    }

    # --- stations: points -------------------------------------------------
    pts = []
    for _, row in stations.iterrows():
        x, y = to_local(row.geometry.x, row.geometry.y, origin)
        pts.append({"n": row["station"], "frs": row["frs"],
                    "type": row["type"], "x": x, "y": y})
    write_layer("stations", {
        "kind": "points",
        "count": len(pts),
        "items": pts,
    }, payload)

    # --- gap cells: a regular grid, so centre + size beats polygons -------
    cells = []
    for _, row in gap.iterrows():
        c = row.geometry.centroid
        x, y = to_local(c.x, c.y, origin)
        cells.append({"x": x, "y": y, "score": float(row["score"]),
                      "years": int(row["years_burned"])})
    write_layer("gap_cells", {
        "kind": "grid_cells",
        "band": args.band,
        "cell_size_m": 2000,
        "count": len(cells),
        "note": "x,y is the cell CENTRE. Cells are axis-aligned squares of "
                "cell_size_m, so a box mesh scaled to that size is enough -- "
                "no polygon tessellation needed.",
        "items": cells,
    }, payload)

    # --- burn scars: real polygons, exported as exterior rings ------------
    years = [y.strip() for y in args.burn_years.split(",") if y.strip()]
    rings = []
    for year in years:
        path = os.path.join(DATA, "wildfire_%s.geojson" % year)
        if not os.path.exists(path):
            log("no burn layer for %s -- skipping" % year)
            continue
        layer = gpd.read_file(path).to_crs(OSGB)
        for _, row in layer.iterrows():
            geom = row.geometry
            parts = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
            for part in parts:
                # Exterior ring only: holes inside a burn scar do not change
                # what the sim needs, which is "this ground burned".
                coords = [to_local(px, py, origin)
                          for px, py in part.exterior.coords]
                flat = [v for pair in coords for v in pair]
                rings.append({"year": int(year),
                              "ha": round(float(row["area_ha"]), 1),
                              "ring": flat})
    write_layer("burn_scars", {
        "kind": "polygon_rings",
        "years": [int(y) for y in years],
        "count": len(rings),
        "note": "ring is a flat [x0,y0,x1,y1,...] exterior ring, metres "
                "relative to origin, closed (last point == first).",
        "items": rings,
    }, payload)

    manifest_path = os.path.join(OUT_DIR, "manifest.json")
    with open(manifest_path, "w") as fh:
        json.dump(payload, fh, indent=2)
    log("wrote data/unreal/manifest.json")

    for name, meta in payload["layers"].items():
        log("  %-12s %6d items  %6.1f KB"
            % (name, meta["count"], meta["bytes"] / 1024))


def write_layer(name: str, layer: dict, payload: dict) -> None:
    """Each layer gets its own file so Unreal can stream what it needs."""
    items = layer.pop("items")
    path = os.path.join(OUT_DIR, "%s.json" % name)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump({"meta": layer, "items": items}, fh)
    os.replace(tmp, path)
    layer["file"] = "%s.json" % name
    layer["bytes"] = os.path.getsize(path)
    payload["layers"][name] = layer


if __name__ == "__main__":
    main()
