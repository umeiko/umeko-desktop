"""Install the upstream Haidass engine and weights independently of the provider."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import sys
import tarfile
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path

MODEL = 'x-asr-zh-en-480ms-punct-int8'
WEIGHTS = ('encoder.int8.onnx', 'decoder.onnx', 'joiner.int8.onnx', 'tokens.txt', 'bpe.model')
ASSET_LIMIT = 512 * 1024 * 1024


def platform_assets():
    machine = platform.machine().lower()
    if sys.platform == 'darwin':
        platform_id = {'arm64': 'aarch64', 'x86_64': 'x86_64'}.get(machine)
        if platform_id:
            return platform_id + '-apple-darwin', ('haidass-asr',)
    if machine in ('x86_64', 'amd64'):
        if sys.platform == 'win32':
            return 'x86_64-pc-windows-msvc', (
                'haidass-asr.exe', 'sherpa-onnx-c-api.dll', 'onnxruntime.dll', 'onnxruntime_providers_shared.dll')
        if sys.platform.startswith('linux'):
            return 'x86_64-unknown-linux-gnu', ('haidass-asr', 'libsherpa-onnx-c-api.so', 'libonnxruntime.so')
    raise ValueError('此平台没有 Haidass ASR 引擎包')


def assets_directory(profile):
    return profile / 'model-assets' / 'haidass-asr'


def installed(profile, kind):
    root = assets_directory(profile)
    try:
        sha = (root / (kind + '.txt')).read_text(encoding='ascii').strip()
        return bool(re.fullmatch(r'[a-f0-9]{64}', sha) and (root / kind / sha).is_dir())
    except (OSError, ValueError):
        return False


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


@contextmanager
def archive_files(path):
    if path.suffix.lower() == '.zip':
        with zipfile.ZipFile(path) as source:
            yield {entry.filename: (entry.file_size, lambda entry=entry: source.open(entry))
                   for entry in source.infolist() if not entry.is_dir()
                   and (entry.external_attr >> 16) & 0o170000 in (0, 0o100000)}
    else:
        with tarfile.open(path, 'r:gz') as source:
            yield {member.name: (member.size, lambda member=member: source.extractfile(member))
                   for member in source.getmembers() if member.isfile()}


def install(profile: Path, kind: str, archive: Path):
    if kind not in ('engine', 'weights') or not archive.is_file() or archive.stat().st_size > ASSET_LIMIT:
        raise ValueError('Haidass 资产包无效或过大')
    if kind == 'weights':
        stem, required = MODEL, (*WEIGHTS, 'weights-manifest.json')
        if archive.suffix.lower() != '.zip':
            raise ValueError('请选择 Haidass 权重 ZIP')
    else:
        target, required = platform_assets()
        match = re.fullmatch(r'(haidass-asr-v\d+\.\d+\.\d+-' + re.escape(target) + r')\.(?:tar\.gz|zip)', archive.name)
        if not match:
            raise ValueError('请选择当前平台的 Haidass 引擎包')
        stem = match[1]
    revision = digest(archive)
    checksum = archive.with_name(archive.name + '.sha256')
    if checksum.is_file() and checksum.read_text(encoding='ascii').split()[:1] != [revision]:
        raise ValueError('Haidass 资产包 SHA-256 不匹配')
    root = assets_directory(profile)
    destination = root / kind / revision
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='import-', dir=root) as folder:
        staging = Path(folder) / kind
        staging.mkdir()
        if not destination.is_dir():
            try:
                with archive_files(archive) as members:
                    selected = {name: members.get(stem + '/' + name) for name in required}
                    for name in ('LICENSE.txt', 'NOTICE.txt', 'BUILD-INFO.txt', 'Apache-2.0.txt',
                                 'THIRD-PARTY-NOTICES.txt', 'onnxruntime-LICENSE', 'onnxruntime-ThirdPartyNotices.txt'):
                        if stem + '/' + name in members:
                            selected[name] = members[stem + '/' + name]
                    if any(entry is None for entry in selected.values()) or sum(entry[0] for entry in selected.values()) > ASSET_LIMIT:
                        raise ValueError('Haidass 资产包缺少所需文件或超过大小限制')
                    for name, (_, open_entry) in selected.items():
                        with open_entry() as source, (staging / name).open('wb') as output:
                            shutil.copyfileobj(source, output)
            except (tarfile.TarError, zipfile.BadZipFile):
                raise ValueError('无法读取 Haidass 资产包') from None
            if kind == 'engine':
                (staging / required[0]).chmod(0o755)
            else:
                verify_weights(staging)
            staging.rename(destination)
        pointer = Path(folder) / 'current'
        pointer.write_text(revision + '\n', encoding='ascii')
        os.replace(pointer, root / (kind + '.txt'))


def verify_weights(folder):
    manifest = json.loads((folder / 'weights-manifest.json').read_text(encoding='utf-8'))
    if not isinstance(manifest, dict) or manifest.get('model') != MODEL or manifest.get('schema') != 1:
        raise ValueError('Haidass 权重清单与 X-ASR INT8 模型不匹配')
    files = manifest.get('files', {})
    for name in WEIGHTS:
        path = folder / name
        info = files.get(name, {}) if isinstance(files, dict) else {}
        if not isinstance(info, dict) or info.get('bytes') != path.stat().st_size or info.get('sha256') != digest(path):
            raise ValueError('Haidass 权重校验失败：' + name)
