"""No real synthesis, network or speaker is needed for the reader controls."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject, Signal
from umeko_provider_sdk import current_request_cancelled

from app.briefing_playback import BriefingPlayback, speech_queue, speech_text
from app.briefing_video import MAX_CAPTION
from app.multimodal_settings import QWEN_BASE, QWEN_TTS


def local_voice():
    return dict(id='local', name='Local', api='plugin', models=[], localCapability='speech-qwen3',
                pluginId=QWEN_TTS, generationModelLists={'speech': [QWEN_BASE]},
                speechVoices={QWEN_BASE: [dict(id='one', name='One'), dict(id='two', name='Two')]})


class Backend(QObject):
    jobDone = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.store = SimpleNamespace(data={
            'providers': [local_voice()],
            'multimodal': {'speech': {'providerId': 'local', 'model': QWEN_BASE, 'voice': 'two'}},
        })
        self.providerPlugins = Mock()
        self.providerPlugins.generate.return_value = [{'data': b'RIFFtest'}]
        self.gateway = Mock()
        self.send = Mock()
        self.jobs = []

    def _job(self, name, fn):
        self.jobs.append((name, fn))

    def deliver(self):
        name, fn = self.jobs.pop(0)
        try:
            value = fn()
        except (RuntimeError, ValueError):
            self.jobDone.emit(name, dict(ok=False))
        else:
            self.jobDone.emit(name, dict(ok=True, value=value))


class BriefingPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.backend = Backend()
        self.playback = BriefingPlayback(self.backend)
        self.synthesize = self.backend.providerPlugins.generate
        self.addCleanup(self.playback.stop)

    def tearDown(self):
        self.backend.send.assert_not_called()
        self.assertFalse(self.backend.gateway.mock_calls)

    def test_sanitize_content_and_ignore_navigation(self):
        text = ('## **头条**\n\n> [本地新闻](https://example.org/story) 和 `AI`。\n\n'
                '- 支持离线 [查看原文](https://example.org)\n'
                '- https://example.org/page?x=1。下一条\n\n'
                '![配图](https://example.org/photo.jpg)\n\n← 返回头版\n\n下一篇 →')
        self.assertEqual(speech_text(text), '头条 本地新闻 和 AI。 支持离线 下一条')
        self.assertEqual(speech_text('正文\n返回头版\n下一篇 →\n后文'), '正文 后文')
        for value in ('← Previous', 'Close ✕', 'Original source ↗', '展开完整报道 →',
                      'Read full dispatch →', 'www.example.org', '<https://example.org>'):
            self.assertEqual(speech_text(value), '')
        self.assertEqual(speech_text('**Next steps** (https://example.org) for _readers_'), 'Next steps for readers')

    def test_order_and_long_paragraphs(self):
        article = '中文正文。' * 125 + '字' * 300
        queue = list(speech_queue(['头条', '**摘要**', '← 上一篇', '科技', '市场', article]))
        self.assertEqual(queue[:4], ['头条', '摘要', '科技', '市场'])
        self.assertEqual(''.join(queue[4:]), article)
        self.assertTrue(all(0 < len(part) <= MAX_CAPTION for part in queue))

    def test_selected_local_voice_and_natural_completion(self):
        self.assertFalse(self.backend.jobs)
        self.playback.play(['头条', '栏目一', '栏目二'], 'zh')
        with patch.object(self.playback, '_load') as load:
            for text in ('头条', '栏目一', '栏目二'):
                self.backend.deliver()
                self.synthesize.assert_called_with('local', 'speech', QWEN_BASE, text,
                                                   dict(voice='two', format='wav', language='chinese'))
                self.playback._next()
            self.backend.deliver()
            self.assertEqual(load.call_count, 3)
        self.assertEqual(self.playback.state, 'idle')
        self.assertFalse(self.backend.jobs)

    def test_no_cloud_even_when_default_or_local_voice_is_removed(self):
        data = self.backend.store.data
        cloud = dict(local_voice(), id='remote', pluginId='other')
        data['multimodal']['speech']['providerId'] = 'remote'
        data['providers'].insert(0, cloud)
        self.playback.play(['private'], 'en')
        data['providers'] = [cloud]
        self.backend.deliver()
        self.assertEqual(self.playback.state, 'unavailable')
        self.playback.play(['private'], 'en')
        self.assertEqual(self.playback.state, 'unavailable')
        self.assertFalse(self.backend.jobs)
        self.synthesize.assert_not_called()

    def test_failure_and_empty_text_do_not_block_retry(self):
        self.synthesize.side_effect = RuntimeError('Missing local engine')
        self.playback.play(['Headline'], 'en')
        self.backend.deliver()
        self.assertEqual(self.playback.state, 'unavailable')
        self.playback.play(['https://example.org', '下一篇 →'], 'zh')
        self.backend.deliver()
        self.assertEqual(self.playback.state, 'empty')
        self.assertEqual(self.synthesize.call_count, 1)

    def test_switch_cancels_job_and_ignores_late_audio(self):
        cancellations = []

        def synthesize(*args):
            cancellations.append(current_request_cancelled())
            return [dict(data=b'RIFFold')]

        self.synthesize.side_effect = synthesize
        self.playback.play(['old'], 'en')
        name, work = self.backend.jobs.pop()
        stale = work()
        self.playback.play(['new'], 'en')
        self.assertTrue(cancellations[0].is_set())
        with patch.object(self.playback, '_load') as load:
            self.backend.jobDone.emit(name, dict(ok=True, value=stale))
            load.assert_not_called()
            self.playback.stop()
            self.backend.deliver()
            load.assert_not_called()
        self.assertEqual(self.synthesize.call_count, 1)
        self.assertEqual(self.playback.state, 'idle')

    def test_pause_during_synthesis_resume_same_audio_and_stop(self):
        self.playback.play(['first', 'second'], 'en')
        self.playback.pause()
        with patch('PySide6.QtMultimedia.QMediaPlayer') as media, patch('PySide6.QtMultimedia.QAudioOutput'), \
                patch('app.briefing_playback.QBuffer'):
            self.backend.deliver()
            player = media.return_value
            player.play.assert_not_called()
            self.playback.resume()
            self.playback.pause()
            player.pause.assert_called_once()
            self.playback.resume()
            self.assertEqual(player.play.call_count, 2)
            player.setSourceDevice.assert_called_once()
            self.assertEqual(self.synthesize.call_count, 1)
            self.playback.play(['article'], 'en')
            player.stop.assert_called_once()
            media.return_value.mediaStatusChanged.connect.call_args.args[0](media.MediaStatus.EndOfMedia)
            self.assertEqual(len(self.backend.jobs), 1)
