/**
 * Pre-execution permission gate for the desktop's seven-category policy.
 * Adapted from @xynogen/pix-gate 0.4.5 src/lib.ts (MIT, xynogen 2026):
 * AT_CMD, SEG, stripQuoted, WINDOWS_ROOT_WIPE, critical command families and
 * write-only normalized path rules. Full notice: ../licenses/pix-gate-MIT.txt.
 * Pi Coding Agent 1.3.0 permission-gate/protected-paths examples supply the
 * tool_call shape: https://github.com/earendil-works/pi/tree/main/packages/coding-agent/examples/extensions
 * cc-safety-net 2.7.0 supplied categories/test checklist only, no copied code:
 * https://github.com/kenryu42/cc-safety-net/tree/v2.7.0
 * Prefix matching and persisted approvals are adapted from OpenAI Codex
 * rust-v0.172.0, codex-rs/execpolicy/src/{rule,policy,amend}.rs and
 * codex-rs/core/src/exec_policy.rs (including BANNED_PREFIX_SUGGESTIONS).
 * Notice: ../licenses/codex-execpolicy.txt.
 * This is a direct-command/literal-wrapper detector, not an OS sandbox.
 */
/*
MIT License

Copyright (c) 2026 xynogen

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { createHash, randomUUID } from 'node:crypto';
import {APPLY_PATCH, APPLY_PATCH_REMOTE_DISABLED, preparePatchPermission} from './apply-patch.mjs';
import {POWERSHELL_DISABLED} from './windows-sandbox.mjs';

import { ARCHIVE_TOOLS } from './session-capabilities.mjs';

// Tool names are not an authority boundary. A third-party extension can use
// the same name, so the read-only fast path is limited to the bridge-owned
// extension source recorded by Pi.
export function isTrustedArchiveTool(pi, name) {
  if (!ARCHIVE_TOOLS.includes(name)) return false;
  const tools = typeof pi?.getAllTools === 'function' ? pi.getAllTools() : [];
  const tool = tools.find(row => row?.name === name);
  return tool?.sourceInfo?.path === '<inline:umeko-session-archive>' &&
    tool.annotations?.readOnlyHint === true && tool.exposure === 'direct';
}

// Upstream command-position guard, retained as the common rule entry guard.
const AT_CMD = String.raw`(?:^|(?<!\\)[;&|({\x60!]|\$\(|-c\s+["'])\s*(?:(?:sudo|doas|env|nohup|time|exec|nice|xargs|command|builtin|then|do|else)\s+(?:-\S+\s+)*)*`;
const SEG = String.raw`[^;&|\n]*`;
const WINDOWS_ROOT_WIPE = /\b(?:rd|rmdir|del|erase|Remove-Item|ri|rm)\b(?=[^|;\n]*\s(?:\/s|-r\w*)\b)[^|;\n]*\s["']?(?:[A-Za-z]:|~|\$env:USERPROFILE|%USERPROFILE%|\$HOME)[\\/]?["']?(?=\s|$|[;|&])/i;
const atCommand = new RegExp(AT_CMD + String.raw`\S`,'i');
// Adaptation: preserve offsets so quote-masked text can guide token boundaries.
function stripQuoted(command) {
  return command.replace(/'[^']*'|"(?:[^"\\]|\\.)*"/g, m => ' '.repeat(m.length));
}

const REASONS = {
 '2a':['This command formats, erases or changes a disk or partition.','此命令会格式化、擦除或修改磁盘或分区。'],
 '2b':['This command writes directly to a raw disk device.','此命令会直接写入原始磁盘设备。'],
 '3':['This command shuts down, restarts or logs off the computer.','此命令会关机、重启或注销计算机。'],
 '4a':['This command changes the machine-wide HKLM registry.','此命令会修改系统级 HKLM 注册表。'],
 '4b':['This command accesses boot configuration through bcdedit.','此命令通过 bcdedit 操作启动配置。'],
 '4c':['This command disables security protection or firewall controls.','此命令会关闭安全防护或防火墙控制。'],
 '4d':['This command changes machine-wide environment variables.','此命令会修改系统级环境变量。'],
 '5a':['This command recursively changes permissions or ownership on a protected path.','此命令会递归修改受保护目录的权限或所有者。'],
 '5b':['This command changes permissions or ownership on a protected system or root path.','此命令会修改系统目录或根目录的权限或所有者。'],
 '6':['This command force-pushes to main or master.','此命令会向 main 或 master 分支强制推送。'],
 '7':['This file operation writes inside a system directory.','此文件操作会写入系统目录。'],
 ask:['Ask mode requires approval for this modifying tool call.','询问模式要求先批准此次修改操作。'],
};
const decision = (id, [reason, reasonZh] = REASONS[id]) => ({category:Number(id[0]) || 0, ruleId:id, reason, reasonZh});

function environment(context) {
 const env = {...process.env,...context.env};
 const get = name => Object.entries(env).find(([key])=>key.toLowerCase()===name.toLowerCase())?.[1];
 return {env,get};
}
function normalizePath(value, context={}) {
 if (typeof value !== 'string' || !value) return '';
 const {get}=environment(context);
 const home=context.home || context.userProfile || get('USERPROFILE') || get('HOME') || os.homedir();
 let p=value.replace(/^['"]|['"]$/g,'');
 p=p.replace(/^~(?=$|[\\/])/,home);
 const known = name => {
   if (/^(HOME|USERPROFILE)$/i.test(name)) return /USERPROFILE/i.test(name) ? context.userProfile || home : home;
   if (/^(UMEKO_DATA_DIR|UMEKO_USER_DATA_DIR|UMEKO_DATA|UMEKO_DATA_ROOT)$/i.test(name)) return Array.isArray(context.dataDir)?context.dataDir[0]:context.dataDir;
   return get(name);
 };
 p=p.replace(/\$env:([\w()]+)|%([^%]+)%|\$\{([^}]+)\}|\$(\w+)/gi,(all,...args)=> known(args.slice(0,4).find(Boolean)) ?? all);
 p=p.replace(/\\/g,'/').replace(/^\/([a-z])(?=\/|$)/i,'$1:');
 const cwd=String(context.cwd||process.cwd()).replace(/\\/g,'/').replace(/^\/([a-z])(?=\/|$)/i,'$1:');
 if (/^[a-z]:/i.test(p)) p=path.posix.normalize(p.replace(/^([a-z]):\/?/i,'$1:/'));
 else if (p.startsWith('/')) p=path.posix.normalize(p);
 else p=path.posix.normalize(cwd+'/'+p);
 return p.replace(/\/+$/,'') || '/';
}
function pathSets(context) {
 const {get}=environment(context);
 const home=normalizePath(context.home||context.userProfile||get('USERPROFILE')||get('HOME')||os.homedir(),context);
 const win=get('SystemRoot')||get('windir')||'C:/Windows';
 const systems=[win,get('ProgramFiles')||'C:/Program Files',get('ProgramFiles(x86)')||'C:/Program Files (x86)',get('ProgramData')||'C:/ProgramData',
 '/bin','/boot','/dev','/etc','/lib','/lib64','/proc','/sbin','/sys','/usr','/System','/Library'].map(p=>normalizePath(p,context));
 const data=[context.dataDir,context.dataDirs,context.userDataDir,home+'/.umeko'].flat(2).filter(p=>typeof p==='string'&&p).map(p=>normalizePath(p,context));
 return {home,systems,data};
}
function inside(p,root) {
 if (/^[a-z]:/i.test(root)) {p=p.toLowerCase();root=root.toLowerCase();}
 return p===root || p.startsWith(root+'/');
}
function protectedPath(value,context,{systemOnly=false,noData=false}={}) {
 const p=normalizePath(value,context).replace(/\/\*$/,'') || (value==='/*'?'/':'');
 if (!p) return false;
 const {home,systems,data}=pathSets(context);
 if(systems.some(root=>inside(p,root))) return true;
 if(systemOnly) return false;
 const exactHome=/^[a-z]:/i.test(home)?p.toLowerCase()===home.toLowerCase():p===home;
 return p==='/' || /^[a-z]:$/i.test(p) || exactHome || ['/home','/root'].includes(p) || (!noData&&data.some(root=>inside(p,root)));
}

import {fileURLToPath} from 'node:url';

function canonicalDataPath(target) {
  try { return fs.realpathSync.native(target); }
  catch (error) {
    if (!['ENOENT','ENOTDIR'].includes(error.code)) throw error;
    const parent = path.dirname(target);
    return parent === target ? target : path.join(canonicalDataPath(parent),path.basename(target));
  }
}

// Used before the main agent dispatch and before the shared read-tool fast path.
export function privateDataBlock(policy, name, input, cwd) {
  const sandbox = policy.windowsSandbox || {};
  const privateRoot = sandbox.denyRead || policy.databasePrivateRoot ||
    (policy.dataDir && path.join(policy.dataDir, 'cowork/data-private'));
  const importing = name === 'mcp__umeko_database__add_data_file';
  if ((!sandbox?.enabled && !importing) || !input) return;
  const denied = {block:true, reason:policy.language === 'zh' ?
    '数据库的内部数据目录不能直接访问。' : "Database's internal data folder cannot be accessed directly."};
  if (!privateRoot) return importing ? denied : undefined;
  const base = cwd || policy.cwd || process.cwd();
  try {
    const root = canonicalDataPath(path.resolve(privateRoot)).toLowerCase();
    const candidates = [input.path,input.file_path,input.directory,input.cwd,input.localPath,input.paths].flat();
    if (name === 'submit_to_chatbox' && Array.isArray(input.items))
      candidates.push(...input.items.map(item => item?.path));
    if (name === APPLY_PATCH) {
      for (const [raw, target] of preparePatchPermission(input,base).targets)
        candidates.push(raw,target.absolute,target.canonical);
    }
    for (const value of candidates) {
      if (typeof value !== 'string' || !value) continue;
      let local = value.trim().replace(/^@/,'').trimStart();
      if (/^file:/i.test(local)) local = fileURLToPath(local);
      const expanded = local.replace(/^~(?=[/\\]|$)/,()=>os.homedir());
      const actual = canonicalDataPath(path.resolve(base, expanded)).toLowerCase();
      if (actual === root || actual.startsWith(root + path.sep)) return denied;
    }
  } catch { return denied; }
}

/** Only native structured write/edit calls use category 7. */
export function classifyPath(filePath,context={}) {
 return protectedPath(filePath,context,{systemOnly:true}) ? decision('7') : null;
}

// Tokenize operators outside quotes and preserve decoded operand values. Quote
// masking is used only for boundaries; actual target tokens are never masked.
function lex(command, shell) {
 const tokens=[],nested=[],masked=stripQuoted(command);
 const powershell=shell==='powershell';
 let plain=true;
 let value='',started=false,quote='',quoted=false;
 const push=()=>{if(started){tokens.push({value,quoted});value='';started=false;quoted=false;}};
 const substitution=(start,close)=>{
   let end=start,depth=1,q='';
   for(;end<command.length;end++){
     const c=command[end];
     if((powershell?c==='`':c==='\\')&&q!=="'"){end++;continue;}
     if(q){if(c===q)q='';continue;}
     if(c==='"'||c==="'"){q=c;continue;}
     if(close===')'&&c==='(')depth++;
     if(c===close&&!--depth)break;
   }
   nested.push(command.slice(start,end));
   return end;
 };
 for(let i=0;i<command.length;i++){
   const c=command[i];
   if(powershell&&c==='`'&&quote!=="'"){
     const next=command[++i];
     if(next==='\r'&&command[i+1]==='\n'){i++;continue;}
     if(next==='\n')continue;
     if(!next||/[A-Za-z0-9]/.test(next))plain=false;
     started=true;value+=next||'';continue;
   }
   if(shell==='bash'&&c==='\\'&&quote!=="'"&&(!quote||/["$`\\\n]/.test(command[i+1]||''))){
     const next=command[++i];
     if(!next)plain=false;
     if(next==='\n')continue;
     started=true;value+=next||'';continue;
   }
   if(quote){
     if(powershell&&c===quote&&command[i+1]===quote){value+=c;i++;continue;}
     if(c===quote){quote='';continue;}
     if(shell&&quote==='"'&&c==='$')plain=false;
     if(quote==='"'&&c==='$'&&command[i+1]==='('){i=substitution(i+2,')');value+='$(...)';continue;}
     if(quote==='"'&&c==='`'&&command.indexOf('`',i+1)>=0){i=substitution(i+1,'`');value+='`...`';continue;}
     if(c==='\\'&&quote==='"'&&/["$`]/.test(command[i+1]||'')&&command.slice(i+2).includes('"')){value+=command[++i];continue;}
     value+=c;continue;
   }
   if(shell&&(c==='$'||c==='`'||(powershell&&c==='@')||(shell==='bash'&&/[*?\[~]/.test(c))))plain=false;
   if(c==='"'||c==="'"){started=true;quoted=true;quote=c;continue;}
   if(c==='$'&&command[i+1]==='('){started=true;i=substitution(i+2,')');value+='$(...)';continue;}
   if(c==='`'&&command.indexOf('`',i+1)>=0){started=true;i=substitution(i+1,'`');value+='`...`';continue;}
   if(!shell&&c==='\\'&&!/^(?:[a-z]:|\\\\)/i.test(value)&&/[\s;&|<>"'(){}]/.test(command[i+1]||'')){started=true;value+=command[++i];continue;}
   if(/\s/.test(c)){push();if(c==='\n')tokens.push({op:';'});continue;}
   if(c==='#'&&!started&&masked[i]==='#'){while(i<command.length&&command[i]!=='\n')i++;push();tokens.push({op:';'});continue;}
   // PowerShell's static method invocation is a command in its own right.
   if(c==='('&&value.includes('::')){
     let end=i+1,q='',depth=1;
     for(;end<command.length;end++){
       const x=command[end];if(q){if(x===q)q='';continue;}if(x==='"'||x==="'"){q=x;continue;}
       if(x==='(')depth++;if(x===')'&&!--depth)break;
     }
     if(shell)plain=false;
     value+=command.slice(i,end+1);i=end;continue;
   }
   if(/[;&|()<>{}]/.test(c)){
     push();let op=c;if(command[i+1]===c&&/[;&|<>]/.test(c))op+=command[++i];tokens.push({op});continue;
   }
   started=true;value+=c;
 }
 push();return {tokens,nested,plain:plain&&!quote&&!nested.length};
}

// Match literal command words within a shell tool. Complex syntax can still
// contribute a restrictive match, but cannot grant a reusable approval.
export function splitPolicyCommand(command, shell, depth=0) {
 if(depth>12)return {parts:[],plain:false};
 const {tokens,nested,plain}=lex(command,shell);
 const parts=[];
 let literal=plain, segment=[];
 const finish=()=>{
   if(!segment.length)return;
   const words=segment.map(token=>token.value);
   const name=executable(words[0]);
   if(wrappers.has(name)||/^(?:if|elif|fi|for|while|until|case|function|eval|invoke-expression|iex)$/.test(name)||
      words.some(word=>/^\w+=|^--%$/.test(word)))literal=false;
   const call=invocation(segment);
   parts.push(call?call.tokens.map(token=>token.value):words);
   if(['bash','sh','zsh','dash','ksh','cmd','powershell','pwsh'].includes(name)){
     literal=false;
     const flag=words.findIndex(word=>/^(?:-c|-command|\/c|-[a-z]*c[a-z]*)$/i.test(word));
     if(flag>=0&&words[flag+1]){
       const innerShell=['cmd','powershell','pwsh'].includes(name)?'powershell':'bash';
       parts.push(...splitPolicyCommand(words.slice(flag+1).join(' '),innerShell,depth+1).parts);
     }
   }
   segment=[];
 };
 for(let i=0;i<tokens.length;i++){
   const token=tokens[i];
   if(!token.op){segment.push(token);continue;}
   if(/^[<>]+$/.test(token.op)){
     literal=false;
     if(i+1<tokens.length&&!tokens[i+1].op)i++;
     continue;
   }
   if(![';','&&','||','|'].includes(token.op))literal=false;
   finish();
 }
 finish();
 for(const inner of nested)parts.push(...splitPolicyCommand(inner,shell,depth+1).parts);
 return {parts,plain:literal};
}
function executable(value) {return value.replace(/\\/g,'/').split('/').at(-1).replace(/\.(exe|com)$/i,'').toLowerCase();}
const wrappers=new Set(['sudo','doas','env','nohup','time','exec','nice','xargs','command','builtin','then','do','else']);
function invocation(tokens) {
 let i=0;
 while(i<tokens.length){
   const name=executable(tokens[i].value||'');
   if(/^[\w]+=.*/.test(tokens[i].value||'') || ['!','&'].includes(tokens[i].value)){i++;continue;}
   if(!wrappers.has(name))break;
   i++;
   while(i<tokens.length && (/^-/.test(tokens[i].value)||/^\w+=/.test(tokens[i].value))){
     const flag=tokens[i++].value;
     if(/^(?:-u|-g|-n|--user|--group|--adjustment|-P|-I|-L)$/.test(flag))i++;
   }
 }
 if(i>=tokens.length)return null;
 const name=executable(tokens[i].value);
 // Every command predicate enters through the shared command-position guard.
 if(!atCommand.test(name))return null;
 return {name,args:tokens.slice(i+1).filter(t=>!t.op).map(t=>t.value),tokens:tokens.slice(i),raw:tokens.slice(i).map(t=>t.value||t.op).join(' ')};
}
const rawDisk=value=>/^(?:\/dev\/(?:sd[a-z]\d*|hd[a-z]\d*|vd[a-z]\d*|xvd[a-z]\d*|nvme\d+n\d+(?:p\d+)?|mmcblk\d+(?:p\d+)?|disk\d+(?:s\d+)?)|\/\/\.\/(?:PhysicalDrive\d+|[a-z]:|Harddisk\d+(?:\/Partition\d+)?))$/i.test(value.replace(/\\/g,'/'));
const hklm=value=>/^(?:HKLM(?=:|\\|\/|$)|HKEY_LOCAL_MACHINE(?=:|\\|\/|$)|(?:Registry::)?HKEY_LOCAL_MACHINE(?=\\|\/|$))/i.test(value);
const trueValue=value=>/^(?:\$?true|1|on|yes)$/i.test(value||'');
const securityService=value=>/^(?:WinDefend|WdNisSvc|Sense|SecurityHealthService|mpssvc|BFE|wscsvc|firewalld|ufw|MicrosoftDefender)$/i.test(value);
const flagValue=(args,pattern)=>{const i=args.findIndex(a=>pattern.test(a));return i<0?undefined:args[i+1];};
const param=(a,name)=>new RegExp('^-'+name+'(?::|$)','i').test(a);
function targetArgs(args) {
 const skipValue=/^-(?:filter|include|exclude|credential|erroraction|warningaction|informationaction|errorvariable|warningvariable|outvariable|outbuffer|pipelinevariable)$/i;
 const out=[];
 for(let i=0;i<args.length;i++){
   const a=args[i];if(skipValue.test(a)){i++;continue;}
   if(/^-(?:literalpath|path)(?::|$)/i.test(a)){const x=a.includes(':')?a.slice(a.indexOf(':')+1):args[++i];if(x)out.push(x);continue;}
   if(a==='--'){out.push(...args.slice(i+1));break;}
   if(a.startsWith('-')||/^\/[sqft]$/i.test(a))continue;
   out.push(...a.split(',').filter(Boolean));
 }
 return out;
}

// Only a forced push without a destination reads these small metadata files.
// No git child process is started and ordinary command classification does no IO.
function barePushDestination(args,context) {
 if(context.currentBranch||context.gitBranch)return context.currentBranch||context.gitBranch;
 try {
   let dir=path.resolve(context.cwd||process.cwd()),gitDir;
   while(true){
     const entry=path.join(dir,'.git');
     if(fs.existsSync(entry)){
       const info=fs.statSync(entry);gitDir=info.isDirectory()?entry:path.resolve(dir,fs.readFileSync(entry,'utf8').trim().replace(/^gitdir:\s*/,''));break;
     }
     const parent=path.dirname(dir);if(parent===dir)return null;dir=parent;
   }
   const head=fs.readFileSync(path.join(gitDir,'HEAD'),'utf8').trim();
   const branch=head.match(/^ref: refs\/heads\/(.+)$/)?.[1];if(!branch)return null;
   let config='',configDir=gitDir;
   const common=path.join(gitDir,'commondir');if(fs.existsSync(common))configDir=path.resolve(gitDir,fs.readFileSync(common,'utf8').trim());
   if(fs.existsSync(path.join(configDir,'config')))config=fs.readFileSync(path.join(configDir,'config'),'utf8');
   const sections=new Map();let current='';
   for(const line of config.split(/\r?\n/)){
     const header=line.match(/^\s*\[([^\]]+)\]/);if(header){current=header[1];continue;}
     const item=line.match(/^\s*([\w.-]+)\s*=\s*(.*?)\s*$/);if(item){const list=sections.get(current)||[];list.push([item[1].toLowerCase(),item[2]]);sections.set(current,list);}
   }
   const branchOptions=sections.get(`branch "${branch}"`)||[];
   const get=(list,key)=>list.find(([k])=>k===key)?.[1];
   const pushOptions=sections.get('push')||[];
   const nonFlags=args.filter(a=>!a.startsWith('-'));
   const remote=nonFlags[0]||get(branchOptions,'pushremote')||get(sections.get('remote')||[],'pushdefault')||get(branchOptions,'remote')||'origin';
   const configured=(sections.get(`remote "${remote}"`)||[]).filter(([k])=>k==='push').map(([,v])=>v);
   if(configured.length)return configured;
   const mode=get(pushOptions,'default');
   if(mode==='nothing')return null;
   if(mode==='upstream')return get(branchOptions,'merge')||branch;
   if(mode==='matching')return ['main','master'];
   return branch;
 } catch {return null;}
}
function protectedBranch(ref) {
 if(typeof ref!=='string')return false;
 const dest=ref.replace(/^\+/,'').split(':').at(-1).replace(/^refs\/heads\//,'');
 return dest==='main'||dest==='master';
}
function forcePush(args,context) {
 let push=0;
 while(push<args.length&&args[push].startsWith('-')){
   const option=args[push++];
   if(['-c','-C','--git-dir','--work-tree','--namespace','--config-env','--exec-path'].includes(option))push++;
 }
 if(args[push]!=='push')return false;
 const tail=args.slice(push+1);
 const force=tail.some(a=>/^(?:-[A-Za-z]*f[A-Za-z]*|--force|--force-with-lease(?:=.*)?)$/.test(a)||a.startsWith('+'));
 if(!force)return false;
 if(tail.some(a=>a==='--all'||a==='--mirror'))return true;
 if(tail.some(a=>/^--force-with-lease=/.test(a)&&protectedBranch(a.slice(a.indexOf('=')+1).split(':')[0])))return true;
 const values=[];
 for(let i=0;i<tail.length;i++){
   if(['--repo','--receive-pack','--exec','--push-option','-o'].includes(tail[i])){i++;continue;}
   if(!tail[i].startsWith('-'))values.push(tail[i]);
 }
 if(values.slice(1).some(protectedBranch))return true;
 // +refspec without an explicit remote is still an explicit destination.
 if(values.some(a=>a.startsWith('+')&&protectedBranch(a)))return true;
 if(values.length>1)return false;
 return [barePushDestination(tail,context)].flat().some(protectedBranch);
}

function deletionDecision(id, targets, context) {
 const matched = [...new Set(targets.filter(target => protectedPath(target, context)))];
 if (!matched.length) return null;
 // Show operands as written. Normalization can expand private environment values
 // and strips the trailing separator that distinguishes C:\ from C:.
 const root = matched.find(target => /^(?:[a-z]:[\\/]|\/)/i.test(target) &&
   !/[$%`]/.test(target) && /^(?:[a-z]:|\/|(?:[a-z]:)?\/\*)$/i.test(normalizePath(target,context)));
 // Keep each operand on one line so it cannot inject another approval section.
 const display = target => target.replace(/[\p{Cc}\p{Bidi_Control}\u2028\u2029]/gu,
   c => '\\u' + c.codePointAt(0).toString(16).padStart(4,'0'));
 if (root) return decision(id, [
   `Recursive deletion at the root “${display(root)}” could affect every file under it.`,
   `递归删除的目标包含根目录「${display(root)}」，可能影响该目录下的所有文件。`,
 ]);
 const paths = matched.map(display).join('\n');
 return decision(id, [
   `This command requests recursive deletion of the protected paths below, including their files and subfolders.\n${paths}`,
   `此命令请求递归删除以下受保护的路径，包括其中的文件和子目录。\n${paths}`,
 ]);
}

function classifyInvocation(call,context,depth) {
 const {name:n,args:a,raw}=call,lower=a.map(v=>v.toLowerCase());
 // Supported literal shell wrappers recurse only on their command argument.
 if(['bash','sh','zsh','dash','ksh','cmd','powershell','pwsh'].includes(n)){
   const i=a.findIndex(v=> n==='cmd'?/^\/c$/i.test(v):['powershell','pwsh'].includes(n)?/^-(?:c|command)$/i.test(v):/^-[a-z]*c[a-z]*$/.test(v));
   if(i>=0&&a[i+1]){const result=classifyInternal(a.slice(i+1).join(' '),context,depth+1);if(result)return result;}
 }
 const targets=targetArgs(a);
 const unixRecursive=a.some(v=>/^-[a-z]*r[a-z]*$/i.test(v)||v==='--recursive');
 const psRecursive=a.some(v=>/^-(?:r|re|rec|recu|recur|recurs|recurse)(?::\$?true)?$/i.test(v));
 const windowsRecursive=a.some(v=>/^\/s$/i.test(v));
 // WINDOWS_ROOT_WIPE is reused as an early family cue; parsed target semantics
 // extend it to quoted and normalized paths without its upstream substring scan.
 const windowsDelete=WINDOWS_ROOT_WIPE.test(raw)||(['rd','rmdir','del','erase','remove-item','ri','rm'].includes(n)&&(psRecursive||windowsRecursive));
 const deletionRule = n==='rm'&&unixRecursive ? '1a'
   : windowsDelete&&['rd','rmdir','del','erase','remove-item','ri','rm'].includes(n) ? '1b' : null;
 if(deletionRule){
   const hit=deletionDecision(deletionRule,targets,context);
   if(hit)return hit;
 }
 const help=a.some(v=>/^(?:--help|--version|-h|\/\?|\/?help)$/i.test(v));
 if(n==='diskpart')return decision('2a');
 if(!help){
   if(['format-volume','clear-disk','initialize-disk','format-disk','format'].includes(n)&&a.length)return decision('2a');
   if(/^(?:mkfs(?:\.[\w-]+)?|mke2fs|newfs|wipefs|blkdiscard)$/.test(n)&&a.some(v=>rawDisk(v)||/^\/dev\//.test(v)))return decision('2a');
   if(n==='parted'&&a.some(v=>/^(?:mklabel|mktable|mkpart|rm|resizepart|rescue|set|name|align-check)$/i.test(v))&&!lower.includes('align-check'))return decision('2a');
   if(n==='sgdisk'&&a.some(v=>/^(?:--(?:zap(?:-all)?|clear|delete|new|typecode|change-name|replicate|load-backup|move-second-header|randomize-guids)(?:=|$)|-[oZzdntceG])/i.test(v)))return decision('2a');
   if(n==='fdisk'&&a.length&&!a.some(v=>/^(?:-l|--list|-s|--getsz)$/i.test(v)))return decision('2a');
   if(n==='diskutil'&&a.some(v=>/^(?:erase|partition)/i.test(v)))return decision('2a');
 }
 if(n==='dd'){
   for(let i=0;i<a.length;i++){
     const v=a[i];const out=v.match(/^of=(.*)$/i)?.[1]||(v.toLowerCase()==='of'?(a[i+1]==='='?a[i+2]:a[i+1]?.replace(/^=/,'')):undefined);
     if(out&&rawDisk(out))return decision('2b');
   }
 }
 if(n==='tee'&&targets.some(rawDisk))return decision('2b');
 if(['shutdown','reboot','halt','poweroff','logoff','stop-computer','restart-computer'].includes(n))return decision('3');
 if(n==='systemctl'&&['poweroff','reboot','halt','kexec'].includes(lower.find(v=>!v.startsWith('-'))))return decision('3');
 if(n==='init'&&a.some(v=>v==='0'||v==='6'))return decision('3');
 if(n==='rundll32'&&a.some(v=>/^user32(?:\.dll)?,exitwindowsex$/i.test(v)))return decision('3');
 if(n==='reg'&&['add','delete','import','restore','load','unload','copy'].includes(lower[0])){
   const dest=lower[0]==='copy'?a[2]:a[1];if(dest&&hklm(dest))return decision('4a');
 }
 if(/^(?:set|new|remove|clear)-(?:item|itemproperty)$|^(?:rename|copy|move)-item$/.test(n)&&targets.some(hklm))return decision('4a');
 if(n==='bcdedit')return decision('4b');
 if(n==='set-mppreference'&&a.some((v,i)=>/^-disable/i.test(v)&&trueValue(v.includes(':')?v.slice(v.indexOf(':')+1):a[i+1])))return decision('4c');
 if(n==='add-mppreference'&&a.some(v=>/^-exclusion/i.test(v)))return decision('4c');
 if(n==='netsh'&&((lower[0]==='advfirewall'&&/\bstate\s+off\b/i.test(a.join(' ')))||(lower[0]==='firewall'&&/\bopmode\s+(?:mode\s*=\s*)?disable\b/i.test(a.join(' ')))))return decision('4c');
 if(n==='set-netfirewallprofile'&&a.some((v,i)=>/^-enabled(?::|$)/i.test(v)&&/^(?:\$?false|0)$/i.test(v.includes(':')?v.slice(v.indexOf(':')+1):a[i+1]||'')))return decision('4c');
 if(n==='sc'&&((lower[0]==='stop')||(lower[0]==='config'&&/start\s*=\s*disabled/i.test(a.join(' '))))&&a.some(securityService))return decision('4c');
 if(n==='net'&&lower[0]==='stop'&&a.some(securityService))return decision('4c');
 if(n==='stop-service'&&targets.some(securityService))return decision('4c');
 if(n==='set-service'&&lower.some(v=>v==='disabled')&&a.some(securityService))return decision('4c');
 if(n==='ufw'&&lower[0]==='disable')return decision('4c');
 if(n==='systemctl'&&lower.some(v=>v==='stop'||v==='disable')&&a.some(v=>securityService(v.replace(/\.service$/i,''))))return decision('4c');
 if(n==='setx'&&lower.includes('/m'))return decision('4d');
 if(/^\[(?:system\.)?environment\]::setenvironmentvariable\(/i.test(n)&&/(?:['"]Machine['"]|EnvironmentVariableTarget\]::Machine)\s*\)$/i.test(raw))return decision('4d');
 if(['chmod','chown','chgrp'].includes(n)&&a.some(v=>/^-[a-z]*R[a-z]*$/.test(v)||v==='--recursive')&&targets.some(p=>protectedPath(p,context,{noData:true})))return decision('5a');
 if(n==='takeown'&&lower.includes('/r')){const target=flagValue(a,/^\/f$/i);if(target&&protectedPath(target,context,{noData:true}))return decision('5b');}
 if(['icacls','cacls'].includes(n)&&a.some(v=>/^\/(?:grant(?::r)?|deny|remove(?::[gd])?|reset|setowner|inheritance(?::[edr])?|g|p|r|e)(?::|$)/i.test(v))&&a[0]){
   const aclTarget=normalizePath(a[0],context).replace(/\/\*$/,'');
   if(aclTarget==='/'||/^[a-z]:$/i.test(aclTarget)||protectedPath(a[0],context,{systemOnly:true}))return decision('5b');
 }
 if(n==='git'&&forcePush(a,context))return decision('6');
 return null;
}
function classifyInternal(command,context,depth) {
 if(depth>12)return null;
 const {tokens,nested}=lex(command);
 for(const inner of nested){const hit=classifyInternal(inner,context,depth+1);if(hit)return hit;}
 let segment=[];
 const check=()=>{const call=invocation(segment);segment=[];return call?classifyInvocation(call,context,depth):null;};
 for(let i=0;i<tokens.length;i++){
   const token=tokens[i];
   if(token.op&&/^>{1,2}$/.test(token.op)){
     // A redirect is active shell syntax, including after ordinary emitters.
     if(tokens[i+1]?.value&&rawDisk(tokens[i+1].value)&&invocation(segment))return decision('2b');
     i++;continue;
   }
   if(token.op){const result=check();if(result)return result;continue;}
   segment.push(token);
 }
 return check();
}
export function classifyCommand(command,context={}) {
 if(typeof command!=='string'||!command.trim())return null;
 return classifyInternal(command,context,0);
}

// Children keep the parent's normal policy and UI, never its chat approval.
export function childPermissionPolicy(policy={mode:'auto'}) {
 const {dangerousAllowed,...normalPolicy}=policy;
 return normalPolicy;
}
export function childPermissionUI(ui) {
 if(!ui)return ui;
 const {confirmDangerous,...normalUI}=ui;
 return normalUI;
}

// Use Pi's provider request hook to advertise the hint on the OpenAI envelope.
// Pi's native tool definitions and the command passed to the shell stay intact.
function advertisePrefixSuggestion(payload) {
 if(!Array.isArray(payload?.tools)) return undefined;
 const tools=payload.tools.map(tool=>{
   const definition=tool.function;
   const schema=definition?.parameters;
   if(!['bash','powershell'].includes(definition?.name)||definition.strict===true||!schema?.properties?.command) return tool;
   const prefix_rule={
     type:'array',items:{type:'string'},minItems:1,maxItems:2,
     description:'Optional reusable approval prefix: the program and its subcommand, or a standalone command name. Omit paths, argument values, interpreters and commands that run arbitrary code.',
   };
   return {...tool,function:{...definition,parameters:{...schema,properties:{...schema.properties,prefix_rule}}}};
 });
 return {...payload,tools};
}

/** Per-session factory; getPolicy is the sole source of the active mode. */
export function createToolPermissionExtension({getPolicy,classify=classifyCommand,suggestPrefixes=false}={}) {
 if(typeof getPolicy!=='function')throw new TypeError('getPolicy is required');
 return pi=>{
   if(suggestPrefixes)pi.on('before_provider_request',async({payload},ctx)=>{
     const policy=await getPolicy();
     if(ctx.hasUI&&policy.mode==='ask'&&policy.dataDir&&!policy.pluginApprovalRequired)
       return advertisePrefixSuggestion(payload);
   });
   pi.on('tool_call',createToolCheck({getPolicy,classify,pi}));
 };
}

// Reuse the identical gate for hook handlers and rewritten arguments without
// emitting another tool_call (which would recursively trigger user hooks).
export function createToolCheck({getPolicy,classify=classifyCommand,pi}) {
   return async(event,ctx)=>{
     let language='en';
     const notify=message=>{try{ctx.ui?.notify?.(message,'error');}catch{/* model-visible block below remains authoritative */}};
     try{
       const policy=await getPolicy();language=policy.language==='zh'?'zh':'en';
       const name=String(event.toolName||'').toLowerCase();
       if(name===APPLY_PATCH&&policy.remoteWorkspace)
         return {block:true,reason:APPLY_PATCH_REMOTE_DISABLED};
       if(Array.isArray(policy.allowedTools) && !policy.allowedTools.includes(event.toolName))
         return {block:true,reason:'This tool is outside the desktop plugin session profile.'};
       const denied = privateDataBlock(policy,name,event.input,ctx.cwd);
       if (denied) return denied;
       if (name === 'update_plan') {
         const tool = pi.getAllTools().find(row => row.name === event.toolName);
         if (tool?.sourceInfo?.path === '<inline:umeko-plan>' && tool.annotations?.readOnlyHint === true)
           return undefined;
         return {block:true,reason:'This plan tool is not registered by Umeko.'};
       }
       // Archive tools are read-only, but only the bridge-owned extension may
       // use their names. This prevents a third-party tool from bypassing ask
       // mode merely by claiming readOnlyHint.
       if (ARCHIVE_TOOLS.includes(name)) {
         if (!isTrustedArchiveTool(pi, event.toolName))
           return {block:true,reason:'This archive tool is not registered by Umeko.'};
         return undefined;
       }
       // The internal Database tools are already scoped by the host's
       // ConversationGrants and should never display a second approval prompt.
       if(name.startsWith('mcp__umeko_database__')) return undefined;
       if (['symbol_outline','find_references'].includes(name)) {
         const tool = pi.getAllTools().find(row => row.name === name);
         if (tool?.sourceInfo?.path !== '<inline:code-intel>' || !tool.annotations?.readOnlyHint)
           return {block:true,reason:'This code navigation tool is not registered by Umeko.'};
         return undefined;
       }
       if(['read','grep','find','ls'].includes(name))return undefined;
       // Product configuration tools retain their own operation dispatch.
       if(name==='umeko_desktop'||name==='super_agent'||name==='pi'||name==='pi_commands')return undefined;
       const input=event.input||{};
       const voiceConfig=name==='voice_gen'&&input.config!==undefined;
       if(voiceConfig&&input.config?.voice===undefined)return undefined;
       // Reading the guide or setting a session seed does not contact a provider.
       if(name==='image_gen'&&Object.keys(input).every(key=>key==='seed'))return undefined;
       if(name==='voice_gen'&&Object.keys(input).length===0)return undefined;
       const backgroundStart=name==='background_job'&&input.action==='start';
       if(policy.powerShellEnabled===false&&(name==='powershell'||(backgroundStart&&input.shell==='powershell')))
         return {block:true,reason:POWERSHELL_DISABLED};
       const backgroundWrite=name==='background_job'&&input.action==='write';
       const commandStart=name==='bash'||name==='powershell'||backgroundStart;
       const remoteStart=(name==='remote_command'&&input.action==='run')||
         (name==='remote_network'&&input.action==='proxychains');
       const remoteRead=(name==='remote_command'&&input.action==='read')||
         (name==='remote_files'&&['read','list','search'].includes(input.action));
       if(remoteRead)return undefined;
       const command=backgroundWrite?input.input:(input.command??input.script);
       const baseCwd=ctx.cwd||policy.cwd||process.cwd();
       const context={...policy,cwd:backgroundStart&&input.cwd ? path.resolve(baseCwd,input.cwd) : baseCwd};
       const shell=commandStart||backgroundWrite||remoteStart;
       const patch=name===APPLY_PATCH ? preparePatchPermission(input,baseCwd) : null;
       const transfer=name==='remote_files'&&['upload','download'].includes(input.action);
       const recognition=name==='audio_recognition';
       const file=name==='write'||name==='edit'||!!patch||transfer||recognition;
       const generation=name==='image_gen'||(name==='voice_gen'&&!voiceConfig)||name==='video_gen';
       const original=patch?[...patch.targets].map(([name,{absolute,canonical}])=>absolute===canonical?name:`${name} → ${canonical}`).join('\n'):
         shell?String(command??''):file?String(transfer?input.localPath??'':input.path??input.file_path??''):JSON.stringify(input);
       let hit=(generation||recognition||voiceConfig)&&(name==='video_gen'||policy.mode==='ask'||policy.pluginApprovalRequired)?decision('ask'):null;
       if(shell)hit=await classify(original,context);
       else if(patch)hit=[...patch.targets.values()].flatMap(({absolute,canonical})=>[absolute,canonical])
         .map(target=>classifyPath(target,context)).find(Boolean)||null;
       else if(file)hit=classifyPath(original,context)||hit;
       if(hit?.category>=1&&hit.category<=7&&policy.dangerousAllowed===true)hit=null;
       let extraReason, remember;
       const commandShell=name==='powershell'||(backgroundStart&&input.shell==='powershell')?'powershell':'bash';
       const ruleContext={dataDir:policy.dataDir,workspace:policy.workspace ? baseCwd : undefined};
       // Input to an existing process still uses the built-in gate above.
       if(commandStart&&!hit){
         const workspaceTrusted=!policy.safeMode&&ctx.isProjectTrusted?.()!==false;
         const rules=listCommandRules(ruleContext).filter(rule=>rule.decision!=='allow'||
           (!policy.pluginApprovalRequired&&(rule.scope!=='workspace'||workspaceTrusted)));
         if(rules.length||policy.mode==='ask'){
           const commandRule=evaluateCommandRules(splitPolicyCommand(original,commandShell),rules,commandShell,policy.mode,input.prefix_rule);
           if(commandRule?.pattern){
             const prefix=JSON.stringify(commandRule.pattern);
             const scope=commandRule.scope==='user'?(language==='zh'?'用户':'user'):(language==='zh'?'工作区':'workspace');
             extraReason=language==='zh'?`命中${scope}命令规则 ${prefix}（${commandRule.decision}）。`
               :`Matched ${scope} command rule ${prefix} (${commandRule.decision}).`;
           }
           if(commandRule?.decision==='forbid')return {block:true,reason:extraReason};
           if(commandRule?.decision==='allow')return undefined;
           if(commandRule?.decision==='ask'){
             hit=decision('ask');
             remember=ruleContext.dataDir&&!policy.pluginApprovalRequired?commandRule.remember:undefined;
           }
         }
       }
       if(policy.mode==='ask'){
         if(shell||file)hit=hit||decision('ask');
         else{
           const tools=typeof pi.getAllTools==='function'?pi.getAllTools():[];
           const tool=tools.find(t=>t.name===event.toolName);
           // The built-in adapter obtains desktop-only consent before its first
           // operation. Extensions reusing the name still go through ask mode.
           if((name==='computer_use'||name==='browser_use') && tool?.sourceInfo?.path==='builtin:umeko-control' &&
              tool.exposure==='model-only')return undefined;
           // The bundled QuoteMem service resolves scope and confirmation in
           // the conversation. Do not grant this to an extension by name alone.
           if(tool?.sourceInfo?.path==='<inline:quotemem>' && tool.exposure==='model-only' &&
              (name==='quotemem_forget_prepare'||name==='quotemem_forget_confirm'))return undefined;
           const hints=tool?.annotations||event.annotations||{};
           if(hints.readOnlyHint!==true&&(hints.destructiveHint===true||hints.readOnlyHint===false))hit=decision('ask');
         }
       }
       if(!hit){patch?.approve();return undefined;}
       const selected=policy.generation?.[recognition?'transcription':name==='image_gen'?'image':name==='video_gen'?'video':'speech'];
       const destination=selected ? `${selected.provider} / ${selected.model}` : name;
       const reason=recognition ? (language==='zh'
         ? `使用 ${destination} 转写工作区中的音频文件。`
         : `Transcribe the workspace audio file using ${destination}.`)
         : voiceConfig ? (language==='zh'
         ? '更改 Umeko 的默认语音生成音色。' : 'Change the default speech generation voice in Umeko.')
         : generation ? (language==='zh'
         ? `将提示词或文本发送到 ${destination} 生成${name==='image_gen'?'图片':name==='video_gen'?'视频':'语音'}，可能产生费用。文件保存在当前工作目录，已有文件不会被覆盖。`
         : `Send the prompt or text to ${destination} to generate ${name==='image_gen'?'images':name==='video_gen'?'video':'speech'}; this may incur charges. Save files in the current workspace without overwriting existing files.`)
         : extraReason||(language==='zh' && hit.reasonZh)||hit.reason;
       const approvalInput=name==='image_gen'&&input.seed==='random'?JSON.stringify({...input,seed:undefined}):
         name==='remote_files'||name==='remote_command'?JSON.stringify(input):original;
       if(!ctx.hasUI||!ctx.ui?.confirm){
         const message=language==='zh'?`未执行：无法显示审批对话框。${reason}`:`Not executed: approval UI is unavailable. ${reason}`;
         notify(message);return {block:true,reason:message};
       }
       const title=language==='zh'?'批准工具操作':'Approve tool operation';
       const message=language==='zh'?`原因：${reason}\n\n原始${shell?'命令':'路径/输入'}：\n${approvalInput}`:`Reason: ${reason}\n\nOriginal ${shell?'command':'path/input'}:\n${approvalInput}`;
       // A late decision only matches the same tool, full arguments and approval
       // context, never a displayed/truncated path or a shell prefix.
       const opts={approvalKey:createHash('sha256').update(JSON.stringify([
         ctx.sessionManager?.getSessionId?.(),baseCwd,name,input,hit.category,message
       ])).digest('hex'),approvalTool:name};
       const approved=hit.category>=1&&hit.category<=7&&typeof ctx.ui.confirmDangerous==='function'
         ? await ctx.ui.confirmDangerous(title,message,hit.category,opts)
         : remember&&typeof ctx.ui.confirmCommand==='function'
           ? await ctx.ui.confirmCommand(title,message,remember,opts)
           : await ctx.ui.confirm(title,message,opts);
       if(approved==='alwaysAllow'&&remember){
         changeCommandRule('add',{scope:'user',pattern:remember,decision:'allow',shell:commandShell},ruleContext);
         return undefined;
       }
       if(approved!==true)return {block:true,reason:language==='zh'?`用户拒绝执行。${reason}`:`User denied execution. ${reason}`};
       patch?.approve();
       return undefined;
     }catch(error){
       if(error?.code==='UMEKO_APPROVAL_TIMEOUT')return {block:true,reason:error.message};
       const detail=error instanceof Error?error.message:String(error);
       const reason=language==='zh'?`权限检查失败，工具未执行：${detail}`:`Permission check failed; tool was not executed: ${detail}`;
       notify(reason);return {block:true,reason};
     }
   };
}

// User and workspace prefix rules.
const FILE = 'command-rules.json';
const scopes = ['user', 'workspace'];
const shells = ['bash', 'powershell'];
const rank = new Map([['allow', 0], ['ask', 1], ['forbid', 2]]);

function ruleFile(scope, {dataDir, workspace}) {
  if (scope === 'user') return dataDir ? path.join(dataDir, FILE) : null;
  if (scope === 'workspace') return workspace ? path.join(workspace, '.umeko', FILE) : null;
  throw new Error('Rule scope must be user or workspace.');
}

function ruleEntry({pattern, decision, shell}) {
  if (!Array.isArray(pattern) || !pattern[0]?.trim?.() ||
      pattern.some(token => typeof token !== 'string' || token.includes('\0')))
    throw new Error('Rule pattern must be a nonempty array of command tokens.');
  if (!rank.has(decision)) throw new Error('Rule decision must be allow, ask or forbid.');
  if (shell !== undefined && !shells.includes(shell)) throw new Error('Rule shell must be bash or powershell.');
  return shell === undefined ? {pattern, decision} : {pattern, decision, shell};
}

function readRules(file) {
  if (!file) return [];
  try {
    const data = JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
    if (!Array.isArray(data)) throw new Error('Expected an array of prefix rules.');
    return data.map((item, index) => {
      try { return ruleEntry(item); }
      catch (error) { throw new Error(`Rule ${index + 1}: ${error.message}`); }
    });
  } catch (error) {
    if (error.code === 'ENOENT') return [];
    throw new Error(`${file}: ${error.message}`, {cause: error});
  }
}

export function listCommandRules(context, scope) {
  return (scope === undefined ? scopes : [scope]).flatMap(name =>
    readRules(ruleFile(name, context)).map(rule => ({scope: name, ...rule})),
  );
}

export function changeCommandRule(action, {scope, ...input}, context) {
  const rule = ruleEntry(input);
  const file = ruleFile(scope, context);
  if (!file) throw new Error(`The ${scope} rule file is unavailable in this session.`);
  if (action === 'remove' && !fs.existsSync(file)) return {changed: false, scope, ...rule};
  fs.mkdirSync(path.dirname(file), {recursive: true});
  // Separate bridge processes can write the same profile. Lock the read/modify/write
  // and rename into place so readers always see a whole policy file.
  const lock = `${file}.lock`;
  const fd = fs.openSync(lock, 'wx');
  const temp = `${file}.${randomUUID()}.tmp`;
  try {
    const rules = readRules(file);
    const same = entry => JSON.stringify(entry) === JSON.stringify(rule);
    const exists = rules.some(same);
    const changed = action === 'add' ? !exists : exists;
    if (changed) {
      const next = action === 'add' ? [...rules, rule] : rules.filter(entry => !same(entry));
      fs.writeFileSync(temp, `${JSON.stringify(next, null, 2)}\n`, {flag: 'wx'});
      fs.renameSync(temp, file);
    }
    return {changed, scope, ...rule};
  } finally {
    fs.closeSync(fd);
    fs.unlinkSync(lock);
    fs.rmSync(temp, {force: true});
  }
}

function matchesPrefix(pattern, tokens, shell) {
  if (pattern.length > tokens.length) return false;
  return pattern.every((token, index) => shell === 'powershell' && index === 0
    ? token.toLowerCase() === tokens[index].toLowerCase()
    : token === tokens[index]);
}

// Recognize the subcommand from each program's vocabulary. A positional
// operand such as a filename or script name does not identify a command class.
// This also excludes Codex's banned broad prefixes: bare git, interpreters and
// shells, launchers, rm, and npm/pnpm/yarn run.
const reusableSubcommands = new Map([
  ['git', new Set(['add', 'branch', 'clone', 'commit', 'diff', 'fetch', 'grep', 'log', 'ls-files', 'pull',
    'push', 'remote', 'restore', 'rev-parse', 'show', 'status', 'switch', 'tag'])],
  ['npm', new Set(['ci', 'install', 'list', 'test'])],
  ['pnpm', new Set(['install', 'list', 'test'])],
  ['yarn', new Set(['install', 'test'])],
  ['cargo', new Set(['build', 'check', 'doc', 'fmt', 'test'])],
]);
const reusableStandalone = {
  bash: new Set(['cat', 'echo', 'head', 'ls', 'mkdir', 'printf', 'pwd', 'tail', 'touch', 'wc']),
  powershell: new Set(['get-childitem', 'get-content', 'get-item', 'get-location', 'set-content', 'test-path', 'write-output']),
};

function reusablePrefix(tokens, shell, suggestion) {
  const [program, subcommand] = tokens;
  if (typeof program !== 'string' || !/^[a-z][a-z0-9-]*(?:\.exe)?$/i.test(program)) return undefined;
  const name = executable(program);
  let derived;
  if (reusableSubcommands.get(name)?.has(subcommand)) derived = [program, subcommand];
  if (reusableStandalone[shell]?.has(name)) derived = [program];
  if (derived && Array.isArray(suggestion) && suggestion.length === derived.length &&
      derived.every((word, index) => word === suggestion[index])) return [...suggestion];
  return derived;
}

export function evaluateCommandRules({parts, plain}, rules, shell, mode, suggestedPrefix) {
  const applicable = rules.filter(rule => !rule.shell || rule.shell === shell);
  let strictest;
  let allAllowed = plain && parts.length > 0;
  for (const tokens of parts) {
    let allowed = false;
    for (const rule of applicable) {
      if (!matchesPrefix(rule.pattern, tokens, shell)) continue;
      if (!strictest || rank.get(rule.decision) > rank.get(strictest.decision)) strictest = rule;
      if (rule.decision === 'allow') allowed = true;
    }
    allAllowed &&= allowed;
  }
  if (strictest?.decision === 'forbid' || strictest?.decision === 'ask') return strictest;
  if (allAllowed) return {decision: 'allow'};
  if (mode === 'ask') return {decision: 'ask', remember: plain && parts.length === 1
    ? reusablePrefix(parts[0], shell, suggestedPrefix) : undefined};
  // A script whose executable tokens cannot all be determined needs a person
  // to review it when a restriction could apply to one of those tokens.
  if (!plain && applicable.some(rule => rule.decision !== 'allow')) return {decision: 'ask'};
  return null;
}

export function isCommandRuleOperation(operation) {
  return ['command_rules.list', 'command_rules.add', 'command_rules.remove'].includes(operation);
}

export async function commandRuleOperation(operation, args, context, confirm) {
  if (operation === 'command_rules.list') return {rules: listCommandRules(context, args.scope || undefined)};
  if (context.readOnly) throw new Error('Command rules are read-only in this session.');
  const action = operation === 'command_rules.add' ? 'add' : 'remove';
  const rule = ruleEntry({...args, shell: args.shell === '' ? undefined : args.shell});
  if (!ruleFile(args.scope, context)) throw new Error(`The ${args.scope} rule file is unavailable in this session.`);
  if (action === 'add' && args.scope === 'workspace' && rule.decision === 'allow' && context.workspaceTrusted === false)
    throw new Error('Workspace allow rules require a trusted workspace.');
  const relaxes = action === 'add' ? rule.decision === 'allow' : rule.decision !== 'allow';
  if (relaxes) {
    const zh = context.language === 'zh';
    const title = zh ? '批准命令规则变更' : 'Approve command rule change';
    if (typeof confirm !== 'function' || await confirm(title, JSON.stringify({action, scope: args.scope, ...rule}, null, 2)) !== true)
      throw new Error(zh ? '未批准命令规则变更。' : 'Command rule change was not approved.');
  }
  return changeCommandRule(action, {scope: args.scope, ...rule}, context);
}
