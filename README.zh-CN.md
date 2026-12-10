<div align="center">

<img src="app/icons/app.png" alt="Umeko 机器人 Logo" width="128">

# Umeko Desktop

**让你的编程 Agent，在桌面安个家。**

UMEKO: **Unified Multi-agent Execution Kernel & Orchestrator**

[English](README.md) · [简体中文](README.zh-CN.md)

[![使用文档](docs/documentation-zh.svg)](https://umeiko.github.io/umeko-desktop/)

[![Desktop packages](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml/badge.svg)](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml)
[![Release](https://img.shields.io/github/v/release/umeiko/umeko-desktop?color=4f74c8)](https://github.com/umeiko/umeko-desktop/releases/latest)
[![欢迎 PR](https://img.shields.io/badge/PRs-welcome-2ea44f?logo=github)](https://github.com/umeiko/umeko-desktop/compare)
[![欢迎 Issue](https://img.shields.io/badge/Issues-welcome-4f74c8?logo=github)](https://github.com/umeiko/umeko-desktop/issues/new)

<a id="downloads"></a>

<!-- umeko-downloads:standard:start -->

[![Windows x64 ZIP](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/windows.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.9.0/Umeko-0.9.0-windows-x64-77c974d.zip)
[![macOS Apple Silicon DMG](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/macos-arm64.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.9.0/Umeko-0.9.0-macos-arm64-77c974d.dmg)
[![macOS Intel DMG](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/macos-x64.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.9.0/Umeko-0.9.0-macos-x64-77c974d.dmg)
[![Linux x64 TAR.GZ](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/linux.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.9.0/Umeko-0.9.0-linux-x64-77c974d.tar.gz)

<!-- umeko-downloads:standard:end -->

</div>

---

Umeko 是基于 [Pi Coding Agent](https://github.com/earendil-works/pi) 的原生桌面应用。让聊天围绕项目组织，让 Agent 的工作过程清晰可见，也让你自由选择模型服务。使用 Python 与 Qt Quick 构建，支持 Windows、macOS 和 Linux。

![纯白主题下的项目与会话 · 中文界面](docs/images/chat-white-zh.png)

<details>
<summary>展开看看 · 工具记录、子智能体与自定义供应商</summary>

**过程看得见，阅读不打断。** 思考和连续工具调用可以逐级展开，点击文件名直接预览，右键可附加到聊天、复制或在文件管理器中打开。

![纯白主题下展开的思考与工具过程 · 中文界面](docs/images/process-white-zh.png)

**和一组智能体一起工作。** 在主聊天旁查看子智能体的独立对话，排队补充要求或直接介入任务；每个对话单独保留草稿和附件。

![子智能体对话与待发送队列 · 中文界面](docs/images/subagents-white-zh.png)

**把模型服务带进来。** 直接拖入供应商 ZIP，在同一页登录、刷新和配置模型。SDK 与开发 Skill 也可以从导入窗口直接导出。

![供应商 ZIP 拖入及开发资源导出 · 中文界面](docs/images/provider-white-zh.png)

</details>

以上为纯白主题界面，使用演示数据拍摄。界面支持简体中文和英文，首次启动时跟随系统语言。

## 主要特性

| | 使用体验 |
| --- | --- |
| **完整的 Pi 内核** | 原生文件与终端工具、Skills、扩展、MCP、会话分支与自动上下文压缩。 |
| **围绕项目的会话** | 独立任务、持久历史、可调整与折叠的边栏；支持消息队列和 **Ctrl+S** steering。 |
| **清晰的工作过程** | 可折叠思考与工具记录、代码着色、内嵌附件、稳定滚动与跨消息文字选取。 |
| **自由配置模型** | OpenAI 兼容与 Anthropic 服务、逐模型上下文与视觉配置，以及可导入的账号供应商插件。 |
| **给其他工具的 API** | 可选 API 代理服务、模型别名、局域网访问，以及可命名、停用和撤销的 API Key。 |
| **一点自己的风格** | 纯白（默认）、草绿、深色与海盐蓝主题，独立选择主角色与人设包。在主角色选择中勾选「不启用」，即可使用简洁机器人、普通系统提示和箭头控件。 |

使用 [`submit_to_chatbox`](docs/chatbox-media.md) 可直接展示图片和紧凑文件卡片。单击文件打开，右键复制文件或路径、在文件管理器中查看、重新附加到聊天。图片预览支持滚轮缩放、拖动查看和单击关闭。文件可以拖到聊天区任意位置，添加后自动聚焦输入框。排队消息显示在输入框上方，可编辑和删除；steering 会中断当前运行并立即发送你的消息。鼠标悬停在消息上可看到时间和复制按钮。双击选词，三击选择整段。Pi 设置支持搜索和分级展开。

宽屏时，鼠标进入左右任一侧的留白区域，就会出现八奈见推拉控件，两侧可分别展开或收回。模型返回输出长度上限时，Umeko 最多自动接续五次，并把已完成的工具结果和代码块连在一起显示。

切换聊天时立即显示八奈见加载页，历史记录在后台读取；连续切换时打开最后选中的聊天。选中聊天文字后可右键复制或全选。

可在模型设置中刷新供应商报告的上下文窗口。点击上下文用量圆环可手动压缩空闲会话；自动压缩沿用 Pi 原生策略。每次压缩作为可展开事件保留在历史中。见[上下文窗口与压缩说明](docs/context-compaction.md)。

窗口最小化或在托盘中时，后台任务完成会发送[系统通知](docs/notifications.md)；超过三分钟的任务在窗口可见时也会通知。点击通知回到对应会话。关闭主窗口后 Agent 在托盘中继续运行，右键八奈见头像退出应用。

## 开始使用

点击[上方下载按钮](#downloads)获取对应平台的安装包，解压后运行。请保留完整应用目录。

| 平台 | 下载包 | 入口 |
| --- | --- | --- |
| Windows x64 | `windows-x64.zip` | `Umeko/Umeko.exe` |
| macOS Apple Silicon | `macos-arm64-*.dmg` 或 `.zip` | 把 `Umeko.app` 拖入「应用程序」 |
| macOS Intel | `macos-x64-*.dmg` 或 `.zip` | 把 `Umeko.app` 拖入「应用程序」 |
| Linux x64 | `linux-x64.tar.gz` | `Umeko/Umeko` |

文件名包含版本与源码提交号。**Node.js、npm、Python、Qt、Pi 和文件搜索程序已随包提供**，解压即可运行。Linux 需要图形桌面及 Qt 运行库。macOS 包使用临时签名，未经公证；可用[拖入安装的 DMG](docs/macos-dmg.md) 安装，自动更新使用 ZIP 包。详见[平台说明](docs/user-guide.md#requirements)。

1. 在 **设置 → 账号与供应商** 添加模型 API，或点击 **+** 导入可信的供应商 ZIP。
2. 从边栏打开项目目录，也可以直接拖入文件夹。
3. 选择模型开始聊天。Agent 工作时，**Enter** 加入队列，**Ctrl+S** 优先处理补充内容。

Umeko 连接你自己配置的模型服务，使用你自己的账号和 API Key。

**常见供应商：** **设置 → 账号与供应商 → 常见供应商** 提供 Claude Code、Codex、Kimi Code、DeepSeek、GLM Coding Plan（含 Z.ai）和 MiniMax 订阅（M Plan）。GLM 与 MiniMax 在 Key 表单中选择国内站（默认）或国际站。填写 API Key 和可选的账号别名即可，地址和模型已预先配置；每增加一个账号，都会得到独立的名称和模型映射。见[常见供应商账号](https://umeiko.github.io/umeko-desktop/guide/providers.html)。

供应商和已导入的插件保存在用户目录中，升级后继续保留。可在供应商的齿轮中单独设置代理，请求失败后可打开脱敏的请求详情，并在外观中调整语言和文字大小（50%–200%）。见[偏好设置与升级](docs/preferences-and-upgrades.md)。

Pi 的网络类扩展需要联网。在 **设置 → Agent → Pi** 中可设置 npm 镜像、可选的 `.npmrc` 和 CA 文件；见[npm 与扩展网络](docs/npm-and-network.md)。

更新下载并校验通过后，独立的八奈见安装器会停止所有 Agent、安装新版本并重新启动 Umeko。见[更新与恢复](docs/updating.md)。

## 多模态模型设置

打开 **设置 → 账号与供应商 → 多模态模型选项**。图像理解可以使用聊天供应商的视觉模型，也可以单独配置辅助视觉。图像生成、语音生成、语音转写和视频生成各有自己的默认模型，可添加兼容 API 或导入支持对应能力的供应商 ZIP。

在 **语音转写** 页选择 **语音转文字** 模型，再按需从已配置的聊天模型中选一个做 **文本纠错**。开启 **语音输入** 后，可点聊天输入框里的麦克风开始和停止，或在应用前台按住右 Alt（macOS 上为右 Option）说话。转写会进入可编辑的草稿，选配的纠错模型在录音结束后处理文字。见[多模态模型选项](docs-site/guide/providers.md#multimodal-models)。

## 扩展你的工作方式

- **桌面小宠物：** 官方 Widget 默认显示并保持置顶。可拖动、点击互动、用右键菜单调整大小，或在 **设置 → Agent → 插件管理 → 桌面小宠物** 中导入 WebP / GIF / PNG 或多动作形象 ZIP。Agent 通过 [Widget 接口](runtime/umeko-docs/widget-plugins.md) 管理它。
- **配置 Agent。** 打开右下角的 Widget 菜单并选择 **工具与MCP**，可管理 Pi 扩展和工具，也可用 **添加 MCP** 连接服务器。内嵌 Pi 终端可在 **设置 → Agent → Pi** 中打开。[连接 MCP](docs-site/guide/skills.md#connect-mcp)
- **接入账号服务：** 用 [umeko-provider-sdk](provider_dev/README.md) 开发供应商 ZIP，也可以把[开发 Skill](provider_dev/skills/develop-umeko-provider/SKILL.md) 交给 AI。登录实现独立放在插件中。
- **连接其他客户端：** 在 **API 代理服务** 中配置模型映射、创建 API Key 并启动服务。别名按[供应商二级菜单组织，Base URL 自动生成](docs/api-proxy-menus.md)。
- **制作自己的主题：** 外观设置可导入、更新、切换和删除 JSON 配色主题，也能一键复制完整制作提示词；参见[主题格式与示例](docs/themes.md)。回复末尾的小八奈见支持点击、长按和连击彩蛋。
- **让 Agent 管理应用：** Agent 通过 **`umeko_desktop`** 管理正在运行的应用中的供应商、插件、主题、设置、项目、聊天和更新，界面随即刷新。需要等任务空闲的操作会返回排队中的任务。`/help` 指向内置的 [Umeko 管理文档](runtime/umeko-docs/README.md)，Agent 按主题读取。Umeko 的供应商和主题设置与 Pi 终端配置分开保存。

供应商 ZIP 与 Pi 扩展以你的用户权限作为本机代码运行，请从可信来源安装。账号凭据使用 Windows DPAPI 或 macOS/Linux 系统密钥环；会话保存在本机 Pi JSONL 文件中。详见[数据目录](docs/user-guide.md#local-data)与[内核恢复](docs/user-guide.md#factory-recovery)。

## 从源码运行

克隆仓库后，按系统运行。开发环境需要 Python 3.10+、Node.js 22.19+ 与 npm。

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

打包需要 Rust 1.88 或更新版本。Windows 使用 `./build.ps1`，macOS/Linux 使用 `bash build.sh`。CI 在各平台的原生环境中构建，检查打包后的应用再上传。

[构建详情](docs/user-guide.md#build) · [测试方法](docs/user-guide.md#validation) · [CI 流水线](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml)

## CLI 实验版

安装桌面包后，在 **设置 → Agent → Umeko Desktop → 命令行与 ACP** 点击 **配置 CLI 到 PATH**。关闭并重新打开终端，到项目目录运行对应命令。

| 平台 | CLI 启动器 | 打开聊天 | 打开桌面 |
| --- | --- | --- | --- |
| Windows | 与 `Umeko.exe` 同目录的 `Umeko-cli.exe` | `Umeko-cli.exe` | `Umeko-cli.exe desktop` |
| macOS | `Umeko.app/Contents/Resources/umeko` | `umeko` | `umeko desktop` |
| Linux | 与桌面程序 `Umeko` 同目录的 `umeko` | `umeko` | `umeko desktop` |

终端和桌面共用同一个 Umeko 配置和会话。后续示例使用 `umeko`，Windows 请换成 `Umeko-cli.exe`。见[安装截图与各平台命令](docs-site/guide/cli-acp.md#add-cli-to-path)和[源码启动方式](runtime/umeko-docs/cli-acp.md#从源码启动-cli)。

- `umeko session list` 列出会话，`umeko chat --resume <id>` 继续会话。
- 生成期间，`Enter` 排队，`Ctrl+S` 优先介入，`Ctrl+Q` 保持排队，`Ctrl+C` 停止本轮。`Ctrl+B` 展开只读子智能体状态。
- 输入 `/` 可选择 `/models` 或 `/compact [说明]`。`/models` 支持搜索模型，按方向键选择模型与思考强度，并提供新增常见、自定义 API 或 ZIP 供应商的入口。ZIP 导入后的登录在桌面端完成。`/compact` 在忙碌时排队。
- 普通滚轮浏览终端滚动历史。`PgUp` 进入历史视图，`Ctrl+End` 返回最新输出，`Ctrl+O` 展开思考和工具详情。
- `umeko provider install <plugin.zip>` 导入供应商 ZIP 并返回账号 ID。用 `umeko provider config <id> <config.json>` 更新插件配置。普通供应商用 `umeko provider save <config.json>`，配置包含 `name`、`api`、`baseUrl`、`keyEnv` 以及 `models`（每项为 `upstream` 和 `alias`）。`keyEnv` 引用调用端的环境变量。

## ACP 接入（实验版）

支持 Agent Client Protocol 的编辑器可以把 Umeko 注册为本地 Agent。将命令设为 `umeko` 或 Windows 的 `Umeko-cli.exe` 的绝对路径，参数填 `["acp"]`。编辑器通过 stdio 连接，复用同一用户配置里的 Pi 会话和模型供应商。

当前支持创建、列出与恢复会话、流式文本对话、取消本轮、模型与思考强度切换。工作目录使用绝对路径，恢复时使用会话原有目录，`mcpServers` 传空数组。见[接入步骤和配置示例](docs-site/guide/cli-acp.md#acp)。

## 致谢

作者：[umeiko](https://github.com/umeiko)。基于 [Pi Coding Agent](https://github.com/earendil-works/pi)、[Qt for Python](https://doc.qt.io/qtforpython-6/) 与 [Pygments](https://pygments.org/) 构建。

项目 Logo 使用几何机器人。可选角色形象包含[像素八奈见同人素材](app/icons/yanami-pixel.provenance.json)，本项目与角色权利方无关联。依赖遵循各自许可证，见[第三方声明](THIRD_PARTY_NOTICES.md)。
