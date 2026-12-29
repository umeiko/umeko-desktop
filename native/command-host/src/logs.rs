use std::{
    ffi::OsStr,
    fs, io,
    path::{Path, PathBuf},
    sync::Arc,
    thread,
    time::{Duration, SystemTime},
};

const BUDGET: u64 = 512 * 1024 * 1024;
const SWEEP_INTERVAL: Duration = Duration::from_secs(60);
const FILES: [&str; 3] = ["stdout.log", "stderr.log", "finished"];

pub struct Store {
    root: PathBuf,
    settings: PathBuf,
}

pub struct Output {
    directory: PathBuf,
}

impl Output {
    pub fn stdout(&self) -> PathBuf {
        self.directory.join(FILES[0])
    }

    pub fn stderr(&self) -> PathBuf {
        self.directory.join(FILES[1])
    }

    pub fn finish(&self) -> io::Result<()> {
        fs::File::create_new(self.directory.join(FILES[2])).map(|_| ())
    }
}

fn job_id(name: &str) -> bool {
    name.len() == 36
        && name.bytes().enumerate().all(|(index, byte)| match index {
            8 | 13 | 18 | 23 => byte == b'-',
            _ => byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte),
        })
}

fn link(metadata: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    metadata.file_type().is_symlink()
}

fn ordinary_directory(path: &Path) -> bool {
    fs::symlink_metadata(path).is_ok_and(|metadata| metadata.is_dir() && !link(&metadata))
}

fn own_files(path: &Path) -> io::Result<Vec<fs::DirEntry>> {
    if !ordinary_directory(path) {
        return Err(io::ErrorKind::InvalidData.into());
    }
    fs::read_dir(path)?
        .map(|entry| {
            let entry = entry?;
            let metadata = fs::symlink_metadata(entry.path())?;
            if !metadata.is_file()
                || link(&metadata)
                || !FILES
                    .iter()
                    .any(|name| entry.file_name() == OsStr::new(name))
            {
                return Err(io::ErrorKind::InvalidData.into());
            }
            Ok(entry)
        })
        .collect()
}

fn remove_evicted(path: &Path) -> io::Result<()> {
    for entry in own_files(path)? {
        fs::remove_file(entry.path())?;
    }
    fs::remove_dir(path)
}

impl Store {
    pub fn start(profile: &Path) -> Option<Arc<Self>> {
        if !profile.is_absolute() {
            return None;
        }
        let root = profile.join("command-logs");
        match fs::create_dir(&root) {
            Ok(()) => (),
            Err(error)
                if error.kind() == io::ErrorKind::AlreadyExists && ordinary_directory(&root) =>
            {
                ()
            }
            Err(_) => return None,
        }
        let store = Arc::new(Self {
            root,
            settings: profile.join("settings.json"),
        });
        let sweeper = Arc::clone(&store);
        thread::spawn(move || loop {
            sweeper.sweep(SystemTime::now(), sweeper.retention(), BUDGET);
            thread::sleep(SWEEP_INTERVAL);
        });
        Some(store)
    }

    pub fn allocate(&self, id: &str) -> Option<Output> {
        if !job_id(id) || !ordinary_directory(&self.root) {
            return None;
        }
        let directory = self.root.join(id);
        fs::create_dir(&directory).ok()?;
        Some(Output { directory })
    }

    fn retention(&self) -> Duration {
        let settings = fs::read(&self.settings)
            .ok()
            .and_then(|bytes| serde_json::from_slice::<serde_json::Value>(&bytes).ok());
        let hours = if settings
            .as_ref()
            .and_then(|settings| settings["desktop"]["backgroundJobLogRetentionHours"].as_u64())
            == Some(1)
        {
            1
        } else {
            24
        };
        Duration::from_secs(hours * 3600)
    }

    fn evict(&self, path: &Path, id: &str) -> bool {
        if own_files(path).is_err() {
            return false;
        }
        // Move the pair out of view together. A later sweep can finish a deletion
        // interrupted by shutdown or a Windows reader still holding the file.
        let evicted = self.root.join(format!("{id}.expired"));
        if fs::rename(path, &evicted).is_err() {
            return false;
        }
        let _ = remove_evicted(&evicted);
        true
    }

    fn sweep(&self, now: SystemTime, retention: Duration, budget: u64) {
        if !ordinary_directory(&self.root) {
            return;
        }
        let Ok(entries) = fs::read_dir(&self.root) else {
            return;
        };
        let mut completed = Vec::new();
        let mut bytes = 0u64;
        for entry in entries.flatten() {
            let Ok(name) = entry.file_name().into_string() else {
                continue;
            };
            let path = entry.path();
            if name.strip_suffix(".expired").is_some_and(job_id) {
                let _ = remove_evicted(&path);
                continue;
            }
            if !job_id(&name) || !ordinary_directory(&path) {
                continue;
            }
            let Ok(finished) = fs::symlink_metadata(path.join(FILES[2])) else {
                continue;
            };
            if !finished.is_file() || link(&finished) {
                continue;
            }
            let age = finished
                .modified()
                .ok()
                .and_then(|time| now.duration_since(time).ok())
                .unwrap_or_default();
            if age >= retention && self.evict(&path, &name) {
                continue;
            }
            let size = FILES[..2]
                .iter()
                .filter_map(|name| fs::symlink_metadata(path.join(name)).ok())
                .filter(|file| file.is_file() && !link(file))
                .fold(0u64, |size, file| size.saturating_add(file.len()));
            bytes = bytes.saturating_add(size);
            // Give the bridge time to capture its receipt before quota eviction.
            if age >= SWEEP_INTERVAL {
                completed.push((age, name, path, size));
            }
        }
        if bytes > budget {
            completed.sort_unstable_by(|a, b| b.0.cmp(&a.0).then(a.1.cmp(&b.1)));
            for (_, id, path, size) in completed {
                if self.evict(&path, &id) {
                    bytes = bytes.saturating_sub(size);
                }
                if bytes <= budget {
                    break;
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    struct TestProfile(PathBuf);

    impl Drop for TestProfile {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    #[test]
    fn sweep_preserves_active_recent_and_unrecognized_files() {
        let nonce = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path =
            std::env::temp_dir().join(format!("umeko-command-logs-{}-{nonce}", std::process::id()));
        fs::create_dir(&path).unwrap();
        let profile = TestProfile(path);
        let store = Store {
            root: profile.0.join("command-logs"),
            settings: profile.0.join("settings.json"),
        };
        fs::create_dir(&store.root).unwrap();
        let now = SystemTime::now();
        let make_job = |index, age: Option<Duration>| {
            let id = format!("12345678-1234-1234-1234-{index:012x}");
            let output = store.allocate(&id).unwrap();
            fs::write(output.stdout(), "stdout").unwrap();
            fs::write(output.stderr(), "stderr").unwrap();
            if let Some(age) = age {
                output.finish().unwrap();
                fs::File::options()
                    .write(true)
                    .open(output.directory.join("finished"))
                    .unwrap()
                    .set_modified(now - age)
                    .unwrap();
            }
            output.directory
        };
        let oldest = make_job(0, Some(Duration::from_secs(7200)));
        let recent = make_job(1, Some(Duration::from_secs(120)));
        let active = make_job(2, None);
        let just_finished = make_job(3, Some(Duration::from_secs(20)));
        let unknown = make_job(4, Some(Duration::from_secs(10800)));
        fs::write(unknown.join("notes.txt"), "keep").unwrap();
        let interrupted = store
            .root
            .join("12345678-1234-1234-1234-000000000005.expired");
        fs::create_dir(&interrupted).unwrap();
        fs::write(interrupted.join("stdout.log"), "remove").unwrap();

        assert_eq!(store.retention(), Duration::from_secs(86400));
        store.sweep(now, store.retention(), 36);
        assert!(!oldest.exists());
        assert!(!interrupted.exists());
        for directory in [&recent, &active, &just_finished, &unknown] {
            assert!(directory.join("stdout.log").exists());
        }
        assert_eq!(fs::read(unknown.join("notes.txt")).unwrap(), b"keep");
        store.sweep(now, store.retention(), 1);
        assert!(!recent.exists());
        assert!(just_finished.exists());
        assert!(active.exists());
    }
}
