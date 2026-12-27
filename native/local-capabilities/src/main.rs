mod archive;
mod data_qa;
mod download;
mod updates;

use anyhow::{Context, Result, anyhow, bail};
use archive::{FileInfo, copy_hashed, portable_path};
use reqwest::{Certificate, Client, Url, redirect::Policy};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::{
    collections::BTreeMap,
    env, fs,
    error::Error as StdError,
    fs::{File, OpenOptions},
    io::{self, BufWriter, Read, Write},
    path::{Path, PathBuf},
    time::Duration,
};
use tempfile::Builder;

const CATALOG: &str = include_str!("../catalog.json");
const MAX_METADATA: u64 = 8 * 1024 * 1024;
const BF16_PARTS: [&str; 2] = ["image-bf16-part1", "image-bf16-part2"];

/// An error which crosses the JSON boundary without losing its actionable code.
/// The Python caller uses this to distinguish a live lock from a permission or
/// catalog error and can show the appropriate user-facing message.
#[derive(Debug)]
struct NativeCapabilityError {
    code: &'static str,
    message: String,
}

impl NativeCapabilityError {
    fn new(code: &'static str, message: impl Into<String>) -> Self {
        Self { code, message: message.into() }
    }
}

impl std::fmt::Display for NativeCapabilityError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

impl StdError for NativeCapabilityError {}

fn native_error(code: &'static str, message: impl Into<String>) -> anyhow::Error {
    anyhow::Error::new(NativeCapabilityError::new(code, message))
}

fn io_error_code(error: &io::Error) -> &'static str {
    #[cfg(windows)]
    if matches!(error.raw_os_error(), Some(32 | 33 | 170)) {
        return "in_use";
    }
    if error.kind() == io::ErrorKind::ResourceBusy {
        return "in_use";
    }
    if error.kind() == io::ErrorKind::PermissionDenied {
        return "permission_denied";
    }
    "error"
}

#[cfg(windows)]
fn windows_delete_probe(path: &Path) -> bool {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Foundation::{CloseHandle, ERROR_LOCK_VIOLATION, ERROR_SHARING_VIOLATION, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::Storage::FileSystem::{
        CreateFileW, FILE_FLAG_BACKUP_SEMANTICS, FILE_SHARE_DELETE, FILE_SHARE_READ,
        FILE_SHARE_WRITE, OPEN_EXISTING,
    };
    const DELETE_ACCESS: u32 = 0x0001_0000;
    fn probe_one(path: &Path) -> Option<bool> {
        let mut wide: Vec<u16> = path.as_os_str().encode_wide().collect();
        wide.push(0);
        // Asking for DELETE while allowing every sharing mode distinguishes a
        // genuine child lock from an ACL denial (both can surface as error 5 on
        // a directory rename).
        let handle = unsafe {
            CreateFileW(
                wide.as_ptr(),
                DELETE_ACCESS,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                std::ptr::null(),
                OPEN_EXISTING,
                FILE_FLAG_BACKUP_SEMANTICS,
                std::ptr::null_mut(),
            )
        };
        if handle == INVALID_HANDLE_VALUE {
            let code = unsafe { windows_sys::Win32::Foundation::GetLastError() };
            return Some(matches!(code, ERROR_SHARING_VIOLATION | ERROR_LOCK_VIOLATION));
        }
        unsafe { CloseHandle(handle) };
        None
    }
    if probe_one(path) == Some(true) {
        return true;
    }
    let Ok(entries) = fs::read_dir(path) else { return false };
    for entry in entries.flatten() {
        let child = entry.path();
        let Ok(meta) = fs::symlink_metadata(&child) else { continue };
        if is_redirected(&meta) {
            continue;
        }
        let locked = if meta.is_dir() {
            windows_delete_probe(&child)
        } else {
            probe_one(&child) == Some(true)
        };
        if locked {
            return true;
        }
    }
    false
}

#[cfg(not(windows))]
fn windows_delete_probe(_path: &Path) -> bool {
    false
}

fn classify_move_error(source: &Path, error: &io::Error) -> &'static str {
    let code = io_error_code(error);
    if code == "in_use" || windows_delete_probe(source) {
        "in_use"
    } else {
        code
    }
}

fn structured_error(error: &anyhow::Error) -> (&'static str, String) {
    for cause in error.chain() {
        if let Some(native) = cause.downcast_ref::<NativeCapabilityError>() {
            return (native.code, native.message.clone());
        }
        if let Some(io_error) = cause.downcast_ref::<io::Error>() {
            let code = io_error_code(io_error);
            if code == "in_use" {
                return (code, "文件正在被当前任务使用，结束后可删除。".into());
            }
            if code != "error" {
                return (code, error.to_string());
            }
        }
    }
    ("error", format!("{error:#}"))
}

#[derive(Deserialize)]
struct Catalog {
    schema: u32,
    assets: Vec<Asset>,
    #[serde(default, rename = "previousAssets")]
    previous_assets: Vec<Asset>,
    #[serde(rename = "imageBf16Model")]
    image_bf16_model: Option<FileInfo>,
}

#[derive(Clone, Deserialize)]
struct Asset {
    id: String,
    capability: String,
    kind: String,
    version: String,
    names: [String; 2],
    #[serde(default)]
    variants: BTreeMap<String, Source>,
    bundled: Option<BTreeMap<String, String>>,
}

#[derive(Clone, Deserialize, Serialize)]
struct Source {
    #[serde(default)]
    mirrors: Vec<String>,
    url: String,
    sha256: String,
    bytes: u64,
    format: String,
    #[serde(default)]
    prefix: String,
    paths: BTreeMap<String, String>,
    #[serde(default)]
    member: String,
    #[serde(default)]
    executable: Vec<String>,
    #[serde(default, rename = "cpuFeatures")]
    cpu_features: Vec<String>,
    // Checksums of the runtime files in the pinned package, for migrating unpacked copies.
    #[serde(default, rename = "legacyFiles")]
    legacy_files: BTreeMap<String, FileInfo>,
    #[serde(default, rename = "optionalPaths")]
    optional_paths: Vec<String>,
}

impl Source {
    fn filename(&self) -> &str {
        self.url.rsplit('/').next().unwrap_or("")
    }
}

/// Move every live item belonging to an asset into one same-filesystem
/// staging directory.  A rename is the transaction boundary on Windows: until
/// every rename succeeds, the original installation remains recoverable.
fn move_to_trash(source: &Path, staging: &Path, name: &str) -> Result<PathBuf> {
    let metadata = fs::symlink_metadata(source)?;
    if is_redirected(&metadata) {
        return Err(native_error(
            "unmanaged_path",
            "Managed asset paths cannot be symbolic links or reparse points",
        ));
    }
    let destination = staging.join(name);
    let mut retries = if cfg!(windows) { 4 } else { 0 };
    while let Err(error) = fs::rename(source, &destination) {
        if classify_move_error(source, &error) == "in_use" {
            if retries > 0 {
                retries -= 1;
                std::thread::sleep(std::time::Duration::from_millis(50));
                continue;
            }
            return Err(native_error("in_use", "文件正在被当前任务使用，结束后可删除。"));
        }
        return Err(error)
            .with_context(|| format!("Could not retire managed asset item {}", source.display()));
    }
    Ok(destination)
}

fn restore_retired(moved: &[(PathBuf, PathBuf)]) -> Result<()> {
    let mut first_error = None;
    for (original, retired) in moved.iter().rev() {
        match fs::symlink_metadata(retired) {
            Ok(_) => {
                if let Err(error) = fs::rename(retired, original) {
                    if first_error.is_none() {
                        first_error = Some(error);
                    }
                }
            }
            Err(error) if error.kind() == io::ErrorKind::NotFound => {}
            Err(error) => {
                if first_error.is_none() {
                    first_error = Some(error);
                }
            }
        }
    }
    if let Some(error) = first_error {
        Err(error.into())
    } else {
        Ok(())
    }
}

fn cleanup_retired(staging: &Path) -> Result<()> {
    fs::remove_dir_all(staging).with_context(|| {
        format!("Could not clean retired managed asset files {}", staging.display())
    })
}

fn retire_asset_directory(
    root: &Path,
    primary: &Path,
    associated: &[PathBuf],
    cleanup: impl FnOnce(&Path) -> Result<()>,
) -> Result<bool> {
    let items = std::iter::once(primary).chain(associated.iter().map(PathBuf::as_path));
    for item in items.clone() {
        if item == root || !item.starts_with(root) || checked_path(root, item).is_err() {
            return Err(native_error("unmanaged_path", "Invalid managed asset path"));
        }
    }
    let trash_root = root.join(".trash");
    checked_path(root, &trash_root)?;
    fs::create_dir_all(&trash_root)?;
    // Disable TempDir's automatic deletion before moving any live file.
    let staging = Builder::new().prefix(".retired-").tempdir_in(&trash_root)?.keep();
    let mut moved = Vec::with_capacity(associated.len() + 1);
    for (index, item) in items.enumerate() {
        match move_to_trash(item, &staging, &index.to_string()) {
            Ok(retired) => moved.push((item.to_owned(), retired)),
            Err(error) => {
                if let Err(restore) = restore_retired(&moved) {
                    return Err(native_error("rollback_failed", format!(
                        "Could not restore files from {}: {restore}", staging.display()
                    )));
                }
                let _ = fs::remove_dir(&staging);
                return Err(error);
            }
        }
    }
    // Keep the completion marker outside the recursively deleted staging tree.
    // If Windows stops remove_dir_all at a locked child, the marker remains so
    // startup can retry cleanup without touching an in-flight transaction.
    let marker = staging
        .parent()
        .unwrap_or(&staging)
        .join(format!(
            "{}.complete",
            staging.file_name().unwrap_or_default().to_string_lossy()
        ));
    if File::create(&marker).is_err() {
        return Ok(cleanup(&staging).is_err());
    }
    match cleanup(&staging) {
        Ok(()) => {
            let _ = fs::remove_file(marker);
            Ok(false)
        }
        Err(_) => Ok(true),
    }
}

#[derive(Deserialize, Serialize)]
struct Installed {
    schema: u32,
    id: String,
    version: String,
    platform: String,
    url: String,
    sha256: String,
    bytes: u64,
    #[serde(default)]
    revision: String,
    files: BTreeMap<String, FileInfo>,
}

fn read_installed_record(input: impl Read) -> Result<Installed> {
    // serde_json::from_reader(File) issues one OS read per byte. A single
    // QuoteMem manifest can contain several MB of per-file checksums.
    let mut bytes = Vec::new();
    input.take(MAX_METADATA + 1).read_to_end(&mut bytes)?;
    if bytes.len() as u64 > MAX_METADATA {
        bail!("Installed asset metadata exceeds the size limit");
    }
    Ok(serde_json::from_slice(&bytes)?)
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase", deny_unknown_fields)]
struct Request {
    operation: String,
    root: PathBuf,
    resources: PathBuf,
    #[serde(default)]
    id: String,
    #[serde(default)]
    path: PathBuf,
    #[serde(default)]
    proxy: Option<String>,
    #[serde(default)]
    system_proxy: Option<String>,
    #[serde(default)]
    prefer_direct: bool,
    #[serde(default)]
    ca_file: Option<PathBuf>,
    #[serde(default)]
    progress: bool,
    #[serde(default)]
    anchor: String,
    #[serde(default)]
    paths: Vec<PathBuf>,
    #[serde(default)]
    updates: BTreeMap<String, updates::Pin>,
    #[serde(default)]
    installed_version: String,
    #[serde(default)]
    kind: String,
}

fn supports_cpu_feature(feature: &str) -> bool {
    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    return match feature {
        "avx2" => std::arch::is_x86_feature_detected!("avx2"),
        "fma" => std::arch::is_x86_feature_detected!("fma"),
        "f16c" => std::arch::is_x86_feature_detected!("f16c"),
        _ => false,
    };
    #[cfg(not(any(target_arch = "x86", target_arch = "x86_64")))]
    {
        let _ = feature;
        false
    }
}

fn cua_url(platform: &str) -> String {
    let suffix = if platform == "windows-x64" {
        "win-x64"
    } else {
        platform
    };
    format!("bundle://local-capabilities/umeko-cua-{suffix}.zip")
}

fn platform() -> String {
    let arch = match env::consts::ARCH {
        "x86_64" => "x64",
        "aarch64" => "arm64",
        other => other,
    };
    format!("{}-{arch}", env::consts::OS)
}

fn is_redirected(metadata: &fs::Metadata) -> bool {
    #[cfg(windows)]
    {
        use std::os::windows::fs::MetadataExt;
        metadata.file_attributes() & 0x400 != 0
    }
    #[cfg(not(windows))]
    {
        metadata.file_type().is_symlink()
    }
}

fn checked_path(root: &Path, path: &Path) -> Result<()> {
    let mut path = path;
    loop {
        match fs::symlink_metadata(path) {
            Ok(metadata) if is_redirected(&metadata) => {
                bail!("Managed paths cannot redirect outside the library")
            }
            Err(err) if err.kind() != io::ErrorKind::NotFound => return Err(err.into()),
            _ => (),
        }
        if path == root {
            return Ok(());
        }
        path = path.parent().context("Path escaped the asset library")?;
    }
}

fn absolute_root(path: &Path) -> Result<()> {
    if !path.is_absolute()
        || path.parent().is_none()
        || path
            .components()
            .any(|part| matches!(part, std::path::Component::ParentDir))
        || path.to_string_lossy().starts_with(r"\\")
    {
        bail!("Use an absolute local asset library directory");
    }
    Ok(())
}

fn path_map(root: &Path, paths: &BTreeMap<String, String>) -> Result<BTreeMap<String, PathBuf>> {
    paths
        .iter()
        .map(|(key, relative)| {
            let path = if relative == "." {
                root.to_path_buf()
            } else {
                root.join(portable_path(relative)?)
            };
            checked_path(root, &path)?;
            Ok((key.clone(), path))
        })
        .collect()
}

fn allowed_resource_roots(resources: &Path) -> Vec<PathBuf> {
    let mut roots = Vec::new();
    if let Ok(canon) = fs::canonicalize(resources) {
        roots.push(canon);
    }
    // PyInstaller macOS .app bundles place --add-data files in Contents/Resources
    // and expose them through symlinks inside Contents/Frameworks.
    if resources.file_name().and_then(|name| name.to_str()) == Some("Frameworks")
        && let Some(contents) = resources.parent()
        && contents.file_name().and_then(|name| name.to_str()) == Some("Contents")
        && let Ok(canon) = fs::canonicalize(contents.join("Resources"))
        && !roots.contains(&canon)
    {
        roots.push(canon);
    }
    roots
}

fn checked_bundled_path(resources: &Path, allowed_roots: &[PathBuf], path: &Path) -> Result<()> {
    let mut cur = path;
    loop {
        match fs::symlink_metadata(cur) {
            Ok(metadata) if is_redirected(&metadata) => {
                let target = fs::canonicalize(cur)
                    .context("Bundled resource symlink target could not be resolved")?;
                if !allowed_roots.iter().any(|root| target.starts_with(root)) {
                    bail!("Bundled resource paths cannot redirect outside the application bundle");
                }
            }
            Err(err) if err.kind() != io::ErrorKind::NotFound => return Err(err.into()),
            _ => (),
        }
        if cur == resources {
            return Ok(());
        }
        cur = cur.parent().context("Path escaped application resources")?;
    }
}

fn bundled_path_map(
    resources: &Path,
    paths: &BTreeMap<String, String>,
) -> Result<BTreeMap<String, PathBuf>> {
    let allowed_roots = allowed_resource_roots(resources);
    paths
        .iter()
        .map(|(key, relative)| {
            let path = if relative == "." {
                resources.to_path_buf()
            } else {
                resources.join(portable_path(relative)?)
            };
            checked_bundled_path(resources, &allowed_roots, &path)?;
            Ok((key.clone(), path))
        })
        .collect()
}

struct Store<'a> {
    root: &'a Path,
    resources: &'a Path,
    platform: String,
}

impl Store<'_> {
    fn list(&self, catalog: &Catalog) -> Result<Vec<Value>> {
        self.cleanup_abandoned_trash();
        let mut rows = catalog
            .assets
            .iter()
            .map(|asset| self.row(asset))
            .collect::<Result<Vec<_>>>()?;
        for asset in &catalog.previous_assets {
            // These versions remain usable by existing accounts. They are not
            // candidates for new downloads or imports. Keep management metadata
            // even for damaged installs so users can still remove those files.
            if let Ok(previous) = self.row(asset)
                && previous["removable"] == true
                && let Some(current) = rows.iter_mut().find(|row| row["id"] == asset.id)
            {
                if let Some(paths) = previous.get("paths") {
                    current["previousPaths"][asset.version.as_str()] = paths.clone();
                }
                current["previousInstalls"][asset.version.as_str()] = json!({
                    "directory": previous["directory"], "state": previous["state"],
                    "bytes": previous["source"]["bytes"]
                });
            }
        }
        if let Ok(model) = self.bf16_view(catalog, false)
            && let Some(row) = rows.iter_mut().find(|row| row["id"] == BF16_PARTS[1])
        {
            row["paths"]["model"] = json!(model);
        }
        Ok(rows)
    }

    fn cleanup_abandoned_trash(&self) {
        let trash = self.root.join(".trash");
        if checked_path(self.root, &trash).is_err() {
            return;
        }
        let Ok(entries) = fs::read_dir(&trash) else { return };
        for entry in entries.flatten() {
            let path = entry.path();
            let managed_staging = path
                .file_name()
                .and_then(|name| name.to_str())
                .is_some_and(|name| name.starts_with(".retired-"));
            let marker = path
                .file_name()
                .map(|name| trash.join(format!("{}.complete", name.to_string_lossy())));
            if managed_staging
                && marker.as_ref().is_some_and(|path| path.is_file())
                && fs::symlink_metadata(&path)
                    .map(|metadata| !is_redirected(&metadata))
                    .unwrap_or(false)
            {
                if fs::remove_dir_all(&path).is_ok() {
                    if let Some(marker) = marker {
                        let _ = fs::remove_file(marker);
                    }
                }
            }
        }
    }

    fn bf16_view(&self, catalog: &Catalog, assemble: bool) -> Result<PathBuf> {
        let expected = catalog
            .image_bf16_model
            .as_ref()
            .context("BF16 model is unavailable")?;
        let mut parts = Vec::with_capacity(BF16_PARTS.len());
        let mut folder = PathBuf::new();
        for identifier in BF16_PARTS {
            let asset = catalog
                .assets
                .iter()
                .find(|asset| asset.id == identifier)
                .context("BF16 model part is unavailable")?;
            let (platform, source) = self
                .variant(asset)
                .context("BF16 model part is unsupported")?;
            self.installed(asset, platform, source)?;
            folder = self.folder(asset, platform);
            parts.push(folder.join(portable_path(
                source.paths.get("part").context("Missing BF16 part path")?,
            )?));
        }
        let model = folder.join("haidass-bf16.himg");
        checked_path(self.root, &model)?;
        if !assemble {
            if model.is_file() && model.metadata()?.len() == expected.bytes {
                return Ok(model);
            }
            bail!("BF16 model has not been assembled");
        }
        let _lock = lock_directory(folder.parent().context("Missing BF16 asset folder")?)?;
        if model.is_file() {
            if archive::verify_file(&model, expected).is_ok() {
                return Ok(model);
            }
            fs::remove_file(&model)?;
        }
        // The published ZIPs contain consecutive sections of one HIMG file.
        // Verify the complete file before publishing it to the Provider.
        let mut output = Builder::new().prefix(".bf16-model-").tempfile_in(&folder)?;
        let input = File::open(&parts[0])?.chain(File::open(&parts[1])?);
        let actual = copy_hashed(input, &mut output, expected.bytes)?;
        if actual.bytes != expected.bytes || actual.sha256 != expected.sha256 {
            bail!("Assembled BF16 model checksum mismatch");
        }
        output.as_file().sync_all()?;
        output.persist(&model)?;
        Ok(model)
    }

    fn variant<'a>(&self, asset: &'a Asset) -> Option<(&'a str, &'a Source)> {
        asset
            .variants
            .get_key_value(&self.platform)
            .or_else(|| asset.variants.get_key_value("all"))
            .filter(|(_, source)| {
                source
                    .cpu_features
                    .iter()
                    .all(|feature| supports_cpu_feature(feature))
            })
            .map(|(key, value)| (key.as_str(), value))
    }

    fn folder(&self, asset: &Asset, platform: &str) -> PathBuf {
        self.root
            .join(&asset.kind)
            .join(&asset.id)
            .join(&asset.version)
            .join(platform)
    }

    fn partial_path(&self, asset: &Asset, platform: &str, source: &Source) -> PathBuf {
        self.folder(asset, platform)
            .parent()
            .unwrap()
            .join(format!(".download-{platform}-{}.part", source.sha256))
    }

    fn installed_record(
        &self,
        asset: &Asset,
        platform: &str,
        source: &Source,
    ) -> Result<Installed> {
        let metadata = self.folder(asset, platform).join("asset.json");
        checked_path(self.root, &metadata)?;
        let saved = read_installed_record(File::open(metadata)?)?;
        if saved.version != asset.version {
            return Err(native_error("version_mismatch", "Installed asset version does not match the catalog"));
        }
        if saved.schema != 1
            || saved.id != asset.id
            || saved.platform != platform
            || saved.sha256 != source.sha256
            || saved.bytes != source.bytes
        {
            bail!("Installed asset metadata does not match the catalog");
        }
        Ok(saved)
    }

    fn installed(&self, asset: &Asset, platform: &str, source: &Source) -> Result<Installed> {
        let saved = self.installed_record(asset, platform, source)?;
        self.installed_paths(&self.folder(asset, platform), source, &saved)?;
        Ok(saved)
    }

    fn installed_paths(
        &self,
        folder: &Path,
        source: &Source,
        saved: &Installed,
    ) -> Result<BTreeMap<String, PathBuf>> {
        if folder.join("asset.invalid").exists() {
            bail!("Installed asset needs repair");
        }
        let mut paths = path_map(folder, &source.paths)?;
        paths.retain(|key, path| !source.optional_paths.contains(key) || path.exists());
        for (key, path) in &paths {
            let info = path.metadata()?;
            if info.is_dir() && !source.executable.contains(key) {
                continue;
            }
            let relative = path
                .strip_prefix(folder)?
                .to_string_lossy()
                .replace('\\', "/");
            let expected = saved
                .files
                .get(&relative)
                .context("Required asset file is missing")?;
            if !info.is_file() || info.len() != expected.bytes {
                bail!("Required asset file is missing or incomplete");
            }
        }
        Ok(paths)
    }

    fn row(&self, asset: &Asset) -> Result<Value> {
        let mut row = json!({"id":asset.id, "capability":asset.capability, "kind":asset.kind,
            "version":asset.version, "names":asset.names, "state":"unsupported"});
        if let Some(paths) = &asset.bundled {
            let values = bundled_path_map(self.resources, paths)?;
            row["state"] = json!(if values.values().all(|path| path.exists()) {
                "bundled"
            } else {
                "missing"
            });
            row["paths"] = json!(values);
        } else if let Some((platform, source)) = self.variant(asset) {
            let folder = self.folder(asset, platform);
            let saved = self.installed_record(asset, platform, source).ok();
            let paths = saved
                .as_ref()
                .and_then(|record| self.installed_paths(&folder, source, record).ok());
            row["state"] = json!(if paths.is_some() {
                "installed"
            } else if folder.exists() {
                "incomplete"
            } else {
                "missing"
            });
            row["source"] = json!({"platform":platform, "filename":source.filename(), "url":source.url,
                "sha256":source.sha256, "bytes":source.bytes});
            if saved.is_some() {
                row["directory"] = json!(folder);
                row["removable"] = json!(true);
            }
            if let Some(paths) = paths {
                row["paths"] = json!(paths);
            } else {
                let partial = self.partial_path(asset, platform, source);
                if checked_path(self.root, &partial).is_ok()
                    && let Ok(bytes) = download::partial_bytes(&partial, source.bytes)
                    && bytes > 0
                {
                    row["partialBytes"] = json!(bytes);
                }
            }
        }
        Ok(row)
    }

    fn install(&self, asset: &Asset, request: &Request) -> Result<Value> {
        let (platform, source) = self
            .variant(asset)
            .context("This asset has no package for this platform")?;
        let target = self.folder(asset, platform);
        let parent = target.parent().unwrap();
        checked_path(self.root, &target)?;
        fs::create_dir_all(parent)?;
        let lock = lock_directory(parent)?;
        let downloading = request.operation == "download";
        let migrating = request.operation == "migrate";
        if (downloading || migrating) && self.installed(asset, platform, source).is_ok() {
            return self.row(asset);
        }
        if !downloading && request.path.starts_with(&target) {
            bail!("旧文件已经位于目标目录，请先选择其他资产目录");
        }
        let staging = Builder::new().prefix(".prepare-").tempdir_in(parent)?;
        let progress = |state: &str, bytes: u64, rate: u64, route: &str| {
            if request.progress {
                let mut output = io::stdout().lock();
                let _ = writeln!(
                    output,
                    "{}",
                    json!({"progress": {
                        "state": state, "bytes": bytes, "total": source.bytes, "rate": rate, "route": route
                    }})
                );
                let _ = output.flush();
            }
        };
        let archive = if downloading {
            self.partial_path(asset, platform, source)
        } else {
            staging.path().join("archive")
        };
        let payload = staging.path().join("payload");
        fs::create_dir(&payload)?;
        let mut download_route = None;
        let mut migrated_sources: Vec<PathBuf> = Vec::new();
        let mut migrated_base: Option<PathBuf> = None;
        let files = if migrating && request.anchor != "archive" {
            let (files, sources, base) =
                migrate_files(source, &request.path, &request.anchor, &payload)?;
            migrated_sources = sources;
            migrated_base = Some(base);
            files
        } else {
            let found = if downloading && asset.id == "umeko-cua" && source.url == cua_url(platform)
            {
                checked_path(self.root, &archive)?;
                let path = Path::new("local-capabilities").join(source.filename());
                let package = self.resources.join(&path);
                let file = if package.is_file() {
                    package
                } else {
                    self.resources.join("build").join(path)
                };
                copy_hashed(File::open(file)?, File::create(&archive)?, source.bytes)?
            } else if downloading {
                checked_path(self.root, &archive)?;
                let urls = std::iter::once(&source.url)
                    .chain(&source.mirrors)
                    .map(|s| Url::parse(s))
                    .collect::<Result<Vec<_>, _>>()?;
                if !urls.iter().all(|url| asset_url(asset, url)) {
                    bail!("Invalid catalog download URL");
                }
                if asset.capability == "data-qa" {
                    data_qa::space(parent, data_qa::reserve(source.bytes))?;
                }
                download_route = download::fetch(
                    &download_routes(request)?,
                    &urls,
                    &archive,
                    source.bytes,
                    progress,
                )?;
                progress("checking", source.bytes, 0, "");
                if fs::metadata(&archive)?.len() != source.bytes {
                    fs::remove_file(&archive)?;
                    bail!("SHA-256 校验失败，已清除损坏缓存，请重新下载");
                }
                copy_hashed(File::open(&archive)?, io::sink(), source.bytes)?
            } else {
                if !request.path.is_absolute() || !request.path.is_file() {
                    bail!("Select an absolute path to an asset file");
                }
                if migrating && fs::metadata(&request.path)?.len() != source.bytes {
                    bail!("旧版文件与当前版本不匹配，请下载新版本");
                }
                copy_hashed(
                    File::open(&request.path)?,
                    File::create(&archive)?,
                    source.bytes,
                )?
            };
            if found.sha256 != source.sha256 || found.bytes != source.bytes {
                if downloading {
                    fs::remove_file(&archive)?;
                    bail!("SHA-256 校验失败，已清除损坏缓存，请重新下载");
                }
                if migrating {
                    bail!("旧版文件与当前版本不匹配，请下载新版本");
                }
                bail!("SHA-256 or file size does not match {}", source.filename());
            }
            if self.installed(asset, platform, source).is_ok() {
                return self.row(asset);
            }
            progress("installing", source.bytes, 0, "");
            data_qa::checkpoint()?;
            if source.format == "zip" {
                data_qa::space(parent, data_qa::expanded(&archive)?)?;
            }
            // The verified raw file is already on this volume. Avoid another
            // multi-GB copy and a second full checksum during installation.
            let extracted = if source.format == "file" && asset.capability == "speech-irodori" {
                let name = source.filename();
                fs::rename(&archive, payload.join(portable_path(name)?))?;
                BTreeMap::from([(name.to_owned(), found)])
            } else {
                archive::extract(
                    &archive,
                    &payload,
                    &source.format,
                    &source.prefix,
                    source.filename(),
                    &source.member,
                )?
            };
            if migrating {
                migrated_sources.push(request.path.clone());
                migrated_base = request.path.parent().map(Path::to_path_buf);
            }
            extracted
        };
        for (name, path) in path_map(&payload, &source.paths)? {
            if !path.exists() {
                if source.optional_paths.contains(&name) {
                    continue;
                }
                bail!("Missing required asset path: {name}");
            }
            if source.executable.contains(&name) {
                executable(&path)?;
            }
        }
        if asset.id == updates::cua::ID && source.format == "tar.gz" {
            updates::cua::validate(asset, platform, source, &payload, &files)?;
        }
        let record = Installed {
            schema: 1,
            id: asset.id.clone(),
            version: asset.version.clone(),
            platform: platform.into(),
            url: source.url.clone(),
            sha256: source.sha256.clone(),
            bytes: source.bytes,
            revision: staging
                .path()
                .file_name()
                .unwrap()
                .to_string_lossy()
                .into_owned(),
            files,
        };
        let output = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(payload.join("asset.json"))?;
        let mut output = BufWriter::new(output);
        serde_json::to_writer_pretty(&mut output, &record)?;
        output.flush()?;
        output.get_ref().sync_all()?;
        drop(output);
        let backup = if target.exists() {
            let placeholder = Builder::new().prefix(".previous-").tempdir_in(parent)?;
            let previous = placeholder.keep();
            let backup = previous.join(platform);
            fs::rename(&target, &backup)?;
            Some(backup)
        } else {
            None
        };
        if let Err(error) = fs::rename(payload, &target) {
            if let Some(backup) = backup {
                fs::rename(backup, target)
                    .context("Could not restore the previous asset directory")?;
            }
            return Err(error.into());
        }
        if downloading {
            // Installation already succeeded even if the platform temporarily locks the download.
            let _ = fs::remove_file(&archive);
        }
        if migrating && !migrated_sources.is_empty() {
            cleanup_migrated_sources(&migrated_sources, migrated_base.as_deref(), &target);
        }
        drop(lock);
        let mut row = self.row(asset)?;
        if let Some(route) = download_route {
            row["downloadRoute"] = json!(route);
        }
        Ok(row)
    }

    fn tts_view(&self, catalog: &Catalog, voice_id: &str) -> Result<Value> {
        let find = |id: &str| {
            catalog
                .assets
                .iter()
                .find(|asset| asset.id == id)
                .context("Unknown managed speech asset")
        };
        let shared = find("tts-shared")?;
        let voice = find(voice_id)?;
        if !voice.id.starts_with("tts-") || voice.kind != "weights" || voice.id == shared.id {
            bail!("Expected a managed speech voice");
        }
        let (shared_platform, shared_source) = self
            .variant(shared)
            .context("Speech weights are unavailable")?;
        let (voice_platform, voice_source) = self
            .variant(voice)
            .context("Voice weights are unavailable")?;
        let views = self.root.join("weights").join(".tts-runtime");
        checked_path(self.root, &views)?;
        fs::create_dir_all(&views)?;
        let _lock = lock_directory(&views)?;
        let shared_files = self.installed(shared, shared_platform, shared_source)?;
        let voice_files = self.installed(voice, voice_platform, voice_source)?;
        let shared_folder = self.folder(shared, shared_platform);
        let voice_folder = self.folder(voice, voice_platform);
        let voice_relative = portable_path(
            voice_source
                .paths
                .get("voice")
                .context("Missing voice path")?,
        )?;
        let revisions = format!(
            "{}\n{}\n{}\n{}",
            shared_source.sha256, shared_files.revision, voice_source.sha256, voice_files.revision
        );
        let fingerprint = copy_hashed(revisions.as_bytes(), io::sink(), revisions.len() as u64)?;
        let folder = views.join(format!("{}-{}", voice.id, &fingerprint.sha256[..20]));
        checked_path(self.root, &folder)?;
        if !folder.is_dir() {
            let temporary = Builder::new().prefix(".tts-").tempdir_in(&views)?;
            let output = temporary.path().join("payload");
            fs::create_dir(&output)?;
            for relative in shared_files.files.keys() {
                let relative = portable_path(relative)?;
                link_weights(&shared_folder, &relative, &output)?;
            }
            link_weights(&voice_folder, &voice_relative, &output)?;
            fs::rename(output, &folder)?;
        }
        checked_path(self.root, &folder.join(&voice_relative))?;
        if !folder.join(voice_relative).is_file() {
            bail!("Composed voice file is missing");
        }
        Ok(json!({"models": folder}))
    }

    fn remove(&self, catalog: &Catalog, asset: &Asset) -> Result<Value> {
        self.remove_with_cleanup(catalog, asset, cleanup_retired)
    }

    fn remove_with_cleanup(&self, catalog: &Catalog, asset: &Asset,
                           cleanup: impl FnOnce(&Path) -> Result<()>) -> Result<Value> {
        if asset.bundled.is_some() || asset.capability == "html-slides" {
            bail!("This asset is not removable");
        }
        self.cleanup_abandoned_trash();
        let (platform, source) = self
            .variant(asset)
            .context("No managed package for this asset")?;
        let folder = self.folder(asset, platform);
        checked_path(self.root, &folder)?;
        let mut locks = vec![lock_directory(folder.parent().unwrap())?];
        self.installed_record(asset, platform, source)?;

        let mut associated = Vec::new();
        // The joined model is stored beside the second shard. It is part of
        // the same retirement transaction for either shard, so a locked shard
        // can never leave the joined model half-deleted.
        if asset.id == BF16_PARTS[0]
            && let Ok(model) = self.bf16_view(catalog, false)
        {
            if let Some(parent) = model.parent().and_then(Path::parent) {
                locks.push(lock_directory(parent)?);
            }
            if model.is_file() {
                associated.push(model);
            }
        }

        let views = self.root.join("weights").join(".tts-runtime");
        if asset.capability == "speech-output" && asset.kind == "weights" {
            checked_path(self.root, &views)?;
            if views.is_dir() {
                locks.push(lock_directory(&views)?);
            }
            // Each view keeps hard links (or copies) of a voice and the shared weights.
            if views.is_dir() {
                for entry in fs::read_dir(&views)? {
                    let entry = entry?;
                    let name = entry.file_name();
                    let Some((voice, hash)) = name.to_str().and_then(|name| name.rsplit_once('-'))
                    else {
                        continue;
                    };
                    if hash.len() == 20
                        && hash.bytes().all(|byte| byte.is_ascii_hexdigit())
                        && (voice == asset.id
                            || (asset.id == "tts-shared"
                                && catalog.assets.iter().any(|item| {
                                    item.id == voice
                                        && item.capability == "speech-output"
                                        && item.kind == "weights"
                                })))
                        && entry.file_type()?.is_dir()
                        && !is_redirected(&fs::symlink_metadata(entry.path())?)
                    {
                        associated.push(entry.path());
                    }
                }
            }
        }
        let cleanup_pending = retire_asset_directory(self.root, &folder, &associated, cleanup)?;
        let mut row = self.row(asset)?;
        row["cleanupPending"] = json!(cleanup_pending);
        Ok(row)
    }

    fn verify(&self, asset: &Asset) -> Result<Value> {
        let (platform, source) = self
            .variant(asset)
            .context("No verifiable package for this platform")?;
        let saved = self.installed(asset, platform, source)?;
        let folder = self.folder(asset, platform);
        for (relative, info) in &saved.files {
            let path = folder.join(portable_path(relative)?);
            checked_path(&folder, &path)?;
            if let Err(error) = archive::verify_file(&path, info) {
                let marker = folder.join("asset.invalid");
                checked_path(&folder, &marker)?;
                File::create(marker)?;
                return Err(error);
            }
        }
        if asset.id == updates::cua::ID && source.format == "tar.gz" {
            updates::cua::validate(asset, platform, source, &folder, &saved.files)?;
        }
        self.row(asset)
    }
}

fn cleanup_migrated_sources(sources: &[PathBuf], base: Option<&Path>, target: &Path) {
    for path in sources {
        if path.starts_with(target) {
            continue;
        }
        if let Ok(meta) = fs::symlink_metadata(path)
            && !is_redirected(&meta)
            && meta.is_file()
        {
            let _ = fs::remove_file(path);
        }
        let Some(stop) = base else { continue };
        let mut current = path.parent();
        while let Some(dir) = current {
            if !dir.starts_with(stop) {
                break;
            }
            if fs::remove_dir(dir).is_err() {
                break;
            }
            if dir == stop {
                break;
            }
            current = dir.parent();
        }
    }
}

fn migrate_files(
    source: &Source,
    input: &Path,
    anchor: &str,
    payload: &Path,
) -> Result<(BTreeMap<String, FileInfo>, Vec<PathBuf>, PathBuf)> {
    if !input.is_absolute()
        || input.to_string_lossy().starts_with(r"\\")
        || source.legacy_files.is_empty()
    {
        bail!("旧版文件与当前版本不匹配，请下载新版本");
    }
    let anchor_path = source.paths.get(anchor).context("未知的旧版资产路径")?;
    let (base, anchor_parent) = if anchor_path == "." && input.is_dir() {
        (input, PathBuf::new())
    } else if anchor_path != "." && input.is_file() {
        (
            input.parent().context("旧版资产目录无效")?,
            portable_path(anchor_path)?.parent().unwrap().to_path_buf(),
        )
    } else {
        bail!("找不到旧版文件，请刷新后重试");
    };
    let mut files = BTreeMap::new();
    let mut migrated = Vec::new();
    for (name, expected) in &source.legacy_files {
        let relative = portable_path(name)?;
        let candidate = if name == anchor_path {
            input.to_path_buf()
        } else {
            base.join(relative.strip_prefix(&anchor_parent)?)
        };
        checked_path(base, &candidate)?;
        if !candidate.exists()
            && source
                .optional_paths
                .iter()
                .any(|key| source.paths.get(key) == Some(name))
        {
            continue;
        }
        let data = fs::symlink_metadata(&candidate).context("旧版资产缺少必需文件")?;
        if is_redirected(&data) || !data.is_file() || data.len() != expected.bytes {
            bail!("旧版文件与当前版本不匹配，请下载新版本");
        }
        let destination = payload.join(relative);
        fs::create_dir_all(destination.parent().unwrap())?;
        let actual = copy_hashed(
            File::open(&candidate)?,
            File::create(destination)?,
            expected.bytes,
        )?;
        if actual.sha256 != expected.sha256 || actual.bytes != expected.bytes {
            bail!("旧版文件与当前版本不匹配，请下载新版本");
        }
        migrated.push(candidate);
        files.insert(name.clone(), actual);
    }
    Ok((files, migrated, base.to_path_buf()))
}

fn link_weights(source: &Path, relative: &Path, destination: &Path) -> Result<()> {
    let input = source.join(relative);
    checked_path(source, &input)?;
    let output = destination.join(relative);
    fs::create_dir_all(output.parent().unwrap())?;
    if fs::hard_link(&input, &output).is_err() {
        let mut target = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(&output)?;
        io::copy(&mut File::open(input)?, &mut target)?;
    }
    Ok(())
}

fn lock_directory(path: &Path) -> Result<File> {
    let lock_path = path.join(".install.lock");
    checked_path(path, &lock_path)?;
    let lock = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .open(lock_path)?;
    lock.lock().context(
        "Another Umeko instance is already preparing this asset; retry after it finishes",
    )?;
    Ok(lock)
}

fn executable(path: &Path) -> Result<()> {
    if !path.is_file() {
        bail!("Expected a regular executable file");
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(path, fs::Permissions::from_mode(0o755))?;
    }
    Ok(())
}

fn asset_url(asset: &Asset, url: &Url) -> bool {
    if release_url(url) {
        return true;
    }
    let path: Vec<_> = url.path().split('/').collect();
    asset.capability == "speech-irodori"
        && asset.kind == "weights"
        && url.as_str().starts_with("https://huggingface.co/")
        && url.query().is_none()
        && url.fragment().is_none()
        && path.len() >= 6
        && path[3] == "resolve"
        && path[4].len() == 40
        && path[4].bytes().all(|b| b.is_ascii_hexdigit())
}

fn weight_redirect(url: &Url) -> bool {
    url.scheme() == "https"
        && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none()
        && url.host_str().is_some_and(|host| {
            matches!(host, "huggingface.co" | "cas-bridge.xethub.hf.co")
                || host.ends_with(".cdn.hf.co")
        })
}

fn release_url(url: &Url) -> bool {
    url.scheme() == "https"
        && url.username().is_empty()
        && url.password().is_none()
        && url.port().is_none()
        && matches!(
            url.host_str(),
            Some(
                "github.com"
                    | "release-assets.githubusercontent.com"
                    | "objects.githubusercontent.com"
            )
        )
}

fn download_client(proxy: Option<&str>, certificates: &[Certificate]) -> reqwest::Result<Client> {
    let mut client = Client::builder()
        .user_agent("Umeko-Local-Capabilities/0.1")
        .connect_timeout(Duration::from_secs(20))
        .read_timeout(Duration::from_secs(45))
        .redirect(Policy::custom(|attempt| {
            let weights =
                attempt.previous().first().and_then(Url::host_str) == Some("huggingface.co");
            let trusted = if weights {
                weight_redirect(attempt.url())
            } else {
                release_url(attempt.url())
            };
            if trusted && attempt.previous().len() < 8 {
                attempt.follow()
            } else {
                attempt.error("Asset download left the trusted release hosts")
            }
        }));
    if let Some(proxy) = proxy {
        client = client.no_proxy();
        if !proxy.is_empty() {
            client = client.proxy(reqwest::Proxy::https(proxy)?);
        }
    }
    for certificate in certificates {
        client = client.add_root_certificate(certificate.clone());
    }
    client.build()
}

fn download_routes(request: &Request) -> Result<Vec<download::Route>> {
    let ca_file = request
        .ca_file
        .clone()
        .or_else(|| env::var_os("UMEKO_DOWNLOAD_CA_FILE").map(PathBuf::from))
        .or_else(|| {
            env::var_os("NODE_EXTRA_CA_CERTS")
                .filter(|path| !path.is_empty())
                .map(PathBuf::from)
        });
    let certificates = match ca_file {
        Some(path) => {
            Certificate::from_pem_bundle(&fs::read(path).context("无法读取下载 CA 证书")?)
                .context("下载 CA 证书格式无效")?
        }
        None => Vec::new(),
    };
    let route = |id, label, proxy| download::Route {
        id,
        label,
        client: download_client(proxy, &certificates),
    };
    let direct = || route("direct", "直连", Some(""));
    if let Some(proxy) = request.proxy.as_deref() {
        return Ok(if proxy.is_empty() {
            vec![direct()]
        } else {
            vec![route(
                "configured-proxy",
                "指定代理",
                Some(&proxy.replacen("socks5://", "socks5h://", 1)),
            )]
        });
    }
    if let Some(proxy) = request.system_proxy.as_deref() {
        if proxy.is_empty() {
            return Ok(vec![direct()]);
        }
        // Like the updater, a SOCKS system proxy resolves destination names remotely.
        let remote_dns = proxy
            .strip_prefix("socks5://")
            .map(|address| format!("socks5h://{address}"));
        let system = route(
            "system-proxy",
            "系统代理",
            Some(remote_dns.as_deref().unwrap_or(proxy)),
        );
        return Ok(if request.prefer_direct {
            vec![direct(), system]
        } else {
            vec![system, direct()]
        });
    }
    Ok(vec![route("environment", "环境网络", None)])
}

impl Catalog {
    fn resolve(&self, request: &Request) -> Result<&Asset> {
        let current = self
            .assets
            .iter()
            .find(|a| a.id == request.id)
            .context("Unknown local asset ID")?;
        if request.installed_version.is_empty() || current.version == request.installed_version {
            return Ok(current);
        }
        // A stale action must never fall back to removing the latest version.
        if !matches!(request.operation.as_str(), "verify" | "remove") {
            bail!("Previous versions can only be verified or removed");
        }
        self.previous_assets
            .iter()
            .find(|a| a.id == current.id && a.version == request.installed_version)
            .ok_or_else(|| native_error("version_mismatch", "Installed asset version does not match the catalog"))
    }
}

fn run(request: Request) -> Result<Value> {
    absolute_root(&request.root)?;
    let mut catalog: Catalog = serde_json::from_str(CATALOG)?;
    if catalog.schema != 1 {
        bail!("Unsupported local capability catalog");
    }
    let store = Store {
        root: &request.root,
        resources: &request.resources,
        platform: platform(),
    };
    // Only builds with a pinned offline package advertise this optional engine.
    if let Some(entry) = option_env!("UMEKO_CUA_CATALOG_ENTRY") {
        let asset: Asset = serde_json::from_str(entry)?;
        if asset.id != "umeko-cua" || !asset.variants.contains_key(&store.platform) {
            bail!("Incompatible bundled CUA platform");
        }
        catalog.assets.push(asset);
    }
    updates::apply(&store, &mut catalog, &request.updates);
    match request.operation.as_str() {
        "check-updates" => updates::check(&request, &store, &catalog),
        "check-quotemem" | "check-cua" => updates::check_release(&request, &store, &catalog),
        "cleanup-quotemem" => updates::cleanup::run(&request, &store, &catalog),
        "initialize" | "list" => {
            if request.operation == "initialize" {
                for kind in ["engines", "weights"] {
                    let path = request.root.join(kind);
                    checked_path(&request.root, &path)?;
                    fs::create_dir_all(path)?;
                }
            }
            let rows = store.list(&catalog)?;
            Ok(json!({"root":request.root,"platform":store.platform,"assets":rows}))
        }
        "data-qa-paths" => {
            // Resolve the release layout even when installation has not started.
            let mut paths = BTreeMap::new();
            for asset in catalog.assets.iter().filter(|a| a.capability == "data-qa") {
                let (platform, source) = store.variant(asset).context("unsupported_platform")?;
                paths.extend(path_map(&store.folder(asset, platform), &source.paths)?);
            }
            Ok(json!(paths))
        }
        "data-qa-space" => {
            let mut missing = 0_u64;
            for item in catalog.assets.iter().filter(|a| a.capability == "data-qa") {
                let (platform, source) = store
                    .variant(item)
                    .context("本地数据库引擎当前仅支持 Windows x64。")?;
                if store.installed(item, platform, source).is_err() {
                    missing = missing
                        .checked_add(source.bytes)
                        .context("archive size overflow")?;
                }
            }
            checked_path(&request.root, &request.root)?;
            fs::create_dir_all(&request.root)?;
            data_qa::space(&request.root, data_qa::reserve(missing))?;
            Ok(json!({"required":data_qa::reserve(missing)}))
        }
        "table-check" => data_qa::preflight(&request),
        "document-check" => data_qa::document_check(&request),
        "rule-check" => data_qa::rule_check(&request),
        "import-batch" => data_qa::batch(&store, &catalog, &request),
        "tts-view" => store.tts_view(&catalog, &request.id),
        "image-bf16-view" => Ok(json!({"model": store.bf16_view(&catalog, true)?})),
        "download" | "import" | "migrate" | "verify" | "get" | "remove" => {
            let asset = catalog.resolve(&request)?;
            match request.operation.as_str() {
                "get" => store.row(asset),
                "verify" => store.verify(asset),
                "remove" => store.remove(&catalog, asset),
                _ => store.install(asset, &request),
            }
        }
        _ => Err(anyhow!("Unknown asset operation")),
    }
}

fn main() {
    if env::args().nth(1).as_deref() == Some("--version") {
        println!("umeko-local-capabilities {}", env!("CARGO_PKG_VERSION"));
        return;
    }
    let result = if env::args().nth(1).as_deref() == Some("--control") {
        use std::io::BufRead;
        let mut line = String::new();
        let _ = io::stdin().lock().take(65536).read_line(&mut line);
        std::thread::spawn(|| {
            let mut frame = String::new();
            if io::stdin().read_line(&mut frame).is_ok()
                && (frame.trim() == "cancel" || frame.is_empty())
            {
                data_qa::CANCELLED.store(true, std::sync::atomic::Ordering::Release);
            }
        });
        serde_json::from_str(&line)
    } else {
        serde_json::from_reader(io::stdin().lock().take(64 * 1024))
    }
    .context("Invalid local asset request")
    .and_then(run);
    match result {
        Ok(value) => println!("{}", json!({"ok":true,"result":value})),
        Err(error) => {
            let (code, message) = structured_error(&error);
            println!("{}", json!({"ok":false,"code":code,"error":message}));
            std::process::exit(1);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;

    #[test]
    fn large_manifests_use_bounded_bulk_reads() -> Result<()> {
        struct Counted<'a> {
            data: &'a [u8],
            calls: usize,
        }

        impl Read for Counted<'_> {
            fn read(&mut self, buf: &mut [u8]) -> io::Result<usize> {
                self.calls += 1;
                self.data.read(buf)
            }
        }

        let mut data = serde_json::to_vec(&json!({
            "schema": 1, "id": "service", "version": "1", "platform": "all",
            "url": "", "sha256": "", "bytes": 1, "files": {}
        }))?;
        data.resize(2 * 1024 * 1024, b' ');
        let mut input = Counted {
            data: &data,
            calls: 0,
        };
        assert_eq!(read_installed_record(&mut input)?.id, "service");
        assert!(input.calls < 1024, "read calls: {}", input.calls);

        data.resize(MAX_METADATA as usize + 2, b' ');
        let mut excess = data.as_slice();
        assert!(read_installed_record(&mut excess).is_err());
        assert_eq!(excess.len(), 1);
        Ok(())
    }

    #[test]
    fn irodori_downloads_only_allow_pinned_weights_and_trusted_redirects() -> Result<()> {
        let catalog: Catalog = serde_json::from_str(CATALOG)?;
        let asset = |id| catalog.assets.iter().find(|a| a.id == id).unwrap();
        let weights = asset("irodori-zh");
        let url = &weights.variants["all"].url;
        let pinned = Url::parse(url)?;
        assert!(asset_url(weights, &pinned));
        assert!(!asset_url(asset("irodori-engine"), &pinned));
        let revision = pinned.path().split('/').nth(4).unwrap();
        assert!(!asset_url(
            weights,
            &Url::parse(&url.replace(revision, "main"))?
        ));
        assert!(!asset_url(
            weights,
            &Url::parse(&url.replace("https:", "http:"))?
        ));
        assert!(weight_redirect(&Url::parse(
            "https://cas-bridge.xethub.hf.co/file"
        )?));
        for bad in [
            "https://cdn.hf.co.example.com/",
            "https://user@huggingface.co/",
            "http://x.cdn.hf.co/",
        ] {
            assert!(!weight_redirect(&Url::parse(bad)?));
        }
        Ok(())
    }

    #[test]
    fn irodori_tokenizer_uses_the_model_start_token() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let source = dir.path().join("input.json");
        fs::write(&source, b"{}")?;
        let files = archive::extract(&source, dir.path(), "irodori-tokenizer", "", "", "")?;
        assert_eq!(files.len(), 2);
        assert_eq!(fs::read(dir.path().join("tokenizer.json"))?, b"{}");
        let config: Value =
            serde_json::from_slice(&fs::read(dir.path().join("tokenizer_config.json"))?)?;
        assert_eq!(config["bos_token"], "<s>");
        assert_eq!(config["pad_token"], "<pad>");
        Ok(())
    }

    #[test]
    fn catalog_pins_versioned_release_assets() -> Result<()> {
        let catalog: Catalog = serde_json::from_str(CATALOG)?;
        let ids: BTreeSet<_> = catalog
            .assets
            .iter()
            .map(|asset| asset.id.as_str())
            .collect();
        assert_eq!(ids.len(), catalog.assets.len(), "duplicate active asset ID");
        let mut versions = BTreeSet::new();
        for asset in catalog.assets.iter().chain(&catalog.previous_assets) {
            assert!(
                ids.contains(asset.id.as_str()),
                "no active asset for {}",
                asset.id
            );
            assert!(
                versions.insert((&asset.id, &asset.version)),
                "duplicate version of {}",
                asset.id
            );
            assert!(matches!(asset.kind.as_str(), "engines" | "weights"));
            assert_eq!(asset.version.split('.').count(), 3);
            for source in asset.variants.values() {
                for url in std::iter::once(&source.url).chain(&source.mirrors) {
                    assert!(asset_url(asset, &Url::parse(url)?));
                }
                assert_eq!(source.sha256.len(), 64, "{}", source.url);
                assert!(
                    source
                        .sha256
                        .bytes()
                        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte))
                );
                assert!(source.bytes > 0);
                for path in source.paths.values().filter(|path| path.as_str() != ".") {
                    portable_path(path)?;
                    if !source.legacy_files.is_empty() {
                        let info = source
                            .legacy_files
                            .get(path)
                            .context("Missing migration checksum")?;
                        assert!(info.bytes > 0);
                        assert_eq!(info.sha256.len(), 64);
                        assert!(info.sha256.bytes().all(|byte| byte.is_ascii_hexdigit()));
                    }
                }
            }
        }
        Ok(())
    }

    #[test]
    fn list_includes_validated_paths_to_previous_versions() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let root = temp.path();
        let input = root.join("old-model.bin");
        fs::write(&input, b"old model")?;
        let info = copy_hashed(File::open(&input)?, io::sink(), 100)?;
        let old = json!({
            "id": "image-test", "capability": "image-q8", "kind": "weights",
            "version": "0.1.0", "names": ["模型", "Model"],
            "variants": {"all": {
                "url": "https://github.com/Haidass/Haidass_rs/releases/download/v1/old-model.bin",
                "sha256": info.sha256, "bytes": info.bytes, "format": "file",
                "paths": {"model": "old-model.bin"}
            }}
        });
        let mut current = old.clone();
        current["version"] = json!("0.2.0");
        let catalog: Catalog = serde_json::from_value(json!({
            "schema": 1, "assets": [current], "previousAssets": [old]
        }))?;
        let request = serde_json::from_value(json!({
            "operation": "import", "root": root, "resources": root,
            "id": "image-test", "path": input
        }))?;
        let store = Store {
            root,
            resources: root,
            platform: platform(),
        };
        let installed = store.install(&catalog.previous_assets[0], &request)?;
        let asset = &catalog.previous_assets[0];
        let mut relocated: Source =
            serde_json::from_value(serde_json::to_value(&asset.variants["all"])?)?;
        relocated.url.push_str("?mirror");
        assert_eq!(
            store.installed_record(asset, "all", &relocated)?.url,
            asset.variants["all"].url
        );
        relocated.bytes += 1;
        assert!(store.installed_record(asset, "all", &relocated).is_err());
        let rows = store.list(&catalog)?;
        assert_eq!(rows.len(), 1);
        assert_eq!(rows[0]["version"], "0.2.0");
        assert_eq!(rows[0]["state"], "missing");
        assert_eq!(rows[0]["previousPaths"]["0.1.0"], installed["paths"]);
        fs::write(installed["paths"]["model"].as_str().unwrap(), b"short")?;
        assert!(store.list(&catalog)?[0].get("previousPaths").is_none());
        assert_eq!(
            rows[0]["previousInstalls"]["0.1.0"]["directory"],
            installed["directory"]
        );
        assert_eq!(
            store.list(&catalog)?[0]["previousInstalls"]["0.1.0"]["directory"],
            installed["directory"]
        );
        let new = store.install(&catalog.assets[0], &request)?;
        let mut manage = request;
        manage.installed_version = "0.1.0".into();
        assert!(catalog.resolve(&manage).is_err());
        manage.operation = "verify".into();
        assert!(store.verify(catalog.resolve(&manage)?).is_err());
        fs::write(installed["paths"]["model"].as_str().unwrap(), b"old model")?;
        assert_eq!(
            store.verify(catalog.resolve(&manage)?)?["state"],
            "installed"
        );
        manage.operation = "remove".into();
        manage.installed_version = "9.9.9".into();
        assert!(catalog.resolve(&manage).is_err());
        manage.installed_version = "0.1.0".into();
        store.remove(&catalog, catalog.resolve(&manage)?)?;
        assert!(!Path::new(installed["directory"].as_str().unwrap()).exists());
        assert!(Path::new(new["directory"].as_str().unwrap()).exists());
        Ok(())
    }

    #[test]
    fn bf16_view_checks_joined_model_and_clears_it_when_a_part_is_removed() -> Result<()> {
        let root = tempfile::tempdir()?;
        let resources = tempfile::tempdir()?;
        let store = Store {
            root: root.path(),
            resources: resources.path(),
            platform: platform(),
        };
        let mut assets = Vec::new();
        for (part, contents) in BF16_PARTS
            .into_iter()
            .zip([b"HIMG".as_slice(), b"0001".as_slice()])
        {
            let path = resources.path().join(part);
            fs::write(&path, contents)?;
            let digest = copy_hashed(contents, io::sink(), contents.len() as u64)?;
            let asset = serde_json::from_value(json!({
                "id": part, "capability": "image-bf16", "kind": "weights", "version": "0.2.0",
                "names": [part, part], "variants": {"all": {
                    "url": format!("https://github.com/fixture/{part}"), "sha256": digest.sha256,
                    "bytes": digest.bytes, "format": "file", "paths": {"part": part}
                }}
            }))?;
            let request = serde_json::from_value(json!({"operation":"import", "root":root.path(),
                "resources":resources.path(), "id":part, "path":path}))?;
            store.install(&asset, &request)?;
            assets.push(asset);
        }
        let expected = copy_hashed(b"HIMG0001".as_slice(), io::sink(), 8)?;
        let mut catalog = Catalog {
            schema: 1,
            assets,
            previous_assets: vec![],
            image_bf16_model: Some(expected),
        };
        assert!(store.bf16_view(&catalog, false).is_err());
        let model = store.bf16_view(&catalog, true)?;
        assert_eq!(fs::read(&model)?, b"HIMG0001");
        assert_eq!(store.list(&catalog)?[1]["paths"]["model"], json!(model));
        fs::write(&model, b"bad data")?;
        catalog.image_bf16_model.as_mut().unwrap().sha256 = "0".repeat(64);
        assert!(store.bf16_view(&catalog, true).is_err());
        assert!(!model.exists());
        catalog.image_bf16_model = Some(copy_hashed(b"HIMG0001".as_slice(), io::sink(), 8)?);
        store.bf16_view(&catalog, true)?;
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            let shard = store.folder(&catalog.assets[0], "all").join(BF16_PARTS[0]);
            let _handle = OpenOptions::new().read(true).share_mode(0).open(&shard)?;
            let error = store.remove(&catalog, &catalog.assets[0]).unwrap_err();
            assert_eq!(structured_error(&error).0, "in_use");
            assert!(shard.exists());
            assert_eq!(fs::read(&model)?, b"HIMG0001");
        }
        store.remove(&catalog, &catalog.assets[0])?;
        assert!(!model.exists());
        assert!(store.bf16_view(&catalog, true).is_err());
        Ok(())
    }

    #[test]
    fn import_migrate_verify_and_remove_only_managed_files() -> Result<()> {
        let tmp = tempfile::tempdir()?;
        let root = tmp.path();
        let input = root.join("input.onnx");
        let mut request = Request {
            operation: "import".into(),
            root: root.into(),
            resources: root.into(),
            id: "tts-test-voice".into(),
            path: input.clone(),
            proxy: None,
            system_proxy: None,
            prefer_direct: false,
            ca_file: None,
            progress: false,
            anchor: String::new(),
            paths: vec![],
            updates: BTreeMap::new(),
            installed_version: String::new(),
            kind: String::new(),
        };
        let digest = copy_hashed(&b"valid model"[..], io::sink(), 11)?;
        let source = Source {
            mirrors: vec![],
            url: "https://github.com/example/example/releases/download/v1/test.onnx".into(),
            sha256: digest.sha256.clone(),
            bytes: digest.bytes,
            format: "file".into(),
            prefix: String::new(),
            paths: BTreeMap::from([("model".into(), "test.onnx".into())]),
            member: String::new(),
            executable: Vec::new(),
            cpu_features: Vec::new(),
            legacy_files: BTreeMap::from([("test.onnx".into(), digest)]),
            optional_paths: Vec::new(),
        };
        let asset = Asset {
            id: request.id.clone(),
            capability: "speech-output".into(),
            kind: "weights".into(),
            version: "1.0.0".into(),
            names: ["模型".into(), "Model".into()],
            variants: BTreeMap::from([("all".into(), source)]),
            bundled: None,
        };
        let store = Store {
            root,
            resources: root,
            platform: platform(),
        };
        let catalog = Catalog {
            schema: 1,
            assets: vec![],
            previous_assets: vec![],
            image_bf16_model: None,
        };
        fs::write(&input, b"wrong model")?;
        assert!(store.install(&asset, &request).is_err());
        assert_eq!(store.row(&asset)?["state"], "missing");
        fs::write(&input, b"valid model")?;
        let installed = store.install(&asset, &request)?;
        assert_eq!(installed["state"], "installed");
        let cached_voice = root.join("weights/.tts-runtime/tts-test-voice-0123456789abcdef0123");
        let other_voice = root.join("weights/.tts-runtime/tts-other-voice-0123456789abcdef0123");
        fs::create_dir_all(&cached_voice)?;
        fs::create_dir(&other_voice)?;
        fs::hard_link(
            installed["paths"]["model"].as_str().unwrap(),
            cached_voice.join("test.onnx"),
        )?;
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            let cache = cached_voice.join("active.bin");
            fs::write(&cache, b"cache")?;
            let _handle = OpenOptions::new().read(true).share_mode(0).open(&cache)?;
            let error = store.remove(&catalog, &asset).unwrap_err();
            assert_eq!(structured_error(&error).0, "in_use");
            assert_eq!(fs::read(cached_voice.join("test.onnx"))?, b"valid model");
            assert_eq!(fs::read(installed["paths"]["model"].as_str().unwrap())?, b"valid model");
        }
        assert_eq!(store.verify(&asset)?["state"], "installed");
        request.operation = "download".into();
        assert_eq!(store.install(&asset, &request)?["state"], "installed");
        fs::write(
            installed["paths"]["model"].as_str().unwrap(),
            b"wrong model",
        )?;
        assert!(store.verify(&asset).is_err());
        let incomplete = store.row(&asset)?;
        assert_eq!(incomplete["state"], "incomplete");
        assert_eq!(incomplete["removable"], true);
        let removed = store.remove(&catalog, &asset)?;
        assert_eq!(removed["state"], "missing");
        assert_eq!(removed["cleanupPending"], false);
        assert!(input.is_file());
        assert!(!cached_voice.exists());
        assert!(other_voice.is_dir());
        let old = root.join("旧版权重.onnx");
        fs::write(&old, b"wrong model")?;
        request.operation = "migrate".into();
        request.path = old.clone();
        request.anchor = "model".into();
        assert!(store.install(&asset, &request).is_err());
        assert_eq!(store.row(&asset)?["state"], "missing");
        fs::write(&old, b"valid model")?;
        assert_eq!(store.install(&asset, &request)?["state"], "installed");
        assert_eq!(store.verify(&asset)?["state"], "installed");
        assert!(!old.exists());
        let folder = store.folder(&asset, "all");
        let mut stale = asset.clone();
        stale.version = "2.0.0".into();
        let metadata = folder.join("asset.json");
        let original = fs::read(&metadata)?;
        let mut saved: Value = serde_json::from_slice(&original)?;
        saved["version"] = json!(stale.version);
        fs::write(&metadata, serde_json::to_vec(&saved)?)?;
        let error = store.remove(&catalog, &asset).unwrap_err();
        assert_eq!(structured_error(&error).0, "version_mismatch");
        assert_eq!(fs::read(folder.join("test.onnx"))?, b"valid model");
        fs::write(metadata, original)?;
        #[cfg(windows)]
        {
            use std::os::windows::fs::OpenOptionsExt;
            let row = store.remove_with_cleanup(&catalog, &asset, |stage| {
                let _lock = OpenOptions::new().read(true).share_mode(0)
                    .open(stage.join("0/test.onnx")).unwrap();
                cleanup_retired(stage)
            })?;
            assert_eq!(row["state"], "missing");
            assert_eq!(row["cleanupPending"], true);
            assert!(!folder.exists());
            store.list(&catalog)?;
            assert_eq!(fs::read_dir(root.join(".trash"))?.count(), 0);
        }
        #[cfg(not(windows))]
        assert_eq!(store.remove(&catalog, &asset)?["state"], "missing");
        let unrelated = store.folder(&asset, "all");
        fs::create_dir(&unrelated)?;
        fs::write(unrelated.join("notes.txt"), "Keep this file")?;
        assert!(store.remove(&catalog, &asset).is_err());
        assert!(unrelated.join("notes.txt").is_file());
        Ok(())
    }

    #[test]
    fn portable_archive_paths_reject_escapes_and_windows_aliases() {
        for path in [
            "../escape",
            "dir/../../escape",
            "dir\\\\a",
            "/absolute",
            "Z:archive",
            "dir/NUL.txt",
            "name.",
            "dot/./file",
        ] {
            assert!(portable_path(path).is_err(), "{path}");
        }
        assert!(portable_path("relative/file.onnx").is_ok());
    }

    #[test]
    fn native_errors_keep_the_structured_code_and_message() {
        let error = native_error("in_use", "文件正在被当前任务使用，结束后可删除。");
        let (code, message) = structured_error(&error);
        assert_eq!(code, "in_use");
        assert_eq!(message, "文件正在被当前任务使用，结束后可删除。");
    }

    #[test]
    fn atomic_retirement_moves_primary_and_associated_items() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let primary = temp.path().join("weights/model/1.0.0/all");
        let associated = temp.path().join("weights/.tts-runtime/voice-cache");
        fs::create_dir_all(&primary)?;
        fs::create_dir_all(&associated)?;
        fs::write(primary.join("model.bin"), b"model")?;
        fs::write(associated.join("voice.bin"), b"voice")?;
        assert!(!retire_asset_directory(temp.path(), &primary, std::slice::from_ref(&associated), cleanup_retired)?);
        assert!(!primary.exists());
        assert!(!associated.exists());
        Ok(())
    }

    #[test]
    fn restore_retired_restores_all_items_in_reverse_order() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let original = temp.path().join("original");
        let staging = temp.path().join("staging");
        fs::create_dir_all(&original)?;
        fs::create_dir_all(&staging)?;
        let first = original.join("first");
        let retired = staging.join("first");
        fs::write(&first, b"first")?;
        fs::rename(&first, &retired)?;
        restore_retired(&[(first.clone(), retired)])?;
        assert_eq!(fs::read(first)?, b"first");
        Ok(())
    }

    #[test]
    fn cleanup_retired_reports_a_non_directory_failure() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let file = temp.path().join("staging-file");
        fs::write(&file, b"staging")?;
        assert!(cleanup_retired(&file).is_err());
        assert!(file.is_file());
        Ok(())
    }

    #[test]
    fn retirement_rejects_an_item_outside_the_managed_root() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let outside_temp = tempfile::tempdir()?;
        let primary = temp.path().join("managed/model");
        let outside = outside_temp.path().join("outside/cache");
        fs::create_dir_all(&primary)?;
        fs::create_dir_all(&outside)?;
        let error = retire_asset_directory(temp.path(), &primary, &[outside], cleanup_retired).unwrap_err();
        let (code, _) = structured_error(&error);
        assert_eq!(code, "unmanaged_path");
        assert!(primary.is_dir());
        Ok(())
    }

    #[test]
    fn cleanup_abandoned_trash_only_removes_completed_staging() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let trash = temp.path().join(".trash");
        let pending = trash.join(".retired-pending");
        fs::create_dir_all(&pending)?;
        fs::write(pending.join("live.bin"), b"live")?;
        let complete = trash.join(".retired-complete");
        fs::create_dir_all(&complete)?;
        fs::write(trash.join(".retired-complete.complete"), b"ok")?;
        let store = Store { root: temp.path(), resources: temp.path(), platform: platform() };
        store.cleanup_abandoned_trash();
        assert!(pending.exists());
        assert!(!complete.exists());
        Ok(())
    }

    #[cfg(unix)]
    #[test]
    fn retirement_rejects_symbolic_link_items() -> Result<()> {
        use std::os::unix::fs::symlink;
        let temp = tempfile::tempdir()?;
        let primary = temp.path().join("managed/model");
        let target = temp.path().join("outside");
        let link = temp.path().join("managed/link");
        fs::create_dir_all(&primary)?;
        fs::create_dir_all(&target)?;
        symlink(&target, &link)?;
        let error = retire_asset_directory(temp.path(), &primary, &[link], cleanup_retired).unwrap_err();
        let (code, _) = structured_error(&error);
        assert_eq!(code, "unmanaged_path");
        assert!(target.is_dir());
        Ok(())
    }

    #[cfg(windows)]
    #[test]
    fn locked_child_rolls_back_the_entire_primary_directory() -> Result<()> {
        use std::os::windows::fs::OpenOptionsExt;
        let temp = tempfile::tempdir()?;
        let primary = temp.path().join("managed/model");
        fs::create_dir_all(&primary)?;
        let child = primary.join("locked.bin");
        fs::write(primary.join("first.bin"), b"first")?;
        fs::write(&child, b"locked")?;
        let _handle = OpenOptions::new().read(true).share_mode(0).open(&child)?;
        let error = retire_asset_directory(temp.path(), &primary, &[], cleanup_retired).unwrap_err();
        assert_eq!(fs::read(primary.join("first.bin"))?, b"first");
        let (code, message) = structured_error(&error);
        assert_eq!(code, "in_use");
        assert_eq!(message, "文件正在被当前任务使用，结束后可删除。");
        assert!(primary.is_dir());
        assert!(child.is_file());
        Ok(())
    }

    #[cfg(windows)]
    #[test]
    fn locked_second_item_restores_the_first_item() -> Result<()> {
        use std::os::windows::fs::OpenOptionsExt;
        let temp = tempfile::tempdir()?;
        let primary = temp.path().join("managed/model");
        let associated = temp.path().join("managed/cache.bin");
        fs::create_dir_all(&primary)?;
        fs::write(primary.join("model.bin"), b"model")?;
        fs::write(&associated, b"cache")?;
        let _handle = OpenOptions::new().read(true).share_mode(0).open(&associated)?;
        let error = retire_asset_directory(temp.path(), &primary, std::slice::from_ref(&associated), cleanup_retired)
            .unwrap_err();
        let (code, _) = structured_error(&error);
        assert_eq!(code, "in_use");
        assert!(primary.is_dir());
        assert_eq!(fs::read(primary.join("model.bin"))?, b"model");
        assert!(associated.is_file());
        Ok(())
    }

    #[cfg(windows)]
    #[test]
    fn junctions_cannot_redirect_retirement_or_cleanup() -> Result<()> {
        use std::os::windows::process::CommandExt;
        let root = tempfile::tempdir()?;
        let outside = tempfile::tempdir()?;
        let link = root.path().join(".trash");
        let status = std::process::Command::new("cmd.exe")
            .creation_flags(0x08000000)
            .args(["/d", "/c", "mklink", "/J"]).arg(&link).arg(outside.path()).output()?;
        assert!(status.status.success());
        let folder = outside.path().join(".retired-external");
        fs::create_dir(&folder)?;
        fs::write(outside.path().join(".retired-external.complete"), b"")?;
        let store = Store { root: root.path(), resources: root.path(), platform: platform() };
        store.cleanup_abandoned_trash();
        assert!(retire_asset_directory(root.path(), &link, &[], cleanup_retired).is_err());
        assert!(folder.is_dir());
        fs::remove_dir(&link)?;
        Ok(())
    }

    #[cfg(windows)]
    #[test]
    fn sharing_violation_is_classified_as_in_use() {
        let error = io::Error::from_raw_os_error(32);
        assert_eq!(io_error_code(&error), "in_use");
        assert_eq!(io_error_code(&io::Error::from_raw_os_error(5)), "permission_denied");
    }

    #[cfg(unix)]
    #[test]
    fn bundled_resources_allow_macos_frameworks_to_resources_symlinks_only() -> Result<()> {
        use std::os::unix::fs::symlink;

        let tmp = tempfile::tempdir()?;
        let contents = tmp.path().join("Umeko.app/Contents");
        let frameworks = contents.join("Frameworks");
        let resources = contents.join("Resources");
        let skill_dir = resources.join("cowork-skills/frontend-slides");
        fs::create_dir_all(&frameworks)?;
        fs::create_dir_all(&skill_dir)?;
        fs::write(skill_dir.join("SKILL.md"), "# slides")?;
        symlink(
            "../Resources/cowork-skills",
            frameworks.join("cowork-skills"),
        )?;

        let outside = tmp.path().join("outside");
        fs::create_dir_all(&outside)?;
        fs::write(outside.join("secret.txt"), "nope")?;
        symlink(&outside, frameworks.join("escaped"))?;

        let bundled = BTreeMap::from([
            (
                "skill".into(),
                "cowork-skills/frontend-slides/SKILL.md".into(),
            ),
            ("engine".into(), "cowork-skills/frontend-slides".into()),
        ]);
        let resolved = bundled_path_map(&frameworks, &bundled)?;
        assert!(resolved["skill"].is_file());
        assert!(resolved["engine"].is_dir());

        let escaped = BTreeMap::from([("bad".into(), "escaped/secret.txt".into())]);
        assert!(bundled_path_map(&frameworks, &escaped).is_err());
        Ok(())
    }
}
