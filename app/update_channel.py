"""Shared protocol and URL validation helpers for third-party update channels.

Protocol: umeko-update-v1
- A third-party update channel URL may be either:
  1. Gateway base / ALB root URL, e.g. https://alb.example.com/umeko-update
     -> automatically resolves to https://alb.example.com/umeko-update/api/v1/latest.json
  2. Direct manifest URL ending in .json, e.g. https://alb.example.com/umeko-update/api/v1/latest.json
- Download URLs in the manifest must stay on the same origin (scheme + host + port)
  as the configured channel URL and carry no embedded credentials or fragments.
"""
from __future__ import annotations

import urllib.parse

PROTOCOL_VERSION = "umeko-update-v1"
MANIFEST_SUFFIX = "/api/v1/latest.json"


def url_origin(url: str) -> str:
    parsed = urllib.parse.urlsplit(str(url or "").strip())
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return ""
    host = parsed.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    try:
        port = parsed.port
    except ValueError:
        return ""
    default_port = 443 if scheme == "https" else 80
    if port is not None and port != default_port:
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def normalize_custom_channel_url(raw_url: str) -> tuple[str, str, str]:
    """Validate and normalize a user-provided third-party update channel URL.

    Returns (normalized_base_or_input_url, manifest_url, origin).
    Raises ValueError with a user-facing Chinese error message on invalid input.
    """
    text = str(raw_url or "").strip()
    if not text:
        raise ValueError("请输入第三方更新通道网址。")
    if any(ch in text for ch in ("\r", "\n", "\t", " ")):
        raise ValueError("更新通道网址不能包含空格或换行符。")
    parsed = urllib.parse.urlsplit(text)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("更新通道网址必须以 http:// 或 https:// 开头。")
    if not parsed.hostname:
        raise ValueError("更新通道网址缺少有效的主机名。")
    if parsed.username or parsed.password:
        raise ValueError("更新通道网址不能包含用户名或密码。")
    if parsed.fragment:
        raise ValueError("更新通道网址不能包含锚点（#）。")
    try:
        _ = parsed.port
    except ValueError:
        raise ValueError("更新通道网址端口无效。") from None

    origin = url_origin(text)
    path = parsed.path or ""
    clean_path = path.rstrip("/")
    normalized_input = urllib.parse.urlunsplit((scheme, parsed.netloc, clean_path or "", parsed.query, ""))

    if clean_path.lower().endswith(".json"):
        manifest_url = normalized_input
    else:
        manifest_path = (clean_path + MANIFEST_SUFFIX) if clean_path else MANIFEST_SUFFIX
        manifest_url = urllib.parse.urlunsplit((scheme, parsed.netloc, manifest_path, parsed.query, ""))
    return normalized_input, manifest_url, origin


def resolve_custom_download_url(download_url: str, channel_url: str) -> str:
    """Resolve and validate a download URL from a third-party manifest.

    Relative URLs are resolved against the manifest URL. Final URL must remain
    on the same origin as the configured channel URL and have no credentials/hash.
    """
    _, manifest_url, allowed_origin = normalize_custom_channel_url(channel_url)
    candidate = str(download_url or "").strip()
    if not candidate:
        return ""
    resolved = urllib.parse.urljoin(manifest_url, candidate)
    parsed = urllib.parse.urlsplit(resolved)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        return ""
    if parsed.username or parsed.password or parsed.fragment:
        return ""
    if url_origin(resolved) != allowed_origin:
        return ""
    return resolved
