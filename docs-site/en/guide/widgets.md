# Widgets & desktop pets {#widgets-desktop-pets}

A Widget is an Umeko desktop plugin: a side page, a headless service or a constrained window. Widgets, Pi extensions and provider plugins each have their own SDK and ZIP format.

## Open and manage {#open-and-manage}

Open enabled plugins through Widgets at the bottom-right of chat. **Settings → Agent → Widgets** lets you import trusted ZIPs, configure or disable Widgets, and export the SDK with examples.

[![Widget management and desktop pet settings](/images/widgets-en.png)](/images/widgets-en.png)

*Choose a Widget on the left, inspect its state and settings on the right, or use Import ZIP / Export SDK at the top. The current UI labels this entry Widgets.*

Bundled Widgets include a file tree, Git viewer, terminal, Skill manager, Tools & MCP and Super Agent. Check your build's plugin management page for the actual list.

Closing a page and disabling a plugin have different effects, and each Widget defines its own background behavior: Super Agents keep working with their page closed and stop when disabled; closing Tools & MCP cancels installations it started.

## Super Agent self-management {#self-management}

In the Super Agent’s main chat or a linked IMBot conversation, try “Create a weekly-brief Skill for me. Split reports into progress and next steps. Enable ls, list the working directory, then disable ls.”

A new Skill is enabled for its creator. The agent can also select existing Skills from the Super Agent library and enable or disable native Pi tools. Changes appear in that agent’s settings. Disabling a Skill keeps its files. Tool approval rules still apply.

Changes trigger an automatic reload. You can also ask the agent to reload its Pi session or compact its current context while preserving outstanding tasks.

## Connect Weixin, Feishu, QQ and custom bots with IMBot {#imbot}

IMBot is off by default. Enable IMBot and Super Agent under **Settings → Agent → Widgets** and configure a Super Agent with a working model. Open **IMBot** at the bottom-right of chat and choose an agent on each tab. All four channels can stay online together, each paired with one private account.

- **Weixin** — Click **Connect Weixin**, scan with your Weixin account and confirm on your phone. Enter the verification code in the sidebar if prompted. Message ClawBot from that account.
- **Feishu** — Create an internal app on the [Feishu Open Platform](https://open.feishu.cn/app). Enable bot capabilities, private messaging and image and file permissions. Enter the App ID and App Secret in IMBot and connect. Keep the connection open while selecting a persistent connection in Events & Callbacks. Subscribe to `im.message.receive_v1`, publish the app and include your account in its availability scope. IMBot supports mainland Feishu.
- **QQ** — Enable direct chats for your bot on the [QQ Open Platform](https://q.qq.com/qqbot/openclaw/index.html). Connect using the AppID and AppSecret. Add your account as a tester if using the sandbox.
- **Custom** — Choose a trusted local `.mjs` adapter. Code and dependencies run with your local permissions and can access files and credentials. Export `apiVersion = 1` and `connect`, pass authenticated direct messages to `receive` and return a `send` method. Export the SDK in Widget settings and see `examples/im-bot/README.en.md` and the accompanying `examples/mailbox.mjs` example.

For Feishu, QQ and custom channels, send the sidebar pairing code alone in a private message to the bot. It expires in five minutes. Keep it private. Only the first account to send the correct code gets access to the agent. Wait for **Online** before sending requests. Only paired direct chats are accepted. Groups and unsolicited messages are unsupported.

Direct messages share the chosen agent’s main desktop conversation, context and working directory. Choose separate agents for people who need separate histories. Messages queue when the agent is busy. Blue `IM_weixin`, `IM_feishu`, `IM_qqbot` and `IM_custom` labels identify the source in Super Agent. Only greetings, progress and results sent via `IM_reply` reach the original sender. Try “Turn this document into an outline and send me the Markdown file.”

Incoming text is limited to 1,000 characters. Each message or reply can include up to eight attachments totaling 32 MiB. QQ replies are limited to 20 MiB per file. Platform limits still apply. Messages and attachments may be sent to your model provider.

IMBot includes Tencent’s [openclaw-weixin](https://github.com/Tencent/openclaw-weixin) transport, Feishu’s official SDK and QQ WebSocket support. It works without an OpenClaw installation. For platform details, see OpenClaw’s [Feishu](https://docs.openclaw.ai/channels/feishu) and [QQ Bot](https://docs.openclaw.ai/channels/qqbot) guides.

Try asking “What are my other sessions doing?” The Super Agent lists the sessions visible in this desktop instance and summarizes which ones are busy or idle without waking them. An idle session may still have unfinished work.

Closing the sidebar keeps IMBot running. Pause to switch agents. Disconnect removes the local login and preserves conversation history.

## Desktop pet {#desktop-pet}

The official pet loads hidden by default. Enable its display in its plugin settings to drag it, interact with it and use its context menu. Its character selection is independent of the main interface. It can import WebP, GIF, PNG and multi-action character ZIPs.

Showing or hiding the pet is independent of agent permissions. Configure reminders and related features in the pet's own settings.

## Let an agent use a Widget {#let-an-agent-use-a-widget}

> Open the file tree and help me find this project's configuration directory.

Agents use `umeko_desktop` operations under `widgets.*` to read documentation, open pages or call public methods. Through the host interface, a third-party Widget can use only the capabilities it declares and you approve; the host does not hand it application keys.

To build one, export the SDK and development Skill, then validate and package it using the [development guide](../reference/development). Check sources and permissions before installing third-party plugins.
