// One queue policy for desktop parent and child conversations. Pi owns native
// same-model follow-ups; model changes wait for the next prompt boundary.
// Priority input aborts the current run before the next prompt.
// Terminal commands are dispatched at an idle boundary so Pi can interpret
// them as commands. They also delimit a batch of steering messages.
const terminalCommand = text => text.startsWith("!");
const literalSlash = text => text.startsWith("/");

export function createInputQueue({getSession,isRunning,preparingPrompt=()=>false,onQueue=()=>{},onEdited=()=>{},onReturned=()=>{},beforeInterrupt=()=>{},
  canQueueNative=()=>true,onNativeDelivery=()=>{}}) {
  let chain=Promise.resolve(), items=[], adding, interrupts=[], deferred=[], epoch=0;
  let pendingSubmissions=0;
  function sync(steering,followUp) {
    const previous=items.filter(item=>!item.deferred);
    // Pi removes one native row immediately before message_start. Consume the
    // first matching row, even for consecutive identical answers. take() clears
    // items first, so editing, cancelling and promotion never count as delivery.
    if (!adding && previous.length===steering.length+followUp.length+1) {
      const mode=previous.filter(item=>item.mode==="steering").length>steering.length ? "steering" : "followUp";
      const index=previous.findIndex(item=>item.mode===mode);
      if (index>=0) onNativeDelivery(previous.splice(index,1)[0]);
    }
    items=[["steering",steering],["followUp",followUp]].flatMap(([mode,texts])=>texts.map(text=>{
      const index=previous.findIndex(item=>item.nativeText===text && item.mode===mode);
      const item=index>=0 ? previous.splice(index,1)[0] : adding || {id:crypto.randomUUID(),text,images:[]};
      return {...item,nativeText:text,mode};
    })).concat(deferred.map(item=>({...item,mode:item.mode || "followUp",deferred:true})));
    onQueue(steering,[...followUp,...deferred.map(item=>item.text)],items.map(({id,text,mode,hold,deferred,databaseOrdinaryFiles,databaseIndexedDocuments,databaseDocumentUsages,databaseTargetSource})=>({id,text,mode,
      ...(databaseOrdinaryFiles?.length ? {databaseOrdinaryFiles} : {}),
      ...(databaseIndexedDocuments?.length ? {databaseIndexedDocuments} : {}),
      ...(databaseDocumentUsages && Object.keys(databaseDocumentUsages).length ? {databaseDocumentUsages} : {}),
      ...(databaseTargetSource ? {databaseTargetSource} : {}),
      ...(hold ? {hold} : {}),...(deferred ? {deferred} : {})})));
  }
  function publish() {
    const session=getSession();
    sync(session.getSteeringMessages(),session.getFollowUpMessages());
  }
  // Steering and follow-up share the deferral rules: a different model, a
  // command, or an earlier deferred item waits for the next prompt boundary
  // so the request snapshot and FIFO order hold.
  async function enqueue(queued,mode=queued.mode || "followUp") {
    const {deferred:_shown,...item}=queued;
    const session=getSession();
    const nextModel=interrupts.at(-1)?.model || session.model?.id;
    // Desktop chat needs its own prompt boundary to route the reply.
    // When the session is temporarily idle inside a running bridge turn (pre-prompt
    // setup, post-prompt teardown, or compaction), defer to the next prompt boundary.
    if (deferred.length || session.isIdle || preparingPrompt() || !canQueueNative(item) || item.fromPet || item.ocrFiles?.length || item.databaseOrdinaryFiles?.length || item.databaseIndexedDocuments?.length || item.databaseTargetSource ||
        item.terminalCommand || item.literalSlash || (item.model && item.model !== nextModel)) {
      deferred.push({...item,id:item.id || crypto.randomUUID(),mode});
      publish();
      return;
    }
    adding={...item,id:item.id || crypto.randomUUID(),mode};
    try { await session[mode==="steering" ? "steer" : "followUp"](item.text,item.images || []); }
    finally { adding=undefined; }
  }
  function take() {
    const pending=[...items];
    items=[];
    deferred=[];
    getSession().clearQueue();
    return pending;
  }
  function returnQueue() {
    const pending=[...take(),...interrupts.splice(0)];
    if (pending.length) onReturned(pending);
  }
  function cancel() { epoch++; pendingSubmissions=0; returnQueue(); }
  function hasPending() {
    return pendingSubmissions>0 || items.length>0 || interrupts.length>0 || deferred.length>0;
  }
  function submit(input) {
    const token=epoch;
    // Cover both the wait behind earlier submissions and Pi's async input handlers.
    pendingSubmissions++;
    const work=chain.then(async()=>{
      if (token!==epoch) throw new Error("当前任务已停止，请重新发送这条消息");
      const session=getSession();
      if (!session) throw new Error("Pi 尚未就绪");
      if (input.type === "terminal-steer") {
        if (!isRunning()) throw new Error("当前回合已结束，请重新发送这条消息");
        const draft = input.text && !terminalCommand(input.text) ? input : null;
        const selected = [];
        const target = items[0] || draft;
        if (target && !terminalCommand(target.text) && !target.images?.length) {
          for (const item of items) {
            if (terminalCommand(item.text) || item.images?.length || item.model !== target.model ||
                item.reasoningEffort !== target.reasoningEffort) break;
            selected.push(item);
          }
        }
        // A draft can still steer when an actual shell/skill command is at
        // the queue front. The command remains queued for normal dispatch.
        const includeDraft = draft && (!selected.length ||
            (selected.length === items.length && draft.model === target.model &&
             draft.reasoningEffort === target.reasoningEffort));
        const batch = includeDraft ? [...selected, draft] : selected;
        if (!batch.length) {
          if (input.text) await enqueue({...input, id: input.messageId, terminalCommand: terminalCommand(input.text), literalSlash: literalSlash(input.text)});
          return;
        }
        const remaining = take().filter(item => !selected.includes(item));
        if (input.text && !includeDraft) remaining.push({...input, id: input.messageId, terminalCommand: terminalCommand(input.text), literalSlash: literalSlash(input.text)});
        interrupts.push({...batch[0], text: batch.map(item => item.text).join("\n\n"),
          literalSlash: literalSlash(batch[0].text)});
        beforeInterrupt();
        await session.abort();
        if (token === epoch) for (const item of remaining) await enqueue(item);
        else if (remaining.length) onReturned(remaining);
      } else if (["steer","promote-queue","steer-queued"].includes(input.type)) {
        if (!isRunning()) throw new Error("当前任务已结束，请重新发送这条消息");
        const selected=input.type==="steer" ? {id:input.messageId,text:input.text,images:input.images || [],ocrFiles:input.ocrFiles,quoteMem:input.quoteMem,
          ...(input.fromPet === true ? {fromPet:true} : {}),
          databaseOrdinaryFiles:input.databaseOrdinaryFiles,databaseIndexedDocuments:input.databaseIndexedDocuments,databaseDocumentUsages:input.databaseDocumentUsages,databaseTargetSource:input.databaseTargetSource,
          model:input.model,reasoningEffort:input.reasoningEffort}
          : input.type==="promote-queue" ? items[0] : items.find(item=>item.id===input.id);
        if (!selected) throw new Error("这条消息已经开始处理");
        const remaining=take().filter(item=>item!==selected);
        interrupts.push(selected);
        beforeInterrupt();
        await session.abort();
        if (token===epoch) for (const item of remaining) await enqueue(item);
        else if (remaining.length) onReturned(remaining);
      } else if (["edit-queue","delete-queue"].includes(input.type)) {
        const selected=items.find(item=>item.id===input.id);
        if (!selected) throw new Error("这条消息已经开始处理");
        const pending=take();
        if (input.type==="edit-queue") onEdited(selected);
        for (const item of pending) if (item!==selected) await enqueue(item);
      } else if (["follow-up","native-steer","terminal-follow-up"].includes(input.type)) {
        if (!isRunning()) throw new Error("当前任务已结束，请重新发送这条消息");
        await enqueue({id:input.messageId,text:input.text,images:input.images || [],ocrFiles:input.ocrFiles,quoteMem:input.quoteMem,
          ...(input.fromPet === true ? {fromPet:true} : {}),
          databaseOrdinaryFiles:input.databaseOrdinaryFiles,databaseIndexedDocuments:input.databaseIndexedDocuments,databaseDocumentUsages:input.databaseDocumentUsages,databaseTargetSource:input.databaseTargetSource,
          model:input.model,reasoningEffort:input.reasoningEffort, hold:input.hold, literalSlash: input.type === "terminal-follow-up" && literalSlash(input.text), terminalCommand: input.type === "terminal-follow-up" && terminalCommand(input.text)},input.type==="native-steer" ? "steering" : "followUp");
      } else throw new Error("未知的排队操作");
    }).finally(()=>{
      if (token===epoch) pendingSubmissions--;
    });
    chain=work.catch(()=>{});
    return work;
  }
  async function run(first,invoke) {
    const token=epoch;
    let next=first;
    do {
      try { await invoke(next); }
      catch (error) { if (!interrupts.length) throw error; }
      await chain;
      next=token===epoch ? shiftNext() : undefined;
    } while (next);
  }
  function shiftNext() {
    const next=interrupts.shift() || deferred.shift();
    if (next) publish();
    return next;
  }
  return {sync,publish,submit,run,returnQueue,cancel,hasPending,
    get chain(){return chain;}, get items(){return items;},
    get hasInterrupts(){return interrupts.length>0 || deferred.length>0;}, shiftInterrupt:shiftNext};
}
