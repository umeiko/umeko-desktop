import test from 'node:test';
import assert from 'node:assert/strict';
import { registerBrowserUse, browserUseAvailable } from '../runtime/browser-use.mjs';

const ref = 'b0123456789abcdef_0';
const url = 'https://example.org/books';
const page = {ok:true, tabId:'t1', url, title:'Books'};
const snapshot = {action:'snapshot', tabId:'t1'};
const click = {action:'click', tabId:'t1', ref};
const response = { ...page, text:'Reading list', elements:[{ref,role:'button',name:'Add',context:'Book A'}] };
const start = {action:'diagnostics', tabId:'t1', mode:'start'};
const read = {...start, mode:'read'};
const diagnostics = {ok:true, tabId:'t1', active:true, entries:[], truncated:false};
const record = {seq:1, time:1758000000000, kind:'console', type:'warn', message:'Page data only'};

function setup(overrides = {}) {
  let tool;
  const hooks = {}, approvals = [], events = [];
  const state = {turn:'turn1', policy:{available:true}, allow:true, ...overrides};
  const ctx = {hasUI:true, ui:{confirm: async (title, detail, options) => {
    approvals.push({title, detail, options});
    return state.allow;
  }}};
  const adapter = registerBrowserUse({registerTool: value => {tool = value;}, on:(key, cb) => {hooks[key] = cb;}}, {
    emit(event) {
      events.push(event);
      if (event.type === 'browser_request' && !state.hold) {
        const result = state.result ?? (event.params.action === 'snapshot' ? response : page);
        queueMicrotask(() => adapter.receive({id:event.id, result}));
      }
    },
    currentTurn:() => state.turn, language:() => 'zh', policy:() => state.policy, timeoutMs:200, granted:state.granted,
    onConsent:state.onConsent,
  });
  return {tool, adapter, ctx, state, events, approvals, hooks,
    use:(args, signal) => tool.execute('test', args, signal, undefined, ctx)};
}

test('browser permission is desktop-only, reused for every action in the same chat', async () => {
  const {tool,use,approvals,events,hooks,state} = setup();
  assert.equal(tool.exposure, 'model-only');
  assert.equal(tool.executionMode, 'sequential');
  await use({action:'open',url});
  const result = await use(snapshot);
  assert.deepEqual(JSON.parse(result.content[0].text), response);
  await use(click);
  assert.equal(approvals.length, 1);
  assert.ok(approvals[0].options.desktopOnly);
  assert.match(approvals[0].detail, /切换会话后仍可在后台操作网页/);
  assert.match(approvals[0].detail, /只需授权一次.*点击、填写、选择和按键/);
  assert.equal(events.filter(e => e.type === 'browser_granted').length, 1);
  assert.deepEqual(events.at(-1).params, {...click,url});
  await use({...click, action:'fill', text:'1871'});
  await use({...click, action:'press', key:'Enter'});
  state.result = {...page,navigated:true};
  await use(click);
  await assert.rejects(use(click), /fresh snapshot/);
  state.result = undefined;
  await use(snapshot);
  hooks.agent_end();
  assert.equal(events.at(-1).type,'browser_end');
  state.turn = 'turn2';
  await assert.rejects(use(click), /fresh snapshot/);
  await use(snapshot);
  await use({...click, action:'press', key:'Enter'});
  await use(snapshot);
  await use({...click, action:'select', value:'x'});
  await use({action:'open',url:'https://example.com/'});
  assert.equal(approvals.length,1);
  hooks.session_shutdown();
  const other = setup();
  await other.use(snapshot);
  assert.equal(other.approvals.length,1);
});

test('reloading tools in place retains the grant and cannot restore a revoked one', async () => {
  const session = {onConsent: value => { session.granted = value; }};
  const original = setup(session);
  await original.use(snapshot);
  original.hooks.session_shutdown();
  const reloaded = setup(session);
  await reloaded.use(snapshot);
  assert.equal(reloaded.approvals.length,0);
  reloaded.adapter.revoke();
  reloaded.hooks.session_shutdown();
  const again = setup(session);
  await again.use(snapshot);
  assert.equal(again.approvals.length,1);
});

test('resuming a granted chat and interrupting the turn preserve consent until explicit revocation', async () => {
  const {use,approvals,adapter,state,events} = setup({granted:true});
  await use(snapshot);
  await use(click);
  adapter.interrupt();
  await assert.rejects(use(snapshot), /stopped/);
  state.turn = 'resume';
  await use(snapshot);
  await use(click);
  assert.equal(approvals.length,0);
  assert.ok(!events.some(e => e.type === 'browser_granted'));
  adapter.revoke();
  state.turn = 'again';
  await use(snapshot);
  assert.equal(approvals.length,1);
});

test('strict command schema, no script, custom schemes, credentials, unknown fields or hidden arguments', async () => {
  const {use,events,approvals} = setup();
  for (const invalid of [null, {}, {action:'evaluate'}, {action:'__proto__'}, {...click,code:'x'},
      {action:'tabs',ref}, {...snapshot,tabId:'0'}, {...click,ref:'#send'},
      {...click,action:'press',key:'F12'}, {...click,action:'fill',text:'x'.repeat(2049)},
      ...['javascript:1', 'file:///tmp', 'http://me@site.com', 'https:///example.com', 'https://x\\@site',
        'data:text/html,hi', 'https://x.com\n'].map(url => ({action:'open',url}))]) {
    await assert.rejects(use(invalid), /Invalid browser/);
  }
  assert.equal(events.length + approvals.length, 0);
});

test('policy and user denial fail closed, including late confirmations', async () => {
  assert.equal(browserUseAvailable(undefined), false);
  for (const policy of [{available:false},{available:true,display:'external'},{available:true,browserUseEnabled:false}]) {
    await assert.rejects(setup({policy}).use(snapshot), /unavailable/);
  }
  const {ctx,use,state,approvals,events,adapter} = setup();
  state.turn = undefined;
  await assert.rejects(use(snapshot), /unavailable/);
  state.turn = 'first';
  state.allow = false;
  await assert.rejects(use(snapshot), /declined/);
  state.allow = true;
  await assert.rejects(use(snapshot), /stopped/);
  assert.equal(approvals.length,1);
  state.turn = 'second';
  await use(snapshot);
  state.policy.browserUseReadOnly = true;
  for (const args of [click, {...click,action:'press',key:'Tab'}, {...click,action:'select',value:'a'},
      {...click,action:'fill',text:'x'}]) await assert.rejects(use(args), /read-only/);
  await use({action:'scroll',tabId:'t1',direction:'down'});
  assert.equal(approvals.length,2);
  state.policy.browserUseReadOnly = false;
  await assert.rejects(use(click), /fresh snapshot/);
  await use(snapshot);
  adapter.revoke();
  await assert.rejects(use(click), /stopped/);
  state.turn = 'third';
  ctx.ui.confirm = async () => { adapter.revoke(); return true; };
  await assert.rejects(use(snapshot));
  assert.equal(events.filter(e => e.type === 'browser_granted').length,1);
  assert.ok(!events.some(e => e.params?.action === 'click'));
  assert.equal(events.at(-1).type,'browser_end');
});

test('wrong tab, duplicate or stale references, policy changes and invalid results', async () => {
  const {use,state,events} = setup();
  state.result = {...response,elements:[...response.elements,...response.elements]};
  await assert.rejects(use(snapshot),/Invalid browser snapshot/);
  await assert.rejects(use(click),/fresh snapshot/);
  state.result = {...response,tabId:'t2'};
  await assert.rejects(use(snapshot),/Invalid browser snapshot/);
  state.result = undefined;
  await use(snapshot);
  await assert.rejects(use({...click,tabId:'t2'}),/fresh snapshot/);
  state.policy.browserUseReadOnly = true;
  await assert.rejects(use(click), /read-only/);
  assert.equal(events.filter(e => e.type === 'browser_request').length, 3);
});

test('stop, timeout and abort cancel pending requests, stale replies never satisfy later calls', async () => {
  const {use,state,events,adapter} = setup({hold:true});
  const first = use(snapshot);
  await new Promise(resolve => setImmediate(resolve));
  const id = events.at(-1).id;
  adapter.receive({id:'other',result:response});
  await assert.rejects(use(snapshot), /pending browser/);
  adapter.revoke();
  await assert.rejects(first,/cancelled/);
  await assert.rejects(use(snapshot),/stopped/);
  state.turn = 'next';
  const controller = new AbortController();
  const second = use(snapshot,controller.signal);
  await new Promise(resolve => setImmediate(resolve));
  adapter.receive({id,result:response});
  controller.abort();
  await assert.rejects(second,/cancelled/);
  state.turn = 'last';
  await assert.rejects(use(snapshot),/timed out/);
  assert.equal(events.at(-1).type, 'browser_end');
});

test('fill passes the exact value to the browser without another dialog', async () => {
  const {use,approvals,events} = setup();
  const text = '  <book>\n' + 'x'.repeat(130) + ' end ';
  await use(snapshot);
  await use({...click,action:'fill',text});
  assert.equal(approvals.length, 1);
  assert.equal(events.at(-1).params.text,text);
});

test('diagnostics accepts only a mode and tab, with bounded filters on read alone', async () => {
  const {use,events,approvals,tool} = setup();
  assert.ok(tool.parameters.properties.action.enum.includes('diagnostics'));
  for (const invalid of [{action:'diagnostics',tabId:'t1'}, {action:'diagnostics',mode:'start'},
      {...start,mode:'pause'}, {...start,tabId:'all'}, {...start,url}, {...start,kind:'network'},
      {...start,mode:'clear',limit:5}, {...start,mode:'stop',kind:'errors'}, {...read,kind:'xhr'},
      {...read,code:'1'}, {...read,url}, {...snapshot,mode:'read'}, {...click,limit:1},
      ...[0, 51, -1, 2.5, '3', null].map(limit => ({...read,limit}))])
    await assert.rejects(use(invalid), /Invalid browser arguments/);
  await assert.rejects(use(start), /fresh snapshot/);
  for (const mode of ['read', 'clear', 'stop']) await assert.rejects(use({...read,mode}), /No authorized/);
  assert.equal(approvals.length + events.length, 0);
});

test('diagnostics reuses session approval but requires a fresh exact tab, URL and turn', async () => {
  const {use,state,events,approvals} = setup();
  await use(snapshot);
  await assert.rejects(use({...start,tabId:'t2'}), /fresh snapshot/);
  await assert.rejects(use(start), /fresh snapshot/);
  await use(snapshot);
  state.turn = 'other';
  await assert.rejects(use(start), /fresh snapshot/);
  const target = url + '?code=private#more';
  state.result = {...response, url:target};
  await use(snapshot);
  state.result = diagnostics;
  await use(start);
  assert.deepEqual(events.at(-1).params, {...start,url:target});
  assert.equal(approvals.length, 1);
  const permission = approvals[0];
  assert.ok(permission.options.desktopOnly);
  assert.match(permission.title, /内置浏览器/);
  assert.match(permission.detail, /按需采集的诊断信息.*控制台.*异常.*请求元数据.*当前模型/);
  assert.doesNotMatch(permission.detail, /code=private|#more/);
  await assert.rejects(use(click), /fresh snapshot/);
  await assert.rejects(use(start), /fresh snapshot/);
  state.result = response;
  await use(snapshot);
  state.result = diagnostics;
  await use(start);
  assert.equal(approvals.length, 1);
  state.result = response;
  await use(snapshot);
  state.result = page;
  await use(click);
  assert.equal(approvals.length, 1);
});

test('viewport input needs no screenshot or DOM snapshot, observes consent and read-only mode', async () => {
  const {use,state,events,approvals} = setup();
  const actions = [
    {action:'click', tabId:'t1', x:10, y:12},
    {action:'type', tabId:'t1', text:'1871'},
    {action:'press', tabId:'t1', key:'Enter'},
  ];
  for (const action of actions) {
    await use(action);
    assert.deepEqual(events.at(-1).params,action);
  }
  assert.equal(approvals.length,1);
  for (const invalid of [{...actions[0],ref}, {...actions[0],x:-1}, {...actions[0],y:undefined},
      {...actions[1],ref}, {...actions[2],key:'F12'}]) {
    await assert.rejects(use(invalid),/Invalid browser arguments/);
  }
  state.policy.browserUseReadOnly = true;
  for (const action of actions) await assert.rejects(use(action),/read-only/);
  assert.equal(events.filter(e => e.type === 'browser_request').length,3);
});

test('diagnostics read, clear and stop consume snapshots without a new prompt and work in read-only mode', async () => {
  const {use,state,events,approvals} = setup();
  await use(snapshot);
  state.result = diagnostics;
  await use(start);
  state.policy.browserUseReadOnly = true;
  const performance = {resourceCount:8, loadMs:97};
  state.result = {...diagnostics, entries:[record], performance};
  assert.deepEqual(JSON.parse((await use(read)).content[0].text), {...state.result, untrusted:true});
  assert.deepEqual(events.at(-1).params, {...read,kind:'all',limit:20});
  for (const mode of ['read', 'clear', 'stop']) {
    state.result = response;
    await use(snapshot);
    state.result = {...diagnostics,active:mode !== 'stop'};
    const params = mode === 'read' ? {...read,kind:'network',limit:1} : {...read,mode};
    await use(params);
    assert.deepEqual(events.at(-1).params, params);
    // Scrolling no longer needs a snapshot. A write must still be stale.
    state.policy.browserUseReadOnly = false;
    await assert.rejects(use(click), /fresh snapshot/);
    state.policy.browserUseReadOnly = true;
  }
  state.result = response;
  await use(snapshot);
  await assert.rejects(use(start), /read-only/);
  state.policy.browserUseReadOnly = false;
  await assert.rejects(use(start), /fresh snapshot/);
  assert.equal(approvals.length,1);
});

test('diagnostics requires prior browser consent and honors revocation, abort and read-only changes', async () => {
  for (const reason of ['decline', 'revoke', 'abort', 'restrict']) {
    const {use,events,adapter,approvals,state} = setup({allow:reason !== 'decline'});
    if (reason === 'decline') await assert.rejects(use(snapshot), /declined/);
    else await use(snapshot);
    const controller = new AbortController();
    if (reason === 'revoke') adapter.revoke();
    if (reason === 'abort') controller.abort();
    if (reason === 'restrict') state.policy.browserUseReadOnly = true;
    await assert.rejects(use(start,controller.signal));
    assert.ok(!events.some(event => event.params?.action === 'diagnostics'));
    if (reason === 'decline' || reason === 'revoke') await assert.rejects(use(read), /stopped/);
    assert.equal(approvals.length,1);
  }
});

test('revoking a pending diagnostics read drops the delayed response and ends capture', async () => {
  const {use,events,state,adapter,approvals} = setup();
  await use(snapshot);
  state.result = diagnostics;
  await use(start);
  state.hold = true;
  const waiting = use(read);
  const {id,params} = events.at(-1);
  assert.equal(params.mode,'read');
  adapter.revoke();
  adapter.receive({id,result:{...diagnostics,entries:[record]}});
  await assert.rejects(waiting,/cancelled/);
  assert.equal(events.at(-1).type,'browser_end');
  await assert.rejects(use(read),/stopped/);
  state.turn = 'next';
  await assert.rejects(use(read),/No authorized/);
  assert.equal(approvals.length,1);
});

test('diagnostics bound untrusted events by kind, count and UTF-8 size, rejecting unexpected data', async () => {
  const {use,state} = setup();
  await use(snapshot);
  state.result = diagnostics;
  await use(start);
  for (const invalid of [{tabId:'t2'}, {performance:{body:'secret'}}, {entries:[record,record]},
      {entries:[{...record,kind:'network'}]}, {entries:[{...record,headers:{}}]},
      {entries:[{...record,url:url+'?token=private'}]}, {entries:[{...record,url:url+'#private'}]}]) {
    state.result = {...diagnostics,...invalid};
    await assert.rejects(use({...read,kind:'console',limit:1}), /Invalid browser diagnostics/);
  }
  const entries = Array.from({length:50}, (_,seq) => ({...record,seq,message:'大'.repeat(512)}));
  state.result = {...diagnostics,entries};
  const text = (await use({...read,kind:'console',limit:50})).content[0].text;
  assert.ok(Buffer.byteLength(text) <= 65536);
  const result = JSON.parse(text);
  assert.ok(result.untrusted && result.truncated && result.entries.length > 0);
  assert.deepEqual(result.entries, entries.slice(-result.entries.length));
});

test('bounded page text and screenshot modes cannot inject scripts or output paths', async () => {
  const {use,events} = setup();
  for (const args of [
    {action:'screenshot',selector:'#item-15'}, {action:'screenshot',fullPage:true},
    {action:'screenshot',region:{x:0,y:12,width:40,height:31}}, {action:'text',selector:'article',offset:42}
  ]) {
    await use({...args,tabId:'t1'});
    assert.deepEqual(events.at(-1).params,{...args,tabId:'t1'});
  }
  for (const extra of [{selector:'#item',fullPage:true}, {path:'test.png'}, {fullPage:'yes'},
      {region:{x:-1,y:0,width:20,height:10}}, {region:{x:0,y:0,width:0,height:2}}, {selector:' '}])
    await assert.rejects(use({action:'screenshot',tabId:'t1',...extra}));
});

test('viewport actions work after reads, consume references and reject ambiguous parameters', async () => {
  const {use,events,approvals} = setup();
  const scroll = {action:'scroll',tabId:'t1'};
  const resize = {action:'resize',tabId:'t1'};
  await use(snapshot);
  await use({...resize,width:'max'});
  await assert.rejects(use(click), /fresh snapshot/);
  await use({action:'text',tabId:'t1'});
  for (const fields of [{direction:'right',pixels:220},{direction:'end'},{x:0,y:53},{selector:'#list',y:200}]) {
    await use({...scroll,...fields});
    assert.deepEqual(events.at(-1).params,{...scroll,...fields});
  }
  await use({...resize,width:880});
  await use({...resize,width:'reset'});
  assert.equal(approvals.length,1);
  for (const fields of [{},{x:1,direction:'up'},{pixels:2},{direction:'top',pixels:1},{direction:'left',pixels:-1},{x:0.5}])
    await assert.rejects(use({...scroll,...fields}), /scroll|Invalid/);
  for (const width of [0, -10, 'large', 50000])
    await assert.rejects(use({...resize,width}), /Invalid/);
});
