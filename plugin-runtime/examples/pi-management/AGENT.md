# Pi 管理示例

调用 `inventory` 后直接读取 `completed` 的结果，或用 `accepted` 回复中的 `requestId` 调用 `widgets.result`。结果中的 `hostRequestId` 表示已发起查询。宿主随后通过原 Widget 请求的 `updates` 推送清单，可用 `widgets.messages` 或带原 `requestId` 的 `widgets.result` 查询。这个方法只读取清单，不启动模型、不安装扩展、不改变权限。若 `contextCurrent` 为 false，请通过界面刷新列表。

运行中的 Agent 需要安装扩展时，使用当前 Pi 的 `run_pi_command`，它会保留权限确认和排队 reload。
