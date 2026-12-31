"""Prepare the full Pi Coding Agent after npm ci --prefix runtime."""
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from app.pi_runtime import (current_subagent_bundle, node_executable, project_runtime,
                            verify_runtime, RELEASE_NAME)


def _cleanup_previous(previous: Path):
    # A Windows reader can outlive publication. Retry on the next reuse.
    try:
        if previous.exists():
            shutil.rmtree(previous)
    except OSError:
        pass


def prepare_release(source: Path):
    target = source / "releases" / RELEASE_NAME
    bridge = source / "bridge.mjs"
    previous = target.with_name(target.name + ".previous")
    if previous.exists() and not target.exists():
        previous.rename(target)
    if current_subagent_bundle(target, bridge):
        verify_runtime(target, bridge)
        _cleanup_previous(previous)
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent, prefix=".prepare-") as temp:
        stage = Path(temp) / RELEASE_NAME
        bundle = Path(temp) / "typebox"
        subprocess.run([node_executable(), str(source / "bundle-typebox.mjs"), str(bundle)], check=True)
        project_runtime(source, stage, typebox_bundle=bundle)
        verify_runtime(stage, bridge)
        if not current_subagent_bundle(stage, bridge):
            raise RuntimeError("Missing or incompatible generated subagent bundle")
        # Windows cannot replace a non-empty directory. Keep the last release
        # recoverable until the verified directory has been published by rename.
        if target.exists():
            if previous.exists():  # Interrupted after publishing an earlier build.
                shutil.rmtree(previous)
            target.rename(previous)
        try:
            stage.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
        _cleanup_previous(previous)
    return target


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    target = prepare_release(root / "runtime")
    if not (target / "code-intel.mjs").is_file():
        raise RuntimeError("Code intelligence bridge missing from runtime")
    print("Pi runtime verified:", target)
    # The formula service ships as one bundled file next to the other runtime scripts.
    subprocess.run([node_executable(), str(root / "runtime/math/build.mjs")], check=True)
    print("Formula service bundled:", root / "runtime/math-service.mjs")
    subprocess.run([node_executable(), str(root / "runtime/mermaid/build.mjs")], check=True)
    print("Diagram service bundled:", root / "runtime/mermaid-service.cjs")
