import assert from "node:assert/strict";
import { execFile, spawn } from "node:child_process";
import { once } from "node:events";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import test from "node:test";

import { closeCommandHost, launchCommand } from "../runtime/command-process.mjs";

const windows = process.platform === "win32";
const python = process.env.UMEKO_TEST_PYTHON;
const main = fileURLToPath(new URL("../main.py", import.meta.url));
const execute = promisify(execFile);
const sleep = "import time; time.sleep(60)";
const processTree = [
  "import subprocess, sys, time",
  "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], creationflags=subprocess.CREATE_NO_WINDOW)",
  "print(child.pid, flush=True)",
  "time.sleep(60)",
].join("\n");

async function workspace(t) {
  assert.ok(python, "Set UMEKO_TEST_PYTHON to the test interpreter's absolute path");
  const cwd = await mkdtemp(join(tmpdir(), "umeko-command-host-"));
  t.after(async () => {
    await closeCommandHost();
    await rm(cwd, { recursive: true, force: true });
  });
  return cwd;
}

function start(cwd, name, source, options = {}) {
  const logPath = join(cwd, name + ".stdout");
  const { fileArgs = ["-c", source], ...launch } = options;
  return { logPath, ...launchCommand({ host: python, hostScript: main, file: python,
    fileArgs, cwd, logPath, errPath: join(cwd, name + ".stderr"), ...launch }) };
}

function alive(pid) {
  try { process.kill(pid, 0); return true; }
  catch (error) { if (error.code === "ESRCH") return false; throw error; }
}

async function until(condition, message, timeout = 5_000) {
  const end = performance.now() + timeout;
  while (performance.now() < end) {
    const value = await condition();
    if (value) return value;
    await delay(25);
  }
  assert.fail(message);
}

function read(command) {
  return readFile(command.logPath, "utf8").catch(error => {
    if (error.code === "ENOENT") return "";
    throw error;
  });
}

async function assertGone(pids, timeout) {
  await until(() => pids.every(pid => !alive(pid)), "Still running: " + pids.join(", "), timeout);
}

test("Windows command host is shared by nine managers and stopping one leaves the rest alive", { skip: !windows, timeout: 25_000 }, async t => {
  const cwd = await workspace(t);
  process.env.PI_CODING_AGENT_DIR = join(cwd, "agent");
  const { createJobManager } = await import("../runtime/background-jobs.mjs");
  const finished = [];
  const managers = await Promise.all(Array.from({ length: 9 }, () => createJobManager({
    cwd, host: python, hostScript: main, onCleanup: job => finished.push(job),
  })));
  t.after(async () => {
    await Promise.allSettled(managers.map(manager => manager.dispose()));
    await Promise.all(managers.map(manager => rm(manager.directory, { recursive: true, force: true })));
  });
  const jobs = await Promise.all(managers.map(manager => manager.start({
    shellConfig: { shell: python, args: ["-c"] }, command: processTree,
  })));
  const descendants = await Promise.all(jobs.map(job => until(async () =>
    Number((await read({ logPath: job.stdoutPath })).trim()), "Grandchild did not start")));
  const powershell = join(process.env.SystemRoot, "System32", "WindowsPowerShell", "v1.0", "powershell.exe");
  const { stdout } = await execute(powershell, ["-NoProfile", "-NonInteractive", "-Command",
    'Get-CimInstance Win32_Process -Filter "ParentProcessId = ' + process.pid + '" | ' +
    'Where-Object { $_.CommandLine -like "* --umeko-command-host" } | ForEach-Object ProcessId'], { windowsHide: true });
  const hosts = stdout.trim().split(/\s+/).filter(Boolean).map(Number);
  assert.equal(hosts.length, 1, stdout);
  await managers[0].dispose();
  assert.equal(finished[0].ppid, hosts[0]);
  await assertGone([jobs[0].pid, descendants[0]]);
  assert.ok(jobs.slice(1).every(job => alive(job.pid)));
  assert.ok(descendants.slice(1).every(alive));
  await Promise.all(managers.slice(1).map(manager => manager.dispose()));
  assert.equal(finished.length, 9);
  assert.ok(finished.every(job => job.ppid === hosts[0] && job.cleanup.cleanup === "done"));
  await assertGone([...jobs.map(job => job.pid), ...descendants]);
});

test("Windows command host crash reaps all trees and the next launch recreates the host", { skip: !windows, timeout: 20_000 }, async t => {
  const cwd = await workspace(t);
  const running = [start(cwd, "first", processTree), start(cwd, "second", processTree)];
  const started = await Promise.all(running.map(command => command.ready));
  assert.ok(started.every(info => info?.ppid && info.ppid === started[0].ppid));
  const descendants = await Promise.all(running.map(command => until(async () =>
    Number((await read(command)).trim()), "Grandchild did not start")));
  const ppid = started[0].ppid;
  process.kill(ppid, "SIGKILL");
  await assertGone([ppid, ...started.map(info => info.pid), ...descendants]);
  for (const command of running) {
    const result = await command.exit;
    assert.equal(result.cleanup, "failed");
    assert.match(result.error, /Windows 命令宿主意外退出/);
  }
  const replacement = start(cwd, "replacement", 'print("restarted")');
  assert.notEqual((await replacement.ready).ppid, ppid);
  assert.equal((await replacement.exit).code, 0);
  assert.equal((await read(replacement)).trim(), "restarted");
});

test("Windows command host isolates environment and unicode cwd and supports independent stdin", { skip: !windows, timeout: 20_000 }, async t => {
  const cwd = await workspace(t);
  const folder = join(cwd, "命令 目录");
  await mkdir(folder);
  const script = join(folder, "读入 空格.py");
  await writeFile(script, [
    "import json, os, sys",
    "print(json.dumps([os.getcwd(), sys.argv[1], os.getenv('HOST_TEST_A'), os.getenv('HOST_TEST_B'),",
    "                  os.getenv('PYINSTALLER_RESET_ENVIRONMENT'), sys.stdin.readline().strip()]))",
  ].join("\n"));
  const env = { SystemRoot: process.env.SystemRoot, PYINSTALLER_RESET_ENVIRONMENT: "unexpected" };
  const first = start(cwd, "input-one", "", { cwd: folder, env: { ...env, HOST_TEST_A: "一" }, stdinOpen: true,
    fileArgs: [script, "甲 乙"] });
  const second = start(cwd, "input-two", "", { cwd: folder, env: { ...env, HOST_TEST_B: "二" }, stdinOpen: true,
    fileArgs: [script, "丙 丁"] });
  await Promise.all([first.ready, second.ready]);
  await Promise.all([first.write("first\n"), second.write("second\n")]);
  assert.equal((await first.exit).code, 0);
  assert.equal((await second.exit).code, 0);
  assert.deepEqual(JSON.parse(await read(first)), [folder, "甲 乙", "一", null, null, "first"]);
  assert.deepEqual(JSON.parse(await read(second)), [folder, "丙 丁", null, "二", null, "second"]);
  await rm(folder, { recursive: true });

  // Like rg/cat with no path, this reader drains stdin through EOF.
  const cat = join(process.env.ProgramFiles, "Git", "usr", "bin", "cat.exe");
  const eof = start(cwd, "no-stdin", "", { file: cat, fileArgs: [] });
  await assert.rejects(eof.write("refused\n"), /input is closed/);
  assert.equal((await eof.exit).code, 0);
  assert.equal(await read(eof), "");

  const blocked = start(cwd, "blocked", sleep, { stdinOpen: true });
  const responsive = start(cwd, "responsive", "print(input())", { stdinOpen: true });
  await Promise.all([blocked.ready, responsive.ready]);
  const deadline = assert.rejects(blocked.write("x".repeat(65_536)), /deadline/);
  await responsive.write("independent\n");
  assert.equal((await responsive.exit).code, 0);
  assert.equal((await read(responsive)).trim(), "independent");
  await deadline;
  blocked.terminate();
  assert.deepEqual(await blocked.exit, { code: 1, cleanup: "done", remaining: [] });
});

test("Windows command host falls back when the resident entry point cannot start", { skip: !windows, timeout: 15_000 }, async t => {
  const cwd = await workspace(t);
  const old = join(cwd, "legacy_host.py");
  await writeFile(old, [
    "import runpy, sys",
    'if sys.argv[1] != "--umeko-bash-job": sys.exit(2)',
    "sys.argv = [" + JSON.stringify(main) + ", sys.argv[1]]",
    "sys.path.insert(0, " + JSON.stringify(fileURLToPath(new URL("..", import.meta.url))) + ")",
    'runpy.run_path(sys.argv[0], run_name="__main__")',
  ].join("\n"));
  const commands = ["first", "second"].map(name => start(cwd, name, 'print("fallback")', { hostScript: old }));
  const started = await Promise.all(commands.map(command => command.ready));
  assert.ok(started.every(info => info?.ppid));
  assert.notEqual(started[0].ppid, started[1].ppid);
  for (const command of commands) {
    assert.equal((await command.exit).code, 0);
    assert.equal((await read(command)).trim(), "fallback");
  }
});

test("Windows command host exits when idle and the next command starts it lazily", { skip: !windows, timeout: 135_000 }, async t => {
  const cwd = await workspace(t);
  const first = start(cwd, "idle", "pass");
  const { ppid } = await first.ready;
  assert.equal((await first.exit).code, 0);
  assert.ok(alive(ppid));
  await delay(119_000);
  await assertGone([ppid], 10_000);
  const second = start(cwd, "next", "pass");
  assert.notEqual((await second.ready).ppid, ppid);
  assert.equal((await second.exit).code, 0);
});

test("Windows bridge graceful shutdown closes the live command host within one second", { skip: !windows, timeout: 35_000 }, async t => {
  const cwd = await workspace(t);
  const bridge = new URL("../runtime/releases/coding-1.5.2/bridge.mjs", import.meta.url);
  const mark = join(cwd, "host-pid");
  const source = "import os, time; from pathlib import Path; Path(" + JSON.stringify(mark) + ").write_text(str(os.getppid())); time.sleep(60)";
  const script = [
    "await import(" + JSON.stringify(bridge.href) + ");",
    'void globalThis[Symbol.for("umeko:bash-job")]({ shellConfig: { shell: ' + JSON.stringify(python) +
      ', args: ["-c"] }, command: ' + JSON.stringify(source) + ', cwd: process.cwd(), env: process.env, onData() {} }).catch(console.error);',
    'console.log("fixture-ready");',
  ].join("\n");
  const child = spawn(process.execPath, ["--input-type=module", "-e", script], {
    cwd, windowsHide: true, stdio: ["pipe", "pipe", "pipe"],
    env: { ...process.env, UMEKO_BASH_JOB_HOST: python, UMEKO_BASH_JOB_SCRIPT: main, PI_CODING_AGENT_DIR: join(cwd, "agent") },
  });
  t.after(() => { if (child.exitCode === null && child.signalCode === null) child.kill(); });
  let error = "", ready = false;
  child.stderr.on("data", data => { error += data; });
  const lines = createInterface({ input: child.stdout });
  lines.on("line", line => { if (line === "fixture-ready") ready = true; });
  const exited = once(child, "exit");
  await until(() => {
    assert.equal(child.exitCode, null, error);
    return ready;
  }, "Bridge did not start its command host", 25_000);
  const ppid = await until(async () => Number((await read({ logPath: mark })).trim()),
    "Bridge did not launch its command", 10_000);
  assert.ok(alive(ppid));
  const startTime = performance.now();
  child.stdin.write('{"type":"shutdown"}\n');
  assert.deepEqual(await exited, [0, null], error);
  assert.ok(performance.now() - startTime < 1_000, "Bridge shutdown took over one second");
  assert.equal(alive(ppid), false);
});
