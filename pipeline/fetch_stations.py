#!/usr/bin/env python3
"""Fire stations in England -> data/stations.geojson

Provenance
----------
Source   : Owen Boswarva's cleaned republish of the MHCLG "Fire stations
           dataset", FRS_STATIONS_ENG_202509v2.zip. Positions as at end of
           September 2025, published January 2026, several source errors fixed.
Original : MHCLG, via GOV.UK fire statistics.
URL      : https://www.owenboswarva.com/blog/note-fire1.htm
Licence  : Open Government Licence v3.0
CRS out  : EPSG:4326 (reprojected from whatever the source ships)

Re-runnable: the zip is cached under pipeline/_cache and reused unless --force.
"""

from __future__ import annotations

import argparse
import io
import os
import zipfile

import geopandas as gpd

from common import OSGB, WGS84, download, fail, log, provenance, write_geojson

ZIP_URL = "https://www.owenboswarva.com/opendata/FRS_STATIONS_ENG_202509v2.zip"
PAGE_URL = "https://www.owenboswarva.com/blog/note-fire1.htm"

# Column names vary between the CSV and GeoJSON members; these are tried in
# order so a rename upstream degrades to "unnamed station" rather than a crash.
NAME_FIELDS = ("STNNM", "station_name", "STATION_NAME", "Station_Name", "name",
               "NAME", "StationName", "FRS_STATION_NAME")
FRS_FIELDS = ("FRSNM", "frs_name", "FRS_NAME", "FRS", "frs", "Authority",
              "AUTHORITY", "FRS_AUTHORITY_NAME")
# Crewing model drives turnout time, so keep it for later weighting.
TYPE_FIELDS = ("STNTYPE", "station_type", "STATION_TYPE", "type", "TYPE")


def _pick(columns, candidates):
    lower = {c.lower(): c for c in columns}
    for candidate in candidates:
        if candidate in columns:
            return candidate
        if candidate.lower() in lower:
            return lower[candidate.lower()]
    return None


def load_from_zip(path: str) -> gpd.GeoDataFrame:
    with zipfile.ZipFile(path) as zf:
        names = zf.namelist()
        log("zip contains: %s" % ", ".join(names))

        member = next((n for n in names if n.lower().endswith((".geojson", ".json"))), None)
        if member:
            log("reading %s" % member)
            return gpd.read_file(io.BytesIO(zf.read(member)))

        member = next((n for n in names if n.lower().endswith(".csv")), None)
        if not member:
            fail("no .geojson or .csv inside %s" % os.path.basename(path))

        log("no GeoJSON member; building points from %s" % member)
        import pandas as pd
        df = pd.read_csv(io.BytesIO(zf.read(member)))
        lon = _pick(df.columns, ("longitude", "long", "lon", "x", "easting"))
        lat = _pick(df.columns, ("latitude", "lat", "y", "northing"))
        if not lon or not lat:
            fail("CSV has no recognisable coordinate columns: %s"
                 % list(df.columns))
        # Eastings/northings are metres in OSGB, degrees are WGS84.
        source_crs = "EPSG:27700" if lon.lower() in ("x", "easting") else WGS84
        return gpd.GeoDataFrame(
            df, geometry=gpd.points_from_xy(df[lon], df[lat]), crs=source_crs)


def repair_offland(out, source):
    """Fix stations whose shipped point is provably not in England.

    The source page warns that some errors were fixed and others may remain.
    One is real: Woodstock, Oxfordshire ships at lon +1.35229 when its own
    grid reference (444714, 216774 -> -1.35229) and postcode OX20 1JQ put it in
    Oxfordshire. The sign is flipped, dropping it in the North Sea, and
    Openrouteservice cannot build an isochrone from open water (error 3099).

    Each record carries both a geometry and a BNG easting/northing, and neither
    field is reliable on its own -- 4 stations have a bad grid reference but a
    good geometry, and 1 has the reverse. So the rule is a test, not a guess:
    keep the shipped geometry, and only fall back to the record's own grid
    reference where the geometry lands off England and the grid reference lands
    on it. Anything failing both tests is left alone and reported, never moved
    to a coordinate we invented.

    The ~35 other sub-kilometre disagreements between the two fields are left
    untouched: both land in England, so they are precision differences between
    two representations, not errors.
    """
    if "EASTING" not in source.columns or "NORTHING" not in source.columns:
        log("no EASTING/NORTHING columns -- skipping the off-land check")
        return out

    import geopandas as gpd_
    countries_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "..", "data", "countries.geojson")
    if not os.path.exists(countries_path):
        log("countries.geojson not built yet -- skipping the off-land check "
            "(run fetch_boundaries.py, then re-run this)")
        return out

    england = gpd_.read_file(countries_path)
    england = england[england["name"] == "England"].to_crs(OSGB).union_all()
    land = england.buffer(2000)   # slack for genuine coastal and island sites

    shipped = out.to_crs(OSGB)
    grid = gpd_.GeoDataFrame(
        geometry=gpd_.points_from_xy(source["EASTING"], source["NORTHING"]),
        crs=OSGB)

    shipped_bad = ~shipped.within(land).values
    grid_good = grid.within(land).values

    fixable = shipped_bad & grid_good
    unfixable = shipped_bad & ~grid_good

    for i in range(len(out)):
        if unfixable[i]:
            log("WARNING: %s (%s) is off England in both the geometry and the "
                "grid reference -- left as-is, expect it to fail routing"
                % (out.iloc[i]["station"], out.iloc[i]["frs"]))

    if not fixable.any():
        log("off-land check: all %d stations sit on England" % len(out))
        return out

    repaired = out.to_crs(OSGB).copy()
    repaired.loc[fixable, "geometry"] = grid.geometry[fixable].values
    for i in range(len(out)):
        if fixable[i]:
            log("repaired %s (%s): shipped lon %.5f was off England, using its "
                "own grid reference instead"
                % (out.iloc[i]["station"], out.iloc[i]["frs"],
                   out.iloc[i].geometry.x))
    log("off-land check: repaired %d, warned %d, of %d stations"
        % (int(fixable.sum()), int(unfixable.sum()), len(out)))
    return repaired.to_crs(WGS84)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true",
                        help="re-download instead of using the cached zip")
    args = parser.parse_args()

    path = download(ZIP_URL, "FRS_STATIONS_ENG_202509v2.zip", force=args.force)
    gdf = load_from_zip(path)
    log("loaded %d rows, crs=%s, columns=%s"
        % (len(gdf), gdf.crs, list(gdf.columns)[:12]))

    if gdf.crs is None:
        fail("source has no CRS and none could be inferred")

    gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()].copy()
    if gdf.empty:
        fail("every station row had empty geometry")

    name_col = _pick(gdf.columns, NAME_FIELDS)
    frs_col = _pick(gdf.columns, FRS_FIELDS)
    type_col = _pick(gdf.columns, TYPE_FIELDS)
    log("using name=%r authority=%r type=%r" % (name_col, frs_col, type_col))
    if name_col is None:
        fail("no station-name column found in %s -- the source schema changed"
             % list(gdf.columns))

    # Source has stray whitespace and case typos ("Mixed ", "MIxed"); the
    # frontend filters on these strings, so normalise them here.
    def clean_type(value: str) -> str:
        squashed = " ".join(str(value).split()).lower()
        return {"wholetime": "Wholetime", "on-call": "On-call",
                "mixed": "Mixed"}.get(squashed, squashed.title())

    out = gpd.GeoDataFrame({
        "station": gdf[name_col].astype(str).str.strip(),
        "frs": (gdf[frs_col].astype(str).str.strip() if frs_col else ""),
        "type": (gdf[type_col].map(clean_type) if type_col else ""),
        "geometry": gdf.geometry,
    }, crs=gdf.crs).to_crs(WGS84)

    out = repair_offland(out, gdf)

    # A station outside the England bounding box means the CRS was misread.
    minx, miny, maxx, maxy = out.total_bounds
    log("bounds: %.3f,%.3f -> %.3f,%.3f" % (minx, miny, maxx, maxy))
    if not (-7 < minx < 3 and 49 < miny < 57 and -7 < maxx < 3 and 49 < maxy < 57):
        fail("bounds are not in England -- the source CRS was probably misread")

    write_geojson("stations.geojson", out, provenance(
        source="MHCLG fire stations dataset, cleaned republish by Owen Boswarva "
               "(FRS_STATIONS_ENG_202509v2)",
        url=PAGE_URL,
        licence="Open Government Licence v3.0",
        notes="Positions as at end September 2025. England only; Scotland, "
              "Wales and NI are not in this dataset."))


if __name__ == "__main__":
    main()
