import { useLayoutEffect, useRef, useState } from "react";
import { Check, Download, GripVertical, Pencil, Plus, Trash2, X } from "lucide-react";
import { Button } from "./components/ui/button";
import { Input } from "./components/ui/input";
import type { TimelineEntry } from "./setup";

type DropTarget = { id: string; after: boolean };

export function Timeline({ entries, selectedId, busy, canAdd, canRender, onAdd, onRenderAll, onSelect, onRename, onDelete, onMove }: {
  entries: TimelineEntry[];
  selectedId?: string;
  busy: boolean;
  canAdd: boolean;
  canRender: boolean;
  onAdd: () => void;
  onRenderAll: () => void;
  onSelect: (entry: TimelineEntry) => void;
  onRename: (id: string, name: string) => void;
  onDelete: (id: string) => void;
  onMove: (id: string, target: DropTarget) => void;
}) {
  const [editing, setEditing] = useState<{ id: string; name: string }>();
  const [drop, setDrop] = useState<DropTarget>();
  const drag = useRef<{ id: string; pointerId: number } | null>(null);
  const strip = useRef<HTMLOListElement>(null);
  const selectedRow = useRef<HTMLLIElement>(null);

  useLayoutEffect(() => {
    selectedRow.current?.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [selectedId]);

  function findDropTarget(x: number, y: number, scroll = false): DropTarget | undefined {
    const list = strip.current;
    if (!list || !drag.current) return;
    const bounds = list.getBoundingClientRect();
    if (y < bounds.top || y > bounds.bottom || x < bounds.left || x > bounds.right) return;
    if (scroll) {
      const edge = 24;
      if (x < bounds.left + edge) list.scrollLeft -= edge / 2;
      else if (x > bounds.right - edge) list.scrollLeft += edge / 2;
    }

    const rows = Array.from(list.querySelectorAll<HTMLLIElement>("[data-timeline-id]"));
    const row = rows.find((item) => x < item.getBoundingClientRect().right) ?? rows.at(-1);
    const id = row?.dataset.timelineId;
    if (!row || !id || id === drag.current.id) return;
    const rect = row.getBoundingClientRect();
    return { id, after: x >= rect.left + rect.width / 2 };
  }

  function endDrag() {
    drag.current = null;
    setDrop(undefined);
  }

  return (
    <section className="timeline-panel" aria-labelledby="timeline-title">
      <div className="flex items-center justify-between gap-2">
        <h2 id="timeline-title" className="panel-title">Timeline</h2>
        <div className="flex flex-wrap justify-end gap-2">
          <Button type="button" variant="outline" disabled={busy || !canAdd} onClick={onAdd}>
            <Plus /> Add to Timeline
          </Button>
          <Button type="button" variant="outline" disabled={busy || !canRender || !entries.length} onClick={onRenderAll}>
            <Download /> Render All
          </Button>
        </div>
      </div>
      {entries.length > 0 && (
        <ol ref={strip} className="timeline-strip">
          {entries.map((entry, index) => {
            const selected = selectedId === entry.id;
            const target = drop?.id === entry.id ? (drop.after ? "after" : "before") : undefined;
            return (
              <li key={entry.id} ref={selected ? selectedRow : undefined} data-timeline-id={entry.id}
                data-drop={target} className="timeline-entry">
                {editing?.id === entry.id ? (
                  <form className="flex min-w-0 flex-1 items-center gap-1" onSubmit={(event) => {
                    event.preventDefault();
                    const name = editing.name.trim();
                    if (name && !busy) {
                      onRename(entry.id, name);
                      setEditing(undefined);
                    }
                  }} onKeyDown={(event) => {
                    if (event.key === "Escape") setEditing(undefined);
                  }}>
                    <Input aria-label="Timeline entry name" value={editing.name} maxLength={80} required autoFocus disabled={busy}
                      onChange={(event) => setEditing({ id: entry.id, name: event.currentTarget.value })} />
                    <Button type="submit" variant="ghost" size="icon" aria-label="Save name" disabled={busy || !editing.name.trim()}><Check /></Button>
                    <Button type="button" variant="ghost" size="icon" aria-label="Cancel rename" onClick={() => setEditing(undefined)}><X /></Button>
                  </form>
                ) : (
                  <>
                    <Button type="button" variant="ghost" size="icon" disabled={busy}
                      aria-label={`Reorder ${entry.name}`} title="Drag to reorder or use the arrow keys"
                      className="touch-none cursor-grab active:cursor-grabbing"
                      onPointerDown={(event) => {
                        if (event.button !== 0 || drag.current) return;
                        drag.current = { id: entry.id, pointerId: event.pointerId };
                        event.currentTarget.setPointerCapture(event.pointerId);
                      }}
                      onPointerMove={(event) => {
                        if (drag.current?.pointerId === event.pointerId) setDrop(findDropTarget(event.clientX, event.clientY, true));
                      }}
                      onPointerUp={(event) => {
                        if (drag.current?.pointerId !== event.pointerId) return;
                        const target = findDropTarget(event.clientX, event.clientY);
                        if (target && !busy) onMove(entry.id, target);
                        endDrag();
                      }}
                      onLostPointerCapture={endDrag}
                      onKeyDown={(event) => {
                        if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
                        event.preventDefault();
                        const after = event.key === "ArrowRight";
                        const neighbor = entries[index + (after ? 1 : -1)];
                        if (neighbor) onMove(entry.id, { id: neighbor.id, after });
                      }}><GripVertical /></Button>
                    <Button type="button" variant={selected ? "secondary" : "ghost"} aria-pressed={selected}
                      className="min-w-0 flex-1 justify-start aria-pressed:text-primary" title={entry.name}
                      disabled={busy} onClick={() => onSelect(entry)}><span className="truncate">{entry.name}</span></Button>
                    <Button type="button" variant="ghost" size="icon" disabled={busy} aria-label={`Rename ${entry.name}`} title="Rename"
                      onClick={() => setEditing({ id: entry.id, name: entry.name })}><Pencil /></Button>
                    <Button type="button" variant="ghost" size="icon" disabled={busy} aria-label={`Delete ${entry.name}`} title="Delete"
                      className="hover:text-destructive" onClick={() => onDelete(entry.id)}><Trash2 /></Button>
                  </>
                )}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
