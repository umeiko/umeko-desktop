"""Loopback-only HTML and PDF previews with a scoped access token."""
import mimetypes
import os
import re
import secrets
import stat
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

ASSET_LIMIT = 32 * 1024 * 1024
STATIC_SUFFIXES = set("html htm css js mjs json map svg png jpg jpeg gif webp avif ico bmp woff woff2 ttf otf eot wasm csv tsv txt mp4 webm mp3 ogg wav pdf".split())
BYTE_RANGE = re.compile(r"bytes=([0-9]{0,20})-([0-9]{0,20})")


class StaticPreview:
    def __init__(self):
        self._lock = threading.Lock()
        self._root, self._pdf, self._token = None, None, ""
        owner = self
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.serve(True)

            def do_HEAD(self):
                self.serve(False)

            def serve(self, body):
                path = unquote(urlsplit(self.path).path)
                with owner._lock:
                    root, pdf, token = owner._root, owner._pdf, owner._token
                parts = path.split("/")
                if root is None or len(parts) < 3 or not secrets.compare_digest(parts[1], token):
                    self.send_error(404)
                    return
                relative = parts[2:]
                if any(not part or part.startswith(".") or "\\" in part or "\0" in part for part in relative):
                    self.send_error(404)
                    return
                try:
                    target = root.joinpath(*relative).resolve(strict=True)
                    if not target.is_relative_to(root) or target.suffix.lower().lstrip(".") not in STATIC_SUFFIXES:
                        raise OSError("Not a static asset")
                    if pdf is not None and (relative != [pdf.name] or target != pdf):
                        raise OSError("Outside the selected PDF")
                    fd = os.open(target, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0) | getattr(os,"O_NOFOLLOW",0))
                    with os.fdopen(fd, "rb") as stream:
                        info = os.fstat(stream.fileno())
                        if not stat.S_ISREG(info.st_mode):
                            raise OSError("Not a regular file")
                        # HTML documents, like PDFs, stream straight from disk. Keep
                        # the separate limit on scripts, images and other assets.
                        html = target.suffix.lower() in (".html", ".htm")
                        if pdf is None and not html and info.st_size > ASSET_LIMIT:
                            self.send_error(413)
                            return
                        start, end = 0, info.st_size - 1
                        match = BYTE_RANGE.fullmatch(self.headers.get("Range", "")) if pdf is not None else None
                        partial = bool(match and any(match.groups()))
                        if partial:
                            first, last = match.groups()
                            if first:
                                start = int(first)
                                if last:
                                    end = min(end, int(last))
                            else:
                                start = max(0, info.st_size - int(last))
                            if start > end:
                                self.send_response(416)
                                self.send_header("Content-Range", f"bytes */{info.st_size}")
                                self.send_header("Content-Length", "0")
                                self.end_headers()
                                return
                        self.send_response(206 if partial else 200)
                        self.send_header("Content-Type", "application/pdf" if pdf is not None else "text/html" if html else
                                         mimetypes.guess_type(target.name)[0] or "application/octet-stream")
                        if pdf is not None:
                            self.send_header("Content-Disposition", "inline")
                            self.send_header("Accept-Ranges", "bytes")
                        if partial:
                            self.send_header("Content-Range", f"bytes {start}-{end}/{info.st_size}")
                        remaining = end - start + 1
                        self.send_header("Content-Length", str(remaining))
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Referrer-Policy", "no-referrer")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.end_headers()
                        if body:
                            if start:
                                stream.seek(start)
                            while remaining:
                                chunk = stream.read(min(65536, remaining))
                                if not chunk:
                                    break
                                self.wfile.write(chunk)
                                remaining -= len(chunk)
                except (OSError, ValueError):
                    if not self.wfile.closed:
                        try:
                            self.send_error(404)
                        except OSError:
                            pass

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, name="static-preview", daemon=True).start()

    def open(self, file, *, pdf=False):
        file = Path(file).resolve(strict=True)
        selected = file if pdf else None
        if pdf and file.suffix.lower() != '.pdf':
            raise ValueError("Not a PDF file")
        with self._lock:
            if self._root != file.parent or self._pdf != selected or not self._token:
                self._token = secrets.token_urlsafe(32)
                self._root, self._pdf = file.parent, selected
            token = self._token
        return f"http://127.0.0.1:{self.server.server_port}/{token}/{quote(file.name)}"

    def revoke(self):
        with self._lock:
            self._root, self._pdf, self._token = None, None, ""

    def close(self):
        self.revoke()
        self.server.shutdown()
        self.server.server_close()
