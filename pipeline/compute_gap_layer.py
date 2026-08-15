#!/usr/bin/env python3
"""The gap layer -> data/gap_layer.geojson

Definition (CLAUDE.md item 5): a cell is a gap when it is

    fire-prone  AND  outside every station's isochrone  AND  not built-up

Method
------
A 2 km grid over England, in EPSG:27700 so that distances and areas are in
metres rather than degrees. Each cell is scored, then only actual gap cells are
written -- the full grid is ~33k cells and most of it is neither fire-prone nor
uncovered, so writing all of it would bloat the layer for no information.

Why England only: the station dataset is England-only. Score Scotland or Wales
against it and every moor there reads as an uncovered gap purely because we
hold no stations for it -- an artefact, not a finding.

Fire-prone
----------
EFFIS burnt-area polygons for every available year, buffered by NEIGHBOURHOOD_M.
Fires recur near old burns rather than exactly on them, so a cell adjacent to
repeated burning counts as fire-prone. Score combines how many distinct years
burned in the neighbourhood (recurrence) with how much area burned (severity),
because one huge one-off and a decade of repeat burning are different problems.

Grid cells are the unit deliberately: the browser needs to recompute coverage
live as drone hubs are dropped, and testing "is this centroid within R km of a
hub" over a few thousand cells is trivial in JS. The same centroids are what a
greedy set-cover would pick from.
"""

from __future__ import annotations

import argparse
import glob
import json
import os

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from common import DATA, WGS84, fail, log, provenance, read_geojson, write_geojson

OSGB = "EPSG:27700"
CELL_M = 2000            # 2 km grid
NEIGHBOURHOOD_M = 2000   # how far fire-proneness spreads from a past burn
COVERAGE_BAND = "15min"  # the band that counts as "covered" for the gap test


def build_grid(england, cell_m: int) -> gpd.GeoDataFrame:
    minx, miny, maxx, maxy = england.total_bounds
    xs = np.arange(np.floor(minx / cell_m) * cell_m, maxx + cell_m, cell_m)
    ys = np.arange(np.floor(miny / cell_m) * cell_m, maxy + cell_m, cell_m)
    log("grid extent %.0f x %.0f cells" % (len(xs), len(ys)))

    cells = [shapely.box(x, y, x + cell_m, y + cell_m)
             for x in xs for y in ys]
    grid = gpd.GeoDataFrame({"geometry": cells}, crs=OSGB)

    # Keep only cells that actually touch England.
    land = england.union_all()
    grid = grid[grid.intersects(land)].reset_index(drop=True)
    log("grid: %d cells over England" % len(grid))
    return grid


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isochrones", default=None,
                        help="override the coverage layer path (testing only; "
                             "the committed layer always comes from ORS)")
    parser.add_argument("--band", default=COVERAGE_BAND)
    parser.add_argument("--out", default="gap_layer.geojson")
    args = parser.parse_args()

    # --- inputs -----------------------------------------------------------
    countries = read_geojson("countries.geojson")
    england = countries[countries["name"] == "England"].to_crs(OSGB)
    if england.empty:
        fail("England not found in countries.geojson")

    iso_path = args.isochrones or os.path.join(
        DATA, "isochrones_%s.geojson" % args.band)
    if not os.path.exists(iso_path):
        fail("%s is missing -- run fetch_isochrones.py first (it needs "
             "ORS_API_KEY). The gap layer is meaningless without real "
             "coverage, so nothing is written." % os.path.basename(iso_path))
    isochrones = gpd.read_file(iso_path).to_crs(OSGB)
    coverage = shapely.make_valid(isochrones.union_all())
    log("coverage (%s): %.0f km2" % (args.band, coverage.area / 1e6))

    builtup = read_geojson("builtup_areas.geojson").to_crs(OSGB)

    fire_files = sorted(glob.glob(os.path.join(DATA, "wildfire_*.geojson")))
    if not fire_files:
        fail("no wildfire_*.geojson layers -- run fetch_wildfire_history.py")
    fires = []
    for path in fire_files:
        year = int(os.path.basename(path).split("_")[1].split(".")[0])
        layer = gpd.read_file(path).to_crs(OSGB)
        layer["year"] = year
        fires.append(layer)
    fires = pd.concat(fires, ignore_index=True)
    fires = gpd.GeoDataFrame(fires, geometry="geometry", crs=OSGB)
    log("fire history: %d polygons across %d years"
        % (len(fires), fires["year"].nunique()))

    # --- grid and scoring -------------------------------------------------
    grid = build_grid(england, CELL_M)
    grid["cell_id"] = range(len(grid))

    # Fire-proneness: join cells to buffered burns, then aggregate per cell.
    prone = fires.copy()
    prone["geometry"] = prone.geometry.buffer(NEIGHBOURHOOD_M)
    joined = gpd.sjoin(grid, prone[["geometry", "year", "area_ha"]],
                       how="inner", predicate="intersects")
    if joined.empty:
        fail("no grid cell intersects any historical burn -- check CRS")

    stats = joined.groupby("cell_id").agg(
        years_burned=("year", "nunique"),
        fires_nearby=("year", "size"),
        burned_ha=("area_ha", "sum")).reset_index()
    log("%d cells are fire-prone" % len(stats))

    grid = grid.merge(stats, on="cell_id", how="inner")

    # Exclusions. `intersects` on a 2 km cell would drop a cell for clipping
    # one field corner of a town, so require the cell centroid to be inside --
    # that is the same test the browser applies to drone hub circles.
    centroids = gpd.GeoDataFrame(geometry=grid.geometry.centroid, crs=OSGB)

    urban_hits = gpd.sjoin(centroids, builtup[["geometry"]], how="left",
                           predicate="within")
    grid["urban"] = urban_hits.groupby(level=0)["index_right"].first().notna().values

    grid["covered"] = centroids.within(coverage).values

    gap = grid[~grid["urban"] & ~grid["covered"]].copy()
    log("of %d fire-prone cells: %d urban, %d covered, %d GAP"
        % (len(grid), int(grid["urban"].sum()), int(grid["covered"].sum()),
           len(gap)))
    if gap.empty:
        fail("no gap cells found -- that would mean full coverage everywhere, "
             "which is not credible; check the inputs")

    # --- score ------------------------------------------------------------
    # Recurrence matters more than a single big burn, so years_burned leads.
    # Both terms are rank-normalised to 0-1 so neither unit dominates, then
    # blended 60/40 and rescaled so the worst cell reads 1.0 on the map.
    years_norm = gap["years_burned"].rank(pct=True)
    area_norm = gap["burned_ha"].rank(pct=True)
    score = 0.6 * years_norm + 0.4 * area_norm
    gap["score"] = (score / score.max()).round(4)

    gap["centroid_lon"] = gap.geometry.centroid.to_crs(WGS84).x.round(5)
    gap["centroid_lat"] = gap.geometry.centroid.to_crs(WGS84).y.round(5)

    out = gap[["cell_id", "score", "years_burned", "fires_nearby", "burned_ha",
               "centroid_lon", "centroid_lat", "geometry"]].copy()
    out["burned_ha"] = out["burned_ha"].round(1)

    log("gap area: %.0f km2 across %d cells"
        % (out.geometry.area.sum() / 1e6, len(out)))
    log("score range %.3f - %.3f, years_burned 1-%d"
        % (out["score"].min(), out["score"].max(), out["years_burned"].max()))

    write_geojson(args.out, out.to_crs(WGS84), provenance(
        source="Computed: EFFIS burn history x ORS isochrones x ONS built-up areas",
        url="",
        licence="Derived from OGL and Copernicus EMS sources; see the input layers",
        notes="%d m grid over England. A cell is a gap when its centroid is "
              "outside the %s drive-time coverage, outside built-up areas, and "
              "within %d m of a historical EFFIS burn. score = 0.6*rank(distinct "
              "years burned) + 0.4*rank(total burned ha), rescaled to 1.0. "
              "England only because the station dataset is England only."
              % (CELL_M, args.band, NEIGHBOURHOOD_M)),
        precision=1e-5)

    # One shared manifest keyed by band, merged rather than replaced, so
    # running each band in turn accumulates instead of clobbering. The frontend
    # reads this to build its band switcher without hardcoding anything.
    index_path = os.path.join(DATA, "gap_index.json")
    index = {"bands": {}, "cell_m": CELL_M, "cell_km2": (CELL_M / 1000.0) ** 2,
             "neighbourhood_m": NEIGHBOURHOOD_M}
    if os.path.exists(index_path):
        try:
            index.update(json.load(open(index_path)))
        except ValueError:
            pass
    index.setdefault("bands", {})[args.band] = {
        "file": args.out,
        "cells": len(out),
        "gap_km2": round(out.geometry.area.sum() / 1e6, 1),
        "coverage_km2": round(coverage.area / 1e6, 1),
    }
    with open(index_path, "w") as fh:
        json.dump(index, fh, indent=2, sort_keys=True)
    log("wrote data/gap_index.json (%d band(s): %s)"
        % (len(index["bands"]), ", ".join(sorted(index["bands"]))))


if __name__ == "__main__":
    main()
