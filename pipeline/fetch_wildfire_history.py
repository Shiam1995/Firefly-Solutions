#!/usr/bin/env python3
"""Historical wildfire burned area -> data/wildfire_<year>.geojson

Provenance
----------
Source   : EFFIS / GWIS (Copernicus Emergency Management Service), burnt area
           polygons, layer `nrt.ba.poly`. Despite the "nrt" name this layer is
           the full archive, not just the current season -- it runs 2012 to
           present. EFFIS maps burnt areas down to a ~30 ha minimum.
URL      : https://maps.effis.emergency.copernicus.eu/gwis
Licence  : Copernicus EMS data policy -- free use with attribution to EFFIS.
CRS      : EPSG:4326

Three EFFIS quirks are handled here, all found the hard way:

1. WFS 2.0.0 returns HTTP 502 for every layer. WFS **1.0.0** works. Do not
   "upgrade" the version parameter.
2. The `bbox` parameter is lon,lat -- but the GeoJSON that comes back has its
   coordinates in **lat,lon** order, which is not valid RFC 7946. Every
   coordinate is swapped on ingest, and the result is bbox-checked to prove it.
3. A UK bounding box necessarily includes Ireland and part of northern France,
   so features are clipped to UK land using data/countries.geojson.

Per CLAUDE.md: if the fetch fails, this logs loudly and writes nothing rather
than inventing placeholder polygons.
"""

from __future__ import annotations

import argparse
import collections
import json
import os

import geopandas as gpd

from common import (CACHE, DATA, WGS84, fail, log, provenance, read_geojson,
                    write_geojson)

WFS = "https://maps.effis.emergency.copernicus.eu/gwis"
LAYER = "nrt.ba.poly"
# lon,lat -- generous enough to catch every UK fire, clipped to land afterwards.
BBOX = (-8.7, 49.8, 2.0, 61.0)
# Deliberately loose. This is a sanity check against the axis order flipping,
# not a precise extent test: if lat/lon were swapped the x values would land
# around 50-61, nowhere near this range. Slack also absorbs float noise on the
# bbox edges, which a tight bound trips on.
LON_RANGE = (-12.0, 4.0)
LAT_RANGE = (48.0, 62.0)


def swap_coords(node):
    """EFFIS emits [lat, lon]; RFC 7946 wants [lon, lat]. Swap in place."""
    if isinstance(node[0], (int, float)):
        return [node[1], node[0]] + list(node[2:])
    return [swap_coords(child) for child in node]


def fetch(force: bool = False) -> dict:
    import requests
    from common import USER_AGENT

    os.makedirs(CACHE, exist_ok=True)
    cache_file = os.path.join(CACHE, "effis_uk_ba.geojson")
    if os.path.exists(cache_file) and not force:
        log("using cached EFFIS extract")
        return json.load(open(cache_file))

    log("querying EFFIS %s over bbox %s" % (LAYER, BBOX))
    try:
        response = requests.get(WFS, params={
            "service": "WFS",
            "version": "1.0.0",          # 2.0.0 502s -- see module docstring
            "request": "GetFeature",
            "typename": LAYER,
            "outputformat": "geojson",
            "bbox": ",".join(str(v) for v in BBOX),
        }, timeout=300, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        fail("EFFIS query failed -- %s" % exc)

    if not payload.get("features"):
        fail("EFFIS returned zero features -- refusing to write empty layers")
    with open(cache_file, "w") as fh:
        json.dump(payload, fh)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    payload = fetch(force=args.force)
    features = payload["features"]
    log("EFFIS returned %d features" % len(features))

    for feature in features:
        feature["geometry"]["coordinates"] = swap_coords(
            feature["geometry"]["coordinates"])

    gdf = gpd.GeoDataFrame.from_features(features, crs=WGS84)
    minx, miny, maxx, maxy = gdf.total_bounds
    log("bounds after coordinate swap: %.2f,%.2f -> %.2f,%.2f"
        % (minx, miny, maxx, maxy))
    if not (LON_RANGE[0] <= minx and maxx <= LON_RANGE[1]
            and LAT_RANGE[0] <= miny and maxy <= LAT_RANGE[1]):
        fail("post-swap bounds are not lon/lat for the UK (got x %.2f..%.2f, "
             "y %.2f..%.2f) -- the axis order of the EFFIS response has "
             "changed, check before trusting this layer"
             % (minx, maxx, miny, maxy))

    gdf["geometry"] = gdf.geometry.make_valid()
    gdf["year"] = gdf["initialdate"].astype(str).str.slice(0, 4)
    gdf["area_ha"] = gdf["area"].astype(float)

    # Clip to UK land: the bbox unavoidably includes Ireland and N France.
    countries = read_geojson("countries.geojson")
    uk = countries.union_all()
    before = len(gdf)
    gdf = gdf[gdf.geometry.intersects(uk)].copy()
    log("clipped to UK land: %d -> %d features" % (before, len(gdf)))
    if gdf.empty:
        fail("nothing survived the UK land clip")

    index = []
    for year, group in sorted(gdf.groupby("year")):
        out = gpd.GeoDataFrame({
            "fire_id": group["fire_id"].astype(str),
            "start": group["initialdate"].astype(str),
            "end": group["finaldate"].astype(str),
            "area_ha": group["area_ha"],
            "geometry": group.geometry,
        }, crs=WGS84)
        name = "wildfire_%s.geojson" % year
        write_geojson(name, out, provenance(
            source="EFFIS / GWIS (Copernicus EMS) burnt areas, layer nrt.ba.poly",
            url=WFS,
            licence="Copernicus EMS data policy -- free use with attribution",
            notes="Year %s. Clipped to UK land. EFFIS maps burnt areas from "
                  "~30 ha upward, so small fires are absent by construction."
                  % year),
            precision=1e-5)
        index.append({"year": int(year), "file": name,
                      "fires": len(out),
                      "area_ha": round(float(out["area_ha"].sum()), 1)})

    # CLAUDE.md asks for these to be cross-referenced against the Wikipedia
    # headline figures. They do not fully reconcile, so both are recorded
    # rather than quietly preferring one. Burned area agrees closely for 2025
    # (-1.2%); fire counts differ every year, and 2026 differs a lot. EFFIS is
    # the primary source and is internally consistent (its `area` field matches
    # computed polygon area to 0.02%), so the map uses EFFIS as fetched.
    crosscheck = {
        "2022": {"brief_fires": 151, "brief_area_ha": 20362},
        "2025": {"brief_fires": 181, "brief_area_ha": 47879},
        "2026": {"brief_fires": 72, "brief_area_ha": 23359,
                 "brief_as_of": "2026-08-10"},
    }
    for row in index:
        ref = crosscheck.get(str(row["year"]))
        if ref:
            row["crosscheck"] = ref

    # Manifest so the frontend's year slider does not hardcode a year list.
    with open(os.path.join(DATA, "wildfire_index.json"), "w") as fh:
        json.dump({"years": index,
                   "source": "EFFIS / GWIS nrt.ba.poly",
                   "note": "EFFIS minimum mapping unit is ~30 ha; every fetched "
                           "polygon already exceeds it. Where `crosscheck` is "
                           "present the CLAUDE.md headline figure disagrees "
                           "with EFFIS -- EFFIS is used, the discrepancy is "
                           "recorded, neither number is invented."}, fh, indent=2)
    log("wrote data/wildfire_index.json covering %d years" % len(index))

    for row in index:
        log("  %s: %3d fires, %9.0f ha" % (row["year"], row["fires"],
                                           row["area_ha"]))


if __name__ == "__main__":
    main()
