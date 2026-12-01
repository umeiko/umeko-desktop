import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createConnection } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { test } from "node:test";
import { setTimeout as delay } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { launchCommand, closeCommandHost } from "../runtime/command-process.mjs";

const binary = process.env.UMEKO_TEST_COMMAND_HOST || fileURLToPath(new URL(
  "../build/command-host/umeko-command-host" + (process.platform === "win32" ? ".exe" : ""), import.meta.url,
));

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
  const auth = randomBytes(32).toString("hex");
  const host = spawn(binary, ["--serve", endpoint], {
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
      logPath: join(root, "adapter.out"), errPath: join(root, "adapter.err"), stdinOpen: false,
    });
    assert.equal((await command.ready).ppid, host.pid);
    assert.equal((await command.exit).code, 0);
    assert.match(await readFile(join(root, "adapter.out"), "utf8"), /adapter/);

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
    await rm(root, { recursive: true, force: true });
  }
});
