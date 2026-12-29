import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import {readdirSync,renameSync} from 'node:fs';
import {syncBuiltinESMExports} from 'node:module';
import {join,resolve} from 'node:path';
import {tmpdir} from 'node:os';
import {createHash} from 'node:crypto';
import {spawn,spawnSync} from 'node:child_process';
import {projectSession,search} from '../runtime/conversation-search.mjs';

const rg=resolve('runtime/releases/coding-1.5.2/bin/rg'+(process.platform==='win32'?'.exe':''));
const message=(id,parent,role,text,timestamp=1700000000000)=>({type:'message',id,parentId:parent,message:{role,content:[{type:'text',text}],timestamp}});
async function fixture(t,entries){
  const directory=await fs.mkdtemp(join(tmpdir(),'umeko-search-'));t.after(()=>fs.rm(directory,{recursive:true,force:true}));
  const file=join(directory,'session.jsonl');await fs.writeFile(file,entries.map(e=>JSON.stringify(e)+'\n').join(''));
  return {directory,file,session:{id:'conversation-one',title:'Search fixture',file},cache:join(directory,'cache')};
}
async function run(f,query,options={},extra={}){
  const events=[];await search({query,options,cache:f.cache,workspace:'fixture',sessions:[f.session],rg,...extra},new AbortController().signal,event=>events.push(event));
  return {events,hits:events.filter(e=>e.type==='matches').flatMap(e=>e.items),done:events.at(-1)};
}
test('literal CJK, quoted code, one/two characters and emoji use original visible text',async t=>{
  const f=await fixture(t,[message('u',null,'user','模型 a"b %_ fn 💠'),message('a','u','assistant','fn widget() {}\n模型 ready')]);
  for(const query of ['模型','a"b','%_','fn','💠']){
    const {hits}=await run(f,query);assert.ok(hits.length,query);assert.ok(hits.every(h=>['u','a'].includes(h.entryId)));assert.ok(hits.every(h=>h.hit===query));
  }
  assert.equal((await run(f,'content')).hits.length,0,'JSON field names are excluded');
});
test('session search remains literal on first and cached mixed-language queries',async t=>{
  const f=await fixture(t,[message('u',null,'user','文档整理 API'),message('a','u','assistant','wdzl')]);
  for(let i=0;i<2;i++){
    for(const [query,ids] of [['文档整理 api',['u']],['wendangzhengli',[]],['wdzl',['a']]]){
      assert.deepEqual((await run(f,query)).hits.map(hit=>hit.entryId),ids);
    }
  }
});
test('case, whole-word, regex, role and time filters combine correctly',async t=>{
  const f=await fixture(t,[message('u',null,'user','Widget widgets WIDGET',1000),message('a','u','assistant','Widget foobar',3000)]);
  assert.equal((await run(f,'Widget',{caseSensitive:true,wholeWord:true,role:'user'})).hits.length,1);
  assert.equal((await run(f,'widget',{wholeWord:true})).hits.length,3);
  assert.equal((await run(f,'Widget|foobar',{regex:true,role:'assistant',since:2000,until:4000})).hits.length,2);
  assert.equal((await run(f,'Widget',{role:'assistant',until:2000})).hits.length,0);
  await assert.rejects(run(f,'[',{regex:true}),/regex|parse|PCRE|pattern/i);
});
test('UTF-8 match positions become original UTF-16 offsets and correct line numbers',async t=>{
  const f=await fixture(t,[message('u',null,'user','第一行\n💠模型 %_')]);
  const {hits}=await run(f,'模型');assert.equal(hits[0].offset,6);assert.equal(hits[0].line,2);
});
test('projection resumes complete append lines and rebuilds selected branches without changing source',async t=>{
  const f=await fixture(t,[message('u',null,'user','root'),message('a','u','assistant','old branch')]);
  const directory=join(f.directory,'projection');let p=await projectSession(f.session,directory);
  const time=(await fs.stat(p.file)).mtimeMs;await projectSession(f.session,directory);assert.equal((await fs.stat(p.file)).mtimeMs,time);
  const next=JSON.stringify(message('b','u','assistant','new branch'))+'\n';await fs.appendFile(f.file,next.slice(0,15));
  p=await projectSession(f.session,directory);assert.equal(p.messages.length,2);
  await fs.appendFile(f.file,next.slice(15));p=await projectSession(f.session,directory);assert.deepEqual(p.messages.map(m=>m.entryId),['u','b']);
  f.session.leaf='a';p=await projectSession(f.session,directory);assert.deepEqual(p.messages.map(m=>m.entryId),['u','a']);
  f.session.leaf='b';const before=createHash('sha256').update(await fs.readFile(f.file)).digest('hex');
  assert.equal((await run(f,'old branch')).hits.length,0);assert.equal((await run(f,'new branch')).hits.length,1);
  assert.equal(createHash('sha256').update(await fs.readFile(f.file)).digest('hex'),before);
});
test('multiline results cannot cross distinct messages',async t=>{
  const f=await fixture(t,[message('u',null,'user','alpha\nbeta'),message('a','u','assistant','gamma')]);
  assert.equal((await run(f,'alpha\nbeta')).hits.length,1);assert.equal((await run(f,'beta\ngamma')).hits.length,0);
});
test('source deletion is a visible skipped source; result cap is explicit',async t=>{
  const f=await fixture(t,[message('u',null,'user','hit hit hit hit')]);
  const value=await run(f,'hit',{}, {maxResults:2});assert.equal(value.hits.length,2);assert.equal(value.done.limitHit,true);
  await fs.unlink(f.file);const deleted=await run(f,'hit');assert.equal(deleted.hits.length,0);assert.equal(deleted.done.skipped,1);
});
test('global and scoped queries share workspace caches without matching stale copies',async t=>{
  const f=await fixture(t,[message('u',null,'user','shared text')]);
  const first={...f.session,workspace:'project-a'};
  const second={...f.session,id:'two',workspace:'project-b'};
  const sessions=[first,second];
  const initial=await run(f,'shared',{}, {sessions});
  assert.deepEqual(initial.hits.map(h=>h.sessionId).sort(),[first.id,second.id]);
  assert.equal((await fs.readdir(f.cache)).length,2);
  const local=await run(f,'shared',{}, {workspace:'project-b',sessions:[second]});
  assert.deepEqual(local.hits.map(h=>h.sessionId),[second.id]);
  // A move leaves the old copy in another searched project's cache.
  const moved=await run(f,'shared',{}, {sessions:[{...first,workspace:'project-b'},{...second,workspace:'project-a'}]});
  assert.deepEqual(moved.hits.map(h=>h.sessionId).sort(),[first.id,second.id]);
  assert.equal((await fs.readdir(f.cache)).length,2);
});
test('a streaming tail is a separate projection and keeps the durable cache unchanged',async t=>{
  const f=await fixture(t,[message('u',null,'user','durable question')]);
  await run(f,'durable');
  const directory=join(f.cache,createHash('sha256').update('fixture').digest('hex').slice(0,32));
  const files=await fs.readdir(directory);const native=join(directory,files.find(name=>name.endsWith('.txt')));
  const before=(await fs.stat(native)).mtimeMs;
  f.session.live=[{entryId:'live:tail',role:'assistant',text:'still streaming 💠',sourceIndex:1}];
  const {hits}=await run(f,'streaming');assert.equal(hits.length,1);assert.equal(hits[0].entryId,'live:tail');assert.equal(hits[0].sessionId,f.session.id);
  assert.equal((await fs.stat(native)).mtimeMs,before);
  f.session.live=[];assert.equal((await run(f,'streaming')).hits.length,0);
});
test('worker cancels stale queries and streams only the final generation after replacement',async t=>{
  const entries=Array.from({length:3000},(_,i)=>message('id-'+i,i?'id-'+(i-1):null,'user','searchable old text '+i));
  const f=await fixture(t,entries);const worker=spawn(process.execPath,[resolve('runtime/conversation-search.mjs')],{stdio:['pipe','pipe','pipe']});
  t.after(()=>worker.kill());let output='';worker.stdout.on('data',b=>{output+=b.toString();});
  const job={type:'search',cache:f.cache,workspace:'fixture',sessions:[f.session],rg};
  worker.stdin.write(JSON.stringify({...job,id:1,query:'old'})+'\n');
  worker.stdin.write(JSON.stringify({...job,id:2,query:'does-not-exist'})+'\n');
  await new Promise((resolve,reject)=>{const until=Date.now()+10000;const timer=setInterval(()=>{if(output.includes('"id":2,"type":"done"')){clearInterval(timer);resolve();}else if(Date.now()>until){clearInterval(timer);reject(new Error(output));}},20);});
  const events=output.trim().split('\n').map(JSON.parse);assert.ok(events.some(e=>e.id===2 && e.type==='done'));assert.ok(!events.some(e=>e.id===1 && e.type==='matches'));
});

// Intercept only explicit FileHandle.write calls. Metadata and all reads still
// go through the real filesystem, including when a body write is interrupted.
async function interceptWrites(t,f,intercept) {
  const handle=await fs.open(f.file,'r');
  const prototype=Object.getPrototypeOf(handle);
  await handle.close();
  const original=prototype.write;
  return t.mock.method(prototype,'write',function(...args){
    return intercept(original.bind(this),...args);
  });
}

test('bounded batches preserve UTF-8 slices, CRLF, large messages and a final short block',async t=>{
  const texts=[...Array(800).fill('组件💠'.repeat(12)), '大'.repeat(30000), '末尾\r\n💠目标\n下一行'];
  const f=await fixture(t,texts.map((text,i)=>message(String(i),i?String(i-1):null,'user',text)));
  const writes=[];
  const hook=await interceptWrites(t,f,(write,data,at,length,position)=>{
    writes.push({length,position});
    return write(data,at,length,position);
  });
  const p=await projectSession(f.session,f.cache);
  assert.equal(writes.length,4);
  assert.equal(writes[2].length,Buffer.byteLength(texts[800])+1);
  assert.equal(writes[3].position,p.messages.at(-1).start);
  const body=await fs.readFile(p.file);
  assert.equal(p.bytes,body.length);
  assert.equal(p.messages.length,texts.length);
  for (const [i,row] of p.messages.entries()) {
    assert.equal(row.entryId,String(i));
    assert.equal(body.subarray(row.start,row.start+row.length).toString(),texts[i]+'\n');
  }
  assert.deepEqual(p.messages.at(-1).lineOffsets,[0,4,9]);
  await projectSession(f.session,f.cache);
  assert.equal(writes.length,4,'hot hits do not write');
  hook.mock.restore();
  const {hits}=await run(f,'目标\n下一行',{regex:true});
  assert.deepEqual(hits.map(h=>[h.entryId,h.line,h.offset]),[['801',2,6]]);
});

test('incremental append writes only the new rows and invalidates omitted and replaced messages',async t=>{
  const f=await fixture(t,[message('root',null,'user','original')]);
  const first=await projectSession(f.session,f.cache);
  const positions=[];
  const hook=await interceptWrites(t,f,(write,data,at,length,position)=>{
    positions.push(position);
    return write(data,at,length,position);
  });
  await fs.appendFile(f.file,JSON.stringify(message('reply','root','assistant','response'))+'\n');
  const appended=await projectSession(f.session,f.cache);
  assert.deepEqual(positions,[first.bytes]);
  assert.equal(await fs.readFile(appended.file,'utf8'),'original\nresponse\n');
  hook.mock.restore();
  await fs.appendFile(f.file,JSON.stringify({type:'context_edit',id:'edit',parentId:'reply',targetId:'root',replacement:null})+'\n');
  const edited=await projectSession(f.session,f.cache);
  assert.deepEqual(edited.messages.map(m=>m.entryId),['reply']);
  assert.equal(await fs.readFile(edited.file,'utf8'),'response\n');
  await projectSession({...f.session,leaf:'root'},f.cache);
  assert.equal((await projectSession(f.session,f.cache)).leaf,'edit','default follows latest, not last selected leaf');
  await fs.writeFile(f.file,JSON.stringify(message('root',null,'user','replacement'))+'\n');
  const replaced=await projectSession(f.session,f.cache);
  assert.equal(await fs.readFile(replaced.file,'utf8'),'replacement\n');
  await fs.truncate(f.file);
  const empty=await projectSession(f.session,f.cache);
  assert.deepEqual(empty.messages,[]);
  assert.equal(empty.bytes,0);
});

test('concurrent disk readers see the committed prefix while another block is being written',async t=>{
  const f=await fixture(t,[message('a',null,'user','committed')]);
  const first=await projectSession(f.session,f.cache);
  const meta=join(f.cache,first.key+'.json');
  await fs.appendFile(f.file,JSON.stringify(message('b','a','assistant','中'.repeat(30000)))+'\n'+
    JSON.stringify(message('c','b','user','tail'))+'\n');
  const paused=Promise.withResolvers(), resume=Promise.withResolvers();
  await interceptWrites(t,f,async (write,...args)=>{
    const result=await write(...args);
    paused.resolve();
    await resume.promise;
    return result;
  });
  const update=projectSession(f.session,f.cache);
  await Promise.race([paused.promise,update]);
  const reader=projectSession(f.session,f.cache);
  try {
    const [body,index]=await Promise.all([fs.readFile(first.file,'utf8'),fs.readFile(meta,'utf8')]);
    assert.equal(body,'committed\n');
    assert.equal(JSON.parse(index).leaf,'a');
  } finally { resume.resolve(); }
  const [published,read]=await Promise.all([update,reader]);
  assert.equal(read.textIdentity,published.textIdentity);
  assert.equal(read.leaf,'c');
  assert.equal(await fs.readFile(read.file,'utf8'),'committed\n'+'中'.repeat(30000)+'\ntail\n');
});

test('short writes resume at the exact byte even inside a UTF-8 character',async t=>{
  const f=await fixture(t,[message('a',null,'user','💠中文'),message('b','a','assistant','complete')]);
  const hook=await interceptWrites(t,f,(write,data,at,length,position)=>write(data,at,Math.min(length,3),position));
  const p=await projectSession(f.session,f.cache);
  assert.ok(hook.mock.callCount()>1);
  assert.equal(await fs.readFile(p.file,'utf8'),'💠中文\ncomplete\n');
});

for (const failure of ['cancel','zero progress','disk full','metadata rename','text rename']) {
  test(failure+' preserves the prior pair and allows a clean retry',async t=>{
    const f=await fixture(t,[message('a',null,'user','old')]);
    const first=await projectSession(f.session,f.cache);
    const meta=join(f.cache,first.key+'.json');
    const original=await fs.readFile(meta,'utf8');
    await fs.appendFile(f.file,JSON.stringify(message('b','a','assistant','x'.repeat(70000)))+'\n'+
      JSON.stringify(message('c','b','user','end'))+'\n');
    const controller=new AbortController();
    let hook;
    if (failure.endsWith('rename')) {
      const rename=fs.rename;
      hook=t.mock.method(fs,'rename',async (from,to)=>{
        if (to===(failure==='text rename'?first.file:meta)) throw new Error('rename failed');
        return rename(from,to);
      });
      syncBuiltinESMExports();
    } else {
      hook=await interceptWrites(t,f,async (write,data,at,length,position)=>{
        if (position===first.bytes) {
          const result=await write(data,at,length,position);
          if (failure==='cancel') controller.abort();
          return result;
        }
        if (failure==='zero progress') return {bytesWritten:0};
        throw new Error('ENOSPC');
      });
    }
    try {
      const errors={'cancel':/AbortError/,'zero progress':/no progress/,'disk full':/ENOSPC/};
      await assert.rejects(projectSession(f.session,f.cache,controller.signal),errors[failure] || /rename failed/);
    } finally { hook.mock.restore();syncBuiltinESMExports(); }
    assert.equal(await fs.readFile(first.file,'utf8'),'old\n');
    assert.equal(await fs.readFile(meta,'utf8'),original);
    assert.deepEqual((await fs.readdir(f.cache)).sort(),[first.key+'.json',first.key+'.txt']);
    const retry=await projectSession(f.session,f.cache);
    assert.equal(retry.leaf,'c');
    assert.equal(await fs.readFile(retry.file,'utf8'),'old\n'+'x'.repeat(70000)+'\nend\n');
  });
}

test('restart after a torn same-size branch swap never trusts unrelated text',async t=>{
  const f=await fixture(t,[message('a',null,'user','left'),message('b',null,'user','next')]);
  await projectSession({...f.session,leaf:'a'},f.cache);
  // Exit after replacing the body but before publishing the new index.
  const child=spawnSync(process.execPath,['--input-type=module','-e',`
    import fs from 'node:fs/promises';
    import {syncBuiltinESMExports} from 'node:module';
    import {projectSession} from './runtime/conversation-search.mjs';
    const rename=fs.rename;
    fs.rename=async (from,to)=>{
      await rename(from,to);
      if (to.endsWith('.txt')) process.exit(83);
    };
    syncBuiltinESMExports();
    await projectSession(JSON.parse(process.argv[1]),process.argv[2]);
  `,JSON.stringify(f.session),f.cache],{windowsHide:true,encoding:'utf8'});
  assert.equal(child.status,83,child.stderr);
  assert.ok((await fs.readdir(f.cache)).some(name=>name.endsWith('.tmp')));
  assert.equal((await fs.readdir(f.cache)).some(name=>name.endsWith('.json')),false);
  const restarted=await import('../runtime/conversation-search.mjs?restart');
  const recovered=await restarted.projectSession(f.session,f.cache);
  assert.equal(recovered.messages[0].entryId,'b');
  assert.equal(await fs.readFile(recovered.file,'utf8'),'next\n');
  assert.deepEqual((await fs.readdir(f.cache)).sort(),[recovered.key+'.json',recovered.key+'.txt']);
});

test('a source change mid-batch cannot publish a stale projection',async t=>{
  const f=await fixture(t,[message('a',null,'user','before')]);
  const hook=await interceptWrites(t,f,async (write,...args)=>{
    await fs.appendFile(f.file,JSON.stringify(message('b','a','assistant','after'))+'\n');
    return write(...args);
  });
  await assert.rejects(projectSession(f.session,f.cache),/changed during/);
  assert.deepEqual(await fs.readdir(f.cache),[]);
  hook.mock.restore();
  const retry=await projectSession(f.session,f.cache);
  assert.equal(await fs.readFile(retry.file,'utf8'),'before\nafter\n');
});

test('rg cannot map a replaced projection to a prepared entry ID',async t=>{
  const f=await fixture(t,[message('a',null,'user','match old')]);
  const replacement=join(f.directory,'replacement');
  await fs.writeFile(replacement,'match new\n');
  const events=[];
  await search({query:'match',cache:f.cache,sessions:[f.session],rg},new AbortController().signal,event=>{
    events.push(event);
    if (event.type==='searching') {
      const folder=join(f.cache,readdirSync(f.cache)[0]);
      renameSync(replacement,join(folder,readdirSync(folder).find(name=>name.endsWith('.txt'))));
    }
  });
  assert.equal(events.at(-1).count,0);
  assert.equal(events.at(-1).skipped,1);
  assert.ok(events.some(e=>e.type==='source_error' && e.sessionId===f.session.id));
});

test('a block boundary never exposes hidden attachment text, paths or tool results',async t=>{
  const visible='x'.repeat(65534);
  const hidden='\n\n附件（用户提供的路径：/hidden-fixture/file）\n<!-- umeko-attachments:ZmFrZQ== -->';
  const f=await fixture(t,[message('a',null,'user',visible+hidden),
    message('b','a','toolResult','hidden-fixture'),message('c','b','assistant','visible')]);
  const p=await projectSession(f.session,f.cache);
  assert.equal(await fs.readFile(p.file,'utf8'),visible+'\nvisible\n');
  assert.equal((await run(f,'hidden-fixture')).hits.length,0);
});

test('desktop attachment lists and live tool output stay out of cache and rg results',async t=>{
  const header='\n\n附件（用户提供的路径；按需使用原生工具读取）：\n';
  const list=header+'- file: C:\\private-fixture\\a\n- image: /private-fixture/b\n- folder: /private-fixture/c\n'+
    '- web: https://private-fixture.example.org\n- terminal: {"widget":"terminal","terminalId":"terminal-ID-123456789abc","name":"private-fixture"}';
  const prose='explain'+header+'- file: sample\nordinary prose';
  const f=await fixture(t,[message('a',null,'user','x'.repeat(65535)+list),
    message('b','a','user','请查看这些附件。'+list),message('c','b','user',prose)]);
  f.session.live=[{entryId:'d',role:'user',text:'still visible'+list},
    {entryId:'e',role:'toolResult',text:'private-fixture'}];
  const result=await run(f,'private-fixture');
  assert.deepEqual(result.hits.map(h=>h.entryId),[]);
  assert.equal(result.done.skipped,0);
  const folder=join(f.cache,(await fs.readdir(f.cache))[0]);
  const bodies=await Promise.all((await fs.readdir(folder)).filter(n=>n.endsWith('.txt')).map(n=>fs.readFile(join(folder,n),'utf8')));
  assert.deepEqual(bodies.sort(),['still visible\n','x'.repeat(65535)+'\n'+prose+'\n']);
});

test('a locked text file can roll back even if there is no space to rewrite metadata',async t=>{
  const f=await fixture(t,[message('a',null,'user','prefix')]);
  const first=await projectSession(f.session,f.cache);
  const meta=join(f.cache,first.key+'.json'), original=await fs.readFile(meta,'utf8');
  await fs.appendFile(f.file,JSON.stringify(message('b','a','user','suffix'))+'\n');
  const rename=fs.rename, writeFile=fs.writeFile;
  let locked=false;
  const lock=t.mock.method(fs,'rename',async (from,to)=>{
    if (to===first.file) { locked=true;throw Object.assign(new Error('locked'),{code:'EPERM'}); }
    return rename(from,to);
  });
  const full=t.mock.method(fs,'writeFile',async (...args)=>{
    if (locked) throw Object.assign(new Error('disk full'),{code:'ENOSPC'});
    return writeFile(...args);
  });
  syncBuiltinESMExports();
  try { await assert.rejects(projectSession(f.session,f.cache),{code:'EPERM'}); }
  finally { lock.mock.restore();full.mock.restore();syncBuiltinESMExports(); }
  assert.equal(await fs.readFile(meta,'utf8'),original);
  assert.equal(await fs.readFile(first.file,'utf8'),'prefix\n');
  assert.equal((await fs.readdir(f.cache)).length,2);
});

test('reload appends across exact and oversized blocks and removes an omitted prefix',async t=>{
  const prefix='前💠', exact='中'.repeat(21845), large='💠'.repeat(16384), last='末尾';
  const f=await fixture(t,[message('a',null,'user',prefix)]);
  const first=await projectSession(f.session,f.cache);
  await fs.appendFile(f.file,[message('b','a','assistant',exact),message('c','b','user',large),
    message('d','c','assistant',last)].map(row=>JSON.stringify(row)+'\n').join(''));
  const positions=[];
  const hook=await interceptWrites(t,f,(write,data,at,length,position)=>{
    positions.push(position);
    return write(data,at,Math.min(length,8191),position);
  });
  const {projectSession:reload}=await import('../runtime/conversation-search.mjs?append');
  const next=await reload(f.session,f.cache);
  hook.mock.restore();
  assert.equal(positions[0],first.bytes);
  assert.equal(positions[1],first.bytes+8191);
  assert.deepEqual(next.messages.map(row=>[row.start,row.length]),[[0,8],[8,65536],[65544,65537],[131081,7]]);
  assert.equal(await fs.readFile(next.file,'utf8'),[prefix,exact,large,last,''].join('\n'));
  await fs.appendFile(f.file,JSON.stringify({type:'context_edit',id:'edit',parentId:'d',targetId:'b',replacement:null})+'\n');
  const {projectSession:reopen}=await import('../runtime/conversation-search.mjs?omit');
  const edited=await reopen(f.session,f.cache);
  assert.deepEqual(edited.messages.map(row=>[row.entryId,row.start]),[['a',0],['c',8],['d',65545]]);
  assert.equal(await fs.readFile(edited.file,'utf8'),[prefix,large,last,''].join('\n'));
});

test('metadata ENOSPC after a partial write leaves no staging files or open body handles',async t=>{
  const f=await fixture(t,[message('a',null,'user','before')]);
  const first=await projectSession(f.session,f.cache);
  await fs.appendFile(f.file,JSON.stringify(message('b','a','assistant','after'))+'\n');
  const open=fs.open, writeFile=fs.writeFile, handles=[];
  const tracking=t.mock.method(fs,'open',async (...args)=>{
    const handle=await open(...args);
    handles.push(handle);
    return handle;
  });
  const full=t.mock.method(fs,'writeFile',async (path,data,options)=>{
    await writeFile(path,data.slice(0,20),options);
    throw Object.assign(new Error('no space'),{code:'ENOSPC'});
  });
  syncBuiltinESMExports();
  try { await assert.rejects(projectSession(f.session,f.cache),{code:'ENOSPC'}); }
  finally { tracking.mock.restore();full.mock.restore();syncBuiltinESMExports(); }
  assert.ok(handles.length && handles.every(handle=>handle.fd===-1));
  assert.deepEqual((await fs.readdir(f.cache)).sort(),[first.key+'.json',first.key+'.txt']);
  assert.equal(await fs.readFile(first.file,'utf8'),'before\n');
  assert.equal(JSON.parse(await fs.readFile(join(f.cache,first.key+'.json'),'utf8')).leaf,'a');
});

test('open readers retain their original bytes while a new reader sees the append',async t=>{
  const f=await fixture(t,[message('a',null,'user','before')]);
  const first=await projectSession(f.session,f.cache);
  const reader=await fs.open(first.file,'r');
  try {
    await fs.appendFile(f.file,JSON.stringify(message('b','a','assistant','after'))+'\n');
    const next=await projectSession(f.session,f.cache);
    assert.equal(await reader.readFile('utf8'),'before\n');
    assert.equal(await fs.readFile(next.file,'utf8'),'before\nafter\n');
  } finally { await reader.close(); }
  assert.equal((await fs.readdir(f.cache)).length,2);
});

test('v1 indexes without a body identity are rebuilt before reuse',async t=>{
  const f=await fixture(t,[message('a',null,'user','public')]);
  const first=await projectSession(f.session,f.cache);
  const meta=join(f.cache,first.key+'.json');
  const legacy=JSON.parse(await fs.readFile(meta,'utf8'));
  assert.equal(legacy.version,1);
  delete legacy.textIdentity;
  delete legacy.latest;
  await fs.writeFile(meta,JSON.stringify(legacy));
  await fs.writeFile(first.file,'hidden\n');
  const {projectSession:reload}=await import('../runtime/conversation-search.mjs?legacy');
  const fresh=await reload(f.session,f.cache);
  assert.equal(await fs.readFile(fresh.file,'utf8'),'public\n');
  assert.equal(fresh.version,1);
});
