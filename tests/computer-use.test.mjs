import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp, rm} from 'node:fs/promises';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {desktopActions, localComputerUseSession, registerComputerUse, resolveComputerUseEntry} from '../runtime/computer-use.mjs';

const entry = fileURLToPath(new URL('./fixtures/computer-use-engine.mjs', import.meta.url));
function harness(t, confirm, canRun = () => true, register = registerComputerUse) {
  let tool;
  const pi = {
    registerTool(value) { tool = value; },
    on(name, callback) { assert.equal(name, 'session_shutdown'); t.after(callback); },
  };
  register(pi, {entry, language:()=>'zh', canRun});
  assert.equal(tool.exposure, 'model-only');
  assert.equal(tool.executionMode, 'sequential');
  assert.equal(tool.annotations.readOnlyHint, false);
  return (args, signal, hasUI = true) => tool.execute('test', args, signal, null, {hasUI, ui:{confirm}});
}

test('desktop guidance distinguishes Wayland, X11 and macOS input', () => {
  assert.match(desktopActions('win32', {}), /win.click/);
  assert.match(desktopActions('linux', {DISPLAY:':1'}), /win.click/);
  for (const extra of [{XDG_SESSION_TYPE:'wayland'}, {WAYLAND_DISPLAY:'wayland-0'}]) {
    const actions = desktopActions('linux', {DISPLAY:':1', ...extra});
    assert.match(actions, /AT-SPI/);
    assert.doesNotMatch(actions, /win\.(click|pressKey|screenshot)/);
  }
  assert.match(desktopActions('darwin'), /Accessibility/);
  const mac = desktopActions('darwin');
  assert.ok(mac.includes('inspect(await win.screenshot())'));
  assert.ok(mac.includes('await win.click([x,y])'));
  assert.doesNotMatch(mac, /manual confirmation/);
  assert.match(mac, /win\.readScreen/);
  assert.match(mac, /win\.clickText/);
  assert.doesNotMatch(mac, /win\.(typeText|pressKey)/);
});

test('the engine receives the launching desktop session even after MCP settings change', async t => {
  const keys = ['XDG_SESSION_TYPE', 'AT_SPI_BUS_ADDRESS'];
  const saved = keys.map(key => process.env[key]);
  try {
    process.env.XDG_SESSION_TYPE = 'wayland';
    process.env.AT_SPI_BUS_ADDRESS = 'unix:path=/fixture/atspi';
    const runtime = await import('../runtime/computer-use.mjs?desktop-env');
    process.env.XDG_SESSION_TYPE = 'x11';
    process.env.AT_SPI_BUS_ADDRESS = 'untrusted';
    const run = harness(t, () => true, () => true, runtime.registerComputerUse);
    assert.equal((await run({code:'desktop-env'})).content[0].text, 'desktop env preserved');
  } finally {
    keys.forEach((key, i) => {
      if (saved[i] === undefined) delete process.env[key];
      else process.env[key] = saved[i];
    });
  }
});

test('only a configured local main chat is eligible', async t => {
  assert.equal(resolveComputerUseEntry(entry), entry);
  for (const invalid of [undefined, '', './dist/cli.js', dirname(entry), entry+'.missing.js']) {
    assert.equal(resolveComputerUseEntry(invalid), undefined);
  }
  assert.ok(localComputerUseSession({}, false));
  assert.ok(localComputerUseSession({computerUseEnabled:true}, false));
  assert.equal(localComputerUseSession({computerUseEnabled:false}, false), false);
  assert.ok(!localComputerUseSession({}, true));
  for (const input of [{remoteWorkspace:{}}, {agent:{safeMode:true}}, {windowsSandbox:{enabled:true}},
    {globalCoordinator:true}, {pluginSessionPolicy:{}}, {terminalOwned:true}, {cowork:{fullTools:true}},
    {imChannel:true}, {externalPi:true}]) assert.equal(localComputerUseSession(input, false), false);
  const run = harness(t, () => true);
  await assert.rejects(run({code:'test'}, undefined, false), /interactive/);
  await assert.rejects(run({code:'test', reset:true}), /never both/);
  await assert.rejects(run({}), /Provide code/);
  await assert.rejects(harness(t, () => true, () => false)({code:'test'}), /interactive/);
});

test('grants belong to one desktop session across apps, require strict consent and expire on reset', async t => {
  const approvals = [];
  const run = harness(t, (title, detail) => { approvals.push([title, detail]); return true; });
  const result = await run({code:'editor:1'});
  assert.match(approvals[0][0], /允许/);
  assert.match(approvals[0][1], /此会话切换应用时不再询问/);
  assert.equal(result.content[1].mimeType, 'image/png');
  assert.match(result.content[1].data, /^iVBOR/);
  assert.match((await run({code:'editor:1'})).content[0].text, /retained/);
  assert.equal(approvals.length, 1);
  await run({code:'editor:2'});
  assert.equal(approvals.length, 1);
  let asks = 0;
  const denied = harness(t, () => { asks++; return 'true'; });
  await assert.rejects(denied({code:'editor:1'}), /DENIED/);
  await assert.rejects(denied({code:'editor:2'}), /DENIED/);
  assert.equal(asks, 1);
  assert.match((await run({reset:true})).content[0].text, /reset complete/);
  await run({code:'editor:1'});
  assert.equal(approvals.length, 2);
});

test('session grants are negotiated, Stop revokes consent until reset', async t => {
  let asks = 0;
  const run = harness(t, () => { asks++; return true; });
  await run({code:'session-control'});
  await run({code:'legacy-app'});
  await assert.rejects(run({code:'native-stop'}), /Stopped by user/);
  await assert.rejects(run({code:'session-control'}), /DENIED/);
  assert.equal(asks, 1);
  await run({reset:true});
  await run({code:'session-control'});
  assert.equal(asks, 2);
});

test('interrupt, timeout and protocol failure discard the process and clear an outstanding prompt', async t => {
  const controller = new AbortController();
  const shown = Promise.withResolvers();
  let asks = 0;
  const run = harness(t, (_title, _detail, {signal}) => {
    if (++asks > 1) return true;
    shown.resolve(signal);
    return new Promise(resolve => signal.addEventListener('abort', () => resolve(true)));
  });
  const pid = async () => (await run({code:'pid'})).content[0].text;
  const blocked = run({code:'app'}, controller.signal);
  const dialog = await shown.promise;
  controller.abort();
  await assert.rejects(blocked, /cancelled/);
  assert.ok(dialog.aborted);
  const before = await pid();
  await assert.rejects(run({code:'bad-id'}), /Invalid/);
  assert.notEqual(await pid(), before);
  assert.equal(asks, 2);
  await assert.rejects(run({code:'oversized'}), /oversized/);
  assert.match((await run({reset:true})).content[0].text, /already reset/);
  await assert.rejects(run({code:'hang', timeoutMs:100}), /timed out/);
  assert.match((await run({reset:true})).content[0].text, /already reset/);
});

test('prepared Pi routes desktop consent, screenshots and session changes through real tool calls', {timeout:60000}, async t => {
  const dir = await mkdtemp(join(tmpdir(), 'umeko-cua-'));
  const requests = [];
  const server = createServer(async (req, res) => {
    let raw = '';
    for await (const part of req) raw += part;
    const body = JSON.parse(raw);
    requests.push(body);
    const use = requests.length % 2 === 1;
    const delta = use ? {role:'assistant', tool_calls:[{index:0, id:'call-'+requests.length, type:'function',
      function:{name:'computer_use', arguments:JSON.stringify({code:'editor:1'})}}]} : {role:'assistant', content:'done'};
    res.writeHead(200, {'Content-Type':'text/event-stream'});
    const data = (delta, finish_reason) => 'data: ' + JSON.stringify({choices:[{index:0, delta, finish_reason}]}) + '\n\n';
    res.end(data(delta, null) + data({}, use ? 'tool_calls' : 'stop') + 'data: [DONE]\n\n');
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs', import.meta.url));
  const child = spawn(process.execPath, [bridge], {cwd:dir, windowsHide:true, env:{
    ...process.env, UMEKO_CUA_ENTRY:'', UMEKO_TEST_PRIVATE:'test-only',
  }});
  let errors = '';
  child.stderr.on('data', chunk => errors += chunk);
  const lines = createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const send = message => child.stdin.write(JSON.stringify(message)+'\n');
  t.after(async () => {
    if (child.exitCode === null) {
      send({type:'shutdown'});
      await once(child, 'exit');
    }
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, {recursive:true, force:true, maxRetries:5});
  });
  async function command(input, answer) {
    send(input);
    const events = [];
    for (;;) {
      const row = await lines.next();
      assert.ok(!row.done, errors);
      const event = JSON.parse(row.value);
      events.push(event);
      if (event.type === 'ui_request') send({type:'ui_response', id:event.id, value:answer});
      if (event.type === 'done') break;
    }
    assert.deepEqual(events.filter(event => event.type === 'error'), [], errors);
    return events;
  }
  const inspected = await command({type:'inspect', gateway:'http://127.0.0.1:'+server.address().port+'/', token:'fixture',
    workspace:dir, defaultCwd:dir, agentDir:join(dir,'agent'), sessionDir:join(dir,'sessions'),
    models:[{id:'fixture', input:['text','image']}], model:'fixture', agent:{autoCompaction:false},
    computerUseEntry:entry, permissionMode:'ask', dangerousAllowed:true, mcpEnv:{UMEKO_CUA_ENTRY:'should-not-override'}});
  const tool = inspected.findLast(event=>event.type==='state').resources.toolCatalog.find(t=>t.name==='computer_use');
  assert.equal(tool?.owner, 'builtin:umeko-control');
  const prompt = {type:'prompt', text:'Test the adapter.', desktopComposer:true};
  const first = await command(prompt, true);
  assert.ok(requests[0].tools.some(t=>t.function.name==='computer_use'));
  assert.equal(first.filter(event=>event.type==='ui_request').length, 1, JSON.stringify(first.filter(e=>e.type==='tool')));
  assert.match(first.find(event=>event.type==='ui_request').detail, /session|会话/i);
  assert.equal(first.find(event=>event.type==='ui_request').desktopOnly, true);
  assert.match(JSON.stringify(requests[1].messages), /data:image\/png;base64/);
  const again = await command(prompt, false);
  assert.ok(!again.some(event=>event.type==='ui_request'));
  assert.match(JSON.stringify(requests[3].messages), /retained editor:1/);
  await command({type:'new', model:'fixture'});
  const second = await command(prompt, false);
  assert.equal(second.filter(event=>event.type==='ui_request').length, 1);
  assert.match(JSON.stringify(requests[5].messages), /Access denied/);
  const automated = await command({...prompt, desktopComposer:false}, true);
  assert.ok(!automated.some(event => event.type === 'ui_request'));
  assert.match(JSON.stringify(requests[7].messages), /interactive local main chat/);
});
