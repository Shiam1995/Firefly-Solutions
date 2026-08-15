#!/bin/bash
# Wait for the isochrone batch to finish, then rebuild the national grid.
cd "$(dirname "$0")"
while pgrep -f "12_uk_isochrones.py" > /dev/null; do sleep 20; done
echo "=== isochrone batch finished, rebuilding grid ===" 
python3 13_uk_grid.py
