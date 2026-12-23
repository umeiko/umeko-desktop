import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import syncFs from 'node:fs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { exportSessionToJsonl } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/session-export.js';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { mkdtemp } from 'node:fs/promises';

import { SessionManager } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/session-manager.js';
import { importSession, deleteSession, execute } from '../runtime/session-files.mjs';
import * as files from '../runtime/session-archive-files.mjs';
import * as archive from '../runtime/session-archive-index.mjs';

const {
  ARCHIVE_DETAILS_KEY, SPILL_ID_RE, saveSpill, readSpillSlice,
  extractSpillRef, collectReferencedSpillIds, copyReferencedSpills,
  removeOwnedSpills, removeOwnedArchiveCache, pruneOrphanSpills,
  archiveCacheDir, copySessionArchive,
} = files;
const {
  createSessionArchiveIndex, resolveActiveBranch, normalizeSearchText, buildFtsQuery,
} = archive;

const stamp = '2026-12-23T00:00:00.000Z';
const makeHeader = cwd => ({ type: 'session', version: 3, id: 'archive-test', timestamp: stamp, cwd });
const row = rows => rows.map(value => JSON.stringify(value)).join('\n') + '\n';
const message = (id, parentId, role, content, details) => ({
  type: 'message', id, parentId, timestamp: stamp,
  message: { role, content, ...(details ? { details } : {}) },
});
const user = (id, parentId, text, details) => message(id, parentId, 'user', text, details);
const tool = (id, parentId, text, spillId) => message(id, parentId, 'toolResult', text, {
  toolCallId: 'call-' + id, toolName: 'read',
  [ARCHIVE_DETAILS_KEY]: { spillId, ext: 'txt' },
});

async function fixture(t, name = 'session') {
  const root = await mkdtemp(join(tmpdir(), 'umeko-archive-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const folder = join(root, '测试目录', '归档 测试', '项目😀', '中文会话');
  await fs.mkdir(folder, { recursive: true });
  const sessionFile = join(folder, name + '.jsonl');
  await fs.writeFile(sessionFile, row([makeHeader(folder)]));
  const dataDir = join(root, 'data');
  await fs.mkdir(dataDir, { recursive: true });
  return { root, folder, sessionFile, dataDir };
}

async function writeSpill(sessionFile, text, ext = 'txt', spillId) {
  const result = await saveSpill({ sessionFile, text, ext, ...(spillId ? { spillId } : {}) });
  assert.equal(result.ok, true, result.error);
  return result.spillId;
}

function managerFor(sessionFile, branch, allEntries = branch) {
  return {
    getBranch: () => branch,
    getEntries: () => allEntries,
    getSessionFile: () => sessionFile,
    getSessionId: () => 'archive-test',
    getLeafId: () => branch.at(-1)?.id,
  };
}

async function newIndex(dataDir) {
  const index = await createSessionArchiveIndex({ dataDir });
  assert.ok(index && typeof index.grep === 'function' && typeof index.expandEntries === 'function');
  return index;
}

test('atomic spill write, strict IDs, read-only permissions and bounded slices', async t => {

  assert.equal(ARCHIVE_DETAILS_KEY, 'umekoArchive');
  assert.match('sp_' + 'a'.repeat(16), SPILL_ID_RE);
  assert.doesNotMatch('sp_' + 'a'.repeat(15), SPILL_ID_RE);
  const f = await fixture(t);
  const calls = t.mock.method(syncFs, 'openSync');
  const id = await writeSpill(f.sessionFile, '第一行\n数据库连接\n第三行\n', 'txt');
  assert.ok(calls.mock.calls.some(({ arguments: [, flags, mode] }) => flags === 'wx' && mode === 0o600));
  calls.mock.restore();
  const dir = await fs.stat(f.sessionFile + '.spills');
  if (process.platform !== 'win32') assert.equal(dir.mode & 0o777, 0o700);
  assert.match(id, /^sp_[a-f0-9]{32}$/);
  const spillPath = f.sessionFile + '.spills/' + id + '.txt';
  const spillStat = await fs.stat(spillPath);
  assert.equal(spillStat.isFile(), true);
  if (process.platform !== 'win32') assert.equal(spillStat.mode & 0o777, 0o444);
  const lines = await readSpillSlice({ sessionFile: f.sessionFile, spillId: id, startLine: 2, lineCount: 1 });
  assert.equal(lines.ok, true);
  assert.equal(lines.content, '数据库连接');
  assert.equal(lines.actualStartLine, 2);
  const contextual = await readSpillSlice({ sessionFile: f.sessionFile, spillId: id, query: '据库', contextLines: 1 });
  assert.equal(contextual.ok, true);
  assert.match(contextual.content, /数据库连接/);
  const missing = await readSpillSlice({ sessionFile: f.sessionFile, spillId: 'sp_' + 'f'.repeat(16) });
  assert.equal(missing.ok, false);
  assert.equal(missing.code, 'archive_missing');
  const bad = await saveSpill({ sessionFile: f.sessionFile, text: 'x', ext: 'exe' });
  assert.equal(bad.ok, false);
  const io = await saveSpill({ sessionFile: join(f.sessionFile, 'missing.jsonl'), text: 'x', ext: 'txt' });
  assert.equal(io.ok, false);
});

test('UTF-8 byte offsets never split CJK extension B, emoji, or surrogate pairs', async t => {
  const f = await fixture(t);
  const payload = JSON.stringify({ text: '前缀数据库连接𠮷🙂' + 'x'.repeat(500_000) + '定位𠮷' });
  const id = await writeSpill(f.sessionFile, payload, 'json');
  const window = await readSpillSlice({ sessionFile: f.sessionFile, spillId: id, query: '定位', maxTokens: 32 });
  assert.match(window.content, /定位𠮷/);
  const first = await readSpillSlice({ sessionFile: f.sessionFile, spillId: id, maxTokens: 11 });
  assert.ok(first.hasMore && first.truncated && first.nextByteOffset <= 38);
  for (const offset of [0, 1, 2, 3, 4, 5, Buffer.byteLength(payload.split('🙂')[0]) - 1, 510_000]) {
    const part = await readSpillSlice({ sessionFile: f.sessionFile, spillId: id, byteOffset: offset, maxTokens: 256 });
    assert.equal(part.ok, true, part.error);
    assert.equal(part.content.includes('\uFFFD'), false);
    assert.equal(Buffer.from(part.content).toString('utf8').includes('\uFFFD'), false);
    assert.ok(part.actualStartByte >= 0 && part.actualEndByte <= Buffer.byteLength(payload));
  }
});

test('reference extraction, copying and orphan pruning preserve only referenced files', async t => {
  const f = await fixture(t), target = join(f.folder, 'copy.jsonl');
  await fs.writeFile(target, row([makeHeader(f.folder)]));
  const keep = await writeSpill(f.sessionFile, 'keep', 'txt');
  const sibling = await writeSpill(f.sessionFile, 'sibling', 'md');
  const entries = [tool('keep-entry', null, 'tool output', keep), user('plain', 'keep-entry', 'text')];
  assert.equal(extractSpillRef(entries[0]).spillId, keep);
  assert.equal(extractSpillRef(entries[1]), undefined);
  assert.deepEqual(collectReferencedSpillIds(entries), new Set([keep]));
  const copied = await copyReferencedSpills(f.sessionFile, target, [keep, 'sp_' + '0'.repeat(16)]);
  assert.deepEqual(copied.copied, [keep]);
  assert.deepEqual(copied.missing, ['sp_' + '0'.repeat(16)]);
  const orphan = await writeSpill(f.sessionFile, 'orphan', 'txt');
  await fs.writeFile(join(f.sessionFile + '.spills', '.tmp.bad'), 'partial');
  entries.push(tool('sibling', null, 'other', sibling));
  await pruneOrphanSpills(f.sessionFile, entries, new Set([keep]));
  await assert.rejects(fs.stat(join(f.sessionFile + '.spills', '.tmp.bad')));
  assert.equal(await fs.readFile(join(f.sessionFile + '.spills', sibling + '.md'), 'utf8'), 'sibling');
  await assert.rejects(fs.stat(join(f.sessionFile + '.spills', orphan + '.txt')));
});

test('active projection applies context_edit and compaction boundaries exactly', async t => {
  const f = await fixture(t);
  const root = user('root', null, 'root');
  const a1 = tool('a1', 'root', 'A1 数据库连接', await writeSpill(f.sessionFile, 'A1 full spill 数据库连接', 'txt'));
  const failed = user('failed', 'a1', 'retried network error');
  const replacement = user('replacement', 'failed', 'retry succeeded');
  const edit = { type: 'context_edit', id: 'edit', parentId: 'replacement', targetId: 'failed', replacement: null, timestamp: stamp };
  const compact = { type: 'compaction', id: 'compact', parentId: 'edit', firstKeptEntryId: 'replacement', summary: 'old', timestamp: stamp };
  const branch = [root, a1, failed, replacement, edit,
    { ...compact, id: 'first', firstKeptEntryId: 'a1' }, compact,
    { ...edit, id: 'edited', targetId: 'replacement', replacement: { content: 'updated' } }];
  const sessionManager = managerFor(f.sessionFile, branch);
  const index = await newIndex(f.dataDir);
  for (const scope of ['all', 'compacted']) {
    const { hits } = await index.grep({ sessionManager, query: 'full', scope });
    assert.equal(hits[0].compacted, true);
    assert.equal(hits[0].entryId, 'a1');
  }
  assert.equal((await index.grep({ sessionManager, query: 'retried' })).hits.length, 0);
  assert.equal((await index.expandEntries({ sessionManager, fromEntryId: 'failed' })).code, 'not_in_branch');
  const range = await index.expandEntries({ sessionManager, fromEntryId: 'a1', toEntryId: 'replacement' });
  assert.deepEqual(range.entries.map(e => e.text), ['A1 数据库连接', 'updated']);
  assert.equal(range.entries[0].compacted, true);
  const projected = resolveActiveBranch(managerFor(f.sessionFile, branch, branch));
  assert.equal(projected.some(entry => entry.entryId === 'failed'), false);
  const pA1 = projected.find(entry => entry.entryId === 'a1');
  assert.ok(pA1);
  assert.equal(pA1.compacted, true);
  assert.equal(pA1.spillRef.spillId, a1.message.details[ARCHIVE_DETAILS_KEY].spillId);
  assert.equal(projected.every((entry, i) => entry.seq === i + 1), true);
  index.close();
});

test('normalization retains CJK phrases and code symbols', async t => {
  assert.equal(typeof normalizeSearchText, 'function');
  assert.equal(typeof buildFtsQuery, 'function');
  const text = '数据库连接 连接超时 日本語 한국어 𠮷 C++ get_user_id 0x80070005 foo.bar 订单编号A-123';
  const normalized = normalizeSearchText(text);
  for (const token of ['数 据 库', '日 本 語', '한 국 어', '𠮷', 'get_user_id', 'foo.bar']) assert.match(normalized, new RegExp(token.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
  const f = await fixture(t), index = await newIndex(f.dataDir);
  const sessionManager = managerFor(f.sessionFile, [user('matrix', null, text)]);
  for (const query of ['库', '数据库', '数据库连接', '连接超时', 'C++', 'get_user_id', '0x80070005', 'foo.bar', '订单编号A-123', '日本語', '한국어', '𠮷'])
  {
    assert.equal(typeof buildFtsQuery(query), 'string');
    const { hits } = await index.grep({ sessionManager, query, scope: 'conversation' });
    assert.equal(hits[0]?.byteOffset, Buffer.byteLength(text.slice(0, text.indexOf(query))), query);
  }
  index.close();
});

test('grep and expand are restricted to current branch, support scopes and spill fallback', async t => {
  const f = await fixture(t);
  const root = user('root', null, '共享');
  const aSpill = await writeSpill(f.sessionFile, 'A branch full spill 数据库连接 C++', 'txt');
  const bSpill = await writeSpill(f.sessionFile, 'B branch spill 한국어', 'txt');
  const a = tool('a', 'root', 'A branch 数据库连接', aSpill);
  const b = tool('b', 'root', 'B branch 한국어', bSpill);
  const entries = [root, a, b];
  const index = await newIndex(f.dataDir);
  const onA = managerFor(f.sessionFile, [root, a], entries);
  const onB = managerFor(f.sessionFile, [root, b], entries);
  const aHit = await index.grep({ sessionManager: onA, query: '数据库', scope: 'all', limit: 8, maxTokens: 1200 });
  assert.equal(aHit.ok, true); assert.ok(aHit.hits.some(hit => hit.entryId === 'a'));
  const bLeak = await index.grep({ sessionManager: onB, query: '数据库', scope: 'all' });
  assert.equal(bLeak.ok, true); assert.equal(bLeak.hits.some(hit => hit.entryId === 'a'), false);
  const expanded = await index.expandEntries({ sessionManager: onA, fromEntryId: 'a', maxTokens: 2048 });
  assert.equal(expanded.ok, true); assert.equal(expanded.entries[0].spillRef.spillId, aSpill);
  assert.equal((await index.grep({ sessionManager: onA, query: '한국어' })).hits.length, 0);
  assert.equal((await index.expandEntries({ sessionManager: onB, fromEntryId: 'a' })).code, 'not_in_branch');
  const out = await index.expandEntries({ sessionManager: onA, fromEntryId: 'b' });
  assert.equal(out.ok, false); assert.equal(out.code, 'not_in_branch');
  const toolHit = await index.grep({ sessionManager: onB, query: '한국어', scope: 'tool_outputs' });
  assert.equal(toolHit.ok, true); assert.ok(toolHit.hits.some(hit => hit.spillId === bSpill));
  await index.close();
});

test('large spill uses bounded fallback and cache rebuild remains lossless', async t => {
  const f = await fixture(t);
  const huge = JSON.stringify({ header: 'x'.repeat(270_000), tail: 'needle𠮷 alpha intervening omega' }, null, 2);
  const id = await writeSpill(f.sessionFile, huge, 'json');
  const entry = tool('huge', null, 'large spill', id);
  await fs.appendFile(f.sessionFile, row([entry]));
  const manager = SessionManager.open(f.sessionFile);
  const index = await newIndex(f.dataDir);
  const hit = await index.grep({ sessionManager: manager, query: 'needle𠮷', scope: 'tool_outputs' });
  assert.equal(hit.ok, true); assert.ok(hit.hits.length > 0);
  const cache = archiveCacheDir(f.dataDir, f.sessionFile);
  assert.equal(hit.hits[0].line, 3);
  assert.ok(hit.hits[0].partialIndexed);
  for (const [query, count] of [['alpha omega',1],['alpha absent',0]]) {
    const result = await index.grep({sessionManager:manager, query});
    assert.equal(result.hits.length, count);
  }
  assert.ok((await fs.readdir(cache)).some(name => name.endsWith('.sqlite')));
  index.close();
  assert.deepEqual(await fs.readdir(cache), []);
  const fresh = await newIndex(f.dataDir);
  const rebuilt = await fresh.grep({ sessionManager: SessionManager.open(f.sessionFile), query: 'needle𠮷', scope: 'tool_outputs' });
  assert.equal(rebuilt.ok, true); assert.ok(rebuilt.hits.length > 0);
  const { DatabaseSync } = await import('node:sqlite');
  const path = join(cache, (await fs.readdir(cache)).find(name => name.endsWith('.sqlite')));
  const rebuiltDb = new DatabaseSync(path, {readOnly:true});
  try {
    const doc = rebuiltDb.prepare("SELECT spillId, partialIndexed FROM docs WHERE docs MATCH 'header'").get();
    assert.equal(doc.spillId, id);
    assert.equal(doc.partialIndexed, 1);
  } finally { rebuiltDb.close(); fresh.close(); }
  assert.deepEqual(await fs.readdir(cache), []);
});

test('two archive readers can index and search concurrently without SQLITE_BUSY', async t => {
  const f = await fixture(t);
  const entry = user('one', null, '数据库连接 concurrent');
  const manager = managerFor(f.sessionFile, [entry], [entry]);
  const first = await newIndex(f.dataDir), second = await newIndex(f.dataDir);
  const results = await Promise.all(Array.from({ length: 12 }, (_, i) =>
    (i % 2 ? first : second).grep({ sessionManager: manager, query: '数据库', limit: 8 })));
  for (const result of results) { assert.equal(result.ok, true); assert.equal(result.hits.length, 1); }
  await first.close(); await second.close();
});

test('owned spill and archive cache cleanup is safe and idempotent', async t => {
  const f = await fixture(t);
  const id = await writeSpill(f.sessionFile, 'private', 'txt');
  const index = await newIndex(f.dataDir);
  await index.grep({ sessionManager: managerFor(f.sessionFile, [user('u', null, 'x')]), query: 'x' });
  await index.close();
  await removeOwnedArchiveCache(f.dataDir, f.sessionFile);
  await removeOwnedSpills(f.sessionFile);
  await assert.rejects(fs.stat(f.sessionFile + '.spills/' + id + '.txt'));
  await removeOwnedSpills(f.sessionFile);
  await assert.rejects(fs.stat(archiveCacheDir(f.dataDir, f.sessionFile)), { code: 'ENOENT' });
});

test('fallback and close during chunked sync never expose hidden tool content', async t => {
  const f = await fixture(t);
  const rows = Array.from({length: 100}, (_, i) => user(String(i), null, '数据库🧪'.repeat(10)));
  for (const toolName of [files.ARCHIVE_GREP, files.ARCHIVE_EXPAND]) {
    const result = tool(toolName, null, 'hidden', undefined);
    result.message.toolName = toolName;
    rows.push(result);
  }
  rows.push({type:'custom_message', id:'receipt', customType:'umeko-compaction', display:true, content:'hidden'});
  const sessionManager = managerFor(f.sessionFile, rows);
  const fallback = createSessionArchiveIndex();
  assert.deepEqual((await fallback.grep({ sessionManager, query:'hidden' })).hits, []);
  const { hits } = await fallback.grep({ sessionManager, query:'数据库', limit:2, maxTokens:10 });
  assert.ok(hits.length && hits.length <= 2);
  assert.ok(Buffer.byteLength(hits.map(h => h.snippet).join('')) <= 35);
  const range = await fallback.expandEntries({ sessionManager, fromEntryId:'0', toEntryId:'5', maxTokens:10 });
  assert.ok(range.truncated && range.hasMore);
  assert.ok(Buffer.byteLength(range.entries[0].text) <= 35);
  fallback.close();
  const index = await newIndex(f.dataDir);
  const sync = index.syncBranch(sessionManager);
  await new Promise(resolve => setImmediate(resolve));
  index.close();
  assert.equal((await sync).code, 'archive_closed');
});

const header = cwd => ({ type: 'session', version: 3, id: 'source-id', timestamp: stamp, cwd });
const toolEntry = (id, parentId, text, spillId) => ({ type: 'message', id, parentId, timestamp: stamp,
  message: { role: 'toolResult', toolCallId: 'call-' + id, toolName: 'read', content: text,
    details: { [ARCHIVE_DETAILS_KEY]: { spillId, ext: 'txt' } } } });
const encode = rows => rows.map(row => JSON.stringify(row)).join('\n') + '\n';

async function lifecycleFixture(t) {
  const root = await mkdtemp(join(tmpdir(), 'umeko-archive-lifecycle-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const profile = join(root, 'profile');
  const sessionDir = join(profile, 'pi', 'sessions');
  const cwd = join(root, 'project');
  await fs.mkdir(sessionDir, { recursive: true });
  await fs.mkdir(cwd, { recursive: true });
  const source = join(root, 'source.jsonl');
  await fs.writeFile(source, encode([header(cwd), user('u', null, 'branch A')]))
  return { root, profile, sessionDir, cwd, source };
}

async function spillFor(file, text, id) {
  return writeSpill(file, text, 'txt', id);
}

async function createSourceWithSpill(t, rows = undefined) {
  const f = await lifecycleFixture(t);
  const spill = await spillFor(f.source, 'full spill: 数据库连接 𠮷');
  const entries = rows || [header(f.cwd), toolEntry('tool-a', null, 'A tool output', spill)];
  await fs.writeFile(f.source, encode(entries));
  return { ...f, spill, entries };
}

test('importSession copies adjacent referenced spills and accepts standalone legacy JSONL', async t => {
  const f = await createSourceWithSpill(t);
  const imported = await importSession({ source: f.source, sessionDir: f.sessionDir, cwd: f.cwd });
  const copied = join(imported.file + '.spills', f.spill + '.txt');
  assert.equal(await fs.readFile(copied, 'utf8'), 'full spill: 数据库连接 𠮷');
  const standalone = join(f.root, 'standalone.jsonl');
  await fs.writeFile(standalone, encode(f.entries));
  const legacy = await importSession({ source: standalone, sessionDir: f.sessionDir, cwd: f.cwd });
  assert.equal((await readSpillSlice({ sessionFile: legacy.file, spillId: f.spill })).code, 'archive_missing');
  await assert.rejects(fs.stat(legacy.file + '.spills'));
});

test('cloneSession copies every tree-referenced spill and remains readable after source deletion', async t => {
  const f = await createSourceWithSpill(t);
  const imported = await importSession({ source: f.source, sessionDir: f.sessionDir, cwd: f.cwd });
  await fs.appendFile(imported.file, '\n{broken\n');
  const result = await execute({ operation: 'clone', profile: f.profile, session: imported, cwd: f.cwd });
  const clone = result.session;
  assert.equal(await fs.readFile(join(clone.file + '.spills', f.spill + '.txt'), 'utf8'), 'full spill: 数据库连接 𠮷');
  await deleteSession({ profile: f.profile, session: imported });
  assert.equal(await fs.readFile(join(clone.file + '.spills', f.spill + '.txt'), 'utf8'), 'full spill: 数据库连接 𠮷');
});

test('deleteSession removes read-only spill sidecars and archive cache', async t => {
  const f = await createSourceWithSpill(t);
  const imported = await importSession({ source: f.source, sessionDir: f.sessionDir, cwd: f.cwd });
  const cache = archiveCacheDir(f.profile, imported.file);
  const index = createSessionArchiveIndex({dataDir:f.profile});
  const sessionManager = SessionManager.open(imported.file);
  await index.syncBranch(sessionManager);
  try {
    if (process.platform === 'win32')
      await assert.rejects(deleteSession({profile:f.profile, session: imported}), {code:'EBUSY'});
    assert.ok(await fs.stat(imported.file));
  } finally { index.close(); }
  await deleteSession({ profile: f.profile, session: imported });
  await assert.rejects(fs.stat(imported.file));
  await assert.rejects(fs.stat(imported.file + '.spills'));
  await assert.rejects(fs.stat(cache));
});

test('locked or unsafe spill sidecar leaves primary JSONL retryable', async t => {
  const f = await createSourceWithSpill(t);
  const imported = await importSession({ source: f.source, sessionDir: f.sessionDir, cwd: f.cwd });
  const sidecar = imported.file + '.spills';
  const outside = join(f.root, 'outside');
  await fs.mkdir(outside);
  await fs.rm(sidecar, { recursive: true, force: true });
  await fs.symlink(outside, sidecar, 'junction');
  const result = await execute({ operation: 'delete', profile: f.profile, sessions: [imported] });
  assert.equal(result.deleted.length, 0);
  assert.equal(result.errors.length, 1);
  assert.ok(await fs.stat(imported.file));
  await fs.rm(sidecar, { force: true, recursive: true });
});

test('real Pi SessionManager branch fork copies only the fork branch spill', async t => {
  const f = await lifecycleFixture(t);
  const manager = SessionManager.create(f.cwd, f.sessionDir);
  manager.appendMessage({role:'assistant', content:[{type:'text',text:'root'}],timestamp:Date.now()});
  const a = manager.appendMessage({ role: 'user', content: 'A branch', timestamp: Date.now() });
  const aSpill = await spillFor(manager.getSessionFile(), 'A spill');
  const aTool = manager.appendMessage({ role: 'toolResult', toolCallId: 'call-a', toolName: 'read', content: 'A output',
    details: { [ARCHIVE_DETAILS_KEY]: { spillId: aSpill, ext: 'txt' } }, timestamp: Date.now() });
  manager.branch(a);
  manager.appendMessage({ role: 'user', content: 'B branch', timestamp: Date.now() });
  const bSpill = await spillFor(manager.getSessionFile(), 'B spill');
  manager.appendMessage({ role: 'toolResult', toolCallId: 'call-b', toolName: 'read', content: 'B output',
    details: { [ARCHIVE_DETAILS_KEY]: { spillId: bSpill, ext: 'txt' } }, timestamp: Date.now() });
  const sourceFile = manager.getSessionFile();
  const forkedFile = manager.createBranchedSession(aTool);
  assert.ok(forkedFile);
  const forked = SessionManager.open(forkedFile);
  const copying = copySessionArchive(sourceFile, forked, {fork:true});
  const index = createSessionArchiveIndex();
  const hits = await index.grep({sessionManager:forked, query:'spill'});
  await copying;
  assert.equal(hits.hits[0].spillId, aSpill);
  index.close();
  assert.equal(await fs.readFile(join(forkedFile + '.spills', aSpill + '.txt'), 'utf8'), 'A spill');
  await assert.rejects(fs.stat(join(forkedFile + '.spills', bSpill + '.txt')));
  await deleteSession({profile:f.profile,session:{file:sourceFile,id:SessionManager.open(sourceFile).getSessionId()}});
  assert.equal(await fs.readFile(join(forkedFile + '.spills', aSpill + '.txt'), 'utf8'), 'A spill');
});

test('current-branch export copies only selected branch spills and full export can copy all', async t => {
  const f = await lifecycleFixture(t);
  const source = join(f.root, 'tree.jsonl');
  const aSpill = await spillFor(source, 'export A');
  const bSpill = await spillFor(source, 'export B');
  const rows = [header(f.cwd), toolEntry('a', null, 'A', aSpill), toolEntry('b', null, 'B', bSpill)];
  await fs.writeFile(source, encode(rows));
  const branchExport = join(f.root, 'branch-export.jsonl');
  const manager = SessionManager.open(source);
  manager.branch('a');
  exportSessionToJsonl(manager, branchExport);
  await copySessionArchive(source, manager, {output:branchExport,branchOnly:true});
  assert.ok(await fs.stat(join(branchExport + '.spills', aSpill + '.txt')));
  await assert.rejects(fs.stat(join(branchExport + '.spills', bSpill + '.txt')));
  const fullExport = join(f.root, 'full-export.jsonl');
  const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url));
  const result = spawnSync(process.execPath, [bridge, '--session-action'], {
    input: JSON.stringify({action:'export', sessionFile:source, outputFile:fullExport}),
    windowsHide:true, encoding:'utf8', timeout:30000,
  });
  assert.equal(result.status, 0, result.stderr + result.stdout);
  assert.ok(await fs.stat(join(fullExport + '.spills', aSpill + '.txt')));
  assert.ok(await fs.stat(join(fullExport + '.spills', bSpill + '.txt')));
});

test('pruneOrphanSpills scans full tree and preserves sibling branch references', async t => {
  const f = await lifecycleFixture(t);
  const keepA = await spillFor(f.source, 'A');
  const keepB = await spillFor(f.source, 'B');
  const stale = await spillFor(f.source, 'stale');
  const entries = [toolEntry('a', null, 'A', keepA), toolEntry('b', null, 'B', keepB)];
  await fs.writeFile(join(f.source + '.spills', '.tmp.partial'), 'partial');
  await pruneOrphanSpills(f.source, entries, new Set([keepA]));
  await assert.rejects(fs.stat(join(f.source + '.spills', stale + '.txt')));
  assert.ok(await fs.stat(join(f.source + '.spills', keepB + '.txt')));
});

test('external junctions work but owned spill and cache junctions are rejected', async t => {
  const f = await fixture(t);
  const alias = join(f.root, 'alias');
  await fs.symlink(f.folder, alias, 'junction');
  const sessionFile = join(alias, 'test.jsonl');
  const spillId = await writeSpill(sessionFile, '𠮷hello');
  const slice = await readSpillSlice({sessionFile, spillId, byteOffset:0, maxTokens:1});
  assert.equal(slice.content, '𠮷');
  assert.equal(slice.nextByteOffset, 4);
  const data = join(alias, 'profile');
  assert.equal(files.ensureArchiveCacheDir(data, sessionFile), archiveCacheDir(data, sessionFile));
  const unsafe = join(alias, 'unsafe.jsonl');
  await fs.symlink(f.dataDir, unsafe + '.spills', 'junction');
  assert.equal((await saveSpill({sessionFile:unsafe, text:'unsafe', ext:'txt'})).ok, false);
  await fs.symlink(f.dataDir, join(alias, 'cache'), 'junction');
  assert.throws(() => files.ensureArchiveCacheDir(alias, sessionFile));
});

test('clone rolls back JSONL and read-only temporary spill even if directory cleanup fails', async t => {
  const f = await createSourceWithSpill(t);
  const session = await importSession({source:f.source, sessionDir:f.sessionDir, cwd:f.cwd});
  const rename = fs.rename;
  let target, temporary;
  t.mock.method(fs, 'rename', async (src, dst) => {
    if (!dst.endsWith('.txt')) return rename(src, dst);
    temporary = src;
    target = dst.split('.spills')[0];
    await fs.chmod(src, 0o444);
    await fs.writeFile(target + '.spills/unowned', 'keep');
    throw new Error('copy interrupted');
  });
  await assert.rejects(execute({operation:'clone',profile:f.profile,session,cwd:f.cwd}), /copy interrupted/);
  await assert.rejects(fs.access(target), {code:'ENOENT'});
  await assert.rejects(fs.access(temporary), {code:'ENOENT'});
  assert.equal(await fs.readFile(target + '.spills/unowned','utf8'), 'keep');
});
