"""Shared helpers for the offline pipeline.

Two conventions from CLAUDE.md are enforced here rather than repeated in every
script:

1. A failed fetch must never clobber good data. Every write goes to a temp file
   and is only swapped in once the whole thing succeeded, and `write_geojson`
   refuses to replace a non-empty file with an empty one unless forced.
2. Every output carries its provenance. GeoJSON has no comment syntax, so
   provenance goes in a top-level foreign member (RFC 7946 allows this) as well
   as in the producing script's header comment.
"""

from __future__ import annotations

import datetime
import json
import os
import sys
import urllib.parse

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_cache")

WGS84 = "EPSG:4326"
OSGB = "EPSG:27700"

USER_AGENT = ("uk-wildfire-response-gap-map/1.0 "
              "(+https://github.com/Shiam1995/uk-wildfire-response-gap-map)")


def log(message: str) -> None:
    stamp = datetime.datetime.now().strftime("%H:%M:%S")
    print("[%s] %s" % (stamp, message), flush=True)


def fail(message: str) -> None:
    """Loud, non-fabricating failure: log it and leave existing data alone."""
    log("FAILED: %s" % message)
    log("Leaving any existing output untouched -- no placeholder data written.")
    sys.exit(1)


def load_env() -> dict:
    """Minimal .env reader so the pipeline needs no extra dependency."""
    env = {}
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                env[key.strip()] = value.strip().strip('"').strip("'")
    for key, value in os.environ.items():
        if value:
            env.setdefault(key, value)
    return env


# --------------------------------------------------------------------------
# fetching
# --------------------------------------------------------------------------

def download(url: str, filename: str | None = None, force: bool = False,
             timeout: int = 120) -> str:
    """Download to pipeline/_cache, reusing the cached copy unless forced.

    Keeps re-runs cheap and keeps the raw bytes out of git.
    """
    os.makedirs(CACHE, exist_ok=True)
    if filename is None:
        filename = os.path.basename(urllib.parse.urlparse(url).path) or "download"
    target = os.path.join(CACHE, filename)

    if os.path.exists(target) and not force and os.path.getsize(target) > 0:
        log("cached: %s (%.1f MB)" % (filename, os.path.getsize(target) / 1e6))
        return target

    log("fetching %s" % url)
    try:
        response = requests.get(url, timeout=timeout, stream=True,
                                headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
    except requests.RequestException as exc:
        fail("could not fetch %s -- %s" % (url, exc))

    tmp = target + ".part"
    total = 0
    with open(tmp, "wb") as fh:
        for chunk in response.iter_content(chunk_size=1 << 16):
            fh.write(chunk)
            total += len(chunk)
    if total == 0:
        os.remove(tmp)
        fail("%s returned an empty body" % url)
    os.replace(tmp, target)
    log("saved %s (%.1f MB)" % (filename, total / 1e6))
    return target


# --------------------------------------------------------------------------
# writing
# --------------------------------------------------------------------------

def provenance(source: str, url: str, licence: str, notes: str = "") -> dict:
    return {
        "source": source,
        "url": url,
        "licence": licence,
        "fetched": datetime.date.today().isoformat(),
        "crs": WGS84,
        "notes": notes,
        "produced_by": os.path.basename(sys.argv[0]) or "pipeline",
    }


def write_geojson(name: str, gdf, prov: dict, allow_empty: bool = False,
                  precision: float | None = None) -> str:
    """Write a GeoDataFrame to data/<name> as WGS84 GeoJSON with provenance.

    Refuses to replace existing non-empty output with an empty result -- that
    almost always means the fetch degraded, not that the data really vanished.

    `precision` snaps coordinates to a grid in degrees (1e-4 is ~11 m), which
    is the cheapest real win on file size for a web-delivered layer.
    """
    os.makedirs(DATA, exist_ok=True)
    path = os.path.join(DATA, name)

    if gdf is None or len(gdf) == 0:
        if os.path.exists(path) and os.path.getsize(path) > 200 and not allow_empty:
            fail("refusing to overwrite existing %s with an empty result" % name)
        if not allow_empty:
            fail("no features produced for %s" % name)

    if gdf is not None and len(gdf):
        if gdf.crs is None:
            fail("%s has no CRS set -- refusing to guess" % name)
        if str(gdf.crs).upper() != WGS84:
            log("reprojecting %s -> %s" % (gdf.crs, WGS84))
            gdf = gdf.to_crs(WGS84)

        if precision:
            import shapely
            gdf = gdf.copy()
            gdf["geometry"] = shapely.set_precision(
                gdf.geometry.values, grid_size=precision)
            # Snapping can collapse slivers narrower than the grid.
            dropped = int((gdf.geometry.is_empty | gdf.geometry.isna()).sum())
            if dropped:
                log("precision snap dropped %d collapsed geometries" % dropped)
                gdf = gdf[~gdf.geometry.is_empty & gdf.geometry.notna()]

        payload = json.loads(gdf.to_json(drop_id=True))
    else:
        payload = {"type": "FeatureCollection", "features": []}

    # Foreign member -- ignored by Leaflet, read by humans and by the Unreal
    # side that re-consumes these files.
    payload["provenance"] = prov

    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(payload, fh)
    os.replace(tmp, path)

    size = os.path.getsize(path)
    log("wrote data/%s -- %d features, %.1f MB"
        % (name, len(payload["features"]), size / 1e6))
    return path


def read_geojson(name: str):
    """Read a previously baked layer, or exit telling the user what to run."""
    import geopandas as gpd
    path = os.path.join(DATA, name)
    if not os.path.exists(path):
        fail("data/%s is missing -- run the pipeline step that produces it first"
             % name)
    return gpd.read_file(path)
