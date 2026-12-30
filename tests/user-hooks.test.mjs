import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, watch, writeFileSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { once } from 'node:events';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';
import { createUserHooks, eligibleForHooks, hookHost } from '../runtime/user-hooks.mjs';
import { createApplyPatchExtension } from '../runtime/apply-patch.mjs';
import { getShellConfig, getPowerShellConfig } from '../runtime/node_modules/@earendil-works/pi-coding-agent/dist/index.js';

const executable = fileURLToPath(new URL('../build/command-host/umeko-command-host' +
  (process.platform === 'win32' ? '.exe' : ''), import.meta.url));
const shellPath = shell => shell === 'powershell' ? getPowerShellConfig().shell : getShellConfig().shell;
const config = hooks => JSON.stringify({version:1, hooks});
const hook = (event, command, fields = {}) => ({id:event, event, type:'command', command, ...fields});
const reply = value => "printf '%s' '" + JSON.stringify(value) + "'";

async function fixture(t, hooks, options = {}) {
  const workspace = mkdtempSync(join(tmpdir(), 'umeko-hooks-'));
  t.after(() => rmSync(workspace, {recursive:true, force:true}));
  const path = join(workspace, 'hooks.json');
  const request = {path, workspace, source:'user', timeoutMs:5000};
  writeFileSync(path, config(hooks));
  const inspect = event => hookHost(executable, {...request, action:'inspect', event});
  const approved = Object.fromEntries((await inspect()).hooks.map(row => [row.id, row.digest]));
  const sources = [{path, source:'user', approved}];
  const userHooks = {workspace, executable, sources};
  const run = (id, event, options = {}) => hookHost(executable, {...request, action:'run', id,
    digest:approved[id], event, shellPath:shellPath(hooks.find(row => row.id === id).shell), ...options});
  const ctx = {cwd:workspace, sessionManager:{getSessionId:() => 'session'}};
  const messages = [], handlers = {};
  const policy = {mode:'auto', dataDir:workspace, workspace};
  const instance = createUserHooks({getConfig:() => userHooks, getRun:() => ({hooks:true}),
    getPolicy:() => policy, shellPath, emit:ev => messages.push(ev), checkAttachment:options.checkAttachment});
  instance.extension().factory({on:(type, fn) => handlers[type] = event => fn(event, ctx),
    getAllTools:() => options.tools ?? [{name:'bash',parameters:{type:'object',properties:{command:{type:'string'}}}}]});
  return {workspace, path, inspect, run, approved, handlers, policy, messages, userHooks};
}

test('no hooks in unattended, group, terminal, remote or side sessions', () => {
  assert.ok(!eligibleForHooks({}));
  assert.ok(eligibleForHooks({userHooks:{},cowork:{}}));
  for (const field of ['globalCoordinator','externalPi','terminalOwned','pluginSessionPolicy','sessionGroup','imChannel','remoteWorkspace'])
    assert.ok(!eligibleForHooks({userHooks:{}, [field]:true}));
  const terminal = {terminalOwned:true, userHooks:{terminal:true}};
  assert.ok(eligibleForHooks(terminal));
  assert.ok(!eligibleForHooks({...terminal, remoteWorkspace:{}}));
  assert.ok(!eligibleForHooks({userHooks:{}}, true));
  assert.ok(!eligibleForHooks({userHooks:{},agent:{safeMode:true}}));
});

test('native validation, both matchers, child opt-in, depth and stale script approvals', async t => {
  const original = hook('PreToolUse', 'echo ok', {tool:'^edit$',path:'\\.py$'});
  const f = await fixture(t, [original]);
  const event = {name:'PreToolUse', toolName:'edit', input:{path:'example.py'}};
  for (const [change, match] of [[{}, true], [{subagent:true},false], [{toolName:'read'},false], [{input:{path:'x.js'}},false]])
    assert.equal((await f.inspect({...event,...change})).hooks[0].matches, match);
  await assert.rejects(f.run(original.id, {...event,depth:1}), /recurs/i);
  writeFileSync(f.path, config([{...original, tool:'['}]));
  await assert.rejects(f.inspect(event), /invalid/i);
  writeFileSync(f.path, config([original, original]));
  await assert.rejects(f.inspect(event));
  const script = join(f.workspace, 'check.sh');
  writeFileSync(script, 'echo first');
  writeFileSync(f.path, config([{...original,scripts:['check.sh'],subagents:true}]));
  const changed = (await f.inspect({...event,subagent:true})).hooks[0];
  assert.equal(changed.matches,true);
  f.approved[original.id] = changed.digest;
  writeFileSync(script, 'echo other');
  await assert.rejects(f.run(original.id, event), /digest|approval/i);
});

test('native handler bounds both streams, stdin, elapsed time, and refuses truncated decisions', async t => {
  const f = await fixture(t, [
    hook('UserPromptSubmit', "printf '%09000d' 0; printf '%09000d' 0 >&2"),
    hook('Stop','sleep 15'),
    hook('PostToolUse','read -r line; printf "%s %s %s" "$UMEKO_HOOK_EVENT" "$UMEKO_HOOK_DEPTH" "$line"'),
  ]);
  const result = await f.run('UserPromptSubmit', {name:'UserPromptSubmit'});
  assert.equal(result.stdout.length,8000);
  assert.equal(result.stderr.length,8000);
  assert.ok(result.stdoutTruncated && result.stderrTruncated);
  assert.deepEqual(await f.handlers.input({text:'test'}), {action:'handled'});
  assert.match(f.messages.at(-1).message,/truncated/i);
  const post = await f.run('PostToolUse', {name:'PostToolUse',text:'hello'});
  assert.match(post.stdout,/PostToolUse 1 .*hello/);
  const before = performance.now();
  const timed = await f.run('Stop', {name:'Stop', text:'a'.repeat(100000)}, {timeoutMs:500}).catch(error => error);
  assert.ok(timed.timedOut || /timed out/.test(timed.message), JSON.stringify(timed));
  assert.ok(performance.now() - before < 3000);
});

test('losing the bridge or killing the host stops the hook and its descendants', {timeout:15000}, async t => {
  const f = await fixture(t, [hook('Stop','(sleep 1; echo leaked > late) & echo ready > ready; wait')]);
  for (const mode of ['disconnect', 'kill']) {
    const watcher = watch(f.workspace);
    const ready = new Promise(resolve => watcher.on('change', (_, file) => {
      if (file === 'ready') resolve();
    }));
    const child = spawn(executable, ['--hooks-live'], {windowsHide:true,stdio:'pipe'});
    const closed = once(child, 'close');
    try {
      child.stdin.write(JSON.stringify({action:'run',workspace:f.workspace,path:f.path,source:'user',
        id:'Stop',event:{name:'Stop'},digest:f.approved.Stop,shellPath:shellPath(),timeoutMs:5000}) + '\n');
      await Promise.race([ready, closed.then(() => assert.fail('hook exited early'))]);
      if (mode === 'kill') child.kill('SIGKILL');
      else child.stdin.end();
      await closed;
      await delay(1200);
      assert.ok(!existsSync(join(f.workspace,'late')),mode);
    } finally {
      watcher.close();
      if (child.exitCode === null && !child.signalCode) child.kill();
      rmSync(join(f.workspace,'ready'), {force:true});
    }
  }
});

test('PowerShell receives JSON and can block with stderr', {skip:process.platform !== 'win32'}, async t => {
  const f = await fixture(t, [hook('PreToolUse',
    '$e = [Console]::In.ReadToEnd() | ConvertFrom-Json; [Console]::Error.WriteLine($e.toolName); exit 2', {shell:'powershell'})]);
  const blocked = await f.handlers.tool_call({toolName:'edit',input:{}});
  assert.ok(blocked.block);
  assert.match(blocked.reason,/edit/);
});

test('disabled and untrusted sources cannot execute, invalid approved handlers fail closed', async t => {
  const f = await fixture(t, [hook('PreToolUse','echo unexpected > marker; exit 7')]);
  const event = {toolName:'edit',input:{}};
  const digest = f.approved.PreToolUse;
  delete f.approved.PreToolUse;
  assert.equal(await f.handlers.tool_call(event),undefined);
  f.approved.PreToolUse = 'untrusted';
  assert.equal(await f.handlers.tool_call(event),undefined);
  assert.equal(existsSync(join(f.workspace,'marker')),false);
  f.approved.PreToolUse = digest;
  assert.ok((await f.handlers.tool_call(event)).block);
  assert.ok(existsSync(join(f.workspace,'marker')));
  writeFileSync(f.path,'invalid');
  assert.ok((await f.handlers.tool_call(event)).block);
});

test('command rules gate handlers and rewritten tool arguments', async t => {
  const f = await fixture(t, [hook('PreToolUse',reply({input:{command:'echo denied'}}))]);
  const event = {toolName:'bash',input:{command:'true'}};
  const forbid = program => writeFileSync(join(f.workspace,'command-rules.json'),
    JSON.stringify([{pattern:[program],decision:'forbid'}]));
  forbid('echo');
  assert.match((await f.handlers.tool_call(event)).reason,/forbid/);
  assert.equal(event.input.command,'true');
  forbid('printf');
  assert.match((await f.handlers.tool_call(event)).reason,/forbid/);
});

test('rewritten shell arguments retain the process guard regardless of extension order', async t => {
  const f = await fixture(t, [hook('PreToolUse', reply({input:{command:'killall example'}}))]);
  const event = {toolName:'bash',input:{command:'true'}};
  assert.match((await f.handlers.tool_call(event)).reason,/killing processes/);
  assert.equal(event.input.command,'true');
});

test('rewrites recheck attachment policy and bind approval to the executed patch', async t => {
  let tool;
  createApplyPatchExtension(() => true)({on(){},registerTool:value => tool = value});
  const patch = '*** Begin Patch\n*** Add File: reviewed.txt\n+approved\n*** End Patch';
  const f = await fixture(t,[hook('PreToolUse',reply({input:{patch}}))], {
    tools:[tool], checkAttachment:(_name, args) => args.patch === patch && denied
      ? {block:true,reason:'attachment policy'} : undefined,
  });
  let denied = true;
  const event = {toolName:tool.name,input:{patch:patch.replace('reviewed','original')}};
  assert.match((await f.handlers.tool_call(event)).reason,/attachment policy/);
  assert.match(event.input.patch,/original/);
  denied = false;
  assert.equal(await f.handlers.tool_call(event),undefined);
  await tool.execute('patch',event.input,undefined,undefined,{cwd:f.workspace});
  assert.equal(readFileSync(join(f.workspace,'reviewed.txt'),'utf8').trim(),'approved');
});

test('PostToolUse keeps structured results, bounds feedback and cannot retract a tool', async t => {
  const f = await fixture(t,[hook('PostToolUse','printf "%03000d" 0 >&2; exit 2')]);
  const structuredContent = {ok:true};
  const result = await f.handlers.tool_result({toolName:'read',input:{},content:[{type:'text',text:'kept'}],structuredContent});
  assert.equal(result.structuredContent,structuredContent);
  assert.equal(result.content[0].text,'kept');
  assert.equal(result.content[1].text.length,2000);
  assert.equal(result.block,undefined);
});

test('SessionEnd shares one deadline and never blocks shutdown', async t => {
  const f = await fixture(t, [hook('SessionEnd','sleep 10'),hook('SessionEnd','echo late > late.txt',{id:'late'})]);
  await f.handlers.session_start({});
  const before = performance.now();
  assert.equal(await f.handlers.session_shutdown({reason:'quit'}), undefined);
  assert.ok(performance.now() - before < 2100);
  assert.ok(!existsSync(join(f.workspace,'late.txt')));
  assert.equal(f.messages.at(-1).rows[0].status,'failed');
});

test('sandbox and invalid tool arguments fail closed', async t => {
  const f = await fixture(t, [hook('PreToolUse',reply({input:{command:{invalid:true}}}))]);
  const event = {toolName:'bash',input:{command:'true'}};
  assert.match((await f.handlers.tool_call(event)).reason,/validation/i);
  f.policy.windowsSandbox = {enabled:true};
  assert.match((await f.handlers.tool_call(event)).reason,/sandbox/i);
});

test('Pi desktop bridge runs all seven events, revalidates a rewrite and limits Stop to one follow-up', {timeout:45000}, async t => {
  const f = await fixture(t, [
    hook('SessionStart','echo start >> lifecycle'),
    hook('UserPromptSubmit',reply({text:'new question'})),
    hook('PreToolUse',reply({input:{path:'new.txt'}}), {tool:'^read$'}),
    hook('PostToolUse',reply({feedback:'after reading'})),
    hook('Stop','echo retry-once >&2; exit 2'),
    hook('PreCompact',reply({summary:'Custom hook summary'})),
    hook('SessionEnd','echo end >> lifecycle'),
  ]);
  writeFileSync(join(f.workspace,'new.txt'),'rewritten file');
  const agentDir = join(f.workspace,'agent');
  mkdirSync(agentDir);
  writeFileSync(join(agentDir,'settings.json'), JSON.stringify({compaction:{keepRecentTokens:1}}));
  const calls = [];
  const server = createServer(async (req,res) => {
    let body = '';
    for await (const chunk of req) body += chunk;
    calls.push(JSON.parse(body));
    const tool = calls.length === 1;
    const delta = tool ? {role:'assistant',tool_calls:[{index:0,type:'function',id:'call',
      function:{name:'read',arguments:'{"path":"old.txt"}'}}]} : {role:'assistant',content:'answer'};
    const frame = (delta, finish_reason) => 'data: ' + JSON.stringify({id:'fixture',object:'chat.completion.chunk',
      model:'fixture',created:1,choices:[{index:0,delta,finish_reason}]}) + '\n\n';
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.end(frame(delta,null) + frame({},tool?'tool_calls':'stop') + 'data: [DONE]\n\n');
  });
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs',import.meta.url));
  const child = spawn(process.execPath,[bridge],{windowsHide:true,stdio:'pipe'});
  const closed = once(child,'close');
  let error = '';
  child.stderr.on('data', chunk => error += chunk);
  const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const send = request => child.stdin.write(JSON.stringify(request) + '\n');
  t.after(async () => {
    if (child.exitCode === null) child.kill();
    await closed;
    server.closeAllConnections();
    server.close();
  });
  async function command(request) {
    send(request);
    const events = [];
    for (;;) {
      const line = await lines.next();
      assert.ok(!line.done,error);
      const event = JSON.parse(line.value);
      assert.notEqual(event.type,'error',event.message);
      assert.notEqual(event.type,'dialog','unexpected approval');
      if (event.type === 'done') return events;
      events.push(event);
    }
  }
  await command({type:'inspect',workspace:f.workspace,defaultCwd:f.workspace,userHooks:f.userHooks,agentDir,
    sessionDir:join(f.workspace,'sessions'),model:'fixture',models:[{id:'fixture'}],agent:{autoCompaction:false},
    gateway:'http://127.0.0.1:' + server.address().port + '/',token:'fixture'});
  assert.ok(!existsSync(join(f.workspace,'lifecycle')));
  const events = await command({type:'prompt',text:'old question',desktopComposer:true});
  assert.equal(calls.length,3,JSON.stringify(events.filter(e => e.type === 'hook_runs' || e.type === 'notice')));
  assert.match(JSON.stringify(calls[0].messages),/new question/);
  assert.match(JSON.stringify(calls[1].messages),/rewritten file/);
  assert.ok(events.some(e => e.type === 'notice' && e.source === 'user_hook' && /after reading/.test(e.message)));
  assert.match(JSON.stringify(calls[1].messages),/after reading/);
  assert.match(JSON.stringify(calls[2].messages),/retry-once/);
  const compact = await command({type:'compact'});
  assert.ok(compact.some(e => e.type === 'compaction_event' && e.summary === 'Custom hook summary'));
  send({type:'shutdown'});
  await closed;
  assert.equal(readFileSync(join(f.workspace,'lifecycle'),'utf8').replaceAll('\r',''),'start\nend\n');
});
