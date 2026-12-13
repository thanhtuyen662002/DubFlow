//! Requests an agent leaves for the app: dubbing jobs for the queue (ADR-0058, Issue #998), edits for
//! Chỉnh sửa (ADR-0059, Issue #1002), SKU match checks for Bán hàng (ADR-0065, Issue #1109), product renders with
//! Tối ưu hậu kỳ (#1115), which the app runs with the vision AI chosen in Bán hàng, and questions about the cloud
//! voice keys' credits (ADR-0066, Issue #1146), which the app answers with masked keys only.
//!
//! DubFlow's MCP server writes `<data root>\control\inbox\<id>.json`; `take_inbox` hands them to the
//! frontend. Every request is untrusted input: bounded in number and size, checked again here, and only
//! ever turned into a queue job for a local video file or an editor draft of a finished video. Nothing in a
//! request is run. An accepted file moves to `inbox\accepted`, a refused one to `inbox\rejected` with a
//! `.reason.txt` the MCP server reports. `inbox_report` writes the frontend's answer to an accepted edit to
//! `inbox\results\<id>.json`.
//!
//! Nguồn sản phẩm (ADR-0065 amendment, Issue #1303): an agent may ask the open app to open a page of the Shopee /
//! TikTok allowlist in the dialog (`affiliate_open`, checked with `affiliate::agent_page`), to scan the page shown with
//! the same read-only scan as "Quét danh sách trên trang" (`affiliate_scan`), or to say what the dialog shows
//! (`affiliate_state`). Each carries `expires_at_s`, at most [`AFFILIATE_TTL_S`] ahead: a request the app takes later
//! is refused, so a page is never opened or scanned long after the agent asked. Scrolling stays with the user.
//!
//! Each look at the inbox also writes `<data root>\control\app.json` (Issue #1273): this process's id, the app's
//! version and when it looked. The MCP server tells an agent whose request waits whether the app is open and
//! looking, open but no longer looking (stuck: restart it), or closed.

use serde::Serialize;
use serde_json::{Map, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

const MAX_REQUESTS: usize = 20;
const MAX_SCANNED: usize = 200;
const MAX_BYTES: u64 = 64 * 1024;
/// An edit request carries the whole draft.
const MAX_EDIT_BYTES: u64 = 1024 * 1024;
const MAX_REPORT_BYTES: usize = 16 * 1024;
const QUALITIES: [&str; 3] = ["source", "1080p", "720p"];
const REPORT_STATES: [&str; 6] = ["SAVED", "EXPORTING", "REJECTED", "FAILED", "STARTED", "ANSWERED"];
/// What a product render request may ask (`product.rs::ProductRequest`, camelCase). Never `cpuOnly`, `visionAi`
/// (the app's own choices), `matchConfirmed` (only the user confirms), `reuseAudioFrom` or `look`.
const RENDER_KEYS: [&str; 21] = ["name", "price", "voiceId", "variants", "visuals", "music", "musicVolume", "background", "template",
    "features", "focus", "speed", "outputRoot", "mastering", "projectDir", "cleanFootage", "audio", "cta", "subtitles", "priceDisplay",
    "safeArea"];
/// What an agent's Tổng hợp run may ask (`compilation.rs::CompilationRequest`, camelCase, Issue #1147). Never `cpuOnly`
/// or the cloud voice's settings, which are the app's own.
const COMPILATION_KEYS: [&str; 10] = ["title", "layout", "voiceId", "speed", "music", "musicVolume", "intro", "outro", "items", "outputRoot"];
/// What an agent's Gói đăng bài run may ask (`package.rs::PackageRequest`, camelCase, Issue #1147).
const PACKAGE_KEYS: [&str; 8] = ["outputPath", "intro", "outro", "voiceId", "speed", "music", "musicVolume", "background"];
/// What an agent's documentary narration may ask (`docu.rs::docu_narrate`, Issue #1147): the project, and the English
/// voice and speed read when the cloud voice cannot be.
const NARRATE_KEYS: [&str; 3] = ["dir", "voice", "speed"];
/// What an agent's documentary CTA lines may ask (`docu.rs::docu_cta_voice`, Issue #1223): the project only; the lines
/// are read in the voice and key plan its narration was read with.
const CTA_KEYS: [&str; 1] = ["dir"];
/// The cloud voice's services an agent's run may name; "profile" follows the profile's switch for that tool.
const RUN_VOICE_SERVICES: [&str; 3] = ["profile", "vibi", "elevenlabs"];
const OPTION_KEYS: [&str; 10] = ["dub", "voice_id", "source_language", "burn_in", "blur_auto", "separate_background", "multi_voice",
    "translation_engine", "voice_service", "voice_key"];
/// Where one job's voice comes from (Issue #1146): the profile's choice, a service the profile's cloud voice is read
/// through, or the built-in voices.
const VOICE_SERVICES: [&str; 4] = ["profile", "vibi", "elevenlabs", "built_in"];
/// The most characters a credits question may ask about (vibi.rs checks it again).
const MAX_CREDIT_CHARACTERS: u64 = 10_000_000;

/// The longest an agent's Nguồn sản phẩm request waits for the app (#1303); the MCP server sets 10 minutes.
pub(crate) const AFFILIATE_TTL_S: u64 = 15 * 60;

/// The options of a request; `None` keeps the user's own default for that option.
#[derive(Debug, Default, PartialEq, Serialize)]
pub struct InboxOptions {
    pub dub: Option<bool>,
    pub voice_id: Option<String>,
    /// "auto" (detect), "zh" or "en".
    pub source_language: Option<String>,
    pub burn_in: Option<bool>,
    pub blur_auto: Option<bool>,
    pub separate_background: Option<bool>,
    pub multi_voice: Option<bool>,
    /// "argos" (offline) or "hachimi".
    pub translation_engine: Option<String>,
    /// "profile", "vibi", "elevenlabs" or "built_in" (Issue #1146).
    pub voice_service: Option<String>,
    /// The saved key (1-based) of the service the cloud voice is read through that starts the job.
    pub voice_key: Option<u64>,
}

#[derive(Debug, PartialEq, Serialize)]
pub struct InboxRequest {
    pub id: String,
    pub source_path: String,
    pub title: String,
    pub options: InboxOptions,
    /// The settings profile the job runs with (ADR-0061); `None` is the active one.
    pub profile: Option<String>,
}

/// Xuất video's options an edit request may ask for; `None` is the editor's default.
#[derive(Debug, Default, PartialEq, Serialize)]
pub struct EditExport {
    pub file_name: Option<String>,
    pub quality: Option<String>,
}

/// An agent's Chỉnh sửa draft for a finished dubbed video (ADR-0059); the frontend parses `project` with the editor's own model.
#[derive(Debug, PartialEq, Serialize)]
pub struct EditRequest {
    pub id: String,
    pub output_path: String,
    pub project: Value,
    pub export: Option<EditExport>,
}

/// An agent's request to check a SKU project's photos and clips against its reference photos (#1109); the app runs it
/// with the AI chosen in Bán hàng, whose key the agent never sees.
#[derive(Debug, PartialEq, Serialize)]
pub struct MatchRequest {
    pub id: String,
    pub project_dir: String,
    /// Only these footage items; `None` checks them all.
    pub footage_ids: Option<Vec<String>>,
}

/// An agent's question about the cloud voice keys (Issue #1146): every saved key's credits, masked, and for
/// `characters` in the profile's cloud voice which keys cover them. The app answers through `inbox_report`.
#[derive(Debug, PartialEq, Serialize)]
pub struct CreditsRequest {
    pub id: String,
    /// The settings profile whose cloud voice is asked about; `None` is the active one.
    pub profile: Option<String>,
    pub characters: u64,
}

/// An agent's run of Tổng hợp, Gói đăng bài or documentary narration with the profile's cloud voice (Issue #1147):
/// `request` is checked here for its keys only; the app adds the voice and its own choices, and the command checks
/// everything, as for the page's own request.
#[derive(Debug, PartialEq, Serialize)]
pub struct ToolRequest {
    pub id: String,
    pub request: Value,
    /// "profile" (the profile's switch for this tool), "vibi" or "elevenlabs".
    pub voice_service: String,
    /// The saved key (1-based) that starts the run.
    pub voice_key: Option<u64>,
    /// The settings profile whose cloud voice reads it (#1281, documentary narration only: the project's own);
    /// `None` is the active one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub profile: Option<String>,
}

/// An agent's product render with Tối ưu hậu kỳ (#1115): `request` is checked here for its keys only; `product_render`
/// checks everything in it, as for the page's own request.
#[derive(Debug, PartialEq, Serialize)]
pub struct RenderRequest {
    pub id: String,
    pub request: Value,
    /// The cloud voice for this render (Issue #1147): "profile", "vibi" or "elevenlabs"; `None` reads as the profile's
    /// switch for Bán hàng says.
    pub voice_service: Option<String>,
    pub voice_key: Option<u64>,
}

/// An agent's request for Nguồn sản phẩm (#1303): open `url` (an `affiliate::agent_page`), scan the page shown, or say
/// what the dialog shows. Only `affiliate_open` carries a `url`.
#[derive(Debug, PartialEq, Serialize)]
pub struct AffiliateRequest {
    pub id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub url: Option<String>,
}

#[derive(Debug, PartialEq, Serialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum Taken {
    Dubbing(InboxRequest),
    Edit(EditRequest),
    ProductMatch(MatchRequest),
    ProductRender(RenderRequest),
    VoiceCredits(CreditsRequest),
    Compilation(ToolRequest),
    Package(ToolRequest),
    DocuNarrate(ToolRequest),
    DocuCta(ToolRequest),
    AffiliateOpen(AffiliateRequest),
    AffiliateScan(AffiliateRequest),
    AffiliateState(AffiliateRequest),
}

impl Taken {
    pub fn id(&self) -> &str {
        match self {
            Taken::Dubbing(request) => &request.id,
            Taken::Edit(request) => &request.id,
            Taken::ProductMatch(request) => &request.id,
            Taken::ProductRender(request) => &request.id,
            Taken::VoiceCredits(request) => &request.id,
            Taken::Compilation(request) | Taken::Package(request) | Taken::DocuNarrate(request) | Taken::DocuCta(request) => &request.id,
            Taken::AffiliateOpen(request) | Taken::AffiliateScan(request) | Taken::AffiliateState(request) => &request.id,
        }
    }
}

#[tauri::command]
pub fn take_inbox() -> Result<Vec<Taken>, String> {
    let root = crate::data_root()?;
    let control = root.join("control");
    let now = SystemTime::now().duration_since(UNIX_EPOCH).map(|time| time.as_secs_f64()).unwrap_or(0.0);
    mark_seen(&control, now, &LAST_SEEN, std::process::id(), release_version());
    Ok(take_from(&control.join("inbox")))
}

/// The app's version, as `release_info` gives it.
fn release_version() -> &'static str {
    option_env!("DUBFLOW_RELEASE_VERSION").unwrap_or(env!("CARGO_PKG_VERSION"))
}

/// Seconds between two writes of `app.json`: the frontend looks every 4 s, and the MCP server calls a look older than
/// 60 s stale.
const SEEN_EVERY: f64 = 10.0;
/// When this process last wrote `app.json` (Unix seconds, as f64 bits; 0: not yet).
static LAST_SEEN: AtomicU64 = AtomicU64::new(0);

/// Writes `control\app.json` (pid, version, `seen_at` in Unix seconds) unless this process wrote it less than
/// `SEEN_EVERY` s ago. Written beside and renamed over the old one, so a reader never sees half of it; a failure only
/// leaves the old one (the inbox is still taken).
pub(crate) fn mark_seen(control: &Path, now: f64, last: &AtomicU64, pid: u32, version: &str) -> bool {
    let before = f64::from_bits(last.load(Ordering::Relaxed));
    if before > 0.0 && now - before < SEEN_EVERY && now >= before {
        return false;
    }
    let value = serde_json::json!({"schema_version": 1, "pid": pid, "version": version, "seen_at": now});
    let partial = control.join("app.json.partial");
    let written = fs::create_dir_all(control).is_ok()
        && fs::write(&partial, value.to_string()).is_ok()
        && fs::rename(&partial, control.join("app.json")).is_ok();
    if written {
        last.store(now.to_bits(), Ordering::Relaxed);
    }
    written
}

/// The frontend's answer to an edit request it accepted, for the MCP server to read.
#[tauri::command]
pub fn inbox_report(id: String, report: Value) -> Result<(), String> {
    let root = crate::data_root()?;
    write_report(&root.join("control").join("inbox"), &id, &report)
}

pub(crate) fn write_report(inbox: &Path, id: &str, report: &Value) -> Result<(), String> {
    if !valid_id(id) || !inbox.join("accepted").join(format!("{id}.json")).is_file() {
        return Err(crate::fail("Không có yêu cầu này trong hộp thư của DubFlow"));
    }
    let mut value = report.as_object().cloned().ok_or_else(|| crate::fail("Câu trả lời phải là một đối tượng"))?;
    if !value.get("state").and_then(Value::as_str).is_some_and(|state| REPORT_STATES.contains(&state)) {
        return Err(crate::fail("Trạng thái trả lời không hợp lệ"));
    }
    value.insert("schema_version".into(), Value::from(1));
    value.insert("id".into(), Value::from(id));
    let bytes = serde_json::to_vec(&Value::Object(value)).map_err(|_| crate::fail("Câu trả lời không hợp lệ"))?;
    if bytes.len() > MAX_REPORT_BYTES {
        return Err(crate::fail("Câu trả lời quá lớn"));
    }
    let dir = inbox.join("results");
    fs::create_dir_all(&dir).map_err(|_| crate::fail("Không tạo được thư mục kết quả"))?;
    let partial = dir.join(format!("{id}.json.partial"));
    fs::write(&partial, bytes).and_then(|()| fs::rename(&partial, dir.join(format!("{id}.json"))))
        .map_err(|_| crate::fail("Không ghi được câu trả lời"))
}

/// Accepted requests in id order (ids start with their time), at most `MAX_REQUESTS` a call.
pub(crate) fn take_from(inbox: &Path) -> Vec<Taken> {
    let Ok(entries) = fs::read_dir(inbox) else { return Vec::new() };
    let mut names: Vec<String> = entries
        .filter_map(Result::ok)
        .take(MAX_SCANNED * 5)
        .filter(|entry| entry.file_type().is_ok_and(|kind| kind.is_file()))
        .filter_map(|entry| entry.file_name().into_string().ok())
        .filter(|name| name.ends_with(".json"))
        .collect();
    names.sort();
    names.truncate(MAX_SCANNED);
    let mut taken = Vec::new();
    for name in names {
        if taken.len() >= MAX_REQUESTS {
            break;
        }
        let path = inbox.join(&name);
        match read_request(&path, &name) {
            Ok(request) => {
                if inbox.join("accepted").join(&name).exists() {
                    reject(inbox, &name, "a request with this id was already queued");
                } else if move_to(inbox, "accepted", &name).is_ok() {
                    taken.push(request);
                }
            }
            Err(reason) => reject(inbox, &name, &reason),
        }
    }
    taken
}

fn move_to(inbox: &Path, folder: &str, name: &str) -> std::io::Result<PathBuf> {
    let dir = inbox.join(folder);
    fs::create_dir_all(&dir)?;
    let target = dir.join(name);
    fs::rename(inbox.join(name), &target)?;
    Ok(target)
}

fn reject(inbox: &Path, name: &str, reason: &str) {
    if let Ok(target) = move_to(inbox, "rejected", name) {
        let mut note = target.into_os_string();
        note.push(".reason.txt");
        let _ = fs::write(note, reason.chars().take(400).collect::<String>());
    }
}

fn valid_id(id: &str) -> bool {
    let Some(rest) = id.strip_prefix("mcp-") else { return false };
    (8..=64).contains(&rest.len()) && rest.bytes().all(|byte| byte.is_ascii_digit() || byte.is_ascii_lowercase() || byte == b'-') && crate::validate_id(id).is_ok()
}

fn read_request(path: &Path, name: &str) -> Result<Taken, String> {
    let size = fs::symlink_metadata(path).map_err(|_| "unreadable".to_string())?.len();
    if size > MAX_EDIT_BYTES {
        return Err("request is larger than 1 MiB".into());
    }
    let bytes = fs::read(path).map_err(|_| "unreadable".to_string())?;
    let value: Value = serde_json::from_slice(&bytes).map_err(|_| "not JSON".to_string())?;
    let id = name.trim_end_matches(".json");
    match value.get("kind").and_then(Value::as_str) {
        Some("edit") => parse_edit(&value, id).map(Taken::Edit),
        Some("product_match") if size <= MAX_BYTES => parse_match(&value, id).map(Taken::ProductMatch),
        Some("product_render") if size <= MAX_BYTES => parse_render(&value, id).map(Taken::ProductRender),
        Some("voice_credits") if size <= MAX_BYTES => parse_credits(&value, id).map(Taken::VoiceCredits),
        Some("compilation") if size <= MAX_BYTES => parse_tool(&value, id, "compilation", &COMPILATION_KEYS).map(Taken::Compilation),
        Some("package") if size <= MAX_BYTES => parse_tool(&value, id, "package", &PACKAGE_KEYS).map(Taken::Package),
        Some("docu_narrate") if size <= MAX_BYTES => parse_tool(&value, id, "docu_narrate", &NARRATE_KEYS).map(Taken::DocuNarrate),
        Some("docu_cta") if size <= MAX_BYTES => parse_tool(&value, id, "docu_cta", &CTA_KEYS).map(Taken::DocuCta),
        Some("affiliate_open") if size <= MAX_BYTES => parse_affiliate(&value, id, "affiliate_open", unix_now()).map(Taken::AffiliateOpen),
        Some("affiliate_scan") if size <= MAX_BYTES => parse_affiliate(&value, id, "affiliate_scan", unix_now()).map(Taken::AffiliateScan),
        Some("affiliate_state") if size <= MAX_BYTES => parse_affiliate(&value, id, "affiliate_state", unix_now()).map(Taken::AffiliateState),
        _ if size > MAX_BYTES => Err("request is larger than 64 KiB".into()),
        _ => parse_request(&value, id).map(Taken::Dubbing),
    }
}

fn unix_now() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map(|time| time.as_secs()).unwrap_or(0)
}

/// An agent's Nguồn sản phẩm request (#1303) at `now` (Unix seconds): schema 1, an id matching the file, `expires_at_s`
/// still ahead (by at most [`AFFILIATE_TTL_S`]), and for `affiliate_open` a `url` that `affiliate::agent_page` keeps
/// (the page opened is the one it gives). No other field.
pub(crate) fn parse_affiliate(value: &Value, file_id: &str, kind: &str, now: u64) -> Result<AffiliateRequest, String> {
    let object = value.as_object().ok_or("request must be an object")?;
    if object.get("schema_version") != Some(&Value::from(1)) {
        return Err(format!("unsupported request (schema_version 1, kind {kind})"));
    }
    let opens = kind == "affiliate_open";
    if let Some(key) = object.keys().find(|key| !["schema_version", "kind", "id", "created_at", "expires_at_s"].contains(&key.as_str())
        && !(opens && key.as_str() == "url")) {
        return Err(format!("unknown field {}", key.chars().take(40).collect::<String>()));
    }
    let id = object.get("id").and_then(Value::as_str).unwrap_or_default();
    if !valid_id(id) || id != file_id {
        return Err("id must be mcp-… and match the file name".into());
    }
    let expires = object.get("expires_at_s").and_then(Value::as_u64).ok_or("expires_at_s must be a Unix time in seconds")?;
    if expires <= now {
        return Err("expired: DubFlow was not open while the agent waited; ask again".into());
    }
    if expires > now + AFFILIATE_TTL_S {
        return Err(format!("expires_at_s must be at most {AFFILIATE_TTL_S} s ahead"));
    }
    let url = if opens {
        let given = object.get("url").and_then(Value::as_str).ok_or("url must be the page to open")?;
        Some(crate::affiliate::agent_page(given).ok_or(
            "url must be an https page of Shopee, Shopee Affiliate, TikTok Shop or TikTok Creator Center (never a short affiliate link)")?)
    } else {
        None
    };
    Ok(AffiliateRequest { id: id.to_string(), url })
}

/// A plain file name for Xuất video: no folder, no character Windows refuses in a name.
fn valid_file_name(name: &str) -> bool {
    let trimmed = name.trim();
    !trimmed.is_empty() && trimmed.chars().count() <= 120 && trimmed != "." && trimmed != ".."
        && !trimmed.chars().any(|ch| ch.is_control() || "\\/:*?\"<>|".contains(ch))
}

pub(crate) fn parse_edit(value: &Value, file_id: &str) -> Result<EditRequest, String> {
    let object = value.as_object().ok_or("request must be an object")?;
    if object.get("schema_version") != Some(&Value::from(1)) {
        return Err("unsupported request (schema_version 1, kind edit)".into());
    }
    let id = object.get("id").and_then(Value::as_str).unwrap_or_default();
    if !valid_id(id) || id != file_id {
        return Err("id must be mcp-… and match the file name".into());
    }
    let output = object.get("output_path").and_then(Value::as_str).unwrap_or_default();
    if output.len() > 4096 || Path::new(output).file_name().is_none_or(|name| name != "final_vi.mp4") || crate::review_dir(output).is_err() {
        return Err("output_path must be a finished dubbed video (final_vi.mp4 in DubFlow Output)".into());
    }
    let project = object.get("project").filter(|project| project.is_object()).ok_or("project must be the editor draft object")?;
    let export = match object.get("export") {
        None | Some(Value::Null) => None,
        Some(Value::Object(options)) => {
            if let Some(key) = options.keys().find(|key| !["file_name", "quality"].contains(&key.as_str())) {
                return Err(format!("unknown export option {}", key.chars().take(40).collect::<String>()));
            }
            let file_name = match options.get("file_name") {
                None | Some(Value::Null) => None,
                Some(Value::String(name)) if valid_file_name(name) => Some(name.trim().to_string()),
                Some(_) => return Err("export.file_name must be a plain file name".into()),
            };
            let quality = optional_choice(options, "quality", &QUALITIES).map_err(|_| "export.quality must be source, 1080p or 720p".to_string())?;
            Some(EditExport { file_name, quality })
        }
        Some(_) => return Err("export must be an object or null".into()),
    };
    Ok(EditRequest { id: id.to_string(), output_path: output.to_string(), project: project.clone(), export })
}

/// A match check request: a SKU project folder DubFlow keeps, and at most 200 of its footage ids.
pub(crate) fn parse_match(value: &Value, file_id: &str) -> Result<MatchRequest, String> {
    let object = value.as_object().ok_or("request must be an object")?;
    if object.get("schema_version") != Some(&Value::from(1)) {
        return Err("unsupported request (schema_version 1, kind product_match)".into());
    }
    if let Some(key) = object.keys().find(|key| !["schema_version", "kind", "id", "created_at", "project_dir", "footage_ids"].contains(&key.as_str())) {
        return Err(format!("unknown field {}", key.chars().take(40).collect::<String>()));
    }
    let id = object.get("id").and_then(Value::as_str).unwrap_or_default();
    if !valid_id(id) || id != file_id {
        return Err("id must be mcp-… and match the file name".into());
    }
    let dir = object.get("project_dir").and_then(Value::as_str).unwrap_or_default();
    if dir.len() > 4096 || crate::product_project::project_dir(dir).is_err() {
        return Err("project_dir must be a SKU project folder (…\\DubFlow Output\\Ban hang - …)".into());
    }
    let footage_ids = match object.get("footage_ids") {
        None | Some(Value::Null) => None,
        Some(Value::Array(items)) if (1..=200).contains(&items.len()) => Some(items.iter().map(|item| match item.as_str() {
            Some(text) if text.len() == 10 && text.starts_with("f-") && text[2..].bytes().all(|byte| byte.is_ascii_hexdigit()) => Ok(text.to_string()),
            _ => Err("footage_ids must be f-… ids".to_string()),
        }).collect::<Result<Vec<_>, _>>()?),
        Some(_) => return Err("footage_ids must be 1-200 f-… ids or null".into()),
    };
    Ok(MatchRequest { id: id.to_string(), project_dir: dir.to_string(), footage_ids })
}

/// A credits question: an optional profile id and a character count.
pub(crate) fn parse_credits(value: &Value, file_id: &str) -> Result<CreditsRequest, String> {
    let object = value.as_object().ok_or("request must be an object")?;
    if object.get("schema_version") != Some(&Value::from(1)) {
        return Err("unsupported request (schema_version 1, kind voice_credits)".into());
    }
    if let Some(key) = object.keys().find(|key| !["schema_version", "kind", "id", "created_at", "profile", "characters"].contains(&key.as_str())) {
        return Err(format!("unknown field {}", key.chars().take(40).collect::<String>()));
    }
    let id = object.get("id").and_then(Value::as_str).unwrap_or_default();
    if !valid_id(id) || id != file_id {
        return Err("id must be mcp-… and match the file name".into());
    }
    let profile = match object.get("profile") {
        None | Some(Value::Null) => None,
        Some(Value::String(id)) if crate::profiles::valid_profile_id(id) => Some(id.clone()),
        Some(_) => return Err("profile must be a profile id (p-…)".into()),
    };
    let characters = match object.get("characters") {
        None | Some(Value::Null) => 0,
        Some(value) => value.as_u64().filter(|count| *count <= MAX_CREDIT_CHARACTERS)
            .ok_or_else(|| format!("characters must be a whole number from 0 to {MAX_CREDIT_CHARACTERS}"))?,
    };
    Ok(CreditsRequest { id: id.to_string(), profile, characters })
}

/// A run's own cloud voice (Issue #1147): the service ("profile", "vibi", "elevenlabs") and the saved key that starts it.
fn run_voice(object: &Map<String, Value>) -> Result<(Option<String>, Option<u64>), String> {
    let service = match object.get("voice_service") {
        None | Some(Value::Null) => None,
        Some(Value::String(service)) if RUN_VOICE_SERVICES.contains(&service.as_str()) => Some(service.clone()),
        Some(_) => return Err(format!("voice_service must be one of {}", RUN_VOICE_SERVICES.join(", "))),
    };
    let key = match object.get("voice_key") {
        None | Some(Value::Null) => None,
        Some(value) => Some(value.as_u64().filter(|key| (1..=crate::ai_keys::MAX_VOICE_KEYS as u64).contains(key))
            .ok_or_else(|| format!("voice_key must be a key number from 1 to {}", crate::ai_keys::MAX_VOICE_KEYS))?),
    };
    if key.is_some() && service.is_none() {
        return Err("voice_key needs voice_service".into());
    }
    Ok((service, key))
}

/// The envelope every agent run shares: schema 1, the kind, an id matching the file, a request object of `keys`, and the
/// run's own cloud voice.
fn parse_envelope<'a>(value: &'a Value, file_id: &str, kind: &str, keys: &[&str])
                      -> Result<(&'a str, &'a Map<String, Value>, Option<String>, Option<u64>), String> {
    let object = value.as_object().ok_or("request must be an object")?;
    if object.get("schema_version") != Some(&Value::from(1)) {
        return Err(format!("unsupported request (schema_version 1, kind {kind})"));
    }
    // A documentary narration names the project's own profile (#1281).
    let profiled = kind == "docu_narrate";
    if let Some(key) = object.keys()
        .find(|key| !["schema_version", "kind", "id", "created_at", "request", "voice_service", "voice_key"].contains(&key.as_str())
            && !(profiled && key.as_str() == "profile")) {
        return Err(format!("unknown field {}", key.chars().take(40).collect::<String>()));
    }
    let id = object.get("id").and_then(Value::as_str).unwrap_or_default();
    if !valid_id(id) || id != file_id {
        return Err("id must be mcp-… and match the file name".into());
    }
    let request = object.get("request").and_then(Value::as_object).ok_or(format!("request must be the {kind} request object"))?;
    if let Some(key) = request.keys().find(|key| !keys.contains(&key.as_str())) {
        return Err(format!("unknown request field {}", key.chars().take(40).collect::<String>()));
    }
    let (service, key) = run_voice(object)?;
    Ok((id, request, service, key))
}

/// A product render request: an object of [`RENDER_KEYS`] with Tối ưu hậu kỳ on or the cloud voice (anything else is
/// the MCP server's own render and never comes here).
pub(crate) fn parse_render(value: &Value, file_id: &str) -> Result<RenderRequest, String> {
    let (id, request, voice_service, voice_key) = parse_envelope(value, file_id, "product_render", &RENDER_KEYS)?;
    let mastered = request.get("mastering").and_then(Value::as_str).is_some_and(|level| ["light", "balanced", "dynamic"].contains(&level));
    if !mastered && voice_service.is_none() {
        return Err("request.mastering must be light, balanced or dynamic (or the run names its voice_service)".into());
    }
    if !mastered && request.get("mastering").is_some_and(|level| !level.is_null() && level != "off") {
        return Err("request.mastering must be off, light, balanced or dynamic".into());
    }
    Ok(RenderRequest { id: id.to_string(), request: Value::Object(request.clone()), voice_service, voice_key })
}

/// An agent's Tổng hợp, Gói đăng bài or documentary narration with the cloud voice (Issue #1147): only a run that reads
/// with it comes here (anything else is the MCP server's own run).
pub(crate) fn parse_tool(value: &Value, file_id: &str, kind: &str, keys: &[&str]) -> Result<ToolRequest, String> {
    let (id, request, voice_service, voice_key) = parse_envelope(value, file_id, kind, keys)?;
    let voice_service = voice_service.ok_or("voice_service must be profile, vibi or elevenlabs")?;
    let profile = match value.get("profile") {
        None | Some(Value::Null) => None,
        Some(Value::String(id)) if crate::profiles::valid_profile_id(id) => Some(id.clone()),
        Some(_) => return Err("profile must be a profile id (p-…)".into()),
    };
    Ok(ToolRequest { id: id.to_string(), request: Value::Object(request.clone()), voice_service, voice_key, profile })
}

fn optional_bool(options: &Map<String, Value>, key: &str) -> Result<Option<bool>, String> {
    match options.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(value)) => Ok(Some(*value)),
        Some(_) => Err(format!("options.{key} must be true, false or null")),
    }
}

fn optional_choice(options: &Map<String, Value>, key: &str, allowed: &[&str]) -> Result<Option<String>, String> {
    match options.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(value)) if allowed.contains(&value.as_str()) => Ok(Some(value.clone())),
        Some(_) => Err(format!("options.{key} must be one of {}", allowed.join(", "))),
    }
}

pub(crate) fn parse_request(value: &Value, file_id: &str) -> Result<InboxRequest, String> {
    let object = value.as_object().ok_or("request must be an object")?;
    if object.get("schema_version") != Some(&Value::from(1)) || object.get("kind").and_then(Value::as_str) != Some("dubbing") {
        return Err("unsupported request (schema_version 1, kind dubbing)".into());
    }
    let id = object.get("id").and_then(Value::as_str).unwrap_or_default();
    if !valid_id(id) || id != file_id {
        return Err("id must be mcp-… and match the file name".into());
    }
    let source = object.get("source_path").and_then(Value::as_str).unwrap_or_default();
    let path = Path::new(source);
    let video = path
        .extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| crate::VIDEO_EXTENSIONS.contains(&ext.to_ascii_lowercase().as_str()));
    if source.len() > 4096 || source.chars().any(char::is_control) || !path.is_absolute() || !video {
        return Err("source_path must be the absolute path of a video file".into());
    }
    if !path.canonicalize().is_ok_and(|resolved| resolved.is_file()) {
        return Err("source video is missing".into());
    }
    let title = match object.get("title") {
        None | Some(Value::Null) => String::new(),
        Some(Value::String(text)) => text.chars().map(|ch| if ch.is_control() { ' ' } else { ch }).take(200).collect::<String>().trim().to_string(),
        Some(_) => return Err("title must be text".into()),
    };
    let profile = match object.get("profile") {
        None | Some(Value::Null) => None,
        Some(Value::String(id)) if crate::profiles::valid_profile_id(id) => Some(id.clone()),
        Some(_) => return Err("profile must be a profile id (p-…)".into()),
    };
    let empty = Map::new();
    let options = match object.get("options") {
        None | Some(Value::Null) => &empty,
        Some(Value::Object(options)) => options,
        Some(_) => return Err("options must be an object".into()),
    };
    if let Some(key) = options.keys().find(|key| !OPTION_KEYS.contains(&key.as_str())) {
        return Err(format!("unknown option {}", key.chars().take(40).collect::<String>()));
    }
    let voice_id = match options.get("voice_id") {
        None | Some(Value::Null) => None,
        Some(Value::String(voice)) if (1..=96).contains(&voice.len()) && voice.bytes().all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-') => Some(voice.clone()),
        Some(_) => return Err("options.voice_id is invalid".into()),
    };
    let voice_key = match options.get("voice_key") {
        None | Some(Value::Null) => None,
        Some(value) => Some(value.as_u64().filter(|key| (1..=crate::ai_keys::MAX_VOICE_KEYS as u64).contains(key))
            .ok_or_else(|| format!("options.voice_key must be a key number from 1 to {}", crate::ai_keys::MAX_VOICE_KEYS))?),
    };
    Ok(InboxRequest {
        id: id.to_string(),
        source_path: source.to_string(),
        title,
        options: InboxOptions {
            dub: optional_bool(options, "dub")?,
            voice_id,
            source_language: optional_choice(options, "source_language", &["auto", "zh", "en"])?,
            burn_in: optional_bool(options, "burn_in")?,
            blur_auto: optional_bool(options, "blur_auto")?,
            separate_background: optional_bool(options, "separate_background")?,
            multi_voice: optional_bool(options, "multi_voice")?,
            translation_engine: optional_choice(options, "translation_engine", &["argos", "hachimi"])?,
            voice_service: optional_choice(options, "voice_service", &VOICE_SERVICES)?,
            voice_key,
        },
        profile,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn temp(name: &str) -> PathBuf {
        let base = std::env::temp_dir().join(format!("dubflow-inbox-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        fs::create_dir_all(base.join("inbox")).unwrap();
        base
    }

    fn request(id: &str, source: &Path) -> Value {
        json!({"schema_version": 1, "kind": "dubbing", "id": id, "created_at": "2026-11-28T10:00:00Z",
               "source_path": source.to_string_lossy(), "title": "Đập\nTam Hiệp",
               "options": {"dub": true, "voice_id": "vi-a", "source_language": "zh", "burn_in": null, "blur_auto": true,
                           "separate_background": null, "multi_voice": null, "translation_engine": "argos"}})
    }

    #[test]
    fn each_look_says_when_the_app_last_looked() {
        let base = temp("seen");
        let control = base.join("control");
        let last = AtomicU64::new(0);
        assert!(mark_seen(&control, 1000.0, &last, 4242, "1.2.36"));
        let read = || serde_json::from_str::<Value>(&fs::read_to_string(control.join("app.json")).unwrap()).unwrap();
        assert_eq!(read(), json!({"schema_version": 1, "pid": 4242, "version": "1.2.36", "seen_at": 1000.0}));
        // Not again within SEEN_EVERY s; then again.
        assert!(!mark_seen(&control, 1004.0, &last, 4242, "1.2.36"));
        assert_eq!(read()["seen_at"], json!(1000.0));
        assert!(mark_seen(&control, 1010.5, &last, 4242, "1.2.36"));
        assert_eq!(read()["seen_at"], json!(1010.5));
        // A clock set back writes at once.
        assert!(mark_seen(&control, 900.0, &last, 4242, "1.2.36"));
        assert!(!control.join("app.json.partial").exists());
        // app.json sits beside the inbox, never in it: it is not read as a request.
        assert!(take_from(&control.join("inbox")).is_empty());
        assert!(!control.join("inbox").join("rejected").exists());
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn accepted_requests_come_back_in_order_and_move_aside() {
        let base = temp("accept");
        let video = base.join("clip.mp4");
        fs::write(&video, b"x").unwrap();
        let inbox = base.join("inbox");
        for id in ["mcp-20261128-100001-bbbbbbbb", "mcp-20261128-100000-aaaaaaaa"] {
            let mut value = request(id, &video);
            if id.ends_with('b') {
                value["profile"] = json!("p-0a1b2c3d");
            }
            fs::write(inbox.join(format!("{id}.json")), value.to_string()).unwrap();
        }
        fs::write(inbox.join("mcp-20261128-100002-cccccccc.json.partial"), b"{").unwrap();
        let taken = take_from(&inbox);
        assert_eq!(taken.iter().map(Taken::id).collect::<Vec<_>>(), ["mcp-20261128-100000-aaaaaaaa", "mcp-20261128-100001-bbbbbbbb"]);
        let Taken::Dubbing(first) = &taken[0] else { panic!("a dubbing request") };
        assert_eq!(serde_json::to_value(&taken[0]).unwrap()["kind"], "dubbing", "the frontend tells the kinds apart");
        assert_eq!(first.title, "Đập Tam Hiệp");
        assert_eq!(first.options, InboxOptions { dub: Some(true), voice_id: Some("vi-a".into()), source_language: Some("zh".into()), blur_auto: Some(true), translation_engine: Some("argos".into()), ..InboxOptions::default() });
        assert_eq!(first.profile, None, "no profile: the active one");
        let Taken::Dubbing(second) = &taken[1] else { panic!("a dubbing request") };
        assert_eq!(second.profile.as_deref(), Some("p-0a1b2c3d"));
        assert!(inbox.join("accepted").join("mcp-20261128-100000-aaaaaaaa.json").is_file());
        assert!(inbox.join("mcp-20261128-100002-cccccccc.json.partial").is_file(), "a file still being written is left alone");
        assert!(take_from(&inbox).is_empty(), "each request is taken once");
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn a_job_may_name_its_voice_service_and_key() {
        let base = temp("voice");
        let video = base.join("clip.mp4");
        fs::write(&video, b"x").unwrap();
        let mut value = request("mcp-20261205-100000-aaaaaaaa", &video);
        value["options"]["voice_service"] = json!("elevenlabs");
        value["options"]["voice_key"] = json!(2);
        let parsed = parse_request(&value, "mcp-20261205-100000-aaaaaaaa").unwrap();
        assert_eq!((parsed.options.voice_service.as_deref(), parsed.options.voice_key), (Some("elevenlabs"), Some(2)));
        for (option, bad) in [("voice_service", json!("openai")), ("voice_key", json!(0)), ("voice_key", json!(11)), ("voice_key", json!("2"))] {
            let mut value = request("mcp-20261205-100000-aaaaaaaa", &video);
            value["options"][option] = bad.clone();
            assert!(parse_request(&value, "mcp-20261205-100000-aaaaaaaa").is_err(), "{option} {bad}");
        }
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn a_credits_question_holds_a_profile_and_a_character_count() {
        let base = temp("credits");
        let inbox = base.join("inbox");
        let id = "mcp-20261205-100000-cccccccc";
        fs::write(inbox.join(format!("{id}.json")), json!({"schema_version": 1, "kind": "voice_credits", "id": id,
            "created_at": "2026-12-05T10:00:00Z", "profile": "p-0a1b2c3d", "characters": 4200}).to_string()).unwrap();
        let taken = take_from(&inbox);
        assert_eq!(serde_json::to_value(&taken[0]).unwrap()["kind"], "voice_credits");
        let Taken::VoiceCredits(question) = &taken[0] else { panic!("a credits question") };
        assert_eq!((question.profile.as_deref(), question.characters), (Some("p-0a1b2c3d"), 4200));
        write_report(&inbox, id, &json!({"state": "ANSWERED", "credits": {"services": {}}})).unwrap();
        for bad in [json!({"characters": -1}), json!({"characters": 10_000_001u64}), json!({"profile": "x"}), json!({"key": "sk_x"})] {
            let mut value = json!({"schema_version": 1, "kind": "voice_credits", "id": id});
            for (name, item) in bad.as_object().unwrap() {
                value[name] = item.clone();
            }
            assert!(parse_credits(&value, id).is_err(), "{bad}");
        }
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn refused_requests_move_to_rejected_with_a_reason() {
        let base = temp("reject");
        let video = base.join("clip.mp4");
        fs::write(&video, b"x").unwrap();
        let inbox = base.join("inbox");
        let cases: Vec<(&str, Value, &str)> = vec![
            ("mcp-20261128-100000-00000001", { let mut v = request("mcp-20261128-100000-00000001", &video); v["source_path"] = json!(base.join("gone.mp4").to_string_lossy()); v }, "missing"),
            ("mcp-20261128-100000-00000002", { let mut v = request("mcp-20261128-100000-00000002", &video); v["options"]["run"] = json!("calc.exe"); v }, "unknown option"),
            ("mcp-20261128-100000-00000003", request("mcp-20261128-100000-99999999", &video), "file name"),
            ("mcp-20261128-100000-00000004", { let mut v = request("mcp-20261128-100000-00000004", &video); v["options"]["dub"] = json!("yes"); v }, "options.dub"),
            ("mcp-20261128-100000-00000005", { let mut v = request("mcp-20261128-100000-00000005", &video); v["source_path"] = json!("clip.mp4"); v }, "absolute"),
            ("mcp-20261128-100000-00000006", { let mut v = request("mcp-20261128-100000-00000006", &video); v["schema_version"] = json!(2); v }, "unsupported"),
            ("mcp-20261128-100000-00000009", { let mut v = request("mcp-20261128-100000-00000009", &video); v["profile"] = json!("../index"); v }, "profile"),
        ];
        for (id, value, _) in &cases {
            fs::write(inbox.join(format!("{id}.json")), value.to_string()).unwrap();
        }
        fs::write(inbox.join("job-123.json"), request("job-123", &video).to_string()).unwrap();
        let mut padded = request("mcp-20261128-100000-00000007", &video);
        padded["title"] = json!("x".repeat(70 * 1024));
        fs::write(inbox.join("mcp-20261128-100000-00000007.json"), padded.to_string()).unwrap();
        fs::write(inbox.join("mcp-20261128-100000-00000008.json"), vec![b' '; 1100 * 1024]).unwrap();
        assert!(take_from(&inbox).is_empty());
        for (id, _, words) in &cases {
            let reason = fs::read_to_string(inbox.join("rejected").join(format!("{id}.json.reason.txt"))).unwrap();
            assert!(reason.contains(words), "{id}: {reason}");
        }
        assert!(inbox.join("rejected").join("job-123.json").is_file());
        assert!(fs::read_to_string(inbox.join("rejected").join("mcp-20261128-100000-00000007.json.reason.txt")).unwrap().contains("64 KiB"));
        assert!(fs::read_to_string(inbox.join("rejected").join("mcp-20261128-100000-00000008.json.reason.txt")).unwrap().contains("1 MiB"));
        let _ = fs::remove_dir_all(base);
    }

    /// A finished dubbed video as review_dir accepts it: final_vi.mp4 in DubFlow Output, with its translation.
    fn finished(base: &Path) -> PathBuf {
        let dir = base.join("DubFlow Output").join("clip - vi").join("run-0123456789ab");
        fs::create_dir_all(dir.join(".dubflow-work")).unwrap();
        fs::write(dir.join(".dubflow-work").join("translation.json"), b"{\"cues\": []}").unwrap();
        fs::write(dir.join("final_vi.mp4"), b"x").unwrap();
        dir.join("final_vi.mp4")
    }

    fn edit(id: &str, output: &Path) -> Value {
        json!({"schema_version": 1, "kind": "edit", "id": id, "created_at": "2026-11-28T10:00:00Z", "output_path": output.to_string_lossy(),
               "project": {"schema_version": 4, "segments": [{"id": "s1", "mediaId": "main", "start": 0, "end": 5}]},
               "export": {"file_name": "Đập (agent)", "quality": "1080p"}})
    }

    #[test]
    fn edit_requests_carry_the_draft_and_their_answers_go_to_results() {
        let base = temp("edit");
        let output = finished(&base);
        let inbox = base.join("inbox");
        let id = "mcp-20261128-100000-eeeeeeee";
        let mut big = edit(id, &output);
        big["project"]["texts"] = json!(vec!["chữ"; 20_000]);
        assert!(big.to_string().len() > 64 * 1024);
        fs::write(inbox.join(format!("{id}.json")), big.to_string()).unwrap();
        let taken = take_from(&inbox);
        let [Taken::Edit(request)] = taken.as_slice() else { panic!("one edit request: {taken:?}") };
        assert_eq!(request.export, Some(EditExport { file_name: Some("Đập (agent)".into()), quality: Some("1080p".into()) }));
        assert_eq!(request.project["segments"][0]["id"], "s1");
        assert_eq!(serde_json::to_value(&taken[0]).unwrap()["kind"], "edit");

        write_report(&inbox, id, &json!({"state": "EXPORTING", "message": "Đang xuất", "path": "D:\\x.mp4"})).unwrap();
        let answer: Value = serde_json::from_slice(&fs::read(inbox.join("results").join(format!("{id}.json"))).unwrap()).unwrap();
        assert_eq!((answer["state"].as_str(), answer["id"].as_str(), answer["schema_version"].as_u64()), (Some("EXPORTING"), Some(id), Some(1)));
        write_report(&inbox, id, &json!({"state": "SAVED"})).unwrap();
        assert!(write_report(&inbox, id, &json!({"state": "COMPLETED"})).is_err(), "only the frontend's own states");
        assert!(write_report(&inbox, id, &json!({"state": "SAVED", "message": "x".repeat(20_000)})).is_err());
        assert!(write_report(&inbox, "mcp-20261128-100000-ffffffff", &json!({"state": "SAVED"})).is_err(), "only an accepted request");
        assert!(write_report(&inbox, "../../x", &json!({"state": "SAVED"})).is_err());
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn edit_requests_are_checked() {
        let base = temp("edit-refused");
        let output = finished(&base);
        let id = "mcp-20261128-100000-eeeeeeee";
        assert!(parse_edit(&edit(id, &output), id).is_ok());
        let bare = base.join("elsewhere").join("final_vi.mp4");
        fs::create_dir_all(bare.parent().unwrap()).unwrap();
        fs::write(&bare, b"x").unwrap();
        let cases: Vec<(Value, &str)> = vec![
            ({ let mut v = edit(id, &output); v["output_path"] = json!(bare.to_string_lossy()); v }, "finished dubbed video"),
            ({ let mut v = edit(id, &output); v["output_path"] = json!(output.with_file_name("captions_vi.srt").to_string_lossy()); v }, "finished dubbed video"),
            ({ let mut v = edit(id, &output); v["project"] = json!([1]); v }, "draft object"),
            ({ let mut v = edit(id, &output); v["export"]["file_name"] = json!("..\\..\\x"); v }, "plain file name"),
            ({ let mut v = edit(id, &output); v["export"]["quality"] = json!("4k"); v }, "export.quality"),
            ({ let mut v = edit(id, &output); v["export"]["folder"] = json!("C:\\"); v }, "unknown export option"),
            ({ let mut v = edit(id, &output); v["schema_version"] = json!(2); v }, "unsupported"),
        ];
        for (value, words) in cases {
            let error = parse_edit(&value, id).unwrap_err();
            assert!(error.contains(words), "{words}: {error}");
        }
        assert!(parse_edit(&edit(id, &output), "mcp-20261128-100000-00000000").unwrap_err().contains("file name"));
        let mut no_export = edit(id, &output);
        no_export["export"] = Value::Null;
        assert_eq!(parse_edit(&no_export, id).unwrap().export, None);
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn match_requests_name_a_project_and_its_footage() {
        let base = temp("match");
        let project = base.join("DubFlow Output").join("Ban hang - Nồi [NC5L]");
        fs::create_dir_all(&project).unwrap();
        let inbox = base.join("inbox");
        let request = |id: &str, dir: &Path, ids: Value| json!({"schema_version": 1, "kind": "product_match", "id": id,
            "created_at": "2026-12-04T10:00:00Z", "project_dir": dir.to_string_lossy(), "footage_ids": ids});
        let good = "mcp-20261204-100000-aaaaaaaa";
        fs::write(inbox.join(format!("{good}.json")), request(good, &project, json!(["f-0123abcd"])).to_string()).unwrap();
        let cases = [
            ("mcp-20261204-100000-00000001", request("mcp-20261204-100000-00000001", &base, Value::Null), "SKU project folder"),
            ("mcp-20261204-100000-00000002", request("mcp-20261204-100000-00000002", &project, json!(["../x"])), "f-"),
            ("mcp-20261204-100000-00000003", request("mcp-20261204-100000-00000003", &project, json!([])), "1-200"),
            ("mcp-20261204-100000-00000004", { let mut v = request("mcp-20261204-100000-00000004", &project, Value::Null); v["run"] = json!("x"); v }, "unknown field"),
        ];
        for (id, value, _) in &cases {
            fs::write(inbox.join(format!("{id}.json")), value.to_string()).unwrap();
        }
        let taken = take_from(&inbox);
        let [Taken::ProductMatch(found)] = taken.as_slice() else { panic!("one match request: {taken:?}") };
        assert_eq!((found.id.as_str(), found.footage_ids.clone()), (good, Some(vec!["f-0123abcd".to_string()])));
        assert_eq!(serde_json::to_value(&taken[0]).unwrap()["kind"], "product_match");
        for (id, _, words) in &cases {
            let reason = fs::read_to_string(inbox.join("rejected").join(format!("{id}.json.reason.txt"))).unwrap();
            assert!(reason.contains(words), "{id}: {reason}");
        }
        write_report(&inbox, good, &json!({"state": "STARTED", "message": "Đang kiểm định"})).unwrap();
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn render_requests_carry_only_the_page_request_keys() {
        let base = temp("render");
        let inbox = base.join("inbox");
        let request = |id: &str, body: Value| json!({"schema_version": 1, "kind": "product_render", "id": id,
            "created_at": "2026-12-05T10:00:00Z", "request": body});
        let good = "mcp-20261205-100000-aaaaaaaa";
        let body = json!({"name": "Nồi", "voiceId": "vi-a", "variants": ["Mua ngay."], "visuals": [], "template": "ban-tin",
            "mastering": "balanced", "cta": {"text": "Link mua ở bình luận", "position": "bottom"},
            "subtitles": {"style": "karaoke_pop", "highlightColor": "#00E5FF", "fontScale": 1.2}});
        fs::write(inbox.join(format!("{good}.json")), request(good, body.clone()).to_string()).unwrap();
        let cases = [
            ("mcp-20261205-100000-00000001", request("mcp-20261205-100000-00000001", { let mut v = body.clone(); v["matchConfirmed"] = json!(true); v }), "matchConfirmed"),
            ("mcp-20261205-100000-00000002", request("mcp-20261205-100000-00000002", { let mut v = body.clone(); v["visionAi"] = json!({"provider": "x"}); v }), "visionAi"),
            ("mcp-20261205-100000-00000003", request("mcp-20261205-100000-00000003", { let mut v = body.clone(); v["mastering"] = json!("off"); v }), "mastering"),
            ("mcp-20261205-100000-00000004", request("mcp-20261205-100000-00000004", json!("x")), "render request object"),
        ];
        for (id, value, _) in &cases {
            fs::write(inbox.join(format!("{id}.json")), value.to_string()).unwrap();
        }
        let taken = take_from(&inbox);
        let [Taken::ProductRender(found)] = taken.as_slice() else { panic!("one render request: {taken:?}") };
        assert_eq!((found.id.as_str(), &found.request, &found.voice_service), (good, &body, &None));
        assert_eq!(serde_json::to_value(&taken[0]).unwrap()["kind"], "product_render");
        for (id, _, words) in &cases {
            let reason = fs::read_to_string(inbox.join("rejected").join(format!("{id}.json.reason.txt"))).unwrap();
            assert!(reason.contains(words), "{id}: {reason}");
        }
        write_report(&inbox, good, &json!({"state": "STARTED", "message": "Đang tạo", "run": r"D:\x\run-0123456789ab"})).unwrap();
        let _ = fs::remove_dir_all(base);
    }

    /// Issue #1147: a render with the cloud voice comes through the app even without Tối ưu hậu kỳ, with its service and
    /// key; Tổng hợp, Gói đăng bài and documentary narration come only with a cloud voice and their page's keys.
    #[test]
    fn runs_with_the_cloud_voice_carry_their_service_key_and_page_keys_only() {
        let base = temp("tool-runs");
        let inbox = base.join("inbox");
        let envelope = |kind: &str, id: &str, body: Value, voice: Value| {
            let mut value = json!({"schema_version": 1, "kind": kind, "id": id, "created_at": "2026-12-05T10:00:00Z", "request": body});
            if let (Some(object), Some(voice)) = (value.as_object_mut(), voice.as_object()) {
                object.extend(voice.clone());
            }
            value
        };
        let render = json!({"name": "Nồi", "voiceId": "vi-a", "variants": ["Mua ngay."], "visuals": [], "template": "chi-chu"});
        let compilation = json!({"title": "Top 3", "layout": "cinema", "voiceId": "vi-a", "speed": 1.0, "music": null, "musicVolume": 0.15,
            "intro": "Xin chào.", "outro": "", "items": [], "outputRoot": null});
        let package = json!({"outputPath": r"D:\x\final_vi.mp4", "intro": "Mở đầu.", "outro": "", "voiceId": "vi-a", "speed": 1.0,
            "music": null, "musicVolume": 0.15, "background": "keep"});
        let narrate = json!({"dir": r"D:\docu\Phim", "voice": "am_michael", "speed": 1.0});
        let cta = json!({"dir": r"D:\docu\Phim"});
        let good = [
            ("product_render", "mcp-20261205-100000-10000001", render.clone(), json!({"voice_service": "profile"})),
            ("compilation", "mcp-20261205-100000-10000002", compilation.clone(), json!({"voice_service": "vibi", "voice_key": 2})),
            ("package", "mcp-20261205-100000-10000003", package.clone(), json!({"voice_service": "elevenlabs"})),
            ("docu_narrate", "mcp-20261205-100000-10000004", narrate.clone(), json!({"voice_service": "profile", "voice_key": 1, "profile": "p-1234abcd"})),
            ("docu_cta", "mcp-20261205-100000-10000005", cta.clone(), json!({"voice_service": "profile"})),
        ];
        let bad = [
            ("compilation", "mcp-20261205-100000-20000001", compilation.clone(), json!({}), "voice_service"),
            ("package", "mcp-20261205-100000-20000002", package.clone(), json!({"voice_service": "built_in"}), "voice_service"),
            ("docu_narrate", "mcp-20261205-100000-20000003", narrate.clone(), json!({"voice_service": "vibi", "voice_key": 11}), "voice_key"),
            ("compilation", "mcp-20261205-100000-20000004", { let mut v = compilation.clone(); v["cpuOnly"] = json!(true); v },
             json!({"voice_service": "vibi"}), "cpuOnly"),
            ("package", "mcp-20261205-100000-20000005", { let mut v = package.clone(); v["vibi"] = json!({}); v },
             json!({"voice_service": "vibi"}), "vibi"),
            ("product_render", "mcp-20261205-100000-20000006", render.clone(), json!({"voice_key": 1}), "voice_key"),
            ("product_render", "mcp-20261205-100000-20000007", { let mut v = render.clone(); v["mastering"] = json!("loud"); v },
             json!({"voice_service": "profile"}), "mastering"),
            ("docu_narrate", "mcp-20261205-100000-20000008", narrate.clone(), json!({"voice_service": "vibi", "profile": "Warren"}), "profile"),
            ("compilation", "mcp-20261205-100000-20000010", compilation.clone(), json!({"voice_service": "vibi", "profile": "p-1234abcd"}), "profile"),
            ("docu_cta", "mcp-20261205-100000-20000009", narrate.clone(), json!({"voice_service": "profile"}), "unknown request field"),
        ];
        for (kind, id, body, voice) in &good {
            fs::write(inbox.join(format!("{id}.json")), envelope(kind, id, body.clone(), voice.clone()).to_string()).unwrap();
        }
        for (kind, id, body, voice, _) in &bad {
            fs::write(inbox.join(format!("{id}.json")), envelope(kind, id, body.clone(), voice.clone()).to_string()).unwrap();
        }
        let taken = take_from(&inbox);
        assert_eq!(taken.len(), good.len(), "{taken:?}");
        let kinds: Vec<Value> = taken.iter().map(|item| serde_json::to_value(item).unwrap()["kind"].clone()).collect();
        assert_eq!(kinds, vec![json!("product_render"), json!("compilation"), json!("package"), json!("docu_narrate"), json!("docu_cta")]);
        let Taken::ProductRender(found) = &taken[0] else { panic!("render") };
        assert_eq!((found.voice_service.as_deref(), found.voice_key, &found.request), (Some("profile"), None, &render));
        let Taken::Compilation(found) = &taken[1] else { panic!("compilation") };
        assert_eq!((found.voice_service.as_str(), found.voice_key, &found.request), ("vibi", Some(2), &compilation));
        let Taken::Package(found) = &taken[2] else { panic!("package") };
        assert_eq!((found.voice_service.as_str(), found.voice_key, &found.request), ("elevenlabs", None, &package));
        let Taken::DocuNarrate(found) = &taken[3] else { panic!("narrate") };
        assert_eq!((found.voice_service.as_str(), found.voice_key, &found.request), ("profile", Some(1), &narrate));
        assert_eq!(found.profile.as_deref(), Some("p-1234abcd"), "#1281: the project's own profile reads it");
        assert_eq!(serde_json::to_value(&taken[3]).unwrap()["profile"], json!("p-1234abcd"));
        let Taken::DocuCta(found) = &taken[4] else { panic!("cta") };
        assert_eq!((found.voice_service.as_str(), &found.request, found.profile.as_deref()), ("profile", &cta, None));
        assert!(serde_json::to_value(&taken[4]).unwrap().get("profile").is_none());
        for (_, id, _, _, words) in &bad {
            let reason = fs::read_to_string(inbox.join("rejected").join(format!("{id}.json.reason.txt"))).unwrap();
            assert!(reason.contains(words), "{id}: {reason}");
        }
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn affiliate_requests_open_only_allowlisted_pages_and_expire() {
        // #1303: open / scan / state for Nguồn sản phẩm, each with a deadline the app checks
        let now = 1_765_000_000u64;
        let request = |kind: &str, id: &str, extra: Value| {
            let mut value = json!({"schema_version": 1, "kind": kind, "id": id, "created_at": "2026-12-13T10:00:00Z", "expires_at_s": now + 600});
            for (key, item) in extra.as_object().unwrap() {
                value[key] = item.clone();
            }
            value
        };
        let id = "mcp-20261213-100000-0000aaaa";
        let open = parse_affiliate(&request("affiliate_open", id, json!({"url": "https://shopee.vn/search?keyword=n%E1%BB%93i"})), id, "affiliate_open", now).unwrap();
        assert_eq!(open, AffiliateRequest { id: id.into(), url: Some("https://shopee.vn/search?keyword=n%E1%BB%93i".into()) });
        let product = parse_affiliate(&request("affiliate_open", id, json!({"url": "https://shopee.vn/Noi-chien-i.123.456?sp_atk=x&xptdk=y"})), id, "affiliate_open", now).unwrap();
        assert_eq!(product.url.as_deref(), Some("https://shopee.vn/Noi-chien-i.123.456"), "a product page loses its tracking words, as the address box does");
        let scan = parse_affiliate(&request("affiliate_scan", id, json!({})), id, "affiliate_scan", now).unwrap();
        assert_eq!(scan, AffiliateRequest { id: id.into(), url: None });
        assert!(serde_json::to_value(Taken::AffiliateScan(scan)).unwrap().get("url").is_none());
        assert_eq!(serde_json::to_value(Taken::AffiliateOpen(open)).unwrap()["kind"], "affiliate_open");
        for (kind, extra, expires, words) in [
            ("affiliate_open", json!({"url": "https://www.1688.com/"}), now + 600, "url must be"),
            ("affiliate_open", json!({"url": "https://s.shopee.vn/AbC123"}), now + 600, "url must be"),
            ("affiliate_open", json!({"url": "http://shopee.vn/"}), now + 600, "url must be"),
            ("affiliate_open", json!({"url": "https://shopee.vn.evil.com/"}), now + 600, "url must be"),
            ("affiliate_open", json!({}), now + 600, "url must be"),
            ("affiliate_scan", json!({"url": "https://shopee.vn/"}), now + 600, "unknown field"),
            ("affiliate_scan", json!({"scroll": true}), now + 600, "unknown field"),
            ("affiliate_state", json!({}), now, "expired"),
            ("affiliate_state", json!({}), now + AFFILIATE_TTL_S + 1, "at most"),
        ] {
            let mut value = request(kind, id, extra);
            value["expires_at_s"] = json!(expires);
            let reason = parse_affiliate(&value, id, kind, now).unwrap_err();
            assert!(reason.contains(words), "{kind}: {reason}");
        }
        let mut no_deadline = request("affiliate_scan", id, json!({}));
        no_deadline.as_object_mut().unwrap().remove("expires_at_s");
        assert!(parse_affiliate(&no_deadline, id, "affiliate_scan", now).unwrap_err().contains("expires_at_s"));
        assert!(parse_affiliate(&request("affiliate_scan", id, json!({})), "mcp-20261213-100000-0000bbbb", "affiliate_scan", now).is_err(), "the id names the file");

        // through the inbox: taken in id order, a refused one moves to rejected with its reason
        let base = temp("affiliate");
        let inbox = base.join("inbox");
        fs::create_dir_all(&inbox).unwrap();
        let live = unix_now() + 600;
        let write = |id: &str, kind: &str, extra: Value| {
            let mut value = json!({"schema_version": 1, "kind": kind, "id": id, "expires_at_s": live});
            for (key, item) in extra.as_object().unwrap() {
                value[key] = item.clone();
            }
            fs::write(inbox.join(format!("{id}.json")), value.to_string()).unwrap();
        };
        write("mcp-20261213-100000-00000001", "affiliate_open", json!({"url": "https://affiliate.shopee.vn/offer/product_offer/22372027456"}));
        write("mcp-20261213-100000-00000002", "affiliate_scan", json!({}));
        write("mcp-20261213-100000-00000003", "affiliate_state", json!({}));
        write("mcp-20261213-100000-00000004", "affiliate_open", json!({"url": "https://www.taobao.com/"}));
        let taken = take_from(&inbox);
        let kinds: Vec<Value> = taken.iter().map(|item| serde_json::to_value(item).unwrap()["kind"].clone()).collect();
        assert_eq!(kinds, vec![json!("affiliate_open"), json!("affiliate_scan"), json!("affiliate_state")]);
        let reason = fs::read_to_string(inbox.join("rejected").join("mcp-20261213-100000-00000004.json.reason.txt")).unwrap();
        assert!(reason.contains("Shopee"), "{reason}");
        let _ = fs::remove_dir_all(base);
    }

    #[test]
    fn a_text_file_is_not_a_video_and_a_missing_inbox_is_empty() {
        let base = temp("kinds");
        let text = base.join("notes.txt");
        fs::write(&text, b"x").unwrap();
        let mut value = request("mcp-20261128-100000-aaaaaaaa", &text);
        assert!(parse_request(&value, "mcp-20261128-100000-aaaaaaaa").unwrap_err().contains("video"));
        value["source_path"] = json!(base.join("x.mp4").to_string_lossy());
        value["options"] = Value::Null;
        assert!(parse_request(&value, "mcp-20261128-100000-aaaaaaaa").unwrap_err().contains("missing"));
        assert!(!valid_id("mcp-short") && !valid_id("mcp-20261128-100000-AAAA") && valid_id("mcp-20261128-100000-aaaaaaaa"));
        assert!(take_from(&base.join("nowhere")).is_empty());
        let _ = fs::remove_dir_all(base);
    }
}
