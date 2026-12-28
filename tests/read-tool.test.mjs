import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const runtime = fileURLToPath(new URL("../runtime/", import.meta.url));
const sdk = root => join(root, "node_modules/@earendil-works/pi-coding-agent");
const release = sdk(process.env.UMEKO_TEST_PI_RELEASE || join(runtime, "releases/coding-1.5.2"));
const stock = sdk(process.env.UMEKO_TEST_PI_SOURCE || runtime);
const version = async path => JSON.parse(await readFile(join(path, "package.json"), "utf8")).version;
const reader = path => import(pathToFileURL(join(path, "dist/core/tools/read.js")));
const { createReadToolDefinition } = await reader(release);
const { createEditToolDefinition } = await import(pathToFileURL(join(release, "dist/core/tools/edit.js")));
const { createReadToolDefinition: originalRead } = await reader(stock);
const chinese = "中文文件读取测试";
const gbk = Buffer.from("d6d0cec4cec4bcfeb6c1c8a1b2e2cad4", "hex");
const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZQmcAAAAASUVORK5CYII=", "base64");

async function fixture(t) {
  const dir = await mkdtemp(join(tmpdir(), "umeko-read-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const encoder = createReadToolDefinition(dir);
  const original = originalRead(dir);
  const call = (tool, path, params) => tool.execute("read-test", { path, ...params }, undefined, undefined, { cwd: dir });
  return {
    edit: (path, edits) => call(createEditToolDefinition(dir), path, { edits }),
    put: (path, contents) => writeFile(join(dir, path), contents),
    bytes: path => readFile(join(dir, path)),
    read: (path, params) => call(encoder, path, params),
    baseline: (path, params) => call(original, path, params),
  };
}

async function readAllSlices(f, path, params = {}) {
  let assembled = "";
  let offset = 0;
  for (let page = 0; page < 128; page++) {
    const request = page === 0 ? params : { ...params, charOffset: offset };
    const result = await f.read(path, request);
    const metadata = result.details.lineSlice;
    assert.equal(metadata.charOffset, offset);
    assert.doesNotMatch(result.structuredContent, /Use bash: sed/);
    const text = result.structuredContent
      .replace(/^\[Encoding: [^\n]*\]\n\n/, "")
      .replace(/\n\n\[Line [^\n]*\]$/, "");
    assert.equal([...text].length, metadata.characters);
    assert.ok(text.isWellFormed());
    assert.ok(Buffer.byteLength(text, "utf8") <= 50 * 1024);
    assembled += text;
    if (metadata.nextCharOffset === undefined) return assembled;
    assert.equal(metadata.nextCharOffset, offset + metadata.characters);
    assert.ok(metadata.nextCharOffset > offset);
    offset = metadata.nextCharOffset;
  }
  assert.fail("Read pagination did not reach the end of the line");
}

test("the native read reconstructs a minified 300 KiB JSON file without a shell", async t => {
  const f = await fixture(t);
  const text = JSON.stringify({ data: ("x".repeat(51191) + "中文🙂").repeat(6) });
  await f.put("超长 JSON.json", text);
  assert.match((await f.baseline("超长 JSON.json")).structuredContent, /Use bash: sed/);
  const rebuilt = await readAllSlices(f, "超长 JSON.json");
  assert.deepEqual(Buffer.from(rebuilt), await f.bytes("超长 JSON.json"));
});

test("a >5 MiB minified line round-trips across byte caps, decoder blocks and the probe boundary", async t => {
  const f = await fixture(t);
  const json = JSON.stringify({ data: "a".repeat(51199 - 9) + "中" + "b".repeat(65536 - 51202 - 1) + "🙂" +
    "c".repeat(65536 - 4) + "文" + "x".repeat(5 * 1024 * 1024) + "🙂尾" });
  await f.put("large.json", json);
  assert.equal(await readAllSlices(f, "large.json"), json);
});

test("the native schema describes the single-line code point parameters", () => {
  const { parameters } = createReadToolDefinition(".");
  assert.deepEqual(parameters.required, ["path"]);
  const { charOffset, charLimit } = parameters.properties;
  assert.equal(charOffset.minimum, 0);
  assert.equal(charLimit.minimum, 1);
  assert.match(charOffset.description, /Unicode code point.*ignores limit/);
  assert.match(charLimit.description, /Unicode code points.*50 KiB/);
});

test("exact UTF-8 cap and split UTF-16 surrogate pairs preserve the next character", async t => {
  const f = await fixture(t);
  const exact = "a".repeat(51193) + "中🙂";
  await f.put("exact.txt", exact);
  assert.equal((await f.read("exact.txt")).structuredContent, exact);
  await f.put("over.txt", exact + "🙂");
  assert.equal(await readAllSlices(f, "over.txt"), exact + "🙂");
  for (const order of ["LE", "BE"]) {
    const line = "b".repeat(65532) + "🙂尾";
    const bytes = Buffer.from("\uFEFFx\n" + line + "\r\nnext", "utf16le");
    await f.put("wide.txt", order === "LE" ? bytes : bytes.swap16());
    const result = await f.read("wide.txt", { offset: 2, limit: 2, charOffset: 65532, charLimit: 1 });
    assert.match(result.structuredContent, /\n\n🙂\n\n/);
    assert.equal(result.details.lineSlice.nextCharOffset, 65533);
  }
});

test("automatic and explicit windows close a long stream without fetching its tail", async () => {
  let closed = 0;
  const tool = createReadToolDefinition(".", { operations: {
    access: async () => {},
    readFile: async () => assert.fail("must stream"),
    async *createReadStream() {
      try {
        yield Buffer.alloc(65536, 65);
        yield Buffer.alloc(65536, 66);
        assert.fail("page read past the encoding probe");
      } finally {
        closed++;
      }
    },
  } });
  const first = await tool.execute("first", { path: "huge.csv" });
  assert.equal(first.details.lineSlice.nextCharOffset, 51200);
  assert.match(first.structuredContent, /Continue with offset=1, charOffset=51200/);
  const next = await tool.execute("next", { path: "huge.csv", charOffset: 65535, charLimit: 2 });
  assert.match(next.structuredContent, /^AB\n\n/);
  const fractional = await tool.execute("range", { path: "huge.csv", limit: 1.5 });
  assert.equal(fractional.details.lineSlice.nextCharOffset, 51200);
  assert.equal(closed, 3);
});

test("character windows use Unicode code points and advance to the next line after a CRLF", async t => {
  const f = await fixture(t);
  await f.put("mixed.txt", "first\n甲🙂乙\r\nlast");
  const first = await f.read("mixed.txt", { offset: 2, charOffset: 1, charLimit: 1 });
  assert.match(first.structuredContent, /^🙂\n\n/);
  assert.deepEqual(first.details.lineSlice, { line: 2, charOffset: 1, characters: 1, nextCharOffset: 2, nextLine: undefined });
  const last = await f.read("mixed.txt", { offset: 2, charOffset: 2 });
  assert.match(last.structuredContent, /^乙\r\n\n/);
  assert.equal(last.details.lineSlice.nextLine, 3);
  assert.match(last.structuredContent, /offset=3/);
  await assert.rejects(f.read("mixed.txt", { offset: 2, charOffset: 5 }), /beyond the end of line 2/);
});

test("GBK-compatible and UTF-16 BOM files preserve Chinese, line ranges and original bytes", async t => {
  const f = await fixture(t);
  const text = `Header\r\n${chinese}\r\nEnd`;
  const utf16 = Buffer.from(text, "utf16le");
  for (const [name, bytes, expected] of [
    ["GBK.txt", Buffer.concat([Buffer.from("Header\r\n"), gbk, Buffer.from("\r\nEnd")]), /GB18030 \(inferred, GBK-compatible\)/],
    ["UTF16-LE.txt", Buffer.concat([Buffer.from([0xff, 0xfe]), utf16]), /UTF-16 LE \(BOM\)/],
    ["UTF16-BE.txt", Buffer.concat([Buffer.from([0xfe, 0xff]), Buffer.from(utf16).swap16()]), /UTF-16 BE \(BOM\)/],
  ]) {
    await f.put(name, bytes);
    assert.match((await f.baseline(name)).structuredContent, /�/);
    const result = await f.read(name);
    assert.match(result.structuredContent, expected);
    assert.match(result.structuredContent, /Preserve the original encoding/);
    assert.ok(result.structuredContent.endsWith(text));
    assert.doesNotMatch(result.structuredContent, /�/);
    const ranged = await f.read(name, { offset: 2, limit: 1 });
    assert.ok(ranged.structuredContent.includes(`\n\n${chinese}\r\n\n[1 more lines in file. Use offset=3 to continue.]`));
    assert.ok((await f.read(name, { limit: -1 })).structuredContent.includes(chinese));
    assert.equal(await readAllSlices(f, name, { offset: 2, charLimit: 2 }), chinese + "\r");
    assert.deepEqual(await f.bytes(name), bytes);
  }
});

test("BOM-less UTF-16 in either byte order preserves CJK, CRLF and supplementary characters", async t => {
  const f = await fixture(t);
  for (const text of ["ab", "🙂🙂", "Hello 中文🙂\r\nsecond", "中文文件读取测试", "你好世界"]) {
    for (const order of ["LE", "BE"]) {
      const bytes = Buffer.from(text, "utf16le");
      await f.put("wide.txt", order === "LE" ? bytes : bytes.swap16());
      const result = await f.read("wide.txt");
      assert.ok(result.structuredContent.startsWith("[Encoding: UTF-16 " + order + " (inferred, no BOM)"));
      assert.ok(result.structuredContent.endsWith(text));
      assert.equal(await readAllSlices(f, "wide.txt", { charLimit: 3 }), text.split("\n")[0]);
    }
  }
});

test("legacy encodings distinguish GB18030 four-byte sequences and Shift-JIS from wide text", async t => {
  const f = await fixture(t);
  for (const [hex, encoding, text] of [
    ["9532823695308532", "gb18030", "𠀀🙂"],
    ["93fa967b8cea836583588367", "shift_jis", "日本語テスト"],
    ["82b182f182c982bf82cd90a28a45", "shift_jis", "こんにちは世界"],
    ["93fa967b8cea", "shift_jis", "日本語"],
  ]) {
    await f.put("legacy.txt", Buffer.from(hex, "hex"));
    const result = await f.read("legacy.txt");
    assert.equal(result.details.encoding, encoding);
    assert.match(result.structuredContent, /^\[Encoding: (Shift-JIS|GB18030).*Preserve the original encoding/);
    assert.ok(result.structuredContent.endsWith(text));
    assert.equal(await readAllSlices(f, "legacy.txt", { charLimit: 1 }), text);
  }
});

test("reject binary data even when it is valid UTF-8", async t => {
  const f = await fixture(t);
  for (const bytes of [Buffer.alloc(64), Buffer.from("text\0binary"), Buffer.from("foo\0bar!"), Buffer.from([65, 0, 1, 2, 3, 4]),
    Buffer.from("504b030414000000080000000000", "hex"), Buffer.from("4d5a90000300000004000000", "hex")]) {
    await f.put("binary.bin", bytes);
    await assert.rejects(f.read("binary.bin"), /binary/);
  }
});

test("the text path rejects PNG and an empty ZIP without changing Pi image reads", async () => {
  for (const bytes of [png, Buffer.concat([Buffer.from("504b0506", "hex"), Buffer.alloc(18)])]) {
    const tool = createReadToolDefinition(".", { operations: { access: async () => {}, readFile: async () => bytes } });
    await assert.rejects(tool.execute("binary", { path: "remote.bin", charLimit: 1 }), /binary/);
  }
});

test("an oversized encoded second line keeps its label and next-line hint", async t => {
  const f = await fixture(t);
  const line = "🙂中文".repeat(15000);
  await f.put("long.txt", Buffer.from("\uFEFFhead\n" + line + "\nend", "utf16le"));
  const first = await f.read("long.txt", { offset: 2 });
  assert.match(first.structuredContent, /^\[Encoding: UTF-16 LE \(BOM\)/);
  assert.equal(first.details.lineSlice.nextCharOffset, 15360);
  const last = await f.read("long.txt", { offset: 2, charOffset: 30720 });
  assert.equal(last.details.lineSlice.nextLine, 3);
  assert.ok(last.structuredContent.includes("\n\n" + line.slice(40960) + "\n\n[Line 2,"));
});

test("legacy bytes beyond the probe restart decoding at a valid boundary", async t => {
  const f = await fixture(t);
  const prefix = "x".repeat(128 * 1024);
  await f.put("delayed.txt", Buffer.concat([Buffer.from(prefix), gbk]));
  const tail = await f.read("delayed.txt", { charOffset: prefix.length });
  assert.equal(tail.details.encoding, "gb18030");
  assert.ok(tail.structuredContent.includes("\n\n" + chinese + "\n\n[Line 1,"));
});

test("ASCII prefixes cannot turn legacy text into UTF-16 or split the detection sample", async t => {
  const f = await fixture(t);
  for (const [hex, encoding, expected] of [
    ["b5dad2bbd0d0", "gb18030", "第一行"],
    ["9532823695308532", "gb18030", "𠀀🙂"],
    ["93fa967b8cea836583588367", "shift_jis", "日本語テスト"],
    ["82b182f182c982bf82cd90a28a45", "shift_jis", "こんにちは世界"],
  ]) {
    for (const n of [65536, 131069, 131070, 131071, 131073]) {
      await f.put("mixed.txt", Buffer.concat([Buffer.alloc(n, 120), Buffer.from(hex, "hex")]));
      const result = await f.read("mixed.txt", { charOffset: n });
      assert.equal(result.details.encoding, encoding, hex + " at " + n);
      assert.ok(result.structuredContent.includes("\n\n" + expected + "\n\n[Line 1,"), hex + " at " + n);
    }
  }
});

test("strict decoding detects invalid UTF-8 after the first chunk and rejects malformed input", async t => {
  const f = await fixture(t);
  const prefix = "x".repeat(65535);
  await f.put("late-gbk.txt", Buffer.concat([Buffer.from(prefix), gbk]));
  const firstPage = await f.read("late-gbk.txt");
  assert.equal(firstPage.details.encoding, "gb18030");
  assert.equal(await readAllSlices(f, "late-gbk.txt"), prefix + chinese);
  await f.put("broken-utf8.txt", Buffer.from([0xef, 0xbb, 0xbf, 0xff]));
  await assert.rejects(f.read("broken-utf8.txt"), /invalid UTF-8/);
  await f.put("broken-utf16.txt", Buffer.from([0xff, 0xfe, 0x61]));
  await assert.rejects(f.read("broken-utf16.txt"), /invalid UTF-16LE/);
  await f.put("binary.bin", Buffer.from([0x00, 0x01, 0xff, 0x00]));
  await assert.rejects(f.read("binary.bin"), /binary/);
});

test("UTF-8 BOM is invisible to read and charOffset but preserved by Pi edit", async t => {
  const f = await fixture(t);
  await f.put("bom.txt", "\uFEFF中文🙂\r\n第二行");
  const first = (await f.read("bom.txt")).structuredContent.split("\r\n")[0];
  assert.equal(first, "中文🙂");
  await f.edit("bom.txt", [{ oldText: first, newText: "测试" }]);
  assert.deepEqual(await f.bytes("bom.txt"), Buffer.from("\uFEFF测试\r\n第二行"));
  await f.put("bom.txt", "\uFEFF");
  assert.equal((await f.read("bom.txt")).structuredContent, "");
  const long = "中🙂" + "a".repeat(131062) + "\uFEFF尾";
  await f.put("bom.txt", "\uFEFF" + long);
  assert.equal(await readAllSlices(f, "bom.txt"), long);
});

test("UTF-8, CRLF, line pagination and image behavior match stock Pi", async t => {
  assert.equal(await version(release), await version(stock), "Set UMEKO_TEST_PI_SOURCE to the matching unpatched Pi installation");
  const f = await fixture(t);
  for (const [path, content, options] of [
    ["empty.txt", "", {}],
    ["CJK.txt", "中文🙂\r\n第二行\r\n", {}],
    ["json.json", "[\r\n" + "  { \"label\": \"中文\" },\r\n".repeat(3000) + "]", { offset: 150, limit: 3000 }],
    ["notes.md", "# 中文 Markdown\n" + "这是一条用于测试分页的 Markdown。\n".repeat(4300), {}],
    ["image.png", png, {}],
  ]) {
    await f.put(path, content);
    assert.deepEqual(await f.read(path, options), await f.baseline(path, options), path);
  }
});

test("custom read operations decode their own bytes without reading the local path", async t => {
  const dir = await mkdtemp(join(tmpdir(), "umeko-read-ops-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const tool = createReadToolDefinition(dir, {
    operations: {
      access: async () => {},
      readFile: async () => gbk,
    },
  });
  const first = await tool.execute("read-test", { path: "remote-only.txt", charLimit: 4 });
  assert.match(first.structuredContent, /GB18030 \(inferred, GBK-compatible\)/);
  assert.match(first.structuredContent, /中文文件/);
  const last = await tool.execute("read-test", { path: "remote-only.txt", charOffset: first.details.lineSlice.nextCharOffset });
  assert.match(last.structuredContent, /读取测试/);
  assert.equal(last.details.lineSlice.nextCharOffset, undefined);
});
