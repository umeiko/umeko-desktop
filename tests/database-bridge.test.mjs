import assert from 'node:assert/strict';
import test from 'node:test';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { createInterface } from 'node:readline';
import { existsSync, mkdtempSync, readFileSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const bridge = join(root, 'runtime/releases/coding-1.5.2/bridge.mjs');
const dummy = fileURLToPath(new URL('./database-dummy.mjs', import.meta.url));

async function launch(t, databaseEnabled, gateway = 'http://127.0.0.1:1/', options = {}) {
  const work = mkdtempSync(join(tmpdir(), 'database-bridge-'));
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
    rmSync(work, { recursive: true, force: true });
  });
  const init = { type: 'inspect', gateway, token: 'fixture',
    workspace: work, defaultCwd: work, agentDir, sessionDir: join(work, 'sessions'),
    models: [{ id: 'fake', contextWindow: 128000 }], model: 'fake', agent: {}, piCapabilities: {},
    windowsSandbox: {}, databaseInstalled: true, databaseEnabled, skillsEnabled: false, ...options };
  const initial = await command(init);
  const ready = initial.find(event => event.type === 'ready');
  assert.ok(ready, JSON.stringify(initial));
  const sessionId = ready.session.id;
  const state = initial.find(event => event.type === 'state');
  return { child, command, send, state, sessionId, pidFile, work };
}

function databaseTools(state) { return state.resources.tools.filter(name => name.startsWith('mcp__umeko_database__')); }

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
  fixture.send({ type: 'database_set_enabled', enabled: true, sessionId: fixture.sessionId });
  await new Promise(resolve => setTimeout(resolve, 200));
  const enabled = (await fixture.command({ type: 'inspect' })).find(event => event.type === 'state');
  assert.equal(databaseTools(enabled).length, 4);
  assert.equal(enabled.resources.skills.filter(skill => skill.name === 'database').length, 1);
  fixture.send({ type: 'database_set_enabled', enabled: false, sessionId: fixture.sessionId });
  await new Promise(resolve => setTimeout(resolve, 200));
  const disabled = (await fixture.command({ type: 'inspect' })).find(event => event.type === 'state');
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
