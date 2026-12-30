//! Asynchronous Rust transcript scanner subprocess for Umeko Desktop.
//!
//! Offloads JSONL reverse-tail seeking, incremental line scanning, SHA-256 prefix
//! verification, and background prefetching out of Python's GIL so session
//! switching stays responsive even under Qt's `QSG_RENDER_LOOP=basic`.

use memchr::memchr;
use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet, VecDeque};
use std::fs::{self, File};
use std::io::{self, BufRead, BufReader, Read, Seek, SeekFrom, Write};
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::UNIX_EPOCH;
use unicode_segmentation::UnicodeSegmentation;

const ATTACHMENT_HEADER: &str = "\n\n附件（用户提供的路径；按需使用原生工具读取）：\n";
const ATTACHMENT_ONLY_TEXT: &str = "请查看这些附件。";
const CACHE_CAPACITY: usize = 32;

// Older desktop snapshots could cut a UTF-16 pair in half. serde_json
// rejects the entire entry in that case, breaking the parent chain. Repair
// only unpaired escapes in a temporary copy, keeping file offsets intact.
fn transcript_line<T: serde::de::DeserializeOwned>(line: &[u8]) -> serde_json::Result<T> {
    fn unit(bytes: &[u8]) -> Option<u16> {
        let digits = bytes.strip_prefix(br"\u")?.get(..4)?;
        let mut code = [0; 2];
        hex::decode_to_slice(digits, &mut code).ok()?;
        Some(u16::from_be_bytes(code))
    }

    let error = match serde_json::from_slice(line) {
        Ok(value) => return Ok(value),
        Err(error) => error,
    };
    let mut repaired = None;
    let mut pos = 0;
    while let Some(offset) = memchr(b'\\', &line[pos..]) {
        let at = pos + offset;
        // Skip escaped backslashes, including literal text like "\\ud800".
        pos = (at + 2).min(line.len());
        let Some(code @ 0xd800..=0xdfff) = unit(&line[at..]) else {
            continue;
        };
        pos = at + 6;
        if code <= 0xdbff && matches!(unit(&line[pos..]), Some(0xdc00..=0xdfff)) {
            pos += 6;
            continue;
        }
        repaired.get_or_insert_with(|| line.to_vec())[at..pos].copy_from_slice(br"\ufffd");
    }
    match repaired {
        Some(bytes) => serde_json::from_slice(&bytes),
        None => Err(error),
    }
}

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Request {
    Ping {
        id: u64,
    },
    Cancel {
        #[allow(dead_code)]
        id: u64,
        target: u64,
    },
    ScanTail {
        id: u64,
        file: String,
        messages: usize,
        chunk: u64,
        #[serde(default)]
        write_to: Option<String>,
        #[serde(default)]
        max_bytes: Option<u64>,
        #[serde(default)]
        min_messages: Option<usize>,
    },
    ScanEntries {
        id: u64,
        file: String,
        #[serde(default)]
        offset: u64,
        #[serde(default)]
        tail_hash: String,
        #[serde(default)]
        expected_size: Option<u64>,
        #[serde(default)]
        expected_mtime_ns: Option<u64>,
        #[serde(default)]
        initial_cwd: String,
        #[serde(default)]
        initial_latest: String,
    },
    Prefetch {
        id: u64,
        files: Vec<String>,
        #[serde(default = "default_messages")]
        messages: usize,
        #[serde(default = "default_chunk")]
        chunk: u64,
        #[serde(default)]
        max_bytes: Option<u64>,
        #[serde(default)]
        min_messages: Option<usize>,
    },
    ReadCompact {
        id: u64,
        file: String,
        slices: Vec<(u64, usize)>,
    },
    Shutdown {
        id: u64,
    },
}

#[derive(Deserialize)]
struct TailMsg {
    #[serde(default)]
    role: Option<String>,
}

#[derive(Deserialize)]
struct TailLine {
    #[serde(rename = "type", default)]
    kind: Option<String>,
    #[serde(default)]
    id: Option<String>,
    #[serde(rename = "parentId", default)]
    parent_id: Option<String>,
    #[serde(default)]
    message: Option<TailMsg>,
}

fn default_messages() -> usize {
    120
}

fn default_chunk() -> u64 {
    256 * 1024
}

#[derive(Clone, Serialize)]
struct EntryRow {
    id: String,
    parent: Option<String>,
    offset: u64,
    length: usize,
    kind: String,
    role: String,
    tool: String,
    omitted: String,
    eligible: i32,
    tools: i32,
    stop: String,
    error: i32,
    title: String,
}

#[derive(Clone, Serialize)]
struct ScanEntriesPayload {
    reset: bool,
    parsed: usize,
    offset: u64,
    tail: String,
    cwd: String,
    latest: String,
    size: u64,
    mtime_ns: u64,
    entries: Vec<EntryRow>,
    subagent_owners: Vec<String>,
    compaction_events: Vec<String>,
}

#[derive(Clone, Serialize)]
struct ScanTailPayload {
    full: bool,
    start: u64,
    size: u64,
    mtime_ns: u64,
    #[serde(skip_serializing_if = "Option::is_none")]
    recent_scan: Option<ScanEntriesPayload>,
}

struct LruCache<K, V> {
    cap: usize,
    order: VecDeque<K>,
    map: HashMap<K, V>,
}

impl<K: Eq + std::hash::Hash + Clone, V: Clone> LruCache<K, V> {
    fn new(cap: usize) -> Self {
        Self {
            cap,
            order: VecDeque::with_capacity(cap + 1),
            map: HashMap::with_capacity(cap + 1),
        }
    }

    fn get(&mut self, k: &K) -> Option<V> {
        let v = self.map.get(k).cloned()?;
        if let Some(pos) = self.order.iter().position(|x| x == k) {
            self.order.remove(pos);
        }
        self.order.push_back(k.clone());
        Some(v)
    }

    fn put(&mut self, k: K, v: V) {
        if self.map.contains_key(&k) {
            if let Some(pos) = self.order.iter().position(|x| x == &k) {
                self.order.remove(pos);
            }
        } else if self.map.len() >= self.cap {
            if let Some(old) = self.order.pop_front() {
                self.map.remove(&old);
            }
        }
        self.order.push_back(k.clone());
        self.map.insert(k, v);
    }
}

struct SharedState {
    cancels: Mutex<HashMap<u64, Arc<AtomicBool>>>,
    prefetch_cancel: Mutex<Arc<AtomicBool>>,
    entries_cache: Mutex<LruCache<(String, u64, u64, u64), ScanEntriesPayload>>,
    tail_cache: Mutex<LruCache<(String, usize, u64, usize, u64, u64), (bool, u64)>>,
    stdout: Mutex<io::BufWriter<io::Stdout>>,
}

impl SharedState {
    fn new() -> Self {
        Self {
            cancels: Mutex::new(HashMap::new()),
            prefetch_cancel: Mutex::new(Arc::new(AtomicBool::new(false))),
            entries_cache: Mutex::new(LruCache::new(CACHE_CAPACITY)),
            tail_cache: Mutex::new(LruCache::new(CACHE_CAPACITY)),
            stdout: Mutex::new(io::BufWriter::new(io::stdout())),
        }
    }

    fn send_json(&self, val: &Value) {
        if let Ok(mut out) = self.stdout.lock() {
            if let Ok(line) = serde_json::to_string(val) {
                let _ = out.write_all(line.as_bytes());
                let _ = out.write_all(b"\n");
                let _ = out.flush();
            }
        }
    }

    fn register_cancel(&self, id: u64) -> Arc<AtomicBool> {
        let flag = Arc::new(AtomicBool::new(false));
        if let Ok(mut map) = self.cancels.lock() {
            map.insert(id, flag.clone());
        }
        flag
    }

    fn finish_cancel(&self, id: u64) {
        if let Ok(mut map) = self.cancels.lock() {
            map.remove(&id);
        }
    }

    fn trigger_cancel(&self, target: u64) {
        if let Ok(map) = self.cancels.lock() {
            if let Some(flag) = map.get(&target) {
                flag.store(true, Ordering::Relaxed);
            }
        }
    }

    fn interrupt_prefetch(&self) {
        if let Ok(guard) = self.prefetch_cancel.lock() {
            guard.store(true, Ordering::Relaxed);
        }
    }
}

fn file_stat(path: &Path) -> io::Result<(u64, u64)> {
    let meta = fs::metadata(path)?;
    let size = meta.len();
    let mtime_ns = meta
        .modified()
        .ok()
        .and_then(|t| t.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_nanos().min(u64::MAX as u128) as u64)
        .unwrap_or(0);
    Ok((size, mtime_ns))
}

// Keep the wire field names, but distinguish old tail-only workers and indexes.
fn prefix_digest(hasher: Sha256) -> String {
    format!("prefix:{}", hex::encode(hasher.finalize()))
}

fn content_text(content: &Value) -> String {
    match content {
        Value::String(s) => s.clone(),
        Value::Array(arr) => {
            let mut out = String::new();
            let mut first = true;
            for block in arr {
                if block.get("type").and_then(Value::as_str) == Some("text")
                    && block.get("umekoHookFeedback") != Some(&Value::Bool(true))
                {
                    if !first {
                        out.push('\n');
                    }
                    first = false;
                    if let Some(t) = block.get("text").and_then(Value::as_str) {
                        out.push_str(t);
                    }
                }
            }
            out
        }
        _ => String::new(),
    }
}

fn content_thinking(content: &Value) -> String {
    match content {
        Value::Array(arr) => {
            let mut out = String::new();
            let mut first = true;
            for block in arr {
                if block.get("type").and_then(Value::as_str) == Some("thinking") {
                    if !first {
                        out.push('\n');
                    }
                    first = false;
                    if let Some(t) = block.get("thinking").and_then(Value::as_str) {
                        out.push_str(t);
                    }
                }
            }
            out
        }
        _ => String::new(),
    }
}

fn is_valid_uuid(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() == 36 {
        for (i, &c) in b.iter().enumerate() {
            if matches!(i, 8 | 13 | 18 | 23) {
                if c != b'-' {
                    return false;
                }
            } else if !c.is_ascii_hexdigit() {
                return false;
            }
        }
        return true;
    }
    if b.len() == 32 {
        return b.iter().all(|c| c.is_ascii_hexdigit());
    }
    false
}

fn is_non_neg_int(v: Option<&Value>) -> bool {
    match v {
        Some(Value::Number(n)) => n.as_u64().is_some(),
        _ => false,
    }
}

fn is_opt_non_neg_finite_num(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => true,
        Some(Value::Number(n)) => n.as_f64().map(|f| f.is_finite() && f >= 0.0).unwrap_or(false),
        _ => false,
    }
}

fn compaction_view_text(entry: &Value) -> Option<(String, Option<String>)> {
    if entry.get("type").and_then(Value::as_str) != Some("custom")
        || entry.get("customType").and_then(Value::as_str) != Some("umeko-compaction")
    {
        return None;
    }
    let details = entry.get("data")?.as_object()?;
    let version = details.get("version").and_then(Value::as_i64)?;
    if version == 1 {
        let before = details.get("before");
        let after = details.get("after");
        if !is_non_neg_int(before) || !is_non_neg_int(after) {
            return None;
        }
        let b = before.unwrap().as_u64().unwrap();
        let a = after.unwrap().as_u64().unwrap();
        Some((format!("已压缩：{b} → {a} tokens"), None))
    } else if version == 2 {
        let event_id = details.get("eventId").and_then(Value::as_str)?;
        if !is_valid_uuid(event_id) {
            return None;
        }
        let state = details.get("state").and_then(Value::as_str)?;
        if !matches!(state, "running" | "success" | "failure") {
            return None;
        }
        let mode = details.get("mode").and_then(Value::as_str)?;
        if !matches!(mode, "manual" | "auto") {
            return None;
        }
        if details.get("afterEstimated").and_then(Value::as_bool) != Some(true) {
            return None;
        }
        if let Some(a) = details.get("async") {
            if !a.is_null() && !a.is_boolean() {
                return None;
            }
        }
        if !is_opt_non_neg_finite_num(details.get("before"))
            || !is_opt_non_neg_finite_num(details.get("after"))
        {
            return None;
        }
        if !details.get("summary").map(Value::is_string).unwrap_or(false)
            || !details.get("error").map(Value::is_string).unwrap_or(false)
        {
            return None;
        }
        Some((String::new(), Some(event_id.to_string())))
    } else {
        None
    }
}

fn widget_message_text(entry: &Value) -> Option<String> {
    if entry.get("type").and_then(Value::as_str) != Some("custom_message")
        || entry.get("customType").and_then(Value::as_str) != Some("umeko-widget-update")
    {
        return None;
    }
    let details = entry.get("details")?;
    if let Some(prompt) = details["scheduledWakePrompt"].as_str() {
        if !prompt.trim().is_empty() {
            return Some(prompt.to_owned());
        }
    }
    // Keep the native index in sync with app.transcripts.widget_message_view.
    let widget = details["widgetId"].as_str()?;
    let data = details.get("data")?;
    let group = data["groupChat"] == true;
    let field = match widget {
        "session-group" | "global-agents" if group => "text",
        "session-message" => "text",
        "global-agents"
            if ["requestId", "bridgeRequestId"]
                .iter()
                .any(|key| data[*key].as_str().is_some_and(|id| !id.is_empty())) =>
        {
            match data["status"].as_str() {
                Some(
                    "running" | "completed" | "failed" | "cancelled" | "interrupted" | "paused",
                ) => "result",
                _ => "task",
            }
        }
        _ => return None,
    };
    let mut text = data[field].as_str().unwrap_or_default().to_owned();
    if group {
        for file in data["files"].as_array().into_iter().flatten() {
            if let Some(name) = file["name"].as_str().filter(|s| !s.is_empty()) {
                if !text.is_empty() {
                    text.push('\n');
                }
                text.push_str(name);
            }
        }
    }
    (!text.trim().is_empty()).then_some(text)
}

fn automatic_vision_role(entry: &Value) -> Option<&'static str> {
    if entry.get("type").and_then(Value::as_str) != Some("custom")
        || entry.get("customType").and_then(Value::as_str) != Some("umeko-auto-vision")
    {
        return None;
    }
    let data = entry.get("data")?.as_object()?;
    if data.get("version").and_then(Value::as_i64) != Some(1) {
        return None;
    }
    let tool = data.get("tool")?.as_object()?;
    if tool.get("name").and_then(Value::as_str) != Some("analyze_image") {
        return None;
    }
    if !tool.get("id").map(Value::is_string).unwrap_or(false) {
        return None;
    }
    let state = tool.get("state").and_then(Value::as_str)?;
    if !matches!(state, "done" | "error" | "interrupted") {
        return None;
    }
    Some("assistant")
}

fn background_job_role(entry: &Value) -> Option<&'static str> {
    if entry.get("customType").and_then(Value::as_str) != Some("umeko-background-job-result") {
        return None;
    }
    let details = match entry.get("type")?.as_str()? {
        "custom" => entry.get("data"),
        "custom_message" => entry.get("details"),
        _ => None,
    }?
    .as_object()?;
    if details.get("version").and_then(Value::as_i64) != Some(1) {
        return None;
    }
    let jobs = details.get("jobs")?.as_array()?;
    let has_valid = jobs.iter().any(|job| {
        let Some(obj) = job.as_object() else {
            return false;
        };
        obj.get("id").map(Value::is_string).unwrap_or(false)
            && obj.get("command").map(Value::is_string).unwrap_or(false)
            && matches!(
                obj.get("status").and_then(Value::as_str),
                Some("completed" | "failed" | "killed")
            )
    });
    if has_valid {
        Some("notice")
    } else {
        None
    }
}

fn split_attachments_title(text: &str) -> String {
    let (body, names) = if let Some(idx) = text.rfind(ATTACHMENT_HEADER) {
        let body = &text[..idx];
        let tail = &text[idx + ATTACHMENT_HEADER.len()..];
        let mut names = Vec::new();
        let mut valid = true;
        for line in tail.lines() {
            let Some(rest) = line.strip_prefix("- ") else {
                valid = false;
                break;
            };
            let Some((kind, path)) = rest.split_once(": ") else {
                valid = false;
                break;
            };
            if !matches!(kind, "file" | "folder" | "image" | "web") || path.is_empty() {
                valid = false;
                break;
            }
            if kind == "web" {
                // Basic http/https host extraction without credentials
                let Some((scheme, after)) = path.split_once("://") else {
                    valid = false;
                    break;
                };
                if !matches!(scheme, "http" | "https") {
                    valid = false;
                    break;
                }
                let authority = after.split(&['/', '?', '#'][..]).next().unwrap_or("");
                if authority.is_empty() || authority.contains('@') {
                    valid = false;
                    break;
                }
                let host = authority.split(':').next().unwrap_or("");
                if host.is_empty() {
                    valid = false;
                    break;
                }
                names.push(host.to_string());
            } else {
                let sep = if path.contains('\\') { '\\' } else { '/' };
                let trimmed = path.trim_end_matches(sep);
                let name = trimmed.rsplit(sep).next().unwrap_or(path);
                names.push(if name.is_empty() {
                    path.to_string()
                } else {
                    name.to_string()
                });
            }
        }
        if valid && !names.is_empty() {
            let clean_body = if body == ATTACHMENT_ONLY_TEXT { "" } else { body };
            (clean_body, names)
        } else {
            (text, Vec::new())
        }
    } else {
        (text, Vec::new())
    };

    // Collapse whitespace on up to 500 chars of trimmed body
    let trimmed = body.trim();
    let mut collapsed = String::new();
    let mut in_ws = false;
    for ch in preview_prefix(trimmed, 500).chars() {
        if ch.is_whitespace() {
            if !in_ws {
                collapsed.push(' ');
                in_ws = true;
            }
        } else {
            collapsed.push(ch);
            in_ws = false;
        }
    }
    if !collapsed.is_empty() {
        collapsed
    } else if !names.is_empty() {
        names.join("、")
    } else {
        "…".to_string()
    }
}

fn do_scan_entries(
    file_str: &str,
    req_offset: u64,
    tail_hash: &str,
    expected_size: Option<u64>,
    expected_mtime_ns: Option<u64>,
    initial_cwd: &str,
    initial_latest: &str,
    cancelled: &AtomicBool,
    state: &SharedState,
) -> Result<ScanEntriesPayload, String> {
    let path = Path::new(file_str);
    let (size, mtime_ns) = file_stat(path).map_err(|e| format!("stat failed: {e}"))?;

    // Check reset conditions matching Python TranscriptRepository._build
    let mut offset = req_offset;
    let mut reset = size < offset;

    let mut file = File::open(path).map_err(|e| format!("open failed: {e}"))?;
    let mut digest = Sha256::new();
    if offset > 0 && !reset {
        let mut remaining = offset;
        let mut buf = vec![0u8; 256 * 1024];
        while remaining > 0 {
            if cancelled.load(Ordering::Relaxed) {
                return Err("cancelled".to_string());
            }
            let len = remaining.min(buf.len() as u64) as usize;
            file.read_exact(&mut buf[..len])
                .map_err(|e| format!("read prefix failed: {e}"))?;
            digest.update(&buf[..len]);
            remaining -= len as u64;
        }
        reset = prefix_digest(digest.clone()) != tail_hash
            || (expected_size == Some(size) && expected_mtime_ns != Some(mtime_ns));
    }
    if reset {
        offset = 0;
        digest = Sha256::new();
    }

    // Fast path: check in-RAM cache (only for full scan from offset 0)
    if offset == 0 && !reset {
        let cache_key = (file_str.to_string(), 0u64, size, mtime_ns);
        if let Ok(mut cache) = state.entries_cache.lock() {
            if let Some(mut cached) = cache.get(&cache_key) {
                cached.reset = reset;
                return Ok(cached);
            }
        }
    }

    if cancelled.load(Ordering::Relaxed) {
        return Err("cancelled".to_string());
    }
    file.seek(SeekFrom::Start(offset))
        .map_err(|e| format!("seek scan failed: {e}"))?;
    let remaining = size.saturating_sub(offset) as usize;
    let mut raw = Vec::with_capacity(remaining);
    // Match the Python scanner's snapshot boundary. Bytes appended while
    // parsing must remain visible to the next incremental scan.
    (&mut file).take(remaining as u64).read_to_end(&mut raw)
        .map_err(|e| format!("read failed: {e}"))?;
    if cancelled.load(Ordering::Relaxed) {
        return Err("cancelled".to_string());
    }

    let mut cwd = if reset || initial_cwd.is_empty() {
        path.parent()
            .map(|p| p.to_string_lossy().into_owned())
            .unwrap_or_default()
    } else {
        initial_cwd.to_string()
    };
    let mut latest = if reset {
        String::new()
    } else {
        initial_latest.to_string()
    };

    let mut entries = Vec::new();
    let mut subagent_owners = HashSet::new();
    let mut compaction_events = HashSet::new();
    let mut parsed = 0usize;
    let mut pos = 0usize;
    let mut final_offset = offset;

    while pos < raw.len() {
        if (parsed & 63) == 0 && cancelled.load(Ordering::Relaxed) {
            return Err("cancelled".to_string());
        }
        let line_end = match memchr(b'\n', &raw[pos..]) {
            Some(rel) => pos + rel + 1,
            None => raw.len(),
        };
        let line = &raw[pos..line_end];
        let at = offset + pos as u64;
        let has_nl = line.ends_with(b"\n");

        let entry: Value = match transcript_line(line) {
            Ok(v) => v,
            Err(_) => {
                if !has_nl {
                    // Partial append at EOF; stop before this line
                    final_offset = at;
                    break;
                }
                pos = line_end;
                final_offset = offset + pos as u64;
                continue;
            }
        };

        pos = line_end;
        final_offset = offset + pos as u64;
        parsed += 1;

        let entry_type = entry.get("type").and_then(Value::as_str).unwrap_or("");
        if entry_type == "session" {
            if let Some(c) = entry.get("cwd").and_then(Value::as_str) {
                if !c.is_empty() {
                    cwd = c.to_string();
                }
            }
            continue;
        }

        let Some(entry_id) = entry.get("id").and_then(Value::as_str) else {
            continue;
        };
        if entry_id.is_empty() {
            continue;
        }

        let message = entry.get("message");
        let empty_val = Value::Null;
        let content = message.and_then(|m| m.get("content")).unwrap_or(&empty_val);
        let mut role = message
            .and_then(|m| m.get("role"))
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_string();
        let stop_reason = message
            .and_then(|m| m.get("stopReason"))
            .and_then(Value::as_str)
            .unwrap_or("");
        let error_message = message
            .and_then(|m| m.get("errorMessage"))
            .and_then(Value::as_str)
            .unwrap_or("");

        let mut text = content_text(content);
        let thinking = content_thinking(content);
        if text.is_empty() && stop_reason != "aborted" && !error_message.is_empty() {
            text = error_message.to_string();
        }

        if let Some(wake) = widget_message_text(&entry) {
            role = "user".to_string();
            text = wake;
        }
        let receipt = compaction_view_text(&entry);
        let vision_role = automatic_vision_role(&entry).or_else(|| background_job_role(&entry));
        if let Some((ref rtext, _)) = receipt {
            role = "assistant".to_string();
            text = rtext.clone();
        }
        let mut has_tools = content
            .as_array()
            .map(|arr| {
                arr.iter()
                    .any(|c| c.get("type").and_then(Value::as_str) == Some("toolCall"))
            })
            .unwrap_or(false);
        if let Some(vrole) = vision_role {
            role = vrole.to_string();
            has_tools = true;
        }

        let title = if role == "user" {
            split_attachments_title(&text)
        } else {
            String::new()
        };

        let custom_type = entry.get("customType").and_then(Value::as_str).unwrap_or("");
        let data = entry.get("data");
        let mut tool = if role == "toolResult" {
            message
                .and_then(|m| m.get("toolCallId"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string()
        } else if matches!(
            custom_type,
            "umeko-chatbox" | "umeko-subagent" | "umeko-subagent-link" | "umeko-batch"
        ) {
            data.and_then(|d| d.get("toolCallId"))
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string()
        } else {
            String::new()
        };

        if let Some((_, Some(ref event_id))) = receipt {
            tool = format!("umeko-compaction:{event_id}");
            compaction_events.insert(tool.clone());
        }
        if custom_type == "umeko-subagent" {
            if let Some(owner) = data
                .and_then(|d| d.get("ownerEntryId"))
                .and_then(Value::as_str)
            {
                if !owner.is_empty() {
                    subagent_owners.insert(owner.to_string());
                }
            }
        }

        let omitted = if entry_type == "context_edit"
            && entry
                .get("replacement")
                .map(Value::is_null)
                .unwrap_or(true)
        {
            entry
                .get("targetId")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string()
        } else {
            String::new()
        };

        let eligible = if receipt.is_some()
            || vision_role.is_some()
            || (matches!(role.as_str(), "user" | "assistant")
                && (!text.is_empty() || !thinking.is_empty() || has_tools))
        {
            1
        } else {
            0
        };

        let kind = if vision_role.is_some() {
            "operation".to_string()
        } else {
            entry_type.to_string()
        };

        let parent = entry
            .get("parentId")
            .and_then(Value::as_str)
            .map(|s| s.to_string());

        entries.push(EntryRow {
            id: entry_id.to_string(),
            parent,
            offset: at,
            length: line.len(),
            kind,
            role,
            tool,
            omitted,
            eligible,
            tools: if has_tools { 1 } else { 0 },
            stop: stop_reason.to_string(),
            error: if !error_message.is_empty() { 1 } else { 0 },
            title,
        });
        latest = entry_id.to_string();
    }

    // Exclude any incomplete JSON line left for the next scan.
    digest.update(&raw[..(final_offset - offset) as usize]);
    let tail = prefix_digest(digest);

    let (end_size, end_mtime_ns) = file_stat(path).unwrap_or((size, mtime_ns));
    let payload = ScanEntriesPayload {
        reset,
        parsed,
        offset: final_offset,
        tail,
        cwd,
        latest,
        size,
        mtime_ns,
        entries,
        subagent_owners: subagent_owners.into_iter().collect(),
        compaction_events: compaction_events.into_iter().collect(),
    };

    if offset == 0 && end_size == size && end_mtime_ns == mtime_ns {
        if let Ok(mut cache) = state.entries_cache.lock() {
            cache.put((file_str.to_string(), 0u64, size, mtime_ns), payload.clone());
        }
    }

    Ok(payload)
}

fn do_scan_tail(
    file_str: &str,
    messages: usize,
    initial_chunk: u64,
    write_to: Option<&str>,
    max_bytes: Option<u64>,
    min_messages: Option<usize>,
    cancelled: &AtomicBool,
    state: &SharedState,
) -> Result<ScanTailPayload, String> {
    let path = Path::new(file_str);
    let (size, mtime_ns) = file_stat(path).map_err(|e| format!("stat failed: {e}"))?;
    let cap_bytes = max_bytes.unwrap_or(0);
    let min_msgs = min_messages.unwrap_or(12);

    let cached_pos = {
        let key = (file_str.to_string(), messages, cap_bytes, min_msgs, size, mtime_ns);
        state
            .tail_cache
            .lock()
            .ok()
            .and_then(|mut c| c.get(&key))
    };

    let (full, start_offset) = if let Some(hit) = cached_pos {
        hit
    } else {
        let mut file = File::open(path).map_err(|e| format!("open failed: {e}"))?;
        let mut chunk = initial_chunk.min(size);
        let mut found: Option<u64> = None;
        let mut is_full = false;

        while found.is_none() {
            if cancelled.load(Ordering::Relaxed) {
                return Err("cancelled".to_string());
            }
            if chunk >= size {
                is_full = true;
                break;
            }
            file.seek(SeekFrom::Start(size - chunk))
                .map_err(|e| format!("seek failed: {e}"))?;
            let mut data = vec![0u8; chunk as usize];
            file.read_exact(&mut data)
                .map_err(|e| format!("read chunk failed: {e}"))?;

            let first = match memchr(b'\n', &data) {
                Some(i) => i + 1,
                None => 0,
            };
            let mut entries: HashMap<String, (u64, Option<String>, bool, bool)> = HashMap::new();
            let mut latest: Option<String> = None;
            let mut pos = first;

            while pos < data.len() {
                let line_end = match memchr(b'\n', &data[pos..]) {
                    Some(rel) => pos + rel + 1,
                    None => break, // ignore incomplete last line without newline
                };
                let line = &data[pos..line_end];
                let at = size - chunk + pos as u64;
                if let Ok(v) = transcript_line::<TailLine>(line) {
                    if let Some(id) = v.id {
                        if !id.is_empty() {
                            let is_msg = v.kind.as_deref() == Some("message");
                            let is_user = is_msg
                                && v.message
                                    .as_ref()
                                    .and_then(|m| m.role.as_deref())
                                    == Some("user");
                            entries.insert(id.clone(), (at, v.parent_id, is_msg, is_user));
                            latest = Some(id);
                        }
                    }
                }
                pos = line_end;
            }

            let mut counted = 0usize;
            let mut current = latest;
            let mut visited = HashSet::new();
            while let Some(cid) = current {
                if !visited.insert(cid.clone()) {
                    break;
                }
                let Some((off, parent, is_msg, is_user)) = entries.get(&cid) else {
                    break;
                };
                if *is_msg {
                    counted += 1;
                    let span = size.saturating_sub(*off);
                    let byte_capped = cap_bytes > 0
                        && ((counted >= min_msgs && span >= cap_bytes)
                            || (counted >= 4 && span >= cap_bytes.saturating_mul(2)));
                    if (counted >= messages || byte_capped) && *is_user {
                        found = Some(*off);
                        break;
                    }
                }
                current = parent.clone();
            }

            let next_chunk = chunk.saturating_mul(4);
            let stepped = if next_chunk >= size && chunk.saturating_mul(2) < size {
                chunk.saturating_mul(2)
            } else {
                next_chunk
            };
            chunk = size.min(stepped);
        }

        let res = (is_full, found.unwrap_or(0));
        if let Ok(mut c) = state.tail_cache.lock() {
            c.put((file_str.to_string(), messages, cap_bytes, min_msgs, size, mtime_ns), res);
        }
        res
    };

    let mut recent_scan = None;
    if !full {
        if let Some(target_path) = write_to {
            if cancelled.load(Ordering::Relaxed) {
                return Err("cancelled".to_string());
            }
            let mut src = File::open(path).map_err(|e| format!("open src failed: {e}"))?;
            let mut reader = BufReader::new(&mut src);
            let mut header = Vec::new();
            reader
                .read_until(b'\n', &mut header)
                .map_err(|e| format!("read header failed: {e}"))?;
            let mut dst = File::create(target_path).map_err(|e| format!("create recent failed: {e}"))?;
            dst.write_all(&header).map_err(|e| format!("write header failed: {e}"))?;
            if !header.ends_with(b"\n") {
                dst.write_all(b"\n").map_err(|e| format!("write nl failed: {e}"))?;
            }
            drop(reader);
            src.seek(SeekFrom::Start(start_offset))
                .map_err(|e| format!("seek tail failed: {e}"))?;
            let tail_len = size.saturating_sub(start_offset);
            let mut tail_buf = Vec::with_capacity(tail_len as usize);
            src.take(tail_len)
                .read_to_end(&mut tail_buf)
                .map_err(|e| format!("read tail slice failed: {e}"))?;
            dst.write_all(&tail_buf)
                .map_err(|e| format!("write tail slice failed: {e}"))?;
            dst.flush().map_err(|e| format!("flush recent failed: {e}"))?;
            drop(dst);

            // Immediately scan the written recent file in Rust so Python skips scanning completely!
            recent_scan = Some(do_scan_entries(
                target_path,
                0,
                "",
                None,
                None,
                "",
                "",
                cancelled,
                state,
            )?);
        }
    }

    Ok(ScanTailPayload {
        full,
        start: start_offset,
        size,
        mtime_ns,
        recent_scan,
    })
}

// Preserve the desktop's scalar budget without keeping part of a grapheme.
fn preview_prefix(text: &str, limit: usize) -> &str {
    let Some((cut, _)) = text.char_indices().nth(limit) else {
        return text;
    };
    let end = text
        .grapheme_indices(true)
        .take_while(|(i, _)| *i <= cut)
        .last()
        .map_or(0, |(i, _)| i);
    &text[..end]
}

fn compact_entry(mut v: Value) -> Value {
    if v.get("type").and_then(Value::as_str) != Some("message") {
        return v;
    }
    let Some(msg) = v.get_mut("message").and_then(Value::as_object_mut) else {
        return v;
    };
    let role = msg
        .get("role")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    if role == "toolResult" {
        if let Some(content) = msg.get("content") {
            let text = content_text(content);
            let truncated = preview_prefix(&text, 8192);
            msg.insert(
                "content".to_string(),
                Value::Array(vec![serde_json::json!({
                    "type": "text",
                    "text": truncated,
                })]),
            );
        }
    } else if role == "user" || role == "assistant" {
        if let Some(arr) = msg.get_mut("content").and_then(Value::as_array_mut) {
            arr.retain(|block| {
                matches!(
                    block.get("type").and_then(Value::as_str),
                    Some("text") | Some("thinking") | Some("toolCall")
                )
            });
        }
    } else if role == "bashExecution" {
        if let Some(out) = msg.get("output").and_then(Value::as_str) {
            if out.len() > 8192 {
                let truncated = preview_prefix(out, 8192).to_owned();
                msg.insert("output".to_string(), Value::String(truncated));
            }
        }
    }
    v
}

fn do_read_compact(
    file_str: &str,
    slices: &[(u64, usize)],
    cancelled: &AtomicBool,
) -> Result<Vec<Value>, String> {
    let mut file = File::open(Path::new(file_str)).map_err(|e| format!("open failed: {e}"))?;
    let mut out = Vec::with_capacity(slices.len());
    let mut buf = Vec::new();
    for (idx, &(offset, length)) in slices.iter().enumerate() {
        if (idx & 31) == 0 && cancelled.load(Ordering::Relaxed) {
            return Err("cancelled".to_string());
        }
        buf.resize(length, 0);
        file.seek(SeekFrom::Start(offset))
            .map_err(|e| format!("seek failed: {e}"))?;
        file.read_exact(&mut buf)
            .map_err(|e| format!("read slice failed: {e}"))?;
        let val: Value = transcript_line(&buf).map_err(|e| format!("parse slice failed: {e}"))?;
        out.push(compact_entry(val));
    }
    Ok(out)
}

fn main() {
    let state = Arc::new(SharedState::new());
    let stdin = io::stdin();
    for line in stdin.lock().lines() {
        let Ok(line) = line else {
            break;
        };
        let trimmed = line.trim();
        if trimmed.is_empty() {
            continue;
        }
        let req: Request = match serde_json::from_str(trimmed) {
            Ok(r) => r,
            Err(e) => {
                let err_id = serde_json::from_str::<Value>(trimmed)
                    .ok()
                    .and_then(|v| v.get("id").and_then(Value::as_u64))
                    .unwrap_or(0);
                state.send_json(&serde_json::json!({
                    "id": err_id,
                    "ok": false,
                    "error": format!("bad request: {e}")
                }));
                continue;
            }
        };

        match req {
            Request::Ping { id } => {
                state.send_json(&serde_json::json!({"id": id, "ok": true, "version": 1}));
            }
            Request::Shutdown { id } => {
                state.send_json(&serde_json::json!({"id": id, "ok": true}));
                break;
            }
            Request::Cancel { target, .. } => {
                if target == 0 {
                    state.interrupt_prefetch();
                } else {
                    state.trigger_cancel(target);
                }
            }
            Request::ScanTail {
                id,
                file,
                messages,
                chunk,
                write_to,
                max_bytes,
                min_messages,
            } => {
                state.interrupt_prefetch();
                let cancel = state.register_cancel(id);
                let st = state.clone();
                thread::spawn(move || {
                    let res = do_scan_tail(
                        &file,
                        messages,
                        chunk,
                        write_to.as_deref(),
                        max_bytes,
                        min_messages,
                        &cancel,
                        &st,
                    );
                    st.finish_cancel(id);
                    match res {
                        Ok(payload) => st.send_json(&serde_json::json!({
                            "id": id,
                            "ok": true,
                            "result": payload
                        })),
                        Err(err) => st.send_json(&serde_json::json!({
                            "id": id,
                            "ok": false,
                            "cancelled": err == "cancelled",
                            "error": err
                        })),
                    }
                });
            }
            Request::ScanEntries {
                id,
                file,
                offset,
                tail_hash,
                expected_size,
                expected_mtime_ns,
                initial_cwd,
                initial_latest,
            } => {
                state.interrupt_prefetch();
                let cancel = state.register_cancel(id);
                let st = state.clone();
                thread::spawn(move || {
                    let res = do_scan_entries(
                        &file,
                        offset,
                        &tail_hash,
                        expected_size,
                        expected_mtime_ns,
                        &initial_cwd,
                        &initial_latest,
                        &cancel,
                        &st,
                    );
                    st.finish_cancel(id);
                    match res {
                        Ok(payload) => st.send_json(&serde_json::json!({
                            "id": id,
                            "ok": true,
                            "result": payload
                        })),
                        Err(err) => st.send_json(&serde_json::json!({
                            "id": id,
                            "ok": false,
                            "cancelled": err == "cancelled",
                            "error": err
                        })),
                    }
                });
            }
            Request::ReadCompact { id, file, slices } => {
                state.interrupt_prefetch();
                let cancel = state.register_cancel(id);
                let st = state.clone();
                thread::spawn(move || {
                    let res = do_read_compact(&file, &slices, &cancel);
                    st.finish_cancel(id);
                    match res {
                        Ok(entries) => st.send_json(&serde_json::json!({
                            "id": id,
                            "ok": true,
                            "result": entries
                        })),
                        Err(err) => st.send_json(&serde_json::json!({
                            "id": id,
                            "ok": false,
                            "cancelled": err == "cancelled",
                            "error": err
                        })),
                    }
                });
            }
            Request::Prefetch {
                id,
                files,
                messages,
                chunk,
                max_bytes,
                min_messages,
            } => {
                let flag = Arc::new(AtomicBool::new(false));
                if let Ok(mut guard) = state.prefetch_cancel.lock() {
                    guard.store(true, Ordering::Relaxed);
                    *guard = flag.clone();
                }
                let st = state.clone();
                thread::spawn(move || {
                    let mut warmed = 0usize;
                    for file in files {
                        if flag.load(Ordering::Relaxed) {
                            break;
                        }
                        if do_scan_tail(&file, messages, chunk, None, max_bytes, min_messages, &flag, &st).is_ok()
                            && do_scan_entries(&file, 0, "", None, None, "", "", &flag, &st).is_ok()
                        {
                            warmed += 1;
                        }
                    }
                    st.send_json(&serde_json::json!({"id": id, "ok": true, "warmed": warmed}));
                });
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    #[test]
    fn compact_history_excludes_hook_feedback() {
        let row = compact_entry(serde_json::json!({
            "type": "message", "message": {"role": "toolResult", "content": [
                {"type": "text", "text": "original"},
                {"type": "text", "text": "private", "umekoHookFeedback": true}
            ]}
        }));
        assert_eq!(row["message"]["content"][0]["text"], "original");
    }

    #[test]
    fn compact_history_and_titles_keep_whole_graphemes() {
        for cluster in ["👩‍💻", "👍🏽", "🇯🇵", "👨‍👩‍👧‍👦", "e\u{301}"] {
            let raw = format!("{}{}z", "a".repeat(8191), cluster);
            let row = compact_entry(serde_json::json!({
                "type": "message", "message": {"role": "toolResult",
                    "content": [{"type": "text", "text": raw}]}
            }));
            assert_eq!(row["message"]["content"][0]["text"], "a".repeat(8191));
            let title = format!("{}{}z", "a".repeat(499), cluster);
            assert_eq!(split_attachments_title(&title), "a".repeat(499));
        }
    }

    #[test]
    fn repairs_only_unpaired_surrogates_in_transcript_escapes() {
        let line = br#"{"bad\uD800":["a\udfffb","\ud83c\udf19","\\ud800"]}"#;
        let entry: Value = transcript_line(line).unwrap();
        assert_eq!(entry["bad�"], serde_json::json!(["a�b", "🌙", r"\ud800"]));
        assert!(transcript_line::<Value>(br#"{"k":"\ud800"#).is_err());
        assert!(transcript_line::<Value>(br#"{"k":"\ud80g"}"#).is_err());
    }

    fn unique_temp_dir(label: &str) -> std::path::PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "umeko-tw-test-{label}-{}-{nanos}",
            std::process::id()
        ));
        fs::create_dir_all(&dir).expect("create temp dir");
        dir
    }

    fn write_large_transcript(path: &Path, turns: usize, tool_bytes: usize) {
        let mut out = String::new();
        out.push_str(&format!(
            "{{\"type\":\"session\",\"cwd\":\"{}\"}}\n",
            path.parent().unwrap().to_string_lossy().replace('\\', "\\\\")
        ));
        let mut parent: Option<String> = None;
        let payload = "z".repeat(tool_bytes);
        for i in 0..turns {
            let uid = format!("u{i}");
            let aid = format!("a{i}");
            let tid = format!("t{i}");
            let fid = format!("f{i}");
            let p_json = match &parent {
                Some(p) => format!("\"{p}\""),
                None => "null".to_string(),
            };
            out.push_str(&format!(
                "{{\"type\":\"message\",\"id\":\"{uid}\",\"parentId\":{p_json},\"message\":{{\"role\":\"user\",\"content\":\"Q {i}\"}}}}\n"
            ));
            out.push_str(&format!(
                "{{\"type\":\"message\",\"id\":\"{aid}\",\"parentId\":\"{uid}\",\"message\":{{\"role\":\"assistant\",\"content\":[{{\"type\":\"text\",\"text\":\"step {i}\"}},{{\"type\":\"toolCall\",\"id\":\"c{i}\",\"name\":\"bash\",\"arguments\":{{\"command\":\"echo {i}\"}}}}]}}}}\n"
            ));
            out.push_str(&format!(
                "{{\"type\":\"message\",\"id\":\"{tid}\",\"parentId\":\"{aid}\",\"message\":{{\"role\":\"toolResult\",\"toolCallId\":\"c{i}\",\"content\":[{{\"type\":\"text\",\"text\":\"{payload}\"}}]}}}}\n"
            ));
            out.push_str(&format!(
                "{{\"type\":\"message\",\"id\":\"{fid}\",\"parentId\":\"{tid}\",\"message\":{{\"role\":\"assistant\",\"content\":\"A {i}\"}}}}\n"
            ));
            parent = Some(fid);
        }
        fs::write(path, out).expect("write fixture");
    }

    #[test]
    fn scan_distinguishes_metadata_append_from_rewritten_prefix() {
        let dir = unique_temp_dir("prefix");
        let path = dir.join("history.jsonl");
        let state = SharedState::new();
        let cancel = AtomicBool::new(false);
        let scan = |offset, digest: &str| {
            do_scan_entries(path.to_str().unwrap(), offset, digest, None, None,
                            "", "", &cancel, &state).unwrap()
        };
        let mut data = String::new();
        for i in 1..=5000 {
            let entry = serde_json::json!({"type":"message", "id":i.to_string(),
                "parentId":(i > 1).then(|| (i - 1).to_string()),
                "message":{"role":"user", "content":format!("row {i}")}});
            data.push_str(&format!("{entry}\n"));
        }
        fs::write(&path, &data).unwrap();
        let first = scan(0, "");
        let metadata = concat!(
            r#"{"type":"session_info","id":"a","parentId":"5000","name":"Review"}"#, "\n",
            r#"{"type":"session_info","id":"b","parentId":"a","name":"Review2"}"#, "\n");
        assert_eq!(metadata.len(), 132);
        data.push_str(metadata);
        fs::write(&path, &data).unwrap();
        let appended = scan(first.offset, &first.tail);
        assert!(!appended.reset);
        assert_eq!(appended.parsed, 2);
        for i in [1, 2, 2500] {
            let row = &first.entries[i - 1];
            let start = row.offset as usize;
            let entry: Value = serde_json::from_str(&data[start..start + row.length as usize]).unwrap();
            assert_eq!(entry["message"]["content"], format!("row {i}"));
        }
        let start = data.find("row 1").unwrap();
        assert!(data.len() - start > 4096 + 5);
        data.replace_range(start..start + 5, "WRONG");
        data.push_str(r#"{"type":"message","id":"next","parentId":"b","message":{"role":"user","content":"new"}}"#);
        fs::write(&path, data).unwrap();
        let updated = scan(first.offset, &first.tail);
        assert!(updated.reset);
        assert_eq!(updated.entries[0].title, "WRONG");
        fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn scan_tail_byte_cap_returns_partial_on_few_huge_messages() {
        let dir = unique_temp_dir("byte-cap");
        let file = dir.join("few_huge.jsonl");
        let recent = dir.join("recent.jsonl");
        write_large_transcript(&file, 20, 40_000);
        let state = SharedState::new();
        let cancel = AtomicBool::new(false);

        let uncapped = do_scan_tail(
            file.to_str().unwrap(),
            120,
            64 * 1024,
            None,
            None,
            None,
            &cancel,
            &state,
        )
        .expect("uncapped scan");
        assert!(uncapped.full, "without max_bytes, 80 < 120 messages must report full");

        let capped = do_scan_tail(
            file.to_str().unwrap(),
            120,
            64 * 1024,
            Some(recent.to_str().unwrap()),
            Some(256 * 1024),
            Some(8),
            &cancel,
            &state,
        )
        .expect("capped scan");
        assert!(!capped.full, "max_bytes cap must yield a partial tail slice");
        assert!(capped.start > 0 && capped.start < capped.size);
        let scan = capped.recent_scan.expect("recent_scan populated");
        assert_eq!(scan.latest, "f19");
        let written_len = fs::metadata(&recent).unwrap().len();
        assert!(written_len < capped.size);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn prefetch_and_scan_tail_share_tail_cache_key_with_max_bytes() {
        let dir = unique_temp_dir("cache-key");
        let file = dir.join("prefetch.jsonl");
        write_large_transcript(&file, 20, 20_000);
        let state = SharedState::new();
        let cancel = AtomicBool::new(false);

        let first = do_scan_tail(
            file.to_str().unwrap(),
            60,
            32 * 1024,
            None,
            Some(128 * 1024),
            Some(8),
            &cancel,
            &state,
        )
        .expect("prefetch scan");
        assert!(!first.full);

        let key = (
            file.to_str().unwrap().to_string(),
            60usize,
            128 * 1024u64,
            8usize,
            first.size,
            first.mtime_ns,
        );
        let cached = state.tail_cache.lock().unwrap().get(&key);
        assert_eq!(cached, Some((false, first.start)));

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn cancel_flag_interrupts_scan_entries_and_prefetch() {
        let dir = unique_temp_dir("cancel");
        let file = dir.join("cancel.jsonl");
        write_large_transcript(&file, 10, 1024);
        let state = SharedState::new();
        let cancel = AtomicBool::new(true);

        let err = do_scan_entries(
            file.to_str().unwrap(),
            0,
            "",
            None,
            None,
            "",
            "",
            &cancel,
            &state,
        )
        .err()
        .expect("must return cancelled error");
        assert_eq!(err, "cancelled");

        let prefetch_flag = Arc::new(AtomicBool::new(false));
        *state.prefetch_cancel.lock().unwrap() = prefetch_flag.clone();
        state.interrupt_prefetch();
        assert!(prefetch_flag.load(Ordering::Relaxed));

        let _ = fs::remove_dir_all(&dir);
    }
}
