// Runtime tools in a remote project session use the server's files, not the
// local mirror folder. The server is a temporary folder behind a fake connection.
import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { chmod, mkdir, mkdtemp, readFile, readdir, rename, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { chatboxExtension, chatboxItems } from "./chatbox.mjs";
import { createGenerationExtension } from "./generation.mjs";
import { createAuxiliaryVision } from "./auxiliary-vision.mjs";
import { createRecentImagesExtension } from "./recent-images.mjs";
import { createRemoteSessionFs, remotePreviewCachePath, remotePreviewName } from "./remote-session-fs.mjs";
import { nativePathFromUri } from "./remote-paths.mjs";

async function makeWritable(directory) {
  for (const row of await readdir(directory, { withFileTypes: true }).catch(() => [])) {
    const path = join(directory, row.name);
    if (row.isDirectory()) await makeWritable(path);
    else await chmod(path, 0o666).catch(() => {});
  }
}

async function fixture(t, { platform = "linux", remotePath = platform === "windows" ? "C:\\srv\\proj" : "/home/u/proj" } = {}) {
  const base = await mkdtemp(join(tmpdir(), "umeko-remote-session-"));
  t.after(async () => { await makeWritable(base); await rm(base, { recursive: true, force: true }); });
  const serverDir = join(base, "server"), dataDir = join(base, "data");
  const mirror = join(dataDir, "remote-workspaces", "lab", "proj-0123abcd");
  await mkdir(mirror, { recursive: true });
  const toLocal = value => platform === "windows"
    ? join(serverDir, ...value.replace(/^([A-Za-z]):/, "$1").split(/[\\/]+/).filter(Boolean))
    : join(serverDir, ...value.split("/").filter(Boolean));
  const sizes = new Map(), calls = [];
  const missing = value => Object.assign(new Error(`No such file or directory (os error 2): ${value}`), {});
  const connection = {
    platform,
    async waitForReady() { return { userHomeDir: platform === "windows" ? "C:\\home\\u" : "/home/u", cwd: remotePath }; },
    async rpc(method, params) {
      const target = nativePathFromUri(params.path, platform);
      calls.push([method, target]);
      if (method === "fs/getMetadata") {
        const info = await stat(toLocal(target)).catch(() => null);
        if (!info) throw missing(target);
        return { isFile: info.isFile(), isDirectory: info.isDirectory(), isSymlink: false,
          size: sizes.get(target) ?? info.size, modifiedAtMs: 1700000000000 };
      }
      if (method === "fs/canonicalize") {
        if (!await stat(toLocal(target)).catch(() => null)) throw missing(target);
        return { path: params.path };
      }
      if (method === "fs/remove") { await rm(toLocal(target), { force: true }); return {}; }
      throw new Error(`unexpected ${method}`);
    },
  };
  const files = {
    async execute(args) {
      calls.push([args.action, args.path]);
      if (args.action === "download") {
        // Like the real transfer: write a temporary file, then rename over the target.
        const part = `${args.localPath}.part-test`;
        await mkdir(dirname(args.localPath), { recursive: true });
        await writeFile(part, await readFile(toLocal(args.path)));
        await rename(part, args.localPath);
        return { action: "download" };
      }
      if (args.action === "write") {
        await mkdir(dirname(toLocal(args.path)), { recursive: true });
        await writeFile(toLocal(args.path), Buffer.from(args.content, args.encoding === "base64" ? "base64" : "utf8"));
        return { action: "write" };
      }
      throw new Error(`unexpected ${args.action}`);
    },
  };
  const remoteWorkspace = { environment: "lab", host: "devbox", platform, remotePath };
  const remoteFs = createRemoteSessionFs({ remoteWorkspace, getEntry: async () => ({ platform, connection, files }), dataDir });
  const put = async (serverPath, content) => {
    await mkdir(dirname(toLocal(serverPath)), { recursive: true });
    await writeFile(toLocal(serverPath), content);
  };
  return { base, dataDir, mirror, remoteFs, remoteWorkspace, put, toLocal, sizes, calls };
}

function chatbox(remoteFs) {
  const tools = [], entries = [];
  chatboxExtension({ registerTool: tool => tools.push(tool), appendEntry: (...entry) => entries.push(entry) },
    () => ({}), () => {}, () => remoteFs);
  return { tool: tools[0], entries };
}

const expectedCache = (dataDir, serverPath, platform) => join(dataDir, "cache", "remote-previews",
  createHash("sha256").update(`lab:${serverPath}`).digest("hex").slice(0, 16), remotePreviewName(serverPath, platform));

test("cache path uses the desktop rule: environment and server path digest, safe server basename", () => {
  assert.equal(remotePreviewName("/home/u/a:b?.md", "linux"), "a_b_.md");
  assert.equal(remotePreviewName("C:\\srv\\x\\设计 说明.md", "windows"), "设计 说明.md");
  assert.equal(remotePreviewName("/home/u/dir/", "linux"), "preview.txt");
  // Same results as the desktop's ntpath/posixpath based rule.
  assert.equal(remotePreviewName("C:\\srv\\a:b|c.txt", "windows"), "a_b_c.txt");
  assert.equal(remotePreviewName("C:foo", "windows"), "foo");
  assert.equal(remotePreviewName("\\\\srv\\share", "windows"), "share");
  assert.equal(remotePreviewName("/home/u/a\\b.md", "linux"), "a_b.md");
  assert.equal(remotePreviewName("/x/" + "长".repeat(130), "linux"), "长".repeat(120));
  const path = remotePreviewCachePath("D", "lab", "/home/u/a.md", "linux");
  assert.equal(path, join("D", "cache", "remote-previews",
    createHash("sha256").update("lab:/home/u/a.md").digest("hex").slice(0, 16), "a.md"));
});

test("submit_to_chatbox shows a server file named by a relative path and by a server absolute path", async t => {
  const f = await fixture(t);
  await f.put("/home/u/proj/assets/logo.png", "server logo");
  await f.put("/home/u/proj/docs/设计 说明.md", "# server doc");
  const { tool, entries } = chatbox(f.remoteFs);
  const result = await tool.execute("call-1", { items: [
    { path: "assets/logo.png" }, { path: "/home/u/proj/docs/设计 说明.md" },
  ] }, undefined, undefined, { cwd: f.mirror });
  const items = chatboxItems("submit_to_chatbox", result);
  assert.equal(items.length, 2);
  const [logo, doc] = items;
  assert.equal(logo.path, expectedCache(f.dataDir, "/home/u/proj/assets/logo.png", "linux"));
  assert.equal(await readFile(logo.path, "utf8"), "server logo");
  assert.deepEqual({ ...logo, path: undefined }, {
    path: undefined, name: "logo.png", kind: "image", title: "logo.png", caption: "", bytes: 11, serverBytes: 11, modified: 1700000000000,
    source: "remote", environment: "lab", host: "devbox", platform: "linux",
    serverPath: "/home/u/proj/assets/logo.png", display: "devbox:/home/u/proj/assets/logo.png",
  });
  assert.equal(doc.kind, "markdown");
  assert.equal(doc.serverPath, "/home/u/proj/docs/设计 说明.md");
  assert.equal(await readFile(doc.path, "utf8"), "# server doc");
  // The model sees server paths, never the cache copy.
  const summary = JSON.parse(result.content[0].text);
  assert.deepEqual(summary.submitted.map(row => row.path), ["/home/u/proj/assets/logo.png", "/home/u/proj/docs/设计 说明.md"]);
  assert.deepEqual(entries[0][1].items, items);
  // A second delivery replaces the read-only cache copy with the new server content.
  await f.put("/home/u/proj/assets/logo.png", "server logo v2");
  const again = chatboxItems("submit_to_chatbox", await tool.execute("call-2", { items: [{ path: "assets/logo.png" }] },
    undefined, undefined, { cwd: f.mirror }));
  assert.equal(await readFile(again[0].path, "utf8"), "server logo v2");
});

test("submit_to_chatbox on a Windows server reads the server file even when the mirror has a same-named file", async t => {
  const f = await fixture(t, { platform: "windows" });
  await f.put("C:\\srv\\proj\\notes.md", "server notes");
  await writeFile(join(f.mirror, "notes.md"), "stale local notes");
  const { tool } = chatbox(f.remoteFs);
  for (const path of ["C:\\srv\\proj\\notes.md", join(f.mirror, "notes.md"), "notes.md"]) {
    const [item] = chatboxItems("submit_to_chatbox", await tool.execute("call", { items: [{ path }] }, undefined, undefined, { cwd: f.mirror }));
    assert.equal(item.serverPath, "C:\\srv\\proj\\notes.md", path);
    assert.equal(item.display, "devbox:C:\\srv\\proj\\notes.md");
    assert.equal(item.platform, "windows");
    assert.equal(item.path, expectedCache(f.dataDir, "C:\\srv\\proj\\notes.md", "windows"));
    assert.equal(await readFile(item.path, "utf8"), "server notes");
  }
});

test("submit_to_chatbox: server folders, missing files and files above 64 MiB", async t => {
  const f = await fixture(t);
  await f.put("/home/u/proj/src/main.py", "print(1)");
  await f.put("/home/u/proj/big.bin", "small on disk");
  f.sizes.set("/home/u/proj/big.bin", 64 * 1024 * 1024 + 1);
  const { tool } = chatbox(f.remoteFs);
  const result = await tool.execute("call", { items: [{ path: "src" }, { path: "big.bin" }, { path: "nope.txt" }] },
    undefined, undefined, { cwd: f.mirror });
  const [folder, big] = chatboxItems("submit_to_chatbox", result);
  assert.equal(folder.kind, "folder");
  assert.equal(folder.serverPath, "/home/u/proj/src");
  assert.equal(folder.path, expectedCache(f.dataDir, "/home/u/proj/src", "linux"));
  assert.equal(big.kind, "file");
  assert.equal(big.bytes, 64 * 1024 * 1024 + 1);
  // No whole copy here: the desktop fetches it from the server when opened.
  assert.equal(big.serverBytes, undefined);
  assert.equal(folder.serverBytes, undefined);
  assert.match(big.previewNote, /64 MiB/);
  await assert.rejects(stat(big.path), { code: "ENOENT" });
  assert.ok(!f.calls.some(([action]) => action === "download"), "neither the folder nor the large file is downloaded");
  assert.deepEqual(JSON.parse(result.content[0].text).errors, [{ path: "nope.txt", message: "文件不存在" }]);
  await assert.rejects(tool.execute("call", { items: [{ path: "/home/u/proj/missing.md" }] }, undefined, undefined, { cwd: f.mirror }),
    /\/home\/u\/proj\/missing\.md: 文件不存在/);
});

test("submit_to_chatbox in a local session still reads local files", async t => {
  const f = await fixture(t);
  await writeFile(join(f.mirror, "local.md"), "local");
  const { tool } = chatbox(null);
  const [item] = chatboxItems("submit_to_chatbox", await tool.execute("call", { items: [{ path: "local.md" }] },
    undefined, undefined, { cwd: f.mirror }));
  assert.equal(item.path, join(f.mirror, "local.md"));
  assert.equal(item.source, undefined);
  assert.equal(item.serverPath, undefined);
});

test("analyze_image reads the server image and recent-images refers to the server path", async t => {
  const f = await fixture(t);
  await f.put("/home/u/proj/shots/a.png", "server image bytes");
  await writeFile(join(f.mirror, "a.png"), "local image bytes");
  const requests = [];
  const config = { remoteWorkspace: f.remoteWorkspace, gateway: "http://127.0.0.1:39999/", token: "fixture-token", models: [],
    auxiliaryVision: { model: "vision", providerId: "provider" } };
  const vision = createAuxiliaryVision({ getConfig: () => config, getRemoteFs: () => f.remoteFs, fetchImpl: async (url, options) => {
    requests.push(JSON.parse(options.body));
    return new Response("data: " + JSON.stringify({ choices: [{ delta: { content: "a chart" } }] }) + "\n\ndata: [DONE]\n\n");
  } });
  const tools = [];
  vision.toolExtension({ registerTool: tool => tools.push(tool) });
  const run = path => tools[0].execute("call", { paths: [path], question: "What is shown?" }, undefined, undefined,
    { cwd: f.mirror, model: { id: "text-model", input: ["text"] } });
  const result = await run("shots/a.png");
  assert.equal(result.content[0].text, "a chart");
  const sent = requests[0].messages[1].content.find(block => block.type === "image_url").image_url.url;
  assert.equal(Buffer.from(sent.split(",")[1], "base64").toString(), "server image bytes");
  await run("/home/u/proj/shots/a.png");
  await assert.rejects(run("a.png"), /missing or exceeds 8 MiB/);

  let handler;
  createRecentImagesExtension({ getLimit: () => 1, getRemoteFs: () => f.remoteFs })({ on: (_event, fn) => { handler = fn; } });
  const image = { type: "image", data: "aW1n", mimeType: "image/png" };
  const call = { type: "message", id: "e1", message: { role: "assistant", content: [{ type: "toolCall", id: "read-1", name: "read", arguments: { path: "shots/a.png" } }] } };
  const messages = [
    { role: "toolResult", toolCallId: "read-1", timestamp: 1, content: [image] },
    { role: "user", timestamp: 2, content: [{ type: "text", text: "new" }, image] },
  ];
  const out = await handler({ messages }, { cwd: f.mirror, model: { input: ["text"] }, sessionManager: {
    getBranch: () => [call], getSessionFile: () => join(f.base, "s.jsonl"), getSessionDir: () => f.base, getSessionId: () => "s" } });
  assert.equal(out.messages[0].content[0].text,
    `[Image removed from context to save space. Use read on ${JSON.stringify("/home/u/proj/shots/a.png")} to see it again.]`);
  assert.deepEqual(await readdir(f.base).then(rows => rows.filter(name => name.endsWith(".images"))), [],
    "no local copy is offered to a model whose read tool reads the server");
});

test("image_gen in a remote session writes to the server with unique names and shows a cached copy", async t => {
  const f = await fixture(t);
  await f.put("/home/u/proj/plum.png", "existing");
  const image = { data: Buffer.from("generated image").toString("base64"), mimeType: "image/png", extension: "png" };
  const config = { remoteWorkspace: f.remoteWorkspace, gateway: "http://127.0.0.1:39999/", token: "fixture-token",
    generation: { image: { provider: "Image account", model: "image-model" } } };
  const tools = [], entries = [];
  createGenerationExtension({ getConfig: () => config, getRemoteFs: () => f.remoteFs,
    fetchImpl: async () => new Response(JSON.stringify({ provider: "P", model: "M", items: [image, image] })) })(
    { registerTool: tool => tools.push(tool), appendEntry: (...entry) => entries.push(entry) });
  const result = await tools.find(tool => tool.name === "image_gen").execute("call", { prompt: "plum", output_filename: "plum.png" },
    undefined, () => {}, { cwd: f.mirror });
  const summary = JSON.parse(result.content[0].text);
  assert.deepEqual(summary.paths, ["/home/u/proj/plum-2.png", "/home/u/proj/plum-3.png"]);
  assert.deepEqual(summary.submitted.map(row => row.path), summary.paths);
  assert.equal(await readFile(f.toLocal("/home/u/proj/plum.png"), "utf8"), "existing");
  assert.equal(await readFile(f.toLocal("/home/u/proj/plum-2.png"), "utf8"), "generated image");
  const items = chatboxItems("image_gen", result);
  assert.equal(items[0].path, expectedCache(f.dataDir, "/home/u/proj/plum-2.png", "linux"));
  assert.equal(await readFile(items[0].path, "utf8"), "generated image");
  assert.equal(items[0].serverPath, "/home/u/proj/plum-2.png");
  assert.equal(items[0].source, "remote");
  assert.equal(items[0].kind, "image");
  // The whole generated file is cached: the desktop shows it without reading the server again.
  assert.equal(items[0].serverBytes, Buffer.byteLength("generated image"));
  assert.deepEqual(await readdir(f.mirror), [], "nothing is written into the local mirror");
  assert.ok(Number.isInteger(summary.seed), "the seed is reported like in a local session");

  // An explicit seed is kept for the session once the server files are written.
  const sessionManager = { getSessionId: () => "remote-session", getBranch: () => entries.map(([customType, data]) => ({ customType, data })) };
  const seeded = await tools.find(tool => tool.name === "image_gen").execute("call-seed", { prompt: "plum", seed: 1234 },
    undefined, () => {}, { cwd: f.mirror, sessionManager });
  assert.equal(JSON.parse(seeded.content[0].text).seed, 1234);
  assert.deepEqual(entries.filter(([type]) => type === "umeko-image-seed").at(-1)[1], { sessionId: "remote-session", seed: 1234, explicit: true });

  // Cowork artifacts go to <project>/<folder>/output on the server.
  config.cowork = { artifactFolder: "job-1" };
  const cowork = await tools.find(tool => tool.name === "image_gen").execute("call-2", { prompt: "plum" }, undefined, () => {}, { cwd: f.mirror });
  assert.match(JSON.parse(cowork.content[0].text).paths[0], /^\/home\/u\/proj\/job-1\/output\/image-\d+\.png$/);
});

test("audio_recognition is available in a remote session and reads the server audio", async t => {
  const f = await fixture(t);
  await f.put("/home/u/proj/voice.wav", "server audio");
  await writeFile(join(f.mirror, "voice.wav"), "local audio");
  const bodies = [];
  const config = { remoteWorkspace: f.remoteWorkspace, gateway: "http://127.0.0.1:39999/", token: "fixture-token",
    generation: { transcription: { provider: "ASR", model: "asr-model" } } };
  const tools = [];
  createGenerationExtension({ getConfig: () => config, getRemoteFs: () => f.remoteFs,
    fetchImpl: async (_url, options) => { bodies.push(JSON.parse(options.body)); return new Response(JSON.stringify({ text: "hello" })); } })(
    { registerTool: tool => tools.push(tool) });
  const tool = tools.find(row => row.name === "audio_recognition");
  assert.ok(tool, "registered in a remote session");
  const result = await tool.execute("call", { path: "voice.wav" }, undefined, () => {}, { cwd: f.mirror });
  assert.deepEqual(result.content, [{ type: "text", text: "hello" }]);
  assert.equal(Buffer.from(bodies[0].audio, "base64").toString(), "server audio");
  await assert.rejects(tool.execute("call", { path: "/etc/voice.wav" }, undefined, () => {}, { cwd: f.mirror }), /inside the current workspace/);

  const unavailable = [];
  createGenerationExtension({ getConfig: () => config, getRemoteFs: () => null })({ registerTool: row => unavailable.push(row) });
  assert.ok(!unavailable.some(row => row.name === "audio_recognition"), "not offered without server file access");
});

test("cache copies written at the same time each use their own temporary file", async t => {
  const f = await fixture(t);
  const payloads = Array.from({ length: 8 }, (_, index) => Buffer.alloc(256 * 1024, 65 + index));
  const results = await Promise.allSettled(payloads.map(data => f.remoteFs.writeCache("/home/u/proj/out.png", data)));
  assert.deepEqual(results.map(row => row.status), payloads.map(() => "fulfilled"));
  const target = expectedCache(f.dataDir, "/home/u/proj/out.png", "linux");
  const written = await readFile(target);
  assert.ok(payloads.some(data => data.equals(written)), "the copy is one whole payload");
  assert.deepEqual((await readdir(dirname(target))).filter(name => name.endsWith(".part")), []);
});
