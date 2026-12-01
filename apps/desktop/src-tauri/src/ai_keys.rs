//! The user's own AI keys (Claude, Gemini, ChatGPT, DeepSeek, ...), saved once
//! in Windows Credential Manager (ADR-0043): encrypted by Windows for this
//! Windows user, never in WebView storage or a plain file. The webview asks for
//! a key when it calls that provider; a video job gets it through its
//! supervisor's environment (see `job_key`), never on a command line.
//!
//! Every provider except Claude and Gemini is called from the host through
//! `engine.dubflow.ai` (`ai_ask`), so the webview's network policy stays closed.

use std::io::Write;
use std::process::{Command, Stdio};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

use serde_json::{json, Value};

use crate::{fail, version_root};

/// Same ids as engine/dubflow/ai/client.py PRESETS and apps/desktop/src/features/ai/provider.ts.
pub(crate) const PROVIDERS: [&str; 12] = [
    "claude", "gemini", "openai", "deepseek", "qwen", "kimi", "glm", "grok", "openrouter", "groq", "mistral", "custom",
];
/// The environment variable the worker reads (and removes) for the job's AI key.
pub(crate) const JOB_KEY_ENV: &str = "DUBFLOW_AI_KEY";
const MAX_REQUEST_BYTES: usize = 32 * 1024 * 1024;
const MAX_KEY_CHARS: usize = 512;

/// Keys saved here that are not AI chat providers: the Vibi.pro voices (#632) and ElevenLabs' own.
pub(crate) const VOICE_PROVIDERS: [&str; 2] = ["vibi", "elevenlabs"];

/// Set (to anything but empty or "0") for a candidate or test run beside the installed app: the saved keys are
/// Windows', shared by every DubFlow of this Windows user, so such a run must not read them (rc21: a sandboxed
/// candidate translated a test video with the owner's Claude key). The run then behaves as with no key saved: no
/// paid AI call is made, and nothing is saved or deleted.
pub(crate) const NO_SAVED_KEYS_ENV: &str = "DUBFLOW_NO_SAVED_KEYS";

pub(crate) fn keys_closed() -> bool {
    closed_by(std::env::var(NO_SAVED_KEYS_ENV).ok().as_deref())
}

/// While keys are closed, a key handed in through the launch environment (a shell or test harness that set one)
/// is dropped as well, before this host starts anything, so no job or helper inherits it. Called first in `main`.
pub(crate) fn drop_inherited_keys() {
    drop_inherited_keys_if(keys_closed());
}

fn drop_inherited_keys_if(closed: bool) {
    if closed {
        std::env::remove_var(JOB_KEY_ENV);
        std::env::remove_var(crate::vibi::KEY_ENV);
        std::env::remove_var(crate::vibi::ELEVENLABS_KEY_ENV);
    }
}

fn closed_by(value: Option<&str>) -> bool {
    value.is_some_and(|value| !value.trim().is_empty() && value.trim() != "0")
}

const CLOSED: &str = "Bản chạy thử này không dùng khóa AI đã lưu (DUBFLOW_NO_SAVED_KEYS)";

/// Read only while keys are closed (Issue #960), for a $0 check of the AI paths against a local mock: the one keyless
/// OpenAI-compatible server on this machine, `http://127.0.0.1:<port>/…` or `http://[::1]:<port>/…`, that this run may
/// call as the "custom" provider. Saved keys stay closed, no key is ever sent, and every other provider or address is
/// refused as before. Any other value (another host, https, user info, a query) is ignored.
pub(crate) const TEST_ENDPOINT_ENV: &str = "DUBFLOW_TEST_AI_ENDPOINT";

/// The test endpoint for this run, if keys are closed and the variable names a loopback server.
pub(crate) fn test_endpoint() -> Option<String> {
    test_endpoint_from(keys_closed(), std::env::var(TEST_ENDPOINT_ENV).ok().as_deref())
}

fn test_endpoint_from(closed: bool, value: Option<&str>) -> Option<String> {
    if !closed {
        return None;
    }
    let value = value?.trim();
    if value.len() > 200 || value.chars().any(|ch| ch.is_whitespace() || ch.is_control() || matches!(ch, '@' | '?' | '#' | '\\')) {
        return None;
    }
    let rest = value.strip_prefix("http://")?;
    let authority = rest.split('/').next().unwrap_or_default();
    let port = authority.strip_prefix("127.0.0.1:").or_else(|| authority.strip_prefix("[::1]:"))?;
    if port.is_empty() || !port.bytes().all(|byte| byte.is_ascii_digit()) || !matches!(port.parse::<u16>(), Ok(1..)) {
        return None;
    }
    Some(value.trim_end_matches('/').to_owned())
}

/// Whether a closed run may make this call: only the "custom" provider at exactly the test endpoint, without a key.
pub(crate) fn test_call_allowed(endpoint: Option<&str>, provider: &str, base_url: Option<&str>, with_key: bool) -> bool {
    endpoint.is_some_and(|endpoint| provider == "custom" && !with_key
        && base_url.map(|url| url.trim().trim_end_matches('/')) == Some(endpoint))
}

/// Where saved keys are kept: Windows Credential Manager, or a test's stand-in (so the closed mode is proved
/// without touching the real user's entries).
struct Store {
    read: fn(&str) -> Result<Option<String>, String>,
    write: fn(&str, &str) -> Result<(), String>,
    delete: fn(&str) -> Result<(), String>,
}

const WINDOWS: Store = Store { read: store::read, write: store::write, delete: store::delete };

/// A saved key, or none while keys are closed to this run (the store is then not asked at all).
fn saved_in(closed: bool, from: &Store, target: &str) -> Result<Option<String>, String> {
    if closed {
        return Ok(None);
    }
    (from.read)(target)
}

fn saved(target: &str) -> Result<Option<String>, String> {
    saved_in(keys_closed(), &WINDOWS, target)
}

fn status_in(closed: bool, test: Option<&str>, from: &Store) -> Result<Value, String> {
    let mut status = serde_json::Map::new();
    for provider in PROVIDERS.iter().chain(VOICE_PROVIDERS.iter()).copied() {
        let key = saved_in(closed, from, &target(provider)?)?;
        status.insert(provider.to_owned(), json!(key.as_deref().map(masked)));
    }
    // So the webview neither asks about nor sends AI translation in such a run (a custom server needs no key).
    status.insert("keysClosed".to_owned(), json!(closed));
    // The one keyless loopback server a closed run may still use (Issue #960), or null.
    status.insert("testEndpoint".to_owned(), json!(test.filter(|_| closed)));
    Ok(Value::Object(status))
}

/// Saves a key; refused while keys are closed to this run, before the store is touched.
fn set_in(closed: bool, into: &Store, provider: &str, key: &str) -> Result<String, String> {
    let key = checked_key(key)?;
    if closed {
        return Err(fail(CLOSED));
    }
    (into.write)(&target(provider)?, &key)?;
    Ok(masked(&key))
}

/// Removes a key; refused while keys are closed to this run, before the store is touched. A voice service's first key
/// is taken out of its list, so the keys after it move up (Issue #1042).
fn delete_in(closed: bool, from: &Store, provider: &str) -> Result<(), String> {
    if closed {
        return Err(fail(CLOSED));
    }
    if VOICE_PROVIDERS.contains(&provider) && !voice_keys_in(false, from, provider)?.is_empty() {
        return voice_key_remove_in(false, from, provider, 0).map(|_| ());
    }
    (from.delete)(&target(provider)?)
}

// ---------- Several keys per voice service (Issue #1042) ----------

/// A voice service keeps up to this many keys, used in order: when one runs out of credit, is refused or keeps
/// hitting the rate limit, the engine goes on with the next.
pub(crate) const MAX_VOICE_KEYS: usize = 10;

/// Where the key in `slot` (from 1) is kept: the first where a single key always was, the others after it.
fn slot_target(provider: &str, slot: usize) -> Result<String, String> {
    if !VOICE_PROVIDERS.contains(&provider) {
        return Err(fail("Dịch vụ giọng không hợp lệ"));
    }
    Ok(if slot <= 1 { format!("DubFlow/ai-key/{provider}") } else { format!("DubFlow/ai-key/{provider}/{slot}") })
}

/// A voice service's keys in order (none while keys are closed): slots from 1 until the first empty one.
fn voice_keys_in(closed: bool, from: &Store, provider: &str) -> Result<Vec<String>, String> {
    let mut keys = Vec::new();
    for slot in 1..=MAX_VOICE_KEYS {
        match saved_in(closed, from, &slot_target(provider, slot)?)? {
            Some(key) if !key.trim().is_empty() => keys.push(key),
            _ => break,
        }
    }
    Ok(keys)
}

/// Writes `keys` to slots 1.. and empties the slots after them, up to the `before` there were.
fn write_voice_keys(into: &Store, provider: &str, keys: &[String], before: usize) -> Result<(), String> {
    for (index, key) in keys.iter().enumerate() {
        (into.write)(&slot_target(provider, index + 1)?, key)?;
    }
    for slot in keys.len() + 1..=before {
        (into.delete)(&slot_target(provider, slot)?)?;
    }
    Ok(())
}

fn voice_key_add_in(closed: bool, store: &Store, provider: &str, key: &str) -> Result<Vec<String>, String> {
    let key = checked_key(key)?;
    if closed {
        return Err(fail(CLOSED));
    }
    let mut keys = voice_keys_in(false, store, provider)?;
    if keys.iter().any(|saved| saved == &key) {
        return Err(fail("Khóa này đã có trong danh sách"));
    }
    if keys.len() >= MAX_VOICE_KEYS {
        return Err(fail(format!("Tối đa {MAX_VOICE_KEYS} khóa cho mỗi dịch vụ")));
    }
    keys.push(key);
    (store.write)(&slot_target(provider, keys.len())?, &keys[keys.len() - 1])?;
    Ok(keys.iter().map(|key| masked(key)).collect())
}

fn voice_key_remove_in(closed: bool, store: &Store, provider: &str, index: usize) -> Result<Vec<String>, String> {
    if closed {
        return Err(fail(CLOSED));
    }
    let mut keys = voice_keys_in(false, store, provider)?;
    if index >= keys.len() {
        return Err(fail("Không có khóa này trong danh sách"));
    }
    let before = keys.len();
    keys.remove(index);
    write_voice_keys(store, provider, &keys, before)?;
    Ok(keys.iter().map(|key| masked(key)).collect())
}

/// The key at `index` moves to the front: used first from then on.
fn voice_key_promote_in(closed: bool, store: &Store, provider: &str, index: usize) -> Result<Vec<String>, String> {
    if closed {
        return Err(fail(CLOSED));
    }
    let mut keys = voice_keys_in(false, store, provider)?;
    if index >= keys.len() {
        return Err(fail("Không có khóa này trong danh sách"));
    }
    let key = keys.remove(index);
    keys.insert(0, key);
    write_voice_keys(store, provider, &keys, keys.len())?;
    Ok(keys.iter().map(|key| masked(key)).collect())
}

/// A voice service's keys for a job or the engine's calls, in order.
pub(crate) fn job_voice_keys(provider: &str) -> Result<Vec<String>, String> {
    voice_keys_in(keys_closed(), &WINDOWS, provider)
}

/// The voice service's keys, masked to their last four characters, in the order they are used.
#[tauri::command]
pub fn voice_keys(provider: String) -> Result<Vec<String>, String> {
    Ok(voice_keys_in(keys_closed(), &WINDOWS, &provider)?.iter().map(|key| masked(key)).collect())
}

#[tauri::command]
pub fn voice_key_add(provider: String, key: String) -> Result<Vec<String>, String> {
    voice_key_add_in(keys_closed(), &WINDOWS, &provider, &key)
}

#[tauri::command]
pub fn voice_key_remove(provider: String, index: usize) -> Result<Vec<String>, String> {
    voice_key_remove_in(keys_closed(), &WINDOWS, &provider, index)
}

#[tauri::command]
pub fn voice_key_promote(provider: String, index: usize) -> Result<Vec<String>, String> {
    voice_key_promote_in(keys_closed(), &WINDOWS, &provider, index)
}

fn target(provider: &str) -> Result<String, String> {
    if !PROVIDERS.contains(&provider) && !VOICE_PROVIDERS.contains(&provider) {
        return Err(fail("Nhà cung cấp AI không hợp lệ"));
    }
    Ok(format!("DubFlow/ai-key/{provider}"))
}

/// A key as the providers issue them: printable ASCII without spaces.
fn checked_key(key: &str) -> Result<String, String> {
    let key = key.trim();
    if key.len() < 8 || key.len() > MAX_KEY_CHARS || !key.bytes().all(|byte| byte.is_ascii_graphic()) {
        return Err(fail("Khóa API không đúng dạng; hãy dán lại nguyên khóa"));
    }
    Ok(key.to_owned())
}

/// The last four characters, for "Đã lưu (…abcd)".
pub(crate) fn masked(key: &str) -> String {
    let tail: String = key.chars().rev().take(4).collect::<Vec<_>>().into_iter().rev().collect();
    format!("…{tail}")
}

#[cfg(windows)]
mod store {
    use windows_sys::Win32::Foundation::{GetLastError, ERROR_NOT_FOUND, FILETIME};
    use windows_sys::Win32::Security::Credentials::{
        CredDeleteW, CredFree, CredReadW, CredWriteW, CREDENTIALW, CRED_PERSIST_LOCAL_MACHINE, CRED_TYPE_GENERIC,
    };

    fn wide(text: &str) -> Vec<u16> {
        text.encode_utf16().chain(Some(0)).collect()
    }

    pub fn read(target: &str) -> Result<Option<String>, String> {
        let name = wide(target);
        let mut credential: *mut CREDENTIALW = std::ptr::null_mut();
        // SAFETY: `name` is NUL-terminated and outlives the call; on success the
        // credential is freed with CredFree below, after its blob is copied.
        if unsafe { CredReadW(name.as_ptr(), CRED_TYPE_GENERIC, 0, &mut credential) } == 0 {
            let error = unsafe { GetLastError() };
            return if error == ERROR_NOT_FOUND { Ok(None) } else { Err(format!("Không đọc được khóa đã lưu (lỗi {error})")) };
        }
        let bytes = unsafe {
            let value = &*credential;
            let blob = if value.CredentialBlob.is_null() { &[][..] } else { std::slice::from_raw_parts(value.CredentialBlob, value.CredentialBlobSize as usize) };
            let copy = blob.to_vec();
            CredFree(credential as *const core::ffi::c_void);
            copy
        };
        String::from_utf8(bytes).map(Some).map_err(|_| "Khóa đã lưu bị hỏng; hãy lưu lại".to_owned())
    }

    pub fn write(target: &str, secret: &str) -> Result<(), String> {
        let mut name = wide(target);
        let mut user = wide("DubFlow");
        let mut blob = secret.as_bytes().to_vec();
        let credential = CREDENTIALW {
            Flags: 0,
            Type: CRED_TYPE_GENERIC,
            TargetName: name.as_mut_ptr(),
            Comment: std::ptr::null_mut(),
            LastWritten: FILETIME { dwLowDateTime: 0, dwHighDateTime: 0 },
            CredentialBlobSize: blob.len() as u32,
            CredentialBlob: blob.as_mut_ptr(),
            // This machine only: the key does not roam with the Windows profile.
            Persist: CRED_PERSIST_LOCAL_MACHINE,
            AttributeCount: 0,
            Attributes: std::ptr::null_mut(),
            TargetAlias: std::ptr::null_mut(),
            UserName: user.as_mut_ptr(),
        };
        // SAFETY: every pointer refers to a buffer that lives until the call returns.
        if unsafe { CredWriteW(&credential, 0) } == 0 {
            return Err(format!("Không lưu được khóa (lỗi {})", unsafe { GetLastError() }));
        }
        Ok(())
    }

    pub fn delete(target: &str) -> Result<(), String> {
        let name = wide(target);
        // SAFETY: `name` is NUL-terminated and outlives the call.
        if unsafe { CredDeleteW(name.as_ptr(), CRED_TYPE_GENERIC, 0) } == 0 {
            let error = unsafe { GetLastError() };
            if error != ERROR_NOT_FOUND {
                return Err(format!("Không xóa được khóa (lỗi {error})"));
            }
        }
        Ok(())
    }
}

#[cfg(not(windows))]
mod store {
    const UNSUPPORTED: &str = "Lưu khóa chỉ hỗ trợ trên Windows";

    pub fn read(_target: &str) -> Result<Option<String>, String> {
        Ok(None)
    }

    pub fn write(_target: &str, _secret: &str) -> Result<(), String> {
        Err(UNSUPPORTED.to_owned())
    }

    pub fn delete(_target: &str) -> Result<(), String> {
        Ok(())
    }
}

/// Which providers have a saved key, masked to the last four characters.
#[tauri::command]
pub fn ai_key_status() -> Result<Value, String> {
    status_in(keys_closed(), test_endpoint().as_deref(), &WINDOWS)
}

/// The saved key for one provider, for the webview's call to that provider.
#[tauri::command]
pub fn ai_key_get(provider: String) -> Result<Option<String>, String> {
    saved(&target(&provider)?)
}

#[tauri::command]
pub fn ai_key_set(provider: String, key: String) -> Result<String, String> {
    set_in(keys_closed(), &WINDOWS, &provider, &key)
}

#[tauri::command]
pub fn ai_key_delete(provider: String) -> Result<(), String> {
    delete_in(keys_closed(), &WINDOWS, &provider)
}

/// Each provider's own page for creating an API key. Fixed here, so the webview
/// can only open these pages, never an address it was handed.
pub(crate) fn key_page(provider: &str) -> Option<&'static str> {
    Some(match provider {
        "claude" => "https://console.anthropic.com/settings/keys",
        "gemini" => "https://aistudio.google.com/apikey",
        "openai" => "https://platform.openai.com/api-keys",
        "deepseek" => "https://platform.deepseek.com/api_keys",
        "qwen" => "https://modelstudio.console.alibabacloud.com/",
        "kimi" => "https://platform.kimi.ai/",
        "glm" => "https://z.ai/manage-apikey/apikey-list",
        "grok" => "https://console.x.ai/",
        "openrouter" => "https://openrouter.ai/keys",
        "groq" => "https://console.groq.com/keys",
        "mistral" => "https://console.mistral.ai/api-keys",
        // The key is shown in the header of the API docs once signed in.
        "vibi" => "https://vibi.pro/docs",
        "elevenlabs" => "https://elevenlabs.io/app/settings/api-keys",
        _ => return None,
    })
}

/// Opens the provider's key page in the user's default browser.
#[tauri::command]
pub fn ai_key_page(provider: String) -> Result<(), String> {
    let url = key_page(&provider).ok_or_else(|| fail("Nhà cung cấp này không có trang lấy khóa"))?;
    Command::new("explorer.exe").arg(url).spawn()
        .map_err(|error| fail(format!("Không mở được trình duyệt: {error}")))?;
    Ok(())
}

/// The saved key for a video job's AI translation, if any.
pub(crate) fn job_key(provider: &str) -> Result<Option<String>, String> {
    saved(&target(provider)?)
}

/// One request to an OpenAI-compatible provider (or a model list), answered by
/// `python -m engine.dubflow.ai`: `{ok, value, model}`, `{ok, models, suggested}`
/// or `{ok: false, code, message}`. The key goes through the environment.
#[tauri::command]
pub async fn ai_ask(request: Value, key: Option<String>) -> Result<Value, String> {
    ask(request, key, keys_closed(), test_endpoint()).await
}

/// `ai_ask` with the closed mode given: while keys are closed to this run no provider process is started, also
/// for a key the caller hands in, except a keyless call to the run's test endpoint (Issue #960).
async fn ask(request: Value, key: Option<String>, closed: bool, test: Option<String>) -> Result<Value, String> {
    let provider = request.get("provider").and_then(Value::as_str).unwrap_or_default().to_owned();
    if !PROVIDERS.contains(&provider.as_str()) {
        return Err(fail("Nhà cung cấp AI không hợp lệ"));
    }
    if !matches!(request.get("action").and_then(Value::as_str), Some("ask" | "models")) {
        return Err(fail("Yêu cầu AI không hợp lệ"));
    }
    let with_key = key.as_deref().is_some_and(|key| !key.trim().is_empty());
    if closed && !test_call_allowed(test.as_deref(), &provider, request.get("base_url").and_then(Value::as_str), with_key) {
        return Err(fail(CLOSED));
    }
    let key = match key.map(|key| key.trim().to_owned()).filter(|key| !key.is_empty()) {
        Some(key) => Some(checked_key(&key)?),
        None => None,
    };
    let body = serde_json::to_vec(&request).map_err(|error| fail(error.to_string()))?;
    if body.len() > MAX_REQUEST_BYTES {
        return Err(fail("Yêu cầu AI quá lớn"));
    }
    let root = version_root()?;
    let mut command = Command::new(root.join("runtime").join("python.exe"));
    command.current_dir(root.join("app")).args(["-B", "-m", "engine.dubflow.ai"])
        .env("PYTHONUTF8", "1").env("PYTHONNOUSERSITE", "1");
    if let Some(key) = &key {
        command.env(JOB_KEY_ENV, key);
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
    .map_err(|error| fail(format!("Không chạy được bộ gọi AI: {error}")))?;
    let text = String::from_utf8_lossy(&output.stdout);
    serde_json::from_str::<Value>(text.lines().last().unwrap_or_default())
        .ok().filter(Value::is_object)
        .ok_or_else(|| fail("Bộ gọi AI không trả về dữ liệu"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_run_beside_the_installed_app_can_close_the_saved_keys() {
        assert!(!closed_by(None));
        assert!(!closed_by(Some("")));
        assert!(!closed_by(Some(" 0 ")));
        assert!(closed_by(Some("1")));
        assert!(closed_by(Some("sandbox")));
    }

    // A stand-in for Credential Manager that counts every call (per test thread): the real user's entries are
    // never read, written or deleted here, and no real key is used.
    thread_local! {
        static CALLS: std::cell::RefCell<Vec<String>> = const { std::cell::RefCell::new(Vec::new()) };
    }

    fn calls() -> Vec<String> {
        CALLS.with(|calls| calls.borrow().clone())
    }

    const STAND_IN: Store = Store {
        read: |target| {
            CALLS.with(|calls| calls.borrow_mut().push(format!("read {target}")));
            Ok(Some("stand-in-key-not-real-0042".to_owned()))
        },
        write: |target, _| {
            CALLS.with(|calls| calls.borrow_mut().push(format!("write {target}")));
            Ok(())
        },
        delete: |target| {
            CALLS.with(|calls| calls.borrow_mut().push(format!("delete {target}")));
            Ok(())
        },
    };

    // A stand-in that keeps what is written (per test thread), for the lists of voice keys.
    thread_local! {
        static KEPT: std::cell::RefCell<std::collections::BTreeMap<String, String>> = const { std::cell::RefCell::new(std::collections::BTreeMap::new()) };
    }

    const KEEPING: Store = Store {
        read: |target| Ok(KEPT.with(|kept| kept.borrow().get(target).cloned())),
        write: |target, key| {
            KEPT.with(|kept| kept.borrow_mut().insert(target.to_owned(), key.to_owned()));
            Ok(())
        },
        delete: |target| {
            KEPT.with(|kept| kept.borrow_mut().remove(target));
            Ok(())
        },
    };

    fn kept() -> Vec<(String, String)> {
        KEPT.with(|kept| kept.borrow().iter().map(|(target, key)| (target.clone(), key.clone())).collect())
    }

    #[test]
    fn a_voice_service_keeps_several_keys_in_order() {
        // #1042: the first key stays where a single key always was; the list stays without gaps.
        let names = |keys: Vec<String>| keys;
        assert_eq!(names(voice_key_add_in(false, &KEEPING, "vibi", "stand-in-key-not-real-0001").unwrap()), ["…0001"]);
        voice_key_add_in(false, &KEEPING, "vibi", "stand-in-key-not-real-0002").unwrap();
        assert_eq!(voice_key_add_in(false, &KEEPING, "vibi", " stand-in-key-not-real-0003 ").unwrap(), ["…0001", "…0002", "…0003"]);
        assert!(voice_key_add_in(false, &KEEPING, "vibi", "stand-in-key-not-real-0002").unwrap_err().contains("đã có"));
        assert_eq!(kept().iter().map(|(target, _)| target.as_str()).collect::<Vec<_>>(),
                   ["DubFlow/ai-key/vibi", "DubFlow/ai-key/vibi/2", "DubFlow/ai-key/vibi/3"]);
        assert_eq!(voice_keys_in(false, &KEEPING, "vibi").unwrap().len(), 3);
        assert!(voice_keys_in(false, &KEEPING, "elevenlabs").unwrap().is_empty(), "each service its own list");
        assert_eq!(voice_key_promote_in(false, &KEEPING, "vibi", 2).unwrap(), ["…0003", "…0001", "…0002"]);
        assert_eq!(voice_key_remove_in(false, &KEEPING, "vibi", 1).unwrap(), ["…0003", "…0002"]);
        assert_eq!(kept().len(), 2, "no slot is left behind");
        // The old single-key delete takes out the first and moves the others up.
        delete_in(false, &KEEPING, "vibi").unwrap();
        assert_eq!(voice_keys_in(false, &KEEPING, "vibi").unwrap(), ["stand-in-key-not-real-0002"]);
        assert!(voice_key_remove_in(false, &KEEPING, "vibi", 5).is_err());
        assert!(slot_target("claude", 1).is_err(), "AI chat keys stay single");
        for index in 0..MAX_VOICE_KEYS - 1 {
            voice_key_add_in(false, &KEEPING, "vibi", &format!("stand-in-key-not-real-1{index:03}")).unwrap();
        }
        assert!(voice_key_add_in(false, &KEEPING, "vibi", "stand-in-key-not-real-9999").unwrap_err().contains("Tối đa"));
        // Closed: nothing is read, added or removed.
        assert!(voice_keys_in(true, &KEEPING, "vibi").unwrap().is_empty());
        assert!(voice_key_add_in(true, &KEEPING, "vibi", "stand-in-key-not-real-0005").unwrap_err().contains(NO_SAVED_KEYS_ENV));
        assert!(voice_key_remove_in(true, &KEEPING, "vibi", 0).unwrap_err().contains(NO_SAVED_KEYS_ENV));
        assert!(voice_key_promote_in(true, &KEEPING, "vibi", 1).unwrap_err().contains(NO_SAVED_KEYS_ENV));
    }

    #[test]
    fn closed_keys_are_never_asked_for_saved_or_removed() {
        // closed: every provider reads as "no key saved" and the store is not called once
        assert_eq!(saved_in(true, &STAND_IN, "DubFlow/ai-key/claude").unwrap(), None);
        let status = status_in(true, None, &STAND_IN).unwrap();
        assert!(PROVIDERS.iter().chain(VOICE_PROVIDERS.iter()).all(|provider| status[*provider].is_null()));
        assert_eq!(status["keysClosed"], json!(true));
        let refused = set_in(true, &STAND_IN, "claude", "stand-in-key-not-real-0042").unwrap_err();
        assert!(refused.contains(NO_SAVED_KEYS_ENV), "{refused}");
        assert!(delete_in(true, &STAND_IN, "claude").unwrap_err().contains(NO_SAVED_KEYS_ENV));
        assert!(calls().is_empty(), "the store was touched while closed: {:?}", calls());
        // open: the same calls reach the store (so the test above proves the guard, not a broken stand-in)
        assert_eq!(saved_in(false, &STAND_IN, "DubFlow/ai-key/claude").unwrap().as_deref(), Some("stand-in-key-not-real-0042"));
        assert_eq!(status_in(false, None, &STAND_IN).unwrap()["gemini"], "…0042");
        assert_eq!(status_in(false, None, &STAND_IN).unwrap()["keysClosed"], json!(false));
        assert_eq!(set_in(false, &STAND_IN, "claude", "stand-in-key-not-real-0042").unwrap(), "…0042");
        // A voice service's key goes through its list (a_voice_service_keeps_several_keys_in_order, #1042); an AI key is
        // deleted where it is.
        delete_in(false, &STAND_IN, "gemini").unwrap();
        let seen = calls();
        assert_eq!(seen.first().map(String::as_str), Some("read DubFlow/ai-key/claude"));
        assert!(seen.contains(&"write DubFlow/ai-key/claude".to_owned()) && seen.contains(&"delete DubFlow/ai-key/gemini".to_owned()));
    }

    #[test]
    fn closed_keys_drop_a_key_inherited_from_the_launch_environment() {
        // the only test that touches these two variables; the values are not keys
        std::env::set_var(JOB_KEY_ENV, "inherited-not-a-key-0001");
        std::env::set_var(crate::vibi::KEY_ENV, "inherited-not-a-key-0002");
        std::env::set_var(crate::vibi::ELEVENLABS_KEY_ENV, "inherited-not-a-key-0003");
        drop_inherited_keys_if(false);
        assert!(std::env::var_os(JOB_KEY_ENV).is_some() && std::env::var_os(crate::vibi::KEY_ENV).is_some());
        assert!(std::env::var_os(crate::vibi::ELEVENLABS_KEY_ENV).is_some());
        drop_inherited_keys_if(true);
        assert!(std::env::var_os(JOB_KEY_ENV).is_none() && std::env::var_os(crate::vibi::KEY_ENV).is_none());
        assert!(std::env::var_os(crate::vibi::ELEVENLABS_KEY_ENV).is_none());
    }

    #[test]
    fn closed_keys_start_no_provider_call_even_with_a_key_handed_in() {
        let request = json!({"provider": "deepseek", "action": "ask", "messages": []});
        let refused = tauri::async_runtime::block_on(ask(request.clone(), Some("stand-in-key-not-real-0042".to_owned()), true, None))
            .unwrap_err();
        assert!(refused.contains(NO_SAVED_KEYS_ENV), "{refused}");
        let models = json!({"provider": "openai", "action": "models"});
        assert!(tauri::async_runtime::block_on(ask(models, None, true, None)).unwrap_err().contains(NO_SAVED_KEYS_ENV));
        // the request checks still come first: a bad request is named as such
        let bad = tauri::async_runtime::block_on(ask(json!({"provider": "nobody", "action": "ask"}), None, true, None)).unwrap_err();
        assert!(!bad.contains(NO_SAVED_KEYS_ENV), "{bad}");
    }

    #[test]
    fn a_closed_run_reaches_only_its_keyless_loopback_test_endpoint() {
        // Issue #960: the variable is read only while keys are closed, and only a plain http loopback address counts.
        let mock = "http://127.0.0.1:8765/v1";
        assert_eq!(test_endpoint_from(true, Some(" http://127.0.0.1:8765/v1/ ")).as_deref(), Some(mock));
        assert_eq!(test_endpoint_from(true, Some("http://[::1]:8765/v1")).as_deref(), Some("http://[::1]:8765/v1"));
        assert_eq!(test_endpoint_from(false, Some(mock)), None);
        for refused in [None, Some(""), Some("http://localhost:8765/v1"), Some("https://127.0.0.1:8765/v1"), Some("http://127.0.0.1/v1"),
            Some("http://127.0.0.1:0/v1"), Some("http://127.0.0.1:99999/v1"), Some("http://127.0.0.1:8765@api.openai.com/v1"),
            Some("http://user@127.0.0.1:8765/v1"), Some("http://127.0.0.1:8765/v1?x=1"), Some("http://127.0.0.10:8765/v1"),
            Some("http://127.0.0.1.example.com:8765/v1"), Some("http://10.0.0.5:8765/v1"), Some("http://api.deepseek.com/v1"),
            Some("http://127.0.0.1:8765 /v1"), Some("http://127.0.0.1:8765\\v1")] {
            assert_eq!(test_endpoint_from(true, refused), None, "{refused:?}");
        }
        // the status names it only while closed
        let status = status_in(true, Some(mock), &STAND_IN).unwrap();
        assert_eq!(status["testEndpoint"], json!(mock));
        assert!(PROVIDERS.iter().all(|provider| status[*provider].is_null()));
        assert_eq!(status_in(false, Some(mock), &STAND_IN).unwrap()["testEndpoint"], Value::Null);
        assert_eq!(status_in(true, None, &STAND_IN).unwrap()["testEndpoint"], Value::Null);
        // a call: only custom, only at exactly that address, only without a key
        assert!(test_call_allowed(Some(mock), "custom", Some("http://127.0.0.1:8765/v1/"), false));
        assert!(!test_call_allowed(None, "custom", Some(mock), false));
        assert!(!test_call_allowed(Some(mock), "custom", Some(mock), true));
        assert!(!test_call_allowed(Some(mock), "openai", Some(mock), false));
        assert!(!test_call_allowed(Some(mock), "custom", Some("http://127.0.0.1:8766/v1"), false));
        assert!(!test_call_allowed(Some(mock), "custom", None, false));
        let to_mock = json!({"provider": "custom", "action": "models", "base_url": mock, "model": "mock"});
        let ask_with = |request: &Value, key: Option<&str>, test: Option<&str>| tauri::async_runtime::block_on(
            ask(request.clone(), key.map(str::to_owned), true, test.map(str::to_owned)));
        // allowed: it goes past the closed check (and then fails here only because no DubFlow runtime is installed)
        if let Err(error) = ask_with(&to_mock, None, Some(mock)) {
            assert!(!error.contains(NO_SAVED_KEYS_ENV), "{error}");
        }
        for (request, key, test) in [
            (to_mock.clone(), None, None),
            (to_mock.clone(), Some("stand-in-key-not-real-0042"), Some(mock)),
            (json!({"provider": "custom", "action": "ask", "base_url": "http://127.0.0.1:11434/v1"}), None, Some(mock)),
            (json!({"provider": "deepseek", "action": "ask", "base_url": mock}), None, Some(mock)),
        ] {
            assert!(ask_with(&request, key, test).unwrap_err().contains(NO_SAVED_KEYS_ENV), "{request} {key:?} {test:?}");
        }
    }

    #[test]
    fn only_known_providers_and_well_formed_keys_are_accepted() {
        assert_eq!(target("gemini").unwrap(), "DubFlow/ai-key/gemini");
        assert_eq!(target("deepseek").unwrap(), "DubFlow/ai-key/deepseek");
        assert!(target("unknown").is_err());
        assert!(target("../claude").is_err());
        assert_eq!(target("vibi").unwrap(), "DubFlow/ai-key/vibi");
        assert_eq!(target("elevenlabs").unwrap(), "DubFlow/ai-key/elevenlabs");
        assert_eq!(checked_key("  sk-ant-api03-abcdef \n").unwrap(), "sk-ant-api03-abcdef");
        assert!(checked_key("short").is_err());
        assert!(checked_key("has a space inside").is_err());
        assert!(checked_key("khóa-có-dấu-123").is_err());
        assert!(checked_key(&"a".repeat(MAX_KEY_CHARS + 1)).is_err());
        assert_eq!(masked("AIzaSyExample1234"), "…1234");
    }

    #[test]
    fn key_pages_are_fixed_https_pages_of_known_providers() {
        assert_eq!(key_page("gemini"), Some("https://aistudio.google.com/apikey"));
        assert_eq!(key_page("custom"), None);
        assert_eq!(key_page("https://example.com"), None);
        assert_eq!(key_page("vibi"), Some("https://vibi.pro/docs"));
        assert_eq!(key_page("elevenlabs"), Some("https://elevenlabs.io/app/settings/api-keys"));
        for provider in PROVIDERS.iter().filter(|id| **id != "custom") {
            assert!(key_page(provider).is_some_and(|url| url.starts_with("https://")), "{provider}");
        }
    }

    /// Writes to this user's Credential Manager under a test-only name and removes it.
    #[cfg(windows)]
    #[test]
    fn a_key_round_trips_through_credential_manager() {
        let name = format!("DubFlow/ai-key-test/{}", std::process::id());
        store::delete(&name).unwrap();
        assert_eq!(store::read(&name).unwrap(), None);
        store::write(&name, "test-key-not-real-1234").unwrap();
        assert_eq!(store::read(&name).unwrap().as_deref(), Some("test-key-not-real-1234"));
        store::write(&name, "test-key-not-real-5678").unwrap();
        assert_eq!(store::read(&name).unwrap().as_deref(), Some("test-key-not-real-5678"));
        store::delete(&name).unwrap();
        assert_eq!(store::read(&name).unwrap(), None);
        store::delete(&name).unwrap();
    }
}
