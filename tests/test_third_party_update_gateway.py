"""End-to-end tests for Umeko third-party update channel + update server gateway."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import tarfile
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


def make_widget_zip(*, prefix="", extra="", **overrides):
    manifest = {
        "kind": "umeko-plugin", "apiVersion": 1, "id": "my-notes", "name": "便签",
        "version": "1.0.0", "summary": "快速记录想法", "entrypoint": "scripts/plugin.py:create_plugin",
        "agent": {"document": "AGENT.md", "methods": {}}, **overrides,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(prefix + "manifest.json", json.dumps(manifest))
        zf.writestr(prefix + "scripts/plugin.py", "from umeko_plugin_sdk import Plugin\n"
                                                  "def create_plugin(context): return Plugin(context)\n")
        zf.writestr(prefix + "config.json", "{}")
        zf.writestr(prefix + "config.schema.json", '{"type":"object"}')
        zf.writestr(prefix + "README.md", "My notes")
        zf.writestr(prefix + "AGENT.md", "No agent methods.")
        if extra:
            zf.writestr(extra, "unexpected file")
    return buf.getvalue()


def msi_fixture(payload=b"test"):
    """The compound header and root directory that the gateway inspects, not an installer."""
    blob = bytearray(1536)
    blob[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HHH", blob, 26, 3, 0xFFFE, 9)
    struct.pack_into("<I", blob, 48, 1)
    blob[1024 + 66] = 5
    blob[1024 + 80:1024 + 96] = bytes.fromhex("84100C0000000000C000000000000046")
    return bytes(blob) + payload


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

    def _upload(self, filename, body, **headers):
        with self._req("/api/admin/upload", method="POST", body=body, headers={
            **self._basic_header(), "Content-Type": "application/octet-stream",
            "X-Filename": filename, **headers,
        }) as res:
            return json.load(res)["package"]

    def _missing(self, path):
        with self.assertRaises(urllib.error.HTTPError) as err:
            self._req(path)
        self.assertEqual(err.exception.code, 404)
        err.exception.close()

    def _widget(self, body, **headers):
        with self._req("/api/admin/widgets", method="POST", body=body, headers={
            **self._basic_header(), "Content-Type": "application/octet-stream",
            "X-Filename": "notes.zip", **headers,
        }) as res:
            return json.load(res)["widget"]

    def test_widget_admin_upload_copy_download_replace_and_remove(self):
        data = make_widget_zip(prefix="package/", name='便签 <test>"')
        for method, path in (("POST", "/api/admin/widgets"), ("DELETE", "/api/admin/widgets/my-notes")):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self._req(path, method=method, body=b"")
            self.assertEqual(err.exception.code, 401)
            err.exception.close()
        form = (b'--demo\r\nContent-Disposition: form-data; name="file"; filename="notes.zip"\r\n'
                b'Content-Type: application/zip\r\n\r\n' + data +
                b'\r\n--demo\r\nContent-Disposition: form-data; name="notes"\r\n\r\n'
                b'<script>alert(1)</script>\r\n--demo--\r\n')
        with self._req("/api/admin/widgets", method="POST", body=form, headers={
            **self._basic_header(), "Content-Type": "multipart/form-data; boundary=demo",
        }) as res:
            first = json.load(res)["widget"]
        digest = hashlib.sha256(data).hexdigest()
        self.assertEqual(first["sha256"], digest)
        path = "/downloads/widgets/" + first["filename"]
        with self._req("/downloads/") as res:
            page = res.read().decode()
        self.assertIn("必装插件推荐", page)
        self.assertIn('data-kind="widget" data-id="my-notes"', page)
        self.assertIn("复制提示词", page)
        self.assertIn("widgets.import", page)
        self.assertIn("jobs.get", page)
        self.assertIn("widgets.status", page)
        self.assertIn('data-file="widgets/' + first["filename"] + '"', page)
        self.assertIn('data-sha256="' + digest + '"', page)
        self.assertIn("便签 &lt;test&gt;&quot;", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertNotIn("<script>alert(1)", page)
        archive = Path(self.tmp.name) / "download.zip"
        with self._req(path) as res:
            archive.write_bytes(res.read())
        self.assertEqual(archive.read_bytes(), data)
        with patch.object(sys, "path", [str(ROOT / "plugin-runtime"), *sys.path]):
            from umeko_plugin_sdk.packages import install
            installed = install(archive, Path(self.tmp.name) / "installed")
        self.assertEqual(installed["manifest"]["id"], first["id"])
        with self._req(path, headers={"Range": "bytes=0-3"}) as res:
            self.assertEqual((res.status, res.read()), (206, data[:4]))
        with self._req(path + ".sha256") as res:
            self.assertEqual(res.read().decode().split()[0], digest)
        with self._req("/api/admin/overview", headers=self._basic_header()) as res:
            overview = json.load(res)
        self.assertEqual(overview["widgets"], [first])
        self.assertEqual(overview["packages"], [])
        self.assertEqual(overview["stats"]["summary"]["total_downloads"], 0)
        self._missing("/api/v1/latest.json")
        updated = self._widget(data, **{"X-Notes": urllib.parse.quote("新推荐语")})
        self.assertEqual(updated["summary"], "新推荐语")
        self.assertEqual(updated["filename"], first["filename"])
        second = self._widget(make_widget_zip())
        self.assertEqual(second["summary"], "快速记录想法")
        self.assertNotEqual(second["filename"], first["filename"])
        self._missing(path)
        self._missing(path + ".sha256")
        self._widget(make_widget_zip(id="another"))
        with self._req("/api/admin/widgets/my-notes", method="DELETE", headers=self._basic_header()) as res:
            self.assertTrue(json.load(res)["ok"])
        self._missing("/downloads/widgets/" + second["filename"])
        self.assertEqual([w["id"] for w in self.srv.store.list_widgets()], ["another"])
        self.assertEqual(len(list(self.srv.store.widgets_dir.iterdir())), 1)

    def test_provider_sdk_download_and_same_id_widget_have_independent_slots(self):
        from umeko_provider_sdk.packages import pack_package, unpack_package
        from gateway_core import GatewayStore

        archive = Path(self.tmp.name) / "provider.zip"
        pack_package(ROOT / "provider_dev/examples/echo-provider", archive)
        original = archive.read_bytes()
        widget = self._widget(make_widget_zip(id="example-echo"))
        provider = self._widget(original)
        self.assertEqual(provider["kind"], "provider")
        self.assertEqual(provider["id"], widget["id"])
        self.assertEqual(widget["slot"], widget["id"])
        self.assertNotEqual(provider["slot"], widget["slot"])
        self.assertIn("Offline example provider", provider["summary"])
        self.assertCountEqual(GatewayStore(self.srv.store.data_dir).list_widgets(), [provider, widget])
        with self._req("/downloads/") as res:
            page = res.read().decode()
        self.assertIn('data-kind="provider" data-id="example-echo"', page)
        self.assertIn('data-kind="widget" data-id="example-echo"', page)
        self.assertIn("供应商插件", page)
        self.assertIn("plugins.import", page)
        self.assertIn("plugins.list", page)
        provider_path = "/downloads/widgets/" + provider["filename"]
        with self._req(provider_path) as res:
            archive.write_bytes(res.read())
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), provider["sha256"])
        manifest, _, _ = unpack_package(archive, Path(self.tmp.name) / "provider")
        self.assertEqual(manifest["id"], provider["id"])
        wrapped = io.BytesIO()
        with zipfile.ZipFile(archive) as src, zipfile.ZipFile(wrapped, "w") as dest:
            for name in src.namelist():
                dest.writestr("my-provider/" + name, src.read(name))
        replacement = self._widget(wrapped.getvalue(), **{"X-Notes": urllib.parse.quote("离线供应商")})
        self.assertEqual(replacement["summary"], "离线供应商")
        self._missing(provider_path)
        self.assertCountEqual(self.srv.store.list_widgets(), [replacement, widget])
        slot = urllib.parse.quote(replacement["slot"], safe="")
        with self._req("/api/admin/widgets/" + slot, method="DELETE", headers=self._basic_header()) as res:
            self.assertEqual(json.load(res)["slot"], replacement["slot"])
        self._missing("/downloads/widgets/" + replacement["filename"])
        with self._req("/downloads/widgets/" + widget["filename"]) as res:
            self.assertEqual(hashlib.sha256(res.read()).hexdigest(), widget["sha256"])
        self.assertEqual(self.srv.store.list_widgets(), [widget])
        self.assertEqual(self.srv.store.get_stats()["summary"]["total_downloads"], 0)

    def test_provider_limits_and_invalid_packages_preserve_recommendations(self):
        def make_provider(*, padding=0, extra_files=0, **overrides):
            data = {
                "id": "offline", "version": "0.1.0", "apiVersion": 1, "name": "本地供应商",
                "entrypoint": "scripts/provider.py:create_provider", "generationCapabilities": ["image"],
                **overrides,
            }
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("./manifest.json", json.dumps(data))
                zf.writestr("./config.json", "{}")
                zf.writestr("./config.schema.json", '{"type":"object"}')
                zf.writestr("./scripts/provider.py", 'raise RuntimeError("Do not execute")')
                if padding:
                    zf.writestr("data", b"x" * padding)
                for i in range(extra_files):
                    zf.writestr(f"extra/{i}", "")
            return buf.getvalue()

        provider = self._widget(make_provider())
        self.assertEqual((provider["kind"], provider["summary"]), ("provider", ""))
        for invalid in (
            {"padding": 20 * 1024 * 1024}, {"extra_files": 509}, {"entrypoint": "missing.py:create"},
            {"kind": "umeko-plugin"}, {"id": "9bad"}, {"config": "../config.json"},
            {"generationCapabilities": ["image", "embedding"]}, {"auth": {"fields": [None]}},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    self._widget(make_provider(**invalid))
                self.assertEqual(err.exception.code, 400)
                err.exception.close()
        self.assertEqual(self.srv.store.list_widgets(), [provider])
        self.assertEqual(list(self.srv.store.tmp_dir.iterdir()), [])

    def test_upload_removes_staging_file_before_responding(self):
        handler = self.srv.RequestHandlerClass
        send_json = handler._send_json
        responses = []

        def observe_response(request, status, payload, **kwargs):
            responses.append((status, list(self.srv.store.tmp_dir.iterdir())))
            return send_json(request, status, payload, **kwargs)

        with patch.object(handler, "_send_json", observe_response):
            archive = make_widget_zip()
            self._widget(archive)
            self._widget(archive)  # An identical upload can reuse the published file.
            with self.assertRaises(urllib.error.HTTPError) as err:
                self._widget(b"corrupt")
            err.exception.close()
        self.assertEqual(responses, [(200, []), (200, []), (400, [])])

    def test_bad_widget_cannot_replace_existing_recommendation(self):
        widget = self._widget(make_widget_zip())
        for data in (b"corrupt", make_umeko_zip("1.2.3", "abcdef1"), make_widget_zip(extra="../bad"),
                     make_widget_zip(id='invalid"'), make_widget_zip(extra="Readme.md"),
                     make_widget_zip(page="missing.qml"), make_widget_zip(version="1.0.0-01"),
                     make_widget_zip(config="missing.json"), make_widget_zip(kind=None),
                     make_widget_zip(name="\ud800"), make_widget_zip(prefix="one/", extra="two/file")):
            with self.assertRaises(urllib.error.HTTPError) as err:
                self._widget(data)
            self.assertEqual(err.exception.code, 400)
            err.exception.close()
        self.assertEqual(self.srv.store.list_widgets(), [widget])
        self.assertEqual(list(self.srv.store.tmp_dir.iterdir()), [])

    def test_stable_msi_and_zip_replace_independently(self):
        base = "/downloads/windows-x64/"
        url = base + "latest.msi"
        self._missing(url)
        first = self._upload("Umeko-10.0.0-windows-x64-acbd123.msi", msi_fixture())
        self.assertEqual(first["latest_path"], url)
        self.assertEqual(first["platform"], "windows-x64")
        self.assertEqual(first["commit"], "acbd123")
        with self._req(url, method="HEAD") as res:
            self.assertEqual(res.headers.get_filename(), first["filename"])
            self.assertEqual(res.headers["Cache-Control"], "no-store")
            self.assertEqual(int(res.headers["Content-Length"]), len(msi_fixture()))
            etag = res.headers["ETag"]
        portable = make_umeko_zip("10.0.1", "abcd123")
        self._upload("portable.zip", portable)
        with self._req("/downloads") as res:
            self.assertEqual(res.geturl(), self.base_url + "/downloads/")
            page = res.read().decode()
            for suffix in ("latest.zip", "latest.msi"):
                self.assertIn('href="windows-x64/' + suffix + '"', page)
            self.assertNotIn("api/admin", page)
        with self._req(url, headers={"Range": "bytes=22-39", "If-Range": etag}) as res:
            self.assertEqual(res.status, 206)
            self.assertEqual(res.read(), msi_fixture()[22:40])
        new = msi_fixture(b"replacement")
        with self.srv.store.open_package("windows-x64", "latest.msi") as (_, stream):
            second = self._upload("Umeko-10.0.2-windows-x64.msi", new)
            self.assertEqual(stream.read(), msi_fixture())
        self.assertEqual(second["replaced_filename"], first["filename"])
        self.assertEqual(second["latest_path"], url)
        self._missing(base + first["filename"])
        with self._req(url, headers={"Range": "bytes=22-39", "If-Range": etag}) as res:
            self.assertEqual(res.status, 200)
            self.assertEqual(res.read(), new)
            self.assertNotEqual(etag, res.headers["ETag"])
        with self._req(url + ".sha256") as res:
            self.assertEqual(res.read().decode(), hashlib.sha256(new).hexdigest() + "  " + second["filename"] + "\n")
        with self._req(base + second["filename"]) as res:
            self.assertEqual(res.read(), new)
        with self._req("/api/v1/latest.json", headers={"X-Forwarded-Proto": "https",
                                                       "X-Forwarded-Host": "updates.example"}) as res:
            manifest = json.load(res)
        public = "https://updates.example/umeko-update"
        self.assertEqual(manifest["html_url"], public + "/downloads/")
        self.assertEqual(manifest["installers"][0]["latest_url"], public + url)
        self.assertEqual(manifest["assets"][0]["latest_url"], public + base + "latest.zip")
        self.assertEqual(len(manifest["assets"]), 1)
        self.assertTrue(manifest["assets"][0]["browser_download_url"].endswith(".zip"))
        with self._req("/api/admin/packages/" + second["slot"], method="DELETE", headers=self._basic_header()):
            pass
        self._missing(url)
        self._missing(url + ".sha256")
        with self._req(base + "latest.zip") as res:
            self.assertEqual(res.read(), portable)

    def test_portable_aliases_follow_updates_and_respect_platform(self):
        for version in ("1.0.0", "1.1.0"):
            archive = make_umeko_zip(version, "abcdef0", system="Darwin", arch="arm64")
            self._upload("mac.zip", archive)
            with self._req("/downloads/macos-arm64/latest.zip") as res:
                self.assertEqual(res.read(), archive)
        self._missing("/downloads/macos-arm64/latest.msi")
        self._missing("/downloads/macos-x64/latest.zip")
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            tf.addfile(tarfile.TarInfo("Umeko/Umeko"))
        self._upload("Umeko-1.0.0-linux-x64.tar.gz", buf.getvalue())
        with self._req("/downloads/linux-x64/latest.tar.gz") as res:
            self.assertEqual(res.read(), buf.getvalue())
        self._missing("/downloads/linux-x64/latest.zip")

    def test_msi_validation_and_manual_multipart(self):
        good = msi_fixture()
        name = "Umeko-1.2.3-windows-x64.msi"
        body = (b'--test\r\nContent-Disposition: form-data; name="version"\r\n\r\n1.2.3\r\n'
                b'--test\r\nContent-Disposition: form-data; name="file"; filename="upload.msi"\r\n'
                b'Content-Type: application/octet-stream\r\n\r\n' + good + b'\r\n--test--\r\n')
        with self._req("/api/admin/upload", method="POST", body=body, headers={
            **self._basic_header(), "Content-Type": "multipart/form-data; boundary=test",
            "X-Checksum-SHA256": hashlib.sha256(good).hexdigest(),
        }) as res:
            self.assertEqual(json.load(res)["package"]["filename"], name)
        for filename, data, extra in (
            (name, b"not an MSI", {}), (name, good[:1024], {}),
            (name, good[:1104] + b"\0"*16 + good[1120:], {}),
            ("Umeko-1.2.4-linux-x64.msi", good, {}), (name, good, {"X-Platform": "macos-arm64"}),
            (name, good, {"X-Version": "2.0.0"}), ("unknown.msi", good, {}),
            (name, good, {"X-Checksum-SHA256": "0"*64}),
            ("Umeko-1.2.2-windows-x64.msi", good, {}),
        ):
            with self.subTest(filename=filename, headers=extra):
                with self.assertRaises(urllib.error.HTTPError) as err:
                    self._upload(filename, data, **extra)
                self.assertEqual(err.exception.code, 400)
                err.exception.close()
        self.assertEqual(len(self.srv.store.list_history()), 1)
        with self._req("/downloads/windows-x64/latest.msi") as res:
            self.assertEqual(res.read(), good)

    @patch("app.app_about.system_proxy", return_value="")
    @patch("app.app_about.platform_target", return_value="windows-x64")
    def test_windows_check_tracks_installed_format(self, _target, _proxy):
        self._upload("Umeko-98.0.0-windows-x64.msi", msi_fixture())
        with patch("app.app_about.is_msi_install", return_value=False):
            self.assertEqual(fetch_custom_release(self.base_url)["state"], "unpublished")
        self._upload("portable.zip", make_umeko_zip("99.0.0", "abcdef1"))
        with patch("app.app_about.is_msi_install", return_value=True):
            release = fetch_custom_release(self.base_url)
            self.assertEqual(release["version"], "v98.0.0", release)
            self.assertEqual(release["url"], self.base_url + "/downloads/")
            self.assertFalse(release["asset"])
        with patch("app.app_about.is_msi_install", return_value=False):
            release = fetch_custom_release(self.base_url)
            self.assertEqual(release["version"], "v99.0.0", release)
            self.assertTrue(release["asset"]["name"].endswith(".zip"))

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
