"""One trusted pet voice invocation in a disposable process (also in frozen builds)."""
import json
import sys
from pathlib import Path


def main():
    folder = Path(sys.argv[-1])
    try:
        request = json.loads((folder / 'request.json').read_text(encoding='utf-8'))
        path = folder / 'voice.py'
        namespace = {'__file__': str(path), '__name__': 'voice'}
        exec(compile(path.read_bytes(), str(path), 'exec'), namespace)
        wav = namespace['gen_voice'](request['content'], request['options'])
        if not isinstance(wav, bytes) or len(wav) > 16 * 1024**2:
            raise ValueError('gen_voice 必须返回 16 MB 以内的 WAV 字节')
        (folder / 'output.wav').write_bytes(wav)
        return 0
    except Exception as exc:
        (folder / 'error.txt').write_text(str(exc)[:300], encoding='utf-8')
        return 1


if __name__ == '__main__':
    sys.exit(main())
