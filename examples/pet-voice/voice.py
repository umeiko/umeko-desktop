"""Minimal gen_voice v1 example. Uses only the Python standard library."""
import io
import math
import struct
import wave


def gen_voice(content, *args):
    options = args[0] if args else {}
    rate = 24000
    note = round(rate * options.get("intervalMs", 95) / 1000)
    pitch = options.get("pitch", 0)
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", "NONE"))
        for char in content[:80]:
            if char.isspace() or char in "，。！？,.!?":
                wav.writeframes(bytes(note * 2))
                continue
            semitone = (0, 2, 4, 7, 9)[ord(char) % 5]
            radians = math.tau * 440 * 2 ** ((semitone + pitch) / 12) / rate
            for i in range(note):
                level = 4300 * math.sin(math.pi * i / note) ** 2
                wav.writeframesraw(struct.pack("<h", round(level * math.sin(i * radians))))
    return output.getvalue()
