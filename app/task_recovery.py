"""Thread-safe atomic persistence for interrupted tasks and safe resume helpers."""
from __future__ import annotations

import copy
import inspect
import json
import logging
import math
import os
import threading
import time
import uuid
from pathlib import Path

LOG = logging.getLogger("umeko.task_recovery")

FILENAME = "interrupted-tasks.json"
SCHEMA_VERSION = 1
MAX_AGE_SECONDS = 24 * 60 * 60
MAX_FUTURE_SKEW_SECONDS = 300.0
MAX_RESUME_ATTEMPTS = 1
MAX_CONCURRENT_RESUMES = 8
MAX_STORED_TASKS = 64
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_HEADER_BYTES = 64 * 1024
MAX_PROMPT_CHARS = 32768
MAX_TITLE_CHARS = 200
MAX_QUEUED_INPUTS = 32
MAX_QUEUED_TEXT_CHARS = 16384
VALID_REASONS = ("running", "app_exit", "update_restart")
SAFE_FIELDS = (
    "sessionId",
    "sessionKey",
    "sessionFile",
    "workspace",
    "provider",
    "model",
    "title",
    "userPrompt",
    "queuedInputs",
    "awaitingApproval",
    "toolRunning",
    "startedAt",
    "updatedAt",
    "interruptReason",
    "resumeAttempts",
)


def is_batch_prompt(text: str) -> bool:
    return text.split(maxsplit=1)[:1] == ["/batch"]


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _clean_str(value, *, max_len: int | None = None, allow_newlines: bool = True) -> str:
    if not isinstance(value, str):
        return ""
    if "\0" in value:
        return ""
    if not allow_newlines:
        value = " ".join(value.split())
    if max_len is not None and len(value) > max_len:
        value = value[:max_len]
    return value


def _clean_path_str(value, *, max_len: int = 4096) -> str:
    if not isinstance(value, str):
        return ""
    if len(value) > max_len or _has_control_chars(value):
        return ""
    return value


def _clean_timestamp(value, fallback: float) -> float:
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return float(value)
    return float(fallback)


def sanitize_queued_inputs(items) -> list[dict[str, str]]:
    """Keep only safe text and delivery mode from pending queued follow-up inputs."""
    if not isinstance(items, (list, tuple)):
        return []
    cleaned: list[dict[str, str]] = []
    for item in items:
        if len(cleaned) >= MAX_QUEUED_INPUTS:
            break
        if isinstance(item, str):
            text = _clean_str(item, max_len=MAX_QUEUED_TEXT_CHARS).strip()
            mode = "followUp"
        elif isinstance(item, dict):
            text = _clean_str(item.get("text", ""), max_len=MAX_QUEUED_TEXT_CHARS).strip()
            raw_mode = item.get("mode", "followUp")
            mode = "steering" if raw_mode == "steering" else "followUp"
        else:
            continue
        if not text:
            continue
        cleaned.append({"text": text, "mode": mode})
    return cleaned


def verify_session_file_header(path: Path, expected_session_id: str) -> bool:
    """Verify the bounded first JSONL line is a Pi session header matching expected_session_id."""
    if not isinstance(expected_session_id, str) or not expected_session_id.strip():
        return False
    try:
        with path.open("rb") as handle:
            raw_line = handle.readline(MAX_HEADER_BYTES + 1)
        if not raw_line or len(raw_line) > MAX_HEADER_BYTES:
            return False
        header = json.loads(raw_line.decode("utf-8"))
        return (
            isinstance(header, dict)
            and header.get("type") == "session"
            and header.get("id") == expected_session_id
        )
    except (OSError, UnicodeError, ValueError):
        return False


def is_valid_session_file(
    profile_dir: Path,
    session_file: str,
    *,
    expected_session_id: str | None = None,
) -> bool:
    """Return True only when session_file is an existing .jsonl file inside <profile>/pi/sessions."""
    if not _clean_path_str(session_file) or not session_file.strip():
        return False
    try:
        sessions_root = (Path(profile_dir) / "pi" / "sessions").resolve()
        candidate = Path(session_file).resolve(strict=True)
        if not candidate.is_file():
            return False
        if candidate.suffix.lower() != ".jsonl":
            return False
        if not candidate.is_relative_to(sessions_root):
            return False
        if expected_session_id is not None:
            return verify_session_file_header(candidate, expected_session_id)
        return True
    except (OSError, RuntimeError, ValueError):
        return False


def sanitize_entry(raw, *, now: float | None = None) -> dict | None:
    """Project raw data strictly onto the safe metadata allowlist."""
    if not isinstance(raw, dict):
        return None
    session_id = _clean_str(raw.get("sessionId", ""), max_len=256, allow_newlines=False).strip()
    session_key = _clean_str(raw.get("sessionKey", ""), max_len=256, allow_newlines=False).strip()
    if not session_id and not session_key:
        return None
    clock_now = time.time() if now is None else float(now)
    started_at = _clean_timestamp(raw.get("startedAt"), clock_now)
    updated_at = _clean_timestamp(raw.get("updatedAt"), started_at)
    reason = raw.get("interruptReason", "running")
    if reason not in VALID_REASONS:
        reason = "running"
    raw_attempts = raw.get("resumeAttempts", 0)
    attempts = raw_attempts if type(raw_attempts) is int and raw_attempts >= 0 else 0
    return {
        "sessionId": session_id,
        "sessionKey": session_key,
        "sessionFile": _clean_path_str(raw.get("sessionFile", ""), max_len=4096),
        "workspace": _clean_path_str(raw.get("workspace", ""), max_len=4096),
        "provider": _clean_str(raw.get("provider", ""), max_len=256, allow_newlines=False),
        "model": _clean_str(raw.get("model", ""), max_len=256, allow_newlines=False),
        "title": _clean_str(raw.get("title", ""), max_len=MAX_TITLE_CHARS, allow_newlines=False),
        "userPrompt": _clean_str(raw.get("userPrompt", ""), max_len=MAX_PROMPT_CHARS),
        "queuedInputs": sanitize_queued_inputs(raw.get("queuedInputs")),
        "awaitingApproval": raw.get("awaitingApproval") is True,
        "toolRunning": raw.get("toolRunning") is True,
        "startedAt": started_at,
        "updatedAt": updated_at,
        "interruptReason": reason,
        "resumeAttempts": attempts,
    }


def build_resume_prompt(entry: dict, *, prompt_committed: bool = True, language: str = "zh") -> str:
    """Build a concise, safe continuation instruction for an interrupted Pi turn."""
    reason = entry.get("interruptReason", "running")
    tool_running = entry.get("toolRunning") is True
    user_prompt = _clean_str(entry.get("userPrompt", ""), max_len=MAX_PROMPT_CHARS).strip()

    if language == "en":
        reason_text = "an application update restart" if reason == "update_restart" else "an application restart or interruption"
        lines = [
            f"[Auto-Resume] The previous run was interrupted by {reason_text}. Please continue the previous task.",
        ]
        if tool_running:
            lines.append(
                "A tool call was in flight when interrupted; inspect the current workspace and file state first, "
                "and do not blindly repeat mutating or non-idempotent actions."
            )
        else:
            lines.append(
                "Inspect the current workspace and file state before repeating any mutating or non-idempotent action, "
                "and avoid redoing already-completed steps."
            )
        lines.append(
            "Honor all existing tool permission and approval policies. If the original task is already complete, summarize the result."
        )
        if not prompt_committed and user_prompt:
            lines.append("\nPrevious interrupted user request:\n" + user_prompt)
        return "\n".join(lines)

    reason_text = "应用更新重启" if reason == "update_restart" else "应用关闭或意外中断"
    lines = [
        f"[自动续接] 上一次任务因{reason_text}而中断，请继续完成原任务。",
    ]
    if tool_running:
        lines.append(
            "中断时有工具调用正在执行，请先检查当前工作区与文件状态，确认已生效的改动，切勿盲目重复执行修改文件或命令等非幂等操作。"
        )
    else:
        lines.append(
            "在重新执行任何修改文件、运行命令等非幂等操作前，请先检查当前工作区与文件状态，避免重复已完成步骤。"
        )
    lines.append("请严格遵守现有的工具权限与审批策略；如果原任务已经全部完成，直接总结结果即可。")
    if not prompt_committed and user_prompt:
        lines.append("\n上次中断前的用户请求：\n" + user_prompt)
    return "\n".join(lines)


def close_controller_with_reason(controller, reason: str = "app_exit") -> None:
    """Invoke controller.close(reason=...) when accepted, else controller.close()."""
    close_fn = controller.close
    try:
        sig = inspect.signature(close_fn)
    except (TypeError, ValueError):
        close_fn()
        return
    params = sig.parameters
    accepts_reason = (
        "reason" in params
        and params["reason"].kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    ) or any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())
    if accepts_reason:
        close_fn(reason=reason)
    else:
        close_fn()


class TaskRecoveryStore:
    """Thread-safe atomic store for active/interrupted tasks under a profile directory."""

    def __init__(self, directory: Path, *, clock=time.time):
        self.directory = Path(directory)
        self.path = self.directory / FILENAME
        self._lock = threading.RLock()
        self._clock = clock

    def _now(self) -> float:
        return float(self._clock())

    def _read_entries_locked(self) -> tuple[list[dict], bool]:
        """Read entries from disk. Returns (entries, had_corrupt_or_dirty_data)."""
        if not self.path.is_file():
            return [], False
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                LOG.warning(
                    "Recovery file %s exceeds %d bytes; ignoring oversized recovery state",
                    self.path,
                    MAX_FILE_BYTES,
                )
                return [], True
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, ValueError) as error:
            LOG.warning("Failed to parse %s (%s); ignoring corrupt recovery state", self.path, error)
            return [], True
        if isinstance(raw, dict):
            rows = raw.get("tasks")
            if not isinstance(rows, list):
                return [], True
        elif isinstance(raw, list):
            rows = raw
        else:
            return [], True
        entries: list[dict] = []
        dirty = not isinstance(raw, dict) or raw.get("version") != SCHEMA_VERSION
        if len(rows) > MAX_STORED_TASKS:
            rows = rows[:MAX_STORED_TASKS]
            dirty = True
        now = self._now()
        for row in rows:
            cleaned = sanitize_entry(row, now=now)
            if cleaned is None:
                dirty = True
                continue
            if not isinstance(row, dict) or set(row) - set(SAFE_FIELDS):
                dirty = True
            entries.append(cleaned)
        return entries, dirty

    def _write_entries_locked(self, entries: list[dict]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        now = self._now()
        sanitized = []
        for entry in entries:
            cleaned = sanitize_entry(entry, now=now)
            if cleaned is not None:
                sanitized.append(cleaned)
        if len(sanitized) > MAX_STORED_TASKS:
            sanitized.sort(key=lambda row: row.get("updatedAt", 0.0), reverse=True)
            sanitized = sanitized[:MAX_STORED_TASKS]
        payload = {"version": SCHEMA_VERSION, "tasks": sanitized}
        text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        temp = self.directory / f".{self.path.name}.{uuid.uuid4().hex}.tmp"
        try:
            with temp.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(text)
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except OSError:
                    pass
            os.replace(temp, self.path)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    @staticmethod
    def _find_index(entries: list[dict], session_id: str, session_key: str = "") -> int | None:
        if session_id:
            for idx, entry in enumerate(entries):
                if entry.get("sessionId") == session_id:
                    return idx
        if session_key:
            for idx, entry in enumerate(entries):
                if entry.get("sessionKey") == session_key:
                    return idx
        return None

    def has_pending(self) -> bool:
        with self._lock:
            if not self.path.is_file():
                return False
            entries, _ = self._read_entries_locked()
            return bool(entries)

    def list_entries(self) -> list[dict]:
        with self._lock:
            entries, _ = self._read_entries_locked()
            return copy.deepcopy(entries)

    def get(self, session_id: str, *, session_key: str = "") -> dict | None:
        with self._lock:
            entries, _ = self._read_entries_locked()
            idx = self._find_index(entries, session_id, session_key)
            return copy.deepcopy(entries[idx]) if idx is not None else None

    def record_turn_started(
        self,
        session_id: str,
        *,
        session_key: str = "",
        session_file: str = "",
        workspace: str = "",
        provider: str = "",
        model: str = "",
        title: str = "",
        user_prompt: str = "",
        queued_inputs=None,
        awaiting_approval: bool = False,
        tool_running: bool = False,
        preserve_prompt: bool = False,
    ) -> dict | None:
        with self._lock:
            entries, _ = self._read_entries_locked()
            now = self._now()
            idx = self._find_index(entries, session_id, session_key)
            existing = entries[idx] if idx is not None else {}
            prompt_value = (
                existing.get("userPrompt", "")
                if preserve_prompt and existing.get("userPrompt")
                else user_prompt
            )
            entry = sanitize_entry(
                {
                    "sessionId": session_id or existing.get("sessionId", ""),
                    "sessionKey": session_key or existing.get("sessionKey", ""),
                    "sessionFile": session_file or existing.get("sessionFile", ""),
                    "workspace": workspace if workspace is not None else existing.get("workspace", ""),
                    "provider": provider or existing.get("provider", ""),
                    "model": model or existing.get("model", ""),
                    "title": title or existing.get("title", ""),
                    "userPrompt": prompt_value,
                    "queuedInputs": list(queued_inputs) if queued_inputs is not None else existing.get("queuedInputs", []),
                    "awaitingApproval": bool(awaiting_approval),
                    "toolRunning": bool(tool_running),
                    "startedAt": existing.get("startedAt", now),
                    "updatedAt": now,
                    "interruptReason": "running",
                    "resumeAttempts": existing.get("resumeAttempts", 0),
                },
                now=now,
            )
            if entry is None:
                return None
            if idx is not None:
                entries[idx] = entry
            else:
                entries.append(entry)
            self._write_entries_locked(entries)
            return copy.deepcopy(entry)

    def bind_session(
        self,
        old_id: str,
        session_id: str,
        *,
        session_key: str = "",
        session_file: str = "",
        workspace: str | None = None,
        title: str | None = None,
        provider: str | None = None,
        model: str | None = None,
    ) -> bool:
        with self._lock:
            entries, _ = self._read_entries_locked()
            idx = self._find_index(entries, old_id, session_key)
            if idx is None and session_id and session_id != old_id:
                idx = self._find_index(entries, session_id, session_key)
            if idx is None:
                return False
            current = entries[idx]
            updated = dict(current)
            if session_id:
                updated["sessionId"] = session_id
            if session_key:
                updated["sessionKey"] = session_key
            if session_file:
                updated["sessionFile"] = session_file
            if workspace is not None:
                updated["workspace"] = workspace
            if title:
                updated["title"] = title
            if provider:
                updated["provider"] = provider
            if model:
                updated["model"] = model
            now = self._now()
            cleaned = sanitize_entry(updated, now=now)
            if cleaned is None:
                return False
            changed = any(
                cleaned[k] != current[k]
                for k in ("sessionId", "sessionKey", "sessionFile", "workspace", "title", "provider", "model")
            )
            if not changed:
                return False
            cleaned["updatedAt"] = now
            entries[idx] = cleaned
            self._write_entries_locked(entries)
            return True

    def update_state(
        self,
        session_id: str,
        *,
        session_key: str = "",
        session_file: str | None = None,
        awaiting_approval: bool | None = None,
        tool_running: bool | None = None,
        queued_inputs=None,
        title: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        workspace: str | None = None,
    ) -> bool:
        with self._lock:
            entries, _ = self._read_entries_locked()
            idx = self._find_index(entries, session_id, session_key)
            if idx is None:
                return False
            current = entries[idx]
            updated = dict(current)
            if session_file is not None and session_file:
                updated["sessionFile"] = session_file
            if awaiting_approval is not None:
                updated["awaitingApproval"] = bool(awaiting_approval)
            if tool_running is not None:
                updated["toolRunning"] = bool(tool_running)
            if queued_inputs is not None:
                updated["queuedInputs"] = sanitize_queued_inputs(queued_inputs)
            if title is not None and title:
                updated["title"] = title
            if provider is not None and provider:
                updated["provider"] = provider
            if model is not None and model:
                updated["model"] = model
            if workspace is not None:
                updated["workspace"] = workspace
            now = self._now()
            cleaned = sanitize_entry(updated, now=now)
            if cleaned is None:
                return False
            changed = any(
                cleaned[k] != current[k]
                for k in SAFE_FIELDS
                if k != "updatedAt"
            )
            if not changed:
                return False
            cleaned["updatedAt"] = now
            entries[idx] = cleaned
            self._write_entries_locked(entries)
            return True

    def clear_session(self, session_id: str, *, session_key: str = "") -> bool:
        with self._lock:
            if not self.path.is_file():
                return False
            entries, _ = self._read_entries_locked()
            remaining = [
                entry
                for entry in entries
                if not (
                    (session_id and entry.get("sessionId") == session_id)
                    or (session_key and entry.get("sessionKey") == session_key)
                )
            ]
            if len(remaining) == len(entries):
                return False
            self._write_entries_locked(remaining)
            return True

    def clear_sessions(self, session_ids) -> bool:
        ids = {sid for sid in session_ids if isinstance(sid, str) and sid}
        if not ids:
            return False
        with self._lock:
            if not self.path.is_file():
                return False
            entries, _ = self._read_entries_locked()
            remaining = [entry for entry in entries if entry.get("sessionId") not in ids]
            if len(remaining) == len(entries):
                return False
            self._write_entries_locked(remaining)
            return True

    def mark_shutdown(self, active_snapshots: list[dict], *, reason: str = "app_exit") -> list[dict]:
        """Mark still-running active sessions for shutdown/update restart and flush atomically."""
        if reason not in ("app_exit", "update_restart"):
            reason = "app_exit"
        with self._lock:
            if not active_snapshots and not self.path.is_file():
                return []
            entries, _ = self._read_entries_locked()
            now = self._now()
            changed = False
            for snap in active_snapshots:
                if not isinstance(snap, dict):
                    continue
                sid = _clean_str(snap.get("sessionId", ""), max_len=256, allow_newlines=False).strip()
                skey = _clean_str(snap.get("sessionKey", ""), max_len=256, allow_newlines=False).strip()
                if not sid and not skey:
                    continue
                idx = self._find_index(entries, sid, skey)
                existing = entries[idx] if idx is not None else {}
                # A queued message can be the last visible user message at shutdown.
                prompt = existing.get("userPrompt", "")
                if not is_batch_prompt(prompt):
                    prompt = snap.get("userPrompt") or prompt
                merged = sanitize_entry(
                    {
                        "sessionId": sid or existing.get("sessionId", ""),
                        "sessionKey": skey or existing.get("sessionKey", ""),
                        "sessionFile": snap.get("sessionFile") or existing.get("sessionFile", ""),
                        "workspace": snap["workspace"] if "workspace" in snap else existing.get("workspace", ""),
                        "provider": snap.get("provider") or existing.get("provider", ""),
                        "model": snap.get("model") or existing.get("model", ""),
                        "title": snap.get("title") or existing.get("title", ""),
                        "userPrompt": prompt,
                        "queuedInputs": snap["queuedInputs"] if "queuedInputs" in snap else existing.get("queuedInputs", []),
                        "awaitingApproval": bool(snap.get("awaitingApproval", existing.get("awaitingApproval", False))),
                        "toolRunning": bool(snap.get("toolRunning", existing.get("toolRunning", False))),
                        "startedAt": existing.get("startedAt", snap.get("startedAt", now)),
                        "updatedAt": now,
                        "interruptReason": reason,
                        "resumeAttempts": existing.get("resumeAttempts", 0),
                    },
                    now=now,
                )
                if merged is None:
                    continue
                if idx is not None:
                    entries[idx] = merged
                else:
                    entries.append(merged)
                changed = True
            if changed:
                self._write_entries_locked(entries)
            return copy.deepcopy(entries)

    def load_actionable(
        self,
        *,
        max_age_seconds: float = MAX_AGE_SECONDS,
        max_attempts: int = MAX_RESUME_ATTEMPTS,
        prune: bool = True,
    ) -> list[dict]:
        """Load valid interrupted tasks sorted by most recently updated, pruning stale/unsafe entries."""
        with self._lock:
            if not self.path.is_file():
                return []
            entries, dirty = self._read_entries_locked()
            now = self._now()
            by_session: dict[str, dict] = {}
            pruned = dirty
            for entry in entries:
                sid = entry.get("sessionId", "")
                sfile = entry.get("sessionFile", "")
                # Batch snapshots are history only. Never send the parent
                # a generic continuation with its normal write tools enabled.
                if is_batch_prompt(entry.get("userPrompt", "")):
                    pruned = True
                    continue
                if not sid or sid.startswith("pending-"):
                    pruned = True
                    continue
                if not is_valid_session_file(self.directory, sfile, expected_session_id=sid):
                    pruned = True
                    continue
                updated_at = entry.get("updatedAt", 0.0)
                if (
                    not math.isfinite(updated_at)
                    or (now - updated_at) > max_age_seconds
                    or updated_at > now + MAX_FUTURE_SKEW_SECONDS
                ):
                    pruned = True
                    continue
                if entry.get("resumeAttempts", 0) >= max_attempts:
                    pruned = True
                    continue
                existing = by_session.get(sid)
                if existing is not None:
                    pruned = True
                    if updated_at >= existing.get("updatedAt", 0.0):
                        by_session[sid] = entry
                else:
                    by_session[sid] = entry
            actionable = sorted(by_session.values(), key=lambda row: row.get("updatedAt", 0.0), reverse=True)
            if prune and (pruned or len(actionable) != len(entries)):
                self._write_entries_locked(actionable)
            return copy.deepcopy(actionable)

    def mark_resume_attempt(self, session_id: str, *, max_attempts: int = MAX_RESUME_ATTEMPTS) -> dict | None:
        """Atomically increment resumeAttempts before launching a resumed turn."""
        with self._lock:
            entries, _ = self._read_entries_locked()
            idx = self._find_index(entries, session_id)
            if idx is None:
                return None
            entry = entries[idx]
            if entry.get("resumeAttempts", 0) >= max_attempts:
                return None
            now = self._now()
            entry = {
                **entry,
                "resumeAttempts": int(entry.get("resumeAttempts", 0)) + 1,
                "interruptReason": "running",
                "updatedAt": now,
            }
            entries[idx] = entry
            self._write_entries_locked(entries)
            return copy.deepcopy(entry)
