# Deliver images, videos, files and webpages in chat

Umeko provides Pi with the built-in `submit_to_chatbox` tool. It works with text-only and vision models alike: the image is shown to the user, and the model receives the path and text.

```json
{
  "items": [
    {"path": "outputs/chart.png", "kind": "image", "title": "Results", "caption": "Generated chart"},
    {"path": "outputs/briefing.mp4", "kind": "video", "title": "Video briefing"},
    {"path": "outputs/report.pdf", "kind": "file", "title": "Report"}
  ]
}
```

The tool accepts 1–12 files, directories or HTTP(S) URLs per call. Use absolute paths, `file:` URLs or paths relative to the current chat workspace. Omit `kind` for automatic detection. Save online images or videos to the workspace before submitting them for preview. HTTP(S) links open as webpages. In mixed batches, valid entries are delivered and the response lists failures.

Video cards open the same borderless player as CoWorker artifacts. Playback starts on click, including when reopening older file cards. Supported extensions are MP4, MOV, WebM, MKV, AVI, MPEG, MPG, M4V, FLV, WMV and M2TS. Codec support varies by device. The player has a system player shortcut. Remote workspaces use a complete cached copy or fetch the file on click, subject to the existing 512 MiB download limit.

PNG, JPEG, WebP, GIF and BMP files support inline static previews. Preview loading is asynchronous, limited to 20 MiB and 16 million pixels, and downsampled to at most 1600 × 1000. Larger images use the compact file card. Image metadata is cached, so a streaming reply reuses it for an image it has already inspected.

Files appear as compact, single-line chips. Click to open; the right-click menu provides **Attach to chat**, **Copy file**, **Copy path**, and **Show in folder**. Copy file places the file on the system clipboard so it can be pasted into a file manager. Windows and macOS reveal/select the file; Linux opens its containing directory. Full paths appear on hover. Image captions support conversation text selection. Click an inline image to open the full-window preview, use the wheel to zoom, drag to pan and click without dragging to close. Files open when the user clicks them.

Drag files anywhere in the chat area to attach them. The app comes to the foreground and focuses the input after a drop, so typing can begin immediately.

Delivery references are stored in Pi's native session, including submissions made through nested tools such as codemode. Reopening, restarting and branching preserve the cards. The session stores references only; the original files stay where they are. If a file is moved or removed, the open action reports that it is unavailable.

## Image, speech and video generation

Choose an existing account and model for each capability in **Settings → Accounts & Providers → Multimodal model options**. Select a model from the catalogue or enter its raw upstream model ID. Generation uses that account's credentials and network settings. Image defaults include optional size, quality and format, with count `1`. Speech requires a voice ID supported by the provider, with format `mp3` and speed `1` by default.

The built-in `image_gen` tool requires `prompt` and accepts optional `size`, `count`, `format` and `output_filename`. `voice_gen` requires `text` and accepts optional `voice`, `format`, `speed` and `output_filename`. Every call asks for permission before sending the prompt or text to the selected provider, also in auto mode.

Generated files are written to the current chat workspace. Output filenames must be plain file names; when a name is taken, the new file gets a suffix and the existing file is kept. Images appear as thumbnails and audio as file cards; the user clicks to open or play them. Tool results give the Agent paths and text. To look at a generated image, the Agent reads it separately, subject to the recent-image limit (default `3`).

`video_gen` requires `prompt` and accepts optional `seconds` (a positive integer string), `size` (`WIDTHxHEIGHT`) and `output_filename` (MP4). Omitted duration and resolution come from the video settings; blank settings let the provider decide. The tool is available once a video model is configured and asks for permission on each call. The tool header shows queued/generating state and progress percent, also when collapsed. Stop discards the result and asks the provider to delete the job. Click a completed MP4 card to play it in Umeko, including after reloading history. A provider job that is still running when Umeko exits does not continue after restart.

The OpenAI-compatible adapter uses `/images/generations` (base64 `b64_json` or URL response), `/audio/speech` (binary response), and the [Videos protocol](https://developers.openai.com/api/reference/resources/videos/methods/create): create `POST /videos` with `prompt`, `model`, optional string `seconds` and `size`; poll `GET /videos/{id}` for `status`, percentage `progress` and `error`; download `GET /videos/{id}/content`. Cancellation sends `DELETE /videos/{id}` once. Choose a compatible provider that offers this API; OpenAI itself has retired it. Provider plugins can support other task protocols by declaring `video` and implementing `generate_video(model, prompt, parameters, on_progress=None)`. Requests use the provider's networking and error handling.

The same page also configures auxiliary image understanding and its independent automatic-analysis and `analyze_image` switches. Historical observations are saved and reused; native vision models still receive original images.

## Webpage delivery

Submit an HTTP(S) URL in `path`, optionally with `kind: "web"`. URLs with embedded credentials and other schemes are rejected. A new submission in the active chat opens the single-page Qt WebView side pane; the same URL reloads it and a different URL replaces the current page. Background sessions and history replay leave the pane as it is.

Single-click a delivered URL card to open or reopen the side pane. Its right-click menu has **Open**, **Copy URL**, and **Attach to chat**. Open uses the system default browser. Attach to chat adds a URL attachment chip, keeps the current draft and focuses the composer. URL attachments keep their full addresses when sent and restored from history. The side pane has back, forward, reload, an address field and close.

A URL submission adds a `webview` object to the text tool response. Its status is `ready`, `component_required`, `restart_required`, or `unavailable`. A file-only submission has no `webview` field. `component_required` carries the download/install instructions and pinned package metadata; these instructions appear only in that tool response. See the exact registered description, prompt snippet, guidelines and parameters in [`runtime/chatbox.mjs`](../runtime/chatbox.mjs), and the conditional return in [`runtime/webview-component.mjs`](../runtime/webview-component.mjs).

## Parameters and results

`items` is required and contains 1–12 objects. Each item requires `path` (1–8192 characters). Optional fields are `kind` (`auto`, `image`, `file`, `web`, `markdown`, `code`, `text`), `title` (up to 160 characters), and `caption` (up to 1000 characters). Directories are detected automatically. HTTP(S) paths are always delivered as webpages; to show a remote image inline, download it first and submit the local file.

The text result is JSON with `submitted` (`path`, resolved `kind`, `title`), `errors` (`path`, `message`), and `webview` for URL submissions. A batch with no valid entries throws a tool error. Desktop presentation details remain in `details.umekoChatbox` with `version: 1` and `items`, and a native `umeko-chatbox` custom session entry preserves the references for nested calls and history.

## Local document and code preview

Markdown (`.md`, `.markdown`, `.mdown`), common source-code/configuration files, and text files (`.txt`, `.log`, `.csv`, `.tsv`, `.rst`) open in the same side pane. Explicit `kind: "markdown"`, `"code"`, or `"text"` can select a preview for an unrecognized filename. Directories and other binary document formats use ordinary cards. Markdown provides source/rendered switches. Local static HTML provides source/webpage switches when Qt WebView is available. The choice is saved globally, separately for Markdown and HTML, and survives restarts. Source and Markdown preview work without Qt WebView or the optional Linux WebEngine component. Static HTML is served through a loopback-only, per-document URL and can load relative static assets from its own directory; hidden files, directory listings, traversal and assets outside that directory are rejected. HTML files stream directly to the browser regardless of size. Other static assets can be up to 32 MiB each. Switching back to source or closing the preview releases the browser.

Markdown renders headings, emphasis, tables, lists and fenced code using Qt's document renderer. Embedded local/remote resources are not loaded, and links open in the system browser when clicked. Code uses the app's syntax highlighter for supported languages; text stays selectable and copyable. The preview toolbar copies the original document source or opens the file with its system association. A new `submit_to_chatbox` event in the active chat opens the preview; clicking a delivered document card reopens it.

Umeko reads Markdown separately, up to 32 MiB. Large documents are parsed by the bundled Marked runtime in a cancellable background process, then displayed as virtualized Qt blocks: only visible blocks and a small scroll buffer have text controls. Long tables repeat their header every 24 rows; fenced code is divided into bounded chunks with highlighting on visible chunks. Source view is virtualized too. Cross-block selection and copy include content outside the viewport, and heading links jump to the corresponding block. Unchanged documents reuse a three-entry cache with an estimated 32 MiB budget. Closing or replacing a preview cancels obsolete parsing. If parsing is unavailable or exceeds 30 seconds, the entire loaded source remains viewable; only files beyond the 32 MiB read budget receive a partial-preview notice. Markdown images remain placeholders.

Large source files use selectable pages of up to 80 lines or 8,192 characters. Supported languages are highlighted as the pages come into view. Long lines wrap across page boundaries without adding characters to copied text. The decoded source view reads up to 16 MiB locally. Plain text and logs retain the 256 KiB, 48,000 character, 1,000 line and 2,000 character per line limits. Partial previews show a notice. The original file stays unchanged. Binary data and missing/unreadable files show an error. UTF-8 and BOM-marked UTF-16 are supported.

The optional Rust library `umeko-core` indexes page boundaries and highlights visible source. Each page can use the preceding page to recognize multiline tokens. Python builds the same page index and uses Pygments for syntax colors when native support is unavailable. A native call failure or invalid result triggers fallback on the current request and disables the faulty library until restart. A span limit only affects the current block. Set `UMEKO_DISABLE_NATIVE_CORE=1` before launching to test the Python path.

One read and the latest pending request are kept. Switching files discards stale results; closing the pane or switching sessions cancels pending delivery and releases the displayed document. Pi tool results and session history store only file references.

The web address bar and document pane share a draggable left divider. The width follows the pointer, is kept across page/document switches and close/reopen within the current window, and always leaves usable chat space. Opening and closing use PID motion. First focus/click on the URL field selects the complete URL; subsequent clicks position the cursor normally.

## 当前工具定义原文

以下为当前注册的工具定义。产物展示建议位于 `promptGuidelines`。

```json
{
  "name": "submit_to_chatbox",
  "label": "展示产物与网页",
  "exposure": "direct",
  "description": "Show artifacts directly in Umeko chat. Accept local files/folders as absolute paths, file URLs or workspace-relative paths, and HTTP(S) URLs. Images preview inline independently of model vision support. Submit video files with kind video or auto. A click opens the built-in player. HTTP(S) links open as webpages. Markdown, source code and plain text open in the side pane. Markdown offers source/rendered views; local static HTML offers source/webpage views when the WebView component is available. The desktop remembers the user's view choice globally per file type. Large/complex files use bounded partial, simplified or source previews. Other files have cards for opening or revealing their folder. Webpage/HTML opening follows the user's embedded-view/system-browser preference; automatic opening can be disabled. Users can click delivered cards to reopen previews. URL context actions open the system browser, copy the URL or attach it to chat. Download remote images before submitting them as inline images.",
  "promptSnippet": "Use submit_to_chatbox to show artifacts, audio, images, videos, documents, code or webpages in Umeko. Local audio plays inline. Submit video files by path for click-to-play preview.",
  "promptGuidelines": [
    "For a better user experience, after creating or updating a user-facing artifact, prefer submitting its local path with submit_to_chatbox rather than only mentioning its path. Also use it when the user asks to see an image or receive a generated/downloaded file. Markdown, code and text are previewed in the side pane; images render independently of model vision support. Large-file previews may be truncated or simplified; the original file remains available."
  ],
  "parameters": {
    "type": "object",
    "required": [
      "items"
    ],
    "properties": {
      "items": {
        "type": "array",
        "items": {
          "type": "object",
          "required": [
            "path"
          ],
          "properties": {
            "path": {
              "type": "string",
              "minLength": 1,
              "maxLength": 8192
            },
            "kind": {
              "anyOf": [
                {
                  "type": "string",
                  "const": "auto"
                },
                {
                  "type": "string",
                  "const": "image"
                },
                {
                  "type": "string",
                  "const": "audio"
                },
                {
                  "type": "string",
                  "const": "video"
                },
                {
                  "type": "string",
                  "const": "file"
                },
                {
                  "type": "string",
                  "const": "web"
                },
                {
                  "type": "string",
                  "const": "markdown"
                },
                {
                  "type": "string",
                  "const": "code"
                },
                {
                  "type": "string",
                  "const": "text"
                }
              ]
            },
            "title": {
              "type": "string",
              "maxLength": 160
            },
            "caption": {
              "type": "string",
              "maxLength": 1000
            }
          }
        },
        "minItems": 1,
        "maxItems": 12
      }
    }
  }
}
```

## 缺少 Linux 组件时的返回示例

在 Linux 上提交网页且缺少组件时，下列对象作为返回 JSON 的 `webview` 字段出现，只在这次工具返回中提供。示例中的 `/path/to/umeko/components` 会替换为用户的组件目录。组件链接与校验信息来自 [WebEngine 组件清单](../runtime/webview-component.json)。本地文档预览无需该组件。

```json
{
  "status": "component_required",
  "releaseUrl": "<组件清单中的 releaseUrl>",
  "downloadUrl": "<组件清单中的 url>",
  "filename": "Umeko-qt-webengine-6.10.2-linux-x64-v1.zip",
  "bytes": 114536308,
  "sha256": "e892f306a5956a784100cabcd5ea25cf3c2b782f177842b22d115b4fa3029ffe",
  "installDirectory": "/path/to/umeko/components/qt-webengine-6.10.2-linux-x64-v1-e892f306a5956a78",
  "activationFile": "/path/to/umeko/components/active.json",
  "activation": {
    "id": "qt-webengine-6.10.2-linux-x64-v1",
    "sha256": "e892f306a5956a784100cabcd5ea25cf3c2b782f177842b22d115b4fa3029ffe",
    "directory": "qt-webengine-6.10.2-linux-x64-v1-e892f306a5956a78"
  },
  "instructions": "This URL was delivered as a chat link, but the Linux side WebView needs an optional Qt WebEngine component. Tell the user why the pane did not open and provide the official release page and ZIP URL above. If GitHub access is blocked, the user can download using an accessible network or another device and give you the local ZIP path. You may use your existing tools to obtain the package. To install: verify the ZIP size and SHA-256 exactly against the values above before extracting; extract its contents into installDirectory, keeping lib/, libexec/, plugins/, qml/, resources/ and manifest.json directly inside that directory. Ensure libexec/QtWebEngineProcess has executable permission (chmod 755). Then atomically write the activation JSON above to activationFile. Do not modify system Qt or require sudo. Tell the user to restart Umeko when convenient, then resubmit the URL. Do not stop agents or restart the app automatically."
}
```
