"""Run the browser action generator in the desktop's actual Qt WebView on a loopback fixture."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from PySide6.QtWebView import QtWebView
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.browser_capture import PageCapture
from app.webview import configure, configure_engine
HTML = """<!doctype html><meta charset="utf-8"><title>浏览器测试</title>
<style>body {font: 16px sans-serif} input {width:100px}</style>
<div style="position:absolute;top:0;left:0;width:48px;height:20px;background:#2060ca"></div>
<h1>Local fixture</h1>
<form onsubmit="event.preventDefault();window.sent=true">
  <label for="q">关键词</label><input id="q" type="search" value="never-return" oninput="window.typed=this.value">
  <button>提交</button>
</form>
<form action="https://example.invalid/continue" onsubmit="event.preventDefault();window.submissions++">
  <input placeholder="User">
  <input type="password" placeholder="password-control" value="private-value">
  <input type="file" title="file-control">
  <input autocomplete="one-time-code" placeholder="otp-control">
  <textarea hidden>hidden-secret</textarea>
  <input hidden placeholder="hidden-control">
  <button onclick="window.continues++">Sign in</button>
</form>
<div hidden><button>Secret</button></div><div style="opacity:0">Invisible</div>
<textarea aria-label="Note">secret-notes</textarea>
<button id="count" onclick="window.hits++">Count</button>
<button disabled>Disabled</button>
<button id="update">Rename</button>
<a href="javascript:void(0)">unsafe</a><a href="/second">Second</a>
<a href="/other" target="_blank">popup</a><a href="/download" download>download</a>
<select aria-label="Color"><option value="r">Red</option><option value="b" hidden>Hidden</option><option value="b">Blue</option>
  <option value="n" disabled>None</option></select>
<input type="number" aria-label="Qty" value="1">
<article><aside>周六</aside><div><strong id="book">山茶文具店</strong></div>
  <button onclick="window.bookChoice=1">加入书单</button></article>
<article><strong hidden>Hidden title</strong><strong>API key</strong><input type="password" value="private-value">
  <strong>看不见的城市</strong><button onclick="window.bookChoice=2">加入书单</button></article>
<div style="height:1100px"></div><button>Bottom</button>
<script>window.hits = window.submissions = window.continues = 0</script>"""


def wait(done, timeout=10):
    deadline = monotonic() + timeout
    while not done():
        if monotonic() > deadline:
            raise TimeoutError("Browser fixture timed out")
        QTest.qWait(10)


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/umeko":
            self.send_error(404)
            return
        raw = HTML.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *args):
        pass


def smoke(url):
    qml = QQmlEngine()
    configure_engine(qml)
    component = QQmlComponent(qml)
    component.setData('''import QtQuick
import QtWebView
import "BrowserDom.js" as BrowserDom
Window {
    visible: true
    width: 780; height: 580
    property alias location: view.url
    readonly property bool ready: !view.loading && view.title === "浏览器测试"
    property string result: ""
    function execute(code, action) {
        result = ""
        const script = action ? BrowserDom.script(JSON.parse(code)) : code
        view.runJavaScript(script, data => result = JSON.stringify({data}))
    }
    WebView { id: view; objectName: "page"; anchors.fill: parent; settings.javaScriptEnabled: true }
}'''.encode(), QUrl.fromLocalFile(str(ROOT / 'app/qml/BrowserDomTest.qml')))
    assert component.isReady(), component.errorString()
    source = component.create()
    source.setProperty("location", QUrl(url))
    wait(lambda: source.property("ready"), timeout=30)

    def js(command, action=False):
        source.execute(command, action)
        wait(lambda: source.property("result"))
        return json.loads(source.property("result")).get('data')

    def invoke(action, expected=True, **args):
        raw = js(json.dumps({"url": url, "action": action, **args}), True)
        assert isinstance(raw, str) and len(raw.encode('utf-16-le')) <= 100000, raw
        value = json.loads(raw)
        assert value["ok"] is expected, value
        return value

    def locate(action, **args):
        result = invoke(action, locateOnly=True, **args)
        assert set(result) == {"ok", "point"}, result
        point = result["point"]
        assert 0 <= point["x"] < point["width"] == js("innerWidth")
        assert 0 <= point["y"] < point["height"] == js("innerHeight")
        return point

    print("WebView backend:", js("navigator.userAgent"), flush=True)
    js("""const list=document.createElement('section');list.id='records';
       list.innerHTML='<div>One</div><div hidden>Hidden</div><div>Three</div>';document.body.append(list)""")
    rows = invoke("text", selector="#records")["items"]
    assert rows["rows"] == [[1,"One"],[3,"Three"]] and rows["childCount"] == 3, rows
    assert invoke("text", selector=rows["selectorTemplate"].replace("N)", "3)"))["text"] == "Three"
    js("document.getElementById('records').remove()")
    first = invoke("snapshot")
    assert first['title'] == "浏览器测试" and "Local fixture" in first["text"], first
    controls = {row["name"]: row for row in first["elements"]}
    for label in ["关键词", "提交", "Count", "Color", "Note", "Second", "Rename"]:
        assert label in controls, first
    for label in ["password-control", "otp-control", "file-control", "hidden-control", "Secret",
                  "Disabled", "unsafe", "popup", "download", "Bottom"]:
        assert label not in controls, first
    for secret in ["hidden-secret", "private-value", "secret-notes", "never-return", "Invisible"]:
        assert secret not in json.dumps(first), first
    # Exercise each platform's real rendering surface, including WebEngine on X11.
    view = source.findChild(QQuickItem, "page")
    capture = PageCapture()
    frames = []
    QTest.qWait(200)
    capture.grab(view, lambda _, image: frames.append(image))
    wait(lambda: frames)
    assert not frames[0].isNull(), "Empty page screenshot"
    pixel = frames[0].pixelColor(8, 8).getRgb()[:3]
    assert all(abs(a-b) <= 5 for a, b in zip(pixel, (32, 96, 202))), pixel
    print("PASS embedded viewport pixels", frames[0].size(), flush=True)

    books = [row for row in first["elements"] if row["name"] == "加入书单"]
    assert [row.get("context") for row in books] == ["山茶文具店", "看不见的城市"], books
    invoke("click", ref=books[1]["ref"])
    js('document.getElementById("book").textContent = "换了一本书"')
    invoke("click", False, ref=books[0]["ref"])
    assert js("window.bookChoice") == 2
    count = controls["Count"]["ref"]
    point = locate("click", ref=count)
    assert js(f'document.elementFromPoint({point["x"]}, {point["y"]}).id') == "count"
    invoke("click", False, ref=count, expectedPoint={})
    invoke("click", False, ref=count, expectedPoint={**point, "width": point["width"] + 1})
    js('document.getElementById("count").style.transform = "translate(3px, 3px)"')
    invoke("click", False, ref=count, expectedPoint=point)
    assert js("hits") == 0
    js('document.getElementById("count").style.transform = "translateX(4px)"')
    invoke("click", ref=count, expectedPoint=point)
    assert js("hits") == 1
    invoke("click", False, ref=count, url=url + "#different")
    invoke("press", False, ref=count, key="F5")
    invoke("fill", False, ref=count, text="blocked")
    invoke("fill", False, ref=controls["关键词"]["ref"], text="A" * 2049)
    value = '中文");window.hits=90;//\u2028'
    search = controls["关键词"]["ref"]
    point = locate("fill", ref=search, text=value)
    assert js('document.getElementById("q").value') == "never-return"
    invoke("fill", ref=search, text=value, expectedPoint=point)
    assert js("typed") == value and js("hits") == 1
    point = locate("press", ref=search, key="Enter")
    assert not js('window.sent || document.activeElement.id === "q"')
    invoke("press", ref=search, key="Enter", expectedPoint=point)
    assert js("sent") == 1, js('JSON.stringify({sent:window.sent,active:document.activeElement.id})')
    # Private fields stay out of the snapshot without blocking adjacent actions.
    # Both methods must fire the normal button and form handlers exactly once.
    user, button = controls["User"]["ref"], controls["Sign in"]["ref"]
    point = locate("click", ref=button)
    assert js("submissions") == 0
    invoke("click", ref=button, expectedPoint=point)
    assert js("submissions") == js("continues") == 1
    invoke("press", ref=user, key="Enter")
    assert js("submissions") == js("continues") == 2
    js('document.forms[1].onkeydown = e => e.preventDefault()')
    invoke("press", ref=user, key="Enter")
    assert js("submissions") == 2
    js('document.forms[1].onkeydown = () => document.forms[1].querySelector("button").disabled = true')
    invoke("press", False, ref=user, key="Enter")
    assert js("submissions") == 2
    invoke("fill", False, ref=controls["Qty"]["ref"], text="not a number")
    assert js('document.querySelector("input[type=number]").value') == "1"
    invoke("select", False, ref=controls["Color"]["ref"], value="n")
    point = locate("select", ref=controls["Color"]["ref"], value="b")
    assert js('document.querySelector("select").selectedIndex') == 0
    invoke("select", ref=controls["Color"]["ref"], value="b", expectedPoint=point)
    assert js('document.querySelector("select").selectedIndex') == 2

    # Retired, detached, renamed, obscured and newly sensitive controls.
    js('document.getElementById("count").outerHTML = document.getElementById("count").outerHTML')
    invoke("click", False, ref=count)
    js('document.getElementById("update").innerText = "Reused"')
    invoke("click", False, ref=controls["Rename"]["ref"])
    js('document.getElementById("q").type = "password"')
    invoke("fill", False, ref=controls["关键词"]["ref"], text="blocked")
    js('document.body.insertAdjacentHTML("beforeend", \'<div id="cover" style="position:fixed;inset:0;background:white"></div>\')')
    invoke("fill", False, ref=controls["Note"]["ref"], text="blocked")
    js('document.getElementById("cover").remove()')
    js('document.links[1].target = "_blank"')
    invoke("click", False, ref=controls["Second"]["ref"])
    assert js("hits") == 1
    new = invoke("snapshot")
    assert any(item["name"] == "Reused" for item in new["elements"])
    invoke("click", False, ref=controls["提交"]["ref"])
    point = locate("scroll", direction="bottom")
    assert point["x"] > point["width"] * 0.8 and point["y"] > point["height"] / 2
    invoke("scroll", False, direction="bottom", expectedPoint={**point, "height": point["height"] + 1})
    assert js("scrollY") == 0
    invoke("scroll", direction="bottom", expectedPoint=point)
    assert any(item["name"] == "Bottom" for item in invoke("snapshot")["elements"])
    invoke("scroll", direction="top")
    assert js("scrollY") == 0
    invoke("unknown", False)
    # Native URLs may lag History API changes. Only fresh observations
    # may bind a ref, and later route changes must invalidate that ref.
    js("history.replaceState({}, '', '/spa?q=one#home')")
    assert 'Local fixture' in invoke("text")["text"]
    invoke("snapshot", False, url="https://example.invalid/")
    invoke("text", False, url="https://example.invalid/")
    spa = invoke("snapshot")
    ref = next(e["ref"] for e in spa["elements"] if e["name"] == "Count")
    point = locate("click", ref=ref)
    js("history.pushState({}, '', '/spa?q=two#home')")
    invoke("click", False, ref=ref, expectedPoint=point)
    assert js("hits") == 1
    ref = next(e["ref"] for e in invoke("snapshot")["elements"] if e["name"] == "Count")
    invoke("click", ref=ref)
    assert js("hits") == 2
    js('window.beforeClick = window.open; document.getElementById("count").onclick = () => window.open("/checkout")')
    assert invoke("click", ref=ref)["popup"] == url.rsplit("/", 1)[0] + "/checkout"
    assert js("window.open === window.beforeClick")
    js('document.getElementById("count").onclick = () => window.open("javascript:alert(1)")')
    invoke("click", False, ref=ref)
    assert js("window.open === window.beforeClick")
    # Nested documents have their own native prototypes, labels, viewports and
    # focus. Position the two frames so only the top-level hit point is valid.
    js("""document.body.innerHTML = '<iframe id="outer" style="position:fixed;left:80px;top:64px;width:600px;height:440px;border:4px solid;transform:scale(.8);transform-origin:0 0"></iframe>'
        const outerDoc = document.querySelector('#outer').contentDocument
        outerDoc.body.innerHTML = '<iframe id="inside" style="position:absolute;left:30px;top:40px;width:420px;height:260px;border:6px solid"></iframe>'
        const deep = outerDoc.querySelector('#inside').contentDocument
        deep.body.innerHTML = '<form onsubmit="event.preventDefault()"><label id="name">编号</label><input aria-labelledby="name" style="position:absolute;left:40px;top:40px;width:120px;height:30px;box-sizing:border-box">' +
            '<button style="position:absolute;top:90px">筛选</button>' +
            '<select aria-label="状态" style="position:absolute;top:130px"><option>旧</option><option>新</option></select></form>' +
            '<div style="height:900px"></div><p id="match">1871 测试条目</p><button>详情</button>'
        const query = deep.querySelector('input')
        query.onkeydown = event => window.entered = event.key
        query.oninput = () => window.searchValue = query.value
        deep.querySelector('button').onclick = () => window.searched = true""")
    frame = invoke("snapshot")
    refs = {row["name"]: row["ref"] for row in frame["elements"]}
    assert "筛选" in frame["text"] and "详情" not in refs, frame
    assert "1871 测试条目" in invoke("text")["text"]
    assert invoke("text", selector="#match")["text"] == "1871 测试条目"
    point = locate("fill", ref=refs["编号"], text="1871")
    assert abs(point["x"] - (80 + .8*(4 + 30 + 6 + 100))) < 2, point
    assert abs(point["y"] - (64 + .8*(4 + 40 + 6 + 55))) < 2, point
    invoke("fill", ref=refs["编号"], text="1871", expectedPoint=point)
    invoke("press", ref=refs["编号"], key="Enter")
    invoke("select", ref=refs["状态"], value="新")
    invoke("click", ref=refs["筛选"])
    assert js("searchValue === '1871' && entered === 'Enter' && searched && deep.querySelector('select').value === '新'")
    js("document.body.insertAdjacentHTML('beforeend','<div id=cover style=position:fixed;inset:0></div>')")
    invoke("click", False, ref=refs["筛选"])
    js("document.querySelector('#cover').remove()")
    point = locate("scroll", selector="#inside", direction="bottom")
    assert invoke("scroll", selector="#inside", direction="bottom", expectedPoint=point)["moved"]
    assert js("scrollY === 0 && deep.defaultView.scrollY > 0")
    bottom = next(row for row in invoke("snapshot")["elements"] if row["name"] == "详情")
    js("outerDoc.querySelector('#inside').remove()")
    invoke("click", False, ref=bottom["ref"])

    # A sandboxed iframe without allow-same-origin is opaque even for srcdoc.
    # Observe only events the test frame explicitly posts back to its parent.
    js("""document.body.innerHTML = '<iframe sandbox="allow-scripts" style="position:fixed;left:0;top:0;width:400px;height:200px;border:0"></iframe>'
        window.events = []
        onmessage = event => events.push(event.data)
        document.querySelector('iframe').srcdoc = '<input style="width:200px;height:64px" onclick="parent.postMessage(&quot;click&quot;, &quot;*&quot;)" oninput="parent.postMessage(this.value, &quot;*&quot;)" onkeydown="parent.postMessage(event.key, &quot;*&quot;)">Opaque text<script>parent.postMessage("ready","*")</script>'""")
    wait(lambda: js("events.includes('ready')"))
    opaque = invoke("snapshot")
    assert opaque["contentState"] == "embedded" and not opaque["elements"], opaque
    assert "Opaque text" not in invoke("text")["text"]
    if sys.platform == "win32":
        from app.browser_input import send_input
        scale = frames[0].width() / js("innerWidth")
        point = send_input(view, dict(action="click", x=round(40*scale), y=round(30*scale)))
        assert (point["width"], point["height"]) == (frames[0].width(), frames[0].height())
        wait(lambda: js("events.includes('click')"))
        send_input(view, dict(action="type", text="编号1871"))
        wait(lambda: js("events.includes('编号1871')"))
        send_input(view, dict(action="press", key="Enter"))
        wait(lambda: js("events.includes('Enter')"))
        print("PASS WebView2 isolated frame viewport click, Unicode typing and keyboard")
    print("PASS nested same-origin iframe DOM actions, projection, exposure, scrolling and stale references")
    js('document.body.textContent = "x".repeat(11999) + "😄".repeat(1000)')
    clipped = invoke("snapshot")
    assert clipped["truncated"] and clipped["text"] == "x" * 11999, clipped
    js('document.body.innerHTML = "<button>a</button>".repeat(500)')
    many = invoke("snapshot")
    assert many["truncated"] and len(many["elements"]) == 100
    source.close()
    source.deleteLater()
    QTest.qWait(50)
    print("PASS Qt browser DOM actions, cursor preflight, visibility, stale references, bounds and local forms")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="umeko-dom-", ignore_cleanup_errors=sys.platform == "win32") as base:
        os.environ["UMEKO_DATA_DIR"] = base
        os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(Path(base) / "profile")
        configure(ROOT)
        QtWebView.initialize()
        app = QApplication([])
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                smoke(f"http://127.0.0.1:{server.server_port}/umeko")
            finally:
                server.shutdown()
