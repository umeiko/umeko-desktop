"""Build the native system snapshot collector for desktop packaging."""

from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
manifest = ROOT / "native/system-snapshot/Cargo.toml"
output = ROOT / "build/system-snapshot"
cargo = shutil.which("cargo")
rustc = shutil.which("rustc")
if not cargo or not rustc:
    raise SystemExit("构建系统信息采集程序需要 Rust 1.95 或更新版本。")
subprocess.run([rustc, "--version"], check=True)
executable = "umeko-system-snapshot.exe" if sys.platform == "win32" else "umeko-system-snapshot"
subprocess.run([cargo, "build", "--release", "--locked", "--manifest-path", str(manifest),
                "--target-dir", str(output / "target")], check=True, cwd=ROOT)
shutil.copy2(output / "target/release" / executable, output / executable)
