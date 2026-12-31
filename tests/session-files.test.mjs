import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs/promises';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { importSession, deleteSession, execute, listSessionMetadata } from '../runtime/session-files.mjs';

const stamp = '2026-11-12T12:00:00Z';
const header = { type: 'session', version: 3, id: 'source-id', timestamp: stamp, cwd: '/original/project' };
const entry = (id = 'a', parentId = null) => ({ type: 'message', id, parentId, timestamp: stamp,
  message: { role: 'user', content: 'Private conversation', timestamp: 1 } });
const encode = rows => rows.map(row => JSON.stringify(row)).join('\n') + '\n';
async function fixture(t) {
  const root = await fs.realpath(await fs.mkdtemp(join(tmpdir(), 'umeko-session-files-')));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const profile = join(root, 'profile'), sessionDir = join(profile, 'pi/sessions'), cwd = join(root, 'project');
  await fs.mkdir(sessionDir, { recursive: true }); await fs.mkdir(cwd);
  const source = join(root, 'backup.jsonl'); await fs.writeFile(source, encode([header, entry()]));
  return { root, profile, sessionDir, cwd, source };
}

test('Windows transfer retries a sharing violation but preserves an intervening write',
  { skip: process.platform !== 'win32' }, async t => {
    const { sessionDir, profile, cwd } = await fixture(t);
    const file = join(sessionDir, 'source.jsonl');
    await fs.writeFile(file, encode([header, entry()]));
    const input = { operation: 'move', profile, cwd, session: { id: header.id, file } };
    const rename = fs.rename;
    let attempts = 0, changed = false;
    t.mock.method(fs, 'rename', async (from, to) => {
      if (to !== file) return rename(from, to);
      if (attempts++ === 0) {
        if (changed) await fs.appendFile(file, encode([entry('b', 'a')]));
        throw Object.assign(new Error('sharing violation'), { code: 'EPERM' });
      }
      return rename(from, to);
    });
    await execute(input);
    assert.equal(attempts, 2);
    assert.equal(JSON.parse((await fs.readFile(file, 'utf8')).split('\n')[0]).cwd, cwd);
    attempts = 0;
    changed = true;
    await assert.rejects(execute(input), /会话文件在操作期间发生变化/);
    assert.equal(attempts, 1);
    assert.ok((await fs.readFile(file, 'utf8')).endsWith(encode([entry('b', 'a')])));
    assert.deepEqual(await fs.readdir(sessionDir), ['source.jsonl']);
  });

test('session metadata reuses unchanged files and preserves activity when a title changes', async t => {
  const { sessionDir } = await fixture(t);
  const first = join(sessionDir, 'first.jsonl'), empty = join(sessionDir, 'empty.jsonl');
  await fs.writeFile(first, encode([header, entry()]));
  await fs.writeFile(empty, encode([{ ...header, id: 'empty' }]));
  const list = async () => new Map((await listSessionMetadata(sessionDir)).entries.map(row => [row.session.id, row]));
  const initial = await list();
  assert.equal(initial.get('source-id').session.fileModifiedAt, 1);
  assert.equal(initial.get('source-id').session.title, 'Private conversation');
  assert.equal('fileModifiedAt' in initial.get('empty').session, false);
  await fs.appendFile(first, encode([{ type: 'session_info', name: 'New title' }]));
  const updated = await list();
  assert.equal(updated.get('empty'), initial.get('empty'));
  assert.equal(updated.get('source-id').session.title, 'New title');
  assert.equal(updated.get('source-id').session.fileModifiedAt, 1);
  await fs.unlink(empty);
  assert.deepEqual([...(await list()).keys()], ['source-id']);
});

test('import copies history into the requested project, preserves source and prevents ID collisions', async t => {
  const f = await fixture(t), original = await fs.readFile(f.source, 'utf8');
  const a = await importSession(f), b = await importSession(f);
  assert.notEqual(a.id, b.id); assert.notEqual(a.file, b.file);
  assert.equal(await fs.readFile(f.source, 'utf8'), original);
  for (const value of [a, b]) {
    const rows = (await fs.readFile(value.file, 'utf8')).trim().split('\n').map(JSON.parse);
    assert.equal(rows[0].id, value.id); assert.equal(rows[0].cwd, f.cwd);
    assert.equal(rows[1].message.content, entry().message.content);
    assert.equal(rows[1].id, 'a'); assert.equal(rows[1].parentId, null);
  }
});

test('import retains complete branches and self-referencing retain-none compaction', async t => {
  const f = await fixture(t);
  await fs.writeFile(f.source, encode([header, entry('a'), entry('b', 'a'), entry('c', 'a'),
    { type: 'compaction', id: 'd', parentId: 'c', timestamp: stamp, firstKeptEntryId: 'd', summary: 'Compacted', tokensBefore: 20 }]));
  const result = await importSession(f);
  const rows = (await fs.readFile(result.file, 'utf8')).trim().split('\n').map(JSON.parse);
  assert.equal(rows.length, 5); assert.equal(rows[3].parentId, 'a'); assert.equal(rows[4].firstKeptEntryId, 'd');
});

for (const [name, data] of [
  ['truncated last line', encode([header, entry()]) + '{"type":"message"'],
  ['non-session JSONL', encode([{ role: 'user', content: 'unwrapped data' }])],
  ['missing parent', encode([header, entry('a', 'missing')])],
  ['cycle', encode([header, entry('a', 'a')])],
  ['duplicate entry ID', encode([header, entry(), entry()])],
  ['missing compaction reference', encode([header, entry(), { type: 'compaction', id: 'b', parentId: 'a', timestamp: stamp, summary: 'x', firstKeptEntryId: 'gone' }])],
  ['unknown version', encode([{ ...header, version: 99 }, entry()])],
  ['invalid message shape', encode([header, { ...entry(), message: { role: 'assistant', content: 42 } }])],
  ['empty', ''],
  ['header only', encode([header])],
  ['invalid UTF-8', Buffer.concat([Buffer.from(encode([header, entry()])), Buffer.from([0xff])])],
]) test('invalid import publishes no session: ' + name, async t => {
  const f = await fixture(t); await fs.writeFile(f.source, data);
  await assert.rejects(importSession(f));
  assert.deepEqual(await fs.readdir(f.sessionDir), []);
  assert.deepEqual(await fs.readFile(f.source), Buffer.from(data));
});

test('legacy v1 imports migrate IDs without discarding history', async t => {
  const f = await fixture(t);
  const a = entry(), b = entry(); delete a.id; delete a.parentId; delete b.id; delete b.parentId;
  await fs.writeFile(f.source, encode([{ ...header, version: 1 }, a, b]));
  const result = await importSession(f), rows = (await fs.readFile(result.file, 'utf8')).trim().split('\n').map(JSON.parse);
  assert.equal(rows[0].version, 3); assert.equal(rows[1].parentId, null); assert.equal(rows[2].parentId, rows[1].id);
});

test('batch imports report bad files individually and leave no partial artifacts', async t => {
  const f = await fixture(t), bad = join(f.root, 'bad.jsonl'); await fs.writeFile(bad, '{');
  const result = await execute({ ...f, operation: 'import', sources: [f.source, bad] });
  assert.equal(result.sessions.length, 1); assert.equal(result.errors.length, 1); assert.equal(result.errors[0].name, 'bad.jsonl');
  assert.equal((await fs.readdir(f.sessionDir)).length, 1);
});

test('delete removes private sidecars, nested child sessions and derived indexes, preserves project files', async t => {
  const f = await fixture(t), session = await importSession(f), file = session.file;
  await fs.mkdir(file + '.images'); await fs.writeFile(join(file + '.images', 'private.png'), 'private');
  const childDir = join(file.slice(0, -6), 'tasks'); await fs.mkdir(childDir, { recursive: true });
  const child = join(childDir, 'child.jsonl'); await fs.writeFile(child, encode([header, entry()]));
  const index = join(f.profile, 'cache/chat-index'); await fs.mkdir(index, { recursive: true });
  for (const path of [file, child]) for (const suffix of ['.sqlite', '.sqlite-wal', '.sqlite-shm'])
    await fs.writeFile(join(index, createHash('sha256').update(path).digest('hex') + suffix), 'private');
  const h = value => createHash('sha256').update(value).digest('hex').slice(0, 32);
  const cache = join(f.profile, 'cache/conversation-search-v1', h(f.cwd)); await fs.mkdir(cache, { recursive: true });
  const key = h(session.id + '\0' + file); for (const suffix of ['.txt', '.json']) await fs.writeFile(join(cache, key + suffix), 'private');
  const projectFile = join(f.cwd, 'keep.txt'); await fs.writeFile(projectFile, 'source file');
  await deleteSession({ profile: f.profile, session });
  for (const path of [file, childDir, file + '.images']) await assert.rejects(fs.stat(path), { code: 'ENOENT' });
  assert.deepEqual(await fs.readdir(index), []); assert.deepEqual(await fs.readdir(cache), []);
  assert.equal(await fs.readFile(projectFile, 'utf8'), 'source file');
  assert.ok(await fs.stat(f.source));
});

test('project deletion discovers owned sessions missing from the UI index and preserves other projects', async t => {
  const f = await fixture(t), session = await importSession(f);
  const hidden = join(f.sessionDir, 'unindexed.jsonl'); await fs.writeFile(hidden, encode([{ ...header, cwd: f.cwd, id: 'unindexed' }, entry()]));
  const other = join(f.sessionDir, 'other.jsonl'); await fs.writeFile(other, encode([header, entry()]));
  const result = await execute({ operation: 'delete', profile: f.profile, workspace: f.cwd, sessions: [session] });
  assert.deepEqual(result.errors, []); assert.deepEqual(new Set(result.deleted.map(s => s.id)), new Set([session.id, 'unindexed']));
  assert.ok(await fs.stat(other)); await assert.rejects(fs.stat(hidden));
});

test('the session helper deletes chats and projects through a macOS bundle runtime link', async t => {
  const f = await fixture(t);
  const workspace = join(f.profile, 'workspace');
  const frameworks = join(f.root, 'Umeko.app', 'Contents', 'Frameworks');
  await fs.mkdir(workspace);
  await fs.mkdir(frameworks, { recursive: true });
  const runtime = join(frameworks, 'runtime');
  await fs.symlink(fileURLToPath(new URL('../runtime/', import.meta.url)), runtime, 'junction');

  const single = await importSession({ ...f, cwd: workspace });
  const project = await importSession({ ...f, cwd: workspace });
  const other = await importSession(f);
  const keep = join(workspace, 'keep.txt');
  await fs.writeFile(keep, 'project file');

  const run = input => JSON.parse(execFileSync(process.execPath, [join(runtime, 'session-files.mjs')], {
    input: JSON.stringify({ operation: 'delete', profile: f.profile, ...input }),
    encoding: 'utf8',
    timeout: 10000,
  }));
  for (const [input, session] of [
    [{ sessions: [single] }, single],
    [{ workspace, sessions: [] }, project],
  ]) {
    const result = run(input);
    assert.equal(result.ok, true);
    assert.deepEqual(result.errors, []);
    assert.deepEqual(result.deleted.map(row => row.id), [session.id]);
    await assert.rejects(fs.stat(session.file), { code: 'ENOENT' });
  }
  assert.equal(await fs.readFile(keep, 'utf8'), 'project file');
  assert.ok(await fs.stat(other.file));
});

test('deleting a Coworker removes unindexed chats only from that instance', async t => {
  const f = await fixture(t);
  const victim = join(f.profile, 'cowork/sessions/study');
  const sibling = join(f.profile, 'cowork/sessions/office');
  for (const directory of [victim, sibling]) {
    await fs.mkdir(directory, { recursive: true });
    await fs.writeFile(join(directory, 'unindexed.jsonl'), encode([{ ...header, cwd: f.cwd }, entry()]));
  }
  const result = await execute({ operation: 'delete', profile: f.profile, cowork: 'study', sessions: [] });
  assert.deepEqual(result.errors, []);
  assert.deepEqual(result.deleted.map(row => row.id), [header.id]);
  await assert.rejects(fs.stat(join(victim, 'unindexed.jsonl')), { code: 'ENOENT' });
  assert.ok(await fs.stat(join(sibling, 'unindexed.jsonl')));
});

test('deleting a missing transcript remains retryable and rejects external and prefix-alias paths', async t => {
  const f = await fixture(t);
  await deleteSession({ profile: f.profile, session: { id: 'missing', file: join(f.sessionDir, 'missing.jsonl') } });
  for (const file of [f.source, join(f.profile, 'pi/sessions-other/source.jsonl')])
    await assert.rejects(deleteSession({ profile: f.profile, session: { id: 'external', file } }));
  assert.ok(await fs.stat(f.source));
});

test('sidecar links are removed without following their targets; linked parent directories are rejected', async t => {
  const f = await fixture(t), session = await importSession(f);
  const outside = join(f.root, 'external'); await fs.mkdir(outside); await fs.writeFile(join(outside, 'keep'), 'keep');
  try { await fs.symlink(outside, session.file + '.images', 'dir'); }
  catch (error) { if (['EPERM', 'EACCES'].includes(error.code)) { t.skip('Symlink privilege unavailable'); return; } throw error; }
  await deleteSession({ profile: f.profile, session }); assert.equal(await fs.readFile(join(outside, 'keep'), 'utf8'), 'keep');
  const alias = join(f.sessionDir, 'alias'); await fs.symlink(outside, alias, 'dir');
  await assert.rejects(deleteSession({ profile: f.profile, session: { id: 'alias', file: join(alias, 'keep.jsonl') } }));
});

test('linked cache directories cannot redirect erasure outside the profile', async t => {
  const f = await fixture(t), session = await importSession(f);
  const outside = join(f.root, 'outside'); await fs.mkdir(outside);
  try { await fs.symlink(outside, join(f.profile, 'cache'), 'dir'); }
  catch (error) { if (['EPERM', 'EACCES'].includes(error.code)) { t.skip('Symlink privilege unavailable'); return; } throw error; }
  await assert.rejects(deleteSession({ profile: f.profile, session }));
  assert.ok(await fs.stat(session.file));
});


test('duplicate native IDs never discard the failed catalog entry', async t => {
  const f = await fixture(t), good = await importSession(f);
  const external = { ...good, file: f.source };
  const result = await execute({ ...f, operation: 'delete', sessions: [external, good] });
  assert.equal(result.deleted.length, 0); assert.equal(result.errors.length, 1);
  assert.equal(result.errors[0].id, good.id); assert.equal(await fs.readFile(f.source, 'utf8'), encode([header, entry()]));
});

test('deleting retired history only removes its owned display snapshot', async t => {
  const f = await fixture(t), home = join(f.profile, 'dsh/profiles/dsh-a');
  const file = join(f.profile, 'dsh/transcripts/dsh-a.json');
  await fs.mkdir(home, { recursive: true }); await fs.mkdir(join(f.profile, 'dsh/transcripts'));
  await fs.writeFile(join(home, 'private.json'), '{}'); await fs.writeFile(file, '{}');
  const session = { id: 'dsh-a', backend: 'dsh', dshHome: home, file: f.source };
  const source = await fs.readFile(f.source);
  await deleteSession({ ...f, session });
  await assert.rejects(fs.stat(file), { code: 'ENOENT' });
  assert.equal(await fs.readFile(join(home, 'private.json'), 'utf8'), '{}');
  assert.deepEqual(await fs.readFile(f.source), source);
  await assert.rejects(deleteSession({ ...f, session: { ...session, id: '../outside' } }), /会话编号无效/);
});

test('context edits must contain valid replacement content', async t => {
  const f = await fixture(t);
  await fs.writeFile(f.source, encode([header, entry(), { type: 'context_edit', id: 'edit', parentId: 'a', targetId: 'a', timestamp: stamp, replacement: { content: 42 } }]));
  await assert.rejects(importSession(f), /上下文编辑/); assert.deepEqual(await fs.readdir(f.sessionDir), []);
});


test('delete also purges migrated plaintext history backups and preserves other chats', async t => {
  const f = await fixture(t), session = await importSession(f), legacy = join(f.profile, 'sessions-legacy.json');
  await fs.writeFile(legacy, JSON.stringify([{ id: session.id, history: ['private'] }, { id: 'keep', history: ['kept'] }]));
  const result = await execute({ ...f, operation: 'delete', sessions: [session] });
  assert.equal(result.deleted.length, 1); assert.deepEqual(JSON.parse(await fs.readFile(legacy, 'utf8')), [{ id: 'keep', history: ['kept'] }]);
});
