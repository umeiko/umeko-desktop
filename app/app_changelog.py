"""Offline version, build metadata, and bundled local release changelog reader."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
import sys

from .project_info import VERSION

DEFAULT_LIMIT = 5
MIN_LIMIT = 1
MAX_LIMIT = 20
DEFAULT_MAX_CHARS = 12000
MIN_MAX_CHARS = 500
MAX_MAX_CHARS = 32000
TRUNCATION_SUFFIX = "\n... (truncated)"

_SEMVER_RE = re.compile(
    r"^[vV]?(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$",
    re.ASCII,
)


@dataclass(frozen=True)
class ReleaseEntry:
    version: str
    key: tuple
    title: str
    notes: str
    path: Path


def version_key(value: str):
    """Parse a semantic version tag into a sortable tuple, or None if invalid."""
    match = _SEMVER_RE.fullmatch(str(value).strip())
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    prerelease = (
        tuple((0, int(part)) if part.isdigit() else (1, part) for part in pre.split("."))
        if pre
        else ()
    )
    return int(major), int(minor), int(patch or 0), 0 if pre else 1, prerelease


def normalize_version(value: str) -> str:
    """Trim whitespace and an optional leading v/V prefix."""
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] in ("v", "V") and text[1].isdigit():
        return text[1:]
    return text


def _extract_title(notes: str, version: str) -> str:
    for line in notes.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            heading = stripped.lstrip("#").strip()
            if heading:
                return heading
        break
    return f"Umeko {version}"


def _truncate_text(text: str, max_length: int) -> tuple[str, bool]:
    if not text:
        return "", False
    if max_length <= 0:
        return "", True
    if len(text) <= max_length:
        return text, False
    if max_length <= len(TRUNCATION_SUFFIX):
        return "", True
    cutoff = max_length - len(TRUNCATION_SUFFIX)
    head = text[:cutoff]
    last_newline = head.rfind("\n")
    if last_newline >= cutoff // 2:
        head = head[:last_newline]
    return head.rstrip() + TRUNCATION_SUFFIX, True


def load_local_releases(root: Path | str) -> list[ReleaseEntry]:
    """Load and semantically sort bundled docs/releases/v*.md notes (newest first)."""
    releases_dir = Path(root) / "docs" / "releases"
    if not releases_dir.is_dir():
        return []
    seen: dict[tuple, ReleaseEntry] = {}
    try:
        candidates = sorted(releases_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for path in candidates:
        if not path.is_file() or path.suffix.lower() != ".md":
            continue
        if not path.name[:1].lower() == "v":
            continue
        key = version_key(path.stem)
        if key is None or key in seen:
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        notes = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
        version = normalize_version(path.stem)
        seen[key] = ReleaseEntry(
            version=version,
            key=key,
            title=_extract_title(notes, version),
            notes=notes,
            path=path,
        )
    return sorted(seen.values(), key=lambda item: item.key, reverse=True)


def read_build_metadata(
    root: Path | str,
    *,
    current_version: str = VERSION,
    packaged: bool | None = None,
) -> dict:
    """Read local build-info.json metadata when present and matching current version."""
    base = Path(root)
    is_packaged = bool(getattr(sys, "frozen", False)) if packaged is None else bool(packaged)
    candidates = [base / "build-info.json"] if is_packaged else [base / "build" / "build-info.json", base / "build-info.json"]
    expected_version = normalize_version(current_version)
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if "version" in data and normalize_version(str(data["version"])) != expected_version:
            continue
        return dict(data)
    return {}


def read_version_and_changelog(
    root: Path | str,
    *,
    kernel_version: str = "",
    version: str = "",
    limit: int = DEFAULT_LIMIT,
    include_notes: bool = True,
    max_chars: int = DEFAULT_MAX_CHARS,
    current_version: str | None = None,
    packaged: bool | None = None,
) -> dict:
    """Return structured Umeko version, build metadata, and bounded local release notes."""
    if not isinstance(version, str):
        raise ValueError("version must be string")
    if type(limit) is not int:
        raise ValueError("limit must be integer")
    if type(include_notes) is not bool:
        raise ValueError("includeNotes must be boolean")
    if type(max_chars) is not int:
        raise ValueError("maxChars must be integer")

    clamped_limit = max(MIN_LIMIT, min(MAX_LIMIT, limit))
    clamped_max_chars = max(MIN_MAX_CHARS, min(MAX_MAX_CHARS, max_chars))
    is_packaged = bool(getattr(sys, "frozen", False)) if packaged is None else bool(packaged)
    umeko_version = normalize_version(VERSION if current_version is None else str(current_version))

    entries = load_local_releases(root)
    by_version = {entry.version: entry for entry in entries}
    by_key = {entry.key: entry for entry in entries}

    def find_entry(raw_version: str) -> ReleaseEntry | None:
        normalized = normalize_version(raw_version)
        if normalized in by_version:
            return by_version[normalized]
        key = version_key(normalized)
        return by_key.get(key) if key is not None else None

    def format_entry(entry: ReleaseEntry, budget: int) -> dict:
        if not include_notes:
            return {"version": entry.version, "title": entry.title, "notes": "", "truncated": False}
        notes, truncated = _truncate_text(entry.notes, budget)
        return {"version": entry.version, "title": entry.title, "notes": notes, "truncated": truncated}

    current_entry = find_entry(umeko_version)
    if current_entry is not None:
        current = {"found": True, **format_entry(current_entry, clamped_max_chars)}
    else:
        current = {"found": False, "version": umeko_version, "title": "", "notes": "", "truncated": False}

    requested = None
    query = version.strip()
    if query:
        requested_version = normalize_version(query)
        requested_entry = find_entry(query)
        if requested_entry is not None:
            requested = {"found": True, **format_entry(requested_entry, clamped_max_chars)}
        else:
            requested = {
                "found": False,
                "version": requested_version,
                "title": "",
                "notes": "",
                "truncated": False,
                "error": f"未找到版本 {requested_version} 的本地更新日志",
            }

    releases = []
    remaining = clamped_max_chars
    for entry in entries[:clamped_limit]:
        if not include_notes:
            releases.append({"version": entry.version, "title": entry.title, "notes": "", "truncated": False})
            continue
        notes, truncated = _truncate_text(entry.notes, remaining)
        remaining = max(0, remaining - len(notes))
        releases.append({"version": entry.version, "title": entry.title, "notes": notes, "truncated": truncated})

    return {
        "umekoVersion": umeko_version,
        "kernelVersion": str(kernel_version or ""),
        "platform": sys.platform,
        "packaged": is_packaged,
        "build": read_build_metadata(root, current_version=umeko_version, packaged=is_packaged),
        "availableVersions": [entry.version for entry in entries],
        "current": current,
        "requested": requested,
        "releases": releases,
    }
