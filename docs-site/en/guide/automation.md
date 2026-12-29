# Browser and desktop control {#automation}

**Settings → Computer Use** has separate controls for the browser and Umeko CUA. Start in an ordinary local chat using embedded Pi. Remote workspaces, Cowork, subagents, safe mode and the Windows sandbox do not expose these interactive controls.

| Task | Capability | What the agent can inspect |
| --- | --- | --- |
| Compare pages, read a table, save a screenshot | Built-in browser with `browser_use` | Tabs, page text, controls and selected screenshots |
| Operate an installed application or inspect a dialog | Desktop control with `computer_use` | App windows, accessible controls and requested screen captures |

[![Computer Use settings with separate controls for desktop and browser](/images/computer-use-en.png)](/images/computer-use-en.png)

## Try the built-in browser {#browser}

1. Choose the built-in web preview under General and enable browser control in Computer Use. Browser control works independently of CUA. If the web component is unavailable, follow the platform instructions and restart.
2. For research, turn on read-only mode. It permits navigation, tab switching, reading and scrolling. It blocks page clicks, typing and form submission.
3. Send Umeko two public HTTP or HTTPS addresses and a comparison request. The first action asks for permission for this conversation. The example below shows two sample tabs and a new tab.

> Compare these release notes. List new features and compatibility changes with sources. Widen the sidebar or scroll horizontally if the table is cut off. Capture just the compatibility table as a PNG and tell me the file path.

[![Built-in browser with several tabs and the tab context menu](/images/browser-en.png)](/images/browser-en.png)

You can request a viewport, full page, element or rectangular region. Full-page capture scrolls and restores the original position, so fixed headers can repeat. For a slow page, ask the agent to wait for the target text before reading again. For HTTP errors, check the status, final URL and existing tabs.

## Try a desktop window {#desktop}

Check CUA under Computer Use. Install it if prompted, enable it for new local chats and start one. macOS may require Accessibility and Screen Recording permissions. Supported controls vary by platform.

Open a blank text editor. Try this task without saving a file.

> Find the blank editor I just opened. Type “Wednesday meeting” and “Confirm agenda” on separate lines. Read the result back and leave the window open. Do not save or send anything.

Watch the target window, control indicator and result. After a window changes, ask the agent to inspect controls again before another click. If it cannot start, check the component and operating system permissions.

## Take back control {#stop}

- Each chat has its own tabs. Browser actions continue in the background when you switch chats. Return to the original chat to check progress.
- Browser permission belongs to the conversation and survives restarts. Right-click a tab to stop browser control and revoke that permission. Disabling browser control revokes all browser grants.
- Desktop control asks on first use by default. Use **Stop** on the control indicator, then check the current state. Completed actions are not undone.
- Page content, diagnostics and screenshots may reach the selected model. Close unrelated windows first. Enter passwords, verification codes and payment information yourself.

See the [tool reference](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/computer-use.md) for supported operations and examples.
