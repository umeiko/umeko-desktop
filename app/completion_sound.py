"""Validate and play local task completion clips."""

from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal


MAX_DURATION_MS = 10_000
INVALID_AUDIO = '请选择可播放的本机 MP3 或 WAV 文件。'
TOO_LONG = '提示音不能超过 10 秒。'


def _local_clip(raw):
    url = QUrl(raw)
    local = url.toLocalFile() if url.isLocalFile() else raw
    network_prefixes = ('//', '\\\\', '/\\', '\\/')
    path = Path(local)
    if url.host() or not path.is_absolute() or local.startswith(network_prefixes):
        raise ValueError(INVALID_AUDIO)
    path = path.resolve(strict=True)
    suffix = path.suffix.lower()
    if str(path).startswith(network_prefixes) or not path.is_file() or suffix not in ('.mp3', '.wav'):
        raise ValueError(INVALID_AUDIO)
    with path.open('rb') as stream:
        header = stream.read(12)
    # Check the container before giving it to the media backend.
    if suffix == '.wav':
        valid = header[:4] in (b'RIFF', b'RF64', b'RIFX') and header[8:12] == b'WAVE'
    else:
        valid = header.startswith(b'ID3') or (len(header) >= 2 and header[0] == 255 and header[1] & 0xE0 == 0xE0)
    if not valid:
        raise ValueError(INVALID_AUDIO)
    return path


class CompletionSound(QObject):
    selected = Signal(str)
    changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.error = ''
        self._mode = ''
        self._player = self._output = None
        self._volume = 0.7
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timed_out)

    @property
    def selecting(self):
        return self._mode == 'select'

    def set_volume(self, volume):
        self._volume = max(0.0, min(1.0, float(volume)))
        if self._output is not None:
            self._output.setVolume(self._volume)

    def select(self, raw):
        self._load(raw, 'select')

    def play(self, path, *, restart=False):
        if restart and not self.selecting:
            self.stop()
        if path and not self._mode:
            self._load(path, 'load')

    def stop(self):
        selecting = self.selecting
        self._mode = ''
        self._timer.stop()
        if self._player and not self._player.source().isEmpty():
            self._player.stop()
            self._player.setSource(QUrl())
        if selecting:
            self.changed.emit()

    def _fail(self, message):
        self.error = message
        self.stop()
        self.changed.emit()

    def _load(self, raw, mode):
        self.stop()
        self.error = ''
        try:
            path = _local_clip(raw)
        except (OSError, ValueError, RuntimeError):
            self.error = INVALID_AUDIO
            self.changed.emit()
            return
        if self._player is None:
            try:
                from PySide6.QtMultimedia import QMediaPlayer
            except (ImportError, OSError):
                self.error = '音频播放组件不可用。'
                self.changed.emit()
                return
            self._player = QMediaPlayer(self)
            for signal in (self._player.mediaStatusChanged, self._player.durationChanged,
                           self._player.hasAudioChanged, self._player.errorOccurred):
                signal.connect(self._check_media, Qt.ConnectionType.QueuedConnection)
        self._mode = mode
        self._timer.start(5000)
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self.changed.emit()

    def _check_media(self, *_):
        if not self._mode:
            return
        player = self._player
        status, duration = player.mediaStatus(), player.duration()
        if status == player.MediaStatus.InvalidMedia or player.error() != player.Error.NoError:
            self._fail(INVALID_AUDIO)
        elif duration > MAX_DURATION_MS:
            self._fail(TOO_LONG)
        elif self._mode == 'playing':
            if status == player.MediaStatus.EndOfMedia:
                self.stop()
        elif status == player.MediaStatus.LoadedMedia and player.hasAudio() and duration > 0:
            if self.selecting:
                path = player.source().toLocalFile()
                self.stop()
                self.selected.emit(path)
            else:
                if self._output is None:
                    from PySide6.QtMultimedia import QAudioOutput
                    self._output = QAudioOutput(self)
                    player.setAudioOutput(self._output)
                self._output.setVolume(self._volume)
                self._mode = 'playing'
                self._timer.start(MAX_DURATION_MS)
                player.play()

    def _timed_out(self):
        if self._mode == 'playing':
            self.stop()
        elif self._mode:
            self._fail(INVALID_AUDIO)
