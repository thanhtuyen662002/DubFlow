//! DubFlow's MCP server for Codex (the ChatGPT desktop app, Codex CLI and the Codex IDE extension all read
//! `~/.codex/config.toml`), with the same reach as Claude: every tool, run without asking, long calls allowed.
//!
//! `[mcp_servers.dubflow]` is DubFlow's own table there: "Thêm vào Codex" replaces it (and only it) for this
//! install, keeps the rest of the file as written, and saves the file it replaced as `config.toml.dubflow-bak`.

use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use toml_edit::{value, Array, DocumentMut, Item, Table};

use crate::{display_path, fail};

/// The server's name in Codex, as in Claude.
pub(crate) const SERVER: &str = "dubflow";
/// Every DubFlow tool runs without a prompt, as Claude runs them (Codex: `Approve` needs no approval).
pub(crate) const APPROVAL: &str = "approve";
/// Starting the bundled Python and listing the tools takes ~1.5 s; a cold start behind a virus scan takes longer.
pub(crate) const STARTUP_TIMEOUT_SEC: i64 = 60;
/// Some documentary tools work before they answer (a project's speech recognition, a film check): one hour.
pub(crate) const TOOL_TIMEOUT_SEC: i64 = 3600;
/// Codex compacts a tool's input schema past 5,000 bytes (dropping parameter help); DubFlow's largest is ~7.6 KB.
pub(crate) const SCHEMA_MAX_BYTES: i64 = 32768;
/// DubFlow settings the server reads from the environment. Codex passes a server only a core set of Windows
/// variables (PATH, USERPROFILE, LOCALAPPDATA, TEMP…), so the ones set on this computer are named in `env_vars`
/// (Codex's doctor warns about a named one that is not set); keys and logins are never forwarded.
pub(crate) const FORWARDED_ENV: [&str; 3] = ["DUBFLOW_THREADS", "DUBFLOW_ACCELERATOR", "DUBFLOW_AUDIO_LIBRARY"];
/// A config.toml larger than this is not one to rewrite.
pub(crate) const MAX_CONFIG: u64 = 1024 * 1024;

/// The DubFlow settings of `FORWARDED_ENV` set for this app.
fn forwarded_here() -> Vec<&'static str> {
    FORWARDED_ENV.into_iter().filter(|name| std::env::var_os(name).is_some_and(|set| !set.is_empty())).collect()
}

/// `[mcp_servers.dubflow]` for the install at `root` (`…\versions\<version>`), passing on the `forwarded` settings.
fn server_table(root: &Path, forwarded: &[&str]) -> Table {
    let mut table = Table::new();
    table.insert("command", value(display_path(&root.join("runtime").join("python.exe"))));
    table.insert("args", value(Array::from_iter(["-B", "-m", "engine.dubflow.mcp"])));
    if !forwarded.is_empty() {
        table.insert("env_vars", value(Array::from_iter(forwarded.iter().copied())));
    }
    table.insert("startup_timeout_sec", value(STARTUP_TIMEOUT_SEC));
    table.insert("tool_timeout_sec", value(TOOL_TIMEOUT_SEC));
    table.insert("tool_input_schema_max_bytes", value(SCHEMA_MAX_BYTES));
    table.insert("default_tools_approval_mode", value(APPROVAL));
    let mut env = Table::new();
    env.insert("PYTHONPATH", value(display_path(&root.join("app"))));
    table.insert("env", Item::Table(env));
    let version = root.file_name().map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();
    table.decor_mut().set_prefix(format!(
        "\n# DubFlow {version}: every DubFlow tool, run without asking (as for Claude). Cài đặt › Agent AI (MCP) › Thêm vào Codex rewrites this table.\n"
    ));
    table
}

/// `doc` with DubFlow's table set: an `[mcp_servers]` table that is not a table (or an inline one) is refused.
fn with_server(mut doc: DocumentMut, root: &Path, forwarded: &[&str]) -> Result<DocumentMut, String> {
    let servers = doc.entry("mcp_servers").or_insert_with(|| {
        let mut table = Table::new();
        table.set_implicit(true);
        Item::Table(table)
    });
    let Some(servers) = servers.as_table_mut() else {
        return Err(fail("Mục mcp_servers trong config.toml của Codex không phải dạng bảng; hãy sửa tay rồi thử lại"));
    };
    servers.insert(SERVER, Item::Table(server_table(root, forwarded)));
    Ok(doc)
}

/// The text to paste into config.toml by hand.
pub(crate) fn config_text(root: &Path, forwarded: &[&str]) -> String {
    with_server(DocumentMut::new(), root, forwarded).map(|doc| doc.to_string().trim_start().to_string()).unwrap_or_default()
}

/// Codex's config file: `$CODEX_HOME\config.toml` when that is set, else `%USERPROFILE%\.codex\config.toml`.
pub(crate) fn config_path() -> Result<PathBuf, String> {
    if let Some(home) = std::env::var_os("CODEX_HOME").filter(|home| !home.is_empty()) {
        let home = PathBuf::from(home);
        if home.is_absolute() {
            return Ok(home.join("config.toml"));
        }
    }
    let profile = std::env::var_os("USERPROFILE").filter(|profile| !profile.is_empty()).ok_or_else(|| fail("Không tìm thấy thư mục người dùng"))?;
    Ok(PathBuf::from(profile).join(".codex").join("config.toml"))
}

/// A path that must be a plain file or folder (or missing), never a link or junction.
pub(crate) fn plain(path: &Path, folder: bool) -> Result<bool, String> {
    match fs::symlink_metadata(path) {
        Ok(found) if crate::edit::is_link(&found) => Err(fail(format!("{} là liên kết hoặc junction; DubFlow không ghi qua liên kết", display_path(path)))),
        Ok(found) if found.is_dir() != folder => Err(fail(format!("{} không phải {}", display_path(path), if folder { "thư mục" } else { "tệp" }))),
        Ok(_) => Ok(true),
        Err(_) => Ok(false),
    }
}

/// Codex's config as text, `None` when there is none; refused when it is a link, too large or not TOML.
fn read_config(config: &Path) -> Result<Option<DocumentMut>, String> {
    let folder = config.parent().ok_or_else(|| fail("Đường dẫn config.toml của Codex không hợp lệ"))?;
    if !plain(folder, true)? || !plain(config, false)? {
        return Ok(None);
    }
    if fs::metadata(config).map(|found| found.len()).unwrap_or(0) > MAX_CONFIG {
        return Err(fail("config.toml của Codex quá lớn để DubFlow sửa; hãy dán cấu hình bằng tay"));
    }
    let text = fs::read_to_string(config).map_err(|error| fail(format!("Không đọc được config.toml của Codex: {error}")))?;
    text.parse().map(Some).map_err(|error| fail(format!("config.toml của Codex đang sai cú pháp, hãy sửa tay trước: {error}")))
}

/// Whether Codex runs DubFlow from the install at `root` with every tool and no prompt: `current`; `limited` when
/// it asks first, leaves tools out or is turned off; `other` when it runs another DubFlow (with that `version`, the
/// folder above `runtime\python.exe`); `missing`; `unreadable` (with why).
pub(crate) fn state(config: &Path, root: &Path) -> Value {
    let path = display_path(config);
    let doc = match read_config(config) {
        Ok(Some(doc)) => doc,
        Ok(None) => return json!({"state": "missing", "path": path}),
        Err(error) => return json!({"state": "unreadable", "path": path, "error": error}),
    };
    let Some(server) = doc.get("mcp_servers").and_then(|servers| servers.get(SERVER)) else {
        return json!({"state": "missing", "path": path});
    };
    let text = |key: &str| server.get(key).and_then(Item::as_str).unwrap_or("").to_string();
    let command = text("command");
    let version = Path::new(&command).parent().and_then(Path::parent).and_then(Path::file_name)
        .map(|name| name.to_string_lossy().into_owned()).unwrap_or_default();
    let ours = command.eq_ignore_ascii_case(&display_path(&root.join("runtime").join("python.exe")));
    let full = text("default_tools_approval_mode") == APPROVAL && server.get("enabled_tools").is_none()
        && server.get("disabled_tools").is_none() && server.get("enabled").and_then(Item::as_bool) != Some(false)
        && server.get("tools").is_none();
    let state = if !ours { "other" } else if full { "current" } else { "limited" };
    json!({"state": state, "path": path, "version": version})
}

/// Write DubFlow's table into Codex's `config` for the install at `root`.
pub(crate) fn install(config: &Path, root: &Path, forwarded: &[&str]) -> Result<Value, String> {
    let folder = config.parent().ok_or_else(|| fail("Đường dẫn config.toml của Codex không hợp lệ"))?;
    if !plain(folder, true)? {
        fs::create_dir_all(folder).map_err(|error| fail(format!("Không tạo được {}: {error}", display_path(folder))))?;
        plain(folder, true)?;
    }
    let found = read_config(config)?;
    let existed = found.is_some();
    let doc = found.unwrap_or_default();
    let replaced = doc.get("mcp_servers").and_then(|servers| servers.get(SERVER)).is_some();
    let written = with_server(doc, root, forwarded)?.to_string();
    // What Codex will read back: DubFlow's table as written.
    let check: DocumentMut = written.parse().map_err(|_| fail("Không tạo được config.toml hợp lệ cho Codex"))?;
    if check["mcp_servers"][SERVER]["default_tools_approval_mode"].as_str() != Some(APPROVAL) {
        return Err(fail("Không tạo được config.toml hợp lệ cho Codex"));
    }
    let backup = config.with_file_name("config.toml.dubflow-bak");
    if existed {
        plain(&backup, false)?;
        fs::copy(config, &backup).map_err(|error| fail(format!("Không sao lưu được config.toml của Codex: {error}")))?;
    }
    let partial = config.with_file_name("config.toml.dubflow-partial");
    plain(&partial, false)?;
    fs::write(&partial, written.as_bytes()).and_then(|()| fs::rename(&partial, config)).map_err(|error| {
        let _ = fs::remove_file(&partial);
        fail(format!("Không ghi được config.toml của Codex: {error}"))
    })?;
    Ok(json!({"path": display_path(config), "backup": existed.then(|| display_path(&backup)), "replaced": replaced}))
}

/// What Cài đặt › Agent AI (MCP) shows for Codex: the table to paste and whether Codex already runs this install.
#[tauri::command]
pub fn codex_mcp_connection() -> Result<Value, String> {
    let root = crate::version_root()?;
    let config = config_path()?;
    Ok(json!({"config": config_text(&root, &forwarded_here()), "codex": state(&config, &root)}))
}

/// "Thêm vào Codex": DubFlow's table in Codex's config.toml for this install, then the state Codex now reads.
#[tauri::command]
pub fn codex_mcp_install() -> Result<Value, String> {
    let root = crate::version_root()?;
    let config = config_path()?;
    let mut done = install(&config, &root, &forwarded_here())?;
    done["codex"] = state(&config, &root);
    Ok(done)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn root() -> PathBuf {
        PathBuf::from(r"D:\Tools\DubFlow\versions\9.9.9")
    }

    fn folder(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("dubflow-codex-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        dir
    }

    #[test]
    fn the_table_gives_codex_every_tool_without_asking() {
        let text = config_text(&root(), &FORWARDED_ENV);
        let doc: DocumentMut = text.parse().unwrap();
        let server = &doc["mcp_servers"]["dubflow"];
        assert!(server["command"].as_str().unwrap().ends_with(r"9.9.9\runtime\python.exe"));
        let args: Vec<&str> = server["args"].as_array().unwrap().iter().map(|arg| arg.as_str().unwrap()).collect();
        assert_eq!(args, ["-B", "-m", "engine.dubflow.mcp"]);
        assert!(server["env"]["PYTHONPATH"].as_str().unwrap().ends_with(r"9.9.9\app"));
        assert_eq!(server["default_tools_approval_mode"].as_str(), Some("approve"));
        assert_eq!(server["tool_timeout_sec"].as_integer(), Some(3600));
        assert_eq!(server["startup_timeout_sec"].as_integer(), Some(60));
        assert_eq!(server["tool_input_schema_max_bytes"].as_integer(), Some(32768));
        assert!(server.get("enabled_tools").is_none() && server.get("disabled_tools").is_none(), "no tool left out");
        let forwarded: Vec<&str> = server["env_vars"].as_array().unwrap().iter().map(|name| name.as_str().unwrap()).collect();
        assert_eq!(forwarded, FORWARDED_ENV);
        assert!(forwarded.iter().all(|name| !name.contains("KEY") && !name.contains("SESSDATA") && !name.contains("TOKEN")), "no secret is forwarded");
        assert!(text.starts_with("# DubFlow 9.9.9:"), "{text}");
        assert!(!text.contains("[mcp_servers]\n"), "the parent table stays implicit");
        let bare: DocumentMut = config_text(&root(), &["DUBFLOW_THREADS"]).parse().unwrap();
        assert_eq!(bare["mcp_servers"]["dubflow"]["env_vars"].as_array().unwrap().len(), 1);
        let none: DocumentMut = config_text(&root(), &[]).parse().unwrap();
        assert!(none["mcp_servers"]["dubflow"].get("env_vars").is_none(), "nothing set, nothing named");
    }

    #[test]
    fn install_replaces_only_dubflows_table_and_keeps_a_backup() {
        let dir = folder("install");
        let config = dir.join(".codex").join("config.toml");
        // A fresh Codex: the folder and file are made.
        let first = install(&config, &root(), &FORWARDED_ENV).unwrap();
        assert_eq!(first["replaced"], json!(false));
        assert!(first["backup"].is_null());
        let made: DocumentMut = fs::read_to_string(&config).unwrap().parse().unwrap();
        assert_eq!(made["mcp_servers"]["dubflow"]["default_tools_approval_mode"].as_str(), Some("approve"));
        // The user's own settings, another server and an old DubFlow table with its tools list.
        let own = "# my settings\nmodel = \"gpt-5\"\napproval_policy = \"on-request\"\n\n[mcp_servers.other]\ncommand = \"other.exe\"\n\n\
                   [mcp_servers.dubflow]\ncommand = 'C:\\old\\python.exe'\nenabled_tools = [\"list_projects\"]\n\n[mcp_servers.dubflow.env]\nPYTHONPATH = 'C:\\old\\app'\n\n\
                   [profiles.fast]\nmodel = \"gpt-5-mini\"\n";
        fs::write(&config, own).unwrap();
        let second = install(&config, &root(), &FORWARDED_ENV).unwrap();
        assert_eq!(second["replaced"], json!(true));
        assert_eq!(fs::read_to_string(dir.join(".codex").join("config.toml.dubflow-bak")).unwrap(), own);
        let text = fs::read_to_string(&config).unwrap();
        let doc: DocumentMut = text.parse().unwrap();
        assert!(text.starts_with("# my settings\nmodel = \"gpt-5\""), "{text}");
        assert_eq!(doc["approval_policy"].as_str(), Some("on-request"));
        assert_eq!(doc["mcp_servers"]["other"]["command"].as_str(), Some("other.exe"));
        assert_eq!(doc["profiles"]["fast"]["model"].as_str(), Some("gpt-5-mini"));
        let server = &doc["mcp_servers"]["dubflow"];
        assert!(server.get("enabled_tools").is_none(), "the old tools list is gone: every tool");
        assert!(server["command"].as_str().unwrap().contains("9.9.9"));
        assert!(server["env"]["PYTHONPATH"].as_str().unwrap().contains("9.9.9"));
        assert!(!dir.join(".codex").join("config.toml.dubflow-partial").exists());
        assert_eq!(state(&config, &root())["state"], json!("current"));
        assert_eq!(state(&config, &root())["version"], json!("9.9.9"));
        assert_eq!(state(&config, Path::new(r"D:\Tools\DubFlow\versions\9.9.10"))["state"], json!("other"), "an update moves the install");
        // Running it again changes nothing.
        install(&config, &root(), &FORWARDED_ENV).unwrap();
        assert_eq!(fs::read_to_string(&config).unwrap(), text);
        // Codex asking first, or with tools left out, is not the full access DubFlow sets.
        for (key, setting) in [("default_tools_approval_mode", "\"prompt\""), ("enabled_tools", "[\"list_projects\"]"), ("enabled", "false")] {
            fs::write(&config, text.replace("[mcp_servers.dubflow.env]", &format!("{key} = {setting}\n\n[mcp_servers.dubflow.env]")).replace("default_tools_approval_mode = \"approve\"\n", if key == "default_tools_approval_mode" { "" } else { "default_tools_approval_mode = \"approve\"\n" })).unwrap();
            assert_eq!(state(&config, &root())["state"], json!("limited"), "{key}");
        }
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_broken_or_odd_config_is_left_alone() {
        let dir = folder("broken");
        fs::create_dir_all(&dir).unwrap();
        let config = dir.join("config.toml");
        assert_eq!(state(&config, &root())["state"], json!("missing"));
        fs::write(&config, "model = \n").unwrap();
        assert!(install(&config, &root(), &FORWARDED_ENV).unwrap_err().contains("sai cú pháp"));
        assert_eq!(state(&config, &root())["state"], json!("unreadable"));
        assert_eq!(fs::read_to_string(&config).unwrap(), "model = \n");
        fs::write(&config, "mcp_servers = \"none\"\n").unwrap();
        assert!(install(&config, &root(), &FORWARDED_ENV).unwrap_err().contains("không phải dạng bảng"));
        assert_eq!(fs::read_to_string(&config).unwrap(), "mcp_servers = \"none\"\n");
        assert!(!dir.join("config.toml.dubflow-bak").exists());
        fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(windows)]
    #[test]
    fn a_junctioned_codex_folder_is_refused() {
        let dir = folder("junction");
        let target = dir.join("elsewhere");
        fs::create_dir_all(&target).unwrap();
        let link = dir.join(".codex");
        let made = std::process::Command::new("cmd").args(["/C", "mklink", "/J"]).arg(&link).arg(&target).output().unwrap();
        assert!(made.status.success());
        assert!(install(&link.join("config.toml"), &root(), &[]).unwrap_err().contains("junction"));
        fs::write(target.join("config.toml"), "").unwrap();
        assert_eq!(state(&link.join("config.toml"), &root())["state"], json!("unreadable"), "never read through a junction");
        fs::remove_file(target.join("config.toml")).unwrap();
        assert!(!target.join("config.toml").exists());
        fs::remove_dir(&link).unwrap();
        fs::remove_dir_all(dir).unwrap();
    }
}
