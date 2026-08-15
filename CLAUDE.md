# UK Wildfire Response Gap Map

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
