# CLI & ACP {#cli-acp}

Use the CLI to work in a terminal, or connect to Umeko from an editor over ACP. The desktop, terminal and editor share regular Pi sessions, providers and model mappings when they use the same OS account and data directory. The launcher starts the desktop host in the background when needed.

## CLI (experimental) {#cli}

### Add the CLI to PATH {#add-cli-to-path}

1. Install a desktop package that includes the CLI. On Windows, install the MSI or extract the complete ZIP. On macOS, drag `Umeko.app` to Applications.
2. Open **Settings → Local & Environment**. In the **CLI and ACP** card, click **Add CLI to PATH**.
3. Close and reopen your terminal. Check the CLI with the command below, then go to your project directory to start a chat or open the desktop.

[![CLI and ACP in a Windows source checkout](/images/cli-path-en.png)](/images/cli-path-en.png)

This Windows source checkout has no packaged launcher, so the button is disabled. From a Windows checkout, run `.\setup.ps1` and use the virtual environment for the CLI. On macOS and Linux, run `bash setup.sh` and use the repository’s `./umeko`. The table below covers packaged apps.

```powershell
& .\.venv\Scripts\python.exe .\main.py --umeko-cli --help
```

| Platform | Launcher in the package | Check | Start a chat | Open the desktop |
| --- | --- | --- | --- | --- |
| Windows | `Umeko-cli.exe` next to `Umeko.exe` | `Umeko-cli.exe --help` | `Umeko-cli.exe` | `Umeko-cli.exe desktop` |
| macOS | `Umeko.app/Contents/Resources/umeko` | `umeko --help` | `umeko` | `umeko desktop` |
| Linux | `umeko` next to `Umeko` | `umeko --help` | `umeko` | `umeko desktop` |

On Windows, the button updates your user PATH. On macOS and Linux, it updates your shell's user configuration. If you move the app, launch it from the new location and click **Add CLI to PATH** again.

### Common commands {#cli-commands}

The examples below use `umeko`. On Windows, substitute `Umeko-cli.exe`.

| Command | What it does |
| --- | --- |
| `umeko` or `umeko chat` | Start an interactive chat in the current directory. Use `--cwd` to choose a different directory |
| `umeko desktop` | Open the desktop window for the same profile |
| `umeko session list` | List resumable Pi sessions and their working directories |
| `umeko chat --resume <session ID>` | Resume a session in its saved working directory |
| `umeko chat --model <alias> --effort <level>` | Choose a model and thinking level for the session |

Type `/` in chat to open the command menu. Use `/models` to find or switch models, set thinking levels and add providers. Use `/compact [instructions]` to request context compaction. The request queues when the session is busy. Press **Enter** to queue a follow-up, **Ctrl+S** to steer the active turn, **Ctrl+B** to view read-only subagent status, and **Ctrl+O** to expand thinking and tool details.

### Manage providers from the terminal {#cli-providers}

- Run `umeko provider list` to view your configured accounts.
- Run `umeko provider save <config.json>` to save an OpenAI-compatible or Anthropic API provider. Set `keyEnv` to the name of an environment variable that holds the key.
- Run `umeko provider install <plugin.zip>` to import a ZIP and get its account ID, then `umeko provider config <id> <config.json>` to update plugin settings. Sign in to the plugin from the desktop app.

See the [full CLI reference (Chinese)](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/cli-acp.md) for manual PATH setup, source launch commands and a provider JSON example.

## ACP integration (experimental) {#acp}

Add a custom Agent in an editor that supports Agent Client Protocol. Use a local subprocess (stdio). Set the command to the absolute path to the Umeko CLI and pass the `acp` argument. This example uses the macOS app bundle. Use the configuration format your editor expects.

```json
{
  "command": "/Applications/Umeko.app/Contents/Resources/umeko",
  "args": ["acp"]
}
```

On Windows, point to `Umeko-cli.exe` in the installation folder. On Linux, point to the lowercase `umeko` launcher. If you set `UMEKO_DATA_DIR`, use the same value in the editor and the desktop app to share sessions. Both use the default profile when unset.

Umeko exposes ACP v1 over stdio. The adapter can create, list and resume sessions, stream text, thinking and tool updates, cancel a turn, set the model and thinking level, and handle approval prompts. Prompts currently accept text. Use an absolute `cwd` and the original working directory when resuming a session. Pass `[]` for `mcpServers`. See the [ACP v1 specification](https://agentclientprotocol.com/protocol/v1/overview).

If the editor cannot launch the Agent, run `--help` with the same executable and confirm that it lists `acp`. For an empty session list, check that both the editor and desktop app use the same OS account and data directory.
