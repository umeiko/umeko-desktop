use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    fs::{self, File, Metadata, OpenOptions},
    io::{self, BufReader, BufWriter, Read, Write},
    path::{Path, PathBuf},
    time::{Duration, Instant},
};

use crate::unix_ms;

const WALK_DURATION: Duration = Duration::from_secs(20);
const ENTRY_LIMIT: u64 = 200_000;
const CACHE_TTL_MS: u64 = 60_000;
const CACHE_NAME: &str = "system-snapshot-v1.json";
const CATEGORIES: [&str; 8] = [
    "conversationRecords",
    "diagnostics",
    "logs",
    "backgroundJobLogs",
    "runtimeCaches",
    "pluginsAndExtensions",
    "temporary",
    "other",
];
const OUTSIDE: [&str; 3] = ["piAgent", "backgroundJobLogs", "temporary"];

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct Size {
    bytes: u64,
    files: u64,
}

#[derive(Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct WalkResult {
    measured_at_unix_ms: u64,
    total_bytes: u64,
    file_count: u64,
    categories: BTreeMap<String, Size>,
    outside_data_directory: BTreeMap<String, Size>,
    skipped_entries: u64,
    complete: bool,
    limit_reached: Option<&'static str>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub(crate) struct Storage {
    #[serde(flatten)]
    walk: WalkResult,
    cache_hit: bool,
    disk_free_bytes: Option<u64>,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct CachedWalk {
    agent_directory: PathBuf,
    measured_at_unix_ms: u64,
    categories: BTreeMap<String, Size>,
    outside_data_directory: BTreeMap<String, Size>,
    skipped_entries: u64,
}

fn category(path: &Path) -> &'static str {
    let mut components = path.components();
    let top = components
        .next()
        .and_then(|c| c.as_os_str().to_str())
        .unwrap_or_default();
    let second = components
        .next()
        .and_then(|c| c.as_os_str().to_str())
        .unwrap_or_default();
    match (top, second) {
        ("pi" | "cowork" | "global-agents", "sessions")
        | ("dsh", "transcripts")
        | ("sessions.json" | "sessions-legacy.json" | "attachments", _) => "conversationRecords",
        ("request-errors", _) => "diagnostics",
        ("logs", _) => "logs",
        ("command-logs", _) => "backgroundJobLogs",
        ("cache" | "kernels" | "pi-backups", _) => "runtimeCaches",
        ("provider-plugins" | "desktop-plugins", _) => "pluginsAndExtensions",
        ("tmp" | "windows-sandbox-temp", _) => "temporary",
        _ => "other",
    }
}

fn outside_category(name: &str) -> Option<&'static str> {
    if name.starts_with("umeko-background-jobs-") {
        return Some("backgroundJobLogs");
    }
    ["umeko-pi-", "umeko-mcp-check-", "umeko-command-host-"]
        .iter()
        .any(|prefix| name.starts_with(prefix))
        .then_some("temporary")
}

fn is_link(metadata: &Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        // FILE_ATTRIBUTE_REPARSE_POINT 覆盖目录联接和符号链接。
        metadata.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    metadata.file_type().is_symlink()
}

struct Walker {
    deadline: Instant,
    remaining: u64,
    skipped: u64,
    limit: Option<&'static str>,
}

impl Walker {
    fn enter(&mut self) -> bool {
        self.limit = if Instant::now() >= self.deadline {
            Some("time")
        } else if self.remaining == 0 {
            Some("entryCount")
        } else {
            self.remaining -= 1;
            None
        };
        self.limit.is_none()
    }

    fn read<T>(&mut self, item: io::Result<T>) -> Option<T> {
        match item {
            Ok(value) => Some(value),
            Err(_) => {
                self.skipped += 1;
                None
            }
        }
    }

    fn walk(&mut self, root: &Path, mut file: impl FnMut(&Path, u64)) {
        if !self.enter() {
            return;
        }
        let Some(metadata) = self.read(fs::symlink_metadata(root)) else {
            return;
        };
        if is_link(&metadata) {
            return;
        }
        if metadata.is_file() {
            file(root, metadata.len());
            return;
        }
        let Some(root_dir) = self.read(fs::read_dir(root)) else {
            return;
        };
        let mut directories = vec![root_dir];
        while let Some(directory) = directories.last_mut() {
            let Some(item) = directory.next() else {
                directories.pop();
                continue;
            };
            if !self.enter() {
                return;
            }
            let Some(item) = self.read(item) else {
                continue;
            };
            let path = item.path();
            let Some(metadata) = self.read(fs::symlink_metadata(&path)) else {
                continue;
            };
            if is_link(&metadata) {
                continue;
            }
            if metadata.is_file() {
                file(&path, metadata.len());
            } else if metadata.is_dir()
                && let Some(directory) = self.read(fs::read_dir(path))
            {
                directories.push(directory);
            }
        }
    }
}

fn buckets(keys: &[&str]) -> BTreeMap<String, Size> {
    keys.iter()
        .map(|key| ((*key).to_owned(), Size::default()))
        .collect()
}

fn add(buckets: &mut BTreeMap<String, Size>, key: &'static str, bytes: u64) {
    let value = buckets.get_mut(key).expect("分类在扫描开始前建立");
    value.bytes += bytes;
    value.files += 1;
}

impl WalkResult {
    fn from_cache(cache: CachedWalk, limit: Option<&'static str>) -> Self {
        Self {
            measured_at_unix_ms: cache.measured_at_unix_ms,
            total_bytes: cache.categories.values().map(|value| value.bytes).sum(),
            file_count: cache.categories.values().map(|value| value.files).sum(),
            categories: cache.categories,
            outside_data_directory: cache.outside_data_directory,
            skipped_entries: cache.skipped_entries,
            complete: limit.is_none(),
            limit_reached: limit,
        }
    }
}

fn walk(data: &Path, agent: &Path, temp: &Path, budget: Duration, limit: u64) -> WalkResult {
    let mut walker = Walker {
        deadline: Instant::now() + budget,
        remaining: limit,
        skipped: 0,
        limit: None,
    };
    let mut categories = buckets(&CATEGORIES);
    let mut outside = buckets(&OUTSIDE);
    let measured_at_unix_ms = unix_ms();
    walker.walk(data, |path, bytes| {
        let relative = path.strip_prefix(data).unwrap_or(path);
        add(&mut categories, category(relative), bytes);
    });
    if walker.limit.is_none() && is_outside(agent, data) {
        match fs::symlink_metadata(agent) {
            Ok(_) => walker.walk(agent, |_, bytes| add(&mut outside, "piAgent", bytes)),
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            Err(_) => walker.skipped += 1,
        }
    }
    if walker.limit.is_none()
        && let Some(entries) = walker.read(fs::read_dir(temp))
    {
        for item in entries {
            if !walker.enter() {
                break;
            }
            let Some(item) = walker.read(item) else {
                continue;
            };
            if let Some(key) = item.file_name().to_str().and_then(outside_category) {
                let path = item.path();
                if !is_outside(&path, data) || path.starts_with(agent) {
                    continue;
                }
                walker.walk(&path, |_, bytes| add(&mut outside, key, bytes));
                if walker.limit.is_some() {
                    break;
                }
            }
        }
    }
    WalkResult::from_cache(
        CachedWalk {
            agent_directory: agent.to_owned(),
            measured_at_unix_ms,
            categories,
            outside_data_directory: outside,
            skipped_entries: walker.skipped,
        },
        walker
            .limit
            .or_else(|| (Instant::now() >= walker.deadline).then_some("time")),
    )
}

fn is_outside(path: &Path, data: &Path) -> bool {
    if path.starts_with(data) {
        return false;
    }
    match (fs::canonicalize(path), fs::canonicalize(data)) {
        (Ok(path), Ok(data)) => !path.starts_with(data),
        _ => true,
    }
}

fn cache_is_fresh(now: u64, measured: u64) -> bool {
    now.checked_sub(measured)
        .is_some_and(|age| age < CACHE_TTL_MS)
}

fn plain(path: &Path, directory: bool) -> bool {
    fs::symlink_metadata(path)
        .is_ok_and(|m| !is_link(&m) && if directory { m.is_dir() } else { m.is_file() })
}

fn load_cache(directory: &Path, agent: &Path) -> Option<WalkResult> {
    let path = directory.join(CACHE_NAME);
    if !plain(directory, true) || !plain(&path, false) {
        return None;
    }
    let reader = BufReader::new(File::open(path).ok()?).take(16 * 1024);
    let cache: CachedWalk = serde_json::from_reader(reader).ok()?;
    if cache.agent_directory != agent
        || !cache_is_fresh(unix_ms(), cache.measured_at_unix_ms)
        || !cache
            .categories
            .keys()
            .map(String::as_str)
            .eq(CATEGORIES
                .into_iter()
                .collect::<std::collections::BTreeSet<_>>())
        || !cache
            .outside_data_directory
            .keys()
            .map(String::as_str)
            .eq(OUTSIDE
                .into_iter()
                .collect::<std::collections::BTreeSet<_>>())
    {
        return None;
    }
    Some(WalkResult::from_cache(cache, None))
}

fn save_cache(directory: &Path, agent: &Path, walk: &WalkResult) -> io::Result<()> {
    if !walk.complete {
        return Ok(());
    }
    match fs::create_dir(directory) {
        Ok(()) => {}
        Err(error) if error.kind() == io::ErrorKind::AlreadyExists && plain(directory, true) => {}
        Err(error) => return Err(error),
    }
    let temp = directory.join(format!(
        "system-snapshot-{}-{}.tmp",
        std::process::id(),
        unix_ms()
    ));
    let file = OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&temp)?;
    let cache = CachedWalk {
        agent_directory: agent.to_owned(),
        measured_at_unix_ms: walk.measured_at_unix_ms,
        categories: walk.categories.clone(),
        outside_data_directory: walk.outside_data_directory.clone(),
        skipped_entries: walk.skipped_entries,
    };
    let result = (|| {
        let mut writer = BufWriter::new(file);
        serde_json::to_writer(&mut writer, &cache)?;
        writer.flush()?;
        drop(writer);
        fs::rename(&temp, directory.join(CACHE_NAME))
    })();
    if result.is_err() {
        let _ = fs::remove_file(&temp);
    }
    result
}

fn mount_key(path: &Path) -> PathBuf {
    #[cfg(windows)]
    {
        let text = path.to_string_lossy().to_lowercase();
        if let Some(path) = text.strip_prefix(r"\\?\unc\") {
            return PathBuf::from(format!(r"\\{path}"));
        }
        return PathBuf::from(text.strip_prefix(r"\\?\").unwrap_or(&text));
    }
    #[cfg(not(windows))]
    path.to_owned()
}

fn disk_free(data: &Path) -> Option<u64> {
    let path = mount_key(&fs::canonicalize(data).ok()?);
    let disks = sysinfo::Disks::new_with_refreshed_list().ok()?;
    disks
        .iter()
        .filter(|disk| path.starts_with(mount_key(disk.mount_point())))
        .max_by_key(|disk| disk.mount_point().components().count())
        .map(|disk| disk.available_space())
}

pub(crate) fn collect(data: &Path, agent: &Path) -> Storage {
    let cache_directory = data.join("cache");
    let cached = plain(data, true)
        .then(|| load_cache(&cache_directory, agent))
        .flatten();
    let cache_hit = cached.is_some();
    let walk = cached.unwrap_or_else(|| {
        let result = walk(
            data,
            agent,
            &std::env::temp_dir(),
            WALK_DURATION,
            ENTRY_LIMIT,
        );
        if plain(data, true) {
            let _ = save_cache(&cache_directory, agent, &result);
        }
        result
    });
    Storage {
        walk,
        cache_hit,
        disk_free_bytes: disk_free(data),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicU64, Ordering};

    static TEST_DIR_COUNTER: AtomicU64 = AtomicU64::new(0);

    struct TestDirectory(PathBuf);
    impl TestDirectory {
        fn new() -> Self {
            let seq = TEST_DIR_COUNTER.fetch_add(1, Ordering::Relaxed);
            let root = std::env::temp_dir().join(format!(
                "system-snapshot-test-{}-{}-{}",
                std::process::id(),
                seq,
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .unwrap()
                    .as_nanos()
            ));
            fs::create_dir(&root).unwrap();
            Self(root)
        }
    }
    impl Drop for TestDirectory {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn categories_hard_links_and_external_roots() {
        let dir = TestDirectory::new();
        let data = dir.0.join("data");
        let temp = dir.0.join("temp");
        let agent = dir.0.join("agent");
        for path in [
            &data.join("pi/sessions"),
            &data.join("pi/unrelated"),
            &agent,
            &temp.join("umeko-command-host-example"),
        ] {
            fs::create_dir_all(path).unwrap();
        }
        fs::write(data.join("pi/sessions/session.jsonl"), b"123").unwrap();
        fs::hard_link(
            data.join("pi/sessions/session.jsonl"),
            data.join("sessions.json"),
        )
        .unwrap();
        fs::write(data.join("pi/unrelated/test"), b"45").unwrap();
        fs::write(agent.join("extension.js"), b"7890").unwrap();
        fs::write(temp.join("umeko-command-host-example/endpoint"), b"1").unwrap();
        #[cfg(unix)]
        std::os::unix::fs::symlink(&agent, data.join("external-link")).unwrap();
        #[cfg(windows)]
        assert!(
            std::process::Command::new("cmd")
                .args(["/C", "mklink", "/J"])
                .arg(data.join("external-link"))
                .arg(&agent)
                .output()
                .unwrap()
                .status
                .success()
        );
        let measured = walk(&data, &agent, &temp, WALK_DURATION, ENTRY_LIMIT);
        assert_eq!(measured.total_bytes, 8);
        assert_eq!(measured.file_count, 3);
        assert_eq!(measured.categories["conversationRecords"].bytes, 6);
        assert_eq!(measured.categories["other"].bytes, 2);
        assert_eq!(measured.outside_data_directory["piAgent"].bytes, 4);
        assert_eq!(measured.outside_data_directory["temporary"].bytes, 1);
        assert!(measured.complete);
    }

    #[test]
    fn missing_or_unreadable_entries_are_counted() {
        let dir = TestDirectory::new();
        let measured = walk(
            &dir.0.join("missing"),
            &dir.0.join("unused-agent"),
            &dir.0,
            WALK_DURATION,
            ENTRY_LIMIT,
        );
        assert_eq!(measured.skipped_entries, 1);
        assert_eq!(measured.total_bytes, 0);
    }

    #[test]
    fn limits_return_partial_data_and_do_not_cache() {
        let dir = TestDirectory::new();
        fs::write(dir.0.join("file1"), b"1").unwrap();
        fs::write(dir.0.join("file2"), b"2").unwrap();
        let partial = walk(&dir.0, &dir.0, &dir.0, WALK_DURATION, 2);
        assert_eq!(partial.total_bytes, 1);
        assert!(!partial.complete);
        assert_eq!(partial.limit_reached, Some("entryCount"));
        save_cache(&dir.0.join("cache"), &dir.0, &partial).unwrap();
        assert!(!dir.0.join("cache").exists());
        let expired = walk(&dir.0, &dir.0, &dir.0, Duration::ZERO, ENTRY_LIMIT);
        assert_eq!(expired.limit_reached, Some("time"));
    }

    #[test]
    fn cache_expires_after_one_minute() {
        assert!(cache_is_fresh(65_999, 6_000));
        assert!(!cache_is_fresh(66_000, 6_000));
        assert!(!cache_is_fresh(5_999, 6_000));
        let dir = TestDirectory::new();
        let result = walk(&dir.0, &dir.0, &dir.0, WALK_DURATION, ENTRY_LIMIT);
        let cache = dir.0.join("cache");
        save_cache(&cache, &dir.0, &result).unwrap();
        assert!(load_cache(&cache, &dir.0).is_some());
        assert!(load_cache(&cache, &dir.0.join("different-agent")).is_none());
    }
}
