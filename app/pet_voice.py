"""Short Bibibobo glyph sounds played through the pet's native audio output."""

from array import array
from functools import lru_cache
from math import pi, sin, tanh

from PySide6.QtCore import QObject

# Adapted from bibibobo by hakihakii (Lumoswitch), released under MIT.
# https://github.com/hakihakii/bibibobo/blob/f16f57e17abaa03d0c23ed2df9506a8703c470fe/bibibobo.js
# See app/qml/sounds/bibibobo-LICENSE.txt.
VOWELS = ((800, 1200), (400, 2200), (350, 800), (600, 1700), (300, 2600))
NOTES = (62, 64, 67, 69)


@lru_cache(maxsize=192)
def _glyph_pcm(note, vowel, rate, channels, encoding):
    duration = .040
    frequency = 440 * 2 ** ((note - 69) / 12)
    formant1, formant2 = VOWELS[vowel]
    filter1, filter2 = (2 * sin(pi * min(center * .9, rate / 6) / rate) for center in (formant1, formant2))
    phase = low1 = low2 = band1 = band2 = 0.
    samples = array(encoding)
    for frame in range(round(rate * duration)):
        seconds = frame / rate
        delta = frequency * (1 + .012 * sin(12 * pi * seconds)) / rate
        phase = (phase + delta) % 1
        saw = 2 * phase - 1
        if phase < delta:
            edge = phase / delta
            saw -= edge + edge - edge * edge - 1
        elif phase > 1 - delta:
            edge = (phase - 1) / delta
            saw -= edge * edge + edge + edge + 1
        band1 += filter1 * (saw - low1 - band1 / 4)
        low1 += filter1 * band1
        band2 += filter2 * (saw - low2 - band2 / 5)
        low2 += filter2 * band2
        envelope = min(1, seconds * 200) * min(1, (duration - seconds) * 50)
        signal = tanh((band1 + .7 * band2) * envelope * .17 * 2.4)
        if encoding == 'h':
            signal = round(signal * 32767)
        elif encoding == 'i':
            signal = round(signal * 2147483647)
        elif encoding == 'B':
            signal = round((signal * .5 + .5) * 255)
        samples.extend([signal] * channels)
    return samples.tobytes()


class PetVoice(QObject):
    def __init__(self, parent):
        super().__init__(parent)
        self._sink = None
        self._stream = None
        self._format = None

    def _open(self):
        try:
            from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
        except (ImportError, OSError):
            return
        output = QMediaDevices.defaultAudioOutput()
        if output.isNull():
            return
        fmt = output.preferredFormat()
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not output.isFormatSupported(fmt):
            fmt = output.preferredFormat()
        encoding = {'Int16': 'h', 'Int32': 'i', 'Float': 'f', 'UInt8': 'B'}.get(fmt.sampleFormat().name)
        if not encoding:
            return
        self._format = fmt.sampleRate(), fmt.channelCount(), encoding
        self._sink = QAudioSink(output, fmt, self)
        self._sink.setBufferSize(fmt.bytesForDuration(75_000))
        self._sink.setVolume(.45)

    def play(self, glyph, pitch):
        if not any(char.isalnum() for char in glyph):
            return
        if self._sink is None:
            self._open()
        if self._sink is None:
            return
        if self._stream is None:
            self._stream = self._sink.start()
        if self._stream is None:
            return
        key = 7
        for char in glyph:
            key = (key * 31 + ord(char)) % 9973
        pcm = _glyph_pcm(NOTES[key % len(NOTES)] + pitch, key % len(VOWELS), *self._format)
        if self._sink.bytesFree() >= len(pcm):
            self._stream.write(pcm)

    def stop(self):
        if self._stream is not None:
            self._stream = None
            self._sink.reset()
