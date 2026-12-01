//! Settings profiles, one per project or channel (ADR-0061, Issue #1044).
//!
//! `<data root>\control\profiles\` holds `index.json` (`{schema_version, active, order}`) and one
//! `p-<8 hex>.json` per profile: its name, note, revision and `settings`, the webview's local-storage
//! strings for the channel's choices (the keys listed in `features/profiles/keys.ts`). The webview works on
//! the active profile and saves it here; DubFlow's MCP server (`engine/dubflow/mcp/profiles.py`) reads and
//! writes the same files. Every write is a `.partial` file renamed over the old one, and a save is refused
//! when the profile moved past the revision it was based on. A deleted profile goes to `deleted\`.

use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use crate::fail;

pub(crate) const SCHEMA_VERSION: u32 = 1;
pub(crate) const MAX_PROFILES: usize = 50;
const MAX_NAME: usize = 60;
/// A note is the project's own working memory (how this channel is made), as long as it needs to be: only a
/// technical cap of 1 MiB of text, a few hundred pages.
pub(crate) const MAX_NOTE: usize = 1024 * 1024;
const MAX_KEYS: usize = 64;
const MAX_KEY: usize = 88;
const MAX_VALUE: usize = 256 * 1024;
const MAX_SETTINGS: usize = 2 * 1024 * 1024;
/// Settings (2 MiB), the note (1 MiB) and JSON's escapes; a write that would not fit is refused, so every
/// profile on disk can be read back.
const MAX_FILE: u64 = 5 * 1024 * 1024;
/// The profile made from the settings already on this computer, the first time profiles are used.
pub(crate) const FIRST_NAME: &str = "Hồ sơ chính";

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub(crate) struct Profile {
    pub schema_version: u32,
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub note: String,
    /// Unix milliseconds.
    pub created_at: u64,
    pub updated_at: u64,
    pub revision: u64,
    /// "app" or "mcp": who saved this revision.
    #[serde(default)]
    pub updated_by: String,
    #[serde(default)]
    pub settings: BTreeMap<String, String>,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
struct Index {
    schema_version: u32,
    active: String,
    #[serde(default)]
    order: Vec<String>,
}

fn now_ms() -> u64 {
    SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |time| time.as_millis() as u64)
}

pub(crate) fn valid_profile_id(id: &str) -> bool {
    id.len() == 10 && id.starts_with("p-") && id[2..].bytes().all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
}

fn new_id(dir: &Path) -> String {
    static NEXT: AtomicU64 = AtomicU64::new(0);
    loop {
        let seed = format!("{}:{}:{}", now_ms(), std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed));
        let digest = Sha256::digest(seed.as_bytes());
        let id = format!("p-{}", digest.iter().take(4).map(|byte| format!("{byte:02x}")).collect::<String>());
        if !dir.join(format!("{id}.json")).exists() {
            return id;
        }
    }
}

fn valid_key(key: &str) -> bool {
    key.len() <= MAX_KEY
        && key.strip_prefix("dubflow.").is_some_and(|rest| !rest.is_empty() && rest.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte)))
}

pub(crate) fn check_settings(settings: &BTreeMap<String, String>) -> Result<(), String> {
    if settings.len() > MAX_KEYS {
        return Err(fail(format!("Hồ sơ có tối đa {MAX_KEYS} mục cài đặt")));
    }
    let mut total = 0;
    for (key, value) in settings {
        if !valid_key(key) {
            return Err(fail(format!("Mục cài đặt không hợp lệ: {}", key.chars().take(60).collect::<String>())));
        }
        if value.len() > MAX_VALUE {
            return Err(fail(format!("Mục {key} quá lớn (tối đa 256 KiB)")));
        }
        total += key.len() + value.len();
    }
    if total > MAX_SETTINGS {
        return Err(fail("Cài đặt của hồ sơ quá lớn (tối đa 2 MiB)"));
    }
    Ok(())
}

/// A trimmed name of 1–60 characters, without control characters.
pub(crate) fn clean_name(name: &str) -> Result<String, String> {
    let name = name.split_whitespace().collect::<Vec<_>>().join(" ");
    if name.is_empty() || name.chars().count() > MAX_NAME || name.chars().any(char::is_control) {
        return Err(fail("Tên hồ sơ cần 1–60 ký tự"));
    }
    Ok(name)
}

/// A note of many lines (Windows line ends become `\n`; tabs are kept), up to `MAX_NOTE` bytes.
pub(crate) fn clean_note(note: Option<&str>) -> Result<String, String> {
    let note = note.unwrap_or_default().replace("\r\n", "\n").trim().to_string();
    if note.len() > MAX_NOTE {
        return Err(fail("Ghi chú quá dài (tối đa 1 MiB, khoảng vài trăm trang)"));
    }
    if note.chars().any(|ch| ch.is_control() && ch != '\n' && ch != '\t') {
        return Err(fail("Ghi chú có ký tự điều khiển không hợp lệ"));
    }
    Ok(note)
}

fn write_atomic(path: &Path, value: &impl Serialize) -> Result<(), String> {
    let bytes = serde_json::to_vec_pretty(value).map_err(|_| fail("Không ghi được hồ sơ"))?;
    if bytes.len() as u64 > MAX_FILE {
        return Err(fail("Hồ sơ quá lớn để lưu (cài đặt và ghi chú tối đa 5 MiB)"));
    }
    let partial = path.with_extension("json.partial");
    fs::write(&partial, bytes).and_then(|()| fs::rename(&partial, path)).map_err(|error| {
        let _ = fs::remove_file(&partial);
        fail(format!("Không ghi được hồ sơ: {error}"))
    })
}

fn read_json<T: for<'de> Deserialize<'de>>(path: &Path) -> Option<T> {
    let size = fs::metadata(path).ok()?.len();
    if size > MAX_FILE {
        return None;
    }
    serde_json::from_slice(&fs::read(path).ok()?).ok()
}

pub(crate) fn read_profile(dir: &Path, id: &str) -> Option<Profile> {
    if !valid_profile_id(id) {
        return None;
    }
    read_json::<Profile>(&dir.join(format!("{id}.json"))).filter(|profile| profile.id == id && profile.schema_version == SCHEMA_VERSION)
}

/// Every readable profile, in the index's order, then any other by creation time.
fn all_profiles(dir: &Path, order: &[String]) -> Vec<Profile> {
    let mut found: Vec<Profile> = fs::read_dir(dir)
        .map(|entries| {
            entries
                .filter_map(Result::ok)
                .filter_map(|entry| entry.file_name().to_str().and_then(|name| name.strip_suffix(".json")).map(str::to_string))
                .filter(|id| valid_profile_id(id))
                .filter_map(|id| read_profile(dir, &id))
                .collect()
        })
        .unwrap_or_default();
    found.sort_by_key(|profile| (order.iter().position(|id| *id == profile.id).unwrap_or(usize::MAX), profile.created_at, profile.id.clone()));
    found.truncate(MAX_PROFILES);
    found
}

/// The index, repaired: its active profile exists (else the first one), and its order lists every profile.
fn state(dir: &Path) -> (Index, Vec<Profile>) {
    let index = read_json::<Index>(&dir.join("index.json")).filter(|index| index.schema_version == SCHEMA_VERSION);
    let order = index.as_ref().map(|index| index.order.clone()).unwrap_or_default();
    let profiles = all_profiles(dir, &order);
    let active = index
        .map(|index| index.active)
        .filter(|active| profiles.iter().any(|profile| profile.id == *active))
        .or_else(|| profiles.first().map(|profile| profile.id.clone()))
        .unwrap_or_default();
    let order = profiles.iter().map(|profile| profile.id.clone()).collect();
    (Index { schema_version: SCHEMA_VERSION, active, order }, profiles)
}

fn summary(profile: &Profile, active: &str) -> Value {
    json!({"id": profile.id, "name": profile.name, "note": profile.note, "created_at": profile.created_at,
           "updated_at": profile.updated_at, "revision": profile.revision, "updated_by": profile.updated_by,
           "keys": profile.settings.len(), "active": profile.id == active})
}

fn full(profile: &Profile, active: &str) -> Value {
    let mut value = summary(profile, active);
    value["settings"] = json!(profile.settings);
    value
}

pub(crate) fn list_in(dir: &Path) -> Value {
    let (index, profiles) = state(dir);
    json!({"active": index.active, "profiles": profiles.iter().map(|profile| summary(profile, &index.active)).collect::<Vec<_>>()})
}

/// The ids of the profile files in `dir`, without reading them.
fn profile_ids(dir: &Path) -> Vec<String> {
    fs::read_dir(dir)
        .map(|entries| {
            entries
                .filter_map(Result::ok)
                .filter_map(|entry| entry.file_name().to_str().and_then(|name| name.strip_suffix(".json")).map(str::to_string))
                .filter(|id| valid_profile_id(id))
                .collect()
        })
        .unwrap_or_default()
}

/// The active profile's id, name and revision: what the app looks at every few seconds. Only the index and the
/// active profile are read (other profiles' notes can be long); anything off falls back to the full, repairing read.
pub(crate) fn state_in(dir: &Path) -> Value {
    if let Some(index) = read_json::<Index>(&dir.join("index.json")).filter(|index| index.schema_version == SCHEMA_VERSION) {
        if let Some(profile) = read_profile(dir, &index.active) {
            let count = profile_ids(dir).len().min(MAX_PROFILES);
            return json!({"active": profile.id, "name": profile.name, "revision": profile.revision, "count": count});
        }
    }
    let (index, profiles) = state(dir);
    match profiles.iter().find(|profile| profile.id == index.active) {
        Some(profile) => json!({"active": profile.id, "name": profile.name, "revision": profile.revision, "count": profiles.len()}),
        None => json!({"active": Value::Null, "name": Value::Null, "revision": 0, "count": 0}),
    }
}

fn new_profile(dir: &Path, name: String, note: String, settings: BTreeMap<String, String>, by: &str) -> Profile {
    let now = now_ms();
    Profile { schema_version: SCHEMA_VERSION, id: new_id(dir), name, note, created_at: now, updated_at: now, revision: 1, updated_by: by.into(), settings }
}

/// The active profile, made from `local` (this computer's current settings) when there is none yet. `adopt`: this
/// webview never applied a profile, so when an agent already made some, `local` is kept beside them as its own profile.
pub(crate) fn boot_in(dir: &Path, local: BTreeMap<String, String>, adopt: bool) -> Result<Value, String> {
    fs::create_dir_all(dir).map_err(|error| fail(format!("Không tạo được thư mục hồ sơ: {error}")))?;
    let (mut index, profiles) = state(dir);
    let local: BTreeMap<String, String> = local.into_iter().filter(|(key, value)| valid_key(key) && value.len() <= MAX_VALUE).take(MAX_KEYS).collect();
    check_settings(&local)?;
    let active = match profiles.iter().find(|profile| profile.id == index.active) {
        Some(profile) => {
            if adopt && !local.is_empty() && profiles.len() < MAX_PROFILES && !profiles.iter().any(|other| other.settings == local) {
                let name = (1..)
                    .map(|n| if n == 1 { FIRST_NAME.to_string() } else { format!("{FIRST_NAME} {n}") })
                    .find(|name| !name_taken(&profiles, name, None))
                    .unwrap_or_else(|| FIRST_NAME.into());
                let kept = new_profile(dir, name, "Cài đặt có sẵn trên máy này".into(), local, "app");
                write_atomic(&dir.join(format!("{}.json", kept.id)), &kept)?;
                index.order.push(kept.id.clone());
            }
            profile.clone()
        }
        None => {
            let profile = new_profile(dir, FIRST_NAME.into(), String::new(), local, "app");
            write_atomic(&dir.join(format!("{}.json", profile.id)), &profile)?;
            index.order.insert(0, profile.id.clone());
            profile
        }
    };
    if index.active != active.id || read_json::<Index>(&dir.join("index.json")).as_ref() != Some(&index) {
        index.active = active.id.clone();
        write_atomic(&dir.join("index.json"), &index)?;
    }
    Ok(full(&active, &index.active))
}

pub(crate) fn read_in(dir: &Path, id: &str) -> Result<Value, String> {
    let (index, _) = state(dir);
    read_profile(dir, id).map(|profile| full(&profile, &index.active)).ok_or_else(|| fail("Không tìm thấy hồ sơ này"))
}

/// Saves `settings` when the profile is still at `base_revision`; otherwise answers with the profile as it is now.
pub(crate) fn save_in(dir: &Path, id: &str, settings: BTreeMap<String, String>, base_revision: u64, by: &str) -> Result<Value, String> {
    check_settings(&settings)?;
    let (index, _) = state(dir);
    let mut profile = read_profile(dir, id).ok_or_else(|| fail("Không tìm thấy hồ sơ này"))?;
    if profile.revision != base_revision {
        return Ok(json!({"saved": false, "profile": full(&profile, &index.active)}));
    }
    if profile.settings == settings {
        return Ok(json!({"saved": true, "revision": profile.revision}));
    }
    profile.settings = settings;
    profile.revision += 1;
    profile.updated_at = now_ms();
    profile.updated_by = by.into();
    write_atomic(&dir.join(format!("{id}.json")), &profile)?;
    Ok(json!({"saved": true, "revision": profile.revision}))
}

fn name_taken(profiles: &[Profile], name: &str, except: Option<&str>) -> bool {
    let wanted = name.to_lowercase();
    profiles.iter().any(|profile| Some(profile.id.as_str()) != except && profile.name.to_lowercase() == wanted)
}

/// A new profile: `copy_from`'s settings, else `settings`, else none (every choice at its default).
pub(crate) fn create_in(dir: &Path, name: &str, note: Option<&str>, copy_from: Option<&str>, settings: Option<BTreeMap<String, String>>, by: &str) -> Result<Value, String> {
    fs::create_dir_all(dir).map_err(|error| fail(format!("Không tạo được thư mục hồ sơ: {error}")))?;
    let name = clean_name(name)?;
    let note = clean_note(note)?;
    let (mut index, profiles) = state(dir);
    if profiles.len() >= MAX_PROFILES {
        return Err(fail(format!("Tối đa {MAX_PROFILES} hồ sơ")));
    }
    if name_taken(&profiles, &name, None) {
        return Err(fail("Đã có hồ sơ cùng tên"));
    }
    let settings = match copy_from {
        Some(source) => read_profile(dir, source).ok_or_else(|| fail("Không tìm thấy hồ sơ để sao chép"))?.settings,
        None => settings.unwrap_or_default(),
    };
    check_settings(&settings)?;
    let profile = new_profile(dir, name, note, settings, by);
    write_atomic(&dir.join(format!("{}.json", profile.id)), &profile)?;
    index.order.push(profile.id.clone());
    if index.active.is_empty() {
        index.active = profile.id.clone();
    }
    write_atomic(&dir.join("index.json"), &index)?;
    Ok(full(&profile, &index.active))
}

pub(crate) fn rename_in(dir: &Path, id: &str, name: &str, note: Option<&str>, by: &str) -> Result<Value, String> {
    let name = clean_name(name)?;
    let (index, profiles) = state(dir);
    let mut profile = read_profile(dir, id).ok_or_else(|| fail("Không tìm thấy hồ sơ này"))?;
    if name_taken(&profiles, &name, Some(id)) {
        return Err(fail("Đã có hồ sơ cùng tên"));
    }
    profile.name = name;
    if note.is_some() {
        profile.note = clean_note(note)?;
    }
    profile.updated_at = now_ms();
    profile.updated_by = by.into();
    write_atomic(&dir.join(format!("{id}.json")), &profile)?;
    Ok(summary(&profile, &index.active))
}

pub(crate) fn activate_in(dir: &Path, id: &str) -> Result<Value, String> {
    let (mut index, _) = state(dir);
    let profile = read_profile(dir, id).ok_or_else(|| fail("Không tìm thấy hồ sơ này"))?;
    index.active = profile.id.clone();
    write_atomic(&dir.join("index.json"), &index)?;
    Ok(full(&profile, &index.active))
}

/// Moves a profile to `deleted\` (never the active one, never the last one).
pub(crate) fn delete_in(dir: &Path, id: &str) -> Result<(), String> {
    let (mut index, profiles) = state(dir);
    if read_profile(dir, id).is_none() {
        return Err(fail("Không tìm thấy hồ sơ này"));
    }
    if index.active == id {
        return Err(fail("Không xóa được hồ sơ đang dùng; hãy chuyển sang hồ sơ khác trước"));
    }
    if profiles.len() <= 1 {
        return Err(fail("Cần giữ lại ít nhất một hồ sơ"));
    }
    let deleted = dir.join("deleted");
    fs::create_dir_all(&deleted).map_err(|error| fail(format!("Không xóa được hồ sơ: {error}")))?;
    fs::rename(dir.join(format!("{id}.json")), deleted.join(format!("{id}-{}.json", now_ms())))
        .map_err(|error| fail(format!("Không xóa được hồ sơ: {error}")))?;
    index.order.retain(|other| other != id);
    write_atomic(&dir.join("index.json"), &index)
}

pub(crate) fn profiles_dir() -> Result<PathBuf, String> {
    Ok(crate::control_root()?.join("control").join("profiles"))
}

#[tauri::command]
pub fn profiles_list() -> Result<Value, String> {
    Ok(list_in(&profiles_dir()?))
}

#[tauri::command]
pub fn profiles_state() -> Result<Value, String> {
    Ok(state_in(&profiles_dir()?))
}

#[tauri::command]
pub fn profiles_boot(local: BTreeMap<String, String>, adopt: Option<bool>) -> Result<Value, String> {
    boot_in(&profiles_dir()?, local, adopt.unwrap_or(false))
}

#[tauri::command]
pub fn profile_read(id: String) -> Result<Value, String> {
    read_in(&profiles_dir()?, &id)
}

#[tauri::command]
pub fn profile_save(id: String, settings: BTreeMap<String, String>, base_revision: u64) -> Result<Value, String> {
    save_in(&profiles_dir()?, &id, settings, base_revision, "app")
}

#[tauri::command]
pub fn profile_create(name: String, note: Option<String>, copy_from: Option<String>, settings: Option<BTreeMap<String, String>>) -> Result<Value, String> {
    create_in(&profiles_dir()?, &name, note.as_deref(), copy_from.as_deref(), settings, "app")
}

#[tauri::command]
pub fn profile_rename(id: String, name: String, note: Option<String>) -> Result<Value, String> {
    rename_in(&profiles_dir()?, &id, &name, note.as_deref(), "app")
}

#[tauri::command]
pub fn profile_activate(id: String) -> Result<Value, String> {
    activate_in(&profiles_dir()?, &id)
}

#[tauri::command]
pub fn profile_delete(id: String) -> Result<(), String> {
    delete_in(&profiles_dir()?, &id)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn dir(name: &str) -> PathBuf {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        let dir = std::env::temp_dir().join(format!("dubflow-profiles-{name}-{}-{}", std::process::id(), NEXT.fetch_add(1, Ordering::Relaxed)));
        let _ = fs::remove_dir_all(&dir);
        dir
    }

    fn settings(pairs: &[(&str, &str)]) -> BTreeMap<String, String> {
        pairs.iter().map(|(key, value)| (key.to_string(), value.to_string())).collect()
    }

    #[test]
    fn boot_turns_the_current_settings_into_the_first_profile_once() {
        let dir = dir("boot");
        let first = boot_in(&dir, settings(&[("dubflow.accent.v1", "teal"), ("other", "x")]), true).unwrap();
        assert_eq!(first["name"], FIRST_NAME);
        assert_eq!(first["active"], true);
        assert_eq!(first["settings"], json!({"dubflow.accent.v1": "teal"}), "only dubflow.* keys");
        let again = boot_in(&dir, settings(&[("dubflow.accent.v1", "red")]), false).unwrap();
        assert_eq!(again["id"], first["id"], "an existing profile is never replaced");
        assert_eq!(again["settings"]["dubflow.accent.v1"], "teal");
        assert_eq!(list_in(&dir)["profiles"].as_array().unwrap().len(), 1);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn save_is_refused_after_another_writer_moved_the_profile_on() {
        let dir = dir("save");
        let first = boot_in(&dir, BTreeMap::new(), false).unwrap();
        let id = first["id"].as_str().unwrap();
        let saved = save_in(&dir, id, settings(&[("dubflow.autoStart.v1", "1")]), 1, "app").unwrap();
        assert_eq!(saved, json!({"saved": true, "revision": 2}));
        let stale = save_in(&dir, id, settings(&[("dubflow.autoStart.v1", "0")]), 1, "mcp").unwrap();
        assert_eq!(stale["saved"], false);
        assert_eq!(stale["profile"]["revision"], 2);
        assert_eq!(stale["profile"]["settings"]["dubflow.autoStart.v1"], "1");
        assert_eq!(save_in(&dir, id, settings(&[("dubflow.autoStart.v1", "1")]), 2, "app").unwrap()["revision"], 2, "no change, no new revision");
        assert!(save_in(&dir, id, settings(&[("bad key", "1")]), 2, "app").is_err());
        assert!(save_in(&dir, id, settings(&[("dubflow.x", &"a".repeat(MAX_VALUE + 1))]), 2, "app").is_err());
        assert_eq!(state_in(&dir)["revision"], 2);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn create_copy_rename_activate_and_delete() {
        let dir = dir("manage");
        let main = boot_in(&dir, settings(&[("dubflow.outputRoot.v1", "D:\\Out")]), false).unwrap();
        let main_id = main["id"].as_str().unwrap().to_string();
        let copy = create_in(&dir, "  Kênh   Du lịch ", Some("Phim 16:9"), Some(&main_id), None, "app").unwrap();
        assert_eq!(copy["name"], "Kênh Du lịch");
        assert_eq!(copy["settings"]["dubflow.outputRoot.v1"], "D:\\Out");
        assert_eq!(copy["active"], false);
        let blank = create_in(&dir, "Trống", None, None, None, "mcp").unwrap();
        assert_eq!(blank["settings"], json!({}));
        assert!(create_in(&dir, "kênh du LỊCH", None, None, None, "app").is_err(), "names are unique regardless of case");
        assert!(create_in(&dir, "", None, None, None, "app").is_err());
        let copy_id = copy["id"].as_str().unwrap();
        assert_eq!(rename_in(&dir, copy_id, "Kênh Ẩm thực", None, "app").unwrap()["note"], "Phim 16:9", "the note stays");
        assert!(rename_in(&dir, copy_id, "Trống", None, "app").is_err());
        assert_eq!(activate_in(&dir, copy_id).unwrap()["active"], true);
        assert!(delete_in(&dir, copy_id).is_err(), "the active profile stays");
        delete_in(&dir, &main_id).unwrap();
        assert!(read_in(&dir, &main_id).is_err());
        assert_eq!(fs::read_dir(dir.join("deleted")).unwrap().count(), 1, "kept in deleted\\");
        let listed = list_in(&dir);
        assert_eq!(listed["active"], copy_id);
        assert_eq!(listed["profiles"].as_array().unwrap().iter().map(|profile| profile["name"].as_str().unwrap()).collect::<Vec<_>>(), ["Kênh Ẩm thực", "Trống"]);
        let blank_id = blank["id"].as_str().unwrap();
        activate_in(&dir, blank_id).unwrap();
        delete_in(&dir, copy_id).unwrap();
        assert!(delete_in(&dir, blank_id).is_err(), "the last profile stays");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn settings_from_before_profiles_are_kept_beside_an_agents_profiles() {
        let dir = dir("adopt");
        let agent = create_in(&dir, "Kênh của Agent", None, None, Some(settings(&[("dubflow.accent.v1", "red")])), "mcp").unwrap();
        let active = boot_in(&dir, settings(&[("dubflow.accent.v1", "teal")]), true).unwrap();
        assert_eq!(active["id"], agent["id"], "the agent's active profile stays active");
        let listed = list_in(&dir);
        let names: Vec<&str> = listed["profiles"].as_array().unwrap().iter().map(|profile| profile["name"].as_str().unwrap()).collect();
        assert_eq!(names, ["Kênh của Agent", FIRST_NAME]);
        boot_in(&dir, settings(&[("dubflow.accent.v1", "teal")]), true).unwrap();
        assert_eq!(list_in(&dir)["profiles"].as_array().unwrap().len(), 2, "kept once");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_note_is_the_projects_memory_with_no_small_limit() {
        let dir = dir("note");
        let first = boot_in(&dir, BTreeMap::new(), false).unwrap();
        let id = first["id"].as_str().unwrap();
        // Many pages of how this channel is made: lines, tabs, Vietnamese, Windows line ends.
        let pages = "Bước 1:\tcắt cảnh mở đầu 3 giây, giọng nữ miền Bắc, phụ đề vàng viền đen.\r\n".repeat(4000);
        let renamed = rename_in(&dir, id, FIRST_NAME, Some(&pages), "app").unwrap();
        let note = renamed["note"].as_str().unwrap().to_string();
        assert!(note.chars().count() > 200_000, "far past the old 300 characters");
        assert!(note.contains('\t') && !note.contains('\r'), "tabs kept, line ends become \\n");
        assert_eq!(read_in(&dir, id).unwrap()["note"], note.as_str(), "read back whole");
        assert_eq!(list_in(&dir)["profiles"][0]["note"], note.as_str());
        assert_eq!(state_in(&dir), json!({"active": id, "name": FIRST_NAME, "revision": 1, "count": 1}), "a note is not a settings revision");
        assert!(rename_in(&dir, id, FIRST_NAME, Some(&"x".repeat(MAX_NOTE + 1)), "app").is_err(), "1 MiB is the cap");
        assert!(create_in(&dir, "Kênh B", Some("a\u{0}b"), None, None, "app").is_err(), "no control characters");
        // The largest settings beside the largest note still fit one file, and read back.
        let big: BTreeMap<String, String> = (0..7).map(|n| (format!("dubflow.big{n}"), "\"x\"".repeat(MAX_VALUE / 3))).collect();
        let full = create_in(&dir, "Kênh lớn", Some(&"ê".repeat(MAX_NOTE / 2)), None, Some(big), "app").unwrap();
        assert_eq!(read_in(&dir, full["id"].as_str().unwrap()).unwrap()["note"].as_str().unwrap().len(), MAX_NOTE);
        assert_eq!(state_in(&dir)["count"], 2);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn the_poll_reads_the_active_profile_without_the_others() {
        let dir = dir("poll");
        let first = boot_in(&dir, BTreeMap::new(), false).unwrap();
        // Another profile's file that cannot be read does not matter to the poll.
        fs::write(dir.join("p-0000abcd.json"), b"[1]").unwrap();
        assert_eq!(state_in(&dir)["active"], first["id"]);
        // An index whose active profile is gone falls back to the repairing read.
        fs::write(dir.join("index.json"), br#"{"schema_version":1,"active":"p-ffffffff","order":[]}"#).unwrap();
        assert_eq!(state_in(&dir)["active"], first["id"]);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn a_broken_index_is_repaired_from_the_files() {
        let dir = dir("repair");
        let first = boot_in(&dir, BTreeMap::new(), false).unwrap();
        fs::write(dir.join("index.json"), b"{not json").unwrap();
        fs::write(dir.join("p-zzzzzzzz.json"), b"{}").unwrap();
        fs::write(dir.join("p-00000000.json"), b"[1]").unwrap();
        assert_eq!(state_in(&dir)["active"], first["id"]);
        assert_eq!(boot_in(&dir, BTreeMap::new(), false).unwrap()["id"], first["id"]);
        assert!(read_in(&dir, "..\\index").is_err());
        let _ = fs::remove_dir_all(&dir);
    }
}
