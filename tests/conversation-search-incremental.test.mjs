import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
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
  async function run(query,options={},onEvent=()=>{}) {
    const hits=[];
    await search({query,sessions,cache,rg,...options},new AbortController().signal,event=>{
      onEvent(event);
      if(event.items)hits.push(...event.items);
    },last);
    return hits;
  }
  return {file,sessions,run};
}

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
