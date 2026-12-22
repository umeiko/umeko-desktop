import { createInterface } from 'node:readline';
import { writeFileSync } from 'node:fs';

if (process.env.DATABASE_DUMMY_PID_FILE) writeFileSync(process.env.DATABASE_DUMMY_PID_FILE, String(process.pid));
const send = value => process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...value }) + '\n');
for await (const line of createInterface({ input: process.stdin })) {
  const message = JSON.parse(line);
  if (message.method === 'initialize') send({ id: message.id, result: {
    protocolVersion: message.params.protocolVersion, capabilities: { tools: {} }, serverInfo: { name: 'dummy', version: '1' },
  } });
  else if (message.method === 'tools/list') send({ id: message.id, result: { tools: [{ name: 'identify', inputSchema: { type: 'object' } }] } });
  else if (message.method === 'tools/call') send({ id: message.id, result: { content: [{ type: 'text', text: 'dummy' }] } });
}
