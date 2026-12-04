//! Gói đăng bài (#1114): a project's finished run gets `<project>\post_package\<run>\` with titles A and B, a
//! description and hashtags for TikTok, Facebook Reels and YouTube Shorts, and `pinned_comment.txt` with the SKU name,
//! price and affiliate link exactly as `product.json` has them. `python -m engine.dubflow.product.post` writes it (the
//! render writes one when it finishes); these commands read it and make it again: offline, or from a draft the page
//! wrote with the user's own AI key (the key never comes here, only the draft, which the engine checks like its own).

use serde_json::{json, Value};
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

use crate::{display_path, fail, version_root, CREATE_NO_WINDOW};

pub(crate) const PACKAGE_DIR: &str = "post_package";
const MANIFEST: &str = "post_package.json";
const MAX_MANIFEST: u64 = 256 * 1024;
/// `post.py::MAX_DRAFT`
const MAX_DRAFT: usize = 64 * 1024;
const NOT_PROJECT: &str = "Video này không thuộc dự án sản phẩm nào; hãy bấm “Tạo dự án từ lần tạo này” trước";

/// The run (a checked product run folder), its project and the run's folder name.
fn project_run(output_dir: &str) -> Result<Option<(PathBuf, String)>, String> {
    let run = crate::product::product_dir(output_dir)?;
    let name = run.file_name().and_then(|name| name.to_str()).unwrap_or_default().to_owned();
    Ok(crate::product_project::project_of_run(&run).map(|project| (project, name)))
}

/// `<project>\post_package\<run>\post_package.json` as written: plain folders and a plain file only.
fn read_manifest(project: &Path, run: &str) -> Option<Value> {
    let base = project.join(PACKAGE_DIR);
    let folder = base.join(run);
    if !crate::product::plain_dir(&base) || !crate::product::plain_dir(&folder) {
        return None;
    }
    let path = folder.join(MANIFEST);
    let metadata = fs::symlink_metadata(&path).ok()?;
    if !metadata.is_file() || crate::edit::is_link(&metadata) || metadata.len() > MAX_MANIFEST {
        return None;
    }
    serde_json::from_slice::<Value>(&fs::read(&path).ok()?).ok().filter(|value| value["schema_version"] == 1)
}

/// What the page's AI may read about the run's product: never the affiliate link (the pinned comment takes it from
/// `product.json` itself).
fn product_of(project: &Path) -> Value {
    let stored = crate::product_project::read_file(project).unwrap_or_default();
    json!({"name": stored["name"], "price": stored["price"], "features": stored["features"], "audience": stored["target_audience"]})
}

/// The run's post package: `{"inProject", "package" (null until made), "folder", "product"}`.
#[tauri::command]
pub fn product_post_package(output_dir: String) -> Result<Value, String> {
    let Some((project, run)) = project_run(&output_dir)? else {
        return Ok(json!({"inProject": false, "package": null, "folder": "", "product": null}));
    };
    let folder = project.join(PACKAGE_DIR).join(&run);
    Ok(json!({"inProject": true, "package": read_manifest(&project, &run), "folder": display_path(&folder), "product": product_of(&project)}))
}

/// Makes the run's post package again: offline from the project, or from the page's AI `draft`. Replaces the one
/// there; refused (with the engine's reason) for a banned word, a link outside the pinned comment or a Shorts
/// "link below" call to action.
#[tauri::command]
pub async fn product_post_package_make(output_dir: String, draft: Option<Value>) -> Result<Value, String> {
    let (project, run) = project_run(&output_dir)?.ok_or_else(|| fail(NOT_PROJECT))?;
    let draft = match draft {
        Some(value) if value.is_object() => {
            let bytes = serde_json::to_vec(&value).map_err(|error| fail(error.to_string()))?;
            if bytes.len() > MAX_DRAFT {
                return Err(fail("Bản nháp gói đăng bài quá lớn"));
            }
            Some(bytes)
        }
        Some(_) => return Err(fail("Bản nháp gói đăng bài không hợp lệ")),
        None => None,
    };
    let root = version_root()?;
    let mut command = Command::new(root.join("runtime").join("python.exe"));
    command.current_dir(root.join("app"))
        .args(["-B", "-m", "engine.dubflow.product.post", "--project"]).arg(display_path(&project))
        .args(["--run", run.as_str()]);
    if draft.is_some() {
        command.arg("--draft-stdin");
    }
    command.stdin(if draft.is_some() { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(windows)]
    command.creation_flags(CREATE_NO_WINDOW);
    let output = tauri::async_runtime::spawn_blocking(move || {
        let mut child = command.spawn()?;
        if let (Some(bytes), Some(mut stdin)) = (draft, child.stdin.take()) {
            stdin.write_all(&bytes)?;
        }
        child.wait_with_output()
    })
    .await.map_err(|error| fail(error.to_string()))?
    .map_err(|error| fail(format!("Không chạy được bộ tạo gói đăng bài: {error}")))?;
    let result = parse_result(&String::from_utf8_lossy(&output.stdout))?;
    let folder = project.join(PACKAGE_DIR).join(&run);
    Ok(json!({"inProject": true, "package": result, "folder": display_path(&folder), "product": product_of(&project)}))
}

/// The engine's last line: the package, or its refusal as the error.
fn parse_result(stdout: &str) -> Result<Value, String> {
    let result = serde_json::from_str::<Value>(stdout.lines().last().unwrap_or_default()).ok().filter(Value::is_object)
        .ok_or_else(|| fail("Bộ tạo gói đăng bài không trả về dữ liệu"))?;
    if result["ok"] == true && result["package"].is_object() {
        return Ok(result["package"].clone());
    }
    let message = result["message"].as_str().filter(|text| !text.is_empty()).unwrap_or("Không tạo được gói đăng bài");
    Err(fail(message.chars().take(300).collect::<String>()))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn temp(name: &str) -> PathBuf {
        let base = std::env::temp_dir().join(format!("dubflow-post-{name}-{}-{}", std::process::id(),
            std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos()));
        fs::create_dir_all(&base).unwrap();
        base
    }

    #[test]
    fn reads_a_written_package_and_nothing_else() {
        let base = temp("read");
        let (project, _) = crate::product_project::create_in(&base, &json!({"name": "Nồi chiên 5L", "price": "299.000đ",
            "features": ["Ít dầu"], "affiliate_link": "https://s.shopee.vn/abc"}), "app").unwrap();
        let run = project.join("run-0123456789ab");
        fs::create_dir_all(run.join(".dubflow-work")).unwrap();
        let shown = product_post_package(display_path(&run)).unwrap();
        assert_eq!(shown["inProject"], true);
        assert!(shown["package"].is_null(), "none until made");
        assert!(shown["folder"].as_str().unwrap().ends_with("post_package\\run-0123456789ab"));
        assert_eq!(shown["product"], json!({"name": "Nồi chiên 5L", "price": "299.000đ", "features": ["Ít dầu"], "audience": ""}),
            "never the affiliate link");
        let folder = project.join(PACKAGE_DIR).join("run-0123456789ab");
        fs::create_dir_all(&folder).unwrap();
        fs::write(folder.join(MANIFEST), br#"{"schema_version":1,"run":"run-0123456789ab","pinned_comment":"x"}"#).unwrap();
        assert_eq!(product_post_package(display_path(&run)).unwrap()["package"]["pinned_comment"], "x");
        fs::write(folder.join(MANIFEST), br#"{"schema_version":2}"#).unwrap();
        assert!(product_post_package(display_path(&run)).unwrap()["package"].is_null(), "another version is not read");
        fs::write(folder.join(MANIFEST), vec![b' '; MAX_MANIFEST as usize + 1]).unwrap();
        assert!(read_manifest(&project, "run-0123456789ab").is_none(), "too large");
        // a run outside a project has no package
        let loose = base.join("DubFlow Output").join("Ban hang - x").join("run-aaaaaaaaaaaa");
        fs::create_dir_all(loose.join(".dubflow-work")).unwrap();
        assert_eq!(product_post_package(display_path(&loose)).unwrap()["inProject"], false);
        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn the_engine_answer_is_the_package_or_its_reason() {
        assert_eq!(parse_result("noise\n{\"ok\":true,\"package\":{\"run\":\"run-0123456789ab\"}}").unwrap()["run"], "run-0123456789ab");
        assert!(parse_result("{\"ok\":false,\"code\":\"BANNED_WORD\",\"message\":\"TikTok: có cụm từ\"}").unwrap_err().contains("TikTok: có cụm từ"));
        assert!(parse_result("").is_err());
        assert!(parse_result("{\"ok\":true}").is_err());
    }
}
