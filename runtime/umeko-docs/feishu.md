# 飞书群通知

用户在 **设置 → Agent → Umeko Desktop → 飞书群通知** 里粘贴群自定义机器人的 Webhook 后即可按需发送文本。默认不会自动推送；用户在设置里打开「任务结束后推送」后，任务完成或失败才会自动推送通知。

## 读取状态

```json
{"operation":"feishu.status"}
```

返回 `configured`、`state`（`off`/`ready`/`connecting`/`connected`/`error`）、`message` 和 `notifyFinished`。未配置时 `configured` 为 `false`。

## 发送文本

```json
{"operation":"feishu.send","arguments":{"text":"要发送的内容"}}
```

- 只在用户**明确要求**把内容发到飞书时使用；不要主动把普通回答或内部过程发到群里，也不要因为任务结束就发送。
- 这是设置里的群自定义机器人 Webhook；不要建议用户改用飞书 MCP 或自建应用凭证。
- 必须先在设置里连接 Webhook；否则返回错误，按错误提示告诉用户。
- 只支持单个群和纯文本，最长 8000 字；机器人不能读群消息、成员或历史。
- 返回 `status:"accepted"` 只表示已排队，发送结果异步完成；需要确认时再查 `feishu.status`，不要把它说成“已送达”。
- 发送失败不会重试，避免重复刷屏。签名校验开启但未填密钥时，设置页和 `feishu.status` 会显示具体错误。
