"""Load the exported gap map into the Unreal Editor.

Run inside the editor -- from the Python console, or over the UnrealMCPBridge:

    import sys; sys.path.append('/path/to/repo/unreal')
    import load_gap_map; load_gap_map.run()

Reads data/unreal/ produced by pipeline/export_unreal.py. That export has
already projected to OSGB metres, offset to a local origin and mapped the axes
to Unreal's left-handed X=north / Y=east / Z=up, so nothing here does geodesy --
it multiplies by uu_per_metre and spawns.

Only stdlib plus `unreal` is used: the editor's bundled interpreter has no
geopandas, which is exactly why the export is plain JSON with flat arrays.

Design notes
------------
Risk is shown as height. Colouring thousands of actors means a dynamic material
instance each, which is slow to build and slower to render; scaling a box in Z
by score gives an immediately readable risk surface with the default material
and no material work at all.

Re-running is safe: everything is spawned under one folder and into labels with
a known prefix, and `clear()` removes exactly those, so a reload does not
accumulate duplicates.
"""

import json
import os

import unreal

FOLDER = "WildfireGapMap"
PREFIX = "WGM_"

CUBE = "/Engine/BasicShapes/Cube"
CYLINDER = "/Engine/BasicShapes/Cylinder"

# The engine cube is 100 uu across, so scale 1.0 == 1 m at uu_per_metre = 100.
CUBE_BASE_UU = 100.0

STATION_RADIUS_M = 600.0     # visible at national zoom without hiding cells
STATION_HEIGHT_M = 1200.0
GAP_BASE_HEIGHT_M = 200.0    # floor so a score-0 cell is still visible
GAP_MAX_HEIGHT_M = 6000.0    # score 1.0 height


def _data_dir():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), "data", "unreal")


def _load(name):
    path = os.path.join(_data_dir(), name)
    if not os.path.exists(path):
        raise IOError("missing %s -- run pipeline/export_unreal.py first" % path)
    with open(path) as fh:
        return json.load(fh)


def _subsystem():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def clear():
    """Remove anything a previous run spawned. Safe to call on a clean level."""
    removed = 0
    for actor in _subsystem().get_all_level_actors():
        if actor.get_actor_label().startswith(PREFIX):
            _subsystem().destroy_actor(actor)
            removed += 1
    unreal.log("[WGM] cleared %d existing actors" % removed)
    return removed


def _spawn(mesh, label, location, scale):
    actor = _subsystem().spawn_actor_from_object(mesh, location,
                                                 unreal.Rotator(0, 0, 0))
    if actor is None:
        return None
    actor.set_actor_label(label)
    actor.set_actor_scale3d(scale)
    actor.set_folder_path(FOLDER)
    return actor


def run(load_stations=True, load_gap=True, max_items=0):
    """Build the scene. max_items>0 caps each layer, for a quick smoke test."""
    manifest = _load("manifest.json")
    uu = float(manifest["uu_per_metre"])
    unreal.log("[WGM] contract v%s, origin OSGB %s, %s"
               % (manifest["contract_version"], manifest["origin_osgb"],
                  manifest["axis_mapping"]))

    clear()
    cube = unreal.load_asset(CUBE)
    cylinder = unreal.load_asset(CYLINDER)
    if cube is None or cylinder is None:
        raise RuntimeError("could not load the engine basic shapes")

    spawned = 0

    if load_gap:
        gap = _load(manifest["layers"]["gap_cells"]["file"])
        cell_m = float(gap["meta"]["cell_size_m"])
        items = gap["items"][:max_items] if max_items else gap["items"]
        # Slight inset so neighbouring cells read as separate tiles.
        footprint = (cell_m * 0.92 * uu) / CUBE_BASE_UU
        with unreal.ScopedSlowTask(len(items), "Spawning gap cells") as task:
            task.make_dialog(True)
            for i, cell in enumerate(items):
                if task.should_cancel():
                    break
                task.enter_progress_frame(1)
                height_m = (GAP_BASE_HEIGHT_M
                            + cell["score"] * (GAP_MAX_HEIGHT_M - GAP_BASE_HEIGHT_M))
                height_uu = (height_m * uu) / CUBE_BASE_UU
                location = unreal.Vector(cell["x"] * uu, cell["y"] * uu,
                                         height_m * uu / 2.0)
                if _spawn(cube, "%sGap_%04d" % (PREFIX, i), location,
                          unreal.Vector(footprint, footprint, height_uu)):
                    spawned += 1
        unreal.log("[WGM] gap cells: %d (band %s)"
                   % (len(items), gap["meta"].get("band")))

    if load_stations:
        stations = _load(manifest["layers"]["stations"]["file"])
        items = stations["items"][:max_items] if max_items else stations["items"]
        radius = (STATION_RADIUS_M * 2 * uu) / CUBE_BASE_UU
        height = (STATION_HEIGHT_M * uu) / CUBE_BASE_UU
        with unreal.ScopedSlowTask(len(items), "Spawning stations") as task:
            task.make_dialog(True)
            for i, station in enumerate(items):
                if task.should_cancel():
                    break
                task.enter_progress_frame(1)
                location = unreal.Vector(station["x"] * uu, station["y"] * uu,
                                         STATION_HEIGHT_M * uu / 2.0)
                label = "%sStn_%s" % (PREFIX, station["n"].replace(" ", "_"))
                if _spawn(cylinder, label, location,
                          unreal.Vector(radius, radius, height)):
                    spawned += 1
        unreal.log("[WGM] stations: %d" % len(items))

    unreal.log("[WGM] done, %d actors under folder %r" % (spawned, FOLDER))
    return spawned


if __name__ == "__main__":
    run()
