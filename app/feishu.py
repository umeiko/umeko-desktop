"""Feishu (Lark) group custom-bot webhook notifications.

Only the incoming-webhook direction is supported: the bot can post to the
group it belongs to and cannot read messages or group metadata.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import queue
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

LOG = logging.getLogger("umeko.feishu")

HOOK_HOSTS = ("open.feishu.cn", "open.larksuite.com")
HOOK_PATH = "/open-apis/bot/v2/hook/"
TOKEN = re.compile(r"[A-Za-z0-9_-]{16,128}")
MAX_TEXT = 8000
DEFAULT_TIMEOUT = 8.0


class FeishuError(RuntimeError):
    """A user-facing send failure that never contains the webhook token."""


def normalize_webhook(value) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not text:
        return ""
    if len(text) > 512:
        raise ValueError("飞书 Webhook 地址过长")
    try:
        parts = urllib.parse.urlsplit(text)
        port = parts.port
    except ValueError:
        raise ValueError("请输入飞书群机器人的 Webhook 地址") from None
    host = (parts.hostname or "").lower()
    path = parts.path.rstrip("/")
    token = path[len(HOOK_PATH):] if path.startswith(HOOK_PATH) else ""
    if (parts.scheme != "https" or host not in HOOK_HOSTS or port is not None
            or parts.username or parts.password or parts.query or parts.fragment
            or not TOKEN.fullmatch(token)):
        raise ValueError("请输入飞书群机器人的 Webhook 地址（https://open.feishu.cn/open-apis/bot/v2/hook/…）")
    return "https://" + host + HOOK_PATH + token


def normalize_secret(value) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if len(text) > 128 or any(character in text for character in "\r\n\0"):
        raise ValueError("飞书签名密钥无效")
    return text


def normalize_settings(value, strict: bool = False) -> dict:
    """Return the persisted shape; strict mode raises instead of dropping fields."""
    row = value if isinstance(value, dict) else {}
    result = {"webhook": "", "secret": "", "notifyFinished": row.get("notifyFinished") is True}
    for key, clean in (("webhook", normalize_webhook), ("secret", normalize_secret)):
        try:
            result[key] = clean(row.get(key, ""))
        except ValueError:
            if strict:
                raise
    return result


def mask_webhook(value) -> str:
    try:
        webhook = normalize_webhook(value)
    except ValueError:
        return ""
    if not webhook:
        return ""
    token = webhook.rsplit("/", 1)[-1]
    return "https://" + urllib.parse.urlsplit(webhook).hostname + HOOK_PATH + "••••" + token[-4:]


def build_payload(text, secret: str = "", timestamp=None) -> dict:
    message = text.strip() if isinstance(text, str) else ""
    if not message:
        raise ValueError("消息内容为空")
    payload = {"msg_type": "text", "content": {"text": message[:MAX_TEXT]}}
    secret = secret if isinstance(secret, str) else ""
    if secret:
        stamp = str(int(time.time() if timestamp is None else timestamp))
        digest = hmac.new((stamp + "\n" + secret).encode("utf-8"), b"", hashlib.sha256).digest()
        payload["timestamp"] = stamp
        payload["sign"] = base64.b64encode(digest).decode("ascii")
    return payload


def send(webhook, secret, text, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Post one text message. Raises FeishuError with a safe explanation."""
    try:
        webhook = normalize_webhook(webhook)
    except ValueError as error:
        raise FeishuError(str(error)) from None
    if not webhook:
        raise FeishuError("请先填写飞书群机器人的 Webhook 地址")
    request = urllib.request.Request(
        webhook,
        data=json.dumps(build_payload(text, secret), ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(65536)
    except urllib.error.HTTPError as error:
        detail = _error_detail(error)
        raise FeishuError(detail or ("飞书返回 HTTP %s" % error.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise FeishuError("无法连接飞书，请检查网络后重试") from None
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise FeishuError("飞书返回了无法识别的响应") from None
    if not isinstance(body, dict):
        raise FeishuError("飞书返回了无法识别的响应")
    code = body.get("code", body.get("StatusCode"))
    if code not in (0, "0"):
        detail = body.get("msg") or body.get("message") or "未知原因"
        raise FeishuError("飞书拒绝发送：%s" % _clip(detail))


def _error_detail(error) -> str:
    try:
        body = json.loads(error.read(65536).decode("utf-8"))
        detail = body.get("msg") or body.get("message") if isinstance(body, dict) else ""
    except (OSError, UnicodeDecodeError, ValueError, AttributeError):
        detail = ""
    if detail:
        return "飞书拒绝发送：%s" % _clip(detail)
    return "飞书返回 HTTP %s" % getattr(error, "code", "?")


def _clip(value, limit: int = 160) -> str:
    text = " ".join(str(value or "").split())
    return text[:limit]


def task_message(title, success: bool, language: str = "zh") -> str:
    label = _clip(title, 120) or ("未命名会话" if language != "en" else "Untitled session")
    if language == "en":
        return "Umeko · %s\nSession: %s" % ("Task complete" if success else "Task needs attention", label)
    return "Umeko · %s\n会话：%s" % ("任务完成" if success else "任务未完成", label)


def test_message(language: str = "zh") -> str:
    return ("Umeko is connected to this Feishu group." if language == "en"
            else "Umeko 已连接飞书群通知。")


class Notifier:
    """Bounded background sender used by the desktop process.

    The webhook is the only credential; it is never logged or included in
    errors. Notifications are best-effort: no retries, because a duplicate
    group message is worse than a missing one.
    """

    def __init__(self, sender=send, on_change=None, capacity: int = 32, min_interval: float = 1.0):
        self._sender = sender
        self._on_change = on_change
        self._capacity = capacity
        self._min_interval = max(0.0, min_interval)
        self._lock = threading.Lock()
        self._queue = queue.Queue(maxsize=capacity)
        self._stop = threading.Event()
        self._thread = None
        self._generation = 0
        self._webhook = ""
        self._secret = ""
        self._enabled = False
        self._notify_finished = False
        self._state = "off"
        self._message = "未连接"
        self._last_sent = 0.0
        self._closed = False

    @property
    def configured(self) -> bool:
        with self._lock:
            return bool(self._webhook)

    @property
    def status(self) -> dict:
        with self._lock:
            return {"state": self._state, "message": self._message}

    def configure(self, webhook, secret, enabled: bool, notify_finished: bool = False):
        webhook = normalize_webhook(webhook)
        secret = normalize_secret(secret)
        with self._lock:
            changed = (webhook, secret, bool(enabled), bool(notify_finished)) != (
                self._webhook, self._secret, self._enabled, self._notify_finished)
            self._webhook, self._secret = webhook, secret
            self._enabled, self._notify_finished = bool(enabled), bool(notify_finished)
            if changed:
                self._generation += 1
                self._drain_locked()
                if not webhook or not enabled:
                    self._state, self._message = "off", ("未连接" if not webhook else "已暂停")
                else:
                    self._state, self._message = "ready", "已连接，任务结束后自动通知"
        if changed:
            self._publish()

    def connect(self, language: str = "zh") -> bool:
        with self._lock:
            if not self._webhook:
                return False
            self._enabled = True
            self._generation += 1
            self._drain_locked()
            self._state, self._message = "connecting", "正在连接…"
            generation = self._generation
        self._publish()
        return self._enqueue(test_message(language), generation=generation, test=True)

    def send_text(self, text: str) -> bool:
        """Queue an explicit message; raises when no webhook is configured."""
        with self._lock:
            if self._closed:
                raise FeishuError("飞书通知已关闭")
            if not self._webhook:
                raise FeishuError("请先在设置中连接飞书群通知")
            if not self._enabled:
                raise FeishuError("飞书通知已暂停，请先在设置中重新连接")
            generation = self._generation
        if not isinstance(text, str) or not text.strip():
            raise FeishuError("消息内容为空")
        return self._enqueue(text.strip(), generation=generation)

    def notify_task(self, title, success: bool, language: str = "zh") -> bool:
        with self._lock:
            if not self._webhook or not self._enabled or not self._notify_finished:
                return False
            generation = self._generation
        return self._enqueue(task_message(title, success, language), generation=generation)

    def close(self):
        self._stop.set()
        with self._lock:
            self._closed = True
            self._drain_locked()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)

    def _enqueue(self, text: str, generation: int, test: bool = False) -> bool:
        try:
            self._queue.put_nowait((generation, text, test))
        except queue.Full:
            LOG.warning("Feishu notification queue is full; dropping a message")
            return False
        self._ensure_thread()
        return True

    def _ensure_thread(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(target=self._run, name="umeko-feishu", daemon=True)
            self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            try:
                generation, text, test = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            with self._lock:
                if generation != self._generation or not self._webhook or not self._enabled:
                    continue
                webhook, secret = self._webhook, self._secret
            pause = self._min_interval - (time.monotonic() - self._last_sent)
            if pause > 0:
                self._stop.wait(min(pause, 5.0))
                if self._stop.is_set():
                    return
            try:
                self._sender(webhook, secret, text)
            except FeishuError as error:
                with self._lock:
                    if generation == self._generation:
                        self._state, self._message = "error", str(error)
                self._publish()
                if test:
                    LOG.warning("Feishu connection test failed: %s", error)
            except Exception:
                LOG.exception("Unexpected Feishu notification failure")
                with self._lock:
                    if generation == self._generation:
                        self._state, self._message = "error", "发送飞书通知时出错"
                self._publish()
            else:
                self._last_sent = time.monotonic()
                with self._lock:
                    if generation == self._generation:
                        self._state, self._message = "connected", "已连接"
                self._publish()

    def _drain_locked(self):
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def _publish(self):
        if self._closed:
            return
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:
                LOG.exception("Feishu status listener failed")
