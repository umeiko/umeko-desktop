//! Zero-GIL C ABI bindings for Umeko Desktop (Python `ctypes.CDLL`, Node FFI, C++).
//!
//! Matches `native/umeko-core` and `native/pet-speech` idioms:
//! - Opaque `*mut c_void` engine handle protected by `Mutex`.
//! - `BytesView { handle, data, len }` returned UTF-8 JSON buffers freed via
//!   `umeko_pet_soul_bytes_free`.
//! - Every `extern "C"` boundary wrapped in `catch_unwind`.

use std::ffi::c_void;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;
use std::sync::Mutex;

use serde::Serialize;

use crate::engine::{CommitReplyMeta, PetSoulEngine, PrepareChatRequest, UpdateDocsRequest};
use crate::hooks::HookEvent;
use crate::model::SoulConfig;

#[repr(C)]
pub struct BytesView {
    pub handle: *mut c_void,
    pub data: *const u8,
    pub len: usize,
}

struct BytesBox {
    data: String,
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

fn write_json_view<T: Serialize>(out: *mut BytesView, val: &T) -> bool {
    if out.is_null() {
        return false;
    }
    let Ok(json) = serde_json::to_string(val) else {
        return false;
    };
    write_string_view(out, json)
}

fn write_error_view(out: *mut BytesView, msg: &str) -> bool {
    if out.is_null() {
        return false;
    }
    let payload = serde_json::json!({ "error": msg }).to_string();
    write_string_view(out, payload);
    false
}

fn write_string_view(out: *mut BytesView, data: String) -> bool {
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
}

fn with_engine<F>(engine: *mut c_void, out: *mut BytesView, f: F) -> bool
where
    F: FnOnce(&mut PetSoulEngine) -> Result<String, String>,
{
    if engine.is_null() || out.is_null() {
        return false;
    }
    let res = catch_unwind(AssertUnwindSafe(|| {
        let mutex = unsafe { &*(engine as *const Mutex<PetSoulEngine>) };
        let Ok(mut guard) = mutex.lock() else {
            return write_error_view(out, "engine mutex poisoned");
        };
        match f(&mut guard) {
            Ok(json) => write_string_view(out, json),
            Err(err) => write_error_view(out, &err),
        }
    }));
    res.unwrap_or(false)
}

/// Open (or initialize) a file-backed PetSoulEngine at `data_dir`.
/// Returns an opaque handle or null on failure.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_open(
    data_dir: *const u8,
    data_dir_len: usize,
    config_json: *const u8,
    config_len: usize,
) -> *mut c_void {
    let res = catch_unwind(AssertUnwindSafe(|| {
        let Some(dir) = read_utf8(data_dir, data_dir_len) else {
            return std::ptr::null_mut();
        };
        if dir.trim().is_empty() {
            return std::ptr::null_mut();
        }
        let cfg: SoulConfig = match read_utf8(config_json, config_len) {
            Some(s) if !s.trim().is_empty() => serde_json::from_str(s).unwrap_or_default(),
            _ => SoulConfig::default(),
        };
        match PetSoulEngine::open(dir, cfg) {
            Ok(engine) => Box::into_raw(Box::new(Mutex::new(engine))) as *mut c_void,
            Err(_) => std::ptr::null_mut(),
        }
    }));
    res.unwrap_or(std::ptr::null_mut())
}

/// Close and free an engine handle opened by `umeko_pet_soul_open`.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_close(engine: *mut c_void) {
    if engine.is_null() {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| unsafe {
        drop(Box::from_raw(engine as *mut Mutex<PetSoulEngine>));
    }));
}

/// Free a UTF-8 buffer returned via `BytesView`.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_bytes_free(handle: *mut c_void) {
    if handle.is_null() {
        return;
    }
    let _ = catch_unwind(AssertUnwindSafe(|| unsafe {
        drop(Box::from_raw(handle as *mut BytesBox));
    }));
}

/// Return full JSON snapshot (`EngineSnapshot`) for UI display / inspection.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_snapshot(engine: *mut c_void, out: *mut BytesView) -> bool {
    with_engine(engine, out, |eng| {
        let snap = eng.snapshot().map_err(|e| e.to_string())?;
        serde_json::to_string(&snap).map_err(|e| e.to_string())
    })
}

/// Ingest a Umeko internal event or wall-clock time tick (`HookEvent` JSON).
/// Returns `HookOutcome` JSON (including `prompt` only when System-1 gate wakes System-2).
#[no_mangle]
pub extern "C" fn umeko_pet_soul_ingest_hook(
    engine: *mut c_void,
    event_json: *const u8,
    event_len: usize,
    out: *mut BytesView,
) -> bool {
    with_engine(engine, out, |eng| {
        let raw = read_utf8(event_json, event_len).ok_or("invalid utf-8 event")?;
        let event: HookEvent =
            serde_json::from_str(raw).map_err(|e| format!("invalid HookEvent json: {}", e))?;
        let outcome = eng.ingest_hook(event).map_err(|e| e.to_string())?;
        serde_json::to_string(&outcome).map_err(|e| e.to_string())
    })
}

/// Assemble the Zero-Label system prompt for a direct user chat turn.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_prepare_chat(
    engine: *mut c_void,
    req_json: *const u8,
    req_len: usize,
    out: *mut BytesView,
) -> bool {
    with_engine(engine, out, |eng| {
        let raw = read_utf8(req_json, req_len).ok_or("invalid utf-8 request")?;
        let req: PrepareChatRequest = serde_json::from_str(raw)
            .map_err(|e| format!("invalid PrepareChatRequest json: {}", e))?;
        let outcome = eng.prepare_chat(req).map_err(|e| e.to_string())?;
        serde_json::to_string(&outcome).map_err(|e| e.to_string())
    })
}

/// Parse raw LLM output, enforce disgust/inertia locks, dedup memory, and persist.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_commit_reply(
    engine: *mut c_void,
    raw_llm: *const u8,
    raw_llm_len: usize,
    meta_json: *const u8,
    meta_len: usize,
    out: *mut BytesView,
) -> bool {
    with_engine(engine, out, |eng| {
        let llm_str = read_utf8(raw_llm, raw_llm_len).ok_or("invalid utf-8 llm output")?;
        let meta: CommitReplyMeta = match read_utf8(meta_json, meta_len) {
            Some(s) if !s.trim().is_empty() => serde_json::from_str(s)
                .map_err(|e| format!("invalid CommitReplyMeta json: {}", e))?,
            _ => CommitReplyMeta {
                now_ms: 0,
                day_key: String::new(),
                proactive: false,
                trigger_label: String::new(),
                user_summary: String::new(),
                care_value: 0,
                interruption_cost: 0,
                is_backoff: false,
            },
        };
        let outcome = eng.commit_reply(llm_str, meta).map_err(|e| e.to_string())?;
        serde_json::to_string(&outcome).map_err(|e| e.to_string())
    })
}

/// Build the Sleep-Time Consolidation prompt from current USER.md, memories, episodes, and transcript.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_prepare_sleep(
    engine: *mut c_void,
    transcript: *const u8,
    transcript_len: usize,
    out: *mut BytesView,
) -> bool {
    with_engine(engine, out, |eng| {
        let text = read_utf8(transcript, transcript_len).ok_or("invalid utf-8 transcript")?;
        let prompt = eng.prepare_sleep(text).map_err(|e| e.to_string())?;
        Ok(serde_json::json!({ "prompt": prompt }).to_string())
    })
}

/// Commit Sleep-Time Consolidation LLM output (updates USER.md, dedups memories, appends diary).
#[no_mangle]
pub extern "C" fn umeko_pet_soul_commit_sleep(
    engine: *mut c_void,
    raw_llm: *const u8,
    raw_llm_len: usize,
    now_ms: u64,
    out: *mut BytesView,
) -> bool {
    with_engine(engine, out, |eng| {
        let text = read_utf8(raw_llm, raw_llm_len).ok_or("invalid utf-8 sleep output")?;
        let outcome = eng.commit_sleep(text, now_ms).map_err(|e| e.to_string())?;
        serde_json::to_string(&outcome).map_err(|e| e.to_string())
    })
}

/// Edit SOUL.md / USER.md / memories / intensity / backoff / reset cleanly.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_update_docs(
    engine: *mut c_void,
    req_json: *const u8,
    req_len: usize,
    out: *mut BytesView,
) -> bool {
    with_engine(engine, out, |eng| {
        let raw = read_utf8(req_json, req_len).ok_or("invalid utf-8 update request")?;
        let req: UpdateDocsRequest = serde_json::from_str(raw)
            .map_err(|e| format!("invalid UpdateDocsRequest json: {}", e))?;
        let snap = eng.update_docs(req).map_err(|e| e.to_string())?;
        serde_json::to_string(&snap).map_err(|e| e.to_string())
    })
}

/// Return crate ABI version string for runtime diagnostics.
#[no_mangle]
pub extern "C" fn umeko_pet_soul_version(out: *mut BytesView) -> bool {
    let res = catch_unwind(AssertUnwindSafe(|| {
        write_json_view(out, &serde_json::json!({ "abi": 1, "version": env!("CARGO_PKG_VERSION") }))
    }));
    res.unwrap_or(false)
}
