"""Windows process-tree coverage for the resident command host."""
import base64
import contextlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

from tests.test_windows_desktop_job import ROOT, _wait_json


HOST_PYTHON = getattr(sys, "_base_executable", sys.executable)


@unittest.skipUnless(sys.platform == "win32", "requires Windows Job Objects")
class WindowsCommandHostTests(unittest.TestCase):
    def test_legacy_host_wire_format(self):
        with tempfile.TemporaryDirectory(prefix="umeko-legacy-host-") as directory:
            with subprocess.Popen([HOST_PYTHON, str(ROOT / "main.py"), "--umeko-bash-job"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=directory,
                                  creationflags=subprocess.CREATE_NO_WINDOW) as proc:
                try:
                    request = {"cwd": directory, "args": [HOST_PYTHON, "-c",
                               "import sys; sys.stdout.buffer.write(b'legacy')"]}
                    proc.stdin.write(json.dumps(request).encode() + b"\n")
                    proc.stdin.flush()
                    proc.wait(5)
                    ready, encoded, result = proc.stdout.read().splitlines()
                    pid = json.loads(ready)["pid"]
                    self.assertEqual(ready, f'{{"pid": {pid}, "ppid": {proc.pid}}}'.encode())
                    self.assertEqual(encoded, json.dumps({"output": base64.b64encode(b"legacy").decode()}).encode())
                    self.assertEqual(result, b'{"exitCode": 0, "cleanup": "done", "remaining": []}')
                    self.assertEqual(proc.returncode, 0)
                finally:
                    if proc.poll() is None:
                        proc.kill()

    def test_killing_node_reaps_resident_host_and_two_command_trees(self):
        from app.bash_job_windows import wait_process
        from app.windows_job import close_handle, expect, open_process

        with tempfile.TemporaryDirectory(prefix="umeko-host-pi-") as directory, contextlib.ExitStack() as stack:
            root = Path(directory)
            marker = root / "pids.json"
            python = json.dumps(HOST_PYTHON)
            process_tree = """
import json, os, subprocess, sys, time
child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                         creationflags=subprocess.CREATE_NO_WINDOW)
print(json.dumps([os.getpid(), child.pid]), flush=True)
time.sleep(60)
"""
            script = f"""
import {{ launchCommand }} from {json.dumps((ROOT / 'runtime/command-process.mjs').as_uri())};
import {{ readFile, writeFile }} from "node:fs/promises";
import {{ setTimeout as delay }} from "node:timers/promises";
const host = {python}, cwd = {json.dumps(directory)};
const run = async i => {{
  const logPath = cwd + "/output-" + i;
  const command = launchCommand({{ host, hostScript: {json.dumps(str(ROOT / 'main.py'))},
    file: host, fileArgs: ["-c", {json.dumps(process_tree)}], cwd,
    logPath, errPath: logPath + ".stderr", env: process.env }});
  const {{ ppid }} = await command.ready;
  while (true) {{
    try {{ return [ppid, ...JSON.parse(await readFile(logPath, "utf8"))]; }}
    catch {{ await delay(25); }}
  }}
}};
await writeFile({json.dumps(str(marker))}, JSON.stringify(await Promise.all([run(1), run(2)])));
"""
            proc = subprocess.Popen(["node", "--input-type=module", "-e", script], cwd=directory,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            stack.callback(proc.wait, 5)
            stack.callback(lambda: proc.poll() is None and proc.kill())
            pids = _wait_json(marker, timeout=15, process=proc)
            self.assertIsNotNone(pids, "Node did not start both command trees")
            self.assertEqual(pids[0][0], pids[1][0])
            with contextlib.ExitStack() as process_handles:
                handles = {}
                for pid in set(pids[0] + pids[1]):
                    handle = expect(open_process(0x00100000, False, pid))  # SYNCHRONIZE
                    process_handles.callback(close_handle, handle)
                    self.assertEqual(wait_process(handle, 0), 258, f"PID {pid} exited early")
                    handles[pid] = handle

                proc.kill()
                proc.wait(5)
                # One shared deadline for the host and all four descendants.
                deadline = time.monotonic() + 5
                for pid, handle in handles.items():
                    remaining = max(0, int((deadline - time.monotonic()) * 1000))
                    self.assertEqual(wait_process(handle, remaining), 0, f"PID {pid} is still alive")
