// Read-only conversation search. Like VS Code: rg --json, streamed matches,
// cancellation and a result limit. The cache is a text projection, not an index.
import {createReadStream} from 'node:fs';
import * as fs from 'node:fs/promises';
import {createHash,randomUUID} from 'node:crypto';
import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {join, relative, resolve} from 'node:path';
import {pathToFileURL} from 'node:url';
import {setImmediate as yieldTurn} from 'node:timers/promises';

// Keep the v1 reader's wire format. A missing textIdentity on a legacy
// projection forces a fresh scan before we reuse any cached text.
const VERSION = 1;
const BLOCK_SIZE = 64 * 1024;
const SINGLE_LINE = Object.freeze([0]);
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

// Validate every completed byte before extending a projection. A rewrite
// followed by an append can leave even a long suffix completely unchanged.
async function verifiedPrefix(file, old, signal) {
  const digest=createHash('sha256');
  if (old.offset) {
    for await (const chunk of createReadStream(file,{end:old.offset-1,highWaterMark:Math.min(BLOCK_SIZE,old.offset),signal})) {
      check(signal);
      digest.update(chunk);
    }
  }
  return digest.copy().digest('hex')===old.prefix ? digest : null;
}

async function scan(file, start, graph, signal, size, digest) {
  const bodies = new Map();
  let offset = start, latest = '', count = 0;
  // Split bytes before decoding: offsets remain valid for Chinese and emoji.
  const chunks = !start && size<=BLOCK_SIZE
    ? [await fs.readFile(file,{signal})]
    : createReadStream(file,{start,highWaterMark:Math.min(256*1024,Math.max(4096,size-start+1)),signal});
  let pending = Buffer.alloc(0);
  for await (const chunk of chunks) {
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
    digest.update(bytes.subarray(0,at));
    pending = bytes.subarray(at);
  }
  check(signal);
  // A partially written last JSON line is retried on the next search.
  return {offset,latest,bodies,prefix:digest.digest('hex')};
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
  await sweeps.get(directory);
  return !!created;
}

// Serialize updates to one projection, keeping independent sessions parallel.
export async function projectSession(session, directory, signal) {
  return enqueue(session,directory,signal,()=>prepareDirectory(directory));
}

async function enqueue(session,directory,signal,ready) {
  check(signal);
  const key = hash(session.id+'\0'+(session.file || 'live'));
  const base = resolve(directory,key);
  const update = () => updateProjection(session,ready,signal,key,base+'.txt',base+'.json');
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
    return String(stat.ino)===value.textIdentity && Number(stat.size)===value.bytes &&
      (!value.textTime || String(stat.mtimeNs)===value.textTime);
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

async function updateProjection(session,ready,signal,key,file,metadata) {
  check(signal);
  const fresh=await ready();
  let old=memory.get(metadata)?.value;
  if(old){const item=memory.get(metadata);memory.delete(metadata);memory.set(metadata,item);}
  else if(!fresh) try { const encoded=await fs.readFile(metadata,'utf8');old=JSON.parse(encoded);remember(metadata,old,encoded.length*3); } catch { /* cold cache */ }
  let stat, prefix;
  if (session.file) {
    stat = await fs.stat(session.file);
    if (old?.version===VERSION && old.generation && old.prefix && old.source===session.file &&
        old.identity===String(stat.ino) && stat.size>=old.offset && await matchesText(file,old)) {
      if (old.size===stat.size && old.mtime===stat.mtimeMs && old.ctime===stat.ctimeMs &&
          (session.leaf || old.latest)===old.leaf && !session.live?.length && !old.live)
        return {...old,file,key,session};
      prefix=await verifiedPrefix(session.file,old,signal);
    }
  }
  const reusable=!!prefix;
  const graph = new Map(reusable ? old.graph.map(row => [row.id,row]) : []);
  const parsed = session.file
    ? await scan(session.file,reusable ? old.offset : 0,graph,signal,stat.size,prefix || createHash('sha256'))
    : {offset:0,latest:'',bodies:new Map()};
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
      let lineOffsets=SINGLE_LINE;
      for(let i=text.indexOf('\n');i>=0;i=text.indexOf('\n',i+1)) {
        if(lineOffsets===SINGLE_LINE)lineOffsets=[0];
        lineOffsets.push(i+1);
      }
      const data = Buffer.from(text+'\n');
      messages.push({entryId:node.id,role:node.role,timestamp:node.timestamp,firstLine:line,
        lineOffsets,start:bytes,length:data.length,live,sourceIndex:node.sourceIndex});
      if (used+data.length>(block?.length ?? BLOCK_SIZE)) await flush();
      if (data.length>=BLOCK_SIZE) await writeAll(data);
      else {
        if (!block || data.length>block.length) block=Buffer.allocUnsafe(Math.min(BLOCK_SIZE,Math.max(data.length,stat?.size || BLOCK_SIZE)));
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
      if(i && i%128===0)await yieldTurn();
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
    const written=await writer.stat({bigint:true});
    const textIdentity=String(written.ino), textTime=String(written.mtimeNs);
    check(signal);
    const value={version:VERSION,textIdentity,textTime,generation:suffix,source:session.file,identity:String(stat?.ino || ''),size:stat?.size || 0,mtime:stat?.mtimeMs || 0,
      offset:parsed.offset,ctime:stat?.ctimeMs,prefix:parsed.prefix,latest,leaf,graph:[...graph.values()],messages,bytes,lines:line,live:!!session.live?.length};
    const encoded=JSON.stringify(value);
    // Both temporary files must finish syncing before publication or cleanup.
    const writes=await Promise.allSettled([
      writer.sync(),
      fs.writeFile(stagedMetadata,encoded,{mode:0o600,flag:'wx',flush:true})
    ]);
    for(const result of writes)if(result.status==='rejected')throw result.reason;
    await writer.close();writer=null;
    await previous?.close();previous=null;
    if (session.file) {
      const after=await fs.stat(session.file);
      if (stat.ino!==after.ino || stat.size!==after.size || stat.mtimeMs!==after.mtimeMs || stat.ctimeMs!==after.ctimeMs)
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

// One small result set per serving worker. Never retain graphs, live text,
// filtered-out sources or partial results from failed or capped searches.
function repeatCache(job,query,options,cache,last) {
  const key=JSON.stringify([cache,job.rg,query,options]);
  const prior=last.key===key ? last.rows : null;
  const rows=new Map();
  let remaining=512,bytes=1024*1024-key.length*2;
  function save(value,hits) {
    remaining-=hits.length;
    if (remaining<0 || bytes<=0 || rows.size>=512 || value.session.live?.length || !value.source) return;
    // Detach short snippets from potentially very large source strings.
    const existing=prior?.get(value.file);
    const row=existing?.hits===hits ? existing : {
      generation:value.generation,title:value.session.title,revision:value.mtime,hits
    };
    const cost=row.bytes ?? 2*JSON.stringify([value.file,row]).length+32;
    if(cost>bytes)return;
    bytes-=cost;
    rows.set(value.file,row===existing ? row : structuredClone({...row,bytes:cost}));
  }
  return {
    read(value) {
      const row=prior?.get(value.file);
      if (row && row.generation===value.generation &&
          row.title===value.session.title && row.revision===value.mtime) return row.hits;
    },
    save,
    commit() {
      last.key=rows.size ? key : undefined;
      last.rows=rows;
      last.sources=null;
      if(job.sessions.length<=512) {
        const sources=new Set(job.sessions.map(row=>row.file));
        if(JSON.stringify([...sources]).length*2<=bytes)last.sources=sources;
      }
    }
  };
}

export async function search(job, signal, emit, last={}) {
  const query=String(job.query || '');
  if(!query.trim()) {emit({type:'done',count:0});return;}
  const options=job.options || {}, cache=resolve(job.cache);
  const repeat=repeatCache(job,query,options,cache,last);
  const folders=new Map(),seen=new Set();
  const state={count:0,skipped:0,limitHit:false};
  const limit=Math.min(job.maxResults || 20000,20000);
  let prepared=0,started=false;
  emit({type:'preparing',total:job.sessions.length});
  async function prepare(session) {
    check(signal);
    const workspace=(session.workspace ?? job.workspace) || 'unassigned';
    let folder=folders.get(workspace);
    if (!folder) {
      const directory=join(cache,hash(workspace));
      const ready=prepareDirectory(directory);
      folder={directory,ready:()=>ready};
      folders.set(workspace,folder);
    }
    const values=[];
    try {
      const project=row=>enqueue(row,folder.directory,signal,folder.ready);
      const value=await project({...session,live:[]});
      values.push(value);
      if(session.live?.length){
        const nativeIds=new Set(value.graph.map(row=>row.id));
        const overlay=await project({id:session.id+':live',title:session.title,file:'',
          live:session.live.filter(row=>!nativeIds.has(row.entryId))});
        overlay.session=session;
        values.push(overlay);
      }
    } catch(error) {
      check(signal);
      state.skipped++;
      emit({type:'source_error',sessionId:session.id,message:error.message});
    }
    if(++prepared%10===0 && !started)emit({type:'preparing',completed:prepared,total:job.sessions.length});
    return values;
  }

  // Keep one batch ahead of rg. Index by input position, never by completion
  // time. The rg command-line budget is applied separately after preparation.
  async function prepareBatch(rows) {
    let next=0;
    const results=new Array(rows.length);
    await Promise.allSettled(Array.from({length:Math.min(8,rows.length)},async()=>{
      while(next<rows.length && !state.limitHit){
        check(signal);
        const index=next++;
        results[index]=await prepare(rows[index]);
      }
    }));
    return results;
  }
  let cursor=0;
  function take(size) {
    check(signal);
    if(state.limitHit)return null;
    const rows=job.sessions.slice(cursor,cursor+size);
    cursor+=rows.length;
    return rows.length ? prepareBatch(rows) : null;
  }
  // A repeat over the same catalog can search scattered changes in one
  // invocation. Cold searches overlap the next 96 projections with rg.
  const warm=job.sessions.length>32 && job.sessions.every(row=>last.sources?.has(row.file));
  const batchSize=warm ? (job.sessions.some(row=>row.live?.length) ? 180 : 360) : 96;
  let pendingBatch=take(warm || job.sessions.length<=32 ? batchSize : 12);
  try {
    while(pendingBatch && !state.limitHit) {
      const rows=await pendingBatch;
      check(signal);
      const projections=new Map();
      for(const value of rows.flat()) {
        if(seen.has(value.file))continue;
        seen.add(value.file);
        projections.set(value.file,value);
      }
      pendingBatch=take(batchSize);
      if(!projections.size)continue;
      if(!started){started=true;emit({type:'searching'});}
      await searchBatch(job,query,options,cache,projections,state,signal,emit,repeat,limit);
    }
  } finally {
    // Do not acknowledge cancellation until outstanding writers have closed.
    await pendingBatch;
  }
  check(signal);
  if(!state.limitHit && !state.skipped)repeat.commit();
  emit({type:'done',...state});
}

async function searchBatch(job,query,options,cache,projections,state,signal,emit,repeat,limit) {
  check(signal);
  let batch=[],lastFlush=Date.now();
  const flush=()=>{if(batch.length){emit({type:'matches',items:batch});batch=[];}lastFlush=Date.now();};
  function add(hit,replaying=false) {
    batch.push(hit);
    if(++state.count>=limit)state.limitHit=true;
    if(batch.length>=50 || (!replaying && Date.now()-lastFlush>=35))flush();
  }

  // Single-threaded rg visits explicit paths in argument order. Interleave
  // cached files at their original positions, including around no-hit files.
  const files=[],ordered=[...projections.values()];
  for(const value of ordered) {
    value.hits=repeat.read(value);
    if(!value.hits)files.push(relative(cache,value.file));
  }
  let next=0;
  async function currentFiles(value) {
    const [text,source]=await Promise.all([
      matchesText(value.file,value),
      value.source ? fs.stat(value.source).catch(()=>null) : null
    ]);
    return text && (!value.source || (source && String(source.ino)===value.identity &&
        source.size===value.size && source.mtimeMs===value.mtime && source.ctimeMs===value.ctime));
  }
  function changed(value) {
    projections.delete(value.file);
    state.skipped++;
    emit({type:'source_error',sessionId:value.session.id,message:'Search cache changed during search'});
  }
  async function replayBefore(current) {
    while(next<ordered.length && ordered[next]!==current && !state.limitHit) {
      check(signal);
      // Validate in parallel up to the next output boundary. Do not check
      // later files before a matches callback can replace them.
      const group=[];
      let room=Math.max(1,Math.min(50-batch.length,limit-state.count));
      while(next<ordered.length && ordered[next]!==current && group.length<50 && room>0) {
        const value=ordered[next++];
        if(!value.hits)continue;
        group.push({value,position:next});
        room-=value.hits.length;
      }
      const valid=await Promise.all(group.map(({value})=>currentFiles(value)));
      for(const [index,{value,position}] of group.entries()) {
        check(signal);
        if(!valid[index]){changed(value);next=position;break;}
        for(const [offset,hit] of value.hits.entries()) {
          // A matches callback can replace either file even within one session.
          if(offset && !batch.length) {
            const stillCurrent=await currentFiles(value);
            check(signal);
            if(!stillCurrent){changed(value);break;}
          }
          add(hit,true);
          if(state.limitHit)break;
        }
        if(state.limitHit)break;
      }
      if(Date.now()-lastFlush>=35)flush();
    }
    if(current)next++;
  }
  for(const command of commands(job.rg,query,options,files)) {
    check(signal);
    if(state.limitHit)break;
    await runRg(job.rg,command,cache,signal,async data=>{
      const path=data.path.text ?? Buffer.from(data.path.bytes,'base64').toString('utf8');
      const projection=projections.get(resolve(cache,path));
      if(!projection)return false;
      if(!projection.opened) {
        await replayBefore(projection);
        if(state.limitHit)return true;
        const valid=await currentFiles(projection);
        check(signal);
        if(!valid){changed(projection);return false;}
        projection.opened=true;
      }
      for(const hit of mapMatch(data,projection,options)) {
        if(state.count<512)(projection.hits??=[]).push(hit);
        add(hit);
        if(state.limitHit)return true;
      }
      return false;
    });
  }
  await replayBefore();
  flush();
  if(state.count<=512 && !state.limitHit) {
    for(const value of projections.values())repeat.save(value,value.hits || []);
  }
}

// libuv quote_cmd_arg: count UTF-16 units including the separator (or final NUL).
function argumentSize(arg) {
  if(arg && !/[ \t"]/.test(arg))return arg.length+1;
  let size=arg.length+3,slashes=0;
  for(const ch of arg) {
    if(ch==='"')size+=slashes+1;
    slashes=ch==='\\' ? slashes+1 : 0;
  }
  return size+slashes;
}

function* commands(rg,query,options,files) {
  if(!files.length)return;
  const args=['--json','--no-config','--no-ignore','--hidden','--glob','*.txt','--color','never','--crlf'];
  if(!options.regex)args.push('--fixed-strings');else args.push('--engine','auto');
  if(!options.caseSensitive)args.push('--ignore-case');
  if(options.wholeWord)args.push('--word-regexp');
  // Multiline matches get complete byte offsets as in VS Code's rg provider.
  if(query.includes('\n'))args.push('--multiline');
  // Explicit paths exclude stale sessions and avoid a directory walk.
  args.push('--no-mmap','--threads','1');
  // CreateProcessW includes the final NUL in its 32,767 UTF-16 unit limit.
  const budget=process.platform==='win32' ? 32767 : Infinity;
  const base=[rg,...args].reduce((sum,arg)=>sum+argumentSize(arg),0);
  const sizes=files.map(argumentSize);
  const inline=['-e',query,'--'];
  const inlineSize=inline.reduce((sum,arg)=>sum+argumentSize(arg),base);
  const stdin=inlineSize+Math.max(...sizes)>budget;
  // -f reads one pattern per line. Never silently turn multiline into OR.
  if(stdin && /[\r\n]/.test(query))throw new Error('Multiline search pattern is too long');
  const pattern=stdin ? ['-f','-','--'] : inline;
  const fixed=stdin ? pattern.reduce((sum,arg)=>sum+argumentSize(arg),base) : inlineSize;
  for(let start=0;start<files.length;) {
    let end=start,size=fixed;
    while(end<files.length && size+sizes[end]<=budget)size+=sizes[end++];
    if(end===start)throw new Error('Search command path is too long');
    yield {args:[...args,...pattern,...files.slice(start,end)],input:stdin ? query : null};
    start=end;
  }
}

async function runRg(rg,{args,input},cache,signal,onMatch) {
  const child=spawn(rg,args,{cwd:cache,windowsHide:true,stdio:[input ? 'pipe':'ignore','pipe','pipe']});
  const abort=()=>child.exitCode===null && child.signalCode===null && child.kill();
  signal.addEventListener('abort',abort,{once:true});
  const decoder=createInterface({input:child.stdout,crlfDelay:Infinity});
  let stderr='';
  child.stderr.on('data',bytes=>{if(stderr.length<8000)stderr+=bytes.toString('utf8');});
  let failure,stopped=false;
  child.on('error',error=>{failure=error;});
  const completed=new Promise(resolve=>child.once('close',resolve));
  try {
    if(input) {
      child.stdin.on('error',error=>{failure??=error;});
      child.stdin.end(input);
    }
    for await(const line of decoder) {
      check(signal);
      const event=JSON.parse(line);if(event.type!=='match')continue;
      if(await onMatch(event.data)){stopped=abort();break;}
    }
    const code=await completed;
    check(signal);
    if(failure)throw failure;
    // close drains stderr even when a cached hit stopped a still-running scan.
    const capped=stopped && child.signalCode==='SIGTERM' && !stderr.trim();
    if(code!==0 && code!==1 && !capped)
      throw new Error(stderr.trim() || 'ripgrep could not search');
  } finally {
    signal.removeEventListener('abort',abort);
    decoder.close();
    if(!child.killed)abort();
    await completed;
  }
}

export function serve(input=process.stdin,output=process.stdout) {
  const last={};
  let running=null,pending=null,draining=false;
  const send=(id,event)=>output.write(JSON.stringify({id,...event})+'\n');
  const drain=async()=>{
    if(draining)return;draining=true;
    try {
      while(pending){const job=pending;pending=null;const controller=new AbortController();running=controller;
        try{await search(job,controller.signal,event=>{if(!controller.signal.aborted)send(job.id,event);},last);}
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
