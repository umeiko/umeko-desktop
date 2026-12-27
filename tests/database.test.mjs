import assert from 'node:assert/strict';
import test from 'node:test';
import { LazyDatabaseMcpTransport, DATABASE_SERVER_NAME, DATABASE_TOOLS, DATABASE_TOOLS_V030, DATABASE_TOOLS_V040 } from '../runtime/database-mcp.mjs';
import { McpConnectionPool } from '../runtime/mcp-connection-pool.mjs';
import { McpClient } from '../runtime/node_modules/@earendil-works/pi-mcp/dist/client.js';
import { McpServerConnection, createDefaultTransport } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/runtime.js';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import process from 'node:process';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import * as Pi from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/index.js';
import { sessionSkillOptions } from '../runtime/skills.mjs';

const fixture = fileURLToPath(new URL('./database-fixture.mjs', import.meta.url));
const dummyFixture = fileURLToPath(new URL('./fixtures/mcp-lease-server.mjs', import.meta.url));

test('Database transport starts without a child process and advertises the four tools', async () => {
  const events = [];
  const transport = new LazyDatabaseMcpTransport({ emit: event => events.push(event) });
  transport.onMessage(event => events.push(event));
  await transport.start();
  await transport.send({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18' } });
  await transport.send({ jsonrpc: '2.0', id: 2, method: 'tools/list' });
  assert.equal(events.some(event => event.type === 'database_activate'), false);
  assert.equal(events.find(event => event.id === 1).result.serverInfo.name, DATABASE_SERVER_NAME);
  assert.deepEqual(events.find(event => event.id === 2).result.tools.map(tool => tool.name), DATABASE_TOOLS.map(tool => tool.name));
  assert.deepEqual(events.find(event => event.id === 2).result.tools, DATABASE_TOOLS_V030);
  assert.equal(DATABASE_TOOLS_V030[1].outputSchema.$defs.Versions.properties.bridge.const, '0.3.0');
  assert.equal(Object.keys(DATABASE_TOOLS_V030[3].inputSchema.properties).length, 4);
  await transport.close();
});

test('Cold multisource capability selects the v4 list without activating a daemon', async () => {
  const events = [];
  const transport = new LazyDatabaseMcpTransport({ supportsMultisourceAsk: true, emit: event => events.push(event) });
  transport.onMessage(event => events.push(event));
  await transport.start();
  await transport.send({ jsonrpc: '2.0', id: 1, method: 'tools/list' });
  assert.deepEqual(events.map(event => event.result.tools), [DATABASE_TOOLS_V040]);
  await transport.close();
});

async function assertSchemaParity(executable) {
  const home = mkdtempSync(join(tmpdir(), `rubik-schema-`));
  const child = spawn(executable, [], { windowsHide: true, stdio: ['pipe', 'pipe', 'ignore'], env: {
    ...process.env, RUBIK_SHARED_MODE: '1', RUBIK_LAZY_DAEMON: '1', RUBIK_SESSION_TOKEN: 'schema-fixture-token-123456',
    RUBIK_HOME: home, RUBIK_HB_HOME: join(home, 'h'), RUBIK_WEIGHTS: join(home, 'weights'),
  } });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  const request = async (message) => {
    child.stdin.write(JSON.stringify(message) + '\n');
    const next = await lines.next();
    if (next.done) throw new Error(`Rubik ${executable} closed during ${message.method}`);
    return JSON.parse(next.value);
  };
  try {
    const initialized = await request({ jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-03-26', capabilities: {}, clientInfo: { name: 'test', version: '1' } } });
    const version = initialized.result.serverInfo.version;
    const expectedTools = new Map([['0.3.0', DATABASE_TOOLS_V030], ['0.4.0', DATABASE_TOOLS_V040]]).get(version);
    assert.ok(expectedTools, 'Unsupported Rubik schema version: ' + version);
    const listed = await request({ jsonrpc: '2.0', id: 2, method: 'tools/list', params: {} });
    assert.deepEqual(listed.result.tools, expectedTools);
  } finally {
    child.stdin.end();
    await new Promise(resolve => child.once('exit', resolve));
    rmSync(home, { recursive: true, force: true });
  }
}

test('Database schemas match the promoted Rubik v0.3.0 and v0.4.0 stdio handshakes', {
  skip: !process.env.RUBIK_V030_EXE && !process.env.RUBIK_V040_EXE,
}, async () => {
  if (process.env.RUBIK_V030_EXE) await assertSchemaParity(process.env.RUBIK_V030_EXE);
  if (process.env.RUBIK_V040_EXE) await assertSchemaParity(process.env.RUBIK_V040_EXE);
});

test('Database pool entries are isolated even with identical workspace configuration', async () => {
  const pool = new McpConnectionPool();
  const entry = { name: DATABASE_SERVER_NAME, source: '<inline:database>', config: { command: '' } };
  const created = [];
  const create = options => { const row = { options, async close() {}, getClient: async () => ({}) }; created.push(row); return row; };
  const first = pool.acquire({ entry, cwd: process.cwd(), sessionId: 'one' }, create);
  const second = pool.acquire({ entry, cwd: process.cwd(), sessionId: 'two' }, create);
  assert.equal(created.length, 2);
  await first.close(); await second.close();
});

test('Database activation cancellation emits rollback and does not create a child', async () => {
  const events = [];
  const transport = new LazyDatabaseMcpTransport({ emit: event => events.push(event) });
  await transport.start();
  const pending = transport.send({ jsonrpc: '2.0', id: 17, method: 'tools/call', params: { name: 'ask', arguments: { question: 'x' } } });
  const activation = events.find(event => event.type === 'database_activate');
  assert.ok(activation);
  await transport.send({ jsonrpc: '2.0', method: 'notifications/cancelled', params: { requestId: 17 } });
  await assert.rejects(pending, /cancelled/i);
  assert.equal(events.at(-1).type, 'database_rollback');
  await transport.close();
});

test('Database materializes once and swallows the inner initialize response', async () => {
  const sent = [];
  let onMessage;
  const child = {
    onMessage(fn) { onMessage = fn; return () => {}; },
    onError() { return () => {}; },
    onClose() { return () => {}; },
    async start() {},
    async send(message) {
      sent.push(message);
      if (message.method === 'initialize') onMessage({ jsonrpc: '2.0', id: message.id, result: { protocolVersion: '2025-06-18' } });
      if (message.method === 'tools/call') onMessage({ jsonrpc: '2.0', id: message.id, result: { structuredContent: { answer: 'ok' } } });
    },
    async close() {},
  };
  const output = [];
  const transport = new LazyDatabaseMcpTransport({
    createChild: () => child,
    activate: async () => ({ launcher: 'fake', engine: 'fake' }),
    emit: event => output.push(event),
  });
  transport.onMessage(event => output.push(event));
  await transport.start();
  await transport.send({ jsonrpc: '2.0', id: 9, method: 'tools/call', params: { name: 'ask', arguments: { question: 'x' } } });
  assert.deepEqual(output.find(event => event.id === 9).result.structuredContent, { answer: 'ok' });
  assert.equal(sent.filter(message => message.method === 'initialize').length, 1);
  assert.equal(output.some(event => event.id < 0), false);
  await transport.close();
});

test('real MCP client wakes the fake Rubik server and preserves an untruncated SQL trace', async () => {
  const events = [];
  const transport = new LazyDatabaseMcpTransport({
    emit: event => events.push(event),
    activate: async () => ({ launcher: process.execPath, args: [fixture], workspace: dirname(fixture), env: {} }),
  });
  const client = new McpClient({ name: 'database-test', version: '1', requestTimeoutMs: 10000 });
  await client.connect(transport);
  assert.equal(transport.pid, undefined);
  const tools = await client.listTools();
  assert.deepEqual(tools.map(tool => tool.name), DATABASE_TOOLS.map(tool => tool.name));
  const result = await client.callTool('ask', { question: 'long query' });
  assert.equal(typeof result.structuredContent.sql, 'string');
  assert.ok(result.structuredContent.sql.length > 16000);
  assert.ok(transport.pid > 0);
  await client.close();
  assert.equal(events.length, 0);
});

test('Database skill survives skillsEnabled=false and disappears on the live toggle', async () => {
  const cwd = dirname(fixture), agentDir = join(cwd, '.database-skill-agent');
  const settings = Pi.SettingsManager.inMemory({});
  const base = { cwd, agentDir, agent: {}, skillsEnabled: false };
  const enabled = await sessionSkillOptions(Pi, { ...base, databaseSkill: { enabled: true } }, settings);
  const loader = new Pi.DefaultResourceLoader({ cwd, agentDir, settingsManager: settings,
    noExtensions: true, noContextFiles: true, noPromptTemplates: true, noThemes: true, ...enabled });
  await loader.reload();
  assert.ok(loader.getSkills().skills.some(skill => skill.name === 'database'));
  const disabled = await sessionSkillOptions(Pi, { ...base, databaseSkill: { enabled: false } }, settings);
  const filtered = new Pi.DefaultResourceLoader({ cwd, agentDir, settingsManager: settings,
    noExtensions: true, noContextFiles: true, noPromptTemplates: true, noThemes: true, ...disabled });
  await filtered.reload();
  assert.equal(filtered.getSkills().skills.some(skill => skill.name === 'database'), false);
});

test('Database toggle does not restart a concurrently connected dummy MCP server', async () => {
  const pool = new McpConnectionPool();
  const entry = { name: 'dummy', source: '<test>', config: { command: process.execPath, args: [dummyFixture], exposure: 'direct' } };
  const lease = pool.acquire({ entry, cwd: dirname(dummyFixture), sessionId: 'database-toggle-test', createTransport: createDefaultTransport }, values => new McpServerConnection(values));
  const first = JSON.parse((await lease.callTool('identify', {})).content[0].text);
  const database = new LazyDatabaseMcpTransport({ emit: () => {} });
  await database.start();
  database.handleControl({ type: 'database_set_enabled', enabled: false });
  database.handleControl({ type: 'database_set_enabled', enabled: true });
  const second = JSON.parse((await lease.callTool('identify', {})).content[0].text);
  assert.equal(second.pid, first.pid);
  await database.close();
  await lease.close();
});
