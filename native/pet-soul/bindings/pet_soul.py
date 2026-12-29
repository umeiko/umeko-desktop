"""Fault-tolerant Python ctypes wrapper for `umeko_pet_soul` native library.

Follows Umeko's native runtime safety conventions (`app/pet_voice.py` / `native/umeko-core`):
- Kill switch: `UMEKO_DISABLE_PET_SOUL=1`
- Optional `native_diagnostics` reporting when imported inside Umeko (`app.native_diagnostics`)
- Runtime circuit breaker (`_trip_runtime_fallback`): any load error, ABI symbol
  mismatch, or runtime FFI failure disables the native DLL for the session and
  transparently falls back to a pure-Python safe degradation path so Umeko never crashes.
"""

from __future__ import annotations

import ctypes
from datetime import datetime
from functools import lru_cache
import json
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any


LIBRARY_NAME = (
    'umeko_pet_soul.dll'
    if sys.platform == 'win32'
    else 'libumeko_pet_soul.dylib'
    if sys.platform == 'darwin'
    else 'libumeko_pet_soul.so'
)

_FALLBACK_LOCK = threading.Lock()
_RUNTIME_DISABLED = False
_LOADED_PATH = ''
_LAST_FALLBACK_REASON = ''


def _diagnostics():
    try:
        from app import native_diagnostics  # type: ignore
        return native_diagnostics
    except Exception:
        return None


def _record_ok(path: Path, detail: str = 'Loaded') -> None:
    diag = _diagnostics()
    if diag is not None:
        try:
            diag.record_ok('pet-soul', path=path, detail=detail)
        except Exception:
            pass


def _record_fallback(stage: str, path: Path | str, reason: str, detail: str = '', increment_failures: bool = True) -> None:
    global _LAST_FALLBACK_REASON
    _LAST_FALLBACK_REASON = f'{stage}: {reason}'
    diag = _diagnostics()
    if diag is not None:
        try:
            diag.record_fallback(
                'pet-soul',
                stage=stage,
                path=path,
                reason=reason,
                detail=detail,
                increment_failures=increment_failures,
            )
        except Exception:
            pass


class _BytesView(ctypes.Structure):
    _fields_ = [
        ('handle', ctypes.c_void_p),
        ('data', ctypes.c_void_p),
        ('len', ctypes.c_size_t),
    ]


def _default_library_path() -> Path:
    bundle = getattr(sys, '_MEIPASS', None)
    if bundle:
        return Path(bundle) / 'pet-soul' / LIBRARY_NAME
    override = os.environ.get('UMEKO_PET_SOUL_RUNTIME_DIR')
    if override:
        return Path(override) / LIBRARY_NAME
    repo_root = Path(__file__).resolve().parents[3]
    for candidate in (
        repo_root / 'build' / 'pet-soul' / LIBRARY_NAME,
        repo_root / 'native' / 'pet-soul' / 'target' / 'release' / LIBRARY_NAME,
        repo_root / 'native' / 'pet-soul' / 'target' / 'debug' / LIBRARY_NAME,
    ):
        if candidate.is_file():
            return candidate
    return repo_root / 'build' / 'pet-soul' / LIBRARY_NAME


def _trip_runtime_fallback(reason: str, detail: str = '') -> None:
    global _RUNTIME_DISABLED
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = True
        path = _LOADED_PATH or str(_default_library_path())
    _load_library.cache_clear()
    _record_fallback('runtime', path=path, reason=reason, detail=detail, increment_failures=True)


@lru_cache(maxsize=4)
def _load_library(explicit_path: str = ''):
    global _LOADED_PATH
    if _RUNTIME_DISABLED:
        return None
    path = Path(explicit_path) if explicit_path else _default_library_path()
    if os.environ.get('UMEKO_DISABLE_PET_SOUL') == '1':
        _record_fallback(
            'disabled',
            path=path,
            reason='Disabled by environment variable UMEKO_DISABLE_PET_SOUL=1',
            increment_failures=False,
        )
        return None
    if not path.is_file():
        _record_fallback(
            'missing',
            path=path,
            reason='Native library not found',
            detail=f'Expected path: {path}',
            increment_failures=False,
        )
        return None

    resolved = path.resolve()
    try:
        lib = ctypes.CDLL(str(resolved))
    except OSError as exc:
        _record_fallback(
            'load',
            path=resolved,
            reason=f'{type(exc).__name__}: {exc}',
            detail=f'Failed to load shared library from {resolved}',
        )
        return None

    try:
        lib.umeko_pet_soul_open.argtypes = [
            ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t,
        ]
        lib.umeko_pet_soul_open.restype = ctypes.c_void_p

        lib.umeko_pet_soul_close.argtypes = [ctypes.c_void_p]
        lib.umeko_pet_soul_close.restype = None

        lib.umeko_pet_soul_bytes_free.argtypes = [ctypes.c_void_p]
        lib.umeko_pet_soul_bytes_free.restype = None

        lib.umeko_pet_soul_version.argtypes = [ctypes.POINTER(_BytesView)]
        lib.umeko_pet_soul_version.restype = ctypes.c_bool

        lib.umeko_pet_soul_snapshot.argtypes = [ctypes.c_void_p, ctypes.POINTER(_BytesView)]
        lib.umeko_pet_soul_snapshot.restype = ctypes.c_bool

        lib.umeko_pet_soul_ingest_hook.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_ingest_hook.restype = ctypes.c_bool

        lib.umeko_pet_soul_prepare_chat.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_prepare_chat.restype = ctypes.c_bool

        lib.umeko_pet_soul_commit_reply.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.c_char_p, ctypes.c_size_t,
            ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_commit_reply.restype = ctypes.c_bool

        lib.umeko_pet_soul_prepare_sleep.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_prepare_sleep.restype = ctypes.c_bool

        lib.umeko_pet_soul_commit_sleep.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint64, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_commit_sleep.restype = ctypes.c_bool

        lib.umeko_pet_soul_update_docs.argtypes = [
            ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.POINTER(_BytesView),
        ]
        lib.umeko_pet_soul_update_docs.restype = ctypes.c_bool
    except AttributeError as exc:
        _record_fallback(
            'symbol',
            path=resolved,
            reason=f'Missing FFI symbol: {exc}',
            detail='Library ABI does not match expected pet-soul exports',
        )
        return None

    _LOADED_PATH = str(resolved)
    _record_ok(resolved)
    return lib


def available(explicit_path: str = '') -> bool:
    return _load_library(explicit_path) is not None


def last_fallback_reason() -> str:
    return _LAST_FALLBACK_REASON


def reset_cache() -> None:
    global _RUNTIME_DISABLED, _LOADED_PATH, _LAST_FALLBACK_REASON
    with _FALLBACK_LOCK:
        _RUNTIME_DISABLED = False
        _LOADED_PATH = ''
        _LAST_FALLBACK_REASON = ''
    _load_library.cache_clear()
    diag = _diagnostics()
    if diag is not None:
        try:
            diag.reset('pet-soul')
        except Exception:
            pass


def _now_fields() -> tuple[int, int, str]:
    now = datetime.now()
    return int(time.time() * 1000), now.hour, now.strftime('%Y-%m-%d')


def _extract_json_fallback(raw: str) -> dict[str, Any] | None:
    s = (raw or '').strip()
    if not s:
        return None
    if '```' in s:
        parts = s.split('```')
        if len(parts) >= 2:
            body = parts[1]
            if '\n' in body:
                body = body.split('\n', 1)[1]
            s = body.strip()
    first, last = s.find('{'), s.rfind('}')
    if first != -1 and last > first:
        s = s[first:last + 1]
    try:
        val = json.loads(s)
        return val if isinstance(val, dict) else None
    except Exception:
        return None


class _FallbackSoul:
    """Safe pure-Python degradation backend when the native DLL is unavailable or tripped."""

    def __init__(self, data_dir: Path):
        self.root = data_dir
        self.state: dict[str, Any] = {
            'session_id': f'fallback_{int(time.time() * 1000)}',
            'mood': 76,
            'energy': 80,
            'bond': 35,
            'stage': 'familiar',
            'stage_label': '熟悉伙伴',
            'intensity': 'warm',
            'backoff_level': 0,
            'upset_turns': 0,
            'disgust_turns': 0,
            'last_emotion': 'warm',
            'last_proactive_ms': 0,
            'proactive_count_today': 0,
            'proactive_day_key': '',
            'degraded': True,
        }

    def _read_text(self, name: str, default: str = '') -> str:
        try:
            p = self.root / name
            return p.read_text(encoding='utf-8') if p.is_file() else default
        except OSError:
            return default

    def _write_text(self, name: str, content: str) -> None:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(content, encoding='utf-8')
        except OSError:
            pass

    def version(self) -> dict[str, Any]:
        return {'abi': 0, 'version': 'python-fallback', 'degraded': True}

    def snapshot(self) -> dict[str, Any]:
        return {
            'state': dict(self.state),
            'soul_md': self._read_text('SOUL.md'),
            'user_md': self._read_text('USER.md'),
            'memories': [],
            'thoughts': [],
            'diary': [],
            'episode_count': 0,
            'degraded': True,
        }

    def ingest_hook(self, _event: dict[str, Any]) -> dict[str, Any]:
        # Fail-closed on proactive triggers when degraded so we never spam the user.
        return {
            'triggered': False,
            'context': {
                'phase': 'idle',
                'work_streak_sec': 0,
                'recent_error_count': 0,
                'suppress_reason': None,
                'in_flow': False,
            },
            'candidate': None,
            'gate': None,
            'prompt': None,
            'degraded': True,
        }

    def prepare_chat(self, user_text: str, extra_context: str = '', is_backoff: bool = False) -> dict[str, Any]:
        soul = self._read_text('SOUL.md', '你是自然真诚的桌面伙伴，说话简短口语化。')
        user = self._read_text('USER.md', '')
        prompt = f'{soul.strip()}\n\n{user.strip()}\n\n{extra_context.strip()}'.strip()
        return {'system_prompt': prompt, 'is_backoff': is_backoff, 'state': dict(self.state), 'degraded': True}

    def commit_reply(self, raw_llm_output: str, meta: dict[str, Any]) -> dict[str, Any]:
        parsed = _extract_json_fallback(raw_llm_output)
        proactive = bool(meta.get('proactive', False))
        emotion = str((parsed or {}).get('emotion') or 'warm')
        bubbles = [
            str(b).strip()
            for b in ((parsed or {}).get('bubbles') or [])
            if isinstance(b, str) and b.strip() and not b.strip().startswith('{')
        ][:3]
        if not bubbles and not proactive:
            clean = (raw_llm_output or '').strip()
            if clean and '{' not in clean and '```' not in clean:
                bubbles = [clean[:60]]
            else:
                bubbles = ['嗯，我在听。']
        quick_replies = [] if emotion == 'disgust' else [
            str(q).strip() for q in ((parsed or {}).get('quick_replies') or []) if isinstance(q, str) and q.strip()
        ][:3]
        return {
            'reply': {
                'inner_thought': str((parsed or {}).get('inner_thought') or ''),
                'action': 'speak' if bubbles else 'silent_l0',
                'whisper_icon': str((parsed or {}).get('whisper_icon') or '💭'),
                'whisper_hint': str((parsed or {}).get('whisper_hint') or ''),
                'emotion': emotion,
                'bubbles': bubbles,
                'quick_replies': quick_replies,
                'state_delta': {'mood': 0, 'energy': 0, 'bond': 0},
                'resolved_disgust': False,
                'memory_note': '',
                'needs_retry': parsed is None,
            },
            'state': dict(self.state),
            'memory_added': False,
            'memories_count': 0,
            'degraded': True,
        }

    def prepare_sleep(self, _recent_transcript: str = '') -> str:
        return ''

    def commit_sleep(self, _raw_llm_output: str) -> dict[str, Any]:
        return {
            'diary_entry': {'id': '', 'ts_ms': 0, 'title': '', 'body': ''},
            'wake_bubble': '',
            'added_memories': 0,
            'user_md_updated': False,
            'needs_retry': False,
            'state': dict(self.state),
            'degraded': True,
        }

    def update_docs(self, **kwargs: Any) -> dict[str, Any]:
        if isinstance(kwargs.get('soul_md'), str):
            self._write_text('SOUL.md', kwargs['soul_md'])
        if isinstance(kwargs.get('user_md'), str):
            self._write_text('USER.md', kwargs['user_md'])
        return self.snapshot()


class PetSoul:
    """Crash-safe handle to a file-backed Rust PetSoulEngine with automatic Python fallback."""

    def __init__(self, data_dir: str | Path, config: dict[str, Any] | None = None, library_path: str = ''):
        self._data_dir = Path(data_dir)
        self._fallback = _FallbackSoul(self._data_dir)
        self._lib = _load_library(library_path)
        self._handle = None

        if self._lib is not None:
            try:
                dir_b = str(self._data_dir).encode('utf-8')
                cfg_b = json.dumps(config or {}, ensure_ascii=False).encode('utf-8')
                handle = self._lib.umeko_pet_soul_open(dir_b, len(dir_b), cfg_b, len(cfg_b))
                if handle:
                    self._handle = handle
                else:
                    _trip_runtime_fallback('open returned null handle', f'data_dir={self._data_dir}')
                    self._lib = None
            except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
                _trip_runtime_fallback(f'open: {type(exc).__name__}: {exc}', f'data_dir={self._data_dir}')
                self._lib = None

    @property
    def degraded(self) -> bool:
        return self._lib is None or self._handle is None or _RUNTIME_DISABLED

    def _call_native(self, op_name: str, invoke, fallback_fn):
        if self.degraded:
            return fallback_fn()
        view = _BytesView()
        try:
            ok = invoke(self._lib, self._handle, ctypes.byref(view))
            raw = ctypes.string_at(view.data, view.len).decode('utf-8') if view.data and view.len else '{}'
        except (OSError, ValueError, TypeError, UnicodeDecodeError, ctypes.ArgumentError) as exc:
            self._drop_native(f'{op_name}: {type(exc).__name__}: {exc}')
            return fallback_fn()
        finally:
            if view.handle and self._lib is not None:
                try:
                    self._lib.umeko_pet_soul_bytes_free(view.handle)
                except OSError:
                    pass
        try:
            data = json.loads(raw)
        except Exception as exc:
            self._drop_native(f'{op_name}: invalid JSON from native ({exc})')
            return fallback_fn()
        if not ok:
            self._drop_native(f'{op_name}: {data.get("error", "native call returned false")}')
            return fallback_fn()
        return data

    def _drop_native(self, reason: str) -> None:
        self.close()
        self._lib = None
        _trip_runtime_fallback(reason)

    def close(self) -> None:
        handle = getattr(self, '_handle', None)
        lib = getattr(self, '_lib', None)
        self._handle = None
        if handle and lib is not None:
            try:
                lib.umeko_pet_soul_close(handle)
            except OSError:
                pass

    def __enter__(self) -> 'PetSoul':
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    def version(self) -> dict[str, Any]:
        return self._call_native(
            'version',
            lambda lib, _h, vp: lib.umeko_pet_soul_version(vp),
            self._fallback.version,
        )

    def snapshot(self) -> dict[str, Any]:
        return self._call_native(
            'snapshot',
            lambda lib, h, vp: lib.umeko_pet_soul_snapshot(h, vp),
            self._fallback.snapshot,
        )

    def ingest_hook(self, event: dict[str, Any]) -> dict[str, Any]:
        payload = json.dumps(event, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'ingest_hook',
            lambda lib, h, vp: lib.umeko_pet_soul_ingest_hook(h, payload, len(payload), vp),
            lambda: self._fallback.ingest_hook(event),
        )

    def on_time_tick(self, *, umeko_active_recently: bool, user_typing: bool = False, dnd: bool = False) -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'time_tick',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'umeko_active_recently': umeko_active_recently,
            'user_typing': user_typing,
            'dnd': dnd,
        })

    def on_task_finished(self, *, session_id: str, title: str, elapsed_sec: int, status: str, summary: str = '') -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'umeko_task_finished',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'session_id': session_id,
            'title': title,
            'elapsed_sec': int(elapsed_sec),
            'status': status,
            'summary': summary,
        })

    def on_approval_waiting(self, *, session_id: str, title: str, waiting_sec: int) -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'umeko_approval_waiting',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'session_id': session_id,
            'title': title,
            'waiting_sec': int(waiting_sec),
        })

    def on_app_focus(self, focused: bool) -> dict[str, Any]:
        now_ms, hour, day_key = _now_fields()
        return self.ingest_hook({
            'type': 'umeko_app_focus',
            'now_ms': now_ms,
            'local_hour': hour,
            'day_key': day_key,
            'focused': focused,
        })

    def prepare_chat(self, user_text: str, *, extra_context: str = '', is_backoff: bool = False) -> dict[str, Any]:
        now_ms, hour, _ = _now_fields()
        payload = json.dumps({
            'user_text': user_text,
            'local_hour': hour,
            'now_ms': now_ms,
            'extra_context': extra_context,
            'is_backoff': is_backoff,
        }, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'prepare_chat',
            lambda lib, h, vp: lib.umeko_pet_soul_prepare_chat(h, payload, len(payload), vp),
            lambda: self._fallback.prepare_chat(user_text, extra_context, is_backoff),
        )

    def commit_reply(self, raw_llm_output: str, meta: dict[str, Any] | None = None) -> dict[str, Any]:
        now_ms, _, day_key = _now_fields()
        m = {'now_ms': now_ms, 'day_key': day_key, **(meta or {})}
        raw_b = (raw_llm_output or '').encode('utf-8')
        meta_b = json.dumps(m, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'commit_reply',
            lambda lib, h, vp: lib.umeko_pet_soul_commit_reply(h, raw_b, len(raw_b), meta_b, len(meta_b), vp),
            lambda: self._fallback.commit_reply(raw_llm_output, m),
        )

    def prepare_sleep(self, recent_transcript: str = '') -> str:
        t_b = (recent_transcript or '').encode('utf-8')
        res = self._call_native(
            'prepare_sleep',
            lambda lib, h, vp: lib.umeko_pet_soul_prepare_sleep(h, t_b, len(t_b), vp),
            lambda: {'prompt': self._fallback.prepare_sleep(recent_transcript)},
        )
        return str(res.get('prompt', ''))

    def commit_sleep(self, raw_llm_output: str) -> dict[str, Any]:
        now_ms, _, _ = _now_fields()
        raw_b = (raw_llm_output or '').encode('utf-8')
        return self._call_native(
            'commit_sleep',
            lambda lib, h, vp: lib.umeko_pet_soul_commit_sleep(h, raw_b, len(raw_b), now_ms, vp),
            lambda: self._fallback.commit_sleep(raw_llm_output),
        )

    def update_docs(self, **kwargs: Any) -> dict[str, Any]:
        now_ms, _, _ = _now_fields()
        payload = json.dumps({'now_ms': now_ms, **kwargs}, ensure_ascii=False).encode('utf-8')
        return self._call_native(
            'update_docs',
            lambda lib, h, vp: lib.umeko_pet_soul_update_docs(h, payload, len(payload), vp),
            lambda: self._fallback.update_docs(**kwargs),
        )
