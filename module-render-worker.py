"""Blender-side assembly and view rendering for module-render.py."""

import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from board_detail import add_board_detail, shared_pcb_surface
from scene_helpers import add_area_light, import_board, setup_views


def component_ref(obj, board, references, tags):
    current = obj
    while current is not None and current != board:
        name = re.sub(r"\.\d{3,}$", "", current.name)
        if name in tags or name in references:
            return name
        current = current.parent
    return None


def organize_board(scene, board, imported, settings):
    identity = settings["id"]
    collections = {}
    group = bpy.data.collections.new(f"{identity} | {settings['label']}")
    scene.collection.children.link(group)
    references = set(re.findall(r'\(property "Reference" "([^"]+)"', Path(settings["file"]).read_text()))
    tags = settings.get("model_tags", {})
    models = {}

    for obj in [board, *sorted(imported, key=lambda obj: obj.name)]:
        match = component_ref(obj, board, references, tags)
        model = tags.get(match)
        ref = model["ref"] if model else match
        if ref and ref not in collections:
            collection = bpy.data.collections.new(f"{identity} | {ref}")
            collection["footprint_ref"] = ref
            group.children.link(collection)
            collections[ref] = collection
        target = collections.get(ref, group)
        if model:
            if match not in models:
                collection = bpy.data.collections.new(model["label"])
                collection["model_key"] = model["key"]
                collection["model_label"] = model["label"]
                collection["footprint_id"] = model["footprint_id"]
                target.children.link(collection)
                models[match] = collection
            target = models[match]
        source = list(obj.users_collection)
        target.objects.link(obj)
        for former in source:
            former.objects.unlink(obj)
    return group, collections


def add_stages(scene, stages, collections):
    default = "Assembled" if "Assembled" in stages else next(reversed(stages))
    for name in [default, *(name for name in stages if name != default)]:
        settings = stages[name]
        layer = scene.view_layers[0] if name == default else scene.view_layers.new(name)
        layer.name = name
        layer.use = name == default
        allowed_boards = set(settings["boards"])
        selections = settings.get("components", {})
        for identity, (group, components) in collections.items():
            board_layer = layer.layer_collection.children[group.name]
            if identity not in allowed_boards:
                board_layer.exclude = True
            elif identity in selections:
                allowed = set(selections[identity])
                missing = allowed - components.keys()
                if missing:
                    raise ValueError(f"{name}, {identity}: no imported component models for {', '.join(sorted(missing))}.")
                for ref, collection in components.items():
                    board_layer.children[collection.name].exclude = ref not in allowed
    if bpy.context.window:
        bpy.context.window.view_layer = scene.view_layers[default]


def build(project):
    bpy.ops.wm.read_homefile(use_empty=True)
    scene = bpy.context.scene
    scene.name = project["name"]
    boards, collections, geometry = [], {}, []
    finish = project.get("finish", "black")
    shared_faces = [] if finish == "black" else None
    images = {}
    for artwork_id, settings in enumerate(project["boards"], start=1):
        board, imported = import_board(
            Path(settings["glb"]), settings["label"], 0, finish,
        )
        board["board_id"] = settings["id"]
        group, components = organize_board(scene, board, imported, settings)
        if "pcb3d" in settings or "detail_dir" in settings:
            joints, image = add_board_detail(board, components, imported, settings, artwork_id, shared_faces)
            imported.update(joints)
            images[artwork_id] = image
        board.location = Vector(settings["offset_mm"]) / 1000
        board.rotation_euler = tuple(map(math.radians, settings["rotation_deg"]))
        collections[settings["id"]] = (group, components)
        boards.append(board)
        geometry.extend(obj for obj in imported if obj.type == "MESH")

    if shared_faces:
        surface = shared_pcb_surface(images)
        for obj, polygons in shared_faces:
            slot = len(obj.data.materials)
            obj.data.materials.append(surface)
            for index in polygons:
                obj.data.polygons[index].material_index = slot

    bpy.context.view_layer.update()
    points = [obj.matrix_world @ Vector(v) for obj in geometry for v in obj.bound_box]
    if not points:
        raise ValueError("No board geometry was imported.")
    target = Vector(((min(axis) + max(axis)) / 2 for axis in zip(*points)))
    pivot = bpy.data.objects.new(f"{project['name']} | Rotate Module", None)
    scene.collection.objects.link(pivot)
    pivot.location = target
    span = max((point - target).length for point in points)
    pivot.empty_display_size = span * .15
    for board in boards:
        board.parent = pivot
        board.location -= target

    width, height = project["resolution"]
    scene.render.resolution_x, scene.render.resolution_y = width, height
    scene.render.resolution_percentage = 100
    scene.render.engine = "CYCLES"
    scene.cycles.device = "GPU"
    scene.cycles.samples = 48
    scene.cycles.use_denoising = True
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"

    world = bpy.data.worlds.new("Studio")
    world.node_tree.nodes["Background"].inputs["Strength"].default_value = .16
    scene.world = world
    lights = (
        ("Key", (-.10, .10, .16), 1.1, .14),
        ("Fill", (.15, -.06, .09), .6, .12),
        ("Edge", (-.06, -.09, -.065), .45, .09),
    )
    lighting_scale = max(.25, span / .065)
    for name, offset, power, size in lights:
        add_area_light(
            scene, name, target, Vector(offset) * lighting_scale,
            power * lighting_scale ** 2, size * lighting_scale,
        )

    setup_views(scene, pivot, points, project["views"], (width, height), project.get("studio_view"))

    add_stages(scene, project["stages"], collections)
    bpy.ops.object.select_all(action="DESELECT")
    pivot.select_set(True)
    bpy.context.view_layer.objects.active = pivot
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D":
                space = area.spaces.active
                space.lock_object = pivot
                space.show_gizmo_object_rotate = True
                space.shading.color_type = "MATERIAL"
                space.region_3d.view_perspective = "CAMERA"
    bpy.ops.wm.save_as_mainfile(filepath=project["output"])


def slugs(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "view"


def render(settings):
    scene = bpy.context.scene
    markers = sorted((m for m in scene.timeline_markers if m.camera), key=lambda m: m.frame)
    views = [(m.name, m.frame, m.camera) for m in markers]
    if not views and scene.camera:
        views = [(scene.camera.name, scene.frame_current, scene.camera)]
    if not views:
        raise ValueError("This Blender scene needs a camera.")
    all_views = {alias: view for view in views for alias in (view[0].casefold(), str(view[1]))}
    renamed_views = {
        "side": "left",
        "right side": "right",
        "front left": "front upper left",
        "front right": "front upper right",
        "rear left": "rear upper left",
        "rear right": "rear upper right",
    }
    for old_name, new_name in renamed_views.items():
        if new_name in all_views:
            all_views.setdefault(old_name, all_views[new_name])
    if settings["views"]:
        requested = [name.casefold() for name in settings["views"]]
        missing = set(requested) - all_views.keys()
        if missing:
            raise ValueError(f"Unknown view(s): {', '.join(sorted(missing))}")
        views = [all_views[key] for key in dict.fromkeys(requested)]
        views = list({(view[0], view[1]): view for view in views}.values())

    available = {layer.name.casefold(): layer for layer in scene.view_layers}
    names = [name.casefold() for name in settings["stages"]]
    if not names:
        names = [bpy.context.view_layer.name.casefold()]
    if "all" in names:
        names = list(available)
    missing = set(names) - available.keys()
    if missing:
        raise ValueError(f"Unknown stage(s): {', '.join(sorted(missing))}")
    stages = [available[name] for name in dict.fromkeys(names)]
    if len({slugs(stage.name) for stage in stages}) != len(stages):
        raise ValueError("The selected stages need distinct names for their export folders.")

    output = Path(settings["output"])
    common_size = [scene.render.resolution_x, scene.render.resolution_y]
    common_percentage = scene.render.resolution_percentage
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    for stage in stages:
        for layer in scene.view_layers:
            layer.use = layer == stage
        if bpy.context.window:
            bpy.context.window.view_layer = stage
        folder = output / slugs(stage.name)
        folder.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".render-", dir=folder) as staging:
            for name, frame, camera in views:
                scene.frame_set(frame)
                scene.camera = camera
                view_size = camera.get("module_render_sizes", {}).get(str(frame), camera.get("module_render_size"))
                requested_size = settings["resolution"] or view_size
                width, height = requested_size or common_size
                scene.render.resolution_x, scene.render.resolution_y = width, height
                scene.render.resolution_percentage = 100 if requested_size else common_percentage
                original_scale = camera.data.ortho_scale if camera.data.type == "ORTHO" else None
                if original_scale is not None and settings["resolution"]:
                    # Keep the same framing when an output-size override changes aspect ratio.
                    expected = view_size or common_size
                    old_frame = [n / max(expected) for n in expected]
                    new_frame = [n / max(width, height) for n in (width, height)]
                    camera.data.ortho_scale *= max(1, *(old / new for old, new in zip(old_frame, new_frame)))
                filename = f"{frame:03d}-{slugs(name)}.png"
                temp = Path(staging) / filename
                scene.render.filepath = str(temp)
                print(f"Rendering {stage.name} / {name}", flush=True)
                bpy.ops.render.render(write_still=True)
                temp.replace(folder / filename)
                if original_scale is not None:
                    camera.data.ortho_scale = original_scale


mode, filename = sys.argv[sys.argv.index("--") + 1:]
{"build": build, "render": render}[mode](json.loads(Path(filename).read_text()))
