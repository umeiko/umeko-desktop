"""Actual-host regressions; shared Python discovery runs once in Linux checks.

Run with the prepared desktop venv: python scripts/ci-native-tests.py.
Keep unittest module loading for terminal_widget's isolated POSIX PTY worker.
"""
import os
from pathlib import Path
import re
import sys
import threading

COMMON = [
    'tests.test_platform',
    'tests.test_gateway_cancellation',
    'tests.test_database',
    'tests.test_database_gateway',
    'tests.test_database_sources',
    'tests.test_database_widget',
    'tests.test_database_attachments',
    'tests.test_database_xls',
    'tests.test_database_documents',
    'tests.test_database_handshake',
    'tests.database_copy',
    'tests.test_database_knowledge',
    'tests.test_shared_daemon',
    'tests.test_data_location',
    'tests.test_pi_spool',
    'tests.test_pi_sessions_watchdog',
    'tests.test_gateway_stream_recovery',
    'tests.test_terminal_widget',
    'tests.test_terminal_hooks',
    'tests.test_skill_import',
    'tests.test_update',
    'tests.test_update_windows',
    'tests.test_update_cleanup',
    'tests.test_preview_source',
    'tests.test_native_core',
    # Keep the module entrypoint: load_tests isolates its Qt application.
    'tests.test_preview_channel',
]

WINDOWS = [
    'tests.test_windows_registry_environment',
    'tests.test_acp_http_faults',
    # Unique disposable Run value, guarded again by GITHUB_ACTIONS in the test.
    'tests.test_login_startup.WindowsCIRegistryTests',
    # Linux discovery cannot verify Windows QProcess cached/retiring cleanup.
    'tests.test_session_cache.SessionCacheTests.test_windows_cached_and_retiring_kernels_exit_on_app_close',
    'tests.test_windows_desktop_job',
    'tests.test_windows_startup',
    'tests.test_startup_performance',
    'tests.test_windows_command_host',
    'tests.test_session_scratch',
    'tests.test_runtime_paths',
    'tests.test_pi_management.NativeExtensionTests',
    'tests.test_windows_python_note',
    'tests.test_tool_history_layout',
    # Its module loader isolates Qt, including Windows CJK font coverage.
    'tests.test_preview_channel_ui',
    'tests.test_codearts_plugin_account.AccountTests.test_timeout_terminates_owned_launcher_tree',
    'tests.test_codearts_plugin_account.AccountTests.test_models_uses_direct_executable_and_private_trusted_directory',
    'tests.test_codearts_transport.TransportTests.test_broker_keepalive_peer_reset_closes_without_handler_traceback',
    'tests.test_desktop_plugins.DesktopPluginTests.test_terminal_worker_grants_the_composer_chat_and_executes_in_the_visible_pty',
        'tests.test_desktop_plugins.DesktopPluginTests.test_application_close_releases_default_scheduler_lock_before_returning',
    'tests.test_desktop_plugins.GitDemoTests.test_git_status_diff_stage_unstage_and_history_on_disposable_repository',
    'tests.test_pi.PiTests.test_all_native_tools_and_optional_extensions_reach_model_after_reload_and_resume',
    'tests.test_pi.PiTests.test_cowork_children_share_server_without_parent_mcp_tools',
    'tests.test_pi.PiTests.test_restored_child_keeps_its_mcp_tools_and_shares_the_connection',
    'tests.test_pi.PiTests.test_mcp_restore_keeps_unused_tool_and_resources',
    'tests.test_pi.PiTests.test_mcp_restore_refuses_revoked_saved_tool',
    'tests.test_pi.PiTests.test_second_mcp_restore_refuses_revoked_tool_in_written_context',
    'tests.test_pi.PiTests.test_legacy_mcp_restore_resolves_agent_name_case_insensitively',
    'tests.test_pi.PiTests.test_mcp_restore_without_saved_context_keeps_builtin_tools',
    'tests.test_pi.PiTests.test_old_record_keeps_tools_of_a_server_missing_at_first_restore',
    'tests.test_pi.PiTests.test_desktop_steering_interrupts_shell_and_preserves_followup',
    'tests.test_change_review.ReviewTests.test_empty_unchanged_long_lines_literal_names_and_symlinks',
]

UNIX = [
    'tests.test_skill_host.SkillHostTests.test_folder_delete_never_follows_asset_links',
]

NODE_HOST = [
    ('mcp-connection-pool', 'MCP children share a real stdio process and outlive the parent lease'),
    ('mcp-connection-pool', 'disposing a native Pi session releases only its MCP leases'),
    ('mcp-connection-pool', 'MCP shared clients cancel only the initiating child request'),
    ('mcp-connection-pool', 'MCP cwd and private config partition connections and roots'),
    ('mcp-connection-pool', 'MCP child resource tools only reach allowlisted servers'),
    ('mcp-connection-pool', 'MCP connections partition different project trust decisions'),
    ('mcp-connection-pool', 'MCP connections partition different transport definitions'),
    ('mcp-connection-pool', 'MCP children load only their own trusted project configuration'),
    ('mcp-connection-pool', 'MCP lease reconnect and sign-out preserve a sibling connection'),
    ('mcp-connection-pool', 'MCP getClient wait aborts when its lease ends'),
    ('mcp-connection-pool', 'MCP heterogeneous child permissions hide and refuse sibling-only tools'),
    ('windows-sandbox-mcp', 'Windows policy reconnects child-only servers after the primary closes'),
    ('background-jobs', 'a finished child releases its jobs and logs without affecting another session'),
    ('background-jobs', 'child disposal stops a running job and removes its populated log directory'),
    ('background-jobs', 'real background lifecycle: deadline, exit status, distinct files and byte cursors'),
    ('background-jobs', 'kill by job ID stops only its owned tree; session disposal leaves another manager alone'),
    ('package-install', 'cancellation terminates only the owned installer and its descendant'),
    ('package-install', 'real npm download/cache fallback finishes with a fully offline native Pi install'),
    ('conversation-search', 'literal CJK, quoted code, one/two characters and emoji use original visible text'),
    ('extension-metadata', 'real npm update probe uses the configured registry without installing the extension'),
    ('webview', 'URL submissions reuse the delivery protocol and guidance appears only when the component is missing'),
    ('update-cleanup', 'removeTreePaced deletes nested trees with read-only files in paced batches'),
    ('update-cleanup', 'removeTreePaced unlinks symlinks/junctions without deleting external target files'),
    ('update-cleanup', 'removeTreePaced preserves symlink target mode, skips failed ancestor ENOTEMPTY retries, and aborts during backoff'),
    ('update-cleanup', 'cleanupStartup aborts cleanly mid-sweep, releases lock, and resumes on next start'),
    ('update-cleanup', 'update-engine cleanup-startup responds to stdin abort and releases install lock'),
    ('update-engine', 'zip installs a staged payload and preserves an old-version backup'),
    ('update-engine', 'malicious paths and symlinks cannot escape or redirect extraction'),
    ('update-engine', 'replacement failure rolls back the existing directory'),
    ('update-engine', 'prepare copies the helper executable and runtime outside the install directory'),
    ('update-engine', 'an uncommitted or cancelled handoff never replaces the application'),
    ('update-engine', 'successful update cleanup removes the old bundle and downloaded package'),
    ('update-engine', 'real package installation keeps rollback files until post-launch cleanup'),
    ('update-engine', 'cleanup prunes historical packages only for the same edition and platform'),
    ('update-engine', 'failed, superseded, or concurrently installing updates do not trigger cleanup'),
    ('update-engine', 'cleanup keeps modified archives and never follows backup directory links'),
    ('update-engine', 'cleanup removes abandoned partials but preserves recent pauses and active downloads'),
    ('update-engine', 'cleanup bounds installer caches while retaining active jobs and recent failure logs'),
    ('update-engine', 'successful startup removes the package and old program as well as installer cache'),
    ('update-engine', 'installer launch without successful application startup keeps rollback and its receipt'),
    ('update-engine', 'first successful start removes legacy orphans, staging and stale partials only'),
    ('update-engine', 'cleanup refuses user-data overlap and receipts pointing outside updater folders'),
    ('update-engine', 'directory aliases cannot redirect cleanup into another directory'),
    ('update-engine', 'a locked old program is logged, retained and retried on the next successful start'),
    ('update-engine', 'partially removed installer cache retains its receipt for the next start'),
    ('update-engine', 'cleanup preserves a live installer even after replacement completed'),
    ('update-engine', 'cleanup receipts cannot override newer or other-edition backup metadata'),
    ('update-engine', 'recent partial-file writes survive cleanup even with an old cache directory'),
    ('update-engine', 'cleanup keeps another installation staging while its update lock is held'),
    ('update-engine', 'cleanup canonicalizes receipt aliases and still protects modified packages'),
    ('update-engine', 'cleanup retains recent or active temporary download jobs and reclaims abandoned ones'),
]
NODE_WINDOWS = [
    ('powershell-text-files', 'Windows PowerShell writes UTF-8 and appends using the existing file encoding'),
    ('powershell-script', 'PowerShell transports nested quotes and keeps Windows PowerShell errors as text'),
    ('powershell-script', 'Windows PowerShell 5.1 transports Pi scripts through the native command host'),
    ('powershell-script', 'PowerShell chooses a BOM script using the final Windows launcher argv length'),
    ('powershell-script', 'PowerShell command sessions delete a temporary script after killing the command'),
    ('background-jobs', 'Windows disposal after root exit accepts an empty tree'),
    ('background-jobs', 'Windows disposal after root exit reaps an orphaned writer'),
    ('background-jobs', 'Windows standalone disposal keeps logs if the host misses its three-second stop deadline'),
    ('background-jobs', 'child log deletion retries at shutdown after a Windows file handle closes'),
    ('subagent-retention', 'completed child retention uses short defaults and preserves saved overrides'),
    ('subagent-ui',
     'native child streams, repeated roles and more than four background agents, steering, stop, retained resume and cold native resume'),
    ('shell-snapshot', 'child commands reuse the parent capture across refresh and invalidation'),
    ('windows-command-host', 'Windows command host is shared by nine managers and stopping one leaves the rest alive'),
    ('windows-command-host', 'Windows command host crash reaps all trees and the next launch recreates the host'),
    ('windows-command-host', 'Windows command host isolates environment and unicode cwd and supports independent stdin'),
    ('windows-command-host', 'Windows command host falls back when the resident entry point cannot start'),
    ('windows-command-host', 'Windows command host exits when idle and the next command starts it lazily'),
    ('windows-command-host', 'Windows bridge graceful shutdown closes the live command host within one second'),
    ('windows-command-host', 'Windows command host starts a fresh process at idle exit and during shutdown'),
    ('windows-command-host', 'Windows command host forgets a stopped command after its deadline and still goes idle'),
    ('windows-command-host', 'Windows command host does not hold an idle Node child open'),
    ('shell-snapshot', 'Windows PATH puts a real executable before a conflicting Store alias'),
    ('shell-snapshot', 'Windows PowerShell receives expanded core paths in a clean working directory'),
    ('shell-snapshot', 'desktop registry values bypass the registry shell while preserving PATH and filtering'),
    ('shell-snapshot', 'starting another session preserves registry PATH history for explicit refresh'),
    ('shell-snapshot', 'a late registry probe cannot replace inherited PATH after invalidation'),
    ('shell-snapshot', 'a superseded registry failure cannot evict a successful explicit refresh'),
    ('shell-snapshot', 'a failed registry probe falls back once and retries on demand'),
    ('shell-snapshot', 'real Windows PowerShell registry reads preserve raw ExpandString and merge both hives'),
    ('write-tool', 'explicit ACP 936 preserves GBK and rejects unrepresentable emoji'),
    ('write-tool', 'ACP 936 preserves GB18030 four-byte characters'),
    ('write-tool', 'write respects the system ANSI policy and rejects lossy GBK rewrites'),
    ('background-jobs', 'Windows command pages preserve a complete GB18030 character on both streams'),
    ('background-jobs', 'Windows command output keeps UTF-8 fallback and honors explicit GBK'),
    ('command-sessions', 'background commands keep interactive stdin while foreground commands start at EOF'),
    ('command-sessions', 'silent handoff warns without stopping and active streams reset inactivity'),
    ('command-sessions', 'hard timeout takes precedence over a longer foreground wait'),
    ('command-sessions', 'silence wakes foreground before yield or hard timeout and leaves a stoppable job'),
    ('command-sessions', 'background wait wakes once per quiet period and follows both streams'),
    ('command-sessions', 'near-equal yield and hard deadlines finish timeout cleanup before handoff'),
    ('command-sessions', 'volatile process labels and timestamps preserve meaningful diagnostics'),
    ('pi-upgrade', 'local shell schemas forward yield and inactivity settings to live sessions'),
    ('update-engine', 'Windows parent handle remains unsignaled after exit code is set; timeout leaves installation untouched'),
    ('update-engine', 'Windows installer holds the live parent handle until termination before replacing files'),
    ('update-engine', 'Windows rename diagnostics identify an external executable holding the installation working directory'),
    ('update-engine', 'Windows locked-folder diagnostics localize unknown owners and preserve the error code'),
    ('tool-permissions-integration', 'actual native powershell tool is intercepted before its harmless write'),
    ('subagent-queue', 'child queue edits/removal, immediate tool and model interruption, FIFO continuation, promotion, isolation and stop recovery'),
    ('update-engine', 'an update lock left by a killed holder is reclaimed by startup cleanup and by the installer'),
    ('update-engine', 'a live update lock owner is respected by startup cleanup'),
    ('update-engine', 'an update lock without an owner is respected for 15 minutes, then reclaimed'),
    ('update-engine', 'processes reclaiming the same stale update lock leave exactly one holder'),
    ('update-engine', 'two reclaimers of an expired empty update lock leave one holder'),
    ('update-engine', 'a stale update lock stat cannot race removal of its last dead owner'),
    ('update-engine', 'reclaimers of several dead update lock owners leave one holder'),
    ('update-engine', 'an update lock can be acquired after more than four disappearing observations'),
    ('update-engine', 'releasing an old update lock refreshes the ownerless grace before a takeover'),
    ('update-engine', 'failure to publish a reclaimed update lock owner removes the empty directory'),
    ('update-engine', 'an update lock guard is released when its process exits without cleanup'),
    ('update-engine', 'a leftover update lock guard is reclaimed'),
    ('update-engine', 'a delete-pending update guard that still exists is busy'),
    ('update-engine', 'an update guard that vanished after access denial is reopened'),
    ('update-engine', 'persistent update guard access denial is reported'),
    ('update-engine', 'continuous update lock changes yield the guard and honor the wait budget'),
    ('update-engine', 'the installer waits for a startup cleanup that still holds the lock, then installs'),
    ('update-engine', 'an installer that cannot get the lock explains it and leaves the installation unchanged'),
    ('update-engine', 'one backup that stays busy does not stop the startup cleanup from removing the others'),
    ('update-engine', 'Windows startup cleanup waits out a briefly busy backup file and removes the backup'),
    ('update-engine', 'Windows startup cleanup killed while it retries a busy file does not block the next start'),
]
NODE_MAC = [
    ('update-engine', 'processes reclaiming the same stale update lock leave exactly one holder'),
    ('update-engine', 'two reclaimers of an expired empty update lock leave one holder'),
    ('update-engine', 'a stale update lock stat cannot race removal of its last dead owner'),
    ('update-engine', 'reclaimers of several dead update lock owners leave one holder'),
    ('update-engine', 'an update lock can be acquired after more than four disappearing observations'),
    ('update-engine', 'releasing an old update lock refreshes the ownerless grace before a takeover'),
    ('update-engine', 'failure to publish a reclaimed update lock owner removes the empty directory'),
    ('update-engine', 'an update lock guard is released when its process exits without cleanup'),
    ('update-engine', 'a leftover update lock guard is reclaimed'),
    ('update-engine', 'continuous update lock changes yield the guard and honor the wait budget'),
    ('update-download', 'verified cached archives avoid network; unrelated files and symlink targets survive'),
    ('update-engine', 'framework-style internal symlinks survive installation'),
    ('update-engine', 'existing installation paths through a directory alias are canonicalized'),
]


if __name__ == '__main__':
    from ci_process import run_logged

    root = Path(__file__).resolve().parents[1]
    log_dir = root / 'build/test-logs'
    log_dir.mkdir(parents=True, exist_ok=True)

    def run_suite(command, name, *, stream_output=True):
        # Windows no-console children need explicit output handles. Keep the
        # complete output in uploaded diagnostics even when a suite fails.
        output = log_dir / f'native-{name}.log'
        output.write_text('', encoding='utf-8')
        stopped = threading.Event()
        reporter = None

        if stream_output:
            def report():
                # Tail a regular file rather than a pipe: descendants retaining
                # stdout must not prevent the checked process from finishing.
                with output.open(encoding='utf-8', errors='replace') as stream:
                    while not stopped.is_set():
                        print(stream.read(), end='', flush=True)
                        stopped.wait(1)
                    print(stream.read(), end='', flush=True)

            reporter = threading.Thread(target=report, daemon=True)
            reporter.start()
        try:
            result = run_logged(command, output, timeout=900, cwd=root)
        finally:
            if reporter is not None:
                stopped.set()
                reporter.join()
        return result, output

    if os.name == 'nt':
        res, _ = run_suite([sys.executable, '-u', 'tests/desktop_settings_ui_smoke.py'], 'desktop-settings-ui')
        res.check_returncode()

    suites = COMMON + (WINDOWS if os.name == 'nt' else UNIX)
    # Keep unittest's module loader and its load_tests isolation hooks while
    # emitting stacks before a stalled native runner reaches the job deadline.
    diagnostic_runner = '''import faulthandler, os, unittest
faulthandler.enable()
runner = None
if os.name == 'nt':
    import threading
    # On Windows a timed native traceback dump has crashed while another
    # thread advanced through Python frames. Sample from Python with the GIL
    # instead, and only when the suite has stopped making progress.
    progress = threading.Event()
    stopped = threading.Event()

    class ProgressResult(unittest.TextTestResult):
        def startTest(self, test):
            progress.set()
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            progress.set()

    class ProgressRunner(unittest.TextTestRunner):
        resultclass = ProgressResult

    def watch():
        while not stopped.is_set():
            if not progress.wait(120) and not progress.is_set() and not stopped.is_set():
                os.write(2, b'No unittest progress for 120 seconds; dumping all threads.\\n')
                faulthandler.dump_traceback(all_threads=True)
            progress.clear()

    runner = ProgressRunner
    watchdog = threading.Thread(target=watch, name='native-test-watchdog', daemon=True)
    watchdog.start()
else:
    faulthandler.dump_traceback_later(120, repeat=True)
try:
    unittest.main(module=None, testRunner=runner)
finally:
    if runner is None:
        faulthandler.cancel_dump_traceback_later()
    else:
        stopped.set()
        progress.set()
        watchdog.join()
'''
    python_cmd = [sys.executable, '-u', '-c', diagnostic_runner, *suites, '-v']
    # Linux discovery/Node checks already run all Linux branches. Other hosts
    # retain actual process/filesystem/tool branches, not the shared Node suite.
    # Run the independent Python and Node suites in parallel to cut wall time.
    if sys.platform in ('win32', 'darwin'):
        if os.name == 'nt':
            os.environ['UMEKO_TEST_PYTHON'] = getattr(sys, '_base_executable', sys.executable)
        cases = NODE_HOST + (NODE_WINDOWS if os.name == 'nt' else NODE_MAC)
        pattern = '^(?:' + '|'.join(re.escape(name) for _, name in cases) + ')$'
        files = list(dict.fromkeys(f'tests/{module}.test.mjs' for module, _ in cases))
        node_cmd = ['node', '--test', '--test-name-pattern=' + pattern, *files]
        node_results = []

        def run_node_suites():
            node_results.append(('node', *run_suite(node_cmd, 'node', stream_output=False)))
            if os.name == 'nt':
                node_results.append(('read-tool', *run_suite(
                    ['node', '--test', 'tests/read-tool.test.mjs'], 'read-tool', stream_output=False)))

        node_worker = threading.Thread(target=run_node_suites, daemon=True)
        node_worker.start()
        py_result, _ = run_suite(python_cmd, 'python', stream_output=True)
        node_worker.join()
        for label, result, log_path in node_results:
            print(f'\n--- native-{label} (exit={result.returncode}) ---', flush=True)
            print(log_path.read_text(encoding='utf-8', errors='replace'), end='', flush=True)
        py_result.check_returncode()
        for _, result, _ in node_results:
            result.check_returncode()
    else:
        py_result, _ = run_suite(python_cmd, 'python', stream_output=True)
        py_result.check_returncode()
