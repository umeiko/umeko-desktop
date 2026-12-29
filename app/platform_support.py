"""Desktop paths and input methods, configured before creating a Qt application."""
from __future__ import annotations

import os
import sys
import json
import shutil
import tempfile
import uuid
import hashlib
from pathlib import Path


def normalize_projects(data):
    """Keep path-derived identities consistent after a move and merge duplicates."""
    if not isinstance(data, dict):
        return False
    previous = data.get('projects', [])
    if not isinstance(previous, list):
        previous = []
    projects, positions, identifiers = [], {}, {}
    for value in previous:
        if not isinstance(value, dict):
            continue
        project = dict(value)
        raw_path = project.get('path')
        if not isinstance(raw_path, str) or not raw_path or '\0' in raw_path:
            if 'path' in project and not isinstance(raw_path, str):
                project['path'] = ''
            projects.append(project)
            continue
        try:
            path = str(Path(raw_path).expanduser().resolve())
        except (OSError, ValueError, RuntimeError):
            path = raw_path
        identifier = hashlib.sha256(os.path.normcase(path).encode('utf-8', errors='replace')).hexdigest()[:16]
        if isinstance(project.get('id'), str) and project.get('id'):
            identifiers[project['id']] = identifier
        project.update(path=path, id=identifier)
        if identifier not in positions:
            positions[identifier] = len(projects)
            projects.append(project)
        else:
            merged = projects[positions[identifier]]
            for key, item in project.items(): merged.setdefault(key, item)
            for key in ('environment', 'remotePath', 'remoteHost', 'remotePlatform'):
                if project.get(key): merged[key] = project[key]
            if project.get('pinned'): merged['pinned'] = True
            if not merged.get('name'): merged['name'] = project.get('name', '')
    raw_active = data.get('activeProject', '')
    active = identifiers.get(raw_active, raw_active) if isinstance(raw_active, str) else ''
    raw_removed = data.get('removedProjects', [])
    removed_list = [v for v in raw_removed if isinstance(v, str)] if isinstance(raw_removed, list) else []
    removed = list(dict.fromkeys(identifiers.get(value, value) for value in removed_list))
    changed = projects != data.get('projects', []) or active != data.get('activeProject', '') or removed != data.get('removedProjects', [])
    if changed: data.update(projects=projects, activeProject=active, removedProjects=removed)
    return changed


def data_directory(platform=None, environment=None, home=None):
    return (Path.home() if home is None else Path(home)) / '.umeko' / 'desktop'


def shared_app_directory():
    return data_directory().parent / 'shared'


def _windows_workspace_roots():
    """Prefer D:, then other fixed local volumes. Never use the root of C:."""
    import ctypes

    kernel = ctypes.windll.kernel32
    drives = kernel.GetLogicalDrives()
    for letter in 'DEFGHIJKLMNOPQRSTUVWXYZAB':
        if drives & (1 << (ord(letter) - ord('A'))):
            root = f'{letter}:\\'
            if kernel.GetDriveTypeW(root) == 3:  # DRIVE_FIXED
                yield Path(root)


def _conversation_workspace_roots(platform):
    if platform == 'win32':
        yield from _windows_workspace_roots()
    yield Path.home()


def conversation_workspace(profile_workspace, platform=None):
    """Prepare a default for the New Conversation picker, separate from Pi's internal cwd."""
    platform = platform or sys.platform
    if platform not in ('win32', 'darwin'):
        try:
            profile_workspace.mkdir(parents=True, exist_ok=True)
            return profile_workspace.resolve()
        except OSError:
            home = Path.home()
            return home.resolve() if home.is_dir() else None

    for root in _conversation_workspace_roots(platform):
        path = root / 'umeko_workspace'
        try:
            path.mkdir(exist_ok=True)
            # An existing directory may still be read-only under Windows ACLs.
            with tempfile.NamedTemporaryFile(dir=path, prefix='.umeko-') as probe:
                probe.write(b'1')
            return path.resolve()
        except (OSError, RuntimeError):
            continue
    return None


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
    previous = Path(previous).resolve()
    target = Path(target).resolve()
    staging = Path(staging).resolve()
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
            try:
                loaded = json.loads(path.read_text(encoding='utf-8', errors='replace'))
            except (OSError, ValueError):
                continue
            data = rewrite_fields(loaded)
            if name == 'settings.json' and isinstance(data, dict):
                normalize_projects(data)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')

    if full:
        _rewrite_cowork_roles(staging, remap)
        _rewrite_global_agents_state(staging, previous, target)

    roots = ('pi/sessions', 'cowork/sessions', 'global-agents/sessions') if full else ('pi/sessions',)
    for root in roots:
        directory = staging / root
        if not directory.resolve().is_relative_to(staging.resolve()):
            continue
        for path in directory.rglob('*.jsonl'):
            if not path.is_symlink():
                _rewrite_session(path, rewrite_entry, full=full)

    verified_task_files = []
    tasks = staging / 'tasks.sqlite3'
    if full and tasks.is_file() and not tasks.is_symlink():
        verified_task_files = _rewrite_task_paths(tasks, remap, previous=previous, target=target, staging=staging)
    return verified_task_files


def _rewrite_cowork_roles(staging, remap):
    path = staging / 'cowork' / 'roles.json'
    if not path.is_file() or path.is_symlink():
        return
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return
    if not isinstance(data, dict):
        return
    changed = False
    for key in ('instances', 'roles'):
        rows = data.get(key)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get('workspace'), str) and row['workspace']:
                relocated = remap(row['workspace'])
                if relocated != row['workspace']:
                    row['workspace'] = relocated
                    changed = True
    sessions = data.get('sessions')
    if isinstance(sessions, dict):
        for identifier, file_path in list(sessions.items()):
            if isinstance(file_path, str) and file_path:
                relocated = remap(file_path)
                if relocated != file_path:
                    sessions[identifier] = relocated
                    changed = True
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def _rewrite_global_agents_state(staging, previous, target):
    path = staging / 'global-agents' / 'state.json'
    if not path.is_file() or path.is_symlink():
        return
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return
    if not isinstance(data, dict) or not isinstance(data.get('agents'), list):
        return
    changed = False
    for row in data['agents']:
        if not isinstance(row, dict):
            continue
        agent_id = row.get('id', '')
        session_file = row.get('sessionFile', '')
        if (not isinstance(agent_id, str) or len(agent_id) != 32
                or any(char not in '0123456789abcdef' for char in agent_id)
                or not isinstance(session_file, str) or not session_file or '\0' in session_file):
            continue
        raw_path = Path(session_file)
        if not raw_path.is_absolute():
            continue
        old_dir = (previous / 'global-agents' / 'sessions' / agent_id).resolve()
        relative = None
        try:
            relative = raw_path.relative_to(old_dir)
        except ValueError:
            try:
                relative = raw_path.resolve().relative_to(old_dir)
            except (ValueError, OSError, RuntimeError):
                relative = None
        if relative is None or '..' in relative.parts or not relative.parts:
            continue
        staged_dir = (staging / 'global-agents' / 'sessions' / agent_id).resolve()
        staged_file = staged_dir / relative
        try:
            if staged_file.is_symlink() or not staged_file.is_file():
                continue
            if not staged_file.resolve().is_relative_to(staged_dir):
                continue
        except (OSError, RuntimeError):
            continue
        relocated = str(target / 'global-agents' / 'sessions' / agent_id / relative)
        if relocated != session_file:
            row['sessionFile'] = relocated
            changed = True
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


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


def _same_file_bytes(first, second):
    try:
        first_info, second_info = first.stat(), second.stat()
        if first_info.st_size != second_info.st_size:
            return False
        with first.open('rb') as a, second.open('rb') as b:
            return hashlib.file_digest(a, 'sha256').digest() == hashlib.file_digest(b, 'sha256').digest()
    except OSError:
        return False


def _file_version_at(stat_path, canonical_path):
    import stat
    try:
        info = stat_path.stat()
    except OSError:
        return ''
    if not stat.S_ISREG(info.st_mode) or not info.st_ino:
        return ''
    identity = (str(canonical_path), info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    return hashlib.sha256(json.dumps(identity).encode()).hexdigest()


def _rewrite_task_paths(path, remap, *, previous, target, staging):
    from contextlib import closing
    import sqlite3
    from .task_records import file_version

    verified_files = []
    with closing(sqlite3.connect(path)) as database, database:
        for table, columns in (('tasks', ('project',)), ('attempts', ('cwd', 'session_file'))):
            available = {row[1] for row in database.execute(f'PRAGMA table_info({table})')}
            for column in columns:
                if column not in available:
                    continue
                for row_id, value in database.execute(f'SELECT rowid, {column} FROM {table}'):
                    relocated = remap(value)
                    if relocated != value:
                        database.execute(f'UPDATE {table} SET {column} = ? WHERE rowid = ?', (relocated, row_id))

        step_columns = {row[1] for row in database.execute('PRAGMA table_info(steps)')}
        if {'kind', 'detail'}.issubset(step_columns):
            for row_id, value in database.execute("SELECT rowid, detail FROM steps WHERE kind = 'session'"):
                relocated = remap(value)
                if relocated != value:
                    database.execute('UPDATE steps SET detail = ? WHERE rowid = ?', (relocated, row_id))

        file_columns = {row[1] for row in database.execute('PRAGMA table_info(files)')}
        if 'path' in file_columns:
            has_version = 'version' in file_columns
            query = 'SELECT rowid, path, version FROM files' if has_version else 'SELECT rowid, path, "" FROM files'
            for row_id, value, recorded_version in database.execute(query):
                relocated = remap(value)
                if relocated == value:
                    continue
                new_version = None
                if has_version and isinstance(recorded_version, str) and recorded_version:
                    original_state, original_version = file_version(value)
                    if original_state == 'available' and original_version == recorded_version:
                        try:
                            original_resolved = Path(value).resolve(strict=True)
                            if original_resolved.is_relative_to(previous):
                                relative = original_resolved.relative_to(previous)
                                stage_file = staging / relative
                                if not stage_file.is_symlink() and stage_file.is_file() and _same_file_bytes(original_resolved, stage_file):
                                    projected = _file_version_at(stage_file, target / relative)
                                    if projected:
                                        new_version = projected
                                        verified_files.append((row_id, relocated))
                        except (OSError, ValueError, RuntimeError):
                            pass
                if new_version is not None:
                    database.execute('UPDATE files SET path = ?, version = ? WHERE rowid = ?', (relocated, new_version, row_id))
                else:
                    database.execute('UPDATE files SET path = ? WHERE rowid = ?', (relocated, row_id))
    return verified_files


def refresh_verified_task_file_versions(path, verified_files):
    """Re-stamp pre-verified migrated delivery versions after final activation."""
    if not verified_files or not path.is_file() or path.is_symlink():
        return
    from contextlib import closing
    import sqlite3
    from .task_records import file_version

    with closing(sqlite3.connect(path)) as database, database:
        for row_id, relocated in verified_files:
            state, version = file_version(relocated)
            if state == 'available' and version:
                database.execute('UPDATE files SET version = ? WHERE rowid = ? AND path = ?',
                                 (version, row_id, relocated))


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
