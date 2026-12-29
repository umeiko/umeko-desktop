//! Fast, single-pass multi-language syntax tokenizer emitting Qt UTF-16 per-line spans.
//!
//! Token group IDs match `app/syntax_highlight.py`:
//!   0 = keyword
//!   1 = string
//!   2 = comment
//!   3 = number
//!   4 = name (function / builtin)
//!   5 = type (class / type / decorator)
//!   6 = operator
//!   7 = deleted
//!   8 = inserted

pub const GROUP_KEYWORD: u8 = 0;
pub const GROUP_STRING: u8 = 1;
pub const GROUP_COMMENT: u8 = 2;
pub const GROUP_NUMBER: u8 = 3;
pub const GROUP_NAME: u8 = 4;
pub const GROUP_TYPE: u8 = 5;
pub const GROUP_OPERATOR: u8 = 6;
pub const GROUP_DELETED: u8 = 7;
pub const GROUP_INSERTED: u8 = 8;

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct HighlightSpan {
    pub line: u32,
    pub start: u32,
    pub length: u32,
    pub group: u8,
    pub _pad: [u8; 3],
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Language {
    Python,
    JavaScript,
    TypeScript,
    Json,
    Yaml,
    Bash,
    PowerShell,
    C,
    Cpp,
    CSharp,
    Java,
    Go,
    Rust,
    Sql,
    Html,
    Xml,
    Css,
    Diff,
}

impl Language {
    pub fn from_name(name: &str) -> Option<Self> {
        match name {
            "python" => Some(Self::Python),
            "javascript" => Some(Self::JavaScript),
            "typescript" => Some(Self::TypeScript),
            "json" => Some(Self::Json),
            "yaml" => Some(Self::Yaml),
            "bash" => Some(Self::Bash),
            "powershell" => Some(Self::PowerShell),
            "c" => Some(Self::C),
            "cpp" => Some(Self::Cpp),
            "csharp" => Some(Self::CSharp),
            "java" => Some(Self::Java),
            "go" => Some(Self::Go),
            "rust" => Some(Self::Rust),
            "sql" => Some(Self::Sql),
            "html" => Some(Self::Html),
            "xml" => Some(Self::Xml),
            "css" => Some(Self::Css),
            "diff" => Some(Self::Diff),
            _ => None,
        }
    }
}

struct Emitter<'a> {
    src: &'a str,
    byte_pos: usize,
    line: u32,
    col_utf16: u32,
    first_line: u32,
    spans: Vec<HighlightSpan>,
    max_spans: usize,
    overflow: bool,
}

impl<'a> Emitter<'a> {
    fn new(src: &'a str, max_spans: usize, first_line: u32) -> Self {
        let cap = (src.len() / 12).min(max_spans.min(4096));
        Self {
            src,
            byte_pos: 0,
            line: 0,
            col_utf16: 0,
            first_line,
            spans: Vec::with_capacity(cap),
            max_spans,
            overflow: false,
        }
    }

    #[inline]
    fn advance_to(&mut self, target: usize) {
        if target <= self.byte_pos {
            return;
        }
        let slice = &self.src[self.byte_pos..target];
        if slice.is_ascii() {
            for &b in slice.as_bytes() {
                if b == b'\n' {
                    self.line += 1;
                    self.col_utf16 = 0;
                } else {
                    self.col_utf16 += 1;
                }
            }
        } else {
            for ch in slice.chars() {
                if ch == '\n' {
                    self.line += 1;
                    self.col_utf16 = 0;
                } else {
                    self.col_utf16 += ch.len_utf16() as u32;
                }
            }
        }
        self.byte_pos = target;
    }

    fn emit(&mut self, start: usize, end: usize, group: u8) {
        if self.overflow || end <= start {
            return;
        }
        self.advance_to(start);
        let mut pos = start;
        let bytes = self.src.as_bytes();
        while pos < end {
            let mut seg_end = pos;
            while seg_end < end && bytes[seg_end] != b'\n' {
                seg_end += 1;
            }
            let mut vis_end = seg_end;
            if vis_end > pos && bytes[vis_end - 1] == b'\r' {
                vis_end -= 1;
            }
            let start_col = self.col_utf16;
            let start_line = self.line;
            if vis_end > pos {
                self.advance_to(vis_end);
                let len_utf16 = self.col_utf16 - start_col;
                if len_utf16 > 0 && start_line >= self.first_line {
                    if self.spans.len() >= self.max_spans {
                        self.overflow = true;
                        self.spans.clear();
                        return;
                    }
                    self.spans.push(HighlightSpan {
                        line: start_line,
                        start: start_col,
                        length: len_utf16,
                        group,
                        _pad: [0; 3],
                    });
                }
            }
            if seg_end < end {
                // Consume '\n' (and any '\r' before it).
                self.advance_to(seg_end + 1);
                pos = seg_end + 1;
            } else {
                self.advance_to(end);
                break;
            }
        }
    }
}

pub fn tokenize(src: &str, lang: Language, max_spans: usize, first_line: u32) -> (Vec<HighlightSpan>, bool) {
    if src.is_empty() || max_spans == 0 {
        return (Vec::new(), false);
    }
    let mut out = Emitter::new(src, max_spans, first_line);
    match lang {
        Language::Diff => lex_diff(src, &mut out),
        Language::Json => lex_json(src, &mut out),
        Language::Yaml => lex_yaml(src, &mut out),
        Language::Html | Language::Xml => lex_markup(src, &mut out),
        Language::Css => lex_css(src, &mut out),
        Language::Sql => lex_sql(src, &mut out),
        Language::Python => lex_code(src, lang, &mut out),
        Language::Bash | Language::PowerShell => lex_shell(src, lang, &mut out),
        _ => lex_code(src, lang, &mut out),
    }
    if out.overflow {
        (Vec::new(), true)
    } else {
        (out.spans, false)
    }
}

#[inline]
fn is_ident_start(b: u8) -> bool {
    b.is_ascii_alphabetic() || b == b'_' || b >= 0x80
}

#[inline]
fn is_ident_cont(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_' || b >= 0x80
}

#[inline]
fn scan_ident(bytes: &[u8], mut i: usize) -> usize {
    while i < bytes.len() && is_ident_cont(bytes[i]) {
        i += 1;
    }
    i
}

#[inline]
fn scan_quoted(bytes: &[u8], i: usize, quote: u8, allow_multiline: bool, allow_escape: bool) -> usize {
    let mut j = i + 1;
    while j < bytes.len() {
        let b = bytes[j];
        if allow_escape && b == b'\\' && j + 1 < bytes.len() {
            j += 2;
            continue;
        }
        if b == quote {
            return j + 1;
        }
        if !allow_multiline && b == b'\n' {
            return j;
        }
        j += 1;
    }
    bytes.len()
}

#[inline]
fn scan_triple_quoted(bytes: &[u8], i: usize, quote: u8) -> usize {
    let mut j = i + 3;
    while j < bytes.len() {
        if bytes[j] == b'\\' && j + 1 < bytes.len() {
            j += 2;
            continue;
        }
        if j + 2 < bytes.len() && bytes[j] == quote && bytes[j + 1] == quote && bytes[j + 2] == quote {
            return j + 3;
        }
        j += 1;
    }
    bytes.len()
}

#[inline]
fn scan_number(bytes: &[u8], i: usize) -> usize {
    let n = bytes.len();
    let mut j = i;
    if j + 1 < n && bytes[j] == b'0' {
        match bytes[j + 1] {
            b'x' | b'X' => {
                j += 2;
                while j < n && (bytes[j].is_ascii_hexdigit() || bytes[j] == b'_') {
                    j += 1;
                }
                while j < n && bytes[j].is_ascii_alphanumeric() {
                    j += 1;
                }
                return j;
            }
            b'b' | b'B' => {
                j += 2;
                while j < n && (bytes[j] == b'0' || bytes[j] == b'1' || bytes[j] == b'_') {
                    j += 1;
                }
                while j < n && bytes[j].is_ascii_alphanumeric() {
                    j += 1;
                }
                return j;
            }
            b'o' | b'O' => {
                j += 2;
                while j < n && ((b'0'..=b'7').contains(&bytes[j]) || bytes[j] == b'_') {
                    j += 1;
                }
                while j < n && bytes[j].is_ascii_alphanumeric() {
                    j += 1;
                }
                return j;
            }
            _ => {}
        }
    }
    while j < n && (bytes[j].is_ascii_digit() || bytes[j] == b'_') {
        j += 1;
    }
    if j + 1 < n && bytes[j] == b'.' && bytes[j + 1].is_ascii_digit() {
        j += 1;
        while j < n && (bytes[j].is_ascii_digit() || bytes[j] == b'_') {
            j += 1;
        }
    }
    if j < n && (bytes[j] == b'e' || bytes[j] == b'E') {
        let save = j;
        j += 1;
        if j < n && (bytes[j] == b'+' || bytes[j] == b'-') {
            j += 1;
        }
        if j < n && bytes[j].is_ascii_digit() {
            while j < n && (bytes[j].is_ascii_digit() || bytes[j] == b'_') {
                j += 1;
            }
        } else {
            j = save;
        }
    }
    // Numeric suffixes like 10u32, 3.14f64, 42ULL, 10n
    while j < n && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'_') {
        j += 1;
    }
    j
}

#[inline]
fn line_end(bytes: &[u8], mut i: usize) -> usize {
    while i < bytes.len() && bytes[i] != b'\n' {
        i += 1;
    }
    i
}

#[inline]
fn is_operator_byte(b: u8) -> bool {
    matches!(
        b,
        b'+' | b'-' | b'*' | b'/' | b'%' | b'=' | b'!' | b'<' | b'>' | b'&' | b'|' | b'^' | b'~' | b'?'
    )
}

fn lex_diff(src: &str, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let mut i = 0;
    while i < bytes.len() && !out.overflow {
        let end = line_end(bytes, i);
        let line = &bytes[i..end];
        if line.starts_with(b"@@") {
            out.emit(i, end, GROUP_KEYWORD);
        } else if line.starts_with(b"+++") || line.starts_with(b"---") || line.starts_with(b"diff ") || line.starts_with(b"index ") {
            out.emit(i, end, GROUP_COMMENT);
        } else if line.starts_with(b"+") {
            out.emit(i, end, GROUP_INSERTED);
        } else if line.starts_with(b"-") {
            out.emit(i, end, GROUP_DELETED);
        }
        i = if end < bytes.len() { end + 1 } else { end };
    }
}

fn lex_json(src: &str, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    while i < n && !out.overflow {
        let b = bytes[i];
        if b == b'"' {
            let end = scan_quoted(bytes, i, b'"', false, true);
            // Peek ahead skipping whitespace for ':' to distinguish object keys from string values.
            let mut k = end;
            while k < n && matches!(bytes[k], b' ' | b'\t' | b'\r' | b'\n') {
                k += 1;
            }
            let group = if k < n && bytes[k] == b':' { GROUP_NAME } else { GROUP_STRING };
            out.emit(i, end, group);
            i = end;
        } else if b == b'/' && i + 1 < n && bytes[i + 1] == b'/' {
            let end = line_end(bytes, i);
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b == b'/' && i + 1 < n && bytes[i + 1] == b'*' {
            let mut j = i + 2;
            while j + 1 < n && !(bytes[j] == b'*' && bytes[j + 1] == b'/') {
                j += 1;
            }
            let end = if j + 1 < n { j + 2 } else { n };
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b.is_ascii_digit() || (b == b'-' && i + 1 < n && bytes[i + 1].is_ascii_digit()) {
            let start = i;
            let end = scan_number(bytes, if b == b'-' { i + 1 } else { i });
            out.emit(start, end, GROUP_NUMBER);
            i = end;
        } else if b.is_ascii_alphabetic() {
            let end = scan_ident(bytes, i);
            let word = &src[i..end];
            if matches!(word, "true" | "false" | "null") {
                out.emit(i, end, GROUP_KEYWORD);
            }
            i = end;
        } else {
            i += 1;
        }
    }
}

fn lex_yaml(src: &str, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    while i < n && !out.overflow {
        let end = line_end(bytes, i);
        let mut p = i;
        while p < end && (bytes[p] == b' ' || bytes[p] == b'\t') {
            p += 1;
        }
        if p < end {
            if bytes[p] == b'#' {
                out.emit(p, end, GROUP_COMMENT);
            } else if &bytes[p..end] == b"---" || &bytes[p..end] == b"..." {
                out.emit(p, end, GROUP_OPERATOR);
            } else {
                // Skip leading list item '- '
                if bytes[p] == b'-' && (p + 1 == end || bytes[p + 1] == b' ') {
                    out.emit(p, p + 1, GROUP_OPERATOR);
                    p += 1;
                    while p < end && bytes[p] == b' ' {
                        p += 1;
                    }
                }
                // Check for key: value on this line
                let mut colon = None;
                let mut k = p;
                if k < end && bytes[k] != b'"' && bytes[k] != b'\'' {
                    while k < end {
                        if bytes[k] == b':' && (k + 1 == end || bytes[k + 1] == b' ' || bytes[k + 1] == b'\r') {
                            colon = Some(k);
                            break;
                        }
                        if bytes[k] == b'#' && k > p && bytes[k - 1] == b' ' {
                            break;
                        }
                        k += 1;
                    }
                }
                if let Some(cpos) = colon {
                    if cpos > p {
                        out.emit(p, cpos, GROUP_NAME);
                    }
                    p = cpos + 1;
                }
                // Scan remainder of line for strings, comments, booleans, numbers
                while p < end && !out.overflow {
                    let b = bytes[p];
                    if b == b'#' && (p == i || bytes[p - 1] == b' ' || bytes[p - 1] == b'\t') {
                        out.emit(p, end, GROUP_COMMENT);
                        break;
                    } else if b == b'"' || b == b'\'' {
                        let se = scan_quoted(&bytes[..end], p, b, false, b == b'"');
                        out.emit(p, se, GROUP_STRING);
                        p = se;
                    } else if b.is_ascii_digit() || (b == b'-' && p + 1 < end && bytes[p + 1].is_ascii_digit()) {
                        let ne = scan_number(&bytes[..end], if b == b'-' { p + 1 } else { p });
                        if ne == end || matches!(bytes[ne], b' ' | b'\t' | b',' | b']' | b'}' | b'\r') {
                            out.emit(p, ne, GROUP_NUMBER);
                            p = ne;
                        } else {
                            p += 1;
                        }
                    } else if b.is_ascii_alphabetic() {
                        let we = scan_ident(&bytes[..end], p);
                        let word = &src[p..we];
                        if matches!(
                            word,
                            "true" | "false" | "null" | "yes" | "no" | "on" | "off" | "True" | "False" | "Null" | "~"
                        ) && (we == end || matches!(bytes[we], b' ' | b'\t' | b',' | b']' | b'}' | b'\r'))
                        {
                            out.emit(p, we, GROUP_KEYWORD);
                        }
                        p = we;
                    } else {
                        p += 1;
                    }
                }
            }
        }
        i = if end < n { end + 1 } else { end };
    }
}

fn lex_markup(src: &str, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    while i < n && !out.overflow {
        if bytes[i] == b'<' {
            if bytes[i..].starts_with(b"<!--") {
                let mut j = i + 4;
                while j + 2 < n && &bytes[j..j + 3] != b"-->" {
                    j += 1;
                }
                let end = if j + 2 < n { j + 3 } else { n };
                out.emit(i, end, GROUP_COMMENT);
                i = end;
                continue;
            }
            // Tag open: `<`, `</`, `<!`, `<?`
            let mut j = i + 1;
            if j < n && matches!(bytes[j], b'/' | b'!' | b'?') {
                j += 1;
            }
            let tag_start = j;
            while j < n && (bytes[j].is_ascii_alphanumeric() || matches!(bytes[j], b'-' | b'_' | b':')) {
                j += 1;
            }
            if j > tag_start {
                out.emit(tag_start, j, GROUP_KEYWORD);
            }
            // Attributes until '>'
            while j < n && bytes[j] != b'>' && !out.overflow {
                let b = bytes[j];
                if b == b'"' || b == b'\'' {
                    let se = scan_quoted(bytes, j, b, true, false);
                    out.emit(j, se, GROUP_STRING);
                    j = se;
                } else if b.is_ascii_alphabetic() || b == b'_' || b == b':' {
                    let ae = {
                        let mut k = j;
                        while k < n && (bytes[k].is_ascii_alphanumeric() || matches!(bytes[k], b'-' | b'_' | b':')) {
                            k += 1;
                        }
                        k
                    };
                    out.emit(j, ae, GROUP_NAME);
                    j = ae;
                } else {
                    j += 1;
                }
            }
            i = if j < n { j + 1 } else { n };
        } else if bytes[i] == b'&' {
            let mut j = i + 1;
            while j < n && j - i < 16 && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'#') {
                j += 1;
            }
            if j < n && bytes[j] == b';' && j > i + 1 {
                out.emit(i, j + 1, GROUP_NUMBER);
                i = j + 1;
            } else {
                i += 1;
            }
        } else {
            i += 1;
        }
    }
}

fn lex_css(src: &str, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    let mut in_block = false;
    while i < n && !out.overflow {
        let b = bytes[i];
        if b == b'/' && i + 1 < n && bytes[i + 1] == b'*' {
            let mut j = i + 2;
            while j + 1 < n && !(bytes[j] == b'*' && bytes[j + 1] == b'/') {
                j += 1;
            }
            let end = if j + 1 < n { j + 2 } else { n };
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b == b'"' || b == b'\'' {
            let end = scan_quoted(bytes, i, b, false, true);
            out.emit(i, end, GROUP_STRING);
            i = end;
        } else if b == b'{' {
            in_block = true;
            i += 1;
        } else if b == b'}' {
            in_block = false;
            i += 1;
        } else if b == b'@' && i + 1 < n && bytes[i + 1].is_ascii_alphabetic() {
            let mut j = i + 1;
            while j < n && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'-') {
                j += 1;
            }
            out.emit(i, j, GROUP_KEYWORD);
            i = j;
        } else if b == b'#' && i + 1 < n && (bytes[i + 1].is_ascii_alphanumeric() || bytes[i + 1] == b'-') {
            let mut j = i + 1;
            while j < n && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'-' || bytes[j] == b'_') {
                j += 1;
            }
            out.emit(i, j, if in_block { GROUP_NUMBER } else { GROUP_TYPE });
            i = j;
        } else if b == b'.' && !in_block && i + 1 < n && (bytes[i + 1].is_ascii_alphabetic() || bytes[i + 1] == b'-' || bytes[i + 1] == b'_') {
            let mut j = i + 1;
            while j < n && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'-' || bytes[j] == b'_') {
                j += 1;
            }
            out.emit(i, j, GROUP_TYPE);
            i = j;
        } else if b.is_ascii_digit() {
            let mut j = scan_number(bytes, i);
            if j < n && bytes[j] == b'%' {
                j += 1;
            }
            out.emit(i, j, GROUP_NUMBER);
            i = j;
        } else if b.is_ascii_alphabetic() || b == b'-' {
            let mut j = i + 1;
            while j < n && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'-' || bytes[j] == b'_') {
                j += 1;
            }
            let mut k = j;
            while k < n && (bytes[k] == b' ' || bytes[k] == b'\t') {
                k += 1;
            }
            if in_block && k < n && bytes[k] == b':' {
                out.emit(i, j, GROUP_NAME);
            } else if !in_block {
                out.emit(i, j, GROUP_KEYWORD);
            }
            i = j;
        } else {
            i += 1;
        }
    }
}

fn lex_sql(src: &str, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    while i < n && !out.overflow {
        let b = bytes[i];
        if b == b'-' && i + 1 < n && bytes[i + 1] == b'-' {
            let end = line_end(bytes, i);
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b == b'/' && i + 1 < n && bytes[i + 1] == b'*' {
            let mut j = i + 2;
            while j + 1 < n && !(bytes[j] == b'*' && bytes[j + 1] == b'/') {
                j += 1;
            }
            let end = if j + 1 < n { j + 2 } else { n };
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b == b'\'' || b == b'"' {
            let mut j = i + 1;
            while j < n {
                if bytes[j] == b {
                    if j + 1 < n && bytes[j + 1] == b {
                        j += 2;
                        continue;
                    }
                    j += 1;
                    break;
                }
                j += 1;
            }
            out.emit(i, j, GROUP_STRING);
            i = j;
        } else if b.is_ascii_digit() {
            let end = scan_number(bytes, i);
            out.emit(i, end, GROUP_NUMBER);
            i = end;
        } else if is_ident_start(b) {
            let end = scan_ident(bytes, i);
            let word = &src[i..end];
            if is_sql_keyword(word) {
                out.emit(i, end, GROUP_KEYWORD);
            } else if is_sql_type(word) {
                out.emit(i, end, GROUP_TYPE);
            } else if is_sql_builtin(word) {
                out.emit(i, end, GROUP_NAME);
            }
            i = end;
        } else if is_operator_byte(b) {
            let mut j = i + 1;
            while j < n && is_operator_byte(bytes[j]) {
                j += 1;
            }
            out.emit(i, j, GROUP_OPERATOR);
            i = j;
        } else {
            i += 1;
        }
    }
}

fn lex_shell(src: &str, lang: Language, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    while i < n && !out.overflow {
        let b = bytes[i];
        if lang == Language::PowerShell && b == b'<' && i + 1 < n && bytes[i + 1] == b'#' {
            let mut j = i + 2;
            while j + 1 < n && !(bytes[j] == b'#' && bytes[j + 1] == b'>') {
                j += 1;
            }
            let end = if j + 1 < n { j + 2 } else { n };
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b == b'#' && (i == 0 || matches!(bytes[i - 1], b' ' | b'\t' | b'\n' | b'\r' | b';' | b'(' | b'|' | b'&')) {
            let end = line_end(bytes, i);
            out.emit(i, end, GROUP_COMMENT);
            i = end;
        } else if b == b'\'' || b == b'"' {
            let esc = if lang == Language::PowerShell { b == b'"' } else { b == b'"' };
            let end = scan_quoted(bytes, i, b, true, esc);
            out.emit(i, end, GROUP_STRING);
            i = end;
        } else if b == b'$' {
            let mut j = i + 1;
            if j < n && bytes[j] == b'{' {
                while j < n && bytes[j] != b'}' && bytes[j] != b'\n' {
                    j += 1;
                }
                if j < n && bytes[j] == b'}' {
                    j += 1;
                }
            } else {
                while j < n && (bytes[j].is_ascii_alphanumeric() || bytes[j] == b'_' || bytes[j] == b':') {
                    j += 1;
                }
            }
            if j > i + 1 {
                out.emit(i, j, GROUP_NAME);
                i = j;
            } else {
                i += 1;
            }
        } else if b.is_ascii_digit() && (i == 0 || !is_ident_cont(bytes[i - 1])) {
            let end = scan_number(bytes, i);
            out.emit(i, end, GROUP_NUMBER);
            i = end;
        } else if is_ident_start(b) {
            let end = scan_ident(bytes, i);
            let word = &src[i..end];
            if is_shell_keyword(lang, word) {
                out.emit(i, end, GROUP_KEYWORD);
            } else if is_shell_builtin(lang, word) {
                out.emit(i, end, GROUP_NAME);
            }
            i = end;
        } else if is_operator_byte(b) {
            let mut j = i + 1;
            while j < n && is_operator_byte(bytes[j]) {
                j += 1;
            }
            out.emit(i, j, GROUP_OPERATOR);
            i = j;
        } else {
            i += 1;
        }
    }
}

fn lex_code(src: &str, lang: Language, out: &mut Emitter) {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut i = 0;
    // Context hint from previous keyword: 1 = expect fn name, 2 = expect type/class name
    let mut expect_kind: u8 = 0;

    while i < n && !out.overflow {
        let b = bytes[i];

        // Whitespace
        if matches!(b, b' ' | b'\t' | b'\r' | b'\n') {
            if b == b'\n' && lang == Language::Python {
                expect_kind = 0;
            }
            i += 1;
            continue;
        }

        // Line comments
        if lang == Language::Python && b == b'#' {
            let end = line_end(bytes, i);
            out.emit(i, end, GROUP_COMMENT);
            i = end;
            continue;
        }
        if lang != Language::Python && b == b'/' && i + 1 < n && bytes[i + 1] == b'/' {
            let end = line_end(bytes, i);
            out.emit(i, end, GROUP_COMMENT);
            i = end;
            continue;
        }
        // Block comments (nested for Rust)
        if lang != Language::Python && b == b'/' && i + 1 < n && bytes[i + 1] == b'*' {
            let mut j = i + 2;
            let mut depth = 1usize;
            while j + 1 < n && depth > 0 {
                if lang == Language::Rust && bytes[j] == b'/' && bytes[j + 1] == b'*' {
                    depth += 1;
                    j += 2;
                } else if bytes[j] == b'*' && bytes[j + 1] == b'/' {
                    depth -= 1;
                    j += 2;
                } else {
                    j += 1;
                }
            }
            let end = if depth == 0 { j } else { n };
            out.emit(i, end, GROUP_COMMENT);
            i = end;
            continue;
        }

        // C/C++ preprocessor directives at start of line
        if matches!(lang, Language::C | Language::Cpp) && b == b'#' {
            let mut j = i + 1;
            while j < n && (bytes[j] == b' ' || bytes[j] == b'\t') {
                j += 1;
            }
            let kw_end = scan_ident(bytes, j);
            out.emit(i, kw_end, GROUP_KEYWORD);
            i = kw_end;
            expect_kind = 0;
            continue;
        }

        // Rust attributes `#[...]` / `#![...]`
        if lang == Language::Rust && b == b'#' && ((i + 1 < n && bytes[i + 1] == b'[') || (i + 2 < n && bytes[i + 1] == b'!' && bytes[i + 2] == b'[')) {
            let mut j = i + 1;
            let mut depth = 0usize;
            while j < n {
                if bytes[j] == b'[' {
                    depth += 1;
                } else if bytes[j] == b']' {
                    depth = depth.saturating_sub(1);
                    if depth == 0 {
                        j += 1;
                        break;
                    }
                } else if bytes[j] == b'\n' {
                    break;
                }
                j += 1;
            }
            out.emit(i, j, GROUP_TYPE);
            i = j;
            continue;
        }

        // Decorators / annotations: `@name`
        if matches!(lang, Language::Python | Language::Java | Language::TypeScript | Language::JavaScript)
            && b == b'@'
            && i + 1 < n
            && is_ident_start(bytes[i + 1])
        {
            let mut j = scan_ident(bytes, i + 1);
            while j + 1 < n && bytes[j] == b'.' && is_ident_start(bytes[j + 1]) {
                j = scan_ident(bytes, j + 1);
            }
            out.emit(i, j, GROUP_TYPE);
            i = j;
            expect_kind = 0;
            continue;
        }

        // Python string prefixes: r"...", f"...", b"...", rf"""..."""
        if lang == Language::Python && matches!(b, b'r' | b'R' | b'f' | b'F' | b'b' | b'B' | b'u' | b'U') {
            let mut q = i + 1;
            if q < n && matches!(bytes[q], b'r' | b'R' | b'f' | b'F' | b'b' | b'B') {
                q += 1;
            }
            if q < n && (bytes[q] == b'"' || bytes[q] == b'\'') {
                let quote = bytes[q];
                let end = if q + 2 < n && bytes[q + 1] == quote && bytes[q + 2] == quote {
                    scan_triple_quoted(bytes, q, quote)
                } else {
                    scan_quoted(bytes, q, quote, false, true)
                };
                out.emit(i, end, GROUP_STRING);
                i = end;
                expect_kind = 0;
                continue;
            }
        }

        // Rust raw string literals: r"...", r#"..."#, br#"..."#
        if lang == Language::Rust && (b == b'r' || (b == b'b' && i + 1 < n && bytes[i + 1] == b'r')) {
            let mut q = if b == b'b' { i + 2 } else { i + 1 };
            let mut hashes = 0usize;
            while q < n && bytes[q] == b'#' {
                hashes += 1;
                q += 1;
            }
            if q < n && bytes[q] == b'"' {
                let mut j = q + 1;
                let mut found = n;
                while j < n {
                    if bytes[j] == b'"' {
                        let mut h = 0;
                        while h < hashes && j + 1 + h < n && bytes[j + 1 + h] == b'#' {
                            h += 1;
                        }
                        if h == hashes {
                            found = j + 1 + hashes;
                            break;
                        }
                    }
                    j += 1;
                }
                out.emit(i, found, GROUP_STRING);
                i = found;
                expect_kind = 0;
                continue;
            }
        }

        // Triple-quoted strings in Python
        if lang == Language::Python
            && (b == b'"' || b == b'\'')
            && i + 2 < n
            && bytes[i + 1] == b
            && bytes[i + 2] == b
        {
            let end = scan_triple_quoted(bytes, i, b);
            out.emit(i, end, GROUP_STRING);
            i = end;
            expect_kind = 0;
            continue;
        }

        // Double-quoted strings / backtick template or raw strings
        if b == b'"' || (b == b'`' && matches!(lang, Language::JavaScript | Language::TypeScript | Language::Go)) {
            let multiline = b == b'`';
            let escape = !(lang == Language::Go && b == b'`');
            let end = scan_quoted(bytes, i, b, multiline, escape);
            out.emit(i, end, GROUP_STRING);
            i = end;
            expect_kind = 0;
            continue;
        }

        // Single-quoted strings / char literals (careful with Rust lifetimes `'a` / `'static`)
        if b == b'\'' {
            if lang == Language::Rust {
                if i + 2 < n && bytes[i + 1] == b'\\' {
                    let end = scan_quoted(bytes, i, b'\'', false, true);
                    out.emit(i, end, GROUP_STRING);
                    i = end;
                } else if i + 2 < n && bytes[i + 2] == b'\'' {
                    out.emit(i, i + 3, GROUP_STRING);
                    i += 3;
                } else if i + 1 < n && is_ident_start(bytes[i + 1]) {
                    let end = scan_ident(bytes, i + 1);
                    out.emit(i, end, GROUP_TYPE);
                    i = end;
                } else {
                    i += 1;
                }
            } else {
                let end = scan_quoted(bytes, i, b'\'', false, true);
                out.emit(i, end, GROUP_STRING);
                i = end;
            }
            expect_kind = 0;
            continue;
        }

        // Numbers
        if b.is_ascii_digit() || (b == b'.' && i + 1 < n && bytes[i + 1].is_ascii_digit()) {
            let end = scan_number(bytes, i);
            out.emit(i, end, GROUP_NUMBER);
            i = end;
            expect_kind = 0;
            continue;
        }

        // Identifiers, keywords, builtins, types, function names
        if is_ident_start(b) {
            let end = scan_ident(bytes, i);
            let word = &src[i..end];
            if expect_kind == 1 {
                out.emit(i, end, GROUP_NAME);
                expect_kind = 0;
            } else if expect_kind == 2 {
                out.emit(i, end, GROUP_TYPE);
                expect_kind = 0;
            } else if is_code_keyword(lang, word) {
                out.emit(i, end, GROUP_KEYWORD);
                expect_kind = match (lang, word) {
                    (Language::Python, "def")
                    | (Language::JavaScript | Language::TypeScript, "function")
                    | (Language::Rust, "fn")
                    | (Language::Go, "func") => 1,
                    (_, "class" | "struct" | "enum" | "interface" | "trait") => 2,
                    _ => 0,
                };
            } else if is_code_type(lang, word) {
                out.emit(i, end, GROUP_TYPE);
                expect_kind = 0;
            } else if is_code_builtin(lang, word) {
                out.emit(i, end, GROUP_NAME);
                expect_kind = 0;
            } else if end < n && bytes[end] == b'(' {
                out.emit(i, end, GROUP_NAME);
                expect_kind = 0;
            } else if lang == Language::Rust && end < n && bytes[end] == b'!' {
                out.emit(i, end + 1, GROUP_NAME);
                i = end + 1;
                expect_kind = 0;
                continue;
            } else {
                expect_kind = 0;
            }
            i = end;
            continue;
        }

        // Operators
        if is_operator_byte(b) {
            let mut j = i + 1;
            while j < n && is_operator_byte(bytes[j]) {
                // Stop before starting a comment
                if lang != Language::Python && bytes[j] == b'/' && j + 1 < n && (bytes[j + 1] == b'/' || bytes[j + 1] == b'*') {
                    break;
                }
                j += 1;
            }
            out.emit(i, j, GROUP_OPERATOR);
            i = j;
            expect_kind = 0;
            continue;
        }

        // Punctuation resets pending definition hint unless it's generic/whitespace
        if matches!(b, b';' | b'{' | b'}' | b')') {
            expect_kind = 0;
        }
        i += 1;
    }
}

fn is_code_keyword(lang: Language, w: &str) -> bool {
    match lang {
        Language::Python => matches!(
            w,
            "False" | "None" | "True" | "and" | "as" | "assert" | "async" | "await" | "break"
            | "class" | "continue" | "def" | "del" | "elif" | "else" | "except" | "finally"
            | "for" | "from" | "global" | "if" | "import" | "in" | "is" | "lambda" | "match"
            | "case" | "nonlocal" | "not" | "or" | "pass" | "raise" | "return" | "try" | "while"
            | "with" | "yield"
        ),
        Language::JavaScript => matches!(
            w,
            "async" | "await" | "break" | "case" | "catch" | "class" | "const" | "continue"
            | "debugger" | "default" | "delete" | "do" | "else" | "export" | "extends" | "false"
            | "finally" | "for" | "from" | "function" | "if" | "import" | "in" | "instanceof"
            | "let" | "new" | "null" | "of" | "return" | "static" | "super" | "switch" | "this"
            | "throw" | "true" | "try" | "typeof" | "undefined" | "var" | "void" | "while"
            | "with" | "yield"
        ),
        Language::TypeScript => matches!(
            w,
            "abstract" | "as" | "async" | "await" | "break" | "case" | "catch" | "class"
            | "const" | "continue" | "debugger" | "declare" | "default" | "delete" | "do"
            | "else" | "enum" | "export" | "extends" | "false" | "finally" | "for" | "from"
            | "function" | "if" | "implements" | "import" | "in" | "infer" | "instanceof"
            | "interface" | "is" | "keyof" | "let" | "namespace" | "new" | "null" | "of"
            | "override" | "private" | "protected" | "public" | "readonly" | "return" | "satisfies"
            | "static" | "super" | "switch" | "this" | "throw" | "true" | "try" | "type"
            | "typeof" | "undefined" | "var" | "void" | "while" | "yield"
        ),
        Language::Rust => matches!(
            w,
            "as" | "async" | "await" | "break" | "const" | "continue" | "crate" | "dyn" | "else"
            | "enum" | "extern" | "false" | "fn" | "for" | "if" | "impl" | "in" | "let" | "loop"
            | "match" | "mod" | "move" | "mut" | "pub" | "ref" | "return" | "self" | "Self"
            | "static" | "struct" | "super" | "trait" | "true" | "type" | "unsafe" | "use"
            | "where" | "while"
        ),
        Language::Go => matches!(
            w,
            "break" | "case" | "chan" | "const" | "continue" | "default" | "defer" | "else"
            | "fallthrough" | "false" | "for" | "func" | "go" | "goto" | "if" | "import"
            | "interface" | "iota" | "map" | "nil" | "package" | "range" | "return" | "select"
            | "struct" | "switch" | "true" | "type" | "var"
        ),
        Language::C => matches!(
            w,
            "auto" | "break" | "case" | "char" | "const" | "continue" | "default" | "do"
            | "double" | "else" | "enum" | "extern" | "float" | "for" | "goto" | "if" | "inline"
            | "int" | "long" | "register" | "restrict" | "return" | "short" | "signed" | "sizeof"
            | "static" | "struct" | "switch" | "typedef" | "union" | "unsigned" | "void"
            | "volatile" | "while" | "NULL" | "true" | "false" | "bool"
        ),
        Language::Cpp => matches!(
            w,
            "alignas" | "alignof" | "auto" | "bool" | "break" | "case" | "catch" | "char"
            | "class" | "co_await" | "co_return" | "co_yield" | "concept" | "const" | "consteval"
            | "constexpr" | "constinit" | "continue" | "decltype" | "default" | "delete" | "do"
            | "double" | "else" | "enum" | "explicit" | "export" | "extern" | "false" | "final"
            | "float" | "for" | "friend" | "goto" | "if" | "inline" | "int" | "long" | "mutable"
            | "namespace" | "new" | "noexcept" | "nullptr" | "operator" | "override" | "private"
            | "protected" | "public" | "requires" | "return" | "short" | "signed" | "sizeof"
            | "static" | "struct" | "switch" | "template" | "this" | "throw" | "true" | "try"
            | "typedef" | "typeid" | "typename" | "union" | "unsigned" | "using" | "virtual"
            | "void" | "volatile" | "while"
        ),
        Language::CSharp => matches!(
            w,
            "abstract" | "as" | "async" | "await" | "base" | "bool" | "break" | "byte" | "case"
            | "catch" | "char" | "checked" | "class" | "const" | "continue" | "decimal"
            | "default" | "delegate" | "do" | "double" | "else" | "enum" | "event" | "explicit"
            | "extern" | "false" | "finally" | "fixed" | "float" | "for" | "foreach" | "goto"
            | "if" | "implicit" | "in" | "int" | "interface" | "internal" | "is" | "lock"
            | "long" | "namespace" | "new" | "null" | "object" | "operator" | "out" | "override"
            | "params" | "partial" | "private" | "protected" | "public" | "readonly" | "record"
            | "ref" | "return" | "sbyte" | "sealed" | "short" | "sizeof" | "static" | "string"
            | "struct" | "switch" | "this" | "throw" | "true" | "try" | "typeof" | "uint"
            | "ulong" | "unchecked" | "unsafe" | "ushort" | "using" | "var" | "virtual" | "void"
            | "volatile" | "while" | "yield"
        ),
        Language::Java => matches!(
            w,
            "abstract" | "assert" | "boolean" | "break" | "byte" | "case" | "catch" | "char"
            | "class" | "const" | "continue" | "default" | "do" | "double" | "else" | "enum"
            | "extends" | "false" | "final" | "finally" | "float" | "for" | "if" | "implements"
            | "import" | "instanceof" | "int" | "interface" | "long" | "native" | "new" | "null"
            | "package" | "private" | "protected" | "public" | "record" | "return" | "sealed"
            | "short" | "static" | "super" | "switch" | "synchronized" | "this" | "throw"
            | "throws" | "transient" | "true" | "try" | "var" | "void" | "volatile" | "while"
            | "yield"
        ),
        _ => false,
    }
}

fn is_code_type(lang: Language, w: &str) -> bool {
    match lang {
        Language::Rust => matches!(
            w,
            "bool" | "char" | "str" | "u8" | "u16" | "u32" | "u64" | "u128" | "usize" | "i8"
            | "i16" | "i32" | "i64" | "i128" | "isize" | "f32" | "f64" | "String" | "Vec"
            | "Option" | "Result" | "Box" | "Arc" | "Rc" | "HashMap" | "HashSet" | "Path"
            | "PathBuf"
        ),
        Language::Go => matches!(
            w,
            "any" | "bool" | "byte" | "comparable" | "complex64" | "complex128" | "error"
            | "float32" | "float64" | "int" | "int8" | "int16" | "int32" | "int64" | "rune"
            | "string" | "uint" | "uint8" | "uint16" | "uint32" | "uint64" | "uintptr"
        ),
        Language::TypeScript => matches!(
            w,
            "any" | "boolean" | "never" | "number" | "object" | "string" | "symbol" | "unknown"
            | "bigint" | "Promise" | "Array" | "Record" | "Map" | "Set"
        ),
        Language::C | Language::Cpp => matches!(
            w,
            "size_t" | "ssize_t" | "int8_t" | "int16_t" | "int32_t" | "int64_t" | "uint8_t"
            | "uint16_t" | "uint32_t" | "uint64_t" | "string" | "vector" | "map" | "unique_ptr"
            | "shared_ptr" | "optional" | "span"
        ),
        Language::Java | Language::CSharp => matches!(
            w,
            "String" | "Object" | "List" | "Map" | "Set" | "Integer" | "Long" | "Boolean"
            | "Double" | "Task" | "Dictionary" | "IEnumerable"
        ),
        _ => false,
    }
}

fn is_code_builtin(lang: Language, w: &str) -> bool {
    match lang {
        Language::Python => matches!(
            w,
            "abs" | "all" | "any" | "bool" | "bytes" | "chr" | "dict" | "dir" | "enumerate"
            | "filter" | "float" | "format" | "getattr" | "hasattr" | "hash" | "id" | "input"
            | "int" | "isinstance" | "issubclass" | "iter" | "len" | "list" | "map" | "max"
            | "min" | "next" | "object" | "open" | "ord" | "pow" | "print" | "property" | "range"
            | "repr" | "reversed" | "round" | "self" | "set" | "setattr" | "slice" | "sorted"
            | "staticmethod" | "classmethod" | "str" | "sum" | "super" | "tuple" | "type" | "zip"
            | "Exception" | "ValueError" | "TypeError" | "KeyError" | "RuntimeError" | "OSError"
        ),
        Language::JavaScript | Language::TypeScript => matches!(
            w,
            "console" | "Math" | "JSON" | "Object" | "Array" | "String" | "Number" | "Boolean"
            | "Date" | "RegExp" | "Error" | "Promise" | "Map" | "Set" | "parseInt" | "parseFloat"
            | "setTimeout" | "setInterval" | "fetch" | "require"
        ),
        Language::Rust => matches!(w, "Some" | "None" | "Ok" | "Err"),
        Language::Go => matches!(
            w,
            "append" | "cap" | "clear" | "close" | "copy" | "delete" | "len" | "make" | "max"
            | "min" | "new" | "panic" | "print" | "println" | "recover"
        ),
        _ => false,
    }
}

fn is_shell_keyword(lang: Language, w: &str) -> bool {
    match lang {
        Language::Bash => matches!(
            w,
            "if" | "then" | "else" | "elif" | "fi" | "for" | "in" | "do" | "done" | "while"
            | "until" | "case" | "esac" | "function" | "select" | "return" | "local" | "export"
            | "readonly" | "unset" | "shift" | "break" | "continue"
        ),
        Language::PowerShell => {
            let lower = w.to_ascii_lowercase();
            matches!(
                lower.as_str(),
                "if" | "else" | "elseif" | "switch" | "for" | "foreach" | "while" | "do" | "until"
                | "function" | "param" | "return" | "try" | "catch" | "finally" | "throw" | "break"
                | "continue" | "begin" | "process" | "end" | "class" | "enum" | "using" | "trap"
            )
        }
        _ => false,
    }
}

fn is_shell_builtin(lang: Language, w: &str) -> bool {
    match lang {
        Language::Bash => matches!(
            w,
            "echo" | "printf" | "cd" | "pwd" | "read" | "test" | "exit" | "set" | "source"
            | "exec" | "eval" | "trap" | "true" | "false" | "grep" | "sed" | "awk" | "find"
            | "git" | "curl" | "rm" | "cp" | "mv" | "mkdir" | "ls" | "cat"
        ),
        Language::PowerShell => w.contains('-'),
        _ => false,
    }
}

fn is_sql_keyword(w: &str) -> bool {
    let up = w.to_ascii_uppercase();
    matches!(
        up.as_str(),
        "SELECT" | "FROM" | "WHERE" | "INSERT" | "INTO" | "VALUES" | "UPDATE" | "SET" | "DELETE"
        | "CREATE" | "ALTER" | "DROP" | "TABLE" | "INDEX" | "VIEW" | "IF" | "NOT" | "EXISTS"
        | "AND" | "OR" | "IN" | "IS" | "NULL" | "AS" | "ON" | "JOIN" | "LEFT" | "RIGHT" | "INNER"
        | "OUTER" | "FULL" | "CROSS" | "GROUP" | "BY" | "ORDER" | "ASC" | "DESC" | "HAVING"
        | "LIMIT" | "OFFSET" | "DISTINCT" | "UNION" | "ALL" | "CASE" | "WHEN" | "THEN" | "ELSE"
        | "END" | "PRIMARY" | "KEY" | "FOREIGN" | "REFERENCES" | "UNIQUE" | "DEFAULT" | "BEGIN"
        | "COMMIT" | "ROLLBACK" | "TRANSACTION" | "PRAGMA" | "WITH" | "RECURSIVE" | "TRUE" | "FALSE"
    )
}

fn is_sql_type(w: &str) -> bool {
    let up = w.to_ascii_uppercase();
    matches!(
        up.as_str(),
        "INT" | "INTEGER" | "BIGINT" | "SMALLINT" | "TEXT" | "VARCHAR" | "CHAR" | "BLOB"
        | "REAL" | "FLOAT" | "DOUBLE" | "NUMERIC" | "DECIMAL" | "BOOLEAN" | "BOOL" | "DATE"
        | "TIMESTAMP" | "JSON" | "JSONB" | "UUID"
    )
}

fn is_sql_builtin(w: &str) -> bool {
    let up = w.to_ascii_uppercase();
    matches!(
        up.as_str(),
        "COUNT" | "SUM" | "AVG" | "MIN" | "MAX" | "COALESCE" | "NULLIF" | "LOWER" | "UPPER"
        | "LENGTH" | "SUBSTR" | "TRIM" | "NOW" | "CAST"
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_utf16_surrogate_and_multiline() {
        let text = "label = \"中文𠮷\"; count = 42\n\"\"\"multiple\nlines\"\"\"\n";
        let (spans, overflow) = tokenize(text, Language::Python, 12_000, 0);
        assert!(!overflow);
        let expected_start = text[..text.find("42").unwrap()].encode_utf16().count() as u32;
        assert!(spans.iter().any(|s| s.line == 0 && s.start == expected_start && s.length == 2 && s.group == GROUP_NUMBER));
        assert!(spans.iter().any(|s| s.line == 2 && s.group == GROUP_STRING));
    }

    #[test]
    fn window_retains_multiline_state_without_charging_for_hidden_spans() {
        let text = "def f():\n    \"\"\"hidden\nvisible😀\"\"\"";
        let (spans, overflow) = tokenize(text, Language::Python, 1, 2);
        assert!(!overflow);
        assert_eq!(spans.len(), 1);
        assert_eq!((spans[0].line, spans[0].length, spans[0].group), (2, 12, GROUP_STRING));
    }

    #[test]
    fn respects_max_spans_overflow() {
        let (spans, overflow) = tokenize("def hello(): return \"value\"", Language::Python, 1, 0);
        assert!(overflow);
        assert!(spans.is_empty());
    }

    #[test]
    fn rust_raw_strings_lifetimes_and_comments() {
        let text = "// comment\n#[derive(Debug)]\nfn foo<'a>(x: &'a str) -> usize { let s = r#\"hi\"#; 42 }\n";
        let (spans, overflow) = tokenize(text, Language::Rust, 12_000, 0);
        assert!(!overflow);
        assert!(spans.iter().any(|s| s.line == 0 && s.group == GROUP_COMMENT));
        assert!(spans.iter().any(|s| s.line == 1 && s.group == GROUP_TYPE));
        assert!(spans.iter().any(|s| s.line == 2 && s.group == GROUP_KEYWORD));
        assert!(spans.iter().any(|s| s.line == 2 && s.group == GROUP_NAME));
        assert!(spans.iter().any(|s| s.line == 2 && s.group == GROUP_STRING));
        assert!(spans.iter().any(|s| s.line == 2 && s.group == GROUP_NUMBER));
    }

    #[test]
    fn all_18_languages_supported() {
        let langs = [
            "python", "javascript", "typescript", "json", "yaml", "bash", "powershell",
            "c", "cpp", "csharp", "java", "go", "rust", "sql", "html", "xml", "css", "diff",
        ];
        for name in langs {
            assert!(Language::from_name(name).is_some(), "missing {name}");
        }
        assert!(Language::from_name("unknown").is_none());
    }
}
