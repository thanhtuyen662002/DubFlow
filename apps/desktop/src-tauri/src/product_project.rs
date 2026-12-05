//! Bán hàng SKU projects (ADR-0065): one product, kept on disk between sessions.
//!
//! A project is the folder `<base>\DubFlow Output\Ban hang - <name> [<sku>]` holding `product.json` (the product, its
//! reference photos, footage, scripts and render choices), `reference\`, `footage\`, and its `run-<id>` folders (the
//! renders, laid out as before so the run list, Mẫu and the review keep working). `product.json` never holds a key,
//! cookie or token. Every value is normalised on the way in ([`normalize`]): lengths are capped, control characters
//! dropped, links must be https on the allowlisted Shopee / TikTok / 1688 / Taobao hosts, and paths must be plain
//! absolute paths. `engine/dubflow/product/project.py` applies the same rules for MCP; both are checked against the
//! shared fixtures in `tests/product/fixtures/`.

use serde_json::{json, Map, Value};
use std::fs;
use std::path::{Path, PathBuf};

use crate::{default_download_folder, display_path, fail};

pub(crate) const PROJECT_FILE: &str = "product.json";
const LOCK_FILE: &str = ".product.lock";
const SCHEMA_VERSION: u64 = 1;
const MAX_FILE: u64 = 2 * 1024 * 1024;
const PREFIX: &str = "Ban hang - ";

pub(crate) const MAX_FOOTAGE: usize = 200;
pub(crate) const MAX_REFERENCES: usize = 10;
const MAX_SCRIPTS: usize = 10;
const MAX_RENDERS: usize = 200;
const MAX_KEYWORDS: usize = 10;
const MAX_FEATURES: usize = 8;

/// Product and affiliate links (owner's list, ADR-0065). `*.x` is any subdomain of `x`; `x` is exactly `x`.
pub(crate) const SHOPEE_HOSTS: [&str; 9] = [
    "shopee.vn", "*.shopee.vn", "s.shopee.vn", "shope.ee", "shp.ee", "vn.shp.ee", "coll.shopee.vn", "affiliate.shopee.vn", "shopee.com.vn",
];
pub(crate) const TIKTOK_HOSTS: [&str; 7] = [
    "*.tiktok.com", "vt.tiktok.com", "vm.tiktok.com", "shop.tiktok.com", "seller-vn.tiktok.com", "affiliate.tiktok.com", "affiliate-vn.tiktok.com",
];
/// 1688 and Taobao/Tmall pages: the factory listing a SKU was traced to.
pub(crate) const SOURCE_HOSTS: [&str; 6] = ["1688.com", "*.1688.com", "taobao.com", "*.taobao.com", "tmall.com", "*.tmall.com"];
/// Where reference photos and intro videos may be downloaded from (images and media shown on those pages).
pub(crate) const MEDIA_HOSTS: [&str; 9] = [
    "*.susercontent.com", "cf.shopee.vn", "*.tiktokcdn.com", "*.tiktokcdn-us.com", "*.tiktokcdn-eu.com", "*.ibyteimg.com", "*.ttwstatic.com",
    "*.alicdn.com", "cloud.video.taobao.com",
];

/// The pages footage comes from (Khám phá's sources): a footage item may keep the page it was found on.
pub(crate) const FOOTAGE_PAGE_HOSTS: [&str; 13] = [
    "douyin.com", "*.douyin.com", "bilibili.com", "*.bilibili.com", "kuaishou.com", "*.kuaishou.com", "xinpianchang.com",
    "*.xinpianchang.com", "youtube.com", "*.youtube.com", "youtu.be", "skypixel.com", "*.skypixel.com",
];

const PLATFORMS: [&str; 3] = ["shopee", "tiktok_shop", "manual"];
const TEMPLATES: [&str; 3] = ["ban-tin", "toan-man-hinh", "chi-chu"];
const LEVELS: [&str; 4] = ["off", "light", "balanced", "dynamic"];
const CLEAN_MODES: [&str; 3] = ["off", "cover", "crop"];
const ORIGINS: [&str; 6] = ["local", "discover", "1688", "taobao", "queue", "shopee"];
const MATCH_STATES: [&str; 6] = ["UNCHECKED", "MATCH", "WARNING", "MISMATCH", "ERROR", "SKIPPED"];
const RENDER_STATES: [&str; 5] = ["RUNNING", "COMPLETED", "FAILED", "CANCELLED", "UNKNOWN"];
const CTA_POSITIONS: [&str; 2] = ["bottom", "end"];
/// "Hiệu ứng phụ đề" (#1141), `engine/dubflow/product/subtitles.py`.
pub(crate) const SUBTITLE_STYLES: [&str; 5] = ["classic", "karaoke_pop", "word_box", "pop_chunk", "slide_fade"];
pub(crate) const SUBTITLE_POSITIONS: [&str; 4] = ["auto", "lower", "center", "upper"];
pub(crate) const SUBTITLE_SCALE: (f64, f64) = (0.85, 1.3);
/// When the red price box shows (#1168): all along, the video's last seconds, or never.
pub(crate) const PRICE_DISPLAYS: [&str; 3] = ["always", "ending", "hidden"];
const IMAGE_EXTENSIONS: [&str; 5] = ["jpg", "jpeg", "png", "webp", "bmp"];
const CLIP_EXTENSIONS: [&str; 6] = ["mp4", "mov", "mkv", "webm", "avi", "m4v"];
const MUSIC_EXTENSIONS: [&str; 6] = ["mp3", "m4a", "aac", "wav", "ogg", "flac"];

/// Whether `host` (lower case) is allowed by `patterns`.
pub(crate) fn host_allowed(host: &str, patterns: &[&str]) -> bool {
    patterns.iter().any(|pattern| match pattern.strip_prefix("*.") {
        Some(base) => host.len() > base.len() + 1 && host.ends_with(base) && host.as_bytes()[host.len() - base.len() - 1] == b'.',
        None => host == *pattern,
    })
}

/// An https link on one of `patterns`, at most 2048 bytes; `""` stays empty. Read on the text itself, the same way as
/// `project.py::allowed_url`: `https://`, then a host of ASCII letters, digits, dots and hyphens only (no user, password,
/// port, percent-encoding or IP literal), then `/`, `?`, `#` or the end; no whitespace, control character or backslash
/// anywhere (a browser reads a backslash as a slash, which would move the host).
pub(crate) fn allowed_url(value: &str, patterns: &[&str]) -> Option<String> {
    let text = value.trim();
    if text.is_empty() {
        return Some(String::new());
    }
    if text.len() > 2048 || text.chars().any(|ch| ch.is_whitespace() || ch.is_control() || ch == '\\') {
        return None;
    }
    let rest = text.get(..8).filter(|scheme| scheme.eq_ignore_ascii_case("https://")).map(|_| &text[8..])?;
    let host = rest.split(['/', '?', '#']).next().unwrap_or_default();
    let plain = !host.is_empty() && host.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'.' || byte == b'-');
    (plain && host_allowed(&host.to_ascii_lowercase(), patterns)).then(|| text.to_owned())
}

/// Text without control characters (keeping line breaks and tabs when `lines`), trimmed, at most `limit` characters.
fn clean_text(value: &Value, limit: usize, lines: bool) -> String {
    let text = value.as_str().unwrap_or_default().replace("\r\n", "\n");
    let kept: String = text.chars().filter(|ch| !ch.is_control() || (lines && (*ch == '\n' || *ch == '\t'))).collect();
    kept.trim().chars().take(limit).collect::<String>().trim().to_owned()
}

fn choice<'a>(value: &Value, allowed: &[&'a str], fallback: &'a str) -> &'a str {
    value.as_str().and_then(|text| allowed.iter().find(|item| **item == text).copied()).unwrap_or(fallback)
}

fn number(value: &Value, low: f64, high: f64, fallback: f64) -> f64 {
    let number = value.as_f64().filter(|number| number.is_finite()).unwrap_or(fallback);
    (number.clamp(low, high) * 1000.0).round() / 1000.0
}

fn count(value: &Value, high: u64) -> u64 {
    value.as_u64().unwrap_or(0).min(high)
}

fn has_extension(path: &Path, extensions: &[&str]) -> bool {
    path.extension().and_then(|value| value.to_str()).is_some_and(|value| extensions.iter().any(|known| known.eq_ignore_ascii_case(value)))
}

/// A plain absolute path (no `.`/`..`), at most 1024 characters, with one of `extensions`; the file need not exist yet.
fn file_path(value: &Value, extensions: &[&str]) -> Option<String> {
    let text = value.as_str()?.trim();
    let path = Path::new(text);
    (!text.is_empty() && text.chars().count() <= 1024 && !text.chars().any(char::is_control) && crate::product::plain_path(path)
        && has_extension(path, extensions))
        .then(|| text.to_owned())
}

fn hex(value: &Value, length: usize) -> Option<String> {
    value.as_str().filter(|text| text.len() == length && text.bytes().all(|byte| byte.is_ascii_hexdigit()))
        .map(str::to_ascii_lowercase)
}

fn colour(value: &Value, fallback: &str) -> String {
    value.as_str().filter(|text| text.len() == 7 && text.starts_with('#') && text[1..].bytes().all(|byte| byte.is_ascii_hexdigit()))
        .map_or_else(|| fallback.to_owned(), str::to_ascii_uppercase)
}

/// `subtitle_options` as stored (`subtitles.py::normalize`, `subtitles.ts::normalizeSubtitleOptions`): every key present;
/// an unknown style or position, a colour that is not `#RRGGBB` or a scale that is not a number falls back to the default;
/// the scale is clamped to 0.85–1.3 and rounded to 2 decimals.
pub(crate) fn subtitle_options(value: &Value) -> Value {
    let scale = value["font_scale"].as_f64().filter(|number| number.is_finite())
        .map_or(1.0, |number| (number.clamp(SUBTITLE_SCALE.0, SUBTITLE_SCALE.1) * 100.0).round() / 100.0);
    json!({
        "style": choice(&value["style"], &SUBTITLE_STYLES, "classic"),
        "text_color": colour(&value["text_color"], "#FFFFFF"),
        "highlight_color": colour(&value["highlight_color"], "#FFD400"),
        "position": choice(&value["position"], &SUBTITLE_POSITIONS, "auto"),
        "font_scale": scale,
        "emphasize_keywords": value["emphasize_keywords"].as_bool().unwrap_or(true),
        // absent in a project from before #1168: off, as it rendered then
        "backdrop": value["backdrop"].as_bool().unwrap_or(false),
    })
}

fn link(value: &Value, patterns: &[&str], what: &str) -> Result<String, String> {
    allowed_url(value.as_str().unwrap_or_default(), patterns)
        .ok_or_else(|| fail(format!("{what} phải là link https của Shopee hoặc TikTok Shop (hoặc 1688/Taobao cho link nguồn)")))
}

fn footage_item(value: &Value, index: usize) -> Option<Value> {
    let path = file_path(&value["path"], &[&IMAGE_EXTENSIONS[..], &CLIP_EXTENSIONS[..]].concat())?;
    let kind = if has_extension(Path::new(&path), &IMAGE_EXTENSIONS) { "photo" } else { "clip" };
    let id = value["id"].as_str().filter(|id| id.len() == 10 && id.starts_with("f-") && id[2..].bytes().all(|byte| byte.is_ascii_hexdigit()))
        .map(str::to_owned).unwrap_or_else(|| format!("f-{:08x}", fnv(&path)));
    let page = allowed_url(value["page_url"].as_str().unwrap_or_default(), &[&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..], &SOURCE_HOSTS[..],
        &FOOTAGE_PAGE_HOSTS[..]].concat()).unwrap_or_default();
    let check = &value["match"];
    let sfx = value["sfx"].as_f64().filter(|level| level.is_finite()).map(|level| (level.clamp(0.0, 0.3) * 1000.0).round() / 1000.0);
    Some(json!({
        "id": id, "path": path, "kind": kind, "origin": choice(&value["origin"], &ORIGINS, "local"), "page_url": page,
        "use": value["use"].as_bool().unwrap_or(true), "order": index, "sfx": sfx,
        // "Làm sạch hình" (#1110): a photo is covered only when the user chose it
        "clean": value["clean"].as_bool().unwrap_or(false),
        "match": {
            "status": choice(&check["status"], &MATCH_STATES, "UNCHECKED"), "reason_vi": clean_text(&check["reason_vi"], 300, false),
            "confidence": count(&check["confidence"], 1000), "override": check["override"].as_bool().unwrap_or(false),
            "checked_at": count(&check["checked_at"], u64::MAX), "cache_key": hex(&check["cache_key"], 64).unwrap_or_default(),
        },
    }))
}

/// A stable short id for a footage path (32-bit FNV-1a), so the same file keeps its id.
fn fnv(text: &str) -> u32 {
    text.bytes().fold(0x811c_9dc5_u32, |hash, byte| (hash ^ u32::from(byte)).wrapping_mul(0x0100_0193))
}

fn reference(value: &Value) -> Option<Value> {
    let file = value["file"].as_str()?;
    let name = file.strip_prefix("reference/")?;
    let plain = !name.is_empty() && name.len() <= 80 && name.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte))
        && !name.starts_with('.') && has_extension(Path::new(name), &IMAGE_EXTENSIONS);
    plain.then(|| json!({
        "file": file, "sha256": hex(&value["sha256"], 64).unwrap_or_default(),
        "from_url": allowed_url(value["from_url"].as_str().unwrap_or_default(), &MEDIA_HOSTS).unwrap_or_default(),
        "w": count(&value["w"], 20_000), "h": count(&value["h"], 20_000),
    }))
}

fn render(value: &Value) -> Option<Value> {
    let run = value["run"].as_str().filter(|run| run.len() == 16 && run.starts_with("run-") && run[4..].bytes().all(|byte| byte.is_ascii_hexdigit()))?;
    let package = value["post_package"].as_str().filter(|text| text.is_empty() || (text.len() <= 40 && text.starts_with("post_package/")
        && text["post_package/".len()..].bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-'))).unwrap_or_default();
    Some(json!({
        "run": run, "created_at": count(&value["created_at"], u64::MAX), "variants": count(&value["variants"], 5),
        "state": choice(&value["state"], &RENDER_STATES, "UNKNOWN"), "post_package": package,
    }))
}

fn list<T>(value: &Value, limit: usize, map: impl Fn(&Value) -> Option<T>) -> Vec<T> {
    value.as_array().map(|items| items.iter().filter_map(map).take(limit).collect()).unwrap_or_default()
}

/// The project as stored: every known field present, every value checked. Bookkeeping (`id`, `revision`, times,
/// `updated_by`) is copied as given; [`create_in`] and [`save_in`] set it. Errors only for a link off the allowlist.
pub(crate) fn normalize(value: &Value) -> Result<Value, String> {
    let empty = Value::Object(Map::new());
    let value = if value.is_object() { value } else { &empty };
    let audio = &value["audio_options"];
    let look = &value["look_options"];
    let cta = &value["cta_options"];
    let speed = number(&value["speed"], 1.0, 1.3, 1.0);
    let level = match value["mastering_level"].as_str() {
        Some("strong") => "dynamic",
        _ => choice(&value["mastering_level"], &LEVELS, "off"),
    };
    let footage: Vec<Value> = value["footage_items"].as_array().map(|items| {
        let mut seen = std::collections::HashSet::new();
        items.iter().filter(|item| item["path"].as_str().is_some_and(|path| seen.insert(path.trim().to_lowercase())))
            .take(MAX_FOOTAGE).enumerate().filter_map(|(index, item)| footage_item(item, index)).collect()
    }).unwrap_or_default();
    let footage: Vec<Value> = footage.into_iter().enumerate().map(|(index, mut item)| { item["order"] = json!(index); item }).collect();
    let id = value["id"].as_str().filter(|id| id.len() == 16 && id.starts_with("sku-") && id[4..].bytes().all(|byte| byte.is_ascii_hexdigit()))
        .unwrap_or_default();
    Ok(json!({
        "schema_version": SCHEMA_VERSION,
        "id": id,
        "revision": count(&value["revision"], u64::MAX),
        "created_at": count(&value["created_at"], u64::MAX),
        "updated_at": count(&value["updated_at"], u64::MAX),
        "updated_by": choice(&value["updated_by"], &["app", "mcp"], "app"),
        "sku_id": clean_text(&value["sku_id"], 64, false),
        "source_platform": choice(&value["source_platform"], &PLATFORMS, "manual"),
        "product_url": link(&value["product_url"], &[&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..], &SOURCE_HOSTS[..]].concat(), "Link sản phẩm")?,
        "affiliate_link": link(&value["affiliate_link"], &[&SHOPEE_HOSTS[..], &TIKTOK_HOSTS[..]].concat(), "Link affiliate")?,
        "shop_name": clean_text(&value["shop_name"], 120, false),
        "commission_rate": clean_text(&value["commission_rate"], 20, false),
        "price": clean_text(&value["price"], 60, false),
        "name": clean_text(&value["name"], 120, false),
        "features": list(&value["features"], MAX_FEATURES, |item| Some(clean_text(item, 200, false)).filter(|text| !text.is_empty())),
        "target_audience": clean_text(&value["target_audience"], 200, false),
        "extra_notes": clean_text(&value["extra_notes"], 500, true),
        "source_text": clean_text(&value["source_text"], 12_000, true),
        "reference_images": list(&value["reference_images"], MAX_REFERENCES, reference),
        "source_keywords_zh": list(&value["source_keywords_zh"], MAX_KEYWORDS, |item| Some(clean_text(item, 100, false)).filter(|text| !text.is_empty())),
        "footage_items": footage,
        "scripts": list(&value["scripts"], MAX_SCRIPTS, |item| Some(json!({"text": clean_text(&item["text"], 3000, true),
            "use": item["use"].as_bool().unwrap_or(true)}))),
        "voice_id": value["voice_id"].as_str().filter(|id| id.len() <= 96 && id.bytes().all(|byte| byte.is_ascii_alphanumeric() || b"._-".contains(&byte)))
            .unwrap_or_default(),
        "speed": speed,
        "template": choice(&value["template"], &TEMPLATES, "ban-tin"),
        "background": hex(&value["background"], 64),
        "background_focus": {"x": number(&value["background_focus"]["x"], 0.0, 1.0, 0.5), "y": number(&value["background_focus"]["y"], 0.0, 1.0, 0.5)},
        "music": file_path(&value["music"], &MUSIC_EXTENSIONS),
        "music_volume": number(&value["music_volume"], 0.0, 1.0, 0.15),
        "mastering_level": level,
        "clean_footage_mode": choice(&value["clean_footage_mode"], &CLEAN_MODES, "off"),
        "audio_options": {"auto_ducking": audio["auto_ducking"].as_bool().unwrap_or(false),
                          "clip_sfx_volume": number(&audio["clip_sfx_volume"], 0.0, 0.3, 0.0)},
        // price_display and safe_area (#1168): absent in a project from before, which keeps its render (always, off)
        "look_options": {"panel_color": colour(&look["panel_color"], "#0E7A3B"), "accent_color": colour(&look["accent_color"], "#FFD400"),
                         "price_display": choice(&look["price_display"], &PRICE_DISPLAYS, "always"),
                         "safe_area": look["safe_area"].as_bool().unwrap_or(false)},
        "cta_options": {"enabled": cta["enabled"].as_bool().unwrap_or(false), "text": clean_text(&cta["text"], 80, false),
                        "position": choice(&cta["position"], &CTA_POSITIONS, "bottom")},
        "subtitle_options": subtitle_options(&value["subtitle_options"]),
        "renders": list(&value["renders"], MAX_RENDERS, render),
    }))
}

fn now_ms() -> u64 {
    std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |time| time.as_millis() as u64)
}

/// A project folder: `<…>\DubFlow Output\Ban hang - …`, every folder from "DubFlow Output" down plain, resolving inside it.
pub(crate) fn project_dir(value: &str) -> Result<PathBuf, String> {
    let bad = || fail("Thư mục dự án sản phẩm không hợp lệ");
    let dir = PathBuf::from(value.trim());
    if !crate::product::plain_path(&dir) || !dir.file_name().and_then(|name| name.to_str()).is_some_and(|name| name.starts_with(PREFIX)) {
        return Err(bad());
    }
    let root = dir.parent().filter(|parent| parent.file_name().is_some_and(|name| name == "DubFlow Output")).ok_or_else(bad)?;
    if !crate::product::plain_dir(root) || !crate::product::plain_dir(&dir) {
        return Err(bad());
    }
    let (real_root, real_dir) = (root.canonicalize().map_err(|_| bad())?, dir.canonicalize().map_err(|_| bad())?);
    if real_dir.parent() != Some(real_root.as_path()) {
        return Err(bad());
    }
    Ok(dir)
}

pub(crate) fn read_file(dir: &Path) -> Result<Value, String> {
    let path = dir.join(PROJECT_FILE);
    let metadata = fs::symlink_metadata(&path).map_err(|_| fail("Thư mục này chưa có dự án sản phẩm (product.json)"))?;
    if !metadata.is_file() || crate::product::is_redirect(&metadata) || metadata.len() > MAX_FILE {
        return Err(fail("product.json không hợp lệ"));
    }
    let value: Value = serde_json::from_slice(&fs::read(&path).map_err(|error| fail(format!("Không đọc được product.json: {error}")))?)
        .map_err(|_| fail("product.json bị hỏng"))?;
    if value["schema_version"] != SCHEMA_VERSION {
        return Err(fail("product.json của phiên bản khác; hãy cập nhật DubFlow"));
    }
    normalize(&value)
}

fn write_file(dir: &Path, project: &Value) -> Result<(), String> {
    let bytes = serde_json::to_vec_pretty(project).map_err(|error| fail(error.to_string()))?;
    if bytes.len() as u64 > MAX_FILE {
        return Err(fail("Dự án quá lớn để lưu"));
    }
    let partial = dir.join("product.json.partial");
    fs::write(&partial, &bytes).map_err(|error| fail(format!("Không ghi được dự án: {error}")))?;
    crate::engine_run::replace_retrying(&partial, &dir.join(PROJECT_FILE)).map_err(|error| {
        let _ = fs::remove_file(&partial);
        fail(format!("Không ghi được dự án: {error}"))
    })
}

/// The project without its bookkeeping: what a save compares to know whether anything changed.
fn bookless(project: &Value) -> Value {
    let mut value = project.clone();
    if let Some(map) = value.as_object_mut() {
        for key in ["id", "revision", "created_at", "updated_at", "updated_by"] {
            map.remove(key);
        }
    }
    value
}
fn new_id(seed: &str) -> String {
    use sha2::{Digest, Sha256};
    let digest = Sha256::digest(format!("{seed}:{}:{}", now_ms(), std::process::id()).as_bytes());
    format!("sku-{}", digest.iter().take(6).map(|byte| format!("{byte:02x}")).collect::<String>())
}

/// The folder name: the product name for Windows, and the SKU (or the project id) so two products never share one.
fn folder_name(project: &Value) -> String {
    let sku: String = project["sku_id"].as_str().unwrap_or_default().chars().filter(char::is_ascii_alphanumeric).take(12).collect();
    let tag = if sku.is_empty() { project["id"].as_str().unwrap_or_default().trim_start_matches("sku-").chars().take(8).collect() } else { sku };
    format!("{PREFIX}{} [{tag}]", crate::product::folder_title(project["name"].as_str().unwrap_or_default()))
}

pub(crate) fn create_in(base: &Path, input: &Value, by: &str) -> Result<(PathBuf, Value), String> {
    let mut project = normalize(input)?;
    project["renders"] = json!([]);
    let now = now_ms();
    project["id"] = json!(new_id(project["name"].as_str().unwrap_or_default()));
    project["revision"] = json!(1);
    project["created_at"] = json!(now);
    project["updated_at"] = json!(now);
    project["updated_by"] = json!(by);
    let output = base.join("DubFlow Output");
    fs::create_dir_all(&output).map_err(|error| fail(format!("Không tạo được thư mục kết quả: {error}")))?;
    if !crate::product::plain_dir(&output) {
        return Err(fail("Thư mục DubFlow Output là liên kết (junction/symlink); hãy chọn một thư mục thường"));
    }
    let name = folder_name(&project);
    let dir = (1..1000).map(|n| if n == 1 { output.join(&name) } else { output.join(format!("{name} ({n})")) })
        .find(|dir| !dir.exists()).ok_or_else(|| fail("Đã có quá nhiều dự án cùng tên"))?;
    for folder in [dir.clone(), dir.join("reference"), dir.join("footage")] {
        fs::create_dir_all(&folder).map_err(|error| fail(format!("Không tạo được thư mục dự án: {error}")))?;
    }
    write_file(&dir, &project)?;
    Ok((dir, project))
}

/// One writer at a time (the page's autosave, a finished render, an MCP client): an exclusive lock file beside
/// `product.json`, the same one `project.py` takes. A lock older than 10 s is left by a stopped writer and is removed.
pub(crate) fn locked<T>(dir: &Path, work: impl FnOnce() -> Result<T, String>) -> Result<T, String> {
    use std::time::Duration;
    let lock = dir.join(LOCK_FILE);
    for _ in 0..250 {
        match fs::OpenOptions::new().write(true).create_new(true).open(&lock) {
            Ok(file) => {
                drop(file);
                let result = work();
                let _ = fs::remove_file(&lock);
                return result;
            }
            Err(error) if error.kind() == std::io::ErrorKind::AlreadyExists => {
                let age = fs::metadata(&lock).and_then(|metadata| metadata.modified()).ok().and_then(|time| time.elapsed().ok());
                if age.is_some_and(|age| age > Duration::from_secs(10)) {
                    let _ = fs::remove_file(&lock);
                } else {
                    std::thread::sleep(Duration::from_millis(20));
                }
            }
            Err(error) => return Err(fail(format!("Không khóa được dự án để lưu: {error}"))),
        }
    }
    Err(fail("Dự án đang được lưu ở nơi khác; thử lại sau giây lát"))
}

/// Saves `input` when the project is still at `base_revision` (compare and swap); else `{"saved": false, "project": …}`
/// with the project as it is now, for the caller to merge its changes into.
pub(crate) fn save_in(dir: &Path, input: &Value, base_revision: u64, by: &str) -> Result<Value, String> {
    locked(dir, || save_unlocked(dir, input, base_revision, by))
}

fn save_unlocked(dir: &Path, input: &Value, base_revision: u64, by: &str) -> Result<Value, String> {
    let current = read_file(dir)?;
    if current["revision"].as_u64() != Some(base_revision) {
        return Ok(json!({"saved": false, "project": current}));
    }
    commit(dir, &current, keep_host_fields(normalize(input)?, &current), by)
}

/// What only the app's own steps write is taken from the stored project, whatever the page or a client sends: the
/// render history ([`record_render`]), the reference photos (`product_match.rs`) and each file's match check, by path
/// (a file new to the project is UNCHECKED). `project.py::keep_host_fields` does the same.
pub(crate) fn keep_host_fields(mut project: Value, current: &Value) -> Value {
    project["renders"] = current["renders"].clone();
    project["reference_images"] = current["reference_images"].clone();
    let key = |item: &Value| item["path"].as_str().unwrap_or_default().trim().to_lowercase();
    let known: std::collections::HashMap<String, Value> = current["footage_items"].as_array().into_iter().flatten()
        .map(|item| (key(item), item["match"].clone())).collect();
    for item in project["footage_items"].as_array_mut().into_iter().flatten() {
        item["match"] = known.get(&key(item)).cloned().unwrap_or_else(unchecked);
    }
    project
}

pub(crate) fn unchecked() -> Value {
    json!({"status": "UNCHECKED", "reason_vi": "", "confidence": 0, "override": false, "checked_at": 0, "cache_key": ""})
}

/// `change` applied to the stored project under the lock, by the app; returns the project as saved.
pub(crate) fn update(dir: &Path, change: impl FnOnce(&mut Value) -> Result<(), String>) -> Result<Value, String> {
    locked(dir, || {
        let current = read_file(dir)?;
        let mut project = current.clone();
        change(&mut project)?;
        let mut project = normalize(&project)?;
        project["renders"] = current["renders"].clone();
        commit(dir, &current, project, "app")?;
        read_file(dir)
    })
}

/// Writes `project` as the revision after `current`'s, unless nothing but the bookkeeping differs.
fn commit(dir: &Path, current: &Value, mut project: Value, by: &str) -> Result<Value, String> {
    let revision = current["revision"].as_u64().unwrap_or(0);
    if bookless(&project) == bookless(current) {
        return Ok(json!({"saved": true, "revision": revision}));
    }
    for key in ["id", "created_at"] {
        project[key] = current[key].clone();
    }
    project["revision"] = json!(revision + 1);
    project["updated_at"] = json!(now_ms());
    project["updated_by"] = json!(by);
    write_file(dir, &project)?;
    Ok(json!({"saved": true, "revision": revision + 1}))
}

/// Adds or updates one render in the project's history (the newest [`MAX_RENDERS`] are kept), whatever the page holds.
pub(crate) fn record_render(dir: &Path, run: &str, variants: usize, state: &str) -> Result<(), String> {
    locked(dir, || {
        let current = read_file(dir)?;
        let mut renders = current["renders"].as_array().cloned().unwrap_or_default();
        match renders.iter_mut().find(|item| item["run"] == run) {
            Some(known) => {
                known["state"] = json!(state);
                known["variants"] = json!(variants);
            }
            None => renders.push(json!({"run": run, "created_at": now_ms(), "variants": variants, "state": state, "post_package": ""})),
        }
        let skip = renders.len().saturating_sub(MAX_RENDERS);
        let mut project = current.clone();
        project["renders"] = Value::Array(renders.into_iter().skip(skip).collect());
        commit(dir, &current, normalize(&project)?, "app").map(|_| ())
    })
}
/// The project a run belongs to: its parent folder, when that holds `product.json`.
pub(crate) fn project_of_run(run: &Path) -> Option<PathBuf> {
    let parent = run.parent()?;
    parent.join(PROJECT_FILE).is_file().then(|| parent.to_path_buf())
}

/// A project made from an earlier run's request (an old `Ban hang - …` run without a project).
fn from_spec(spec: &Value, run: &str) -> Value {
    let scripts: Vec<Value> = spec["variants"].as_array().into_iter().flatten().map(|text| json!({"text": text, "use": true})).collect();
    let footage: Vec<Value> = spec["visuals"].as_array().into_iter().flatten().map(|path| json!({"path": path, "origin": "local", "use": true}))
        .collect();
    json!({
        "name": spec["name"], "price": spec["price"], "features": spec["features"], "scripts": scripts, "footage_items": footage,
        "voice_id": spec["voice_id"], "speed": spec["speed"], "template": spec["template"], "music": spec["music"],
        "music_volume": spec["music_volume"], "renders": [{"run": run, "created_at": now_ms(), "variants": scripts.len(), "state": "COMPLETED"}],
    })
}

fn base_for(root: Option<&str>) -> Result<PathBuf, String> {
    match root.filter(|root| !root.trim().is_empty()) {
        Some(root) => crate::product::chosen_base(root),
        None => default_download_folder()?.parent().map(Path::to_path_buf).ok_or_else(|| fail("Không xác định được thư mục lưu")),
    }
}

fn reply(dir: &Path, project: Value) -> Value {
    json!({"dir": display_path(dir), "project": project})
}

#[tauri::command]
pub fn product_project_create(root: Option<String>, project: Value) -> Result<Value, String> {
    let (dir, project) = create_in(&base_for(root.as_deref())?, &project, "app")?;
    Ok(reply(&dir, project))
}

#[tauri::command]
pub fn product_project_read(dir: String) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    let project = read_file(&dir)?;
    Ok(reply(&dir, project))
}

#[tauri::command]
pub fn product_project_save(dir: String, project: Value, base_revision: u64) -> Result<Value, String> {
    save_in(&project_dir(&dir)?, &project, base_revision, "app")
}

/// "Tạo dự án từ lần tạo này": an old run's folder becomes a project (its run is the first render).
#[tauri::command]
pub fn product_project_from_run(run_dir: String) -> Result<Value, String> {
    let run = crate::product::run_dir(&run_dir)?;
    let dir = run.parent().map(Path::to_path_buf).ok_or_else(|| fail("Thư mục video bán hàng không hợp lệ"))?;
    let dir = project_dir(&display_path(&dir))?;
    locked(&dir, || {
        if dir.join(PROJECT_FILE).is_file() {
            return Ok(reply(&dir, read_file(&dir)?));
        }
        let spec = crate::product::read_small_json(&run.join(".dubflow-work").join("spec.json"), 256 * 1024)
            .ok_or_else(|| fail("Không đọc được yêu cầu render của lần tạo này"))?;
        let run_name = run.file_name().and_then(|name| name.to_str()).unwrap_or_default().to_owned();
        let mut project = normalize(&from_spec(&spec, &run_name))?;
        let now = now_ms();
        project["id"] = json!(new_id(&run_name));
        project["revision"] = json!(1);
        project["created_at"] = json!(now);
        project["updated_at"] = json!(now);
        for folder in [dir.join("reference"), dir.join("footage")] {
            fs::create_dir_all(&folder).map_err(|error| fail(format!("Không tạo được thư mục dự án: {error}")))?;
        }
        write_file(&dir, &project)?;
        Ok(reply(&dir, project))
    })
}

/// Projects below the given folders (their "DubFlow Output"), the last changed first.
#[tauri::command]
pub fn product_projects(roots: Vec<String>) -> Vec<Value> {
    let mut found: Vec<(u64, Value)> = Vec::new();
    for output in crate::product::output_roots(&roots) {
        let Ok(entries) = fs::read_dir(&output) else { continue };
        for entry in entries.flatten().take(2000) {
            let dir = entry.path();
            if !entry.file_name().to_str().is_some_and(|name| name.starts_with(PREFIX)) || !crate::product::plain_dir(&dir) {
                continue;
            }
            let Ok(project) = read_file(&dir) else { continue };
            let updated = project["updated_at"].as_u64().unwrap_or(0);
            found.push((updated, json!({
                "dir": display_path(&dir), "id": project["id"], "name": project["name"], "sku_id": project["sku_id"],
                "source_platform": project["source_platform"], "updated_at": updated,
                "footage": project["footage_items"].as_array().map_or(0, Vec::len),
                "references": project["reference_images"].as_array().map_or(0, Vec::len),
                "renders": project["renders"].as_array().map_or(0, Vec::len),
            })));
        }
    }
    found.sort_by(|a, b| b.0.cmp(&a.0));
    found.into_iter().take(200).map(|(_, value)| value).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture(name: &str) -> Value {
        let text = match name {
            "full_in" => include_str!("../../../../tests/product/fixtures/project_full_in.json"),
            "full_out" => include_str!("../../../../tests/product/fixtures/project_full_out.json"),
            "messy_in" => include_str!("../../../../tests/product/fixtures/project_messy_in.json"),
            "messy_out" => include_str!("../../../../tests/product/fixtures/project_messy_out.json"),
            _ => unreachable!(),
        };
        serde_json::from_str(text).unwrap()
    }

    #[test]
    fn the_shared_fixtures_normalize_the_same_as_python() {
        assert_eq!(normalize(&fixture("full_in")).unwrap(), fixture("full_out"));
        assert_eq!(normalize(&fixture("messy_in")).unwrap(), fixture("messy_out"));
    }

    #[test]
    fn subtitle_options_normalize_the_same_as_python() {
        let cases: Value = serde_json::from_str(include_str!("../../../../tests/product/fixtures/subtitle_options.json")).unwrap();
        let cases = cases["cases"].as_array().unwrap();
        assert!(cases.len() >= 10);
        for case in cases {
            assert_eq!(subtitle_options(&case["in"]), case["out"], "{}", case["in"]);
        }
        // a project from before #1141 reads with the classic captions
        assert_eq!(normalize(&json!({"name": "Nồi"})).unwrap()["subtitle_options"]["style"], "classic");
        // and one from before #1168 with the price all along, no safe area and no backdrop, as it rendered then
        let old = normalize(&json!({"name": "Nồi", "look_options": {"panel_color": "#0E7A3B"}})).unwrap();
        assert_eq!(old["look_options"]["price_display"], "always");
        assert_eq!(old["look_options"]["safe_area"], false);
        assert_eq!(old["subtitle_options"]["backdrop"], false);
    }

    #[test]
    fn links_off_the_allowlist_are_refused() {
        for bad in ["http://shopee.vn/x", "https://shopee.vn.evil.com/x", "https://user@shopee.vn/x", "https://shopee.vn:8443/x",
                    "https://evilshopee.vn/x", "https://tiktok.com.evil/x", "javascript:alert(1)", "https://s.shopee.vn/a b",
                    "https://shopee.vn\\@evil.com/x", "https:shopee.vn/x", "https://@shopee.vn/x", "https://shop%65e.vn/x", "https://shopee.vn./x"] {
            assert!(normalize(&json!({"affiliate_link": bad})).is_err(), "{bad}");
        }
        for good in ["https://s.shopee.vn/AbC", "https://shope.ee/x", "https://vn.shp.ee/x", "https://vt.tiktok.com/ZS", "https://affiliate-vn.tiktok.com/a"] {
            assert_eq!(normalize(&json!({"affiliate_link": good})).unwrap()["affiliate_link"], good);
        }
        assert!(host_allowed("img.susercontent.com", &MEDIA_HOSTS) && !host_allowed("susercontent.com", &MEDIA_HOSTS));
        assert!(normalize(&json!({"product_url": "https://detail.1688.com/offer/1.html"})).is_ok());
    }

    #[test]
    fn create_save_by_revision_and_keep_the_host_renders() {
        let base = std::env::temp_dir().join(format!("dubflow-project-{}-{}", std::process::id(), now_ms()));
        fs::create_dir_all(&base).unwrap();
        let (dir, project) = create_in(&base, &json!({"name": "Nồi chiên 5L", "sku_id": "SKU-123/45"}), "app").unwrap();
        assert!(dir.file_name().unwrap().to_str().unwrap().starts_with("Ban hang - Nồi chiên 5L [SKU12345]"));
        assert!(dir.join("reference").is_dir() && dir.join("footage").is_dir());
        assert_eq!(project["revision"], 1);
        let dir = project_dir(&display_path(&dir)).unwrap();
        // The host adds a render while the page still holds revision 1.
        record_render(&dir, "run-0123456789ab", 2, "RUNNING").unwrap();
        let stale = save_in(&dir, &json!({"name": "Nồi chiên 6L", "sku_id": "SKU-123/45"}), 1, "app").unwrap();
        assert_eq!(stale["saved"], false);
        let current = stale["project"].clone();
        let mut edited = current.clone();
        edited["name"] = json!("Nồi chiên 6L");
        edited["renders"] = json!([]);
        let saved = save_in(&dir, &edited, current["revision"].as_u64().unwrap(), "app").unwrap();
        assert_eq!(saved["saved"], true);
        let back = read_file(&dir).unwrap();
        assert_eq!(back["name"], "Nồi chiên 6L");
        assert_eq!(back["renders"][0]["run"], "run-0123456789ab", "the host's render is kept");
        assert_eq!(save_in(&dir, &back, back["revision"].as_u64().unwrap(), "app").unwrap()["revision"], back["revision"], "no change, no revision");
        assert!(project_dir(&display_path(&base)).is_err());
        let _ = fs::remove_dir_all(&base);
    }
}
