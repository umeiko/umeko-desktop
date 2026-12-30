"""Locate pre-library generation assets without moving or importing them."""
from contextlib import suppress
import errno
import json
import os
from pathlib import Path
import shutil
from stat import FILE_ATTRIBUTE_REPARSE_POINT, S_ISREG
import tempfile
from threading import Lock

from .haidass_assets import assets_directory as asr_assets_directory, installed_directory as asr_imported
from .local_generation_assets import ASR, IMAGE, IMAGE_ASSET_VERSIONS, TTS
from .multimodal_settings import IRODORI_TTS
from .capability_errors import FILE_IN_USE, NativeCapabilityError

TTS_SHARED_FILES = (
    'voices/base-v2proplus.gsvpack', 'base/bert-zh-int8.gsvpack', 'base/symbols_v2.json',
    'langs/lang-zh.gsvpack', 'langs/lang-en.gsvpack', 'langs/lang-ja.gsvpack',
)
ASR_WINDOWS_RUNTIMES = (
    'sherpa-onnx-c-api.dll', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll',
)


def _local(value):
    if not isinstance(value, str) or not value:
        return None
    with suppress(OSError, ValueError, RuntimeError):
        path = Path(value.strip().strip('"')).expanduser()
        if path.is_absolute() and not str(path).startswith(('//', '\\\\')):
            return path
    return None


def _file(path, size=None):
    with suppress(OSError, ValueError):
        info = path.stat()
        return S_ISREG(info.st_mode) and info.st_size > 0 and (size is None or info.st_size == size)
    return False


def _metadata(package):
    try:
        with (package / 'assets.json').open(encoding='utf-8') as stream:
            value = json.loads(stream.read(128 * 1024))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _archive(configured, folders, spec):
    name = spec['archive']
    for path in configured:
        if path is not None:
            if path.name == name and _file(path, spec['archiveBytes']):
                return path
            if _file(path / name, spec['archiveBytes']):
                return path / name
    return next((folder / name for folder in folders if _file(folder / name, spec['archiveBytes'])), None)


def _asr(sources, package, state, secrets, profile, target):
    metadata = _metadata(package)
    engine = metadata.get('engines', {}).get(target, {})
    weights = metadata.get('weights', {})
    if not engine or not weights:
        return
    custom_engine = _local(secrets.get('engine_path'))
    custom_weights = _local(secrets.get('model_directory'))
    imported_engine = asr_imported(profile, 'engine')
    imported_weights = asr_imported(profile, 'weights')
    exe, model = engine['executable'], weights['modelId']
    engines = [state / ('engine-' + metadata['engineVersion']) / exe]
    if imported_engine:
        engines.insert(0, imported_engine / exe)
    if custom_weights:
        engines[:0] = [custom_weights / exe, custom_weights.parent / 'engines' / target / exe]
    if custom_engine:
        engines[:0] = [custom_engine, custom_engine / exe, custom_engine / engine['archiveStem'] / exe]
    for path in engines:
        if (path.name == exe and _file(path, engine['executableBytes'])
                and all(_file(path.parent / name) for name in engine['runtimes'])):
            sources.setdefault('asr-engine', {'engine': str(path)})
            break
    else:
        if archive := _archive((custom_engine, custom_weights), (state / 'archives', state), engine):
            sources.setdefault('asr-engine', {'archive': str(archive)})
    directories = [state / ('weights-' + metadata['weightsRelease']) / model]
    if imported_weights:
        directories.insert(0, imported_weights)
    if custom_weights:
        directories[:0] = [custom_weights, custom_weights / model, custom_weights / 'weights' / model]
    for path in directories:
        if all(_file(path / name, info['bytes']) for name, info in weights['files'].items()):
            sources.setdefault('asr-weights', {'models': str(path)})
            break
    else:
        folders = [state / 'archives', state / ('weights-' + metadata['weightsRelease']), state]
        if custom_weights:
            folders.insert(0, custom_weights / 'weights')
        if archive := _archive((custom_weights,), folders, weights):
            sources.setdefault('asr-weights', {'archive': str(archive)})


def _tts(sources, state, secrets, target, ids):
    paths = secrets.get('local_tts_paths') or secrets.get('credentials', {})
    directory = _local(paths.get('model_directory')) or state / 'runtime-v0.1.0'
    name = 'umeko-local.exe' if target.startswith('windows-') else 'umeko-local'
    engine = _local(paths.get('engine_path')) or directory / name
    if _file(engine):
        sources.setdefault('tts-engine', {'engine': str(engine)})
    if all(_file(directory / name) for name in TTS_SHARED_FILES):
        sources.setdefault('tts-shared', {'models': str(directory)})
    for identifier in ids - {'tts-shared', 'tts-engine'}:
        name = identifier.removeprefix('tts-').replace('-', '_')
        for extension in ('.refpack', '.gsvpack'):
            voice = directory / 'voices' / (name + extension)
            if _file(voice):
                sources.setdefault(identifier, {'voice': str(voice)})
                break


def _image(sources, package, state, secrets, target):
    metadata = _metadata(package)
    engine = metadata.get('engines', {}).get(target, {}).get('name')
    if engine:
        for path in (state / engine, package / 'engines' / target / engine):
            if _file(path):
                sources.setdefault('image-q8-engine', {'engine': str(path)})
                break
    archives = _local(secrets.get('archive_dir')) or state / 'weight-archives'
    for spec in metadata.get('weights', ()):
        identifier = {'haidass-q8.himg': 'image-q8-main',
                      'haidass-q8-writing.himg': 'image-q8-writing'}.get(spec['model'])
        if identifier is None:
            continue
        model = state / 'weights-v0.1.0-q8' / spec['model']
        archive = archives / spec['archive']
        if _file(model, spec['modelBytes']):
            sources.setdefault(identifier, {'model': str(model)})
        elif _file(archive, spec['archiveBytes']):
            sources.setdefault(identifier, {'archive': str(archive)})


_cleanup_lock = Lock()
_pending_cleanup = {}


def _pending_paths(index):
    try:
        paths = json.loads(index.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return set()
    if not isinstance(paths, list):
        return set()
    return {Path(raw) for raw in paths if isinstance(raw, str) and '\0' not in raw}


def _valid_stage(stage):
    try:
        return (stage.is_absolute() and '..' not in stage.parts
                and stage.name.startswith('.umeko-legacy-trash-') and stage.is_dir()
                and not any(_redirected(path) for path in (stage, *stage.parents)))
    except (OSError, ValueError):
        return False


def _save_pending(index, paths):
    if not paths:
        index.unlink(missing_ok=True)
        return
    index.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=index.parent, delete=False, mode='w', encoding='utf-8') as stream:
        temp = Path(stream.name)
        json.dump(sorted(map(str, paths)), stream)
    try:
        os.replace(temp, index)
    finally:
        temp.unlink(missing_ok=True)


def _sweep_pending(profile):
    index = Path(profile) / 'legacy-trash-pending.json'
    with _cleanup_lock:
        candidates = _pending_paths(index) | _pending_cleanup.pop(index, set())
        candidates.update(_pending_cleanup.pop(None, set()))
        remaining = {stage for stage in candidates if _valid_stage(stage) and _cleanup_staged(stage)}
        if remaining:
            _pending_cleanup[index] = remaining
        if candidates or index.exists():
            with suppress(OSError):
                _save_pending(index, remaining)


def _irodori(sources, state, rows):
    # Migration and removal consume their sources. Only offer plugin-owned
    # raw downloads, never arbitrary paths from a user's irodori.json.
    for key, relative in (
        ('irodori-zh', 'Irodori-TTS-v5-Small-ZH/model.safetensors'),
        ('irodori-ja', 'Irodori-TTS-v5-Small-MF/model.safetensors'),
        ('irodori-codec', 'Semantic-DACVAE-Japanese-32dim/weights.pth'),
    ):
        row = rows.get(key)
        if not row or row.get('state') in ('installed', 'bundled'):
            continue
        for folder in (state, state / 'models'):
            path = folder / relative
            if (not any(_redirected(part) for part in (state, folder, path.parent, path))
                    and _file(path, (row.get('source') or {}).get('bytes', row.get('downloadBytes')) or None)):
                sources.setdefault(key, {'archive': str(path)})
                break


def scan_generation_assets(profile, plugins, accounts, snapshot):
    """Report paths the installed providers already know how to open."""
    _sweep_pending(profile)
    sources = {}
    platform = snapshot['platform']
    target = platform.replace('-x64', '-x86_64')
    voice_ids = {row['id'] for row in snapshot['assets'] if row['id'].startswith('tts-')}
    image_rows = {row['id']: row for row in snapshot['assets'] if row['id'].startswith('image-q8-')}
    for account in accounts:
        plugin = account.get('pluginId')
        if plugin == IRODORI_TTS:
            with suppress(OSError, ValueError, KeyError):
                _irodori(sources, plugins._state_path(account['id']), {r['id']: r for r in snapshot['assets']})
            continue
        if plugin not in (ASR, TTS, IMAGE):
            continue
        with suppress(OSError, ValueError, RuntimeError, AttributeError, KeyError, TypeError):
            identifier = account['id']
            package = plugins._package_path(account)
            if not package.is_dir():
                continue
            state = plugins._state_path(identifier)
            secrets = plugins._secrets(identifier)
            if plugin == ASR:
                _asr(sources, package, state, secrets, profile, target)
            elif plugin == TTS:
                _tts(sources, state, secrets, target, voice_ids)
            else:
                image_paths = {}
                versions = IMAGE_ASSET_VERSIONS.get(account.get('pluginVersion'))
                _image(image_paths, package, state, secrets, target)
                for asset_id, paths in image_paths.items():
                    row = image_rows.get(asset_id, {})
                    version = row.get('version')
                    version_index = 0 if asset_id == 'image-q8-engine' else 1
                    if row.get('state') != 'installed' and (not version or versions and versions[version_index] == version):
                        sources.setdefault(asset_id, paths)
    return sources


def _redirected(path: Path) -> bool:
    return path.is_symlink() or (os.name == 'nt' and path.exists() and
                                 bool(path.lstat().st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT))


def _prune_empty_dirs(start: Path, stop: Path | None = None):
    current = start
    while True:
        try:
            if current.is_symlink() or not current.is_dir():
                break
            current.rmdir()
        except OSError:
            break
        if stop is not None and current.parent == stop:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent


class LegacyRemovalResult(dict):
    """Mapping result that remains comparable to the historical removal count."""

    def __init__(self, removed: int, cleanup_pending: bool = False):
        super().__init__(removed=removed, cleanupPending=bool(cleanup_pending))
        self.removed = removed
        self.cleanup_pending = bool(cleanup_pending)

    def __int__(self):
        return self.removed

    def __eq__(self, other):
        if isinstance(other, int):
            return self.removed == other
        return super().__eq__(other)


def _stage_owned_files(items: list[Path]) -> Path:
    stage = Path(tempfile.mkdtemp(prefix='.umeko-legacy-trash-', dir=items[0].parent))
    moved = []
    try:
        for index, source in enumerate(items):
            destination = stage / str(index)
            os.replace(source, destination)
            moved.append((source, destination))
    except OSError as error:
        failures = []
        for original, staged in reversed(moved):
            try:
                os.replace(staged, original)
            except OSError as failure:
                failures.append(str(failure))
        if failures:
            raise NativeCapabilityError('rollback_failed', f'{stage}: {failures}') from error
        with suppress(OSError):
            stage.rmdir()
        if getattr(error, 'winerror', None) in (32, 33, 170) or error.errno == errno.EBUSY:
            raise NativeCapabilityError('in_use', FILE_IN_USE) from error
        code = 'permission_denied' if isinstance(error, PermissionError) else 'remove_failed'
        raise NativeCapabilityError(code, str(error)) from error
    return stage


def _cleanup_staged(stage: Path) -> bool:
    try:
        shutil.rmtree(stage)
    except FileNotFoundError:
        return False
    except OSError:
        # The files have already left the live user directory. Keep the trash
        # for a later opportunistic cleanup rather than restoring half a batch.
        return True
    return False


def remove_legacy_asset(asset_id: str, legacy_paths: dict, *, profile: Path | None = None) -> LegacyRemovalResult:
    """Remove only the files owned by a discovered legacy asset; never touch unrelated files."""
    if not isinstance(legacy_paths, dict) or not legacy_paths:
        raise ValueError('没有可删除的旧版文件')
    anchor, raw = next(iter(legacy_paths.items()))
    target = _local(raw)
    if target is None or _redirected(target) or not target.exists():
        raise ValueError('找不到旧版文件，请刷新后重试')
    owned: list[Path] = []
    stop_dir = profile.resolve() if profile is not None else None
    asr_dir = asr_assets_directory(profile).resolve() if profile is not None else None

    if asset_id == 'tts-shared' and anchor == 'models' and target.is_dir():
        for rel in TTS_SHARED_FILES:
            path = target / rel
            if _redirected(path.parent):
                raise ValueError('找不到旧版文件，请刷新后重试')
            if path.is_file() and not path.is_symlink():
                owned.append(path)
    elif asset_id == 'asr-weights' and anchor == 'models' and target.is_dir():
        for child in list(target.iterdir()):
            if child.is_file() and not child.is_symlink():
                owned.append(child)
        if asr_dir is not None:
            pointer = asr_dir / 'weights.txt'
            if pointer.is_file():
                with suppress(OSError):
                    sha = pointer.read_text(encoding='ascii').strip()
                    if (asr_dir / 'weights' / sha) == target.resolve():
                        owned.append(pointer)
    else:
        if target.is_file() and not target.is_symlink():
            owned.append(target)
        if asset_id == 'asr-engine' and anchor == 'engine':
            for runtime in ASR_WINDOWS_RUNTIMES:
                path = target.parent / runtime
                if path.is_file() and not path.is_symlink() and path != target:
                    owned.append(path)
            if asr_dir is not None:
                pointer = asr_dir / 'engine.txt'
                if pointer.is_file():
                    with suppress(OSError):
                        sha = pointer.read_text(encoding='ascii').strip()
                        if (asr_dir / 'engine' / sha) == target.parent.resolve():
                            owned.append(pointer)
    if not owned:
        raise ValueError('旧版文件删除失败，请检查文件是否被占用')

    # Stage only owned files. Shared user directories remain in place so that
    # sibling assets cannot be damaged by another asset's removal.
    if any(_redirected(item) for item in owned):
        raise ValueError('找不到旧版文件，请刷新后重试')
    stage = _stage_owned_files(owned)
    cleanup_pending = _cleanup_staged(stage)
    if cleanup_pending:
        with _cleanup_lock:
            index = Path(profile) / 'legacy-trash-pending.json' if profile is not None else None
            _pending_cleanup.setdefault(index, set()).add(stage)
            if index is not None:
                with suppress(OSError):
                    _save_pending(index, _pending_paths(index) | {stage})
    removed = len(owned)
    for path in owned:
        parent = path.parent
        if stop_dir is not None:
            with suppress(OSError, ValueError):
                if stop_dir in parent.resolve().parents:
                    _prune_empty_dirs(parent, stop_dir)
    return LegacyRemovalResult(removed, cleanup_pending)
