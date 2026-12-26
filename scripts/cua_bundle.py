"""Build the Windows offline CUA component from a pinned source revision."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import zipfile


REVISION = "800d4f2fe8e1e2674af8acceca40cf7906e1108b"


def build_engine(bundle: Path):
    npm = shutil.which("npm.cmd")
    if not npm:
        raise RuntimeError("Building Umeko CUA requires npm and x64 Node")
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
        archive = shutil.make_archive(str(cwd / bundle.stem), "zip", cwd, bundle.stem)
        Path(archive).replace(bundle)


def catalog_entry(source: Path, bundle: Path) -> dict:
    prefix = bundle.stem
    with zipfile.ZipFile(source) as archive:
        info = json.loads(archive.read(prefix + "/capability.json"))
        if (info.get("name"), info.get("protocol"), info.get("platform"), info.get("arch"),
            info.get("entry"), info.get("helper")) != (
                "umeko-cua", 1, "win32", "x64", "dist/cli.js", "bin/umeko-cua-windows.exe"):
            raise ValueError("Incompatible CUA bundle")
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?", info["version"]):
            raise ValueError("Invalid CUA version")
        archive.getinfo(prefix + "/" + info["entry"])
        helper = archive.read(prefix + "/" + info["helper"])
        if hashlib.sha256(helper).hexdigest() != info["helperSha256"]:
            raise ValueError("CUA helper checksum mismatch")
    bundle.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() != bundle.resolve():
        shutil.copy2(source, bundle)
    return {
        "id": "umeko-cua", "capability": "computer-use", "kind": "engines", "version": info["version"],
        "names": ["Umeko CUA 桌面控制", "Umeko CUA desktop control"],
        "variants": {"windows-x64": {
            "url": "bundle://local-capabilities/" + bundle.name,
            "sha256": hashlib.sha256(bundle.read_bytes()).hexdigest(), "bytes": bundle.stat().st_size,
            "format": "zip", "prefix": prefix,
            "paths": {"entry": info["entry"], "helper": info["helper"], "manifest": "capability.json"},
        }},
    }
