# 事件钩子

用户希望按事件执行本地命令时，先用 `umeko_desktop` 的 `hooks.list` 查看来源和状态，按 [hooks.schema.json](hooks.schema.json) 起草。限制命令前缀请用 [command_rules.add](command-rules.md)，例如禁止 git push。

## 起草和审核

```json
{"operation":"hooks.test","arguments":{"source":"workspace","config":{"id":"format-python","event":"PostToolUse","tool":"^(edit|write)$","path":"\\.py$","type":"command","command":"python -c 'import json, subprocess, sys; e=json.load(sys.stdin); e[\"isError\"] or subprocess.run([\"ruff\",\"format\",\"--\",e[\"input\"][\"path\"]], stdout=sys.stderr, check=True)'"}}}
```

- `hooks.test` 干跑只校验，成功后用同样参数调用 `hooks.add` 暂存。修改用 `hooks.update`，另传原 `id` 和同一 ID 的完整配置。不要直接改底层文件，不能代替用户批准。明确告知用户在设置的「事件钩子」中检查来源、匹配条件、工作区、命令和脚本，再手动启用。
- 单独调用每个操作，不可放入 batch。`hooks.lastRuns` 查看本次启动后的最近结果。`hooks.toggle` 传 `source`、`id`、`enabled:false` 请求用户确认停用，`hooks.remove` 传 `source`、`id` 请求删除。修改或删除前先停用该条目，用户级条目需在所有已批准的工作区停用。执行异常时可在设置中全部禁用。
- 用户数据目录的 `hooks.json` 对应 `user`，当前项目的 `.umeko/hooks.json` 对应 `workspace`。Widget 和 Pi 扩展可在自己的 `hooks/hooks.json` 声明钩子。每份文件结构为 `{"version":1,"hooks":[]}`，同一文件内 ID 唯一。所有来源均需在当前工作区获得许可。Widget 仅能只读查询自身的脱敏列表和结果。
- 处理器是本地代码，能访问工作区和进程环境。用 `scripts` 声明所调用的脚本（相对于配置文件目录，不能向上跳转），其内容变化后需重新审核。无法自动跟踪未声明的依赖和外部工具。不要把输入拼进命令或用 eval 执行。Windows 沙箱开启时钩子无法在沙箱外运行。

## 协议

默认只在本地编程和 Cowork 的交互场景运行。默认排除子智能体，显式设 `subagents:true` 才包含同一工作区的子智能体。不用于定时任务、全局智能体、群聊、侧聊、历史回放、远程工作区。

CLI 和 ACP 默认关闭钩子。仅对可信本地项目使用 `umeko chat --enable-hooks`、`umeko session resume <ID> --enable-hooks` 或 `umeko acp --enable-hooks`，也可仅为该次命令设置环境变量 `UMEKO_ENABLE_HOOKS=1`。ACP 开关适用于该进程连接的所有工作区。仅主会话执行当前工作区已逐项批准的用户级和工作区级 `PostToolUse`、`Stop`，不加载 Widget 或扩展的钩子。仍受命令权限、超时和沙箱限制。ACP 会在同一次提问中等待最多一次核验续跑结束后再返回。

命令在工作区执行，`shell` 可选 `bash`（默认）或 Windows `powershell`。stdin 收到一份 JSON，含 `name`、`workspace`、`sessionId`、`subagent`。环境变量 `UMEKO_HOOK_EVENT` 为事件名，`UMEKO_HOOK_DEPTH=1` 阻止递归。可选的 `tool` 与 `path` 都是 Rust 正则表达式，分别匹配工具名与输入中的 path、file_path 或 filePath，需同时满足。

退出码 0 可留空或向 stdout 写单个 JSON 对象，可带字符串 `feedback`。日志请写 stderr。退出码 2 或 `{"block":true}` 请求拦截，退出码 2 的原因取 stderr。其他非零退出、超时、无效或被截断的决策视作失败。提交和工具执行前遇到失败会拦截。

| 事件 | 数据与作用 |
| --- | --- |
| SessionStart | 首次交互时初始化，预热和查看历史不执行。 |
| UserPromptSubmit | 读取 text。可返回 text 替换输入或拦截，feedback 附到输入。 |
| PreToolUse | 读取 toolName、input。可拦截或返回 input 覆盖部分字段。原始调用、钩子命令和改写后的调用均受权限规则约束。 |
| PostToolUse | 另有 isError、文本 content 和可选 structuredContent。反馈追加到工具结果，保留结构化结果，不撤销已执行操作。 |
| Stop | 读取最后回复 text。返回 {"continue":true,"feedback":"测试失败，请检查"} 或退出码 2 请求续跑，每次提交最多续跑一次。 |
| PreCompact | 读取 reason、tokensBefore、可选 customInstructions，可取消压缩或返回 summary 替代自动摘要。 |
| SessionEnd | 收到 reason，尽力运行，不能阻止关闭。 |

默认超时 60 秒，UserPromptSubmit 默认 30 秒，可用 `timeout` 设置 1 至 600 秒。SessionEnd 所有钩子共享 1.5 秒。stdout 和 stderr 各保留 8,000 字节，每个事件反馈最多 2,000 字符。
