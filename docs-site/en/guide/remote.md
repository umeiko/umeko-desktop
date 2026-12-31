# Remote workspaces over SSH {#remote}

When your source and build tools live on a server, point a chat at the remote directory. Verify that you have access and can sign in with OpenSSH from a local terminal. Target engines cover Linux and Windows on x64 and ARM64.

[![Adding a remote machine with password login from the project picker](/images/remote-en.png)](/images/remote-en.png)

## Connect to a host {#connect}

1. Click **+** next to **Projects** in the sidebar. In **Choose working directory**, select **Remote → Add machine**. Enter your remote login name followed by `@` and the machine’s IPv4 address, for example `alice@192.168.1.10`.
2. An explicit port overrides the SSH configuration. Leave it blank to use the configured value or the default of 22. For a jump host, configure `ProxyJump` in your local OpenSSH configuration.
3. For password-only servers, choose **Use password or drag an SSH key** → **Password** and leave **Also set up passwordless SSH key login** unchecked. Umeko will neither generate a key pair nor install a public key.
4. Check the connection status and select an existing project directory on the server. Start with a read-only request.

> Report the hostname, current directory, Git branch and uncommitted files. Leave files and dependencies unchanged.

You can add multiple machines. For each project, choose a machine and then a directory. Multiple projects can use different directories on the same machine. Select **Manage machines** to test connections. Expand a machine to see connection details, sign in again or remove the saved connection. Files on the server are kept.

Umeko keeps the password in memory for reconnects until you quit. After restarting, select **Enter password** beside the saved host. Use **Sign in again** if your password changes. Interactive terminals prompt separately. The server must still allow the remote engine to be installed and run in your home directory.

When remote workspaces are enabled, Umeko prepares target engines in the background. Downloading them alone does not connect to a server. Use the remote engine manager to retry or import offline files. Turning the feature off keeps existing downloads.

## Know where files live {#location}

| Operation | Location |
| --- | --- |
| Workspace file operations, shell commands, terminal, Git and change review | Selected remote host |
| Model credentials, conversation history and metadata | Local computer |
| Upload or download | Specify both local and remote paths |

Try “Download `reports/summary.csv` from the remote project to my local Downloads folder. Keep the original and report both paths.” Use paths valid on each operating system. After switching projects, confirm the host and directory again before writing.

## Recover a connection {#reconnect}

- Check the OpenSSH executable and error under **Remote → Manage machines**. Test the same username, IP address and port in a terminal. Keep private key material out of chat.
- Wait for reconnection. Pending operations can resume. After a timeout, check remote processes, files and Git status before retrying to avoid duplicate work.
- Check whether local network sharing is enabled in **Settings → Local & Environment → Remote workspace settings**. To distinguish SSH issues from download problems, ask Umeko to use `remote_network` to report the current route and test an address you are authorized to reach.

See [remote commands, transfers and networking](https://github.com/umeiko/umeko-desktop/blob/main/runtime/umeko-docs/remote-environments.md) for tool details.
