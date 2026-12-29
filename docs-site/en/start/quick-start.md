# Quick start {#quick-start}

Umeko brings Pi Coding Agent into a native desktop app: chat around projects, use your own model providers, and inspect tools and subagents as they work.

## 1. Install the app {#_1-install-the-app}

Choose your platform and edition in [Install & update](./install). Complete packages include their runtimes. You do not need to install Python, Node.js or a global `pi` first.

## 2. Connect a model {#_2-connect-a-model}

1. In **Settings → Models & Providers**, click **+** beside **Common providers**. Pick the brand and site that issued your API key, enter it and choose **Add and use**. See [providers](../guide/providers) for a custom API or ZIP plugin.
2. Check the selected account and model below the composer. Send “Reply with just the word ready” before attaching files. Even this test calls the provider and may incur a charge.
3. Before asking the agent to change files, consider **Settings → Permissions & Tools → Tool permissions → Ask every time**. The default, **Fully automatic**, runs routine operations automatically. Ask every time prompts before commands, edits and writes. Reads and searches still run directly.

## 3. Open a project {#_3-open-a-project}

For spreadsheets, documents or study material, open [Cowork](../guide/cowork), choose a workflow and try it with a sample file. The steps below use a regular project chat.

Add a project from the sidebar or drop its folder there. Open a conversation, check the working directory and model, then describe your task.

Try a small first task:

> Read this project and explain how to run it, what its main directories do, and three improvements you would suggest. Do not edit any files yet.

[![Projects and chat in the pure-white theme](/images/chat-en.png)](/images/chat-en.png)

*Choose a project and conversation on the left, then a model and task at the bottom. Click screenshots to view them at full size.*

::: tip About the screenshots
Screenshots show the Umeko Desktop interface from current `main` with demo data and the pure-white theme. English pages use separately captured English UI.
:::

## 4. Follow along and steer {#_4-follow-along-and-steer}

After reviewing the project summary, try a task with a concrete result.

> Create `project-tour.md` here with the verified startup steps and their sources. Stop if the file already exists. Show the file using `submit_to_chatbox`.

Click the card to check the rendered document and its source, then locate it in your project folder.

- Expand thinking and tool records to inspect them. The thinking section shows reasoning the model returns and stays hidden when there is none.
- While busy, **Enter** queues by default. **Ctrl+S** sends immediately and stops the current output. See [delivery options](../guide/conversations#queue-and-steer).
- After an agent produces a report, image or code, ask it to “show it with submit” to view the artifact in chat or the side pane.

## Next steps {#next-steps}

[Manage conversations](../guide/conversations) · [Try subagents](../guide/subagents) · [Things to try](../guide/tips)
