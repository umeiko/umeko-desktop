# 接入飞书 {#feishu}

当前支持中国区飞书的企业自建应用。先[配置全局智能体](./overview#agent)，再准备机器人。采用长连接接收事件，无需把电脑上的 HTTP 服务暴露到公网。

## 在飞书创建应用 {#app}

在[飞书开放平台](https://open.feishu.cn/app)创建企业自建应用，添加「机器人」能力。在权限管理中按用途检查[机器人权限](https://open.feishu.cn/document/develop-robots/add-bot-to-external-group?lang=zh-CN)。

| 用途 | 权限标识 |
| --- | --- |
| 接收用户的单聊消息 | `im:message.p2p_msg:readonly` |
| 以应用身份回复 | `im:message:send_as_bot` |
| 需要收发图片、文件时 | `im:resource` |

在应用的凭据页面找到 App ID 和 App Secret。只填到 Umeko 的凭据框里，避免把密钥发给智能体或放进截图。

## 先连接，再订阅事件 {#subscribe}

[![飞书配置中的全局智能体、获取凭据、App ID 和 App Secret 输入框](/images/im-feishu-zh.png)](/images/im-feishu-zh.png)

1. 打开 **设置 → 消息接入 → 飞书**，选好回复的全局智能体，填写这两个字段，点「连接机器人」。保持 Umeko 运行。
2. 回到飞书应用的「事件与回调」，选择[通过长连接接收事件](https://open.feishu.cn/document/ukTMukTMukTM/uYDNxYjL2QTM24iN0EjN/event-subscription-configure-)。添加「接收消息」事件 `im.message.receive_v1` 并保存。
3. 创建并发布应用版本。确认你的飞书账号在可用范围内。如果组织需要审批，等版本与权限生效后再测试。

## 用飞书账号配对 {#pair}

在飞书中找到已发布的机器人，打开**单聊**。将 Umeko「待配对」页面的配对码单独发一条消息，不加其他文字。配对码五分钟有效，超时点「重新生成」。首个正确发送配对码的账号会得到访问权，请勿分享。

等 Umeko 显示「已连接」后，再发「请回复收到」。桌面会话应能看到 `IM_feishu`。如果一直停在待配对，依次核对长连接、接收事件、应用发布范围和配对码有效期。若能收到却不能回信，检查发送权限和[回复记录](./overview#test)。
