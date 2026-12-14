import { createInterface } from 'node:readline';

const held = new Map();
const outcomes = new Map();
const send = value => process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...value }) + '\n');
const respond = (id, value) => send({ id, result: value });
const tool = (id, value) => respond(id, { content: [{ type: 'text', text: JSON.stringify(value) }] });

for await (const line of createInterface({ input: process.stdin })) {
  const message = JSON.parse(line);
  if (message.id === 'roots') {
    tool(outcomes.get('roots'), { cwd: process.cwd(), roots: message.result.roots });
  } else if (message.method === 'initialize') {
    respond(message.id, { protocolVersion: message.params.protocolVersion, capabilities: { tools: {}, resources: {} },
      serverInfo: { name: 'fixture', version: '1' } });
  } else if (message.method === 'tools/list') {
    respond(message.id, { tools: ['identify', 'identify_peer', 'hold', 'state', 'complete', 'roots'].map(name => ({ name, inputSchema: { type: 'object' } })) });
  } else if (message.method === 'resources/list') {
    respond(message.id, { resources: [{ uri: 'fixture://one', name: 'one' }] });
  } else if (message.method === 'resources/read' && message.params.uri === 'fixture://one') {
    respond(message.id, { contents: [{ uri: 'fixture://one', mimeType: 'text/plain', text: 'fixture resource' }] });
  } else if (message.method === 'notifications/cancelled') {
    const request = message.params.requestId;
    const token = held.get(request);
    if (token) {
      held.delete(request);
      outcomes.set(token, 'cancelled');
    }
  } else if (message.method === 'tools/call') {
    const { name, arguments: { token } = {} } = message.params;
    if (name === 'identify') tool(message.id, { pid: process.pid, cwd: process.cwd() });
    if (name === 'identify_peer') tool(message.id, { pid: process.pid, peer: true });
    if (name === 'hold') {
      held.set(message.id, token);
      outcomes.set(token, 'waiting');
    }
    if (name === 'state') tool(message.id, outcomes.get(token) || 'absent');
    if (name === 'complete') {
      for (const [id, item] of held) if (item === token) {
        held.delete(id);
        tool(id, 'complete');
      }
      tool(message.id, true);
    }
    if (name === 'roots') {
      outcomes.set('roots', message.id);
      send({ id: 'roots', method: 'roots/list' });
    }
  }
}
