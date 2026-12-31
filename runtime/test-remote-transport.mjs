import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { PassThrough } from "node:stream";
import { inflateRawSync } from "node:zlib";
import fs from "node:fs/promises";
import { mkdtemp, readFile, rmdir, unlink, writeFile } from "node:fs/promises";
import { createHash } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { connect } from "node:net";
import { WebSocketServer } from "ws";
import { RemoteConnection, RemoteRpcError, sshArguments, discoveryScript, listenerScript, detectRemotePlatform } from "./remote-transport.mjs";
import { withBootstrapLock } from "./remote-bootstrap-lock.mjs";
import { windowsSessionScript } from "./remote-windows-session.mjs";

// The upload lease (remote-bootstrap-lock.mjs uploadLeaseScript) is granted at once by a fake server.
const leaseReply = source => source.includes("upload.lease") && source.includes("acquired") ? "acquired" : undefined;

const info = { cwd: "file:///C:/Users/test", userHomeDir: "file:///C:/Users/test", platformOs: "windows", shell: { name: "powershell", path: "powershell.exe" } };
class FakeSocket extends EventEmitter {
  readyState = 1;
  send(text, callback) { this.sent.push(JSON.parse(text)); callback?.(); }
  sent = [];
  terminate() { this.readyState = 3; this.emit("close"); }
}
class FakeConnection extends RemoteConnection {
  constructor(responses = []) { super({ host: "existing-alias", platform: "windows" }, { sshCommand: process.execPath }); this.responses = responses; this.calls = []; }
  async _bootstrap() { return { port: 41000, token: "x".repeat(48) }; }
  async _forward() { return 41001; }
  async _openSocket() { this.socket = new FakeSocket(); }
  async _request(method, serialized, signal) {
    if (signal?.aborted) throw Object.assign(new Error("cancelled"), { name: "AbortError" });
    this.calls.push({ method, params: serialized === undefined ? undefined : JSON.parse(serialized) });
    if (method === "initialize") {
      const response = this.responses.shift();
      if (response instanceof Error) throw response;
      return response || { sessionId: "session-one", environmentInfo: info };
    }
    return this.respond?.(method, serialized) ?? { ok: true };
  }
}

test("existing OpenSSH configuration stays authoritative and unsafe aliases are rejected", () => {
  const args = sshArguments("existing-alias");
  assert.ok(args.includes("StrictHostKeyChecking=yes"));
  assert.ok(args.includes("BatchMode=yes"));
  assert.ok(!args.some(arg => arg.startsWith("IdentityFile=") || arg.startsWith("ProxyJump=")));
  for (const host of ["-oProxyCommand=evil", "alias\ncommand", "alias;evil", "user@host $(bad)"]) assert.throws(() => sshArguments(host));
});

test("custom SSH ports are separate OpenSSH options and do not override aliases when omitted", () => {
  assert.ok(!sshArguments("build").some(arg => arg.startsWith("Port=")));
  for (const port of [1, 22, 2222, 65535]) {
    const connection = new RemoteConnection({ host: "user@build:" + port, platform: "linux" }, { sshCommand: "ssh" });
    connection._spawnClient = (_, args) => args;
    const args = connection._spawn([connection.target.host]);
    assert.deepEqual(args.slice(-3), ["-o", "Port=" + port, "user@build"]);
  }
  for (const host of ["build:0", "build:65536", "build:1:2", "build:", "build:bad", "build:22 -v"]) {
    assert.throws(() => sshArguments(host));
  }
});

test("platform detection passes the explicit port once and keeps the raw alias as destination", async () => {
  const fixture = `
    const args = process.argv.slice(1);
    const i = args.indexOf("Port=2222");
    if (i < 1 || args[i - 1] !== "-o" || i !== args.lastIndexOf("Port=2222") ||
        args.at(-2) !== "dev@box" || args.at(-1) !== "uname -s") process.exit(255);
    console.log("Linux");
  `;
  const result = await detectRemotePlatform("dev@box:2222", { sshCommand: [process.execPath, "-e", fixture, "--"] });
  assert.equal(result.platform, "linux");
});

test("password only probes and runs commands without authorizing a key on a custom port", async () => {
  const fixture = `
    const args = process.argv.slice(1);
    if (!args.includes("BatchMode=no") || !args.includes("PubkeyAuthentication=no") ||
        args.includes("-i") || args.includes("BatchMode=yes") ||
        !["uname -s", "sh -c 'uname -s'", "sh -s"].includes(args.at(-1)) ||
        args.filter(a => a === "Port=2222").length !== 1 ||
        process.env.SSH_ASKPASS_REQUIRE !== "force" || process.env.UMEKO_SSH_SECRET) process.exit(255);
    const helper = require("node:path").join(require("node:path").dirname(process.env.SSH_ASKPASS), "askpass.cjs");
    const secret = require("node:child_process").execFileSync(process.execPath, [helper], {encoding:"utf8"}).trim();
    if (secret !== "test-only-credential" || Object.values(process.env).includes(secret) ||
        require("node:fs").readFileSync(helper, "utf8").includes(secret)) process.exit(255);
    console.log("Linux");
  `;
  const host = "me@box:2222";
  const sshCommand = [process.execPath, "-e", fixture, "--"];
  const auth = {mode: "password", password: "test-only-credential"};
  const result = await detectRemotePlatform(host, { sshCommand, auth });
  assert.deepEqual(result, {platform:"linux", sshClient:process.execPath});
  const connection = new RemoteConnection({host, platform:"linux", passwordOnly:true, identityFile:"/old/key"},
    {sshCommand, getPassword: async () => auth.password});
  try {
    await connection._selectSsh();
    assert.equal((await connection._ssh("uname -s")).trim(), "Linux");
  } finally { connection.close(); }
});

test("missing password fails immediately without starting SSH or trying keys", async () => {
  const connection = new RemoteConnection({ host:"user@box", platform:"linux", passwordOnly:true },
    { sshCommand: process.execPath, getPassword: async () => "" });
  connection._spawnClient = () => assert.fail("attempted to connect without credentials");
  try {
    await assert.rejects(connection.ready(), {code:"REMOTE_AUTH_REQUIRED", fatal:true});
    assert.equal(connection.state, "error");
  } finally { connection.close(); }
});

test("a new SSH connection picks up the current session shell environment", async t => {
  t.mock.method(fs, "stat", async () => ({ isFile: () => true }));
  t.mock.method(fs, "access", async () => {});
  const first = join(tmpdir(), "first-shell", "usr", "bin");
  const refreshed = join(tmpdir(), "refreshed-shell", "usr", "bin");
  const executable = process.platform === "win32" ? "ssh.exe" : "ssh";
  let shellEnvironment = { PATH: first };
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" }, {
    getSshEnvironment: async () => shellEnvironment,
  });
  t.after(() => connection.close());
  await connection._selectSsh();
  assert.equal(connection.sshClient, join(first, executable));
  shellEnvironment = { PATH: refreshed };
  await connection._selectSsh();
  assert.equal(connection.sshClient, join(refreshed, executable));
  assert.equal(connection.sshEnv, shellEnvironment);
});

test("bootstrap is home-only, private, detached, and authenticates a PID-owned listener", () => {
  const win = discoveryScript("windows") + listenerScript("windows", "C:\\Users\\test\\.local\\share\\umeko\\remote-exec", "C:\\Users\\test\\.local\\share\\umeko\\remote-exec\\codex-exec-server.exe");
  assert.match(win, /SetAccessRuleProtection/);
  assert.match(win, /0x01000210/);
  assert.match(win, /netstat.exe -ano -p tcp/);
  assert.doesNotMatch(win, /Get-CimInstance|Get-NetTCPConnection|Invoke-CimMethod/);
  assert.match(win, /--ws-auth capability-token --ws-token-file/);
  assert.doesNotMatch(win, /\.umeko|Stop-Service|Restart-Service|Stop-Process|taskkill/i);
  const linux = discoveryScript("linux") + listenerScript("linux", "/home/test/.local/share/umeko/remote-exec", "/home/test/.local/share/umeko/remote-exec/codex-exec-server");
  assert.match(linux, /nohup/);
  assert.match(linux, /\/proc\/net\/tcp/);
  assert.match(linux, /umask 077/);
});

test("expired retained session creates a fresh generation and notifies the caller", async () => {
  const connection = new FakeConnection([
    { sessionId: "old", environmentInfo: info },
    new RemoteRpcError({ code: -32600, message: "unknown session id old" }),
    { sessionId: "new", environmentInfo: info },
  ]);
  const states = []; connection.options.onState = (state, detail) => states.push([state, detail]);
  await connection.ready();
  connection._drop(); await connection.ready();
  assert.equal(connection.sessionId, "new");
  assert.equal(connection.sessionGeneration, 2);
  assert.deepEqual(connection.calls.filter(call => call.method === "initialize").map(call => call.params), [
    { clientName: "umeko-remote" }, { clientName: "umeko-remote", resumeSessionId: "old" }, { clientName: "umeko-remote" },
  ]);
  assert.equal(states.at(-1)[1].resumed, false);
  connection.close(); assert.equal(states.at(-1)[0], "disconnected");
});

test("idempotent replay keeps exact parameters despite caller mutation", async () => {
  const connection = new FakeConnection(); const params = { path: "file:///before" }; let count = 0;
  connection.respond = async () => { if (!count++) { params.path = "file:///after"; connection._drop(); throw Object.assign(new Error("lost"), { transport: true }); } return { ok: true }; };
  await connection.rpc("fs/readFile", params);
  assert.deepEqual(connection.calls.filter(call => call.method === "fs/readFile").map(call => call.params), [{ path: "file:///before" }, { path: "file:///before" }]);
  connection.close();
});

test("writes and process starts are never replayed after uncertain delivery", async () => {
  for (const method of ["process/start", "process/write", "fs/writeFile", "fs/writeBlock", "fs/remove"]) {
    const connection = new FakeConnection(); connection.respond = () => { throw Object.assign(new Error("lost"), { transport: true }); };
    await assert.rejects(connection.rpc(method, { same: true }), /lost/);
    assert.equal(connection.calls.filter(call => call.method === method).length, 1); connection.close();
  }
});

test("handle reads fail explicitly after session expiry instead of reusing invalid handles", async () => {
  const connection = new FakeConnection([{ sessionId: "old", environmentInfo: info }, { sessionId: "new", environmentInfo: info }]);
  connection.respond = () => { connection._drop(); throw Object.assign(new Error("lost"), { transport: true }); };
  await assert.rejects(connection.rpc("fs/readBlock", { handleId: "handle" }), { code: "REMOTE_SESSION_CHANGED" }); connection.close();
});

test("retry:false and pre-aborted requests do not replay or connect unnecessarily", async () => {
  const connection = new FakeConnection(); connection.respond = () => { throw Object.assign(new Error("lost"), { transport: true }); };
  try {
    await assert.rejects(connection.rpc("fs/readFile", {}, { retry: false }), /lost/);
    await connection.ready();
    const calls = connection.calls.length; const controller = new AbortController(); controller.abort();
    await assert.rejects(connection.rpc("fs/readFile", {}, { signal: controller.signal }), { name: "AbortError" });
    assert.equal(connection.calls.filter(call => call.method === "fs/readFile").length, 1);
    assert.equal(connection.calls.length, calls);
  } finally { connection.close(); }
});

test("real RPC envelopes dispatch notifications and cancel pending requests locally", async () => {
  const events = []; const connection = new RemoteConnection({ host: "existing-alias", platform: "linux" }, { onNotification: (...args) => events.push(args) });
  connection.socket = new FakeSocket();
  const controller = new AbortController(); const request = connection._request("process/start", JSON.stringify({ processId: "one" }), controller.signal);
  assert.deepEqual(connection.socket.sent[0], { id: 1, method: "process/start", params: { processId: "one" } });
  assert.equal(connection.socket.sent[0].jsonrpc, undefined);
  controller.abort(); await assert.rejects(request, { name: "AbortError" });
  assert.equal(connection.pending.size, 0); connection.close();
});

test("explicit idempotent file writes replay exact captured parameters", async () => {
  const connection = new FakeConnection(); let count = 0;
  connection.respond = () => { if (!count++) { connection._drop(); throw Object.assign(new Error("lost"), { transport: true }); } return { ok: true }; };
  await connection.rpc("fs/writeFile", { path: "file:///note", contents: "same" }, { retry: true });
  assert.deepEqual(connection.calls.filter(call => call.method === "fs/writeFile").map(call => call.params), [
    { path: "file:///note", contents: "same" }, { path: "file:///note", contents: "same" },
  ]); connection.close();
});

test("authenticated live loopback WS performs handshake, RPC and notification routing", async () => {
  const token = "test-only-bearer-" + "x".repeat(32);
  const seen = [], notifications = [];
  const server = new WebSocketServer({ host: "127.0.0.1", port: 0, verifyClient: request => request.req.headers.authorization === `Bearer ${token}` });
  await new Promise(resolve => server.once("listening", resolve));
  server.on("connection", socket => socket.on("message", bytes => {
    const message = JSON.parse(bytes.toString()); seen.push(message);
    if (message.method === "initialize") socket.send(JSON.stringify({ id: message.id, result: { sessionId: "live", environmentInfo: info } }));
    if (message.method === "environment/info") {
      socket.send(JSON.stringify({ method: "process/output", params: { processId: "owned", chunk: "eA==", seq: 1, stream: "stdout" } }));
      socket.send(JSON.stringify({ id: message.id, result: info }));
    }
  }));
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" }, { sshCommand: process.execPath, onNotification: (...args) => notifications.push(args) });
  connection._bootstrap = async () => ({ port: server.address().port, token });
  connection._forward = async port => port;
  try {
    assert.deepEqual(await connection.ready(), info);
    assert.deepEqual(await connection.rpc("environment/info", {}), info);
    assert.deepEqual(seen.map(message => message.method), ["initialize", "initialized", "environment/info"]);
    assert.equal(notifications[0][0], "process/output");
  } finally { connection.close(); await new Promise(resolve => server.close(resolve)); }
});

test("WS bearer rejection stops immediately with a secret-free fatal error", async () => {
  const server = new WebSocketServer({ host: "127.0.0.1", port: 0, verifyClient: () => false });
  await new Promise(resolve => server.once("listening", resolve));
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" });
  try {
    await assert.rejects(connection._openSocket(server.address().port, "private-test-bearer"), error => error.fatal === true && !error.message.includes("private-test-bearer"));
  } finally { connection.close(); await new Promise(resolve => server.close(resolve)); }
});

test("Windows bootstrap sends a short inline command without waiting for SSH stdin", async () => {
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" });
  const child = new EventEmitter(); child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.stdin = new PassThrough(); child.kill = () => {};
  let args, received = "";
  child.stdin.on("data", chunk => { received += chunk.toString(); });
  child.stdin.on("finish", () => { child.stdout.write("result\n"); child.emit("close", 0); });
  connection._spawn = value => { args = value; return child; };
  const root = "C:\\Users\\test\\.local\\share\\umeko\\remote-exec\\rust-v0.172.0\\x64";
  const source = withBootstrapLock("windows", root, listenerScript("windows", root, root + "\\codex-exec-server.exe"));
  assert.equal(await connection._ssh(source), "result");
  assert.ok(args.join(" ").length < 8191);
  assert.equal(args[0], "-n");
  assert.equal(received, "");
  const decoder = Buffer.from(args.at(-1).split(" ").at(-1), "base64").toString("utf16le");
  const payload = decoder.match(/FromBase64String\('([^']+)'\)/)?.[1];
  assert.equal(inflateRawSync(Buffer.from(payload, "base64")).toString(), source);
  connection.close();
});

test("failed SSH reports its own stderr and selected executable without bootstrap output", async () => {
  const states = [];
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" }, {
    sshCommand: process.execPath, onState: (state, detail) => states.push({ state, ...detail }),
  });
  const child = new EventEmitter();
  child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.stdin = new PassThrough(); child.kill = () => {};
  child.stdin.on("finish", () => {
    child.stdout.write('{"token":"test-bearer"}');
    child.stderr.write("debug1: verbose configuration details\nposix_spawnp: No such file or directory\nConnection closed by UNKNOWN port 65535\n");
    child.emit("close", 255);
  });
  connection._spawn = () => child;
  try {
    await assert.rejects(connection.ready(), error => error.sshClient === process.execPath && error.fatal &&
      error.sshError === "posix_spawnp: No such file or directory\nConnection closed by UNKNOWN port 65535" &&
      !error.message.includes("test-bearer") && !error.message.includes("verbose configuration"));
    assert.equal(states.at(-1).state, "error");
    assert.equal(states.at(-1).sshClient, process.execPath);
    assert.match(states.at(-1).sshError, /posix_spawnp/);
  } finally { connection.close(); }
});

test("a Windows SFTP relay reset retries even when the exit code is not 255", async () => {
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" });
  const child = new EventEmitter();
  child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.stdin = new PassThrough(); child.kill = () => {};
  child.stdin.on("finish", () => {
    child.stderr.write("FATAL: send() failed, 10054\nclient_loop: send disconnect: Broken pipe\n");
    child.emit("close", 3328);
  });
  try {
    await assert.rejects(connection._readChild(child, { label: "OpenSSH SFTP upload", timeout: 1000, sftp: true }),
      error => error.transport && !error.fatal && error.sshError.includes("10054"));
  } finally { connection.close(); }
});

test("executor bootstrap starts a new upload, then resumes the same staging file", async () => {
  const manifest = JSON.parse(await readFile(new URL("./remote-exec-assets.json", import.meta.url), "utf8"));
  const directory = await mkdtemp(join(tmpdir(), "umeko-ssh-asset-test-"));
  const asset = join(directory, manifest.assets["windows-x64"].name);
  const connection = new RemoteConnection({ host: "existing-alias", platform: "windows" }, { assetsDir: directory });
  const root = "C:\\Users\\test\\remote";
  const binary = `${root}\\codex-exec-server.exe`;
  const staging = [], uploads = [];
  const listener = { port: 41000, token: "x".repeat(48) };
  connection._ssh = async source => {
    if (leaseReply(source)) return leaseReply(source);
    if (!source.includes("$arch=")) return JSON.stringify(listener);
    staging.push(source.match(/'upload-([a-f0-9]+)'/)?.[1]);
    return JSON.stringify({ arch: "x64", root, binary, present: false, staged: staging.length > 1 });
  };
  connection._sftpUpload = async (local, remote, { resume }) => {
    assert.equal(local, asset);
    uploads.push({ remote, resume });
    if (!resume) throw Object.assign(new Error("Connection reset"), { transport: true });
  };
  try {
    await writeFile(asset, "synthetic payload");
    await assert.rejects(connection._bootstrap(), /Connection reset/);
    assert.deepEqual(await connection._bootstrap(), listener);
    assert.ok(staging[0]);
    assert.deepEqual(staging, [staging[0], staging[0]]);
    assert.deepEqual(uploads, [false, true].map(resume => ({ remote: `${root}/upload-${staging[0]}`, resume })));
  } finally {
    connection.close();
    await unlink(asset);
    await rmdir(directory);
  }
});

test("request cancellation interrupts waiting for shared recovery without stopping the connection", async () => {
  const connection = new FakeConnection(); let release;
  connection._bootstrap = () => new Promise(resolve => { release = resolve; });
  const controller = new AbortController(); const promise = connection.rpc("fs/readFile", {}, { signal: controller.signal });
  controller.abort(); await assert.rejects(promise, { name: "AbortError" });
  assert.equal(connection.closed, false); assert.equal(connection.calls.length, 0);
  release({ port: 41000, token: "x".repeat(48) });
  await connection.ready();
  connection.close();
});

test("a recovered link keeps retrying after three failures and caps the interval at one minute", async () => {
  const connection = new FakeConnection();
  const delays = [], states = [];
  connection.options.onState = (state, detail) => states.push({ state, ...detail });
  connection.options.reconnectSleep = async ms => { delays.push(ms); };
  await connection.ready();
  const outage = Object.assign(new Error("SSH command timed out"), {
    transport: true, sshError: "Connection timed out during banner exchange",
  });
  let attempts = 0;
  connection._bootstrap = async () => {
    if (attempts++ < 8) throw outage;
    return { port: 41000, token: "x".repeat(48) };
  };
  try {
    connection._drop();
    const waiting = ["fs/readFile", "environment/info"].map(method => connection.rpc(method, {}));
    await Promise.all(waiting);
    assert.equal(attempts, 9);
    assert.deepEqual(delays, [2000, 4000, 8000, 16000, 32000, 60000, 60000, 60000, 60000]);
    const retryStates = states.filter(state => state.retryAfterMs);
    assert.deepEqual(retryStates.map(state => state.attempt), [1, 2, 3, 4, 5, 6, 7, 8, 9]);
    for (const state of retryStates) {
      assert.equal(state.outageStartedAt, retryStates[0].outageStartedAt);
      assert.equal(state.outageNoticeAt, state.outageStartedAt + 600_000);
      assert.ok(state.nextRetryAt >= state.outageStartedAt + state.retryAfterMs);
    }
    assert.equal(states.at(-1).recovered, true);
    assert.equal(states.at(-1).resumed, true);
    assert.equal(states.at(-1).outageStartedAt, retryStates[0].outageStartedAt);
  } finally { connection.close(); }
});

test("a tool wait ends with SSH stderr while background recovery and other waiters continue", async context => {
  context.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1000 });
  const connection = new FakeConnection();
  const diagnostic = "Connection timed out during banner exchange";
  let attempting, release;
  const reconnecting = new Promise(resolve => { attempting = resolve; });
  connection.options.reconnectSleep = async () => {};
  let attempts = 0;
  connection._bootstrap = async () => {
    if (attempts++ === 0) throw Object.assign(new Error(diagnostic), { transport: true, sshError: diagnostic });
    await new Promise(resolve => { release = resolve; attempting(); });
    return { port: 41000, token: "x".repeat(48) };
  };
  try {
    const pending = connection.waitForReady();
    await reconnecting;
    context.mock.timers.tick(10 * 60_000);
    await assert.rejects(pending, {
      code: "REMOTE_RECONNECT_TIMEOUT", state: "reconnecting", attempt: 1, sshError: diagnostic,
    });
    assert.equal(connection.waiters.size, 0);
    // Never connected yet: the retry is still part of the first connection.
    assert.equal(connection.state, "connecting");
    assert.ok(connection.connecting);
    const next = connection.waitForReady();
    release();
    assert.deepEqual(await next, info);
    assert.equal(connection.state, "connected");
  } finally { connection.close(); }
});

test("closing an environment interrupts retry backoff and releases its tool waiters", async () => {
  const connection = new FakeConnection();
  let backingOff;
  const announced = new Promise(resolve => { backingOff = resolve; });
  connection.options.onState = (_state, detail) => { if (detail.retryAfterMs) backingOff(); };
  connection._bootstrap = async () => { throw Object.assign(new Error("connection reset"), { transport: true }); };
  const pending = connection.waitForReady();
  await announced;
  const recovery = connection.connecting;
  connection.close();
  await assert.rejects(pending, { name: "AbortError" });
  await assert.rejects(recovery, { name: "AbortError" });
  assert.equal(connection.waiters.size, 0);
  assert.equal(connection.state, "disconnected");
});

test("already attached recovery keeps the same resume ID through detach skew", async context => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  const connection = new FakeConnection([
    { sessionId: "retained", environmentInfo: info },
    new RemoteRpcError({ code: -32600, message: "session retained is already attached to another connection" }),
    { sessionId: "retained", environmentInfo: info },
  ]);
  let retrying; const announced = new Promise(resolve => { retrying = resolve; });
  connection.options.onState = (_state, detail) => { if (detail.attempt === 2 && detail.retryAfterMs) retrying(); };
  try {
    await connection.ready(); connection._drop(); const recovery = connection.ready();
    context.mock.timers.tick(2000);
    await announced; context.mock.timers.tick(4000); await recovery;
    assert.equal(connection.sessionGeneration, 1);
    assert.deepEqual(connection.calls.filter(call => call.method === "initialize").map(call => call.params.resumeSessionId), [undefined, "retained", "retained"]);
  } finally { connection.close(); }
});

test("tunnel readiness is confirmed by the owning OpenSSH child before bearer use", async () => {
  const connection = new RemoteConnection({ host: "existing-alias", platform: "linux" }); let captured;
  connection._spawn = args => {
    captured = args;
    const child = new EventEmitter(); child.stdin = new PassThrough(); child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.exitCode = null; child.signalCode = null; child.kill = () => {};
    const localPort = args[args.indexOf("-L") + 1].split(":")[1];
    process.nextTick(() => child.stderr.write(`debug1: Local forwarding listening on 127.0.0.1 port ${localPort}.\n`));
    return child;
  };
  try {
    const port = await connection._forward(40000);
    assert.ok(port > 0); assert.ok(captured.includes("-v")); assert.ok(captured.includes("ExitOnForwardFailure=yes"));
    assert.ok(captured.includes("ClearAllForwardings=no"));
  } finally { connection.close(); }
});

for (const [client, channel, lineBreak] of [
  ["8.9p1", "new [direct-tcpip]", "\n"],
  ["9.1p1 (CRLF)", "new [direct-tcpip]", "\r\n"],
  ["9.2p1 (CRLF)", "new direct-tcpip [direct-tcpip] (inactive timeout: 0)", "\r\n"],
]) {
  test(`recognizes forwarding denial from OpenSSH ${client}`, async () => {
    const connection = new RemoteConnection({ host: "fixture", platform: "linux" });
    connection._spawn = args => {
      const child = new EventEmitter();
      child.stdin = new PassThrough(); child.stdout = new PassThrough(); child.stderr = new PassThrough();
      child.exitCode = null; child.signalCode = null; child.kill = () => {};
      const port = args[args.indexOf("-L") + 1].split(":")[1];
      const lines = [
        `debug1: Local forwarding listening on 127.0.0.1 port ${port}.`,
        `debug1: Connection to port ${port} forwarding to 127.0.0.1 port 41001 requested.`,
        `debug1: channel 1: ${channel}`,
        "channel 1: open failed: administratively prohibited: open failed",
        "",
      ].join(lineBreak);
      const split = lines.indexOf(lineBreak) + 1;
      child.stderr.write(lines.slice(0, split));
      child.stderr.write(lines.slice(split));
      return child;
    };
    try {
      await connection._forward(41001);
      assert.equal(await connection.localForward.refusedBefore(Date.now() + 20), true);
    } finally { connection.close(); }
  });
}

test("the Windows SSH session bridge keeps its stderr to one plain line within the cmd.exe limit", async () => {
  const marker = "0123456789abcdef".repeat(2);
  const script = windowsSessionScript(65535, marker);
  assert.doesNotMatch(script, /Add-Type-ms|Stopwatch/);
  const lines = script.split("\n");
  assert.deepEqual(lines.slice(0, 3), ["$ErrorActionPreference = 'Stop'", "$ProgressPreference = 'SilentlyContinue'", "try {"]);
  const handler = lines.lastIndexOf("} catch {");
  assert.ok(handler > 0);
  const body = lines.slice(3, handler).join("\n");
  for (const step of ["Add-Type -TypeDefinition @'", "$client = [Net.Sockets.TcpClient]::new('127.0.0.1', 65535)", "[UmekoSessionPipe]::Copy($client, $ready)"]) {
    assert.ok(body.includes(step), step);
  }
  const failure = lines.slice(handler + 1).join("\n");
  assert.match(failure, /'umeko-windows-session: ' \+ \$_\.Exception\.GetBaseException\(\)\.Message/);
  assert.match(failure, /\n  exit 1\n\}$/);

  const connection = new RemoteConnection({ host: "fixture", platform: "windows" });
  const child = new EventEmitter();
  child.stdin = new PassThrough(); child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.kill = () => {};
  let args, client;
  connection._spawn = value => { args = value; return child; };
  connection._openSocket = port => new Promise((resolve, reject) => {
    client = connect(port, "127.0.0.1", resolve);
    client.once("error", reject);
  });
  try {
    await connection._openSessionSocket({ port: 65535, token: "unused" });
    while (!args) await new Promise(resolve => setImmediate(resolve));
    const command = args.at(-1);
    assert.ok(command.length <= 8191, `${command.length} characters`);
    const wrapper = Buffer.from(command.split(" ").at(-1), "base64").toString("utf16le");
    const sent = inflateRawSync(Buffer.from(wrapper.match(/FromBase64String\('([^']+)'\)/)[1], "base64")).toString();
    const sessionMarker = sent.match(/GetBytes\('([0-9a-f]{32})'/)[1];
    assert.equal(sent, windowsSessionScript(65535, sessionMarker));
  } finally {
    client?.destroy();
    child.emit("exit", 0);
    child.emit("close", 0);
    connection.close();
  }
});

test("an SSH session child exiting clears the active tunnel reference", async () => {
  const connection = new RemoteConnection({ host: "fixture", platform: "linux" });
  const child = new EventEmitter();
  child.stdin = new PassThrough(); child.stdout = new PassThrough(); child.stderr = new PassThrough(); child.kill = () => {};
  connection._spawn = () => child;
  let client;
  connection._openSocket = port => new Promise((resolve, reject) => {
    client = connect(port, "127.0.0.1", resolve);
    client.once("error", reject);
  });
  try {
    await connection._openSessionSocket({ port: 41001, token: "unused" });
    assert.equal(connection.tunnel, child);
    child.emit("exit", 0);
    assert.equal(connection.tunnel, null);
  } finally {
    client?.destroy();
    child.emit("close", 0);
    connection.close();
  }
});

test("requesting local network sharing during an SSH session leaves the connection open", async () => {
  const connection = new FakeConnection();
  await connection.ready();
  connection.useSshSession = true;
  const socket = connection.socket;
  try {
    const route = await connection.setNetworkMode("on");
    assert.equal(route.message, "服务器拒绝 SSH 反向转发，无法使用本机网络");
    assert.equal(connection.socket, socket);
    assert.equal(connection.networkRevision, 0);
  } finally { connection.close(); }
});

test("a retry during the first connection reports connecting; after a session it reports reconnecting", async () => {
  const connection = new FakeConnection();
  const states = [];
  connection.options.onState = state => states.push(state);
  connection.options.reconnectSleep = async () => {};
  let failures = 1;
  connection._bootstrap = async () => {
    if (failures-- > 0) throw Object.assign(new Error("SSH command failed (exit 255)"), { transport: true });
    return { port: 41000, token: "x".repeat(48) };
  };
  try {
    await connection.ready();
    assert.deepEqual(states, ["connecting", "connecting", "connecting", "connected"]);
    states.length = 0;
    failures = 1;
    connection._drop();
    connection._lost();
    await connection.ready();
    assert.ok(states.includes("reconnecting"), states.join(","));
    assert.ok(!states.includes("connecting"), states.join(","));
    assert.equal(states.at(-1), "connected");
  } finally { connection.close(); }
});

// Bootstrap of a Windows remote over SFTP with a scripted remote: discovery
// reports this connection's staging file, sha256 commands answer from
// \`remoteDigest\`, install fails once when asked to.
async function stagedBootstrap({ stagedSize, remoteDigest, failInstallOnce = false, platform = "windows" }) {
  const manifest = JSON.parse(await readFile(new URL("./remote-exec-assets.json", import.meta.url), "utf8"));
  const directory = await mkdtemp(join(tmpdir(), "umeko-staged-test-"));
  const name = manifest.assets[`${platform}-x64`].name;
  const payload = "synthetic executor payload";
  await writeFile(join(directory, name), payload);
  const connection = new RemoteConnection({ host: "existing-alias", platform }, { assetsDir: directory });
  connection.sftpUploadId = "aaaaaaaaaaaa";
  const root = platform === "windows" ? "C:\\Users\\test\\remote" : "/home/test/remote";
  const binary = platform === "windows" ? `${root}\\codex-exec-server.exe` : `${root}/codex-exec-server`;
  const listener = { port: 41000, token: "x".repeat(48) };
  const calls = { uploads: [], digests: 0, installs: 0 };
  let failInstall = failInstallOnce, size = stagedSize;
  connection._ssh = async (source, options = {}) => {
    if (leaseReply(source)) return leaseReply(source);
    if (source.includes("uname -m") || source.includes("$arch=")) {
      const staged = size >= 0;
      return platform === "windows"
        ? JSON.stringify({ arch: "x64", root, binary, present: false, staged, stagedSize: size })
        : ["x64", root, binary, "false", String(staged), String(size)].join("\n");
    }
    if (source.includes("Get-FileHash") || source.includes("sha256sum")) { calls.digests++; return `${remoteDigest(payload)}\n`; }
    if (options.inputFile) { calls.uploads.push("stream"); size = payload.length; return ""; }
    if (source.includes("Move-Item") || source.includes("tar -xzf")) {
      calls.installs++;
      if (failInstall) { failInstall = false; throw Object.assign(new Error("SSH command failed (exit 255)"), { transport: true }); }
      return "";
    }
    return platform === "windows" ? JSON.stringify(listener) : `${listener.port}\n${listener.token}`;
  };
  connection._sftpUpload = async (_local, remote, { resume }) => {
    calls.uploads.push(resume ? "resume" : "fresh");
    assert.equal(remote, `${root}/upload-aaaaaaaaaaaa`);
    size = payload.length;
  };
  return { connection, calls, listener, payload, cleanup: async () => { connection.close(); await fs.rm(directory, { recursive: true, force: true }); } };
}
const sha = text => createHash("sha256").update(text).digest("hex");

test("a retry after a failed install uses the complete staged upload instead of resuming onto it", async () => {
  // SFTP with a per-connection staging name is used from a Windows client or to
  // a Windows server (remote-transport.mjs _bootstrap: `sftp`). A Linux client
  // uploading to a Linux server streams with `cat` to a new name each attempt,
  // so it has no staging file to reuse and uploads again.
  for (const platform of ["windows", "linux"]) {
    const sftp = process.platform === "win32" || platform === "windows";
    const run = await stagedBootstrap({ stagedSize: -1, remoteDigest: sha, failInstallOnce: true, platform });
    try {
      // First attempt: the upload completes, then the install command fails.
      await assert.rejects(run.connection._bootstrap(), /exit 255/);
      assert.deepEqual(run.calls.uploads, [sftp ? "fresh" : "stream"], platform);
      assert.deepEqual(await run.connection._bootstrap(), run.listener);
      if (sftp) {
        // The staged file is complete and its digest matches: no resume
        // (which OpenSSH refuses for a same-size destination), no new upload.
        assert.deepEqual(run.calls.uploads, ["fresh"], platform);
        assert.equal(run.calls.digests, 1);
      } else {
        assert.deepEqual(run.calls.uploads, ["stream", "stream"], platform);
        assert.equal(run.calls.digests, 0);
      }
      assert.equal(run.calls.installs, 2);
    } finally { await run.cleanup(); }
  }
});

test("a staged upload is resumed only while shorter; a complete one with another digest or a longer one is uploaded again", async () => {
  const payload = "synthetic executor payload";
  const cases = [
    { stagedSize: 5, remoteDigest: sha, expected: ["resume"], digests: 0 },
    { stagedSize: payload.length, remoteDigest: () => "0".repeat(64), expected: ["fresh"], digests: 1 },
    { stagedSize: payload.length + 10, remoteDigest: sha, expected: ["fresh"], digests: 0 },
    { stagedSize: -1, remoteDigest: sha, expected: ["fresh"], digests: 0 },
  ];
  for (const item of cases) {
    const run = await stagedBootstrap(item);
    try {
      assert.deepEqual(await run.connection._bootstrap(), run.listener);
      assert.deepEqual(run.calls.uploads, item.expected, JSON.stringify(item.stagedSize));
      assert.equal(run.calls.digests, item.digests);
    } finally { await run.cleanup(); }
  }
});

test("discovery reports the staging file size on Linux and Windows", () => {
  const linux = discoveryScript("linux", "abc123def456");
  assert.match(linux, /staged_size=\$\(wc -c < "\$root\/"'upload-abc123def456'/);
  assert.match(linux, /"\$staged" "\$staged_size"$/m);
  const windows = discoveryScript("windows", "abc123def456");
  assert.match(windows, /\$stagedSize=\(Get-Item -LiteralPath \$stagedPath\)\.Length/);
  assert.match(windows, /staged=\(\$stagedSize -ge 0\);stagedSize=\$stagedSize/);
});

// A fake Windows server that keeps the executor folder's state for several
// connections: the bootstrap lock is one at a time (as the native mutex), the
// upload lease and the installed executor are shared.
function sharedWindowsServer({ staleSeconds = 90 } = {}) {
  const root = "C:\\Users\\test\\remote";
  const binary = `${root}\\codex-exec-server.exe`;
  const listener = { port: 41000, token: "x".repeat(48) };
  const server = { present: false, lease: null, uploads: [], installs: 0, refreshes: 0, root, binary, listener };
  server.ssh = async source => {
    if (source.includes("$arch=")) return JSON.stringify({ arch: "x64", root, binary, present: server.present, staged: false });
    const owner = source.match(/ReadAllText\(\$umekoLease\) -(?:ne|eq) '([^']+)'/)?.[1];
    if (source.includes("WriteLine('acquired')")) {
      if (server.present) return "present";
      if (server.lease && server.lease.owner !== owner && Date.now() - server.lease.at < staleSeconds * 1000) return "wait";
      server.lease = { owner, at: Date.now() };
      return "acquired";
    }
    if (source.includes("Move-Item")) {
      server.installs++; server.present = true;
      if (server.lease?.owner === owner) server.lease = null;
      return "";
    }
    if (source.includes("SetLastWriteTimeUtc")) { if (server.lease?.owner === owner) { server.lease.at = Date.now(); server.refreshes++; } return ""; }
    if (source.includes("Remove-Item -LiteralPath $umekoLease")) { if (server.lease?.owner === owner) server.lease = null; return ""; }
    return JSON.stringify(listener);
  };
  return server;
}

async function windowsAssets() {
  const manifest = JSON.parse(await readFile(new URL("./remote-exec-assets.json", import.meta.url), "utf8"));
  const directory = await mkdtemp(join(tmpdir(), "umeko-upload-once-"));
  await writeFile(join(directory, manifest.assets["windows-x64"].name), "synthetic payload");
  return directory;
}

test("two connections to a fresh server upload the executor once; the other waits and uses it", async () => {
  // The desktop service and a Pi session each have their own RemoteConnection
  // (remote-service.mjs, bridge.mjs). Observed: two staging files grew at the same time during one first connect.
  const directory = await windowsAssets();
  const server = sharedWindowsServer();
  let releaseUpload;
  const uploading = new Promise(resolve => { releaseUpload = resolve; });
  const connect = () => {
    const connection = new RemoteConnection({ host: "shared-alias", platform: "windows" },
      { assetsDir: directory, uploadLeasePollMs: 10, uploadLeaseRefreshMs: 20 });
    connection._ssh = server.ssh;
    connection._sftpUpload = async (_local, remote) => { server.uploads.push(remote); await uploading; };
    return connection;
  };
  const first = connect(), second = connect();
  try {
    const both = Promise.all([first._bootstrap(), second._bootstrap()]);
    for (let i = 0; i < 100 && server.uploads.length === 0; i++) await new Promise(resolve => setTimeout(resolve, 10));
    // Both have asked for the lease several times by now; one uploads, one waits.
    await new Promise(resolve => setTimeout(resolve, 100));
    assert.equal(server.uploads.length, 1, "only one connection uploads while the other waits");
    assert.ok(server.refreshes > 0, "the uploader keeps its lease fresh");
    releaseUpload();
    assert.deepEqual(await both, [server.listener, server.listener]);
    assert.equal(server.uploads.length, 1);
    assert.equal(server.installs, 1);
    assert.equal(server.lease, null, "the install step removes the lease");
  } finally {
    first.close(); second.close();
    await fs.rm(directory, { recursive: true, force: true });
  }
});

test("a failed upload frees the lease, and a lease that is not refreshed is taken over", async () => {
  const directory = await windowsAssets();
  const server = sharedWindowsServer({ staleSeconds: 0.05 });
  const connection = new RemoteConnection({ host: "shared-alias", platform: "windows" }, { assetsDir: directory, uploadLeasePollMs: 10 });
  connection._ssh = server.ssh;
  let fail = true;
  connection._sftpUpload = async remote => {
    server.uploads.push(remote);
    if (fail) { fail = false; throw Object.assign(new Error("Connection reset"), { transport: true }); }
  };
  try {
    await assert.rejects(connection._bootstrap(), /Connection reset/);
    assert.equal(server.lease, null, "a failed upload releases its lease");
    // A lease left by an uploader that is gone (never refreshed) goes stale.
    server.lease = { owner: "gone00000000", at: Date.now() };
    assert.deepEqual(await connection._bootstrap(), server.listener);
    assert.equal(server.installs, 1);
    assert.equal(server.uploads.length, 2);
  } finally {
    connection.close();
    await fs.rm(directory, { recursive: true, force: true });
  }
});
