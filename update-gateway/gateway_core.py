"""Core storage, archive inspection, ALB URL resolution, auth, and analytics
for the Umeko third-party update server gateway (protocol: umeko-update-v1).

Uses only Python 3 standard library so the gateway deploys cleanly anywhere
without third-party packages.
"""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import lzma
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import stat
import struct
import tarfile
import threading
import time
import urllib.parse
import zipfile
import zlib

PROTOCOL_VERSION = "umeko-update-v1"
SUPPORTED_PLATFORMS = ("windows-x64", "macos-arm64", "macos-x64", "linux-x64")
# Older databases key portable archives by platform. Reserve a separate key for
# the Windows installer so no migration or republishing of existing ZIPs is needed.
MSI_SLOT = "windows-x64-msi"
MAX_ARCHIVE_BYTES = 2 * 1024 ** 3
MAX_PLUGIN_BYTES = 128 * 1024 ** 2
MAX_PROVIDER_BYTES = 20 * 1024 ** 2
SESSION_TTL_SECONDS = 24 * 3600
FILENAME_PATTERN = re.compile(
    r"^Umeko-(?P<version>\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)-(?P<platform>windows-x64|macos-arm64|macos-x64|linux-x64)(?:-(?P<commit>[0-9a-fA-F]{7,40}))?(?P<ext>\.zip|\.tar\.gz|\.msi)$"
)
SEMVER_PATTERN = re.compile(
    r"^[vV]?(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def version_key(value: str):
    match = SEMVER_PATTERN.fullmatch(str(value or "").strip())
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    prerelease = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split(".")) if pre else ()
    return int(major), int(minor), int(patch or 0), 0 if pre else 1, prerelease


def normalize_base_path(raw: str) -> str:
    text = str(raw or "").strip()
    if not text or text == "/":
        return ""
    if not text.startswith("/"):
        text = "/" + text
    return text.rstrip("/")


def normalize_public_url(raw: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    parsed = urllib.parse.urlsplit(text)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("对外根路径必须以 http:// 或 https:// 开头并包含有效主机名。")
    if parsed.username or parsed.password or parsed.fragment or parsed.query:
        raise ValueError("对外根路径不能包含凭据、查询参数或锚点。")
    clean_path = (parsed.path or "").rstrip("/")
    return urllib.parse.urlunsplit((scheme, parsed.netloc, clean_path, "", ""))


def sanitize_filename(name: str) -> str:
    base = Path(str(name or "").replace("\\", "/")).name.strip()
    if not base or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", base):
        raise ValueError("文件名不合法，仅允许字母、数字及 . _ - 字符。")
    lower = base.lower()
    if not lower.endswith((".zip", ".tar.gz", ".msi")):
        raise ValueError("仅支持上传 .msi、.zip 或 .tar.gz 格式的安装包。")
    return base


def _check_msi(path: Path, size: int):
    """Check the compound file and Windows Installer database class, without running it."""
    with path.open("rb") as stream:
        header = stream.read(512)
        if len(header) != 512 or header[:8] != bytes.fromhex("D0CF11E0A1B11AE1"):
            raise ValueError("文件不是有效的 Windows Installer 安装包。")
        major, order, shift = struct.unpack_from("<HHH", header, 26)
        if order != 0xFFFE or (major, shift) not in ((3, 9), (4, 12)):
            raise ValueError("MSI 文件头无效。")
        sector = 1 << shift
        directory = (struct.unpack_from("<I", header, 48)[0] + 1) * sector
        # WiX packages may include trailing data beyond the compound file.
        if directory + sector > size:
            raise ValueError("MSI 文件不完整。")
        stream.seek(directory)
        root = stream.read(128)
        # CLSID_MsiDatabase, in compound-file byte order (not a patch or transform).
        if len(root) != 128 or root[66] != 5 or root[80:96] != bytes.fromhex("84100C0000000000C000000000000046"):
            raise ValueError("文件不是 Windows Installer 数据库。")


def _package_info(row) -> dict:
    package = dict(row)
    slot = package["platform"]
    platform = "windows-x64" if slot == MSI_SLOT else slot
    fmt = "msi" if slot == MSI_SLOT else "tar.gz" if package["filename"].endswith(".tar.gz") else "zip"
    return {**package, "platform": platform, "slot": slot, "format": fmt,
            "latest_path": f"/downloads/{platform}/latest.{fmt}"}


def _map_platform(system: str, architecture: str) -> str:
    sys_norm = str(system or "").strip().lower()
    arch_norm = str(architecture or "").strip().lower()
    family = {"windows": "windows", "win32": "windows", "darwin": "macos", "macos": "macos", "linux": "linux"}.get(sys_norm, "")
    arch = "arm64" if arch_norm in ("arm64", "aarch64") else "x64" if arch_norm in ("amd64", "x86_64", "x64") else ""
    combined = f"{family}-{arch}" if family and arch else ""
    return combined if combined in SUPPORTED_PLATFORMS else ""


def inspect_archive(archive_path: Path, original_filename: str, *, platform_override: str = "", version_override: str = "") -> dict:
    """Read portable bundle metadata or validate a manually uploaded Windows MSI."""
    safe_name = sanitize_filename(original_filename)
    size = archive_path.stat().st_size
    if size <= 0 or size > MAX_ARCHIVE_BYTES:
        raise ValueError("安装包大小无效或超过 2 GiB 限制。")

    build_info = {}
    lower = safe_name.lower()
    if lower.endswith(".msi"):
        _check_msi(archive_path, size)
    elif lower.endswith(".zip"):
        try:
            with zipfile.ZipFile(archive_path, "r") as zf:
                bad = zf.testzip()
                if bad is not None:
                    raise ValueError(f"ZIP 压缩包校验损坏：{bad}")
                candidates = [
                    name for name in zf.namelist()
                    if name.replace("\\", "/").endswith("/build-info.json") or name == "build-info.json"
                ]
                candidates.sort(key=lambda n: (n.count("/"), len(n)))
                for candidate in candidates:
                    try:
                        parsed = json.loads(zf.read(candidate).decode("utf-8"))
                        if isinstance(parsed, dict) and parsed.get("version"):
                            build_info = parsed
                            break
                    except (ValueError, UnicodeDecodeError, KeyError):
                        continue
        except zipfile.BadZipFile as err:
            raise ValueError("上传的文件不是有效的 ZIP 压缩包。") from err
    elif lower.endswith(".tar.gz"):
        try:
            with tarfile.open(archive_path, "r:gz") as tf:
                members = [
                    m for m in tf.getmembers()
                    if m.isfile() and (m.name.replace("\\", "/").endswith("/build-info.json") or m.name == "build-info.json")
                ]
                members.sort(key=lambda m: (m.name.count("/"), len(m.name)))
                for member in members:
                    extracted = tf.extractfile(member)
                    if extracted is None:
                        continue
                    try:
                        parsed = json.loads(extracted.read(1024 * 1024).decode("utf-8"))
                        if isinstance(parsed, dict) and parsed.get("version"):
                            build_info = parsed
                            break
                    except (ValueError, UnicodeDecodeError):
                        continue
        except (tarfile.TarError, OSError) as err:
            raise ValueError("上传的文件不是有效的 tar.gz 压缩包。") from err

    fn_match = FILENAME_PATTERN.match(safe_name)
    fn_version = fn_match.group("version") if fn_match else ""
    fn_platform = fn_match.group("platform") if fn_match else ""
    fn_commit = (fn_match.group("commit") or "") if fn_match else ""

    if lower.endswith(".msi"):
        if (fn_platform and fn_platform != "windows-x64") or platform_override not in ("", "windows-x64"):
            raise ValueError("仅支持 Windows x64 的 Umeko MSI 安装包。")
        if not fn_version and not version_override:
            raise ValueError("请使用 Umeko-版本号-windows-x64-提交号.msi 文件名，或手动填写版本号。")
        if fn_version and version_override and version_override.lstrip("vV") != fn_version:
            raise ValueError("MSI 版本号与文件名不一致。")
        platform_override = "windows-x64"

    version = str(version_override or build_info.get("version") or fn_version or "").strip().lstrip("vV")
    if not version or version_key(version) is None:
        raise ValueError("无法从压缩包（build-info.json 或文件名）自动解析有效版本号，请检查包内容或手动填写版本号。")

    platform = str(
        platform_override
        or _map_platform(build_info.get("system", ""), build_info.get("architecture", ""))
        or fn_platform
        or ""
    ).strip()
    if platform not in SUPPORTED_PLATFORMS:
        # Infer sensible default by extension only if user explicitly passed nothing? Better to require valid platform!
        raise ValueError(
            "无法自动识别目标平台（支持 windows-x64 / macos-arm64 / macos-x64 / linux-x64），请在包内包含 build-info.json 或使用规范文件名。"
        )

    commit = str(build_info.get("commit") or fn_commit or "").strip()[:40]
    built_at = str(build_info.get("builtAt") or "").strip()
    edition = str(build_info.get("edition") or "").strip()

    ext = ".tar.gz" if lower.endswith(".tar.gz") else ".msi" if lower.endswith(".msi") else ".zip"
    if not fn_match:
        short_commit = commit[:7] if re.fullmatch(r"[0-9a-fA-F]{7,40}", commit) else ""
        canonical_name = f"Umeko-{version}-{platform}" + (f"-{short_commit}" if short_commit else "") + ext
    else:
        canonical_name = safe_name

    return {
        "filename": canonical_name,
        "original_filename": safe_name,
        "version": version,
        "tag_name": "v" + version,
        "platform": platform,
        "commit": commit,
        "built_at": built_at,
        "edition": edition,
        "size": size,
        "parsed_from": "manual" if version_override else "build-info.json" if build_info else "filename",
    }


def _plugin_path(raw: str) -> str:
    """Match the two desktop SDKs' portable paths, including harmless ./ markers."""
    if not isinstance(raw, str) or any(c in raw for c in "\\:\0"):
        raise ValueError("插件路径无效。")
    parts = [part for part in raw.split("/") if part != "."]
    if any(not part or part.endswith((".", " ")) or
           re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part, re.I) for part in parts):
        raise ValueError("插件路径包含非法目录或文件名。")
    return "/".join(parts)


def _provider_summary(data: dict) -> str:
    """Check the provider-specific metadata without loading any provider code."""
    description = data.get("description", "")
    if not isinstance(description, str):
        raise ValueError("供应商插件的 description 必须是文本。")
    capabilities = data.get("generationCapabilities", [])
    if (not isinstance(capabilities, list) or
            any(item not in ("image", "speech", "video", "transcription", "embedding") for item in capabilities) or
            len(set(capabilities)) != len(capabilities) or
            ("embedding" in capabilities and capabilities != ["embedding"])):
        raise ValueError("供应商插件的 generationCapabilities 无效。")
    auth = data.get("auth", {})
    fields = auth.get("fields", []) if isinstance(auth, dict) else None
    if not isinstance(fields, list) or len(fields) > 20:
        raise ValueError("供应商插件的认证字段无效。")
    seen = set()
    for field in fields:
        key = field.get("key") if isinstance(field, dict) else None
        if (not isinstance(key, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key)
                or key in seen or not isinstance(field.get("label"), str)):
            raise ValueError("供应商插件的认证字段无效。")
        seen.add(key)
    text = " ".join(description.split())
    return text if len(text) <= 120 else text[:119] + "…"


def _plugin_metadata(archive: zipfile.ZipFile, files: dict, data: dict, note: str) -> dict:
    if not isinstance(data, dict) or type(data.get("apiVersion")) is not int or data["apiVersion"] != 1:
        raise ValueError("请选择 Umeko 的 Widget 或供应商插件 ZIP，清单需声明 apiVersion 1。")
    # The provider SDK historically omits kind. Never fall back from an invalid Widget to a provider.
    widget = data.get("kind") == "umeko-plugin"
    label = "Widget" if widget else "供应商插件"
    identifier, version = data.get("id"), data.get("version")
    id_pattern = r"[a-z0-9][a-z0-9-]{0,63}" if widget else r"[a-z][a-z0-9-]{0,63}"
    if not isinstance(identifier, str) or not re.fullmatch(id_pattern, identifier):
        raise ValueError(f"{label} ID 无效。")
    numeric = r"(?:0|[1-9][0-9]*)"
    part = rf"(?:{numeric}|[0-9]*[A-Za-z-][0-9A-Za-z-]*)"
    semver = rf"{numeric}\.{numeric}\.{numeric}(?:-{part}(?:\.{part})*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
    if not widget:
        semver = r"\d+\.\d+\.\d+(?:-[a-zA-Z0-9.-]+)?"
    if not isinstance(version, str) or not re.fullmatch(semver, version):
        raise ValueError(f"{label}版本号无效。")
    name, entry = data.get("name"), data.get("entrypoint")
    if not isinstance(name, str) or not name.strip() or len(name) > 8000:
        raise ValueError(f"请检查{label}名称。")
    if not isinstance(entry, str):
        raise ValueError(f"{label}清单缺少 entrypoint。")
    script, _, factory = entry.partition(":")
    if not script.endswith(".py") or not factory.isidentifier() or _plugin_path(script) not in files:
        raise ValueError(f"请检查{label}的 entrypoint 和入口脚本。")
    if widget:
        summary = data.get("summary")
        if not isinstance(summary, str) or not summary.strip() or len(summary) > 20 or "\n" in summary or "\r" in summary:
            raise ValueError("Widget 清单需要 20 字以内的单行 summary。")
        agent = data.get("agent")
        document = _plugin_path(agent.get("document", "")) if isinstance(agent, dict) else ""
        if not document.lower().endswith(".md") or document not in files or not 0 < files[document].file_size <= 65536:
            raise ValueError("Widget 的 Agent 文档须为非空 Markdown 文件，最多 64 KiB。")
        required = [data.get("readme", "README.md")]
        required.extend(data[key] for key in ("page", "settingsPage") if data.get(key))
        if any(_plugin_path(key) not in files for key in required):
            raise ValueError("ZIP 缺少 Widget 页面或说明文件。")
    else:
        # Provider manifests have no required kind. Avoid misclassifying a Widget missing its marker.
        if "agent" in data and factory == "create_plugin":
            raise ValueError("无法识别插件类型。Widget 清单需声明 kind 为 umeko-plugin。")
        summary = _provider_summary(data)
    for key, default in (("config", "config.json"), ("configSchema", "config.schema.json")):
        path = _plugin_path(data.get(key, default))
        if path not in files or not files[path].file_size or (widget and files[path].file_size > 65536):
            raise ValueError(f"请检查{label}的 {key} 配置文件。")
        value = json.loads(archive.read(files[path]).decode("utf-8-sig"))
        if key == "configSchema" and not isinstance(value, dict):
            raise ValueError("插件的配置 schema 必须是 JSON 对象。")
    (name + summary).encode("utf-8")  # Reject unpaired JSON surrogates before writing to disk.
    return {"kind": "widget" if widget else "provider", "id": identifier, "version": version,
            "name": " ".join(name.split()), "summary": note or summary.strip()}


def inspect_plugin(path: Path, filename: str, note: str) -> dict:
    """Inspect a recommendation in place. The standalone gateway never runs plugin code."""
    if not filename.lower().endswith(".zip"):
        raise ValueError("请上传 Widget 或供应商插件 ZIP。")
    if path.stat().st_size > MAX_PLUGIN_BYTES:
        raise ValueError("插件 ZIP 超过 128 MiB。")
    note = " ".join(note.split())
    if len(note) > 120:
        raise ValueError("推荐语最多 120 个字。")
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            size = sum(item.file_size for item in entries)
            if len(entries) > 2048 or size > MAX_PLUGIN_BYTES:
                raise ValueError("插件解压后不能超过 128 MiB 或 2048 个条目。")
            files, seen = {}, set()
            for item in entries:
                name = _plugin_path(item.orig_filename.removesuffix("/"))
                if ((not name and not item.is_dir()) or name.casefold() in seen or item.flag_bits & 1 or
                        stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise ValueError("插件 ZIP 包含无效路径、重复项、链接或加密文件。")
                seen.add(name.casefold())
                if not item.is_dir():
                    files[name] = item
            if "manifest.json" not in files:
                roots = [name for name in files if name.endswith("/manifest.json")]
                if len(roots) != 1 or roots[0].count("/") != 1:
                    raise ValueError("请在 ZIP 根目录或唯一的顶层文件夹中放置 manifest.json。")
                prefix = roots[0].removesuffix("manifest.json")
                if not all(name.startswith(prefix) for name in files):
                    raise ValueError("ZIP 内含插件目录以外的文件。")
                files = {name[len(prefix):]: item for name, item in files.items()}
            manifest = files["manifest.json"]
            if manifest.file_size > 65536:
                raise ValueError("插件清单超过 64 KiB。")
            data = json.loads(archive.read(manifest).decode("utf-8-sig"))
            if (isinstance(data, dict) and data.get("kind") != "umeko-plugin"
                    and (len(entries) > 512 or size > MAX_PROVIDER_BYTES)):
                raise ValueError("供应商插件解压后不能超过 20 MiB 或 512 个条目。")
            metadata = _plugin_metadata(archive, files, data, note)
            if archive.testzip():
                raise ValueError("插件 ZIP 完整性检查失败。")
            return metadata
    except (zipfile.BadZipFile, UnicodeError, json.JSONDecodeError, RecursionError,
            RuntimeError, EOFError, zlib.error, lzma.LZMAError, OSError) as exc:
        raise ValueError("无法读取插件 ZIP、清单或配置文件。") from exc


def _recommendation_info(row) -> dict:
    # Keep existing Widget IDs and URLs intact. A colon is invalid in both SDKs' IDs.
    slot = row["id"]
    kind = "provider" if slot.startswith("provider:") else "widget"
    return dict(row, slot=slot, kind=kind, id=slot.removeprefix("provider:"))


def verify_password(password: str, expected_plain: str = "", expected_hash: str = "") -> bool:
    if expected_hash:
        parts = expected_hash.split("$")
        if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
            try:
                iterations = int(parts[1])
                salt = bytes.fromhex(parts[2])
                expected = bytes.fromhex(parts[3])
                actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
                return hmac.compare_digest(actual, expected)
            except ValueError:
                return False
        return False
    return bool(expected_plain) and hmac.compare_digest(password.encode("utf-8"), expected_plain.encode("utf-8"))


def hash_password(password: str, iterations: int = 200_000) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


class AuthManager:
    """Stateless HMAC-SHA256 signed session cookies + Basic Auth + IP rate limiting."""

    def __init__(self, data_dir: Path, username: str, password: str = "", password_hash: str = "", secret: str = ""):
        self.username = username or "admin"
        self.password = password
        self.password_hash = password_hash
        self.generated_password = ""
        if not self.password and not self.password_hash:
            self.generated_password = secrets.token_urlsafe(15)
            self.password = self.generated_password
        secret_file = data_dir / ".session_secret"
        if secret:
            self._secret = secret.encode("utf-8")
        elif secret_file.is_file():
            self._secret = secret_file.read_bytes().strip()
        else:
            raw = secrets.token_hex(32).encode("ascii")
            data_dir.mkdir(parents=True, exist_ok=True)
            secret_file.write_bytes(raw)
            try:
                secret_file.chmod(0o600)
            except OSError:
                pass
            self._secret = raw
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}

    def is_rate_limited(self, ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._failures.get(ip)
            if not bucket:
                return False
            while bucket and now - bucket[0] > 300:
                bucket.popleft()
            return len(bucket) >= 10

    def record_failure(self, ip: str):
        now = time.monotonic()
        with self._lock:
            bucket = self._failures.setdefault(ip, deque())
            while bucket and now - bucket[0] > 300:
                bucket.popleft()
            bucket.append(now)

    def clear_failures(self, ip: str):
        with self._lock:
            self._failures.pop(ip, None)

    def check_credentials(self, username: str, password: str) -> bool:
        user_ok = hmac.compare_digest(str(username or "").encode("utf-8"), self.username.encode("utf-8"))
        pass_ok = verify_password(str(password or ""), self.password, self.password_hash)
        return user_ok and pass_ok

    def create_token(self, username: str) -> str:
        exp = int(time.time()) + SESSION_TTL_SECONDS
        payload = f"{username}:{exp}".encode("utf-8")
        sig = hmac.new(self._secret, payload, hashlib.sha256).hexdigest()
        return f"{username}:{exp}:{sig}"

    def verify_token(self, token: str) -> str | None:
        if not token or token.count(":") != 2:
            return None
        user, exp_str, sig = token.split(":", 2)
        try:
            exp = int(exp_str)
        except ValueError:
            return None
        if exp < int(time.time()):
            return None
        expected = hmac.new(self._secret, f"{user}:{exp}".encode("utf-8"), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig, expected) and hmac.compare_digest(user, self.username):
            return user
        return None


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


class GatewayStore:
    """Thread-safe SQLite metadata & analytics store + atomic package directory."""

    def __init__(self, data_dir: Path, *, default_public_url: str = "", default_base_path: str = ""):
        self.data_dir = Path(data_dir).resolve()
        self.packages_dir = self.data_dir / "packages"
        self.widgets_dir = self.data_dir / "widgets"
        self.tmp_dir = self.data_dir / "tmp"
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.packages_dir.mkdir(parents=True, exist_ok=True)
        self.widgets_dir.mkdir(parents=True, exist_ok=True)
        self.tmp_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "gateway.sqlite"
        self.default_base_path = normalize_base_path(default_base_path)
        self.default_public_url = normalize_public_url(default_public_url) if default_public_url else ""
        self._lock = threading.RLock()
        self._retired: set[Path] = set()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, factory=_ClosingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        return conn

    def _init_db(self):
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS widgets (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    filename TEXT NOT NULL UNIQUE,
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS packages (
                    platform TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    version TEXT NOT NULL,
                    tag_name TEXT NOT NULL,
                    commit_sha TEXT NOT NULL DEFAULT '',
                    built_at TEXT NOT NULL DEFAULT '',
                    edition TEXT NOT NULL DEFAULT '',
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    uploaded_at TEXT NOT NULL,
                    parsed_from TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS release_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    platform TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    version TEXT NOT NULL,
                    commit_sha TEXT NOT NULL DEFAULT '',
                    size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    replaced_filename TEXT NOT NULL DEFAULT '',
                    uploaded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    day TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    platform TEXT NOT NULL DEFAULT '',
                    version TEXT NOT NULL DEFAULT '',
                    filename TEXT NOT NULL DEFAULT '',
                    bytes INTEGER NOT NULL DEFAULT 0,
                    client_ip TEXT NOT NULL DEFAULT '',
                    client_version TEXT NOT NULL DEFAULT '',
                    user_agent TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_events_kind_day ON events(kind, day);
                CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts DESC);
                """
            )
            defaults = {
                "url_mode": "manual" if self.default_public_url else "auto",
                "public_base_url": self.default_public_url,
                "release_notes": "",
            }
            for k, v in defaults.items():
                conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)", (k, v))
            conn.commit()

    def get_settings(self) -> dict:
        with self._lock, self._connect() as conn:
            rows = dict(conn.execute("SELECT key, value FROM settings").fetchall())
        return {
            "url_mode": rows.get("url_mode", "auto"),
            "public_base_url": rows.get("public_base_url", ""),
            "release_notes": rows.get("release_notes", ""),
            "env_base_path": self.default_base_path,
            "env_public_url": self.default_public_url,
        }

    def update_settings(self, *, url_mode: str | None = None, public_base_url: str | None = None, release_notes: str | None = None) -> dict:
        with self._lock, self._connect() as conn:
            if url_mode is not None:
                mode = "manual" if url_mode == "manual" else "auto"
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('url_mode', ?)", (mode,))
            if public_base_url is not None:
                cleaned = normalize_public_url(public_base_url) if str(public_base_url).strip() else ""
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('public_base_url', ?)", (cleaned,))
            if release_notes is not None:
                conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('release_notes', ?)", (str(release_notes),))
            conn.commit()
        return self.get_settings()

    def list_widgets(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            return [_recommendation_info(row) for row in conn.execute("SELECT * FROM widgets ORDER BY uploaded_at DESC, rowid DESC")]

    def publish_widget(self, staged: Path, filename: str, sha256: str, note: str = "") -> dict:
        plugin = inspect_plugin(staged, filename, note)
        slot = "provider:" + plugin["id"] if plugin["kind"] == "provider" else plugin["id"]
        stem = slot.replace(":", ".")
        # Pin copied prompts to their original bytes, even if the version label is reused.
        plugin.update(slot=slot, filename=f"{stem}-{sha256[:16]}.zip", size=staged.stat().st_size,
                      sha256=sha256, uploaded_at=utc_now_iso())
        target = self.widgets_dir / plugin["filename"]
        with self._lock, self._connect() as conn:
            old = conn.execute("SELECT filename, sha256 FROM widgets WHERE id=?", (slot,)).fetchone()
            same = old and old["filename"] == target.name
            if same and old["sha256"] != sha256:
                raise ValueError("文件摘要前缀冲突，请检查上传包。")
            if not same or not target.is_file():
                os.replace(staged, target)
            self._retired.discard(target)
            try:
                conn.execute("""INSERT OR REPLACE INTO widgets
                    (id, name, version, summary, filename, size, sha256, uploaded_at)
                    VALUES (:slot, :name, :version, :summary, :filename, :size, :sha256, :uploaded_at)""", plugin)
                conn.commit()
            except sqlite3.Error:
                if not same:
                    self._remove_file(target)
                raise
            if old and not same:
                self._remove_file(self.widgets_dir / old["filename"])
        return plugin

    def delete_widget(self, slot: str) -> bool:
        with self._lock, self._connect() as conn:
            old = conn.execute("SELECT filename FROM widgets WHERE id=?", (slot,)).fetchone()
            if not old:
                return False
            conn.execute("DELETE FROM widgets WHERE id=?", (slot,))
            conn.commit()
            self._remove_file(self.widgets_dir / old["filename"])
        return True

    def list_packages(self) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM packages ORDER BY platform").fetchall()
        return [_package_info(r) for r in rows]

    def list_history(self, limit: int = 20) -> list[dict]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM release_history ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def get_package(self, platform: str, filename: str | None = None) -> tuple[dict, Path] | None:
        if platform == "widgets":
            with self._lock, self._connect() as conn:
                row = conn.execute("SELECT * FROM widgets WHERE filename=?", (filename,)).fetchone()
                if row:
                    path = (self.widgets_dir / row["filename"]).resolve()
                    if path.is_relative_to(self.widgets_dir) and path.is_file():
                        return dict(_recommendation_info(row), platform="widgets"), path
            return None
        if platform not in SUPPORTED_PLATFORMS:
            return None
        slot = MSI_SLOT if platform == "windows-x64" and (filename or "").endswith(".msi") else platform
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM packages WHERE platform=?", (slot,)).fetchone()
        if not row:
            return None
        pkg = _package_info(row)
        if filename is not None and filename not in (pkg["filename"], "latest." + pkg["format"]):
            return None
        file_path = (self.packages_dir / slot / pkg["filename"]).resolve()
        if not file_path.is_file() or not file_path.is_relative_to(self.packages_dir):
            return None
        return pkg, file_path

    @contextmanager
    def open_package(self, platform: str, filename: str):
        # Hold the lock only until we have a matching file handle and metadata.
        # A new upload must not switch the payload midway through a download.
        with self._lock:
            found = self.get_package(platform, filename)
            if found:
                package, path = found
                stream = path.open("rb")
        if not found:
            yield None
            return
        try:
            with stream:
                yield package, stream
        finally:
            with self._lock:
                if path in self._retired:
                    self._remove_file(path)

    def _remove_file(self, path: Path):
        try:
            path.unlink(missing_ok=True)
            self._retired.discard(path)
        except PermissionError:
            # Windows keeps an in-flight download open until its last reader exits.
            if os.name != "nt":
                raise
            self._retired.add(path)

    def publish_package(
        self,
        staged_path: Path,
        original_filename: str,
        sha256: str,
        *,
        notes: str = "",
        platform_override: str = "",
        version_override: str = "",
    ) -> dict:
        meta = inspect_archive(
            staged_path,
            original_filename,
            platform_override=platform_override,
            version_override=version_override,
        )
        platform = meta["platform"]
        filename = meta["filename"]
        slot = MSI_SLOT if filename.endswith(".msi") else platform
        plat_dir = self.packages_dir / slot
        plat_dir.mkdir(parents=True, exist_ok=True)
        dest_path = (plat_dir / filename).resolve()
        if not dest_path.is_relative_to(plat_dir.resolve()):
            raise ValueError("目标存储路径无效。")

        now = utc_now_iso()
        replaced_filename = ""
        with self._lock:
            with self._connect() as conn:
                old = conn.execute("SELECT filename, version FROM packages WHERE platform=?", (slot,)).fetchone()
                if old:
                    if version_key(meta["version"]) < version_key(old["version"]):
                        raise ValueError("上传版本低于当前版本。如需回退，请先删除对应格式的在线包。")
                    replaced_filename = old["filename"]

            # Atomic replace on disk
            tmp_target = plat_dir / (filename + f".uploading-{secrets.token_hex(6)}")
            shutil.move(str(staged_path), str(tmp_target))
            try:
                os.replace(tmp_target, dest_path)
            finally:
                tmp_target.unlink(missing_ok=True)
            self._retired.discard(dest_path)

            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO packages
                        (platform, filename, version, tag_name, commit_sha, built_at, edition, size, sha256, notes, uploaded_at, parsed_from)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        slot, filename, meta["version"], meta["tag_name"],
                        meta["commit"], meta["built_at"], meta["edition"],
                        meta["size"], sha256.lower(), notes, now, meta["parsed_from"],
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO release_history
                        (platform, filename, version, commit_sha, size, sha256, notes, replaced_filename, uploaded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        platform, filename, meta["version"], meta["commit"],
                        meta["size"], sha256.lower(), notes, replaced_filename, now,
                    ),
                )
                if notes.strip():
                    conn.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('release_notes', ?)", (notes,))
                conn.commit()

            if replaced_filename and replaced_filename != filename:
                old_path = (plat_dir / replaced_filename).resolve()
                if old_path.is_relative_to(plat_dir.resolve()):
                    self._remove_file(old_path)

        return {
            **_package_info({**meta, "platform": slot}),
            "sha256": sha256.lower(),
            "notes": notes,
            "uploaded_at": now,
            "replaced_filename": replaced_filename,
        }

    def delete_package(self, platform: str) -> bool:
        if platform not in (*SUPPORTED_PLATFORMS, MSI_SLOT):
            return False
        with self._lock:
            with self._connect() as conn:
                row = conn.execute("SELECT filename FROM packages WHERE platform=?", (platform,)).fetchone()
                if not row:
                    return False
                filename = row["filename"]
                conn.execute("DELETE FROM packages WHERE platform=?", (platform,))
                conn.commit()
            file_path = (self.packages_dir / platform / filename).resolve()
            if file_path.is_relative_to(self.packages_dir):
                self._remove_file(file_path)
            return True

    def build_manifest(self, public_base_url: str) -> dict | None:
        packages = self.list_packages()
        if not packages:
            return None
        settings = self.get_settings()
        base = public_base_url.rstrip("/")
        # Choose highest semantic version across published platforms for top-level tag_name
        best = max(packages, key=lambda p: (version_key(p["version"]) or (0, 0, 0, 0, ()), p["uploaded_at"]))
        notes = settings.get("release_notes") or best.get("notes") or ""
        assets = []
        installers = []
        for p in packages:
            dl_path = f"/downloads/{urllib.parse.quote(p['platform'])}/{urllib.parse.quote(p['filename'])}"
            dl_url = f"{base}{dl_path}" if base else dl_path
            # Existing clients require exactly one archive per platform in assets.
            collection = installers if p["format"] == "msi" else assets
            collection.append(
                {
                    "name": p["filename"],
                    "platform": p["platform"],
                    "version": p["version"],
                    "commit": p["commit_sha"],
                    "size": int(p["size"]),
                    "digest": "sha256:" + p["sha256"],
                    "browser_download_url": dl_url,
                    "latest_url": base + p["latest_path"],
                    "checksum_url": dl_url + ".sha256",
                    "uploaded_at": p["uploaded_at"],
                }
            )
        return {
            "protocol": PROTOCOL_VERSION,
            "tag_name": best["tag_name"],
            "version": best["version"],
            "name": f"Umeko {best['tag_name']}",
            "published_at": best["uploaded_at"],
            "body": notes,
            "html_url": base + "/downloads/",
            "assets": assets,
            "installers": installers,
        }

    def record_event(
        self,
        *,
        kind: str,
        platform: str = "",
        version: str = "",
        filename: str = "",
        size: int = 0,
        client_ip: str = "",
        client_version: str = "",
        user_agent: str = "",
    ):
        now = datetime.now(timezone.utc)
        ts = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        day = now.strftime("%Y-%m-%d")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO events (ts, day, kind, platform, version, filename, bytes, client_ip, client_version, user_agent)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ts, day, kind, platform, version, filename, int(size), client_ip[:64], client_version[:40], user_agent[:180]),
            )
            conn.commit()

    def get_stats(self, days: int = 14) -> dict:
        days = max(1, min(90, int(days)))
        now = datetime.now(timezone.utc)
        today = now.strftime("%Y-%m-%d")
        day_7 = (now - timedelta(days=6)).strftime("%Y-%m-%d")
        day_30 = (now - timedelta(days=29)).strftime("%Y-%m-%d")
        day_start = (now - timedelta(days=days - 1)).strftime("%Y-%m-%d")

        with self._lock, self._connect() as conn:
            total_dl = conn.execute("SELECT COUNT(*), COALESCE(SUM(bytes), 0) FROM events WHERE kind='download'").fetchone()
            today_dl = conn.execute("SELECT COUNT(*) FROM events WHERE kind='download' AND day=?", (today,)).fetchone()[0]
            dl_7d = conn.execute("SELECT COUNT(*) FROM events WHERE kind='download' AND day>=?", (day_7,)).fetchone()[0]
            dl_30d = conn.execute("SELECT COUNT(*) FROM events WHERE kind='download' AND day>=?", (day_30,)).fetchone()[0]
            total_chk = conn.execute("SELECT COUNT(*) FROM events WHERE kind='check'").fetchone()[0]
            today_chk = conn.execute("SELECT COUNT(*) FROM events WHERE kind='check' AND day=?", (today,)).fetchone()[0]
            uniq_7d = conn.execute("SELECT COUNT(DISTINCT client_ip) FROM events WHERE day>=? AND client_ip!=''", (day_7,)).fetchone()[0]

            daily_rows = conn.execute(
                "SELECT day, kind, COUNT(*) AS cnt FROM events WHERE day>=? GROUP BY day, kind",
                (day_start,),
            ).fetchall()
            by_platform = [
                {"platform": r["platform"] or "unknown", "downloads": r["cnt"], "bytes": r["total_bytes"]}
                for r in conn.execute(
                    "SELECT platform, COUNT(*) AS cnt, COALESCE(SUM(bytes), 0) AS total_bytes FROM events WHERE kind='download' GROUP BY platform ORDER BY cnt DESC"
                ).fetchall()
            ]
            by_version = [
                {"version": r["version"] or "unknown", "downloads": r["cnt"]}
                for r in conn.execute(
                    "SELECT version, COUNT(*) AS cnt FROM events WHERE kind='download' GROUP BY version ORDER BY cnt DESC LIMIT 12"
                ).fetchall()
            ]
            recent = [
                dict(r)
                for r in conn.execute(
                    "SELECT ts, platform, version, filename, bytes, client_ip, client_version FROM events WHERE kind='download' ORDER BY id DESC LIMIT 25"
                ).fetchall()
            ]

        daily_map: dict[str, dict[str, int]] = {}
        for i in range(days):
            d = (now - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
            daily_map[d] = {"date": d, "downloads": 0, "checks": 0}
        for row in daily_rows:
            entry = daily_map.get(row["day"])
            if entry is not None:
                if row["kind"] == "download":
                    entry["downloads"] = row["cnt"]
                elif row["kind"] == "check":
                    entry["checks"] = row["cnt"]

        return {
            "summary": {
                "total_downloads": total_dl[0],
                "total_bytes": total_dl[1],
                "today_downloads": today_dl,
                "downloads_7d": dl_7d,
                "downloads_30d": dl_30d,
                "total_checks": total_chk,
                "today_checks": today_chk,
                "unique_clients_7d": uniq_7d,
            },
            "daily": list(daily_map.values()),
            "by_platform": by_platform,
            "by_version": by_version,
            "recent": recent,
        }
