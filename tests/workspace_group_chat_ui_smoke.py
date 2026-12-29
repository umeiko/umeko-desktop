"""Exercise the workspace group with real QML and Pi against a loopback model."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sqlite3
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
PREVIEW = '--preview' in sys.argv
if not PREVIEW:
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ['UMEKO_LANGUAGE'] = 'zh'

from PySide6.QtCore import QObject, QPoint, QTimer, Qt, QUrl
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application


def run(folder):
    os.environ['UMEKO_DATA_DIR'] = str(folder / 'profile')
    first, second, third = [f'018faaaa-0000-7000-8000-{i:012d}' for i in (1, 2, 3)]
    workspace = folder / '产品资料'
    workspace.mkdir()
    engineering = folder / '工程文件'
    engineering.mkdir()
    artifact = workspace / '整理报告.md'
    artifact.write_text('# 进度汇报\n\n文档已完成。\n', encoding='utf-8')
    (engineering / artifact.name).write_text(artifact.read_text(encoding='utf-8'), encoding='utf-8')
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            names = {tool.get('function', {}).get('name') for tool in body.get('tools', [])}
            requests.append((names, body.get('messages', [])))
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()

            def emit(delta, finish=None):
                data = {'id': 'group-fixture', 'object': 'chat.completion.chunk', 'created': 1,
                        'model': 'fixture', 'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
                self.wfile.write(('data: ' + json.dumps(data) + '\n\n').encode())

            emit({'role': 'assistant'})
            if 'submit_to_chatgroup' in names and body['messages'][-1]['role'] != 'tool':
                emit({'tool_calls': [{'index': 0, 'id': f'call-group-{len(requests)}', 'type': 'function',
                     'function': {'name': 'submit_to_chatgroup', 'arguments': json.dumps({
                         'text': '整理报告已完成，可以预览。', 'items': [{'path': artifact.name}]})}}]})
                emit({}, 'tool_calls')
            else:
                emit({'content': '测试会话工作完成。'})
                emit({}, 'stop')
            self.wfile.write(b'data: [DONE]\n\n')

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    store = Store()
    store.data['agent']['agentDir'] = str(folder / 'agent')
    store.data['agent']['safeMode'] = True
    store.data['workspace'] = str(workspace)
    store.data['projects'] = [
        {'id': 'group-smoke', 'name': '产品资料', 'path': str(workspace)},
        {'id': 'group-smoke-engineering', 'name': '工程文件', 'path': str(engineering)},
    ]
    store.data['providers'] = [{'id': 'local', 'name': '本地预览模型', 'api': 'openai',
        'baseUrl': f'http://127.0.0.1:{server.server_port}/v1', 'key': 'fixture-key',
        'proxy': {'mode': 'direct'}, 'models': [{'upstream': 'fixture', 'alias': 'fixture'}]}]
    store.data['selectedProvider'], store.data['selectedModel'] = 'local', 'fixture'
    store.save()
    sessions = []
    directory = store.directory / 'pi/sessions'
    directory.mkdir(parents=True, exist_ok=True)
    examples = [(first, '文档整理', workspace, {}), (second, '代码复核', engineering, {}),
                (third, '其他工作', workspace, {'cowork': 'example'})]
    if PREVIEW:
        examples.extend([
            ('018faaaa-0000-7000-8000-000000000004', '会议纪要', workspace, {}),
            ('018faaaa-0000-7000-8000-000000000005', '接口检查', engineering, {}),
        ])
    for identifier, title, cwd, extra in examples:
        path = directory / f'2026-11-27T00-00-00Z_{identifier}.jsonl'
        timestamp = '2026-11-27T00:00:00Z'
        entries = [
            {'type': 'session', 'id': identifier, 'version': 3, 'timestamp': timestamp, 'cwd': str(cwd)},
            {'type': 'session_info', 'id': '1a2b3c4d', 'parentId': None, 'timestamp': timestamp, 'name': title},
        ]
        path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries), encoding='utf-8')
        sessions.append({'id': identifier, 'file': str(path), 'workspace': str(cwd), 'title': title,
                         'model': 'fixture', 'provider': 'local', **extra})
    store.save_sessions(sessions)
    app, engine, backend = create_application()
    assert backend.saveDesktopSettings('{"composerSuggestions":false}')
    window = engine.rootObjects()[0]
    window.setTitle('Umeko · 会话群聊预览')
    window.resize(1320, 900)
    group = backend.sessionGroup

    def find(name):
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(reversed(item.childItems()))
        return window.findChild(QObject, name)

    def wait(check, description, seconds=12):
        for _ in range(seconds * 40):
            if check():
                return
            QTest.qWait(25)
        if os.environ.get('UMEKO_GROUP_UI_DIAGNOSTICS'):
            window.grabWindow().save(os.environ['UMEKO_GROUP_UI_DIAGNOSTICS'])
            for state in ('groupChatDetails', 'groupChatMemberPicker', 'groupChatMemberActions'):
                item = find(state)
                print(state, item.property('opened') if item else None, flush=True)
            print('members', group.memberRows, flush=True)
        raise AssertionError(description)

    def click(name, button=Qt.LeftButton):
        wait(lambda: find(name) is not None and find(name).isVisible(), name)
        item = find(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        QTest.mouseClick(window, button, Qt.NoModifier, point)
        QTest.qWait(90)

    def drag(name, target, *, check_preview=False):
        item = find(name)
        point = item.mapToScene(item.boundingRect().center()).toPoint()
        origin = item.mapToScene(item.boundingRect().topLeft()).toPoint()
        if check_preview:
            QTest.mouseMove(window, point, 40)
            identifier = name.removeprefix('sidebarRow_')
            visual = find('sidebarRowVisual_' + identifier)
            title = find('sidebarTitle_' + identifier)
            status = find('sessionStatus_' + identifier)
            preview = find('sidebarSessionDragPreview')
            highlight = find('sidebarHighlight')
            assert highlight.isVisible()
            assert visual.parentItem() is item and title.parentItem() is visual
            title_width = title.width()
            assert status.property('state') == 'finished' and status.property('iconOnly')
            assert not status.isVisible() and not status.property('unread')
            assert not status.findChild(QObject, 'taskStatusIcon').property('visible')
            assert not status.findChild(QObject, 'taskStatusText').property('visible')
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.mouseMove(window, point + QPoint(20, 0), 35)
        if check_preview:
            QTest.qWait(40)
            assert preview.isVisible() and visual.parentItem() is preview
            assert not highlight.isVisible()
            assert item.height() == preview.height() and item.width() == preview.width()
            assert title.parentItem() is visual and title.width() == title_width, (title.width(), title_width)
            assert preview.mapToScene(preview.boundingRect().topLeft()).toPoint() == origin + QPoint(20, 0)
            if image := os.environ.get('UMEKO_SESSION_DRAG_SCREENSHOT'):
                QTest.mouseMove(window, point + QPoint(345, 24), 35)
                QTest.qWait(100)
                assert window.grabWindow().save(image)
        QTest.mouseMove(window, target, 35)
        QTest.qWait(60)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, target)
        QTest.qWait(100)
        if check_preview:
            assert visual.parentItem() is item and not preview.isVisible() and highlight.isVisible()

    def center(name):
        item = find(name)
        return item.mapToScene(item.boundingRect().center()).toPoint()

    def messages():
        return group.chat.history(group.group_chat_store(), 0, 0)['messages']

    def evaluate(item, code):
        expression = QQmlExpression(QQmlEngine.contextForObject(item), item, code)
        value, _ = expression.evaluate()
        assert not expression.hasError(), expression.error().toString()
        return value

    def choose_mention(text, recipient):
        pane = find('workspaceGroupChat')
        composer = find('groupChatComposer')
        composer.forceActiveFocus()
        composer.setProperty('text', '@' + text)
        composer.setProperty('cursorPosition', len(text) + 1)
        wait(lambda: find('groupChatMentionPopup').property('opened'), 'Mention choices did not open')
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: pane.property('recipient') == recipient and composer.property('text').startswith('@'),
             'Mention did not insert the expected inline recipient')

    try:
        click('workspaceGroupChatButton')
        wait(lambda: find('workspaceGroupChat') is not None, 'Group page did not load')
        assert window.property('page') == 'sessionGroup'
        assert not find('chatPage').isVisible()
        candidate_ids = {row['id'] for row in group.candidates}
        if PREVIEW:
            assert {first, second} <= candidate_ids and third not in candidate_ids
        else:
            assert candidate_ids == {first, second}
        assert find('workspacePageTitle').property('text') == '群聊(0)'
        assert '邀请智能体' in find('groupChatEmptyHint').property('text')
        click('groupChatDetailsButton')
        details = find('groupChatDetails')
        assert details.property('opened')
        click('groupChatDetailsButton')
        assert not details.property('visible'), 'The details button reopened its own popup'
        click('groupChatDetailsButton')
        click('groupChatAddMember')
        search = find('groupChatMemberFilter')
        search.setProperty('text', '没有这个会话')
        wait(lambda: find('groupChatMemberCandidate_' + first) is None, 'Search did not filter conversations')
        search.setProperty('text', '')
        workspace_choice = find('groupChatMemberWorkspace')
        workspaces = sorted((str(workspace), str(engineering)))
        workspace_choice.setProperty('currentIndex', workspaces.index(str(engineering)) + 1)
        assert find('groupChatMemberPicker').property('selectedWorkspace') == str(engineering)
        wait(lambda: find('groupChatMemberCandidate_' + first) is None, 'Workspace filter did not apply')
        workspace_choice.setProperty('currentIndex', 0)
        click('groupChatMemberCandidate_' + first)
        wait(lambda: find('groupChatRenameDialog').property('opened'), 'Adding from the picker skipped the nickname')
        assert not group.memberRows, 'The session joined before confirming a nickname'
        click('groupChatCancelNickname')
        wait(lambda: not find('groupChatRenameDialog').property('visible'), 'Nickname cancel did not return')
        if details.property('opened'):
            click('groupChatDetailsButton')
        drag('sidebarRow_' + first, center('workspaceGroupChat'))
        wait(lambda: find('groupChatRenameDialog').property('opened'), 'First workspace drag skipped the nickname')
        assert not group.memberRows, 'The dragged session joined before confirming a nickname'
        find('groupChatRenameInput').setProperty('text', '资料整理')
        click('groupChatSaveNickname')
        wait(lambda: len(group.memberRows) == 1, 'Add conversation did not persist')
        assert group.memberRows[0]['id'] == first and group.memberRows[0]['name'] == '资料整理'
        assert find('workspacePageTitle').property('text') == '群聊(1)'
        wait(lambda: details.property('opened') and find('groupChatMember_agent:' + first),
             'Adding a member did not return to the member panel')
        assert details.property('highlightedMember') == 'agent:' + first
        click('groupChatDetailsButton')
        drag('sidebarRow_' + second, center('workspaceGroupChat'))
        wait(lambda: find('groupChatRenameDialog').property('opened'), 'Dragging a session into the group skipped the nickname')
        assert len(group.memberRows) == 1
        find('groupChatRenameInput').setProperty('text', '工程复核')
        click('groupChatSaveNickname')
        wait(lambda: len(group.memberRows) == 2 and details.property('opened'),
             'Adding a second member did not return to the member panel')
        assert details.property('highlightedMember') == 'agent:' + second
        assert any(row['id'] == second and row['name'] == '工程复核' for row in group.memberRows)
        click('groupChatMember_agent:' + first, Qt.RightButton)
        click('groupChatRenameMember')
        find('groupChatRenameInput').setProperty('text', '资料员')
        click('groupChatSaveNickname')
        wait(lambda: group.memberRows[0]['name'] == '资料员', 'Nickname did not persist')
        if details.property('opened'):
            click('groupChatDetailsButton')
        panel = find('workspaceGroupChat')
        composer = find('groupChatComposer')
        direct = 'agent:' + first
        assert panel.property('recipient') == 'all'
        mention_name = evaluate(panel, 'mentionChoices.find(choice => choice.id === ' + json.dumps(direct) + ').name')
        choose_mention(mention_name, direct)
        composer.setProperty('text', composer.property('text') + '请更新进度')
        # The release runs on the GUI thread. A blocking SQLite busy wait
        # would prevent the timer from running and discard this send.
        with closing(sqlite3.connect(group.database)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            QTimer.singleShot(250, window, writer.rollback)
            click('groupChatSend')
            wait(lambda: not writer.in_transaction, 'The GUI did not release the database lock')
        wait(lambda: any(row['author'] == 'agent:' + first for row in messages()), 'Pi did not report to the group', 25)
        assert any('submit_to_chatgroup' in names and '(from group chat)' in json.dumps(rows)
                   for names, rows in requests)
        reported = next(row for row in messages() if row['author'] == 'agent:' + first)
        assert reported['recipient'] == 'user' and reported['files'][0]['name'] == artifact.name
        first_sent = next(row for row in messages() if row['author'] == 'user' and '请更新进度' in row['text'])
        assert first_sent['recipient'] == direct and panel.property('recipient') == direct
        if not PREVIEW:
            wait(lambda: not backend._pool.find(first).busy and not group.outbox, 'First named turn did not settle')
            second_note = workspace / '合成资料.txt'
            second_note.write_text('Synthetic attachment for workspace recipient smoke.\n', encoding='utf-8')
            assert panel.acceptChatFiles([QUrl.fromLocalFile(str(second_note)).toString()])
            second_text = '再补一份合成资料。'
            composer.setProperty('text', second_text)
            request_start = len(requests)
            with patch.object(group.timer, 'start'):
                click('groupChatSend')
                wait(lambda: len(group.outbox) == 1, 'Second named send did not queue exactly once')
            item, = group.outbox.values()
            sent = item['message']
            assert item['target'] == first and sent['recipient'] == direct and sent['text'] == second_text
            assert len(sent['files']) == 1 and sent['files'][0]['name'] == second_note.name
            assert Path(sent['files'][0]['path']).read_bytes() == second_note.read_bytes()
            assert panel.property('recipient') == direct
            wait(lambda: evaluate(panel, '!sending') and not composer.property('text')
                 and find('groupChatDefaultMentionHint').isVisible()
                 and (card := find(f"groupChatFile_{sent['id']}_0")) and card.isVisible(),
                 'Second attachment and inherited default mention did not render')
            screenshot = os.environ.get('UMEKO_GROUP_RECIPIENT_SCREENSHOT')
            if screenshot:
                QTest.qWait(160)
                assert window.grabWindow().save(screenshot)
            group.drain()
            wait(lambda: any(row['id'] > sent['id'] and row['author'] == direct for row in messages()),
                 'Second named turn did not run in the selected workspace session', 25)
            wait(lambda: not backend._pool.find(first).busy and not group.outbox, 'Second named turn did not settle')
            assert not any(row['id'] > sent['id'] and row['author'] == 'agent:' + second for row in messages())
            assert any(second_text in json.dumps(rows, ensure_ascii=False) for _, rows in requests[request_start:])
        click(f"groupChatFile_{reported['id']}_0")
        wait(lambda: backend.documentPreview.state.get('path') == reported['files'][0]['path'],
             'Artifact did not open in the document pane')
        assert window.property('page') == 'sessionGroup' and not find('chatPage').isVisible()
        click('groupChatAvatar_agent:' + first)
        wait(lambda: window.property('page') == 'chat', 'Opening the member did not exit the group')
        wait(lambda: backend.activeSession == first, 'Previous conversation was not active')
        prompt = find('promptInput')
        prompt.setProperty('text', '返回前的草稿')
        click('workspaceGroupChatButton')
        wait(lambda: window.property('page') == 'sessionGroup', 'Group entry did not reopen')
        click('workspaceGroupChatButton')
        wait(lambda: window.property('page') == 'chat' and backend.activeSession == first,
             'Toggling the group did not return to the previous conversation')
        assert find('promptInput').property('text') == '返回前的草稿'
        prompt.setProperty('text', '')
        if PREVIEW:
            window.showSessionGroup()
            picker = find('groupChatMemberPicker')
            picker.begin()
            wait(lambda: picker.property('opened'), 'Group member picker did not open in preview')
            print('Workspace group preview ready', flush=True)
            app.exec()
        else:
            wait(lambda: not backend._pool.find(first).busy, 'Group turn did not settle')
            previous = messages()[-1]['id']
            backend.send('在这个会话里继续整理。')
            wait(lambda: any(row['id'] > previous and row['author'] == 'agent:' + first for row in messages()),
                 'An ordinary conversation turn did not report progress', 25)
            wait(lambda: not backend._pool.find(first).busy, 'Ordinary turn did not settle')
            click('workspaceGroupChatButton')
            previous = messages()[-1]['id']
            composer = find('groupChatComposer')
            choose_mention('所有人', 'all')
            composer.setProperty('text', composer.property('text') + 'Broadcast dispatch')
            note = workspace / 'acceptance-note.txt'
            note.write_text('Attachment sent with SQLite contention.\n', encoding='utf-8')
            assert find('workspaceGroupChat').acceptChatFiles([QUrl.fromLocalFile(str(note)).toString()])
            with (
                closing(sqlite3.connect(group.database)) as writer,
                patch.object(group.timer, 'start'),
                patch.object(group.chat, 'copy_files', wraps=group.chat.copy_files) as archive,
            ):
                writer.execute('BEGIN IMMEDIATE')
                QTimer.singleShot(250, window, writer.rollback)
                click('groupChatSend')
                wait(lambda: len(group.outbox) == 2, 'Broadcast did not queue both members')
                assert not writer.in_transaction
                archive.assert_called_once()
            sent = [row for row in messages() if row['id'] > previous and row['author'] == 'user']
            assert len(sent) == 1 and sent[0]['recipient'] == 'all'
            assert {item['target'] for item in group.outbox.values()} == {first, second}
            assert Path(sent[0]['files'][0]['path']).read_bytes() == note.read_bytes()
            group.drain()
            assert len(group.outbox) == 1, 'One dispatch tick started both idle members'
            group.drain()
            assert not group.outbox, 'The next dispatch tick did not start the other member'
            wait(lambda: {row['author'] for row in messages() if row['id'] > previous}
                 >= {'agent:' + first, 'agent:' + second}, 'Broadcast lost a member report', 25)
            wait(lambda: all(not backend._pool.find(sid).busy for sid in (first, second)),
                 'Broadcast turns did not settle')
            click('groupChatDetailsButton')
            click('groupChatClearHistory')
            with closing(sqlite3.connect(group.database)) as reader:
                reader.execute('BEGIN')
                assert reader.execute('SELECT COUNT(*) FROM global_chat_messages').fetchone()[0] > 0
                QTimer.singleShot(250, window, reader.rollback)
                click('groupChatConfirmClear')
                wait(lambda: not reader.in_transaction, 'The GUI did not release the read lock')
            wait(lambda: not messages() and find('groupChatMessages').property('count') == 0,
                 'Clear did not recover after the lock')
            assert first in group.aliases and second in group.aliases
            panel = find('workspaceGroupChat')
            choose_mention(mention_name, direct)
            blocked = composer.property('text') + '移除收件人后保留这条草稿'
            composer.setProperty('text', blocked)
            click('groupChatDetailsButton')
            click('groupChatMember_agent:' + first, Qt.RightButton)
            click('groupChatRemoveMember')
            wait(lambda: first not in group.aliases and not find('groupChatSend').isEnabled(),
                 'Removing the selected recipient enabled a broadcast')
            if details.property('opened'):
                click('groupChatDetailsButton')
            request_start = len(requests)
            assert composer.property('text') == blocked and evaluate(panel, 'removedDraftMentions.length') == 1
            assert evaluate(panel, 'selectedMention === null')
            composer.forceActiveFocus()
            QTest.keyClick(window, Qt.Key_Return)
            QTest.qWait(250)
            assert composer.property('text') == blocked
            assert not messages() and not group.outbox and len(requests) == request_start
            click('sidebarRow_' + first)
            wait(lambda: window.property('page') == 'chat' and backend.activeSession == first,
                 'Selecting another conversation did not close the group')
            count = len(requests)
            backend.send('移出群聊后，在普通会话里继续。')
            wait(lambda: len(requests) > count, 'Pi did not start after removing the member', 25)
            assert 'submit_to_chatgroup' not in requests[count][0]
            wait(lambda: not backend._pool.find(first).busy, 'Final Pi turn did not settle')
            project = next(row for row in backend.projectRows if row['kind'] == 'project' and row['title'] == '工程文件')
            target_row = 'sidebarRow_' + project['id']
            wait(lambda: find(target_row) is not None, 'Target project is missing')
            target = center(target_row)
            original = Path(sessions[0]['file'])
            before = original.read_bytes()
            drag('sidebarRow_' + first, target, check_preview=True)
            wait(lambda: find('sessionTransferDialog').property('opened'), 'Project drop did not ask for confirmation')
            click('cancelSessionTransfer')
            assert original.read_bytes() == before
            drag('sidebarRow_' + first, target)
            click('cloneSessionTransfer')
            wait(lambda: len([row for row in backend._sessions if row['title'] == '文档整理']) == 2,
                 'Clone did not appear in the target project')
            clone = next(row for row in backend._sessions if row['title'] == '文档整理' and row['id'] != first)
            assert clone['workspace'] == str(engineering)
            assert original.read_bytes() == before
            assert Path(clone['file']).read_bytes().split(b'\n', 1)[1] == before.split(b'\n', 1)[1]
            drag('sidebarRow_' + first, center(target_row))
            click('confirmSessionTransfer')
            wait(lambda: backend._pool.find(first).workspace == str(engineering), 'Move did not update the active workspace')
            moved = original.read_bytes().split(b'\n', 1)
            assert json.loads(moved[0])['cwd'] == str(engineering)
            assert json.loads(moved[0])['id'] == first and moved[1] == before.split(b'\n', 1)[1]
            drag('sidebarRow_' + first, QPoint(-25, center('sidebarRow_' + first).y()))
            assert not find('sessionTransferDialog').property('visible')
            assert not find('sessionExportFolderPicker')
            assert original.read_bytes().split(b'\n', 1) == moved
            drag('sidebarRow_' + clone['id'], center('workspaceGroupChatButton'))
            wait(lambda: window.property('page') == 'sessionGroup' and find('groupChatRenameDialog').property('opened'),
                 'Dropping on the group shortcut did not open the invitation')
            click('groupChatCancelNickname')
            wait(lambda: not find('groupChatRenameDialog').property('visible'), 'Cancelling the nickname did not close the invitation')
            assert clone['id'] not in group.aliases
            print('Workspace group and session drag: nickname, menu toggle, reporting, preview, clone, move and outside-drop cancellation verified.')
    finally:
        backend.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


if __name__ == '__main__':
    with TemporaryDirectory(prefix='umeko-workspace-group-') as folder, patch(
            'app.storage.protect', side_effect=lambda value, *_, **__: value):
        run(Path(folder).resolve())
