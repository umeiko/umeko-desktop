# Messaging with IMBot {#messaging}

Send a file from your phone and have Umeko return the result to the same chat. Choose a **Super Agent** on your computer, then pair a channel. Keep the computer awake and online with Umeko running while it handles messages.

## Choose a channel {#channels}

| Channel | Requirements | How to link |
| --- | --- | --- |
| [Weixin / WeChat](./weixin) | Your own account and a phone | Scan a QR code and confirm |
| [Feishu](./feishu) | A mainland China internal app with bot permissions | Subscribe over a persistent connection and pair in a direct chat |
| [QQ](./qq) | A QQ bot with direct chats enabled | Enter app credentials and pair in a direct chat |
| [Custom channel](./custom) | A trusted local `.mjs` adapter | Load the adapter and pair in a direct chat |

All four channels can run together. Each links to one private account. Only direct messages from the linked account are accepted. Group chats and unsolicited notifications are unsupported. No separate OpenClaw installation is needed.

## Prepare the receiving agent {#agent}

1. Configure a model under **Settings → Models & Providers**. Check that Super Agent is enabled in **Settings → Plugins (Widgets)**.
2. Open **Settings → IMBot**. Use **Super Agent** at the top right to create an assistant and select a model. Test it on the desktop with “Reply with just OK.”
3. Return to IMBot and enable the switch at the top right. Select a channel and choose your assistant from the agent list. Refresh it if needed. Follow the channel link above to finish pairing.

::: warning Check who can access the assistant
Direct messages and desktop activity share the agent’s main conversation, context and working directory. Create separate agents for different people and review their file access and tools. Messages and attachments may reach the selected model provider.
:::

## Verify both directions {#test}

Start with a short direct message from your phone.

> Reply “Received” in this chat. Do not read any files.

Open the selected Super Agent on your desktop. Look for `IM_weixin`, `IM_feishu`, `IM_qqbot` or `IM_custom` beside the message. Check your phone for the reply. Then try a non-sensitive attachment with “Summarize this into three points, save them in a Markdown file and send the file back here.”

| Symptom | Next check |
| --- | --- |
| IMBot is running but the phone gets no reply | Check the channel’s **Online** status. Starting the service and linking the account are separate steps |
| No incoming message on desktop | Verify the sender, direct chat and pairing. Avoid multiple clients listening to the same bot |
| Desktop has a response but the phone does not | Check the queue. Only content sent via `IM_reply` reaches the original chat. Other text stays on the desktop |
| Text works but files fail | Check platform permissions and sizes. Reply files must be inside the agent workspace |

Incoming text is limited to 1,000 characters. Each message or reply can include up to eight attachments totaling 32 MiB. QQ limits each reply attachment to 20 MiB. Platforms may have tighter limits on size, file type and reply time.

## Pause, switch agents or disconnect {#disconnect}

Closing settings keeps messaging active. To change agents, **Pause**, select another agent and **Resume**. To unlink, choose **Disconnect** and confirm. This clears local login credentials but keeps history and attachments. Revoke platform authorization separately if necessary.
