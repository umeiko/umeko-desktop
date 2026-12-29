"""Centralized runtime status and fallback diagnostics for native Rust modules.

Every optional or native Rust component (DLL or helper executable) reports its
load/spawn/runtime state here. When a Rust module is missing, disabled, fails
to load, lacks expected ABI symbols, or trips a runtime fallback, Umeko keeps
running on its safe fallback path and surfaces structured developer diagnostics
in the About page.
"""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import platform
import sys
import threading


MODULE_SPECS = (
    {
        'id': 'umeko-core',
        'title': 'umeko-core（核心文本 / Markdown / 链接与语法高亮）',
        'titleEn': 'umeko-core (text, Markdown, link scan & syntax highlight)',
        'kind': 'dll',
        'fallback': '已回退至 Python 内置实现（Pygments / 正则 / Qt Markdown）',
        'fallbackEn': 'Fell back to built-in Python (Pygments / regex / Qt Markdown)',
    },
    {
        'id': 'transcript-worker',
        'title': 'transcript-worker（会话历史扫描服务）',
        'titleEn': 'transcript-worker (transcript scanner service)',
        'kind': 'exe',
        'fallback': '已回退至 Python 内置 JSONL 扫描器',
        'fallbackEn': 'Fell back to built-in Python JSONL scanner',
    },
    {
        'id': 'pet-speech',
        'title': 'pet-speech（桌宠语音合成引擎）',
        'titleEn': 'pet-speech (desktop pet speech synthesizer)',
        'kind': 'dll',
        'fallback': '已回退至静默模式（桌宠气泡照常展示，无合成语音）',
        'fallbackEn': 'Fell back to silent mode (pet speech bubbles remain active)',
    },
    {
        'id': 'command-host',
        'title': 'command-host（原生命令宿主）',
        'titleEn': 'command-host (native command host)',
        'kind': 'exe',
        'fallback': '已回退至 Python / Node 内置命令执行宿主',
        'fallbackEn': 'Fell back to built-in Python / Node command host',
    },
    {
        'id': 'system-snapshot',
        'title': 'system-snapshot（系统状态采集器）',
        'titleEn': 'system-snapshot (system snapshot collector)',
        'kind': 'exe',
        'fallback': '已降级（system.get 将返回采集不可用状态）',
        'fallbackEn': 'Degraded (system.get reports collector unavailable)',
    },
    {
        'id': 'local-capabilities',
        'title': 'local-capabilities（本地能力与资产管理器）',
        'titleEn': 'local-capabilities (local engine & asset manager)',
        'kind': 'exe',
        'fallback': '已降级（本地引擎/权重管理操作暂不可用）',
        'fallbackEn': 'Degraded (local engine & asset management unavailable)',
    },
)

_SPEC_BY_ID = {spec['id']: spec for spec in MODULE_SPECS}
_LOCK = threading.RLock()
_STATES: dict[str, dict] = {}
_LISTENERS: list = []

_ENV_KEYS = (
    'UMEKO_DISABLE_NATIVE_CORE',
    'UMEKO_CORE_RUNTIME_DIR',
    'UMEKO_DISABLE_TRANSCRIPT_WORKER',
    'UMEKO_TRANSCRIPT_WORKER_BIN',
    'UMEKO_DISABLE_PET_SPEECH',
    'UMEKO_PET_SPEECH_RUNTIME_DIR',
    'UMEKO_DISABLE_COMMAND_HOST',
    'QSG_RENDER_LOOP',
)


def _now_stamp() -> str:
    return datetime.now().astimezone().strftime('%Y-%m-%d %H:%M:%S')


def _base_entry(module_id: str) -> dict:
    spec = _SPEC_BY_ID.get(module_id) or {
        'id': module_id,
        'title': module_id,
        'titleEn': module_id,
        'kind': 'native',
        'fallback': '已回退至内置实现',
        'fallbackEn': 'Fell back to built-in implementation',
    }
    return {
        'id': spec['id'],
        'title': spec['title'],
        'titleEn': spec['titleEn'],
        'kind': spec['kind'],
        'status': 'unknown',
        'stage': '',
        'path': '',
        'fallback': spec['fallback'],
        'fallbackEn': spec['fallbackEn'],
        'reason': '',
        'detail': '',
        'failures': 0,
        'updatedAt': '',
    }


def _notify():
    with _LOCK:
        listeners = list(_LISTENERS)
    for callback in listeners:
        try:
            callback()
        except Exception:
            pass


def subscribe(callback) -> None:
    with _LOCK:
        if callback not in _LISTENERS:
            _LISTENERS.append(callback)


def unsubscribe(callback) -> None:
    with _LOCK:
        if callback in _LISTENERS:
            _LISTENERS.remove(callback)


def reset(module_id: str | None = None) -> None:
    changed = False
    with _LOCK:
        if module_id is None:
            if _STATES:
                _STATES.clear()
                changed = True
        elif module_id in _STATES:
            del _STATES[module_id]
            changed = True
    if changed:
        _notify()


def record_ok(module_id: str, *, path: str | Path = '', detail: str = '', preserve_fallback: bool = False) -> None:
    changed = False
    path_str = str(path) if path else ''
    with _LOCK:
        current = _STATES.get(module_id)
        if preserve_fallback and current is not None and current.get('status') == 'fallback':
            return
        entry = dict(current) if current is not None else _base_entry(module_id)
        updated = {
            **entry,
            'status': 'active',
            'stage': '',
            'path': path_str or entry.get('path', ''),
            'reason': '',
            'detail': detail,
            'updatedAt': _now_stamp(),
        }
        if current is None or any(
            current.get(k) != updated.get(k) for k in ('status', 'stage', 'path', 'reason', 'detail')
        ):
            _STATES[module_id] = updated
            changed = True
    if changed:
        _notify()


def record_fallback(
    module_id: str,
    *,
    stage: str,
    reason: str,
    path: str | Path = '',
    detail: str = '',
    increment_failures: bool = True,
) -> None:
    changed = False
    path_str = str(path) if path else ''
    with _LOCK:
        current = _STATES.get(module_id)
        entry = dict(current) if current is not None else _base_entry(module_id)
        failures = int(entry.get('failures', 0)) + (1 if increment_failures else 0)
        updated = {
            **entry,
            'status': 'fallback',
            'stage': str(stage or 'unknown'),
            'path': path_str or entry.get('path', ''),
            'reason': str(reason or 'Native module unavailable')[:400],
            'detail': str(detail or '')[:1200],
            'failures': failures,
            'updatedAt': _now_stamp(),
        }
        if current is None or any(
            current.get(k) != updated.get(k)
            for k in ('status', 'stage', 'path', 'reason', 'detail', 'failures')
        ):
            _STATES[module_id] = updated
            changed = True
    if changed:
        _notify()


def _expected_exe(root: Path, bundle_subdir: str, build_subdir: str, stem: str) -> Path:
    bundle = getattr(sys, '_MEIPASS', None)
    executable = stem + ('.exe' if os.name == 'nt' else '')
    directory = (Path(bundle) / bundle_subdir) if bundle else (root / build_subdir)
    return directory / executable


def probe_all(root: Path | None = None) -> None:
    """Inspect all Rust modules without spawning subprocesses for lazy executables."""
    base_root = Path(root) if root is not None else Path(__file__).resolve().parents[1]

    # 1. umeko-core (DLL)
    with _LOCK:
        core_state = _STATES.get('umeko-core', {}).get('status', 'unknown')
    if core_state == 'unknown':
        try:
            from . import native_core
            native_core.available()
        except Exception as exc:
            record_fallback('umeko-core', stage='load', reason=f'{type(exc).__name__}: {exc}')

    # 2. pet-speech (DLL)
    with _LOCK:
        pet_state = _STATES.get('pet-speech', {}).get('status', 'unknown')
    if pet_state == 'unknown':
        try:
            from . import pet_voice
            pet_voice.available()
        except Exception as exc:
            record_fallback('pet-speech', stage='load', reason=f'{type(exc).__name__}: {exc}')

    # 3. transcript-worker (EXE)
    with _LOCK:
        worker_state = _STATES.get('transcript-worker', {}).get('status', 'unknown')
    if worker_state == 'unknown':
        try:
            from . import transcript_worker
            transcript_worker.find_executable()
        except Exception as exc:
            record_fallback('transcript-worker', stage='load', reason=f'{type(exc).__name__}: {exc}')

    # 4. command-host (EXE)
    with _LOCK:
        cmd_state = _STATES.get('command-host', {}).get('status', 'unknown')
    if cmd_state == 'unknown':
        if os.environ.get('UMEKO_DISABLE_COMMAND_HOST') == '1':
            record_fallback(
                'command-host',
                stage='disabled',
                reason='Disabled by environment variable UMEKO_DISABLE_COMMAND_HOST=1',
            )
        else:
            exe = _expected_exe(base_root, 'command-host', 'build/command-host', 'umeko-command-host')
            if exe.is_file():
                record_ok('command-host', path=exe, detail='Executable present', preserve_fallback=True)
            else:
                record_fallback(
                    'command-host',
                    stage='missing',
                    path=exe,
                    reason='Native executable not found',
                    detail=f'Expected path: {exe}',
                    increment_failures=False,
                )

    # 5. system-snapshot (EXE)
    with _LOCK:
        snap_state = _STATES.get('system-snapshot', {}).get('status', 'unknown')
    if snap_state == 'unknown':
        exe = _expected_exe(base_root, 'system-snapshot', 'build/system-snapshot', 'umeko-system-snapshot')
        if exe.is_file():
            record_ok('system-snapshot', path=exe, detail='Executable present', preserve_fallback=True)
        else:
            record_fallback(
                'system-snapshot',
                stage='missing',
                path=exe,
                reason='Native executable not found',
                detail=f'Expected path: {exe}',
                increment_failures=False,
            )

    # 6. local-capabilities (EXE)
    with _LOCK:
        cap_state = _STATES.get('local-capabilities', {}).get('status', 'unknown')
    if cap_state == 'unknown':
        exe = _expected_exe(base_root, 'local-capabilities', 'build/local-capabilities', 'umeko-local-capabilities')
        if exe.is_file():
            record_ok('local-capabilities', path=exe, detail='Executable present', preserve_fallback=True)
        else:
            record_fallback(
                'local-capabilities',
                stage='missing',
                path=exe,
                reason='Native executable not found',
                detail=f'Expected path: {exe}',
                increment_failures=False,
            )


def snapshot(root: Path | None = None, *, probe: bool = True) -> list[dict]:
    if probe:
        probe_all(root)
    with _LOCK:
        ordered_ids = [spec['id'] for spec in MODULE_SPECS]
        for extra_id in _STATES:
            if extra_id not in ordered_ids:
                ordered_ids.append(extra_id)
        return [dict(_STATES.get(mid) or _base_entry(mid)) for mid in ordered_ids]


def fallbacks(root: Path | None = None, *, probe: bool = True) -> list[dict]:
    return [row for row in snapshot(root, probe=probe) if row.get('status') == 'fallback']


def debug_report(info: dict | None = None, root: Path | None = None, *, probe: bool = True) -> str:
    rows = snapshot(root, probe=probe)
    failed = [row for row in rows if row.get('status') == 'fallback']
    lines = ['=== Umeko Native Rust Module Diagnostics ===']
    if isinstance(info, dict) and info:
        version = info.get('version', '')
        commit = info.get('commit', '')
        dirty = ' (dirty)' if info.get('dirty') else ''
        lines.append(f"App: {info.get('name', 'Umeko')} v{version} | {info.get('buildType', '')} | commit={commit}{dirty}")
        lines.append(f"Build: {info.get('buildPlatform', '')} | builtAt={info.get('builtAt', '')}")
    lines.append(
        f"Host: {platform.platform()} | arch={platform.machine()} | python={platform.python_version()} | "
        f"frozen={bool(getattr(sys, 'frozen', False))}"
    )
    meipass = getattr(sys, '_MEIPASS', '')
    if meipass:
        lines.append(f"Bundle(_MEIPASS): {meipass}")
    lines.append(f"Summary: {len(failed)}/{len(rows)} native Rust module(s) in fallback")

    env_active = [f'{k}={os.environ[k]}' for k in _ENV_KEYS if k in os.environ]
    if env_active:
        lines.append('Env: ' + ', '.join(env_active))

    lines.append('')
    for row in rows:
        status = row.get('status', 'unknown').upper()
        stage = row.get('stage') or '-'
        lines.append(f"[{status}] {row['id']} (stage={stage}, failures={row.get('failures', 0)})")
        if row.get('path'):
            try:
                exists = Path(row['path']).is_file()
            except OSError:
                exists = False
            lines.append(f"  path: {row['path']} (exists={exists})")
        if row.get('status') == 'fallback':
            lines.append(f"  fallback: {row.get('fallback', '')}")
            if row.get('reason'):
                lines.append(f"  reason: {row['reason']}")
        if row.get('detail'):
            lines.append(f"  detail: {row['detail']}")
        if row.get('updatedAt'):
            lines.append(f"  updatedAt: {row['updatedAt']}")
    return '\n'.join(lines)
