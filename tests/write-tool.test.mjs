import assert from 'node:assert/strict';
import {mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import test from 'node:test';
import iconv from '../runtime/node_modules/iconv-lite/lib/index.js';
import {editToolExtension} from '../runtime/edit-tool.mjs';
import {windowsAnsiCodePage} from '../runtime/editable-text.mjs';
import {toolSelection} from '../runtime/session-capabilities.mjs';

async function workspace(t, options) {
  const cwd = await mkdtemp(join(tmpdir(), 'write-test-'));
  t.after(() => rm(cwd, {recursive: true, force: true}));
  const tools = new Map();
  editToolExtension({registerTool: tool => tools.set(tool.name, tool)}, options);
  const tool = tools.get('write');
  assert.ok(toolSelection({preset: 'minimal'}, {...tool, source: '<inline:umeko-edit>'}));
  return {
    file: join(cwd, 'sample.txt'),
    run: (content, signal) => tool.execute('write-test', {path: 'sample.txt', content}, signal, undefined, {cwd}),
  };
}

for (const [encoding, bom, eol] of [
  ['utf8', false, '\r\n'], ['utf8', false, '\n'], ['utf8', true, '\r\n'],
  ['utf16le', true, '\r\n'], ['utf16be', true, '\n'],
]) {
  test('write preserves ' + encoding + (bom ? ' BOM ' : ' ') + JSON.stringify(eol), async t => {
    const {file, run} = await workspace(t);
    const encode = text => iconv.encode(text, encoding, {addBOM: bom});
    await writeFile(file, encode(['old', 'line', ''].join(eol)));
    await run('替换\n内容\r\n');
    assert.deepEqual(await readFile(file), encode(['替换', '内容', ''].join(eol)));
  });
}

test('write creates plain UTF-8 and keeps the native result', async t => {
  const {file, run} = await workspace(t);
  assert.deepEqual(await run('新文件\n'), {
    content: [{type: 'text', text: 'Successfully wrote to sample.txt'}], details: undefined,
  });
  assert.deepEqual(await readFile(file), Buffer.from('新文件\n'));
});

test('write respects the system ANSI policy and rejects lossy GBK rewrites', async t => {
  const {file, run} = await workspace(t);
  const original = iconv.encode('中文文件\r\nold = 1\r\n', 'cp936');
  await writeFile(file, original);
  if (windowsAnsiCodePage() !== 936) {
    await assert.rejects(run('更新\n'), /requires Windows ANSI code page 936/);
    assert.deepEqual(await readFile(file), original);
    return;
  }
  await run('中文文件\nnew = 2\n');
  const expected = iconv.encode('中文文件\r\nnew = 2\r\n', 'cp936');
  assert.deepEqual(await readFile(file), expected);
  await assert.rejects(run('😀'), /cannot be represented in GBK/);
  assert.deepEqual(await readFile(file), expected);
});

for (const [name, original, expected] of [
  ['CR', 'a\rb\r', 'x\ry\r'],
  ['tied endings', 'a\r\nb\n', 'x\r\ny\r\n'],
  ['mixed endings', 'a\nb\r\nc\r\n', 'x\ny\n'],
  ['single line', 'old', 'x\r\ny\n'],
  ['empty', '', 'x\r\ny\n'],
]) {
  test('write preserves first EOL or incoming endings for ' + name, async t => {
    const {file, run} = await workspace(t);
    await writeFile(file, original);
    await run('x\r\ny\n');
    assert.equal(await readFile(file, 'utf8'), expected);
  });
}

test('abort during the existing-file read prevents overwrite', async t => {
  const controller = new AbortController();
  const {file, run} = await workspace(t, {async readExisting(target) {
    const bytes = await readFile(target);
    controller.abort();
    return bytes;
  }});
  await writeFile(file, 'original\r\n');
  await assert.rejects(run('replacement', controller.signal), {name: 'AbortError'});
  assert.equal(await readFile(file, 'utf8'), 'original\r\n');
});

test('explicit ACP 936 preserves GBK and rejects unrepresentable emoji', async t => {
  const {file, run} = await workspace(t, {acp: 936});
  await writeFile(file, iconv.encode('中文文件\r\nold = 1\r\n', 'cp936'));
  await run('中文文件\nnew = 2\n');
  const expected = iconv.encode('中文文件\r\nnew = 2\r\n', 'cp936');
  assert.deepEqual(await readFile(file), expected);
  await assert.rejects(run('😀'), /cannot be represented in GBK/);
  assert.deepEqual(await readFile(file), expected);
});

test('ACP 936 preserves GB18030 four-byte characters', async t => {
  const {file, run} = await workspace(t, {acp: 936});
  await writeFile(file, iconv.encode('中文文件𠮷\r\n', 'gb18030'));
  await run('更新𠀀𠮷\n');
  assert.deepEqual(await readFile(file), iconv.encode('更新𠀀𠮷\r\n', 'gb18030'));
});
