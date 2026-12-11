//! DubFlow's MCP server for Google Antigravity (the Antigravity app, Antigravity CLI `agy` and Antigravity IDE all
//! read `~/.gemini/config/mcp_config.json`), with the same reach as Claude and Codex: every tool, run without asking,
//! long calls allowed.
//!
//! Antigravity asks before every MCP call that no permission rule allows, and a headless CLI run denies it. "Thêm vào
//! Antigravity" sets `mcpServers.dubflow` for this install and adds `mcp(dubflow/*)` to the allow list in
//! `~/.gemini/config/config.json` (`userSettings.globalPermissionGrants.allow`, read by the app and the CLI), and to
//! `permissions.allow` of the CLI's own `~/.gemini/antigravity-cli/settings.json` when that file exists. The rest of
//! each file is kept; the file it replaced is saved next to it as `<name>.dubflow-bak`. A user's Ask or Deny rule
//! covering DubFlow (`mcp(*)`) is left as the user set it, and the pane says Antigravity still asks.

use serde_json::{json, Map, Value};
use std::fs;
use std::path::{Path, PathBuf};

use crate::codex_mcp::{plain, MAX_CONFIG};
use crate::{display_path, fail};

/// The server's name in Antigravity, as in Claude and Codex.
pub(crate) const SERVER: &str = "dubflow";
/// Every DubFlow tool without a prompt (Antigravity's `mcp(server/*)` rule).
pub(crate) const GRANT: &str = "mcp(dubflow/*)";
/// Antigravity's limit for connecting and for each call (default 300 s and 180 s): one hour, for the documentary tools
/// that work before they answer.
pub(crate) const TIMEOUT_SECONDS: i64 = 3600;

/// Antigravity's files under `~/.gemini`.
struct Files {
    mcp: PathBuf,
    app: PathBuf,
    cli: PathBuf,
}

fn files(gemini: &Path) -> Files {
    Files {
        mcp: gemini.join("config").join("mcp_config.json"),
        app: gemini.join("config").join("config.json"),
        cli: gemini.join("antigravity-cli").join("settings.json"),
    }
}

/// `%USERPROFILE%\.gemini`, where Antigravity keeps its settings.
pub(crate) fn gemini_home() -> Result<PathBuf, String> {
    let profile = std::env::var_os("USERPROFILE").filter(|profile| !profile.is_empty()).ok_or_else(|| fail("Không tìm thấy thư mục người dùng"))?;
    Ok(PathBuf::from(profile).join(".gemini"))
}

/// `mcpServers.dubflow` for the install at `root` (`…\versions\<version>`).
fn server_entry(root: &Path) -> Value {
    json!({
        "command": display_path(&root.join("runtime").join("python.exe")),
        "args": ["-B", "-m", "engine.dubflow.mcp"],
        "env": {"PYTHONPATH": display_path(&root.join("app"))},
        "timeoutSeconds": TIMEOUT_SECONDS,
    })
}

/// The `mcp_config.json` to paste by hand (with `mcp(dubflow/*)` allowed in Antigravity's permissions).
pub(crate) fn config_text(root: &Path) -> String {
    serde_json::to_string_pretty(&json!({"mcpServers": {SERVER: server_entry(root)}})).unwrap_or_default()
}

/// A JSON object file: `None` when there is none; refused when it or its folder is a link, it is too large, not JSON
/// or not an object.
fn read_object(path: &Path) -> Result<Option<Map<String, Value>>, String> {
    let folder = path.parent().ok_or_else(|| fail("Đường dẫn cài đặt của Antigravity không hợp lệ"))?;
    if !plain(folder, true)? || !plain(path, false)? {
        return Ok(None);
    }
    if fs::metadata(path).map(|found| found.len()).unwrap_or(0) > MAX_CONFIG {
        return Err(fail(format!("{} quá lớn để DubFlow sửa; hãy sửa bằng tay", display_path(path))));
    }
    let text = fs::read_to_string(path).map_err(|error| fail(format!("Không đọc được {}: {error}", display_path(path))))?;
    if text.trim().is_empty() {
        return Ok(Some(Map::new()));
    }
    match serde_json::from_str::<Value>(text.trim_start_matches('\u{feff}')) {
        Ok(Value::Object(map)) => Ok(Some(map)),
        Ok(_) => Err(fail(format!("{} không phải một đối tượng JSON; hãy sửa tay trước", display_path(path)))),
        Err(error) => Err(fail(format!("{} đang sai cú pháp JSON, hãy sửa tay trước: {error}", display_path(path)))),
    }
}

/// The object `key` of `map`, made when missing; refused when it is something else.
fn object_at<'a>(map: &'a mut Map<String, Value>, key: &str, file: &Path) -> Result<&'a mut Map<String, Value>, String> {
    map.entry(key).or_insert_with(|| Value::Object(Map::new())).as_object_mut()
        .ok_or_else(|| fail(format!("Mục {key} trong {} không phải dạng đối tượng; hãy sửa tay rồi thử lại", display_path(file))))
}

/// `mcp(dubflow/*)` added to the `allow` list of a permission block (`{allow, ask, deny}`); false when it was there.
fn allow_dubflow(block: &mut Map<String, Value>, file: &Path) -> Result<bool, String> {
    let list = block.entry("allow").or_insert_with(|| Value::Array(Vec::new())).as_array_mut()
        .ok_or_else(|| fail(format!("Danh sách allow trong {} không phải dạng mảng; hãy sửa tay rồi thử lại", display_path(file))))?;
    if list.iter().any(|rule| rule.as_str() == Some(GRANT)) {
        return Ok(false);
    }
    list.push(Value::String(GRANT.to_string()));
    Ok(true)
}

/// A rule that matches DubFlow's tools: `mcp(*)`, `mcp(dubflow/*)` or one `mcp(dubflow/<tool>)`.
fn covers_dubflow(rule: &str) -> bool {
    let rule: String = rule.chars().filter(|c| !c.is_whitespace()).collect();
    rule == "mcp(*)" || rule.starts_with("mcp(dubflow/")
}

/// Whether a permission block lets every DubFlow tool run (`mcp(dubflow/*)` or `mcp(*)` allowed) and whether an Ask or
/// Deny rule covers one (it wins over Allow).
fn grant_of(block: Option<&Value>) -> (bool, bool) {
    let rules = |list: &str| -> Vec<String> {
        block.and_then(|block| block.get(list)).and_then(Value::as_array).map(|items| items.iter().filter_map(Value::as_str)
            .map(|rule| rule.chars().filter(|c| !c.is_whitespace()).collect()).collect()).unwrap_or_default()
    };
    let allowed = rules("allow").iter().any(|rule| rule == GRANT || rule == "mcp(*)");
    let held = ["ask", "deny"].iter().any(|list| rules(list).iter().any(|rule| covers_dubflow(rule)));
    (allowed, held)
}

/// Write `value` to `path` as JSON, saving the file it replaces (if any) as `<name>.dubflow-bak` first.
fn write_object(path: &Path, value: &Map<String, Value>, existed: bool) -> Result<Option<PathBuf>, String> {
    let name = path.file_name().map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();
    let backup = path.with_file_name(format!("{name}.dubflow-bak"));
    if existed {
        plain(&backup, false)?;
        fs::copy(path, &backup).map_err(|error| fail(format!("Không sao lưu được {}: {error}", display_path(path))))?;
    }
    let partial = path.with_file_name(format!("{name}.dubflow-partial"));
    plain(&partial, false)?;
    let text = serde_json::to_string_pretty(value).map_err(|_| fail("Không tạo được cài đặt cho Antigravity"))? + "\n";
    fs::write(&partial, text.as_bytes()).and_then(|()| fs::rename(&partial, path)).map_err(|error| {
        let _ = fs::remove_file(&partial);
        fail(format!("Không ghi được {}: {error}", display_path(path)))
    })?;
    Ok(existed.then_some(backup))
}

/// DubFlow's server and `mcp(dubflow/*)` in Antigravity's files under `gemini` for the install at `root`. Every file is
/// read and checked before any is written, so a refused file leaves all of them as they were.
pub(crate) fn install(gemini: &Path, root: &Path) -> Result<Value, String> {
    let paths = files(gemini);
    let config = paths.mcp.parent().ok_or_else(|| fail("Đường dẫn cài đặt của Antigravity không hợp lệ"))?;
    if !plain(gemini, true)? {
        fs::create_dir_all(gemini).map_err(|error| fail(format!("Không tạo được {}: {error}", display_path(gemini))))?;
        plain(gemini, true)?;
    }
    if !plain(config, true)? {
        fs::create_dir(config).map_err(|error| fail(format!("Không tạo được {}: {error}", display_path(config))))?;
        plain(config, true)?;
    }

    let found = read_object(&paths.mcp)?;
    let mcp_existed = found.is_some();
    let mut mcp = found.unwrap_or_default();
    let servers = object_at(&mut mcp, "mcpServers", &paths.mcp)?;
    let replaced = servers.contains_key(SERVER);
    servers.insert(SERVER.to_string(), server_entry(root));

    let found = read_object(&paths.app)?;
    let app_existed = found.is_some();
    let mut app = found.unwrap_or_default();
    let grants = object_at(object_at(&mut app, "userSettings", &paths.app)?, "globalPermissionGrants", &paths.app)?;
    let app_changed = allow_dubflow(grants, &paths.app)?;

    let mut cli = read_object(&paths.cli)?;
    let cli_changed = match cli.as_mut() {
        Some(settings) => allow_dubflow(object_at(settings, "permissions", &paths.cli)?, &paths.cli)?,
        None => false,
    };

    let backup = write_object(&paths.mcp, &mcp, mcp_existed)?;
    let mut allowed_in = Vec::new();
    if app_changed || !app_existed {
        write_object(&paths.app, &app, app_existed)?;
    }
    allowed_in.push(display_path(&paths.app));
    if let Some(settings) = cli.as_ref() {
        if cli_changed {
            write_object(&paths.cli, settings, true)?;
        }
        allowed_in.push(display_path(&paths.cli));
    }
    Ok(json!({"path": display_path(&paths.mcp), "backup": backup.map(|path| display_path(&path)), "replaced": replaced,
              "grant": GRANT, "allowed_in": allowed_in}))
}

/// Whether Antigravity runs DubFlow from the install at `root` with every tool and no prompt: `current`; `limited`
/// when its calls are not allowed (or an Ask/Deny rule holds them), tools are left out or the server is off; `other`
/// when it runs another DubFlow (with that `version`); `missing`; `unreadable` (with why).
pub(crate) fn state(gemini: &Path, root: &Path) -> Value {
    let paths = files(gemini);
    let path = display_path(&paths.mcp);
    let mcp = match read_object(&paths.mcp) {
        Ok(Some(mcp)) => mcp,
        Ok(None) => return json!({"state": "missing", "path": path}),
        Err(error) => return json!({"state": "unreadable", "path": path, "error": error}),
    };
    let Some(server) = mcp.get("mcpServers").and_then(|servers| servers.get(SERVER)) else {
        return json!({"state": "missing", "path": path});
    };
    let command = server.get("command").and_then(Value::as_str).unwrap_or("");
    let version = Path::new(command).parent().and_then(Path::parent).and_then(Path::file_name)
        .map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();
    if !command.eq_ignore_ascii_case(&display_path(&root.join("runtime").join("python.exe"))) {
        return json!({"state": "other", "path": path, "version": version});
    }
    let open = server.get("disabled").and_then(Value::as_bool) != Some(true) && server.get("enabledTools").is_none()
        && server.get("disabledTools").map_or(true, |tools| tools.as_array().is_some_and(Vec::is_empty));
    let app = read_object(&paths.app).ok().flatten();
    let cli = read_object(&paths.cli).ok().flatten();
    let (app_allowed, app_held) = grant_of(app.as_ref().and_then(|app| app.get("userSettings")).and_then(|settings| settings.get("globalPermissionGrants")));
    let (cli_allowed, cli_held) = grant_of(cli.as_ref().and_then(|cli| cli.get("permissions")));
    let full = open && (app_allowed || cli_allowed) && !app_held && !cli_held;
    json!({"state": if full { "current" } else { "limited" }, "path": path, "version": version, "held": app_held || cli_held})
}

/// What Cài đặt › Agent AI (MCP) shows for Antigravity: the entry to paste and whether Antigravity runs this install.
#[tauri::command]
pub fn antigravity_mcp_connection() -> Result<Value, String> {
    let root = crate::version_root()?;
    Ok(json!({"config": config_text(&root), "grant": GRANT, "antigravity": state(&gemini_home()?, &root)}))
}

/// "Thêm vào Antigravity": DubFlow's server and `mcp(dubflow/*)` in Antigravity's files, then what Antigravity reads.
#[tauri::command]
pub fn antigravity_mcp_install() -> Result<Value, String> {
    let root = crate::version_root()?;
    let gemini = gemini_home()?;
    let mut done = install(&gemini, &root)?;
    done["antigravity"] = state(&gemini, &root);
    Ok(done)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn root() -> PathBuf {
        PathBuf::from(r"D:\Tools\DubFlow\versions\9.9.9")
    }

    fn folder(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("dubflow-antigravity-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        dir
    }

    fn read(path: &Path) -> Value {
        serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap()
    }

    #[test]
    fn the_entry_runs_every_tool_for_an_hour() {
        let text: Value = serde_json::from_str(&config_text(&root())).unwrap();
        let server = &text["mcpServers"]["dubflow"];
        assert!(server["command"].as_str().unwrap().ends_with(r"9.9.9\runtime\python.exe"));
        assert_eq!(server["args"], json!(["-B", "-m", "engine.dubflow.mcp"]));
        assert!(server["env"]["PYTHONPATH"].as_str().unwrap().ends_with(r"9.9.9\app"));
        assert_eq!(server["timeoutSeconds"], json!(3600));
        for key in ["disabled", "enabledTools", "disabledTools"] {
            assert!(server.get(key).is_none(), "{key}: no tool left out");
        }
        assert_eq!(server.as_object().unwrap().len(), 4, "nothing else, no key or login");
    }

    #[test]
    fn install_sets_the_server_and_the_grant_and_keeps_the_rest() {
        let gemini = folder("install").join(".gemini");
        let paths = files(&gemini);
        // A fresh Antigravity: the folders and both files are made; no CLI settings file, none made.
        let first = install(&gemini, &root()).unwrap();
        assert_eq!(first["replaced"], json!(false));
        assert!(first["backup"].is_null());
        assert_eq!(read(&paths.app)["userSettings"]["globalPermissionGrants"]["allow"], json!(["mcp(dubflow/*)"]));
        assert!(!paths.cli.exists());
        assert_eq!(state(&gemini, &root())["state"], json!("current"));
        // The user's own servers and settings, an old DubFlow entry, and the CLI's settings.
        fs::write(&paths.mcp, r#"{"mcpServers": {"github": {"command": "npx", "args": ["-y", "gh"]},
            "dubflow": {"command": "C:\\old\\runtime\\python.exe", "disabledTools": ["narrate"]}}, "extra": 1}"#).unwrap();
        let app = r#"{"userSettings": {"artifactReviewMode": "ARTIFACT_REVIEW_MODE_TURBO", "remoteControlHostname": "pc",
            "globalPermissionGrants": {"allow": ["command(npm run)", "execute_url(localhost)"]}}}"#;
        fs::write(&paths.app, app).unwrap();
        fs::create_dir_all(paths.cli.parent().unwrap()).unwrap();
        fs::write(&paths.cli, r#"{"artifactReviewPolicy": "always-proceed", "permissions": {"allow": ["read_file(D:/x)"]}}"#).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("other"));
        let second = install(&gemini, &root()).unwrap();
        assert_eq!(second["replaced"], json!(true));
        assert!(second["backup"].as_str().unwrap().ends_with("mcp_config.json.dubflow-bak"));
        assert_eq!(fs::read_to_string(paths.app.with_file_name("config.json.dubflow-bak")).unwrap(), app);
        let mcp = read(&paths.mcp);
        assert_eq!(mcp["mcpServers"]["github"]["command"], json!("npx"));
        assert_eq!(mcp["extra"], json!(1));
        assert!(mcp["mcpServers"]["dubflow"].get("disabledTools").is_none(), "the old filter is gone: every tool");
        let settings = read(&paths.app)["userSettings"].clone();
        assert_eq!(settings["artifactReviewMode"], json!("ARTIFACT_REVIEW_MODE_TURBO"));
        assert_eq!(settings["remoteControlHostname"], json!("pc"));
        assert_eq!(settings["globalPermissionGrants"]["allow"], json!(["command(npm run)", "execute_url(localhost)", "mcp(dubflow/*)"]));
        let cli = read(&paths.cli);
        assert_eq!(cli["artifactReviewPolicy"], json!("always-proceed"));
        assert_eq!(cli["permissions"]["allow"], json!(["read_file(D:/x)", "mcp(dubflow/*)"]));
        assert_eq!(state(&gemini, &root())["state"], json!("current"));
        assert_eq!(state(&gemini, &root())["version"], json!("9.9.9"));
        // Running it again adds no second grant.
        install(&gemini, &root()).unwrap();
        assert_eq!(read(&paths.app)["userSettings"]["globalPermissionGrants"]["allow"].as_array().unwrap().len(), 3);
        assert_eq!(read(&paths.cli)["permissions"]["allow"].as_array().unwrap().len(), 2);
        assert!(!paths.mcp.with_file_name("mcp_config.json.dubflow-partial").exists());
        fs::remove_dir_all(gemini.parent().unwrap()).unwrap();
    }

    #[test]
    fn an_ask_or_deny_rule_or_a_filter_is_less_than_full_access() {
        let gemini = folder("limited").join(".gemini");
        let paths = files(&gemini);
        install(&gemini, &root()).unwrap();
        // The user's Ask rule for every MCP tool wins over Allow: DubFlow does not remove it, the pane says so.
        let mut app = read(&paths.app);
        app["userSettings"]["globalPermissionGrants"]["ask"] = json!(["mcp(*)"]);
        fs::write(&paths.app, app.to_string()).unwrap();
        let held = state(&gemini, &root());
        assert_eq!(held["state"], json!("limited"));
        assert_eq!(held["held"], json!(true));
        install(&gemini, &root()).unwrap();
        assert_eq!(read(&paths.app)["userSettings"]["globalPermissionGrants"]["ask"], json!(["mcp(*)"]), "the user's rule stays");
        app["userSettings"]["globalPermissionGrants"] = json!({"allow": [], "deny": ["mcp(dubflow/delete_profile)"]});
        fs::write(&paths.app, app.to_string()).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("limited"));
        // No grant at all, or the server turned off.
        app["userSettings"]["globalPermissionGrants"] = json!({"allow": ["mcp(other/*)"]});
        fs::write(&paths.app, app.to_string()).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("limited"));
        install(&gemini, &root()).unwrap();
        let mut mcp = read(&paths.mcp);
        mcp["mcpServers"]["dubflow"]["disabled"] = json!(true);
        fs::write(&paths.mcp, mcp.to_string()).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("limited"));
        // mcp(*) allowed covers DubFlow too.
        install(&gemini, &root()).unwrap();
        app["userSettings"]["globalPermissionGrants"] = json!({"allow": ["mcp(*)"]});
        fs::write(&paths.app, app.to_string()).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("current"));
        fs::remove_dir_all(gemini.parent().unwrap()).unwrap();
    }

    #[test]
    fn a_broken_or_odd_file_leaves_every_file_alone() {
        let gemini = folder("broken").join(".gemini");
        let paths = files(&gemini);
        fs::create_dir_all(paths.mcp.parent().unwrap()).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("missing"));
        fs::write(&paths.mcp, "{\"mcpServers\": ").unwrap();
        assert!(install(&gemini, &root()).unwrap_err().contains("sai cú pháp JSON"));
        assert_eq!(state(&gemini, &root())["state"], json!("unreadable"));
        assert!(!paths.app.exists(), "nothing written when one file is refused");
        fs::write(&paths.mcp, "{\"mcpServers\": []}").unwrap();
        assert!(install(&gemini, &root()).unwrap_err().contains("không phải dạng đối tượng"));
        fs::write(&paths.mcp, "{}").unwrap();
        fs::write(&paths.app, "{\"userSettings\": {\"globalPermissionGrants\": {\"allow\": \"mcp(*)\"}}}").unwrap();
        assert!(install(&gemini, &root()).unwrap_err().contains("không phải dạng mảng"));
        assert_eq!(fs::read_to_string(&paths.mcp).unwrap(), "{}", "the server is not added when the grant cannot be");
        // An empty file (or one with a byte-order mark) is an empty object.
        fs::write(&paths.mcp, "").unwrap();
        fs::write(&paths.app, "\u{feff}{}").unwrap();
        install(&gemini, &root()).unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("current"));
        assert!(!paths.mcp.with_file_name("config.json.dubflow-partial").exists());
        fs::remove_dir_all(gemini.parent().unwrap()).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn a_linked_config_folder_or_file_is_refused() {
        let base = folder("links");
        let gemini = base.join(".gemini");
        let target = base.join("elsewhere");
        fs::create_dir_all(&target).unwrap();
        fs::create_dir_all(&gemini).unwrap();
        let link = gemini.join("config");
        let made = std::process::Command::new("cmd").args(["/C", "mklink", "/J"]).arg(&link).arg(&target).output().unwrap();
        assert!(made.status.success());
        assert!(install(&gemini, &root()).unwrap_err().contains("junction"));
        assert!(!target.join("mcp_config.json").exists());
        fs::write(target.join("mcp_config.json"), "{}").unwrap();
        assert_eq!(state(&gemini, &root())["state"], json!("unreadable"), "never read through a junction");
        fs::remove_dir(&link).unwrap();
        fs::remove_dir_all(base).unwrap();
    }
}
