import assert from 'node:assert/strict';
import test from 'node:test';
import { dirname, resolve } from 'node:path';
import { setTimeout } from 'node:timers/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { McpConnectionPool, mcpEntriesForTools } from '../runtime/mcp-connection-pool.mjs';
import { McpServerConnection, createDefaultTransport } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/runtime.js';
import { createMcpResourceToolDefinitions } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/resources.js';

const script = fileURLToPath(new URL('./fixtures/mcp-lease-server.mjs', import.meta.url));
const workspace = dirname(script);
const unwrap = result => JSON.parse(result.content[0].text);

function fixture(t) {
  const pool = new McpConnectionPool();
  const entry = { name: 'fixture', source: '/profiles/global/mcp.json', config: { command: process.execPath, args: [script] } };
  return (options = {}) => {
    const lease = pool.acquire({ entry, cwd: workspace, createTransport: createDefaultTransport, ...options },
      values => new McpServerConnection(values));
    t.after(() => lease.close());
    return lease;
  };
}

test('MCP children share a real stdio process and outlive the parent lease', async t => {
  const acquire = fixture(t);
  const parent = acquire();
  const first = await parent.callTool('identify', {}).then(unwrap);
  const offered = [];
  const child = acquire({ onTools: lease => offered.push(lease.tools.map(tool => tool.name)) });
  await child.getClient();
  assert.deepEqual(offered, [['identify', 'hold', 'state', 'complete', 'roots']]);
  assert.deepEqual(await child.callTool('identify', {}).then(unwrap), first);
  assert.deepEqual(await child.allResources(), [{ uri: 'fixture://one', name: 'one' }]);
  await parent.close();
  assert.deepEqual(await child.callTool('identify', {}).then(unwrap), first);
  await child.close();
  assert.throws(() => process.kill(first.pid, 0), { code: 'ESRCH' });
});

test('MCP shared clients cancel only the initiating child request', async t => {
  const acquire = fixture(t);
  const first = acquire();
  const second = acquire();
  const firstResult = first.callTool('hold', { token: 'first' });
  const firstCancelled = assert.rejects(firstResult);
  const secondResult = second.callTool('hold', { token: 'second' });
  async function waitFor(token, state) {
    for (let attempt = 0; attempt < 60; attempt++) {
      if (await second.callTool('state', { token }).then(unwrap) === state) return;
      await setTimeout(10);
    }
    assert.fail(`MCP request ${token} did not enter state ${state}`);
  }
  await Promise.all([waitFor('first', 'waiting'), waitFor('second', 'waiting')]);
  await first.close();
  await firstCancelled;
  await waitFor('first', 'cancelled');
  await waitFor('second', 'waiting');
  await second.callTool('complete', { token: 'second' });
  assert.equal(await secondResult.then(unwrap), 'complete');
});

test('MCP cwd and private config partition connections and roots', async t => {
  const acquire = fixture(t);
  const global = acquire();
  const own = acquire({ cwd: resolve(workspace, '..') });
  const privateLease = acquire({ entry: { ...global.entry, source: '/profiles/private/mcp.json' } });
  const identities = await Promise.all([global, own, privateLease].map(lease => lease.callTool('identify', {}).then(unwrap)));
  assert.equal(new Set(identities.map(result => result.pid)).size, 3);
  const fromChild = await own.callTool('roots', {}).then(unwrap);
  assert.notEqual(fromChild.cwd, identities[0].cwd);
  assert.equal(fromChild.roots[0].uri, pathToFileURL(fromChild.cwd).href);
});

test('MCP child resource tools only reach allowlisted servers', async t => {
  const acquire = fixture(t);
  const allowed = acquire();
  const other = { ...allowed.entry, name: 'other' };
  const loaded = { servers: [allowed.entry, other] };
  const names = ['mcp__fixture__identify', 'list_mcp_resources', 'read_mcp_resource'];
  const selected = mcpEntriesForTools(loaded, names);
  assert.deepEqual(selected.map(entry => entry.name), ['fixture']);
  assert.deepEqual(mcpEntriesForTools(loaded, ['list_mcp_resources']), []);
  const child = acquire({ entry: selected[0] });
  await child.getClient();
  const tools = createMcpResourceToolDefinitions({ exposure: 'direct', servers: () => [child] });
  const list = tools.find(definition => definition.name === 'list_mcp_resources');
  const listed = await list.execute('list', {});
  assert.deepEqual(listed.structuredContent, { resources: [{ server: 'fixture', uri: 'fixture://one', name: 'one' }] });
  await assert.rejects(list.execute('list-other', { server: 'other' }), /MCP server "other" has no resources/);
  const read = tools.find(definition => definition.name === 'read_mcp_resource');
  await assert.rejects(read.execute('read-other', { server: 'other', uri: 'fixture://one' }), /MCP server "other" has no resources/);
});
