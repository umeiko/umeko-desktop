// Read-only conversation search. Like VS Code: rg --json, streamed matches,
// cancellation and a result limit. The cache is a text projection, not an index.
import {createReadStream} from 'node:fs';
import * as fs from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {join, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {setImmediate as yieldTurn} from 'node:timers/promises';

// Keep the v1 reader's wire format. A missing textIdentity on a legacy
// projection forces a fresh scan before we reuse any cached text.
const VERSION = 1;
const BLOCK_SIZE = 64 * 1024;
const ATTACHMENT_HEADER = '\n\n附件（用户提供的路径；按需使用原生工具读取）：\n';
const pending = new Map();
const sweeps = new Map();
const memory = new Map();
let memoryBytes=0;
function remember(key,value,weight) {
  if(memory.has(key))memoryBytes-=memory.get(key).weight;
  memory.delete(key);memory.set(key,{value,weight});memoryBytes+=weight;
  while(memoryBytes>32*1024*1024 && memory.size){const oldest=memory.keys().next().value;memoryBytes-=memory.get(oldest).weight;memory.delete(oldest);}
}
const hash = value => createHash('sha256').update(value).digest('hex').slice(0,32);
const check = signal => { if (signal?.aborted) throw new DOMException('Cancelled','AbortError'); };
const textOf = content => typeof content === 'string' ? content : (Array.isArray(content) ? content : []).filter(b => b.type === 'text').map(b => b.text || '').join('\n');
const stamp = value => typeof value === 'number' ? value : Date.parse(value) || 0;

function bodyOf(message) {
  let text = textOf(message.content);
  if (message.role === 'user') {
    // Match app/message_attachments.py and the list in auxiliary-vision.mjs.
    // A quoted header followed by ordinary prose is still searchable.
    const marker = text.lastIndexOf(ATTACHMENT_HEADER);
    if (marker >= 0) {
      const tail = text.slice(marker+ATTACHMENT_HEADER.length).replace(/\r?\n$/,'');
      if (tail.split(/\r?\n/).every(line=>/^- (file|folder|image|web|terminal): .+$/.test(line))) {
        text = text.slice(0,marker);
        if (text==='请查看这些附件。') return '';
      }
    }
    // Encoded attachment metadata is not visible chat text. Keep the same body
    // prefix as the desktop renderer, without searching hidden local paths.
    const attachment = text.search(/<!-- umeko-attachments:[A-Za-z0-9+/=]+ -->/);
    if (attachment >= 0) {
      const note = text.lastIndexOf('\n\n附件（用户提供的路径');
      text = text.slice(0,note >= 0 ? note : attachment).trimEnd();
    }
  }
  return text;
}

async function signature(file, end) {
  const handle = await fs.open(file,'r');
  try {
    const bytes = Buffer.alloc(Math.min(4096,end));
    await handle.read(bytes,0,bytes.length,Math.max(0,end-bytes.length));
    return createHash('sha256').update(bytes).digest('hex');
  } finally { await handle.close(); }
}

async function scan(file, start, graph, signal) {
  const bodies = new Map();
  let offset = start, latest = '', count = 0;
  // Split bytes before decoding: offsets remain valid for Chinese and emoji.
  const stream = createReadStream(file,{start,highWaterMark:256*1024});
  const abort = () => stream.destroy();
  signal?.addEventListener('abort',abort,{once:true});
  let pending = Buffer.alloc(0);
  try {
    for await (const chunk of stream) {
      check(signal);
      const bytes = pending.length ? Buffer.concat([pending,chunk]) : chunk;
      let at = 0, newline;
      while ((newline = bytes.indexOf(10,at)) >= 0) {
        const length = newline+1-at;
        let entry;
        try { entry = JSON.parse(bytes.subarray(at,newline).toString('utf8')); } catch { /* malformed completed line */ }
        if (entry?.id) {
          const node = {id:entry.id,parent:entry.parentId || '',offset,length,
            role:entry.type === 'message' ? entry.message?.role : '',
            timestamp:stamp(entry.message?.timestamp || entry.timestamp),
            omitted:entry.type === 'context_edit' && entry.replacement == null ? entry.targetId : ''};
          if (['user','assistant'].includes(node.role)) {
            const body=bodyOf(entry.message);node.searchable=body.length>0;bodies.set(node.id,body);
          }
          graph.set(node.id,node); latest = node.id;
        }
        offset += length; at = newline+1;
        if (++count % 256 === 0) { await yieldTurn(); check(signal); }
      }
      pending = bytes.subarray(at);
    }
  } finally { signal?.removeEventListener('abort',abort); stream.destroy(); }
  check(signal);
  // A partially written last JSON line is retried on the next search.
  return {offset,latest,bodies};
}

// A hard exit bypasses finally. Sweep only our staging names once per folder,
// leaving concurrent workers and files with unknown ownership alone.
async function removeAbandonedWrites(directory) {
  for (const name of await fs.readdir(directory)) {
    const match=/^[a-f0-9]{32}\.(?:txt|json)\.([1-9]\d{0,9})\.[a-f0-9-]{36}\.tmp$/.exec(name);
    if (!match) continue;
    const pid=Number(match[1]);
    if (pid===process.pid || pid>0x7fffffff) continue;
    try { process.kill(pid,0); } // Existence probe only, no signal is sent.
    catch (error) {
      if (error.code==='ESRCH') await fs.unlink(join(directory,name)).catch(()=>{});
    }
  }
}

async function prepareDirectory(directory) {
  const created=await fs.mkdir(directory,{recursive:true});
  if (!sweeps.has(directory)) {
    sweeps.set(directory,created ? Promise.resolve() : removeAbandonedWrites(directory).catch(()=>{}));
    if (sweeps.size>512) sweeps.delete(sweeps.keys().next().value);
  }
  return sweeps.get(directory);
}

// Serialize updates to one projection, keeping independent sessions parallel.
export async function projectSession(session, directory, signal) {
  check(signal);
  const key = hash(session.id+'\0'+(session.file || 'live'));
  const base = resolve(directory,key);
  const update = () => updateProjection(session,directory,signal,key,base+'.txt',base+'.json');
  const prior = pending.get(base);
  const task = prior ? prior.then(update,update) : update();
  pending.set(base,task);
  try { return await task; }
  finally { if (pending.get(base)===task) pending.delete(base); }
}

// A crash between renames must invalidate even a same-length branch
// replacement, including in another worker's LRU.
async function matchesText(file,value) {
  try {
    const stat = await fs.stat(file,{bigint:true});
    return String(stat.ino)===value.textIdentity && Number(stat.size)===value.bytes;
  } catch { return false; }
}

async function restoreName(backup,path) {
  // Never replace an index another worker has already published.
  try { await fs.link(backup,path); }
  catch (error) {
    if (error.code!=='EEXIST') await fs.rename(backup,path);
  }
}

// Legacy readers check size but not file identity. Retire the index first
// and publish it last, so even a crash leaves them a cold miss. Save the
// old bytes before committing: rollback must work with a full disk.
async function publish(file,metadata,temporary,stagedMetadata,signal) {
  const backup = '.'+process.pid+'.'+randomUUID()+'.tmp';
  const indexBackup=metadata+backup, textBackup=file+backup;
  let savedIndex=false, savedText=false, replaced=false, displaced;
  try {
    try { await fs.rename(metadata,indexBackup); savedIndex=true; }
    catch (error) { if (error.code!=='ENOENT') throw error; }
    if (savedIndex) {
      try {
        try { await fs.link(file,textBackup); }
        catch (error) {
          if (!['ENOSYS','ENOTSUP','EPERM','EXDEV'].includes(error.code)) throw error;
          await fs.copyFile(file,textBackup,fs.constants.COPYFILE_EXCL);
        }
        savedText=true;
      } catch (error) { if (error.code!=='ENOENT') throw error; }
    }
    check(signal);
    try { await fs.rename(temporary,file); }
    catch (error) {
      // MoveFileEx cannot overwrite an open destination even when the
      // reader allows FILE_SHARE_DELETE. It can rename that file away.
      if (process.platform!=='win32' || !savedText || !['EPERM','EACCES','EBUSY'].includes(error.code)) throw error;
      const path=file+'.'+process.pid+'.'+randomUUID()+'.tmp';
      await fs.rename(file,path);
      displaced=path;
      check(signal);
      await fs.rename(temporary,file);
    }
    replaced=true;
    check(signal);
    await fs.rename(stagedMetadata,metadata);
  } catch (error) {
    if (replaced) {
      if (savedText) await fs.rename(textBackup,file);
      else await fs.rm(file,{force:true});
    } else if (displaced) await restoreName(displaced,file);
    if (savedIndex) await restoreName(indexBackup,metadata);
    throw error;
  } finally {
    if (savedIndex) await Promise.all([indexBackup,textBackup,displaced].filter(Boolean).map(path=>fs.rm(path,{force:true}).catch(()=>{})));
  }
}

async function updateProjection(session,directory,signal,key,file,metadata) {
  check(signal);
  await prepareDirectory(directory);
  let old=memory.get(metadata)?.value;
  if(old){const item=memory.get(metadata);memory.delete(metadata);memory.set(metadata,item);}
  else try { const encoded=await fs.readFile(metadata,'utf8');old=JSON.parse(encoded);remember(metadata,old,encoded.length*3); } catch { /* cold cache */ }
  let stat, reusable = false;
  if (session.file) {
    stat = await fs.stat(session.file);
    reusable = old?.version === VERSION && old.source === session.file && old.identity === String(stat.ino) && stat.size >= old.offset;
    if (reusable) reusable = await matchesText(file,old);
    if (reusable && old.size === stat.size && old.mtime === stat.mtimeMs &&
        (session.leaf || old.latest) === old.leaf && !session.live?.length && !old.live)
      return {...old,file,key,session};
    if (reusable) reusable = await signature(session.file,old.offset) === old.tail;
    if (reusable && old.size === stat.size && old.mtime !== stat.mtimeMs) reusable = false;
  }
  const graph = new Map(reusable ? old.graph.map(row => [row.id,row]) : []);
  const parsed = session.file ? await scan(session.file,reusable ? old.offset : 0,graph,signal) : {offset:0,latest:'',bodies:new Map()};
  const latest = parsed.latest || (reusable ? old.latest : '');
  const leaf = session.leaf || latest;
  const branch = [], visited = new Set();
  for (let id=leaf;id;) {
    check(signal);
    if (visited.has(id) || !graph.has(id)) throw new Error('Conversation branch is no longer available');
    visited.add(id); const row = graph.get(id); branch.push(row); id=row.parent;
  }
  branch.reverse();
  const omitted = new Set(branch.map(row=>row.omitted).filter(Boolean));
  const nodes = branch.filter(row=>row.searchable && !omitted.has(row.id));
  const append = reusable && !session.live?.length && !old.live && old.messages.length <= nodes.length &&
    old.messages.every((row,i)=>row.entryId === nodes[i].id && !parsed.bodies.has(row.entryId));
  const oldRows = new Map(reusable && !append ? old.messages.map(row=>[row.entryId,row]) : []);
  const suffix = '.'+process.pid+'.'+randomUUID()+'.tmp';
  const temporary = file+suffix, stagedMetadata = metadata+suffix;
  let writer, source, previous, committed=false;
  const messages = append ? old.messages.slice() : [];
  let bytes = append ? old.bytes : 0, line = append ? old.lines : 1;
  try {
    // Never expose an uncommitted suffix to rg. Reflink the prefix where supported.
    if (append) {
      await fs.copyFile(file,temporary,fs.constants.COPYFILE_FICLONE | fs.constants.COPYFILE_EXCL);
      if (!await matchesText(file,old)) throw new Error('Search cache changed during append');
    }
    writer = await fs.open(temporary,append ? 'r+' : 'wx',0o600);
    if (reusable && !append) {
      previous = await fs.open(file,'r');
      if (String((await previous.stat({bigint:true})).ino)!==old.textIdentity)
        throw new Error('Search cache changed during branch switch');
    }
    let block, used=0, position=bytes;
    const writeAll = async data => {
      for (let at=0;at<data.length;) {
        check(signal);
        const {bytesWritten}=await writer.write(data,at,data.length-at,position);
        if (!bytesWritten) throw new Error('Search cache write made no progress');
        at+=bytesWritten; position+=bytesWritten;
      }
    };
    const flush = async () => {
      if (used) await writeAll(block.subarray(0,used));
      used=0;
    };
    const write = async (node,text,live=false) => {
      const lineOffsets = [0];
      for (let i=0;i<text.length;i++) if(text[i]==='\n')lineOffsets.push(i+1);
      const data = Buffer.from(text+'\n');
      messages.push({entryId:node.id,role:node.role,timestamp:node.timestamp,firstLine:line,
        lineOffsets,start:bytes,length:data.length,live,sourceIndex:node.sourceIndex});
      if (used+data.length>BLOCK_SIZE) await flush();
      if (data.length>=BLOCK_SIZE) await writeAll(data);
      else {
        block ??= Buffer.allocUnsafe(BLOCK_SIZE);
        used+=data.copy(block,used);
      }
      bytes += data.length; line += lineOffsets.length;
    };
    for (let i=append ? old.messages.length : 0;i<nodes.length;i++) {
      check(signal);
      const node=nodes[i]; let text=parsed.bodies.get(node.id);
      if (text === undefined) {
        const cached=oldRows.get(node.id);
        if (cached && previous) {
          const data=Buffer.alloc(cached.length-1);
          const {bytesRead}=await previous.read(data,0,data.length,cached.start);
          if (bytesRead!==data.length) throw new Error('Incomplete search cache');
          text=data.toString('utf8');
        } else {
          const data=Buffer.alloc(node.length);
          source ??= await fs.open(session.file,'r');
          const {bytesRead}=await source.read(data,0,data.length,node.offset);
          if (bytesRead!==data.length) throw new Error('Incomplete conversation entry');
          text=bodyOf(JSON.parse(data.toString('utf8')).message);
        }
      }
      await write(node,text);
      if(i%128===0)await yieldTurn();
    }
    let liveCount=0;
    for (const item of session.live || []) {
      if (++liveCount%128===0) await yieldTurn();
      check(signal);
      if (graph.has(item.entryId) || !['user','assistant'].includes(item.role)) continue;
      const text=bodyOf({role:item.role,content:item.text || ''});
      if (text) await write({id:item.entryId,role:item.role,timestamp:stamp(item.timestamp),sourceIndex:item.sourceIndex},text,true);
    }
    await flush();
    check(signal);
    await writer.sync();
    const textIdentity=String((await writer.stat({bigint:true})).ino);
    await writer.close();writer=null;
    await previous?.close();previous=null;
    check(signal);
    const value={version:VERSION,textIdentity,source:session.file,identity:String(stat?.ino || ''),size:stat?.size || 0,mtime:stat?.mtimeMs || 0,
      offset:parsed.offset,tail:session.file ? await signature(session.file,parsed.offset) : '',latest,leaf,graph:[...graph.values()],messages,bytes,lines:line,live:!!session.live?.length};
    const encoded=JSON.stringify(value);
    await fs.writeFile(stagedMetadata,encoded,{mode:0o600,flag:'wx',flush:true});
    if (session.file) {
      const after=await fs.stat(session.file);
      if (stat.ino!==after.ino || stat.size!==after.size || stat.mtimeMs!==after.mtimeMs)
        throw new Error('Conversation changed during search preparation');
    }
    check(signal);
    await publish(file,metadata,temporary,stagedMetadata,signal);
    committed=true;
    remember(metadata,value,encoded.length*3);
    return {...value,file,key,session};
  } finally {
    try { await Promise.all([writer?.close(),source?.close(),previous?.close()]); }
    finally {
      if (!committed) await Promise.all([temporary,stagedMetadata].map(path=>fs.rm(path,{force:true}).catch(()=>{})));
    }
  }
}

function locate(messages,line) {
  let low=0,high=messages.length;
  while(low<high){const mid=(low+high)>>>1;if(messages[mid].firstLine<=line)low=mid+1;else high=mid;}
  return messages[low-1];
}

export function mapMatch(data, projection, options={}) {
  const text=data.lines.text ?? Buffer.from(data.lines.bytes,'base64').toString('utf8');
  const encoded=Buffer.from(text);
  return data.submatches.flatMap(match=>{
    const start=encoded.subarray(0,match.start).toString('utf8').length;
    const end=encoded.subarray(0,match.end).toString('utf8').length;
    const prefix=text.slice(0,start),line=data.line_number+(prefix.match(/\n/g) || []).length;
    const row=locate(projection.messages,line);
    if(!row || data.absolute_offset+match.end>row.start+row.length-1 || options.role && row.role!==options.role || options.since && row.timestamp<options.since || options.until && row.timestamp>options.until)return [];
    const before=text.slice(Math.max(0,start-45),start).replace(/[\r\n]/g,' ');
    const hit=text.slice(start,end).replace(/[\r\n]/g,' ');
    const after=text.slice(end,end+100).replace(/[\r\n]/g,' ');
    return {sessionId:projection.session.id,title:projection.session.title,entryId:row.entryId,role:row.role,
      timestamp:row.timestamp,line:line-row.firstLine+1,
      offset:(row.lineOffsets[line-row.firstLine] || 0)+prefix.slice(prefix.lastIndexOf('\n')+1).length,
      before,hit:hit.slice(0,200),after,sourceIndex:row.sourceIndex,live:row.live,
      file:projection.source,revision:projection.mtime};
  });
}

export async function search(job, signal, emit) {
  const query=String(job.query || '');
  if(!query.trim()) {emit({type:'done',count:0});return;}
  const options=job.options || {}, cache=resolve(job.cache);
  // A session uses the same projection in global, project and conversation
  // searches, regardless of which project was active when the search began.
  const directories=new Set();
  const projections=new Map();
  let skipped=0,prepared=0;
  emit({type:'preparing',total:job.sessions.length});
  const prepare=async session=>{
    check(signal);
    try {
      const folder=hash((session.workspace ?? job.workspace) || 'unassigned');
      const directory=join(cache,folder);
      const value=await projectSession({...session,live:[]},directory,signal);
      directories.add(folder);
      projections.set(value.file,value);
      if(session.live?.length){
        const nativeIds=new Set(value.graph.map(row=>row.id));
        const overlay=await projectSession({id:session.id+':live',title:session.title,file:'',live:session.live.filter(row=>!nativeIds.has(row.entryId))},directory,signal);
        overlay.session=session;projections.set(overlay.file,overlay);
      }
    }
    catch(error){check(signal);skipped++;emit({type:'source_error',sessionId:session.id,message:error.message});}
    if(++prepared%10===0)emit({type:'preparing',completed:prepared,total:job.sessions.length});
  };
  // Bound parallel filesystem work. Wait for every cancelled preparation to
  // release its files before the next generation can touch the same cache.
  let next=0;
  await Promise.allSettled(Array.from({length:Math.min(4,job.sessions.length)},async()=>{
    while(next<job.sessions.length){check(signal);await prepare(job.sessions[next++]);}
  }));
  check(signal);
  if(!projections.size){emit({type:'done',count:0,skipped});return;}
  const args=['--json','--no-config','--no-ignore','--hidden','--glob','*.txt','--color','never','--crlf'];
  if(!options.regex)args.push('--fixed-strings');else args.push('--engine','auto');
  if(!options.caseSensitive)args.push('--ignore-case');
  if(options.wholeWord)args.push('--word-regexp');
  // Multiline matches get complete byte offsets as in VS Code's rg provider.
  if(query.includes('\n'))args.push('--multiline');
  // Keep the command line bounded on Windows. Even when scanning the cache
  // root, only exact files prepared for this query can contribute matches.
  args.push('--',query,...(directories.size<=512 ? directories : ['.']));
  const process=spawn(job.rg,args,{cwd:cache,windowsHide:true,stdio:['ignore','pipe','pipe']});
  const abort=()=>process.kill();signal.addEventListener('abort',abort,{once:true});
  const decoder=createInterface({input:process.stdout,crlfDelay:Infinity});
  let stderr='',count=0,limitHit=false,batch=[],lastFlush=Date.now();
  process.stderr.on('data',bytes=>{if(stderr.length<8000)stderr+=bytes.toString('utf8');});
  const completed=new Promise((resolve,reject)=>{process.on('error',reject);process.on('close',code=>resolve(code));});
  const flush=()=>{if(batch.length){emit({type:'matches',items:batch});batch=[];}lastFlush=Date.now();};
  try {
    emit({type:'searching'});
    for await(const line of decoder) {
      check(signal);
      const event=JSON.parse(line);if(event.type!=='match')continue;
      const path=event.data.path.text ?? Buffer.from(event.data.path.bytes,'base64').toString('utf8');
      const projection=projections.get(resolve(cache,path));
      if(!projection)continue; // stale/deleted conversations never leak into results
      // rg opens each file once. Reject a replacement between preparation
      // and that open instead of applying offsets from a different branch.
      if (!projection.opened) {
        if (!await matchesText(projection.file,projection)) {
          projections.delete(projection.file);
          skipped++;
          emit({type:'source_error',sessionId:projection.session.id,message:'Search cache changed during search'});
          continue;
        }
        projection.opened=true;
      }
      for(const hit of mapMatch(event.data,projection,options)) {
        batch.push(hit);count++;
        if(count>=Math.min(job.maxResults || 20000,20000)){limitHit=true;process.kill();break;}
      }
      if(batch.length>=50 || Date.now()-lastFlush>=35)flush();
      if(limitHit)break;
    }
    const code=await completed;check(signal);flush();
    if(!limitHit && code!==0 && code!==1)throw new Error(stderr.trim() || 'ripgrep could not search');
    emit({type:'done',count,limitHit,skipped});
  } finally {signal.removeEventListener('abort',abort);decoder.close();if(process.exitCode===null)process.kill();}
}

export function serve(input=process.stdin,output=process.stdout) {
  let running=null,pending=null,draining=false;
  const send=(id,event)=>output.write(JSON.stringify({id,...event})+'\n');
  const drain=async()=>{
    if(draining)return;draining=true;
    try {
      while(pending){const job=pending;pending=null;const controller=new AbortController();running=controller;
        try{await search(job,controller.signal,event=>{if(!controller.signal.aborted)send(job.id,event);});}
        catch(error){if(!controller.signal.aborted)send(job.id,{type:'error',message:error.message});}
        finally{if(running===controller)running=null;}
      }
    }finally{draining=false;}
  };
  const reader=createInterface({input,crlfDelay:Infinity});
  reader.on('line',line=>{
    try{const job=JSON.parse(line);running?.abort();pending=job.type==='search'?job:null;if(pending)void drain();}
    catch{/* malformed local protocol input is ignored */}
  });
  reader.on('close',()=>{pending=null;running?.abort();});
}
if(process.argv[1] && import.meta.url===pathToFileURL(resolve(process.argv[1])).href)serve();
