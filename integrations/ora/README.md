# Umeko for Ora on Windows

This Agent plugin connects Ora Desktop 0.7.0 to the same Windows user's running
Umeko Desktop. Umeko supplies the model, credentials, tools, and Pi sessions.

1. Extract the Windows x64 Umeko Desktop archive from the release that includes
   this plugin. Add the directory containing `Umeko-cli.exe` to the current
   user's PATH and restart Ora to refresh its environment.
2. Open Umeko Desktop and configure a model there. Start Ora under the same
   Windows account and use the same Umeko data profile.
3. In Ora, open Settings from the account button, then go to Plugins, Manage
   plugins, and Import plugin. Import the `.orax` file.
4. Pick a local workspace. In the composer's model menu, choose **Umeko** under
   Agent. The model list comes from the running Umeko Desktop. Choose an alias
   before sending, or use Umeko's current default.

This preview supports text sessions. Ora must send an empty ACP `mcpServers`
list, so use an Ora profile without configured MCP plugins for this preview.
Umeko's own MCP configuration still applies. The in-session model and thinking
options come from Umeko. If Ora reports that the local host is unavailable, open
Umeko Desktop and retry.

## Build

From the Umeko checkout, run
`python scripts/ora_plugin.py --output release-assets`. The packager uses the
pinned Deno npm package through the project's Node.js toolchain. The Windows
release build runs the same packager and attaches the `.orax` and its SHA-256
file.
