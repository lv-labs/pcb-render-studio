#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use serde::Deserialize;
use serde_json::Value;
use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
    sync::{Arc, Mutex},
    time::{SystemTime, UNIX_EPOCH},
};
use tauri::{ipc::Channel, path::BaseDirectory, AppHandle, Manager, State};

struct Workspace(PathBuf, Mutex<()>);

impl Drop for Workspace {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[derive(Default)]
struct Studio(Mutex<Option<Arc<Workspace>>>);

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct ImportRequest {
    #[serde(default)]
    files: Vec<PathBuf>,
    project: Option<Value>,
    cache_file: Option<PathBuf>,
}

#[derive(Deserialize)]
struct SaveProjectRequest {
    file: PathBuf,
    project: Value,
}

#[derive(Deserialize, serde::Serialize)]
struct CameraOverride {
    position: [f64; 3],
    rotation: [f64; 4],
    scale: f64,
}

#[derive(Deserialize, serde::Serialize)]
struct RenderRequest {
    file: PathBuf,
    #[serde(flatten)]
    settings: RenderSettings,
    #[serde(skip_deserializing)]
    preserve_existing: bool,
}

#[derive(Deserialize, serde::Serialize)]
struct RenderSettings {
    frame: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    render_scale: Option<u8>,
    hidden: Vec<String>,
    #[serde(default)]
    solder_hidden: Vec<String>,
    highlights: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    camera: Option<CameraOverride>,
}

#[derive(Deserialize)]
struct TimelineRender {
    name: String,
    #[serde(flatten)]
    settings: RenderSettings,
}

#[derive(Deserialize)]
struct TimelineRenderRequest {
    folder: PathBuf,
    entries: Vec<TimelineRender>,
}

#[derive(serde::Serialize)]
struct TimelineRenderResult {
    saved: usize,
    errors: Vec<String>,
}

fn renderer(app: &AppHandle) -> Result<PathBuf, String> {
    #[cfg(debug_assertions)]
    {
        let development = Path::new(env!("CARGO_MANIFEST_DIR")).join("../studio_bridge.py");
        if development.is_file() {
            return Ok(development);
        }
    }
    app.path()
        .resolve("renderer/studio_bridge.py", BaseDirectory::Resource)
        .map_err(|error| error.to_string())
}

fn run_bridge(
    script: &Path,
    mode: &str,
    workspace: &Path,
    request: Value,
) -> Result<String, String> {
    let settings = workspace.join(format!("{mode}.json"));
    fs::write(&settings, request.to_string()).map_err(|error| error.to_string())?;
    let result =
        Command::new(std::env::var_os("STUDIO_PYTHON").unwrap_or_else(|| "python3".into()))
            .arg("-B")
            .arg(script)
            .arg(mode)
            .arg(workspace)
            .arg(settings)
            .output()
            .map_err(|error| format!("Could not start the renderer. {error}"))?;
    if result.status.success() {
        return Ok(String::from_utf8_lossy(&result.stdout).into_owned());
    }
    let output = String::from_utf8_lossy(&result.stderr);
    let lines: Vec<_> = output.lines().collect();
    Err(lines[lines.len().saturating_sub(12)..].join("\n"))
}

fn is_project_file(path: &Path) -> bool {
    path.extension().is_some_and(|ext| {
        ext.eq_ignore_ascii_case("pcbstudio") || ext.eq_ignore_ascii_case("json")
    })
}

#[tauri::command]
async fn import_project(app: AppHandle, request: ImportRequest) -> Result<Value, String> {
    let valid_input = match &request.project {
        Some(project) => request.files.is_empty() && project.is_object(),
        None => {
            request.files.len() == 1
                && request.files[0].is_file()
                && is_project_file(&request.files[0])
        }
    };
    if !valid_input {
        return Err(
            "Choose saved KiCad boards, a Studio project, or a render project JSON.".into(),
        );
    }
    let script = renderer(&app)?;
    let cache_dir = app.path().app_cache_dir().ok();
    tauri::async_runtime::spawn_blocking(move || {
        let stamp = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|error| error.to_string())?;
        let root = std::env::temp_dir().join(format!(
            "pcb-render-studio-{}-{}",
            std::process::id(),
            stamp.as_nanos()
        ));
        fs::create_dir(&root).map_err(|error| error.to_string())?;
        let workspace = Arc::new(Workspace(root, Mutex::new(())));
        run_bridge(
            &script,
            "prepare",
            &workspace.0,
            serde_json::json!({
                "files": request.files,
                "project": request.project,
                "cache_dir": cache_dir,
                "cache_file": request.cache_file,
            }),
        )?;
        let manifest =
            fs::read(workspace.0.join("preview.json")).map_err(|error| error.to_string())?;
        let metadata = serde_json::from_slice(&manifest).map_err(|error| error.to_string())?;
        *app.state::<Studio>()
            .0
            .lock()
            .map_err(|error| error.to_string())? = Some(workspace);
        Ok(metadata)
    })
    .await
    .map_err(|error| error.to_string())?
}

#[tauri::command]
fn preview_asset(state: State<Studio>) -> Result<tauri::ipc::Response, String> {
    let workspace = state.0.lock().map_err(|error| error.to_string())?;
    let workspace = workspace.as_ref().ok_or("Import a board first.")?;
    fs::read(workspace.0.join("preview.glb"))
        .map(tauri::ipc::Response::new)
        .map_err(|error| error.to_string())
}

#[tauri::command]
async fn save_project(app: AppHandle, request: SaveProjectRequest) -> Result<bool, String> {
    if !request.file.is_absolute() || !is_project_file(&request.file) {
        return Err("Choose a .pcbstudio or .json project filename.".into());
    }
    let script = renderer(&app)?;
    let workspace = app
        .state::<Studio>()
        .0
        .lock()
        .map_err(|error| error.to_string())?
        .clone()
        .ok_or("Make an assembly first.")?;
    tauri::async_runtime::spawn_blocking(move || {
        run_bridge(
            &script,
            "save_project",
            &workspace.0,
            serde_json::json!({
                "file": request.file,
                "project": request.project,
                "cache_dir": app.path().app_cache_dir().ok(),
            }),
        )
        .map(|output| output.trim() == "cached")
    })
    .await
    .map_err(|error| error.to_string())?
}

fn render_workspace(app: &AppHandle) -> Result<Arc<Workspace>, String> {
    app.state::<Studio>()
        .0
        .lock()
        .map_err(|error| error.to_string())?
        .clone()
        .ok_or_else(|| "Import a board first.".into())
}

fn render_png(script: &Path, workspace: &Workspace, request: RenderRequest) -> Result<(), String> {
    let settings = serde_json::to_value(request).map_err(|error| error.to_string())?;
    run_bridge(script, "export", &workspace.0, settings).map(|_| ())
}

#[tauri::command]
async fn export_image(app: AppHandle, request: RenderRequest) -> Result<(), String> {
    if request.file.extension().and_then(|ext| ext.to_str()) != Some("png") {
        return Err("Choose a PNG filename.".into());
    }
    let script = renderer(&app)?;
    let workspace = render_workspace(&app)?;
    tauri::async_runtime::spawn_blocking(move || {
        let _render = workspace.1.lock().map_err(|error| error.to_string())?;
        render_png(&script, &workspace, request)
    })
    .await
    .map_err(|error| error.to_string())?
}

fn timeline_filename(number: usize, width: usize, name: &str) -> String {
    let mut cleaned: String = name
        .chars()
        .map(|ch| match ch {
            '\\' | '/' | ':' | '*' | '?' | '"' | '<' | '>' | '|' => '-',
            ch if ch.is_control() => '-',
            ch => ch,
        })
        .collect();
    while cleaned.len() > 220 {
        cleaned.pop();
    }
    let cleaned = cleaned.trim_matches(|ch: char| ch.is_whitespace() || ch == '.');
    let name = if cleaned.is_empty() { "Step" } else { cleaned };
    format!("{number:0width$} - {name}.png")
}

#[tauri::command]
async fn export_timeline(
    app: AppHandle,
    request: TimelineRenderRequest,
    progress: Channel<String>,
) -> Result<TimelineRenderResult, String> {
    if !request.folder.is_absolute() || !request.folder.is_dir() {
        return Err("Choose an existing folder for the timeline PNGs.".into());
    }
    let total = request.entries.len();
    if total == 0 {
        return Err("Add an entry to the timeline first.".into());
    }
    let width = total.to_string().len().max(2);
    let script = renderer(&app)?;
    let workspace = render_workspace(&app)?;
    tauri::async_runtime::spawn_blocking(move || {
        let _render = workspace.1.lock().map_err(|error| error.to_string())?;
        let mut result = TimelineRenderResult { saved: 0, errors: Vec::new() };
        for (index, entry) in request.entries.into_iter().enumerate() {
            let number = index + 1;
            let _ = progress.send(format!("Rendering {number} of {total} · {}…", entry.name));
            let file = request.folder.join(timeline_filename(number, width, &entry.name));
            let render = RenderRequest { file, settings: entry.settings, preserve_existing: true };
            match render_png(&script, &workspace, render) {
                Ok(()) => result.saved += 1,
                Err(error) => result.errors.push(format!("{number:0width$} - {}\n{error}", entry.name)),
            }
        }
        Ok(result)
    })
    .await
    .map_err(|error| error.to_string())?
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .manage(Studio::default())
        .invoke_handler(tauri::generate_handler![
            import_project,
            preview_asset,
            save_project,
            export_image,
            export_timeline
        ])
        .run(tauri::generate_context!())
        .expect("Failed to start PCB Render Studio");
}
