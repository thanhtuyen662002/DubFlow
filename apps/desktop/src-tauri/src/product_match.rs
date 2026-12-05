//! The SKU match gate's host side (ADR-0065, #1109): reference photos, the check, and the gate before a render.
//!
//! - **Reference photos.** "Thêm ảnh mẫu…" copies the user's photos into the project's `reference\` folder, named by
//!   their content (`<sha256 16 hex>.<format>`), after checking they are plain files (no link) and real JPEG, PNG,
//!   WebP or BMP images by their first bytes (never by the name alone). Changing the set sends every check back to
//!   UNCHECKED: the answers were about other photos.
//! - **Photos from the product page** (Nguồn sản phẩm, #1111). `engine/dubflow/product/images.py` downloads the photos
//!   the user kept from the image CDN allowlist only (no cookies, at most 20 MB each) into a fresh folder under
//!   `.reference-fetch\`; each one is checked here again like a photo of the user's own before it joins the set.
//! - **The check.** `python -m engine.dubflow.product.match` (`engine/dubflow/product/match.py`) asks the user's vision
//!   AI about each photo and clip; its key, read from Windows Credential Manager, goes only into that process's
//!   environment. Progress is `<project>\.match\status.json`; results are written into `product.json` under the lock.
//! - **The gate.** A render from a project with reference photos refuses a photo or clip found outside the user's own
//!   folders (Khám phá, 1688, Taobao, Shopee, Hàng đợi) that is not MATCH or WARNING, unless the user confirmed "Tôi đã tự kiểm
//!   tra khớp mẫu, vẫn dựng" (recorded as the item's `override`).

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

use crate::product_project::{allowed_url, locked, project_dir, read_file, unchecked, update, MAX_FOOTAGE, MAX_REFERENCES, MEDIA_HOSTS};
use crate::{display_path, fail, version_root, AiTranslation, CREATE_NO_WINDOW};

const MATCH_DIR: &str = ".match";
const IMAGE_EXTENSIONS: [&str; 5] = ["jpg", "jpeg", "png", "webp", "bmp"];
/// Where a photo or clip came from when the gate requires its check (`match.py::EXTERNAL_ORIGINS`).
pub(crate) const EXTERNAL_ORIGINS: [&str; 5] = ["discover", "1688", "taobao", "queue", "shopee"];
const MAX_REFERENCE_BYTES: u64 = 20 * 1024 * 1024;
const MAX_SIDE: u32 = 20_000;
const STATUS_LIMIT: u64 = 256 * 1024;
const STOPPED: &str = "Kiểm định khớp mẫu đã dừng giữa chừng. Hãy bấm kiểm định lại; các mục đã xong được giữ.";
const REFERENCES_CHANGED: &str = "Ảnh mẫu SKU đã đổi; hãy kiểm định lại.";

/// An image's format by its first bytes and its size in pixels: JPEG, PNG, WebP or BMP; `None` for anything else.
pub(crate) fn image_info(bytes: &[u8]) -> Option<(&'static str, u32, u32)> {
    let be16 = |at: usize| bytes.get(at..at + 2).map(|pair| u32::from(u16::from_be_bytes([pair[0], pair[1]])));
    let le32 = |at: usize| bytes.get(at..at + 4).map(|four| u32::from_le_bytes([four[0], four[1], four[2], four[3]]));
    if bytes.starts_with(&[0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A]) {
        if bytes.get(12..16)? != b"IHDR" {
            return None;
        }
        let side = |at: usize| bytes.get(at..at + 4).map(|four| u32::from_be_bytes([four[0], four[1], four[2], four[3]]));
        return Some(("png", side(16)?, side(20)?));
    }
    if bytes.starts_with(&[0xFF, 0xD8, 0xFF]) {
        let mut at = 2;
        while at + 4 <= bytes.len() {
            if bytes[at] != 0xFF {
                return None;
            }
            let marker = bytes[at + 1];
            if marker == 0xFF {
                at += 1;
                continue;
            }
            if marker == 0x01 || (0xD0..=0xD8).contains(&marker) {
                at += 2;
                continue;
            }
            let length = be16(at + 2)? as usize;
            // SOF0–SOF15, except DHT (C4), JPG (C8) and DAC (CC): height, then width
            if (0xC0..=0xCF).contains(&marker) && ![0xC4, 0xC8, 0xCC].contains(&marker) {
                return Some(("jpg", be16(at + 7)?, be16(at + 5)?));
            }
            if length < 2 || marker == 0xDA {
                return None;
            }
            at += 2 + length;
        }
        return None;
    }
    if bytes.get(0..4)? == b"RIFF" && bytes.get(8..12)? == b"WEBP" {
        return match bytes.get(12..16)? {
            b"VP8 " if bytes.get(23..26)? == [0x9D, 0x01, 0x2A] => {
                let side = |at: usize| bytes.get(at..at + 2).map(|pair| u32::from(u16::from_le_bytes([pair[0], pair[1]]) & 0x3FFF));
                Some(("webp", side(26)?, side(28)?))
            }
            b"VP8L" if *bytes.get(20)? == 0x2F => {
                let bits = le32(21)?;
                Some(("webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1))
            }
            b"VP8X" => {
                let side = |at: usize| bytes.get(at..at + 3).map(|three| u32::from_le_bytes([three[0], three[1], three[2], 0]) + 1);
                Some(("webp", side(24)?, side(27)?))
            }
            _ => None,
        };
    }
    if bytes.starts_with(b"BM") {
        let side = |at: usize| le32(at).map(|value| (value as i32).unsigned_abs());
        return Some(("bmp", side(18)?, side(22)?));
    }
    None
}

fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes).iter().map(|byte| format!("{byte:02x}")).collect()
}

/// A plain folder inside the project, made when missing; refused when it is a link.
pub(crate) fn inner_dir(dir: &Path, name: &str) -> Result<PathBuf, String> {
    let folder = dir.join(name);
    if !folder.exists() {
        fs::create_dir_all(&folder).map_err(|error| fail(format!("Không tạo được thư mục {name}: {error}")))?;
    }
    if !crate::product::plain_dir(&folder) {
        return Err(fail(format!("Thư mục {name} của dự án là liên kết (junction/symlink)")));
    }
    Ok(folder)
}

/// Every check back to UNCHECKED (the user's own confirmations are kept): the reference photos changed.
fn reset_checks(project: &mut Value) {
    for item in project["footage_items"].as_array_mut().into_iter().flatten() {
        if item["match"]["status"] != "UNCHECKED" || item["match"]["cache_key"] != "" {
            let kept = item["match"]["override"].as_bool().unwrap_or(false);
            item["match"] = unchecked();
            item["match"]["reason_vi"] = json!(REFERENCES_CHANGED);
            item["match"]["override"] = json!(kept);
        }
    }
}

pub(crate) fn reply(dir: &Path, project: Value) -> Value {
    json!({"dir": display_path(dir), "project": project})
}

/// A photo's bytes, checked (JPEG, PNG, WebP or BMP by its first bytes, 1–20 000 px a side) and kept in `reference\`
/// by its content (the same photo twice is one file). `name` names the photo in errors; `from_url` is where it came from.
fn store_reference(folder: &Path, bytes: &[u8], name: &str, from_url: &str) -> Result<Value, String> {
    let (format, w, h) = image_info(bytes).filter(|(_, w, h)| (1..=MAX_SIDE).contains(w) && (1..=MAX_SIDE).contains(h))
        .ok_or_else(|| fail(format!("Không phải ảnh JPEG, PNG, WebP hoặc BMP hợp lệ: {name}")))?;
    let sha = sha256_hex(bytes);
    let file = format!("{}.{format}", &sha[..16]);
    let target = folder.join(&file);
    if !fs::symlink_metadata(&target).is_ok_and(|metadata| metadata.is_file()) {
        let partial = folder.join(format!("{file}.partial"));
        fs::write(&partial, bytes).and_then(|()| fs::rename(&partial, &target)).map_err(|error| {
            let _ = fs::remove_file(&partial);
            fail(format!("Không chép được ảnh mẫu: {error}"))
        })?;
    }
    Ok(json!({"file": format!("reference/{file}"), "sha256": sha, "from_url": from_url, "w": w, "h": h}))
}

/// One reference photo, checked and copied into `reference\`.
fn copy_reference(folder: &Path, value: &str) -> Result<Value, String> {
    let path = crate::product::plain_source_file(value, "Ảnh mẫu", &IMAGE_EXTENSIONS)?;
    let name = crate::product::source_name(&path);
    let size = fs::metadata(&path).map_err(|_| fail(format!("Không đọc được ảnh mẫu: {name}")))?.len();
    if size > MAX_REFERENCE_BYTES {
        return Err(fail(format!("Ảnh mẫu quá lớn (tối đa 20 MB): {name}")));
    }
    let bytes = fs::read(&path).map_err(|_| fail(format!("Không đọc được ảnh mẫu: {name}")))?;
    store_reference(folder, &bytes, &name, "")
}

/// The photos join the project's reference set (at most [`MAX_REFERENCES`]); a photo already in it is kept once.
fn add_references(dir: &Path, added: Vec<Value>) -> Result<Value, String> {
    update(dir, |project| {
        let mut list = project["reference_images"].as_array().cloned().unwrap_or_default();
        let before = list.len();
        for item in added {
            if !list.iter().any(|known| known["sha256"] == item["sha256"]) {
                list.push(item);
            }
        }
        if list.len() > MAX_REFERENCES {
            return Err(fail("Mỗi dự án có tối đa 10 ảnh mẫu; hãy bỏ bớt ảnh cũ"));
        }
        if list.len() != before {
            reset_checks(project);
        }
        project["reference_images"] = Value::Array(list);
        Ok(())
    })
}

/// "Thêm ảnh mẫu…": the photos join the project's reference set (at most [`MAX_REFERENCES`]).
#[tauri::command]
pub fn product_reference_add(dir: String, paths: Vec<String>) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    if paths.is_empty() || paths.len() > MAX_REFERENCES {
        return Err(fail("Chọn 1–10 ảnh mẫu"));
    }
    let folder = inner_dir(&dir, "reference")?;
    let added = paths.iter().map(|value| copy_reference(&folder, value)).collect::<Result<Vec<_>, _>>()?;
    let project = add_references(&dir, added)?;
    Ok(reply(&dir, project))
}

/// Where downloaded photos wait for their check, inside the project (one fresh folder per download, removed after).
const FETCH_DIR: &str = ".reference-fetch";
/// The longest a download of up to 10 photos may take (20 s each in `images.py`, plus starting Python).
const FETCH_LIMIT: std::time::Duration = std::time::Duration::from_secs(240);

/// One staged file's place in the download's answer: `NN.<extension>` (`img` for photos, `vid` for videos), nothing else.
pub(crate) fn staged_name(value: &str, extension: &str) -> bool {
    value.len() == 3 + extension.len() && value[2..].strip_prefix('.') == Some(extension) && value.bytes().take(2).all(|byte| byte.is_ascii_digit())
}

/// The download's answer (`images.py`'s JSON line): the photos that arrived, checked again and kept in `reference\`,
/// and the links that failed with their reason.
fn take_downloads(staging: &Path, folder: &Path, urls: &[String], answer: &str) -> Result<(Vec<Value>, Vec<Value>), String> {
    let answer: Value = serde_json::from_str(answer.trim()).map_err(|_| fail("Không đọc được kết quả tải ảnh"))?;
    if let Some(error) = answer["error"].as_str() {
        return Err(fail(error.chars().take(200).collect::<String>()));
    }
    let items = answer["items"].as_array().ok_or_else(|| fail("Không đọc được kết quả tải ảnh"))?;
    let (mut added, mut failed) = (Vec::new(), Vec::new());
    for (url, item) in urls.iter().zip(items.iter()) {
        let file = item["file"].as_str().unwrap_or_default();
        let result = if staged_name(file, "img") {
            let path = staging.join(file);
            match fs::symlink_metadata(&path) {
                Ok(metadata) if metadata.is_file() && !crate::product::is_redirect(&metadata) && metadata.len() <= MAX_REFERENCE_BYTES => {
                    fs::read(&path).map_err(|_| fail("Không đọc được ảnh vừa tải"))
                        .and_then(|bytes| store_reference(folder, &bytes, url, url))
                }
                Ok(_) => Err(fail("Ảnh vừa tải quá lớn hoặc không phải tệp thường")),
                Err(_) => Err(fail("Không thấy ảnh vừa tải")),
            }
        } else {
            let reason: String = item["error"].as_str().filter(|text| !text.trim().is_empty()).unwrap_or("Không tải được ảnh").chars().filter(|ch| !ch.is_control()).take(200).collect();
            Err(reason)
        };
        match result {
            Ok(value) => added.push(value),
            Err(error) => failed.push(json!({"url": url, "error": error})),
        }
    }
    Ok((added, failed))
}

/// Run `engine.dubflow.product.images --kind <kind>` for `urls` into `staging`, for at most `limit`; its JSON line.
pub(crate) fn download(staging: &Path, urls: &[String], kind: &str, limit: std::time::Duration) -> Result<String, String> {
    let root = version_root()?;
    let mut command = Command::new(root.join("runtime").join("python.exe"));
    command.current_dir(root.join("app"))
        .args(["-B", "-m", "engine.dubflow.product.images", "--kind", kind, "--out"]).arg(staging)
        .args(urls)
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let mut child = command.spawn().map_err(|error| fail(format!("Không chạy được bộ tải ảnh: {error}")))?;
    let started = std::time::Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(_)) => break,
            Ok(None) if started.elapsed() < limit => std::thread::sleep(std::time::Duration::from_millis(100)),
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return Err(fail("Tải quá lâu; hãy thử lại với ít mục hơn"));
            }
        }
    }
    let mut text = String::new();
    if let Some(mut stdout) = child.stdout.take() {
        use std::io::Read;
        stdout.by_ref().take(256 * 1024).read_to_string(&mut text).map_err(|_| fail("Không đọc được kết quả tải ảnh"))?;
    }
    Ok(text)
}

/// "Lưu vào dự án" in Nguồn sản phẩm (#1111): the photos the user kept from the product page are downloaded from the
/// image CDN allowlist only (`images.py`: https, no cookies, at most 20 MB, JPEG/PNG/WebP/BMP by their bytes), checked
/// again here like "Thêm ảnh mẫu…", and join the reference set. A photo that fails is named; the others are kept.
#[tauri::command]
pub async fn product_reference_fetch(dir: String, urls: Vec<String>) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    if urls.is_empty() || urls.len() > MAX_REFERENCES {
        return Err(fail("Chọn 1–10 ảnh mẫu"));
    }
    let urls = urls.iter().map(|url| allowed_url(url, &MEDIA_HOSTS).filter(|link| !link.is_empty())
        .ok_or_else(|| fail("Link ảnh không thuộc máy chủ ảnh Shopee/TikTok/Alibaba được phép (chỉ https)")))
        .collect::<Result<Vec<_>, _>>()?;
    let folder = inner_dir(&dir, "reference")?;
    let parent = inner_dir(&dir, FETCH_DIR)?;
    let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|time| time.as_nanos()).unwrap_or_default();
    let staging = parent.join(format!("{}-{stamp}", std::process::id()));
    fs::create_dir(&staging).map_err(|error| fail(format!("Không tạo được thư mục tạm: {error}")))?;
    let job = {
        let (staging, urls, folder) = (staging.clone(), urls.clone(), folder.clone());
        tauri::async_runtime::spawn_blocking(move || download(&staging, &urls, "image", FETCH_LIMIT).and_then(|answer| take_downloads(&staging, &folder, &urls, &answer)))
    };
    let outcome = job.await.map_err(|error| fail(error.to_string())).and_then(|result| result);
    // the folder was made fresh above and holds only the download's own files
    if crate::product::plain_dir(&staging) {
        let _ = fs::remove_dir_all(&staging);
    }
    let (added, failed) = outcome?;
    let count = added.len();
    let project = if added.is_empty() { read_file(&dir)? } else { add_references(&dir, added)? };
    let mut answer = reply(&dir, project);
    answer["added"] = json!(count);
    answer["failed"] = Value::Array(failed);
    Ok(answer)
}

/// "Bỏ" on a reference photo: out of the set, and its copy in `reference\` removed.
#[tauri::command]
pub fn product_reference_remove(dir: String, file: String) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    let project = update(&dir, |project| {
        let list = project["reference_images"].as_array().cloned().unwrap_or_default();
        if !list.iter().any(|item| item["file"] == file.as_str()) {
            return Err(fail("Không có ảnh mẫu này trong dự án"));
        }
        project["reference_images"] = Value::Array(list.into_iter().filter(|item| item["file"] != file.as_str()).collect());
        reset_checks(project);
        Ok(())
    })?;
    // the name was in the project's own list: `reference/<letters, digits, . _ ->`, so it stays in that folder
    if let Some(name) = file.strip_prefix("reference/").filter(|name| !name.is_empty() && !name.contains(['/', '\\']) && !name.starts_with('.')) {
        let path = dir.join("reference").join(name);
        if fs::symlink_metadata(&path).is_ok_and(|metadata| metadata.is_file() && !crate::product::is_redirect(&metadata)) {
            let _ = fs::remove_file(&path);
        }
    }
    Ok(reply(&dir, project))
}

/// "Tôi đã tự kiểm tra khớp mẫu, vẫn dùng" on one photo or clip (or taking that back): recorded as its `override`.
#[tauri::command]
pub fn product_match_override(dir: String, footage_id: String, confirmed: bool) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    let project = update(&dir, |project| {
        let item = project["footage_items"].as_array_mut().into_iter().flatten().find(|item| item["id"] == footage_id.as_str())
            .ok_or_else(|| fail("Không tìm thấy ảnh/clip này trong dự án"))?;
        item["match"]["override"] = json!(confirmed);
        if confirmed {
            item["use"] = json!(true);
        }
        Ok(())
    })?;
    Ok(reply(&dir, project))
}

/// The photos and clips of `visuals` the gate stops: from outside the user's folders, not MATCH or WARNING, not
/// confirmed by the user. Nothing is stopped while the project has no reference photos.
pub(crate) fn blocked(project: &Value, visuals: &[PathBuf]) -> Vec<(String, String)> {
    if project["reference_images"].as_array().is_none_or(Vec::is_empty) {
        return Vec::new();
    }
    let wanted: HashSet<String> = visuals.iter().map(|path| path.to_string_lossy().trim().to_lowercase()).collect();
    project["footage_items"].as_array().into_iter().flatten()
        .filter(|item| wanted.contains(&item["path"].as_str().unwrap_or_default().trim().to_lowercase()))
        .filter(|item| EXTERNAL_ORIGINS.contains(&item["origin"].as_str().unwrap_or_default()))
        .filter(|item| item["match"]["override"] != true && !["MATCH", "WARNING"].contains(&item["match"]["status"].as_str().unwrap_or_default()))
        .map(|item| (item["id"].as_str().unwrap_or_default().to_owned(),
                     Path::new(item["path"].as_str().unwrap_or_default()).file_name().map(|name| name.to_string_lossy().into_owned()).unwrap_or_default()))
        .collect()
}

/// The gate before a render from a project: refused while [`blocked`] finds anything, unless the user confirmed, which
/// is then recorded on each of those items.
pub(crate) fn gate(dir: &Path, visuals: &[PathBuf], confirmed: bool) -> Result<(), String> {
    let stopped = blocked(&read_file(dir)?, visuals);
    if stopped.is_empty() {
        return Ok(());
    }
    if !confirmed {
        let names: Vec<&str> = stopped.iter().take(3).map(|(_, name)| name.as_str()).collect();
        let more = if stopped.len() > 3 { format!(" và {} mục khác", stopped.len() - 3) } else { String::new() };
        return Err(fail(format!(
            "{} ảnh/clip lấy từ nguồn ngoài chưa được xác nhận khớp mẫu SKU ({}{more}). Hãy bấm “Kiểm định khớp mẫu”, bỏ chọn \
             clip không khớp, hoặc xác nhận “Tôi đã tự kiểm tra khớp mẫu, vẫn dựng”.", stopped.len(), names.join(", "))));
    }
    let ids: HashSet<String> = stopped.into_iter().map(|(id, _)| id).collect();
    update(dir, |project| {
        for item in project["footage_items"].as_array_mut().into_iter().flatten() {
            if ids.contains(item["id"].as_str().unwrap_or_default()) {
                item["match"]["override"] = json!(true);
            }
        }
        Ok(())
    }).map(|_| ())
}

fn footage_id(value: &str) -> bool {
    value.len() == 10 && value.starts_with("f-") && value[2..].bytes().all(|byte| byte.is_ascii_hexdigit())
}

fn request_id(value: &str) -> bool {
    value.starts_with("mcp-") && (8..=80).contains(&value.len()) && value.bytes().all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
}

fn status_of(work: &Path) -> Value {
    crate::engine_run::settle_if_abandoned(work, STOPPED);
    crate::product::read_small_json(&work.join("status.json"), STATUS_LIMIT).unwrap_or_else(|| json!({"schema_version": 1, "state": "NONE"}))
}

/// "Kiểm định khớp mẫu": check the project's photos and clips (`only` these ids when given) with the chosen AI.
#[tauri::command]
pub fn product_match_check(dir: String, ai: AiTranslation, only: Option<Vec<String>>, request_id: Option<String>) -> Result<(), String> {
    let dir = project_dir(&dir)?;
    let project = read_file(&dir)?;
    if project["reference_images"].as_array().is_none_or(Vec::is_empty) {
        return Err(fail("Dự án chưa có ảnh mẫu SKU: hãy bấm “Thêm ảnh mẫu…” trước khi kiểm định."));
    }
    if project["footage_items"].as_array().is_none_or(Vec::is_empty) {
        return Err(fail("Dự án chưa có ảnh hoặc clip để kiểm định."));
    }
    if only.as_ref().is_some_and(|ids| ids.is_empty() || ids.len() > MAX_FOOTAGE || !ids.iter().all(|id| footage_id(id))) {
        return Err(fail("Danh sách ảnh/clip cần kiểm định không hợp lệ"));
    }
    if request_id.as_deref().is_some_and(|id| !self::request_id(id)) {
        return Err(fail("Mã yêu cầu không hợp lệ"));
    }
    let route = crate::mastering::vision_route(&ai)?;
    let key = crate::ai_keys::job_key(&ai.provider)?.filter(|key| !key.trim().is_empty())
        .ok_or_else(|| fail("Chưa lưu khóa API cho nhà cung cấp AI đang chọn; hãy nhập khóa trong trang Bán hàng."))?;
    let work = inner_dir(&dir, MATCH_DIR)?;
    // one check at a time per project: the status file says RUNNING while it runs
    locked(&dir, || {
        if status_of(&work)["state"] == "RUNNING" {
            return Err(fail("Đang kiểm định khớp mẫu; hãy chờ xong hoặc bấm Dừng."));
        }
        let request = json!({"schema_version": 1, "ai": route, "only": only, "request_id": request_id});
        fs::write(work.join("request.json"), serde_json::to_vec(&request).map_err(|error| fail(error.to_string()))?)
            .map_err(|error| fail(format!("Không ghi được yêu cầu kiểm định: {error}")))?;
        let _ = fs::remove_file(work.join("cancel"));
        let running = json!({"schema_version": 1, "state": "RUNNING", "done": 0, "total": 0, "message": "Đang khởi động…", "request_id": request_id});
        fs::write(work.join("status.json"), serde_json::to_vec(&running).map_err(|error| fail(error.to_string()))?)
            .map_err(|error| fail(format!("Không ghi được trạng thái: {error}")))
    })?;
    spawn(&dir, &work, key)
}

fn spawn(dir: &Path, work: &Path, key: String) -> Result<(), String> {
    let root = version_root()?;
    let media = root.join("runtime").join("media");
    let mut command = Command::new(root.join("runtime").join("python.exe"));
    command.current_dir(root.join("app"))
        .args(["-B", "-m", "engine.dubflow.product.match", "--project"]).arg(dir)
        .arg("--request").arg(work.join("request.json"))
        .arg("--ffmpeg").arg(media.join("ffmpeg.exe"))
        .arg("--ffprobe").arg(media.join("ffprobe.exe"))
        .stdin(Stdio::null())
        .env(crate::ai_keys::JOB_KEY_ENV, key);
    let (stdout, stderr) = crate::engine_run::engine_output(work);
    command.stdout(stdout).stderr(stderr);
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    crate::engine_run::track(work);
    let mut child = match command.spawn() {
        Ok(child) => child,
        Err(error) => {
            crate::engine_run::settle_tracked(work, false, "Không chạy được bộ kiểm định");
            return Err(fail(format!("Không chạy được bộ kiểm định: {error}")));
        }
    };
    let work = work.to_path_buf();
    std::thread::spawn(move || {
        let exited_ok = child.wait().is_ok_and(|status| status.success());
        crate::engine_run::settle_tracked(&work, exited_ok, STOPPED);
    });
    Ok(())
}

/// The check's progress (`state` NONE before the first one).
#[tauri::command]
pub fn product_match_status(dir: String) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    let work = dir.join(MATCH_DIR);
    if !crate::product::plain_dir(&work) {
        return Ok(json!({"schema_version": 1, "state": "NONE"}));
    }
    Ok(status_of(&work))
}

/// "Dừng": the check stops after the item it is on; finished items keep their results.
#[tauri::command]
pub fn product_match_cancel(dir: String) -> Result<(), String> {
    let dir = project_dir(&dir)?;
    let work = dir.join(MATCH_DIR);
    if !crate::product::plain_dir(&work) {
        return Ok(());
    }
    fs::write(work.join("cancel"), b"").map_err(|error| fail(format!("Không dừng được: {error}")))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn images_are_known_by_their_bytes() {
        let mut png = vec![0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13];
        png.extend_from_slice(b"IHDR");
        png.extend_from_slice(&640u32.to_be_bytes());
        png.extend_from_slice(&480u32.to_be_bytes());
        assert_eq!(image_info(&png), Some(("png", 640, 480)));
        // a JPEG with an APP0 segment, then SOF0 (height 300, width 400)
        let jpeg = [0xFF, 0xD8, 0xFF, 0xE0, 0x00, 0x04, 0x4A, 0x46, 0xFF, 0xC0, 0x00, 0x11, 0x08, 0x01, 0x2C, 0x01, 0x90, 0x03];
        assert_eq!(image_info(&jpeg), Some(("jpg", 400, 300)));
        let mut webp = b"RIFF\0\0\0\0WEBPVP8X".to_vec();
        webp.extend_from_slice(&[0; 8]);
        webp.extend_from_slice(&[0xFF, 0x03, 0x00, 0x1F, 0x03, 0x00]); // 1024 × 800
        assert_eq!(image_info(&webp), Some(("webp", 1024, 800)));
        let mut bmp = b"BM".to_vec();
        bmp.extend_from_slice(&[0; 16]);
        bmp.extend_from_slice(&32i32.to_le_bytes());
        bmp.extend_from_slice(&(-16i32).to_le_bytes());
        assert_eq!(image_info(&bmp), Some(("bmp", 32, 16)));
        for bad in [&b"GIF89a......"[..], b"<svg xmlns=", b"\xFF\xD8\xFF", b"", b"RIFF\0\0\0\0WEBPXXXX"] {
            assert_eq!(image_info(bad), None);
        }
    }

    #[test]
    fn the_gate_stops_unchecked_external_footage_only_with_reference_photos() {
        let item = |path: &str, origin: &str, status: &str, confirmed: bool| json!({
            "id": "f-00000001", "path": path, "origin": origin, "use": true,
            "match": {"status": status, "override": confirmed}});
        let visuals = vec![PathBuf::from("D:\\Clip\\A.mp4"), PathBuf::from("D:\\Clip\\b.mp4"), PathBuf::from("D:\\Clip\\c.mp4"),
                           PathBuf::from("D:\\Clip\\d.mp4"), PathBuf::from("D:\\Clip\\e.mp4")];
        let mut project = json!({"reference_images": [{"file": "reference/a.jpg"}], "footage_items": [
            item("d:\\clip\\a.mp4", "discover", "UNCHECKED", false), item("D:\\Clip\\b.mp4", "local", "UNCHECKED", false),
            item("D:\\Clip\\c.mp4", "queue", "WARNING", false), item("D:\\Clip\\d.mp4", "1688", "MISMATCH", true),
            item("D:\\Clip\\e.mp4", "taobao", "MISMATCH", false), item("D:\\Clip\\unused.mp4", "taobao", "ERROR", false)]});
        let stopped: Vec<String> = blocked(&project, &visuals).into_iter().map(|(_, name)| name).collect();
        assert_eq!(stopped, ["a.mp4", "e.mp4"], "case-insensitive paths; local, WARNING, confirmed and unused items pass");
        project["reference_images"] = json!([]);
        assert!(blocked(&project, &visuals).is_empty(), "no reference photos, no gate");
    }

    #[test]
    fn downloaded_photos_are_checked_again_before_they_join_the_set() {
        let base = std::env::temp_dir().join(format!("dubflow-reference-fetch-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let (staging, folder) = (base.join("staging"), base.join("reference"));
        fs::create_dir_all(&staging).unwrap();
        fs::create_dir_all(&folder).unwrap();
        let mut png = vec![0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13];
        png.extend_from_slice(b"IHDR");
        png.extend_from_slice(&800u32.to_be_bytes());
        png.extend_from_slice(&600u32.to_be_bytes());
        fs::write(staging.join("01.img"), &png).unwrap();
        fs::write(staging.join("02.img"), b"<html>not an image</html>").unwrap();
        fs::write(base.join("outside.img"), &png).unwrap();
        let urls: Vec<String> = ["a", "b", "c", "d"].iter().map(|name| format!("https://down-vn.img.susercontent.com/file/{name}")).collect();
        let answer = json!({"schema_version": 1, "items": [
            {"file": "01.img", "error": ""}, {"file": "02.img", "error": ""},
            {"file": "../outside.img", "error": ""}, {"file": "", "error": "Máy chủ ảnh từ chối (HTTP 403)\u{0007}"}]});
        let (added, failed) = take_downloads(&staging, &folder, &urls, &answer.to_string()).unwrap();
        assert_eq!(added.len(), 1);
        assert_eq!((added[0]["w"].as_u64(), added[0]["h"].as_u64(), added[0]["from_url"].as_str()), (Some(800), Some(600), Some(urls[0].as_str())));
        assert!(folder.join(added[0]["file"].as_str().unwrap().trim_start_matches("reference/")).is_file());
        let reasons: Vec<&str> = failed.iter().map(|item| item["error"].as_str().unwrap()).collect();
        assert!(reasons[0].starts_with("Không phải ảnh JPEG"), "an HTML page is refused by its bytes");
        assert_eq!(reasons[1], "Không tải được ảnh", "a name outside the staging folder is never read");
        assert_eq!(reasons[2], "Máy chủ ảnh từ chối (HTTP 403)");
        assert!(take_downloads(&staging, &folder, &urls, "{\"error\": \"Chọn tối đa 10 ảnh\"}").unwrap_err().contains("tối đa 10"));
        assert!(take_downloads(&staging, &folder, &urls, "not json").is_err());
        assert!(staged_name("10.img", "img") && !staged_name("1.img", "img") && !staged_name("ab.img", "img") && !staged_name("01.jpg", "img"));
        assert!(staged_name("02.vid", "vid") && !staged_name("02.img", "vid") && !staged_name("../1.vid", "vid"));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn references_reset_the_checks_but_keep_confirmations() {
        let mut project = json!({"footage_items": [
            {"match": {"status": "MATCH", "override": false, "cache_key": "ab"}},
            {"match": {"status": "MISMATCH", "override": true, "cache_key": ""}},
            {"match": {"status": "UNCHECKED", "override": false, "cache_key": ""}}]});
        reset_checks(&mut project);
        let items = project["footage_items"].as_array().unwrap();
        assert!(items.iter().all(|item| item["match"]["status"] == "UNCHECKED"));
        assert_eq!(items[0]["match"]["reason_vi"], REFERENCES_CHANGED);
        assert_eq!(items[1]["match"]["override"], true);
        assert_eq!(items[2]["match"]["reason_vi"], json!(null), "an item never checked is left as it was");
    }
}
