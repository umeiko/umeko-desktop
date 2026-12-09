//! Zero-GIL native text acceleration for Umeko Desktop (macOS, Windows, Linux).
//!
//! Exposed over a small C ABI loaded via Python `ctypes.CDLL` (which releases
//! the GIL around every call). Keeps zero external crate dependencies so
//! offline/locked builds stay fast and reproducible across all targets.

mod links;
mod syntax;

use std::ffi::c_void;
use std::slice;

pub use links::{FencedRange, LinkSpan};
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

struct HighlightBox {
    spans: Vec<HighlightSpan>,
}

struct LinkBox {
    spans: Vec<LinkSpan>,
}

struct FencedBox {
    ranges: Vec<FencedRange>,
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
    if out.is_null() {
        return false;
    }
    let (Some(src), Some(lang_str)) = (read_utf8(text, text_len), read_utf8(lang, lang_len)) else {
        return false;
    };
    let Some(language) = syntax::Language::from_name(lang_str) else {
        return false;
    };
    let (spans, overflow) = syntax::tokenize(src, language, max_spans);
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
}

#[no_mangle]
pub extern "C" fn umeko_core_highlight_free(handle: *mut c_void) {
    if !handle.is_null() {
        unsafe {
            drop(Box::from_raw(handle as *mut HighlightBox));
        }
    }
}

/// Scan `text` for explicit web links (excluding fenced code blocks).
#[no_mangle]
pub extern "C" fn umeko_core_scan_links(
    text: *const u8,
    text_len: usize,
    out: *mut LinkView,
) -> bool {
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
}

#[no_mangle]
pub extern "C" fn umeko_core_links_free(handle: *mut c_void) {
    if !handle.is_null() {
        unsafe {
            drop(Box::from_raw(handle as *mut LinkBox));
        }
    }
}

/// Find Markdown fenced code block ranges (both char and UTF-16 offsets).
#[no_mangle]
pub extern "C" fn umeko_core_fenced_ranges(
    text: *const u8,
    text_len: usize,
    out: *mut FencedView,
) -> bool {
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
}

#[no_mangle]
pub extern "C" fn umeko_core_fenced_free(handle: *mut c_void) {
    if !handle.is_null() {
        unsafe {
            drop(Box::from_raw(handle as *mut FencedBox));
        }
    }
}
