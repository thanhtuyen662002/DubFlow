//! Documentary project setup and script review (ADR-0049, phase 1).
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::ffi::OsString;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
#[cfg(windows)]
use std::os::windows::process::CommandExt;
use crate::{control_root, display_path, fail, python_json, review_dir, version_root, CREATE_NO_WINDOW};

const VIDEO_EXTENSIONS: [&str; 7] = ["mp4", "mov", "mkv", "webm", "avi", "m4v", "flv"];
/// Still pictures a documentary takes as sources (ADR-0071; engine/dubflow/docu/project.py IMAGE_SUFFIXES).
const IMAGE_EXTENSIONS: [&str; 7] = ["jpg", "jpeg", "png", "webp", "bmp", "tif", "tiff"];
/// A still's description is its only source line (engine/dubflow/docu/intake.py `_check_sources`).
const DESCRIPTION_LIMIT: usize = 2000;
const PREFIX: &str = "Phim tai lieu - ";
const TRANSCRIPT_LIMIT: u64 = 32 * 1024 * 1024;
const MANIFEST_LIMIT: u64 = 8 * 1024 * 1024;
const CONTEXT_LIMIT: u64 = 16 * 1024 * 1024;
const SCRIPT_LIMIT: u64 = 4 * 1024 * 1024;
const KOKORO_PROFILE: &str = "app/models/manifests/production-kokoro-en-v1.json";
const SPEEDS: (f64, f64) = (0.8, 1.2);

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
pub struct DocuRequest {
    title: String,
    topic: String,
    target_minutes: u8,
    cinematic_framing_preset: String,
    burn_end_credits: bool,
    sources: Vec<DocuSourceInput>,
    output_root: Option<String>,
    /// The film's language (#1185, ADR-0069): "en" (default) or "de".
    #[serde(default)]
    film_language: Option<String>,
}

/// Film languages the engine supports (engine/dubflow/docu/project.py LANGUAGES).
const FILM_LANGUAGES: [&str; 2] = ["en", "de"];

/// The request's film language, "en" when it names none.
fn film_language(request: &DocuRequest) -> Result<&str, String> {
    let language = request.film_language.as_deref().unwrap_or("en");
    if FILM_LANGUAGES.contains(&language) { Ok(language) } else { Err(fail("Ngôn ngữ phim phải là tiếng Anh hoặc tiếng Đức")) }
}

/// The spec.json of a new project: "language" only for a film that is not English, so English specs stay as before.
fn spec_value(request: &DocuRequest, language: &str, sources: Vec<Value>) -> Value {
    let mut spec = json!({ "schema_version": 1, "title": request.title.trim(), "topic": request.topic.trim(),
        "target_minutes": request.target_minutes, "cinematic_framing_preset": request.cinematic_framing_preset,
        "burn_end_credits": request.burn_end_credits, "sources": sources });
    if language != "en" { spec["language"] = json!(language); }
    spec
}

fn brief_args(dir: &Path) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "brief".into(), "--run-dir".into(), dir.into()]
}

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct DocuSourceInput {
    kind: String,
    output_path: Option<String>,
    video: Option<String>,
    subtitles: Option<String>,
    title: String,
    /// A still picture (#1203, ADR-0071): kind "image".
    #[serde(default)]
    image: Option<String>,
    /// What the still shows, in a sentence or two: its only source line.
    #[serde(default)]
    description: Option<String>,
}

#[derive(Debug, Clone)]
struct ResolvedSource {
    id: String,
    title: String,
    video: PathBuf,
    // None: no subtitles; the video's speech is recognised once the run folder exists.
    transcript: Option<PathBuf>,
    origin_url: Option<String>,
    credit: Option<Value>,
    /// What the engine prepares as MCP's add_sources does (#1203): a still (its clip and its line), or a file DubFlow
    /// downloaded, whose info.json gives its credit, a screen recording's steps or an archive file's licence.
    page: Option<Value>,
}

fn text(value: &str, limit: usize, required: bool) -> bool {
    value.chars().count() <= limit
        && !value.chars().any(|character| character.is_control() && !['\n', '\r', '\t'].contains(&character))
        && (!required || !value.trim().is_empty())
}

fn has_extension(path: &Path, extensions: &[&str]) -> bool {
    path.extension().and_then(|extension| extension.to_str())
        .is_some_and(|extension| extensions.iter().any(|known| known.eq_ignore_ascii_case(extension)))
}

fn absolute_file(value: &str, extensions: &[&str], max_bytes: Option<u64>) -> Result<PathBuf, String> {
    let path = PathBuf::from(value);
    if !path.is_absolute() || !path.is_file() || !has_extension(&path, extensions) {
        return Err(fail("Không mở được video hoặc phụ đề đã chọn"));
    }
    if max_bytes.is_some_and(|limit| fs::metadata(&path).is_ok_and(|metadata| metadata.len() > limit)) {
        return Err(fail("File phụ đề vượt quá 8 MB"));
    }
    Ok(path)
}

fn read_json(path: &Path, limit: u64, message: &str) -> Result<Value, String> {
    let metadata = fs::metadata(path).map_err(|_| fail(message))?;
    if !metadata.is_file() || metadata.len() > limit { return Err(fail(message)); }
    let bytes = fs::read(path).map_err(|_| fail(message))?;
    serde_json::from_slice(&bytes).map_err(|_| fail(message))
}

fn unprefix_windows_path(value: &str) -> String {
    if let Some(rest) = value.strip_prefix(r"\\?\UNC\") {
        format!(r"\\{rest}")
    } else {
        value.strip_prefix(r"\\?\").unwrap_or(value).to_owned()
    }
}

fn resolve_job(output_path: &str, title: &str) -> Result<ResolvedSource, String> {
    if Path::new(output_path).file_name().is_none_or(|name| name != "final_vi.mp4") {
        return Err(fail("Hãy chọn final_vi.mp4 đã hoàn tất"));
    }
    let dir = review_dir(output_path).map_err(|_| fail("Nguồn cần là final_vi.mp4 đã hoàn tất trong DubFlow Output"))?;
    let work = dir.join(".dubflow-work");
    let transcript = work.join("transcript.json");
    let transcript_meta = fs::metadata(&transcript).map_err(|_| fail("Không tìm thấy transcript.json của nguồn DubFlow"))?;
    if !transcript_meta.is_file() || transcript_meta.len() > TRANSCRIPT_LIMIT {
        return Err(fail("transcript.json vượt quá 32 MB hoặc không hợp lệ"));
    }
    let manifest = read_json(&dir.join("job_manifest.json"), MANIFEST_LIMIT, "Không đọc được job_manifest.json của nguồn")?;
    let source = manifest.get("source").and_then(|value| value.get("path")).and_then(Value::as_str)
        .ok_or_else(|| fail("job_manifest.json không có source.path"))?;
    let source_path = PathBuf::from(unprefix_windows_path(source));
    if !source_path.is_absolute() || !source_path.is_file() {
        return Err(fail("Không tìm thấy video gốc trong job_manifest.json"));
    }
    let credit_path = dir.join("source_credit.json");
    let (origin_url, credit) = if credit_path.exists() {
        let credit = read_json(&credit_path, 16 * 1024, "Không đọc được source_credit.json của nguồn")?;
        let url = credit.get("url").and_then(Value::as_str).filter(|url| !url.trim().is_empty()).map(str::to_owned);
        (url, Some(credit))
    } else { (None, None) };
    Ok(ResolvedSource { id: String::new(), title: title.to_owned(), video: source_path, transcript: Some(transcript), origin_url, credit,
        page: None })
}

/// The framing looks a project may use; clean crops every slice to its own text-free window (ADR-0062).
const FRAMING_PRESETS: [&str; 4] = ["none", "letterbox_235", "overscan_108", "clean"];

fn resolve_sources(request: &DocuRequest) -> Result<Vec<ResolvedSource>, String> {
    if !text(&request.title, 120, true) || !text(&request.topic, 600, false) {
        return Err(fail("Tiêu đề tối đa 120 ký tự; ghi chú chủ đề tối đa 600 ký tự"));
    }
    if !(3..=20).contains(&request.target_minutes) { return Err(fail("Thời lượng mục tiêu phải từ 3 đến 20 phút")); }
    if !FRAMING_PRESETS.contains(&request.cinematic_framing_preset.as_str()) {
        return Err(fail("Kiểu khung hình không hợp lệ"));
    }
    if !(2..=15).contains(&request.sources.len()) { return Err(fail("Hãy chọn từ 2 đến 15 nguồn")); }
    let mut resolved = Vec::with_capacity(request.sources.len());
    for (index, source) in request.sources.iter().enumerate() {
        if !text(&source.title, 120, true) { return Err(fail(format!("Nguồn {}: tiêu đề từ 1 đến 120 ký tự", index + 1))); }
        let mut result = match source.kind.as_str() {
            "job" => {
                if source.video.is_some() || source.subtitles.is_some() || source.image.is_some() || source.description.is_some() {
                    return Err(fail(format!("Nguồn {}: trường file không hợp lệ", index + 1)));
                }
                resolve_job(source.output_path.as_deref().unwrap_or_default(), &source.title)?
            }
            "file" => {
                if source.output_path.is_some() { return Err(fail(format!("Nguồn {}: đường dẫn job không hợp lệ", index + 1))); }
                if source.image.is_some() || source.description.is_some() { return Err(fail(format!("Nguồn {}: trường file không hợp lệ", index + 1))); }
                let video = absolute_file(source.video.as_deref().unwrap_or_default(), &VIDEO_EXTENSIONS, None)
                    .map_err(|_| fail(format!("Nguồn {}: chọn video MP4, MOV, MKV, WEBM, AVI, M4V hoặc FLV", index + 1)))?;
                let transcript = match source.subtitles.as_deref().filter(|value| !value.is_empty()) {
                    Some(value) => Some(absolute_file(value, &["srt"], Some(8 * 1024 * 1024))
                        .map_err(|_| fail(format!("Nguồn {}: chọn phụ đề SRT không quá 8 MB", index + 1)))?),
                    None => None,
                };
                let page = downloaded(&video).then(|| file_item(&video, transcript.as_deref(), &source.title));
                ResolvedSource { id: String::new(), title: source.title.clone(), video, transcript, origin_url: None, credit: None, page }
            }
            "image" => {
                if source.output_path.is_some() || source.video.is_some() || source.subtitles.is_some() {
                    return Err(fail(format!("Nguồn {}: trường file không hợp lệ", index + 1)));
                }
                let image = absolute_file(source.image.as_deref().unwrap_or_default(), &IMAGE_EXTENSIONS, None)
                    .map_err(|_| fail(format!("Nguồn {}: chọn ảnh JPG, PNG, WEBP, BMP hoặc TIFF", index + 1)))?;
                let description = source.description.as_deref().unwrap_or_default().trim();
                if !text(description, DESCRIPTION_LIMIT, false) {
                    return Err(fail(format!("Nguồn {}: mô tả ảnh tối đa {DESCRIPTION_LIMIT} ký tự", index + 1)));
                }
                let mut item = json!({ "image": display_path(&image), "title": source.title.trim() });
                if !description.is_empty() { item["description"] = json!(description); }
                ResolvedSource { id: String::new(), title: source.title.clone(), video: image, transcript: None, origin_url: None, credit: None,
                    page: Some(item) }
            }
            _ => return Err(fail(format!("Nguồn {}: loại nguồn không hợp lệ", index + 1))),
        };
        result.id = format!("src_{:02}", index + 1);
        resolved.push(result);
    }
    Ok(resolved)
}

/// A file DubFlow downloaded has its record beside it (`info.json`: a site's video, a screen recording, an archive file).
fn downloaded(video: &Path) -> bool {
    video.parent().is_some_and(|folder| folder.join("info.json").is_file())
}

/// The engine's source item for a file (engine/dubflow/docu/intake.py `prepare_source`).
fn file_item(video: &Path, subtitles: Option<&Path>, title: &str) -> Value {
    let mut item = json!({ "video": display_path(video), "title": title.trim() });
    if let Some(path) = subtitles { item["subtitles"] = json!(display_path(path)); }
    item
}

/// The item handed to the engine as a file in the source's own work folder, removed once it is read.
const SOURCE_REQUEST: &str = "page_source.json";

fn source_args(dir: &Path, id: &str, item: &Path, root: &Path, models: &Path) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "source".into(), "--run-dir".into(), dir.into(), format!("--id={id}").into(),
        "--item".into(), item.into(), "--app-root".into(), root.join("app").into(), "--model-root".into(), models.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into(), "--ffprobe".into(), root.join("runtime/media/ffprobe.exe").into()]
}

fn output_dir(base: &Path, title: &str, seed: &str) -> PathBuf {
    let digest = Sha256::digest(seed.as_bytes());
    let run: String = digest.iter().take(6).map(|byte| format!("{byte:02x}")).collect();
    base.join("DubFlow Output").join(format!("{PREFIX}{}", crate::product::folder_title(title))).join(format!("run-{run}"))
}

const IN_SOURCE_STORE: &str = "Không lưu phim tài liệu trong kho video nguồn của DubFlow; hãy chọn thư mục khác";

/// DubFlow's reserved `<data root>\source-media` store (#464); sources there stay read-only (ADR-0049).
fn source_store() -> Result<PathBuf, String> {
    #[cfg(test)]
    if let Some(store) = TEST_STORE.with(|store| store.borrow().clone()) { return Ok(store); }
    Ok(crate::data_root()?.join("source-media"))
}

#[cfg(test)]
thread_local! { static TEST_STORE: std::cell::RefCell<Option<PathBuf>> = const { std::cell::RefCell::new(None) }; }

/// `path` (which need not exist yet) through the canonical form of its nearest
/// existing ancestor, the same resolution `within` uses; `None` when that fails.
fn resolved(path: &Path) -> Option<PathBuf> {
    let mut existing = path;
    let mut rest = Vec::new();
    while fs::symlink_metadata(existing).is_err() {
        rest.push(existing.file_name()?.to_os_string());
        existing = existing.parent()?;
    }
    // A link whose target is gone cannot be resolved: fail closed.
    let mut out = existing.canonicalize().ok()?;
    for name in rest.iter().rev() { out.push(name); }
    Some(out)
}

/// Windows paths compare without regard to case.
fn same_or_inside(path: &Path, root: &Path) -> bool {
    let key = |path: &Path| -> Vec<String> { path.components().map(|part| {
        let text = part.as_os_str().to_string_lossy().into_owned();
        if cfg!(windows) { text.to_lowercase() } else { text }
    }).collect() };
    key(path).starts_with(&key(root))
}

/// Refuse a documentary path that is, or resolves (through links, junctions
/// or a redirected parent) into, the reserved source store. Called right
/// before each filesystem write; a same-user process that swaps directories
/// between this check and the write is not excluded (TOCTOU).
fn outside_source_store(path: &Path, store: &Path) -> Result<(), String> {
    let (Some(candidate), Some(reserved)) = (resolved(path), resolved(store)) else { return Err(fail(IN_SOURCE_STORE)) };
    if same_or_inside(&candidate, &reserved) || crate::within(path, store) { return Err(fail(IN_SOURCE_STORE)); }
    Ok(())
}

fn guard_source_store(path: &Path) -> Result<(), String> {
    outside_source_store(path, &source_store()?)
}

/// A documentary run folder (the editor opens its `documentary.mp4`).
pub(crate) fn is_run(dir: &Path) -> bool {
    docu_dir(&display_path(dir)).is_ok()
}

/// The film's captions in a run folder (#1185): `captions_de.srt` for a German film, else `captions_en.srt`.
pub(crate) fn captions_file(dir: &Path) -> PathBuf {
    let language = read_spec(&dir.join(".dubflow-work"))
        .and_then(|spec| spec.get("language").and_then(Value::as_str).map(str::to_owned))
        .filter(|code| FILM_LANGUAGES.contains(&code.as_str()))
        .unwrap_or_else(|| "en".to_owned());
    dir.join(format!("captions_{language}.srt"))
}

fn docu_dir(value: &str) -> Result<PathBuf, String> {
    let path = Path::new(value);
    if !path.is_absolute() || path.components().any(|component| matches!(component, std::path::Component::ParentDir)) {
        return Err(fail("Thư mục phim tài liệu không hợp lệ"));
    }
    let dir = path.canonicalize().map_err(|_| fail("Không tìm thấy thư mục phim tài liệu"))?;
    // Every later step (narration, plan, render, script check, cancel) passes
    // through here, so a run already inside the source store is refused too.
    guard_source_store(path)?;
    guard_source_store(&dir)?;
    let run = dir.file_name().and_then(|name| name.to_str()).unwrap_or_default();
    let title = dir.parent().and_then(Path::file_name).and_then(|name| name.to_str()).unwrap_or_default();
    let root = dir.parent().and_then(Path::parent).and_then(Path::file_name);
    let shape = run.len() == 16 && run.starts_with("run-") && run[4..].bytes().all(|byte| byte.is_ascii_hexdigit());
    if !shape || !title.starts_with(PREFIX) || root.is_none_or(|name| name != "DubFlow Output") {
        return Err(fail("Thư mục phim tài liệu không hợp lệ"));
    }
    let spec = read_json(&dir.join(".dubflow-work/spec.json"), 256 * 1024, "Không đọc được spec.json của phim tài liệu")?;
    if spec["schema_version"] != 1 { return Err(fail("Phiên bản dự án phim tài liệu không được hỗ trợ")); }
    Ok(dir)
}

fn read_spec(work: &Path) -> Option<Value> {
    crate::product::read_small_json(&work.join("spec.json"), 256 * 1024)
        .filter(|spec| spec["schema_version"] == 1 && spec["sources"].is_array())
}

fn transcribe_args(video: &Path, out: &Path, root: &Path, models: &Path) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "transcribe".into(), "--video".into(), video.into(), "--out-dir".into(), out.into(),
        "--app-root".into(), root.join("app").into(), "--model-root".into(), models.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into()]
}

fn context_args(spec: &Path, ffprobe: &Path) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "context".into(), "--spec".into(), spec.into(), "--ffprobe".into(), ffprobe.into()]
}

fn check_args(dir: &Path, script: &Path) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "check".into(), "--run-dir".into(), dir.into(), "--script".into(), script.into()]
}

fn script_error(value: &Value) -> String {
    value.get("message").and_then(Value::as_str).filter(|message| !message.trim().is_empty())
        .map(str::to_owned).unwrap_or_else(|| "Không kiểm tra được kịch bản phim tài liệu".to_owned())
}

/// Create the run folder and spec, then build the source contexts (a few seconds, off the UI thread).
#[tauri::command]
pub async fn docu_create(request: DocuRequest) -> Result<Value, String> {
    film_language(&request)?;
    let sources = resolve_sources(&request)?;
    let base = if let Some(value) = &request.output_root {
        let path = PathBuf::from(value);
        if !path.is_absolute() || !path.is_dir() { return Err(fail("Hãy chọn lại thư mục lưu kết quả")); }
        guard_source_store(&path)?;
        path
    } else if let Some(job) = request.sources.iter().find(|source| source.kind == "job") {
        let dir = review_dir(job.output_path.as_deref().unwrap_or_default())?;
        dir.ancestors().find(|path| path.file_name().is_some_and(|name| name == "DubFlow Output"))
            .and_then(Path::parent).map(Path::to_path_buf).ok_or_else(|| fail("Không tìm được thư mục DubFlow Output của nguồn"))?
    } else {
        PathBuf::from(std::env::var_os("USERPROFILE").ok_or_else(|| fail("Không tìm được thư mục Videos của người dùng"))?).join("Videos")
    };
    let seed = format!("{}:{}:{}", std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap_or_default().as_nanos(), std::process::id(), request.title);
    let output = output_dir(&base, &request.title, &seed);
    // The final run path too: an outside root whose `DubFlow Output` is a
    // link or junction into the store must not slip through.
    let store = source_store()?;
    outside_source_store(&output, &store)?;
    fs::create_dir_all(output.parent().ok_or_else(|| fail("Không tạo được thư mục phim tài liệu"))?)
        .map_err(|_| fail("Không tạo được thư mục phim tài liệu"))?;
    outside_source_store(&output, &store)?;
    fs::create_dir(&output).map_err(|_| fail("Không tạo được phiên phim tài liệu mới"))?;
    crate::edit::record_run("docu", &output);
    let work = output.join(".dubflow-work");
    fs::create_dir(&work).map_err(|_| fail("Không tạo được thư mục làm việc phim tài liệu"))?;
    let mut sources = sources;
    let mut spec_sources: Vec<Value> = Vec::with_capacity(sources.len());
    let mut notes: Vec<Value> = Vec::new();
    for source in sources.iter_mut() {
        if let Some(item) = &source.page {
            // A still or a downloaded file: prepared by the engine exactly as MCP's add_sources prepares it (#1203).
            let folder = work.join("sources").join(&source.id);
            fs::create_dir_all(&folder).map_err(|_| fail("Không tạo được thư mục nguồn của phim tài liệu"))?;
            let request = folder.join(SOURCE_REQUEST);
            fs::write(&request, serde_json::to_vec(item).map_err(|_| fail("Không ghi được nguồn phim tài liệu"))?)
                .map_err(|_| fail("Không ghi được nguồn phim tài liệu"))?;
            let root = version_root()?;
            let result = python_json(source_args(&output, &source.id, &request, &root, &control_root()?.join("models")), "bộ chuẩn bị nguồn").await;
            let _ = fs::remove_file(&request);
            let result = result?;
            if result["state"] != "COMPLETED" || result["source"]["id"] != source.id.as_str() { return Err(fail(script_error(&result))); }
            notes.extend(result["notes"].as_array().cloned().unwrap_or_default());
            spec_sources.push(result["source"].clone());
            continue;
        }
        if source.transcript.is_none() {
            let out = work.join("sources").join(&source.id);
            let root = version_root()?;
            let result = python_json(transcribe_args(&source.video, &out, &root, &control_root()?.join("models")), "bộ nhận dạng lời").await?;
            if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
            source.transcript = Some(out.join("transcript.json"));
        }
        spec_sources.push(json!({
            "id": source.id, "title": source.title, "video": display_path(&source.video),
            "transcript": source.transcript.as_deref().map(display_path),
            "origin_url": source.origin_url, "credit": source.credit,
        }));
    }
    let spec = spec_value(&request, film_language(&request)?, spec_sources);
    let spec_path = work.join("spec.json");
    let bytes = serde_json::to_vec(&spec).map_err(|_| fail("Không tạo được spec phim tài liệu"))?;
    fs::write(&spec_path, bytes).map_err(|_| fail("Không ghi được spec phim tài liệu"))?;

    let ffprobe = version_root()?.join("runtime/media/ffprobe.exe");
    let summary = python_json(context_args(&spec_path, &ffprobe), "bộ xử lý phim tài liệu").await?;
    if summary["state"] != "COMPLETED" { return Err(fail(script_error(&summary))); }
    let result_sources = summary.get("sources").and_then(Value::as_array).cloned().unwrap_or_default();
    Ok(json!({ "dir": display_path(&output), "sources": result_sources, "notes": notes }))
}

#[tauri::command]
pub fn docu_runs(roots: Vec<String>) -> Vec<Value> {
    crate::product::find_runs(&roots, PREFIX, 60).into_iter().filter_map(|path| {
        let dir = docu_dir(&display_path(&path)).ok()?;
        let work = dir.join(".dubflow-work");
        let spec = read_spec(&work)?;
        Some(json!({ "dir": display_path(&dir), "created": crate::product::created_seconds(&dir),
            "spec": spec, "script": dir.join("documentary_script.json").is_file() }))
    }).collect()
}

#[tauri::command]
pub fn docu_open(dir: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    let work = dir.join(".dubflow-work");
    let spec = read_spec(&work).ok_or_else(|| fail("Không đọc được spec phim tài liệu"))?;
    let mut contexts = Vec::new();
    for source in spec["sources"].as_array().into_iter().flatten() {
        let id = source["id"].as_str().ok_or_else(|| fail("Nguồn phim tài liệu thiếu id"))?;
        let path = work.join("sources").join(id).join("source_context.json");
        contexts.push(read_json(&path, CONTEXT_LIMIT, "Không đọc được source_context.json của nguồn")?);
    }
    let script_path = dir.join("documentary_script.json");
    let script = if script_path.is_file() { Some(read_json(&script_path, SCRIPT_LIMIT, "documentary_script.json vượt quá 4 MB hoặc không hợp lệ")?) } else { None };
    Ok(json!({ "dir": display_path(&dir), "spec": spec, "contexts": contexts, "script": script, "narration": narration_info(&dir), "visual": visual_info(&dir), "render": render_info(&dir),
        "capcut": crate::product::read_small_json(&dir.join(".dubflow-work/capcut.json"), 64 * 1024),
        "labels": crate::product::read_small_json(&dir.join(".dubflow-work/labels.json"), 256 * 1024) }))
}

/// `narration.wav` directly inside a documentary run, for `allow_media` (#446).
pub(crate) fn narration_audio(value: &str) -> Result<PathBuf, String> {
    let path = Path::new(value);
    if path.file_name().is_none_or(|name| name != "narration.wav") {
        return Err(fail("Không phải lời đọc phim tài liệu"));
    }
    let dir = docu_dir(&display_path(path.parent().ok_or_else(|| fail("Không phải lời đọc phim tài liệu"))?))?;
    let file = dir.join("narration.wav");
    if !file.is_file() { return Err(fail("Chưa có lời đọc")); }
    Ok(file)
}

/// The finished narration (its audio and timeline) and the last run's status, when there are any.
fn narration_info(dir: &Path) -> Value {
    let audio = dir.join("narration.wav");
    let timeline = crate::product::read_small_json(&dir.join("master_audio_timeline.json"), SCRIPT_LIMIT);
    json!({ "audio": (audio.is_file() && timeline.is_some()).then(|| display_path(&audio)), "timeline": timeline,
        "status": crate::product::read_small_json(&dir.join(".dubflow-work/narration/status.json"), 64 * 1024) })
}

fn voice_profile(root: &Path) -> Result<Value, String> {
    read_json(&root.join(KOKORO_PROFILE), 1024 * 1024, "Không đọc được danh sách giọng tiếng Anh")
}

/// The English narration voices of this version, and the default one.
#[tauri::command]
pub fn docu_voices() -> Result<Value, String> {
    let profile = voice_profile(&version_root()?)?;
    let voices: Vec<Value> = profile["voices"].as_array().into_iter().flatten().map(|voice| json!({
        "voiceId": voice["voice_id"], "name": voice["name"], "gender": voice["gender"], "accent": voice["accent"], "description": voice["description"],
    })).collect();
    if voices.is_empty() { return Err(fail("Danh sách giọng tiếng Anh trống")); }
    Ok(json!({ "voices": voices, "defaultVoiceId": profile["default_voice_id"] }))
}

fn narration_args(dir: &Path, root: &Path, models: &Path, voice: &str, speed: f64) -> Vec<OsString> {
    vec!["-B".into(), "-m".into(), "engine.dubflow.docu".into(), "narrate".into(), "--run-dir".into(), dir.into(),
        "--app-root".into(), root.join("app").into(), "--model-root".into(), models.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into(), "--voice".into(), voice.into(), "--speed".into(), format!("{speed:.2}").into()]
}

fn write_job_status(work: &Path, state: &str, message: &str) -> Result<(), String> {
    fs::create_dir_all(work).map_err(|_| fail("Không tạo được thư mục làm việc"))?;
    let partial = work.join("status.json.partial");
    fs::write(&partial, serde_json::to_vec(&json!({"schema_version":1,"state":state,"done":0,"total":0,"message":message})).unwrap())
        .and_then(|()| fs::rename(partial, work.join("status.json")))
        .map_err(|_| fail("Không ghi được trạng thái công việc"))
}

/// What a background engine job is called in its messages.
struct Job { work: &'static str, busy: &'static str, starting: &'static str, cannot: &'static str, cancelled: &'static str, stopped: &'static str }
const NARRATION_JOB: Job = Job { work: ".dubflow-work/narration", busy: "Lời đọc của dự án này đang được tạo",
    starting: "Đang khởi động giọng đọc tiếng Anh…", cannot: "Không chạy được bộ tạo lời đọc",
    cancelled: "Đã hủy tạo lời đọc.", stopped: "Bộ tạo lời đọc đã dừng. Hãy thử lại." };
const RENDER_JOB: Job = Job { work: ".dubflow-work/render", busy: "Bản nháp của dự án này đang được dựng",
    starting: "Đang khởi động dựng bản nháp…", cannot: "Không chạy được bộ dựng bản nháp",
    cancelled: "Đã hủy dựng bản nháp.", stopped: "Bộ dựng bản nháp đã dừng. Hãy thử lại." };
const VISUAL_JOB: Job = Job { work: ".dubflow-work/visual", busy: "Kế hoạch hình ảnh của dự án này đang được lập",
    starting: "Đang khởi động lập kế hoạch hình ảnh…", cannot: "Không chạy được bộ lập kế hoạch hình ảnh",
    cancelled: "Đã hủy lập kế hoạch hình ảnh.", stopped: "Bộ lập kế hoạch hình ảnh đã dừng. Hãy thử lại." };
const CTA_JOB: Job = Job { work: ".dubflow-work/cta", busy: "Giọng các câu CTA của dự án này đang được tạo",
    starting: "Đang khởi động giọng các câu CTA…", cannot: "Không chạy được bộ tạo giọng CTA",
    cancelled: "Đã hủy tạo giọng CTA.", stopped: "Bộ tạo giọng CTA đã dừng. Hãy thử lại." };

/// Run `python -B -m engine.dubflow.docu <args>` in the background with a status file the page polls; one at a time per kind.
fn spawn_job(dir: &Path, job: &Job, args: Vec<OsString>) -> Result<(), String> {
    spawn_job_with(dir, job, args, Vec::new())
}

/// `spawn_job` with secrets for the engine's environment (the Vibi.pro and ElevenLabs keys, #632, Issue #1146).
fn spawn_job_with(dir: &Path, job: &Job, args: Vec<OsString>, secrets: Vec<(&str, String)>) -> Result<(), String> {
    let root = version_root()?;
    let work = dir.join(job.work);
    if crate::product::read_small_json(&work.join("status.json"), 64 * 1024).is_some_and(|status| status["state"] == "RUNNING") {
        return Err(fail(job.busy));
    }
    let _ = fs::remove_file(work.join("cancel"));
    write_job_status(&work, "RUNNING", job.starting)?;
    // The engine's own errors (a traceback) land here for diagnosis (#444).
    let log = fs::File::create(work.join("engine.log")).map_err(|_| fail("Không ghi được nhật ký"))?;
    let mut command = Command::new(root.join("runtime/python.exe"));
    command.current_dir(root.join("app")).args(args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::from(log));
    for (name, value) in secrets {
        command.env(name, value);
    }
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command.spawn().map_err(|_| {
        let _ = write_job_status(&work, "FAILED", job.cannot);
        fail(job.cannot)
    })?;
    let (cancelled, stopped) = (job.cancelled, job.stopped);
    std::thread::spawn(move || {
        let _ = child.wait();
        let status = crate::product::read_small_json(&work.join("status.json"), 64 * 1024);
        if status.is_none_or(|value| value["state"] == "RUNNING") {
            let was_cancelled = work.join("cancel").exists();
            let _ = write_job_status(&work, if was_cancelled { "CANCELLED" } else { "FAILED" }, if was_cancelled { cancelled } else { stopped });
        }
    });
    Ok(())
}

fn cancel_job(dir: &str, job: &Job) -> Result<(), String> {
    let work = docu_dir(dir)?.join(job.work);
    fs::create_dir_all(&work).and_then(|()| fs::write(work.join("cancel"), b"")).map_err(|_| fail("Không hủy được"))
}

/// Speak the saved script in the background; `docu_narration_status` follows it.
#[tauri::command]
pub fn docu_narrate(dir: String, voice: String, speed: f64, vibi: Option<Value>, vibi_plan: Option<Value>) -> Result<(), String> {
    let dir = docu_dir(&dir)?;
    let root = version_root()?;
    // A Vibi.pro or ElevenLabs voice (#632): its own settings, its service's key through the environment.
    if let Some(settings) = vibi.filter(|value| !value.is_null()) {
        if !dir.join("documentary_script.json").is_file() { return Err(fail("Hãy viết và lưu kịch bản trước khi tạo lời đọc")); }
        let (extra, secrets) = crate::vibi::narration_settings(&dir.join(NARRATION_JOB.work), &settings, vibi_plan.as_ref())?;
        let mut args = narration_args(&dir, &root, &control_root()?.join("models"), "vibi", 1.0);
        args.extend(extra);
        return spawn_job_with(&dir, &NARRATION_JOB, args, secrets);
    }
    let known = voice_profile(&root)?["voices"].as_array().into_iter().flatten().any(|item| item["voice_id"] == voice.as_str());
    if !known { return Err(fail("Giọng đọc tiếng Anh đã chọn không có trong phiên bản này")); }
    if !speed.is_finite() || !(SPEEDS.0..=SPEEDS.1).contains(&speed) { return Err(fail("Tốc độ đọc phải từ 0,8 đến 1,2")); }
    if !dir.join("documentary_script.json").is_file() { return Err(fail("Hãy viết và lưu kịch bản trước khi tạo lời đọc")); }
    spawn_job(&dir, &NARRATION_JOB, narration_args(&dir, &root, &control_root()?.join("models"), &voice, speed))
}

/// Read the project's CTA lines (Issue #1223, ADR-0073) in the background, in the voice, settings and key plan its
/// narration was read with: a cloud narration's `vibi_voice.json` is copied to the CTA job's folder (the narration's own
/// stays untouched) and read back with the keys saved today, which go to the engine through its environment only.
#[tauri::command]
pub fn docu_cta_voice(dir: String) -> Result<(), String> {
    let dir = docu_dir(&dir)?;
    if !dir.join("master_audio_timeline.json").is_file() { return Err(fail("Hãy tạo lời đọc trước khi đặt CTA")); }
    let root = version_root()?;
    let models = control_root()?.join("models");
    let work = dir.join(CTA_JOB.work);
    let mut args: Vec<OsString> = vec!["-B".into(), "-m".into(), "engine.dubflow.docu".into(), "cta-voice".into(), "--run-dir".into(), dir.clone().into(),
        "--app-root".into(), root.join("app").into(), "--model-root".into(), models.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into()];
    let narration = dir.join(NARRATION_JOB.work).join("vibi_voice.json");
    let Ok(metadata) = fs::symlink_metadata(&narration) else { return spawn_job(&dir, &CTA_JOB, args) };
    if crate::edit::is_link(&metadata) || !metadata.is_file() || metadata.len() > 64 * 1024 {
        return Err(fail("Cài đặt giọng đám mây của lời đọc không an toàn hoặc quá lớn; hãy tạo lại lời đọc"));
    }
    let bytes = fs::read(&narration).map_err(|_| fail("Không đọc được cài đặt giọng đám mây của lời đọc"))?;
    fs::create_dir_all(&work).map_err(|_| fail("Không tạo được thư mục làm việc"))?;
    let copy = work.join("vibi_voice.json");
    if fs::symlink_metadata(&copy).is_ok_and(|found| crate::edit::is_link(&found) || !found.is_file()) {
        return Err(fail("Tệp cài đặt giọng CTA không an toàn (lối tắt hoặc thư mục)"));
    }
    fs::write(&copy, bytes).map_err(|_| fail("Không ghi được cài đặt giọng CTA"))?;
    let (extra, secrets) = crate::vibi::narration_again(&work)?.ok_or_else(|| fail("Không đọc được cài đặt giọng đám mây của lời đọc"))?;
    args.extend(extra);
    spawn_job_with(&dir, &CTA_JOB, args, secrets)
}

#[tauri::command]
pub fn docu_narration_status(dir: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    Ok(narration_info(&dir))
}

#[tauri::command]
pub fn docu_narration_cancel(dir: String) -> Result<(), String> {
    cancel_job(&dir, &NARRATION_JOB)
}

fn plan_args(dir: &Path, root: &Path, models: &Path) -> Vec<OsString> {
    vec!["-B".into(), "-m".into(), "engine.dubflow.docu".into(), "plan".into(), "--run-dir".into(), dir.into(),
        "--app-root".into(), root.join("app").into(), "--model-root".into(), models.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into()]
}

/// The visual plan (phase 2b) and the last planning run's status.
fn visual_info(dir: &Path) -> Value {
    json!({ "plan": crate::product::read_small_json(&dir.join("visual_plan.json"), SCRIPT_LIMIT),
        "status": crate::product::read_small_json(&dir.join(".dubflow-work/visual/status.json"), 64 * 1024) })
}

/// Cut the sources into the visual plan in the background (shots, caption band, slices).
#[tauri::command]
pub fn docu_plan(dir: String) -> Result<(), String> {
    let dir = docu_dir(&dir)?;
    if !dir.join("master_audio_timeline.json").is_file() { return Err(fail("Hãy tạo lời đọc trước khi lập kế hoạch hình ảnh")); }
    let root = version_root()?;
    spawn_job(&dir, &VISUAL_JOB, plan_args(&dir, &root, &control_root()?.join("models")))
}

#[tauri::command]
pub fn docu_plan_status(dir: String) -> Result<Value, String> {
    Ok(visual_info(&docu_dir(&dir)?))
}

#[tauri::command]
pub fn docu_plan_cancel(dir: String) -> Result<(), String> {
    cancel_job(&dir, &VISUAL_JOB)
}

fn render_args(dir: &Path, root: &Path) -> Vec<OsString> {
    vec!["-B".into(), "-m".into(), "engine.dubflow.docu".into(), "render".into(), "--run-dir".into(), dir.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into(), "--ffprobe".into(), root.join("runtime/media/ffprobe.exe").into()]
}

/// The rough cut (phase 2b-2) and the last render's status.
fn render_info(dir: &Path) -> Value {
    let video = dir.join("documentary.mp4");
    json!({ "video": video.is_file().then(|| display_path(&video)),
        "status": crate::product::read_small_json(&dir.join(".dubflow-work/render/status.json"), 64 * 1024),
        "options": crate::product::read_small_json(&dir.join(".dubflow-work/render_options.json"), 16 * 1024) })
}

/// Render the visual plan and the narration into `documentary.mp4` in the background.
#[tauri::command]
pub fn docu_render(dir: String) -> Result<(), String> {
    let dir = docu_dir(&dir)?;
    if !dir.join("visual_plan.json").is_file() { return Err(fail("Hãy lập kế hoạch hình ảnh trước khi dựng bản nháp")); }
    let root = version_root()?;
    spawn_job(&dir, &RENDER_JOB, render_args(&dir, &root))
}

#[tauri::command]
pub fn docu_render_status(dir: String) -> Result<Value, String> {
    Ok(render_info(&docu_dir(&dir)?))
}

#[tauri::command]
pub fn docu_render_cancel(dir: String) -> Result<(), String> {
    cancel_job(&dir, &RENDER_JOB)
}

fn reframe_args(dir: &Path, preset: &str) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "reframe".into(), "--run-dir".into(), dir.into(), "--preset".into(), preset.into()]
}

/// Change the framing look after creation: the plan keeps its slices, hand edits and scans; only framing is redone (#477).
#[tauri::command]
pub async fn docu_reframe(dir: String, preset: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    if !FRAMING_PRESETS.contains(&preset.as_str()) { return Err(fail("Kiểu khung hình không hợp lệ")); }
    for work in [".dubflow-work/visual", ".dubflow-work/render"] {
        if crate::product::read_small_json(&dir.join(work).join("status.json"), 64 * 1024).is_some_and(|status| status["state"] == "RUNNING") {
            return Err(fail("Đợi lập kế hoạch hoặc dựng bản nháp xong rồi hãy đổi khung hình"));
        }
    }
    let result = python_json(reframe_args(&dir, &preset), "bộ xử lý phim tài liệu").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

fn cover_args(dir: &Path, source: &str, band: &Value, logos: &Value) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "cover".into(), "--run-dir".into(), dir.into(), "--source".into(), source.into(),
        "--band".into(), band.to_string().into(), "--logos".into(), logos.to_string().into()]
}

/// One source's caption band (null: no cover) and logo boxes, set by hand in Chỉnh sửa (#520); the next render uses them.
#[tauri::command]
pub async fn docu_cover(dir: String, source: String, band: Option<[f64; 2]>, logos: Vec<[f64; 4]>) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    if source.is_empty() || source.len() > 32 || !source.chars().all(|c| c.is_ascii_alphanumeric() || c == '_') {
        return Err(fail("Nguồn không hợp lệ"));
    }
    if logos.len() > 16 { return Err(fail("Tối đa 16 vùng logo")); }
    for work in [".dubflow-work/visual", ".dubflow-work/render"] {
        if crate::product::read_small_json(&dir.join(work).join("status.json"), 64 * 1024).is_some_and(|status| status["state"] == "RUNNING") {
            return Err(fail("Đợi lập kế hoạch hoặc dựng phim xong rồi hãy đổi vùng che"));
        }
    }
    let band = band.map_or(Value::Null, |[top, bottom]| json!({"top": top, "bottom": bottom}));
    let result = python_json(cover_args(&dir, &source, &band, &json!(logos)), "bộ xử lý phim tài liệu").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

/// The edited cuts handed to the engine as a file: a 180-cut film is too long for a command line.
const SLICE_REQUEST: &str = ".dubflow-work/slice_edits.json";

/// Cuts edited in Chỉnh sửa (#630): per scene, each cut's footage, start in the film and own cover; the next render uses them.
#[tauri::command]
pub async fn docu_slices(dir: String, scenes: Value) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    let list = scenes.as_array().filter(|list| !list.is_empty() && list.len() <= 2000).ok_or_else(|| fail("Không có lát cắt nào để lưu"))?;
    for work in [".dubflow-work/visual", ".dubflow-work/render"] {
        if crate::product::read_small_json(&dir.join(work).join("status.json"), 64 * 1024).is_some_and(|status| status["state"] == "RUNNING") {
            return Err(fail("Đợi lập kế hoạch hoặc dựng phim xong rồi hãy sửa lát cắt"));
        }
    }
    let body = serde_json::to_vec(&json!({ "scenes": list })).map_err(|error| fail(error.to_string()))?;
    if body.len() > 4 * 1024 * 1024 { return Err(fail("Quá nhiều lát cắt trong một lần lưu")); }
    let request = dir.join(SLICE_REQUEST);
    fs::write(&request, body).map_err(|error| fail(format!("Không lưu được lát cắt: {error}")))?;
    let args: Vec<OsString> = vec!["-m".into(), "engine.dubflow.docu".into(), "slices".into(), "--run-dir".into(), dir.clone().into(),
        "--request".into(), request.clone().into()];
    let result = python_json(args, "bộ xử lý phim tài liệu").await;
    let _ = fs::remove_file(&request);
    let result = result?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

#[allow(clippy::too_many_arguments)]
fn options_args(dir: &Path, graphics: bool, captions: bool, music: &str, music_path: Option<&Path>, sfx: Option<bool>, mix: Option<&str>,
                caption_size: Option<&str>) -> Vec<OsString> {
    let mut args: Vec<OsString> = vec!["-m".into(), "engine.dubflow.docu".into(), "options".into(), "--run-dir".into(), dir.into(),
        "--graphics".into(), graphics.to_string().into(), "--captions".into(), captions.to_string().into(), "--music".into(), music.into()];
    if let Some(path) = music_path { args.extend(["--music-path".into(), path.into()]); }
    // Left out, the saved choice stays (callers that only move the cards and music, such as the layer split).
    if let Some(sfx) = sfx { args.extend(["--sfx".into(), sfx.to_string().into()]); }
    if let Some(mix) = mix { args.extend(["--mix".into(), mix.into()]); }
    if let Some(size) = caption_size { args.extend(["--caption-size".into(), size.into()]); }
    args
}

/// What the next rough cut draws (number cards, captions) and plays (music bed); saved in the project.
#[tauri::command]
#[allow(clippy::too_many_arguments)]
pub async fn docu_render_options(dir: String, graphics: bool, captions: bool, music: String, music_path: Option<String>,
                                 sfx: Option<bool>, mix: Option<String>, caption_size: Option<String>) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    if !["generated", "file", "none"].contains(&music.as_str()) { return Err(fail("Lựa chọn nhạc nền không hợp lệ")); }
    // #1201: "large" captions on a solid box, for viewers of 50 and over.
    if caption_size.as_deref().is_some_and(|size| !["normal", "large"].contains(&size)) { return Err(fail("Cỡ phụ đề không hợp lệ")); }
    if mix.as_deref().is_some_and(|mix| !["auto", "standard", "mega"].contains(&mix)) { return Err(fail("Lựa chọn hậu kỳ âm thanh không hợp lệ")); }
    let path = match music_path.as_deref().filter(|value| !value.is_empty()) {
        Some(value) => Some(absolute_file(value, &["mp3", "wav", "m4a", "aac", "flac", "ogg", "opus"], Some(512 * 1024 * 1024))
            .map_err(|_| fail("Chọn file nhạc MP3, WAV, M4A, AAC, FLAC, OGG hoặc OPUS"))?),
        None => None,
    };
    let result = python_json(options_args(&dir, graphics, captions, &music, path.as_deref(), sfx, mix.as_deref(), caption_size.as_deref()),
        "bộ xử lý phim tài liệu").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result["options"].clone())
}

/// The music bed kept beside the project when the film is split into layers (Issue #525).
const LAYER_BED: &str = "music_bed.wav";

/// The film kept whole before "Tách lớp để chỉnh" renders it clean (ADR-0063): its auto mix's music, ambience and cues,
/// its cards and its captions become the layered draft (`docu_edit_draft`).
const LAYERS_FULL: &str = "ban-day-du-truoc-tach-lop";

fn keep_render_args(dir: &Path, name: &str) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "keep-render".into(), "--run-dir".into(), dir.into(), "--name".into(), name.into()]
}

fn edit_draft_args(dir: &Path, root: &Path, full: &str) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "edit-draft".into(), "--run-dir".into(), dir.into(),
        "--ffmpeg".into(), root.join("runtime/media/ffmpeg.exe").into(), "--ffprobe".into(), root.join("runtime/media/ffprobe.exe").into(),
        "--full".into(), full.into()]
}

/// Whether the last render's layers can come back as a layered draft: the auto mix (#1026) made it and it burned in
/// cards, music or sound effects.
fn layered_split(before: &Value) -> bool {
    before["mix"] == "auto" && (before["graphics"] == true || before["music"].as_str().is_some_and(|music| music != "none") || before["sfx"] == true)
}

/// Split the film into layers for Chỉnh sửa (Issue #525): keep the current
/// music bed as a file, render a clean picture (no number cards, captions or
/// music) and say what was burned before, so the editor puts those back as
/// Chữ texts, Phụ đề lines and an Âm thanh clip. A film the auto mix made is
/// kept whole first and rendered without its sound effects too: its layers
/// come back as the layered draft of ADR-0063 (`full` names the kept render).
#[tauri::command]
pub async fn docu_layers(dir: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    if !dir.join("visual_plan.json").is_file() { return Err(fail("Hãy lập kế hoạch hình ảnh trước khi dựng bản nháp")); }
    for work in [".dubflow-work/visual", ".dubflow-work/render"] {
        if crate::product::read_small_json(&dir.join(work).join("status.json"), 64 * 1024).is_some_and(|status| status["state"] == "RUNNING") {
            return Err(fail("Đợi lập kế hoạch hoặc dựng phim xong rồi hãy tách lớp"));
        }
    }
    let status = crate::product::read_small_json(&dir.join(".dubflow-work/render/status.json"), 64 * 1024).unwrap_or(Value::Null);
    let before = &status["overlays"];
    let music = before["music"].as_str().unwrap_or("none").to_owned();
    let layered = layered_split(before);
    if layered {
        let kept = python_json(keep_render_args(&dir, LAYERS_FULL), "bộ xử lý phim tài liệu").await?;
        if kept["state"] != "COMPLETED" { return Err(fail(script_error(&kept))); }
    }
    let bed = dir.join(".dubflow-work/render/bed.wav");
    let kept = if !layered && music != "none" && bed.is_file() {
        let target = dir.join(LAYER_BED);
        let partial = dir.join(format!("{LAYER_BED}.partial"));
        fs::copy(&bed, &partial).and_then(|_| fs::rename(&partial, &target)).map_err(|error| fail(format!("Không giữ được nhạc nền: {error}")))?;
        crate::sfx::allow_files(&[target.clone()]);
        Some(display_path(&target))
    } else {
        None
    };
    let result = python_json(options_args(&dir, false, false, "none", None, layered.then_some(false), None, None), "bộ xử lý phim tài liệu").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    let root = version_root()?;
    spawn_job(&dir, &RENDER_JOB, render_args(&dir, &root))?;
    // music_path and sfx let a cancelled split put the film's own options back.
    Ok(json!({"graphics": before["graphics"] == true, "captions": before["captions"] == true, "music": music,
        "music_path": before["music_path"].as_str(), "sfx": before["sfx"] == true, "bed": kept, "full": layered.then_some(LAYERS_FULL)}))
}

/// The layered Chỉnh sửa draft of a film "Tách lớp để chỉnh" just rendered clean, from the full render it kept before
/// (ADR-0063, Issue #1074): every sound of the auto mix, the cards, the captions and the markers, installed as the draft.
#[tauri::command]
pub async fn docu_edit_draft(dir: String, full: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    if full != LAYERS_FULL { return Err(fail("Bản dựng đầy đủ không hợp lệ")); }
    let root = version_root()?;
    let result = python_json(edit_draft_args(&dir, &root, &full), "bộ dựng bản nháp nhiều lớp").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

fn capcut_args(dir: &Path) -> Vec<OsString> {
    vec!["-m".into(), "engine.dubflow.docu".into(), "capcut".into(), "--run-dir".into(), dir.into()]
}

/// The rough cut as a CapCut draft, listed in CapCut's own projects (phase 4a); refused while CapCut runs.
#[tauri::command]
pub async fn docu_capcut(dir: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    if !dir.join("documentary.mp4").is_file() { return Err(fail("Hãy dựng bản nháp trước khi xuất sang CapCut")); }
    let result = python_json(capcut_args(&dir), "bộ xuất CapCut").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

fn capcut_exe() -> Option<PathBuf> {
    let exe = PathBuf::from(std::env::var_os("LOCALAPPDATA")?).join("CapCut/Apps/CapCut.exe");
    exe.is_file().then_some(exe)
}

/// How to connect Claude to this install's MCP server (phase 4b): the bundled
/// Python runs `engine.dubflow.mcp` with the app folder on its path.
fn mcp_connection(root: &Path) -> Value {
    let python = display_path(&root.join("runtime/python.exe"));
    let app = display_path(&root.join("app"));
    let desktop = json!({"mcpServers": {"dubflow": {"command": python, "args": ["-B", "-m", "engine.dubflow.mcp"], "env": {"PYTHONPATH": app}}}});
    json!({
        "python": python, "app": app,
        "claudeCode": format!("claude mcp add dubflow --scope user -e PYTHONPATH=\"{app}\" -- \"{python}\" -B -m engine.dubflow.mcp"),
        "claudeDesktop": serde_json::to_string_pretty(&desktop).unwrap_or_default(),
    })
}

#[tauri::command]
pub fn docu_mcp_connection() -> Result<Value, String> {
    Ok(mcp_connection(&version_root()?))
}

/// What an MCP client (Claude) is doing now and did last, written by the MCP server (engine/dubflow/mcp/activity.py).
#[tauri::command]
pub fn docu_mcp_activity() -> Result<Option<Value>, String> {
    Ok(crate::product::read_small_json(&control_root()?.join("control").join("mcp-activity.json"), 256 * 1024))
}

/// Start CapCut so the user can open the exported draft.
#[tauri::command]
pub fn docu_launch_capcut() -> Result<(), String> {
    let exe = capcut_exe().ok_or_else(|| fail("Không tìm thấy CapCut trên máy này"))?;
    Command::new(exe).spawn().map(|_| ()).map_err(|_| fail("Không mở được CapCut"))
}

/// Validate a draft with the engine, which publishes `documentary_script.json` and returns it normalised.
#[tauri::command]
pub async fn docu_check_script(dir: String, script: Value) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    let bytes = serde_json::to_vec(&script).map_err(|_| fail("Kịch bản không hợp lệ"))?;
    if bytes.len() as u64 > SCRIPT_LIMIT { return Err(fail("Kịch bản vượt quá 4 MB")); }
    let draft = dir.join(".dubflow-work/script-draft.json");
    let mut file = fs::File::create(&draft).map_err(|_| fail("Không ghi được bản nháp kịch bản"))?;
    file.write_all(&bytes).map_err(|_| fail("Không ghi được bản nháp kịch bản"))?;
    let result = python_json(check_args(&dir, &draft), "bộ kiểm tra kịch bản").await?;
    if result["state"] == "FAILED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

/// The project's script brief (#1185), as MCP get_script_brief gives it: the page's AI writes a German film from its
/// rules, chapter budgets and metric, euro and DACH quantity facts.
#[tauri::command]
pub async fn docu_brief(dir: String) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    let result = python_json(brief_args(&dir), "bộ đọc dự án phim tài liệu").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result["brief"].clone())
}

/// The kinds the page's licensed archive search asks for (engine/dubflow/docu/archives.py SOURCES, MEDIA).
const ARCHIVE_SOURCES: [&str; 2] = ["commons", "archive"];
const ARCHIVE_MEDIA: [&str; 2] = ["image", "video"];

/// A short line of text for the engine: no control characters, 1..=`limit` characters.
fn short_text(value: &str, limit: usize) -> bool {
    !value.trim().is_empty() && value.chars().count() <= limit && !value.chars().any(char::is_control)
}

fn archive_search_args(query: &str, source: &str, media: &str) -> Vec<OsString> {
    // "--name=value": a query or an id starting with "-" stays a value.
    vec!["-m".into(), "engine.dubflow.docu".into(), "archive-search".into(), format!("--query={query}").into(),
        format!("--source={source}").into(), format!("--media={media}").into()]
}

fn archive_download_args(source: &str, id: &str, file: Option<&str>) -> Vec<OsString> {
    let mut args: Vec<OsString> = vec!["-m".into(), "engine.dubflow.docu".into(), "archive-download".into(),
        format!("--source={source}").into(), format!("--id={id}").into()];
    if let Some(file) = file { args.push(format!("--file={file}").into()); }
    args
}

/// "Kho ảnh/video có giấy phép" (#1203): the engine asks Wikimedia Commons' and the Internet Archive's public APIs, as
/// MCP's search_archives does; only public-domain, CC0, CC BY and CC BY-SA items come back.
#[tauri::command]
pub async fn docu_archive_search(query: String, source: String, media: String) -> Result<Value, String> {
    let query = query.split_whitespace().collect::<Vec<_>>().join(" ");
    if !short_text(&query, 200) || query.chars().count() < 2 { return Err(fail("Nhập từ 2 đến 200 ký tự để tìm")); }
    if !(source == "all" || ARCHIVE_SOURCES.contains(&source.as_str())) || !ARCHIVE_MEDIA.contains(&media.as_str()) {
        return Err(fail("Kho hoặc loại tìm kiếm không hợp lệ"));
    }
    let result = python_json(archive_search_args(&query, &source, &media), "bộ tìm kho ảnh có giấy phép").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

/// Download one item found by `docu_archive_search` into Videos\DubFlow Sources with its info.json (author, licence,
/// page), as MCP's download_archive_item does; the licence is read again from the archive. Returns the source to add.
#[tauri::command]
pub async fn docu_archive_download(source: String, id: String, file: Option<String>) -> Result<Value, String> {
    if !ARCHIVE_SOURCES.contains(&source.as_str()) { return Err(fail("Kho không hợp lệ")); }
    if !short_text(&id, 250) || file.as_deref().is_some_and(|name| !short_text(name, 250)) { return Err(fail("Mục trong kho không hợp lệ")); }
    let result = python_json(archive_download_args(&source, &id, file.as_deref()), "bộ tải kho ảnh có giấy phép").await?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result)
}

/// The changed plan options handed to the engine as a file (engine/dubflow/docu/planopts.py).
const PLAN_OPTIONS_REQUEST: &str = ".dubflow-work/plan_options_request.json";

fn plan_options_args(dir: &Path, changes: Option<&Path>) -> Vec<OsString> {
    let mut args: Vec<OsString> = vec!["-m".into(), "engine.dubflow.docu".into(), "plan-options".into(), "--run-dir".into(), dir.into()];
    if let Some(path) = changes { args.extend(["--set".into(), path.into()]); }
    args
}

/// The project's plan options (#1202), as MCP's get_plan_options gives them (value, default, limits); `changes`
/// ({option: value, or null for the default}) saves some first. The next "Lập kế hoạch hình ảnh" uses them.
#[tauri::command]
pub async fn docu_plan_options(dir: String, changes: Option<Value>) -> Result<Value, String> {
    let dir = docu_dir(&dir)?;
    let request = dir.join(PLAN_OPTIONS_REQUEST);
    if let Some(changes) = &changes {
        let map = changes.as_object().filter(|map| !map.is_empty() && map.len() <= 32).ok_or_else(|| fail("Không có tùy chọn nào để lưu"))?;
        fs::write(&request, serde_json::to_vec(map).map_err(|_| fail("Tùy chọn không hợp lệ"))?)
            .map_err(|_| fail("Không lưu được tùy chọn kế hoạch"))?;
    }
    let result = python_json(plan_options_args(&dir, changes.is_some().then_some(request.as_path())), "bộ xử lý phim tài liệu").await;
    if changes.is_some() { let _ = fs::remove_file(&request); }
    let result = result?;
    if result["state"] != "COMPLETED" { return Err(fail(script_error(&result))); }
    Ok(result["options"].clone())
}

/// Pick a local documentary video or subtitle through the host file dialog.
#[tauri::command]
pub fn docu_pick_file(kind: String) -> Result<Option<String>, String> {
    let dialog = rfd::FileDialog::new();
    let file = match kind.as_str() {
        "video" => dialog.set_title("Chọn video nguồn").add_filter("Video", &VIDEO_EXTENSIONS).pick_file(),
        "subtitles" => dialog.set_title("Chọn phụ đề SRT").add_filter("Phụ đề SRT", &["srt"]).pick_file(),
        "image" => dialog.set_title("Chọn ảnh nguồn").add_filter("Ảnh", &IMAGE_EXTENSIONS).pick_file(),
        "music" => dialog.set_title("Chọn file nhạc nền").add_filter("Nhạc", &["mp3", "wav", "m4a", "aac", "flac", "ogg", "opus"]).pick_file(),
        _ => return Err(fail("Loại file phim tài liệu không hợp lệ")),
    };
    Ok(file.map(|path| display_path(&path)))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::time::Duration;

    fn request(sources: Vec<Value>) -> DocuRequest {
        serde_json::from_value(json!({"title":"Công trình lớn","topic":"Ghi chú", "targetMinutes":11,
            "cinematicFramingPreset":"none", "burnEndCredits":false, "sources":sources, "outputRoot":null})).unwrap()
    }

    fn local_source(video: &Path, subtitles: &Path, title: &str) -> Value {
        json!({"kind":"file","video":display_path(video),"subtitles":display_path(subtitles),"title":title})
    }

    fn file_fixture(base: &Path) -> (PathBuf, PathBuf) {
        let video = base.join("source.mp4");
        let subtitles = base.join("source.srt");
        fs::create_dir_all(base).unwrap();
        fs::write(&video, b"video").unwrap();
        fs::write(&subtitles, b"1\n00:00:00,000 --> 00:00:01,000\nHello\n").unwrap();
        (video, subtitles)
    }

    #[test]
    fn the_film_language_goes_into_the_spec() {
        // #1185: English by default and without a key in spec.json (as every earlier project); German as "de".
        let english = request(vec![]);
        assert_eq!(film_language(&english).unwrap(), "en");
        assert!(spec_value(&english, "en", vec![]).get("language").is_none());
        let with = |language: Value| serde_json::from_value::<DocuRequest>(json!({"title":"Đập","topic":"", "targetMinutes":11,
            "cinematicFramingPreset":"none", "burnEndCredits":false, "sources":[], "outputRoot":null, "filmLanguage":language})).unwrap();
        let german = with(json!("de"));
        assert_eq!(film_language(&german).unwrap(), "de");
        assert_eq!(spec_value(&german, "de", vec![])["language"], "de");
        assert!(film_language(&with(json!("en"))).is_ok() && film_language(&with(Value::Null)).is_ok());
        for bad in ["fr", "DE", ""] {
            assert!(film_language(&with(json!(bad))).is_err(), "{bad}");
        }
        let args: Vec<String> = brief_args(Path::new("C:/run")).iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(args, ["-m", "engine.dubflow.docu", "brief", "--run-dir", "C:/run"]);
        // The editor's Phụ đề track follows the spec.
        let base = std::env::temp_dir().join(format!("dubflow-docu-language-{}", std::process::id()));
        fs::create_dir_all(base.join(".dubflow-work")).unwrap();
        assert!(captions_file(&base).ends_with("captions_en.srt"), "no spec: English");
        fs::write(base.join(".dubflow-work/spec.json"), json!({"schema_version": 1, "sources": [], "language": "de"}).to_string()).unwrap();
        assert!(captions_file(&base).ends_with("captions_de.srt"));
        fs::remove_dir_all(&base).unwrap();
    }

    #[test]
    fn validates_request_fields_and_unknown_keys() {
        let base = std::env::temp_dir().join(format!("dubflow-docu-validation-{}", std::process::id()));
        let (video, subtitles) = file_fixture(&base);
        let good = vec![local_source(&video, &subtitles, "Nguồn một"), local_source(&video, &subtitles, "Nguồn hai")];
        assert!(resolve_sources(&request(good.clone())).is_ok());
        // Tier-3: up to 15 sources, ids src_01..src_15; the 16th is refused.
        let many: Vec<Value> = (0..15).map(|index| local_source(&video, &subtitles, &format!("Nguồn {index}"))).collect();
        let resolved = resolve_sources(&request(many.clone())).unwrap();
        assert_eq!(resolved.last().unwrap().id, "src_15");
        let mut too_many = many;
        too_many.push(local_source(&video, &subtitles, "Nguồn thừa"));
        assert!(resolve_sources(&request(too_many)).is_err());
        let parsed = |value: Value| serde_json::from_value::<DocuRequest>(value).unwrap();
        let valid = json!({"title":"Công trình lớn","topic":"Ghi chú", "targetMinutes":11,
            "cinematicFramingPreset":"none", "burnEndCredits":false, "sources":good, "outputRoot":null});
        for (field, value) in [("title", json!("")), ("title", json!("x".repeat(121))), ("topic", json!("x".repeat(601))),
            ("topic", json!("x\u{0001}")), ("targetMinutes", json!(2)), ("targetMinutes", json!(21)),
            ("cinematicFramingPreset", json!("other")), ("sources", json!([])),
            ("sources", json!([local_source(&video, &subtitles, "A")]))] {
            let mut bad = valid.clone(); bad[field] = value;
            assert!(resolve_sources(&parsed(bad)).is_err(), "{field}");
        }
        let mut fractional = valid.clone();
        fractional["targetMinutes"] = json!(3.5);
        assert!(serde_json::from_value::<DocuRequest>(fractional).is_err());
        let mut unknown = valid;
        unknown["extra"] = json!(true);
        assert!(serde_json::from_value::<DocuRequest>(unknown).is_err());
        // No subtitles: accepted; the speech is recognised when the run folder exists.
        let plain = json!({"kind":"file","video":display_path(&video),"title":"Plain"});
        let resolved = resolve_sources(&request(vec![plain.clone(), local_source(&video, &subtitles, "B")])).unwrap();
        assert!(resolved[0].transcript.is_none());
        assert!(resolved[1].transcript.is_some());
        let args: Vec<String> = transcribe_args(&video, Path::new("C:/run/src_01"), Path::new("C:/v"), Path::new("C:/m"))
            .iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(&args[..3], ["-m", "engine.dubflow.docu", "transcribe"]);
        assert!(args.contains(&"C:/m".to_owned()) && args.iter().any(|arg| arg.ends_with("app")));
        fs::write(&subtitles, vec![b' '; 8 * 1024 * 1024 + 1]).unwrap();
        assert!(resolve_sources(&request(vec![local_source(&video, &subtitles, "A"), local_source(&video, &subtitles, "B")])).is_err());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn stills_and_downloaded_files_go_through_the_engine() {
        // #1203: a still picture (with its description) and a file DubFlow downloaded (info.json beside it) are prepared
        // by the engine's `source`, as MCP's add_sources prepares them; a plain file keeps the app's own path.
        let base = std::env::temp_dir().join(format!("dubflow-docu-still-{}", std::process::id()));
        let (video, subtitles) = file_fixture(&base);
        let image = base.join("dam.jpg");
        fs::write(&image, b"jpeg").unwrap();
        let still = json!({"kind":"image","image":display_path(&image),"description":"  The dam in 1994.  ","title":"Archive photo"});
        let resolved = resolve_sources(&request(vec![still.clone(), local_source(&video, &subtitles, "Tour")])).unwrap();
        assert_eq!(resolved[0].page.as_ref().unwrap(), &json!({"image": display_path(&image), "title": "Archive photo", "description": "The dam in 1994."}));
        assert!(resolved[1].page.is_none(), "a plain file stays as before");
        let bare = json!({"kind":"image","image":display_path(&image),"title":"Photo"});
        assert!(resolve_sources(&request(vec![bare, still.clone()])).unwrap()[0].page.as_ref().unwrap().get("description").is_none());
        for bad in [json!({"kind":"image","image":display_path(&video),"title":"Not a picture"}),
                    json!({"kind":"image","image":"relative.jpg","title":"Relative"}),
                    json!({"kind":"image","image":display_path(&image),"video":display_path(&video),"title":"Both"}),
                    json!({"kind":"image","image":display_path(&image),"subtitles":display_path(&subtitles),"title":"Lines"}),
                    json!({"kind":"image","image":display_path(&image),"description":"x".repeat(2001),"title":"Long"}),
                    json!({"kind":"file","video":display_path(&video),"description":"x","title":"Text on a video"}),
                    json!({"kind":"job","outputPath":"C:/a/final_vi.mp4","image":display_path(&image),"title":"Job"})] {
            assert!(resolve_sources(&request(vec![bad.clone(), still.clone()])).is_err(), "{bad}");
        }
        // A downloaded file: its record beside it sends it through the engine, subtitles and all.
        fs::write(base.join("info.json"), json!({"provider": "Internet Archive", "kind": "video"}).to_string()).unwrap();
        let resolved = resolve_sources(&request(vec![local_source(&video, &subtitles, " Film "), still])).unwrap();
        assert_eq!(resolved[0].page.as_ref().unwrap(),
            &json!({"video": display_path(&video), "title": "Film", "subtitles": display_path(&subtitles)}));
        let args: Vec<String> = source_args(Path::new("C:/run"), "src_02", Path::new("C:/run/item.json"), Path::new("C:/v"), Path::new("C:/m"))
            .iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(&args[..6], ["-m", "engine.dubflow.docu", "source", "--run-dir", "C:/run", "--id=src_02"]);
        assert!(args.contains(&"C:/m".to_owned()) && args.iter().any(|arg| arg.ends_with("ffprobe.exe")));
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn archive_and_plan_option_commands() {
        let strings = |args: Vec<OsString>| args.iter().map(|arg| arg.to_string_lossy().into_owned()).collect::<Vec<_>>();
        assert_eq!(strings(archive_search_args("-dam 1950", "all", "image")),
            ["-m", "engine.dubflow.docu", "archive-search", "--query=-dam 1950", "--source=all", "--media=image"]);
        assert_eq!(strings(archive_download_args("archive", "-item", Some("a b.mp4"))),
            ["-m", "engine.dubflow.docu", "archive-download", "--source=archive", "--id=-item", "--file=a b.mp4"]);
        assert_eq!(strings(archive_download_args("commons", "File:Dam.jpg", None)).len(), 5);
        assert!(short_text("File:Dam.jpg", 250) && !short_text(" ", 250) && !short_text("a\nb", 250) && !short_text(&"x".repeat(251), 250));
        assert_eq!(strings(plan_options_args(Path::new("C:/run"), None)), ["-m", "engine.dubflow.docu", "plan-options", "--run-dir", "C:/run"]);
        assert_eq!(strings(plan_options_args(Path::new("C:/run"), Some(Path::new("C:/run/o.json"))))[5..], ["--set", "C:/run/o.json"]);
        let large = strings(options_args(Path::new("C:/run"), true, true, "none", None, None, None, Some("large")));
        assert_eq!(large[large.len() - 2..], ["--caption-size", "large"]);
        use tauri::async_runtime::block_on;
        assert!(block_on(docu_archive_search("x".into(), "all".into(), "image".into())).is_err());
        assert!(block_on(docu_archive_search("dam".into(), "flickr".into(), "image".into())).is_err());
        assert!(block_on(docu_archive_search("dam".into(), "all".into(), "audio".into())).is_err());
        assert!(block_on(docu_archive_download("all".into(), "File:Dam.jpg".into(), None)).is_err());
        assert!(block_on(docu_archive_download("archive".into(), "item\u{0}".into(), None)).is_err());
    }

    #[test]
    fn resolves_job_transcript_manifest_verbatim_path_and_credit() {
        let base = std::env::temp_dir().join(format!("dubflow-docu-job-{}", std::process::id()));
        let job = base.join("DubFlow Output/job - vi");
        let original = base.join("original.mkv");
        fs::create_dir_all(job.join(".dubflow-work")).unwrap();
        fs::write(job.join("final_vi.mp4"), b"dubbed").unwrap();
        fs::write(job.join(".dubflow-work/translation.json"), b"{}").unwrap();
        fs::write(job.join(".dubflow-work/transcript.json"), b"{}").unwrap();
        fs::write(&original, b"original").unwrap();
        fs::write(job.join("job_manifest.json"), json!({"source":{"path":format!(r"\\?\{}", original.display())}}).to_string()).unwrap();
        fs::write(job.join("source_credit.json"), json!({"schema_version":1,"url":"https://example.org/a"}).to_string()).unwrap();
        let source = resolve_job(&display_path(&job.join("final_vi.mp4")), "Job title").unwrap();
        assert_eq!(source.video, original);
        assert_eq!(display_path(source.transcript.as_deref().unwrap()), display_path(&job.canonicalize().unwrap().join(".dubflow-work").join("transcript.json")));
        assert_eq!(source.origin_url.as_deref(), Some("https://example.org/a"));
        assert!(source.credit.is_some());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn names_and_checks_run_folder_boundary() {
        let base = std::env::temp_dir().join(format!("dubflow-docu-boundary-{}", std::process::id()));
        let output = output_dir(&base, &format!("Large: project / {}", "文".repeat(80)), "seed");
        assert_eq!(output.file_name().unwrap().to_string_lossy().len(), 16);
        assert!(output.parent().unwrap().file_name().unwrap().to_string_lossy().starts_with(PREFIX));
        fs::create_dir_all(output.join(".dubflow-work")).unwrap();
        fs::write(output.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[]}).to_string()).unwrap();
        assert_eq!(docu_dir(&display_path(&output)).unwrap(), output.canonicalize().unwrap());
        assert!(docu_dir("relative").is_err());
        assert!(docu_dir(&display_path(&base)).is_err());
        let args = context_args(Path::new("spec.json"), Path::new("ffprobe.exe"));
        assert_eq!(args.iter().map(|arg| arg.to_string_lossy().into_owned()).collect::<Vec<_>>(),
            ["-m", "engine.dubflow.docu", "context", "--spec", "spec.json", "--ffprobe", "ffprobe.exe"]);
        let args = check_args(Path::new("run"), Path::new("draft.json"));
        assert_eq!(args.iter().map(|arg| arg.to_string_lossy().into_owned()).collect::<Vec<_>>(),
            ["-m", "engine.dubflow.docu", "check", "--run-dir", "run", "--script", "draft.json"]);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn narration_commands_and_info() {
        let base = std::env::temp_dir().join(format!("dubflow-docu-narration-{}", std::process::id()));
        let output = output_dir(&base, "Lời đọc", "seed-narration");
        fs::create_dir_all(output.join(".dubflow-work")).unwrap();
        fs::write(output.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[]}).to_string()).unwrap();
        let dir = output.canonicalize().unwrap();
        assert!(narration_info(&dir)["audio"].is_null());
        write_job_status(&dir.join(".dubflow-work/narration"), "RUNNING", "Đang đọc").unwrap();
        assert_eq!(docu_narration_status(display_path(&dir)).unwrap()["status"]["state"], "RUNNING");
        docu_narration_cancel(display_path(&dir)).unwrap();
        assert!(dir.join(".dubflow-work/narration/cancel").is_file());
        // The audio counts only with its timeline.
        fs::write(dir.join("narration.wav"), b"RIFF").unwrap();
        assert!(narration_info(&dir)["audio"].is_null());
        fs::write(dir.join("master_audio_timeline.json"), json!({"schema_version":1,"duration":12.5}).to_string()).unwrap();
        assert!(narration_info(&dir)["audio"].as_str().unwrap().ends_with("narration.wav"));
        assert_eq!(narration_info(&dir)["timeline"]["duration"], 12.5);
        // The player may stream this file, and only this one (#446).
        assert_eq!(narration_audio(&display_path(&dir.join("narration.wav"))).unwrap(), dir.join("narration.wav"));
        fs::write(dir.join("other.wav"), b"RIFF").unwrap();
        assert!(narration_audio(&display_path(&dir.join("other.wav"))).is_err());
        fs::create_dir_all(dir.join("sub")).unwrap();
        fs::write(dir.join("sub/narration.wav"), b"RIFF").unwrap();
        assert!(narration_audio(&display_path(&dir.join("sub/narration.wav"))).is_err());
        assert!(narration_audio("relative/narration.wav").is_err());
        let args: Vec<String> = narration_args(Path::new("run"), Path::new("v"), Path::new("models"), "am_michael", 1.0)
            .iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(args[..4], ["-B", "-m", "engine.dubflow.docu", "narrate"]);
        assert_eq!(args[args.len() - 4..], ["--voice", "am_michael", "--speed", "1.00"]);
        assert!(docu_narration_cancel("relative".into()).is_err());
        let profile: Value = serde_json::from_str(include_str!("../../../../models/manifests/production-kokoro-en-v1.json")).unwrap();
        assert_eq!(profile["default_voice_id"], "am_michael");
        assert!(profile["voices"].as_array().unwrap().iter().any(|voice| voice["voice_id"] == "am_michael"));
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn options_command_passes_every_choice() {
        let args = options_args(Path::new(r"C:\run"), true, false, "file", Some(Path::new(r"C:\music.mp3")), Some(false), Some("mega"), None);
        let text: Vec<String> = args.iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(text, ["-m", "engine.dubflow.docu", "options", "--run-dir", r"C:\run", "--graphics", "true", "--captions", "false",
            "--music", "file", "--music-path", r"C:\music.mp3", "--sfx", "false", "--mix", "mega"]);
        let kept = options_args(Path::new(r"C:\run"), false, false, "none", None, None, None, None);
        assert!(!kept.iter().any(|arg| arg == "--sfx"));
    }

    #[test]
    fn the_clean_framing_is_a_preset() {
        // ADR-0062: every slice cropped to its own text-free window.
        assert!(FRAMING_PRESETS.contains(&"clean"));
        assert!(!FRAMING_PRESETS.contains(&"blur"));
    }

    #[test]
    fn reframe_command_names_the_preset() {
        let args = reframe_args(Path::new(r"C:\run"), "letterbox_235");
        let text: Vec<String> = args.iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(text, ["-m", "engine.dubflow.docu", "reframe", "--run-dir", r"C:\run", "--preset", "letterbox_235"]);
    }

    #[test]
    fn plan_commands_and_info() {
        let base = std::env::temp_dir().join(format!("dubflow-docu-plan-{}", std::process::id()));
        let output = output_dir(&base, "Kế hoạch", "seed-plan");
        fs::create_dir_all(output.join(".dubflow-work")).unwrap();
        fs::write(output.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[]}).to_string()).unwrap();
        let dir = output.canonicalize().unwrap();
        assert!(docu_plan(display_path(&dir)).unwrap_err().contains("lời đọc"));
        assert!(visual_info(&dir)["plan"].is_null());
        fs::write(dir.join("visual_plan.json"), json!({"schema_version":1,"scenes":[]}).to_string()).unwrap();
        write_job_status(&dir.join(".dubflow-work/visual"), "COMPLETED", "Xong").unwrap();
        let info = docu_plan_status(display_path(&dir)).unwrap();
        assert_eq!(info["plan"]["schema_version"], 1);
        assert_eq!(info["status"]["state"], "COMPLETED");
        docu_plan_cancel(display_path(&dir)).unwrap();
        assert!(dir.join(".dubflow-work/visual/cancel").is_file());
        let args: Vec<String> = plan_args(Path::new("run"), Path::new("v"), Path::new("models")).iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(args[..4], ["-B", "-m", "engine.dubflow.docu", "plan"]);
        assert!(docu_plan_cancel("relative".into()).is_err());
        // The rough cut follows the plan.
        assert!(docu_render(display_path(&base)).is_err());
        fs::remove_file(dir.join("visual_plan.json")).unwrap();
        assert!(docu_render(display_path(&dir)).unwrap_err().contains("kế hoạch"));
        assert!(render_info(&dir)["video"].is_null());
        fs::write(dir.join("documentary.mp4"), b"mp4").unwrap();
        assert!(docu_render_status(display_path(&dir)).unwrap()["video"].as_str().unwrap().ends_with("documentary.mp4"));
        docu_render_cancel(display_path(&dir)).unwrap();
        assert!(dir.join(".dubflow-work/render/cancel").is_file());
        let args: Vec<String> = render_args(Path::new("run"), Path::new("v")).iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(args[..4], ["-B", "-m", "engine.dubflow.docu", "render"]);
        let connection = mcp_connection(Path::new("D:/Tools/DubFlow/versions/9.9.9"));
        assert!(connection["claudeCode"].as_str().unwrap().starts_with("claude mcp add dubflow --scope user -e PYTHONPATH=\""));
        assert!(connection["claudeCode"].as_str().unwrap().ends_with("python.exe\" -B -m engine.dubflow.mcp"));
        let desktop: Value = serde_json::from_str(connection["claudeDesktop"].as_str().unwrap()).unwrap();
        assert_eq!(desktop["mcpServers"]["dubflow"]["args"], json!(["-B", "-m", "engine.dubflow.mcp"]));
        assert!(desktop["mcpServers"]["dubflow"]["env"]["PYTHONPATH"].as_str().unwrap().ends_with("app"));
        let args: Vec<String> = capcut_args(Path::new("run")).iter().map(|arg| arg.to_string_lossy().into_owned()).collect();
        assert_eq!(args, ["-m", "engine.dubflow.docu", "capcut", "--run-dir", "run"]);
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn an_auto_mixed_film_splits_into_a_layered_draft() {
        assert!(layered_split(&json!({"mix": "auto", "graphics": false, "music": "generated", "sfx": false})));
        assert!(layered_split(&json!({"mix": "auto", "graphics": false, "music": "none", "sfx": true})));
        assert!(!layered_split(&json!({"mix": "auto", "graphics": false, "music": "none", "sfx": false})), "a clean film");
        assert!(!layered_split(&json!({"mix": "mega", "graphics": true, "music": "generated", "sfx": true})), "only the auto mix reports its layers");
        assert!(!layered_split(&json!({"graphics": true, "music": "generated"})), "a render older than the auto mix");
        let text = |args: Vec<OsString>| args.into_iter().map(|arg| arg.to_string_lossy().into_owned()).collect::<Vec<_>>();
        assert_eq!(text(keep_render_args(Path::new(r"C:\run"), LAYERS_FULL)),
            ["-m", "engine.dubflow.docu", "keep-render", "--run-dir", r"C:\run", "--name", LAYERS_FULL]);
        let args = text(edit_draft_args(Path::new(r"C:\run"), Path::new("C:/DubFlow/versions/1.2.13"), LAYERS_FULL));
        assert_eq!(args[..5], ["-m", "engine.dubflow.docu", "edit-draft", "--run-dir", r"C:\run"]);
        assert_eq!(args[args.len() - 2..], ["--full", LAYERS_FULL]);
        assert!(args.iter().any(|arg| arg.ends_with("ffprobe.exe")));
    }

    #[test]
    fn lists_only_documentary_runs_newest_first() {
        let base = std::env::temp_dir().join(format!("dubflow-docu-runs-{}", std::process::id()));
        let older = base.join("DubFlow Output").join(format!("{PREFIX}Cũ/run-000000000001"));
        let newer = base.join("DubFlow Output").join(format!("{PREFIX}Mới/run-000000000002"));
        for dir in [&older, &newer] {
            fs::create_dir_all(dir.join(".dubflow-work")).unwrap();
            fs::write(dir.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[],"title":"x"}).to_string()).unwrap();
            std::thread::sleep(Duration::from_millis(30));
        }
        fs::create_dir_all(base.join("DubFlow Output/Other/run-000000000003/.dubflow-work")).unwrap();
        fs::write(base.join("DubFlow Output/Other/run-000000000003/.dubflow-work/spec.json"), b"{}").unwrap();
        let runs = docu_runs(vec![display_path(&base)]);
        let found: Vec<_> = runs.iter().filter(|run| run["dir"].as_str().is_some_and(|dir| dir.starts_with(&display_path(&base.canonicalize().unwrap())))).collect();
        assert_eq!(found.iter().map(|run| run["spec"]["title"].as_str()).collect::<Vec<_>>(), [Some("x"), Some("x")]);
        assert_eq!(found[0]["dir"], display_path(&newer.canonicalize().unwrap()));
        assert!(!found[0]["script"].as_bool().unwrap());
        fs::remove_dir_all(base).unwrap();
    }

    /// Points `source_store()` at a test store on this thread until dropped.
    struct TestStore;
    impl TestStore {
        fn set(store: &Path) -> Self { TEST_STORE.with(|cell| *cell.borrow_mut() = Some(store.to_path_buf())); TestStore }
    }
    impl Drop for TestStore {
        fn drop(&mut self) { TEST_STORE.with(|cell| *cell.borrow_mut() = None); }
    }

    /// Every entry below `root` (links not followed): kind, size, mtime and content hash.
    fn snapshot(root: &Path) -> Vec<(String, bool, u64, std::time::SystemTime, String)> {
        let mut out = Vec::new();
        let mut stack = vec![root.to_path_buf()];
        while let Some(dir) = stack.pop() {
            for entry in fs::read_dir(&dir).unwrap() {
                let path = entry.unwrap().path();
                let meta = fs::symlink_metadata(&path).unwrap();
                let hash = if meta.is_file() { format!("{:x}", Sha256::digest(fs::read(&path).unwrap())) } else { String::new() };
                if meta.is_dir() && !meta.file_type().is_symlink() { stack.push(path.clone()); }
                out.push((display_path(path.strip_prefix(root).unwrap()), meta.is_dir(), meta.len(), meta.modified().unwrap(), hash));
            }
        }
        out.sort();
        out
    }

    /// A directory link: an NTFS junction (reparse point) on Windows, a symlink elsewhere.
    fn link_dir(target: &Path, link: &Path) {
        #[cfg(windows)]
        {
            let status = Command::new("cmd").args(["/C", "mklink", "/J"]).arg(link).arg(target)
                .stdout(Stdio::null()).status().unwrap();
            assert!(status.success(), "mklink /J failed");
            assert_eq!(fs::read_link(link).ok().and_then(|target| target.canonicalize().ok()), target.canonicalize().ok());
        }
        #[cfg(unix)]
        std::os::unix::fs::symlink(target, link).unwrap();
    }

    /// A store holding one source file, and two local sources outside it.
    fn store_fixture(name: &str) -> (PathBuf, PathBuf, Vec<Value>) {
        let base = std::env::temp_dir().join(format!("dubflow-docu-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let store = base.join("data").join("source-media");
        fs::create_dir_all(store.join("nested")).unwrap();
        fs::write(store.join("nested/source.mp4"), b"reserved source bytes").unwrap();
        let (video, subtitles) = file_fixture(&base.join("sources"));
        (base, store, vec![local_source(&video, &subtitles, "Nguồn một"), local_source(&video, &subtitles, "Nguồn hai")])
    }

    fn create_in(root: &Path, sources: &[Value]) -> Result<Value, String> {
        let value = json!({"title":"Công trình lớn","topic":"", "targetMinutes":5, "cinematicFramingPreset":"none",
            "burnEndCredits":false, "sources":sources, "outputRoot":display_path(root)});
        tauri::async_runtime::block_on(docu_create(serde_json::from_value(value).unwrap()))
    }

    fn refused<T: std::fmt::Debug>(result: Result<T, String>) {
        assert!(result.unwrap_err().contains("kho video nguồn"));
    }

    #[test]
    fn source_store_refuses_new_documentary_output() {
        let (base, store, sources) = store_fixture("store-create");
        let _store = TestStore::set(&store);
        let before = snapshot(&store);
        let mut roots = vec![store.clone(), store.join("nested")];
        // The same folder spelled differently still resolves into the store.
        roots.push(if cfg!(windows) { base.join("data").join("SOURCE-MEDIA").join("Nested") } else { store.join(".").join("nested") });
        for root in &roots {
            let error = create_in(root, &sources).unwrap_err();
            assert!(error.contains("kho video nguồn"), "{root:?}: {error}");
        }
        assert_eq!(snapshot(&store), before);
        // An ordinary folder outside the store still gets its run and spec.
        let outside = base.join("out");
        fs::create_dir_all(&outside).unwrap();
        let _ = create_in(&outside, &sources);
        let runs: Vec<_> = fs::read_dir(outside.join("DubFlow Output")).unwrap().flatten()
            .flat_map(|title| fs::read_dir(title.path()).unwrap().flatten().map(|run| run.path())).collect();
        assert_eq!(runs.len(), 1);
        assert!(runs[0].join(".dubflow-work/spec.json").is_file());
        assert!(is_run(&runs[0]));
        assert_eq!(snapshot(&store), before);
        // A path that cannot be resolved fails closed.
        assert!(outside_source_store(Path::new("relative"), &store).is_err());
        assert!(outside_source_store(&outside, &store).is_ok());
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn junction_aliases_into_source_store_are_refused() {
        let (base, store, sources) = store_fixture("store-junction");
        let _store = TestStore::set(&store);
        fs::create_dir_all(store.join("redirect")).unwrap();
        let before = snapshot(&store);
        // The chosen root is itself a junction into the store.
        let alias = base.join("alias");
        link_dir(&store, &alias);
        refused(create_in(&alias, &sources));
        refused(create_in(&alias.join("nested"), &sources));
        // An outside root whose `DubFlow Output` is redirected into the store.
        let outside = base.join("out");
        fs::create_dir_all(&outside).unwrap();
        link_dir(&store.join("redirect"), &outside.join("DubFlow Output"));
        refused(create_in(&outside, &sources));
        assert_eq!(snapshot(&store), before);
        // A run reached through the junction is still a run inside the store.
        let run = store.join("redirect").join(format!("{PREFIX}Cũ")).join("run-0000000000aa");
        fs::create_dir_all(run.join(".dubflow-work")).unwrap();
        fs::write(run.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[]}).to_string()).unwrap();
        let through = outside.join("DubFlow Output").join(format!("{PREFIX}Cũ")).join("run-0000000000aa");
        refused(docu_dir(&display_path(&through)));
        refused(docu_render_cancel(display_path(&through)));
        assert!(!run.join(".dubflow-work/render").exists());
        // Remove the links first so cleanup never follows them into the store.
        fs::remove_dir(&alias).unwrap();
        fs::remove_dir(outside.join("DubFlow Output")).unwrap();
        fs::remove_dir_all(base).unwrap();
    }

    #[test]
    fn existing_run_inside_source_store_is_refused_before_any_write() {
        let (base, store, _) = store_fixture("store-existing");
        let _store = TestStore::set(&store);
        let run = store.join("DubFlow Output").join(format!("{PREFIX}Cũ")).join("run-0000000000bb");
        fs::create_dir_all(run.join(".dubflow-work")).unwrap();
        fs::write(run.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[]}).to_string()).unwrap();
        for name in ["documentary_script.json", "master_audio_timeline.json", "visual_plan.json"] {
            fs::write(run.join(name), b"{}").unwrap();
        }
        fs::write(run.join("documentary.mp4"), b"mp4").unwrap();
        let before = snapshot(&store);
        let dir = display_path(&run);
        refused(docu_narrate(dir.clone(), "am_michael".into(), 1.0, None, None));
        refused(docu_plan(dir.clone()));
        refused(docu_render(dir.clone()));
        refused(docu_narration_cancel(dir.clone()));
        refused(docu_plan_cancel(dir.clone()));
        refused(docu_render_cancel(dir.clone()));
        refused(tauri::async_runtime::block_on(docu_check_script(dir.clone(), json!({"schema_version":1}))));
        refused(tauri::async_runtime::block_on(docu_capcut(dir.clone())));
        refused(docu_open(dir.clone()));
        refused(narration_audio(&display_path(&run.join("narration.wav"))));
        assert!(!is_run(&run));
        assert!(docu_runs(vec![display_path(&store)]).is_empty());
        assert_eq!(snapshot(&store), before);
        // The identical run outside the store still works.
        let outside = base.join("DubFlow Output").join(format!("{PREFIX}Cũ")).join("run-0000000000bb");
        fs::create_dir_all(outside.join(".dubflow-work")).unwrap();
        fs::write(outside.join(".dubflow-work/spec.json"), json!({"schema_version":1,"sources":[]}).to_string()).unwrap();
        docu_render_cancel(display_path(&outside)).unwrap();
        assert!(outside.join(".dubflow-work/render/cancel").is_file());
        assert_eq!(snapshot(&store), before);
        fs::remove_dir_all(base).unwrap();
    }
}
