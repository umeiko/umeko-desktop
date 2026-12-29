import { existsSync } from "node:fs";

// The host owns the route. Never infer it from user text, even on replay.
const legacyPetPrefix = '(input from pet)\n';
export function desktopChatExtension(pi, getRun) {
  pi.on('before_agent_start', (event, ctx) => {
    if (!getRun()?.fromPet) return;
    let prompt = '\n本轮用户消息来自桌面聊天（桌宠输入框），优先通过 send_to_user 回复。';
    if (event.images?.length) {
      const native = ctx.model?.input?.includes('image');
      const helper = pi.getActiveTools().includes('analyze_image');
      if (native) prompt += '图片已随消息提供，直接查看即可，无需读取文件。';
      if (helper) prompt += native ? '需要进一步辨认细节时，可按附件路径调用 analyze_image。'
        : '请按附件中的图片路径调用 analyze_image 查看图片，再回应用户。';
      if (!native && !helper) prompt += '当前无法查看图片，请提示用户选择支持视觉的模型或配置辅助视觉。';
    }
    return {systemPrompt: event.systemPrompt + prompt};
  });
  pi.on('message_end', ({message}) => {
    if (message.role !== 'user') return;
    const run = getRun();
    const fromPet = run?.fromPet === true;
    if (run) run.fromPet = false;
    // Persist the source with the native user entry, including an explicit
    // false for ordinary messages that happen to quote the old prefix.
    return {message: {...message, fromPet}};
  });
  pi.on('context', ({messages}) => {
    // Pi supplies a request-local copy. Leave existing session files intact.
    for (const message of messages) {
      if (message.role !== 'user') continue;
      if (typeof message.fromPet === 'boolean') {
        delete message.fromPet;
        continue;
      }
      const block = Array.isArray(message.content) ? message.content.find(part => part.type === 'text') : null;
      const text = block ? block.text : message.content;
      if (typeof text !== 'string' || !text.startsWith(legacyPetPrefix)) continue;
      if (block) block.text = text.slice(legacyPetPrefix.length);
      else message.content = text.slice(legacyPetPrefix.length);
    }
  });
}

// Widget updates keep their native role in model context.
export function scheduledWakeView(message) {
  const text = message?.details?.scheduledWakePrompt;
  if (message?.customType !== 'umeko-widget-update' || typeof text !== 'string' || !text.trim()) return null;
  return {role:'user', text, scheduledWake:true, timestamp:message.timestamp};
}

// Project only the human-facing payload, never the transport prompt or the tool instructions.
export function widgetMessageView(message) {
  if (message?.customType !== 'umeko-widget-update') return null;
  const wake = scheduledWakeView(message);
  if (wake) return wake;
  const {widgetId, data} = message.details || {};
  if (!data || !['session-group', 'global-agents', 'session-message'].includes(widgetId)) return null;
  const group = data.groupChat === true;
  const reply = !group && ['running', 'completed', 'failed', 'cancelled', 'interrupted', 'paused'].includes(data.status);
  const sender = data.senderId || (group ? data.author || data.source : reply ? data.target : data.source);
  const agentMessage = widgetId === 'global-agents' && (data.requestId || data.bridgeRequestId);
  if (!group && widgetId !== 'session-message' && !agentMessage) return null;
  const id = typeof sender === 'string' && sender !== 'user' ? sender.slice(0, 128) : '';
  const kind = group ? 'group' : id.startsWith('agent:') ? 'agent' : 'session';
  let name = typeof data.sender === 'string' ? data.sender.slice(0, 128) : '';
  if (agentMessage && !group && !name) {
    name = typeof data.senderName === 'string' ? data.senderName.slice(0, 128) : '';
    if (!name && !reply && kind === 'agent' && typeof message.content === 'string') {
      const header = message.content.slice(0, 1024).split('\nStructured data:', 1)[0];
      name = header.match(/\nIncoming message from ([^\r\n]{1,60})\. Read data\.task\./)?.[1] || '';
    }
  }
  const body = group || widgetId === 'session-message' ? data.text : reply ? data.result : data.task;
  const files = group && Array.isArray(data.files) ? data.files.map(f => f?.name).filter(n => typeof n === 'string') : [];
  const text = [typeof body === 'string' ? body : '', ...files].filter(Boolean).join('\n');
  return text.trim() ? {role:'user', text, origin:{kind, id, name}, timestamp:message.timestamp} : null;
}

export function createWidgetMessages({getSession,emit,prepareGroupChat=()=>{}}) {
  const seen=new Map();
  let transcript;
  const persisted = new Set();
  function receipt(id,status,error) {
    seen.set(id,status);
    if(seen.size>1000)seen.delete(seen.keys().next().value);
    emit({type:'widget_delivery',id,status,...(error?{error:String(error).slice(0,1000)}:{})});
  }
  function observe(event) {
    const message=event.message;
    if(event.type==='message_start' && message?.role==='custom' && message.customType==='umeko-widget-update' && seen.has(message.details?.widgetEventId)) {
      persisted.add(message.details.widgetEventId);
      receipt(message.details.widgetEventId,'delivered');
      return message.details.widgetId === 'global-agents' && message.details.data?.groupChat === true;
    }
    return false;
  }
  function validate(update) {
    if(!update || !/^[a-f0-9]{32}$/.test(update.id || '') || typeof update.message!=='string' || !update.message.trim() || [...update.message].length>8000 || typeof update.widgetId!=='string' || !update.data || typeof update.data!=='object' || Array.isArray(update.data))throw new Error('Invalid Widget update');
    if(JSON.stringify(update).length>65536)throw new Error('Widget update exceeds limit');
  }
  function restoreHistory() {
    const session=getSession();
    if(!session)throw new Error('Pi session is not ready');
    const manager = session.sessionManager;
    if (manager !== transcript) {
      transcript = manager;
      seen.clear();
      persisted.clear();
      for (const entry of manager?.getEntries?.() || []) {
        if (entry.type === 'custom_message' && entry.customType === 'umeko-widget-update' && entry.details?.widgetEventId)
          persisted.add(entry.details.widgetEventId);
      }
    }
    return session;
  }
  function confirmPersisted(update) {
    if (!persisted.has(update?.id)) return false;
    try { validate(update); } catch { return false; }
    receipt(update.id, 'delivered');
    return true;
  }
  async function deliver(update) {
    validate(update);
    const session = restoreHistory();
    const manager = session.sessionManager;
    if (persisted.has(update.id)) return receipt(update.id, 'delivered');
    if(seen.has(update.id) && seen.get(update.id)!=="failed"){receipt(update.id,seen.get(update.id));return;}
    const content=`Widget update from ${update.name || update.widgetId} (${update.widgetId}). This is application data for the current conversation.\n`+
      `Message ID: ${update.id}\nRequest ID: ${update.requestId || '(unsolicited update)'}\n${update.message}\nStructured data:\n${JSON.stringify(update.data)}`;
    receipt(update.id,'queued');
    let undoPreparation;
    try {
      if (update.widgetId === 'global-agents' && update.data.groupChat === true && update.wake !== false)
        undoPreparation = prepareGroupChat(session);
      const details = {widgetEventId:update.id,widgetId:update.widgetId,requestId:update.requestId || '',data:update.data};
      if (update.wake !== false && /^[a-f0-9]{32}$/.test(update.data.timerRunId || '')) {
        if (update.widgetId === 'scheduled-tasks') details.scheduledWakePrompt = update.message;
        if (update.widgetId === 'global-agents' && typeof update.data.task === 'string')
          details.scheduledWakePrompt = update.data.task;
      }
      // Pi buffers custom-only sessions until the first conversation entry.
      // As for plugin session acquisition, open a real transcript first so
      // Pi's append precedes the message_start delivery receipt.
      if (update.wake === false && manager?.isPersisted?.()) {
        const file = manager.getSessionFile();
        if (!existsSync(file)) {
          session.exportToJsonl(file);
          manager.setSessionFile(file);
        }
      }
      // Pi drains the custom-message queue after the current tool results.
      // This never uses the desktop interrupt/abort action. A progress
      // update may join an active run but must not start an idle one.
      const triggerTurn = update.wake !== false || (update.afterTools === true && session.isStreaming === true);
      await session.sendCustomMessage({customType:'umeko-widget-update',content,display:true,details},
        {deliverAs:'steer',triggerTurn});
    } catch(error){undoPreparation?.();receipt(update.id,'failed',error.message);throw error;}
  }
  function cancelPending() {
    for (const [id, status] of seen) {
      if (status !== "queued") continue;
      seen.delete(id);
      emit({type:"widget_delivery", id, status:"cancelled", error:"This run was stopped"});
    }
  }
  return {deliver,observe,cancelPending,restoreHistory,confirmPersisted};
}

// Await Pi's native run boundary before any model request/tool can mutate files.
// The desktop acknowledges immediately while the optional Widget is disabled.
export function createLoopReview({emit,timeoutMs=12000,finishTimeoutMs}) {
  const pending=new Map();
  const resolveTimeout=phase=>phase==='finish' ? (finishTimeoutMs ?? Math.min(timeoutMs,1500)) : timeoutMs;
  function response(event) {
    const item=pending.get(event.id);
    if(item){pending.delete(event.id);clearTimeout(item.timer);item.resolve();}
  }
  function request(phase,loopId,reason,title='') {
    const id=crypto.randomUUID();
    return new Promise(resolve=>{
      const timer=setTimeout(()=>{pending.delete(id);resolve();},resolveTimeout(phase));
      timer.unref?.();
      pending.set(id,{resolve,timer});
      emit({type:'loop_review',id,phase,loopId,reason,...(title?{title}:{})});
    });
  }
  return {
    response,
    clear(){for(const id of [...pending.keys()])response({id});},
    extension(pi){
      let loopId='';
      pi.on('agent_start',async()=>{loopId=crypto.randomUUID();await request('begin',loopId);});
      pi.on('agent_end',async event=>{
        const current=loopId;loopId='';if(!current)return;
        const last=[...(event.messages||[])].reverse().find(m=>m.role==='assistant');
        const user=[...(event.messages||[])].reverse().find(m=>m.role==='user');
        const content=typeof user?.content==='string'?user.content:Array.isArray(user?.content)?user.content.filter(item=>item?.type==='text').map(item=>item.text).join(' '):'';
        const title=content.trim().replace(/\s+/g,' ').slice(0,80);
        await request('finish',current,last?.stopReason==='aborted'?'cancelled':last?.stopReason==='error'?'error':'completed',title);
      });
    }
  };
}
