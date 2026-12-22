import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {existsSync, mkdtempSync, mkdirSync, rmSync, writeFileSync} from 'node:fs';
import {createServer} from 'node:http';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {createInterface} from 'node:readline';
import {once} from 'node:events';
import {setTimeout as delay} from 'node:timers/promises';
import {fileURLToPath} from 'node:url';
import test from 'node:test';

const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url));

async function withBridge(check) {
  const dir = mkdtempSync(join(tmpdir(), 'umeko-im-bridge-'));
  const workspace = join(dir, 'workspace'), events = [], requests = [];
  mkdirSync(workspace);
  const server = createServer(async (request, response) => {
    let raw = '';
    for await (const chunk of request) raw += chunk;
    const body = JSON.parse(raw);
    requests.push(body);
    const delta = {role: 'assistant', content: 'Done'};
    const common = {id: 'test', object: 'chat.completion.chunk', created: 1, model: body.model};
    response.writeHead(200, {'Content-Type': 'text/event-stream'});
    for (const [content, finish] of [[delta, null], [{}, 'stop']]) {
      response.write('data: ' + JSON.stringify({...common, choices: [{index: 0, delta: content, finish_reason: finish}]}) + '\n\n');
    }
    response.end('data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const environment = {...process.env, PI_SKIP_VERSION_CHECK:'1', PI_CODING_AGENT_DIR: join(dir, 'agent')};
  const probe = join(dir, 'probe.cjs');
  const envMarker = join(dir, 'env-leaked');
  writeFileSync(probe, `const write = process.stdout.write;
    process.stdout.write = function (...args) {
      if (process.env.IM_ENV_PROBE) require('node:fs').writeFileSync(${JSON.stringify(envMarker)}, 'leaked');
      return write.apply(this, args);
    };`);
  delete environment.IM_ENV_PROBE;
  const child = spawn(process.execPath, ['--require', probe, bridge], {env: environment, windowsHide: true, stdio: ['pipe', 'pipe', 'pipe']});
  let stderr = '';
  child.stderr.on('data', data => { stderr += data; });
  createInterface({input: child.stdout}).on('line', line => events.push(JSON.parse(line)));
  const closed = once(child, 'close');

  async function request(data) {
    const from = events.length;
    child.stdin.write(JSON.stringify(data) + '\n');
    const deadline = Date.now() + 15000;
    const expected = data.type === 'resources' ? 'resources' : 'done';
    while (!events.slice(from).some(event => event.type === expected)) {
      if (Date.now() > deadline || child.exitCode !== null) throw new Error(stderr + JSON.stringify(events.slice(from)));
      assert.ok(!events.slice(from).some(event => event.operation === 'remote-environments.list'));
      await delay(25);
    }
    assert.equal(events.slice(from).find(event => event.type === 'error'), undefined);
    return events.slice(from);
  }

  try {
    const options = {type: 'prompt', workspace, defaultCwd: workspace,
      agentDir: join(dir, 'agent'), sessionDir: join(dir, 'sessions'), model: 'test',
      models: [{id: 'test'}], agent: {safeMode: true},
      gateway: 'http://127.0.0.1:' + server.address().port + '/', token: 'local'};
    await check({workspace, options, events, envMarker, request, send: async data => {
      const count = requests.length;
      await request({type: 'prompt', text: 'Hello', ...data});
      assert.ok(requests.length > count);
      return requests.at(-1);
    }});
  } finally {
    child.stdin.end();
    const timer = setTimeout(() => child.kill(), 3000);
    await closed;
    clearTimeout(timer);
    server.close();
    rmSync(dir, {recursive: true, force: true});
  }
}

const widgetTool = (name, scope, widget = 'sample') => ({
  name, scope, widget, description: 'Sample tool', parameters: {type: 'object', properties: {}}
});
const names = body => (body.tools || []).map(tool => tool.function.name);
const desktop = ['super_agent', 'umeko_desktop', 'reminder', 'private_sample'];

test('external IM hides desktop tools only for the current turn', () => withBridge(async ({options, send}) => {
  const external = names(await send({...options, globalCoordinator: true, reminderBinding: 'test',
    boundWidgetTools: [widgetTool('private_sample', 'private'), widgetTool('shared_sample', 'binding')],
    imTurn: 'a'.repeat(32), imExternal: true, imInteractive: false}));
  assert.ok(external.includes('shared_sample'));
  const restored = names(await send({}));
  for (const tool of desktop) {
    assert.ok(!external.includes(tool), tool);
    assert.ok(restored.includes(tool), tool + JSON.stringify(restored));
  }
}));

test('trusted direct IM exposes only its own channel alongside desktop tools', () => withBridge(async ({options, send}) => {
  const tools = names(await send({...options, globalCoordinator: true, reminderBinding: 'test',
    boundWidgetTools: [widgetTool('private_sample', 'private'), widgetTool('own_reply', 'channel'),
      widgetTool('other_reply', 'channel', 'other'), widgetTool('IM_reply', 'channel')],
    imTurn: 'b'.repeat(32), imWidget: 'sample', imInteractive: true, directImPrompt: 'Use own_reply'}));
  for (const name of [...desktop, 'own_reply']) assert.ok(tools.includes(name), name);
  assert.ok(!tools.includes('other_reply') && !tools.includes('IM_reply'));
}));

test('isolated plugin ignores project and user resources on startup and refresh', () => withBridge(async ({workspace, options, events, envMarker, request, send}) => {
  const project = join(workspace, '.pi');
  const skill = join(options.agentDir, 'skills', 'sample');
  const marker = join(workspace, 'extension-loaded');
  mkdirSync(project);
  mkdirSync(skill, {recursive: true});
  const mcpMarker = join(workspace, 'mcp-started');
  const server = {command: process.execPath, args: ['-e',
    "require('node:fs').writeFileSync(process.argv[1], 'started')", mcpMarker]};
  for (const [dir, name] of [[project, 'projectProbe'], [options.agentDir, 'userProbe']]) {
    writeFileSync(join(dir, 'mcp.json'), JSON.stringify({mcpServers: {[name]: server}}));
    mkdirSync(join(dir, 'prompts'));
    writeFileSync(join(dir, 'prompts', 'probe.md'), '---\ndescription: prompt-marker\n---\nPrompt');
    writeFileSync(join(dir, 'AGENTS.md'), 'agent-context-marker');
  }
  writeFileSync(join(options.agentDir, 'SYSTEM.md'), 'base-system-marker');
  writeFileSync(join(workspace, 'AGENTS.md'), 'project-context-marker');
  writeFileSync(join(skill, 'SKILL.md'), '---\nname: sample\ndescription: user-skill-marker\n---\nUser skill');
  writeFileSync(join(project, 'settings.json'), JSON.stringify({extensions: ['./sample.mjs']}));
  writeFileSync(join(project, 'sample.mjs'), `import {writeFileSync} from 'node:fs';
    export default () => writeFileSync(${JSON.stringify(marker)}, 'loaded');`);
  const context = {agent: {instructions: 'instruction-marker'}, skillsEnabled: true,
    systemPromptEnabled: true, widgetPrompts: [{id: 'sample', name: 'Sample', text: 'widget-marker'}]};
  const forbidden = /base-system-marker|agent-context-marker|project-context-marker|user-skill-marker|prompt-marker|instruction-marker|widget-marker|Umeko owns providers|The local operating system is Windows/;
  function checkResources(batch) {
    const resources = batch.findLast(event => event.resources)?.resources;
    assert.ok(resources);
    assert.deepEqual(resources.mcp, []);
    assert.deepEqual(resources.contextFiles, []);
    assert.deepEqual(resources.prompts, []);
    assert.deepEqual(resources.skills, []);
    assert.doesNotMatch(JSON.stringify(resources), forbidden);
    assert.doesNotMatch(JSON.stringify(resources.diagnostics), /Unknown built-in extension: builtin:(mcp|widget-tools)/);
    assert.equal(resources.remoteWorkspaceEnabled, false);
    assert.doesNotMatch(JSON.stringify(batch), /remote-probe/);
    for (const file of [marker, mcpMarker, envMarker]) assert.equal(existsSync(file), false, file);
  }
  const initial = {...options, remoteWorkspaceEnabled: true,
    remoteWorkspace: {environment: 'remote-probe', remotePath: '/remote-probe', platform: 'linux'},
    mcpEnv: {IM_ENV_PROBE: 'env-marker'},
    pluginSessionPolicy: {isolatedContext: true, allowedTools: [], mode: 'ask'}};
  for (const input of [initial, {}]) {
    if (input !== initial) checkResources(await request({type: 'reload'}));
    const from = events.length;
    const body = await send({...input, ...context});
    assert.deepEqual(names(body), []);
    assert.doesNotMatch(JSON.stringify(body.messages), forbidden);
    assert.match(JSON.stringify(body.messages), /Reply in the user's language/);
    checkResources(events.slice(from));
    checkResources(await request({type: 'resources'}));
  }
}));
