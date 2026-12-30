import { createHash } from "node:crypto";

const reminder = "This call keeps failing. Pause, re-read the error, and try a different approach.";

function canonical(value) {
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) return value.map(canonical);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
}

function normalizeError(error) {
  // Anchor volatile fields to log delimiters, never arbitrary path components,
  // array indexes, exit codes, source locations or other numeric data.
  return error.trim().replace(/\s+/g, " ")
    .replace(/(^|[\s,;([{])(p?pid)\s*[:=]\s*\d+\b(?![\\/])/gi,
      (_, prefix, label) => prefix + label.toLowerCase() + "=<pid>")
    .replace(/(^|\s)(process|worker|daemon|child)\[\d+\](?=[:\s]|$)/gi, "$1$2[<pid>]")
    .replace(/(^|[\s=,;([{])\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?(?=$|[\s,;:)\]}])/g, "$1<ts>")
    .replace(/(^|\s)(temp(?:orary)?[_-]?id)[:=]\s*(?:[a-f0-9]{16,64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})(?=$|[\s,;])/gi, "$1$2=<temp>");
}

function signature({ toolName, input, content, details, structuredContent }) {
  const error = content.findLast(part => part.type === "text" && part.text !== reminder)?.text
    ?? JSON.stringify(structuredContent ?? details ?? "");
  return createHash("sha256").update(JSON.stringify([toolName, canonical(input ?? {}), normalizeError(error)])).digest("hex");
}

// Keep only the current uninterrupted run in this Pi session.
export function toolFailureExtension(pi) {
  let lastSignature = null, consecutiveCount = 0;
  const reset = () => { lastSignature = null; consecutiveCount = 0; };
  pi.on("session_start", reset);
  pi.on("message_start", ({ message }) => { if (message.role === "user") reset(); });
  pi.on("tool_result", event => {
    if (!event.isError) return reset();
    const key = signature(event);
    consecutiveCount = key === lastSignature ? consecutiveCount + 1 : 1;
    lastSignature = key;
    if (consecutiveCount < 3 || event.content.at(-1)?.text === reminder) return;
    // Pi discards structuredContent on text replacement unless supplied again.
    return { content: [...event.content, { type: "text", text: reminder }],
      structuredContent: event.structuredContent, details: event.details };
  });
}
