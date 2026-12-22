"""Locate pre-library generation assets without moving or importing them."""
from contextlib import suppress
import json
from pathlib import Path
from stat import S_ISREG

from .haidass_assets import assets_directory as asr_assets_directory, installed_directory as asr_imported
from .local_generation_assets import ASR, IMAGE, IMAGE_ASSET_VERSIONS, TTS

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


def scan_generation_assets(profile, plugins, accounts, snapshot):
    """Report paths the installed providers already know how to open."""
    sources = {}
    platform = snapshot['platform']
    target = platform.replace('-x64', '-x86_64')
    voice_ids = {row['id'] for row in snapshot['assets'] if row['id'].startswith('tts-')}
    image_rows = {row['id']: row for row in snapshot['assets'] if row['id'].startswith('image-q8-')}
    for account in accounts:
        plugin = account.get('pluginId')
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


def _unlink_regular(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        path.unlink()
        return True
    except OSError:
        return False


def _prune_empty_dirs(start: Path, stop: Path | None = None):
    current = start
    while True:
        try:
            if current.is_symlink() or not current.is_dir():
                break
            current.rmdir()
        except OSError:
            break
        if stop is not None and current == stop:
            break
        parent = current.parent
        if parent == current:
            break
        current = parent


def remove_legacy_asset(asset_id: str, legacy_paths: dict, *, profile: Path | None = None) -> int:
    """Remove only the files owned by a discovered legacy asset; never touch unrelated files."""
    if not isinstance(legacy_paths, dict) or not legacy_paths:
        raise ValueError('没有可删除的旧版文件')
    anchor, raw = next(iter(legacy_paths.items()))
    target = _local(raw)
    if target is None or target.is_symlink() or not target.exists():
        raise ValueError('找不到旧版文件，请刷新后重试')
    removed = 0
    stop_dir = profile.resolve() if profile is not None else None
    asr_dir = asr_assets_directory(profile).resolve() if profile is not None else None

    if asset_id == 'tts-shared' and anchor == 'models' and target.is_dir():
        for rel in TTS_SHARED_FILES:
            if _unlink_regular(target / rel):
                removed += 1
        for sub in ('base', 'langs', 'voices'):
            _prune_empty_dirs(target / sub, target)
        _prune_empty_dirs(target, target)
    elif asset_id == 'asr-weights' and anchor == 'models' and target.is_dir():
        for child in list(target.iterdir()):
            if _unlink_regular(child):
                removed += 1
        _prune_empty_dirs(target, stop_dir or target)
        if asr_dir is not None:
            pointer = asr_dir / 'weights.txt'
            if pointer.is_file():
                with suppress(OSError):
                    sha = pointer.read_text(encoding='ascii').strip()
                    if (asr_dir / 'weights' / sha) == target.resolve() and not target.exists():
                        pointer.unlink(missing_ok=True)
    else:
        if _unlink_regular(target):
            removed += 1
        if asset_id == 'asr-engine' and anchor == 'engine':
            for runtime in ASR_WINDOWS_RUNTIMES:
                if _unlink_regular(target.parent / runtime):
                    removed += 1
            if asr_dir is not None:
                pointer = asr_dir / 'engine.txt'
                if pointer.is_file():
                    with suppress(OSError):
                        sha = pointer.read_text(encoding='ascii').strip()
                        if (asr_dir / 'engine' / sha) == target.parent.resolve():
                            pointer.unlink(missing_ok=True)
        parent = target.parent
        if stop_dir is not None:
            with suppress(OSError, ValueError):
                if parent.resolve().is_relative_to(stop_dir):
                    _prune_empty_dirs(parent, stop_dir)
    if not removed:
        raise ValueError('旧版文件删除失败，请检查文件是否被占用')
    return removed
