"""Build the local Bibibobo library for previews and desktop packages."""

import argparse
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output', type=Path, default=ROOT / 'build/pet-speech')
parser.add_argument('--optional', action='store_true', help='keep source setup usable without Rust')
args = parser.parse_args()
target = (args.output / 'target').resolve()
name = ('umeko_pet_speech.dll' if sys.platform == 'win32' else
        'libumeko_pet_speech.dylib' if sys.platform == 'darwin' else 'libumeko_pet_speech.so')
try:
    subprocess.run(['cargo', 'build', '--release', '--locked',
                    '--manifest-path', str(ROOT / 'native/pet-speech/Cargo.toml'),
                    '--target-dir', str(target)], cwd=ROOT, check=True)
    shutil.copy2(target / 'release' / name, args.output / name)
except (OSError, subprocess.CalledProcessError) as error:
    if not args.optional:
        raise
    print(f'Source setup skipped the Rust pet speech library: {error}', file=sys.stderr)
