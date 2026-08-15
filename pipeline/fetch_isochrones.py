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


# ORS "Unable to build an isochrone map" -- the location does not snap to the
# routable network. Caused by a bad coordinate (see the Woodstock repair in
# fetch_stations.py) or a genuinely unreachable site.
UNROUTABLE_CODE = 3099

SKIPPED: list = []


def post_isochrones(session, key: str, locations: list, label: str):
    """One ORS call. Returns the payload, or None if ORS says unroutable."""
    body = {"locations": locations, "range": sorted(BANDS),
            "range_type": "time", "attributes": ["area"],
            "location_type": "start"}
    delay = SECONDS_BETWEEN

    for attempt in range(1, MAX_RETRIES + 1):
        response = session.post(ENDPOINT, json=body, timeout=180, headers={
            "Authorization": key,
            "Content-Type": "application/json",
            "Accept": "application/geo+json"})

        if response.status_code == 200:
            payload = response.json()
            if not payload.get("features"):
                fail("%s returned no features: %s" % (label, str(payload)[:400]))
            return payload

        if response.status_code in (429, 503):
            # Quota or rate limit. Back off rather than hammering.
            log("  %s got %d, backing off %.0fs (attempt %d/%d)"
                % (label, response.status_code, delay, attempt, MAX_RETRIES))
            time.sleep(delay)
            delay *= 2
            continue

        if response.status_code in (401, 403):
            fail("ORS rejected the key (HTTP %d). Check ORS_API_KEY in .env -- "
                 "%s" % (response.status_code, response.text[:200]))

        try:
            code = response.json().get("error", {}).get("code")
        except ValueError:
            code = None
        if code == UNROUTABLE_CODE:
            return None

        fail("%s failed with HTTP %d: %s"
             % (label, response.status_code, response.text[:300]))

    fail("%s still rate-limited after %d attempts. Re-run later; completed "
         "batches are cached and will be skipped." % (label, MAX_RETRIES))


def fetch_batch(session, key: str, batch: list, index: int,
                names: list) -> dict:
    """Fetch one batch, isolating any single unroutable station.

    A batch is 5 stations, so one bad coordinate would otherwise cost all five
    -- and killing a 278-batch run over one station is worse still. On a 3099
    the batch is retried location by location, the good ones are kept, and the
    bad ones are recorded in SKIPPED and reported at the end. Nothing is
    invented to stand in for a skipped station.
    """
    cache_file = os.path.join(CACHE, "iso_%04d.json" % index)
    if os.path.exists(cache_file):
        with open(cache_file) as fh:
            return json.load(fh)

    payload = post_isochrones(session, key, batch, "batch %d" % index)

    if payload is None:
        log("  batch %d unroutable as a group -- retrying station by station"
            % index)
        merged = {"type": "FeatureCollection", "features": []}
        for offset, location in enumerate(batch):
            name = names[offset] if offset < len(names) else "?"
            time.sleep(SECONDS_BETWEEN)
            single = post_isochrones(session, key, [location],
                                     "station %r" % name)
            if single is None:
                log("  SKIPPING %s at %s -- ORS cannot route from there"
                    % (name, location))
                SKIPPED.append({"station": name, "location": location})
                continue
            merged["features"].extend(single["features"])
        payload = merged

    with open(cache_file, "w") as fh:
        json.dump(payload, fh)
    return payload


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
    names = stations["station"].astype(str).tolist()
    if args.limit:
        coords = coords[:args.limit]
        names = names[:args.limit]
        log("smoke test: first %d stations only" % len(coords))

    groups = batches(coords, LOCATIONS_PER_REQUEST)
    name_groups = batches(names, LOCATIONS_PER_REQUEST)
    log("%d stations -> %d requests (~%.0f min at %.1fs apart)"
        % (len(coords), len(groups),
           len(groups) * SECONDS_BETWEEN / 60, SECONDS_BETWEEN))

    os.makedirs(CACHE, exist_ok=True)
    import requests
    session = requests.Session()

    payloads = []
    for index, batch in enumerate(groups):
        cached = os.path.exists(os.path.join(CACHE, "iso_%04d.json" % index))
        payloads.append(fetch_batch(session, key, batch, index,
                                    name_groups[index]))
        if not cached:
            log("batch %d/%d done" % (index + 1, len(groups)))
            time.sleep(SECONDS_BETWEEN)

    done = len(glob.glob(os.path.join(CACHE, "iso_*.json")))
    if done < len(groups):
        fail("only %d/%d batches cached -- refusing to write partial coverage"
             % (done, len(groups)))

    if args.limit:
        # A --limit run proves the key and the response shape, nothing more.
        # Writing layers here would leave plausible-looking coverage built from
        # a handful of stations sitting in /data.
        total = sum(len(p["features"]) for p in payloads)
        log("smoke test OK: %d isochrone features from %d station(s) across "
            "%d bands. No layers written -- re-run without --limit for the "
            "real thing." % (total, len(coords), len(BANDS)))
        return

    # Merge: one dissolved coverage polygon per time band.
    by_band: dict = {seconds: [] for seconds in BANDS}
    for payload in payloads:
        for feature in payload["features"]:
            seconds = int(feature["properties"]["value"])
            if seconds in by_band:
                by_band[seconds].append(shapely.geometry.shape(feature["geometry"]))

    if SKIPPED:
        log("%d station(s) could not be routed and are absent from coverage:"
            % len(SKIPPED))
        for entry in SKIPPED:
            log("  %s at %s" % (entry["station"], entry["location"]))
        log("Their surroundings will therefore read as uncovered in the gap "
            "layer. Check their coordinates before trusting those cells.")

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
