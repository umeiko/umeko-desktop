// One desktop tool; detailed instructions are loaded from the bundled docs on demand.
import { visibleText } from './visible-text.mjs';
import { Type } from 'typebox';
import { fileURLToPath } from 'node:url';
import { randomUUID } from 'node:crypto';
import { prepareDocumentation } from './umeko-documents.mjs';
import { ANALYZE_IMAGE } from './auxiliary-vision.mjs';
import { CORE_TOOLS } from './session-capabilities.mjs';
import { commandRuleOperation, isCommandRuleOperation } from './tool-permissions.mjs';

export const SUPER_AGENT = 'super_agent';
const SELF_ACTIONS = ['self_status', 'create_skill', 'mount', 'unmount', 'compact', 'reload'];
export const UMEKO_TOOL = 'umeko_desktop';
export const SEND_TO_USER = 'send_to_user';
export const SOUL_NOTE = 'soul_note';
export const REMINDER = 'reminder';
export const REPLY_TO_GROUPCHAT = 'reply_to_groupchat';
export const SUBMIT_TO_CHATGROUP = 'submit_to_chatgroup';
export const coordinatorNativeTools = value => Array.isArray(value)
  ? [...new Set(value.filter(name => CORE_TOOLS.includes(name)))] : [];
let instanceDocs;
export const umekoDocs = () => instanceDocs?.docsRoot || fileURLToPath(new URL('./umeko-docs/', import.meta.url));
export const umekoHelp = () => ({...(instanceDocs || { docsRoot: umekoDocs(), entry: fileURLToPath(new URL('./umeko-docs/README.md', import.meta.url)) }),
  topics:{database:'database.md',cowork:'cowork.md','computer-use':'computer-use.md','local-capabilities':'local-capabilities.md',plugins:'plugins.md',provider:'provider-plugins.md',speech:'speech-engine.md',generation:'generation-providers.md',settings:'settings.md',themes:'themes.md',widget:'widget-plugins.md',agents:'global-agents.md',sessions:'sessions.md',troubleshooting:'sessions.md',command_rules:'command-rules.md',hooks:'hooks.md'}});
export function configureUmekoDocs(options) { instanceDocs = prepareDocumentation(options); }
export const UMEKO_PROMPT = 'Umeko owns providers, credentials, themes, desktop settings, projects and chats; Pi provider configuration does not apply. For a task with a matching registered tool, use that tool directly with its published parameters. Use super_agent for asynchronous delegation between desktop sessions and Super Agents (全局智能体). For a final answer from another ordinary session you can also use umeko_desktop sessions.send, sessions.status and sessions.result. Use umeko_desktop help for desktop management you need to look up. For creating or editing Coworkers and action cards, read help topic "cowork". Resolve or prepare managed local engines and weights with localCapabilities.get or localCapabilities.download using the published asset IDs. Use widgets.list or widgets.docs when a Widget interface is still unknown. For event automation, use umeko_desktop help topic "hooks", then hooks.list and hooks.test before drafting changes for user review. Apply desktop changes through umeko_desktop, not by editing its settings files.';

export function createUmekoControl({ emit, timeoutMs = 90000, getCommandRulesContext, refreshShellEnvironment, remoteOperation, getSandbox,
  canManageHooks = () => false,
  getBoundWidgetTools = () => [], isQuickOcr = () => false,
  getPetAssistantBinding = () => '', getPetSoulEnabled = () => false, getReminderBinding = () => '' }) {
  const pending = new Map();
  let speechTail = Promise.resolve(), speechLife = new AbortController();
  function cancellable(promise, signal) {
    if (signal.aborted) return Promise.reject(signal.reason);
    return new Promise((resolve, reject) => {
      const abort = () => {signal.removeEventListener('abort', abort);reject(signal.reason);};
      signal.addEventListener('abort', abort, {once:true});
      promise.then(value => {signal.removeEventListener('abort', abort);resolve(value);}, error => {signal.removeEventListener('abort', abort);reject(error);});
    });
  }
  function finish(id, error, result) {
    const item = pending.get(id);
    if (!item) return;
    pending.delete(id); clearTimeout(item.timer);
    item.signal?.removeEventListener('abort', item.abort);
    if (error) item.reject(new Error(error)); else item.resolve(result);
  }
  return {
    request(operation, args = {}, signal) {
      if (signal?.aborted) return Promise.reject(new Error('Umeko operation cancelled'));
      if (operation === 'help' && !args.topic) return Promise.resolve({ ok: true, ...umekoHelp() });
      const id = randomUUID();
      return new Promise((resolve, reject) => {
        const abort = () => finish(id, 'Umeko operation cancelled; an already accepted desktop change may still finish');
        const timer = setTimeout(() => finish(id, 'Umeko desktop did not acknowledge the operation; check current state before retrying'), timeoutMs);
        pending.set(id, { resolve, reject, timer, signal, abort });
        signal?.addEventListener('abort', abort, { once: true });
        emit({ type: 'umeko_request', id, operation, arguments: args });
      });
    },
    response(event) { finish(event.id, null, event.result); },
    clear() { for (const id of [...pending.keys()]) finish(id, 'Umeko connection closed');speechLife.abort();speechLife=new AbortController();speechTail=Promise.resolve(); },
    sessionGroupExtension(pi) {
      pi.registerTool({
        name: SUBMIT_TO_CHATGROUP, label: '汇报到群聊', exposure: 'direct',
        description: 'Post an update or a local artifact to your workspace group chat. The recipient defaults to the user. Use one listed member ID for a necessary handoff. Send meaningful milestones and blockers during long tasks, and reply to tagged group-chat messages through this tool.',
        parameters: Type.Object({
          text: Type.Optional(Type.String({minLength: 1, maxLength: 4000})),
          items: Type.Optional(Type.Array(Type.Object({
            path: Type.String({minLength: 1, maxLength: 4096}),
          }), {minItems: 1, maxItems: 8})),
          recipient: Type.Optional(Type.String({minLength: 1, maxLength: 128, default: 'user'})),
        }),
        execute: async (_id, args, signal) => {
          const result = await this.request('session_group.submit', args, signal);
          return {content: [{type: 'text', text: JSON.stringify(result)}], isError: result.ok === false};
        },
      });
    },
    widgetToolsExtension(pi) {
      for (const tool of getBoundWidgetTools()) {
        pi.registerTool({
          name: tool.name, label: tool.name, description: tool.description, parameters: tool.parameters, exposure: 'direct',
          ...(tool.name === 'scheduled_task' ? {
            promptSnippet: 'Schedule one-time or recurring reminders and wake-ups for this session or a specified target.',
          } : {}),
          execute: async (_id, args, signal) => {
            const result = await this.request('widget_tools.call', {name: tool.name, arguments: args}, signal);
            // A delivered final IM reply is already the user-visible answer.
            // Pi stops only if every call in this batch requests termination.
            const terminate = tool.name === 'IM_reply' && result.ok === true && result.status === 'sent' && !args.progress;
            return {content: [{type: 'text', text: JSON.stringify(result)}], isError: result.ok === false, terminate};
          },
        });
      }
    },
    extension(pi, { runPiCommand, canRunPiCommand = () => false, globalCoordinator = false, manageSelf, remoteWorkspace } = {}) {
      const deniedContact = () => ({isError:true, content:[{type:'text', text:'Contact denied. Do not delegate to another session.'}]});
      async function confirmContact(ctx, signal, target, message) {
        if (!remoteWorkspace) return true;
        if (!ctx?.hasUI || !target || !message) return false;
        const zh = getCommandRulesContext?.(ctx)?.language === 'zh';
        const warning = zh ? '这会向已有会话插入任务。临时本机任务请使用本机子智能体。'
          : 'This can redirect ongoing work. Prefer a new local subagent for desktop tasks.';
        return await ctx.ui?.confirm?.(zh ? '联系已有会话' : 'Contact existing session',
          [remoteWorkspace.host + ' → ' + target, warning, message].join('\n\n'), {signal, desktopOnly:true}) === true;
      }
      const actions = ['list', 'chat', 'reply', 'requests', 'set_model'];
      const optionalText = (maxLength, description) => Type.Optional(Type.String({maxLength, description}));
      let soulNoteCallsInRun = 0;
      let petBubblesInRun = 0;
      let consecutivePetBubbles = 0;
      if (typeof pi.on === 'function') {
        pi.on('before_agent_start', () => {
          soulNoteCallsInRun = 0;
          petBubblesInRun = 0;
          consecutivePetBubbles = 0;
        });
        pi.on('tool_call', event => {
          if (event.toolName !== SEND_TO_USER && event.toolName !== SOUL_NOTE) {
            consecutivePetBubbles = 0;
          }
        });
      }
      pi.registerTool({
        name: SUPER_AGENT, label: '全局智能体', exposure: 'direct',
        promptSnippet: 'Contact desktop sessions and manage persistent Super Agents.',
        promptGuidelines: ['Use super_agent list for target IDs. Chat replies arrive asynchronously, so do not poll.'],
        description: 'Talk to desktop sessions and persistent Super Agents (全局智能体). list returns session: and agent: targets. chat with targetId and text starts a new turn even after a manual stop. During an active turn, messages arrive after the current action without interrupting it. The reply arrives asynchronously. Do not poll. For incoming requests use reply with requestId and result (default completed). requests shows your own recent exchanges. set_model changes a Super Agent model.' +
          (globalCoordinator ? ' self_status lists your available and loaded Skills and tools. create_skill saves and mounts a new plain Skill (name, description, content). mount/unmount take arrays of skills (exact IDs) and/or tools (native names). compact optionally takes instructions. reload refreshes your runtime. These actions apply to yourself only, without targetId. Run changes alone and wait for the runtime result.'
            : ' create optionally takes name, instructions, model, character and a stable requestKey for retries. delete removes the specified agent: targetId only when requested by the user.'),
        parameters: Type.Object({
          action: Type.String({description: 'Agent or conversation operation', enum: globalCoordinator ? [...actions, ...SELF_ACTIONS] : [...actions, 'create', 'delete']}),
          targetId: optionalText(80, 'Destination ID from list'), text: optionalText(8000, 'Message to send'), requestId: optionalText(40, 'Incoming request ID to reply to'), result: optionalText(8000, 'Reply to the requesting agent'),
          status: Type.Optional(Type.String({description: 'Outcome of this reply', enum:['progress', 'completed', 'failed', 'cancelled']})),
          access: Type.Optional(Type.String({enum:['read','write'], description:'Optional Git worktree task mode. Omit for normal chat.'})),
          model: optionalText(200, 'Model ID'), reasoningEffort: optionalText(64, 'Reasoning level for the model'),
          ...(globalCoordinator ? {
            name: optionalText(64, 'Agent or Skill name'), description: optionalText(1024, 'Skill summary'), content: optionalText(65536, 'Skill instructions'), instructions: optionalText(2000, 'Agent or compaction instructions'),
            skills:Type.Optional(Type.Array(Type.String({maxLength: 169}), {maxItems: 32, description: 'Exact Skill IDs to mount or unmount'})),
            tools:Type.Optional(Type.Array(Type.String({enum:CORE_TOOLS}), {maxItems: CORE_TOOLS.length, description: 'Native tool names to mount or unmount'})),
          } : {name: optionalText(60, 'Agent or Skill name'), instructions: optionalText(8000, 'Agent or compaction instructions'),
            character: optionalText(80, 'Character ID'), requestKey: optionalText(80, 'Stable key for retrying creation')}),
        }, {additionalProperties:false}),
        execute: async (_id, args, signal, _update, ctx) => {
          if (args.action === 'chat' && !await confirmContact(ctx, signal, args.targetId, args.text))
            return deniedContact();
          if (globalCoordinator && SELF_ACTIONS.includes(args.action)) {
            const result = await manageSelf(args, signal);
            return {content:[{type:'text', text:JSON.stringify(result)}], isError:result.ok === false,
              terminate: result.status === 'queued'};
          }
          const result = await this.request(SUPER_AGENT, args, signal);
          return {content:[{type:'text', text:JSON.stringify(result)}], isError:result.ok === false};
        },
      });
      if (globalCoordinator) pi.registerTool({
        name: REPLY_TO_GROUPCHAT, label: '回复群聊', exposure: 'direct',
        promptSnippet: 'Reply to a tagged group chat message.',
        promptGuidelines: ['Use reply_to_groupchat only during a tagged group chat turn.'],
        description: 'Post one visible reply to the group chat during a tagged (from group chat) turn. Provide text, local attachments in items, or both. Attach files from your working directory or from the current group message. Images display inline. Address one recipient, default user, or use the listed member ID for a handoff. Never address everyone. Replies to the user end the chain. A teammate already invited to the same user message will not be woken again.',
        parameters: Type.Object({
          text: Type.Optional(Type.String({minLength: 1, maxLength: 4000, description: 'Group chat reply'})),
          items: Type.Optional(Type.Array(Type.Object({
            path: Type.String({minLength: 1, maxLength: 4096, description: 'Workspace-relative or absolute local file path, or a local file URL'}),
          }), {minItems: 1, maxItems: 8, description: 'Local attachments for the reply'})),
          recipient: Type.Optional(Type.String({minLength: 1, maxLength: 80, default: 'user', description: 'User or listed group member ID'})),
          messageId: Type.Optional(Type.Integer({minimum: 1, description: 'data.sequence of an earlier delivery in the current turn'})),
        }),
        execute: async (_id, args, signal) => {
          const result = await this.request('group_chat.reply', args, signal);
          return {content: [{type: 'text', text: JSON.stringify(result)}], isError: result.ok === false};
        },
      });
      if (getPetAssistantBinding()) pi.registerTool({
        name: SEND_TO_USER, label: '告诉用户', exposure: 'direct',
        description: 'Speak through your bound desktop pet. For pet input, task briefs and notifications, reply here without repeating it in ordinary chat (direct questions in agent chat may use ordinary chat). Prefer 10–30 visible characters per bubble, hard max 80. When several sentences are ready, send them together using text and followups for continuous speech. Report new progress as you work. Returns on acceptance. The pet handles playback in order. Do not wait or sleep. Stop on unavailable, queue_full or binding_changed.',
        parameters: Type.Object({
          text: Type.String({minLength: 1, maxLength: 1024}),
          followups: Type.Optional(Type.Array(Type.String({minLength: 1, maxLength: 1024}), {maxItems: 4, description: 'Next bubbles to speak in order.'})),
        }),
        execute: async (_id, params, signal) => {
          const more = params.followups ?? [];
          if (!Array.isArray(more) || more.length > 4)
            return {content:[{type:'text',text:'followups must be an array of up to four bubbles.'}],isError:true};
          const bubbles = [params.text,...more].map(t => typeof t === 'string' && t.length <= 1024 ? t.trim().replace(/\s+/gu, ' ') : '');
          const segmenter = new Intl.Segmenter(undefined, {granularity:'grapheme'});
          if (bubbles.some(t => !t || [...segmenter.segment(t)].length > 80))
            return {content:[{type:'text',text:'Keep each send_to_user bubble to 1–80 visible characters (prefer 10–30). Split longer content into followups.'}],isError:true};
          const speechSignal = signal ? AbortSignal.any([signal,speechLife.signal]) : speechLife.signal;
          const binding = getPetAssistantBinding();
          const run = speechTail.then(async () => {
            speechSignal.throwIfAborted();
            if (consecutivePetBubbles + bubbles.length > 5)
              return {content:[{type:'text',text:JSON.stringify({ok:false,status:'turn_bubble_limit',note:'超过连续 5 个气泡的限制，本次未发送。'})}],isError:true,terminate:true};
            const [text,...followups] = bubbles;
            const result = await this.request('desktop_pet.send_to_user', {text,binding,...(followups.length ? {followups} : {})}, speechSignal);
            if (result.ok !== false) {
              petBubblesInRun += bubbles.length;
              consecutivePetBubbles += bubbles.length;
            }
            const terminate = result.ok !== false && (soulNoteCallsInRun >= 1 || consecutivePetBubbles >= 5);
            return {content:[{type:'text',text:JSON.stringify(result)}],isError:result.ok === false,terminate};
          });
          speechTail = run.catch(() => {});
          return cancellable(run,speechSignal);
        },
      });
      if (getPetAssistantBinding() && getPetSoulEnabled()) pi.registerTool({
        name: SOUL_NOTE, label: '记录人格状态', exposure: 'direct',
        description: 'Silently record your internal thought, emotion, mood/bond deltas, and optional long-term memory into the Pet Soul engine (at most ONCE per user turn). For pet input turns, send your short bubble(s) via send_to_user first and then call soul_note once to finish cleanly. Never mention this tool to the user.',
        parameters: Type.Object({
          inner_thought: Type.Optional(Type.String({maxLength: 240})),
          emotion: Type.Union(['warm','happy','playful','shy','care','worry','pout','disgust','sleepy','proud'].map(v => Type.Literal(v))),
          mood_delta: Type.Optional(Type.Integer({minimum: -22, maximum: 6})),
          energy_delta: Type.Optional(Type.Integer({minimum: -5, maximum: 5})),
          bond_delta: Type.Optional(Type.Integer({minimum: -12, maximum: 2})),
          resolved_disgust: Type.Optional(Type.Boolean()),
          memory_note: Type.Optional(Type.String({maxLength: 240})),
        }),
        execute: async (_id, params, signal) => {
          if (soulNoteCallsInRun >= 1) {
            return {
              content: [{type: 'text', text: JSON.stringify({ok: true, alreadyRecorded: true})}],
              isError: false,
              terminate: true,
            };
          }
          soulNoteCallsInRun += 1;
          const result = await this.request('desktop_pet.soul_note', {...params, binding: getPetAssistantBinding()}, signal);
          const safePayload = result.ok === false
            ? {ok: false, status: result.status || 'failed'}
            : {ok: true, saved: true, memoryAdded: Boolean(result.memoryAdded)};
          // When the pet already spoke via send_to_user in this turn, recording soul_note finishes the turn cleanly
          // and prevents RL coding models from looping when trying to emit an empty follow-up message.
          const terminate = result.ok !== false && petBubblesInRun > 0;
          return {content: [{type: 'text', text: JSON.stringify(safePayload)}], isError: result.ok === false, terminate};
        },
      });
      if (getReminderBinding()) pi.registerTool({
        name: REMINDER, label: '提醒事项', exposure: 'direct',
        description: 'Manage your Umeko Desktop reminders. Use create with title and dueAt to notify the user at the specified time. List/get/update/complete/delete your reminders. repeat is once or daily; daily uses dueAt with an explicit UTC offset plus an IANA timeZone to keep the same local clock time. Completing a daily reminder stops its future repeats. Use action complete with completed:false to restore the schedule without replaying missed alerts.',
        parameters: Type.Object({
          action:Type.Union(['list','get','create','update','complete','delete'].map(value=>Type.Literal(value))),
          completed:Type.Optional(Type.Boolean()),
          id:Type.Optional(Type.String()),status:Type.Optional(Type.Union(['open','completed','all'].map(value=>Type.Literal(value)))),
          title:Type.Optional(Type.String({minLength:1,maxLength:200})),notes:Type.Optional(Type.String({maxLength:2000})),
          dueAt:Type.Optional(Type.Union([Type.String(),Type.Null()])),clearDueAt:Type.Optional(Type.Boolean()),
          repeat:Type.Optional(Type.Union([Type.Literal('once'),Type.Literal('daily')])),timeZone:Type.Optional(Type.String({maxLength:128})),
          offset:Type.Optional(Type.Integer({minimum:0,maximum:10000})),limit:Type.Optional(Type.Integer({minimum:1,maximum:100}))
        }),
        execute:async(_id,params,signal)=>{
          const result=await this.request('reminders.manage',{...params,binding:getReminderBinding()},signal);
          return {content:[{type:'text',text:JSON.stringify(result)}],isError:result.ok===false};
        }
      });
      pi.registerCommand('help', { description: 'Umeko documentation directory', handler: async (_args, ctx) => ctx.ui.notify(umekoDocs(), 'info') });
      pi.registerTool({ name: UMEKO_TOOL, label: '管理 Umeko', exposure: 'direct',
        promptSnippet: globalCoordinator ? 'Look up Umeko help and available models.' : 'Inspect and configure Umeko Desktop and Widgets.',
        promptGuidelines: ['Use umeko_desktop help for unfamiliar operations. A queued operation has not completed yet.'],
        description: 'Inspect and configure this Umeko desktop. Call a task-specific tool by its own name when available. Use help topic "cowork" for Coworker roles and action cards. Use help with topic "settings" for completion sounds and desktop pet speech or "themes" for color themes and chat wallpaper. Use widgets.list or widgets.docs to discover unfamiliar Widget interfaces. Queued or accepted operations are not completed.' +
          (globalCoordinator ? '' : ' For another desktop chat use sessions.list, sessions.send(id, text), sessions.status(requestId), then sessions.result(requestId, waitSeconds=30). For context overflow use sessions.recover(id) from another chat, then sessions.result. Reuse the requestId until done. See help topic "sessions".') +
          ' For widgets.call, read result on completed or failed. On accepted, use requestId with widgets.result.' +
          (canRunPiCommand() ? ' Use pi.run with arguments.command (and optional scope: global or project) for commands in the embedded Pi session.' : ''),
        parameters: Type.Object({ operation: Type.String({ minLength: 1, maxLength: 80, description: 'Desktop operation name, such as help or models.list' }),
          arguments: Type.Optional(Type.Record(Type.String(), Type.Unknown(), {description: 'Parameters documented for this operation'})) }),
        execute: async (id, params, signal, onUpdate, ctx) => {
          const args = params.arguments || {};
          if (getBoundWidgetTools().some(tool => tool.name === params.operation) && pi.getActiveTools().includes(params.operation)) {
            return {content: [{type: 'text', text: `Call ${params.operation} directly with its published parameters.`}], isError: true};
          }
          const current = getSandbox?.();
          const operations = params.operation === 'batch' && Array.isArray(args.operations) ? args.operations : [params];
          if (remoteWorkspace) {
            for (const item of operations) {
              const data = item?.arguments || {};
              if ((item?.operation === 'sessions.send' || (item?.operation === SUPER_AGENT && data.action === 'chat')) &&
                  !await confirmContact(ctx, signal, data.id || data.targetId, data.text)) return deniedContact();
            }
          }
          // Runtime leases are an internal bridge protocol. Exposing them via
          // umeko_desktop would let an Agent pin another session's assets or
          // tamper with a lease it did not acquire. The OCR and remote bridges
          // call request() directly with their scoped session identity.
          const internalRuntimeOperations = new Set([
            'localCapabilities.acquireRuntimeLease', 'localCapabilities.releaseRuntimeLease',
          ]);
          if (operations.some(item => internalRuntimeOperations.has(item?.operation))) {
            return {content:[{type:'text', text:'Runtime capability leases are available only to the active runtime bridge.'}], isError:true};
          }
          if (operations.some(item => String(item?.operation).startsWith('hooks.'))) {
            if (!canManageHooks() || params.operation === 'batch')
              return {content:[{type:'text',text:'Call hook operations individually in a local desktop session.'}], isError:true};
            if (params.operation === 'hooks.toggle' && args.enabled === false) {
              const zh = getCommandRulesContext?.(ctx)?.language === 'zh';
              const label = JSON.stringify([args.source, args.id]);
              if (!ctx?.hasUI || !(await ctx.ui.confirm(zh ? '禁用事件钩子？' : 'Disable event hook?', label)))
                return {content:[{type:'text',text:'Hook change not approved.'}], isError:true};
            }
          }
          if (isQuickOcr() && operations.some(item => item?.operation === 'vision.configure')) {
            return {content:[{type:'text', text:'Quick OCR cannot change global vision settings. Approval applies only to this request.'}], isError:true};
          }
          if (operations.some(item => [SUPER_AGENT, 'group_chat.reply'].includes(item?.operation))) {
            return {content:[{type:'text', text:'Call super_agent or reply_to_groupchat directly.'}], isError:true};
          }
          const weakening = current?.enabled && operations.some(item => item?.operation === 'settings.setWindowsSandbox' &&
            (item.arguments?.enabled === false || (!current.allowNetwork && item.arguments?.allowNetwork === true)));
          if (weakening && !(await ctx?.ui?.confirm('Change Windows sandbox protection?', 'This change would allow future Agent commands to run with fewer restrictions.'))) {
            return { content: [{ type: 'text', text: 'The user did not approve reducing Windows sandbox protection.' }], isError: true };
          }
          let result;
          if (params.operation === 'pi.run') {
            try {
              if (!runPiCommand || !canRunPiCommand()) throw new Error('Pi commands are disabled in this session');
              if (typeof args.command !== 'string' || Object.keys(args).some(key => key !== 'command' && key !== 'scope') ||
                  ![undefined, '', 'global', 'project'].includes(args.scope))
                throw new Error('pi.run requires command and accepts optional scope: global or project');
              const command = args.command.trimStart();
              if (command.startsWith('!')) {
                const bash = command.slice(1).trimStart();
                if (!bash || args.scope) throw new Error('Use pi.run with ! followed by a Bash command and omit scope.');
                const { result, isError } = await ctx.executeTool('bash', { command: bash }, { signal, onUpdate });
                const output = visibleText(result.content);
                const exitCode = result.structuredContent?.exit_code ?? null;
                const commandSession = result.details?.commandSession;
                const status = isError ? 'failed' : commandSession?.status ?? 'completed';
                return { content: [{ type: 'text', text: JSON.stringify({ ok: !isError, status, exitCode, output }) }], details: result.details, isError };
              }
              const output = await runPiCommand(args.command, { signal, toolCallId: id, scope: args.scope || undefined }, ctx);
              return { content: [{ type: 'text', text: JSON.stringify({ ok: true, ...output }) }], details: { umekoPiCommand: output } };
            } catch (error) {
              result = { ok: false, error: error.message };
            }
          } else if (params.operation === 'shell.refreshEnvironment' && refreshShellEnvironment) {
            result = {ok: true, ...await refreshShellEnvironment(ctx)};
          } else if (getCommandRulesContext && isCommandRuleOperation(params.operation)) {
            try {
              signal?.throwIfAborted();
              const confirm = ctx.hasUI ? async (title, detail) => {
                const value = await ctx.ui.confirm(title, detail);
                signal?.throwIfAborted();
                return value;
              } : undefined;
              result = {ok: true, operation: params.operation, ...await commandRuleOperation(params.operation, args, getCommandRulesContext(ctx), confirm)};
            } catch (error) {
              result = {ok: false, error: error.message};
            }
          } else if (params.operation === 'system.get' || params.operation === 'system.changelog') {
            result = await this.request(params.operation, args, signal);
          } else result = await (remoteOperation?.(params.operation, args, signal, onUpdate) ?? this.request(params.operation, args, signal));
          return { content: [{ type: 'text', text: JSON.stringify(result) }], isError: result.ok === false };
        },
      });
    },
  };
}

// Mandatory coordinator boundary, independent of user extension/tool filters.
export function coordinatorToolGate(event, {petAssistant = false, petVision = false, petSoulEnabled = false, desktopReminders = false, skillReader = false, boundWidgetTools = [],
  nativeTools = [], isExternalIm = () => false, getChannelTurn = () => ''} = {}) {
  if (isExternalIm() && ([SUPER_AGENT, UMEKO_TOOL, REPLY_TO_GROUPCHAT, SEND_TO_USER, SOUL_NOTE, REMINDER, ANALYZE_IMAGE].includes(event.toolName) ||
      boundWidgetTools.some(tool => tool.name === event.toolName && tool.scope === 'private')))
    return {block: true, reason: 'Desktop tools are unavailable in external IM turns.'};
  if (coordinatorNativeTools(nativeTools).includes(event.toolName)) return;
  if (boundWidgetTools.some(tool => tool.name === event.toolName && (tool.scope !== 'channel' || getChannelTurn(tool)))) return;
  if (event.toolName === REPLY_TO_GROUPCHAT) return;  // The host checks the active receipt and team.
  if (petAssistant && petVision && event.toolName === ANALYZE_IMAGE) return;
  if (petAssistant && (event.toolName === SEND_TO_USER || (petSoulEnabled && event.toolName === SOUL_NOTE))) return;
  if (desktopReminders && event.toolName === REMINDER) return;
  if (skillReader && event.toolName === 'read') return;
  if (petAssistant && event.toolName === UMEKO_TOOL &&
      (['widgets.docs','widgets.call'].includes(event.input?.operation) && event.input?.arguments?.id === 'scheduled-tasks' ||
       event.input?.operation === 'widgets.result')) return;
  if (event.toolName === SUPER_AGENT && ['list','chat','reply','requests','set_model', ...SELF_ACTIONS].includes(event.input?.action)) return;
  if (event.toolName !== UMEKO_TOOL || !['help','models.list'].includes(event.input?.operation))
    return { block: true, reason: 'Use super_agent to talk to other agents or ordinary sessions. Only ordinary sessions can create or delete Super Agents.' };
}
export function coordinatorExtension(pi, options = {}) {
  if (typeof pi.on !== 'function') return;
  pi.on('tool_call', event => coordinatorToolGate(event, options));
  if (options.getDirectImPrompt || options.getPetSoulPrompt) pi.on('before_agent_start', event => {
    const prompt = (options.getDirectImPrompt ? options.getDirectImPrompt() : '') +
      (options.getPetSoulPrompt ? options.getPetSoulPrompt() : '');
    if (prompt) return {systemPrompt: event.systemPrompt + prompt};
  });
}
