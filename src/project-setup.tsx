import type { ComponentProps, FormEvent } from "react";
import { ArrowDown, ArrowUp, Layers, X } from "lucide-react";
import { Button } from "./components/ui/button";
import { Card, CardContent, CardDescription, CardHeader } from "./components/ui/card";
import { Collapsible, CollapsibleContent } from "./components/ui/collapsible";
import { Input } from "./components/ui/input";
import { NativeSelect, NativeSelectOption } from "./components/ui/native-select";
import { CheckRow, Disclosure } from "./controls";
import { boardLabel, DEFAULT_GAP_MM, filename, type BoardSettings, type ProjectSettings, type QueuedBoard } from "./setup";

function stackPosition(index: number, count: number) {
  return index === 0 ? "Front" : index === count - 1 ? "Rear" : "";
}

function NumberField({ label, value, onValue, ...props }: {
  label: string;
  value: number;
  onValue: (value: number) => void;
} & Pick<ComponentProps<"input">, "min" | "aria-label">) {
  return (
    <label className="field">
      <span>{label}</span>
      <Input type="number" required step="any" defaultValue={value} {...props} onChange={(event) => {
        const input = event.currentTarget;
        if (input.validity.valid && Number.isFinite(input.valueAsNumber)) onValue(input.valueAsNumber);
      }} />
    </label>
  );
}

export function AssemblyQueue({ boards, busy, onMove, onRemove, onGap, onMake }: {
  boards: QueuedBoard[];
  busy: boolean;
  onMove: (index: number, direction: number) => void;
  onRemove: (index: number) => void;
  onGap: (index: number, gap: number) => void;
  onMake: (name: string) => void;
}) {
  function makeAssembly(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = new FormData(event.currentTarget).get("name");
    onMake(typeof name === "string" ? name.trim() : "");
  }

  return (
    <Card className="queue max-w-xl">
      <CardHeader>
        <h2 className="font-heading text-xl font-semibold">Create an assembly</h2>
        <CardDescription>Put the front panel at the top and the furthest back board at the bottom.</CardDescription>
      </CardHeader>
      <CardContent>
        <form className="grid gap-4" onSubmit={makeAssembly}>
          {boards.length === 0 ? (
            <div className="grid justify-items-center gap-2 rounded-lg border border-dashed border-input p-8 text-sm text-muted-foreground">
              <Layers className="size-6 text-primary" aria-hidden />
              Drop a .kicad_pcb file here or choose Add Boards.
            </div>
          ) : (
            <ol className="grid gap-2" aria-label="Boards in front-to-back order">
              {boards.map((board, index) => (
                <li key={board.file}>
                  <div className="flex items-center gap-2 rounded-lg border bg-background p-2">
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-sm font-medium" title={board.file}>{boardLabel(board.file)}</div>
                      <div className="truncate text-muted-foreground">{filename(board.file)}</div>
                    </div>
                    <span className="text-muted-foreground">{stackPosition(index, boards.length)}</span>
                    {([{ direction: -1, Icon: ArrowUp, end: index === 0, toward: "front" },
                      { direction: 1, Icon: ArrowDown, end: index === boards.length - 1, toward: "rear" }]).map(({ direction, Icon, end, toward }) => (
                      <Button key={direction} type="button" variant="outline" size="icon-lg" aria-label={`Move ${boardLabel(board.file)} toward the ${toward}`}
                        disabled={busy || end} onClick={() => onMove(index, direction)}><Icon /></Button>
                    ))}
                    <Button type="button" variant="ghost" size="icon-lg" aria-label={`Remove ${boardLabel(board.file)}`}
                      disabled={busy} onClick={() => onRemove(index)}><X /></Button>
                  </div>
                  {boards[index + 1] && (
                    <div className="queue-gap">
                      <NumberField label="Clear gap (mm)" aria-label={`Clear gap from ${boardLabel(board.file)} to ${boardLabel(boards[index + 1].file)} (mm)`}
                        value={board.gapMm} min={0} onValue={(value) => onGap(index, value)} />
                    </div>
                  )}
                </li>
              ))}
            </ol>
          )}
          <div className="flex flex-wrap items-end gap-2">
            <label className="field flex-1">
              <span>Project name</span>
              <Input name="name" maxLength={100} placeholder={boards.length ? boardLabel(boards[0].file) : "My assembly"} disabled={busy} />
            </label>
            <Button type="submit" size="lg" disabled={busy || !boards.length}>Make Assembly</Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

function BoardFields({ board, index, position, zMm, onChange }: {
  board: BoardSettings;
  index: number;
  position: string;
  zMm?: number;
  onChange: (patch: Partial<BoardSettings>) => void;
}) {
  const gap = board.spacing_mm;
  const [x, y, z] = board.offset_mm ?? [0, 0, 0];
  const [originX, originY] = board.origin_mm ?? [0, 0];
  const [rx, ry, rz] = board.rotation_deg ?? [0, 0, 0];
  return (
    <Collapsible defaultOpen={position === "Front"} className="settings-board" data-setup-disclosure="">
      <Disclosure setup>
        <span className="min-w-0 flex-1 truncate text-left">{board.label || boardLabel(board.file)}</span>
        {position && <span className="text-muted-foreground">{position}</span>}
      </Disclosure>
      <CollapsibleContent keepMounted className="grid gap-3 p-3">
        <label className="field">
          <span>Board name</span>
          <Input defaultValue={board.label ?? boardLabel(board.file)} required maxLength={100} onChange={(event) => {
            const label = event.currentTarget.value.trim();
            event.currentTarget.setCustomValidity(label ? "" : "Enter a board name.");
            onChange({ label });
          }} />
        </label>
        <div className="field-row">
          <NumberField label="X offset (mm)" value={x} onValue={(value) => onChange({ offset_mm: [value, y, z] })} />
          <NumberField label="Y offset (mm)" value={y} onValue={(value) => onChange({ offset_mm: [x, value, z] })} />
        </div>
        <div className="field-row">
          {index > 0 && (
            <label className="field">
              <span>Z placement</span>
              <NativeSelect className="w-full" value={gap === undefined ? "absolute" : "gap"} onChange={(event) => {
                const useGap = event.currentTarget.value === "gap";
                onChange({ spacing_mm: useGap ? DEFAULT_GAP_MM : undefined, offset_mm: [x, y, useGap ? 0 : (zMm ?? 0)] });
              }}>
                <NativeSelectOption value="gap">Clear gap</NativeSelectOption>
                <NativeSelectOption value="absolute">Absolute Z</NativeSelectOption>
              </NativeSelect>
            </label>
          )}
          {gap === undefined ? (
            <NumberField key="absolute" label="Z offset (mm)" value={z} onValue={(value) => onChange({ offset_mm: [x, y, value] })} />
          ) : (
            <NumberField key="gap" label="Gap to board behind (mm)" value={gap} min={0} onValue={(value) => onChange({ spacing_mm: value })} />
          )}
        </div>
        <Collapsible data-setup-disclosure="">
          <Disclosure setup>Origin and rotation</Disclosure>
          <CollapsibleContent keepMounted className="grid gap-2 pt-2">
            <div className="field-row">
              <NumberField label="Origin X (mm)" value={originX} onValue={(value) => onChange({ origin_mm: [value, originY] })} />
              <NumberField label="Origin Y (mm)" value={originY} onValue={(value) => onChange({ origin_mm: [originX, value] })} />
            </div>
            <div className="field-row">
              <NumberField label="Rotate X (°)" value={rx} onValue={(value) => onChange({ rotation_deg: [value, ry, rz] })} />
              <NumberField label="Rotate Y (°)" value={ry} onValue={(value) => onChange({ rotation_deg: [rx, value, rz] })} />
              <NumberField label="Rotate Z (°)" value={rz} onValue={(value) => onChange({ rotation_deg: [rx, ry, value] })} />
            </div>
            <CheckRow checked={board.include_dnp ?? true} onChange={(include_dnp) => onChange({ include_dnp })}>Include DNP parts</CheckRow>
          </CollapsibleContent>
        </Collapsible>
      </CollapsibleContent>
    </Collapsible>
  );
}

export function BoardSettingsList({ settings, zPositions, onChange }: {
  settings: ProjectSettings;
  zPositions: Map<string, number>;
  onChange: (id: string, patch: Partial<BoardSettings>) => void;
}) {
  return (
    <div className="grid gap-2">
      {[...settings.boards].reverse().map((board, frontIndex) => (
        <BoardFields key={board.id} board={board} index={settings.boards.length - frontIndex - 1}
          position={stackPosition(frontIndex, settings.boards.length)} zMm={zPositions.get(board.id)}
          onChange={(patch) => onChange(board.id, patch)} />
      ))}
    </div>
  );
}
