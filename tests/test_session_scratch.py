"""Run the prepared Pi session and command host without a model or desktop."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Timer
import unittest

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "runtime/releases/coding-1.5.2/bridge.mjs"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class SessionScratchTest(unittest.TestCase):
    def test_session_shell_and_shutdown(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="Pi 中文 "))).resolve()
        repo = root / "workspace"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, creationflags=HIDDEN)
        (repo / "_repro.py").write_bytes(b"original")
        data = root / "profile data"
        host = ROOT / "build/command-host" / ("umeko-command-host.exe" if os.name == "nt" else "umeko-command-host")
        env = dict(os.environ, UMEKO_DATA_DIR=str(data), PI_SKIP_VERSION_CHECK="1",
                   PI_CODING_AGENT_DIR=str(data / "agent"), UMEKO_COMMAND_HOST=str(host),
                   UMEKO_SCRATCH_DIR=str(repo))
        command = 'printf bash > "$UMEKO_SCRATCH_DIR/bash.txt"'
        if os.name == "nt":
            command += """ && powershell.exe -NoProfile -NonInteractive -Command '[IO.File]::WriteAllText((Join-Path $env:UMEKO_SCRATCH_DIR "ps.txt"), "powershell")'"""
        payload = dict(type="prompt", text="!" + command, workspace=str(repo), defaultCwd=str(repo),
                       dataDir=str(data), agentDir=env["PI_CODING_AGENT_DIR"], sessionDir=str(data / "sessions"),
                       model="local", models=[{"id": "local"}], agent={"safeMode": True},
                       gateway="http://127.0.0.1:1/", token="local")
        with subprocess.Popen([shutil.which("node"), BRIDGE], env=env, cwd=ROOT, creationflags=HIDDEN,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8") as worker:
            deadline = Timer(60, worker.kill)
            deadline.start()
            try:
                def submit(message):
                    worker.stdin.write(json.dumps(message) + "\n")
                    worker.stdin.flush()
                    events = []
                    for line in worker.stdout:
                        event = json.loads(line)
                        self.assertNotEqual(event["type"], "error", event)
                        events.append(event)
                        if event["type"] == "done":
                            return events
                    self.fail("Bridge exited before completion")

                events = submit(payload)
                scratch, = (data / "tmp/session-scratch").iterdir()
                self.assertFalse(scratch.resolve().is_relative_to(repo))
                self.assertTrue((scratch / "bash.txt").exists(), str(events)[-1800:])
                self.assertEqual((scratch / "bash.txt").read_bytes(), b"bash")
                if os.name == "nt":
                    self.assertEqual((scratch / "ps.txt").read_bytes(), b"powershell")
                events = submit(dict(type="prompt", text="!mkdir -p src .umeko/shims && touch src/feature.py .umeko/shims/foo.py"))
                hints = [e["message"] for e in events if e["type"] == "notice" and "untracked" in e["message"]]
                self.assertEqual(hints, ['Review new untracked temporary files: ".umeko/shims/foo.py"'])
                submit(dict(type="new"))
                self.assertFalse(scratch.exists())
                replacement, = (data / "tmp/session-scratch").iterdir()
                self.assertNotEqual(replacement, scratch)
                worker.stdin.write('{"type":"shutdown"}\n')
                worker.stdin.flush()
                self.assertEqual(worker.wait(timeout=15), 0)
            finally:
                deadline.cancel()
                if worker.poll() is None:
                    worker.kill()
        self.assertFalse(replacement.exists())
        self.assertEqual((repo / "_repro.py").read_bytes(), b"original")
        self.assertEqual({p.relative_to(repo).as_posix() for p in repo.rglob("*")
                          if p.is_file() and ".git" not in p.parts},
                         {"_repro.py", "src/feature.py", ".umeko/shims/foo.py"})
