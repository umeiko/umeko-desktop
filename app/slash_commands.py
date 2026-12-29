"""User-invoked composer actions; discovery runs off the GUI thread."""
from __future__ import annotations

import copy
import json
import re
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl

from .phonetics import pinyin_parts
from .skill_management import skill_command
from .task_recovery import is_batch_prompt


_DESCRIPTION_SPACING = re.compile(r'[\s\x00-\x1f\x7f-\x9f]+')
_DESCRIPTION_LIMIT = 240


def _menu_description(value):
    if not isinstance(value, str):
        return ''
    text = _DESCRIPTION_SPACING.sub(' ', value).strip()
    if len(text) <= _DESCRIPTION_LIMIT:
        return text
    return text[:_DESCRIPTION_LIMIT - 1].rstrip() + '…'


class SlashCommands(QObject):
    changed = Signal()
    loadingChanged = Signal()
    CACHE_SECONDS = 30

    def __init__(self, backend):
        super().__init__(backend)
        self.b, self._skills, self._context, self._pending = backend, [], None, None
        # A list read only to prepare the menu ahead of time reports no error;
        # the menu reads again and reports when the user opens it.
        self._pending_quiet = False
        self._pending_release_unset = False
        self._loaded_at = 0
        self._entries = None
        self._pronunciations = {}
        backend.viewChanged.connect(self.invalidate)
        backend.viewChanged.connect(self._prefetch_remote_project)
        backend.desktopPlugins.changed.connect(self._widgets_changed)
        backend.jobDone.connect(self.finished)
        backend.appearanceChanged.connect(self._publish)

    def key(self):
        r = self.b._view
        return (r.key, r.workspace, str(self.b._release), repr(self.b.store.data['agent']),
                self.b.desktopPlugins.skills_enabled(r), repr(r.skill_modes),
                tuple(self.b.cowork.skill_paths(r)) if r.cowork else None)

    @Slot()
    def _prefetch_remote_project(self):
        """Start reading a remote project's server configuration as soon as it is shown.

        The menu's own Skill list is prepared too, so the first "/" does not wait
        for the server and the Skill parser.
        """
        lookup = getattr(self.b, '_remote_project_for_workspace', None)
        record = self.b._view
        if lookup and not getattr(record, 'cowork', '') and record.workspace and lookup(record.workspace):
            self.b.remoteProjectConfig.prefetch(record)
            self._load(quiet=True)

    @Slot()
    def invalidate(self):
        self._context = None
        self._skills = []
        self._publish()
        self.loadingChanged.emit()

    def _widgets_changed(self):
        if self._context is not None and self._context != self.key():
            self._context, self._skills = None, []
        self._publish()

    def _publish(self):
        if self._entries is None:
            return
        rows = self._build_entries()
        if rows != self._entries:
            self._entries = rows
            self._pronunciations.clear()
            self.changed.emit()

    @Property('QVariantList', notify=changed)
    def entries(self):
        if self._entries is None:
            self._entries = self._build_entries()
        return self._entries

    @Property(bool, notify=loadingChanged)
    def loading(self):
        """The Skill list of the current chat is still being read (for example from the server)."""
        return self._pending is not None and self._context is None

    def _build_entries(self):
        english = self.b.language == 'en'
        rows = [dict(id='compact', group='命令', title='/compact', command='/compact', icon='archive',
                     description='Compact conversation context' if english else '压缩当前会话的上下文'),
                dict(id='reload', group='命令', title='/reload', command='/reload', icon='refresh',
                     description='Reload Pi resources' if english else '重新加载 Pi 资源')]
        record = self.b._view
        if record.workspace and not any(getattr(record, key, False) for key in
                                        ('cowork', 'global_agent', 'external_pi', 'agent_task_id')):
            remote = getattr(self.b, '_remote_project_for_workspace', None)
            if not remote or not remote(record.workspace):
                rows.append(dict(id='batch', group='命令', title='/batch', command='/batch', icon='layers',
                                 description='Batch slices · plan parallel tasks in this session' if english
                                 else '批量切片 · 在当前会话规划并行任务'))
        side = getattr(self.b, '_side_chat', None)
        if side is not None and side.available(self.b._view):
            rows.append(dict(id='btw', group='命令', title='/btw', command='/btw', icon='side-chat',
                             description='Ask a side question; the main task keeps running' if english else '旁问：不打断主任务，不写入主对话'))
        for row in self.b.desktopPlugins.sessionPlugins:
            rows.append(dict(id='widget:'+row['id'], widgetId=row['id'], group='Widgets', title=row['name'], icon=row['iconGlyph'],
                             iconSource=row.get('iconSource', ''), description=row.get('summary', ''), scope='Widget',
                             widgetIcon={k: row[k] for k in ('id', 'builtin', 'iconGlyph', 'iconSource', 'colorIconSource', 'tintIconSource') if k in row}))
        if self._context == self.key() and self.b.desktopPlugins.skills_enabled(self.b._view):
            labels = {'project': ('项目', 'Project'), 'global': ('全局', 'Global'), 'cowork': ('Cowork', 'Cowork')}
            rows.extend({**row, 'description': row.get('descriptions', {}).get(self.b.language, row['description']),
                         'scope': labels.get(row['scopeKey'], labels['global'])[english]}
                        for row in self._skills)
        return rows

    @Slot(str, result='QStringList')
    def titlePinyin(self, title):
        """Cache only titles considered by a phonetic query in the current menu."""
        if title not in self._pronunciations:
            self._pronunciations[title] = pinyin_parts(title)
        return self._pronunciations[title]

    @Slot()
    def refresh(self):
        """The user opened the menu: a read already running now reports its error."""
        self._load(quiet=False)

    def _load(self, quiet):
        if self.b._closing:
            return
        key = self.key()
        self._publish()
        if self._pending and not quiet:
            self._pending_quiet = False
        if self._pending or not key[4] or (self._context == key and time.monotonic() - self._loaded_at < self.CACHE_SECONDS):
            return
        release, cwd, agent_dir, agent = self.b.piManagement._context()
        r = self.b._view
        options = dict(sessionSkills=copy.deepcopy(r.skill_modes),
                       loadedSkills=copy.deepcopy(list(r.known_skills.values())))
        if key[6] is not None:
            options['selectedSkillPaths'] = list(key[6])
        from .remote_project_config import remote_project
        remote = remote_project(self.b, r) if key[6] is None else None
        def load():
            wait_kernel = getattr(self.b, '_wait_for_startup_kernel_verification', None)
            if callable(wait_kernel):
                wait_kernel()
            current_release = getattr(self.b, '_release', release)
            # A remote project's Skills are on the server; read them on this worker thread.
            if remote:
                options['remoteProject'] = {'skills': self.b.remoteProjectConfig.resources(remote).get('skills', [])}
            return skill_command(current_release, cwd, agent_dir, agent, action='list', **options)
        self._pending, self._pending_quiet = key, quiet
        self._pending_release_unset = getattr(self.b, '_pending_kernel_candidate', None) is not None
        self.loadingChanged.emit()
        self.b._job('slash-skills', load)

    def finished(self, name, result):
        if name != 'slash-skills':
            return
        key, self._pending = self._pending, None
        quiet, self._pending_quiet = self._pending_quiet, False
        release_pending, self._pending_release_unset = self._pending_release_unset, False
        self.loadingChanged.emit()
        if self.b._closing:
            return
        current_key = self.key()
        if release_pending and key is not None and key != current_key:
            if key[:2] == current_key[:2] and key[3:] == current_key[3:]:
                key = current_key
        if key != current_key:
            self._load(quiet=quiet)
            return
        if result.get('ok'):
            self._context, self._skills = key, []
            self._loaded_at = time.monotonic()
            for row in result.get('value', {}).get('skills', []):
                if row.get('attached'):
                    path = Path(row['path'])
                    title = path.parent.name if path.name == 'SKILL.md' else row['name']
                    self._skills.append(dict(id=row['id'], group='技能', title=title, icon='skill',
                        description=_menu_description(row['description']),
                        descriptions={lang: _menu_description(value)
                                      for lang, value in row.get('descriptions', {}).items()},
                        path=row['path'], scopeKey=row['scope'], remote=bool(row.get('remote'))))
        elif not quiet:
            self.b.toast.emit('无法读取技能列表 / Could not read Skills: ' + str(result.get('value', ''))[:200])
        self._publish()

    @Slot(str, result=bool)
    def choose(self, identifier):
        row = next((r for r in self.entries if r['id'] == identifier), None)
        if not row:
            return False
        if row['group'] == 'Widgets':
            return self.b.desktopPlugins.openPage(row['widgetId'])
        if row['group'] == '技能' and row.get('remote'):
            return self._attach_server_skill(row)
        if row['group'] == '技能':
            path = Path(row['path'])
            if path.is_file():
                target = path.parent if path.name == 'SKILL.md' else path
                return self.b.addAttachments(json.dumps([QUrl.fromLocalFile(str(target)).toString()]))
        return False

    def _attach_server_skill(self, row):
        """Attach the server folder of a remote project's Skill by its server path."""
        from . import remote_paths
        from .remote_project_config import remote_project
        record = self.b._view
        remote = remote_project(self.b, record)
        if not remote:
            return False
        platform = remote.get('platform') or 'linux'
        target = remote_paths.dirname(row['path'], platform) if remote_paths.base_name(row['path']) == 'SKILL.md' else row['path']
        if not any(item.get('path') == target for item in record.attachments):
            if len(record.attachments) >= 20:
                self.b.toast.emit('一次最多添加 20 个附件')
                return False
            record.attachments.append({'id': uuid.uuid4().hex, 'name': remote_paths.base_name(target), 'path': target,
                                       'kind': 'folder', **remote_paths.source_fields(remote, target)})
            self.b.attachmentsChanged.emit()
        return True

    @Slot(str, result=bool)
    def execute(self, text):
        from .side_chat import side_command
        # A side question runs beside the current task, so it skips the busy check.
        if side_command(text) is not None and not self.b.kernelBusy:
            return self.b.sideChat.ask_from_main(text)
        if self.b.busy or self.b.kernelBusy:
            self.b.toast.emit('请等待当前操作结束 / Wait for the current operation')
            return False
        if is_batch_prompt(text) and text.strip() != '/batch':
            # Keep the command intact for Pi and let the composer enforce local project eligibility.
            return self.b.send(text)
        if text.strip() == '/compact':
            return self.b._request_compaction()
        if text.strip() == '/reload':
            self.invalidate()
            return self.b._command_pi('reload')
        self.b.toast.emit('请选择命令、Widget 或技能 / Choose a command, Widget or Skill')
        return False
