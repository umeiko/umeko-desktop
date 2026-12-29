import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createRemoteEnvironments } from "./remote-environments.mjs";
import { RemoteConnection } from "./remote-transport.mjs";

const linux = { name: "dev-linux", host: "dev-linux", platform: "linux" };
const windows = { name: "dev-win", host: "dev-win", platform: "windows" };

function registry(settings) {
  return createRemoteEnvironments({
    request: async () => ({ ok: true, environments: [settings] }),
    emit: () => {},
  });
}

async function withEntry(context, settings, info, run, execute) {
  context.mock.method(RemoteConnection.prototype, "waitForReady", async () => info);
  const environments = registry(settings);
  const folder = await fs.mkdtemp(path.join(os.tmpdir(), "umeko-upload-"));
  try {
    const entry = await environments.getEntry(settings.name);
    const calls = [];
    context.mock.method(entry.files, "execute", execute || (async (args, options) => {
      calls.push({ args, signal: options?.signal });
      return { action: args.action, path: args.path, localPath: args.localPath, files: 1, directories: 0, bytes: 7, changes: [] };
    }));
    await run(environments, calls, folder);
  } finally {
    environments.dispose();
    await fs.rm(folder, { recursive: true, force: true });
  }
}

test("upload sends one local file to an absolute server path through the chunked transfer", async context => {
  await withEntry(context, linux, { cwd: "file:///home/umeko-dev/proj", userHomeDir: "file:///home/umeko-dev" }, async (environments, calls, folder) => {
    const local = path.join(folder, "设计 说明.md");
    await fs.writeFile(local, "content");
    const target = "/home/umeko-dev/.local/share/umeko/attachments/s1/设计 说明.md";
    const result = await environments.workspaceOp({ name: linux.name, op: "upload", path: target, localPath: local });
    assert.deepEqual(result, { ok: true, path: target, bytes: 7 });
    assert.deepEqual(calls.map(call => call.args), [{ action: "upload", path: target, localPath: local }]);
  });
});

test("upload keeps an absolute Windows server path", async context => {
  await withEntry(context, windows, { cwd: "file:///D:/home/pc/proj", userHomeDir: "file:///D:/home/pc" }, async (environments, calls, folder) => {
    const local = path.join(folder, "a.bin");
    await fs.writeFile(local, Buffer.from([0, 1, 2]));
    const target = "D:\\home\\pc\\.local\\share\\umeko\\attachments\\s1\\a.bin";
    const result = await environments.workspaceOp({ name: windows.name, op: "upload", path: target, localPath: local });
    assert.equal(result.ok, true);
    assert.deepEqual(calls.map(call => call.args), [{ action: "upload", path: target, localPath: local }]);
  });
});

test("upload refuses a missing local path or a folder and reports transfer errors as results", async context => {
  await withEntry(context, linux, { cwd: "file:///home/umeko-dev/proj", userHomeDir: "file:///home/umeko-dev" }, async (environments, calls, folder) => {
    assert.deepEqual(await environments.workspaceOp({ name: linux.name, op: "upload", path: "a.txt" }), { ok: false, error: "Upload requires localPath" });
    assert.deepEqual(await environments.workspaceOp({ name: linux.name, op: "upload", path: "a.txt", localPath: folder }), { ok: false, error: "Upload source must be a regular file" });
    assert.equal(calls.length, 0);
  });
  context.mock.restoreAll();
  await withEntry(context, linux, { cwd: "file:///home/umeko-dev/proj", userHomeDir: "file:///home/umeko-dev" }, async (environments, calls, folder) => {
    const local = path.join(folder, "a.txt");
    await fs.writeFile(local, "x");
    const result = await environments.workspaceOp({ name: linux.name, op: "upload", path: "/tmp/a.txt", localPath: local });
    assert.equal(result.ok, false);
    assert.equal(result.error, "Transfer SHA-256 mismatch");
  }, async () => { throw new Error("Transfer SHA-256 mismatch"); });
});
