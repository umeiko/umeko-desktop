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

const INVALID: &str = "这个表格文件已损坏或无法读取，请检查文件后重试。";
const TABLE_FORMAT: &str = "数据库支持 .xlsx、.xls 和 .csv 文件。";
const ENCRYPTED: &str = "这个表格已加密或受密码保护，请先在 Excel 中取消密码后再导入。";
const EMPTY_TABLE: &str = "这个文件是空的，没有可学习的表格数据。";

const DOCUMENT_FORMAT: &str = "数据库参考文档支持 .docx、.md、.txt 和 .pdf 文件。";
const RULE_FORMAT: &str = "业务规则支持导入 .json、.docx、.md、.txt 或 .pdf 文件。";
const DESCRIPTION_FORMAT: &str = "字段说明支持导入 .csv、.docx、.md、.txt 或 .pdf 文件。";
const DOCUMENT_ENCRYPTED: &str = "该文档已加密或受密码保护，请先取消密码后再导入。";
const DOCUMENT_EMPTY: &str = "该文档是空的，没有可索引的文字内容。";
const DOCUMENT_INVALID: &str = "这个文档文件已损坏或无法读取，请检查文件后重试。";
const MAX_PDF_OBJSTM_BYTES: u64 = 4 * 1024 * 1024;

const GB18030_WHITESPACE: [&[u8]; 16] = [
    b"\x81\x30\x84\x32", // U+00A0
    b"\x81\x34\xAC\x34", // U+1680
    b"\x81\x36\xA3\x36", // U+2000
    b"\x81\x36\xA3\x37", // U+2001
    b"\x81\x36\xA3\x38", // U+2002
    b"\x81\x36\xA3\x39", // U+2003
    b"\x81\x36\xA4\x30", // U+2004
    b"\x81\x36\xA4\x31", // U+2005
    b"\x81\x36\xA4\x32", // U+2006
    b"\x81\x36\xA4\x33", // U+2007
    b"\x81\x36\xA4\x34", // U+2008
    b"\x81\x36\xA4\x35", // U+2009
    b"\x81\x36\xA4\x36", // U+200A
    b"\x81\x36\xA6\x35", // U+2028
    b"\x81\x36\xA6\x36", // U+2029
    b"\xA1\xA1",         // U+3000
];

fn text_has_content(bytes: &[u8]) -> bool {
    let bytes = bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes);
    if bytes.starts_with(&[0xff, 0xfe]) || bytes.starts_with(&[0xfe, 0xff]) {
        let big_endian = bytes.starts_with(&[0xfe, 0xff]);
        let mut any = false;
        let mut i = 2;
        while i + 1 < bytes.len() {
            let code = if big_endian {
                u16::from_be_bytes([bytes[i], bytes[i + 1]])
            } else {
                u16::from_le_bytes([bytes[i], bytes[i + 1]])
            };
            if !char::from_u32(u32::from(code)).is_some_and(|c| c.is_whitespace()) {
                any = true;
                break;
            }
            i += 2;
        }
        return any;
    }
    match std::str::from_utf8(bytes) {
        Ok(text) => text.chars().any(|c| !c.is_whitespace()),
        Err(_) => {
            let mut pos = 0;
            while pos < bytes.len() {
                if bytes[pos].is_ascii_whitespace() {
                    pos += 1;
                    continue;
                }
                if let Some(sequence) = GB18030_WHITESPACE
                    .iter()
                    .find(|sequence| bytes[pos..].starts_with(sequence))
                {
                    pos += sequence.len();
                    continue;
                }
                return true;
            }
            false
        }
    }
}

fn strip_xml_has_content(bytes: &[u8]) -> bool {
    let text = String::from_utf8_lossy(bytes);
    let mut in_tag = false;
    let mut any = false;
    for ch in text.chars() {
        match ch {
            '<' => in_tag = true,
            '>' if in_tag => in_tag = false,
            _ if !in_tag && !ch.is_whitespace() => any = true,
            _ => {}
        }
    }
    any
}

fn inspect_docx(path: &Path) -> Result<()> {
    let bytes = fs::read(path).map_err(|_| anyhow!(DOCUMENT_INVALID))?;
    if bytes.is_empty() {
        bail!(DOCUMENT_EMPTY)
    }
    if bytes.starts_with(&OLE_MAGIC) {
        bail!(DOCUMENT_ENCRYPTED)
    }
    let mut archive =
        zip::ZipArchive::new(std::io::Cursor::new(bytes)).map_err(|_| anyhow!(DOCUMENT_INVALID))?;
    for i in 0..archive.len() {
        if archive
            .by_index_raw(i)
            .map_err(|_| anyhow!(DOCUMENT_INVALID))?
            .encrypted()
        {
            bail!(DOCUMENT_ENCRYPTED)
        }
    }
    if archive.file_names().any(|name| {
        name.eq_ignore_ascii_case("EncryptedPackage") || name.eq_ignore_ascii_case("EncryptionInfo")
    }) {
        bail!(DOCUMENT_ENCRYPTED)
    }
    let index = archive
        .file_names()
        .position(|name| name.eq_ignore_ascii_case("word/document.xml"))
        .ok_or_else(|| anyhow!(DOCUMENT_INVALID))?;
    let mut document = archive
        .by_index(index)
        .map_err(|_| anyhow!(DOCUMENT_INVALID))?;
    let mut xml = Vec::new();
    document
        .read_to_end(&mut xml)
        .map_err(|_| anyhow!(DOCUMENT_INVALID))?;
    if !strip_xml_has_content(&xml) {
        bail!(DOCUMENT_EMPTY)
    }
    Ok(())
}

fn pdf_delimiter(byte: u8) -> bool {
    byte.is_ascii_whitespace() || b"()<>[]{}/%".contains(&byte)
}

fn pdf_keyword(bytes: &[u8], offset: usize, keyword: &[u8]) -> bool {
    bytes
        .get(offset..offset.saturating_add(keyword.len()))
        .is_some_and(|value| value == keyword)
        && (offset == 0 || pdf_delimiter(bytes[offset - 1]))
        && (offset + keyword.len() == bytes.len() || pdf_delimiter(bytes[offset + keyword.len()]))
}

#[derive(Clone, Copy)]
enum PdfTokenKind {
    Other,
    DictionaryEnd,
    Stream,
}

fn pdf_is_whitespace(byte: u8) -> bool {
    matches!(byte, 0 | b'\t' | b'\n' | b'\x0c' | b'\r' | b' ')
}

fn pdf_skip_layout(bytes: &[u8], mut pos: usize) -> usize {
    loop {
        while pos < bytes.len() && pdf_is_whitespace(bytes[pos]) {
            pos += 1;
        }
        if bytes.get(pos) != Some(&b'%') {
            return pos;
        }
        while pos < bytes.len() && !matches!(bytes[pos], b'\r' | b'\n') {
            pos += 1;
        }
    }
}

fn pdf_skip_literal(bytes: &[u8], mut pos: usize) -> usize {
    let mut depth = 1u32;
    pos += 1;
    while pos < bytes.len() && depth != 0 {
        if bytes[pos] == b'\\' {
            pos = pos.saturating_add(2);
            continue;
        }
        depth = match bytes[pos] {
            b'(' => depth.saturating_add(1),
            b')' => depth.saturating_sub(1),
            _ => depth,
        };
        pos += 1;
    }
    pos
}

fn pdf_skip_hex(bytes: &[u8], mut pos: usize) -> usize {
    pos += 1;
    while pos < bytes.len() && bytes[pos] != b'>' {
        pos += 1;
    }
    pos.saturating_add(1)
}

fn pdf_next_token(bytes: &[u8], mut pos: usize) -> Option<(usize, usize, PdfTokenKind)> {
    pos = pdf_skip_layout(bytes, pos);
    if pos >= bytes.len() {
        return None;
    }
    let start = pos;
    if bytes[pos] == b'(' {
        return Some((start, pdf_skip_literal(bytes, pos), PdfTokenKind::Other));
    }
    if bytes[pos] == b'<' && bytes.get(pos + 1) != Some(&b'<') {
        return Some((start, pdf_skip_hex(bytes, pos), PdfTokenKind::Other));
    }
    if bytes[pos..].starts_with(b"<<") {
        return Some((start, pos + 2, PdfTokenKind::Other));
    }
    if bytes[pos..].starts_with(b">>") {
        return Some((start, pos + 2, PdfTokenKind::DictionaryEnd));
    }
    if pdf_delimiter(bytes[pos]) {
        return Some((start, pos + 1, PdfTokenKind::Other));
    }
    while pos < bytes.len() && !pdf_delimiter(bytes[pos]) {
        pos += 1;
    }
    let kind = if &bytes[start..pos] == b"stream" {
        PdfTokenKind::Stream
    } else {
        PdfTokenKind::Other
    };
    Some((start, pos, kind))
}

fn pdf_stream_payload_start(bytes: &[u8], token_end: usize) -> Option<usize> {
    if bytes[token_end..].starts_with(b"\r\n") {
        Some(token_end + 2)
    } else if bytes[token_end..].starts_with(b"\r") || bytes[token_end..].starts_with(b"\n") {
        Some(token_end + 1)
    } else {
        None
    }
}

fn pdf_dictionary_before_stream(bytes: &[u8], stream_start: usize) -> &[u8] {
    let object_start = bytes[..stream_start]
        .windows(3)
        .rposition(|window| window == b"obj")
        .map_or(0, |offset| offset + 3);
    &bytes[object_start..stream_start]
}

fn pdf_stream_length(dictionary: &[u8]) -> Option<usize> {
    let offset = dictionary
        .windows(7)
        .position(|window| window == b"/Length")?;
    let mut pos = pdf_skip_layout(dictionary, offset + 7);
    let start = pos;
    while pos < dictionary.len() && dictionary[pos].is_ascii_digit() {
        pos += 1;
    }
    (pos > start)
        .then(|| std::str::from_utf8(&dictionary[start..pos]).ok()?.parse().ok())
        .flatten()
}

fn pdf_find_endstream(bytes: &[u8], payload_start: usize, length: Option<usize>) -> Option<usize> {
    if let Some(length) = length {
        let payload_end = payload_start.checked_add(length)?;
        let marker = pdf_skip_layout(bytes, payload_end);
        if pdf_keyword(bytes, marker, b"endstream") {
            return Some(payload_end);
        }
    }
    bytes[payload_start..]
        .windows(9)
        .position(|window| window == b"endstream")
        .map(|offset| payload_start + offset)
}

fn pdf_stream_ranges(bytes: &[u8]) -> Vec<(usize, usize, usize)> {
    let mut ranges = Vec::new();
    let mut pos = 0;
    let mut previous_dictionary_end = false;
    while let Some((start, end, kind)) = pdf_next_token(bytes, pos) {
        pos = end;
        if matches!(kind, PdfTokenKind::Stream)
            && previous_dictionary_end
            && let Some(payload_start) = pdf_stream_payload_start(bytes, end)
        {
            let dictionary = pdf_dictionary_before_stream(bytes, start);
            let Some(payload_end) = pdf_find_endstream(bytes, payload_start, pdf_stream_length(dictionary))
            else {
                break;
            };
            ranges.push((start, payload_start, payload_end));
            pos = payload_end + 9;
            previous_dictionary_end = false;
            continue;
        }
        previous_dictionary_end = matches!(kind, PdfTokenKind::DictionaryEnd);
    }
    ranges
}

fn pdf_outside_streams(bytes: &[u8]) -> Vec<u8> {
    // Remove only streams whose marker has a preceding `>>` dictionary
    // terminator and a PDF line ending. Text such as `(revenue stream)` is a
    // literal token and therefore remains visible to the lexer.
    let mut outside = Vec::with_capacity(bytes.len());
    let mut cursor = 0;
    for (_, payload_start, payload_end) in pdf_stream_ranges(bytes) {
        outside.extend_from_slice(&bytes[cursor..payload_start]);
        cursor = payload_end;
    }
    outside.extend_from_slice(&bytes[cursor..]);
    outside
}

fn pdf_has_token(bytes: &[u8], token: &[u8]) -> bool {
    let mut pos = 0;
    while let Some((start, end, _)) = pdf_next_token(bytes, pos) {
        if pdf_keyword(bytes, start, token) {
            return true;
        }
        pos = end;
    }
    false
}

fn pdf_objstm_streams(bytes: &[u8]) -> Vec<Vec<u8>> {
    use flate2::read::ZlibDecoder;
    let mut streams = Vec::new();
    for (stream_start, payload_start, payload_end) in pdf_stream_ranges(bytes) {
        let dictionary = pdf_dictionary_before_stream(bytes, stream_start);
        let is_objstm = pdf_has_token(dictionary, b"/Type")
            && dictionary.windows(7).any(|window| window == b"/ObjStm")
            && dictionary
                .windows(12)
                .any(|window| window == b"/FlateDecode");
        if is_objstm && payload_end.saturating_sub(payload_start) <= MAX_PDF_OBJSTM_BYTES as usize {
            let payload = &bytes[payload_start..payload_end];
            let mut decoder = ZlibDecoder::new(std::io::Cursor::new(payload));
            let mut decoded = Vec::new();
            if decoder
                .by_ref()
                .take(MAX_PDF_OBJSTM_BYTES)
                .read_to_end(&mut decoded)
                .is_ok()
            {
                streams.push(decoded);
            }
        }
    }
    streams
}

fn inspect_pdf(path: &Path) -> Result<()> {
    let bytes = fs::read(path).map_err(|_| anyhow!(DOCUMENT_INVALID))?;
    if bytes.is_empty() {
        bail!(DOCUMENT_EMPTY)
    }
    if !bytes[..bytes.len().min(1024)]
        .windows(5)
        .any(|w| w == b"%PDF-")
    {
        bail!(DOCUMENT_INVALID)
    }
    let eof = bytes
        .windows(5)
        .rposition(|window| window == b"%%EOF")
        .ok_or_else(|| anyhow!(DOCUMENT_INVALID))?;
    if !bytes[eof + 5..].iter().all(|c| c.is_ascii_whitespace()) {
        bail!(DOCUMENT_INVALID)
    }
    let outside = pdf_outside_streams(&bytes);
    if !pdf_has_token(&outside, b"obj") || !pdf_has_token(&outside, b"endobj") {
        bail!(DOCUMENT_INVALID)
    }
    if pdf_has_token(&outside, b"/Encrypt")
        || pdf_objstm_streams(&bytes)
            .iter()
            .any(|stream| pdf_has_token(stream, b"/Encrypt"))
    {
        bail!(DOCUMENT_ENCRYPTED)
    }
    Ok(())
}

fn inspect_document(path: &Path) -> Result<()> {
    let ext = path
        .extension()
        .unwrap_or_default()
        .to_string_lossy()
        .to_ascii_lowercase();
    match ext.as_str() {
        "docx" => inspect_docx(path),
        "pdf" => inspect_pdf(path),
        "md" | "txt" => {
            let bytes = fs::read(path).map_err(|_| anyhow!(DOCUMENT_INVALID))?;
            if bytes.is_empty() {
                bail!(DOCUMENT_EMPTY)
            }
            if !text_has_content(&bytes) {
                bail!(DOCUMENT_EMPTY)
            }
            Ok(())
        }
        _ => bail!(DOCUMENT_FORMAT),
    }
}

fn check_paths(req: &Request, allowed: &str, kind: Option<&str>) -> Result<()> {
    fs::create_dir_all(&req.path)?;
    let mut bytes = 0u64;
    for path in &req.paths {
        let ext = path
            .extension()
            .unwrap_or_default()
            .to_string_lossy()
            .to_ascii_lowercase();
        let permitted = match kind {
            None => matches!(ext.as_str(), "docx" | "md" | "txt" | "pdf"),
            Some("rules") => matches!(ext.as_str(), "json" | "docx" | "md" | "txt" | "pdf"),
            Some("descriptions") => matches!(ext.as_str(), "csv" | "docx" | "md" | "txt" | "pdf"),
            Some(_) => false,
        };
        if !permitted {
            bail!("{}", allowed)
        }
        let metadata = fs::metadata(path).map_err(|_| anyhow!(DOCUMENT_INVALID))?;
        bytes = bytes.saturating_add(metadata.len());
        if matches!(ext.as_str(), "json" | "csv") {
            if metadata.len() == 0 {
                bail!(DOCUMENT_EMPTY)
            }
            let mut file = File::open(path).map_err(|_| anyhow!(DOCUMENT_INVALID))?;
            let mut content = Vec::new();
            file.read_to_end(&mut content)
                .map_err(|_| anyhow!(DOCUMENT_INVALID))?;
            if !text_has_content(&content) {
                bail!(DOCUMENT_EMPTY)
            }
        } else {
            inspect_document(path)?;
        }
    }
    space(&req.path, reserve(bytes).max(1))?;
    Ok(())
}

pub fn document_check(req: &Request) -> Result<Value> {
    check_paths(req, DOCUMENT_FORMAT, None)?;
    Ok(json!({"ok": true}))
}

pub fn rule_check(req: &Request) -> Result<Value> {
    let kind = req.kind.as_str();
    let format = match kind {
        "rules" => RULE_FORMAT,
        "descriptions" => DESCRIPTION_FORMAT,
        _ => bail!("数据库服务请求失败"),
    };
    check_paths(req, format, Some(kind))?;
    Ok(json!({"ok": true}))
}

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
    if !matches!(ext.as_str(), "csv" | "xlsx" | "xls") {
        bail!(TABLE_FORMAT)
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
        bail!(EMPTY_TABLE)
    }
    if ext == "csv" {
        use std::io::Seek;
        file.rewind()?;
        let mut buf = [0u8; 8192];
        loop {
            let n = file.read(&mut buf)?;
            if n == 0 {
                bail!(EMPTY_TABLE)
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
    if ext == "xls" {
        let bytes = fs::read(path).map_err(|_| anyhow!(INVALID))?;
        return inspect_xls(&bytes);
    }
    if head == [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1] {
        bail!(ENCRYPTED)
    }
    use std::io::Seek;
    file.rewind()?;
    let mut book = zip::ZipArchive::new(file)
        .map_err(|_| anyhow!("这个表格文件已损坏或无法读取，请检查文件后重试。"))?;
    for i in 0..book.len() {
        let entry = book.by_index_raw(i)?;
        if entry.encrypted() {
            bail!(ENCRYPTED)
        }
    }
    if book.file_names().any(|name| {
        name.eq_ignore_ascii_case("EncryptedPackage")
            || name.eq_ignore_ascii_case("EncryptionInfo")
            || name.eq_ignore_ascii_case("xl/EncryptedPackage")
            || name.eq_ignore_ascii_case("xl/EncryptionInfo")
    }) {
        bail!(ENCRYPTED)
    }
    if !book
        .file_names()
        .any(|name| name.eq_ignore_ascii_case("xl/workbook.xml"))
    {
        bail!(INVALID)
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
    bail!(EMPTY_TABLE)
}

const OLE_MAGIC: [u8; 8] = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1];
const FREESECT: u32 = 0xffff_ffff;
const ENDOFCHAIN: u32 = 0xffff_fffe;
#[cfg(test)]
const FATSECT: u32 = 0xffff_fffd;

fn u16at(bytes: &[u8], offset: usize) -> Option<u16> {
    bytes
        .get(offset..offset.checked_add(2)?)
        .map(|v| u16::from_le_bytes([v[0], v[1]]))
}

fn u32at(bytes: &[u8], offset: usize) -> Option<u32> {
    bytes
        .get(offset..offset.checked_add(4)?)
        .map(|v| u32::from_le_bytes([v[0], v[1], v[2], v[3]]))
}

fn u64at(bytes: &[u8], offset: usize) -> Option<u64> {
    let value = bytes.get(offset..offset.checked_add(8)?)?;
    Some(u64::from_le_bytes(value.try_into().ok()?))
}

fn ole_sector(bytes: &[u8], sector: u32, size: usize) -> Option<&[u8]> {
    let start = (sector as usize).checked_add(1)?.checked_mul(size)?;
    bytes.get(start..start.checked_add(size)?)
}

fn ole_chain(start: u32, links: &[u32], max: usize) -> Option<Vec<u32>> {
    if start == ENDOFCHAIN || start == FREESECT {
        return Some(Vec::new());
    }
    let mut chain = Vec::new();
    let mut current = start;
    let mut seen = std::collections::BTreeSet::new();
    while current != ENDOFCHAIN {
        if current == FREESECT || !seen.insert(current) || chain.len() >= max {
            return None;
        }
        let index = current as usize;
        if index >= links.len() {
            return None;
        }
        chain.push(current);
        current = links[index];
    }
    Some(chain)
}

fn collect_sectors(bytes: &[u8], chain: &[u32], size: usize) -> Option<Vec<u8>> {
    let mut result = Vec::with_capacity(chain.len().checked_mul(size)?);
    for sector in chain {
        result.extend_from_slice(ole_sector(bytes, *sector, size)?);
    }
    Some(result)
}

fn parse_ole_xls(bytes: &[u8]) -> Result<Vec<u8>> {
    if bytes.len() < 512 || bytes[..8] != OLE_MAGIC {
        bail!(INVALID)
    }
    let major = u16at(bytes, 26).ok_or_else(|| anyhow!(INVALID))?;
    let sector_shift = u16at(bytes, 30).ok_or_else(|| anyhow!(INVALID))?;
    let mini_shift = u16at(bytes, 32).ok_or_else(|| anyhow!(INVALID))?;
    let sector_size = match (major, sector_shift) {
        (3, 9) => 512usize,
        (4, 12) => 4096usize,
        _ => bail!(INVALID),
    };
    if mini_shift != 6 || u16at(bytes, 28) != Some(0xfffe) {
        bail!(INVALID)
    }
    if bytes.len() < sector_size || !bytes.len().is_multiple_of(sector_size) {
        bail!(INVALID)
    }
    let sector_count = (bytes.len() / sector_size).saturating_sub(1);
    let num_fat = u32at(bytes, 44).ok_or_else(|| anyhow!(INVALID))? as usize;
    if num_fat == 0 || num_fat > sector_count {
        bail!(INVALID)
    }
    let first_difat = u32at(bytes, 68).ok_or_else(|| anyhow!(INVALID))?;
    let num_difat = u32at(bytes, 72).ok_or_else(|| anyhow!(INVALID))? as usize;
    let mut fat_ids = Vec::new();
    for i in 0..109usize {
        let id = u32at(bytes, 76 + i * 4).ok_or_else(|| anyhow!(INVALID))?;
        if id != FREESECT {
            fat_ids.push(id);
        }
    }
    let mut difat = first_difat;
    let mut seen_difat = std::collections::BTreeSet::new();
    for _ in 0..num_difat {
        if difat == ENDOFCHAIN || difat == FREESECT || !seen_difat.insert(difat) {
            bail!(INVALID)
        }
        let sector = ole_sector(bytes, difat, sector_size).ok_or_else(|| anyhow!(INVALID))?;
        let entries = sector_size / 4 - 1;
        for i in 0..entries {
            let id = u32at(sector, i * 4).ok_or_else(|| anyhow!(INVALID))?;
            if id != FREESECT {
                fat_ids.push(id);
            }
        }
        difat = u32at(sector, entries * 4).ok_or_else(|| anyhow!(INVALID))?;
    }
    if num_difat != 0 && !matches!(difat, ENDOFCHAIN | FREESECT) {
        bail!(INVALID)
    }
    fat_ids.truncate(num_fat);
    if fat_ids.len() != num_fat
        || fat_ids.iter().any(|id| *id as usize >= sector_count)
        || fat_ids
            .iter()
            .collect::<std::collections::BTreeSet<_>>()
            .len()
            != fat_ids.len()
    {
        bail!(INVALID)
    }
    let mut fat = Vec::with_capacity(num_fat * (sector_size / 4));
    for id in fat_ids {
        let sector = ole_sector(bytes, id, sector_size).ok_or_else(|| anyhow!(INVALID))?;
        for i in 0..sector_size / 4 {
            fat.push(u32at(sector, i * 4).ok_or_else(|| anyhow!(INVALID))?);
        }
    }
    let first_dir = u32at(bytes, 48).ok_or_else(|| anyhow!(INVALID))?;
    let dir_chain = ole_chain(first_dir, &fat, sector_count + 1).ok_or_else(|| anyhow!(INVALID))?;
    let directory =
        collect_sectors(bytes, &dir_chain, sector_size).ok_or_else(|| anyhow!(INVALID))?;
    if directory.len() < 128 {
        bail!(INVALID)
    }
    let cutoff = u32at(bytes, 56).ok_or_else(|| anyhow!(INVALID))? as u64;
    let first_mini_fat = u32at(bytes, 60).ok_or_else(|| anyhow!(INVALID))?;
    let num_mini_fat = u32at(bytes, 64).ok_or_else(|| anyhow!(INVALID))? as usize;
    let root_start = u32at(&directory, 116).ok_or_else(|| anyhow!(INVALID))?;
    // MS-CFB 2.6.1: v3 writers may leave the high size DWORD uninitialized.
    let stream_size = |entry: &[u8]| match major {
        3 => u32at(entry, 120).map(u64::from),
        _ => u64at(entry, 120),
    };
    let root_size = stream_size(&directory).ok_or_else(|| anyhow!(INVALID))?;
    let mut entries = Vec::new();
    for chunk in directory.chunks_exact(128) {
        let name_len = u16at(chunk, 64).ok_or_else(|| anyhow!(INVALID))? as usize;
        let name = if name_len >= 2 && name_len <= 64 && name_len % 2 == 0 {
            let units = (name_len - 2) / 2;
            String::from_utf16(
                &(0..units)
                    .map(|i| u16at(chunk, i * 2).unwrap_or_default())
                    .collect::<Vec<_>>(),
            )
            .unwrap_or_default()
        } else {
            String::new()
        };
        let kind = chunk[66];
        let start = u32at(chunk, 116).ok_or_else(|| anyhow!(INVALID))?;
        let size = stream_size(chunk).ok_or_else(|| anyhow!(INVALID))?;
        entries.push((name, kind, start, size));
    }
    if entries.iter().any(|(name, _, _, _)| {
        name.eq_ignore_ascii_case("EncryptedPackage") || name.eq_ignore_ascii_case("EncryptionInfo")
    }) {
        bail!(ENCRYPTED)
    }
    let workbook = entries
        .iter()
        .find(|(name, kind, _, _)| {
            *kind == 2
                && (name.eq_ignore_ascii_case("Workbook") || name.eq_ignore_ascii_case("Book"))
        })
        .cloned()
        .ok_or_else(|| anyhow!(INVALID))?;
    if workbook.3 > bytes.len() as u64 {
        bail!(INVALID)
    }
    let workbook_data = if workbook.3 < cutoff {
        if num_mini_fat == 0 || first_mini_fat == ENDOFCHAIN || root_start == ENDOFCHAIN {
            bail!(INVALID)
        }
        let mini_fat_chain =
            ole_chain(first_mini_fat, &fat, sector_count + 1).ok_or_else(|| anyhow!(INVALID))?;
        if mini_fat_chain.len() != num_mini_fat {
            bail!(INVALID)
        }
        let mini_fat_bytes =
            collect_sectors(bytes, &mini_fat_chain, sector_size).ok_or_else(|| anyhow!(INVALID))?;
        let mini_fat = mini_fat_bytes
            .chunks_exact(4)
            .map(|v| u32::from_le_bytes(v.try_into().unwrap()))
            .collect::<Vec<_>>();
        let root_chain =
            ole_chain(root_start, &fat, sector_count + 1).ok_or_else(|| anyhow!(INVALID))?;
        let mut root_stream =
            collect_sectors(bytes, &root_chain, sector_size).ok_or_else(|| anyhow!(INVALID))?;
        if root_size > root_stream.len() as u64 {
            bail!(INVALID)
        }
        root_stream.truncate(root_size as usize);
        let mut result = Vec::with_capacity(workbook.3 as usize);
        let mut current = workbook.2;
        let needed: usize = workbook
            .3
            .div_ceil(64)
            .try_into()
            .map_err(|_| anyhow!(INVALID))?;
        let mut seen = std::collections::BTreeSet::new();
        for _ in 0..needed {
            if current == ENDOFCHAIN || !seen.insert(current) {
                bail!(INVALID)
            }
            let id = current as usize;
            let offset = id.checked_mul(64).ok_or_else(|| anyhow!(INVALID))?;
            result.extend_from_slice(
                root_stream
                    .get(offset..offset.checked_add(64).ok_or_else(|| anyhow!(INVALID))?)
                    .ok_or_else(|| anyhow!(INVALID))?,
            );
            current = *mini_fat.get(id).ok_or_else(|| anyhow!(INVALID))?;
        }
        if current != ENDOFCHAIN {
            bail!(INVALID)
        }
        result.truncate(workbook.3 as usize);
        result
    } else {
        let chain =
            ole_chain(workbook.2, &fat, sector_count + 1).ok_or_else(|| anyhow!(INVALID))?;
        let mut result =
            collect_sectors(bytes, &chain, sector_size).ok_or_else(|| anyhow!(INVALID))?;
        if workbook.3 > result.len() as u64 {
            bail!(INVALID)
        }
        result.truncate(workbook.3 as usize);
        result
    };
    Ok(workbook_data)
}

fn inspect_biff(workbook: &[u8]) -> Result<()> {
    let bof_types = [0x0809u16, 0x0409, 0x0209, 0x0009];
    let cell_records = [
        0x0203u16, 0x027e, 0x00bd, 0x0204, 0x00fd, 0x00d6, 0x0205, 0x0006,
    ];
    let mut offset = 0usize;
    let mut first = true;
    let mut found_eof = false;
    let mut nonempty_sst = false;
    let mut sheets = Vec::new();
    while offset < workbook.len() {
        if workbook.len() - offset < 4 {
            bail!(INVALID)
        }
        let kind = u16at(workbook, offset).ok_or_else(|| anyhow!(INVALID))?;
        let length = u16at(workbook, offset + 2).ok_or_else(|| anyhow!(INVALID))? as usize;
        let end = offset
            .checked_add(4)
            .and_then(|v| v.checked_add(length))
            .ok_or_else(|| anyhow!(INVALID))?;
        if end > workbook.len() {
            bail!(INVALID)
        }
        let payload = &workbook[offset + 4..end];
        if first {
            if !bof_types.contains(&kind) {
                bail!(INVALID)
            }
            first = false;
        }
        if kind == 0x002f {
            bail!(ENCRYPTED)
        }
        if kind == 0x0085 && payload.len() >= 4 {
            sheets.push(u32::from_le_bytes(payload[..4].try_into().unwrap()) as usize);
        }
        if kind == 0x00fc && payload.len() >= 8 {
            let total = u32::from_le_bytes(payload[..4].try_into().unwrap());
            let unique = u32::from_le_bytes(payload[4..8].try_into().unwrap());
            nonempty_sst |= total != 0 || unique != 0;
        }
        if kind == 0x000a {
            found_eof = true;
            break;
        }
        offset = end;
    }
    if first || !found_eof {
        bail!(INVALID)
    }
    if nonempty_sst {
        return Ok(());
    }
    let mut has_cell = false;
    let mut seen_sheets = std::collections::BTreeSet::new();
    for start in sheets {
        if !seen_sheets.insert(start) {
            continue;
        }
        if start >= workbook.len() {
            bail!(INVALID)
        }
        let mut pos = start;
        let mut first = true;
        let mut eof = false;
        while pos < workbook.len() {
            if workbook.len() - pos < 4 {
                bail!(INVALID)
            }
            let kind = u16at(workbook, pos).ok_or_else(|| anyhow!(INVALID))?;
            let length = u16at(workbook, pos + 2).ok_or_else(|| anyhow!(INVALID))? as usize;
            let end = pos
                .checked_add(4)
                .and_then(|v| v.checked_add(length))
                .ok_or_else(|| anyhow!(INVALID))?;
            if end > workbook.len() {
                bail!(INVALID)
            }
            if first {
                if !bof_types.contains(&kind) {
                    bail!(INVALID)
                }
                first = false;
            }
            if kind == 0x002f {
                bail!(ENCRYPTED)
            }
            has_cell |= cell_records.contains(&kind);
            pos = end;
            if kind == 0x000a {
                eof = true;
                break;
            }
        }
        if first || !eof {
            bail!(INVALID)
        }
    }
    if has_cell { Ok(()) } else { bail!(EMPTY_TABLE) }
}

fn inspect_xls(bytes: &[u8]) -> Result<()> {
    let workbook = parse_ole_xls(bytes)?;
    inspect_biff(&workbook)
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
        bail!("本地数据库引擎当前仅支持 Windows x64。")
    }
    let mut matches = BTreeMap::new();
    for path in &req.paths {
        let bytes = fs::metadata(path)?.len();
        if !group
            .iter()
            .any(|a| store.variant(a).unwrap().1.bytes == bytes)
        {
            bail!("这个文件不是数据库需要的组件压缩包，或者版本不对。")
        }
        let digest = copy_hashed(File::open(path)?, io::sink(), bytes)?;
        let asset = group
            .iter()
            .find(|a| {
                let s = store.variant(a).unwrap().1;
                s.bytes == bytes && s.sha256 == digest.sha256
            })
            .context("这个文件不是数据库需要的组件压缩包，或者版本不对。")?;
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

    fn put_u16(bytes: &mut [u8], offset: usize, value: u16) {
        bytes[offset..offset + 2].copy_from_slice(&value.to_le_bytes());
    }
    fn put_u32(bytes: &mut [u8], offset: usize, value: u32) {
        bytes[offset..offset + 4].copy_from_slice(&value.to_le_bytes());
    }
    fn put_u64(bytes: &mut [u8], offset: usize, value: u64) {
        bytes[offset..offset + 8].copy_from_slice(&value.to_le_bytes());
    }
    fn directory_entry(
        bytes: &mut [u8],
        offset: usize,
        name: &str,
        kind: u8,
        start: u32,
        size: u64,
    ) {
        let utf16: Vec<u16> = name.encode_utf16().collect();
        for (index, unit) in utf16.iter().enumerate() {
            put_u16(bytes, offset + index * 2, *unit);
        }
        put_u16(bytes, offset + utf16.len() * 2, 0);
        put_u16(bytes, offset + 64, ((utf16.len() + 1) * 2) as u16);
        bytes[offset + 66] = kind;
        put_u32(bytes, offset + 116, start);
        put_u64(bytes, offset + 120, size);
    }

    fn mini_xls(cell: bool, filepass: bool) -> Vec<u8> {
        let sector = 512usize;
        let mut file = vec![0u8; sector * 6];
        file[..8].copy_from_slice(&OLE_MAGIC);
        put_u16(&mut file, 26, 3);
        put_u16(&mut file, 28, 0xfffe);
        put_u16(&mut file, 30, 9);
        put_u16(&mut file, 32, 6);
        put_u32(&mut file, 44, 1);
        put_u32(&mut file, 48, 1);
        put_u32(&mut file, 60, 3);
        put_u32(&mut file, 64, 1);
        put_u32(&mut file, 56, 4096);
        put_u32(&mut file, 68, ENDOFCHAIN);
        for i in 0..109 {
            put_u32(&mut file, 76 + i * 4, if i == 0 { 0 } else { FREESECT });
        }
        let fat = sector;
        put_u32(&mut file, fat, FATSECT);
        for i in 1..6 {
            put_u32(&mut file, fat + i * 4, ENDOFCHAIN);
        }
        let directory = sector * 2;
        directory_entry(&mut file, directory, "Root Entry", 5, 4, 512);
        let mut records = vec![
            0x09, 0x08, 4, 0, 6, 0, 5, 0, 0x85, 0, 8, 0, 0x18, 0, 0, 0, 0, 0, 0, 0, 0x0a, 0, 0, 0,
        ];
        records.extend_from_slice(&[0x09, 0x08, 4, 0, 6, 0, 0, 0]);
        if cell {
            records.extend_from_slice(&[0x03, 0x02, 14, 0]);
            records.extend_from_slice(&[0; 14]);
        }
        if filepass {
            records.splice(8..8, [0x2f, 0, 0, 0]);
        }
        records.extend_from_slice(&[0x0a, 0, 0, 0]);
        let workbook = sector * 5;
        file[workbook..workbook + records.len()].copy_from_slice(&records);
        directory_entry(
            &mut file,
            directory + 128,
            "Workbook",
            2,
            0,
            records.len() as u64,
        );
        put_u32(&mut file, sector * 4, ENDOFCHAIN);
        file
    }
    #[test]
    fn rejects_empty_password_and_legacy() -> Result<()> {
        let dir = tempfile::tempdir()?;
        for (name, data, reason) in [
            ("a.xls", b"x".as_slice(), INVALID),
            ("a.csv", b"  \n", "这个文件是空的，没有可学习的表格数据。"),
            (
                "a.xlsx",
                b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1",
                "这个表格已加密或受密码保护，请先在 Excel 中取消密码后再导入。",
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
        assert_eq!(
            &bytes[..8],
            &[0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1]
        );
        fs::write(&path, bytes)?;
        let error = table(&path).unwrap_err().to_string();
        assert!(error.ends_with("这个表格已加密或受密码保护，请先在 Excel 中取消密码后再导入。"));
        Ok(())
    }

    #[test]
    fn accepts_v3_unused_stream_size_high_words() -> Result<()> {
        let mut file = mini_xls(true, false);
        for entry in [1024, 1024 + 128] {
            put_u32(&mut file, entry + 124, 0xdead_beef);
            inspect_xls(&file)?;
        }
        Ok(())
    }

    #[test]
    fn accepts_unused_difat_on_small_workbooks() -> Result<()> {
        let mut file = mini_xls(true, false);
        put_u32(&mut file, 68, FREESECT);
        inspect_xls(&file)?;
        // One extension sector with no extra FAT entries.
        let next = (file.len() / 512 - 1) as u32;
        file.extend_from_slice(&[0xff; 512]);
        put_u32(&mut file, 68, next);
        put_u32(&mut file, 72, 1);
        put_u32(&mut file, 512 + next as usize * 4, 0xffff_fffc);
        inspect_xls(&file)
    }

    #[test]
    fn accepts_nonempty_mini_fat_xls() -> Result<()> {
        assert!(inspect_xls(&mini_xls(true, false)).is_ok());
        Ok(())
    }

    #[test]
    fn rejects_blank_boundsheet_only_xls() -> Result<()> {
        assert_eq!(
            inspect_xls(&mini_xls(false, false))
                .unwrap_err()
                .to_string(),
            EMPTY_TABLE
        );
        Ok(())
    }

    #[test]
    fn rejects_biff_filepass_xls() -> Result<()> {
        assert_eq!(
            inspect_xls(&mini_xls(true, true)).unwrap_err().to_string(),
            ENCRYPTED
        );
        Ok(())
    }

    #[test]
    fn rejects_corrupt_xls() {
        for offset in [512 + 4, 512 + 12, 512 + 16, 512 * 4] {
            let mut cyclic = mini_xls(true, false);
            let id = if offset >= 2048 {
                0
            } else {
                (offset - 512) / 4
            };
            put_u32(&mut cyclic, offset, id as u32);
            assert_eq!(inspect_xls(&cyclic).unwrap_err().to_string(), INVALID);
        }
        let mut encrypted = mini_xls(true, false);
        directory_entry(&mut encrypted, 1024 + 128, "EncryptionInfo", 2, 0, 32);
        assert_eq!(inspect_xls(&encrypted).unwrap_err().to_string(), ENCRYPTED);
        assert_eq!(inspect_xls(&[1, 2, 3]).unwrap_err().to_string(), INVALID);
    }

    #[test]
    fn follows_multi_sector_difat_chain() -> Result<()> {
        let sector = 512usize;
        let fats = 238u32;
        let difat_id = fats;
        let difat2_id = difat_id + 1;
        let directory_id = difat2_id + 1;
        let workbook_id = directory_id + 1;
        let mut file = vec![0u8; sector * (workbook_id as usize + 2)];
        file[..8].copy_from_slice(&OLE_MAGIC);
        put_u16(&mut file, 26, 3);
        put_u16(&mut file, 28, 0xfffe);
        put_u16(&mut file, 30, 9);
        put_u16(&mut file, 32, 6);
        put_u32(&mut file, 44, fats);
        put_u32(&mut file, 48, directory_id);
        put_u32(&mut file, 60, ENDOFCHAIN);
        put_u32(&mut file, 64, 0);
        put_u32(&mut file, 68, difat_id);
        put_u32(&mut file, 72, 2);
        for i in 0..109 {
            put_u32(&mut file, 76 + i * 4, i as u32);
        }
        let difat = sector * (difat_id as usize + 1);
        for i in 0..127 {
            put_u32(&mut file, difat + i * 4, (109 + i) as u32);
        }
        put_u32(&mut file, difat + 508, difat2_id);
        let difat2 = sector * (difat2_id as usize + 1);
        put_u32(&mut file, difat2, 236);
        put_u32(&mut file, difat2 + 4, 237);
        for i in 2..127 {
            put_u32(&mut file, difat2 + i * 4, FREESECT);
        }
        put_u32(&mut file, difat2 + 508, ENDOFCHAIN);
        for id in 0..fats as usize {
            let base = sector * (id + 1);
            for i in 0..128 {
                let target = (id * 128 + i) as u32;
                let value = if target == directory_id || target == workbook_id {
                    ENDOFCHAIN
                } else if target < fats {
                    FATSECT
                } else {
                    FREESECT
                };
                put_u32(&mut file, base + i * 4, value);
            }
        }
        let directory = sector * (directory_id as usize + 1);
        directory_entry(&mut file, directory, "Root Entry", 5, ENDOFCHAIN, 0);
        directory_entry(&mut file, directory + 128, "Workbook", 2, workbook_id, 12);
        let workbook = sector * (workbook_id as usize + 1);
        file[workbook..workbook + 12].copy_from_slice(&[9, 8, 4, 0, 6, 0, 5, 0, 0x0a, 0, 0, 0]);
        assert_eq!(inspect_xls(&file).unwrap_err().to_string(), EMPTY_TABLE);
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
        assert!(error.ends_with("这个表格已加密或受密码保护，请先在 Excel 中取消密码后再导入。"));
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

    fn check_request(root: &Path, operation: &str, kind: &str, paths: Vec<PathBuf>) -> Request {
        Request {
            operation: operation.into(),
            root: root.into(),
            resources: root.into(),
            id: String::new(),
            path: root.join("home"),
            proxy: None,
            system_proxy: None,
            prefer_direct: false,
            ca_file: None,
            progress: false,
            anchor: String::new(),
            paths,
            updates: BTreeMap::new(),
            installed_version: String::new(),
            kind: kind.into(),
        }
    }

    #[test]
    fn document_check_accepts_text_and_docx_and_rejects_empty_text() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let md = dir.path().join("guide.MD");
        fs::write(&md, "业务说明\n")?;
        let docx = dir.path().join("guide.docx");
        let file = File::create(&docx)?;
        let mut zip = zip::ZipWriter::new(file);
        let options = zip::write::SimpleFileOptions::default();
        zip.start_file("word/document.xml", options)?;
        zip.write_all(b"<w:document><w:p><w:r><w:t>hello</w:t></w:r></w:p></w:document>")?;
        zip.finish()?;
        let request = check_request(dir.path(), "document-check", "", vec![md, docx]);
        assert_eq!(document_check(&request)?["ok"], true);
        let empty = dir.path().join("empty.txt");
        fs::write(&empty, " \r\n\t")?;
        let request = check_request(dir.path(), "document-check", "", vec![empty]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_EMPTY
        );
        Ok(())
    }

    #[test]
    fn document_check_rejects_bad_docx_and_encrypted_pdf() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let bad = dir.path().join("bad.docx");
        fs::write(&bad, b"not a zip")?;
        let request = check_request(dir.path(), "document-check", "", vec![bad]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_INVALID
        );
        let pdf = dir.path().join("locked.pdf");
        fs::write(
            &pdf,
            b"%PDF-1.7\n1 0 obj<< /Encrypt 2 0 R >>endobj\ntrailer<< /Encrypt 2 0 R >>\n%%EOF",
        )?;
        let request = check_request(dir.path(), "document-check", "", vec![pdf]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_ENCRYPTED
        );
        Ok(())
    }

    #[test]
    fn document_check_rejects_unsupported_extension_and_truncated_pdf() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let csv = dir.path().join("data.csv");
        fs::write(&csv, b"a,b\n1,2\n")?;
        let request = check_request(dir.path(), "document-check", "", vec![csv]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_FORMAT
        );
        let pdf = dir.path().join("truncated.pdf");
        fs::write(&pdf, b"%PDF-1.7\n1 0 obj<<>>endobj\n")?;
        let request = check_request(dir.path(), "document-check", "", vec![pdf]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_INVALID
        );
        Ok(())
    }

    #[test]
    fn document_text_check_handles_utf8_bom_and_gb18030_whitespace() -> Result<()> {
        let dir = tempfile::tempdir()?;
        for (name, bytes) in [
            ("utf8-bom.txt", b"\xef\xbb\xbf".as_slice()),
            ("gb18030-space.txt", b"\xa1\xa1".as_slice()),
            ("gb18030-wide-space.txt", b"\x81\x36\xa3\x36".as_slice()),
        ] {
            let path = dir.path().join(name);
            fs::write(&path, bytes)?;
            let request = check_request(dir.path(), "document-check", "", vec![path]);
            assert_eq!(
                document_check(&request).unwrap_err().to_string(),
                DOCUMENT_EMPTY
            );
        }
        Ok(())
    }

    #[test]
    fn pdf_body_text_is_ignored_but_compressed_objstm_is_checked() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let body = dir.path().join("body.pdf");
        fs::write(
            &body,
            b"%PDF-1.7\n1 0 obj<< /Note (/Encrypt) >>endobj\n2 0 obj<< /Length 20 >>stream\nBT (/Encrypt) ET\nendstream\nendobj\n%%EOF",
        )?;
        let request = check_request(dir.path(), "document-check", "", vec![body]);
        assert_eq!(document_check(&request)?["ok"], true);

        use flate2::{Compression, write::ZlibEncoder};
        let mut encoded = Vec::new();
        let mut encoder = ZlibEncoder::new(&mut encoded, Compression::default());
        encoder.write_all(b"1 0 << /Encrypt 2 0 R >>")?;
        encoder.finish()?;
        let mut objstm =
            b"%PDF-1.7\n1 0 obj\n<< /Type /ObjStm /Filter /FlateDecode /Length ".to_vec();
        objstm.extend_from_slice(encoded.len().to_string().as_bytes());
        objstm.extend_from_slice(b" >>\nstream\r\n");
        objstm.extend_from_slice(&encoded);
        objstm.extend_from_slice(b"\nendstream\nendobj\n%%EOF");
        let locked = dir.path().join("objstm.pdf");
        fs::write(&locked, objstm)?;
        let request = check_request(dir.path(), "document-check", "", vec![locked]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_ENCRYPTED
        );
        Ok(())
    }

    #[test]
    fn pdf_lexer_keeps_literal_stream_text_and_finds_trailer_encrypt() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let valid = dir.path().join("title.pdf");
        fs::write(
            &valid,
            b"%PDF-1.7\n1 0 obj\n<< /Title (Quarterly revenue stream) >>\nendobj\n%%EOF",
        )?;
        let request = check_request(dir.path(), "document-check", "", vec![valid]);
        assert_eq!(document_check(&request)?["ok"], true);

        let encrypted = dir.path().join("encrypted-title.pdf");
        fs::write(
            &encrypted,
            b"%PDF-1.7\n1 0 obj\n<< /Title (revenue stream) >>\nendobj\ntrailer\n<< /Encrypt 3 0 R >>\n%%EOF",
        )?;
        let request = check_request(dir.path(), "document-check", "", vec![encrypted]);
        assert_eq!(
            document_check(&request).unwrap_err().to_string(),
            DOCUMENT_ENCRYPTED
        );
        Ok(())
    }

    #[test]
    fn rule_check_accepts_nonstandard_json_and_rejects_kind_extensions() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let json_path = dir.path().join("rules.json");
        fs::write(&json_path, b"this is intentionally not standard json")?;
        let request = check_request(dir.path(), "rule-check", "rules", vec![json_path]);
        assert_eq!(rule_check(&request)?["ok"], true);
        let bad = dir.path().join("rules.csv");
        fs::write(&bad, b"a,b\n")?;
        let request = check_request(dir.path(), "rule-check", "rules", vec![bad]);
        assert_eq!(rule_check(&request).unwrap_err().to_string(), RULE_FORMAT);
        let csv = dir.path().join("descriptions.csv");
        fs::write(&csv, b"table,column,description\nitems,id,identifier\n")?;
        let request = check_request(dir.path(), "rule-check", "descriptions", vec![csv]);
        assert_eq!(rule_check(&request)?["ok"], true);
        Ok(())
    }

    #[test]
    fn rule_check_unknown_kind_uses_generic_service_error() -> Result<()> {
        let dir = tempfile::tempdir()?;
        let path = dir.path().join("rules.json");
        fs::write(&path, b"{}")?;
        let request = check_request(dir.path(), "rule-check", "unknown", vec![path]);
        assert_eq!(
            rule_check(&request).unwrap_err().to_string(),
            "数据库服务请求失败"
        );
        Ok(())
    }
}
