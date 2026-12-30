import test from "node:test";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import assert from "node:assert/strict";
import { mkdir, mkdtemp, readdir, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { codeIntelExtension } from "../runtime/code-intel.mjs";

async function setup(t, lookup) {
  const dir = await mkdtemp(join(tmpdir(), "code-intel-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const cwd = join(dir, "src"),
    data = join(dir, "data");
  await mkdir(cwd);
  await mkdir(data);
  await writeFile(join(cwd, "lib.py"), "def sample(): pass\nsample()\n");
  const tools = {};
  codeIntelExtension(data, lookup).factory({
    registerTool(tool) {
      assert.equal(tool.annotations.readOnlyHint, true);
      tools[tool.name] = async (args) =>
        (await tool.execute("id", args, undefined, undefined, { cwd })).details;
    },
  });
  return { cwd, data, ...tools };
}

test("native bridge enforces boundaries and reflects edits without a persistent index", async (t) => {
  const { cwd, data, symbol_outline, find_references } = await setup(t);
  await assert.rejects(symbol_outline({ path: ".." }), /Outside workspace/);
  const outline = await symbol_outline({ path: "lib.py" });
  assert.equal(outline.results[0].name, "sample");
  const before = await find_references({ symbol: "sample" });
  assert.equal(before.results.length, 2);
  await writeFile(join(cwd, "lib.py"), "def update(): pass\nupdate()\n");
  assert.deepEqual((await find_references({ symbol: "sample" })).results, []);
  assert.deepEqual(await readdir(data), []);
});

const harness = String.raw`import { writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
let buffer = Buffer.alloc(0);
function send(id,result) {
  const body = JSON.stringify({jsonrpc:"2.0",id,result});
  process.stdout.write("Content-Length: "+Buffer.byteLength(body)+"\r\n\r\n"+body);
}
process.stdin.on("data", chunk => {
  buffer = Buffer.concat([buffer,chunk]);
  for (;;) {
    const i = buffer.indexOf("\r\n\r\n");
    if (i < 0) break;
    const end = i+4+Number(/Content-Length: (\d+)/.exec(buffer.toString("ascii",0,i))[1]);
    if (buffer.length < end) break;
    const m = JSON.parse(buffer.toString("utf8",i+4,end));
    buffer = buffer.subarray(end);
    if (m.method === "initialize") {
      if (process.env.GOCACHE !== process.cwd() || process.env.TMPDIR !== process.cwd()) process.exit(2);
      writeFileSync("server.tmp","temporary");
      send(m.id,{capabilities:{referencesProvider:true}});
    }
    if (m.method === "textDocument/references") {
      const {uri} = m.params.textDocument;
      if (fileURLToPath(uri) !== resolve("lib.py") || m.params.position.character !== 4) process.exit(3);
      send(m.id,[{uri,range:{start:{line:1,character:0},end:{line:1,character:6}}}]);
    }
  }
});`;

test("LSP accepts encoded drives and Unicode paths and ignores unrelated URIs", async (t) => {
  const variant = harness.replace('resolve("lib.py")', 'resolve("中文 目录/lib.py")')
    .replace("send(m.id,[{uri,range:", String.raw`
      if (!uri.includes("%E4%B8%AD%E6%96%87%20%E7%9B%AE%E5%BD%95")) process.exit(4);
      const encoded = uri.replace(/^file:\/\/\/([A-Za-z]):/, (_, drive) => "file:///" + drive.toLowerCase() + "%3A");
      send(m.id,[{uri:"untitled:doc"}, {uri:"file:///%ZZ"}, {uri:encoded,range:`);
  const { cwd, find_references } = await setup(t, () => ({
    language: "python", command: [process.execPath, "--input-type=module", "-e", variant],
  }));
  await mkdir(join(cwd, "中文 目录"));
  await writeFile(join(cwd, "中文 目录/lib.py"), "def sample(): pass\nsample()\n");
  const page = await find_references({ symbol: "sample", path: "中文 目录", useLsp: true });
  assert.equal(page.backend, "lsp+tree-sitter");
  assert.equal(page.results[1].semantic, true);
  assert.equal(page.results[0].path, "中文 目录/lib.py");
  assert.equal(page.anchor, "中文 目录/lib.py:1:5");
});

test("a dead owner's scratch copy is removed while a live owner's survives", async (t) => {
  const { data, find_references } = await setup(t, () => ({
    language: "python", command: [process.execPath, "--input-type=module", "-e", harness],
  }));
  const parent = join(data, "cache", "code-intel");
  const dead = spawnSync(process.execPath, ["-e", ""], { windowsHide: true });
  assert.equal(dead.status, 0);
  const live = "query-" + process.pid + "-live";
  await mkdir(join(parent, live), { recursive: true });
  await mkdir(join(parent, "query-" + dead.pid + "-dead"));
  await find_references({ symbol: "sample", useLsp: true });
  assert.deepEqual(await readdir(parent), [live]);
});

test("byte-limited outlines and references resume at exactly the next record", async (t) => {
  const { cwd, symbol_outline, find_references } = await setup(t);
  const names = Array.from({ length: 17 }, (_, i) => "名字".repeat(18) + i);
  names[0] = "字".repeat(600);
  await writeFile(join(cwd, "lib.py"), names.map(name => "def " + name + "(): sample()\n").join(""));
  for (const [tool, args] of [[symbol_outline, { path: "lib.py" }], [find_references, { symbol: "sample" }]]) {
    const lines = [];
    for (;;) {
      const page = await tool({ ...args, offset: lines.length, maxBytes: 512 });
      assert.ok(Buffer.byteLength(JSON.stringify(page)) <= 512);
      assert.ok(page.results.length);
      if (!lines.length) assert.equal(page.results[0].clipped, true);
      lines.push(...page.results.map(row => row.line));
      if (page.nextOffset == null) break;
      assert.equal(page.truncated, true);
      assert.equal(page.nextOffset, lines.length);
      assert.ok(lines.length < names.length);
    }
    assert.deepEqual(lines, names.map((_, i) => i + 1));
  }
});

test("escaped sources exceeding the JSON budget preserve the complete AST page", async (t) => {
  const { cwd, data, find_references } = await setup(t);
  for (let i = 0; i < 3; i++) await writeFile(join(cwd, i + ".py"), "\x1b".repeat(850000));
  const page = await find_references({ symbol: "sample", useLsp: true });
  assert.deepEqual(page, {
    backend: "tree-sitter",
    truncated: false,
    results: [
      { path: "lib.py", line: 1, column: 5, kind: "definition", scope: "" },
      { path: "lib.py", line: 2, column: 1, kind: "call", scope: "" },
    ],
  });
  assert.deepEqual(await readdir(data), []);
});

test("oversized source sets fall back without copying a partial workspace", async (t) => {
  const { cwd, data, find_references } = await setup(t, () => ({
    language: "python", command: [process.execPath, "--input-type=module", "-e", harness],
  }));
  for (let i = 0; i < 5; i++) await writeFile(join(cwd, "z" + i + ".py"), "#".repeat(900000));
  const page = await find_references({ symbol: "sample", limit: 1, useLsp: true });
  assert.equal(page.backend, "tree-sitter");
  assert.equal(page.nextOffset, 1);
  assert.deepEqual(await readdir(data), []);
});

test("SDK child uses the host data directory for LSP scratch files", async (t) => {
  const { cwd, data } = await setup(t);
  const { DefaultResourceLoader, SettingsManager } = await import("../runtime/subagent-sdk.mjs");
  const host = Symbol.for("umeko:tool-permission-host");
  const previous = globalThis[host];
  const original = process.env.PATH;
  t.after(() => { globalThis[host] = previous; process.env.PATH = original; });
  globalThis[host] = { getPolicy: () => ({ dataDir: data }) };
  const server = join(data, "node_modules", "pyright");
  await mkdir(server, { recursive: true });
  await writeFile(join(server, "package.json"), '{"type":"module"}');
  const script = join(server, "langserver.index.js");
  await writeFile(script, harness);
  if (process.platform !== "win32")
    await writeFile(join(data, "pyright-langserver"), "#!/bin/sh\nexec \"" + process.execPath + "\" \"" + script + "\"\n", { mode: 0o755 });
  process.env.PATH = data;
  const loader = new DefaultResourceLoader({ cwd, agentDir: data, settingsManager: SettingsManager.inMemory({}), noExtensions: true });
  const tools = {};
  loader.extensionFactories.find(item => item.name === "code-intel").factory({
    registerTool(tool) { tools[tool.name] = tool; },
  });
  const page = await tools.find_references.execute("id", { symbol: "sample", useLsp: true }, undefined, undefined, { cwd });
  assert.equal(page.details.backend, "lsp+tree-sitter");
  assert.deepEqual(await readdir(join(data, "cache", "code-intel")), []);
});

test("default Explore includes navigation before custom tool restrictions are applied", async () => {
  const { createJiti } = await import("../runtime/node_modules/jiti/lib/jiti.mjs");
  const jiti = createJiti(import.meta.url, { moduleCache: false, tryNative: false, fsCache: false,
    alias: { "#src/config/default-agents": fileURLToPath(new URL("../runtime/subagent-defaults.mjs", import.meta.url)) } });
  const { AgentTypeRegistry } = await jiti.import(new URL(
    "../runtime/node_modules/@gotgenes/pi-subagents/src/config/agent-types.ts", import.meta.url).href);
  const custom = new Map();
  const registry = new AgentTypeRegistry(() => custom);
  for (const name of ["symbol_outline", "find_references"])
    assert.ok(registry.getToolNamesForType("Explore").includes(name));
  custom.set("Explore", { name: "Explore", toolNames: ["read"] });
  registry.reload();
  assert.deepEqual(registry.getToolNamesForType("Explore"), ["read"]);
});

test("stdio LSP confirms matches in a disposable app-data copy", async (t) => {
  const { cwd, data, find_references } = await setup(t, () => ({
    language: "python",
    command: [process.execPath, "--input-type=module", "-e", harness],
  }));
  const page = await find_references({ symbol: "sample", useLsp: true });
  assert.equal(page.backend, "lsp+tree-sitter");
  assert.equal(page.results[1].semantic, true);
  assert.equal(page.anchor, "lib.py:1:5");
  assert.equal("sources" in page, false);
  assert.deepEqual(await readdir(cwd), ["lib.py"]);
  assert.deepEqual(await readdir(join(data, "cache", "code-intel")), []);
});

for (const [label, command] of [
  ["missing", ["missing-language-server"]],
  ["timeout", [process.execPath, "-e", "setInterval(()=>{},1000)"]],
])
  test("AST fallback on " + label, { timeout: 5000 }, async (t) => {
    const { find_references, data } = await setup(t, () => ({ command, language: "python", timeout: 400 }));
    const result = await find_references({ symbol: "sample", useLsp: true });
    assert.equal(result.backend, "tree-sitter");
    assert.equal(result.results.length, 2);
    assert.deepEqual(await readdir(join(data, "cache", "code-intel")), []);
  });
