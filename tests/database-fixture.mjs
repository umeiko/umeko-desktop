import { createInterface } from 'node:readline';

const send = value => process.stdout.write(JSON.stringify({ jsonrpc: '2.0', ...value }) + '\n');
const reply = (id, result) => send({ id, result });
const longSql = 'SELECT value FROM sales WHERE region = \'north\' ' + 'AND value > 0 '.repeat(1600);

for await (const line of createInterface({ input: process.stdin })) {
  const message = JSON.parse(line);
  if (message.method === 'initialize') reply(message.id, {
    protocolVersion: message.params.protocolVersion,
    capabilities: { tools: {} }, serverInfo: { name: 'rubik-fake', version: '0.3.0' },
  });
  else if (message.method === 'tools/list') reply(message.id, { tools: [
    { name: 'add_data_file', inputSchema: { type: 'object' } },
    { name: 'list_data', inputSchema: { type: 'object' } },
    { name: 'data_status', inputSchema: { type: 'object' } },
    { name: 'ask', inputSchema: { type: 'object', required: ['question'] } },
  ] });
  else if (message.method === 'tools/call') {
    if (message.params.name === 'ask') reply(message.id, {
      content: [{ type: 'text', text: 'answer' }],
      structuredContent: { answer: '42', sql: longSql, row_count: 1, duration_ms: 4, csv: 'out.csv' },
    });
    else reply(message.id, { content: [{ type: 'text', text: 'ok' }], structuredContent: {} });
  }
}
