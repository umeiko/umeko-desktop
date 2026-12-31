import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QSignalSpy, QTest
from app.desktop_preferences import COMPLETION_SOUND_PRESETS, DEFAULTS, configure_graphics, normalize, startup_settings, validate_patch
from app.storage import Store
from app.controller import Controller

ROOT = Path(__file__).resolve().parents[1]
APP = QCoreApplication.instance() or QCoreApplication([])


class DesktopPreferencesTests(unittest.TestCase):
    def test_completion_sound_settings_and_bundled_audio(self):
        self.assertFalse(normalize({})['taskCompletionSoundEnabled'])
        self.assertEqual(normalize({'taskCompletionSound': []})['taskCompletionSound'], 'beep')
        for preset in COMPLETION_SOUND_PRESETS:
            with self.subTest(preset=preset):
                patch = validate_patch({'taskCompletionSoundEnabled': True, 'taskCompletionSound': preset})
                self.assertEqual(normalize(patch)['taskCompletionSound'], preset)
                with wave.open(str(ROOT / 'app/qml/sounds' / (preset + '.wav')), 'rb') as clip:
                    self.assertGreater(clip.getnframes(), 0)
                    self.assertLessEqual(clip.getnframes() / clip.getframerate(), 10)
        for patch in ({'taskCompletionSoundEnabled': 1}, {'taskCompletionSound': '../test.wav'}):
            with self.assertRaises(ValueError):
                validate_patch(patch)

    def test_computer_control_requires_an_explicit_user_preference(self):
        key = 'computerUseAutoApprove'
        self.assertFalse(normalize({})[key])
        for value in (1, 'true', None):
            self.assertFalse(normalize({key: value})[key])
            with self.assertRaises(ValueError):
                validate_patch({key: value})
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            controller = Controller(ROOT)
            try:
                result = controller._umeko_control.execute({'operation': 'desktop.configure',
                                                            'arguments': {'config': {key: True}}})
                self.assertFalse(result['ok'])
                self.assertFalse(controller.desktopSettings[key])
                self.assertTrue(controller.saveDesktopSettings(json.dumps({key: True})))
                self.assertTrue(Store().data['desktop'][key])
            finally:
                controller.close()

    def test_browser_control_can_only_be_relaxed_by_the_user(self):
        defaults = {'browserUseEnabled': True, 'browserUseReadOnly': False}
        restricted = {'browserUseEnabled': False, 'browserUseReadOnly': True}
        for key, default in defaults.items():
            self.assertIs(normalize({})[key], default)
            for invalid in (1, 'true', None):
                with self.assertRaises(ValueError):
                    validate_patch({key: invalid})
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            controller = Controller(ROOT)
            try:
                def configure(config):
                    return controller._umeko_control.execute({'operation': 'desktop.configure',
                                                              'arguments': {'config': config}})

                self.assertTrue(configure(restricted)['ok'])
                self.assertTrue(controller.saveDesktopSettings('{"computerUseAutoApprove": true}'))
                for key, value in defaults.items():
                    self.assertFalse(configure({key: value})['ok'])
                    self.assertIs(controller.desktopSettings[key], restricted[key])
                    self.assertIs(Store().data['desktop'][key], restricted[key])
                self.assertTrue(controller.saveDesktopSettings(json.dumps(defaults)))
                for key, value in defaults.items():
                    self.assertIs(Store().data['desktop'][key], value)
            finally:
                controller.close()

    def test_custom_completion_sound_persists_a_local_copy(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            profile = Path(temp)
            source = profile / '我自己的提示音.wav'
            with wave.open(str(source), 'wb') as clip:
                clip.setparams((1, 2, 8000, 0, 'NONE', 'not compressed'))
                clip.writeframes(bytes(1600))
            controller = Controller(ROOT)
            try:
                def execute(operation, **arguments):
                    return controller._umeko_control.execute({'operation': operation, 'arguments': arguments})

                self.assertTrue(execute('desktop.configure', config={
                    'taskCompletionSoundEnabled': True, 'taskCompletionSound': 'bell',
                })['ok'])
                pending = execute('desktop.importCompletionSound', path=str(source))
                self.assertEqual(pending['status'], 'accepted', pending)
                self.assertFalse(execute('desktop.importCompletionSound', path=str(source))['ok'])
                for _ in range(500):
                    job = execute('jobs.get', id=pending['jobId'])['jobs'][0]
                    if job['status'] != 'running':
                        break
                    QTest.qWait(10)
                self.assertEqual(job['status'], 'done', job)
                self.assertEqual(job['result']['name'], source.name)
                self.assertEqual(controller.taskCompletionSoundState['name'], source.name)
                settings = execute('settings.get')['config']['desktop']
                self.assertEqual(settings['taskCompletionSound'], 'custom')
                self.assertTrue(settings['taskCompletionSoundEnabled'])
                name = Store(profile).data['desktop']['taskCompletionSoundFile']
                imported = profile / 'task-completion-sound' / name
                self.assertEqual(imported.read_bytes(), source.read_bytes())
                source.unlink()
                self.assertTrue(imported.is_file())
                rejected = execute('desktop.importCompletionSound', path=str(source))
                failed = execute('jobs.get', id=rejected['jobId'])['jobs'][0]
                self.assertEqual(failed['status'], 'failed', failed)
                self.assertTrue(failed['result']['error'])
                self.assertFalse(controller.saveDesktopSettings('{"taskCompletionSoundFile":"evil.wav"}'))
                self.assertEqual(controller.desktopSettings['taskCompletionSoundFile'], name)
            finally:
                controller.close()

    def test_power_shell_remains_enabled_for_existing_profiles(self):
        self.assertTrue(normalize({})['powerShellEnabled'])
        self.assertFalse(normalize(validate_patch({'powerShellEnabled': False}))['powerShellEnabled'])
        with self.assertRaises(ValueError):
            validate_patch({'powerShellEnabled': 'false'})

    def test_cowork_defaults_on_and_preserves_explicit_off(self):
        self.assertTrue(normalize(None)['coworkEnabled'])
        self.assertTrue(normalize({'coworkEnabled': None})['coworkEnabled'])
        self.assertFalse(normalize(validate_patch({'coworkEnabled': False}))['coworkEnabled'])

    def test_auto_collapse_projects_defaults_on_and_only_accepts_booleans(self):
        key = 'autoCollapseProjectSessions'
        self.assertTrue(normalize({})[key])
        self.assertFalse(normalize(validate_patch({key: False}))[key])
        for invalid in (0, 'false', None):
            with self.assertRaises(ValueError):
                validate_patch({key: invalid})

    def test_remote_workspace_defaults_on_and_preserves_explicit_off(self):
        self.assertTrue(normalize(None)['remoteWorkspaceEnabled'])
        self.assertTrue(normalize({'remoteWorkspaceEnabled': None})['remoteWorkspaceEnabled'])
        self.assertFalse(normalize(validate_patch({'remoteWorkspaceEnabled': False}))['remoteWorkspaceEnabled'])

    def test_width_hint_change_notifies_chat_without_refreshing_all_settings_or_pi(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            controller = Controller(ROOT)
            try:
                all_settings = QSignalSpy(controller.changed)
                desktop = QSignalSpy(controller.desktopSettingsChanged)
                with patch.object(controller._pool, 'write') as write, patch.object(controller.documentPreview, 'refreshWebPolicy') as preview:
                    self.assertTrue(controller.saveDesktopSettings('{"chatWidthHints":false}'))
                    self.assertFalse(controller.desktopSettings['chatWidthHints'])
                    self.assertFalse(Store(Path(temp)).data['desktop']['chatWidthHints'])
                    self.assertEqual(all_settings.count(), 0)
                    self.assertEqual(desktop.count(), 1)
                    write.assert_not_called()
                    preview.assert_not_called()
                    self.assertTrue(controller.saveDesktopSettings('{"chatWidthHints":false}'))
                    self.assertEqual(desktop.count(), 1)
            finally:
                controller.close()

    def test_external_desktop_edits_refresh_scoped_bindings(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            controller = Controller(ROOT)
            try:
                desktop = QSignalSpy(controller.desktopSettingsChanged)
                vision = QSignalSpy(controller.auxiliaryVisionSettingsChanged)
                data = json.loads(controller.store.path.read_text())
                data['desktop']['chatWidthHints'] = False
                data['auxiliaryVision'].update(providerId='fixture', model='eyes')
                controller.store.path.write_text(json.dumps(data))
                controller.store.save()
                self.assertFalse(controller.desktopSettings['chatWidthHints'])
                self.assertEqual(controller.auxiliaryVisionSettings['model'], 'eyes')
                self.assertEqual(desktop.count(), 1)
                self.assertEqual(vision.count(), 1)
            finally:
                controller.close()

    def test_qml_config_does_not_copy_internal_session_metadata(self):
        class BackendOnlyHistory(dict):
            def __deepcopy__(self, memo):
                raise AssertionError('Session metadata must stay out of the QML view')
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            controller = Controller(ROOT)
            try:
                original = controller.store.data['sessionMeta']
                controller.store.data['sessionMeta'] = BackendOnlyHistory(original)
                config = controller.config
                self.assertNotIn('sessionMeta', config)
                self.assertEqual(config['desktop'], controller.desktopSettings)
                config['desktop']['chatWidthHints'] = False
                self.assertTrue(controller.store.data['desktop']['chatWidthHints'])
                controller.store.data['sessionMeta'] = original
            finally:
                controller.store.data['sessionMeta'] = original
                controller.close()

    def test_defaults_normalization_and_pre_application_read(self):
        self.assertEqual(normalize(None), DEFAULTS)
        self.assertEqual(normalize({'autoOpenSubmissions':1,'webDisplay':[],'chatWidthHints':0,
                                    'disableDxgiVblankThread':'true','showVoiceInputButton':0}), DEFAULTS)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            self.assertEqual(startup_settings(), DEFAULTS)
            store = Store(Path(temp))
            self.assertEqual(store.data['desktop'], DEFAULTS)
            store.data['desktop'] = {'autoOpenSubmissions':False,'webDisplay':'external'}; store.save()
            expected = {**DEFAULTS, **store.data['desktop']}
            self.assertEqual(startup_settings(), expected)
            self.assertEqual(Store(Path(temp)).data['desktop'], expected)
            store.data['desktop']['composerSuggestions'] = False
            store.data['desktop']['showVoiceInputButton'] = False
            store.save()
            self.assertFalse(Store(Path(temp)).data['desktop']['composerSuggestions'])
            self.assertFalse(startup_settings()['showVoiceInputButton'])
        for value in ([], {'unknown':True}, {'autoOpenSubmissions':'false'}, {'webDisplay':'unsafe'},
                      {'chatWidthHints':'false'}, {'chatWidthHints':0}, {'disableDxgiVblankThread':1},
                      {'composerSuggestions': 'false'}, {'showVoiceInputButton': 'false'}):
            with self.subTest(value=value), self.assertRaises(ValueError): validate_patch(value)

    def test_windows_renders_qt_quick_on_the_gui_thread_unless_the_environment_chooses(self):
        cases = [('win32', None, 'basic'), ('win32', '', 'basic'), ('win32', 'threaded', 'threaded'),
                 ('win32', 'basic', 'basic'), ('linux', None, None), ('darwin', None, None), ('linux', '', '')]
        for platform, initial, expected in cases:
            with self.subTest(platform=platform, initial=initial), patch.dict(os.environ, {}),                     patch('app.desktop_preferences.sys.platform', platform):
                os.environ.pop('QSG_RENDER_LOOP', None)
                os.environ.pop('QT_D3D_NO_VBLANK_THREAD', None)
                if initial is not None:
                    os.environ['QSG_RENDER_LOOP'] = initial
                self.assertEqual(configure_graphics(dict(DEFAULTS)), expected or '')
                self.assertEqual(os.environ.get('QSG_RENDER_LOOP'), expected)
                self.assertNotIn('QT_D3D_NO_VBLANK_THREAD', os.environ)

    def test_saved_graphics_compatibility_key_from_older_versions_loads_and_is_dropped(self):
        for saved in (True, False):
            with self.subTest(saved=saved), tempfile.TemporaryDirectory() as temp,                     patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
                path = Path(temp) / 'settings.json'
                path.write_text(json.dumps({'desktop': {'disableDxgiVblankThread': saved, 'chatWidthHints': False}}))
                self.assertEqual(startup_settings(), {**DEFAULTS, 'chatWidthHints': False})
                controller = Controller(ROOT)
                try:
                    toasts = QSignalSpy(controller.toast)
                    self.assertEqual(controller.desktopSettings, {**DEFAULTS, 'chatWidthHints': False})
                    self.assertTrue(controller.saveDesktopSettings('{"composerSuggestions":false}'))
                    self.assertNotIn('disableDxgiVblankThread', json.loads(path.read_text())['desktop'])
                    result = controller._umeko_control.execute(
                        {'operation': 'desktop.configure', 'arguments': {'config': {'disableDxgiVblankThread': saved}}})
                    self.assertFalse(result['ok'])
                    self.assertEqual(toasts.count(), 0)
                finally:
                    controller.close()

    def test_settings_page_has_no_graphics_compatibility_toggle(self):
        qml = (ROOT / 'app/qml/DesktopSettings.qml').read_text(encoding='utf-8')
        self.assertNotIn('desktopGraphicsCompatibility', qml)
        self.assertNotIn('disableDxgiVblankThread', qml)

    def test_partial_settings_hot_update_without_retiring_running_session(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            controller = Controller(ROOT); record = controller._view
            try:
                record.process = Mock(); record.phase = 'running'
                with patch.object(controller._pool,'write') as write, patch.object(controller._pool,'retire') as retire:
                    self.assertTrue(controller.saveDesktopSettings(json.dumps({'webDisplay':'external'})))
                    self.assertTrue(record.busy)
                    self.assertFalse(controller.webviewAvailable)
                    self.assertEqual(write.call_args.args[1]['type'],'desktop_settings')
                    self.assertEqual(write.call_args.args[1]['webview']['display'],'external')
                    retire.assert_not_called()
                    self.assertTrue(controller.saveDesktopSettings(json.dumps({'autoOpenSubmissions':False})))
                    self.assertTrue(controller.saveDesktopSettings(json.dumps({'chatWidthHints':False})))
                    self.assertEqual(controller.config['desktop'], {**DEFAULTS, 'autoOpenSubmissions':False,
                                                                   'webDisplay':'external', 'chatWidthHints':False})
                    self.assertEqual(Store(Path(temp)).data['desktop'], controller.config['desktop'])
                    self.assertEqual(startup_settings(), controller.config['desktop'])
                    self.assertTrue(record.busy)
                    retire.assert_not_called()
                record.process = None
                result = controller._umeko_control.execute({'operation':'desktop.configure','arguments':{'config':{'webDisplay':'embedded','chatWidthHints':True}}})
                self.assertTrue(result['ok'], result)
                self.assertFalse(controller.config['desktop']['autoOpenSubmissions'])
                self.assertTrue(controller.config['desktop']['chatWidthHints'])
                bad = controller._umeko_control.execute({'operation':'desktop.configure','arguments':{'config':{'webDisplay':'unknown'}}})
                self.assertFalse(bad['ok'])
            finally:
                record.process = None; record.phase = 'idle'; controller.close()

    def test_upgrade_ignores_retired_team_preferences(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR': temp}):
            path = Path(temp) / 'settings.json'
            path.write_text(json.dumps({'desktop': {'teamCollaborationEnabled': True, 'chatWidthHints': False}}))
            controller = Controller(ROOT)
            try:
                record = controller._view
                record.id = 'legacy-team-session'
                controller.store.data['sessionMeta'][record.id] = {'modelRoles': {'planningModel': 'planner'}}
                self.assertNotIn('teamCollaborationEnabled', controller.desktopSettings)
                self.assertFalse(controller.desktopSettings['chatWidthHints'])
                self.assertNotIn('modelRoles', controller._pi_command_payload(record, 'prompt'))
                self.assertNotIn('models.roles.set', controller._umeko_control.operations)
                self.assertNotIn('agent_bus.team_create', controller._umeko_control.operations)
            finally:
                controller.close()

    def test_auto_delivery_policy_does_not_remove_cards_or_affect_manual_actions(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            controller = Controller(ROOT)
            note = Path(temp)/'note.md'; note.write_text('# Notes')
            html = Path(temp)/'page.html'; html.write_text('<h1>Local page</h1>')
            documents=[]; webs=[]
            controller.documentRequested.connect(lambda *args:documents.append(args))
            controller.webRequested.connect(lambda *args:webs.append(args))
            media=[{'kind':'web','path':'http://127.0.0.1:8000/preview','url':'http://127.0.0.1:8000/preview','presentation':'webview'},
                   {'kind':'markdown','path':str(note)}, {'kind':'code','path':str(html)}]
            def submit(record):
                controller._handle_pi_event(record,{'type':'tool','id':'delivery','name':'submit_to_chatbox','state':'done','media':media})
            try:
                controller.saveDesktopSettings(json.dumps({'autoOpenSubmissions':False,'webDisplay':'external'}))
                with patch('app.preferences.QDesktopServices.openUrl',return_value=True) as browser:
                    submit(controller._view)
                    self.assertFalse(documents); self.assertFalse(webs); browser.assert_not_called()
                    self.assertEqual(controller._view.messages[-1]['tools'][-1]['media'],media)
                    self.assertTrue(controller.openWebPreview(media[0]['url'],'Preview'))
                    self.assertEqual(browser.call_count,1)
                    self.assertTrue(controller.openExternalHtml(str(html)))
                    self.assertEqual(Path(browser.call_args.args[0].toLocalFile()), html)
                    self.assertFalse(controller.openWebPreview('file:///tmp/unsafe',''))
                    self.assertFalse(controller.openWebPreview('https://user:secret@example.invalid/',''))
                    controller.saveDesktopSettings(json.dumps({'autoOpenSubmissions':True}))
                    submit(controller._view)
                    self.assertEqual(browser.call_count,4)
                    self.assertEqual(len(documents),1); self.assertEqual(documents[0][0],str(note))
                    self.assertFalse(webs)
                    background = controller._new_view('')
                    submit(background)
                    self.assertEqual(browser.call_count,4)
            finally: controller.close()

    def test_embedded_delivery_keeps_legacy_routing_and_save_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'UMEKO_DATA_DIR':temp}):
            controller = Controller(ROOT)
            try:
                events=[];controller.webRequested.connect(lambda *args:events.append(args))
                with patch('app.webview._configuration',{'available':True}), patch('app.preferences.QDesktopServices.openUrl') as browser:
                    self.assertTrue(controller.openWebPreview('http://127.0.0.1:8000/preview','Preview'))
                    self.assertEqual(events,[('http://127.0.0.1:8000/preview','Preview')]);browser.assert_not_called()
                with patch.object(controller.store,'save',side_effect=OSError('fixture write failure')):
                    self.assertFalse(controller.saveDesktopSettings(json.dumps({'webDisplay':'external'})))
                self.assertEqual(controller.config['desktop'],DEFAULTS)
            finally:controller.close()
