# In-app updates

In **Settings → About**, check for a stable release and click **下载新版本**. Umeko keeps the upstream release checks and downloader: it selects the archive for the running operating system and CPU, saves it to **Downloads/Umeko**, and checks the exact byte count and GitHub asset SHA-256 digest. The action then changes to **安装新版本**; the sidebar update badge opens the same installation confirmation. Installation becomes available once the checksum matches. Downloading can be cancelled.

Click **安装新版本**, then **停止并安装**. This stops all agents, saves the existing history and settings, and closes the main application after the independent installer and its worker have reported that they are ready. Unfinished agent requests must be started again after updating. Cancelling the confirmation leaves all work running.

The installer shows a separate working Yanami pixel bust during installation, then a short-haired smiling thumbs-up bust on completion. It checks SHA-256 again, extracts the archive into a sibling staging directory, validates the version, OS, CPU and required runtime files, and replaces the whole portable application directory. Extraction rejects unsafe paths, escaping links and writes through symlinks. The old directory is temporarily retained beside the installation as `<application-directory>.previous-<id>`. Replacement errors restore the old directory. If automatic restoration fails, the error identifies the backup location.

When installation completes, click **启动**. The installer starts the new executable and exits. A failed launch leaves the completion window open so it can be retried. Cleanup starts once the new application's main window has loaded and its event loop is handling events. A background worker removes recognized backups of this installation, the downloaded package, completed installer caches and abandoned staging directories. It also removes older release archives for the same edition and platform in Downloads/Umeko, including files left by earlier updater versions. Newer releases, other editions/platforms, unrelated files, directory links, and an installed package that has since been modified are preserved.

Abandoned partial downloads and failed installer jobs (including `job.json.log`) are retained for seven days since their last activity, then reclaimed on a later successful startup. Active workers, live installers and recent paused downloads are preserved. Busy files are retained, with their small task receipts, for the next successful startup to retry. Cleanup shares the installation lock and claims the download lock before removing stale parts. All filesystem work and checksum verification run outside the Qt GUI process.

Updates require a writable portable application directory and parent directory. Source checkouts can check and download releases and update their source with Git. The installer runs with your user permissions and leaves application data outside the bundle untouched. During installation, allow temporary disk space for the downloaded archive, an independent copy of the existing app, the unpacked replacement and the rollback copy.

## Architecture and packaging

The installer is an independent process started from a complete copy of the current application outside its installation directory. It uses the app's bundled Python, Qt libraries and Node.js. `--install-update <job.json>` enters installer mode before any controller, agent, provider or API server is created.

`app/update.py` hosts the updater. It uses `runtime/update-engine.mjs`, `app/qml/Installer.qml` and `app/icons/yanami-installer.png`. The parent records a committed handoff only after the helper emits readiness. Without that commit, or after cancellation, the worker cannot install even if the parent later exits. It waits up to two minutes for the parent, and a per-destination lock prevents concurrent replacement.

Keep the updater engine in release resources. Keep the `Umeko/` directory in the release archive, or `Umeko.app` on macOS. Build metadata and the complete bundled Node.js must be present in replacement packages.

## Verification

Run `node --test tests/update-engine.test.mjs` in either repository. It covers archive selection, streamed download verification, checksum sidecars, ZIP/TAR installation, symlink preservation, unsafe paths, changed packages, wrong versions, missing runtime files, failed replacement rollback, helper isolation, cancelled/uncommitted handoffs, post-launch cleanup, historical residue, and retention of active/failed work and unrelated files.

Run `python -m unittest discover -s tests -p 'test_*.py'`, `python tests/about_ui_smoke.py` and `python tests/installer_ui_smoke.py`. Use the project environment and an isolated/offscreen desktop as described in the build guide. Cross-platform CI runs the engine and installer UI tests. A packaged-app update on each OS additionally exercises its filesystem permissions, process locks and unsigned-app launch behavior.

## System tray

Closing the main window hides it in the system tray; agents, providers and the API proxy continue running. A Yanami avatar remains in the notification area, and a desktop notification explains that the app is still running. Click the avatar, click the notification, or choose **打开 Umeko** from its right-click menu to restore the window. Choose **退出** from that menu to stop agents, save state and exit. Explicit updater and operating-system quit requests still exit normally. The standalone installer has no tray behavior. On desktops without a system tray the close button minimizes to the taskbar so the running app remains accessible.
