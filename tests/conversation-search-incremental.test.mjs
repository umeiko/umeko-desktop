import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {unlinkSync,writeFileSync} from 'node:fs';
import childProcess from 'node:child_process';
import {syncBuiltinESMExports} from 'node:module';
import {join,resolve} from 'node:path';
import {tmpdir} from 'node:os';
import {search} from '../runtime/conversation-search.mjs';

function line(id,parentId,content) {
  return JSON.stringify({type:'message',id,parentId,message:{role:'user',content}})+'\n';
}

async function fixture(t) {
  const root=await fs.mkdtemp(join(tmpdir(),'search-'));
  t.after(()=>fs.rm(root,{recursive:true,force:true}));
  const file=join(root,'中文 💠.jsonl');
  const sessions=[{id:'one',file,title:'Title'}];
  const cache=join(root,'cache'),last={};
  const rg=resolve('runtime/releases/coding-1.5.2/bin/rg'+(process.platform==='win32'?'.exe':''));
  async function run(query,options={},onEvent=()=>{},signal=new AbortController().signal) {
    const hits=[];
    await search({query,sessions,cache,rg,...options},signal,event=>{
      onEvent(event);
      if(event.items)hits.push(...event.items);
    },last);
    return hits;
  }
  return {file,sessions,run,last,cache};
}

for(const target of ['projection','source'])test('warm replay rejects a replaced '+target,async t=>{
  const {file,run,last}=await fixture(t);
  await fs.writeFile(file,line('a',null,'old'));
  assert.equal((await run('old')).length,1);
  const [projection]=last.rows.keys();
  const events=[];
  const hits=await run('old',{},event=>{
    events.push(event);
    if(event.type==='searching'){
      if(target==='projection')unlinkSync(projection);
      else writeFileSync(file,line('b',null,'changed'));
    }
  });
  assert.deepEqual(hits,[]);
  assert.equal(events.at(-1).skipped,1);
  assert.equal(events.find(e=>e.type==='source_error').sessionId,'one');
});

for(const target of ['source','projection'])test('chunked replay stops after replacing '+target,async t=>{
  const {file,run,last}=await fixture(t);
  await fs.writeFile(file,line('a',null,'hit '.repeat(101)));
  assert.equal((await run('hit')).length,101);
  const [projection]=last.rows.keys();
  const events=[];
  const hits=await run('hit',{},event=>{
    events.push(event);
    if(event.type==='matches' && event.items[0].offset===0) {
      assert.equal(event.items.length,50);
      writeFileSync(target==='source' ? file : projection,'changed');
    }
  });
  assert.equal(hits.length,50);
  assert.deepEqual(events.filter(e=>e.type==='source_error').map(e=>e.sessionId),['one']);
  assert.deepEqual(events.at(-1),{type:'done',count:50,skipped:1,limitHit:false});
});

test('capped replay preserves rg diagnostics while a later file is streaming',async t=>{
  const {file,run,last,sessions}=await fixture(t);
  await fs.writeFile(file,line('a',null,'hit'));
  sessions.push({...sessions[0],id:'two'});
  assert.equal((await run('hit')).length,2);
  const [first]=last.rows.keys();
  sessions[0].title='uncached';
  // Keep the real rg stdout pipe busy until the cached second row hits the cap.
  sessions.push({id:'three',file:file+'.tail',title:'tail'});
  await fs.writeFile(file+'.tail',line('b',null,'hit\n'.repeat(20000)));
  await assert.rejects(run('hit',{maxResults:1},event=>{
    if(event.type==='searching')unlinkSync(first);
  }),/os error 2/);
});

test('long multiline literal fits the Windows command line',async t=>{
  const {file,run}=await fixture(t);
  const query='x'.repeat(24500)+'\ny';
  await fs.writeFile(file,line('a',null,query));
  assert.equal((await run(query,{options:{caseSensitive:true}})).length,1);
});

test('a failed rg scan cannot be hidden by a later capped cached hit',async t=>{
  const {file,run,last,sessions}=await fixture(t);
  await fs.writeFile(file,line('a',null,'hit'));
  sessions.push({...sessions[0],id:'two'});
  assert.equal((await run('hit')).length,2);
  const [first]=last.rows.keys();
  sessions[0].title='uncached';
  await assert.rejects(run('hit',{maxResults:1},event=>{
    if(event.type==='searching')unlinkSync(first);
  }),/\.txt/);
});

async function catalog(t,text) {
  const f=await fixture(t);
  await fs.writeFile(f.file,line('a',null,text));
  for(let i=1;i<360;i++)f.sessions.push({...f.sessions[0],id:String(i)});
  return f;
}

test('360 warm sources fit with an 8000 character query and escaped quotes',async t=>{
  const query='ab" '.repeat(2000);
  const {run,sessions}=await catalog(t,query);
  await run('missing');
  const hits=await run(query,{options:{caseSensitive:true}});
  assert.deepEqual(hits.map(h=>h.sessionId),sessions.map(s=>s.id));
});

test('a single oversized pattern stays literal and out of the Windows command line',async t=>{
  const {file,run}=await fixture(t);
  const query='x.'.repeat(18000);
  await fs.writeFile(file,line('a',null,query));
  assert.equal((await run(query,{options:{caseSensitive:true}})).length,1);
});

test('cancellation waits for the active rg child to close',async t=>{
  const {file,run}=await fixture(t);
  await fs.writeFile(file,line('a',null,'hit '.repeat(10000)));
  const controller=new AbortController();
  const spawn=childProcess.spawn;
  let closed=false;
  const hook=t.mock.method(childProcess,'spawn',(...args)=>{
    const child=spawn(...args);
    child.once('spawn',()=>controller.abort());
    child.once('close',()=>{closed=true;});
    return child;
  });
  syncBuiltinESMExports();
  try {
    await assert.rejects(run('hit',{},()=>{},controller.signal),{name:'AbortError'});
    assert.equal(closed,true);
  } finally {
    hook.mock.restore();
    syncBuiltinESMExports();
  }
});

test('a result cap stops prefetch before the rest of 360 sources',async t=>{
  const {run,cache}=await catalog(t,'hit');
  assert.equal((await run('hit',{maxResults:1})).length,1);
  const files=await fs.readdir(cache,{recursive:true});
  assert.ok(files.filter(name=>name.endsWith('.txt')).length<=12+96);
  assert.ok(!files.some(name=>name.endsWith('.tmp')));
});

test('a zero-hit row with a huge title exceeds the repeat cache budget',async t=>{
  const {file,run,last,sessions}=await fixture(t);
  sessions[0].title='大'.repeat(600000);
  await fs.writeFile(file,line('a',null,'other'));
  assert.deepEqual(await run('absent'),[]);
  assert.equal(last.rows.size,0);
});

test('a rewritten prefix with unchanged tail followed by append discards cached text',async t=>{
  const {file,run}=await fixture(t);
  const tail='malformed\n'+line('b','a','中'.repeat(4000));
  await fs.writeFile(file,line('a',null,'old')+tail);
  assert.equal((await run('old')).length,1);
  await fs.writeFile(file,line('a',null,'new')+tail+line('c','b','suffix'));
  assert.deepEqual(await run('old'),[]);
  assert.deepEqual((await run('new|suffix',{options:{regex:true}})).map(h=>h.entryId),['a','c']);
});

test('repeat results follow title, options, selected leaf, truncation and deletion',async t=>{
  const {file,sessions,run}=await fixture(t);
  await fs.writeFile(file,line('a',null,'Hit')+line('b','a','hit'));
  assert.equal((await run('hit')).length,2);
  assert.equal((await run('hit',{maxResults:1})).length,1);
  sessions[0].title='新标题';
  assert.equal((await run('hit'))[0].title,'新标题');
  sessions[0].leaf='a';
  assert.deepEqual((await run('hit')).map(h=>h.entryId),['a']);
  assert.deepEqual(await run('hit',{options:{caseSensitive:true}}),[]);
  delete sessions[0].leaf;
  await fs.truncate(file);
  assert.deepEqual(await run('hit'),[]);
  await fs.unlink(file);
  let done;
  await run('hit',{},event=>done=event);
  assert.equal(done.skipped,1);
});

test('first matches arrive before later sources finish, with stable order and a global limit',async t=>{
  const {file,sessions,run}=await fixture(t);
  await fs.writeFile(file,line('a',null,'目标'));
  const slow=file+'.last';
  await fs.copyFile(file,slow);
  for(let i=1;i<40;i++)sessions.push({id:String(i),file:i===39?slow:file,title:'Same'});
  const gate=Promise.withResolvers();
  const read=fs.readFile;
  const hook=t.mock.method(fs,'readFile',async (path,...args)=>{
    if(path===slow)await gate.promise;
    return read(path,...args);
  });
  syncBuiltinESMExports();
  let timeout=false;
  const timer=setTimeout(()=>{timeout=true;gate.resolve();},10000);
  try {
    const hits=await run('目标',{},event=>{if(event.items)gate.resolve();});
    assert.equal(timeout,false);
    assert.deepEqual(hits.map(h=>h.sessionId),sessions.map(s=>s.id));
    sessions[3].title='changed';
    sessions[28].title='changed';
    const mixed=await run('目标');
    assert.deepEqual(mixed.map(h=>[h.sessionId,h.title]),sessions.map(s=>[s.id,s.title]));
    const limited=await run('目标',{maxResults:15});
    assert.deepEqual(limited,mixed.slice(0,15));
  } finally {
    clearTimeout(timer);
    gate.resolve();
    hook.mock.restore();
    syncBuiltinESMExports();
  }
});
