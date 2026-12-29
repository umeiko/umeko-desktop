//! Zero-GIL native text acceleration for Umeko Desktop (macOS, Windows, Linux).
//!
//! Exposed over a small C ABI loaded via Python `ctypes.CDLL` (which releases
//! the GIL around every call). Keeps zero external crate dependencies so
//! offline/locked builds stay fast and reproducible across all targets.

mod links;
mod markdown;
mod pages;
mod syntax;
mod title;

use std::ffi::c_void;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;

pub use links::{FencedRange, LinkSpan};
pub use markdown::DiffLine;
pub use syntax::HighlightSpan;

#[repr(C)]
pub struct HighlightView {
    pub handle: *mut c_void,
    pub spans: *const HighlightSpan,
    pub count: usize,
    pub overflow: bool,
}

#[repr(C)]
pub struct LinkView {
    pub handle: *mut c_void,
    pub spans: *const LinkSpan,
    pub count: usize,
}

#[repr(C)]
pub struct FencedView {
    pub handle: *mut c_void,
    pub ranges: *const FencedRange,
    pub count: usize,
}

#[repr(C)]
pub struct BytesView {
    pub handle: *mut c_void,
    pub data: *const u8,
    pub len: usize,
}

#[repr(C)]
pub struct DiffView {
    pub handle: *mut c_void,
    pub lines: *const DiffLine,
    pub count: usize,
}

struct HighlightBox {
    spans: Vec<HighlightSpan>,
}

struct LinkBox {
    spans: Vec<LinkSpan>,
}

struct FencedBox {
    ranges: Vec<FencedRange>,
}

struct BytesBox {
    data: String,
}

struct DiffBox {
    lines: Vec<DiffLine>,
}

fn read_utf8<'a>(ptr: *const u8, len: usize) -> Option<&'a str> {
    if len == 0 {
        return Some("");
    }
    if ptr.is_null() {
        return None;
    }
    let bytes = unsafe { slice::from_raw_parts(ptr, len) };
    std::str::from_utf8(bytes).ok()
}

/// Write exclusive page ends as Python Unicode character offsets. The caller
/// owns the output buffer. A zero return requests the Python implementation.
#[no_mangle]
pub extern "C" fn umeko_core_source_pages(
    text: *const u8,
    text_len: usize,
    page_chars: usize,
    page_lines: usize,
    line_chars: usize,
    ends: *mut u32,
    capacity: usize,
) -> usize {
    catch_unwind(AssertUnwindSafe(|| {
        if ends.is_null() || capacity == 0 || capacity > text_len || text_len > u32::MAX as usize {
            return 0;
        }
        let Some(src) = read_utf8(text, text_len) else {
            return 0;
        };
        let output = unsafe { slice::from_raw_parts_mut(ends, capacity) };
        pages::index(src, page_chars, page_lines, line_chars, output).unwrap_or(0)
    }))
    .unwrap_or(0)
}

/// Tokenize `text` for canonical language name `lang` into per-line Qt UTF-16 spans.
#[no_mangle]
pub extern "C" fn umeko_core_highlight(
    text: *const u8,
    text_len: usize,
    lang: *const u8,
    lang_len: usize,
    max_spans: usize,
    out: *mut HighlightView,
) -> bool {
    umeko_core_highlight_window(text, text_len, lang, lang_len, max_spans, 0, out)
}

/// Lex the preceding context for multiline tokens, but only send the visible
/// page's spans over the FFI boundary. Preserve full-input line numbers.
#[no_mangle]
pub extern "C" fn umeko_core_highlight_window(
    text: *const u8,
    text_len: usize,
    lang: *const u8,
    lang_len: usize,
    max_spans: usize,
    first_line: u32,
    out: *mut HighlightView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let (Some(src), Some(lang_str)) = (read_utf8(text, text_len), read_utf8(lang, lang_len)) else {
            return false;
        };
        let Some(language) = syntax::Language::from_name(lang_str) else {
            return false;
        };
        let (spans, overflow) = syntax::tokenize(src, language, max_spans, first_line);
        let boxed = Box::new(HighlightBox { spans });
        let ptr = boxed.spans.as_ptr();
        let count = boxed.spans.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe {
            *out = HighlightView {
                handle,
                spans: ptr,
                count,
                overflow,
            };
        }
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
pub extern "C" fn umeko_core_highlight_free(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            unsafe {
                drop(Box::from_raw(handle as *mut HighlightBox));
            }
        }
    }));
}

/// Scan `text` for explicit web links (excluding fenced code blocks).
#[no_mangle]
pub extern "C" fn umeko_core_scan_links(
    text: *const u8,
    text_len: usize,
    out: *mut LinkView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let Some(src) = read_utf8(text, text_len) else {
            return false;
        };
        let spans = links::scan_links(src);
        let boxed = Box::new(LinkBox { spans });
        let ptr = boxed.spans.as_ptr();
        let count = boxed.spans.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe {
            *out = LinkView {
                handle,
                spans: ptr,
                count,
            };
        }
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
pub extern "C" fn umeko_core_links_free(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            unsafe {
                drop(Box::from_raw(handle as *mut LinkBox));
            }
        }
    }));
}

/// Find Markdown fenced code block ranges (both char and UTF-16 offsets).
#[no_mangle]
pub extern "C" fn umeko_core_fenced_ranges(
    text: *const u8,
    text_len: usize,
    out: *mut FencedView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let Some(src) = read_utf8(text, text_len) else {
            return false;
        };
        let ranges = links::fenced_ranges(src);
        let boxed = Box::new(FencedBox { ranges });
        let ptr = boxed.ranges.as_ptr();
        let count = boxed.ranges.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe {
            *out = FencedView {
                handle,
                ranges: ptr,
                count,
            };
        }
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
pub extern "C" fn umeko_core_fenced_free(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            unsafe {
                drop(Box::from_raw(handle as *mut FencedBox));
            }
        }
    }));
}

/// Split Markdown text into prose and fenced code blocks (returned as UTF-8 JSON).
#[no_mangle]
pub extern "C" fn umeko_core_split_blocks(
    text: *const u8,
    text_len: usize,
    is_markdown: bool,
    compact: bool,
    out: *mut BytesView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let Some(src) = read_utf8(text, text_len) else {
            return false;
        };
        let data = markdown::split_blocks_json(src, is_markdown, compact);
        let boxed = Box::new(BytesBox { data });
        let ptr = boxed.data.as_ptr();
        let len = boxed.data.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe {
            *out = BytesView {
                handle,
                data: ptr,
                len,
            };
        }
        true
    }))
    .unwrap_or(false)
}

/// Compile CommonMark/GFM Markdown directly to Qt RichText HTML in native Rust.
#[no_mangle]
pub extern "C" fn umeko_core_render_markdown_html(
    text: *const u8,
    text_len: usize,
    dark: bool,
    base_px: u32,
    out: *mut BytesView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let Some(src) = read_utf8(text, text_len) else {
            return false;
        };
        let data = markdown::render_markdown_html(src, dark, base_px);
        let boxed = Box::new(BytesBox { data });
        let ptr = boxed.data.as_ptr();
        let len = boxed.data.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe {
            *out = BytesView {
                handle,
                data: ptr,
                len,
            };
        }
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
pub extern "C" fn umeko_core_title(
    text: *const u8,
    len: usize,
    output: bool,
    out: *mut BytesView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let Some(src) = read_utf8(text, len) else {
            return false;
        };
        let value = if output { title::output(src) } else { title::input(src) };
        let boxed = Box::new(BytesBox { data: value });
        let data = boxed.data.as_ptr();
        let len = boxed.data.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe { *out = BytesView { handle, data, len } };
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
pub extern "C" fn umeko_core_bytes_free(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            unsafe {
                drop(Box::from_raw(handle as *mut BytesBox));
            }
        }
    }));
}

/// Pure syntax check for plausible workspace file path tokens inside inline code.
#[no_mangle]
pub extern "C" fn umeko_core_is_code_path(text: *const u8, text_len: usize) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        let Some(src) = read_utf8(text, text_len) else {
            return false;
        };
        markdown::is_code_path(src)
    }))
    .unwrap_or(false)
}

/// Classify lines of a `diff` block into add/del/hunk bands in a single pass.
#[no_mangle]
pub extern "C" fn umeko_core_classify_diff_lines(
    text: *const u8,
    text_len: usize,
    out: *mut DiffView,
) -> bool {
    catch_unwind(AssertUnwindSafe(|| {
        if out.is_null() {
            return false;
        }
        let Some(src) = read_utf8(text, text_len) else {
            return false;
        };
        let lines = markdown::classify_diff_lines(src);
        let boxed = Box::new(DiffBox { lines });
        let ptr = boxed.lines.as_ptr();
        let count = boxed.lines.len();
        let handle = Box::into_raw(boxed) as *mut c_void;
        unsafe {
            *out = DiffView {
                handle,
                lines: ptr,
                count,
            };
        }
        true
    }))
    .unwrap_or(false)
}

#[no_mangle]
pub extern "C" fn umeko_core_diff_free(handle: *mut c_void) {
    let _ = catch_unwind(AssertUnwindSafe(|| {
        if !handle.is_null() {
            unsafe {
                drop(Box::from_raw(handle as *mut DiffBox));
            }
        }
    }));
}
