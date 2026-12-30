"""No real synthesis, network or speaker is needed for the reader controls."""

import os
import tempfile
import unittest
from pathlib import Path
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject
from umeko_provider_sdk import current_request_cancelled

from app.briefing_playback import BriefingPlayback, speech_queue, speech_text
from app.briefing_video import MAX_CAPTION
from app.multimodal_settings import QWEN_BASE, QWEN_TTS
from app.provider_plugins import ProviderPlugins


def local_voice():
    return dict(id='local', name='Local', api='plugin', models=[], localCapability='speech-qwen3',
                pluginId=QWEN_TTS, generationModelLists={'speech': [QWEN_BASE]},
                speechVoices={QWEN_BASE: [dict(id='one', name='One'), dict(id='two', name='Two')]})


class Backend(QObject):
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


class BriefingPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        self.backend = Backend()
        self.playback = BriefingPlayback(self.backend)
        self.synthesize = self.backend.providerPlugins.generate
        self.addCleanup(self.playback.close)

    def deliver(self):
        self.assertTrue(self.playback._pool.waitForDone(3000))
        self.app.processEvents()

    def tearDown(self):
        self.backend.send.assert_not_called()
        self.assertFalse(self.backend.gateway.mock_calls)

    def test_external_irodori_playback_with_and_without_plugin_id(self):
        from app.briefing_video import narrators
        from app.irodori_tts import make_irodori_provider_record

        provider = make_irodori_provider_record(
            irodori_cfg={'deployMode': 'url', 'serverUrl': 'http://127.0.0.1:8765'},
            voices=[{'id': 'one'}])
        self.backend.store.data['providers'] = [provider]
        self.backend.irodoriTts = Mock()
        generate = self.backend.irodoriTts.synthesize_for_generation
        generate.return_value = {'data': b'RIFFexternal'}
        for legacy in (False, True):
            with self.subTest(legacy=legacy), patch.object(self.playback, '_load') as load:
                if legacy:
                    provider.pop('pluginId')
                voice = narrators(self.backend.store.data)[0]
                self.assertEqual(voice['providerId'], provider['id'])
                self.playback.play(['正文'], 'zh')
                self.deliver()
                generate.assert_called_once_with(provider, voice['model'], '正文',
                                                 dict(voice='one', format='wav', lang='zh'),
                                                 cancelled=self.playback._cancelled)
                generate.reset_mock()
                load.assert_called_once_with(b'RIFFexternal')
                self.synthesize.assert_not_called()

    def test_local_irodori_narrators_follow_installed_checkpoints(self):
        from app.briefing_video import narrators
        from app.irodori_tts import make_irodori_provider_record

        with tempfile.TemporaryDirectory() as directory, patch.object(self.playback, '_load') as load:
            root = Path(directory)
            leaf = root / 'weights/irodori-ja/0.1.0/all'
            leaf.mkdir(parents=True)
            (leaf / 'model.safetensors').write_bytes(b'x')
            for name in ('iro.exe' if os.name == 'nt' else 'iro', 'weights.pth', 'tokenizer.json'):
                (root / name).write_bytes(b'x')
            provider = make_irodori_provider_record(irodori_cfg={'modelDir': directory}, voices=[{'id': 'one'}])
            data = self.backend.store.data
            data['providers'] = [provider]
            row = {'state': 'installed', 'source': {'bytes': 1}}
            service = self.backend.irodoriTts = Mock()
            service.server.asset_catalog = {leaf.resolve(): row}
            service.synthesize_for_generation.return_value = {'data': b'RIFFlocal'}
            voices = narrators(data, backend=self.backend)
            self.assertEqual([v['model'] for v in voices], ['irodori-v5-ja-mf'])
            self.playback.play(['本文'], 'ja')
            self.deliver()
            self.assertEqual(service.synthesize_for_generation.call_args.args[1], 'irodori-v5-ja-mf')
            load.assert_called_once_with(b'RIFFlocal')
            row['state'] = 'incomplete'
            self.assertEqual(narrators(data, backend=self.backend), [])
            self.playback.play(['本文'], 'ja')
            self.deliver()
            service.synthesize_for_generation.assert_called_once()

    def test_sanitize_content_and_ignore_navigation(self):
        text = ('## **头条**\n\n> [本地新闻](https://example.org/story) 和 `AI`。\n\n'
                '- 支持离线 [查看原文](https://example.org)\n'
                '- https://example.org/page?x=1。下一条\n\n'
                '![配图](https://example.org/photo.jpg)\n\n← 返回头版\n\n下一篇 →')
        self.assertEqual(speech_text(text), '头条 本地新闻 和 AI。 支持离线 下一条')
        self.assertEqual(speech_text('正文\n返回头版\n下一篇 →\n后文'), '正文 后文')
        for value in ('← Previous', 'Close ✕', 'Original source ↗', '展开完整报道 →', '进入本版 →', 'Open section →',
                      'Read full dispatch →', 'www.example.org', '<https://example.org>'):
            self.assertEqual(speech_text(value), '')
        self.assertEqual(speech_text('**Next steps** (https://example.org) for _readers_'), 'Next steps for readers')
        self.assertEqual(speech_text('<p>中文 <b>要闻</b> and <em>news</em></p>'), '中文 要闻 and news')
        self.assertEqual(speech_text('<nav>Previous / Next</nav> <a href="/"><b>Read more</b></a> Body\n'
                                     '<span>关闭</span>\n`<b>中文</b>`'), 'Body 中文')
        self.assertEqual(speech_text('正文\n<a href="https://example.org">下一篇 →</a>\n**返回头版**\n后文'),
                         '正文 后文')
        self.assertEqual(speech_text('<button>Next →</button> <strong>News</strong>\n← Previous | Next →\n'
                                     '[Read full dispatch →](https://a/b(c))\nMore'), 'News More')

    def test_order_and_long_paragraphs(self):
        article = '中文正文。' * 125 + '字' * 300
        queue = list(speech_queue(['头条', '**摘要**', '← 上一篇', '科技', '市场', article]))
        self.assertEqual(queue[:4], ['头条', '摘要', '科技', '市场'])
        self.assertEqual(''.join(queue[4:]), article)
        self.assertTrue(all(0 < len(part) <= MAX_CAPTION for part in queue))

    def test_selected_local_voice_and_natural_completion(self):
        self.synthesize.assert_not_called()
        self.playback.play(['头条', '栏目一', '栏目二'], 'zh')
        with patch.object(self.playback, '_load') as load:
            for text in ('头条', '栏目一', '栏目二'):
                self.deliver()
                self.synthesize.assert_called_with('local', 'speech', QWEN_BASE, text,
                                                   dict(voice='two', format='wav', language='chinese'),
                                                   local_speech='speech-qwen3')
                self.playback._next()
            self.deliver()
            self.assertEqual(load.call_count, 3)
        self.assertEqual(self.playback.state, 'idle')
        self.assertEqual(self.synthesize.call_count, 3)

    def test_no_cloud_even_when_default_or_local_voice_is_removed(self):
        data = self.backend.store.data
        cloud = dict(local_voice(), id='remote', pluginId='other')
        data['multimodal']['speech']['providerId'] = 'remote'
        data['providers'].insert(0, cloud)
        with patch.object(self.playback._pool, 'start') as start:
            self.playback.play(['private'], 'en')
            data['providers'] = [cloud]
            start.call_args.args[0]()
        self.assertEqual(self.playback.state, 'unavailable')
        self.playback.play(['private'], 'en')
        self.assertEqual(self.playback.state, 'unavailable')
        self.synthesize.assert_not_called()

    def test_dispatch_rejects_shadowed_account_wrong_package_and_stale_client(self):
        plugins = self.backend.providerPlugins
        client = Mock()
        plugins.clients = {'local': client}
        plugins._managed_generation = None
        plugins._record.side_effect = lambda key: ProviderPlugins._record(SimpleNamespace(c=self.backend), key)
        plugins._lease.side_effect = lambda key: nullcontext(client)
        plugins.generate.side_effect = lambda *a, **kw: ProviderPlugins.generate(plugins, *a, **kw)
        for account, package, cached in [('remote', 'remote', 'remote'), (QWEN_TTS, 'remote', 'remote'),
                                         (QWEN_TTS, QWEN_TTS, 'remote')]:
            self.backend.store.data['providers'] = [dict(local_voice(), pluginId=account), local_voice()]
            plugins._package.return_value = None, (dict(id=package, generationCapabilities=['speech']), {}, {})
            plugins._client_plugins = {'local': (cached, 'speech-qwen3')}
            self.playback.play(['private'], 'en')
            self.deliver()
            self.assertEqual(self.playback.state, 'unavailable')
        client.generate_speech.assert_not_called()
        plugins._client_plugins = {'local': (QWEN_TTS, 'speech-qwen3')}
        client.generate_speech.return_value = [dict(data=b'RIFFtest')]
        with patch.object(self.playback, '_load') as load:
            self.playback.play(['local text'], 'en')
            self.deliver()
            load.assert_called_once_with(b'RIFFtest')

    def test_failure_and_empty_text_do_not_block_retry(self):
        self.synthesize.side_effect = RuntimeError('Missing local engine')
        self.playback.play(['Headline'], 'en')
        self.deliver()
        self.assertEqual(self.playback.state, 'unavailable')
        self.playback.play(['https://example.org', '下一篇 →'], 'zh')
        self.deliver()
        self.assertEqual(self.playback.state, 'empty')
        self.assertEqual(self.synthesize.call_count, 1)

    def test_switch_cancels_job_and_ignores_late_audio(self):
        cancellations = []

        def synthesize(*args, **kwargs):
            cancellations.append(current_request_cancelled())
            return [dict(data=b'RIFFold')]

        self.synthesize.side_effect = synthesize
        self.playback.play(['old'], 'en')
        self.assertTrue(self.playback._pool.waitForDone(3000))
        with patch.object(self.playback, '_load') as load, patch.object(self.playback._pool, 'start') as start:
            self.playback.play(['new'], 'en')
            self.assertTrue(cancellations[0].is_set())
            self.app.processEvents()
            load.assert_not_called()
            self.playback.stop()
            start.call_args.args[0]()
            load.assert_not_called()
        self.assertEqual(self.synthesize.call_count, 1)
        self.assertEqual(self.playback.state, 'idle')

    def test_shutdown_drains_running_synthesis_and_rejects_late_play(self):
        entered, stopped = Event(), Event()

        def synthesize(*args, **kwargs):
            entered.set()
            if current_request_cancelled().wait(3):
                stopped.set()
            return [dict(data=b'RIFFold')]

        self.synthesize.side_effect = synthesize
        self.playback.play(['article'], 'en')
        self.assertTrue(entered.wait(3))
        self.playback.play(['replacement'], 'en')
        self.playback.close()
        self.assertTrue(stopped.is_set())
        self.assertEqual(self.playback._pool.activeThreadCount(), 0)
        self.playback.play(['late'], 'en')
        self.assertEqual(self.playback.state, 'idle')

    def test_pause_during_synthesis_resume_same_audio_and_stop(self):
        self.playback.play(['first', 'second'], 'en')
        self.playback.pause()
        with patch('PySide6.QtMultimedia.QMediaPlayer') as media, patch('PySide6.QtMultimedia.QAudioOutput'), \
                patch('PySide6.QtMultimedia.QAudioBufferOutput'), \
                patch('app.briefing_playback.QBuffer'):
            self.deliver()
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
            self.deliver()
            self.assertEqual(self.synthesize.call_count, 2)
