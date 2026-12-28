import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';

const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url));

async function inspectThenRetire(input) {
  const child = spawn(process.execPath, [bridge], {
    cwd: input.workspace, windowsHide: true, timeout: 20_000,
    env: { ...process.env, PI_OFFLINE: '1' },
  });
  const exited = once(child, 'exit');
  let errors = '', state;
  child.stderr.on('data', chunk => { errors += chunk; });
  const lines = createInterface({ input: child.stdout });
  child.stdin.write(JSON.stringify(input) + '\n');
  try {
    for await (const line of lines) {
      const event = JSON.parse(line);
      assert.notEqual(event.type, 'error', event.message);
      if (event.type === 'state') state = event;
      if (event.type === 'done') {
        child.stdin.write('{"type":"shutdown"}\n');
        break;
      }
    }
    assert.deepEqual(await exited, [0, null], errors);
    assert.ok(state, errors);
    return state;
  } finally {
    child.stdin.destroy();
    if (child.exitCode === null && child.signalCode === null) child.kill();
    await exited;
  }
}

test('an idle bridge can shut down and reopen the same native branch without generation', async t => {
  const workspace = await mkdtemp(join(tmpdir(), 'idle-session-'));
  t.after(() => rm(workspace, { recursive: true, force: true }));
  const agentDir = join(workspace, 'agent'), sessionDir = join(workspace, 'sessions');
  await mkdir(agentDir);
  await mkdir(sessionDir);
  const sessionFile = join(sessionDir, 'history.jsonl');
  const timestamp = new Date().toISOString();
  const rows = [{ type: 'session', version: 3, id: 'saved', timestamp, cwd: workspace }];
  for (let i = 0; i < 8; ++i) {
    rows.push({ type: 'message', id: 'm' + i, parentId: i ? 'm' + (i - 1) : null, timestamp,
      message: { role: 'user', content: '消息 ' + i, timestamp: Date.now() + i } });
  }
  await writeFile(sessionFile, rows.map(row => JSON.stringify(row)).join('\n') + '\n');
  const input = { type: 'inspect', workspace, defaultCwd: workspace, agentDir, sessionDir, sessionFile,
    agent: { safeMode: true, autoCompaction: false }, gateway: 'http://127.0.0.1:1/', token: 'fixture',
    model: 'fixture', models: [{ id: 'fixture', contextWindow: 128000 }] };
  for (let attempt = 0; attempt < 2; ++attempt) {
    const state = await inspectThenRetire(input);
    assert.equal(state.session.id, 'saved');
    // Pi may append a non-message settings entry on initialization.
    assert.deepEqual(state.tree.map(row => row.id), rows.slice(1).map(row => row.id));
    assert.deepEqual(state.messages.map(row => row.text), rows.slice(1).map(row => row.message.content));
  }
});
