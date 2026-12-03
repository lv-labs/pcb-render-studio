// Initialize React Refresh through a module for the Tauri webview CSP.
import "@vitejs/plugin-react/preamble";
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { invoke } from "@tauri-apps/api/core";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open, save } from "@tauri-apps/plugin-dialog";
import { CircuitBoard, Download, FolderOpen, Layers, Plus, RotateCcw, Save } from "lucide-react";
import { Button } from "./components/ui/button";
import { NativeSelect, NativeSelectOption } from "./components/ui/native-select";
import { Preview, type Project } from "./preview";
import { AssemblyQueue, BoardSettingsList } from "./project-setup";
import { addBoards, boardLabel, DEFAULT_GAP_MM, type BoardSettings, type ProjectSettings, type QueuedBoard } from "./setup";
import { VisibilityTree, type Appearance } from "./visibility";
import "./index.css";

type ImportRequest = { project: ProjectSettings } | { files: string[] };

const emptyAppearance = (): Appearance => ({
  hidden: new Set(),
  solderHidden: new Set(),
  highlights: new Set(),
});

function App() {
  const [project, setProject] = useState<Project>();
  const [draft, setDraft] = useState<ProjectSettings>();
  const [projectFile, setProjectFile] = useState<string>();
  const [queuedBoards, setQueuedBoards] = useState<QueuedBoard[]>([]);
  const [panel, setPanel] = useState<"setup" | "visibility">("setup");
  const [frame, setFrame] = useState<number>();
  const [customCamera, setCustomCamera] = useState(false);
  const [appearance, setAppearance] = useState(emptyAppearance);
  const [status, setStatus] = useState({ text: "Ready to import", error: false });
  const [needsBuild, setNeedsBuild] = useState(false);
  const [busy, setBusy] = useState(false);
  const [session, setSession] = useState(0);
  const [dragging, setDragging] = useState(false);
  const operation = useRef(false);
  const viewport = useRef<HTMLDivElement>(null);
  const setup = useRef<HTMLFormElement>(null);
  const preview = useRef<Preview | null>(null);
  const view = project?.views.find((item) => item.frame === frame) ?? project?.views[0];

  function message(text: string, error = false) {
    setStatus({ text, error });
  }

  function setWorking(working: boolean) {
    operation.current = working;
    setBusy(working);
  }

  function showParts(kind: "hidden" | "solderHidden", ids: string[], show: boolean) {
    setAppearance((previous) => {
      const next = new Set(previous[kind]);
      for (const id of ids) {
        if (show) next.delete(id);
        else next.add(id);
      }
      return { ...previous, [kind]: next };
    });
  }

  function toggleHighlights(ids: string[]) {
    if (operation.current || !ids.length) return;
    setAppearance((previous) => {
      const next = new Set(previous.highlights);
      const clear = ids.every((id) => next.has(id));
      for (const id of ids) {
        if (clear) next.delete(id);
        else next.add(id);
      }
      return { ...previous, highlights: next };
    });
  }

  useLayoutEffect(() => {
    preview.current?.setInteractive(!busy && Boolean(project));
  }, [busy, project]);

  useLayoutEffect(() => {
    if (view) preview.current?.update(view, appearance.hidden, appearance.solderHidden, appearance.highlights);
  }, [project, view, appearance]);

  function patchBoard(id: string, patch: Partial<BoardSettings>, rebuild = true) {
    setDraft((settings) => settings && {
      ...settings,
      boards: settings.boards.map((board) => board.id === id ? { ...board, ...patch } : board),
    });
    if (rebuild) setNeedsBuild(true);
  }

  function queueBoards(files: string[]) {
    if (operation.current) return;
    if (files.some((path) => !/\.kicad_pcb$/i.test(path))) {
      message("Drop KiCad board files or open a Studio project.", true);
      return;
    }
    if (draft) {
      const next = { ...draft, boards: [...draft.boards] };
      addBoards(next, files);
      if (next.boards.length === draft.boards.length) {
        message("Those boards are already in the assembly.");
        return;
      }
      setDraft(next);
      setNeedsBuild(true);
      setPanel("setup");
      message("Boards added to the setup.");
      return;
    }

    const existing = new Set(queuedBoards.map((board) => board.file));
    const added = [...new Set(files)].filter((file) => !existing.has(file));
    const next = [...queuedBoards, ...added.map((file) => ({ file, gapMm: DEFAULT_GAP_MM }))];
    setQueuedBoards(next);
    message(`${next.length} ${next.length === 1 ? "board" : "boards"} queued`);
  }

  function settingsAreValid() {
    const invalid = setup.current?.querySelector<HTMLInputElement>("input:invalid");
    if (!invalid) return true;
    flushSync(() => {
      setPanel("setup");
      for (let row = invalid.closest("[data-setup-disclosure]"); row; row = row.parentElement?.closest("[data-setup-disclosure]") ?? null) {
        row.querySelector<HTMLButtonElement>(':scope > [data-setup-trigger][aria-expanded="false"]')?.click();
      }
    });
    requestAnimationFrame(() => invalid.reportValidity());
    return false;
  }

  async function build(request: ImportRequest, trackView = false, sourceFile?: string) {
    if (operation.current) return;
    setWorking(true);
    message(sourceFile ? "Opening project…" : "Building assembly with KiCad and Blender…");
    let workspaceChanged = false;
    try {
      const next = await invoke<Project>("import_project", {
        request: { ...request, cacheFile: trackView ? projectFile : undefined },
      });
      workspaceChanged = true;
      const asset = await invoke<ArrayBuffer>("preview_asset");
      if (!preview.current) {
        preview.current = new Preview(viewport.current!, (id) => toggleHighlights([id]),
          () => setCustomCamera(preview.current?.hasCustomCamera ?? false));
      }
      await preview.current.load(next, asset);
      setProject(next);
      setDraft(next.settings);
      setNeedsBuild(false);
      setQueuedBoards([]);
      if (!trackView) {
        setProjectFile(sourceFile);
        setAppearance(emptyAppearance());
        setSession((current) => current + 1);
      }
      setFrame(trackView && next.views.some((item) => item.frame === frame) ? frame : next.views[0]?.frame);
      setPanel("setup");
      message(next.fromCache
        ? "Opened the saved assembly without rebuilding."
        : "Two fingers to pan. Click-drag to rotate. Pinch or ⌘ + two fingers to zoom. Click a component to outline it.");
      return next.settings;
    } catch (error) {
      if (workspaceChanged && project) setNeedsBuild(true);
      message(String(error), true);
    } finally {
      setWorking(false);
    }
  }

  const onDrop = useRef<(paths: string[]) => void>(() => {});
  useLayoutEffect(() => {
    onDrop.current = (paths) => {
      if (paths.length === 1 && /\.(pcbstudio|json)$/i.test(paths[0])) {
        void build({ files: paths }, false, paths[0]);
      } else {
        queueBoards(paths);
      }
    };
  });
  useEffect(() => {
    let active = true;
    const listener = getCurrentWebview().onDragDropEvent(({ payload }) => {
      if (!active) return;
      setDragging(payload.type === "over" || payload.type === "enter");
      if (payload.type === "drop") onDrop.current(payload.paths);
    });
    void listener.catch((error) => {
      if (active) message(String(error), true);
    });
    return () => {
      active = false;
      void listener.then((unlisten) => unlisten(), () => {});
    };
  }, []);

  async function chooseBoards() {
    try {
      const files = await open({ multiple: true, filters: [{ name: "KiCad boards", extensions: ["kicad_pcb"] }] });
      if (Array.isArray(files) && files.length) queueBoards(files);
    } catch (error) {
      message(String(error), true);
    }
  }

  async function chooseProject() {
    try {
      const file = await open({ filters: [{ name: "Render projects", extensions: ["pcbstudio", "json"] }] });
      if (typeof file === "string") await build({ files: [file] }, false, file);
    } catch (error) {
      message(String(error), true);
    }
  }

  function makeAssembly(name: string) {
    if (!queuedBoards.length) return;
    const next: ProjectSettings = { name: name || boardLabel(queuedBoards[0].file), boards: [] };
    // The queue is front-first. The renderer starts at the rear.
    const stack = [...queuedBoards].reverse();
    addBoards(next, stack.map((board) => board.file));
    for (const [index, board] of next.boards.entries()) {
      if (index) board.spacing_mm = stack[index].gapMm;
    }
    void build({ project: next });
  }

  function moveBoard(index: number, direction: number) {
    setQueuedBoards((boards) => {
      const next = [...boards];
      const other = index + direction;
      [next[index], next[other]] = [next[other], next[index]];
      return next;
    });
  }

  function updateAssembly(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (draft && settingsAreValid()) void build({ project: draft }, true);
  }

  async function saveProject() {
    if (!draft || operation.current || !settingsAreValid()) return;
    setWorking(true);
    try {
      const defaultName = `${draft.name.toLowerCase().replace(/[^a-z0-9]+/g, "-") || "assembly"}.pcbstudio`;
      const file = await save({
        defaultPath: projectFile?.replace(/\.json$/i, ".pcbstudio") ?? defaultName,
        filters: [
          { name: "PCB Render Studio project", extensions: ["pcbstudio"] },
          { name: "Renderer settings", extensions: ["json"] },
        ],
      });
      if (!file) return;
      const snapshot = /\.pcbstudio$/i.test(file);
      let settings = draft;
      if (snapshot && needsBuild) {
        setWorking(false);
        const rebuilt = await build({ project: draft }, true);
        if (!rebuilt) return;
        settings = rebuilt;
        setWorking(true);
      }
      const cached = await invoke<boolean>("save_project", { request: { file, project: settings } });
      setProjectFile(file);
      message(snapshot
        ? `Saved the assembled stack. ${file}`
        : cached ? `Saved project settings and cached the assembly. ${file}` : `Saved project settings. ${file}`);
    } catch (error) {
      message(String(error), true);
    } finally {
      setWorking(false);
    }
  }

  async function exportImage() {
    if (!project || !view || operation.current || needsBuild) return;
    const camera = preview.current?.cameraOverride();
    const name = camera ? "Custom View" : view.name;
    const filename = `${project.name}-${name}`.toLowerCase().replace(/[^a-z0-9]+/g, "-");
    setWorking(true);
    try {
      const file = await save({ defaultPath: `${filename}.png`, filters: [{ name: "PNG image", extensions: ["png"] }] });
      if (!file) return;
      message(`Rendering ${name}…`);
      await invoke("export_image", { request: {
        file, frame: view.frame, hidden: [...appearance.hidden], solder_hidden: [...appearance.solderHidden],
        highlights: [...appearance.highlights], camera,
      } });
      message(`Saved ${file}`);
    } catch (error) {
      message(String(error), true);
    } finally {
      setWorking(false);
    }
  }

  return (
    <div className="studio-shell">
      <header className="studio-header">
        <h1 className="flex items-center gap-2 font-heading text-base font-semibold">
          <CircuitBoard className="size-5 text-primary" aria-hidden /> PCB Render Studio
        </h1>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="lg" variant="ghost" disabled={busy} onClick={chooseProject}><FolderOpen /> Open Project</Button>
          <Button type="button" size="lg" variant="outline" disabled={busy} onClick={chooseBoards}><Plus /> Add Boards</Button>
          {draft && <Button type="button" size="lg" variant="outline" disabled={busy} onClick={saveProject}><Save /> Save Project</Button>}
          {project && (
            <Button type="button" size="lg" disabled={busy || needsBuild || !view} onClick={exportImage}><Download /> Export PNG</Button>
          )}
        </div>
      </header>

      <main className="studio-main" data-project={Boolean(project)}>
        {project && draft && (
          <aside className="sidebar" aria-label="Assembly controls">
            <nav className="panel-switcher" aria-label="Assembly panel">
              <Button type="button" size="lg" variant={panel === "setup" ? "secondary" : "ghost"} aria-pressed={panel === "setup"} onClick={() => setPanel("setup")}><Layers /> Setup</Button>
              <Button type="button" size="lg" variant={panel === "visibility" ? "secondary" : "ghost"} aria-pressed={panel === "visibility"} onClick={() => setPanel("visibility")}>Visibility</Button>
            </nav>
            <form ref={setup} className="sidebar-panel" hidden={panel !== "setup"} inert={busy} noValidate onSubmit={updateAssembly}
              onInput={(event) => {
                const input = event.target;
                if (input instanceof HTMLInputElement && !input.validity.valid) setNeedsBuild(true);
              }}>
              <h2 className="panel-title">Board stack</h2>
              <BoardSettingsList key={session} settings={draft} zPositions={new Map(project.boards.map((board) => [board.id, board.zMm]))} onChange={patchBoard} />
              <div className="setup-actions">
                {needsBuild && <p className="text-muted-foreground">Update the assembly to preview and render these changes.</p>}
                <Button type="submit" size="lg" disabled={busy}>Update Assembly</Button>
              </div>
            </form>
            <section className="sidebar-panel" hidden={panel !== "visibility"} inert={busy}>
              <h2 className="panel-title">Board and component visibility</h2>
              <VisibilityTree key={session} boards={project.boards} settings={draft.boards}
                state={{ ...appearance, onShow: showParts, onHighlight: toggleHighlights }}
                onGroupsChange={(id, component_groups) => patchBoard(id, { component_groups }, false)} />
            </section>
          </aside>
        )}

        <section className="workspace" aria-label="Preview">
          {project && (
            <div className="workspace-bar">
              <span className="min-w-0 flex-1 truncate font-heading font-semibold" title={project.name}>{project.name}</span>
              {customCamera && <span className="whitespace-nowrap text-primary">Custom view</span>}
              <label htmlFor="view" className="text-muted-foreground">View</label>
              <NativeSelect id="view" className="max-w-[45%]" disabled={busy || !view} value={view?.frame ?? ""} onChange={(event) => {
                preview.current?.resetCamera();
                setFrame(Number(event.currentTarget.value));
              }}>
                {project.views.map((item) => <NativeSelectOption value={item.frame} key={item.frame}>{item.name}</NativeSelectOption>)}
              </NativeSelect>
              <Button type="button" variant="outline" size="lg" disabled={busy || !customCamera}
                aria-label="Reset to the selected saved view" title="Reset to the selected saved view" onClick={() => preview.current?.resetCamera()}>
                <RotateCcw /> Reset View
              </Button>
            </div>
          )}
          <div className="stage" data-dragging={dragging}>
            {!project && (
              <div className="queue-layout" inert={busy}>
                <AssemblyQueue boards={queuedBoards} busy={busy} onMove={moveBoard} onMake={makeAssembly}
                  onRemove={(index) => setQueuedBoards((boards) => boards.filter((_, other) => index !== other))}
                  onGap={(index, gapMm) => setQueuedBoards((boards) => boards.map((board, other) => other === index ? { ...board, gapMm } : board))} />
              </div>
            )}
            <div className="viewport" hidden={!project} ref={viewport} />
          </div>
          <footer className="workspace-footer">
            <p className="studio-status" role="status" data-error={status.error}>{status.text}</p>
            {appearance.highlights.size > 0 && <span className="shrink-0">{appearance.highlights.size} highlighted</span>}
          </footer>
        </section>
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
