"""Archive a verified platform bundle, preserving Unix permissions and macOS links."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.project_info import VERSION
from app.sandbox_git_bash import COMPONENT_MANIFEST, component_metadata
from macos_dmg import create_dmg
from macos_signing import configured_signing
from package_size import write_report, markdown
from ora_plugin import build_ora_plugin
from windows_msi import create_msi


def verify_macos_update(archive, bundle, build, checksum):
    """Verify that the updater can install the actual release ZIP with its signature intact."""
    resources = bundle / 'Contents/Frameworks'
    node = resources / 'runtime/node/bin/node'
    worker = resources / 'runtime/update-engine.mjs'
    with TemporaryDirectory(prefix='umeko-update-install-') as directory:
        cache = Path(directory).resolve()
        target = cache / 'installed/Umeko.app'
        executable = target / 'Contents/MacOS/Umeko'
        executable.parent.mkdir(parents=True)
        executable.touch()
        installed_resources = target / 'Contents/Frameworks'
        installed_resources.mkdir()
        (installed_resources / 'build-info.json').write_text('{}', encoding='utf-8')
        parent = subprocess.Popen(['/usr/bin/true'])
        parent.wait(timeout=10)
        job = cache / 'job.json'
        job.write_text(json.dumps({
            'repo': 'umeko-desktop', 'version': 'v' + build['version'],
            'archive': str(archive), 'archiveName': archive.name, 'sha256': checksum,
            'cache': str(cache), 'installDir': str(target), 'executable': str(executable),
            'payloadRelative': 'Umeko.app', 'resourceRelative': 'Contents/Frameworks',
            'parentPid': parent.pid,
        }), encoding='utf-8')
        for mode, state in (('prepare', 'prepared'), ('install', 'complete')):
            if mode == 'install':
                job.with_suffix('.json.commit').touch()
            result = subprocess.run([str(node), str(worker), mode, str(job)], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, encoding='utf-8', timeout=420 if mode == 'install' else 240)
            events = [json.loads(line) for line in result.stdout.splitlines()]
            if result.returncode or not any(event.get('state') == state for event in events):
                raise RuntimeError(f'Mac update {mode} failed: {result.stdout[-1500:]}{result.stderr}')
        installed = json.loads((installed_resources / 'build-info.json').read_text(encoding='utf-8'))
        if installed['commit'] != build['commit']:
            raise RuntimeError('Mac updater installed a different build')


def windows_archives(base):
    # Both packagers only read the verified bundle. Wait for both outputs
    # (including MSI extraction and verification) before recording success.
    with ThreadPoolExecutor(max_workers=1) as pool:
        portable = pool.submit(shutil.make_archive, str(base), "zip",
                               root_dir=ROOT / "dist", base_dir="Umeko")
        installer = create_msi(ROOT / "dist/Umeko", Path(str(base) + ".msi"), VERSION)
        return Path(portable.result()), installer


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", required=True, choices=("windows-x64", "linux-x64", "macos-x64", "macos-arm64"))
    args = parser.parse_args()
    report = json.loads((ROOT / "build/ci-smoke/result.json").read_text(encoding="utf-8"))
    if report["gui"] != "passed" or report["pi"] != "passed": raise RuntimeError("Package has not passed verification")
    if report.get('terminal')!='passed':raise RuntimeError('Packaged terminal has not passed verification')
    actual = ("windows" if sys.platform == "win32" else "macos" if sys.platform == "darwin" else "linux")
    if not args.platform.startswith(actual + "-"): raise RuntimeError("Package platform does not match the build host")
    architecture = report["build"]["architecture"].lower()
    expected_arch = "arm64" if "arm" in architecture or "aarch64" in architecture else "x64"
    if not args.platform.endswith("-" + expected_arch): raise RuntimeError("Package architecture does not match the build host")
    output = ROOT / "release-assets"
    output.mkdir(exist_ok=True)
    base = output / f"Umeko-{VERSION}-{args.platform}-{report['build']['commit'][:7]}"
    if sys.platform == "darwin":
        bundle = ROOT / 'dist/Umeko.app'
        signing = configured_signing()
        if signing:
            signing.prepare_archive(bundle)
        archive = Path(str(base) + ".zip")
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(bundle), str(archive)], check=True)
    elif sys.platform == "win32":
        if architecture not in ('amd64', 'x86_64', 'x64'):
            raise RuntimeError('Windows packages require an x64 build')
        report["oraPlugin"] = build_ora_plugin(output, VERSION)
        manifest = ROOT / "dist/Umeko/_internal/runtime" / COMPONENT_MANIFEST
        if manifest.is_file():
            component = component_metadata(manifest)
            for name in (component["name"], component["name"] + ".sha256"):
                shutil.copy2(ROOT / "build/sandbox-git-component" / name, output / name)
            report["gitBash"] = component
        archive, report["windowsInstaller"] = windows_archives(base)
    else:
        archive = Path(str(base) + ".tar.gz")
        with tarfile.open(archive, "w:gz") as stream: stream.add(ROOT / "dist/Umeko", arcname="Umeko")
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""): digest.update(chunk)
    checksum = digest.hexdigest()
    archive.with_name(archive.name + ".sha256").write_text(checksum + "  " + archive.name + "\n", encoding="utf-8")
    disk_image = {}
    if sys.platform == "darwin":
        verify_macos_update(archive, bundle, report['build'], checksum)
        disk_image['diskImage'] = create_dmg(bundle, Path(str(base) + ".dmg"), "Umeko", signing=signing)
    (output / "build.json").write_text(json.dumps({**report, "platform": args.platform, "archive": archive.name, "sha256": checksum, **disk_image}, indent=2), encoding="utf-8")
    size_report = write_report(archive, ROOT / 'build/ci-smoke/package-size.json')
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(f"### {args.platform}\n\nGUI and Pi verification passed.\n\n- Package: `{archive.name}`\n- SHA-256: `{checksum}`\n")
            handle.write(markdown(size_report))
            if "windowsInstaller" in report:
                msi = report["windowsInstaller"]
                handle.write(f"\n- Verified MSI: {msi['name']}\n- MSI SHA-256: {msi['sha256']}\n")
    print(archive)


if __name__ == "__main__": main()
