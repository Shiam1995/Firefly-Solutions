#!/usr/bin/env python3
"""Built-up areas (the urban mask) -> data/builtup_areas.geojson

Provenance
----------
Source   : ONS Open Geography Portal, Built Up Areas (December 2022) boundaries
           for Great Britain, service BUA_2022_GB.
URL      : https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/BUA_2022_GB/FeatureServer/0
Licence  : Open Government Licence v3.0 (contains OS data (c) Crown copyright)
CRS      : source EPSG:27700, requested back as EPSG:4326
Count    : 8,545 polygons, fetched 1,000 at a time.

Why simplified: cities are not wildfire fuel, so this layer is only ever used as
a coarse "does this pixel count" mask and as a light grey rendering underlay.
Full-detail boundaries run to tens of MB, which GitHub Pages should not have to
serve, so geometry is simplified to ~111 m and snapped to a ~11 m coordinate
grid. That costs 0.9% of total built-up area and takes the layer from 15.8 MB
to ~9 MB -- and it is still far finer than a 5-15 minute drive-time analysis.
"""

from __future__ import annotations

import argparse
import json
import os

import geopandas as gpd
import pandas as pd

from common import CACHE, WGS84, fail, log, provenance, write_geojson

SERVICE = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/"
           "services/BUA_2022_GB/FeatureServer/0")
PAGE_SIZE = 1000
SIMPLIFY_DEGREES = 0.001   # ~111 m at UK latitudes
PRECISION = 1e-4           # ~11 m coordinate grid


def fetch_pages(force: bool = False) -> list:
    import requests
    from common import USER_AGENT

    os.makedirs(CACHE, exist_ok=True)
    features: list = []
    offset = 0

    while True:
        cache_file = os.path.join(CACHE, "bua_%05d.geojson" % offset)
        if os.path.exists(cache_file) and not force:
            with open(cache_file) as fh:
                page = json.load(fh)
            log("cached page at offset %d" % offset)
        else:
            log("fetching BUA offset %d" % offset)
            try:
                response = requests.get(
                    SERVICE + "/query",
                    params={
                        "where": "1=1",
                        "outFields": "BUA22CD,BUA22NM",
                        "outSR": 4326,
                        "geometryPrecision": 5,
                        "resultOffset": offset,
                        "resultRecordCount": PAGE_SIZE,
                        "f": "geojson",
                    },
                    timeout=180,
                    headers={"User-Agent": USER_AGENT})
                response.raise_for_status()
                page = response.json()
            except Exception as exc:
                fail("BUA query failed at offset %d -- %s" % (offset, exc))

            if "error" in page:
                fail("ArcGIS returned an error: %s" % page["error"])
            # Only cache complete, non-error pages.
            with open(cache_file, "w") as fh:
                json.dump(page, fh)

        batch = page.get("features") or []
        features.extend(batch)
        log("  +%d (total %d)" % (len(batch), len(features)))
        if len(batch) < PAGE_SIZE:
            break
        offset += PAGE_SIZE

    return features


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true",
                        help="ignore cached pages and refetch")
    args = parser.parse_args()

    features = fetch_pages(force=args.force)
    if not features:
        fail("BUA service returned no features")

    gdf = gpd.GeoDataFrame.from_features(features, crs=WGS84)
    log("loaded %d built-up areas" % len(gdf))

    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()].copy()
    gdf["geometry"] = gdf.geometry.make_valid()

    before = gdf.geometry.to_crs("EPSG:27700").area.sum() / 1e6
    gdf["geometry"] = gdf.geometry.simplify(SIMPLIFY_DEGREES,
                                            preserve_topology=True)
    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()].copy()
    after = gdf.geometry.to_crs("EPSG:27700").area.sum() / 1e6
    log("area %.0f km2 -> %.0f km2 after simplify (%.2f%% change)"
        % (before, after, 100 * (after - before) / before))

    out = gpd.GeoDataFrame({
        "code": gdf.get("BUA22CD", pd.Series([""] * len(gdf))).astype(str),
        "name": gdf.get("BUA22NM", pd.Series([""] * len(gdf))).astype(str),
        "geometry": gdf.geometry,
    }, crs=WGS84)

    write_geojson("builtup_areas.geojson", out, provenance(
        source="ONS Open Geography Portal, Built Up Areas (December 2022), GB",
        url=SERVICE,
        licence="Open Government Licence v3.0; contains OS data (c) Crown copyright",
        notes="Simplified to ~%dm and snapped to a ~11m grid for web delivery; "
              "used as a coarse urban mask, not as an authoritative boundary. "
              "Great Britain coverage." % int(SIMPLIFY_DEGREES * 111000)),
        precision=PRECISION)


if __name__ == "__main__":
    main()
