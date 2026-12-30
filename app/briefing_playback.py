"""On-demand, local-only playback of an open Umeko DAILY edition."""

import os
import re
from threading import Event

from PySide6.QtCore import QBuffer, QIODevice, QObject, Property, QThreadPool, Signal, Slot
from umeko_provider_sdk import request_scope

from .briefing_video import MAX_CAPTION, narrators
from .document_preview import LocalDocument
from .multimodal_settings import IRODORI_CAPABILITY
from .voice_cloning import QWEN_LANGUAGES


_URL = re.compile(r'(?:(?:https?|ftp)://|www\.)(?:[^\s<>\[\]()，。！？、；：“”【】（）]|\([^\s()]*\))+', re.I)
_TAG = re.compile(r'</?[a-zA-Z][\w-]*(?:\s[^<>]*)?/?>')
_NAVIGATION = re.compile(
    r'(?:返回头版|上一篇|下一篇|关闭|阅读全文|展开完整报道|阅读原文|查看原文|查看原始出处|'
    r'进入本版|复制 Markdown|front page|previous|next|close|open section|copy markdown|'
    r'read (?:more|story|full (?:story|article|dispatch))|original source)', re.I)


def speech_text(value):
    """Parse Markdown without fetching linked resources or reading image alt text."""
    def navigation(text):
        text = _TAG.sub('', text)
        return all(_NAVIGATION.fullmatch(part.strip(' \t←→↗✕·*_')) for part in text.split('|'))

    # Markdown merges soft line breaks. Drop standalone controls before that
    # happens, and preserve the labels of ordinary editorial links.
    def drop_control(match):
        return '' if navigation(match['label']) else match[0]

    value = re.sub(r'<nav\b[^>]*>.*?</nav>', ' ', value, flags=re.I | re.S)
    value = re.sub(r'<(?P<tag>a|button)\b[^>]*>(?P<label>.*?)</(?P=tag)>', drop_control, value, flags=re.I)
    value = re.sub(r'\[(?P<label>[^\]\n]+)\]\((?:[^()\n]|\([^()\n]*\))*\)', drop_control, value)
    value = '\n'.join(line for line in value.splitlines() if not navigation(line))
    document = LocalDocument()
    document.setMarkdown(value)
    lines = []
    for line in document.toPlainText().replace('\ufffc', '').splitlines():
        # Markdown code spans and fenced examples can still contain literal tags.
        line = re.sub(r'[(（]\s*[)）]', '', _URL.sub('', _TAG.sub('', line)))
        line = re.sub(r'\s+', ' ', line).strip().lstrip('。，、； ')
        if line and not navigation(line) and re.search(r'\w', line):
            lines.append(line)
    return ' '.join(lines)


def speech_queue(parts):
    """Keep edition order and split long paragraphs at natural pauses."""
    for part in parts:
        text = speech_text(part)
        while len(text) > MAX_CAPTION:
            cut = max((m.end() for m in re.finditer(r'[。！？.!?；;，,\s]', text[:MAX_CAPTION])),
                      default=MAX_CAPTION)
            yield text[:cut].strip()
            text = text[cut:].lstrip()
        if text:
            yield text


class BriefingPlayback(QObject):
    changed = Signal()
    _completed = Signal(object, object)

    def __init__(self, backend):
        super().__init__(backend)
        self._backend = backend
        self._session = 0
        self._state = 'idle'
        self._player = None
        self._cancelled = Event()
        self._closed = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._pool.setExpiryTimeout(0)
        self._queue = None
        self._completed.connect(self._finished)

    @Property(str, notify=changed)
    def state(self):
        return self._state

    @Property(int, notify=changed)
    def session(self):
        return self._session

    def _set_state(self, state):
        self._state = state
        self.changed.emit()

    @Slot('QStringList', str, result=int)
    def play(self, parts, language):
        if self._closed:
            return self._session
        self.stop()
        self._session += 1
        voices = narrators(self._backend.store.data, backend=self._backend)
        if not voices:
            self._set_state('unavailable')
        else:
            self._cancelled = Event()
            self._queue = speech_queue(parts)
            self._started = False
            self._voice = voices[0]
            self._language = language
            self._next()
        return self._session

    def _next(self):
        self._release_player()
        self._set_state('loading')
        cancelled, queue = self._cancelled, self._queue
        voice, language = self._voice, self._language
        backend = self._backend

        def synthesize():
            if cancelled.is_set():
                return None
            text = next(queue, None)
            if cancelled.is_set() or not text:
                return None
            # Revalidate the local plugin and voice before every segment. Never
            # fall back to the general speech route, which may select a cloud API.
            if not any(row['key'] == voice['key'] and row['capability'] == voice['capability']
                       for row in narrators(backend.store.data, backend=backend)):
                raise ValueError('Local voice unavailable')
            options = {'voice': voice['id'], 'format': 'wav'}
            if voice['capability'] == 'speech-qwen3':
                options['language'] = QWEN_LANGUAGES.get(language, 'auto')
            with request_scope(cancelled):
                if voice['capability'] == IRODORI_CAPABILITY:
                    provider = next(p for p in backend.store.data['providers'] if p['id'] == voice['providerId'])
                    options['lang'] = 'ja' if language == 'ja' else 'zh'
                    audio = backend.irodoriTts.synthesize_for_generation(
                        provider, voice['model'], text, options, cancelled=cancelled)['data']
                else:
                    items = backend.providerPlugins.generate(voice['providerId'], 'speech', voice['model'], text,
                                                             options, local_speech=voice['capability'])
                    audio = items[0]['data']
            if not audio or not audio.startswith(b'RIFF'):
                raise ValueError('Missing WAV audio')
            return audio

        def run():
            try:
                audio = synthesize()
            except Exception:
                audio = b''
            if not cancelled.is_set():
                self._completed.emit(cancelled, audio)

        self._pool.start(run)

    @Slot(object, object)
    def _finished(self, cancelled, audio):
        if cancelled.is_set() or cancelled is not self._cancelled:
            return
        if audio is None:
            self._finish('idle' if self._started else 'empty')
        elif not audio:
            self._finish('unavailable')
        else:
            try:
                self._started = True
                self._load(audio)
            except (ImportError, OSError, RuntimeError):
                self._finish('failed')

    def _load(self, audio):
        from PySide6.QtMultimedia import QAudioBufferOutput, QAudioOutput, QMediaPlayer

        player = self._player = QMediaPlayer(self)
        if os.environ.get('UMEKO_PET_TEST_MUTE') == '1':
            # Exercise the real decoder and playback clock without opening a device.
            player.setAudioBufferOutput(QAudioBufferOutput(player))
        else:
            player.setAudioOutput(QAudioOutput(player))
        buffer = QBuffer(player)
        buffer.setData(audio)
        buffer.open(QIODevice.ReadOnly)

        def status_changed(status):
            if player is self._player and status == QMediaPlayer.MediaStatus.EndOfMedia:
                self._next()

        def failed(*_):
            if player is self._player:
                self._finish('failed')

        player.mediaStatusChanged.connect(status_changed)
        player.errorOccurred.connect(failed)
        player.setSourceDevice(buffer)
        if player is self._player and self._state != 'paused':
            self.resume()

    @Slot()
    def pause(self):
        if self._state in ('loading', 'playing'):
            self._set_state('paused')
            if self._player:
                self._player.pause()

    @Slot()
    def resume(self):
        if self._player:
            self._set_state('playing')
            self._player.play()
        elif self._state == 'paused':
            self._set_state('loading')

    def _release_player(self):
        player, self._player = self._player, None
        if player:
            player.stop()
            player.deleteLater()

    def _finish(self, state):
        self._cancelled.set()
        self._pool.clear()
        self._queue = None
        self._release_player()
        self._set_state(state)

    @Slot()
    def stop(self):
        self._finish('idle')

    def close(self):
        self._closed = True
        self.stop()
        # Drain cooperative provider cancellation before Qt or the plugin manager goes away.
        self._pool.waitForDone()
