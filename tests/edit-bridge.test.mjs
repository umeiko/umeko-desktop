import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createInterface} from 'node:readline';
import {setTimeout as delay} from 'node:timers/promises';
import {fileURLToPath} from 'node:url';
import test from 'node:test';

const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url));
const text = value => typeof value === 'string' ? value : value.map(part => part.text).join('');

test('the main and general-purpose subagent requests use the encoding-aware edit schema', {timeout: 60000}, async t => {
  const workspace = mkdtempSync(join(tmpdir(), 'umeko-edit-bridge-'));
  const parentFile = join(workspace, 'parent.txt');
  const childFile = join(workspace, 'child.txt');
  writeFileSync(parentFile, 'old\r\nold\r\n');
  writeFileSync(join(workspace, 'rewrite.txt'), '\ufeffold\r\n');
  writeFileSync(childFile, '\ufeff\told\r\nkeep\n');
  const captured = new Map();
  const failures = [];
  const server = createServer(async (request, response) => {
    try {
      let raw = '';
      for await (const bytes of request) raw += bytes;
      const body = JSON.parse(raw);
      const child = body.messages.some(row => row.role === 'system' && text(row.content).includes('notify_parent'));
      const key = child ? 'child' : 'parent';
      const previous = body.messages.filter(row => row.role === 'tool');
      if (!captured.has(key)) {
        const tool = body.tools.find(item => item.function.name === 'edit');
        captured.set(key, tool?.function.parameters.properties.edits.items.properties.replaceAll);
      }
      const action = child
        ? previous.length ? undefined : ['edit', {path: 'child.txt', edits: [{oldText: '  old', newText: '  new'}]}]
        : previous.length === 0
          ? ['edit', {path: 'parent.txt', edits: [{oldText: 'old', newText: 'new', replaceAll: true}]}]
          : previous.length === 1
            ? ['subagent', {prompt: 'Edit the child fixture', description: 'Edit child file',
              subagent_type: 'general-purpose', run_in_background: false}]
            : previous.length === 2 ? ['write', {path: 'rewrite.txt', content: 'updated\n'}] : undefined;
      const delta = action ? {role: 'assistant', tool_calls: [{index: 0, id: key + previous.length,
        type: 'function', function: {name: action[0], arguments: JSON.stringify(action[1])}}]}
        : {role: 'assistant', content: 'Done'};
      response.writeHead(200, {'Content-Type': 'text/event-stream'});
      for (const [data, finish] of [[delta, null], [{}, action ? 'tool_calls' : 'stop']]) {
        response.write('data: ' + JSON.stringify({id: 'edit-bridge', object: 'chat.completion.chunk',
          model: body.model, choices: [{index: 0, delta: data, finish_reason: finish}]}) + '\n\n');
      }
      response.end('data: [DONE]\n\n');
    } catch (error) {
      failures.push(error.message);
      response.writeHead(400).end();
    }
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const agentDir = join(workspace, 'agent');
  const child = spawn(process.execPath, [bridge], {cwd: workspace, windowsHide: true,
    env: {...process.env, PI_CODING_AGENT_DIR: agentDir, PI_SKIP_VERSION_CHECK: '1'}, stdio: ['pipe', 'pipe', 'pipe']});
  const events = [];
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  createInterface({input: child.stdout}).on('line', line => events.push(JSON.parse(line)));
  const closed = once(child, 'close');
  t.after(async () => {
    child.stdin.end();
    const timer = setTimeout(() => child.kill(), 3000);
    await closed;
    clearTimeout(timer);
    server.closeAllConnections();
    server.close();
    rmSync(workspace, {recursive: true, force: true});
  });
  child.stdin.write(JSON.stringify({type: 'prompt', text: 'Use edit in both sessions',
    workspace, defaultCwd: workspace, agentDir, sessionDir: join(workspace, 'sessions'),
    model: 'test-model', models: [{id: 'test-model'}], agent: {safeMode: true},
    token: 'local', gateway: 'http://127.0.0.1:' + server.address().port + '/'}) + '\n');
  const deadline = Date.now() + 45000;
  while (!events.some(event => event.type === 'done')) {
    assert.ok(Date.now() < deadline && child.exitCode === null, stderr + JSON.stringify(events.slice(-5)));
    await delay(25);
  }
  assert.deepEqual(failures, []);
  assert.deepEqual(events.filter(event => event.type === 'error'), []);
  assert.equal(captured.get('parent')?.type, 'boolean');
  assert.equal(captured.get('child')?.type, 'boolean');
  assert.equal(readFileSync(parentFile, 'utf8'), 'new\r\nnew\r\n');
  assert.equal(readFileSync(join(workspace, 'rewrite.txt'), 'utf8'), '\ufeffupdated\r\n');
  assert.equal(readFileSync(childFile, 'utf8'), '\ufeff\tnew\r\nkeep\n');
});
