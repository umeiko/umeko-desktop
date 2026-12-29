# Third-party notices

## macOS credential storage

The macOS desktop application uses [cryptography 51.0.1](https://github.com/pyca/cryptography) for authenticated encryption. See [the BSD license](licenses/cryptography-BSD.txt).

## IMBot

IMBot uses the API and CDN helpers from [Tencent openclaw-weixin](https://github.com/Tencent/openclaw-weixin) 2.4.10 (MIT) and the QR encoder by Kazuhiko Arase (MIT) from qrcode-terminal 0.12.0. Source information, adapters and notices are in `umeko-plugins/im-bot/vendor/`.

The Feishu and QQ transports use [@larksuiteoapi/node-sdk](https://github.com/larksuite/node-sdk) 1.77.0 (MIT) and [ws](https://github.com/websockets/ws) 8.21.0 (MIT). The bundle and its dependency licenses are in `umeko-plugins/im-bot/vendor/transport.cjs` and `transport-NOTICES.txt`. The channel implementations follow the [OpenClaw Feishu](https://docs.openclaw.ai/channels/feishu) and [QQ Bot](https://docs.openclaw.ai/channels/qqbot) protocols.

The [QQ penguin logo](https://static-res.qq.com/static-res/imqq/qq-logo.png) belongs to Tencent and identifies the QQ Bot channel.

## Chat diagrams

The local Mermaid preview bundles [beautiful-mermaid 1.1.3](https://github.com/lukilabs/beautiful-mermaid) (Craft Docs, MIT), [entities 7.0.1](https://github.com/fb55/entities) (Felix Böhm, BSD-2-Clause), and [elkjs 0.11.1](https://github.com/kieler/elkjs) (Eclipse Layout Kernel contributors, EPL-2.0). The unmodified elkjs package is available [from npm](https://registry.npmjs.org/elkjs/-/elkjs-0.11.1.tgz) and the [ELK source](https://github.com/eclipse-elk/elk) is available under EPL-2.0. License texts are in licenses/beautiful-mermaid-MIT.txt, licenses/entities-BSD-2-Clause.txt and licenses/elkjs-EPL-2.0.md.

## Chat formulas

`runtime/math-service.mjs` is built from [MathJax 4.1.3](https://github.com/mathjax/MathJax-src/tree/4.1.3) (`@mathjax/src`) and its New Computer Modern SVG font data (`@mathjax/mathjax-newcm-font` 4.1.3), copyright The MathJax Consortium (Apache-2.0), bundled into one file by `runtime/math/build.mjs`. The complete license is in `licenses/mathjax-APACHE.txt`.

## Shell environment snapshot

`runtime/shell-snapshot.mjs` adapts the session capture and replay design from OpenAI Codex `rust-v0.172.0` (Apache-2.0). See `licenses/codex-NOTICE.txt` for the source files and license.

## Tool permission classifier

`runtime/tool-permissions.mjs` adapts the command-position guard (`AT_CMD`), quote masking (`stripQuoted`), recursive Windows deletion family (`WINDOWS_ROOT_WIPE`), critical command families and write-only normalized path-rule structure from `@xynogen/pix-gate` 0.4.5, copyright 2026 xynogen (MIT). Source: https://github.com/xynogen/pix-mono/blob/f07f04c186a8b43adb5c443ee65a2ebee53f4e0c/packages/pix-gate/src/lib.ts . The complete license appears in both that module and `licenses/pix-gate-MIT.txt`. Umeko applies its own seven permission categories in place of the upstream default policy. Pi Coding Agent 1.3.0's `permission-gate` and `protected-paths` extension examples (https://github.com/earendil-works/pi/tree/main/packages/coding-agent/examples/extensions) supply the `tool_call` integration pattern under the Pi MIT notice below. `cc-safety-net` 2.7.0 (https://github.com/kenryu42/cc-safety-net/tree/v2.7.0) supplied categories and the test checklist only; no implementation code is copied or bundled.

## Command prefix rules

`runtime/tool-permissions.mjs` adapts command prefix matching, decision precedence, and reusable approvals from [OpenAI Codex rust-v0.172.0](https://github.com/openai/codex/tree/rust-v0.172.0/codex-rs/execpolicy), copyright 2025 OpenAI (Apache-2.0). The source attribution and full license are in `licenses/codex-execpolicy.txt`.

## Git Bash for Windows sandbox commands

Windows CI packages include [Portable Git for Windows 2.56.1](https://github.com/git-for-windows/git/releases/tag/v2.56.1.windows.1) under the sandbox runtime. The package retains its notices and includes the [MSYS2 runtime license](https://github.com/git-for-windows/msys2-runtime/blob/d25c02bd8bbfef7da4b42eab6f0834bcb9d9343e/winsup/CYGWIN_LICENSE). The runtime source is [git-for-windows/msys2-runtime at d25c02b](https://github.com/git-for-windows/msys2-runtime/tree/d25c02bd8bbfef7da4b42eab6f0834bcb9d9343e), with the packaged `umeko-signal-pipe.patch` applied. The build recipe is `scripts/build-sandbox-git-bash.bash`.

## Codex apply_patch

`runtime/apply-patch.mjs` and the patch scenarios in `tests/fixtures/codex-apply-patch.json` adapt the OpenAI Codex `apply-patch` crate and tool grammar from [rust-v0.172.0](https://github.com/openai/codex/tree/rust-v0.172.0/codex-rs/apply-patch). The Apache 2.0 license and source attribution are in `licenses/codex-apply-patch-APACHE.txt`.

## Desktop plugin artwork

The file-tree and version-management plugins include unmodified Microsoft Codicons 0.0.46-24 (CC-BY-4.0, https://github.com/microsoft/vscode-codicons) and the Seti file icon theme shipped by VS Code 1.143.1 (MIT, https://github.com/jesseweed/seti-ui). Seti's WOFF font is repackaged as TTF with the glyph outlines unchanged. Each standalone plugin includes the full license notices and `assets/sources.json` with source versions and SHA-256 hashes. The source-control layout uses the VS Code SCM stylesheet as its sizing reference: https://github.com/microsoft/vscode/blob/main/src/vs/workbench/contrib/scm/browser/media/scm.css .

The plugin-management illustration is the unmodified Puzzle Piece 3D asset from Microsoft Fluent Emoji (MIT, https://github.com/microsoft/fluentui-emoji). Its pinned source and SHA-256 are in `app/icons/fluent/sources.json`; the complete license is in `licenses/Fluent-Emoji-MIT.txt`.

## Interface line icons

The monochrome line icons in `app/icons/` for the sidebar, conversation search, settings, tool calls, tool badges, Widgets, scheduled tasks and file types, and the plugin icons `umeko-plugins/change-review/assets/review.svg`, `umeko-plugins/skill-manager/assets/skill-package.svg`, `umeko-plugins/system-prompt/assets/system-prompt.svg`, `umeko-plugins/im-bot/assets/bot.svg` and `umeko-plugins/pi-manager/qml/assets/extensions/*.svg`, adapt outlines from [Lucide 1.92.0](https://github.com/lucide-icons/lucide/tree/1.92.0) (ISC, copyright Lucide Icons and Contributors; the icons Lucide derives from Feather are MIT, copyright Cole Bemis) and [Tabler Icons 3.59.0](https://github.com/tabler/tabler-icons/tree/v3.59.0) (MIT, copyright Paweł Kuna). They are redrawn on a 24-unit grid with a 1.65 stroke, or scaled down for the 16-unit tool badges. Lucide sources: alarm-clock, app-window, audio-lines, bell, book-open, bot, bot-message-square, boxes, circle-check, cloud, compass, copy, diff, file-archive, file-braces, file-code, file-image, file-music, file-play, file-search, file-sliders, file-spreadsheet, file-terminal, file-text, file-type, folder-plus, folder-search, globe, image-plus, images, layout-dashboard, library-big, link, messages-square, monitor, package, pen-tool, presentation, reply, scan-text, scroll-text, search, send, sliders-horizontal, sparkle, spline, square-pi, square-play, store, table, text-search. Tabler sources: hash, inbox, markdown, world-search. The complete licenses are in `licenses/Lucide-LICENSE.txt` and `licenses/Tabler-Icons-MIT.txt`; each of those plugins also carries `Lucide-LICENSE.txt` beside its icons.

## Terminal widget

The terminal widget also uses the unmodified Microsoft Codicons font noted above. VT parsing uses pyte 0.8.2 (LGPL-3.0, https://github.com/selectel/pyte), character widths use wcwidth 0.2.13 (MIT, https://github.com/jquast/wcwidth), and macOS/Linux PTYs use ptyprocess 0.7.0 (ISC, https://github.com/pexpect/ptyprocess). Their unmodified, editable Python sources, copyright notices and license texts ship under `umeko-plugins/terminal/vendor/`. Download URLs, versions and SHA-256 hashes are recorded in `vendor/sources.json`; `scripts/prepare-terminal-vendor.py` reproduces those sources. These dependencies load from that external plugin directory rather than being embedded in the executable.

## Bundled search tools

Release bundles include fd 10.3.0 (MIT or Apache-2.0, https://github.com/sharkdp/fd/tree/v10.3.0) and ripgrep 14.1.1 (MIT or Unlicense, https://github.com/BurntSushi/ripgrep/tree/14.1.1) so Pi's find/grep tools work without a first-run download. Their upstream license files accompany the binaries under `runtime/releases/coding-1.5.2/bin`. Archive SHA-256 values are pinned in `scripts/search-tools.json`.

## Remote network proxy

`runtime/remote-http-proxy.mjs` adapts the HTTP CONNECT handler from [dsh-remote-explorer 0.8.12](https://github.com/btsd321/dsh-remote-explorer/blob/fd660312bd5ceb7bebd39346c46d87955f70a61f/src/tunnel/local-http-proxy.ts), under Apache-2.0. The original license is in `licenses/dsh-remote-explorer-APACHE-2.0.txt`.

## Codex exec-server

Remote environments use the official `codex-exec-server` binaries from OpenAI Codex `rust-v0.172.0`, under Apache-2.0. The JavaScript client implements the tagged `codex-rs/exec-server-protocol/src/protocol.rs` and `rpc.rs` wire formats. The upstream license and notice are retained in `licenses/codex-exec-server-APACHE.txt` and `licenses/codex-exec-server-NOTICE.txt`. Release assets and SHA-256 values are pinned in `runtime/remote-exec-assets.json`. Source: https://github.com/openai/codex/tree/rust-v0.172.0/codex-rs/exec-server .

## Remote working directory helpers (`dsh-remote` and Pi SSH example)

`runtime/remote-ssh-config.mjs`, `app/qml/WorkspacePicker.qml`, and the remote path normalization / Windows drive-listing / SSH terminal launch patterns adapt logic and dialog copy from `dsh-remote` 1.4.1 (MIT, https://www.npmjs.com/package/dsh-remote , `lib/sshconfig.js`, `lib/paths.js`, `lib/routes-fs.js`, `lib/remote-shell-child.cjs`, and `lib/client.js`). The upstream license is retained in `licenses/dsh-remote-MIT.txt`.

`runtime/remote-workspace-tools.mjs` adapts the Pi built-in tool override pattern (`createReadToolDefinition`, `createWriteToolDefinition`, `createEditToolDefinition`, `createBashToolDefinition`, `createLsToolDefinition`, `createFindToolDefinition`, `user_bash`, and `before_agent_start`) from Pi Coding Agent 1.5.2's `examples/extensions/ssh.ts` example under the Pi MIT notice below.

Qt / PySide6 is provided under its upstream LGPLv3 / GPLv3 / commercial terms. The application dynamically loads the unmodified Qt libraries. Their notices and license files are included in the installed PySide6 distribution. Source and licensing: https://www.qt.io/licensing/ and https://code.qt.io/pyside/pyside-setup.git/ .

Pi Coding Agent and its dependencies are from https://github.com/earendil-works/pi (version 1.5.2). The complete upstream coding agent, tools, resource loader and session implementation are retained unmodified. The Pi AI built-in provider catalog and generated model list are replaced with empty catalogs; the application registers its explicit loopback gateway. Upstream protocol SDKs and their individual licenses remain in the runtime node_modules directory.

Copyright (c) 2025 Mario Zechner

MIT License

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

Dependencies retain their license files in the runtime's node_modules directory. PyInstaller uses GPLv2 with its bootloader exception; application packaging is permitted by that exception. Locally drawn SVG interface icons are part of this project. The application avatar icon was supplied by the user.

## Pi subagents

Release bundles include the unmodified npm package `@gotgenes/pi-subagents` 25.0.5 (MIT) in the runtime's `node_modules` directory. Official source: https://github.com/gotgenes/pi-packages/tree/pi-subagents-v25.0.5/packages/pi-subagents . The full upstream copyright and permission notice is included in `licenses/pi-subagents-MIT.txt` and retained with the package.

Release bundles include `@gotgenes/pi-subagents-worktrees` 0.3.3 (MIT) in the runtime's `node_modules` directory. The notice is retained with the npm package and in `licenses/pi-subagents-worktrees-MIT.txt`.

Global agent worktrees adapt the overlapping-directory rule from `@wjj865-code/dsh-orchestrator` 0.33.1 and the Git sync/merge sequence from `opencode-mission-control` 2.0.1. Their MIT notices are in `licenses/dsh-orchestrator-MIT.txt` and `licenses/opencode-mission-control-MIT.txt`.

## Background jobs

The bundled background-job extension uses `@alexlikevibe/pi-bg` 2.3.0 (MIT), specifically its per-session registry and file-backed spawn primitive. Its default extension entry is not loaded. The hidden Windows spawn implementation is adapted from that primitive; process-tree termination and cursor-based reads are Umeko adaptations. Source: https://github.com/iefnaf/pi-bg . The upstream license is retained in `licenses/pi-bg-MIT.txt` and with the npm package. The bash guard follows the `tool_call` blocking mechanism in Pi's `permission-gate.ts` example; no confirmation UI is used.

## Pygments 2.19.2

Syntax tokenization uses Pygments, under its BSD 2-Clause license. Project: https://pygments.org/ . Authors: https://github.com/pygments/pygments/blob/2.19.2/AUTHORS .

Copyright (c) 2006-2022 by the respective authors (see AUTHORS file).
All rights reserved.

Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are
met:

* Redistributions of source code must retain the above copyright
  notice, this list of conditions and the following disclaimer.

* Redistributions in binary form must reproduce the above copyright
  notice, this list of conditions and the following disclaimer in the
  documentation and/or other materials provided with the distribution.

THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

## Bundled Node.js and npm

Release packages include the official Node.js 24.19.0 distribution and npm from https://nodejs.org/dist/v24.19.0/ . The full distribution retains its LICENSE files and npm dependency notices under `runtime/node/`. Downloads are pinned by SHA-256 in `scripts/node-distributions.json`; the archive origin and version are recorded in build metadata.

## Provider brand icons

The Claude and MiniMax marks are from LobeHub Icons (MIT); see `licenses/LobeHub-Icons.txt`. OpenAI, Kimi, DeepSeek and the GLM/ZCode Z icon come from their official sites. Brand marks belong to their respective owners. Source URLs and SHA-256 values are recorded in `app/icons/providers/sources.json`.

The monochrome provider-management icon (`app/icons/providers-stack.svg`) combines the existing DeepSeek and Claude marks with OpenAI and Qwen marks from LobeHub Icons, pinned to `2790e33d00f1a59ef59171218b39d26418f48f84`. Its contours are adapted for overlap and theme tinting. Sources and hashes are recorded in `app/icons/providers-stack.source.json`; the LobeHub Icons MIT notice above also applies to those components.

## Native notifications

Windows notifications use WinToast 1.3.2 (MIT), pinned to commit 693efb90376809d1e1b4e6ce867171ce20fe7e76; license: `licenses/WinToast.txt`. Small local changes retain Notification Center click handlers after banner timeout and serialize notification-buffer access. macOS uses the system UserNotifications framework; Linux uses the desktop D-Bus service.

## Fcitx5 Qt input plugin

Linux builds compile fcitx5-qt 5.1.13 from https://github.com/fcitx/fcitx5-qt (archive SHA-256 74b2c43ca865ec9ede257bcd3bdadafc20f571900cb2440a4488335e4d4e91cc) against the bundled Qt. DBusAddons is linked into the plugin. BSD-3-Clause and LGPL-2.1-or-later texts are included under licenses/fcitx5-qt. The pinned unmodified source can be downloaded using native/input-method/fetch.py; the build configuration is included in this repository.

## Windows proxy authentication

Windows builds use [sspilib 0.6.0](https://github.com/jborean93/sspilib) to access Windows SSPI. The MIT license is included in `licenses/sspilib-MIT.txt`.

## dbus-next

Python Linux builds use dbus-next 0.2.3 (https://github.com/altdesktop/python-dbus-next), Copyright (c) 2019 Tony Crisci, under the MIT license; see licenses/dbus-next.txt.

## Desktop pet voice decoding

The bundled umeko_pet_speech native library statically links these Rust crates.

- [ogg 0.9.2](https://github.com/RustAudio/ogg) (BSD-3-Clause). Copyright (c) 2016-2017 est31 and contributors. Copyright (c) 2002-2015 Xiph.org Foundation. See `licenses/ogg-BSD-3-Clause.txt`.
- [hound 3.5.1](https://github.com/ruuda/hound) (Apache-2.0). Copyright (C) 2015 Ruud van Asseldonk. See `licenses/Apache-2.0.txt`.
- [opus-decoder 0.1.1](https://github.com/TadeuszWolfGang/Rusopus) (MIT OR Apache-2.0). Distributed under Apache-2.0, see `licenses/Apache-2.0.txt`. The crate supplies no separate copyright notice.
- [byteorder 1.5.1](https://github.com/BurntSushi/byteorder) (Unlicense OR MIT). Copyright (c) 2015 Andrew Gallant. Distributed under MIT, see `licenses/byteorder-MIT.txt`.
- [thiserror 2.0.21](https://github.com/dtolnay/thiserror) (MIT OR Apache-2.0), by David Tolnay. Distributed under MIT, see `licenses/thiserror-MIT.txt`.

## Whale-girl desktop pet artwork

Six community animation assets from [yanzwzz/dsh-whale-girl-pet](https://github.com/yanzwzz/dsh-whale-girl-pet), pinned at `53e9ab8e2c779f4c0feb902cfa940c098c83d228`, are distributed under the upstream MIT license. Copyright (c) 2026 dsh-whale-girl-pet contributors. The animations were transcoded from VP9 alpha WebM to looping animated WebP; the character artwork was not redesigned. The full license and per-file source URLs/checksums are shipped in `umeko-plugins/desktop-pet/assets/whale-girl/LICENSE.txt` and `source.json`. This is a community character, unaffiliated with DeepSeek.

## Preinstalled Skills (0.6.4)

Public OpenAI Skills (Apache-2.0), Hermes Skills (MIT), and Archify (Apache-2.0 with its retained third-party notices) are distributed in `bundled-skills/`. Each folder retains its own license; `bundled-skills/sources.json` records immutable upstream commits, adaptations and file hashes. All of them come from the public upstream repositories recorded there. Optional Python/CLI/browser dependencies are not bundled or implicitly installed.

Composer pinyin matching uses pypinyin 0.55.0 (MIT); see `licenses/pypinyin-MIT.txt`.
Scheduled Tasks bundles tzdata 2026.6 (Apache-2.0) for IANA time zones when system data is unavailable. See `licenses/tzdata-NOTICE.txt` and `licenses/tzdata-APACHE.txt`.

Study Buddy uses pypdf 7.2.0 (BSD-3-Clause) and Pillow 13.0.0 (MIT-CMU) to extract embedded raster figures from local PDF references. See `licenses/pypdf-BSD-3-Clause.txt` and `licenses/Pillow-MIT-CMU.txt`.

Study Buddy includes visual design references from [Frontend Slides](https://github.com/zarazhangrui/frontend-slides) and [Beautiful HTML Templates](https://github.com/zarazhangrui/beautiful-html-templates), and uses the offline PowerPoint extractor from the Umeko Frontend Slides 1.0.0 bundle. The MIT notices are included with the resources under `cowork-skills/frontend-slides`.

## CLI activity animation

The CLI uses the Braille and moon activity frames and frame scheduling from [Kimi Code at 1c684ee](https://github.com/MoonshotAI/kimi-code/tree/1c684ee2b34c316cc6f67080ceca46d804da934c/apps/kimi-code/src/tui), copyright 2026 Moonshot AI (MIT). See `licenses/kimi-code-MIT.txt`.

## Database optional assets

[RubikSQL v0.3.0](https://github.com/umekolab/umeko-rubiksql/releases/tag/v0.3.0) (MIT), revision 1de74da91801408f3f0a6fda7f4cb79a366628a8. [Publisher inventory including individual file records](https://github.com/umekolab/umeko-rubiksql/releases/download/v0.3.0/inventory.json). Missing fields are unspecified by the publisher.

- [data-qa-engine 0.3.0](https://github.com/umekolab/umeko-rubiksql/releases/download/v0.3.0/rubik-0.3.0-windows-x64.zip) SHA-256 9c41baf40d29c41a6a47b860513a3a9ad6c8b637aad40d77212ce51bbebf5bb7
- [data-qa-bge-base-zh 1.0.0](https://github.com/umekolab/umeko-rubiksql/releases/download/weights-bge-base-zh-v1.5-r1/bge-base-zh-v1.5-r1.zip) SHA-256 620da20987342cc62002a375c391eb378bbd966ad9e08e76fbd6b174cc7ffa33

The engine archive includes CPython and its packaged Python and native dependencies. The embedding archive contains the BAAI bge-base-zh-v1.5 tokenizer and ONNX weights distributed via Xenova. The [release inventory](https://github.com/umekolab/umeko-rubiksql/releases/download/v0.3.0/inventory.json) lists component versions, sources, licenses and file-level records.

Packages in the publisher inventory:

- Authlib 1.8.0 (BSD-3-Clause)
- PyJWT 2.14.0 (MIT)
- PyPika 0.51.1 (Apache License Version 2.0)
- PyYAML 6.0.3 (MIT)
- Pygments 2.21.0 (BSD-2-Clause)
- SQLAlchemy 2.1.0rc2 (MIT)
- aiofile 3.12.3 (Apache-2.0)
- aiohappyeyeballs 2.7.1 (PSF-2.0)
- aiohttp 3.14.3 (Apache-2.0 AND MIT)
- aiosignal 1.4.0 (Apache 2.0)
- annotated-doc 0.0.5 (MIT)
- annotated-types 0.8.0 (MIT)
- anthropic 1.5.0 (MIT)
- anyio 4.16.0 (MIT)
- attrs 26.1.0 (MIT)
- backports.tarfile 1.2.0 (MIT License)
- backports.zstd 1.7.0 (PSF-2.0)
- bcrypt 5.0.0 (Apache-2.0)
- beartype 0.23.0rc0 (MIT)
- cachetools 7.1.8 (MIT)
- caio 0.12.4 (Apache-2.0)
- certifi 2026.7.22 (MPL-2.0)
- cffi 2.1.1 (MIT-0)
- charset-normalizer 3.5.1 (MIT)
- chromadb 1.5.9 (Apache Software License)
- click 8.5.0 (BSD-3-Clause)
- cloudpickle 3.1.2 (BSD-3-Clause)
- colorama 0.4.6 (BSD License)
- cryptography 50.0.1 (Apache-2.0 OR BSD-3-Clause)
- dnspython 2.8.0 (ISC)
- docstring_parser 0.18.0 (MIT)
- email-validator 2.3.0 (Unlicense)
- et_xmlfile 2.0.0 (MIT)
- exceptiongroup 1.3.1 (MIT License)
- fastapi 0.168.1 (MIT)
- fastmcp 4.0.3 (Apache-2.0)
- fastmcp-slim 4.0.3 (Apache-2.0)
- filelock 4.6.1 (MIT)
- flatbuffers 25.12.19 (Apache 2.0)
- frozenlist 1.8.0 (Apache-2.0)
- fsspec 2026.7.0 (BSD-3-Clause)
- googleapis-common-protos 1.75.3 (Apache-2.0)
- griffelib 2.3.0 (ISC)
- grpcio 1.84.0rc2 (Apache-2.0)
- h11 0.16.0 (MIT)
- heavenbase 0.1.2.3 (MIT)
- httpcore 1.0.9 (BSD-3-Clause)
- httpcore2 2.18.1 (BSD-3-Clause)
- httptools 0.8.0 (MIT)
- httpx 0.29.0 (BSD-3-Clause)
- httpx2 2.18.1 (BSD-3-Clause)
- idna 3.19 (BSD-3-Clause)
- importlib_resources 7.1.0 (Apache-2.0)
- jiter 0.16.0 (MIT)
- joserfc 1.7.5 (BSD-3-Clause)
- jsonref 1.1.0 (MIT)
- jsonschema 4.26.0 (MIT)
- jsonschema-path 0.5.0 (Apache-2.0)
- jsonschema-specifications 2025.9.1 (MIT)
- lz4 4.4.5 (BSD License)
- markdown-it-py 4.2.0 (MIT License)
- mcp 2.2.0 (MIT)
- mcp-types 2.2.0 (MIT)
- mdurl 0.1.2 (MIT License)
- mmh3 5.3.0 (MIT License

Copyright (c) 2011-2026 Hajime Senuma

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.)
- multidict 6.8.0 (Apache License 2.0)
- numpy 2.4.6 (BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0)
- omegaconf 2.4.0.dev15 (BSD License)
- onnxruntime 1.30.0 (MIT License)
- openai 3.13.0 (Apache-2.0)
- openapi-pydantic 0.5.1 (MIT)
- openpyxl 3.1.5 (MIT)
- opentelemetry-api 1.44.0 (Apache-2.0)
- opentelemetry-exporter-otlp-proto-common 1.44.0 (Apache-2.0)
- opentelemetry-exporter-otlp-proto-grpc 1.44.0 (Apache-2.0)
- opentelemetry-proto 1.44.0 (Apache-2.0)
- opentelemetry-sdk 1.44.0 (Apache-2.0)
- opentelemetry-semantic-conventions 0.65b0 (Apache-2.0)
- orjson 3.12.0 (MPL-2.0 AND (Apache-2.0 OR MIT))
- overrides 7.7.0 (Apache License, Version 2.0)
- packaging 26.3 (Apache-2.0 OR BSD-2-Clause)
- pandas 3.0.5 (BSD 3-Clause License

 Copyright (c) 2008-2011, AQR Capital Management, LLC, Lambda Foundry, Inc. and PyData Development Team
 All rights reserved.

 Copyright (c) 2011-2026, Open source contributors.

 Redistribution and use in source and binary forms, with or without
 modification, are permitted provided that the following conditions are met:

 * Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.

 * Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.

 * Neither the name of the copyright holder nor the names of its
   contributors may be used to endorse or promote products derived from
   this software without specific prior written permission.

 THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE
 DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
 FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
 DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
 SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER
 CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY,
 OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
)
- pathable 0.6.0 (Apache-2.0)
- platformdirs 4.11.8 (MIT)
- prompt_toolkit 3.0.53 (BSD License)
- propcache 0.5.2 (Apache-2.0)
- protobuf 7.36.1 (3-Clause BSD License)
- psutil 7.2.2 (BSD-3-Clause)
- py-key-value-aio 0.4.5 (Apache-2.0)
- pybase64 1.5.0 (BSD-2-Clause)
- pydantic 2.14.4 (MIT)
- pydantic-settings 2.15.0 (MIT)
- pydantic_core 2.50.5 (MIT)
- pyinstaller 6.22.2 (GPLv2-or-later with a special exception which allows to use PyInstaller to build and distribute non-free programs (including commercial ones))
- pyinstaller-hooks-contrib 2026.11 (Apache Software License, GNU General Public License v2 (GPLv2))
- python-dateutil 2.9.0.post0 (Dual License)
- python-dotenv 1.2.3 (BSD-3-Clause)
- python-multipart 0.0.32 (Apache-2.0)
- pywin32 312 (PSF)
- referencing 0.37.0 (MIT)
- requests 2.34.2 (Apache-2.0)
- rich 15.0.0 (MIT)
- rpds-py 2026.6.3 (MIT)
- shellingham 1.5.4 (ISC License)
- six 1.17.0 (MIT)
- sniffio 1.3.1 (MIT OR Apache-2.0)
- socksio 1.0.0 (UNKNOWN)
- sqlglot 30.18.0 (MIT)
- sse-starlette 3.4.11 (BSD-3-Clause)
- starlette 1.10.0 (BSD-3-Clause)
- tenacity 9.1.4 (Apache 2.0)
- tokenizers 0.23.2 (Apache Software License)
- tqdm 4.70.1 (MPL-2.0 AND MIT)
- truststore 0.10.4 (MIT)
- typer 0.27.2 (MIT)
- typing-inspection 0.4.4 (MIT)
- typing_extensions 4.16.0 (PSF-2.0)
- tzdata 2026.3 (Apache-2.0)
- uncalled-for 0.4.0 (# Released under MIT License

Copyright (c) 2025 Chris Guidry.

Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.)
- urllib3 2.7.0 (MIT)
- uvicorn 0.57.0 (BSD-3-Clause)
- watchfiles 1.2.0 (MIT)
- wcwidth 0.8.3 (MIT)
- websockets 17.1 (BSD-3-Clause)
- xlrd 2.0.2 (BSD)
- yarl 1.24.5 (Apache-2.0)
- zipp 4.1.0 (MIT)
- zstandard 0.25.0 (BSD-3-Clause)
