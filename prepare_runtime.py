"""Prepare the full Pi Coding Agent after npm ci --prefix runtime."""
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
from app.pi_runtime import node_executable, project_runtime, verify_runtime, RELEASE_NAME

root = Path(__file__).resolve().parent
target = root / "runtime/releases" / RELEASE_NAME
if not target.exists():
    with TemporaryDirectory() as bundle:
        subprocess.run([node_executable(), str(root / "runtime/bundle-typebox.mjs"), bundle], check=True)
        project_runtime(root / "runtime", target, typebox_bundle=Path(bundle))
verify_runtime(target, root / "runtime/bridge.mjs")
print("Pi runtime verified:", target)
# The formula service ships as one bundled file next to the other runtime scripts.
subprocess.run([node_executable(), str(root / "runtime/math/build.mjs")], check=True)
print("Formula service bundled:", root / "runtime/math-service.mjs")
subprocess.run([node_executable(), str(root / "runtime/mermaid/build.mjs")], check=True)
print("Diagram service bundled:", root / "runtime/mermaid-service.cjs")
