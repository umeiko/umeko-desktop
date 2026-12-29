import test from "node:test";
import assert from "node:assert/strict";
import childProcess, { execFileSync, spawn, spawnSync } from "node:child_process";
import { syncBuiltinESMExports } from "node:module";
import { once } from "node:events";
import { createServer } from "node:http";
import { mkdtemp, mkdir, readFile, readdir, stat, writeFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createBackgroundJobsExtension, createJobManager } from "../runtime/background-jobs.mjs";
import { closeCommandHost } from "../runtime/command-process.mjs";
import { blockedProcessCommand } from "../runtime/process-guard.mjs";
import { createSubagentExtension } from "../runtime/subagents.mjs";

test.after(closeCommandHost);

test("failed direct launches leave no jobs or orphan logs", async t => {
  const jobs = await createJobManager();
  t.after(() => jobs.dispose({ removeDirectory: true }));
  for (const shell of [join(jobs.directory, "missing.exe"), "bad\0path"]) {
    await assert.rejects(jobs.start({ command: "echo test", shellConfig: { shell, args: [] } }));
    assert.deepEqual(jobs.list(), []);
    assert.deepEqual(await readdir(jobs.directory), []);
  }
});

const quote = value => `'${String(value).replace(/'/g, `'\\''`)}'`;
const nodeCommand = code => `${quote(process.execPath.replaceAll("\\", "/"))} -e ${quote(code)}`;

test("Windows command pages preserve a complete GB18030 character on both streams", { skip: process.platform !== "win32" }, async () => {
  const jobs = await createJobManager();
  try {
    for (const boundary of [20_000, 65_536]) {
      for (const bytesBeforeBoundary of [1, 2, 3]) {
        const padding = boundary - bytesBeforeBoundary - 2;
        const command = "const bytes = Buffer.concat([" +
          "Buffer.from('d6d0', 'hex'), Buffer.alloc(" + padding + ", 97), Buffer.from('95328236cec4', 'hex')]);" +
          "process.stdout.write(bytes); process.stderr.write(bytes);";
        const expected = "中" + "a".repeat(padding) + "𠀀文";
        for (const { shellName, outputEncoding } of [
          { shellName: "powershell", outputEncoding: "gbk" },
          { shellName: "powershell" },
          { shellName: "bash" },
        ]) {
          const job = await jobs.start({ command, shellName, outputEncoding,
            shellConfig: { shell: process.execPath, args: ["-e"] } });
          assert.equal((await jobs.wait(job.id)).exitCode, 0);
          const first = await jobs.read(job.id, { maxBytes: boundary });
          assert.equal(first.stdoutOffset, boundary - bytesBeforeBoundary);
          assert.equal(first.stderrOffset, first.stdoutOffset);
          const rest = await jobs.read(job.id, { stdoutOffset: first.stdoutOffset, stderrOffset: first.stderrOffset });
          assert.equal(first.stdout + rest.stdout, expected);
          assert.equal(first.stderr + rest.stderr, expected);
          assert.equal(rest.hasMore, false);
        }
      }
    }
  } finally {
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("Windows command output keeps UTF-8 fallback and honors explicit GBK", { skip: process.platform !== "win32" }, async () => {
  const jobs = await createJobManager();
  const utf8 = Buffer.from("e4b8ade69687ffe6b58be8af95c061", "hex");
  const gbk = Buffer.from("d6d0".repeat(12_000) + "ff" + "cec4".repeat(12_000), "hex");
  try {
    for (const [bytes, outputEncoding, expected] of [
      [utf8, undefined, "中文�测试�a"],
      [gbk, undefined, "中".repeat(10_000) + gbk.subarray(20_000).toString("utf8")],
      [gbk, "gbk", "中".repeat(12_000) + "�" + "文".repeat(12_000)],
    ]) {
      const expression = bytes === gbk ? "'d6d0'.repeat(12000) + 'ff' + 'cec4'.repeat(12000)" : JSON.stringify(bytes.toString("hex"));
      const command = "const bytes = Buffer.from(" + expression + ", 'hex');" +
        "process.stdout.write(bytes); process.stderr.write(bytes);";
      const job = await jobs.start({ command,
        shellName: "powershell", outputEncoding, shellConfig: { shell: process.execPath, args: ["-e"] } });
      assert.equal((await jobs.wait(job.id)).exitCode, 0);
      const first = await jobs.read(job.id, { maxBytes: 20_000 });
      const rest = await jobs.read(job.id, { stdoutOffset: first.stdoutOffset, stderrOffset: first.stderrOffset });
      assert.equal(first.stdout + rest.stdout, expected);
      assert.equal(first.stderr + rest.stderr, expected);
      assert.equal(rest.stdoutOffset, bytes.length);
      assert.equal(rest.stderrOffset, bytes.length);
      assert.equal(rest.hasMore, false);
      assert.deepEqual(await readFile(job.stdoutPath), bytes);
      assert.deepEqual(await readFile(job.stderrPath), bytes);
    }
  } finally {
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("child disposal stops a running job and removes its populated log directory", async () => {
  const jobs = createBackgroundJobsExtension();
  const handlers = new Map();
  const childHooks = new Map();
  const ctx = { sessionManager: { getSessionId: () => "child" } };
  jobs.childExtension({ on: (name, handler) => childHooks.set(name, handler), registerTool() {} });
  childHooks.get("session_start")({}, ctx);
  const adapter = createSubagentExtension({
    emit() {},
    loadPackage: async () => ({ factory() {} }),
    childSessionFinished: id => jobs.dispose(id, { removeDirectory: true }),
  });
  const child = await jobs.getManager("child");
  try {
    const sibling = await jobs.getManager("sibling");
    const job = await child.start({ background: true,
      command: nodeCommand("console.log('child-log-ready', process.pid); setInterval(()=>{},1000)") });
    let processId;
    for (let attempt = 0; attempt < 200 && !processId; attempt++) {
      const output = await child.read(job.id);
      processId = Number(output.stdout.match(/child-log-ready (\d+)/)?.[1]);
      if (!processId) await new Promise(resolve => setTimeout(resolve, 25));
    }
    assert.ok(processId, "the running background process wrote its PID to the log");
    assert.ok((await stat(job.stdoutPath)).size > 0);
    process.kill(processId, 0);
    await adapter.extension({
      on() {},
      events: {
        on(name, handler) {
          handlers.set(name, handler);
          return () => handlers.delete(name);
        },
      },
    });
    // The community package awaits session_shutdown before publishing disposal.
    await childHooks.get("session_shutdown")({}, ctx);
    await handlers.get("subagents:child:disposed")({ sessionId: "child" });
    assert.throws(() => process.kill(processId, 0), { code: "ESRCH" });
    await assert.rejects(stat(child.directory), { code: "ENOENT" });
    assert.equal((await stat(sibling.directory)).isDirectory(), true);
  } finally {
    adapter.dispose();
    await jobs.disposeAll();
    await rm(child.directory, { recursive: true, force: true });
  }
});

test("child log deletion retries at shutdown after a Windows file handle closes", {
  skip: process.platform !== "win32", timeout: 20000,
}, async () => {
  const jobs = createBackgroundJobsExtension();
  const child = await jobs.getManager("child");
  const log = join(child.directory, "output.log");
  await writeFile(log, "retained output");
  const holder = spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command",
    "$handle = [IO.File]::OpenRead($env:UMEKO_TEST_LOCKED_LOG); try { [Console]::WriteLine('ready'); $null = [Console]::ReadLine() } finally { $handle.Dispose() }"],
  { env: { ...process.env, UMEKO_TEST_LOCKED_LOG: log }, windowsHide: true, stdio: ["pipe", "pipe", "inherit"] });
  const exited = once(holder, "exit");
  try {
    const [line] = await once(holder.stdout, "data");
    assert.equal(line.toString().trim(), "ready");
    await assert.rejects(jobs.dispose("child", { removeDirectory: true }), { code: /^(?:EBUSY|EPERM|EACCES)$/ });
    assert.equal(await readFile(log, "utf8"), "retained output");
    holder.stdin.end("release\n");
    assert.deepEqual(await exited, [0, null]);
    assert.deepEqual(await jobs.disposeAll(), [{ status: "fulfilled", value: undefined }]);
    await assert.rejects(stat(child.directory), { code: "ENOENT" });
    assert.deepEqual(await jobs.disposeAll(), []);
  } finally {
    if (holder.exitCode === null) holder.stdin.end();
    await exited;
    await jobs.disposeAll();
    await rm(child.directory, { recursive: true, force: true });
  }
});

test("process guard blocks image-name and bulk kills, permits explicit positive PIDs", () => {
  const blocked = [
    "taskkill /F /IM python.exe", "taskkill.exe //IM node.exe //F", "taskkill /PID 123 /FI STATUS eq RUNNING",
    "taskkill /PID * /T /F", "taskkill /F", 'powershell -Command "Stop-Process -Name python -Force"',
    "Stop-Process python", "Get-Process python | Stop-Process", "gps node | spps",
    "pkill -f python", "killall node", "tskill python", "kill 0", "kill -1", "kill -9 -123",
    "kill -s KILL 0", "kill -- -1", "wmic process where name=python.exe delete",
    'wmic process where "(name=\'python.exe\')" delete', "wmic process delete",
  ];
  for (const command of blocked) assert.ok(blockedProcessCommand(command), command);
  const allowed = ["printf hello", "taskkill /PID 123 /T /F", "taskkill //PID 123 //T //F",
    "kill 123", "kill -9 123", "kill -s TERM 123", "kill -- 123", "Stop-Process -Id 123 -Force",
    "Get-Process -Id 123 | Stop-Process", "wmic process where processid=123 delete"];
  for (const command of allowed) assert.equal(blockedProcessCommand(command), undefined, command);
});

test("new guard case: one positive PID with redirection stays allowed; multiple PIDs are bulk", () => {
  for (const command of ["taskkill /PID 123 /T /F 2>/dev/null", "taskkill /PID 123 /T /F 2>&1",
    "kill -9 123 >/dev/null 2>&1", 'Stop-Process -Id 123 -Force > "output log.txt"']) {
    assert.equal(blockedProcessCommand(command), undefined, command);
  }
  for (const command of ["taskkill /PID 123 /PID 456 /F", "kill 123 456", "kill -s TERM 123 456",
    "Stop-Process -Id 123,456", "Stop-Process -Id 123 -Id 456", "taskkill /PID 123 /IM node.exe 2>/dev/null",
    "taskkill /PID 123 /F 2>/dev/null; pkill python"]) assert.ok(blockedProcessCommand(command), command);
});

test("guard allows literal arguments instead of treating them as executables", () => {
  for (const command of ["rg -n 'kill' runtime", "git commit -m 'fix kill handling'",
    "printf '%s\\n' 'pkill'", "echo taskkill", "echo 'pkill; killall node' | cat",
    'bash -c "echo taskkill"', `sh -c "printf '%s' 'pkill'"`,
    `powershell -Command "Write-Output 'Stop-Process -Name x'"`, "cmd /c echo taskkill"]) {
    assert.equal(blockedProcessCommand(command), undefined, command);
  }
});

test("guard follows command positions across operators and nested shell strings", () => {
  for (const command of ['bash -c "pkill python"', "sh -c 'killall node'",
    'bash -lc "echo ok; pkill python"', 'powershell -Command "Stop-Process -Name python"',
    "cmd /c taskkill /IM python.exe /F", 'wmic process where name="python.exe" delete',
    "echo ok | pkill python", "echo ok; killall node", "echo ok && taskkill /IM python.exe",
    "echo ok || Stop-Process -Name python", "Get-Process python | Stop-Process"]) {
    assert.ok(blockedProcessCommand(command), command);
  }
  for (const command of ['bash -c "kill -9 1234"', "cmd /c taskkill /PID 1234 /F",
    'powershell -Command "Stop-Process -Id 1234"']) {
    assert.equal(blockedProcessCommand(command), undefined, command);
  }
});

test("guard follows execution wrappers and real newlines while retaining literal arguments", () => {
  for (const command of ['sudo pkill -f node','sudo -n pkill node','sudo -u root -- killall node',
    'env CI=1 killall node','env -u CI pkill node','nohup pkill node','nice -n 10 killall node',
    'command pkill node','echo ready\npkill node','echo ready # a comment\npkill node',
    'echo ready\r\nkillall node',"cat <<'EOF'\nliteral text\nEOF\npkill node"]) assert.ok(blockedProcessCommand(command),command);
  for (const command of ['sudo kill -9 1234','env CI=1 kill 1234','command -v pkill',
    'echo "first\npkill node"',"printf '%s' 'first\nkillall node'",'echo ok \\\npkill node',
    'echo "sudo pkill node"','kill -0 1234',"cat <<'EOF'\npkill node\nEOF\necho done",
    'cat <<-EOF\n\tkillall node\n\tEOF\necho done']) assert.equal(blockedProcessCommand(command),undefined,command);
});

test("tool-call guard covers all bundled command tools, including native PowerShell", () => {
  const handlers = new Map();
  createBackgroundJobsExtension().extension({ on: (name, handler) => handlers.set(name, handler), registerTool() {} });
  const hook = handlers.get("tool_call");
  for (const toolName of ["bash", "powershell", "background_job"]) {
    const input = command => ({ command, ...(toolName === "background_job" ? { action: "start" } : {}) });
    for (const command of ["Stop-Process -Name python -Force", "Get-Process x | Stop-Process"]) {
      assert.equal(hook({ toolName, input: input(command) }).block, true, `${toolName}: ${command}`);
    }
    for (const command of ["Stop-Process -Id 1234", "Write-Output 'Stop-Process -Name x'"]) {
      assert.equal(hook({ toolName, input: input(command) }), undefined, `${toolName}: ${command}`);
    }
  }
  assert.equal(hook({ toolName: "powershell", parentToolCallId: "codemode-parent",
    input: { command: "Stop-Process -Name python" } }).block, true);
  assert.equal(hook({ toolName: "powershell", input: {
    command: `& 'C:\\Windows\\System32\\taskkill.exe' /IM python.exe /F` } }).block, true);
  assert.equal(hook({ toolName: "powershell", input: {
    command: `& 'C:\\Windows\\System32\\taskkill.exe' /PID 1234 /F` } }), undefined);
  assert.equal(hook({ toolName: "background_job", input: { action: "read", command: "pkill x" } }), undefined);
});

test("real background lifecycle: deadline, exit status, distinct files and byte cursors", async () => {
  const jobs = await createJobManager();
  try {
    const command = nodeCommand("console.log('first'); console.error('problem'); setTimeout(()=>{console.log('last'); process.exit(7)}, 450)");
    const [first, second] = await Promise.all([jobs.start({ command }), jobs.start({ command })]);
    assert.notEqual(first.id, second.id);
    assert.notEqual(first.stdoutPath, second.stdoutPath);
    assert.notEqual(first.stderrPath, second.stderrPath);
    assert.notEqual(first.stdoutPath, first.stderrPath);
    assert.equal(first.status, "running");
    const timeout = await jobs.wait(first.id, { timeoutMs: 1 });
    assert.equal(timeout.timedOut, true);
    assert.equal(timeout.status, "running");
    const done = await jobs.wait(first.id, { timeoutMs: 10000 });
    assert.equal(done.exitCode, 7);
    assert.equal(done.status, "failed");
    assert.equal(done.timedOut, false);
    const head = await jobs.read(first.id, { maxBytes: 5 });
    assert.equal(head.stdout, "first");
    assert.equal(head.stderr, "probl");
    const rest = await jobs.read(first.id, head);
    assert.equal(head.stdout + rest.stdout, "first\nlast\n");
    assert.equal(head.stderr + rest.stderr, "problem\n");
    const tail = await jobs.read(first.id, rest);
    assert.equal(tail.stdout, ""); assert.equal(tail.stderr, "");
    assert.equal(tail.stdoutOffset, rest.stdoutOffset);
    assert.equal(await readFile(first.stdoutPath, "utf8"), "first\nlast\n");
    assert.equal(await readFile(first.stderrPath, "utf8"), "problem\n");
    await jobs.wait(second.id, { timeoutMs: 10000 });
    const success = await jobs.start({ command: "printf complete" });
    assert.equal((await jobs.wait(success.id, { timeoutMs: 10000 })).exitCode, 0);
    assert.equal(jobs.status(success.id).status, "completed");
    await assert.rejects(jobs.kill("not-owned"), /Unknown/);
    assert.equal(jobs.list().length, 3);
  } finally {
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("Windows standalone disposal waits for the last stderr handle after job exit", {
  skip: process.platform !== "win32", timeout: 15_000,
}, async () => {
  const jobs = await createJobManager({ getBashConfig: () => ({ shell: process.execPath, args: ["-e"] }) });
  const job = await jobs.start({ command: "setInterval(() => {}, 1000)" });
  // Hold a real non-delete-sharing handle beyond the host's exit report.
  const holder = spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", [
    "$file = [IO.File]::Open($env:UMEKO_TEST_LOG, 'Open', 'Read', 'ReadWrite')",
    "try { [Console]::WriteLine('ready'); $null = [Console]::ReadLine() } finally { $file.Dispose() }",
  ].join("; ")], { env: { ...process.env, UMEKO_TEST_LOG: job.stderrPath }, windowsHide: true });
  const exited = once(holder, "close");
  let release;
  try {
    await once(holder.stdout, "data");
    release = setTimeout(() => holder.stdin.end("release\n"), 200);
    await jobs.dispose();
    assert.throws(() => process.kill(job.pid, 0), { code: "ESRCH" });
    await rm(job.stderrPath);
  } finally {
    clearTimeout(release);
    if (!holder.stdin.writableEnded) holder.stdin.end();
    await exited;
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true, maxRetries: 3 });
  }
});

test("kill by job ID stops only its owned tree; session disposal leaves another manager alone", async () => {
  const directory = await mkdtemp(join(tmpdir(), "umeko-job-test-"));
  const fixture = join(directory, "tree.cjs"), marker = join(directory, "tree-stopped.txt");
  // Grandchild would write a marker after the kill if tree termination failed.
  await writeFile(fixture, `const {spawn}=require('node:child_process');
const child=spawn(process.execPath,['-e',${JSON.stringify(`setTimeout(()=>require('node:fs').writeFileSync(${JSON.stringify(marker)},'still alive'),1500);setInterval(()=>{},1000)`)}],{stdio:'ignore',windowsHide:true});
console.log(child.pid);setInterval(()=>{},1000);`);
  const jobs = await createJobManager(), other = await createJobManager();
  try {
    const tree = await jobs.start({ command: `${quote(process.execPath.replaceAll("\\", "/"))} ${quote(fixture.replaceAll("\\", "/"))}` });
    const survivor = await other.start({ command: nodeCommand("setInterval(()=>{},1000)") });
    // Wait for actual grandchild creation using bounded new-output reads.
    let childPid;
    const deadline = Date.now() + 5000;
    while (!childPid && Date.now() < deadline) {
      const output = await jobs.read(tree.id);
      childPid = Number(output.stdout.trim());
      if (!childPid) await new Promise(resolve => setTimeout(resolve, 25));
    }
    assert.ok(Number.isInteger(childPid) && childPid > 0);
    assert.equal((await jobs.kill(tree.id)).status, "killed");
    // kill waits for the owning process; descendants can observe SIGKILL a
    // scheduler tick later. Still require their actual exit within a bound.
    let childStopped = false;
    const stoppedDeadline = Date.now() + 5000;
    while (!childStopped && Date.now() < stoppedDeadline) {
      try {
        process.kill(childPid, 0);
        // Linux can retain a terminated orphan until init reaps it. A zombie
        // has exited even though signal 0 still finds its process-table row.
        if (process.platform === "linux") childStopped = /^\d+ \(.*\) Z /.test(await readFile(`/proc/${childPid}/stat`, "utf8"));
      } catch (error) {
        if (!['ESRCH', 'ENOENT'].includes(error.code)) throw error;
        childStopped = true;
      }
      if (!childStopped) await new Promise(resolve => setTimeout(resolve, 25));
    }
    assert.ok(childStopped, "Owned child is still alive after stopping its tree");
    const ownSecond = await jobs.start({ command: nodeCommand("setInterval(()=>{},1000)") });
    await jobs.dispose();
    assert.equal(jobs.status(ownSecond.id).status, "killed");
    assert.equal((await other.wait(survivor.id, { timeoutMs: 1 })).status, "running");
    await assert.rejects(jobs.start({ command: "printf closed" }), /closed/);
  } finally {
    await jobs.dispose(); await other.dispose();
    const cleanup = { recursive: true, force: true, maxRetries: process.platform === "win32" ? 3 : 0 };
    await rm(directory, cleanup);
    await rm(jobs.directory, cleanup);
    await rm(other.directory, cleanup);
  }
});

for (const withWriter of [false, true]) {
  test(`Windows disposal after root exit ${withWriter ? "reaps an orphaned writer" : "accepts an empty tree"}`, {
    skip: process.platform !== "win32", timeout: 15000,
  }, async () => {
    const shell = process.env.UMEKO_TEST_PYTHON || execFileSync("py.exe", ["-3", "-c", "import sys; print(sys.executable)"],
      { windowsHide: true, encoding: "utf8" }).trim();
    const cwd = await mkdtemp(join(tmpdir(), "umeko-tree-"));
    const jobs = await createJobManager({ cwd, getBashConfig: () => ({ shell, args: ["-c"] }) });
    const root = `
import subprocess, sys, time
from pathlib import Path
if ${withWriter ? "True" : "False"}:
    subprocess.run([sys.executable, "child.py"], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
while not Path("exit").exists():
    time.sleep(0.01)
`;
    let pid;
    try {
      await writeFile(join(cwd, "child.py"), `
import os, subprocess, sys, time
if len(sys.argv) == 1:
    subprocess.Popen([sys.executable, __file__, "write"], creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
else:
    with open("writer", "w") as f:
        print(os.getpid(), file=f)
        while True:
            print(".", end="", flush=True, file=f)
            time.sleep(0.01)
`);
      const job = await jobs.start({ command: root });
      if (withWriter) {
        for (let i = 0; i < 200 && !pid; i++) {
          const data = await readFile(join(cwd, "writer"), "utf8").catch(() => "");
          if (data.includes(".")) pid = Number(data.split("\n")[0]);
          else await new Promise(resolve => setTimeout(resolve, 20));
        }
        assert.ok(pid, (await jobs.read(job.id)).stderr);
        process.kill(pid, 0);
      }
      // Keep Node from receiving exit notifications until the OS has lost the root PID.
      const wait = spawnSync(process.execPath, ["-e", `
        require("node:fs").writeFileSync("exit", "");
        setInterval(() => {
          try { process.kill(${job.pid}, 0); }
          catch (error) { process.exit(error.code === "ESRCH" ? 0 : 1); }
        }, 10);
      `], { cwd, windowsHide: true, timeout: 5000 });
      assert.equal(wait.status, 0, wait.stderr?.toString());
      assert.equal(jobs.status(job.id).status, "running");
      await jobs.dispose({ removeDirectory: true });
      if (pid) assert.throws(() => process.kill(pid, 0), { code: "ESRCH" });
      pid = undefined;
      await assert.rejects(stat(jobs.directory), { code: "ENOENT" });
    } finally {
      if (pid) { try { process.kill(pid); } catch {} }
      await jobs.dispose().catch(() => {});
      await rm(cwd, { recursive: true, force: true, maxRetries: 5 });
      await rm(jobs.directory, { recursive: true, force: true });
    }
  });
}

test("Windows standalone disposal keeps logs if the host misses its three-second stop deadline", {
  skip: process.platform !== "win32", timeout: 15000,
}, async t => {
  await closeCommandHost();
  const originalSpawn = spawn;
  const hook = t.mock.method(childProcess, "spawn", (...args) => {
    const host = originalSpawn(...args);
    const write = host.stdin.write.bind(host.stdin);
    // Leave the real job running, as if the resident host never received stop.
    host.stdin.write = (line, ...rest) => JSON.parse(line).type === "stop" || write(line, ...rest);
    return host;
  });
  syncBuiltinESMExports();
  const jobs = await createJobManager({ getBashConfig: () => ({ shell: process.execPath, args: ["-e"] }) });
  try {
    const job = await jobs.start({ command: "setInterval(() => {}, 1000)" });
    const start = performance.now();
    await assert.rejects(jobs.dispose({ removeDirectory: true }), /Could not stop all background jobs/);
    assert.ok(performance.now() - start >= 2900);
    process.kill(job.pid, 0);
    await stat(job.stdoutPath);
  } finally {
    hook.mock.restore();
    syncBuiltinESMExports();
    await closeCommandHost();
    await rm(jobs.directory, { recursive: true, force: true, maxRetries: 5 });
  }
});

test("a finished child releases its jobs and logs without affecting another session", async () => {
  const extension = createBackgroundJobsExtension();
  const child = await extension.getManager("child");
  const parent = await extension.getManager("parent");
  try {
    const job = await child.start({ command: nodeCommand("setInterval(()=>{},1000)") });
    const survivor = await parent.start({ command: nodeCommand("setInterval(()=>{},1000)") });
    const stopped = extension.dispose("child", { removeDirectory: true });
    const resumed = extension.getManager("child");
    await stopped;
    assert.equal(child.status(job.id).status, "killed");
    await assert.rejects(stat(child.directory), { code: "ENOENT" });
    assert.equal(parent.status(survivor.id).status, "running");
    assert.ok((await stat(parent.directory)).isDirectory());
    assert.notEqual((await resumed).directory, child.directory);
  } finally {
    await Promise.allSettled([extension.dispose("child", { removeDirectory: true }),
      extension.dispose("parent", { removeDirectory: true })]);
  }
});

test("new byte-cursor case: a one-byte page preserves multibyte output", async () => {
  const jobs = await createJobManager();
  try {
    const job = await jobs.start({ command: nodeCommand("process.stdout.write('中文🙂x')") });
    await jobs.wait(job.id, { timeoutMs: 10000 });
    const first = await jobs.read(job.id, { maxBytes: 1 });
    assert.equal(first.stdout, "中"); assert.equal(first.stdoutOffset, 3);
    const second = await jobs.read(job.id, { ...first, maxBytes: 1 });
    assert.equal(second.stdout, "文"); assert.equal(second.stdoutOffset, 6);
    const third = await jobs.read(job.id, { ...second, maxBytes: 1 });
    assert.equal(third.stdout, "🙂"); assert.equal(third.stdoutOffset, 10);
    const last = await jobs.read(job.id, third);
    assert.equal(last.stdout, "x"); assert.equal(last.stdoutOffset, 11);
  } finally {
    await jobs.dispose(); await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("UTF-8 cursors and monitor gaps keep whole graphemes", async () => {
  const jobs = await createJobManager({ getBashConfig: () => ({ shell: process.execPath, args: ["-e"] }) });
  try {
    for (const cluster of ["👩‍💻", "👍🏽", "🇯🇵", "👨‍👩‍👧‍👦", "e\u0301"]) {
      const command = 'process.stdout.write(' + JSON.stringify(cluster) + ' + "Z".repeat(32767))';
      const { id } = await jobs.start({ command, background: true, outputEncoding: "utf8" });
      await jobs.wait(id, { timeoutMs: 10000 });
      const first = await jobs.read(id, { maxBytes: 1 });
      assert.equal(first.stdout, cluster);
      assert.equal(first.stdoutOffset, Buffer.byteLength(cluster));
      const monitor = await jobs.monitor(id, { initial: true });
      assert.equal(monitor.stdout, "Z".repeat(32767));
      assert.equal(monitor.stdoutOffset, Buffer.byteLength(cluster) + 32767);
    }
  } finally {
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

for (const [cluster, bytes] of [["e" + "\u0301".repeat(60), 121], ["👩‍".repeat(30) + "💻", 214]]) {
  test("tiny output page completes a " + bytes + "-byte grapheme", async () => {
    const jobs = await createJobManager({ getBashConfig: () => ({ shell: process.execPath, args: ["-e"] }) });
    try {
      const command = "process.stdout.write(" + JSON.stringify(cluster + "!") + ")";
      const { id } = await jobs.start({ command, background: true, outputEncoding: "utf8" });
      assert.equal((await jobs.wait(id)).status, "completed");
      const first = await jobs.read(id, { maxBytes: 2 });
      assert.equal(first.stdoutOffset, bytes);
      assert.equal(first.stdout, cluster);
      assert.equal(first.hasMore, true);
      const rest = await jobs.read(id, { stdoutOffset: first.stdoutOffset, maxBytes: 2 });
      assert.equal(rest.stdout, "!");
      assert.equal(rest.stdoutOffset, bytes + 1);
      assert.equal(rest.hasMore, false);
    } finally {
      await jobs.dispose();
      await rm(jobs.directory, { recursive: true, force: true });
    }
  });
}

test("an oversized grapheme cannot force an unbounded output page", async () => {
  const jobs = await createJobManager({ getBashConfig: () => ({ shell: process.execPath, args: ["-e"] }) });
  try {
    const command = "process.stdout.write('e' + '\\u0301'.repeat(524288))";
    const { id } = await jobs.start({ command, background: true, outputEncoding: "utf8" });
    assert.equal((await jobs.wait(id)).status, "completed");
    await assert.rejects(jobs.read(id, { maxBytes: 2 }), /grapheme exceeds maximum page size/);
  } finally {
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("completed output consumes incomplete or invalid UTF-8 instead of holding its cursor", async () => {
  const jobs = await createJobManager();
  try {
    for (const bytes of [[0xe9], [0xe9, 0x80], [0xff]]) {
      const job = await jobs.start({ outputEncoding: "utf8", command: nodeCommand(`process.stdout.write(Buffer.from(${JSON.stringify(bytes)}))`) });
      assert.equal((await jobs.wait(job.id, { timeoutMs: 10000 })).status, "completed");
      const output = await jobs.read(job.id, { maxBytes: 1 });
      assert.equal(output.stdout, "\ufffd");
      assert.equal(output.stdoutOffset, bytes.length);
      assert.equal(output.hasMore, false);
      const next = await jobs.read(job.id, output);
      assert.equal(next.stdout, "");
      assert.equal(next.stdoutOffset, bytes.length);
      assert.equal(next.hasMore, false);
    }
  } finally {
    await jobs.dispose(); await rm(jobs.directory, { recursive: true, force: true });
  }
});

for (const output of ["ready>", "?", "输入:", "e" + "\u0301".repeat(59), "e" + "\u0301".repeat(18000)]) {
  test("live prompt or extending tail, bytes " + Buffer.byteLength(output), async t => {
    const jobs = await createJobManager();
    t.after(() => jobs.dispose({ removeDirectory: true }));
    const marks = output.endsWith("\u0301");
    const expr = marks ? "'e'+'\\u0301'.repeat(" + (output.length - 1) + ")" : JSON.stringify(output);
    const job = await jobs.start({ stdinOpen: true, background: true, outputEncoding: "utf8",
      shellConfig: { shell: process.execPath, args: ["-e"] },
      command: "process.stdout.write(" + expr + ");process.stdin.once('data',()=>{" +
        (output.length > 1000 ? "process.stdout.write('\\u0301!');process.stdin.once('data',()=>process.exit(0))" :
          "process.exit(0)") + "})" });
    const deadline = Date.now() + 5000;
    const bytes = Buffer.byteLength(output);
    while ((await stat(job.stdoutPath)).size < bytes && Date.now() < deadline)
      await new Promise(resolve => setTimeout(resolve, 10));
    const live = await jobs.monitor(job.id, { initial: true });
    assert.equal(live.status, "running");
    assert.equal(live.stdout, marks ? "" : output);
    assert.equal(live.stdoutOffset, marks ? 0 : bytes);
    assert.equal(live.hasMore, marks);
    if (bytes > 32768) {
      await jobs.write(job.id, "extend\n");
      while ((await stat(job.stdoutPath)).size < bytes + 3 && Date.now() < deadline)
        await new Promise(resolve => setTimeout(resolve, 10));
      const next = await jobs.monitor(job.id, live);
      assert.equal(next.status, "running");
      assert.equal(next.stdout, "!");
      assert.equal(next.stdoutOffset, bytes + 3);
    }
    await jobs.write(job.id, "finish\n");
    assert.equal((await jobs.wait(job.id)).exitCode, 0);
    if (marks) {
      const flushed = await jobs.read(job.id, { ...live, maxBytes: 2 });
      assert.equal(flushed.stdout, output + (bytes > 32768 ? "\u0301" : ""));
    }
  });
}

test("running output holds an extending cluster until its boundary arrives", async t => {
  const jobs = await createJobManager();
  t.after(() => jobs.dispose({ removeDirectory: true }));
  const initial = "e" + "\u0301".repeat(59);
  const job = await jobs.start({ stdinOpen: true, background: true,
    shellConfig: { shell: process.execPath, args: ["-e"] },
    command: "process.stdout.write('e'+'\\u0301'.repeat(59));" +
      "process.stdin.once('data',()=>{process.stdout.write('\\u0301!');" +
      "process.stdin.once('data',()=>process.exit(0))})" });
  const deadline = Date.now() + 5000;
  while ((await stat(job.stdoutPath)).size < 119 && Date.now() < deadline)
    await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(await readFile(job.stdoutPath, "utf8"), initial);
  for (const maxBytes of [2, 119, 512]) {
    const first = await jobs.read(job.id, { maxBytes });
    assert.equal(first.status, "running");
    assert.equal(first.stdout, "");
    assert.equal(first.stdoutOffset, 0);
  }
  await jobs.write(job.id, "continue\n");
  while ((await stat(job.stdoutPath)).size < 122 && Date.now() < deadline)
    await new Promise(resolve => setTimeout(resolve, 10));
  const second = await jobs.read(job.id, { maxBytes: 2 });
  assert.equal(second.status, "running");
  assert.equal(second.stdout, initial + "\u0301");
  assert.equal(second.stdoutOffset, 121);
  await jobs.write(job.id, "finish\n");
  assert.equal((await jobs.wait(job.id, { timeoutMs: 10000 })).exitCode, 0);
  assert.equal((await jobs.read(job.id, second)).stdout, "!");
});

test("running output retains a partial UTF-8 character until its remaining bytes arrive", async () => {
  const jobs = await createJobManager();
  try {
    const job = await jobs.start({ command: nodeCommand(
      "process.stdout.write(Buffer.from([0xe9]));setTimeout(()=>process.stdout.write(Buffer.from([0x80,0x80])),700)") });
    const deadline = Date.now() + 5000;
    while (!(await readFile(job.stdoutPath)).length && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 10));
    assert.equal(jobs.status(job.id).status, "running");
    const partial = await jobs.read(job.id, { maxBytes: 1 });
    assert.equal(partial.stdout, ""); assert.equal(partial.stdoutOffset, 0);
    assert.equal(partial.hasMore, true);
    await jobs.wait(job.id, { timeoutMs: 10000 });
    const complete = await jobs.read(job.id, { ...partial, maxBytes: 1 });
    assert.equal(complete.stdout, "退"); assert.equal(complete.stdoutOffset, 3);
    assert.equal(complete.hasMore, false);
  } finally {
    await jobs.dispose(); await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("job monitor tails each stream and shows acknowledged stdin without changing tool reads", async () => {
  const jobs = await createJobManager({ getBashConfig: async () => ({ shell: process.execPath, args: ["-e"] }) });
  try {
    const command = `process.stdout.write("old ".repeat(20000)); console.log("ready"); console.error("diagnostic");
      process.stdin.on("data", chunk => { console.log("received:" + chunk.toString().trim()); process.exitCode = 7; process.stdin.pause(); });`;
    const { id } = await jobs.start({ command, stdinOpen: true, background: true });
    const first = await jobs.monitor(id, { initial: true, stdinRevision: -1 });
    assert.equal(first.command, command);
    assert.equal(first.stdin, "");
    await jobs.write(id, "fixture input\n");
    let output = first;
    for (let i = 0; i < 100; i++) {
      output = await jobs.monitor(id, { stdinRevision: -1 });
      if (!output.hasMore && output.stdout.includes("received:fixture input")) break;
      await new Promise(resolve => setTimeout(resolve, 20));
    }
    assert.ok(output.stdoutGap, JSON.stringify({ size: output.stdoutOffset, stderr: output.stderr, status: output.status }));
    assert.match(output.stdout, /received:fixture input/);
    assert.match(output.stderr, /diagnostic/);
    assert.equal(output.stdin, "fixture input\n");
    const delta = await jobs.monitor(id, output);
    assert.equal(delta.stdin, undefined);
    assert.equal(delta.stdout + delta.stderr, "");
    assert.match((await jobs.read(id, { maxBytes: 10 })).stdout, /^old/);
  } finally {
    await jobs.dispose();
    await rm(jobs.directory, { recursive: true, force: true });
  }
});

test("extension registers a natural-language tool, pre-execution hook and per-session cleanup", async () => {
  const handlers = new Map(), tools = [];
  const adapter = createBackgroundJobsExtension();
  adapter.extension({ on: (name, handler) => handlers.set(name, handler), registerTool: tool => tools.push(tool) });
  assert.equal(tools.length, 1);
  assert.equal(tools[0].name, "background_job");
  assert.ok(handlers.has("session_before_switch")); assert.ok(handlers.has("session_shutdown"));
  const hook = handlers.get("tool_call");
  assert.equal(hook({ toolName: "bash", input: { command: "pkill node" } }).block, true);
  assert.equal(hook({ toolName: "background_job", input: { action: "start", command: "killall python" } }).block, true);
  assert.equal(hook({ toolName: "bash", input: { command: "taskkill /PID 123 /F" } }), undefined);
  const execute = args => tools[0].execute("test", args, undefined, undefined, { cwd: fileURLToPath(new URL("../", import.meta.url)) });
  let manager;
  try {
    const start = await execute({ action: "start", command: nodeCommand("setInterval(()=>{},1000)") });
    assert.equal(start.details.status, "running");
    manager = await adapter.getManager();
    await handlers.get("session_before_switch")();
    assert.equal(manager.status(start.details.id).status, "killed");
    const next = await adapter.getManager();
    assert.notEqual(next.directory, manager.directory);
    await handlers.get("session_shutdown")();
    await rm(next.directory, { recursive: true, force: true });
  } finally {
    await adapter.dispose();
    if (manager) await rm(manager.directory, { recursive: true, force: true });
  }
});

test("checkpoint lock blocks only new background starts and preserves running-job inventory", async () => {
  let allowStart = false;
  const tools = [];
  const adapter = createBackgroundJobsExtension({ canStart: () => allowStart });
  adapter.extension({ on: () => {}, registerTool: tool => tools.push(tool) });
  const execute = () => tools[0].execute("test", { action: "start", command: nodeCommand("setInterval(()=>{},1000)") }, undefined, undefined, { cwd: process.cwd() });
  let manager;
  try {
    const blocked = await execute();
    assert.equal(blocked.isError, true);
    assert.match(blocked.content[0].text, /Checkpoint restoration is active/);
    allowStart = true;
    const started = await execute();
    assert.equal(started.details.status, "running");
    manager = await adapter.getManager();
    const inventory = manager.list().map(({id,cwd,status}) => ({id,cwd,status}));
    assert.deepEqual(inventory, [{id: started.details.id, cwd: process.cwd(), status: "running"}]);
  } finally {
    await adapter.dispose();
    if (manager) await rm(manager.directory, { recursive: true, force: true });
  }
});

test("real bridge reports background jobs and enforces checkpoint lock changes", { timeout: 90000 }, async () => {
  const root = await mkdtemp(join(tmpdir(), "umeko-checkpoint-background-"));
  const cwd = join(root, "workspace"), agentDir = join(root, "agent"), sessionDir = join(root, "sessions");
  for (const path of [cwd, agentDir, sessionDir]) await mkdir(path, { recursive: true });
  let tool = true;
  const finishName = "finish-background";
  const finishFile = join(cwd, finishName);
  const reports = [];
  let probeStarted = false, finishProbe;
  const probeGate = new Promise(resolve => { finishProbe = resolve; });
  const server = createServer(async (request, response) => {
    let raw = ""; for await (const chunk of request) raw += chunk;
    const lastMessage = JSON.stringify(JSON.parse(raw).messages.at(-1));
    let delta = { role: "assistant", content: "done" };
    if (lastMessage.includes("Background command results for this conversation")) reports.push(lastMessage);
    else if (lastMessage.includes("Probe during background completion")) {
      probeStarted = true;
      await probeGate;
    }
    else {
      if (tool) {
        const code = lastMessage.includes("Start after releasing")
          ? `setInterval(() => { if (require("node:fs").existsSync(${JSON.stringify(finishName)})) process.exit(0) }, 30)`
          : "console.log('monitor-ready'); setInterval(()=>{},1000)";
        delta = { role: "assistant", content: null, tool_calls: [{ id: "background", type: "function",
          function: { name: "background_job", arguments: JSON.stringify({ action: "start", command: nodeCommand(code) }) } }] };
      }
      tool = !tool;
    }
    const message = { id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture" };
    response.writeHead(200, { "Content-Type": "text/event-stream" });
    response.end(`data: ${JSON.stringify({ ...message, choices: [{ index: 0, delta, finish_reason: null }] })}\n\ndata: ${JSON.stringify({ ...message, choices: [{ index: 0, delta: {}, finish_reason: delta.tool_calls ? "tool_calls" : "stop" }] })}\n\ndata: [DONE]\n\n`);
  });
  await new Promise(done => server.listen(0, "127.0.0.1", done));
  const bridge = fileURLToPath(new URL("../runtime/releases/coding-1.5.2/bridge.mjs", import.meta.url));
  const child = spawn(process.execPath, [bridge], { cwd, windowsHide: true,
    env: { ...process.env, TMP: root, TEMP: root, TMPDIR: root }, stdio: ["pipe", "pipe", "pipe"] });
  const events = [];
  let buffer = "", stderr = "";
  child.stderr.on("data", value => { stderr += value; });
  child.stdout.on("data", value => {
    buffer += value;
    let index;
    while ((index = buffer.indexOf("\n")) >= 0) {
      const line = buffer.slice(0, index); buffer = buffer.slice(index + 1);
      if (line) {
        const event = JSON.parse(line);
        events.push(event);
        if (event.type === "loop_review") send({ type: "loop_review_response", id: event.id });
      }
    }
  });
  const send = value => child.stdin.write(JSON.stringify(value) + "\n");
  const wait = async predicate => {
    const deadline = Date.now() + 30000;
    while (!predicate()) {
      if (child.exitCode !== null) throw Error("Bridge exited: " + stderr);
      if (Date.now() > deadline) throw Error("Timed out: " + JSON.stringify(events.slice(-4)) + stderr);
      await new Promise(done => setTimeout(done, 20));
    }
  };
  const catalog = async id => {
    send({ type: "widget_catalog", kind: "background-jobs", id });
    await wait(() => events.some(event => event.type === "widget_catalog" && event.id === id));
    return events.find(event => event.type === "widget_catalog" && event.id === id);
  };
  try {
    send({ type: "inspect", workspace: cwd, defaultCwd: cwd, agentDir, sessionDir, model: "fixture", models: [{ id: "fixture", contextWindow: 128000 }], gateway: `http://127.0.0.1:${server.address().port}/`, token: "fixture", agent: {} });
    await wait(() => events.some(event => event.type === "done" && event.action === "inspect"));
    assert.ok(events.some(event => event.type === "ready"), JSON.stringify(events.filter(event => event.type === "error")));
    send({ type: "prompt", text: "Start the background job" });
    await wait(() => events.some(event => event.type === "tool" && event.name === "background_job" && event.state === "done"));
    await wait(() => events.some(event => event.type === "done" && event.action === "prompt"));
    const started = events.find(event => event.type === "tool" && event.name === "background_job" && event.state === "done");
    const jobId = JSON.parse(started.result).id;
    const sessionId = events.findLast(event => event.type === "background_jobs").sessionId;
    const monitor = async (id, owner, job = jobId, extra = {}) => {
      send({ type: "background_job_output", id, jobId: job, sessionId: owner, ...extra });
      await wait(() => events.some(event => event.type === "background_job_output" && event.id === id));
      return events.find(event => event.type === "background_job_output" && event.id === id);
    };
    const running = await catalog("running");
    assert.equal(running.ok, true);
    assert.deepEqual(running.value.jobs.map(job => job.id), [jobId]);
    assert.equal(running.value.jobs[0].status, "running");
    send({ type: "checkpoint_lock", locked: true });
    send({ type: "prompt", text: "Start while restoring" });
    await wait(() => events.some(event => event.type === "tool" && event.name === "background_job" && event.state === "error"));
    const blocked = events.findLast(event => event.type === "tool" && event.name === "background_job" && event.state === "error");
    assert.match(blocked.result, /Checkpoint restoration is active/);
    assert.equal((await catalog("locked")).value.jobs.length, 1);
    await wait(() => events.filter(event => event.type === "done" && event.action === "prompt").length >= 2);
    send({ type: "checkpoint_lock", locked: false });
    send({ type: "prompt", text: "Start after releasing" });
    await wait(() => events.filter(event => event.type === "tool" && event.name === "background_job" && event.state === "done").length >= 2);
    assert.equal((await catalog("released")).value.jobs.length, 2);
    await wait(() => events.filter(event => event.type === "done" && event.action === "prompt").length >= 3);
    const view = () => events.findLast(event => event.type === "background_jobs");
    assert.deepEqual(view().jobs.map(job => job.id), (await catalog("all-running")).value.jobs.map(job => job.id));

    const promptDoneCount = () => events.filter(event => event.type === "done" && event.action === "prompt").length;
    send({ type: "prompt", text: "Probe during background completion" });
    await wait(() => probeStarted);
    assert.equal((await monitor("wrong-owner", "another-session")).ok, false);
    const live = await monitor("live-monitor", sessionId, jobId, { initial: true });
    assert.equal(live.ok, true);
    assert.match(live.value.stdout, /monitor-ready/);
    assert.equal(live.value.status, "running");
    await writeFile(finishFile, "");
    await wait(() => events.some(event => event.type === "background_job_result" && event.status === "completed"));
    // The exit event precedes the async output read and the queued steering
    // message. Keep the fake model streaming through those operations.
    await new Promise(done => setTimeout(done, 150));
    assert.equal(promptDoneCount(), 3, "the active prompt was still streaming when the result arrived");
    finishProbe();
    await wait(() => reports.some(message => message.includes("completed")) && view().jobs.length === 1 && !view().reporting);
    assert.ok(!events.some(event => event.type === "agent_run"), "completion should steer the active run");
    await wait(() => promptDoneCount() === 4);
    assert.ok(events.some(event => event.type === "background_job_receipt" &&
      event.row.backgroundJobs.some(job => job.status === "completed" && Object.hasOwn(job.output, "stdout"))));
    assert.ok(events.findLast(event => event.type === "state").messages.some(row =>
      row.backgroundJobs?.some(job => job.status === "completed")));
    assert.equal(view().jobs[0].id, jobId);
    assert.equal(reports.length, 1);
    send({ type: "stop-background-job", id: jobId, sessionId: "different-session" });
    assert.equal((await catalog("after-mismatched-stop")).value.jobs[0].status, "running");
    send({ type: "stop-background-job", id: jobId, sessionId });
    send({ type: "stop-background-job", id: jobId, sessionId });
    await wait(() => reports.some(message => message.includes(jobId) && message.includes("stopped")) &&
      view().jobs.length === 0 && !view().reporting);
    assert.equal(reports.length, 2);
    assert.ok(events.some(event => event.type === "agent_run"));
    assert.ok(events.some(event => event.type === "background_jobs" && event.jobs.some(job => job.id === jobId && job.stopping)));
    assert.equal(events.some(event => event.type === "background_job_stop_failed"), false);
    const sessionFile = events.findLast(event => event.type === "session" && event.session.file).session.file;
    const transcript = (await readFile(sessionFile, "utf8")).trim().split("\n").map(line => JSON.parse(line));
    const stored = transcript.filter(entry => entry.customType === "umeko-background-job-result");
    assert.deepEqual(stored.flatMap(entry => entry.details.jobs.map(job => job.status)), ["completed", "killed"]);
  } finally {
    finishProbe();
    if (child.exitCode === null) {
      send({ type: "shutdown" });
      await Promise.race([new Promise(done => child.once("exit", done)), new Promise(done => setTimeout(done, 5000))]);
    }
    if (child.exitCode === null) child.kill();
    await new Promise(done => server.close(done));
    await rm(root, { recursive: true, force: true });
  }
});

test("a stopped local screenshot reports a missing artifact, never claims an older file", async t => {
  const {observeOutput} = await import("../runtime/background-jobs.mjs");
  const {mkdtemp, rm, writeFile} = await import("node:fs/promises");
  const cwd = await mkdtemp(join(tmpdir(),"umeko-artifact-"));
  t.after(() => rm(cwd,{recursive:true,force:true}));
  const check = await observeOutput('edge --screenshot="shot test.png" https://example.invalid',cwd);
  assert.equal((await check()).state, "missing");
  await writeFile(join(cwd,"shot test.png"),"png");
  assert.equal((await check()).state, "written");
  assert.equal((await (await observeOutput("",cwd,"shot test.png"))()).state, "unchanged");
  assert.equal(await observeOutput("",cwd,"../other.png"), undefined);
});

test("a wait timeout keeps running and tool kill reports a missing output exactly once", async () => {
  const events = [];
  const jobs = await createJobManager({ onBackgroundChange: event => events.push(event) });
  try {
    const job = await jobs.start({ command: nodeCommand("setInterval(()=>{},1000)"),
      background: true, cwd: jobs.directory, expectedOutput: "absent.png" });
    const waiting = await jobs.wait(job.id, { timeoutMs: 20 });
    assert.equal(waiting.status, "running");
    assert.equal(waiting.timedOut, true);
    assert.equal(waiting.artifact, undefined);
    const killed = await jobs.kill(job.id, "stopped", true);
    assert.equal(killed.status, "killed");
    assert.equal(killed.artifact.state, "missing");
    assert.equal(killed.artifact.path, join(jobs.directory, "absent.png"));
    const ended = events.filter(event => event.status !== "running");
    assert.equal(ended.length, 1);
    assert.equal(ended[0].toolStop, true);
  } finally {
    await jobs.dispose({ removeDirectory: true });
  }
});
