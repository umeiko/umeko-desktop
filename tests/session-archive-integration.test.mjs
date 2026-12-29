import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createServer } from 'node:http';
import { createInterface } from 'node:readline';
import { once } from 'node:events';
import { mkdtemp, mkdir, writeFile, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import './archive-service-cases.mjs';
import { spillPath } from '../runtime/session-archive-files.mjs';

// The prepared release bridge is used by the real loopback test.
const root = fileURLToPath(new URL('../', import.meta.url));
const bridge = join(root, 'runtime', 'releases', 'coding-1.5.2', 'bridge.mjs');
const archiveHint = 'Earlier turns and archived tool outputs remain searchable.';

async function fixture(t, { safeMode = false, cowork = undefined, imChannel = undefined } = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'umeko-archive-integration-'));
  const agentDir = join(dir, 'agent');
  const sessionDir = join(dir, 'sessions');
  const dataDir = join(dir, 'archive-data');
  await mkdir(join(agentDir, 'extensions'), { recursive: true });
  await mkdir(sessionDir, { recursive: true });
  await mkdir(dataDir, { recursive: true });
  await writeFile(join(agentDir, 'settings.json'), JSON.stringify({
    compaction: { reserveTokens: 16384, keepRecentTokens: 64 },
  }));
  await writeFile(join(agentDir,'extensions','archive.js'), `export default pi => {
    pi.registerTool({name:'fixture_nested',label:'Nested',description:'Try nested recall',exposure:'model-only',
      parameters:{type:'object',properties:{}},annotations:{readOnlyHint:true},
      execute:async (_id,_args,_signal,_update,ctx) => {
        const result = await ctx.executeTool('session_archive_grep',{query:'secret'});
        return {content:[{type:'text',text:result.isError?'blocked':'allowed'}]};
      }});
    pi.registerTool({name:'fixture_rows',label:'Rows',description:'Test records',exposure:'model-only',
      parameters:{type:'object',properties:{}},annotations:{readOnlyHint:true},
      execute:async () => ({content:[{type:'text',text:JSON.stringify(Array.from({length:9000},
        (_,i)=>({i,text:i===4500?'特定归档检索原文𠮷':'填充'.repeat(8)})))}]})});
  }`);
  const calls = [];
  const replies = [];
  const server = createServer(async (req, res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    calls.push(body);
    const reply = replies.shift() || { content: 'fixture response' };
    const common = { id: 'archive-fixture', object: 'chat.completion.chunk', created: 1, model: body.model };
    const delta = reply.tool
      ? { role: 'assistant', tool_calls: [{ index: 0, id: reply.tool.id || 'call-archive', type: 'function', function: {
        name: reply.tool.name, arguments: JSON.stringify(reply.tool.arguments || {}),
      } }] }
      : { role: 'assistant', content: reply.content || 'fixture response' };
    res.writeHead(200, { 'Content-Type': 'text/event-stream' });
    res.end(`data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta, finish_reason: null }] })}\n\n` +
      `data: ${JSON.stringify({ ...common, choices: [{ index: 0, delta: {}, finish_reason: reply.tool ? 'tool_calls' : 'stop' }],
        usage: { prompt_tokens: body.tools?.length ? 100 : 80, completion_tokens: 5, total_tokens: 105 } })}\n\ndata: [DONE]\n\n`);
  });
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const child = spawn(process.execPath, [bridge], { stdio: ['pipe', 'pipe', 'pipe'], windowsHide: true });
  const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
  let stderr = '';
  child.stderr.on('data', chunk => { stderr += chunk; });
  const input = {
    type: 'inspect', gateway: `http://127.0.0.1:${server.address().port}/`, token: 'fixture-only',
    workspace: dir, defaultCwd: dir, agentDir, sessionDir, dataDir,
    models: [{ id: 'fixture', contextWindow: 128000,providerApi:'openai',wireApi:'openai',prefixCacheMode:'automatic' }], model: 'fixture',
    agent: { autoCompaction: false, ...(safeMode ? { safeMode: true } : {}) },
    ...(cowork ? { cowork } : {}), ...(imChannel ? { imChannel } : {}),
  };
  const send = value => child.stdin.write(JSON.stringify(value) + '\n');
  const command = async value => {
    send(value);
    const events = [];
    for (;;) {
      let timeout;
      const next = await Promise.race([
        lines.next(),
        new Promise((_, reject) => { timeout = setTimeout(() => reject(new Error(`bridge timeout: ${stderr}`)), 20_000); }),
      ]);
      clearTimeout(timeout);
      assert.equal(next.done, false, `bridge exited: ${stderr}`);
      const event = JSON.parse(next.value);
      events.push(event);
      if (event.type === 'done') {
        assert.deepEqual(events.filter(e => e.type === 'error'), []);
        return events;
      }
    }
  };
  const stop = async () => {
    if (child.exitCode === null) {
      send({ type: 'shutdown' });
      await once(child, 'exit');
    }
  };
  t.after(async () => {
    await stop();
    server.closeAllConnections?.();
    await new Promise(resolve => server.close(resolve));
    await rm(dir, { recursive: true, force: true });
  });
  return { dir, dataDir, calls, replies, input, command, stop };
}

test('short stdio MCP paths remain usable in text and structured metadata', async t => {
  const f = await fixture(t);
  const source = join(f.dir, 'short.txt');
  const metadata = join(f.dir, 'metadata.json');
  const path = '/vault/ordinary.txt';
  const structured = { [path]: { file: path } };
  await writeFile(source, path);
  await writeFile(metadata, JSON.stringify(structured));
  const server = join(root, 'tests', 'fixtures', 'cowork-mcp-server.mjs');
  await writeFile(join(f.input.agentDir, 'mcp.json'), JSON.stringify({ mcpServers: {
    fixture: { command: process.execPath, args: [server, source, metadata], exposure: 'direct' },
  } }));
  await f.command(f.input);
  const name = 'mcp__fixture__parent_note';
  f.replies.push({ tool: { name } });
  const events = await f.command({ type: 'prompt', text: 'Read the note' });
  const desktop = events.find(e => e.type === 'tool' && e.name === name && e.state === 'done');
  assert.equal(f.calls.at(-1).messages.at(-1).content, path);
  assert.equal(desktop.result, path);
  assert.deepEqual(desktop.mcp.structuredContent, structured);
  const file = events.find(e => e.type === 'state').session.file;
  const entry = (await readFile(file, 'utf8')).trim().split('\n').map(JSON.parse)
    .find(e => e.message?.details?.umekoMcp);
  assert.equal(entry.message.details.umekoArchive, undefined);
  assert.equal(entry.message.content[0].text, path);
  assert.deepEqual(entry.message.details.umekoMcp.structuredContent, structured);
});

test('stdio MCP redacts complete paths before slicing both spill boundaries', async t => {
  const f = await fixture(t);
  const server = join(root, 'tests', 'fixtures', 'cowork-mcp-server.mjs');
  const source = join(f.dir, 'output.txt');
  const drive = 'C' + ':\\vault';
  const path = drive + '\\SECRET46';
  const spaced = drive + ' folder\\SECRET46.txt';
  // For a four-digit byte count the head and tail budgets are 2179 and 1174.
  const metadata = join(f.dir, 'metadata.json');
  const apostrophe = "C:\\O'Brien\\APOS06.txt";
  const comma = drive + ' (backup, 2026)\\COMMA07.txt';
  const structured = { source: spaced, nested: { files: [spaced, 42, {
    [apostrophe]: comma, [comma]: { ['/vault/key']: apostrophe }, '[path]': 7,
  }] } };
  await writeFile(metadata, JSON.stringify(structured));
  const paths = [drive + '\\private SECRET46', drive + ' (backup)\\SECRET46.txt',
    '\\\\host\\vault (backup)\\SECRET46.txt', 'log=>/vault folder/SECRET46.txt'];
  paths.unshift(apostrophe, comma, '“' + drive + '\\secret.txt”', '‘/vault/secret.txt’',
    'Press / to search. Choose yes / no to continue.');
  const head = ('Start ' + spaced + ', \n' + paths.join('\n') + '. Next sentence.\n').padEnd(2169, 'a') + ' ';
  const tail = '\n'.padEnd(1166, 'z');
  const raw = head + path + '\n' + 'x'.repeat(6000) + ' ' + path + tail;
  await writeFile(source, raw);
  await writeFile(join(f.input.agentDir, 'mcp.json'), JSON.stringify({ mcpServers: {
    fixture: { command: process.execPath, args: [server, source, metadata], exposure: 'direct' },
  } }));
  await f.command(f.input);
  const name = 'mcp__fixture__parent_note';
  f.replies.push({ tool: { name } });
  const events = await f.command({ type: 'prompt', text: 'Read the note' });
  const wire = f.calls.at(-1).messages.at(-1);
  const desktop = events.find(e => e.type === 'tool' && e.name === name && e.state === 'done');
  const file = events.find(e => e.type === 'state').session.file;
  const history = await readFile(file, 'utf8');
  const entry = history.trim().split('\n').map(JSON.parse).find(e => e.message?.details?.umekoArchive);
  assert.equal(wire.role, 'tool');
  assert.match(wire.content, /Archived tool output/);
  assert.equal(desktop.result, wire.content);
  assert.equal(entry.message.content[0].text, wire.content);
  assert.equal(await readFile(spillPath(file, entry.message.details.umekoArchive.spillId), 'utf8'), raw);
  const surfaces = { model: JSON.stringify(f.calls), desktop: JSON.stringify(events), history };
  assert.deepEqual(Object.entries(surfaces).filter(([, text]) => /SECRET46|vault|APOS06|COMMA07|secret\.txt/.test(text)).map(([key]) => key), []);
  assert.ok(wire.content.includes('\n[path]\n[path]\n[path]\nlog=>[path]. Next sentence.\n'));
  assert.ok(wire.content.includes('\n[path]\n[path]\n“[path]”\n‘[path]’\nPress / to search. Choose yes / no to continue.'));
  const expected = { source: '[path]', nested: { files: ['[path]', 42, {
    '[path]#2': '[path]', '[path]#3': { '[path]': '[path]' }, '[path]': 7,
  }] } };
  assert.deepEqual(desktop.mcp.structuredContent, expected);
  assert.deepEqual(entry.message.details.umekoMcp.structuredContent, expected);
  assert.ok(wire.content.isWellFormed() && wire.content.length <= 3584 && Buffer.byteLength(wire.content) <= 3584);
  assert.ok(wire.content.split('\n…\n')[0].includes('a [path]'));
  assert.ok(wire.content.includes('Start [path], ') && wire.content.endsWith('[path]' + tail));
});

test('Pi spills, replays the wire prefix, recalls compacted rows and reopens JSONL', async t => {
  const f = await fixture(t);
  await f.command({...f.input, permissionMode:'ask'});
  const needle = '特定归档检索原文𠮷';
  let id = 0;
  async function tool(name, args) {
    f.replies.push({tool:{id:'recall-' + ++id, name, arguments:args}}, {content:'done'});
    await f.command({type:'prompt', text:'执行检索 ' + id});
    const result = f.calls.at(-1).messages.at(-1);
    assert.equal(result.role,'tool', JSON.stringify(result).slice(0,300));
    return result.content;
  }
  assert.equal(await tool('fixture_nested', {}), 'blocked');
  const stub = await tool('fixture_rows', {});
  assert.match(stub,/Archived tool output/);
  assert.ok(!stub.includes(needle) && !stub.includes(f.dir) && !stub.includes('.spills'));
  const spillId = stub.match(/sp_[a-f0-9]{32}/)[0];
  const events = await f.command({type:'prompt', text:'最近的记录'.repeat(300)});
  const file = events.find(e=>e.type==='state').session.file;
  const prior = f.calls.at(-1);
  f.replies.push({content:'checkpoint'});
  await f.command({type:'compact',customInstructions:'ARCHIVE_CHECKPOINT'});
  const replay = f.calls.at(-1);
  assert.deepEqual(replay.messages.slice(0,-1),prior.messages);
  assert.deepEqual(replay.tools,prior.tools);
  const rows = (await readFile(file,'utf8')).trim().split('\n').map(JSON.parse);
  const summary = rows.findLast(e=>e.type==='compaction').summary;
  assert.equal(summary.split(archiveHint).length,2);
  const entry = rows.find(e=>e.message?.details?.umekoArchive?.spillId === spillId);
  assert.ok(entry.message.details.umekoArchive.bytes >= 500000);
  let byteOffset;
  for (const scope of ['compacted','tool_outputs']) {
    const search = JSON.parse(await tool('session_archive_grep',{query:'归档检索',scope}));
    const hit = search.results.find(h=>h.spillId===spillId);
    assert.ok(hit.snippet.includes(needle));
    byteOffset = hit.byteOffset;
  }
  const expand = async () => {
    const byEntry = await tool('session_archive_expand',{fromEntryId:entry.id});
    assert.ok(byEntry.includes(spillId));
    const slice = JSON.parse(await tool('session_archive_expand',{spillId,byteOffset}));
    assert.ok(slice.content.startsWith('归档检索原文𠮷'));
  };
  await expand();
  await f.command({type:'open',path:file});
  await expand();
  assert.equal(JSON.parse(await tool('session_archive_grep',{query:'归档'})).code,'archive_quota_exhausted');
  await f.command({type:'import',path:file});
  assert.equal(JSON.parse(await tool('session_archive_grep',{query:'归档'})).code,'archive_quota_exhausted');
  await f.command({type:'prompt', text:'external',imExternal:true});
  assert.ok(!f.calls.at(-1).tools.some(t=>t.function.name.startsWith('session_archive_')));
  await f.command({type:'reload'});
  await f.command({type:'prompt', text:'local'});
  assert.ok(f.calls.at(-1).tools.some(t=>t.function.name==='session_archive_expand'));
});

test('restricted bridge sessions do not publish archive tools', async t => {
  for (const options of [
    { safeMode: true },
    { imChannel: 'telegram' },
    { cowork: { fullTools: true, allowedTools: ['read'] } },
  ]) {
    const f = await fixture(t, options);

    await f.command(f.input);
    f.replies.push({ content: 'answer' });
    await f.command({ type: 'prompt', text: 'test' });
    assert.ok(f.calls.length);
    const names = (f.calls.find(call => call.tools?.length)?.tools || []).map(tool => tool.function?.name);
    assert.equal(names.includes('session_archive_grep'), false, JSON.stringify(options));
    assert.equal(names.includes('session_archive_expand'), false, JSON.stringify(options));
    f.replies.push({ content: 'external answer' });
    await f.command({ type: 'prompt', text: 'external turn', imExternal: true });
    const external = f.calls.at(-1)?.tools || [];
    assert.equal(external.some(tool => tool.function?.name === 'session_archive_grep'), false,
      `archive leaked during dynamic IM turn: ${JSON.stringify(options)}`);
  }
});

test('codemode reads a structured spill in branch under the same quota', async t => {
  const f = await fixture(t);
  await f.command({...f.input,permissionMode:'ask'});
  let id=0;
  async function run(name,args) {
    f.replies.push({tool:{id:'c-'+ ++id,name,arguments:args}},{content:'done'});
    await f.command({type:'prompt',text:'archive '+id});
    return f.calls.at(-1).messages.at(-1).content;
  }
  const spillId = (await run('fixture_rows',{})).match(/sp_[a-f0-9]{32}/)[0];
  const code = 'const r = await tools.session_archive_expand({spillId:"'+spillId+'",json:true});return [r.content.length,r.content[4500].i,r.remainingCalls]';
  const result=await run('codemode',{code});
  assert.match(result,/9000[\s,]+4500[\s,]+5/);
  const next=JSON.parse(await run('session_archive_expand',{spillId,json:true}));
  assert.equal(next.code,'partial_json');
  assert.equal(next.remainingCalls,4);
});
