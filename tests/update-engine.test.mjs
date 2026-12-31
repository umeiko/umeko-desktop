import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import nativeFs, {constants, realpathSync} from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import {createHash, randomUUID} from 'node:crypto';
import {deflateRawSync, gzipSync, crc32} from 'node:zlib';
import {Readable} from 'node:stream';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {createInterface} from 'node:readline';
import {fileURLToPath} from 'node:url';
import {selectAsset, download, install, prepare, platformKey, safeName, windowsProcessGuard, renameRetry, verifyMacAppSignature, posixCleanupTargets, stopPosix, psProcesses, linuxProcesses} from '../runtime/update-engine.mjs';
import {acquireUpdateLock, cleanupStartup} from '../runtime/update-cleanup.mjs';

const sha = b => createHash('sha256').update(b).digest('hex');
const repo = 'umeko-desktop-cpp', version = 'v0.3.0';
const url = name => `https://github.com/umeiko/${repo}/releases/download/${version}/${name}`;
const exe = process.platform === 'win32' ? 'UmekoCpp.exe' : 'UmekoCpp';
const system = {linux:'Linux',darwin:'Darwin',win32:'Windows'}[process.platform];
const info = {version:'0.3.0',system,architecture:process.arch};

test('macOS updates require a successful strict signature check even on slow hosts', t => {
  const payload = '/tmp/fixture/Umeko.app';
  const log = t.mock.method(console, 'error', () => {});
  verifyMacAppSignature(payload, 'en', (executable, args, options) => {
    assert.equal(executable, '/usr/bin/codesign');
    assert.deepEqual(args, ['--verify', '--deep', '--strict', payload]);
    assert.ok(options.timeout > 45000 && options.timeout <= 180000);
    return {status:0};
  });
  assert.throws(() => verifyMacAppSignature(payload, 'zh', () => ({
    status:null, error:{code:'ETIMEDOUT'}, signal:'SIGTERM'
  })), /校验超时/);
  assert.throws(() => verifyMacAppSignature(payload, 'en', () => ({
    status:1, stderr:payload + ': sealed resource is missing'
  })), /verification failed/);
  assert.equal(log.mock.calls[1].arguments[2], 'Umeko.app: sealed resource is missing');
  assert.throws(() => verifyMacAppSignature(payload, 'zh', () => ({
    status:null, error:{code:'ENOENT'}
  })), /校验失败/);
});

function zip(entries) {
  const parts=[], central=[]; let offset=0;
  for (const e of entries) {
    const name=Buffer.from(e.name), raw=Buffer.from(e.raw || ''), data=deflateRawSync(raw), mode=e.mode || 0o100644;
    const h=Buffer.alloc(30); h.writeUInt32LE(0x04034b50); h.writeUInt16LE(20,4); h.writeUInt16LE(8,8);
    h.writeUInt32LE(crc32(raw),14); h.writeUInt32LE(data.length,18); h.writeUInt32LE(raw.length,22); h.writeUInt16LE(name.length,26);
    const c=Buffer.alloc(46); c.writeUInt32LE(0x02014b50); c.writeUInt16LE(0x314,4); c.writeUInt16LE(20,6); c.writeUInt16LE(8,10);
    c.writeUInt32LE(crc32(raw),16); c.writeUInt32LE(data.length,20); c.writeUInt32LE(raw.length,24); c.writeUInt16LE(name.length,28);
    c.writeUInt32LE((mode<<16)>>>0,38); c.writeUInt32LE(offset,42);
    parts.push(h,name,data); central.push(c,name); offset+=h.length+name.length+data.length;
  }
  const cd=Buffer.concat(central), end=Buffer.alloc(22); end.writeUInt32LE(0x06054b50); end.writeUInt16LE(entries.length,8); end.writeUInt16LE(entries.length,10); end.writeUInt32LE(cd.length,12); end.writeUInt32LE(offset,16);
  return Buffer.concat([...parts,cd,end]);
}
function tar(entries) {
  const parts=[];
  for (const e of entries) {
    const h=Buffer.alloc(512), raw=Buffer.from(e.raw||''); h.write(e.name,0,100);
    const oct=(n,start,length)=>h.write(n.toString(8).padStart(length-1,'0')+'\0',start,length);
    oct(e.mode||0o755,100,8); oct(0,108,8); oct(0,116,8); oct(e.target?0:raw.length,124,12); oct(0,136,12);
    h.fill(32,148,156); h[156]=(e.target?'2':'0').charCodeAt(0); if(e.target)h.write(e.target,157,100); h.write('ustar\0',257);
    oct(h.reduce((a,b)=>a+b,0),148,8); parts.push(h);
    if(!e.target)parts.push(raw,Buffer.alloc((512-raw.length%512)%512));
  }
  return gzipSync(Buffer.concat([...parts,Buffer.alloc(1024)]));
}
const entries = (extra=[]) => [
  {name:'UmekoCpp/'+exe,raw:'new app',mode:0o100755},
  {name:'UmekoCpp/build-info.json',raw:JSON.stringify(info)},
  {name:'UmekoCpp/runtime/update-engine.mjs',raw:'// updater'},
  {name:'UmekoCpp/runtime/node/'+(process.platform==='win32'?'node.exe':'bin/node'),raw:'node',mode:0o100755},
  ...extra,
];
async function fixture(t, bytes, suffix='.zip') {
  const base=await fs.mkdtemp(path.join(os.tmpdir(),'umeko-update-test-'));t.after(()=>fs.rm(base,{recursive:true,force:true}));
  const installDir=path.join(base,'installed'); await fs.mkdir(installDir); await fs.writeFile(path.join(installDir,exe),'old app');
  const archive=path.join(base,'update'+suffix);await fs.writeFile(archive,bytes);
  const child=spawn(process.execPath,['-e','']); await once(child,'exit');
  // Never close a developer’s installed copy when exercising a temporary bundle.
  const job={installDir,matchUmekoNames:false,executable:path.join(installDir,exe),archive,sha256:sha(bytes),version,payloadRelative:'UmekoCpp',resourceRelative:'',parentPid:child.pid};
  const jobFile=path.join(base,'job.json');await fs.writeFile(jobFile,JSON.stringify(job));await fs.writeFile(jobFile+'.commit','{}');return {base,job,jobFile};
}

test('macOS updates keep selecting ZIP when a drag-install DMG is also published', () => {
  const target = 'macos-arm64';
  const name = `UmekoCpp-${version}-${target}.zip`;
  const asset = {name,size:42,browser_download_url:url(name),digest:'sha256:'+'a'.repeat(64)};
  const dmg = {...asset,name:name.replace('.zip','.dmg'),browser_download_url:url(name.replace('.zip','.dmg'))};
  assert.equal(selectAsset([dmg,asset],repo,version,target).name,name);
});

test('select only the correct repository, stable edition, OS and architecture with checksum',()=>{
  for(const target of ['windows-x64','linux-x64','macos-arm64','macos-x64']) {
    const suffix=target.startsWith('linux')?'.tar.gz':'.zip';
    for(const r of ['umeko-desktop-cpp','umeko-desktop']) {
      const name=r===repo?`UmekoCpp-${version}-${target}${suffix}`:`Umeko-0.3.0-${target}-123abcd${suffix}`;
      const a={name,size:100,browser_download_url:`https://github.com/umeiko/${r}/releases/download/${version}/${name}`,digest:'sha256:'+'f'.repeat(64)};
      assert.equal(selectAsset([a],r,version,target).name,name);
      assert.throws(()=>selectAsset([{...a,browser_download_url:'https://evil.invalid/a'}],r,version,target));
      assert.throws(()=>selectAsset([{...a,digest:''}],r,version,target));
      assert.throws(()=>selectAsset([a,a],r,version,target));
    }
  }
});
test('download streams to a partial file and promotes only after SHA and size pass',async t=>{
  const bytes=Buffer.from('download fixture'), {base}=await fixture(t,bytes);
  const name=`UmekoCpp-${version}-${platformKey()}.zip`,asset={name,url:url(name),bytes:bytes.length,sha256:sha(bytes)};
  await download({repo,version,asset,cache:base},async()=>Readable.from([bytes.subarray(0,3),bytes.subarray(3)]));
  assert.deepEqual(await fs.readFile(path.join(base,name)),bytes);
  await fs.rm(path.join(base,name));
  await assert.rejects(download({repo,version,asset:{...asset,sha256:'0'.repeat(64)},cache:base},async()=>Readable.from([bytes])),/校验失败/);
  await assert.rejects(fs.stat(path.join(base,name)));await assert.rejects(fs.stat(path.join(base,name+'.part')));
  await assert.rejects(download({repo,version,asset:{...asset,bytes:1},cache:base},async()=>Readable.from([bytes])),/大小/);
});
test('checksum sidecar must name the selected file',async t=>{
  const bytes=Buffer.from('body'),{base}=await fixture(t,bytes),name='fixture.zip';
  const asset={name,url:url(name),bytes:4,checksumUrl:url(name+'.sha256')};
  await assert.rejects(download({repo,version,asset,cache:base},async()=>Readable.from([sha(bytes)+'  wrong.zip\n'])),/内容无效/);
  await download({repo,version,asset,cache:base},async u=>Readable.from([u.endsWith('.sha256')?sha(bytes)+'  '+name+'\n':bytes]));
  assert.deepEqual(await fs.readFile(path.join(base,name)),bytes);
});
for(const format of ['zip','tar']) test(`${format} installs a staged payload and preserves an old-version backup`,async t=>{
  const data=format==='zip'?zip(entries()):tar(entries()),{job,jobFile}=await fixture(t,data,format==='zip'?'.zip':'.tar.gz');
  await install(job,jobFile);
  assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
  const result=JSON.parse(await fs.readFile(jobFile+'.result','utf8'));
  assert.equal(await fs.readFile(path.join(result.backup,exe),'utf8'),'old app');
});
test('changed archive never modifies the existing installation',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));job.sha256='0'.repeat(64);
  await assert.rejects(install(job,jobFile),/SHA-256/);
  assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
});
test('upstream collision-renamed tar downloads retain their original archive format',async t=>{
  const {job,jobFile}=await fixture(t,tar(entries()),'.tar-1.gz');
  job.archiveName='UmekoCpp-v0.3.0-linux-x64.tar.gz';
  await install(job,jobFile);
  assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
});
test('minimal release tags install only the matching minimal edition',async t=>{
  for (const edition of ['minimal','standard']) {
    const files=entries().map(e=>e.name.endsWith('build-info.json')?{...e,raw:JSON.stringify({...info,edition})}:e);
    const {job,jobFile}=await fixture(t,zip(files));
    job.version='v0.3.0-minimal';job.edition='minimal';
    if(edition==='minimal') {
      await install(job,jobFile);
      assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
    } else {
      await assert.rejects(install(job,jobFile),/类型不匹配/);
      assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
    }
  }
});
test('malicious paths and symlinks cannot escape or redirect extraction',async t=>{
  for(const bad of ['../outside','/outside','C:/outside','a/../../outside','a\\..\\outside','a./outside'])assert.throws(()=>safeName(bad));
  for(const extra of [[{name:'../outside',raw:'bad'}],[{name:'UmekoCpp/link',raw:'../../outside',mode:0o120777}],
    [{name:'UmekoCpp/link',raw:'runtime',mode:0o120777},{name:'UmekoCpp/link/injected',raw:'bad'}]]) {
    const {job,jobFile,base}=await fixture(t,zip(entries(extra)));
    await assert.rejects(install(job,jobFile));
    assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
    await assert.rejects(fs.stat(path.join(base,'outside')));
  }
});
test('wrong payload version and missing runtime are rejected before replacement',async t=>{
  for(const files of [entries().filter(e=>!e.name.includes('/runtime/node/')),entries().map(e=>e.name.endsWith('build-info.json')?{...e,raw:JSON.stringify({...info,version:'99.0.0'})}:e)]) {
    const {job,jobFile}=await fixture(t,zip(files));await assert.rejects(install(job,jobFile));
    assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
  }
});
test('replacement failure rolls back the existing directory',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  const destination=await fs.realpath(job.installDir);
  const rename=fs.rename;
  fs.rename=async(source,target)=>{if(source.includes('.umeko-stage-')&&target===destination)throw Error('injected replacement failure');return rename(source,target);};
  try {await assert.rejects(install(job,jobFile),/injected/);} finally {fs.rename=rename;}
  assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
});
test('interactive install can retry a busy folder or close cleanly', {timeout:45000}, async t=>{
  for (const close of [false,true]) {
    const bytes=zip(entries()), {job,jobFile,base}=await fixture(t,bytes);
    const held=path.join(base,'held');
    await fs.writeFile(held,'');
    const destination=await fs.realpath(job.installDir);
    const preload=`
      import fs from 'node:fs';
      import fsp from 'node:fs/promises';
      const rename = fsp.rename;
      fsp.rename = (source, target) => {
        if (source === ${JSON.stringify(destination)} && fs.existsSync(${JSON.stringify(held)})) {
          throw Object.assign(Error('busy'), {code:'EBUSY'});
        }
        return rename(source, target);
      };
    `;
    const entry=fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url));
    const child=spawn(process.execPath,['--import','data:text/javascript,'+encodeURIComponent(preload),
      entry,'install',jobFile,'--interactive'],{windowsHide:true,stdio:['pipe','pipe','inherit'],timeout:25000});
    const exited=once(child,'close');
    let attempts=0, terminal;
    try {
      for await (const line of createInterface({input:child.stdout})) {
        const status=JSON.parse(line);
        terminal=status.state;
        if (status.state !== 'blocked') continue;
        attempts++;
        assert.match(status.message,/安装目录正被/);
        assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
        if (close) child.stdin.end();
        else {
          if (attempts === 2) await fs.unlink(held);
          child.stdin.write('retry\n');
        }
      }
      assert.equal((await exited)[0],close?1:0);
    } finally {
      if (child.exitCode===null && child.signalCode===null) child.kill();
      await exited;
    }
    assert.equal(attempts,close?1:2);
    assert.equal(terminal,close?'error':'complete');
    assert.equal(await fs.readFile(job.executable,'utf8'),close?'old app':'new app');
    assert.deepEqual(await fs.readFile(job.archive),bytes);
    assert.ok(!(await fs.readdir(base)).some(name=>name.endsWith('.update-lock') || name.startsWith('.umeko-stage-')));
  }
});

test('prepare copies the helper executable and runtime outside the install directory',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  await fs.writeFile(path.join(job.installDir,'build-info.json'),JSON.stringify(info));
  await prepare(job,jobFile);
  const prepared=JSON.parse(await fs.readFile(jobFile,'utf8'));
  assert.ok(!prepared.helperExe.startsWith(job.installDir+path.sep));
  assert.equal(await fs.readFile(prepared.helperExe,'utf8'),'old app');
});

test('bundle build metadata may link inside the bundle but never outside', async t => {
  const {base,job,jobFile} = await fixture(t,zip(entries()));
  const contents = path.join(job.installDir,'Contents');
  const resources = path.join(contents,'Resources');
  const frameworks = path.join(contents,'Frameworks');
  await fs.mkdir(resources,{recursive:true});
  await fs.mkdir(frameworks);
  await fs.writeFile(path.join(resources,'build-info.json'),JSON.stringify(info));
  job.resourceRelative = 'Contents/Frameworks';
  const link = path.join(frameworks,'build-info.json');
  try {
    await fs.symlink('../Resources/build-info.json',link);
  } catch (error) {
    if (process.platform !== 'win32' || error.code !== 'EPERM') throw error;
    // Windows without file symlink privileges can still test parent junction confinement.
    await fs.rmdir(frameworks);
    await fs.symlink(base,frameworks,'junction');
    await fs.writeFile(path.join(base,'build-info.json'),'{}');
    await assert.rejects(prepare(job,jobFile),/安装任务无效/);
    return;
  }
  await prepare(job,jobFile);
  const {helperExe} = JSON.parse(await fs.readFile(jobFile,'utf8'));
  assert.deepEqual(JSON.parse(await fs.readFile(path.join(path.dirname(helperExe),job.resourceRelative,'build-info.json'))),info);
  await fs.unlink(link);
  await fs.symlink(job.archive,link);
  await assert.rejects(prepare(job,jobFile),/安装任务无效/);
});

test('missing installer QML or runtime libraries force a fresh copy', async t => {
  const {job,jobFile} = await fixture(t,zip(entries()));
  const files = ['build-info.json','app/qml/Installer.qml','python312.dll','PySide6/Qt6Core.dll','PySide6/plugins/platforms/qwindows.dll'];
  for (const file of files) {
    await fs.mkdir(path.dirname(path.join(job.installDir,file)),{recursive:true});
    await fs.writeFile(path.join(job.installDir,file),'original');
  }
  await prepare(job,jobFile);
  const {helperExe} = JSON.parse(await fs.readFile(jobFile,'utf8'));
  const root = path.dirname(helperExe);
  for (const file of files.slice(1)) {
    await fs.unlink(path.join(root,file));
    await fs.writeFile(path.join(root,'stale'),'discard');
    await prepare(job,jobFile);
    assert.equal(await fs.readFile(path.join(root,file),'utf8'),'original');
    assert.equal(await present(path.join(root,'stale')),false);
  }
});

test('prepare restores missing or truncated files throughout the staged runtime', async t => {
  const {job,jobFile} = await fixture(t,zip(entries()));
  job.resourceRelative = '_internal';
  const files = ['PySide6/Qt6Network.dll','base_library.zip','app/qml/english.js'];
  for (const name of [...files,'build-info.json','app/qml/Installer.qml','runtime/node/node.exe',
                      'runtime/update-engine.mjs','runtime/update-cleanup.mjs']) {
    const file = path.join(job.installDir,job.resourceRelative,name);
    await fs.mkdir(path.dirname(file),{recursive:true});
    await fs.writeFile(file,'original');
  }
  await prepare(job,jobFile);
  const {helperExe} = JSON.parse(await fs.readFile(jobFile,'utf8'));
  const staged = name => path.join(path.dirname(helperExe),job.resourceRelative,name);
  for (const name of files) {
    await fs.unlink(staged(name));
    await prepare(job,jobFile);
    assert.equal(await fs.readFile(staged(name),'utf8'),'original');
  }
  await fs.truncate(staged('base_library.zip'),1);
  await prepare(job,jobFile);
  assert.equal(await fs.readFile(staged('base_library.zip'),'utf8'),'original');
  const external = path.join(job.installDir,job.resourceRelative,'PySide6');
  await fs.rm(staged('PySide6'),{recursive:true});
  await fs.symlink(external,staged('PySide6'),process.platform === 'win32' ? 'junction' : 'dir');
  await prepare(job,jobFile);
  assert.ok((await fs.lstat(staged('PySide6'))).isDirectory());
  assert.equal(await fs.readFile(staged(files[0]),'utf8'),'original');
});

test('only silent preparation waits for a lock on an empty cache',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  await fs.writeFile(path.join(job.installDir,'build-info.json'),JSON.stringify(info));
  const {held}=await acquireUpdateLock(lockOf(job.installDir),'install');
  assert.ok(held);
  try {
    const start=performance.now();
    await assert.rejects(prepare({...job,silentPrestage:false,language:'en'},jobFile),/Another Umeko update/);
    assert.ok(performance.now()-start<1000);
    const silent=prepare({...job,silentPrestage:true},jobFile);
    await Promise.all([silent,new Promise(resolve=>setTimeout(resolve,300)).then(()=>held.release())]);
  } catch (error) {
    await held.release();
    throw error;
  }
});

test('a warm click reports contention without waiting behind another installer',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  await fs.writeFile(path.join(job.installDir,'build-info.json'),JSON.stringify(info));
  await prepare(job,jobFile);
  const {held}=await acquireUpdateLock(lockOf(job.installDir),'install');
  assert.ok(held);
  try {
    const start = performance.now();
    await assert.rejects(prepare({...job,language:'en'},jobFile),/Another Umeko update/);
    assert.ok(performance.now()-start < 1000);
  } finally { await held.release(); }
});

test('a warm helper is reused only for the same build and verified target',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  const build=path.join(job.installDir,'build-info.json');
  await fs.writeFile(build,JSON.stringify(info));
  const modules=path.join(job.installDir,'runtime','pi','node_modules');
  await fs.mkdir(modules,{recursive:true});
  await prepare(job,jobFile);
  const {helperExe}=JSON.parse(await fs.readFile(jobFile,'utf8'));
  const before=await fs.stat(helperExe);
  await prepare(job,jobFile);
  assert.equal((await fs.stat(helperExe)).ino,before.ino);
  if(process.platform==='win32')
    assert.equal(await present(path.join(path.dirname(helperExe),'runtime','pi')),false);
  await assert.rejects(prepare({...job,sha256:'b'.repeat(64)},jobFile),/安装任务/);
  await fs.appendFile(build,' ');
  await assert.rejects(prepare(job,jobFile),/安装任务/);
});

test('a waiting installer releases its lock on cancellation before an immediate retry',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  await fs.writeFile(jobFile,JSON.stringify({...job,parentPid:process.pid}));
  await fs.rm(jobFile+'.commit');
  const child=spawn(process.execPath,[fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url)),
    'install',jobFile,'--interactive'],{windowsHide:true});
  t.after(()=>{if(child.exitCode===null)child.kill();});
  const exit=once(child,'exit');
  const lines=createInterface({input:child.stdout});
  assert.equal(JSON.parse((await once(lines,'line'))[0]).state,'waiting');
  assert.ok(await present(lockOf(job.installDir)));
  await fs.writeFile(jobFile+'.cancel','{}');
  const [code,signal]=await exit;
  assert.equal(signal,null);
  assert.equal(code,1);
  assert.equal(await present(lockOf(job.installDir)),false);
  await fs.rm(jobFile+'.cancel');
  await fs.writeFile(jobFile+'.commit','{}');
  await install(job,jobFile);
});

test('an uncommitted or cancelled handoff never replaces the application',async t=>{
  for(const cancelled of [false,true]) {
    const {job,jobFile}=await fixture(t,zip(entries()));
    if(cancelled)await fs.writeFile(jobFile+'.cancel','{}'); else await fs.rm(jobFile+'.commit');
    await assert.rejects(install(job,jobFile),/未修改现有版本/);
    assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
  }
});

test('Windows parent handle remains unsignaled after exit code is set; timeout leaves installation untouched',async t=>{
  for (const language of ['zh','en']) {
    const {job,jobFile,base}=await fixture(t,zip(entries()));
    let waited, closed = false;
    // A published exit code is deliberately irrelevant to the handle result.
    const guard = {exitCode:0, async wait(timeout) {waited=timeout; return false;}, close() {closed=true;}};
    job.language=language;
    const before=await fs.readdir(base);
    const message=language==='en' ? 'The previous version has not fully exited. Restart your computer before updating again.' :
      '旧版本进程没有完全退出，请重启电脑后再更新。';
    await assert.rejects(install(job,jobFile,{guard}), error=>error.message===message);
    assert.equal(waited,8000);
    assert.equal(closed,true);
    assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
    assert.deepEqual(await fs.readdir(base),before);
    console.log(`parent-timeout (${language}): ${message}; installation unchanged`);
  }
});

test('cleanup protects the installer, stops the hung parent and clears a late worker before swap',async t=>{
  const {job,jobFile,base}=await fixture(t,zip(entries()));
  const workers=[];
  const code="process.on('SIGTERM',()=>{});console.log('ready');setInterval(()=>{},1000)";
  const bridge=path.join(job.installDir,'bridge.mjs');
  await fs.writeFile(bridge,code);
  async function launch(executable,cwd) {
    const child=spawn(executable,executable===worker?[bridge]:['-e',code],
      {cwd,windowsHide:true});
    workers.push(child);
    await once(child.stdout,'data');
    return child;
  }
  const worker=path.join(job.installDir,path.basename(process.execPath));
  await fs.copyFile(process.execPath,worker);
  try {
    const parent=await launch(process.execPath,base);
    const installer=await launch(process.execPath,base);
    Object.assign(job,{parentPid:parent.pid,parentGraceMs:200,installerPid:installer.pid});
    const first=await launch(worker,job.installDir);
    if (process.platform!=='win32') {
      // The installer runs separately so these workers are not its own children.
      const unrelated=await launch(process.execPath,base);
      await fs.writeFile(jobFile,JSON.stringify(job));
      // Deny only the unrelated process's exe link. Keep real discovery,
      // identity checks, signals, archive replacement and logging intact.
      const preload=`import fs from 'node:fs';
        const readlink=fs.readlinkSync;
        fs.readlinkSync=(file,...args)=>{
          if(file==='/proc/${unrelated.pid}/exe') throw Object.assign(Error('denied'),{code:'EACCES'});
          return readlink(file,...args);
        };`;
      const args=process.platform==='linux'?['--import','data:text/javascript,'+encodeURIComponent(preload)]:[];
      const engine=spawn(process.execPath,[...args,fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url)),
        'install',jobFile],{windowsHide:true});
      workers.push(engine);
      let output='';
      engine.stdout.on('data',data=>{output+=data;});
      assert.deepEqual(await once(engine,'exit'),[0,null],output);
      assert.doesNotMatch(output,/"blocked"/);
      assert.doesNotMatch(output,/workerImage is not defined/);
      if (process.platform==='linux') {
        for (const text of [output,await fs.readFile(jobFile+'.log','utf8')]) {
          const event=text.trim().split('\n').map(line=>JSON.parse(line)).find(row=>row.discoveryIncomplete);
          assert.equal(event?.state,'cleaning');
          assert.ok(event.inaccessibleCount>=1);
          assert.ok(event.denied.includes(unrelated.pid));
        }
      }
      assert.equal(unrelated.exitCode,null);
      assert.equal(unrelated.signalCode,null);
      assert.equal(parent.signalCode,'SIGKILL');
      assert.equal(first.signalCode,'SIGKILL');
      assert.equal(installer.signalCode,null);
      assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
      return;
    }
    let late;
    const read=fs.readFile;
    t.mock.method(fs,'readFile',async (file,...args)=>{
      if(path.basename(file)==='build-info.json' && !late) {
        assert.notEqual(first.exitCode ?? first.signalCode,null);
        late=await launch(worker,job.installDir);
      }
      return read(file,...args);
    });
    await install(job,jobFile,{onBlocked(){assert.fail('automatic cleanup must precede rename');}});
    assert.notEqual(parent.exitCode ?? parent.signalCode,null);
    assert.notEqual(late.exitCode ?? late.signalCode,null);
    assert.equal(installer.exitCode,null);
    assert.equal(installer.signalCode,null);
    assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
  } finally {
    for(const child of workers) if(child.exitCode===null && child.signalCode===null) {
      const exit=once(child,'exit');child.kill('SIGKILL');await exit;
    }
  }
});

test('bundled interpreters require a direct entry, registration or verified Umeko ancestry',async()=>{
  const image='/apps/Umeko/runtime/node';
  const rows=[
    {pid:401,ppid:1,start:'10',image,script:'/home/user/my-script.js'},
    {pid:402,ppid:1,start:'11',image,script:'/apps/Umeko/runtime/bridge.mjs'},
    {pid:403,ppid:1,start:'12',image},
    {pid:404,ppid:1,start:'13',image:'/apps/Umeko/Umeko'},
    {pid:405,ppid:404,start:'14',image},
    {pid:406,ppid:405,start:'15',image},
    {pid:407,ppid:404,start:'9',image},
    ...['python3.12','java','pwsh','powershell','cmd','bash','sh'].map((name,i)=>({
      pid:410+i,ppid:1,start:'16',image:'/apps/Umeko/runtime/'+name,script:'/home/user/script'})),
  ];
  const signals=[];
  const outcome=await stopPosix({installDir:'/apps/Umeko',managedProcesses:[rows[2]]},null,{
    discover:()=>rows,identity:pid=>rows.find(row=>row.pid===pid),
    signal:(...args)=>signals.push(args),isAlive:()=>false});
  assert.deepEqual(signals,[402,403,404,405,406].map(pid=>[pid,'SIGTERM']));
  assert.deepEqual(outcome.stopped,[402,403,404,405,406]);
});

function ubuntuInterpreterLinks(t) {
  const realpath = realpathSync.native;
  const links = new Map([['/usr/bin/python3','/usr/bin/python3.10'],['/bin/sh','/usr/bin/dash']]);
  t.mock.method(realpathSync,'native',(file,...args)=>links.get(file) ?? realpath(file,...args));
}

test('macOS orphan cleanup uses only the script operand of flattened ps args',async t=>{
  ubuntuInterpreterLinks(t);
  const start='Mon Jan  1 00:00:00 2024';
  const external='/Users/me/my-tool.js';
  const stat=nativeFs.statSync;
  const files=new Set([external]);
  // Model the macOS file namespace even when the test host has no /Applications.
  t.mock.method(nativeFs,'statSync',(file,options)=>
    files.has(file) ? stat(fileURLToPath(import.meta.url)) : stat(file,options));
  for(const app of ['Umeko.app','My Umeko.app']) {
    const installDir='/Applications/'+app;
    const runtime=installDir+'/Contents/Resources/runtime';
    const script=runtime+'/session-files.mjs';
    const worker=installDir+'/Contents/Resources/app/worker.py';
    files.add(script);
    files.add(worker);
    const args=[
      ['/usr/bin/node','node '+script+' --list-sessions '+(app.includes(' ')?'/tmp/work dir':'/some/dir')],
      ['/usr/bin/node','node '+external+' --input '+script],
      [runtime+'/node',runtime+'/node '+external+' --flag '+script],
      [runtime+'/node',runtime+'/node --experimental-modules "'+script+'" --list-sessions /tmp'],
      ['/usr/bin/python3','python3 -u '+worker+' --port 1234'],
      ['/usr/bin/node','node -e '+script],
    ];
    const run=(_,columns)=>({status:0,stdout:args.map(([image,command],i)=>
      (431+i)+(columns.at(-1).endsWith('comm=')?' 1 '+start+' '+image:' '+start+' '+command)
    ).join('\n')});
    const rows=psProcesses(undefined,run,{},'darwin');
    const signals=[];
    const outcome=await stopPosix({installDir},null,{
      discover:()=>rows,identity:pid=>rows.find(row=>row.pid===pid),
      signal:(...args)=>signals.push(args),isAlive:()=>false});
    assert.deepEqual(signals,[431,434,435].map(pid=>[pid,'SIGTERM']));
    assert.deepEqual(outcome.stopped,[431,434,435]);
    assert.deepEqual(rows.map(row=>row.script),[script,external,external,script,worker,undefined]);
  }
});

test('macOS args ps failures retain comm records and emit redacted partial diagnostics',async t=>{
  const log=t.mock.method(console,'error',()=>{});
  for(const [failure,reason] of [
    [{error:Object.assign(Error('private argument'),{code:'ETIMEDOUT'})},'ETIMEDOUT'],
    [{status:2},'exit 2'],[{signal:'SIGKILL'},'SIGKILL'],[Error('private argument'),'spawn error'],
  ]) {
    const run=(_file,args)=>{
      if(args.at(-1).endsWith('comm='))
        return {status:0,stdout:'421 1 Mon Jan  1 00:00:00 2024 /apps/Umeko/Umeko'};
      if(failure instanceof Error) throw failure;
      return {...failure,stderr:'private argument'};
    };
    const signals=[];
    const outcome=await stopPosix({installDir:'/apps/Umeko'},null,{
      discover:(_,diagnostics)=>psProcesses(undefined,run,diagnostics,'darwin'),
      identity:pid=>psProcesses(pid,run)[0],signal:pid=>signals.push(pid),isAlive:()=>false});
    assert.deepEqual(signals,[421]);
    assert.equal(outcome.discoveryFailed,false);
    assert.equal(outcome.discoveryIncomplete,true);
    assert.equal(outcome.discoveryError,'ps args: '+reason);
    assert.deepEqual(JSON.parse(log.mock.calls.at(-1).arguments[1]),outcome);
    assert.doesNotMatch(JSON.stringify(outcome),/private argument/);
  }
  assert.equal(log.mock.callCount(),4);
});

test('POSIX cleanup limits matches to executable paths and protects the installer tree',()=>{
  const job={installDir:'/apps/Umeko',installerPid:42,cache:'/apps/Umeko/cache',profileDir:'/user/profile'};
  const rows=[
    [1,0,'/apps/Umeko/app'],[42,41,'/apps/Umeko/app'],[43,42,'/apps/Umeko/node'],
    [44,1,'/apps/Umeko/cache/node'],[45,1,'/apps/Umeko/node'],[46,1,'/apps/Umeko2/node'],
    [47,1,'/user/profile/provider-plugins/tool'],[48,1,'/usr/bin/editor'],[41,1,'/apps/Umeko/app'],
  ].map(([pid,ppid,image])=>({pid,ppid,image}));
  rows[4].script = '/apps/Umeko/bridge.mjs';
  rows.push({pid:49,ppid:1,image:'/usr/bin/node',script:'/apps/Umeko/tool.js'},
    {pid:50,ppid:1,image:'/usr/bin/node',script:'/apps/Umeko/cache/installer.js'},
    {pid:51,ppid:1,image:'/usr/bin/node',script:'/apps/Umeko/../editor.js'});
  assert.deepEqual(posixCleanupTargets(job,rows).map(row=>row.pid),[45,47,49]);
  assert.deepEqual(posixCleanupTargets(job,[]),[]);
  for(const installDir of ['','/','relative']) assert.deepEqual(posixCleanupTargets({...job,installDir},rows),[]);
});

test('POSIX cleanup follows workers across installations but cuts off browsers and openers',t=>{
  ubuntuInterpreterLinks(t);
  const job={installDir:'/apps/Umeko',parentPid:101,installerPid:102};
  const rows=[
    [101,1,'/apps/Umeko/Umeko'],[102,101,'/cache/Umeko'],[103,102,'/apps/Umeko/node'],
    [104,101,'/usr/bin/python3'],[105,104,'/usr/bin/node'],[106,101,'/usr/bin/chrome'],
    [107,106,'/apps/Umeko/node'],[108,106,'/usr/bin/python'],[109,101,'/usr/bin/xdg-open'],
    [110,109,'/usr/bin/node'],[111,1,'/other/Umeko'],[112,111,'/bin/sh'],
    [113,1,'/other/umeko-command-host'],[114,113,'/usr/bin/python3.12'],
    [115,104,'/usr/bin/editor'],[116,115,'/apps/Umeko/tool'],
  ].map(([pid,ppid,image])=>({pid,ppid,image,start:'100'}));
  rows[4].script = '/apps/Umeko/runtime/worker.mjs';
  rows[13].script = '/apps/Umeko/runtime/service.py';
  job.managedProcesses = [rows[3],rows[11]];
  assert.deepEqual(posixCleanupTargets(job,rows,rows[0]).map(row=>row.pid),[101,104,105,111,112,113,114]);
});

test('POSIX cleanup matches symlinked parent and worker identities before signaling',async t=>{
  ubuntuInterpreterLinks(t);
  const parent={pid:811,ppid:1,start:'10',image:'/usr/bin/python3'};
  const worker={pid:812,ppid:811,start:'11',image:'/bin/sh'};
  const job={installDir:'/apps/Umeko',parentPid:811,managedProcesses:[worker]};
  const rows=[{...parent,image:'/usr/bin/python3.10'},{...worker,image:'/usr/bin/dash'}];
  const signals=[];
  const outcome=await stopPosix(job,parent,{discover:()=>rows,
    identity:pid=>pid===811?parent:worker,signal:(...args)=>signals.push(args),isAlive:()=>false});
  assert.deepEqual(signals,[[811,'SIGTERM'],[812,'SIGTERM']]);
  assert.deepEqual(outcome.stopped,[811,812]);
});

test('external interpreter branches survive while registered workers survive reparenting as targets',async t=>{
  ubuntuInterpreterLinks(t);
  const parent={pid:201,ppid:1,start:'1',image:'/apps/Umeko/Umeko'};
  const server={pid:202,ppid:201,start:'2',image:'/usr/bin/python3'};
  const tool={pid:203,ppid:202,start:'3',image:'/usr/bin/node',script:'/apps/Umeko/runtime/tool.js'};
  const job={installDir:'/apps/Umeko',parentPid:201,managedProcesses:[server],protectedProcesses:new Map()};
  const rows=[parent,server,tool,
    {pid:204,ppid:201,start:'4',image:'/usr/bin/python3',script:'-m'},
    {pid:205,ppid:204,start:'5',image:'/apps/Umeko/node'},
    {pid:206,ppid:201,start:'6',image:'/usr/bin/java',script:'-jar'},
    {pid:207,ppid:206,start:'7',image:'/usr/bin/node'}];
  assert.deepEqual(posixCleanupTargets(job,rows,parent).map(r=>r.pid),[201,202,203]);
  assert.deepEqual(posixCleanupTargets(job,[{...rows[4],ppid:1}],parent),[]);
  const orphan={...server,ppid:1};
  for (const change of [{start:'7'},{image:'/usr/bin/java'}])
    assert.deepEqual(posixCleanupTargets(job,[{...orphan,...change},{...tool,script:undefined}],parent),[]);
  const signals=[];
  const outcome=await stopPosix(job,parent,{discover:()=>[orphan,tool],
    identity:pid=>pid===202?orphan:tool,signal:(...args)=>signals.push(args),isAlive:()=>false});
  assert.deepEqual(signals,[[202,'SIGTERM'],[203,'SIGTERM']]);
  assert.deepEqual(outcome.stopped,[202,203]);
});

test('a registered service cannot authorize external Python, Java or Node children',async()=>{
  const service={pid:220,ppid:1,image:'/usr/bin/node',start:'1'};
  const rows=[service,
    {pid:221,ppid:220,image:'/usr/bin/python3',start:'2',script:'-m',args:['-m','idlelib']},
    {pid:222,ppid:220,image:'/usr/bin/java',start:'3',script:'-jar',args:['-jar','Editor.jar']},
    {pid:223,ppid:220,image:'/usr/bin/node',start:'4',script:'/outside/editor.js'},
    {pid:224,ppid:221,image:'/usr/bin/python3',start:'5'}];
  const signals=[];
  const outcome=await stopPosix({installDir:'/apps/Umeko',managedProcesses:[service]},null,{
    discover:()=>rows,identity:pid=>rows.find(row=>row.pid===pid),
    signal:(...args)=>signals.push(args),isAlive:()=>false});
  assert.deepEqual(signals,[[220,'SIGTERM']]);
  assert.deepEqual(outcome.stopped,[220]);
});

test('partial procfs denial counts unrelated processes and identifies inaccessible workers',async t=>{
  t.mock.method(nativeFs,'readdirSync',()=>['301','302','303']);
  t.mock.method(nativeFs,'readFileSync',()=>'(proc) S 1 '+'0 '.repeat(17)+'100');
  t.mock.method(nativeFs,'readlinkSync',file=>{
    if (file==='/proc/301/exe') return '/usr/bin/editor';
    throw Object.assign(Error('denied'),{code:'EACCES'});
  });
  const job={installDir:'/apps/Umeko',managedProcesses:[{pid:302,start:'100',image:'/usr/bin/node'}]};
  const outcome=await stopPosix(job,null,{discover:linuxProcesses,signal:()=>assert.fail()});
  assert.equal(outcome.discoveryIncomplete,true);
  assert.equal(outcome.inaccessibleCount,2);
  assert.deepEqual(outcome.denied,[302,303]);
  assert.deepEqual(outcome.remaining,[302]);
});

test('unknown procfs denials reach installer diagnostics even without targets',async t=>{
  const log=t.mock.method(console,'error',()=>{});
  const codes=['EPERM','EACCES','ENOENT','ESRCH'];
  const entries=['310','311','312','313','314','315','316','317','310'];
  t.mock.method(nativeFs,'readdirSync',()=>entries);
  function deny(file) {
    throw Object.assign(Error('unreadable'),{code:codes[(Number(file.split('/')[2])-310)%4]});
  }
  t.mock.method(nativeFs,'readlinkSync',file=>Number(file.split('/')[2])<314?deny(file):'/usr/bin/node');
  t.mock.method(nativeFs,'readFileSync',file=>file.endsWith('/stat')?'(proc) S 1 '+'0 '.repeat(17)+'100':deny(file));
  const outcome=await stopPosix({installDir:'/apps/Umeko'},null,{discover:linuxProcesses,signal:()=>assert.fail()});
  assert.equal(outcome.discoveryFailed,false);
  assert.equal(outcome.discoveryIncomplete,true);
  assert.equal(outcome.inaccessibleCount,4);
  assert.deepEqual(outcome.denied,[310,311,314,315]);
  assert.deepEqual(outcome.remaining,[]);
  assert.equal(log.mock.callCount(),1);
  assert.deepEqual(JSON.parse(log.mock.calls[0].arguments[1]),outcome);
});

test('POSIX cleanup resolves directory aliases for installs, plugins, images and exclusions',async t=>{
  const base=await fs.mkdtemp(path.join(os.tmpdir(),'cleanup-alias-'));
  t.after(()=>fs.rm(base,{recursive:true,force:true}));
  const real=path.join(base,'real'), alias=path.join(base,'alias');
  await fs.mkdir(real);
  await fs.symlink(real,alias,process.platform==='win32'?'junction':'dir');
  const files=['app/helper','app/cache/helper','app/runtime/helper','profile/desktop-plugins/tool'];
  for (const file of files) {
    await fs.mkdir(path.dirname(path.join(real,file)),{recursive:true});
    await fs.writeFile(path.join(real,file),'');
  }
  // Present the current drive as a POSIX volume while resolving actual junctions.
  const posix=file=>file.slice(path.parse(file).root.length-1).split(path.sep).join('/');
  if (process.platform==='win32') {
    const native=realpathSync.native;
    t.mock.method(realpathSync,'native',file=>posix(native(file)));
  }
  const job={installDir:posix(alias)+'/app',cache:posix(alias)+'/app/cache',
    runtimeDir:posix(alias)+'/app/runtime',profileDir:posix(alias)+'/profile'};
  const rows=files.map((file,i)=>({pid:101+i,ppid:1,image:posix(real)+'/'+file}));
  rows.push({pid:105,ppid:1,image:posix(alias)+'/app/helper'});
  assert.deepEqual(posixCleanupTargets(job,rows).map(row=>row.pid),[101,104,105]);
});

test('POSIX cleanup skips reused PIDs before the first signal and records permission failures',async()=>{
  const job={installDir:'/apps/Umeko'};
  const row={pid:321,ppid:1,start:'100',image:'/apps/Umeko/node',script:'/apps/Umeko/bridge.mjs'};
  const signals=[];
  for (const change of [{start:'101'},{image:'/usr/bin/editor'}]) {
    const outcome=await stopPosix(job,null,{discover:()=>[row],identity:()=>({...row,...change}),
      signal:(...args)=>signals.push(args)});
    assert.deepEqual(signals,[]);
    assert.deepEqual(outcome.stopped,[]);
  }
  const outcome=await stopPosix(job,null,{discover:()=>[row],identity:()=>row,
    signal:(...args)=>{signals.push(args);throw Object.assign(Error('denied'),{code:'EPERM'});}});
  assert.deepEqual(signals,[[321,'SIGTERM']]);
  assert.deepEqual(outcome,{discoveryFailed:false,discoveryError:null,stopped:[],denied:[321],failed:[],remaining:[321]});
});

test('POSIX escalation skips a PID reused after SIGTERM',async()=>{
  const row={pid:321,ppid:1,start:'100',image:'/apps/Umeko/node',script:'/apps/Umeko/bridge.mjs'};
  const signals=[];
  const outcome=await stopPosix({installDir:'/apps/Umeko'},null,{
    discover:()=>[row],identity:()=>signals.length ? {...row,start:'101'} : row,
    signal:(...args)=>signals.push(args),isAlive:()=>true,
  });
  assert.deepEqual(signals,[[321,'SIGTERM']]);
  assert.deepEqual(outcome.remaining,[]);
});

test('POSIX discovery reports ps errors, signals and timeouts even with partial output',async()=>{
  for (const [result,reason] of [[{status:2},'ps exited with 2'],[{signal:'SIGKILL'},'ps exited with SIGKILL'],
      [{error:Object.assign(Error('timeout'),{code:'ETIMEDOUT'})},'ETIMEDOUT']]) {
    const outcome=await stopPosix({installDir:'/apps/Umeko'},null,{
      discover:()=>psProcesses(undefined,()=>({...result,stdout:'321 1 Mon Jan 1 00:00:00 2024 /apps/Umeko/node'})),
      signal:()=>assert.fail('must discard partial discovery'),
    });
    assert.equal(outcome.discoveryFailed,true);
    assert.equal(outcome.discoveryError,reason);
    assert.deepEqual(outcome.stopped,[]);
  }
});

test('Windows installer holds the live parent handle until termination before replacing files', {skip:process.platform!=='win32'}, async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  const child=spawn(process.execPath,['-e',"console.log('ready');setInterval(()=>{},1000)"],{windowsHide:true,stdio:['ignore','pipe','pipe']});
  t.after(()=>{if(child.exitCode===null && child.signalCode===null)child.kill();});
  await once(child.stdout,'data');
  job.parentPid=child.pid;
  const guard=await windowsProcessGuard(job,jobFile);
  let finished=false;
  const result=install(job,jobFile,{guard}).then(()=>{finished=true;});
  await new Promise(resolve=>setTimeout(resolve,250));
  assert.equal(finished,false);
  assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
  const exited=once(child,'exit');child.kill();await exited;
  await result;
  assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
  console.log('parent-handle: live parent => waiting; terminated parent => installation completed');
});

test('Windows rename diagnostics identify an external executable holding the installation working directory', {skip:process.platform!=='win32'}, async t=>{
  const {job,jobFile,base}=await fixture(t,zip(entries()));
  const sibling=job.installDir+'-sibling';await fs.mkdir(sibling);
  const launch=cwd=>spawn(process.execPath,['-e',"console.log('ready');setInterval(()=>{},1000)"],{cwd,windowsHide:true,stdio:['ignore','pipe','pipe']});
  const child=launch(job.installDir), unrelated=launch(sibling);
  t.after(()=>{for(const worker of [child,unrelated])if(worker.exitCode===null && worker.signalCode===null)worker.kill();});
  await Promise.all([once(child.stdout,'data'),once(unrelated.stdout,'data')]);
  const guard=await windowsProcessGuard(job,jobFile);
  t.after(()=>guard.close());
  try {
    assert.equal(await guard.wait(0),true);
    const target=path.join(base,'renamed');
    await assert.rejects(renameRetry(job.installDir,target,{guard}), error=>{
      assert.ok(['EPERM','EACCES','EBUSY'].includes(error.code));
      assert.equal(error.message,`安装目录正被这些程序使用：${path.basename(process.execPath)}。请关闭它们后重试。`);
      console.log(`cwd-lock: ${error.message}`);
      return true;
    });
    const exited=once(child,'exit');child.kill();await exited;
    // The sibling process is still running and must not block this directory.
    await renameRetry(job.installDir,target,{guard});
    assert.equal(await fs.readFile(path.join(target,exe),'utf8'),'old app');
    console.log('cwd-lock: holder terminated => rename succeeded; sibling process remained running');
  } finally {
    for (const worker of [child,unrelated]) {
      if (worker.exitCode===null && worker.signalCode===null) {const exited=once(worker,'exit');worker.kill();await exited;}
    }
    await guard.close();
  }
});

test('Windows guard stopBlockers terminates locking process so rename succeeds while sparing sibling', {skip:process.platform!=='win32'}, async t=>{
  const {job,jobFile,base}=await fixture(t,zip(entries()));
  const sibling=job.installDir+'-sibling';await fs.mkdir(sibling);
  const launch=cwd=>spawn(process.execPath,['-e',"console.log('ready');setInterval(()=>{},1000)"],{cwd,windowsHide:true,stdio:['ignore','pipe','pipe']});
  const holder=launch(job.installDir), unrelated=launch(sibling);
  t.after(()=>{for(const worker of [holder,unrelated])if(worker.exitCode===null && worker.signalCode===null)worker.kill();});
  await Promise.all([once(holder.stdout,'data'),once(unrelated.stdout,'data')]);
  const guard=await windowsProcessGuard(job,jobFile);
  t.after(()=>guard.close());
  try {
    assert.equal(await guard.wait(0),true);
    await guard.stopUmekoProcesses();
    assert.equal(holder.exitCode,null);
    const target=path.join(base,'renamed-after-stop');
    let stoppedViaCallback=false;
    await renameRetry(job.installDir,target,{
      guard,
      async onBlocked(error, ctx) {
        assert.ok(error.blockers.includes(path.basename(process.execPath)));
        const stopped=await ctx.guard.stopBlockers({elevate:false});
        assert.ok(stopped.stopped.includes(path.basename(process.execPath)));
        assert.deepEqual(stopped.remaining,[]);
        stoppedViaCallback=true;
        return true;
      },
    });
    assert.equal(stoppedViaCallback,true);
    assert.equal(await fs.readFile(path.join(target,exe),'utf8'),'old app');
    assert.equal(unrelated.exitCode,null);
    assert.equal(unrelated.signalCode,null);
  } finally {
    for (const worker of [holder,unrelated]) {
      if (worker.exitCode===null && worker.signalCode===null) {const exited=once(worker,'exit');worker.kill();await exited;}
    }
    await guard.close();
  }
});

test('Windows locked-folder diagnostics localize unknown owners and preserve the error code',async t=>{
  const rename=fs.rename;
  fs.rename=async()=>{throw Object.assign(Error('locked'),{code:'EACCES'});};
  t.after(()=>{fs.rename=rename;});
  await assert.rejects(renameRetry('source','target',{guard:{async blockers(){return [];}},language:'en'}),error=>
    error.code==='EACCES' && error.message==='The installation folder is being used by another program. Close it and try again.');
});
test('framework-style internal symlinks survive installation', {skip:process.platform==='win32'}, async t=>{
  for(const format of ['zip','tar']) {
    const extra=format==='zip'?[{name:'UmekoCpp/node-link',raw:'runtime/node',mode:0o120777}]:[{name:'UmekoCpp/node-link',target:'runtime/node'}];
    const {job,jobFile}=await fixture(t,format==='zip'?zip(entries(extra)):tar(entries(extra)),format==='zip'?'.zip':'.tar.gz');
    await install(job,jobFile);
    assert.equal(await fs.readlink(path.join(job.installDir,'node-link')),'runtime/node');
  }
});
test('existing installation paths through a directory alias are canonicalized', {skip:process.platform==='win32'}, async t=>{
  const {job,jobFile,base}=await fixture(t,zip(entries()));
  const alias=path.join(base,'installed-alias');
  await fs.symlink(job.installDir,alias);
  job.executable=path.join(alias,exe);
  await install(job,jobFile);
  assert.equal(await fs.readFile(job.executable,'utf8'),'new app');
});

async function cleanupFixture(t) {
  // Failure-injection hooks and reported paths must use the same spelling on
  // Windows (os.tmpdir() can contain an 8.3 alias). Separate cases retain aliases.
  const base=await fs.realpath(await fs.mkdtemp(path.join(os.tmpdir(),'umeko-cleanup-test-')));
  t.after(()=>fs.rm(base,{recursive:true,force:true}));
  const installDir=path.join(base,'Umeko'), updatesDir=path.join(base,'cache','updates');
  const cache=path.join(updatesDir,'a'.repeat(32)), downloadsDir=path.join(base,'downloads','Umeko');
  const profileDir=path.join(base,'profile'), backup=installDir+'.previous-12345678-1234-1234-1234-123456789abc';
  for(const dir of [installDir,cache,downloadsDir,profileDir,backup])await fs.mkdir(dir,{recursive:true});
  for(const dir of [installDir,backup]) {
    await fs.writeFile(path.join(dir,'build-info.json'),JSON.stringify({...info,version:'0.3.0'}));
    await fs.writeFile(path.join(dir,exe),dir===installDir?'current':'rollback');
  }
  await fs.writeFile(path.join(profileDir,'settings.json'),'user data');
  const archive=path.join(downloadsDir,`Umeko-0.3.0-${platformKey()}-123abcd.zip`);
  await fs.writeFile(archive,'downloaded package');
  const job={installDir,executable:path.join(installDir,exe),cache,archive,resourceRelative:'',version:'v0.3.0',profileDir};
  const jobFile=path.join(cache,'job.json');
  await fs.writeFile(jobFile,JSON.stringify(job));
  await fs.writeFile(jobFile+'.result',JSON.stringify({installDir,backup,version:job.version}));
  const child=spawn(process.execPath,['-e',''],{windowsHide:true});await once(child,'exit');
  await fs.writeFile(jobFile+'.ready',JSON.stringify({pid:child.pid}));
  const context={installDir,executable:job.executable,resourceRelative:'',version:job.version,profileDir,updatesDir,downloadsDir};
  await fs.writeFile(jobFile+'.started',JSON.stringify(context));
  return {base,job,jobFile,backup,context};
}

test('successful startup removes the package and old program as well as installer cache',async t=>{
  const {job,jobFile,backup}=await cleanupFixture(t);
  const worker=spawn(process.execPath,[path.resolve('runtime/update-engine.mjs'),'cleanup',jobFile],{windowsHide:true});
  let error='';worker.stderr.on('data',chunk=>error+=chunk);
  const [code]=await once(worker,'exit');assert.equal(code,0,error);
  await assert.rejects(fs.stat(backup),{code:'ENOENT'});
  await assert.rejects(fs.stat(job.archive),{code:'ENOENT'});
  await assert.rejects(fs.stat(job.cache),{code:'ENOENT'});
  assert.equal(await fs.readFile(path.join(job.profileDir,'settings.json'),'utf8'),'user data');
});

test('installer launch without successful application startup keeps rollback and its receipt',async t=>{
  const {job,jobFile,backup}=await cleanupFixture(t);
  await fs.rm(jobFile+'.started');
  const worker=spawn(process.execPath,[path.resolve('runtime/update-engine.mjs'),'cleanup',jobFile],{windowsHide:true});
  const [code]=await once(worker,'exit');assert.equal(code,0);
  assert.equal(await fs.readFile(path.join(backup,exe),'utf8'),'rollback');
  await fs.access(job.archive);await fs.access(jobFile+'.result');
});

test('desktop startup keeps downloaded archives when cleanup is left to the installer',async t=>{
  const {job,context,backup}=await cleanupFixture(t);
  const older=path.join(context.downloadsDir,`Umeko-0.2.0-${platformKey()}-123abcd.zip`);
  await fs.writeFile(older,'older package');
  const result=await cleanupStartup({...context,keepDownloadedArchives:true},{cutoff:Date.now()+1000,log:()=>{}});
  assert.deepEqual(result.failed,[]);
  await assert.rejects(fs.stat(backup),{code:'ENOENT'});
  await assert.rejects(fs.stat(job.cache),{code:'ENOENT'});
  assert.equal(await fs.readFile(job.archive,'utf8'),'downloaded package');
  assert.equal(await fs.readFile(older,'utf8'),'older package');
});

test('first successful start removes legacy orphans, staging and stale partials only',async t=>{
  const {job,context,backup}=await cleanupFixture(t);
  await fs.rm(job.cache,{recursive:true}); // Old installer already removed its receipt.
  const stage=path.join(context.installDir,'..','.umeko-stage-Ab1234');
  const stale=path.join(context.downloadsDir,'.umeko-downloads','b'.repeat(64));
  const active=path.join(context.downloadsDir,'.umeko-downloads','c'.repeat(64));
  const recent=path.join(context.downloadsDir,'.umeko-downloads','d'.repeat(64));
  for(const directory of [stage,stale,active,recent])await fs.mkdir(directory,{recursive:true});
  const cutoff=Date.now(), oldTime=new Date(cutoff-60000), recentTime=new Date(cutoff+60000);
  const partial=path.join(stale,'full.part'), lock=path.join(active,'lock.json');
  await fs.writeFile(partial,'old partial');
  await fs.utimes(partial,oldTime,oldTime);
  await fs.utimes(stale,oldTime,oldTime);
  await fs.writeFile(lock,JSON.stringify({pid:process.pid}));
  // Make this job stale too: only the live PID should protect it.
  await fs.utimes(lock,oldTime,oldTime);
  await fs.utimes(active,oldTime,oldTime);
  await fs.utimes(recent,recentTime,recentTime);
  const unrelated=path.join(context.downloadsDir,'my-document.zip');await fs.writeFile(unrelated,'user file');
  const logs=[];const result=await cleanupStartup(context,{cutoff,log:entry=>logs.push(entry)});
  assert.deepEqual(result.failed,[]);
  await assert.rejects(fs.stat(backup),{code:'ENOENT'});
  await assert.rejects(fs.stat(stage),{code:'ENOENT'});
  await assert.rejects(fs.stat(stale),{code:'ENOENT'});
  await fs.access(active);await fs.access(recent);await fs.access(unrelated);
  // An active download conservatively defers package deletion to the next start.
  await fs.access(job.archive);
  assert.equal(await fs.readFile(path.join(context.profileDir,'settings.json'),'utf8'),'user data');
});

test('cleanup refuses user-data overlap and receipts pointing outside updater folders',async t=>{
  const {job,jobFile,context,backup,base}=await cleanupFixture(t);
  const outside=path.join(base,'documents');await fs.mkdir(outside);await fs.writeFile(path.join(outside,'session.json'),'session');
  const result=await cleanupStartup({...context,profileDir:context.updatesDir},{log:()=>{}});
  assert.equal(result.failed.length,1);await fs.access(backup);
  await fs.writeFile(jobFile,JSON.stringify({...job,stage:outside}));
  await fs.writeFile(jobFile+'.result',JSON.stringify({backup:outside}));
  const guarded=await cleanupStartup(context,{cutoff:Date.now()+1,log:()=>{}});
  assert.ok(guarded.refused.includes(outside));
  assert.equal(await fs.readFile(path.join(outside,'session.json'),'utf8'),'session');
  await fs.access(jobFile); // Unsafe receipt remains available for diagnosis.
  await fs.access(job.executable);
});

test('directory aliases cannot redirect cleanup into another directory',async t=>{
  const {context,job,backup,base}=await cleanupFixture(t);
  const outside=path.join(base,'outside');await fs.mkdir(outside);await fs.writeFile(path.join(outside,'settings.json'),'keep');
  await fs.rm(backup,{recursive:true});
  await fs.symlink(outside,backup,process.platform==='win32'?'junction':'dir');
  await cleanupStartup(context,{log:()=>{}});
  assert.equal(await fs.readFile(path.join(outside,'settings.json'),'utf8'),'keep');
  await fs.access(job.executable);
});

test('a locked old program is logged, retained and retried on the next successful start',async t=>{
  const {context,backup,jobFile}=await cleanupFixture(t);
  const logs=[];
  const result=await cleanupStartup(context,{cutoff:Date.now()+1,log:entry=>logs.push(entry),remove:async file=>{
    if(file===backup)throw Object.assign(Error('file in use'),{code:'EBUSY'});
    await fs.rm(file,{recursive:true,force:true});
  }});
  assert.ok(result.failed.includes(backup));assert.ok(logs.some(entry=>entry.message==='file in use'));
  await fs.access(jobFile+'.result');await fs.access(backup);
  const retried=await cleanupStartup(context,{cutoff:Date.now()+1,log:()=>{}});
  assert.deepEqual(retried.failed,[]);await assert.rejects(fs.stat(backup),{code:'ENOENT'});
});

test('partially removed installer cache retains its receipt for the next start',async t=>{
  const {context,job,jobFile}=await cleanupFixture(t);
  const result=await cleanupStartup(context,{cutoff:Date.now()+1,log:()=>{},remove:async file=>{
    if(file===job.cache){await fs.rm(jobFile);throw Object.assign(Error('helper in use'),{code:'EBUSY'});}
    await fs.rm(file,{recursive:true,force:true});
  }});
  assert.ok(result.failed.includes(job.cache));
  assert.equal(JSON.parse(await fs.readFile(jobFile,'utf8')).installDir,job.installDir);
  await cleanupStartup(context,{cutoff:Date.now()+1,log:()=>{}});
  await assert.rejects(fs.stat(job.cache),{code:'ENOENT'});
});

test('packaged application data inside the install directory prevents replacement',async t=>{
  const {job,jobFile}=await fixture(t,zip(entries()));
  job.profileDir=path.join(job.installDir,'profile');
  await fs.mkdir(job.profileDir);
  await assert.rejects(prepare(job,jobFile),/用户数据/);
  assert.equal(await fs.readFile(job.executable,'utf8'),'old app');
});

async function cleanup113Fixture(t) {
  const base=await fs.mkdtemp(path.join(os.tmpdir(),'umeko-cleanup-test-'));
  t.after(()=>fs.rm(base,{recursive:true,force:true}));
  const installDir=path.join(base,'installed'), cache=path.join(base,'updates',randomUUID().replaceAll('-',''));
  const downloads=path.join(base,'Downloads','Umeko');
  const profileDir=path.join(base,'profile');
  for(const directory of [installDir,cache,downloads,profileDir])await fs.mkdir(directory,{recursive:true});
  await fs.writeFile(path.join(installDir,'build-info.json'),JSON.stringify(info));
  await fs.writeFile(path.join(installDir,exe),'new app');
  const archive=path.join(downloads,`UmekoCpp-${version}-${platformKey()}.zip`);
  await fs.writeFile(archive,'package');
  const backup=installDir+'.previous-'+randomUUID();
  await fs.cp(installDir,backup,{recursive:true});
  await fs.writeFile(path.join(backup,exe),'old app');
  const child=spawn(process.execPath,['-e','']);await once(child,'exit');
  const job={repo,version,cache,installDir,executable:path.join(installDir,exe),resourceRelative:'',archive,
    sha256:sha(Buffer.from('package')),parentPid:child.pid,profileDir};
  const jobFile=path.join(cache,'job.json');
  await fs.writeFile(jobFile,JSON.stringify(job));
  await fs.writeFile(jobFile+'.ready',JSON.stringify({pid:child.pid}));
  await fs.writeFile(jobFile+'.result',JSON.stringify({backup,installDir,version}));
  const run=async()=>{
    await fs.writeFile(jobFile+'.started',JSON.stringify({...job,updatesDir:path.dirname(cache),downloadsDir:downloads}));
    const worker=spawn(process.execPath,[fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url)),'cleanup',jobFile],{stdio:'pipe'});
    let output='';worker.stdout.on('data',data=>output+=data);worker.stderr.on('data',data=>output+=data);
    const [code]=await once(worker,'exit');assert.equal(code,0,output);
  };
  return {base,job,jobFile,backup,downloads,run};
}

test('successful update cleanup removes the old bundle and downloaded package',async t=>{
  const f=await cleanup113Fixture(t);
  await f.run();
  for(const item of [f.backup,f.job.archive,f.job.cache])assert.equal(await fs.stat(item).then(()=>true,()=>false),false,item);
  assert.equal(await fs.readFile(f.job.executable,'utf8'),'new app');
});

test('real package installation keeps rollback files until post-launch cleanup',async t=>{
  const f=await cleanup113Fixture(t), bytes=zip(entries());
  f.job.payloadRelative='UmekoCpp';f.job.sha256=sha(bytes);
  await fs.writeFile(f.job.archive,bytes);await fs.writeFile(f.jobFile,JSON.stringify(f.job));
  await fs.writeFile(f.jobFile+'.commit','{}');
  await install(f.job,f.jobFile);
  const result=JSON.parse(await fs.readFile(f.jobFile+'.result','utf8'));
  assert.ok((await fs.stat(result.backup)).isDirectory());assert.ok((await fs.stat(f.job.archive)).isFile());
  await f.run();
  for(const item of [result.backup,f.backup,f.job.archive,f.job.cache])assert.equal(await fs.stat(item).then(()=>true,()=>false),false,item);
  assert.equal(await fs.readFile(f.job.executable,'utf8'),'new app');
});

test('cleanup prunes historical packages only for the same edition and platform',async t=>{
  for (const repository of ['umeko-desktop','umeko-desktop-cpp']) {
    const f=await cleanup113Fixture(t);f.job.repo=repository;
    await fs.writeFile(f.jobFile,JSON.stringify(f.job));
    const name=(release,target=platformKey())=>repository==='umeko-desktop' ?
      `Umeko-${release}-${target}-abcdef0.zip` : `UmekoCpp-v${release}-${target}.zip`;
    const obsolete=[name('0.1.0'),name('0.2.0').replace('.zip','-2.zip'),name('0.2.0').replace('.zip','.tar-1.gz')];
    const keep=[name('0.4.0'),name('0.2.0',platformKey()==='linux-arm64'?'windows-x64':'linux-arm64'),
      'report.zip','UmekoCpp-v0.2.0-minimal-'+platformKey()+'.zip',
      repository==='umeko-desktop'?'UmekoCpp-v0.2.0-'+platformKey()+'.zip':'Umeko-0.2.0-'+platformKey()+'-abcdef0.zip'];
    for(const file of [...obsolete,...keep])await fs.writeFile(path.join(f.downloads,file),'old package');
    const older=f.job.installDir+'.previous-'+randomUUID(), newer=f.job.installDir+'.previous-'+randomUUID();
    for(const directory of [older,newer])await fs.cp(f.backup,directory,{recursive:true});
    await fs.writeFile(path.join(older,'build-info.json'),JSON.stringify({...info,version:'0.1.0'}));
    await fs.writeFile(path.join(newer,'build-info.json'),JSON.stringify({...info,version:'0.4.0'}));
    const unrelated=f.job.installDir+'.previous-not-an-update';await fs.mkdir(unrelated);
    await f.run();
    for(const file of obsolete)assert.equal(await fs.stat(path.join(f.downloads,file)).then(()=>true,()=>false),false,file);
    for(const file of keep)assert.equal(await fs.readFile(path.join(f.downloads,file),'utf8'),'old package',file);
    assert.equal(await fs.stat(older).then(()=>true,()=>false),false);
    assert.ok((await fs.stat(newer)).isDirectory());assert.ok((await fs.stat(unrelated)).isDirectory());
  }
});

test('failed, superseded, or concurrently installing updates do not trigger cleanup',async t=>{
  for(const situation of ['failed','superseded','locked']) {
    const f=await cleanup113Fixture(t);
    if(situation==='failed')await fs.rm(f.jobFile+'.result');
    if(situation==='superseded')await fs.writeFile(path.join(f.job.installDir,'build-info.json'),JSON.stringify({...info,version:'0.4.0'}));
    if(situation==='locked')await fs.mkdir(path.join(f.base,'.installed.update-lock'));
    await f.run();
    assert.equal(await fs.readFile(path.join(f.backup,exe),'utf8'),'old app');
    assert.equal(await fs.readFile(f.job.archive,'utf8'),'package');
    assert.ok((await fs.stat(f.job.cache)).isDirectory());
  }
});

test('cleanup keeps modified archives and never follows backup directory links',async t=>{
  const f=await cleanup113Fixture(t);
  await fs.writeFile(f.job.archive,'user replacement');
  const outside=path.join(f.base,'unrelated');await fs.cp(f.backup,outside,{recursive:true});
  const link=f.job.installDir+'.previous-'+randomUUID();
  await fs.symlink(outside,link,process.platform==='win32'?'junction':'dir');
  await f.run();
  assert.equal(await fs.readFile(f.job.archive,'utf8'),'user replacement');
  assert.equal(await fs.readFile(path.join(outside,exe),'utf8'),'old app');
  assert.ok((await fs.lstat(link)).isSymbolicLink());
});

test('cleanup removes abandoned partials but preserves recent pauses and active downloads',async t=>{
  const f=await cleanup113Fixture(t), root=path.join(f.downloads,'.umeko-downloads');
  const old=new Date(Date.now()-8*24*60*60*1000);
  const paths=[];
  for(const [index,kind] of ['abandoned','paused','active'].entries()) {
    const folder=path.join(root,String(index).repeat(64));paths.push(folder);
    await fs.mkdir(folder,{recursive:true});await fs.writeFile(path.join(folder,'full.part'),'partial');
    if(kind==='active')await fs.writeFile(path.join(folder,'lock.json'),JSON.stringify({pid:process.pid}));
    if(kind!=='paused')for(const file of [...(await fs.readdir(folder)).map(name=>path.join(folder,name)),folder])await fs.utimes(file,old,old);
  }
  await f.run();
  assert.equal(await fs.stat(paths[0]).then(()=>true,()=>false),false);
  for(const folder of paths.slice(1))assert.equal(await fs.readFile(path.join(folder,'full.part'),'utf8'),'partial');
});

test('cleanup bounds installer caches while retaining active jobs and recent failure logs',async t=>{
  const f=await cleanup113Fixture(t), root=path.dirname(f.job.cache), locations={};
  const old=new Date(Date.now()-8*24*60*60*1000);
  for(const kind of ['successful','abandoned','recent','active','other-install']) {
    const directory=path.join(root,randomUUID().replaceAll('-',''));locations[kind]=directory;
    await fs.mkdir(directory);await fs.writeFile(path.join(directory,'installer-runtime'),'copied app');
    const job={...f.job,cache:directory,version:'v0.2.0',...(kind==='other-install'?{installDir:path.join(f.base,'other')}:{})};
    const file=path.join(directory,'job.json');await fs.writeFile(file,JSON.stringify(job));
    if(kind==='successful')await fs.writeFile(file+'.result',JSON.stringify({installDir:job.installDir,version:job.version}));
    if(kind==='active')await fs.writeFile(file+'.ready',JSON.stringify({pid:process.pid}));
    if(['abandoned','active','other-install'].includes(kind))for(const file of [...(await fs.readdir(directory)).map(name=>path.join(directory,name)),directory])await fs.utimes(file,old,old);
  }
  await f.run();
  for(const kind of ['successful','abandoned'])assert.equal(await fs.stat(locations[kind]).then(()=>true,()=>false),false,kind);
  for(const kind of ['active','other-install'])assert.equal(await fs.readFile(path.join(locations[kind],'installer-runtime'),'utf8'),'copied app',kind);
  // A recent failure keeps its receipt for diagnosis; the copied application is reclaimed.
  await fs.access(path.join(locations.recent,'job.json'));
  assert.equal(await fs.stat(path.join(locations.recent,'installer-runtime')).then(()=>true,()=>false),false);
});

test('cleanup preserves a live installer even after replacement completed',async t=>{
  const f=await cleanup113Fixture(t);
  await fs.writeFile(f.jobFile+'.ready',JSON.stringify({pid:process.pid}));
  await f.run();
  assert.equal(await fs.readFile(path.join(f.backup,exe),'utf8'),'old app');
  await fs.access(f.jobFile);await fs.access(f.job.archive);
});

test('cleanup receipts cannot override newer or other-edition backup metadata',async t=>{
  for(const metadata of [{...info,version:'0.4.0'},{...info,edition:'minimal'}]) {
    const f=await cleanup113Fixture(t);
    await fs.writeFile(path.join(f.backup,'build-info.json'),JSON.stringify(metadata));
    await f.run();
    assert.equal(await fs.readFile(path.join(f.backup,exe),'utf8'),'old app');
    await fs.access(f.jobFile+'.result');
  }
});

test('recent partial-file writes survive cleanup even with an old cache directory',async t=>{
  const f=await cleanup113Fixture(t), directory=path.join(f.downloads,'.umeko-downloads','f'.repeat(64));
  await fs.mkdir(directory,{recursive:true});await fs.writeFile(path.join(directory,'full.part'),'recent progress');
  const old=new Date(Date.now()-8*24*60*60*1000);await fs.utimes(directory,old,old);
  await f.run();
  assert.equal(await fs.readFile(path.join(directory,'full.part'),'utf8'),'recent progress');
});

test('cleanup keeps another installation staging while its update lock is held',async t=>{
  const f=await cleanup113Fixture(t), stage=path.join(f.base,'.umeko-stage-Ab1234');
  await fs.mkdir(stage);await fs.writeFile(path.join(stage,'payload'),'installing another app');
  await fs.mkdir(path.join(f.base,'.another.update-lock'));
  await f.run();
  assert.equal(await fs.readFile(path.join(stage,'payload'),'utf8'),'installing another app');
});

test('cleanup canonicalizes receipt aliases and still protects modified packages',async t=>{
  const f=await cleanup113Fixture(t), alias=f.base+'-alias';
  await fs.symlink(f.base,alias,process.platform==='win32'?'junction':'dir');
  t.after(()=>fs.rm(alias,{force:true,recursive:process.platform==='win32'}));
  for(const key of ['installDir','cache','archive','executable','profileDir'])f.job[key]=path.join(alias,path.relative(f.base,f.job[key]));
  await fs.writeFile(f.jobFile,JSON.stringify(f.job));
  await fs.writeFile(f.job.archive,'user replacement');
  await f.run();
  assert.equal(await fs.readFile(f.job.archive,'utf8'),'user replacement');
  await assert.rejects(fs.stat(f.backup),{code:'ENOENT'});
  await assert.rejects(fs.stat(f.job.cache),{code:'ENOENT'});
});

test('cleanup retains recent or active temporary download jobs and reclaims abandoned ones',async t=>{
  const f=await cleanup113Fixture(t), temporary=path.join(f.base,'temp');
  f.job.tempDir=temporary;await fs.mkdir(temporary);
  const locations={};
  for(const [kind,suffix] of [['recent','11111111'],['abandoned','22222222'],['active','33333333']]) {
    const directory=path.join(temporary,'umeko-download-job-'+suffix);locations[kind]=directory;
    await fs.mkdir(directory);await fs.writeFile(path.join(directory,'job.json'),JSON.stringify({cache:f.downloads,...(kind==='active'?{parentPid:process.pid}:{})}));
    if(kind!=='recent') {
      const old=new Date(Date.now()-8*24*60*60*1000);
      for(const file of [path.join(directory,'job.json'),directory])await fs.utimes(file,old,old);
    }
  }
  await f.run();
  await fs.access(path.join(locations.recent,'job.json'));await fs.access(path.join(locations.active,'job.json'));
  await assert.rejects(fs.stat(locations.abandoned),{code:'ENOENT'});
});

const present=file=>fs.lstat(file).then(()=>true,()=>false);
const cleanupModule=new URL('../runtime/update-cleanup.mjs',import.meta.url);
const lockOf=install=>path.join(path.dirname(install),'.'+path.basename(install)+'.update-lock');
async function startupCleanup(context) {
  const contextFile=path.join(path.dirname(context.updatesDir),'cleanup-context.json');
  await fs.writeFile(contextFile,JSON.stringify(context));
  const worker=spawn(process.execPath,[fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url)),'cleanup-startup',contextFile],{windowsHide:true});
  let output='';worker.stderr.on('data',chunk=>output+=chunk);worker.stdout.on('data',chunk=>output+=chunk);
  const [code]=await once(worker,'exit');assert.equal(code,0,output);
  return output.split('\n').filter(Boolean).map(line=>JSON.parse(line));
}
// Another process holding the install lock the way the updater does: an owner
// file in the lock directory, kept open without sharing on Windows.
const holderScript=`const fs=require('fs'),path=require('path'),crypto=require('crypto'),os=require('os');
const [lock,role]=process.argv.slice(1);try{fs.mkdirSync(lock);}catch(e){if(e.code!=='EEXIST')throw e;}
const token=crypto.randomUUID(),file=path.join(lock,'owner.'+token+'.json');
const fd=fs.openSync(file,fs.constants.O_CREAT|fs.constants.O_EXCL|fs.constants.O_RDWR|(process.platform==='win32'?0x10000000:0),0o600);
fs.writeSync(fd,JSON.stringify({pid:process.pid,token,role,createdAt:Date.now(),bootTime:Date.now()-os.uptime()*1000}));
console.log('held');setInterval(()=>{},1000);`;
async function lockHolder(t, lock, role='cleanup') {
  const child=spawn(process.execPath,['-e',holderScript,lock,role],{windowsHide:true,stdio:['ignore','pipe','inherit']});
  t.after(()=>{if(child.exitCode===null && child.signalCode===null)child.kill();});
  await once(child.stdout,'data');
  return {child,async kill(){const exited=once(child,'exit');child.kill();await exited;}};
}
async function waitForChild(event, description) {
  let timer;
  const timeout=new Promise((_,reject)=>{
    timer=setTimeout(()=>reject(new Error('Timed out waiting for '+description)),10000);
  });
  try {return await Promise.race([event,timeout]);}
  finally {clearTimeout(timer);}
}

// A file another program keeps open without delete sharing, as a loaded DLL is.
async function busyFile(t, file, milliseconds) {
  const child=spawn(process.execPath,['-e',"const fs=require('fs');fs.openSync(process.argv[1],fs.constants.O_RDWR|0x10000000);console.log('held');setTimeout(()=>{},+process.argv[2]);",file,String(milliseconds)],{windowsHide:true,stdio:['ignore','pipe','inherit']});
  const released=once(child,'close');
  t.after(()=>{if(child.exitCode===null && child.signalCode===null)child.kill();});
  const [ready]=await waitForChild(Promise.race([once(child.stdout,'data'),released]),'file holder readiness');
  assert.equal(ready?.toString().trim(),'held');
  return {holder:child,released};
}

test('an update lock left by a killed holder is reclaimed by startup cleanup and by the installer',async t=>{
  const {job,backup,context}=await cleanupFixture(t);
  await (await lockHolder(t,lockOf(job.installDir))).kill();
  const report=await cleanupStartup(context,{log:()=>{}});
  assert.deepEqual(report.failed,[]);
  for(const item of [backup,job.cache,lockOf(job.installDir)])assert.equal(await present(item),false,item);
  const f=await fixture(t,zip(entries()));
  await (await lockHolder(t,lockOf(f.job.installDir),'install')).kill();
  await install(f.job,f.jobFile);
  assert.equal(await fs.readFile(f.job.executable,'utf8'),'new app');
  assert.equal(await present(lockOf(f.job.installDir)),false);
});

test('a live update lock owner is respected by startup cleanup',async t=>{
  const {job,backup,context}=await cleanupFixture(t);
  const holder=await lockHolder(t,lockOf(job.installDir));
  await cleanupStartup(context,{log:()=>{}});
  assert.equal(await fs.readFile(path.join(backup,exe),'utf8'),'rollback');
  assert.equal((await fs.readdir(lockOf(job.installDir))).length,1);
  await holder.kill();
});

test('an update lock without an owner is respected for 15 minutes, then reclaimed',async t=>{
  for(const age of [14,16]) {
    const {job,backup,context}=await cleanupFixture(t), lock=lockOf(job.installDir);
    await fs.mkdir(lock);
    const then=new Date(Date.now()-age*60*1000);await fs.utimes(lock,then,then);
    await cleanupStartup(context,{log:()=>{}});
    assert.equal(await present(backup),age<15,`${age} minutes`);
    assert.equal(await present(lock),age<15,`${age} minutes`);
  }
});

test('processes reclaiming the same stale update lock leave exactly one holder',async t=>{
  const script=`const {acquireUpdateLock}=await import(process.argv[1]);
const result=await acquireUpdateLock(process.argv[2],'test');console.log(result.held?'held':'busy');
if(result.held){await new Promise(resolve=>setTimeout(resolve,4000));await result.held.release();}`;
  for(const stale of ['dead owner','empty for 16 minutes']) {
    const base=await fs.mkdtemp(path.join(os.tmpdir(),'umeko-lock-test-'));t.after(()=>fs.rm(base,{recursive:true,force:true}));
    const lock=path.join(base,'.Umeko.update-lock');
    if(stale==='dead owner')await (await lockHolder(t,lock)).kill();
    else {await fs.mkdir(lock);const then=new Date(Date.now()-16*60*1000);await fs.utimes(lock,then,then);}
    const runs=Array.from({length:8},()=>{
      const child=spawn(process.execPath,['--input-type=module','-e',script,cleanupModule.href,lock],{windowsHide:true});
      let output='';child.stdout.on('data',chunk=>output+=chunk);child.stderr.on('data',chunk=>output+=chunk);
      return once(child,'exit').then(([code])=>{assert.equal(code,0,output);return output.trim();});
    });
    const results=await Promise.all(runs);
    assert.equal(results.filter(result=>result==='held').length,1,`${stale}: ${results.join(',')}`);
    assert.equal(await present(lock),false,stale);
  }
});

const pending = () => {
  let resolve;
  const promise=new Promise(done=>{resolve=done;});
  return {promise,resolve};
};
const lockOwnerPath = (lock, n) => path.join(lock,'owner.00000000-0000-0000-0000-'+String(n).padStart(12,'0')+'.json');

async function expiredUpdateLock(t, count=0) {
  const base=await fs.mkdtemp(path.join(os.tmpdir(),'umeko-lock-reclaim-'));
  t.after(()=>fs.rm(base,{recursive:true,force:true}));
  const lock=lockOf(path.join(base,'Umeko'));
  await fs.mkdir(lock);
  for(let n=1;n<=count;n++)await fs.writeFile(lockOwnerPath(lock,n),JSON.stringify({pid:0,createdAt:0}));
  const old=new Date(Date.now()-16*60*1000);
  await fs.utimes(lock,old,old);
  return {base,lock,old};
}

// Park the old implementation at filesystem operations where it could remove
// the directory twice. With a guard and in-place takeover, the first writer
// waits for the losing attempt and then publishes its owner.
async function racingReclaimers(t, scenario) {
  const count=scenario==='empty'?0:scenario==='stale stat'?1:3;
  const {base,lock}=await expiredUpdateLock(t,count);
  const leadReady=pending(), followerReady=pending(), leadCreated=pending(), followerCreated=pending();
  const bothReading=pending(), bothRead=pending();
  let followerRemoves=false, reading=0, read=0;
  function contender(first) {
    let wroteOwner=false, snapshotted=false, removedDeadOwner=false;
    return {...fs,
      async mkdir(file,...args) {
        await fs.mkdir(file,...args);
        if(file===lock)(first?leadCreated:followerCreated).resolve();
      },
      async lstat(file,...args) {
        const result=await fs.lstat(file,...args);
        if(first && file===lock && scenario==='stale stat' && !snapshotted) {
          snapshotted=true;
          leadReady.resolve();
          await followerReady.promise;
        }
        return result;
      },
      async unlink(file,...args) {
        await fs.unlink(file,...args);
        if(first && scenario==='several owners' && !wroteOwner && !removedDeadOwner && path.dirname(file)===lock) {
          removedDeadOwner=true;
          leadReady.resolve();
          await followerReady.promise;
        }
      },
      async rmdir(file,...args) {
        // Releases run after both calls return. Only takeover can get here
        // before that point in the original implementation.
        if(file===lock && !wroteOwner) {
          if(first) {
            leadReady.resolve();
            await followerReady.promise;
          } else {
            followerRemoves=true;
            followerReady.resolve();
            await leadCreated.promise;
          }
        }
        return fs.rmdir(file,...args);
      },
      async open(file,flags,...args) {
        if(path.dirname(file)===lock && (flags & constants.O_CREAT)) {
          if(first) {
            leadReady.resolve();
            await followerReady.promise;
            if(followerRemoves)await followerCreated.promise;
          }
          wroteOwner=true;
        }
        return fs.open(file,flags,...args);
      },
      async readdir(file,...args) {
        if(!wroteOwner || !followerRemoves || file!==lock)return fs.readdir(file,...args);
        if(++reading===2)bothReading.resolve();
        await bothReading.promise;
        const names=await fs.readdir(file,...args);
        if(++read===2)bothRead.resolve();
        await bothRead.promise;
        return names;
      }
    };
  }

  const lead=acquireUpdateLock(lock,'lead',{fs:contender(true)});
  await leadReady.promise;
  const follower=acquireUpdateLock(lock,'follower',{fs:contender(false)}).finally(()=>followerReady.resolve());
  const results=await Promise.all([lead,follower]);
  const holders=results.flatMap(result=>result.held?[result.held]:[]);
  for(const holder of holders)await holder.release();
  assert.deepEqual({holders:holders.length,leftovers:await fs.readdir(base)},{holders:1,leftovers:[]});
}

test('two reclaimers of an expired empty update lock leave one holder',{timeout:10000},async t=>{
  await racingReclaimers(t,'empty');
});

test('a stale update lock stat cannot race removal of its last dead owner',{timeout:10000},async t=>{
  await racingReclaimers(t,'stale stat');
});

test('reclaimers of several dead update lock owners leave one holder',{timeout:10000},async t=>{
  await racingReclaimers(t,'several owners');
});

test('an update lock can be acquired after more than four disappearing observations',async t=>{
  const {base,lock,old}=await expiredUpdateLock(t);
  let remaining=5;
  const io={...fs,async lstat(file,...args) {
    if(file!==lock || !remaining)return fs.lstat(file,...args);
    remaining--;
    await fs.rmdir(file);
    try{return await fs.lstat(file,...args);}
    finally{await fs.mkdir(file);await fs.utimes(file,old,old);}
  }};
  const {held}=await acquireUpdateLock(lock,'test',{fs:io});
  if(held)await held.release();
  assert.deepEqual({holders:Number(!!held),leftovers:await fs.readdir(base)},{holders:1,leftovers:[]});
});

test('releasing an old update lock refreshes the ownerless grace before a takeover',async t=>{
  const {lock}=await expiredUpdateLock(t,1);
  let removed=false;
  const io={...fs,async lstat(file,...args) {
    const before=await fs.lstat(file,...args);
    if(file===lock && !removed){removed=true;await fs.unlink(lockOwnerPath(lock,1));}
    return before;
  }};
  const {held,busy}=await acquireUpdateLock(lock,'test',{fs:io});
  if(held)await held.release();
  assert.equal(busy,'ownerless');
  assert.deepEqual(await fs.readdir(lock),[]);
});

test('failure to publish a reclaimed update lock owner removes the empty directory',async t=>{
  const {base,lock}=await expiredUpdateLock(t);
  const io={...fs,async open(file,...args) {
    const handle=await fs.open(file,...args);
    if(path.dirname(file)===lock)return {
      close:()=>handle.close(),
      writeFile:async()=>{throw Object.assign(Error('owner write failed'),{code:'ENOSPC'});}
    };
    return handle;
  }};
  await assert.rejects(acquireUpdateLock(lock,'test',{fs:io}),{code:'ENOSPC'});
  assert.deepEqual(await fs.readdir(base),[]);
});

test('an update lock guard is released when its process exits without cleanup',{timeout:10000},async t=>{
  const {base,lock}=await expiredUpdateLock(t);
  const script=`const {acquireUpdateLock}=await import(process.argv[1]);
const {held}=await acquireUpdateLock(process.argv[2],'test');
if(!held)throw Error('lock unavailable');
console.log('held');setInterval(()=>{},1000);`;
  const child=spawn(process.execPath,['--input-type=module','-e',script,cleanupModule.href,lock],
    {windowsHide:true,stdio:['ignore','pipe','inherit']});
  t.after(()=>{if(child.exitCode===null && child.signalCode===null)child.kill();});
  await Promise.race([once(child.stdout,'data'),once(child,'exit').then(()=>{throw Error('holder exited');})]);
  assert.equal((await acquireUpdateLock(lock,'test')).busy,'owner');
  const exited=once(child,'exit');child.kill();await exited;
  const {held}=await acquireUpdateLock(lock,'test');
  assert.ok(held);
  await held.release();
  assert.deepEqual(await fs.readdir(base),[]);
});

const lockFsError = code=>Object.assign(Error(code),{code});

test('a leftover update lock guard is reclaimed',{skip:process.platform==='linux'},async t=>{
  const {base,lock}=await expiredUpdateLock(t);
  const guard=lock+'.guard';
  await fs.writeFile(guard,'leftover');
  const {held}=await acquireUpdateLock(lock,'test');
  assert.ok(held);
  await held.release();
  assert.deepEqual(await fs.readdir(base),[]);
  if(process.platform==='darwin') {
    const {held:next}=await acquireUpdateLock(lock,'test');
    assert.ok(next);
    await fs.unlink(guard);
    await next.release();
    assert.deepEqual(await fs.readdir(base),[]);
  }
});

test('a delete-pending update guard that still exists is busy',{skip:process.platform!=='win32'},async t=>{
  const {lock}=await expiredUpdateLock(t), guard=lock+'.guard';
  await fs.writeFile(guard,'pending');
  const io={...fs,async open(file,...args) {
    if(file===guard)throw lockFsError('EPERM');
    return fs.open(file,...args);
  }};
  assert.deepEqual(await acquireUpdateLock(lock,'test',{fs:io}),{busy:'owner'});
});

test('an update guard that vanished after access denial is reopened',{skip:process.platform!=='win32'},async t=>{
  const {base,lock}=await expiredUpdateLock(t), guard=lock+'.guard';
  let opens=0;
  const io={...fs,async open(file,...args) {
    if(file===guard && ++opens===1)throw lockFsError('EACCES');
    return fs.open(file,...args);
  }};
  const {held}=await acquireUpdateLock(lock,'test',{fs:io});
  assert.ok(held);
  await held.release();
  assert.equal(opens,2);
  assert.deepEqual(await fs.readdir(base),[]);
});

test('persistent update guard access denial is reported',{skip:process.platform!=='win32'},async t=>{
  const {lock}=await expiredUpdateLock(t), guard=lock+'.guard';
  let opens=0;
  const io={...fs,async open(file,...args) {
    if(file===guard){opens++;throw lockFsError('EACCES');}
    return fs.open(file,...args);
  }};
  await assert.rejects(acquireUpdateLock(lock,'test',{fs:io}),{code:'EACCES'});
  assert.equal(opens,2);
});

test('continuous update lock changes yield the guard and honor the wait budget',{timeout:5000},async t=>{
  const {lock}=await expiredUpdateLock(t);
  let reads=0;
  const io={...fs,async lstat(file,...args) {
    const stat=await fs.lstat(file,...args);
    if(file!==lock)return stat;
    if(++reads>160)throw Error('update lock never yielded');
    return {dev:stat.dev,ino:stat.ino,birthtimeNs:stat.birthtimeNs,isDirectory:()=>true,
      mtimeMs:stat.mtimeMs,mtimeNs:stat.mtimeNs+BigInt(reads)};
  }};
  let started=performance.now();
  assert.deepEqual(await acquireUpdateLock(lock,'test',{fs:io}),{busy:'owner'});
  assert.ok(performance.now()-started<600);
  assert.ok(reads>10 && reads<=32,String(reads));

  const script=`const {acquireUpdateLock}=await import(process.argv[1]);
const {held}=await acquireUpdateLock(process.argv[2],'next',{wait:700});
if(!held)throw Error('guard was not yielded');
console.log('held');
await new Promise(resolve=>process.stdin.once('data',resolve));
process.stdin.pause();
await held.release();`;
  let waits=0, child, childHeld, exited, heldBetweenAttempts=false;
  t.after(()=>{if(child?.exitCode===null && child.signalCode===null)child.kill();});
  started=performance.now();
  const result=await acquireUpdateLock(lock,'test',{wait:1000,fs:io,onWait:reason=>{
    assert.equal(reason,'owner');
    waits++;
    child=spawn(process.execPath,['--input-type=module','-e',script,cleanupModule.href,lock],{windowsHide:true});
    exited=once(child,'exit');
    childHeld=Promise.race([once(child.stdout,'data').then(([chunk])=>{
      const state=chunk.toString().trim();
      heldBetweenAttempts=state==='held';
      return state;
    }),
      exited.then(([code])=>`exit ${code}`)]);
  }});
  const elapsed=performance.now()-started;
  assert.deepEqual(result,{busy:'owner'});
  assert.equal(waits,1);
  assert.ok(elapsed>=990 && elapsed<1550,String(elapsed));
  assert.ok(heldBetweenAttempts);
  assert.equal(await childHeld,'held');
  child.stdin.end('release');
  assert.equal((await exited)[0],0);

  if(process.platform==='darwin') {
    let guardReads=0;
    const mismatchedGuard={...fs,async lstat(file,...args) {
      const stat=await fs.lstat(file,...args);
      if(file!==lock+'.guard')return stat;
      if(++guardReads>20)throw Error('macOS update guard never yielded');
      return {dev:stat.dev,ino:stat.ino+1n};
    }};
    assert.deepEqual(await acquireUpdateLock(lock,'test',{fs:mismatchedGuard}),{busy:'owner'});
    assert.ok(guardReads>5 && guardReads<=16,String(guardReads));
    const {held}=await acquireUpdateLock(lock,'test');
    assert.ok(held);
    await held.release();
  }
});

test('install owns the same lock from parent wait through relaunch',async t=>{
  const f=await fixture(t,zip(entries())), lock=lockOf(f.job.installDir);
  let owner;
  const guard={
    async wait() {
      owner=await fs.readdir(lock);
      assert.equal(owner.length,1);
      assert.ok((await acquireUpdateLock(lock,'cleanup')).busy);
      return true;
    },
    async close() {assert.deepEqual(await fs.readdir(lock),owner);}
  };
  await install(f.job,f.jobFile,{guard,async onComplete(){
    assert.equal(await fs.readFile(f.job.executable,'utf8'),'new app');
    assert.deepEqual(await fs.readdir(lock),owner);
    assert.ok((await acquireUpdateLock(lock,'cleanup')).busy);
  }});
  assert.equal(await present(lock),false);
});

test('an installer that cannot get the lock explains it and leaves the installation unchanged',async t=>{
  for(const language of ['zh','en']) {
    const f=await fixture(t,zip(entries())), holder=await lockHolder(t,lockOf(f.job.installDir));
    f.job.language=language;
    const message=language==='en' ? 'Another Umeko update or cleanup is using the installation folder. The current version was not changed. Try again in a minute.' :
      '另一个 Umeko 更新或清理任务正在使用安装目录，现有版本未修改。请稍等一分钟后重试。';
    const started=Date.now();
    const guard={async wait(){assert.fail('must not wait for the parent with a busy lock');}, close(){}};
    await assert.rejects(install(f.job,f.jobFile,{guard}),error=>error.message===message);
    assert.ok(Date.now()-started<1000);
    assert.equal(await fs.readFile(f.job.executable,'utf8'),'old app');
    assert.equal((await fs.readdir(lockOf(f.job.installDir))).length,1);
    await holder.kill();
  }
});

test('one backup that stays busy does not stop the startup cleanup from removing the others',async t=>{
  const {job,backup,context}=await cleanupFixture(t), started=Date.now();
  const briefly=job.installDir+'.previous-'+randomUUID(), free=job.installDir+'.previous-'+randomUUID();
  for(const copy of [briefly,free])await fs.cp(backup,copy,{recursive:true});
  // One backup never becomes free; another is released after one second.
  const rm=async(file,options)=>{
    if(file===backup || file===briefly && Date.now()-started<1000)throw Object.assign(Error('file in use'),{code:'EBUSY'});
    return fs.rm(file,options);
  };
  const report=await cleanupStartup(context,{log:()=>{},rm,retryBudget:2000});
  const elapsed=Date.now()-started;
  assert.deepEqual(report.failed,[backup]);
  for(const item of [briefly,free])assert.equal(await present(item),false,item);
  assert.ok(await present(backup));
  assert.ok(elapsed>=1000 && elapsed<4000,String(elapsed));
  assert.equal(await present(lockOf(job.installDir)),false);
});

test('a backup whose deletion stopped at a busy file is finished on the next start',async t=>{
  const {job,jobFile,backup,context}=await cleanupFixture(t);
  const busy=path.join(backup,'runtime','locked.dll');
  await fs.mkdir(path.dirname(busy));await fs.writeFile(busy,'loaded');
  const marker=path.join(path.dirname(backup),'.'+path.basename(backup)+'.deleting');
  const first=await cleanupStartup(context,{cutoff:Date.now()+1,log:()=>{},remove:async file=>{
    if(file!==backup)return fs.rm(file,{recursive:true,force:true});
    // Recursive deletion removed the metadata before it reached the busy file.
    await fs.rm(path.join(backup,'build-info.json'));await fs.rm(path.join(backup,exe));
    throw Object.assign(Error('file in use'),{code:'EBUSY'});
  }});
  assert.ok(first.failed.includes(backup));
  assert.equal(await present(path.join(backup,'build-info.json')),false);
  assert.ok(await present(marker));await fs.access(jobFile+'.result');
  const second=await cleanupStartup(context,{cutoff:Date.now()+1,log:()=>{}});
  assert.deepEqual(second.failed,[]);
  for(const item of [backup,marker,job.cache])assert.equal(await present(item),false,item);
  assert.equal(await fs.readFile(job.executable,'utf8'),'current');
  assert.equal(await fs.readFile(path.join(job.profileDir,'settings.json'),'utf8'),'user data');
});

test('a deletion marker whose backup is already gone is removed',async t=>{
  const {job,context}=await cleanupFixture(t);
  const orphan=path.join(path.dirname(job.installDir),'.'+path.basename(job.installDir)+'.previous-'+randomUUID()+'.deleting');
  const unrelated=path.join(path.dirname(job.installDir),'.Other.previous-'+randomUUID()+'.deleting');
  for(const file of [orphan,unrelated])await fs.writeFile(file,'');
  await cleanupStartup(context,{log:()=>{}});
  assert.equal(await present(orphan),false);
  assert.ok(await present(unrelated));
});

test('a failed installer job keeps its receipt and log but not its copied application',async t=>{
  const f=await cleanup113Fixture(t), root=path.dirname(f.job.cache), locations={};
  // The newer package stays for a retry of the failed update.
  const newer=path.join(f.downloads,`UmekoCpp-v0.4.0-${platformKey()}.zip`);await fs.writeFile(newer,'newer package');
  for(const kind of ['failed','running']) {
    const directory=path.join(root,randomUUID().replaceAll('-',''));locations[kind]=directory;
    const runtime=path.join(directory,'installer-runtime','_internal');
    await fs.mkdir(runtime,{recursive:true});await fs.writeFile(path.join(runtime,'python312.dll'),'copied app');
    const job={...f.job,cache:directory,version:'v0.4.0',archive:newer};
    await fs.writeFile(path.join(directory,'job.json'),JSON.stringify(job));
    await fs.writeFile(path.join(directory,'job.json.log'),'{"state":"error"}\n');
    if(kind==='running')await fs.writeFile(path.join(directory,'job.json.ready'),JSON.stringify({pid:process.pid}));
  }
  await fs.writeFile(path.join(f.job.profileDir,'sessions.json'),'user data');
  await f.run();
  assert.equal(await present(path.join(locations.failed,'installer-runtime')),false);
  for(const name of ['job.json','job.json.log'])await fs.access(path.join(locations.failed,name));
  assert.equal(await fs.readFile(newer,'utf8'),'newer package');
  assert.equal(await fs.readFile(path.join(locations.running,'installer-runtime','_internal','python312.dll'),'utf8'),'copied app');
  assert.equal(await fs.readFile(f.job.executable,'utf8'),'new app');
  assert.equal(await fs.readFile(path.join(f.job.profileDir,'sessions.json'),'utf8'),'user data');
});

test('a failed installer job of another edition keeps its copied application',async t=>{
  const f=await cleanup113Fixture(t), directory=path.join(path.dirname(f.job.cache),randomUUID().replaceAll('-',''));
  await fs.mkdir(path.join(directory,'installer-runtime'),{recursive:true});
  await fs.writeFile(path.join(directory,'installer-runtime','app'),'copied app');
  await fs.writeFile(path.join(directory,'job.json'),JSON.stringify({...f.job,cache:directory,version:'v0.3.0-minimal',edition:'minimal'}));
  await f.run();
  assert.equal(await fs.readFile(path.join(directory,'installer-runtime','app'),'utf8'),'copied app');
});

test('startup cleanup keeps a failed job from another repository when none is specified',async t=>{
  const {job,context}=await cleanupFixture(t);
  const directory=path.join(context.updatesDir,randomUUID().replaceAll('-',''));
  const runtime=path.join(directory,'installer-runtime');
  await fs.mkdir(runtime,{recursive:true});
  await fs.writeFile(path.join(runtime,'app'),'copied app');
  await fs.writeFile(path.join(directory,'job.json'),JSON.stringify({...job,cache:directory,repo}));
  await cleanupStartup(context,{log:()=>{}});
  assert.equal(await fs.readFile(path.join(runtime,'app'),'utf8'),'copied app');
});

test('cleanup does not follow directory links at runtime copies or deletion markers',async t=>{
  const f=await cleanup113Fixture(t), outside=path.join(f.base,'outside');
  await fs.mkdir(outside);await fs.writeFile(path.join(outside,'settings.json'),'keep');
  const directory=path.join(path.dirname(f.job.cache),randomUUID().replaceAll('-',''));
  await fs.mkdir(directory);await fs.writeFile(path.join(directory,'job.json'),JSON.stringify({...f.job,cache:directory}));
  const link=process.platform==='win32'?'junction':'dir';
  await fs.symlink(outside,path.join(directory,'installer-runtime'),link);
  // A marked backup that is itself a link, and a marker name that is a link.
  const marked=f.job.installDir+'.previous-'+randomUUID();
  await fs.symlink(outside,marked,link);
  await fs.writeFile(path.join(f.base,'.'+path.basename(marked)+'.deleting'),'');
  await fs.symlink(outside,path.join(f.base,'.'+path.basename(f.backup)+'.deleting'),link);
  await f.run();
  assert.equal(await fs.readFile(path.join(outside,'settings.json'),'utf8'),'keep');
  assert.ok((await fs.lstat(path.join(directory,'installer-runtime'))).isSymbolicLink());
  assert.ok((await fs.lstat(marked)).isSymbolicLink());
  assert.equal(await fs.readFile(path.join(f.backup,exe),'utf8'),'old app');
});

test('a failed install of the version now running no longer keeps its package',async t=>{
  const f=await cleanup113Fixture(t), directory=path.join(path.dirname(f.job.cache),randomUUID().replaceAll('-',''));
  await fs.mkdir(path.join(directory,'installer-runtime'),{recursive:true});
  // The same package failed once before the successful installation.
  await fs.writeFile(path.join(directory,'job.json'),JSON.stringify({...f.job,cache:directory}));
  await f.run();
  for(const item of [f.job.archive,f.backup,f.job.cache,path.join(directory,'installer-runtime')])assert.equal(await present(item),false,item);
  await fs.access(path.join(directory,'job.json'));
  assert.equal(await fs.readFile(f.job.executable,'utf8'),'new app');
});

test('a failed install still removes installer-runtime while keeping archives when keepDownloadedArchives is set',async t=>{
  const {job,context,backup}=await cleanupFixture(t);
  const directory=path.join(context.updatesDir,randomUUID().replaceAll('-',''));
  const runtime=path.join(directory,'installer-runtime');
  await fs.mkdir(runtime,{recursive:true});
  await fs.writeFile(path.join(runtime,'app'),'copied app');
  await fs.writeFile(path.join(directory,'job.json'),JSON.stringify({...job,cache:directory}));
  await fs.writeFile(path.join(directory,'job.json.log'),'failed log');
  const older=path.join(context.downloadsDir,`Umeko-0.2.0-${platformKey()}-123abcd.zip`);
  await fs.writeFile(older,'older package');
  const past=new Date(Date.now()-60_000);
  await fs.utimes(older,past,past);
  await fs.utimes(job.archive,past,past);
  const result=await cleanupStartup({...context,keepDownloadedArchives:true},{log:()=>{}});
  assert.deepEqual(result.failed,[]);
  for(const item of [backup,job.cache,runtime])assert.equal(await present(item),false,item);
  for(const name of ['job.json','job.json.log'])await fs.access(path.join(directory,name));
  assert.equal(await fs.readFile(job.archive,'utf8'),'downloaded package');
  assert.equal(await fs.readFile(older,'utf8'),'older package');
});

test('a busy file is retried by whole removals, so the wait does not grow with folder depth',async()=>{
  const {removeTree}=await import(cleanupModule.href);
  const calls=[], waits=[];
  const busy=async(file,options)=>{calls.push(options);throw Object.assign(Error('busy'),{code:'EBUSY'});};
  await assert.rejects(removeTree('backup',busy,async milliseconds=>{waits.push(milliseconds);}),{code:'EBUSY'});
  // fs.rm would repeat maxRetries at each directory level of the tree.
  assert.deepEqual(calls,Array(11).fill({recursive:true,force:true}));
  assert.equal(waits.reduce((a,b)=>a+b,0),16500);
  const other=[];
  await assert.rejects(removeTree('backup',async()=>{other.push(1);throw Object.assign(Error('gone'),{code:'EINVAL'});},async()=>{}),{code:'EINVAL'});
  assert.equal(other.length,1);
});

test('Windows startup cleanup waits out a briefly busy backup file and removes the backup', {skip:process.platform!=='win32'}, async t=>{
  const {job,backup,context}=await cleanupFixture(t);
  const file=path.join(backup,'runtime','python312.dll');await fs.mkdir(path.dirname(file));await fs.writeFile(file,'loaded');
  const {released}=await busyFile(t,file,2500), started=Date.now();
  const lines=await startupCleanup(context);
  await waitForChild(released,'file holder close');
  assert.ok(Date.now()-started<20000,String(Date.now()-started));
  assert.ok(lines.some(line=>line.kind==='removed' && line.path===backup),JSON.stringify(lines));
  for(const item of [backup,job.cache,lockOf(job.installDir)])assert.equal(await present(item),false,item);
});

test('Windows startup cleanup killed while it retries a busy file does not block the next start', {skip:process.platform!=='win32'}, async t=>{
  const {job,backup,context}=await cleanupFixture(t), lock=lockOf(job.installDir);
  const file=path.join(backup,'runtime','python312.dll');await fs.mkdir(path.dirname(file));await fs.writeFile(file,'loaded');
  const {holder,released}=await busyFile(t,file,60000);
  const contextFile=path.join(path.dirname(context.updatesDir),'cleanup-context.json');
  await fs.writeFile(contextFile,JSON.stringify(context));
  // Observe real failed unlinks without changing the result or the retry delay.
  // One attempt can unlink twice (chmod fallback), so the third failure proves
  // that the worker actually entered the retry loop with the DLL still held.
  const observer=`import fs from 'node:fs/promises';
    const unlink=fs.unlink;
    let failures=0;
    fs.unlink=async target=>{
      try {return await unlink(target);}
      catch(error) {
        if(target===process.env.BUSY_DLL && ['EBUSY','EPERM','EACCES'].includes(error.code)
            && ++failures===3)process.send('retrying');
        throw error;
      }
    };`;
  const worker=spawn(process.execPath,['--import','data:text/javascript,'+encodeURIComponent(observer),
    fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url)),'cleanup-startup',contextFile],
    {windowsHide:true,env:{...process.env,BUSY_DLL:file},stdio:['ignore','pipe','pipe','ipc']});
  const closed=once(worker,'close');
  t.after(()=>{if(worker.exitCode===null && worker.signalCode===null)worker.kill();});
  const [phase]=await Promise.race([once(worker,'message',{signal:AbortSignal.timeout(10000)}),closed]);
  assert.equal(phase,'retrying');
  assert.ok((await fs.readdir(lock)).some(name=>name.startsWith('owner.')));
  worker.kill();await waitForChild(closed,'cleanup worker close');
  assert.ok(await present(lock));
  holder.kill();await waitForChild(released,'file holder close');
  const lines=await startupCleanup(context);
  assert.ok(lines.some(line=>line.kind==='reclaimed'),JSON.stringify(lines));
  for(const item of [backup,job.cache,lock])assert.equal(await present(item),false,item);
});

test('prepare and install default autoLaunch to true and preserve explicit false',async t=>{
  for (const explicit of [undefined, true, false]) {
    const {job,jobFile}=await fixture(t,zip(entries()));
    await fs.writeFile(path.join(job.installDir,'build-info.json'),JSON.stringify(info));
    if (explicit !== undefined) job.autoLaunch = explicit;
    await prepare(job,jobFile);
    const prepared=JSON.parse(await fs.readFile(jobFile,'utf8'));
    const expected = explicit !== false;
    assert.equal(prepared.autoLaunch, expected);
    // Remove dummy non-executable helperExe so Windows uses the Python process helper.
    delete prepared.helperExe;
    await fs.writeFile(jobFile,JSON.stringify(prepared));
    const worker=spawn(process.execPath,[fileURLToPath(new URL('../runtime/update-engine.mjs',import.meta.url)),'install',jobFile],{windowsHide:true,stdio:['ignore','pipe','pipe']});
    let stdout=''; worker.stdout.on('data',chunk=>stdout+=chunk);
    const [code]=await once(worker,'exit');
    assert.equal(code,0,stdout);
    const events=stdout.trim().split('\n').map(line=>JSON.parse(line));
    const final=events.at(-1);
    assert.equal(final.state,'complete');
    assert.equal(final.autoLaunch,expected);
  }
});

test('desktop startup deletes downloaded archives when keepDownloadedArchives is false',async t=>{
  const {job,context,backup}=await cleanupFixture(t);
  const older=path.join(context.downloadsDir,`Umeko-0.2.0-${platformKey()}-123abcd.zip`);
  const newer=path.join(context.downloadsDir,`Umeko-0.4.0-${platformKey()}-123abcd.zip`);
  const unrelated=path.join(context.downloadsDir,'notes.zip');
  for(const file of [older,newer,unrelated])await fs.writeFile(file,'fixture');
  const result=await cleanupStartup({...context,keepDownloadedArchives:false},{cutoff:Date.now()+1000,log:()=>{}});
  assert.deepEqual(result.failed,[]);
  assert.equal(await present(backup),false);
  assert.equal(await present(job.cache),false);
  assert.equal(await present(job.archive),false);
  assert.equal(await present(older),false);
  assert.equal(await fs.readFile(newer,'utf8'),'fixture');
  assert.equal(await fs.readFile(unrelated,'utf8'),'fixture');
});
