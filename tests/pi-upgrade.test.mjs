import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, writeFileSync, rmSync, watch} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath, pathToFileURL} from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const json = path => JSON.parse(readFileSync(join(root, path), 'utf8'));

const release = process.env.UMEKO_TEST_PI_RELEASE || join(root, 'runtime/releases/coding-1.5.2');
const fromRelease = path => import(pathToFileURL(join(release, path)));
const sdk = 'node_modules/@earendil-works/pi-coding-agent/dist';
const {SessionManager} = await fromRelease(sdk + '/index.js');
const {createBashToolDefinition} = await fromRelease(sdk + '/core/tools/bash.js');
const {createBackgroundJobsExtension} = await fromRelease('background-jobs.mjs');
const {closeCommandHost} = await fromRelease('command-process.mjs');
const hostKey = Symbol.for('umeko:bash-job');

test('Pi Bash keeps tool identity, cancellation, previews and live command sessions', async t => {
  const tool = createBashToolDefinition(root);
  const signal = new AbortController().signal;
  t.after(() => { delete globalThis[hostKey]; });
  globalThis[hostKey] = request => {
    assert.equal(request.shellName, 'bash');
    assert.equal(request.signal, signal);
    assert.equal(request.timeoutMs, 3000);
    assert.equal(request.toolCallId, request.command);
    request.onData(Buffer.from('partial'));
    return request.command === 'preview'
      ? {exitCode: 0, outputPreview: {fullOutputPath: 'complete.log'}}
      : {exitCode: null, commandSession: {id: 'live', stdoutOffset: 7, stderrOffset: 0}};
  };
  const run = async command => (await tool.execute(command, {command, timeout: 3}, signal)).structuredContent;
  const preview = await run('preview');
  assert.equal(preview.truncated, true);
  assert.equal(preview.full_output_path, 'complete.log');
  const running = await run('session');
  assert.equal(running.exit_code, null);
  assert.equal(running.command_session.id, 'live');
});

test('managed Bash uses the SDK transport and reaps descendants on timeout and abort', {timeout: 30000}, async t => {
  const cwd = mkdtempSync(join(tmpdir(), 'pi-bash-'));
  const finished = [];
  const host = process.platform === 'win32' && process.env.UMEKO_TEST_PYTHON;
  const jobs = createBackgroundJobsExtension({
    cwd, ...(host && {host, hostScript: join(root, 'main.py')}),
    onCleanup: (_, job) => finished.push(job),
  });
  t.after(async () => {
    delete globalThis[hostKey];
    await jobs.dispose('bash', {removeDirectory: true});
    await closeCommandHost();
    rmSync(cwd, {recursive: true, force: true});
  });
  const tool = createBashToolDefinition(cwd);
  const shell = await fromRelease(sdk + '/utils/shell.js');
  globalThis[hostKey] = request => jobs.foreground({...request, sessionId: 'bash', waitForExit: true});
  const padding = process.platform === 'win32' && shell.SHELL_COMMAND_ENV_VAR ? 'x'.repeat(10000) : 'x';
  const command = '# ' + padding + '\nprintf "complete:%s" "${PI_BASH_COMMAND-unset}"';
  const result = await tool.execute('normal', {command, timeout: 5});
  assert.equal(result.structuredContent.output, 'complete:unset');
  const node = "'" + process.execPath.replaceAll('\\', '/').replaceAll("'", "'\\''") + "'";
  const child = node + ' -e \'const fs = require("node:fs"); fs.writeFileSync("pid.tmp", String(process.pid)); fs.renameSync("pid.tmp", "pid"); setTimeout(()=>{}, 60000)\' & wait';
  const assertStopped = async reason => {
    const pid = Number(readFileSync(join(cwd, 'pid'), 'utf8'));
    assert.ok(Number.isSafeInteger(pid) && pid > 0);
    // Unix descendants can exit just after the shell. Linux may retain an
    // exited orphan's process-table entry until init reaps it.
    await t.waitFor(() => {
      try {
        process.kill(pid, 0);
        if (process.platform === 'linux' && /^\d+ \(.*\) Z /.test(readFileSync(`/proc/${pid}/stat`, 'utf8'))) return;
        assert.fail('Owned descendant is still running');
      } catch (error) {
        if (!['ESRCH', 'ENOENT'].includes(error.code)) throw error;
      }
    }, {timeout: 5000});
    assert.equal(finished.at(-1).reason, reason);
    assert.deepEqual(finished.at(-1).cleanup, {cleanup: 'done', remaining: []});
  };
  await assert.rejects(tool.execute('timeout', {command: child, timeout: 3}), /timed out/);
  await assertStopped('timeout');
  rmSync(join(cwd, 'pid'));
  const controller = new AbortController();
  const watcher = watch(cwd, (_, name) => {
    if (name === 'pid') controller.abort();
  });
  try {
    await assert.rejects(tool.execute('cancel', {command: child, timeout: 8}, controller.signal), /aborted/);
    await assertStopped('aborted');
  } finally {
    watcher.close();
  }
  const manager = await jobs.getManager('bash');
  await assert.rejects(manager.start({command: 'true', shellConfig: {commandTransport: 'unknown'}}),
    /Unsupported Pi shell command transport/);
});

test('Windows shell policies reject commands before the managed host starts', {
  skip: process.platform !== 'win32',
}, async t => {
  const cwd = mkdtempSync(join(tmpdir(), 'pi-shell-policy-'));
  const jobs = createBackgroundJobsExtension({
    cwd, waitForSandbox: async () => ({policy: {
      enabled: true, launcher: join(cwd, 'missing.exe'), powerShellEnabled: false,
    }}),
  });
  t.after(async () => {
    delete globalThis[hostKey];
    await jobs.dispose('policy', {removeDirectory: true});
    rmSync(cwd, {recursive: true, force: true});
  });
  globalThis[hostKey] = request => jobs.foreground({...request, sessionId: 'policy', waitForExit: true});
  const {createPowerShellToolDefinition} = await fromRelease(sdk + '/core/tools/powershell.js');
  const {POWERSHELL_DISABLED} = await fromRelease('windows-sandbox.mjs');
  await assert.rejects(createBashToolDefinition(cwd).execute('blocked', {command: 'echo blocked'}), /packaged launcher is missing/);
  await assert.rejects(createPowerShellToolDefinition(cwd).execute('disabled', {command: 'echo disabled'}),
    error => error.message.includes(POWERSHELL_DISABLED));
});

test('the bundled manifest and installed Pi dependency family match the exact pin', () => {
  const pinned = json('runtime/package.json').dependencies['@earendil-works/pi-coding-agent'];
  const release = 'runtime/releases/coding-' + pinned;
  assert.equal(json(release + '/manifest.json').version, pinned);
  for (const name of ['pi-coding-agent', 'pi-agent-core', 'pi-ai', 'pi-tui', 'pi-schema', 'pi-codemode', 'pi-mcp', 'pi-telemetry']) {
    assert.equal(json(`${release}/node_modules/@earendil-works/${name}/package.json`).version, pinned, name);
  }
});

test('a real Pi 1.3.0 session retains tools, compaction, model and thinking when continued', () => {
  // Generated by SessionManager from the actual 1.3.0 npm package. All messages
  // are synthetic; this fixture never contains user data or credentials.
  const fixture = readFileSync(join(root, 'tests/fixtures/pi-1.3.0-session.jsonl'), 'utf8');
  const oldRows = fixture.trim().split('\n').map(JSON.parse);
  const temp = mkdtempSync(join(tmpdir(), 'umeko-pi-upgrade-'));
  const file = join(temp, 'legacy.jsonl');
  try {
    writeFileSync(file, fixture);
    const manager = SessionManager.open(file);
    assert.equal(manager.getSessionName(), 'Pi 1.3.0 upgrade fixture');
    assert.equal(manager.getEntries().length, 12);
    const context = manager.buildSessionContext();
    assert.equal(context.thinkingLevel, 'medium');
    assert.deepEqual(context.model, {provider: 'umeko', modelId: 'compat-fixture'});
    assert.equal(context.messages[0].role, 'compactionSummary');
    assert.equal(context.messages[0].summary, 'Summary generated with Pi 1.3.0.');
    assert.equal(context.messages[0].tokensBefore, 12345);
    assert.equal(context.messages.length, 5);
    assert.match(JSON.stringify(context.messages), /Kept legacy answer/);
    assert.match(JSON.stringify(context.messages), /Legacy continuation/);
    assert.doesNotMatch(JSON.stringify(context.messages), /Before compaction/);
    const result = manager.getEntries().find(e => e.type === 'message' && e.message.role === 'toolResult');
    assert.equal(result.message.toolCallId, 'legacy-write');
    assert.equal(result.message.isError, false);
    const parentId = manager.getLeafId();
    const id = manager.appendMessage({role: 'user', content: [{type: 'text', text: 'Continued with the upgraded Pi.'}], timestamp: 1794000000001});
    const reopened = SessionManager.open(file);
    assert.equal(reopened.getEntry(id).parentId, parentId);
    assert.equal(reopened.getLeafId(), id);
    assert.equal(reopened.buildSessionContext().messages.length, 6);
    const rows = readFileSync(file, 'utf8').trim().split('\n').map(JSON.parse);
    assert.deepEqual(rows.slice(0, oldRows.length), oldRows);
    assert.equal(readFileSync(join(root, 'tests/fixtures/pi-1.3.0-session.jsonl'), 'utf8'), fixture);
  } finally {
    rmSync(temp, {recursive: true, force: true});
  }
});
