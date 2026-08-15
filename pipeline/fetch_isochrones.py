#!/usr/bin/env python3
"""Drive-time isochrones per fire station -> data/isochrones_{5,10,15}min.geojson

Provenance
----------
Source   : Openrouteservice Isochrones API, profile driving-car, range_type time.
URL      : https://api.openrouteservice.org/v2/isochrones/driving-car
Licence  : ORS free tier; underlying road network (c) OpenStreetMap contributors, ODbL.
Input    : data/stations.geojson (1,386 England fire stations)
CRS      : EPSG:4326

Budget
------
The ORS free tier allows 500 isochrone requests/day at 20/minute, and each
request accepts up to 5 locations and several ranges at once. So all three time
bands for 1,386 stations cost ceil(1386/5) = 278 requests, about 15 minutes of
wall clock, comfortably inside one day's quota. This is exactly why CLAUDE.md
says precompute rather than calling live.

Resumability
------------
Every batch response is cached under pipeline/_cache/iso_*.json before anything
is merged. Re-running skips completed batches, so an interrupted or
rate-limited run picks up where it stopped instead of burning quota again. A
partial run never writes the output layers -- it exits telling you how many
batches remain, so a failed fetch cannot half-overwrite good data.

Output shape
------------
Per-station isochrones are dissolved into one coverage polygon per band. Both
consumers want the union: the map draws "where can a station reach in N
minutes", and the gap layer subtracts covered ground. 1,386 overlapping
polygons per band would render slowly and read as mush. The raw per-station
responses stay in _cache if they are ever needed.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import time

import geopandas as gpd
import shapely

from common import CACHE, WGS84, fail, load_env, log, provenance, read_geojson, write_geojson

ENDPOINT = "https://api.openrouteservice.org/v2/isochrones/driving-car"
BANDS = {300: "5min", 600: "10min", 900: "15min"}
LOCATIONS_PER_REQUEST = 5     # ORS free-tier maximum for isochrones
SECONDS_BETWEEN = 3.2         # 20 requests/minute, with headroom
MAX_RETRIES = 5


def batches(coords: list, size: int) -> list:
    return [coords[i:i + size] for i in range(0, len(coords), size)]


def fetch_batch(session, key: str, batch: list, index: int) -> dict:
    cache_file = os.path.join(CACHE, "iso_%04d.json" % index)
    if os.path.exists(cache_file):
        with open(cache_file) as fh:
            return json.load(fh)

    body = {"locations": batch, "range": sorted(BANDS), "range_type": "time",
            "attributes": ["area"], "location_type": "start"}
    delay = SECONDS_BETWEEN

    for attempt in range(1, MAX_RETRIES + 1):
        response = session.post(ENDPOINT, json=body, timeout=180, headers={
            "Authorization": key,
            "Content-Type": "application/json",
            "Accept": "application/geo+json"})

        if response.status_code == 200:
            payload = response.json()
            if not payload.get("features"):
                fail("batch %d returned no features: %s"
                     % (index, str(payload)[:400]))
            with open(cache_file, "w") as fh:
                json.dump(payload, fh)
            return payload

        if response.status_code in (429, 503):
            # Quota or rate limit. Back off rather than hammering.
            log("  batch %d got %d, backing off %.0fs (attempt %d/%d)"
                % (index, response.status_code, delay, attempt, MAX_RETRIES))
            time.sleep(delay)
            delay *= 2
            continue

        if response.status_code in (401, 403):
            fail("ORS rejected the key (HTTP %d). Check ORS_API_KEY in .env -- "
                 "%s" % (response.status_code, response.text[:200]))

        fail("batch %d failed with HTTP %d: %s"
             % (index, response.status_code, response.text[:300]))

    fail("batch %d still rate-limited after %d attempts. Re-run later; "
         "completed batches are cached and will be skipped."
         % (index, MAX_RETRIES))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int,
                        help="only process the first N stations (smoke test)")
    args = parser.parse_args()

    env = load_env()
    key = env.get("ORS_API_KEY")
    if not key:
        fail("ORS_API_KEY is not set. Copy .env.example to .env and add a free "
             "key from https://openrouteservice.org/dev/#/signup")

    stations = read_geojson("stations.geojson")
    coords = [[round(p.x, 6), round(p.y, 6)] for p in stations.geometry]
    if args.limit:
        coords = coords[:args.limit]
        log("smoke test: first %d stations only" % len(coords))

    groups = batches(coords, LOCATIONS_PER_REQUEST)
    log("%d stations -> %d requests (~%.0f min at %.1fs apart)"
        % (len(coords), len(groups),
           len(groups) * SECONDS_BETWEEN / 60, SECONDS_BETWEEN))

    os.makedirs(CACHE, exist_ok=True)
    import requests
    session = requests.Session()

    payloads = []
    for index, batch in enumerate(groups):
        cached = os.path.exists(os.path.join(CACHE, "iso_%04d.json" % index))
        payloads.append(fetch_batch(session, key, batch, index))
        if not cached:
            log("batch %d/%d done" % (index + 1, len(groups)))
            time.sleep(SECONDS_BETWEEN)

    done = len(glob.glob(os.path.join(CACHE, "iso_*.json")))
    if done < len(groups):
        fail("only %d/%d batches cached -- refusing to write partial coverage"
             % (done, len(groups)))

    # Merge: one dissolved coverage polygon per time band.
    by_band: dict = {seconds: [] for seconds in BANDS}
    for payload in payloads:
        for feature in payload["features"]:
            seconds = int(feature["properties"]["value"])
            if seconds in by_band:
                by_band[seconds].append(shapely.geometry.shape(feature["geometry"]))

    for seconds, label in sorted(BANDS.items()):
        shapes = by_band[seconds]
        if not shapes:
            fail("no isochrones came back for the %s band" % label)
        log("%s band: dissolving %d station polygons" % (label, len(shapes)))
        merged = shapely.union_all([shapely.make_valid(s) for s in shapes])
        gdf = gpd.GeoDataFrame(
            {"band": [label], "seconds": [seconds], "geometry": [merged]},
            crs=WGS84)
        km2 = gdf.to_crs("EPSG:27700").area.sum() / 1e6
        log("  %s coverage: %.0f km2" % (label, km2))
        write_geojson("isochrones_%s.geojson" % label, gdf, provenance(
            source="Openrouteservice Isochrones API (driving-car, time)",
            url=ENDPOINT,
            licence="ORS free tier; road network (c) OpenStreetMap "
                    "contributors, ODbL",
            notes="Union of %d England fire station isochrones at %d seconds "
                  "drive time. Dissolved: this is coverage, not per-station "
                  "polygons." % (len(shapes), seconds)),
            precision=1e-4)


if __name__ == "__main__":
    main()
