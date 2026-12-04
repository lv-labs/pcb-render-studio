// Initialize React Refresh through a module for the Tauri webview CSP.
import "@vitejs/plugin-react/preamble";
import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { flushSync } from "react-dom";
import { Channel, invoke } from "@tauri-apps/api/core";
import { getCurrentWebview } from "@tauri-apps/api/webview";
import { open, save } from "@tauri-apps/plugin-dialog";
import { CircuitBoard, Download, FolderOpen, Layers, Plus, RotateCcw, Save } from "lucide-react";
import { Button } from "./components/ui/button";
import { NativeSelect, NativeSelectOption } from "./components/ui/native-select";
import { Preview, type Project } from "./preview";
import { AssemblyQueue, BoardSettingsList } from "./project-setup";
import { addBoards, boardLabel, DEFAULT_GAP_MM, type BoardSettings, type CameraOverride, type ProjectSettings, type QueuedBoard, type TimelineEntry } from "./setup";
import { Timeline } from "./timeline";
import { VisibilityTree, type Appearance } from "./visibility";
import "./index.css";

type ImportRequest = { project: ProjectSettings } | { files: string[] };
type ViewOption = { id: string; name: string; frame: number; camera?: CameraOverride };

const RENDER_SCALES = [1, 2, 3, 4];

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
  const [selectedViewId, setSelectedViewId] = useState<string>();
  const [recalledTimelineEntry, setRecalledTimelineEntry] = useState<TimelineEntry>();
  const [customCamera, setCustomCamera] = useState(false);
  const [appearance, setAppearance] = useState(emptyAppearance);
  const [status, setStatus] = useState({ text: "Ready to import", error: false });
  const [renderStatus, setRenderStatus] = useState<{ text: string; running: boolean; error?: boolean }>();
  const [needsBuild, setNeedsBuild] = useState(false);
  const [busy, setBusy] = useState(false);
  const [session, setSession] = useState(0);
  const [dragging, setDragging] = useState(false);
  const operation = useRef(false);
  const viewport = useRef<HTMLDivElement>(null);
  const setup = useRef<HTMLFormElement>(null);
  const preview = useRef<Preview | null>(null);
  const selectedViewRow = useRef<HTMLLIElement>(null);
  const customViews = draft?.custom_views ?? [];
  const views: ViewOption[] = [
    ...(project?.views ?? []).map(({ name, frame }) => ({ id: `frame:${frame}`, name, frame })),
    ...customViews.map((item, index) => ({ ...item, id: `custom:${index}` }))
      .filter((item) => project?.views.some((view) => view.frame === item.frame)),
  ];
  const selection = views.find((item) => item.id === selectedViewId) ?? views[0];
  const activeViewId = selection?.id;
  const timeline = draft?.timeline ?? [];
  const timelineEntry = timeline.find((entry) => entry.id === recalledTimelineEntry?.id);
  const savedCamera = recalledTimelineEntry ? recalledTimelineEntry.camera : selection?.camera;
  const view = project?.views.find((item) => item.frame === (recalledTimelineEntry?.frame ?? selection?.frame)) ?? project?.views[0];
  const [renderWidth, renderHeight] = project?.renderSize ?? project?.settings.resolution ?? [1120, 1440];
  const renderScales = RENDER_SCALES.filter((scale) => Math.max(renderWidth, renderHeight) * scale <= 16384);
  const renderScale = renderScales.find((scale) => scale === draft?.render_scale) ?? 1;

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
    preview.current?.resetCamera(savedCamera);
    selectedViewRow.current?.scrollIntoView({ block: "nearest" });
  }, [project, activeViewId, recalledTimelineEntry, savedCamera]);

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
        setSelectedViewId(undefined);
        setRecalledTimelineEntry(undefined);
      }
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

  function captureView(frame: number) {
    return {
      frame,
      hidden: [...appearance.hidden],
      solder_hidden: [...appearance.solderHidden],
      highlights: [...appearance.highlights],
      camera: preview.current?.cameraOverride() ?? savedCamera,
    };
  }

  async function chooseRenderPath(choose: () => Promise<string | null>) {
    setWorking(true);
    try {
      return await choose();
    } catch (error) {
      setRenderStatus({ text: String(error), running: false, error: true });
      return null;
    } finally {
      setWorking(false);
    }
  }

  async function exportImage() {
    if (!project || !view || operation.current || needsBuild || renderStatus?.running) return;
    const request = captureView(view.frame);
    const name = customCamera ? "Custom View" : timelineEntry?.name ?? recalledTimelineEntry?.name ?? selection?.name ?? view.name;
    const filename = `${project.name}-${name}`.toLowerCase().replace(/[^a-z0-9]+/g, "-");
    const file = await chooseRenderPath(() => save({ defaultPath: `${filename}.png`, filters: [{ name: "PNG image", extensions: ["png"] }] }));
    if (!file) return;

    setRenderStatus({ text: `Rendering ${name}…`, running: true });
    try {
      await invoke("export_image", { request: { ...request, file, render_scale: renderScale } });
      setRenderStatus({ text: `Saved ${file}`, running: false });
    } catch (error) {
      setRenderStatus({ text: String(error), running: false, error: true });
    }
  }

  async function renderTimeline() {
    if (!project || !timeline.length || operation.current || needsBuild || renderStatus?.running) return;
    const entries = timeline.map(({ name, frame, camera, hidden, solder_hidden, highlights }) => ({
      name, frame, camera, hidden, solder_hidden, highlights, render_scale: renderScale,
    }));
    const folder = await chooseRenderPath(() => open({ directory: true, title: "Choose a folder for the timeline PNGs" }));
    if (!folder) return;

    let running = true;
    setRenderStatus({ text: "Starting timeline render…", running: true });
    const progress = new Channel<string>((text) => {
      if (running) setRenderStatus({ text, running: true });
    });
    try {
      const { saved, errors } = await invoke<{ saved: number; errors: string[] }>("export_timeline", {
        request: { folder, entries }, progress,
      });
      const summary = errors.length
        ? `Saved ${saved} of ${entries.length} PNGs to ${folder}.\n${errors.join("\n\n")}`
        : `Saved ${saved} ${saved === 1 ? "PNG" : "PNGs"} to ${folder}.`;
      setRenderStatus({ text: summary, running: false, error: errors.length > 0 });
    } catch (error) {
      setRenderStatus({ text: String(error), running: false, error: true });
    } finally {
      running = false;
    }
  }

  function saveView() {
    const camera = preview.current?.cameraOverride();
    if (!draft || !view || !camera || operation.current) return;
    const names = new Set(views.map((item) => item.name));
    let number = customViews.length + 1;
    while (names.has(`Custom View ${number}`)) number++;
    const saved = { name: `Custom View ${number}`, frame: view.frame, camera };
    setDraft({ ...draft, custom_views: [...customViews, saved] });
    setSelectedViewId(`custom:${customViews.length}`);
    setRecalledTimelineEntry(undefined);
  }

  function addTimelineEntry() {
    if (!draft || !view || operation.current) return;
    let number = timeline.length + 1;
    while (timeline.some((entry) => entry.id === `step:${number}` || entry.name === `Step ${number}`)) number++;
    const entry = { ...captureView(view.frame), id: `step:${number}`, name: `Step ${number}` };
    setDraft({ ...draft, timeline: [...timeline, entry] });
    setRecalledTimelineEntry(entry);
  }

  function selectTimelineEntry(entry: TimelineEntry) {
    setAppearance({
      hidden: new Set(entry.hidden),
      solderHidden: new Set(entry.solder_hidden),
      highlights: new Set(entry.highlights),
    });
    if (entry.id === recalledTimelineEntry?.id) preview.current?.resetCamera(entry.camera);
    else setRecalledTimelineEntry(entry);
  }

  function renameTimelineEntry(id: string, name: string) {
    setDraft((settings) => settings && {
      ...settings,
      timeline: settings.timeline?.map((entry) => entry.id === id ? { ...entry, name } : entry),
    });
  }

  function deleteTimelineEntry(id: string) {
    setDraft((settings) => settings && {
      ...settings,
      timeline: settings.timeline?.filter((entry) => entry.id !== id),
    });
  }

  function moveTimelineEntry(id: string, target: { id: string; after: boolean }) {
    setDraft((settings) => {
      const entries = settings?.timeline;
      if (!entries || !settings || id === target.id) return settings;
      const from = entries.findIndex((entry) => entry.id === id);
      if (from < 0) return settings;
      const next = [...entries];
      const [entry] = next.splice(from, 1);
      const destination = next.findIndex((item) => item.id === target.id);
      if (destination < 0) return settings;
      next.splice(destination + (target.after ? 1 : 0), 0, entry);
      return { ...settings, timeline: next };
    });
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
            <div className="flex items-center gap-2">
              <label className="text-xs text-muted-foreground" htmlFor="render-size">Render size</label>
              <NativeSelect id="render-size" value={renderScale} disabled={busy || renderStatus?.running}
                title="Output size for Export PNG and Render All"
                onChange={(event) => {
                  const scale = Number(event.currentTarget.value);
                  setDraft((settings) => settings && { ...settings, render_scale: scale });
                }}>
                {renderScales.map((scale) => (
                  <NativeSelectOption key={scale} value={scale}>
                    {scale}× · {renderWidth * scale} × {renderHeight * scale}
                  </NativeSelectOption>
                ))}
              </NativeSelect>
              <Button type="button" size="lg" disabled={busy || needsBuild || !view || renderStatus?.running} onClick={exportImage}>
                <Download /> {renderStatus?.running ? "Rendering…" : "Export PNG"}
              </Button>
            </div>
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
              <Button type="button" variant="outline" size="lg" disabled={busy || !customCamera}
                aria-label="Reset to the selected saved view" title="Reset to the selected saved view" onClick={() => preview.current?.resetCamera(savedCamera)}>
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
          {project && (
            <Timeline key={session} entries={timeline} selectedId={timelineEntry?.id} busy={busy} canAdd={Boolean(view)}
              canRender={!needsBuild && !renderStatus?.running} onRenderAll={renderTimeline}
              onAdd={addTimelineEntry} onSelect={selectTimelineEntry} onRename={renameTimelineEntry}
              onDelete={deleteTimelineEntry} onMove={moveTimelineEntry} />
          )}
          <footer className="workspace-footer">
            <p className="studio-status" role="status" data-error={status.error}>{status.text}</p>
            <p className="studio-status ml-auto text-right" role="status" data-error={renderStatus?.error} hidden={!renderStatus}>
              {renderStatus?.text}
            </p>
            {appearance.highlights.size > 0 && <span className="shrink-0">{appearance.highlights.size} highlighted</span>}
          </footer>
        </section>

        {project && (
          <aside className="views-panel" aria-labelledby="views-title">
            <h2 id="views-title" className="panel-title mb-2">Views</h2>
            {customCamera && (
              <Button type="button" size="lg" variant="outline" className="mb-2 w-full" disabled={busy} onClick={saveView}>
                <Plus /> Save View
              </Button>
            )}
            <ul className="grid gap-1">
              {views.map((item) => {
                const selected = !recalledTimelineEntry && item.id === activeViewId;
                return (
                  <li key={item.id} ref={selected ? selectedViewRow : undefined} className="min-w-0">
                    <Button type="button" size="lg" variant={selected ? "secondary" : "ghost"}
                      aria-pressed={selected} disabled={busy} title={item.name}
                      className="w-full justify-start aria-pressed:text-primary" onClick={() => {
                        if (selected) preview.current?.resetCamera(savedCamera);
                        else {
                          setRecalledTimelineEntry(undefined);
                          setSelectedViewId(item.id);
                        }
                      }}>
                      <span className="truncate">{item.name}</span>
                    </Button>
                  </li>
                );
              })}
            </ul>
          </aside>
        )}
      </main>
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
