# Projects & conversations {#projects-conversations}

## Organize by project {#organize-by-project}

Use **Ctrl+N** to start a chat or **Ctrl+K** to search message text in the current conversation, current project or all projects. For example, search for “acceptance criteria”, filter to user messages and set the start date in `YYYY-MM-DD` format. Cowork has a separate search scope. See [remote environments](./remote) for remote directories and files.

A project in the sidebar points to a real working directory and can contain independent conversations. Drop a folder to add or reopen it. Right-click projects or conversations to rename, pin or archive them. Archive moves a project or chat into the archive, where it can be restored. Delete permanently removes chat history, attachment copies, child-agent records and caches after confirmation. Deleting a project includes all its chats, including archived ones. The working directory and source files remain. Stop any running tasks first.

Drop a Pi `.jsonl` file on a project or one of its chat rows to import it there. Dropping on empty sidebar space imports an ungrouped chat. Import validates the format, version and branch references before publishing a copy with a new session ID. Invalid files produce an explanation dialog. The original file remains unchanged. Chats hidden by older project-removal behavior are available in the archive.

Drag the sidebar edge to resize it, or use **Ctrl+B** to collapse and restore it. Switching chats shows a loading tip before native history arrives. Drafts, attachments and reading positions are retained separately.

## Understand task states {#understand-task-states}

A long command can keep running in the background. Open **Background tasks** to check its directory and details before stopping the process. If a test run returns a command session ID after several seconds, ask the agent to read its output and exit code before starting a second run.

A running indicator means the task is still working. A green unread mark indicates a background conversation finished and has not been viewed. Thinking, tool calls and replies appear separately. Expand their headings for details. The thinking section appears when the model returns reasoning.

[![Expanded thinking and tool records](/images/process-en.png)](/images/process-en.png)

*Expand Thinking process and the operations summary to inspect reasoning and tool results separately.*

Each tool record shows the result of that one operation. The final reply tells you whether the task is done. When a tool fails, inspect its result or the request details before retrying or changing the request.

## Queue and steer {#queue-and-steer}

When idle, press **Enter** to send. While busy, **Settings → General → Sending messages while a task runs** controls Enter. **Ctrl+S** sends immediately and stops the current output. An empty composer can promote the first queued message.

| Option | Delivery |
| --- | --- |
| Send after the whole task (default) | Queue a follow-up for when the current task ends |
| Insert after the current round of tool calls | Wait for all current tools or the current text segment to finish before the next model request. Side chat waits for the whole task. |
| Send now and stop the current output | Interrupt with a correction such as “Stop, that is the wrong folder.” |

Edit, remove or promote queued messages. Drag files or paste images into your draft. Reading older messages pauses automatic following. Scroll to the bottom to resume it.

## Side questions, branches and file review {#side-and-branch}

For a quick question, a different approach or a file check, choose the action that matches your goal.

| Goal | Action | What is retained |
| --- | --- | --- |
| Ask a quick question | In a supported chat type `/btw Why does the test need a local port?` or press `Ctrl+;` | The side history stays separate. Hiding the pane lets the answer finish. |
| Try another approach | Select **Branch** in a regular Pi chat or branch from a specific message | A new conversation inherits the history up to that point. The original remains. Branching alone does not copy project files. |
| Check recent edits | Click the file summary under the reply and open the review | [Change review](./widgets#review-and-schedule) shows differences and local checkpoints. Stopping a task leaves existing edits in place. |

A running regular session can branch from the latest complete history on disk. An in-progress tool call may be missing. External Pi and read-only history cannot branch.

## Context and compaction {#context-and-compaction}

The ring beside the model shows context usage. Click it while idle to compact manually. Automatic compaction follows Pi settings. Compaction replaces earlier content with a summary so the conversation can continue within the model's context window. Save important constraints in project files.

To choose a different summary model, open the ring and click **Choose compaction model**. Search by provider or model. The choice applies to this node. Select **Follow main chat** to restore the default. Check whether you can share this history with the selected model. It can include file contents and tool output.

If the server already rejects the entire context, retrying the same request can fail again. See [recovering a long conversation](../troubleshooting#repair).

## Closing and notifications {#closing-and-notifications}

**Settings → General → Automatically resume interrupted tasks on reopen** is on by default. Check the original chat after restarting before sending a task again. Pending tool approvals reopen the conversation and still need your decision.

Closing the main window hides it in the system tray while tasks continue. Right-click the tray avatar and choose **Exit** to quit. On desktops without a tray, the app minimizes to the taskbar.

Tasks finishing while hidden or minimized send a system notification. Foreground tasks lasting over three minutes also notify. Click a notification to return to its conversation. Sounds, Do Not Disturb and notification history follow Windows, macOS or Linux desktop settings.

## Long-term memory (QuoteMem) {#quotemem}

Compaction manages the current context. To reuse preferences across chats, configure [long-term memory](./memory). In a chat with memory enabled, hover over your message and open **Memory system** to see recalls or a forget receipt. Answer clarifying questions in the same chat. Forgetting leaves the original chat intact.
