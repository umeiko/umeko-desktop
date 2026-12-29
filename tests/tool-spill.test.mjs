import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { buildSpillStub, createToolSpillHandler, detectDataset, handleToolResultSpill as spill,
  shouldExemptTool, resolveFullToolSource } from '../runtime/tool-spill.mjs';
import { spillPath, readSpillSlice } from '../runtime/session-archive-files.mjs';
import { SessionManager } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/session-manager.js';
import { ExtensionRunner } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/extensions/runner.js';
import { AgentSession } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/agent-session.js';
import { convertMcpResult } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/tools.js';
import { executeCodemode } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/extensions/codemode/execute.js';
import { runAgentLoop } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/../../pi-agent-core/dist/agent-loop.js';

const blocks = text => [{ type: 'text', text }];
const event = (text, extra) => ({ toolName: 'lookup', content: blocks(text), isError: false, ...extra });
const stub = result => result.content[0].text;
const ref = result => result.details.umekoArchive;
const file = (ctx, result) => spillPath(ctx.sessionFile, ref(result).spillId);
const disk = (ctx, result) => fs.readFileSync(file(ctx, result), 'utf8');
const tokens = result => Math.ceil(Buffer.byteLength(stub(result)) / 3.5);
const big = 'x'.repeat(16000);

function fixture(t) {
  const root = fs.mkdtempSync(join(tmpdir(), 'umeko-spill-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const sessionManager = SessionManager.create(root, root);
  const sessionFile = sessionManager.getSessionFile();
  return { root, enabled: true, sessionFile, sessionManager, activeSpillIds: new Set() };
}

test('spill preview keeps whole clusters at both byte boundaries', () => {
  for (const g of ['👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦', 'e\u0301']) {
    for (const [left, right] of [[2175, 1170], [2174, 1170], [2176, 1170], [2177, 1170],
      [2178, 1173], [2179 - Buffer.byteLength(g), 1174 - Buffer.byteLength(g)]]) {
      const a = 'A'.repeat(left), z = 'Z'.repeat(right);
      const raw = a + g + 'M'.repeat(5633) + g + z;
      const ref = { spillId: 'sp_' + 'a'.repeat(32), format: 'text', bytes: Buffer.byteLength(raw) };
      const stub = buildSpillStub(ref, raw);
      const headRoom = 2179 - Buffer.byteLength(a + g), tailRoom = 1174 - Buffer.byteLength(g + z);
      const head = headRoom < 0 ? a : a + g + 'M'.repeat(headRoom);
      const tail = tailRoom < 0 ? z : 'M'.repeat(tailRoom) + g + z;
      assert.ok(stub.isWellFormed() && stub.length <= 3584 && Buffer.byteLength(stub) <= 3584);
      assert.equal(stub.split('\n').slice(7).join('\n'), head + '\n…\n' + tail, g + ' at ' + left);
    }
  }
});

test('structured samples, field names and page labels stop before a split cluster', () => {
  for (const g of ['👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦', 'e\u0301']) {
    const name = 'K'.repeat(47) + g;
    const sample = 'A'.repeat(358) + g + big;
    const data = detectDataset(JSON.stringify([[sample]]));
    assert.equal(data.samples[0], '["' + 'A'.repeat(358));
    const ref = { spillId: 'sp_' + 'b'.repeat(32), format: 'json-array', bytes: 9000,
      rows: 1, page: 'P'.repeat(11) + g };
    const stub = buildSpillStub(ref, '', { ...data, fields: [{ name, type: 'string' }] });
    assert.ok(stub.includes('Page: ' + 'P'.repeat(11) + '\n'));
    assert.ok(stub.includes('Fields: ' + 'K'.repeat(47) + ':string'));
  }
});

test('9000-character MCP text retains the missing middle in the archive', async t => {
  const { withDesktopMcpResult } = await import('../runtime/mcp-connection-pool.mjs');
  const ctx = fixture(t);
  const text = 'a'.repeat(4497) + 'MIDDLE' + 'b'.repeat(4497);
  const name = 'mcp__fixture__text';
  const tool = withDesktopMcpResult({ name, execute: () => convertMcpResult('fixture', 'text', {content: blocks(text)}) });
  const response = await tool.execute();
  assert.equal(response.details.truncated, true);
  const saved = await spill({toolName: name, ...response}, ctx);
  assert.ok(saved);
  assert.equal(disk(ctx, saved), text);
});

test('mixed MCP preserves model images and only archives text fields', async t => {
  const { withDesktopMcpResult } = await import('../runtime/mcp-connection-pool.mjs');
  const ctx = fixture(t);
  const text = 'a'.repeat(4493) + 'MIDDLE_CANARY' + 'b'.repeat(4494);
  const image = { type: 'image', mimeType: 'image/png', data: 'AQID' };
  const name = 'mcp__fixture__mixed';
  const raw = { content: [...blocks(text), { ...image, _meta: { private: 'secret' } },
    { type: 'resource', resource: { uri: 'fixture://note', text: 'note', _meta: { private: 'secret' } } }],
    _meta: { private: 'secret' } };
  const tool = withDesktopMcpResult({ name, execute: () => convertMcpResult('fixture', 'mixed', raw) });
  const saved = await spill({ toolName: name, ...await tool.execute() }, ctx);
  assert.equal(disk(ctx, saved), text + '\nnote');
  assert.deepEqual(saved.content.slice(1), [image]);
  assert.doesNotMatch(JSON.stringify(saved.content), /secret|MIDDLE_CANARY/);
});

test('a short model label does not hide a long structured string from expansion', async t => {
  const ctx = fixture(t);
  const text = 'q'.repeat(9000);
  const result = await spill(event('label', { toolName: 'mcp__fixture__text',
    structuredContent: { content: blocks('label'), structuredContent: text, _meta: { private: 'secret' } } }), ctx);
  assert.equal(disk(ctx, result), text);
});

test('8191/8192 bytes inclusive and short array samples by index', async t => {
  const ctx = fixture(t);
  const array = n => JSON.stringify(['x'.repeat(n - 4)]);
  assert.equal(await spill(event(array(8191)), ctx), undefined);
  assert.equal(ref(await spill(event(array(8192)), ctx)).format, 'json-array');
  const text = JSON.stringify(['one', 'two', 'three'].map(id => ({ id, big })));
  const result = await spill(event(text), ctx);
  for (const id of ['one', 'two', 'three']) assert.equal(stub(result).split(id).length, 2);
  assert.ok(tokens(result) <= 1200);
  assert.equal(detectDataset(JSON.stringify([{ a: 1, b: [], c: {}, d: null, e: true, big }, { a: 'x' }]))
    .fields.map(f => f.type).join(), 'mixed,array,object,null,boolean,string');
});

test('4096/4097 tokens, Unicode head/tail, active write and read-only file', async t => {
  const ctx = fixture(t);
  assert.equal(await spill(event('x'.repeat(14336)), ctx), undefined);
  const text = '😀'.repeat(3584) + '!';
  const pending = spill(event(text, { details: 42 }), ctx);
  assert.equal(ctx.activeSpillIds.size, 1);
  const result = await pending;
  assert.equal(ctx.activeSpillIds.size, 0);
  assert.equal(result.details.originalDetails, 42);
  assert.ok(tokens(result) <= 1024);
  assert.doesNotMatch(stub(result), /�/);
  const [head, tail] = stub(result).split('\n…\n').map(s => s.match(/😀/gu).length);
  assert.ok(Math.abs(head / (head + tail) - .65) < .002);
  assert.ok(stub(result).endsWith('!'));
  assert.equal(fs.statSync(file(ctx, result)).mode & 0o777, 0o444);
  assert.equal(disk(ctx, result), text);
});

test('compact denominator, nested array, pagination aliases and final page', () => {
  const obj = { data: { items: [big] }, meta: { page: 1, total_pages: 2, per_page: 1,
    total_count: 2, has_more: true, next_cursor: 'more' }, padding: Object.fromEntries(
    Array.from({ length: 900 }, (_, i) => [i, i])) };
  const data = detectDataset(JSON.stringify(obj, null, 10));
  assert.equal(data.wrapperKey, 'data.items');
  assert.deepEqual([data.totalPages, data.pageSize, data.total, data.nextCursor, data.datasetComplete],
    [2, 1, 2, 'more', false]);
  obj.meta = { page: 2, totalPages: 2, hasMore: false };
  assert.equal(detectDataset(JSON.stringify(obj)).datasetComplete, true);
});

test('ambiguous arrays, corrupt JSONL and malformed tables use intact generic fallback', async t => {
  const ctx = fixture(t);
  for (const text of [JSON.stringify({ a: [big], b: [big.slice(1000)] }),
    JSON.stringify({ big }) + '\nbad\n{}', 'a,b\n1,2\n3,"' + big,
    '|a|b|\n|---|---|\n|1|2|\n|' + big + '|']) {
    const result = await spill(event(text), ctx);
    assert.equal(ref(result).ext, 'txt');
    assert.equal(disk(ctx, result), text);
  }
});

test('quoted multiline CSV, TSV, escaped pipes, JSONL and outer wrappers', async t => {
  const ctx = fixture(t);
  for (const [ext, text] of [
    ['csv', 'a,b\r\n1,"hi,""ok""\r\nworld"\r\n2,' + big],
    ['tsv', 'a\tb\n1\t"hi\tthere\n!"\n2\t' + big],
    ['md', '|a\\|x|b|\n|---|:---:|\n|a\\|z|1|\n|2|' + big + '|'],
    ['jsonl', JSON.stringify({ big }) + '\n\n[1]'],
    ['json', '=== STDOUT ===\n' + JSON.stringify([1, big]) + '\n=== STDERR ===\nnotice'],
    ['json', '```json\n' + JSON.stringify([1, big]) + '\n```'],
  ]) {
    const result = await spill(event(text), ctx);
    assert.equal(ref(result).ext, ext);
    assert.equal(ref(result).rows, 2);
    if (ext === 'md') assert.match(stub(result), /Fields: a\|x:string, b:string/);
    assert.equal(disk(ctx, result), text);
  }
});

test('single-line 500 KB UTF-8 byte offset continuation', async t => {
  const ctx = fixture(t);
  const text = JSON.stringify(['🌱'.repeat(125000)]);
  const result = await spill(event(text), ctx);
  let restored = '', byteOffset = 0;
  do {
    const slice = await readSpillSlice({ ...ctx, spillId: ref(result).spillId, byteOffset, maxTokens: 4096 });
    assert.ok(slice.ok);
    assert.doesNotMatch(slice.content, /�/);
    restored += slice.content;
    byteOffset = slice.nextByteOffset;
  } while (byteOffset !== undefined);
  assert.equal(restored, text);
});

test('failed write produces no handle and releases active id', async t => {
  const ctx = fixture(t);
  fs.writeFileSync(ctx.sessionFile + '.spills', 'blocked');
  assert.equal(await spill(event(big), ctx), undefined);
  assert.equal(ctx.activeSpillIds.size, 0);
});

const pageEvent = (page, query = 'a', id = page) => event(JSON.stringify({
  page, totalPages: 3, hasMore: page < 3, items: [{ id, big }],
}), { input: { page, query, filter: page === 1 ? { x: 1, y: 2 } : { y: 2, x: 1 } } });

test('only persisted active ancestors collapse, including compacted history', async t => {
  const ctx = fixture(t), sm = ctx.sessionManager;
  const root = sm.appendMessage({ role: 'assistant', content: blocks('start'), timestamp: Date.now() });
  const [early, first] = await Promise.all([spill(pageEvent(2), ctx), spill(pageEvent(1), ctx)]);
  for (const result of [early, first]) assert.match(stub(result), /Fields: id:number/);
  const entry = sm.appendMessage({ role: 'toolResult', toolName: 'lookup', toolCallId: 'a',
    content: first.content, details: first.details, timestamp: Date.now() });
  const second = await spill(pageEvent(2), ctx);
  assert.ok(tokens(second) <= 256);
  for (const key of [entry, ref(first).spillId, ref(second).spillId, 'Page: 2/3',
    'pageComplete: true, datasetComplete: false']) assert.ok(stub(second).includes(key));
  assert.deepEqual([ref(second).page, ref(second).totalPages, ref(second).pageComplete,
    ref(second).datasetComplete], [2, 3, true, false]);
  assert.notEqual(file(ctx, first), file(ctx, second));
  assert.equal(disk(ctx, first), stub(pageEvent(1)));
  assert.equal(disk(ctx, second), stub(pageEvent(2)));
  for (const e of [pageEvent(2, 'b'), pageEvent(2, 'a', '2')])
    assert.match(stub(await spill(e, ctx)), /Samples:/);
  const kept = sm.appendMessage({ role: 'user', content: 'next', timestamp: Date.now() });
  sm.appendCompaction('summary', kept, 3000);
  assert.match(stub(await spill(pageEvent(2), ctx)), /Prior entry:.*\nFields: id, big/);
  sm.branch(root);
  assert.match(stub(await spill(pageEvent(2), ctx)), /Samples:/);
});

test('mandatory and conservative exemptions, disabled mode', async t => {
  const ctx = fixture(t);
  for (const toolName of ['mcp__umeko_database__ask', 'read', 'bash', 'powershell', 'background_job',
    'skill', 'load_skill', 'session_archive_grep', 'session_archive_expand', 'subagent',
    'get_subagent_result', 'steer_subagent', 'submit_to_chatbox', 'apply_patch', 'image_gen',
    'voice_gen', 'video_gen', 'analyze_image', 'analyze_audio', 'analyze_video', 'audio_recognition',
    'umeko_desktop', 'super_agent', 'tool_search'])
    assert.equal(await spill(event(big, { toolName }), ctx), undefined, toolName);
  for (const extra of [{ isError: true }, { content: [...blocks(big), { type: 'image' }] },
    { toolName: 'remote_files', input: { action: 'read' } },
    { toolName: 'remote_command', input: { action: 'poll' } }])
    assert.equal(await spill(event(big, extra), ctx), undefined);
  assert.equal(shouldExemptTool({ parentToolCallId: null, isError: true }).reason, 'nested');
  assert.equal(await spill(event(big), { ...ctx, enabled: false }), undefined);
});

test('untrusted, missing, outside, linked and unrecoverable sources preserve original', async t => {
  const ctx = fixture(t);
  const dir = join(ctx.root, 'trusted');
  fs.mkdirSync(dir);
  ctx.trustedTempDirs = [dir];
  const outside = join(ctx.root, 'file');
  fs.writeFileSync(outside, big);
  const link = join(dir, 'link');
  fs.symlinkSync(ctx.root, link, 'junction');
  const inside = join(dir, 'file');
  fs.writeFileSync(inside, big);
  for (const fullOutputPath of [outside, join(link, 'file'), dir, 'file', join(dir, 'missing')])
    assert.equal(await spill(event(big, { toolName: 'codemode', details: { fullOutputPath } }), ctx), undefined);
  assert.equal(await spill(event(big, { details: { fullOutputPath: inside } }), ctx), undefined);
  assert.equal(await spill(event(big, { details: { truncated: true } }), ctx), undefined);
  const payload = { items: [big] };
  for (const structuredContent of [payload, { content: [], structuredContent: payload }])
    assert.equal(resolveFullToolSource(event('short', { toolName: 'mcp__test__x', structuredContent })).text,
      JSON.stringify(payload));
});

function piHook(ctx) {
  const handlers = new Map([['tool_result', [createToolSpillHandler(ctx)]]]);
  const runner = new ExtensionRunner([{ handlers, path: 'archive' }], {}, ctx.root, ctx.sessionManager, {});
  const session = { _extensionRunner: runner, _limitsModel: () => undefined,
    settingsManager: { getImageAutoResize: () => false } };
  return AgentSession.prototype._afterToolCall.bind(session);
}

test('Pi nested calls retain parseable JSON and top-level codemode recovers Pi temp output', async t => {
  const ctx = fixture(t), after = piHook(ctx);
  const text = JSON.stringify(['z'.repeat(30000)]);
  const result = { content: blocks(text) };
  const call = { toolCall: { id: 'c', name: 'lookup' }, args: {}, result, isError: false };
  const nested = await after(call, 'parent');
  assert.equal(JSON.parse(stub(nested ?? result))[0].length, 30000);
  const code = await executeCodemode('c', { code: 'console.log("a".repeat(25000)+"CENTER"+"b".repeat(25000))' });
  assert.ok(code.details.fullOutputPath, stub(code).slice(0, 200));
  t.after(() => fs.unlinkSync(code.details.fullOutputPath));
  assert.equal(await after({ ...call, result: code }), undefined);
  const output = await after({ ...call, toolCall: { id: 'c', name: 'codemode' }, result: code });
  assert.equal(disk(ctx, output), fs.readFileSync(code.details.fullOutputPath, 'utf8'));
  assert.match(disk(ctx, output), /CENTER/);
  assert.equal(output.details.fullOutputPath, undefined);
});

test('Pi MCP conversion, agent loop, hook and persisted JSONL keep distinct projections', async t => {
  const ctx = fixture(t), after = piHook(ctx);
  const text = JSON.stringify([{ start: 'a'.repeat(250000), middle: 'hidden-field', end: 'b'.repeat(250000) }]);
  const raw = await convertMcpResult('sample', 'list', { content: blocks(text) });
  t.after(() => fs.unlinkSync(raw.details.fullOutputPath));
  assert.doesNotMatch(stub(raw), /hidden-field/);
  raw.usage = { input: 5, output: 2 };
  const name = 'mcp__sample__list';
  const tools = [{ name, parameters: { type: 'object', properties: {} }, execute: async () => raw }];
  let hookResult, turn = 0;
  const stream = () => {
    const first = !turn++;
    assert.ok(turn <= 2);
    const msg = { role: 'assistant', timestamp: Date.now(), stopReason: first ? 'toolUse' : 'stop',
      content: first ? [{ type: 'toolCall', name, id: 'x', arguments: {} }] : blocks('done') };
    return { result: async () => msg, async *[Symbol.asyncIterator]() { yield { type: 'done', message: msg }; } };
  };
  await runAgentLoop([{ role: 'user', content: 'list', timestamp: Date.now() }],
    { messages: [], tools, systemPrompt: '' },
    { model: { provider: 'local', id: 'fixture' }, convertToLlm: m => m,
      afterToolCall: async call => (hookResult = await after(call)) },
    async e => { if (e.type === 'message_end') ctx.sessionManager.appendMessage(e.message); },
    undefined, stream);
  assert.equal(hookResult.structuredContent, raw.structuredContent);
  assert.equal(hookResult.isError, false);
  assert.deepEqual(hookResult.usage, raw.usage);
  assert.equal(hookResult.details.server, 'sample');
  assert.equal(hookResult.details.tool, 'list');
  assert.equal(disk(ctx, hookResult), text);
  const jsonl = fs.readFileSync(ctx.sessionFile, 'utf8');
  assert.ok(jsonl.length < 10000);
  assert.ok(!jsonl.includes(raw.details.fullOutputPath));
  const saved = jsonl.trim().split('\n').map(JSON.parse).find(e => e.message?.role === 'toolResult').message;
  assert.equal(stub(saved), stub(hookResult));
  assert.doesNotMatch(stub(saved), /[A-Za-z]:\\|\/tmp\/|hidden-field/);
  const top = stub(saved).slice(0, 300);
  for (const key of ['[Archived tool output]', 'Handle: ' + ref(saved).spillId,
    'Format: json-array', 'Size: ' + Buffer.byteLength(text) + ' bytes',
    'session_archive_expand({spillId:"' + ref(saved).spillId + '",startLine:1})', 'session_archive_grep('])
    assert.ok(top.includes(key), key);
});

test('MCP prefers complete text and decoded resource files through trusted aliases', t => {
  const {root} = fixture(t);
  const alias = join(root, 'alias'), real = join(root, 'real');
  fs.mkdirSync(join(real, 'temp'), {recursive:true});
  fs.symlinkSync(real, alias, 'junction');
  const dir = join(alias, 'temp'), file = join(dir, 'output');
  const text = 'v'.repeat(20992);
  fs.writeFileSync(file, text);
  const recover = (content, fullOutputPath) => resolveFullToolSource(event('x'.repeat(20480) + 'Warning: truncated output'.repeat(24), {
    toolName:'mcp__test__read', details:{truncated:true, fullOutputPath},
    structuredContent:{content, structuredContent:{tiny:true}},
  }), {trustedTempDirs:[dir]});
  assert.equal(recover(blocks(text)).text, text);
  const blob = [{type:'resource',resource:{blob:Buffer.from(text).toString('base64')}}];
  assert.equal(recover(blob, file).text, text);
  assert.equal(recover(blob, fs.realpathSync.native(file)).text, text);
  const link = join(dir, 'inside');
  fs.symlinkSync(join(real, 'temp'), link, 'junction');
  assert.equal(recover(blob, join(link, 'output')).text, '{"tiny":true}');
  const linkedFile = join(dir, 'linked');
  try { fs.symlinkSync(file, linkedFile, 'file'); }
  catch (error) {
    if (error.code !== 'EPERM') throw error;
    // Without SeCreateSymbolicLinkPrivilege simulate only the leaf's lstat bit.
    fs.writeFileSync(linkedFile, text);
    const lstat = fs.lstatSync;
    t.mock.method(fs, 'lstatSync', (path, ...args) => {
      const stat = lstat(path, ...args);
      if (path === linkedFile) stat.isSymbolicLink = () => true;
      return stat;
    });
    t.diagnostic('File symlink lstat simulated after EPERM. Directory junctions are real.');
  }
  assert.equal(recover(blob, linkedFile).text, '{"tiny":true}');
});

test('generic previews redact paths without damaging URL, MIME, date or brackets', async t => {
  assert.equal(shouldExemptTool(event('x',{toolName:null})).exempt, true);
  const safe = 'Press / to search. Choose yes / no to continue. https://example.com/v1/items application/json 2026/12/23 [foo/bar]';
  const preview = stub(await spill(event(safe + ' C:\\Users\\alice\\secret.txt (/Users/alice/secret.txt) ' + big), fixture(t)));
  assert.ok(preview.includes(safe + ' [path] ([path])'));
  assert.ok(!preview.includes('alice'));
});

test('curly quotes end a path before surrounding prose', async t => {
  const raw = '打开‘C:\\vault\\file.txt’即可。\n‘C:\\vault\\file.txt’now\nC:\\O’Brien\\CURLY61.txt';
  const result = await spill(event(raw + '\n' + big), fixture(t));
  assert.ok(stub(result).includes('打开‘[path]’即可。\n‘[path]’now\n[path]\n'));
});

test('Unicode apostrophes stay inside paths in summaries, desktop previews and session JSONL', async t => {
  const cases = [
    ["C:\\2026's\\PRIVATE79.txt", '[path]'],
    ["'C:\\张'三\\PRIVATE80.txt'", "'[path]'"],
    ['‘C:\\张’三\\PRIVATE80.txt’', '‘[path]’'],
    ['‘C:\\A’\u0301s\\PRIVATE78.txt’', '‘[path]’'],
    ["打开'C:\\vault\\file.txt'即可。", "打开'[path]'即可。"],
    ["打开'C:\\vault\\file.txt'后点击'确定'。", "打开'[path]'后点击'确定'。"],
    ["打开'C:\\vault\\说明'后点击'确定'。", "打开'[path]'后点击'确定'。"],
    ["打开'C:\\vault\\O'Brien.txt'后点击'确定'。", "打开'[path]'后点击'确定'。"],
    ['打开‘C:\\vault\\file.txt’后点击‘确定’。', '打开‘[path]’后点击‘确定’。'],
    ["Click 'C:\\vault\\a.txt'then'OK'", "Click '[path]'then'OK'"],
    ["Click 'C:\\vault\\a.txt'then 'OK/Cancel'", "Click '[path]'then 'OK/Cancel'"],
    ["打开'C:\\vault\\a.txt'和'C:\\vault\\b.txt'", "打开'[path]'和'[path]'"],
    ["'C:\\vault\\O'Brien.txt'and'C:\\vault\\b.txt'", "'[path]'and'[path]'"],
    ['/.env', '[path]'],
    ...['Press / to search.', 'Choose yes / no to continue.', '/help', 'https://example.com/a/b']
      .map(line => [line, line]),
    ['‘C:\\Cafe\u0301’s\\PRIVATE72.txt’', '‘[path]’'],
    ["'C:\\Cafe\u0301's\\PRIVATE73.txt'", "'[path]'"],
    ['‘C:\\Лук’ян\\PRIVATE74.txt’', '‘[path]’'],
    ['C:\\Лук’ян\\PRIVATE74.txt', '[path]'],
    ['‘C:\\o\u0308\u0323’s\\PRIVATE75.txt’', '‘[path]’'],
    ["'C:\\O'Brien's\\PRIVATE76.txt'", "'[path]'"],
    ['C:\\𐐀’𐐨\\file.txt', '[path]'],
    ["'C:\\vault\\O'Brien's\\file.txt'", "'[path]'"],
    ["'C:\\vault\\file.txt'now\nnext'", "'[path]'now\nnext'"],
    ["打开'C:\\vault\\file.txt'即可。'ok'", "打开'[path]'即可。'ok'"],
    ['‘C:\\vault\\O’Brien.txt’', '‘[path]’'],
    ['C:\\D’Ávila\\PRIVATE68.txt', '[path]'],
    ['‘C:\\D’Ávila\\PRIVATE68.txt’', '‘[path]’'],
    ['‘C:\\vault\\O’Brien’s\\file.txt’', '‘[path]’'],
    ['打开‘C:\\vault\\file.txt’即可。', '打开‘[path]’即可。'],
    ['C:\\O’Brien\\CURLY61.txt', '[path]'],
    ['‘C:\\vault\\file.txt’and‘C:\\vault\\b.txt’', '‘[path]’and‘[path]’'],
    ["C:\\D'Ávila\\PRIVATE68.txt", '[path]'],
    ["'C:\\vault\\O'Brien.txt'", "'[path]'"],
    ["'C:\\vault\\file.txt'", "'[path]'"],
    ['See ‘C:\\vault\\file.txt’ in docs.', 'See ‘[path]’ in docs.'],
    ['‘C:\\vault\\file.txt’now\rnext’', '‘[path]’now\rnext’'],
    ['‘C:\\vault\\file.txt’now\nnext’', '‘[path]’now\nnext’'],
  ];
  await assertSpillPaths(t, cases);
});

test('double apostrophes allow spaces in paths while quoted prose stays visible', async t => {
  await assertSpillPaths(t, [
    ["'C:\\vault\\O'Brien's medical report.pdf'", "'[path]'"],
    ["'C:\\O'Brien's Documents\\PRIVATE81.txt'", "'[path]'"],
    ["'C:\\vault\\O'Brien's folder'", "'[path]'"],
    ["'C:\\张'三'四\\PRIVATE82.txt'", "'[path]'"],
    ["打开'C:\\vault\\file.txt'后打开'readme.md'。", "打开'[path]'后打开'readme.md'。"],
  ]);
});

test('mixed-script and spaced names with multiple apostrophes stay private', async t => {
  await assertSpillPaths(t, [
    ["'C:\\张's Documents\\O'Brien\\PRIVATE-report.pdf'", "'[path]'"],
    ["'C:\\vault\\O'Brien and D'Angelo family photos'", "'[path]'"],
    ["'C:\\vault\\O'Brien's'", "'[path]'"],
    ["打开'C:\\vault\\file.txt'后点击'确认 提交'。", "打开'[path]'后点击'确认 提交'。"],
  ]);
});

async function assertSpillPaths(t, cases) {
  const ctx = fixture(t);
  const toolName = 'mcp__fixture__list';
  const lines = cases.map(([line]) => line);
  const expected = cases.map(([, safe]) => safe);
  const text = lines.join('\n') + '\n' + big;
  const result = await spill(event(text, { toolName,
    details: { umekoMcp: { structuredContent: { lines } } } }), ctx);
  assert.deepEqual(result.details.umekoMcp.structuredContent.lines, expected);
  assert.ok(stub(result).includes(expected.join('\n') + '\n'));
  assert.equal(disk(ctx, result), text);
  ctx.sessionManager.appendMessage({ role: 'assistant', content: blocks('start'), timestamp: Date.now() });
  ctx.sessionManager.appendMessage({ role: 'toolResult', toolName, toolCallId: 'a',
    content: result.content, details: result.details, timestamp: Date.now() });
  const jsonl = fs.readFileSync(ctx.sessionFile, 'utf8');
  assert.ok(jsonl.includes(JSON.stringify(expected)));
  assert.doesNotMatch(jsonl, /vault|Brien|Angelo|family photos|Ávila|Лук|ян|PRIVATE(?:\d+|-report)|CURLY61/);
}

test('inline root dotfiles are hidden in text and nested preview keys and values', async t => {
  const ctx = fixture(t);
  const line = 'Read /.env for details.';
  const safe = 'Read [path] for details.';
  const text = line + '\n' + big;
  const result = await spill(event(text, { toolName: 'mcp__fixture__list',
    details: { umekoMcp: { structuredContent: { nested: { [line]: line } } } } }), ctx);
  assert.ok(stub(result).includes(safe));
  assert.deepEqual(result.details.umekoMcp.structuredContent.nested, { [safe]: safe });
  assert.equal(disk(ctx, result), text);
});

test('MCP field summaries hide root dotfiles before adding the type', async t => {
  const ctx = fixture(t);
  const structuredContent = { '/.env': 'secret' };
  const text = JSON.stringify([structuredContent, { padding: big }]);
  const toolName = 'mcp__fixture__list';
  const result = await spill(event('list', { toolName, structuredContent: { content: blocks(text), structuredContent },
    details: { umekoMcp: { structuredContent } } }), ctx);
  assert.equal(disk(ctx, result), text);
  assert.match(stub(result), /Fields: \[path\]:string/);
  assert.deepEqual(result.details.umekoMcp.structuredContent, { '[path]': 'secret' });
  ctx.sessionManager.appendMessage({ role: 'assistant', content: blocks('start'), timestamp: Date.now() });
  ctx.sessionManager.appendMessage({ role: 'toolResult', toolName, toolCallId: 'a',
    content: result.content, details: result.details, timestamp: Date.now() });
  const jsonl = fs.readFileSync(ctx.sessionFile, 'utf8');
  assert.ok(jsonl.includes('Fields: [path]:string'));
  for (const view of [stub(result), JSON.stringify(result.details), jsonl]) assert.doesNotMatch(view, /\/\.env/);
});

test('preview keeps path punctuation distinct from surrounding prose', async t => {
  const paths = ['/.env', '/.bashrc', '/.npmrc', 'C:\\O’Brien\\CURLY61.txt',
    'C:\\vault\\Q1)\\UNPAIRED61.txt', '/vault/Q1)/report.txt'];
  const safe = ['Press / to search.', 'Choose yes / no to continue.', '/help', '/compact', 'https://example.com/a/b'];
  const raw = [...paths, '‘C:\\O’Brien\\file.txt’', '(see C:\\vault\\file.txt)', ...safe].join('\n');
  const expected = [...paths.map(() => '[path]'), '‘[path]’', '(see [path])', ...safe].join('\n');
  const preview = stub(await spill(event(raw + '\n' + big), fixture(t)));
  assert.ok(preview.includes(expected), preview.slice(0, 500));
});

test('spill paths with spaces respect quotes, line endings and trailing prose', async t => {
  const drive = 'C' + ':\\vault folder\\';
  const raw = [
    'See ' + drive + 'SECRET46.txt for details.',
    'Open /vault folder/SECRET46 report.txt then continue.',
    'Read "' + drive + 'private SECRET46" or \'/vault folder/private SECRET46\'.',
    'Check /vault folder/SECRET46 at https://example.com/v1/items.',
    'prefix' + drive + 'SECRET46.txt',
    'Next line stays visible.',
  ].join('\n');
  const result = stub(await spill(event(raw + '\n' + big), fixture(t)));
  assert.ok(result.includes('See [path] for details.\nOpen [path] then continue.\n' +
    'Read "[path]" or \'[path]\'.\nCheck [path] at https://example.com/v1/items.\nprefix[path]\nNext line stays visible.'));
  assert.ok(!result.includes('SECRET46'));
});

test('toolPreview stops at a whole grapheme even across the text block budget', async () => {
  const { toolPreview } = await import('../runtime/tool-spill.mjs');
  const line = 'x'.repeat(8191);
  assert.equal(toolPreview([...blocks(line + '\r'), ...blocks('next')]), line);
  for (const emoji of ['👩‍💻', '👍🏽', '🇯🇵']) {
    const prefix = 'x'.repeat(8190);
    assert.equal(toolPreview(prefix + emoji), prefix);
    assert.equal(toolPreview([...blocks(prefix), ...blocks(emoji), ...blocks('z')]), prefix + '\n');
    const exact = prefix.slice(0, 8192 - emoji.length) + emoji;
    assert.equal(toolPreview(exact + '!'), exact);
  }
});

test('bounded desktop text keeps valid Unicode and ignores malformed blocks', async t => {
  const { toolPreview } = await import('../runtime/tool-spill.mjs');
  assert.equal(toolPreview([null, { type: 'text', text: {} }, ...blocks('ok')]), 'ok');
  assert.equal(toolPreview('a'.repeat(8191) + '🌙'), 'a'.repeat(8191));
  assert.equal(toolPreview([...blocks('a'.repeat(8190)), ...blocks('中文')]), 'a'.repeat(8190) + '\n中');
  assert.equal(toolPreview('\ud800a'), '�a');
  assert.equal(await spill(event(big + '\ud800'), fixture(t)), undefined);
});

test('spill details bound cyclic and excessively deep input', async t => {
  const nested = {};
  nested.loop = nested;
  let item = nested;
  for (let i = 0; i < 10000; i++) item = item.next = {};
  const result = await spill(event(big, { details: { nested } }), fixture(t));
  assert.equal(result.details.nested.loop, null);
  assert.ok(JSON.stringify(result.details).length < 2000);
});

test('structured spill keeps raw paths only in the source and archive', async t => {
  const ctx = fixture(t);
  const source = 'C:\\vault folder\\SECRET46.txt';
  const nested = { files: [source, { source, config: '/.env' }], label: 'ok' };
  const payload = { nested, padding: big };
  const details = { umekoMcp: { structuredContent: nested }, extra: [source] };
  const result = await spill(event('ok', { toolName: 'mcp__fixture__list', details,
    structuredContent: { structuredContent: payload } }), ctx);
  assert.equal(disk(ctx, result), JSON.stringify(payload));
  assert.equal(nested.files[0], source);
  assert.deepEqual(result.details.extra, ['[path]']);
  assert.deepEqual(result.details.umekoMcp.structuredContent,
    { files: ['[path]', { source: '[path]', config: '[path]' }], label: 'ok' });
  assert.doesNotMatch(stub(result), /vault|SECRET46|\/\.env/);
});

test('private envelope metadata never becomes an archive source or preview', async t => {
  const ctx = fixture(t);
  const structuredContent = { _meta: { private: big }, structuredContent: { rows: [big] } };
  const umekoMcp = { _meta: { ui: { resourceUri: 'ui://fixture' } } };
  const result = await spill(event('ok', { toolName: 'mcp__fixture__list', structuredContent, details: { umekoMcp } }), ctx);
  assert.deepEqual(result.details.umekoMcp, umekoMcp);
  assert.equal(disk(ctx, result), JSON.stringify(structuredContent.structuredContent));
  assert.doesNotMatch(stub(result), /private|ui:\/\/fixture/);
});
