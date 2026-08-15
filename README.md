# UK Wildfire Response Gap Map

Maps where UK wildfire risk is highest and fire-station drive-time coverage is
weakest, then lets you simulate closing that gap with a drone hub network.

Built for Frontline London Hackathon 2026. Static site, no server, no API calls
at demo time — every layer is pre-baked GeoJSON committed to `/data`.

## Status

| Layer | State | Source |
|---|---|---|
| Fire stations | ✅ 1,386 stations, 44 authorities | MHCLG via Owen Boswarva (OGL) |
| Built-up areas | ✅ 8,545 polygons, 16,893 km² | ONS BUA Dec 2022 (OGL) |
| Country boundaries | ✅ 4 countries, 244,329 km² | ONS Countries Dec 2025 BGC (OGL) |
| Wildfire history | ✅ 1,082 fires, 2012–2026 | EFFIS / GWIS (Copernicus EMS) |
| Drive-time isochrones | ⛔ **needs `ORS_API_KEY`** | Openrouteservice |
| Gap layer | ⛔ blocked on isochrones | computed |

The map runs today and shows stations and burn history. The gap layer is the
one thing still missing, and it is blocked on a free API key — see below.

## Finish the build

```bash
python3 -m venv .venv
.venv/bin/pip install geopandas shapely pyproj requests

cp .env.example .env        # then paste a free key from
                            # https://openrouteservice.org/dev/#/signup
cd pipeline
../.venv/bin/python fetch_isochrones.py     # ~15 min, ~278 requests
../.venv/bin/python compute_gap_layer.py
```

All other layers are already built and committed. To rebuild any of them:

```bash
cd pipeline
../.venv/bin/python fetch_stations.py
../.venv/bin/python fetch_boundaries.py
../.venv/bin/python fetch_builtup.py
../.venv/bin/python fetch_wildfire_history.py
```

Every script caches its raw download under `pipeline/_cache/` (gitignored) and
is safe to re-run. None of them will overwrite good output with a failed fetch:
on error they log loudly and exit, leaving the previous layer in place. No
script ever writes placeholder geometry.

## Run the map

```bash
python3 -m http.server 8899      # from the repo root
# then open http://127.0.0.1:8899/web/
```

Leaflet is vendored in `web/vendor/`, so the app itself has no CDN dependency.
The only network call is OpenStreetMap basemap tiles, which can be switched off
in the panel — every data layer still renders without them.

## How the gap is defined

A 2 km grid over England. A cell is a gap when all three hold:

1. **Fire-prone** — within 2 km of a historical EFFIS burn.
2. **Uncovered** — centroid outside the 15-minute drive-time coverage.
3. **Not urban** — centroid outside any built-up area.

`score = 0.6 × rank(distinct years burned) + 0.4 × rank(total burned ha)`,
rescaled so the worst cell reads 1.0. Recurrence is weighted above raw area
because a decade of repeat burning is a different problem from one big one-off.

**England only.** The station dataset is England-only, so scoring Scotland or
Wales against it would paint every moor there as an uncovered gap — an artefact
of missing data, not a finding.

## Notes on the data

**EFFIS numbers do not match the brief's headline figures.** CLAUDE.md asks for
a cross-check against the Wikipedia totals; they only partly reconcile:

| Year | EFFIS (this repo) | Brief cites |
|---|---|---|
| 2022 | 109 fires, 23,330 ha | 151 fires, 20,362 ha |
| 2025 | 120 fires, 47,282 ha | 181 fires, 47,879 ha |
| 2026 | 204 fires, 62,808 ha | 72 fires, 23,359 ha (to 10 Aug) |

2025 burned area agrees to within 1.2%. Fire counts differ every year, and 2026
differs by roughly 3×. The EFFIS data is internally consistent — its `area`
field matches computed polygon area to 0.02%, with no duplicate fire IDs — so
the map uses EFFIS as fetched and records the discrepancy in
`data/wildfire_index.json` rather than quietly preferring one number. **Worth
resolving before the demo** if any headline figure goes on screen.

Other caveats:

- EFFIS maps burnt areas from ~30 ha upward, so small fires are absent by
  construction. Every polygon fetched already exceeds that threshold.
- EFFIS WFS 2.0.0 returns HTTP 502; **1.0.0 works**. Its GeoJSON also comes back
  with coordinates in lat,lon order, which is not valid RFC 7946 — the pipeline
  swaps them and bbox-checks the result.
- A UK bounding box necessarily includes Ireland and northern France; 174 of
  1,256 fetched polygons were dropped by the land clip.
- Built-up areas are simplified to ~111 m (1.7% of total area) to take the layer
  from 15.8 MB to 9.0 MB. It is a coarse mask, not an authoritative boundary.

## Layout

```
pipeline/     fetch_*.py, one per source; common.py holds the safe-write rules
data/         baked GeoJSON, committed, each with a provenance block
web/          index.html + map.js + style.css + vendored Leaflet
```

Every output GeoJSON carries a top-level `provenance` member (source, URL,
licence, fetch date, CRS) — a foreign member under RFC 7946, ignored by Leaflet,
readable by the Unreal side that re-consumes these layers.

## Licences

Fire stations, built-up areas, boundaries: Open Government Licence v3.0,
contains OS data © Crown copyright. Wildfire history: Copernicus EMS / EFFIS,
free use with attribution. Isochrones: Openrouteservice, road network ©
OpenStreetMap contributors (ODbL). Leaflet: BSD-2-Clause.
