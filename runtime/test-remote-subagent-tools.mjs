// New sub-agents in a remote project session get the server tools: the
// subagent-sdk loader adds the factory the bridge publishes, and the child's
// read and bash run on the server without touching the local mirror folder.
import test from "node:test";
import assert from "node:assert/strict";
import path from "node:path";
import { mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as piTools from "@earendil-works/pi-coding-agent";
import { createRemoteWorkspaceExtension } from "./remote-workspace-tools.mjs";
import { nativePathFromUri, normalizeRemotePath, remotePathToUri } from "./remote-paths.mjs";

const FACTORY = Symbol.for("umeko:remote-workspace-factory");

function fakeServer(files) {
  const calls = [];
  const norm = value => normalizeRemotePath(nativePathFromUri(value, "linux"), "linux");
  const dirs = new Set(["/home/umeko-dev", "/home/umeko-dev/app"]);
  const outputs = new Map();
  const connection = {
    state: "connected",
    async ready() { return { cwd: remotePathToUri("/home/umeko-dev", "linux"), userHomeDir: remotePathToUri("/home/umeko-dev", "linux"), platformOs: "linux" }; },
    async waitForReady() { return this.ready(); },
    async rpc(method, params = {}) {
      calls.push({ method, path: params.path ? norm(params.path) : undefined, argv: params.argv, cwd: params.cwd });
      if (method === "fs/canonicalize") return { path: params.path };
      if (method === "fs/getMetadata") {
        const name = norm(params.path);
        if (files.has(name)) return { isFile: true, isDirectory: false, isSymlink: false, size: files.get(name).length };
        if (dirs.has(name)) return { isFile: false, isDirectory: true, isSymlink: false, size: 0 };
        throw new Error(`ENOENT: no such file or directory: ${name}`);
      }
      if (method === "fs/readFile") return { dataBase64: files.get(norm(params.path)).toString("base64") };
      if (method === "process/start") {
        if (params.argv.slice(1, 4).join(" ") === "-i -l -c") return { processId: params.processId };
        outputs.set(params.processId, `SERVER:${params.argv.join(" ")}@${params.cwd}\n`);
        return { processId: params.processId };
      }
      if (method === "process/read") {
        const text = outputs.get(params.processId) || "";
        outputs.delete(params.processId);
        return { chunks: text ? [{ stream: "stdout", chunk: Buffer.from(text).toString("base64"), seq: 1 }] : [], nextSeq: 2, exited: true, closed: true, exitCode: 0 };
      }
      if (method === "process/terminate") return {};
      throw new Error(`Unexpected RPC: ${method}`);
    },
  };
  return { calls, entry: { name: "dev-linux", host: "dev-host", platform: "linux", connection, windowsBashPath: undefined } };
}

test("sub-agent loader adds the remote workspace tools and they run on the server", async () => {
  const root = mkdtempSync(path.join(tmpdir(), "umeko-remote-child-"));
  const mirror = path.join(root, "remote-workspaces", "dev-linux", "app-1a2b3c4d");
  const agentDir = path.join(root, "agent");
  try {
    for (const dir of [mirror, agentDir]) mkdirSync(dir, { recursive: true });
    writeFileSync(path.join(mirror, "README.md"), "MIRROR COPY\n");
    const server = fakeServer(new Map([["/home/umeko-dev/app/README.md", Buffer.from("SERVER README\n")]]));
    globalThis[FACTORY] = () => createRemoteWorkspaceExtension({
      remoteWorkspace: { environment: "dev-linux", host: "dev-host", platform: "linux", remotePath: "/home/umeko-dev/app" },
      getEntry: async () => server.entry, emit: () => {}, localCwd: mirror, toolsApi: piTools,
    });
    const { DefaultResourceLoader } = await import("./subagent-sdk.mjs");
    const settingsManager = piTools.SettingsManager.inMemory({});
    const loader = new DefaultResourceLoader({ cwd: mirror, agentDir, settingsManager, noExtensions: true });
    const remote = loader.extensionFactories.filter(item => item.name === "remote-workspace");
    assert.equal(remote.length, 1);
    assert.equal(loader.extensionFactories.some(item => item.name === "umeko-edit"), false,
      "the remote workspace extension already supplies edit");

    const tools = new Map();
    remote[0].factory({ registerTool: def => tools.set(def.name, def), on: () => {} });
    const read = await tools.get("read").execute("1", { path: "README.md" });
    assert.match(read.content[0].text, /SERVER README/);
    assert.doesNotMatch(read.content[0].text, /MIRROR COPY/);
    const bash = await tools.get("bash").execute("2", { command: "cat README.md" });
    assert.match(bash.content[0].text, /^SERVER:.*cat README\.md@file:\/\/\/home\/umeko-dev\/app/);
    assert.ok(server.calls.some(call => call.method === "fs/readFile" && call.path === "/home/umeko-dev/app/README.md"));
    // The mirror holds only the file placed there before the calls.
    assert.deepEqual(readdirSync(mirror), ["README.md"]);
  } finally {
    delete globalThis[FACTORY];
    rmSync(root, { recursive: true, force: true });
  }
});

test("local sessions get no remote workspace tools in sub-agents", async () => {
  const root = mkdtempSync(path.join(tmpdir(), "umeko-local-child-"));
  try {
    delete globalThis[FACTORY];
    const { DefaultResourceLoader } = await import("./subagent-sdk.mjs");
    const loader = new DefaultResourceLoader({ cwd: root, agentDir: path.join(root, "agent"), settingsManager: piTools.SettingsManager.inMemory({}), noExtensions: true });
    assert.equal(loader.extensionFactories.some(item => item.name === "remote-workspace"), false);
    assert.equal(loader.extensionFactories.filter(item => item.name === "umeko-edit").length, 1);
  } finally { rmSync(root, { recursive: true, force: true }); }
});
