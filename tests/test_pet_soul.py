"""Integration tests for Rust pet-soul overlay, built-in protection, and fallback."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QCoreApplication

from app import pet_soul
from app.desktop_plugins import DesktopPlugins
from app.pi_sessions import SessionState
from tests.test_desktop_plugins import Host


class PetSoulIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        pet_soul.reset_cache()
        self.temp = tempfile.TemporaryDirectory(prefix='umeko_pet_soul_int_')
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(pet_soul.reset_cache)
        self.host = Host(Path(self.temp.name))
        self.host.characterPacks = [{'id': self.host.characterStyle['id'], 'portrait': '', 'replyPortrait': ''}]
        self.host.gateway = SimpleNamespace(models=lambda **_: [{'id': 'fixture-model', 'providerID': 'demo'}])
        self.host._pool.retire = Mock()
        self.host._command_pi = Mock(return_value=True)
        settings = self.host.store.directory / 'desktop-plugins/settings.json'
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({'config': {'desktop-pet': {'visible': True}}}), encoding='utf-8')
        self.manager = DesktopPlugins(self.host)
        self.addCleanup(self.manager.close)
        self.host._desktop_plugins = self.manager
        self.pet = self.manager.pet
        self.bus = self.manager.global_agents
        self.helper = self.pet.assistant

    def bind(self):
        self.pet.configure({'visible': True})
        identifier = self.helper.identifier
        record = SessionState(global_agent=identifier, title='悬浮小助手', model='fixture-model')
        self.bus.records[identifier] = record
        self.host._pool.records[record.key] = record
        return identifier, record

    def test_builtin_pet_assistant_cannot_be_deleted_and_is_marked_builtin(self):
        pet_id, _ = self.bind()
        snap = self.bus.snapshot(selected=pet_id, include_messages=False)
        row = next(a for a in snap['agents'] if a['id'] == pet_id)
        self.assertTrue(row['builtin'])
        self.assertEqual(row['managedBy'], 'desktop-pet')
        with self.assertRaisesRegex(ValueError, '内置角色'):
            self.bus.handle('delete', {'id': pet_id})

    def test_experimental_soul_toggle_overlay_note_and_disgust_lock(self):
        pet_id, record = self.bind()

        self.assertFalse(self.helper.soul_enabled)
        self.assertEqual(self.helper.soul_prompt_for(record), '')
        self.assertNotIn('soul_note', self.bus.automatic_tools(pet_id))

        res = self.pet.soulAction('update', {'enabled': True})
        self.assertTrue(res['ok'])
        self.assertTrue(self.helper.soul_enabled)
        self.assertIn('soul_note', self.bus.automatic_tools(pet_id))

        overlay = self.helper.soul_prompt_for(record)
        self.assertIn('SOUL.md', overlay)
        self.assertIn('soul_note', overlay)
        self.assertNotIn('/100', overlay)

        # Record a disgust note via the Pi tool bridge
        note_res = self.helper.record_soul_note(record, {
            'binding': self.helper.binding,
            'inner_thought': '太令人反感了。',
            'emotion': 'disgust',
            'mood_delta': -20,
            'bond_delta': -10,
            'memory_note': '对方说了很冒犯的话。',
        })
        self.assertTrue(note_res['ok'])
        self.assertTrue(note_res['memoryAdded'])
        mood_after_disgust = note_res['state']['mood']
        bond_after_disgust = note_res['state']['bond']
        self.assertGreaterEqual(note_res['state']['disgust_turns'], 3)

        # Unresolved follow-up plea cannot raise mood or bond
        plea_res = self.helper.record_soul_note(record, {
            'binding': self.helper.binding,
            'inner_thought': '还在防备。',
            'emotion': 'pout',
            'mood_delta': 6,
            'bond_delta': 2,
            'resolved_disgust': False,
        })
        self.assertEqual(plea_res['state']['mood'], mood_after_disgust)
        self.assertEqual(plea_res['state']['bond'], bond_after_disgust)

        # Clearing Pi chat history preserves long-term soul memories
        self.bus.clear_history(pet_id)
        snap = self.pet.soulAction('snapshot', {})['result']
        self.assertGreaterEqual(len(snap['memories']), 1)

    def test_default_persona_is_yanami_and_presets_switch_cleanly(self):
        _, record = self.bind()
        snap = self.pet.soulAction('snapshot', {})['result']
        self.assertEqual(snap['persona'], 'yanami')
        self.assertIn('八奈见杏菜', snap['soul_md'])
        self.assertTrue(any(p['id'] == 'yanami' and p['default'] for p in snap['presets']))

        # Enable soul injection: base prompt stops appending shallow pet.json persona,
        # and overlay uses SOUL.md cleanly without leaking legacy persona blurb.
        self.pet.configure({'soulEnabled': True})
        self.assertNotIn('当前形象的人物设定', self.helper.prompt(record))
        overlay = self.helper.soul_prompt_for(record)
        self.assertIn('八奈见杏菜', overlay)
        self.assertNotIn('当前外观角色补充提示', overlay)

        # Switch preset via configure() -> updates SOUL.md
        self.pet.configure({'soulPersona': 'komari'})
        snap2 = self.pet.soulAction('snapshot', {})['result']
        self.assertEqual(snap2['persona'], 'komari')
        self.assertIn('小鞠知花', snap2['soul_md'])

        # Manual SOUL.md edit automatically switches persona to custom
        res = self.pet.soulAction('update', {'soul_md': '# SOUL.md — 我的原创角色\n说话简短。'})
        self.assertTrue(res['ok'])
        self.assertEqual(res['result']['persona'], 'custom')

        # Full reset restores default yanami (with classmate friend framing, no desk-side wording)
        reset_res = self.pet.soulAction('reset', {'keepSoul': False})
        self.assertTrue(reset_res['ok'])
        self.assertEqual(reset_res['result']['persona'], 'yanami')
        self.assertIn('八奈见杏菜', reset_res['result']['soul_md'])
        self.assertIn('同班的好朋友', reset_res['result']['soul_md'])
        self.assertNotIn('书桌旁边', reset_res['result']['soul_md'])

    def test_builtin_and_custom_time_hooks_and_daily_sleep_settings(self):
        from datetime import datetime

        _, record = self.bind()
        self.pet.configure({'soulEnabled': True, 'soulHooksEnabled': True, 'soulDnd': False})
        snap = self.pet.soulAction('snapshot', {})['result']
        hooks = snap['timeHooks']
        ids = [h['id'] for h in hooks]
        self.assertEqual(ids[:4], ['daily_sleep_consolidation', 'daily_first_greeting', 'lunch_reminder', 'evening_rest_supper'])
        self.assertTrue(hooks[0]['defaultHook'])
        self.assertEqual(hooks[0]['kind'], 'sleep_consolidation')
        self.assertTrue(hooks[0]['enabled'])

        # Before 03:00 -> neither sleep hook nor chat hook due
        self.assertIsNone(self.helper.time_hooks.due_sleep_hook(datetime(2026, 12, 16, 2, 30)))
        self.assertIsNone(self.helper.time_hooks.due_hook(datetime(2026, 12, 16, 5, 30)))
        # After 03:00 -> default sleep hook is due independently of chat hooks
        self.assertEqual(self.helper.time_hooks.due_sleep_hook(datetime(2026, 12, 16, 3, 15))['id'], 'daily_sleep_consolidation')

        # After 06:00 -> daily_first_greeting fires once
        self.host._command_pi.reset_mock()
        self.helper._soul_time_tick(now=datetime(2026, 12, 16, 6, 15))
        self.assertEqual(self.host._command_pi.call_count, 1)
        note1 = self.host._command_pi.call_args.kwargs['notification']
        self.assertEqual(note1['data']['soulTrigger']['kind'], 'time_hook:daily_first_greeting')

        # Second check at 08:00 same day -> does NOT re-trigger
        self.host._command_pi.reset_mock()
        self.helper._soul_time_tick(now=datetime(2026, 12, 16, 8, 0))
        self.assertEqual(self.host._command_pi.call_count, 0)

        # 11:55 -> lunch_reminder fires once
        self.helper._soul_time_tick(now=datetime(2026, 12, 16, 11, 55))
        self.assertEqual(self.host._command_pi.call_count, 1)
        note2 = self.host._command_pi.call_args.kwargs['notification']
        self.assertEqual(note2['data']['soulTrigger']['kind'], 'time_hook:lunch_reminder')

        # 20:30 -> evening_rest_supper fires once
        self.host._command_pi.reset_mock()
        self.helper._soul_time_tick(now=datetime(2026, 12, 16, 20, 30))
        self.assertEqual(self.host._command_pi.call_count, 1)
        note3 = self.host._command_pi.call_args.kwargs['notification']
        self.assertEqual(note3['data']['soulTrigger']['kind'], 'time_hook:evening_rest_supper')

        # Add custom hook, edit it, test-trigger it, then delete it
        add_res = self.pet.soulAction('save_hook', {
            'name': '下午喝水',
            'mode': 'at_time',
            'time': '15:30',
            'prompt': '提醒对方喝杯水歇两分钟。',
            'enabled': True,
        })
        self.assertTrue(add_res['ok'])
        custom = next(h for h in add_res['result']['timeHooks'] if h['name'] == '下午喝水')
        self.assertFalse(custom['builtin'])

        self.host._command_pi.reset_mock()
        test_res = self.pet.soulAction('test_hook', {'id': custom['id']})
        self.assertTrue(test_res['ok'])
        self.assertEqual(self.host._command_pi.call_count, 1)

        # Built-in hook cannot be deleted, custom hook can
        del_builtin = self.pet.soulAction('delete_hook', {'id': 'lunch_reminder'})
        self.assertFalse(del_builtin['ok'])
        del_custom = self.pet.soulAction('delete_hook', {'id': custom['id']})
        self.assertTrue(del_custom['ok'])
        self.assertFalse(any(h['id'] == custom['id'] for h in del_custom['result']['timeHooks']))

        # Daily sleep settings + commit path
        upd = self.pet.soulAction('update', {'sleepEnabled': True, 'sleepTime': '23:45'})
        self.assertTrue(upd['ok'])
        self.assertEqual(upd['result']['sleep']['time'], '23:45')
        self.assertTrue(self.helper.sleep_state.is_due(enabled=True, sleep_time='23:45', now=datetime(2026, 12, 16, 23, 50)))

        # Simulate background completion arriving on main thread
        fake_sleep_json = json.dumps({
            'updated_user_md': '# USER.md\n- 喜欢晚上喝热可可。',
            'new_memories': [{'text': '对方习惯晚上写完代码喝热可可。', 'category': '习惯偏好', 'valid_until': '长期'}],
            'diary_title': '晚风和热可可',
            'diary_body': '今天聊得挺开心，顺手把这点小习惯记下来了。',
            'wake_bubble': '',
        }, ensure_ascii=False)
        self.helper._on_sleep_completed({'ok': True, 'raw': fake_sleep_json})
        after_sleep = self.pet.soulAction('snapshot', {})['result']
        self.assertIn('热可可', after_sleep['user_md'])
        self.assertTrue(any('热可可' in m['text'] for m in after_sleep['memories']))
        self.assertTrue(any(d['title'] == '晚风和热可可' for d in after_sleep['diary']))
        self.assertTrue(after_sleep['sleep']['lastSleepDay'])

    def test_new_user_defaults_soul_enabled_while_existing_and_non_yanami_keep_off(self):
        # 1. Brand-new user profile (no settings.json, no providers/projects, default yanami) -> soulEnabled defaults True & persists
        with tempfile.TemporaryDirectory(prefix='umeko_pet_new_') as td:
            host = Host(Path(td))
            host.characterPacks = [{'id': host.characterStyle['id'], 'portrait': '', 'replyPortrait': ''}]
            host.gateway = SimpleNamespace(models=lambda **_: [{'id': 'fixture-model', 'providerID': 'demo'}])
            mgr = DesktopPlugins(host)
            try:
                self.assertTrue(mgr.pet.config['soulEnabled'])
                self.assertEqual(mgr.pet.config['soulPersona'], 'yanami')
            finally:
                mgr.close()
            # Re-opening after providers are added must still keep soulEnabled True because it persisted
            host.store.data['providers'] = [{'id': 'p1', 'name': 'Kimi'}]
            mgr2 = DesktopPlugins(host)
            try:
                self.assertTrue(mgr2.pet.config['soulEnabled'])
            finally:
                mgr2.close()

        # 2. Existing user upgrading (has providers even without desktop-pet config) -> stays False
        with tempfile.TemporaryDirectory(prefix='umeko_pet_existing_') as td:
            host = Host(Path(td))
            host.store.data['providers'] = [{'id': 'p1', 'name': 'Kimi'}]
            host.characterPacks = [{'id': host.characterStyle['id'], 'portrait': '', 'replyPortrait': ''}]
            host.gateway = SimpleNamespace(models=lambda **_: [{'id': 'fixture-model', 'providerID': 'demo'}])
            mgr = DesktopPlugins(host)
            try:
                self.assertFalse(mgr.pet.config['soulEnabled'])
            finally:
                mgr.close()

        # 3. Non-yanami appearance without explicit soulEnabled -> stays False
        with tempfile.TemporaryDirectory(prefix='umeko_pet_non_yanami_') as td:
            host = Host(Path(td))
            host.characterPacks = [{'id': host.characterStyle['id'], 'portrait': '', 'replyPortrait': ''}]
            host.gateway = SimpleNamespace(models=lambda **_: [{'id': 'fixture-model', 'providerID': 'demo'}])
            cfg = host.store.directory / 'desktop-plugins/settings.json'
            cfg.parent.mkdir(parents=True)
            cfg.write_text(json.dumps({'config': {'desktop-pet': {'appearance': 'komari'}}}), encoding='utf-8')
            mgr = DesktopPlugins(host)
            try:
                self.assertFalse(mgr.pet.config['soulEnabled'])
            finally:
                mgr.close()

    def test_open_persona_manager_signal_and_fallback_safety(self):
        opened = []
        self.pet.personaManagerRequested.connect(lambda: opened.append(True))
        self.pet.handle('openPersonaManager', {})
        self.assertEqual(opened, [True])

        os.environ['UMEKO_DISABLE_PET_SOUL'] = '1'
        try:
            pet_soul.reset_cache()
            with pet_soul.PetSoul(Path(self.temp.name) / 'degraded_soul') as s:
                self.assertTrue(s.degraded)
                self.assertTrue(s.snapshot()['degraded'])
                self.assertFalse(
                    s.on_task_finished(session_id='s', title='t', elapsed_sec=120, status='failed')['triggered']
                )
        finally:
            os.environ.pop('UMEKO_DISABLE_PET_SOUL', None)


if __name__ == '__main__':
    unittest.main()
