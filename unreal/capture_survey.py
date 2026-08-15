"""Fly the planned survey in Unreal and capture RGB + thermal frames.

Run inside the editor:

    import sys; sys.path.append('/path/to/repo/unreal')
    import capture_survey; capture_survey.run()

Reads `data/unreal/patrol_route.json` (terrain-following waypoints in the
shared origin frame) and the textures from `make_sim_textures.py`, then flies a
SceneCapture2D down the route taking a nadir frame at each waypoint.

Capture source is Base Color, deliberately
------------------------------------------
The obvious choice, final LDR colour, runs the frame through exposure,
tonemapping and bloom before you get it. The fuel-state analysis reads
vegetation indices off pixel ratios, so a tonemapper silently rewrites the
measurement -- NGRDI would end up describing Unreal's post-processing rather
than the vegetation. Capturing the Base Color GBuffer returns the texture
values as authored, so the analysis can be validated against known ground
truth before any lighting realism is added on top.

For the same reason the terrain material is unlit-equivalent: the texture goes
straight to Base Color with no lighting response.

Camera FOV comes from the real sensor
-------------------------------------
Horizontal FOV is taken from `drone_profiles.json`, derived from the published
H20T diagonal FOVs: 32.2 deg thermal, 70.5 deg wide. Getting this wrong would
make the ground sample distance wrong, which would make every geolocated
detection wrong.
"""

import json
import os

import unreal

FOLDER = "WildfireGapMap"
CONTENT = "/Game/Wildfire"
PREFIX = "WGM_"


def _repo():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _data(*parts):
    return os.path.join(_repo(), "data", *parts)


def _load(path):
    if not os.path.exists(path):
        raise IOError("missing %s -- run the pipeline first" % path)
    with open(path) as fh:
        return json.load(fh)


# ---------------------------------------------------------------- assets

def import_texture(png_path, name):
    """Import a PNG as a texture asset, returning it."""
    task = unreal.AssetImportTask()
    task.filename = png_path
    task.destination_path = CONTENT
    task.destination_name = name
    task.automated = True
    task.replace_existing = True
    task.save = True
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    asset = unreal.load_asset("%s/%s" % (CONTENT, name))
    if asset is None:
        raise RuntimeError("texture import failed for %s" % png_path)
    # sRGB off for thermal: it encodes a physical quantity linearly, and a
    # gamma curve would bend the temperatures.
    return asset


def make_material(name, texture, srgb=True):
    """Material with the texture wired straight to Base Color."""
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    existing = unreal.load_asset("%s/%s" % (CONTENT, name))
    if existing:
        unreal.EditorAssetLibrary.delete_asset("%s/%s" % (CONTENT, name))
    mat = tools.create_asset(name, CONTENT, unreal.Material,
                             unreal.MaterialFactoryNew())
    sample = unreal.MaterialEditingLibrary.create_material_expression(
        mat, unreal.MaterialExpressionTextureSample, -400, 0)
    sample.texture = texture
    unreal.MaterialEditingLibrary.connect_material_property(
        sample, "RGB", unreal.MaterialProperty.MP_BASE_COLOR)
    unreal.MaterialEditingLibrary.recompile_material(mat)
    unreal.EditorAssetLibrary.save_asset("%s/%s" % (CONTENT, name))
    return mat


# ---------------------------------------------------------------- capture

def run(sensor="thermal", limit=0, out_dir=None):
    route = _load(_data("unreal", "patrol_route.json"))
    tex = _load(_data("unreal", "terrain", "textures", "textures.json"))
    profiles = _load(_data("drone_profiles.json"))

    fp = profiles["footprints"][sensor]
    fov = fp["hfov_deg"]
    if sensor == "thermal":
        width, height = 640, 512
        png = tex["thermal_png"]
    else:
        width, height = 1280, 960
        png = tex["albedo_png"]
    # sRGB OFF for both, so the chain is a pure passthrough.
    #
    # With sRGB on, Unreal converts the texture to linear when sampling, and a
    # Base Color capture writes those linear values into an 8-bit target
    # without re-encoding. The first run came back at mean RGB (28, 19, 17)
    # for ground whose source texture averages around (120, 100, 85) -- a
    # gamma curve's worth of error, silently applied to the exact pixel ratios
    # the vegetation indices are computed from.
    #
    # Treating the stored bytes as linear means captured pixel == source pixel,
    # which is what makes the analysis testable against known ground truth.
    srgb = False

    unreal.log("[WGM] %s: %.1f deg HFOV, %dx%d, swath %.1f m, GSD %.2f cm"
               % (sensor, fov, width, height, fp["swath_m"], fp["gsd_cm"]))

    tex_dir = _data("unreal", "terrain", "textures")
    texture = import_texture(os.path.join(tex_dir, png),
                             "T_%s" % sensor.capitalize())
    texture.set_editor_property("srgb", srgb)
    # Uncompressed: DXT would quantise the colour ratios the indices read.
    texture.set_editor_property(
        "compression_settings",
        unreal.TextureCompressionSettings.TC_VECTOR_DISPLACEMENTMAP)
    unreal.EditorAssetLibrary.save_loaded_asset(texture)

    material = make_material("M_Terrain_%s" % sensor, texture, srgb)

    subsystem = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    terrain = None
    for actor in subsystem.get_all_level_actors():
        if actor.get_actor_label().startswith(PREFIX + "Terrain"):
            terrain = actor
            break
    if terrain is None:
        raise RuntimeError("no terrain actor -- run load_gap_map/terrain first")
    comp = terrain.get_component_by_class(unreal.StaticMeshComponent)
    comp.set_material(0, material)
    unreal.log("[WGM] applied %s to the terrain" % material.get_name())

    # Render target and capture actor.
    world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem
                                        ).get_editor_world()
    target = unreal.RenderingLibrary.create_render_target2d(
        world, width, height, unreal.TextureRenderTargetFormat.RTF_RGBA8)

    for actor in subsystem.get_all_level_actors():
        if actor.get_actor_label().startswith(PREFIX + "Cam"):
            subsystem.destroy_actor(actor)
    cam = subsystem.spawn_actor_from_class(
        unreal.SceneCapture2D, unreal.Vector(0, 0, 0), unreal.Rotator(0, 0, 0))
    cam.set_actor_label(PREFIX + "Cam")
    cam.set_folder_path(FOLDER)
    cc = cam.capture_component2d
    cc.texture_target = target
    cc.fov_angle = fov
    # Base Color, not final colour: see the module docstring.
    cc.capture_source = unreal.SceneCaptureSource.SCS_BASE_COLOR
    cc.set_editor_property("capture_every_frame", False)
    cc.set_editor_property("capture_on_movement", False)

    out_dir = out_dir or os.path.join(_repo(), "data", "capture", sensor)
    os.makedirs(out_dir, exist_ok=True)

    waypoints = route["waypoints"]
    if limit:
        waypoints = waypoints[:limit]
    origin = route["origin_osgb"]
    frames = []

    with unreal.ScopedSlowTask(len(waypoints), "Capturing survey") as task:
        task.make_dialog(True)
        for i, wp in enumerate(waypoints):
            if task.should_cancel():
                break
            task.enter_progress_frame(1)
            cam.set_actor_location_and_rotation(
                unreal.Vector(wp["x"] * 100.0, wp["y"] * 100.0,
                              wp["z"] * 100.0),
                unreal.Rotator(0.0, -90.0, 0.0), False, False)
            cc.capture_scene()
            name = "%s_%04d" % (sensor, i)
            unreal.RenderingLibrary.export_render_target(
                world, target, out_dir, name + ".png")
            agl = wp["z"] - wp["ground_z"]
            frames.append({
                "index": i, "file": name + ".png",
                "easting": round(origin["easting"] + wp["y"], 2),
                "northing": round(origin["northing"] + wp["x"], 2),
                "altitude_m": wp["z"], "ground_m": wp["ground_z"],
                "agl_m": round(agl, 2), "t_s": wp["t_s"],
                "swath_m": fp["swath_m"] * (agl / fp["altitude_m"]),
            })

    manifest = {
        "sensor": sensor,
        "camera": {"hfov_deg": fov, "width_px": width, "height_px": height,
                   "capture_source": "SCS_BASE_COLOR",
                   "why": "final colour would apply tonemapping and exposure, "
                          "which would rewrite the vegetation indices"},
        "footprint_at_nominal_agl": fp,
        "texture": tex,
        "origin_osgb": origin,
        "frames": frames,
    }
    with open(os.path.join(out_dir, "frames.json"), "w") as fh:
        json.dump(manifest, fh, indent=1)
    unreal.log("[WGM] captured %d %s frames to %s" % (len(frames), sensor, out_dir))
    return len(frames)


def run_all(limit=0):
    return {s: run(s, limit=limit) for s in ("wide", "thermal")}
