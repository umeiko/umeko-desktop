"""Discovery and system-terminal launch helpers for an externally installed Pi CLI."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

from .pi_runtime import CREATE_NO_WINDOW

VERSION_PATTERN = re.compile(r'\b(\d+\.\d+\.\d+(?:[-+][\w.-]+)?)\b')


def _candidate_paths(custom_path: str = '') -> list[str]:
    custom = (custom_path or '').strip()
    if custom:
        expanded = str(Path(custom).expanduser())
        if os.path.isabs(expanded) or os.sep in expanded or (os.altsep and os.altsep in expanded):
            return [expanded]
        found = shutil.which(expanded)
        return [found] if found else [expanded]
    candidates: list[str] = []
    seen: set[str] = set()

    def add(value: str | Path | None):
        if not value:
            return
        text = str(value)
        key = text.casefold() if os.name == 'nt' else text
        if key not in seen:
            seen.add(key)
            candidates.append(text)

    if os.name == 'nt':
        for name in ('pi.cmd', 'pi.exe', 'pi'):
            add(shutil.which(name))
        appdata = os.environ.get('APPDATA', '')
        local_appdata = os.environ.get('LOCALAPPDATA', '')
        home = Path.home()
        for folder in (
            Path(appdata) / 'npm' if appdata else None,
            Path(local_appdata) / 'Volta' / 'bin' if local_appdata else None,
            home / '.bun' / 'bin',
            home / '.npm-global' / 'bin',
        ):
            if folder:
                for name in ('pi.cmd', 'pi.exe'):
                    target = folder / name
                    if target.is_file():
                        add(target)
    else:
        add(shutil.which('pi'))
        home = Path.home()
        for target in (
            Path('/opt/homebrew/bin/pi'),
            Path('/usr/local/bin/pi'),
            home / '.npm-global' / 'bin' / 'pi',
            home / '.bun' / 'bin' / 'pi',
            home / '.volta' / 'bin' / 'pi',
            home / '.local' / 'bin' / 'pi',
        ):
            if target.is_file() and os.access(target, os.X_OK):
                add(target)
        # Also inspect nvm versions if present.
        nvm_versions = home / '.nvm' / 'versions' / 'node'
        if nvm_versions.is_dir():
            for version_dir in sorted(nvm_versions.iterdir(), reverse=True):
                target = version_dir / 'bin' / 'pi'
                if target.is_file() and os.access(target, os.X_OK):
                    add(target)
                    break
    return candidates


def _default_agent_dir() -> Path:
    env_dir = (os.environ.get('PI_CODING_AGENT_DIR') or '').strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / '.pi' / 'agent'


def detect_external_pi(custom_path: str = '') -> dict:
    """Inspect a locally installed external Pi (or compatible RPC CLI) without altering it."""
    agent_dir = _default_agent_dir()
    auth_file = agent_dir / 'auth.json'
    auth_exists = False
    try:
        auth_exists = auth_file.is_file() and auth_file.stat().st_size > 2
    except OSError:
        auth_exists = False

    base = {
        'installed': False,
        'healthy': False,
        'path': '',
        'version': '',
        'customPath': (custom_path or '').strip(),
        'agentDir': str(agent_dir),
        'authExists': auth_exists,
        'error': '',
    }
    candidates = _candidate_paths(custom_path)
    if not candidates:
        return base

    last_error = ''
    for candidate in candidates:
        path_obj = Path(candidate)
        if not path_obj.is_file():
            last_error = f'找不到可执行文件：{candidate}'
            continue
        try:
            env = dict(os.environ)
            # Ensure typical node directories are on PATH when launched from GUI macOS bundle.
            if sys.platform == 'darwin':
                extra = ['/opt/homebrew/bin', '/usr/local/bin']
                current = env.get('PATH', '')
                env['PATH'] = os.pathsep.join([*extra, current]) if current else os.pathsep.join(extra)
            result = subprocess.run(
                [candidate, '--version'],
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=6,
                env=env,
                creationflags=CREATE_NO_WINDOW,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            last_error = str(exc)
            continue
        combined = ((result.stdout or '') + '\n' + (result.stderr or '')).strip()
        if result.returncode == 0:
            match = VERSION_PATTERN.search(combined)
            version = match.group(1) if match else (combined.splitlines()[0][:40] if combined else '')
            return {
                **base,
                'installed': True,
                'healthy': True,
                'path': str(path_obj),
                'version': version,
                'error': '',
            }
        last_error = combined.splitlines()[-1][:200] if combined else f'exit {result.returncode}'

    return {**base, 'error': last_error}


def open_external_pi_login(pi_path: str) -> tuple[bool, str]:
    """Open the user's native system terminal running their external Pi so they can run /login."""
    target = (pi_path or '').strip()
    if not target or not Path(target).is_file():
        return False, '未检测到本机外部 Pi，请先安装或在设置中指定路径'
    try:
        if sys.platform == 'darwin':
            cmd = shlex.quote(target)
            script = (
                'tell application "Terminal"\n'
                '  activate\n'
                f'  do script "{cmd}"\n'
                'end tell'
            )
            subprocess.Popen(['osascript', '-e', script])
            return True, '已在系统终端启动外部 Pi，请在终端内输入 /login 完成登录'
        if sys.platform == 'win32':
            subprocess.Popen(
                ['cmd.exe', '/c', 'start', 'Pi Login', 'cmd.exe', '/k', target],
                creationflags=CREATE_NO_WINDOW,
            )
            return True, '已在系统终端启动外部 Pi，请在终端内输入 /login 完成登录'
        for term, args in (
            ('x-terminal-emulator', ['-e', target]),
            ('gnome-terminal', ['--', target]),
            ('konsole', ['-e', target]),
            ('xfce4-terminal', ['-e', target]),
        ):
            found = shutil.which(term)
            if found:
                subprocess.Popen([found, *args])
                return True, '已在系统终端启动外部 Pi，请在终端内输入 /login 完成登录'
        return False, f'未找到系统终端程序，请在终端中手动运行：{target}'
    except OSError as exc:
        return False, f'无法打开系统终端：{exc}'
