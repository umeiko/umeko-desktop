import assert from 'node:assert/strict';
import test from 'node:test';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { existsSync, mkdtempSync, readFileSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const bridge = join(root, 'runtime/releases/coding-1.5.2/bridge.mjs');
const dummy = fileURLToPath(new URL('./database-dummy.mjs', import.meta.url));

async function launch(t, databaseEnabled, gateway = 'http://127.0.0.1:1/', options = {}, startupSwitches = []) {
  const fixtureRoot = mkdtempSync(join(tmpdir(), 'database-bridge-'));
  const work = join(fixtureRoot, 'work');
  const agentDir = join(work, 'agent');
  mkdirSync(agentDir, { recursive: true });
  const pidFile = join(work, 'dummy.pid');
  writeFileSync(join(agentDir, 'mcp.json'), JSON.stringify({ mcpServers: {
    database: { command: process.execPath, args: [dummy], env: { DATABASE_DUMMY_PID_FILE: join(work, 'user.pid') }, exposure: 'direct' },
    dummy: { command: process.execPath, args: [dummy], env: { DATABASE_DUMMY_PID_FILE: pidFile }, exposure: 'direct' },
  } }));
  const child = spawn(process.execPath, [bridge], { cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  const send = value => child.stdin.write(JSON.stringify(value) + '\n');
  const command = async (value, onEvent) => {
    send(value);
    const events = [];
    for (;;) {
      const next = await Promise.race([
        lines.next(),
        new Promise((_, reject) => setTimeout(() => reject(new Error(`bridge timeout ${stderr}`)), 20000).unref()),
      ]);
      assert.equal(next.done, false, stderr);
      const event = JSON.parse(next.value);
      events.push(event);
      await onEvent?.(event);
      if (event.type === 'done') return events;
    }
  };
  t.after(async () => {
    if (child.exitCode === null && !child.killed) { const exit = once(child, 'exit'); send({ type: 'shutdown' }); await exit; }
    rmSync(fixtureRoot, { recursive: true, force: true });
  });
  const init = { type: 'inspect', gateway, token: 'fixture',
    workspace: work, defaultCwd: work, agentDir, sessionDir: join(work, 'sessions'),
    models: [{ id: 'fake', contextWindow: 128000 }], model: 'fake', agent: {}, piCapabilities: {},
    databasePrivateRoot: join(fixtureRoot, 'data-private'), windowsSandbox: {}, databaseInstalled: true, databaseEnabled, skillsEnabled: false, ...options };
  const starting = command(init);
  for (const enabled of startupSwitches) send({ type: 'database_set_enabled', enabled });
  const initial = await starting;
  const ready = initial.find(event => event.type === 'ready');
  assert.ok(ready, JSON.stringify(initial));
  const sessionId = ready.session.id;
  const state = initial.find(event => event.type === 'state');
  return { child, command, send, state, sessionId, pidFile, work };
}

function databaseTools(state) { return state.resources.tools.filter(name => name.startsWith('mcp__umeko_database__')); }

async function toggleDatabase(t, fixture, enabled) {
  fixture.send({ type: 'database_set_enabled', enabled, sessionId: fixture.sessionId });
  // Pi discovers tools asynchronously after the server registry changes.
  let state;
  await t.waitFor(async () => {
    const events = await fixture.command({ type: 'inspect' });
    state = events.find(event => event.type === 'state');
    assert.equal(databaseTools(state).length, enabled ? 4 : 0);
  }, { interval: 50, timeout: 5000 });
  return state;
}

for (const [label, options] of [
  ['remote workspace', { remoteWorkspace: { environment: 'ssh', remotePath: '/srv/proj' } }],
  ['External Pi', { externalPi: true }],
]) {
  test(`real bridge excludes Database and ignores enable controls for ${label}`, async t => {
    const fixture = await launch(t, true, undefined, { ...options, databaseSkill: { enabled: true } });
    function assertExcluded(state) {
      assert.deepEqual(databaseTools(state), []);
      assert.ok(!state.resources.extensions.some(ext => ext.name === 'database-mcp' || ext.path.includes('database-mcp')));
      assert.ok(!state.resources.mcp.some(server => server.name === 'umeko_database'));
      assert.ok(!state.resources.skills.some(skill => skill.name === 'database'));
    }
    assertExcluded(fixture.state);
    fixture.send({ type: 'database_set_enabled', enabled: true, sessionId: fixture.sessionId });
    const events = await fixture.command({ type: 'inspect' });
    assertExcluded(events.find(event => event.type === 'state'));
  });
}

test('real bridge treats empty remote workspace metadata as local', async t => {
  const fixture = await launch(t, true, undefined, { remoteWorkspace: {} });
  assert.equal(databaseTools(fixture.state).length, 4);
  assert.ok(fixture.state.resources.skills.some(skill => skill.name === 'database'));
});

test('a switch without a session ID during Pi startup honors the last choice', async t => {
  const fixture = await launch(t, true, undefined, {}, [false, true, false]);
  assert.equal(databaseTools(fixture.state).length, 0);
  assert.ok(!fixture.state.resources.skills.some(skill => skill.name === 'database'));
  const enabled = await toggleDatabase(t, fixture, true);
  assert.ok(enabled.resources.skills.some(skill => skill.name === 'database'));
});

test('data analysis keeps main tools and updates Database Skill with the session switch', async t => {
  const fixture = await launch(t, true, undefined, {
    cowork: { fullTools: true, dataAnalysis: true, allowedTools: [], skillPaths: [], subagents: [] },
    coordinatorTools: ['read', 'write'],
  });
  function check(state, enabled) {
    assert.ok(state.resources.tools.includes('read'));
    assert.ok(state.resources.tools.includes('write'));
    assert.equal(databaseTools(state).length, enabled ? 4 : 0);
    assert.equal(state.resources.skills.filter(skill => skill.name === 'database').length, Number(enabled));
  }
  check(fixture.state, true);
  for (const enabled of [false, true]) {
    check(await toggleDatabase(t, fixture, enabled), enabled);
  }
});

test('real bridge registers Database and injects its skill with skill-manager disabled', async t => {
  const fixture = await launch(t, true);
  assert.equal(databaseTools(fixture.state).length, 4);
  assert.ok(fixture.state.resources.tools.some(name => name.startsWith('mcp__database__')));
  assert.equal(fixture.state.resources.skills.filter(skill => skill.name === 'database').length, 1);
});

test('real bridge starts Database off, toggles it on and off without disturbing dummy MCP', async t => {
  const fixture = await launch(t, false);
  assert.equal(databaseTools(fixture.state).length, 0);
  for (let attempt = 0; attempt < 50 && !existsSync(fixture.pidFile); attempt++) await new Promise(resolve => setTimeout(resolve, 50));
  assert.ok(existsSync(fixture.pidFile));
  const pid = readFileSync(fixture.pidFile, 'utf8');
  const enabled = await toggleDatabase(t, fixture, true);
  assert.equal(databaseTools(enabled).length, 4);
  assert.equal(enabled.resources.skills.filter(skill => skill.name === 'database').length, 1);
  const disabled = await toggleDatabase(t, fixture, false);
  assert.equal(databaseTools(disabled).length, 0);
  assert.equal(disabled.resources.skills.filter(skill => skill.name === 'database').length, 0);
  assert.equal(readFileSync(fixture.pidFile, 'utf8'), pid);
});

test('real bridge captures a long structured Database SQL trace during a fake model turn', async t => {
  let requests = 0;
  const server = createServer(async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw); requests++;
    const toolCall = requests === 1;
    const chunks = toolCall ? [
      { choices: [{ index: 0, delta: { role: 'assistant', tool_calls: [{ index: 0, id: 'db-call', type: 'function', function: { name: 'mcp__umeko_database__ask', arguments: '{"question":"long"}' } }] }, finish_reason: null }] },
      { choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] },
    ] : [
      { choices: [{ index: 0, delta: { role: 'assistant', content: 'done' }, finish_reason: null }] },
      { choices: [{ index: 0, delta: {}, finish_reason: 'stop', usage: { prompt_tokens: 10, completion_tokens: 1, total_tokens: 11 } }] },
    ];
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const chunk of chunks) res.write(`data: ${JSON.stringify({ id: 'fake', object: 'chat.completion.chunk', created: 1, model: body.model, ...chunk })}\n\n`);
    res.end('data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const gateway = `http://127.0.0.1:${server.address().port}/`;
  t.after(() => server.close());
  const fixture = await launch(t, true, gateway);
  const traces = [];
  const events = await fixture.command({ type: 'prompt', model: 'fake', text: 'query data' }, async event => {
    if (event.type === 'database_activate') {
      fixture.send({ type: 'database_activate_response', sessionId: fixture.sessionId, id: event.id,
        descriptor: { launcher: process.execPath, args: [fileURLToPath(new URL('./database-fixture.mjs', import.meta.url))], workspace: fixture.work, env: {} } });
    }
    if (event.type === 'database_trace') traces.push(event);
  });
  const end = traces.find(event => event.phase === 'end');
  assert.ok(end, JSON.stringify(events));
  assert.equal(end.result.answer, '42');
  assert.ok(end.result.sql.length > 16000);
  assert.ok(requests >= 2);
});

const ordinaryReason = '用户已将该附件设为普通附件，请直接使用普通文件工具处理，不要导入数据库。';
function assertOrdinaryBlock(events, toolName = 'mcp__umeko_database__add_data_file') {
  const blocked = events.find(event => event.type === 'tool' &&
    event.name === toolName && event.state === 'error');
  assert.ok(blocked?.result?.includes(ordinaryReason), JSON.stringify(blocked));
  assert.equal(events.some(event => event.type === 'database_activate'), false);
}

for (const [label, pathForTool] of [
  ['absolute', path => path],
  ['relative', () => 'ordinary.xlsx'],
  ['file URL', path => pathToFileURL(path).href],
  ['prefixed', () => '  @ ordinary.xlsx  '],
  ...(process.platform === 'win32' ? [['Windows case and separators', path => path.toUpperCase().replaceAll('\\', '/')]] : []),
  ['ordinary document', path => path],
  ['widget ordinary document', path => path],
  ['widget existing document', path => path],
  ['indexed document', () => '  @ ordinary.pdf  '],
  ['same name as indexed document', () => 'another/ordinary.pdf'],
  ['allowed', null],
]) {
test('real bridge spreadsheet import: ' + label, async t => {
  const widget = label.startsWith('widget ');
  const toolName = widget ? 'widget_database' : 'mcp__umeko_database__add_data_file';
  let requests = 0;
  let ordinaryPath;
  const server = createServer(async (req, res) => {
    let raw = ''; for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    const toolCall = requests++ === 0;
    const chunks = toolCall ? [
      { choices: [{ index: 0, delta: { role: 'assistant', tool_calls: [{ index: 0, id: 'ordinary-call', type: 'function',
        function: { name: toolName, arguments: JSON.stringify(widget ? {action: 'add', kind: 'document', path: ordinaryPath} : {path: ordinaryPath}) } }] }, finish_reason: null }] },
      { choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] },
    ] : [
      { choices: [{ index: 0, delta: { role: 'assistant', content: 'done' }, finish_reason: null }] },
      { choices: [{ index: 0, delta: {}, finish_reason: 'stop', usage: { prompt_tokens: 10, completion_tokens: 1, total_tokens: 11 } }] },
    ];
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    for (const chunk of chunks) res.write(`data: ${JSON.stringify({ id: 'fake', object: 'chat.completion.chunk', created: 1, model: body.model, ...chunk })}\n\n`);
    res.end('data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1'); await once(server, 'listening');
  const gateway = `http://127.0.0.1:${server.address().port}/`;
  t.after(() => server.close());
  const manifest = JSON.parse(readFileSync(join(root, 'umeko-plugins/database/manifest.json'), 'utf8'));
  const fixture = await launch(t, true, gateway, widget ? {
    boundWidgetTools: [{name: toolName, ...manifest.agent.methods.manage}],
  } : {});
  if (widget) assert.ok(fixture.state.resources.tools.includes(toolName));
  const indexed = label === 'indexed document' || label === 'widget existing document';
  const differentFolder = label === 'same name as indexed document';
  const ordinary = join(fixture.work, label.endsWith('document') ? 'ordinary.pdf' : 'ordinary.xlsx');
  writeFileSync(ordinary, 'fixture');
  ordinaryPath = pathForTool ? pathForTool(ordinary) : ordinary;
  const events = await fixture.command({ type: 'prompt', model: 'fake', text: 'import this file',
    databaseIndexedDocuments: indexed || differentFolder ? ['ordinary.pdf'] : [],
    databaseDocumentUsages: differentFolder ? { [ordinary]: 'turn_ref' } : widget && indexed ? { [ordinary]: 'existing' } : {},
    databaseOrdinaryFiles: pathForTool && !indexed ? [ordinary] : [] }, event => {
    if (event.type === 'database_activate') {
      fixture.send({ type: 'database_activate_response', sessionId: event.sessionId, id: event.id,
        descriptor: { launcher: process.execPath, args: [fileURLToPath(new URL('./database-fixture.mjs', import.meta.url))],
          workspace: fixture.work, env: {} } });
    }
  });
  if (indexed) {
    assert.ok(events.some(event => event.type === 'tool' && event.state === 'error' && event.result?.includes('ask')));
    assert.equal(events.some(event => event.type === 'database_activate'), false);
  } else if (pathForTool) assertOrdinaryBlock(events, toolName);
  else assert.ok(events.some(event => event.type === 'database_activate'), JSON.stringify(events));
});
}

async function startRunningDatabaseBridge(t) {
  const fixtureRoot = mkdtempSync(join(tmpdir(), 'database-running-'));
  const work = join(fixtureRoot, 'work');
  const agentDir = join(work, 'agent');
  mkdirSync(agentDir, { recursive: true });
  writeFileSync(join(agentDir, 'mcp.json'), JSON.stringify({ mcpServers: {} }));
  const ordinaryPath = join(work, 'ordinary.xlsx');
  const requests = [];
  let requestNumber = 0;
  const chunk = (model, delta, finish = null) =>
    `data: ${JSON.stringify({ id: 'running-db', object: 'chat.completion.chunk', created: 1, model,
      choices: [{ index: 0, delta, finish_reason: finish }] })}\n\n`;
  const server = createServer(async (req, res) => {
    let raw = ''; for await (const value of req) raw += value;
    const body = JSON.parse(raw);
    const number = ++requestNumber;
    requests.push({ body, res });
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    if (number === 1) {
      res.write(chunk(body.model, { role: 'assistant', content: 'working' }));
      return;
    }
    if (number === 2) {
      res.end(chunk(body.model, { role: 'assistant', tool_calls: [{ index: 0, id: 'ordinary-running',
        type: 'function', function: { name: 'mcp__umeko_database__add_data_file',
          arguments: JSON.stringify({ path: ordinaryPath }) } }] }, 'tool_calls') + 'data: [DONE]\n\n');
      return;
    }
    res.end(chunk(body.model, { role: 'assistant', content: 'done' }, 'stop') + 'data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const child = spawn(process.execPath, [bridge], { cwd: root, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const events = [];
  let stderr = '';
  child.stderr.on('data', value => { stderr += value; });
  const send = value => child.stdin.write(JSON.stringify(value) + '\n');
  const wait = async (predicate, label) => {
    const deadline = Date.now() + 30000;
    while (!predicate()) {
      if (child.exitCode !== null) throw new Error(`bridge exited while waiting for ${label}: ${stderr}`);
      if (Date.now() > deadline) throw new Error(`timed out waiting for ${label}: ${JSON.stringify(events.slice(-8))} ${stderr}`);
      await new Promise(resolve => setTimeout(resolve, 20));
    }
  };
  void (async () => {
    for (;;) {
      const next = await lines.next();
      if (next.done) return;
      const event = JSON.parse(next.value);
      events.push(event);
      if (event.type === 'database_activate') {
        send({ type: 'database_activate_response', sessionId: event.sessionId, id: event.id,
          descriptor: { launcher: process.execPath, args: [fileURLToPath(new URL('./database-fixture.mjs', import.meta.url))],
            workspace: work, env: {} } });
      }
    }
  })();
  send({ type: 'inspect', gateway: `http://127.0.0.1:${server.address().port}/`, token: 'fixture',
    workspace: work, defaultCwd: work, agentDir, sessionDir: join(work, 'sessions'),
    models: [{ id: 'fake', contextWindow: 128000 }], model: 'fake', agent: {},
    databasePrivateRoot: join(fixtureRoot, 'data-private'), windowsSandbox: {}, databaseInstalled: true, databaseEnabled: true, skillsEnabled: false });
  await wait(() => events.some(event => event.type === 'done' && event.action === 'inspect'), 'inspect done');
  const sessionId = events.find(event => event.type === 'ready').session.id;
  t.after(async () => {
    for (const item of requests) if (!item.res.writableEnded) item.res.destroy();
    if (child.exitCode === null) {
      send({ type: 'shutdown' });
      await once(child, 'exit');
    }
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    rmSync(fixtureRoot, { recursive: true, force: true });
  });
  return { send, wait, events, requests, sessionId, ordinaryPath };
}

test('real bridge blocks ordinary spreadsheet import on a running steer', async t => {
  const run = await startRunningDatabaseBridge(t);
  run.send({ type: 'prompt', model: 'fake', text: 'start a task' });
  await run.wait(() => run.requests.length === 1 && run.events.some(event => event.type === 'delta'), 'running prompt');
  run.send({ type: 'steer', model: 'fake', text: 'use ordinary file tools', messageId: 'steer-ordinary',
    databaseOrdinaryFiles: [run.ordinaryPath] });
  await run.wait(() => run.events.some(event => event.type === 'tool' &&
    event.name === 'mcp__umeko_database__add_data_file' && event.state === 'error'), 'blocked steer import');
  assertOrdinaryBlock(run.events);
  run.send({ type: 'abort' });
});

test('real bridge blocks ordinary spreadsheet import on a deferred running follow-up', async t => {
  const run = await startRunningDatabaseBridge(t);
  run.send({ type: 'prompt', model: 'fake', text: 'start a task' });
  await run.wait(() => run.requests.length === 1 && run.events.some(event => event.type === 'delta'), 'running prompt');
  run.send({ type: 'follow-up', model: 'fake', text: 'use ordinary file tools', messageId: 'follow-ordinary',
    databaseOrdinaryFiles: [run.ordinaryPath] });
  await run.wait(() => run.events.some(event => event.type === 'queue' &&
    event.items.some(item => item.databaseOrdinaryFiles?.length)), 'deferred follow-up');
  run.requests[0].res.end('data: ' + JSON.stringify({ id: 'running-db', object: 'chat.completion.chunk', created: 1,
    model: 'fake', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] }) + '\n\ndata: [DONE]\n\n');
  await run.wait(() => run.events.some(event => event.type === 'tool' &&
    event.name === 'mcp__umeko_database__add_data_file' && event.state === 'error'), 'blocked follow-up import');
  assertOrdinaryBlock(run.events);
  run.send({ type: 'abort' });
});
