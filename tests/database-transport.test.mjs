import assert from 'node:assert/strict';
import test from 'node:test';
import { EventEmitter } from 'node:events';
import process from 'node:process';
import { LazyDatabaseMcpTransport } from '../runtime/database-mcp.mjs';

const call = (id, question = 'q', argumentsExtra = {}) => ({ jsonrpc: '2.0', id, method: 'tools/call', params: { name: 'ask', arguments: { question, ...argumentsExtra } } });
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));

function fakeChild({ initialize = 'ok', close = async () => {}, callDelay = 0 } = {}) {
  const child = new EventEmitter();
  child.sent = [];
  child.onMessage = fn => { child.message = fn; return () => {}; };
  child.onError = fn => { child.error = fn; return () => {}; };
  child.onClose = fn => { child.closed = fn; return () => {}; };
  child.start = async () => {};
  child.send = async message => {
    child.sent.push(message);
    if (message.method === 'initialize') {
      if (initialize === 'error') child.message({ jsonrpc: '2.0', id: message.id, error: { message: 'init failed' } });
      else if (initialize === 'defer') child.initializeMessage = message;
      else child.message({ jsonrpc: '2.0', id: message.id, result: { capabilities: {} } });
    } else if (message.method === 'tools/call') {
      await wait(callDelay);
      child.message({ jsonrpc: '2.0', id: message.id, result: { structuredContent: { answer: message.params.arguments.question } } });
    }
  };
  child.close = close;
  return child;
}

test('materialized cancellation is forwarded once with its original reason', async t => {
  const child = fakeChild();
  const transport = new LazyDatabaseMcpTransport({ activate: async () => ({}), createChild: () => child });
  t.after(() => transport.close());
  await transport.start();
  await transport.send(call(7));
  const message = { jsonrpc: '2.0', method: 'notifications/cancelled', params: { requestId: 7, reason: 'stop' } };
  await transport.send(message);
  assert.deepEqual(child.sent.filter(m => m.method === message.method), [message]);
});

test('ask injects a staged source and scope without mutating the model message', async t => {
  const child = fakeChild();
  const transport = new LazyDatabaseMcpTransport({
    activate: async () => ({}), createChild: () => child,
    getTargetSource: () => ({ sourceId: 'sales-source', scope: 'project' }),
  });
  t.after(() => transport.close());
  await transport.start();
  const message = call(8, 'keep this question unchanged');
  await transport.send(message);
  const forwarded = child.sent.find(item => item.method === 'tools/call');
  assert.deepEqual(forwarded.params.arguments, {
    question: 'keep this question unchanged', source: 'sales-source', scope: 'project',
  });
  assert.deepEqual(message.params.arguments, { question: 'keep this question unchanged' });
});

test('ask leaves explicit v0.4 multi-source selection untouched', async t => {
  const child = fakeChild();
  const transport = new LazyDatabaseMcpTransport({
    activate: async () => ({}), createChild: () => child,
    getTargetSource: () => ({ sourceId: 'starter-source', scope: 'project' }),
    supportsMultisourceAsk: true,
  });
  t.after(() => transport.close());
  await transport.start();
  await transport.send(call(9, 'multi', { sources: ['source-a'], selection: null }));
  const forwarded = child.sent.find(item => item.method === 'tools/call');
  assert.deepEqual(forwarded.params.arguments, { question: 'multi', sources: ['source-a'], selection: null });
});

test('concurrent first calls wait for the complete child initialize handshake', async () => {
  let child;
  const output = [];
  const transport = new LazyDatabaseMcpTransport({
    createChild: () => (child = fakeChild({ initialize: 'defer' })),
    activate: async () => ({ launcher: 'fake' }),
  });
  transport.onMessage(message => output.push(message));
  await transport.start();
  const first = transport.send(call(1, 'one'));
  const second = transport.send(call(2, 'two'));
  await wait(10);
  assert.equal(child.sent.filter(message => message.method === 'initialize').length, 1);
  assert.equal(child.sent.filter(message => message.method === 'tools/call').length, 0);
  child.message({ jsonrpc: '2.0', id: child.sent[0].id, result: { capabilities: {} } });
  await Promise.all([first, second]);
  assert.deepEqual(output.filter(message => message.id > 0).map(message => message.id).sort(), [1, 2]);
  await transport.close();
});

test('reset during activation rejects all waiters and emits one rollback', async () => {
  const events = [];
  const transport = new LazyDatabaseMcpTransport({ emit: event => events.push(event) });
  await transport.start();
  const pending = transport.send(call(4));
  await wait(1);
  await transport.resetTransport();
  await assert.rejects(pending, /reset|cancelled/i);
  assert.equal(events.filter(event => event.type === 'database_rollback').length, 1);
  await transport.close();
});

test('initialization failure rolls back and closes the child', async () => {
  const events = [];
  let closed = 0;
  const child = fakeChild({ initialize: 'error', close: async () => { closed++; } });
  const transport = new LazyDatabaseMcpTransport({
    createChild: () => child,
    activate: async () => ({ launcher: 'fake' }),
    emit: event => events.push(event),
  });
  await transport.start();
  await assert.rejects(transport.send(call(5)), /init failed/i);
  assert.equal(closed, 1);
  assert.equal(events.filter(event => event.type === 'database_rollback').length, 1);
  await transport.close();
});

test('child UTF-8 byte splits and noisy stderr do not corrupt JSON-RPC', async t => {
  const output = [];
  const script = [
    "process.stderr.write('x'.repeat(200000));",
    "let b=''; process.stdin.on('data', c => { b += c; let i; while ((i=b.indexOf('\\n')) >= 0) { const m=JSON.parse(b.slice(0,i)); b=b.slice(i+1); if (m.id == null) continue; const r=m.method==='initialize'?{capabilities:{}}:{structuredContent:{answer:'中文'}}; const s=JSON.stringify({jsonrpc:'2.0',id:m.id,result:r})+'\\n'; const x=Buffer.from(s); const n=x.indexOf(Buffer.from('中')); process.stdout.write(x.subarray(0,n+1)); setTimeout(() => process.stdout.write(x.subarray(n+1)), 1); }});",
  ].join(' ');
  const transport = new LazyDatabaseMcpTransport({
    activate: async () => ({ launcher: process.execPath, args: ['-e', script] }),
  });
  t.after(() => transport.close());
  transport.onMessage(message => output.push(message));
  const errors = [];
  transport.onError(error => errors.push(error));
  await transport.start();
  const response = new Promise(resolve => {
    const dispose = transport.onMessage(message => {
      if (message.id === 6) {
        dispose();
        resolve(message);
      }
    });
  });
  await transport.send(call(6));
  const message = await response;
  assert.equal(message.result?.structuredContent?.answer, '中文', `${JSON.stringify(output)} ${errors}`);
  await transport.close();
});

test('a hanging child close is bounded', async () => {
  const child = fakeChild({ close: () => new Promise(() => {}) });
  const transport = new LazyDatabaseMcpTransport({
    createChild: () => child,
    activate: async () => ({ launcher: 'fake' }),
    closeTimeoutMs: 20,
  });
  await transport.start();
  await transport.send(call(7));
  const started = Date.now();
  await transport.close();
  assert.ok(Date.now() - started < 500);
});
