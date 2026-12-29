# Skills, extensions & MCP {#skills-extensions-mcp}

## Know which kind you need {#know-which-kind-you-need}

| Type | Purpose | Typical source |
| --- | --- | --- |
| Skill | Instructions and resources for a kind of task | A folder containing `SKILL.md`, a ZIP or `.skill` archive |
| Pi extension | Adds kernel tools, commands or behavior | npm, Git or a local extension |
| MCP server | Connects external tools and resources | A local process or remote server |
| Widget | A desktop page, app service or window | An Umeko Widget ZIP. See [Widgets](./widgets) |

Skill manager is enabled by default. Its question mark explains discovery: the prompt lists available names, descriptions and paths, while instructions and references are read as needed. Double-clicking attaches a folder to chat. Disabling the Widget globally or for a chat stops discovery and loading in that scope after the current turn. Closing the panel only hides it. Type `/` for commands, enabled Widgets and Skills. `/s` through `/skills` expand Skills, with visible-name and Chinese pinyin matching.

## Manage Skill folders {#manage-skill-folders}

To test a weekly report template in one project, review its `SKILL.md` and scripts, then drop the package into Workspace. Find it with `/skills`, attach sample notes and ask for a summary. Choose Global only if other projects should also discover it.

Open **Widgets → Skill manager** at the bottom-right of chat. It has Workspace and Global sections. Workspace Skills belong to the project. Global Skills live in the selected Pi configuration directory and serve projects using it.

[![Workspace and Global Skill sections](/images/skills-en.png)](/images/skills-en.png)

*Manage complete packages in their scope. Drop or paste into the section where you want to import.*

- Click once to preview instructions below the list. Double-click to attach the folder without sending. The row checkbox affects only this chat. Wait for tasks and subagents to finish before changing it.
- Right-click to preview, edit, reveal, copy, paste, rename or delete a package.
- Drop a Skill folder, ZIP or `.skill` onto the target section, or paste there, to import in place. A dialog explains any failure. If any name conflicts, the whole batch is skipped and existing packages stay unchanged.
- Use the explicit Import entry to preview results or replace an existing package.

[![Whole-folder Skill context menu](/images/skill-menu-en.png)](/images/skill-menu-en.png)

*The context menu manages the whole Skill folder. Double-click attaches it without sending a message.*

Skills live in `<workspace>/.pi/skills/<name>/SKILL.md` and `<agentDir>/skills/<name>/SKILL.md`. The default `agentDir` is `~/.pi/agent`, separate from Umeko's user-data directory.

## Install and inspect extensions {#install-and-inspect-extensions}

Open **Widgets → Tools & MCP** and search by extension, tool name or description. Check the source and version before installing. Paste `pi install npm:package`, a Git source or a local path and review the host confirmation. Keep the pane open until installation finishes. Closing it cancels installations started there.

| Chat preset | Use |
| --- | --- |
| Default | Use configured Pi, Umeko and extension capabilities |
| Standard | Keep native tools only to isolate extension problems |
| Minimal | Use just `read`, `bash`, `edit` and `write` |
| Custom | Enable individual plugins or tools |

Disabling a plugin removes its tools and hooks. Disabling one tool leaves other plugin functions available. Each conversation retains its preset. New chats start in Default mode. Minimal still includes shell and write access.

## Connect MCP {#connect-mcp}

Search for MCP in **Settings → Permissions & Tools**. Expand **MCP & extension tools → MCP servers** to add or configure servers. Choose project scope if only one project needs the service.

[![MCP server settings in Permissions and Tools](/images/mcp-en.png)](/images/mcp-en.png)

To add a server from chat, use the side pane.

1. Open the widget menu at the bottom right of the chat and choose **Tools & MCP**.
2. Click **Add MCP** at the top of the panel. Paste the provider's `mcpServers` JSON, a single-server configuration, or a `pi mcp add …` command.
3. Select **Global · all projects** or **Current project**. Click **Test** if needed, then select **Add** to save.

The same panel shows the connection status of configured servers. Remote servers may require sign-in. Open a local project to use project scope.

## Ask the agent to manage it {#ask-the-agent-to-manage-it}

> Inspect the extensions installed in this embedded Pi and explain their tools. Tell me the source before installing anything new.

The Pi kernel is embedded in the current desktop conversation. Agents use `umeko_desktop` with operation `pi.run` to run supported `pi install`, `pi mcp`, `/reload` or `/compact` operations on this instance.

Extensions and local MCP processes can execute code. Install trusted sources and read their documentation first. Configuration changes may require a refresh or the next task to take effect.

## Run a script on an event {#hooks}

Ask the agent to “Validate and stage the project hook configuration. Show the match conditions and scripts without activating them.” In **Settings → Event hooks**, check the source, workspace, commands and scripts before enabling the hook manually. Changes to declared scripts require another review. Check external dependencies separately.

## Require confirmation for a command {#command-rules}

To request confirmation before `git push` in one project, add this rule to `.umeko/command-rules.json` in that project. If the file exists, append the object to the existing array and keep the other rules.

```json
[
  {"pattern": ["git", "push"], "decision": "ask"}
]
```

The next command reads the saved rules. Matching uses the command and argument prefix. Built-in checks for dangerous operations run first. For ordinary commands, forbid takes precedence over ask, then allow. Rules cover only matching commands. See [command rules](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/command-rules.md) for scope.
