"""Portable, data-only Coworker templates. Preview is a snapshot, never a second fetch."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import threading
import uuid

from PySide6.QtCore import QObject, QIODevice, QSaveFile, QUrl, Signal, Slot

from . import cowork_share_mcp as mcp
from . import git_install
from .cowork_catalog import CONTEXTS, DELEGATION_TOOLS, SKILL_LABELS, STUDY_ONLY_TOOLS, TOOL_LABELS

FORMAT = 'umeko.coworker'
VERSION = 1
MAX_SIZE = 2 * 1024 * 1024
MAX_SKILL = 64 * 1024
ROLE_FIELDS = ('name', 'description', 'context', 'prompt', 'tools', 'skills')
CHILD_FIELDS = (*ROLE_FIELDS, 'id', 'enabled')
PORTABLE_TOOLS = set(TOOL_LABELS).difference(STUDY_ONLY_TOOLS, DELEGATION_TOOLS)
SKILL_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
INVALID = '请检查 Coworker 文件格式 / Invalid Coworker file'


def _require(condition, message=INVALID):
    if not condition:
        raise ValueError(message)


def _object(pairs):
    data = dict(pairs)
    _require(len(data) == len(pairs))
    return data


def _bounded(value, depth=0):
    _require(depth <= 14)
    if isinstance(value, str):
        _require('\0' not in value)
    elif isinstance(value, (list, dict)):
        for child in value.values() if isinstance(value, dict) else value:
            _bounded(child, depth + 1)


def _encode(package):
    data = (json.dumps(package, ensure_ascii=False, indent=2, allow_nan=False) + '\n').encode('utf-8')
    _require(len(data) <= MAX_SIZE, 'Coworker 文件不能超过 2 MiB / Coworker file exceeds 2 MiB')
    return data


def _read(path):
    _require(path.is_file() and not path.is_symlink(), '请选择 Coworker 文件 / Select a Coworker file')
    with path.open('rb') as stream:
        raw = stream.read(MAX_SIZE + 1)
    _require(len(raw) <= MAX_SIZE, 'Coworker 文件不能超过 2 MiB / Coworker file exceeds 2 MiB')
    try:
        return json.loads(raw.decode('utf-8-sig'), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise ValueError(INVALID) from None


def _from_git(address, cancel):
    source = git_install.parse_git_source(address)
    staging, directory, sha, url = git_install.clone_git_source(source, cancel=cancel)
    try:
        candidates = [p for p in Path(directory).iterdir() if p.is_file() and
                      (p.name == 'coworker.json' or p.name.endswith('.coworker.json'))]
        _require(candidates, '该目录没有 coworker.json 或 *.coworker.json / No Coworker file in this folder')
        _require(len(candidates) == 1, '找到多个 Coworker，请将每个文件放在独立目录 / Use one Coworker per folder')
        return _read(candidates[0]), url + (' · ' + source.subdir if source.subdir else '') + ' @ ' + sha[:12]
    finally:
        git_install.cleanup(staging)


def _export(details, folder, mcp_path):
    """Allowlist fields. Do not walk the workspace or copy private server configuration."""
    documents, missing, servers = {}, set(), {}
    recipes = mcp.read_recipes(mcp_path)

    def profile(row, fields):
        result = {key: row[key] for key in fields if key in row}
        result['tools'] = [name for name in row['tools'] if name in PORTABLE_TOOLS]
        for name in row['tools']:
            if name not in PORTABLE_TOOLS:
                mcp.export_tool(row, name, result, recipes, servers, missing)
        result['skills'] = []
        for selection in row['skills']:
            path = Path(selection)
            if path.is_absolute():
                name = path.parent.name
                # Only explicitly selected standalone documents in the shared library
                # or this role's own folder. Never traverse another role's directory.
                if (path.name != 'SKILL.md' or path.parent.parent not in (folder, folder.parent) or path.resolve() != path
                        or not path.is_file() or path.stat().st_size > MAX_SKILL
                        or any(p.name not in ('SKILL.md', '.DS_Store') for p in path.parent.iterdir())):
                    missing.add('Skill ' + name if SKILL_NAME.fullmatch(name) else 'Skill')
                    continue
                text = path.read_text(encoding='utf-8')
                _require(name not in documents or documents[name] == text,
                         '同名 Skill 内容不同，请先改名 / Rename conflicting Skills before exporting')
                documents[name] = text
                selection = 'inline:' + name
            result['skills'].append(selection)
        return result

    role = profile(details, (*ROLE_FIELDS, 'widget', 'hiddenSubagents'))
    role['subagents'] = [profile(child, CHILD_FIELDS) for child in details['subagents']]
    return {'format': FORMAT, 'version': VERSION, 'role': role, 'documents': documents,
            'requirements': sorted(missing), **({'mcpServers': servers} if servers else {})}


def _validate(package, bundled, context):
    """Validate the portable namespace before replacing any IDs with local paths."""
    _require(isinstance(package, dict) and package.get('format') == FORMAT)
    _require(type(package.get('version')) is int and package['version'] == VERSION,
             '不支持此 Coworker 格式版本 / Unsupported Coworker format version')
    _require(set(package) <= {'format', 'version', 'role', 'documents', 'requirements', 'mcpServers'})
    _bounded(package)
    role = package.get('role')
    _require(isinstance(role, dict) and set(role) <= {*ROLE_FIELDS, 'subagents', 'hiddenSubagents', 'widget', 'mcpTools'})
    _require('widget' not in role or isinstance(role['widget'], dict))
    children = role.get('subagents', [])
    _require(isinstance(children, list) and len(children) <= 24)
    _require(all(isinstance(r, dict) and set(r) <= {*CHILD_FIELDS, 'mcpTools'} for r in children))
    missing = package.get('requirements', [])
    _require(isinstance(missing, list) and len(missing) <= 2048 and all(
        isinstance(item, str) and re.fullmatch(r'(?:Skill )?[a-zA-Z0-9_.-]{1,396}', item) for item in missing))
    docs = package.get('documents', {})
    _require(isinstance(docs, dict) and len(docs) <= 32)
    used = set()
    for row in (role, *children):
        tools = row.get('tools', [])
        skills = row.get('skills', [])
        _require(isinstance(tools, list) and all(isinstance(t, str) and t in PORTABLE_TOOLS for t in tools),
                 '包含不支持的工具 / Unsupported tool in Coworker')
        _require(isinstance(skills, list) and all(isinstance(s, str) for s in skills))
        for s in skills:
            if s.startswith('inline:'):
                used.add(s[7:])
            else:
                _require(s in SKILL_LABELS or s in bundled, '未知的 Skill / Unknown Skill')
    _require(used == set(docs))
    servers = mcp.validate(package)
    raw = _encode(package)
    if docs:
        from .skill_management import skill_command
        for name, text in docs.items():
            _require(len(name) <= 64 and SKILL_NAME.fullmatch(name)
                     and not re.fullmatch('con|prn|aux|nul|com[1-9]|lpt[1-9]', name)
                     and isinstance(text, str) and len(text.encode('utf-8')) <= MAX_SKILL)
        documents = [{'key': name, 'directoryName': name, 'markdown': text} for name, text in docs.items()]
        results = skill_command(*context, action='validateText', documents=documents)['documents']
        _require(len(results) == len(docs) and all(r['valid'] and r['name'] == r['key'] for r in results),
                 '内附 Skill 未通过格式检查 / Invalid bundled Skill')
    return raw, servers


class CoworkSharing(QObject):
    ready = Signal('QVariantMap')
    failed = Signal(str)

    def __init__(self, cowork):
        super().__init__(cowork)
        self.cowork = cowork
        self._job = ''
        self._cancel = threading.Event()
        self._plan = None
        cowork.b.jobDone.connect(self._finished)

    @Slot()
    def cancel(self):
        self._cancel.set()
        self._job = ''
        self._plan = None

    @Slot(str, str)
    def preview(self, mode, source):
        self.cancel()
        c = self.cowork
        try:
            _require(c.b.desktopSettings['coworkEnabled'] and mode in ('file', 'git', 'export'))
            details, folder, mcp_path = None, None, None
            if mode == 'export':
                _require(c.categories.get(source, {}).get('custom'))
                details = deepcopy(c.typeDetails(source))
                mcp_path = c._mcp_directory(source) / 'mcp.json'
                folder = c.skill_roots(source, for_type=True)['project'] / source
            context = c.b.piManagement._context()
            bundled = c._bundled_skill_ids
        except (ValueError, OSError) as exc:
            self.failed.emit(str(exc))
            return

        cancel = self._cancel = threading.Event()
        self._job = 'cowork-share:' + uuid.uuid4().hex

        def work():
            if mode == 'git':
                package, origin = _from_git(source, cancel)
            elif mode == 'file':
                path = c._local_path(source)
                package, origin = _read(path), path.name
            else:
                package, origin = _export(details, folder, mcp_path), ''
            raw, servers = _validate(package, bundled, context)
            return mode, package, raw, origin, servers

        c.b._job(self._job, work)

    def _finished(self, name, result):
        if not self._job or name != self._job:
            return
        self._job = ''
        if not result['ok']:
            self.failed.emit(result['value'])
            return
        c = self.cowork
        try:
            mode, package, raw, origin, servers = result['value']
            role = package['role']
            identifier = 'custom-' + uuid.uuid4().hex
            folder = c.skill_roots(identifier, for_type=True)['project'] / identifier
            docs = package.get('documents', {})
            paths = {'inline:' + key: str(folder / key / 'SKILL.md') for key in docs}

            def localize(row):
                return {**row, 'skills': [paths.get(s, s) for s in row.get('skills', [])]}

            children = [localize(row) for row in role.get('subagents', [])]
            values = {**localize(role), 'subagents': children}
            category = c._category_profile(identifier, values, imported_skills=paths.values())
            title = category['name'][0]
            if mode != 'export':
                names = {c._local(row['name']).casefold() for row in c.categories.values()}
                count, base = 2, title
                while title.casefold() in names:
                    suffix = f' ({count})'
                    title = base[:60-len(suffix)] + suffix
                    count += 1
                category['name'] = (title, title)
            enabled = c._enabled_subagents(category)
            tools = [t for r in (role, *enabled) for t in r.get('tools', [])]
            if enabled:
                tools.extend(DELEGATION_TOOLS)
            skills = [s for r in (role, *role.get('subagents', [])) for s in r.get('skills', [])]

            def skill_label(value):
                if value.startswith('inline:'):
                    return value[7:] + c._local(('（随包附带）', ' (included)'))
                return c._local(SKILL_LABELS[value]) if value in SKILL_LABELS else value.removeprefix('bundled:')

            self._plan = (mode, raw, category, folder, package)
            self.ready.emit({'name': title, 'original': role['name'], 'description': category['description'][0],
                             'pages': (len(raw.decode('utf-8')) + 8191) // 8192,
                             'origin': origin, 'context': c._local(CONTEXTS[category['context']]),
                             'actions': [a['label'] for a in category['widget']['actions']],
                             'tools': [c._local(TOOL_LABELS[t]) for t in dict.fromkeys(tools)],
                             'skills': [skill_label(v) for v in dict.fromkeys(skills)], 'mcp': servers,
                             'fileName': 'umeko-' + re.sub(r'[^\w-]+', '-', title).strip('-') + '.coworker.json',
                             'sections': [category['widget'][v] for v in ('actionsTitle', 'sourcesTitle', 'artifactsTitle')
                                          if category['widget'][v]],
                             'children': [r['name'] for r in enabled],
                             'requirements': package.get('requirements', [])})
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.failed.emit(str(exc) if isinstance(exc, (ValueError, OSError)) else INVALID)

    @Slot(result=str)
    def contents(self):
        return self._plan[1].decode('utf-8') if self._plan else ''

    @Slot(int, result=str)
    def page(self, number):
        if not self._plan or number < 0:
            return ''
        return self.contents()[number * 8192:(number + 1) * 8192]

    @Slot(str, result=bool)
    def exportFile(self, destination):
        try:
            _require(self._plan and self._plan[0] == 'export')
            url = QUrl(destination)
            _require(url.isLocalFile() and not url.host())
            path = Path(url.toLocalFile())
            _require(path.is_absolute() and not path.is_symlink())
            if not path.name.lower().endswith('.json'):
                path = path.with_name(path.name + '.coworker.json')
                _require(not path.exists(), '该文件已存在 / File already exists')
            data = self._plan[1]
            target = QSaveFile(str(path))
            if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data) or not target.commit():
                raise OSError(target.errorString())
            self.cancel()
            return True
        except (ValueError, OSError) as exc:
            self.failed.emit(str(exc))
            return False

    @Slot(result=str)
    @Slot('QVariantMap', result=str)
    def install(self, choices=None):
        from .cowork import MAX_CUSTOM
        c = self.cowork
        created = []
        try:
            _require(self._plan and self._plan[0] in ('git', 'file') and c.b.desktopSettings['coworkEnabled'])
            _, _, template, folder, package = self._plan
            category = deepcopy(template)
            docs = package.get('documents', {})
            configs = mcp.selected_config(package, choices or {})
            mcp.bind_tools(category, package['role'], configs)
            identifier = category['id']
            _require(identifier not in c.categories and not c._import_job, '请稍后重试 / Try again later')
            _require(len(c.categories) - len(c.defaults) < MAX_CUSTOM,
                     '已达到 Coworker 数量上限 / The Coworker limit has been reached')
            if docs:
                _require(folder.resolve() == folder)
                folder.mkdir(parents=True, exist_ok=False)
                created.append(folder)
                for key, text in docs.items():
                    (folder / key).mkdir()
                    with (folder / key / 'SKILL.md').open('xb') as stream:
                        stream.write(text.encode('utf-8'))
            if configs:
                directory = c._mcp_directory(identifier)
                directory.mkdir(parents=True, exist_ok=False)
                created.append(directory)
                with (directory / 'mcp.json').open('x', encoding='utf-8') as stream:
                    json.dump({'mcpServers': configs}, stream, indent=2)
            c._save_category(category)
        except (ValueError, OSError) as exc:
            for path in created:
                shutil.rmtree(path, ignore_errors=True)
            self.failed.emit(str(exc))
            return ''
        self.cancel()
        c.refresh_rows()
        c.changed.emit()
        c.resourcesChanged.emit()
        return identifier
