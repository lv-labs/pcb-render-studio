#!/usr/bin/env python3
"""Build an editable Blender assembly from KiCad boards and export its saved views."""

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from kicad_models import prepare_model_export

HERE = Path(__file__).resolve().parent
KICAD_MAC = Path("/Applications/KiCad/KiCad.app/Contents")
BLENDER_MAC = Path("/Applications/Blender.app/Contents/MacOS/Blender")
DEFAULT_STUDIO_VIEW = {"direction": [1, -.3, 1], "roll_deg": -18}
DEFAULT_VIEWS = [
    {"name": "Front", "frame": 1, "direction": [0, 0, 1]},
    {"name": "Rear", "frame": 6, "direction": [0, 0, -1]},
    {"name": "Left", "frame": 11, "direction": [1, 0, 0]},
    {"name": "Right", "frame": 16, "direction": [-1, 0, 0]},
    {"name": "Top", "frame": 21, "direction": [0, 1, 0]},
    {"name": "Bottom", "frame": 26, "direction": [0, -1, 0]},
    {"name": "Front Upper Left", "frame": 31, "direction": [-1, 1, 1]},
    {"name": "Front Upper Right", "frame": 36, "direction": [1, 1, 1]},
    {"name": "Front Lower Left", "frame": 41, "direction": [-1, -1, 1]},
    {"name": "Front Lower Right", "frame": 46, "direction": [1, -1, 1]},
    {"name": "Rear Upper Left", "frame": 51, "direction": [1, 1, -1]},
    {"name": "Rear Upper Right", "frame": 56, "direction": [-1, 1, -1]},
    {"name": "Rear Lower Left", "frame": 61, "direction": [1, -1, -1]},
    {"name": "Rear Lower Right", "frame": 66, "direction": [-1, -1, -1]},
]


def executable(env, command, fallback):
    if env in os.environ:
        return os.environ[env]
    found = shutil.which(command)
    if found:
        return found
    if fallback.is_file():
        return str(fallback)
    raise ValueError(f"Could not find {command}. Set {env} to its executable path.")


def vector(value, length, label):
    if not isinstance(value, list) or len(value) != length or not all(
        type(n) in (float, int) and math.isfinite(n) for n in value
    ):
        raise ValueError(f"{label} requires {length} finite numbers.")
    return value


def size(value, label):
    if not isinstance(value, list) or len(value) != 2 or not all(
        type(n) is int and 4 <= n <= 16384 for n in value
    ):
        raise ValueError(f"{label} requires a width and height from 4 to 16384 pixels.")
    return value


def board_thickness_mm(path):
    # The general section records the full board thickness independently of its layer stackup.
    general = re.search(r"\(general\b((?:\s*\([^()]*\))*\s*)\)", path.read_text(encoding="utf-8"))
    thickness = re.search(r"\(thickness\s+([^()\s]+)\s*\)", general[1]) if general else None
    try:
        value = float(thickness[1]) if thickness else 0
    except ValueError:
        value = 0
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"Could not read a positive board thickness from {path} for spacing_mm.")
    return value


def load_project(path):
    project = json.loads(path.read_text(encoding="utf-8"))
    project.setdefault("name", path.stem)
    project["resolution"] = size(project.get("resolution", [1120, 1440]), "resolution")
    if project.get("finish", "black") not in ("black", "kicad"):
        raise ValueError('finish must be "black" or "kicad".')
    if not project.get("boards"):
        raise ValueError("Add at least one board to the project.")
    ids = set()
    for index, board in enumerate(project["boards"]):
        identity = board["id"]
        if not re.fullmatch(r"[a-z][a-z0-9_-]*", identity) or identity in ids:
            raise ValueError(f"Board ID {identity!r} must be unique and contain lower-case letters, digits, hyphens or underscores.")
        ids.add(identity)
        source = (path.parent / board["file"]).resolve()
        if source.suffix.lower() != ".kicad_pcb" or not source.is_file():
            raise ValueError(f"Could not find the KiCad board {source}")
        board["file"] = str(source)
        for option in ("detail", "include_dnp"):
            if type(board.get(option, False)) is not bool:
                raise ValueError(f"{identity} {option} must be true or false.")
        if board.get("detail") and "pcb3d" in board:
            raise ValueError(f"{identity}: set detail to true for automatic export, or supply a pcb3d archive.")
        if "pcb3d" in board:
            archive = (path.parent / board["pcb3d"]).resolve()
            if archive.suffix.lower() != ".pcb3d" or not archive.is_file():
                raise ValueError(f"Could not find the .pcb3d archive for {identity}: {archive}")
            board["pcb3d"] = str(archive)
        if board.get("solder", "smart") not in ("smart", "through-hole", "none"):
            raise ValueError(f"{identity} solder must be smart, through-hole, or none.")
        board.setdefault("label", identity)
        board["origin_mm"] = vector(board.get("origin_mm", [0, 0]), 2, f"{identity} origin_mm")
        board["offset_mm"] = vector(board.get("offset_mm", [0, 0, 0]), 3, f"{identity} offset_mm")
        board["rotation_deg"] = vector(board.get("rotation_deg", [0, 0, 0]), 3, f"{identity} rotation_deg")
        if "spacing_mm" in board:
            gap = board["spacing_mm"]
            if type(gap) not in (int, float) or not math.isfinite(gap) or gap < 0:
                raise ValueError(f"{identity} spacing_mm must be a finite, non-negative number.")
            if index == 0:
                raise ValueError(f"{identity} spacing_mm requires a preceding board in the stack.")
            if board["offset_mm"][2] != 0:
                raise ValueError(f"{identity} spacing_mm and a nonzero Z offset cannot be combined.")
            lower = project["boards"][index - 1]
            if any(angle % 360 for item in (lower, board) for angle in item["rotation_deg"][:2]):
                raise ValueError(f"{identity} spacing_mm requires both boards to lie flat and face up.")
            board["offset_mm"][2] = lower["offset_mm"][2] + board_thickness_mm(Path(lower["file"])) + gap

    project["studio_view"] = DEFAULT_STUDIO_VIEW if "views" not in project else None
    project.setdefault("views", DEFAULT_VIEWS)
    if not project["views"]:
        raise ValueError("Define at least one camera view.")
    frames, names = set(), set()
    for view in project["views"]:
        name, frame = view["name"], view["frame"]
        if not name or name in names or type(frame) is not int or frame < 1 or frame in frames:
            raise ValueError("Each view requires a unique name and positive Timeline frame.")
        names.add(name)
        frames.add(frame)
        if not any(vector(view["direction"], 3, f"{name} direction")):
            raise ValueError(f"{name} direction cannot be zero.")
        if "resolution" in view:
            size(view["resolution"], f"{name} resolution")

    project.setdefault("stages", {"Assembled": {}})
    if not project["stages"]:
        raise ValueError("Define at least one assembly stage.")
    for name, stage in project["stages"].items():
        stage.setdefault("boards", sorted(ids))
        if not stage["boards"] or set(stage["boards"]) - ids:
            raise ValueError(f"{name}: list one or more board IDs that exist in the project.")
        if set(stage.get("components", {})) - set(stage["boards"]):
            raise ValueError(f"{name}: component selections must refer to boards visible in that stage.")
    return project


def call_blender(blender, mode, settings, scene=None):
    command = [blender, "--background", "--disable-autoexec"]
    if scene:
        command.append(str(scene))
    subprocess.run(
        [*command, "--python-exit-code", "1", "--python", str(HERE / "module-render-worker.py"),
         "--", mode, str(settings)],
        check=True,
    )


def export_detail(kicad, env, board, output):
    bundled_python = (
        Path(kicad).resolve().parent.parent
        / "Frameworks/Python.framework/Versions/Current/bin/python3"
    )
    python = env.get("KICAD_PYTHON") or (str(bundled_python) if bundled_python.is_file() else sys.executable)
    command = [python, str(HERE / "kicad_detail.py"), board["file"], str(output)]
    if not board.get("components", True) or board.get("solder") == "none":
        command.append("--skip-pads")
    if board.get("include_dnp"):
        command.append("--include-dnp")
    result = subprocess.run(command, env=env, text=True, capture_output=True)
    if result.returncode:
        raise ValueError(
            f"Could not generate copper and pad data for {board['label']}. "
            "KICAD_PYTHON can point to a Python executable with pcbnew installed.\n"
            + result.stderr.strip()
        )
    board["detail_dir"] = str(output)


def build(blender, project_path, output, overwrite):
    project = load_project(project_path)
    if output.suffix.lower() != ".blend":
        raise ValueError("The assembly output should end in .blend.")
    if output.exists() and not overwrite:
        raise ValueError(f"{output} already exists. Choose a new name or pass --overwrite.")
    kicad = executable("KICAD_CLI", "kicad-cli", KICAD_MAC / "MacOS/kicad-cli")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".module-build-", dir=output.parent) as temporary:
        work = Path(temporary)
        env = os.environ.copy()
        env["KICAD_CONFIG_HOME"] = str(work / "kicad")
        (work / "kicad").mkdir()
        library = KICAD_MAC / "SharedSupport/3dmodels"
        if library.is_dir():
            for version in (9, 10):
                env.setdefault(f"KICAD{version}_3DMODEL_DIR", str(library))
        for name, value in project.get("model_paths", {}).items():
            env[name] = str((project_path.parent / value).resolve())

        for board in project["boards"]:
            source = Path(board["file"])
            initial = hashlib.sha256(source.read_bytes()).digest() if board.get("detail") else None
            x, y = board["origin_mm"]
            glb = work / f"{board['id']}.glb"
            flags = ["--include-pads", "--include-soldermask", "--include-silkscreen"]
            if not board.get("components", True):
                flags.append("--no-components")
            if not board.get("include_dnp"):
                flags.append("--no-dnp")
            if board.get("copper", False):
                flags.extend(["--include-tracks", "--include-zones"])
            export_source = source
            if board.get("components", True):
                export_source, board["model_tags"] = prepare_model_export(source, work / f"{board['id']}-models")
            print(f"Exporting {board['label']} from KiCad", flush=True)
            subprocess.run(
                [kicad, "pcb", "export", "glb", "--user-origin", f"{x:g}x{y:g}mm",
                 "--subst-models", *flags, "--output", str(glb), str(export_source)],
                env=env, check=True,
            )
            if not glb.is_file():
                raise ValueError(f"KiCad did not produce a GLB for {board['label']}.")
            board["glb"] = str(glb)
            if board.get("detail"):
                export_detail(kicad, env, board, work / f"{board['id']}-detail")
                if hashlib.sha256(source.read_bytes()).digest() != initial:
                    raise ValueError(f"{source} changed during export. Build again from the saved revision.")

        project["output"] = str(work / output.name)
        settings = work / "project.json"
        settings.write_text(json.dumps(project))
        call_blender(blender, "build", settings)
        if overwrite:
            Path(project["output"]).replace(output)
        else:
            os.link(project["output"], output)
    print(f"Saved {output}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    assemble = commands.add_parser("build", help="Create an editable Blender file from a module JSON project")
    assemble.add_argument("project", type=Path)
    assemble.add_argument("output", type=Path)
    assemble.add_argument("--overwrite", action="store_true", help="Replace an existing .blend")
    render = commands.add_parser("render", help="Export transparent PNGs from a Blender file")
    render.add_argument("scene", type=Path)
    render.add_argument("output", type=Path)
    render.add_argument("--view", action="append", default=[], help="Timeline marker name or frame; repeat to select several")
    render.add_argument("--stage", action="append", default=[], help="View layer name; repeat, or use 'all'")
    render.add_argument("--size", metavar="WIDTHxHEIGHT", help="Override the render size")
    args = parser.parse_args()
    try:
        blender = executable("BLENDER_BIN", "blender", BLENDER_MAC)
        if args.command == "build":
            build(blender, args.project.resolve(), args.output.resolve(), args.overwrite)
        else:
            if not args.scene.is_file():
                raise ValueError(f"Could not find {args.scene}.")
            dimensions = size([int(n) for n in args.size.lower().split("x")], "--size") if args.size else None
            with TemporaryDirectory(prefix="module-render-") as temporary:
                settings = Path(temporary) / "render.json"
                settings.write_text(json.dumps({
                    "output": str(args.output.resolve()), "views": args.view,
                    "stages": args.stage, "resolution": dimensions,
                }))
                call_blender(blender, "render", settings, args.scene.resolve())
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
