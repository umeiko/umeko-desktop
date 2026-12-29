# Connect QQ {#qq}

[Prepare a Super Agent](./overview#agent) and open the [QQ Open Platform](https://q.qq.com/qqbot/openclaw/index.html). Use the bot’s AppID and AppSecret. You do not need your personal QQ password.

[![QQ channel settings with the Super Agent and bot credential fields](/images/im-qqbot-en.png)](/images/im-qqbot-en.png)

## Connect and pair {#pair}

1. Enable direct chats for the bot. In a sandbox, add your QQ account to the test list first. For production, check that the bot is available to your account.
2. Open **Settings → IMBot → QQ**, choose the receiving agent, fill in the bot credentials and click **Connect bot**.
3. When Umeko shows **Pairing**, open a direct chat with the bot from your approved account. **Send only the pairing code.** The first account to send it correctly gains access. Generate a new code if five minutes have elapsed.
4. Wait for **Online** and send a short test. Check for `IM_qqbot` on the desktop and a reply on your phone.

## Missing messages or files {#files}

Verify text delivery first. If pairing fails, check the bot identity and test account. Avoid running multiple clients for the same bot.

Next try a small file. QQ replies are limited to **20 MiB per attachment** and are also subject to platform formats and reply windows. For larger results, request separate files or a short reply with the complete result saved on your computer. See [delivery checks](./overview#test).
