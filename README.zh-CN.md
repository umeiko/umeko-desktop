<div align="center">

<img src="app/icons/app.png" alt="Umeko 机器人 Logo" width="128">

# Umeko Desktop

**和 AI 智能体一起写代码、做文档、查数据。**

UMEKO: **Unified Multi-agent Execution Kernel & Orchestrator**

[English](README.md) · [简体中文](README.zh-CN.md)

[![使用文档](docs/documentation-zh.svg)](https://umeiko.github.io/umeko-desktop/)

[![Desktop packages](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml/badge.svg)](https://github.com/umeiko/umeko-desktop/actions/workflows/build.yml)
[![Release](https://img.shields.io/github/v/release/umeiko/umeko-desktop?color=4f74c8)](https://github.com/umeiko/umeko-desktop/releases/latest)
[![欢迎 PR](https://img.shields.io/badge/PRs-welcome-2ea44f?logo=github)](https://github.com/umeiko/umeko-desktop/compare)
[![欢迎 Issue](https://img.shields.io/badge/Issues-welcome-4f74c8?logo=github)](https://github.com/umeiko/umeko-desktop/issues/new)

<a id="downloads"></a>

<!-- umeko-downloads:standard:start -->

[![Windows x64 MSI](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/windows-msi.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.10.2/Umeko-0.10.2-windows-x64-8143166.msi)
[![macOS Apple Silicon DMG](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/macos-arm64.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.10.2/Umeko-0.10.2-macos-arm64-8143166.dmg)
[![Linux x64 TAR.GZ](https://raw.githubusercontent.com/umeiko/umeko-desktop/main/docs/downloads/linux.svg)](https://github.com/umeiko/umeko-desktop/releases/download/v0.10.2/Umeko-0.10.2-linux-x64-8143166.tar.gz)

<!-- umeko-downloads:standard:end -->

</div>

Umeko 把 [Pi Coding Agent](https://github.com/earendil-works/pi) 带到 Windows、macOS 和 Linux 桌面。打开项目、选好模型，就能在对话里看到智能体读了哪些文件、执行了什么命令。要核对代码改动、查网页原文或预览报告，打开右侧栏就能边看边聊。

![Umeko 桌面端的项目与对话](docs-site/public/images/chat-zh.png)

[快速上手](https://umeiko.github.io/umeko-desktop/start/quick-start.html) · [安装与更新](https://umeiko.github.io/umeko-desktop/start/install.html) · [源码构建与测试](docs/user-guide.md#run-from-source) · [故障排查](https://umeiko.github.io/umeko-desktop/troubleshooting.html)

## 从一个熟悉的项目开始

1. **[下载 Umeko](#downloads)**。Windows 运行 MSI 安装包，macOS 将应用拖到「应用程序」，Linux 解压后运行 `Umeko/Umeko`。[发布页](https://github.com/umeiko/umeko-desktop/releases)还提供 Windows 便携 ZIP 和历史版本。各版本支持的平台以发布页为准。安装包已包含 Python、Qt、Node.js、npm 和 Pi。
2. **接入模型**。打开「设置 → 模型与供应商」，选择常见供应商，添加兼容 OpenAI 或 Anthropic 的 API，或导入可信的供应商 ZIP。按提示登录自己的账号或填写 API Key。[查看接入步骤](https://umeiko.github.io/umeko-desktop/guide/providers.html)
3. **把项目文件夹拖到左侧栏**，选好模型，试着发一条消息。

> 帮我找出这个应用把偏好设置存在哪里。挑一项设置，从界面一直追到写入磁盘的代码，附上文件链接，再建议一个回归测试。先不要修改文件。

展开工具记录，就能检查智能体读过哪些文件。任务运行时，默认按 **Enter** 让下一条消息排队，按 **Ctrl+S** 立即补充指示。可以在「设置 → 常规」调整发送方式。

## 从问题到交付

**审查一次改动。** 让主智能体梳理实现，同时请[子智能体](https://umeiko.github.io/umeko-desktop/guide/subagents.html)检查测试覆盖。用右侧的 [Widget](https://umeiko.github.io/umeko-desktop/guide/widgets.html) 查看改动，再让智能体写一份附文件链接的评审摘要，在[预览面板](https://umeiko.github.io/umeko-desktop/guide/artifacts.html)里逐项核对。

**把经常做的事交给固定角色。** 打开[协同办公](https://umeiko.github.io/umeko-desktop/guide/cowork.html)，选择「文档生成」「论文翻译」或「每日早报」。也可以为自己的工作搭建角色，配好指令、Skills 和常用动作。同一个角色能创建多个实例，各自保留对话和资料。

![协同办公工作台与内置角色](docs-site/public/images/cowork-zh.png)

**查清一笔数字是怎么算出来的。** 使用 v0.10.1 之后的主线构建时，在 Windows x64 的本地工作区打开「协同办公 → 数据分析」，保持「启用Rubik引擎」开启。添加订单表和退款规则，问「各地区净销售额是多少？退款怎么算？」再到[数据库](https://umeiko.github.io/umeko-desktop/guide/database.html)的查询记录里核对资料来源和 SQL。首次使用可能需要下载引擎和向量模型。关闭 Rubik 后，表格会作为普通附件处理。

![数据分析对话与右侧数据库面板](docs-site/public/images/database-zh.png)

## 按需配置智能体

| 想做什么 | 从这里开始 |
| --- | --- |
| 在另一台机器上工作 | 通过 SSH 连接[远程工作区](https://umeiko.github.io/umeko-desktop/guide/remote.html)，执行命令前先确认主机和工作目录。 |
| 识图、语音输入或生成媒体 | 配置[多模态能力](https://umeiko.github.io/umeko-desktop/guide/media.html)，按需安装[本地组件](https://umeiko.github.io/umeko-desktop/guide/local-capabilities.html)。 |
| 记住偏好、处理重复任务 | 了解 [QuoteMem 长期记忆](https://umeiko.github.io/umeko-desktop/guide/memory.html)、[自动化](https://umeiko.github.io/umeko-desktop/guide/automation.html)以及 [Skills、扩展与 MCP](https://umeiko.github.io/umeko-desktop/guide/skills.html)。 |
| 在终端或编辑器里继续工作 | 试用 [CLI 与 ACP](https://umeiko.github.io/umeko-desktop/guide/cli-acp.html)。使用同一份配置时，可以在终端接着桌面会话聊。 |
| 让其他客户端调用模型 | 启用 [API 代理服务](https://umeiko.github.io/umeko-desktop/guide/api-proxy.html)，设置模型别名，为客户端单独创建密钥。 |
| 从手机发任务 | [接入微信、飞书、QQ 或自定义渠道](https://umeiko.github.io/umeko-desktop/messaging/overview.html)，绑定全局智能体，检查私聊收发。 |
| 个性化桌面 | 更换[主题和角色](https://umeiko.github.io/umeko-desktop/guide/appearance.html)，或开启[桌面宠物](https://umeiko.github.io/umeko-desktop/guide/desktop-pet.html)。 |

聊天记录和附件副本保存在本机。发起请求时，项目内容可能会发送给你选择的模型和工具。请在「设置 → 权限与工具」检查权限，只安装来源可信的扩展和供应商插件。[了解本地数据与恢复](docs/user-guide.md#local-data)

## 桌面宠物与皮肤商店

双击八奈见杏菜就能聊天、发附件。想在桌面养只布偶猫或拉布拉多？去[皮肤商店](https://umeiko.github.io/umeko-desktop/guide/desktop-pet.html#store)挑一个，主聊天里的角色可以保持不变。

<picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs-site/public/examples/yanami-still.png">
  <img src="docs-site/public/examples/yanami-live.webp" width="192" height="192" alt="Umeko 内置桌宠八奈见杏菜的待机与点按反应">
</picture>

## 从源码运行

建议使用 Python 3.12 和带 npm 的 Node.js 24。构建原生组件需要 Rust 1.95 或更高版本及 Cargo。Linux 用户请先安装 [Qt 构建依赖](docs/user-guide.md#fcitx5-on-linux)。克隆仓库后，在目标系统的仓库根目录执行以下命令，准备虚拟环境和配套的 Pi 运行时。

**Windows PowerShell**

```powershell
./setup.ps1
./Start-Umeko.cmd
```

**macOS 和 Linux**

```bash
bash setup.sh
bash Start-Umeko.sh
```

参见[构建依赖](docs/user-guide.md#build)、[测试方法](docs/user-guide.md#validation)和 [CI 构建包](docs/user-guide.md#ci-packages)。截图和指南跟随 `main` 更新，部分功能可能还未进入稳定版。

## 开发与贡献

- 用[供应商 SDK](provider_dev/README.md) 或[开发 Skill](provider_dev/skills/develop-umeko-provider/SKILL.md) 接入自己的服务。
- 参考 [Widget SDK](plugin-runtime/README.md) 和[内置示例](umeko-plugins/)开发侧栏。了解智能体如何[调用 Widget](runtime/umeko-docs/widget-plugins.md)、[交付文件](docs/chatbox-media.md)和[管理 Umeko](runtime/umeko-docs/README.md)。
- [反馈问题](https://github.com/umeiko/umeko-desktop/issues/new)、[提交 PR](https://github.com/umeiko/umeko-desktop/compare) 或[完善文档](https://umeiko.github.io/umeko-desktop/reference/contributing.html)。

## 致谢

[umeiko](https://github.com/umeiko) 基于 [Pi Coding Agent](https://github.com/earendil-works/pi)、[Qt for Python](https://doc.qt.io/qtforpython-6/) 和 [Pygments](https://pygments.org/) 开发了 Umeko。

项目 Logo 使用几何机器人。可选角色形象包含[像素八奈见同人素材](app/icons/yanami-pixel.provenance.json)，本项目与角色权利方无关联。依赖遵循各自许可证，见[第三方声明](THIRD_PARTY_NOTICES.md)。
