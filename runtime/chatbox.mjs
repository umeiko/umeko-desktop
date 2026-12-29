// Desktop delivery tool. Persist references in Pi's own toolResult details;
// never insert base64 payloads into the model context or execute/open a file.
import { Type } from "typebox";
import { stat, realpath } from "node:fs/promises";
import { basename, extname, isAbsolute, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { homedir } from "node:os";

import { webviewStatus } from "./webview-component.mjs";
import { currentRemoteSessionFs, REMOTE_PREVIEW_DOWNLOAD_LIMIT } from "./remote-session-fs.mjs";
import { nativePathFromUri } from "./remote-paths.mjs";

export const CHATBOX_TOOL = "submit_to_chatbox";
const DELIVERY_TOOLS = new Set([CHATBOX_TOOL, "image_gen", "voice_gen", "video_gen"]);
export const isInlineAudio = path => /\.(wav|mp3|m4a|aac|ogg|opus|flac)$/i.test(path);
function artifactKind(path, requested, directory) {
  const image = /\.(png|jpe?g|webp|gif|bmp)$/i.test(path);
  const audio = isInlineAudio(path);
  const video = /\.(mp4|mov|webm|mkv|avi|mpeg|mpg|m4v|flv|wmv|m2ts)$/i.test(path);
  if (requested === "video" && (!video || directory)) throw new Error("请提供支持的视频文件，如 MP4、MOV、WebM 或 MKV");
  if (requested === "audio" && (!audio || directory)) throw new Error("Inline audio supports WAV, MP3, M4A, AAC, Ogg, Opus and FLAC files");
  if (requested === "image" && (!image || directory)) throw new Error("图片仅支持 PNG、JPEG、WebP、GIF、BMP");
  if (directory) return "folder";
  return documentKind(path, requested) || (video ? "video" : requested === "file" ? "file" : image ? "image" : audio ? "audio" : "file");
}
function documentKind(path, requested) {
  if (['markdown','code','text'].includes(requested)) return requested;
  if (requested === 'image') return '';
  const suffix = extname(path).slice(1).toLowerCase(), name = basename(path).toLowerCase();
  if (['md','markdown','mdown'].includes(suffix)) return 'markdown';
  if (['dockerfile','makefile','cmakelists.txt','.gitignore','.env'].includes(name)) return 'code';
  if (['txt','log','csv','tsv','rst','text'].includes(suffix)) return 'text';
  if ('c h cpp hpp cxx cc cs java kt go rs py pyw js mjs cjs jsx ts tsx json jsonc yaml yml toml ini cfg conf css scss html htm xml svg sh bash zsh fish ps1 bat cmd sql diff patch vue svelte qml cmake rb php lua dart swift r asm'.split(' ').includes(suffix)) return 'code';
  return '';
}
export function chatboxItems(name, result) {
  const payload = result?.details?.umekoChatbox;
  return DELIVERY_TOOLS.has(name) && !result?.isError && payload?.version === 1 && Array.isArray(payload.items) ? payload.items.slice(0, 12) : [];
}

// Shared path-only delivery for tools that create local artifacts. Native custom
// entries preserve nested calls while details serve live and restored tool rows.
export function deliverChatboxItems(pi, toolCallId, items, extra = {}) {
  pi.appendEntry("umeko-chatbox", {version: 1, toolCallId, items});
  return {content: [{type: "text", text: JSON.stringify({
    // Remote items show a local copy; the model keeps working with the server path.
    submitted: items.map(({path, serverPath, source, kind, title}) => ({path: source === "remote" ? serverPath : path, kind, title})), ...extra,
  })}], details: {umekoChatbox: {version: 1, items}}};
}

// A server file or folder in a remote session. Files up to the download limit
// are copied into the preview cache; larger files and folders keep the intended
// cache path and the desktop fetches them when opened.
async function remoteChatboxItem(remoteFs, input, raw, ctx, signal) {
  if (/^file:/i.test(raw)) raw = nativePathFromUri(raw, remoteFs.platform);
  else if (/^[a-z][a-z\d+.-]*:/i.test(raw) && !/^[a-z]:[\\/]/i.test(raw)) throw new Error("请提供本地文件路径；远程图片请先下载到工作目录");
  const serverPath = await remoteFs.resolve(raw, {mirrorDir: ctx.cwd}, signal);
  const info = await remoteFs.stat(serverPath, signal);
  if (!info) throw Object.assign(new Error("文件不存在"), {code: "ENOENT"});
  if (!info.isFile && !info.isDirectory) throw new Error("只支持普通文件或目录");
  const name = basename(remoteFs.cachePath(serverPath));
  const kind = artifactKind(serverPath, input.kind, info.isDirectory);
  const size = Number(info.size) || 0;
  const tooLarge = info.isFile && size > REMOTE_PREVIEW_DOWNLOAD_LIMIT;
  const path = info.isFile && !tooLarge ? await remoteFs.download(serverPath, signal) : remoteFs.cachePath(serverPath);
  const title = input.title?.trim() || name;
  return {path, name, kind,
    // serverBytes marks a whole copy held here: the desktop shows it as is (with
    // the other delivered images) instead of reading the server file again.
    title, caption: input.caption || "", bytes: size, ...(info.isFile && !tooLarge ? {serverBytes: size} : {}),
    ...(Number.isFinite(info.modifiedAtMs) ? {modified: info.modifiedAtMs} : {}),
    ...remoteFs.sourceFields(serverPath),
    ...(tooLarge ? {previewNote: `文件超过 ${REMOTE_PREVIEW_DOWNLOAD_LIMIT / 1024 / 1024} MiB，聊天中不生成预览，打开时从服务器下载`} : {})};
}

export function chatboxExtension(pi, getWebview = () => ({}), onDelivery = () => {}, getRemoteFs = currentRemoteSessionFs) {
  pi.registerTool({
    name: CHATBOX_TOOL, label: "展示产物与网页", exposure: "direct",
    description: "Show artifacts directly in Umeko chat. Accept local files/folders as absolute paths, file URLs or workspace-relative paths, and HTTP(S) URLs. Images preview inline independently of model vision support. Submit video files with kind video or auto. A click opens the built-in player. HTTP(S) links open as webpages. Markdown, source code and plain text open in the side pane. Markdown offers source/rendered views; local static HTML offers source/webpage views when the WebView component is available. The desktop remembers the user's view choice globally per file type. Large/complex files use bounded partial, simplified or source previews. Other files have cards for opening or revealing their folder. Webpage/HTML opening follows the user's embedded-view/system-browser preference; automatic opening can be disabled. Users can click delivered cards to reopen previews. URL context actions open the system browser, copy the URL or attach it to chat. Download remote images before submitting them as inline images.",
    promptSnippet: "Use submit_to_chatbox to show artifacts, audio, images, videos, documents, code or webpages in Umeko. Local audio plays inline. Submit video files by path for click-to-play preview.",
    promptGuidelines: ["For a better user experience, after creating or updating a user-facing artifact, prefer submitting its local path with submit_to_chatbox rather than only mentioning its path. Also use it when the user asks to see an image or receive a generated/downloaded file. Markdown, code and text are previewed in the side pane; images render independently of model vision support. Large-file previews may be truncated or simplified; the original file remains available."],
    parameters: Type.Object({items: Type.Array(Type.Object({
      path: Type.String({minLength: 1, maxLength: 8192, description: "File or folder path, file URL or HTTP(S) link"}),
      kind: Type.Optional(Type.Union([Type.Literal("auto"), Type.Literal("image"), Type.Literal("audio"), Type.Literal("video"), Type.Literal("file"), Type.Literal("web"), Type.Literal("markdown"), Type.Literal("code"), Type.Literal("text")], {description: "Preview type, inferred from the path by default"})),
      title: Type.Optional(Type.String({maxLength: 160, description: "Display title for the item"})),
      caption: Type.Optional(Type.String({maxLength: 1000, description: "Short note accompanying the item"})),
    }), {minItems: 1, maxItems: 12, description: "Artifacts to show in chat, in display order"})}),
    async execute(_id, params, signal, _update, ctx) {
      const items = [], errors = [];
      let webview;
      for (const input of params.items) {
        if (signal?.aborted) throw new Error("提交已取消");
        try {
          let path = input.path.trim();
          if (/[\0\r\n]/.test(path)) throw new Error("路径包含无效字符");
          if (/^https?:/i.test(path)) {
            if (input.kind === "video") throw new Error("请先将视频保存到工作区，再提交视频文件路径");
            const url = new URL(path);
            if (!['http:', 'https:'].includes(url.protocol) || !url.hostname || url.username || url.password) throw new Error("请使用不含账号密码的 HTTP(S) 网址");
            webview = await webviewStatus(getWebview());
            items.push({path:url.href, url:url.href, name:url.hostname, kind:'web', title:input.title?.trim() || url.hostname, caption:input.caption || '', presentation:webview.status === 'ready' ? 'webview' : 'external'});
            continue;
          }
          if (input.kind === 'web') throw new Error("网页仅支持 HTTP(S) 网址");
          const remoteFs = getRemoteFs();
          if (remoteFs) {
            const item = await remoteChatboxItem(remoteFs, input, path, ctx, signal);
            items.push(item);
            if (item.kind !== "folder" && /\.html?$/i.test(item.serverPath)) webview ||= await webviewStatus(getWebview());
            continue;
          }
          if (/^file:/i.test(path)) path = fileURLToPath(path);
          else if (/^[a-z][a-z\d+.-]*:/i.test(path) && !/^[a-z]:[\\/]/i.test(path)) throw new Error("请提供本地文件路径；远程图片请先下载到工作目录");
          if (/^~(?=[/\\]|$)/.test(path)) path = homedir() + path.slice(1);
          path = await realpath(isAbsolute(path) ? path : resolve(ctx.cwd, path));
          const info = await stat(path);
          if (!info.isFile() && !info.isDirectory()) throw new Error("只支持普通文件或目录");
          items.push({path, name: basename(path), kind: artifactKind(path, input.kind, info.isDirectory()),
            title: input.title?.trim() || basename(path), caption: input.caption || "", bytes: info.size, modified: info.mtimeMs});
          if (info.isFile() && /\.html?$/i.test(path)) webview ||= await webviewStatus(getWebview());
        } catch (error) { errors.push({path: input.path, message: error.code === "ENOENT" ? "文件不存在" : error.message}); }
      }
      if (!items.length) {
        onDelivery(_id, [], errors.length);
        throw new Error(errors.map(item => `${item.path}: ${item.message}`).join("\n"));
      }
      // Nested tool results keep only a bounded call summary in Pi. A native
      // custom entry preserves delivery details on the same branch as the call.
      const result = deliverChatboxItems(pi, _id, items, {errors,
        ...(getWebview().autoOpen === false ? {autoOpen:false} : {}), ...(webview ? {webview} : {})});
      onDelivery(_id, items, errors.length);
      return result;
    },
  });
}
