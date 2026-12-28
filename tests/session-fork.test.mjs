import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import {
  ARCHIVE_DETAILS_KEY,
  saveSpill,
  spillPath,
} from '../runtime/session-archive-files.mjs';
import {
  computeForkTitle,
  createReadOnlySnapshotFork,
  readSnapshotEntries,
  resolveCleanSnapshotLeaf,
} from '../runtime/session-fork.mjs';

const STAMP = '2026-12-26T00:00:00.000Z';

function jsonl(rows) {
  return rows.map(row => JSON.stringify(row)).join('\n') + '\n';
}

function header(id, cwd, extra = {}) {
  return { type: 'session', version: 3, id, timestamp: STAMP, cwd, ...extra };
}

function user(id, parentId, text) {
  return { type: 'message', id, parentId, timestamp: STAMP, message: { role: 'user', content: text, timestamp: 1000 } };
}

function assistant(id, parentId, content, extra = {}) {
  return {
    type: 'message', id, parentId, timestamp: STAMP,
    message: { role: 'assistant', content, stopReason: 'stop', timestamp: 2000, ...extra },
  };
}

function toolResult(id, parentId, toolCallId, text, spillId) {
  return {
    type: 'message', id, parentId, timestamp: STAMP,
    message: {
      role: 'toolResult', toolCallId, toolName: 'read', content: [{ type: 'text', text }],
      isError: false, timestamp: 2500,
      ...(spillId ? { details: { [ARCHIVE_DETAILS_KEY]: { spillId, ext: 'txt' } } } : {}),
    },
  };
}

async function makeWorkspace(t) {
  const root = await fsp.mkdtemp(join(tmpdir(), 'umeko-snapshot-fork-'));
  t.after(() => fsp.rm(root, { recursive: true, force: true }));
  const sessionDir = join(root, 'sessions');
  const workspace = join(root, 'workspace');
  await fsp.mkdir(sessionDir, { recursive: true });
  await fsp.mkdir(workspace, { recursive: true });
  return { root, sessionDir, workspace };
}

test('read-only snapshot fork ignores unterminated trailing line and never mutates source file', async t => {
  const { sessionDir, workspace } = await makeWorkspace(t);
  const sourceFile = join(sessionDir, 'source.jsonl');
  const complete = jsonl([
    header('src-session-1', workspace),
    user('u1', null, 'First question'),
    assistant('a1', 'u1', [{ type: 'text', text: 'First answer' }]),
  ]);
  const tornTail = '{"type":"message","id":"u2","parentId":"a1","message":{"role":"user","content":"half-written';
  await fsp.writeFile(sourceFile, complete + tornTail, 'utf8');
  const beforeBytes = await fsp.readFile(sourceFile);
  const beforeStat = await fsp.stat(sourceFile);

  const forked = await createReadOnlySnapshotFork({
    targetFile: sourceFile,
    sessionDir,
    defaultCwd: workspace,
    listSessions: async () => [],
  });

  const afterBytes = await fsp.readFile(sourceFile);
  const afterStat = await fsp.stat(sourceFile);
  assert.deepEqual(afterBytes, beforeBytes);
  assert.equal(afterStat.mtimeMs, beforeStat.mtimeMs);

  const parsed = readSnapshotEntries(forked.file);
  assert.equal(parsed.header.version, 3);
  assert.equal(parsed.header.parentSession, sourceFile);
  assert.notEqual(parsed.header.id, 'src-session-1');
  assert.match(parsed.header.id, /^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i);
  assert.deepEqual(
    parsed.entries.filter(e => e.type === 'message').map(e => e.id),
    ['u1', 'a1'],
  );
  assert.equal(parsed.latestSessionName, '(Fork1) First question');
});

test('in-memory v1/v2 migration produces valid v3 fork without rewriting source file', async t => {
  const { sessionDir, workspace } = await makeWorkspace(t);
  const sourceFile = join(sessionDir, 'legacy-v1.jsonl');
  const raw = jsonl([
    { type: 'session', version: 1, id: 'legacy-1', timestamp: STAMP, cwd: workspace },
    { type: 'message', timestamp: STAMP, message: { role: 'user', content: 'Legacy prompt' } },
    { type: 'message', timestamp: STAMP, message: { role: 'hookMessage', content: 'Hook text' } },
  ]);
  await fsp.writeFile(sourceFile, raw, 'utf8');
  const beforeBytes = await fsp.readFile(sourceFile);

  const forked = await createReadOnlySnapshotFork({
    targetFile: sourceFile,
    sessionDir,
    defaultCwd: workspace,
    listSessions: async () => [],
  });

  assert.deepEqual(await fsp.readFile(sourceFile), beforeBytes);
  const parsed = readSnapshotEntries(forked.file);
  assert.equal(parsed.header.version, 3);
  const messages = parsed.entries.filter(e => e.type === 'message');
  assert.equal(messages.length, 2);
  assert.equal(messages[1].message.role, 'custom');
  assert.equal(messages[1].parentId, messages[0].id);
});

test('whole-session fork walks back cleanly past unresolved toolUse, partial toolResults, compaction, and retry errors', async () => {
  // 1. Unresolved toolUse with 0 results -> lands on u1.
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Run tool'),
      assistant('a1', 'u1', [{ type: 'toolCall', id: 'c1', name: 'bash', arguments: {} }], { stopReason: 'toolUse' }),
    ]),
    'u1',
  );

  // 2. Partial tool batch (1 of 2 toolResults + trailing session_info) -> lands on u1.
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Two tools'),
      assistant('a1', 'u1', [
        { type: 'toolCall', id: 'c1', name: 'read', arguments: {} },
        { type: 'toolCall', id: 'c2', name: 'bash', arguments: {} },
      ], { stopReason: 'toolUse' }),
      toolResult('t1', 'a1', 'c1', 'done'),
      { type: 'session_info', id: 's1', parentId: 't1', timestamp: STAMP, name: 'Renamed live' },
    ]),
    'u1',
  );

  // 3. Multi-step tool chain: step 1 complete, step 2 in flight -> lands on t1 (keeps step 1).
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Multi-step'),
      assistant('a1', 'u1', [{ type: 'toolCall', id: 'c1', name: 'read', arguments: {} }], { stopReason: 'toolUse' }),
      toolResult('t1', 'a1', 'c1', 'step1 ok'),
      assistant('a2', 't1', [{ type: 'toolCall', id: 'c2', name: 'write', arguments: {} }], { stopReason: 'toolUse' }),
    ]),
    't1',
  );

  // 4. Running sync umeko-compaction -> walks back past running compaction, keeps prior settled compaction.
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Old'),
      { type: 'custom', id: 'c-start-1', parentId: 'u1', customType: 'umeko-compaction', timestamp: STAMP, data: { version: 2, eventId: 'e1', state: 'running' } },
      { type: 'compaction', id: 'cmp-1', parentId: 'c-start-1', timestamp: STAMP, summary: 'sum', firstKeptEntryId: 'u1', tokensBefore: 100 },
      { type: 'custom', id: 'c-end-1', parentId: 'cmp-1', customType: 'umeko-compaction', timestamp: STAMP, data: { version: 2, eventId: 'e1', state: 'success' } },
      user('u2', 'c-end-1', 'New'),
      { type: 'custom', id: 'c-start-2', parentId: 'u2', customType: 'umeko-compaction', timestamp: STAMP, data: { version: 2, eventId: 'e2', state: 'running' } },
    ]),
    'u2',
  );

  // 5. Trailing transient retryable error with context_edit omission -> walks back to u1.
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Retry me'),
      assistant('a-err', 'u1', [], { stopReason: 'error', errorMessage: '503 Service temporarily unavailable' }),
      { type: 'context_edit', id: 'ce1', parentId: 'a-err', timestamp: STAMP, targetId: 'a-err', replacement: null },
    ]),
    'u1',
  );

  // 6. Trailing gateway timeout + continuation custom messages -> walks back to u1.
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Gateway timeout'),
      assistant('a-err', 'u1', [], { stopReason: 'error', errorMessage: 'Timeout [Umeko:gateway_timeout]' }),
      { type: 'context_edit', id: 'ce1', parentId: 'a-err', timestamp: STAMP, targetId: 'a-err', replacement: null },
      { type: 'custom_message', id: 'cm1', parentId: 'ce1', timestamp: STAMP, customType: 'umeko-gateway-continue-context', content: 'ctx', display: false },
      { type: 'custom_message', id: 'cm2', parentId: 'cm1', timestamp: STAMP, customType: 'umeko-gateway-continue', content: 'continue', display: false },
    ]),
    'u1',
  );

  // 7. Non-retryable auth/quota error is preserved (not treated as transient retry).
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'No key'),
      assistant('a-auth', 'u1', [], { stopReason: 'error', errorMessage: '401 Unauthorized: invalid_api_key' }),
    ]),
    'a-auth',
  );

  // 8. Historical omitted retry followed by a completed reply keeps the completed reply.
  assert.equal(
    resolveCleanSnapshotLeaf([
      user('u1', null, 'Recovered'),
      assistant('a-err', 'u1', [], { stopReason: 'error', errorMessage: '503 Service unavailable' }),
      { type: 'context_edit', id: 'ce1', parentId: 'a-err', timestamp: STAMP, targetId: 'a-err', replacement: null },
      assistant('a-ok', 'ce1', [{ type: 'text', text: 'Recovered answer' }], { stopReason: 'stop' }),
    ]),
    'a-ok',
  );
});

test('branch creation preserves labels, rewrites compaction.firstKeptEntryId, copies only branch spills, and keeps source spills untouched', async t => {
  const { sessionDir, workspace } = await makeWorkspace(t);
  const sourceFile = join(sessionDir, 'with-spills.jsonl');

  const keptSpill = await saveSpill({ sessionFile: sourceFile, text: 'kept-branch-spill', ext: 'txt' });
  const trimmedSpill = await saveSpill({ sessionFile: sourceFile, text: 'partial-inflight-spill', ext: 'txt' });
  const activeUnrefSpill = await saveSpill({ sessionFile: sourceFile, text: 'live-unreferenced-spill', ext: 'txt' });
  assert.equal(keptSpill.ok && trimmedSpill.ok && activeUnrefSpill.ok, true);

  await fsp.writeFile(sourceFile, jsonl([
    header('src-spills', workspace),
    user('u1', null, 'Inspect data'),
    { type: 'label', id: 'lbl1', parentId: 'u1', timestamp: STAMP, targetId: 'u1', label: 'start' },
    assistant('a1', 'lbl1', [{ type: 'toolCall', id: 'c1', name: 'read', arguments: {} }], { stopReason: 'toolUse' }),
    toolResult('t1', 'a1', 'c1', '[archived]', keptSpill.spillId),
    { type: 'compaction', id: 'cmp1', parentId: 't1', timestamp: STAMP, summary: 'summary', firstKeptEntryId: 'lbl1', tokensBefore: 500 },
    assistant('a1-done', 'cmp1', [{ type: 'text', text: 'Done step 1' }]),
    user('u2', 'a1-done', 'Step 2 running'),
    assistant('a2', 'u2', [
      { type: 'toolCall', id: 'c2a', name: 'read', arguments: {} },
      { type: 'toolCall', id: 'c2b', name: 'bash', arguments: {} },
    ], { stopReason: 'toolUse' }),
    toolResult('t2a', 'a2', 'c2a', '[partial archived]', trimmedSpill.spillId),
    { type: 'session_info', id: 'si1', parentId: 't2a', timestamp: STAMP, name: 'Live Renamed Title' },
  ]), 'utf8');

  const beforeSource = await fsp.readFile(sourceFile);
  const forked = await createReadOnlySnapshotFork({
    targetFile: sourceFile,
    sessionDir,
    defaultCwd: workspace,
    listSessions: async () => [{ name: '(Fork1) Live Renamed Title' }],
  });

  // Source file & ALL 3 source spills must remain completely intact!
  assert.deepEqual(await fsp.readFile(sourceFile), beforeSource);
  assert.ok(spillPath(sourceFile, keptSpill.spillId));
  assert.ok(spillPath(sourceFile, trimmedSpill.spillId));
  assert.ok(spillPath(sourceFile, activeUnrefSpill.spillId));

  // Forked file walked back to u2, kept renamed title as (Fork2), rewrote firstKeptEntryId from lbl1 -> a1.
  assert.equal(forked.leafId, 'u2');
  assert.equal(forked.title, '(Fork2) Live Renamed Title');
  assert.deepEqual(forked.copiedSpills, [keptSpill.spillId]);

  const parsed = readSnapshotEntries(forked.file);
  const compaction = parsed.entries.find(e => e.type === 'compaction');
  assert.equal(compaction.firstKeptEntryId, 'a1');
  assert.equal(parsed.labelsById.get('u1'), 'start');
  assert.equal(parsed.byId.has('a2'), false);
  assert.equal(parsed.byId.has('t2a'), false);

  // Forked spills directory has ONLY keptSpill (not trimmedSpill or activeUnrefSpill).
  assert.equal(await fsp.readFile(spillPath(forked.file, keptSpill.spillId), 'utf8'), 'kept-branch-spill');
  assert.equal(spillPath(forked.file, trimmedSpill.spillId), undefined);
  assert.equal(spillPath(forked.file, activeUnrefSpill.spillId), undefined);
});

test('missing explicit entryId or missing branch spill fails cleanly with zero stray artifacts', async t => {
  const { sessionDir, workspace } = await makeWorkspace(t);
  const sourceFile = join(sessionDir, 'err-case.jsonl');
  const missingSpillId = 'sp_' + 'a'.repeat(32);
  await fsp.writeFile(sourceFile, jsonl([
    header('src-err', workspace),
    user('u1', null, 'Question'),
    toolResult('t1', 'u1', 'c1', '[missing]', missingSpillId),
  ]), 'utf8');

  await assert.rejects(
    createReadOnlySnapshotFork({ targetFile: sourceFile, sessionDir, defaultCwd: workspace, entryId: 'no-such-id' }),
    /Invalid entry ID/,
  );

  await assert.rejects(
    createReadOnlySnapshotFork({ targetFile: sourceFile, sessionDir, defaultCwd: workspace, entryId: 't1' }),
    /分支归档文件缺失/,
  );

  // Only the original sourceFile should exist in sessionDir (no leftover tmp or partial fork files).
  const remaining = fs.readdirSync(sessionDir);
  assert.deepEqual(remaining, ['err-case.jsonl']);
});

test('computeForkTitle strips repeated Fork prefixes, normalizes newlines, and increments cleanly', () => {
  assert.equal(computeForkTitle('My Chat', []), '(Fork1) My Chat');
  assert.equal(computeForkTitle('(Fork1) (Fork2) My Chat', [{ name: '(Fork1) My Chat' }, { name: '(Fork3) My Chat' }]), '(Fork4) My Chat');
  assert.equal(computeForkTitle('Line 1\nLine 2', [{ name: '(Fork1) Line 1 Line 2' }]), '(Fork2) Line 1 Line 2');
});
