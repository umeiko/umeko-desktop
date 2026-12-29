use crate::{platform, Launch};
use regex::Regex;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::BTreeMap,
    fs,
    io::{self, BufRead, Read, Write},
    path::{Path, PathBuf},
    sync::atomic::{AtomicBool, Ordering},
    thread,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};

const MAX_COMMAND: usize = 8192;
const MAX_OUTPUT: usize = 8_000;
const MAX_CONFIG: u64 = 2 * 1024 * 1024;
const MAX_TIMEOUT_MS: u64 = 600_000;
static DISCONNECTED: AtomicBool = AtomicBool::new(false);
const EVENTS: [&str; 7] = [
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "Stop",
    "PreCompact",
    "SessionEnd",
];

#[derive(Debug, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Request {
    action: String,
    path: Option<PathBuf>,
    source: Option<String>,
    workspace: Option<PathBuf>,
    config: Option<Config>,
    event: Option<Value>,
    id: Option<String>,
    digest: Option<String>,
    timeout_ms: Option<u64>,
    shell_path: Option<PathBuf>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Config {
    version: u64,
    hooks: Vec<Hook>,
}

#[derive(Clone, Debug, Deserialize, Serialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Hook {
    id: String,
    event: String,
    #[serde(rename = "type")]
    kind: String,
    command: String,
    #[serde(default = "default_shell")]
    shell: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    tool: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    path: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    timeout: Option<u64>,
    #[serde(default)]
    subagents: bool,
    #[serde(default)]
    scripts: Vec<String>,
}

fn default_shell() -> String {
    "bash".to_owned()
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct HookView {
    #[serde(flatten)]
    hook: Hook,
    digest: String,
    matches: bool,
}

fn invalid(message: impl Into<String>) -> Value {
    json!({"error": message.into()})
}

fn absolute(path: Option<&Path>, name: &str) -> Result<PathBuf, String> {
    let path = path.ok_or_else(|| format!("{name} is required"))?;
    if !path.is_absolute() {
        return Err(format!("{name} must be absolute"));
    }
    Ok(path.to_owned())
}

fn validate_config(config: &Config, hook_parent: &Path) -> Result<(), String> {
    if config.version != 1 {
        return Err("hooks config version must be 1".to_owned());
    }
    let mut ids = std::collections::HashSet::new();
    for hook in &config.hooks {
        if !ids.insert(&hook.id) {
            return Err(format!("duplicate hook id: {}", hook.id));
        }
        if hook.id.is_empty()
            || hook.id.len() > 64
            || !hook
                .id
                .bytes()
                .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
        {
            return Err(format!("invalid hook id: {}", hook.id));
        }
        if !EVENTS.contains(&hook.event.as_str()) {
            return Err(format!("invalid hook event: {}", hook.event));
        }
        if hook.kind != "command" {
            return Err(format!("unsupported hook type for {}", hook.id));
        }
        if hook.command.trim().is_empty()
            || hook.command.contains('\0')
            || hook.command.chars().count() > MAX_COMMAND
        {
            return Err(format!("invalid command for hook {}", hook.id));
        }
        if hook.shell != "bash" && hook.shell != "powershell" {
            return Err(format!("invalid shell for hook {}", hook.id));
        }
        if hook
            .timeout
            .is_some_and(|seconds| !(1..=600).contains(&seconds))
        {
            return Err(format!("invalid timeout for hook {}", hook.id));
        }
        for (label, expression) in [
            ("tool", hook.tool.as_deref()),
            ("path", hook.path.as_deref()),
        ] {
            if let Some(expression) = expression {
                if expression.chars().count() > 1_024 {
                    return Err(format!("{label} matcher is too long for hook {}", hook.id));
                }
                Regex::new(expression)
                    .map_err(|_| format!("invalid {label} matcher for hook {}", hook.id))?;
            }
        }
        if hook.scripts.len() > 32 {
            return Err(format!("too many declared scripts for hook {}", hook.id));
        }
        for script in &hook.scripts {
            let script_path = Path::new(script);
            if script.is_empty()
                || script_path.is_absolute()
                || script_path.components().any(|part| {
                    matches!(
                        part,
                        std::path::Component::ParentDir | std::path::Component::Prefix(_)
                    )
                })
            {
                return Err(format!("invalid declared script for hook {}", hook.id));
            }
            // A declared helper is part of the approval boundary. A missing
            // helper must never make an otherwise executable hook trusted.
            let resolved = hook_parent.join(script_path);
            let metadata = fs::symlink_metadata(&resolved)
                .map_err(|_| format!("declared script is missing for hook {}", hook.id))?;
            if !metadata.is_file() || metadata.len() > MAX_CONFIG {
                return Err(format!("declared script is invalid for hook {}", hook.id));
            }
        }
    }
    Ok(())
}

fn read_bounded(path: &Path) -> Result<Vec<u8>, String> {
    if !path.is_file() {
        return Err("expected a regular hook file".to_owned());
    }
    let mut bytes = Vec::new();
    fs::File::open(path)
        .and_then(|file| file.take(MAX_CONFIG + 1).read_to_end(&mut bytes))
        .map_err(|_| "unable to read hook file".to_owned())?;
    if bytes.len() as u64 > MAX_CONFIG {
        return Err("hook file exceeds 2 MiB".to_owned());
    }
    Ok(bytes)
}

fn load_config(request: &Request, path: &Path) -> Result<Config, String> {
    // Execution always reopens the approved file, never an inline draft.
    let config = match (&request.config, request.action.as_str()) {
        (Some(config), "inspect") => config.clone(),
        _ => serde_json::from_slice(&read_bounded(path)?)
            .map_err(|error| format!("invalid hooks config: {error}"))?,
    };
    validate_config(&config, path.parent().unwrap_or_else(|| Path::new(".")))?;
    Ok(config)
}

fn event_name(event: Option<&Value>) -> Option<&str> {
    event?.get("name")?.as_str()
}

fn event_path(event: Option<&Value>) -> Option<&str> {
    let input = event?.get("input")?.as_object()?;
    ["path", "file_path", "filePath"]
        .into_iter()
        .find_map(|key| input.get(key).and_then(Value::as_str))
}

fn matches(hook: &Hook, event: Option<&Value>) -> bool {
    let Some(name) = event_name(event) else {
        return false;
    };
    if name != hook.event {
        return false;
    }
    if event
        .and_then(|value| value.get("subagent"))
        .and_then(Value::as_bool)
        == Some(true)
        && !hook.subagents
    {
        return false;
    }
    if let Some(expression) = &hook.tool {
        let Some(tool) = event
            .and_then(|value| value.get("toolName"))
            .and_then(Value::as_str)
        else {
            return false;
        };
        if !Regex::new(expression).is_ok_and(|regex| regex.is_match(tool)) {
            return false;
        }
    }
    if let Some(expression) = &hook.path {
        let Some(path) = event_path(event) else {
            return false;
        };
        if !Regex::new(expression).is_ok_and(|regex| regex.is_match(path)) {
            return false;
        }
    }
    true
}

fn digest(path: &Path, workspace: &Path, source: &str, hook: &Hook) -> Result<String, String> {
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let mut hasher = Sha256::new();
    let material =
        json!({"path":path, "workspace":workspace, "source":source, "hook":hook, "version":1});
    hasher.update(serde_json::to_vec(&material).expect("hook digest is serializable"));
    for script in &hook.scripts {
        let script_path = parent.join(script);
        if !script_path.canonicalize().is_ok_and(|target| {
            parent
                .canonicalize()
                .is_ok_and(|root| target.starts_with(root))
        }) {
            return Err(format!("declared script outside hook directory: {script}"));
        }
        hasher.update(Sha256::digest(read_bounded(&script_path)?));
    }
    Ok(format!("sha256:{:x}", hasher.finalize()))
}

fn config_response(request: &Request, config: Config, path: &Path, workspace: &Path) -> Value {
    let source = request.source.as_deref().unwrap_or("");
    let mut hooks = Vec::new();
    for hook in config.hooks {
        let digest = match digest(path, workspace, source, &hook) {
            Ok(value) => value,
            Err(error) => return invalid(error),
        };
        hooks.push(HookView {
            matches: matches(&hook, request.event.as_ref()),
            digest,
            hook,
        });
    }
    json!({"hooks": hooks})
}

fn read_limited(path: &Path, limit: usize) -> io::Result<(String, bool)> {
    let mut file = fs::File::open(path)?;
    let mut bytes = Vec::with_capacity(limit + 1);
    Read::by_ref(&mut file)
        .take((limit + 1) as u64)
        .read_to_end(&mut bytes)?;
    let mut truncated = bytes.len() > limit;
    bytes.truncate(limit);
    let mut text = String::from_utf8_lossy(&bytes).into_owned();
    if text.len() > limit {
        truncated = true;
        let boundary = text
            .char_indices()
            .take_while(|(index, _)| *index <= limit)
            .map(|(index, _)| index)
            .last()
            .unwrap_or(0);
        text.truncate(boundary);
    }
    Ok((text, truncated))
}

fn timeout_for(hook: &Hook, request: &Request, event: Option<&Value>) -> Result<Duration, String> {
    let default = match event_name(event) {
        Some("UserPromptSubmit") => 30_000,
        Some("SessionEnd") => 1_500,
        _ => 60_000,
    };
    let timeout = request
        .timeout_ms
        .or_else(|| hook.timeout.map(|seconds| seconds.saturating_mul(1_000)))
        .unwrap_or(default);
    if timeout == 0 || timeout > MAX_TIMEOUT_MS {
        return Err("hook timeout exceeds 600 seconds".to_owned());
    }
    Ok(Duration::from_millis(timeout))
}

fn shell_args(hook: &Hook, shell_path: Option<&Path>) -> Vec<String> {
    let executable = shell_path.map_or_else(
        || {
            if hook.shell == "powershell" {
                if cfg!(windows) {
                    "powershell"
                } else {
                    "pwsh"
                }
            } else {
                "bash"
            }
            .to_owned()
        },
        |path| path.to_string_lossy().into_owned(),
    );
    if hook.shell == "powershell" {
        vec![
            executable,
            "-NoLogo".into(),
            "-NoProfile".into(),
            "-NonInteractive".into(),
            "-Command".into(),
            hook.command.clone(),
        ]
    } else {
        vec![
            executable,
            "--noprofile".into(),
            "--norc".into(),
            "-c".into(),
            hook.command.clone(),
        ]
    }
}

fn run_hook(request: &Request, workspace: &Path, hook: &Hook, event: &Value) -> Value {
    let timeout = match timeout_for(hook, request, Some(event)) {
        Ok(timeout) => timeout,
        Err(error) => return invalid(error),
    };
    let unique = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let directory =
        std::env::temp_dir().join(format!("umeko-hook-{}-{unique}", std::process::id()));
    if fs::create_dir(&directory).is_err() {
        return invalid("unable to create hook output directory");
    }
    let stdout_path = directory.join("stdout");
    let stderr_path = directory.join("stderr");
    let mut environment: BTreeMap<String, String> = std::env::vars().collect();
    environment.insert(
        "UMEKO_HOOK_EVENT".into(),
        event
            .get("name")
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned(),
    );
    environment.insert("UMEKO_HOOK_DEPTH".into(), "1".into());
    let launch = Launch {
        args: shell_args(hook, request.shell_path.as_deref()),
        cwd: workspace.to_owned(),
        env: environment,
        stdout_path: stdout_path.clone(),
        stderr_path: stderr_path.clone(),
        log_id: None,
        stdin_open: true,
    };
    #[cfg(unix)]
    let spawn = platform::Process::spawn_hook;
    #[cfg(windows)]
    let spawn = platform::Process::spawn;
    let (mut process, stdin) = match spawn(&launch) {
        Ok(process) => process,
        Err(error) => {
            let _ = fs::remove_dir_all(&directory);
            return invalid(format!("unable to start hook: {error}"));
        }
    };
    if let Some(mut stdin) = stdin {
        let payload = serde_json::to_vec(event).unwrap_or_else(|_| b"{}".to_vec());
        thread::spawn(move || {
            let _ = stdin.write_all(&payload);
            let _ = stdin.write_all(b"\n");
        });
    }
    let deadline = Instant::now() + timeout;
    let mut code = None;
    let mut exited = false;
    while Instant::now() < deadline && !DISCONNECTED.load(Ordering::Relaxed) {
        match process.poll() {
            Ok(Some(status)) => {
                exited = true;
                code = status.exit_code;
                break;
            }
            Ok(None) => thread::sleep(Duration::from_millis(10)),
            Err(_) => break,
        }
    }
    let timed_out = !exited && Instant::now() >= deadline;
    let cleanup = process.cleanup();
    drop(process);
    let out = read_limited(&stdout_path, MAX_OUTPUT);
    let err = read_limited(&stderr_path, MAX_OUTPUT);
    let _ = fs::remove_file(&stdout_path);
    let _ = fs::remove_file(&stderr_path);
    let _ = fs::remove_dir(&directory);
    if cleanup.cleanup != "done" {
        return invalid("hook process cleanup failed");
    }
    let (Ok((stdout, stdout_truncated)), Ok((stderr, stderr_truncated))) = (out, err) else {
        return invalid("unable to read hook output");
    };
    json!({
        "code": code.unwrap_or(-1),
        "stdout": stdout,
        "stderr": stderr,
        "stdoutTruncated": stdout_truncated,
        "stderrTruncated": stderr_truncated,
        "timedOut": timed_out,
    })
}

pub fn run(live: bool) -> Value {
    let mut line = Vec::new();
    if live {
        if io::stdin()
            .lock()
            .take(4 * 1024 * 1024 + 1)
            .read_until(b'\n', &mut line)
            .is_err()
            || line.last() != Some(&b'\n')
        {
            return invalid("invalid live hook request");
        }
        thread::spawn(|| {
            let _ = io::stdin().read_exact(&mut [0]);
            DISCONNECTED.store(true, Ordering::Relaxed);
        });
    }
    let parsed = if live {
        serde_json::from_slice(&line)
    } else {
        serde_json::from_reader(io::stdin().lock())
    };
    let request: Request = match parsed {
        Ok(request) => request,
        Err(_) => return invalid("invalid hook request JSON"),
    };
    if request.source.as_deref().is_none_or(str::is_empty) {
        return invalid("source is required");
    }
    if std::env::var("UMEKO_HOOK_DEPTH")
        .ok()
        .and_then(|value| value.parse::<u32>().ok())
        .is_some_and(|depth| depth > 0)
    {
        return invalid("recursive hook execution is not allowed");
    }
    let path = match absolute(request.path.as_deref(), "path") {
        Ok(path) => path,
        Err(error) => return invalid(error),
    };
    let path = if path.is_file() {
        match fs::canonicalize(&path) {
            Ok(path) => path,
            Err(_) => return invalid("unable to resolve hooks config path"),
        }
    } else {
        path
    };
    let workspace = match absolute(request.workspace.as_deref(), "workspace") {
        Ok(path) => path,
        Err(error) => return invalid(error),
    };
    let workspace = match fs::canonicalize(&workspace) {
        Ok(path) => path,
        Err(_) => return invalid("workspace must exist"),
    };
    let config = match load_config(&request, &path) {
        Ok(config) => config,
        Err(error) => return invalid(error),
    };
    match request.action.as_str() {
        "inspect" => config_response(&request, config, &path, &workspace),
        "run" => {
            let event = match request.event.as_ref() {
                Some(event) => event,
                None => return invalid("event is required for run"),
            };
            if event
                .get("hookDepth")
                .or_else(|| event.get("depth"))
                .and_then(Value::as_u64)
                .is_some_and(|depth| depth > 0)
            {
                return invalid("recursive subagent hook execution is not allowed");
            }
            let id = match request.id.as_deref() {
                Some(id) => id,
                None => return invalid("id is required for run"),
            };
            let hook = match config.hooks.iter().find(|hook| hook.id == id) {
                Some(hook) => hook,
                None => return invalid("hook id not found"),
            };
            let expected = match digest(
                &path,
                &workspace,
                request.source.as_deref().unwrap_or(""),
                hook,
            ) {
                Ok(value) => value,
                Err(error) => return invalid(error),
            };
            if request.digest.as_deref() != Some(expected.as_str()) {
                return invalid("hook digest does not match approved content");
            }
            if !matches(hook, Some(event)) {
                return invalid("hook does not match event");
            }
            run_hook(&request, &workspace, hook, event)
        }
        _ => invalid("unknown hook action"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hook() -> Hook {
        Hook {
            id: "build_check".into(),
            event: "PostToolUse".into(),
            kind: "command".into(),
            command: "echo ok".into(),
            shell: "bash".into(),
            tool: Some("write.*".into()),
            path: Some("\\.py$".into()),
            timeout: Some(2),
            subagents: false,
            scripts: vec!["scripts/check.sh".into()],
        }
    }

    #[test]
    fn output_limit_preserves_utf8_and_reports_lossy_expansion() {
        let path = std::env::temp_dir().join(format!("umeko-hook-output-{}", std::process::id()));
        fs::write(&path, "a界界").unwrap();
        assert_eq!(read_limited(&path, 5).unwrap(), ("a界".into(), true));
        fs::write(&path, [0xff; 3]).unwrap();
        assert_eq!(read_limited(&path, 3).unwrap(), ("�".into(), true));
        fs::remove_file(path).unwrap();
    }

    #[test]
    fn matchers_require_tool_and_path() {
        let event =
            json!({"name":"PostToolUse","toolName":"write_file","input":{"filePath":"x.py"}});
        assert!(matches(&hook(), Some(&event)));
        assert!(!matches(
            &hook(),
            Some(&json!({"name":"PostToolUse","toolName":"read_file","input":{"filePath":"x.py"}}))
        ));
    }

    #[test]
    fn digest_is_stable_and_bound_to_scope() {
        let mut item = hook();
        item.scripts.clear();
        let path = Path::new("hooks.json");
        let first = digest(path, Path::new("work"), "workspace", &item).unwrap();
        assert_eq!(
            first,
            digest(path, Path::new("work"), "workspace", &item).unwrap()
        );
        assert_ne!(
            first,
            digest(path, Path::new("other"), "workspace", &item).unwrap()
        );
    }

    #[test]
    fn digest_changes_when_declared_script_changes() {
        let root = std::env::temp_dir().join(format!("umeko-hook-digest-{}", std::process::id()));
        let scripts = root.join("scripts");
        let _ = fs::create_dir_all(&scripts);
        let script = scripts.join("check.sh");
        fs::write(&script, b"first").unwrap();
        let path = root.join("hooks.json");
        let first = digest(&path, &root, "workspace", &hook()).unwrap();
        fs::write(&script, b"second").unwrap();
        let second = digest(&path, &root, "workspace", &hook()).unwrap();
        assert_ne!(first, second);
        let _ = fs::remove_dir_all(root);
    }

    #[test]
    fn config_validation_rejects_parent_script() {
        let mut item = hook();
        item.scripts = vec!["../escape.sh".into()];
        let config = Config {
            version: 1,
            hooks: vec![item],
        };
        assert!(validate_config(&config, Path::new("hooks")).is_err());
    }
}
