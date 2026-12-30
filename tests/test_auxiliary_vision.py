import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtCore import QCoreApplication
from PySide6.QtTest import QSignalSpy
from app.controller import Controller
from app.auxiliary_vision import normalize

ROOT=Path(__file__).resolve().parents[1]

class AuxiliaryVisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QCoreApplication.instance() or QCoreApplication([])
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.env=patch.dict(os.environ,UMEKO_DATA_DIR=str(Path(self.temp.name)/'profile'));self.env.start();self.addCleanup(self.env.stop)
        self.b=Controller(ROOT);self.addCleanup(self.b.close)
        self.b.store.data['providers']=[{'id':'p','name':'Fixture','api':'internal','models':[
            {'alias':'text','upstream':'text','vision':False,'visionAuto':False},
            {'alias':'eyes','upstream':'vision-upstream-model','vision':True,'visionAuto':False}]}]
    def test_deferred_vision_notice(self):
        messages = []
        self.b.toast.connect(messages.append)
        self.assertTrue(self.b.saveAuxiliaryVision(json.dumps({'providerId':'p','model':'eyes'})))
        self.assertEqual(messages, [])
        self.b._view.phase = 'running'
        try:
            self.assertTrue(self.b.saveAuxiliaryVision('{"providerId":"","model":""}'))
            self.assertEqual(messages, ['配置已保存，运行中的任务结束后将使用新设置。'])
        finally:
            self.b._view.phase = 'idle'

    def test_selection_persists_and_legacy_auto_analyze_is_discarded(self):
        self.assertEqual([row['model'] for row in self.b.auxiliaryVisionModels],['eyes'])
        self.assertTrue(self.b.saveAuxiliaryVision(json.dumps({'providerId':'p','model':'eyes'})))
        self.assertEqual(self.b._auxiliary_vision()['modelName'],'vision-upstream-model')
        self.assertEqual(self.b._auxiliary_vision()['providerName'],'Fixture')
        for legacy in (True, False):
            config = self.b.store.data['auxiliaryVision']
            self.assertEqual(normalize({**config, 'autoAnalyze': legacy}), config)
            self.assertNotIn('autoAnalyze', config)
        self.assertNotIn('toolEnabled', self.b.store.data['auxiliaryVision'])
        self.assertNotIn('videoToolEnabled', self.b.store.data['auxiliaryVision'])
        from app.storage import Store
        self.assertEqual(Store().data['auxiliaryVision'],self.b.store.data['auxiliaryVision'])
    def test_migrate_disabled_selections_without_sending_media(self):
        pair = {'providerId':'p', 'model':'eyes', 'videoProviderId':'v', 'videoModel':'clips'}
        self.assertEqual(normalize({**pair, 'toolEnabled':True, 'videoToolEnabled':True}),pair)
        self.assertEqual(normalize({**pair, 'toolEnabled':False}),{**pair,'providerId':'','model':''})
        self.assertEqual(normalize({**pair, 'videoToolEnabled':False}),{**pair,'videoProviderId':'','videoModel':''})
        self.assertEqual(normalize({**pair,'toolEnabled':False,'videoToolEnabled':False}),normalize({}))

    def request_setup(self, request_id='setup', *, record=None, side=''):
        request = dict(type='ui_request', method='confirm', id=request_id, desktopOnly=True, visionSetup=True)
        event = dict(type='side_approval', id=side, approval=request) if side else request
        self.b._handle_pi_event(record or self.b._view, event)

    def test_setup_decline_survives_restart_and_only_user_can_reset_it(self):
        from app.storage import Store
        b = self.b
        with patch.object(b, '_write_pi') as send:
            self.request_setup()
            self.assertEqual(b.pendingApproval['id'], 'setup')
            b.respondApproval(False)
            self.assertIs(send.call_args.args[0]['value'], False)
            self.assertTrue(Store().data['ui']['visionSetupDeclined'])
            self.request_setup('again')
            self.assertFalse(b.pendingApproval)
            self.assertEqual(send.call_args.args[0], {'type':'ui_response', 'id':'again', 'value':False})
            model = {'providerId':'p', 'model':'eyes'}
            change = {'operation':'vision.configure','arguments':{'config':model}}
            for request in (change, {'operation':'batch','arguments':{'operations':[change]}}):
                self.assertFalse(b._umeko_control.execute(request, b._view)['ok'])
            self.assertTrue(b.saveAuxiliaryVision('{"videoToolEnabled":false}'))
            self.assertTrue(b.store.data['ui']['visionSetupDeclined'])
            self.assertTrue(b.saveAuxiliaryVision(json.dumps(model)))
            self.assertNotIn('visionSetupDeclined', Store().data['ui'])
            self.request_setup('stale')
            self.assertFalse(b.pendingApproval)
            self.assertEqual(send.call_args.args[0]['value']['model'], 'eyes')

    def test_setup_waits_for_valid_save_and_routes_concurrent_calls(self):
        b = self.b
        opened = QSignalSpy(b.openVisionSettingsRequested)
        with patch.object(b, '_write_pi') as send:
            self.request_setup()
            self.request_setup('other', side='side-turn')
            b.respondApproval(True)
            self.assertFalse(b.pendingApproval)
            self.assertEqual(opened.count(), 1)
            self.assertFalse(b.saveAuxiliaryVision('{"providerId":"p","model":"text"}'))
            self.assertTrue(b.saveAuxiliaryVision('{"providerId":"p","model":"eyes","toolEnabled":false}'))
            with patch.object(b.store, 'save', side_effect=OSError('test')):
                self.assertFalse(b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            send.assert_not_called()
            self.assertTrue(b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            self.assertEqual(send.call_count, 2)
            main, side = [call.args[0] for call in send.call_args_list]
            self.assertEqual((main['id'], main['value']['model']), ('setup', 'eyes'))
            self.assertEqual((side['id'], side['response']['id']), ('side-turn', 'other'))
            self.assertEqual(side['response']['value'], main['value'])
            self.assertNotIn('key', main['value'])

    def test_expiry_in_settings_keeps_a_notification_for_the_original_session(self):
        b = self.b
        owner = b._view
        self.request_setup()
        request = b.pendingApproval
        b.respondApproval(True)
        b._handle_pi_event(owner, dict(type='ui_request_cleared', id='setup', expired=request))
        self.assertFalse(b.pendingApproval or b._vision_setup.configuring or b._vision_setup.waiting)
        self.assertNotIn('visionSetupDeclined', b.store.data['ui'])
        self.assertTrue(b.deferredApproval['visionSetup'])
        b.reviewDeferredApproval('setup', False)
        self.assertFalse(b.deferredApproval)
        with patch.object(b, '_write_pi') as send:
            self.assertFalse(b.saveAuxiliaryVision('{"providerId":"p","model":"text"}'))
            self.assertFalse(owner.approval_notices)
            self.assertTrue(b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            self.assertTrue(b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            send.assert_not_called()
        self.assertFalse(owner.deferred_approvals)
        self.assertEqual(owner.approval_notices, [{'vision':True}])
        self.assertNotIn('restoredApprovals', b._pi_command_payload(owner, 'inspect'))
        notices = b._pi_command_payload(owner, 'prompt')['restoredApprovals']
        self.assertEqual(notices[0]['vision']['model'], 'eyes')
        self.assertNotIn('key', notices[0]['vision'])
        self.assertTrue(b.saveAuxiliaryVision('{"providerId":"","model":""}'))
        self.assertFalse(b._pi_command_payload(owner, 'prompt')['restoredApprovals'][0]['vision']['model'])

    def test_late_approval_is_reviewed_explicitly_and_never_remembers_a_prefix(self):
        b = self.b
        owner = b._view
        request = dict(type='ui_request', method='confirm', id='a', approvalKey='hash',
                       approvalTool='bash', rememberPrefix='git push', dangerCategory=1)
        with patch.object(b, '_write_pi') as send:
            b._handle_pi_event(owner, request)
            b._handle_pi_event(owner, dict(type='ui_request_cleared', id='a', expired=request))
            self.assertFalse(b.pendingApproval)
            b.reviewDeferredApproval('wrong', True)
            self.assertFalse(b.pendingApproval)
            b.reviewDeferredApproval('a', True)
            self.assertTrue(b.pendingApproval['deferred'])
            self.assertFalse(b.canGrantDangerousApproval)
            self.assertNotIn('rememberPrefix', b.pendingApproval)
            b.respondApproval(True)
            self.assertFalse(b.pendingApproval or b.deferredApproval)
            self.assertEqual(owner.approval_notices, [{'approvalKey':'hash','approvalTool':'bash'}])
            send.assert_not_called()

    def test_replaced_approval_does_not_keep_a_stale_retry_after_denial(self):
        b = self.b
        request = dict(type='ui_request', method='confirm', id='old', approvalKey='same', approvalTool='write')
        b._handle_pi_event(b._view, dict(type='ui_request_cleared', id='old', expired=request))
        self.assertTrue(b.deferredApproval)
        b._handle_pi_event(b._view, {**request, 'id':'new'})
        with patch.object(b, '_write_pi') as send:
            b.respondApproval(False)
            self.assertEqual(send.call_args.args[0], {'type':'ui_response', 'id':'new', 'value':False})
        self.assertFalse(b.deferredApproval or b._view.approval_notices)

    def test_setup_cancel_and_abort_do_not_remember_a_refusal(self):
        b = self.b
        with patch.object(b, '_write_pi') as send:
            self.request_setup()
            b.respondApproval(True)
            b.cancelVisionSetup()
            self.assertIsNone(send.call_args.args[0]['value'])
            self.assertFalse(b._vision_setup.waiting)
            self.request_setup('next')
            self.assertEqual(b.pendingApproval['id'], 'next')
            b._handle_pi_event(b._view, {'type':'ui_request_cleared', 'id':'next'})
            self.assertFalse(b.pendingApproval)
            self.assertTrue(b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            send.assert_called_once()

    def test_quick_ocr_cannot_write_global_vision_settings(self):
        record = self.b._view
        before = dict(self.b.store.data['auxiliaryVision'])
        change = {'operation':'vision.configure','arguments':{'config':{'providerId':'p','model':'eyes','toolEnabled':True}}}
        with patch.object(record, 'cowork', 'ocr'), patch.object(self.b.cowork, 'image_paths_only', return_value=True), \
                patch.object(self.b, '_restart_pi') as restart, patch.object(self.b.store, 'save') as save:
            for request in (change, {'operation':'batch','arguments':{'operations':[change]}}):
                result = self.b._umeko_control.execute(request, record)
                self.assertFalse(result['ok'])
                self.assertIn('global vision settings', str(result))
            self.assertEqual(before, self.b.store.data['auxiliaryVision'])
            save.assert_not_called()
            restart.assert_not_called()

    def test_invalid_target_and_types_leave_configuration_intact(self):
        before=dict(self.b.store.data['auxiliaryVision'])
        self.assertFalse(self.b.saveAuxiliaryVision('{"providerId":"p","model":"text"}'))
        self.assertFalse(self.b.saveAuxiliaryVision('{"autoAnalyze":1}'))
        self.assertEqual(self.b.store.data['auxiliaryVision'],before)
        with self.assertRaises(ValueError):normalize({'unrecognized':True})
    def test_missing_configuration_follows_original_path(self):
        self.assertFalse(self.b._auxiliary_vision()['model'])

    def test_model_save_is_scoped_and_noop_does_not_invalidate_pi(self):
        changed = QSignalSpy(self.b.changed)
        vision = QSignalSpy(self.b.auxiliaryVisionSettingsChanged)
        with patch.object(self.b, '_restart_pi') as restart:
            self.assertTrue(self.b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            self.assertEqual(self.b.auxiliaryVisionSettings['model'], 'eyes')
            self.assertEqual(changed.count(), 0)
            self.assertEqual(vision.count(), 1)
            restart.assert_called_once()
            self.assertTrue(self.b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            self.assertEqual(vision.count(), 1)
            restart.assert_called_once()

    def test_failed_save_preserves_selection_and_running_kernel(self):
        before = self.b.auxiliaryVisionSettings
        vision = QSignalSpy(self.b.auxiliaryVisionSettingsChanged)
        with patch.object(self.b.store, 'save', side_effect=OSError('fixture write failure')), patch.object(self.b, '_restart_pi') as restart:
            self.assertFalse(self.b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}'))
            self.assertEqual(self.b.auxiliaryVisionSettings, before)
            self.assertEqual(vision.count(), 0)
            restart.assert_not_called()
