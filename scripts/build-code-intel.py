"""Build the code intelligence helper into the desktop packaging directory."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
manifest = ROOT / "native/code-intel/Cargo.toml"
output = ROOT / "build/code-intel"
cargo = os.environ.get("CARGO") or shutil.which("cargo")
if not cargo:
    raise SystemExit("Cargo is required to build the code intelligence helper (Rust 1.88 or later).")
executable = "umeko-code-intel.exe" if sys.platform == "win32" else "umeko-code-intel"
subprocess.run([cargo, "build", "--release", "--locked", "--manifest-path", str(manifest),
                "--target-dir", str(output / "target")], check=True, cwd=ROOT)
shutil.copy2(output / "target/release" / executable, output / executable)
