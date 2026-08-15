#!/usr/bin/env python3
"""Recent active-fire detections -> data/firms_hotspots.geojson

Provenance
----------
Source   : NASA FIRMS, VIIRS 375 m active fire product (C2), 7-day Europe CSV.
           All three platforms are pulled and merged: NOAA-20 (J1), NOAA-21
           (J2) and Suomi-NPP, since each passes at a different time and one
           alone misses fires.
URL      : https://firms.modaps.eosdis.nasa.gov/data/active_fire/
Licence  : NASA FIRMS open data, attribution requested. No API key needed for
           these regional CSV feeds.
CRS      : EPSG:4326

**These are thermal anomalies, not confirmed wildfires.** VIIRS flags any hot
pixel, which over the UK includes steelworks, flares, landfill and bonfires. The
layer is context for "what is burning right now", explicitly not a risk input --
nothing here feeds the gap layer, which uses EFFIS burnt-area polygons instead.

This layer is also perishable by design: a 7-day window means re-running gives
different output. `as_of` in the provenance records when it was pulled.
"""

from __future__ import annotations

import argparse
import datetime
import io
import os

import geopandas as gpd
import pandas as pd

from common import WGS84, download, fail, log, provenance, read_geojson, write_geojson

BASE = "https://firms.modaps.eosdis.nasa.gov/data/active_fire"
FEEDS = {
    "NOAA-20": BASE + "/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Europe_7d.csv",
    "NOAA-21": BASE + "/noaa-21-viirs-c2/csv/J2_VIIRS_C2_Europe_7d.csv",
    "Suomi-NPP": BASE + "/suomi-npp-viirs-c2/csv/SUOMI_VIIRS_C2_Europe_7d.csv",
}
# VIIRS confidence is categorical. The docs say l/n/h but these CSV feeds spell
# it out as low/nominal/high, so match both -- coding only for the letters
# silently filtered nothing.
DROP_CONFIDENCE = {"l", "low"}

# A ~1 km cell hit again and again for days is a fixed heat source (works,
# flare, landfill) far more often than a wildfire, which moves and burns out.
# Detections are tagged with how persistent their location is so the map can
# tell the two apart instead of presenting both as "fire".
PERSISTENCE_DP = 2        # ~1.1 km at UK latitudes
PERSISTENT_HITS = 10


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true",
                        help="refetch instead of using the cached CSVs")
    parser.add_argument("--keep-low", action="store_true",
                        help="keep low-confidence detections too")
    args = parser.parse_args()

    frames = []
    for platform, url in FEEDS.items():
        path = download(url, "firms_%s_7d.csv" % platform.lower(),
                        force=args.force)
        with open(path) as fh:
            df = pd.read_csv(io.StringIO(fh.read()))
        df["platform"] = platform
        log("%s: %d detections across Europe" % (platform, len(df)))
        frames.append(df)

    df = pd.concat(frames, ignore_index=True)
    if df.empty:
        fail("no FIRMS detections returned at all")

    before = len(df)
    if not args.keep_low:
        df = df[~df["confidence"].astype(str).str.lower().isin(DROP_CONFIDENCE)]
        log("dropped %d low-confidence detections (%d remain)"
            % (before - len(df), len(df)))

    gdf = gpd.GeoDataFrame(
        df, geometry=gpd.points_from_xy(df["longitude"], df["latitude"]),
        crs=WGS84)

    # Europe-wide feed -> keep only what lands on UK land.
    countries = read_geojson("countries.geojson")
    uk = countries.union_all()
    gdf = gdf[gdf.within(uk)].copy()
    log("within UK land: %d detections" % len(gdf))
    if gdf.empty:
        fail("no UK detections in the current 7-day window -- not writing an "
             "empty layer over a previous good one")

    gdf["when"] = (gdf["acq_date"].astype(str) + " "
                   + gdf["acq_time"].astype(int).astype(str).str.zfill(4))

    cell = (gdf.geometry.x.round(PERSISTENCE_DP).astype(str) + ","
            + gdf.geometry.y.round(PERSISTENCE_DP).astype(str))
    gdf["persistence"] = cell.map(cell.value_counts()).astype(int)
    persistent = int((gdf["persistence"] >= PERSISTENT_HITS).sum())
    log("%d of %d detections sit in ~1km cells hit >=%d times in the window "
        "-- likely fixed heat sources rather than wildfire"
        % (persistent, len(gdf), PERSISTENT_HITS))

    out = gpd.GeoDataFrame({
        "when": gdf["when"],
        "platform": gdf["platform"],
        "confidence": gdf["confidence"].astype(str),
        "frp_mw": gdf["frp"].astype(float).round(1),
        "daynight": gdf["daynight"].astype(str),
        "persistence": gdf["persistence"],
        "geometry": gdf.geometry,
    }, crs=WGS84)

    log("window %s -> %s | total radiative power %.0f MW"
        % (gdf["acq_date"].min(), gdf["acq_date"].max(), out["frp_mw"].sum()))

    prov = provenance(
        source="NASA FIRMS VIIRS 375m C2 active fire, 7-day Europe feed "
               "(NOAA-20 + NOAA-21 + Suomi-NPP)",
        url=BASE,
        licence="NASA FIRMS open data, attribution requested",
        notes="Thermal anomalies, NOT confirmed wildfires -- includes "
              "industrial heat sources. Context layer only; does not feed the "
              "gap layer. Rolling 7-day window, so this output is perishable.")
    prov["as_of"] = datetime.datetime.now().isoformat(timespec="seconds")
    prov["window_start"] = str(gdf["acq_date"].min())
    prov["window_end"] = str(gdf["acq_date"].max())

    write_geojson("firms_hotspots.geojson", out, prov, precision=1e-5)


if __name__ == "__main__":
    main()
