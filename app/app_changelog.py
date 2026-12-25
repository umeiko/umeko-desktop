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
MAX_VERSION_LEN = 64
TRUNCATION_SUFFIX = "\n... (truncated)"

_BUILD_PUBLIC_KEYS = (
    "version",
    "system",
    "architecture",
    "builtAt",
    "commit",
    "dirty",
    "edition",
    "channel",
)
_BUILD_NODE_KEYS = ("version", "name", "sha256", "url")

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
    text = str(value).strip()
    if not text or len(text) > MAX_VERSION_LEN:
        return None
    match = _SEMVER_RE.fullmatch(text)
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


def _allowed_roots(base: Path) -> list[Path]:
    """Return resolved containment roots, mirroring PyInstaller macOS Frameworks->Resources."""
    resolved = base.resolve()
    roots = [resolved]
    if resolved.name == "Frameworks" and resolved.parent.name == "Contents":
        resources = (resolved.parent / "Resources").resolve()
        if resources not in roots:
            roots.append(resources)
    return roots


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
    base = Path(root)
    releases_dir = base / "docs" / "releases"
    if not releases_dir.is_dir():
        return []
    allowed_release_dirs = [allowed / "docs" / "releases" for allowed in _allowed_roots(base)]
    seen: dict[tuple, ReleaseEntry] = {}
    try:
        candidates = sorted(releases_dir.iterdir(), key=lambda p: p.name)
    except OSError:
        return []
    for path in candidates:
        if path.suffix.lower() != ".md" or path.name[:1].lower() != "v":
            continue
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_file():
            continue
        if not any(resolved.is_relative_to(allowed_dir) for allowed_dir in allowed_release_dirs):
            continue
        key = version_key(path.stem)
        if key is None or key in seen:
            continue
        try:
            raw = resolved.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        notes = raw.replace("\r\n", "\n").replace("\r", "\n").strip()
        version = normalize_version(path.stem)
        seen[key] = ReleaseEntry(
            version=version,
            key=key,
            title=_extract_title(notes, version),
            notes=notes,
            path=resolved,
        )
    return sorted(seen.values(), key=lambda item: item.key, reverse=True)


def _filter_build_metadata(data: dict) -> dict:
    filtered = {}
    for key in _BUILD_PUBLIC_KEYS:
        if key in data and isinstance(data[key], (str, bool, int, float)):
            filtered[key] = data[key]
    node = data.get("node")
    if isinstance(node, dict):
        filtered_node = {
            key: node[key]
            for key in _BUILD_NODE_KEYS
            if key in node and isinstance(node[key], (str, bool, int, float))
        }
        if filtered_node:
            filtered["node"] = filtered_node
    return filtered


def read_build_metadata(
    root: Path | str,
    *,
    current_version: str = VERSION,
    packaged: bool | None = None,
) -> dict:
    """Read allowlisted public build-info.json metadata matching current version."""
    base = Path(root)
    allowed_roots = _allowed_roots(base)
    is_packaged = bool(getattr(sys, "frozen", False)) if packaged is None else bool(packaged)
    candidates = (
        [base / "build-info.json"]
        if is_packaged
        else [base / "build" / "build-info.json", base / "build-info.json"]
    )
    expected_version = normalize_version(current_version)
    for path in candidates:
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        if not resolved.is_file():
            continue
        if not any(resolved.is_relative_to(allowed_root) for allowed_root in allowed_roots):
            continue
        try:
            data = json.loads(resolved.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        raw_version = data.get("version")
        if not isinstance(raw_version, str) or normalize_version(raw_version) != expected_version:
            continue
        return _filter_build_metadata(data)
    return {}


def _parse_version_query(raw: str) -> str | None:
    """Validate and normalize a caller-supplied version query; return None if invalid."""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw):
        return None
    stripped = raw.strip()
    if not stripped or len(stripped) > MAX_VERSION_LEN:
        return None
    normalized = normalize_version(stripped)
    if version_key(normalized) is None:
        return None
    return normalized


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

    remaining = clamped_max_chars

    def consume_entry(entry: ReleaseEntry) -> dict:
        nonlocal remaining
        if not include_notes:
            return {"version": entry.version, "title": entry.title, "notes": "", "truncated": False}
        notes, truncated = _truncate_text(entry.notes, remaining)
        if truncated:
            remaining = 0
        else:
            remaining = max(0, remaining - len(notes))
        return {"version": entry.version, "title": entry.title, "notes": notes, "truncated": truncated}

    # Priority order for shared maxChars budget: requested -> current -> releases.
    requested = None
    if version.strip() or any(ord(ch) < 32 or ord(ch) == 127 for ch in version):
        parsed_version = _parse_version_query(version)
        if parsed_version is None:
            requested = {
                "found": False,
                "version": "",
                "title": "",
                "notes": "",
                "truncated": False,
                "error": "版本号格式无效，请使用类似 0.9.15 或 v0.9.15 的语义版本号",
            }
        else:
            requested_entry = find_entry(parsed_version)
            if requested_entry is not None:
                requested = {"found": True, **consume_entry(requested_entry)}
            else:
                requested = {
                    "found": False,
                    "version": parsed_version,
                    "title": "",
                    "notes": "",
                    "truncated": False,
                    "error": f"未找到版本 {parsed_version} 的本地更新日志",
                }

    current_entry = find_entry(umeko_version)
    if current_entry is not None:
        current = {"found": True, **consume_entry(current_entry)}
    else:
        current = {"found": False, "version": umeko_version, "title": "", "notes": "", "truncated": False}

    releases = [consume_entry(entry) for entry in entries[:clamped_limit]]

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
