//! Fast, zero-GIL explicit web link & Markdown fenced-block scanner.
//!
//! Mirrors `app/conversation_links.py` without filesystem or network I/O.
//! Emits both Python Unicode scalar (`char_*`) and Qt UTF-16 (`utf16_*`) offsets.

use std::net::{Ipv4Addr, Ipv6Addr};
use std::str::FromStr;

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct FencedRange {
    pub char_start: u32,
    pub char_end: u32,
    pub utf16_start: u32,
    pub utf16_end: u32,
}

#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct LinkSpan {
    pub char_start: u32,
    pub char_end: u32,
    pub utf16_start: u32,
    pub utf16_end: u32,
    /// 1 if source starts with `www.` (needs `https://` prefix), 0 if explicit `http(s)://`.
    pub implicit_https: u8,
    /// 1 if host contains non-ASCII characters (caller validates with Python IDNA `web_url`).
    pub needs_idna: u8,
    pub _pad: [u8; 2],
}

#[inline]
fn has_link_prefix_candidate(bytes: &[u8]) -> bool {
    if bytes.len() < 4 {
        return false;
    }
    for w in bytes.windows(4) {
        if (w[0] | 0x20) == b'h'
            && (w[1] | 0x20) == b't'
            && (w[2] | 0x20) == b't'
            && (w[3] | 0x20) == b'p'
        {
            return true;
        }
        if (w[0] | 0x20) == b'w'
            && (w[1] | 0x20) == b'w'
            && (w[2] | 0x20) == b'w'
            && w[3] == b'.'
        {
            return true;
        }
    }
    false
}

fn fenced_byte_ranges(src: &str) -> Vec<(usize, usize)> {
    let bytes = src.as_bytes();
    let n = bytes.len();
    let mut ranges = Vec::new();
    let mut opening: Option<(usize, u8, usize)> = None;
    let mut i = 0;

    while i < n {
        let line_start = i;
        while i < n && bytes[i] != b'\n' && bytes[i] != b'\r' {
            i += 1;
        }
        let content_end = i;
        if i < n {
            if bytes[i] == b'\r' && i + 1 < n && bytes[i + 1] == b'\n' {
                i += 2;
            } else {
                i += 1;
            }
        }
        let line_end = i;

        // Match ^[ \t]{0,3}(`{3,}|~{3,})([^\r\n]*)
        let mut p = line_start;
        let mut indent = 0;
        while p < content_end && indent < 3 && (bytes[p] == b' ' || bytes[p] == b'\t') {
            p += 1;
            indent += 1;
        }
        if p < content_end && (bytes[p] == b'`' || bytes[p] == b'~') {
            let ch = bytes[p];
            let m_start = p;
            while p < content_end && bytes[p] == ch {
                p += 1;
            }
            let m_len = p - m_start;
            if m_len >= 3 {
                let rest = &src[p..content_end];
                match opening {
                    None => {
                        opening = Some((line_start, ch, m_len));
                    }
                    Some((open_start, open_ch, open_len)) => {
                        if ch == open_ch && m_len >= open_len && rest.trim().is_empty() {
                            ranges.push((open_start, line_end));
                            opening = None;
                        }
                    }
                }
            }
        }
    }
    if let Some((open_start, _, _)) = opening {
        ranges.push((open_start, n));
    }
    ranges
}

pub fn fenced_ranges(src: &str) -> Vec<FencedRange> {
    let raw = fenced_byte_ranges(src);
    if raw.is_empty() {
        return Vec::new();
    }
    let mut out = Vec::with_capacity(raw.len());
    let mut byte_pos = 0usize;
    let mut char_pos = 0u32;
    let mut utf16_pos = 0u32;

    let advance = |target: usize, byte_pos: &mut usize, char_pos: &mut u32, utf16_pos: &mut u32| {
        if target > *byte_pos {
            let seg = &src[*byte_pos..target];
            if seg.is_ascii() {
                let len = seg.len() as u32;
                *char_pos += len;
                *utf16_pos += len;
            } else {
                for ch in seg.chars() {
                    *char_pos += 1;
                    *utf16_pos += ch.len_utf16() as u32;
                }
            }
            *byte_pos = target;
        }
    };

    for (a, b) in raw {
        advance(a, &mut byte_pos, &mut char_pos, &mut utf16_pos);
        let cs = char_pos;
        let us = utf16_pos;
        advance(b, &mut byte_pos, &mut char_pos, &mut utf16_pos);
        out.push(FencedRange {
            char_start: cs,
            char_end: char_pos,
            utf16_start: us,
            utf16_end: utf16_pos,
        });
    }
    out
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum UrlVerdict {
    Invalid,
    Valid { implicit_https: bool, needs_idna: bool },
}

fn validate_url(text: &str) -> UrlVerdict {
    if text.is_empty() || text.trim().len() != text.len() {
        return UrlVerdict::Invalid;
    }
    for ch in text.chars() {
        if ch.is_whitespace() || matches!(ch, '<' | '>' | '\\') || (ch as u32) <= 0x1f {
            return UrlVerdict::Invalid;
        }
    }

    let bytes = text.as_bytes();
    let (explicit, after_scheme) = if bytes.len() >= 7 && bytes[..7].eq_ignore_ascii_case(b"http://") {
        (true, &text[7..])
    } else if bytes.len() >= 8 && bytes[..8].eq_ignore_ascii_case(b"https://") {
        (true, &text[8..])
    } else if bytes.len() >= 4 && bytes[..4].eq_ignore_ascii_case(b"www.") {
        (false, text)
    } else {
        return UrlVerdict::Invalid;
    };

    // Authority ends at first '/', '?', or '#'
    let auth_end = after_scheme
        .find(|c| matches!(c, '/' | '?' | '#'))
        .unwrap_or(after_scheme.len());
    let authority = &after_scheme[..auth_end];
    if authority.is_empty() || authority.contains('@') {
        return UrlVerdict::Invalid;
    }

    // Split host and optional :port
    let (host, port_str) = if let Some(rest) = authority.strip_prefix('[') {
        let Some(close) = rest.find(']') else {
            return UrlVerdict::Invalid;
        };
        let ipv6_str = &rest[..close];
        let after_bracket = &rest[close + 1..];
        let port = if after_bracket.is_empty() {
            None
        } else if let Some(p) = after_bracket.strip_prefix(':') {
            Some(p)
        } else {
            return UrlVerdict::Invalid;
        };
        if let Some(p) = port {
            if !valid_port(p) {
                return UrlVerdict::Invalid;
            }
        }
        return if explicit && Ipv6Addr::from_str(ipv6_str).is_ok() {
            UrlVerdict::Valid {
                implicit_https: false,
                needs_idna: false,
            }
        } else {
            UrlVerdict::Invalid
        };
    } else if let Some(colon) = authority.rfind(':') {
        (&authority[..colon], Some(&authority[colon + 1..]))
    } else {
        (authority, None)
    };

    if host.is_empty() {
        return UrlVerdict::Invalid;
    }
    if let Some(p) = port_str {
        if !valid_port(p) {
            return UrlVerdict::Invalid;
        }
    }

    // Non-ASCII internationalized hostname: let Python validate with stdlib IDNA.
    if !host.is_ascii() {
        return UrlVerdict::Valid {
            implicit_https: !explicit,
            needs_idna: true,
        };
    }

    if Ipv4Addr::from_str(host).is_ok() {
        return if explicit {
            UrlVerdict::Valid {
                implicit_https: false,
                needs_idna: false,
            }
        } else {
            UrlVerdict::Invalid
        };
    }

    if explicit && host.eq_ignore_ascii_case("localhost") {
        return UrlVerdict::Valid {
            implicit_https: false,
            needs_idna: false,
        };
    }

    if host.len() > 253 {
        return UrlVerdict::Invalid;
    }
    let mut label_count = 0usize;
    for label in host.split('.') {
        label_count += 1;
        if label.is_empty() || label.len() > 63 {
            return UrlVerdict::Invalid;
        }
        let lb = label.as_bytes();
        if !lb[0].is_ascii_alphanumeric() || !lb[lb.len() - 1].is_ascii_alphanumeric() {
            return UrlVerdict::Invalid;
        }
        if !lb.iter().all(|&b| b.is_ascii_alphanumeric() || b == b'-') {
            return UrlVerdict::Invalid;
        }
    }

    if !explicit && label_count < 3 {
        return UrlVerdict::Invalid;
    }

    UrlVerdict::Valid {
        implicit_https: !explicit,
        needs_idna: false,
    }
}

#[inline]
fn valid_port(p: &str) -> bool {
    if p.is_empty() {
        return true; // Python urlsplit allows empty port e.g. `http://example.com:` -> port is None
    }
    if !p.bytes().all(|b| b.is_ascii_digit()) {
        return false;
    }
    match p.parse::<u32>() {
        Ok(v) => (1..=65535).contains(&v),
        Err(_) => false,
    }
}

#[inline]
fn is_web_token_sep(ch: char) -> bool {
    ch.is_whitespace()
        || matches!(
            ch,
            '<' | '>' | '"' | '\'' | '`' | '，' | '。' | '；' | '！' | '？' | '、' | '：' | '【'
            | '】' | '《' | '》' | '（' | '）' | ',' | ';'
        )
}

fn trim_token(src: &str, mut start: usize, mut end: usize) -> (usize, usize) {
    while start < end {
        let ch = src[start..end].chars().next().unwrap();
        if ch.is_whitespace() || matches!(ch, '(' | '[' | '{' | '（') {
            start += ch.len_utf8();
        } else {
            break;
        }
    }
    while end > start {
        let ch = src[start..end].chars().next_back().unwrap();
        if ch.is_whitespace() || matches!(ch, '.' | ':' | '!' | '?' | '，' | '。' | '；' | '！' | '？' | '、' | '）') {
            end -= ch.len_utf8();
        } else if matches!(ch, ')' | ']' | '}') {
            let opening = match ch {
                ')' => '(',
                ']' => '[',
                _ => '{',
            };
            let slice = &src[start..end];
            let close_count = slice.bytes().filter(|&b| b == ch as u8).count();
            let open_count = slice.bytes().filter(|&b| b == opening as u8).count();
            if close_count > open_count {
                end -= 1;
            } else {
                break;
            }
        } else {
            break;
        }
    }
    (start, end)
}

#[inline]
fn overlaps(occupied: &[(usize, usize)], start: usize, end: usize) -> bool {
    occupied.iter().any(|&(l, r)| start < r && end > l)
}

pub fn scan_links(src: &str) -> Vec<LinkSpan> {
    if !has_link_prefix_candidate(src.as_bytes()) {
        return Vec::new();
    }

    let mut occupied = fenced_byte_ranges(src);
    let mut found: Vec<(usize, usize, bool, bool)> = Vec::new();
    let bytes = src.as_bytes();
    let n = bytes.len();

    // Pass 1: Markdown links `[[^\]\r\n]*](https?://[^\s<>]+|www\.[^\s<>]+)`
    // Track lines without a closing `]` so lines with many `[` stay strictly O(N).
    let mut i = 0;
    let mut no_close_until = 0usize;
    while i < n {
        if bytes[i] == b'[' && i >= no_close_until {
            let mut j = i + 1;
            while j < n && !matches!(bytes[j], b']' | b'\r' | b'\n') {
                j += 1;
            }
            if j >= n || bytes[j] != b']' {
                no_close_until = j;
            } else if j + 1 < n && bytes[j + 1] == b'(' {
                let url_start = j + 2;
                let rem_bytes = &bytes[url_start..];
                let starts_web = rem_bytes.len() >= 7 && rem_bytes[..7].eq_ignore_ascii_case(b"http://")
                    || rem_bytes.len() >= 8 && rem_bytes[..8].eq_ignore_ascii_case(b"https://")
                    || rem_bytes.len() >= 4 && rem_bytes[..4].eq_ignore_ascii_case(b"www.");
                if starts_web {
                    // Greedy scan of `[^\s<>]+` and find last `)` within it (matches regex behavior)
                    let mut last_close = None;
                    for (off, ch) in src[url_start..].char_indices() {
                        if ch.is_whitespace() || ch == '<' || ch == '>' {
                            break;
                        }
                        if ch == ')' {
                            last_close = Some(url_start + off);
                        }
                    }
                    if let Some(url_end) = last_close {
                        if url_end > url_start && !overlaps(&occupied, url_start, url_end) {
                            if let UrlVerdict::Valid { implicit_https, needs_idna } = validate_url(&src[url_start..url_end]) {
                                found.push((url_start, url_end, implicit_https, needs_idna));
                                occupied.push((i, url_end + 1));
                                i = url_end + 1;
                                continue;
                            }
                        }
                    }
                }
            }
        }
        i += 1;
    }

    // Pass 2: Bare explicit web tokens
    let mut tok_start: Option<usize> = None;
    for (idx, ch) in src.char_indices() {
        if is_web_token_sep(ch) {
            if let Some(st) = tok_start.take() {
                if has_link_prefix_candidate(&bytes[st..idx]) {
                    let (a, b) = trim_token(src, st, idx);
                    if a < b && !overlaps(&occupied, a, b) {
                        if let UrlVerdict::Valid { implicit_https, needs_idna } = validate_url(&src[a..b]) {
                            found.push((a, b, implicit_https, needs_idna));
                        }
                    }
                }
            }
        } else if tok_start.is_none() {
            tok_start = Some(idx);
        }
    }
    if let Some(st) = tok_start {
        if has_link_prefix_candidate(&bytes[st..n]) {
            let (a, b) = trim_token(src, st, n);
            if a < b && !overlaps(&occupied, a, b) {
                if let UrlVerdict::Valid { implicit_https, needs_idna } = validate_url(&src[a..b]) {
                    found.push((a, b, implicit_https, needs_idna));
                }
            }
        }
    }

    if found.is_empty() {
        return Vec::new();
    }
    found.sort_by_key(|item| item.0);

    // Single pass to compute exact Unicode scalar and Qt UTF-16 offsets
    let mut out = Vec::with_capacity(found.len());
    let mut byte_pos = 0usize;
    let mut char_pos = 0u32;
    let mut utf16_pos = 0u32;

    let advance = |target: usize, byte_pos: &mut usize, char_pos: &mut u32, utf16_pos: &mut u32| {
        if target > *byte_pos {
            let seg = &src[*byte_pos..target];
            if seg.is_ascii() {
                let len = seg.len() as u32;
                *char_pos += len;
                *utf16_pos += len;
            } else {
                for ch in seg.chars() {
                    *char_pos += 1;
                    *utf16_pos += ch.len_utf16() as u32;
                }
            }
            *byte_pos = target;
        }
    };

    for (a, b, implicit_https, needs_idna) in found {
        advance(a, &mut byte_pos, &mut char_pos, &mut utf16_pos);
        let cs = char_pos;
        let us = utf16_pos;
        advance(b, &mut byte_pos, &mut char_pos, &mut utf16_pos);
        out.push(LinkSpan {
            char_start: cs,
            char_end: char_pos,
            utf16_start: us,
            utf16_end: utf16_pos,
            implicit_https: u8::from(implicit_https),
            needs_idna: u8::from(needs_idna),
            _pad: [0; 2],
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn recognizes_explicit_urls_with_emoji_utf16_offsets() {
        let text = "😀 https://example.com/a?q=1#part http://localhost:8123 www.example.org";
        let spans = scan_links(text);
        assert_eq!(spans.len(), 3);
        // "😀 " is 2 Unicode scalars, 3 UTF-16 code units
        assert_eq!(spans[0].char_start, 2);
        assert_eq!(spans[0].utf16_start, 3);
        assert_eq!(spans[0].implicit_https, 0);
        assert_eq!(spans[2].implicit_https, 1);
    }

    #[test]
    fn skips_fenced_code_and_unclosed_fences() {
        let text = "https://example.com\n```python\nhttps://example.org\n```\nwww.example.net\n~~~\nhttp://example.edu";
        let spans = scan_links(text);
        assert_eq!(spans.len(), 2);
        let s0: String = text.chars().skip(spans[0].char_start as usize).take((spans[0].char_end - spans[0].char_start) as usize).collect();
        let s1: String = text.chars().skip(spans[1].char_start as usize).take((spans[1].char_end - spans[1].char_start) as usize).collect();
        assert_eq!(s0, "https://example.com");
        assert_eq!(s1, "www.example.net");
    }

    #[test]
    fn trims_cjk_punctuation_and_preserves_balanced_parens() {
        let text = "结果：example.com，网址（www.example.org）。另见 https://example.com/a_(b).";
        let spans = scan_links(text);
        let matched: Vec<String> = spans.iter().map(|s| {
            text.chars().skip(s.char_start as usize).take((s.char_end - s.char_start) as usize).collect()
        }).collect();
        assert_eq!(matched, vec!["www.example.org", "https://example.com/a_(b)"]);
    }

    #[test]
    fn rejects_unsafe_and_malformed_urls() {
        for bad in [
            "file:///tmp/readme", "javascript:alert(1)", "ftp://example.com",
            "https://example.com:99999", "https://user:password@example.com",
            "https://bad_host.com", "https://-bad.com", "https://", "www.",
            "name@example.com", "not_example.com", "/missing/example.com",
        ] {
            assert!(scan_links(bad).is_empty(), "should reject {bad}");
        }
    }

    #[test]
    fn accepts_ipv6_ipv4_and_marks_idna() {
        let text = "http://127.0.0.1:3000/x https://[::1]:3000 https://例子.中国";
        let spans = scan_links(text);
        assert_eq!(spans.len(), 3);
        assert_eq!(spans[0].needs_idna, 0);
        assert_eq!(spans[1].needs_idna, 0);
        assert_eq!(spans[2].needs_idna, 1);
    }

    #[test]
    fn multibyte_prefix_tokens_never_panic_on_char_boundaries() {
        for sample in [
            "HTTP:不通",
            "HTTPS:不通",
            "http:a不通",
            "www不通",
            "WWW中文",
            "中文http://example.com",
            "访问https://example.com",
            "网址www.example.com",
            "HTTP:😀",
            "www😀",
        ] {
            let _ = scan_links(sample);
        }
        let mixed = "HTTP:不通 随后访问 https://example.com/ok";
        let spans = scan_links(mixed);
        assert_eq!(spans.len(), 1);
        let matched: String = mixed
            .chars()
            .skip(spans[0].char_start as usize)
            .take((spans[0].char_end - spans[0].char_start) as usize)
            .collect();
        assert_eq!(matched, "https://example.com/ok");
    }

    #[test]
    fn pathological_unclosed_brackets_scan_in_linear_time() {
        let mut text = "[".repeat(50_000);
        text.push_str(" https://example.com/done");
        let spans = scan_links(&text);
        assert_eq!(spans.len(), 1);
    }
}
