//! Footage a SKU project gathers from outside the user's own folders (ADR-0065, #1112).
//!
//! - **"Gắn vào SKU đang mở" in Khám phá.** A video found there downloads through Hàng đợi as before. Once it is
//!   finished, [`product_footage_import`] puts it in the project's `footage\` folder: a hard link where the volume
//!   allows, else a copy, so the queue's own file stays. It is recorded in `product.json` as origin `discover`, with
//!   the page it was found on.
//! - **Intro videos on a 1688 / Taobao page.** [`product_footage_fetch`] downloads the videos the user kept from
//!   `*.alicdn.com` / `cloud.video.taobao.com` only (`engine/dubflow/product/images.py --kind video`: no cookies,
//!   at most 300 MB each, MP4/MOV/WebM by their bytes) into a fresh folder under `.footage-fetch\`. Each one is checked
//!   again here (a plain file, its size, its first bytes), kept as `footage\<origin>-<sha256 16 hex>.<format>`, and
//!   recorded as origin `1688` or `taobao` with the page.
//! - **Videos on a Shopee product page** (#1160). The same download takes the shop's product video and buyers' review
//!   videos the user kept from Shopee's own video servers ([`SHOPEE_VIDEO_HOSTS`]), recorded as origin `shopee` with
//!   the product page.
//! - **Chinese keywords.** [`product_project_keywords`] keeps the titles read from those pages in
//!   `source_keywords_zh` (newest first, at most 10).
//!
//! A footage item from these origins must pass the match gate before a render when the project has reference photos
//! (`product_match::blocked`), as for every item from outside the user's own folders.

use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};

use crate::product_match::{download, inner_dir, reply, staged_name, EXTERNAL_ORIGINS};
use crate::product_project::{allowed_url, project_dir, read_file, update, MAX_FOOTAGE};
use crate::fail;

const FOOTAGE_DIR: &str = "footage";
const FETCH_DIR: &str = ".footage-fetch";
const CLIP_EXTENSIONS: [&str; 6] = ["mp4", "mov", "mkv", "webm", "avi", "m4v"];
/// 1688 / Taobao intro videos (`images.py::VIDEO_HOSTS`).
pub(crate) const VIDEO_HOSTS: [&str; 2] = ["*.alicdn.com", "cloud.video.taobao.com"];
/// Shopee's own video servers: the shop's product video and buyers' review videos (#1160, `images.py::VIDEO_HOSTS`).
pub(crate) const SHOPEE_VIDEO_HOSTS: [&str; 3] = ["*.vod.susercontent.com", "cvf.shopee.vn", "*.vod.shopee.com"];
const MAX_VIDEOS: usize = 5;
const MAX_VIDEO_BYTES: u64 = 300 * 1024 * 1024;
/// 120 s per video in `images.py`, plus starting Python.
const FETCH_LIMIT: std::time::Duration = std::time::Duration::from_secs(5 * 120 + 30);
const MAX_KEYWORDS: usize = 10;

/// The container by the first bytes: `mp4` / `mov` (an ISO `ftyp` box) or `webm` (EBML); None for anything else.
pub(crate) fn video_kind(head: &[u8]) -> Option<&'static str> {
    if head.get(4..8) == Some(b"ftyp") {
        return Some(if head.get(8..12) == Some(b"qt  ") { "mov" } else { "mp4" });
    }
    head.starts_with(&[0x1A, 0x45, 0xDF, 0xA3]).then_some("webm")
}

fn sha256_file(path: &Path) -> Result<String, String> {
    let mut file = fs::File::open(path).map_err(|_| fail("Không đọc được video vừa tải"))?;
    let mut hasher = Sha256::new();
    let mut buffer = vec![0u8; 1024 * 1024];
    loop {
        let read = file.read(&mut buffer).map_err(|_| fail("Không đọc được video vừa tải"))?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    Ok(hasher.finalize().iter().map(|byte| format!("{byte:02x}")).collect())
}

/// The page a footage item was found on, kept only when it is an allowed https page; "" otherwise.
fn page_link(value: &str) -> String {
    let hosts = [&crate::product_project::FOOTAGE_PAGE_HOSTS[..], &crate::product_project::SOURCE_HOSTS[..],
        &crate::product_project::SHOPEE_HOSTS[..]].concat();
    allowed_url(value, &hosts).unwrap_or_default()
}

/// The footage items join the project (a path already there is kept once); at most [`MAX_FOOTAGE`].
fn record(dir: &Path, items: Vec<Value>) -> Result<Value, String> {
    update(dir, |project| {
        let mut list = project["footage_items"].as_array().cloned().unwrap_or_default();
        for item in items {
            let key = item["path"].as_str().unwrap_or_default().to_lowercase();
            if !list.iter().any(|known| known["path"].as_str().is_some_and(|path| path.to_lowercase() == key)) {
                list.push(item);
            }
        }
        if list.len() > MAX_FOOTAGE {
            return Err(fail("Mỗi dự án có tối đa 200 ảnh/clip; hãy bỏ bớt trước khi thêm"));
        }
        project["footage_items"] = Value::Array(list);
        Ok(())
    })
}

/// Where `source` goes in `folder`: its own name (at most 120 characters before the extension), or the same name
/// with " (2)", " (3)"… when another file already has it. The same file already there (same size) is reused.
fn footage_target(folder: &Path, source: &Path) -> Result<(PathBuf, bool), String> {
    let stem: String = source.file_stem().map(|stem| stem.to_string_lossy().chars().take(120).collect()).unwrap_or_else(|| "video".into());
    let extension = source.extension().map(|value| value.to_string_lossy().to_ascii_lowercase()).unwrap_or_else(|| "mp4".into());
    let size = fs::metadata(source).map(|metadata| metadata.len()).map_err(|_| fail("Không đọc được video đã tải"))?;
    for number in 1..100 {
        let name = if number == 1 { format!("{stem}.{extension}") } else { format!("{stem} ({number}).{extension}") };
        let target = folder.join(name);
        match fs::symlink_metadata(&target) {
            Err(_) => return Ok((target, false)),
            Ok(metadata) if metadata.is_file() && !crate::edit::is_link(&metadata) && metadata.len() == size => return Ok((target, true)),
            Ok(_) => continue,
        }
    }
    Err(fail("Thư mục footage đã có quá nhiều video cùng tên"))
}

/// Put `source` at `target`: a hard link where the volume allows (instant, no extra space), else a copy.
fn place(source: &Path, target: &Path) -> Result<(), String> {
    if fs::hard_link(source, target).is_ok() {
        return Ok(());
    }
    let partial = target.with_extension("partial");
    fs::copy(source, &partial).and_then(|_| fs::rename(&partial, target)).map_err(|error| {
        let _ = fs::remove_file(&partial);
        fail(format!("Không chép được video vào thư mục footage: {error}"))
    })
}

/// "Gắn vào SKU đang mở" (Khám phá): the finished download joins the project's `footage\` and its footage list.
#[tauri::command]
pub async fn product_footage_import(dir: String, path: String, origin: String, page_url: String) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    if !EXTERNAL_ORIGINS.contains(&origin.as_str()) {
        return Err(fail("Nguồn của video không hợp lệ"));
    }
    let source = crate::product::plain_source_file(&path, "Video nguồn", &CLIP_EXTENSIONS)?;
    let folder = inner_dir(&dir, FOOTAGE_DIR)?;
    let target = tauri::async_runtime::spawn_blocking(move || {
        let (target, there) = footage_target(&folder, &source)?;
        if !there {
            place(&source, &target)?;
        }
        Ok::<_, String>(target)
    }).await.map_err(|error| fail(error.to_string()))??;
    let path = target.to_string_lossy().into_owned();
    let project = record(&dir, vec![json!({"path": path, "origin": origin, "page_url": page_link(&page_url), "use": true})])?;
    let mut answer = reply(&dir, project);
    answer["path"] = json!(path);
    Ok(answer)
}

/// The download's answer for videos: each `NN.vid` checked again and kept in `footage\` by its content.
fn take_videos(staging: &Path, folder: &Path, urls: &[String], origin: &str, answer: &str) -> Result<(Vec<PathBuf>, Vec<Value>), String> {
    let answer: Value = serde_json::from_str(answer.trim()).map_err(|_| fail("Không đọc được kết quả tải video"))?;
    if let Some(error) = answer["error"].as_str() {
        return Err(fail(error.chars().take(200).collect::<String>()));
    }
    let items = answer["items"].as_array().ok_or_else(|| fail("Không đọc được kết quả tải video"))?;
    let (mut added, mut failed) = (Vec::new(), Vec::new());
    for (url, item) in urls.iter().zip(items.iter()) {
        let file = item["file"].as_str().unwrap_or_default();
        let result = if staged_name(file, "vid") {
            let path = staging.join(file);
            match fs::symlink_metadata(&path) {
                Ok(metadata) if metadata.is_file() && !crate::edit::is_link(&metadata) && metadata.len() <= MAX_VIDEO_BYTES => {
                    let mut head = [0u8; 32];
                    let read = fs::File::open(&path).and_then(|mut handle| handle.read(&mut head)).unwrap_or(0);
                    match video_kind(&head[..read]) {
                        Some(format) => sha256_file(&path).and_then(|sha| {
                            let target = folder.join(format!("{origin}-{}.{format}", &sha[..16]));
                            if fs::symlink_metadata(&target).is_ok_and(|known| known.is_file()) {
                                let _ = fs::remove_file(&path);
                            } else {
                                fs::rename(&path, &target).map_err(|error| fail(format!("Không chuyển được video vào footage: {error}")))?;
                            }
                            Ok(target)
                        }),
                        None => Err(fail("Không phải video MP4, MOV hoặc WebM")),
                    }
                }
                Ok(_) => Err(fail("Video vừa tải quá lớn hoặc không phải tệp thường")),
                Err(_) => Err(fail("Không thấy video vừa tải")),
            }
        } else {
            Err(item["error"].as_str().filter(|text| !text.trim().is_empty()).unwrap_or("Không tải được video").chars().filter(|ch| !ch.is_control()).take(200).collect())
        };
        match result {
            Ok(path) => added.push(path),
            Err(error) => failed.push(json!({"url": url, "error": error})),
        }
    }
    Ok((added, failed))
}

/// The video servers of an origin and what the refusal names: 1688 / Taobao intro videos, or Shopee's product and
/// review videos.
fn video_hosts(origin: &str) -> Option<(&'static [&'static str], &'static str)> {
    match origin {
        "1688" | "taobao" => Some((&VIDEO_HOSTS, "Link video không thuộc alicdn.com / cloud.video.taobao.com (chỉ https)")),
        "shopee" => Some((&SHOPEE_VIDEO_HOSTS, "Link video không thuộc máy chủ video của Shopee (chỉ https)")),
        _ => None,
    }
}

/// "Lưu vào dự án" after "Lấy từ khóa & video từ trang" (1688 / Taobao) or after reading a Shopee product page: the
/// videos the user kept (1–5 links on the origin's video servers) join `footage\` and the footage list as `origin`
/// (1688, taobao or shopee) with `page_url`.
#[tauri::command]
pub async fn product_footage_fetch(dir: String, urls: Vec<String>, origin: String, page_url: String) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    let (hosts, refused) = video_hosts(&origin).ok_or_else(|| fail("Nguồn của video không hợp lệ"))?;
    if urls.is_empty() || urls.len() > MAX_VIDEOS {
        return Err(fail("Chọn 1–5 video"));
    }
    let urls = urls.iter().map(|url| allowed_url(url, hosts).filter(|link| !link.is_empty()).ok_or_else(|| fail(refused)))
        .collect::<Result<Vec<_>, _>>()?;
    let folder = inner_dir(&dir, FOOTAGE_DIR)?;
    let parent = inner_dir(&dir, FETCH_DIR)?;
    let stamp = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|time| time.as_nanos()).unwrap_or_default();
    let staging = parent.join(format!("{}-{stamp}", std::process::id()));
    fs::create_dir(&staging).map_err(|error| fail(format!("Không tạo được thư mục tạm: {error}")))?;
    let job = {
        let (staging, urls, folder, origin) = (staging.clone(), urls.clone(), folder.clone(), origin.clone());
        tauri::async_runtime::spawn_blocking(move || download(&staging, &urls, "video", FETCH_LIMIT)
            .and_then(|answer| take_videos(&staging, &folder, &urls, &origin, &answer)))
    };
    let outcome = job.await.map_err(|error| fail(error.to_string())).and_then(|result| result);
    // the folder was made fresh above and holds only the download's own files
    if crate::product::plain_dir(&staging) {
        let _ = fs::remove_dir_all(&staging);
    }
    let (added, failed) = outcome?;
    let page = page_link(&page_url);
    let paths: Vec<String> = added.iter().map(|path| path.to_string_lossy().into_owned()).collect();
    let project = if paths.is_empty() {
        read_file(&dir)?
    } else {
        record(&dir, paths.iter().map(|path| json!({"path": path, "origin": origin, "page_url": page, "use": true})).collect())?
    };
    let mut answer = reply(&dir, project);
    answer["added"] = json!(paths);
    answer["failed"] = Value::Array(failed);
    Ok(answer)
}

/// "Lưu vào dự án" after "Lấy từ khóa & video từ trang": the Chinese titles the user kept join `source_keywords_zh`
/// (newest first, each once, at most 10).
#[tauri::command]
pub fn product_project_keywords(dir: String, keywords: Vec<String>) -> Result<Value, String> {
    let dir = project_dir(&dir)?;
    if keywords.is_empty() || keywords.len() > MAX_KEYWORDS {
        return Err(fail("Chọn 1–10 từ khóa"));
    }
    let project = update(&dir, |project| {
        let mut list: Vec<Value> = keywords.iter().map(|keyword| json!(keyword)).collect();
        for known in project["source_keywords_zh"].as_array().cloned().unwrap_or_default() {
            if !list.contains(&known) {
                list.push(known);
            }
        }
        list.truncate(MAX_KEYWORDS);
        project["source_keywords_zh"] = Value::Array(list);
        Ok(())
    })?;
    Ok(reply(&dir, project))
}

/// "Mở thư mục ảnh mẫu" (Nguồn sản phẩm, 1688 / Taobao): the project's `reference\` folder in Explorer, for the page's
/// own "search by image" picker or a drag onto the page. The project and the folder are checked (no junction or
/// symlink); the folder is made when the project has none yet.
#[tauri::command]
pub fn product_reference_folder(dir: String) -> Result<(), String> {
    let dir = project_dir(&dir)?;
    let folder = inner_dir(&dir, "reference")?;
    #[cfg(windows)]
    {
        std::process::Command::new("explorer.exe").arg(crate::display_path(&folder)).spawn()
            .map_err(|error| fail(format!("Không mở được thư mục ảnh mẫu: {error}")))?;
    }
    #[cfg(not(windows))]
    let _ = folder;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn each_origin_downloads_from_its_own_video_servers() {
        let allowed = |origin: &str, url: &str| video_hosts(origin).is_some_and(|(hosts, _)| allowed_url(url, hosts).is_some_and(|link| !link.is_empty()));
        assert!(allowed("shopee", "https://down-tx-vn.vod.susercontent.com/api/v4/11110105/mms/vn-11110105-6ke15-x.16000081.mp4"));
        assert!(allowed("shopee", "https://cvf.shopee.vn/file/api/v4/11110105/mms/vn-11110105-6ke15-x.16000081.mp4"));
        assert!(allowed("shopee", "https://play-ws.vod.shopee.com/c3/98934353/103/x.mp4"));
        assert!(allowed("1688", "https://cloud.video.taobao.com/play/u/1/p/1/e/6/t/1/1.mp4"));
        for (origin, url) in [("shopee", "https://cloud.video.taobao.com/x.mp4"), ("1688", "https://cvf.shopee.vn/file/x.mp4"),
            ("shopee", "https://down-vn.img.susercontent.com/file/x"), ("shopee", "http://cvf.shopee.vn/file/x.mp4"),
            ("shopee", "https://cvf.shopee.vn.evil.com/x.mp4"), ("shopee", "https://vod.susercontent.com/x.mp4")] {
            assert!(!allowed(origin, url), "{origin} {url}");
        }
        assert!(video_hosts("discover").is_none() && video_hosts("local").is_none(), "only the three page origins download here");
        assert_eq!(page_link("https://shopee.vn/product/1/22372027456"), "https://shopee.vn/product/1/22372027456");
    }

    #[test]
    fn videos_are_known_by_their_bytes() {
        assert_eq!(video_kind(b"\0\0\0\x20ftypisom\0\0"), Some("mp4"));
        assert_eq!(video_kind(b"\0\0\0\x14ftypqt  \0\0"), Some("mov"));
        assert_eq!(video_kind(&[0x1A, 0x45, 0xDF, 0xA3, 0, 0]), Some("webm"));
        for bad in [&b"#EXTM3U\n"[..], b"<html>", b"", b"\x89PNG\r\n\x1a\n"] {
            assert_eq!(video_kind(bad), None);
        }
    }

    #[test]
    fn downloaded_videos_are_checked_again_and_kept_by_their_content() {
        let base = std::env::temp_dir().join(format!("dubflow-footage-fetch-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let (staging, folder) = (base.join("staging"), base.join("footage"));
        fs::create_dir_all(&staging).unwrap();
        fs::create_dir_all(&folder).unwrap();
        let mp4 = [&b"\0\0\0\x20ftypisom"[..], &[0u8; 64][..]].concat();
        fs::write(staging.join("01.vid"), &mp4).unwrap();
        fs::write(staging.join("02.vid"), b"#EXTM3U\n#EXT-X-VERSION:3").unwrap();
        let urls: Vec<String> = ["a", "b", "c"].iter().map(|name| format!("https://cloud.video.taobao.com/{name}.mp4")).collect();
        let answer = json!({"items": [{"file": "01.vid"}, {"file": "02.vid"}, {"file": "", "error": "Máy chủ video từ chối (HTTP 403)"}]});
        let (added, failed) = take_videos(&staging, &folder, &urls, "1688", &answer.to_string()).unwrap();
        assert_eq!(added.len(), 1);
        let name = added[0].file_name().unwrap().to_string_lossy().into_owned();
        assert!(name.starts_with("1688-") && name.ends_with(".mp4") && name.len() == "1688-".len() + 16 + 4, "{name}");
        assert!(added[0].is_file() && !staging.join("01.vid").exists(), "moved into footage");
        let reasons: Vec<&str> = failed.iter().map(|item| item["error"].as_str().unwrap()).collect();
        assert_eq!(reasons, ["Không phải video MP4, MOV hoặc WebM", "Máy chủ video từ chối (HTTP 403)"]);
        assert!(take_videos(&staging, &folder, &urls, "1688", "{\"error\": \"Chọn tối đa 5 video\"}").unwrap_err().contains("5 video"));
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn an_import_keeps_its_name_and_reuses_the_same_file() {
        let base = std::env::temp_dir().join(format!("dubflow-footage-import-{}", std::process::id()));
        let _ = fs::remove_dir_all(&base);
        let folder = base.join("footage");
        fs::create_dir_all(&folder).unwrap();
        let source = base.join("空气炸锅 开箱.mp4");
        fs::write(&source, b"video bytes").unwrap();
        let (target, there) = footage_target(&folder, &source).unwrap();
        assert_eq!((target.file_name().unwrap().to_string_lossy().into_owned(), there), ("空气炸锅 开箱.mp4".to_owned(), false));
        place(&source, &target).unwrap();
        assert_eq!(fs::read(&target).unwrap(), b"video bytes");
        assert!(footage_target(&folder, &source).unwrap().1, "the same file (same size) is reused");
        // another download of the same name (the first one is hard-linked into footage\, so it is not rewritten)
        let other_source = base.join("other").join("空气炸锅 开箱.mp4");
        fs::create_dir_all(other_source.parent().unwrap()).unwrap();
        fs::write(&other_source, b"another, longer video").unwrap();
        let (other, there) = footage_target(&folder, &other_source).unwrap();
        assert_eq!((other.file_name().unwrap().to_string_lossy().into_owned(), there), ("空气炸锅 开箱 (2).mp4".to_owned(), false));
        assert_eq!(page_link("https://detail.1688.com/offer/1.html"), "https://detail.1688.com/offer/1.html");
        assert_eq!(page_link("https://www.douyin.com/video/7300000000000000000"), "https://www.douyin.com/video/7300000000000000000");
        assert_eq!(page_link("https://evil.com/x"), "");
        let _ = fs::remove_dir_all(&base);
    }
}
