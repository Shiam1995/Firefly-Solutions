# UK Wildfire Response Gap Map

### ▶ [Demo video — "Using drones to help prevent fires"](https://youtu.be/1Ak-Ix13W1k)

**Live map: https://shiam1995.github.io/Firefly-Solutions/**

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
| Drive-time isochrones | ✅ 5/10/15 min, all 1,386 stations routed | Openrouteservice |
| Gap layer | ✅ per band: 2,952 / 1,817 / 986 cells | computed |
| Recent hotspots | ✅ 3,066 detections, rolling 7 days | NASA FIRMS VIIRS |
| Response times | ✅ all 44 authorities joined | GOV.UK FIRE1001 |

All layers are built and committed. The response standard you pick changes the
answer, which is the point of the map:

| Standard | Covered by road | Gap remaining | Gap cells |
|---|---|---|---|
| 5 min | 20,776 km² | 11,808 km² | 2,952 |
| 10 min | 74,239 km² | 7,268 km² | 1,817 |
| 15 min | 109,172 km² | 3,944 km² | 986 |

**An isochrone models drive time only.** England secondary fires — the wildfire
category — average 9.97 min total response, of which just 6.67 min is driving;
the rest is call handling and crew turnout (FIRE1001 2025/26). So a 15 min band
is really about 18.3 min to arrival, and every gap figure above is the
optimistic one. The map says so on screen rather than letting the number stand
unqualified.

The bundled greedy set-cover places 5 drone hubs at a 20 km radius that close
391 of those cells (1,564 km²): 39.7% by cell count, 47.1% by risk score. The
score figure being the higher of the two is the algorithm working — it takes
high-risk cells first.

## Rebuild

Needs a free Openrouteservice key for the isochrone step only:

```bash
python3 -m venv .venv
.venv/bin/pip install geopandas shapely pyproj requests
cp .env.example .env        # paste a key from
                            # https://openrouteservice.org/dev/#/signup
cd pipeline
../.venv/bin/python fetch_isochrones.py     # ~15 min, 278 requests
../.venv/bin/python compute_gap_layer.py
```

The other layers:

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
- **One station coordinate in the source is wrong.** Woodstock, Oxfordshire
  ships at lon +1.35229 instead of -1.35229 — a sign flip that puts it in the
  North Sea, where Openrouteservice cannot route (error 3099). Its own grid
  reference (444714, 216774) and postcode OX20 1JQ confirm the correct
  position, so `fetch_stations.py` repairs it. The rule is a test, not a
  preference: the shipped geometry wins unless it falls off England *and* the
  record's grid reference falls on it. That fires for Woodstock alone — 4 other
  stations (Fowey, Kirkbymoorside, Wheathampstead, Outwell) have the opposite
  fault, a bad grid reference with good geometry. ~35 further sub-kilometre
  disagreements between the two fields are left alone: both land in England, so
  they are precision differences, not errors. Worth reporting upstream.

## Unreal handoff

`unreal/` holds the seam to the simulation the brief mentions: an export that
projects to OSGB metres, offsets to a local origin and maps axes to Unreal's
left-handed X=north / Y=east / Z=up, plus a loader for the editor. Verified
with 2,372 actors in UE 5.7.4 spanning 644.3 km — England end to end. See
[unreal/README.md](unreal/README.md).

## Layout

```
pipeline/     fetch_*.py, one per source; common.py holds the safe-write rules
data/         baked GeoJSON, committed, each with a provenance block
data/unreal/  the same layers projected and offset for the Unreal sim
web/          index.html + map.js + style.css + vendored Leaflet
unreal/       editor-side loader and the data contract
```

Every output GeoJSON carries a top-level `provenance` member (source, URL,
licence, fetch date, CRS) — a foreign member under RFC 7946, ignored by Leaflet,
readable by the Unreal side that re-consumes these layers.

## Licences

Fire stations, built-up areas, boundaries: Open Government Licence v3.0,
contains OS data © Crown copyright. Wildfire history: Copernicus EMS / EFFIS,
free use with attribution. Isochrones: Openrouteservice, road network ©
OpenStreetMap contributors (ODbL). Leaflet: BSD-2-Clause.
