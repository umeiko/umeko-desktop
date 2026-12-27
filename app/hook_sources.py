"""Read-only discovery of hook files shipped by local extensions.

Extension hooks are identified by a versioned source string.  The version is
part of the identity so installing a new package revision cannot inherit an
approval for the previous revision.
"""
from __future__ import annotations

from pathlib import Path


def _hook_file(folder: object) -> Path | None:
    if not isinstance(folder, (str, Path)):
        return None
    try:
        raw_root = Path(folder).expanduser()
        raw_hooks = raw_root / "hooks" / "hooks.json"
        if raw_root.is_symlink() or raw_hooks.parent.is_symlink() or raw_hooks.is_symlink():
            return None
        root = raw_root.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    if not root.is_dir() or root.is_symlink():
        return None
    hooks = root / "hooks" / "hooks.json"
    try:
        hooks = hooks.resolve()
    except (OSError, RuntimeError):
        return None
    parent = hooks.parent
    if parent.is_symlink() or hooks.is_symlink() or not hooks.is_file():
        return None
    try:
        if not hooks.is_relative_to(root):
            return None
    except AttributeError:
        if root not in hooks.parents:
            return None
    return hooks


def _version(entry: object) -> str:
    if not isinstance(entry, dict):
        return "unknown"
    info = entry.get("info")
    value = entry.get("version") or entry.get("revision") or entry.get("packageVersion")
    if not value and isinstance(info, dict):
        value = info.get("version")
    text = str(value).strip() if value is not None else ""
    return text[:128] or "unknown"


def plugin_sources(backend, workspace: Path):
    """Yield ``(source, path)`` for installed Widget and Pi hook manifests.

    The workspace parameter is accepted to keep discovery aligned with the
    session source contract.  Extension manifests are local package resources
    and are intentionally independent of the active workspace.
    """
    del workspace
    seen: set[Path] = set()
    widgets = getattr(backend, "_desktop_plugins", None) or getattr(backend, "desktopPlugins", None)
    entries = getattr(widgets, "entries", {}) if widgets is not None else {}
    if isinstance(entries, dict):
        for identifier, entry in entries.items():
            if not isinstance(identifier, str) or not isinstance(entry, dict):
                continue
            try:
                folder = widgets.path(identifier)
            except (AttributeError, KeyError, OSError, TypeError, ValueError):
                folder = entry.get("path") or entry.get("packageDir")
            path = _hook_file(folder)
            if path is None or path in seen:
                continue
            seen.add(path)
            yield f"widget:{identifier}@{_version(entry)}", path

    management = getattr(backend, "piManagement", None)
    extensions = getattr(management, "extensions", ()) if management is not None else ()
    if isinstance(extensions, (list, tuple)):
        for entry in extensions:
            if not isinstance(entry, dict):
                continue
            identifier = entry.get("id") or entry.get("name")
            if not isinstance(identifier, str) or not identifier:
                continue
            info = entry.get("info")
            directory = info.get("packageRoot") if isinstance(info, dict) else None
            directory = directory or entry.get("packageDir") or entry.get("path")
            if not isinstance(directory, (str, Path)) or not directory or str(directory).startswith("builtin:"):
                continue
            directory = Path(directory)
            if not directory.is_absolute():
                continue
            path = _hook_file(directory.parent if directory.is_file() else directory)
            if path is None or path in seen:
                continue
            seen.add(path)
            yield f"pi:{identifier}@{_version(entry)}", path
