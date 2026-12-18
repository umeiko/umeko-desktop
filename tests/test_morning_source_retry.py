"""Regression tests for a full subscription-source outage and recovery."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

from app import morning
from app import morning_service


class MorningSourceRetryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        manager = self.manager = QObject()
        manager.root = Path(temp.name)
        manager._page = 'umeko-morning'
        manager.pet = SimpleNamespace(config={}, visible=False, morningReady=Mock())
        manager.b = SimpleNamespace(language='en')
        manager.event = Mock(return_value=False)
        service = self.service = morning_service.MorningService(manager)
        service.running = True
        service.cfg = morning.settings(dict(
            automatic=True, time='09:00', todos=False,
            subscriptions=['https://example.org/news', 'https://example.net/news']))
        self.notices = []
        service.ready.connect(self.notices.append)
        self.now = datetime(2026, 12, 17, 9).astimezone()
        self.seconds = 1000.0
        clock = patch.object(morning_service, 'datetime')
        self.addCleanup(clock.stop)
        clock.start().now.side_effect = lambda: self.now
        ticks = patch.object(morning_service, 'monotonic', side_effect=lambda: self.seconds, create=True)
        ticks.start()
        self.addCleanup(ticks.stop)
        self.begin = Mock()
        service.begin = self.begin
        self.addCleanup(service.stop)

    def complete(self, failed_count, *, cached=False):
        day = self.now.date().isoformat()
        issue = dict(date=day, sourceCount=2,
                     failed=self.service.cfg['subscriptions'][:failed_count],
                     news=[{'title': 'Cached'}] if cached else [])
        self.service.complete(self.service.serial, issue, '')
        return day

    def test_outage_keeps_previous_edition_and_recovers_once(self):
        service = self.service
        yesterday = (self.now - timedelta(days=1)).date().isoformat()
        original = {'date': yesterday, 'news': [{'title': 'Prior edition'}]}
        morning.write_json(service.folder / f'{yesterday}.json', original)
        service.dates = [yesterday]
        service.check()
        self.begin.assert_called_once()
        day = self.complete(2)
        self.assertNotIn(day, service.dates)
        self.assertFalse((service.folder / f'{day}.json').exists())
        self.assertEqual(service.reader('read', {})['edition'], original)
        self.assertEqual(self.notices, [])
        self.assertFalse(service.notice_path.exists())
        self.assertIn('Will retry', service.error)
        self.seconds += 119
        service.check()
        self.begin.assert_called_once()
        self.seconds += 1
        service.check()
        self.assertEqual(self.begin.call_count, 2)
        # Sources recovered successfully but genuinely have no new articles.
        self.complete(0)
        self.assertEqual(service.dates, [day, yesterday])
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(service.reader('read', {})['edition']['news'], [])
        service.check()
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.begin.call_count, 2)

    def test_total_failure_keeps_cached_today_and_receipt(self):
        service = self.service
        day = self.complete(0, cached=True)
        path = service.folder / f'{day}.json'
        original = path.read_bytes()
        self.complete(2, cached=True)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(len(self.notices), 1)
        self.seconds += 120
        service.check()
        self.begin.assert_called_once()
        self.complete(1)
        service.check()
        self.assertEqual(len(self.notices), 1)
        self.assertIn(day, service.dates)

    def test_caps_retries_and_starts_fresh_tomorrow(self):
        service = self.service
        service.check()
        self.complete(2)
        for delay in (120, 300, 900):
            self.seconds += delay
            service.check()
            self.complete(2)
        self.assertEqual(self.begin.call_count, 4)
        self.assertEqual(self.notices, [])
        self.assertIsNone(service.feed_retry_at)
        self.assertIn('Try again', service.error)
        self.seconds += 3600
        service.check()
        self.assertEqual(self.begin.call_count, 4)
        self.now += timedelta(days=1)
        service.check()
        self.assertEqual(self.begin.call_count, 5)
        self.complete(2)
        self.assertIn('Will retry', service.error)

    def test_automatic_off_does_not_retry_or_notify(self):
        service = self.service
        service.cfg['automatic'] = False
        self.complete(2)
        self.seconds += 3600
        service.check()
        self.assertIsNone(service.feed_retry_at)
        self.begin.assert_not_called()
        self.assertEqual(self.notices, [])

    def test_successful_empty_and_no_subscriptions_are_not_outages(self):
        service = self.service
        xml = b'<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'
        empty = morning.generate(service.folder, service.cfg, self.now, [], True,
                                 fetch=lambda _: xml)
        self.assertEqual(empty['news'], [])
        self.assertEqual(empty['failed'], [])
        service.complete(0, empty, '')
        self.assertEqual(len(self.notices), 1)
        cfg = {**service.cfg, 'subscriptions': []}
        no_sources = morning.generate(service.folder, cfg, self.now, [], True,
                                      fetch=Mock(side_effect=AssertionError('No fetch expected')))
        self.assertEqual(no_sources['sourceCount'], 0)
        service.complete(0, no_sources, '')
        self.assertEqual(service.error, '')
        self.assertEqual(len(self.notices), 1)


if __name__ == '__main__':
    unittest.main()
