"""Offline regression checks for daily editions and the native scheduler."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

from app import morning
from app.morning_service import MorningService


NOW = datetime(2026, 12, 17, 9, tzinfo=timezone.utc)
RSS = b"""<rss><channel>
<item><title>Release</title><description>&lt;b&gt;Ready&lt;/b&gt;</description>
<link>https://example.org/1</link><pubDate>Thu, 17 Dec 2026 08:30:00 GMT</pubDate></item>
<item><title>Old</title><link>https://example.org/2</link><pubDate>Tue, 15 Dec 2026 08:30:00 GMT</pubDate></item>
<item><title>Unsafe</title><link>file:///tmp/test</link><pubDate>Thu, 17 Dec 2026 08:30:00 GMT</pubDate></item>
<item><title>Missing date</title><link>https://example.org/3</link></item>
</channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Update</title><link rel="self" href="/unused"/><link href="/4"/>
<updated>2026-12-17T16:50:00+08:00</updated></entry></feed>"""


class DailyTests(unittest.TestCase):
    def test_editorial_results_have_distinct_local_art(self):
        from app.morning_ritual import LOTS, SIGNLIST, TAROT, face
        art = Path(__file__).resolve().parents[1] / 'umeko-plugins/umeko-morning/qml/result-art'
        cards = [face(kind, i, NOW.date().isoformat(), '')['artKey']
                 for kind, group in (('tarot', TAROT), ('draw', LOTS)) for i in range(len(group))]
        fortune = {face('fortune', True, (NOW + timedelta(days=i)).date().isoformat(), SIGNLIST[0])['artKey']
                   for i in range(180)}
        self.assertEqual(len(fortune), 12)
        self.assertEqual(len(set(cards) | fortune), 19)
        self.assertEqual({p.stem for p in art.glob('*.jpg')}, set(cards) | fortune)
        self.assertEqual(len({p.read_bytes() for p in art.glob('*.jpg')}), 19)

    def test_sources_and_settings(self):
        cfg = morning.settings({'subscriptions': [' test', '', 'test ', 'Umeko']})
        self.assertEqual(cfg['subscriptions'], ['test', 'Umeko'])
        self.assertFalse(cfg['automatic'])
        self.assertIn('q=AI+when', morning.feed_url('AI', True))
        self.assertEqual(morning.feed_url('Umeko', False), morning.PRESETS['Umeko'])
        for invalid in ({'time': '25:00'}, {'subscriptions': ['file:///x']},
                        {'subscriptions': ['https://u:p@example.org/feed']},
                        {'subscriptions': list('abcdefghi')}, {'automatic': 1}):
            with self.assertRaises(ValueError):
                morning.settings(invalid)

    def test_time_and_catch_up(self):
        cfg = morning.settings(dict(automatic=True, weekdays=True))
        self.assertTrue(morning.is_due(cfg, NOW, '2026-12-14'))
        self.assertFalse(morning.is_due(cfg, NOW, '2026-12-17'))
        self.assertFalse(morning.is_due(cfg, NOW.replace(hour=8), ''))
        self.assertFalse(morning.is_due(cfg, NOW + timedelta(days=2), ''))

    def test_filter_untrusted_feed_and_resolve_atom(self):
        rss = morning.parse_feed(RSS, 'https://example.org/rss', NOW)
        self.assertEqual([row['summary'] for row in rss], ['Ready'])
        atom = morning.parse_feed(ATOM, 'https://example.org/atom', NOW)
        self.assertEqual(atom[0]['url'], 'https://example.org/4')
        with self.assertRaises(ValueError):
            morning.parse_feed(b'<!DOCTYPE rss>' + RSS, 'https://example.org', NOW)
        with self.assertRaises(ValueError):
            morning.parse_feed(b' ' * (morning.CAP + 1), 'https://example.org', NOW)

    def test_dedup_fallback_and_round_robin(self):
        rows = [dict(title=str(i), url=f'https://example.org/{i}') for i in range(20)]
        previous = [dict(rows[1], subscription='broken')]
        result, failed = morning.select_news(['good', 'broken'], {'good': rows}, previous, [rows[0]])
        self.assertEqual(failed, ['broken'])
        self.assertEqual(len(result), 12)
        self.assertEqual([r['title'] for r in result], list(map(str, range(1, 13))))
        result, _ = morning.select_news(['a', 'b'], {'a': rows, 'b': rows[10:]}, [], [])
        self.assertEqual([r['title'] for r in result[:3]], ['0', '10', '1'])

    def test_offline_and_partial_failure(self):
        cfg = morning.settings({'subscriptions': ['Umeko', 'https://example.org/feed']})
        def fetch(url):
            if 'github' in url:
                raise TimeoutError()
            return RSS
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            issue = morning.generate(folder, cfg, NOW, [], True, fetch)
            self.assertEqual(issue['failed'], ['Umeko'])
            self.assertEqual(len(issue['news']), 1)
            morning.write_json(folder / '2026-12-17.json', issue)
            retry = morning.generate(folder, cfg, NOW, [], True, lambda _: b'bad')
            self.assertEqual(issue['news'], retry['news'])
            private = Mock()
            item = dict(title='Private', dueAt=None, id='123', notes='not exported')
            result = morning.generate(folder, morning.settings({'subscriptions': []}), NOW, [item], True, private)
            private.assert_not_called()
            self.assertNotIn('notes', result['todos'][0])
            self.assertEqual(result['news'], [])

    def test_local_agenda(self):
        now = datetime.now().astimezone()
        items = [dict(title=str(n), id=str(n), dueAt=(now + timedelta(days=n)).isoformat())
                 for n in [-1, 0, 1]]
        items.append(dict(items[0], completed=True))
        rows = morning.agenda(items, now)
        self.assertEqual([r['overdue'] for r in rows], [True, False])


class ServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.manager = manager = QObject()
        manager.root = Path(temp.name)
        manager._page = 'umeko-morning'
        manager.pet = SimpleNamespace(visible=False, config={}, morningReady=Mock())
        manager.event = Mock(return_value=False)
        manager.b = SimpleNamespace(language='zh')
        manager.reminders = Mock()
        manager.reminders.handle.return_value = {'items': []}
        self.service = MorningService(manager)
        self.addCleanup(self.service.stop)
        self.service.start()

    def finish(self):
        deadline = time.monotonic() + 4
        while self.service.busy and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.01)
        self.assertFalse(self.service.busy)
        self.assertFalse(self.service.error)

    def test_schedule_persists_notifies_once_and_honors_opt_out(self):
        service = self.service
        received = []
        service.ready.connect(received.append)
        service.handle('save', dict(automatic=True, time='00:00', todos=False, subscriptions=[]))
        service.check()
        service.check()
        self.finish()
        self.assertEqual(len(received), 1)
        self.manager.reminders.handle.assert_not_called()
        service.stop()
        service.start()
        service.check()
        self.assertFalse(service.busy)
        service.handle('generate', {})
        self.finish()
        self.assertEqual(len(service.dates), 1)
        self.assertEqual(len(received), 1)
        service.handle('save', dict(automatic=False))
        self.assertFalse(service.timer.isActive())

    def test_pet_and_disable_during_refresh(self):
        service = self.service
        self.manager.pet.visible = True
        self.manager.pet.morningReady.emit.side_effect = lambda _: service.petNoticeAccepted()
        service.handle('save', dict(automatic=True, time='00:00', subscriptions=[]))
        service.check()
        self.finish()
        self.manager.pet.morningReady.emit.assert_called_once()
        with patch('app.morning_service.Thread'):
            service.handle('generate', {})
            serial = service.serial
            service.stop()
            service.complete(serial, {'date': '2025-01-01'}, '')
            self.assertNotIn('2025-01-01', service.dates)

    def test_preexisting_edition_waits_until_0900_and_notice_survives_restart(self):
        service = self.service
        self.assertEqual(service.cfg['time'], '09:00')
        service.cfg = morning.settings(dict(automatic=True))
        morning.write_json(service.config_path, service.cfg)
        service.dates = [NOW.date().isoformat()]
        morning.write_json(service.folder / (service.dates[0] + '.json'), {})
        received = []
        service.ready.connect(received.append)
        self.manager.pet.visible = True
        service.notify_today(NOW - timedelta(minutes=1))
        self.assertFalse(received)
        self.manager.pet.config['soulDnd'] = True
        service.notify_today(NOW)
        self.assertFalse(received)
        self.manager.pet.config['soulDnd'] = False
        service.notify_today(NOW)
        # A busy pet doesn't acknowledge the bubble, so show the system fallback.
        self.manager.pet.morningReady.emit.assert_called_once()
        self.assertEqual(len(received), 1)
        service.stop()
        service.start()
        service.notify_today(NOW + timedelta(hours=1))
        self.assertEqual(len(received), 1)
        self.manager.pet.morningReady.emit.assert_called_once()

    def test_editorial_cards_are_local_stable_and_reset_on_local_day(self):
        service = self.service
        blank = service.reader('read', {})
        self.assertEqual(blank['cards'], {})
        self.assertEqual(len(blank['signs']), 12)
        self.assertTrue(service.reader('reveal', {'kind':'fortune'})['needsSign'])
        self.assertFalse(service.ritual_path.exists())
        for kind in ('tarot', 'draw'):
            first = service.reader('reveal', {'kind':kind})['face']
            self.assertTrue(first['title'])
            self.assertEqual(service.reader('reveal', {'kind':kind})['face'], first)
        service.reader('save', {**service.cfg, 'sign':blank['signs'][1]})
        self.assertTrue(service.reader('reveal', {'kind':'fortune'})['face']['title'])
        service.stop()
        service.start()
        self.assertEqual(set(service.reader('read', {})['cards']), {'tarot','draw','fortune'})
        tomorrow = (datetime.now().astimezone().date() + timedelta(days=1)).isoformat()
        self.assertEqual(service.read_cards(tomorrow), {})
        self.assertEqual(morning.editions(service.folder), [])

    def test_bounded_history_and_date_selection(self):
        service = self.service
        now = datetime.now().astimezone()
        for n in reversed(range(32)):
            day = (now - timedelta(days=n)).date().isoformat()
            service.complete(service.serial, {'date': day}, '')
        self.assertEqual(len(morning.editions(service.folder)), 30)
        day = service.dates[-1]
        self.assertEqual(service.handle('read', {'date': day})['edition']['date'], day)
        self.assertEqual(service.handle('read', {'date': '../preferences'})['edition'], {})
        self.manager._page = 'file-tree'
        with self.assertRaises(ValueError):
            service.handle('read', {})
