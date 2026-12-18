"""Prepare public content early; add private local data only when it is published."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

from app import morning

TZ = timezone(timedelta(hours=8))
BEFORE = datetime(2026, 12, 17, 16, 7, 13, tzinfo=TZ)
REFRESH = BEFORE.replace(day=18, hour=7, minute=0, second=0)
DELIVERY = REFRESH.replace(hour=9)
RSS = b'''<rss version="2.0"><channel>
<item><title>Yesterday news</title><link>https://example.org/y</link>
<pubDate>Thu, 17 Dec 2026 07:00:00 GMT</pubDate></item>
<item><title>This morning news</title><link>https://example.org/t</link>
<pubDate>Thu, 17 Dec 2026 23:00:00 GMT</pubDate></item>
</channel></rss>'''
URL = 'https://example.org/rss'


class MorningPrebuildDataTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.cfg = morning.settings(dict(subscriptions=[URL], recap=True, todos=True))

    def prepare(self, when=BEFORE, fetch=lambda url: RSS, **kwargs):
        return morning.prepare_news(self.directory, self.cfg, when,
                                    DELIVERY.date(), True, fetch, **kwargs)

    def test_date_and_real_cutoff_survive_offline_promotion(self):
        draft = self.prepare()
        self.assertEqual(draft['date'], '2026-12-18')
        self.assertEqual(draft['newsAsOf'], '2026-12-17T16:07:13+08:00')
        self.assertEqual([row['title'] for row in draft['news']], ['Yesterday news'])
        for key in ('recap', 'recapDate', 'todos', 'hasTodos'):
            self.assertNotIn(key, draft)
        # Agenda can change after the afternoon run; recap covers yesterday,
        # including the work concluded after the draft timestamp.
        current_items = [dict(id='t', title='Local today', dueAt=None)]
        local_recap = [{'id': 'private-session', 'title': 'Late yesterday work'}]
        with patch('app.morning.collect', side_effect=AssertionError('no fetching')), \
             patch('app.morning_recap.review', return_value=local_recap) as review:
            live = morning.publish_draft(draft, self.cfg, DELIVERY, current_items,
                                         sessions=['captured on delivery'], cached=True)
        review.assert_called_once()
        self.assertEqual(review.call_args.args[0], ['captured on delivery'])
        self.assertEqual(review.call_args.args[1], DELIVERY)
        self.assertEqual(live['newsAsOf'], draft['newsAsOf'])
        self.assertEqual(live['news'], draft['news'])
        self.assertEqual(live['time'], '09:00')
        self.assertTrue(live['newsFromCache'])
        self.assertEqual(live['recapDate'], '2026-12-17')
        self.assertEqual(live['recap'], local_recap)
        self.assertEqual(live['todos'][0]['title'], 'Local today')
        self.assertNotIn('todos', draft)

    def test_refresh_changes_cutoff_without_old_rows_on_failed_sources(self):
        self.cfg = morning.settings(dict(subscriptions=[URL, 'https://example.net/rss']))
        morning.write_json(self.directory / '2026-12-18.json', {
            'date': '2026-12-18',
            'news': [{'subscription': URL, 'url': 'https://example.org/cached',
                      'title': 'Cached on previously failing feed'}]})
        def sometimes(url):
            if url == URL:
                raise TimeoutError
            return RSS
        draft = self.prepare(REFRESH, fetch=sometimes)
        self.assertEqual(draft['failed'], [URL])
        self.assertNotIn('Cached on previously failing feed', [r['title'] for r in draft['news']])
        self.assertIn('This morning news', [r['title'] for r in draft['news']])
        live = morning.publish_draft(draft, self.cfg, DELIVERY, [])
        self.assertEqual(live['newsAsOf'], '2026-12-18T07:00:00+08:00')
        self.assertFalse(live['newsFromCache'])

    def test_offline_failure_cannot_publish_even_if_a_previous_edition_exists(self):
        self.cfg = morning.settings(dict(subscriptions=[URL], ai=True))
        feed = Mock(side_effect=TimeoutError)
        gateway = Mock()
        draft = self.prepare(fetch=feed, context={'cancel': Event(), 'gateway': gateway})
        self.assertEqual(draft['failed'], [URL])
        gateway.complete.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'failed draft'):
            morning.publish_draft(draft, self.cfg, DELIVERY, [], cached=True)
        with self.assertRaisesRegex(ValueError, 'date'):
            morning.publish_draft(self.prepare(), self.cfg, BEFORE, [], cached=True)

    def test_source_preferences_fingerprint_is_not_schedule_or_private_data(self):
        base = morning.news_fingerprint(self.cfg, True)
        self.assertEqual(morning.news_fingerprint(dict(self.cfg, time='12:00', recap=False,
                                                       automatic=True, weekdays=True, notify=False), True), base)
        self.assertNotEqual(morning.news_fingerprint(dict(self.cfg, subscriptions=[URL+'2']), True), base)
        self.assertNotEqual(morning.news_fingerprint(self.cfg, False), base)
        ai = dict(self.cfg, ai=True, commentary=True, focus='local')
        self.assertNotEqual(morning.news_fingerprint(dict(ai, tone='sport'), True),
                            morning.news_fingerprint(ai, True))


if __name__ == '__main__':
    unittest.main()
