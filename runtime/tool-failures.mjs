import { createHash } from "node:crypto";

const reminder = "This call keeps failing. Pause, re-read the error, and try a different approach.";

function canonical(value) {
  if (Array.isArray(value)) return value.map(canonical);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
}

function normalizeError(error) {
  // Anchor volatile fields to log delimiters, never arbitrary path components,
  // array indexes, exit codes, source locations or other numeric data.
  return error.trim().replace(/\s+/g, " ")
    .replace(/(^|[\s,;([{])(p?pid)\s*[:=]\s*\d+(?=$|[\s)\]}]|[,;:](?=\s|$))/gi,
      (_, prefix, label) => prefix + label.toLowerCase() + "=<pid>")
    .replace(/(^|\s)(process|worker|daemon|child)\[\d+\](?=[:\s]|$)/gi, "$1$2[<pid>]")
    .replace(/(^|[\s=,;([{])\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?(?=$|[\s,;:)\]}])/g, "$1<ts>")
    .replace(/(^|\s)(temp(?:orary)?[_-]?id)[:=]\s*(?:[a-f0-9]{16,64}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})(?=$|[\s,;])/gi, "$1$2=<temp>");
}

const errorFields = ["exitCode", "exit_code", "code", "status", "error", "reason"];

function stableError(value) {
  if (typeof value === "string") return normalizeError(value);
  if (Array.isArray(value)) return value.map(stableError);
  if (!value || typeof value !== "object") return value;
  return Object.fromEntries(Object.keys(value).sort()
    .filter(key => !/^(?:p?pid|job_?id|duration_?ms|started_?at|ended_?at|timestamp)$/i.test(key))
    .map(key => [key, stableError(value[key])]));
}

function signature({ toolName, input, content, details, structuredContent }) {
  // JSON array boundaries distinguish separate blocks from embedded newlines.
  const blocks = content.filter(part => part.type === "text" && part.text !== reminder)
    .map(part => normalizeError(part.text));
  const fields = [details, structuredContent].map(source => Object.fromEntries(
    errorFields.filter(key => source?.[key] !== undefined)
      .map(key => [key, stableError(source[key])])));
  const fallback = blocks.length ? null : stableError(structuredContent ?? details);
  return createHash("sha256").update(JSON.stringify([toolName, canonical(input ?? {}), blocks, fields, fallback])).digest("hex");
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
