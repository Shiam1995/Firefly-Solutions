# Firefly Survey — Project CLAUDE.md

**Read this whole file before starting work in any terminal.** This is the single source of truth for what's actually been built (not just planned), the real data contracts in use, and which terminal owns what — so parallel sessions don't duplicate work or drift out of sync on numbers. The original map-pipeline plan follows below this section and is still accurate for Terminal A; everything above it reflects what actually shipped since, including places where the real build diverged from the original plan.

**One-liner:** Fire risk is rising. Response can't keep up. We're closing that gap with drones.

## 0. Inventory — what already exists (check before building anything new)

| # | Artefact | What it is | Status |
|---|---|---|---|
| 1 | `gaps.html` / map app | Live interactive gap map (this file's original plan) | **Built** — source of `areas.json` / `survey.json` below |
| 2 | `areas.json` | 354 UK Local Authority Districts, gap15_km2/nocover_km2/gap15_pct per district, plus per-district drone fleet+cost sizing under `daily_cover_of_gap` / `cheapest_daily_cover` | **Built** — note: this superseded the originally-planned 5/10/15-min isochrone-band GeoJSON layers with an LAD-level aggregation instead; if both exist, `areas.json` is the one downstream artefacts (dashboard, calculator) were built against |
| 3 | `survey.json` | Drone scan run over Wareham Forest, Dorset — 640-cell grid, land cover, NDVI, simulated YOLO detections, flag logic | **Built** — provenance explicitly tagged per-field: land cover = REAL (OSM/ONS), NDVI = SYNTHETIC, detection = SIMULATED (stand-in for real YOLOv8) |
| 4 | `drones.json` | 8 drone platforms with full assumptions, sweep vs watch methodology | **Built** |
| 5+6 | `web/fleet.html` | Ranked dashboard of all 354 districts **and** the live fleet/cost toggles (watch/sweep · VLOS/BVLOS · per-platform · min-gap filter), in one page | **Built and in the repo** — reads `areas.json` + `drones.json` directly, so it is reconciled against the real per-district numbers by construction. Supersedes the earlier chat-artefact `firefly_underserved_areas.html` and `firefly_fleet_calculator.html`, which were never in the repo and whose calculator used an illustrative footprint. Closes §4 item 3. |
| 7 | `drone_scan_prototype.html` | Browser prototype of scan→detect→compare→flag loop | **Built** — functional spec for the real Unreal/AirSim build |
| 8 | `firefly_right_drone_visualization.html` | Animated MALE-aircraft-over-Highland vs Mavic-over-city stand-in | **Built as a chat artefact, NOT in the git repo** — if it is part of the demo it has to be saved into `web/` first. Browser stand-in, explicitly NOT real Unreal footage |
| 9 | Unreal Engine + AirSim project (terrain, drone actor, camera→YOLO pipeline, NDVI risk texture) | **NOT built yet — critical path** |
| 10 | Two-minute pitch script | Full timed script with staging notes | **Written**, see §5 |
| 11 | Web research reports ×3 (UK wildfire response data/cost/regs; drone hub sizing methodology; MALE vs commercial platform comparison) | **Done**, treat as reference, don't re-derive |

## 1. Data contracts for the files that actually shipped

These are the real shapes in use right now. If you change a schema, update this section and tell every other terminal before merging.

**`areas.json`** — `{ unit, cell_km, fields, areas: [{ code, name, country, km2, gap15_km2, gap15_pct, nocover_km2, within5_km2, within10_km2, nocrew10_km2 (England only), nocrew10_pct, daily_cover_of_gap: { <platform_id>: { sweep: {vlos_today, bvlos_2027}, watch: {vlos_today, bvlos_2027} } }, cheapest_daily_cover: { vlos_today, bvlos_2027 } }] }`. Verified ground-truth numbers, don't recompute differently elsewhere: **354 districts** · **150,195 km² total gap (62.1% of mapped UK land)** · **101,225 km² no cover at all** · **93 districts ≥50% gap, 18 ≥75%, 3 ≥90%** (Highland, Argyll and Bute, Na h-Eileanan Siar) · national watch-mode fleet **554 aircraft / £118M 3yr TCO (VLOS today)** vs **504 aircraft / £76M 3yr TCO (BVLOS 2027)**.

**`survey.json`** — `{ survey: {name, place, centre, bbox, grid, patrol, seed, flag_threshold_ndvi_drop, deterministic}, provenance: {land_cover, ndvi, detection}, totals: {cells, scanned, skipped, detections, flags}, cells: [{order, x, y, lon, lat, land_cover, fuel_weight, ndvi_week1, ndvi_week3, ndvi_drop, action, reason, detection{class,confidence}, flagged, flag_reason}] }`. **Always surface the `provenance` block in any UI built on this data** — never present NDVI or detection values as real without restating they're synthetic/simulated. This is the honesty line that protects the project under a sharp judge question.

**`drones.json`** — 8 platforms under `platforms[]`, each with `sweep_km2_per_day`, `watch_area_km2`, `capex_used_gbp`, `opex_per_aircraft_gbp`, `capex_is_estimate`. Respect the `capex_is_estimate` flag — Elistair Orion 2, eBee X, and Windracers ULTRA are estimates; DJI M30T/M400 and eBee VISION/Trinity Pro/WingtraOne are public-priced.

## 2. Coordinating multiple terminals

Split by concern, not by file, so two sessions never edit the same output at once:

- **Terminal A — Map & data pipeline.** Owns `gaps.html`/map app, `areas.json`, `survey.json` regeneration, GitHub Pages deploy. Follow the original plan below for this terminal. Anyone touching risk layers, isochrones, or the LAD dataset works here only.
- **Terminal B — Unreal/AirSim build.** Owns the real 3D terrain + drone + YOLO pipeline (inventory #9, the critical path). Reads `survey.json` for the scan-loop spec and `drones.json` for platform specs (endurance, cruise speed) to fly realistic profiles. Does not touch `areas.json`.
- **Terminal C — Fleet calculator & dashboards.** Owns `firefly_fleet_calculator.html` and `firefly_underserved_areas.html`. Reconcile the calculator's illustrative footprint against `areas.json`'s real numbers here, not in Terminal A.
- **Terminal D — Pitch assembly.** Owns the two-minute script, README, and final demo flow (map → reduced map → fleet toggle → Unreal/AirSim or its browser stand-in). Pulls finished assets from A/B/C; doesn't generate new data.

Before merging across terminals, run a numbers-consistency check: grep every HTML file and the pitch script for `150,195`, `101,225`, `354`, `93`, `18`, `3` (district-count figures) and `554`/`504` (fleet counts). Any mismatch means one file is stale — `areas.json` is ground truth, reconcile against it.

## 3. Regulatory framing — keep every terminal's output consistent on this

A nationwide autonomous BVLOS drone network is **not legal in the UK today**. CAA CAP3182 targets routine BVLOS for emergency services by **2027**. Present Firefly Survey as a 2027-target deployable concept, with VLOS/segregated-airspace operation as the legally-flyable "today" fallback — don't let any output imply the full system could fly legally next week. On the "expensive MALE drone vs many cheap drones" question: research concludes the cheap/numerous approach wins by roughly **70–120× on 3-year cost** for area-watch coverage; MALE-class aircraft are real in European civil use but government/agency-operated, not fire-service-procured, and carry export-control/crewing complications — treat as context/upper-bound in the pitch, not the recommendation.

## 4. Outstanding work, in priority order for the demo

1. **Unreal/AirSim build** (Terminal B) — the biggest gap between what's built and what the pitch promises at 1:35. If it can't finish in time, present `firefly_right_drone_visualization.html` + `drone_scan_prototype.html` instead — both are demo-ready now. Decide early which you're showing; don't promise the real thing if unsure.
2. **Wire real Sentinel-2 NDVI** into `survey.json` if time allows (currently synthetic per its own provenance block) — needs a Copernicus Data Space OAuth account.
3. ~~**Reconcile the fleet calculator's illustrative footprint** against the real per-district numbers in `areas.json`.~~ **Done** — replaced by `web/fleet.html`, which reads `areas.json` directly. `areas.json` is the single sizing model; the illustrative footprint is retired.
4. **GitHub Pages deploy** of the map, if not already done — required for the open-source rule and for judges to click a live link.
5. **README** — one-liner, problem statement, links to the live map and the Unreal/AirSim demo (or its stand-in).

## 5. Two-minute pitch script (reference — keep in sync with whichever demo assets actually finish)

**[0:00–0:20] Problem:** "Fire risk is rising. Response can't keep up. Since January, England and Wales have already had more wildfires than the whole of 2022. On the hottest day of this summer, eleven major incidents were declared in a single day. At the same time, fire stations are closing in exactly the rural areas most exposed to that risk."

**[0:20–0:40] The map:** "So we built this. It's every fire station in the UK, plotted against drive-time coverage. Ninety-three of the UK's three hundred and fifty-four districts have more than half their land with no fire crew within fifteen minutes. Highland alone is bigger than the next five districts combined."

**[0:40–1:00] Reducing the map:** "But that map overstates the problem. Westminster shows zero gap, not because it's safe from fire, but because it's twenty-five square kilometres packed with stations. Cities don't need this. So we cut them out, and we're left with the real target: large, sparse, rural land where distance, not density, is the problem."

**[1:00–1:15] Why drones:** "That's exactly the gap a drone fills. Satellites see a fire hours too late and a kilometre too coarse. A drone can watch the same ground at metre-scale, today."

**[1:15–1:35] Dynamic fleet:** "And not every gap needs the same drone. Highland is enormous, so it makes sense to watch it with a handful of long-endurance aircraft. A smaller district might only need one cheap drone. So we built the map to be dynamic — toggle the fleet, and it recalculates the aircraft count and the cost live, district by district."

**[1:35–2:00] Demo:** "And here's what one of those drones actually sees. This is [Unreal Engine / our concept visualization], a drone flying its patrol route, running YOLO object detection on every frame, live. It's not just watching, it's scoring what it sees. That's Firefly Survey: know where the risk is, know where the gap is, and put the right eye in the sky."

**Staging notes:** land on the map already open at 0:20 · click Westminster live at 0:40 to show the 0% · drag the fleet calculator live at 1:15 · cut straight to the demo clip at 1:35, no narrated transition.

---

## Original map-pipeline plan (Terminal A — still accurate for this component)

## Problem statement
Fire risk is rising. Response can't keep up. This project maps where UK wildfire risk is highest and fire station coverage is weakest, then simulates closing that gap with a drone hub network.

Built for Frontline London Hackathon 2026. Judging is demo-based: usefulness 40%, execution 40%, innovation 20%. No slides. The repo must be public on GitHub from submission until end of demos (open source requirement of the hackathon).

## What this is
An interactive web map, static/serverless, deployed to GitHub Pages, that:
1. Shows real UK fire station locations
2. Shows real drive-time isochrones per station (toggle between time bands, e.g. 5/10/15 min)
3. Masks out built-up/urban areas (cities aren't wildfire fuel, so they don't count toward "needs coverage")
4. Shows historical wildfire burned area by year (slider/toggle, standout years 2019, 2022, 2025, 2026)
5. Computes a "gap layer": high wildfire risk/history AND outside any station's isochrone AND not urban
6. Lets the user click to place proposed drone hubs, each with its own coverage radius (straight-line, since drones don't follow roads), with the gap layer recalculating live
7. Stretch goal: an algorithm that suggests optimal hub placement to close the most gap (simplest workable version: greedy set-cover over ungapped area centroids)

This map is the ground-truth data source for a separate Unreal Engine simulation being built alongside it — keep all computed layers as clean, well-documented static GeoJSON so they can be re-consumed there.

## Hard architectural decision: precompute, don't live-call

Isochrone APIs (Openrouteservice, or self-hosted OSRM/Valhalla) are rate-limited and slow at the volume needed (~1,000+ England fire stations × multiple time bands). Do NOT call these live in the browser or live during the demo.

- **Offline pipeline (Python, run once, committed to repo):** fetch all source data, compute isochrones, bake everything into static GeoJSON files checked into `/data`.
- **Live in browser (JS, Leaflet):** only renders pre-baked GeoJSON, plus the trivial live computation of hub placement circles and gap recalculation (simple radius math, no external calls).
- This means the demo works with zero internet dependency at judging time.

## Data sources (all free/open, use these exact ones)

- **Fire stations (England):** Owen Boswarva's cleaned MHCLG republish — `FRS_STATIONS_ENG_202509v2.zip` (CSV + GeoJSON, OGL licensed) from owenboswarva.com/blog/note-fire1.htm. Original source: MHCLG "Fire stations dataset" on GOV.UK.
- **Isochrones:** Openrouteservice Isochrones API (free tier, needs API key) as first choice; self-hosted OSRM/Valhalla if rate limits become a problem.
- **Built-up/urban areas:** ONS Open Geography Portal or OS Open Built Up Areas dataset.
- **Historical wildfire burned area by year:** EFFIS (Copernicus) burnt-area records — has a data-request/API for UK polygons. Cross-reference against Wikipedia's sourced "20XX United Kingdom wildfires" pages for headline numbers (2025: 181 fires >30ha, 47,879 ha; 2022: 151 fires, 20,362 ha; 2026 YTD to 10 Aug: 72 fires, 23,359 ha).
- **Live/recent hotspots (optional extra layer, not required for MVP):** NASA FIRMS VIIRS active fire feed, CSV/API, no key needed for basic use.
- **Response time context (for later color/weighting):** GOV.UK FIRE1001 fire and rescue response time statistics.

Do not fabricate or approximate any of the above with placeholder coordinates — if a fetch fails, log it clearly and leave that layer empty rather than inventing data. This map is meant to be ground truth for later work.

## Tech stack

- **Pipeline:** Python (requests, geopandas, shapely for geometry ops)
- **Frontend:** Leaflet.js (lightweight, static-hosting friendly, no build step required), plain HTML/CSS/JS — avoid heavy frameworks, this needs to deploy cleanly to GitHub Pages
- **Hosting:** GitHub Pages, repo public per hackathon rules
- **Data format:** GeoJSON throughout, stored in `/data`, one file per layer, documented with a short header comment on provenance and fetch date

## Suggested repo structure

```
/pipeline/          # Python scripts, one per data source, idempotent, re-runnable
  fetch_stations.py
  fetch_isochrones.py
  fetch_builtup.py
  fetch_wildfire_history.py
  compute_gap_layer.py
/data/               # baked GeoJSON output, committed to repo
  stations.geojson
  isochrones_5min.geojson / _10min / _15min
  builtup_areas.geojson
  wildfire_2019.geojson / _2022 / _2025 / _2026
  gap_layer.geojson
/web/                # the actual map app
  index.html
  map.js
  style.css
CLAUDE.md
README.md
```

## Build order

1. Data pipeline: stations → isochrones → built-up mask → wildfire-by-year polygons → gap layer computation. Verify each output visually (e.g. quick matplotlib plot) before moving on.
2. Base Leaflet map: stations + isochrone layer with time-band toggle.
3. Built-up mask applied to gap scoring; render gap layer as a heat/choropleth overlay.
4. Year slider for wildfire burned area.
5. Hub placement: click-to-add pin, draw radius circle, live gap recalculation in JS.
6. Stretch: greedy set-cover hub-suggestion algorithm.

## Conventions
- Every pipeline script should be safely re-runnable and should not silently overwrite good data with a failed fetch.
- Keep coordinate reference systems consistent (EPSG:4326 / WGS84 for all output GeoJSON, reproject on ingest if a source uses OSGB/EPSG:27700).
- No API keys committed to the repo — use a `.env` file, gitignored, with a `.env.example` documenting required keys.
- Comment each GeoJSON's provenance and fetch date at the top of the pipeline script that produced it, not just in this file.
