# Feishu group notifications {#feishu-notifications}

Send task completion and failure messages to a Feishu group so you can follow results from your phone. This uses a group **custom bot** webhook, not a self-built enterprise app.

::: warning Send-only
A group custom bot can only post to its own group. It cannot read messages, members, or history, and Umeko does not receive commands through it.
:::

## Get the webhook {#prepare}

1. In the Feishu group, open **Group settings → Bots → Add bot**.
2. Choose **Custom bot**, enable **Signature verification** if needed, and copy the **Webhook URL**.
3. Keep the signing secret if verification is enabled.

## Connect from Umeko {#connect}

Open **Settings → Agent → Umeko Desktop** and find **Feishu group notifications**:

1. Paste the webhook URL and, if needed, the signing secret.
2. It connects automatically after pasting; you can also press Enter or click **Connect**.
3. Umeko posts a test message to the group. «Connected» confirms the channel.

![Feishu notifications connected](/images/feishu-notify-en.png)

By default, Umeko only sends when the user explicitly asks (for example, "post to Feishu: …"). Enable **Notify when a task finishes** to also post a short status message after every completed or failed task; with it off, only on-demand sends go out. **Disconnect** deletes the saved webhook.

## Ask Umeko to post from chat {#agent-send}

Once connected, tell the agent "send this to the Feishu group: …" or "post to Feishu: I am the whale girl". It calls `feishu.send` and posts to the same group; no MCP server or app credentials are needed.

- Text only, up to 8,000 characters.
- The agent sends only when the user explicitly asks; ordinary answers are never posted automatically.
- "Queued" means the message entered the send queue; the current state is shown in Settings.

## Security and limits {#limits}

- The webhook and signing secret are stored in the system credential store. They are never sent to the model or written to chat history.
- Notifications are sent in the background without the model. Failed sends are not retried, avoiding duplicate group messages.
- Text notifications only. Replies, mentions, and commands in the group do not reach Umeko.
