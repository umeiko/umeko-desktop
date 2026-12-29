# FAQ {#faq}

## Does Umeko include a model account or free credits? {#does-umeko-include-a-model-account-or-free-credits}

Umeko connects to the API or provider plugin you configure. It comes without a model account or credits. The provider determines access, subscription terms and charges.

## Is it the same instance as my system pi? {#is-it-the-same-instance-as-my-system-pi}

Regular chats use bundled Pi and [Umeko providers](./guide/providers) by default. To reuse a system `pi` installation, logins and models in `~/.pi`, open **Settings → Local & Environment → External Pi runtime**. Detect or specify the installation, pass the health check and enable it. Start a new External Pi chat. Regular chats can continue using bundled Pi.

For embedded Pi management, ask the agent to use `umeko_desktop` with `pi.run` to avoid installing into the system environment. See [extensions and MCP](./guide/skills).

## Why does the model not know a tool? {#why-does-the-model-not-know-a-tool}

Check the chat type and the **Tools & MCP** preset. Minimal and Standard can omit desktop tools. A newly installed session Widget also needs enabling in this chat. For table queries, check the conversation’s [Database](./guide/database) switch.

Check that its extension or Widget is installed and enabled, and that this conversation has not hidden the tool. Some capabilities are found through tool search or by reading Widget documentation on demand. After installing into the embedded Pi, wait for tasks to finish, then refresh or reload.

## Why is the app still running after I close it? {#why-is-the-app-still-running-after-i-close-it}

Close hides the window in the tray and background tasks keep running. Right-click the tray avatar and choose **Exit** to quit. Background completions notify according to system settings. See [Conversations & notifications](./guide/conversations).

## Do historical file cards preserve the files? {#do-historical-file-cards-preserve-the-files}

Cards store references and open the original file. If the original moves or is deleted, the card can no longer open it. Keep important artifacts in a stable project directory and back them up. See [Artifact previews](./guide/artifacts).

## Why is there a separate webpage component on Linux? {#why-is-there-a-separate-webpage-component-on-linux}

The full Qt WebEngine is distributed separately to keep the base package smaller. Embedded pages and some PDF previews use it. Markdown, code and text previews work right away. See the [component flow](./guide/artifacts#linux-webpage-component).

## Why can I add several accounts from one provider? {#why-can-i-add-several-accounts-from-one-provider}

Each Key can have its own alias, region, models and proxy. `Kimi(Work)` and `Kimi(2)` are separate account entries. Quota follows the upstream account each Key belongs to.

## Are Skills, plugins and MCP automatically sandboxed? {#are-skills-plugins-and-mcp-automatically-sandboxed}

Choosing a project directory does not restrict filesystem access. On supported Windows builds, check the isolation level in **Settings → Permissions & Tools → Windows command sandbox**. Blocking command network access requires elevated sandbox setup. For prompts on specific commands, see [command rules](./guide/skills#command-rules).

Pi extensions, local MCP processes, provider plugins and Widgets can run local code with your user permissions. Package validation and host permissions limit some operations. Hiding a tool only changes which tools the model sees. Install content from trusted sources.

## Where does my data go? {#where-does-my-data-go}

With a [model group](./guide/providers#model-groups), failover can send context to another provider. Transcription, text correction and long-term memory can each use a separate model. Review the destination and access of each service before processing sensitive material.

Configuration and native sessions are stored locally. Messages, tool results or file contents selected for inference are sent to your chosen provider. Third-party extensions may contact their own services.

## Why does the documentation differ from my app? {#why-does-the-documentation-differ-from-my-app}

These docs follow main, and stable Releases follow a little later. Check the version, commit and platform in **Settings → About & Updates**, then compare [Releases](https://github.com/umeiko/umeko-desktop/releases).
