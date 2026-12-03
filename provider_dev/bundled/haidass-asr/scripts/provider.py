import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
from array import array
from pathlib import Path

from umeko_provider_sdk import Provider, ProviderError

MODEL = 'x-asr-zh-en-480ms-punct-int8'


class HaidassASR(Provider):
    def list_models(self, refresh=False):
        return [{'id': MODEL}]

    def _asset(self, kind):
        assets = self.context.profile_dir / 'model-assets' / 'haidass-asr'
        try:
            revision = (assets / (kind + '.txt')).read_text(encoding='ascii').strip()
            if not re.fullmatch(r'[a-f0-9]{64}', revision):
                raise ValueError
            path = assets / kind / revision
            if not path.is_dir():
                raise ValueError
        except (OSError, ValueError):
            raise ProviderError('请先在语音转写设置中导入 Haidass 引擎和权重') from None
        return path

    def transcribe_audio(self, model, audio, filename):
        if Path(filename).suffix.lower() != '.wav':
            raise ProviderError('Haidass ASR 支持 WAV 音频')
        stop = self.context.request_cancelled
        with tempfile.TemporaryDirectory(prefix='haidass-asr-', dir=self.context.state_dir) as directory:
            path = Path(directory) / 'audio.wav'
            path.write_bytes(audio)
            with self._start(model, 'transcribe', str(path), '--json') as process:
                deadline = time.monotonic() + 90
                try:
                    while not stop.is_set() and not self.context.cancelled.is_set() and time.monotonic() < deadline:
                        try:
                            stdout, _ = process.communicate(timeout=.2)
                            break
                        except subprocess.TimeoutExpired:
                            continue
                    else:
                        raise ProviderError('Haidass ASR 转写已取消或超时')
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.communicate()
            if process.returncode:
                raise ProviderError('Haidass ASR 无法识别此 WAV，请检查音频和权重')
            try:
                text = json.loads(stdout)['text']
                if isinstance(text, str):
                    return text
            except (ValueError, TypeError, KeyError):
                pass
            raise ProviderError('Haidass ASR 返回了无效的转写结果')

    def _start(self, model, *args, streaming=False):
        if model != MODEL:
            raise ProviderError('请选择 Haidass 的 X-ASR INT8 模型')
        binary = self._asset('engine') / ('haidass-asr.exe' if os.name == 'nt' else 'haidass-asr')
        weights = self._asset('weights')
        try:
            return subprocess.Popen(
                [str(binary), '--model-dir', str(weights), *args], cwd=binary.parent,
                stdin=subprocess.PIPE if streaming else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except OSError:
            raise ProviderError('无法启动 Haidass ASR，请检查引擎的平台和依赖') from None

    def stream_transcription(self, model, sample_rate, frames, on_partial):
        stop = self.context.request_cancelled
        closed = threading.Event()
        events = queue.SimpleQueue()
        with self._start(model, 'serve', streaming=True) as process:
            def read_events():
                try:
                    for line in process.stdout:
                        events.put(json.loads(line))
                except (OSError, ValueError):
                    pass
                finally:
                    events.put(None)

            def send(kind, **data):
                message = json.dumps({'type': kind, 'id': 'dictation', **data}, separators=(',', ':'))
                process.stdin.write(message.encode('utf-8') + b'\n')
                process.stdin.flush()

            def write_frames():
                frame_bytes = sample_rate // 10 * 2
                try:
                    send('start', sample_rate=sample_rate)
                    for pcm in frames:
                        for offset in range(0, len(pcm), frame_bytes):
                            if closed.is_set() or stop.is_set():
                                return
                            samples = array('h')
                            samples.frombytes(pcm[offset:offset + frame_bytes])
                            if sys.byteorder != 'little':
                                samples.byteswap()
                            send('audio', samples=samples.tolist())
                    if not closed.is_set() and not stop.is_set():
                        send('finish')
                        events.put({'type': 'finish_sent'})
                except (OSError, ValueError):
                    events.put(None)

            reader = threading.Thread(target=read_events, daemon=True)
            writer = threading.Thread(target=write_frames, daemon=True)
            reader.start()
            writer.start()
            deadline = time.monotonic() + 150
            try:
                while not stop.is_set() and not self.context.cancelled.is_set() and time.monotonic() < deadline:
                    try:
                        event = events.get(timeout=.1)
                    except queue.Empty:
                        continue
                    if not isinstance(event, dict) or event.get('type') == 'error':
                        raise ProviderError('Haidass ASR 流式转写中断')
                    kind = event.get('type')
                    text = event.get('text')
                    if kind == 'partial' and isinstance(text, str):
                        on_partial(text)
                    elif kind == 'final' and isinstance(text, str):
                        return text.strip()
                    elif kind == 'finish_sent':
                        deadline = time.monotonic() + 20
                raise ProviderError('Haidass ASR 流式转写已取消或超时')
            finally:
                closed.set()
                if process.poll() is None:
                    process.kill()
                reader.join(timeout=.5)
                writer.join(timeout=.5)


def create_provider(context):
    return HaidassASR(context)
