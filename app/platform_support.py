"""Desktop paths and input methods, configured before creating a Qt application."""
from __future__ import annotations

import os
import sys
import json
import shutil
import uuid
import hashlib
from pathlib import Path


def normalize_projects(data):
    """Keep path-derived identities consistent after a move and merge duplicates."""
    previous = data.get('projects', [])
    projects, positions, identifiers = [], {}, {}
    for value in previous:
        project = dict(value)
        if not project.get('path'):
            projects.append(project)
            continue
        path = str(Path(project['path']).expanduser().resolve())
        identifier = hashlib.sha256(os.path.normcase(path).encode()).hexdigest()[:16]
        if project.get('id'): identifiers[project['id']] = identifier
        project.update(path=path, id=identifier)
        if identifier not in positions:
            positions[identifier] = len(projects)
            projects.append(project)
        else:
            merged = projects[positions[identifier]]
            for key, value in project.items(): merged.setdefault(key, value)
            for key in ('environment', 'remotePath', 'remoteHost', 'remotePlatform'):
                if project.get(key): merged[key] = project[key]
            if project.get('pinned'): merged['pinned'] = True
            if not merged.get('name'): merged['name'] = project.get('name', '')
    active = identifiers.get(data.get('activeProject', ''), data.get('activeProject', ''))
    removed = list(dict.fromkeys(identifiers.get(value, value) for value in data.get('removedProjects', [])))
    changed = projects != previous or active != data.get('activeProject', '') or removed != data.get('removedProjects', [])
    if changed: data.update(projects=projects, activeProject=active, removedProjects=removed)
    return changed


def data_directory(platform=None, environment=None, home=None):
    return (Path.home() if home is None else Path(home)) / '.umeko' / 'desktop'


def legacy_data_directory(platform=None, environment=None, home=None):
    platform = platform or sys.platform
    environment = os.environ if environment is None else environment
    home = Path.home() if home is None else Path(home)
    if platform == "win32":
        return Path(environment.get("LOCALAPPDATA", str(home))) / "Umeko"
    if platform == "darwin":
        return home / "Library/Application Support/Umeko"
    return Path(environment.get("XDG_DATA_HOME") or home / ".local/share") / "umeko"


def migrate_profile(previous, target):
    """Copy once, remap managed paths, then atomically activate the new profile."""
    previous, target = Path(previous).resolve(), Path(target).resolve()
    if target.exists() or not (previous / 'settings.json').is_file():
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = target.with_name(target.name + '-migrate-' + uuid.uuid4().hex)
    shutil.copytree(previous, staging, symlinks=True)
    rewrite_profile_paths(previous, target, staging)
    staging.rename(target)


def rewrite_profile_paths(previous, target, staging, *, full=False):
    def remap(value):
        if not isinstance(value, str) or not value or '\0' in value:
            return value
        path = Path(value).expanduser()
        if not path.is_absolute():
            return value
        try:
            return str(target / path.relative_to(previous))
        except ValueError:
            try:
                return str(target / path.resolve().relative_to(previous))
            except (ValueError, OSError, RuntimeError):
                return value

    # Only relocate structured path fields, preserving ordinary chat text,
    # credentials, and absolute paths outside the managed profile.
    names = {'cwd', 'path', 'file', 'workspace', 'workingDirectory', 'parentSession', 'file_path'}
    def rewrite_fields(value):
        if isinstance(value, list):
            return [rewrite_fields(item) for item in value]
        if isinstance(value, dict):
            return {key: remap(item) if key in names or key.endswith(('Path', 'Dir', 'File')) and isinstance(item, str)
                    else rewrite_fields(item) for key, item in value.items()}
        return value

    def rewrite_entry(entry):
        result = rewrite_fields(entry)
        message = result.get('message') if isinstance(result, dict) else None
        if full and isinstance(message, dict) and message.get('role') == 'user':
            from .message_attachments import attachment_prompt, split_attachments
            for block in message.get('content', []) if isinstance(message.get('content'), list) else []:
                if isinstance(block, dict) and block.get('type') == 'text' and isinstance(block.get('text'), str):
                    text, attachments = split_attachments(block['text'])
                    relocated = rewrite_fields(attachments)
                    if relocated != attachments:
                        block['text'] = attachment_prompt(text, relocated)
        return result

    for name in ('settings.json', 'sessions.json'):
        path = staging / name
        if path.is_file() and not path.is_symlink():
            data = rewrite_fields(json.loads(path.read_text(encoding='utf-8')))
            if name == 'settings.json':
                normalize_projects(data)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    roots = ('pi/sessions', 'cowork/sessions', 'global-agents/sessions', 'dsh/transcripts') if full else ('pi/sessions',)
    for root in roots:
        directory = staging / root
        if not directory.resolve().is_relative_to(staging.resolve()):
            continue
        for path in directory.rglob('*.jsonl'):
            if not path.is_symlink():
                _rewrite_session(path, rewrite_entry, full=full)

    tasks = staging / 'tasks.sqlite3'
    if full and tasks.is_file() and not tasks.is_symlink():
        _rewrite_task_paths(tasks, remap)


def _rewrite_session(path, rewrite_fields, *, full):
    # Rewrite one record at a time and leave unchanged records byte-for-byte.
    import tempfile
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            changed = False
            with path.open('rb') as stream:
                for index, raw in enumerate(stream):
                    if index and not full:
                        output.write(raw)
                        shutil.copyfileobj(stream, output)
                        break
                    try:
                        entry = json.loads(raw)
                    except (ValueError, UnicodeError):
                        output.write(raw)
                        continue
                    rewritten = rewrite_fields(entry)
                    if rewritten == entry:
                        output.write(raw)
                    else:
                        output.write(json.dumps(rewritten, ensure_ascii=False).encode() + b'\n')
                        changed = True
            output.close()
            if changed:
                shutil.copystat(path, temporary)
                temporary.replace(path)
        finally:
            output.close()
            temporary.unlink(missing_ok=True)


def _rewrite_task_paths(path, remap):
    from contextlib import closing
    import sqlite3
    with closing(sqlite3.connect(path)) as database, database:
        for table, columns in (('tasks', ('project',)), ('attempts', ('cwd', 'session_file')), ('files', ('path',))):
            available = {row[1] for row in database.execute(f'PRAGMA table_info({table})')}
            for column in columns:
                if column not in available:
                    continue
                for row_id, value in database.execute(f'SELECT rowid, {column} FROM {table}'):
                    relocated = remap(value)
                    if relocated != value:
                        database.execute(f'UPDATE {table} SET {column} = ? WHERE rowid = ?', (relocated, row_id))


def configure_input_method(platform=None, environment=None, plugin_directory=None):
    platform = platform or sys.platform
    environment = os.environ if environment is None else environment
    if not platform.startswith("linux"):
        return
    if plugin_directory is None:
        from PySide6.QtCore import QCoreApplication, QLibraryInfo
        # Owned plugin first, without modifying PySide's installation or system Qt.
        owned = Path(__file__).resolve().parents[1] / 'build/input-method/plugins'
        if not getattr(sys, 'frozen', False) and owned.is_dir():
            QCoreApplication.addLibraryPath(str(owned))
            plugin_directory = owned / 'platforminputcontexts'
        else:
            plugin_directory = Path(QLibraryInfo.path(QLibraryInfo.PluginsPath)) / 'platforminputcontexts'
        # Resolve all Qt dependencies to PySide's Qt before loading the plugin.
        from PySide6 import QtDBus
    if "UMEKO_QT_IM_MODULE" in environment:
        environment["QT_IM_MODULE"] = environment["UMEKO_QT_IM_MODULE"]
        return
    plugins = Path(plugin_directory)
    module = environment.get("QT_IM_MODULE", "")
    fcitx = module in ("fcitx", "fcitx5") or (not module and "fcitx" in environment.get("XMODIFIERS", ""))
    if not fcitx:
        return  # Preserve native Wayland text input and unrelated IME choices.
    if any(plugins.glob("*fcitx*.so")):
        environment["QT_IM_MODULE"] = "fcitx"


def configure_qml_gc(environment=None):
    """Default Qt's QV4 GC to non-incremental mode unless explicitly overridden.

    In Qt 6.10.2/6.10.3, incremental QV4 GC slices interleaved with asynchronous
    QQmlIncubator creation can sweep QQmlVMEMetaObject member storage before
    finalization finishes, causing "Cannot find member data" warnings and a
    null dereference in QQmlConnections::connectSignalsToMethods()
    (QTBUG-129241, QTBUG-148459). QV4_GC_TIMELIMIT=0 is Qt's built-in workaround.
    """
    environment = os.environ if environment is None else environment
    environment.setdefault("QV4_GC_TIMELIMIT", "0")
