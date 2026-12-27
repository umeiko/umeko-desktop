Open **Web browser** in the Widget menu beside the composer, or click a delivered URL card. With automatic opening enabled, a new successful `submit_to_chatbox` event with an HTTP(S) URL in the active session expands the pane. History replay, background sessions, ordinary assistant text and other tools leave it closed.

Use **+** to create a tab. New deliveries open separate tabs, reusing an empty tab when possible. An address already open in another tab selects it. Submitting the current address reloads it. The address bar and navigation buttons act only on the selected tab. Each visited tab owns its Qt WebView and keeps its navigation history, scroll position and form contents. The page supplies its icon through a declared icon link or the site's `/favicon.ico`. If neither can be read the tab shows a globe.

Use the arrows to reach tabs in a narrow pane. Click a tab's **×** or middle-click the tab to close it. The browser holds up to 16 tabs. Closing the last tab, dismissing the pane, replacing it with another Widget or switching sessions releases the views. URL cards also support opening in the default system browser, copying the URL and attaching it to the current chat without losing the draft. Attachment chips keep their URLs when sent or restored from history.

**Settings → General** controls automatic opening after submission and whether webpages use the embedded preview or the system default browser. These preferences apply to both HTTP(S) URLs and local HTML files. With automatic opening off, deliveries stay in chat and clicking a card opens them. The external-browser option skips WebView creation immediately and skips native WebView initialization on the next startup, which helps on machines where WebView2 crashes. After switching back to embedded preview, restart Umeko to use it. Markdown, text and source-code previews use the native document pane in both modes. Agents can inspect `settings.get` and partially update `desktop.configure`; see `runtime/umeko-docs/settings.md`.

## Browser control

In **Settings → Computer use → Browser control**, let the assistant interact with HTTP(S) pages in Umeko’s built-in browser. For example, open a page and ask the assistant to summarize the visible results or fill a search field. The setting defaults to on. It requires the embedded web preview, independently of the desktop CUA installation and system accessibility or recording permissions.

Only interactive local main chats using the bundled Pi can use `browser_use`. It cannot control the system browser or local files. ACP, terminal, remote workspaces, external Pi, IM, Cowork, side chats, subagents, Super Agents, plugin sessions, safe mode and sandbox sessions are excluded.

The first request in each session asks for permission, even if automatic desktop control is enabled. Tab URLs, titles and page content may reach the selected model, including content from signed-in pages. **Read-only mode** allows opening and switching tabs, navigating, reading and scrolling. With read-only mode off, each click, text entry, selection or key press still requires separate confirmation. Enter passwords, verification codes and payment details yourself.

An **AI** badge marks each tab used during this turn. The solid badge identifies the latest target. On a marked page, the colored border and virtual pointer remain visible between actions. Switching to an untouched tab hides both. The pointer never moves your system cursor. All indicators clear when the turn ends or you stop control.

While the assistant is using a page, choose **Stop** in the browser bar to revoke access. Declining either prompt or turning off Browser control also revokes access. The assistant must stop using the browser for that turn. Stopping cannot undo actions already completed. A later request needs fresh permission.

The tool uses the current tab’s visible text and element references from a fresh snapshot. It does not accept arbitrary scripts or selectors. For the action list, see [the built-in computer use guide](../runtime/umeko-docs/computer-use.md).

## Tab and preview behavior

Right-click a tab to close it, close other tabs, or close tabs to its left or right. Opening this menu preserves the current tab. The first click in the address bar selects the URL. Click again to place the caret, double-click a word or drag to select text. Cut, copy, paste and select all are available from the address menu. Escape restores the current URL.

Web pages keep their own context menus and the native browser's default actions. Text and code previews offer copy, select all and attach to chat.

`PidMotion` controls the panel width, including closing to zero. The native view is hidden during motion and while a modal overlay is displayed. It stays alive during ordinary navigation and overlays, keeping back/forward history, and is destroyed when dismissed or when the session changes.

On Linux the base package carries only the small Qt WebView frontend. The WebEngine backend, renderer helper, resources and Qt dependencies are a separate, pinned ZIP. `runtime/webview-component.json` identifies its immutable resource tag, size and SHA-256. Umeko installs the component in a per-user directory and validates its Qt version before loading it at startup. Source development can override that directory with `UMEKO_WEBVIEW_COMPONENT_DIR`.

When a URL is submitted on Linux without the engine, the submit tool's response carries the component instructions: the official release page, direct ZIP URL, checksum, destination and activation JSON. The Agent verifies the ZIP and installs it with its existing tools. The user restarts Umeko when convenient, so running Agent work continues uninterrupted.

Build the component with `python scripts/webview_package.py --qt-root /path/to/Qt/6.10.2/gcc_64 --engine release-assets/webview --registry runtime/webview-component.json`. Update the pinned registry when the resource tag changes. This component has its own resource release. The application updater skips resource releases.

The build stages the WebView frontend files from the checksum-verified matching PySide wheel; the full PySide Addons distribution is not needed. The tray listens to the main window only, so the global event filter never wraps transient Chromium objects.

The same panel shows local Markdown, source code and plain-text artifacts through `DocumentSurface.qml` and the bounded background `DocumentPreview` reader. This mode works without WebView and the Linux component. A shared left divider resizes web/document previews directly, and opening/closing uses PID motion. First focus on the web address field selects its entire URL. See `chatbox-media.md` for limits, cancellation and fallback behavior.
