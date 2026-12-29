"""Local CPU streaming & file ASR provider using the official haidass-asr Rust CLI."""
from __future__ import annotations

import array
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import time
import uuid

from umeko_provider_sdk import Provider, ProviderError

from .assets import ASRAssets, platform_key, validate_optional_local_path


MODEL_ID = "haidass-asr-zh-en"
LEGACY_MODEL_IDS = {"x-asr-zh-en-480ms-punct-int8"}
SUPPORTED_MODELS = {MODEL_ID, *LEGACY_MODEL_IDS}
MODEL_NAME = "HAIDASS X-ASR (中英混合流式)"
MAX_WAV_BYTES = 128 * 1024 * 1024
TRANSCRIBE_TIMEOUT = 180.0
SERVE_READY_TIMEOUT = 30.0
SERVE_RESPONSE_TIMEOUT = 15.0


class _ServeProcess:
    """Resident warm `haidass-asr serve` process reused across utterances."""

    def __init__(self, engine: Path, model_dir: Path, threads: int, hotwords_file: str):
        self.key = (str(engine), str(model_dir), int(threads), str(hotwords_file))
        self.lock = threading.Lock()
        self._events: queue.Queue[dict | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._closed = False

        command = [str(engine), "--model-dir", str(model_dir), "--threads", str(threads)]
        if hotwords_file:
            command.extend(["--hotwords-file", hotwords_file])
        command.append("serve")

        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self._proc = subprocess.Popen(
            command,
            cwd=str(engine.parent),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=flags,
        )
        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._drain_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

        ready = self.wait_event(timeout=SERVE_READY_TIMEOUT)
        if not isinstance(ready, dict) or ready.get("type") != "ready":
            detail = self.stderr_tail()
            self.terminate()
            raise ProviderError(
                f"无法启动 HAIDASS ASR 流式服务{('：' + detail) if detail else ''} / "
                "Failed to start HAIDASS ASR streaming daemon"
            )

    def _read_stdout(self) -> None:
        assert self._proc.stdout is not None
        try:
            for raw in self._proc.stdout:
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    self._events.put(event)
        finally:
            self._events.put(None)

    def _drain_stderr(self) -> None:
        assert self._proc.stderr is not None
        for raw in self._proc.stderr:
            text = raw.decode("utf-8", errors="replace").strip()
            if text:
                self._stderr_lines.append(text)
                if len(self._stderr_lines) > 20:
                    del self._stderr_lines[:-20]

    def stderr_tail(self) -> str:
        return " | ".join(self._stderr_lines[-3:])

    def alive(self) -> bool:
        return not self._closed and self._proc.poll() is None

    def send(self, payload: dict) -> None:
        if not self.alive() or self._proc.stdin is None:
            raise ProviderError("HAIDASS ASR 服务已退出 / HAIDASS ASR daemon exited")
        data = (json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")
        try:
            self._proc.stdin.write(data)
            self._proc.stdin.flush()
        except OSError as exc:
            raise ProviderError("向 HAIDASS ASR 服务写入音频失败 / Failed writing audio to HAIDASS ASR") from exc

    def drain_nowait(self) -> list[dict]:
        items: list[dict] = []
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                break
            if item is None:
                self._closed = True
                break
            items.append(item)
        return items

    def wait_event(self, timeout: float = SERVE_RESPONSE_TIMEOUT) -> dict | None:
        try:
            item = self._events.get(timeout=timeout)
        except queue.Empty:
            return None
        if item is None:
            self._closed = True
            return None
        return item

    def terminate(self) -> None:
        self._closed = True
        try:
            if self._proc.stdin is not None:
                self._proc.stdin.close()
        except OSError:
            pass
        if self._proc.poll() is None:
            try:
                self._proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                try:
                    self._proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    pass


class _HaidassServeSession:
    """Single live dictation utterance bound to a resident `_ServeProcess`."""

    def __init__(self, provider: "HaidassASRProvider", daemon: _ServeProcess):
        self._provider = provider
        self._daemon = daemon
        self._utterance_id = f"utt-{uuid.uuid4().hex[:12]}"
        self._sample_rate = 16000
        self._started = False
        self._finished = False
        self._closed = False
        self._last_text = ""
        self._last_stable = ""
        self._last_revision = 0
        while not self._daemon.lock.acquire(timeout=0.2):
            provider.check_cancelled()

    def start(self, sample_rate: int = 16000) -> None:
        if self._closed:
            raise ProviderError("语音流会话已关闭 / Transcription stream already closed")
        self._sample_rate = max(8000, min(48000, int(sample_rate or 16000)))
        self._daemon.drain_nowait()
        self._daemon.send({"type": "start", "id": self._utterance_id, "sample_rate": self._sample_rate})
        deadline = time.monotonic() + SERVE_RESPONSE_TIMEOUT
        while time.monotonic() < deadline:
            ev = self._daemon.wait_event(timeout=0.5)
            if ev is None:
                if not self._daemon.alive():
                    raise ProviderError("HAIDASS ASR 服务意外退出 / HAIDASS ASR daemon exited unexpectedly")
                continue
            ev_type = ev.get("type")
            if ev_type == "started" and ev.get("id") == self._utterance_id:
                self._started = True
                return
            if ev_type == "error":
                raise ProviderError(f"HAIDASS ASR 启动失败：{ev.get('message', '')}")
        raise ProviderError("HAIDASS ASR 启动语音会话超时 / Timed out starting ASR utterance")

    def push(self, pcm16_bytes: bytes) -> dict | None:
        if not self._started or self._finished or self._closed or not pcm16_bytes:
            return None
        # Ensure even byte length for Int16 little-endian PCM
        usable = len(pcm16_bytes) - (len(pcm16_bytes) % 2)
        if usable <= 0:
            return None
        samples = array.array("h")
        samples.frombytes(pcm16_bytes[:usable])
        if sys.byteorder == "big":
            samples.byteswap()
        # Protocol limit: max 200 ms per audio message; send in <= 100 ms slices for low latency.
        max_samples = max(160, min(self._sample_rate // 10, self._sample_rate // 5))
        sample_list = samples.tolist()
        for offset in range(0, len(sample_list), max_samples):
            chunk = sample_list[offset:offset + max_samples]
            if not chunk:
                continue
            self._daemon.send({"type": "audio", "id": self._utterance_id, "samples": chunk})

        updated = None
        for ev in self._daemon.drain_nowait():
            ev_type = ev.get("type")
            if ev_type == "partial" and ev.get("id") == self._utterance_id:
                text = str(ev.get("text", "")).strip()
                stable = str(ev.get("stable_prefix", "")).strip()
                rev = int(ev.get("revision", self._last_revision))
                if text != self._last_text or rev > self._last_revision:
                    self._last_text = text
                    self._last_stable = stable
                    self._last_revision = rev
                    updated = {"text": text, "stable_prefix": stable, "revision": rev}
            elif ev_type == "error" and ev.get("id") in (None, self._utterance_id):
                raise ProviderError(f"HAIDASS ASR 转写错误：{ev.get('message', '')}")
        return updated

    def finish(self) -> str:
        if not self._started or self._closed:
            return self._last_text
        if self._finished:
            return self._last_text
        self._finished = True
        self._daemon.send({"type": "finish", "id": self._utterance_id})
        deadline = time.monotonic() + SERVE_RESPONSE_TIMEOUT
        while time.monotonic() < deadline:
            ev = self._daemon.wait_event(timeout=0.5)
            if ev is None:
                if not self._daemon.alive():
                    return self._last_text
                continue
            ev_type = ev.get("type")
            if ev_type == "partial" and ev.get("id") == self._utterance_id:
                self._last_text = str(ev.get("text", "")).strip()
            elif ev_type == "final" and ev.get("id") == self._utterance_id:
                self._last_text = str(ev.get("text", "")).strip()
                return self._last_text
            elif ev_type == "error" and ev.get("id") in (None, self._utterance_id):
                raise ProviderError(f"HAIDASS ASR 收尾失败：{ev.get('message', '')}")
        return self._last_text

    def cancel(self) -> None:
        if not self._started or self._finished or self._closed:
            return
        self._finished = True
        try:
            self._daemon.send({"type": "cancel", "id": self._utterance_id})
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                ev = self._daemon.wait_event(timeout=0.25)
                if ev is None:
                    if not self._daemon.alive():
                        break
                    continue
                if ev.get("type") in ("cancelled", "final") and ev.get("id") == self._utterance_id:
                    return
            # Unresponsive daemon: reset cleanly so next utterance starts fresh.
            self._provider._reset_daemon(self._daemon)
        except ProviderError:
            self._provider._reset_daemon(self._daemon)

    def close(self) -> None:
        if self._closed:
            return
        try:
            if self._started and not self._finished:
                self.cancel()
        finally:
            self._closed = True
            self._daemon.lock.release()


class HaidassASRProvider(Provider):
    def __init__(self, context):
        super().__init__(context)
        self.assets = ASRAssets(context, self.check_cancelled)
        self._daemon_lock = threading.Lock()
        self._daemon: _ServeProcess | None = None

    def check_cancelled(self) -> None:
        if self.context.cancelled.is_set() or self.context.request_cancelled.is_set():
            raise ProviderError("操作已取消 / Operation cancelled")

    def _threads(self) -> int:
        raw = self.context.config.get("threads", 2)
        if type(raw) is not int or not 0 <= raw <= 64:
            raise ProviderError("线程数须为 0 至 64（0 表示默认 2 线程） / Set threads to 0-64")
        return 2 if raw == 0 else raw

    def _hotwords_file(self) -> str:
        raw = str(self.context.config.get("hotwords_file", "") or "").strip()
        if not raw:
            return ""
        path = Path(validate_optional_local_path(raw, "hotwords_file"))
        if not path.is_file():
            raise ProviderError("找不到指定的热词文件 / Hotwords file not found")
        return str(path.resolve())

    def authenticate(self, credentials: dict[str, str]) -> dict:
        platform_key()
        model_dir = validate_optional_local_path(credentials.get("model_directory", ""), "model_directory")
        engine_path = validate_optional_local_path(credentials.get("engine_path", ""), "engine_path")
        self.context.secrets.set("model_directory", model_dir)
        self.context.secrets.set("engine_path", engine_path)
        self._reset_daemon()
        return {"label": "HAIDASS ASR (Local)"}

    def list_models(self, refresh: bool = False) -> list[dict]:
        platform_key()
        return [{"id": MODEL_ID, "name": MODEL_NAME}]

    def card_status(self) -> str:
        en = self.context.language == "en"
        try:
            platform_key()
        except ProviderError as exc:
            return str(exc)
        has_engine, has_weights = self.assets.quick_status()
        if has_engine and has_weights:
            return "Ready: offline streaming ZH-EN ASR" if en else "已就绪：本地中英混合实时流式识别"
        if not has_engine and not has_weights:
            return "Setup needed: missing engine and weights" if en else "待部署：缺少本机 ASR 引擎与权重"
        if not has_engine:
            return "Setup needed: missing native ASR engine" if en else "待部署：缺少本机 ASR 引擎"
        return "Setup needed: missing X-ASR weights" if en else "待部署：缺少 X-ASR 权重"

    def events(self, model, messages, tools, max_tokens, parameters):
        raise ProviderError("此供应商仅支持语音转写，不支持聊天 / Transcription only")

    def _get_or_start_daemon(self, engine: Path, model_dir: Path, threads: int, hotwords: str) -> _ServeProcess:
        desired = (str(engine), str(model_dir), int(threads), str(hotwords))
        with self._daemon_lock:
            if self._daemon is not None and self._daemon.alive() and self._daemon.key == desired:
                return self._daemon
            if self._daemon is not None:
                self._daemon.terminate()
                self._daemon = None
            self._daemon = _ServeProcess(engine, model_dir, threads, hotwords)
            return self._daemon

    def _reset_daemon(self, expected: _ServeProcess | None = None) -> None:
        with self._daemon_lock:
            if self._daemon is None:
                return
            if expected is not None and self._daemon is not expected:
                return
            self._daemon.terminate()
            self._daemon = None

    def open_transcription_stream(self, model: str, parameters: dict):
        if model not in SUPPORTED_MODELS:
            raise ProviderError("未知的 HAIDASS ASR 模型 / Unknown HAIDASS ASR model")
        platform_key()
        self.check_cancelled()
        engine, model_dir = self.assets.ensure_ready()
        threads = self._threads()
        hotwords = self._hotwords_file()
        daemon = self._get_or_start_daemon(engine, model_dir, threads, hotwords)
        return _HaidassServeSession(self, daemon)

    def transcribe_audio(self, model: str, audio: bytes, parameters: dict) -> dict:
        if model not in SUPPORTED_MODELS:
            raise ProviderError("未知的 HAIDASS ASR 模型 / Unknown HAIDASS ASR model")
        if not isinstance(audio, (bytes, bytearray)) or not 44 < len(audio) <= MAX_WAV_BYTES:
            raise ProviderError("音频数据无效或超出大小限制 / Invalid or oversized WAV audio")
        platform_key()
        self.check_cancelled()
        engine, model_dir = self.assets.ensure_ready()
        threads = self._threads()
        hotwords = self._hotwords_file()

        with tempfile.TemporaryDirectory(prefix="haidass-asr-", dir=self.context.state_dir) as tmp:
            wav_path = Path(tmp) / "input.wav"
            wav_path.write_bytes(audio)
            command = [str(engine), "--model-dir", str(model_dir), "--threads", str(threads)]
            if hotwords:
                command.extend(["--hotwords-file", hotwords])
            command.extend(["transcribe", str(wav_path), "--json"])
            flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
            try:
                with subprocess.Popen(
                    command,
                    cwd=str(engine.parent),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    creationflags=flags,
                ) as proc:
                    deadline = time.monotonic() + TRANSCRIBE_TIMEOUT
                    stdout = b""
                    stderr = b""
                    try:
                        while True:
                            self.check_cancelled()
                            if time.monotonic() >= deadline:
                                raise ProviderError("本地语音转写超时 / Local ASR transcription timed out")
                            try:
                                stdout, stderr = proc.communicate(timeout=0.2)
                                break
                            except subprocess.TimeoutExpired:
                                continue
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.communicate()
                    if proc.returncode:
                        err = stderr.decode("utf-8", errors="replace").strip()
                        raise ProviderError(
                            f"HAIDASS ASR 转写失败（退出码 {proc.returncode}）{('：' + err) if err else ''}"
                        )
            except OSError as exc:
                raise ProviderError("无法运行 HAIDASS ASR 引擎 / Could not run HAIDASS ASR engine") from exc

        try:
            raw = stdout.decode("utf-8", errors="replace").strip()
            payload = json.loads(raw[raw.rfind("\n{") + 1:] if "\n{" in raw else raw)
            text = str(payload.get("text", "")).strip()
        except (ValueError, AttributeError) as exc:
            raise ProviderError("HAIDASS ASR 返回了无效的 JSON 结果 / Invalid JSON output from HAIDASS ASR") from exc
        return {"text": text}

    def close(self) -> None:
        super().close()
        self._reset_daemon()


def create_provider(context):
    return HaidassASRProvider(context)
