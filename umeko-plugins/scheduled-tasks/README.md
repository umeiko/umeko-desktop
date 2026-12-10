# 定时任务 / Scheduled Tasks

「定时任务」Widget **默认开启**，可从右下角的小钟表入口打开，也可在设置中关闭；已保存的关闭选择会保留。新建一条预写消息，选择触发对象和时间。每个会话最多保留 **5 个定时器，包含全部全局定时器和停用项**；删除后释放名额。关闭面板不停止计划，退出 Umeko 后停止调度。

Scheduled Tasks is **enabled by default**. Open it from the clock Widget entry or disable it in settings; an existing explicit opt-out is respected. Each conversation can retain **5 timers, including all global timers and disabled timers**. Deleting a timer frees a slot. Closing the panel keeps timers active; exiting Umeko stops scheduling.

## 触发方式 / Schedule types

- **单次定时 / One time**：指定日期、时间和时区，只触发一次。新建时默认使用当前电脑日期、时间和时区。时区使用 `Asia/Shanghai`、`UTC` 等 IANA 名称。
- **按间隔重复 / Interval**：输入数值，单位为**天、小时、分钟**，均支持小数。实际间隔不能小于 **15 秒**。例如 `0.25 分钟 = 15 秒`、`0.5 小时 = 30 分钟`、`1.5 天 = 36 小时`。
- **每天 / Daily**：基于当前电脑时区，每天在指定时刻（如 `08:00`）触发。
- **每周 / Weekly**：基于当前电脑时区，选择每周的一天或多天（`mon`–`sun`）并在指定时刻触发。
- **每月 / Monthly**：基于当前电脑时区，选择每月几号（`1`–`31`）并在指定时刻触发（如每月 1 号 `08:00`）。当月天数不足所选日期时，在该月最后一天触发。

列表中的下一次触发和运行记录按**系统本地时区**显示；编辑已有计划仍保留原定时的时区，不改变触发时刻。

Next-trigger and run-history timestamps use the **system local time zone**. New calendar timers default to local date, time and zone. Existing schedules retain their configured zone and trigger instant.

周期首次触发在启用后的一个完整间隔之后。重新启用从当时重新计时；编辑保存也重新开始计时。周期按经过的真实时间计算，不随夏令时改变。单次时间落在夏令时缺口时按偏移差向后移动，重复小时只取较早一次。

Intervals start one full period after enabling; enabling again or saving an edit restarts that period. Intervals use elapsed time, independent of daylight saving. A one-time local time in a DST gap moves forward by the offset change; a repeated local hour uses the earlier occurrence.

调度器每秒检查。错过的触发不会集中补发，长时间离线最多保留一小段错过记录，随后跳到下一个未来周期。运行记录中的「已投递」表示目标已收到消息，**不代表 Agent 已完成工作**；结果应在目标会话或 Agent Bus 中查看。投递失败不盲目重发，可检查原因后手动触发。

The scheduler checks once per second. Missed occurrences are not replayed in a burst; long downtime records a bounded missed backlog and resumes with a future occurrence. **Delivered means message receipt, not completed Agent work.** Review the target conversation or Agent Bus for results. Failed deliveries are not blindly resent.

## 触发对象 / Destinations

- **本会话主 Agent / This conversation’s main Agent**：沿用原聊天的模型、上下文和权限，走现有 Widget 消息通道，不发送输入框中的草稿或附件，也不切换前台聊天。
- **已关联全局智能体 / Connected global Agent**：新建时只列出已通过 Agent Bus 与当前会话建立连接的全局智能体，通过现有 `agent_bus.dispatch` 投递。保存后成为带地球图标的**全局定时器**，在所有会话中可见、可管理，并占用每个会话的一个名额。原会话的投递身份和 Agent Bus 权限保持不变，触发时再次检查关联；解除关联或停用服务后会记录真实错误，不自动重建连接。

删除全局智能体会自动停用绑定它的全局定时器，触发对象显示「无」。任务内容、运行历史和名额保留；可重新绑定对象后启用，或删除计时器释放名额。新增全局定时器不能让任何已有会话超过 5 个名额。

Timers targeting a connected global Agent become **global timers**, marked with a globe and manageable from every conversation. They count toward every conversation’s quota. Delivery keeps the original conversation identity and rechecks its existing Agent Bus permissions. Deleting the target pauses its timers and displays **None**, retaining their contents, history and slots. Rebind before enabling, or delete to free slots. A new global timer must fit every existing conversation’s quota.

不用另建会话配置或填写供应商密钥。当前主聊天的定时消息支持 Pi 后端。停用、删除定时器仅阻止后续触发，已经投递的消息不会撤回，既有记录仍保留。删除会话或改变它的工作目录会让原计划的投递失败，避免发到另一个项目。

No separate session profile or provider key is required. Main-chat timer delivery currently supports Pi. Disabling/deleting a timer stops future triggers; submitted messages cannot be retracted and existing history is retained. Removing the original conversation or changing its workspace makes delivery fail rather than redirecting work.

## Agent 自主管理 / Agent API

在启用了定时任务 Widget 的 Pi 会话中，直接调用 `scheduled_task`。调用返回最终结果。新建成功时返回 `task_id`、下次触发时间 `next_at` 以及本地时间标签 `next_label`。倒计时以实际创建时间为起点，最短 15 秒。

Call `scheduled_task` directly from a Pi session with Scheduled Tasks enabled. The result includes the timer ID, its next trigger as a Unix timestamp in seconds, and a label in the local time zone.

### 立即启动一个 5 分钟单次计时 / Start a 5-minute one-shot now

```json
{"action":"create","name":"Wake up in 5 minutes","message":"Resume the current task and report progress.","schedule":{"frequency":"once","delay_value":5,"delay_unit":"minutes"}}
```

倒计时可使用秒、小数天、小时或分钟。到期后，目标会话的用户侧会显示唤醒标记和提示词。Widget 任务列表每秒更新剩余时间。

Countdowns accept seconds and decimal days, hours or minutes. The target conversation shows the wake-up and its prompt. The timer list displays the remaining time.

### 指定时刻 / Schedule at a specific time

- 完整绝对时间可传 `{"frequency":"once","at":"2026-12-05T21:00:00+08:00"}`。
- “明早八点”可传 `{"frequency":"once","day":"tomorrow","local_time":"08:00"}`。调度器使用本机时区，或按 `zone` 指定时区。只给 `local_time` 时选择下一次该时刻。明确指定 `day:"today"` 时，已过的时刻会返回错误。
- 具体日期也可继续使用 `first_date`、`local_time` 和可选的 `zone`。

Provide an ISO 8601 timestamp with an explicit offset in `at`, or a `local_time` with optional `day` (`today`, `tomorrow`, or `next`) and an optional IANA `zone`. Time-only schedules default to the next occurrence in the computer time zone.

### 按日历重复 / Calendar recurrences（基于当前电脑时区）

- 每天早上 8 点：`{"frequency":"daily","local_time":"08:00"}`
- 每周一、三、五早上 9 点：`{"frequency":"weekly","weekdays":["mon","wed","fri"],"local_time":"09:00"}`
- 每月 1 号早上 8 点：`{"frequency":"monthly","day_of_month":1,"local_time":"08:00"}`

省略 `zone` 时默认使用用户当前的电脑时区；如需指定起始日期可额外传可选字段 `first_date`（`YYYY-MM-DD`）。

Omit `zone` to use the computer's current local time zone. Calendar schedules (`daily`, `weekly`, `monthly`) also accept an optional `first_date` (`YYYY-MM-DD`).

### 模型单次计时槽 / Reusable Agent one-shot slot

模型通过 `create` 新建且立即启用的单次任务，会标记为可复用计时槽。它到期且投递结束后，下一次同会话的模型单次计时自动复用该行：保留 `task_id`、颜色和旧运行快照，更新任务内容与下一次时间；即使已有 5 个任务，也先尝试复用，不创建第 6 个。连续“稍后再唤醒我”只占同一个名额。

不会覆盖仍在计时或投递的任务，也不覆盖手动创建、手动编辑、明确停用、创建时未启用的任务或周期任务；旧版本没有来源标记的任务同样保留。若仍有一个计时在运行，新建的独立计时照常占用另一个名额，仍受总数 5 个限制。计时槽也可明确删除，不额外预留第 6 个隐藏名额。

An immediately enabled, model-created one-shot is a reusable slot. After it expires and delivery finishes, the next such timer in the same conversation reuses its row, ID and color, while preserving old run snapshots. Reuse happens before the 5-timer quota check. Repeated “wake me later” requests therefore retain one slot. Armed or in-flight timers are preserved; an additional independent timer uses another slot within the same limit. Manual/edited/paused timers, initially disabled timers, recurring timers and unmarked older timers are never replaced. You can delete the slot normally; there is no hidden sixth slot.

工具的 `action` 参数：

| Action | 作用 |
| --- | --- |
| `targets` | 列出本会话允许的触发对象：`main` 或已关联的 `agent:<id>` |
| `list` | 本会话主 Agent 定时器与全部全局定时器，含停用项 |
| `create` | 新建，默认启用；每会话最多 5 个，含全局项 |
| `enable` / `disable` | 用 `task_id` 启用或停用 |
| `delete` | 用 `task_id` 删除，释放名额 |
| `history` | 用 `task_id` 查看最近 20 次触发记录 |

新建每隔 2.5 小时发给本会话主 Agent 的定时器：

```json
{
  "action": "create",
  "name": "进度检查",
  "message": "检查当前项目的进度并简要汇报。",
  "schedule": {"frequency":"interval", "interval_value":2.5, "interval_unit":"hours"}
}
```

周期单位为 `days`、`hours`、`minutes`。单次使用 `{"frequency":"once","first_date":"2026-12-01","local_time":"09:30:00","zone":"Asia/Shanghai"}`。全局对象的 `target` 必须从 `targets` 返回值中选择。

所有操作都绑定**真实调用会话**，不接受自填 owner/session ID；切换前台不会改变投递归属。本会话主 Agent 的定时器仅本会话可见、可管理；全局定时器在所有会话中共享。编辑同一全局目标会保留原投递会话，改为本会话主 Agent 时则归当前调用会话。草稿得到正式会话 ID 后保留原定时器和 5 个名额限制。没有持久会话 ID 的草稿在应用重启后不可恢复投递。

Operations use the real calling conversation, not a model-supplied owner/session ID. Main-Agent timers remain private to that conversation; global timers are shared. Editing the same global target retains the original delivery source. Changing a global timer to Main Agent makes it private to the current caller. Draft promotion retains the same timers and quota. An unsaved draft without a persistent native session ID cannot receive timers after an application restart.


## Bound desktop pet assistant

The host-bound floating assistant may use this Widget to schedule its own global wake-ups without a workspace bridge. Its target defaults to itself; list, history and changes are restricted to timers targeting that same assistant. Delivery wakes its own persistent Pi conversation directly, retaining the normal shared five-timer quota. This exception does not grant other global coordinators Widget access or permit the pet to manage another Agent’s timers.
