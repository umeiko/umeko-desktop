import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdir, mkdtemp, rm, writeFile} from 'node:fs/promises';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {desktopActions, supportsDisplays, localComputerUseSession, registerComputerUse, resolveComputerUseEntry} from '../runtime/computer-use.mjs';

const entry = fileURLToPath(new URL('./fixtures/computer-use-engine.mjs', import.meta.url));
function harness(t, confirm, canRun = () => true, register = registerComputerUse) {
  let tool, end;
  const pi = {
    registerTool(value) { tool = value; },
    on(name, callback) {
      if (name === 'model_select') return;
      if (name === 'agent_end') end = callback;
      else { assert.equal(name, 'session_shutdown'); t.after(callback); }
    },
  };
  register(pi, {entry, language:()=>'zh', canRun});
  assert.equal(tool.exposure, 'model-only');
  assert.equal(tool.executionMode, 'sequential');
  assert.equal(tool.annotations.readOnlyHint, false);
  const run = (args, signal, hasUI = true) => tool.execute('test', args, signal, null, {hasUI, ui:{confirm}});
  run.end = () => end();
  return run;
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
  for (const [platform, env] of [['win32', {}], ['linux', {DISPLAY:':1', XDG_SESSION_TYPE:'x11'}]]) {
    const guidance = desktopActions(platform, env, true);
    assert.match(guidance, /Use your vision first.*win\.screenshot.*win\.click.*win\.pressKey.*win\.tree/);
    assert.match(guidance, /cua\.listDisplays.*cua\.getDisplay.*screen\.click.*screen\.typeText.*screen\.pressKey/);
    assert.doesNotMatch(guidance, /win\.readScreen|screen\.readScreen/);
  }
  const mac = desktopActions('darwin');
  const visual = desktopActions('darwin', {}, true);
  assert.ok(visual.includes('inspect(await win.screenshot())'));
  assert.ok(visual.indexOf('win.screenshot') < visual.indexOf('win.readScreen'));
  assert.ok(visual.indexOf('win.click(') < visual.indexOf('win.tree'));
  assert.doesNotMatch(desktopActions('linux', {WAYLAND_DISPLAY:'1'}, true), /win.screenshot/);
  assert.ok(mac.includes('await win.click([x,y])'));
  assert.doesNotMatch(mac, /manual confirmation/);
  assert.match(mac, /win\.readScreen/);
  assert.ok(mac.indexOf("win.readScreen") < mac.indexOf("win.screenshot"));
  assert.match(mac, /win\.title is a string/);
  assert.match(mac, /win\.focus\?\.\(\)/);
  assert.match(mac, /win\.clickText/);
  assert.match(mac, /cua\.listDisplays.*screenshotSize/);
  assert.match(mac, /cua\.getDisplay/);
  assert.match(mac, /screen\.clickText/);
  assert.match(desktopActions('win32', {}), /getDisplay/);
  assert.doesNotMatch(desktopActions('linux', {DISPLAY:':1', WAYLAND_DISPLAY:'wayland-0'}), /getDisplay/);
  assert.equal(supportsDisplays('linux', {}), false);
  assert.equal(supportsDisplays('linux', {DISPLAY:':1'}), true);
  assert.equal(supportsDisplays('win32', {}), true);
  for (const name of ['win.scroll', 'win.typeText', 'win.pressKey', 'cua.wait']) assert.ok(mac.includes(name));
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
  assert.ok(localComputerUseSession({terminalOwned:true,acpSession:true}, false));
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

test('an approval timeout leaves computer use undecided instead of locking the session', async t => {
  let asks = 0;
  const run = harness(t, async () => {
    if (++asks === 1) throw Object.assign(new Error('approval timeout'), {code:'UMEKO_APPROVAL_TIMEOUT'});
    return true;
  });
  await assert.rejects(run({code:'editor:1'}), /approval timeout/);
  assert.equal((await run({code:'editor:1'})).content[1].mimeType, 'image/png');
  assert.equal(asks, 2);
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

test('model selection refreshes guidance without forgetting Stop or session consent', async t => {
  const events = {};
  let tool, auto = true, asks = 0;
  registerComputerUse({registerTool(value) { tool = value; }, on(name, handler) { events[name] = handler; }},
    {entry, model:{input:['text']}, language:()=> 'en', canRun:()=>true, autoApprove:()=>auto});
  t.after(events.session_shutdown);
  const run = code => tool.execute('test', {code}, undefined, null,
    {hasUI:true, ui:{confirm() { asks++; return true; }}});
  assert.doesNotMatch(tool.description, /Use your vision first/);
  events.model_select({model:{input:['text','image']}});
  assert.equal(tool.description.includes('Use your vision first'), desktopActions(undefined, undefined, true).includes('Use your vision first'));
  await run('session-control');
  assert.equal(asks, 0);
  auto = false;
  await run('session-control');
  assert.equal(asks, 1);
  events.model_select({model:{input:['text']}});
  assert.doesNotMatch(tool.description, /Use your vision first/);
  await run('session-control');
  assert.equal(asks, 1);
  auto = true;
  await assert.rejects(run('native-stop'), /Stopped by user/);
  await assert.rejects(run('session-control'), /DENIED/);
});

test('display grant is a host decision tied to explicit session consent', async t => {
  const approvals = [];
  const run = harness(t, (title, detail, options) => { approvals.push({title,detail,options}); return true; });
  const expected = supportsDisplays() ? 'display' : 'window';
  const check = async () => (await run({code:'display-grant'})).content[0].text;
  assert.equal(await check(), expected);
  assert.equal(await check(), expected);
  assert.equal(approvals.length, 1);
  assert.equal(approvals[0].options.desktopOnly, true);
  if (expected === 'display') {
    assert.match(approvals[0].title, /整屏/);
    assert.match(approvals[0].detail, /显示器.*桌面.*发送给当前模型/);
  }
  await run({reset:true});
  assert.equal(await check(), expected);
  assert.equal(approvals.length, 2);
  await assert.rejects(harness(t, () => false)({code:'display-grant'}), /DENIED/);
});

test('agent_end dismisses only negotiated activity, preserving engine state and consent', async t => {
  let asks = 0;
  const run = harness(t, () => { asks++; return true; });
  run.end();
  await run({code:'legacy-app'});
  run.end();
  assert.match((await run({code:'legacy-app'})).content[0].text, /retained/);
  await run({code:'continuous'});
  await run({code:'continuous'});
  run.end();
  run.end();
  assert.equal((await run({code:'ended'})).content[0].text, '1');
  assert.match((await run({code:'legacy-app'})).content[0].text, /retained/);
  assert.equal(asks, 1);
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
    models:[{id:'fixture', input:['text','image']}, {id:'plain', input:['text']}], model:'fixture', agent:{autoCompaction:false},
    computerUseEntry:entry, permissionMode:'ask', dangerousAllowed:true, mcpEnv:{UMEKO_CUA_ENTRY:'should-not-override'}});
  const tool = inspected.findLast(event=>event.type==='state').resources.toolCatalog.find(t=>t.name==='computer_use');
  assert.equal(tool?.owner, 'builtin:umeko-control');
  const prompt = {type:'prompt', text:'Test the adapter.', desktopComposer:true};
  const first = await command(prompt, true);
  const description = requests[0].tools.find(t=>t.function.name==='computer_use').function.description;
  assert.ok(description.includes(desktopActions(undefined, undefined, true)));
  assert.equal(first.filter(event=>event.type==='ui_request').length, 1, JSON.stringify(first.filter(e=>e.type==='tool')));
  assert.match(first.find(event=>event.type==='ui_request').detail, /session|会话/i);
  assert.equal(first.find(event=>event.type==='ui_request').desktopOnly, true);
  assert.match(JSON.stringify(requests[1].messages), /data:image\/png;base64/);
  const again = await command({...prompt, model:'plain'}, false);
  const textOnly = requests[2].tools.find(t => t.function.name === 'computer_use').function.description;
  assert.ok(textOnly.includes(desktopActions(undefined, undefined, false)));
  assert.ok(!again.some(event=>event.type==='ui_request'));
  assert.match(JSON.stringify(requests[3].messages), /retained editor:1/);
  await command({type:'new', model:'fixture'});
  const second = await command(prompt, false);
  assert.equal(second.filter(event=>event.type==='ui_request').length, 1);
  assert.match(JSON.stringify(requests[5].messages), /Access denied/);
  const automated = await command({...prompt, desktopComposer:false}, true);
  assert.ok(!automated.some(event => event.type === 'ui_request'));
  assert.match(JSON.stringify(requests[7].messages), /interactive local main chat/);
  await command({type:'new', model:'fixture'});
  const automatic = await command({...prompt, computerUseAutoApprove:true}, false);
  assert.ok(!automatic.some(event => event.type === 'ui_request'));
  assert.match(JSON.stringify(requests[9].messages), /data:image\/png;base64/);
  const afterDisable = await command(prompt, false);
  assert.equal(afterDisable.filter(event => event.type === 'ui_request').length, 1);
});

test('desktop guidance advertises only available Windows controls', async t => {
  const root = await mkdtemp(join(tmpdir(), 'umeko-capabilities-'));
  t.after(() => rm(root, {recursive:true,force:true}));
  await mkdir(join(root,'dist'));
  for (const version of ['legacy','taskbar','openApp','numbered','direct']) {
    const enabled = version !== 'legacy';
    const direct = version === 'direct';
    const numbered = version === 'numbered' || direct;
    const openApp = version === 'openApp' || numbered;
    const umekoFeatures = {captureAfterClick:true,windowsTaskbar:enabled,windowsForms:enabled,openApp,windowsReadScreen:numbered,windowsRegion:enabled,windowsDirectInput:direct};
    await writeFile(join(root,'package.json'), JSON.stringify({name:'umeko-cua',umekoFeatures}));
    let tool;
    registerComputerUse({registerTool(v){ tool = v; }, on(){}}, {entry:join(root,'dist','cli.js')});
    for (const term of ['s.taskbar()', 'win.fill(', 'win.choose(', 'win.setChecked('])
      assert.equal(tool.description.includes(term),enabled && process.platform==='win32');
    assert.equal(tool.description.includes('cua.openApp('),openApp && process.platform==='win32');
    // macOS also exposes readScreen for OCR, without the Windows numbered controls.
    assert.equal(tool.description.includes('win.readScreen()'),
      process.platform === 'darwin' || (numbered && process.platform === 'win32'));
    for (const term of ['win.click(3)', 'win.click(id)', 'win.zoom('])
      assert.equal(tool.description.includes(term), numbered && process.platform==='win32');
    if (enabled && process.platform === 'win32') {
      assert.equal(tool.description.includes('without screenshots or UIA'),direct);
      assert.equal(tool.description.includes('{x,y,raw:true}'),direct);
      assert.equal(tool.description.includes('once per frame'),!direct);
      if (direct) assert.doesNotMatch(tool.description,/Recheck focus|focus loss|before each/);
      assert.ok(tool.description.length < 1600);
      assert.doesNotMatch(tool.description,/SearchHost|SearchApp|queryVerified|inspect\(buttons\)/);
    }
  }
});
