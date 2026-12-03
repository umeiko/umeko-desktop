// Desktop commands always use the loaded Pi runtime and its actual configuration.
import { readFileSync, existsSync, mkdirSync, writeFileSync, renameSync, mkdtempSync, rmSync } from 'node:fs';
import { basename, dirname, join, resolve, delimiter, matchesGlob } from 'node:path';
import { tmpdir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { UMEKO_TOOL, umekoHelp } from './umeko-control.mjs';
import { installPackage } from './package-install.mjs';
import { effectiveProfile } from './session-capabilities.mjs';

export const DESKTOP_PI_PROMPT = 'For Pi/MCP/extension management and slash commands, use umeko_desktop with operation pi.run and arguments.command. It targets the Pi embedded in Umeko Desktop. Use pi.run with /help for the available commands. Report queued commands as queued until completion.';

export function piCommandsEnabled(input, settings) {
  if (input.globalCoordinator || input.pluginSessionPolicy) return false;
  if (input.cowork) return input.cowork.allowedTools?.includes(UMEKO_TOOL) === true;
  const tool = 'run_pi_command', extension = 'builtin:pi-commands';
  const profile = effectiveProfile(input.piCapabilities);
  if (profile.tools[tool] === false || input.blockedTools?.includes(tool)) return false;
  const override = profile.plugins[extension] ?? input.sessionExtensions?.[extension];
  if (typeof override === 'boolean') return override;

  // Respect the old built-in extension's native on-disk filters after removal.
  const matches = pattern => pattern.slice(1) === extension ||
    (pattern.startsWith('!') && matchesGlob(extension, pattern.slice(1)));
  const project = (settings?.getProjectSettings().extensions || [])
    .findLast(pattern => /^[!+-]/.test(pattern) && matches(pattern));
  if (project !== undefined) return project.startsWith('+');
  const global = settings?.getGlobalSettings().extensions || [];
  return !global.includes('-' + extension) &&
    (global.includes('+' + extension) || !global.some(pattern => pattern.startsWith('!') && matches(pattern)));
}

// Parse quoted arguments without evaluating a shell, substitutions or pipelines.
export function commandWords(text) {
  if (typeof text !== 'string' || !text.trim() || text.length > 16384 || /[\0\r\n]/.test(text)) throw new Error('请输入一条 Pi 命令');
  const words = []; let word = '', quote = '', started = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote) {
      if (c === quote) quote = '';
      else if (c === '\\' && quote === '"' && ['"', '\\'].includes(text[i + 1])) word += text[++i];
      else word += c;
      started = true;
    } else if (c === '"' || c === "'") { quote = c; started = true; }
    else if (/\s/.test(c)) { if (started) { words.push(word); word = ''; started = false; } }
    else if (/[;&|<>`]/.test(c) || c === '$' && text[i + 1] === '(') throw new Error('只接受 Pi 命令，不执行 Shell 组合或替换');
    else if (c === '\\' && /[\s'"\\]/.test(text[i + 1] || '')) { word += text[++i]; started = true; }
    else { word += c; started = true; }
  }
  if (quote) throw new Error('命令中的引号没有闭合');
  if (started) words.push(word);
  return words;
}

function scopedMcpArgs(words, local) {
  const result = []; let positional = 0;
  const takesValue = new Set(['--url','--env','--cwd','--header','--bearer-token-env-var','--oauth-client-id','--oauth-client-secret','--oauth-callback-port','--oauth-client-name','--oauth-client-registration','--exposure','--description']);
  for (let i = 0; i < words.length; i++) {
    const word = words[i];
    if (word === '--' || positional >= 2) { result.push(...words.slice(i)); break; }
    if (word === '--local' || word === '-l') continue;
    result.push(word);
    if (takesValue.has(word)) { if (i + 1 < words.length) result.push(words[++i]); }
    else if (!word.startsWith('-')) positional++;
  }
  return local === undefined ? words : [...(local ? ['--local'] : []), ...result];
}

async function mcpModules() {
  const entry = import.meta.resolve('@earendil-works/pi-coding-agent');
  const [cli, config, schema, json] = await Promise.all([
    import(new URL('./extensions/mcp/cli.js', entry)),
    import(new URL('./extensions/mcp/config.js', entry)),
    import(new URL('./core/mcp-servers.js', entry)),
    import(new URL('./utils/json.js', entry)),
  ]);
  return { ...cli, ...config, ...schema, ...json };
}

const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const serverName = /^[A-Za-z0-9_-]+$/;
const envReference = /\$\{([A-Za-z_][A-Za-z0-9_]*)\}/g;
const literalValue = value => typeof value === 'string' && value.replace(envReference, '').replace(/^Bearer\s*/i, '').trim();
const recordValues = value => isObject(value) ? Object.values(value) : [];

export function redactMcpDiagnostic(message, entries) {
  let safe = String(message || '');
  const values = entries.flatMap(({config}) => [...recordValues(config.env), ...recordValues(config.headers), config.oauth?.clientSecret]);
  const privateValues = new Set(values.filter(value => typeof value === 'string').flatMap(value => {
    const resolved = value.replace(envReference, (reference, key) => process.env[key] || reference);
    return [value, resolved, resolved.replace(/^Bearer\s+/i, '')];
  }));
  for (const value of [...privateValues].sort((left, right) => right.length - left.length)) {
    if (value && !/^\$\{\w+\}$/.test(value)) safe = safe.split(value).join('••••');
  }
  return safe.replace(/https?:\/\/[^\s"'<>]+/gi, url => url.replace(/(^https?:\/\/)[^/@\s]+@/i, '$1••••@').replace(/[?#].*$/, '?••••'));
}

class McpInputError extends Error {
  constructor(issue) {
    super(issue.details || issue.code);
    this.issue = issue;
  }
}

const invalidMcp = (code, values = {}) => { throw new McpInputError({code, ...values}); };

function suggestedMcpName(config) {
  if (typeof config.url === 'string') {
    try { return new URL(config.url).hostname.split('.').find(part => !['mcp', 'www'].includes(part)) || ''; }
    catch { return ''; }
  }
  const args = Array.isArray(config.args) ? config.args.filter(arg => typeof arg === 'string') : [];
  const executable = typeof config.command === 'string' ? basename(config.command).replace(/\.(exe|cmd)$/i, '') : '';
  const source = ['npx', 'uvx'].includes(executable) ? args.find(arg => !arg.startsWith('-')) : executable;
  return (source || '').split('/').at(-1).split(/@|==/)[0].replace(/^server-/, '').replace(/-mcp$/, '').replace(/[^A-Za-z0-9_-]/g, '-');
}

function pastedJson(text, stripJsonComments) {
  const fragment = /^\s*"(?:[^"\\]|\\.)*"\s*:/.test(text);
  const json = fragment ? '{' + text + '}' : text;
  // Preserve line offsets for leading comments and block comments.
  const clean = stripJsonComments(json.replace(/"(?:\\.|[^"\\])*"|\/\*[\s\S]*?\*\//g,
    value => value.startsWith('"') ? value : value.replace(/[^\r\n]/g, ' ')));
  try { return JSON.parse(clean); }
  catch (error) {
    const offset = / at position (\d+)/.exec(error.message)?.[1];
    const lines = clean.slice(0, offset === undefined ? clean.length : Number(offset)).split('\n');
    invalidMcp('syntax', { line: lines.length, column: Math.max(1, lines.at(-1).length + 1 - Number(fragment && lines.length === 1)),
      details: error.message.startsWith('Unexpected end') ? 'Unexpected end of JSON input' : 'Invalid JSON' });
  }
}

function openCodeServer(value) {
  if (!isObject(value)) return value;
  const { type, command, environment, headers, enabled, timeout, ...rest } = value;
  const convert = record => Object.fromEntries(Object.entries(record).map(([name, item]) => [name,
    typeof item === 'string' ? item.replace(/\{env:([A-Za-z_][A-Za-z0-9_]*)\}/g, (_, key) => '${' + key + '}') : item]));
  if (type !== 'local' && type !== 'remote') return value;
  return { ...rest, ...(enabled === undefined ? {} : { enabled }),
    ...(timeout === undefined ? {} : { timeout: typeof timeout === 'number' ? timeout / 1000 : timeout }),
    ...(type === 'local' ? { command: Array.isArray(command) ? command[0] : command,
      ...(Array.isArray(command) ? { args: command.slice(1).map(arg => typeof arg === 'string' ? convert({arg}).arg : arg) } : {}),
      ...(environment === undefined ? {} : { env: isObject(environment) ? convert(environment) : environment }) }
      : headers === undefined ? {} : { headers: isObject(headers) ? convert(headers) : headers }) };
}

async function parsePastedMcp(input, modules) {
  const text = input.text.replace(/^\uFEFF/, '');
  if (/^\s*(?:pi\s+)?mcp\s+add(?:\s|$)/.test(text)) {
    const temp = mkdtempSync(join(tmpdir(), 'umeko-mcp-command-'));
    const usage = 'pi mcp add <server> [options] (--url <url> | -- <command> [args...])';
    try {
      let words;
      try { words = commandWords(text.trim()); }
      catch (error) { invalidMcp('command', { details: error.message }); }
      if (words[0] === 'pi') words.shift();
      const code = await modules.runMcpCommand(words.slice(1, 2).concat(scopedMcpArgs(words.slice(2), false)), {
        cwd: temp, agentDir: temp, log: () => {}, error: () => {},
      });
      if (code) invalidMcp('command', { details: usage });
      return JSON.parse(readFileSync(join(temp, 'mcp.json'), 'utf8')).mcpServers;
    } finally { rmSync(temp, { recursive: true, force: true }); }
  }
  const parsed = pastedJson(text, modules.stripJsonComments);
  if (!isObject(parsed)) invalidMcp('shape');
  if (Object.hasOwn(parsed, 'mcpServers')) return parsed.mcpServers;
  if (Object.hasOwn(parsed, 'servers')) return parsed.servers;
  if (Object.hasOwn(parsed, 'mcp')) return isObject(parsed.mcp)
    ? Object.fromEntries(Object.entries(parsed.mcp).map(([name, config]) => [name, openCodeServer(config)])) : parsed.mcp;
  if ((Object.hasOwn(parsed, 'command') && !isObject(parsed.command)) || (Object.hasOwn(parsed, 'url') && !isObject(parsed.url)) ||
      typeof parsed.type === 'string' || Array.isArray(parsed.args)) {
    if (!input.name) invalidMcp('name-required', { suggestion: suggestedMcpName(parsed) });
    return { [input.name]: parsed };
  }
  return parsed;
}

function readMcpTarget(path) {
  if (!path || !existsSync(path)) return { raw: null, config: {} };
  const raw = readFileSync(path, 'utf8');
  let config;
  try { config = JSON.parse(raw.replace(/^\uFEFF/, '')); }
  catch { invalidMcp('existing-config', { path, details: 'Invalid JSON' }); }
  if (!isObject(config) || Object.hasOwn(config, 'mcpServers') && !isObject(config.mcpServers))
    invalidMcp('existing-config', { path, details: 'mcpServers / JSON object' });
  return { raw, config };
}

export async function checkMergedMcp(global, project, paths) {
  const entry = import.meta.resolve('@earendil-works/pi-coding-agent');
  const { loadMcpConfig } = await import(new URL('./extensions/mcp/config.js', entry));
  const temp = mkdtempSync(join(tmpdir(), 'umeko-mcp-check-'));
  try {
    const agentDir = join(temp, 'agent'), cwd = join(temp, 'project');
    mkdirSync(agentDir, { recursive: true });
    mkdirSync(join(cwd, '.pi'), { recursive: true });
    writeFileSync(join(agentDir, 'mcp.json'), global, { mode: 0o600 });
    writeFileSync(join(cwd, '.pi/mcp.json'), project, { mode: 0o600 });
    const { errors } = loadMcpConfig({ agentDir, cwd, projectTrusted: true });
    if (errors.length) {
      const globalFile = join(agentDir, 'mcp.json'), projectFile = join(cwd, '.pi/mcp.json');
      const path = paths && (errors[0].includes(projectFile) ? paths.project : errors[0].includes(globalFile) ? paths.global : paths.target);
      const details = errors.map(error => error.includes('Unexpected') || error.includes('JSON at position')
        ? 'Invalid JSON' : error.replaceAll(globalFile, paths?.global || 'mcp.json').replaceAll(projectFile, paths?.project || '.pi/mcp.json')).join('\n');
      invalidMcp(path ? 'existing-config' : 'merged-config', { path, details });
    }
  } finally { rmSync(temp, { recursive: true, force: true }); }
}

function writeMcpTarget(path, next) {
  mkdirSync(dirname(path), { recursive: true });
  const temporary = path + '.' + randomUUID() + '.tmp';
  try {
    writeFileSync(temporary, JSON.stringify(next, null, 2) + '\n', { mode: 0o600 });
    renameSync(temporary, path);
  } finally { rmSync(temporary, { force: true }); }
}

export async function removeMcpFromInput(input) {
  if (typeof input.name !== 'string' || !serverName.test(input.name)) invalidMcp('shape');
  const globalPath = join(resolve(input.agentDir), 'mcp.json');
  const projectPath = input.workspace === false ? null : join(resolve(input.cwd), '.pi/mcp.json');
  if (input.local && !projectPath) invalidMcp('workspace');
  const global = readMcpTarget(globalPath), project = readMcpTarget(projectPath);
  const target = input.local ? project : global;
  const path = input.local ? projectPath : globalPath;
  if (!Object.hasOwn(target.config.mcpServers || {}, input.name)) invalidMcp('changed');
  const servers = { ...target.config.mcpServers };
  delete servers[input.name];
  const next = { ...target.config, mcpServers: servers };
  await checkMergedMcp(JSON.stringify(input.local ? global.config : next), JSON.stringify(input.local ? next : project.config),
    { global: globalPath, project: projectPath, target: path });
  if (global.raw !== readMcpTarget(globalPath).raw || project.raw !== readMcpTarget(projectPath).raw) invalidMcp('changed');
  writeMcpTarget(path, next);
  return { path };
}

export async function addMcpFromInput(input, prepare) {
  if (typeof input.text !== 'string' || !input.text.trim() || input.text.length > 1000000) invalidMcp('shape');
  const modules = await mcpModules();
  const { validateMcpServerConfig } = modules;
  const cwd = resolve(input.cwd), agentDir = resolve(input.agentDir);
  if (input.local && !existsSync(cwd)) invalidMcp('workspace');
  const path = input.local ? join(cwd, '.pi/mcp.json') : join(agentDir, 'mcp.json');
  const text = input.text.trim();
  if (!input.jsonOnly) return importMcpServers(input, modules, path, cwd, agentDir, prepare);
  if (!text.startsWith('{')) throw new Error('请粘贴 MCP 服务器 JSON / Paste MCP server JSON');
  const parsed = JSON.parse(text), servers = parsed.mcpServers ?? parsed;
  if (!isObject(servers) || !Object.keys(servers).length) throw new Error('JSON 中需要包含具名的 mcpServers 配置');
  const validated = {};
  for (const [name, value] of Object.entries(servers)) {
    const server = validateMcpServerConfig(name, value);
    if (typeof server === 'string') throw new Error(server);
    Object.defineProperty(validated, name, { value: server, enumerable: true });
  }
  const previous = existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : {};
  if (!previous || typeof previous !== 'object' || Array.isArray(previous) || previous.mcpServers && (typeof previous.mcpServers !== 'object' || Array.isArray(previous.mcpServers))) throw new Error('现有 MCP 配置格式无效，请先修复');
  const next = { ...previous, mcpServers: { ...(previous.mcpServers || {}), ...validated } };
  if (input.jsonOnly) {
    const { mcpNamespace } = await import('@earendil-works/pi-mcp');
    const names = Object.keys(next.mcpServers);
    if (names.length > 16) throw new Error('此 Coworker 大类最多配置 16 个 MCP 服务器');
    if (new Set(names.map(mcpNamespace)).size !== names.length) throw new Error('MCP 服务器名称冲突（连字符和下划线会映射为同一名称）');
  }
  writeMcpTarget(path, next);
  return { path, message: `已添加 ${Object.keys(validated).length} 个 MCP 服务器` };
}

async function importMcpServers(input, modules, path, cwd, agentDir, prepare) {
  const { mcpNamespace } = await import('@earendil-works/pi-mcp');
  const servers = await parsePastedMcp(input, modules);
  if (!isObject(servers) || !Object.keys(servers).length) invalidMcp('shape');
  const count = Object.keys(servers).length;
  if (count > 16) invalidMcp('server-limit', { count });
  const globalPath = join(agentDir, 'mcp.json');
  const projectPath = input.workspace === false ? null : join(cwd, '.pi/mcp.json');
  const global = readMcpTarget(globalPath), project = readMcpTarget(projectPath);
  const snapshot = [global.raw, project.raw];
  if (input.snapshot && snapshot.some((raw, index) => raw !== input.snapshot[index])) invalidMcp('changed');
  const target = input.local ? project.config : global.config;
  const other = input.local ? global.config : project.config;
  const names = [...Object.keys(target.mcpServers || {}), ...Object.keys(other.mcpServers || {}), ...Object.keys(servers)];
  const issues = [], conflicts = [], entries = [];
  const validated = Object.fromEntries(Object.entries(servers).map(([name, value]) => {
    if (!serverName.test(name)) invalidMcp('name', {name});
    if (!isObject(value)) invalidMcp('field-type', { name, field: name, type: 'object' });
    if (/\$\{input:[^}]+\}/.test(JSON.stringify(value))) invalidMcp('vscode-input');
    if (value?.type === 'sse') invalidMcp('sse', {name});
    for (const field of ['command', 'url', 'type']) {
      if (Object.hasOwn(value, field) && typeof value[field] !== 'string') invalidMcp('field-type', { name, field, type: 'string' });
    }
    if (!value.command && !value.url) invalidMcp('transport', {name});
    if (typeof value.command === 'string' && /\s/.test(value.command) &&
        !/^(?:[A-Za-z]:[\\/]|[\\/]|~[\\/]).+\.(?:exe|cmd|bat|com)$/i.test(value.command)) invalidMcp('command-args', {name});
    const config = modules.validateMcpServerConfig(name, value);
    if (typeof config === 'string') {
      const [match, field, expected] = /([\w.]+) must (?:be (?:a[n]? )?|map names to )(non-empty string|positive number|port number|array of strings|boolean|object|strings?)/.exec(config) || [];
      const type = { 'non-empty string': 'string', 'positive number': 'number', 'port number': 'number',
        'array of strings': 'strings', 'strings': 'object' }[expected] || expected;
      if (match) invalidMcp('field-type', { name, field, type });
      invalidMcp('unavailable', { details: redactMcpDiagnostic(config, [{ config: value }]) });
    }
    const clash = names.find(other => other !== name && mcpNamespace(other) === mcpNamespace(name));
    if (clash) invalidMcp('namespace', {name, existing: clash});
    if (Object.hasOwn(target.mcpServers || {}, name)) conflicts.push({name, before: target.mcpServers[name]});
    if (Object.hasOwn(other.mcpServers || {}, name)) issues.push({code: 'shadow', name});
    if (name.length > 32) issues.push({code: 'name-length', name});
    const literals = [...recordValues(config.env), ...recordValues(config.headers), config.oauth?.clientSecret].map(literalValue).filter(Boolean);
    if (literals.some(value => value.length >= 16)) {
      issues.push({code: 'literal-secret', name});
      if (input.local) issues.push({code: 'project-secret', name});
    }
    for (const variable of new Set([...JSON.stringify(config).matchAll(envReference)].map(match => match[1]))) {
      if (!Object.hasOwn(process.env, variable) || /^NODE_|^(HTTP|HTTPS|ALL)_PROXY$|_(AK|SK|SECRET_KEY|SECURITY_TOKEN)$/i.test(variable))
        invalidMcp('missing-env', {variable});
    }
    entries.push({ name, config, scope: input.local ? 'project' : 'global', source: path });
    return [name, config];
  }));
  const next = { ...target, mcpServers: { ...target.mcpServers, ...validated } };
  await checkMergedMcp(JSON.stringify(input.local ? global.config : next), JSON.stringify(input.local ? next : project.config),
    { global: globalPath, project: projectPath, target: path });
  if (input.check) return { path, issues, conflicts, entries, snapshot };
  if (conflicts.length && !input.replace) invalidMcp(input.local ? 'duplicate-project' : 'duplicate-global', {name: conflicts[0].name});
  await prepare?.(entries);
  if (snapshot[0] !== readMcpTarget(globalPath).raw || snapshot[1] !== readMcpTarget(projectPath).raw) invalidMcp('changed');
  writeMcpTarget(path, next);
  return { path, message: `已添加 ${entries.length} 个 MCP 服务器` };
}

export function createPiCommandController({ Pi, getRuntime, getConfig, reload, invokeSlash, notify, getSandbox }) {
  const pending = [];
  const info = () => {
    const session = getRuntime().session, manager = session.sessionManager;
    return { sessionId: manager.getSessionId(), sessionFile: manager.getSessionFile(), workspace: manager.getCwd(), agentDir: getConfig().agentDir };
  };
  const queue = (command, toolCallId) => {
    const sessionId = info().sessionId;
    if (!pending.some(item => item.command === command && item.sessionId === sessionId)) pending.push({ command, sessionId, toolCallId });
    return { ...info(), status: 'queued', command, message: '已排队，将在本轮回复结束后作用于当前 Pi 会话。' };
  };
  const help = () => ({
    ...umekoHelp(), ...info(),
    commands: [...new Set(['/help', '/session', '/reload', '/compact', '/name', '!<Bash command>',
      'pi install', 'pi remove', 'pi list', 'pi mcp',
      ...getRuntime().session.extensionRunner.getRegisteredCommands().map(command => '/' + command.name)])],
  });
  const slash = async command => {
    const session = getRuntime().session;
    const [name, ...rest] = commandWords(command), args = rest.join(' ');
    if (name === '/reload') { if (args) throw new Error('/reload 不接受参数'); await reload(session); return { message: '当前 Pi 已重新加载', ...info() }; }
    if (name === '/compact') { const result = await session.compact(args || undefined); return { message: '当前 Pi 上下文已压缩', tokensBefore: result?.tokensBefore, ...info() }; }
    if (name === '/name') { if (!args) return { name: session.sessionManager.getSessionName(), ...info() }; session.setSessionName(args); return { message: '会话名称已更新', ...info() }; }
    if (!session.extensionRunner.getCommand(name.slice(1))) throw new Error('当前内嵌 Pi 不支持此命令；使用 /help 查看可用命令。');
    return { ...await invokeSlash(command), ...info() };
  };
  const nativeCli = (args, signal) => new Promise((done, fail) => {
    const entry = import.meta.resolve('@earendil-works/pi-coding-agent');
    const context = info();
    const env = { ...process.env, PI_CODING_AGENT_DIR: context.agentDir, PI_SKIP_VERSION_CHECK: '1', NO_COLOR: '1', PATH: dirname(process.execPath) + delimiter + (process.env.PATH || '') };
    delete env.PI_OFFLINE;
    const child = spawn(process.execPath, [fileURLToPath(new URL('./cli.js', entry)), ...args], { cwd: context.workspace, env, windowsHide: true, signal, stdio: ['ignore','pipe','pipe'] });
    let output = '';
    const collect = data => { output = (output + data.toString()).slice(-24000); };
    child.stdout.on('data', collect); child.stderr.on('data', collect);
    child.on('error', fail);
    child.on('close', code => code === 0 ? done({ ...context, status: 'completed', output }) : fail(new Error(signal?.aborted ? 'Pi 操作已取消' : output || `Pi 命令未成功完成（${code}）`)));
  });
  const run = async (text, { signal, toolCallId, scope } = {}) => {
    if (signal?.aborted) throw new Error('Pi 操作已取消');
    let words = commandWords(text);
    if (words[0] === 'pi') words.shift();
    if (!words.length || ['help','--help','-h','/help'].includes(words[0])) return help();
    const session = getRuntime().session;
    if (words[0] === '/session') return { ...info(), contextUsage: session.getContextUsage() };
    if (words[0].startsWith('/')) {
      const name = words[0];
      if (!['/reload','/compact','/name'].includes(name) && !session.extensionRunner.getCommand(name.slice(1))) throw new Error('当前内嵌 Pi 不支持此命令；使用 /help 查看可用命令。');
      return session.isIdle ? slash(text.replace(/^\s*pi\s+/, '')) : queue(text.replace(/^\s*pi\s+/, ''), toolCallId);
    }
    const [action, ...args] = words;
    if (action === 'mcp') {
      const [operation, ...parameters] = args;
      if (['list','login','logout','reconnect'].includes(operation) || !operation) return run('/mcp' + (operation && operation !== 'list' ? ' ' + [operation, ...parameters].join(' ') : ''), { signal, toolCallId });
      if (!['add','remove'].includes(operation)) throw new Error('支持 pi mcp add/remove/list/login/logout/reconnect');
      const { runMcpCommand } = await mcpModules();
      const output = [], errors = [];
      const local = scope === undefined ? undefined : scope === 'project';
      if (getConfig().agent?.safeMode) throw new Error('请先在 Umeko 中关闭恢复模式，再修改 MCP 配置');
      const code = await runMcpCommand([operation, ...scopedMcpArgs(parameters, local)], { cwd: info().workspace, agentDir: info().agentDir, log: line => output.push(line), error: line => errors.push(line) });
      if (code) throw new Error(errors.join('\n') || 'MCP 命令未成功完成');
      if (signal?.aborted) throw new Error('Pi 操作已取消');
      const applied = session.isIdle ? await slash('/reload') : queue('/reload', toolCallId);
      return { ...info(), status: 'completed', output: output.join('\n'), reload: applied.status || 'completed' };
    }
    if (!['install','remove','uninstall','list'].includes(action)) throw new Error('支持 pi install/remove/list、pi mcp 和当前会话的斜杠命令；使用 /help 查看用法。');
    if (action === 'list') {
      if (args.length) throw new Error('用法：pi list');
      const settingsManager = Pi.SettingsManager.create(info().workspace, info().agentDir, { projectTrusted: !getConfig().agent?.safeMode });
      const manager = new Pi.DefaultPackageManager({ cwd: info().workspace, agentDir: info().agentDir, settingsManager });
      return { ...info(), packages: manager.listConfiguredPackages() };
    }
    if (getSandbox?.()?.enabled) throw new Error('The Windows sandbox blocks changing Pi packages from an Agent command. Manage packages in Agent settings.');
    if (getConfig().agent?.safeMode) throw new Error('请先在 Umeko 中关闭恢复模式，再修改 Pi 扩展');
    const local = scope === 'project' || scope === undefined && args.some(a => ['--local','-l'].includes(a));
    const sources = args.filter(a => !['--local','-l'].includes(a));
    if (sources.length !== 1 || !sources[0] || sources[0].startsWith('-')) throw new Error('一次操作一个 npm、Git 或本地扩展来源');
    const context=info();
    const result = action==='install' ? {...context,status:'completed',output:await installPackage({
      release:fileURLToPath(new URL('../../../../',import.meta.resolve('@earendil-works/pi-coding-agent'))),
      cwd:context.workspace,agentDir:context.agentDir,source:sources[0],local,
      caFile:getConfig().agent?.npmCafile || '',
    },{signal,onProgress:value=>notify(value.message)})} :
      await nativeCli([action === 'uninstall' ? 'remove' : action, sources[0], local ? '--approve' : '--no-approve', ...(local ? ['--local'] : [])], signal);
    if (signal?.aborted) throw new Error('Pi 操作已取消');
    const applied = session.isIdle ? await slash('/reload') : queue('/reload', toolCallId);
    return { ...result, reload: applied.status || 'completed' };
  };
  return {
    run,
    async flush() {
      const reports = [];
      while (pending.length) {
        const item = pending.shift();
        if (item.sessionId !== info().sessionId) { notify('Pi 命令未执行：原会话已经切换'); continue; }
        try {
          const result = await slash(item.command);
          getRuntime().session.sessionManager.appendCustomEntry('umeko-pi-command', { toolCallId: item.toolCallId, command: item.command, status: 'completed', result });
          reports.push({ command: item.command, status: 'completed', result });
          notify(result.message || `Pi ${item.command.split(' ')[0]} 已完成`);
        } catch (error) {
          getRuntime().session.sessionManager.appendCustomEntry('umeko-pi-command', { toolCallId: item.toolCallId, command: item.command, status: 'failed', message: error.message });
          reports.push({ command: item.command, status: 'failed', message: error.message });
          notify(`Pi 命令失败：${error.message}`);
        }
      }
      return reports;
    },
    clear() { pending.length = 0; },
  };
}

if (import.meta.main && process.argv.includes('--add-mcp')) {
  try {
    let raw = ''; for await (const chunk of process.stdin) raw += chunk;
    const input = JSON.parse(raw);
    const result = await addMcpFromInput(input);
    process.stdout.write(JSON.stringify({ ok: true, ...result }) + '\n');
  } catch (error) { process.stdout.write(JSON.stringify({ ok: false, error: error.message, issue: error.issue }) + '\n'); process.exitCode = 1; }
}
