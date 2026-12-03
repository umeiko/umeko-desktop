"""Local asset verification and offline archive unpacking for HAIDASS ASR."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import tarfile
import tempfile
import zipfile

from umeko_provider_sdk import ProviderError


PACKAGE = Path(__file__).resolve().parents[1]
ASSETS = json.loads((PACKAGE / "assets.json").read_text(encoding="utf-8"))
CHUNK_SIZE = 1024 * 1024


def platform_key() -> str:
    system = platform.system()
    machine = platform.machine().lower()
    if system == "Windows" and machine in {"amd64", "x86_64"}:
        return "windows-x86_64"
    if system == "Linux" and machine in {"amd64", "x86_64"}:
        return "linux-x86_64"
    if system == "Darwin" and machine in {"arm64", "aarch64"}:
        return "macos-arm64"
    if system == "Darwin" and machine in {"amd64", "x86_64"}:
        return "macos-x86_64"
    raise ProviderError(
        "支持 Windows x64、Linux x64、macOS Apple Silicon 与 macOS Intel / "
        "Supports Windows x64, Linux x64, macOS Apple Silicon, and macOS Intel"
    )


def validate_optional_local_path(raw: str, label: str) -> str:
    value = str(raw or "").strip().strip('"')
    if not value:
        return ""
    path = Path(value).expanduser()
    if not path.is_absolute() or str(path).startswith(("\\\\", "//")):
        raise ProviderError(f"请输入 {label} 的本机绝对路径 / Use an absolute local path for {label}")
    return str(path)


def _sha256_file(path: Path, cancelled=None) -> tuple[int, str]:
    digest = hashlib.sha256()
    total = 0
    with path.open("rb") as stream:
        while chunk := stream.read(CHUNK_SIZE):
            if cancelled is not None:
                cancelled()
            total += len(chunk)
            digest.update(chunk)
    return total, digest.hexdigest()


def _verify_cached_file(path: Path, expected_sha256: str, expected_bytes: int | None = None,
                        marker_dir: Path | None = None, marker_name: str | None = None,
                        cancelled=None) -> bool:
    try:
        stat = path.stat()
    except OSError:
        return False
    if expected_bytes is not None and stat.st_size != expected_bytes:
        return False
    marker = None
    if marker_dir is not None and marker_name is not None:
        marker = marker_dir / marker_name
        try:
            saved = json.loads(marker.read_text(encoding="utf-8"))
            if (saved.get("path") == str(path.resolve())
                    and saved.get("sha256") == expected_sha256
                    and saved.get("size") == stat.st_size
                    and saved.get("mtime_ns") == stat.st_mtime_ns):
                return True
        except (OSError, ValueError):
            pass
    size, digest = _sha256_file(path, cancelled=cancelled)
    if expected_bytes is not None and size != expected_bytes:
        return False
    if digest != expected_sha256:
        return False
    if marker is not None:
        try:
            marker_dir.mkdir(parents=True, exist_ok=True)
            marker.write_text(json.dumps({
                "path": str(path.resolve()),
                "sha256": expected_sha256,
                "size": stat.st_size,
                "mtime_ns": stat.st_mtime_ns,
            }), encoding="utf-8")
        except OSError:
            pass
    return True


def _safe_rel_parts(member_name: str) -> tuple[str, ...]:
    posix = PurePosixPath(member_name.replace("\\", "/"))
    parts = [part for part in posix.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts) or posix.is_absolute():
        raise ProviderError("归档包含非法路径 / Archive contains an invalid path")
    return tuple(parts)


class ASRAssets:
    def __init__(self, context, cancelled):
        self.context = context
        self.cancelled = cancelled
        self.archives_dir = context.state_dir / "archives"
        self.engine_dir = context.state_dir / f"engine-{ASSETS['engineVersion']}"
        self.weights_root = context.state_dir / f"weights-{ASSETS['weightsRelease']}"
        self.weights_dir = self.weights_root / ASSETS["weights"]["modelId"]
        self.cache_dir = context.state_dir / ".verified"

    def _status(self, zh: str, en: str) -> None:
        cb = self.context.report_status
        if cb is not None:
            cb(en if self.context.language == "en" else zh)

    def _credentials(self) -> dict[str, str]:
        return {
            "model_directory": str(self.context.secrets.get("model_directory", "") or "").strip(),
            "engine_path": str(self.context.secrets.get("engine_path", "") or "").strip(),
        }

    def engine_spec(self) -> dict:
        return ASSETS["engines"][platform_key()]

    def weights_spec(self) -> dict:
        return ASSETS["weights"]

    def _imported_asset_dir(self, kind: str) -> Path | None:
        if self.context.profile_dir is None:
            return None
        root = self.context.profile_dir / "model-assets" / "haidass-asr"
        try:
            revision = (root / f"{kind}.txt").read_text(encoding="ascii").strip()
        except OSError:
            return None
        if len(revision) != 64 or any(c not in "0123456789abcdef" for c in revision):
            return None
        path = root / kind / revision
        return path if path.is_dir() else None

    def _candidate_engine_files(self, creds: dict[str, str]) -> list[Path]:
        spec = self.engine_spec()
        exe = spec["executable"]
        candidates: list[Path] = []
        raw_engine = creds.get("engine_path", "")
        if raw_engine:
            p = Path(raw_engine).expanduser()
            if p.is_file():
                candidates.append(p)
            elif p.is_dir():
                candidates.append(p / exe)
                candidates.append(p / spec["archiveStem"] / exe)
        raw_model = creds.get("model_directory", "")
        if raw_model:
            mp = Path(raw_model).expanduser()
            if mp.is_dir():
                candidates.append(mp / exe)
                candidates.append(mp.parent / "engines" / platform_key() / exe)
        imported = self._imported_asset_dir("engine")
        if imported is not None:
            candidates.append(imported / exe)
        candidates.append(self.engine_dir / exe)
        return candidates

    def _candidate_engine_archives(self, creds: dict[str, str]) -> list[Path]:
        spec = self.engine_spec()
        archive_name = spec["archive"]
        candidates: list[Path] = []
        for raw in (creds.get("engine_path", ""), creds.get("model_directory", "")):
            if not raw:
                continue
            p = Path(raw).expanduser()
            if p.is_file() and p.name == archive_name:
                candidates.append(p)
            elif p.is_dir():
                candidates.append(p / archive_name)
        candidates.append(self.archives_dir / archive_name)
        candidates.append(self.context.state_dir / archive_name)
        return candidates

    def _candidate_weight_dirs(self, creds: dict[str, str]) -> list[Path]:
        model_id = self.weights_spec()["modelId"]
        candidates: list[Path] = []
        raw_model = creds.get("model_directory", "")
        if raw_model:
            p = Path(raw_model).expanduser()
            if p.is_dir():
                candidates.append(p)
                candidates.append(p / model_id)
                candidates.append(p / "weights" / model_id)
        imported = self._imported_asset_dir("weights")
        if imported is not None:
            candidates.append(imported)
        candidates.append(self.weights_dir)
        return candidates

    def _candidate_weight_archives(self, creds: dict[str, str]) -> list[Path]:
        archive_name = self.weights_spec()["archive"]
        candidates: list[Path] = []
        raw_model = creds.get("model_directory", "")
        if raw_model:
            p = Path(raw_model).expanduser()
            if p.is_file() and p.name == archive_name:
                candidates.append(p)
            elif p.is_dir():
                candidates.append(p / archive_name)
                candidates.append(p / "weights" / archive_name)
        candidates.append(self.archives_dir / archive_name)
        candidates.append(self.weights_root / archive_name)
        candidates.append(self.context.state_dir / archive_name)
        return candidates

    def _is_valid_engine_file(self, path: Path, verify_hash: bool = True) -> bool:
        spec = self.engine_spec()
        if not path.is_file() or path.name != spec["executable"]:
            return False
        for runtime_name in spec.get("runtimes", []):
            if not (path.parent / runtime_name).is_file():
                return False
        if not verify_hash:
            return True
        if not _verify_cached_file(
            path,
            spec["executableSha256"],
            expected_bytes=spec.get("executableBytes"),
            marker_dir=self.cache_dir,
            marker_name=f"engine-{platform_key()}.json",
            cancelled=self.cancelled,
        ):
            return False
        if os.name != "nt" and not os.access(path, os.X_OK):
            try:
                path.chmod(0o755)
            except OSError:
                return False
        return True

    def _is_valid_weights_dir(self, folder: Path, verify_hash: bool = True) -> bool:
        spec = self.weights_spec()
        if not folder.is_dir():
            return False
        for name, meta in spec["files"].items():
            fpath = folder / name
            if not fpath.is_file():
                return False
            if verify_hash:
                if not _verify_cached_file(
                    fpath,
                    meta["sha256"],
                    expected_bytes=meta["bytes"],
                    marker_dir=self.cache_dir,
                    marker_name=f"weight-{name}.json",
                    cancelled=self.cancelled,
                ):
                    return False
        return True

    def quick_status(self) -> tuple[bool, bool]:
        """Fast local presence check for UI card_status (no full SHA-256 hashing)."""
        try:
            creds = self._credentials()
            has_engine = any(self._is_valid_engine_file(p, verify_hash=False) for p in self._candidate_engine_files(creds))
            has_weights = any(self._is_valid_weights_dir(d, verify_hash=False) for d in self._candidate_weight_dirs(creds))
            return has_engine, has_weights
        except ProviderError:
            return False, False

    def _extract_engine_archive(self, archive: Path) -> Path:
        spec = self.engine_spec()
        self._status(f"正在校验并解包 {archive.name}", f"Verifying and unpacking {archive.name}")
        size, digest = _sha256_file(archive, cancelled=self.cancelled)
        if size != spec["archiveBytes"] or digest != spec["archiveSha256"]:
            raise ProviderError(
                f"ASR 引擎归档 {archive.name} 的 SHA-256 校验失败，请重新下载官方文件 / "
                f"Checksum mismatch for {archive.name}"
            )
        needed = {spec["executable"], *spec.get("runtimes", [])}
        self.engine_dir.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".asr-engine-", dir=self.engine_dir.parent) as tmp:
            stage = Path(tmp) / "extracted"
            stage.mkdir()
            found: dict[str, Path] = {}
            if archive.name.endswith(".zip"):
                with zipfile.ZipFile(archive) as zf:
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        parts = _safe_rel_parts(info.filename)
                        leaf = parts[-1]
                        if leaf in needed:
                            dest = stage / leaf
                            with zf.open(info) as src, dest.open("wb") as dst:
                                shutil.copyfileobj(src, dst, CHUNK_SIZE)
                            found[leaf] = dest
            else:
                with tarfile.open(archive, "r:gz") as tf:
                    for member in tf.getmembers():
                        if not member.isfile():
                            continue
                        parts = _safe_rel_parts(member.name)
                        leaf = parts[-1]
                        if leaf in needed:
                            src = tf.extractfile(member)
                            if src is None:
                                continue
                            dest = stage / leaf
                            with src, dest.open("wb") as dst:
                                shutil.copyfileobj(src, dst, CHUNK_SIZE)
                            found[leaf] = dest
            if set(found) != needed:
                raise ProviderError("ASR 引擎归档内容不完整 / Incomplete ASR engine archive")
            self.engine_dir.mkdir(parents=True, exist_ok=True)
            for leaf, src_path in found.items():
                target = self.engine_dir / leaf
                if os.name != "nt" and leaf == spec["executable"]:
                    src_path.chmod(0o755)
                src_path.replace(target)
        exe_path = self.engine_dir / spec["executable"]
        if not self._is_valid_engine_file(exe_path, verify_hash=True):
            raise ProviderError("解包后的 ASR 引擎校验失败 / Extracted ASR engine checksum mismatch")
        return exe_path

    def _extract_weights_archive(self, archive: Path) -> Path:
        spec = self.weights_spec()
        self._status(f"正在校验并解包 {archive.name}", f"Verifying and unpacking {archive.name}")
        size, digest = _sha256_file(archive, cancelled=self.cancelled)
        if size != spec["archiveBytes"] or digest != spec["archiveSha256"]:
            raise ProviderError(
                f"ASR 权重 ZIP {archive.name} 的 SHA-256 校验失败，请重新下载官方文件 / "
                f"Checksum mismatch for {archive.name}"
            )
        needed = set(spec["files"].keys())
        self.weights_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".asr-weights-", dir=self.weights_root) as tmp:
            stage = Path(tmp) / spec["modelId"]
            stage.mkdir()
            found: set[str] = set()
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        continue
                    parts = _safe_rel_parts(info.filename)
                    leaf = parts[-1]
                    if leaf in needed or leaf in ("LICENSE.txt", "NOTICE.txt", "weights-manifest.json"):
                        dest = stage / leaf
                        with zf.open(info) as src, dest.open("wb") as dst:
                            shutil.copyfileobj(src, dst, CHUNK_SIZE)
                        if leaf in needed:
                            found.add(leaf)
            if found != needed:
                raise ProviderError("ASR 权重 ZIP 内容不完整 / Incomplete ASR weights archive")
            self.weights_dir.mkdir(parents=True, exist_ok=True)
            for src_path in stage.iterdir():
                src_path.replace(self.weights_dir / src_path.name)
        if not self._is_valid_weights_dir(self.weights_dir, verify_hash=True):
            raise ProviderError("解包后的 ASR 权重校验失败 / Extracted ASR weights checksum mismatch")
        return self.weights_dir

    def ensure_ready(self) -> tuple[Path, Path]:
        """Resolve and verify (engine_executable, weights_dir), unpacking local archives if present."""
        creds = self._credentials()
        engine_path: Path | None = None
        for cand in self._candidate_engine_files(creds):
            if self._is_valid_engine_file(cand, verify_hash=True):
                engine_path = cand.resolve()
                break
        if engine_path is None:
            for arc in self._candidate_engine_archives(creds):
                if arc.is_file():
                    engine_path = self._extract_engine_archive(arc).resolve()
                    break

        weights_dir: Path | None = None
        for cand in self._candidate_weight_dirs(creds):
            if self._is_valid_weights_dir(cand, verify_hash=True):
                weights_dir = cand.resolve()
                break
        if weights_dir is None:
            for arc in self._candidate_weight_archives(creds):
                if arc.is_file():
                    weights_dir = self._extract_weights_archive(arc).resolve()
                    break

        if engine_path is not None and weights_dir is not None:
            return engine_path, weights_dir

        en = self.context.language == "en"
        missing_lines: list[str] = []
        if engine_path is None:
            es = self.engine_spec()
            missing_lines.append(
                f"- Engine ({es['label']}): {ASSETS['engineReleaseUrl']}{es['archive']} · SHA-256 {es['archiveSha256']}"
            )
        if weights_dir is None:
            ws = self.weights_spec()
            missing_lines.append(
                f"- Weights (X-ASR ZH-EN INT8, ~{ws['archiveBytes'] // (1024 * 1024)} MB): "
                f"{ASSETS['weightsReleaseUrl']}{ws['archive']} · SHA-256 {ws['archiveSha256']}"
            )
        target_dir = self.archives_dir
        if en:
            header = (
                f"HAIDASS ASR assets not ready. Download the missing official archive(s) below into "
                f"{target_dir} without unpacking, verify SHA-256, and retry voice transcription; "
                "the Provider verifies and unpacks locally (or point model_directory / engine_path to an already extracted All-in-One folder)."
            )
            cleanup = (
                "After the first successful transcription, verify the recognized text and remove only this setup's "
                "downloaded archive(s) that are no longer needed. Keep the active engine and unpacked weights."
            )
        else:
            header = (
                f"HAIDASS ASR 资产未就绪。请将以下缺失的官方压缩包下载到 {target_dir}（无需手动解压），"
                "核对 SHA-256 后重试语音转写，Provider 会在本地自动校验并解包（也可将 model_directory / engine_path 直接指向离线完整包解压后的目录）。"
            )
            cleanup = (
                "首次语音转写成功并确认结果可用后，仅清理本次部署下载且已不再需要的压缩包；"
                "保留正在使用的引擎、已解包权重与配置，不要清理其他文件。"
            )
        raise ProviderError("MODEL_NOT_READY: " + header + "\n" + "\n".join(missing_lines) + "\n" + cleanup)
