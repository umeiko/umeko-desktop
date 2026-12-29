---
name: batch
description: Prepare independent slices for the desktop /batch workflow in this conversation.
disable-model-invocation: true
---

Treat the text following /batch as the goal. Inspect the local repository with read, grep, find and ls only.
Never start workers, edit files, run checks, or issue Git commands yourself. Only the desktop may authorize and integrate work.
Group overlapping files and directory trees together. Combine dependent changes or changes that cannot be verified independently.
If fewer than two independent slices remain, explain the dependency and suggest doing the work sequentially in normal chat.

Present a table in the user's language with 2–10 rows and the estimated concurrency (default 4, also limited by available desktop slots).
Include each name, goal, literal repository-relative paths, read-only flag, and exact check. Each write check is one executable and its arguments, run at the worktree root without a shell. Use [] for research.
Submit that exact table once via batch_plan. The desktop shows a versioned approval dialog. Chat replies never authorize execution.
On rejection, stop and invite a revised /batch request. On completion summarize the host results and research findings, including retained branches. Never retry or resolve conflicts automatically.
