# Umeko 使用与管理文档

这里描述的是**当前 Umeko Desktop**。Pi 是内嵌的 Agent 内核；供应商连接、账号、模型映射、桌面主题、项目及聊天由 Umeko 管理，配置这些内容时以本文档为准。

Umeko Desktop 的临时文件存放在当前项目的 `./.umeko` 目录下。聊天中选中文字后可用「附加到聊天」生成 Markdown 文本附件，文件名取选中文字的前 20 个字符；重名时自动加序号，内容保留原选文。

桌面管理入口为 `umeko_desktop`。有合适的独立 Widget 工具时，按工具名直接调用。查找桌面管理操作时可调用 `{"operation":"help"}`。Umeko 的“插件”分为 **Provider 插件**和 **Widget 插件**：接入模型、登录认证查 Provider；桌面面板、与已激活插件通讯查 Widget。`help` 的 `arguments.topic` 可为 `provider`、`widget` 或 `plugins`，会定位相应文档；Widget 分类还列出当前会话已激活的 Widget 和文档路径。`/help` 只提供目录位置。配置一律通过 `umeko_desktop` 修改，Pi 相关操作使用 Umeko 内嵌的 Pi；不要手工改写 `settings.json`。

- [委派子代理：选择不同模型、正确调用名称、并行任务](delegate-subagents.md)
- [工具协议、批量与排队](control.md)
- [使用 computer_use 操作本机应用和 browser_use 操纵内置浏览器](computer-use.md)（help 主题 computer-use）
- [协同办公与 Coworker 搭建、侧栏动作和表单](cowork.md)
- [添加供应商、模型和网络](providers.md)
- [辅助视觉模型和 analyze_image](auxiliary-vision.md)
- [语音合成引擎、Irodori 安装与参数调整](speech-engine.md)（help 主题 speech）
- [Provider 插件：供应商接入、认证与模型](provider-plugins.md)
- [Widget 插件：桌面面板与 Agent 交互](widget-plugins.md)
- [制作和导入主题、生成与设置聊天背景](themes.md)（`help` 的 `themes` 主题）
- [动画形象、角色资源和第三方形象包](characters.md)
- [Umeko Desktop、外观、运行与上下文设置](settings.md)（`help` 的 `settings` 主题）
- [命令规则与记住审批](command-rules.md)
- [事件钩子与审核](hooks.md)（`help` 的 `hooks` 主题）
- [报错排查、SSL 断连与上下文恢复 sessions.recover](sessions.md)（`help` 的 `troubleshooting` 主题）
- [项目、跨会话提问、执行状态、最终回复、归档与分支](sessions.md)（`help` 的 `sessions` 主题）
- [Umeko CLI 与 ACP：打包版 PATH 配置、终端续聊和编辑器接入](cli-acp.md)
- [数据库](database.md) · `help(topic="database")` · 用表格和参考文档问答，管理共享资料、业务规则与查询记录。已启用时可直接使用 `widget_database`。
- [本地能力包的安装、离线导入、停用和目录迁移](local-capabilities.md)
- [QuoteMem 长期记忆、向量检索与更新](local-capabilities.md)
- [在远程环境运行命令与传输文件](remote-environments.md)
- [Pi 扩展、Skills 与 MCP](extensions.md)
- [API 代理、访问密钥和更新](server-updates.md)
- [全部操作及参数](operations.md)

## Generation（多模态与语音输入）

引擎和权重通过 [本地能力管理](local-capabilities.md) 按能力包查看和下载。用 `localCapabilities.list` 获取当前设备上的可用能力。

用 `{"operation":"help","arguments":{"topic":"generation"}}` 读取 [Generation 配置指南](generation-providers.md)，查找 `image_gen`、`voice_gen`、`video_gen`、`audio_recognition` 的配置方法，以及 HAIDASS ASR 的本地语音输入部署流程。用 `generation.get` 核对当前选择。辅助图像理解使用 [`analyze_image`](auxiliary-vision.md)。

## 使用约定

用 `read` 读取文件时，`offset` 从第 1 行开始，`limit` 限制行数。单行超过 50 KiB 时，按返回提示保留行号并传入下一个 `charOffset`。例如 `{"path":"data.json","offset":1,"charOffset":51200,"charLimit":1000}` 从第 1 行跳过 51200 个 Unicode 码点，再读最多 1000 个。中文和 emoji 按码点计数，每页正文仍受 50 KiB 限制。

传入任一字符参数后只读指定行，忽略 `limit`。默认从第 1 行、第 0 个码点开始。读取时隐藏文件开头的 UTF-8 BOM，它不计入字符偏移，磁盘内容不变。UTF-16、GB18030（含 GBK）和 Shift-JIS 文本会在开头注明编码。无 BOM 的编码根据内容推断，短文本可能有歧义，编辑时请确认并保留原编码。

先查询实际配置和 ID，再做用户要求的修改。密钥只使用用户提供的值；已保存的密钥无需读出，编辑供应商时留空即保留原值。删除、卸载、恢复出厂、安装更新等操作按用户的明确要求执行。任务正在使用的连接及会话会排队处理；返回 `queued` 或 `accepted` 时，告诉用户操作已排队，等 `done` 后再报告完成。

配置、插件和聊天保存在当前用户配置目录，升级应用时会保留。`settings.get` 返回当前实例的路径和配置，以它为准。

已注册的 Widget 工具可按名称直接调用，并返回最终结果。查找陌生 Widget 时，可用 `widgets.list`（`activeOnly:true`）查看列表，或用 `widgets.docs` 读取用法。`directTools` 列出当前会话可用的独立工具。使用通用接口 `widgets.call` 时，收到 `completed` 或 `failed` 就读取回复中的 `result` 和 `updates`。收到 `accepted` 时，用 `requestId` 调用 `widgets.result`。Widget 可以主动推送消息，`widgets.messages` 提供可按游标查询的历史记录。

用户附带 `terminal-ID-...` 终端时，读取 Widget `terminal` 的文档并操作已有终端；终端 ID 作为方法参数传入，插件包 ID 是 `terminal`。Agent 输入的命令和输出会出现在用户的同一个终端界面。

- [全局智能体、super_agent 与消息队列](global-agents.md)

## Windows 上运行 Python 项目命令

优先使用项目已有虚拟环境的 Python 路径；项目没有指定解释器且已安装 Windows Python Launcher 时，可用 `py -3`，例如 `py -3 -m unittest discover -s tests -v`。裸 `python` 可能命中 Microsoft Store 的应用执行别名并提示 “Python was not found”，此时改用 `py -3` 或虚拟环境路径即可。可用 `py -3 -c "import sys; print(sys.executable)"` 查看启动器实际选择的解释器。项目命令使用项目自己的 Python 环境，与 Umeko 自带的 Python 运行时分开。
