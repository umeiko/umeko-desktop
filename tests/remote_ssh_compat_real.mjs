// CI-only: real legacy Bash, netcat, and OpenSSH; no model or gateway required.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createServer } from "node:net";
import { setTimeout as delay } from "node:timers/promises";
import test from "node:test";
import { WebSocketServer } from "../runtime/node_modules/ws/wrapper.mjs";
import { RemoteConnection } from "../runtime/remote-transport.mjs";
import { runRemoteProcess } from "../runtime/remote-process.mjs";

const listener = port => ({ port, token: "x".repeat(48) });

function localBridge(path) {
  const connection = new RemoteConnection({ host: "fixture", platform: "linux" });
  let child, exited;
  const output = [];
  connection._spawn = args => {
    child = spawn("/bin/sh", ["-c", args.at(-1)], { env: { ...process.env, PATH: path }, detached: true });
    exited = once(child, "exit");
    child.stdout.on("data", bytes => output.push(bytes));
    child.stderr.on("data", bytes => process.stderr.write(bytes));
    return child;
  };
  return {
    connection, output,
    async ended() {
      const [code] = await Promise.race([exited, delay(5000, undefined, { ref: false }).then(() => { throw Error("bridge did not exit"); })]);
      assert.throws(() => process.kill(-child.pid, 0), { code: "ESRCH" });
      return code;
    },
    close() {
      connection.close();
      if (child) {
        try { process.kill(-child.pid, "SIGKILL"); }
        catch (error) { if (error.code !== "ESRCH") throw error; }
      }
    },
  };
}

async function checkBridge(path, ending) {
  const server = new WebSocketServer({ host: "127.0.0.1", port: 0 });
  await once(server, "listening");
  const accepted = once(server, "connection");
  const bridge = localBridge(path);
  try {
    await bridge.connection._openSessionSocket(listener(server.address().port));
    const [peer] = await accepted;
    peer.on("message", bytes => peer.send(bytes));
    const message = once(bridge.connection.socket, "message");
    bridge.connection.socket.send("bridge data");
    assert.equal((await message)[0].toString(), "bridge data");
    if (ending === "server") peer.close();
    else bridge.connection.socket.close();
    await bridge.ended();
  } finally {
    bridge.close();
    for (const client of server.clients) client.terminate();
    server.close();
  }
}

const bash = process.env.UMEKO_TEST_BASH42_PATH;
const netcat = process.env.UMEKO_TEST_NC_PATH;
for (const side of ["server", "client"]) {
  test(`Bash 4.2 bridge carries data and releases both copy processes after ${side} closes`, { skip: !bash, timeout: 15_000 },
    () => checkBridge(bash, side));
}

test("netcat bridge marks readiness only after a real peer replies", { skip: !netcat, timeout: 15_000 }, async () => {
  await checkBridge(netcat, "server");
  const unused = createServer();
  unused.listen(0, "127.0.0.1");
  await once(unused, "listening");
  const port = unused.address().port;
  unused.close();
  await once(unused, "close");
  const bridge = localBridge(netcat);
  try {
    await assert.rejects(bridge.connection._openSessionSocket(listener(port)));
    await bridge.ended();
    assert.equal(Buffer.concat(bridge.output).length, 0);
  } finally { bridge.close(); }
});

test("OpenSSH 8.x connects to a no-forwarding sshd and the official executor", {
  skip: !process.env.UMEKO_TEST_LEGACY_SSH_HOST, timeout: 40_000,
}, async () => {
  const connection = new RemoteConnection({ host: process.env.UMEKO_TEST_LEGACY_SSH_HOST, platform: "linux" }, {
    sshCommand: "/usr/bin/ssh", assetsDir: process.env.UMEKO_TEST_REMOTE_ASSETS,
  });
  try {
    await connection.waitForReady(AbortSignal.timeout(25_000));
    assert.equal(connection.useSshSession, true);
    const result = await runRemoteProcess(connection, "linux", {
      argv: ["/bin/sh", "-c", "yes x | head -c 196608; printf 'last\\n'; exit 7"], timeoutMs: 10_000,
    });
    assert.equal(result.stdout.length, 196613);
    assert.equal(result.stdout.slice(-5), "last\n");
    assert.equal(result.exitCode, 7);
    console.log(JSON.stringify({ shell: "Bash 4.2 bridge", sshSession: true, bytes: result.stdout.length, exitCode: result.exitCode }));
  } finally { connection.close(); }
});
