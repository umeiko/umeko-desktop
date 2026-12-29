"""Drive the real WebPane, Qt WebView and DOM bridge against loopback only."""
import itertools
import os
from pathlib import Path
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from time import monotonic
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if sys.platform not in ("darwin", "win32"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QImage, QRegion
from PySide6.QtTest import QTest
from main import create_application


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/other")
            self.end_headers()
            return
        if self.path.startswith("/diagnostic-fail"):
            self.send_error(503)
            return
        page = "Second" if self.path == "/next" else "First"
        data = f"""<!doctype html><meta charset="utf-8"><title>{page}</title>
            <div id="swatch" style="position:absolute;left:0;top:0;width:80px;height:16px;background:#dc4030"></div>
            <h1>{page}</h1><label>Search <input aria-label="Search" id="q"></label>
            <script>function applySearch() {{
                document.querySelector("h1").textContent = q.value
                console.warn("fixture warning")
                console.log("Authorization: Bearer do-not-return")
                fetch("/diagnostic-fail?key=do-not-return")
                setTimeout(() => {{ throw new Error("fixture error") }}, 0)
            }}</script>
            <button onclick="applySearch()">Apply</button>
            <p><a href="/next">Next</a></p>
            <select aria-label="Color"><option>Blue</option><option>Red</option></select>
            <button style="position:fixed;bottom:10px;left:45%">Footer</button>
            <div style="height:1500px"></div><p style="margin:0;height:64px;background:#2060ca">End</p>""".encode()
        if self.path == "/wide":
            data = b"""<!doctype html><title>Wide</title>
                <body style="width:1101px;height:1147px;margin:0">
                <button style="position:absolute;left:1010px;top:90px">Far right</button>
                <div id="panel" style="width:150px;height:70px;overflow:auto">
                <div style="width:780px;height:450px">Panel</div></div>"""
        if self.path == "/frames":
            data = b"""<!doctype html><title>Frames</title>
                <iframe style="position:fixed;top:0;left:0;height:100px;border:0" sandbox="allow-scripts"
                    srcdoc="<input style='width:180px;height:60px' onkeydown='if(event.keyCode===13)parent.postMessage(this.value,&quot;*&quot;)'>"></iframe>
                <iframe style="position:fixed;top:110px;left:0"
                    srcdoc="<input aria-label='Query'><button onclick='parent.postMessage(document.querySelector(&quot;input&quot;).value,&quot;*&quot;)'>Go</button>"></iframe>
                <p style="margin-top:300px">Empty</p>
                <script>onmessage = event => document.querySelector('p').innerText = event.data</script>"""
        if self.path == "/shell":
            data = b"""<!doctype html><body><script>
                history.replaceState({}, '', '/route?step=1');
                setTimeout(() => {
                    document.body.innerHTML = '<button>Continue</button>';
                    document.querySelector('button').onclick = () => window.open('/next?scope=user%20name');
                }, 1100);
            </script></body>"""
        self.send_response(200)
        self.send_header("Content-Type", "text/html;charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def smoke(base_url):
    app, engine, backend = create_application()
    bridge = backend.browserControl
    record = backend._view
    record.phase = "running"
    ids = itertools.count()
    turn = "first"
    results = {}
    revoked = []
    approved = []

    def write(payload, owner=None):
        if payload["type"] == "ui_response":
            approved.append(payload["value"])
            return True
        assert owner is record
        if payload["type"] == "browser_revoke":
            revoked.append(True)
        else:
            assert payload["type"] == "browser_response"
            assert payload["id"] not in results
            results[payload["id"]] = payload["result"]
        return True

    def request(key, params):
        backend._handle_pi_event(record, {"type": "browser_request", "id": key, "params": params, "turn": turn})

    def run(action, expected=True, **params):
        request_id = str(next(ids))
        request(request_id, dict(action=action, **params))
        deadline = monotonic() + 14
        while request_id not in results:
            assert monotonic() < deadline, action
            QTest.qWait(20)
        result = results[request_id]
        assert result["ok"] is expected, (action, result)
        return result

    window = engine.rootObjects()[0]
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(str(error) for error in errors))
    window.resize(1200, 770)

    def find(name):
        # ListView delegates are visual children of its content item.
        stack = [window.contentItem()]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
        obj = window.findChild(QObject, name)
        assert obj is not None, name
        return obj

    def click(name, mouse_button=Qt.LeftButton, *, popup=False):
        button = find(name)
        assert button.isVisible() and button.isEnabled()
        point = button.mapToScene(button.boundingRect().center()).toPoint()
        QTest.mouseClick(button.window() if popup else window, mouse_button, Qt.NoModifier, point)
        QTest.qWait(150)

    def diagnostics(mode, expected=True, **params):
        return run("diagnostics", expected, tabId=tab, mode=mode, **params)

    def element(label):
        snapshot = run("snapshot", tabId=tab)
        return next(row["ref"] for row in snapshot["elements"] if row["name"] == label)

    writer = patch.object(backend, "_write_pi", side_effect=write)
    writer.start()
    try:
        assert backend.webviewAvailable
        assert not run("tabs")["tabs"]
        for url in ["file:///tmp/a", "data:text/html,foo", "javascript:alert(1)", "https://secret@127.0.0.1"]:
            run("open", False, url=url)
        assert not find("webPane").property("opened")
        first = run("open", url=base_url)
        tab, url = first["tabId"], first["url"]
        assert url == base_url + "/" and first["title"] == "First", first
        assert "First" in run("text", tabId=tab, selector="h1")["text"]
        if sys.platform == "win32":
            assert first["status"] == 200

        def capture(**mode):
            shot = run("screenshot", tabId=tab, **mode)
            assert shot["tabId"] == tab and Path(shot["path"]).read_bytes().startswith(b"\x89PNG")
            image = QImage(shot["path"])
            assert not image.isNull() and (image.width(), image.height()) == (shot["width"], shot["height"])
            return image

        def check_color(image, x, y, expected):
            pixel = image.pixelColor(x, y).getRgb()[:3]
            assert all(abs(a-b) <= 5 for a,b in zip(pixel, expected)), (pixel, expected, image.size())

        # Check real page pixels, cropping, scale, and the last tile of a long page.
        red = (220, 64, 48)
        # Navigation can finish before the native child paints its first frame.
        viewport = capture()
        if viewport.pixelColor(8, 6).getRgb()[:3] == (255, 255, 255):
            QTest.qWait(250)
            viewport = capture()
        check_color(viewport, 8, 6, red)
        swatch = capture(selector="#swatch")
        scale = swatch.width() / 80
        assert abs(swatch.height() - 16 * scale) <= 1
        check_color(swatch, swatch.width() // 2, swatch.height() // 2, red)
        crop = capture(region=dict(x=4, y=3, width=60, height=10))
        assert abs(crop.width() - 60 * scale) <= 1 and abs(crop.height() - 10 * scale) <= 1
        check_color(crop, crop.width() // 2, crop.height() // 2, red)
        page = capture(fullPage=True)
        assert page.height() > viewport.height()
        check_color(page, 8, 6, red)
        # The fixed Footer button overlaps the middle of the bottom swatch.
        check_color(page, page.width() // 4, page.height() - round(32 * scale), (32, 96, 202))
        assert run("snapshot", tabId=tab)["scroll"]["y"] == 0
        assert not run("screenshot", False, tabId=tab, selector="#missing")["ok"]
        print("PASS viewport, selector, region, full page and scroll restoration", flush=True)
        assert not window.findChild(QObject, "browserControlActivity")
        assert not find("webTabIcon_0").isVisible()
        strip = find("browserControlStrip")
        assert strip.isVisible() and strip.property("window").flags() & Qt.WindowTransparentForInput
        assert find("browserControlFrame").isVisible() and find("browserControlMark_0").isVisible()
        pointer = find("browserPointer")
        assert pointer.isVisible() and pointer.parentItem() == find("webSurfaceLoader")
        flags = pointer.property("window").flags()
        assert flags & Qt.WindowTransparentForInput and flags & Qt.WindowDoesNotAcceptFocus
        # With a native view already loaded, both actions must remain reachable.
        backend._handle_pi_event(record, {"type":"ui_request", "method":"confirm", "id":"test-approval",
                                        "title":"Allow this session to use the embedded browser?", "desktopOnly":True})
        allow = find("allowToolButton")
        deadline = monotonic() + 3
        while not (allow.isVisible() and find("denyToolButton").isVisible()):
            assert monotonic() < deadline, (backend.pendingApproval, find("toolApproval").property("visible"), allow.window())
            QTest.qWait(20)
        assert allow.window() != window or app.platformName() in ("offscreen", "minimal")
        if sys.platform == "win32":
            assert find("webSurfaceLoader").property("item").property("obscured"), "missing approval dimmer"
        click("allowToolButton", popup=True)
        assert approved == [True] and not backend.pendingApproval
        start = pointer.property("position")
        if os.environ.get("UMEKO_BROWSER_UI_PREVIEW"):
            window.grabWindow().save(str(ROOT / "build/browser-control-toolbar.png"))
        assert run("open", url=url)["tabId"] == tab
        assert len(run("tabs")["tabs"]) == 1
        assert not diagnostics("read")["active"]
        diagnostics("start", False, url=url)
        run("snapshot", tabId=tab)
        diagnostics("start", False, url=url + "other")
        run("snapshot", tabId=tab)
        assert diagnostics("start", url=url)["active"] and pointer.property("diagnosing")
        # The confirmation dialog temporarily hides the WebView. It must not
        # invalidate the target or allow actions to run through the dialog.
        search = element("Search")
        pane = find("webPane")
        pane.setProperty("blocked", True)
        QTimer.singleShot(110, lambda: pane.setProperty("blocked", False))
        run("fill", tabId=tab, ref=search, url=url, text="hello")
        resting = pointer.property("position")
        assert resting != start and not pointer.property("moving")
        apply = element("Apply")
        QTest.qWait(650)
        assert pointer.isVisible() and pointer.property("position") == resting
        run("click", tabId=tab, ref=apply, url=url)
        assert "hello" in run("snapshot", tabId=tab)["text"]
        deadline = monotonic() + 5
        while True:
            logs = diagnostics("read")
            if {"console", "network", "errors"} <= {e["kind"] for e in logs["entries"]}:
                break
            assert monotonic() < deadline, logs
            QTest.qWait(50)
        assert "do-not-return" not in str(logs) and "fixture warning" in str(logs)
        requests = diagnostics("read", kind="network", limit=1)["entries"]
        assert requests[0]["status"] == 503 and requests[0]["url"] == url + "diagnostic-fail", requests
        assert diagnostics("clear")["active"] and not diagnostics("read")["entries"]
        assert not diagnostics("stop")["active"] and not pointer.property("diagnosing")
        run("snapshot", tabId=tab)
        assert diagnostics("start", url=url)["active"]
        run("press", tabId=tab, ref=element("Search"), url=url, key="Tab")
        run("select", tabId=tab, ref=element("Color"), url=url, value="Red")
        colors = run("snapshot", tabId=tab)["elements"]
        assert next(row for row in colors if row["name"] == "Color")["options"][1]["selected"]
        run("scroll", tabId=tab, url=url, direction="bottom")
        bottom = run("snapshot", tabId=tab)
        assert "End" in bottom["text"] and bottom["scroll"]["y"] > 0
        offscreen = capture(selector="#swatch")
        check_color(offscreen, 8, 6, red)
        assert run("snapshot", tabId=tab)["scroll"]["y"] == bottom["scroll"]["y"]
        # The native status label must leave the next click target clear.
        run("click", tabId=tab, ref=element("Footer"), url=url)
        assert strip.y() + strip.height() < pointer.property("tipY")
        assert "End" in run("snapshot", tabId=tab)["text"]
        run("scroll", tabId=tab, url=url, direction="top")
        assert strip.isVisible() and strip.y() > pointer.property("tipY")
        old = element("Apply")
        other = run("open", url=url + "redirect")
        assert other["url"] == url + "other"
        assert other["tabId"] != tab and run("tabs")["tabId"] == other["tabId"]
        QTest.qWait(150)
        assert all(find(f"browserControlMark_{index}").isVisible() for index in (0, 1))
        click("newWebTab")
        assert not pointer.isVisible() and not strip.isVisible() and not find("browserControlFrame").isVisible()
        assert not find("browserControlMark_2").isVisible()
        click("closeWebTab_2")
        assert pointer.isVisible() and find("browserControlFrame").isVisible()
        run("snapshot", False, tabId=tab)
        run("switch", tabId=tab)
        assert not diagnostics("read")["active"]
        run("click", False, tabId=tab, ref=old, url=url)
        run("click", False, tabId=tab, ref=element("Apply"), url=url + "different")
        run("snapshot", tabId=tab)
        assert diagnostics("start", url=url)["active"]
        result = run("click", tabId=tab, ref=element("Next"), url=url)
        assert result["url"] == url + "next" and result["navigated"], result
        assert not diagnostics("read")["active"]
        assert run("back", tabId=tab)["url"] == url
        assert run("forward", tabId=tab)["url"] == url + "next"
        old = element("Apply")
        run("reload", tabId=tab)
        run("click", False, tabId=tab, ref=old, url=url + "next")
        request("cancel", {"action": "snapshot", "tabId": tab})
        bridge.finish(record)
        QTest.qWait(250)
        assert "cancel" not in results and not bridge.active
        assert not find("browserControlFrame").isVisible() and not find("browserControlMark_0").isVisible()
        assert find("webTabIcon_0").isVisible()
        run("tabs")
        assert not find("browserControlFrame").isVisible()
        # Stopping in flight must cancel the pending click, not just hide its feedback.
        request("in-flight", {"action": "click", "tabId": tab, "ref": element("Apply"), "url": url + "next"})
        pointer = find("browserPointer")
        deadline = monotonic() + 4
        while not pointer.property("moving"):
            assert monotonic() < deadline, results.get("in-flight")
            QTest.qWait(5)
        bridge.stop()
        QTest.qWait(600)
        assert "in-flight" not in results and not bridge.active
        assert not find("browserControlFrame").isVisible()
        turn = "read-only"
        assert "Second" in run("snapshot", tabId=tab)["text"]
        assert diagnostics("start", url=url + "next")["active"]
        assert backend.saveDesktopSettings('{"browserUseReadOnly":true}')
        assert not diagnostics("read")["active"]
        run("snapshot", tabId=tab)
        diagnostics("start", False, url=url + "next")
        run("click", False, tabId=tab, ref=element("Apply"), url=url + "next")
        click("webTab_0", Qt.RightButton)
        menu = find("webTabMenu")
        deadline = monotonic() + 3
        while not menu.property("opened"):
            assert monotonic() < deadline, (menu.property("visible"), window.isActive(), bridge.active)
            QTest.qWait(15)
        assert find("stopBrowserControl").isVisible()
        click("stopBrowserControl", popup=True)
        assert len(revoked) == 2 and not bridge.active and not menu.property("opened")
        run("open", False, url=url)
        assert not bridge.active
        turn = "second"
        run("tabs")
        click("closeWebPaneButton")
        assert len(revoked) == 3 and not bridge.active
        QTest.qWait(650)
        turn = "third"
        assert backend.saveDesktopSettings('{"browserUseReadOnly":false}')
        wide = run("open", url=url + "wide")["tabId"]
        initial = run("snapshot", tabId=wide)
        assert not any(e["name"] == "Far right" for e in initial["elements"])
        original = find("webPane").width()
        run("text", tabId=wide)
        panel = run("scroll", tabId=wide, selector="#panel", x=185, y=45)
        assert panel["moved"] and abs(panel["scroll"]["x"] - 185) < 1 and abs(panel["scroll"]["y"] - 45) < 1, panel
        run("scroll", False, tabId=wide, selector="#missing", direction="right")
        resized = run("resize", tabId=wide, width="max")
        assert resized["width"] == resized["maxWidth"] and resized["width"] > original, resized
        assert resized["scroll"]["viewportWidth"] > initial["scroll"]["viewportWidth"], resized
        step = run("scroll", tabId=wide, direction="right", pixels=90)
        assert step["scroll"]["viewportWidth"] == resized["scroll"]["viewportWidth"], (step, resized)
        assert abs(step["scroll"]["x"] - 90) < 1 and step["scroll"]["y"] == 0, step
        end = run("scroll", tabId=wide, direction="end")
        assert abs(end["scroll"]["x"] - end["scroll"]["maxX"]) < 1, end
        assert not run("scroll", tabId=wide, direction="right")["moved"]
        assert run("screenshot", tabId=wide)["width"] > 0
        if sys.platform == "win32":
            # The full dimmer and a smaller toast must share one still. Close
            # the dialog first: the native child must not cover the toast.
            view = find("webSurfaceLoader").property("item")
            native = view.property("window")
            epoch = view.property("documentEpoch")
            dialog = find("requestDetailsDialog")
            dialog.open()
            QTest.qWait(250)
            assert view.property("obscured") and not native.mask().isEmpty()
            assert native.mask().intersected(QRegion(0, 0, native.width(), native.height())).isEmpty()
            assert not find("browserPointer").isVisible() and not find("browserControlStrip").isVisible()
            still = view.findChild(QObject, "webOverlayStill")
            assert still is not None
            window.setProperty("notification", "Test a notification overlapping the browser")
            dialog.close()
            QTest.qWait(250)
            assert view.findChild(QObject, "webOverlayStill") == still
            assert native.mask().rectCount() > 1
            window.setProperty("notification", "")
            QTest.qWait(200)
            assert not view.property("obscured") and native.mask().isEmpty()
            assert view.findChild(QObject, "webOverlayStill") is None
            assert find("browserPointer").isVisible() and view.property("documentEpoch") == epoch
            print("PASS native web overlay, nested notification and layer restoration", flush=True)
        far = run("snapshot", tabId=wide)
        assert abs(far["scroll"]["x"] - end["scroll"]["x"]) < 1, far["scroll"]
        ref = next(e["ref"] for e in far["elements"] if e["name"] == "Far right")
        assert run("resize", tabId=wide, width=1)["width"] == resized["minWidth"]
        run("click", False, tabId=wide, ref=ref, url=far["url"])
        assert run("resize", tabId=wide, width=488)["width"] == 488
        assert abs(run("resize", tabId=wide, width="reset")["width"] - original) <= 1
        run("scroll", False, tabId=tab, direction="left")
        print("PASS horizontal and panel scroll, sidebar resize and stale refs", flush=True)
        shell = run("open", url=url + "shell")
        ready = run("snapshot", tabId=shell["tabId"])
        button = next(row for row in ready["elements"] if row["name"] == "Continue")
        popup = run("click", tabId=shell["tabId"], url=ready["url"], ref=button["ref"])
        assert popup["openedTab"] and popup["tabId"] != shell["tabId"]
        assert run("tabs")["tabId"] == popup["tabId"]
        loaded = run("snapshot", tabId=popup["tabId"])
        assert loaded["title"] == "First" and "scope=user%20name" in loaded["url"]
        assert run("open", url=url)["tabId"] not in (tab, other["tabId"])
        frames = run("open", url=url + "frames")
        frame_tab = frames["tabId"]
        if sys.platform == "win32":
            # First action in this tab, before any screenshot, DOM read or ref.
            run("click", tabId=frame_tab, x=42, y=35)
            run("type", tabId=frame_tab, text="1871")
            run("press", tabId=frame_tab, key="Enter")
            assert run("text", tabId=frame_tab, selector="p")["text"] == "1871"
            print("PASS first-action WebView2 click, type and Enter without an observation", flush=True)
        state = run("snapshot", tabId=frame_tab)
        assert state["contentState"] == "embedded", state
        refs = {row["name"]: row["ref"] for row in state["elements"]}
        run("fill", tabId=frame_tab, ref=refs["Query"], url=state["url"], text="query")
        run("click", tabId=frame_tab, ref=refs["Go"], url=state["url"])
        assert run("text", tabId=frame_tab, selector="p")["text"] == "query"
        print("PASS frame refs and viewport input through the host", flush=True)
        assert backend.saveDesktopSettings('{"webDisplay":"external"}')
        run("open", False, url=url)
        assert not find("webPane").property("opened")
        QTest.qWait(650)
        assert not [w for w in warnings if "Browser" in w or "WebSurface" in w or "WebPane" in w], warnings
    finally:
        writer.stop()
        record.phase = "idle"
        backend.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    print("PASS browser control: tabs, native WebView, DOM, diagnostics, history, invalidation, cancel and stop")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="umeko-browser-") as base:
        os.environ.update(UMEKO_DATA_DIR=base, PI_CODING_AGENT_DIR=str(Path(base) / "agent"), UMEKO_LANGUAGE="zh")
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                smoke(f"http://127.0.0.1:{server.server_port}")
            finally:
                server.shutdown()
