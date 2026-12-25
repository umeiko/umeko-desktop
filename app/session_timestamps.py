"""Session last-run timestamp extraction and compact relative-time helpers."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import math
from pathlib import Path

_TAIL_BYTES = 16384
_HEAD_BYTES = 4096
_ACTIVITY_ENTRY_TYPES = frozenset(("message", "custom_message", "compaction"))
_ACTIVITY_CUSTOM_TYPES = frozenset(("umeko-compaction", "umeko-write-interrupted"))
_ACTIVITY_ROLES = frozenset(("user", "assistant", "toolResult", "bashExecution"))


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


def extract_jsonl_last_run_ms(path_str: str) -> int:
    """Read the tail of a Pi JSONL transcript to determine its last activity timestamp.

    Ignores pure session headers and rename-only metadata lines so never-run
    blank transcripts return 0. Falls back to file mtime only when activity
    lines exist without parsable timestamps (e.g. truncated giant tail lines or
    legacy synthetic fixtures).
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
    mtime_ms = int(info.st_mtime_ns // 1_000_000) if getattr(info, "st_mtime_ns", 0) > 0 else normalize_epoch_ms(info.st_mtime)
    saw_activity = False
    truncated_tail = size > _TAIL_BYTES
    try:
        with path.open("rb") as handle:
            if truncated_tail:
                handle.seek(size - _TAIL_BYTES)
            tail_raw = handle.read(_TAIL_BYTES)
            lines = tail_raw.splitlines()
            if truncated_tail and lines:
                # First slice may start mid-line when seeking into the middle of a file.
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
                    saw_activity = True
                    if ts > 0:
                        return ts
            if saw_activity:
                return mtime_ms
            if truncated_tail:
                # A single activity entry may exceed _TAIL_BYTES. Check the start
                # of the file to confirm there is activity beyond the session header.
                handle.seek(0)
                head_lines = [line.strip() for line in handle.read(_HEAD_BYTES).splitlines() if line.strip()]
                if len(head_lines) >= 2:
                    for raw in head_lines[1:]:
                        try:
                            entry = json.loads(raw.decode("utf-8", errors="replace"))
                        except ValueError:
                            # Second line is itself larger than _HEAD_BYTES -> real content.
                            return mtime_ms
                        is_activity, ts = _entry_activity_ms(entry)
                        if is_activity:
                            return ts if ts > 0 else mtime_ms
                    return mtime_ms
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
