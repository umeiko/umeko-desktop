# 常见问题 {#faq}

## Umeko 自带模型或免费额度吗？ {#does-umeko-include-a-model-account-or-free-credits}

Umeko 连接你自己配置的 API 或供应商插件，不附带模型账号或额度。权限、订阅条款和费用由相应服务决定。

## 和系统里的 pi 是同一个实例吗？ {#is-it-the-same-instance-as-my-system-pi}

普通会话默认使用内置 Pi 和 Umeko 的[供应商配置](./guide/providers)。如果想复用系统 `pi`、`~/.pi` 中的登录和模型，进入 **设置 → 本地能力与环境 → 外部 Pi 运行时**，检测或指定本机安装，健康检查通过后启用。新建外部 Pi 会话即可单独使用。普通会话仍可继续使用内置 Pi。

请 Agent 管理内嵌 Pi 时，明确要求使用 `umeko_desktop` 的 `pi.run`，避免装到系统环境。见[扩展与 MCP](./guide/skills)。

## 为什么模型说不知道某个工具？ {#why-does-the-model-not-know-a-tool}

先辨认会话类型，再到 **工具与MCP** 检查预设。极简和标准 Pi 都可能让桌面工具不可用。刚从市场安装的 Widget 还需启用到当前会话。要让模型查询表格，检查本聊天的[数据库](./guide/database)开关。

确认对应扩展或 Widget 已安装并启用，且当前会话没有隐藏该工具。部分能力需要模型先用工具搜索，或按需读取 Widget 文档。安装到内嵌 Pi 后，等任务结束再刷新或重新加载。

## 关闭窗口后怎么还在运行？ {#why-is-the-app-still-running-after-i-close-it}

关闭按钮默认把窗口收进托盘，后台任务继续运行。右键托盘头像选择 **退出** 即可停止应用。后台任务完成时按系统通知设置提醒。见[聊天与通知](./guide/conversations)。

## 历史文件卡片能永久保存文件吗？ {#do-historical-file-cards-preserve-the-files}

卡片保存的是文件引用，打开时读取原文件。原文件移动或删除后，卡片就打不开了。重要产物请放在稳定的项目目录并做好备份。见[产物预览](./guide/artifacts)。

## Linux 为什么要另外下载网页组件？ {#why-is-there-a-separate-webpage-component-on-linux}

完整的 Qt WebEngine 单独分发，让基础安装包更小。内置网页和部分 PDF 预览会用到它。Markdown、代码和文本预览直接可用。见[组件流程](./guide/artifacts#linux-webpage-component)。

## 为什么同一家服务有多个账号？ {#why-can-i-add-several-accounts-from-one-provider}

每个 Key 可以单独配置别名、区域、模型与代理。`Kimi(工作)` 和 `Kimi(2)` 是两条独立的账号配置。额度由各自 Key 所属的上游账号决定。

## Skill、插件、MCP 能自动隔离风险吗？ {#are-skills-plugins-and-mcp-automatically-sandboxed}

选择项目目录不会自动限制文件访问。支持该功能的 Windows 版本可在 **设置 → 权限与工具 → Windows 命令沙箱** 查看隔离级别，禁止命令联网需要先安装管理员级隔离。若只想对某类命令加确认，可配置[命令规则](./guide/skills#command-rules)。

Pi 扩展、本地 MCP、供应商插件和 Widget 可以在本机运行代码，权限与你的用户账号相同。来源校验和宿主权限会限制部分操作。工具开关无法约束插件代码本身。请只安装可信来源的内容。

## 数据会发送到哪里？ {#where-does-my-data-go}

如果用[模型组](./guide/providers#model-groups)，故障转移时上下文可能交给组内其他供应商。语音转写、文本纠错和长期记忆也能单独选模型。处理敏感材料前，请逐项确认服务位置和权限。

配置和原生会话保存在本机。推理时，为完成任务选入的消息、工具结果或文件内容会发送到所选供应商。第三方扩展可能连接它们自己的外部服务。

## 文档里的功能为什么和我的版本不同？ {#why-does-the-documentation-differ-from-my-app}

本文档跟随 main，稳定 Release 会稍晚一些。在 **设置 → 关于与更新** 查看版本、提交与平台，再对照 [Release](https://github.com/umeiko/umeko-desktop/releases)。
