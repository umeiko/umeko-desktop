"""Build the resident command host into the desktop packaging directory."""
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
manifest = ROOT / "native/command-host/Cargo.toml"
output = ROOT / "build/command-host"
cargo = shutil.which("cargo")
if not cargo:
    raise SystemExit("Cargo is required to build the resident command host (Rust 1.88 or later).")
executable = "umeko-command-host.exe" if sys.platform == "win32" else "umeko-command-host"
subprocess.run([cargo, "build", "--release", "--locked", "--manifest-path", str(manifest),
                "--target-dir", str(output / "target")], check=True, cwd=ROOT)
shutil.copy2(output / "target/release" / executable, output / executable)
