"""Private, local voice enrolment. Nothing is registered until the user accepts the preview."""
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QTimer, Qt

from umeko_provider_sdk import request_scope

from . import irodori
from .multimodal_settings import (
    IRODORI_CAPABILITY, IRODORI_LANGUAGES, IRODORI_PROVIDER_ID, QWEN_BASE, provider_models, speech_voices,
)
from .voice_input import _QtMicCapture, pcm16_rms, wav_bytes_from_pcm16, convert_audio_to_pcm16_16k
from .voice_models import CLONE_ASSETS, qwen_engine, speech_engine, voices_dir


QWEN_LANGUAGES = {'zh': 'chinese', 'en': 'english', 'ja': 'japanese', 'ko': 'korean', 'auto': 'auto',
                  'de': 'german', 'fr': 'french', 'ru': 'russian', 'pt': 'portuguese', 'es': 'spanish', 'it': 'italian'}

# A clone job holds the engine and its managed model/weights as one
# transaction.  LocalCapabilities asks by asset id while ProviderPlugins asks
# by account id, so retain both aliases in the worker row.
CLONE_OCCUPIED_ASSETS = {
    'speech-irodori': ('irodori-zh', 'irodori-engine', 'irodori-codec', 'irodori-tokenizer', 'irodori-ja'),
    'speech-output': ('sovits-clone', 'tts-engine', 'tts-shared'),
    'speech-qwen3': ('qwen3-tts-base', 'qwen3-tts-engine', 'qwen3-tts-tokenizer'),
}


def clone_command(manager, account, reference, output, language, transcript):
    args = ['--reference', str(reference), '--output', str(output), '--name', output.stem]
    if transcript:
        args += ['--ref-text', transcript]
    if account['localCapability'] == 'speech-qwen3':
        package = manager.b.providerPlugins._package_path(account)
        return [str(qwen_engine(package, manager.platform)), 'clone',
                '--talker', manager.paths('qwen3-tts-base')['talker'],
                '--tokenizer', manager.paths('qwen3-tts-tokenizer')['tokenizer'],
                '--language', QWEN_LANGUAGES[language], *args]
    if not transcript:
        raise ValueError('请填写与样本一致的原文')
    shared = manager.paths('tts-shared')
    return [manager.paths('tts-engine')['engine'], '--data-dir', shared['models'], 'clone',
            '--base-pack', shared['base'], '--encoder-pack', manager.paths('sovits-clone')['encoder'],
            '--ref-lang', language, *args]


def render_preview(command, pack, synthesize, cancelled, *, payload=None):
    env = {k: v for k, v in os.environ.items() if k not in ('UMEKO_OBS_URL', 'UMEKO_LOG_FILE', 'TTS_DATA_DIR')}
    with subprocess.Popen(command, stdin=subprocess.PIPE if payload else subprocess.DEVNULL,
                          stdout=subprocess.PIPE if payload else subprocess.DEVNULL,
                          stderr=subprocess.PIPE, env=env,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as child:
        for _ in range(1200):
            if cancelled.is_set():
                break
            try:
                data, err = child.communicate(input=payload, timeout=.25)
                if data:
                    result = json.loads(data)
                    if not result.get('ok'):
                        raise ValueError(str(result.get('error') or '生成试听失败')[:250])
                if child.returncode or not pack.is_file() or not pack.stat().st_size:
                    raise ValueError('克隆失败，请检查引擎版本和样本。' + err.decode('utf-8', 'replace')[-250:])
                if cancelled.is_set():
                    break
                return synthesize()
            except subprocess.TimeoutExpired:
                payload = None  # communicate resumes the pending input on retry.
                continue
        child.kill()
        child.communicate()
        raise ValueError('已取消' if cancelled.is_set() else '克隆超时，请稍后重试')


def preview_irodori(manager, account, reference, work, text, cancelled):
    """Use a private, single-request config. Never add a draft to the live voice list."""
    plugins = manager.b.providerPlugins
    identifier = account['id']
    with plugins.lock:
        irodori.bind_library(plugins, identifier, manager)
        settings = irodori.manage(plugins, identifier, {})['settings']
        package = plugins._package_path(account)
        engine = speech_engine(package, manager.platform, 'haidass-irodori-tts')
        plugins.pause_local([identifier], owner=cancelled)
    try:
        plugins.close_paused_clients([identifier])
        # The engine resolves relative model paths against the config directory.
        for key in irodori.PATH_KEYS & settings.keys():
            settings[key] = str(plugins._state_path(identifier) / settings[key])
        settings.update(voices={'preview': {'reference': str(reference)}}, default_voice='preview')
        config, out = work / 'preview.json', work / 'preview.wav'
        config.write_text(json.dumps(settings, ensure_ascii=False), encoding='utf-8')
        out.unlink(missing_ok=True)
        request = json.dumps({'text': text, 'output': str(out)}) + '\n'
        return render_preview([str(engine), 'serve', '--config', str(config)], out, out.read_bytes,
                              cancelled, payload=request.encode())
    finally:
        plugins.resume_local([identifier], owner=cancelled)


class VoiceCloning(QObject):
    changed = Signal()
    finished = Signal(object, object, str)
    # Emitted by the worker's finally block and delivered on the Qt thread.
    # The worker table is removed before this signal is emitted so occupancy
    # cannot be released by cancel() or by a stale completion callback.
    _workerExited = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.b = controller
        self._capture = self._decoder = self._job = self._draft = self._temp = None
        self._workers_lock = threading.RLock()
        self._active_workers = {}
        self._cap = 'speech-output'
        self._samples = bytearray()
        self._sample_rate = 16000
        self._duration_sec = 0.0
        self._error = self._source = self._preview = ''
        self.finished.connect(self._complete, Qt.QueuedConnection)
        self._workerExited.connect(self._worker_exit, Qt.QueuedConnection)

    def occupancy_reason(self, capability=None, asset_id=None, *, owner=None):
        """Return the reason a live clone worker occupies a TTS capability.

        A cancellation request leaves the worker in this table until its
        subprocess and preview synthesis have actually exited.  This makes
        management operations observe the real lifecycle rather than the UI's
        request-to-cancel state.
        """
        with self._workers_lock:
            for token, row in self._active_workers.items():
                if token is owner:
                    continue
                if capability is not None and row['capability'] != capability:
                    continue
                # ProviderPlugins passes an account id when checking a lease;
                # LocalCapabilities passes the managed asset id.  Both refer
                # to the same live worker and are intentionally supported.
                aliases = (*row.get('asset_ids', (row['asset_id'],)), row['account_id'])
                if asset_id is not None and asset_id not in aliases:
                    continue
                return 'voice_cloning_running'
        return ''

    def occupies(self, capability=None, asset_id=None, *, owner=None):
        return bool(self.occupancy_reason(capability, asset_id, owner=owner))

    @Property('QVariantMap', notify=changed)
    def state(self):
        seconds = self._duration_sec if self._duration_sec > 0 else len(self._samples) / float(max(1, self._sample_rate) * 2)
        return dict(busy=bool(self._job or self._decoder), recording=bool(self._capture),
                    seconds=seconds, error=self._error, source=self._source,
                    preview=self._preview, limit=self.limit)

    @property
    def limit(self):
        if self._cap == IRODORI_CAPABILITY:
            return 30
        return {'speech-qwen3': 15, 'speech-irodori': 30}.get(self._cap, 10)

    @Slot(str)
    def begin(self, capability):
        self.close()
        if capability in CLONE_ASSETS:
            self._cap = capability
            self._temp = tempfile.TemporaryDirectory(prefix='umeko-sample-', ignore_cleanup_errors=True)
        self.changed.emit()

    @Slot()
    def discardPreview(self):
        if self._draft:
            if not self._draft.get('irodori') or self._draft.get('packed'):
                self._draft['pack'].unlink(missing_ok=True)
            self._draft = None
        self._preview = ''
        self.changed.emit()

    def _stop_input(self):
        if self._capture:
            capture, self._capture = self._capture, None
            capture.stop()
            capture.deleteLater()
        if self._decoder:
            decoder, self._decoder = self._decoder, None
            decoder.stop()
            decoder.deleteLater()

    @Slot()
    def close(self):
        self._stop_input()
        if self._job:
            self._job.set()
        # Keep _job and the worker table until the worker's finally block.
        # Clearing it here allowed a remove/uninstall to race the still-live
        # clone process after the user pressed cancel.
        if self._temp and not self._job:
            self._temp.cleanup()
        self._temp = None  # An active worker holds its own reference until exit.
        self._samples.clear()
        self._sample_rate = 16000
        self._duration_sec = 0.0
        self._source = self._error = ''
        self.discardPreview()

    @Slot()
    def cancel(self):
        """Request cancellation while retaining occupancy until worker exit."""
        self.close()

    def _fail(self, message):
        self._stop_input()
        self._samples.clear()
        self._duration_sec = 0.0
        self._error = str(message)
        self.changed.emit()

    def _reset(self):
        self._stop_input()
        self.discardPreview()
        self._source = self._error = ''
        self._samples.clear()
        self._sample_rate = 16000
        self._duration_sec = 0.0

    @Slot()
    def record(self):
        if self._job or not self._temp:
            return
        self._reset()
        mic = self.b.store.data['multimodal']['transcription'].get('microphoneId', '')
        self._capture = _QtMicCapture(self._append, self._fail, parent=self, device_id=mic)
        try:
            self._capture.start()
            self.changed.emit()
        except Exception as exc:
            self._fail(exc)

    def _append(self, data):
        self._samples.extend(data[:max(0, self.limit * 32000 - len(self._samples))])
        if self._capture and len(self._samples) >= self.limit * 32000:
            QTimer.singleShot(0, self.stop)
        self.changed.emit()

    @Slot()
    def stop(self):
        if self._capture:
            self._stop_input()
            self._prepare()

    @Slot(str)
    def importFile(self, url):
        if self._job or not self._temp:
            return
        self._reset()
        try:
            path = Path(QUrl(url).toLocalFile())
            if path.suffix.lower() not in ('.wav', '.mp3', '.m4a', '.flac') or not path.is_file():
                raise ValueError('请选择本地 WAV、MP3、M4A 或 FLAC 文件')
            if path.stat().st_size > 32 * 1024**2:
                raise ValueError('样本过大，请先截取一段清晰的语音')
            # For Irodori-TTS, preserve native WAV sample rate (up to 48 kHz / 96 kHz) without lossy 16 kHz downsampling.
            if self._cap == IRODORI_CAPABILITY and path.suffix.lower() == '.wav':
                from .irodori_tts import inspect_wav_file
                info = inspect_wav_file(path)
                dest = Path(self._temp.name) / (secrets.token_hex(6) + '.wav')
                shutil.copyfile(path, dest)
                self._sample_rate = info['sampleRate']
                self._duration_sec = float(info['durationSec'])
                self._source = QUrl.fromLocalFile(str(dest)).toString()
                self.changed.emit()
                return
            from PySide6.QtMultimedia import QAudioDecoder, QAudioFormat
            decoder = self._decoder = QAudioDecoder(self)
            fmt = QAudioFormat()
            target_rate = 48000 if (self._cap == IRODORI_CAPABILITY or path.suffix.lower() == '.mp3') else 16000
            self._sample_rate = 48000 if self._cap == IRODORI_CAPABILITY else 16000
            # With gapless MP3s Qt can stall before bufferReady if the first
            # decoded frame is shorter than the 16 kHz resampler delay.
            fmt.setSampleRate(target_rate)
            fmt.setChannelCount(1)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
            decoder.setAudioFormat(fmt)
            decoder.setSource(QUrl.fromLocalFile(str(path)))
            decoder.bufferReady.connect(self._read)
            decoder.finished.connect(self._decoded)
            decoder.error.connect(self._decode_error)
            watchdog = QTimer(decoder)
            watchdog.setSingleShot(True)
            watchdog.timeout.connect(lambda: self._fail('读取音频超时，请尝试其他音频或 WAV 文件')
                                     if self._decoder is decoder else None)
            watchdog.start(15000)
            decoder.start()
            self.changed.emit()
        except Exception as exc:
            self._fail(exc)

    def _decode_error(self):
        if self.sender() is self._decoder:
            self._fail(self._decoder.errorString() or '无法解码音频')

    def _read(self):
        if self.sender() is not self._decoder:
            return
        buffer = self._decoder.read()
        if not buffer.isValid():
            return
        fmt = buffer.format()
        if fmt.channelCount() != 1 or fmt.sampleFormat().name != 'Int16':
            self._fail('无法转换音频，请使用单声道 PCM WAV')
            return
        if self._cap == IRODORI_CAPABILITY and fmt.sampleRate() == self._sample_rate:
            self._samples.extend(bytes(buffer.data()))
        else:
            self._sample_rate = 16000
            self._samples.extend(convert_audio_to_pcm16_16k(bytes(buffer.data()), fmt.sampleRate(), 1, 'int16'))
        max_bytes = self.limit * self._sample_rate * 2 + (self._sample_rate // 10)
        if len(self._samples) > max_bytes:
            self._fail(f'样本过长，请截取 3–{self.limit} 秒的语音')

    def _decoded(self):
        if self.sender() is self._decoder:
            self._stop_input()
            self._prepare()

    def _prepare(self):
        rate = self._sample_rate or 16000
        bytes_per_sec = rate * 2
        del self._samples[self.limit * bytes_per_sec:]
        min_bytes = 3 * bytes_per_sec
        # The decoder may trim a millisecond of resampling latency.
        if min_bytes - (bytes_per_sec // 200) <= len(self._samples) < min_bytes:
            self._samples.extend(bytes(min_bytes - len(self._samples)))
        if len(self._samples) < min_bytes:
            return self._fail('样本不足 3 秒，请重新录制或选择音频')
        if pcm16_rms(self._samples) < .001:
            return self._fail('样本音量太低，请靠近麦克风重新录制')
        try:
            path = Path(self._temp.name) / (secrets.token_hex(6) + '.wav')
            path.write_bytes(wav_bytes_from_pcm16(self._samples, sample_rate=rate))
            self._duration_sec = round(len(self._samples) / float(bytes_per_sec), 2)
            self._source = QUrl.fromLocalFile(str(path)).toString()
            self.changed.emit()
        except OSError as exc:
            self._fail(exc)

    @Slot(str, str, str, bool)
    def generate(self, name, language, transcript, consent):
        if self._job or self._active_workers or not self._source or self._draft:
            return
        if self._cap == IRODORI_CAPABILITY:
            self._generate_irodori(name, language, consent)
            return
        try:
            name, transcript = name.strip(), transcript.strip()
            if not consent or not 1 <= len(name) <= 40 or len(transcript) > 500:
                raise ValueError('请确认音色授权、名称和样本原文')
            qwen = self._cap == 'speech-qwen3'
            iro = self._cap == 'speech-irodori'
            if not iro and language not in (QWEN_LANGUAGES if qwen else ('zh', 'en', 'ja', 'ko', 'yue')):
                raise ValueError('请选择有效的样本语言')
            manager = self.b.localCapabilities
            account = manager._deployment.account(self._cap)
            if not account:
                raise ValueError('请等待本地引擎安装完成')
            identifier = account['id']
            plugins = self.b.providerPlugins
            reference = Path(QUrl(self._source).toLocalFile())
            key = 'clone_' + secrets.token_hex(8)
            if iro:
                model = irodori.MODEL
                pack = Path(self._temp.name) / (key + '.wav')
            else:
                model = QWEN_BASE if qwen else 'umeko-local-tts'
                directory = voices_dir(self.b.store.directory, identifier)
                directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                pack = directory / (key + ('.qvoice' if qwen else '.refpack'))
                command = clone_command(manager, account, reference, pack, language, transcript)
        except Exception as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        self._error = ''
        token = self._job = threading.Event()
        worker_row = {
            'capability': self._cap,
            'asset_id': CLONE_ASSETS[self._cap],
            'asset_ids': CLONE_OCCUPIED_ASSETS[self._cap],
            'account_id': identifier,
            'model': model,
        }
        # Provider pause/remove and clone startup use the same RLock.  The
        # registration happens while the account is checked so a management
        # transaction cannot pass the check between these two operations.
        try:
            from .local_capabilities import MESSAGES
            with plugins.lock:
                if manager.blocks_capability(self._cap):
                    raise ValueError(MESSAGES['provider_stopping'])
                if plugins._account_in_use(identifier):
                    state = plugins.local_activity(identifier)
                    reason = {'stopping': 'provider_stopping', 'managing': 'provider_managing',
                              'running': 'speech_running'}.get(state, 'provider_running')
                    raise ValueError(MESSAGES[reason])
                with self._workers_lock:
                    self._active_workers[token] = worker_row
        except Exception as exc:
            token.set()
            self._job = None
            pack.unlink(missing_ok=True)
            self._error = str(exc)
            self.changed.emit()
            return
        temp = self._temp
        self.changed.emit()

        def synthesize():
            parameters = {'voice': pack.stem, 'format': 'wav', 'speed': 1.}
            if qwen:
                parameters['max_tokens'] = 100  # At 12 Hz a short preview needs at most eight seconds.
            text = 'Hello, nice to meet you.' if self.b.language == 'en' else '你好，很高兴认识你。'
            with request_scope(token):
                result = self.b.providerPlugins.generate(identifier, 'speech', model, text, parameters)
            return result[0]['data']

        def run():
            draft = dict(name=name, model=model, identifier=identifier, pack=pack)
            try:
                try:
                    if iro:
                        # Irodori conditions directly on a WAV; it needs no extra clone model or transcript.
                        pack.write_bytes(reference.read_bytes())
                        audio = preview_irodori(manager, account, pack, Path(temp.name), '你好，很高兴认识你。', token)
                    else:
                        audio = render_preview(command, pack, synthesize, token)
                    preview = Path(temp.name) / (pack.stem + '-preview.wav')
                    preview.write_bytes(audio)
                    draft['preview'] = QUrl.fromLocalFile(str(preview)).toString()
                    error = ''
                except Exception as exc:
                    error = str(exc)[:400] or '生成试听失败'
                if token.is_set() or error:
                    pack.unlink(missing_ok=True)
                if not token.is_set():
                    self.finished.emit(token, draft, error)
            # This is the sole release point for the real worker occupancy.
            # Emit a queued signal after removing the row so Qt state follows
            # the actual process lifecycle.
            finally:
                with self._workers_lock:
                    self._active_workers.pop(token, None)
                if token.is_set() and temp:
                    temp.cleanup()
                self._workerExited.emit(token)

        worker = threading.Thread(target=run, daemon=True, name='voice-clone')
        try:
            worker.start()
        except Exception as exc:
            with self._workers_lock:
                self._active_workers.pop(token, None)
            token.set()
            self._job = None
            pack.unlink(missing_ok=True)
            self._error = str(exc)[:400] or '无法启动克隆任务'
            self.changed.emit()

    def _generate_irodori(self, name, language, consent):
        try:
            name = name.strip()
            if not consent or not 1 <= len(name) <= 60:
                raise ValueError('请确认音色授权并填写 1–60 字的音色名称')
            lang = language if language in IRODORI_LANGUAGES else 'zh'
            iro = getattr(self.b, 'irodoriTts', None)
            if iro is None:
                raise ValueError('Irodori-TTS 服务不可用')
            wav_src = Path(QUrl(self._source).toLocalFile())
            if not wav_src.is_file():
                raise ValueError('请先录制或选择 3–30 秒参考 WAV 音频')
        except Exception as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        # Snapshot main-thread state before starting background thread.
        discovered = iro._discovered()
        iro_ready = iro.is_ready()
        iro_cfg = iro._iro_cfg()
        speech_cfg = iro._speech_cfg()
        voice_store = iro.voice_store()
        self._error = ''
        token = self._job = threading.Event()
        temp = self._temp
        with self._workers_lock:
            self._active_workers[token] = {
                'capability': IRODORI_CAPABILITY,
                'asset_id': CLONE_ASSETS[IRODORI_CAPABILITY],
                'account_id': (iro.account() or {}).get('id') or IRODORI_PROVIDER_ID,
                'model': speech_cfg.get('model'),
            }
        self.changed.emit()

        def generate_preview():
            draft = dict(name=name, language=lang, irodori=True, wav_src=wav_src, pack=Path(temp.name) / '_unused', packed=False)
            try:
                from .irodori_tts import _run_cancellable_pack_speaker
                pack_file = Path(temp.name) / ('iro_' + secrets.token_hex(6) + '.irospk')
                if discovered.get('binary') and discovered.get('codec'):
                    cmd = [
                        discovered['binary'], 'pack-speaker',
                        '--codec', discovered['codec'],
                        '--ref-wav', str(wav_src),
                        '--name', name,
                        '--max-ref-seconds', '30.0',
                        '-o', str(pack_file),
                    ]
                    _run_cancellable_pack_speaker(cmd, pack_file, timeout=120.0, cancelled=token)
                    draft['pack'] = pack_file
                    draft['packed'] = True
                else:
                    draft['pack'] = wav_src
                    draft['packed'] = False
                # Best-effort preview synthesis when Irodori server/binary is ready; otherwise preview uses sample.
                preview_url = QUrl.fromLocalFile(str(wav_src)).toString()
                if iro_ready and not token.is_set():
                    try:
                        base_url, eff_flow, preloaded_ids = iro._resolve_base_url(
                            iro_cfg, speech_cfg, voice_store, cancelled=token,
                        )
                        sample_text = 'こんにちは、よろしくね。' if lang == 'ja' else '你好，很高兴认识你。'
                        entry = {
                            'mode': 'irospk' if draft['packed'] else 'wav',
                            'filePath': str(draft['pack']),
                            'name': name,
                        }
                        res = iro.client.synthesize(
                            base_url, sample_text, lang=lang,
                            model_id=speech_cfg.get('model') or 'irodori-v5-zh-mf',
                            voice_entry=entry, steps=speech_cfg.get('steps'),
                            response_format='wav', effective_flow=eff_flow,
                            preloaded_preset_ids=preloaded_ids, cancelled=token,
                        )
                        preview_file = Path(temp.name) / (pack_file.stem + '_preview.wav')
                        preview_file.write_bytes(res['data'])
                        preview_url = QUrl.fromLocalFile(str(preview_file)).toString()
                    except Exception:
                        pass
                draft['preview'] = preview_url
                error = ''
            except Exception as exc:
                error = str(exc)[:400] or '生成试听失败'
            if token.is_set() or error:
                if draft.get('packed') and draft['pack'].exists():
                    draft['pack'].unlink(missing_ok=True)
            if not token.is_set():
                self.finished.emit(token, draft, error)

        def run():
            try:
                generate_preview()
            finally:
                with self._workers_lock:
                    self._active_workers.pop(token, None)
                try:
                    if token.is_set() and temp:
                        temp.cleanup()
                finally:
                    self._workerExited.emit(token)

        try:
            threading.Thread(target=run, daemon=True, name='voice-clone-irodori').start()
        except Exception as exc:
            with self._workers_lock:
                self._active_workers.pop(token, None)
            token.set()
            self._job = None
            self._error = str(exc)[:400] or '无法启动克隆任务'
            self.changed.emit()
            self._workerExited.emit(token)

    @Slot(object, object, str)
    def _complete(self, token, draft, error):
        if token is not self._job:
            if not draft.get('irodori') or draft.get('packed'):
                draft['pack'].unlink(missing_ok=True)
            return
        if token.is_set():
            draft['pack'].unlink(missing_ok=True)
            self._error = '已取消'
            self.changed.emit()
            return
        self._error = error
        if not error:
            self._draft = draft
            self._preview = draft['preview']
        self.changed.emit()

    @Slot(object)
    def _worker_exit(self, token):
        if token is self._job:
            self._job = None
        self.changed.emit()

    @Slot(result=bool)
    def save(self):
        draft = self._draft
        if not draft:
            return False
        if draft.get('irodori'):
            try:
                iro = getattr(self.b, 'irodoriTts', None)
                if iro is None or self.b._models_busy():
                    raise ValueError('请等待当前任务结束后保存音色')
                if draft.get('packed'):
                    iro.add_voice_dict({
                        'mode': 'irospk',
                        'name': draft['name'],
                        'path': str(draft['pack']),
                        'language': draft.get('language', 'zh'),
                        'setDefault': True,
                    })
                else:
                    iro.add_voice_dict({
                        'mode': 'wav',
                        'name': draft['name'],
                        'path': str(draft['wav_src']),
                        'language': draft.get('language', 'zh'),
                        'setDefault': True,
                    })
                self._draft = None
                self.close()
                return True
            except Exception as exc:
                self._error = str(exc)
                self.changed.emit()
                return False
        try:
            account = self.b.localCapabilities._deployment.account(self._cap)
            identifier, model = draft['identifier'], draft['model']
            blocks = getattr(self.b.localCapabilities, 'blocks_capability', None)
            plugins = self.b.providerPlugins
            if (not account or account['id'] != identifier
                    or (blocks and blocks(self._cap))
                    or (callable(getattr(plugins, '_account_in_use', None))
                        and plugins._account_in_use(identifier))):
                raise ValueError('请检查引擎是否已安装，并在当前任务结束后保存')
            models = list(provider_models(account, 'speech'))
            old = speech_voices(account).get(model, [])
            name = draft['name']
            voice = draft['pack'].stem
            rows = [*old, {'id': voice, 'name': name, 'nameZh': name}]
            def register(entries):
                return self.b.providerPlugins.saveGenerationModels(identifier, 'speech', json.dumps(
                    {'models': models, 'speechVoiceLists': {model: entries}}), background=True)
            saved_pack = None
            linked = False
            try:
                if self._cap == 'speech-irodori':
                    plugins = self.b.providerPlugins
                    directory = plugins._state_path(identifier) / 'voices'
                    if directory.is_symlink():
                        raise ValueError('音色目录不支持符号链接')
                    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
                    target = directory / draft['pack'].name
                    with target.open('xb') as f:
                        saved_pack = target
                        f.write(draft['pack'].read_bytes())
                    irodori.set_reference(plugins, identifier, voice, 'voices/' + target.name)
                    linked = True
                if not register(rows):
                    raise ValueError('保存音色失败，请检查模型配置')
                settings = dict(providerId=identifier, model=model, voice=voice, format='wav', speed=1., toolEnabled=True)
                if not self.b.saveMultimodalSettings(json.dumps({'speech': settings})):
                    register(old)
                    raise ValueError('无法切换音色，请稍后重试')
            except Exception:
                if linked:
                    irodori.set_reference(plugins, identifier, voice, None)
                if saved_pack:
                    saved_pack.unlink(missing_ok=True)
                raise
            self._draft = None
            self.close()
            return True
        except Exception as exc:
            self._error = str(exc)
            self.changed.emit()
            return False
