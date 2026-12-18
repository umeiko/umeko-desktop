use super::*;
use std::sync::atomic::{AtomicBool, Ordering};

pub static CANCELLED: AtomicBool = AtomicBool::new(false);

pub fn checkpoint() -> Result<()> {
    if CANCELLED.load(Ordering::Acquire) {
        bail!("已暂停，下次会从中断的位置继续下载。")
    }
    Ok(())
}

#[cfg(windows)]
fn available(dir: &Path) -> Result<u64> {
    use std::os::windows::ffi::OsStrExt;
    use windows_sys::Win32::Storage::FileSystem::GetDiskFreeSpaceExW;
    let wide: Vec<_> = dir.as_os_str().encode_wide().chain(Some(0)).collect();
    let mut free = 0;
    if unsafe {
        GetDiskFreeSpaceExW(
            wide.as_ptr(),
            &mut free,
            std::ptr::null_mut(),
            std::ptr::null_mut(),
        )
    } == 0
    {
        return Err(io::Error::last_os_error().into());
    }
    Ok(free)
}

pub fn space(dir: &Path, bytes: u64) -> Result<()> {
    #[cfg(windows)]
    if available(dir)? < bytes {
        bail!("磁盘空间不足，请清理一些空间后再试。")
    }
    let _ = (dir, bytes);
    Ok(())
}

pub fn reserve(bytes: u64) -> u64 {
    bytes.saturating_mul(33).div_ceil(10)
}

pub fn expanded(path: &Path) -> Result<u64> {
    let mut archive = zip::ZipArchive::new(File::open(path)?)?;
    let mut size = 0u64;
    for i in 0..archive.len() {
        size = size
            .checked_add(archive.by_index_raw(i)?.size())
            .context("ZIP size overflow")?;
    }
    Ok(size)
}

const INVALID: &str = "这个文件读取不了，可能已损坏。请在 Excel 里打开并另存一份后再试。";

fn table(path: &Path) -> Result<()> {
    inspect_table(path).map_err(|err| {
        if err.is::<std::io::Error>() || err.is::<zip::result::ZipError>() {
            anyhow!(INVALID)
        } else {
            err
        }
    })
}

fn inspect_table(path: &Path) -> Result<()> {
    let ext = path
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase();
    if !matches!(ext.as_str(), "csv" | "xlsx") {
        bail!("Database 支持 .xlsx 和 .csv 文件。.xls 等其他格式请先在 Excel 里另存为 .xlsx。")
    }
    let mut file = File::open(path)?;
    // File::read is allowed to return a short read even for a regular file.
    // Consume the complete magic prefix before classifying OLE2 workbooks.
    let mut head = [0u8; 8];
    let mut read = 0;
    while read < head.len() {
        let n = file.read(&mut head[read..])?;
        if n == 0 {
            break;
        }
        read += n;
    }
    if read == 0 {
        bail!("这个文件里没有数据，请换一个有内容的文件。")
    }
    if ext == "csv" {
        use std::io::Seek;
        file.rewind()?;
        let mut buf = [0u8; 8192];
        loop {
            let n = file.read(&mut buf)?;
            if n == 0 {
                bail!("这个文件里没有数据，请换一个有内容的文件。")
            }
            if buf[..n]
                .strip_prefix(b"\xef\xbb\xbf")
                .unwrap_or(&buf[..n])
                .iter()
                .any(|c| !c.is_ascii_whitespace() && !b",;\"".contains(c))
            {
                return Ok(());
            }
        }
    }
    if head == [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1] {
        bail!("这个文件设了密码。请在 Excel 里取消密码后重新拖入。")
    }
    use std::io::Seek;
    file.rewind()?;
    let mut book = zip::ZipArchive::new(file).map_err(|_| {
        anyhow!("这个文件读取不了，可能已损坏。请在 Excel 里打开并另存一份后再试。")
    })?;
    for i in 0..book.len() {
        let entry = book.by_index_raw(i)?;
        if entry.encrypted() {
            bail!("这个文件设了密码。请在 Excel 里取消密码后重新拖入。")
        }
    }
    if book.file_names().any(|name| {
        name.eq_ignore_ascii_case("EncryptedPackage")
            || name.eq_ignore_ascii_case("EncryptionInfo")
            || name.eq_ignore_ascii_case("xl/EncryptedPackage")
            || name.eq_ignore_ascii_case("xl/EncryptionInfo")
    }) {
        bail!("这个文件设了密码。请在 Excel 里取消密码后重新拖入。")
    }
    if !book
        .file_names()
        .any(|name| name.eq_ignore_ascii_case("xl/workbook.xml"))
    {
        bail!("这个文件读取不了，可能已损坏。请在 Excel 里打开并另存一份后再试。")
    }
    for i in 0..book.len() {
        let name = book.by_index_raw(i)?.name().to_ascii_lowercase();
        if !name
            .strip_prefix("xl/worksheets/")
            .is_some_and(|leaf| !leaf.contains('/') && leaf.ends_with(".xml"))
        {
            continue;
        }
        let mut sheet = book.by_index(i)?;
        let mut buf = [0u8; 16384];
        let mut tail = String::new();
        loop {
            let n = sheet.read(&mut buf)?;
            if n == 0 {
                break;
            }
            tail.push_str(&String::from_utf8_lossy(&buf[..n]));
            if ["<v>", "<t>", "<t ", "<f>", ":v>", ":t>"]
                .iter()
                .any(|pat| tail.contains(pat))
            {
                return Ok(());
            }
            tail = tail
                .chars()
                .rev()
                .take(8)
                .collect::<Vec<_>>()
                .into_iter()
                .rev()
                .collect();
        }
    }
    bail!("这个文件里没有数据，请换一个有内容的文件。")
}

pub fn preflight(req: &Request) -> Result<Value> {
    for file in &req.paths {
        table(file)?
    }
    fs::create_dir_all(&req.path)?;
    let input = req.paths.iter().try_fold(0u64, |n, p| {
        fs::metadata(p)
            .map(|m| n.saturating_add(m.len()))
            .map_err(|_| anyhow!(INVALID))
    })?;
    space(&req.path, reserve(input).max(1))?;
    Ok(json!({"ok":true}))
}

pub fn batch(store: &Store, catalog: &Catalog, req: &Request) -> Result<Value> {
    let group: Vec<_> = catalog
        .assets
        .iter()
        .filter(|a| a.capability == "data-qa")
        .collect();
    if group.len() != 2 || group.iter().any(|a| store.variant(a).is_none()) {
        bail!("本地 Database 引擎当前仅支持 Windows x64。")
    }
    let mut matches = BTreeMap::new();
    for path in &req.paths {
        let bytes = fs::metadata(path)?.len();
        if !group
            .iter()
            .any(|a| store.variant(a).unwrap().1.bytes == bytes)
        {
            bail!("这个文件不是 Database 需要的组件压缩包，或者版本不对。")
        }
        let digest = copy_hashed(File::open(path)?, io::sink(), bytes)?;
        let asset = group
            .iter()
            .find(|a| {
                let s = store.variant(a).unwrap().1;
                s.bytes == bytes && s.sha256 == digest.sha256
            })
            .context("这个文件不是 Database 需要的组件压缩包，或者版本不对。")?;
        matches.insert(asset.id.as_str(), path);
    }
    let mut missing = Vec::new();
    for asset in group {
        let (platform, source) = store.variant(asset).unwrap();
        if store.installed(asset, platform, source).is_ok() {
            continue;
        }
        if let Some(path) = matches.get(asset.id.as_str()) {
            let import: Request =
                serde_json::from_value(json!({"root":req.root,"resources":req.resources,
                "operation":"import","id":asset.id,"path":path}))?;
            store.install(asset, &import)?;
        } else {
            missing.push(source.filename());
        }
    }
    Ok(json!({"missing":missing}))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_empty_password_and_legacy() -> Result<()> {
        let dir = tempfile::tempdir()?;
        for (name, data, reason) in [
            (
                "a.xls",
                b"x".as_slice(),
                "Database 支持 .xlsx 和 .csv 文件。.xls 等其他格式请先在 Excel 里另存为 .xlsx。",
            ),
            (
                "a.csv",
                b"  \n",
                "这个文件里没有数据，请换一个有内容的文件。",
            ),
            (
                "a.xlsx",
                b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
                "这个文件设了密码。请在 Excel 里取消密码后重新拖入。",
            ),
        ] {
            let path = dir.path().join(name);
            fs::write(&path, data)?;
            assert!(table(&path).unwrap_err().to_string().ends_with(reason));
        }
        assert_eq!(reserve(101), 334);
        Ok(())
    }

    #[test]
    fn rejects_a_real_ole2_encrypted_xlsx() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("encrypted.xlsx");
        let bytes = include_bytes!("../tests/fixtures/encrypted.xlsx");
        assert_eq!(&bytes[..8], &[0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]);
        fs::write(&path, bytes)?;
        let error = table(&path).unwrap_err().to_string();
        assert!(error.ends_with("这个文件设了密码。请在 Excel 里取消密码后重新拖入。"));
        Ok(())
    }

    #[test]
    fn rejects_ooxml_encryption_entries() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("encrypted.xlsx");
        let file = File::create(&path)?;
        let mut zip = zip::ZipWriter::new(file);
        let options = zip::write::SimpleFileOptions::default();
        zip.start_file("[Content_Types].xml", options)?;
        zip.write_all(b"<Types/>")?;
        zip.start_file("EncryptionInfo", options)?;
        zip.write_all(b"encrypted")?;
        zip.finish()?;
        let error = table(&path).unwrap_err().to_string();
        assert!(error.ends_with("这个文件设了密码。请在 Excel 里取消密码后重新拖入。"));
        Ok(())
    }

    #[test]
    fn batch_matches_content_not_names_and_keeps_installed_assets() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let root = dir.path();
        let pair = [
            ("data-qa-engine", "two.zip", b"one".as_slice()),
            ("data-qa-bge-base-zh", "one.zip", b"two".as_slice()),
        ];
        let mut assets = vec![];
        let mut paths = vec![];
        for (id, name, content) in pair {
            let path = root.join(name);
            fs::write(&path, content)?;
            paths.push(path);
            let meta = copy_hashed(content, io::sink(), 3)?;
            assets.push(json!({"id":id,"capability":"data-qa","kind":"weights","names":[id,id],"version":"1",
                "variants":{"all":{"format":"file","bytes":meta.bytes,"sha256":meta.sha256,"paths":{"entry":id},
                "url":format!("https://github.com/example/test/releases/download/v1/{id}")}}}));
        }
        let store = Store {
            root,
            resources: root,
            platform: platform(),
        };
        let catalog: Catalog = serde_json::from_value(json!({"schema":1,"assets":assets}))?;
        let mut req: Request = serde_json::from_value(
            json!({"operation":"import-batch","root":root,"resources":root,"paths":[paths[1]]}),
        )?;
        assert_eq!(
            batch(&store, &catalog, &req)?["missing"],
            json!(["data-qa-engine"])
        );
        let wrong = root.join("wrong.zip");
        fs::write(&wrong, b"xxx")?;
        req.paths = vec![wrong];
        assert!(batch(&store, &catalog, &req).is_err());
        paths.reverse();
        req.paths = paths;
        assert_eq!(batch(&store, &catalog, &req)?["missing"], json!([]));
        Ok(())
    }
}
