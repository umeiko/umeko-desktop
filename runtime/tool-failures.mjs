const reminder = "This call keeps failing. Pause, re-read the error, and try a different approach.";

function signature({ toolName, input, content, details, structuredContent }) {
  const args = Object.entries(input ?? {}).sort(([a], [b]) => a.localeCompare(b));
  const target = args.map(([key, value]) => [key, typeof value === "string" ? value.trim() : value]);
  const error = content.findLast(part => part.type === "text" && part.text !== reminder)?.text
    ?? JSON.stringify(structuredContent ?? details ?? "");
  return JSON.stringify([toolName.slice(0, 128), JSON.stringify(target).slice(0, 2048),
    error.slice(-1024).trim().replace(/\s+/g, " ")]);
}

// Each Pi extension instance owns one session. Keep only the last four
// failures since the last success, including interleaved failed attempts.
export function toolFailureExtension(pi) {
  const recent = [];
  const reset = () => { recent.length = 0; };
  pi.on("session_start", reset);
  pi.on("message_start", ({ message }) => { if (message.role === "user") reset(); });
  pi.on("tool_result", event => {
    if (!event.isError) return reset();
    const key = signature(event);
    recent.push(key);
    if (recent.length > 4) recent.shift();
    if (recent.filter(item => item === key).length < 3 || event.content.at(-1)?.text === reminder) return;
    // Pi discards structuredContent on text replacement unless supplied again.
    return { content: [...event.content, { type: "text", text: reminder }],
      structuredContent: event.structuredContent, details: event.details };
  });
}
