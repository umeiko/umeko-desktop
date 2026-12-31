# Install & update {#install-update}

## Download the app {#choose-an-edition}

Check your OS and processor first. On Windows, choose the MSI for a managed installation or the ZIP to run and update in a writable folder. **Source code** archives require a development environment.

Choose the asset that matches your operating system and CPU from [Umeko Desktop Releases](https://github.com/umeiko/umeko-desktop/releases/latest).

## Install on your platform {#install-on-your-platform}

| Platform | Steps |
| --- | --- |
| Windows x64 installer | Run the MSI with administrator privileges and open Umeko from the Start menu. To update, quit Umeko and run the new MSI. Uninstall via Installed apps in Windows Settings. |
| Windows x64 portable | Extract the complete ZIP into a writable directory and run `Umeko.exe` from it. Keep the accompanying files in place. In-app updates are supported. |
| macOS Apple Silicon / Intel (when offered) | Open the matching DMG and drag the app into Applications, or use a complete ZIP. Packages are not notarized. First launch may need confirmation in system Privacy & Security settings. |
| Linux x64 | Extract the complete `tar.gz` and run `Umeko` in a graphical desktop. Keep its libraries, plugins and runtimes together. |

Linux needs desktop Qt platform dependencies and a working keyring. See [Troubleshooting](../troubleshooting#linux-input-methods) for input methods. Packaged apps include Pi, Node.js/npm, search binaries and the matching runtimes.

## Set up the CLI {#install-cli}

Open **Settings → Local & Environment** and click **Add CLI to PATH** in the **CLI and ACP** card. Then reopen your terminal. The Windows launcher is `Umeko-cli.exe`. On macOS and Linux, run `umeko`. See [the setup screenshot and platform commands](../guide/cli-acp#add-cli-to-path).

## Update inside the app {#update-inside-the-app}

**Windows MSI** shows update notifications. Quit Umeko and run the new MSI. Windows Installer detects and upgrades earlier MSI installations in the same product family. Settings and sessions stay outside the installation folder. A portable ZIP folder remains separate.

For missing or damaged application files, select Umeko in **Control Panel → Programs and Features** and look for **Repair**. You can also quit Umeko and run `msiexec /fa "full path to the original.msi"` in an elevated terminal. Use the exact MSI that installed this version. This reinstalls application files and cannot recover deleted conversations.

If your organization runs an [update gateway](https://github.com/umeiko/umeko-desktop/tree/main/update-gateway), enter the root URL supplied by the administrator as the third-party update channel. Append `/downloads/` to open the public download page. Windows links stay at `/downloads/windows-x64/latest.msi` and `/downloads/windows-x64/latest.zip`.

**Windows portable, macOS and Linux** can update in the app.

1. Open **Settings → About & Updates**, check for a stable release and download it. The downloader follows the system proxy and checks the size and SHA-256.
2. After verification, click **Install new version** and confirm **Stop and install**. All agents stop, the main window closes, and the separate installer takes over.
3. Launch the new version and check [automatic resumption](../guide/conversations#closing-and-notifications) before repeating an interrupted task.

The application directory and its parent need to be writable, with room for downloads, extraction and backups. The previous installation stays beside the app as a `.previous-…` backup. User data lives outside the bundle. Source checkouts you maintain yourself update through Git.

## Release and Preview channels {#release-and-preview-channels}

The in-app Preview channel prepares a local source environment. Any Windows preview ZIP or MSI listed separately on GitHub is a prebuilt package. Check its commit when comparing features.

Umeko offers **Release** and **Preview** under **Settings → About & Updates → Update channel**. You can switch in packaged Windows, macOS and Linux apps and in source checkouts managed by this feature. Update ordinary source checkouts with Git. The app shows a hint there.

Release uses published stable packages. Preview runs the latest official `main`, including unreleased changes, and is less stable. Before the first switch, wait for tasks to finish, exit the app, and back up the profile described below and your project files. Both channels share one set of settings. Preview may write settings an older Release cannot read. Restore your backup when you need the old configuration back.

Choosing Preview checks Git, Python 3.10+ with `venv`, Node.js 22.19+ with npm, the platform setup shell, at least 2 GiB of free space and access to the official repository. After you review the result and confirm, the app clones `https://github.com/umeiko/umeko-desktop.git` into a dedicated Preview source directory under the profile and runs its `setup.ps1` or `setup.sh`, showing progress with a cancel option. If preparation fails or you cancel, Umeko stays on Release. Failed dependency setup can be retried.

After success, channel state is stored separately from `settings.json`. From then on, starting the retained Release application launches `main.py` directly with Preview's virtual-environment Python, bypassing the source launcher, which prefers a packaged `dist` build.

Preview's **Check for updates** fetches official commits and shows the current → target commit and commit summary. After confirmation, it fast-forwards to that target. If it finds local modifications, staged changes, untracked files that would be overwritten, an unexpected origin or diverged history, the update stops and keeps your work. Setup runs again when dependency inputs change. A failed setup stays pending for retry.

Returning to Release uses the retained original program and keeps the shared profile and settings, including settings Preview migrated. The Preview source is kept by default. You can choose to remove it: if Preview is running, removal happens after it exits and Release restarts. Removal covers only managed source and dependencies, keeps the source if it has local changes, and leaves profile data and settings in place.

If Preview cannot start, run the retained packaged executable with `--release-channel` to open Release directly, with settings and sessions intact. Examples: `Umeko.exe --release-channel` (Windows), `Umeko.app/Contents/MacOS/Umeko --release-channel` (macOS), or `./Umeko --release-channel` (Linux).

During preparation and updates, each network setting applies to its own tool. The app's npm registry, `.npmrc` and CA settings apply to npm. Model-provider proxies apply to model requests. Git and pip use their own configuration, proxy and CA settings, and the updater's system proxy is passed to preparation. The app uses only the endpoints you configure and leaves global configuration unchanged.

## Data and backups {#data-and-backups}

The default user data directory is `~/.umeko/desktop`.

`~` means your home directory. **Settings → Appearance → User data directory** opens the actual location. Startup options or environment overrides can change it. Wait for tasks to finish and exit the app before backing up the profile and project files.

Account keys use OS-protected storage. After copying a profile to another machine, sign in or enter the keys again.

Keep backups private. Plugins may store their own credentials, including IMBot pairings. Back up global Skills and custom resources outside the project separately. See [Local & Environment](../guide/local-capabilities) before moving downloaded engines or models.
