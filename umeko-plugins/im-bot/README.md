# 消息接入

打开「设置 → 消息接入」，点「全局智能体」创建一个已配置模型的助手。开启消息接入，再为各渠道选择智能体。微信、飞书、QQ 和一个自定义适配器可同时在线，每个渠道独立绑定一个私聊账号。详见[分渠道接入与收发检查](https://umeiko.github.io/umeko-desktop/messaging/overview.html)。

## 连接

- **微信**　点击「扫码连接微信」，用本人微信扫码并确认。若手机显示验证码，在消息接入面板输入数字。用扫码账号私聊 ClawBot。
- **飞书**　在[飞书开放平台](https://open.feishu.cn/app)创建企业自建应用，添加机器人能力，开通读取单聊、以应用身份发消息及上传下载图片和文件的权限。在「消息接入」输入 App ID 和 App Secret 连接。保持连接，在飞书「事件与回调」选择长连接，订阅接收消息事件 `im.message.receive_v1`，发布应用并确保账号在可用范围内。当前支持中国区飞书。
- **QQ**　在 [QQ 开放平台](https://q.qq.com/qqbot/openclaw/index.html)为机器人启用单聊，确认账号在可使用范围内。填写机器人的 AppID 和 AppSecret，点击「连接机器人」。如果使用沙箱，先将本人加入测试名单。
- **自定义**　选择本机可信的 `.mjs` 入口，按适配器要求填写凭据，点击「信任并加载适配器」。**代码和依赖以你的本机权限运行，可访问文件和凭据。** 请先审阅代码。入口内容变更后须断开并重新加载。

飞书、QQ 和自定义渠道连接后，把消息接入面板的配对码单独私聊发给机器人。配对码 5 分钟有效，可重新生成。首个发来正确配对码的账号将获得所选智能体的访问权，请勿分享。看到「已连接」后再发送请求。仅接受已绑定账号的私聊，不接收群聊，不主动推送。

## 消息与附件

私聊与桌面使用所选全局智能体的同一主会话、上下文和工作目录。选择同一智能体的渠道共享这些内容。不同使用者需要隔离时，请分别选择智能体。每个渠道按顺序处理消息，忙时排队。在全局智能体面板中，蓝色标签 `IM_weixin`、`IM_feishu`、`IM_qqbot` 或 `IM_custom` 标明来信渠道。消息及附件内容可能发送给所选模型供应商。

只向当前私聊原发送者发送 `IM_reply` 的内容，普通正文留在桌面。发送成功默认结束本轮，`progress=true` 可在发送进度后继续工作。可以试试「把这份文档整理成提纲，生成 Markdown 文件发给我」。回复可只带附件，也可附说明文字，例如 `IM_reply(text="整理好了", items=[{"path":"提纲.md"}])`。

每条输入最多 1000 字，每次收发最多 8 个附件、合计 32 MiB。QQ 单个回复附件上限 20 MiB。各平台的文件类型、大小、回复时限和条数限制仍然适用。接收目录为当前 Umeko 配置下的 `global-agents/workspaces/<智能体 ID>/received-<回合 ID>`。支持视觉的模型可以看图，其他文件按需读取。只能回复当前智能体工作区中的普通文件。

关闭消息接入面板后仍会运行。暂停后可更换智能体再恢复。断开会移除对应渠道的本机凭据和绑定，保留历史和附件。平台授权需在相应平台管理。避免其他客户端同时接收同一机器人的消息。请妥善保护 Umeko 配置目录下的 `desktop-plugins/state/im-bot/application/<渠道>.json`，其中包含登录凭据。

「消息接入」使用内置 Node.js、腾讯 openclaw-weixin 通信模块、飞书官方 SDK 和 QQ 官方 WebSocket 网关，无需另装 OpenClaw，不读取其配置。平台参考资料见 [OpenClaw 飞书](https://docs.openclaw.ai/zh-CN/channels/feishu)和 [QQ Bot](https://docs.openclaw.ai/zh-CN/channels/qqbot)。

## 第三方适配器 API v1

从 Widget SDK 的 `examples/im-bot/examples/mailbox.mjs` 复制示例到仅本人可写的独立目录，在「自定义」中加载。示例不访问任何 IM 平台。先将配对码保存到同目录的 `mailbox/in.txt`，配对后将内容改成请求，查看 `mailbox/out.jsonl` 和同目录的回复文件。每次保存相当于一条私聊，等前一条被读取后再改写。示例消息仍会交给所选智能体和模型处理。

- 导出 `apiVersion = 1` 和异步函数 `connect({appId, appSecret, signal, receive, connection, failed})`。连接就绪时返回 `{send}`。订阅 `signal` 的 abort 事件，关闭连接和定时器。重连期间调用 `connection(false)`，恢复后调用 `connection(true)`，不可恢复时调用 `failed()`。标准输出由宿主占用。
- 平台验证发送者身份后调用 `receive({direct:true, sender, id, text, files})`。使用稳定的用户 ID 和唯一的消息 ID 字符串。忽略群聊和机器人事件。可省略 text 或 files。每个文件提供 `{name, async download({signal, limit})}`，在配对、去重后按需下载并返回 Buffer，遵守字节上限和取消信号。及时确认平台事件，无需等智能体完成。
- 实现 `async send({recipient, messageId, text, file, signal})`。每次只交付一段文字或一个文件，文件包含 `name`、`bytes`（Buffer）及 `digest`（SHA-256）。仅回复指定用户及原消息。平台确认成功后返回，失败时抛错，遵守取消信号。宿主管理配对、排队和 `IM_reply`。
