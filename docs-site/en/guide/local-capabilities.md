# Local capabilities {#local-capabilities}

Open **Settings → Local & Environment → Local capabilities** and choose **Manage**. Search for the task, such as OCR, speech, translation or database access. The catalog depends on your operating system, CPU and distribution.

[![Local capability categories, search, component status and storage controls](/images/capabilities-en.png)](/images/capabilities-en.png)

Search for **Qwen3-TTS** or **Mandarin** under Speech. New Haidass Qwen3-TTS installations use Yanami Anna (Mandarin) by default. The original voice remains available as an optional download. Upgrades keep your selected voice. To switch, deploy the Mandarin voice and select it in Multimodal → Speech generation.

## From download to first use {#install}

1. Open a package and check its engine, weights, versions and sizes. The engine runs the model. Weights supply model data. Start with required components and add voices or other optional items later.
2. Download the components. For an offline computer, use the component’s release link on a connected device and import the matching file. Keep the original archive intact. Check the target platform and version. The manager verifies file size and SHA-256.
3. **If you see Install provider**, use it to configure the account and refresh models. Check the selected account, model and switches in [multimodal settings](/en/guide/media). A completed download only confirms that particular component is ready.
4. Try a non-sensitive screenshot or short test recording. For [computer use](/en/guide/automation), start a new local chat after installing CUA.

At startup Umeko may prepare speech recognition and engines for enabled [remote workspaces](/en/guide/remote) in the background. Speech provider setup waits for idle time and preserves existing provider choices. You can reinstall required components here after removing them manually.

## Move the library to another drive {#move}

Check the storage location at the bottom. To move existing files and free disk space, choose the **migration** option.

1. Pick an empty folder with sufficient space. Confirm both paths. The files temporarily exist in both places during migration.
2. If providers are active, choose to migrate when idle to finish existing calls. Stopping them immediately can discard unfinished results.
3. Keep Umeko running. You can close the manager and reopen it to check progress. After copying and verification, Umeko switches paths and cleans up the old files. Wait for completion before checking free space.

Switching to an existing directory reconnects a library. Restoring the default selects the original location. Both leave files in place. Ask the agent to look up paths again after a switch.

## Stop, uninstall or delete {#remove}

| Action | Effect |
| --- | --- |
| Stop use | Interrupted calls stop and loaded resources are released. Accounts and files stay in place and can load again |
| Uninstall provider | Removes the account configured by the manager. Downloads can be reused |
| Delete component | Removes the selected installation files. Dependent capabilities may need another download |

If an action is unavailable, read the reason under the button. Retry interrupted downloads from the same entry to resume where the server allows it. For verification errors, check the original release file and version. Renaming a different build cannot resolve a checksum mismatch.
