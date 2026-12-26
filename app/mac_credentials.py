"""One login Keychain item for Umeko. The disk files only hold its ID and sealed values."""
from __future__ import annotations

import base64
import os
import re
import sys
import threading
import time
import uuid
from pathlib import Path

if sys.platform == "darwin":
    import fcntl
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SERVICE = "umeko-desktop.credentials.v1"
PREFIX = "macvault:v1:"
_LOCK = threading.RLock()
_keys = {}
_retry_after = 0.0


def _keychain(operation, *args):
    # A cancelled dialog must not turn into a burst of prompts from queued jobs.
    global _retry_after
    if time.monotonic() < _retry_after:
        raise RuntimeError("钥匙串未解锁，请稍后重试")
    try:
        return operation(*args)
    except Exception:
        _retry_after = time.monotonic() + 10
        raise RuntimeError("无法访问 macOS 钥匙串，请允许 Umeko 访问后重试") from None


class _MissingKey(RuntimeError):
    pass


def _write_key(backend):
    """Coordinate first use across processes. Never replace a missing/denied item."""
    from .platform_support import shared_app_directory

    override = os.environ.get("UMEKO_DATA_DIR")
    root = Path(override) if override else shared_app_directory()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / "keychain-v1.id"
    with path.open("a+", encoding="ascii") as marker:
        fcntl.flock(marker, fcntl.LOCK_EX)
        marker.seek(0)
        identifier = marker.read().strip()
        if identifier:
            try:
                return identifier, _cipher(backend, identifier)
            except _MissingKey:
                # A user may have reset their login Keychain. A new explicit
                # save gets a fresh ID. Existing envelopes retain the old ID.
                pass
        identifier = uuid.uuid4().hex
        key = AESGCM.generate_key(bit_length=256)
        _keychain(backend.set_password, SERVICE, identifier, base64.b64encode(key).decode("ascii"))
        marker.seek(0)
        marker.truncate()
        marker.write(identifier)
        marker.flush()
        _keys[identifier] = AESGCM(key)
        return identifier, _keys[identifier]


def _cipher(backend, identifier):
    if not re.fullmatch("[0-9a-f]{32}", identifier):
        raise ValueError("凭据标识无效")
    if identifier not in _keys:
        stored = _keychain(backend.get_password, SERVICE, identifier)
        if not stored:
            raise _MissingKey("钥匙串中缺少 Umeko 的凭据密钥，请检查登录钥匙串")
        key = base64.b64decode(stored, validate=True)
        if len(key) != 32:
            raise ValueError("钥匙串中的凭据密钥无效")
        _keys[identifier] = AESGCM(key)
    return _keys[identifier]


def protect(backend, value, decrypt, account):
    with _LOCK:
        if decrypt and value.startswith("keyring:"):
            old = _keychain(backend.get_password, "umeko-desktop", value[8:])
            if old is None:
                raise RuntimeError("系统密钥环中缺少凭据，请检查密钥环或重新配置")
            return old
        # Do not bind a credential to an absolute path. Profiles can move.
        context = (PREFIX + (account or "network-proxy")).encode("utf-8")
        if not decrypt:
            identifier, cipher = _write_key(backend)
            nonce = os.urandom(12)
            sealed = cipher.encrypt(nonce, value.encode("utf-8"), context)
            return PREFIX + identifier + ":" + base64.b64encode(nonce + sealed).decode("ascii")
        if not value.startswith(PREFIX):
            raise RuntimeError("凭据不属于此平台，请在设置中重新输入")
        identifier, _, encoded = value[len(PREFIX):].partition(":")
        data = base64.b64decode(encoded, validate=True)
        if len(data) < 28:
            raise ValueError("凭据数据不完整")
        try:
            return _cipher(backend, identifier).decrypt(data[:12], data[12:], context).decode("utf-8")
        except InvalidTag:
            raise ValueError("凭据校验失败，请检查配置文件") from None
