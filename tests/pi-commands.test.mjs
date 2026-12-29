import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, existsSync } from 'node:fs';
import { join } from 'node:path';
import { tmpdir } from 'node:os';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { fileURLToPath } from 'node:url';
import { commandWords, addMcpFromInput, removeMcpFromInput, createPiCommandController, piCommandsEnabled, redactMcpDiagnostic } from '../runtime/releases/coding-1.5.2/pi-commands.mjs';

test('retired command filters still govern the Pi operation', () => {
  const tool = 'run_pi_command', extension = 'builtin:pi-commands';
  const settings = (global, project = []) => ({
    getGlobalSettings: () => ({ extensions: global }),
    getProjectSettings: () => ({ extensions: project }),
  });
  assert.equal(piCommandsEnabled({}), true);
  for (const config of [
    { globalCoordinator: true }, { cowork: {} }, { pluginSessionPolicy: {} },
    { blockedTools: [tool] }, { sessionExtensions: { [extension]: false } },
    { piCapabilities: { preset: 'custom', custom: { tools: { [tool]: false } } } },
    { piCapabilities: { preset: 'custom', custom: { plugins: { [extension]: false } } } },
  ]) assert.equal(piCommandsEnabled(config), false);
  assert.equal(piCommandsEnabled({}, settings(['-' + extension])), false);
  assert.equal(piCommandsEnabled({}, settings(['!builtin:*'])), false);
  assert.equal(piCommandsEnabled({}, settings(['-' + extension], ['+' + extension])), true);
});

test('Cowork enables Pi commands through the role desktop-tool grant', () => {
  assert.equal(piCommandsEnabled({ cowork: { allowedTools: ['read'] } }), false);
  assert.equal(piCommandsEnabled({ cowork: { allowedTools: ['umeko_desktop'] } }), true);
});

test('Pi command tokenizer preserves quoted literals and never evaluates a shell', () => {
  assert.deepEqual(commandWords('pi mcp add test --env "KEY=${TOKEN}" -- node "a file.mjs"'), ['pi','mcp','add','test','--env','KEY=${TOKEN}','--','node','a file.mjs']);
  assert.deepEqual(commandWords('pi install "C:\\work\\package"'), ['pi','install','C:\\work\\package']);
  for (const command of ['pi list; echo nope', 'pi list | cat', 'pi list\npi install bad', 'pi install $(touch bad)', 'pi install "broken']) assert.throws(() => commandWords(command));
});

test('MCP command and JSON additions use the selected native scope and preserve existing servers', async () => {
  const root = mkdtempSync(join(tmpdir(),'umeko-mcp-add-'));
  const cwd = join(root,'project'), agentDir = join(root,'agent');
  mkdirSync(cwd);mkdirSync(agentDir);
  try {
    writeFileSync(join(agentDir,'mcp.json'), JSON.stringify({ autoEnableCodemode:false, mcpServers:{ previous:{url:'https://previous.invalid/mcp'} } }));
    await addMcpFromInput({cwd,agentDir,local:false,text:'pi mcp add added --local --url https://new.invalid/mcp'});
    let config = JSON.parse(readFileSync(join(agentDir,'mcp.json')));
    assert.equal(config.mcpServers.added.url,'https://new.invalid/mcp');
    assert.ok(config.mcpServers.previous);assert.equal(config.autoEnableCodemode,false);
    assert.equal(existsSync(join(cwd,'.pi/mcp.json')),false);
    await addMcpFromInput({cwd,agentDir,local:true,text:'pi mcp add tools -- node "file with space.mjs" --local'});
    config=JSON.parse(readFileSync(join(cwd,'.pi/mcp.json')));
    assert.deepEqual(config.mcpServers.tools.args,['file with space.mjs','--local']);
    await addMcpFromInput({cwd,agentDir,local:true,text:JSON.stringify({mcpServers:{another:{url:'https://other.invalid/mcp'}}})});
    const previous=readFileSync(join(cwd,'.pi/mcp.json'),'utf8');
    assert.ok(JSON.parse(previous).mcpServers.tools);
    await assert.rejects(addMcpFromInput({cwd,agentDir,local:true,text:JSON.stringify({mcpServers:{bad:{command:42},good:{url:'https://good.invalid'}}})}));
    assert.equal(readFileSync(join(cwd,'.pi/mcp.json'),'utf8'),previous);
    await assert.rejects(addMcpFromInput({cwd,agentDir,local:false,text:'pi install unrelated'}));
  } finally {rmSync(root,{recursive:true,force:true});}
});

test('reload and compaction requested by a tool wait for the same native session to finish', async () => {
  const calls=[], entries=[], notices=[];
  const session={isIdle:false,sessionManager:{getSessionId:()=> 'current-session',getSessionFile:()=>'/current/history.jsonl',getCwd:()=>'/current/workspace',appendCustomEntry:(kind,data)=>entries.push({kind,data})},extensionRunner:{getRegisteredCommands:()=>[],getCommand:()=>null},getContextUsage:()=>({tokens:42}),compact:async instructions=>{calls.push(['compact',instructions]);return {tokensBefore:42};}};
  const controller=createPiCommandController({getRuntime:()=>({session}),getConfig:()=>({agentDir:'/current/agent'}),reload:async target=>{assert.equal(target,session);calls.push(['reload']);},notify:message=>notices.push(message)});
  const queued=await controller.run('/reload',{toolCallId:'reload-call'});
  assert.equal(queued.status,'queued');assert.equal(queued.sessionId,'current-session');assert.equal(calls.length,0);
  await controller.run('/compact preserve decisions',{toolCallId:'compact-call'});
  session.isIdle=true;await controller.flush();
  assert.deepEqual(calls,[['reload'],['compact','preserve decisions']]);
  assert.equal(entries.length,2);assert.ok(entries.every(e=>e.data.status==='completed'));
  assert.equal(notices.length,2);
  assert.equal((await controller.run('/session')).workspace,'/current/workspace');
  await assert.rejects(controller.run('/imaginary-command'));
});

test('MCP preview recognizes the supported forms without writing configuration', async () => {
  const root = mkdtempSync(join(tmpdir(), 'umeko-mcp-preview-'));
  const input = { cwd: root, agentDir: join(root, 'agent'), check: true };
  try {
    for (const [text, name, expected] of [
      ['{"mcpServers":{"sample":{"command":"node","args":["server.mjs"]}}}', '', {command:'node',args:['server.mjs']}],
      ['"sample": {"url":"https://e.invalid/mcp"}', '', {url:'https://e.invalid/mcp'}],
      ['{"command":"node","args":["server.mjs"]}', 'sample', {command:'node',args:['server.mjs']}],
      ['{"servers":{"sample":{"url":"https://e.invalid/mcp"}}}', '', {url:'https://e.invalid/mcp'}],
      ['{"mcp":{"sample":{"type":"local","command":["node","server.mjs"],"timeout":12000}}}', '', {command:'node',args:['server.mjs'],timeout:12}],
      ['pi mcp add sample --local -- node server.mjs', '', {command:'node',args:['server.mjs']}],
      ['// quoted URLs are preserved\n{"sample":{"url":"https://e.invalid/mcp",},}', '', {url:'https://e.invalid/mcp'}],
    ]) {
      const preview = await addMcpFromInput({...input,text,name});
      assert.equal(preview.entries[0].name, 'sample');
      assert.deepEqual(preview.entries[0].config, expected);
    }
    for (const [text, code] of [
      ['{"command":"npx","args":["-y","@example/server-sample@1.0.0"]}', 'name-required'],
      ['{"x":{"type":"sse","url":"https://e.invalid/sse"}}', 'sse'],
      ['{"x":{"command":"npx -y server-sample"}}', 'command-args'],
      ['{"x":{"url":"https://e.invalid","headers":{"x":"${input:key}"}}}', 'vscode-input'],
      ['{"x":{"command":"node","env":{"TOKEN":"${UMEKO_MCP_TEST_UNSET}"}}}', 'missing-env'],
      ['{\n"x": }', 'syntax'],
    ]) {
      await assert.rejects(addMcpFromInput({...input,text}), error => {
        assert.equal(error.issue.code, code);
        if (code === 'syntax') assert.equal(error.issue.line, 2);
        if (code === 'name-required') assert.equal(error.issue.suggestion, 'sample');
        return true;
      });
    }
    assert.equal(existsSync(input.agentDir), false);
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test('MCP replacement requires an unchanged preview and normalized names cannot collide', async () => {
  const root = mkdtempSync(join(tmpdir(), 'umeko-mcp-replace-'));
  const agentDir = join(root,'agent'), cwd = join(root,'project'), path = join(agentDir,'mcp.json');
  mkdirSync(agentDir); mkdirSync(cwd);
  const input = { cwd, agentDir, text: '{"memory":{"url":"https://new.invalid/mcp"}}' };
  const original = JSON.stringify({mcpServers:{memory:{url:'https://old.invalid/mcp'},'a-b':{command:'node'}}});
  writeFileSync(path, original);
  try {
    const preview = await addMcpFromInput({...input, check:true});
    assert.deepEqual(preview.conflicts, [{name:'memory',before:{url:'https://old.invalid/mcp'}}]);
    await assert.rejects(addMcpFromInput(input), error => error.issue.code === 'duplicate-global');
    await assert.rejects(addMcpFromInput({...input,text:'{"a_b":{"command":"node"}}'}), error => error.issue.code === 'namespace');
    const project = await addMcpFromInput({...input,local:true,check:true});
    assert.deepEqual(project.issues, [{code:'shadow',name:'memory'}]);
    assert.equal(readFileSync(path,'utf8'), original);
    writeFileSync(path, original + '\n');
    await assert.rejects(addMcpFromInput({...input,replace:true,snapshot:preview.snapshot}), error => error.issue.code === 'changed');
    const updated = await addMcpFromInput({...input,check:true});
    await addMcpFromInput({...input,replace:true,snapshot:updated.snapshot});
    assert.deepEqual(JSON.parse(readFileSync(path,'utf8')).mcpServers, {memory:{url:'https://new.invalid/mcp'},'a-b':{command:'node'}});
  } finally { rmSync(root, { recursive: true, force: true }); }
});

test('MCP removal changes only the explicit scope, preserving other entries', async () => {
  const cwd = mkdtempSync(join(tmpdir(), 'umeko-mcp-remove-'));
  const agentDir = join(cwd, 'agent'), global = join(agentDir, 'mcp.json'), project = join(cwd, '.pi/mcp.json');
  try {
    mkdirSync(agentDir);
    mkdirSync(join(cwd, '.pi'));
    const globalConfig = {mcpServers: {example: {command: 'node'}, keep: {command: 'node'}}};
    writeFileSync(global, JSON.stringify(globalConfig));
    writeFileSync(project, JSON.stringify({mcpServers: {example: {command: 'uvx'}, local: {command: 'node'}}}));
    await removeMcpFromInput({cwd, agentDir, local: true, name: 'example'});
    assert.deepEqual(JSON.parse(readFileSync(project, 'utf8')).mcpServers, {local: {command: 'node'}});
    assert.deepEqual(JSON.parse(readFileSync(global, 'utf8')), globalConfig);
    await assert.rejects(removeMcpFromInput({cwd, agentDir, local: true, name: 'example'}),
      error => error.issue.code === 'changed');
    await removeMcpFromInput({cwd, agentDir, local: false, name: 'example'});
    assert.deepEqual(JSON.parse(readFileSync(global, 'utf8')).mcpServers, {keep: {command: 'node'}});
  } finally {
    rmSync(cwd, {recursive: true, force: true});
  }
});

test('MCP probe diagnostics mask literal credentials and URL query strings', () => {
  const key = 'pinned-fake-key-11223344';
  assert.equal(redactMcpDiagnostic(`HTTP https://e.invalid/mcp?token=hidden returned ${key}`,
    [{config:{headers:{Authorization:`Bearer ${key}`}}}]), 'HTTP https://e.invalid/mcp?•••• returned ••••');
});

test('native MCP probes classify stdio, OAuth challenges and rejected credentials without writing', {timeout: 20000}, async () => {
  const root = mkdtempSync(join(tmpdir(), 'umeko-mcp-probe-'));
  const agentDir = join(root,'agent');
  const secret = 'test-only-authorization-1234';
  const server = createServer((request, response) => {
    response.writeHead(401, {'WWW-Authenticate': 'Bearer'});
    response.end(request.headers.authorization || 'Sign-in required');
  });
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
  const url = `http://127.0.0.1:${server.address().port}/mcp`;
  const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url));
  const fixture = fileURLToPath(new URL('./fixtures/cowork-mcp-server.mjs', import.meta.url));
  const config = {
    reachable: {command:process.execPath, args:[fixture]},
    oauth: {url},
    rejected: {url, headers:{Authorization:`Bearer ${secret}`}},
    bad: {command:process.execPath, args:['-e','console.error(process.env.FIXTURE_KEY); process.exit(1)'], env:{FIXTURE_KEY:secret}},
  };
  try {
    const events = await new Promise((resolve, reject) => {
      const child = spawn(process.execPath, [bridge, '--mcp-check-add'], { cwd:root, windowsHide:true });
      let output='', stderr='';
      child.stdout.on('data', data=>output+=data);
      child.stderr.on('data', data=>stderr+=data);
      child.on('error',reject);
      child.on('close', code=>code ? reject(new Error(stderr || output)) : resolve(output.trim().split('\n').map(line => JSON.parse(line))));
      child.stdin.end(JSON.stringify({cwd:root, agentDir, text:JSON.stringify(config), progress:true}));
    });
    const payload = events.pop();
    assert.deepEqual(events.shift().progress, Object.keys(config).map(name => ({ name, state: 'connecting', count: 0 })));
    assert.equal(events.length, Object.keys(config).length);
    assert.deepEqual(events.flatMap(event => event.progress).sort((a,b)=>a.name.localeCompare(b.name)),
      [...payload.probes].sort((a,b)=>a.name.localeCompare(b.name)));
    assert.ok(!JSON.stringify(events).includes(secret));
    assert.deepEqual(payload.probes.map(({name,state,count})=>[name,state,count]), [
      ['reachable','connected',2], ['oauth','needs-auth',0], ['rejected','failed',0], ['bad','failed',0],
    ]);
    assert.ok(payload.probes.at(-1).detail.includes('••••'));
    assert.ok(!JSON.stringify(payload.probes).includes(secret));
    assert.equal(existsSync(agentDir), false);
  } finally {
    await new Promise(done=>server.close(done));
    rmSync(root, {recursive:true,force:true});
  }
});

test('queued commands are cancelled and never applied to a different session', async () => {
  let id='first', calls=0;
  const session={isIdle:false,sessionManager:{getSessionId:()=>id,getCwd:()=>'/workspace',getSessionFile:()=>'/history'},extensionRunner:{getCommand:()=>null}};
  const controller=createPiCommandController({getRuntime:()=>({session}),getConfig:()=>({agentDir:'/agent'}),reload:async()=>calls++,notify:()=>{}});
  await controller.run('/reload');controller.clear();await controller.flush();assert.equal(calls,0);
  await controller.run('/reload');id='second';await controller.flush();assert.equal(calls,0);
});
