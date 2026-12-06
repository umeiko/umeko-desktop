import assert from "node:assert/strict";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { createEditToolDefinition } from "../runtime/node_modules/@earendil-works/pi-coding-agent/dist/core/tools/edit.js";
import { createReadToolDefinition } from "../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/tools/read.js";
import { createReadToolDefinition as originalRead } from "../runtime/node_modules/@earendil-works/pi-coding-agent/dist/core/tools/read.js";

const chinese = "中文文件读取测试";
const gbk = Buffer.from("d6d0cec4cec4bcfeb6c1c8a1b2e2cad4", "hex");
const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZQmcAAAAASUVORK5CYII=", "base64");

async function fixture(t) {
  const dir = await mkdtemp(join(tmpdir(), "umeko-read-"));
  t.after(() => rm(dir, { recursive: true, force: true }));
  const encoder = createReadToolDefinition(dir);
  const original = originalRead(dir);
  const edit = createEditToolDefinition(dir);
  const call = (tool, path, params) => tool.execute("read-test", { path, ...params }, undefined, undefined, { cwd: dir });
  return {
    put: (path, contents) => writeFile(join(dir, path), contents),
    bytes: path => readFile(join(dir, path)),
    read: (path, params) => call(encoder, path, params),
    baseline: (path, params) => call(original, path, params),
    edit: (path, oldText, newText) => call(edit, path, { edits: [{ oldText, newText }] }),
  };
}

async function readAllSlices(f, path, params = {}) {
  let assembled = "";
  let offset = 0;
  for (let page = 0; page < 32; page++) {
    const request = page === 0 ? params : { ...params, charOffset: offset };
    const result = await f.read(path, request);
    const metadata = result.details.lineSlice;
    assert.equal(metadata.charOffset, offset);
    assert.doesNotMatch(result.structuredContent, /Use bash: sed/);
    const text = result.structuredContent
      .replace(/^\[Encoding: [^\n]*\]\n\n/, "")
      .replace(/\n\n\[Line [^\n]*\]$/, "");
    assert.equal([...text].length, metadata.characters);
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

test("UTF-8, CRLF, line pagination and image behavior match stock Pi", async t => {
  const f = await fixture(t);
  for (const [path, content, options] of [
    ["empty.txt", "", {}],
    ["json.json", "[\r\n" + "  { \"label\": \"中文\" },\r\n".repeat(3000) + "]", { offset: 150, limit: 3000 }],
    ["notes.md", "# 中文 Markdown\n" + "这是一条用于测试分页的 Markdown。\n".repeat(4300), {}],
    ["image.png", png, {}],
  ]) {
    await f.put(path, content);
    assert.deepEqual(await f.read(path, options), await f.baseline(path, options), path);
  }
});

test("the first line from read can be edited verbatim without losing the UTF-8 BOM", async t => {
  const f = await fixture(t);
  const path = "BOM.txt";
  const original = "第一行中文。";
  const updated = "修改后的中文。";
  const rest = "\r\n第二行\r\n";
  await f.put(path, "\uFEFF" + original + rest);
  const before = await f.read(path);
  const firstLine = before.structuredContent.split(/\r?\n/, 1)[0];
  await f.edit(path, firstLine, updated);
  assert.equal(firstLine, original);
  assert.equal((await f.read(path)).structuredContent, updated + rest);
  assert.equal(await readAllSlices(f, path, { offset: 1, charLimit: 2 }), updated + "\r");
  assert.deepEqual(await f.bytes(path), Buffer.from("\uFEFF" + updated + rest));

  await f.put(path, "\uFEFF");
  assert.equal((await f.read(path)).structuredContent, "");
});

test("a large UTF-8 BOM file paginates across stream chunks without exposing its BOM", async t => {
  const f = await fixture(t);
  const path = "大文件 BOM.txt";
  const bom = Buffer.from([0xef, 0xbb, 0xbf]);
  const lines = Array.from({ length: 2500 }, (_, index) =>
    `第${index + 1}行，检查中文文本在跨过读取边界后仍然完整。`);
  const offset = 1450;
  assert.ok(bom.length + Buffer.byteLength(lines.slice(0, offset - 1).join("\n") + "\n") > 65536);
  await f.put(path, Buffer.concat([bom, Buffer.from(lines.join("\n"))]));

  const first = await f.read(path, { limit: 2 });
  assert.equal(first.structuredContent, `${lines[0]}\n${lines[1]}\n\n[2498 more lines in file. Use offset=3 to continue.]`);
  const middle = await f.read(path, { offset, limit: 2 });
  assert.equal(middle.structuredContent,
    `${lines[offset - 1]}\n${lines[offset]}\n\n[1049 more lines in file. Use offset=1452 to continue.]`);
  const last = await f.read(path, { offset: lines.length, limit: 1 });
  assert.equal(last.structuredContent, lines.at(-1));
  assert.deepEqual((await f.bytes(path)).subarray(0, bom.length), bom);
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
