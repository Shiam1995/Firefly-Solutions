# Firefly Solutions
<img width="3597" height="1680" alt="firefly-solutions-logo" src="https://github.com/user-attachments/assets/9a4c833b-3104-406b-aae8-5e170b091449" />

**Fire risk is rising. Response can't keep up. We're closing that gap with drones.**

### ▶ [Watch the demo — "Using drones to help prevent fires"](https://youtu.be/1Ak-Ix13W1k)

**Live map: https://shiam1995.github.io/Firefly-Solutions/**

Built for the Frontline London Hackathon 2026. Two live artefacts, both running on real
open data for one regional slice of England — **Dorset & Wiltshire FRS and its neighbours**.

| | |
|---|---|
| **UK gap overview** | [`web/gaps.html`](web/gaps.html) — the whole country, two kinds of gap, squares or map |
| **Regional deep-dive** | [`web/index.html`](web/index.html) — wildfire risk vs fire cover in detail, with live drone-hub placement |
| **Fleet & costs** | [`web/fleet.html`](web/fleet.html) — every district ranked by gap, with the fleet and cost to cover it, live by platform and rule regime |
| **Drone scan** | [`web/drone_scan_prototype.html`](web/drone_scan_prototype.html) — a patrol drone sweeping Wareham Forest: scan → detect → compare → flag |

---

## The numbers

**Nationally — 1,950 fire stations, every one routed on the real road network:**

| | No station within 15 min | | No cover at all |
|---|---|---|---|
| **United Kingdom** | **62.1 %** of land | 150,195 km² | 101,225 km² |
| Scotland | 85.5 % | 66,210 km² | 57,525 km² |
| Wales | 69.7 % | 14,376 km² | 9,775 km² |
| Northern Ireland | 50.2 % | 7,130 km² | 4,525 km² |
| England | 48.3 % | 62,479 km² | 29,400 km² |

Across **354** local authority districts, **93** have more than half their land outside
15-minute cover, **18** are over 75 %, and **3** — Highland, Argyll and Bute, and
Na h-Eileanan Siar — are over 90 %.

Only **3.3 %** of UK land is within a 5-minute drive of a fire station. And in England,
where crewing is published, **90 % of the land has no wholetime or mixed-crewed station
within 10 minutes** — full-time crews sit where the population is, which is exactly why
the countryside waits longer.

**Regionally** — across the Dorset & Wiltshire deep-dive, of **221,758 ha** of at-risk rural land (wildfire fuel, outside built-up areas):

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

## The national gap screen

`gaps.html` covers **all four UK countries** — 1,950 fire stations, every one of them routed
on the real road network, over a ~5 km grid of UK land. It answers two different questions,
because "there is a station" and "there is an engine ready to go" are not the same claim:

- **No station nearby** — nothing of any kind reaches this land inside 15 minutes.
- **No engine ready to go** — no *wholetime or mixed-crewed* station reaches it inside 10
  minutes. On-call firefighters respond from home or work, so the appliance only moves once
  they have reached the station. England only: crewing type is published for English stations,
  and the Scottish, Welsh and NI stations come from OpenStreetMap without a crewing model,
  so that layer is left blank there rather than guessed.

Three ways to look at it — **Squares** (the grid, crisp and countable), **Smooth** (the same
numbers as a soft surface), and **Just the map** (the real geography, no overlay) — plus a
station layer shaded by crewing type. Click any square for its numbers.

## Drone hub modelling — `drones.json` + `areas.json`

Two data files answer: *if I put a hub here and fly daily, what would it take and
what would it cost to give the land firefighters cannot reach quickly a look from the air?*

**`web/data/drones.json`** — 8 platforms, from a £13.5k multirotor to the Windracers ULTRA.
Every figure is tagged: `src` is published with its source, `assumed` is a modelling
assumption stated in the open. Prices for the **Elistair Orion 2, senseFly eBee X and
Windracers ULTRA are not published** — those use flagged estimates, and every derived cost
inherits that flag.

**`web/data/areas.json`** — 354 UK local authority districts. Per district: how much land is
beyond 15 minutes, beyond a full-time crew, and then per platform the fleet and cost to give
that gap daily aerial cover, under two rule regimes (`vlos_today` and `bvlos_2027`).

### The finding that matters

Sizing was run two ways, and the gap between them is the story:

| | What it does | North Yorkshire (5,845 km² gap) |
|---|---|---|
| **Sweep** | photographs every square metre daily | 123 eBee VISION · £5.6M · £2.34M/yr |
| **Watch** | keeps the gap under observation from altitude | **9 eBee VISION · £411k · £209k/yr** |

Detecting a fire is *watching*, not mapping — a smoke column is visible tens of kilometres
away. Sizing for map-grade sweep coverage overstates the cost by **10–20×** and makes the
whole idea look unaffordable. Read `sweep` as the upper bound; `watch` is the real answer.

Picking the cheapest platform for every district and adding them up, watching the **entire
150,195 km² national gap** every day takes **554 aircraft for £118M over three years** under
today's VLOS rules, or **504 aircraft for £76M** under the CAP3182 2027 BVLOS regime. The
saving is the crewing ratio, not the airframes.

Cheapest daily cover of the gap, worst districts (BVLOS scenario):

| District | Gap | Platform | Aircraft | Buy | Run / year |
|---|---|---|---|---|---|
| Highland | 24,526 km² | eBee VISION | 35 | £1.60M | £679k |
| Argyll and Bute | 6,449 km² | eBee VISION | 10 | £457k | £217k |
| North Yorkshire | 5,845 km² | Windracers ULTRA | 3 | ~£1.20M | £201k |
| Dumfries and Galloway | 5,247 km² | eBee VISION | 8 | £366k | £157k |
| Powys | 4,187 km² | eBee VISION | 6 | £274k | £141k |

For scale: the Lancashire FRS / Windracers wildfire trial alone was a £5.86M Innovate UK
grant. Watching Powys every day costs less per year than a single fire appliance.

### What the model does not do

- Assumes the gap is covered **every day, all year**. Fire risk is seasonal, so a real
  programme would fly hard in summer and barely at all in winter — annual cost would be lower.
- No terrain, wind or airspace restrictions. Highland sorties would be slower than modelled.
- **No BVLOS permission exists today** for routine wide-area patrol. `vlos_today` is what the
  rules currently allow (2 operators per hub); `bvlos_2027` is the CAP3182 target state
  (1 operator per 4 aircraft) — and that ratio, not the airframe price, is what moves the cost.

## The fleet view — `web/fleet.html`

All 354 districts, ranked by the land they cannot reach in fifteen minutes, with the fleet
and cost to give that land daily aerial cover. Four controls, all recomputing live:

- **Watch / Sweep** — observation from altitude, or map-grade coverage of every square metre
- **VLOS today / BVLOS 2027** — the two crewing regimes, which is what actually moves the cost
- **Fleet** — cheapest platform per district, or force one platform across the country
- **Min gap** — drag it up to drop the cities out and leave the rural districts that need this

At 50 % it lands on the **93 districts** that are more than half unreachable: 127,034 km² of
gap, **241 aircraft, £30.1M over three years** under the 2027 regime — 85 % of the national
gap for a quarter of the national cost.

Every figure is read straight from `areas.json`, the same file the gap map draws from, so the
sizing here cannot drift from the map. Platforms with no watch figure (eBee X, Trinity Pro,
WingtraOne) say so rather than showing a number, and estimated prices stay flagged with ≈.

## Artefact 1 — Regional gap map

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

## Detection — YOLOv8

The prototype's bounding boxes are a stand-in. The **real** detection pipeline lives on the
[`unreal-pipeline`](https://github.com/Shiam1995/Firefly-Solutions/tree/unreal-pipeline)
branch and runs actual Ultralytics YOLOv8n:

- **Single-stage, anchor-free** — one forward pass per frame, because a survey drone produces
  frames continuously and cannot afford a two-stage propose-then-classify detector.
- **C2f backbone → PAN-FPN neck → decoupled head**, three detection scales at strides 8/16/32.
  At survey altitude the target is a few pixels across, so the stride-8 head does the work.
- **DFL + CIoU** box losses with TaskAligned label assignment; YOLOv8n is ~3.2 M parameters,
  small enough to be plausible on a companion computer rather than a workstation GPU.

It is trained on frames captured inside Unreal, where **the renderer already knows every
object's position** — so labels are exact and free. That, not the visuals, is the reason for
simulating the scene.

Run in three deliberate stages: off-the-shelf COCO weights first (which *fail*, because COCO
has no class for the target — kept in the pipeline because showing that is more honest than
skipping it), then fine-tuning on the synthetic labels, then scoring on a held-out flight over
a different clearing.

**Trained and scored.** 25 epochs from COCO weights on 200 exactly-labelled synthetic frames,
evaluated on 120 held-out frames over a *different* clearing:

| Precision | Recall | mAP@50 | mAP@50-95 |
|---|---|---|---|
| **0.810** | **0.647** | **0.679** | **0.337** |

1,419 detections against 1,820 actual logs at conf > 0.35. Precision well above recall is the
expected shape for small, densely-packed, partially-occluded objects — overlapping logs merge
into one box, so misses cost recall more than precision.

Full write-up, including what it does **not** prove:
[`docs/YOLO_ARCHITECTURE.md`](https://github.com/Shiam1995/Firefly-Solutions/blob/unreal-pipeline/docs/YOLO_ARCHITECTURE.md)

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
- **Crewing type is only published for England.** The national "no engine ready to go" layer
  therefore stops at the border. Scotland in particular is heavily on-call, so the true
  national picture for that gap is very likely worse than what is drawn.
- **The national view counts land, not people.** Wildfire burns land, so that is the right
  denominator here — but for a fire-service argument "how many people live in the gap" is the
  stronger number, and it is the obvious next layer (ONS output-area population centroids).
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
# UK gap overview   http://localhost:8830/gaps.html
# fleet & costs     http://localhost:8830/fleet.html
# regional map      http://localhost:8830/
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
python3 10_uk_land.py       # ONS country boundaries = UK land mask
python3 11_uk_stations.py   # 1,950 UK stations: official England + OSM elsewhere
python3 12_uk_isochrones.py # national isochrone batch (~45 min, cached + resumable)
python3 13_uk_grid.py       # ~5 km national gap grid, both gap types
python3 14_areas.py         # aggregate the grid to local authority districts
python3 15_drones.py        # platform catalogue + per-area fleet sizing and cost
node verify.mjs             # headless check of every number above
```

Stdlib Python only — no geopandas, no shapely, no API keys anywhere in the pipeline.
Network calls are cached under `Research/cache/`, so reruns are cheap.

## Sources and licences

| Layer | Source | Licence |
|---|---|---|
| Fire stations (England) | MHCLG, reformatted by [Owen Boswarva](https://www.owenboswarva.com/blog/note-fire1.htm) | OGL v3.0 |
| Fire stations (Scotland/Wales/NI) | OpenStreetMap `amenity=fire_station` | ODbL |
| UK land mask | ONS Countries (Dec 2021) BGC | OGL v3.0 |
| Built-up areas | ONS Built-Up Areas (Dec 2024) | OGL v3.0 |
| Isochrones | [Valhalla](https://valhalla1.openstreetmap.de) (FOSSGIS) on OpenStreetMap | ODbL |
| Land cover / water | OpenStreetMap via Overpass | ODbL |
| Hotspots | NASA FIRMS VIIRS S-NPP, 7-day NRT | Open |
| Basemap | CARTO dark | © CARTO, © OSM |

Cited in the pitch: NFCC National Resilience wildfire figures · GOV.UK FIRE1001 response
times · CAA CAP3182 · Windracers/Lancashire FRS Innovate UK trial · Dorset & Wiltshire,
Scottish FRS and Oxfordshire station closure consultations (2025–26).
