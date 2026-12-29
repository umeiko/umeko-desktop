"""Generate the on-demand operation reference from the shared desktop allowlist."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


SYSTEM_SNAPSHOT = """\
### `system.get`

用 `{"operation":"system.get","arguments":{}}` 在会话中单独查询本机 Umeko。远程工作区也返回本机数据。这个操作需要会话回复通道，不能放在批量操作、侧聊或 Widget 调用中。需要会话标题时另查 `sessions.get`。

| 返回字段 | 含义 |
| --- | --- |
| `ok`、`operation`、`error` | 成功标志、操作名和失败说明。失败时保留已经采到的字段。 |
| `umekoVersion`、`piVersion`、`osVersion` | Umeko、Pi 和操作系统版本。 |
| `umekoUptimeMs`、`osUptimeMs` | 从 Umeko 主进程启动、从系统开机起经过的毫秒。系统无法读取时为 `null`。 |
| `instances` | `piProcesses`、`globalAgents`、`commandHosts`、`terminalHosts`、`widgetHosts`、`scheduledTaskHosts`、`mcpServers`、`backgroundCommands`、`commandProcesses`、`otherChildProcesses`。计数按进程角色互斥。后台命令按命令宿主下的命令根进程计数，其后代归 `commandProcesses`。 |
| `processes[]` | 每行包含 `pid`、`executableName`（文件名）、`role`、`workingSetBytes`（驻留物理内存）、`privateBytes`（Windows 私有提交内存，其他系统为 `null`）、`cpuPercentOfMachine`（整机 CPU 百分比 0–100）、`cpuTimeMs`（进程累计 CPU 毫秒）。 |
| Pi 进程附加字段 | `sessionId`、`sessionKind`、`busy`、`subagentsByStatus`（`running`、`queued`、`completed`、`error`、`stopped`）、`subagentsLoadedByStatus`（实际在内存中的五类计数）、`subagentsLoadedInMemory`（其中已结束的总数）、`subagentsMemoryQueryUnavailable`（查询不可用标志）。Pi 两秒内没有回复时，两个内存计数字段均为 `null`。 |
| `memory` | `sampledAtUnixMs`（采样时间）、`machineTotalBytes`、`machineAvailableBytes`、`machineUsedPercent`、`umekoWorkingSetBytes`、`umekoPrivateBytes`（仅 Windows）。进程工作集相加时，共享页面可被多次计入。 |
| `cpu` | 一秒采样的 `windowStartUnixMs`、`windowEndUnixMs` 和 `logicalCores`。例如 8 个逻辑核心上跑满一个核心约为 12.5%。 |
| `storage` | `measuredAtUnixMs`（遍历开始时间）、`totalBytes`、`fileCount`、`diskFreeBytes`（无法获取时为 `null`）、`cacheHit`、`skippedEntries`、`complete`、`limitReached`（`time`、`entryCount` 或 `null`）。 |
| `storage.categories` | `conversationRecords`、`diagnostics`、`logs`、`backgroundJobLogs`、`runtimeCaches`、`pluginsAndExtensions`、`temporary`、`other`，每项含 `bytes` 和 `files`，合计为数据目录总量。 |
| `storage.outsideDataDirectory` | `piAgent`、`backgroundJobLogs`、`temporary` 各自的 `bytes`、`files`。路径通过类别表示，另计于数据目录总量之外。 |

存储按文件逻辑大小计数，跳过符号链接和目录联接，每条硬链接路径各计一次。遍历达到 20 秒或 200,000 个目录项时返回已累计的值。完成的遍历结果缓存 60 秒，每次调用重新查询磁盘剩余空间。整个采集程序在 30 秒后结束，返回已经采好的字段和错误。

### `system.changelog`

用 `{"operation":"system.changelog","arguments":{}}` 离线查询当前 Umeko 版本号、Pi 内核版本、构建信息与随包附带的本地更新日志（`docs/releases/v*.md`），便于自查功能变更与排查问题。远程工作区也返回本机 Umeko 的版本和更新日志。

| 参数 / 返回字段 | 含义 |
| --- | --- |
| `version`（参数，默认 `""`） | 可选，指定查询某个版本的更新日志，支持 `"0.9.14"` 或 `"v0.9.14"`。 |
| `limit`（参数，默认 `5`，范围 `1–20`） | 最多返回最近多少个版本的更新日志（按语义版本号倒序）。 |
| `includeNotes`（参数，默认 `true`） | 为 `false` 时仅返回版本列表和标题，不含正文。 |
| `maxChars`（参数，默认 `12000`，范围 `500–32000`） | 限制 `requested`、`current` 与 `releases` 共享的总更新日志正文字符预算（按 `requested` → `current` → `releases` 顺序分配），超出时截断并标记 `truncated: true`。 |
| `umekoVersion`、`kernelVersion`、`platform`、`packaged`、`build` | 当前 Umeko 版本、Pi 内核版本、运行平台、是否为打包版，以及本地 `build-info.json` 中的公开构建元数据（不可用时为空对象）。 |
| `availableVersions` | 本地内置的全部版本号列表（按语义版本号从新到旧排列）。 |
| `current` | 当前运行版本的更新日志对象，含 `found`、`version`、`title`、`notes`、`truncated`。 |
| `requested` | 传入 `version` 时的定向查询结果；存在时含 `found: true` 与日志内容，不存在或格式无效时返回 `found: false` 与 `error`。未传时为 `null`。 |
| `releases` | 最近 `limit` 个版本的更新日志列表，每项含 `version`、`title`、`notes`、`truncated`，与 `requested`、`current` 共享 `maxChars` 总字符预算。 |
"""


def generate():
    operations = json.loads((ROOT/'runtime/umeko-operations.json').read_text(encoding='utf-8'))['operations']
    lines = ['# 操作与参数参考', '', '本页由 `umeko-operations.json` 生成。语义、示例和状态处理见相应分类文档。', '',
             '动态查询可用 `operations.list`，按 prefix 筛选。参数传在 arguments 中，JSON 类型直接传对象/数组。', '',
             '`pi.run` 的 `arguments.command` 可传 Pi 管理命令、斜杠命令或 `!<Bash 命令>`。`!` 后的命令使用当前会话的 Bash 工具，沿用工具审批、工作区和 Windows 沙箱设置。', '',
             '只读及组合操作：`hooks.list`、`hooks.lastRuns`、`hooks.test`、`help`、`operations.list`、`batch`、`settings.get`、`providers.list`、`models.list`、`characters.list`、`characters.get`、`characters.config`、`plugins.list`、`plugins.getConfig`、`themes.list`、`themes.prompt`、`themes.catalog`、`themes.repos`、`projects.list`、`sessions.list`、`sessions.get`、`mcp.get`、`status.get`、`jobs.get`、`system.get`、`system.changelog`。', '',
             '会话专用：`models.select(provider, model, sessionId?)`、`sessions.reasoning(value, sessionId?)`。缺省关联调用会话。', '',
             '| operation | arguments（类型；=默认值） | 等待空闲范围 | 启动后台工作 |',
             '| --- | --- | --- | --- |']
    for name, spec in operations.items():
        args = []
        for field in spec['args']:
            default = '=' + json.dumps(field[2], ensure_ascii=False) if len(field) > 2 else ''
            args.append(f'`{field[0]}: {field[1]}{default}`')
        label = f'`{name}`' + ('（仅 ' + ', '.join(spec['editions']) + '）' if spec.get('editions') else '')
        if name == 'extensions.install':
            label += '（仅限已确认的 Widget 宿主调用）'
        background = 'ZIP' if name == 'themes.import' else '是' if spec.get('async') else '否'
        lines.append('| ' + ' | '.join((label, ', '.join(args) or '无', spec.get('idle', '无'), background)) + ' |')
    lines.extend(['', '等待空闲范围 `target` 表示指定的 `sessionId`，省略时使用调用会话。',
                  '', 'Python 插件会话可用 `pluginSessions.setModel` 同时设置模型路由和思考强度，也可只更新思考强度：',
                  '', '```json',
                  '{"operation":"pluginSessions.setModel","arguments":{"plugin":"session-task-service","profile":"tasks","reasoningEffort":"medium"}}',
                  '```', '', operations['pluginSessions.setModel']['description'],
                  '', '`inherit` 是清除档位的操作值，保存后配置中移除 `reasoningEffort` 字段。其他值可填写 `off`、`none`、`minimal`、`low`、`medium`、`high`、`xhigh`、`max`、`ultra` 或模型直接支持的自定义档位。省略模型时保留模型，新模型省略供应商时使用实际路由。',
                  '', '```json',
                  '{"operation":"pluginSessions.setModel","arguments":{"plugin":"session-task-service","profile":"tasks","reasoningEffort":"inherit"}}',
                  '```',
                  '', '插件会话优先使用 `pluginSessionProfiles.<plugin>.<profile>.reasoningEffort`，未配置时继承 `ui.reasoningEffort`，两者均未配置时使用 `off`。宿主在新会话或下一次输入时按模型支持的档位对齐，保存的配置值继续保留。详见 [Widget 插件](widget-plugins.md)。',
                  '', '`agent.defaultReasoning` 设置新桌面会话的默认档位；`sessions.reasoning` 设置当前或指定会话的档位。`agent.save` 的 `config` 支持 `autoCompaction`、`maxContextImages` 等局部设置。全局工具权限沿用用户界面确认。完整设置、参数范围与生效时机见 [设置说明](settings.md)。',
                  '', 'Widget 只读查询：`widgets.list`、`widgets.status`、`widgets.docs`、`widgets.messages`、`widgets.result`、`widgets.resource`。自定义 Widget 实时开发与导出使用 `widgets.hotReload`、`widgets.reload`、`widgets.export`、`widgets.scaffold`。',
                  '', '`widgets.call`：' + operations['widgets.call']['description'],
                  '', '`widgets.result`：' + operations['widgets.result']['description'],
                  '', '`generation.get` 查询多模态选择、账号模型目录、工具开关和语音输入状态。用 `generation.configure` 保存局部设置。详见 [多模态和语音转写](generation-providers.md)。',
                  '', '`wallpaper.*` 管理聊天背景。`themes.import` 导入 ZIP 时会同时应用配色与背景图片。详见 [主题和聊天背景](themes.md)。',
                  '', '`localCapabilities.*` 管理当前设备的版本化引擎和权重。详见 [本地能力管理](local-capabilities.md)。',
                  '', '`plugins.*` 管理 Provider 插件。`widgets.*` 管理桌面 Widget。`help` 的 `arguments.topic` 可为 `plugins`、`provider`、`generation`、`speech`、`settings`、`themes`、`widget`、`agents` 、`command_rules`、`hooks` 、`local-capabilities`、`computer-use` 或 `database`。'])
    lines.extend(['', SYSTEM_SNAPSHOT.rstrip()])
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    target = ROOT / 'runtime/umeko-docs/operations.md'
    expected = generate()
    if '--check' in sys.argv[1:]:
        current = target.read_text(encoding='utf-8') if target.is_file() else ''
        if current != expected:
            sys.stderr.write('runtime/umeko-docs/operations.md is out of date; run scripts/build-umeko-docs.py\n')
            raise SystemExit(1)
    else:
        target.write_text(expected, encoding='utf-8', newline='\n')
