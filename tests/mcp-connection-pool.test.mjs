import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { setTimeout } from 'node:timers/promises';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { McpConnectionPool, loadMcpForContext, mcpEntriesForTools, withMcpToolAllowlist } from '../runtime/mcp-connection-pool.mjs';
import { ProjectTrustStore } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/core/trust-manager.js';
import { loadMcpConfig } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/config.js';
import { McpServerConnection, createDefaultTransport } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/runtime.js';
import { createMcpResourceToolDefinitions } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/resources.js';
import { createMcpToolDefinition } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/tools.js';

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
  assert.deepEqual(offered, [['identify', 'identify_peer', 'hold', 'state', 'complete', 'roots']]);
  assert.deepEqual(await child.callTool('identify', {}).then(unwrap), first);
  assert.deepEqual(await child.allResources(), [{ uri: 'fixture://one', name: 'one' }]);
  await parent.close();
  assert.deepEqual(await child.callTool('identify', {}).then(unwrap), first);
  await child.close();
  assert.throws(() => process.kill(first.pid, 0), { code: 'ESRCH' });
});

test('disposing a native Pi session releases only its MCP leases', { timeout: 10000 }, async t => {
  const runtime = new URL('../runtime/releases/coding-1.5.2/', import.meta.url);
  const pi = await import(new URL('node_modules/@earendil-works/pi-coding-agent/dist/index.js', runtime));
  const { AuthStorage } = await import(new URL('node_modules/@earendil-works/pi-coding-agent/dist/core/auth-storage.js', runtime));
  const { registerSessionResourceCleanup } = await import(new URL('node_modules/@earendil-works/pi-ai/dist/index.js', runtime));
  const transport = await import(new URL('node_modules/@earendil-works/pi-coding-agent/dist/extensions/mcp/runtime.js', runtime));
  const { createWindowsSandboxMcp } = await import(new URL('windows-sandbox-mcp.mjs', runtime));
  const agentDir = await mkdtemp(join(tmpdir(), 'mcp-dispose-'));
  t.after(() => rm(agentDir, { recursive: true, force: true }));
  const modelRuntime = await pi.ModelRuntime.create({
    credentials: AuthStorage.inMemory(), modelsPath: null, allowModelNetwork: false, refreshOnCreate: false,
  });
  t.after(() => modelRuntime.dispose?.());
  const entry = { name: 'fixture', config: { command: process.execPath, args: [script], exposure: 'direct' } };
  const acquired = [];
  const adapter = createWindowsSandboxMcp({
    createExtension: options => pi.createMcpExtension({
      ...options, acquireConnection(...args) {
        const lease = options.acquireConnection(...args);
        acquired.push(lease);
        t.after(() => lease.close());
        return lease;
      },
    }),
    createTransport: transport.createDefaultTransport,
    loadConfig: () => ({ servers: [entry], errors: [], projectTrusted: true }),
    registerCleanup: callback => t.after(registerSessionResourceCleanup(callback)),
    // The session lifetime is independent of the Windows sandbox transport.
    platform: 'linux',
  });
  const settingsManager = pi.SettingsManager.inMemory({ cacheWarming: 'off' });
  const tool = 'mcp__fixture__identify';
  async function launch() {
    const index = acquired.length;
    const loader = new pi.DefaultResourceLoader({
      cwd: workspace, agentDir, settingsManager, noExtensions: true, noSkills: true, noContextFiles: true,
      extensionFactories: [{ name: 'cowork-child-mcp', hidden: true, replaceable: false,
        factory: extension => adapter.extension(withMcpToolAllowlist(extension, new Set([tool]))) }],
    });
    await loader.reload();
    const { session } = await pi.createAgentSession({
      cwd: workspace, agentDir, modelRuntime, settingsManager, resourceLoader: loader,
      sessionManager: pi.SessionManager.inMemory(workspace), tools: [tool],
    });
    t.after(() => session.dispose());
    await session.bindExtensions({});
    for (let attempt = 0; attempt < 100 && !acquired[index]; attempt++) await setTimeout(10);
    assert.ok(acquired[index]);
    return { session, lease: acquired[index] };
  }
  const first = await launch();
  const sibling = await launch();
  const identity = await first.lease.callTool('identify', {}).then(unwrap);
  assert.deepEqual(await sibling.lease.callTool('identify', {}).then(unwrap), identity);
  first.session.dispose();
  assert.equal(first.lease.state, 'closed');
  assert.deepEqual(await sibling.lease.callTool('identify', {}).then(unwrap), identity);
  sibling.session.dispose();
  assert.equal(sibling.lease.state, 'closed');
  await sibling.lease.close();
  assert.throws(() => process.kill(identity.pid, 0), { code: 'ESRCH' });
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

test('MCP connections partition different project trust decisions', async t => {
  const acquire = fixture(t);
  const trusted = acquire({ projectTrusted: true });
  const untrusted = acquire({ projectTrusted: false });
  const [first, second] = await Promise.all([trusted, untrusted].map(lease =>
    lease.callTool('identify', {}).then(unwrap)));
  assert.notEqual(first.pid, second.pid);
});

test('MCP connections partition different transport definitions', async t => {
  const acquire = fixture(t);
  const original = acquire();
  const configured = changes => acquire({ entry: { ...original.entry, config: { ...original.entry.config, ...changes } } });
  const alternateArgs = configured({ args: [script, 'alternate-argument'] });
  const alternateEnv = configured({ env: { EXAMPLE_MCP_SCOPE: 'test-only' } });
  const peers = [original, alternateArgs, alternateEnv];
  const results = await Promise.all(peers.map(lease => lease.callTool('identify', {}).then(unwrap)));
  assert.equal(new Set(results.map(result => result.pid)).size, peers.length);
});

test('MCP children load only their own trusted project configuration', async t => {
  const root = await mkdtemp(join(tmpdir(), 'mcp-project-config-'));
  t.after(() => rm(root, { recursive: true, force: true }));
  const agentDir = join(root, 'global');
  const parent = join(root, 'parent'), child = join(root, 'child'), untrusted = join(root, 'untrusted');
  async function writeConfig(directory, name) {
    await mkdir(directory, { recursive: true });
    await writeFile(join(directory, 'mcp.json'), JSON.stringify({
      mcpServers: { [name]: { command: process.execPath, args: [script] } },
    }));
  }
  await Promise.all([writeConfig(agentDir, 'global'), writeConfig(join(parent, '.pi'), 'parent'),
    writeConfig(join(child, '.pi'), 'child'), writeConfig(join(untrusted, '.pi'), 'untrusted')]);
  const trustStore = new ProjectTrustStore(agentDir);
  trustStore.set(child, true);
  trustStore.set(untrusted, false);
  const from = (cwd, trusted = true) => loadMcpForContext(loadMcpConfig, { cwd, isProjectTrusted: () => trusted },
    { agentDir, parentCwd: parent, trustStore }).servers.map(server => server.name);
  assert.deepEqual(from(parent), ['global', 'parent']);
  assert.deepEqual(from(child), ['global', 'child']);
  assert.deepEqual(from(untrusted), ['global']);
  assert.deepEqual(from(parent, false), ['global']);
  trustStore.set(parent, false);
  assert.deepEqual(from(parent), ['global']);
});

test('MCP lease reconnect and sign-out preserve a sibling connection', async t => {
  const acquire = fixture(t);
  const first = acquire();
  const second = acquire();
  const before = await second.callTool('identify', {}).then(unwrap);
  await assert.rejects(first.reconnect(), /other sessions/);
  await assert.rejects(first.signOut(), /other sessions/);
  assert.deepEqual(await second.callTool('identify', {}).then(unwrap), before);
  await second.close();
  await first.reconnect();
  assert.notEqual(await first.callTool('identify', {}).then(unwrap).then(value => value.pid), before.pid);
});

test('MCP getClient wait aborts when its lease ends', async t => {
  const pool = new McpConnectionPool();
  const entry = { name: 'fixture', config: { command: process.execPath } };
  const pending = Promise.withResolvers();
  const acquire = () => pool.acquire({ entry, cwd: workspace }, () => ({
    getClient: () => pending.promise,
    async close() {},
  }));
  const ending = acquire();
  const sibling = acquire();
  t.after(async () => {
    pending.resolve({});
    await Promise.all([ending.close(), sibling.close()]);
  });
  const opening = ending.getClient();
  const aborted = assert.rejects(opening, { name: 'AbortError' });
  const surviving = sibling.getClient();
  surviving.catch(() => {});
  await new Promise(resolve => setImmediate(resolve));
  await ending.close();
  await Promise.race([aborted, setTimeout(100).then(() => assert.fail('Lease did not abort its wait'))]);
  const client = {};
  pending.resolve(client);
  assert.equal(await surviving, client);
});

test('MCP heterogeneous child permissions hide and refuse sibling-only tools', async t => {
  const acquire = fixture(t);
  const makeChild = async rawName => {
    const lease = acquire();
    const chosen = `mcp__fixture__${rawName}`;
    const definitions = new Map();
    const filtered = withMcpToolAllowlist({ registerTool(tool) { definitions.set(tool.name, tool); } }, new Set([chosen]));
    await lease.getClient();
    for (const tool of lease.tools) {
      filtered.registerTool(createMcpToolDefinition({
        server: lease.name, tool, name: `mcp__fixture__${tool.name}`, exposure: 'direct',
        getClient: async () => lease,
      }));
    }
    for (const tool of createMcpResourceToolDefinitions({ exposure: 'direct', servers: () => [lease] })) {
      filtered.registerTool(tool);
    }
    const call = async (name, params = {}) => {
      const tool = definitions.get(name);
      if (!tool) throw new Error(`Tool ${name} is unavailable`);
      return unwrap(await tool.execute(name, params));
    };
    assert.deepEqual([...definitions.keys()], [chosen]);
    return { chosen, call };
  };
  const [first, second] = await Promise.all([makeChild('identify'), makeChild('identify_peer')]);
  assert.equal((await first.call(first.chosen)).pid, (await second.call(second.chosen)).pid);
  for (const [one, other] of [[first, second], [second, first]]) {
    await assert.rejects(one.call(other.chosen), /unavailable/);
    await assert.rejects(one.call('read_mcp_resource', { server: 'fixture', uri: 'fixture://one' }), /unavailable/);
  }
});

test('MCP child resource tools only reach allowlisted servers', async t => {
  const acquire = fixture(t);
  const allowed = acquire();
  const other = { ...allowed.entry, name: 'other' };
  const loaded = { servers: [allowed.entry, other] };
  const names = ['mcp__fixture__identify', 'list_mcp_resources', 'read_mcp_resource'];
  const selected = mcpEntriesForTools(loaded, names);
  assert.deepEqual(selected.map(entry => entry.name), ['fixture']);
  for (const name of ['list_mcp_resources', 'list_mcp_resource_templates', 'read_mcp_resource'])
    assert.deepEqual(mcpEntriesForTools(loaded, [name]), []);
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

test('limitModelText keeps whole graphemes at both MCP preview cuts', async () => {
  const { withDesktopMcpResult } = await import('../runtime/mcp-connection-pool.mjs');
  const tool = withDesktopMcpResult({ name: 'mcp__sample__read', execute: text => ({
    content: [{ type: 'text', text }],
  }) });
  const marker = '\n… [truncated] …\n';
  for (const cluster of ['👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦', '漢\u{E0100}', 'e\u0301']) {
    for (let cut = 1; cut < cluster.length; cut++) {
      const head = '前'.repeat(4096 - cut);
      const tail = '後'.repeat(4096 - marker.length - (cluster.length - cut));
      const result = await tool.execute(head + cluster + 'x'.repeat(1000) + cluster + tail);
      const preview = result.content[0].text;
      assert.ok(preview.isWellFormed() && preview.length <= 8192);
      assert.equal(preview, head + marker + tail);
      assert.equal(result.details.truncated, true);
    }
  }
});

test('desktop structured content preserves bounded JSON values and makes unsafe integers strings', async () => {
  const { withDesktopMcpResult } = await import('../runtime/mcp-connection-pool.mjs');
  const tool = withDesktopMcpResult({ name: 'mcp__sample__list', execute: value => ({
    content: [], structuredContent: { structuredContent: value },
  }) });
  for (const value of [[1, false], 'text', '', 0, 42, false, true, null]) {
    assert.deepEqual((await tool.execute(value)).details?.umekoMcp, { structuredContent: value });
  }
  assert.deepEqual((await tool.execute([1e20, 'x\ud800'])).details.umekoMcp.structuredContent,
    ['100000000000000000000', 'x�']);
  assert.equal((await tool.execute('x'.repeat(65537))).details?.umekoMcp, undefined);
});

test('concurrent calls preserve bounded desktop data outside Pi model and script content', async t => {
  const { withDesktopMcpResult, databaseTraceResult } = await import('../runtime/mcp-connection-pool.mjs');
  const gate = Promise.withResolvers();
  const pool = new McpConnectionPool();
  const entry = { name: 'sample', config: { command: process.execPath } };
  const lease = pool.acquire({ entry, cwd: workspace }, () => ({
    async callTool(name, { id, ui, payload }) {
      if (id === 1) await gate.promise;
      else gate.resolve();
      return { content: [{ type: 'text', text: 'ok' }], _meta: { ui, private: 'client-only' },
        structuredContent: { id, payload } };
    },
    async close() {},
  }));
  t.after(() => lease.close());
  const tool = withDesktopMcpResult(createMcpToolDefinition({ server: entry.name, name: 'mcp__sample__list',
    tool: { name: 'list', inputSchema: { type: 'object' } }, getClient: async () => lease }));
  const run = (id, ui, payload) => tool.execute(String(id), { id, ui, payload });
  const ui = { resourceUri: 'ui://sample/list', visibility: ['model', 'app'], prefersBorder: false };
  const csp = { connectDomains: ['https://example.com', 'wss://*.example.org'] };
  const [one, two] = await Promise.all([run(1, { ...ui, token: 'client-only', csp: { ...csp, secret: 'client-only',
    resourceDomains: ['https://example.com/?token=client-only'], frameDomains: [42] } }, 'abc'),
    run(2, { resourceUri: 'ui://sample/card', auth: 'client-only' }, '中'.repeat(30000))]);
  assert.deepEqual(one.details.umekoMcp, { _meta: { ui: { ...ui, csp } }, structuredContent: { id: 1, payload: 'abc' } });
  assert.deepEqual(two.details.umekoMcp, { _meta: { ui: { resourceUri: 'ui://sample/card' } } });
  assert.equal(two.structuredContent.structuredContent.payload.length, 30000);
  assert.equal(one.structuredContent._meta, undefined);
  assert.doesNotMatch(JSON.stringify(one), /client-only/);
  assert.deepEqual(one.content, [{ type: 'text', text: 'ok' }]);
  const deep = Array.from({ length: 30 }).reduce(obj => ({ obj }), {});
  const invalid = await run(3, { large: 'x'.repeat(8193) }, deep);
  assert.equal(invalid.details.umekoMcp, undefined);
  assert.equal(databaseTraceResult({ content: [], structuredContent: deep }).status, 'failed');
  assert.equal(databaseTraceResult({ content: [], structuredContent: { sql: 'a'.repeat(20000) } }).sql.length, 20000);
});
