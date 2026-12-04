# PCB Render Studio

PCB Render Studio is a local Tauri app for making build-guide images from
KiCad boards. The Python CLI below also works on its own.

## Desktop app

Install the renderer requirements below, Node.js, Rust, and the Tauri desktop
build prerequisites for your platform. During development, launch the app
from the repository root.

```sh
npm ci
npm run tauri dev
```

Drop saved `.kicad_pcb` files one at a time or choose **Add Boards**. Put the
front panel at the top of the queue and the furthest back board at the bottom.
Set the clear gap between each pair, then choose **Make Assembly**. In
**Setup**, adjust those gaps, XY or absolute Z offsets, origins, and rotations.
DNP components are included by default. Use the board settings to exclude
them. **Save Project** writes a `.pcbstudio` file with the built Blender
assembly, preview, and project settings. **Open Project** opens it directly
without rebuilding. The original board and model files are used when you
choose **Update Assembly**. Renderer JSON is also supported for settings-only
projects. The app reads locally configured KiCad path variables.

Select a saved view. Two-finger trackpad movement pans, click-and-drag
rotates, and pinch or Command with a two-finger drag zooms. macOS three-finger
drag also rotates when enabled. Choose **Reset View** to restore the saved framing. Expand a board
to control component visibility, and click a part in the preview or its
**Outline** button to highlight it. The dashed frame marks the PNG crop.
**Export PNG** uses that framing, the current visibility and outlines. The
preview uses Three.js and the finished image uses Blender Cycles.
Use **Render size** to choose 1×, 2×, 3×, or 4× the project's resolution for
**Export PNG** and **Render All**. The size preserves the preview crop and
can be changed without rebuilding the assembly.

In **Visibility**, expand a board to see **Through-hole**, **SMD**, and any
other parts. Use **New Group** to move selected parts into a named folder in
that board's tree. Filter by reference, value, or footprint to select parts
in bulk. A group's checkbox toggles all its parts. **Outline Group**
highlights them together, and the **Solder** checkboxes control solder
per group or per part in both the preview and the export. **Save Project**
keeps the folders with the project.

When a footprint has multiple visible 3D model attachments, expand its row
in **Visibility** to show or hide each model separately. The footprint row
controls the whole footprint, including any solder. Use **Update Assembly**
to add model controls to a project built with an older version.

## Command-line renderer

Build an editable Blender assembly from saved KiCad boards, then render its
saved cameras. Turn on `detail` to generate flat copper artwork and procedural
solder from the same saved board as the GLB. Component geometry and materials
come from KiCad’s GLB export.

## Requirements

- Python 3 to run the command-line driver.
- KiCad 10 and Blender 5.3. The CLI looks on PATH and recognises the standard
  macOS app locations. Set `KICAD_CLI` or `BLENDER_BIN` to override discovery.
- Automatic detail uses KiCad’s `pcbnew` Python bindings. The driver uses the
  Python bundled with the selected macOS KiCad app when present. Elsewhere it
  tries the driver’s Python. Set `KICAD_PYTHON` to a Python executable that can
  import `pcbnew` if the default does not work.
- Install and enable PCB 3D Importer 2.17.6 in the Blender build profile when
  using copper artwork or solder. The saved scene uses packed images and
  built-in shader nodes and renders with an empty profile.

## Build and render

1. Save the board in KiCad.
2. Copy [examples/board.json](examples/board.json) and set the path to the
   saved board. Relative paths resolve from the project JSON. Use `model_paths`
   to map any extra KiCad 3D model variables to their directories.
3. Build and render selected Timeline views. Each marker rotates the module
   in front of the same camera and studio lights. The default Timeline runs
   from frame 1 to 66, with six straight-on views followed by eight isometric
   views.

```sh
python3 module-render.py build project.json out/module.blend
python3 module-render.py render out/module.blend out/renders --view Front --view Rear
```

For a multi-board module, add each saved board to the `boards` array. List
flat boards from bottom to top and set `spacing_mm` on the upper boards.
Keep machine-specific projects in `*.local.json` files and place local PCB
files under `board-files/`. Both are ignored by Git.

## Project options

- Set `detail: true` to generate copper artwork and pads directly from KiCad.
  Use `pcb3d` instead to supply an existing archive in PCB2Blender 2.17.6
  format. Omitting both uses the standard GLB workflow.
- `solder` accepts `smart` (the default), `through-hole`, or `none`. Smart
  covers supported through-hole and pasted SMD pads for footprints with GLB
  models. Special fabrication pads such as press-fit pads are skipped when
  marked as such in the board. Solder shares its footprint’s visibility.
- `include_dnp: true` renders models for DNP-marked parts and makes them
  eligible for solder. Use it to preview a board whose DNP-marked parts are
  fitted after assembly.
- `origin_mm` sets the KiCad origin. `offset_mm` and `rotation_deg` place
  each board, including its artwork and solder, in the assembly.
- For a stack of flat, face-up boards, list them from bottom to top. Set
  `spacing_mm` on each upper board for the clear gap from the previous board's
  top surface. For example, `"spacing_mm": 9.4` above a 1.6 mm board puts the
  next board 11 mm higher. The renderer reads the lower board's nominal
  thickness from KiCad. You can still set X and Y in `offset_mm` with Z set to
  zero. The gap is between the board surfaces, excluding components.
- `views` can override the default Timeline views. Each `direction` and
  optional `roll_deg` defines how the module appears in the studio camera.
  `stages` chooses visible boards and optional per-footprint selections.
  Repeat `--stage` to render selected View Layers, or use `--stage all`.
- For the black finish with copper artwork, edit the **Solder Mask** and
  **Copper Traces** shaders in the shared **PCB surface** material to change
  all boards at once. Each face keeps its own trace pattern. On sides where
  GLB omits the solder-mask surface, the artwork is applied to the board body.

The build checks outline and thickness against its copper data. If you use a
manual archive, export it again after a layout change. An outline match alone
cannot establish that the traces and pads came from the same revision.

Use `--overwrite` to replace a generated blend.
