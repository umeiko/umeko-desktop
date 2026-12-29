"""Build the Ora Agent packaged with the Windows release of Umeko."""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'integrations/ora'
DENO_VERSION = '2.6.8'


def build_ora_plugin(output, version):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = (PLUGIN / 'orax.toml').read_text(encoding='utf-8')
    manifest = f'version = "{version}"\n' + source
    plugin = tomllib.loads(manifest)
    name = f"{plugin['identifier']}-{version}-{plugin['artifact']['target']}.orax"

    npx = shutil.which('npx')
    if npx is None:
        raise RuntimeError('Building the Ora plugin requires the Node.js npm toolchain')
    command = [npx, '--yes', f'deno@{DENO_VERSION}']

    subprocess.run([*command, 'task', 'check'], cwd=PLUGIN, check=True)
    with TemporaryDirectory(prefix='ora-plugin-', dir=output) as directory:
        staging = Path(directory)
        bundle = staging / 'main.js'
        subprocess.run([*command, 'bundle', '--frozen', 'main.ts', '-o', str(bundle)],
                       cwd=PLUGIN, check=True)
        archive = staging / name
        with ZipFile(archive, 'w') as packaged:
            for entry, data in (
                ('orax.toml', manifest.encode('utf-8')),
                ('main.js', bundle.read_bytes()),
                ('README.md', (PLUGIN / 'README.md').read_bytes()),
            ):
                packaged.writestr(ZipInfo(entry), data, compress_type=ZIP_DEFLATED)
        checksum = hashlib.sha256(archive.read_bytes()).hexdigest()
        size = archive.stat().st_size
        archive.replace(output / name)

    (output / (name + '.sha256')).write_text(f'{checksum}  {name}\n', encoding='ascii', newline='\n')
    return {'name': name, 'sha256': checksum, 'size': size}


if __name__ == '__main__':
    sys.path.insert(0, str(ROOT))
    from app.project_info import VERSION

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    print(args.output / build_ora_plugin(args.output, VERSION)['name'])
