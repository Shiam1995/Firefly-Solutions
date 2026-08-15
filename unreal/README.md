# Unreal handoff — the data contract

CLAUDE.md makes this map the ground-truth source for a separate Unreal
simulation. This directory is the seam between the two.

**Verified working**: 2,372 actors loaded into UE 5.7.4, spanning 644.3 km —
which matches England end to end, confirming the coordinate chain is right.

## Why not just read the GeoJSON in Unreal

Handing over raw WGS84 GeoJSON pushes three easy-to-get-wrong conversions onto
the Unreal side. `pipeline/export_unreal.py` does them once, here, and writes
plain JSON with flat arrays — no geo library needed in the editor, which matters
because Unreal's bundled Python has no geopandas.

**1. Projection.** Degrees are useless in a physics sim: a degree of longitude
is 111 km at the equator and 63 km in Scotland. Everything is projected to
EPSG:27700 (OSGB National Grid), whose units are real metres.

**2. Origin offset.** OSGB eastings reach ~650,000 m = 65,000,000 uu at the
default 1 uu = 1 cm. Single-precision float carries about 7 significant digits,
so geometry that far from the origin visibly jitters. Every coordinate is
relative to `origin_osgb`, keeping values within a few hundred thousand uu.

**3. Handedness.** Unreal is left-handed — X forward, Y right, Z up. Mapping
East→X and North→Y is *right-handed* and silently mirrors the whole country;
you get a plausible-looking England that is backwards. This export uses
**X = north, Y = east, Z = up**, which preserves handedness and reads north-up.

## Files

`data/unreal/manifest.json` describes the export and indexes the layers.

| File | Kind | Count | Contents |
|---|---|---|---|
| `stations.json` | points | 1,386 | name, authority, crewing type, x, y |
| `gap_cells.json` | grid cells | 986 | centre x, y, score 0–1, years burned |
| `burn_scars.json` | polygon rings | 577 | year, hectares, closed exterior ring |

All coordinates are **metres relative to `origin_osgb`**. Multiply by
`uu_per_metre` (100) for Unreal units. To recover absolute OSGB:

```
easting  = origin_osgb.easting  + y
northing = origin_osgb.northing + x
```

Gap cells are a regular 2 km grid, so only the centre is stored — a box mesh
scaled to `cell_size_m` is enough, no tessellation. Burn scars are real
polygons and ship as closed exterior rings (holes dropped: a hole inside a burn
scar does not change "this ground burned").

## Loading it

```python
import sys; sys.path.append('/path/to/repo/unreal')
import load_gap_map
load_gap_map.run()                    # everything
load_gap_map.run(max_items=30)        # quick smoke test
load_gap_map.clear()                  # remove what a previous run spawned
```

Timing on UE 5.7.4: 986 gap cells in 5.3 s, all 2,372 actors in 20.4 s.

Risk is drawn as **height** rather than colour. Colouring thousands of actors
needs a dynamic material instance each, which is slow to build and slower to
render; scaling a box in Z by score gives a readable risk surface with the
default material and no material work.

Re-running is safe. Everything spawns under the `WildfireGapMap` folder with a
`WGM_` label prefix, and `run()` clears exactly those first, so reloads do not
accumulate duplicates.

## Regenerating

```bash
cd pipeline
../.venv/bin/python export_unreal.py --band 15min --burn-years 2019,2022,2025,2026
```

`--band` picks which gap layer to export (5min / 10min / 15min). Bump
`contract_version` in `export_unreal.py` if the shape of the output changes, so
the Unreal side can fail loudly instead of misreading a new format.

## Caveats inherited from the data

- **England only.** The station dataset is England-only, so the gap layer is
  too. Scotland and Wales are absent by construction, not because they have no
  gaps.
- **Isochrones are drive time only.** Real arrival also costs call handling and
  crew turnout — about 3.3 min more for secondary fires (FIRE1001 2025/26). A
  15 min band is really ~18.3 min to arrival, so the gap is the optimistic one.
- Burn scars are EFFIS, minimum mapping unit ~30 ha. Smaller fires are absent.

## Terrain — the geolocated scene

`data/unreal/terrain/` holds an 8 x 8 km area of Saddleworth / Marsden Moor
built from Environment Agency 1 m LIDAR, verified in UE 5.7.4 sitting at world
centre X 74602, Y 34330, Z 377 m — its true OSGB position relative to the
shared origin.

- `heightmap.png` — 16-bit, 4033², for Landscape import (full 1.98 m sampling)
- `terrain.obj` — 513² mesh, ~15.6 m quads, for the scripted import path
- `terrain.json` — bounds, elevation range, exact landscape scales

Landscape import via Python only exposes
`landscape_import_heightmap_from_render_target`, which needs a render target
populated by other means, so the scripted path uses a mesh through
`AssetImportTask`. For full fidelity, import `heightmap.png` manually in
Landscape mode with the scales from `terrain.json`.

### Three things that bite on the mesh path

**Unreal's OBJ importer negates Y** to convert OBJ's right-handed convention to
Unreal's left-handed one. Measured, not assumed: an export landed at Y = -34330
when the file said +34330, X and Z correct. `terrain_to_obj.py` pre-negates so
the asset arrives geolocated rather than mirrored across the north axis — the
failure mode that looks fine, because a mirrored Pennine moor still looks like
a Pennine moor.

**Negating Y reverses triangle winding**, so the winding is reversed to
compensate. Without it every normal points down, Nanite backface-culls the
whole terrain, and you get empty sky with the overlay markers floating in it.

**Nanite is on by default and reports a 1% fallback.** `get_num_triangles(0)`
returned 1,553 for a 524,288-triangle mesh, which looks like catastrophic
decimation and is not — it is the fallback mesh. Do not chase it.
