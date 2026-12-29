# Widgets & Super Agent {#widgets-desktop-pets}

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

## Messaging {#imbot}

Follow the [messaging guide](../messaging/overview) to connect Weixin, Feishu, QQ or a custom bot. Try asking “Which of my other sessions are busy?” The Super Agent can check their status without waking them.

## Desktop pet {#desktop-pet}

[See Anna Yanami in motion, browse the Skin Store and set up your floating assistant](./desktop-pet).

## Let an agent use a Widget {#let-an-agent-use-a-widget}

> Open File Manager and help me find this project's configuration directory.

Agents use `umeko_desktop` operations under `widgets.*` to read documentation, open pages or call public methods. Through the host interface, a third-party Widget can use only the capabilities it declares and you approve. The host does not hand it application keys.

To build one, export the SDK and development Skill, then validate and package it using the [development guide](../reference/development). Check sources and permissions before installing third-party plugins.
