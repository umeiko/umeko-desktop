from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from app import morning


NOW = datetime(2026, 12, 18, 7, 15, tzinfo=timezone.utc)


def row(title, link, published='2026-12-18T02:00:00Z', *, guid=False):
    return f"""<item><title>{title}</title>
    <{'guid isPermaLink="true"' if guid else 'link'}>{link}</{'guid' if guid else 'link'}>
    <pubDate>{published}</pubDate></item>"""


def rss(*rows):
    return ('<rss><channel>' + ''.join(rows) + '</channel></rss>').encode()


class MorningDefaultGuideTests(unittest.TestCase):
    def test_default_rank_uses_set_public_sources_and_actual_provenance(self):
        urls = {
            morning.feed_url('Umeko', False): rss(
                row('Umeko v0.test', 'https://github.com/umeiko/umeko-desktop/releases/tag/v0.test'),
                row('Wrong project', 'https://github.com/example/test/releases/tag/v0.test')),
            morning.feed_url('Google AI', False): rss(
                row('AI engineering release', 'https://blog.google/technology/ai/new'),
                row('External publisher', 'https://example.org/foreign')),
            morning.feed_url('Hugging Face', False): rss(
                row('Open tooling progress', 'https://huggingface.co/blog/new', guid=True)),
            morning.feed_url('Huawei', False): rss(
                row('Huawei public update', 'https://www.huawei.com/cn/news/2026/12/test',
                    published='2026-12-18T10:59:00')),
        }
        fetch = Mock(side_effect=urls.__getitem__)
        with tempfile.TemporaryDirectory() as p:
            edition = morning.generate(Path(p), morning.settings({}), NOW, [], False, fetch)
        self.assertEqual({call.args[0] for call in fetch.call_args_list}, set(urls))
        self.assertEqual([r['source'] for r in edition['news']], ['Umeko', 'Google AI', 'Hugging Face', 'Huawei'])
        self.assertEqual([r['editorialTopic'] for r in edition['news']], ['umeko', 'industry-ai', 'industry-ai', 'huawei'])
        self.assertEqual([r['editorialPriority'] for r in edition['news']], [0, 1, 1, 2])
        self.assertEqual(edition['news'][-1]['published'], '2026-12-18T02:59:00+00:00')
        self.assertEqual(edition['failed'], [])

    def test_explicit_subscriptions_override_and_empty_stays_empty(self):
        for cfg in (morning.settings({'subscriptions': []}),
                    morning.settings({'defaultGuide': False, 'subscriptions': []})):
            with tempfile.TemporaryDirectory() as p:
                fetch = Mock()
                edition = morning.generate(Path(p), cfg, NOW, [], True, fetch)
            fetch.assert_not_called()
            self.assertEqual(edition['sourceCount'], 0)
        cfg = morning.settings({'subscriptions': ['https://example.org/feed'], 'defaultGuide': True})
        self.assertFalse(cfg['defaultGuide'])
        with tempfile.TemporaryDirectory() as p:
            fetch = Mock(return_value=rss(row('Custom', 'https://example.org/blog')))
            edition = morning.generate(Path(p), cfg, NOW, [], True, fetch)
        fetch.assert_called_once_with('https://example.org/feed')
        self.assertNotIn('editorialPriority', edition['news'][0])

    def test_explicit_focus_preserves_sources_but_releases_model_priority(self):
        cfg = morning.settings({'ai': True, 'focus': 'Inferencing runtimes', 'defaultGuide': True})
        with tempfile.TemporaryDirectory() as p:
            output = morning.generate(Path(p), cfg, NOW, [], True, lambda u: rss(
                row('An AI update', 'https://blog.google/a')) if 'blog.google' in u else rss())
        self.assertEqual(output['sourceCount'], 4)
        self.assertEqual(len(output['news']), 1)
        self.assertNotIn('editorialTopic', output['news'][0])

    def test_never_accept_naive_timestamps_for_arbitrary_sources(self):
        item = rss(row('Undated zone', 'https://example.org/story', '2026-12-18T05:00:00'))
        self.assertEqual(morning.parse_feed(item, 'https://example.org/rss', NOW), [])

    def test_local_cut_reserves_available_lower_priority_topics(self):
        rows = [dict(title=f'{priority}-{i}', editorialPriority=priority)
                for priority, count in ((1, 24), (0, 8), (2, 1)) for i in range(count)]
        selected = morning.editorial_order(rows, 12, local=True)
        self.assertEqual(len(selected), 12)
        self.assertEqual(selected[0]['editorialPriority'], 0)
        self.assertEqual(selected[-1]['editorialPriority'], 2)


if __name__ == '__main__':
    unittest.main()
