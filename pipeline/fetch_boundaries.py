#!/usr/bin/env python3
"""UK country boundaries -> data/countries.geojson

Provenance
----------
Source   : ONS Open Geography Portal, Countries (December 2025) Boundaries UK
           BGC (generalised, clipped to the coastline).
URL      : https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services/Countries_December_2025_Boundaries_UK_BGC/FeatureServer/0
Licence  : Open Government Licence v3.0 (contains OS data (c) Crown copyright)
CRS      : source EPSG:27700, requested back as EPSG:4326

Not in the CLAUDE.md script list, but two later steps need a real land boundary:

* EFFIS burnt areas are queried by bounding box, and a UK bbox unavoidably
  scoops up Ireland and northern France. They have to be clipped to land.
* The fire station dataset is England-only, so the gap layer must be restricted
  to England -- otherwise every Scottish and Welsh moor reads as an
  uncovered "gap" purely because we hold no stations for it.
"""

from __future__ import annotations

import argparse
import json
import os

import geopandas as gpd

from common import CACHE, WGS84, fail, log, provenance, write_geojson

SIMPLIFY_DEGREES = 0.001   # ~111 m

SERVICE = ("https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/"
           "services/Countries_December_2025_Boundaries_UK_BGC/FeatureServer/0")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    import requests
    from common import USER_AGENT

    os.makedirs(CACHE, exist_ok=True)
    cache_file = os.path.join(CACHE, "countries_uk.geojson")

    if os.path.exists(cache_file) and not args.force:
        log("using cached countries")
        payload = json.load(open(cache_file))
    else:
        log("fetching UK country boundaries")
        try:
            response = requests.get(
                SERVICE + "/query",
                params={"where": "1=1", "outFields": "CTRY25CD,CTRY25NM",
                        "outSR": 4326, "geometryPrecision": 5, "f": "geojson"},
                timeout=300, headers={"User-Agent": USER_AGENT})
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            fail("country boundary fetch failed -- %s" % exc)
        if "error" in payload:
            fail("ArcGIS error: %s" % payload["error"])
        with open(cache_file, "w") as fh:
            json.dump(payload, fh)

    features = payload.get("features") or []
    if not features:
        fail("country boundary service returned no features")

    gdf = gpd.GeoDataFrame.from_features(features, crs=WGS84)
    gdf["geometry"] = gdf.geometry.make_valid()

    # BGC ships at 6.6 MB for four outlines. At 111 m the total area moves by
    # 0.01% -- irrelevant next to burnt areas that are 30 ha (~550 m) minimum.
    before = gdf.to_crs("EPSG:27700").area.sum() / 1e6
    gdf["geometry"] = gdf.geometry.simplify(SIMPLIFY_DEGREES,
                                            preserve_topology=True)
    after = gdf.to_crs("EPSG:27700").area.sum() / 1e6
    log("area %.0f km2 -> %.0f km2 (%+.3f%%)"
        % (before, after, 100 * (after - before) / before))

    names = sorted(gdf["CTRY25NM"].tolist())
    log("countries: %s" % ", ".join(names))
    if "England" not in names:
        fail("England missing from the boundary set -- schema changed?")

    out = gpd.GeoDataFrame({
        "code": gdf["CTRY25CD"].astype(str),
        "name": gdf["CTRY25NM"].astype(str),
        "geometry": gdf.geometry,
    }, crs=WGS84)

    write_geojson("countries.geojson", out, provenance(
        source="ONS Open Geography Portal, Countries (December 2025) UK BGC",
        url=SERVICE,
        licence="Open Government Licence v3.0; contains OS data (c) Crown copyright",
        notes="Generalised and coastline-clipped. Used to clip EFFIS burnt "
              "areas to UK land and to restrict the gap analysis to England."),
        precision=1e-4)


if __name__ == "__main__":
    main()
