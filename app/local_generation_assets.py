"""Adapt the official local Providers to verified desktop-managed assets."""
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from threading import Lock

from umeko_provider_sdk import ProviderError
from .multimodal_settings import QWEN_TTS
from .voice_models import speech_view

ASR = 'haidass-asr'
IMAGE = 'haidass-image-q8'
IMAGE_BF16 = 'haidass-image-bf16'
IMAGE_CAPABILITIES = {IMAGE: 'image-q8', IMAGE_BF16: 'image-bf16'}
TTS = 'umeko-tts-provider'
IMAGE_ASSET_VERSIONS = {
    '0.1.1': ('0.1.0', '0.1.0'),
    '0.1.2': ('0.1.0', '0.1.0'),
    '0.1.3': ('0.1.0', '0.1.0'),
    '0.2.0': ('0.5.0', '0.2.0'),
}
IMAGE_BF16_ASSET_VERSIONS = {'0.4.0': ('0.5.0', '0.2.0')}
_tts_paths = ContextVar('umeko_tts_asset_paths', default=None)


def missing_capability(error, capability, language, voice=''):
    if not str(error).startswith('MODEL_NOT_READY'):
        return None
    subject = capability + (f' · {voice}' if voice else '')
    if language == 'en':
        return ProviderError(f'MODEL_NOT_READY: Prepare {subject} in Settings → Agent → Umeko Desktop → Local capability manager. '
                             f'Use umeko_desktop localCapabilities.get with id {capability} for asset IDs and status.')
    return ProviderError(f'MODEL_NOT_READY: 请到设置 → Agent → Umeko Desktop → 本地能力管理准备 {subject}。'
                         f'可通过 umeko_desktop 的 localCapabilities.get 查询 {capability} 的资产 ID 和状态。')


class ManagedProviderSecrets:
    def __init__(self, secrets, assets, plugin):
        self.secrets = secrets
        self.assets = assets
        self.plugin = plugin

    def get(self, key, default=None):
        saved = self.secrets.get(key, default)
        if self.plugin == ASR and not saved:
            if key == 'engine_path':
                return self.assets.paths('asr-engine').get('engine', saved)
            if key == 'model_directory':
                return self.assets.paths('asr-weights').get('models', saved)
        if self.plugin == TTS and key == 'local_tts_paths' and _tts_paths.get():
            return {**(saved or {}), **_tts_paths.get()}
        if self.plugin == QWEN_TTS and key in (_tts_paths.get() or {}):
            return _tts_paths.get()[key]
        return saved

    def set(self, key, value):
        return self.secrets.set(key, value)

    def delete(self, key):
        return self.secrets.delete(key)


class ManagedImageWeights:
    def __init__(self, original, model, writing):
        self.original = original
        self.files = {path.name: path for path in (Path(model), Path(writing))}

    def archive_dir(self, value):
        return self.original.archive_dir(value)

    def status(self, zh, en):
        self.original.status(zh, en)

    def path(self, asset):
        return self.files[asset['model']]

    def check_available(self, _folder):
        if not self.ready():
            raise ProviderError('MODEL_NOT_READY: Managed image weights are missing')

    def ready(self):
        return all(path.is_file() for path in self.files.values())

    def install(self, folder):
        self.check_available(folder)


@contextmanager
def _image_seed(client, seed):
    """Pinned Haidass providers replace parameters.seed with random CLI arguments."""
    run = getattr(client, 'run_engine', None)
    if seed is None or not callable(run):
        yield
        return
    index = 0

    def run_seeded(command):
        nonlocal index
        # Only change the engine flag, never prompt text after the -- delimiter.
        args = list(command)
        if len(args) >= 4 and args[-4] == '--seed' and args[-2] == '--':
            args[-3] = str((seed + index) % (2**31))
            index += 1
        return run(args)

    # Only this client, for the duration of its locked generation. Core ML
    # fallback inside run_engine receives the same arguments as its first try.
    had_override = 'run_engine' in vars(client)
    client.run_engine = run_seeded
    try:
        yield
    finally:
        if had_override:
            client.run_engine = run
        else:
            del client.run_engine


class ManagedGeneration:
    def __init__(self, assets):
        self.assets = assets
        self._image_lock = Lock()

    @contextmanager
    def use(self, plugin, version, client, credentials, parameters, *, managed=False, account_id=''):
        voice = str(parameters.get('voice') or '')
        if managed and (plugin == QWEN_TTS or (plugin == TTS and voice.startswith('clone_'))):
            direct = plugin == QWEN_TTS and getattr(client, 'supports_managed_gguf_paths', False) is True
            with speech_view(self.assets, plugin, account_id, voice, direct_gguf=direct) as paths:
                token = _tts_paths.set(paths)
                try:
                    yield
                finally:
                    _tts_paths.reset(token)
            return
        if plugin == TTS:
            selected = {}
            engine = self.assets.paths('tts-engine').get('engine')
            if engine and not credentials.get('engine_path'):
                selected['engine_path'] = engine
            voice = str(parameters.get('voice') or 'narrator_female')
            voice_asset = 'tts-' + voice.replace('_', '-')
            if (not credentials.get('model_directory') and self.assets.paths('tts-shared')
                    and self.assets.paths(voice_asset)):
                selected['model_directory'] = self.assets.tts_directory(voice_asset)
            token = _tts_paths.set(selected)
            try:
                yield
            finally:
                _tts_paths.reset(token)
            return
        versions = IMAGE_BF16_ASSET_VERSIONS if plugin == IMAGE_BF16 else IMAGE_ASSET_VERSIONS
        if plugin not in IMAGE_CAPABILITIES or version not in versions or not (
            hasattr(client, 'weights') and callable(getattr(client, 'engine', None))
        ):
            yield
            return
        engine_version, weights_version = versions[version]
        capability = IMAGE_CAPABILITIES[plugin]
        main_asset = 'image-bf16-part2' if plugin == IMAGE_BF16 else 'image-q8-main'
        with self._image_lock, _image_seed(client, parameters.get('seed')):
            engine = self.assets.paths(f'{capability}-engine', version=engine_version).get('engine')
            main = self.assets.paths(main_asset, version=weights_version).get('model')
            writing = self.assets.paths(f'{capability}-writing', version=weights_version).get('model')
            if not (main and writing) or (credentials.get('archive_dir') and not managed):
                if managed and plugin == IMAGE_BF16:
                    raise ProviderError('MODEL_NOT_READY: Managed BF16 image weights are missing')
                yield
                return
            original_weights, original_engine = client.weights, client.engine
            client.weights = ManagedImageWeights(original_weights, main, writing)
            if engine:
                client.engine = lambda: Path(engine)
            try:
                yield
            finally:
                client.weights = original_weights
                if engine:
                    client.engine = original_engine
