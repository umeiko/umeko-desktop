"""Build the async Rust transcript worker into the desktop packaging directory."""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
manifest = ROOT / "native/transcript-worker/Cargo.toml"
output = ROOT / "build/transcript-worker"
cargo = shutil.which("cargo")
if not cargo:
    raise SystemExit("Cargo is required to build the transcript worker.")
executable = "umeko-transcript-worker.exe" if sys.platform == "win32" else "umeko-transcript-worker"
subprocess.run([cargo, "build", "--release", "--locked", "--manifest-path", str(manifest),
                "--target-dir", str(output / "target")], check=True, cwd=ROOT)
shutil.copy2(output / "target/release" / executable, output / executable)
