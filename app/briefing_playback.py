"""On-demand, local-only playback of an open Umeko DAILY edition."""

import os
import re
from threading import Event

from PySide6.QtCore import QBuffer, QIODevice, QObject, Property, Signal, Slot
from umeko_provider_sdk import request_scope

from .briefing_video import MAX_CAPTION, narrators
from .document_preview import LocalDocument
from .voice_cloning import QWEN_LANGUAGES


_URL = re.compile(r'(?:(?:https?|ftp)://|www\.)(?:[^\s<>\[\]()，。！？、；：“”【】（）]|\([^\s()]*\))+', re.I)
_NAVIGATION = re.compile(
    r'(?:返回头版|上一篇|下一篇|关闭|阅读全文|展开完整报道|阅读原文|查看原文|查看原始出处|'
    r'front page|previous|next|close|read (?:more|story|full (?:story|article|dispatch))|original source)', re.I)


def speech_text(value):
    """Parse Markdown without fetching linked resources or reading image alt text."""
    def navigation(text):
        return _NAVIGATION.fullmatch(text.strip(' \t←→↗✕|·'))

    # Markdown merges soft line breaks. Drop standalone controls before that
    # happens, and preserve the labels of ordinary editorial links.
    value = '\n'.join(line for line in value.splitlines() if not navigation(line))
    value = re.sub(r'\[([^\]\n]+)\]\([^)]+\)', lambda m: '' if navigation(m[1]) else m[0], value)
    document = LocalDocument()
    document.setMarkdown(value)
    lines = []
    for line in document.toPlainText().replace('\ufffc', '').splitlines():
        line = re.sub(r'[(（]\s*[)）]', '', _URL.sub('', line))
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

    def __init__(self, backend):
        super().__init__(backend)
        self._backend = backend
        self._session = 0
        self._state = 'idle'
        self._player = None
        self._cancelled = Event()
        self._job = ''
        self._queue = None
        backend.jobDone.connect(self._finished)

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
        self.stop()
        self._session += 1
        voices = narrators(self._backend.store.data)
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
            if not any(row['key'] == voice['key'] for row in narrators(backend.store.data)):
                raise ValueError('Local voice unavailable')
            options = {'voice': voice['id'], 'format': 'wav'}
            if voice['capability'] == 'speech-qwen3':
                options['language'] = QWEN_LANGUAGES.get(language, 'auto')
            with request_scope(cancelled):
                items = backend.providerPlugins.generate(voice['providerId'], 'speech', voice['model'], text, options)
            audio = items[0]['data']
            if not audio or not audio.startswith(b'RIFF'):
                raise ValueError('Missing WAV audio')
            return audio

        self._job = f'briefing-playback:{self._session}'
        backend._job(self._job, synthesize)

    def _finished(self, name, result):
        if not self._job or name != self._job:
            return
        self._job = ''
        if not result['ok']:
            self._finish('unavailable')
        elif result['value'] is None:
            self._finish('idle' if self._started else 'empty')
        else:
            try:
                self._started = True
                self._load(result['value'])
            except (ImportError, OSError, RuntimeError):
                self._finish('failed')

    def _load(self, audio):
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

        player = self._player = QMediaPlayer(self)
        output = QAudioOutput(player)
        output.setMuted(os.environ.get('UMEKO_PET_TEST_MUTE') == '1')
        player.setAudioOutput(output)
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
        self._job = ''
        self._queue = None
        self._release_player()
        self._set_state(state)

    @Slot()
    def stop(self):
        self._finish('idle')
