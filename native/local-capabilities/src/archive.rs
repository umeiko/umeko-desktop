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

#[derive(serde::Serialize, serde::Deserialize)]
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
        "file" => unpack.entry(filename, file.metadata()?.len(), file)?,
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
