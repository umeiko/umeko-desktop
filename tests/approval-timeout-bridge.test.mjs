import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {createServer} from 'node:http';
import {createInterface} from 'node:readline';
import {once} from 'node:events';
import {existsSync, mkdtempSync, readFileSync} from 'node:fs';
import {rm} from 'node:fs/promises';
import {join} from 'node:path';
import {tmpdir} from 'node:os';
import {fileURLToPath} from 'node:url';

test('real Pi continues on timeout, receives a restoration and rechecks the exact action once', {timeout:30000}, async t => {
  const dir = mkdtempSync(join(tmpdir(),'umeko-approval-'));
  const path = join(dir,'result.txt');
  const bridge = fileURLToPath(new URL('../runtime/releases/coding-1.5.2/bridge.mjs',import.meta.url));
  const child = spawn(process.execPath,[bridge],{cwd:dir,windowsHide:true});
  const lines = createInterface({input:child.stdout});
  const send = value => child.stdin.write(JSON.stringify(value)+'\n');
  const requests = [], dialogs = [], expired = [];
  let stderr = '';
  child.stderr.on('data',chunk => stderr += chunk);
  const server = createServer(async(req,res) => {
    let raw = '';
    for await (const chunk of req) raw += chunk;
    const body = JSON.parse(raw);
    requests.push(body.messages);
    const step = requests.length;
    // Retry before approval, try different arguments after approval, then
    // retry the original twice. Only the first matching retry may write.
    const content = step === 3 ? 'changed' : 'original';
    const delta = step <= 5 ? {role:'assistant',tool_calls:[{index:0,id:'write-'+step,type:'function',
      function:{name:'write',arguments:JSON.stringify({path,content})}}]} : {role:'assistant',content:'finished'};
    const chunk = (delta, finish_reason) => 'data: '+JSON.stringify({choices:[{index:0,delta,finish_reason}]})+'\n\n';
    res.writeHead(200,{'Content-Type':'text/event-stream'});
    res.end(chunk(delta,null)+chunk({},step<=5?'tool_calls':'stop')+'data: [DONE]\n\n');
  });
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
  t.after(async() => {
    if (child.exitCode === null) {
      const exit = once(child,'exit');
      child.kill();
      await exit;
    }
    server.close();
    await rm(dir,{recursive:true,force:true,maxRetries:4});
  });
  send({type:'prompt',text:'fixture',workspace:dir,defaultCwd:dir,agentDir:join(dir,'agent'),sessionDir:join(dir,'sessions'),
    gateway:'http://127.0.0.1:'+server.address().port+'/',token:'fixture',model:'text',language:'zh',
    models:[{id:'text',input:['text'],contextWindow:128000}],agent:{safeMode:true,autoCompaction:false},
    approvalTimeoutMs:300,permissionMode:'ask'});
  for await (const line of lines) {
    const event = JSON.parse(line);
    if (event.type === 'error') assert.fail(event.message);
    if (event.type === 'ui_request') {
      dialogs.push(event);
      if (dialogs.length === 2) {
        assert.equal(existsSync(path),false);
        assert.equal(requests.length,3);
        // The already expired id is not a valid response to the current request.
        send({type:'ui_response',id:expired[0].id,value:true});
        send({type:'approval_restored',approvalKey:expired[0].approvalKey,approvalTool:'write'});
      }
      if (dialogs.length > 1) send({type:'ui_response',id:event.id,value:false});
    }
    if (event.type === 'ui_request_cleared' && event.expired) expired.push(event.expired);
    if (event.type === 'done') break;
  }
  assert.equal(requests.length,6,stderr);
  assert.equal(expired.length,1);
  assert.equal(dialogs.length,3);
  assert.equal(dialogs[0].approvalTool,'write');
  assert.notEqual(dialogs[1].approvalKey,dialogs[0].approvalKey);
  assert.equal(dialogs[2].approvalKey,dialogs[0].approvalKey);
  for (const request of requests.slice(1,3)) assert.match(JSON.stringify(request.at(-1)),/审批超时.*未执行/);
  assert.match(JSON.stringify(requests[3]),/已允许.*重试一次 write/);
  assert.match(JSON.stringify(requests[3]),/用户拒绝执行/);
  assert.equal(readFileSync(path,'utf8'),'original');
  assert.match(JSON.stringify(requests[5].at(-1)),/用户拒绝执行/);
});
