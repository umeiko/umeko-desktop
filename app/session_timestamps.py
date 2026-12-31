"""Session last-run timestamp extraction and compact relative-time helpers."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path
import re

_TAIL_WINDOWS = (16384, 65536, 262144, 1048576)
_BACKWARD_CHUNK = 65536
_LINE_PREFIX_BYTES = 4096
_ACTIVITY_ENTRY_TYPES = frozenset(("message", "custom_message", "compaction"))
_ACTIVITY_CUSTOM_TYPES = frozenset(("umeko-compaction", "umeko-write-interrupted"))
_ACTIVITY_ROLES = frozenset(("user", "assistant", "toolResult", "bashExecution"))
_TYPE_RE = re.compile(r'"type"\s*:\s*"([^"]+)"')
_CUSTOM_TYPE_RE = re.compile(r'"customType"\s*:\s*"([^"]+)"')
_TIMESTAMP_RE = re.compile(r'"timestamp"\s*:\s*(?:"([^"]+)"|([0-9]+(?:\.[0-9]+)?))')


def normalize_epoch_ms(value) -> int:
    """Normalize epoch seconds, epoch milliseconds, or ISO-8601 strings to int ms."""
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        if not math.isfinite(value) or value <= 0:
            return 0
        # Values below 1e11 (~year 5138 in seconds, ~1973-03 in ms) are treated as seconds.
        return int(round(value * 1000)) if value < 1e11 else int(round(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            numeric = float(text)
        except ValueError:
            numeric = None
        if numeric is not None:
            return normalize_epoch_ms(numeric)
        try:
            parsed = datetime.fromisoformat(text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text)
        except ValueError:
            return 0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        ms = parsed.timestamp() * 1000
        return int(round(ms)) if math.isfinite(ms) and ms > 0 else 0
    return 0


def _entry_activity_ms(entry) -> tuple[bool, int]:
    """Return (is_activity, timestamp_ms) for a parsed Pi JSONL entry."""
    if not isinstance(entry, dict):
        return False, 0
    kind = entry.get("type")
    if kind in _ACTIVITY_ENTRY_TYPES:
        message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
        ts = normalize_epoch_ms(message.get("timestamp")) or normalize_epoch_ms(entry.get("timestamp"))
        return True, ts
    if kind == "custom" and entry.get("customType") in _ACTIVITY_CUSTOM_TYPES:
        data = entry.get("data") if isinstance(entry.get("data"), dict) else {}
        ts = normalize_epoch_ms(data.get("timestamp")) or normalize_epoch_ms(entry.get("timestamp"))
        return True, ts
    return False, 0


def _prefix_activity_ms(prefix_bytes: bytes) -> tuple[bool, int]:
    """Inspect the opening prefix of an oversized (>1 MiB) single JSONL line."""
    text = prefix_bytes.lstrip().decode("utf-8", errors="replace")
    if not text.startswith("{"):
        return False, 0
    type_match = _TYPE_RE.search(text)
    if not type_match:
        return False, 0
    kind = type_match.group(1)
    if kind in _ACTIVITY_ENTRY_TYPES:
        is_activity = True
    elif kind == "custom":
        custom_match = _CUSTOM_TYPE_RE.search(text)
        is_activity = bool(custom_match and custom_match.group(1) in _ACTIVITY_CUSTOM_TYPES)
    else:
        return False, 0
    if not is_activity:
        return False, 0
    for match in _TIMESTAMP_RE.finditer(text):
        raw_val = match.group(1) if match.group(1) is not None else match.group(2)
        ts = normalize_epoch_ms(raw_val)
        if ts > 0:
            return True, ts
    return True, 0


def _find_prev_line_start(handle, end_offset: int) -> int:
    """Locate the starting byte offset of the last non-empty line ending at or before end_offset."""
    pos = end_offset
    while pos > 0:
        step = min(pos, _BACKWARD_CHUNK)
        pos -= step
        handle.seek(pos)
        chunk = handle.read(step)
        idx = len(chunk) - 1
        while idx >= 0 and chunk[idx] in (10, 13, 32, 9):
            idx -= 1
        if idx >= 0:
            end_offset = pos + idx + 1
            nl = chunk.rfind(b"\n", 0, idx + 1)
            if nl != -1:
                return pos + nl + 1
            break
    else:
        return -1

    while pos > 0:
        step = min(pos, _BACKWARD_CHUNK)
        pos -= step
        handle.seek(pos)
        chunk = handle.read(step)
        nl = chunk.rfind(b"\n")
        if nl != -1:
            return pos + nl + 1
    return 0


def extract_messages_last_run_ms(messages) -> int:
    """Extract the most recent valid activity timestamp from in-memory message rows."""
    if not isinstance(messages, (list, tuple)):
        return 0
    for row in reversed(messages):
        if not isinstance(row, dict):
            continue
        role = row.get("role")
        if role and role not in _ACTIVITY_ROLES and row.get("customType") not in _ACTIVITY_CUSTOM_TYPES:
            continue
        for key in ("timestamp", "finishedAt", "createdAt"):
            ts = normalize_epoch_ms(row.get(key))
            if ts > 0:
                return ts
    return 0


def extract_jsonl_last_run_ms(path_str: str, *, fallback_to_mtime: bool = True) -> int | None:
    """Read the tail of a Pi JSONL transcript to determine its last activity timestamp.

    Expands the tail read window geometrically (16 KiB -> 64 KiB -> 256 KiB -> 1 MiB)
    so oversized final lines are parsed accurately rather than falling back to older
    lines at the start of the file. Ignores session headers, rename metadata, and
    corrupt/non-activity data; falls back to file mtime only when a real activity
    entry exists without a parsable timestamp. With fallback disabled, return
    None for such an entry and 0 for a transcript with no activity.
    """
    if not isinstance(path_str, str) or not path_str or "\0" in path_str:
        return 0
    try:
        path = Path(path_str)
        info = path.stat()
    except OSError:
        return 0
    size = info.st_size
    if size <= 0:
        return 0
    mtime_ms = (
        int(info.st_mtime_ns // 1_000_000)
        if getattr(info, "st_mtime_ns", 0) > 0
        else normalize_epoch_ms(info.st_mtime)
    )
    undated = mtime_ms if fallback_to_mtime else None
    try:
        with path.open("rb") as handle:
            for window in _TAIL_WINDOWS:
                read_size = min(size, window)
                truncated = read_size < size
                handle.seek(size - read_size)
                tail_raw = handle.read(read_size)
                lines = tail_raw.splitlines()
                if truncated and lines:
                    # Drop the leading partial slice; the next larger window will cover it.
                    lines = lines[1:]
                for raw in reversed(lines):
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        entry = json.loads(raw.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    is_activity, ts = _entry_activity_ms(entry)
                    if is_activity:
                        return ts if ts > 0 else undated
                if not truncated:
                    return 0

            # Even a 1 MiB tail held no complete activity line (e.g. a >1 MiB final line).
            # Walk back line-by-line from EOF inspecting each line's opening prefix only.
            cursor = size
            for _ in range(16):
                line_start = _find_prev_line_start(handle, cursor)
                if line_start < 0:
                    return 0
                handle.seek(line_start)
                prefix = handle.read(min(_LINE_PREFIX_BYTES, cursor - line_start))
                is_activity, ts = _prefix_activity_ms(prefix)
                if is_activity:
                    return ts if ts > 0 else undated
                if line_start == 0:
                    return 0
                cursor = line_start - 1
    except OSError:
        return 0
    return 0


def format_elapsed_compact(timestamp_ms: int, now_ms: int) -> str:
    """Compact elapsed-time label matching app/qml/sidebarTime.js."""
    ts = normalize_epoch_ms(timestamp_ms)
    now = normalize_epoch_ms(now_ms)
    if ts <= 0 or now <= 0:
        return ""
    diff_sec = max(0, (now - ts) // 1000)
    if diff_sec < 60:
        return "<1m"
    if diff_sec < 3600:
        return f"{diff_sec // 60}m"
    if diff_sec < 86400:
        return f"{diff_sec // 3600}h"
    if diff_sec < 7 * 86400:
        return f"{diff_sec // 86400}d"
    if diff_sec < 30 * 86400:
        return f"{diff_sec // (7 * 86400)}w"
    if diff_sec < 365 * 86400:
        months = min(11, max(1, diff_sec // (30 * 86400)))
        return f"{months}mo"
    return f"{diff_sec // (365 * 86400)}y"
