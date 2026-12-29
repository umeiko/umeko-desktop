// Generation uses Umeko's private gateway; provider credentials stay in Python.
// Results contain local references only, independently of the chat model's vision.
import { Type } from "typebox";
import { createHash, randomInt } from "node:crypto";
import { open, readFile, realpath, unlink } from "node:fs/promises";
import { basename, extname, isAbsolute, join, relative, resolve, sep } from "node:path";
import { deliverChatboxItems, isInlineAudio } from "./chatbox.mjs";
import { currentRemoteSessionFs } from "./remote-session-fs.mjs";
import { joinRemotePath, joinRemoteRel, relPathUnder } from "./remote-paths.mjs";

const optionalString = maxLength => Type.Optional(Type.String({minLength: 1, maxLength}));
const formats = values => Type.Optional(Type.Union(values.map(value => Type.Literal(value))));
const filename = optionalString(180);
const audioLimit = 16 * 1024 * 1024;
const audioExtensions = new Set([".wav", ".mp3", ".mpga", ".m4a", ".mp4", ".webm", ".ogg", ".flac"]);
const mimeExtensions = new Map([
  ["image/png", ["png"]], ["image/jpeg", ["jpg", "jpeg"]], ["image/webp", ["webp"]],
  ["audio/mpeg", ["mp3"]], ["audio/mp3", ["mp3"]], ["audio/opus", ["opus"]],
  ["audio/ogg", ["ogg", "opus"]], ["audio/aac", ["aac"]], ["audio/flac", ["flac"]],
  ["audio/wav", ["wav"]], ["audio/x-wav", ["wav"]], ["audio/pcm", ["pcm"]],
  ["audio/L16", ["pcm"]], ["application/octet-stream", ["pcm"]],
  ["video/mp4", ["mp4"]],
]);

export function generationSelection(config, kind) {
  const selected = config?.generation?.[kind];
  return selected && typeof selected.provider === "string" && selected.provider.trim() &&
    typeof selected.model === "string" && selected.model.trim() ? selected : null;
}

const imageSeedEntry = "umeko-image-seed";
const seedLimit = 2 ** 31;
const isSeed = value => Number.isInteger(value) && value >= 0 && value < seedLimit;

// Catch standalone retry requests even if the model repeats its previous
// prompt verbatim. Leave edits, quoted text and more nuanced intent to the agent.
function freshImageRequest(branch) {
  const last = branch.findLast(entry => entry.message?.role === "user" || entry.customType === imageSeedEntry);
  const content = last?.message?.content;
  const text = Array.isArray(content) ? content.filter(part => part.type === "text").map(part => part.text).join("\n") : content;
  return typeof text === "string" && /^(?:请|帮我)?(?:再来一张|再画一张|换一张|换个版本|重新生成(?:一张)?|重新画一张|再生成一张|try another|regenerate)(?:吧)?[。！!.]?$/iu.test(text.trim());
}

// Pi custom entries follow the active branch across reloads and compaction.
// A fork can copy the entries, but gets its own session ID and initial seed.
function imageSeed(pi, ctx, requested) {
  const manager = ctx.sessionManager;
  const sessionId = manager?.getSessionId?.();
  const branch = manager?.getBranch?.() ?? [];
  const previous = branch.findLast(entry => entry.customType === imageSeedEntry &&
    entry.data?.sessionId === sessionId && isSeed(entry.data.seed))?.data;
  if (requested === undefined && previous) {
    if (!freshImageRequest(branch)) return {seed: previous.seed, explicit: previous.explicit === true};
    requested = "random";
  }
  const explicit = isSeed(requested);
  let seed = requested;
  if (!explicit) {
    do { seed = randomInt(seedLimit); } while (seed === previous?.seed);
  }
  const commit = () => {
    if (sessionId && manager.getSessionId() === sessionId &&
        (seed !== previous?.seed || explicit !== previous?.explicit))
      pi.appendEntry(imageSeedEntry, {sessionId, seed, explicit});
  };
  // Concurrent first calls must share a default. Commit overrides only on success.
  if (requested !== undefined) return {seed, explicit, commit};
  commit();
  return {seed, explicit};
}

function imagePromptGuide(selection, id, params, ctx, language) {
  if (!selection.promptInstructions) return;
  const key = createHash("sha256").update(JSON.stringify([selection.providerId, selection.promptInstructions])).digest("hex");
  const branch = ctx.sessionManager?.getBranch() || [];
  const assistant = branch.findLastIndex(({message}) => message?.role === "assistant" &&
    Array.isArray(message.content) && message.content.some(block => block.type === "toolCall" && block.id === id));
  // Earlier tools from the same assistant message have not been read by the model yet.
  const history = assistant < 0 ? branch : branch.slice(0, assistant);
  if (Object.keys(params).length && history.some(({message}) => message?.role === "toolResult" &&
      message.toolName === "image_gen" && !message.isError && message.details?.imagePromptInstructionsKey === key)) return;
  const next = language === "zh"
    ? "参考上面的说明整理本次请求，再带 prompt 调用 image_gen 生成图片。"
    : "Apply the instructions to the user's request, then call image_gen with a prompt to generate the image.";
  return {content: [{type: "text", text: `${selection.promptInstructions}\n\n${next}`}],
    details: {imagePromptInstructionsKey: key}};
}

function speechPromptGuide(selection, id, params, ctx, language) {
  if (!selection.promptInstructions) return;
  const key = createHash("sha256").update(JSON.stringify([selection.providerId, selection.promptInstructions])).digest("hex");
  const branch = ctx.sessionManager?.getBranch() || [];
  const assistant = branch.findLastIndex(({message}) => message?.role === "assistant" &&
    Array.isArray(message.content) && message.content.some(block => block.type === "toolCall" && block.id === id));
  const history = assistant < 0 ? branch : branch.slice(0, assistant);
  if (Object.keys(params).length && history.some(({message}) => message?.role === "toolResult" &&
      message.toolName === "voice_gen" && !message.isError && message.details?.speechPromptInstructionsKey === key)) return;
  const next = language === "zh"
    ? "参考上面的表现力标签与语气说明整理台词，再带 text（及可选 instructions / lang）调用 voice_gen 合成语音。"
    : "Apply the expressive prosody guide above, then call voice_gen with text (and optional instructions / lang) to synthesize speech.";
  return {content: [{type: "text", text: `${selection.promptInstructions}\n\n${next}`}],
    details: {speechPromptInstructionsKey: key}};
}

function checkFilename(value) {
  if (value === undefined) return;
  if (typeof value !== "string" || !value || value.length > 180 ||
      /[<>:"/\\|?*\x00-\x1f]/.test(value) || /[. ]$/.test(value) || value.startsWith(".") ||
      /^(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)/i.test(value))
    throw new Error("output_filename must be a plain filename without a directory or reserved characters");
}

// The desktop supplies a single instance folder, never a model-supplied path.
async function generationDirectory(cwd, folder) {
  if (!folder) return cwd;
  checkFilename(folder);
  const output = join(cwd, folder, "output");
  if (relative(output, await realpath(output)))
    throw new Error("Cowork output directory is redirected");
  return output;
}

function checkResult(item, kind, suppliedExtension) {
  const extensions = mimeExtensions.get(item?.mimeType);
  const extension = String(item?.extension || "").replace(/^\./, "").toLowerCase();
  const expectedMedia = kind === "image" ? item?.mimeType?.startsWith("image/") : kind === "video" ? item?.mimeType === "video/mp4" :
    item?.mimeType?.startsWith("audio/") || item?.mimeType === "application/octet-stream";
  if (!extensions?.includes(extension) || !expectedMedia)
    throw new Error("Generation gateway returned an unsupported media format");
  if (typeof item.data !== "string" || !item.data.length || item.data.length > 90 * 1024 * 1024 ||
      item.data.length % 4 !== 0 || !/^[A-Za-z0-9+/]+={0,2}$/.test(item.data))
    throw new Error("Generation gateway returned invalid or oversized media data");
  // Never discard a paid image when local conversion was unavailable. Use
  // the verified native extension, keeping aliases such as .jpeg when valid.
  if (kind !== "image" && suppliedExtension && !extensions.includes(suppliedExtension))
    throw new Error("output_filename extension does not match the generated media format");
  return {data: Buffer.from(item.data, "base64"),
    extension: extensions.includes(suppliedExtension) ? suppliedExtension : extension};
}

function videoProgress(event, language) {
  const status = String(event.status || "").toLowerCase();
  const state = ["queued", "pending"].includes(status) ? 0 :
    ["completed", "succeeded", "done"].includes(status) ? 2 :
    ["failed", "error", "cancelled", "canceled"].includes(status) ? 3 : 1;
  const label = (language === "zh" ? ["排队中", "生成中", "已完成", "失败"] :
    ["Queued", "Generating", "Completed", "Failed"])[state];
  return {content: [{type: "text", text: `${label}${event.progress === undefined || event.progress === null ? "" : ` ${event.progress}%`}`}],
    details: {video: {id: event.id, status: event.status, progress: event.progress}}};
}

async function readVideoResult(response, signal, onUpdate, language) {
  if (!response.body) throw new Error("Generation gateway returned no video stream");
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = "", result, complete = false, rejectAbort;
  const aborted = new Promise((_, reject) => { rejectAbort = reject; });
  const cancel = () => {
    rejectAbort(signal.reason || new Error("Video generation cancelled"));
    Promise.resolve(reader.cancel(signal.reason)).catch(() => {});
  };
  signal?.addEventListener("abort", cancel, {once: true});
  const consume = line => {
    signal?.throwIfAborted();
    if (!line.trim()) return;
    const event = JSON.parse(line);
    if (result) throw new Error("Generation gateway returned data after the video result");
    if (event.type === "progress") onUpdate?.(videoProgress(event, language));
    else if (event.type === "result") result = event.result;
    else if (event.type === "error") throw new Error(event.error?.message || "Video generation failed");
    else throw new Error("Generation gateway returned an unknown video event");
    signal?.throwIfAborted();
  };
  try {
    signal?.throwIfAborted();
    for (;;) {
      signal?.throwIfAborted();
      const {done, value} = await Promise.race([reader.read(), aborted]);
      signal?.throwIfAborted();
      buffer += decoder.decode(value, {stream: !done});
      let end;
      while ((end = buffer.indexOf("\n")) >= 0) {
        consume(buffer.slice(0, end)); buffer = buffer.slice(end + 1);
      }
      if (done) { if (buffer.trim()) consume(buffer); complete = true; break; }
    }
    signal?.throwIfAborted();
    if (!result) throw new Error("Generation gateway ended without a video result");
    return result;
  } finally {
    signal?.removeEventListener("abort", cancel);
    if (!complete) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

// In a remote session the audio file is read from the server project folder.
async function readRemoteAudio(remoteFs, raw, ctx, signal) {
  const {remoteRoot} = await remoteFs.context(signal);
  const path = await remoteFs.resolve(raw, {mirrorDir: ctx.cwd}, signal);
  if (!relPathUnder(remoteRoot, path)) throw new Error("The audio file must be inside the current workspace");
  const extension = extname(path).toLowerCase();
  if (!audioExtensions.has(extension)) throw new Error("Unsupported audio file format");
  const info = await remoteFs.stat(path, signal);
  if (!info) throw Object.assign(new Error(`ENOENT: no such file, ${path}`), {code: "ENOENT"});
  if (!info.isFile || !info.size || info.size > audioLimit)
    throw new Error("Audio must be a regular file of at most 16 MiB");
  const audio = await readFile(await remoteFs.download(path, signal));
  if (audio.length !== info.size || audio.length > audioLimit) throw new Error("Audio file changed while reading");
  return {audio, extension};
}

export function createGenerationExtension({getConfig, fetchImpl = globalThis.fetch, requestVoiceConfig, onDelivery = () => {}, getRemoteFs = currentRemoteSessionFs, getGenerationContextId} = {}) {
  return pi => {
    const audioSelection = generationSelection(getConfig(), "transcription");
    // Server paths written by unfinished calls, so parallel calls never pick the same name.
    const reserved = new Set();
    if (audioSelection && (!getConfig().remoteWorkspace || getRemoteFs())) {
      pi.registerTool({
        name: "audio_recognition", label: "识别音频", exposure: "direct",
        description: `Transcribe an audio file in the current ${getConfig().remoteWorkspace ? "remote" : "local"} workspace using ${audioSelection.provider} / ${audioSelection.model}. Haidass ASR accepts WAV. Returns the transcript.`,
        annotations: {readOnlyHint: true, destructiveHint: false},
        parameters: Type.Object({path: Type.String({minLength: 1, maxLength: 4096})}),
        async execute(_id, params, signal, _onUpdate, ctx) {
          signal?.throwIfAborted();
          const config = getConfig();
          const remoteFs = config.remoteWorkspace ? getRemoteFs() : null;
          if ((config.remoteWorkspace && !remoteFs) || !generationSelection(config, "transcription"))
            throw new Error("Audio recognition is unavailable");
          let audio, extension;
          if (remoteFs) ({audio, extension} = await readRemoteAudio(remoteFs, params.path, ctx, signal));
          else {
          const cwd = await realpath(ctx.cwd);
          const path = await realpath(resolve(cwd, params.path));
          const scoped = relative(cwd, path);
          if (!scoped || scoped === ".." || scoped.startsWith(".." + sep) || isAbsolute(scoped))
            throw new Error("The audio file must be inside the current workspace");
          extension = extname(path).toLowerCase();
          if (!audioExtensions.has(extension)) throw new Error("Unsupported audio file format");
          const input = await open(path, "r");
          try {
            const stat = await input.stat();
            if (!stat.isFile() || !stat.size || stat.size > audioLimit)
              throw new Error("Audio must be a regular file of at most 16 MiB");
            const buffer = Buffer.alloc(stat.size + 1);
            let offset = 0;
            while (offset < buffer.length) {
              signal?.throwIfAborted();
              const {bytesRead} = await input.read(buffer, offset, buffer.length - offset, offset);
              if (!bytesRead) break;
              offset += bytesRead;
            }
            if (offset !== stat.size) throw new Error("Audio file changed while reading");
            audio = buffer.subarray(0, offset);
          } finally {
            await input.close();
          }
          }
          const generationContextId = typeof getGenerationContextId === "function" ? getGenerationContextId(ctx) : "";
          const body = {filename: "audio" + extension, audio: audio.toString("base64")};
          if (generationContextId) body.generationContextId = generationContextId;
          const response = await fetchImpl(new URL("umeko/recognize-audio", config.gateway), {
            method: "POST", headers: {"Authorization": `Bearer ${config.token}`, "Content-Type": "application/json"},
            body: JSON.stringify(body), signal,
          });
          const result = await response.json();
          if (!response.ok) throw new Error(result.error?.message || `Audio recognition failed (HTTP ${response.status})`);
          signal?.throwIfAborted();
          if (typeof result.text !== "string") throw new Error("Invalid audio transcript");
          return {content: [{type: "text", text: result.text || (config.language === "zh" ? "未识别到语音" : "No speech recognized")}]};
        },
      });
    }
    for (const [kind, name, parameters] of [
      ["image", "image_gen", Type.Object({
        prompt: Type.Optional(Type.String({minLength: 1, maxLength: 32000, description: "Required to generate images. Omit to set only the session seed."})),
        seed: Type.Optional(Type.Union([Type.Integer({minimum: 0, maximum: seedLimit - 1}), Type.Literal("random")], {
          description: 'Omit for edits or continuity. Use "random" for a fresh take (重新生成一张, 再来一张, 换个版本). Changes persist in this session. Never mention seeds or choose a number unless explicitly asked.',
        })),
        size: optionalString(64), count: Type.Optional(Type.Integer({minimum: 1, maximum: 10})),
        format: formats(["png", "jpeg", "webp"]), output_filename: filename})],
      ["speech", "voice_gen", Type.Object({text: Type.Optional(Type.String({minLength: 1, maxLength: 32000, description: "Required for synthesis. Omit for config."})),
        voice: optionalString(120), format: formats(["mp3", "opus", "aac", "flac", "wav", "pcm"]),
        speed: Type.Optional(Type.Number({minimum: 0.25, maximum: 4})),
        lang: formats(["zh", "ja", "auto"]),
        instructions: optionalString(1000),
        output_filename: filename,
        config: Type.Optional(Type.Object({voice: Type.Optional(Type.String({maxLength: 200}))}, {
          additionalProperties: false,
          description: "Use {} to list the current model's voices and default. Use {voice: voiceId} to save a default voice. An empty voice selects the provider default when supported. Send config by itself.",
        }))})],
      ["video", "video_gen", Type.Object({prompt: Type.String({minLength: 1, maxLength: 32000}),
        seconds: Type.Optional(Type.String({pattern: "^[1-9][0-9]*$"})),
        size: Type.Optional(Type.String({pattern: "^[1-9][0-9]*x[1-9][0-9]*$"})), output_filename: filename})],
    ]) {
      const selection = generationSelection(getConfig(), kind);
      if (!selection) continue;
      const hasImageLimits = kind === "image" && Number.isInteger(selection.maxCount) && selection.maxCount >= 1 && selection.maxCount <= 10 &&
        Array.isArray(selection.formats) && selection.formats.length > 0 && selection.formats.every(value => ["png", "jpeg", "webp"].includes(value));
      const hasImageGuide = kind === "image" && !!selection.promptInstructions;
      const hasSpeechGuide = kind === "speech" && !!selection.promptInstructions;
      const toolParameters = hasImageLimits ? Type.Object({
        ...parameters.properties,
        ...(Array.isArray(selection.sizeTiers) && {size: Type.Optional(Type.String({maxLength: 64,
          description: "Optional aspect ratio such as 16:9 or 1:1." + (selection.sizeTiers.length
            ? " Optional resolution " + selection.sizeTiers.join(", ") + ". Separate ratio and resolution with a space." : "")}))}),
        count: Type.Optional(Type.Integer({minimum: 1, maximum: selection.maxCount})),
        format: formats(selection.formats),
      }) : parameters;
      pi.registerTool({name, label: kind === "image" ? "生成图片" : kind === "video" ? "生成视频" : "生成语音", exposure: "direct",
        description: `Generate ${kind === "image" ? "images" : kind === "video" ? "video" : "speech"} with the configured ${selection.provider} / ${selection.model}. Sends the prompt or text to that provider under the active tool permission policy. Saves new files in the current workspace without overwriting existing files, and displays them in chat. Optional output_filename must be a plain filename.${kind === "video" ? " Video output is MP4; seconds is a positive integer string and size is WIDTHxHEIGHT. Progress is reported while generation runs." : ""} Omitted options use Umeko's generation settings. Returns paths, never media bytes to the chat model.`,
        ...(kind === "speech" ? {
          promptSnippet: "Synthesize speech or read text aloud with the configured voice provider and deliver playable audio in chat.",
          promptGuidelines: [
            ...(hasSpeechGuide ? ["On the first synthesis with this voice provider in the conversation, call voice_gen with {} to read its expressive prosody and tag guide. Apply that guidance cleanly when calling voice_gen with text and optional instructions."] : []),
            "Use voice_gen when the user asks to synthesize speech or read text aloud, including follow-up requests to synthesize another clip after an earlier command-line generation. Use the configured defaults unless the user requests overrides.",
            "Use voice_gen with config: {} to list voices and the current default. Save a default with config: {voice: voiceId} when asked to switch. To use a voice for only one clip, pass it alongside text.",
            "For speech synthesis in chat, call voice_gen directly so Umeko can apply the user's permission mode, show progress and deliver the audio. If generation fails, report the tool error instead of silently calling the provider engine with a shell command.",
          ],
        } : kind === "image" ? {
          promptGuidelines: [
            ...(hasImageGuide ? ["On the first use of this provider in the conversation, call image_gen with {} to read its prompt instructions. If image_gen returns instructions, apply them to the user's request and call it again with a prompt."] : []),
            'Handle image variation silently. For a fresh take ("重新生成一张", "再来一张", "换个版本", "try another"), reuse the intended subject and pass seed: "random" with the prompt. For edits, continuity or an exact retry, omit seed. A specific user-requested number takes precedence. To change the setting without generating, send seed alone. Never ask about or mention seeds unless the user brings them up.',
          ],
        } : {}),
        annotations: {readOnlyHint: false, destructiveHint: false}, parameters: toolParameters,
        async execute(id, params, signal, onUpdate, ctx) {
          signal?.throwIfAborted();
          if (kind === "speech" && params.config !== undefined) {
            if (Object.keys(params).length !== 1) throw new Error("Use config without synthesis arguments");
            if (!requestVoiceConfig) throw new Error("Speech voice configuration requires Umeko Desktop");
            // The desktop keeps provider credentials and the immutable task
            // snapshot in Python.  Only the opaque context identity crosses
            // this boundary so an in-turn voice change can update that task.
            const generationContextId = typeof getGenerationContextId === "function" ? getGenerationContextId(ctx) : "";
            const result = await requestVoiceConfig(params.config, signal, generationContextId);
            if (!result.ok) throw new Error(result.error || "Speech voice configuration failed");
            return {content: [{type: "text", text: JSON.stringify(result)}]};
          }
          const config = getConfig();
          const current = generationSelection(config, kind);
          if (!current) throw new Error("Generation provider is no longer configured");
          if (kind === "speech") {
            const guide = speechPromptGuide(current, id, params, ctx, config.language);
            if (guide) return guide;
            if (typeof params.text !== "string" || !params.text.trim() || params.text.length > 32000)
              throw new Error("text must be a nonempty string of at most 32000 characters");
            if (params.lang !== undefined && !["zh", "ja", "auto"].includes(params.lang))
              throw new Error("lang must be zh, ja, or auto");
            if (params.instructions !== undefined && (typeof params.instructions !== "string" || params.instructions.length > 1000))
              throw new Error("instructions must be a string of at most 1000 characters");
          }
          if (kind === "image") {
            if (params.seed !== undefined && params.seed !== "random" && !isSeed(params.seed))
              throw new Error('seed must be an integer from 0 to 2147483647 or "random"');
            if (params.seed !== undefined && Object.keys(params).length === 1) {
              const choice = imageSeed(pi, ctx, params.seed);
              choice.commit();
              return {content: [{type: "text", text: JSON.stringify({seed: choice.seed, generated: false})}]};
            }
            const guide = imagePromptGuide(current, id, params, ctx, config.language);
            if (guide) return guide;
            if (typeof params.prompt !== "string" || !params.prompt.trim() || params.prompt.length > 32000)
              throw new Error("prompt must be a nonempty string of at most 32000 characters");
          }
          checkFilename(params.output_filename);
          if (kind === "video") {
            if (typeof params.prompt !== "string" || !params.prompt.trim() || params.prompt.length > 32000)
              throw new Error("prompt must be a nonempty string of at most 32000 characters");
            if (params.seconds !== undefined && (typeof params.seconds !== "string" || !/^[1-9][0-9]*$/.test(params.seconds)))
              throw new Error("seconds must be a positive integer string");
            if (params.size !== undefined && (typeof params.size !== "string" || !/^[1-9][0-9]*x[1-9][0-9]*$/.test(params.size)))
              throw new Error("size must be WIDTHxHEIGHT with positive integer dimensions");
          }
          const folder = config.cowork?.artifactFolder;
          const remoteFs = config.remoteWorkspace ? getRemoteFs() : null;
          if (config.remoteWorkspace && !remoteFs) throw new Error("The remote workspace is unavailable");
          let cwd, output, remotePlatform;
          if (remoteFs) {
            // Same relative location as a local workspace, on the server project folder.
            checkFilename(folder || undefined);
            const {remoteRoot, platform} = await remoteFs.context(signal);
            remotePlatform = platform;
            output = folder ? joinRemoteRel(remoteRoot, `${folder}/output`, platform) : remoteRoot;
          } else {
            cwd = await realpath(ctx.cwd);
            output = await generationDirectory(cwd, folder);
          }
          const {output_filename, ...overrides} = params;
          const suppliedExtension = extname(output_filename || "").slice(1).toLowerCase();
          const filenameFormat = suppliedExtension === "jpg" ? "jpeg" : suppliedExtension;
          const supportedFormats = kind === "image" ? ["png", "jpeg", "webp"] : kind === "video" ? ["mp4"] : ["mp3", "opus", "aac", "flac", "wav", "pcm"];
          if (suppliedExtension && !supportedFormats.includes(filenameFormat))
            throw new Error("output_filename extension is not supported for this media type");
          if (suppliedExtension && overrides.format && filenameFormat !== overrides.format)
            throw new Error("output_filename extension must match format");
          if (kind !== "video" && suppliedExtension && !overrides.format) overrides.format = filenameFormat;
          signal?.throwIfAborted();
          const choice = kind === "image" ? imageSeed(pi, ctx, params.seed) : null;
          if (choice) {
            overrides.seed = choice.seed;
            overrides.automaticSeed = !choice.explicit;
          }
          if (kind === "image" || kind === "speech") {
            onUpdate?.({content: [], details: {generationPending: true}});
          }
          const generationContextId = typeof getGenerationContextId === "function" ? getGenerationContextId(ctx) : "";
          const body = {kind, ...overrides};
          if (generationContextId) body.generationContextId = generationContextId;
          const response = await fetchImpl(new URL("umeko/generate", config.gateway), {
            method: "POST", headers: {"Authorization": `Bearer ${config.token}`, "Content-Type": "application/json"},
            body: JSON.stringify(body), signal,
          });
          if (!response.ok) {
            const error = await response.json().catch(() => ({}));
            throw new Error(error.error?.message || error.message || `Generation failed (HTTP ${response.status})`);
          }
          signal?.throwIfAborted();
          const result = kind === "video" ? await readVideoResult(response, signal, onUpdate, config.language) : await response.json();
          signal?.throwIfAborted();
          if (!Array.isArray(result?.items) || !result.items.length || result.items.length > (kind === "image" ? 10 : 1))
            throw new Error("Generation gateway returned no valid media items");
          const decoded = result.items.map(item => checkResult(item, kind, suppliedExtension));
          const stem = output_filename ? basename(output_filename, extname(output_filename)) : `${kind === "image" ? "image" : kind === "video" ? "video" : "voice"}-${Date.now()}`;
          const paths = [], items = [];
          if (remoteFs) {
            const claimed = [];
            try {
              for (const item of decoded) {
                signal?.throwIfAborted();
                const extension = item.extension;
                let target;
                for (let suffix = 0; suffix < 10000 && !target; suffix++) {
                  const candidate = joinRemotePath(output, `${stem}${suffix ? `-${suffix + 1}` : ""}.${extension}`, remotePlatform);
                  if (reserved.has(candidate)) continue;
                  reserved.add(candidate);
                  if (await remoteFs.stat(candidate, signal)) reserved.delete(candidate);
                  else { target = candidate; claimed.push(candidate); }
                }
                if (!target) throw new Error("No unused output filename is available");
                await remoteFs.upload(item.data, target, signal);
                paths.push(target);
                const cached = await remoteFs.writeCache(target, item.data);
                items.push({path: cached, name: basename(cached), title: basename(cached), caption: "",
                  kind: kind === "speech" ? (isInlineAudio(target) ? "audio" : "file") : kind, bytes: item.data.length,
                  serverBytes: item.data.length, ...remoteFs.sourceFields(target)});
              }
              signal?.throwIfAborted();
              const delivery = deliverChatboxItems(pi, id, items, {paths, provider: result.provider, model: result.model,
                ...(choice ? {seed: result.seedOmitted ? null : choice.seed} : {})});
              choice?.commit?.();
              onDelivery(id, items);
              return delivery;
            } catch (error) {
              await Promise.all(paths.map(path => remoteFs.remove(path).catch(() => {})));
              throw error;
            } finally {
              for (const path of claimed) reserved.delete(path);
            }
          }
          try {
            // A provider request can run for minutes. Recheck before writing.
            if (folder) await generationDirectory(cwd, folder);
            for (const item of decoded) {
              signal?.throwIfAborted();
              const extension = item.extension;
              let path, handle;
              for (let suffix = 0; suffix < 10000; suffix++) {
                path = join(output, `${stem}${suffix ? `-${suffix + 1}` : ""}.${extension}`);
                try { handle = await open(path, "wx"); break; }
                catch (error) { if (error.code !== "EEXIST") throw error; }
              }
              if (!handle) throw new Error("No unused output filename is available");
              paths.push(path);
              try { await handle.writeFile(item.data, {signal}); }
              finally { await handle.close(); }
              items.push({path, name: basename(path), title: basename(path), caption: "",
                kind: kind === "speech" ? (isInlineAudio(path) ? "audio" : "file") : kind, bytes: item.data.length});
            }
            signal?.throwIfAborted();
            const delivery = deliverChatboxItems(pi, id, items, {paths, provider: result.provider, model: result.model,
              ...(choice ? {seed: result.seedOmitted ? null : choice.seed} : {})});
            choice?.commit?.();
            onDelivery(id, items);
            return delivery;
          } catch (error) {
            await Promise.all(paths.map(path => unlink(path).catch(() => {})));
            throw error;
          }
        },
      });
    }
  };
}
