# Firefly Survey

**Fire risk is rising. Response can't keep up. We're closing that gap with drones.**

Built for the Frontline London Hackathon 2026. Two live artefacts, both running on real
open data for one regional slice of England — **Dorset & Wiltshire FRS and its neighbours**.

| | |
|---|---|
| **Gap map** | [`web/index.html`](web/index.html) — where wildfire risk is highest and fire cover is thinnest, with live drone-hub placement |
| **Drone scan** | [`web/drone_scan_prototype.html`](web/drone_scan_prototype.html) — a patrol drone sweeping Wareham Forest: scan → detect → compare → flag |

---

## The number

Across the region, of **221,758 ha** of at-risk rural land (wildfire fuel, outside built-up areas):

| Reached by road within | Share of at-risk land |
|---|---|
| 5 minutes | 1.5 % |
| 10 minutes | **12.5 %** |
| 15 minutes | 25.0 % |
| **not reached at all** | **62.5 %** |

Nearly two thirds of the land most likely to burn is more than fifteen minutes' drive from
a fire station. One drone hub, sited where it does the most good, takes coverage from
**12.5 % to 22.9 %** — because a drone flies straight and an engine follows the road.

## The problem

UK wildfire response is not keeping up with rising wildfire risk. Fire and rescue services
in England and Wales responded to 966 wildfires between 1 January and 10 August 2026,
already past the same period in 2022 (748) and 2025 (848). On 14 August 2026, 11 major
incidents were declared in 24 hours and fire chiefs said demand had outstripped service
capability. Meanwhile funding pressure is closing stations in the rural areas most exposed —
Dorset & Wiltshire, Scotland and Oxfordshire are all mid-consultation on closures.

Detection today leans on satellites (MODIS/VIIRS) that are too coarse (375 m–1 km pixels)
or too infrequent (1–4 passes/day) to catch ignition early. The 7-day VIIRS hotspot layer
on the map is exactly that data — you can see how blunt it is.

## Artefact 1 — Gap map

- **126 real fire stations** (MHCLG, as at Sept 2025), 50 of them Dorset & Wiltshire's
- **378 real drive-time isochrones** at 5/10/15 min, routed on the real road network
- **952 ONS built-up areas** as an exclusion mask — risk scores 0 inside them, because this
  is an argument about *rural* fire cover
- **Wildfire fuel load** from OSM land cover: heath, scrub, moor, grassland, wood, forest
- **70 live VIIRS hotspots** in-region from the last 7 days, replayable by day
- **Click to place a drone hub** → its flight reach is scored instantly, and a live routing
  call draws what a road vehicle reaches in the same time. The space between the two is
  the case for the hub.
- **Greedy hub suggestion** — places the next hub where a 10-minute flight radius picks up
  the most land nothing currently reaches.

## Artefact 2 — Drone scan prototype

A 16 × 10 km window over **Wareham Forest, Dorset** — the 2020 fire site, and exactly the
lowland-heath fuel this project is about. Every 500 m cell is classified from the same real
layers the gap map uses. The drone flies a boustrophedon patrol, runs per-cell detection
with confidence scores, auto-skips urban and water, compares Week 1 against Week 3, and
raises a flag on a sharp NDVI drop, with a live scan log.

This is the functional spec for the Unreal/AirSim build: same loop, with real Sentinel-2
rasters and real YOLOv8 inference dropped in where the synthetic arrays are now.

## Honest caveats

Stated here because they score better with judges than overclaiming.

- **NDVI in the drone prototype is synthetic.** Land cover, water and built-up areas in that
  window are real. Real Sentinel-2 NDVI for two dates needs a Copernicus Data Space account
  (OAuth, not keyless), so it is not wired up.
- **Isochrones are drive time only.** Real FRS response (GOV.UK FIRE1001) also includes call
  handling and turnout, roughly 1.5–2 minutes on top. The real gap is *worse* than the map shows.
- **VIIRS detects heat, not "wildfire."** Flares, kilns and bonfires appear too, and a pixel
  is ~14 ha. That coarseness is the gap this project argues for closing.
- **EFFIS burnt-area polygons are missing.** They were the spec's first choice for the
  historical risk layer; the EFFIS WFS backend returns an Oracle connection failure
  (server-side outage). `scripts/05_hotspots.py` uses live FIRMS instead.
- **The risk model is a fuel-load proxy**, not a fire-behaviour model. No weather, no slope,
  no fuel moisture. It says where the fuel is, which is the part that does not change day to day.

## Regulatory position

A nationwide autonomous BVLOS drone network is **not legal in the UK today**. The CAA's
Future of Flight BVLOS Roadmap (CAP3182, Oct 2025) targets routine BVLOS for emergency
services by **2027**, advanced now via the Atypical Air Environment concept, bespoke UK SORA
safety cases, and the BVLOS Sandbox (1,672 logged flights by March 2026, including National
Police Air Service trials — the closest existing precedent for a public-safety drone
network). Remote ID is mandatory for new class-marked drones from 1 January 2026.

Firefly Survey is a **2027-target deployable concept**, with a VLOS/station-tethered version
as the legally-flyable fallback today.

## Benchmark

Lancashire FRS / Windracers / University of Bristol / University of Sheffield ran the world's
first UK trial of an autonomous drone swarm for wildfire response — a £5,863,677 Innovate UK
Future Flight grant, fixed-wing Windracers ULTRA (100 kg retardant payload), AI thermal/optical
detection, swarm coordination, controlled fires detected at Predannack airfield, Cornwall.

They solved *suppression*. Firefly Survey goes at the two layers their approach leaves open:
**risk change detection before ignition**, and **response routing** against real fire-cover gaps.

## Run it

```bash
cd web && python3 -m http.server 8830
# gap map           http://localhost:8830/
# drone prototype   http://localhost:8830/drone_scan_prototype.html
```

The gap map needs **WebGL** (MapLibre). If the map area shows an error, enable hardware
acceleration in `chrome://settings/system` and check `chrome://gpu`.

Everything under `web/` is static — deploy the folder to GitHub Pages as-is.

## Rebuild the data

```bash
cd scripts
python3 01_stations.py      # fire stations for the region
python3 02_isochrones.py    # 5/10/15 min drive time, Valhalla, cached + rate-limited
python3 03_urban_mask.py    # ONS built-up areas
python3 04_fuel.py          # OSM land cover (slow: Overpass rate-limits)
python3 05_hotspots.py      # NASA FIRMS 7-day VIIRS
python3 06_riskgrid.py      # 2 km risk grid, banded at sample resolution
python3 07_fuel_display.py  # trimmed fuel layer for the browser
python3 08_scene.py         # drone-scan scene over Wareham Forest
node verify.mjs             # headless check of every number above
```

Stdlib Python only — no geopandas, no shapely, no API keys anywhere in the pipeline.
Network calls are cached under `Research/cache/`, so reruns are cheap.

## Sources and licences

| Layer | Source | Licence |
|---|---|---|
| Fire stations | MHCLG, reformatted by [Owen Boswarva](https://www.owenboswarva.com/blog/note-fire1.htm) | OGL v3.0 |
| Built-up areas | ONS Built-Up Areas (Dec 2024) | OGL v3.0 |
| Isochrones | [Valhalla](https://valhalla1.openstreetmap.de) (FOSSGIS) on OpenStreetMap | ODbL |
| Land cover / water | OpenStreetMap via Overpass | ODbL |
| Hotspots | NASA FIRMS VIIRS S-NPP, 7-day NRT | Open |
| Basemap | CARTO dark | © CARTO, © OSM |

Cited in the pitch: NFCC National Resilience wildfire figures · GOV.UK FIRE1001 response
times · CAA CAP3182 · Windracers/Lancashire FRS Innovate UK trial · Dorset & Wiltshire,
Scottish FRS and Oxfordshire station closure consultations (2025–26).
