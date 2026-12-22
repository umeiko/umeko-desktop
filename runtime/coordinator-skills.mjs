// Global coordinators have an explicit, default-empty Skill loadout. Never
// discover a user's normal Pi/project resources or execute imported modules.
import { existsSync, lstatSync, realpathSync, readFileSync, opendirSync, openSync, readSync, closeSync, fstatSync } from 'node:fs';
import { basename, dirname, join, relative, isAbsolute } from 'node:path';
import { Type } from 'typebox';
import { CORE_TOOLS } from './session-capabilities.mjs';
import { coordinatorNativeTools } from './umeko-control.mjs';

export const validSkillId = id => typeof id === 'string' && /^(builtin|imported):[^/\\\0:]{1,160}$/.test(id)
  && !['.', '..'].includes(id.slice(id.indexOf(':') + 1));
const inside = (path, root) => { const part = relative(root, path); return part && !part.startsWith('..' + '/') && !part.startsWith('..' + '\\') && part !== '..' && !isAbsolute(part); };
function skillFile(root, name) {
  try {
    if (!root) return;
    const base = realpathSync(root), folder = join(base, name), file = join(folder, 'SKILL.md');
    if (lstatSync(folder).isSymbolicLink() || lstatSync(file).isSymbolicLink() || !inside(realpathSync(file), base)) return;
    const info = lstatSync(file);
    if (info.isFile() && info.size <= 64 * 1024) return realpathSync(file);
  } catch {}
}
export function coordinatorSkillPaths(input) {
  if (Array.isArray(input.cowork?.skillPaths)) {
    return [...new Set(input.cowork.skillPaths)].slice(0, 32).flatMap(path => {
      if (typeof path !== 'string' || !isAbsolute(path) || !/\.md$/i.test(path)) return [];
      try {
        const info = lstatSync(path);
        return info.isFile() && info.size <= 64 * 1024 ? [realpathSync(path)] : [];
      } catch { return []; }
    });
  }
  if (!input.globalCoordinator || !Array.isArray(input.coordinatorSkills)) return [];
  const roots = input.coordinatorSkillRoots || {}, paths = [];
  for (const id of [...new Set(input.coordinatorSkills)].slice(0, 32)) {
    if (!validSkillId(id)) continue;
    const [source, name] = id.split(':');
    const file = skillFile(roots[source], name);
    if (file) paths.push(file);
  }
  return paths;
}
export function createCoordinatorSkills(input) {
  // Pi retains the additionalSkillPaths array across reloads.
  const paths = coordinatorSkillPaths(input);
  const refresh = () => paths.splice(0, paths.length, ...coordinatorSkillPaths(input));
  return {
    paths, refresh,
    resourceOptions: { noSkills: true, additionalSkillPaths: paths,
      skillsOverride: result => ({ ...result, skills: result.skills.filter(skill => paths.includes(skill.filePath)) }) },
    extension(pi) {
      // An explicitly enabled native reader has Pi's normal file/image support.
      if (coordinatorNativeTools(input.coordinatorTools).includes('read')) return;
      const roots = paths.filter(path => basename(path) === 'SKILL.md').map(dirname);
      // Override Pi's broad reader even if all selected folders disappeared.
      pi.registerTool({ name: 'read', label: '读取 Skill', exposure: 'direct',
        description: 'Read text files inside the explicitly enabled Skill files and directories. Other files require enabling the native read tool in the agent settings.',
        parameters: Type.Object({path: Type.String({minLength:1,maxLength:4096}), offset: Type.Optional(Type.Integer({minimum:1})), limit: Type.Optional(Type.Integer({minimum:1,maximum:500}))}),
        execute: async (_id, args) => {
          let fd;
          try {
            const target = realpathSync(args.path);
            if (!paths.includes(target) && !roots.some(root => inside(target, root))) throw new Error('只能读取当前智能体已启用的 Skill 文件');
            if (!lstatSync(target).isFile()) throw new Error('请选择 Skill 内的文本文件');
            fd = openSync(target, 'r');
            const info = fstatSync(fd);
            if (!info.isFile() || info.size > 256 * 1024) throw new Error('Skill 文本文件超过 256 KiB 限制');
            const buffer = Buffer.alloc(info.size), count = readSync(fd, buffer, 0, buffer.length, 0);
            if (buffer.subarray(0,count).includes(0)) throw new Error('仅支持读取 Skill 文本文件');
            const lines = buffer.subarray(0,count).toString('utf8').split(/\r?\n/), start = Math.max(0,(args.offset || 1)-1);
            return {content:[{type:'text',text:lines.slice(start,start + Math.min(args.limit || 500,500)).join('\n') || '(empty)'}]};
          } catch(error) { return {content:[{type:'text',text:error.message}],isError:true}; }
          finally { if (fd !== undefined) closeSync(fd); }
        },
      });
    },
  };
}

export function coordinatorSkillCatalog(Pi, input) {
  const roots = input.coordinatorSkillRoots || {}, skills = [];
  let bytes = 0, truncated = false;
  let descriptions = {};
  try { descriptions = JSON.parse(readFileSync(join(roots.builtin,'descriptions.json'),'utf8')); } catch {}
  for (const source of ['builtin','imported']) {
    const root = roots[source]; if (!root || !existsSync(root)) continue;
    const directory = opendirSync(root);
    try { let count=0;
    for (let entry; (entry=directory.readSync());) {
      if (++count > 2000 || skills.length >= 512) {truncated=true;break;}
      if (!entry.isDirectory() || entry.isSymbolicLink() || entry.name.startsWith('.')) continue;
      const id = source + ':' + entry.name;
      if (!validSkillId(id)) continue;
      const file = skillFile(root,entry.name); if (!file) continue;
      const loaded = Pi.loadSkills({cwd:input.cwd, agentDir:input.agentDir, skillPaths:[file], includeDefaults:false});
      const skill = loaded.skills.find(row => row.filePath === file);
      const row={id,name:skill?.name || entry.name,description:skill?.description || '',
        descriptions:source === 'builtin' ? descriptions[entry.name] || {} : {}, source, path:file, valid:!!skill};
      const size=Buffer.byteLength(JSON.stringify(row));
      if(bytes+size>150*1024){truncated=true;break;}bytes+=size;skills.push(row);
    }
    } finally {directory.closeSync();}
  }
  return {ok:true,truncated,skills:skills.sort((a,b)=>a.source.localeCompare(b.source) || a.name.localeCompare(b.name))};
}

if (import.meta.main) {
  try {
    process.env.PI_OFFLINE = '1';
    let raw = ''; for await (const chunk of process.stdin) raw += chunk;
    const input = JSON.parse(raw);
    const Pi = await import('@earendil-works/pi-coding-agent');
    const value = input.action === 'validateText'
      ? await (await import('./skills.mjs')).validateSkillDocuments(input.documents)
      : coordinatorSkillCatalog(Pi,input);
    process.stdout.write(JSON.stringify(value)+'\n');
  } catch(error) { process.stdout.write(JSON.stringify({ok:false,error:error.message})+'\n'); process.exitCode=1; }
}

// Only the coordinator's native super_agent tool can call this. Host changes
// are durable, while reload and compaction belong to this exact Pi session.
export async function manageCoordinator({Pi, input, session, run, request, args, signal, isExternalIm}) {
  if (isExternalIm || input.imChannel || run?.imExternal) throw new Error('External IM cannot manage the coordinator');
  const {action} = args;
  if (!input.globalCoordinator || !run || run.cancelled || signal?.aborted)
    throw new Error('全局智能体回合已结束');
  if (run.refreshCount >= 8 && action !== 'self_status')
    throw new Error('本轮配置已多次刷新，请停止重复调用并向用户报告当前状态');
  if (action === 'compact' || action === 'reload') {
    if (Object.keys(args).some(key => key !== 'action' && !(action === 'compact' && key === 'instructions')))
      throw new Error('只允许操作当前全局智能体会话');
  }
  const cwd = session.sessionManager.getCwd();
  const availableTools = () => {
    const installed = new Set(session.getAllTools().map(t => t.name));
    return CORE_TOOLS.filter(name => installed.has(name) && !input.blockedTools?.includes(name));
  };
  if (action === 'mount') {
    for (const id of args.skills || []) {
      const [file] = coordinatorSkillPaths({...input, coordinatorSkills:[id]});
      if (!file || !Pi.loadSkills({cwd, agentDir:input.agentDir, skillPaths:[file], includeDefaults:false})
          .skills.some(skill => skill.filePath === file)) throw new Error('Skill 不可用，请先调用 self_status');
    }
    const native = availableTools();
    if (args.tools?.some(name => !native.includes(name)))
      throw new Error('该原生工具在当前会话不可用');
  }
  const status = action === 'compact' || action === 'reload' ? {} : await request(args, signal);
  if (status.ok === false) return status;
  if (action === 'self_status') {
    const {skills, truncated} = coordinatorSkillCatalog(Pi, {...input, cwd});
    return {...status, ...activeCoordinatorState(session, input), context:session.getContextUsage(),
      availableTools:availableTools(),
      availableSkills:skills.filter(s => s.valid).map(s => ({id:s.id, description:s.description.slice(0,120)})), truncated};
  }
  if (run.cancelled || signal?.aborted) throw new Error('本轮已取消');
  if (['mount', 'unmount'].includes(action) && !run.refresh &&
      JSON.stringify(input.coordinatorTools) === JSON.stringify(status.tools) &&
      JSON.stringify(input.coordinatorSkills) === JSON.stringify(status.skills)) return {...status, status:'unchanged'};
  // One tool batch can include several edits. Reload the latest host selection
  // once, after Pi has persisted every tool result, and never abort a live turn.
  const pending = run.refresh ??= {session, actions:[]};
  pending.actions.push(action);
  if (action === 'compact') pending.compact = args.instructions || '';
  else pending.reload = true;
  return {...status, status:'queued', message:'Wait for the runtime result before reporting success.'};
}

export function activeCoordinatorState(session, input) {
  const files = new Set(session.resourceLoader.getSkills().skills.map(row => row.filePath));
  return {activeTools:session.getActiveToolNames(), skillOnlyRead:!input.coordinatorTools.includes('read') && files.size > 0,
    loadedSkills:input.coordinatorSkills.filter(id => files.has(coordinatorSkillPaths({...input, coordinatorSkills:[id]})[0]))};
}
