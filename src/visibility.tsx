import { useState, type FormEvent } from "react";
import { Focus, Pencil, Plus } from "lucide-react";
import { Button } from "./components/ui/button";
import { Collapsible, CollapsibleContent } from "./components/ui/collapsible";
import { Input } from "./components/ui/input";
import { CheckRow, Disclosure } from "./controls";
import type { Part, PreviewBoard } from "./preview";
import type { BoardSettings, ComponentGroup } from "./setup";

export type Appearance = {
  hidden: Set<string>;
  solderHidden: Set<string>;
  highlights: Set<string>;
};

type VisibilityState = Appearance & {
  onShow: (kind: "hidden" | "solderHidden", ids: string[], show: boolean) => void;
  onHighlight: (ids: string[]) => void;
};

function ShowControl({ ids, name, state, solder = false }: {
  ids: string[];
  name: string;
  state: VisibilityState;
  solder?: boolean;
}) {
  const kind = solder ? "solderHidden" : "hidden";
  const shown = ids.filter((id) => !state[kind].has(id)).length;
  return (
    <CheckRow label={solder ? `Show solder for ${name}` : `Show ${name}`}
      checked={shown > 0 && shown === ids.length} indeterminate={shown > 0 && shown < ids.length}
      className={solder ? "text-muted-foreground" : "min-w-0 flex-1"}
      disabled={!ids.length} onChange={(show) => state.onShow(kind, ids, show)}>
      <span className="truncate" title={name}>{solder ? "Solder" : name}</span>
    </CheckRow>
  );
}

function OutlineButton({ ids, label, state }: {
  ids: string[];
  label: string;
  state: VisibilityState;
}) {
  const count = ids.filter((id) => state.highlights.has(id)).length;
  return (
    <Button type="button" variant="ghost" size="icon-lg" aria-label={label} title={label}
      className="aria-pressed:bg-primary/15 aria-pressed:text-primary aria-[pressed=mixed]:text-primary"
      disabled={!ids.length} aria-pressed={count === 0 ? false : count === ids.length ? true : "mixed"}
      onClick={() => state.onHighlight(ids)}>
      <Focus />
    </Button>
  );
}

function GroupEditor({ parts, group, onSave, onCancel, onRemove }: {
  parts: Part[];
  group?: ComponentGroup;
  onSave: (group: ComponentGroup) => void;
  onCancel: () => void;
  onRemove?: () => void;
}) {
  const [name, setName] = useState(group?.name ?? "");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState(() => new Set(group?.refs.filter((ref) => parts.some((part) => part.label === ref))));
  const query = search.trim().toLowerCase();
  const matches = parts.filter((part) => [part.label, part.value, part.footprint].some((value) => value?.toLowerCase().includes(query)));
  const allSelected = matches.length > 0 && matches.every((part) => selected.has(part.label));

  function select(refs: string[], checked: boolean) {
    setSelected((previous) => {
      const next = new Set(previous);
      for (const ref of refs) {
        if (checked) next.add(ref);
        else next.delete(ref);
      }
      return next;
    });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (name.trim() && selected.size) onSave({ name: name.trim(), refs: [...selected] });
  }

  return (
    <form className="group-editor" onSubmit={submit}>
      <Input aria-label="Group name" placeholder="Group name, e.g. LEDs" value={name} required maxLength={80}
        onChange={(event) => setName(event.currentTarget.value)} autoFocus />
      <Input type="search" aria-label="Filter components" placeholder="Filter by reference, value or footprint" value={search}
        onChange={(event) => setSearch(event.currentTarget.value)} />
      <div className="flex items-center justify-between gap-2">
        <Button type="button" variant="outline" disabled={!matches.length}
          onClick={() => select(matches.map((part) => part.label), !allSelected)}>
          {allSelected ? "Clear matches" : "Select matches"}
        </Button>
        <span className="text-muted-foreground">{selected.size} selected</span>
      </div>
      <div className="max-h-52 overflow-auto">
        {matches.length === 0 && <p className="px-2 text-muted-foreground">No matching components.</p>}
        {matches.map((part) => {
          const detail = part.value && part.value !== part.label ? part.value : part.footprint;
          return (
            <CheckRow key={part.id} checked={selected.has(part.label)} onChange={(checked) => select([part.label], checked)}>
              <span className="truncate" title={part.footprint}>{part.label}{detail && ` · ${detail}`}</span>
            </CheckRow>
          );
        })}
      </div>
      <div className="flex flex-wrap gap-1">
        <Button type="submit" disabled={!selected.size || !name.trim()}>{group ? "Save Group" : "Add Group"}</Button>
        <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>
        {onRemove && <Button type="button" variant="destructive" onClick={onRemove}>Remove Group</Button>}
      </div>
    </form>
  );
}

function PartRow({ part, state }: { part: Part; state: VisibilityState }) {
  const models = part.models ?? [];
  const row = (
    <div className="tree-row border-t">
      {models.length > 0 && <Disclosure label={`Expand or collapse models for ${part.label}`} />}
      <ShowControl ids={[part.id]} name={part.label} state={state} />
      <ShowControl ids={[part.id]} name={part.label} state={state} solder />
      {part.mount !== "smd" && <OutlineButton ids={[part.id]} label={`Outline ${part.label}`} state={state} />}
    </div>
  );
  if (!models.length) return row;
  return (
    <Collapsible>
      {row}
      <CollapsibleContent className="tree-children">
        {models.map((model) => (
          <div className="tree-row border-t" key={model.id}>
            <ShowControl ids={[model.id]} name={model.label} state={state} />
            {part.mount !== "smd" && <OutlineButton ids={[model.id]} label={`Outline ${model.label}`} state={state} />}
          </div>
        ))}
      </CollapsibleContent>
    </Collapsible>
  );
}

function Folder({ name, parts, state, onEdit }: {
  name: string;
  parts: Part[];
  state: VisibilityState;
  onEdit?: () => void;
}) {
  const ids = parts.map((part) => part.id);
  return (
    <Collapsible className="tree-folder">
      <div className="tree-row">
        <Disclosure label={`Expand or collapse ${name}`} />
        <ShowControl ids={ids} name={name} state={state} />
        <span className="mr-1 text-xs tabular-nums text-muted-foreground">{parts.length}</span>
        <ShowControl ids={ids} name={`group ${name}`} state={state} solder />
        <OutlineButton ids={ids} label={`Outline group ${name}`} state={state} />
      </div>
      <CollapsibleContent className="tree-children">
        {onEdit && (
          <Button type="button" variant="ghost" size="lg" aria-label={`Edit group ${name}`} onClick={onEdit}>
            <Pencil /> Edit Group
          </Button>
        )}
        {parts.map((part) => <PartRow key={part.id} part={part} state={state} />)}
      </CollapsibleContent>
    </Collapsible>
  );
}

function BoardBranch({ board, config, state, onGroupsChange }: {
  board: PreviewBoard;
  config?: BoardSettings;
  state: VisibilityState;
  onGroupsChange: (id: string, groups: ComponentGroup[]) => void;
}) {
  const [editing, setEditing] = useState<number>();
  const groups = config?.component_groups ?? [];
  const controllableParts = board.parts.filter((part) => part.mount !== "smd");
  const smdParts = board.parts.filter((part) => part.mount === "smd");
  const grouped = new Set<string>();
  const folders = groups.map((group) => {
    const parts = controllableParts.filter((part) => group.refs.includes(part.label) && !grouped.has(part.label));
    for (const part of parts) grouped.add(part.label);
    return parts;
  });
  const ungrouped = controllableParts.filter((part) => !grouped.has(part.label));
  const throughHole = ungrouped.filter((part) => part.mount === "through-hole");
  const otherParts = ungrouped.filter((part) => part.mount !== "through-hole");

  function saveGroup(index: number, next: ComponentGroup) {
    const refs = new Set(next.refs);
    const updated = groups.map((group, other) => other === index ? next : {
      ...group, refs: group.refs.filter((ref) => !refs.has(ref)),
    });
    if (index === groups.length) updated.push(next);
    onGroupsChange(board.id, updated);
    setEditing(undefined);
  }

  return (
    <Collapsible className="tree-board">
      <div className="tree-row font-medium">
        <Disclosure label={`Expand or collapse ${board.label}`} />
        <ShowControl ids={[board.id]} name={board.label} state={state} />
      </div>
      <CollapsibleContent className="grid gap-1 px-2 pb-2">
        {config && (controllableParts.length > 0 || groups.length > 0) && (
          <div>
            {controllableParts.length > 0 && (
              <Button type="button" variant="ghost" size="lg" onClick={() => setEditing(groups.length)}><Plus /> New Group</Button>
            )}
            {editing !== undefined && (
              <GroupEditor key={editing} parts={controllableParts} group={groups[editing]}
                onSave={(group) => saveGroup(editing, group)} onCancel={() => setEditing(undefined)}
                onRemove={editing < groups.length ? () => {
                  onGroupsChange(board.id, groups.filter((_, index) => index !== editing));
                  setEditing(undefined);
                } : undefined} />
            )}
          </div>
        )}
        {throughHole.map((part) => <PartRow key={part.id} part={part} state={state} />)}
        {otherParts.length > 0 && <Folder name="Other" parts={otherParts} state={state} />}
        {groups.map((group, index) => (
          <Folder key={index} name={group.name} parts={folders[index]} state={state} onEdit={() => setEditing(index)} />
        ))}
        {smdParts.length > 0 && (
          <Collapsible>
            <Disclosure label={`SMD overrides for ${board.label}`}>
              <span className="text-muted-foreground">SMD overrides</span>
            </Disclosure>
            <CollapsibleContent className="tree-children">
              {smdParts.map((part) => <PartRow key={part.id} part={part} state={state} />)}
            </CollapsibleContent>
          </Collapsible>
        )}
      </CollapsibleContent>
    </Collapsible>
  );
}

export function VisibilityTree({ boards, settings, state, onGroupsChange }: {
  boards: PreviewBoard[];
  settings: BoardSettings[];
  state: VisibilityState;
  onGroupsChange: (id: string, groups: ComponentGroup[]) => void;
}) {
  return (
    <div className="grid gap-2">
      {[...boards].reverse().map((board) => (
        <BoardBranch key={board.id} board={board} config={settings.find((item) => item.id === board.id)}
          state={state} onGroupsChange={onGroupsChange} />
      ))}
    </div>
  );
}
