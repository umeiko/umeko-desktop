//! Retire only older managed QuoteMem services after the new instance is ready.
use super::*;

pub(crate) fn run(request: &Request, store: &Store, catalog: &Catalog) -> Result<Value> {
    let current = catalog
        .assets
        .iter()
        .find(|a| a.id == QUOTEMEM)
        .context("Missing QuoteMem catalog entry")?;
    let (platform, source) = store
        .variant(current)
        .context("Unsupported QuoteMem platform")?;
    let live = store.folder(current, platform);
    let active = version(&current.version).context("Invalid current release")?;
    // A delayed readiness notification cannot authorize cleanup after a root,
    // platform or version change. No deletion target comes from the caller.
    if request.installed_version != current.version
        || request.path != live.join(portable_path(&source.paths["engine"])?)
    {
        bail!("QuoteMem service changed before cleanup");
    }
    store.installed(current, platform, source)?;
    let base = live.parent().unwrap().parent().unwrap();
    let mut removed = vec![];
    let mut deferred = vec![];
    for entry in fs::read_dir(base)? {
        let entry = entry?;
        let Ok(name) = entry.file_name().into_string() else {
            continue;
        };
        if version(&name).is_none_or(|v| v >= active) {
            continue;
        }
        match retire(store, &entry.path(), &name, platform, source) {
            Ok(true) => removed.push(name),
            Ok(false) => (),
            Err(_) => deferred.push(name),
        }
    }
    Ok(json!({"removedVersions":removed, "deferredVersions":deferred}))
}

fn retire(
    store: &Store,
    parent: &Path,
    name: &str,
    platform: &str,
    source: &Source,
) -> Result<bool> {
    let folder = parent.join(platform);
    let retired = parent.join(format!(".retired-{platform}"));
    let lock_path = parent.join(".install.lock");
    checked_path(store.root, &lock_path)?;
    if !lock_path.is_file() {
        return Ok(false);
    }
    // Don't wait for a different profile, running service or installation.
    let mut options = OpenOptions::new();
    options.read(true).write(true);
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.share_mode(0);
    }
    let lock = options.open(&lock_path)?;
    lock.try_lock()?;
    let mut removed = false;
    // A previous cleanup may have stopped partway through. The manifest is
    // deleted last so retries can still prove ownership of the remaining files.
    for dir in [&retired, &folder] {
        checked_path(store.root, dir)?;
        if !dir.try_exists()? {
            continue;
        }
        let manifest = dir.join("asset.json");
        checked_path(store.root, &manifest)?;
        if !manifest.is_file() {
            bail!("Missing QuoteMem manifest");
        }
        let saved = read_installed_record(File::open(&manifest)?)?;
        let filename = package_name(name, platform).context("Unknown QuoteMem platform")?;
        if saved.schema != 1
            || saved.id != QUOTEMEM
            || saved.platform != platform
            || saved.version != name
            || saved.url != package_url(name, &filename)
            || !saved.revision.starts_with(".prepare-")
            || !source
                .paths
                .values()
                .all(|path| saved.files.contains_key(path))
        {
            bail!("Unrecognized QuoteMem installation");
        }
        let mut entries = Vec::new();
        collect(dir, Path::new(""), &saved, &mut entries)?;
        if dir == &folder {
            fs::rename(&folder, &retired)?;
        }
        for (relative, is_dir) in entries {
            let path = retired.join(relative);
            if is_dir {
                fs::remove_dir(path)?;
            } else {
                fs::remove_file(path)?;
            }
        }
        fs::remove_file(retired.join("asset.json"))?;
        fs::remove_dir(&retired)?;
        removed = true;
    }
    // Only a completed or interrupted download for this exact platform.
    let prefix = format!(".download-{platform}-");
    for entry in fs::read_dir(parent)? {
        let entry = entry?;
        if entry
            .file_name()
            .to_str()
            .and_then(|s| s.strip_prefix(&prefix))
            .and_then(|s| s.strip_suffix(".part"))
            .is_some_and(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
            && entry.file_type()?.is_file()
        {
            checked_path(store.root, &entry.path())?;
            fs::remove_file(entry.path())?;
            removed = true;
        }
    }
    if removed && lock.metadata()?.len() == 0 && fs::read_dir(parent)?.count() == 1 {
        drop(lock);
        let _ = fs::remove_file(lock_path);
        let _ = fs::remove_dir(parent);
    }
    Ok(removed)
}

// Check the entire tree before renaming it. Leave user additions, modified
// files, links and other unexpected entries untouched.
fn collect(
    root: &Path,
    relative: &Path,
    saved: &Installed,
    entries: &mut Vec<(PathBuf, bool)>,
) -> Result<()> {
    for entry in fs::read_dir(root.join(relative))? {
        let entry = entry?;
        let path = relative.join(entry.file_name());
        let meta = fs::symlink_metadata(entry.path())?;
        if is_redirected(&meta) {
            bail!("Unexpected link in QuoteMem installation");
        }
        if path == Path::new("asset.json") {
            continue;
        }
        let key = path
            .to_str()
            .context("Invalid package path")?
            .replace('\\', "/");
        if meta.is_dir() {
            let prefix = format!("{key}/");
            if !saved
                .files
                .range(prefix.clone()..)
                .next()
                .is_some_and(|(k, _)| k.starts_with(&prefix))
            {
                bail!("Unexpected directory in QuoteMem installation");
            }
            collect(root, &path, saved, entries)?;
        } else if meta.is_file() {
            let info = saved
                .files
                .get(&key)
                .context("Unmanaged file in QuoteMem installation")?;
            archive::verify_file(&entry.path(), info)?;
        } else {
            bail!("Unexpected file in QuoteMem installation");
        }
        entries.push((path, meta.is_dir()));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn install(store: &Store, asset: &Asset, ver: &str) -> Result<PathBuf> {
        let (platform, source) = store.variant(asset).unwrap();
        let base = store.root.join("engines").join(QUOTEMEM).join(ver);
        let folder = base.join(platform);
        let mut files = BTreeMap::new();
        for path in source.paths.values() {
            let dest = folder.join(path);
            fs::create_dir_all(dest.parent().unwrap())?;
            files.insert(path, copy_hashed(&b"ok"[..], File::create(dest)?, 2)?);
        }
        File::create(base.join(".install.lock"))?;
        fs::write(
            folder.join("asset.json"),
            json!({
                "schema":1,"id":QUOTEMEM,"platform":platform,"version":ver,"bytes":source.bytes,
                "url":package_url(ver,&package_name(ver,platform).unwrap()),"sha256":source.sha256,
                "revision":".prepare-test", "files":files
            })
            .to_string(),
        )?;
        Ok(folder)
    }

    #[test]
    fn cleanup_is_scoped_to_older_unmodified_idle_platform_installs() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let store = Store {
            root: temp.path(),
            resources: temp.path(),
            platform: "windows-x64".into(),
        };
        let catalog: Catalog = serde_json::from_str(CATALOG)?;
        let asset = catalog.assets.iter().find(|a| a.id == QUOTEMEM).unwrap();
        let live = install(&store, asset, &asset.version)?;
        let old = install(&store, asset, "0.5.9")?;
        let locked = install(&store, asset, "0.5.10")?;
        let other = install(
            &Store {
                platform: "macos-arm64".into(),
                ..store
            },
            asset,
            "0.5.9",
        )?;
        let newer = install(&store, asset, "0.10.0")?;
        let changed = install(&store, asset, "0.5.6")?;
        fs::write(changed.join("python/python.exe"), "no")?;
        let extra = install(&store, asset, "0.5.7")?;
        fs::write(extra.join("notes.txt"), "keep")?;
        let part = old
            .parent()
            .unwrap()
            .join(format!(".download-windows-x64-{}.part", "a".repeat(64)));
        fs::write(&part, "cache")?;
        let lock = lock_directory(locked.parent().unwrap())?;
        let mut request: Request = serde_json::from_value(json!({"operation":"cleanup-quotemem",
            "root":store.root,"resources":store.root,"path":live.join("python/python.exe"),
            "installedVersion":"0.5.9"}))?;
        assert!(run(&request, &store, &catalog).is_err());
        assert!(old.exists());
        request.installed_version.clone_from(&asset.version);
        let result = run(&request, &store, &catalog)?;
        assert_eq!(result["removedVersions"], json!(["0.5.9"]));
        assert!(!old.exists() && !part.exists());
        assert!(locked.exists() && other.exists() && newer.exists() && live.exists());
        assert!(changed.join("python/python.exe").exists() && extra.join("notes.txt").exists());
        drop(lock);
        let retired = locked.parent().unwrap().join(".retired-windows-x64");
        fs::rename(&locked, &retired)?;
        fs::remove_file(retired.join("python/python.exe"))?;
        let again = run(&request, &store, &catalog)?;
        assert_eq!(again["removedVersions"], json!(["0.5.10"]));
        assert!(!retired.exists());
        assert_eq!(again["deferredVersions"].as_array().unwrap().len(), 2);
        Ok(())
    }
}
