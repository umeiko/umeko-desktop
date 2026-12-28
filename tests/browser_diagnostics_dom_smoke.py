"""Exercise the fixed diagnostics script in a real Qt WebView on loopback only."""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from PySide6.QtCore import QUrl
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtTest import QTest
from PySide6.QtWebView import QtWebView
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]


def wait(done, timeout=15):
    deadline = monotonic() + timeout
    while not done():
        if monotonic() > deadline:
            raise TimeoutError("Browser fixture timed out")
        QTest.qWait(10)


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split('?', 1)[0]
        status, mime, body = 200, 'text/plain', b'never-collect-response'
        if path == '/':
            # Errors must originate in the page. Chromium can suppress events
            # thrown by its privileged runJavaScript evaluation context.
            mime, body = 'text/html', b'''<!doctype html><title>Diagnostics fixture</title>
                <link rel="icon" href="data:,">
                <script>
                function startFailures() {
                    setTimeout(()=>{ throw new Error("fixture exception") },0)
                    setTimeout(()=>{ Promise.reject(new Error("fixture rejection")) },0)
                }
                </script>'''
        elif path == '/image.svg':
            mime = 'image/svg+xml'
            body = b'<svg xmlns="http://www.w3.org/2000/svg" width="1" height="1"></svg>'
        elif path == '/slow':
            self.server.release.wait(5)
        elif path != '/api':
            status = 404
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass  # Client aborted a fixture request.

    def do_POST(self):
        self.rfile.read(int(self.headers.get('Content-Length', 0)))
        self.do_GET()

    def log_message(self, *args):
        pass


def smoke(server):
    url = f'http://127.0.0.1:{server.server_port}/'
    qml = QQmlEngine()
    component = QQmlComponent(qml)
    component.setData(b'''import QtQuick
import QtWebView
import "BrowserDiagnostics.js" as Diagnostics
Window {
    visible: true
    width: 440; height: 240
    property alias location: view.url
    readonly property bool ready: !view.loading && view.title === "Diagnostics fixture"
    property string result: ""
    function execute(code, action) {
        result = ""
        const script = action ? Diagnostics.script(JSON.parse(code)) : code
        view.runJavaScript(script, data => result = JSON.stringify({data}))
    }
    WebView { id: view; anchors.fill: parent; settings.javaScriptEnabled: true }
}''', QUrl.fromLocalFile(str(ROOT / 'app/qml/DiagnosticsTest.qml')))
    assert component.isReady(), component.errorString()
    source = component.create()
    source.setProperty("location", QUrl(url))
    wait(lambda: source.property("ready"), timeout=30)

    def js(code, action=False):
        source.execute(code, action)
        wait(lambda: source.property("result"))
        return json.loads(source.property("result")).get('data')

    def invoke(mode, **args):
        params = {"mode": mode, "token": "one", **args}
        if mode != "stop":
            params.setdefault("url", url)
        raw = js(json.dumps(params), True)
        assert isinstance(raw, str) and len(raw.encode('utf-16-le')) <= 96000, raw
        value = json.loads(raw)
        assert value["ok"], value
        assert 'never-collect' not in raw, value
        return value

    print("WebView backend:", js("navigator.userAgent"), flush=True)
    js('''window.orig=[console.log,fetch,XMLHttpRequest.prototype.open,XMLHttpRequest.prototype.send];
          console.log("before start");
          window.rejections=0; window.addEventListener("unhandledrejection", e=>{
            window.rejections++;e.preventDefault()
          });0''')
    assert not invoke("read")["active"]
    for invalid in [{"mode": "start", "url": url + '#other'}, {"mode": "other", "url": url},
                    {"mode": "start", "url": url, "token": "x" * 65}]:
        assert not json.loads(js(json.dumps(invalid), True))["ok"]
    assert not invoke("read")["active"]
    assert not invoke("start")["entries"]
    js('window.wrapped = console.log; console.log("first");0')
    assert not invoke("start")["entries"]
    assert js('wrapped === console.log')
    js('''window.getterCount=0;
          console.info("plain", {get danger(){getterCount++;throw new Error("getter")}}, 123);
          console.warn("password", "never-collect-value");
          console.error("http://user:never-collect-pwd@127.0.0.1/log?never-collect-query#never-collect");
          console.assert(true,"ignored");console.assert(false,"bad check");0''')
    logs = invoke("read", kind="console")["entries"]
    assert [e["type"] for e in logs] == ['log','info','warn','error','assert'], logs
    assert logs[1]["message"] == "plain [object] 123" and not js("getterCount")
    assert logs[2]["message"] == "[redacted]" and logs[3]["message"] == 'http://127.0.0.1/log'
    assert not invoke("read", token="two")["active"]
    assert not invoke("clear", token="two")["active"]
    assert not invoke("stop", token="two")["active"]
    assert invoke("read")["entries"] == logs
    assert invoke("clear")["entries"] == []
    js('''window.done=0;
          startFailures()
          fetch("/api?never-collect-query#never-collect",{
              method:"POST",headers:{"X-Test":"never-collect-head"},body:"never-collect-request"
          }).then(r=>r.text()).then(text=>{if(text==="never-collect-response")done++})
          fetch(new Request("/missing?never-collect-url")).then(r=>{if(r.status===404)done++})
          fetch("/api",{get method(){getterCount++;return "GET"}}).then(()=>done++)
          const request=new XMLHttpRequest()
          request.open("GET","/xhr?never-collect")
          request.onload=()=>{if(request.status===404)done++}
          request.send()
          for (const src of ["/image.svg?never-collect","/missing.png?never-collect"]) {
              const img=document.createElement("img");document.body.append(img)
              img.onload=img.onerror=()=>done++
              img.src=src
          }
          0''')
    try:
        wait(lambda: js('done===6 && rejections===1'))
        wait(lambda: len(invoke("read",kind="errors")["entries"]) >= 3)
        wait(lambda: any(r.get("url","").endswith("/image.svg") for r in invoke("read",kind="network")["entries"]))
    except TimeoutError as exc:
        raise AssertionError((js("JSON.stringify({done,rejections})"), invoke("read"))) from exc
    rows = invoke("read")
    assert [r['seq'] for r in rows["entries"]] == sorted(r['seq'] for r in rows["entries"])
    assert js("getterCount") == 1 and js("rejections") == 1
    errors = invoke("read", kind="errors")["entries"]
    assert sorted(e["type"] for e in errors) == ['exception','resourceerror','unhandledrejection'], errors
    assert any('fixture exception' in e["message"] for e in errors)
    assert any('fixture rejection' in e["message"] for e in errors)
    network = invoke("read", kind="network")["entries"]
    assert sum(e['type'] == 'fetch' for e in network) == 3, network
    assert any((e['type'], e.get('method'), e.get('status')) == ('fetch','POST',200) for e in network), network
    assert any((e['type'], e.get('status')) == ('xhr',404) for e in network), network
    assert any(e['type'] == 'resource' and e['url'].endswith("/image.svg") for e in network), network
    assert all(e["durationMs"] >= 0 for e in network)
    assert rows["performance"]["resourceCount"] > 0, rows
    invoke("clear")
    js('''window.aborted=false;
          const controller = new AbortController()
          controller.abort()
          fetch("/api",{signal:controller.signal}).catch(e=>aborted=e.name==="AbortError")
          const cancelled = new XMLHttpRequest()
          cancelled.open("GET","/api")
          cancelled.send()
          cancelled.abort()
          0''')
    wait(lambda: js("aborted"))
    failures = invoke("read",kind="network")["entries"]
    assert sorted(r["type"] for r in failures if r.get("status") == 0) == ["fetch","xhr"], failures
    assert js("rejections") == 1  # No extra unhandled rejection for a caught error.
    js('window.finished=false;fetch("/slow").then(()=>finished=true);0')
    invoke("clear")
    server.release.set()
    wait(lambda: js("finished"))
    assert invoke("read")["entries"] == []
    js('for(let i=0;i<250;i++)console.log(i);0')
    default = invoke("read")
    assert len(default["entries"]) == 20 and default["truncated"]
    last = invoke("read",limit=120)
    assert len(last["entries"]) == 50 and last["entries"][-1]["message"] == '249'
    assert invoke("read",limit=1)["entries"][0]["message"] == '249'
    assert not invoke("start",token="two")["entries"]
    assert not invoke("stop")["active"]
    js('console.log("next");0')
    assert [r["message"] for r in invoke("read",token="two")["entries"]] == ["next"]
    assert not invoke("stop",token="two")["active"]
    assert js('[console.log,fetch,XMLHttpRequest.prototype.open,XMLHttpRequest.prototype.send].every((v,i)=>v===orig[i])')
    js('console.log("after stop");0')
    assert not invoke("read",token="two")["entries"]
    assert not invoke("start")["entries"]
    js('window.custom = console.log = function() { return 42 };0')
    invoke("stop")
    assert js('console.log === custom')
    assert invoke("start")["active"]
    js('window.dispatchEvent(new Event("pagehide"));0')
    assert not invoke("read")["active"]
    source.close()
    source.deleteLater()
    QTest.qWait(50)
    print("PASS diagnostics lifecycle, redaction, delivery, errors, network, timing and bounds")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="umeko-diagnostics-", ignore_cleanup_errors=sys.platform == "win32") as base:
        os.environ["UMEKO_DATA_DIR"] = base
        os.environ["WEBVIEW2_USER_DATA_FOLDER"] = str(Path(base) / "profile")
        QtWebView.initialize()
        app = QApplication([])
        with ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            server.release = threading.Event()
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                smoke(server)
            finally:
                server.release.set()
                server.shutdown()
