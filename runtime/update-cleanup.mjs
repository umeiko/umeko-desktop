// Called by a successfully started application, never by the installer launch button.
import fs from 'node:fs/promises';
import {createReadStream, constants} from 'node:fs';
import {createHash, randomUUID} from 'node:crypto';
import {createServer} from 'node:net';
import os from 'node:os';
import path from 'node:path';

const uuid = '[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}';
const packageName = /^(?:Umeko-\d+\.\d+\.\d+-(?:windows|macos|linux)-(?:x64|arm64)-[a-f0-9]{7,40}|UmekoCpp-v\d+\.\d+\.\d+(?:-minimal)?-(?:windows|macos|linux)-(?:x64|arm64))(?:-\d+)?\.(?:zip|tar(?:-\d+)?\.gz)$/;
const retention = 7 * 24 * 60 * 60 * 1000;
// rimraf retries busy Windows files 10 times; the linear 300 ms backoff keeps
// the total near the 19 s of VS Code's inno-updater (11 x attempt^2 x 50 ms).
const removeRetries = {maxRetries:10, retryDelay:300};
const busyCodes = new Set(['EBUSY','EMFILE','ENFILE','ENOTEMPTY','EPERM']);
const sleep = (milliseconds, signal) => new Promise((resolve, reject) => {
  if (signal?.aborted) { reject(abortError()); return; }
  let settled = false;
  const finish = (fn, value) => {
    if (settled) return;
    settled = true;
    clearTimeout(timer);
    signal?.removeEventListener('abort', onAbort);
    fn(value);
  };
  const onAbort = () => finish(reject, abortError());
  const timer = setTimeout(() => finish(resolve), milliseconds);
  signal?.addEventListener('abort', onAbort, {once: true});
});
// Total wait budget for busy files during one startup cleanup. The cleanup ends
// when the app exits (via the Windows job object), and the installer waits up
// to about 25 s for a running cleanup, so this bounds how long it can hold the lock.
const cleanupRetryBudget = 20000;
const defaultCleanupBatchSize = 64;
const defaultCleanupYieldMs = 8;

function envPositiveInt(name, fallback, minimum = 0) {
  const raw = process.env[name];
  if (raw === undefined || raw === '') return fallback;
  const parsed = Number.parseInt(raw, 10);
  return Number.isSafeInteger(parsed) && parsed >= minimum ? parsed : fallback;
}

function abortError() {
  return Object.assign(Error('更新清理已中止'), {code: 'ABORT_ERR'});
}

function checkAborted(signal) {
  if (signal?.aborted) throw abortError();
}

async function retryBusy(operation, {wait=sleep, budget, signal}={}) {
  for(let attempt=0;;attempt++) {
    checkAborted(signal);
    try {return await operation();}
    catch(error) {
      if(error.code==='ENOENT')return;
      const delay=(attempt+1)*removeRetries.retryDelay;
      if(!busyCodes.has(error.code) || attempt>=removeRetries.maxRetries || budget && budget.left<delay)throw error;
      if(budget)budget.left-=delay;
      await wait(delay, signal);
      checkAborted(signal);
    }
  }
}

async function unlinkEntry(target, {isDirectory=false, isLink=false, wait=sleep, budget, signal}={}) {
  return retryBusy(async () => {
    try {
      if(isDirectory && !isLink) {
        await fs.rmdir(target);
      } else {
        await fs.unlink(target);
      }
    } catch(error) {
      if(error.code==='ENOENT')return;
      if(isLink && process.platform==='win32' && ['EPERM','EISDIR','EACCES'].includes(error.code)) {
        // Windows directory junctions are unlinked via rmdir without traversing their target.
        await fs.rmdir(target);
        return;
      }
      if(!isLink && ['EPERM','EACCES'].includes(error.code)) {
        await fs.chmod(target, isDirectory ? 0o777 : 0o666).catch(()=>{});
        if(isDirectory) await fs.rmdir(target);
        else await fs.unlink(target);
        return;
      }
      throw error;
    }
  }, {wait, budget, signal});
}

// Iterative, paced bottom-up removal for large backup trees (e.g. 18,000+ files
// in Umeko.previous-*). Yields briefly between small batches so disk I/O does
// not starve interactive UI or database/QML startup, never follows symlinks or
// Windows junctions, and aborts cleanly between batches when signaled.
export async function removeTreePaced(file, options={}) {
  const batchSize = Math.max(1, options.batchSize ?? envPositiveInt('UMEKO_CLEANUP_BATCH_SIZE', defaultCleanupBatchSize, 1));
  const yieldMs = Math.max(0, options.yieldMs ?? envPositiveInt('UMEKO_CLEANUP_YIELD_MS', defaultCleanupYieldMs, 0));
  const wait = options.wait || sleep;
  const budget = options.budget;
  const signal = options.signal;
  const onBatch = options.onBatch;
  checkAborted(signal);
  let rootStat;
  try {rootStat = await fs.lstat(file);}
  catch(error) {if(error.code==='ENOENT')return; throw error;}
  if(rootStat.isSymbolicLink() || !rootStat.isDirectory()) {
    await unlinkEntry(file, {isDirectory:false, isLink:rootStat.isSymbolicLink(), wait, budget, signal});
    return;
  }
  let opsInBatch = 0;
  async function pace() {
    opsInBatch++;
    if(opsInBatch >= batchSize) {
      opsInBatch = 0;
      onBatch?.();
      if(yieldMs > 0) await wait(yieldMs, signal);
      checkAborted(signal);
    }
  }
  function markFailed(frame) {
    for(let current = frame; current; current = current.parent) {
      current.hasFailedChild = true;
    }
  }
  async function unlinkChild(frame, childPath, {isLink=false}={}) {
    try {
      await unlinkEntry(childPath, {isDirectory:false, isLink, wait, budget, signal});
    } catch(error) {
      if(error.code==='ABORT_ERR') throw error;
      if(process.platform !== 'win32' && ['EACCES','EPERM'].includes(error.code) && !frame.parentChmodDone) {
        frame.parentChmodDone = true;
        await fs.chmod(frame.dir, 0o777).catch(()=>{});
        try {
          await unlinkEntry(childPath, {isDirectory:false, isLink, wait, budget, signal});
          return;
        } catch(retryError) {
          if(retryError.code==='ABORT_ERR') throw retryError;
          firstError ||= retryError;
          markFailed(frame);
          return;
        }
      }
      firstError ||= error;
      markFailed(frame);
    }
  }
  const stack = [{dir: file, expanded: false, hasFailedChild: false, parentChmodDone: false, parent: null}];
  let firstError = null;
  while(stack.length) {
    checkAborted(signal);
    const frame = stack[stack.length - 1];
    if(!frame.expanded) {
      frame.expanded = true;
      let children;
      try {
        children = await fs.readdir(frame.dir, {withFileTypes: true});
      } catch(error) {
        stack.pop();
        if(error.code==='ENOENT')continue;
        if(['EPERM','EACCES'].includes(error.code)) {
          await fs.chmod(frame.dir, 0o777).catch(()=>{});
          frame.parentChmodDone = true;
          try {children = await fs.readdir(frame.dir, {withFileTypes: true});}
          catch(retryError) {
            if(retryError.code!=='ENOENT') {
              firstError ||= retryError;
              markFailed(frame.parent);
            }
            continue;
          }
          stack.push(frame);
        } else {
          firstError ||= error;
          markFailed(frame.parent);
          continue;
        }
      }
      const subdirs = [];
      for(const entry of children) {
        checkAborted(signal);
        const childPath = path.join(frame.dir, entry.name);
        if(entry.isSymbolicLink()) {
          await unlinkChild(frame, childPath, {isLink:true});
          await pace();
          continue;
        }
        if(entry.isDirectory()) {
          // On Windows double-check lstat so directory junctions are never traversed.
          if(process.platform==='win32') {
            let childStat;
            try {childStat = await fs.lstat(childPath);}
            catch(error) {if(error.code==='ENOENT')continue; firstError ||= error; markFailed(frame); continue;}
            if(childStat.isSymbolicLink()) {
              await unlinkChild(frame, childPath, {isLink:true});
              await pace();
              continue;
            }
          }
          subdirs.push(childPath);
          continue;
        }
        await unlinkChild(frame, childPath, {isLink:false});
        await pace();
      }
      for(let i = subdirs.length - 1; i >= 0; i--) {
        stack.push({dir: subdirs[i], expanded: false, hasFailedChild: false, parentChmodDone: false, parent: frame});
      }
      continue;
    }
    stack.pop();
    if(frame.hasFailedChild) {
      // A descendant could not be removed; skip rmdir so we don't burn ENOTEMPTY retries.
      continue;
    }
    try {
      await unlinkEntry(frame.dir, {isDirectory:true, isLink:false, wait, budget, signal});
    } catch(error) {
      if(error.code==='ABORT_ERR') throw error;
      if(process.platform !== 'win32' && frame.parent && ['EACCES','EPERM'].includes(error.code) && !frame.parent.parentChmodDone) {
        frame.parent.parentChmodDone = true;
        await fs.chmod(frame.parent.dir, 0o777).catch(()=>{});
        try {
          await unlinkEntry(frame.dir, {isDirectory:true, isLink:false, wait, budget, signal});
        } catch(retryError) {
          if(retryError.code==='ABORT_ERR') throw retryError;
          firstError ||= retryError;
          markFailed(frame.parent);
        }
      } else {
        firstError ||= error;
        markFailed(frame.parent);
      }
    }
    await pace();
  }
  if(firstError) throw firstError;
}
// fs.rm applies maxRetries again at every directory level of a recursive
// delete, so one busy file deep in a backup multiplies the wait by the depth.
// Retry the whole removal instead, which bounds the wait at about 16.5 s.
// A budget shared by one startup cleanup bounds the waits of all busy items
// together; once it is spent, each remaining item still gets one attempt.
export async function removeTree(file, rm=fs.rm, wait=sleep, budget) {
  for(let attempt=0;;attempt++) {
    try {return await rm(file,{recursive:true,force:true});}
    catch(error) {
      const delay=(attempt+1)*removeRetries.retryDelay;
      if(!busyCodes.has(error.code) || attempt>=removeRetries.maxRetries || budget && budget.left<delay)throw error;
      if(budget)budget.left-=delay;
      await wait(delay);
    }
  }
}
const read = async file => JSON.parse(await fs.readFile(file,'utf8'));
const entries = directory => fs.readdir(directory,{withFileTypes:true}).catch(error=>{if(error.code==='ENOENT')return [];throw error;});
const inside = (root,file) => {const rel=path.relative(root,file);return rel!=='' && rel!=='..' && !rel.startsWith('..'+path.sep) && !path.isAbsolute(rel);};
const overlaps = (a,b) => a===b || inside(a,b) || inside(b,a);
const alive = pid => {if(!Number.isSafeInteger(pid)||pid<=0)return false;try{process.kill(pid,0);return true;}catch(e){return e.code!=='ESRCH';}};
const versionParts = value => /^v?(\d+)\.(\d+)\.(\d+)(?:-minimal)?$/.exec(String(value))?.slice(1).map(Number);
function noNewer(candidate, current) {
  const a=versionParts(candidate), b=versionParts(current);
  if(!a || !b)return false;
  for(let i=0;i<3;i++)if(a[i]!==b[i])return a[i]<b[i];
  return true;
}
async function digest(file) {
  const hash=createHash('sha256');
  for await(const chunk of createReadStream(file))hash.update(chunk);
  return hash.digest('hex');
}
async function lastActivity(directory, ignore=[]) {
  const times=await Promise.all([directory,...(await fs.readdir(directory)).filter(name=>!ignore.includes(name)).map(name=>path.join(directory,name))]
    .map(file=>fs.lstat(file).then(stat=>stat.mtimeMs)));
  return Math.max(...times);
}
function matchingArchive(name, repo, info) {
  const match=repo==='umeko-desktop' ? /^Umeko-(\d+\.\d+\.\d+)-((?:windows|macos|linux)-(?:x64|arm64))-[a-f0-9]{7,40}(?:-\d+)?\.(?:zip|tar(?:-\d+)?\.gz)$/.exec(name) :
    /^UmekoCpp-v(\d+\.\d+\.\d+)(-minimal)?-((?:windows|macos|linux)-(?:x64|arm64))(?:-\d+)?\.(?:zip|tar(?:-\d+)?\.gz)$/.exec(name);
  if(!match || !noNewer(match[1],info.version))return false;
  const architecture=({AMD64:'x64',amd64:'x64',x86_64:'x64',x64:'x64',aarch64:'arm64',ARM64:'arm64',arm64:'arm64'})[info.architecture];
  const platform=({Windows:'windows',Darwin:'macos',Linux:'linux'}[info.system])+'-'+architecture;
  return repo==='umeko-desktop' ? match[2]===platform : match[3]===platform && !!match[2]===(info.edition==='minimal');
}

// The install lock is the directory .<install>.update-lock, which older
// versions create with mkdir and remove with rmdir. Its holder adds a uniquely
// named owner file. On Windows that file stays open without sharing (libuv
// UV_FS_O_EXLOCK, as Velopack and Squirrel.Windows hold their update locks), so
// it can be deleted only after its process has exited; elsewhere the recorded
// pid and boot time decide.
const unshared = process.platform==='win32' ? 0x10000000 : 0;
const deleteOnClose = 0x0040; // libuv UV_FS_O_TEMPORARY on Windows
const darwinExclusive = 0x0020; // Darwin O_EXLOCK
const lockAttempts = 12;
const ownerName = /^owner\.[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}\.json$/;
// An empty lock belongs to an older installer, which may hold it while it
// extracts or waits for a busy folder, or to a holder about to write its owner.
export const ownerlessLockGrace = 15*60*1000;
const bootTime = () => Date.now()-os.uptime()*1000;
const absent = error => {if(error.code==='ENOENT')return null;throw error;};
export const updateLockPath = install => path.join(path.dirname(install),'.'+path.basename(install)+'.update-lock');
export function updateLockBusyMessage(language) {
  return language==='en' ? 'Another Umeko update or cleanup is using the installation folder. The current version was not changed. Try again in a minute.' :
    '另一个 Umeko 更新或清理任务正在使用安装目录，现有版本未修改。请稍等一分钟后重试。';
}

async function ownerGone(file, io) {
  if(process.platform==='win32')return true; // decided by the sharing mode
  const stat=await io.lstat(file).catch(absent);
  if(!stat)return false;
  let owner;try{owner=JSON.parse(await io.readFile(file,'utf8'));}catch(error){if(error.code==='ENOENT')return false;if(!(error instanceof SyntaxError))throw error;}
  if(!owner)return Date.now()-stat.mtimeMs>=ownerlessLockGrace;
  return !alive(owner.pid) || !(owner.createdAt>=bootTime()-120000);
}

const sameDirectory = (before,after) => after?.isDirectory() && before.dev===after.dev &&
  before.ino===after.ino && before.birthtimeNs===after.birthtimeNs;

async function openWindowsUpdateGuard(file, io) {
  for(let attempt=0;attempt<2;attempt++) {
    // OPEN_ALWAYS also takes over a guard file left by a hard reset.
    try{return await io.open(file,constants.O_CREAT|constants.O_RDWR|unshared|deleteOnClose,0o600);}
    catch(error) {
      if(['EEXIST','EBUSY'].includes(error.code))return null;
      if(!['EPERM','EACCES'].includes(error.code))throw error;
      if(await io.lstat(file).catch(absent))return null;
      if(attempt===1)throw error;
    }
  }
}

// Serialize modern holders, including their release. The directory is still
// required for older installers, which do not take this second lock.
async function updateLockGuard(lock, io) {
  const file=lock+'.guard';
  if(process.platform==='win32') {
    const handle=await openWindowsUpdateGuard(file,io);
    return handle && (()=>handle.close());
  }
  if(process.platform==='darwin') {
    for(let attempt=0;attempt<lockAttempts;attempt++) {
      if(attempt>=4)await sleep(5);
      const handle=await io.open(file,constants.O_CREAT|constants.O_RDWR|constants.O_NOFOLLOW|
        constants.O_NONBLOCK|darwinExclusive,0o600)
        .catch(error=>{if(['EAGAIN','EWOULDBLOCK'].includes(error.code))return null;throw error;});
      if(!handle)return null;
      let current;
      try {
        const stat=await handle.stat({bigint:true}), named=await io.lstat(file,{bigint:true}).catch(absent);
        current=named && stat.dev===named.dev && stat.ino===named.ino;
      } finally {if(!current)await handle.close();}
      // open() may have resolved a previous inode just before it was unlinked.
      if(current)return async()=>{try{await io.unlink(file).catch(absent);}finally{await handle.close();}};
    }
    return null;
  }
  // Linux abstract sockets are local to the kernel and disappear on exit.
  const parent=await io.realpath(path.dirname(lock));
  const name='\0umeko-update-'+createHash('sha256').update(path.join(parent,path.basename(lock))).digest('hex');
  const server=createServer(socket=>socket.destroy());
  return await new Promise((resolve,reject)=>{
    server.once('error',error=>{if(error.code==='EADDRINUSE')resolve(null);else reject(error);});
    server.listen(name,()=>{server.unref();resolve(()=>new Promise((done,fail)=>server.close(error=>error?fail(error):done())));});
  });
}

async function writeOwner(lock, role, io) {
  const token=randomUUID(), file=path.join(lock,'owner.'+token+'.json');
  const handle=await io.open(file,constants.O_CREAT|constants.O_EXCL|constants.O_RDWR|unshared,0o600);
  try {await handle.writeFile(JSON.stringify({pid:process.pid,token,role,createdAt:Date.now(),bootTime:bootTime()}));}
  catch(error) {await handle.close();await io.unlink(file).catch(()=>{});throw error;}
  let released=false;
  return {lock,file,token,role,async release(removeDirectory=true) {
    if(released)return;released=true;
    await handle.close();
    try{await io.unlink(file);}catch(error){if(error.code==='ENOENT')return;throw error;}
    if(removeDirectory)await removeLockDirectory(lock,io);
  }};
}

async function removeLockDirectory(lock, io) {
  await io.rmdir(lock).catch(error=>{if(!['ENOENT','ENOTEMPTY','EEXIST','EBUSY','EPERM'].includes(error.code))throw error;});
}

async function canReclaimOwner(file, io) {
  if(!await ownerGone(file,io))return false;
  if(process.platform!=='win32')return true;
  // A shared read fails while the previous updater has the file open without
  // sharing. Keep the old owner files until ours is in place.
  const handle=await io.open(file,constants.O_RDONLY).catch(error=>{
    if(['ENOENT','EBUSY','EPERM','EACCES'].includes(error.code))return null;
    throw error;
  });
  if(!handle)return false;
  await handle.close();
  return true;
}

// One attempt; returns the held lock, or why it is not available.
async function tryUpdateLock(lock, role, log, io) {
  const unlock=await updateLockGuard(lock,io);
  if(!unlock)return {busy:'owner'};
  let keep=false;
  try {
    for(let attempt=0;attempt<lockAttempts;attempt++) {
      if(attempt>=4)await sleep(5);
      let created=true, directory, owners=[];
      try{await io.mkdir(lock);}catch(error){if(error.code!=='EEXIST')throw error;created=false;}
      if(!created) {
        const stat=await io.lstat(lock,{bigint:true}).catch(absent);
        if(!stat)continue;
        if(!stat.isDirectory())return {busy:'link'};
        const names=await io.readdir(lock).catch(absent);
        if(!names)continue;
        directory=await io.lstat(lock,{bigint:true}).catch(absent);
        if(!sameDirectory(stat,directory) || stat.mtimeNs!==directory.mtimeNs)continue;
        if(!names.length && Date.now()-Number(directory.mtimeMs)<ownerlessLockGrace)return {busy:'ownerless'};
        if(!names.every(name=>ownerName.test(name)))return {busy:'owner'};
        owners=names.map(name=>path.join(lock,name));
        for(const file of owners)if(!await canReclaimOwner(file,io))return {busy:'owner'};
      }

      // Take over in place. Removing the old directory would let a delayed
      // remover delete the empty directory that the next holder just created.
      let held;
      try{held=await writeOwner(lock,role,io);}catch(error){
        if(error.code==='ENOENT')continue;
        if(created || !owners.length && sameDirectory(directory,await io.lstat(lock,{bigint:true}).catch(absent))) {
          await removeLockDirectory(lock,io);
        }
        throw error;
      }
      let same=created;
      try {
        if(!same)same=sameDirectory(directory,await io.lstat(lock,{bigint:true}).catch(absent));
        if(!same){await held.release(false);continue;}
        for(const file of owners)await io.unlink(file).catch(absent);
        if(!created)log?.({kind:'reclaimed',path:lock});
      } catch(error) {await held.release(same);throw error;}
      const release=held.release;
      let released=false;
      held.release=async()=>{
        if(released)return;
        released=true;
        try{await release();}finally{await unlock();}
      };
      keep=true;
      return {held};
    }
    return {busy:'owner'};
  } finally {if(!keep)await unlock();}
}

// Waits up to `wait` ms for a lock taken by another process.
export async function acquireUpdateLock(lock, role, {wait=0, log, onWait, fs:io=fs}={}) {
  const deadline=Date.now()+wait;
  for(let first=true;;first=false) {
    const result=await tryUpdateLock(lock,role,log,io);
    if(result.held || Date.now()>=deadline)return result;
    if(first)onWait?.(result.busy);
    await sleep(Math.min(250,Math.max(0,deadline-Date.now())));
  }
}

async function canonical(file) {
  try {return await fs.realpath(file);}
  catch(error) {if(error.code!=='ENOENT')throw error;const parent=path.dirname(file);if(parent===file)throw error;return path.join(await canonical(parent),path.basename(file));}
}

export async function cleanupStartup(context, options={}) {
  const repo=context.repo || 'umeko-desktop';
  const budget={left:options.retryBudget ?? cleanupRetryBudget};
  const signal=options.signal;
  const remove=options.remove || (options.rm
    ? (file=>removeTree(file,options.rm,undefined,budget))
    : (file=>removeTreePaced(file,{budget,signal,batchSize:options.batchSize,yieldMs:options.yieldMs,wait:options.wait,onBatch:options.onBatch})));
  const log=options.log || (value=>process.stderr.write(JSON.stringify(value)+'\n'));
  const report={removed:[],failed:[],refused:[]}, cutoff=options.cutoff ?? Date.now();
  const staleCutoff=options.cutoff ?? Date.now()-retention;
  const note=(kind,file,error)=>{report[kind].push(file);log({kind,path:file,...(error?{message:error.message}:{})});};
  let installLock, held;
  try {
    checkAborted(signal);
    const install=await fs.realpath(context.installDir), profile=await canonical(context.profileDir);
    const updates=await canonical(context.updatesDir), downloads=await canonical(context.downloadsDir);
    const temporary=context.tempDir ? await canonical(context.tempDir) : null;
    const executable=await fs.realpath(context.executable);
    const resources=path.resolve(install,context.resourceRelative);
    if((resources!==install&&!inside(install,resources)) || !inside(install,executable))throw Error('更新清理的安装路径无效');
    const info=await read(path.join(resources,'build-info.json'));
    if(String(info.version).replace(/^v/,'')!==String(context.version).replace(/^v/,''))throw Error('更新清理的启动版本不匹配');
    if(overlaps(install,profile)||overlaps(updates,profile)||overlaps(downloads,profile)||overlaps(updates,install)||overlaps(downloads,install))throw Error('更新清理目录与程序或用户数据重叠');
    const parent=path.dirname(install), installName=path.basename(install).replace(/[.*+?^${}()|[\]\\]/g,'\\$&');
    const backupName=new RegExp('^'+installName+'\\.previous-'+uuid+'$');
    // A backup is marked before deletion. The marker sits beside the folder, so a
    // delete stopped by a busy file still leaves a folder the next start finishes.
    const markerName=new RegExp('^\\.'+installName+'\\.previous-'+uuid+'\\.deleting$');
    const marker=backup=>path.join(path.dirname(backup),'.'+path.basename(backup)+'.deleting');
    // Share install()'s lock for the entire sweep, including backup/job deletion.
    installLock=updateLockPath(install);
    ({held}=await acquireUpdateLock(installLock,'cleanup',{log}));
    if(!held){log({kind:'skipped',path:installLock});return report;}
    const current=await read(path.join(resources,'build-info.json'));
    if(current.version!==info.version || current.edition!==info.edition)return report;
    const protectedPaths=[], handledBackups=new Set();
    const isProtected=(file,owner)=>protectedPaths.some(p=>p!==owner && overlaps(p,file));
    async function erase(file, root, pattern, {owner, mark}={}) {
      // Normalize parent aliases without following a symlink at the deletion leaf.
      const target=path.join(await canonical(path.dirname(path.resolve(file))),path.basename(file));
      if(path.dirname(target)!==root || !pattern.test(path.basename(target)) || isProtected(target,owner) || overlaps(target,profile)||overlaps(target,install)) {note('refused',target);return false;}
      try {
        const stat=await fs.lstat(target);
        // Refuse directory aliases, including Windows junctions, even inside a trusted namespace.
        if(stat.isSymbolicLink() || path.dirname(await canonical(target))!==root)throw Error('拒绝更新目录之外的路径');
        if(mark) {
          // Exclusive create never writes through an existing link of that name.
          try{await (await fs.open(marker(target),'wx',0o600)).close();}
          catch(error){if(error.code!=='EEXIST' || !(await fs.lstat(marker(target))).isFile())throw error;}
        }
        await remove(target);note('removed',target);
        // The next start removes a marker left without its folder.
        if(mark)await fs.rm(marker(target),{force:true}).catch(error=>note('failed',marker(target),error));
        return true;
      } catch(error) {if(error.code==='ENOENT')return true;if(error.code==='ABORT_ERR')throw error;note('failed',target,error);return false;}
    }
    const jobs=[], runtimes=[];
    for(const entry of await entries(updates)) {
      if(!entry.isDirectory() || !/^[a-f0-9]{32}$/.test(entry.name))continue;
      const directory=path.join(updates,entry.name), file=path.join(directory,'job.json');
      try {
        if(path.dirname(await canonical(directory))!==updates)throw Error('安装任务路径无效');
        const job=await read(file);
        if(job.profileDir)protectedPaths.push(await canonical(job.profileDir));
        if(await canonical(job.installDir)!==install || await canonical(job.cache)!==directory) {
          for(const value of [job.archive,job.stage])if(value)protectedPaths.push(await canonical(value));
          continue;
        }
        let result;try {result=await read(file+'.result');}catch(error){if(error.code!=='ENOENT')throw error;}
        // Preserve a package changed since installation, even when its name is recognized.
        if(!context.keepDownloadedArchives && job.archive && /^[a-f0-9]{64}$/.test(job.sha256 || '')) {
          try {
            const stat=await fs.lstat(job.archive);
            if(!stat.isFile() || stat.isSymbolicLink() || await digest(job.archive)!==job.sha256)protectedPaths.push(await canonical(job.archive));
          }catch(error){if(error.code!=='ENOENT')throw error;}
        }
        let ready;try{ready=await read(file+'.ready');}catch(error){if(error.code!=='ENOENT')throw error;}
        // A completed replacement can still have a live installer holding its helper files.
        const live=alive(job.parentPid) || alive(ready?.pid);
        const sameEditionAndRepo=(!job.edition || job.edition===info.edition) && (!job.repo || job.repo===repo);
        if(live || !noNewer(job.version,info.version) || !sameEditionAndRepo ||
            !result && await lastActivity(directory)>=staleCutoff) {
          // A failed job keeps its receipt and log, not the copied application. Its
          // package stays when archives are kept or while it is newer than this version.
          const failed=!result && !live && sameEditionAndRepo;
          for(const value of [directory,failed && !context.keepDownloadedArchives && noNewer(job.version,info.version)?null:job.archive,failed?null:job.stage,result?.backup])
            if(value)protectedPaths.push(await canonical(value));
          if(failed)runtimes.push(directory);
          continue;
        }
        if(result && (!result.installDir || await canonical(result.installDir)!==install || result.version!==job.version)) {
          if(result.backup)note('refused',await canonical(result.backup));
          throw Error('安装结果与任务不匹配');
        }
        jobs.push({directory,file,job,result});
      } catch(error) {note('failed',directory,error);}
    }
    for(const directory of runtimes)for(const name of ['installer-runtime','installer-runtime.app'])
      await erase(path.join(directory,name),directory,/^installer-runtime(?:\.app)?$/,{owner:directory});
    // Old cleaners removed job records but left these uniquely named program backups.
    const siblingNames=new Set((await entries(parent)).map(entry=>entry.name));
    for(const entry of await entries(parent)) {
      checkAborted(signal);
      const backup=path.join(parent,entry.name);
      if(entry.isFile() && markerName.test(entry.name) && !siblingNames.has(entry.name.slice(1,-'.deleting'.length))) {
        await erase(backup,parent,markerName);
        continue;
      }
      if(!entry.isDirectory() || !backupName.test(entry.name))continue;
      try {
        // A marked backup was verified before its deletion began.
        if(!siblingNames.has('.'+entry.name+'.deleting')) {
          const old=await read(path.join(backup,context.resourceRelative,'build-info.json'));
          if(!noNewer(old.version,info.version) || old.system!==info.system || old.architecture!==info.architecture || old.edition!==info.edition)continue;
          await fs.access(path.join(backup,path.relative(install,executable)));
        }
        handledBackups.add(backup);
        await erase(backup,parent,backupName,{mark:true});
      } catch(error) {if(error.code==='ABORT_ERR')throw error;note('failed',backup,error);}
    }
    for(const item of jobs) {
      checkAborted(signal);
      const {job,result,file,directory}=item;
      let done=true;
      if(result?.backup) {
        const backup=path.join(await canonical(path.dirname(path.resolve(result.backup))),path.basename(result.backup));
        if(handledBackups.has(backup))done=![...report.failed,...report.refused].includes(backup);
        else if(path.dirname(backup)===parent && backupName.test(path.basename(backup))) {
          // A receipt cannot override the metadata/edition checks of the backup sweep.
          try{await fs.lstat(backup);note('refused',backup);done=false;}catch(error){if(error.code!=='ENOENT')throw error;}
        } else done=await erase(backup,parent,backupName);
      }
      if(job.stage)done=await erase(job.stage,parent,/^\.umeko-stage-[A-Za-z0-9]{6}$/) && done;
      // A failed removal keeps its receipt for the next successful startup.
      if(done)done=await erase(directory,updates,/^[a-f0-9]{32}$/);
      if(!done) {
        // Recursive deletion may remove the JSON before encountering a locked
        // helper DLL. Restore the small receipt so the next start can retry.
        try {
          await fs.mkdir(directory,{recursive:true});
          await fs.writeFile(file,JSON.stringify(job),{mode:0o600});
          if(result)await fs.writeFile(file+'.result',JSON.stringify(result),{mode:0o600});
          await fs.writeFile(file+'.started',JSON.stringify(context),{mode:0o600});
        } catch(error) {note('failed',file,error);}
      }
    }
    // Historical interrupted extraction had no receipt. Only the engine's own
    // six-character staging namespace is eligible, and never an active install.
    const siblings=await entries(parent);
    const otherInstalling=siblings.some(entry=>entry.isDirectory() && entry.name!==path.basename(installLock) && /^\..+\.update-lock$/.test(entry.name));
    if(!otherInstalling)for(const entry of siblings)if(entry.isDirectory() && /^\.umeko-stage-[A-Za-z0-9]{6}$/.test(entry.name))await erase(path.join(parent,entry.name),parent,/^\.umeko-stage-[A-Za-z0-9]{6}$/);
    const parts=path.join(downloads,'.umeko-downloads');let downloading=false;
    try{if((await fs.lstat(parts)).isSymbolicLink())throw Error('下载缓存目录无效');}catch(error){if(error.code!=='ENOENT')throw error;}
    for(const entry of await entries(parts)) {
      if(!entry.isDirectory() || !/^[a-f0-9]{64}$/.test(entry.name))continue;
      const directory=path.join(parts,entry.name);
      try {
        let locked=false;try{locked=alive((await read(path.join(directory,'lock.json'))).pid);}catch(error){if(error.code!=='ENOENT')throw error;}
        if(locked){downloading=true;continue;}
        if(await lastActivity(directory)>=staleCutoff)continue;
        // Claim download()'s exclusive lock and recheck activity after acquiring it.
        const lockFile=path.join(directory,'lock.json'), token=randomUUID();
        try{const previous=await fs.readFile(lockFile,'utf8');const owner=JSON.parse(previous);
          if(!Number.isSafeInteger(owner.pid)||owner.pid<=0||alive(owner.pid)){downloading=true;continue;}
          if(await fs.readFile(lockFile,'utf8')!==previous)continue;
          await fs.unlink(lockFile);
        }catch(error){if(error.code!=='ENOENT')throw error;}
        let handle;try{handle=await fs.open(lockFile,'wx',0o600);}catch(error){if(error.code==='EEXIST'){downloading=true;continue;}throw error;}
        try {
          await handle.writeFile(JSON.stringify({pid:process.pid,token}));await handle.close();handle=null;
          const recent=await Promise.all((await fs.readdir(directory)).filter(name=>name!=='lock.json').map(name=>fs.lstat(path.join(directory,name)).then(stat=>stat.mtimeMs>=staleCutoff)));
          if(!recent.some(Boolean))await erase(directory,parts,/^[a-f0-9]{64}$/);
        }finally{
          await handle?.close();
          try{if((await read(lockFile)).token===token)await fs.unlink(lockFile);}catch(error){if(error.code!=='ENOENT')throw error;}
        }
      } catch(error) {if(error.code==='ABORT_ERR')throw error;note('failed',directory,error);}
    }
    if(!downloading) {
      if(!context.keepDownloadedArchives) {
        for(const entry of await entries(downloads))if(entry.isFile() && matchingArchive(entry.name,repo,info)) {
          const file=path.join(downloads,entry.name);
          if((await fs.stat(file)).mtimeMs<cutoff)await erase(file,downloads,packageName);
        }
      }
      if(temporary)for(const entry of await entries(temporary))if(entry.isDirectory() && /^umeko-download-job-[a-z0-9_-]{8}$/.test(entry.name)) {
        const directory=path.join(temporary,entry.name);
        try {
          const job=await read(path.join(directory,'job.json'));
          if(await canonical(job.cache)===downloads && !alive(job.parentPid) && await lastActivity(directory)<staleCutoff)await erase(directory,temporary,/^umeko-download-job-[a-z0-9_-]{8}$/);
        } catch(error) {if(error.code==='ABORT_ERR')throw error;note('failed',directory,error);}
      }
    }
  } catch(error) {if(error.code==='ABORT_ERR'){log({kind:'aborted',path:context.installDir});report.aborted=true;} else note('failed',context.installDir,error);}
  finally {if(held)await held.release().catch(error=>{note('failed',installLock,error);});}
  return report;
}
