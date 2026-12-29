// Context accounting shared by compaction and archive projections.
// Pi's provider usage is authoritative for the prefix ending at its last
// assistant reply. Newer messages use this deliberately conservative UTF-8
// byte estimate so CJK text is not under-counted.

export function textTokens(text) {
  const value = String(text || "");
  if (!value) return 0;
  return Math.ceil(Buffer.byteLength(value, "utf8") / 3.5);
}

export function sliceByTokens(text, maxTokens) {
  const value = String(text || "");
  const budget = Number(maxTokens);
  if (!value || !Number.isFinite(budget) || budget <= 0) return "";
  if (textTokens(value) <= budget) return value;
  const bytes = Buffer.from(value);
  let end = Math.floor(Math.floor(budget) * 3.5);
  while (end && (bytes[end] & 0xc0) === 0x80) end--;
  return bytes.toString("utf8", 0, end);
}

export function usagePromptTokens(usage) {
  if (!usage || typeof usage !== "object") return 0;
  return (Number(usage.input) || 0) + (Number(usage.cacheRead) || 0) + (Number(usage.cacheWrite) || 0);
}

export function usageContextTokens(usage) {
  if (!usage || typeof usage !== "object") return 0;
  const sum = usage.totalTokens || (usagePromptTokens(usage) + (Number(usage.output) || 0));
  return Number.isFinite(sum) && sum > 0 ? sum : 0;
}

function visibleBlocks(message) {
  if (!message) return [];
  if (Array.isArray(message.content)) return message.content;
  if (typeof message.content === "string") return [{ type: "text", text: message.content }];
  return [];
}

function imageTokens(block, piEstimateTokens) {
  if (typeof piEstimateTokens === "function") {
    try {
      const value = piEstimateTokens({role:"user", content:[block]});
      if (Number.isFinite(value) && value > 0) return value;
    } catch {}
  }
  return 1200; // Pi 1.5.2 ESTIMATED_IMAGE_CHARS / 4
}

export function messageTokens(message, piEstimateTokens) {
  if (!message || typeof message !== "object") return 0;
  let total = 4;
  const role = message.role;
  if (role === "system") {
    for (const section of Object.values(message.sections || {}))
      if (typeof section === "string") total += textTokens(section);
    if (message.toolsAdded) total += textTokens(JSON.stringify(message.toolsAdded));
  }
  if (role === "bashExecution") return total + textTokens(message.command) + textTokens(message.output);
  if (role === "compactionSummary" || role === "branchSummary") {
    return total + textTokens(message.summary || message.text || "");
  }
  for (const block of visibleBlocks(message)) total += blockTokens(block, piEstimateTokens);
  return total;
}

function blockTokens(block, piEstimateTokens) {
  if (!block || typeof block !== "object") return 0;
  switch (block.type) {
    case "text": return textTokens(block.text || "");
    case "thinking": return textTokens(block.thinking || block.text || "");
    case "toolCall": return textTokens(block.name || "") + textTokens(JSON.stringify(block.arguments ?? {}));
    case "image": return imageTokens(block, piEstimateTokens);
    default: return 0;
  }
}

export function messagesTokens(messages, piEstimateTokens) {
  return Array.isArray(messages) ? messages.reduce((sum, message) => sum + messageTokens(message, piEstimateTokens), 0) : 0;
}

export function estimatePressure(session, api = {}, fallbackMessages = []) {
  let projection;
  try { projection = session?.sessionManager?.buildSessionProjection?.(); } catch {}
  if (!projection && Array.isArray(fallbackMessages)) projection = { messages: fallbackMessages };
  const messages = projection?.messages || fallbackMessages || [];
  let pi = null;
  try {
    if (projection && typeof api?.estimateProjectedContextTokens === "function") {
      pi = api.estimateProjectedContextTokens(projection, session?.sessionManager?.getBranch?.() || []);
    }
  } catch {}
  if (!pi || typeof pi !== "object") pi = { lastUsageIndex: null, usageTokens: 0 };
  const lastUsageIndex = pi.lastUsageIndex === null || pi.lastUsageIndex === undefined ? null : pi.lastUsageIndex;
  const trailing = lastUsageIndex === null ? messages : messages.slice(lastUsageIndex + 1);
  const trailingEstimate = messagesTokens(trailing, api?.estimateTokens);
  const measuredTokens = lastUsageIndex !== null && Number.isFinite(Number(pi.usageTokens)) ? Number(pi.usageTokens) : null;
  const pressureTokens = measuredTokens !== null ? measuredTokens + trailingEstimate : trailingEstimate;
  return {
    displayUsage: session?.getContextUsage?.() ?? null,
    pressureTokens,
    measuredTokens,
    trailingEstimate,
    source: measuredTokens !== null ? "pi-usage+utf8-trailing" : "utf8-estimate",
  };
}
