import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { randomBytes } from "node:crypto";
import { once } from "node:events";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { connect, createServer } from "node:net";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { performance } from "node:perf_hooks";
import { setTimeout as delay } from "node:timers/promises";
import { runRemoteProcess } from "../runtime/remote-process.mjs";
import { RemoteConnection } from "../runtime/remote-transport.mjs";

const executorPath = process.argv[2];
const config = process.env.UMEKO_WINDOWS_SSH_CONFIG;
const clients = [process.env.UMEKO_WINDOWS_NATIVE_SSH, process.env.UMEKO_WINDOWS_GIT_SSH];
assert.ok(executorPath && config && clients.every(Boolean));

const fixture = await mkdtemp(join(tmpdir(), "umeko-windows-ssh-"));
const token = randomBytes(32).toString("hex");
const tokenFile = join(fixture, "token");
await writeFile(tokenFile, token);
const reservation = createServer().listen(0, "127.0.0.1");
await once(reservation, "listening");
const port = reservation.address().port;
await new Promise(resolve => reservation.close(resolve));
const listener = { port, token };
const executor = spawn(executorPath, [
  "--listen", `ws://127.0.0.1:${port}`, "--ws-auth", "capability-token", "--ws-token-file", tokenFile,
], { cwd: dirname(executorPath), windowsHide: true, stdio: ["ignore", "ignore", "inherit"] });
const executorExit = once(executor, "exit");

const cleanupTimeoutMs = 5_000;
const trackedCommands = new Set();

function bridges(commands) {
  if (!commands.size) return [];
  const script = `
    $selections = [Console]::In.ReadToEnd() | ConvertFrom-Json
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | ForEach-Object {
      if ($_.CommandLine -match ' -EncodedCommand "?([A-Za-z0-9+/=]+)' -and $selections -contains $Matches[1]) {
        $_.ProcessId
      }
    }`;
  const output = execFileSync("powershell.exe", ["-NoProfile", "-NonInteractive", "-Command", script], {
    input: JSON.stringify([...commands]), encoding: "utf8", windowsHide: true, timeout: cleanupTimeoutMs,
  }).trim();
  return output ? output.split(/\r?\n/).map(Number) : [];
}

async function waitForBridgeExit(commands, label) {
  const start = performance.now();
  let pids;
  do {
    pids = bridges(commands);
    if (!pids.length) {
      console.log(label, { bridgeProcesses: 0, observedMs: Math.round(performance.now() - start), boundMs: cleanupTimeoutMs });
      return;
    }
    await delay(100);
  } while (performance.now() - start < cleanupTimeoutMs);
  assert.deepEqual(pids, [], `${label}: PowerShell bridge processes still running`);
}

class FixtureConnection extends RemoteConnection {
  constructor(client, localPipes = false) {
    super({ host: "bridge-direct", platform: "windows" }, {
      sshCommand: [client, "-F", config],
      reconnectSleep: (_ms, signal) => delay(60_000, null, { signal }),
    });
    this.localPipes = localPipes;
    this.bridgeCommands = new Set();
  }

  _bootstrap() {
    return Promise.resolve(listener);
  }

  _spawn(args, binaryStdout) {
    if (!args.includes("ClearAllForwardings=yes")) return super._spawn(args, binaryStdout);
    const command = args.at(-1);
    const encoded = command.split(" ").at(-1);
    assert.match(encoded, /^[A-Za-z0-9+/=]+$/);
    trackedCommands.add(encoded);
    this.bridgeCommands.add(encoded);
    const [executable, ...commandArgs] = command.split(" ");
    const child = this.localPipes
      ? this._spawnClient(executable, commandArgs, process.env, binaryStdout)
      : super._spawn(args, binaryStdout);
    this.bridgeProcess = child;
    const start = performance.now();
    child.stdout.once("data", () => console.log("bridge first output", { client: this.sshClient, elapsedMs: Math.round(performance.now() - start) }));
    child.stderr.on("data", data => {
      for (const line of String(data).split(/\r?\n/)) {
        if (/Add-Type|Exception|^umeko-windows-session\b/.test(line)) console.log(line);
      }
    });
    return child;
  }
}

async function verifyCommands(connection, scenario) {
  const small = await runRemoteProcess(connection, "windows", {
    argv: ["cmd.exe", "/d", "/c", "echo bridge-ok & exit /b 7"], timeoutMs: 10_000,
  });
  assert.equal(small.stdout.trim(), "bridge-ok");
  assert.equal(small.exitCode, 7);
  const expected = "A".repeat(196_613);
  const large = await runRemoteProcess(connection, "windows", {
    argv: ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "[Console]::Write('A' * 196613); exit 7"],
    timeoutMs: 15_000,
  });
  assert.equal(large.stdout.length, expected.length);
  assert.ok(large.stdout === expected, "all output pages are intact");
  assert.equal(large.exitCode, 7);
  console.log(scenario, { initialized: true, exitCode: small.exitCode, completeStdoutBytes: large.stdout.length });
}

async function sshScenario(client, disconnect) {
  const connection = new FixtureConnection(client);
  const deadline = setTimeout(() => connection.close(), 20_000);
  try {
    await connection.ready();
    clearTimeout(deadline);
    assert.ok(connection.sessionId);
    assert.equal(connection.useSshSession, true);
    assert.ok(connection.bridgeProcess);
    assert.equal(bridges(connection.bridgeCommands).length, 1);
    if (disconnect === "normal") {
      await verifyCommands(connection, client);
      connection.bridgeProcess.stdin.end();
    } else {
      connection.bridgeProcess.kill();
    }
    await waitForBridgeExit(connection.bridgeCommands, `${client} ${disconnect}`);
  } finally {
    clearTimeout(deadline);
    connection.close();
  }
}

async function verifySocketClose() {
  const connections = [new FixtureConnection(clients[0]), new FixtureConnection(clients[0], true)];
  try {
    connections[1].useSshSession = true;
    const deadline = setTimeout(() => connections.forEach(connection => connection.close()), 20_000);
    try {
      await Promise.all(connections.map(connection => connection.ready()));
    } finally { clearTimeout(deadline); }
    for (const connection of connections) assert.equal(bridges(connection.bridgeCommands).length, 1);
    await verifyCommands(connections[1], "ordinary anonymous pipe handles");
    executor.kill();
    await executorExit;
    for (const connection of connections) {
      await waitForBridgeExit(connection.bridgeCommands, connection.localPipes ? "anonymous pipes, executor closed" : "SSH, executor closed");
    }
  } finally {
    for (const connection of connections) connection.close();
  }
}

try {
  for (let attempt = 0; attempt < 100; attempt++) {
    const accepting = await new Promise(resolve => {
      const socket = connect(port, "127.0.0.1");
      socket.once("connect", () => { socket.destroy(); resolve(true); });
      socket.once("error", () => resolve(false));
    });
    if (accepting) break;
    assert.ok(attempt < 99, "the official Windows executor opened its listener");
    await delay(100);
  }
  const failures = [];
  for (const client of clients) {
    try {
      await sshScenario(client, "normal");
      await sshScenario(client, "kill");
    } catch (error) {
      failures.push(`${client}: ${error.stack}`);
    }
  }
  assert.deepEqual(failures, []);
  await verifySocketClose();
} finally {
  try {
    for (const pid of bridges(trackedCommands)) {
      try { process.kill(pid); }
      catch (error) { if (error.code !== "ESRCH") throw error; }
    }
  } finally {
    executor.kill();
    await executorExit;
    await rm(fixture, { recursive: true, force: true });
  }
}
