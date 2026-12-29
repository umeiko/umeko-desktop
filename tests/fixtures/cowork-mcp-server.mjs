import { createInterface } from 'node:readline';
import { readFile } from 'node:fs/promises';

const tools = ['parent-note', 'child-note'].map(name => ({
  name, description: 'Return a fixture note', inputSchema: {type: 'object'},
}));
const requests = createInterface({input: process.stdin});
for await (const line of requests) {
  const request = JSON.parse(line);
  if (!Object.hasOwn(request, 'id')) continue;
  let result = {};
  if (request.method === 'initialize') {
    result = {protocolVersion: request.params.protocolVersion, capabilities: {tools: {}},
              serverInfo: {name: 'Cowork MCP fixture', version: '1.0.0'}};
  } else if (request.method === 'tools/list') {
    result = {tools};
  } else if (request.method === 'tools/call') {
    const text = process.argv[2] ? await readFile(process.argv[2], 'utf8') : 'MCP note: ' + request.params.name;
    result = {content: [{type: 'text', text}]};
    if (process.argv[3]) result.structuredContent = JSON.parse(await readFile(process.argv[3], 'utf8'));
  }
  process.stdout.write(JSON.stringify({jsonrpc: '2.0', id: request.id, result}) + '\n');
}
