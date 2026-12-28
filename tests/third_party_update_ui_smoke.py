"""Real About QML + live Update Server Gateway end-to-end UI smoke test."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
GATEWAY_DIR = ROOT / "update-gateway"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(GATEWAY_DIR))

os.environ.setdefault("UMEKO_LANGUAGE", "zh")
tmp_root = Path(tempfile.mkdtemp(prefix="umeko-third-party-ui-"))
os.environ["UMEKO_DATA_DIR"] = str(tmp_root / "profile")
os.environ["UMEKO_GATEWAY_QUIET"] = "1"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
import shiboken6
from app.update_download import platform_target
from main import create_application
from server import create_server


def make_zip(version: str, target: str) -> bytes:
    sys_name, arch_name = {
        "windows-x64": ("Windows", "AMD64"),
        "macos-arm64": ("Darwin", "arm64"),
        "macos-x64": ("Darwin", "x86_64"),
        "linux-x64": ("Linux", "x86_64"),
    }[target]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr(
            "Umeko/_internal/build-info.json",
            json.dumps({"version": version, "system": sys_name, "architecture": arch_name, "commit": "abcdef1"}),
        )
        zf.writestr("Umeko/app.bin", b"X" * 32768)
    return buf.getvalue()


srv = create_server(
    "127.0.0.1",
    0,
    data_dir=tmp_root / "gateway-data",
    admin_user="admin",
    admin_pass="TestPass123",
    base_path="/umeko-update",
)
thread = threading.Thread(target=srv.serve_forever, daemon=True)
thread.start()
gw_url = f"http://127.0.0.1:{srv.server_port}/umeko-update"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

target = platform_target() or "windows-x64"
archive = make_zip("99.2.0", target)
auth = base64.b64encode(b"admin:TestPass123").decode("ascii")
upload_req = urllib.request.Request(
    gw_url + "/api/admin/upload",
    data=archive,
    method="POST",
    headers={
        "Authorization": f"Basic {auth}",
        "Content-Type": "application/octet-stream",
        "X-Filename": urllib.parse.quote(f"Umeko-99.2.0-{target}-abcdef1.zip"),
        "X-Notes": urllib.parse.quote("## Third-party release\n- Verified via local gateway"),
    },
)
with opener.open(upload_req, timeout=15) as res:
    assert json.loads(res.read())["ok"]

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))


def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    raise AssertionError(name)


def click(name):
    QTest.qWait(40)
    item = find(name)
    assert item.isVisible() and item.isEnabled(), name
    # The navigation list and the settings page scroll independently.
    ancestor = item.parentItem()
    while ancestor is not None:
        scroll_y = ancestor.property("contentY")
        if scroll_y is not None:
            y = item.mapToItem(ancestor, item.boundingRect().center()).y()
            if not 0 <= y < ancestor.height():
                limit = ancestor.property("contentHeight") - ancestor.height()
                ancestor.setProperty("contentY", max(0, min(scroll_y + y - ancestor.height() / 2, limit)))
        ancestor = ancestor.parentItem()
    QTest.qWait(25)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(25)


def wait_for(predicate):
    for _ in range(400):
        QTest.qWait(10)
        time.sleep(0.01)
        if predicate():
            return
    raise AssertionError("Timed out waiting for third-party update UI state")


try:
    window.setProperty("page", "settings")
    click("settingsTab_6")
    assert find("aboutPage").isVisible()
    picker = find("updateChannelPicker")
    assert picker.isVisible()
    model = picker.property("model")
    assert "第三方更新通道" in model, model
    custom_idx = model.index("第三方更新通道")
    picker.activated.emit(custom_idx)
    QTest.qWait(50)

    panel = find("customUpdateChannelPanel")
    assert panel.isVisible()
    url_input = find("customUpdateChannelUrlInput")

    # Invalid URL rejected with visible error
    url_input.setProperty("text", "ftp://bad-scheme.example")
    click("saveCustomUpdateChannelButton")
    QTest.qWait(40)
    assert find("customUpdateChannelError").isVisible()

    # Valid gateway URL saved and persisted
    url_input.setProperty("text", gw_url)
    click("saveCustomUpdateChannelButton")
    QTest.qWait(40)
    assert not find("customUpdateChannelError").isVisible()
    assert gw_url + "/api/v1/latest.json" in find("customUpdateManifestHint").property("text")
    saved = json.loads((tmp_root / "profile" / "settings.json").read_text(encoding="utf-8"))
    assert saved["update"]["channel"] == "custom"
    assert saved["update"]["customUrl"] == gw_url

    # Check triggers silent background download from live gateway automatically by default
    with patch("app.app_about.system_proxy", return_value=""), patch("app.update_proxy.system_proxy", return_value=""):
        click("checkAppUpdatesButton")
        wait_for(lambda: not backend.appAbout.busy and backend.appAbout.release.get("state") == "available")
        assert "v99.2.0" in find("appUpdateStatus").property("text")
        assert "Third-party release" in find("appReleaseNotes").property("text")

        wait_for(lambda: backend.appAbout.download.get("state") == "ready")
        assert find("installAppUpdateButton").isVisible()
        assert find("installAppUpdateButton").property("text") == "重启更新"

    # Verify gateway analytics recorded the real UI download
    stats_req = urllib.request.Request(gw_url + "/api/admin/stats", headers={"Authorization": f"Basic {auth}"})
    with opener.open(stats_req, timeout=15) as res:
        stats = json.loads(res.read())
        assert stats["summary"]["total_downloads"] == 1, stats
        assert stats["summary"]["total_checks"] >= 1, stats

    assert not warnings, "\n".join(warnings)
    print("THIRD_PARTY_UPDATE_UI_OK: picker switch, validation, persistence, live gateway check, verified download and stats", flush=True)
finally:
    backend.close()
    shiboken6.delete(engine)
    srv.shutdown()
    srv.server_close()
    thread.join(2)
