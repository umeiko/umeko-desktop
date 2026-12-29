// workspaceOp readFile: whole-file fetch in several replies through `offset`.
import test from "node:test";
import assert from "node:assert/strict";
import { createRemoteEnvironments } from "./remote-environments.mjs";
import { RemoteConnection } from "./remote-transport.mjs";

const settings = { name: "dev-linux", host: "dev-host", platform: "linux" };
const content = Buffer.from(Array.from({ length: 700 * 1024 }, (_, i) => i % 251));

function mockServer(context, reads) {
  context.mock.method(RemoteConnection.prototype, "waitForReady", async () => (
    { platformOs: "linux", userHomeDir: "file:///home/umeko-dev", cwd: "file:///home/umeko-dev" }));
  context.mock.method(RemoteConnection.prototype, "rpc", async (method, params) => {
    if (method === "fs/getMetadata") return { isFile: true, isDirectory: false, size: content.length };
    if (method === "fs/readFile") { reads.push({ whole: true }); return { dataBase64: content.toString("base64") }; }
    if (method === "fs/open" || method === "fs/close") return {};
    if (method === "fs/readBlock") {
      reads.push({ offset: params.offset, len: params.len });
      const chunk = content.subarray(params.offset, params.offset + params.len);
      return { chunk: chunk.toString("base64"), eof: params.offset + chunk.length >= content.length };
    }
    throw new Error(`Unexpected RPC ${method}`);
  });
}

test("readFile with offset continues where the previous reply stopped", async context => {
  const reads = [];
  mockServer(context, reads);
  const environments = createRemoteEnvironments({ request: async () => ({ ok: true, environments: [settings] }), emit: () => {} });
  try {
    const parts = [];
    let offset = 0;
    for (;;) {
      const res = await environments.workspaceOp({ name: settings.name, op: "readFile", path: "/home/umeko-dev/app/big.log", offset, maxBytes: 300 * 1024 });
      assert.equal(res.ok, true);
      assert.equal(res.size, content.length);
      const data = Buffer.from(res.dataBase64, "base64");
      parts.push(data);
      offset += data.length;
      if (!res.truncated) break;
    }
    assert.deepEqual(Buffer.concat(parts), content);
    assert.equal(parts.length, 3);
    assert.ok(reads.some(read => read.offset === 300 * 1024));
    assert.ok(!reads.some(read => read.whole));
  } finally { environments.dispose(); }
});

test("readFile without offset keeps the single-reply path for small files", async context => {
  const reads = [];
  mockServer(context, reads);
  const environments = createRemoteEnvironments({ request: async () => ({ ok: true, environments: [settings] }), emit: () => {} });
  try {
    const res = await environments.workspaceOp({ name: settings.name, op: "readFile", path: "/home/umeko-dev/app/big.log" });
    assert.equal(res.ok, true);
    assert.equal(res.truncated, false);
    assert.equal(res.offset, undefined);
    assert.deepEqual(reads, [{ whole: true }]);
  } finally { environments.dispose(); }
});
