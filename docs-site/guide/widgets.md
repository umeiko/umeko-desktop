# Widgets 与桌面宠物 {#widgets-desktop-pets}

Widget 是 Umeko 的桌面插件：可以是右侧页面、无页面的后台服务，或受限的小窗。Widget、Pi 扩展和供应商插件各有自己的 SDK 和 ZIP 格式。

## 打开和管理 {#open-and-manage}

聊天右下角的 Widgets 入口打开已启用插件。**设置 → Agent → Widgets** 中可以导入可信 ZIP、配置或停用 Widget，并导出 SDK 和示例。

[![Widget 管理与桌宠配置](/images/widgets-zh.png)](/images/widgets-zh.png)

*左侧选择 Widget，右侧查看状态和设置；顶部可导入 ZIP 或导出 SDK。当前界面的入口名称为 Widgets。*

随应用提供的 Widget 包括文件树、Git 查看器、终端、Skill 管理、「工具与MCP」与全局智能体。不同版本的实际清单以插件管理页为准。

关闭页面和停用插件效果不同，后台任务是否继续由各 Widget 自己决定。比如全局智能体关闭页面仍工作，停用才会停止；「工具与MCP」关闭页面会取消它发起的安装。

## 全局智能体自管理 {#self-management}

在全局智能体的主会话或已通过「消息接入」绑定的私聊中，试着说「给自己创建一个 weekly-brief 技能，周报按本周进展和下周计划分段。挂载 ls 查看当前目录，用完就卸载。」

新建的 Skill 会自动启用。智能体也可以从全局智能体的 Skill 库中选择已有项目、挂载或卸载 Pi 原生工具。修改会同步到这个智能体的设置，不会改变其他会话的配置。卸载会保留 Skill 文件，使用工具时仍遵守原有审批规则。

配置变更会自动重载。需要时也可以说「重新加载你的 Pi 会话」或「压缩当前上下文，保留待办事项」。

## 用「消息接入」连接微信、飞书、QQ 和其他机器人 {#imbot}

「消息接入」默认关闭。在 **设置 → Agent → Widgets** 启用「消息接入」和「全局智能体」，创建一个已配置模型的全局智能体。在聊天右下角的插件列表底部打开 **消息接入**，在每个标签下分别选择智能体。四个渠道可同时在线，各自绑定一个私聊账号。

- **微信**　点击「扫码连接微信」，用本人微信扫码确认。若手机显示验证码，在侧栏输入数字。用扫码账号私聊 ClawBot。
- **飞书**　在[飞书开放平台](https://open.feishu.cn/app)创建企业自建应用，启用机器人和单聊收发、图片及文件权限。在「消息接入」填写 App ID 和 App Secret 并连接。保持连接，在飞书「事件与回调」选择长连接，订阅 `im.message.receive_v1`，发布应用并确保账号在可用范围内。当前支持中国区飞书。
- **QQ**　在 [QQ 开放平台](https://q.qq.com/qqbot/openclaw/index.html)启用机器人单聊，填写 AppID 和 AppSecret 并连接。在沙箱测试时先将本人加入测试名单。
- **自定义**　选择可信的本机 `.mjs` 适配器。代码和依赖以本机权限运行，可访问文件和凭据。适配器提供 `apiVersion = 1` 和 `connect`，通过 `receive` 接收已验证的私聊并返回 `send` 交付回复。在 Widgets 设置中导出 SDK，参阅 `examples/im-bot/README.md` 及其 `examples/mailbox.mjs` 示例。

飞书、QQ 和自定义渠道连接后，将侧栏的配对码单独私聊发给机器人。配对码 5 分钟有效。只有首个发送正确配对码的账号能获得所选智能体的访问权，请勿分享。看到「已连接」后再发送请求。仅支持已绑定账号的私聊，不支持群聊和主动推送。

私聊和桌面共用所选全局智能体的主会话、上下文和工作目录。需要隔离不同使用者的历史时请分别选择智能体。智能体忙时消息排队。全局智能体面板用蓝色的 `IM_weixin`、`IM_feishu`、`IM_qqbot` 和 `IM_custom` 标签标明来源。只有智能体调用 `IM_reply` 发送的问候、进度和结果会回到原私聊。可以试试「把这份文档整理成提纲，生成 Markdown 文件发给我」。

每条输入最多 1000 字，每次收发最多 8 个附件、合计 32 MiB。QQ 单个回复附件上限 20 MiB。各平台限制仍然适用。消息及附件内容可能发送给所选模型供应商。

内置腾讯 [openclaw-weixin](https://github.com/Tencent/openclaw-weixin) 通信模块、飞书官方 SDK 和 QQ WebSocket 接入，无需另装 OpenClaw。平台说明见 [OpenClaw 飞书](https://docs.openclaw.ai/zh-CN/channels/feishu)和 [QQ Bot](https://docs.openclaw.ai/zh-CN/channels/qqbot)。

试着问「看看我的其他会话在干嘛」。全局智能体会查询当前桌面实例中可见的会话，按标题概括忙闲状态。查询不会唤醒其他会话，空闲也不代表任务已经完成。

关闭侧栏后仍会接收消息。暂停后可以更换智能体。断开连接会清除本机登录凭证，保留历史会话。

## 桌面宠物 {#desktop-pet}

官方桌面伴侣默认加载，可在其插件设置中调整显示、绑定人格，拖动、点击互动、使用右键菜单，并选择独立于主界面的形象。支持导入 **1.0 透明 WebP/GIF/PNG（或多动作 ZIP）** 与 **2.0 Live2D/2.5D 实时互动皮套 ZIP**，也可在插件设置中一键导出「制作 Skill」获取分层规范、AI 生图提示词与打包脚本。

桌宠的显示和隐藏与 Agent 的权限相互独立。提醒等功能在桌宠自身的设置中配置。

## 让 Agent 使用 Widget {#let-an-agent-use-a-widget}

> 打开文件树，帮我定位这个项目的配置目录。

Agent 通过 `umeko_desktop` 的 `widgets.*` 接口查询文档、打开页面或调用公开方法。通过宿主接口，第三方 Widget 只能使用它声明并经你批准的权限，宿主不会把应用密钥交给它。

想制作自己的 Widget，可导出 SDK 与制作 Skill，按[开发指南](../reference/development)验证并打包。安装第三方插件前检查来源与权限。
