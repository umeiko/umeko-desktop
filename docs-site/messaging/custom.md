# 接入其他消息平台 {#custom}

「自定义」用于加载本机消息适配器。接入其他平台需要实现对应的登录、收信和回信逻辑。若只有 Webhook 地址，需先准备适配器才能使用。

[![自定义渠道选择本机适配器和可选凭据的页面](/images/im-custom-zh.png)](/images/im-custom-zh.png)

## 先用本机信箱跑通 {#mailbox}

仓库提供[本机信箱示例](https://github.com/umeiko/umeko-desktop/blob/main/umeko-plugins/im-bot/examples/mailbox.mjs)。这个示例用文件模拟私聊，无需开通第三方消息平台。请求仍会交给选中的模型处理。

1. 将 `mailbox.mjs` 复制到仅本人可写的新目录。也可以从 Widget SDK 的 `examples/im-bot/examples/` 获取。
2. 在 **设置 → 消息接入 → 自定义** 选择一个[全局智能体](./overview#agent)，选择刚才的入口文件。示例凭据留空。确认已审阅代码后点「信任并加载适配器」。
3. 在入口文件旁的 `mailbox/in.txt` 中仅写入配对码，保存一次。五分钟内完成，不要把配对码分享给其他人。
4. 等 Umeko 显示「已连接」后，再把 `in.txt` 改成「请回复测试成功」，保存。查看 `mailbox/out.jsonl` 中的回复。每次保存相当于一条私聊，等前一条被读取后再改写。

## 替换成自己的适配器 {#adapter}

适配器声明 `apiVersion = 1`，由 `connect` 建立连接。收到经过平台验证的私聊后调用 `receive`，通过返回的 `send` 方法回复原发送者。配对、排队和 `IM_reply` 由宿主管理。详细签名、附件和断开处理见[适配器接口](https://github.com/umeiko/umeko-desktop/blob/main/umeko-plugins/im-bot/README.md)。

::: warning 只加载已审阅的代码
适配器和依赖以你的本机权限运行，可以访问文件和凭据。更新入口文件后，请断开、重新检查并加载。不要把应用密钥写进示例代码或聊天。
:::
