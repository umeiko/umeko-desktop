"""File-backed Study Buddy workspaces and generation through the main Pi agent."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from collections import OrderedDict
from html import unescape
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QFile, QObject, Property, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication

from .document_preview import DocumentPreview, document_kind
from .message_attachments import attachment_prompt
from .static_preview import HTML_LIMIT
from .study_quiz import QUESTION_TYPES, answer_matches, explain_prompt, read_quiz
from .webview import configuration


LABELS = {
    'note': ('参考资料', 'Reference'), 'slides': ('演示文稿', 'Presentation'), 'map': ('思维导图', 'Mind map'),
    'report': ('报告', 'Report'), 'quiz': ('测验', 'Quiz'),
    'research': ('深度研究', 'Deep research'),
}
ARTIFACT_SKILL = 'study-buddy-artifacts'
MINDMAP_SKILL = 'study-buddy-mindmap'
RESEARCH_SKILL = 'study-buddy-research'
STATE_LIMIT = 2 * 1024 * 1024
IMAGE_TYPES = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp'}
HTML_KINDS = {'slides', 'map', 'report', 'research'}
FILE_GROUPS = {'reference': 'sources', 'output': 'artifacts'}
OPTIONS = {
    'note': {},
    'slides': {'pages': (5, 8, 12, 16), 'minutes': (5, 10, 15, 20)},
    'map': {'depth': (2, 3, 4), 'structure': ('two-sided', 'tree')},
    'report': {'length': ('brief', 'standard', 'detailed'), 'audience': ('general', 'student', 'technical')},
    'quiz': {'count': (4, 6, 10, 15), 'difficulty': ('easy', 'medium', 'hard'), 'images': ('off', 'on')},
    'research': {'depth': ('standard', 'extended'), 'scope': ('web', 'files')},
}
QUIZ_SCHEMA = (
    'Write UTF-8 JSON with version: 1, title, and questions. Every question has type, question, and explanation. '
    'For single/multiple, add options (2 to 6 strings), answers (unique zero-based correct indices; exactly one '
    'for single and at least two for multiple), and optionExplanations (one explanation per option in order). '
    'For fill/short, add answer (the reference answer) and alternatives (up to eight equivalent accepted strings). '
    'Optional imageSource must be an id of one of the supplied image references, only when images is on. '
    'Never put URLs, paths or HTML in imageSource. Match the requested count exactly.'
)


def study_folder(name, identifier):
    stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', name).strip(' .')[:48].rstrip(' .') or 'Study'
    return f'{stem}-{identifier.removeprefix("custom-")[:10]}'


def folder(root, name):
    if not name or name in ('.', '..') or Path(name).name != name:
        raise ValueError('Invalid Study directory name')
    target = root / name
    if target.resolve() != target:
        raise ValueError('Study directory is redirected')
    if not target.is_dir():
        target.mkdir(parents=False, exist_ok=True)
    return target


def copy_reference(path, directory):
    if path.parent == directory:
        return path
    for index in range(1, 1001):
        name = path.name if index == 1 else f'{path.stem} ({index}){path.suffix}'
        target = directory / name
        try:
            output = target.open('xb')
        except FileExistsError:
            continue
        try:
            with output, path.open('rb') as original:
                shutil.copyfileobj(original, output)
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return target
    raise OSError('Too many reference files with the same name')


def raise_scan_error(error):
    raise error


def valid_options(kind, options):
    values = {key: options.get(key) for key in OPTIONS[kind]}
    if any(value not in OPTIONS[kind][key] for key, value in values.items()):
        raise ValueError('Invalid generation setting')
    language, topic = options.get('language'), options.get('topic', '')
    if language not in ('auto', 'zh', 'en', 'ja') or not isinstance(topic, str) or len(topic) > 8000:
        raise ValueError('Invalid language or topic')
    values.update(language=language, topic=topic.strip())
    if kind == 'quiz':
        kinds = options.get('types')
        if not isinstance(kinds, list) or not kinds or any(value not in QUESTION_TYPES for value in kinds):
            raise ValueError('Choose at least one question type')
        values['types'] = list(dict.fromkeys(kinds))
    return values


class CoworkStudy(QObject):
    changed = Signal()

    def __init__(self, cowork):
        super().__init__(cowork)
        self.cowork = cowork
        self.b = cowork.b
        self._states = OrderedDict()
        self._pending = {}
        self._imports = {}
        self._refreshes = {}
        self._preview = DocumentPreview(self)
        cowork.changed.connect(self._on_instance)
        self.b.viewChanged.connect(self._on_instance)
        self.b.jobDone.connect(self._on_import)
        self.b.jobDone.connect(self._on_refresh)
        self.b._pool.event.connect(self._on_agent_event)

    def _text(self, zh, en):
        return self.cowork._local((zh, en))

    def _notify(self, zh, en):
        self.b.toast.emit(self._text(zh, en))

    @Property(str, notify=changed)
    def instanceId(self):
        identifier = self.cowork.activeRole
        return identifier if self.cowork.profiles.get(identifier, {}).get('typeId') == 'study' else ''

    @Property(QObject, constant=True)
    def preview(self):
        return self._preview

    @Property(bool, constant=True)
    def webviewAvailable(self):
        return configuration()['available']

    @Property(str, notify=changed)
    def workspacePath(self):
        try:
            return str(self._workspace(self.instanceId)) if self.instanceId else ''
        except (OSError, ValueError, RuntimeError):
            return ''

    def _workspace(self, identifier, base_path=None):
        role = self.cowork.profiles[identifier]
        if base_path is None:
            base_path = self.b._view.workspace
        base = Path(base_path or role['workspace'] or self.cowork.default_workspace(identifier)).resolve(strict=True)
        return folder(base, role['studyFolder'])

    def reference_directory(self, record):
        if self.cowork.profiles.get(record.cowork, {}).get('typeId') == 'study':
            try:
                return str(folder(self._workspace(record.cowork, record.workspace), 'reference'))
            except (OSError, ValueError, RuntimeError):
                pass
        return ''

    def pdf_worker_command(self):
        entry = [] if getattr(sys, 'frozen', False) else [str(self.b.root / 'main.py')]
        return [sys.executable, *entry, '--umeko-study-pdf']

    def _on_instance(self):
        if self.instanceId:
            try:
                workspace = self._workspace(self.instanceId)
                folder(workspace, 'reference')
                folder(workspace, 'output')
                if not (workspace / 'index.json').exists() and not self.importing:
                    legacy = self.cowork.root / 'study' / (self.instanceId + '.json')
                    if legacy.is_file():
                        self._start_import(workspace, [], legacy)
                    else:
                        self._save(workspace, self._state(workspace))
                        return
            except (OSError, ValueError, RuntimeError):
                pass
        self.changed.emit()

    @staticmethod
    def _path(workspace, entry):
        path = workspace / entry['path']
        if not path.is_relative_to(workspace) or path.resolve() != path or not path.is_file():
            raise ValueError('Missing or redirected Study file')
        return path

    def _state(self, workspace):
        if workspace in self._states:
            self._states.move_to_end(workspace)
            return self._states[workspace]
        data = {'sources': [], 'artifacts': []}
        path = workspace / 'index.json'
        try:
            if path.resolve() == path and path.stat().st_size <= STATE_LIMIT:
                saved = json.loads(path.read_text(encoding='utf-8'))
                if isinstance(saved, dict):
                    for name in data:
                        rows = saved.get(name)
                        if isinstance(rows, list):
                            data[name] = [row for row in rows if isinstance(row, dict)
                                          and all(isinstance(row.get(key), str) for key in ('id', 'title', 'kind', 'path'))
                                          and not Path(row['path']).is_absolute() and '..' not in Path(row['path']).parts
                                          and Path(row['path']).parts and Path(row['path']).parts[0] in ('reference', 'output')]
        except (OSError, ValueError, RuntimeError):
            pass
        self._remember(workspace, data)
        return data

    def _remember(self, workspace, data):
        self._states[workspace] = data
        self._states.move_to_end(workspace)
        if len(self._states) > 4:
            self._states.popitem(last=False)

    def _save(self, workspace, data):
        try:
            content = json.dumps({'version': 1, **data}, ensure_ascii=False, indent=2).encode('utf-8')
            if len(content) > STATE_LIMIT:
                raise OSError('Study index exceeds size limit')
            temporary = workspace / ('.index-' + uuid4().hex + '.tmp')
            with temporary.open('xb') as stream:
                stream.write(content)
            temporary.replace(workspace / 'index.json')
        except OSError:
            self._notify('学习资料索引保存失败', 'Could not save the study index')
            return False
        self._remember(workspace, data)
        self.changed.emit()
        return True

    def _current(self, action):
        if not self.instanceId:
            return None
        try:
            return action(self._workspace(self.instanceId))
        except (OSError, ValueError, RuntimeError):
            self._notify('学习主题目录不可用', 'The study topic folder is unavailable')
            return None

    def _rows(self, key):
        if not self.instanceId:
            return []
        try:
            workspace = self._workspace(self.instanceId)
            return [{**{field: value for field, value in row.items() if field not in ('origin', 'imageFiles')},
                     'path': str(workspace / row['path']), 'name': Path(row['path']).name}
                    for row in self._state(workspace)[key]]
        except (OSError, ValueError, RuntimeError):
            return []

    @Property('QVariantList', notify=changed)
    def sources(self):
        return self._rows('sources')

    @Property('QVariantList', notify=changed)
    def artifacts(self):
        return self._rows('artifacts')

    @Property(bool, notify=changed)
    def importing(self):
        return any(identifier == self.instanceId for identifier, _ in self._imports.values())

    @Property(str, notify=changed)
    def refreshing(self):
        workspace = self.workspacePath
        return next((name for root, name in self._refreshes.values() if str(root) == workspace), '')

    @Property(str, notify=changed)
    def generating(self):
        job = self._pending.get(self.instanceId)
        return job['kind'] if job else ''

    @staticmethod
    def _local_files(urls):
        paths = []
        for value in urls:
            url = QUrl(value)
            if url.isLocalFile():
                path = Path(url.toLocalFile()).resolve(strict=True)
                if path.is_file() and path not in paths:
                    paths.append(path)
        return paths

    @Slot('QStringList')
    def addFiles(self, urls):
        if urls and not self.importing and not self.refreshing:
            def add(workspace):
                try:
                    paths = self._local_files(urls)
                except (OSError, ValueError, RuntimeError):
                    paths = []
                if paths:
                    self._start_import(workspace, paths)
                else:
                    self._notify('找不到可导入的文件', 'No files could be imported')

            self._current(add)

    @Slot(result='QStringList')
    def clipboardFiles(self):
        mime = QGuiApplication.clipboard().mimeData()
        return [url.toString() for url in mime.urls() if url.isLocalFile()] if mime else []

    @Slot()
    def pasteFiles(self):
        self.addFiles(self.clipboardFiles())

    @Slot(str)
    def addArtifactToReferences(self, key):
        if self.importing or self.refreshing:
            return

        def add(workspace):
            row = next((row for row in self._state(workspace)['artifacts'] if row['id'] == key), None)
            try:
                if not row:
                    raise ValueError('Missing artifact')
                path = self._path(workspace, row)
                if not path.is_relative_to(workspace / 'output'):
                    raise ValueError('Not an output file')
            except (OSError, ValueError, RuntimeError):
                self._notify('产物文件已移动或删除', 'The artifact file was moved or deleted')
                return
            self._start_import(workspace, [path])

        self._current(add)

    def _start_import(self, workspace, paths, legacy=None):
        reference = folder(workspace, 'reference')
        output = folder(workspace, 'output')
        previous = self._state(workspace)
        origins = {row.get('origin') for row in previous['sources']}
        imported = {workspace / row['path'] for row in previous['sources']}
        job = 'study-import:' + uuid4().hex
        self._imports[job] = (self.instanceId, workspace)
        self.changed.emit()

        def work():
            sources = []
            artifacts = []
            for path in paths:
                if path in imported or str(path) in origins:
                    continue
                added = copy_reference(path, reference)
                sources.append({'id': uuid4().hex, 'kind': 'file', 'title': added.name,
                                'path': added.relative_to(workspace).as_posix(), 'origin': str(path), 'selected': True})
            if legacy:
                if legacy.stat().st_size > STATE_LIMIT:
                    raise ValueError('Legacy Study index exceeds size limit')
                old = json.loads(legacy.read_text(encoding='utf-8'))
                for row in old['sources']:
                    if not re.fullmatch(r'[a-f0-9]{32}', row['id']):
                        continue
                    if row['kind'] == 'note':
                        added = reference / f'note-{row["id"]}.md'
                        if not added.exists():
                            with added.open('x', encoding='utf-8') as handle:
                                handle.write(f'# {row["title"]}\n\n{row["body"]}\n')
                    else:
                        origin = Path(row['path'])
                        if not origin.is_file():
                            continue
                        added = copy_reference(origin, reference)
                    sources.append({key: row[key] for key in ('id', 'kind', 'title', 'selected')}
                                   | {'path': added.relative_to(workspace).as_posix()})
                for row in old['artifacts']:
                    origin = Path(row['path'])
                    if origin.is_file() and row['kind'] in LABELS and re.fullmatch(r'[a-f0-9]{32}', row['id']):
                        target = folder(output, row['id'])
                        added = copy_reference(origin, target)
                        artifacts.append({**row, 'path': added.relative_to(workspace).as_posix()})
            return {'sources': sources, 'artifacts': artifacts}

        self.b._job(job, work)

    def _on_import(self, job, result):
        scope = self._imports.pop(job, None)
        if scope is None or self.b._closing:
            return
        identifier, workspace = scope
        if result['ok']:
            previous = self._state(workspace)
            self._save(workspace, {key: previous[key] + result['value'][key] for key in previous})
        else:
            self.changed.emit()
            if identifier == self.instanceId:
                self._notify('无法导入学习资料，请检查文件和目录权限', 'Could not import study files. Check file and folder access.')

    @Slot(str, bool)
    def selectSource(self, key, selected):
        def select(workspace):
            state = self._state(workspace)
            self._save(workspace, {**state, 'sources': [
                {**row, 'selected': selected} if not key or row['id'] == key else row for row in state['sources']]})
        self._current(select)

    @Slot(str, str, result=bool)
    def deleteFile(self, name, key):
        if name not in FILE_GROUPS or self.refreshing or self.importing or self.generating:
            return False
        group = FILE_GROUPS[name]

        def delete(workspace):
            state = self._state(workspace)
            row = next((row for row in state[group] if row['id'] == key), None)
            if not row:
                return False
            try:
                path = self._path(workspace, row)
                if not path.is_relative_to(workspace / name) or not QFile(str(path)).moveToTrash():
                    raise OSError('Could not move Study file to Trash')
            except (OSError, ValueError, RuntimeError):
                self._notify('无法将文件移至废纸篓，请检查文件是否存在或正在使用',
                             'Could not move the file to Trash. Check whether it exists or is in use.')
                return False
            return self._save(workspace, {**state, group: [item for item in state[group] if item is not row]})
        return bool(self._current(delete))

    @Slot(str)
    def refreshFiles(self, name):
        if name not in FILE_GROUPS or self.importing or self.refreshing or self.generating:
            return

        def refresh(workspace):
            directory = folder(workspace, name)
            group = FILE_GROUPS[name]
            existing = {row['path']: row for row in self._state(workspace)[group]}
            job = 'study-refresh:' + uuid4().hex
            self._refreshes[job] = (workspace, name)
            self.changed.emit()

            def work():
                found = {}
                for root, directories, names in os.walk(directory, onerror=raise_scan_error, followlinks=False):
                    here = Path(root)
                    directories[:] = [entry for entry in directories
                                      if not entry.startswith('.') and not (here / entry).is_symlink()]
                    for filename in sorted(names, key=str.casefold):
                        path = here / filename
                        if filename.startswith('.') or path.is_symlink() or not path.is_file():
                            continue
                        relative = path.relative_to(workspace).as_posix()
                        if relative in existing:
                            found[relative] = existing[relative]
                            continue
                        row = {'id': uuid4().hex, 'kind': 'file', 'path': relative, 'title': filename}
                        if name == 'reference':
                            row['selected'] = True
                        elif path.suffix.lower() == '.json':
                            try:
                                row.update(kind='quiz', title=read_quiz(path)['title'])
                            except (OSError, ValueError):
                                pass
                        found[relative] = row
                return found

            self.b._job(job, work)

        self._current(refresh)

    def _on_refresh(self, job, result):
        scope = self._refreshes.pop(job, None)
        if scope is None or self.b._closing:
            return
        workspace, name = scope
        if not result['ok']:
            self.changed.emit()
            self._notify('无法刷新学习资料目录', 'Could not refresh the study folder')
            return
        group = FILE_GROUPS[name]
        state = self._state(workspace)
        found = result['value']
        retained = [row for row in state[group] if found.pop(row['path'], None) is not None]
        if not self._save(workspace, {**state, group: retained + list(found.values())}):
            self.changed.emit()

    @Slot(str, result=bool)
    def clearChat(self, session_id):
        identifier, record = self.instanceId, self.b._view
        if (not identifier or not session_id or record.id != session_id or record.busy
                or self.b.sessionFiles.busy):
            return False

        def replace():
            self.cowork._drafts.pop((identifier, record.workspace), None)
            self.cowork._activate_task(identifier, record.workspace)

        def finished(error):
            if error:
                self.b.toast.emit(error)

        self.b.sessionFiles.delete_session(session_id, finished, replace_current=replace)
        return True

    @Slot(str)
    def openFolder(self, name):
        if name in ('reference', 'output'):
            self._current(lambda workspace: self.b.openChatboxPath(str(folder(workspace, name)), False))

    def _open_file(self, row, path):
        if path.suffix.lower() in IMAGE_TYPES:
            return {**row, 'imageUrl': QUrl.fromLocalFile(str(path)).toString()}
        kind = 'xlsx' if path.suffix.lower() == '.xlsx' else document_kind(path)
        if kind:
            self._preview.load(str(path), kind)
            return row
        self.b.openChatboxPath(str(path), False)
        return {}

    @Slot(str, result='QVariantMap')
    def openSource(self, key):
        def show(workspace):
            row = next((row for row in self._state(workspace)['sources'] if row['id'] == key), None)
            if not row:
                return {}
            try:
                path = self._path(workspace, row)
            except (OSError, ValueError, RuntimeError):
                self._notify('源文件已移动或删除', 'The source file was moved or deleted')
                return {}
            return self._open_file(row, path)
        return self._current(show) or {}

    @Slot(str, 'QVariantMap', result=bool)
    def generate(self, kind, options):
        identifier, record = self.instanceId, self.b._view
        if (not identifier or kind not in LABELS or identifier in self._pending or record.busy
                or self.importing or self.refreshing or record.history_only):
            return False
        return bool(self._current(lambda workspace: self._generate(workspace, identifier, record, kind, options)))

    def _generate(self, workspace, identifier, record, kind, options):
        try:
            settings = valid_options(kind, options)
            source_ids = options.get('sourceIds', [])
            if not isinstance(source_ids, list) or any(not isinstance(key, str) for key in source_ids):
                raise ValueError('Invalid references')
            attachments = self._local_files(options.get('attachmentUrls', [])) if kind == 'note' else []
            rows = [row for row in self._state(workspace)['sources'] if row['id'] in source_ids]
            files = [{'id': row['id'], 'title': row['title'], 'path': str(self._path(workspace, row))} for row in rows]
        except (OSError, ValueError, TypeError, RuntimeError):
            self._notify('请检查生成选项和参考文件', 'Check the generation options and source files')
            return False
        files.extend({'id': uuid4().hex, 'title': path.name, 'path': str(path)} for path in attachments)
        researching = kind == 'research'
        web_research = researching and settings['scope'] == 'web'
        if researching and not settings['topic']:
            self._notify('请填写要研究的问题', 'Enter a research question')
            return False
        if not files and not web_research and (kind != 'note' or not settings['topic']):
            self._notify('请添加素材或填写内容', 'Attach material or enter instructions')
            return False
        if not (record.model or self.b.store.data.get('selectedModel')):
            self._notify('请先选择可用的模型', 'Choose an available model first')
            return False
        tools = set(self.cowork._category(record)['tools'])
        if not {'read', 'write'} <= tools:
            self._notify('请在学习助手的角色工具中启用读取和写入文件', 'Enable Read and Write files in the Study Buddy role')
            return False
        if web_research and not {'web_search', 'web_fetch'} <= tools:
            self._notify('请启用网页搜索和网页读取，或选择仅使用参考资料',
                         'Enable Web search and Read web pages, or choose selected references only')
            return False
        skill_id = {'map': MINDMAP_SKILL, 'research': RESEARCH_SKILL}.get(kind, ARTIFACT_SKILL)
        skill = next((path for path in self.cowork.skill_paths(record) if Path(path).parent.name == skill_id), '')
        if not skill:
            self._notify('请在学习助手设置中启用对应的 Skill', 'Enable the corresponding skill in Study Buddy role settings')
            return False
        job_id = uuid4().hex
        label = self._text(*LABELS[kind])
        ext = 'md' if kind == 'note' else 'json' if kind == 'quiz' else 'html'
        settings['format'] = ext
        base = Path(record.workspace).resolve(strict=True)
        destination = folder(workspace, 'reference' if kind == 'note' else 'output')
        output = destination / f'{label}-{job_id[:8]}.{ext}'
        request = folder(folder(workspace, '.requests'), job_id) / self._text('生成要求.md', 'Generation requirements.md')
        images = {row['id']: Path(row['path']).relative_to(workspace).as_posix() for row in files
                  if kind == 'quiz' and settings['images'] == 'on' and Path(row['path']).suffix.lower() in IMAGE_TYPES}
        scope = ('Use web_search and then web_fetch to verify online sources. Also read the selected file references. '
                 if web_research else 'Use only the supplied files and user instructions. Do not search the web. ')
        request.write_text(
            f'# {label}\n\nFirst use the read tool on the {skill_id} skill at {json.dumps(skill, ensure_ascii=False)}. '
            f'Then follow its workflow for artifact kind "{kind}".\n'
            + scope + 'If language is auto, follow the language of the request. '
            + 'Use write to save the completed file at the exact path below.\n\n'
            + ('presentation slides\n\n' if kind == 'slides' else 'mind map\n\n' if kind == 'map' else '')
            + ('Read the complete standalone HTML template next to the skill under references/map-template.html. '
               'Preserve the template CSS and script for folding, left-button drag panning and cursor-anchored wheel zoom. '
               'Replace the sample branches and translate the labels.\n\n' if kind == 'map' else '')
            + ('Write raw HTML starting with <!DOCTYPE html>. Do not wrap HTML in a Markdown code fence.\n\n' if ext == 'html' else '')
            + (QUIZ_SCHEMA + '\n\n' if kind == 'quiz' else '')
            + 'Output path: ' + json.dumps(output.relative_to(base).as_posix(), ensure_ascii=False)
            + '\n\nSettings: ' + json.dumps(settings, ensure_ascii=False)
            + '\n\nReferences: ' + json.dumps(files, ensure_ascii=False)
            + '\n\nImage reference IDs: ' + json.dumps(list(images)), encoding='utf-8')
        if kind == 'note':
            message = self._text('请根据附上的内容和文件创建 Markdown 参考资料。',
                                 'Create a Markdown reference from the attached instructions and files.')
        elif researching:
            message = self._text('请根据附件中的问题和范围开展深度研究。', 'Investigate the question and scope in the attachment.')
        else:
            message = self._text(f'请根据选中的资料生成{label}。', f'Create a {label.lower()} from the selected references.')
        prompt = attachment_prompt(message, [{'kind': 'file', 'path': str(request)}])
        self._pending[identifier] = {'record': record, 'workspace': workspace, 'kind': kind, 'title': label,
                                     'path': output, 'id': job_id, 'sources': [row['title'] for row in files],
                                     'imageFiles': images, 'settings': settings}
        if not self.b._send(prompt, use_composer=False):
            del self._pending[identifier]
            self.changed.emit()
            return False
        self.changed.emit()
        return True

    @staticmethod
    def _verified_output(path, kind):
        if path.resolve() != path or not path.is_file():
            raise ValueError('Missing or redirected artifact')
        suffix = path.suffix.lower()
        if kind == 'file':
            return {}
        if kind == 'quiz' and suffix == '.json':
            return read_quiz(path)
        if (kind in HTML_KINDS and suffix != '.html' or kind == 'note' and suffix not in ('.md', '.html')
                or kind not in HTML_KINDS | {'note'}):
            raise ValueError('Artifact file extension does not match its format')
        if not 0 < path.stat().st_size <= HTML_LIMIT:
            raise ValueError('Invalid document size')
        with path.open(encoding='utf-8-sig') as stream:
            prefix = stream.read(16384)
        if not prefix.strip():
            raise ValueError('Empty document')
        if suffix == '.md':
            title = re.search(r'^#\s+(.+?)\s*$', prefix, re.MULTILINE)
        else:
            if not re.match(r'\s*(?:<!--.*?-->\s*)*<(?:!doctype\s+html\b|html\b)', prefix, re.I | re.S):
                raise ValueError('Invalid HTML document')
            title = re.search(r'<title\b[^>]*>\s*([^<]+?)\s*</title>', prefix, re.I)
        return {'title': unescape(title[1]).strip()[:140]} if title else {}

    def _on_agent_event(self, record, event):
        identifier = record.cowork
        job = self._pending.get(identifier)
        tool = event.get('name')
        if tool in ('web_download_pdf', 'ocr_pdf') and event.get('type') == 'tool' and event.get('state') == 'done':
            self._index_tool_reference(record, tool, event.get('result'), job)
            return
        if not job or record is not job['record'] or event.get('type') not in ('done', 'exit'):
            return
        del self._pending[identifier]
        self.changed.emit()
        if event['type'] == 'exit' or record.cancelled or record.failed or identifier not in self.cowork.profiles:
            return
        kind, workspace = job['kind'], job['workspace']
        try:
            result = self._verified_output(job['path'], kind)
            if kind == 'quiz':
                questions = result['questions']
                settings = job['settings']
                if (len(questions) != settings['count']
                        or any(row['type'] not in settings['types'] for row in questions)
                        or any(row.get('imageSource') and row['imageSource'] not in job['imageFiles'] for row in questions)):
                    raise ValueError('Quiz does not match the requested settings')
        except (OSError, ValueError, RuntimeError):
            if identifier == self.instanceId:
                self._notify('生成文件缺失或格式不符合要求，请查看本轮回复', 'The generated file is missing or invalid. Check the current reply.')
            return
        row = {'id': job['id'], 'kind': kind, 'title': result.get('title') or job['title'],
               'path': job['path'].relative_to(workspace).as_posix()}
        previous = self._state(workspace)
        if kind == 'note':
            self._save(workspace, {**previous, 'sources': [*previous['sources'], {**row, 'selected': True}]})
        else:
            self._save(workspace, {**previous, 'artifacts': [
                {**row, 'sources': job['sources'], 'imageFiles': job['imageFiles']}, *previous['artifacts']]})

    def _index_tool_reference(self, record, tool, raw, job):
        directory = self.reference_directory(record)
        if not directory or not isinstance(raw, str):
            return
        try:
            value = json.loads(raw)
            path = Path(value['path'])
            workspace = Path(directory).parent
            ocr = tool == 'ocr_pdf'
            if path.parent != Path(directory) or path.suffix.lower() != ('.md' if ocr else '.pdf'):
                return
            relative = path.relative_to(workspace).as_posix()
            self._path(workspace, {'path': relative})
            state = self._state(workspace)
            if any(row['path'] == relative for row in state['sources']):
                return
            row = {'id': uuid4().hex, 'kind': 'file', 'title': path.name, 'path': relative, 'selected': True}
            if not ocr:
                row['url'] = value.get('url', '')
            if self._save(workspace, {**state, 'sources': [*state['sources'], row]}):
                if job and job['record'] is record:
                    job['sources'].append(path.name)
                if ocr and record is self.b._view:
                    self._notify('PDF OCR 结果已加入参考资料', 'The PDF OCR result was added to references')
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            return
    def _artifact(self, workspace, key):
        row = next(row for row in self._state(workspace)['artifacts'] if row['id'] == key)
        path = self._path(workspace, row)
        return row, path, self._verified_output(path, row['kind'])

    @Slot(str, result='QVariantMap')
    def openArtifact(self, key):
        def show(workspace):
            try:
                row, path, result = self._artifact(workspace, key)
                if row['kind'] == 'quiz':
                    for question in result['questions']:
                        image = row.get('imageFiles', {}).get(question.pop('imageSource', ''))
                        if image:
                            try:
                                target = self._path(workspace, {'path': image})
                                question['imageUrl'] = QUrl.fromLocalFile(str(target)).toString()
                            except (OSError, ValueError, RuntimeError):
                                pass
                    return {**row, **result}
                return self._open_file({**row, **result}, path)
            except (OSError, ValueError, RuntimeError, StopIteration):
                self._notify('此产物无法读取', 'This artifact could not be opened')
                return {}
        return self._current(show) or {}

    @Slot('QVariantMap', str, result=bool)
    def matchAnswer(self, question, answer):
        return answer_matches(question, answer)

    @Slot(str, int, 'QVariantList', str, result=bool)
    def explainAnswer(self, key, index, selected, response):
        def ask(workspace):
            try:
                _, _, quiz = self._artifact(workspace, key)
                if not 0 <= index < len(quiz['questions']):
                    return False
                question = quiz['questions'][index]
                if any(type(choice) is not int or not 0 <= choice < len(question.get('options', [])) for choice in selected):
                    return False
            except (OSError, ValueError, RuntimeError, StopIteration):
                return False
            prompt = explain_prompt(quiz['title'], question, selected, response[:2000], self.b.language == 'en')
            if self.b._send(prompt, use_composer=False):
                return True
            self._notify('等主智能体空闲后再试', 'Try again when the main agent is ready')
            return False
        return bool(self._current(ask))

    def close(self):
        self._pending.clear()
        self._imports.clear()
        self._refreshes.clear()
        self._preview.close()
