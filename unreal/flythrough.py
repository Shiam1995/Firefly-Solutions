"""Cinematic flythrough of the geolocated scene, for recording.

    import sys; sys.path.append('/path/to/repo/unreal')
    import flythrough; flythrough.setup(); flythrough.start()

Animation runs on a slate post-tick callback rather than by stepping the camera
from outside. Driving it over the bridge would set one pose per round trip,
which gives visibly stepped motion at a few frames a second; a tick callback
interpolates every frame the editor draws, so the result is smooth and can be
screen-recorded in real time.

Shot list, all in real geolocated space over Saddleworth Moor:

    0-9 s    high orbit, the 8 x 8 km LIDAR terrain in context
    9-15 s   descend toward the drone hub, sited on the lowest ground
   15-42 s   fly the planned survey at 120 m AGL, following the terrain
   42-50 s   climb away, coverage visible below

The survey leg follows the actual waypoints from `patrol_planner.py`, so the
lawnmower you see is the sortie the endurance model allows -- ten strips, not
the thirty-seven the cell needs.
"""

import json
import math
import os
import time

import unreal

FOLDER = "WildfireGapMap"
CONTENT = "/Game/Wildfire"
PREFIX = "WGM_"

ORBIT_S = 9.0
DESCEND_S = 6.0
SURVEY_S = 27.0
CLIMB_S = 8.0
TOTAL_S = ORBIT_S + DESCEND_S + SURVEY_S + CLIMB_S

_handle = None
_state = {}


def _repo():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load(*parts):
    with open(os.path.join(_repo(), "data", *parts)) as fh:
        return json.load(fh)


def _subsystem():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def _editor():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)


# ------------------------------------------------------------------ scene

def setup(textured=True):
    """Terrain in place, real imagery on it, route and hub marked."""
    sub = _subsystem()

    terrain = None
    for actor in sub.get_all_level_actors():
        if actor.get_actor_label().startswith(PREFIX + "Terrain"):
            terrain = actor
    if terrain is None:
        mesh = unreal.load_asset(CONTENT + "/terrain")
        if mesh is None:
            raise RuntimeError("no terrain asset -- import terrain.obj first")
        terrain = sub.spawn_actor_from_object(mesh, unreal.Vector(0, 0, 0),
                                              unreal.Rotator(0, 0, 0))
        terrain.set_actor_label(PREFIX + "Terrain_Saddleworth")
        terrain.set_actor_scale3d(unreal.Vector(100, 100, 100))
        terrain.set_folder_path(FOLDER)
        unreal.log("[WGM] spawned terrain")

    if textured:
        tex_meta = _load("unreal", "terrain", "textures", "textures.json")
        png = os.path.join(_repo(), "data", "unreal", "terrain", "textures",
                           tex_meta["albedo_png"])
        task = unreal.AssetImportTask()
        task.filename = png
        task.destination_path = CONTENT
        task.destination_name = "T_Albedo_Vis"
        task.automated = True
        task.replace_existing = True
        task.save = True
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        texture = unreal.load_asset(CONTENT + "/T_Albedo_Vis")

        # sRGB ON here, unlike the analysis path. This material is for looking
        # at, not measuring, so it should be gamma-correct on screen.
        texture.set_editor_property("srgb", True)

        name = "M_Terrain_Vis"
        if unreal.load_asset(CONTENT + "/" + name):
            unreal.EditorAssetLibrary.delete_asset(CONTENT + "/" + name)
        mat = unreal.AssetToolsHelpers.get_asset_tools().create_asset(
            name, CONTENT, unreal.Material, unreal.MaterialFactoryNew())
        sample = unreal.MaterialEditingLibrary.create_material_expression(
            mat, unreal.MaterialExpressionTextureSample, -400, 0)
        sample.texture = texture
        unreal.MaterialEditingLibrary.connect_material_property(
            sample, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
        rough = unreal.MaterialEditingLibrary.create_material_expression(
            mat, unreal.MaterialExpressionConstant, -400, 250)
        rough.r = 0.92          # moorland is not shiny
        unreal.MaterialEditingLibrary.connect_material_property(
            rough, "", unreal.MaterialProperty.MP_ROUGHNESS)
        unreal.MaterialEditingLibrary.recompile_material(mat)

        comp = terrain.get_component_by_class(unreal.StaticMeshComponent)
        comp.set_material(0, mat)
        unreal.log("[WGM] applied real Sentinel-2 imagery to the terrain")

    _mark_route()
    return terrain


def _mark_route():
    """Hub and waypoint markers, so the flight path reads on screen."""
    sub = _subsystem()
    for actor in sub.get_all_level_actors():
        if actor.get_actor_label().startswith(PREFIX + "Route"):
            sub.destroy_actor(actor)

    route = _load("unreal", "patrol_route.json")
    cyl = unreal.load_asset("/Engine/BasicShapes/Cylinder")

    hub = route["hub"]
    a = sub.spawn_actor_from_object(
        cyl, unreal.Vector(hub["x"] * 100, hub["y"] * 100,
                           (hub["z"] + 60) * 100), unreal.Rotator(0, 0, 0))
    a.set_actor_label(PREFIX + "Route_Hub")
    a.set_actor_scale3d(unreal.Vector(3.0, 3.0, 1.2))
    a.set_folder_path(FOLDER)

    # A marker every few waypoints; one per waypoint is visual noise.
    for i, wp in enumerate(route["waypoints"]):
        if i % 2:
            continue
        m = sub.spawn_actor_from_object(
            cyl, unreal.Vector(wp["x"] * 100, wp["y"] * 100, wp["z"] * 100),
            unreal.Rotator(0, 0, 0))
        m.set_actor_label(PREFIX + "Route_WP_%03d" % i)
        m.set_actor_scale3d(unreal.Vector(1.2, 1.2, 0.3))
        m.set_folder_path(FOLDER)
    unreal.log("[WGM] marked hub and %d waypoints"
               % (len(route["waypoints"]) // 2))


# --------------------------------------------------------------- animation

def _lerp(a, b, t):
    return a + (b - a) * t


def _ease(t):
    """Smoothstep, so the camera does not start and stop abruptly."""
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)


def _path_point(route, u):
    """Position along the waypoint polyline, u in 0..1."""
    wps = route["waypoints"]
    if len(wps) < 2:
        w = wps[0]
        return w["x"], w["y"], w["z"]
    span = (len(wps) - 1) * max(0.0, min(0.999999, u))
    i = int(span)
    f = span - i
    a, b = wps[i], wps[i + 1]
    return (_lerp(a["x"], b["x"], f), _lerp(a["y"], b["y"], f),
            _lerp(a["z"], b["z"], f))


def _tick(_delta):
    now = time.time() - _state["t0"]
    route = _state["route"]
    cx, cy, cz = _state["centre"]
    editor = _editor()

    if now >= TOTAL_S:
        stop()
        return

    if now < ORBIT_S:
        # High orbit around the whole 8 km block.
        t = now / ORBIT_S
        ang = math.radians(200 + 70 * t)
        r = 9000.0
        loc = unreal.Vector((cx + r * math.cos(ang)) * 100,
                            (cy + r * math.sin(ang)) * 100,
                            (cz + 4200) * 100)
        yaw = math.degrees(math.atan2(cy - loc.y / 100, cx - loc.x / 100))
        editor.set_level_viewport_camera_info(loc, unreal.Rotator(0, -26, yaw))
        return

    if now < ORBIT_S + DESCEND_S:
        # Swoop down to the hub.
        t = _ease((now - ORBIT_S) / DESCEND_S)
        hub = route["hub"]
        ang = math.radians(270)
        r = _lerp(9000.0, 900.0, t)
        alt = _lerp(cz + 4200, hub["z"] + 320, t)
        tx = _lerp(cx, hub["x"], t)
        ty = _lerp(cy, hub["y"], t)
        loc = unreal.Vector((tx + r * math.cos(ang)) * 100,
                            (ty + r * math.sin(ang)) * 100, alt * 100)
        yaw = math.degrees(math.atan2(ty - loc.y / 100, tx - loc.x / 100))
        pitch = _lerp(-26, -18, t)
        editor.set_level_viewport_camera_info(loc, unreal.Rotator(0, pitch, yaw))
        return

    if now < ORBIT_S + DESCEND_S + SURVEY_S:
        # Chase the aircraft down the lawnmower.
        u = (now - ORBIT_S - DESCEND_S) / SURVEY_S
        x, y, z = _path_point(route, u)
        ahead = _path_point(route, min(u + 0.02, 1.0))
        back = 420.0
        dx, dy = ahead[0] - x, ahead[1] - y
        norm = math.hypot(dx, dy) or 1.0
        loc = unreal.Vector((x - dx / norm * back) * 100,
                            (y - dy / norm * back) * 100,
                            (z + 260) * 100)
        yaw = math.degrees(math.atan2(dy, dx))
        editor.set_level_viewport_camera_info(loc, unreal.Rotator(0, -22, yaw))
        return

    # Climb away, showing what one sortie actually covered.
    t = _ease((now - ORBIT_S - DESCEND_S - SURVEY_S) / CLIMB_S)
    x, y, z = _path_point(route, 1.0)
    loc = unreal.Vector((_lerp(x, cx, t) - _lerp(420, 5200, t)) * 100,
                        _lerp(y, cy, t) * 100,
                        _lerp(z + 260, cz + 3400, t) * 100)
    editor.set_level_viewport_camera_info(
        loc, unreal.Rotator(0, _lerp(-22, -34, t), 0))


def start():
    global _handle
    stop()
    route = _load("unreal", "patrol_route.json")
    terrain = _load("unreal", "terrain", "terrain.json")
    origin = _load("unreal", "manifest.json")["origin_osgb"]
    b = terrain["bounds_osgb"]
    centre = ((b["north_min"] + b["north_max"]) / 2 - origin["northing"],
              (b["east_min"] + b["east_max"]) / 2 - origin["easting"],
              terrain["elevation_m"]["mid"])
    _state.update({"t0": time.time(), "route": route, "centre": centre})
    _handle = unreal.register_slate_post_tick_callback(_tick)
    unreal.log("[WGM] flythrough started, %.0f s" % TOTAL_S)
    return TOTAL_S


def stop():
    global _handle
    if _handle is not None:
        unreal.unregister_slate_post_tick_callback(_handle)
        _handle = None
        unreal.log("[WGM] flythrough stopped")


# ----------------------------------------------------------------- recording

"""Frame recording.

Screen-recording the editor window is not possible on this machine: launching
without -unattended makes the editor present to a real swapchain, and that
segfaults inside the NVIDIA Vulkan driver --

    libnvidia-glcore.so.595.84
    -> FVulkanSwapChain::AcquireImageIndex
    -> FVulkanViewport::Present    SIGSEGV reading 0x5d

Running with -unattended avoids the swapchain entirely and is rock solid, so
frames are rendered with take_high_res_screenshot instead and encoded to video
afterwards. The result is a clean render rather than a screen capture of the
UI, which is the better artefact anyway.

Screenshots are async, so the camera is advanced and a shot requested from a
tick callback -- one request per tick, letting each complete between frames.
"""

_rec = {}


def record(frames=240, out_dir=None, width=1280, height=720):
    """Render the flythrough to numbered PNGs. Poll `recording_done()`."""
    global _handle
    stop()
    out_dir = out_dir or os.path.join(_repo(), "data", "flythrough")
    os.makedirs(out_dir, exist_ok=True)
    for old in os.listdir(out_dir):
        if old.endswith(".png"):
            os.remove(os.path.join(out_dir, old))

    route = _load("unreal", "patrol_route.json")
    terrain = _load("unreal", "terrain", "terrain.json")
    origin = _load("unreal", "manifest.json")["origin_osgb"]
    b = terrain["bounds_osgb"]
    centre = ((b["north_min"] + b["north_max"]) / 2 - origin["northing"],
              (b["east_min"] + b["east_max"]) / 2 - origin["easting"],
              terrain["elevation_m"]["mid"])

    _rec.clear()
    _rec.update({"i": 0, "n": frames, "dir": out_dir, "w": width, "h": height,
                 "route": route, "centre": centre, "done": False, "wait": 0})
    _state.update({"route": route, "centre": centre})
    _handle = unreal.register_slate_post_tick_callback(_record_tick)
    unreal.log("[WGM] recording %d frames to %s" % (frames, out_dir))
    return frames


def _record_tick(_delta):
    if _rec.get("done"):
        return
    i = _rec["i"]

    # Throttle to the screenshot rate. take_high_res_screenshot is async and
    # completes slower than the editor ticks: firing one per tick requested 24
    # and wrote 12, silently dropping half the flythrough. Wait for the
    # previous frame to appear on disk before asking for the next.
    if i > 0:
        prev = os.path.join(_rec["dir"], "f_%05d.png" % (i - 1))
        if not os.path.exists(prev):
            _rec["wait"] = _rec.get("wait", 0) + 1
            if _rec["wait"] < 600:          # ~a minute of grace, then give up
                return
            unreal.log_warning("[WGM] frame %d never landed, continuing" % (i - 1))
        _rec["wait"] = 0
    if i >= _rec["n"]:
        _rec["done"] = True
        stop()
        unreal.log("[WGM] recording finished, %d frames" % i)
        return

    # Drive the same shot list, but on frame index rather than wall clock, so
    # the render rate does not change the camera move.
    _state["t0"] = time.time() - (i / float(_rec["n"])) * TOTAL_S
    _pose(i / float(_rec["n"]))

    path = os.path.join(_rec["dir"], "f_%05d.png" % i)
    unreal.AutomationLibrary.take_high_res_screenshot(_rec["w"], _rec["h"], path)
    _rec["i"] = i + 1


def _pose(u):
    """Camera pose at normalised time u, matching the live flythrough."""
    now = u * TOTAL_S
    route = _state["route"]
    cx, cy, cz = _state["centre"]
    editor = _editor()

    if now < ORBIT_S:
        t = now / ORBIT_S
        ang = math.radians(200 + 70 * t)
        r = 9000.0
        loc = unreal.Vector((cx + r * math.cos(ang)) * 100,
                            (cy + r * math.sin(ang)) * 100, (cz + 4200) * 100)
        yaw = math.degrees(math.atan2(cy - loc.y / 100, cx - loc.x / 100))
        editor.set_level_viewport_camera_info(loc, unreal.Rotator(0, -26, yaw))
    elif now < ORBIT_S + DESCEND_S:
        t = _ease((now - ORBIT_S) / DESCEND_S)
        hub = route["hub"]
        ang = math.radians(270)
        r = _lerp(9000.0, 900.0, t)
        alt = _lerp(cz + 4200, hub["z"] + 320, t)
        tx, ty = _lerp(cx, hub["x"], t), _lerp(cy, hub["y"], t)
        loc = unreal.Vector((tx + r * math.cos(ang)) * 100,
                            (ty + r * math.sin(ang)) * 100, alt * 100)
        yaw = math.degrees(math.atan2(ty - loc.y / 100, tx - loc.x / 100))
        editor.set_level_viewport_camera_info(
            loc, unreal.Rotator(0, _lerp(-26, -18, t), yaw))
    elif now < ORBIT_S + DESCEND_S + SURVEY_S:
        p = (now - ORBIT_S - DESCEND_S) / SURVEY_S
        x, y, z = _path_point(route, p)
        ahead = _path_point(route, min(p + 0.02, 1.0))
        dx, dy = ahead[0] - x, ahead[1] - y
        norm = math.hypot(dx, dy) or 1.0
        loc = unreal.Vector((x - dx / norm * 420) * 100,
                            (y - dy / norm * 420) * 100, (z + 260) * 100)
        editor.set_level_viewport_camera_info(
            loc, unreal.Rotator(0, -22, math.degrees(math.atan2(dy, dx))))
    else:
        t = _ease((now - ORBIT_S - DESCEND_S - SURVEY_S) / CLIMB_S)
        x, y, z = _path_point(route, 1.0)
        loc = unreal.Vector((_lerp(x, cx, t) - _lerp(420, 5200, t)) * 100,
                            _lerp(y, cy, t) * 100,
                            _lerp(z + 260, cz + 3400, t) * 100)
        editor.set_level_viewport_camera_info(
            loc, unreal.Rotator(0, _lerp(-22, -34, t), 0))


def recording_done():
    d = _rec.get("dir")
    n = len([f for f in os.listdir(d) if f.endswith(".png")]) if d else 0
    return {"done": bool(_rec.get("done")), "requested": _rec.get("i", 0),
            "written": n, "target": _rec.get("n", 0)}
