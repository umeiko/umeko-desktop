<div align="center">

<img src="app/icons/app.png" alt="Umeko robot logo" width="128">

# Umeko Desktop

**A desktop home for your coding agent.**

UMEKO: **Unified Multi-agent Execution Kernel & Orchestrator**

[English](README.md) · [Chinese (Simplified)](README.zh-CN.md)

[![Documentation](docs/documentation.svg)](https://umeiko.github.io/umeko-desktop/en/)

[![Desktop packages](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml/badge.svg)](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml)
[![Release](https://img.shields.io/github/v/release/umeiko/umeko-desktop?color=4f74c8)](https://github.com/umeiko/umeko-desktop/releases/latest)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?logo=github)](https://github.com/umeiko/umeko-desktop/compare)
[![Issues welcome](https://img.shields.io/badge/Issues-welcome-4f74c8?logo=github)](https://github.com/umeiko/umeko-desktop/issues/new)

<a id="downloads"></a>

<!-- umeko-downloads:standard:start -->

[![Windows x64 ZIP](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/windows.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.8.0/Umeko-0.8.0-windows-x64-a968129.zip)
[![macOS Apple Silicon DMG](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/macos-arm64.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.8.0/Umeko-0.8.0-macos-arm64-a968129.dmg)
[![macOS Intel DMG](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/macos-x64.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.8.0/Umeko-0.8.0-macos-x64-a968129.dmg)
[![Linux x64 TAR.GZ](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/linux.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.8.0/Umeko-0.8.0-linux-x64-a968129.tar.gz)

<!-- umeko-downloads:standard:end -->

</div>

---

Umeko is a native desktop app for working with [Pi Coding Agent](https://github.com/earendil-works/pi). Keep conversations beside their project folders, follow the agent's work, and connect the model services you choose. Built with Python and Qt Quick for Windows, macOS and Linux.

![Project conversations in the pure white theme — English interface](docs/images/chat-white-en.png)

<details>
<summary>Explore the workflow · tools, subagents and custom providers</summary>

**See the work without losing the conversation.** Thinking and tool batches expand in place; click tool files to preview them, or right-click for file actions.

![Pure white theme with expanded thinking and grouped tool calls — English interface](docs/images/process-white-en.png)

**Work with a team of agents.** Open a subagent beside the main chat, queue follow-ups or interrupt its current task. Each conversation keeps its own draft and attachments.

![Subagent conversation with queued guidance — English interface](docs/images/subagents-white-en.png)

**Bring your own provider.** Drop in a ZIP, sign in and configure its models on the same page. Export the SDK and developer Skill directly from the import dialog.

![Custom provider import with ZIP drag-and-drop and SDK exports — English interface](docs/images/provider-white-en.png)

</details>

Screenshots show the app in the pure white theme with demo data. The interface comes in Simplified Chinese and English and starts in your system language.

## Why Umeko

| | What you get |
| --- | --- |
| **Pi, on your desktop** | Native file and shell tools, Skills, extensions, MCP, session branching and automatic context compaction. |
| **A workspace for each conversation** | Project folders, independent tasks, persistent history and a resizable sidebar. Queue follow-ups or steer running work with **Ctrl+S**. |
| **Readable agent work** | Foldable thinking and tool history, colored code blocks, inline attachments, stable scrolling and text selection across messages. |
| **Your model services** | OpenAI-compatible and Anthropic providers, per-model context limits and vision settings, plus importable account-provider plugins. |
| **An API for your other tools** | An optional OpenAI / Anthropic API proxy, model aliases, LAN access and named, revocable API keys. |
| **A little personality** | Pure White (default), Grass Green, Dark and Sea-salt Blue themes, selectable characters and appearance packs. Select **Disable characters** in the main character picker for a simple robot, standard prompts and arrow controls. |

Pi can deliver images and compact file cards directly with [`submit_to_chatbox`](docs/chatbox-media.md). Click a file to open it; right-click to copy it, reveal it or attach it to chat again. Image previews support wheel zoom, drag to pan and click to close. Drag files anywhere in the chat to attach them and focus the input. Queued messages sit above the composer, where you can edit or delete them; steering interrupts the active run and sends your message immediately. Hover a message for its timestamp and copy action. Double-click selects a word; triple-click selects a paragraph. Pi settings have searchable, nested sections.

On wide windows, hover either blank side margin to reveal a Yanami control and expand or collapse that side. When a model reports an output-length limit, Umeko continues the reply automatically up to five times and keeps completed tools and code blocks together.

Selecting a chat shows a Yanami loading cover while its history loads in the background; when you switch quickly, Umeko opens the last chat you picked. Selected chat text offers a Copy / Select all context menu.

Refresh provider-reported context windows in model settings. Click the context-usage circle to compact an idle conversation; automatic compaction follows Pi's own policy. Each compaction appears as a collapsible history event. See [context windows and compaction](docs/context-compaction.md).

Background task completion uses [native desktop notifications](docs/notifications.md) while the window is minimized or in the tray; tasks lasting more than three minutes also notify while the window is visible. Click a notification to return to its conversation. Closing the main window keeps agents running in the system tray; right-click the Yanami avatar to quit.

## Get started

Use the [download buttons above](#downloads) for your platform, extract the package and open Umeko. Keep the complete application bundle together.

| Platform | Package | Launch |
| --- | --- | --- |
| Windows x64 | `windows-x64.zip` | `Umeko/Umeko.exe` |
| macOS Apple Silicon | `macos-arm64-*.dmg` or `.zip` | Drag `Umeko.app` to Applications |
| macOS Intel | `macos-x64-*.dmg` or `.zip` | Drag `Umeko.app` to Applications |
| Linux x64 | `linux-x64.tar.gz` | `Umeko/Umeko` |

Package names include the version and source commit. **Node.js, npm, Python, Qt, Pi and file-search binaries are bundled**, so Umeko runs right after you extract it. Linux needs a graphical desktop and the Qt runtime libraries. macOS packages are ad-hoc signed and not notarized; install from the [drag-to-Applications DMG](docs/macos-dmg.md), while automatic updates use the ZIP. See the [platform notes](docs/user-guide.md#requirements).

1. In **Settings → Accounts & Providers**, add a model API, or use **+** to import a trusted provider ZIP.
2. Open a project folder from the sidebar, or drag one into it.
3. Choose a model and start a conversation. While the agent is working, **Enter** queues your next message and **Ctrl+S** steers it.

Umeko connects to the model services you configure, using your own accounts and API keys.

**Common providers:** **Settings → Accounts & Providers → Common providers** offers Claude Code, Codex, Kimi Code, DeepSeek, GLM Coding Plan (including Z.ai) and MiniMax subscriptions (M Plan). For GLM and MiniMax, choose China (default) or International in the Key form. Enter an API Key and an optional account alias; endpoints and models are preconfigured, and each additional account gets its own name and model mappings. See [Common provider accounts](https://umeiko.github.io/umeko-desktop/en/guide/providers.html).

Providers and imported plugins stay in your home directory across upgrades. Set a per-provider proxy from its gear, open redacted request details after a failure, and adjust language and text size (50%–200%) in Appearance. See [preferences and upgrades](docs/preferences-and-upgrades.md).

Pi web extensions use the network. Set an npm mirror, an optional `.npmrc` and a CA file under **Settings → Agent → Pi**; see [npm and extension networking](docs/npm-and-network.md).

After an update downloads and passes verification, the separate Yanami installer stops all agents, installs the new version and restarts Umeko. See [Updates and recovery](docs/updating.md).

## Multimodal models

Open **Settings → Accounts & Providers → Multimodal model options**. Image understanding uses a vision-capable chat model or a separately configured auxiliary vision model. Image generation, speech generation, speech transcription and video generation each have a default model. Add a compatible API provider or import a provider ZIP that supports that capability.

In **Speech transcription**, choose a **Speech to text** model and optionally select a configured chat model for **Text correction**. Turn on **Enable voice input**, then click the composer microphone or hold Right Alt (Right Option on macOS) while Umeko is in the foreground. Transcription fills an editable draft. The optional correction model processes the text after recording ends. See [Multimodal model options](docs-site/en/guide/providers.md#multimodal-models).

## Make it yours

- **Keep a desktop companion:** the official desktop-pet Widget loads with its window hidden. Turn it on under **Settings → Agent → Plugin management → Desktop pet**. It follows task activity at a gentle pace, supports drag/click/right-click interactions, and accepts your own WebP/GIF/PNG or multi-action appearance ZIP. Agents manage it through the [Widget interface](runtime/umeko-docs/widget-plugins.md).
- **Extend the agent.** Open the widget menu at the bottom right and select **Tools & MCP** to manage Pi extensions and tools. Use **Add MCP** there to connect a server. The embedded Pi terminal is available in **Settings → Agent → Pi**. [Connect MCP](docs-site/en/guide/skills.md#connect-mcp)
- **Connect an account service:** build a provider ZIP with [umeko-provider-sdk](provider_dev/README.md). The [developer Skill](provider_dev/skills/develop-umeko-provider/SKILL.md) guides an AI through the same public interface; login implementations live in plugins.
- **Use Umeko as a gateway:** enable **Settings → API Proxy Service**, configure model aliases and create an API key for your other clients. Aliases are organized in [provider submenus with automatic Base URLs](docs/api-proxy-menus.md).
- **Make your own theme:** custom color themes are portable JSON files. Import, update or delete them under **Settings → Appearance**, and copy a complete creation prompt from the same page. See the [theme format and example](docs/themes.md). Reply mascots react to taps, click combos and holds.
- **Let the agent manage the app:** with **`umeko_desktop`**, the agent manages providers, plugins, themes, settings, projects, chats and updates in the running app, and the UI refreshes right away. Operations that need idle tasks return a queued job. `/help` points to the bundled [Umeko management documentation](runtime/umeko-docs/README.md), which the agent reads by topic. Umeko provider and theme settings are kept apart from Pi's terminal configuration.

Provider ZIPs and Pi extensions run as local code with your user permissions, so install them from sources you trust. Account credentials use Windows DPAPI or the macOS/Linux system keyring. Conversations stay as local Pi JSONL files. See [local data](docs/user-guide.md#local-data) and [recovery](docs/user-guide.md#factory-recovery).

## Run from source

Clone this repository, then run the setup for your operating system. Development requires Python 3.10+, Node.js 22.19+ and npm.

**Windows · PowerShell**

```powershell
./setup.ps1
./Start-Umeko.cmd
```

**macOS / Linux**

```bash
bash setup.sh
bash Start-Umeko.sh
```

Install Rust 1.88 or later for packaging, then build with `./build.ps1` on Windows or `bash build.sh` on macOS/Linux. CI builds each platform on its native runner and checks the packaged app before uploading it.

[Build and platform details](docs/user-guide.md#build) · [Tests](docs/user-guide.md#validation) · [CI packages](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml)

## CLI (experimental)

In the packaged app, open **Settings → Agent → Umeko Desktop → CLI and ACP** and click **Add CLI to PATH**. Close and reopen your terminal, then run the command for your platform in your project directory.

| Platform | CLI launcher | Start a chat | Open the desktop |
| --- | --- | --- | --- |
| Windows | `Umeko-cli.exe` next to `Umeko.exe` | `Umeko-cli.exe` | `Umeko-cli.exe desktop` |
| macOS | `Umeko.app/Contents/Resources/umeko` | `umeko` | `umeko desktop` |
| Linux | `umeko` next to the `Umeko` desktop executable | `umeko` | `umeko desktop` |

The terminal and desktop share the same profile, providers and Pi sessions. On Windows, substitute `Umeko-cli.exe` for `umeko` in the examples below. See [the setup screenshot and platform commands](docs-site/en/guide/cli-acp.md#add-cli-to-path).

- Run `umeko session list` to find a session, then `umeko chat --resume <id>` to continue it.
- Use `/models` to choose a model and thinking level or add a provider. Use `/compact [instructions]` to request context compaction.
- Press **Enter** to queue a follow-up, **Ctrl+S** to steer running work, and **Ctrl+B** to view subagent status.
- Use `umeko provider save <config.json>` for API providers and `umeko provider install <plugin.zip>` for provider plugins. See [CLI commands and provider configuration](docs-site/en/guide/cli-acp.md#cli).

## ACP integration (experimental)

Register Umeko as a local Agent in an editor that supports Agent Client Protocol. Set the command to the absolute path to `umeko` or `Umeko-cli.exe` on Windows and use `["acp"]` as the argument list. The editor connects over stdio and uses the Pi sessions and providers from the same Umeko profile.

The adapter can create, list and resume sessions, stream text turns, cancel a turn, and switch models and thinking levels. Use an absolute working directory, match the saved directory when resuming, and pass an empty `mcpServers` array. See [ACP setup and example configuration](docs-site/en/guide/cli-acp.md#acp).

## Credits

Created by [umeiko](https://github.com/umeiko). Powered by [Pi Coding Agent](https://github.com/earendil-works/pi), [Qt for Python](https://doc.qt.io/qtforpython-6/) and [Pygments](https://pygments.org/).

The app logo is a geometric robot. Optional character artwork includes the [Yanami fan-art asset and provenance](app/icons/yanami-pixel.provenance.json). This project is unaffiliated with the character's rights holders. Dependencies retain their upstream licenses; see [third-party notices](THIRD_PARTY_NOTICES.md).
