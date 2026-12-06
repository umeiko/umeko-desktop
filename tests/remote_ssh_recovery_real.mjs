// Run explicitly in CI against the runner's owned sshd.
import assert from "node:assert/strict";
import { readFile, readFileSync, unlinkSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { promisify } from "node:util";
import { createRemoteCommands } from "../runtime/remote-command.mjs";
import { runRemoteProcess } from "../runtime/remote-environments.mjs";
import { createRemoteFiles } from "../runtime/remote-files.mjs";
import { RemoteConnection } from "../runtime/remote-transport.mjs";

const [host, home, directory, assetsDir, mode = "all"] = process.argv.slice(2);
const control = join(directory, "ssh-control");
mkdirSync(control, { recursive: true });
process.env.UMEKO_SSH_TEST_CONTROL = control;
const states = [];
const connection = new RemoteConnection({ host, platform: "linux" }, {
  assetsDir,
  sshWrapper: ["python3", "tests/fixtures/remote_ssh_shim.py"],
  onState(state, detail) {
    states.push({ state, at: Date.now(), attempt: detail.attempt, recovered: detail.recovered, resumed: detail.resumed });
  },
});
const commands = createRemoteCommands(connection);
const files = createRemoteFiles(connection);
const output = (event, details) => console.log(JSON.stringify({ event, host, ...details }));
const read = promisify(readFile);

function interrupt(phase) {
  const blocked = join(control, "blocked");
  const clients = readFileSync(join(control, "clients.jsonl"), "utf8").trim().split("\n").map(line => JSON.parse(line));
  const client = clients.findLast(row => row.ownerPid === connection.tunnel?.pid);
  assert.ok(client, { phase, clients });
  const start = Date.now();
  const stateIndex = states.length;
  writeFileSync(blocked, phase);
  process.kill(client.pid, "SIGTERM");
  return delay(30_000).then(async () => {
    unlinkSync(blocked);
    await connection.waitForReady(AbortSignal.timeout(120_000));
    const status = states.slice(stateIndex);
    output("recovered", { phase, requestedOutageMs: 30_000, elapsedMs: Date.now() - start, status });
    assert.ok(status.some(row => row.state === "reconnecting"), status);
    assert.equal(status.at(-1)?.state, "connected");
    assert.equal(status.at(-1)?.resumed, true);
  });
}

try {
  if (mode === "negative") {
    let diagnostic;
    connection.options.onState = (state, detail) => {
      states.push(state);
      diagnostic = detail.sshError || diagnostic;
    };
    await assert.rejects(connection.waitForReady(AbortSignal.timeout(15_000)));
    output("connection-error", { diagnostic, states, usedSession: !!connection.useSshSession });
    assert.match(diagnostic || "", new RegExp(home, "i"));
    assert.ok(!connection.useSshSession);
    assert.ok(!states.includes("connected"));
  } else {
    await exercise();
  }
} finally {
  connection.close();
}

async function exercise() {
  await connection.waitForReady(AbortSignal.timeout(60_000));
  const expectedSession = host === "ci-no-forward";
  assert.equal(!!connection.useSshSession, expectedSession);
  output("transport", { usedSession: !!connection.useSshSession, status: connection.networkStatus });

  if (mode === "all") {
    await interrupt("idle");

    const background = await commands.execute({ command: "printf 'first\\n'; sleep 35; printf 'last\\n'; exit 7", yieldMs: 1000 });
    assert.equal(background.status, "running", background);
    const backgroundOutage = interrupt("background");
    let result = background;
    let backgroundText = result.output || "";
    while (result.status === "running") {
      result = await commands.execute({ action: "read", sessionId: background.sessionId, yieldMs: 1000 });
      backgroundText += result.output || "";
    }
    await backgroundOutage;
    output("background", { beforeDrop: background.output, totalOutput: backgroundText, exitCode: result.exitCode });
    assert.equal(backgroundText, "first\nlast\n");
    assert.equal(result.exitCode, 7);
  }
  let foregroundOutage;
  const readPages = [];
  const rpc = connection.rpc.bind(connection);
  connection.rpc = async (method, params, options) => {
    const reply = await rpc(method, params, options);
    if (method === "process/read") {
      readPages.push({ afterSeq: params.afterSeq, nextSeq: reply.nextSeq, processId: params.processId,
        chunks: reply.chunks.map(chunk => chunk.seq), exitCode: reply.exitCode });
    }
    return reply;
  };
  const foreground = await runRemoteProcess(connection, "linux", {
    argv: ["/bin/bash", "-c", "printf 'first\\n'; sleep 35; printf 'last\\n'; exit 7"],
    timeoutMs: 90_000,
    onData(chunk) {
      if (!foregroundOutage && chunk.toString().includes("first")) foregroundOutage = interrupt("foreground");
    },
  });
  await foregroundOutage;
  connection.rpc = rpc;
  assert.ok(foregroundOutage);
  const observed = readPages.filter(page => page.chunks.length || page.exitCode !== null);
  const retained = await rpc("process/read", { processId: observed[0].processId, afterSeq: null, waitMs: 0 });
  const chunks = retained.chunks.map(chunk => ({ seq: chunk.seq, text: Buffer.from(chunk.chunk, "base64").toString("utf8") }));
  output("foreground", { totalOutput: foreground.stdout, exitCode: foreground.exitCode, pages: observed, retained: chunks });
  assert.equal(chunks.map(chunk => chunk.text).join(""), "first\nlast\n");
  assert.equal(foreground.exitCode, 7);
  if (mode === "all") assert.equal(foreground.stdout, "first\nlast\n");

  const source = join(directory, "upload.bin");
  const destination = join(directory, "download.bin");
  const payloadBytes = 50_000_000;
  writeFileSync(source, Buffer.alloc(payloadBytes, "0123456789"));
  const path = home + "/work/recovery.bin";
  let transferOutage;
  const notified = [];
  const upload = await files.execute({ action: "upload", path, localPath: source }, {
    onUpdate(progress) {
      notified.push(progress.bytes);
      if (!transferOutage && progress.bytes > 0) transferOutage = interrupt("upload");
    },
  });
  await transferOutage;
  const download = await files.execute({ action: "download", path, localPath: destination });
  output("transfer", { uploadedBytes: upload.bytes, downloadedBytes: download.bytes, firstConfirmedChunk: notified[0],
    nextConfirmedChunk: notified[1], sha256: upload.changes[0]?.sha256 });
  assert.ok(transferOutage);
  assert.equal(upload.bytes, payloadBytes);
  assert.equal(download.bytes, payloadBytes);
  assert.equal(notified.at(-1), payloadBytes);
  assert.ok(notified.every((n, i) => i === 0 || n > notified[i - 1]));
  assert.ok((await read(source)).equals(await read(destination)));
}
