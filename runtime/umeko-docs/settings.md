# Umeko Desktop、外观与运行设置

Agent 可以用 `{"operation":"help","arguments":{"topic":"settings"}}` 读取本页。先用 `settings.get` 读取当前状态，再通过下面的操作修改。图像生成、语音生成、视频生成、语音转写和麦克风输入详见 [多模态和语音转写](generation-providers.md)。

外观通过专用操作即时刷新：

- `appearance.language`：`language` 为 `zh` 或 `en`。首次启动按系统语言选择。
- `appearance.fontScale`：`scale` 为 0.3–2，字体和图标一起缩放。
- 可以用 `appearance.fonts` 查询字体，再用 `appearance.fontFamily` 的 `family` 切换。先用 `operations.list` 判断当前版本是否提供此项。
- `appearance.sidebar`：`width` 为 200–480，`collapsed` 为布尔值。
- `appearance.lineSpacing`：`spacing` 为 `compact`、`standard` 或 `relaxed`，立即调整聊天正文、列表和思考内容的行距。
- `themes.select` 选择内置或自定义主题。用 `wallpaper.get`、`wallpaper.set` 和 `wallpaper.reset` 管理聊天背景。[主题与背景指引](themes.md)
- `sessions.reasoning`：`value` 为 `off` 或目标模型实际支持的思考强度；`sessionId` 可指定会话，省略时使用当前调用会话。
- `agent.defaultReasoning`：`value` 设置新桌面会话的默认思考强度，已有会话继续使用各自设置。模型映射中的自动思考能力设置仍通过 `models.mappings` 配置。

## 桌面设置与对应入口

在设置顶部按功能名搜索。任务完成提示音在「常规」，CLI 和资产库在「本地能力与环境」，工具与审批在「权限与工具」，Pi 运行选项在「内核与高级」。

用 `settings.get` 读取 `config.desktop`，用 `desktop.configure` 的 `arguments.config` 局部更新。布尔开关传 JSON 的 `true` 或 `false`。

| 字段 | 默认值 | 作用 |
| --- | --- | --- |
| `coworkEnabled` | `true` | 在侧栏显示 Cowork，按角色管理不同目录的任务。已有的关闭设置会保留。 |
| `remoteWorkspaceEnabled` | `true` | 显示远程工作区设置、启用远程工具，并在桌面端启动后后台下载远程引擎。保留用户已关闭的设置。连接和网络配置见 [远程环境](remote-environments.md)。 |
| `subagentConcurrency` | `null` | 限制本机同时运行的子智能体数量。传正整数或 `null`（不限）。超额的新任务排队。 |
| `backgroundJobLogRetentionHours` | `24` | 后台命令日志保留时长，传 `1` 或 `24` 小时。 |
| `chatWidthHints` | `true` | 显示聊天区域两侧的展开和收起提示。 |
| `composerSuggestions` | `true` | 输入框空白且已有聊天内容时，用当前模型生成一条灰色后续提问。Tab 填入继续编辑，回车直接发送。 |
| `autoTitleEnabled` | `true` | 新会话发送有效文本消息后，使用当前模型自动生成简洁标题；关闭后保留首条消息前缀。独立于 `composerSuggestions`。 |
| `runningInputDelivery` | `"afterTask"` | 任务运行中按回车或点击发送按钮发出的消息何时送达：`"afterTools"` 在当前这轮工具调用全部完成后、下一次请求模型前插入，任务不停；`"sendNow"` 停止当前输出立即发送；`"afterTask"` 等整个任务完成后发送。对之后发出的消息生效，已排队的消息保持原方式。Ctrl+S 和排队行的「引导」始终立即发送。侧边聊天只区分立即发送和排队。 |
| `autoOpenSubmissions` | `true` | 提交网页或文档后自动打开预览。关闭后可点击聊天中的提交项打开。 |
| `autoResumeInterruptedTasks` | `true` | 重新打开 Umeko 后自动恢复并续接因关闭、崩溃或更新重启而中断的任务。等待工具确认的任务仅打开原会话，不会自动批准。 |
| `webDisplay` | `"embedded"` | 网页和本地 HTML 在内置预览打开，或传 `"external"` 使用系统浏览器。以外部模式启动后切回内置预览时，重启应用生效。 |
| `powerShellEnabled` | `true` | Windows 上提供 PowerShell 工具。修改后重新加载 Pi 工具。 |
| `preferGitBash` | `false` | Windows 普通 Bash 默认自动查找 Git Bash。开启后仅允许 Git for Windows，并优先使用下方指定的路径。 |
| `gitBashPath` | `""` | 开启上述选项后生效。填写 Git for Windows 的 `bash.exe` 完整路径，留空自动查找。 |

输入框的 ↑ / ↓ 可回填当前聊天已发送的消息，并回到开始浏览前的草稿。

Windows 上 Umeko 在界面线程渲染 Qt Quick 窗口（`QSG_RENDER_LOOP=basic`）。排查图形问题时，可在启动 Umeko 前设置环境变量 `QSG_RENDER_LOOP=threaded` 换回 Qt 的渲染线程。Cowork 的网页代理与额外 CA 在「Cowork 网络设置」配置。Windows 的「检查 Git Bash」在「命令行工具」中。「配置 CLI 到 PATH」在页面底部，用于安装包中的 CLI，详见 [Umeko CLI 与 ACP](cli-acp.md)。

“设置 → 常规”提供“开机启动 Umeko”，“设置 → API 代理服务”提供“开机启动 API 代理”，默认均关闭。用户打开后登记当前用户的登录启动项，无需管理员权限。页面从系统注册读取开关状态；重新打开页面或启动新版本时，已启用的注册会更新为当前打包程序路径。源码运行时这两个开关不可用，并显示原因。

Windows 使用当前用户的 Run 项，macOS 使用 `~/Library/LaunchAgents`，Linux 使用 `$XDG_CONFIG_HOME/autostart`（未指定时为 `~/.config/autostart`）。两个开关共用一个登录启动项；关闭一个只撤销对应功能，两个都关闭才删除注册。登录启动时应用停留在托盘中，不显示主窗口；系统不支持托盘时最小化到任务栏；可从托盘打开或退出。手动启动总会打开应用，能取得实例锁时留下运行标记。登录启动发现同一数据目录已有运行标记时静默退出，已有实例的代理状态保持不变；进程退出遗留的锁会被忽略。如果用户在系统的启动项管理中禁用了 Umeko，需要在系统设置中重新启用。

Agent 可通过 `desktop.startup {"umeko":true,"proxy":false}` 设置这两个开关；`desktop.configure` 继续管理网页和聊天展示。开关只影响下次登录，当前代理的运行状态保持原样。页面显示系统启动项中的实际设置。

```json
{"operation":"desktop.configure","arguments":{"config":{"composerSuggestions":false,"subagentConcurrency":3}}}
```

### 本地能力管理

在同一设置页选择资产目录，按能力包下载和校验 Cowork 及本地供应商所需的引擎、权重。Agent 可用 `localCapabilities.*` 操作。详见 [本地能力管理](local-capabilities.md)。

### 任务完成提示音

“设置 → 常规”中的任务完成提示音是全局偏好。用 `umeko_desktop` 的 `settings.get` 读取 `config.desktop`，再用 `desktop.configure` 更新需要改动的字段。

| 字段 | 默认值 | 可用值 |
| --- | --- | --- |
| `taskCompletionSoundEnabled` | `false` | `true` 开启，`false` 关闭。 |
| `taskCompletionSound` | `"beep"` | `beep` 滴滴、`chime` 叮咚、`bell` 叮～、`smile` 笑容、`custom` 自定义。 |

```json
{"operation":"desktop.configure","arguments":{"config":{"taskCompletionSoundEnabled":true,"taskCompletionSound":"bell"}}}
```

更换自定义提示音时，将 Umeko 所在设备上的 WAV 或 MP3 绝对路径传给 `desktop.importCompletionSound`。音频需要可播放且时长不超过 10 秒。调用返回 `jobId`，用 `jobs.get` 的 `arguments.id` 查询。作业 `done` 后，Umeko 已保存本机副本并选中 `custom`。原有的启用开关保持原值，要开启时单独设置 `taskCompletionSoundEnabled`。作业 `failed` 时返回原因并保留原来的音频。若要在内置音效和已导入的自定义音效之间切换，用 `desktop.configure` 修改 `taskCompletionSound`。

```json
{"operation":"desktop.importCompletionSound","arguments":{"path":"C:/Users/me/Sounds/task-complete.wav"}}
```

### 桌面小宠物说话

对应“设置 → 桌宠与陪伴”。用 `widgets.call` 调用 `desktop-pet` 的 `status` 查看当前 `config`，调用 `configure` 局部更新。用返回的 `requestId` 通过 `widgets.result` 确认完成。

| 字段 | 默认值 | 可用值 |
| --- | --- | --- |
| `speechSoundEnabled` | `true` | 开启后，桌宠回复会逐字出现，伴随音效和轻跳。鼠标互动、菜单和彩蛋消息保持安静。 |
| `speechEngine` | `"bibibobo"` | 叽叽喳喳、`umeko`（跟随当前已启用的本地合成引擎和音色），或已信任的语音插件 ID。用 `status.speechEngines` 查询插件。导入 ZIP 需在桌面伴侣设置中完成。 |
| `speechLanguage` | `""` | 仅桌宠使用 Haidass Qwen3-TTS 时生效。空值沿用供应商语言，`auto` 自动检测，中文用 `chinese`，其他可选值见桌宠 configure 枚举。 |
| `speechInstruct` | `""` | 桌宠 Qwen3-TTS 的语气提示，最多 200 字，留空不传。八奈见等 0.6B 音色不保证遵循提示。 |
| `speechVoice` | `"fish"` | `fish` 轻快、`lumo` 正常。 |
| `speechPitch` | `0` | 音高，整数 −12 到 +12，单位为半音。 |
| `speechIntervalMs` | `95` | 说话间隔，整数 50 到 140 毫秒。数值越大越慢。 |

```json
{"operation":"widgets.call","arguments":{"id":"desktop-pet","method":"configure","arguments":{"speechSoundEnabled":true,"speechVoice":"fish","speechPitch":0,"speechIntervalMs":95}}}
```

完整 Widget 接口可通过 `widgets.docs` 查询，传入 `{"id":"desktop-pet"}`。

## Agent 内核运行设置

运行设置用 `agent.save` 的 `config` **局部对象**，未提及字段保留。例如：

```json
{"operation":"agent.save","arguments":{"config":{"maxTokens":16384,"autoCompaction":true}}}
```

可配置字段：`maxTokens`（256–32768，本次回答上限）、`instructions`（最多 16000 字符的自定义指令）、`autoCompaction`（布尔）、`agentDir`（Pi 用户资源目录）、`skillPaths`、`extensionPaths`（额外路径数组）和 `maxContextImages`（正整数，默认 3）。路径使用本机路径，建议绝对路径。资源和上下文配置保存后重载相关 Pi 会话，忙碌会话在任务结束后应用。全局工具权限 `toolPermissionMode` 继续由用户在界面选择，保存后通过已有进程通道热更新。原始聊天文件保持完整；长历史在界面上的分区显示与模型上下文各自独立。

`agent.recovery` 的 `enabled` 打开/关闭恢复模式；恢复模式禁用用户扩展和资源，仍保留 Umeko 内置工具。`agent.refresh` 重新扫描并应用资源。`agent.restoreFactory` 先备份，再恢复内核；只有用户要求恢复时才调用。

npm 网络配置属于 `network.npm`，`config` 字段以 `status.get` 返回的 npm 配置为依据，字段是 `npmRegistry`、`npmUserconfig`、`npmCafile`。可局部修改，未提供的字段保留，空字符串清除该覆盖。`network.testNpm` 测试连接，结果在 `status.get` 的 npmStatus。遇到企业证书问题时，使用系统信任或明确的 CA 文件（`npmCafile`），保持证书验证开启。

`agent.maxContextImages` 可通过 `agent.save` 设置。每次请求合计用户附件和工具结果中的图片；超出上限时按两张一批移除最旧图片（上限为 1 时逐张移除），因此默认保留最新 2–3 张。原始会话、聊天展示和模型之前的文字回复保持原样；移除位置的短提示提供已有附件/读取路径，原文件缺失时保存到会话文件旁的专属 `.images` 目录，可用 `read` 再看。

Umeko 还提供以下设置操作。先用 `operations.list` 查询当前应用提供的清单：

| 操作 | 参数与应用方式 |
| --- | --- |
| `sessions.cache` | `size` 为 0–2147483647 的整数，立即保存并调整空闲会话缓存。默认 3；设为 0 时仍保留当前空闲会话，运行中和等待审批的会话继续保留。 |
| `network.requestHeaders` | `headers` 是由 `id`、`name`、`value`、`enabled` 组成的数组，最多 32 项。保存后用于后续内置模型请求。`{{apiKey}}` 在发送时替换为当前供应商密钥。插件管理自己的请求头。 |
| `documents.previewMode` | `fileType` 为 `markdown` 或 `html`，`mode` 为 `source` 或 `rendered`，保存该类文档的预览偏好并应用到预览。 |

预览版安装、更新、正式版与预览版切换，以及通道重启继续由用户在“关于”页面确认。用户可以在页面查看运行前提、下载和重启的具体影响。

更改模型连接和选择参阅 providers.md，更改 API 代理参阅 server-updates.md，MCP/扩展配置参阅 extensions.md。任务排队结果见 control.md。
# Windows 命令沙箱

用 `umeko_desktop` 的 `settings.windowsSandbox` 读取隔离级别和联网状态。用 `settings.setWindowsSandbox` 提供 `enabled` 和 `allowNetwork` 两个布尔值。沙箱默认关闭。降低当前保护时，桌面会请用户确认。

要启用网络封锁，在 Agent 设置中点击「安装管理员级隔离」，并完成 Windows 的权限提示。标准用户隔离会限制写入位置，并在私有桌面运行命令。未完成管理员安装时，要求断网的命令仍在文件隔离下运行，工具结果会说明网络封锁尚未生效。管理员模式启用断网时，Windows 会阻止命令访问外部网络和本机 IPv4、IPv6 回环地址。设置应用于之后启动的命令。

沙箱开启后，用 `bash`、`powershell` 或 `background_job` 执行命令。首次执行沙箱 Bash 时，Umeko 下载并校验兼容组件，随后复用本机缓存。沙箱 PowerShell 和内置搜索可独立运行。Agent 可以继续读取共享终端的内容。共享终端里的交互输入由用户操作。

Windows 上，在「设置 → 内核与高级 → 命令行工具」管理 PowerShell 和普通 Bash。未指定 Shell 时，Umeko 会从 PATH 中的 Git 目录、Git for Windows 注册表和常见安装目录查找 Git Bash，无需把 `Git\bin` 加入 PATH。自动选择会跳过 WSL 启动器。若自动查找失败，可开启「仅使用 Git for Windows 提供的 Bash」，填写完整路径（例如 `D:\Git\bin\bash.exe`），点击「检查 Git Bash」后保存。Windows 沙箱仍使用独立的 Git Bash 组件。
