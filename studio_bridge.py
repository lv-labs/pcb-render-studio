"""Build preview assets and render a guide shot with the local renderer."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile


HERE = Path(__file__).resolve().parent
ASSEMBLY_FILES = ("assembly.blend", "preview.glb", "preview.json")
STUDIO_FORMAT = "pcb-render-studio-1"
BUILD_SCRIPTS = (
    "studio_bridge.py", "module-render.py", "module-render-worker.py",
    "scene_helpers.py", "board_detail.py", "kicad_detail.py", "kicad_models.py",
)


def run(command, env=None):
    result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)
    if result.returncode:
        raise ValueError("\n".join(result.stdout.splitlines()[-12:]) or f"Renderer exited with {result.returncode}.")


def kicad_environment():
    env = os.environ.copy()
    home = Path.home()
    roots = [
        Path(env["KICAD_CONFIG_HOME"]) if "KICAD_CONFIG_HOME" in env else None,
        home / "Library/Preferences/kicad",
        Path(env.get("XDG_CONFIG_HOME", home / ".config")) / "kicad",
        Path(env["APPDATA"]) / "kicad" if "APPDATA" in env else None,
    ]
    for root in filter(None, roots):
        matches = sorted(root.glob("*/kicad_common.json"), reverse=True)
        if (root / "kicad_common.json").is_file():
            matches.insert(0, root / "kicad_common.json")
        if matches:
            settings = json.loads(matches[0].read_text(encoding="utf-8"))
            for key, value in settings.get("environment", {}).get("vars", {}).items():
                if isinstance(value, str):
                    env.setdefault(key, value)
            break
    return env


def map_project_paths(project, convert):
    boards = []
    for board in project["boards"]:
        paths = {key: convert(board[key]) for key in ("file", "pcb3d") if key in board}
        boards.append({"include_dnp": True, **board, **paths})
    result = {**project, "boards": boards}
    if "model_paths" in project:
        result["model_paths"] = {
            key: convert(value) for key, value in project["model_paths"].items()
        }
    return result


def prepare_project(request):
    if request.get("project") is not None:
        def absolute_path(path):
            source = Path(path)
            if not source.is_absolute():
                raise ValueError("Choose board and library paths from the local filesystem.")
            return str(source)

        return map_project_paths(request["project"], absolute_path)

    paths = [Path(path).resolve(strict=True) for path in request["files"]]
    if len(set(paths)) != len(paths):
        raise ValueError("Choose each board once.")
    if len(paths) == 1 and paths[0].suffix.lower() == ".json":
        source = paths[0]
        project = json.loads(source.read_text(encoding="utf-8"))
        project.setdefault("name", source.stem)
        return map_project_paths(project, lambda path: str((source.parent / path).resolve()))
    if any(path.suffix != ".kicad_pcb" for path in paths):
        raise ValueError("Open one project JSON or one or more KiCad board files.")
    spacing = request["spacing_mm"]
    if not math.isfinite(spacing) or spacing < 0:
        raise ValueError("The board gap must be zero or greater.")
    boards = []
    for index, path in enumerate(paths):
        stem = re.sub(r"[^a-z0-9_-]+", "-", path.stem.lower()).strip("-")
        board = {
            "id": f"board-{index + 1}-{stem}", "label": path.stem,
            "file": str(path), "detail": True, "include_dnp": True,
        }
        if index:
            board["spacing_mm"] = spacing
        boards.append(board)
    return {"name": paths[0].stem, "boards": boards}


def assembly_settings(project):
    return {
        **{key: value for key, value in project.items() if key not in {"custom_views", "timeline", "render_scale"}},
        "boards": [
            {key: value for key, value in board.items() if key != "component_groups"}
            for board in project["boards"]
        ],
    }


def assembly_signature(project):
    sources = {}
    for board in project["boards"]:
        file = Path(board["file"])
        paths = [file, file.with_suffix(".kicad_pro")]
        if "pcb3d" in board:
            paths.append(Path(board["pcb3d"]))
        for path in paths:
            try:
                info = path.stat()
                sources[str(path)] = (info.st_size, info.st_mtime_ns)
            except FileNotFoundError:
                sources[str(path)] = None

    scripts = [sha256((HERE / name).read_bytes()).hexdigest() for name in BUILD_SCRIPTS]
    settings = json.dumps([assembly_settings(project), sources, scripts], sort_keys=True).encode("utf-8")
    return sha256(settings).hexdigest()


def cache_path(cache_dir, project_file):
    canonical = Path(project_file).resolve()
    key = sha256(os.fsencode(canonical)).hexdigest()
    return Path(cache_dir) / "assemblies" / f"{key}.zip"


def write_assembly(archive, workspace):
    for name in ASSEMBLY_FILES:
        archive.write(workspace / name, name)


def read_assembly(archive, workspace, project):
    for name in ASSEMBLY_FILES:
        with archive.open(name) as source, (workspace / name).open("wb") as output:
            shutil.copyfileobj(source, output)
    manifest = workspace / "preview.json"
    preview = json.loads(manifest.read_text(encoding="utf-8"))
    preview["fromCache"] = True
    preview["settings"] = project
    manifest.write_text(json.dumps(preview), encoding="utf-8")


def cache_assembly(cache, workspace, signature):
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".assembly-", dir=cache.parent) as temporary:
            staged = Path(temporary) / cache.name
            with ZipFile(staged, "w") as archive:
                archive.writestr("signature", signature)
                write_assembly(archive, workspace)
            staged.replace(cache)
        return True
    except OSError:
        # A local cache failure should not prevent saving a portable project.
        return False


def restore_assembly(cache, workspace, signature, project):
    if not cache.is_file():
        return False
    with TemporaryDirectory(prefix=".restore-", dir=workspace) as temporary:
        staged = Path(temporary)
        try:
            with ZipFile(cache) as archive:
                if archive.read("signature") != signature.encode("utf-8"):
                    return False
                read_assembly(archive, staged, project)
        except (OSError, ValueError, KeyError, BadZipFile):
            return False
        for name in ASSEMBLY_FILES:
            (staged / name).replace(workspace / name)
    return True


def open_studio_project(source, workspace):
    source = Path(source).resolve(strict=True)
    try:
        with ZipFile(source) as archive:
            if archive.read("format").decode("utf-8") != STUDIO_FORMAT:
                raise ValueError("This PCB Render Studio project format is unsupported.")
            project = json.loads(archive.read("project.json"))
            project = map_project_paths(project, lambda path: str((source.parent / path).resolve()))
            read_assembly(archive, workspace, project)
    except (BadZipFile, KeyError, TypeError, json.JSONDecodeError, UnicodeError) as error:
        raise ValueError("This PCB Render Studio project is incomplete or unreadable.") from error
    (workspace / "project.json").write_text(json.dumps(project), encoding="utf-8")


def save_project(request, workspace=None):
    selected = Path(request["file"])
    destination = selected.parent.resolve() / selected.name
    project = prepare_project(request)

    def relative_path(path):
        source = Path(path).resolve()
        try:
            return os.path.relpath(source, destination.parent)
        except ValueError:  # The paths can be on different Windows drives.
            return str(source)

    portable = map_project_paths(project, relative_path)
    with TemporaryDirectory(prefix=".pcb-studio-project-", dir=destination.parent) as temporary:
        staged = Path(temporary) / destination.name
        if destination.suffix.lower() == ".pcbstudio":
            if workspace is None:
                raise ValueError("Make an assembly before saving the project.")
            built = json.loads((workspace / "project.json").read_text(encoding="utf-8"))
            if assembly_settings(project) != assembly_settings(built):
                raise ValueError("Update Assembly before saving these placement changes.")
            with ZipFile(staged, "w") as archive:
                archive.writestr("format", STUDIO_FORMAT)
                archive.writestr("project.json", json.dumps(portable, indent=2) + "\n")
                write_assembly(archive, workspace)
            staged.replace(destination)
            return True
        staged.write_text(json.dumps(portable, indent=2) + "\n", encoding="utf-8")
        staged.replace(destination)

    if workspace is None or not request.get("cache_dir"):
        return False
    signature_file = workspace / "assembly.key"
    signature = assembly_signature(project)
    return (
        signature_file.is_file()
        and signature_file.read_text(encoding="utf-8") == signature
        and cache_assembly(cache_path(request["cache_dir"], destination), workspace, signature)
    )


def run_job(mode, workspace, request):
    if mode == "save_project":
        cached = save_project(json.loads(request.read_text()), workspace)
        print("cached" if cached else "saved")
        return

    scene = workspace / "assembly.blend"
    if mode == "prepare":
        settings = json.loads(request.read_text())
        files = settings.get("files", [])
        source = files[0] if len(files) == 1 else None
        if source and Path(source).suffix.lower() == ".pcbstudio":
            open_studio_project(source, workspace)
            return
        project = prepare_project(settings)
        project_path = workspace / "project.json"
        project_path.write_text(json.dumps(project), encoding="utf-8")
        signature = assembly_signature(project)
        opened_file = source if source and Path(source).suffix.lower() == ".json" else None
        cache_dir = settings.get("cache_dir")
        if opened_file and cache_dir and restore_assembly(
            cache_path(cache_dir, opened_file), workspace, signature, project
        ):
            (workspace / "assembly.key").write_text(signature, encoding="utf-8")
            return

    cli = runpy.run_path(str(HERE / "module-render.py"))
    blender = cli["executable"]("BLENDER_BIN", "blender", cli["BLENDER_MAC"])
    if mode == "prepare":
        run([sys.executable, str(HERE / "module-render.py"), "build", str(project_path), str(scene)],
            env=kicad_environment())
    run([
        blender, "--background", "--disable-autoexec", str(scene),
        "--python-exit-code", "1", "--python", str(Path(__file__).resolve()),
        "--", mode, str(workspace), str(request),
    ])

    if mode == "prepare" and signature == assembly_signature(project):
        (workspace / "assembly.key").write_text(signature, encoding="utf-8")
        saved_file = opened_file or settings.get("cache_file")
        if saved_file and Path(saved_file).suffix.lower() == ".json" and cache_dir:
            try:
                saved_project = prepare_project({"files": [saved_file]})
            except (OSError, ValueError, KeyError, TypeError):
                return
            if assembly_signature(saved_project) == signature:
                cache_assembly(cache_path(cache_dir, saved_file), workspace, signature)


PCB_STRING = r'"(?:\\.|[^"\\])*"'
PCB_TOKENS = re.compile(PCB_STRING + r"|[()]")
FOOTPRINT_START = re.compile(r"\s*(?:footprint|module)\s+(" + PCB_STRING + r"|[^\s()]+)")
FOOTPRINT_PROPERTY = re.compile(r'\(property\s+"(Reference|Value)"\s+(' + PCB_STRING + ")")
FOOTPRINT_ATTRIBUTE = re.compile(r"\(attr\s+([^()]*)\)")
FOOTPRINT_IDENTITY = re.compile(r"\((?:uuid|tstamp)\s+(" + PCB_STRING + r"|[^\s()]+)\)")
PAD_TYPE = re.compile(r"\(pad\s+(?:" + PCB_STRING + r"|[^\s()]+)\s+(thru_hole|smd)\b")


def pcb_string(value):
    if value.startswith('"'):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value[1:-1]
    return value


def footprint_metadata(path):
    text = Path(path).read_text(encoding="utf-8")
    result = {}
    depth = 0
    footprint = None
    for token in PCB_TOKENS.finditer(text):
        if token[0] == "(":
            if depth == 1:
                footprint = FOOTPRINT_START.match(text, token.end())
            depth += 1
        elif token[0] == ")":
            depth -= 1
            if depth != 1 or footprint is None:
                continue
            body = text[footprint.end():token.start()]
            properties = {key: pcb_string(value) for key, value in FOOTPRINT_PROPERTY.findall(body)}
            reference = properties.get("Reference")
            if reference:
                attribute = FOOTPRINT_ATTRIBUTE.search(body)
                attrs = set(attribute[1].split()) if attribute else set()
                pads = set(PAD_TYPE.findall(body)) if not attrs & {"through_hole", "smd"} else set()
                if "through_hole" in attrs or "thru_hole" in pads:
                    mount = "through-hole"
                elif "smd" in attrs or "smd" in pads:
                    mount = "smd"
                else:
                    mount = "other"
                entry = {
                    "mount": mount,
                    "value": properties.get("Value", ""),
                    "footprint": pcb_string(footprint[1]).rsplit(":", 1)[-1],
                }
                result[reference] = entry
                identity = FOOTPRINT_IDENTITY.search(body)
                if identity:
                    result[pcb_string(identity[1])] = entry
            footprint = None
    return result


def board_tree(scene):
    boards = []
    for obj in scene.objects:
        if "board_id" not in obj:
            continue
        board_id = obj["board_id"]
        group = next(c for c in obj.users_collection if c.name.startswith(board_id + " | "))
        parts = []
        for child in group.children:
            label = child.get("footprint_ref", child.name.split(" | ", 1)[-1])
            part_id = f"{board_id}/{label}"
            models = [
                {"id": f"{part_id}/{model['model_key']}", "label": model["model_label"], "collection": model.name}
                for model in child.children if "model_key" in model
            ]
            parts.append({
                "id": part_id, "label": label, "collection": child.name,
                "models": sorted(models, key=lambda model: model["label"].casefold()),
            })
        boards.append({
            "id": board_id, "label": obj.name, "collection": group.name,
            "zMm": round((obj.location.z + obj.parent.location.z) * 1000, 5),
            "parts": sorted(parts, key=lambda part: part["label"]),
        })
    return boards


def active_layer(bpy):
    scene = bpy.context.scene
    layer = scene.view_layers.new("Studio")
    if bpy.context.window:
        bpy.context.window.view_layer = layer
    for existing in scene.view_layers:
        existing.use = existing == layer
    return layer


def preview_basis():
    from mathutils import Matrix

    return Matrix.Rotation(-math.pi / 2, 3, "X")


def is_solder_joint(obj):
    return obj.type == "MESH" and obj.name.startswith("SOLDER_")


def prepare_preview(bpy, workspace):
    from mathutils import Vector

    scene = bpy.context.scene
    active_layer(bpy)
    pivot = next(obj for obj in scene.objects if obj.name.endswith(" | Rotate Module"))
    convert = preview_basis()
    markers = sorted((m for m in scene.timeline_markers if m.camera), key=lambda marker: marker.frame)
    views = []
    for marker in markers:
        scene.frame_set(marker.frame)
        pose = convert @ pivot.rotation_quaternion.to_matrix() @ convert.inverted()
        quaternion = pose.to_quaternion()
        views.append({"name": marker.name, "frame": marker.frame, "rotation": [quaternion.x, quaternion.y, quaternion.z, quaternion.w]})
    if not views or scene.camera is None:
        raise ValueError("The assembly has no saved views.")
    matrix = scene.camera.matrix_world
    rotation = (convert @ matrix.to_3x3()).to_quaternion()
    project = json.loads((workspace / "project.json").read_text())
    order = {board["id"]: i for i, board in enumerate(project["boards"])}
    boards = sorted(board_tree(scene), key=lambda board: order[board["id"]])
    for board in boards:
        metadata = footprint_metadata(project["boards"][order[board["id"]]]["file"])
        group = bpy.data.collections[board["collection"]]
        for obj in group.all_objects:
            obj["studioBoard"] = board["id"]
        for part in board["parts"]:
            child = group.children[part["collection"]]
            model_collections = [child.children[model["collection"]] for model in part["models"]]
            identities = {collection.get("footprint_id") for collection in model_collections}
            identity = next(iter(identities)) if len(identities) == 1 else None
            part.update(metadata.get(identity) or metadata.get(part["label"], {"mount": "other"}))
            for obj in child.all_objects:
                obj["studioPart"] = part["id"]
                if is_solder_joint(obj):
                    obj["studioSolder"] = True
            for model, collection in zip(part["models"], model_collections):
                for obj in collection.all_objects:
                    obj["studioModel"] = model["id"]
    manifest = {
        "name": scene.name, "boards": boards, "views": views, "settings": project,
        "renderSize": [scene.render.resolution_x, scene.render.resolution_y],
        "pivot": list(convert @ Vector(pivot.location)),
        "camera": {
            "position": list(convert @ matrix.translation),
            "rotation": [rotation.x, rotation.y, rotation.z, rotation.w],
            "scale": scene.camera.data.ortho_scale,
            "aspect": scene.render.resolution_x / scene.render.resolution_y,
        },
    }
    pivot.animation_data_clear()
    pivot.rotation_quaternion = (1, 0, 0, 0)
    bpy.context.view_layer.update()
    bpy.ops.export_scene.gltf(
        filepath=str(workspace / "preview.glb"), export_format="GLB",
        export_extras=True, export_animations=False, export_cameras=False, export_lights=False,
    )
    (workspace / "preview.json").write_text(json.dumps(manifest), encoding="utf-8")


def render_outline(bpy, scene, layer, highlighted, base, outline, destination):
    import numpy as np

    materials = {}
    for selected in (False, True):
        material = bpy.data.materials.new("Outline mask")
        material.use_nodes = True
        nodes = material.node_tree.nodes
        nodes.clear()
        emission = nodes.new("ShaderNodeEmission")
        color = float(selected)
        emission.inputs["Color"].default_value = (color, color, color, 1)
        output = nodes.new("ShaderNodeOutputMaterial")
        material.node_tree.links.new(emission.outputs[0], output.inputs["Surface"])
        materials[selected] = material
    for obj in layer.objects:
        if obj.type == "MESH":
            if not obj.material_slots:
                obj.data.materials.append(materials[False])
            for slot in obj.material_slots:
                slot.link = "OBJECT"
                slot.material = materials[obj in highlighted]
    scene.render.filepath = str(outline)
    scene.cycles.samples = 4
    scene.cycles.use_denoising = False
    scene.view_settings.view_transform = "Standard"
    bpy.ops.render.render(write_still=True)

    images = [bpy.data.images.load(str(path)) for path in (base, outline)]
    width, height = images[0].size
    pixels = [np.empty(width * height * 4, dtype=np.float32) for image in images]
    for image, array in zip(images, pixels):
        image.pixels.foreach_get(array)
    rgba, mask = [array.reshape(height, width, 4) for array in pixels]
    inside = (mask[:, :, 0] > 0.5) & (mask[:, :, 3] > 0.5)
    grow = max(2, round(min(width, height) / 300))
    padded = np.pad(inside, grow)
    expanded = inside.copy()
    for y in range(-grow, grow + 1):
        for x in range(-grow, grow + 1):
            if x * x + y * y <= grow * grow:
                expanded |= padded[grow + y:grow + y + height, grow + x:grow + x + width]
    rgba[expanded & ~inside] = (0.32, 1.0, 0.16, 1.0)
    # Update the existing PNG buffer to keep Blender's original display transform.
    images[0].pixels.foreach_set(rgba.ravel())
    images[0].filepath_raw = str(destination)
    images[0].save()


def apply_camera_override(camera, settings):
    from mathutils import Quaternion, Vector

    position = settings["position"]
    x, y, z, w = settings["rotation"]
    scale = settings["scale"]
    if not all(math.isfinite(value) for value in (*position, x, y, z, w, scale)):
        raise ValueError("The custom camera contains invalid coordinates.")
    if scale <= 0 or math.hypot(x, y, z, w) < 1e-8:
        raise ValueError("The custom camera needs a valid orientation and zoom.")

    # The preview camera uses Y up but keeps the same camera-local axes.
    to_blender = preview_basis().inverted()
    rotation = Quaternion((w, x, y, z)).normalized()
    camera.location = to_blender @ Vector(position)
    camera.rotation_mode = "QUATERNION"
    camera.rotation_quaternion = (to_blender @ rotation.to_matrix()).to_quaternion()
    camera.data.ortho_scale = scale


def publish_render(result, destination, preserve_existing):
    if not preserve_existing:
        result.replace(destination)
        return

    output = destination
    copy = 2
    while True:
        try:
            # Reserve the filename so a batch can never overwrite an existing render.
            with output.open("xb"):
                pass
            break
        except (FileExistsError, IsADirectoryError):
            output = destination.with_name(f"{destination.stem} ({copy}){destination.suffix}")
            copy += 1
    try:
        result.replace(output)
    except OSError:
        output.unlink(missing_ok=True)
        raise


def export_render(bpy, request):
    scene = bpy.context.scene
    scale = request.get("render_scale", 1)
    if type(scale) is not int or not 1 <= scale <= 4:
        raise ValueError("Choose a render size from 1× to 4×.")
    width = scene.render.resolution_x * scale
    height = scene.render.resolution_y * scale
    if max(width, height) > 16384:
        raise ValueError("Choose a render size up to 16,384 pixels per side.")
    scene.render.resolution_x, scene.render.resolution_y = width, height
    marker = next((m for m in scene.timeline_markers if m.frame == request["frame"] and m.camera), None)
    if marker is None:
        raise ValueError("Choose a saved view.")
    scene.frame_set(marker.frame)
    scene.camera = marker.camera
    if request.get("camera"):
        apply_camera_override(scene.camera, request["camera"])
    layer = active_layer(bpy)
    hidden = set(request["hidden"])
    solder_hidden = set(request.get("solder_hidden", []))
    outlines = set(request["highlights"])
    highlighted = set()
    for board in board_tree(scene):
        group = layer.layer_collection.children[board["collection"]]
        if board["id"] in hidden:
            for obj in group.collection.all_objects:
                obj.hide_render = True
            group.exclude = True
            continue
        group.exclude = False
        for part in board["parts"]:
            child = group.children[part["collection"]]
            child.exclude = part["id"] in hidden
            if child.exclude:
                continue
            objects = child.collection.all_objects
            if part["id"] in solder_hidden:
                for obj in objects:
                    if is_solder_joint(obj):
                        obj.hide_render = True
            if part["id"] in outlines:
                highlighted.update(obj for obj in objects if not obj.hide_render)
            for model in part["models"]:
                model_layer = child.children[model["collection"]]
                model_layer.exclude = model["id"] in hidden
                if not model_layer.exclude and model["id"] in outlines:
                    highlighted.update(obj for obj in model_layer.collection.all_objects if not obj.hide_render)
    bpy.context.view_layer.update()
    destination = Path(request["file"])
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    with TemporaryDirectory(prefix=".pcb-studio-", dir=destination.parent) as temporary:
        folder = Path(temporary)
        base = folder / "base.png"
        scene.render.filepath = str(base)
        bpy.ops.render.render(write_still=True)
        result = base
        if highlighted:
            result = folder / "highlighted.png"
            render_outline(bpy, scene, layer, highlighted, base, folder / "mask.png", result)
        publish_render(result, destination, request.get("preserve_existing", False))


if __name__ == "__main__":
    if "--" in sys.argv:
        import bpy

        mode, directory, request_file = sys.argv[sys.argv.index("--") + 1:]
        if mode == "prepare":
            prepare_preview(bpy, Path(directory))
        elif mode == "export":
            export_render(bpy, json.loads(Path(request_file).read_text()))
    else:
        mode, directory, request_file = sys.argv[1:]
        try:
            run_job(mode, Path(directory), Path(request_file))
        except (OSError, ValueError, KeyError, TypeError) as error:
            sys.exit(str(error))
