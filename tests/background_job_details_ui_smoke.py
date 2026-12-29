"""Watch a real Pi background command from the chat composer using a local model fixture."""
import json
import os
import shlex
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
show = "--show" in sys.argv
if not show:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("UMEKO_LANGUAGE", "zh")

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from app.pi_runtime import node_executable
from app.storage import Store
from main import create_application

output = ROOT / "build/background-job-details-ui"
output.mkdir(parents=True, exist_ok=True)


def run(base):
    os.environ.update(UMEKO_DATA_DIR=str(base / "profile"), PI_CODING_AGENT_DIR=str(base / "agent"))
    finish_name = "finish-build-preview"
    marker = "job-details-fixture"
    seed_input = "release candidate 2"
    preview_name = "报告 样例.py"
    preview_content = "# UMK_414_READ_ONLY\nprint(\x27never execute\x27)\n"
    missing_name = "removed.py"
    job_dir_name = "task 工作目录"
    relative_name = "子目录/报告 样例.txt"
    text_content = "UMK_414_NESTED_TEXT\n确定的只读内容\n"
    markdown_name = "末尾 说明.md"
    markdown_content = "# UMK_414_FINAL_MARKDOWN\n已完成，只读。\n"
    ordinary_logs = ["wrote report.txt", "wrote " + relative_name, "build: " + preview_name]
    code = (
        'let tick=0; const emitted=new Set(); const fs=require("node:fs"); console.log("build: preparing workspace"); '
        + 'console.log(' + json.dumps('./' + preview_name) + '); '
        + 'console.error(' + json.dumps(missing_name) + '); '
        + 'console.error("warning: optional cache unavailable"); '
        'process.stdin.on("data", b=>console.log("build: received "+b.toString().trim())); '
        'for(let i=1;i<=80;++i) console.log("build: loaded input "+i); '
        'setInterval(()=>{ if(fs.existsSync(process.argv[2]) || tick >= 1200){console.log("build: complete"); process.exit(0)} '
        'if(fs.existsSync("emit-bare") && !emitted.has("bare")) { emitted.add("bare"); console.log(' + json.dumps(preview_name) + '); } '
        'if(fs.existsSync("emit-relative") && !emitted.has("relative")) { emitted.add("relative"); console.log(' + json.dumps(relative_name) + '); '
        + ''.join('console.log(' + json.dumps(line) + '); ' for line in ordinary_logs) + '} '
        'if(fs.existsSync("emit-partial") && !emitted.has("partial")) { emitted.add("partial"); process.stderr.write(' + json.dumps(markdown_name) + '); } '
        'console.log("build: verification step "+(++tick)); }, 500)'
    )
    command = shlex.join([str(node_executable()).replace("\\", "/"), "build-preview.cjs", finish_name])
    errors = []

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                last = body["messages"][-1]
                arguments = {}
                if last["role"] == "user" and marker in str(last.get("content", "")):
                    arguments = {"action": "start", "command": command, "cwd": job_dir_name}
                elif last["role"] == "tool":
                    result = json.loads(last["content"])
                    if result.get("command") == command and result.get("status") == "running" and last.get("tool_call_id") == "fixture-start":
                        arguments = {"action": "write", "id": result["id"], "input": seed_input + "\n"}
                delta = {"role": "assistant", "content": "The background build is running."}
                if arguments:
                    delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": "fixture-" + arguments["action"],
                        "type": "function", "function": {"name": "background_job", "arguments": json.dumps(arguments)}}]}
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for part, reason in [(delta, None), ({}, "tool_calls" if arguments else "stop")]:
                    chunk = {"id": "fixture", "object": "chat.completion.chunk", "created": 1, "model": "fixture",
                             "choices": [{"index": 0, "delta": part, "finish_reason": reason}]}
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")
            except (BrokenPipeError, ConnectionResetError):
                pass
            except Exception as error:
                errors.append(repr(error))

    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        seed = Store()
        seed.default_workspace.mkdir(exist_ok=True)
        seed.data["workspace"] = str(seed.default_workspace)
        job_dir = seed.default_workspace / job_dir_name
        job_dir.mkdir()
        (job_dir / "build-preview.cjs").write_text(code, encoding="utf-8")
        (job_dir / preview_name).write_text(preview_content, encoding="utf-8")
        (seed.default_workspace / preview_name).write_text("WRONG workspace root", encoding="utf-8")
        (job_dir / Path(relative_name).name).write_text("WRONG job directory", encoding="utf-8")
        (job_dir / Path(relative_name).parent).mkdir()
        (job_dir / relative_name).write_text(text_content, encoding="utf-8")
        (job_dir / markdown_name).write_text(markdown_content, encoding="utf-8")
        # Force source mode only in this synthetic profile, so all three text types
        # can be compared character-for-character using the ordinary document reader.
        seed.data["ui"]["documentPreviewModes"] = {"markdown": "source"}
        seed.data["agent"].update(agentDir=os.environ["PI_CODING_AGENT_DIR"], safeMode=True)
        seed.data.update(selectedProvider="local", selectedModel="fixture", providers=[{
            "id": "local", "name": "Local fixture", "api": "openai", "key": "fixture-key",
            "baseUrl": f"http://127.0.0.1:{server.server_port}/v1", "proxy": {"mode": "direct"},
            "models": [{"upstream": "fixture", "alias": "fixture"}],
        }])
        seed.save()
        app, engine, backend = create_application(owns_profile_lock=True)
        window = engine.rootObjects()[0]
        window.resize(1260, 820)
        window.setTitle("Umeko · 后台任务只读详情预览")
        warnings = []
        engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))

        def find(name, visible=True):
            stack = [window.contentItem()]
            while stack:
                item = stack.pop()
                if item.objectName() == name and (not visible or item.isVisible()):
                    return item
                stack.extend(item.childItems())

        def wait(check, description):
            until = monotonic() + 20
            while monotonic() < until:
                QTest.qWait(25)
                assert not errors, errors
                if value := check():
                    return value
            raise AssertionError((description, warnings, backend._view.messages[-5:]))

        def click(name):
            item = wait(lambda: find(name), name)
            pos = item.mapToScene(item.boundingRect().center()).toPoint()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pos)

        def wheel(item, steps):
            local = item.mapToScene(item.boundingRect().center())
            screen = QPointF(window.mapToGlobal(local.toPoint()))
            app.sendEvent(window, QWheelEvent(local, screen, QPoint(), QPoint(0, 120 * steps),
                                             Qt.NoButton, Qt.NoModifier, Qt.NoScrollPhase, False))

        reference_failures = []

        def references():
            return {item.property("text"): item.objectName()
                    for i in range(2) if (item := find(f"backgroundJobFile_{i}"))}

        def check_reference(name, relative, content, screenshot):
            if name not in references():
                reference_failures.append((name, references()))
                print("MISSING_FILE_REFERENCE:", name, references(), flush=True)
                return
            click(references()[name])
            markdown = relative.endswith(".md")
            editor_name = "documentBlockText_0" if markdown else "documentPreviewText"
            editor = wait(lambda: find(editor_name), "embedded " + name)
            wait(lambda: editor.property("text") == content, "exact source " + name)
            assert editor.property("readOnly")
            assert backend.backgroundFilePreview._text == content
            expected_path = str((job_dir / relative).resolve())
            assert backend.backgroundFilePreview.state["path"] == expected_path
            assert not backend.documentPreview.state, "background preview replaced normal preview"
            assert window.grabWindow().save(str(output / screenshot))
            QTest.keyClick(window, Qt.Key_Escape)
            wait(lambda: find(editor_name) is None and find("backgroundJobStreamText"),
                 "Escape returns to details from " + name)
            # Use the existing conversation-file resolution and normal document
            # reader, with the absolute path because the command used a subdirectory.
            item = backend.openConversationFile(expected_path)
            assert item["path"] == expected_path
            ordinary = backend.documentPreview
            ordinary.load(item["path"], item["kind"], item["replyWorkspace"])
            wait(lambda: not ordinary.state.get("busy") and ordinary._text == content,
                 "same ordinary preview " + name)
            assert ordinary.state["path"] == expected_path
            ordinary.cancel()
            print("EXACT_FILE_PREVIEW_OK:", name, flush=True)

        try:
            assert backend.send(marker)
            wait(lambda: backend.backgroundJobs, "running job")
            job_id = backend.backgroundJobs[0]["id"]
            click("backgroundJobsBadge")
            QTest.qWait(600)
            click("viewBackgroundJobButton_" + job_id)
            text = wait(lambda: find("backgroundJobStreamText"), "console")
            assert text.property("readOnly")
            assert "node" in find("backgroundJobCommand").property("text").lower()
            wait(lambda: "build: received " + seed_input in text.property("text"), "acknowledged stdin echoed to stdout")
            wait(lambda: find("backgroundJobFile_0"), "file entry")
            assert window.grabWindow().save(str(output / "file-entry.png"))
            click("backgroundJobFile_0")
            preview = wait(lambda: find("documentPreviewText"), "embedded file preview")
            wait(lambda: preview.property("text") == preview_content, "correct local source")
            assert preview.property("readOnly")
            assert backend.backgroundFilePreview.state["path"] == str(job_dir / preview_name)
            assert not backend.documentPreview.state, "main side pane was unexpectedly replaced"
            assert window.grabWindow().save(str(output / "file-preview.png"))
            # A background process can replace an already previewed path between
            # refreshes. The document reader must recheck the original workspace.
            preview_path = job_dir / preview_name
            outside_path = base / "outside.py"
            outside_text = "# UMK_414_OUTSIDE_WORKSPACE\n"
            outside_path.write_text(outside_text, encoding="utf-8")
            preview_path.unlink()
            try:
                try:
                    preview_path.symlink_to(outside_path)
                except OSError:
                    # Some Windows environments forbid creation of symlinks.
                    pass
                else:
                    document = backend.backgroundFilePreview
                    generation = document._generation
                    document._refresh()
                    wait(lambda: document._generation > generation and not document._reading,
                         "workspace redirect refresh finished")
                    assert outside_text not in document.state.get("text", ""), "preview escaped the job workspace"
                    QTest.qWait(50)
                    assert outside_text not in (preview.property("text") or "")
            finally:
                preview_path.unlink(missing_ok=True)
                preview_path.write_text(preview_content, encoding="utf-8")
            QTest.keyClick(window, Qt.Key_Escape)
            wait(lambda: find("documentPreviewText") is None and find("backgroundJobStreamText"), "Escape returns to task details")
            click("backgroundJobTab_stderr")
            click("backgroundJobFile_0")
            error = wait(lambda: find("backgroundJobPreviewError"), "missing-file error")
            assert "不存在" in error.property("text")
            assert find("documentPreviewText") is None
            click("backgroundJobTab_stdout")
            (job_dir / "emit-bare").touch()
            wait(lambda: "\n" + preview_name + "\n" in text.property("text"), "unprefixed filename in running stdout")
            QTest.qWait(80)
            check_reference(preview_name, preview_name, preview_content, "bare-python.png")
            (job_dir / "emit-relative").touch()
            wait(lambda: all(line in text.property("text") for line in [relative_name, *ordinary_logs]),
                 "relative path and ordinary log lines in stdout")
            QTest.qWait(80)
            assert not set(ordinary_logs).intersection(references()), references()
            check_reference(relative_name, relative_name, text_content, "relative-text.png")
            flick = find("backgroundJobConsole")
            jump = find("backgroundJobJumpToLatest", visible=False)
            wait(lambda: flick.property("atYEnd") and flick.property("contentHeight") > flick.height(), "scrollable stdout at tail")
            flashes = []
            jump.visibleChanged.connect(lambda: flashes.append(jump.isVisible()))
            original = text.property("text")
            wait(lambda: len(text.property("text")) > len(original) + 55 and flick.property("atYEnd"), "several live updates at the tail")
            assert not flashes, ("jump button changed while following output", flashes)
            viewport_height = flick.height()
            wheel(flick, 3)
            wait(jump.isVisible, "scrolling up shows jump to latest")
            flashes.clear()
            original = text.property("text")
            position = flick.property("contentY")
            wait(lambda: len(text.property("text")) > len(original) + 55, "stdout grows while browsing")
            assert jump.isVisible() and abs(flick.property("contentY") - position) <= 1, (
                jump.isVisible(), position, flick.property("contentY"), flick.height(), flashes,
            )
            assert not flashes and flick.height() == viewport_height
            click("backgroundJobJumpToLatest")
            wait(lambda: flick.property("atYEnd") and not jump.isVisible(), "jump resumes following")
            flashes.clear()
            original = text.property("text")
            wait(lambda: len(text.property("text")) > len(original) + 55 and flick.property("atYEnd"), "follow holds after jumping")
            assert not flashes, ("jump button changed after resuming", flashes)
            click("backgroundJobTab_stderr")
            wait(lambda: "optional cache unavailable" in text.property("text"), "stderr")
            (job_dir / "emit-partial").touch()
            wait(lambda: text.property("text").endswith(markdown_name), "running stderr has unterminated filename")
            QTest.qWait(100)
            assert markdown_name not in references(), "incomplete running line was treated as a path"
            click("backgroundJobTab_stdin")
            assert text.property("text") == seed_input + "\n"
            click("backgroundJobStreamText")
            QTest.keyClick(window, Qt.Key_T)
            assert text.property("text") == seed_input + "\n"
            click("backgroundJobTab_stdout")
            QTest.qWait(80)
            assert window.grabWindow().save(str(output / "stdout.png"))
            assert (job_dir / preview_name).read_text(encoding="utf-8") == preview_content
            if show:
                (output / "preview.pid").write_text(str(os.getpid()), encoding="utf-8")
                return app.exec()
            (job_dir / finish_name).touch()
            wait(lambda: "build: complete" in text.property("text"), "final stdout")
            wait(lambda: not backend.backgroundJobs, "active badge hidden")
            wait(lambda: "退出码 0" in find("backgroundJobState").property("text"), "recorded exit status")
            assert find("backgroundJobStreamText") is not None
            click("backgroundJobTab_stderr")
            assert text.property("text").endswith(markdown_name), "the final line must still lack a newline"
            QTest.qWait(200)
            check_reference(markdown_name, markdown_name, markdown_content, "final-markdown.png")
            assert not reference_failures, reference_failures
            QTest.keyClick(window, Qt.Key_Escape)
            wait(lambda: find("backgroundJobStreamText") is None, "Escape closes the console")
            assert not warnings, warnings
            print("BACKGROUND_JOB_DETAILS_UI_OK: stable live scrolling, actual stdin/stderr, final output and read-only controls")
        finally:
            window.hide()
            backend.close()
            import shiboken6
            shiboken6.delete(engine)
            app.processEvents()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


with TemporaryDirectory(prefix="umeko-background-job-details-") as directory:
    sys.exit(run(Path(directory)))
