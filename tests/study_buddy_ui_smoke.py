"""Exercise the Study Buddy widget and its artifacts through a real Pi session."""
import base64
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')

from PySide6.QtCore import QCoreApplication, QMimeData, QObject, QPoint, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDropEvent, QGuiApplication, QImage, QPainter, QPdfWriter
from PySide6.QtQml import QQmlComponent
from PySide6.QtTest import QTest
import shiboken6
from app.cowork_study import CoworkStudy
from app.integration import Completion
from app.message_attachments import split_attachments
from app.storage import Store
from main import create_application


class StudyModel:
    ready = True

    def __init__(self):
        self.requirements = ''
        self.explanations = []
        self.skill_reads = 0
        self.skill = None
        self.research_tools = set()
        self.scan = None
        self.ocr_requests = []
        self.ocr_receipt = ''

    def complete(self, model, messages, tools, max_tokens):
        last = messages[-1]
        content = last.get('content', '')
        if model == 'vision-fixture':
            self.ocr_requests.append((messages, tools))
            return Completion('OCR-FIXTURE-TRANSCRIPTION')
        if isinstance(content, list):
            content = '\n'.join(part.get('text', '') for part in content)
        _, attachments = split_attachments(content)
        if last['role'] == 'user':
            if self.scan and '验收扫描件' in content:
                return Completion(tool_calls=[{'id': 'study-scan-read', 'name': 'read_pdf_text',
                                               'arguments': {'path': self.scan}}])
            if '我选对的答案' in content:
                self.explanations.append(content)
                return Completion('这道题考查主动提取信息。')
            if attachments:
                return Completion(tool_calls=[{'id': 'study-read', 'name': 'read',
                                               'arguments': {'path': attachments[0]['path']}}])
        if last['role'] == 'tool' and self.scan:
            if 'Pages without usable text: 1' in content:
                return Completion(tool_calls=[{'id': 'study-scan-ocr', 'name': 'ocr_pdf',
                                               'arguments': {'path': self.scan, 'start_page': 1, 'end_page': 1}}])
            if 'completedPages' in content:
                self.ocr_receipt = content
                return Completion('已生成扫描件的参考资料。')
        target = re.search(r'^Output path: (.+)$', content, re.MULTILINE)
        if last['role'] == 'tool' and target:
            self.requirements = content
            skill = re.search(r' at (".+?")\. Then follow', content)
            assert skill, content
            self.skill = Path(json.loads(skill[1]))
            return Completion(tool_calls=[{'id': 'study-skill', 'name': 'read',
                                           'arguments': {'path': str(self.skill)}}])
        template = ''
        if last['role'] == 'tool' and '# Study Buddy mind maps' in content:
            self.skill_reads += 1
            return Completion(tool_calls=[{'id': 'study-layout', 'name': 'read',
                                           'arguments': {'path': str(self.skill.parent / 'references/map-template.html')}}])
        if last['role'] == 'tool' and 'class="canvas"' in content and '<!doctype html>' in content:
            template = content[content.index('<!doctype html>'):content.rindex('</html>') + len('</html>')]
        elif last['role'] == 'tool' and '# Deep research' in content:
            self.research_tools = {tool.get('function', tool)['name'] for tool in tools}
            self.skill_reads += 1
        elif last['role'] != 'tool' or 'Study Buddy artifacts' not in content:
            return Completion('产物已保存。')
        else:
            self.skill_reads += 1
        assert any(tool.get('function', tool)['name'] == 'write' for tool in tools)
        content = self.requirements
        path = json.loads(re.search(r'^Output path: (.+)$', content, re.MULTILINE)[1])
        if path.endswith('.json'):
            artifact = json.dumps({'version': 1, 'title': '间隔复习小测验', 'questions': [
                {'type': 'single', 'question': '哪种方法更适合检验自己能否独立回忆知识？',
                 'options': ['合上笔记后尝试复述', '拿着笔记录音', '只重读标出的句子'],
                 'answers': [0], 'explanation': '离开笔记后复述能检验是否能独立回忆。',
                 'optionExplanations': ['闭卷复述要求主动提取信息。', '录音不一定要求回忆。', '重读是被动复习。']},
                {'type': 'multiple', 'question': '间隔复习时可以怎样检查记忆？',
                 'options': ['做小测验', '尝试复述', '只抄写页码'], 'answers': [0, 1],
                 'explanation': '测验和复述都需要主动提取信息。'},
                {'type': 'fill', 'question': '主动回忆的英文是什么？', 'answer': 'active recall',
                 'explanation': '主动回忆指主动提取已经记住的信息。'},
                {'type': 'short', 'question': '说一个独立检查记忆的方法。',
                 'answer': '闭卷复述', 'alternatives': ['self test'],
                 'explanation': '将笔记合上再复述，能检测能否独立提取信息。'},
            ]}, ensure_ascii=False)
        elif path.endswith('.md'):
            artifact = '# 错题回顾\n\n复述要点后记录还没掌握的概念。'
        elif template:
            artifact = template.replace('Example topic', '间隔复习的原理与方法').replace('Main idea', '主动回忆')
        else:
            title = ('间隔复习的证据' if '"research"' in content else
                     '复习计划 · 演示文稿' if 'presentation slides' in content else
                     '复习方法 · 思维导图' if 'mind map' in content else '主动回忆 · 学习报告')
            artifact = ('<!DOCTYPE html><html lang="zh"><meta charset="utf-8">'
                        f'<title>{title}</title><style>body{{font:16px system-ui;color:#1d2b44;'
                        'padding:24px;line-height:1.6} h1{line-height:1.2}</style>'
                        f'<main><h1>{title}</h1><p>合上笔记，试着复述今天学到的内容。'
                        '隔天用简短测验检查记忆，再调整后续的复习计划。</p></main></html>')
        return Completion(tool_calls=[{'id': 'study-' + Path(path).stem, 'name': 'write',
                                       'arguments': {'path': path, 'content': artifact}}])


def wait(condition, message, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QTest.qWait(30)
        if condition():
            return
    raise AssertionError(message() if callable(message) else message)


def exercise(base, *, preview=None):
    workspace = base / '学习工作区'
    workspace.mkdir(exist_ok=True)
    reference = base / '主动回忆与间隔复习.md'
    reference.write_text('# 主动回忆与间隔复习\n合上笔记后复述要点，间隔一天后做小测验，复习错题。\n', encoding='utf-8')
    os.environ.update(PI_CODING_AGENT_DIR=str(base / 'agent'), UMEKO_DATA_DIR=str(base / 'profile'), UMEKO_LANGUAGE='zh')
    store = Store()
    store.data['desktop']['coworkEnabled'] = True
    store.data['agent']['agentDir'] = str(base / 'agent')
    store.data.update(workspace=str(workspace), selectedProvider='internal', selectedModel='umeko-default',
                      providers=[{'id': 'internal', 'name': '验收模型', 'api': 'internal', 'baseUrl': '', 'key': '',
                                  'models': [{'upstream': 'default', 'alias': 'umeko-default'},
                                             {'upstream': 'vision-fixture', 'alias': 'umeko-vision', 'vision': True}]}],
                      auxiliaryVision={'providerId': 'internal', 'model': 'umeko-vision',
                                       'autoAnalyze': False, 'toolEnabled': True})
    store.save()
    model = StudyModel()
    with patch('app.controller.load_adapter', return_value=model):
        app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    if preview:
        window.setTitle('Umeko · 学习助手预览')
    window.resize(1440, 890)
    window.show()
    QTest.qWaitForWindowExposed(window, 2000)
    if preview:
        window.raise_()
        window.requestActivate()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))
    toasts = []
    backend.toast.connect(toasts.append)

    def find(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return window.findChild(QObject, name)

    def click(name, button=Qt.LeftButton):
        wait(lambda: find(name) and find(name).property('visible') and find(name).property('enabled'), name)
        item = find(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(window, button, Qt.NoModifier, point)

    def capture(name):
        QTest.qWait(200)
        assert window.grabWindow().save(str(base / (name + '.png')))

    def drop_files(name, *paths):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        target = find(name)
        point = target.mapToScene(target.boundingRect().center()).toPoint()
        enter = QDragEnterEvent(point, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QCoreApplication.sendEvent(window, enter)
        drop = QDropEvent(QPointF(point), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
        QCoreApplication.sendEvent(window, drop)
        assert enter.isAccepted() and drop.isAccepted(), name

    def reference_menu():
        listing = find('studySourceList')
        blank = listing.mapToScene(QPoint(round(listing.width() / 2), round(listing.height()) - 6)).toPoint()
        QTest.mouseClick(window, Qt.RightButton, Qt.NoModifier, blank)
        menu = find('studyReferenceMenu')
        wait(lambda: menu.property('opened') and not menu.property('animating'), 'Blank reference area menu')
        assert find('studyReferenceMenuRefresh').property('visible')
        assert find('studyReferenceMenuPaste').property('visible')
        return menu

    try:
        cowork = backend.cowork
        assert not cowork.saveInstance('', 'study', '主动回忆与间隔复习', str(workspace))
        study = cowork.study
        wait(lambda: find('studyBuddyWidget') and find('studyHomeSplit').property('visible'), 'Sidebar auto open')
        assert find('studySidebarToggle').property('visible')
        assert not find('forkSessionButton').property('visible')
        click('studySidebarToggle')
        wait(lambda: find('studyBuddyWidget') is None, 'Sidebar collapse')
        click('studySidebarToggle')
        wait(lambda: find('studyBuddyWidget') and find('studyBuddyWidget').mapToScene(QPoint(0, 0)).x()
             + find('studyBuddyWidget').width() <= window.width() + 1, 'Sidebar reopen')
        actions = find('studyActionsSection')
        old_height = actions.height()
        handle = actions.mapToScene(QPoint(round(actions.width() / 2), round(old_height) + 4)).toPoint()
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, handle)
        QTest.mouseMove(window, handle + QPoint(0, 30), 100)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, handle + QPoint(0, 30))
        assert actions.height() > old_height + 10, (actions.height(), old_height)
        moved = handle + QPoint(0, round(actions.height() - old_height))
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, moved)
        QTest.mouseMove(window, handle, 100)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, handle)

        topic_root = Path(study.workspacePath)
        assert topic_root.parent == workspace and '主动回忆与间隔复习' in topic_root.name
        assert all((topic_root / name).is_dir() for name in ('reference', 'output'))
        assert (topic_root / 'index.json').is_file()
        clipboard = QGuiApplication.clipboard()
        clipboard.setText('普通文字')
        reference_menu()
        assert not find('studyReferenceMenuPaste').property('enabled')
        QTest.keyClick(window, Qt.Key_Escape)
        drop_files('studySourceDrop', reference)
        wait(lambda: len(study.sources) == 1, 'Copied reference')
        imported = Path(study.sources[0]['path'])
        assert imported.parent == topic_root / 'reference' and imported.read_bytes() == reference.read_bytes()
        click('studyCreateNote')
        topic = find('studySetupTopic')
        topic.forceActiveFocus()
        instructions = '复述要点后记录还没掌握的概念，留到下一轮复习。'
        clipboard.setText(instructions)
        QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier)
        assert topic.property('text') == instructions
        backend.copyChatboxFile(str(reference))
        QTest.keyClick(window, Qt.Key_V, Qt.ControlModifier)
        assert topic.property('text') == instructions
        extra_material = base / '补充素材.txt'
        extra_material.write_text('安排下一次复习。', encoding='utf-8')
        drop_files('studyReferenceCreationDrop', extra_material)
        assert find('studySetup').property('attachmentUrls').toVariant() == [
            QUrl.fromLocalFile(str(reference)).toString(), QUrl.fromLocalFile(str(extra_material)).toString()]
        click('studyConfirmGeneration')
        wait(lambda: len(study.sources) == 2 and not backend.busy, lambda: ('File and note', toasts, warnings))
        note = Path(study.sources[-1]['path'])
        assert note.parent == topic_root / 'reference' and note.suffix == '.md'
        assert all(path.name in model.requirements for path in (reference, extra_material))
        click('studyOpenSource_' + study.sources[-1]['id'])
        wait(lambda: study.preview.state.get('fileType') == 'markdown', 'Markdown note preview')
        wait(lambda: find('documentBlockList') and find('documentBlockList').property('count') > 0,
             'The Study Markdown pane must use its own document model')
        click('studyBackHome')
        click('studySelectAll')
        wait(lambda: not any(row['selected'] for row in study.sources), 'Deselect references')
        click('studySelectAll')
        wait(lambda: all(row['selected'] for row in study.sources), 'Select references')
        backend.setDraft('待发送草稿')
        for index, kind in enumerate(('slides', 'map', 'report', 'quiz'), 1):
            click('studyGenerate_' + kind)
            assert not backend.busy
            if kind == 'quiz':
                find('studySetupPrimaryChoice').setProperty('currentIndex', 0)
                click('studyQuestionType_fill')
                click('studyQuestionType_short')
                if preview:
                    capture('学习助手测验配置')
            click('studyConfirmGeneration')
            wait(lambda: len(study.artifacts) == index and not backend.busy,
                 lambda: (kind, toasts, backend._view.busy, backend._view.failed, warnings))
            assert backend._view.draft == '待发送草稿'
            assert study.artifacts[0]['kind'] == kind
            assert len(study.artifacts[0]['sources']) == 2
            assert Path(study.artifacts[0]['path']).parent == topic_root / 'output'
        assert model.skill_reads == 5
        catalog = json.loads((topic_root / 'index.json').read_text())
        assert all(row['path'].startswith('reference/') for row in catalog['sources'])
        assert all(row['path'].startswith('output/') for row in catalog['artifacts'])
        assert any('学习助手 · 主动回忆与间隔复习' == row.get('studyLabel') for row in cowork.recent)
        backend.setDraft('')
        if preview:
            capture('学习助手主页')
        quiz, *html = study.artifacts
        click('studyOpenArtifact_' + quiz['id'])
        assert '1 / 4' in find('studyQuizPosition').property('text')
        click('studyQuizOption_0')
        click('studyQuizAdvance')
        click('studyQuizAdvance')
        click('studyQuizOption_0')
        click('studyQuizOption_2')
        click('studyQuizAdvance')
        click('studyQuizOption_2')
        assert find('studyQuizOptionExplanation_2').property('visible')
        if preview:
            capture('学习助手测验')
        backend.setDraft('题解不覆盖草稿')
        click('studyQuizExplain')
        wait(lambda: model.explanations and not backend.busy, lambda: ('Main agent explanation', toasts, warnings))
        prompt = model.explanations[0]
        assert '我选对的答案是：\n\n- “做小测验”' in prompt
        assert '我漏选的正确答案是：\n\n- “尝试复述”' in prompt
        assert '我错选的答案是：\n\n- “只抄写页码”' in prompt
        assert backend._view.draft == '题解不覆盖草稿'
        backend.setDraft('')
        click('studyQuizAdvance')
        click('studyQuizWrittenAnswer')
        find('studyQuizWrittenAnswer').forceActiveFocus()
        find('studyQuizWrittenAnswer').setProperty('text', 'ACTIVE RECALL')
        click('studyQuizAdvance')
        click('studyQuizAdvance')
        click('studyQuizWrittenAnswer')
        find('studyQuizWrittenAnswer').forceActiveFocus()
        find('studyQuizWrittenAnswer').setProperty('text', 'self test')
        click('studyQuizAdvance')
        click('studyQuizAdvance')
        wait(lambda: find('studyQuizScore').property('visible'), 'Quiz result')
        assert '3 / 4' in find('studyQuizScore').property('text')
        click('studyBackHome')

        if not preview:
            # Native child windows require the native acceptance run.
            find('studyBuddyWidget').setProperty('browserAllowed', False)
        for row in html:
            click('studyOpenArtifact_' + row['id'])
            wait(lambda: study.preview.state.get('previewUrl'), lambda: (row, study.preview.state))
            assert study.preview.state['fileType'] == 'html'
            assert study.preview.state['path'] == row['path']
            assert find('studyBackHome').property('text') == '学习助手'
            if study.webviewAvailable and preview:
                def loaded():
                    loader = find('htmlPreviewBrowser')
                    view = loader and loader.property('item')
                    return (view and view.property('loadProgress') == 100 and not view.property('errorMessage')
                            and view.property('title') == row['title'])
                wait(loaded, lambda: ('Embedded WebView', row, warnings))
                if row['kind'] == 'map':
                    probe_component = QQmlComponent(engine)
                    probe_component.setData(b'''
                        import QtQuick
                        QtObject {
                            property var browser
                            property string script
                            property string outcome: ""
                            function inspect() {
                                browser.runJavaScript(script, value => outcome = String(value))
                            }
                        }
                    ''', QUrl())
                    probe = probe_component.create()
                    assert probe, probe_component.errorString()
                    probe.setProperty('browser', find('htmlPreviewBrowser').property('item'))
                    probe.setProperty('script', """(() => {
                      const branch = document.querySelector('details');
                      if (!branch) return 'missing branch';
                      branch.open = true;
                      branch.querySelector('summary').click();
                      const canvas = document.querySelector('.canvas');
                      const map = document.querySelector('.map');
                      window.__studyTestTransform = getComputedStyle(map).transform;
                      const box = canvas.getBoundingClientRect();
                      canvas.dispatchEvent(new WheelEvent('wheel', {
                        clientX: box.left + 140, clientY: box.top + 110, deltaY: -90,
                        bubbles: true, cancelable: true
                      }));
                      return String(branch.open);
                    })()""")
                    probe.inspect()
                    wait(lambda: probe.property('outcome') == 'false', 'Fold a branch in Qt WebView')
                    QTest.qWait(70)
                    probe.setProperty('script', """String(getComputedStyle(document.querySelector('.map')).transform
                                                          !== window.__studyTestTransform)""")
                    probe.inspect()
                    wait(lambda: probe.property('outcome') == 'true', 'Wheel zoom in Qt WebView')
                    probe.deleteLater()
            click('studyBackHome')
        extra_doc = topic_root / 'output' / '外部资料.html'
        extra_doc.write_text('<!doctype html><html><title>外部资料</title></html>', encoding='utf-8')
        fenced = base / 'fenced.html'
        fenced.write_text('```html\n<!doctype html><html></html>\n```', encoding='utf-8')
        try:
            CoworkStudy._verified_output(fenced, 'slides')
        except ValueError:
            pass
        else:
            raise AssertionError('A Markdown fence was accepted as an HTML artifact')
        assert extra_doc.name not in {row['name'] for row in study.artifacts}
        click('studyRefreshArtifacts')
        wait(lambda: any(row['name'] == extra_doc.name for row in study.artifacts), 'Output refresh')
        extra = next(row for row in study.artifacts if row['name'] == extra_doc.name)
        assert extra['kind'] == 'file'
        extra_doc.unlink()
        click('studyRefreshArtifacts')
        wait(lambda: extra['id'] not in {row['id'] for row in study.artifacts}, 'Refresh removes missing file')
        extra_reference = topic_root / 'reference' / '补充资料.txt'
        extra_reference.write_text('主动回忆。', encoding='utf-8')
        study.selectSource(study.sources[0]['id'], False)
        selected_before = study.sources[0]['id']
        reference_menu()
        click('studyReferenceMenuRefresh')
        wait(lambda: any(row['name'] == extra_reference.name for row in study.sources), 'Reference refresh')
        assert not next(row for row in study.sources if row['id'] == selected_before)['selected']
        extra_reference.unlink()
        click('studyRefreshReferences')
        wait(lambda: len(study.sources) == 2 and not study.refreshing, 'Remove deleted reference')
        study.selectSource(selected_before, True)

        first = 'studyOpenArtifact_' + quiz['id']
        click(first, Qt.RightButton)
        menu = find('studyFileMenu')
        wait(lambda: menu.property('opened') and not menu.property('animating'), 'Artifact menu')
        highlight = find(first).property('background')
        color = highlight.property('color')
        changes = []
        highlight.colorChanged.connect(lambda: changes.append(highlight.property('color')))
        for action in ('studyArtifactCopy', 'studyArtifactAttach', 'studyArtifactReveal'):
            item = find(action)
            QTest.mouseMove(window, item.mapToScene(item.boundingRect().center()).toPoint(), 30)
        assert highlight.property('color') == color and not changes, 'Selected row flickered while entering the menu'
        click('studyArtifactCopy')
        assert QGuiApplication.clipboard().mimeData().urls()[0].toLocalFile() == quiz['path']
        click(first, Qt.RightButton)
        click('studyArtifactAttach')
        assert backend._view.attachments[0]['path'] == quiz['path']
        backend.removeAttachment(backend._view.attachments[0]['id'])
        click('studyOpenSource_' + selected_before, Qt.RightButton)
        assert menu.property('folder') == 'reference'
        assert not find('studyAddArtifactReference').property('visible')
        click('studyArtifactCopy')
        assert QGuiApplication.clipboard().mimeData().urls()[0].toLocalFile() == str(imported)
        click(first, Qt.RightButton)
        click('studyAddArtifactReference')
        wait(lambda: len(study.sources) == 3 and not study.importing, 'Add artifact to references')
        copied = Path(study.sources[-1]['path'])
        assert copied.parent == topic_root / 'reference'
        assert copied.read_bytes() == Path(quiz['path']).read_bytes()
        copied.unlink()
        click('studyRefreshReferences')
        wait(lambda: len(study.sources) == 2 and not study.refreshing, 'Remove copied fixture')
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(extra_material)), QUrl.fromLocalFile(quiz['path'])])
        clipboard.setMimeData(mime)
        reference_menu()
        click('studyReferenceMenuPaste')
        wait(lambda: len(study.sources) == 4 and not study.importing, 'Paste two files into references')
        for source in (extra_material, Path(quiz['path'])):
            target = topic_root / 'reference' / source.name
            assert target.read_bytes() == source.read_bytes()
            target.unlink()
        click('studyRefreshReferences')
        wait(lambda: len(study.sources) == 2 and not study.refreshing, 'Remove pasted fixtures')
        if preview:
            click(first, Qt.RightButton)
            capture('学习助手文件菜单')
            QTest.keyClick(window, Qt.Key_Escape)
        original = study.instanceId
        if not preview:
            assert not cowork.saveInstance('', 'study', '第二个学习实例', str(workspace))
            assert study.instanceId != original and not study.sources and not study.artifacts
            second_root = Path(study.workspacePath)
            assert second_root != topic_root and second_root.parent == workspace
            assert (second_root / 'index.json').is_file()
            assert not cowork.renameInstance(study.instanceId, '第二个主题改名')
            assert Path(study.workspacePath) == second_root
            click('studyGenerate_research')
            assert not find('studyConfirmGeneration').property('enabled')
            find('studySetupTopic').setProperty('text', '间隔复习的证据有哪些？')
            find('studySetupSecondaryChoice').setProperty('currentIndex', 1)
            assert not find('studyConfirmGeneration').property('enabled')
            find('studySetupSecondaryChoice').setProperty('currentIndex', 0)
            click('studyConfirmGeneration')
            wait(lambda: len(study.artifacts) == 1 and not backend.busy, 'Research without local references')
            research = study.artifacts[0]
            assert research['kind'] == 'research' and research['name'].endswith('.html')
            assert {'web_search', 'web_fetch', 'web_download_pdf', 'ocr_pdf'} <= model.research_tools
            paper = second_root / 'reference' / '研究论文.pdf'
            writer = QPdfWriter(str(paper))
            writer.setResolution(72)
            scan = QImage(320, 90, QImage.Format.Format_RGB32)
            scan.fill(Qt.white)
            text_painter = QPainter(scan)
            text_painter.drawText(15, 30, 'Rasterized PDF source')
            text_painter.end()
            pdf_painter = QPainter(writer)
            pdf_painter.drawImage(30, 30, scan)
            pdf_painter.end()
            del writer
            study._on_agent_event(backend._view, {
                'type': 'tool', 'name': 'web_download_pdf', 'state': 'done',
                'result': json.dumps({'path': str(paper), 'url': 'https://papers.example/study.pdf'}),
            })
            assert any(row['path'] == str(paper) for row in study.sources)
            model.scan = str(paper)
            assert backend._send('验收扫描件的第 1 页。', use_composer=False)
            wait(lambda: not backend.busy and model.ocr_receipt and len(study.sources) == 2,
                 lambda: ('PDF OCR saved and indexed', model.ocr_receipt, toasts, backend._view.failed, warnings))
            ocr_path = Path(study.sources[-1]['path'])
            assert ocr_path.parent == paper.parent and 'OCR-FIXTURE-TRANSCRIPTION' in ocr_path.read_text()
            assert 'OCR-FIXTURE-TRANSCRIPTION' not in model.ocr_receipt and 'base64' not in model.ocr_receipt
            [(messages, tools)] = model.ocr_requests
            assert [message['role'] for message in messages] == ['system', 'user'] and not tools
            image_url = messages[1]['content'][-1]['image_url']['url']
            assert image_url.startswith('data:image/jpeg;base64,')
            rendered = QImage.fromData(base64.b64decode(image_url.split(',', 1)[1]))
            assert not rendered.isNull() and rendered.pixelColor(0, 0).name() == '#ffffff'
            cowork.openRole(original)
            wait(lambda: len(study.sources) == 2 and len(study.artifacts) == 4, 'Restore original instance')
            target_row = study.artifacts[0]
            target_path = Path(target_row['path'])
            old = backend._view
            transcript = Path(old.file)
            assert transcript.is_file() and backend.messageCount > 0
            click('studySettings')
            click('studyClearChat')
            click('studyConfirmDeleteAction')
            wait(lambda: not transcript.exists() and backend._view is not old and not backend.activeSession
                 and backend.messageCount == 0, lambda: ('Clear chat deleted the native transcript', toasts, warnings))
            assert study.instanceId == original and target_path.is_file() and len(study.sources) == 2
            click('studyOpenArtifact_' + target_row['id'], Qt.RightButton)
            click('studyArtifactDelete')
            temp_trash = base / 'trash'
            with patch('app.cowork_study.QFile') as file:
                def move():
                    target_path.rename(temp_trash)
                    return True
                file.return_value.moveToTrash.side_effect = move
                click('studyConfirmDeleteAction')
                wait(lambda: not target_path.exists() and len(study.artifacts) == 3, 'Delete real output file')
                file.assert_called_once_with(str(target_path))
            click('studyOpenSource_' + selected_before, Qt.RightButton)
            click('studyArtifactDelete')
            with patch('app.cowork_study.QFile') as file:
                def move_reference():
                    imported.rename(base / 'trashed-reference')
                    return True
                file.return_value.moveToTrash.side_effect = move_reference
                click('studyConfirmDeleteAction')
                wait(lambda: not imported.exists() and len(study.sources) == 1, 'Delete imported reference')
                assert reference.is_file(), 'The original imported file must stay in place'
        relevant = [message for message in warnings if any(name in message for name in ('StudyBuddyPane', 'StudySetup', 'StudyQuiz'))]
        assert not relevant, relevant
        print('STUDY_BUDDY_UI_OK: Pi generation, WebView document, quiz, isolated study sources and resizable sections', flush=True)
        if preview:
            preview(app, backend, window)
    finally:
        window.hide()
        QTest.qWait(50)
        if not preview:
            QGuiApplication.clipboard().clear()
        backend.close()
        shiboken6.delete(engine)


if __name__ == '__main__':
    with TemporaryDirectory(prefix='umeko-study-smoke-') as temporary:
        exercise(Path(temporary).resolve())
