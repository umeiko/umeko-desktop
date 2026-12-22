import crypto from "node:crypto";

const DEFAULT_RESERVE_TOKENS = 16384;
const DEFAULT_KEEP_RECENT_TOKENS = 20000;
const FAILURE_COOLDOWN_MS = 30_000;

/**
 * Compute the background async auto-compaction trigger threshold based on the
 * current model's context window and Pi's compaction settings.
 *
 * Design goals:
 * 1. Scale adaptively with contextWindow (from compact 32k models to 1M+ models)
 *    so background summarization starts early enough to finish within 1-3 normal
 *    turns before hitting Pi's blocking synchronous threshold.
 * 2. Always stay strictly below Pi's synchronous threshold
 *    (contextWindow - reserveTokens) with a proportional safety headroom.
 * 3. Cap keepRecentTokens on small windows so older context can actually be
 *    summarized when the threshold is reached.
 */
export function computeAsyncCompactionPolicy(contextWindow, settings = {}) {
  const windowTokens = Number(contextWindow);
  if (!Number.isFinite(windowTokens) || windowTokens <= 0) {
    return null;
  }
  const reserveRaw = Number(settings?.reserveTokens);
  const reserveTokens = Number.isFinite(reserveRaw) && reserveRaw >= 0
    ? reserveRaw
    : DEFAULT_RESERVE_TOKENS;
  const keepRecentRaw = Number(settings?.keepRecentTokens);
  const keepRecentTokens = Number.isFinite(keepRecentRaw) && keepRecentRaw > 0
    ? keepRecentRaw
    : DEFAULT_KEEP_RECENT_TOKENS;

  let targetRatio;
  if (windowTokens <= 64_000) {
    targetRatio = 0.62;
  } else if (windowTokens <= 128_000) {
    targetRatio = 0.68;
  } else if (windowTokens <= 256_000) {
    targetRatio = 0.72;
  } else if (windowTokens <= 512_000) {
    targetRatio = 0.75;
  } else {
    targetRatio = 0.78;
  }

  const syncThreshold = windowTokens - reserveTokens;
  let triggerTokens;
  if (syncThreshold <= 0) {
    // Degenerate config where reserveTokens >= contextWindow: trigger at half window.
    triggerTokens = Math.max(1, Math.round(windowTokens * 0.5));
  } else {
    const desiredTokens = Math.round(windowTokens * targetRatio);
    const headroom = Math.min(
      Math.max(4096, Math.round(windowTokens * 0.12)),
      Math.max(1024, Math.round(syncThreshold * 0.2)),
    );
    const maxTrigger = Math.max(1, syncThreshold - headroom);
    triggerTokens = Math.max(1, Math.min(desiredTokens, maxTrigger));
  }

  const effectiveKeepRecentTokens = Math.min(
    keepRecentTokens,
    Math.max(512, Math.floor(triggerTokens * 0.35)),
  );

  return {
    contextWindow: windowTokens,
    syncThreshold: Math.max(1, syncThreshold),
    triggerTokens,
    ratio: triggerTokens / windowTokens,
    keepRecentTokens: effectiveKeepRecentTokens,
  };
}

/**
 * Bind a non-blocking background auto-compaction controller to a Pi AgentSession.
 *
 * Lifecycle:
 * - Observes turn/session milestones when enabled and evaluates context tokens
 *   against computeAsyncCompactionPolicy().
 * - Snapshots the current branch and runs summarization in the background
 *   without touching session.isCompacting or blocking prompt/tool execution.
 * - While the user and model keep conversing, new messages append normally to
 *   SessionManager.
 * - Once summarization finishes, commits at the next safe boundary (immediately
 *   if idle, or before the next LLM turn / after agent settles) via Pi's native
 *   SessionManager.appendCompaction(), which automatically keeps
 *   [firstKeptEntryId..snapshot] AND splices all newer messages at the bottom!
 */
export function createAsyncCompactionController({
  session,
  compactionApi,
  getPolicy = () => undefined,
  hasInput = () => false,
  isEnabled,
  isCurrentSession = () => true,
  emit,
  publishContext = () => {},
  now = () => Date.now(),
}) {
  const {
    prepareCompaction,
    compact,
    estimateMessagesTokens,
    estimateProjectedContextTokens,
  } = compactionApi;

  let disposed = false;
  let inFlight = null; // { eventId, sessionId, snapshotLeafId, firstKeptEntryId, tokensBefore, abortController, promise }
  let pendingCommit = null; // { eventId, sessionId, snapshotLeafId, result }
  let lastSkippedLeafId = null;
  let lastCommittedLeafId = null;
  let lastFailedAt = 0;

  const isSessionIdleForCommit = () =>
    !disposed &&
    isCurrentSession() &&
    session.isIdle !== false &&
    session.isStreaming !== true &&
    session.isCompacting !== true;

  function resolveLimitsModel() {
    const limits = typeof session._limitsModel === "function" ? session._limitsModel() : session.model;
    if (!limits || !(limits.contextWindow > 0)) return null;
    // Virtual router models do not have a concrete context window until routed.
    if (limits.virtual === true || limits.kind === "virtual") return null;
    return limits;
  }

  function estimateCurrentTokens(branch) {
    const usage = getPolicy()?.usage(session.getContextUsage?.()) ?? session.getContextUsage?.();
    if (usage && typeof usage.tokens === "number" && Number.isFinite(usage.tokens) && usage.tokens > 0) {
      return usage.tokens;
    }
    if (typeof estimateProjectedContextTokens === "function") {
      try {
        const projection = session.sessionManager.buildSessionProjection();
        const est = estimateProjectedContextTokens(projection, branch);
        if (est && typeof est.tokens === "number" && Number.isFinite(est.tokens)) {
          return est.tokens;
        }
      } catch {}
    }
    return 0;
  }

  function clearLiveNotice(eventId, state, error = "") {
    if (!eventId) return;
    emit({
      type: "async_compaction",
      eventId,
      state,
      ...(error ? { error } : {}),
      timestamp: new Date().toISOString(),
    });
  }

  function cancel(reason = "cancelled") {
    const running = inFlight;
    const queued = pendingCommit;
    inFlight = null;
    pendingCommit = null;
    const interrupted=running || queued;
    if (interrupted && !interrupted.staged && getPolicy() && session.sessionManager.appendCustomEntry &&
        session.sessionManager.getSessionId()===interrupted.sessionId) {
      const data={version:2,eventId:interrupted.eventId,state:"failure",mode:"auto",async:true,
        before:interrupted.tokensBefore ?? interrupted.result?.tokensBefore ?? null,after:null,
        afterEstimated:true,summary:"",error:"Compaction interrupted"};
      const entryId=session.sessionManager.appendCustomEntry("umeko-compaction",data);
      if (isCurrentSession()) emit({type:"compaction_event",entryId,...data});
    }
    if (running) {
      running.abortController.abort();
      clearLiveNotice(running.eventId, reason);
    } else if (queued) {
      clearLiveNotice(queued.eventId, reason);
    }
  }

  function hasNewerCompaction(branch, snapshotLeafId) {
    const snapshotIndex = snapshotLeafId
      ? branch.findIndex(entry => entry.id === snapshotLeafId)
      : -1;
    if (snapshotIndex < 0) return true;
    for (let i = snapshotIndex + 1; i < branch.length; i++) {
      if (branch[i].type === "compaction") return true;
    }
    return false;
  }

  function needsHardLimitCommit() {
    const model = resolveLimitsModel();
    if (!model) return false;
    const manager = session.sessionManager;
    if (typeof session._exceedsCompactionThreshold === "function") {
      return session._exceedsCompactionThreshold(model, manager.buildSessionProjection());
    }
    const reserve = session.settingsManager?.getCompactionSettings?.(model)?.reserveTokens ?? DEFAULT_RESERVE_TOKENS;
    return estimateCurrentTokens(manager.getBranch()) >= Math.max(1, model.contextWindow - reserve);
  }

  function shouldCommitBeforeNextRequest() {
    return !getPolicy() || isSessionIdleForCommit() || needsHardLimitCommit();
  }

  function commitPending() {
    if (!pendingCommit || disposed || !isCurrentSession()) return false;
    const item = pendingCommit;
    if (item.staged && item.model === session.model?.id && estimateCurrentTokens(session.sessionManager.getBranch())<item.threshold) return false;
    pendingCommit = null;

    if ((!item.boundary && !isEnabled()) || session.autoCompactionEnabled === false || (item.model && item.model !== session.model?.id)) {
      clearLiveNotice(item.eventId, "cancelled");
      return false;
    }

    const manager = session.sessionManager;
    if (manager.getSessionId() !== item.sessionId) {
      clearLiveNotice(item.eventId, "cancelled");
      return false;
    }

    const branch = manager.getBranch();
    if (item.staged && typeof estimateMessagesTokens==="function") {
      const added=branch.slice(branch.findIndex(e=>e.id===item.snapshotLeafId)+1).filter(e=>e.type==="message");
      if (estimateMessagesTokens(added.map(e=>e.message))>item.threshold*.4) {
        clearLiveNotice(item.eventId,"cancelled");
        return false;
      }
    }
    const firstKeptPresent = branch.some(entry => entry.id === item.result.firstKeptEntryId);
    if (!firstKeptPresent || hasNewerCompaction(branch, item.snapshotLeafId)) {
      // Branch changed (e.g. tree navigation) or a manual/overflow compaction
      // already superseded our snapshot. Discard cleanly.
      clearLiveNotice(item.eventId, "cancelled");
      return false;
    }

    const { summary, firstKeptEntryId, tokensBefore, details, usage } = item.result;
    manager.appendCompaction(summary, firstKeptEntryId, tokensBefore, details, false, usage);
    if (typeof session._refreshFinalizedContext === "function") {
      session._refreshFinalizedContext();
    } else {
      session.agent.replaceMessages(manager.buildSessionContext().messages);
    }

    getPolicy()?.committed();
    const projection = manager.buildSessionProjection();
    const estimatedTokensAfter = typeof estimateMessagesTokens === "function"
      ? estimateMessagesTokens(projection.messages)
      : null;

    const receiptData = {
      version: 2,
      eventId: item.eventId,
      ...getPolicy()?.details(),
      state: "success",
      mode: "auto",
      async: true,
      before: tokensBefore ?? null,
      after: estimatedTokensAfter,
      afterEstimated: true,
      summary: summary || "",
      error: "",
    };
    const entryId = manager.appendCustomEntry("umeko-compaction", receiptData);
    const entry = manager.getEntry(entryId);
    lastCommittedLeafId = manager.getLeafId();

    emit({
      type: "compaction_event",
      entryId,
      timestamp: entry?.timestamp || new Date().toISOString(),
      ...receiptData,
    });
    publishContext();
    return true;
  }

  async function runSummarization(job, preparation, model) {
    try {
      let result;
      if (getPolicy()) {
        result=await getPolicy().run({preparation,signal:job.abortController.signal,reason:"threshold"});
      } else if (typeof session._getSummarizationRequestAuth === "function") {
        const request = await session._getSummarizationRequestAuth(model, job.abortController.signal);
        result = await compact(
          preparation,
          request.model,
          request.apiKey,
          request.headers,
          undefined,
          job.abortController.signal,
          request.thinkingLevel,
          session.agent.streamFunction,
          request.env,
          session.settingsManager?.getRetrySettings?.(),
          undefined,
          undefined,
        );
      } else if (typeof session._runDefaultCompaction === "function") {
        result = await session._runDefaultCompaction(
          preparation,
          model,
          undefined,
          job.abortController.signal,
          "threshold",
        );
      } else {
        throw new Error("Summarization runtime unavailable");
      }

      if (disposed || inFlight !== job || job.abortController.signal.aborted) {
        return;
      }

      inFlight = null;
      pendingCommit = {
        eventId: job.eventId,
        sessionId: job.sessionId,
        snapshotLeafId: job.snapshotLeafId,
        model:model.id, boundary:job.boundary, staged:job.staged, threshold:job.threshold,
        result,
      };

      if (job.staged) clearLiveNotice(job.eventId,"cancelled");
      if (isSessionIdleForCommit()) {
        commitPending();
      }
    } catch (error) {
      if (inFlight !== job) return;
      inFlight = null;
      const aborted = job.abortController.signal.aborted === true;
      if (!aborted) {
        lastFailedAt = now();
        getPolicy()?.stageFailed();
      }
      const message = error instanceof Error ? error.message : String(error || "Async compaction failed");
      clearLiveNotice(job.eventId, aborted ? "cancelled" : "failure", aborted ? "" : message);
      if (!aborted && getPolicy() && isCurrentSession()) {
        getPolicy().failed?.(error);
        const failure={version:2,eventId:job.eventId,state:"failure",mode:"auto",async:true,
          before:job.tokensBefore,after:null,afterEstimated:true,error:message,summary:"",...getPolicy().details()};
        const entryId=session.sessionManager.appendCustomEntry("umeko-compaction",failure);
        emit({type:"compaction_event",entryId,...failure});
      }
    }
  }

  function maybeTrigger(boundary = "") {
    const desktop=getPolicy();
    if (disposed || !isCurrentSession() || (!isEnabled() && !boundary) || desktop?.external()) return false;
    if (boundary && (!isSessionIdleForCommit() || hasInput() || session.pendingMessageCount>0)) return false;
    if (desktop && !desktop.canStage()) return false;
    if (session.autoCompactionEnabled === false) return false;
    if (inFlight || pendingCommit || session.isCompacting === true) return false;
    if (lastFailedAt && now() - lastFailedAt < FAILURE_COOLDOWN_MS) return false;

    const model = resolveLimitsModel();
    if (!model) return false;

    const manager = session.sessionManager;
    const branch = manager.getBranch();
    const leafId = manager.getLeafId();
    if (!leafId || leafId === lastSkippedLeafId || leafId === lastCommittedLeafId) return false;

    const settings = session.settingsManager?.getCompactionSettings?.(model) || {};
    if (settings.enabled === false) return false;

    const policy = computeAsyncCompactionPolicy(model.contextWindow, settings);
    if (!policy) return false;

    const currentTokens = estimateCurrentTokens(branch);
    const early = desktop?.early(model);
    if (!isEnabled() && !early && boundary!=="idle") return false;
    const threshold = early ? desktop.threshold(model,settings.reserveTokens) : policy.triggerTokens;
    const staged = boundary!=="idle" && currentTokens < threshold;
    if (staged && (!isEnabled() || !desktop?.warm() || currentTokens<threshold-Math.min(60000,threshold/2))) return false;

    const effectiveSettings = {
      ...settings,
      keepRecentTokens: policy.keepRecentTokens,
    };
    const preparation = prepareCompaction(branch, effectiveSettings);
    if (!preparation || !preparation.firstKeptEntryId || !(preparation.messagesToSummarize?.length || preparation.turnPrefixMessages?.length)) {
      lastSkippedLeafId = leafId;
      return false;
    }

    const eventId = crypto.randomUUID();
    const abortController = new AbortController();
    const job = {
      eventId, boundary, staged, threshold,
      sessionId: manager.getSessionId(),
      snapshotLeafId: leafId,
      firstKeptEntryId: preparation.firstKeptEntryId,
      tokensBefore: preparation.tokensBefore ?? currentTokens,
      abortController,
      promise: null,
    };
    inFlight = job;

    emit({
      type: "async_compaction",
      eventId,
      state: "running",
      before: job.tokensBefore,
      threshold,
      contextWindow: policy.contextWindow,
      anchorEntryId: leafId,
      timestamp: new Date().toISOString(),
    });

    job.promise = runSummarization(job, preparation, session.model || model);
    return true;
  }

  // Hook safe pre-request / post-turn boundaries on the session so a ready
  // background summary is spliced BEFORE Pi sends the next request or decides
  // to run a blocking synchronous compaction.
  const originalCompactBeforeNext = typeof session._compactBeforeNextAssistantResponse === "function"
    ? session._compactBeforeNextAssistantResponse.bind(session)
    : null;
  if (originalCompactBeforeNext) {
    session._compactBeforeNextAssistantResponse = async (context) => {
      if (pendingCommit && shouldCommitBeforeNextRequest()) {
        commitPending();
      }
      return await originalCompactBeforeNext(context);
    };
  }

  const originalCheckCompaction = typeof session._checkCompaction === "function"
    ? session._checkCompaction.bind(session)
    : null;
  if (originalCheckCompaction) {
    session._checkCompaction = async (assistantMessage, skipAbortedCheck = true, toolResults = []) => {
      // Pi ignores responses older than the latest compaction. Let it inspect
      // failed or truncated responses before appending a new boundary.
      const stopReason = assistantMessage.stopReason;
      if (pendingCommit && stopReason !== "error" && stopReason !== "length" &&
          (!getPolicy() || stopReason !== "toolUse" || needsHardLimitCommit())) {
        commitPending();
      }
      return await originalCheckCompaction(assistantMessage, skipAbortedCheck, toolResults);
    };
  }

  function observeEvent(event) {
    if (disposed || !isCurrentSession()) return;
    getPolicy()?.observe(event);
    if (event.type==="agent_start" && inFlight?.boundary && !inFlight.staged) cancel();
    if (event.type==="agent_settled" && event.aborted) {cancel();return;}
    if (event.type === "compaction_start") {
      // Manual or synchronous overflow compaction supersedes any in-flight async compaction.
      cancel("cancelled");
      return;
    }
    if (event.type === "compaction_end" && event.result && !event.aborted) {
      lastCommittedLeafId = session.sessionManager.getLeafId();
      return;
    }
    if (event.type === "turn_end" && !["error","length","aborted"].includes(event.message?.stopReason)) {
      queueMicrotask(() => {
        if (disposed || !isCurrentSession()) return;
        if (!pendingCommit) {
          maybeTrigger();
        }
      });
      return;
    }
    if (event.type === "agent_settled") {
      queueMicrotask(() => {
        if (disposed || !isCurrentSession()) return;
        if (pendingCommit) {
          commitPending();
        } else if (!event.aborted) {
          getPolicy()?.idle(()=>maybeTrigger("idle"));
          maybeTrigger("settled");
        }
      });
    }
  }

  function beforePrepareRequest() {
    if (pendingCommit && shouldCommitBeforeNextRequest()) {
      commitPending();
    }
  }

  function setEnabled(enabled) {
    if (!enabled) {
      cancel("cancelled");
    } else if (isSessionIdleForCommit()) {
      maybeTrigger();
    }
  }

  function dispose() {
    disposed = true;
    cancel("cancelled");
    if (originalCompactBeforeNext) {
      session._compactBeforeNextAssistantResponse = originalCompactBeforeNext;
    }
    if (originalCheckCompaction) {
      session._checkCompaction = originalCheckCompaction;
    }
  }

  return {
    observeEvent,
    beforePrepareRequest,
    maybeTrigger,
    commitPending,
    cancel,
    discardStaged() {
      if (inFlight?.staged || pendingCommit?.staged) cancel();
    },
    setEnabled,
    dispose,
    get active() {
      return Boolean(inFlight || pendingCommit);
    },
    get activeEventId() {
      return inFlight?.eventId || pendingCommit?.eventId || "";
    },
    get inFlightPromise() {
      return inFlight?.promise || null;
    },
  };
}
