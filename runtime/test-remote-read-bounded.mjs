// Large remote reads: the read tool must stay inside the exec-server message
// limit, and the transport must not replay a request whose reply was too big.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { WebSocketServer } from "ws";
import * as piTools from "@earendil-works/pi-coding-agent";
import { createRemoteWorkspaceExtension } from "./remote-workspace-tools.mjs";
import { RemoteConnection } from "./remote-transport.mjs";
import { nativePathFromUri } from "./remote-paths.mjs";

const MiB = 1024 * 1024;
const info = {
  cwd: "file:///home/dev",
  userHomeDir: "file:///home/dev",
  platformOs: "linux",
  shell: { name: "bash", path: "/bin/bash" },
};

// Loopback test servers use the 30000-39999 range.
async function listenInRange(options) {
  for (let attempt = 0; attempt < 50; attempt++) {
    const port = 30000 + Math.floor(Math.random() * 10000);
    const server = new WebSocketServer({ host: "127.0.0.1", port, ...options });
    const ok = await new Promise(resolve => {
      server.once("listening", () => resolve(true));
      server.once("error", () => resolve(false));
    });
    if (ok) return server;
    await new Promise(resolve => server.close(resolve));
  }
  throw new Error("no free loopback port in 30000-39999");
}

/**
 * A loopback server that speaks the exec-server JSON-RPC methods the read tool
 * uses (codex rust-v0.172.0 protocol.rs): fs/getMetadata, fs/readFile,
 * fs/open, fs/readBlock (1..=1 MiB per block), fs/close.
 */
async function startExecServer({ files = new Map(), sizes = new Map(), onRequest } = {}) {
  const calls = [];
  const handles = new Map();
  let largestFrame = 0;
  const server = await listenInRange({});
  server.on("connection", socket => {
    const reply = (id, result) => {
      const text = JSON.stringify({ id, result });
      largestFrame = Math.max(largestFrame, Buffer.byteLength(text));
      socket.send(text);
    };
    const fail = (id, message) => socket.send(JSON.stringify({ id, error: { code: -32000, message } }));
    socket.on("message", async bytes => {
      const message = JSON.parse(bytes.toString());
      if (message.id === undefined) return;
      calls.push({ method: message.method, params: message.params });
      if (await onRequest?.(message, socket, { reply, fail })) return;
      const params = message.params || {};
      const native = params.path ? nativePathFromUri(params.path, "linux") : undefined;
      switch (message.method) {
        case "initialize": return reply(message.id, { sessionId: "read-session", environmentInfo: info });
        case "environment/info": return reply(message.id, info);
        case "fs/getMetadata": {
          if (files.has(native) || sizes.has(native)) {
            const size = sizes.get(native) ?? files.get(native).length;
            return reply(message.id, { isDirectory: false, isFile: true, isSymlink: false, size, createdAtMs: 0, modifiedAtMs: 0 });
          }
          return fail(message.id, `No such file or directory (os error 2): ${native}`);
        }
        case "fs/readFile": {
          if (!files.has(native)) return fail(message.id, `No such file or directory (os error 2): ${native}`);
          return reply(message.id, { dataBase64: files.get(native).toString("base64") });
        }
        case "fs/open": {
          if (!files.has(native)) return fail(message.id, `No such file or directory (os error 2): ${native}`);
          handles.set(params.handleId, files.get(native));
          return reply(message.id, { handleId: params.handleId });
        }
        case "fs/readBlock": {
          const data = handles.get(params.handleId);
          if (!data) return fail(message.id, `unknown file handle ${params.handleId}`);
          if (!(params.len >= 1 && params.len <= MiB)) return fail(message.id, `file read block length must be between 1 and ${MiB}`);
          const chunk = data.subarray(params.offset, params.offset + params.len);
          return reply(message.id, { chunk: chunk.toString("base64"), eof: chunk.length < params.len });
        }
        case "fs/close": handles.delete(params.handleId); return reply(message.id, {});
        default: return fail(message.id, `unexpected method ${message.method}`);
      }
    });
  });
  return {
    server,
    calls,
    count: method => calls.filter(call => call.method === method).length,
    get largestFrame() { return largestFrame; },
    close: () => new Promise(resolve => {
      for (const client of server.clients) client.terminate();
      server.close(resolve);
    }),
  };
}

function connect(server, options = {}) {
  const connection = new RemoteConnection({ host: "existing-alias", platform: "linux" }, {
    sshCommand: process.execPath,
    reconnectDelaysMs: [20],
    ...options,
  });
  connection._bootstrap = async () => ({ port: server.server.address().port, token: "t".repeat(48) });
  connection._forward = async port => port;
  return connection;
}

function readTool(connection, localCwd) {
  const registered = new Map();
  createRemoteWorkspaceExtension({
    remoteWorkspace: { environment: "srv", host: "dev-host", platform: "linux", remotePath: "/home/dev/app" },
    getEntry: async () => ({ name: "srv", host: "dev-host", platform: "linux", connection }),
    emit: () => {},
    localCwd,
    toolsApi: piTools,
  })({ registerTool: def => registered.set(def.name, def), on: () => {} });
  return registered.get("read");
}

async function within(ms, promise, what) {
  let timer;
  try {
    return await Promise.race([
      promise,
      new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`${what} did not return within ${ms} ms`)), ms); }),
    ]);
  } finally { clearTimeout(timer); }
}

// About 28 MB of log lines: larger than 24 MiB, so a whole-file reply is over the 32 MiB message limit once base64 encoded.
function bigLog() {
  const lines = [];
  for (let index = 1; index <= 370_000; index++) lines.push(`2026-12-14T08:00:00Z worker-${index % 17} request ${index} completed in ${index % 997} ms ${"x".repeat(index % 23)}`);
  return Buffer.from(lines.join("\n") + "\n", "utf8");
}

async function localRead(localDir, name, data, params) {
  const file = path.join(localDir, name);
  writeFileSync(file, data);
  const result = await piTools.createReadToolDefinition(localDir).execute("local", { ...params, path: file });
  return result.content;
}

test("reading a 28 MB server file returns Pi's local result without a whole-file request and without looping", async () => {
  const data = bigLog();
  assert.ok(data.length > 28_000_000 && Math.ceil(data.length / 3) * 4 > 32 * MiB, `fixture is ${data.length} bytes`);
  const files = new Map([["/home/dev/app/big.log", data]]);
  const server = await startExecServer({ files });
  const connection = connect(server);
  const localDir = mkdtempSync(path.join(tmpdir(), "umeko-read-bounded-"));
  try {
    const read = readTool(connection, localDir);
    const first = await within(60_000, read.execute("r1", { path: "big.log" }), "remote read of the 28 MB file");
    assert.deepEqual(first.content, await localRead(localDir, "big.log", data, {}));
    assert.match(first.content[0].text, /Use offset=\d+ to continue/);
    const tail = await within(60_000, read.execute("r2", { path: "big.log", offset: 369_990, limit: 5 }), "remote read near the end");
    assert.deepEqual(tail.content, await localRead(localDir, "big.log", data, { offset: 369_990, limit: 5 }));
    assert.equal(server.count("fs/readFile"), 0, "a large file must not be fetched with one fs/readFile");
    assert.ok(server.largestFrame < 2 * MiB, `largest reply frame was ${server.largestFrame} bytes`);
    assert.equal(server.count("fs/open"), server.count("fs/close"), "every opened handle is closed");
    assert.equal(server.count("initialize"), 1, "the connection was never dropped");
  } finally {
    connection.close();
    await server.close();
    rmSync(localDir, { recursive: true, force: true });
  }
});

test("small server files keep the single metadata plus fs/readFile path and match Pi's local read", async () => {
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==", "base64");
  const text = Buffer.from("alpha\nbeta needle\ngamma\n", "utf8");
  const files = new Map([["/home/dev/app/hello.txt", text], ["/home/dev/app/logo.png", png]]);
  const server = await startExecServer({ files });
  const connection = connect(server);
  const localDir = mkdtempSync(path.join(tmpdir(), "umeko-read-small-"));
  try {
    const read = readTool(connection, localDir);
    for (const params of [{}, { offset: 2 }, { offset: 1, limit: 1 }]) {
      const result = await read.execute("t", { path: "hello.txt", ...params });
      assert.deepEqual(result.content, await localRead(localDir, "hello.txt", text, params));
    }
    const image = await read.execute("i", { path: "logo.png" });
    assert.ok(image.content.some(block => block.type === "image" && block.mimeType === "image/png"));
    await assert.rejects(read.execute("m", { path: "missing.txt" }), /No such file/);
    assert.equal(server.count("fs/readFile"), 4, "one whole-file read per small file read");
    assert.equal(server.count("fs/open"), 0);
  } finally {
    connection.close();
    await server.close();
    rmSync(localDir, { recursive: true, force: true });
  }
});

test("a server file too large to hold in memory fails with the exec-server limit instead of loading it", async () => {
  const head = Buffer.alloc(8192, 0x41);
  const huge = 600 * MiB;
  const server = await startExecServer({
    files: new Map([["/home/dev/app/huge.bin", head]]),
    sizes: new Map([["/home/dev/app/huge.bin", huge]]),
  });
  const connection = connect(server);
  const localDir = mkdtempSync(path.join(tmpdir(), "umeko-read-huge-"));
  try {
    const read = readTool(connection, localDir);
    // Fractional offsets take Pi's whole-file path, which needs the full buffer.
    await assert.rejects(
      within(30_000, read.execute("h", { path: "huge.bin", offset: 1.5 }), "whole-file read of a huge file"),
      /file is too large to read: limit is 536870912 bytes/,
    );
    assert.equal(server.count("fs/readFile"), 0);
    assert.ok(server.count("fs/readBlock") <= 1, "only the type sniff block is read");
  } finally {
    connection.close();
    await server.close();
    rmSync(localDir, { recursive: true, force: true });
  }
});

test("a reply over the 32 MiB message limit fails once with a clear error and is not replayed", async () => {
  const oversize = "A".repeat(33 * MiB);
  const server = await startExecServer({
    onRequest: (message, _socket, { reply }) => {
      if (message.method !== "fs/readFile") return false;
      reply(message.id, { dataBase64: oversize });
      return true;
    },
  });
  const connection = connect(server);
  try {
    await connection.ready();
    await assert.rejects(
      within(20_000, connection.rpc("fs/readFile", { path: "file:///home/dev/app/big.log", followSymlinks: true }), "oversize request"),
      error => error.code === "REMOTE_PAYLOAD_TOO_LARGE" && !error.transport && /32 MiB/.test(error.message),
    );
    assert.equal(server.count("fs/readFile"), 1, "the oversize request was sent once");
    // The connection itself recovers for later requests.
    assert.deepEqual(await within(20_000, connection.rpc("environment/info", {}), "request after recovery"), info);
  } finally {
    connection.close();
    await server.close();
  }
});

test("a server close for a message too big (1009) is not replayed either", async () => {
  const server = await startExecServer({
    onRequest: (message, socket) => {
      if (message.method !== "fs/writeFile") return false;
      socket.close(1009, "message too big");
      return true;
    },
  });
  const connection = connect(server);
  try {
    await connection.ready();
    await assert.rejects(
      within(20_000, connection.rpc("fs/writeFile", { path: "file:///home/dev/app/out.bin", dataBase64: "AAAA" }, { retry: true }), "write closed with 1009"),
      { code: "REMOTE_PAYLOAD_TOO_LARGE" },
    );
    assert.equal(server.count("fs/writeFile"), 1);
  } finally {
    connection.close();
    await server.close();
  }
});

test("a plain connection drop still replays a read", async () => {
  let dropped = false;
  const server = await startExecServer({
    files: new Map([["/home/dev/app/a.txt", Buffer.from("ok")]]),
    onRequest: (message, socket) => {
      if (message.method !== "fs/readFile" || dropped) return false;
      dropped = true;
      socket.terminate();
      return true;
    },
  });
  const connection = connect(server);
  try {
    await connection.ready();
    const result = await within(20_000, connection.rpc("fs/readFile", { path: "file:///home/dev/app/a.txt" }), "replayed read");
    assert.equal(Buffer.from(result.dataBase64, "base64").toString(), "ok");
    assert.equal(server.count("fs/readFile"), 2);
  } finally {
    connection.close();
    await server.close();
  }
});

test("with another request in flight, the oversize request is sent at most twice and the other one completes", async () => {
  const oversize = "A".repeat(33 * MiB);
  let heldListing;
  const server = await startExecServer({
    onRequest: (message, _socket, { reply }) => {
      if (message.method === "fs/readDirectory") {
        // The first listing waits until the oversize reply has been sent.
        if (!heldListing) { heldListing = message; return true; }
        reply(message.id, { entries: [] });
        return true;
      }
      if (message.method !== "fs/readFile") return false;
      setTimeout(() => reply(message.id, { dataBase64: oversize }), 50);
      return true;
    },
  });
  const connection = connect(server);
  try {
    await connection.ready();
    const listing = connection.rpc("fs/readDirectory", { path: "file:///home/dev/app" });
    while (!heldListing) await new Promise(resolve => setTimeout(resolve, 10));
    const big = connection.rpc("fs/readFile", { path: "file:///home/dev/app/big.log" });
    await assert.rejects(within(30_000, big, "oversize request with company"), { code: "REMOTE_PAYLOAD_TOO_LARGE" });
    assert.deepEqual(await within(30_000, listing, "listing replay"), { entries: [] });
    assert.ok(server.count("fs/readFile") <= 2, `oversize request sent ${server.count("fs/readFile")} times`);
  } finally {
    connection.close();
    await server.close();
  }
});

test("a read handle lost in the middle of a large file is reopened at the same offset", async () => {
  const data = bigLog();
  let dropped = false;
  const server = await startExecServer({
    files: new Map([["/home/dev/app/big.log", data]]),
    onRequest: (message, _socket, { fail }) => {
      if (message.method !== "fs/readBlock" || dropped || message.params.offset < 8 * MiB) return false;
      dropped = true;
      fail(message.id, `unknown file handle \`${message.params.handleId}\``);
      return true;
    },
  });
  const connection = connect(server);
  const localDir = mkdtempSync(path.join(tmpdir(), "umeko-read-reopen-"));
  try {
    const read = readTool(connection, localDir);
    const result = await within(60_000, read.execute("r", { path: "big.log", offset: 369_990, limit: 5 }), "read with a lost handle");
    assert.deepEqual(result.content, await localRead(localDir, "big.log", data, { offset: 369_990, limit: 5 }));
    assert.ok(dropped);
    assert.equal(server.count("fs/open"), 2);
  } finally {
    connection.close();
    await server.close();
    rmSync(localDir, { recursive: true, force: true });
  }
});
