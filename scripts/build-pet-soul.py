"""Build the local Rust pet-soul library for previews and desktop packages."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, default=ROOT / 'build/pet-soul')
parser.add_argument('--optional', action='store_true', help='keep source setup usable without Rust')
args = parser.parse_args()
args.output.mkdir(parents=True, exist_ok=True)
target = (args.output / 'target').resolve()
name = (
    'umeko_pet_soul.dll'
    if sys.platform == 'win32'
    else 'libumeko_pet_soul.dylib'
    if sys.platform == 'darwin'
    else 'libumeko_pet_soul.so'
)
try:
    subprocess.run(
        [
            'cargo',
            'build',
            '--release',
            '--locked',
            '--manifest-path',
            str(ROOT / 'native/pet-soul/Cargo.toml'),
            '--target-dir',
            str(target),
        ],
        cwd=ROOT,
        check=True,
    )
    src = target / 'release' / name
    dst = args.output / name
    try:
        shutil.copy2(src, dst)
    except PermissionError:
        stale = args.output / (name + '.old')
        try:
            if stale.exists():
                stale.unlink()
        except OSError:
            stale = args.output / f'{name}.{os.getpid()}.old'
        dst.rename(stale)
        shutil.copy2(src, dst)
except (OSError, subprocess.CalledProcessError) as error:
    if not args.optional:
        raise
    print(f'Source setup skipped the Rust pet soul library: {error}', file=sys.stderr)
