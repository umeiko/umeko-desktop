//! Zero-dependency CommonMark/GFM Markdown engine for Umeko Desktop.
//!
//! Provides:
//! - Fenced code block splitting (including list/blockquote-nested fences)
//! - Fast CommonMark/GFM -> Qt RichText HTML compilation (tables, blockquotes,
//!   GitHub Alerts, headings, lists, task checkboxes, inline code, links,
//!   math <img> passthrough)
//! - Workspace inline-code file path syntax check (zero filesystem I/O)
//! - Single-pass diff line classification (`+`, `-`, `@@`)

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DiffLine {
    pub line: u32,
    pub kind: u8, // 1 = add, 2 = del, 3 = hunk
    pub _pad: [u8; 3],
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Block {
    pub code: bool,
    pub text: String,
    pub language: String,
    pub indent: u8,
    pub incomplete: bool,
}

const MONO_FONT_CSS: &str =
    "'Cascadia Mono','Consolas','SF Mono','Menlo','DejaVu Sans Mono',monospace";

fn escape_html(out: &mut String, text: &str) {
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            _ => out.push(ch),
        }
    }
}

fn strip_code_prefix<'a>(line: &'a str, quote_depth: usize, space_cols: usize) -> &'a str {
    let mut s = line.strip_suffix('\r').unwrap_or(line);
    for _ in 0..quote_depth {
        let trimmed = s.trim_start_matches([' ', '\t']);
        if let Some(rest) = trimmed.strip_prefix('>') {
            s = rest.strip_prefix(' ').or_else(|| rest.strip_prefix('\t')).unwrap_or(rest);
        } else {
            break;
        }
    }
    let mut removed = 0usize;
    let bytes = s.as_bytes();
    let mut idx = 0usize;
    while removed < space_cols && idx < bytes.len() {
        if bytes[idx] == b' ' {
            removed += 1;
            idx += 1;
        } else if bytes[idx] == b'\t' {
            removed += 4;
            idx += 1;
        } else {
            break;
        }
    }
    &s[idx..]
}

fn parse_fence_open(line: &str) -> Option<(usize, usize, u8, usize, &str)> {
    let raw = line.strip_suffix('\r').unwrap_or(line);
    let bytes = raw.as_bytes();
    let mut i = 0usize;
    let mut quote_depth = 0usize;
    loop {
        let save = i;
        while i < bytes.len() && (bytes[i] == b' ' || bytes[i] == b'\t') {
            i += 1;
        }
        if i < bytes.len() && bytes[i] == b'>' {
            quote_depth += 1;
            i += 1;
            if i < bytes.len() && (bytes[i] == b' ' || bytes[i] == b'\t') {
                i += 1;
            }
        } else {
            i = save;
            break;
        }
    }
    let mut space_cols = 0usize;
    while i < bytes.len() && (bytes[i] == b' ' || bytes[i] == b'\t') {
        space_cols += if bytes[i] == b'\t' { 4 } else { 1 };
        i += 1;
    }
    if i + 3 > bytes.len() {
        return None;
    }
    let ch = bytes[i];
    if ch != b'`' && ch != b'~' {
        return None;
    }
    let start = i;
    while i < bytes.len() && bytes[i] == ch {
        i += 1;
    }
    let fence_len = i - start;
    if fence_len < 3 {
        return None;
    }
    let info = &raw[i..];
    if ch == b'`' && info.contains('`') {
        return None;
    }
    Some((quote_depth, space_cols, ch, fence_len, info))
}

fn is_fence_close(stripped: &str, fence_ch: u8, min_len: usize) -> bool {
    let s = stripped.trim_start_matches([' ', '\t']);
    let bytes = s.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() && bytes[i] == fence_ch {
        i += 1;
    }
    if i < min_len {
        return false;
    }
    s[i..].trim().is_empty()
}

/// Split Markdown text into prose and fenced code blocks (supporting list/quote-nested fences).
pub fn split_blocks(text: &str, markdown: bool, compact: bool) -> Vec<Block> {
    let src = if compact {
        text.trim_matches(['\r', '\n'])
    } else {
        text
    };
    if compact && src.is_empty() {
        return Vec::new();
    }
    if !markdown {
        return vec![Block {
            code: false,
            text: src.to_string(),
            language: String::new(),
            indent: 0,
            incomplete: false,
        }];
    }
    let mut result: Vec<Block> = Vec::new();
    let mut prose: Vec<&str> = Vec::new();
    let mut code: Vec<String> = Vec::new();
    let mut in_fence = false;
    let mut fence_ch = 0u8;
    let mut fence_len = 0usize;
    let mut quote_depth = 0usize;
    let mut space_cols = 0usize;
    let mut indent = 0u8;
    let mut language = String::new();

    let flush_prose = |prose: &mut Vec<&str>, result: &mut Vec<Block>| {
        if !prose.is_empty() {
            result.push(Block {
                code: false,
                text: prose.join("\n"),
                language: String::new(),
                indent: 0,
                incomplete: false,
            });
            prose.clear();
        }
    };

    for line in src.split('\n') {
        if !in_fence {
            if let Some((qd, sc, ch, flen, info)) = parse_fence_open(line) {
                flush_prose(&mut prose, &mut result);
                quote_depth = qd;
                space_cols = sc;
                fence_ch = ch;
                fence_len = flen;
                let nested_spaces = if sc >= 4 {
                    (sc / 2).min(2)
                } else if qd == 0 && sc >= 2 && !result.is_empty() {
                    1
                } else {
                    0
                };
                indent = (qd + nested_spaces).min(3) as u8;
                language = info
                    .trim()
                    .split_whitespace()
                    .next()
                    .unwrap_or("")
                    .to_string();
                code.clear();
                in_fence = true;
            } else {
                prose.push(line);
            }
        } else {
            let stripped = strip_code_prefix(line, quote_depth, space_cols);
            if is_fence_close(stripped, fence_ch, fence_len) {
                result.push(Block {
                    code: true,
                    text: code.join("\n"),
                    language: std::mem::take(&mut language),
                    indent,
                    incomplete: false,
                });
                code.clear();
                in_fence = false;
                indent = 0;
                quote_depth = 0;
                space_cols = 0;
            } else {
                code.push(stripped.to_string());
            }
        }
    }
    if in_fence {
        result.push(Block {
            code: true,
            text: code.join("\n"),
            language,
            indent,
            incomplete: true,
        });
    }
    flush_prose(&mut prose, &mut result);
    result
}

/// Serialize `split_blocks` output as compact JSON for zero-overhead FFI transport.
pub fn split_blocks_json(text: &str, markdown: bool, compact: bool) -> String {
    let blocks = split_blocks(text, markdown, compact);
    let mut out = String::with_capacity(text.len() + blocks.len() * 48);
    out.push('[');
    for (idx, b) in blocks.iter().enumerate() {
        if idx > 0 {
            out.push(',');
        }
        out.push_str("{\"code\":");
        out.push_str(if b.code { "true" } else { "false" });
        out.push_str(",\"text\":");
        push_json_str(&mut out, &b.text);
        if b.code {
            out.push_str(",\"language\":");
            push_json_str(&mut out, &b.language);
            out.push_str(",\"indent\":");
            out.push_str(&b.indent.to_string());
            if b.incomplete && b.language.eq_ignore_ascii_case("mermaid") {
                out.push_str(",\"incomplete\":true");
            }
        }
        out.push('}');
    }
    out.push(']');
    out
}

fn push_json_str(out: &mut String, s: &str) {
    out.push('"');
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                use std::fmt::Write;
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// Pure syntax check for plausible workspace file path tokens inside inline code.
pub fn is_code_path(text: &str) -> bool {
    let raw = text.trim();
    if raw.is_empty() || raw.len() > 260 {
        return false;
    }
    if raw.chars().any(|c| c.is_whitespace()) {
        return false;
    }
    let lower = raw.to_ascii_lowercase();
    if lower.starts_with("http://")
        || lower.starts_with("https://")
        || lower.starts_with("www.")
        || lower.starts_with("mailto:")
        || lower.starts_with("data:")
        || lower.starts_with("javascript:")
    {
        return false;
    }
    if matches!(
        lower.as_str(),
        "makefile" | "dockerfile" | "cmakelists.txt" | "readme" | "license" | ".gitignore" | ".env"
    ) {
        return true;
    }
    // Strip optional :line(-end) or #Lline(-Lend) suffix.
    let stem = strip_line_suffix(raw);
    let bytes = stem.as_bytes();
    let mut i = 0usize;
    if bytes.len() >= 3
        && bytes[0].is_ascii_alphabetic()
        && bytes[1] == b':'
        && (bytes[2] == b'/' || bytes[2] == b'\\')
    {
        i = 3;
    } else if bytes.len() >= 2 && (bytes[0] == b'.' || bytes[0] == b'~') && (bytes[1] == b'/' || bytes[1] == b'\\') {
        i = 2;
    } else if bytes.first() == Some(&b'/') || bytes.first() == Some(&b'\\') {
        i = 1;
    }
    let rest = &stem[i..];
    if rest.is_empty() {
        return false;
    }
    let mut last_seg = rest;
    for seg in rest.split(['/', '\\']) {
        if seg.is_empty() || !seg.bytes().all(is_path_byte) {
            return false;
        }
        last_seg = seg;
    }
    let Some(dot) = last_seg.rfind('.') else {
        return false;
    };
    if dot == 0 || dot + 1 >= last_seg.len() {
        return false;
    }
    let ext = &last_seg[dot + 1..];
    if ext.len() > 10 || !ext.bytes().all(|b| b.is_ascii_alphanumeric()) || ext.bytes().all(|b| b.is_ascii_digit()) {
        return false;
    }
    true
}

fn is_path_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'@' | b'+' | b'-')
}

fn strip_line_suffix(raw: &str) -> &str {
    // Check `#L<digits>(-L?<digits>)?`
    if let Some(pos) = raw.rfind("#L") {
        let suf = &raw[pos + 2..];
        if is_line_range(suf, true) {
            return &raw[..pos];
        }
    }
    // Check `:<digits>([:-]<digits>)?` (ignore drive letter colon at index 1)
    if let Some(pos) = raw.rfind(':') {
        if pos > 1 {
            let suf = &raw[pos + 1..];
            if is_line_range(suf, false) {
                return &raw[..pos];
            }
        }
    }
    raw
}

fn is_line_range(suf: &str, allow_l: bool) -> bool {
    if suf.is_empty() {
        return false;
    }
    let bytes = suf.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() && bytes[i].is_ascii_digit() {
        i += 1;
    }
    if i == 0 {
        return false;
    }
    if i == bytes.len() {
        return true;
    }
    if bytes[i] != b'-' && bytes[i] != b':' {
        return false;
    }
    i += 1;
    if allow_l && i < bytes.len() && bytes[i] == b'L' {
        i += 1;
    }
    let start = i;
    while i < bytes.len() && bytes[i].is_ascii_digit() {
        i += 1;
    }
    i > start && i == bytes.len()
}

/// Classify lines of a `diff` fenced block in a single byte pass.
pub fn classify_diff_lines(text: &str) -> Vec<DiffLine> {
    let mut out = Vec::new();
    for (idx, line) in text.split('\n').enumerate() {
        let kind = if line.starts_with('+') && !line.starts_with("+++") {
            1
        } else if line.starts_with('-') && !line.starts_with("---") {
            2
        } else if line.starts_with("@@") {
            3
        } else {
            0
        };
        if kind != 0 {
            out.push(DiffLine {
                line: idx as u32,
                kind,
                _pad: [0; 3],
            });
        }
    }
    out
}

// ---------------------------------------------------------------------------
// Fast CommonMark / GFM -> Qt RichText HTML compiler
// ---------------------------------------------------------------------------

#[derive(Clone, Copy)]
struct HtmlStyle {
    code_px: u32,
    border_hex: &'static str,
}

fn is_hr_line(line: &str) -> bool {
    let s = line.trim();
    if s.len() < 3 {
        return false;
    }
    let mut marker = 0u8;
    let mut count = 0usize;
    for b in s.bytes() {
        if b == b' ' || b == b'\t' {
            continue;
        }
        if b == b'-' || b == b'*' || b == b'_' {
            if marker == 0 {
                marker = b;
            } else if marker != b {
                return false;
            }
            count += 1;
        } else {
            return false;
        }
    }
    count >= 3
}

fn parse_heading(line: &str) -> Option<(usize, &str)> {
    let s = line.trim_start_matches(' ');
    if line.len() - s.len() > 3 {
        return None;
    }
    let bytes = s.as_bytes();
    let mut level = 0usize;
    while level < bytes.len() && level < 6 && bytes[level] == b'#' {
        level += 1;
    }
    if level == 0 {
        return None;
    }
    if level < bytes.len() && bytes[level] != b' ' && bytes[level] != b'\t' {
        return None;
    }
    let mut content = s[level..].trim();
    // Strip optional closing `###` sequence.
    let trimmed_end = content.trim_end_matches('#');
    if trimmed_end.len() < content.len() && (trimmed_end.is_empty() || trimmed_end.ends_with([' ', '\t'])) {
        content = trimmed_end.trim_end();
    }
    Some((level, content))
}

fn parse_quote_line(line: &str) -> Option<&str> {
    let s = line.trim_start_matches(' ');
    if line.len() - s.len() > 3 {
        return None;
    }
    let rest = s.strip_prefix('>')?;
    Some(rest.strip_prefix(' ').unwrap_or(rest))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ListKind {
    Unordered,
    Ordered,
}

fn parse_list_item(line: &str) -> Option<(usize, ListKind, &str)> {
    let mut indent = 0usize;
    let bytes = line.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i] == b' ' {
            indent += 1;
            i += 1;
        } else if bytes[i] == b'\t' {
            indent += 4;
            i += 1;
        } else {
            break;
        }
    }
    let rest = &line[i..];
    let rb = rest.as_bytes();
    if rb.len() >= 2 && matches!(rb[0], b'-' | b'*' | b'+') && matches!(rb[1], b' ' | b'\t') {
        return Some((indent, ListKind::Unordered, rest[2..].trim_start_matches([' ', '\t'])));
    }
    let mut d = 0usize;
    while d < rb.len() && d < 9 && rb[d].is_ascii_digit() {
        d += 1;
    }
    if d > 0 && d + 1 < rb.len() && (rb[d] == b'.' || rb[d] == b')') && matches!(rb[d + 1], b' ' | b'\t') {
        return Some((indent, ListKind::Ordered, rest[d + 2..].trim_start_matches([' ', '\t'])));
    }
    None
}

fn split_table_row(line: &str) -> Vec<String> {
    let s = line.trim();
    let s = s.strip_prefix('|').unwrap_or(s);
    let s = s.strip_suffix('|').unwrap_or(s);
    let mut cells = Vec::new();
    let mut cur = String::new();
    let mut chars = s.chars().peekable();
    let mut in_code = false;
    while let Some(ch) = chars.next() {
        if ch == '\\' {
            if let Some(&next) = chars.peek() {
                if next == '|' {
                    cur.push('|');
                    chars.next();
                    continue;
                }
            }
            cur.push(ch);
        } else if ch == '`' {
            in_code = !in_code;
            cur.push(ch);
        } else if ch == '|' && !in_code {
            cells.push(cur.trim().to_string());
            cur.clear();
        } else {
            cur.push(ch);
        }
    }
    cells.push(cur.trim().to_string());
    cells
}

fn parse_table_sep(line: &str) -> Option<Vec<&'static str>> {
    if !line.contains('|') && !line.contains('-') {
        return None;
    }
    let cells = split_table_row(line);
    if cells.is_empty() {
        return None;
    }
    let mut aligns = Vec::with_capacity(cells.len());
    for cell in &cells {
        let c = cell.trim();
        if c.is_empty() {
            return None;
        }
        let left = c.starts_with(':');
        let right = c.ends_with(':');
        let mid = c.trim_start_matches(':').trim_end_matches(':');
        if mid.is_empty() || !mid.bytes().all(|b| b == b'-') {
            return None;
        }
        aligns.push(match (left, right) {
            (true, true) => "center",
            (false, true) => "right",
            _ => "left",
        });
    }
    Some(aligns)
}

fn is_block_start(lines: &[&str], idx: usize) -> bool {
    let line = lines[idx];
    if line.trim().is_empty() {
        return true;
    }
    if parse_heading(line).is_some()
        || is_hr_line(line)
        || parse_quote_line(line).is_some()
        || parse_list_item(line).is_some()
    {
        return true;
    }
    if idx + 1 < lines.len() && line.contains('|') && parse_table_sep(lines[idx + 1]).is_some() {
        return true;
    }
    false
}

fn render_inline(out: &mut String, text: &str, style: HtmlStyle, in_heading: bool) {
    let bytes = text.as_bytes();
    let len = bytes.len();
    let mut i = 0usize;
    while i < len {
        let b = bytes[i];
        // Backslash escape for ASCII punctuation
        if b == b'\\' && i + 1 < len && bytes[i + 1].is_ascii_punctuation() {
            escape_html(out, &text[i + 1..i + 2]);
            i += 2;
            continue;
        }
        // Inline code span (`...` or ``...``)
        if b == b'`' {
            let start = i;
            while i < len && bytes[i] == b'`' {
                i += 1;
            }
            let ticks = i - start;
            if let Some(close_rel) = find_closing_ticks(&text[i..], ticks) {
                let mut inner = &text[i..i + close_rel];
                if inner.len() >= 2
                    && inner.starts_with(' ')
                    && inner.ends_with(' ')
                    && !inner.bytes().all(|c| c == b' ')
                {
                    inner = &inner[1..inner.len() - 1];
                }
                if in_heading {
                    out.push_str("<code style=\"font-family:");
                    out.push_str(MONO_FONT_CSS);
                    out.push_str("; font-weight:700;\">");
                } else {
                    out.push_str("<code style=\"font-family:");
                    out.push_str(MONO_FONT_CSS);
                    out.push_str("; font-size:");
                    out.push_str(&style.code_px.to_string());
                    out.push_str("px;\">");
                }
                escape_html(out, inner);
                out.push_str("</code>");
                i += close_rel + ticks;
                continue;
            }
            out.push_str(&text[start..i]);
            continue;
        }
        // Safe inline HTML passthrough: <br>, <br/>, <!-- -->, and formula <img src="image://umath/..." />
        if b == b'<' {
            let rest = &text[i..];
            if let Some(end_rel) = rest.find('>') {
                let tag = &rest[..=end_rel];
                let lower = tag.to_ascii_lowercase();
                if lower == "<br>" || lower == "<br/>" || lower == "<br />" {
                    out.push_str("<br/>");
                    i += end_rel + 1;
                    continue;
                }
                if tag == "<!-- -->" {
                    i += end_rel + 1;
                    continue;
                }
                if lower.starts_with("<img ")
                    && (tag.contains("src=\"image://umath/")
                        || tag.contains("src=\"data:image/png;umath="))
                {
                    out.push_str(tag);
                    i += end_rel + 1;
                    continue;
                }
            }
        }
        // Markdown links [label](href)
        if b == b'[' {
            if let Some((label, href, consumed)) = parse_md_link(&text[i..]) {
                let safe = href.starts_with("http://")
                    || href.starts_with("https://")
                    || href.starts_with('#');
                if safe {
                    out.push_str("<a href=\"");
                    escape_html(out, href);
                    out.push_str("\">");
                    render_inline(out, label, style, in_heading);
                    out.push_str("</a>");
                } else {
                    render_inline(out, label, style, in_heading);
                }
                i += consumed;
                continue;
            }
        }
        // Strikethrough ~~...~~
        if b == b'~' && i + 1 < len && bytes[i + 1] == b'~' {
            if let Some(close) = find_delim(&text[i + 2..], "~~") {
                out.push_str("<s>");
                render_inline(out, &text[i + 2..i + 2 + close], style, in_heading);
                out.push_str("</s>");
                i += 4 + close;
                continue;
            }
        }
        // Bold **...** or __...__
        if (b == b'*' || b == b'_') && i + 1 < len && bytes[i + 1] == b {
            let delim = if b == b'*' { "**" } else { "__" };
            let word_ok = b == b'*' || i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
            if word_ok {
                if let Some(close) = find_delim(&text[i + 2..], delim) {
                    let after = i + 4 + close;
                    let after_ok = b == b'*' || after >= len || !bytes[after].is_ascii_alphanumeric();
                    if after_ok && close > 0 && !text[i + 2..i + 2 + close].starts_with(' ') {
                        out.push_str("<b>");
                        render_inline(out, &text[i + 2..i + 2 + close], style, in_heading);
                        out.push_str("</b>");
                        i = after;
                        continue;
                    }
                }
            }
        }
        // Italic *...* or _..._
        if b == b'*' || b == b'_' {
            let delim = if b == b'*' { "*" } else { "_" };
            let word_ok = b == b'*' || i == 0 || !bytes[i - 1].is_ascii_alphanumeric();
            if word_ok && i + 1 < len && bytes[i + 1] != b' ' && bytes[i + 1] != b {
                if let Some(close) = find_single_delim(&text[i + 1..], b) {
                    let after = i + 2 + close;
                    let after_ok = b == b'*' || after >= len || !bytes[after].is_ascii_alphanumeric();
                    if after_ok && close > 0 && !text[i + 1..i + 1 + close].ends_with(' ') {
                        out.push_str("<i>");
                        render_inline(out, &text[i + 1..i + 1 + close], style, in_heading);
                        out.push_str("</i>");
                        i = after;
                        continue;
                    }
                }
            }
            let _ = delim;
        }
        // Emit next UTF-8 char
        let ch = text[i..].chars().next().unwrap();
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            _ => out.push(ch),
        }
        i += ch.len_utf8();
    }
}

fn find_closing_ticks(s: &str, n: usize) -> Option<usize> {
    let bytes = s.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i] == b'`' {
            let start = i;
            while i < bytes.len() && bytes[i] == b'`' {
                i += 1;
            }
            if i - start == n {
                return Some(start);
            }
        } else {
            i += 1;
        }
    }
    None
}

fn find_delim(s: &str, delim: &str) -> Option<usize> {
    let bytes = s.as_bytes();
    let db = delim.as_bytes();
    let mut i = 0usize;
    while i + db.len() <= bytes.len() {
        if bytes[i] == b'\\' {
            i += 2;
            continue;
        }
        if bytes[i] == b'`' {
            let start = i;
            while i < bytes.len() && bytes[i] == b'`' {
                i += 1;
            }
            let n = i - start;
            if let Some(rel) = find_closing_ticks(&s[i..], n) {
                i += rel + n;
            }
            continue;
        }
        if &bytes[i..i + db.len()] == db {
            return Some(i);
        }
        i += 1;
    }
    None
}

fn find_single_delim(s: &str, d: u8) -> Option<usize> {
    let bytes = s.as_bytes();
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i] == b'\\' {
            i += 2;
            continue;
        }
        if bytes[i] == b'`' {
            let start = i;
            while i < bytes.len() && bytes[i] == b'`' {
                i += 1;
            }
            let n = i - start;
            if let Some(rel) = find_closing_ticks(&s[i..], n) {
                i += rel + n;
            }
            continue;
        }
        if bytes[i] == d {
            if i + 1 < bytes.len() && bytes[i + 1] == d {
                i += 2;
                continue;
            }
            return Some(i);
        }
        i += 1;
    }
    None
}

fn parse_md_link(s: &str) -> Option<(&str, &str, usize)> {
    let bytes = s.as_bytes();
    if bytes.first() != Some(&b'[') {
        return None;
    }
    let mut i = 1usize;
    let mut depth = 0usize;
    while i < bytes.len() {
        if bytes[i] == b'\\' {
            i += 2;
            continue;
        }
        if bytes[i] == b'[' {
            depth += 1;
        } else if bytes[i] == b']' {
            if depth == 0 {
                break;
            }
            depth -= 1;
        }
        i += 1;
    }
    if i >= bytes.len() || bytes[i] != b']' || i + 1 >= bytes.len() || bytes[i + 1] != b'(' {
        return None;
    }
    let label = &s[1..i];
    let mut j = i + 2;
    let mut pdepth = 0usize;
    while j < bytes.len() {
        if bytes[j] == b'\\' {
            j += 2;
            continue;
        }
        if bytes[j] == b'(' {
            pdepth += 1;
        } else if bytes[j] == b')' {
            if pdepth == 0 {
                break;
            }
            pdepth -= 1;
        } else if bytes[j].is_ascii_whitespace() {
            break;
        }
        j += 1;
    }
    if j >= bytes.len() || bytes[j] != b')' {
        return None;
    }
    let href = s[i + 2..j].trim();
    if href.is_empty() {
        return None;
    }
    Some((label, href, j + 1))
}

fn render_blocks_html(out: &mut String, lines: &[&str], style: HtmlStyle, quote_depth: usize) {
    let mut i = 0usize;
    let mut first_block = true;
    while i < lines.len() {
        let line = lines[i].strip_suffix('\r').unwrap_or(lines[i]);
        if line.trim().is_empty() {
            i += 1;
            continue;
        }
        // 1. Horizontal rule
        if is_hr_line(line) {
            out.push_str("<hr/>");
            first_block = false;
            i += 1;
            continue;
        }
        // 2. Headings (#..######)
        if let Some((level, content)) = parse_heading(line) {
            let (top_m, bot_m) = match level {
                1 => (if first_block { 0 } else { 14 }, 6),
                2 => (if first_block { 0 } else { 12 }, 5),
                3 => (if first_block { 0 } else { 10 }, 4),
                _ => (if first_block { 0 } else { 8 }, 3),
            };
            let tag = format!("h{}", level);
            out.push('<');
            out.push_str(&tag);
            out.push_str(&format!(
                " style=\"margin-top:{}px; margin-bottom:{}px;\">",
                top_m, bot_m
            ));
            render_inline(out, content, style, true);
            out.push_str("</");
            out.push_str(&tag);
            out.push('>');
            first_block = false;
            i += 1;
            continue;
        }
        // 3. Blockquotes (> ...)
        if parse_quote_line(line).is_some() {
            let mut q_lines: Vec<&str> = Vec::new();
            while i < lines.len() {
                let raw = lines[i].strip_suffix('\r').unwrap_or(lines[i]);
                if let Some(stripped) = parse_quote_line(raw) {
                    q_lines.push(stripped);
                    i += 1;
                } else {
                    break;
                }
            }
            let next_depth = (quote_depth + 1).min(3);
            let left_m = 14 * next_depth;
            // Emit blockquote paragraphs with explicit 40px sentinel? Better: standard <blockquote>
            // with compact margins so Qt sets BlockQuoteLevel OR our 40px/styled margins!
            // Actually Qt's setHtml on <blockquote> sets margin-left:40px; margin-right:40px;
            // which apply_spacing() recognizes cleanly as a blockquote and upgrades to 14px + alert!
            out.push_str("<blockquote>");
            let mut para: Vec<&str> = Vec::new();
            let flush_q = |para: &mut Vec<&str>, out: &mut String| {
                if !para.is_empty() {
                    let joined = para.join(" ");
                    out.push_str(&format!(
                        "<p style=\"margin-top:6px; margin-bottom:6px; margin-left:{}px; margin-right:10px;\">",
                        left_m
                    ));
                    render_inline(out, &joined, style, false);
                    out.push_str("</p>");
                    para.clear();
                }
            };
            for ql in &q_lines {
                let t = ql.trim();
                if t.is_empty() {
                    flush_q(&mut para, out);
                } else if t.starts_with("[!") && !para.is_empty() {
                    flush_q(&mut para, out);
                    para.push(t);
                } else {
                    para.push(t);
                }
            }
            flush_q(&mut para, out);
            out.push_str("</blockquote>");
            first_block = false;
            continue;
        }
        // 4. GFM Table
        if i + 1 < lines.len() && line.contains('|') {
            let next_line = lines[i + 1].strip_suffix('\r').unwrap_or(lines[i + 1]);
            if let Some(aligns) = parse_table_sep(next_line) {
                let headers = split_table_row(line);
                let cols = headers.len().max(aligns.len());
                i += 2;
                let mut rows: Vec<Vec<String>> = Vec::new();
                while i < lines.len() {
                    let rl = lines[i].strip_suffix('\r').unwrap_or(lines[i]);
                    if rl.trim().is_empty() || !rl.contains('|') {
                        break;
                    }
                    rows.push(split_table_row(rl));
                    i += 1;
                }
                out.push_str(&format!(
                    "<table border=\"1\" cellspacing=\"0\" cellpadding=\"0\" style=\"border-collapse:collapse; border-color:{}; margin-top:10px; margin-bottom:10px;\">",
                    style.border_hex
                ));
                out.push_str("<thead><tr>");
                for c in 0..cols {
                    let align = aligns.get(c).copied().unwrap_or("left");
                    let cell = headers.get(c).map(|s| s.as_str()).unwrap_or("");
                    out.push_str(&format!(
                        "<th align=\"{}\" style=\"padding:7px 11px; border:1px solid {};\">",
                        align, style.border_hex
                    ));
                    render_inline(out, cell, style, false);
                    out.push_str("</th>");
                }
                out.push_str("</tr></thead><tbody>");
                for row in &rows {
                    out.push_str("<tr>");
                    for c in 0..cols {
                        let align = aligns.get(c).copied().unwrap_or("left");
                        let cell = row.get(c).map(|s| s.as_str()).unwrap_or("");
                        out.push_str(&format!(
                            "<td align=\"{}\" style=\"padding:7px 11px; border:1px solid {};\">",
                            align, style.border_hex
                        ));
                        render_inline(out, cell, style, false);
                        out.push_str("</td>");
                    }
                    out.push_str("</tr>");
                }
                out.push_str("</tbody></table>");
                first_block = false;
                continue;
            }
        }
        // 5. Lists (supports nested indentation + GFM task checkboxes)
        if let Some((base_indent, base_kind, _)) = parse_list_item(line) {
            let mut stack: Vec<(usize, ListKind)> = vec![(base_indent, base_kind)];
            out.push_str(if base_kind == ListKind::Ordered { "<ol>" } else { "<ul>" });
            let mut item_open = false;
            while i < lines.len() {
                let rl = lines[i].strip_suffix('\r').unwrap_or(lines[i]);
                if rl.trim().is_empty() {
                    if i + 1 < lines.len() && parse_list_item(lines[i + 1]).is_some() {
                        i += 1;
                        continue;
                    }
                    break;
                }
                if let Some((ind, kind, content)) = parse_list_item(rl) {
                    if ind > stack.last().unwrap().0 {
                        out.push_str(if kind == ListKind::Ordered { "<ol>" } else { "<ul>" });
                        stack.push((ind, kind));
                    } else {
                        if item_open {
                            out.push_str("</li>");
                        }
                        while stack.len() > 1 && ind < stack.last().unwrap().0 {
                            let (_, popped) = stack.pop().unwrap();
                            out.push_str(if popped == ListKind::Ordered { "</ol></li>" } else { "</ul></li>" });
                        }
                        if stack.last().unwrap().1 != kind {
                            let (_, popped) = stack.pop().unwrap();
                            out.push_str(if popped == ListKind::Ordered { "</ol>" } else { "</ul>" });
                            out.push_str(if kind == ListKind::Ordered { "<ol>" } else { "<ul>" });
                            stack.push((ind, kind));
                        }
                    }
                    out.push_str("<li>");
                    let body = if let Some(rest) = content.strip_prefix("[x] ").or_else(|| content.strip_prefix("[X] ")) {
                        out.push_str("☑ ");
                        rest
                    } else if let Some(rest) = content.strip_prefix("[ ] ") {
                        out.push_str("☐ ");
                        rest
                    } else {
                        content
                    };
                    render_inline(out, body, style, false);
                    item_open = true;
                    i += 1;
                } else if !is_block_start(lines, i) && item_open {
                    out.push(' ');
                    render_inline(out, rl.trim(), style, false);
                    i += 1;
                } else {
                    break;
                }
            }
            if item_open {
                out.push_str("</li>");
            }
            while let Some((_, popped)) = stack.pop() {
                out.push_str(if popped == ListKind::Ordered { "</ol>" } else { "</ul>" });
                if !stack.is_empty() {
                    out.push_str("</li>");
                }
            }
            first_block = false;
            continue;
        }
        // 6. Regular paragraph
        let mut para: Vec<&str> = Vec::new();
        while i < lines.len() {
            let rl = lines[i].strip_suffix('\r').unwrap_or(lines[i]);
            if !para.is_empty() && is_block_start(lines, i) {
                break;
            }
            para.push(rl);
            i += 1;
        }
        let top_m = if first_block { 0 } else { 6 };
        out.push_str(&format!(
            "<p style=\"margin-top:{}px; margin-bottom:6px;\">",
            top_m
        ));
        for (pi, pl) in para.iter().enumerate() {
            if pi > 0 {
                // Two trailing spaces or trailing backslash = hard break, else soft space
                let prev = para[pi - 1];
                if prev.ends_with("  ") || prev.ends_with('\\') {
                    out.push_str("<br/>");
                } else {
                    out.push(' ');
                }
            }
            let clean = pl.strip_suffix('\\').unwrap_or(pl).trim_end();
            render_inline(out, clean, style, false);
        }
        out.push_str("</p>");
        first_block = false;
    }
}

/// Compile a Markdown prose block directly into clean Qt RichText HTML in native Rust.
pub fn render_markdown_html(text: &str, dark: bool, base_px: u32) -> String {
    let code_px = ((base_px.max(10) as f32) * 0.92).round().max(9.0) as u32;
    let style = HtmlStyle {
        code_px,
        border_hex: if dark { "#363d39" } else { "#d8dfe9" },
    };
    let lines: Vec<&str> = text.split('\n').collect();
    let mut out = String::with_capacity(text.len() + text.len() / 2 + 192);
    out.push_str("<html><head><style>p, li { white-space: pre-wrap; }</style></head><body>");
    render_blocks_html(&mut out, &lines, style, 0);
    out.push_str("</body></html>");
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mermaid_requires_a_matching_closing_fence() {
        let open = "~~~~Mermaid\nflowchart LR\nA-->B\n~~~";
        assert!(split_blocks_json(open, true, false).contains("\"incomplete\":true"));
        assert!(!split_blocks_json(&format!("{open}~"), true, false).contains("incomplete"));
        assert!(!split_blocks_json("~~~python\nx", true, false).contains("incomplete"));
    }

    #[test]
    fn nested_fenced_blocks_strip_prefix_and_preserve_indent() {
        let md = "- Step 1:\n    ```python\n    x = 1\n    print(x)\n    ```\n> Quote:\n> ```diff\n> -old\n> +new\n> ```\n";
        let blocks = split_blocks(md, true, false);
        let code: Vec<&Block> = blocks.iter().filter(|b| b.code).collect();
        assert_eq!(code.len(), 2);
        assert_eq!(code[0].language, "python");
        assert_eq!(code[0].text, "x = 1\nprint(x)");
        assert!(code[0].indent > 0);
        assert_eq!(code[1].language, "diff");
        assert_eq!(code[1].text, "-old\n+new");
        assert!(code[1].indent > 0);
    }

    #[test]
    fn code_path_validation_rejects_versions_and_urls() {
        assert!(is_code_path("app/qml/Main.qml:946"));
        assert!(is_code_path("tests/test_text_spacing.py#L10-L20"));
        assert!(is_code_path("README.md"));
        assert!(!is_code_path("0.9.0"));
        assert!(!is_code_path("127.0.0.1"));
        assert!(!is_code_path("https://example.com/a.py"));
        assert!(!is_code_path("deepseek-v4-flash"));
    }

    #[test]
    fn diff_line_classifier_skips_file_headers() {
        let diff = "--- a/foo.py\n+++ b/foo.py\n@@ -1,2 +1,2 @@\n-old\n+new\n ctx";
        let lines = classify_diff_lines(diff);
        assert_eq!(
            lines.iter().map(|d| (d.line, d.kind)).collect::<Vec<_>>(),
            vec![(2, 3), (3, 2), (4, 1)]
        );
    }

    #[test]
    fn html_compiler_renders_table_quote_heading_and_code() {
        let md = "## 你的 `main` 情况\n\n> [!NOTE]\n> Check `app/main.py:12`.\n\n---\n\n| A | B |\n|:---|---:|\n| `x` | **1** |\n";
        let html = render_markdown_html(md, false, 13);
        assert!(html.contains("<h2 "));
        assert!(html.contains("<code "));
        assert!(html.contains("<blockquote>"));
        assert!(html.contains("<hr/>"));
        assert!(html.contains("<table "));
        assert!(html.contains("<th align=\"right\""));
        assert!(html.contains("<b>1</b>"));
    }

    #[test]
    fn html_compiler_preserves_both_formula_image_formats() {
        let md = "Inline \u{200a}<img src=\"data:image/png;umath=abc123;base64,AAAA\" width=\"20\" height=\"12\" align=\"middle\" /><!-- --> and <img src=\"image://umath/def456\" width=\"30\" height=\"18\" align=\"middle\" /><!-- --> and <img src=\"https://evil.example/x.png\" />";
        let html = render_markdown_html(md, false, 13);
        assert!(html.contains("<img src=\"data:image/png;umath=abc123;base64,AAAA\""));
        assert!(html.contains("<img src=\"image://umath/def456\""));
        assert!(!html.contains("<img src=\"https://evil.example/x.png\""));
        assert!(html.contains("&lt;img src=&quot;https://evil.example/x.png&quot; /&gt;"));
    }
}
