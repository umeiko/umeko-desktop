import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import { createRequire } from 'node:module';
import { createToolPermissionExtension } from '../runtime/tool-permissions.mjs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { ARCHIVE_DETAILS_KEY } from '../runtime/session-archive-files.mjs';
import { execute, importSession } from '../runtime/session-files.mjs';
import { saveSpill } from '../runtime/session-archive-files.mjs';
import { SessionManager } from '../runtime/releases/coding-1.5.2/node_modules/@earendil-works/pi-coding-agent/dist/core/session-manager.js';
import { createSessionArchive, createArchiveExtension, isArchiveEnabled } from '../runtime/session-archive.mjs';

const stamp = '2026-12-23T00:00:00.000Z';

function sessionRow(value) {
  return JSON.stringify(value) + '\n';
}

function messageEntry(id, parentId, role, content, details) {
  return {
    type: 'message', id, parentId, timestamp: stamp,
    message: { role, content, ...(details === undefined ? {} : { details }) },
  };
}

function userEntry(id, parentId, text) {
  return messageEntry(id, parentId, 'user', text);
}

async function archiveFixture(t, { entries = [], config = {}, currentRun = {} } = {}) {
  const root = await fs.mkdtemp(join(tmpdir(), 'umeko-archive-service-'));
  t.after(() => fs.rm(root, { recursive: true, force: true }));
  const dataDir = join(root, 'data');
  const sessionFile = join(root, 'session.jsonl');
  await fs.mkdir(dataDir, { recursive: true });
  await fs.writeFile(sessionFile, sessionRow({
    type: 'session', version: 3, id: 'archive-service-fixture', timestamp: stamp, cwd: root,
  }));
  if (entries.length) await fs.appendFile(sessionFile, entries.map(sessionRow).join(''));
  // Use the real Pi manager. In particular, getEntries() must include calls
  // on inactive leaves for the quota and branch-isolation assertions below.
  const sessionManager = SessionManager.open(sessionFile);
  const session = {
    sessionManager,
    getContextUsage: () => ({ tokens: null }),
  };
  const effectiveConfig = { dataDir, ...config };
  return { root, dataDir, sessionFile, entries, sessionManager, session,
    config: effectiveConfig, currentRun };
}

function appendArchiveCall(sessionManager, toolName, result = {}) {
  const content = [{ type: 'text', text: JSON.stringify(result) }];
  return sessionManager.appendMessage({ role: 'toolResult', toolCallId: `archive-${Date.now()}-${Math.random()}`,
    toolName, content });
}

function makeService(f, { freshQuota = false, maxCalls } = {}) {
  return createSessionArchive({ config: f.config, sessionManager: f.sessionManager,
    getSession: () => f.session, getCurrentRun: () => f.currentRun,
    ...(freshQuota ? { freshQuota: true } : {}), ...(maxCalls ? { maxCalls } : {}) });
}

test('archive tools never expose PostToolUse feedback in search or expansion', async t => {
  const f = await archiveFixture(t);
  const entryId = f.sessionManager.appendMessage({
    role: 'toolResult', toolCallId: 'read-output', toolName: 'read', isError: false, timestamp: Date.now(),
    content: [
      { type: 'text', text: 'ordinaryOutput' },
      { type: 'text', text: 'privateFeedback', umekoHookFeedback: true },
      { type: 'text', text: 'remainingOutput' },
    ],
  });
  const service = makeService(f);
  const tools = new Map();
  const { Type } = createRequire(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url))('typebox');
  createArchiveExtension(service, Type).factory({ registerTool: tool => tools.set(tool.name, tool), on() {} });
  try {
    const grep = tools.get('session_archive_grep');
    const found = await grep.execute('search', { query: 'ordinaryOutput', scope: 'tool_outputs' });
    const hidden = await grep.execute('hidden', { query: 'privateFeedback' });
    const expanded = await tools.get('session_archive_expand').execute('expand', { fromEntryId: entryId });
    for (const reply of [found, hidden, expanded]) assert.equal(reply.structuredContent.ok, true);
    assert.equal(found.structuredContent.results[0].entryId, entryId);
    assert.deepEqual({
      hookInPreview: JSON.stringify([found, expanded]).includes('privateFeedback'),
      hookMatches: hidden.structuredContent.results.length,
      snippet: found.structuredContent.results[0].snippet,
      expanded: expanded.structuredContent.entries[0].text,
    }, {
      hookInPreview: false, hookMatches: 0,
      snippet: 'ordinaryOutput\nremainingOutput', expanded: 'ordinaryOutput\nremainingOutput',
    });
  } finally { await service.close(); }
});

test('archive service fixture enforces persistent-session availability', async t => {
  const f = await archiveFixture(t);
  assert.equal(isArchiveEnabled({ config: {}, session: f.session, currentRun: {} }), false);
  assert.equal(isArchiveEnabled({ config: f.config, session: f.session, currentRun: {} }), true);
  const service = makeService(f);
  assert.equal(typeof service?.close, 'function');
  await service.close();
});

function resultObject(result) {
  if (result && typeof result.ok === 'boolean') return result;
  const text = result?.content?.find(block => block?.type === 'text')?.text;
  if (typeof text === 'string') {
    try { return JSON.parse(text); } catch { /* retain original below */ }
  }
  return result;
}

async function successfulCall(service, manager, name = 'session_archive_grep') {
  const result = resultObject(name === 'session_archive_expand'
    ? await service.expand({})
    : await service.grep({ query: '__archive_fixture_missing__' }));
  appendArchiveCall(manager, name, result);
  return result;
}

test('availability policy blocks restricted modes and follows dynamic IM turns', async t => {
  const f = await archiveFixture(t);
  assert.equal(isArchiveEnabled({ config: f.config, session: f.session, currentRun: {} }), true);
  assert.equal(isArchiveEnabled({ config: { ...f.config, remoteWorkspace: true }, session: f.session, currentRun: {} }), true);
  for (const key of ['cowork', 'globalCoordinator', 'pluginSessionPolicy', 'isolatedContext',
    'sideWorker', 'safeMode', 'terminalOwned', 'externalPi', 'isSubagent']) {
    assert.equal(isArchiveEnabled({ config: { ...f.config, [key]: true }, session: f.session, currentRun: {} }), false, key);
  }
  for (const mode of [{minimal:true},{piCapabilities:{preset:'minimal'}},{agent:{safeMode:true}},
    {cowork:{fullTools:true}},{pluginSessionPolicy:{isolatedContext:true}},{imChannel:'telegram'}]) {
    assert.equal(isArchiveEnabled({config:{...f.config,...mode}, session:f.session}),false);
  }
  assert.equal(isArchiveEnabled({ config: { ...f.config, imChannel: true }, session: f.session, currentRun: {} }), false);
  assert.equal(isArchiveEnabled({ config: f.config, session: f.session, currentRun: { imExternal: true } }), false);
  const service = makeService(f);
  f.currentRun.imExternal = true;
  assert.equal(service.available(), false);
  f.currentRun.imExternal = false;
  assert.equal(service.available(), true);
  const disabled = makeService({ ...f, config: { ...f.config, safeMode: true } });
  const result = resultObject(await disabled.grep({ query: 'x' }));
  assert.equal(result.code, 'archive_unavailable');
  await disabled.close();
  await service.close();
});

test('six-call quota is shared across tools, navigateTree and bridge restart', async t => {
  const f = await archiveFixture(t, { entries: [userEntry('root', null, 'root')] });
  const service = makeService(f);
  for (let i = 0; i < 6; i++) {
    const result = await successfulCall(service, f.sessionManager);
    assert.equal(result.ok, true);
    assert.equal(result.remainingCalls, 5 - i);
  }
  f.sessionManager.branch('root');
  const navigated = resultObject(await service.expand({}));
  assert.equal(navigated.code, 'archive_quota_exhausted');
  assert.equal(navigated.remainingCalls, 0);
  await service.close();

  // Re-open the same JSONL with a new real SessionManager. The persisted
  // custom quota marker and tool-result entries must restore exhaustion.
  const reopenedManager = SessionManager.open(f.sessionFile);
  const reopened = makeService({ ...f, sessionManager: reopenedManager,
    session: { ...f.session, sessionManager: reopenedManager } });
  const afterRestart = resultObject(await reopened.grep({ query: 'x' }));
  assert.equal(afterRestart.code, 'archive_quota_exhausted');
  await reopened.close();
});

test('parallel archive calls reserve quota before asynchronous execution', async t => {
  const f = await archiveFixture(t, { entries: [userEntry('root', null, 'root')] });
  const service = makeService(f);
  for (let i = 0; i < 4; i++) await successfulCall(service, f.sessionManager);
  const results = await Promise.all(Array.from({ length: 4 }, () => service.grep({ query: 'parallel' })));
  const normalized = results.map(resultObject);
  assert.equal(normalized.filter(result => result.ok === true).length, 2);
  assert.equal(normalized.filter(result => result.code === 'archive_quota_exhausted').length, 2);
  for (const result of normalized) appendArchiveCall(f.sessionManager, 'session_archive_grep', result);
  await service.close();
});

test('fork receives a fresh quota while preserving parent history', async t => {
  const f = await archiveFixture(t, { entries: [userEntry('root', null, 'root')] });
  const parent = makeService(f);
  for (let i = 0; i < 6; i++) await successfulCall(parent, f.sessionManager);
  const childPath = f.sessionManager.createBranchedSession(f.sessionManager.getLeafId());
  assert.equal(typeof childPath, 'string');
  const childManager = SessionManager.open(childPath);
  const childFixture = { ...f, sessionFile: childPath, sessionManager: childManager,
    session: { ...f.session, sessionManager: childManager } };
  const child = makeService(childFixture, { freshQuota: true });
  const first = resultObject(await child.grep({ query: 'fork' }));
  assert.equal(first.ok, true);
  assert.equal(first.remainingCalls, 5);
  await child.close();
  await parent.close();
});

test('expand rejects spill handles from sibling branches', async t => {
  const f = await archiveFixture(t, { entries: [userEntry('root', null, 'root')] });
  const manager = f.sessionManager;
  f.config.remoteWorkspace = {environment:'ssh',remotePath:'/srv/project'};
  const rootId = 'root';
  const a = await saveSpill({ sessionFile: f.sessionFile, text: 'A sibling secret needle', ext: 'txt' });
  assert.equal(a.ok, true);
  const aEntryId = manager.appendMessage({ role: 'toolResult', toolCallId: 'a-call', toolName: 'fixture_tool',
    content: [{ type: 'text', text: '[archived A]' }], details: { [ARCHIVE_DETAILS_KEY]: { spillId: a.spillId, ext: 'txt' } } });
  manager.branch(rootId);
  const b = await saveSpill({ sessionFile: f.sessionFile, text: 'B active branch', ext: 'txt' });
  assert.equal(b.ok, true);
  manager.appendMessage({ role: 'toolResult', toolCallId: 'b-call', toolName: 'fixture_tool',
    content: [{ type: 'text', text: '[archived B]' }], details: { [ARCHIVE_DETAILS_KEY]: { spillId: b.spillId, ext: 'txt' } } });
  const service = makeService(f);
  const denied = resultObject(await service.expand({ spillId: a.spillId, maxTokens: 128 }));
  assert.equal(denied.code, 'not_in_branch');
  const allowed = resultObject(await service.expand({ spillId: b.spillId, maxTokens: 128 }));
  assert.equal(allowed.ok, true);
  assert.match(allowed.content, /active branch/);
  assert.equal(JSON.stringify(allowed).includes(f.root), false);
  assert.equal(resultObject(await service.expand({fromEntryId:aEntryId})).code, 'not_in_branch');
  await service.close();
});

test('ask mode accepts only the native archive tools and invalid queries spend quota', async t => {
  const f = await archiveFixture(t);
  const service = makeService(f, {maxCalls: 1});
  const tools = [], hooks = new Map();
  const {Type} = createRequire(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url))('typebox');
  const extension = createArchiveExtension(service, Type);
  extension.factory({registerTool: tool => tools.push(tool), on: (k,v) => hooks.set(k,v)});
  assert.equal(hooks.has('session_before_compact'), false);
  assert.equal(tools.length, 2);
  let handler, path = '<inline:umeko-session-archive>';
  createToolPermissionExtension({getPolicy: () => ({mode:'ask'})})({
    on(k,v) { if (k === 'tool_call') handler = v; },
    getAllTools: () => tools.map(tool => ({...tool, sourceInfo:{path}})),
  });
  assert.deepEqual(await handler({toolName:'SESSION_ARCHIVE_GREP',input:{}},{cwd:f.root}),
    {block:true,reason:'This archive tool is not registered by Umeko.'});
  const pending = await saveSpill({sessionFile:f.sessionFile, text:'pending', ext:'txt'});
  await hooks.get('session_before_switch')();
  const pendingFile = join(f.sessionFile + '.spills', pending.spillId + '.txt');
  assert.equal(await fs.readFile(pendingFile, 'utf8'), 'pending');
  for (const tool of tools) {
    assert.equal(tool.exposure, 'direct');
    assert.equal(tool.annotations.readOnlyHint, true);
    assert.equal(tool.annotations.destructiveHint, false);
    const call = () => handler({toolName:tool.name,input:{}},{cwd:f.root,hasUI:true,ui:{confirm:assert.fail}});
    path = '<inline:umeko-session-archive>';
    assert.equal(await call(), undefined);
    path = '/third-party/extension.js';
    assert.equal((await call()).block, true);
  }
  assert.equal((await successfulCall(service, f.sessionManager, 'session_archive_expand')).code, 'invalid_arguments');
  assert.equal(resultObject(await service.grep({query:'x'})).code, 'archive_quota_exhausted');
  await hooks.get('session_shutdown')({reason:'quit'});
  await assert.rejects(fs.access(pendingFile), {code:'ENOENT'});
});

test('clone and import keep Pi custom entries but get independent recall budgets', async t => {
  const f = await archiveFixture(t, {entries:[userEntry('root',null,'source')]});
  const original = makeService(f);
  await successfulCall(original, f.sessionManager);
  await original.close();
  const sessionDir = join(f.root,'pi','sessions');
  await fs.mkdir(sessionDir,{recursive:true});
  const imported = await importSession({source:f.sessionFile, sessionDir, cwd:f.root});
  for (const operation of ['import','clone']) {
    const target = operation === 'import' ? imported :
      (await execute({operation, profile:f.root, session:imported, cwd:f.root})).session;
    const sessionManager = SessionManager.open(target.file);
    assert.ok(sessionManager.getEntries().some(e=>e.customType==='umeko-archive-quota-base'));
    const service = makeService({...f,sessionManager,session:{sessionManager}});
    assert.equal((await successfulCall(service,sessionManager)).remainingCalls,5);
    await service.close();
  }
});

test('child loader drops the parent archive factory during resource reload', async t => {
  const f = await archiveFixture(t);
  const {DefaultResourceLoader,SettingsManager} = await import('../runtime/releases/coding-1.5.2/subagent-sdk.mjs');
  let inherited = false;
  const loader = new DefaultResourceLoader({cwd:f.root, agentDir:f.root,settingsManager:SettingsManager.inMemory(),
    noExtensions:true,noSkills:true,noThemes:true,noPromptTemplates:true,noContextFiles:true,
    extensionFactories:[{name:'umeko-session-archive',factory:()=>{ inherited=true; }}]});
  await loader.reload();
  assert.equal(inherited, false);
  assert.ok(!loader.getExtensions().extensions.some(ext=>ext.path==='<inline:umeko-session-archive>'));
});

test('hidden and archive results never resolve and schema failures do not consume quota', async t => {
  const f = await archiveFixture(t);
  const service = makeService(f);
  const manager = f.sessionManager;
  for (const toolName of ['session_archive_grep','session_archive_expand']) {
    const message = {role:'toolResult',toolCallId:toolName,toolName,content:'invalid',isError:true,details:{}};
    manager.appendMessage(message);
    assert.equal(service.resolveArchiveRef(message), undefined);
  }
  const message = {role:'toolResult',toolCallId:'r',toolName:'read',content:'visible'};
  const targetId = manager.appendMessage(message);
  assert.equal(service.resolveArchiveRef(message).entryId, targetId);
  manager.appendContextEdit(targetId, null);
  assert.equal(service.resolveArchiveRef(message), undefined);
  await service.close();
  const reopened = makeService(f);
  assert.equal(resultObject(await reopened.grep({query:'visible'})).remainingCalls, 5);
  await reopened.close();
});

test('native opt-out and individual archive opt-outs stop spilling', async t => {
  const {excludedSessionTools, ARCHIVE_TOOLS} = await import('../runtime/session-capabilities.mjs');
  for (const custom of [{plugins:{native:false}}, ...ARCHIVE_TOOLS.map(name=>({tools:{[name]:false}}))]) {
    const piCapabilities = {preset:'custom',custom};
    const f = await archiveFixture(t, {config:{piCapabilities}});
    if (custom.plugins) for (const name of ARCHIVE_TOOLS)
      assert.ok(excludedSessionTools(piCapabilities).includes(name));
    const service = makeService(f);
    assert.equal(service.available(), false);
    assert.equal(await service.onToolResult({toolName:'lookup',content:[{type:'text',text:'x'.repeat(20000)}]}), undefined);
    await service.close();
  }
});
