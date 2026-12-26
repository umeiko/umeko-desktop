"""Real QML settings bindings across cached sessions; no provider or desktop I/O."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('QSG_RHI_BACKEND', 'software')

from tests.test_preview_channel import qt_application, isolated_test_module
from PySide6.QtCore import QMetaObject, Qt, QUrl
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow  # Register visual-parent wrappers.
from PySide6.QtTest import QSignalSpy
import shiboken6

from app.controller import Controller
from app.pi_sessions import SessionState
from app.storage import Store


class SessionSettingsDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = qt_application()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='umeko-session-settings-')
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            'UMEKO_DATA_DIR': str(self.directory / 'profile'),
            'PI_CODING_AGENT_DIR': str(self.directory / 'agent'),
        })
        self.environment.start()
        self.addCleanup(self.environment.stop)
        seed = Store()
        seed.data['agent'].update(agentDir=str(self.directory / 'agent'), toolPermissionMode='auto')
        seed.data['ui']['language'] = 'en'
        seed.data['providers'] = [
            {'id': 'fixture-one', 'name': 'Fixture One', 'api': 'openai', 'baseUrl': 'https://example.invalid',
             'key': '', 'models': [{'alias': 'fixture-alpha', 'upstream': 'fixture-alpha',
                 'reasoningLevels': ['low', 'high', 'max'], 'reasoningLevelsAuto': False,
                 'reasoningFormat': 'openai', 'reasoningFormatAuto': False}]},
            {'id': 'fixture-two', 'name': 'Fixture Two', 'api': 'openai', 'baseUrl': 'https://example.invalid',
             'key': '', 'models': [{'alias': 'fixture-beta', 'upstream': 'fixture-beta',
                 'reasoningLevels': ['low', 'high', 'max'], 'reasoningLevelsAuto': False,
                 'reasoningFormat': 'openai', 'reasoningFormatAuto': False}]},
        ]
        seed.data.update(selectedProvider='fixture-one', selectedModel='fixture-alpha')
        seed.save()
        self.enterContext(patch('app.local_capabilities.LocalCapabilities.refresh', lambda _: None))
        self.controller = Controller(ROOT)
        # Keep scheduled pet greetings out of the fixture's model requests.
        self.controller.desktopPlugins.pet.configure({'soulHooksEnabled': False}, persist=False)
        self.addCleanup(self.controller.close)
        self.command = patch.object(self.controller, '_command_pi', side_effect=AssertionError('No kernel command in display test'))
        self.job = patch.object(self.controller, '_job', side_effect=AssertionError('No background job in display test'))
        self.command_mock = self.command.start()
        self.job_mock = self.job.start()
        self.addCleanup(self.command.stop)
        self.addCleanup(self.job.stop)
        self.engine = QQmlApplicationEngine()
        self.addCleanup(self.close_engine)
        self.warnings = []
        self.engine.warnings.connect(lambda errors: self.warnings.extend(error.toString() for error in errors))
        self.engine.rootContext().setContextProperty('backend', self.controller)
        source = '''import QtQuick
import QtQuick.Controls
import "QML_DIRECTORY" as Umeko
ApplicationWindow {
    width: 1200; height: 950; visible: true
    readonly property string searchContext: search.contextKey()
    Umeko.Composer { id: composer; width: parent.width; anchors.bottom: parent.bottom }
    Umeko.AgentSettings { width: parent.width }
    Umeko.ModelPopup { parent: composer.modelAnchor }
    Umeko.ConversationSearch { id: search; visible: false }
    Umeko.McpPanel { objectName: "testMcpPanel"; visible: false }
    Umeko.McpInstaller {}
}'''.replace('QML_DIRECTORY', QUrl.fromLocalFile(str(ROOT / 'app/qml')).toString())
        self.engine.loadData(source.encode('utf-8'))
        self.assertTrue(self.engine.rootObjects(), '\n'.join(self.warnings))
        self.window = self.engine.rootObjects()[0]
        QMetaObject.invokeMethod(self.find('modelPopup'), 'open', Qt.DirectConnection)
        self.application.processEvents()

    def close_engine(self):
        shiboken6.delete(self.engine)

    def tearDown(self):
        self.assertEqual(self.warnings, [])
        self.command_mock.assert_not_called()
        self.job_mock.assert_not_called()

    def descendants(self, root):
        pending, seen = [root], set()
        while pending:
            item = pending.pop()
            identity = shiboken6.getCppPointer(item)[0]
            if identity in seen:
                continue
            seen.add(identity)
            yield item
            pending.extend(item.children())
            if hasattr(item, 'childItems'):
                pending.extend(item.childItems())
            content_property = getattr(item, 'contentItem', None)
            content = content_property() if callable(content_property) else item.property('contentItem')
            if content is not None:
                pending.append(content)

    def find(self, name):
        for item in self.descendants(self.window):
            if item.objectName() == name:
                return item
        self.fail('Missing production QML object: ' + name)

    def session(self, identifier, workspace, *, provider='fixture-one', model='fixture-alpha',
                effort='low', tokens=1200, percent=12.0):
        path = self.directory / workspace if workspace else None
        if path is not None:
            path.mkdir(exist_ok=True)
        workspace_path = str(path) if path is not None else ''
        record = SessionState(id=identifier, title=identifier, workspace=workspace_path,
                              provider=provider, model=model, reasoning_effort=effort,
                              context_usage={'model': model, 'tokens': tokens,
                                             'contextWindow': 10000, 'percent': percent})
        self.controller._sessions.append({'id': identifier, 'title': identifier, 'file': '', 'workspace': workspace_path})
        self.controller.store.data['sessionMeta'][identifier] = {'unread': False}
        self.controller._pool.touch(record)
        return record

    def assert_display(self, record, permission):
        self.application.processEvents()
        selector = self.find('modelSelector')
        texts = [item.property('text') for item in self.descendants(selector) if item.metaObject().indexOfProperty('text') >= 0]
        provider = 'Fixture One' if record.provider == 'fixture-one' else 'Fixture Two'
        self.assertIn(provider, texts)
        self.assertIn(record.model, texts)
        prompt = self.find('promptInput')
        self.assertIn(Path(record.workspace).name, prompt.property('placeholderText'))
        self.assertEqual(self.controller.workspaceName, Path(record.workspace).name)
        badge = self.find('reasoningEffortBadge')
        self.assertEqual(badge.property('text'), '· ' + {'low': 'Low', 'high': 'High', 'max': 'Max', 'off': ''}[record.reasoning_effort])
        self.assertEqual(badge.property('visible'), record.reasoning_effort != 'off')
        # ModelPopup selects reasoning effort with a slider over the model's
        # supported levels, rather than individual effort buttons.
        levels = ['off', *self.controller.reasoningLevels]
        slider = self.find('reasoningEffortSlider')
        self.assertEqual(slider.property('value'), levels.index(record.reasoning_effort))
        self.assertEqual(self.find('reasoningSelectedLabel').property('text'),
                         {'low': 'Low', 'high': 'High', 'max': 'Max', 'off': 'Close'}[record.reasoning_effort])
        for value in ('ask', 'auto'):
            self.assertEqual(self.find('toolPermission_' + value).property('checked'), value == permission)
        usage = self.find('contextUsageIndicator')
        self.assertTrue(usage.property('known'))
        self.assertAlmostEqual(usage.property('fraction'), record.context_usage['percent'] / 100)
        self.assertIn(f"{record.context_usage['percent']:.1f}%", usage.property('description'))
        actual_usage = usage.property('usage')
        if hasattr(actual_usage, 'toVariant'):
            actual_usage = actual_usage.toVariant()
        self.assertEqual(actual_usage['model'], record.model)
        self.assertEqual(actual_usage['tokens'], record.context_usage['tokens'])

    def test_model_workspace_and_global_permission_remain_visible_across_switches(self):
        c = self.controller
        first = self.session('first', 'project-alpha', effort='low', tokens=1200, percent=12.0)
        second = self.session('second', 'project-beta', provider='fixture-two', model='fixture-beta',
                              effort='high', tokens=7300, percent=73.0)
        c.openSession(first.id)
        self.assert_display(first, 'auto')
        # Permission mode is global. Exercise its public setter between the
        # session transitions, then verify that switching preserves the choice.
        permission_changed = QSignalSpy(c.changed)
        QMetaObject.invokeMethod(self.find('toolPermission_ask'), 'clicked', Qt.DirectConnection)
        self.assertEqual(permission_changed.count(), 1)
        self.assertEqual(c.config['agent']['toolPermissionMode'], 'ask')
        self.assert_display(first, 'ask')
        changed, view = QSignalSpy(c.changed), QSignalSpy(c.viewChanged)
        reasoning, context = QSignalSpy(c.reasoningChanged), QSignalSpy(c.contextUsageChanged)
        c.openSession(second.id)
        self.assertEqual(changed.count(), 1)
        self.assertEqual(view.count(), 1)
        self.assertEqual(reasoning.count(), 1)
        self.assertEqual(context.count(), 1)
        self.assert_display(second, 'ask')
        c.setToolPermissionMode('auto')
        self.assert_display(second, 'auto')
        c.openSession(first.id)
        self.assert_display(first, 'auto')

    def test_same_configuration_skips_changed_but_session_only_qml_values_update(self):
        c = self.controller
        first = self.session('same-first', 'shared-project', effort='low', tokens=1200, percent=12.0)
        second = self.session('same-second', 'shared-project', effort='max', tokens=9200, percent=92.0)
        # Populate both sessions' normal read/project metadata before observing
        # the no-global-change transition.
        c.openSession(first.id)
        c.openSession(second.id)
        c.openSession(first.id)
        self.assert_display(first, 'auto')
        changed, view = QSignalSpy(c.changed), QSignalSpy(c.viewChanged)
        reasoning, context = QSignalSpy(c.reasoningChanged), QSignalSpy(c.contextUsageChanged)
        before = c.config
        c.openSession(second.id)
        self.assertEqual(c.config, before)
        self.assertEqual(changed.count(), 0)
        self.assertEqual(view.count(), 1)
        self.assertEqual(reasoning.count(), 1)
        self.assertEqual(context.count(), 1)
        self.assert_display(second, 'auto')

    def test_existing_project_switch_refreshes_workspace_bindings_without_global_refresh(self):
        c = self.controller
        first = self.session('cross-first', 'project-alpha')
        second = self.session('cross-second', 'project-beta', effort='high')
        new_project = self.session('cross-new', 'project-new')
        c._ensure_project(first.workspace)
        c._ensure_project(second.workspace)
        c.openSession(first.id)
        self.assert_display(first, 'auto')
        search = self.find('conversationSearch')
        scope = self.find('searchScope')
        self.assertEqual(search.property('scopeId'), 'global')
        global_context = self.window.property('searchContext')
        scope.setProperty('currentIndex', 1)
        self.assertEqual(search.property('scopeId'), 'project')
        self.assertEqual(self.window.property('searchContext'), 'coding:project:' + first.workspace)
        panel = self.find('testMcpPanel')
        panel.setProperty('scope', 'project')
        label = self.find('mcpConfigPathLabel')
        self.assertEqual(label.property('text'), str(Path(first.workspace) / '.pi/mcp.json'))

        changed, workspace = QSignalSpy(c.changed), QSignalSpy(c.workspaceChanged)
        view = QSignalSpy(c.viewChanged)
        c.openSession(second.id)
        self.assertEqual(changed.count(), 0)
        self.assertEqual(workspace.count(), 1)
        self.assertEqual(view.count(), 1)
        self.assert_display(second, 'auto')
        self.assertEqual(c.workspacePath, second.workspace)
        self.assertEqual(c.config['workspace'], second.workspace)
        self.assertEqual(self.window.property('searchContext'), 'coding:project:' + second.workspace)
        scope.setProperty('currentIndex', 0)
        self.assertEqual(self.window.property('searchContext'), global_context)
        self.assertEqual(json.loads(self.find('testMcpPanel').property('contextKey'))[1], second.workspace)
        self.assertEqual(label.property('text'), str(Path(second.workspace) / '.pi/mcp.json'))

        c.openSession(new_project.id)
        self.assertEqual(changed.count(), 1)
        self.assertEqual(workspace.count(), 2)
        self.assert_display(new_project, 'auto')
        self.assertEqual(self.window.property('searchContext'), global_context)

    def test_project_drafts_switch_without_refreshing_the_provider_catalog(self):
        c = self.controller
        paths = [self.directory / name for name in ('alpha', 'beta', 'new')]
        for path in paths:
            path.mkdir()
        first, second = [c._ensure_project(str(path)) for path in paths[:2]]
        self.assertTrue(c.openProject(first['id']))
        draft = c._view
        changed, workspace = QSignalSpy(c.changed), QSignalSpy(c.workspaceChanged)
        with patch.object(c, '_public_provider_settings', wraps=c._public_provider_settings) as project:
            self.assertTrue(c.openProject(second['id']))
            self.assertEqual(c.workspaceName, 'beta')
            self.assertTrue(c.setWorkspace(str(paths[0])))
            self.assertIs(c._view, draft)
            self.assertEqual(c.workspacePath, str(paths[0]))
            self.assertTrue(c.openProject(second['id'], True))
            self.application.processEvents()
            self.assertEqual(changed.count(), 0)
            self.assertEqual(workspace.count(), 3)
            project.assert_not_called()
        self.assertTrue(c.setWorkspace(str(paths[2])))
        self.assertEqual(changed.count(), 1)
        self.assertEqual(c.workspaceName, 'new')

    def test_lightweight_settings_and_picker_leave_probe_details_in_the_editor(self):
        c = self.controller
        provider = c.store.data['providers'][0]
        model = provider['models'][0]
        model['reasoningDetection'] = {'state': 'known', 'evidence': ['large fixture']}
        provider['models'].append(dict(model, alias='hidden-fixture', hidden=True))
        self.assertNotIn('providers', c.interfaceSettings)
        self.assertNotIn('keys', c.interfaceSettings['server'])
        self.assertEqual(c.modelPickerProviders[0]['models'],
                         [{'alias': model['alias'], 'upstream': model['upstream']}])
        self.assertNotIn('key', c.modelPickerProviders[0])
        self.assertEqual(c.modelReasoningSettings(provider['id'], model['alias'])['reasoningDetection']['evidence'],
                         ['large fixture'])
        self.assertEqual(c.pluginSessionModels[0]['reasoningLevels'], model['reasoningLevels'])
        self.assertNotIn('hidden-fixture', [row['model'] for row in c.pluginSessionModels])
        refreshed = QSignalSpy(c.reasoningDetectionChanged)
        c._publish_stream()
        self.assertEqual(refreshed.count(), 0)
        c.chatChanged.emit()
        self.assertEqual(refreshed.count(), 0)

    def test_model_switch_between_existing_projects_uses_targeted_signals_without_global_changed(self):
        c = self.controller
        first = self.session('model-first', 'project-alpha')
        second = self.session('model-second', 'project-beta', provider='fixture-two', model='fixture-beta')
        c._ensure_project(first.workspace)
        c._ensure_project(second.workspace)
        c.openSession(first.id)
        changed = QSignalSpy(c.changed)
        providers_changed = QSignalSpy(c.providersChanged)
        model_changed = QSignalSpy(c.modelSelectionChanged)
        reasoning_det = QSignalSpy(c.reasoningDetectionChanged)
        c.openSession(second.id)
        self.assertEqual(changed.count(), 0)
        self.assertEqual(providers_changed.count(), 0)
        self.assertEqual(model_changed.count(), 1)
        self.assertEqual(reasoning_det.count(), 1)
        self.assertEqual(c.config['selectedModel'], 'fixture-beta')
        self.assert_display(second, 'auto')

    def _close_popup(self):
        from PySide6.QtTest import QTest
        popup = self.find('modelPopup')
        QMetaObject.invokeMethod(popup, 'close', Qt.DirectConnection)
        for _ in range(100):
            QTest.qWait(20)
            if not popup.property('visible'):
                break
        self.assertFalse(popup.property('visible'))
        return popup

    def test_closed_model_popup_does_zero_model_reasoning_evaluations_on_session_switch(self):
        c = self.controller
        popup = self._close_popup()
        first = self.session('closed-first', 'project-alpha', effort='low')
        second = self.session('closed-second', 'project-beta', provider='fixture-two', model='fixture-beta', effort='high')
        c._ensure_project(first.workspace)
        c._ensure_project(second.workspace)
        c.openSession(first.id)
        self.application.processEvents()
        with patch.object(c._reasoning_discovery, 'settings', wraps=c._reasoning_discovery.settings) as settings_spy, \
                patch.object(c, '_public_provider_settings', wraps=c._public_provider_settings) as pub_spy:
            c.openSession(second.id)
            self.application.processEvents()
            c.openSession(first.id)
            self.application.processEvents()
        self.assertEqual(settings_spy.call_count, 0)
        self.assertEqual(pub_spy.call_count, 0)
        # Opening the popup immediately populates the list and slider bindings.
        QMetaObject.invokeMethod(popup, 'open', Qt.DirectConnection)
        self.application.processEvents()
        self.assert_display(first, 'auto')

    def test_cross_model_switch_35_models_under_50ms(self):
        import time
        c = self.controller
        self._close_popup()
        c.store.data['providers'] = [
            {
                'id': f'p-{p}',
                'name': f'Provider {p}',
                'api': 'openai',
                'baseUrl': 'https://api.openai.com/v1',
                'key': '',
                'models': [
                    {'alias': f'gpt-6.3-astra-{p}-{m}', 'upstream': 'gpt-6.3-astra'}
                    for m in range(7)
                ],
            }
            for p in range(5)
        ]
        c.providersChanged.emit()
        first = self.session('bench-a', 'project-alpha', provider='p-0', model='gpt-6.3-astra-0-0', effort='low')
        second = self.session('bench-b', 'project-beta', provider='p-4', model='gpt-6.3-astra-4-6', effort='high')
        c._ensure_project(first.workspace)
        c._ensure_project(second.workspace)
        c.openSession(first.id)
        c.openSession(second.id)
        c.openSession(first.id)
        self.application.processEvents()

        changed = QSignalSpy(c.changed)
        providers_changed = QSignalSpy(c.providersChanged)
        reasoning_det = QSignalSpy(c.reasoningDetectionChanged)
        times_ms = []
        for idx in range(10):
            target = second.id if idx % 2 == 0 else first.id
            t0 = time.perf_counter()
            c.openSession(target)
            self.application.processEvents()
            times_ms.append((time.perf_counter() - t0) * 1000.0)
        self.assertEqual(changed.count(), 0)
        self.assertEqual(providers_changed.count(), 0)
        self.assertEqual(reasoning_det.count(), 10)
        median_ms = sorted(times_ms)[len(times_ms) // 2]
        self.assertLess(median_ms, 50.0, f'35-model cross-model switch median too slow: {times_ms}')

    def test_tool_approval_switch_between_existing_projects_refreshes_global_settings(self):
        c = self.controller
        first = self.session('approval-first', 'project-alpha')
        second = self.session('approval-second', 'project-beta')
        c._ensure_project(first.workspace)
        c._ensure_project(second.workspace)
        c.store.data['sessionMeta'][second.id]['dangerousAllowed'] = True
        c.openSession(first.id)
        changed = QSignalSpy(c.changed)
        c.openSession(second.id)
        self.assertEqual(changed.count(), 1)
        self.assertTrue(c._dangerous_allowed(c._view))

    def test_reopening_removed_project_refreshes_global_settings(self):
        c = self.controller
        first = self.session('open-project', 'project-alpha')
        removed = self.session('removed-project', 'project-beta')
        project = c._ensure_project(removed.workspace)
        c.store.data['projects'].remove(project)
        c.store.data['removedProjects'].append(project['id'])
        c.openSession(first.id)
        changed = QSignalSpy(c.changed)
        c.openSession(removed.id)
        self.assertEqual(changed.count(), 1)
        self.assertNotIn(project['id'], c.store.data['removedProjects'])
        self.assertEqual(c.config['activeProject'], project['id'])

    def test_switch_to_session_without_workspace_refreshes_global_settings_and_mcp_scope(self):
        c = self.controller
        first = self.session('with-workspace', 'project-alpha')
        second = self.session('without-workspace', None)
        c.openSession(first.id)
        installer = self.find('mcpInstaller')
        QMetaObject.invokeMethod(installer, 'open', Qt.DirectConnection)
        scope = self.find('mcpInstallScope')
        scope.setProperty('currentIndex', 1)
        self.find('mcpInstallCommand').setProperty('text', 'pi mcp add fixture -- echo fixture')
        self.application.processEvents()
        self.assertEqual(scope.property('currentIndex'), 1)
        button = self.find('confirmMcpInstallButton')
        self.assertTrue(button.property('enabled'))
        changed = QSignalSpy(c.changed)
        c.openSession(second.id)
        self.application.processEvents()
        self.assertEqual(changed.count(), 1)
        self.assertEqual(c.workspacePath, '')
        # The updated workspace name also rebuilds the picker model.
        scope.setProperty('currentIndex', 1)
        self.assertFalse(button.property('enabled'))

        changed, workspace = QSignalSpy(c.changed), QSignalSpy(c.workspaceChanged)
        c.openSession(first.id)
        self.application.processEvents()
        self.assertEqual(changed.count(), 0)
        self.assertEqual(workspace.count(), 1)
        scope.setProperty('currentIndex', 1)
        self.assertEqual(scope.property('currentIndex'), 1)
        self.assertTrue(button.property('enabled'), 'Project-scope installation must be enabled')
        self.assertTrue(self.find('mcpProjectTab').property('enabled'), 'The MCP project tab must be enabled')
        self.assertIn(Path(first.workspace).name, self.find('promptInput').property('placeholderText'))


def load_tests(loader, tests, pattern):
    if __name__ == '__main__':
        return tests
    class Isolated(unittest.TestCase):
        def runTest(self):
            isolated_test_module(self, Path(__file__))
    return unittest.TestSuite([Isolated()])


if __name__ == '__main__':
    unittest.main(verbosity=2)
