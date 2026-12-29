"""Native workbenches. The page is a launcher, never the owner of a Pi session."""
from __future__ import annotations

from collections import OrderedDict
from hashlib import sha256
import json
from pathlib import Path
import re
import tempfile

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot

from .cowork_share_mcp import prefix
from .storage import _write_atomic


IDENTIFIER = re.compile(r'[a-z][a-z0-9-]{0,47}')
TOOL = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,99}')
WIDGET = re.compile(r'[a-z0-9][a-z0-9-]{0,63}')
VERSION = re.compile(r'[a-f0-9]{64}')
MANIFEST = 'workbench.json'
BUILDER = 'builder'
MAX_BYTES = 8 * 1024 * 1024
SUFFIXES = {'.json', '.qml', '.js', '.mjs', '.svg', '.png', '.jpg', '.jpeg', '.webp', '.md'}
BUILDER_PROMPT = """You are Umeko's workbench builder. Read the workbench-builder Skill before making changes.
Help the user build a native Qt Quick workbench or a Coworker. When the request is underspecified ask for the
desired outcome, inputs and everyday actions. Never perform the example business task while building.
For workbenches use the native SDK and workbenches.preview for local user review. Never install, execute
unreviewed code, change global settings or silently grant permissions. Keep edits in the project directory.
For a Coworker read umeko_desktop help topic cowork, use cowork.* operations and verify with cowork.get.
Explain the result in the user's language. Never claim installation or test success without evidence."""


def built_in(english):
    return dict(id=BUILDER, version=BUILDER, name='Workbench Studio' if english else '搭建工作台',
                description='Build a native workbench or a Cowork assistant.' if english else '通过对话，搭建专属工作台或协同办公场景。',
                systemPrompt=BUILDER_PROMPT,
                tools=['read', 'write', 'edit', 'ls', 'find', 'grep', 'umeko_desktop'],
                skills=['workbench-builder'], widgets=['file-tree', 'git-viewer', 'skill-manager', 'pi-manager'],
                actions={
                    'workbench': ('Help me build a native Umeko workbench. Ask me what I need first.' if english else
                                  '帮我搭建一个 Umeko 原生工作台。先问我希望解决什么问题、需要哪些常用操作，再按工作台 SDK 制作。'),
                    'cowork': ('Help me build a Cowork assistant. Ask me about my workflow first.' if english else
                               '帮我搭建一个协同办公场景。先了解我的工作流程、资料和交付要求，再使用 Coworker 搭建能力创建。')})


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_id(name):
    require(isinstance(name, str) and IDENTIFIER.fullmatch(name)
            and not re.fullmatch('con|prn|aux|nul|com[1-9]|lpt[1-9]', name), 'Invalid workbench identifier')
    return name


def parse_manifest(raw):
    require(len(raw) <= 65536, 'Manifest too large')
    obj = json.loads(raw)
    keys = {'apiVersion', 'id', 'name', 'description', 'systemPrompt', 'actions', 'tools',
            'skills', 'mcpServers', 'widgets', 'openWidget'}
    require(isinstance(obj, dict) and not set(obj) - keys and type(obj.get('apiVersion')) is int
            and obj['apiVersion'] == 1, 'Invalid workbench v1 manifest')
    require(check_id(obj.get('id')) != BUILDER, 'The bundled workbench is read-only')
    for key, limit in [('name', 48), ('description', 180), ('systemPrompt', 16000)]:
        value = obj.get(key, '')
        require(isinstance(value, str) and len(value) <= limit and (key == 'description' or value.strip()), 'Invalid ' + key)
    for key in ('tools', 'skills', 'widgets'):
        values = obj.setdefault(key, [])
        pattern = {'skills': IDENTIFIER, 'tools': TOOL, 'widgets': WIDGET}[key]
        require(isinstance(values, list) and len(values) <= (32 if key == 'skills' else 128)
                and all(isinstance(v, str) and pattern.fullmatch(v) for v in values)
                and len(set(values)) == len(values), 'Invalid ' + key)
    require('openWidget' not in obj or obj['openWidget'] in obj['widgets'], 'openWidget must be in widgets')
    require(not obj['skills'] or 'read' in obj['tools'], 'Skills require the read tool')
    require(not any(t.startswith('mcp__') for t in obj['tools']), 'Declare MCP tools in mcpServers')
    actions = obj.setdefault('actions', {})
    require(isinstance(actions, dict) and len(actions) <= 64 and all(
        IDENTIFIER.fullmatch(k) and isinstance(v, str) and v.strip() and len(v) <= 8000
        for k, v in actions.items()), 'Invalid actions')
    servers = obj.setdefault('mcpServers', {})
    require(isinstance(servers, dict) and len(servers) <= 16, 'Invalid mcpServers')
    for name, entry in servers.items():
        check_id(name)
        require(isinstance(entry, dict) and not set(entry) - {'command', 'args', 'url', 'tools'}
                and isinstance(entry.get('tools'), list) and 0 < len(entry['tools']) <= 64
                and all(isinstance(t, str) and re.fullmatch('[A-Za-z0-9_]{1,42}', t) for t in entry['tools']),
                'Invalid MCP tools')
        if 'url' in entry:
            url = QUrl(entry['url']) if isinstance(entry['url'], str) else QUrl()
            require(url.isValid() and url.scheme() == 'https' and url.host() and not url.userInfo()
                    and 'command' not in entry and 'args' not in entry, 'Invalid MCP endpoint')
        else:
            require(isinstance(entry.get('command'), str) and entry['command'].strip()
                    and isinstance(entry.get('args', []), list)
                    and all(isinstance(a, str) for a in entry.get('args', [])), 'Invalid MCP command')
    return obj


def snapshot(directory):
    """Read a bounded data snapshot off-thread. Do not instantiate QML or start an MCP server."""
    root = directory.resolve(strict=True)
    data = {}
    total = 0
    stack = [root]
    visited = 0
    while stack:
        for path in stack.pop().iterdir():
            visited += 1
            require(visited <= 256 and len(path.relative_to(root).parts) <= 8, 'Too many workbench files')
            require(not path.is_symlink() and not getattr(path, 'is_junction', lambda: False)()
                    and path.resolve() == path, 'Links are not supported')
            if path.is_dir():
                stack.append(path)
                continue
            name = path.relative_to(root).as_posix()
            require(path.is_file() and path.suffix.lower() in SUFFIXES and name.lower() != 'mcp.json',
                    'Unsupported file: ' + name)
            with path.open('rb') as stream:
                content = stream.read(MAX_BYTES - total + 1)
            total += len(content)
            require(total <= MAX_BYTES, 'Workbench exceeds 8 MiB')
            data[name] = content
    require(MANIFEST in data and 'Main.qml' in data, 'Expected workbench.json and Main.qml')
    config = parse_manifest(data[MANIFEST].decode('utf-8-sig'))
    require(b'required property var sdk' in data['Main.qml'], 'Main.qml must declare required property var sdk')
    for name in config['skills']:
        skill = data.get('skills/' + name + '/SKILL.md')
        require(skill and len(skill) <= 64 * 1024, 'Missing or oversized Skill: ' + name)
    digest = sha256()
    for name, content in sorted(data.items()):
        digest.update(name.encode() + b'\0' + sha256(content).digest())
    config['version'] = digest.hexdigest()
    return config, data


def install(root, config, data):
    root.mkdir(parents=True, exist_ok=True)
    version = config['version']
    target = root / version
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=root) as temp:
            package = Path(temp) / 'package'
            for name, content in data.items():
                path = package / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            servers = {name: {key: val for key, val in spec.items() if key != 'tools'}
                       for name, spec in config['mcpServers'].items()}
            if servers:
                (package / 'mcp.json').write_text(json.dumps({'mcpServers': servers}), encoding='utf-8')
            package.rename(target)
    return version


def allowed_widget(record, identifier):
    policy = getattr(record, 'workbench', None)
    return not policy or identifier in policy.get('widgets', ())


def select_widgets(config, selected):
    """A launch can narrow the package's Widget list, never extend it."""
    widgets = [item for item in config.get('widgets', []) if item in selected]
    return dict(config, widgets=widgets)


def save_scope(record, meta):
    config = getattr(record, 'workbench', None)
    if config and 'version' in config:
        meta.update(workbench=config['version'], workbenchWidgets=list(config['widgets']))


class Workbenches(QObject):
    changed = Signal()
    reviewRequested = Signal()
    launched = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self.root = self.b.store.directory / 'workbenches'
        self.path = self.root / 'catalog.json'
        self.pending = None
        self.waiting = False
        self._cache = OrderedDict()
        self._state = self.enabled, self.b.language
        self._catalog = {}
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding='utf-8'))
                self._catalog = {check_id(key): value for key, value in saved.items()
                                 if isinstance(value, str) and VERSION.fullmatch(value)}
            except (ValueError, OSError, AttributeError):
                self.b.toast.emit('无法读取工作台目录 / Cannot read workbench catalog')
        backend.jobDone.connect(self._done)
        backend.desktopSettingsChanged.connect(self._settings_changed)
        backend.appearanceChanged.connect(self._settings_changed)

    @property
    def enabled(self):
        return self.b.desktopSettings.get('workbenchEnabled', False)

    def _settings_changed(self):
        state = self.enabled, self.b.language
        if self._state == state:
            return
        self._state = state
        if not self.enabled:
            self.pending = None
        self.changed.emit()

    def profile(self, version):
        if version == BUILDER:
            return built_in(self.b.language == 'en')
        if not isinstance(version, str) or not VERSION.fullmatch(version):
            return {'unavailable': True}
        if version not in self._cache:
            try:
                directory = self.root / version
                row = parse_manifest((directory / MANIFEST).read_text(encoding='utf-8-sig'))
                self._cache[version] = dict(row, version=version)
                if len(self._cache) > 64:
                    self._cache.popitem(last=False)
            except (OSError, ValueError):
                return {'unavailable': True}
        self._cache.move_to_end(version)
        return self._cache[version]

    def restore(self, meta):
        if 'workbench' not in meta:
            return {}
        config = self.profile(meta['workbench'])
        if 'workbenchWidgets' not in meta:
            return config
        selected = meta['workbenchWidgets']
        return select_widgets(config, selected if isinstance(selected, list) else [])

    @Slot(str, result='QVariantList')
    def widgetOptions(self, key):
        config = self.profile(BUILDER if key == BUILDER else self._catalog.get(key))
        plugins = self.b.desktopPlugins
        return [{'id': item, 'name': plugins.entries.get(item, {}).get('name', item),
                 'enabled': plugins.enabled(item), 'hasPage': bool(plugins.entries.get(item, {}).get('page'))}
                for item in config.get('widgets', ())]

    @Property('QVariantList', notify=changed)
    def rows(self):
        result = []
        if not self.enabled:
            return result
        for key, version in [(BUILDER, BUILDER), *self._catalog.items()]:
            p = self.profile(version)
            if p.get('id') != key:
                continue
            result.append(dict(id=key, name=p['name'], description=p.get('description', ''),
                               url='' if key == BUILDER else QUrl.fromLocalFile(str(self.root / version / 'Main.qml')).toString(),
                               widgets=p['widgets'], openWidget=p.get('openWidget', ''), skills=p['skills'], tools=p['tools']))
        return result

    @Property('QVariantMap', notify=changed)
    def review(self):
        if not self.pending:
            return {}
        spec, _, source = self.pending
        return dict(id=spec['id'], name=spec['name'], source=str(source), update=spec['id'] in self._catalog,
                    tools=spec['tools'], widgets=spec['widgets'], skills=spec['skills'],
                    servers=[name + ' · ' + (config.get('url') or ' '.join([config['command'], *config.get('args', [])]))
                             for name, config in spec['mcpServers'].items()])

    @Property(bool, notify=changed)
    def busy(self):
        return self.waiting

    def _load(self, source, reply=None):
        require(self.enabled and not self.waiting and not self.pending, '工作台正在等待确认 / Not ready for import')
        self.waiting = True
        self.changed.emit()

        def read():
            config, files = snapshot(source)
            require(reply is None or config['id'] == source.name, 'Folder name must match the workbench ID')
            return config, files, source

        self._reply = reply
        self.b._job('workbench:read', read)

    @Slot(str)
    def importFile(self, url):
        try:
            location = QUrl(url)
            require(location.isLocalFile() and not location.host(), 'Choose a local workbench.json')
            path = Path(location.toLocalFile())
            require(path.name == MANIFEST, '请选择 workbench.json / Select workbench.json')
            self._load(path.parent)
        except ValueError as e:
            self.b.toast.emit(str(e))

    @Slot(bool)
    def confirm(self, accept):
        if not self.pending or self.waiting:
            return
        pending, self.pending = self.pending, None
        if accept and self.enabled:
            spec, data, _ = pending
            self.waiting = True

            def save():
                return spec['id'], install(self.root, spec, data)
            self.b._job('workbench:install', save)
        self.changed.emit()

    def _done(self, job, result):
        if job not in ('workbench:read', 'workbench:install') or self.b._closing:
            return
        self.waiting = False
        value = result['value']
        reply = self._reply
        self._reply = None
        if not result['ok'] or not self.enabled:
            message = str(value) if not result['ok'] else 'Workbenches disabled'
            if reply:
                reply({'ok': False, 'error': message})
            self.b.toast.emit(message)
        elif job == 'workbench:read':
            self.pending = value
            if reply:
                reply({'ok': True, 'state': 'awaiting_user_review', 'id': value[0]['id']})
        else:
            key, revision = value
            try:
                updated = {**self._catalog, key: revision}
                _write_atomic(self.path, json.dumps(updated))
                self._catalog = updated
                self.b.toast.emit('Workbench installed' if self.b.language == 'en' else '已添加到工作台')
            except OSError as exc:
                self.b.toast.emit(str(exc))
        self.changed.emit()
        if self.pending:
            self.reviewRequested.emit()

    def manage(self, caller, operation, args, reply):
        require(self.enabled and getattr(caller, 'workbench', {}).get('version') == BUILDER,
                'Use the built-in workbench builder')
        if operation == 'workbenches.list' and not args:
            return {'rows': self.rows, 'widgets': [{'id': p['id'], 'name': p['name'], 'enabled': p['enabled']}
                                                   for p in self.b.desktopPlugins.rows]}
        require(operation == 'workbenches.preview' and set(args) == {'id'} and reply, 'Expected a workbench ID')
        key = check_id(args['id'])
        source = Path(caller.workspace).resolve() / key
        require(key != BUILDER and source.resolve() == source, 'Invalid builder folder')
        self._load(source, reply)
        return None

    @Slot(str, str, str, result=bool)
    @Slot(str, str, str, 'QVariantList', str, result=bool)
    def launch(self, key, action, text, selected=None, panel=None):
        if not self.enabled:
            return False
        if self.b.kernelBusy or self.b.sessionFiles.busy:
            self.b.toast.emit('Please wait for session maintenance' if self.b.language == 'en' else '会话正在维护，请稍后再试')
            return False
        config = self.profile(BUILDER if key == BUILDER else self._catalog.get(key))
        if config.get('id') != key:
            return False
        if selected is not None:
            config = select_widgets(config, selected)
        if panel is None:
            panel = config.get('openWidget')
        if panel and panel not in config['widgets']:
            return False
        prompt = config['actions'].get(action, '') if action else text.strip()
        if not prompt or len(prompt) > 32000:
            self.b.toast.emit('Check the message or action' if self.b.language == 'en' else '请输入消息或检查工作台动作')
            return False
        if not self.b.store.data.get('selectedModel') and not self.b.modelGroupSelected:
            self.b.toast.emit('Choose a model first' if self.b.language == 'en' else '请先选择可用的模型')
            return False
        try:
            base = self.b.store.default_workspace.resolve() / 'workbenches'
            directory = base / key
            require(directory.resolve() == directory, 'Invalid workbench directory')
            directory.mkdir(parents=True, exist_ok=True)
            require(directory.is_dir(), 'Invalid workbench directory')
        except (OSError, ValueError) as e:
            self.b.toast.emit(str(e))
            return False
        record = self.b._new_view(str(directory))
        record.workbench = config
        record.draft = prompt
        self.b._activate(record)
        sent = self.b.send(prompt)
        self.launched.emit()
        if sent and panel:
            def show():
                if self.b._view is record and not self.b.desktopPlugins.openPage(panel):
                    self.b.toast.emit('Widget unavailable' if self.b.language == 'en' else '此工作台的默认 Widget 未启用或不可用')
            QTimer.singleShot(0, show)
        return sent

    def configure(self, record, payload, agent):
        config = record.workbench
        if config.get('unavailable'):
            raise RuntimeError('此工作台版本不可用，请先恢复工作台 / Workbench version unavailable')
        bundled = config['version'] == BUILDER
        folder = self.b.root / 'cowork-skills' if bundled else self.root / config['version'] / 'skills'
        paths = [str(folder / name / 'SKILL.md') for name in config['skills']]
        tools = list(config['tools'])
        owners = {}
        for server, entry in config.get('mcpServers', {}).items():
            for tool in entry['tools']:
                name = prefix(server) + tool
                owners[name] = 'cowork:mcp:' + server
                tools.append(name)
        # Reuse the scoped Pi capability loader without making a Cowork instance.
        # The standard session directory, project, approval mode and history stay intact.
        payload.update(agent={**agent, 'instructions': '\n\n'.join(filter(None, [
                           agent.get('instructions'), config['systemPrompt']]))},
                       skillsEnabled=bool(paths),
                       cowork=dict(allowedTools=tools, toolOwners=owners, skillPaths=paths,
                                   subagents=[], fullTools=False,
                                   mcpDir=str(folder.parent) if owners else '',
                                   webScope=self.b.cowork.webNetwork.coding_scope))
