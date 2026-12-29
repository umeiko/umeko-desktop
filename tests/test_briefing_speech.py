"""Spoken copy, local review and resumable per-segment narration for Umeko DAILY."""
from array import array
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

from app import briefing_speech as speech
from app.briefing_tasks import VideoTask
from app.briefing_video import BroadcastCheck, SAMPLE_RATE, _narration_block, read_script, render_video
from app.cowork_briefing import briefing_task_prompt
from app.cowork_study import CoworkStudy
from app.multimodal_settings import QWEN_BASE, QWEN_CUSTOM


class BriefingCopyTests(unittest.TestCase):
    def test_chinese_prompt_keeps_stories_when_speech_review_is_uncertain(self):
        options = dict(kind='video_briefing', sources_path=Path('sources.json'), enabled_sources=[],
                       output_path=Path('output/example.mp4'), references=[], skill_path='skill/SKILL.md',
                       video_script=Path('edition/video-script.json'))
        chinese = briefing_task_prompt(**options, settings={'language': 'zh', 'length': 'brief'})
        self.assertIn('"spoken"', chinese)
        self.assertIn('ASR and pace warnings are advisory only', chinese)
        self.assertIn('Never rewrite, shorten, merge or drop stories', chinese)
        self.assertIn('speechCheck.warnings', chinese)
        self.assertIn('no Arabic digits', chinese)
        english = briefing_task_prompt(**options, settings={'language': 'en', 'length': 'brief'})
        self.assertNotIn('no Arabic digits', english)

    def test_numbers_follow_context(self):
        for visible, expected in (
            ('2026 年 9 月 30 日', '二零二六年九月三十日'),
            ('2021-09-03 09:01', '二零二一年九月三日九点零一分'),
            ('128 个节点，10,050次', '一百二十八个节点，一万零五十次'),
            ('1.85×，99.999%，65°', '一点八五倍，百分之九十九点九九九，六十五度'),
            ('≤ 2ms，0.8~1.6ms', '不超过两毫秒，零点八到一点六毫秒'),
            ('同比-12.5%', '同比负百分之十二点五'),
            ('OceanStor A800 V700R001', 'OceanStor，A八百 V七零零R零零幺'),
            ('端口 4791，邮编518129', '端口四七九幺，邮编五幺八幺二九'),
            ('10.96.0.12', '幺零点九六点零点幺二'),
            ('K8s、RoCEv2、L2/L3', 'K八S、RoCE V二、L二、L三'),
            ('TCP/IP 和 I/O', '互联网协议栈和 I O'),
            ('约1/3的用户', '约三分之一的用户'),
            ('RPO=0，RTO≈0', 'RPO 等于零，RTO 约等于零'),
        ):
            with self.subTest(visible=visible):
                actual = speech.spoken_copy(visible)
                self.assertEqual(actual, expected)
                self.assertNotRegex(actual, r'[0-9/%=≈≤]')
                self.assertEqual(speech.spoken_copy(actual), actual)

    def test_hints_are_sparse_and_preserve_manual_pronunciation(self):
        text = speech.pronunciation('重新调度，检查负载均衡后再处理拥塞。')
        self.assertEqual(text, 'chóng新调度，检查负zài均衡后再处理拥塞。')
        manual = '为了chóng传数据，需要重新调度。'
        self.assertEqual(speech.pronunciation(speech.spoken_copy(manual)), manual)
        self.assertEqual(speech.syllables('TCP 与 IP 的吞吐lǜ'), 10)

    def test_asr_accepts_homophones_acronyms_and_hint_spelling(self):
        self.assertFalse(speech.audit_issue('负zài均衡后，TCP 重传报文。', '负载均衡后，T C P 重传豹纹。'))
        self.assertFalse(speech.audit_issue('吞吐lǜ增长百分之十二点五。', '吞吐率增长12.5%'))
        self.assertFalse(speech.audit_issue('端口四七九幺，时延两毫秒。', '端口4791，十沿2ms。'))
        self.assertFalse(speech.audit_issue('请chóng传数据。', '请重传数据。'))

    def test_asr_detects_specific_defects(self):
        self.assertIn('missing number', speech.audit_issue('集群的吞吐率增长了百分之十二点五。',
                                                         '集群的吞吐率增长了百分之十二点。'))
        self.assertIn('missing number', speech.audit_issue('集群已经扩展到一百二十八个节点。',
                                                         '集群已经扩展到一百二十个节点。'))
        self.assertIn('acronym', speech.audit_issue('新版本增加了对 TCP 与 IP 的支持。',
                                                   '新版本增加了对 T 七 P 与 I P 的支持。'))
        reference = '测试集群的节点增加到一百二十八个，网络出现拥塞时需要拷贝文件并检查数据。'
        for actual in (reference[:-5], reference.replace('节点增加', ''), reference.replace('需要', '需要额外四个字符'),
                       reference.replace('拷贝', '齐备'), reference.replace('拥塞', '拥萨'),
                       reference.replace('二十八', '二十九'), ''):
            with self.subTest(actual=actual):
                self.assertTrue(speech.audit_issue(reference, actual))

    def test_audio_treatment_removes_edge_silence_not_pauses(self):
        silence = array('h', [0] * SAMPLE_RATE)
        tone = array('h', [1500, -1500] * (SAMPLE_RATE // 2))
        pcm = speech.level_voice((silence + tone + silence + tone + silence).tobytes(), SAMPLE_RATE)
        samples = array('h', pcm)
        self.assertAlmostEqual(len(samples) / SAMPLE_RATE, 3.12, places=2)
        self.assertEqual(samples[2*SAMPLE_RATE-1], 0)
        self.assertGreater(max(samples), 4000)
        self.assertEqual(speech.level_voice(silence.tobytes(), SAMPLE_RATE), b'')
        edges = array('h', speech.level_voice(tone.tobytes(), SAMPLE_RATE))
        self.assertEqual((edges[0], edges[-1]), (0, 0))

    def test_long_pauses_follow_spoken_punctuation_without_changing_voice_samples(self):
        voice = array('h', [1400, -1400] * (SAMPLE_RATE // 2))
        gap = array('h', [0] * SAMPLE_RATE)
        pcm = voice + gap + voice + gap + voice
        speech._shorten_pauses(pcm, SAMPLE_RATE, '数据更新，网络正常。播报结束。')
        self.assertEqual(pcm, voice + gap[:6240] + voice + gap[:12480] + voice)

    def test_preserve_short_pauses_breaths_and_unmatched_gaps(self):
        voice = array('h', [1800, -1800] * (SAMPLE_RATE // 2))
        for gap, text in ((array('h', [0] * (SAMPLE_RATE // 5)), '本周测试，数据正常。'),
                          (array('h', [75, -75] * (SAMPLE_RATE // 2)), '本周测试，数据正常。'),
                          (array('h', [0] * SAMPLE_RATE), '今天，系统整体运行情况良好。')):
            with self.subTest(text=text, length=len(gap)):
                pcm = voice + gap + voice
                speech._shorten_pauses(pcm, SAMPLE_RATE, text)
                self.assertEqual(pcm, voice + gap + voice)

    def test_trimming_does_not_push_fast_speech_over_pace_limit(self):
        voice = array('h', [1200, -1200] * (SAMPLE_RATE // 2))
        text = '系统整体运行正常，网络连接保持稳定。'
        pcm = voice + array('h', [0] * SAMPLE_RATE) + voice
        speech._shorten_pauses(pcm, SAMPLE_RATE, text)
        self.assertLessEqual(speech.syllables(text) / (len(pcm) / SAMPLE_RATE), 5.4)


class NarrationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.stage = Path(directory.name).resolve()
        self.cancel = Event()
        self.synth = Mock(return_value=b'fake wav')
        self.review = BroadcastCheck('asr', 'weights')
        self.caption = '重新调度后，平均响应时间降至2ms。'
        self.text = '重新调度后，平均响应时间降至两毫秒。'
        self.pcm = array('h', [1500, -1500] * (SAMPLE_RATE * 2)).tobytes()

    def block(self, spoken=''):
        return _narration_block(self.stage, {'ffmpeg': 'ffmpeg'}, self.synth, self.caption, 2,
                                self.cancel, self.stage, ('voice', 'zh'), spoken=spoken, broadcast=self.review)

    def test_script_keeps_caption_and_validates_optional_spoken(self):
        path = self.stage / 'script.json'
        row = dict(headline='测试', caption=self.caption)
        for value in ('absent', 'chóng新调度', '', None, '字'*281):
            if value != 'absent':
                row['spoken'] = value
            path.write_text(json.dumps({'segments': [row]}))
            if value in ('absent', 'chóng新调度'):
                segment = read_script(path)[0][0]
                self.assertEqual(segment.spoken, row.get('spoken', ''))
                self.assertEqual(segment.caption, self.caption)
            else:
                with self.assertRaisesRegex(ValueError, 'Segment 1: spoken'):
                    read_script(path)

    def test_asr_is_advisory_and_cache_is_independent_of_asr_availability(self):
        called = []
        def run(command, *args):
            if command[0] == 'ffmpeg':
                return self.pcm
            self.assertEqual(command[:4], ['asr', '--model-dir', 'weights', 'transcribe'])
            with wave.open(command[4]) as clip:
                self.assertEqual(clip.getframerate(), SAMPLE_RATE)
                clip.setpos(len(self.pcm) // 2)
                self.assertEqual(clip.readframes(SAMPLE_RATE), bytes(2 * SAMPLE_RATE * 240 // 1000))
            called.append(command)
            return json.dumps({'text': '重新调度后'}).encode()

        with patch('app.briefing_video._run', side_effect=run):
            pcm = self.block()
            self.synth.assert_called_once()
            self.assertEqual(self.synth.call_args.kwargs['seed'], 42)
            self.assertEqual(self.review.retries, 0)
            report = self.review.report()
            self.assertTrue(report['advisory'])
            self.assertEqual(report['asrSegments'], [2])
            self.assertEqual(report['warnings'][0]['kind'], 'asr')
            self.assertEqual(report['warnings'][0]['segment'], 2)
            self.review = BroadcastCheck('asr', 'weights')
            self.assertEqual(self.block(), pcm)
            self.assertEqual(self.review.report(), report)
            self.assertEqual(len(called), 2)
            self.review = BroadcastCheck()
            self.assertEqual(self.block(), pcm)
            self.assertEqual(self.review.warnings, [])
            self.assertEqual(self.synth.call_count, 1)
            self.block('调整调度后，平均响应时间降至两毫秒。')
            self.assertEqual(self.synth.call_count, 2)
            self.assertIn('tiáo整', self.synth.call_args.args[0])
            self.assertEqual(len(called), 2)
            self.review = BroadcastCheck('asr', 'weights')
            self.block()
            self.assertEqual(len(called), 3)

    def test_uncertain_words_and_numbers_never_trigger_retakes(self):
        for text, heard in [('零跑汽车发布新车。', '领跑汽车发布新车。'),
                            ('数论', '数学'), ('三省堂公布日本年度词汇。', '三省'),
                            ('数据提高了百分之十二点五。', '数据提高了百分之十二点。'),
                            ('下一条消息。', '')]:
            with self.subTest(text=text):
                self.review = BroadcastCheck('asr', 'weights')
                self.synth.reset_mock()
                with patch('app.briefing_video._run', side_effect=[self.pcm, json.dumps({'text': heard}).encode()]):
                    self.assertTrue(self.block(text))
                self.synth.assert_called_once_with(text, seed=42)
                self.assertEqual(self.review.retries, 0)
                if text == '数论' or not heard or '百分之' in text:
                    self.assertIn('asr', [w['kind'] for w in self.review.warnings])

    def test_only_unusable_audio_is_retried_and_pace_is_advisory(self):
        self.review = BroadcastCheck()
        self.assertEqual(self.review.mode, 'rate-only')
        with patch('app.briefing_video._run', side_effect=[self.pcm[:1000], self.pcm * 2]):
            self.assertTrue(self.block())
        self.assertEqual(self.review.retries, 1)
        self.assertEqual(self.review.warnings[0]['kind'], 'pace')
        self.assertEqual(self.review.asr_segments, [])

    def test_silent_audio_still_blocks_delivery(self):
        with patch('app.briefing_video._run', return_value=bytes(len(self.pcm))):
            with self.assertRaisesRegex(ValueError, 'silent or truncated'):
                self.block()
        self.assertEqual(self.synth.call_count, len(speech.SEEDS))
        self.assertFalse((self.stage/'2.pcm').exists())

    def test_broken_asr_is_skipped_for_the_rest_of_the_video(self):
        for failure in (b'invalid', b'{}', TimeoutError('private path'), OSError('private path'),
                        ValueError('private path')):
            with self.subTest(failure=failure):
                self.review = BroadcastCheck('asr', 'weights')
                self.synth.reset_mock()
                with patch('app.briefing_video._run', side_effect=[self.pcm, failure, self.pcm]) as run:
                    for index in (1, 2):
                        self.assertTrue(_narration_block(self.stage, {'ffmpeg': 'ffmpeg'}, self.synth, self.caption,
                                                         index, self.cancel, self.stage, None, broadcast=self.review))
                self.assertEqual(run.call_count, 3)
                self.assertEqual(self.synth.call_count, 2)
                self.assertEqual(self.review.retries, 0)
                self.assertEqual(self.review.asr_segments, [])
                self.assertEqual([w['kind'] for w in self.review.warnings], ['asr-unavailable'])
                self.assertNotIn('private path', str(self.review.report()))

    def test_cancellation_during_asr_still_stops_the_render(self):
        with patch('app.briefing_video._run', side_effect=[self.pcm, InterruptedError()]):
            with self.assertRaises(InterruptedError):
                self.block()
        self.assertEqual(self.synth.call_count, 1)
        self.assertFalse((self.stage/'2.pcm').exists())

    def test_completed_edition_preserves_stories_and_reports_only_checked_segments(self):
        task = VideoTask.create(self.stage, 'briefing', 'voice', 'zh', 'brief')
        task.destination.parent.mkdir()
        rows = [dict(headline=word, caption=word + '的新闻标题', spoken=word + '的新闻内容需要完整保留。')
                for word in ('零跑', '数论', '三省堂')]
        task.script.write_text(json.dumps({'segments': rows}), encoding='utf-8')
        package = {'cacheDir': str(self.stage / 'cache'), 'launcher': str(self.stage / 'scripts/video.mjs')}
        (self.stage / 'vendor').mkdir()
        (self.stage / 'vendor/gsap.min.js').write_bytes(b'gsap')

        def export(stage, package, tools, duration, cancelled):
            page = (stage / 'index.html').read_text(encoding='utf-8')
            for row in rows:
                self.assertIn(row['caption'], page)
            (stage / 'briefing.mp4').write_bytes(b'video')

        replies = [self.pcm, b'{"text":"unrelated"}', self.pcm, TimeoutError(), self.pcm]
        with patch('app.briefing_video._run', side_effect=replies), \
                patch('app.briefing_video._render_project', side_effect=export):
            result = render_video(task.script, task.destination, self.stage, self.synth, self.cancel,
                                  language='zh', max_seconds=60, voice_key='voice', broadcast=self.review,
                                  prepare=lambda: (package, {'ffmpeg': 'ffmpeg'}), progress=Mock(),
                                  template=Path(__file__).resolve().parents[1] / 'cowork-skills/morning-briefing/assets/video.html')
        task.result = {'status': 'completed', **result}
        task.save()
        saved = VideoTask.load(self.stage, 'briefing', task.id).describe()
        self.assertEqual(saved['status'], 'completed')
        self.assertEqual(saved['segments'], len(rows))
        self.assertEqual([c.args[0] for c in self.synth.call_args_list], [row['spoken'] for row in rows])
        self.assertEqual(json.loads(task.script.read_text(encoding='utf-8'))['segments'], rows)
        check = saved['speechCheck']
        self.assertEqual(check['asrSegments'], [1])
        self.assertEqual(check['retries'], 0)
        self.assertEqual([(w['segment'], w['kind']) for w in check['warnings']],
                         [(1, 'asr'), (2, 'asr-unavailable')])
        self.assertNotIn('unrelated', str(check))

    def test_only_chinese_qwen_gets_sampling_and_local_asr(self):
        for model, language, enabled in [(QWEN_CUSTOM, 'zh', True), (QWEN_BASE, 'zh', True),
                                         (QWEN_CUSTOM, 'en', False), ('sovits', 'zh', False)]:
            with self.subTest(model=model, language=language):
                task = SimpleNamespace(language=language, voice='voice', script='s', workspace='w',
                                       destination='d', max_seconds=60)
                voice = dict(capability='speech-output' if model == 'sovits' else 'speech-qwen3',
                             id='selected', providerId='local', key='voice', model=model)
                study = Mock()
                study.b.root = self.stage
                study.b._job.side_effect = lambda name, job: job()
                study.b.localCapabilities.paths.side_effect = [{'engine': 'local-asr'}, {'models': 'local-models'}]
                with patch('app.cowork_study.narrators', return_value=[voice]), \
                        patch('app.cowork_study.render_video') as render:
                    CoworkStudy._start_briefing_video(study, 'briefing', dict(task=task, voice=voice,
                                                      cancelled=Event(), preparing=False))
                    check = render.call_args.kwargs['broadcast']
                    self.assertEqual(check is not None, enabled)
                    render.call_args.args[3]('demo', **({'seed': 43} if enabled else {}))
                    options = study.b.providerPlugins.generate.call_args.args[-1]
                    self.assertEqual(options['voice'], 'selected')
                    self.assertEqual('instruct' in options, enabled and model == QWEN_CUSTOM)
                    if enabled:
                        self.assertEqual(check.mode, 'local-asr')
                        self.assertEqual(options['language'], 'chinese')
                        self.assertEqual(options['seed'], 43)
                        self.assertEqual(options['temperature'], .56)
                        self.assertEqual(options['max_tokens'], 480)
                    else:
                        study.b.localCapabilities.paths.assert_not_called()
                        self.assertNotIn('seed', options)
