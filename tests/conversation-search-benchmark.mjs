// node tests/conversation-search-benchmark.mjs <baseline-worker.mjs> [pairs]
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {createInterface} from 'node:readline';
import {pathToFileURL} from 'node:url';

const workers=[process.argv[2],'runtime/conversation-search.mjs'].map(path=>pathToFileURL(resolve(path)).href);
const rg=resolve('runtime/releases/coding-1.5.2/bin/rg'+(process.platform==='win32'?'.exe':''));
const pairs=Number(process.argv[3] || 5);
function message(id,parentId,text){
  return JSON.stringify({type:'message',id,parentId,message:{role:'user',timestamp:1700000000000,
    content:[{type:'text',text}]}})+'\n';
}
const history=Array.from({length:100},(_,i)=>message('m'+i,i===99?'m97':i?'m'+(i-1):null,
  '项目进展 💠 English text '+i+(i===99?'\n模型 Widget active':'') )).join('');

async function run(worker,root,n,cache) {
  const sessions=Array.from({length:n},(_,i)=>({id:String(i),title:'会话 '+i,
    workspace:'project-'+i%4,file:join(root,i+'.jsonl')}));
  await Promise.all(sessions.map(async row=>{
    await fs.writeFile(row.file,history);
    await fs.utimes(row.file,1700000000,1700000000);
  }));
  const start=performance.now();
  const child=spawn(process.execPath,['--input-type=module','-e',
    "import {serve} from "+JSON.stringify(worker)+";serve();process.on('exit',()=>console.error(process.resourceUsage().maxRSS))"],
    {windowsHide:true,timeout:60000});
  const closed=once(child,'close');
  let peak='',id=0;
  child.stderr.setEncoding('utf8').on('data',s=>peak+=s);
  const lines=createInterface({input:child.stdout})[Symbol.asyncIterator]();
  const results=[],metrics={};
  async function query(q,options={},cancel=false){
    const t=id ? performance.now() : start;
    const job={type:'search',sessions,cache,rg,query:q,options};
    const requests=cancel ? ['项目','English',q] : [q];
    child.stdin.write(requests.map(query=>JSON.stringify({...job,query,id:++id})+'\n').join(''));
    const hits=[];
    for(;;){
      const line=await lines.next();
      assert.ok(!line.done,peak);
      const event=JSON.parse(line.value);
      if(event.id!==id){
        assert.ok(cancel && event.type==='preparing');
        continue;
      }
      if(event.type==='matches'){
        metrics.first ??= performance.now()-start;
        hits.push(...event.items);
      }
      if(event.type==='error'||event.type==='source_error')throw Error(event.message);
      if(event.type==='done'){
        const elapsed=performance.now()-t;
        assert.equal(event.count,hits.length);
        assert.equal(event.skipped,0);
        // The reference uses parallel directory traversal with no session order.
        const groups=Map.groupBy(hits,h=>h.sessionId);
        results.push([event,[...groups].sort(([a],[b])=>Number(a)-Number(b))]);
        return {elapsed,hits};
      }
    }
  }
  try {
    const cold=await query('模型');
    assert.equal(cold.hits.length,n);
    metrics.cold=cold.elapsed;
    metrics.warm=(await query('模型')).elapsed;
    await Promise.all(Array.from({length:10},(_,i)=>sessions[i*Math.floor(n/10)]).map(async row=>{
      await fs.appendFile(row.file,message('new','m99','追加 模型'));
      await fs.utimes(row.file,1700000001,1700000001);
    }));
    sessions[13].leaf=sessions[71].leaf='m98';
    await fs.unlink(sessions.pop().file);
    const changed=await query('模型');
    metrics.update=changed.elapsed;
    assert.equal(changed.hits.length,n+7);
    assert.equal(changed.hits.filter(h=>h.entryId==='new').length,10);
    assert.ok(changed.hits.every(h=>![13,71,n-1].includes(Number(h.sessionId))));
    assert.equal((await query('text 98')).hits.length,2);
    await query('模');
    await query('widget',{wholeWord:true});
    await query('Widget|追加',{regex:true,caseSensitive:true});
    await query('no-such-token');
    await query('追加',{},true);
    child.stdin.end();
    assert.equal((await closed)[0],0,peak);
    metrics.rss=Number(peak.trim())/1024;
    assert.ok(metrics.rss>0);
    return {results,metrics};
  } finally { if(child.exitCode===null)child.kill(); }
}

for(const n of [100,300]){
  const data=[[],[]];
  for(let i=0;i<pairs;i++){
    const root=await fs.mkdtemp(join(tmpdir(),'search-pair-'));
    try {
      const pair=[];
      for(const index of [i%2,1-i%2]){
        const {results,metrics}=await run(workers[index],root,n,join(root,'cache'+index));
        pair[index]=results;
        data[index].push(metrics);
      }
      assert.deepEqual(pair[1],pair[0]);
      console.log(n,i+1,JSON.stringify(data.map(rows=>Object.values(rows.at(-1)).map(x=>+x.toFixed(2)))));
    } finally { await fs.rm(root,{recursive:true,force:true}); }
  }
  console.log('median',n,data.map(rows=>Object.fromEntries(Object.keys(rows[0]).map(key=>
    [key,rows.map(row=>row[key]).sort((a,b)=>a-b)[Math.floor(pairs/2)]]))));
}
