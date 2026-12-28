import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, writeFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createQuickOcr} from '../runtime/quick-ocr.mjs';

function fixture(t, remote) {
  const cwd = mkdtempSync(join(tmpdir(),'umeko-quick-ocr-'));
  t.after(()=>rmSync(cwd,{recursive:true,force:true}));
  const files = ['normal image.png','failed.png'].map(name=>join(cwd,name));
  for (const path of files) writeFileSync(path,path);
  const sessionManager = {getCwd:()=>cwd,getSessionId:()=>'A'};
  const ctx = {sessionManager,cwd};
  const calls = [], approvals = [], events = [], entries = [];
  const policy = {engines:['quick-ocr','complex-ocr'],allowed:true};
  const config = {remoteWorkspace:remote, auxiliaryVision:{ocrFallback:policy}};
  const installed = {ok:true,assets:[{state:'installed',paths:{engine:'native',models:'weights',model:'gguf',projector:'mmproj'}}]};
  const f = {ctx,files,policy,approvals,calls,events,entries,installed,controller:new AbortController(),
    request:async()=>installed, recognize:path=>({ok:true,text:path===files[0]?'Read me':''}),
    reload:async()=>{calls.push('reload');}};
  const host = createQuickOcr({getRemoteFs:()=>remote, getConfig:()=>config, emit:e=>events.push(e),
    request:async(...args)=>f.request(...args), prepareCommand:async cmd=>({...cmd,file:'sandbox'}),
    run:async(file,args)=>{assert.equal(file,'sandbox');calls.push(args);return {stdout:JSON.stringify(f.recognize(args.at(-1)))};}});
  f.prepare = (paths=files,text='OCR')=>host.prepare({ocrFiles:paths,text},ctx,f.controller.signal,
    async paths=>{approvals.push(paths);return {providerId:'p',model:'vision'};},f.reload);
  f.project = messages=>host.project({messages},ctx,{appendEntry:(_,entry)=>entries.push(entry)},'receipt');
  f.host=host;
  return f;
}

test('mixed batches expose only failed originals, once per turn, with immutable user content', async t=>{
  const f=fixture(t);
  const [good,bad]=f.files;
  await f.prepare([good,bad,bad]);
  assert.deepEqual(f.calls,[['--model-dir','weights','--',good],['--model-dir','weights','--',bad],'reload']);
  assert.deepEqual(f.approvals,[[bad]]);
  const messages=[{role:'user',content:'Read',timestamp:5}];
  assert.match(f.project(messages).messages[0].content,/Read me/);
  assert.equal(messages[0].content,'Read');
  f.project(messages);
  assert.deepEqual(f.entries.map(e=>e.tool.state),['done','error']);
  assert.throws(()=>f.host.verify(f.ctx,good,Buffer.from(good)));
  assert.throws(()=>f.host.verify({sessionManager:{getSessionId:()=>'B'}},bad,Buffer.from(bad)));
  assert.equal(f.host.verify(f.ctx,bad,Buffer.from(bad)).model,'vision');
  await f.prepare([good]);
  assert.equal(f.host.authorized,false);
  assert.throws(()=>f.host.verify(f.ctx,bad,Buffer.from(bad)));
});

test('missing assets install through the manager before recognition',async t=>{
  const f=fixture(t), ops=[];
  f.request = async (operation,args)=>{
    ops.push([operation,args.id]);
    if (ops.length===1) return {ok:true,assets:[{state:'missing'}]};
    if (ops.length===2) return {ok:true,jobId:'job1'};
    if (ops.length===3) return {ok:true,jobs:[{id:'job1',status:'done'}]};
    return f.installed;
  };
  await f.prepare([f.files[0]],'整理表格');
  assert.deepEqual(ops,[['localCapabilities.get','complex-ocr'],['localCapabilities.download','complex-ocr'],
    ['jobs.get','job1'],['localCapabilities.get','complex-ocr']]);
  assert.deepEqual(f.calls,[['--model','gguf','--mmproj','mmproj','--task','table','--json','--',f.files[0]]]);
  assert.deepEqual(f.approvals,[]);
});

test('no approval on setup, access, disabled, partial, malformed or cancelled tasks',async t=>{
  const f=fixture(t);
  await f.prepare([]);
  await f.prepare([join(f.ctx.cwd,'missing.png')]);
  f.policy.engines=[];
  await f.prepare();
  assert.equal(f.calls.length,0);
  f.policy.engines=['quick-ocr'];
  const ask=f.request;
  f.request=async()=>({ok:false,error:'offline'});
  await f.prepare();
  f.request=ask;
  for (const response of [{},{ok:true,text:'partial',truncated:true},{ok:true,text:'',truncated:true}]) {
    f.recognize=()=>response;
    await f.prepare();
  }
  f.recognize=()=>{throw new Error('EACCES');};
  await f.prepare();
  f.policy.allowed=false;
  f.recognize=()=>({ok:true,text:''});
  await f.prepare();
  f.policy.allowed=true;
  f.recognize=()=>{f.controller.abort();return {ok:true,text:''};};
  await assert.rejects(f.prepare(),{name:'AbortError'});
  assert.deepEqual(f.approvals,[]);
  assert.equal(f.host.authorized,false);
});

test('a failed session reload revokes the temporary permission',async t=>{
  const f=fixture(t);
  f.reload=async()=>{throw new Error('reload failed');};
  await f.prepare();
  assert.deepEqual(f.approvals,[[f.files[1]]]);
  assert.equal(f.host.authorized,false);
  assert.match(f.project([{role:'user',content:''}]).messages[0].content,/reload failed/);
});

test('remote OCR reads downloaded bytes and grants only the server path', async t=>{
  const server = '/project/attachments/failed.png';
  const f = fixture(t, {
    resolve:async path=>{assert.equal(path,'attachments/failed.png');return server;},
    stat:async()=>({isFile:true,size:100}),
    download:async path=>{assert.equal(path,server);return f.files[1];}
  });
  await f.prepare(['attachments/failed.png']);
  assert.deepEqual(f.approvals,[[server]]);
  const bytes = Buffer.from(f.files[1]);
  assert.equal(f.host.verify(f.ctx,server,bytes).model,'vision');
  assert.throws(()=>f.host.verify(f.ctx,f.files[1],bytes));
  assert.throws(()=>f.host.verify(f.ctx,server,Buffer.from('changed')));
});

test('OCR runtime lease is released on success, execution error, and abort', async t => {
  const cwd = mkdtempSync(join(tmpdir(), 'umeko-ocr-lease-'));
  t.after(() => rmSync(cwd, {recursive:true, force:true}));
  const path = join(cwd, 'lease.png'); writeFileSync(path, 'lease fixture');
  async function scenario(mode) {
    const controller = new AbortController(), events = [], calls = [];
    const config = {auxiliaryVision:{ocrFallback:{engines:['quick-ocr'], allowed:false}}};
    const host = createQuickOcr({getConfig:()=>config, getRemoteFs:()=>null, emit:e=>events.push(e),
      request:async()=>({ok:true, assets:[{state:'installed', paths:{engine:'stale'}}]}),
      prepareCommand:async command=>{ calls.push(['prepare', command.file]); return command; },
      acquireRuntimeLease:async args => { calls.push(['acquire', args]); return {leaseId:'lease-1', paths:{engine:'engine', models:'models'}}; },
      releaseRuntimeLease:async args => { calls.push(['release', args]); },
      run:async (_file, _args, options) => {
        if (mode === 'abort') { controller.abort(); options.signal.throwIfAborted(); }
        if (mode === 'error') throw new Error('spawn failed');
        return {stdout:'{"ok":true,"text":"recognized"}'};
      }});
    const session = {sessionManager:{getCwd:()=>cwd, getSessionId:()=>'lease-session'}};
    const run = host.prepare({ocrFiles:[path], text:'OCR'}, session, controller.signal, async()=>undefined, async()=>{});
    if (mode === 'abort') await assert.rejects(run, {name:'AbortError'});
    else await run;
    assert.deepEqual(calls, [['acquire',{capability:'quick-ocr'}], ['prepare','engine'], ['release',{leaseId:'lease-1'}]]);
  }
  await scenario('success'); await scenario('error'); await scenario('abort');
});
