// Zero-dependency Pi Extension injected into an externally installed Pi (--mode rpc)
// so External Pi sessions can use Umeko desktop tools, cross-session messaging,
// right-pane previews, tool approval dialogs, and subagent progress reporting.
import { stat, realpath } from "node:fs/promises";
import { basename, extname, isAbsolute, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const CONTROL_URL = (process.env.UMEKO_EXT_PI_CONTROL_URL || "").replace(/\/$/, "");
const CONTROL_TOKEN = process.env.UMEKO_EXT_PI_TOKEN || "";
const PERMISSION_MODE = process.env.UMEKO_EXT_PI_PERMISSION_MODE || "auto";
const DEFAULT_CWD = process.env.UMEKO_EXT_PI_WORKSPACE || process.cwd();

const MUTATING_TOOLS = new Set(["bash", "powershell", "write", "edit", "apply_patch"]);
const CODE_EXTS = new Set(
  "c h cpp hpp cxx cc cs java kt go rs py pyw js mjs cjs jsx ts tsx json jsonc yaml yml toml ini cfg conf css scss html htm xml svg sh bash zsh fish ps1 bat cmd sql diff patch vue svelte qml cmake rb php lua dart swift r asm".split(" ")
);
const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico", "avif"]);
const AUDIO_EXTS = new Set(["wav", "mp3", "m4a", "aac", "ogg", "opus", "flac"]);
const VIDEO_EXTS = new Set(["mp4", "mov", "webm", "mkv", "avi", "mpeg", "mpg", "m4v", "flv", "wmv", "m2ts"]);

async function postHost(pathname, body, signal) {
  if (!CONTROL_URL) return { ok: false, error: "Umeko host control endpoint is unavailable" };
  const response = await fetch(CONTROL_URL + pathname, {
    method: "POST",
    headers: {
      Authorization: "Bearer " + CONTROL_TOKEN,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal,
  });
  const text = await response.text();
  try {
    return JSON.parse(text);
  } catch {
    return { ok: response.ok, status: response.status, text };
  }
}

function inferKind(filePath, requested) {
  const req = String(requested || "").toLowerCase();
  const suffix = extname(filePath).slice(1).toLowerCase();
  if (VIDEO_EXTS.has(suffix) && ["", "auto", "file", "video"].includes(req)) return "video";
  if (req === "video") throw new Error("Submit a video file such as MP4, MOV, WebM or MKV");
  if (["image", "markdown", "code", "text", "web", "audio", "file"].includes(req)) return req;
  const name = basename(filePath).toLowerCase();
  if (IMAGE_EXTS.has(suffix)) return "image";
  if (AUDIO_EXTS.has(suffix)) return "audio";
  if (["html", "htm"].includes(suffix)) return "web";
  if (["md", "markdown", "mdown"].includes(suffix)) return "markdown";
  if (["txt", "log", "csv", "tsv", "rst", "text"].includes(suffix)) return "text";
  if (["dockerfile", "makefile", "cmakelists.txt", ".gitignore", ".env"].includes(name) || CODE_EXTS.has(suffix)) return "code";
  return "file";
}

async function normalizeChatboxItem(raw, cwd) {
  if (!raw || typeof raw !== "object") return null;
  if (typeof raw.url === "string" && /^https?:\/\//i.test(raw.url.trim())) {
    const url = raw.url.trim();
    return { url, kind: "web", title: String(raw.title || url) };
  }
  let rawPath = String(raw.path || "").trim();
  if (!rawPath) return null;
  if (/^file:/i.test(rawPath)) {
    try { rawPath = fileURLToPath(rawPath); } catch {}
  }
  const abs = isAbsolute(rawPath) ? rawPath : resolve(cwd || DEFAULT_CWD, rawPath);
  const resolved = await realpath(abs);
  const info = await stat(resolved);
  const kind = info.isDirectory() ? "folder" : inferKind(resolved, raw.kind);
  return {
    path: resolved,
    kind,
    title: String(raw.title || basename(resolved)),
    size: info.size,
  };
}

export default function umekoExternalPiExtension(pi) {
  if (!pi || typeof pi.registerTool !== "function") return;

  // 1. Umeko desktop control & cross-session communication (sessions.send / status / result, widgets, themes, etc.)
  pi.registerTool({
    name: "umeko_desktop",
    label: "Umeko Desktop",
    description:
      "Interact with the Umeko Desktop host: cross-session messaging (sessions.list, sessions.send, sessions.status, sessions.result), widgets (widgets.list, widgets.docs, widgets.call), local capabilities, themes, and help.",
    parameters: {
      type: "object",
      properties: {
        operation: {
          type: "string",
          description: "Operation name, e.g. 'help', 'sessions.list', 'sessions.send', 'sessions.status', 'sessions.result', 'widgets.list', 'localCapabilities.get'.",
        },
        arguments: {
          type: "object",
          description: "Operation parameters object.",
          additionalProperties: true,
        },
      },
      required: ["operation"],
    },
    async execute(_toolCallId, params, signal) {
      const result = await postHost(
        "/control",
        { operation: String(params?.operation || ""), arguments: params?.arguments || {} },
        signal
      );
      return {
        content: [{ type: "text", text: JSON.stringify(result) }],
        isError: result && result.ok === false,
        details: { umekoControl: result },
      };
    },
  });

  // 2. Super Agent (全局智能体) communication
  pi.registerTool({
    name: "super_agent",
    label: "Super Agent",
    description: "Communicate with Umeko persistent Super Agents (全局智能体): list, send tasks, check status, or reply.",
    parameters: {
      type: "object",
      properties: {
        action: { type: "string", description: "Action such as 'list', 'send', 'status', 'result', or 'reply'." },
        id: { type: "string", description: "Target Super Agent ID (optional)." },
        task: { type: "string", description: "Task or message text." },
        message: { type: "string", description: "Optional message text." },
      },
      required: ["action"],
      additionalProperties: true,
    },
    async execute(_toolCallId, params, signal) {
      const result = await postHost(
        "/control",
        { operation: "super_agent", arguments: params || {} },
        signal
      );
      return {
        content: [{ type: "text", text: JSON.stringify(result) }],
        isError: result && result.ok === false,
        details: { umekoControl: result },
      };
    },
  });

  // 3. Submit local files/webpages/images to Umeko's right-side preview pane
  pi.registerTool({
    name: "submit_to_chatbox",
    label: "Submit to Umeko Preview",
    description:
      "Submit local files (HTML, Markdown, code, images, audio, video) or URLs to Umeko Desktop. Click video cards to play them.",
    parameters: {
      type: "object",
      properties: {
        items: {
          type: "array",
          description: "Files or URLs to display in Umeko.",
          items: {
            type: "object",
            properties: {
              path: { type: "string", description: "Local file path." },
              url: { type: "string", description: "HTTP(S) URL." },
              kind: { type: "string", description: "Optional kind: web, markdown, code, text, image, audio, video, file." },
              title: { type: "string", description: "Optional display title." },
            },
          },
        },
      },
      required: ["items"],
    },
    async execute(toolCallId, params, signal, _onUpdate, ctx) {
      const rawItems = Array.isArray(params?.items) ? params.items.slice(0, 12) : [];
      const items = [];
      const errors = [];
      for (const entry of rawItems) {
        try {
          const normalized = await normalizeChatboxItem(entry, ctx?.cwd);
          if (normalized) items.push(normalized);
        } catch (err) {
          errors.push(String(err?.message || err));
        }
      }
      if (!items.length) {
        return {
          content: [{ type: "text", text: JSON.stringify({ ok: false, error: errors.join("; ") || "No valid items to submit" }) }],
          isError: true,
        };
      }
      if (typeof pi.appendEntry === "function") {
        try { pi.appendEntry("umeko-chatbox", { version: 1, toolCallId, items }); } catch {}
      }
      try { await postHost("/chatbox", { toolCallId, items }, signal); } catch {}
      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            submitted: items.map(({ path, url, kind, title }) => ({ path, url, kind, title })),
          }),
        }],
        details: { umekoChatbox: { version: 1, items } },
      };
    },
  });

  // 4. Optional Ask-mode tool approval hook surfaced via Pi RPC extension_ui_request
  if (typeof pi.on === "function" && PERMISSION_MODE === "ask") {
    pi.on("tool_call", async (event, ctx) => {
      if (!event || !MUTATING_TOOLS.has(event.toolName)) return;
      if (!ctx?.ui || typeof ctx.ui.confirm !== "function") return;
      const preview = JSON.stringify(event.input || {}).slice(0, 320);
      const allowed = await ctx.ui.confirm(
        `允许外部 Pi 执行 ${event.toolName}？`,
        preview
      );
      if (!allowed) {
        return { block: true, reason: "用户拒绝了本次工具调用" };
      }
    });
  }

  // 5. Forward @gotgenes/pi-subagents public event bus snapshots to Umeko UI if present
  if (pi.events && typeof pi.events.on === "function") {
    const channels = ["created", "started", "resuming", "completed", "failed", "resumed", "update", "steered", "compacted"];
    for (const channel of channels) {
      pi.events.on(`subagent:${channel}`, payload => {
        postHost("/subagent", { channel, payload }).catch(() => {});
      });
    }
  }
}
