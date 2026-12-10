"""End-to-end tests for Umeko third-party update channel + update server gateway."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
GATEWAY_DIR = ROOT / "update-gateway"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(GATEWAY_DIR))

from app.app_about import fetch_custom_release
from app.project_info import VERSION
from app.update_channel import normalize_custom_channel_url, resolve_custom_download_url
from app.update_download import download_asset, platform_target
from server import create_server


def make_umeko_zip(version: str, commit: str, *, system: str = "Windows", arch: str = "AMD64", pad_bytes: int = 32768) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            "Umeko/_internal/build-info.json",
            json.dumps({
                "version": version,
                "system": system,
                "architecture": arch,
                "commit": commit,
                "builtAt": "2026-12-10T08:00:00Z",
                "edition": "python",
            }),
        )
        zf.writestr("Umeko/payload.bin", b"U" * pad_bytes)
    return buf.getvalue()


class ThirdPartyUpdateProtocolTests(unittest.TestCase):
    def test_url_normalization_and_origin_validation(self):
        base, manifest, origin = normalize_custom_channel_url("https://alb.example.com/umeko-update/")
        self.assertEqual(base, "https://alb.example.com/umeko-update")
        self.assertEqual(manifest, "https://alb.example.com/umeko-update/api/v1/latest.json")
        self.assertEqual(origin, "https://alb.example.com")

        base2, manifest2, origin2 = normalize_custom_channel_url("http://127.0.0.1:8090/custom/latest.json")
        self.assertEqual(base2, "http://127.0.0.1:8090/custom/latest.json")
        self.assertEqual(manifest2, "http://127.0.0.1:8090/custom/latest.json")
        self.assertEqual(origin2, "http://127.0.0.1:8090")

        for bad in ("", "ftp://example.com/x", "https://user:pass@example.com", "https://example.com/a#frag", "not a url"):
            with self.assertRaises(ValueError):
                normalize_custom_channel_url(bad)

        self.assertEqual(
            resolve_custom_download_url("/umeko-update/downloads/windows-x64/a.zip", "https://alb.example.com/umeko-update"),
            "https://alb.example.com/umeko-update/downloads/windows-x64/a.zip",
        )
        # Cross-origin download URLs must be rejected
        self.assertEqual(
            resolve_custom_download_url("https://evil.example.net/a.zip", "https://alb.example.com/umeko-update"),
            "",
        )


class UpdateGatewayEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="umeko-gw-test-")
        self.addCleanup(self.tmp.cleanup)
        os.environ["UMEKO_GATEWAY_QUIET"] = "1"
        self.srv = create_server(
            "127.0.0.1",
            0,
            data_dir=Path(self.tmp.name) / "data",
            admin_user="tester",
            admin_pass="S3cret!Pass",
            base_path="/umeko-update",
        )
        self.port = self.srv.server_port
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop_server)
        self.base_url = f"http://127.0.0.1:{self.port}/umeko-update"
        self.no_proxy = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _stop_server(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(2)

    def _req(self, path: str, *, method: str = "GET", body: bytes | None = None, headers: dict | None = None):
        req = urllib.request.Request(self.base_url + path, data=body, method=method, headers=headers or {})
        return self.no_proxy.open(req, timeout=15)

    def _basic_header(self) -> dict[str, str]:
        token = base64.b64encode(b"tester:S3cret!Pass").decode("ascii")
        return {"Authorization": f"Basic {token}"}

    def test_auth_upload_replace_alb_and_e2e_umeko_download_with_stats(self):
        # 1. Healthz is public; admin endpoints require authentication
        with self._req("/healthz") as res:
            self.assertEqual(res.status, 200)
            self.assertEqual(json.loads(res.read())["protocol"], "umeko-update-v1")

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/admin/overview")
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()

        # 2. Cookie login flow
        with self.assertRaises(urllib.error.HTTPError) as bad_login:
            self._req(
                "/api/admin/login",
                method="POST",
                body=json.dumps({"username": "tester", "password": "wrong"}).encode(),
                headers={"Content-Type": "application/json"},
            )
        self.assertEqual(bad_login.exception.code, 401)
        bad_login.exception.close()

        with self._req(
            "/api/admin/login",
            method="POST",
            body=json.dumps({"username": "tester", "password": "S3cret!Pass"}).encode(),
            headers={"Content-Type": "application/json"},
        ) as res:
            self.assertEqual(res.status, 200)
            cookie = res.headers.get("Set-Cookie", "").split(";", 1)[0]
            self.assertIn("umeko_gw_session=", cookie)

        with self._req("/api/admin/overview", headers={"Cookie": cookie}) as res:
            ov = json.loads(res.read())
            self.assertTrue(ov["ok"])
            self.assertEqual(ov["effective_public_url"], self.base_url)

        # 3. Upload v99.0.1 zip -> auto-parse version & platform from build-info.json
        current_target = platform_target() or "windows-x64"
        sys_name, arch_name = {
            "windows-x64": ("Windows", "AMD64"),
            "macos-arm64": ("Darwin", "arm64"),
            "macos-x64": ("Darwin", "x86_64"),
            "linux-x64": ("Linux", "x86_64"),
        }[current_target]

        zip1 = make_umeko_zip("99.0.1", "1111111a", system=sys_name, arch=arch_name)
        with self._req(
            "/api/admin/upload",
            method="POST",
            body=zip1,
            headers={
                "Cookie": cookie,
                "Content-Type": "application/octet-stream",
                "X-Filename": urllib.parse.quote("custom-release-1.zip"),
                "X-Notes": urllib.parse.quote("Initial test release"),
            },
        ) as res:
            up1 = json.loads(res.read())
            self.assertTrue(up1["ok"])
            self.assertEqual(up1["package"]["version"], "99.0.1")
            self.assertEqual(up1["package"]["platform"], current_target)
            self.assertEqual(up1["package"]["parsed_from"], "build-info.json")
            first_file = up1["package"]["filename"]
            self.assertTrue((Path(self.tmp.name) / "data" / "packages" / current_target / first_file).is_file())

        # 4. Upload v99.1.0 zip -> replaces old zip on disk automatically!
        zip2 = make_umeko_zip("99.1.0", "2222222b", system=sys_name, arch=arch_name, pad_bytes=65536)
        zip2_sha = hashlib.sha256(zip2).hexdigest()
        with self._req(
            "/api/admin/upload",
            method="POST",
            body=zip2,
            headers={
                **self._basic_header(),
                "Content-Type": "application/octet-stream",
                "X-Filename": urllib.parse.quote(f"Umeko-99.1.0-{current_target}-2222222.zip"),
                "X-Notes": urllib.parse.quote("Second release replacing old zip"),
            },
        ) as res:
            up2 = json.loads(res.read())
            self.assertTrue(up2["ok"])
            self.assertEqual(up2["package"]["version"], "99.1.0")
            self.assertEqual(up2["package"]["replaced_filename"], first_file)
            second_file = up2["package"]["filename"]
            # Old zip was deleted; new zip is in place
            self.assertFalse((Path(self.tmp.name) / "data" / "packages" / current_target / first_file).exists())
            self.assertTrue((Path(self.tmp.name) / "data" / "packages" / current_target / second_file).is_file())

        # 5. ALB forwarded headers auto-detection on latest.json
        with self._req(
            "/api/v1/latest.json",
            headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "alb.corp.example"},
        ) as res:
            manifest_alb = json.loads(res.read())
            self.assertTrue(
                manifest_alb["assets"][0]["browser_download_url"].startswith(
                    "https://alb.corp.example/umeko-update/downloads/"
                )
            )

        # 6. Manual ALB root URL override
        with self._req(
            "/api/admin/settings",
            method="PUT",
            body=json.dumps({"url_mode": "manual", "public_base_url": "https://manual.alb.local/dist"}).encode(),
            headers={"Cookie": cookie, "Content-Type": "application/json"},
        ) as res:
            self.assertTrue(json.loads(res.read())["ok"])
        with self._req("/api/v1/latest.json") as res:
            manifest_manual = json.loads(res.read())
            self.assertTrue(
                manifest_manual["assets"][0]["browser_download_url"].startswith("https://manual.alb.local/dist/downloads/")
            )

        # Switch back to auto for real local E2E download from 127.0.0.1
        with self._req(
            "/api/admin/settings",
            method="PUT",
            body=json.dumps({"url_mode": "auto", "public_base_url": ""}).encode(),
            headers={"Cookie": cookie, "Content-Type": "application/json"},
        ) as res:
            self.assertTrue(json.loads(res.read())["ok"])

        # 7. Real Umeko client check + real Node update-engine.mjs Range download & SHA-256 verify!
        with patch("app.app_about.system_proxy", return_value=""), patch("app.update_proxy.system_proxy", return_value=""):
            release = fetch_custom_release(self.base_url)
            self.assertEqual(release["state"], "available", release)
            self.assertEqual(release["version"], "v99.1.0")
            self.assertEqual(release["asset"]["sha256"], zip2_sha)

            dl_dir = Path(self.tmp.name) / "client-downloads"
            events = []
            downloaded_path = Path(download_asset(release["asset"], dl_dir, events.append, lambda: False))
            self.assertTrue(downloaded_path.is_file())
            self.assertEqual(downloaded_path.read_bytes(), zip2)
            self.assertEqual(events[-1]["state"], "ready")

        # 8. Verify analytics dashboard recorded check + deduplicated download with client version
        with self._req("/api/admin/stats?days=7", headers={"Cookie": cookie}) as res:
            stats = json.loads(res.read())
            self.assertEqual(stats["summary"]["total_downloads"], 1)
            self.assertGreaterEqual(stats["summary"]["total_checks"], 3)
            self.assertEqual(stats["by_platform"][0]["platform"], current_target)
            self.assertEqual(stats["by_version"][0]["version"], "99.1.0")
            self.assertEqual(stats["recent"][0]["client_version"], VERSION)


if __name__ == "__main__":
    unittest.main()
