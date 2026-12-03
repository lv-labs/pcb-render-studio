"""Board import, camera, and lighting helpers from the QUANTA prototype."""

import math
import re

import bpy
from mathutils import Matrix, Vector


JACK_METAL_MATERIALS = {
    "PJ398SM": "Thonkiconn jack bushing",
    "KNUT-PJ398SM": "Thonkiconn knurled nut",
}


def import_board(file, name, height_mm, finish="black"):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(file))
    imported = set(bpy.data.objects) - before
    board = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(board)

    for obj in imported:
        if obj.parent is None:
            obj.parent = board

    if finish != "kicad":
        bpy.context.view_layer.update()
        for obj in imported:
            if obj.type != "MESH":
                continue
            mesh_name = re.sub(r"\.\d+$", "", obj.data.name)
            if "_soldermask" in mesh_name:
                apply_finish(obj, (0.006, 0.006, 0.007, 1), 0.72)
            elif mesh_name.endswith("_PCB"):
                apply_finish(obj, (0.012, 0.011, 0.010, 1), 0.68)
                apply_fr4_edges(obj)
            elif "_silkscreen" in mesh_name:
                apply_finish(obj, (0.76, 0.76, 0.76, 1), 0.66)
            elif mesh_name in JACK_METAL_MATERIALS:
                apply_jack_finish(obj, JACK_METAL_MATERIALS[mesh_name])

    board.location.z = height_mm / 1000
    return board, imported


def apply_finish(obj, color, roughness):
    obj.name = obj.data.name
    for material in obj.data.materials:
        material.name = obj.name
        set_material_finish(material, color, roughness)


def set_material_finish(material, color, roughness):
    shader = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
    shader.inputs["Base Color"].default_value = color
    shader.inputs["Alpha"].default_value = 1
    shader.inputs["Metallic"].default_value = 0
    shader.inputs["Specular IOR Level"].default_value = 0.16
    shader.inputs["Roughness"].default_value = roughness
    material.diffuse_color = color


def apply_jack_finish(obj, name):
    if not obj.material_slots:
        return
    # These models assign the bushing and nut to slot 0 and the housing to slot 1.
    slot = obj.material_slots[0]
    source = slot.material
    if not source or not source.node_tree:
        return
    material = bpy.data.materials.get(name)
    if material is None:
        shader = next((node for node in source.node_tree.nodes if node.type == "BSDF_PRINCIPLED"), None)
        if shader is None:
            return
        material = source.copy()
        material.name = name
        material.node_tree.nodes[shader.name].inputs["Roughness"].default_value = 0.5
    slot.link = "OBJECT"
    slot.material = material


def apply_fr4_edges(obj):
    # KiCad exports the board flat in XY, before the assembly rotates it.
    to_world = obj.matrix_world.to_3x3().inverted().transposed()
    edges = [polygon.index for polygon in obj.data.polygons
             if abs((to_world @ polygon.normal).normalized().z) < 0.1]
    if not edges:
        return
    material = bpy.data.materials.get("FR4 edges")
    if material is None:
        material = bpy.data.materials.new("FR4 edges")
        material.use_nodes = True
        set_material_finish(material, (0.031360619, 0.03327556, 0.02173142, 1), 0.99649483)
    if obj.data.users > 1:
        obj.data = obj.data.copy()
    slot = len(obj.data.materials)
    obj.data.materials.append(material)
    for index in edges:
        obj.data.polygons[index].material_index = slot


def view_rotation(direction, roll_degrees):
    back = Vector(direction).normalized()
    up_axis = Vector((0, 1, 0)) if abs(back.y) < .999 else Vector((0, 0, 1))
    right = up_axis.cross(back).normalized()
    up = back.cross(right)
    roll = math.radians(roll_degrees)
    horizontal = math.cos(roll) * right + math.sin(roll) * up
    vertical = -math.sin(roll) * right + math.cos(roll) * up
    return Matrix((horizontal, vertical, back)).transposed()


def setup_views(scene, pivot, points, views, resolution, studio_view=None):
    views = sorted(views, key=lambda view: view["frame"])
    studio_view = studio_view or views[0]
    studio_rotation = view_rotation(studio_view["direction"], studio_view.get("roll_deg", 0))
    relative_points = [point - pivot.location for point in points]
    distance = max(0.30, 2 * max(point.length for point in relative_points))
    collection = bpy.data.collections.new("Saved Views")
    scene.collection.children.link(collection)
    camera = bpy.data.objects.new("Studio Camera", bpy.data.cameras.new("Studio Camera"))
    collection.objects.link(camera)
    camera.rotation_euler = studio_rotation.to_euler()
    camera.location = pivot.location + studio_rotation.col[2] * distance
    camera.data.type = "ORTHO"
    camera.data.clip_start = 0.001

    pivot.rotation_mode = "QUATERNION"
    required_scale = 0
    for view in views:
        frame = view["frame"]
        inverse_view = view_rotation(view["direction"], view.get("roll_deg", 0)).transposed()
        # Rotate the object to give the fixed camera the requested view of it.
        pivot.rotation_quaternion = (studio_rotation @ inverse_view).to_quaternion()
        pivot.keyframe_insert(data_path="rotation_quaternion", frame=frame)
        scene.timeline_markers.new(view["name"], frame=frame).camera = camera

        dimensions = view.get("resolution", resolution)
        horizontal, vertical = (length / max(dimensions) for length in dimensions)
        projected = (inverse_view @ point for point in relative_points)
        view_scale = max(max(abs(p.x) / horizontal, abs(p.y) / vertical) for p in projected)
        required_scale = max(required_scale, view_scale)

    animation = pivot.animation_data
    channels = animation.action.layers[0].strips[0].channelbag(animation.action_slot)
    for curve in channels.fcurves:
        for key in curve.keyframe_points:
            key.interpolation = "CONSTANT"

    sizes = {str(view["frame"]): view["resolution"] for view in views if "resolution" in view}
    if sizes:
        camera["module_render_sizes"] = sizes
    camera.data.ortho_scale = 2.28 * required_scale
    scene.camera = camera
    scene.frame_end = views[-1]["frame"]
    scene.frame_set(views[0]["frame"])


def add_area_light(scene, name, target, offset, power, size):
    light = bpy.data.lights.new(name, "AREA")
    light.energy = power
    light.size = size
    obj = bpy.data.objects.new(name, light)
    scene.collection.objects.link(obj)
    obj.location = target + Vector(offset)
    obj.rotation_euler = (target - obj.location).to_track_quat("-Z", "Y").to_euler()
