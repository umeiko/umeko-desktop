# IMBot

Open **Settings → IMBot**, click **Super Agent** and create an agent with a working model. Enable IMBot and choose the agent for each channel. Weixin, Feishu, QQ and one custom adapter can stay online together. Each channel pairs with one private account. See the [setup and delivery guide](https://umeiko.github.io/umeko-desktop/en/messaging/overview.html).

## Connect

- **Weixin** — Click **Connect Weixin**, scan with your Weixin account and confirm on your phone. Enter the verification code in the IMBot panel if prompted. Message ClawBot from that account.
- **Feishu** — Create an internal app on the [Feishu Open Platform](https://open.feishu.cn/app). Add a bot and grant permissions to read private messages, send as the app and transfer images and files. Enter the App ID and App Secret in IMBot. Keep it connected while selecting a persistent connection in Events & Callbacks. Subscribe to `im.message.receive_v1`, publish the app and include your account in its availability scope. This connector uses mainland Feishu.
- **QQ** — Enable direct chats for your bot on the [QQ Open Platform](https://q.qq.com/qqbot/openclaw/index.html). Enter the bot’s AppID and AppSecret and click **Connect bot**. Add your account as a tester if you use the sandbox.
- **Custom** — Choose a trusted local `.mjs` file, enter any required credentials and click **Trust and load adapter**. **The code and its dependencies run with your local permissions and can access your files and credentials.** Review them before loading. If the entry file changes, disconnect and load it again.

For Feishu, QQ and custom channels, send the IMBot panel code alone in a private message to the bot. The code expires in five minutes. Generate another if needed. Keep it private. The first account to send the code gets access to the selected agent. Wait for **Online** before sending a request. Only the paired account’s direct messages are accepted. Group chats and unsolicited messages are unsupported.

## Messages and files

Each channel shares its Super Agent’s main desktop conversation, context and working directory. Choose separate agents for people who need separate histories. Messages queue in order per channel. The Super Agent panel shows blue `IM_weixin`, `IM_feishu`, `IM_qqbot` and `IM_custom` labels. Messages and attachment contents may be sent to your model provider.

Only `IM_reply` delivers content to the original sender. Ordinary assistant text stays on the desktop. A successful send ends the turn by default. Use `progress=true` to continue working after a progress update. Try “Turn this document into an outline and send me the Markdown file.” Replies can include a caption, as in `IM_reply(text="Done", items=[{"path":"outline.md"}])`.

Incoming text is limited to 1,000 characters. Each message or reply can include up to eight attachments totaling 32 MiB. QQ replies are limited to 20 MiB per file. Platform limits on file types, sizes, reply windows and counts still apply. Received files stay under `global-agents/workspaces/<agent ID>/received-<turn ID>` in the Umeko profile. Vision models can see images directly. Other files are read as needed. Only regular files in the agent’s workspace can be sent.

Closing the IMBot panel keeps IMBot running. Pause to switch agents. Disconnect removes that channel’s local credentials and pairing while keeping history and attachments. Manage platform authorizations separately. Avoid running another client for the same bot. Protect `desktop-plugins/state/im-bot/application/<channel>.json` in the Umeko profile. These files contain login credentials.

IMBot uses the bundled Node.js runtime, Tencent’s openclaw-weixin transport, Feishu’s official SDK and the official QQ WebSocket gateway. No OpenClaw installation or settings are required. See OpenClaw’s [Feishu](https://docs.openclaw.ai/channels/feishu) and [QQ Bot](https://docs.openclaw.ai/channels/qqbot) guides for platform background.

## Third-party adapter API v1

Copy `examples/im-bot/examples/mailbox.mjs` from the Widget SDK to a private, writable folder. Load it under **Custom**. The example uses local files in place of an IM platform. Write the pairing code to `mailbox/in.txt` beside the adapter, then replace it with a request once paired. Read `mailbox/out.jsonl` and any reply files in the same directory. Wait for each save to be read before overwriting it. Your chosen agent and model still process requests.

- Export `apiVersion = 1` and `async connect({appId, appSecret, signal, receive, connection, failed})`. Return `{send}` once connected. Close sockets and timers on abort. Call `connection(false)` during retries, `connection(true)` on recovery and `failed()` on a terminal error. The host reserves stdout.
- Authenticate inbound users and call `receive({direct:true, sender, id, text, files})` with stable sender and unique message ID strings. Ignore groups and bot events. Either text or files can be omitted. Each file supplies `{name, async download({signal, limit})}` returning a Buffer after pairing and deduplication. Respect the byte limit and cancellation. Acknowledge platform events promptly without waiting for the model.
- Implement `async send({recipient, messageId, text, file, signal})`. Each call carries one text part or one file with `name`, `bytes` (Buffer) and `digest` (SHA-256). Reply to the specified user and original message. Resolve on platform confirmation, throw on failure and honor cancellation. IMBot manages pairing, queuing and `IM_reply`.
