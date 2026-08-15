#!/usr/bin/env python3
"""Fire and rescue response times per authority -> data/response_times.json

Provenance
----------
Source   : GOV.UK FIRE1001, "Response times to fires attended by fire and
           rescue services", Home Office / MHCLG fire statistics data tables.
URL      : https://www.gov.uk/government/statistical-data-sets/fire-statistics-data-tables
Licence  : Open Government Licence v3.0

Why Secondary Fires matter here: UK fire statistics record grassland, moorland
and heath fires as *secondary* fires, so that category -- not Primary -- is the
one that corresponds to wildfire. Both are kept; the frontend should weight on
secondary.

Times in the sheet are Excel day fractions (0.005632 == 8.11 minutes) and are
converted to minutes on read. The response time breaks down into call handling
+ crew turnout + drive time, which is worth keeping separate: only drive time
is what an isochrone models, so the isochrone bands understate real arrival
time by the call-handling and turnout components.

Output is JSON keyed by authority name, matching the `frs` field on
data/stations.geojson. Any authority that fails to join is reported rather than
silently dropped.
"""

from __future__ import annotations

import argparse
import json
import os

import pandas as pd

from common import DATA, download, fail, log, provenance, read_geojson

XLSX_URL = ("https://assets.publishing.service.gov.uk/media/"
            "6a5093eac3d64d94cacab72b/FIRE1001.xlsx")
PAGE_URL = ("https://www.gov.uk/government/statistical-data-sets/"
            "fire-statistics-data-tables")
SHEET = "Data - annual"
WANTED_TYPES = ("Primary", "Secondary Fires")
MINUTES_PER_DAY = 24 * 60


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    path = download(XLSX_URL, "FIRE1001.xlsx", force=args.force)
    df = pd.read_excel(path, sheet_name=SHEET)
    log("loaded %d rows from %r" % (len(df), SHEET))

    latest = sorted(df["FINANCIAL_YEAR"].dropna().unique())[-1]
    log("latest financial year: %s" % latest)

    df = df[(df["FINANCIAL_YEAR"] == latest)
            & (df["FIRE_TYPE"].isin(WANTED_TYPES))].copy()
    if df.empty:
        fail("no rows for %s and %s -- the sheet layout changed"
             % (latest, WANTED_TYPES))

    for column in ("TOTAL_RESPONSE_TIME", "CALL_HANDLING_TIME",
                   "CREW_TURNOUT_TIME", "DRIVE_TIME"):
        df[column] = pd.to_numeric(df[column], errors="coerce") * MINUTES_PER_DAY

    records: dict = {}
    for (area, fire_type), group in df.groupby(["LOCATION_CATEGORY", "FIRE_TYPE"]):
        row = group.iloc[0]
        records.setdefault(str(area), {})[str(fire_type)] = {
            "incidents": int(pd.to_numeric(row["INCIDENTS_INCLUDED"],
                                           errors="coerce") or 0),
            "total_min": round(float(row["TOTAL_RESPONSE_TIME"]), 2),
            "call_handling_min": round(float(row["CALL_HANDLING_TIME"]), 2),
            "turnout_min": round(float(row["CREW_TURNOUT_TIME"]), 2),
            "drive_min": round(float(row["DRIVE_TIME"]), 2),
        }
    log("built records for %d areas" % len(records))

    # Join check against the authorities actually present on the map.
    stations = read_geojson("stations.geojson")
    ours = sorted(set(stations["frs"].astype(str)))
    matched = [name for name in ours if name in records]
    missing = [name for name in ours if name not in records]
    log("joined %d of %d station authorities" % (len(matched), len(ours)))
    if missing:
        log("NOT matched (left without response-time data, not guessed):")
        for name in missing:
            log("  %s" % name)

    england = records.get("England", {})
    if england:
        for fire_type in WANTED_TYPES:
            if fire_type in england:
                stat = england[fire_type]
                log("England %s: total %.2f min = call %.2f + turnout %.2f "
                    "+ drive %.2f" % (fire_type, stat["total_min"],
                                      stat["call_handling_min"],
                                      stat["turnout_min"], stat["drive_min"]))

    payload = {
        "provenance": provenance(
            source="GOV.UK FIRE1001 response times to fires attended by fire "
                   "and rescue services",
            url=PAGE_URL,
            licence="Open Government Licence v3.0",
            notes="Financial year %s. Times in minutes, converted from Excel "
                  "day fractions. Secondary Fires is the wildfire-relevant "
                  "category (grassland, moorland, heath). Only drive_min is "
                  "what an isochrone models -- call handling and turnout are "
                  "additional, so isochrone bands understate arrival time."
                  % latest),
        "financial_year": str(latest),
        "matched_authorities": matched,
        "unmatched_authorities": missing,
        "areas": records,
    }

    out_path = os.path.join(DATA, "response_times.json")
    tmp = out_path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh, indent=2, sort_keys=True)
    os.replace(tmp, out_path)
    log("wrote data/response_times.json (%.0f KB)"
        % (os.path.getsize(out_path) / 1024))


if __name__ == "__main__":
    main()
