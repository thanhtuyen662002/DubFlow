//! Vibi.pro voices (ElevenLabs, MiniMax) with the user's own key (#632), and
//! ElevenLabs voices read straight from ElevenLabs with the user's own
//! ElevenLabs key: a voice's `service` says which (`vibi` when absent).
//!
//! Each key is saved like the AI keys (Windows Credential Manager, `vibi` or
//! `elevenlabs`) and reaches `python -m engine.dubflow.tts.vibi`, the narration
//! and the dubbing worker only through its own variable (`DUBFLOW_VIBI_KEY`,
//! `DUBFLOW_ELEVENLABS_KEY`) in their environment, never a file or a command
//! line, and only for a voice of its own service. The webview never calls Vibi
//! or ElevenLabs itself: every request, preview and sample goes through the
//! host, so its network policy stays closed.
//!
//! A job's voice may be read with either service's keys (Issue #1146): with the
//! profile's "auto" key choice an ElevenLabs voice gets both services' keys, and
//! the engine picks the saved key whose credits cover the whole job.

use std::ffi::OsString;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

use serde_json::{json, Map, Value};

use crate::{ai_keys, control_root, display_path, fail, sfx, version_root};

/// The environment variable the engine reads (and removes) for the Vibi key.
pub(crate) const KEY_ENV: &str = "DUBFLOW_VIBI_KEY";
/// The same for the ElevenLabs key.
pub(crate) const ELEVENLABS_KEY_ENV: &str = "DUBFLOW_ELEVENLABS_KEY";
/// Where a voice is read: Vibi.pro, or ElevenLabs itself.
const SERVICES: [&str; 2] = ["vibi", "elevenlabs"];
/// A key and the variable that carries it to the engine.
pub(crate) type Secret = (&'static str, String);
/// Beside a job's outputs: the Vibi voice chosen for its dubbing (no key).
pub(crate) const CLOUD_VOICE_FILE: &str = "cloud_voice.json";
const MAX_SETTINGS_BYTES: usize = 4 * 1024;
const PROVIDERS: [&str; 2] = ["elevenlabs", "minimax"];
/// How a job picks among the saved keys (Issue #1146, ADR-0066): the key that covers the whole job, through either
/// service for an ElevenLabs voice; the same but never the other service; the saved order as before.
const KEY_CHOICES: [&str; 3] = ["auto", "same_service", "in_order"];
/// The most characters a credit question may ask about.
const MAX_CREDIT_CHARACTERS: u64 = 10_000_000;

/// The service a voice or request names: `vibi` when absent, `None` when unknown.
fn service_of(value: &Value) -> Option<&'static str> {
    match value.get("service") {
        None | Some(Value::Null) => Some("vibi"),
        Some(service) => SERVICES.iter().copied().find(|known| service.as_str() == Some(*known)),
    }
}

fn key_env(service: &str) -> &'static str {
    if service == "elevenlabs" { ELEVENLABS_KEY_ENV } else { KEY_ENV }
}

/// The saved keys of `service`, one per line in their order (the engine uses them in turn, Issue #1042), with their
/// variable, or a plain message pointing at Cài đặt.
pub(crate) fn saved_key(service: &'static str) -> Result<Secret, String> {
    let keys = ai_keys::job_voice_keys(service)?;
    if keys.is_empty() {
        return Err(if service == "elevenlabs" {
            fail("Chưa có khóa ElevenLabs; hãy dán khóa trong Cài đặt › Giọng đọc")
        } else {
            fail("Chưa có khóa Vibi.pro; hãy dán khóa trong Cài đặt › Giọng đọc Vibi.pro")
        });
    }
    Ok((key_env(service), joined_keys(&keys)))
}

/// Keys as the engine reads them from one variable: one per line.
fn joined_keys(keys: &[String]) -> String {
    keys.iter().map(|key| key.trim()).filter(|key| !key.is_empty()).collect::<Vec<_>>().join("\n")
}

/// Each saved key's account and credits left, checked with its service (Cài đặt › Giọng đọc checks them on opening):
/// `[{index, masked, ok, credit_balance, …}]`, in the order the keys are used. No key leaves the host.
#[tauri::command]
pub async fn voice_keys_check(service: String) -> Result<Value, String> {
    let service = service_of(&json!({"service": service})).ok_or_else(|| fail("Dịch vụ giọng phải là Vibi.pro hoặc ElevenLabs"))?;
    let keys = ai_keys::job_voice_keys(service)?;
    if keys.is_empty() {
        return Ok(json!([]));
    }
    let masked: Vec<String> = keys.iter().map(|key| ai_keys::masked(key)).collect();
    let answer = engine(json!({"action": "keys", "service": service}), vec![(key_env(service), joined_keys(&keys))]).await?;
    let mut results = answer.get("keys").and_then(Value::as_array).cloned().unwrap_or_default();
    for result in &mut results {
        let index = result.get("index").and_then(Value::as_u64).unwrap_or(u64::MAX) as usize;
        if let (Some(object), Some(text)) = (result.as_object_mut(), masked.get(index)) {
            object.insert("masked".to_owned(), json!(text));
        }
    }
    Ok(Value::Array(results))
}

/// One job's key plan: the profile's `choice`, and the `service` and `key` number (1-based) an agent or the queue asked
/// for. Anything else is refused; `None` when it says nothing.
pub(crate) fn checked_plan(plan: Option<&Value>, provider: &str) -> Result<Option<Value>, String> {
    let Some(plan) = plan.filter(|value| !value.is_null()) else { return Ok(None) };
    let invalid = || fail("Cách chọn khóa giọng đọc không hợp lệ");
    let object = plan.as_object().ok_or_else(invalid)?;
    if object.keys().any(|name| !matches!(name.as_str(), "choice" | "service" | "key")) {
        return Err(invalid());
    }
    let mut out = Map::new();
    match object.get("choice") {
        None | Some(Value::Null) => {}
        Some(Value::String(choice)) if KEY_CHOICES.contains(&choice.as_str()) => { out.insert("choice".to_owned(), json!(choice)); }
        Some(_) => return Err(fail("Cách chọn khóa phải là auto, same_service hoặc in_order")),
    }
    match object.get("service") {
        None | Some(Value::Null) => {}
        Some(Value::String(service)) if SERVICES.contains(&service.as_str()) && (service != "elevenlabs" || provider == "elevenlabs") => {
            out.insert("service".to_owned(), json!(service));
        }
        Some(_) => return Err(fail("Dịch vụ giọng của việc này phải là Vibi.pro hoặc ElevenLabs (giọng MiniMax chỉ đọc qua Vibi.pro)")),
    }
    match object.get("key") {
        None | Some(Value::Null) => {}
        Some(value) => {
            let key = value.as_u64().filter(|key| (1..=ai_keys::MAX_VOICE_KEYS as u64).contains(key))
                .ok_or_else(|| fail(format!("Số thứ tự khóa phải từ 1 đến {}", ai_keys::MAX_VOICE_KEYS)))?;
            out.insert("key".to_owned(), json!(key));
        }
    }
    Ok((!out.is_empty()).then_some(Value::Object(out)))
}

/// The keys a cloud voice job gets: its service's, and with the "auto" choice for an ElevenLabs voice the other
/// service's too (the same voice can be read through either). A job that names its service gets only that one's.
pub(crate) fn job_secrets(service: &'static str, provider: &str, plan: Option<&Value>) -> Result<Vec<Secret>, String> {
    let named = plan.and_then(|plan| plan.get("service")).and_then(Value::as_str)
        .and_then(|name| SERVICES.iter().copied().find(|known| *known == name));
    if let Some(named) = named {
        return Ok(vec![saved_key(named)?]);
    }
    let choice = plan.and_then(|plan| plan.get("choice")).and_then(Value::as_str).unwrap_or("auto");
    let own = saved_key(service);
    let mut secrets: Vec<Secret> = own.iter().cloned().collect();
    if choice == "auto" && provider == "elevenlabs" {
        let other = if service == "elevenlabs" { "vibi" } else { "elevenlabs" };
        if let Ok(secret) = saved_key(other) {
            secrets.push(secret);
        }
    }
    match own {
        Err(error) if secrets.is_empty() => Err(error),
        _ => Ok(secrets),
    }
}

fn provider_of(settings: &Value) -> &str {
    settings.get("provider").and_then(Value::as_str).unwrap_or_default()
}

/// Every saved key's credits (masked) and, for `characters` in `settings`' voice, the credits needed and the keys that
/// cover them (Issue #1146): what an agent asks before a cloud voice job (`get_voice_credits`). No key leaves the host.
#[tauri::command]
pub async fn voice_credits(settings: Option<Value>, characters: Option<u64>) -> Result<Value, String> {
    let settings = match settings.filter(|value| !value.is_null()) {
        Some(value) => Some(checked_settings(&value)?.0),
        None => None,
    };
    let characters = characters.unwrap_or(0);
    if characters > MAX_CREDIT_CHARACTERS {
        return Err(fail(format!("Số ký tự phải từ 0 đến {MAX_CREDIT_CHARACTERS}")));
    }
    let mut secrets = Vec::new();
    let mut masked = Map::new();
    for service in SERVICES {
        let keys = ai_keys::job_voice_keys(service)?;
        masked.insert(service.to_owned(), json!(keys.iter().map(|key| ai_keys::masked(key)).collect::<Vec<_>>()));
        if !keys.is_empty() {
            secrets.push((key_env(service), joined_keys(&keys)));
        }
    }
    let mut answer = engine(json!({"action": "credits", "settings": settings, "characters": characters}), secrets).await?;
    with_masked_keys(&mut answer, &masked);
    if let Some(object) = answer.as_object_mut() {
        object.remove("ok");
    }
    Ok(answer)
}

/// Each key of a credits answer gets its masked form (`…abcd`), by its 1-based number.
fn with_masked_keys(answer: &mut Value, masked: &Map<String, Value>) {
    for service in SERVICES {
        let Some(keys) = answer.pointer_mut(&format!("/services/{service}/keys")).and_then(Value::as_array_mut) else { continue };
        for item in keys {
            let index = item.get("key").and_then(Value::as_u64).unwrap_or(0) as usize;
            let text = masked.get(service).and_then(|list| list.get(index.wrapping_sub(1))).cloned();
            if let (Some(object), Some(text)) = (item.as_object_mut(), text) {
                object.insert("masked".to_owned(), text);
            }
        }
    }
}

/// A voice's settings as the engine validates them, checked for shape and size here, and its service.
pub(crate) fn checked_settings(value: &Value) -> Result<(Value, &'static str), String> {
    let provider = value.get("provider").and_then(Value::as_str).unwrap_or_default();
    let voice = value.get("voice_id").and_then(Value::as_str).unwrap_or_default();
    let size = serde_json::to_vec(value).map(|bytes| bytes.len()).unwrap_or(usize::MAX);
    let service = service_of(value).filter(|service| *service == "vibi" || provider == "elevenlabs");
    if !value.is_object() || !PROVIDERS.contains(&provider) || voice.is_empty() || voice.len() > 128 || size > MAX_SETTINGS_BYTES {
        return Err(fail("Giọng Vibi.pro đã chọn không hợp lệ; hãy chọn lại giọng"));
    }
    let service = service.ok_or_else(|| fail("Dịch vụ của giọng đã chọn không hợp lệ; hãy chọn lại giọng"))?;
    Ok((value.clone(), service))
}

/// cloud_voice.json beside the outputs (or none) with the job's key plan, and the keys for the job's environment.
pub(crate) fn write_cloud_voice(output: &Path, settings: Option<&Value>, plan: Option<&Value>) -> Result<Vec<Secret>, String> {
    let path = output.join(CLOUD_VOICE_FILE);
    let Some(settings) = settings.filter(|value| !value.is_null()) else {
        if path.exists() {
            fs::remove_file(&path).map_err(|error| fail(format!("unable to update {CLOUD_VOICE_FILE}: {error}")))?;
        }
        return Ok(Vec::new());
    };
    let (settings, service) = checked_settings(settings)?;
    let plan = checked_plan(plan, provider_of(&settings))?;
    let keys = job_secrets(service, provider_of(&settings), plan.as_ref())?;
    let mut document = json!({"schema_version": 1, "vibi": settings});
    if let Some(plan) = plan {
        document["plan"] = plan;
    }
    fs::write(&path, serde_json::to_vec_pretty(&document).map_err(|error| fail(error.to_string()))?)
        .map_err(|error| fail(format!("unable to write {CLOUD_VOICE_FILE}: {error}")))?;
    Ok(keys)
}

/// One request to `python -m engine.dubflow.tts.vibi`: JSON on stdin, the keys in the environment.
async fn engine(request: Value, keys: Vec<Secret>) -> Result<Value, String> {
    let body = serde_json::to_vec(&request).map_err(|error| fail(error.to_string()))?;
    let root = version_root()?;
    let mut command = Command::new(root.join("runtime").join("python.exe"));
    command.current_dir(root.join("app")).args(["-B", "-m", "engine.dubflow.tts.vibi"])
        .env("PYTHONUTF8", "1").env("PYTHONNOUSERSITE", "1");
    for (name, key) in &keys {
        command.env(name, key);
    }
    command.stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    command.creation_flags(crate::CREATE_NO_WINDOW);
    let output = tauri::async_runtime::spawn_blocking(move || -> std::io::Result<std::process::Output> {
        let mut child = command.spawn()?;
        if let Some(mut stdin) = child.stdin.take() {
            stdin.write_all(&body)?;
        }
        child.wait_with_output()
    })
    .await.map_err(|error| fail(error.to_string()))?
    .map_err(|error| fail(format!("Không chạy được bộ gọi Vibi.pro: {error}")))?;
    let text = String::from_utf8_lossy(&output.stdout);
    let value = serde_json::from_str::<Value>(text.lines().last().unwrap_or_default())
        .ok().filter(Value::is_object)
        .ok_or_else(|| fail("Bộ gọi Vibi.pro không trả về dữ liệu"))?;
    if value["ok"] != true {
        return Err(fail(value["message"].as_str().unwrap_or("Vibi.pro không trả lời")));
    }
    Ok(value)
}

/// Check the key (balance), list models or voices, or the built-in presets, of the request's `service`.
/// `key` checks a key typed in Cài đặt before it is saved.
#[tauri::command]
pub async fn vibi_call(request: Value, key: Option<String>) -> Result<Value, String> {
    let action = request.get("action").and_then(Value::as_str).unwrap_or_default();
    if !matches!(action, "me" | "models" | "voices" | "presets") {
        return Err(fail("Yêu cầu Vibi.pro không hợp lệ"));
    }
    if serde_json::to_vec(&request).map(|bytes| bytes.len()).unwrap_or(usize::MAX) > 16 * 1024 {
        return Err(fail("Yêu cầu Vibi.pro quá lớn"));
    }
    let service = service_of(&request).ok_or_else(|| fail("Dịch vụ giọng phải là Vibi.pro hoặc ElevenLabs"))?;
    let key = match key.map(|key| key.trim().to_owned()).filter(|key| !key.is_empty()) {
        Some(key) => vec![(key_env(service), key)],
        None if action == "presets" => Vec::new(),
        None => vec![saved_key(service)?],
    };
    engine(request, key).await
}

fn short_hash(text: &str) -> String {
    // FNV-1a twice with different seeds: a stable cache file name, not a security boundary.
    let mut a: u64 = 0xcbf29ce484222325;
    let mut b: u64 = 0x84222325cbf29ce4;
    for byte in text.bytes() {
        a = (a ^ u64::from(byte)).wrapping_mul(0x100000001b3);
        b = (b ^ u64::from(byte)).wrapping_mul(0x100000001b3).rotate_left(5);
    }
    format!("{a:016x}{b:016x}")
}

fn cache_file(folder: &str, key: &str) -> Result<PathBuf, String> {
    let dir = control_root()?.join(folder);
    fs::create_dir_all(&dir).map_err(|_| fail("Không tạo được thư mục giọng mẫu"))?;
    Ok(dir.join(format!("{}.mp3", short_hash(key))))
}

fn playable(file: PathBuf) -> Result<String, String> {
    let file = file.canonicalize().map_err(|_| fail("Không tìm thấy giọng mẫu"))?;
    sfx::allow_files(std::slice::from_ref(&file));
    Ok(display_path(&file))
}

/// A voice's own preview (free), fetched once by the host; the file's path for the player.
#[tauri::command]
pub async fn vibi_preview(url: String, service: Option<String>) -> Result<String, String> {
    if !url.starts_with("https://") || url.len() > 2000 {
        return Err(fail("Giọng này không có bản nghe thử"));
    }
    let service = service_of(&json!({"service": service})).ok_or_else(|| fail("Dịch vụ giọng phải là Vibi.pro hoặc ElevenLabs"))?;
    let file = cache_file("vibi-previews", &url)?;
    if !file.is_file() {
        engine(json!({"action": "preview", "service": service, "url": url, "out": file.to_string_lossy()}), vec![saved_key(service)?]).await?;
    }
    playable(file)
}

/// A sample line read with every chosen setting (this spends a little credit, once per setting).
#[tauri::command]
pub async fn vibi_sample(settings: Value, text: Option<String>) -> Result<String, String> {
    let (settings, service) = checked_settings(&settings)?;
    let text: String = text.unwrap_or_default().chars().filter(|ch| !ch.is_control()).take(400).collect();
    let file = cache_file("vibi-samples", &format!("{settings}|{text}"))?;
    if !file.is_file() {
        engine(json!({"action": "sample", "settings": settings, "text": text, "out": file.to_string_lossy()}), vec![saved_key(service)?]).await?;
    }
    playable(file)
}

/// `--vibi <file>` for the narration, with the settings (and the job's key plan, Issue #1146) written into the
/// project's work folder, and the keys for the narration's environment.
pub(crate) fn narration_settings(work: &Path, settings: &Value, plan: Option<&Value>) -> Result<(Vec<OsString>, Vec<Secret>), String> {
    write_narration(work, settings, plan, job_secrets)
}

/// The keys of a tool that can read with VieNeu instead (Issue #1147): none saved is not an error, the engine reads
/// with VieNeu and says why.
fn tool_secrets(service: &'static str, provider: &str, plan: Option<&Value>) -> Result<Vec<Secret>, String> {
    Ok(job_secrets(service, provider, plan).unwrap_or_default())
}

/// `--vibi <file>` for Bán hàng, Tổng hợp and Gói đăng bài (Issue #1147): as `narration_settings`, but a voice with no
/// saved key still starts the job, which then reads with VieNeu and says why.
pub(crate) fn tool_narration(work: &Path, settings: &Value, plan: Option<&Value>) -> Result<(Vec<OsString>, Vec<Secret>), String> {
    write_narration(work, settings, plan, tool_secrets)
}

/// A run made with a cloud voice, made again (Issue #1147): the voice and key plan it was made with, read back from its
/// work folder, with the keys saved today; its narration stays its own. None when the run was read with VieNeu.
pub(crate) fn narration_again(work: &Path) -> Result<Option<(Vec<OsString>, Vec<Secret>)>, String> {
    again_in(work, tool_secrets)
}

const SETTINGS_FILE: &str = "vibi_voice.json";
const SETTINGS_LIMIT: u64 = 64 * 1024;

/// The settings file's place in `work`; refused when a link, a folder or anything but a plain file sits at its name.
fn settings_path(work: &Path) -> Result<PathBuf, String> {
    let path = work.join(SETTINGS_FILE);
    if fs::symlink_metadata(&path).is_ok_and(|metadata| crate::edit::is_link(&metadata) || !metadata.is_file()) {
        return Err(fail("Tệp cài đặt giọng đám mây không an toàn (lối tắt hoặc thư mục); hãy tạo lại ở thư mục khác"));
    }
    Ok(path)
}

fn write_narration(work: &Path, settings: &Value, plan: Option<&Value>,
                   secrets: impl FnOnce(&'static str, &str, Option<&Value>) -> Result<Vec<Secret>, String>)
                   -> Result<(Vec<OsString>, Vec<Secret>), String> {
    let (mut settings, service) = checked_settings(settings)?;
    let plan = checked_plan(plan, provider_of(&settings))?;
    let keys = secrets(service, provider_of(&settings), plan.as_ref())?;
    if let (Some(object), Some(plan)) = (settings.as_object_mut(), plan) {
        object.insert("plan".to_owned(), plan);
    }
    fs::create_dir_all(work).map_err(|_| fail("Không tạo được thư mục làm việc"))?;
    let path = settings_path(work)?;
    fs::write(&path, serde_json::to_vec_pretty(&settings).map_err(|error| fail(error.to_string()))?)
        .map_err(|_| fail("Không ghi được cài đặt giọng Vibi.pro"))?;
    Ok((vec!["--vibi".into(), path.into_os_string()], keys))
}

fn again_in(work: &Path, secrets: impl FnOnce(&'static str, &str, Option<&Value>) -> Result<Vec<Secret>, String>)
            -> Result<Option<(Vec<OsString>, Vec<Secret>)>, String> {
    let path = settings_path(work)?;
    let unreadable = || fail("Không đọc được cài đặt giọng đám mây của lần tạo này");
    let bytes = match fs::read(&path) {
        Ok(bytes) => bytes,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(unreadable()),
    };
    if bytes.len() as u64 > SETTINGS_LIMIT {
        return Err(unreadable());
    }
    let mut settings: Value = serde_json::from_slice(&bytes).map_err(|_| unreadable())?;
    let plan = settings.as_object_mut().and_then(|object| object.remove("plan"));
    write_narration(work, &settings, plan.as_ref(), secrets).map(Some)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn settings_need_a_known_provider_and_a_voice() {
        assert_eq!(checked_settings(&json!({"provider": "elevenlabs", "voice_id": "abc"})).unwrap().1, "vibi");
        assert!(checked_settings(&json!({"provider": "minimax", "voice_id": "English_ManWithDeepVoice"})).is_ok());
        assert!(checked_settings(&json!({"provider": "openai", "voice_id": "abc"})).is_err());
        assert!(checked_settings(&json!({"provider": "elevenlabs"})).is_err());
        assert!(checked_settings(&json!({"provider": "elevenlabs", "voice_id": "a", "pad": "x".repeat(5000)})).is_err());
        assert!(checked_settings(&json!("elevenlabs")).is_err());
    }

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("dubflow-vibi-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn fake(service: &'static str, _provider: &str, _plan: Option<&Value>) -> Result<Vec<Secret>, String> {
        Ok(vec![(if service == "elevenlabs" { "DUBFLOW_ELEVENLABS_KEY" } else { "DUBFLOW_VIBI_KEY" }, "sk_test".to_owned())])
    }

    /// Issue #1147: a run made with a cloud voice is made again with the voice and key plan it was made with; a run read
    /// with VieNeu has no settings file and stays on VieNeu; a link or folder at the file's name is refused.
    #[test]
    fn a_run_made_again_keeps_its_cloud_voice_and_plan() {
        let work = scratch("again");
        assert!(again_in(&work, fake).unwrap().is_none());
        let settings = json!({"provider": "elevenlabs", "voice_id": "abc", "model_id": "eleven_turbo_v2_5"});
        let (args, keys) = write_narration(&work, &settings, Some(&json!({"choice": "in_order", "key": 2})), fake).unwrap();
        assert_eq!(args[0], OsString::from("--vibi"));
        assert_eq!(keys, vec![("DUBFLOW_VIBI_KEY", "sk_test".to_owned())]);
        let written: Value = serde_json::from_slice(&fs::read(work.join(SETTINGS_FILE)).unwrap()).unwrap();
        assert_eq!(written["plan"], json!({"choice": "in_order", "key": 2}));
        let (again, _) = again_in(&work, fake).unwrap().unwrap();
        assert_eq!(again, args);
        let rewritten: Value = serde_json::from_slice(&fs::read(work.join(SETTINGS_FILE)).unwrap()).unwrap();
        assert_eq!(rewritten, written, "the same voice and plan");
        fs::write(work.join(SETTINGS_FILE), b"{\"provider\": \"openai\"}").unwrap();
        assert!(again_in(&work, fake).is_err());
        fs::write(work.join(SETTINGS_FILE), vec![b' '; SETTINGS_LIMIT as usize + 1]).unwrap();
        assert!(again_in(&work, fake).is_err());
        fs::remove_file(work.join(SETTINGS_FILE)).unwrap();
        fs::create_dir(work.join(SETTINGS_FILE)).unwrap();
        assert!(write_narration(&work, &settings, None, fake).is_err(), "a folder at the name");
        assert!(again_in(&work, fake).is_err());
        let _ = fs::remove_dir_all(&work);
    }

    #[test]
    fn a_key_plan_holds_only_a_known_choice_service_and_key_number() {
        assert_eq!(checked_plan(None, "elevenlabs").unwrap(), None);
        assert_eq!(checked_plan(Some(&Value::Null), "elevenlabs").unwrap(), None);
        assert_eq!(checked_plan(Some(&json!({})), "elevenlabs").unwrap(), None);
        assert_eq!(checked_plan(Some(&json!({"choice": "same_service", "service": "elevenlabs", "key": 2})), "elevenlabs").unwrap(),
                   Some(json!({"choice": "same_service", "service": "elevenlabs", "key": 2})));
        assert_eq!(checked_plan(Some(&json!({"choice": null, "service": "vibi"})), "minimax").unwrap(), Some(json!({"service": "vibi"})));
        for bad in [json!({"choice": "cheapest"}), json!({"service": "openai"}), json!({"key": 0}), json!({"key": 11}),
                    json!({"key": "2"}), json!({"key": 1.5}), json!({"extra": 1}), json!("auto"), json!([1])] {
            assert!(checked_plan(Some(&bad), "elevenlabs").is_err(), "{bad}");
        }
        assert!(checked_plan(Some(&json!({"service": "elevenlabs"})), "minimax").is_err(), "MiniMax is Vibi.pro's only");
    }

    #[test]
    fn a_credits_answer_gets_each_keys_masked_form_by_number() {
        let mut answer = json!({"services": {"vibi": {"keys": [{"key": 1, "credit_balance": 5}, {"key": 2}, {"key": 9}]},
                                             "elevenlabs": {"keys": []}}});
        let mut masked = Map::new();
        masked.insert("vibi".to_owned(), json!(["…aaaa", "…bbbb"]));
        with_masked_keys(&mut answer, &masked);
        let keys = &answer["services"]["vibi"]["keys"];
        assert_eq!((keys[0]["masked"].as_str(), keys[1]["masked"].as_str(), keys[2].get("masked")), (Some("…aaaa"), Some("…bbbb"), None));
    }

    #[test]
    fn several_keys_reach_the_engine_one_per_line() {
        assert_eq!(joined_keys(&[" sk_a ".to_owned(), String::new(), "sk_b".to_owned()]), "sk_a\nsk_b");
        assert_eq!(joined_keys(&["sk_a".to_owned()]), "sk_a");
    }

    #[test]
    fn each_service_has_its_own_key_variable_and_minimax_is_vibis_only() {
        let direct = json!({"service": "elevenlabs", "provider": "elevenlabs", "voice_id": "abc"});
        assert_eq!(checked_settings(&direct).unwrap().1, "elevenlabs");
        assert_eq!(checked_settings(&json!({"service": null, "provider": "minimax", "voice_id": "a"})).unwrap().1, "vibi");
        assert!(checked_settings(&json!({"service": "elevenlabs", "provider": "minimax", "voice_id": "a"})).is_err());
        assert!(checked_settings(&json!({"service": "openai", "provider": "elevenlabs", "voice_id": "a"})).is_err());
        assert!(checked_settings(&json!({"service": 3, "provider": "elevenlabs", "voice_id": "a"})).is_err());
        assert_eq!((key_env("vibi"), key_env("elevenlabs")), (KEY_ENV, ELEVENLABS_KEY_ENV));
        assert_eq!(service_of(&json!({"action": "me", "service": "elevenlabs"})), Some("elevenlabs"));
        assert_eq!(service_of(&json!({"action": "me"})), Some("vibi"));
    }

    #[test]
    fn no_choice_removes_the_file() {
        let dir = std::env::temp_dir().join(format!("dubflow-vibi-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join(CLOUD_VOICE_FILE), b"{}").unwrap();
        assert!(write_cloud_voice(&dir, None, None).unwrap().is_empty());
        assert!(!dir.join(CLOUD_VOICE_FILE).exists());
        assert!(write_cloud_voice(&dir, Some(&Value::Null), None).unwrap().is_empty());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn cache_names_are_stable_and_differ_by_content() {
        assert_eq!(short_hash("a"), short_hash("a"));
        assert_ne!(short_hash("a"), short_hash("b"));
        assert_eq!(short_hash("https://x/y.mp3").len(), 32);
    }
}
