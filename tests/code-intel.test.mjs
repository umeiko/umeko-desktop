import test from "node:test";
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
