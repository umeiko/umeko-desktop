"""Per-call views of verified weights, catalog voices and private voice packs."""
import hashlib
import os
import re
import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from . import qwen_bangdream as bangdream
from .multimodal_settings import QWEN_TTS, QWEN_VOICES

CLONE_ASSETS = {'speech-irodori': 'irodori-zh', 'speech-irodori-service': 'irodori-tts-engine', 'speech-output': 'sovits-clone', 'speech-qwen3': 'qwen3-tts-base'}
QWEN_VOICE_PREFIX = 'qwen3-tts-voice-'
QWEN_DEFAULT_VOICE = 'yanami-anna-zh'
QWEN_DEFAULT_ASSET = QWEN_VOICE_PREFIX + QWEN_DEFAULT_VOICE


def qwen_voice_pack(manager, voice):
    """Resolve only known catalog IDs and localized names, never arbitrary paths."""
    if not voice or voice in QWEN_VOICES:
        return None
    for row in manager.rows:
        if not row['id'].startswith(QWEN_VOICE_PREFIX):
            continue
        if voice in (row['id'].removeprefix(QWEN_VOICE_PREFIX), *row['names']):
            path = manager.paths(row['id']).get('voice')
            if not path or not Path(path).is_file():
                raise ValueError('请在本地能力管理中安装音色 ' + row['names'][0])
            return Path(path)
    return None


def voices_dir(profile, identifier):
    key = hashlib.sha256(identifier.encode()).hexdigest()[:24]
    return Path(profile) / 'speech-voices' / key


def qwen_engine(package, platform):
    return speech_engine(package, platform, 'haidass-qwen3-tts')


def speech_engine(package, platform, name):
    sub = {'windows-x64':'windows-x86_64', 'macos-arm64':'macos-arm64', 'linux-x64':'linux-x86_64'}[platform]
    path = Path(package) / 'engines' / sub / (name + '.exe' if platform == 'windows-x64' else name)
    if not path.is_file() or path.is_symlink():
        raise ValueError('请重新安装当前平台的语音供应商')
    if os.name != 'nt' and not os.access(path, os.X_OK):
        path.chmod(0o755)
    return path


def _link(source, destination):
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copyfile(source, destination)


@contextmanager
def speech_view(manager, plugin, account_id, voice, *, direct_gguf=False):
    """Keep downloads immutable. Views disappear even on cancellation."""
    private = voices_dir(manager.b.store.directory, account_id)
    cloned = bool(re.fullmatch(r'clone_[a-f0-9]{16}', voice))
    root = Path(manager.root) / 'weights' / '.tts-runtime'
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix='voice-', dir=root) as name:
        view = Path(name)
        if plugin == QWEN_TTS:
            band = voice in bangdream.VOICES
            pack = None if cloned or band else qwen_voice_pack(manager, voice)
            talker = 'qwen3-tts-base' if cloned or pack else 'qwen3-tts-custom'
            if band:
                talker = bangdream.ASSET
            gguf = {}
            for asset, key in [('qwen3-tts-tokenizer', 'tokenizer'), (talker, 'talker')]:
                file = manager.paths(asset).get(key)
                if not file:
                    raise ValueError('请在本地能力管理中安装 ' + asset)
                # A persistent process must not keep Windows mappings of temporary links.
                if direct_gguf:
                    gguf[key] = str(file)
                else:
                    _link(file, view / Path(file).name)
            if cloned and not (private / (voice + '.qvoice')).is_file():
                raise ValueError('未找到克隆音色，请重新创建')
            directory = view if band else private
            if pack:
                # The Provider resolves <voice>.qvoice. Never copy a public pack into a user's private library.
                directory = view / 'voices'
                _link(pack, directory / (voice + '.qvoice'))
            paths = {'model_directory': name, 'voices_directory': str(directory)}
            if direct_gguf:
                paths['qwen3_gguf_paths'] = gguf
            yield paths
        else:
            shared = manager.paths('tts-shared').get('models')
            if not shared or not cloned:
                raise ValueError('请检查 GPT-SoVITS 共享权重和克隆音色')
            base = Path(shared)
            for group in ('base', 'langs', 'voices'):
                for file in (base / group).rglob('*'):
                    if file.is_file() and not file.is_symlink():
                        _link(file, view / file.relative_to(base))
            _link(private / (voice + '.refpack'), view / 'voices' / (voice + '.refpack'))
            yield {'model_directory':name, 'engine_path':manager.paths('tts-engine')['engine']}
