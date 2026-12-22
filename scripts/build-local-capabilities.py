"""Build the desktop's standalone native asset manager."""
from argparse import ArgumentParser
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
output = root / 'build/local-capabilities'
parser = ArgumentParser()
parser.add_argument('--target-dir', type=Path, default=output / 'target')
args = parser.parse_args()
target = args.target_dir.resolve()
manifest = root / 'native/local-capabilities/Cargo.toml'
binary = 'umeko-local-capabilities' + ('.exe' if sys.platform == 'win32' else '')
subprocess.run(['cargo', 'build', '--release', '--locked', '--manifest-path', str(manifest),
                '--target-dir', str(target)], check=True, cwd=root)
output.mkdir(parents=True, exist_ok=True)
shutil.copy2(target / 'release' / binary, output / binary)

if sys.platform == "win32":
    shutil.copy2(target / "release/umeko-data-launcher.exe", output / "umeko-data-launcher.exe")
