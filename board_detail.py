"""Apply copper artwork and solder to a KiCad GLB."""

from collections import Counter
from importlib import import_module
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZipFile

import addon_utils
import bpy
from mathutils import Vector
import numpy as np

MM_TO_M = 0.001
COPPER_DPI = 1016
# The exporter adds 1 mm on each side of KiCad's outline bounding box.
ARTWORK_MARGIN_MM = 1.0
OUTLINE_TOLERANCE_MM = 0.4
UV_NAME = "PCB copper artwork"
ARTWORK_ID = "pcb_artwork_id"


def pcb3d_importer():
    module = next(
        (item for item in addon_utils.modules()
         if item.__name__.rsplit(".", 1)[-1] == "pcb3d_importer"),
        None,
    )
    if module is None:
        raise ValueError("Install the PCB 3D Importer extension in this Blender profile.")
    name = module.__name__
    if not addon_utils.check(name)[1] and addon_utils.enable(name) is None:
        raise ValueError("Could not enable PCB 3D Importer. Check the extension and its wheels.")
    return import_module(name + ".importer").PCB2BLENDER_OT_import_pcb3d


def read_toml(archive, name):
    try:
        return tomllib.loads(archive.read(name).decode("utf-8"))
    except KeyError as error:
        raise ValueError(f"{archive.filename} is missing {name}. Re-export with pcb2blender 2.17.6.") from error


def kicad_xy(point, origin):
    return (point.x / MM_TO_M + origin[0], origin[1] - point.y / MM_TO_M)


def board_bounds(obj, to_board):
    transform = to_board @ obj.matrix_world
    points = [transform @ Vector(corner) for corner in obj.bound_box]
    return tuple((min(axis), max(axis)) for axis in zip(*points))


def check_registration(body, to_board, origin, top_left, size, thickness):
    (xmin, xmax), (ymin, ymax), (zmin, zmax) = board_bounds(body, to_board)
    xy_min = kicad_xy(Vector((xmin, ymax, 0)), origin)
    xy_max = kicad_xy(Vector((xmax, ymin, 0)), origin)
    differences = [
        edge - (art + margin)
        for edge, art, margin in zip(
            (*xy_min, *xy_max),
            (*top_left, *(start + width for start, width in zip(top_left, size))),
            (ARTWORK_MARGIN_MM, ARTWORK_MARGIN_MM, -ARTWORK_MARGIN_MM, -ARTWORK_MARGIN_MM),
        )
    ]
    if max(map(abs, differences)) > OUTLINE_TOLERANCE_MM:
        raise ValueError(
            "GLB outline and copper plot bounds do not match. Check that both inputs came from "
            f"the same board revision and that origin_mm is correct (edge errors {differences} mm)."
        )
    if abs((zmax - zmin) / MM_TO_M - thickness) > OUTLINE_TOLERANCE_MM:
        raise ValueError("The GLB and solder metadata board thicknesses do not match.")
    return zmin + thickness * MM_TO_M / 2


def load_detail(settings):
    if "detail_dir" in settings:
        directory = Path(settings["detail_dir"])
        data = json.loads((directory / "detail.json").read_text(encoding="utf-8"))
        artwork = [(directory / f"{side}_Cu.svg").read_bytes() for side in ("F", "B")]
        return data, artwork
    with ZipFile(settings["pcb3d"]) as archive:
        pads = [
            read_toml(archive, name) | {"name": Path(name).stem}
            for name in sorted(archive.namelist())
            if name.startswith("pads/") and name.endswith(".toml")
        ]
        data = {
            "bounds": read_toml(archive, "layers/bounds.toml"),
            "thickness_mm": read_toml(archive, "layers/stackup.toml")["thickness_mm"],
            "pads": pads,
        }
        try:
            artwork = [archive.read(f"layers/{side}_Cu.svg") for side in ("F", "B")]
        except KeyError as error:
            raise ValueError(f"{archive.filename} is missing front or rear copper artwork.") from error
        return data, artwork


def copper_image(artwork, importer, label):
    from PIL import Image, ImageOps

    with TemporaryDirectory(prefix="pcb-copper-") as directory:
        work = Path(directory)
        sides = []
        for side, contents in zip(("F", "B"), artwork):
            svg = work / f"{side}_Cu.svg"
            svg.write_bytes(contents)
            sides.append(ImageOps.invert(importer.svg2img(svg, COPPER_DPI).getchannel(0)))
        front, rear = sides
        png = work / "copper.png"
        Image.merge("RGB", (front, rear, Image.new("L", front.size))).save(png)
        image = bpy.data.images.load(str(png))
        image.name = f"{label} copper artwork"
        image.colorspace_settings.name = "Non-Color"
        image.pack()
        image.filepath = ""
    return image


def artwork_faces(obj, to_board, sides):
    transform = to_board @ obj.matrix_world
    matrix = transform.to_3x3().inverted().transposed()
    zmin, zmax = board_bounds(obj, to_board)[2]
    faces = {}
    for polygon in obj.data.polygons:
        z = (matrix @ polygon.normal).normalized().z
        if abs(z) < 0.9:
            continue
        side, surface_z = ("front", zmax) if z > 0 else ("rear", zmin)
        if side in sides and abs((transform @ polygon.center).z - surface_z) < 0.00002:
            faces.setdefault((side, polygon.material_index), []).append(polygon.index)
    return faces


def shared_pcb_surface(images):
    material = bpy.data.materials.new("PCB surface")
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()

    selector = tree.nodes.new("ShaderNodeAttribute")
    selector.attribute_name = ARTWORK_ID
    selector.label = "Signed board artwork ID"
    selector.location = (-1200, 160)
    board_id = tree.nodes.new("ShaderNodeMath")
    board_id.operation = "ABSOLUTE"
    board_id.location = (-980, 160)
    tree.links.new(selector.outputs["Fac"], board_id.inputs[0])
    uv = tree.nodes.new("ShaderNodeUVMap")
    uv.uv_map = UV_NAME
    uv.location = (-1200, -80)

    combined = None
    for row, (identity, image) in enumerate(images.items()):
        height = -320 * row - 160
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "EXTEND"
        texture.location = (-980, height)
        tree.links.new(uv.outputs["UV"], texture.inputs["Vector"])
        match = tree.nodes.new("ShaderNodeMath")
        match.operation = "COMPARE"
        match.inputs[1].default_value = identity
        match.inputs[2].default_value = 0.25
        match.location = (-700, height)
        tree.links.new(board_id.outputs[0], match.inputs[0])
        selected = tree.nodes.new("ShaderNodeVectorMath")
        selected.operation = "SCALE"
        selected.location = (-500, height)
        tree.links.new(texture.outputs["Color"], selected.inputs[0])
        tree.links.new(match.outputs[0], selected.inputs["Scale"])
        if combined is None:
            combined = selected.outputs["Vector"]
        else:
            add = tree.nodes.new("ShaderNodeVectorMath")
            add.operation = "ADD"
            add.location = (-300, height)
            tree.links.new(combined, add.inputs[0])
            tree.links.new(selected.outputs["Vector"], add.inputs[1])
            combined = add.outputs["Vector"]

    channels = tree.nodes.new("ShaderNodeSeparateXYZ")
    channels.location = (-80, -220)
    tree.links.new(combined, channels.inputs[0])
    rear = tree.nodes.new("ShaderNodeMath")
    rear.operation = "LESS_THAN"
    rear.inputs[1].default_value = 0
    rear.location = (-80, 0)
    tree.links.new(selector.outputs["Fac"], rear.inputs[0])
    copper = tree.nodes.new("ShaderNodeMixRGB")
    copper.label = "Front or rear copper pattern"
    copper.location = (140, -180)
    tree.links.new(rear.outputs[0], copper.inputs[0])
    tree.links.new(channels.outputs["X"], copper.inputs[1])
    tree.links.new(channels.outputs["Y"], copper.inputs[2])

    mix = tree.nodes.new("ShaderNodeMixShader")
    mix.location = (710, 220)
    tree.links.new(copper.outputs[0], mix.inputs[0])
    for index, (name, color) in enumerate((
        ("Solder Mask", (0.0069876518, 0.0069876518, 0.0069876518, 1)),
        ("Copper Traces", (0.003201758, 0.003201758, 0.003201758, 1)),
    ), start=1):
        shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
        shader.name = shader.label = name
        shader.location = (420, 860 - 600 * index)
        shader.inputs["Base Color"].default_value = color
        shader.inputs["Roughness"].default_value = 0.72
        shader.inputs["Specular IOR Level"].default_value = 0.16
        tree.links.new(shader.outputs[0], mix.inputs[index])
    output = tree.nodes.new("ShaderNodeOutputMaterial")
    output.location = (920, 220)
    tree.links.new(mix.outputs[0], output.inputs["Surface"])
    return material


def apply_artwork(mask, image, to_board, origin, top_left, size, sides, artwork_id, shared_faces):
    faces = artwork_faces(mask, to_board, sides)
    if not faces:
        return set()
    transform = to_board @ mask.matrix_world
    mask.data = mask.data.copy()
    uv_layer = mask.data.uv_layers.new(name=UV_NAME)
    coordinates = []
    for vertex in mask.data.vertices:
        x, y = kicad_xy(transform @ vertex.co, origin)
        coordinates.append(((x - top_left[0]) / size[0], 1.0 - (y - top_left[1]) / size[1]))
    indices = [loop.vertex_index for loop in mask.data.loops]
    uv_layer.uv.foreach_set("vector", np.asarray(coordinates, dtype=np.float32)[indices].ravel())

    if shared_faces is not None:
        attribute = mask.data.attributes.new(ARTWORK_ID, "FLOAT", "FACE")
        values = np.zeros(len(mask.data.polygons), dtype=np.float32)
        for (side, _), polygons in faces.items():
            values[polygons] = artwork_id if side == "front" else -artwork_id
        attribute.data.foreach_set("value", values)
        shared_faces.append((mask, np.flatnonzero(values)))
        return {side for side, _ in faces}

    for (side, index), polygons in faces.items():
        channel = "Red" if side == "front" else "Green"
        material = mask.data.materials[index].copy()
        mask.data.materials.append(material)
        material.name = f"{mask.name} with copper artwork ({side})"
        slot = len(mask.data.materials) - 1
        for polygon in polygons:
            mask.data.polygons[polygon].material_index = slot
        tree = material.node_tree
        shader = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
        base = tuple(shader.inputs["Base Color"].default_value)
        coord = tree.nodes.new("ShaderNodeUVMap")
        coord.uv_map = UV_NAME
        coord.location = (-800, 0)
        texture = tree.nodes.new("ShaderNodeTexImage")
        texture.image = image
        texture.extension = "EXTEND"
        texture.location = (-600, 0)
        separate = tree.nodes.new("ShaderNodeSeparateColor")
        separate.location = (-330, 0)
        mix = tree.nodes.new("ShaderNodeMixRGB")
        mix.label = "Solder mask and copper artwork colors"
        mix.location = (-160, 0)
        mix.inputs[1].default_value = base
        mix.inputs[2].default_value = (
            base[0] + 0.018, base[1] + 0.016, base[2] + 0.014, base[3],
        )
        tree.links.new(coord.outputs["UV"], texture.inputs["Vector"])
        tree.links.new(texture.outputs["Color"], separate.inputs["Color"])
        tree.links.new(separate.outputs[channel], mix.inputs["Fac"])
        tree.links.new(mix.outputs["Color"], shader.inputs["Base Color"])
    return {side for side, _ in faces}


def solder_parameters(pad):
    shape = pad["shape"]
    size = tuple(pad["size"])
    if shape == "CIRCLE":
        size = (size[0], size[0])
    roundness = {
        "RECT": 0.0, "CIRCLE": 1.0, "OVAL": 1.0,
        "ROUNDRECT": min(1.0, pad["roundness"] * 2.0),
    }.get(shape)
    hole = pad["drill_shape"]
    if roundness is None or hole not in ("CIRCULAR", "OVAL"):
        return None
    return pad["pad_type"], size, roundness, hole, tuple(pad["drill_size"])


def make_solder_material(label):
    material = bpy.data.materials.new(f"{label} satin silver solder")
    color = (0.46, 0.47, 0.49, 1.0)
    material.diffuse_color = color
    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    shader.inputs["Base Color"].default_value = color
    shader.inputs["Metallic"].default_value = 0.35
    shader.inputs["Roughness"].default_value = 0.48
    shader.inputs["Specular IOR Level"].default_value = 0.24
    return material


def add_solder(pads, board, components, origin, midplane, thickness, mode):
    aliases = {
        re.sub(r"[^\w]+", "_", reference): collection
        for reference, collection in components.items()
    }
    suffixes = sorted(aliases, key=len, reverse=True)
    templates, joints = {}, set()
    skipped = Counter()
    material = make_solder_material(board.name)
    for pad in pads:
        stem = pad["name"]
        if "reference" in pad:
            collection = components.get(pad["reference"])
        else:
            prefix, _, _ = stem.rsplit("_", 2)
            ref = next((ref for ref in suffixes if prefix.endswith(f"_{ref}")), None)
            collection = aliases.get(ref)
        if collection is None:
            skipped["no fitted GLB model"] += 1
            continue
        pad_type = pad["pad_type"]
        if not pad["has_model"] or not pad["is_tht_or_smd"]:
            continue
        if pad["fab_type"] not in {"NONE", "BGA", "CASTELLATED"}:
            continue
        if pad_type != "THT" and not (mode == "smart" and pad_type == "SMD" and pad["has_paste"]):
            continue
        parameters = solder_parameters(pad)
        if parameters is None:
            skipped["unsupported pad or drill shape"] += 1
            continue
        if parameters not in templates:
            _, size, roundness, hole, drill = parameters
            status = bpy.ops.pcb2blender.solder_joint_add(
                pad_type=pad_type, pad_shape="RECTANGULAR", pad_size=size, roundness=roundness,
                hole_shape=hole, hole_size=drill, pcb_thickness=thickness, reuse_material=True,
            )
            if status != {"FINISHED"}:
                raise ValueError(f"Could not generate solder for {stem}: {status}")
            template = bpy.context.object
            template.data.materials[0] = material
            for modifier in list(template.modifiers):
                if modifier.type == "DISPLACE":
                    template.modifiers.remove(modifier)
            templates[parameters] = template
        joint = templates[parameters].copy()
        joint.name = f"SOLDER_{stem}"
        joint.parent = board
        x, y = pad["position"]
        joint.location = ((x - origin[0]) * MM_TO_M, (origin[1] - y) * MM_TO_M, midplane)
        joint.rotation_euler.z = pad["rotation"]
        joint.scale.z = 1.0 if pad["is_flipped"] ^ (pad_type == "SMD") else -1.0
        collection.objects.link(joint)
        joints.add(joint)

    for template in templates.values():
        bpy.data.objects.remove(template, do_unlink=True)
    if skipped:
        print(f"{board.name}: skipped pad records: {dict(skipped)}", flush=True)
    return joints


def add_board_detail(board, components, imported, settings, artwork_id, shared_faces):
    importer = pcb3d_importer()
    bpy.context.view_layer.update()
    to_board = board.matrix_world.inverted()
    body = [obj for obj in imported if obj.type == "MESH" and re.search(r"_PCB(?:\.\d+)?$", obj.data.name)]
    masks = [obj for obj in imported if obj.type == "MESH" and "_soldermask" in obj.data.name]
    if len(body) != 1:
        raise ValueError(f"{board.name}: expected a single GLB board body.")

    origin = settings["origin_mm"]
    data, artwork = load_detail(settings)
    bounds, thickness = data["bounds"], data["thickness_mm"]
    top_left, size = bounds["top_left"], bounds["size"]
    midplane = check_registration(body[0], to_board, origin, top_left, size, thickness)
    image = copper_image(artwork, importer, board.name)
    expected = {"front", "rear"}
    sides = set()
    for mask in masks:
        sides.update(apply_artwork(mask, image, to_board, origin, top_left, size, expected, artwork_id, shared_faces))
    if missing := expected - sides:
        print(f"{board.name}: applying copper to the board body on the {', '.join(sorted(missing))}.", flush=True)
        sides.update(apply_artwork(body[0], image, to_board, origin, top_left, size, missing, artwork_id, shared_faces))
    if sides != expected:
        raise ValueError(f"{board.name}: could not identify front and rear PCB surfaces.")
    mode = settings.get("solder", "smart")
    joints = (
        add_solder(data["pads"], board, components, origin, midplane, thickness, mode)
        if settings.get("components", True) and mode != "none"
        else set()
    )

    print(f"{board.name}: added front and rear copper artwork and {len(joints)} solder joints.", flush=True)
    return joints, image
