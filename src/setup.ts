export type Vec3 = [number, number, number];
export type Rotation = [number, number, number, number];
export type CameraOverride = { position: Vec3; rotation: Rotation; scale: number };
export type CustomView = { name: string; frame: number; camera: CameraOverride };
export type TimelineEntry = {
  id: string;
  name: string;
  frame: number;
  camera?: CameraOverride;
  hidden: string[];
  solder_hidden: string[];
  highlights: string[];
};
export type QueuedBoard = { file: string; gapMm: number };
export const DEFAULT_GAP_MM = 10;

export type ComponentGroup = { name: string; refs: string[] };

export type BoardSettings = {
  id: string;
  file: string;
  label?: string;
  origin_mm?: [number, number];
  offset_mm?: Vec3;
  spacing_mm?: number;
  rotation_deg?: Vec3;
  detail?: boolean;
  include_dnp?: boolean;
  component_groups?: ComponentGroup[];
};

export type ProjectSettings = {
  name: string;
  boards: BoardSettings[];
  resolution?: [number, number];
  render_scale?: number;
  custom_views?: CustomView[];
  timeline?: TimelineEntry[];
};

export const filename = (path: string) => path.split(/[\\/]/).at(-1) ?? path;
export const boardLabel = (path: string) => filename(path).replace(/\.kicad_pcb$/i, "");

export function addBoards(project: ProjectSettings, paths: string[]) {
  for (const path of paths) {
    if (project.boards.some((board) => board.file === path)) continue;
    const stem = boardLabel(path).toLowerCase().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "");
    const base = `board-${project.boards.length + 1}-${stem || "pcb"}`;
    let id = base;
    for (let index = 2; project.boards.some((board) => board.id === id); index++) id = `${base}-${index}`;
    const board: BoardSettings = { id, file: path, label: boardLabel(path), detail: true, include_dnp: true };
    if (project.boards.length) board.spacing_mm = DEFAULT_GAP_MM;
    project.boards.push(board);
  }
}

