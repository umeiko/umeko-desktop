import test from 'node:test';
import assert from 'node:assert/strict';
import { registerBrowserUse, browserUseAvailable } from '../runtime/browser-use.mjs';

const ref = 'b0123456789abcdef_0';
const url = 'https://example.org/books';
const page = {ok:true, tabId:'t1', url, title:'Books'};
const snapshot = {action:'snapshot', tabId:'t1'};
const click = {action:'click', tabId:'t1', ref};
const response = { ...page, text:'Reading list', elements:[{ref,role:'button',name:'Add',context:'Book A'}] };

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
    currentTurn:() => state.turn, language:() => 'zh', policy:() => state.policy, timeoutMs:200,
  });
  return {tool, adapter, ctx, state, events, approvals, hooks,
    use:(args, signal) => tool.execute('test', args, signal, undefined, ctx)};
}

test('browser permission is desktop-only, bound to the session, and separate for each write', async () => {
  const {tool,use,approvals,events,hooks,state} = setup();
  assert.equal(tool.exposure, 'model-only');
  assert.equal(tool.executionMode, 'sequential');
  await use({action:'open',url});
  const result = await use(snapshot);
  assert.deepEqual(JSON.parse(result.content[0].text), response);
  await use(click);
  assert.equal(approvals.length, 2);
  assert.ok(approvals.every(a => a.options.desktopOnly));
  assert.match(approvals[1].detail, /https:\/\/example.org\n点击 · Book A · Add/);
  assert.deepEqual(events.at(-1).params, {...click,url});
  await assert.rejects(use(click), /fresh snapshot/);
  await use(snapshot);
  hooks.agent_end();
  assert.equal(events.at(-1).type,'browser_end');
  state.turn = 'turn2';
  await assert.rejects(use(click), /fresh snapshot/);
  await use(snapshot);
  await use({...click, action:'press', key:'Enter'});
  assert.equal(approvals.length,3);
  hooks.session_shutdown();
  state.turn = 'turn3';
  await use(snapshot);
  assert.equal(approvals.length,4);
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
  ctx.ui.confirm = async () => { adapter.revoke(); return true; };
  await assert.rejects(use(click));
  assert.ok(!events.some(e => e.params?.action === 'click'));
  assert.equal(events.at(-1).type,'browser_end');
});

test('wrong tab, duplicate or stale references, policy changes and invalid results', async () => {
  const {use,state,ctx,events} = setup();
  state.result = {...response,elements:[...response.elements,...response.elements]};
  await assert.rejects(use(snapshot),/Invalid browser snapshot/);
  await assert.rejects(use(click),/fresh snapshot/);
  state.result = {...response,tabId:'t2'};
  await assert.rejects(use(snapshot),/Invalid browser snapshot/);
  state.result = undefined;
  await use(snapshot);
  await assert.rejects(use({...click,tabId:'t2'}),/fresh snapshot/);
  ctx.ui.confirm = async () => { state.policy.browserUseReadOnly = true; return true; };
  await assert.rejects(use(click), /read-only/);
  assert.equal(events.length, 3);
});

test('stop, timeout and abort cancel pending requests, stale replies never satisfy later calls', async () => {
  const {use,state,events,adapter} = setup({hold:true});
  const first = use(snapshot);
  await new Promise(resolve => setImmediate(resolve));
  const id = events[0].id;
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

test('the user sees the entire value before it is entered', async () => {
  const {use,approvals,events} = setup();
  const text = '  <book>\n' + 'x'.repeat(130) + ' end ';
  await use(snapshot);
  await use({...click,action:'fill',text});
  assert.ok(approvals.at(-1).detail.endsWith(JSON.stringify(text)));
  assert.equal(events.at(-1).params.text,text);
});
