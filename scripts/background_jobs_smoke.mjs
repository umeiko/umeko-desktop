// Run against the frozen package, outside its source runtime dependency tree.
import assert from 'node:assert/strict';
import {mkdir,mkdtemp,rm} from 'node:fs/promises';
import {join,resolve} from 'node:path';
import {tmpdir} from 'node:os';
import {pathToFileURL} from 'node:url';
import {setTimeout as delay} from 'node:timers/promises';

const runtime=resolve(process.argv[2]);
const temporary=await mkdtemp(join(tmpdir(),'umeko-packaged-background-'));
process.env.PI_CODING_AGENT_DIR=join(temporary,'agent');
const host = process.platform === 'win32' ? resolve(process.argv[3]) : undefined;
let jobs, sandboxJobs, closeCommandHost;
try {
  const load=name=>import(pathToFileURL(join(runtime,name)).href);
  const {createJobManager}=await load('background-jobs.mjs');
  ({closeCommandHost}=await load('command-process.mjs'));
  const {createToolPermissionExtension}=await load('tool-permissions.mjs');
  const {blockedProcessCommand}=await load('process-guard.mjs');
  assert.ok(blockedProcessCommand('sudo pkill fixture'));
  assert.equal(blockedProcessCommand("printf '%s' 'pkill fixture'"),undefined);
  let hook,prompts=0;
  createToolPermissionExtension({getPolicy:()=>({mode:'ask'})})({on:(_name,handler)=>{hook=handler;}});
  const denied=await hook({toolName:'background_job',input:{action:'start',command:'printf harmless'}},
    {cwd:temporary,hasUI:true,ui:{confirm:async()=>{prompts++;return false;}}});
  assert.equal(denied.block,true);assert.equal(prompts,1);
  const cleanup = [];
  jobs=await createJobManager({cwd:temporary,host,onCleanup:job=>cleanup.push(job)});
  const quote=value=>"'"+value.replaceAll("'","'\\''")+"'";
  const command=quote(process.execPath.replaceAll('\\','/'))+' -e '+quote("console.log('UMEKO_BACKGROUND_PACKAGED_OK');console.error('separate stderr')");
  const windowsShell = host && {shell:process.execPath,args:['-e']};
  const job=await jobs.start(host ? {shellConfig:windowsShell,
    command:"console.log('UMEKO_BACKGROUND_PACKAGED_OK');console.error('separate stderr')"} : {command});
  assert.equal((await jobs.wait(job.id,{timeoutMs:10000})).exitCode,0);
  const output=await jobs.read(job.id);
  assert.equal(output.stdout,'UMEKO_BACKGROUND_PACKAGED_OK\n');
  assert.equal(output.stderr,'separate stderr\n');
  assert.equal(output.hasMore,false);
  console.log('Packaged background job, separate logs and permission gate verified');
  if (host) {
    const workspace=join(temporary,'workspace'), home=join(temporary,'sandbox-home'), temp=join(temporary,'sandbox-temp');
    await Promise.all([workspace,home,temp].map(path=>mkdir(path)));
    const policy={enabled:true, elevated:false, home, temp,
      launcher:join(runtime,'bin','windows-sandbox','umeko-sandbox.exe')};
    sandboxJobs=await createJobManager({cwd:workspace,host,onCleanup:job=>cleanup.push(job),
      waitForSandbox:async()=>({policy})});
    const interactive=await sandboxJobs.start({shellConfig:windowsShell,stdinOpen:true,
      env:{...process.env,UMEKO_HOST_SMOKE:'sandbox env'},
      command:"process.stdin.once('data', input => process.stdout.write(process.env.UMEKO_HOST_SMOKE + ' ' + input.toString().trim() + '\\n', () => process.exit(0)))"});
    const stopped=await sandboxJobs.start({shellConfig:windowsShell,
      command:"console.log(process.pid); setTimeout(()=>{},60000)"});
    const deadline=Date.now()+10000;
    let commandPid;
    while (!commandPid && Date.now()<deadline) {
      commandPid=Number((await sandboxJobs.read(stopped.id)).stdout.trim());
      if (!commandPid && sandboxJobs.status(stopped.id).status!=='running') break;
      if (!commandPid) await delay(25);
    }
    assert.ok(commandPid,JSON.stringify(await sandboxJobs.read(stopped.id)));
    await Promise.all([sandboxJobs.write(interactive.id,'stdin smoke\n'),sandboxJobs.kill(stopped.id)]);
    const result=await sandboxJobs.wait(interactive.id,{timeoutMs:10000});
    assert.equal(result.exitCode,0,JSON.stringify(await sandboxJobs.read(interactive.id)));
    assert.equal((await sandboxJobs.read(interactive.id)).stdout.trim(),'sandbox env stdin smoke');
    assert.equal(sandboxJobs.status(stopped.id).status,'killed');
    assert.equal(cleanup.length,3);
    assert.ok(cleanup[0].ppid && cleanup.every(job=>job.ppid===cleanup[0].ppid && job.cleanup.cleanup==='done'));
    for (const pid of [stopped.pid,commandPid]) assert.throws(()=>process.kill(pid,0),{code:'ESRCH'});
    console.log('Frozen Windows command host shared by short, interactive and stopped jobs with a real non-elevated sandbox');
  }
} finally {
  try {
    await Promise.all([jobs?.dispose(),sandboxJobs?.dispose()]);
  } finally {
    await closeCommandHost?.();
    for (const manager of [jobs,sandboxJobs]) {
      if (manager) await rm(manager.directory,{recursive:true,force:true});
    }
  }
  await rm(temporary,{recursive:true,force:true});
}
