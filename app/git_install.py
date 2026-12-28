"""Hardened, data-only Git source fetching for user imports.

This module deliberately keeps Git execution independent from Qt.  Callers can
run :func:`clone_git_source` in their worker thread and use the progress
callback to update their UI.
"""
from __future__ import annotations

from dataclasses import dataclass
import ipaddress
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional
from urllib.parse import unquote, urlsplit, urlunsplit


MAX_SOURCE_LENGTH = 4096
MAX_WORKTREE_BYTES = 128 * 1024 * 1024
MAX_WORKTREE_FILES = 2048


try:
    from .windows_job import assign_subprocess
except (ImportError, RuntimeError):
    def assign_subprocess(_process):
        """Best-effort process containment for standalone/non-Windows imports."""
        return False


class GitInstallError(RuntimeError):
    """A user-facing failure while parsing or fetching a Git source."""


class GitInstallCancelled(GitInstallError):
    """The caller cancelled a fetch."""


class GitInstallTimeout(GitInstallError):
    """A Git command exceeded its configured timeout."""


@dataclass(frozen=True)
class GitSource:
    """Normalized Git source and the optional checkout/subdirectory request."""

    url: str
    ref: str = ""
    subdir: str = ""

    @property
    def sanitized_url(self) -> str:
        return sanitize_git_url(self.url)


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"}
_RESERVED_NAMES.update(f"COM{i}" for i in range(1, 10))
_RESERVED_NAMES.update(f"LPT{i}" for i in range(1, 10))
_HEX_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_LDH_LABEL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
_SHELL_META = frozenset(";|&$`()<>\\'\"")


def _validate_url_host(parsed) -> None:
    raw_host_port = parsed.netloc.rsplit("@", 1)[-1]
    if raw_host_port.startswith("["):
        end = raw_host_port.find("]")
        if end < 0:
            raise ValueError("Git 地址缺少有效主机名。")
        raw_host = raw_host_port[1:end]
        bracketed = True
    else:
        raw_host = raw_host_port.split(":", 1)[0]
        bracketed = False
    host = parsed.hostname or ""
    if (not host or not raw_host or host.startswith("-")
            or "%" in raw_host or "%" in host
            or any(ch.isspace() for ch in raw_host + host)
            or _bad_text(raw_host + host)
            or any(ch in _SHELL_META for ch in raw_host + host)):
        raise ValueError("Git 地址缺少有效主机名。")
    if bracketed:
        try:
            ipaddress.IPv6Address(raw_host)
        except ValueError as exc:
            raise ValueError("Git 地址缺少有效主机名。") from exc
        return
    try:
        ipaddress.IPv4Address(host)
        return
    except ValueError:
        pass
    candidate = host[:-1] if host.endswith(".") else host
    if not candidate or len(candidate) > 253:
        raise ValueError("Git 地址缺少有效主机名。")
    if any(not _LDH_LABEL_RE.fullmatch(label) for label in candidate.split(".")):
        raise ValueError("Git 地址缺少有效主机名。")


def _bad_text(value: str) -> bool:
    return bool(_CONTROL_RE.search(value))


def _validate_ref(ref: str) -> str:
    if not ref:
        return ""
    if ref.startswith(("-", "+")) or _bad_text(ref) or any(ch.isspace() for ch in ref):
        raise ValueError("Git 分支或标签名包含不安全字符。")
    if ".." in ref or "@{" in ref or any(ch in ref for ch in (":", "~", "^", "?", "*", "[", "\\")):
        raise ValueError("Git 分支或标签名包含不安全字符。")
    return ref


def _validate_subdir(subdir: str) -> str:
    if not subdir:
        return ""
    if _bad_text(subdir) or "\\" in subdir or ":" in subdir or subdir.startswith("/"):
        raise ValueError("Git 子目录包含不安全字符。")
    pieces = subdir.split("/")
    for piece in pieces:
        if not piece or piece.endswith((" ", ".")) or piece in (".", "..") or piece.startswith("/"):
            raise ValueError("Git 子目录包含不安全路径段。")
        if piece.casefold() == ".git":
            raise ValueError("Git 子目录不得指向仓库元数据。")
        if piece.split(".", 1)[0].upper() in _RESERVED_NAMES:
            raise ValueError("Git 子目录包含 Windows 保留设备名。")
    return "/".join(pieces)


def sanitize_git_url(url: str) -> str:
    """Redact a URL's complete user-information component for UI/log output."""
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return "***"
    if parsed.username is None and parsed.password is None:
        return url
    # urlunsplit cannot retain a username without also exposing the password.
    host = parsed.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    if port is not None:
        host += f":{port}"
    netloc = f"***@{host}"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment))


def _source_url(parsed) -> str:
    # Keep only the origin and repository path.  Fragment data is handled by the
    # caller and never sent to Git as part of the URL.
    path = parsed.path.rstrip("/")
    if not path or path == "/":
        raise ValueError("Git URL 缺少仓库路径。")
    path_parts = [unquote(part) for part in path.split("/") if part]
    if any(part in (".", "..") or "/" in part or "\\" in part or _bad_text(part)
           for part in path_parts):
        raise ValueError("Git 仓库路径包含不安全路径段。")
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


def _parse_fragment(fragment: str) -> tuple[str, str]:
    if not fragment:
        return "", ""
    # A fragment is intentionally split only once so a branch can retain other
    # punctuation.  Subdirectories themselves cannot contain a colon.
    if ":" in fragment:
        ref, subdir = fragment.split(":", 1)
        if not subdir:
            raise ValueError("Git 子目录不能为空。")
    else:
        ref, subdir = fragment, ""
    return _validate_ref(unquote(ref)), _validate_subdir(unquote(subdir))


def _parse_tree_path(parsed) -> tuple[str, str, str] | None:
    """Return normalized URL/ref/subdir for GitHub/GitLab tree URLs."""
    if parsed.scheme != "https":
        return None
    raw_segments = parsed.path.rstrip("/").lstrip("/").split("/")
    segments = [unquote(part) for part in raw_segments]
    if any("/" in part or "\\" in part for part in segments):
        raise ValueError("Git tree URL 的路径段包含不安全编码分隔符。")
    marker = next((i for i in range(2, len(segments)) if segments[i] == "tree"
                   and (i == 2 or segments[i-1] == "-")), None)
    if marker is None:
        return None
    if marker + 1 >= len(segments) or any(not part for part in segments):
        raise ValueError("Git tree URL 的仓库路径无效。")
    repo_parts = segments[:marker if marker == 2 else marker-1]
    repo = repo_parts[-1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not repo or any(_bad_text(part) or part in (".", "..") for part in repo_parts):
        raise ValueError("Git tree URL 的仓库路径无效。")
    ref = segments[marker + 1]
    subdir = "/".join(segments[marker + 2 :])
    return (
        urlunsplit((parsed.scheme, parsed.netloc, "/" + "/".join(repo_parts[:-1] + [repo + ".git"]), "", "")),
        _validate_ref(ref),
        _validate_subdir(subdir),
    )


def parse_git_source(value: str | GitSource) -> GitSource:
    """Parse and validate a Git URL, optional ``#ref:subdir`` selector."""
    if isinstance(value, GitSource):
        if not isinstance(value.url, str) or not isinstance(value.ref, str) or not isinstance(value.subdir, str):
            raise ValueError("Git 地址对象无效。")
        if "#" in value.url:
            raise ValueError("Git 地址对象不应包含片段。")
        suffix = "#" + value.ref + (":" + value.subdir if value.subdir else "")
        return parse_git_source(value.url + suffix if value.ref or value.subdir else value.url)
    if not isinstance(value, str):
        raise ValueError("Git 地址为空或超过 4096 个字符。")
    if _bad_text(value):
        raise ValueError("Git 地址包含不安全字符。")
    value = value.strip()
    if not value or len(value) > MAX_SOURCE_LENGTH:
        raise ValueError("Git 地址为空或超过 4096 个字符。")
    if value.startswith("-") or _bad_text(value) or any(ch.isspace() for ch in value):
        raise ValueError("Git 地址包含不安全字符。")

    # SCP-like syntax is accepted only for the conventional Git user.  A colon
    # in an ordinary local path therefore cannot accidentally become a source.
    if value.startswith("git@") and ":" in value and not value.startswith("git://"):
        before, fragment = (value.split("#", 1) + [""])[:2] if "#" in value else (value, "")
        match = re.fullmatch(r"git@(\[[^\]]+\]|[^:]+):(.+)", before)
        if not match:
            raise ValueError("Git SCP 地址无效。")
        host = match.group(1)
        shell_meta = set(";|&$`()<>\\'\"")
        if (host.startswith("-") or "@" in host or "/" in host or _bad_text(host)
                or any(ch.isspace() for ch in host)
                or any(ch in host for ch in shell_meta)):
            raise ValueError("Git SCP 地址主机名无效。")
        if host.startswith("[") or host.endswith("]"):
            if not (host.startswith("[") and host.endswith("]") and host.count("[") == 1
                    and host.count("]") == 1 and ":" in host[1:-1]):
                raise ValueError("Git SCP 地址主机名无效。")
            try:
                ipaddress.IPv6Address(host[1:-1])
            except ValueError as exc:
                raise ValueError("Git SCP 地址主机名无效。") from exc
        elif not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", host):
            raise ValueError("Git SCP 地址主机名无效。")
        path = match.group(2)
        path_parts = path.split("/")
        if (_bad_text(path) or path.startswith("/") or any(
                not part or part in (".", "..") or part.startswith("-") or "\\" in part
                for part in path_parts)):
            raise ValueError("Git 仓库路径无效。")
        ref, subdir = _parse_fragment(fragment)
        return GitSource(before, ref, subdir)

    # urlsplit treats Windows paths and file paths as non-network URLs.  They
    # are rejected explicitly to keep this API data-only.
    try:
        parsed = urlsplit(value)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError("Git 地址格式无效。") from exc
    if parsed.scheme.lower() not in {"https", "ssh"}:
        raise ValueError("仅支持 https://、ssh:// 或 git@host:owner/repo 地址。")
    username = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if (not parsed.hostname or parsed.hostname.startswith("-")
            or username.startswith("-")
            or any(c.isspace() for c in username + password)
            or _bad_text(username + password)
            or any(c.isspace() for c in parsed.netloc)
            or _bad_text(unquote(parsed.netloc))):
        raise ValueError("Git 地址缺少有效主机名。")
    _validate_url_host(parsed)
    if parsed.query:
        raise ValueError("Git 地址不支持查询参数。")
    tree = _parse_tree_path(parsed)
    if tree:
        if parsed.fragment:
            raise ValueError("tree URL 不应再附加片段。")
        return GitSource(tree[0], tree[1], tree[2])
    ref, subdir = _parse_fragment(parsed.fragment)
    return GitSource(_source_url(parsed), ref, subdir)


def find_git() -> str:
    """Locate Umeko's bundled Git first, then a system Git executable."""
    if os.name == "nt":
        try:
            from .git_for_windows import find_git_bash

            from .desktop_preferences import startup_settings
            from .data_location import resolve_data_location
            from .sandbox_git_bash import VERSION, find_git_bash as sandbox_git

            location = resolve_data_location()
            configured = startup_settings(location).get("gitBashPath")
            def adjacent_git(bash):
                if not bash:
                    return None
                resolved = Path(bash).resolve()
                roots = (resolved.parent.parent, resolved.parent.parent.parent)
                for root in roots:
                    candidate = root / "cmd" / "git.exe"
                    if candidate.is_file():
                        return str(candidate)
            selected = adjacent_git(find_git_bash(configured)) if configured else None
            if selected:
                return selected
            bundled = sandbox_git(location.directory / "windows-sandbox" / "git" / VERSION)
            if bundled and (bundled / "cmd/git.exe").is_file():
                return str(bundled / "cmd/git.exe")
            selected = adjacent_git(find_git_bash())
            if selected:
                return selected
        except (ImportError, OSError, ValueError):
            pass
    for name in ("git.exe", "git") if os.name == "nt" else ("git",):
        found = shutil.which(name)
        if found:
            return found
    raise GitInstallError("未找到 Git。请安装 Git 并确保可从命令行运行。")


def _cancelled(cancel) -> bool:
    if cancel is None:
        return False
    method = getattr(cancel, "is_set", None)
    if method is not None:
        return bool(method())
    return bool(cancel() if callable(cancel) else cancel)


def _kill_process(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "nt":
            system_root = os.environ["SystemRoot"]
            result = subprocess.run(
                [str(Path(system_root) / "System32/taskkill.exe"), "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode != 0 or process.poll() is None:
                process.kill()
                process.wait(timeout=2)
        else:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            finally:
                os.killpg(process.pid, signal.SIGKILL)
    except (KeyError, OSError, subprocess.TimeoutExpired):
        try:
            process.kill()
            process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            pass


def _environment(source_url: str, global_config: Path, template_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    try:
        from .update import update_environment

        qt_env = update_environment()
        env = dict(item.split("=", 1) for item in qt_env.toStringList() if "=" in item and not item.startswith("="))
    except (ImportError, AttributeError, RuntimeError):
        pass
    # Do not inherit repository hooks, helper commands, user config includes,
    # custom filters, or alternate object stores from the host process.  This
    # runs after update_environment because that helper intentionally starts
    # from the system environment.
    ca_names = ("GIT_SSL_CAINFO", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE")
    ca_values = {key.upper(): val for key, val in env.items() if key.upper() in ca_names}
    for key in list(env):
        upper = key.upper()
        if upper.startswith("GIT_"):
            env.pop(key, None)
        elif upper in ca_names or upper in {"SSH_ASKPASS", "SSH_ASKPASS_REQUIRE", "GCM_INTERACTIVE"}:
            env.pop(key, None)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = str(global_config)
    env["GIT_TEMPLATE_DIR"] = str(template_dir)
    for key, value in ca_values.items():
        if value:
            env[key] = value
    try:
        from .update_proxy import system_proxy

        proxy = system_proxy(source_url) if source_url.startswith("https://") else ""
    except (ImportError, OSError, RuntimeError, ValueError):
        proxy = ""
    # Git config via environment is scoped to this process and does not mutate
    # the user's global or repository configuration.
    config = [("http.sslVerify", "true"), ("http.lowSpeedLimit", "1"), ("http.lowSpeedTime", "20")]
    if proxy:
        config.insert(0, ("http.proxy", proxy))
    for key in ("GIT_SSL_CAINFO", "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE"):
        ca = env.get(key)
        if ca and Path(ca).is_file():
            config.append(("http.sslCAInfo", ca))
            break
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for index, (key, val) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{index}"] = key
        env[f"GIT_CONFIG_VALUE_{index}"] = val
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "Never"
    env["SSH_ASKPASS_REQUIRE"] = "never"
    return env


def _command(git: str, hooks: Path, args: list[str], *, follow_redirects: bool | str = "initial") -> list[str]:
    redirect_policy = ("initial" if follow_redirects else "false") if isinstance(follow_redirects, bool) else str(follow_redirects)
    config = [
        ("core.hooksPath", str(hooks)),
        ("core.fsmonitor", "false"),
        ("core.symlinks", "false"),
        ("protocol.allow", "never"),
        ("http.followRedirects", redirect_policy),
        ("credential.helper", ""),
        ("protocol.https.allow", "always"),
        ("protocol.ssh.allow", "always"),
        ("protocol.file.allow", "never"),
        ("protocol.ext.allow", "never"),
        ("core.askPass", ""),
        ("core.pager", "cat"),
        ("diff.external", ""),
        ("submodule.recurse", "false"),
        ("filter.lfs.smudge", ""),
        ("filter.lfs.process", ""),
        ("filter.lfs.clean", ""),
        ("filter.lfs.required", "false"),
    ]
    result = [git]
    for key, val in config:
        result.extend(["-c", f"{key}={val}"])
    result.extend(args)
    return result


def _staging_root(cwd: Path) -> Path | None:
    """Return the disposable staging root for a Git working directory."""
    cwd = Path(cwd)
    if cwd.name == "repo" and cwd.parent.name.startswith(".umeko-git-"):
        return cwd.parent
    if cwd.name.startswith(".umeko-git-"):
        return cwd
    return None


def _staging_size(root: Path) -> int:
    total = 0
    for directory, dirs, files in os.walk(root, topdown=True, followlinks=False):
        dirs[:] = [name for name in dirs if not _is_link_or_junction(Path(directory) / name)]
        for name in files:
            path = Path(directory) / name
            try:
                if not _is_link_or_junction(path):
                    total += path.stat().st_size
            except OSError:
                continue
    return total


_GIT_PROGRESS_PHASE_RE = re.compile(
    r"^(Enumerating objects|Counting objects|Compressing objects|Receiving objects|"
    r"Resolving deltas|Updating files|Checking out files|Filtering content)\s*:\s*(.*)$"
)
_GIT_PROGRESS_BODY_RE = re.compile(
    r"^(?:(?P<count>\d{1,9})|(?P<percent>\d{1,3})%"
    r"(?: \((?P<done>\d{1,9})/(?P<total>\d{1,9})\))?)"
    r"(?:, (?P<size>\d{1,6}(?:\.\d{1,3})?\s*(?:bytes?|KiB|MiB|GiB|kB|MB|GB)"
    r"(?: \| \d{1,6}(?:\.\d{1,3})?\s*(?:bytes?|KiB|MiB|GiB|kB|MB|GB)/s)?))?"
    r"(?:, (?P<terminal>done\.?|completed(?: with \d{1,9} local objects?\.?)?))?$",
    re.IGNORECASE,
)


def _parse_git_progress_frame(frame: bytes | str) -> tuple[str, int] | None:
    """Parse one Git progress frame without ever returning untrusted stderr.

    Git writes progress to stderr and may prefix network-side messages with
    ``remote:``.  The latter are deliberately ignored.  Only the fixed set of
    phases and bounded numeric fields are copied into the callback payload.
    """
    text = frame.decode("ascii", "replace") if isinstance(frame, bytes) else frame
    # Git may erase the remainder of the terminal line after a progress update.
    text = text.removesuffix("\x1b[K").strip(" ")
    if not text.isascii() or not text.isprintable():
        return None
    match = _GIT_PROGRESS_PHASE_RE.match(text)
    if not match:
        return None
    phase, rest = match.groups()
    body = _GIT_PROGRESS_BODY_RE.fullmatch(rest)
    if not body:
        return None
    fields = body.groupdict()
    percent = -1
    if fields["percent"] is not None:
        value = int(fields["percent"])
        if value > 100:
            return None
        percent = value
    count_text = fields["count"] or ""
    if fields["done"] is not None:
        done, total = int(fields["done"]), int(fields["total"])
        if total <= 0 or done > total:
            return None
        count_text = f"{done} / {total}"
        if percent < 0:
            percent = int(done * 100 / total)
    rate_text = ""
    if fields["size"] is not None:
        rate_text = fields["size"]
    # Keep the stage text deterministic and bounded.  Never echo the rest of
    # stderr, which can contain remotes, URLs, or credential-bearing strings.
    suffix = ", ".join(value for value in (count_text, rate_text) if value)
    stage = f"{phase}: {suffix}" if suffix else phase
    return stage[:256], percent


def _close_process_pipes(process, reader):
    # BufferedReader.close takes the same lock as read1. A descendant may
    # still own the write end even after Git exits, so bound that wait too.
    def close_pipes():
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except (OSError, ValueError):
                    pass

    if reader is not None and reader.is_alive():
        threading.Thread(target=close_pipes, daemon=True).start()
        reader.join(timeout=1)
    else:
        close_pipes()


def _run_git(git: str, hooks: Path, args: list[str], env: dict[str, str], cwd: Path,
             cancel, timeout: float, progress: Callable[[str], None],
             progress_detail=None, *, follow_redirects: bool | str = "initial") -> str:
    if _cancelled(cancel):
        raise GitInstallCancelled("Git 安装已取消。")
    streaming = bool(args and args[0] in {"fetch", "checkout"})
    command_args = list(args)
    if streaming and "--progress" not in command_args:
        command_args.insert(1, "--progress")
    command = _command(git, hooks, command_args, follow_redirects=follow_redirects)
    # _environment strips inherited Git variables. Only the test transport
    # injects an SSH adapter after isolation.
    if env.get("GIT_SSH_COMMAND"):
        command[1:1] = ["-c", "core.sshCommand=" + env["GIT_SSH_COMMAND"]]
    process = subprocess.Popen(
        command, cwd=str(cwd), env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL if streaming else subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        start_new_session=(os.name != "nt"),
    )
    assign_subprocess(process)
    staging = _staging_root(cwd)
    stdout = b""
    latest_progress: list[tuple[str, int] | None] = [None]
    progress_lock = threading.Lock()

    def publish_progress(value: tuple[str, int]) -> None:
        with progress_lock:
            latest_progress[0] = value

    def drain_progress() -> None:
        with progress_lock:
            value = latest_progress[0]
            latest_progress[0] = None
        if value is not None:
            if progress_detail is not None:
                progress_detail(*value)
            elif progress is not None:
                progress(value[0])

    def read_progress() -> None:
        stream = getattr(process, "stderr", None)
        frame = bytearray()
        oversized = False
        try:
            while True:
                read1 = getattr(stream, "read1", None)
                if read1 is None:
                    break
                try:
                    chunk = read1(4096)
                except (OSError, ValueError):
                    break
                if not chunk:
                    break
                for byte in chunk:
                    if byte in (10, 13):
                        if not oversized and frame:
                            parsed = _parse_git_progress_frame(bytes(frame))
                            if parsed:
                                publish_progress(parsed)
                        frame.clear()
                        oversized = False
                        continue
                    if oversized:
                        continue
                    if len(frame) >= 2048:
                        frame.clear()
                        oversized = True
                    else:
                        frame.append(byte)
            if not oversized and frame:
                parsed = _parse_git_progress_frame(bytes(frame))
                if parsed:
                    publish_progress(parsed)
        except (OSError, ValueError):
            return

    reader = None
    if streaming and getattr(process, "stderr", None) is not None:
        reader = threading.Thread(target=read_progress, name="umeko-git-progress", daemon=True)
        reader.start()

    def abort(error):
        _kill_process(process)
        _close_process_pipes(process, reader)
        raise error

    next_scan = 0.0
    while True:
        if _cancelled(cancel):
            abort(GitInstallCancelled("Git 安装已取消。"))
        drain_progress()
        now = time.monotonic()
        if now > timeout:
            abort(GitInstallTimeout("Git 操作超时，请检查网络后重试。"))
        if staging is not None and now >= next_scan:
            if _staging_size(staging) > 2 * MAX_WORKTREE_BYTES:
                abort(GitInstallError("Git 临时目录超过磁盘空间上限，已终止操作。"))
            next_scan = now + 0.5
        try:
            if not streaming:
                stdout, _ = process.communicate(timeout=0.1)
                break
            if process.poll() is not None:
                break
            time.sleep(0.05)
        except subprocess.TimeoutExpired:
            continue
    if reader is not None:
        reader.join(timeout=1)
        _close_process_pipes(process, reader)
    drain_progress()
    if staging is not None and _staging_size(staging) > 2 * MAX_WORKTREE_BYTES:
        raise GitInstallError("Git 临时目录超过磁盘空间上限，已终止操作。")
    if process.returncode:
        # Git may echo a URL containing credentials.  Keep the UI error stable
        # and credential-free instead of forwarding raw stderr.
        raise GitInstallError("Git 操作失败，请检查地址、权限和网络后重试。")
    return (stdout or b"").decode("utf-8", "replace").strip()


def _remove_readonly(function, path: str, _exc_info) -> None:
    """Retry the original rmtree operation after clearing a read-only bit."""
    for attempt in range(4):
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            function(path)
            return
        except OSError:
            if attempt == 3:
                return
            time.sleep(0.05 * (attempt + 1))


def cleanup(path: str | os.PathLike | None) -> None:
    """Remove a staging tree, including read-only Git packfiles on Windows."""
    if not path:
        return
    target = Path(path)
    try:
        if _is_link_or_junction(target):
            return
        if target.exists() or target.is_symlink():
            if sys.version_info >= (3, 12):
                shutil.rmtree(target, onexc=_remove_readonly)
            else:
                shutil.rmtree(target, onerror=_remove_readonly)
    except OSError:
        # A second pass handles directories made read-only by antivirus/indexers.
        try:
            for child in sorted(target.rglob("*"), key=lambda p: len(p.parts), reverse=True):
                try:
                    child.chmod(stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass
            shutil.rmtree(target, ignore_errors=True)
        except OSError:
            pass


def _is_link_or_junction(path: Path) -> bool:
    """Detect symlinks and Windows directory junctions."""
    try:
        if path.is_symlink():
            return True
        is_junction = getattr(path, "is_junction", None)
        if is_junction is not None and is_junction():
            return True
        if os.name == "nt":
            tag = getattr(os.lstat(path), "st_reparse_tag", None)
            return tag in (stat.IO_REPARSE_TAG_SYMLINK, stat.IO_REPARSE_TAG_MOUNT_POINT)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return False


def _check_tree(root: Path) -> None:
    if _is_link_or_junction(root):
        raise GitInstallError("Git 仓库包含不允许的链接或目录联接。")
    total = count = 0
    for directory, dirs, files in os.walk(root, topdown=True, followlinks=False):
        for name in dirs + files:
            path = Path(directory) / name
            if _is_link_or_junction(path):
                raise GitInstallError("Git 仓库包含不允许的链接或目录联接。")
        dirs[:] = [name for name in dirs if name != ".git"]
        for name in files:
            path = Path(directory) / name
            try:
                info = path.stat()
            except OSError as exc:
                raise GitInstallError("无法读取 Git 仓库文件。") from exc
            if not stat.S_ISREG(info.st_mode):
                raise GitInstallError("Git 仓库包含不支持的特殊文件。")
            count += 1
            total += info.st_size
            if count > MAX_WORKTREE_FILES:
                raise GitInstallError("Git 仓库文件数量超过 2048 个上限。")
            if total > MAX_WORKTREE_BYTES:
                raise GitInstallError("Git 仓库工作区超过 128 MiB 上限。")


def _check_index_for_symlinks(output: str) -> None:
    count = total = 0
    for record in output.split("\0"):
        if not record:
            continue
        try:
            header, path = record.split("\t", 1)
            fields = header.split()
            mode, object_type = fields[0], fields[1]
        except (IndexError, ValueError):
            raise GitInstallError("Git 仓库索引格式无效。")
        if mode in {"120000", "160000"} or object_type != "blob" or mode not in {"100644", "100755"}:
            raise GitInstallError("Git 仓库包含不允许的符号链接、子模块或特殊文件。")
        try:
            size = int(fields[3])
        except (IndexError, ValueError):
            raise GitInstallError("Git 仓库索引包含无效文件大小。")
        if size < 0:
            raise GitInstallError("Git 仓库索引包含无效文件大小。")
        count += 1
        total += size
        if count > MAX_WORKTREE_FILES:
            raise GitInstallError("Git 仓库文件数量超过 2048 个上限。")
        if total > MAX_WORKTREE_BYTES:
            raise GitInstallError("Git 仓库工作区超过 128 MiB 上限。")


def clone_git_source(source: str | GitSource, *, cancel=None,
                     progress: Optional[Callable[[str], None]] = None,
                     progress_detail=None,
                     parent: str | os.PathLike | None = None,
                     timeout: float = 180,
                     follow_redirects: bool = True) -> tuple[str, str, str, str]:
    """Fetch one shallow Git revision into a disposable, data-only staging tree."""
    parsed = parse_git_source(source)
    git = find_git()
    progress = progress or (lambda _stage: None)
    if timeout <= 0:
        raise ValueError("Git 超时时间必须大于零。")
    base = Path(parent).resolve() if parent else None
    if base:
        base.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".umeko-git-", dir=str(base) if base else None))
    repo = staging / "repo"
    hooks = staging / ".hooks"
    isolated_config = staging / "gitconfig"
    timeout += time.monotonic()
    redirect_kwargs = {} if follow_redirects else {"follow_redirects": "false"}
    try:
        hooks.mkdir(mode=0o500)
        hooks.chmod(0o500)
        isolated_config.touch()
        progress("准备 Git 环境")
        env = _environment(parsed.url, isolated_config, hooks)
        _run_git(git, hooks, ["init", "--quiet", "--", str(repo)], env, staging,
                 cancel, timeout, progress, progress_detail, **redirect_kwargs)
        progress("正在获取 Git 仓库")
        wanted = parsed.ref or "HEAD"
        _run_git(git, hooks, ["fetch", "--depth", "1", "--no-tags", "--", parsed.url, wanted],
                 env, repo, cancel, timeout, progress, progress_detail, **redirect_kwargs)
        progress("正在检出 Git 内容")
        index = _run_git(git, hooks, ["ls-tree", "-z", "-r", "-l", "--full-tree", "FETCH_HEAD"], env,
                         repo, cancel, timeout, progress, progress_detail, **redirect_kwargs)
        _check_index_for_symlinks(index)
        _run_git(git, hooks, ["checkout", "--detach", "--force", "FETCH_HEAD"], env, repo,
                 cancel, timeout, progress, progress_detail, **redirect_kwargs)
        resolved = _run_git(git, hooks, ["rev-parse", "--verify", "FETCH_HEAD^{commit}"], env,
                            repo, cancel, timeout, progress, progress_detail, **redirect_kwargs).strip().splitlines()[-1]
        if not _HEX_RE.fullmatch(resolved):
            raise GitInstallError("Git 未返回有效提交。")
        _check_tree(repo)
        target = repo / Path(parsed.subdir) if parsed.subdir else repo
        current = repo
        for part in Path(parsed.subdir).parts if parsed.subdir else ():
            current = current / part
            if _is_link_or_junction(current):
                raise GitInstallError("指定的 Git 子目录包含不允许的链接或目录联接。")
        if not target.is_dir() or _is_link_or_junction(target):
            raise GitInstallError("指定的 Git 子目录不存在。")
        # Never expose the repository metadata to an importer.
        cleanup(repo / ".git")
        if (repo / ".git").exists():
            raise GitInstallError("无法清理 Git 元数据。")
        if _cancelled(cancel):
            raise GitInstallCancelled("Git 安装已取消。")
        cleanup(hooks)
        return str(staging), str(target), resolved, parsed.sanitized_url
    except BaseException:
        cleanup(staging)
        raise


_SKIN_PATH_RE = re.compile(
    r"^(catalog\.json|preview/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.png|dist/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.zip)$",
    re.ASCII,
)

_THEME_REPO_PATH_RE = re.compile(
    r"^(?:catalog\.json|theme-catalog\.json"
    r"|preview/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.(?:png|jpg|jpeg|webp)"
    r"|(?:dist|themes)/(?:[\w-][\w.-]*/)*[\w-][\w.-]*\.(?:json|zip))$",
    re.ASCII,
)


def _validate_repo_relative_path(path: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(path, str) or not pattern.fullmatch(path):
        raise ValueError("Invalid catalog path")
    parts = path.split("/")
    if any(
        part in ("", ".", "..")
        or part.endswith((" ", "."))
        or part.casefold() == ".git"
        or part.split(".", 1)[0].upper() in _RESERVED_NAMES
        for part in parts
    ):
        raise ValueError("Invalid catalog path")
    return path


def _validate_skin_repo_path(path: str) -> str:
    return _validate_repo_relative_path(path, _SKIN_PATH_RE)


def _validate_theme_repo_path(path: str) -> str:
    return _validate_repo_relative_path(path, _THEME_REPO_PATH_RE)


def _check_sparse_index(output: str, expected_limits: dict[str, int]) -> set[str]:
    found: set[str] = set()
    for record in output.split("\0"):
        if not record:
            continue
        try:
            header, path = record.split("\t", 1)
            fields = header.split()
            mode, object_type = fields[0], fields[1]
            size = int(fields[3])
        except (IndexError, ValueError):
            raise GitInstallError("Git 仓库索引格式无效。")
        if path not in expected_limits:
            continue
        if mode in {"120000", "160000"} or object_type != "blob" or mode not in {"100644", "100755"}:
            raise GitInstallError("Git 仓库包含不允许的符号链接、子模块或特殊文件。")
        if size < 0 or size > expected_limits[path]:
            raise GitInstallError("Size limit exceeded")
        found.add(path)
    return found


def _fetch_sparse_repo_files(
    source: str | GitSource,
    requests: dict[str, tuple[Path, int]],
    *,
    validator: Callable[[str], str],
    follow_redirects: bool = True,
    cancel=None,
    progress: Optional[Callable[[str], None]] = None,
    progress_detail=None,
    parent: str | os.PathLike | None = None,
    timeout: float = 180,
) -> tuple[str, set[str]]:
    if not requests:
        raise ValueError("Invalid path")
    parsed = parse_git_source(source)
    validated: dict[str, tuple[Path, int]] = {}
    repo_prefix = (parsed.subdir.strip("/") + "/") if parsed.subdir else ""
    repo_to_rel: dict[str, str] = {}
    expected_limits: dict[str, int] = {}
    for rel_path, (dest, limit) in requests.items():
        clean = validator(rel_path)
        if not isinstance(limit, int) or limit < 1 or limit > MAX_WORKTREE_BYTES:
            raise ValueError("Invalid limit")
        repo_path = repo_prefix + clean
        validated[clean] = (Path(dest), limit)
        repo_to_rel[repo_path] = clean
        expected_limits[repo_path] = limit

    git = find_git()
    progress = progress or (lambda _stage: None)
    if timeout <= 0:
        raise ValueError("Git 超时时间必须大于零。")
    base = Path(parent).resolve() if parent else None
    if base:
        base.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".umeko-git-", dir=str(base) if base else None))
    repo = staging / "repo"
    hooks = staging / ".hooks"
    isolated_config = staging / "gitconfig"
    deadline = time.monotonic() + timeout
    try:
        hooks.mkdir(mode=0o500)
        hooks.chmod(0o500)
        isolated_config.touch()
        progress("准备 Git 环境")
        env = _environment(parsed.url, isolated_config, hooks)
        _run_git(git, hooks, ["init", "--quiet", "--", str(repo)], env, staging,
                 cancel, deadline, progress, progress_detail)
        progress("正在连接皮肤仓库")
        wanted = parsed.ref or "HEAD"
        # Prefer blobless partial clone so huge art/ directories are never downloaded.
        try:
            _run_git(
                git, hooks,
                ["fetch", "--depth", "1", "--filter=blob:none", "--no-tags", "--", parsed.url, wanted],
                env, repo, cancel, deadline, progress, progress_detail,
                follow_redirects=follow_redirects,
            )
        except GitInstallError:
            if _cancelled(cancel):
                raise
            # Fallback for older intranet Git servers that disable partial clone filters.
            _run_git(
                git, hooks,
                ["fetch", "--depth", "1", "--no-tags", "--", parsed.url, wanted],
                env, repo, cancel, deadline, progress, progress_detail,
                follow_redirects=follow_redirects,
            )
        resolved = _run_git(
            git, hooks, ["rev-parse", "--verify", "FETCH_HEAD^{commit}"],
            env, repo, cancel, deadline, progress, progress_detail,
        ).strip().splitlines()[-1]
        if not _HEX_RE.fullmatch(resolved):
            raise GitInstallError("Git 未返回有效提交。")

        repo_paths = sorted(expected_limits)
        index = _run_git(
            git, hooks, ["ls-tree", "-z", "-r", "-l", "--full-tree", "FETCH_HEAD", "--", *repo_paths],
            env, repo, cancel, deadline, progress, progress_detail,
        )
        present_repo_paths = _check_sparse_index(index, expected_limits)
        if not present_repo_paths:
            raise FileNotFoundError("ENOENT")

        progress("正在拉取皮肤文件")
        _run_git(git, hooks, ["sparse-checkout", "init", "--no-cone"], env, repo, cancel, deadline, progress, progress_detail)
        _run_git(
            git, hooks,
            ["sparse-checkout", "set", "--no-cone", "--", *[f"/{p}" for p in sorted(present_repo_paths)]],
            env, repo, cancel, deadline, progress, progress_detail,
        )
        _run_git(
            git, hooks, ["checkout", "--detach", "--force", "FETCH_HEAD"],
            env, repo, cancel, deadline, progress, progress_detail,
        )

        fetched: set[str] = set()
        for repo_path in sorted(present_repo_paths):
            if _cancelled(cancel):
                raise GitInstallCancelled("Git 安装已取消。")
            rel_path = repo_to_rel[repo_path]
            dest, limit = validated[rel_path]
            checked_file = repo / Path(repo_path)
            current = repo
            for part in Path(repo_path).parts:
                current = current / part
                if _is_link_or_junction(current):
                    raise GitInstallError("Git 仓库包含不允许的链接或目录联接。")
            if not checked_file.is_file():
                continue
            info = checked_file.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
                raise GitInstallError("Size limit exceeded")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(checked_file, dest)
            fetched.add(rel_path)
        return resolved, fetched
    finally:
        cleanup(staging)


def fetch_skin_repo_files(
    source: str | GitSource,
    requests: dict[str, tuple[Path, int]],
    *,
    cancel=None,
    progress: Optional[Callable[[str], None]] = None,
    progress_detail=None,
    parent: str | os.PathLike | None = None,
    timeout: float = 180,
) -> tuple[str, set[str]]:
    """Fetch specific pet/character skin-repo files via blobless sparse checkout."""
    return _fetch_sparse_repo_files(
        source, requests, validator=_validate_skin_repo_path,
        cancel=cancel, progress=progress, progress_detail=progress_detail,
        parent=parent, timeout=timeout,
    )


def fetch_theme_repo_files(
    source: str | GitSource,
    requests: dict[str, tuple[Path, int]],
    *,
    cancel=None,
    progress: Optional[Callable[[str], None]] = None,
    progress_detail=None,
    parent: str | os.PathLike | None = None,
    timeout: float = 180,
) -> tuple[str, set[str]]:
    """Fetch pure-data frontend theme-repo files via blobless sparse checkout (no HTTP redirects)."""
    return _fetch_sparse_repo_files(
        source, requests, validator=_validate_theme_repo_path,
        follow_redirects=False,
        cancel=cancel, progress=progress, progress_detail=progress_detail,
        parent=parent, timeout=timeout,
    )


__all__ = [
    "GitSource", "GitInstallError", "GitInstallCancelled", "GitInstallTimeout",
    "parse_git_source", "sanitize_git_url", "find_git", "clone_git_source",
    "fetch_skin_repo_files", "fetch_theme_repo_files", "cleanup",
    "_is_link_or_junction",
]
