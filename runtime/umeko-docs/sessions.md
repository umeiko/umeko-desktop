# 项目与聊天会话

`projects.list` 查询项目 ID；`sessions.list` 查询会话元数据，可传 `offset`、`limit`（1–200）和 `workspace` 过滤。列表只返回元数据，不含聊天正文。`sessions.get` 按 `id` 读单项，省略 id 读取发起工具调用的会话。

从终端或 ACP 编辑器继续桌面 Pi 会话，见 [Umeko CLI 与 ACP](cli-acp.md)。

## 跨会话提问和获取回复

通过 `umeko_desktop` 向另一个已有的普通桌面 Pi 会话提问。先用 `sessions.list` 按标题、项目和 ID 确认目标。目标会话使用自己的上下文、模型、工具和审批设置，收到的问题会显示发起会话的名称。发送不会切换窗口或带走任何会话的草稿和附件。涉及全局智能体的对话请直接使用 [`super_agent`](global-agents.md)，结果自动送达。

```json
{"operation":"sessions.status","arguments":{"id":"目标会话ID"}}
{"operation":"sessions.send","arguments":{"id":"目标会话ID","text":"请核对项目里的测试结果并总结失败项。"}}
{"operation":"sessions.status","arguments":{"requestId":"发送时返回的请求ID"}}
{"operation":"sessions.result","arguments":{"requestId":"同一请求ID","waitSeconds":30}}
```

- 每次发送 1–8000 个字符，目标忙时排队。状态包括 `queued`、`starting`、`running` 和 `waiting_approval`。等待审批时请让用户在目标会话确认。
- `sessions.result` 可等待 0–60 秒，默认立即查询。若 `done` 为 false，用同一请求 ID 继续等待，避免重复发送。成功时 `status` 为 `completed`，`result` 是最终回复。遇到 `failed`、`cancelled` 或 `interrupted`，说明执行未完成。
- 仅发起会话能查询该请求。当前应用进程最多保留 128 条请求，重启后请查看目标会话历史。已归档、只读、终端托管和插件专用会话不接收此类请求。

项目操作：

- `projects.add`：`paths` 为目录路径数组，添加并打开项目。
- `projects.open`：按 `id` 切换项目。
- `projects.rename`：`id`、`title`。
- `projects.archive`：`id`、`archived`（默认 true），false 恢复。
- `projects.remove`：按 `id` 从项目列表移除，磁盘上的工作目录保留。
- `projects.fold`：按 `id` 切换列表折叠。
- `workspace.set`：按 `path` 打开工作目录。
- `items.pin`：`kind` 为 `project` 或 `session`，`id` 为对应 ID，切换置顶。

会话操作：

```json
{"operation":"sessions.rename","arguments":{"id":"会话ID","title":"新标题"}}
{"operation":"sessions.fork","arguments":{"id":"会话ID"}}
{"operation":"sessions.archive","arguments":{"id":"会话ID","archived":true}}
{"operation":"sessions.export","arguments":{"id":"会话ID","path":"C:/work/chat-backup.jsonl"}}
```

`sessions.open` 按 `id` 打开；`sessions.new` 创建当前项目的新草稿，首次发送后才生成持久化会话 ID。分支使用原生 Pi 历史树，标题前缀为 `(Fork1)` 等，操作后台进行；查询列表确认新 ID。归档会保留聊天；`sessions.delete` 会移除该会话及其 Umeko 管理的原始聊天文件。删除前按 ID 核对目标，确认是用户明确要删除的会话，必要时先导出备份。

正在使用的会话的删除、分支等操作可能排队，本轮结束后执行；重命名（`sessions.rename`）在运行中也可安全执行并持久化。工具报告 accepted/queued 时，告诉用户操作已排队，结束后再确认结果。工具调用始终归属发起它的会话，与用户当前查看的聊天无关。全量正文在返回的 `file` 路径，需要时分段读取超长 JSONL。
