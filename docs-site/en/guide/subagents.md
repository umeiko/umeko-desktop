# Delegate to subagents {#delegate-to-subagents}

Ask the main agent to delegate independent parts of a task: review separate modules, check tests, or gather information, then combine their findings.

> Delegate to two subagents: one should review sign-in, the other error handling. Keep both read-only for now, then summarize their findings and recommendations.

## Follow their work {#follow-their-work}

Click a task card in the main chat or choose a running subagent from the top-right activity menu. Its side pane shows messages, thinking and tool calls. The task keeps running when you close the pane.

[![Subagent side pane and message queue](/images/subagents-en.png)](/images/subagents-en.png)

*Select a task card in the main chat to inspect its independent context. Follow-ups enter that subagent's own queue.*

Each pane has its own input, draft, attachments and queue. **Enter** queues by default. **Ctrl+S** sends immediately. Stop interrupts only that subagent. Finished tasks can continue while their native context files and configured models are available.

## Session subagents versus Super Agents {#session-subagents-versus-global-agents}

To run two checks at a time, set **Settings → Local & Environment → Limit concurrent subagents** to 2. Additional tasks wait for a free slot. Super Agents have a separate limit.

| Type | Purpose |
| --- | --- |
| Session subagents | Helpers delegated by the main agent for the current task |
| Super Agent Widget | Persistent coordinators with user-configured roles, models and conversation links |

Session delegation runs through the community package `@gotgenes/pi-subagents`. Umeko adapts its display and interaction. Concurrency has no default cap, and concurrency limits you set in the community package apply as configured. More concurrent agents use more model resources, so run as many as the task needs.

Open Super Agent from Widgets at the bottom-right of chat. It keeps up to 16 agents, with 4 running concurrently. Use `super_agent` to list, create or delete Super Agents and exchange messages with ordinary sessions. Closing its page keeps agents running. Disabling the Widget stops them.

## Get better results {#get-better-results}

Subagents inherit the current model by default. To assign another model, first verify its alias in [model mappings](./providers#network-and-model-settings). For a configured `team-review` alias, try this request.

> Have one subagent use `umeko/team-review` to check the requirements for gaps. Have another use the current model to review tests. Both should work read-only and report file paths, evidence and uncertainties. Combine the results once both finish.

Ask the main agent to use `models.list` to verify names after a model change. Check that every selected account can process the project data.

Give each helper a clear scope, expected output and file-editing policy. Concurrent edits to the same files can conflict. Assign independent areas and let the main agent perform final validation.

When both the visible desktop pet and Super Agent are enabled, the automatically linked floating assistant takes one Super Agent slot. See [scheduled summaries](./widgets#review-and-schedule), [messaging](../messaging/overview) and [desktop pets](./desktop-pet).

## Isolate edits in a Git worktree {#worktrees}

In a regular local Git project, open **Settings → Permissions & Tools** and enable automatic Git worktrees for agents. This is off by default. Tell the Super Agent which assignments allow writes and which are read-only. Write tasks start from the current commit, so uncommitted changes in the original folder are absent.

After a successful reply and task completion, the host saves the task branch and attempts a merge. If there is a conflict, open the retained worktree from the request record to inspect the diff. Cowork and its subagents use their bound directory.
