use anyhow::{Result, bail};
use flate2::read::GzDecoder;
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::{self, File, OpenOptions},
    io::{self, Read, Write},
    path::{Path, PathBuf},
};

const ENTRY_LIMIT: usize = 20_000;
const UNPACKED_LIMIT: u64 = 12 * 1024 * 1024 * 1024;

#[derive(Clone, serde::Serialize, serde::Deserialize)]
pub struct FileInfo {
    pub bytes: u64,
    pub sha256: String,
}

pub fn portable_path(name: &str) -> Result<PathBuf> {
    let mut path = PathBuf::new();
    for part in name.trim_end_matches('/').split('/') {
        let stem = part.split('.').next().unwrap_or("").to_ascii_uppercase();
        if part.is_empty()
            || part.ends_with([' ', '.'])
            || part
                .chars()
                .any(|c| c.is_control() || "\\:<>\"|?*".contains(c))
            || matches!(
                stem.as_str(),
                "CON" | "PRN" | "AUX" | "NUL" | "CONIN$" | "CONOUT$"
            )
            || (stem.len() == 4
                && (stem.starts_with("COM") || stem.starts_with("LPT"))
                && stem.as_bytes()[3].is_ascii_digit())
        {
            bail!("Invalid portable archive path: {name}");
        }
        path.push(part);
    }
    Ok(path)
}

pub fn copy_hashed(mut source: impl Read, mut sink: impl Write, limit: u64) -> Result<FileInfo> {
    let mut hash = Sha256::new();
    let mut bytes = 0;
    let mut buffer = vec![0; 128 * 1024];
    loop {
        crate::data_qa::checkpoint()?;
        let length = source.read(&mut buffer)?;
        if length == 0 {
            break;
        }
        bytes += length as u64;
        if bytes > limit {
            bail!("Asset exceeds the allowed file size");
        }
        hash.update(&buffer[..length]);
        sink.write_all(&buffer[..length])?;
    }
    Ok(FileInfo {
        bytes,
        sha256: format!("{:x}", hash.finalize()),
    })
}

struct Extraction<'a> {
    destination: &'a Path,
    prefix: &'a str,
    member: &'a str,
    seen: BTreeSet<String>,
    files: BTreeMap<String, FileInfo>,
    remaining: u64,
}

impl Extraction<'_> {
    fn entry(&mut self, name: &str, size: u64, input: impl Read) -> Result<()> {
        crate::data_qa::checkpoint()?;
        let name = if self.prefix.is_empty() {
            name
        } else if let Some(relative) = name
            .strip_prefix(self.prefix)
            .and_then(|value| value.strip_prefix('/'))
        {
            relative
        } else {
            return Ok(());
        };
        let relative = portable_path(name)?;
        let name = if self.member.is_empty() {
            name
        } else if relative.file_name().and_then(|part| part.to_str()) == Some(self.member) {
            self.member
        } else {
            return Ok(());
        };
        let relative = portable_path(name)?;
        if !self.seen.insert(name.to_lowercase()) || size > self.remaining {
            bail!("Duplicate path or unpacked size limit exceeded: {name}");
        }
        let destination = self.destination.join(relative);
        fs::create_dir_all(destination.parent().unwrap())?;
        let output = OpenOptions::new()
            .create_new(true)
            .write(true)
            .open(destination)?;
        let info = copy_hashed(input, output, size)?;
        if info.bytes != size {
            bail!("Incomplete archive entry: {name}");
        }
        self.remaining -= size;
        self.files.insert(name.into(), info);
        Ok(())
    }
}

// QuoteMem publishes an app inside a checksummed disk image.
// Import only its self-contained service and adapter, never launch the GUI.
#[cfg(target_os = "macos")]
fn quotemem_dmg(source: &Path, unpack: &mut Extraction<'_>) -> Result<()> {
    use std::process::Command;
    struct Mount(tempfile::TempDir);
    impl Drop for Mount {
        fn drop(&mut self) {
            let _ = Command::new("/usr/bin/hdiutil")
                .args(["detach", "-quiet"])
                .arg(self.0.path())
                .status();
        }
    }
    fn visit(root: &Path, dir: &Path, unpack: &mut Extraction<'_>) -> Result<()> {
        for item in fs::read_dir(dir)? {
            let item = item?;
            let path = item.path();
            let kind = item.file_type()?;
            if kind.is_dir() {
                if item.file_name() == "__pycache__" {
                    continue;
                }
                visit(root, &path, unpack)?;
                continue;
            }
            let name = path
                .strip_prefix(root)?
                .to_str()
                .ok_or_else(|| anyhow::anyhow!("Invalid bundle path"))?;
            if kind.is_symlink() {
                // Materialize file aliases without allowing links out of Resources.
                let target = path.canonicalize()?;
                if !target.starts_with(root) || !target.is_file() {
                    bail!("Invalid runtime link: {name}");
                }
            } else if !kind.is_file() {
                bail!("Unsupported runtime entry: {name}");
            }
            if unpack.files.len() >= ENTRY_LIMIT {
                bail!("Too many files in QuoteMem bundle");
            }
            let file = File::open(&path)?;
            unpack.entry(name, file.metadata()?.len(), file)?;
        }
        Ok(())
    }
    let dir = tempfile::tempdir()?;
    let status = Command::new("/usr/bin/hdiutil")
        .args(["attach", "-readonly", "-nobrowse", "-quiet", "-mountpoint"])
        .arg(dir.path())
        .arg(source)
        .status()?;
    if !status.success() {
        bail!("Cannot mount the QuoteMem disk image");
    }
    let mount = Mount(dir);
    let root = mount
        .0
        .path()
        .join("QuoteMem.app/Contents/Resources")
        .canonicalize()?;
    for folder in ["python", "app/integrations/core", "LICENSES"] {
        let path = root.join(folder);
        if folder == "LICENSES" && !path.exists() {
            continue;
        }
        if !path.canonicalize()?.starts_with(&root) {
            bail!("Invalid QuoteMem bundle directory");
        }
        visit(&root, &path, unpack)?;
    }
    Ok(())
}

pub fn extract(
    source: &Path,
    destination: &Path,
    format: &str,
    prefix: &str,
    filename: &str,
    member: &str,
) -> Result<BTreeMap<String, FileInfo>> {
    let mut unpack = Extraction {
        destination,
        prefix,
        member,
        seen: BTreeSet::new(),
        files: BTreeMap::new(),
        remaining: UNPACKED_LIMIT,
    };
    let file = File::open(source)?;
    match format {
        #[cfg(target_os = "macos")]
        "quotemem-dmg" => quotemem_dmg(source, &mut unpack)?,
        "file" => unpack.entry(filename, file.metadata()?.len(), file)?,
        "irodori-tokenizer" => {
            // Irodori v5 uses <s> (1), not the generic <cls> (6) default.
            let tokens = br#"{"bos_token":"<s>","pad_token":"<pad>"}"#;
            unpack.entry("tokenizer.json", file.metadata()?.len(), file)?;
            unpack.entry("tokenizer_config.json", tokens.len() as u64, &tokens[..])?;
        }
        "zip" => {
            let mut archive = zip::ZipArchive::new(file)?;
            if archive.len() > ENTRY_LIMIT {
                bail!("Too many entries in ZIP");
            }
            for index in 0..archive.len() {
                let entry = archive.by_index(index)?;
                if entry.is_dir() {
                    continue;
                }
                if entry
                    .unix_mode()
                    .is_some_and(|mode| !matches!(mode & 0o170000, 0 | 0o100000))
                {
                    bail!("Unsupported ZIP entry type");
                }
                let name = entry.name().to_string();
                unpack.entry(&name, entry.size(), entry)?;
            }
        }
        "tar.gz" => {
            let mut archive = tar::Archive::new(GzDecoder::new(file));
            for (index, entry) in archive.entries()?.enumerate() {
                if index >= ENTRY_LIMIT {
                    bail!("Too many entries in TAR");
                }
                let entry = entry?;
                let kind = entry.header().entry_type();
                if kind.is_dir() {
                    continue;
                }
                if !kind.is_file() {
                    bail!("Unsupported TAR entry type");
                }
                let path = std::str::from_utf8(&entry.path_bytes())?
                    .trim_start_matches("./")
                    .to_string();
                unpack.entry(&path, entry.size(), entry)?;
            }
        }
        _ => bail!("Unsupported catalog archive type"),
    }
    if unpack.files.is_empty() {
        bail!("No catalog files were found in the asset");
    }
    Ok(unpack.files)
}

pub fn verify_file(path: &Path, expected: &FileInfo) -> Result<()> {
    let found = copy_hashed(File::open(path)?, io::sink(), expected.bytes)?;
    if found.bytes != expected.bytes || found.sha256 != expected.sha256 {
        bail!("File failed SHA-256 verification: {}", path.display());
    }
    Ok(())
}
