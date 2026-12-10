"""Exercise the real Widget and Pi runtime with isolated demo data."""
from datetime import datetime, timedelta, timezone
import json
import os
import re
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtGui import QFontDatabase
from PySide6.QtTest import QTest
from app.integration import Completion
from main import create_application

class Fixture:
    ready = True
    calls = 0
    def complete(self, model, messages, tools, max_tokens):
        self.calls += 1
        last = messages[-1]
        content = last.get('content', '')
        if not isinstance(content, str):
            content = '\n'.join(part.get('text', '') for part in content if part.get('type') == 'text')
        if content == 'Verify the direct timer tool':
            available = {tool.get('function', tool).get('name') for tool in tools}
            assert 'scheduled_task' in available and 'umeko_desktop' not in available, available
            return Completion(tool_calls=[{'id':'direct-timer-in-test','name':'scheduled_task',
                'arguments':{'action':'create','name':'Native tool test','message':'Verification',
                             'enabled':False,'schedule':{'frequency':'once','delay_value':5,'delay_unit':'minutes'}}}])
        request = re.search(r'requestId=([a-f0-9]{32})', content)
        if request and 'Agent Bus sender' in content:
            return Completion(tool_calls=[{'id': 'timer-reply-' + request[1], 'name': 'umeko_desktop',
                'arguments': {'operation': 'agent_bus.reply', 'arguments': {'requestId': request[1],
                    'status': 'completed', 'result': 'Timer received by the real global Agent.'}}}])
        return Completion("【演示】任务已完成。" if language == "zh" else "[Demo] Task completed.")

def until(test, label, attempts=400):
    for _ in range(attempts):
        if test():
            return
        QTest.qWait(50)
    raise AssertionError(label)

language = sys.argv[1] if len(sys.argv) > 1 else 'zh'
output = sys.argv[2] if len(sys.argv) > 2 else str(root/'build/scheduled-tasks-ui/style')
Path(output).parent.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory(prefix='umeko-scheduled-demo-') as temp:
    profile = Path(temp)
    os.environ.update(UMEKO_DATA_DIR=str(profile / 'data'),
                      PI_CODING_AGENT_DIR=str(profile / 'agent'))
    fixture = Fixture()
    with patch('app.controller.load_adapter', return_value=fixture):
        app, engine, backend = create_application()
    backend.store.data['ui']['language'] = language
    backend.appearanceChanged.emit()
    QFontDatabase.addApplicationFont('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc')
    window = engine.rootObjects()[0]
    window.setWidth(1440)
    window.setHeight(950)
    window.show()
    QTest.qWaitForWindowExposed(window, 2000)
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))

    def find(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name:
                return item
            pending.extend(item.childItems())
        return window.findChild(QObject, name)

    def click(name):
        item = find(name)
        assert item is not None and item.property('enabled'), name
        item.clicked.emit()

    def screenshot(kind):
        QTest.qWait(200)
        image = window.grabWindow()
        assert image.width() == window.width() and image.height() == window.height() and image.width() >= 900, (image.size(), window.size())
        assert image.save(f'{output}-{kind}-{language}.png')

    workspace = profile / 'demo-project'
    workspace.mkdir()
    attachment = workspace / 'demo-notes.txt'
    attachment.write_text('DEMO / 演示数据', encoding='utf-8')
    backend.store.data.update(selectedProvider='internal', selectedModel='umeko-default',
        providers=[{'id':'internal','name':'Demo / 演示','api':'internal','baseUrl':'','key':'',
                    'models':[{'upstream':'default','alias':'umeko-default'}]}],
        )
    backend.setWorkspace(QUrl.fromLocalFile(str(workspace)).toString())
    assert backend.addAttachments(json.dumps([QUrl.fromLocalFile(str(attachment)).toString()]))
    foreground = backend._view
    draft = '【演示】这段未发送草稿应保持原样。' if language == 'zh' else '[Demo] Keep this unsent draft.'
    until(lambda: find('promptInput') is not None, 'Composer not ready')
    find('promptInput').setProperty('text', draft)
    assert foreground.draft == draft
    before = (foreground.draft, list(foreground.attachments))
    manager = backend.desktopPlugins
    bus = manager.global_agents
    connected = bus.handle('create', {'name': '演示 · 整理助手', 'model': 'umeko-default', 'instructions': 'Reply to every Agent Bus request explicitly.'})['id']
    unconnected = bus.handle('create', {'name': '演示 · 未关联助手', 'model': 'umeko-default'})['id']
    bus.handle('setBridge', {'id': 'session:' + foreground.key, 'agentId': connected, 'enabled': True})
    try:
        assert manager.enabled('scheduled-tasks')
        menu = find('desktopPluginSessionMenu')
        assert menu is not None
        click('desktopPluginMenuButton')
        until(lambda: menu.property('desiredOpen') and not menu.property('animating'), 'Widget menu did not settle')
        until(lambda: find('openDesktopPlugin_scheduled-tasks') is not None, 'Widget menu entry missing')
        entry = find('openDesktopPlugin_scheduled-tasks')
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, entry.mapToScene(entry.boundingRect().center()).toPoint())
        until(lambda: find('scheduledTasksWidget') is not None, 'Scheduled Tasks did not open')
        panel = find('scheduledTasksWidget')
        until(lambda: panel.property('readyForInteraction') and not panel.property('pending') and not panel.property('hostRequest'), 'Widget not ready')
        assert panel.property('error') == '' and not manager.page['error'], (panel.property('error'), manager.page['error'])
        def values(name):
            value = panel.property(name)
            return value.toVariant() if hasattr(value, 'toVariant') else value

        def save_task(name, frequency, enabled, target=0):
            find('scheduledTaskName').setProperty('text', name)
            find('scheduledTaskPrompt').setProperty('text', '【演示】请整理任务摘要。' if language == 'zh' else '[Demo] Summarize this task.')
            find('scheduledTaskFrequency').setProperty('currentIndex', frequency)
            find('scheduledTaskTarget').setProperty('currentIndex', target)
            if frequency == 0:
                find('scheduledTaskDate').setProperty('text', due.strftime('%Y-%m-%d'))
                find('scheduledTaskTime').setProperty('text', due.strftime('%H:%M:%S'))
                find('scheduledTaskZone').setProperty('text', 'UTC')
            else:
                find('scheduledTaskIntervalUnit').setProperty('currentIndex', 2)
                find('scheduledTaskInterval').setProperty('text', '0.24999')
                assert not find('scheduledTaskSave').property('enabled')
                find('scheduledTaskInterval').setProperty('text', '0.25')
            find('scheduledTaskEnabled').setProperty('checked', enabled)
            screenshot('editor' if frequency == 0 else 'interval-editor')
            click('scheduledTaskSave')
            until(lambda: panel.property('page') == 'list' and not panel.property('pending'), 'Save failed')
            return next(task for task in values('tasks') if task['name'] == name)

        def agent(method, args=None, caller=None):
            result = []
            immediate = manager.widget_tools.call(caller or foreground,
                {'name':'scheduled_task', 'arguments':{'action':method, **(args or {})}}, result.append)
            if immediate is not None:
                return immediate
            until(lambda: result, 'Direct timer tool did not return its final result')
            return result[0]

        def color(task):
            name = 'scheduledTaskAccent_' + task['id']
            until(lambda: find(name) is not None, 'Task color marker missing')
            return find(name).property('color').name()

        def open_history(task):
            click('scheduledTaskHistory_' + task['id'])
            until(lambda: panel.property('page') == 'history' and not panel.property('pending'), 'History did not open')

        def complete_runs(count):
            try:
                until(lambda: len(values('runs')) == count and all(r['state'] == 'delivered' for r in values('runs')),
                      f'Expected {count} delivered runs', attempts=1000)
            except AssertionError as error:
                raise AssertionError(f'{error}: {values("runs")}; {panel.property("error")}') from error
            return values('runs')

        due = datetime.now(timezone.utc) + timedelta(seconds=24)
        names = (['【演示】项目摘要', '【演示】委派整理助手', '【演示】每隔 0.25 分钟检查']
                 if language == 'zh' else ['[Demo] Project digest', '[Demo] Delegate to global Agent', '[Demo] Every 0.25 minutes'])
        tasks = []
        colors = {}
        for name, frequency, enabled, target in zip(names, (0, 0, 1), (True, True, False), (0, 1, 0)):
            click('scheduledNewOrBack')
            task = save_task(name, frequency, enabled, target)
            tasks.append(task)
            colors[task['id']] = color(task)
        primary, linked, inactive = tasks
        assert len(set(colors.values())) == 3, colors
        assert {task['id']: color(task) for task in tasks} == colors
        assert primary['next_at'] == linked['next_at'] == int(due.timestamp())
        assert not inactive['enabled'] and inactive['next_at'] is None
        countdown_name = 'scheduledTaskCountdown_' + primary['id']
        assert find(countdown_name).isVisible()
        first_countdown = find(countdown_name).property('text')
        until(lambda: find(countdown_name).property('text') != first_countdown, 'Visible countdown did not tick')
        assert not find('scheduledTaskCountdown_' + inactive['id']).isVisible()
        screenshot('multi-task-list')
        original_theme = backend.store.data['theme']
        backend.setTheme('dark')
        until(lambda: all(color(task) != colors[task['id']] for task in tasks), 'Dark task colors did not update')
        assert len({color(task) for task in tasks}) == 3
        screenshot('multi-task-dark')
        backend.setTheme(original_theme)
        until(lambda: all(color(task) == colors[task['id']] for task in tasks), 'Light task colors did not restore')

        open_history(primary)
        click('scheduledTaskRunNow')
        primary_runs = complete_runs(2)
        assert {r['scheduled_at'] for r in primary_runs} == {None, int(due.timestamp())}
        screenshot('multi-task-history')
        click('scheduledRunPrompt_' + primary_runs[0]['id'])
        until(lambda: find('scheduledPromptDialog').property('opened'), 'Prompt preview did not open')
        screenshot('prompt')
        click('scheduledPromptClose')
        until(lambda: not find('scheduledPromptDialog').property('visible'), 'Prompt preview did not close')
        click('scheduledNewOrBack')
        until(lambda: not panel.property('pending'), 'List did not refresh')
        assert {task['id']: color(task) for task in tasks} == colors

        open_history(linked)
        linked_runs = complete_runs(1)
        assert linked_runs[0]['scheduled_at'] == int(due.timestamp())
        sessions = [run['session_id'] for run in primary_runs + linked_runs]
        assert sessions[0] == sessions[1] == foreground.id and sessions[2]
        assert any(row['target'] == 'agent:' + connected for row in bus.requests.values())
        assert unconnected not in {row['id'].removeprefix('agent:') for row in values('targets')}
        click('scheduledNewOrBack')
        until(lambda: not panel.property('pending'), 'List did not refresh')

        open_history(inactive)
        assert values('runs') == []
        assert fixture.calls >= 3, fixture.calls
        wakes = [row for row in foreground.messages if row.get('scheduledWake')]
        assert len(wakes) == 2 and all(row['text'] == primary['message'] for row in wakes), wakes
        until(lambda: any(find('scheduledWakeLabel_' + str(i)) is not None
                          and find('scheduledWakeLabel_' + str(i)).isVisible()
                          for i in range(12)), 'Scheduled wake-up bubble label missing')
        target_record = bus.records[connected]
        assert any(row.get('scheduledWake') and row['text'] == linked['message']
                   for row in target_record.messages), target_record.messages
        from app.transcripts import present
        entries = [json.loads(line) for line in Path(foreground.file).read_text(encoding='utf-8').splitlines()]
        history, _ = present([entry for entry in entries if entry.get('id')], str(workspace))
        assert [row['text'] for row in history if row.get('scheduledWake')] == [primary['message']] * 2
        assert backend._view is foreground and (foreground.draft, foreground.attachments) == before
        click('scheduledNewOrBack')
        until(lambda: not panel.property('pending'), 'List did not refresh')

        # The direct tool routes by its actual caller and returns completed Widget results.
        allowed_targets = agent('targets')['result']['targets']
        assert {row['id'] for row in allowed_targets} == {'main', 'agent:' + connected}
        extra = []
        for unit in ('hours', 'days'):
            reply = agent('create', {'name':'Agent-created ' + unit, 'message':'Demo interval', 'enabled':False,
                'schedule':{'frequency':'interval', 'interval_value':0.5, 'interval_unit':unit}})
            assert reply['ok'], reply
            extra.append(reply['result']['task_id'])
        assert not agent('create', {'name':'Sixth', 'message':'Must fail', 'enabled':False,
            'schedule':{'frequency':'interval','interval_value':1,'interval_unit':'hours'}})['ok']
        assert len(agent('list')['result']['tasks']) == 5
        assert agent('enable', {'task_id':extra[0]})['ok']
        assert agent('disable', {'task_id':extra[0]})['ok']
        from app.pi_sessions import SessionState
        other = SessionState(id='other-demo', workspace=str(workspace), model='umeko-default', provider='internal')
        backend._pool.touch(other)
        assert all(task['global'] for task in agent('list', caller=other)['result']['tasks'])
        assert len(agent('list', caller=other)['result']['tasks']) == 1
        assert not agent('delete', {'task_id':extra[0]}, caller=other)['ok']
        for key in extra:assert agent('delete', {'task_id':key})['ok']

        # A previously valid target is checked again when the timer fires.
        later = datetime.now(timezone.utc) + timedelta(seconds=4)
        revoked = agent('create', {'name':'Disconnected test', 'message':'Must not reach the unlinked Agent',
            'target':'agent:' + connected, 'schedule':{'frequency':'once','first_date':later.strftime('%Y-%m-%d'),
                'local_time':later.strftime('%H:%M:%S'),'zone':'UTC'}})
        assert revoked['ok'], revoked
        bus.handle('setBridge', {'id':'session:' + foreground.id,'agentId':connected,'enabled':False})
        key = revoked['result']['task_id']
        until(lambda: any(row['state'] == 'failed' for row in agent('history', {'task_id':key})['result']['runs']),
              'Disconnected target did not record a failure')
        assert agent('delete', {'task_id':key})['ok']
        bus.handle('setBridge', {'id':'session:' + foreground.id,'agentId':connected,'enabled':True})

        # Immediate model one-shots reuse their expired slot through the real
        # Widget channel, without replacing the manual tasks above.
        countdown_args = {'name':'Agent wake-up slot', 'message':'Resume the local demo', 'enabled':True,
            'schedule':{'frequency':'once','delay_value':0.25,'delay_unit':'minutes'}}
        countdown = agent('create', countdown_args)
        assert countdown['ok'], countdown
        slot = countdown['result']['task_id']

        # The 15-second interval continues for the captured original chat even
        # while another chat is displayed. Drafts and attachments stay in place.
        assert agent('enable', {'task_id':inactive['id']})['ok']
        backend.newSession()
        other_view = backend._view
        until(lambda: backend._view is not foreground, 'New chat did not activate')
        def repeated():
            result = agent('history', {'task_id':inactive['id']})
            return result['ok'] and len([row for row in result['result']['runs'] if row['state'] == 'delivered']) >= 2
        until(repeated, 'Background periodic timer did not fire twice', attempts=1000)
        assert backend._view is other_view
        periodic = agent('history', {'task_id':inactive['id']})['result']['runs']
        assert abs(periodic[0]['scheduled_at'] - periodic[1]['scheduled_at'] - 15) < 0.000001
        assert all(row['session_id'] == foreground.id for row in periodic)
        assert agent('disable', {'task_id':inactive['id']})['ok']
        first_slot_runs = agent('history', {'task_id':slot})['result']['runs']
        assert len(first_slot_runs)==1 and first_slot_runs[0]['state']=='delivered', first_slot_runs
        before_reuse = agent('list')['result']['tasks']
        replacement = agent('create', {**countdown_args, 'schedule':{'frequency':'once','delay_value':5,'delay_unit':'minutes'}})
        assert replacement['ok'] and replacement['result']['task_id']==slot, replacement
        assert len(agent('list')['result']['tasks'])==len(before_reuse)==4
        assert agent('history', {'task_id':slot})['result']['runs']==first_slot_runs
        assert (foreground.draft, foreground.attachments) == before
        backend.openSession(foreground.id)
        until(lambda: backend._view is foreground, 'Original chat did not reactivate')
        assert manager.openPage('scheduled-tasks')
        until(lambda: find('scheduledTasksWidget') is not None, 'Timer page did not reopen')
        panel = find('scheduledTasksWidget')
        until(lambda: not panel.property('pending') and not panel.property('hostRequest') and values('tasks'), 'Timer page not ready')
        until(lambda: find('scheduledTaskModelSlot_' + slot) is not None, 'Reusable Agent slot is not visible')
        assert find('scheduledTaskModelSlot_' + slot).property('visible')
        screenshot('reusable-agent-slot')
        assert agent('delete', {'task_id':slot})['ok']
        # #147: local-time labels, shared cards and target deletion while the
        # Widget page is closed, using the actual host/worker event route.
        from PySide6.QtCore import QTimeZone
        import sqlite3
        system_zone = bytes(QTimeZone.systemTimeZoneId()).decode()
        click('scheduledNewOrBack')
        until(lambda: not panel.property('hostRequest'), 'Local editor metadata missing')
        assert find('scheduledTaskZone').property('text') == system_zone
        click('scheduledNewOrBack')
        until(lambda: not panel.property('pending'), 'List not ready')
        removed = bus.handle('create', {'name':'演示 · 可删除目标', 'model':'umeko-default'})['id']
        bus.handle('setBridge', {'id':'session:' + foreground.id, 'agentId':removed, 'enabled':True})
        result = agent('create', {'name':'【演示】共享本地时间', 'message':'Retain this history after deleting the target',
            'target':'agent:' + removed, 'schedule':{'frequency':'once','first_date':'2030-01-01',
                'local_time':'04:00:00','zone':'America/Los_Angeles'}})
        assert result['ok'], result
        shared_id = result['result']['task_id']
        until(lambda: any(t['id']==shared_id for t in values('tasks')), 'Shared timer did not appear')
        shared = next(t for t in values('tasks') if t['id']==shared_id)
        assert shared['global'] and not shared['target_missing']
        assert find('scheduledTaskGlobal_' + shared_id).isVisible()
        expected = datetime.fromtimestamp(shared['next_at']).strftime('%Y-%m-%d %H:%M:%S')
        assert expected in find('scheduledTaskNext_' + shared_id).property('text')
        if system_zone == 'Asia/Shanghai':assert expected == '2030-01-01 20:00:00'
        open_history(shared)
        click('scheduledTaskRunNow')
        retained_runs = complete_runs(1)
        manager.closePage()
        until(lambda: find('scheduledTasksWidget') is None, 'Timer page did not close')
        bus.handle('delete', {'id':removed})
        database = manager.root / 'state/scheduled-tasks/application/schedules.sqlite3'
        def orphan_paused():
            db = sqlite3.connect(database)
            try:
                return db.execute('SELECT enabled,next_at FROM schedules WHERE id=?', (shared_id,)).fetchone() == (0,None)
            finally:
                db.close()
        until(orphan_paused, 'Deleting target with the page closed did not pause its timer')
        backend.newSession()
        assert manager.openPage('scheduled-tasks')
        until(lambda: find('scheduledTasksWidget') is not None, 'Shared timer page missing in a new conversation')
        panel = find('scheduledTasksWidget')
        until(lambda: panel.property('readyForInteraction') and not panel.property('pending')
              and len(values('tasks') or ()) == 2, 'New conversation did not list global timers')
        assert {t['id'] for t in values('tasks')} == {linked['id'],shared_id}
        assert all(t['global'] for t in values('tasks'))
        orphan = next(t for t in values('tasks') if t['id']==shared_id)
        assert orphan['target_missing'] and not orphan['enabled'] and orphan['next_at'] is None
        assert find('scheduledTaskTargetName_' + shared_id).property('text').endswith('无' if language=='zh' else 'None')
        screenshot('shared-global-orphan')
        open_history(orphan)
        assert values('runs') == retained_runs
        assert not find('scheduledTaskRunNow').property('enabled')
        click('scheduledNewOrBack')
        until(lambda: not panel.property('pending'), 'Shared list did not return')
        click('scheduledTaskEdit_' + shared_id)
        until(lambda: not panel.property('hostRequest'), 'Orphan editor metadata missing')
        assert find('scheduledTaskTarget').property('currentIndex') >= 0
        assert not find('scheduledTaskEnabled').property('checked')
        click('scheduledTaskSave')
        until(lambda: panel.property('page')=='list' and not panel.property('pending'), 'Orphan disabled edit failed')
        assert agent('delete', {'task_id':shared_id}, caller=backend._view)['ok']
        backend.openSession(foreground.id)
        assert manager.openPage('scheduled-tasks')
        until(lambda: find('scheduledTasksWidget') is not None and find('scheduledTasksWidget').property('readyForInteraction')
              and find('scheduledTasksWidget').property('tasks') is not None, 'Original timer page missing')
        panel = find('scheduledTasksWidget')
        until(lambda: not panel.property('pending') and values('tasks') is not None and len(values('tasks'))==3, 'Original private timers missing')
        # Calendar recurrence UI & direct tool checks (monthly 1st 08:00, weekly Mon/Fri, daily).
        click('scheduledNewOrBack')
        until(lambda: not panel.property('hostRequest'), 'Monthly editor metadata missing')
        find('scheduledTaskName').setProperty('text', '【演示】每月1号早报' if language == 'zh' else '[Demo] Monthly 1st digest')
        find('scheduledTaskPrompt').setProperty('text', '【演示】汇总月度进展。' if language == 'zh' else '[Demo] Summarize monthly progress.')
        find('scheduledTaskFrequency').setProperty('currentIndex', 4)
        find('scheduledTaskMonthDay').setProperty('currentIndex', 0)
        find('scheduledTaskTime').setProperty('text', '25:99')
        assert not find('scheduledTaskSave').property('enabled')
        find('scheduledTaskTime').setProperty('text', '08:00')
        find('scheduledTaskEnabled').setProperty('checked', True)
        assert find('scheduledTaskSave').property('enabled')
        screenshot('monthly-editor')
        click('scheduledTaskSave')
        until(lambda: panel.property('page') == 'list' and not panel.property('pending'), 'Monthly save failed')
        monthly_task = next(t for t in values('tasks') if t['schedule'].get('frequency') == 'monthly')
        assert monthly_task['schedule']['day_of_month'] == 1
        assert monthly_task['schedule']['zone'] == system_zone
        assert ('每月 1 号 08:00' if language == 'zh' else 'Monthly day 1 at 08:00') in find('scheduledTaskNext_' + monthly_task['id']).property('text')

        click('scheduledNewOrBack')
        until(lambda: not panel.property('hostRequest'), 'Weekly editor metadata missing')
        find('scheduledTaskName').setProperty('text', '【演示】每周一五例会' if language == 'zh' else '[Demo] Mon/Fri sync')
        find('scheduledTaskPrompt').setProperty('text', '【演示】准备例会要点。' if language == 'zh' else '[Demo] Prepare sync notes.')
        find('scheduledTaskFrequency').setProperty('currentIndex', 3)
        for day_key in list(values('selectedWeekdays')):
            click('scheduledTaskWeekday_' + day_key)
        assert not find('scheduledTaskSave').property('enabled')
        click('scheduledTaskWeekday_mon')
        click('scheduledTaskWeekday_fri')
        find('scheduledTaskTime').setProperty('text', '09:00')
        find('scheduledTaskEnabled').setProperty('checked', True)
        assert find('scheduledTaskSave').property('enabled')
        screenshot('weekly-editor')
        click('scheduledTaskSave')
        until(lambda: panel.property('page') == 'list' and not panel.property('pending'), 'Weekly save failed')
        weekly_task = next(t for t in values('tasks') if t['schedule'].get('frequency') == 'weekly')
        assert weekly_task['schedule']['weekdays'] == ['mon', 'fri']
        assert weekly_task['schedule']['zone'] == system_zone
        weekly_next = find('scheduledTaskNext_' + weekly_task['id']).property('text')
        assert ('每周一、五 09:00' if language == 'zh' else 'Weekly Mon, Fri at 09:00') in weekly_next, weekly_next
        screenshot('calendar-list')

        assert agent('delete', {'task_id': weekly_task['id']})['ok']
        daily_reply = agent('create', {'name': '【演示】每日早8点' if language == 'zh' else '[Demo] Daily 08:00',
            'message': 'Daily check', 'enabled': True, 'schedule': {'frequency': 'daily', 'local_time': '08:00'}})
        assert daily_reply['ok'] and daily_reply['result']['time_zone'] == system_zone, daily_reply
        daily_id = daily_reply['result']['task_id']
        until(lambda: any(t['id'] == daily_id for t in values('tasks')), 'Daily timer did not appear')
        assert ('每天 08:00' if language == 'zh' else 'Daily at 08:00') in find('scheduledTaskNext_' + daily_id).property('text')
        assert agent('delete', {'task_id': daily_id})['ok']
        assert agent('delete', {'task_id': monthly_task['id']})['ok']
        until(lambda: len(values('tasks')) == 3, 'Calendar test timers were not cleaned up')

        click('scheduledTaskEdit_' + inactive['id'])
        backend.setFontScale(2.0)
        window.setWidth(window.minimumWidth())
        until(lambda: not find('webPane').property('moving') and
              abs(panel.mapToScene(panel.boundingRect().bottomRight()).x() - window.width()) < 1,
              'Narrow pane did not settle inside the window')
        until(lambda: find('scheduledTaskSave').isVisible(), 'Editor footer missing at 200%')
        save = find('scheduledTaskSave')
        toggle = find('scheduledTaskEnabled')
        assert toggle.mapToScene(toggle.boundingRect().topRight()).x() <= save.mapToScene(save.boundingRect().topLeft()).x()
        assert save.mapToScene(save.boundingRect().bottomRight()).x() <= panel.mapToScene(panel.boundingRect().bottomRight()).x()
        assert save.mapToScene(save.boundingRect().bottomRight()).x() <= window.width(), (save.mapToScene(save.boundingRect().bottomRight()), panel.mapToScene(panel.boundingRect().bottomRight()), panel.width(), window.width())
        icon, title = find('webPaneWidgetIcon'), find('webPaneTitle')
        assert icon.mapToScene(icon.boundingRect().topRight()).x() < title.mapToScene(title.boundingRect().topLeft()).x()
        screenshot('large-font')
        backend.setFontScale(1.0)
        assert not [w for w in warnings if 'scheduled-tasks/qml' in w], warnings
        manager.closePage()
        assert manager.workers['scheduled-tasks']['ready']
        backend.newSession()
        native_record = backend._view
        native_record.pi_capabilities = {'preset':'custom',
            'custom':{'base':'full','tools':{'umeko_desktop':False},'plugins':{}}}
        assert backend.send('Verify the direct timer tool')
        def completed_direct_tool():
            return next((tool for row in native_record.messages for tool in row.get('tools', [])
                         if tool['name'] == 'scheduled_task' and tool['state'] == 'done'), None)
        until(completed_direct_tool, 'Pi did not call the declared tool directly')
        result = json.loads(completed_direct_tool()['result'])
        assert result['ok'] and result['result']['task_id'], result
        assert agent('delete', {'task_id':result['result']['task_id']}, caller=native_record)['ok']
        print(f'{language}: real main/AgentBus delivery; decimal 15s repeat across foreground switch; disconnected target rejected; Widget Agent CRUD/quota/owner boundaries; local time/global cards/orphan history/default enablement; colors and 200% bounds; drafts/attachments preserved')
    finally:
        backend.close()
        app.processEvents()
