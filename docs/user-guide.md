# Umeko Desktop user guide

[English handbook](https://umeiko.github.io/umeko-desktop/en/) · [中文使用文档](https://umeiko.github.io/umeko-desktop/) · [README](../README.md) · [简体中文 README](../README.zh-CN.md) · [Releases](https://github.com/umeiko/umeko-desktop/releases)

This page links to the guides in this checkout and covers source setup, packaging and recovery. For a first installation, follow [Install & update](../docs-site/en/start/install.md) and [Quick start](../docs-site/en/start/quick-start.md). The guides track `main`. Check your version and source commit in **Settings → About & Updates** when comparing a release to the screenshots.

## Requirements

Desktop packages include Python, Qt, Pi, Node.js, npm and file-search tools. Choose the archive or installer for your operating system and CPU. Keep the entire application folder when using a portable build.

| Platform | Installation notes |
| --- | --- |
| Windows x64 | Run the MSI or extract the ZIP and launch `Umeko.exe`. Quit the running app before replacing it. |
| macOS | Use the [DMG](macos-dmg.md) for your CPU and drag Umeko to Applications. Builds are ad-hoc signed and not notarized. Intel packages are available only in selected releases. An unlocked login Keychain is needed for credentials. |
| Linux x64 | Extract the tarball and run `Umeko/Umeko` in a graphical desktop session. Install Qt platform dependencies and unlock the desktop keyring. Inline audio needs the PulseAudio client library (`libpulse0` on Ubuntu). |

You need access to a chat model. In **Settings → Models & Providers**, choose a common provider, configure an API or install a trusted provider plugin. Your service determines account access, quotas and billing. See [Accounts & models](../docs-site/en/guide/providers.md) and [provider network settings](preferences-and-upgrades.md#provider-proxies).

## Projects and conversations

Drop a project folder on the sidebar and select a model. For a first task, ask where a feature is implemented and request file links before asking for edits. Review the tool calls, check the changes and run the relevant tests. Project extensions and tools can execute code, so start with a folder you trust.

| If you want to… | Follow this guide |
| --- | --- |
| Return to a task, import a Pi session or organize history | [Projects & conversations](../docs-site/en/guide/conversations.md) · [Compaction](context-compaction.md) · [Notifications](notifications.md) |
| Assign part of the work and inspect results | [Subagents](../docs-site/en/guide/subagents.md) · [Widgets](../docs-site/en/guide/widgets.md) · [Files, webpages & previews](../docs-site/en/guide/artifacts.md) |
| Create documents, translate a paper or build a reusable role | [Cowork](../docs-site/en/guide/cowork.md) · [Media](../docs-site/en/guide/media.md) |
| Check a spreadsheet against reference documents | [Database and Rubik](../docs-site/en/guide/database.md) for local Windows x64 workspaces. Turn off Rubik to use files as ordinary attachments. |
| Manage local engines, memory or a remote host | [Local capabilities](../docs-site/en/guide/local-capabilities.md) · [QuoteMem](../docs-site/en/guide/memory.md) · [Remote workspaces](../docs-site/en/guide/remote.md) |
| Schedule work or react to events | [Automation](../docs-site/en/guide/automation.md) · [Hook reference](../runtime/umeko-docs/hooks.md) |
| Change the look of the app | [Appearance](../docs-site/en/guide/appearance.md) · [Theme JSON](themes.md) · [Character packs](characters.md) |

### Sending and steering

While the agent works, **Enter** queues a message by default. Edit or remove queued messages above the composer. **Ctrl+S** sends a new instruction immediately. To change how ordinary messages are delivered during a task, open **Settings → General**. Review the selected model, project and permissions before sending files.

### Desktop control

Open **Settings → Computer use** to check Umeko CUA availability, install the component if needed and manage access. Use a local conversation. Review the app or window requested before granting access.

On macOS, allow Accessibility for control. Window capture also needs macOS 14 or later and Screen Recording permission. On Linux, use system Python 3, PyGObject and AT-SPI 2 in a graphical D-Bus session. Wayland supports accessible controls. Screenshots and directed pointer and keyboard events require native X11. See the [computer use reference](../runtime/umeko-docs/computer-use.md).

## Pi capabilities

- Manage [Skills, extensions and MCP](../docs-site/en/guide/skills.md). For installation failures, check [npm, proxies and certificates](npm-and-network.md). Install only trusted packages. Extensions and provider plugins run local code.
- Use the [Umeko management reference](../runtime/umeko-docs/README.md) to see what the agent can inspect or change through `umeko_desktop`. For integrating a service, start with the [Provider SDK](../provider_dev/README.md) and [development Skill](../provider_dev/skills/develop-umeko-provider/SKILL.md).
- To continue in a terminal, choose **Settings → Local & Environment → Add CLI to PATH** in a packaged build. Reopen the terminal, run `umeko session list`, then `umeko chat --resume <id>` from the saved project directory. On Windows use `Umeko-cli.exe` in place of `umeko`. See [CLI and ACP setup](../docs-site/en/guide/cli-acp.md) and [source launchers](../runtime/umeko-docs/cli-acp.md).

## API proxy service

To let another client call a configured model, enable **Settings → API Proxy Service**, map a model alias and issue a key for that client. Copy the displayed base URL and alias into the client. Keep access local unless other machines need it. Revoke the client's key when you stop using it. See [API proxy setup](../docs-site/en/guide/api-proxy.md) and [model menus and URLs](api-proxy-menus.md).

## Local data

The default profile is `~/.umeko/desktop` on all three platforms. Check **Settings → General** for the current data directory. Set `UMEKO_DATA_DIR` before launch to use a separate profile for a test. A separate profile still has access to the working directory you select. Use a disposable project for tests that edit files.

- **History.** Pi JSONL transcripts and attachment copies are ordinary local files. Protect them as you would the project itself. Requests can send content to configured model providers and external tools.
- **Credentials.** Windows uses DPAPI, macOS uses a key in the login Keychain and Linux uses the desktop keyring. A profile copy alone may not restore access. Be prepared to sign in again on another machine.
- **Backups.** Quit the application before copying its profile. Back up working directories and any separately configured component storage independently. See [preferences and upgrades](preferences-and-upgrades.md).

### Factory recovery

If a Pi configuration or extension prevents a chat from starting, wait for active tasks to finish. In **Settings → Kernel & Advanced**, expand **Management and recovery → Terminal and recovery**. Select **Restore bundled engine** and review the confirmation.

Umeko backs up configuration under `pi-backups/` in the profile, verifies the bundled Pi runtime and selects a fresh personal Pi directory in recovery mode. Projects, conversations, provider accounts and the old Pi directory remain available. Test a new conversation before bringing back third-party resources. This backup covers Pi configuration only. See [recovery implementation](../app/pi_management.py) and [troubleshooting](../docs-site/en/troubleshooting.md).

## About and application updates

Check the app version, build provenance and active Pi version under **Settings → About & Updates**. Desktop and Pi updates are separate. See [updating and recovery](updating.md).

There are two ways to try development work. The [rolling Preview prerelease](https://github.com/umeiko/umeko-desktop/releases/tag/preview) distributes a Windows build. The **Preview** update channel prepares a managed source checkout and shares your profile with Release. Back up your profile before switching. Returning to Release does not reverse data migrations. Review [channel preparation and rollback limits](preferences-and-upgrades.md#release-and-preview-channels) first.

## Run from source

Clone the repository and open a shell at its root. Use **Python 3.12** with `venv` and **Node.js 24** with npm. The setup scripts mention Python 3.10, but [the pinned Pillow version](../requirements.txt) requires at least 3.11. The Node.js baseline is 22.19. For the native components, use Rust 1.95 or newer with Cargo and a platform linker. Without Cargo, setup skips optional components such as the local capability manager.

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

Setup creates `.venv`, installs the [locked Node dependencies](../runtime/package-lock.json), runs [runtime preparation](../prepare_runtime.py) and fetches the search tools. Run it on each target OS. Repeat setup after dependency changes and prepare the matching runtime before testing bridge changes. The Pi dependency lives in [runtime/package.json](../runtime/package.json). Packaged Node versions and checksums live in [node-distributions.json](../scripts/node-distributions.json).

### Fcitx5 on Linux

Linux setup builds a matching Qt input plugin. Install a C++ compiler, `extra-cmake-modules`, `libxkbcommon-dev`, `libxcb1-dev` and `libx11-dev` on Ubuntu. Check the remaining desktop libraries listed in the **Linux desktop libraries** step of [build.yml](../.github/workflows/build.yml) before setup. Fcitx5 and a language engine must be running in the desktop session. To override just one launch, use `UMEKO_QT_IM_MODULE=ibus bash Start-Umeko.sh` or `UMEKO_QT_IM_MODULE=fcitx bash Start-Umeko.sh`. See [Fcitx5 build and verification](linux-ime-fcitx5.md).

### Offline search tools

Setup and packaging fetch the pinned [fd and ripgrep archives](../scripts/search-tools.json), verify their checksums and install the matching binaries for Pi. Local file search can then run offline. Model requests and network tools still depend on their configured services.

## Build

Build on the target OS and CPU after setup. Install Rust with Cargo as described above. The [local capability manager](../native/local-capabilities/Cargo.toml) and [system snapshot collector](../native/system-snapshot/Cargo.toml) require Rust 1.95. Use the Windows MSVC toolchain, Xcode Command Line Tools with the macOS 14 SDK or later, or the Linux native dependencies in [the build workflow](../.github/workflows/build.yml).

| Platform | From the repository root | Default application path |
| --- | --- | --- |
| Windows PowerShell | `./build.ps1` | `dist/Umeko/Umeko.exe` |
| macOS | `bash build.sh` | `dist/Umeko.app` |
| Linux | `bash build.sh` | `dist/Umeko/Umeko` |

Close a running copy before replacing its bundle. Packaging includes the native CUA installer. For a source run that needs it, use the virtual environment's Python to run `scripts/build-local-capabilities.py --with-cua` after setup.

### CI packages

[Desktop packages](../.github/workflows/build.yml) selects jobs from the changed files and manual inputs. A documentation-only change can skip packaging. Ordinary package runs target Windows x64. Manual runs can add Apple Silicon or request the full stable matrix, which adds Linux x64 and includes Intel macOS only for versions ending in `.0`.

Find short-lived build artifacts in [Actions](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml). Stable publication is a [separate workflow](../.github/workflows/publish.yml) that checks the selected build, required jobs and package manifests. A release can target a subset of platforms. See [platform selection](../scripts/release_platforms.py).

## Validation

After setup, run these checks from the repository root. On Windows replace `.venv/bin/python` with `.venv/Scripts/python.exe`.

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
.venv/bin/python tests/ui_smoke.py
.venv/bin/python tests/chat_interaction_smoke.py
.venv/bin/python tests/sidebar_ui_smoke.py
.venv/bin/python tests/api_proxy_ui_smoke.py
.venv/bin/python tests/pi_management_ui_smoke.py
```

These are local checks. Use [CI test locations](ci.md) and the [workflow](../.github/workflows/build.yml) for the current Node, Python, native and offscreen test lists.

### Conversation and settings interaction

On a real desktop, use an isolated profile with the prepared runtime. Switch between short and long conversations, reverse scroll direction, return to a saved position and open right-sidebar Widgets. Check input methods, keyring dialogs and the packaged launcher on the target OS. Offscreen smoke tests cannot establish display responsiveness or native integration behavior.
