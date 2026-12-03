"""Read board detail with KiCad's Python runtime. Run as a separate process."""

import argparse
import json
from pathlib import Path
import re

import pcbnew as k

MARGIN_MM = 1.0
PAD_TYPES = {k.PAD_ATTRIB_PTH: "THT", k.PAD_ATTRIB_SMD: "SMD"}
PAD_SHAPES = {
    k.PAD_SHAPE_CIRCLE: "CIRCLE",
    k.PAD_SHAPE_RECT: "RECT",
    k.PAD_SHAPE_OVAL: "OVAL",
    k.PAD_SHAPE_ROUNDRECT: "ROUNDRECT",
}
DRILLS = {k.PAD_DRILL_SHAPE_CIRCLE: "CIRCULAR", k.PAD_DRILL_SHAPE_OBLONG: "OVAL"}
FAB_TYPES = {
    k.PAD_PROP_NONE: "NONE",
    k.PAD_PROP_BGA: "BGA",
    k.PAD_PROP_CASTELLATED: "CASTELLATED",
}
SVG_TAG = re.compile(
    r'(<svg\b[^>]*?\bwidth=")[^"]*(".*?\bheight=")[^"]*(".*?\bviewBox=")[^"]*(")',
    flags=re.DOTALL,
)


def millimetres(position):
    return k.ToMM(position.x), k.ToMM(position.y)


def artwork_bounds(board):
    box = board.ComputeBoundingBox(aBoardEdgesOnly=True)
    if box.GetWidth() <= 0 or box.GetHeight() <= 0:
        raise ValueError("The board has no measurable Edge.Cuts outline.")
    return {
        "top_left": [k.ToMM(box.GetLeft()) - MARGIN_MM, k.ToMM(box.GetTop()) - MARGIN_MM],
        "size": [k.ToMM(box.GetWidth()) + 2 * MARGIN_MM, k.ToMM(box.GetHeight()) + 2 * MARGIN_MM],
    }


def plot_copper(board, output, bounds):
    plot = k.PLOT_CONTROLLER(board)
    options = plot.GetPlotOptions()
    options.SetOutputDirectory(str(output))
    options.SetPlotFrameRef(False)
    options.SetAutoScale(False)
    options.SetScale(1)
    options.SetMirror(False)
    options.SetUseAuxOrigin(False)
    options.SetDrillMarksType(k.DRILL_MARKS_NO_DRILL_SHAPE)
    size = [f"{value:.6f}mm" for value in bounds["size"]]
    view_box = " ".join(f"{value:.6f}" for value in (*bounds["top_left"], *bounds["size"]))

    for name, layer in (("F_Cu", k.F_Cu), ("B_Cu", k.B_Cu)):
        plot.SetLayer(layer)
        if not plot.OpenPlotfile(name, k.PLOT_FORMAT_SVG, ""):
            raise ValueError(f"KiCad could not open the {name} SVG plot.")
        try:
            if not plot.PlotLayer():
                raise ValueError(f"KiCad could not plot {name}.")
            plotted = Path(plot.GetPlotFileName())
        finally:
            plot.ClosePlot()
        svg = plotted.read_text(encoding="utf-8")
        cropped, changed = SVG_TAG.subn(
            lambda m: m[1] + size[0] + m[2] + size[1] + m[3] + view_box + m[4], svg, count=1,
        )
        if changed != 1:
            raise ValueError(f"KiCad's {name} SVG does not have an editable viewBox.")
        (output / f"{name}.svg").write_text(cropped, encoding="utf-8")
        if plotted != output / f"{name}.svg":
            plotted.unlink()


def pad_records(board, include_dnp):
    for i, footprint in enumerate(board.Footprints()):
        if not include_dnp and footprint.IsDNP():
            continue
        reference = footprint.GetReference()
        has_model = bool(footprint.Models())
        is_component = bool(footprint.GetAttributes() & (k.FP_SMD | k.FP_THROUGH_HOLE))
        for j, pad in enumerate(footprint.Pads()):
            value = footprint.GetValue()
            name = re.sub(r"[^\w]+", "_", f"{value}_{reference}_{i}_{j}")
            flipped = pad.IsFlipped()
            pad_type = PAD_TYPES.get(pad.GetAttribute(), "OTHER")
            yield {
                "name": name,
                "reference": reference,
                "position": millimetres(pad.GetPosition()),
                "is_flipped": flipped,
                "has_model": has_model,
                "is_tht_or_smd": is_component,
                "has_paste": pad.IsOnLayer(k.B_Paste if flipped else k.F_Paste),
                "pad_type": pad_type,
                "shape": PAD_SHAPES.get(pad.GetShape(), "OTHER"),
                "size": millimetres(pad.GetSize()),
                "rotation": pad.GetOrientation().AsRadians(),
                "roundness": pad.GetRoundRectRadiusRatio(),
                "drill_shape": "CIRCULAR" if pad_type == "SMD" else DRILLS.get(pad.GetDrillShape(), "OTHER"),
                "drill_size": millimetres(pad.GetDrillSize()),
                "fab_type": FAB_TYPES.get(pad.GetProperty(), "OTHER"),
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("board", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--skip-pads", action="store_true")
    parser.add_argument("--include-dnp", action="store_true")
    args = parser.parse_args()
    board = k.LoadBoard(str(args.board))
    if board is None:
        parser.exit(1, f"KiCad could not open {args.board}.\n")
    args.output.mkdir()
    bounds = artwork_bounds(board)
    plot_copper(board, args.output, bounds)
    data = {
        "bounds": bounds,
        "thickness_mm": k.ToMM(board.GetDesignSettings().GetBoardThickness()),
        "pads": [] if args.skip_pads else list(pad_records(board, args.include_dnp)),
    }
    (args.output / "detail.json").write_text(json.dumps(data), encoding="utf-8")


if __name__ == "__main__":
    main()
