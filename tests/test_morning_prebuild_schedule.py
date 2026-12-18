"""Deterministic acceptance for prefetch, refresh, and network-free notification."""
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

from app import morning, morning_service


class PrebuildScheduleTest(unittest.TestCase):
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
        manager.reminders = Mock()
        manager.reminders.handle.return_value = {'items': []}
        manager.event = Mock(return_value=False)
        self.service = morning_service.MorningService(manager)
        self.service.running = True
        self.cfg = self.service.cfg = morning.settings(dict(
            automatic=True, time='09:00', subscriptions=['https://example.test/feed'], todos=True,
        ))
        self.addCleanup(self.service.stop)
        self.notices = []
        self.service.ready.connect(self.notices.append)
        self.jobs = {}
        self.prepare_results = []
        clock = patch.object(morning_service, 'datetime')
        self.addCleanup(clock.stop)
        clock.start().now.side_effect = lambda: self.now
        threads = patch.object(morning_service, 'Thread', side_effect=self.thread)
        threads.start()
        self.addCleanup(threads.stop)
        fetch = patch.object(morning, 'prepare_news', side_effect=self.prepare_news)
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)
        self.begin = Mock()
        self.service.begin = self.begin
        self.at(17, 15, 59)

    def thread(self, *, target, name, daemon):
        return SimpleNamespace(start=lambda: self.jobs.setdefault(name, []).append(target))

    def at(self, day, hour, minute):
        self.now = datetime(2026, 12, day, hour, minute).astimezone()

    def prepare_news(self, folder, cfg, now, issue_day, english, *, context):
        value = self.prepare_results.pop(0)
        if isinstance(value, Exception):
            raise value
        return dict(date=issue_day.isoformat(), time=now.strftime('%H:%M'),
                    newsAsOf=now.isoformat(), sourceCount=1, failed=[],
                    news=[{'title': value}], selection='local')

    def run_job(self, name):
        target = self.jobs[name].pop(0)
        target()
        self.app.processEvents()

    def prebuild_at_four(self):
        self.at(17, 16, 0)
        self.prepare_results.append('prior afternoon news')
        self.service.check()
        self.run_job('morning-prebuild')
        self.begin.reset_mock()  # Catch-up for yesterday's missing issue isn't part of the test.

    def test_afternoon_has_no_local_sections_or_push(self):
        self.service.check()
        self.assertFalse(self.jobs)
        self.prebuild_at_four()
        self.assertEqual(self.fetch.call_args.args[3].isoformat(), '2026-12-18')
        self.assertEqual(self.service.dates, [])
        self.assertEqual(self.notices, [])
        self.manager.reminders.handle.assert_not_called()
        row = morning.read_json(self.service.drafts / '2026-12-18.json', {})
        self.assertEqual(row['selectedPhase'], 'prebuild')
        self.assertNotIn('todos', row['edition'])
        self.assertNotIn('recap', row['edition'])

    def test_seven_am_refresh_and_nine_am_publish_no_fetch(self):
        self.prebuild_at_four()
        self.at(18, 6, 59)
        self.service.check()
        self.assertEqual(self.jobs['morning-prebuild'], [])
        self.at(18, 7, 0)
        self.service.check()
        self.prepare_results.append('fresh news')
        self.run_job('morning-prebuild')
        self.assertFalse(self.notices)
        self.at(18, 9, 0)
        self.service.check()
        self.run_job('morning-publish-local')
        self.service.check()
        issue = self.service.reader('read', {})['edition']
        self.assertEqual(issue['news'][0]['title'], 'fresh news')
        self.assertIn('T07:00:', issue['newsAsOf'])
        self.assertFalse(issue['newsFromCache'])
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.fetch.call_count, 2)
        self.begin.assert_not_called()

    def test_publish_old_draft_while_refresh_and_manual_worker_still_in_flight(self):
        self.prebuild_at_four()
        self.at(18, 7, 0)
        self.service.check()
        self.assertEqual(len(self.jobs['morning-prebuild']), 1)
        self.at(18, 9, 0)
        self.service.busy = True  # An explicit end-user refresh cannot block due delivery.
        self.service.check()
        self.run_job('morning-publish-local')
        self.assertEqual(len(self.notices), 1)
        self.assertIn('12-17 16:00', self.notices[0])
        self.assertEqual(self.fetch.call_count, 1)
        issue = self.service.reader('read', {})['edition']
        self.assertEqual(issue['date'], '2026-12-18')
        self.assertEqual(issue['news'][0]['title'], 'prior afternoon news')
        self.assertTrue(issue['newsFromCache'])
        self.assertIn('2026-12-17T16:00:', issue['newsAsOf'])
        self.assertEqual(self.manager.reminders.handle.call_count, 1)
        self.prepare_results.append('late refresh')
        self.run_job('morning-prebuild')
        self.service.busy = False
        self.service.check()
        self.assertEqual(len(self.notices), 1)
        self.assertEqual(self.service.reader('read', {})['edition'], issue)

    def test_failed_refresh_keeps_cache_and_restores_from_disk_on_restart(self):
        self.prebuild_at_four()
        self.at(18, 7, 0)
        self.service.check()
        self.prepare_results.append(TimeoutError())
        self.run_job('morning-prebuild')
        self.service.stop()
        morning.write_json(self.service.config_path, self.cfg)
        self.service.start()
        self.at(18, 9, 0)
        self.service.check()
        self.run_job('morning-publish-local')
        self.assertEqual(len(self.notices), 1)
        issue = self.service.reader('read', {})['edition']
        self.assertTrue(issue['newsFromCache'])
        self.assertIn('2026-12-17T16:00:', issue['newsAsOf'])
        self.service.stop()
        self.service.start()
        self.service.check()
        self.assertEqual(len(self.notices), 1)

    def test_transient_outage_retries_before_morning(self):
        self.at(17, 16, 0)
        self.service.check()
        self.prepare_results.append(TimeoutError())
        self.run_job('morning-prebuild')
        self.at(17, 16, 1)
        self.service.check()
        self.assertFalse(self.jobs['morning-prebuild'])
        self.at(17, 16, 2)
        self.service.check()
        self.prepare_results.append('recovered before morning')
        self.run_job('morning-prebuild')
        row = morning.read_json(self.service.drafts / '2026-12-18.json', {})
        self.assertEqual(row['edition']['news'][0]['title'], 'recovered before morning')
        self.assertFalse(self.notices)

    def test_stuck_refresh_cannot_block_no_cache_recovery_after_wake(self):
        self.at(18, 7, 0)
        self.service.check()
        old_job = self.service.prep_job
        self.at(18, 9, 5)
        self.service.check()
        self.service.check()
        self.begin.assert_called_once()
        self.assertTrue(old_job['cancel'].is_set())
        self.prepare_results.append('discard stale callback')
        self.run_job('morning-prebuild')
        self.assertFalse(self.service.drafts.exists())
        self.assertFalse(self.notices)

    def test_recent_refresh_cannot_delay_deadline_without_cache(self):
        self.at(18, 8, 59)
        self.service.check()
        old_job = self.service.prep_job
        self.at(18, 9, 0)
        self.service.check()
        self.begin.assert_called_once()
        self.assertTrue(old_job['cancel'].is_set())
        self.prepare_results.append('late refresh must not update the draft')
        self.run_job('morning-prebuild')
        self.assertFalse(self.service.drafts.exists())

    def test_restart_does_not_treat_mislabeled_issue_as_published(self):
        self.at(18, 9, 0)
        morning.write_json(self.service.config_path, self.cfg)
        morning.write_json(self.service.folder / '2026-12-18.json',
                           dict(date='2026-12-17', news=[]))
        self.service.stop()
        self.service.start()
        self.service.check()
        self.assertNotIn('2026-12-18', self.service.dates)
        self.begin.assert_called_once()
        self.assertFalse(self.notices)

    def test_timed_out_prepare_workers_stay_in_budget_until_callback(self):
        for hour, minute in ((16, 0), (16, 2), (16, 4), (16, 6), (16, 11)):
            self.at(17, hour, minute)
            self.service.check()
        self.assertEqual(len(self.jobs['morning-prebuild']), 2)
        self.assertEqual(len(self.service.prepare_workers), 2)
        self.service.reset_plan()
        self.service.check()
        self.assertEqual(len(self.jobs['morning-prebuild']), 2)
        self.prepare_results.append('discard stale draft')
        self.run_job('morning-prebuild')
        self.assertEqual(len(self.service.prepare_workers), 1)
        self.service.check()
        self.assertEqual(len(self.jobs['morning-prebuild']), 2)
        self.assertEqual(len(self.service.prepare_workers), 2)

    def test_feed_tasks_hold_budget_after_collection_deadline(self):
        jobs = []
        def thread(*, target, args, **_):
            return SimpleNamespace(start=lambda: jobs.append((target, args)))
        with patch.object(morning, '_FEED_WORKERS', BoundedSemaphore(2)), patch.object(morning, 'Thread', thread):
            lines = ['https://example.test/feed']
            fetch = Mock(side_effect=TimeoutError())
            for _ in range(3):
                result = morning.collect(lines, self.now, True, fetch=fetch, timeout=0)
                self.assertIsNone(result.get(lines[0]))
            self.assertEqual(len(jobs), 2)
            target, args = jobs.pop(0)
            target(*args)
            morning.collect(lines, self.now, True, fetch=fetch, timeout=0)
            self.assertEqual(len(jobs), 2)

    def test_retry_limit_is_not_reset_by_polling(self):
        for hour, minute in ((16, 0), (16, 2), (16, 7), (16, 22)):
            self.at(17, hour, minute)
            self.prepare_results.append(TimeoutError())
            self.service.check()
            self.run_job('morning-prebuild')
        self.at(17, 17, 0)
        self.service.check()
        self.service.check()
        self.assertFalse(self.jobs['morning-prebuild'])
        self.assertEqual(self.fetch.call_count, 4)

    def test_restart_does_not_notify_for_corrupt_current_edition(self):
        self.at(18, 9, 0)
        history = dict(date='2026-12-17', news=[])
        morning.write_json(self.service.config_path, self.cfg)
        morning.write_json(self.service.folder / '2026-12-17.json', history)
        (self.service.folder / '2026-12-18.json').write_text('{', encoding='utf-8')
        self.service.stop()
        self.service.start()
        self.service.check()
        self.assertEqual(self.service.reader('read', {})['edition'], history)
        self.assertEqual(self.service.reader('read', {})['pendingDate'], '2026-12-18')
        self.begin.assert_called_once()
        self.assertFalse(self.notices)

    def test_partial_empty_refresh_preserves_nonempty_draft(self):
        self.cfg = self.service.cfg = morning.settings(dict(
            automatic=True, subscriptions=['https://example.test/feed', 'https://other.test/feed'],
        ))
        self.prebuild_at_four()
        self.at(18, 7, 0)
        self.service.check()
        job = self.service.prep_job
        self.service.complete_prepare(job['serial'], dict(
            date='2026-12-18', newsAsOf=self.now.isoformat(), news=[],
            sourceCount=2, failed=['https://other.test/feed'],
        ))
        self.at(18, 9, 0)
        self.service.check()
        self.run_job('morning-publish-local')
        issue = self.service.reader('read', {})['edition']
        self.assertEqual(issue['news'][0]['title'], 'prior afternoon news')
        self.assertTrue(issue['newsFromCache'])

    def test_model_change_does_not_discard_earlier_news(self):
        self.cfg['ai'] = True
        self.manager.b.store = SimpleNamespace(data=dict(selectedModel='a', selectedProvider='a'))
        self.manager.b.gateway = Mock()
        self.prebuild_at_four()
        self.manager.b.store.data.update(selectedModel='b', selectedProvider='b')
        self.at(18, 9, 0)
        self.service.check()
        self.run_job('morning-publish-local')
        self.assertEqual(len(self.notices), 1)
        self.begin.assert_not_called()

    def test_no_cache_past_due_keeps_history_and_marks_pending(self):
        self.at(18, 9, 0)
        self.service.dates = ['2026-12-17']
        issue = dict(date='2026-12-17', news=[])
        morning.write_json(self.service.folder / '2026-12-17.json', issue)
        self.service.check()
        self.service.check()
        self.begin.assert_called_once()
        result = self.service.reader('read', {})
        self.assertEqual(result['edition'], issue)
        self.assertEqual(result['pendingDate'], '2026-12-18')
        self.assertEqual(self.notices, [])

    def test_refresh_for_early_delivery_crosses_midnight(self):
        self.cfg['time'] = '01:00'
        self.prebuild_at_four()
        self.at(17, 22, 59)
        self.service.check()
        self.assertEqual(self.jobs['morning-prebuild'], [])
        self.at(17, 23, 0)
        self.service.check()
        self.prepare_results.append('before midnight')
        self.run_job('morning-prebuild')
        self.assertEqual(self.fetch.call_args.args[3].isoformat(), '2026-12-18')
        self.at(18, 1, 0)
        self.service.check()
        self.run_job('morning-publish-local')
        issue = self.service.reader('read', {})['edition']
        self.assertEqual(issue['date'], '2026-12-18')
        self.assertIn('2026-12-17T23:', issue['newsAsOf'])
        self.assertFalse(issue['newsFromCache'])

    def test_preferences_cancel_stale_prebuild(self):
        self.at(17, 16, 0)
        self.service.check()
        stale = self.jobs['morning-prebuild'][0]
        self.prepare_results.append('first-source')
        self.service.reader('save', dict(automatic=True, time='09:00', todos=False,
                                         subscriptions=['https://other.test/feed']))
        self.run_job('morning-prebuild')
        self.assertFalse(self.service.drafts.exists())
        self.service.check()
        self.assertNotEqual(stale, self.jobs['morning-prebuild'][0])
        self.prepare_results.append('other-source')
        self.run_job('morning-prebuild')
        row = morning.read_json(self.service.drafts / '2026-12-18.json', {})
        self.assertEqual(row['edition']['news'][0]['title'], 'other-source')

    def test_weekend_skip_uses_target_day_and_automatic_optout(self):
        self.cfg['weekdays'] = True
        self.service.dates = ['2026-12-18']  # Friday already delivered.
        self.at(18, 16, 0)
        self.service.check()  # Saturday is not a target.
        self.assertFalse(self.jobs)
        self.cfg['automatic'] = False
        self.at(20, 16, 0)
        self.service.check()
        self.assertFalse(self.jobs)


if __name__ == '__main__':
    unittest.main()
