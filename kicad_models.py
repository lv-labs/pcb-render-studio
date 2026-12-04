"""Give separate model attachments unique names in KiCad's component export."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil


STRING = r'"(?:\\.|[^"\\])*"'
TOKEN = re.compile(STRING + r"|[()]")
HEAD = re.compile(r"\(\s*([^\s()]+)")
ARGUMENT = re.compile(STRING + r"|[^\s()]+")
HIDDEN = re.compile(r"\(\s*hide\s+yes\s*\)")


def child_forms(text, start, end):
    depth = 0
    for token in TOKEN.finditer(text, start, end):
        if token[0] == "(":
            if depth == 0:
                head = HEAD.match(text, token.start())
                begin = token.start()
            depth += 1
        elif token[0] == ")":
            depth -= 1
            if depth == 0:
                yield head[1], begin, head.end(), token.end()


def argument(text, start):
    value = ARGUMENT.search(text, start)
    if value[0].startswith('"'):
        try:
            return json.loads(value[0]), value.span()
        except json.JSONDecodeError:
            return value[0][1:-1], value.span()
    return value[0], value.span()


def export_model_path(model, source):
    path = model.replace("${KIPRJMOD}", source.parent.as_posix())
    path = path.replace("$(KIPRJMOD)", source.parent.as_posix())
    if not Path(path).is_absolute() and not path.startswith(("${", "$(", "kicad-embed://")):
        local = source.parent / path
        if local.is_file() or (
            local.suffix.lower() in {".wrl", ".wrz"}
            and any(local.with_suffix(suffix).is_file() for suffix in (".step", ".stp", ".igs", ".iges"))
        ):
            return local.as_posix()
    return path


def prepare_model_export(source, directory):
    text = source.read_text(encoding="utf-8")
    board = re.match(r"^[\ufeff\s]*\(\s*kicad_pcb\b", text)
    if not board:
        return source, {}
    end = text.rfind(")")
    footprints = []
    for kind, _, head_end, stop in child_forms(text, board.end(), end):
        if kind not in {"footprint", "module"}:
            continue
        name, (_, name_end) = argument(text, head_end)
        reference = identity = None
        placement, models = [], []
        for field, begin, args, finish in child_forms(text, name_end, stop - 1):
            value = text[begin:finish]
            if field in {"layer", "at", "attr", "embedded_files"}:
                placement.append(value)
            elif field in {"uuid", "tstamp"}:
                identity, _ = argument(text, args)
            elif field in {"property", "fp_text"}:
                key, (_, key_end) = argument(text, args)
                if (field, key) in {("property", "Reference"), ("fp_text", "reference")}:
                    reference, _ = argument(text, key_end)
            elif field == "model":
                path, span = argument(text, args)
                models.append((begin, finish, path, span, bool(HIDDEN.search(value))))
        footprints.append((kind, name, reference, identity, placement, models))

    references = Counter(ref for _, _, ref, _, _, _ in footprints)
    tagged, clones, edits = {}, [], []
    next_tag = 0
    for index, (kind, name, ref, identity, placement, models) in enumerate(footprints):
        split = ref and sum(not hidden for _, _, _, _, hidden in models) > 1
        occurrences = Counter()
        for begin, finish, path, (left, right), hidden in models:
            export_path = export_model_path(path, source)
            if not split or hidden:
                if path != export_path:
                    edits.append((left, right, json.dumps(export_path, ensure_ascii=False)))
                continue

            while True:
                next_tag += 1
                tag = f"PCBMODEL{next_tag}"
                if tag not in references:
                    break
            occurrences[path] += 1
            footprint_id = "" if references[ref] == 1 else identity or str(index)
            key = json.dumps([footprint_id, path, occurrences[path]])
            tagged[tag] = {
                "ref": ref,
                "footprint_id": identity or "",
                "key": "model-" + sha256(key.encode()).hexdigest()[:16],
                "label": Path(path.replace("\\", "/")).stem,
            }
            model = text[begin:left] + json.dumps(export_path, ensure_ascii=False) + text[right:finish]
            # The original footprint still cuts holes and supplies pads and artwork.
            clones.append("\n\t" + " ".join([
                f"({kind} {json.dumps(name, ensure_ascii=False)}", *placement,
                f'(property "Reference" "{tag}" (at 0 0 0) (layer "F.Fab") (hide yes) '
                '(effects (font (size 1 1) (thickness 0.15))))',
                model,
            ]) + ")")
            edits.append((begin, finish, ""))

    if not tagged:
        return source, {}
    directory.mkdir()
    target = directory / source.name
    project = source.with_suffix(".kicad_pro")
    if project.is_file():
        shutil.copyfile(project, directory / project.name)
    chunks, cursor = [], 0
    for begin, finish, replacement in edits:
        chunks.extend((text[cursor:begin], replacement))
        cursor = finish
    chunks.extend((text[cursor:end], *clones, "\n", text[end:]))
    target.write_text("".join(chunks), encoding="utf-8")
    return target, tagged
