# Widgets & desktop pets {#widgets-desktop-pets}

A Widget is an Umeko desktop plugin: a side page, a headless service or a constrained window. Widgets, Pi extensions and provider plugins each have their own SDK and ZIP format.

## Open and manage {#open-and-manage}

Open enabled plugins through Widgets at the bottom-right of chat. **Settings → Plugins (Widgets)** lets you import trusted ZIPs, install from Git, configure or disable Widgets, and export the SDK with examples.

[![Plugin management and Desktop Companion entry](/images/widgets-en.png)](/images/widgets-en.png)

If **Widget Market** is missing from the menu, enable it in plugin settings. Open it to review versions, descriptions and permissions. Check the download verification and permissions before confirming an install or update. Enable newly imported session Widgets in the current chat. Check the global switch in Settings for application plugins.

| Task | Widget |
| --- | --- |
| Preview project files or attach them to a draft | File Manager |
| Inspect staging, see commit history or commit files | Version Control |
| Share a terminal with an agent | Terminal, with split panes and chat links |
| Track goals, review deliverables and confirm results | Task records |
| Inspect workspace instructions by source | System Prompt |
| Query tables or compare web pages | [Database](./database) and [Web browser](./automation) |

Super Agents and scheduled tasks keep running after their panels close. Closing Tools & MCP cancels installations started there. Check the relevant plugin switch to stop a service.

## Review changes and schedule follow-ups {#review-and-schedule}

- **Turn review** is on by default. Ask for a change to a sample file. Click the summary below the reply and select the file to inspect the diff. Local checkpoints support review and restoration after restart. The app targets the latest 20 checkpoints and 512 MiB across chats. Pinned and active records can exceed this budget. Before restoring, check for later edits and back up anything you need.
- **Scheduled Tasks** is on by default. Click the clock, target the current main agent and enter “Draft a weekly summary of completed work and pending decisions.” Choose Fridays at 17:00 and check your computer’s time zone and next run. One-time, interval, daily and monthly schedules are also available. Each chat has five slots including global and disabled timers. Quitting Umeko stops scheduling.

## Super Agent self-management {#self-management}

In the Super Agent’s main chat or a linked IMBot conversation, try “Create a weekly-brief Skill for me. Split reports into progress and next steps. Enable ls, list the working directory, then disable ls.”

A new Skill is enabled for its creator. The agent can also select existing Skills from the Super Agent library and enable or disable native Pi tools. Changes appear in that agent’s settings. Disabling a Skill keeps its files. Tool approval rules still apply.

Changes trigger an automatic reload. You can also ask the agent to reload its Pi session or compact its current context while preserving outstanding tasks.

## Connect Weixin, Feishu, QQ and custom bots with IMBot {#imbot}

IMBot is off by default. Enable Super Agent in **Settings → Plugins (Widgets)** and create an agent with a working model in its panel. Open **Settings → IMBot**, enable messaging and choose the agent on each channel. Four channels can stay online together, each paired with one private account.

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

The built-in pet starts visible and stays on top by default. Hiding the pet leaves background task monitoring active. Disable Desktop Companion in plugin settings to stop monitoring. After tasks lasting over 90 seconds, the floating assistant may call its configured model to prepare a brief.

Open **Settings → Pet & Companion** to adjust visibility, size, voice and persona. Change the pet independently under **Settings → Appearance → Appearances & Skins**. Frame animation v1 accepts transparent WebP, GIF, PNG or multi-action ZIP packs. Live2D v2 uses a compatible skin ZIP.

When the pet is visible and Super Agent is enabled, Umeko links the floating assistant automatically. Drag the pet, use its context menu, set a reminder or attach a sample file. If you enable persona memory, clearing the assistant’s chat leaves those memories intact. Manage them separately in persona settings.

## Let an agent use a Widget {#let-an-agent-use-a-widget}

> Open File Manager and help me find this project's configuration directory.

Agents use `umeko_desktop` operations under `widgets.*` to read documentation, open pages or call public methods. Through the host interface, a third-party Widget can use only the capabilities it declares and you approve. The host does not hand it application keys.

To build one, export the SDK and development Skill, then validate and package it using the [development guide](../reference/development). Check sources and permissions before installing third-party plugins.
