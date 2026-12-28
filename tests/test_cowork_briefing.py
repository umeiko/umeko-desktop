"""Registration, workspace isolation and UI assets for the Morning Briefing Coworker."""
import json
import os
from pathlib import Path
import re
import tempfile
from threading import Event
import unittest
from unittest.mock import Mock, patch
import wave
import xml.etree.ElementTree as ET

from PySide6.QtCore import QCoreApplication, QProcess, QProcessEnvironment
from PySide6.QtTest import QTest

from app.briefing_tasks import VideoTask
from app.briefing_video import (SAMPLE_RATE, _captions, _mix_music, _render_project, _write_project,
                                local_video_tools, read_script, render_video)
from app.controller import Controller
from app.cowork_briefing import BRIEFING_ACTIONS, BRIEFING_NETWORK_CHECK, build_scheduled_wake_message
from app.cowork_catalog import BUILTINS, SKILL_LABELS, STUDY_ONLY_TOOLS, SUBAGENT_POOL, WORKSPACE_ROLES
from app.storage import Store

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / 'cowork-skills/morning-briefing/assets/video.html'
TOOLS = {'ffmpeg': 'ffmpeg', 'ffprobe': 'ffprobe', 'browser': 'chrome'}


class CoworkBriefingTests(unittest.TestCase):
    def setUp(self):
        self.application = QCoreApplication.instance() or QCoreApplication([])
        directory = tempfile.TemporaryDirectory(prefix='umeko-cowork-briefing-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        agent = self.root / 'agent'
        environment = patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.root), 'PI_CODING_AGENT_DIR': str(agent),
                                               'PI_OFFLINE': '1', 'UMEKO_LANGUAGE': 'zh'})
        environment.start()
        self.addCleanup(environment.stop)
        store = Store()
        store.data['agent']['agentDir'] = str(agent)
        store.data['desktop']['coworkEnabled'] = True
        store.data['ui']['language'] = 'zh'
        store.save()
        self.backend = Controller(ROOT)
        self.addCleanup(self.backend.close)
        self.cowork = self.backend.cowork

    def test_video_uses_the_selected_local_voice_for_this_edition(self):
        backend = self.backend
        record = backend._view
        record.cowork = 'briefing'
        record.workspace = str(self.root)
        self.cowork.profiles['briefing'] = self.cowork._instance('briefing', 'briefing', ('早报', 'Briefing'), record.workspace)
        self.cowork._open_role = 'briefing'
        backend.store.data['selectedModel'] = 'fixture-model'
        voices = [{'id': 'narrator_female', 'name': 'Female narrator'}, {'id': 'narrator_male', 'name': 'Male narrator'}]
        backend.store.data['providers'].append({
            'id': 'fixture-tts', 'name': 'Haidass Qwen3-TTS', 'api': 'plugin', 'localCapability': 'speech-qwen3',
            'pluginId': 'haidass-qwen3-tts', 'generationModelLists': {'speech': ['qwen3-tts-0.6b-base']},
            'speechVoices': {'qwen3-tts-0.6b-base': voices},
        })
        study = self.cowork.study
        choice = next(row for row in study.briefingVideoOptions()['voices'] if row['id'] == 'narrator_male')
        preferences = dict(backend.store.data['multimodal']['speech'])

        def render(script, destination, workspace, synthesize, cancelled, *,
                   max_seconds, language, prepare, template, progress, voice_key, broadcast):
            self.assertIsNone(broadcast)
            self.assertEqual(voice_key, choice['key'])
            self.assertEqual(language, 'ja')
            self.assertEqual(template, TEMPLATE)
            package, tools = prepare()
            self.assertEqual(package['launcher'], 'managed-launcher')
            self.assertEqual(tools, TOOLS)
            self.assertEqual(script.name, 'video-script.json')
            self.assertTrue(script.is_relative_to(workspace / '.requests'))
            self.assertEqual(destination.parent, workspace / 'output')
            self.assertEqual(destination.suffix, '.mp4')
            self.assertEqual(max_seconds, 60)
            self.assertEqual(synthesize('本日のニュースです。'), b'audio')
            destination.write_bytes(b'video')
            return {'path': str(destination), 'verifiedTracks': ['audio', 'video']}

        paths = dict(launcher='managed-launcher', skill='skill', cliSkill='cli', registrySkill='registry')
        with patch('app.cowork_study.local_video_tools', return_value=TOOLS), \
             patch('app.cowork_study.hyperframes_supported', return_value=True), \
             patch.object(backend.localCapabilities, 'prepare', return_value={'assets': [{'paths': paths}]}) as prepare, \
             patch.object(backend, '_send', return_value=True) as send, \
             patch.object(backend, '_job') as job, \
             patch.object(study, '_refresh_after_turn') as refresh, \
             patch.object(backend.providerPlugins, 'generate', return_value=[{'data': b'audio'}]) as speech, \
             patch('app.cowork_study.render_video', side_effect=render):
            self.assertFalse(study.generate('video_briefing', {}))
            send.assert_not_called()
            self.assertTrue(study.generate('video_briefing', {
                'briefingVideoVoice': choice['key'], 'language': 'ja', 'length': 'brief',
            }))
            self.assertIn('视频早报', send.call_args.args[0])
            request = next(self.root.rglob('早报制作要求.md')).read_text(encoding='utf-8')
            self.assertLess(request.index(BRIEFING_NETWORK_CHECK), request.index('`subagent`'))
            self.assertIn('video-script.json', request)
            self.assertIn('"spoken"', request)
            self.assertNotIn('Each caption is read verbatim', request)
            self.assertIn('.mp4', request)
            self.assertIn('language `ja`', request)
            self.assertIn('30–60 seconds', request)
            self.assertIn('HyperFrames', request)
            self.assertIn('"url":"verified original article URL"', request)
            self.assertIn('Choose whether music suits this edition', request)
            self.assertLess(request.index('enrich-images --input'), request.index("video.mjs' render"))
            request_id = next(self.root.rglob('早报制作要求.md')).parent.name
            self.assertIn('morning-briefing', send.call_args.args[0])
            self.assertLess(request.index(f"video.mjs' prepare {request_id}"), request.index(f"video.mjs' render {request_id}"))
            self.assertNotIn('render_html.py', request)
            self.assertNotIn('submit_to_chatbox', request)
            self.assertFalse(study.renderingBriefingVideo)

            def video_jobs():
                return [call.args for call in job.call_args_list if call.args[0].startswith('briefing-video:')]

            self.assertFalse(video_jobs())

            session = study.briefing_session(record)

            def command(action='render', scope=session):
                process = QProcess()
                environment = QProcessEnvironment.systemEnvironment()
                environment.insert('UMEKO_BRIEFING_SESSION', scope)
                process.setProcessEnvironment(environment)
                process.start('node', [str(TEMPLATE.parents[1] / 'scripts/video.mjs'), action, request_id])
                self.assertTrue(process.waitForStarted(), process.errorString())
                for _ in range(500):
                    QTest.qWait(10)
                    if study.renderingBriefingVideo or process.state() == QProcess.NotRunning:
                        break
                return process

            def result(process, code=0):
                for _ in range(500):
                    QTest.qWait(10)
                    if process.state() == QProcess.NotRunning:
                        break
                self.assertEqual(process.state(), QProcess.NotRunning)
                self.assertEqual(process.exitCode(), code, bytes(process.readAllStandardError()))
                lines = bytes(process.readAllStandardOutput()).splitlines()
                return json.loads(lines[-1]) if lines else None

            self.assertIsNone(result(command('prepare', '0' * 24), 1))
            self.assertFalse(video_jobs())
            with patch('app.cowork_study.encoder_versions', return_value={'ffmpeg': '9.1', 'ffprobe': '9.1'}) as check:
                deployment = command('prepare')
                self.assertTrue(study.renderingBriefingVideo)
                self.assertEqual(result(command(), 1)['status'], 'failed')
                name, deploy = video_jobs()[-1]
                study._on_briefing_video(name, {'ok': True, 'value': deploy()})
                check.assert_called_once()
                ready = result(deployment)
                self.assertEqual(ready['status'], 'ready')
                self.assertEqual(ready['versions']['ffprobe'], '9.1')
                self.assertFalse(study.renderingBriefingVideo)
                self.assertTrue(study.generating)
                speech.assert_not_called()
                refresh.assert_not_called()
                prepare.reset_mock()
            first = command()
            self.assertTrue(study.renderingBriefingVideo)
            study._on_briefing_video(video_jobs()[-1][0], {'ok': False, 'value': 'Invalid caption'})
            failure = result(first, 1)
            self.assertEqual(failure['status'], 'failed')
            self.assertEqual(failure['message'], 'Invalid caption')
            corrected = command()
            self.assertTrue(study.renderingBriefingVideo)
            prepare.assert_not_called()
            name, work = video_jobs()[-1]
            # A command timeout kills the observer. The worker and task survive a turn boundary.
            corrected.kill()
            corrected.waitForFinished(3000)
            QTest.qWait(50)
            study._on_agent_event(record, {'type': 'done', 'action': 'prompt'})
            self.assertTrue(study.renderingBriefingVideo)
            self.assertFalse(study._video_runs['briefing']['cancelled'].is_set())
            self.assertEqual(result(command('status'))['status'], 'rendering')
            corrected = command('resume')
            QTest.qWait(250)
            self.assertEqual(len(video_jobs()), 3)
            destination = work()
            prepare.assert_called_once()
            self.assertEqual(prepare.call_args.args, ('hyperframes',))
            speech.assert_called_once_with('fixture-tts', 'speech', 'qwen3-tts-0.6b-base', '本日のニュースです。',
                                           {'voice': 'narrator_male', 'format': 'wav', 'language': 'japanese'})
            study._on_briefing_video(name, {'ok': True, 'value': destination})
            self.assertFalse(study.renderingBriefingVideo)
            outcome = result(corrected)
            self.assertEqual(outcome['status'], 'completed')
            self.assertEqual(outcome['path'], destination['path'])
            self.assertEqual(result(command()), outcome)
            self.assertEqual(len(video_jobs()), 3)
            self.assertEqual(result(command('status')), outcome)
            self.assertEqual(refresh.call_count, 2)
        self.assertEqual(backend.store.data['multimodal']['speech'], preferences)

    def test_missing_ffprobe_prepares_the_pair_before_narration_and_reports_progress(self):
        study = self.cowork.study
        phases = []
        cancel = Event()
        pair = {'ffmpeg': 'managed/ffmpeg.exe', 'ffprobe': 'managed/ffprobe.exe'}

        def prepare(identifier, **kwargs):
            self.assertIs(kwargs['cancel'], cancel)
            if identifier == 'ffmpeg':
                kwargs['report']({'ffmpeg': {'bytes': 10, 'total': 40}})
                return {'assets': [{'paths': pair}]}
            self.assertEqual(identifier, 'hyperframes')
            return {'assets': [{'paths': dict(launcher='launcher', skill='skill', cliSkill='cli', registrySkill='reg')}]}

        with patch('app.cowork_study.local_video_tools', return_value={**TOOLS, 'ffprobe': None}), \
             patch.object(self.backend.localCapabilities, 'prepare', side_effect=prepare) as fetch:
            self.assertFalse(study.briefingVideoOptions()['hasEncoder'])
            package, tools = study._ensure_video_runtime(cancel, phases.append)
            self.assertEqual(package['launcher'], 'launcher')
            self.assertEqual(tools, {**pair, 'browser': 'chrome'})
            self.assertEqual([call.args[0] for call in fetch.call_args_list], ['ffmpeg', 'hyperframes'])
            self.assertEqual(phases, ['ffmpeg:0', 'ffmpeg:25', 'prepare'])

    def test_managed_encoder_is_available_to_hyperframes_without_changing_system_path(self):
        folder = self.root / 'video tools'
        folder.mkdir()
        paths = {name: str(folder / (name + '.exe')) for name in ('ffmpeg', 'ffprobe')}
        for path in paths.values():
            Path(path).touch()
        with patch('app.briefing_video.shutil.which', return_value=None):
            tools = local_video_tools(paths)
        self.assertEqual(tools['ffmpeg'], paths['ffmpeg'])
        tools['browser'] = 'chrome'
        existing = os.environ.get('PATH')
        probe = b'{"streams":[{"codec_type":"video","duration":"2"},{"codec_type":"audio","duration":"2"}]}'
        with patch('app.briefing_video.node_environment', return_value={'PATH': 'original'}), \
             patch('app.briefing_video.node_executable', return_value='node'), \
             patch('app.briefing_video._run', side_effect=[b'', probe]) as run:
            _render_project(self.root, {'launcher': 'launcher', 'cacheDir': 'cache'}, tools, 2, Event())
        self.assertEqual(run.call_args_list[0].kwargs['env']['PATH'], str(folder) + os.pathsep + 'original')
        self.assertEqual(run.call_args_list[1].args[0][0], paths['ffprobe'])
        self.assertEqual(os.environ.get('PATH'), existing)

    def test_chat_video_creation_resume_after_restart_and_explicit_cancellation(self):
        study = self.cowork.study
        record = self.backend._view
        record.cowork = 'briefing'
        record.workspace = str(self.root)
        self.cowork.profiles['briefing'] = self.cowork._instance('briefing', 'briefing', ('早报', 'Briefing'), str(self.root))
        self.cowork._open_role = 'briefing'
        voice = {'key': 'test-local', 'id': 'female', 'capability': 'speech'}

        def command(action, **fields):
            return study._video_command(record, {'action': action, **fields})

        with patch('app.cowork_study.hyperframes_supported', return_value=True), \
             patch('app.cowork_study.narrators', return_value=[voice]), patch.object(self.backend, '_job') as job:
            created = command('create', language='zh', length='detailed')
            self.assertEqual(created['maxSeconds'], 240)
            key = created['requestId']
            self.assertEqual(command('status')['requestId'], key)
            script = Path(created['script'])
            script.write_text('{"segments":[]}')
            self.assertFalse(job.called)
            self.assertEqual(command('render', id=key)['status'], 'rendering')
            self.assertEqual(command('render', id=key)['status'], 'rendering')
            self.assertEqual(job.call_count, 1)
            study._video_runs.clear()  # lost active worker on desktop restart
            self.assertEqual(command('status')['status'], 'interrupted')
            self.assertEqual(command('resume', id=key)['status'], 'rendering')
            self.assertEqual(job.call_count, 2)
            study.cancelBriefingVideo()
            self.assertTrue(study._video_runs['briefing']['cancelled'].is_set())
            self.assertEqual(command('status')['status'], 'stopping')
            study._on_briefing_video(job.call_args.args[0], {'ok': False, 'value': 'Interrupted'})
            self.assertFalse(study.renderingBriefingVideo)
            self.assertEqual(command('status', id=key)['status'], 'cancelled')
            self.assertEqual(job.call_count, 2)
            self.assertEqual(command('resume', id=key)['status'], 'rendering')
            self.assertFalse(study._video_runs['briefing']['cancelled'].is_set())
            self.assertEqual(command('cancel', id=key)['status'], 'stopping')
            self.assertEqual(command('render', id=key)['status'], 'stopping')
            self.assertEqual(job.call_count, 3)
            study._on_briefing_video(job.call_args.args[0], {'ok': False, 'value': 'Interrupted'})
            self.assertEqual(command('render', id=key)['status'], 'rendering')
            self.assertEqual(command('resume', id=key)['status'], 'rendering')
            self.assertEqual(job.call_count, 4)
            self.assertEqual(script.read_text(), '{"segments":[]}')

    def test_adopt_legacy_script_and_reject_foreign_or_redirected_metadata(self):
        request = 'b' * 32
        directory = self.root / '.requests' / request
        directory.mkdir(parents=True)
        (directory / 'video-script.json').write_text('{}')
        task = VideoTask.create(self.root, 'owner', 'voice', 'zh', 'standard', request=request, adopt=True)
        self.assertEqual(task.script.read_text(), '{}')
        self.assertEqual(VideoTask.load(self.root, 'owner', None).id, request)
        with self.assertRaises(ValueError):
            VideoTask.load(self.root, 'other', request)
        with self.assertRaises(ValueError):
            VideoTask.load(self.root, 'owner', '../other')
        with self.assertRaises(ValueError):
            VideoTask.create(self.root, 'owner', 'voice', 'zh', 'standard', request=request, adopt=True)
        manifest = directory / 'video-task.json'
        manifest.write_text(json.dumps({**json.loads(manifest.read_text()), 'output': '../escaped.mp4'}))
        with self.assertRaises(ValueError):
            VideoTask.load(self.root, 'owner', request)

    def test_video_duration_error_identifies_segment_then_accepts_revised_script(self):
        (self.root / 'output').mkdir()
        destination = self.root / 'output' / 'briefing.mp4'
        script = self.root / 'video-script.json'
        script.write_text(json.dumps({'segments': [
            {'headline': 'Headline one', 'caption': 'First sentence.'},
            {'headline': 'Headline two', 'caption': 'Second sentence.'},
        ]}), encoding='utf-8')

        def run(args, directory, _cancelled, _timeout, *, env=None):
            if args[0] == 'ffmpeg':
                return b'\0' * (35 * SAMPLE_RATE * 2)
            if args[0] == 'ffprobe':
                return b'{"streams":[{"codec_type":"video","duration":"35"},{"codec_type":"audio","duration":"35"}]}'
            self.assertEqual(args[:3], ['node', str(launcher), 'render'])
            self.assertEqual(env['HYPERFRAMES_OFFLINE_CACHE_DIR'], str(self.root / 'cache'))
            self.assertEqual(env['HYPERFRAMES_BROWSER_PATH'], 'chrome')
            self.assertEqual(env['HYPERFRAMES_NO_TELEMETRY'], '1')
            with wave.open(str(directory / 'assets/narration.wav')) as audio:
                self.assertEqual(audio.getnframes(), 35 * SAMPLE_RATE)
            page = (directory / 'index.html').read_text(encoding='utf-8')
            self.assertIn('data-duration="35.00"', page)
            self.assertIn('First sentence.', page)
            self.assertNotIn('Second sentence.', page)
            self.assertIn('assets/narration.wav', page)
            (directory / 'briefing.mp4').write_bytes(b'test video')

        launcher = self.root / 'scripts/plugin-cli.mjs'
        (self.root / 'vendor').mkdir()
        (self.root / 'vendor/gsap.min.js').write_bytes(b'gsap')
        phases = []
        speech = Mock(return_value=b'audio')
        with patch('app.briefing_video._run', side_effect=run), patch('app.briefing_video.node_executable', return_value='node'), \
             patch('app.briefing_video.node_environment', return_value={}):
            def render():
                return render_video(script, destination, self.root, speech, Event(), voice_key='narrator',
                                    max_seconds=60, language='en', template=TEMPLATE, progress=phases.append,
                                    prepare=lambda: ({'launcher': str(launcher), 'cacheDir': str(self.root / 'cache')}, TOOLS))
            with self.assertRaisesRegex(ValueError, 'Segment 2.*70.0s.*60s'):
                render()
            self.assertFalse(destination.exists())
            script.write_text(json.dumps({'segments': [{'headline': 'Headline one', 'caption': 'First sentence.'}]}))
            phases.clear()
            result = render()
            self.assertEqual(result['durationSeconds'], 35)
            self.assertEqual(result['verifiedTracks'], ['video', 'audio'])
            self.assertEqual(phases, ['prepare', 'speech', 'render'])
            self.assertEqual(destination.read_bytes(), b'test video')
            self.assertEqual(speech.call_count, 2, 'Retry should reuse the unchanged first segment')
            self.assertFalse((self.root / '.narration').exists())
            self.assertEqual(list((self.root / 'cache').glob('briefing-*')), [])

    def test_interrupted_narration_reuses_only_matching_voice_and_caption(self):
        from app.briefing_video import _narration_block
        cache = self.root / '.narration'
        cache.mkdir()
        speech = Mock(return_value=b'audio')
        def block(index, text, voice='A'):
            return _narration_block(self.root, TOOLS, speech, text, index, Event(), cache, (voice, 'zh'))

        with patch('app.briefing_video._run', return_value=b'pcm!'):
            block(1, 'one')
            block(2, 'two')
            speech.reset_mock()
            self.assertEqual(block(1, 'one'), b'pcm!')
            block(2, 'updated')
            speech.assert_called_once_with('updated')
            block(1, 'one', 'B')
            self.assertEqual(speech.call_count, 2)

    def test_video_rejects_a_silent_export(self):
        package = {'launcher': 'launcher', 'cacheDir': str(self.root)}
        with patch('app.briefing_video.node_executable', return_value='node'), \
             patch('app.briefing_video.node_environment', return_value={}), \
             patch('app.briefing_video._run', side_effect=[b'', b'{"streams":[{"codec_type":"video","duration":"8"}]}']):
            with self.assertRaisesRegex(ValueError, 'audio'):
                _render_project(self.root, package, TOOLS, 8, Event())

    def test_music_is_local_optional_and_does_not_replace_the_narration_on_failure(self):
        stage = self.root / 'stage'
        (stage / 'assets').mkdir(parents=True)
        narration = stage / 'assets/narration.wav'
        narration.write_bytes(b'original')
        (self.root / 'briefing_media').mkdir()
        (self.root / 'outside.wav').write_bytes(b'outside')
        (self.root / 'briefing_media/invalid.mp3').write_bytes(b'invalid')
        stop = Event()
        with patch('app.briefing_video._run', side_effect=ValueError('decode failed')) as run:
            for path in ('https://example.org/a.mp3', '../outside.wav', 'briefing_media/../outside.wav',
                         'briefing_media/absent.wav', str(self.root / 'outside.wav')):
                self.assertEqual(_mix_music(stage, self.root, {'path': path}, 'ffmpeg', 5, stop)['status'], 'skipped')
            run.assert_not_called()
            self.assertEqual(_mix_music(stage, self.root, 'briefing_media/invalid.mp3', 'ffmpeg', 5, stop)['status'], 'skipped')
            run.side_effect = InterruptedError('Cancelled')
            with self.assertRaises(InterruptedError):
                _mix_music(stage, self.root, 'briefing_media/invalid.mp3', 'ffmpeg', 5, stop)
        self.assertEqual(narration.read_bytes(), b'original')

    def test_music_uses_the_selected_file_and_the_narration_clock(self):
        stage = self.root / 'stage'
        (stage / 'assets').mkdir(parents=True)
        (self.root / 'briefing_media').mkdir()
        path = 'briefing_media/本期选曲.ogg'
        (self.root / path).write_bytes(b'input')
        script = self.root / 'video-script.json'
        script.write_text(json.dumps({'music': {'path': path, 'source': 'https://example.org/source'},
                                      'segments': [{'headline': 'One', 'caption': 'Hello.'}]}), encoding='utf8')
        _, music = read_script(script)

        def mix(args, directory, cancel, timeout):
            self.assertEqual((directory / 'music.audio').read_bytes(), b'input')
            self.assertNotIn('https:', ' '.join(args))
            self.assertIn('sidechaincompress', args[args.index('-filter_complex') + 1])
            self.assertEqual(args[args.index('-t') + 1], '3.04')
            with wave.open(str(directory / 'mixed.wav'), 'wb') as audio:
                audio.setparams((2, 2, 48000, 0, 'NONE', ''))
                audio.writeframes(bytes(4 * round(3.04 * 48000)))

        with patch('app.briefing_video._run', side_effect=mix):
            report = _mix_music(stage, self.root, music, 'ffmpeg', 3.04, Event())
        self.assertEqual(report, {'status': 'mixed', 'file': '本期选曲.ogg'})
        with wave.open(str(stage / 'assets/narration.wav'), 'rb') as track:
            self.assertEqual(track.getnframes() / track.getframerate(), 3.04)

    def test_video_escapes_source_text_and_uses_frame_aligned_local_media(self):
        from PySide6.QtGui import QImage
        (self.root / 'vendor').mkdir()
        (self.root / 'vendor/gsap.min.js').write_bytes(b'gsap')
        (self.root / 'assets').mkdir()
        (self.root / 'briefing_media').mkdir()
        image = QImage(40, 20, QImage.Format_RGB32)
        image.fill(0)
        self.assertTrue(image.save(str(self.root / 'briefing_media/news.png')))
        self.assertTrue(image.save(str(self.root / 'private.png')))
        script = self.root / 'video-script.json'
        script.write_text(json.dumps({'segments': [
            {'headline': '<script>invalid()</script>', 'caption': 'Cats & dogs', 'spoken': 'Voice only',
             'image': 'briefing_media/news.png',
             'focus': '<script>focus()</script>', 'url': 'https://www.example.org/secret?token=no'},
            {'headline': 'Next', 'caption': 'Another sentence', 'images': ['briefing_media/../private.png',
             'https://example.org/external.jpg']},
        ]}), encoding='utf-8')
        rows, music = read_script(script)
        self.assertIsNone(music)
        scenes = list(zip(rows, [26, 50]))
        duration, stats = _write_project(self.root, TEMPLATE, self.root, scenes, 'en', self.root / 'scripts/plugin-cli.mjs')
        self.assertEqual(duration, 3.04)
        self.assertEqual(stats, {'illustratedSegments': 1, 'uniqueImages': 1, 'missingSegments': [2]})
        page = (self.root / 'index.html').read_text(encoding='utf-8')
        self.assertIn('&lt;script&gt;invalid()&lt;/script&gt;', page)
        self.assertIn('&lt;script&gt;focus()&lt;/script&gt;', page)
        self.assertIn('example.org', page)
        self.assertNotIn('token=no', page)
        self.assertNotIn('external.jpg', page)
        self.assertIn('clip graphic', page)
        self.assertIn('Cats &amp; dogs', page)
        self.assertNotIn('Voice only', page)
        self.assertIn('data-start="1.04" data-duration="2.00"', page)
        self.assertIn('src="assets/1.png"', page)
        self.assertNotIn('assets/2.png', page)
        self.assertNotIn('private.png', page)

    def test_cancelled_or_invalid_script_does_not_download_the_renderer(self):
        destination = self.root / 'output/briefing.mp4'
        script = self.root / 'video-script.json'
        stop = Event()
        for segments in ([], [{'headline': 'Title', 'caption': 'Hello'}]):
            if segments:
                stop.set()
            script.write_text(json.dumps({'segments': segments}), encoding='utf-8')
            with self.assertRaises(InterruptedError if segments else ValueError):
                render_video(script, destination, self.root, None, stop, max_seconds=60, language='en',
                             template=TEMPLATE, progress=None, prepare=lambda: self.fail('Unexpected install'))
            self.assertFalse(destination.exists())

    def test_skill_enriches_video_sources_and_reports_missing_or_duplicate_images(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import runpy
        from types import SimpleNamespace
        from PySide6.QtGui import QImage

        script = self.root / '.requests' / 'edition' / 'video-script.json'
        script.parent.mkdir(parents=True)
        rows = [{'url': 'https://example.org/article'}, {'imageUrl': 'https://example.org/photo.png'},
                {'imageUrl': 'https://example.org/notice'}, {'url': 'https://example.org/offline'},
                {'image': 'briefing_media/kept.png'}, {'image': '../private.png'}]
        script.write_text(json.dumps({'segments': rows}), encoding='utf8')
        folder = self.root / 'briefing_media'
        folder.mkdir()
        image = QImage(400, 250, QImage.Format_RGB32)
        image.fill(0xff0000)
        self.assertTrue(image.save(str(folder / 'kept.png')))
        png = (folder / 'kept.png').read_bytes()

        def get(url, **kwargs):
            if url.endswith('offline'):
                raise TimeoutError('Gateway timeout')
            if url.endswith('article'):
                return b'<meta property="og:image" content="/photo.png">', url, 200
            if url.endswith('notice'):
                return b'<html>blocked</html>' * 30, url, 200
            return png, url, 200

        enrich = runpy.run_path(str(TEMPLATE.parents[1] / 'scripts/fetch_briefing.py'))['cmd_enrich_images']
        output = StringIO()
        with patch.dict(enrich.__globals__, http_get=get), redirect_stdout(output):
            self.assertEqual(enrich(SimpleNamespace(input=script, output='', assets_dir='', timeout=2, force=False)), 0)
        self.assertEqual(json.loads(output.getvalue()), {'status': 'ok', 'total': 6, 'illustrated': 3,
                         'uniqueImages': 2, 'missingSegments': [3, 4, 6], 'repeatedSegments': [2]})
        saved = json.loads(script.read_text(encoding='utf8'))['segments']
        self.assertEqual(saved[0]['image'], saved[1]['image'])
        self.assertEqual(saved[4]['image'], rows[4]['image'])
        self.assertTrue(saved[0]['image'].startswith('briefing_media/video-'))
        self.assertEqual((self.root / saved[0]['image']).read_bytes(), png)
        self.assertEqual(len(list(folder.iterdir())), 2)

    def test_long_segments_switch_images_and_captions_without_changing_text(self):
        from PySide6.QtGui import QImage
        (self.root / 'vendor').mkdir()
        (self.root / 'vendor/gsap.min.js').write_bytes(b'gsap')
        (self.root / 'assets').mkdir()
        (self.root / 'briefing_media').mkdir()
        photos = []
        for i in range(4):
            image = QImage(160, 90, QImage.Format_RGB32)
            image.fill(0xff0000 + i)
            photos.append(f'briefing_media/{i}.png')
            self.assertTrue(image.save(str(self.root / photos[-1])))
        text = '一条测试新闻的前半句，后半句介绍一组数据和一条需要完整展示的重要结论。'
        self.assertEqual(''.join(_captions(text, 150)), text)
        script = self.root / 'video-script.json'
        script.write_text(json.dumps({'segments': [{'headline': 'Data', 'caption': text, 'fit': 'contain',
                                                    'image': photos[0], 'images': photos}]}), encoding='utf8')
        rows, _ = read_script(script)
        row = rows[0]
        self.assertEqual(row.images, tuple(photos[:3]))
        _, stats = _write_project(self.root, TEMPLATE, self.root, [(row, 150)], 'zh', self.root / 'scripts/plugin-cli.mjs')
        self.assertEqual(stats['uniqueImages'], 3)
        page = (self.root / 'index.html').read_text(encoding='utf8')
        self.assertEqual(page.count('class="shot framed"'), 3)
        self.assertGreater(page.count('<p>'), 1)
        self.assertNotIn('assets/4.png', page)

    def runtime_for(self, role):
        record = self.backend._view
        record.cowork = role
        record.workspace = str(self.root)
        if role:
            self.cowork.profiles[role] = self.cowork._instance(role, role, (role, role), record.workspace)
        try:
            return self.cowork.runtime_config(record, self.backend.store.data['agent'])
        finally:
            record.cowork = ''

    def test_briefing_recipe_workspace_and_capabilities(self):
        self.assertEqual(BUILTINS[-1]['id'], 'briefing')
        self.assertIn('briefing', self.cowork.defaults)
        self.assertIn('briefing', WORKSPACE_ROLES)
        self.assertEqual(SKILL_LABELS['morning-briefing'], ('每日早报', 'Morning briefing', 'Umeko Desktop'))

        briefing = self.cowork.typeDetails('briefing')
        self.assertEqual(briefing['tone'], 'amber')
        self.assertEqual(briefing['context'], 'files')
        self.assertTrue((ROOT / 'app/icons' / (briefing['icon'] + '.svg')).is_file())
        self.assertFalse(set(briefing['tools']) & STUDY_ONLY_TOOLS)
        for tool in ('read', 'write', 'edit', 'find', 'grep', 'ls', 'bash', 'powershell',
                     'web_search', 'web_fetch', 'web_tools_config', 'submit_to_chatbox', 'scheduled_task'):
            self.assertIn(tool, briefing['tools'])
        for skill in ('morning-briefing', 'study-buddy-research', 'evidence-citations'):
            self.assertIn(skill, briefing['skills'])

        config = self.runtime_for('briefing')
        runtime = config['cowork']
        folder = self.root / runtime['artifactFolder']
        self.assertEqual(folder.parent, self.root)
        self.assertTrue((folder / 'reference').is_dir() and (folder / 'output').is_dir())
        self.assertIn(json.dumps(str(folder / 'output'), ensure_ascii=False), config['agent']['instructions'])
        self.assertFalse(runtime['studyScope'] or runtime['studyReferenceDir'] or runtime['fullTools'])
        self.assertRegex(runtime['briefingSession'], '^[0-9a-f]{24}$')
        for name in ('prepare_briefing_video', 'render_briefing_video'):
            self.assertNotIn(name, runtime['allowedTools'])
            self.assertTrue(all(name not in row['tools'] for row in runtime['subagents']))
        self.assertFalse(set(runtime['allowedTools']) & STUDY_ONLY_TOOLS)
        skill_paths = runtime['skillPaths']
        expected_skill = ROOT / 'cowork-skills/morning-briefing/SKILL.md'
        self.assertTrue(expected_skill.is_file())
        self.assertIn(str(expected_skill), skill_paths)
        self.assertIn(str(ROOT / 'cowork-skills/study-buddy-research/SKILL.md'), skill_paths)

    def test_network_checks_follow_briefing_researchers_and_existing_profiles(self):
        role = self.cowork.categories['briefing']
        original = 'Custom edition. Dispatch researchers immediately.'
        role['prompt'] = original
        config = self.runtime_for('briefing')
        self.assertEqual(config['cowork']['briefingWebAgents'], ['researcher'])
        self.assertTrue(config['cowork']['briefing'])
        self.assertFalse(self.runtime_for('study')['cowork']['briefing'])
        self.assertIn(BRIEFING_NETWORK_CHECK, config['agent']['instructions'])
        self.assertEqual(role['prompt'], original)
        role['subagents'][0]['enabled'] = False
        self.assertEqual(self.runtime_for('briefing')['cowork']['briefingWebAgents'], [])
        self.assertFalse(self.runtime_for('study')['cowork']['briefingWebAgents'])
        for kind in BRIEFING_ACTIONS:
            for language in ('zh', 'en'):
                wake = build_scheduled_wake_message(self.root, ROOT, kind, language)
                self.assertLess(wake.index('web_search'), wake.index('web_fetch'))
                self.assertLess(wake.index('web_fetch'), wake.index('researcher'))
                self.assertIn('web_tools_config', wake)
                self.assertIn('curl.exe', wake)

    def test_only_briefing_researcher_gets_native_shell_fallback(self):
        shells = {'bash', 'powershell'}
        for role in ('briefing', 'study', 'office', 'ocr'):
            for child in self.runtime_for(role)['cowork']['subagents']:
                if role == 'briefing' and child['id'] == 'researcher':
                    self.assertTrue(shells <= set(child['tools']))
                    self.assertIn('curl.exe', child['prompt'])
                else:
                    self.assertFalse(shells.intersection(child['tools']))
        self.backend._view.blocked_tools = ['powershell']
        children = self.runtime_for('briefing')['cowork']['subagents']
        self.assertNotIn('powershell', next(c for c in children if c['id'] == 'researcher')['tools'])

    def test_saved_briefing_upgrades_stock_tools_once_and_keeps_user_choices(self):
        c = self.cowork
        legacy = next(row for row in SUBAGENT_POOL if row['id'] == 'researcher')
        role = c.typeDetails('briefing')
        role['subagents'] = [{**c.defaultSubagents('study')[0], 'model': 'user-model'}]
        self.assertEqual(role['subagents'][0]['id'], 'researcher')
        role['prompt'] = 'My instructions. Verify web_search and web_fetch yourself before calling subagent. Once verified, proceed.'
        c.root.mkdir(parents=True, exist_ok=True)
        def load_old():
            c.registry.write_text(json.dumps({'types': [role], 'instances': [], 'publicCapabilities': True}), encoding='utf-8')
            c._load()
            return c.typeDetails('briefing')['subagents'][0]

        child = load_old()
        self.assertEqual(child['model'], 'user-model')
        self.assertIn('curl.exe', child['prompt'])
        self.assertTrue({'bash', 'powershell'} <= set(child['tools']))
        self.assertTrue(c.categories['briefing']['prompt'].startswith('My instructions.'))
        self.assertNotIn('Once verified', c.categories['briefing']['prompt'])
        child.update(tools=legacy['tools'], prompt=legacy['prompt'])
        c._save()
        c._load()
        self.assertEqual(c.typeDetails('briefing')['subagents'][0]['tools'], legacy['tools'])
        role['subagents'][0]['tools'] = ['read', 'web_fetch']
        self.assertEqual(load_old()['tools'], ['read', 'web_fetch'])
        role['subagents'][0].update(tools=legacy['tools'], prompt='Use my sources only.')
        self.assertEqual(load_old()['prompt'], 'Use my sources only.')
        self.assertEqual(c.typeDetails('briefing')['subagents'][0]['tools'], legacy['tools'])

    def test_strict_role_and_coding_isolation(self):
        self.assertFalse((ROOT / 'bundled-skills/morning-briefing').exists())
        bundled_sources = (ROOT / 'bundled-skills/sources.json').read_text(encoding='utf-8')
        self.assertNotIn('morning-briefing', bundled_sources)
        self.assertNotIn('bundled:morning-briefing', self.cowork._bundled_skill_ids)

        # Coding sessions have record.cowork == '' and do not pass through cowork.runtime_config.
        record = self.backend._view
        record.cowork = ''
        self.assertNotIn('morning-briefing', self.backend.store.data['agent'].get('instructions', ''))
        with self.assertRaises(KeyError):
            self.cowork.runtime_config(record, self.backend.store.data['agent'])

        for role in ('study', 'office', 'papers', 'ocr', 'knowledge', 'media', 'data'):
            with self.subTest(role=role):
                details = self.cowork.typeDetails(role)
                self.assertNotIn('morning-briefing', details['skills'])
                self.assertNotIn('morning-briefing', details['prompt'])
                config = self.runtime_for(role)
                self.assertFalse(any('morning-briefing' in path for path in config['cowork']['skillPaths']))
                self.assertNotIn('morning-briefing Skill', config['agent']['instructions'])

    def test_icon_and_qml_metadata(self):
        icon = ROOT / 'app/icons/cowork-briefing.svg'
        self.assertTrue(icon.is_file())
        svg = ET.parse(icon).getroot()
        self.assertEqual(svg.get('viewBox'), '0 0 24 24')
        self.assertEqual(svg.get('stroke-width'), '1.75')
        tint_icon = ROOT / 'app/icons/tint/cowork-briefing.svg'
        self.assertTrue(tint_icon.is_file())
        self.assertIn('fill-opacity="0.16"', tint_icon.read_text(encoding='utf-8'))

        tone_js = (ROOT / 'app/qml/coworkTone.js').read_text(encoding='utf-8')
        match = re.search(r'const illustratedRoles\s*=\s*(\[[^\]]+\])', tone_js)
        self.assertIsNotNone(match)
        self.assertIn('briefing', json.loads(match.group(1)))

        launcher = (ROOT / 'app/qml/CoworkLauncher.qml').read_text(encoding='utf-8')
        self.assertIn('row.id === "briefing"', launcher)
        for keyword in ('早报', '新闻', '资讯', 'morning', 'news', 'trendradar'):
            self.assertIn(keyword, launcher)

    def test_briefing_scripts_source_crud_and_html_safety(self):
        import subprocess
        import sys
        scripts = ROOT / 'cowork-skills/morning-briefing/scripts'
        fetch_py = scripts / 'fetch_briefing.py'
        render_py = scripts / 'render_html.py'
        self.assertTrue(fetch_py.is_file() and render_py.is_file())

        cfg = self.root / 'sources.json'
        res = subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'init'],
                             capture_output=True, text=True, check=True)
        self.assertIn('initialized', res.stdout)
        data = json.loads(cfg.read_text(encoding='utf-8'))
        enabled_ids = {s['id'] for s in data['sources'] if s.get('enabled')}
        self.assertIn('umeko-updates', enabled_ids)
        self.assertIn('ai-hn', enabled_ids)

        # Toggle preset and add custom source
        subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'toggle', '--enable', 'zh-36kr'],
                       capture_output=True, text=True, check=True)
        subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'add-source',
                        '--id', 'my-rss', '--name', 'My Blog', '--kind', 'rss',
                        '--url', 'https://example.com/feed.xml', '--category', 'custom'],
                       capture_output=True, text=True, check=True)
        bad = subprocess.run([sys.executable, str(fetch_py), '--config', str(cfg), 'add-source',
                              '--id', 'bad-src', '--name', 'Bad', '--kind', 'rss',
                              '--url', 'file:///etc/passwd'],
                             capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

        # Render curated edition with XSS & unsafe link probes
        edition = {
            'title': 'Umeko 每日早报',
            'subtitle': 'AI 前沿与 Umeko Desktop 更新',
            'date': '2026-12-19',
            'goal': '跟踪 AI Agent 与 Umeko 更新',
            'tldr': ['<script>alert(1)</script>第一条要点', '第二条要点'],
            'umeko_spotlight': {
                'version': 'v0.9.8',
                'summary': '近期更新带来远程引擎与插件体验提升。',
                'highlights': [{'title': '远程项目支持', 'detail': '支持远程文件预览与附件上传', 'url': 'https://github.com/umeiko/umeko-desktop/releases/tag/v0.9.8'}],
            },
            'sections': [{
                'id': 'ai', 'name': 'AI 前沿',
                'items': [
                    {'title': 'Test <img src=x onerror=alert(1)>', 'summary': '摘要内容', 'source': 'HN',
                     'url': 'javascript:alert(1)', 'published_at': '2026-12-19T08:00:00Z', 'heat': 92},
                    {'title': 'Safe item', 'summary': '安全条目', 'source': 'GitHub',
                     'url': 'https://github.com/umeiko/umeko-desktop', 'published_at': '2026-12-19T09:00:00Z', 'heat': 88},
                ],
            }],
            'deep_research': {
                'topic': '桌面 Agent 架构演进',
                'thesis': '按角色隔离的 Coworker 架构避免全局污染。',
                'findings': [{'title': '关键发现', 'detail': '独立角色仅在启用时加载技能。', 'citation': 1}],
                'citations': [{'index': 1, 'title': 'Umeko Docs', 'url': 'https://umeiko.github.io/umeko-desktop/'}],
            },
            'source_status': [{'id': 'umeko-updates', 'name': 'Umeko 官方更新', 'status': 'ok', 'count': 5}],
        }
        ed_path = self.root / 'edition.json'
        out_html = self.root / 'briefing.html'
        ed_path.write_text(json.dumps(edition, ensure_ascii=False), encoding='utf-8')
        subprocess.run([sys.executable, str(render_py), '--input', str(ed_path), '--output', str(out_html)],
                       capture_output=True, text=True, check=True)
        html_text = out_html.read_text(encoding='utf-8')
        self.assertIn('Umeko 每日早报', html_text)
        self.assertIn('v0.9.8', html_text)
        self.assertIn('桌面 Agent 架构演进', html_text)
        self.assertNotIn('<script>alert(1)</script>', html_text)
        self.assertNotIn('<img src=x onerror=alert(1)>', html_text)
        self.assertNotIn('javascript:alert(1)', html_text)
        self.assertNotRegex(html_text, r'<script[^>]+src=')
        self.assertNotRegex(html_text, r'<link[^>]+href=["\']https?://')
        self.assertIn('data-open-story=', html_text)
        self.assertIn('id="readerBackdrop"', html_text)

    def test_bilingual_broadsheet_reader_and_umeko_cap(self):
        import subprocess
        import sys
        render_py = ROOT / 'cowork-skills/morning-briefing/scripts/render_html.py'

        # 1. English edition: zero leaked Chinese chrome, clickable TL;DR, full in-page reader
        en_edition = {
            'lang': 'en',
            'date': '2026-12-19',
            'lead_story': {
                'id': 'lead-en',
                'category': 'ai',
                'title': 'Desktop Agents Embrace Standard MCP Tooling',
                'summary': 'Lightweight local binaries replace monolithic cloud wrappers.',
                'image': str(ROOT / 'cowork-skills/morning-briefing/assets/yanami-mascot.webp'),
                'image_caption': 'Local visual inlined offline.',
                'metrics': [{'value': '17 MB', 'label': 'Binary Size', 'sub': 'Cross-platform'}],
                'chart': {
                    'title': 'Comparison',
                    'bars': [{'label': 'DeskDive', 'value': 3800, 'display': '3.8k', 'highlight': True}],
                },
                'body': [
                    'First full in-page paragraph with detailed context.',
                    'Second full in-page paragraph comparing benchmarks and latency.',
                ],
                'key_points': ['Sub-10 ms capture', 'Pluggable model backends'],
                'why_it_matters': 'Users read the full dispatch without jumping to external tabs.',
                'source_name': 'GitHub Trending',
                'published_at': '2026-12-19T12:00:00Z',
                'url': 'https://github.com/trending',
            },
            'tldr': [{'text': 'Desktop agents standardize on MCP', 'story_id': 'lead-en'}],
            'umeko_updates': [
                {'update_type': 'release', 'version': 'assets-preview', 'prerelease': True, 'title': 'Old preview tag'},
                {'update_type': 'release', 'version': 'v0.9.8', 'prerelease': False, 'title': 'Umeko v0.9.8', 'summary': 'Latest stable release'},
                {'update_type': 'release', 'version': 'v0.9.7', 'prerelease': False, 'title': 'Umeko v0.9.7', 'summary': 'Older release should be omitted'},
                {'update_type': 'release', 'version': 'v0.8.0', 'prerelease': False, 'title': 'Umeko v0.8.0', 'summary': 'Ancient release should be omitted'},
                {'update_type': 'pr', 'title': 'PR #502 Remote file preview', 'summary': 'Inline remote preview'},
                {'update_type': 'pr', 'title': 'PR #501 Remote attachments', 'summary': 'Drag-and-drop uploads'},
                {'update_type': 'pr', 'title': 'PR #499 Should be capped out', 'summary': 'Fourth update omitted'},
            ],
            'sections': [{
                'id': 'ai',
                'name': 'AI Frontiers',
                'items': [{
                    'id': 'ai-1',
                    'title': 'Unified LoRA Adapter for Multi-Effort Coding',
                    'summary': 'Single lightweight adapter spans low to high reasoning budgets.',
                    'body': ['Full English article body rendered directly in-page.'],
                    'source_name': 'Hugging Face',
                    'published_at': '2026-12-19T08:00:00Z',
                    'url': 'https://huggingface.co/blog',
                }],
            }],
        }
        en_in = self.root / 'en_edition.json'
        en_out = self.root / 'en_briefing.html'
        en_in.write_text(json.dumps(en_edition), encoding='utf-8')
        subprocess.run([sys.executable, str(render_py), '--input', str(en_in), '--output', str(en_out), '--lang', 'en'],
                       capture_output=True, text=True, check=True)
        en_html = en_out.read_text(encoding='utf-8')
        self.assertIn('<html lang="en"', en_html)
        self.assertIn('<span class="brand-umeko">Umeko</span> <span class="brand-daily">DAILY</span>', en_html)
        self.assertIn('In This Edition', en_html)
        self.assertIn('data-set-theme="yanami"', en_html)
        self.assertIn('data-set-theme="dark"', en_html)
        self.assertIn('data:image/webp;base64,', en_html)
        self.assertIn('Local visual inlined offline.', en_html)
        self.assertIn('17 MB', en_html)
        self.assertIn('editorial-chart', en_html)
        self.assertIn('data-open-story="lead-en"', en_html)
        self.assertIn('First full in-page paragraph with detailed context.', en_html)
        self.assertIn('Umeko v0.9.8', en_html)
        self.assertIn('PR #502 Remote file preview', en_html)
        self.assertIn('PR #501 Remote attachments', en_html)
        self.assertNotIn('Old preview tag', en_html)
        self.assertNotIn('Umeko v0.9.7', en_html)
        self.assertNotIn('Umeko v0.8.0', en_html)
        self.assertNotIn('PR #499 Should be capped out', en_html)
        leaked_cjk = re.findall(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]', en_html)
        self.assertEqual(leaked_cjk, [], f'Leaked CJK chars in English HTML: {leaked_cjk[:10]}')

    def test_briefing_studio_sources_and_action_generation(self):
        # Activate a briefing cowork instance and verify built-in sources auto-populate
        record = self.backend._view
        record.cowork = 'briefing'
        record.workspace = str(self.root)
        self.cowork.profiles['briefing'] = self.cowork._instance('briefing', 'briefing', ('每日早报', 'Morning Briefing'), str(self.root))
        self.cowork._open_role = 'briefing'
        study = self.cowork.study
        self.assertEqual(study.workspaceType, 'briefing')

        feeds = study.briefingSources
        self.assertGreaterEqual(len(feeds), 12)
        enabled_ids = {row['id'] for row in feeds if row['enabled']}
        self.assertIn('prompt-ai-china', enabled_ids)
        self.assertIn('umeko-updates', enabled_ids)
        self.assertIn('ai-hn', enabled_ids)

        # Toggle preset source & add/remove one-sentence prompt source (with auto-name) and RSS source
        study.toggleBriefingSource('zh-36kr', True)
        self.assertTrue(next(r for r in study.briefingSources if r['id'] == 'zh-36kr')['enabled'])
        prompt_err = study.addBriefingSource('', 'prompt', '跟踪最近 48 小时 B 站关于本地 AI Agent 的热门实测', '', 'custom')
        self.assertEqual(prompt_err, '')
        prompt_row = next(r for r in study.briefingSources if r['kind'] == 'prompt' and r['custom'])
        self.assertTrue(prompt_row['enabled'] and prompt_row['name'])
        upd_err = study.updateBriefingSource(prompt_row['id'], 'B 站 AI 精选', 'prompt', '重点关注 B 站和小红书关于本地 AI Agent 的最新实测', '', 'ai')
        self.assertEqual(upd_err, '')
        updated_prompt = next(r for r in study.briefingSources if r['id'] == prompt_row['id'])
        self.assertEqual(updated_prompt['name'], 'B 站 AI 精选')
        self.assertIn('小红书', updated_prompt['prompt'])
        err = study.addBriefingSource('Bad Feed', 'rss', 'file:///etc/passwd', '', 'custom')
        self.assertTrue(err)
        ok_err = study.addBriefingSource('My Tech RSS', 'rss', 'https://example.com/rss.xml', '', 'custom')
        self.assertEqual(ok_err, '')
        custom_row = next(r for r in study.briefingSources if r['name'] == 'My Tech RSS')
        self.assertTrue(custom_row['custom'] and custom_row['enabled'])
        study.removeBriefingSource(custom_row['id'])
        self.assertFalse(any(r['id'] == custom_row['id'] for r in study.briefingSources))
        # Deleting a built-in preset permanently removes it and never resurrects it on re-read
        study.removeBriefingSource('zh-36kr')
        self.assertFalse(any(r['id'] == 'zh-36kr' for r in study.briefingSources))
        self.assertFalse(any(r['id'] == 'zh-36kr' for r in study.briefingSources))

        # Trigger explicit studio action (daily_broadsheet) and inspect generated prompt
        self.backend.store.data['selectedModel'] = 'deepseek/deepseek-chat'
        sent = []
        with patch.object(self.backend, '_send', side_effect=lambda text, use_composer=False: (sent.append(text), True)[1]):
            ok = study.generate('daily_broadsheet', {
                'window': 48,
                'density': 'standard',
                'language': 'zh',
                'topic': '重点关注本地 Coding Agent',
                'briefingSourceIds': ['prompt-ai-china', 'umeko-updates', 'ai-hn'],
                'briefingVideoVoice': 'unused-by-the-html-action',
                'sourceIds': [],
                'attachmentUrls': [],
            })
            self.assertTrue(ok)
            self.assertEqual(len(sent), 1)
            self.assertIn('Umeko DAILY', sent[0])
            self.assertIn('重点关注本地 Coding Agent', sent[0])
            req_files = list(self.root.rglob('早报制作要求.md'))
            self.assertTrue(req_files)
            req_text = req_files[0].read_text(encoding='utf-8')
            self.assertIn('enrich-images', req_text)
            self.assertIn('Parallel Subagent Orchestration', req_text)
            self.assertLess(req_text.index(BRIEFING_NETWORK_CHECK), req_text.index('`subagent`'))
            self.assertIn('promptSources', req_text)
            self.assertIn('Umeko DAILY', req_text)
            self.assertNotIn('video-script.json', req_text)
            self.assertNotIn('video.mjs', req_text)
            self.assertNotIn('Choose whether music suits this edition', req_text)
            self.assertIn('render_html.py', req_text)

        # Scheduled tasks widget shortcut + scheduling prompt generation
        plugins = self.backend.desktopPlugins
        with patch.object(plugins, 'enabled', return_value=True), \
             patch.object(plugins, 'openPage', return_value=True) as open_page:
            self.assertTrue(study.openBriefingScheduleWidget())
            open_page.assert_called_once_with('scheduled-tasks')

        with patch.object(plugins, 'enabled', return_value=False), \
             patch.object(study, '_notify') as notify:
            self.assertFalse(study.openBriefingScheduleWidget())
            notify.assert_called_once()

        # Auto-09:30 daily schedule on instance creation + toggle + edit via native scheduled-tasks IPC
        calls = []
        def fake_call_for(identifier, method, raw, **kwargs):
            req_id = f'req-{len(calls) + 1}'
            calls.append((identifier, method, json.loads(raw)))
            return req_id

        with patch.object(plugins, 'enabled', return_value=True), \
             patch.object(plugins, 'synchronize'), \
             patch.object(plugins, 'call_for', side_effect=fake_call_for):
            # Activation auto-registers daily 09:30 enabled schedule
            study._on_instance()
            self.assertEqual(len(calls), 1)
            ident, method, payload = calls[0]
            self.assertEqual((ident, method), ('scheduled-tasks', 'create'))
            self.assertEqual(payload['schedule'], {'frequency': 'daily', 'local_time': '09:30'})
            self.assertTrue(payload['enabled'])
            self.assertEqual(payload['target'], 'main')

            # Plugin response persists task_id and prevents duplicates on re-entry
            study._on_briefing_schedule_response('req-1', {'ok': True, 'result': {'task_id': 't-0930', 'next_label': '2026-12-20 09:30:00 CST'}})
            sched = study.briefingSchedule
            self.assertTrue(sched['enabled'] and sched['initialized'])
            self.assertEqual(sched['local_time'], '09:30')
            self.assertEqual(sched['task_id'], 't-0930')
            study._on_instance()
            self.assertEqual(len(calls), 1)

            # Invalid time rejected
            self.assertFalse(study.scheduleBriefing('daily', '25:99', 'daily_broadsheet'))
            self.assertEqual(len(calls), 1)

            # Toggle OFF disables existing timer
            self.assertTrue(study.toggleBriefingSchedule(False))
            self.assertEqual(calls[-1][1], 'disable')
            self.assertEqual(calls[-1][2], {'task_id': 't-0930'})

            # Edit schedule updates same task_id via save
            self.assertTrue(study.scheduleBriefing('weekdays', '08:30', 'quick_flash'))
            self.assertEqual(calls[-1][1], 'save')
            self.assertEqual(calls[-1][2]['task_id'], 't-0930')
            self.assertEqual(calls[-1][2]['schedule'], {'frequency': 'weekly', 'weekdays': ['mon', 'tue', 'wed', 'thu', 'fri'], 'local_time': '08:30'})

    def test_cowork_instance_session_count_prune_and_draft_discard(self):
        # Creating a Coworker instance immediately materializes a valid persisted Pi v3 session
        self.assertEqual(self.cowork.saveInstance('', 'briefing', '早报有会话', str(self.root)), '')
        by_name = {row['name']: row for row in self.cowork.instances}
        active_id = by_name['早报有会话']['id']
        self.assertEqual(by_name['早报有会话']['sessionCount'], 1)
        created = next(s for s in self.backend._sessions if s.get('cowork') == active_id)
        self.assertEqual(created['title'], '早报有会话')
        jsonl_path = Path(created['file'])
        self.assertTrue(jsonl_path.is_file())
        lines = [json.loads(line) for line in jsonl_path.read_text(encoding='utf-8').splitlines() if line.strip()]
        self.assertEqual(lines[0]['type'], 'session')
        self.assertEqual(lines[0]['version'], 3)
        self.assertEqual(lines[0]['id'], created['id'])
        self.assertEqual(lines[1]['type'], 'session_info')
        self.assertEqual(lines[1]['name'], '早报有会话')
        from app.transcripts import preview
        messages, tree = preview(str(jsonl_path))
        self.assertEqual(messages, [])
        self.assertEqual(tree, [])
        self.assertTrue(any(r['kind'] == 'session' and r['id'] == created['id'] for r in self.cowork.rows))

        # Legacy empty instances (0 sessions) show sessionCount == 0, support draft discard and pruneEmptyInstances
        empty1_id = self.cowork.newRoleId()
        empty2_id = self.cowork.newRoleId()
        self.cowork.profiles[empty1_id] = self.cowork._instance(empty1_id, 'briefing', ('早报空1', '早报空1'), str(self.root))
        self.cowork.profiles[empty2_id] = self.cowork._instance(empty2_id, 'briefing', ('早报空2', '早报空2'), str(self.root))
        self.cowork.refresh_rows()
        by_name = {row['name']: row for row in self.cowork.instances}
        self.assertEqual(by_name['早报空1']['sessionCount'], 0)
        self.assertEqual(by_name['早报空2']['sessionCount'], 0)

        self.cowork.openRole(empty1_id)
        self.cowork.refresh_rows()
        self.assertTrue(any(r['kind'] == 'coworkDraft' and r['id'] == empty1_id for r in self.cowork.rows))
        self.cowork.discardDraft(empty1_id)
        self.assertFalse(any(r['kind'] == 'coworkDraft' and r['id'] == empty1_id for r in self.cowork.rows))

        removed = self.cowork.pruneEmptyInstances()
        self.assertEqual(removed, 2)
        remaining_ids = {row['id'] for row in self.cowork.instances}
        self.assertEqual(remaining_ids, {active_id})

    def test_briefing_artifact_context_menu_hides_add_to_references(self):
        record = self.backend._view
        record.cowork = 'briefing'
        record.workspace = str(self.root)
        self.cowork.profiles['briefing'] = self.cowork._instance('briefing', 'briefing', ('早报', 'Briefing'), record.workspace)
        self.cowork._open_role = 'briefing'
        study = self.cowork.study
        output_dir = Path(study.workspacePath) / 'output'
        output_dir.mkdir(parents=True, exist_ok=True)
        artifact = output_dir / 'daily-2026-12-22.html'
        artifact.write_text('<h1>Daily</h1>', encoding='utf-8')
        study.refreshFiles('output')
        import time as _time
        deadline = _time.monotonic() + 5.0
        while _time.monotonic() < deadline and (study.refreshing or not study.artifacts):
            QCoreApplication.processEvents()
            _time.sleep(0.02)
        self.assertEqual(study.workspaceType, 'briefing')
        self.assertTrue(study.artifacts)
        with patch.object(study, '_start_import') as start_import:
            study.addArtifactToReferences(study.artifacts[0]['id'])
            start_import.assert_not_called()
        pane_qml = (ROOT / 'app/qml/StudyBuddyPane.qml').read_text(encoding='utf-8')
        self.assertIn('visible: fileMenu.folder === "output" && !root.briefingMode', pane_qml)


if __name__ == '__main__':
    unittest.main()
