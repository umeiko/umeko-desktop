"""Build a self-contained Windows Installer package from the verified portable bundle."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
WIX_URL = 'https://github.com/wixtoolset/wix/releases/download/v5.0.2/wix-cli-x64.msi'
WIX_SHA256 = '097383b2773bdd3d76a6a2cd3f4de6357bae59172e1b6fa5ad87ce062074e8d0'
MARKER = 'umeko-msi.txt'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def extract_msi(package, target):
    """An administrative image unpacks the MSI without installing it on the builder."""
    msiexec = Path(os.environ['SystemRoot']) / 'System32/msiexec.exe'
    subprocess.run([str(msiexec), '/a', str(package), '/qn', '/norestart', f'TARGETDIR={target}'],
                   check=True, timeout=600)


def prepare_wix(tools):
    # Extract the pinned, standalone compiler locally. No global SDK or PATH change.
    tools.mkdir(parents=True, exist_ok=True)
    package = tools / 'wix-cli-x64.msi'
    if not package.is_file() or digest(package) != WIX_SHA256:
        with urllib.request.urlopen(WIX_URL, timeout=120) as response, package.open('wb') as stream:
            shutil.copyfileobj(response, stream)
    if digest(package) != WIX_SHA256:
        raise ValueError('WiX compiler package checksum mismatch')
    extract_msi(package, tools / 'compiler')
    return tools / 'compiler/PFiles64/WiX Toolset v5.0/bin/wix.exe'


def verify_payload(bundle, installed, marker):
    expected = {p.relative_to(bundle): p for p in bundle.rglob('*') if p.is_file()}
    expected[Path(MARKER)] = marker
    actual = {p.relative_to(installed) for p in installed.rglob('*') if p.is_file()}
    if expected.keys() != actual:
        raise ValueError(f'MSI file list differs from the bundle: {next(iter(actual ^ expected.keys()))}')
    for relative, original in expected.items():
        if digest(installed / relative) != digest(original):
            raise ValueError(f'MSI payload differs from the bundle: {relative}')


def create_msi(bundle, output, version):
    bundle, output = bundle.resolve(), output.resolve()
    if not (bundle / 'Umeko.exe').is_file() or (bundle / MARKER).exists():
        raise ValueError('Expected a portable Umeko bundle')
    wix = prepare_wix(ROOT / 'build/wix-5.0.2')
    # Keep the image root short for nested Node dependencies under MAX_PATH.
    with tempfile.TemporaryDirectory(prefix='m') as temporary:
        work = Path(temporary).resolve()
        marker = work / MARKER
        marker.write_text('Managed by Windows Installer. Use the latest Umeko MSI to upgrade.\n', encoding='ascii')
        subprocess.run([str(wix), 'build', '-arch', 'x64', '-pdbtype', 'none',
                        '-d', f'Bundle={bundle}', '-d', f'Version={version}', '-d', f'Marker={marker}',
                        '-d', f'AppIcon={ROOT / "app/icons/app.ico"}',
                        '-o', str(output), str(ROOT / 'scripts/umeko-windows.wxs')],
                       check=True, timeout=900)
        extract_msi(output, work)
        verify_payload(bundle, work / 'PFiles64/Umeko', marker)
    checksum = digest(output)
    output.with_name(output.name + '.sha256').write_text(
        f'{checksum}  {output.name}\n', encoding='ascii', newline='\n')
    return {'name': output.name, 'sha256': checksum, 'bytes': output.stat().st_size}
