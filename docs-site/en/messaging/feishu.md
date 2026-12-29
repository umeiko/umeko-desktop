# Connect Feishu {#feishu}

IMBot supports internal apps on mainland China Feishu. [Set up a Super Agent](./overview#agent) first. The bot receives events over a persistent connection, so your desktop does not need a public HTTP endpoint.

## Create an app {#app}

Create an internal app on the [Feishu Open Platform](https://open.feishu.cn/app) and add the bot capability. Review [bot permissions](https://open.feishu.cn/document/develop-robots/add-bot-to-external-group?lang=zh-CN) for your use case.

| Purpose | Permission |
| --- | --- |
| Receive direct messages to the bot | `im:message.p2p_msg:readonly` |
| Reply as the application | `im:message:send_as_bot` |
| Exchange images and files if needed | `im:resource` |

Find the App ID and App Secret in the app credentials. Enter them only in Umeko’s credential fields. Keep secrets out of chats and screenshots.

## Connect before subscribing {#subscribe}

[![Feishu settings with agent selection and empty App ID and App Secret fields](/images/im-feishu-en.png)](/images/im-feishu-en.png)

1. In **Settings → IMBot → Feishu**, choose your Super Agent, enter both fields and click **Connect bot**. Keep Umeko running.
2. In the app’s Events & Callbacks settings, select [persistent event delivery](https://open.feishu.cn/document/ukTMukTMukTM/uYDNxYjL2QTM24iN0EjN/event-subscription-configure-). Subscribe to the receive message event `im.message.receive_v1` and save.
3. Create and publish an app version. Include your account in the availability scope. If your organization requires review, wait for approval before testing.

## Pair your Feishu account {#pair}

Open a **direct chat** with the published bot. Send only the pairing code shown in Umeko. The code lasts five minutes. Choose **New code** if it expires. Keep it private because the first account to send the correct code gains access.

After Umeko shows **Online**, send “Please reply OK.” Look for `IM_feishu` in the desktop conversation. If pairing stalls, check the connection, event subscription, publication scope and code expiry. If the message arrived without a reply, check the send permission and [reply status](./overview#test).
