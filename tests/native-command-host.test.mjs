import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { access, copyFile, mkdir, mkdtemp, readFile, rm, utimes, writeFile } from "node:fs/promises";
import { createConnection } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath, pathToFileURL } from "node:url";
import { createBackgroundJobsExtension } from "../runtime/background-jobs.mjs";
import { launchCommand, closeCommandHost } from "../runtime/command-process.mjs";

const binary = process.env.UMEKO_TEST_COMMAND_HOST || fileURLToPath(new URL(
  "../build/command-host/umeko-command-host" + (process.platform === "win32" ? ".exe" : ""), import.meta.url,
));

test("standalone Windows commands discover the packaged sibling host without overrides", {
  skip: process.platform !== "win32", timeout: 20_000,
}, async t => {
  const root = await mkdtemp(join(tmpdir(), "umeko 中文 package-"));
  const internal = join(root, "_internal");
  const hosts = join(internal, "command-host");
  const runtime = join(internal, "runtime");
  const release = join(runtime, "releases", "coding-1.5.2");
  const env = { ...process.env };
  delete env.UMEKO_BASH_JOB_HOST;
  delete env.UMEKO_BASH_JOB_SCRIPT;
  t.after(() => rm(root, { recursive: true, force: true, maxRetries: 3 }));
  await mkdir(hosts, { recursive: true });
  await copyFile(binary, join(hosts, "umeko-command-host.exe"));
  await mkdir(release, { recursive: true });
  for (const dir of [release, runtime]) {
    const module = join(dir, "command-process.mjs");
    await copyFile(new URL("../runtime/command-process.mjs", import.meta.url), module);
    await copyFile(new URL("../runtime/shell-snapshot.mjs", import.meta.url), join(dir, "shell-snapshot.mjs"));
    const { launchCommand, closeCommandHost } = await import(pathToFileURL(module));
    const logPath = join(dir, "stdout.log"), errPath = join(dir, "stderr.log");
    try {
      const command = launchCommand({ cwd: root, env, logPath, errPath, file: process.execPath,
        fileArgs: ["-e", "process.stdout.write('packaged'); process.stderr.write('ok')"] });
      assert.ok((await command.ready)?.pid);
      const result = await command.exit;
      assert.equal(result.code, 0);
      assert.equal(result.cleanup, "done");
      assert.equal(await readFile(logPath, "utf8"), "packaged");
      assert.equal(await readFile(errPath, "utf8"), "ok");
    } finally {
      await closeCommandHost();
    }
  }
});

async function until(find, description) {
  for (let i = 0; i < 300; i++) {
    const value = await find();
    if (value) return value;
    await delay(20);
  }
  throw new Error(description);
}

function connect(port, token) {
  const socket = createConnection({ host: "127.0.0.1", port });
  socket.on("error", () => {});
  const events = [];
  const lines = createInterface({ input: socket });
  lines.on("line", line => events.push(JSON.parse(line)));
  const send = job => socket.write(JSON.stringify(job) + "\n");
  const receive = (type, cmdId) =>
    until(() => events.find(event => event.type === type && event.cmdId === cmdId), "Missing " + type);
  send({ auth: token });
  return { socket, send, receive, events };
}

test("Rust host shares a process while isolating command IDs, environment, writes and stopping", { timeout: 30_000 }, async () => {
  const root = await mkdtemp(join(tmpdir(), "umeko-rust-host-"));
  const endpoint = join(root, "endpoint");
  const logs = join(root, "command-logs");
  const expired = join(logs, "01234567-89ab-4def-8012-3456789abcde");
  const unfinished = join(logs, "01234567-89ab-4def-8012-3456789abcdf");
  const adapterId = "01234567-89ab-4def-8012-3456789abcd0";
  for (const directory of [expired, unfinished]) {
    await mkdir(directory, { recursive: true });
    await writeFile(join(directory, "stdout.log"), "saved");
  }
  const twoHoursAgo = new Date(Date.now() - 2 * 60 * 60 * 1000);
  await writeFile(join(expired, "finished"), "");
  await utimes(join(expired, "finished"), twoHoursAgo, twoHoursAgo);
  await utimes(join(unfinished, "stdout.log"), twoHoursAgo, twoHoursAgo);
  await writeFile(join(root, "settings.json"), JSON.stringify({ desktop: { backgroundJobLogRetentionHours: 1 } }));
  const auth = randomBytes(32).toString("hex");
  const host = spawn(binary, ["--serve", endpoint, "--log-profile", root], {
    windowsHide: true,
    stdio: ["pipe", "ignore", "pipe"],
    env: { ...process.env, UMEKO_COMMAND_HOST_AUTH: auth },
  });
  let error = "";
  host.stderr.on("data", chunk => { error += chunk; });
  const connections = [];
  try {
    const port = await until(async () => {
      if (host.exitCode !== null) throw new Error(error);
      return Number(await readFile(endpoint, "utf8").catch(() => ""));
    }, "Shared host did not publish its endpoint");
    await until(() => access(expired).then(() => false, error => error.code === "ENOENT"), "Startup did not sweep expired output");
    assert.equal(await readFile(join(unfinished, "stdout.log"), "utf8"), "saved");
    const wrong = connect(port, "0".repeat(64));
    connections.push(wrong);
    await once(wrong.socket, "close");
    assert.deepEqual(wrong.events, []);

    const a = connect(port, auth), b = connect(port, auth);
    connections.push(a, b);
    for (const client of [a, b]) assert.equal((await client.receive("host_ready")).pid, host.pid);
    const launch = (client, name) => client.send({ type: "launch", cmdId: 1, cwd: root, stdinOpen: true,
      args: [process.execPath, "-e", "process.stdin.on('data', b => { console.log(process.env.FIXTURE + ':' + b.toString().trim()); console.error('stderr'); process.exit(0) })"],
      stdoutPath: join(root, name + ".out"), stderrPath: join(root, name + ".err"), env: { ...process.env, FIXTURE: name },
    });
    launch(a, "first");
    launch(b, "第二");
    const first = await a.receive("ready", 1), second = await b.receive("ready", 1);
    assert.equal(first.ppid, host.pid);
    assert.equal(second.ppid, host.pid);
    assert.notEqual(first.pid, second.pid);
    a.send({ type: "stop", cmdId: 1 });
    assert.equal((await a.receive("exit", 1)).cleanup, "done");
    b.send({ type: "write", cmdId: 1, writeId: 42, input: "独立输入\n" });
    assert.equal((await b.receive("write_ack", 1)).writeId, 42);
    assert.equal((await b.receive("exit", 1)).exitCode, 0);
    assert.match(await readFile(join(root, "第二.out"), "utf8"), /第二:独立输入/);
    assert.match(await readFile(join(root, "第二.err"), "utf8"), /stderr/);

    // Exercise the JavaScript command adapter on the same endpoint after the
    // other clients have run commands with independently scoped IDs.
    const command = launchCommand({ nativeHost: binary, commandHostEndpoint: endpoint, commandHostAuth: auth,
      file: process.execPath, fileArgs: ["-e", "console.log('adapter')"], cwd: root,
      logPath: join(root, "adapter.out"), errPath: join(root, "adapter.err"), logId: adapterId, stdinOpen: false,
    });
    const managed = await command.ready;
    assert.equal(managed.ppid, host.pid);
    assert.equal(managed.logPath, join(logs, adapterId, "stdout.log"));
    assert.equal(managed.errPath, join(logs, adapterId, "stderr.log"));
    assert.equal((await command.exit).code, 0);
    assert.match(await readFile(managed.logPath, "utf8"), /adapter/);
    await access(join(logs, adapterId, "finished"));
    await assert.rejects(access(join(root, "adapter.out")), { code: "ENOENT" });

    const disconnectedOutput = join(root, "disconnected.out");
    a.send({ type: "launch", cmdId: 2, cwd: root, stdinOpen: false,
      args: [process.execPath, "-e", `const child = require('node:child_process').spawn(process.execPath,
        ['-e', 'setInterval(() => {}, 1000)'], { windowsHide: true, stdio: 'ignore' });
        console.log(child.pid); setInterval(() => {}, 1000)`],
      stdoutPath: disconnectedOutput, stderrPath: join(root, "disconnected.err"), env: process.env,
    });
    const disconnected = await a.receive("ready", 2);
    const descendant = await until(async () => Number(await readFile(disconnectedOutput, "utf8")), "No descendant PID");
    a.socket.destroy();
    for (const pid of [disconnected.pid, descendant]) {
      await until(() => {
        try { process.kill(pid, 0); return false; }
        catch (error) { return error.code === "ESRCH"; }
      }, "Disconnected command owner left a running process");
    }
    assert.equal(host.exitCode, null);
  } finally {
    await closeCommandHost();
    for (const { socket } of connections) socket.destroy();
    if (host.exitCode === null) {
      const exited = once(host, "exit");
      host.stdin.end();
      const timer = setTimeout(() => host.kill(), 2000);
      try { await exited; } finally { clearTimeout(timer); }
    }
    await rm(root, { recursive: true, force: true, maxRetries: 8, retryDelay: 100 });
  }
});

test("background_job can read live output and reports when the Rust host expires it", { timeout: 30_000 }, async () => {
  const root = await mkdtemp(join(tmpdir(), "umeko-rust-job-logs-"));
  const background = createBackgroundJobsExtension({
    nativeHost: binary, commandLogProfile: root, cwd: root,
    getBashConfig: async () => ({ shell: process.execPath, args: ["-e"] }),
  });
  let tool;
  background.extension({ on() {}, registerTool(value) { tool = value; } });
  const execute = args => tool.execute("test", args, undefined, undefined, { cwd: root });
  try {
    const start = await execute({ action: "start", command: "console.log('job stdout'); console.error('job stderr')" });
    assert.equal(start.isError, undefined, JSON.stringify(start.content));
    const { id, stdoutPath } = start.details;
    const directory = join(root, "command-logs", id);
    assert.equal(stdoutPath, join(directory, "stdout.log"));
    assert.equal((await execute({ action: "wait", id })).details.status, "completed");
    const receipt = (await execute({ action: "read", id })).details;
    assert.match(receipt.stdout, /job stdout/);
    assert.match(receipt.stderr, /job stderr/);
    await closeCommandHost();
    const twoHoursAgo = new Date(Date.now() - 2 * 3600_000);
    await utimes(join(directory, "finished"), twoHoursAgo, twoHoursAgo);
    await writeFile(join(root, "settings.json"), JSON.stringify({ desktop: { backgroundJobLogRetentionHours: 1 } }));
    const next = await execute({ action: "start", command: "console.log('next job')" });
    assert.equal(next.isError, undefined, JSON.stringify(next.content));
    assert.equal((await execute({ action: "wait", id: next.details.id })).details.status, "completed");
    await until(() => access(directory).then(() => false, error => error.code === "ENOENT"), "Old output was not swept");
    const expired = await execute({ action: "read", id });
    assert.equal(expired.isError, true);
    assert.equal(expired.details.code, "BACKGROUND_JOB_LOGS_EXPIRED");
    assert.equal((await execute({ action: "status", id })).details.status, "completed");
    assert.match(receipt.stdout, /job stdout/);
  } finally {
    try {
      await background.disposeAll();
    } finally {
      await closeCommandHost();
      await rm(root, { recursive: true, force: true, maxRetries: 8, retryDelay: 100 });
    }
  }
});
