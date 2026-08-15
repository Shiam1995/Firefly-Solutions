"""Shared config for the Firefly Survey offline precompute pipeline.

One regional slice, not the whole UK (see firefly_survey.md, "Scope").
Core region = Dorset & Wiltshire FRS: mid-consultation on station closures,
and genuinely high wildfire-risk terrain (Dorset heathland, Wareham Forest 2020).
Neighbouring-service stations inside a buffer are included so drive-time
coverage is not artificially truncated at the service boundary.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "Research" / "raw"
CACHE = ROOT / "Research" / "cache"
OUT = ROOT / "web" / "data"

CORE_FRS = "Dorset and Wiltshire"
BUFFER_DEG = 0.20           # neighbour-station catch radius around the core bbox
ISOCHRONE_MINUTES = [5, 10, 15]

# Valhalla public instance run by FOSSGIS/OpenStreetMap. Free, no API key,
# real road-network routing. Rate-limited politely below.
VALHALLA_URL = "https://valhalla1.openstreetmap.de/isochrone"
REQUEST_SPACING_S = 1.2

for d in (CACHE, OUT):
    d.mkdir(parents=True, exist_ok=True)
