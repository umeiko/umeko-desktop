"""Locate a Git for Windows Bash executable for ordinary shell tools."""

import os
from pathlib import Path
import subprocess


def _git_bash(path):
    if not path.is_absolute() or path.name.lower() != "bash.exe" or not path.is_file():
        return None
    path = path.resolve()
    for root in (path.parent.parent, path.parent.parent.parent):
        if (root / "cmd/git.exe").is_file() and (root / "usr/bin/msys-2.0.dll").is_file():
            return str(path)
    return None


def _registered_git_roots():
    if os.name != "nt":
        return
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\GitForWindows", 0, winreg.KEY_READ | view) as key:
                    path, kind = winreg.QueryValueEx(key, "InstallPath")
            except OSError:
                continue
            if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) and path:
                yield Path(os.path.expandvars(path))


def _bash_directories(environment):
    # The default Git installer puts only <install>\cmd on PATH. Ignore
    # relative entries so the current workspace cannot select the shell.
    for part in environment.get("PATH", "").split(os.pathsep):
        directory = Path(part.strip().strip('"'))
        if not directory.is_absolute():
            continue
        if directory.name.lower() == "cmd":
            yield directory.parent / "bin"
        elif directory.name.lower() == "bin":
            yield directory
            if directory.parent.name.lower() in ("mingw64", "mingw32", "ucrt64"):
                yield directory.parent.parent / "bin"
    for root in _registered_git_roots():
        yield root / "bin"
    for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if environment.get(key):
            parent = Path(environment[key])
            yield parent / ("Programs/Git/bin" if key == "LOCALAPPDATA" else "Git/bin")


def find_git_bash(explicit="", environment=None):
    if explicit:
        return _git_bash(Path(os.path.expandvars(explicit.strip().strip('"'))))
    seen = set()
    for directory in _bash_directories(os.environ if environment is None else environment):
        if directory in seen:
            continue
        seen.add(directory)
        if result := _git_bash(directory / "bash.exe"):
            return result
    return None


def probe_git_bash(explicit=""):
    path = find_git_bash(explicit)
    if not path:
        return {"status": "missing"}
    try:
        result = subprocess.run([path, "--noprofile", "--norc", "--version"],
                                capture_output=True, timeout=4,
                                env={**os.environ, "LC_ALL": "C"},
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return {"status": "unusable"}
    if result.returncode != 0 or not result.stdout.startswith(b"GNU bash, version "):
        return {"status": "unusable"}
    return {"status": "available", "path": path}
