# Pi 扩展、Skills、MCP

通过 `umeko_desktop` 的 `pi.run` 操作管理当前会话的内嵌 Pi。命令传给 `arguments.command`，可用 `arguments.scope` 指定 `project` 或 `global`。添加供应商见 [供应商文档](providers.md)。

`status.get` 查看当前扩展列表、后台管理状态和 npm 配置。`extensions.scan` 重新扫描，`extensions.enable` 传扫描结果的 `id` 和 `enabled`。`extensions.refresh` 在当前任务结束后应用变更并重载。Agent 安装包使用 `pi.run`，例如 `{"operation":"pi.run","arguments":{"command":"pi install npm:package","scope":"project"}}`。`extensions.install` 只接受 Widget 宿主确认后的调用。

所有列出的扩展（包括 Umeko 内置扩展）都可调整启用范围。`extensions.activation` 传 `id` 和 `mode`：`global` 为全局启用，`session` 仅在当前聊天启用，`disabled` 仅在当前聊天停用。聊天覆盖不会改写 Pi 的全局或项目设置；内置扩展也会遵守原生 `extensions` 过滤规则。Pi 原生文件与命令工具的可见性可在插件管理中逐项调整。

Pi 插件管理页面提供标准 Pi、极简、默认和自定义四种会话预设。默认保留当前已配置的能力；标准 Pi 仅保留 8 个原生工具，极简保留 read/bash/edit/write，自定义可逐插件和逐工具开关。切换预设保留上次自定义配置，不更改其他会话或磁盘上的 Pi 设置。

Skills 通过 `agent.save` 的 `config.skillPaths` 配置额外路径。Pi 自身资源和包仍沿用 Pi 的 settings。`pi.run` 支持 `pi install`、`pi remove`、`pi list`、`/reload`、`/compact`、`/session`、`/name` 和已加载扩展注册的命令。`arguments.command` 以 `!` 开头时，后面的内容交给当前会话的 Bash 工具，沿用工具审批、工作区和 Windows 沙箱设置。例如 `{"operation":"pi.run","arguments":{"command":"!pwd"}}`。`/help` 可查看可用命令。

## 创建和管理 Skill 目录

Skill 是包含 `SKILL.md` 的文件夹，资源和脚本可一起放在该文件夹中。创建、编辑、复制、重命名或删除时，使用已有的文件工具处理整个目录即可，不需要额外的 Skill 创建或管理工具。默认自动发现，用户可在 Skill Widget 的复选框中为当前会话启用或禁用单项；保持用户禁用的设置。

- 当前工作区：`<当前工作目录>/.pi/skills/<skill-name>/SKILL.md`。工作目录以发起调用的聊天为准。
- 全局：`<当前 Pi agentDir>/skills/<skill-name>/SKILL.md`。先用 `settings.get` 读取 `config.agent.agentDir`；配置为空时使用 `~/.pi/agent/skills`。Umeko 可以配置独立的 Pi 目录，因此以这里读到的路径为准。

`SKILL.md` 使用 UTF-8 Markdown 和 YAML frontmatter，例如：

```markdown
---
name: notes-helper
description: 整理笔记并保留原始资料的出处。
---

# 笔记整理

先阅读用户指定的资料，再按主题整理。
```

沿用 Pi 的原生格式与目录发现机制。名称和简介用于发现，正文在使用时才读取。完成目录修改后，通过 `pi.run` 执行 `/reload` 刷新资源，再用任务回执和发现结果确认。放在标准目录中的 Skill 会被自动发现，无需修改配置文件。

## MCP

在桌面聊天界面右下角打开 Widget 菜单，选择「插件管理 → Pi 能力 → 添加 MCP」。选择全局或当前项目，可先测试连接，再添加服务器。

`mcp.get` 的 `scope` 是 `global` 或 `project`，返回本实例文件路径和脱敏配置。`mcp.add` 的 `text` 接受 UI 支持的 `pi mcp add ...` 命令或具名 `mcpServers` JSON 字符串；`project` 为范围。也可 `mcp.save`，传 `scope` 和完整 `config` 对象。保存会替换整个配置：先读取，保留其他服务器。读取结果中的认证字段是脱敏占位值，不要把占位值写回，以免覆盖真实认证配置。

`mcp.reconnect` 传 `name` 重新连接。需要登录或登出等原生 MCP 命令时用 `pi.run`。异步结果在 `status.get` 和配置查询中确认。项目范围需要当前聊天有工作目录。

Umeko 的 [Provider 插件](provider-plugins.md)和 [Widget 插件](widget-plugins.md)与这些 Pi 扩展分开管理。Provider 接入模型，Widget 扩展桌面面板与当前聊天。主题与 Pi 终端配色不同，见 themes.md。

## 后台命令

长时间运行命令时使用内置 `background_job` 工具：启动后获得任务ID，之后可以查询状态、增量读取独立输出、限时等待，或只停止该任务的进程树。普通 bash 会拒绝按程序名称或批量结束进程的命令，可以按单个具体 PID 结束进程。详见 [background-jobs.md](background-jobs.md)。

## 子 Agent

互不依赖、范围清楚的任务可以交给内置 `subagent` 工具。使用其他模型时，先查看 [委派子代理](delegate-subagents.md) 中当前实例的完整调用名称。主 Agent 负责汇总结果并给出最终答复。
