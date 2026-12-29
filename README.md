<div align="center">

<img src="app/icons/app.png" alt="Umeko robot logo" width="128">

# Umeko Desktop

**Work with an AI agent on code, documents and data.**

UMEKO: **Unified Multi-agent Execution Kernel & Orchestrator**

[English](README.md) · [Chinese (Simplified)](README.zh-CN.md)

[![Documentation](docs/documentation.svg)](https://umeiko.github.io/umeko-desktop/en/)

[![Desktop packages](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml/badge.svg)](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml)
[![Release](https://img.shields.io/github/v/release/umeiko/umeko-desktop?color=4f74c8)](https://github.com/umeiko/umeko-desktop/releases/latest)
[![PRs welcome](https://img.shields.io/badge/PRs-welcome-2ea44f?logo=github)](https://github.com/umeiko/umeko-desktop/compare)
[![Issues welcome](https://img.shields.io/badge/Issues-welcome-4f74c8?logo=github)](https://github.com/umeiko/umeko-desktop/issues/new)

<a id="downloads"></a>

<!-- umeko-downloads:standard:start -->

[![Windows x64 MSI](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/windows-msi.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.10.2/Umeko-0.10.2-windows-x64-8143166.msi)
[![macOS Apple Silicon DMG](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/macos-arm64.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.10.2/Umeko-0.10.2-macos-arm64-8143166.dmg)
[![Linux x64 TAR.GZ](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/linux.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.10.2/Umeko-0.10.2-linux-x64-8143166.tar.gz)

<!-- umeko-downloads:standard:end -->

</div>

Umeko brings [Pi Coding Agent](https://github.com/earendil-works/pi) to Windows, macOS and Linux. Open a project, pick a model and follow the work from the first tool call to the finished file. Keep the conversation open while you review a diff, check a source in the browser or preview a report.

![A project conversation with the agent in Umeko Desktop](docs-site/public/images/chat-en.png)

[Quick start](https://umeiko.github.io/umeko-desktop/en/start/quick-start.html) · [Installation](https://umeiko.github.io/umeko-desktop/en/start/install.html) · [Source build & tests](docs/user-guide.md#run-from-source) · [Troubleshooting](https://umeiko.github.io/umeko-desktop/en/troubleshooting.html)

## Start with one folder

1. **[Download Umeko](#downloads).** Run the Windows MSI, drag the macOS app to Applications or unpack the Linux archive and launch `Umeko/Umeko`. The [release page](https://github.com/umeiko/umeko-desktop/releases) also lists portable Windows ZIPs and earlier builds. Platform availability varies by release. Packages include Python, Qt, Node.js, npm and Pi.
2. **Connect a model.** In **Settings → Models & Providers**, choose a common provider, add an OpenAI- or Anthropic-compatible API, or import a trusted provider ZIP. Use your own account or API key. [Provider setup](https://umeiko.github.io/umeko-desktop/en/guide/providers.html)
3. **Drop a folder onto the sidebar**, choose a model and try a small task in a project you know.

> Find where the app saves preferences. Trace one setting from the UI to disk and link to the relevant files. Suggest a regression test. Leave the files unchanged.

Expand the tool calls to check which files the agent read. While it works, **Enter** queues a follow-up by default. **Ctrl+S** sends guidance immediately. You can change the default in **Settings → General**.

## From a question to a finished file

**Review a change.** Ask a [subagent](https://umeiko.github.io/umeko-desktop/en/guide/subagents.html) to check the tests while the main agent traces the implementation. Inspect the changes in a [Widget](https://umeiko.github.io/umeko-desktop/en/guide/widgets.html), then ask for a summary with links to the files. The [artifact pane](https://umeiko.github.io/umeko-desktop/en/guide/artifacts.html) lets you inspect the result beside the conversation.

**Repeat a task with Cowork.** Open [Cowork](https://umeiko.github.io/umeko-desktop/en/guide/cowork.html) and choose a role such as Office creator, Paper translator or Morning Briefing. For a recurring task, create a custom role with its own instructions, Skills and actions. Each instance keeps separate conversations and files.

![Cowork with built-in roles for everyday tasks](docs-site/public/images/cowork-en.png)

**Check a number against its sources.** On Windows x64, use a build from `main` after v0.10.1. Open **Cowork → Data analysis** in a local workspace. With **Enable Rubik engine** on, add an orders spreadsheet and a returns policy. Ask for net sales by region and how refunds were counted. Review the sources and SQL in the [Database](https://umeiko.github.io/umeko-desktop/en/guide/database.html) query history. The first request may download the engine and embedding model. Turn Rubik off to work with ordinary attachments.

![The Database sidebar alongside a data analysis conversation](docs-site/public/images/database-en.png)

## Choose what the agent can use

| To… | Start here |
| --- | --- |
| Work on another machine | Connect an [SSH workspace](https://umeiko.github.io/umeko-desktop/en/guide/remote.html). Check the selected host and working directory before running commands. |
| Read images, dictate or generate media | Configure [multimodal capabilities](https://umeiko.github.io/umeko-desktop/en/guide/media.html) and manage optional [local components](https://umeiko.github.io/umeko-desktop/en/guide/local-capabilities.html). |
| Reuse context and routine tasks | Explore [QuoteMem memory](https://umeiko.github.io/umeko-desktop/en/guide/memory.html), [automation](https://umeiko.github.io/umeko-desktop/en/guide/automation.html) and [Skills, extensions and MCP](https://umeiko.github.io/umeko-desktop/en/guide/skills.html). |
| Use a terminal or editor | Try the experimental [CLI and ACP adapter](https://umeiko.github.io/umeko-desktop/en/guide/cli-acp.html). With the same profile, you can resume a desktop session from the terminal. |
| Connect another client | Enable the [API proxy](https://umeiko.github.io/umeko-desktop/en/guide/api-proxy.html), map a model alias and issue a separate key for the client. |
| Message Umeko from your phone | [Connect Weixin, Feishu, QQ or a custom channel](https://umeiko.github.io/umeko-desktop/en/messaging/overview.html) and check that a reply reaches the same chat. |
| Personalize the desktop | Choose a [theme or character](https://umeiko.github.io/umeko-desktop/en/guide/appearance.html) or turn on a [desktop pet](https://umeiko.github.io/umeko-desktop/en/guide/desktop-pet.html). |

Conversations and attachment copies are stored locally. Requests can send project content to the model and tools you choose. Review **Settings → Permissions & Tools** and install extensions and provider plugins only from trusted sources. See [local data and recovery](docs/user-guide.md#local-data).

## Meet your desktop pet

Double-click Anna Yanami to chat or attach a file. [Browse the Skin Store](https://umeiko.github.io/umeko-desktop/en/guide/desktop-pet.html#store) to switch to a cat, a dog or another character. You can keep your main chat character.

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs-site/public/examples/yanami-still.png">
  <img src="docs-site/public/examples/yanami-live.webp" width="192" height="192" alt="Anna Yanami in Umeko, idle and reacting to a tap">
</picture>

## Run from source

From a clone of this repository, use Python 3.12 and Node.js 24 with npm. Install Rust 1.95+ with Cargo for native components. On Linux, check the [Qt build dependencies](docs/user-guide.md#fcitx5-on-linux) first. Run setup on the target OS to prepare the virtual environment and matching Pi runtime.

**Windows PowerShell**

```powershell
./setup.ps1
./Start-Umeko.cmd
```

**macOS and Linux**

```bash
bash setup.sh
bash Start-Umeko.sh
```

See [build prerequisites](docs/user-guide.md#build), [validation](docs/user-guide.md#validation) and [CI packages](docs/user-guide.md#ci-packages). The screenshots and guides follow `main` and may show features ahead of the latest release.

## Build an integration

- Connect a service with the [Provider SDK](provider_dev/README.md) or the [provider development Skill](provider_dev/skills/develop-umeko-provider/SKILL.md).
- Build a side panel with the [Widget SDK](plugin-runtime/README.md) and [bundled examples](umeko-plugins/). See how agents [control Widgets](runtime/umeko-docs/widget-plugins.md), [deliver files](docs/chatbox-media.md) and [manage Umeko](runtime/umeko-docs/README.md).
- [Report a problem](https://github.com/umeiko/umeko-desktop/issues/new), [open a pull request](https://github.com/umeiko/umeko-desktop/compare) or [improve the docs](https://umeiko.github.io/umeko-desktop/en/reference/contributing.html).

## Credits

Created by [umeiko](https://github.com/umeiko) with [Pi Coding Agent](https://github.com/earendil-works/pi), [Qt for Python](https://doc.qt.io/qtforpython-6/) and [Pygments](https://pygments.org/).

The robot logo is separate from the optional [Yanami fan art](app/icons/yanami-pixel.provenance.json). This project is unaffiliated with the character's rights holders. See [third-party notices](THIRD_PARTY_NOTICES.md).
