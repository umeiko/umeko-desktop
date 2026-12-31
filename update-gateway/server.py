#!/usr/bin/env python3
"""Umeko Third-Party Update Server Gateway (HTTP + ALB-aware + Admin UI).

Zero external dependencies — runs on standard Python 3.10+.

Environment variables:
  UMEKO_GATEWAY_HOST          Bind host (default: 0.0.0.0)
  UMEKO_GATEWAY_PORT          Bind port (default: 8090)
  UMEKO_GATEWAY_DATA_DIR      Data directory for SQLite & packages (default: ./data)
  UMEKO_GATEWAY_ADMIN_USER    Admin username (default: admin)
  UMEKO_GATEWAY_ADMIN_PASS    Admin password (auto-generated once if omitted)
  UMEKO_GATEWAY_ADMIN_PASS_HASH Optional PBKDF2-SHA256 hash instead of plaintext pass
  UMEKO_GATEWAY_BASE_PATH     Optional ALB path prefix, e.g. /umeko-update
  UMEKO_GATEWAY_PUBLIC_URL    Optional explicit public root URL, e.g. https://alb.example.com/umeko-update
  UMEKO_GATEWAY_SESSION_SECRET Optional HMAC secret for signing session cookies
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from html import escape
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import sys
import urllib.parse

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway_core import (
    AuthManager,
    GatewayStore,
    MAX_ARCHIVE_BYTES,
    MAX_PLUGIN_BYTES,
    PROTOCOL_VERSION,
    SUPPORTED_PLATFORMS,
    normalize_base_path,
    normalize_public_url,
)

STATIC_DIR = ROOT / "static"
COOKIE_NAME = "umeko_gw_session"
CHUNK_SIZE = 64 * 1024
KNOWN_SUBPATHS = ("/api/v1/", "/api/admin/", "/downloads/", "/healthz")
RANGE_RE = re.compile(r"^bytes=(\d+)-(\d*)$")


def parse_content_disposition_filename(header_val: str) -> str:
    match = re.search(r'filename="([^"]+)"', header_val)
    if match:
        return match.group(1)
    match = re.search(r"filename=([^;\s]+)", header_val)
    return match.group(1).strip('"') if match else ""


class GatewayHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, server_address, handler_cls, *, store: GatewayStore, auth: AuthManager, base_path: str = ""):
        self.store = store
        self.auth = auth
        self.base_path = normalize_base_path(base_path)
        super().__init__(server_address, handler_cls)


class GatewayHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        if os.environ.get("UMEKO_GATEWAY_QUIET") == "1":
            return
        super().log_message(format, *args)

    # ---- ALB & Request helpers ----

    def _client_ip(self) -> str:
        xff = self.headers.get("X-Forwarded-For", "").strip()
        if xff:
            return xff.split(",")[0].strip()
        xri = self.headers.get("X-Real-IP", "").strip()
        if xri:
            return xri
        return self.client_address[0] if self.client_address else ""

    def _route_path(self) -> tuple[str, str, dict[str, list[str]]]:
        """Return (sub_path, detected_prefix, query_dict) resilient to ALB path-prefix forwarding."""
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = parsed.path or "/"
        query = urllib.parse.parse_qs(parsed.query)

        hdr_prefix = normalize_base_path(
            self.headers.get("X-Forwarded-Prefix") or self.headers.get("X-Script-Name") or ""
        )
        env_prefix = self.server.base_path

        # 1. Exact configured or header prefix match
        for prefix in (env_prefix, hdr_prefix):
            if prefix and (raw_path == prefix or raw_path.startswith(prefix + "/")):
                sub = raw_path[len(prefix):] or "/"
                return sub, prefix, query

        # 2. Auto-detect prefix if ALB forwards /<prefix>/api/... or /<prefix>/downloads/...
        for marker in KNOWN_SUBPATHS:
            idx = raw_path.find(marker)
            if idx > 0:
                inferred_prefix = normalize_base_path(raw_path[:idx])
                return raw_path[idx:], inferred_prefix, query

        # 3. Root or admin page under an unknown prefix (e.g. GET /umeko-update or /umeko-update/)
        effective_prefix = hdr_prefix or env_prefix
        return raw_path, effective_prefix, query

    def _detected_public_url(self, detected_prefix: str = "") -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
        if proto not in ("http", "https"):
            proto = "http"
        host = (self.headers.get("X-Forwarded-Host") or self.headers.get("Host") or "").split(",")[0].strip()
        if not host:
            host = f"127.0.0.1:{self.server.server_port}"
        prefix = normalize_base_path(detected_prefix or self.server.base_path)
        return f"{proto}://{host}{prefix}".rstrip("/")

    def _effective_public_url(self, detected_prefix: str = "") -> str:
        settings = self.server.store.get_settings()
        saved = settings.get("public_base_url", "").strip()
        if settings.get("url_mode") == "manual" and saved:
            return saved.rstrip("/")
        detected = self._detected_public_url(detected_prefix)
        # If ALB stripped the prefix before forwarding without X-Forwarded-Prefix,
        # and the admin UI synced its browser-detected URL while in auto mode, prefer it when host matches.
        if saved and not detected_prefix:
            try:
                if urllib.parse.urlsplit(saved).netloc.lower() == urllib.parse.urlsplit(detected).netloc.lower():
                    return saved.rstrip("/")
            except ValueError:
                pass
        return detected

    # ---- Auth helpers ----

    def _authenticated_user(self) -> str | None:
        # 1. Signed session cookie
        raw_cookie = self.headers.get("Cookie", "")
        if raw_cookie:
            jar = cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except cookies.CookieError:
                jar = None
            if jar and COOKIE_NAME in jar:
                user = self.server.auth.verify_token(jar[COOKIE_NAME].value)
                if user:
                    return user
        # 2. HTTP Basic Auth (handy for CI scripts)
        auth_hdr = self.headers.get("Authorization", "")
        if auth_hdr.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth_hdr[6:].strip()).decode("utf-8")
                if ":" in decoded:
                    u, p = decoded.split(":", 1)
                    if self.server.auth.check_credentials(u, p):
                        return u
            except (ValueError, UnicodeDecodeError):
                pass
        return None

    def _require_auth(self) -> str | None:
        user = self._authenticated_user()
        if not user:
            self._send_json(401, {"ok": False, "error": "未登录或登录已过期，请重新登录。"})
            return None
        return user

    # ---- Response helpers ----

    def _send_json(self, status: int, payload: dict, *, extra_headers: dict[str, str] | None = None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_text(self, status: int, text: str, content_type: str = "text/plain; charset=utf-8"):
        body = text.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json_body(self, limit: int = 1024 * 1024) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > limit:
            raise ValueError("请求体为空或过大。")
        raw = self.rfile.read(length)
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象。")
        return data

    # ---- HTTP Methods ----

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        sub, prefix, query = self._route_path()

        if sub == "/healthz":
            self._send_json(200, {"ok": True, "protocol": PROTOCOL_VERSION})
            return

        if sub == "/api/v1/latest.json":
            public_url = self._effective_public_url(prefix)
            manifest = self.server.store.build_manifest(public_url)
            self.server.store.record_event(
                kind="check",
                platform=self.headers.get("X-Umeko-Platform", ""),
                version=manifest["version"] if manifest else "",
                client_ip=self._client_ip(),
                client_version=self.headers.get("X-Umeko-Version", ""),
                user_agent=self.headers.get("User-Agent", ""),
            )
            if manifest is None:
                self._send_json(404, {"error": "No release published yet", "protocol": PROTOCOL_VERSION})
                return
            self._send_json(200, manifest)
            return

        if sub == "/downloads" or (sub.endswith("/downloads") and not sub.startswith(("/api/", "/downloads/"))):
            self.send_response(302)
            self.send_header("Location", "downloads/")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return

        if sub == "/downloads/":
            self._download_page()
            return

        if sub.startswith("/downloads/"):
            self._handle_download(sub)
            return

        if sub == "/api/admin/me":
            user = self._authenticated_user()
            self._send_json(
                200,
                {
                    "authenticated": bool(user),
                    "username": user or "",
                    "protocol": PROTOCOL_VERSION,
                    "detected_public_url": self._detected_public_url(prefix),
                    "detected_prefix": prefix,
                },
            )
            return

        if sub == "/api/admin/overview":
            if not self._require_auth():
                return
            days = 14
            try:
                if "days" in query:
                    days = int(query["days"][0])
            except ValueError:
                days = 14
            settings = self.server.store.get_settings()
            detected_url = self._detected_public_url(prefix)
            effective_url = self._effective_public_url(prefix)
            manifest = self.server.store.build_manifest(effective_url)
            self._send_json(
                200,
                {
                    "ok": True,
                    "protocol": PROTOCOL_VERSION,
                    "supported_platforms": list(SUPPORTED_PLATFORMS),
                    "settings": settings,
                    "detected_public_url": detected_url,
                    "detected_prefix": prefix,
                    "effective_public_url": effective_url,
                    "packages": self.server.store.list_packages(),
                    "widgets": self.server.store.list_widgets(),
                    "history": self.server.store.list_history(20),
                    "manifest": manifest,
                    "stats": self.server.store.get_stats(days=days),
                },
            )
            return

        if sub == "/api/admin/stats":
            if not self._require_auth():
                return
            days = 14
            try:
                if "days" in query:
                    days = int(query["days"][0])
            except ValueError:
                days = 14
            self._send_json(200, {"ok": True, **self.server.store.get_stats(days=days)})
            return

        # Serve SPA admin UI on root or ALB prefix root (e.g., "/", "/admin", "/umeko-update", "/umeko-update/")
        if not sub.startswith("/api/"):
            index_file = STATIC_DIR / "index.html"
            if index_file.is_file():
                body = index_file.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                return

        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_POST(self):
        sub, prefix, _ = self._route_path()

        if sub == "/api/admin/login":
            ip = self._client_ip()
            if self.server.auth.is_rate_limited(ip):
                self._send_json(429, {"ok": False, "error": "登录失败次数过多，请 5 分钟后再试。"})
                return
            try:
                data = self._read_json_body(16384)
            except (ValueError, json.JSONDecodeError) as err:
                self._send_json(400, {"ok": False, "error": str(err)})
                return
            username = str(data.get("username") or "").strip()
            password = str(data.get("password") or "")
            if not self.server.auth.check_credentials(username, password):
                self.server.auth.record_failure(ip)
                self._send_json(401, {"ok": False, "error": "账号或密码错误。"})
                return
            self.server.auth.clear_failures(ip)
            token = self.server.auth.create_token(username)
            proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip().lower()
            cookie_parts = [f"{COOKIE_NAME}={token}", "Path=/", "HttpOnly", "SameSite=Lax", f"Max-Age={24 * 3600}"]
            if proto == "https":
                cookie_parts.append("Secure")
            self._send_json(
                200,
                {"ok": True, "username": username},
                extra_headers={"Set-Cookie": "; ".join(cookie_parts)},
            )
            return

        if sub == "/api/admin/logout":
            self._send_json(
                200,
                {"ok": True},
                extra_headers={"Set-Cookie": f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"},
            )
            return

        if sub in ("/api/admin/upload", "/api/admin/widgets"):
            if not self._require_auth():
                return
            self._handle_upload(prefix, widget=sub == "/api/admin/widgets")
            return

        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_PUT(self):
        sub, prefix, _ = self._route_path()

        if sub == "/api/admin/settings":
            if not self._require_auth():
                return
            try:
                data = self._read_json_body(65536)
                settings = self.server.store.update_settings(
                    url_mode=data.get("url_mode"),
                    public_base_url=data.get("public_base_url"),
                    release_notes=data.get("release_notes"),
                )
            except (ValueError, json.JSONDecodeError) as err:
                self._send_json(400, {"ok": False, "error": str(err)})
                return
            self._send_json(
                200,
                {
                    "ok": True,
                    "settings": settings,
                    "effective_public_url": self._effective_public_url(prefix),
                },
            )
            return

        self._send_json(404, {"ok": False, "error": "Not found"})

    def do_DELETE(self):
        sub, _, _ = self._route_path()
        if sub.startswith("/api/admin/widgets/"):
            if not self._require_auth():
                return
            slot = urllib.parse.unquote(sub.removeprefix("/api/admin/widgets/"))
            if not self.server.store.delete_widget(slot):
                self._send_json(404, {"ok": False, "error": "未找到该推荐插件。"})
                return
            self._send_json(200, {"ok": True, "id": slot.removeprefix("provider:"), "slot": slot})
            return
        if sub.startswith("/api/admin/packages/"):
            if not self._require_auth():
                return
            platform = urllib.parse.unquote(sub[len("/api/admin/packages/"):]).strip("/")
            deleted = self.server.store.delete_package(platform)
            if not deleted:
                self._send_json(404, {"ok": False, "error": "未找到该平台的安装包。"})
                return
            self._send_json(200, {"ok": True, "platform": platform})
            return
        self._send_json(404, {"ok": False, "error": "Not found"})

    # ---- Streaming Upload & Range Download ----

    def _handle_upload(self, prefix: str, *, widget: bool = False):
        try:
            content_length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            content_length = 0
        limit = MAX_PLUGIN_BYTES if widget else MAX_ARCHIVE_BYTES
        if content_length <= 0 or content_length > limit + 4 * 1024 * 1024:
            size = "128 MiB" if widget else "2 GiB"
            self._send_json(400, {"ok": False, "error": f"上传内容为空或超出 {size} 大小限制。"})
            return

        # Finish staging cleanup before the client can observe the response.
        try:
            result = self._publish_upload(prefix, content_length, widget=widget)
        except ValueError as err:
            self._send_json(400, {"ok": False, "error": str(err)})
        except OSError as err:
            self._send_json(500, {"ok": False, "error": f"保存安装包失败：{err}"})
        else:
            self._send_json(200, result)

    def _publish_upload(self, prefix: str, content_length: int, *, widget: bool) -> dict:
        content_type = self.headers.get("Content-Type", "")
        staged = self.server.store.tmp_dir / f"upload-{secrets.token_hex(12)}.part"
        try:
            if content_type.lower().startswith("multipart/form-data"):
                filename, notes, platform_override, version_override, sha256 = self._receive_multipart(
                    content_type, content_length, staged
                )
            else:
                raw_name = self.headers.get("X-Filename", "")
                filename = urllib.parse.unquote(raw_name).strip()
                notes = urllib.parse.unquote(self.headers.get("X-Notes", ""))
                platform_override = urllib.parse.unquote(self.headers.get("X-Platform", "")).strip()
                version_override = urllib.parse.unquote(self.headers.get("X-Version", "")).strip()
                hasher = hashlib.sha256()
                remaining = content_length
                with staged.open("wb") as out:
                    while remaining > 0:
                        chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                        if not chunk:
                            raise ValueError("上传流意外中断。")
                        out.write(chunk)
                        hasher.update(chunk)
                        remaining -= len(chunk)
                sha256 = hasher.hexdigest()

            expected = self.headers.get("X-Checksum-SHA256", "").strip().lower()
            if expected and expected != sha256:
                raise ValueError("SHA-256 与预期值不一致，未替换当前安装包。")
            if widget:
                published = self.server.store.publish_widget(staged, filename, sha256, notes)
                return {"ok": True, "widget": published}
            published = self.server.store.publish_package(
                staged,
                filename,
                sha256,
                notes=notes,
                platform_override=platform_override,
                version_override=version_override,
            )
            return {
                "ok": True,
                "package": published,
                "effective_public_url": self._effective_public_url(prefix),
            }
        finally:
            staged.unlink(missing_ok=True)

    def _receive_multipart(self, content_type: str, content_length: int, staged: Path):
        match = re.search(r'boundary=(?:"([^"]+)"|([^\s;]+))', content_type)
        if not match:
            raise ValueError("multipart/form-data 缺少 boundary。")
        boundary = (match.group(1) or match.group(2)).encode("ascii")
        delim = b"--" + boundary

        # Stream-parse multipart fields; write file part directly to staged path
        remaining = content_length
        buf = b""

        def read_more() -> bool:
            nonlocal remaining, buf
            if remaining <= 0:
                return False
            chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                remaining = 0
                return False
            remaining -= len(chunk)
            buf += chunk
            return True

        filename = ""
        notes = ""
        platform_override = ""
        version_override = ""
        sha256 = ""
        file_written = False

        # Find first boundary
        while delim not in buf:
            if not read_more():
                raise ValueError("multipart 请求格式无效。")
        buf = buf[buf.index(delim) + len(delim):]

        while True:
            while len(buf) < 2 and read_more():
                pass
            if buf.startswith(b"--"):
                break
            if buf.startswith(b"\r\n"):
                buf = buf[2:]
            while b"\r\n\r\n" not in buf:
                if not read_more():
                    raise ValueError("multipart 头部不完整。")
            hdr_end = buf.index(b"\r\n\r\n")
            hdr_block = buf[:hdr_end].decode("utf-8", errors="replace")
            buf = buf[hdr_end + 4:]

            field_name = ""
            part_filename = ""
            for line in hdr_block.split("\r\n"):
                if line.lower().startswith("content-disposition:"):
                    m_name = re.search(r'name="([^"]+)"', line)
                    if m_name:
                        field_name = m_name.group(1)
                    part_filename = parse_content_disposition_filename(line)

            next_marker = b"\r\n" + delim
            if field_name == "file" or part_filename:
                filename = part_filename or filename
                hasher = hashlib.sha256()
                with staged.open("wb") as out:
                    while True:
                        idx = buf.find(next_marker)
                        if idx != -1:
                            data = buf[:idx]
                            out.write(data)
                            hasher.update(data)
                            buf = buf[idx + len(next_marker):]
                            break
                        safe_flush = len(buf) - len(next_marker)
                        if safe_flush > 0:
                            out.write(buf[:safe_flush])
                            hasher.update(buf[:safe_flush])
                            buf = buf[safe_flush:]
                        if not read_more():
                            raise ValueError("multipart 文件体意外结束。")
                sha256 = hasher.hexdigest()
                file_written = True
            else:
                chunks = []
                while True:
                    idx = buf.find(next_marker)
                    if idx != -1:
                        chunks.append(buf[:idx])
                        buf = buf[idx + len(next_marker):]
                        break
                    if len(buf) > 1024 * 1024:
                        raise ValueError("表单字段过大。")
                    if not read_more():
                        raise ValueError("multipart 表单意外结束。")
                val = b"".join(chunks).decode("utf-8", errors="replace")
                if field_name == "notes":
                    notes = val
                elif field_name == "platform":
                    platform_override = val.strip()
                elif field_name == "version":
                    version_override = val.strip()
                elif field_name == "filename" and not filename:
                    filename = val.strip()

        if not file_written:
            raise ValueError("未在上传请求中找到 file 字段。")
        return filename, notes, platform_override, version_override, sha256

    def _download_page(self):
        packages = sorted(self.server.store.list_packages(),
                          key=lambda p: (p["platform"] != "windows-x64", p["format"] != "msi", p["platform"]))
        platforms = {"windows-x64": "Windows x64", "macos-arm64": "macOS · Apple Silicon",
                     "macos-x64": "macOS · Intel", "linux-x64": "Linux x64"}
        cards = []
        for pkg in packages:
            title = platforms[pkg["platform"]]
            if pkg["platform"] == "windows-x64":
                title += " 安装版" if pkg["format"] == "msi" else " 便携版"
            # Relative links preserve a reverse proxy's external path prefix.
            url = escape(pkg["latest_path"].removeprefix("/downloads/"))
            cards.append(
                f'<article><div><h2>{escape(title)}</h2>'
                f'<p>{escape(pkg["tag_name"])} · {pkg["size"] / 1048576:.1f} MiB</p></div>'
                f'<div class="actions"><a class="download" href="{url}">下载 {pkg["format"].upper()}</a>'
                f'<a href="{url}.sha256">SHA-256</a></div></article>'
            )
        widgets = []
        for widget in self.server.store.list_widgets():
            name = escape(widget["name"])
            kind = widget["kind"]
            label, icon = ("供应商插件", "plug") if kind == "provider" else ("Widget", "puzzle")
            widgets.append(
                f'<article class="widget" data-kind="{kind}" data-id="{escape(widget["id"])}" '
                f'data-version="{escape(widget["version"])}" data-file="widgets/{escape(widget["filename"])}" '
                f'data-sha256="{widget["sha256"]}">'
                f'<div class="widget-info"><svg aria-hidden="true"><use href="#{icon}"/></svg>'
                f'<div><h3>{name} <span class="plugin-type">{label}</span> <small>v{escape(widget["version"])}</small></h3>'
                f'<p>{escape(widget["summary"])}</p></div></div>'
                '<div class="prompt"><input readonly aria-label="安装提示词" spellcheck="false">'
                f'<button type="button" aria-label="复制提示词 · {name}">'
                '<svg aria-hidden="true"><use href="#copy"/></svg><span>复制提示词</span></button></div>'
                '<p class="feedback" role="status"></p></article>'
            )
        body = (STATIC_DIR / "downloads.html").read_text(encoding="utf-8")
        body = body.replace("<!-- widgets -->", "".join(widgets) or "<p>暂无推荐，稍后再来看看。</p>")
        self._send_text(200, body.replace("<!-- packages -->", "".join(cards) or "<p>暂未发布安装包。</p>"),
                        "text/html; charset=utf-8")

    def _handle_download(self, sub: str):
        parts = [urllib.parse.unquote(p) for p in sub[len("/downloads/"):].split("/") if p]
        if len(parts) != 2:
            self._send_json(404, {"ok": False, "error": "安装包不存在"})
            return
        platform, req_name = parts
        if req_name.endswith(".sha256"):
            actual_name = req_name[:-7]
            found = self.server.store.get_package(platform, actual_name)
            if not found:
                self._send_json(404, {"ok": False, "error": "校验文件不存在"})
                return
            pkg, _ = found
            self._send_text(200, f"{pkg['sha256']}  {pkg['filename']}\n")
            return

        with self.server.store.open_package(platform, req_name) as found:
            if not found:
                self._send_json(404, {"ok": False, "error": "安装包不存在"})
                return
            self._stream_package(*found)

    def _stream_package(self, pkg: dict, src):
        total_size = os.fstat(src.fileno()).st_size
        etag = f'"{pkg["sha256"]}"'
        range_header = self.headers.get("Range", "").strip()
        if self.headers.get("If-Range", etag) != etag:
            range_header = ""
        start = 0
        end = total_size - 1
        partial = False
        if range_header:
            match = RANGE_RE.match(range_header)
            if not match:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start = int(match.group(1))
            end = int(match.group(2)) if match.group(2) else total_size - 1
            if start >= total_size or end < start or end >= total_size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total_size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            partial = True

        # Deduplicate multi-connection Range downloads: count full GET or first byte chunk (start == 0)
        if pkg["platform"] != "widgets" and self.command == "GET" and (not partial or start == 0):
            self.server.store.record_event(
                kind="download",
                platform=pkg["platform"],
                version=pkg["version"],
                filename=pkg["filename"],
                size=total_size,
                client_ip=self._client_ip(),
                client_version=self.headers.get("X-Umeko-Version", ""),
                user_agent=self.headers.get("User-Agent", ""),
            )

        content_len = end - start + 1
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Disposition", f'attachment; filename="{pkg["filename"]}"')
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Encoding", "identity")
        self.send_header("ETag", etag)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(content_len))
        if partial:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
        self.end_headers()
        if self.command == "HEAD":
            return

        try:
            src.seek(start)
            left = content_len
            while left > 0:
                chunk = src.read(min(CHUNK_SIZE, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass


def create_server(
    host: str = "0.0.0.0",
    port: int = 8090,
    *,
    data_dir: Path | str | None = None,
    admin_user: str = "admin",
    admin_pass: str = "",
    admin_pass_hash: str = "",
    base_path: str = "",
    public_url: str = "",
    session_secret: str = "",
) -> GatewayHTTPServer:
    resolved_dir = Path(data_dir or (ROOT / "data")).resolve()
    store = GatewayStore(resolved_dir, default_public_url=public_url, default_base_path=base_path)
    auth = AuthManager(resolved_dir, admin_user, admin_pass, admin_pass_hash, session_secret)
    return GatewayHTTPServer((host, int(port)), GatewayHandler, store=store, auth=auth, base_path=base_path)


def main():
    parser = argparse.ArgumentParser(description="Umeko Third-Party Update Server Gateway")
    parser.add_argument("--host", default=os.environ.get("UMEKO_GATEWAY_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("UMEKO_GATEWAY_PORT", "8090")))
    parser.add_argument("--data-dir", default=os.environ.get("UMEKO_GATEWAY_DATA_DIR", str(ROOT / "data")))
    parser.add_argument("--base-path", default=os.environ.get("UMEKO_GATEWAY_BASE_PATH", ""))
    parser.add_argument("--public-url", default=os.environ.get("UMEKO_GATEWAY_PUBLIC_URL", ""))
    parser.add_argument("--admin-user", default=os.environ.get("UMEKO_GATEWAY_ADMIN_USER", "admin"))
    parser.add_argument("--admin-pass", default=os.environ.get("UMEKO_GATEWAY_ADMIN_PASS", ""))
    parser.add_argument("--admin-pass-hash", default=os.environ.get("UMEKO_GATEWAY_ADMIN_PASS_HASH", ""))
    args = parser.parse_args()

    srv = create_server(
        args.host,
        args.port,
        data_dir=args.data_dir,
        admin_user=args.admin_user,
        admin_pass=args.admin_pass,
        admin_pass_hash=args.admin_pass_hash,
        base_path=args.base_path,
        public_url=args.public_url,
        session_secret=os.environ.get("UMEKO_GATEWAY_SESSION_SECRET", ""),
    )
    prefix = normalize_base_path(args.base_path)
    print(f"[Umeko Update Gateway] Listening on http://{args.host}:{srv.server_port}{prefix or '/'}", flush=True)
    print(f"[Umeko Update Gateway] Data directory: {srv.store.data_dir}", flush=True)
    print(f"[Umeko Update Gateway] Admin user: {srv.auth.username}", flush=True)
    if srv.auth.generated_password:
        print(
            f"[Umeko Update Gateway] WARNING: UMEKO_GATEWAY_ADMIN_PASS not set. "
            f"Generated temporary password: {srv.auth.generated_password}",
            flush=True,
        )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[Umeko Update Gateway] Shutting down...", flush=True)
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
