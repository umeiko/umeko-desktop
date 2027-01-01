"""Build and validate Umeko's offline computer-use component for this desktop."""
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile


REVISION = "a2c11b81d38e6101b380cd3c7242684c5122efea"
# Desktop target -> Node platform, native helper. The architecture must also match.
PLATFORMS = {
    "windows-x64": ("win32", "bin/umeko-cua-windows.exe"),
    "macos-arm64": ("darwin", "bin/umeko-cua-macos"),
    "macos-x64": ("darwin", "bin/umeko-cua-macos"),
    "linux-x64": ("linux", "bin/umeko-cua-linux.py"),
    "linux-arm64": ("linux", "bin/umeko-cua-linux.py"),
}


def host_target():
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, sys.platform)
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine)
    target = f"{system}-{arch}"
    if target not in PLATFORMS:
        raise ValueError(f"Unsupported Umeko CUA target: {target}")
    return target


def bundle_name(target):
    suffix = "win-x64" if target == "windows-x64" else target
    return f"umeko-cua-{suffix}.zip"


def build_engine(bundle: Path):
    npm = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
    if not npm:
        raise RuntimeError("Building Umeko CUA requires npm and a native Node.js >= 22.12")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=bundle.parent, prefix="cua-") as temp:
        cwd = Path(temp)
        git = ["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false"]
        subprocess.run([*git, "init", "-q"], cwd=cwd, check=True)
        subprocess.run([*git, "fetch", "--depth=1", "https://github.com/umeiko/umeko-cua.git", REVISION],
                       cwd=cwd, check=True)
        subprocess.run([*git, "checkout", "--detach", REVISION], cwd=cwd, check=True)
        subprocess.run([npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=cwd, check=True)
        for script in ("build", "build:native"):
            subprocess.run([npm, "run", script], cwd=cwd, check=True)
        subprocess.run([npm, "run", "bundle", "--", bundle.stem], cwd=cwd, check=True)
        # The asset manager identifies installations by archive digest. Do not
        # invalidate them just because npm gave identical files new timestamps.
        folder = cwd / bundle.stem
        with zipfile.ZipFile(cwd / bundle.name, "w") as archive:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    info = zipfile.ZipInfo(path.relative_to(cwd).as_posix())
                    archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
        (cwd / bundle.name).replace(bundle)


def sign_macos_helper(bundle, variant, fingerprint):
    """Sign the nested executable before sealing the offline archive in the catalog."""
    prefix = variant["prefix"] + "/"
    helper = prefix + variant["paths"]["helper"]
    manifest = prefix + variant["paths"]["manifest"]
    with tempfile.TemporaryDirectory(dir=bundle.parent) as temp:
        binary = Path(temp) / "umeko-cua-macos"
        output = Path(temp) / bundle.name
        with zipfile.ZipFile(bundle) as source:
            binary.write_bytes(source.read(helper))
            binary.chmod(0o755)
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", fingerprint, "--options", "runtime",
                            "--timestamp", binary], check=True)
            subprocess.run(["/usr/bin/codesign", "--verify", "--strict", binary], check=True)
            signed = binary.read_bytes()
            info = json.loads(source.read(manifest))
            info.update(helperSha256=hashlib.sha256(signed).hexdigest(), helperBytes=len(signed))
            updated = {helper: signed, manifest: json.dumps(info, indent=2).encode()}
            with zipfile.ZipFile(output, "w") as target:
                for part in source.infolist():
                    data = updated[part.filename] if part.filename in updated else source.read(part)
                    target.writestr(part, data)
        output.replace(bundle)


def catalog_entry(source: Path, bundle: Path, target: str = "windows-x64") -> dict:
    node_platform, helper = PLATFORMS[target]
    arch = target.rsplit("-", 1)[1]
    paths = {"entry": "dist/cli.js", "helper": helper, "manifest": "capability.json"}
    with zipfile.ZipFile(source) as archive:
        # Upstream bundles may have a different enclosing folder from ours.
        roots = [name for name in archive.namelist() if re.fullmatch(r"[\w.-]+/capability\.json", name)]
        if len(roots) != 1 or roots[0].split("/")[0] in (".", ".."):
            raise ValueError("Expected one CUA package manifest")
        prefix = roots[0].split("/")[0]
        info = json.loads(archive.read(roots[0]))
        if (info.get("name"), info.get("protocol"), info.get("platform"), info.get("arch"),
            info.get("entry"), info.get("helper")) != (
                "umeko-cua", 1, node_platform, arch, paths["entry"], helper):
            raise ValueError(f"Incompatible CUA bundle for {target}")
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?", info["version"]):
            raise ValueError("Invalid CUA version")
        if node_platform == "linux":
            if info.get("x11") != "bin/umeko-cua-x11.so" or info.get("x11License") != "licenses/libXRes.txt":
                raise ValueError("Missing Linux CUA X11 adapter or license")
            paths.update(x11=info["x11"], x11License=info["x11License"])
        for key, name in paths.items():
            entry = archive.getinfo(prefix + "/" + name)
            if key in ("helper", "x11"):
                digest = hashlib.sha256(archive.read(entry)).hexdigest()
                if digest != info.get(key + "Sha256") or entry.file_size != info.get(key + "Bytes", entry.file_size):
                    raise ValueError(f"CUA {key} checksum mismatch")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() != bundle.resolve():
        shutil.copy2(source, bundle)
    variant = {
        "url": "bundle://local-capabilities/" + bundle.name,
        "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(), "bytes": bundle.stat().st_size,
        "format": "zip", "prefix": prefix, "paths": paths,
    }
    if node_platform == "darwin":
        variant["executable"] = ["helper"]
    return {
        "id": "umeko-cua", "capability": "computer-use", "kind": "engines", "version": info["version"],
        "names": ["Umeko CUA 桌面控制", "Umeko CUA desktop control"],
        "variants": {target: variant},
    }
