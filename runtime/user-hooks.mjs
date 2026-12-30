// The desktop supplies approved identities. Only the native host opens hook
// files, evaluates matchers and starts shells. No command is built from event data.
import { execFile } from 'node:child_process';
import { resolve } from 'node:path';
import { validateToolCall } from '@earendil-works/pi-ai';
import { createToolCheck, childPermissionPolicy } from './tool-permissions.mjs';
import { blockedProcessCommand } from './process-guard.mjs';

const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const feedback = value => typeof value === 'string' ? value.trim().slice(0, 2000) : '';
const blocking = new Set(['UserPromptSubmit', 'PreToolUse', 'PreCompact']);

// Match the terminal credential rules before feedback enters any result or notice.
// Consume each value once, including an existing marker and any Bearer prefix.
const credential = new RegExp([
  /(https?:\/\/)[^\s/@]+(?=@)/.source,
  /([?&](?:api[_-]?key|key|token|access_token|refresh_token|secret)=)[^&\s"'<>]+/.source,
  String.raw`(\bbearer\s+|\b(?:x-api-key|api[_-]?key|(?:access[_-]?|refresh[_-]?)?token)["']?\s*` +
    /(?:=|:(?!\s*(?:\d{3}|expired|missing|invalid|required|unauthorized|forbidden)(?:[\s,;:)]|\.(?=\s|$)|$)))/.source +
    String.raw`\s*["']?(?:bearer\s+)?)(?:\[redacted\]|[^\s"'&,;}\]]+)`,
  /\bsk-[\w.-]+/.source,
].join('|'), 'gi');
const redactFeedback = text => text.replace(credential,
  (_, url, query, field) => (url || query || field || '') + '[redacted]');

export function hookHost(executable, request, signal) {
  // During shutdown reserve time inside the shared deadline for process
  // startup and Job Object cleanup, even for a handler that never reads stdin.
  const end = request.event?.name === 'SessionEnd';
  const input = JSON.stringify(end && request.action === 'run'
    ? {...request, timeoutMs:Math.max(1, request.timeoutMs - 150)} : request);
  if (Buffer.byteLength(input) > 4 * 1024 * 1024) throw Error('Hook input too large');
  return new Promise((done, fail) => {
    const live = request.action === 'run';
    const child = execFile(executable, [live ? '--hooks-live' : '--hooks'], {
      // Allow the host to reap its process group before the outer watchdog.
      windowsHide: true, timeout: request.timeoutMs + (end ? 0 : 750),
      maxBuffer: 4 * 1024 * 1024, signal:signal ?? undefined,
    }, (error, stdout) => {
      if (error) return fail(Error(error.killed ? 'Hook timed out' : error.message));
      try {
        const result = JSON.parse(stdout);
        if (result.error) throw Error(result.error);
        done(result);
      } catch (error) { fail(error); }
    });
    child.stdin.on('error', () => {}); // The exit callback owns early exits.
    // Keep the writer open for the lifetime of the bridge. EOF on a crash
    // tells the host to release the job or process group immediately.
    if (live) child.stdin.write(input + '\n');
    else child.stdin.end(input);
  });
}

function decision(result) {
  if (result.timedOut) throw Error('Hook timed out');
  if (result.code === 2) return {block: true, feedback: feedback(result.stderr) || 'Hook blocked the event'};
  if (result.code !== 0) throw Error(feedback(result.stderr) || 'Hook failed (' + result.code + ')');
  if (result.stdoutTruncated) throw Error('Truncated hook decision');
  if (!result.stdout.trim()) return {};
  const value = JSON.parse(result.stdout);
  if (!object(value) || Object.keys(value).some(key => !['feedback','block','continue','input','summary','text'].includes(key)) ||
      ['block','continue'].some(key => key in value && typeof value[key] !== 'boolean') ||
      ['feedback','summary','text'].some(key => key in value && typeof value[key] !== 'string') ||
      ('input' in value && (!object(value.input) || Object.hasOwn(value.input, '__proto__'))))
    throw Error('Invalid hook decision');
  return value;
}

export function eligibleForHooks(config, sideWorker) {
  return Boolean(config?.userHooks && !sideWorker && !config.externalPi && (!config.terminalOwned || config.userHooks.terminal === true) &&
    !config.pluginSessionPolicy && !config.imChannel && !config.globalCoordinator &&
    !config.sessionGroup && !config.remoteWorkspace && !config.agent?.safeMode && !process.env.UMEKO_HOOK_DEPTH);
}

export function createUserHooks({getConfig, getPolicy, getRun, shellPath, emit, checkAttachment, invoke = hookHost}) {
  const sessions = new Map();
  let lifetime = new AbortController();
  function cancel() {
    lifetime.abort();
    lifetime = new AbortController();
  }
  function extension(subagent = false) {
    return {name:'user-hooks', hidden:true, replaceable:false, factory(pi) {
      const policy = () => subagent ? childPermissionPolicy(getPolicy()) : getPolicy();
      const check = createToolCheck({getPolicy:policy, pi});
      let started = false, continued = false;
      const active = () => getRun()?.hooks && !getRun().cancelled;
      async function fire(name, ctx, fields = {}, signal = ctx.signal) {
        const config = getConfig();
        const output = {feedback:''};
        if (config?.terminal && (subagent || !['PostToolUse', 'Stop'].includes(name))) return output;
        if (!config?.sources.length || (!active() && name !== 'SessionEnd' && name !== 'PreCompact')) return output;
        const {workspace, executable, sources} = config;
        if (resolve(ctx.cwd) !== resolve(workspace)) return output;
        const event = {name, workspace, sessionId:ctx.sessionManager.getSessionId(), subagent, ...fields};
        const end = name === 'SessionEnd';
        signal = signal ? AbortSignal.any([signal, lifetime.signal]) : lifetime.signal;
        const deadline = end ? performance.now() + 1500 : Infinity;
        const budget = max => Math.min(max, Math.floor(deadline - performance.now()));
        const rows = [];
        function report(source, id, status, message) {
          message = feedback(message);
          if (name === 'PostToolUse') message = redactFeedback(message);
          rows.push({source, id, status, message});
          if (message) output.feedback = feedback([output.feedback, '[' + id + '] ' + message].filter(Boolean).join('\n'));
        }
        for (const {source, path, approved} of sources) {
          if (!Object.keys(approved).length) continue;
          const request = {workspace, source, path, event};
          let id = '';
          try {
            const inspectionMs = budget(5000);
            if (inspectionMs <= 0) break;
            const {hooks} = await invoke(executable, {...request, action:'inspect', timeoutMs:inspectionMs}, signal);
            for (const hook of hooks) {
              id = hook.id;
              if (!hook.matches || !hook.digest || approved[id] !== hook.digest) continue;
              if (policy().windowsSandbox?.enabled) throw Error('Shell hooks cannot run outside the Windows sandbox');
              const shell = hook.shell || 'bash';
              const blocked = blockedProcessCommand(hook.command, shell);
              if (blocked) throw Error(blocked);
              const gate = await check({toolName:shell, input:{command:hook.command}},
                end || name === 'PreCompact' ? {cwd:ctx.cwd, hasUI:false, isProjectTrusted:ctx.isProjectTrusted} : ctx);
              if (gate?.block) throw Error(gate.reason);
              signal.throwIfAborted();
              if (getConfig() !== config || policy().windowsSandbox?.enabled) throw Error('Hook approvals changed');
              const timeoutMs = budget(1000 * (hook.timeout ?? (name === 'UserPromptSubmit' ? 30 : 60))) - (end ? 50 : 0);
              if (timeoutMs <= 0 || (end && timeoutMs <= 150)) break;
              const result = await invoke(executable, {...request, action:'run', id, digest:hook.digest,
                shellPath:shellPath(shell, ctx), timeoutMs}, signal);
              const value = decision(result);
              if (value.block && blocking.has(name)) {
                report(source, id, 'blocked', value.feedback || 'Hook blocked the event');
                output.block = true;
                break;
              }
              if (name === 'PreToolUse' && value.input) {
                const rewritten = validateToolCall(pi.getAllTools(), {
                  name:event.toolName, arguments:{...event.input, ...value.input},
                });
                const attachment = checkAttachment?.(event.toolName, rewritten, ctx.cwd);
                if (attachment?.block) throw Error(attachment.reason);
                const commandShell = event.toolName === 'background_job' && rewritten.action === 'start'
                  ? (rewritten.shell || 'bash') : event.toolName;
                if (['bash','powershell'].includes(commandShell)) {
                  const reason = blockedProcessCommand(rewritten.command, commandShell);
                  if (reason) throw Error(reason);
                }
                // Pi passes this exact object to the tool. In particular,
                // apply_patch stores its validated targets by object identity.
                const input = fields.input;
                for (const key of Object.keys(input)) delete input[key];
                Object.assign(input, rewritten);
                const deny = await check({...fields, input}, ctx);
                if (deny?.block) throw Error(deny.reason);
                signal.throwIfAborted();
              }
              if (name === 'UserPromptSubmit' && value.text) output.text = event.text = value.text;
              if (name === 'PreCompact' && value.summary?.trim()) output.summary = feedback(value.summary);
              if (name === 'Stop' && (value.continue || value.block)) output.continue = true;
              report(source, id, value.block ? 'feedback' : 'ok', value.feedback);
            }
          } catch (error) {
            report(source, id || source, 'failed', error.message);
            if (blocking.has(name)) output.block = true;
          }
          if (output.block || signal?.aborted) break;
        }
        if (rows.length) emit({type:'hook_runs', rows});
        if (output.feedback && !end) emit({type:'notice', source:'user_hook', message:output.feedback});
        return output;
      }
      async function start(ctx) {
        if (started || !active()) return;
        started = true;
        await fire('SessionStart', ctx);
      }
      pi.on('session_start', async (_event, ctx) => {
        sessions.set(ctx.sessionManager.getSessionId(), {ctx, fire});
        await start(ctx);
      });
      pi.on('input', async (event, ctx) => {
        if (!active() || event.source === 'extension') return;
        await start(ctx); // A prewarmed session is inert until a real submission.
        const result = await fire('UserPromptSubmit', ctx, {text:event.text});
        if (result.block) return {action:'handled'};
        continued = false;
        if (result.text || result.feedback) return {action:'transform',
          text:[result.text || event.text, result.feedback].filter(Boolean).join('\n')};
      });
      pi.on('tool_call', async (event, ctx) => {
        if (!active() || !getConfig()?.sources.length) return;
        const original = {...event.input};
        const result = await fire('PreToolUse', ctx, {toolName:event.toolName, input:event.input});
        if (result.block) {
          for (const key of Object.keys(event.input)) delete event.input[key];
          Object.assign(event.input, original);
          return {block:true, reason:result.feedback};
        }
      });
      pi.on('tool_result', async (event, ctx) => {
        if (!active() || !getConfig()?.sources.length) return;
        const result = await fire('PostToolUse', ctx, {toolName:event.toolName, input:event.input,
          isError:event.isError, content:event.content.filter(part => part.type === 'text'), structuredContent:event.structuredContent});
        if (result.feedback) return {content:[...event.content,{type:'text',text:result.feedback,umekoHookFeedback:true}],
          structuredContent:event.structuredContent};
      });
      pi.on('agent_before_settle', async (event, ctx) => {
        if (event.outcome !== 'completed' || continued || event.continue || !active() || !getConfig()?.sources.length) return;
        const last = event.context.contextMessages.findLast(message => message.role === 'assistant');
        const result = await fire('Stop', ctx, {text:last?.content?.filter?.(part => part.type === 'text').map(p => p.text).join('\n')});
        if (!result.continue || !active()) return;
        continued = true;
        return {continue:true, entries:[{type:'custom_message', customType:'user-hook',
          content:result.feedback || 'Continue as requested by the Stop hook.', display:true}]};
      });
      pi.on('session_shutdown', async (event, ctx) => {
        sessions.delete(ctx.sessionManager.getSessionId());
        if (started) await fire('SessionEnd', ctx, {reason:event.reason}, null);
      });
    }};
  }
  async function beforeCompact(session, {preparation, reason, customInstructions, signal}) {
    const handlers = sessions.get(session.sessionManager.getSessionId());
    if (!handlers || !getRun()?.hooks) return;
    const {tokensBefore, firstKeptEntryId} = preparation;
    const result = await handlers.fire('PreCompact', handlers.ctx, {reason, customInstructions, tokensBefore}, signal);
    if (result.block) throw Error(result.feedback);
    if (result.summary) return {summary:result.summary, tokensBefore, firstKeptEntryId};
  }
  return {extension, beforeCompact, cancel};
}
