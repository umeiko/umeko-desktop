from __future__ import annotations

import os
import sys
import time
from pathlib import Path

_PROCESS_START = time.monotonic()


def initialize_app_style(app):
    from PySide6.QtGui import QFont, QFontDatabase
    from app.project_info import VERSION

    if not QFontDatabase.families() and os.name == "nt":
        # The Windows offscreen test platform does not discover system fonts.
        for font in ("msyh.ttc", "segoeui.ttf", "consola.ttf"):
            QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / font))
    app.setApplicationName("Umeko")
    app.setApplicationVersion(VERSION)
    app.setOrganizationName("Umeko")
    app.setFont(QFont("Microsoft YaHei UI", 10) if os.name == "nt" else QFontDatabase.systemFont(QFontDatabase.GeneralFont))


def run_installer(job_file, *, preflight=False):
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    from PySide6.QtCore import Qt, QTimer, QUrl
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
    from app.update import UpdateInstaller

    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    app = QGuiApplication(sys.argv)
    initialize_app_style(app)
    app.setWindowIcon(QIcon(str(root / "app/icons/app.ico")))
    installer = UpdateInstaller(root, job_file)
    if not preflight and not installer.migration:
        installer.begin()
        if installer.closing:
            return 1
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("installer", installer)
    url = QUrl.fromLocalFile(str(root / "app/qml/Installer.qml"))
    if preflight:
        # Load the copied Qt plugins and compile the component without creating
        # a window, starting the engine worker or acknowledging a handoff.
        component = QQmlComponent(engine, url)
        if not component.isReady():
            return 1
        # Exercise the bundled Node executable before the interactive handoff.
        # Only this short-lived background process waits for the syntax check.
        import subprocess
        from app.pi_runtime import node_executable
        try:
            return subprocess.run(
                [node_executable(), "--check", str(root / "runtime/update-engine.mjs")],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=15,
            ).returncode
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            return 1
    engine.load(url)
    if installer.closing or not engine.rootObjects():
        return 1
    window = engine.rootObjects()[0]
    window.frameSwapped.connect(installer.windowRendered, Qt.QueuedConnection)
    app.aboutToQuit.connect(installer.cleanupOnQuit)
    if installer.migration:
        QTimer.singleShot(0, installer.begin)
    return app.exec()


if __name__ == '__main__' and sys.argv[1:2] == ['--update-process-helper']:
    from app.update_windows import main as update_process_main
    sys.exit(update_process_main(sys.argv[2:]))

if __name__ == '__main__' and sys.argv[1:2] == ['--check-installer']:
    if "--wait-for-job" in sys.argv[3:]:
        # Frozen windowed builds do not necessarily have a stdin stream.
        deadline = time.monotonic() + 5
        while not Path(sys.argv[2] + ".probe").exists():
            if time.monotonic() >= deadline:
                sys.exit(1)
            time.sleep(0.01)
    sys.exit(run_installer(sys.argv[2], preflight=True))

if __name__ == '__main__' and sys.argv[1:2] == ['--install-update']:
    sys.exit(run_installer(sys.argv[2]))


if __name__ == '__main__':
    cli_flag = sys.argv[1:2] == ['--umeko-cli']
    console_launcher = (
        sys.platform == 'win32' and getattr(sys, 'frozen', False)
        and Path(sys.executable).stem.casefold() == 'umeko-cli'
    )
    if cli_flag or console_launcher:
        from app.terminal_client import main as terminal_main
        sys.exit(terminal_main(sys.argv[2:] if cli_flag else sys.argv[1:]))

if __name__ == '__main__' and sys.platform.startswith('linux') and sys.argv[1:2] == ['--umeko-pty-exec']:
    # A frozen worker re-enters this executable. Never initialize Qt or route
    # the shell arguments through the regular desktop launch handlers.
    import runpy
    root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
    sys.argv = sys.argv[1:]
    runpy.run_path(str(root / 'umeko-plugins/terminal/scripts/pty_exec.py'), run_name='__main__')
    os._exit(127)

if __name__ == '__main__' and sys.argv[1:2] == ['--umeko-pet-voice']:
    from app.pet_voice_worker import main as voice_main
    sys.exit(voice_main())

if __name__ == '__main__' and sys.argv[1:2] == ['--umeko-bash-job']:
    from app.bash_job_windows import main as bash_job_main
    os._exit(bash_job_main())

if __name__ == '__main__' and sys.argv[1:2] == ['--umeko-command-host']:
    from app.bash_job_windows import resident_main
    os._exit(resident_main())

if __name__ == '__main__' and sys.argv[1:2] == ['--umeko-study-pdf']:
    from app.study_pdf_worker import main as study_pdf_main
    sys.exit(study_pdf_main(sys.argv[2:]))

if __name__ == '__main__':
    from app.preview_launch import route_start
    if route_start(Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))):
        sys.exit(0)
if "--umeko-plugin-worker" in sys.argv:
    import runpy
    _plugin_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    runpy.run_path(str(_plugin_root / "plugin-runtime/worker.py"), run_name="__main__")
    sys.exit(0)

_startup = None
if __name__ == '__main__' and sys.platform == 'win32':
    from app.preview_launch import profile_directory
    from app.windows_startup import begin
    _startup = begin(Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)),
                     profile_directory(), sys.argv, _PROCESS_START)

from app.platform_support import configure_input_method, configure_qml_gc

os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
configure_qml_gc()
configure_input_method()

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QGuiApplication, QIcon, QWindow
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtWidgets import QApplication

from app.controller import Controller
from app.startup_scheduler import record_startup_phase, set_process_start
from app.syntax_highlight import register_text_types

set_process_start(_PROCESS_START)
record_startup_phase("process_start", duration_ms=0.0)


def diagnostic(message):
    target = os.environ.get("UMEKO_DIAGNOSTICS")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    elif sys.stdout:
        print(message, flush=True)


def create_application(data_location=None, *, owns_profile_lock=False):
    stage_t0 = time.monotonic()
    configure_qml_gc()
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    from app.webview import configure, configure_engine
    from app.desktop_preferences import configure_graphics, startup_settings
    from app.data_location import resolve_data_location
    data_location = data_location or resolve_data_location()
    settings = startup_settings(data_location)
    render_loop = configure_graphics(settings)
    if os.environ.get("UMEKO_DIAGNOSTICS"):
        diagnostic("QSG_RENDER_LOOP:" + (render_loop or "default"))
    configure(root, enabled=settings['webDisplay'] == 'embedded', profile=data_location.directory)
    from PySide6.QtQuickControls2 import QQuickStyle
    QQuickStyle.setStyle("UmekoStyle")
    QQuickStyle.setFallbackStyle("Basic")
    app = QApplication(sys.argv)
    from app.input_method import InputMethodUpdates
    app._input_method_updates = InputMethodUpdates(app)
    initialize_app_style(app)
    app.setWindowIcon(QIcon(str(root / "app/icons/app.ico")))
    record_startup_phase("qt_app_ready", duration_ms=(time.monotonic() - stage_t0) * 1000.0)
    ctrl_t0 = time.monotonic()
    controller = Controller(root, data_location=data_location, owns_profile_lock=owns_profile_lock)
    record_startup_phase("controller_init", duration_ms=(time.monotonic() - ctrl_t0) * 1000.0)
    if data_location.unavailable is not None:
        message = ('The saved data directory is unavailable. Umeko started in the default directory.'
                   if controller.language == 'en' else '已保存的数据目录不可用，Umeko 已使用默认目录启动。')
        QTimer.singleShot(0, lambda message=message: controller.toast.emit(message))
    cleanup_source = os.environ.pop('UMEKO_DATA_MOVE_CLEANUP', '')
    if cleanup_source:
        message = (f'Data moved. Some old files could not be removed from {cleanup_source}'
                   if controller.language == 'en' else f'数据已迁移，部分旧文件未能清理：{cleanup_source}')
        QTimer.singleShot(0, lambda message=message: controller.toast.emit(message))
    launch_error = os.environ.pop('UMEKO_PREVIEW_LAUNCH_ERROR', '')
    if launch_error:
        QTimer.singleShot(0, lambda: controller.toast.emit(launch_error))
    controller._schedule_bundled_skills(root / 'bundled-skills')
    saved_family = controller.store.data.get("fontFamily", "")
    if saved_family:
        font = app.font()
        font.setFamily(saved_family)
        app.setFont(font)
    register_text_types()
    from app.terminal_view import register_terminal_types
    register_terminal_types()
    qml_t0 = time.monotonic()
    engine = QQmlApplicationEngine()
    engine.addImportPath(str(root / "app/qml"))
    configure_engine(engine)
    engine.warnings.connect(lambda errors: diagnostic("\n".join(e.toString() for e in errors)))
    engine.rootContext().setContextProperty("backend", controller)
    controller.desktopPlugins.attach_qml_engine(engine)
    from app.window_chrome import NativeWindowChrome
    from app.quick_wake import QuickWake
    quick_wake = QuickWake(controller)
    engine.rootContext().setContextProperty("quickWake", quick_wake)
    from app.math_render import shared as math_renderer
    formulas = math_renderer()
    engine.rootContext().setContextProperty("mathRenderer", formulas)
    app.aboutToQuit.connect(formulas.close)
    from app.mermaid_render import MermaidRenderer
    diagrams = MermaidRenderer(engine, controller.store.directory / 'attachments')
    diagrams.error.connect(controller.toast.emit)
    engine.rootContext().setContextProperty("mermaidRenderer", diagrams)
    app.aboutToQuit.connect(diagrams.close)
    engine.destroyed.connect(diagrams.close)
    from app.chatbox_audio import ChatboxAudio
    audio = ChatboxAudio(engine)
    engine.rootContext().setContextProperty("chatboxAudio", audio)
    app.aboutToQuit.connect(lambda: audio.deactivate(audio.activeKey))
    engine.load(QUrl.fromLocalFile(str(root / "app/qml/Main.qml")))
    if not engine.rootObjects():
        controller.close()
        raise RuntimeError("QML 界面加载失败")
    record_startup_phase("qml_loaded", duration_ms=(time.monotonic() - qml_t0) * 1000.0)
    controller.chatSearch.observe_panel(engine.rootObjects()[0])
    controller._window_chrome = NativeWindowChrome(engine.rootObjects()[0], controller, controller)
    from app.font_shortcuts import WindowFontShortcuts
    controller._font_shortcuts = WindowFontShortcuts(engine.rootObjects()[0], controller)
    from app.voice_input import VoiceHotkeyFilter
    controller._voice_hotkey = VoiceHotkeyFilter(app, engine.rootObjects()[0], controller.voiceInput)
    app.aboutToQuit.connect(controller.close)
    from app.tray import TrayController
    controller._system_tray = TrayController(engine.rootObjects()[0], QIcon(str(root / "app/icons/app.png")), controller)
    controller._system_tray.set_language(controller.language)
    controller.appearanceChanged.connect(lambda: controller._system_tray.set_language(controller.language))
    controller._system_tray.quitRequested.connect(app.quit)
    controller._system_tray.notificationRequested.connect(controller.toast)
    quick_wake.tray = controller._system_tray

    def sync_quick_wake():
        quick_wake.set_enabled(owns_profile_lock and '--smoke' not in sys.argv
                               and controller.desktopSettings['quickWakeEnabled'])

    controller.desktopSettingsChanged.connect(sync_quick_wake)
    sync_quick_wake()
    if controller.loginStartup.background:
        controller._system_tray.minimize_to_tray(notify=False)
    from app.notifications import TaskNotifications
    controller._task_notifications = TaskNotifications(engine.rootObjects()[0], controller._system_tray.tray, root, controller)
    controller._task_notifications.language = controller.language
    controller.appearanceChanged.connect(lambda: setattr(controller._task_notifications, 'language', controller.language))
    controller.taskFinished.connect(controller._task_notifications.task_finished)
    def open_finished_session(session):
        engine.rootObjects()[0].setProperty('page', 'chat')
        controller.openSession(session)
        controller._system_tray.restore()
    controller._task_notifications.activated.connect(open_finished_session)
    desktop = controller.desktopPlugins
    if controller.cli_host:
        window = engine.rootObjects()[0]

        def on_desktop_opened():
            # Without a tray the background host starts minimized on the taskbar.
            if window.visibility() not in (QWindow.Hidden, QWindow.Minimized):
                window.visibilityChanged.disconnect(on_desktop_opened)
                desktop.pet.desktop_opened()

        window.visibilityChanged.connect(on_desktop_opened)
    desktop.reminders.systemDue.connect(controller._task_notifications.reminders_due)
    controller._task_notifications.reminderActivated.connect(lambda identifier: desktop.pet.openReminders(identifier, False))
    controller._system_tray.remindersRequested.connect(lambda: desktop.pet.openReminders('', False))
    desktop.reminders.start()
    scheduler = controller._startup_scheduler
    if '--remote-environments-smoke' not in sys.argv and '--remote-workdir-smoke' not in sys.argv:
        from app.login_session import start_login_proxy
        QTimer.singleShot(0, lambda: start_login_proxy(controller, sys.argv))
        def run_deferred_update_cleanup():
            import app.update as _update
            _update.start_update_cleanup(root, controller.store.directory)
        scheduler.schedule(3, 'update_cleanup', run_deferred_update_cleanup)
    scheduler.schedule(1, 'native_session_index', controller.loadNativeIndex)
    scheduler.arm_fallback(reset=True)
    record_startup_phase("application_created", duration_ms=(time.monotonic() - stage_t0) * 1000.0)
    return app, engine, controller


if __name__ == "__main__":
    remote_smoke = '--remote-environments-smoke' in sys.argv
    workdir_smoke = '--remote-workdir-smoke' in sys.argv
    if remote_smoke or workdir_smoke:
        from app.storage import data_directory, legacy_data_directory
        profile = os.environ.get('UMEKO_DATA_DIR')
        if (os.environ.get('QT_QPA_PLATFORM') != 'offscreen' or not profile
                or any(Path(profile).resolve().is_relative_to(path.resolve())
                       for path in (data_directory(), legacy_data_directory(), Path.home() / '.umeko'))):
            raise SystemExit('The remote smoke test needs an isolated profile and offscreen Qt.')
    # Opt-in diagnostics for a frozen smoke process that hangs during teardown.
    # Keep the watchdog alive through Python/Qt finalization, after EXIT:0.
    if "--smoke" in sys.argv and os.environ.get('UMEKO_SMOKE_STACKS'):
        import faulthandler
        _smoke_stacks = open(os.environ['UMEKO_SMOKE_STACKS'], 'w', encoding='utf-8')
        faulthandler.dump_traceback_later(30, file=_smoke_stacks)
    from app.login_session import instance_for_launch, migration_in_progress
    from app.data_location import resolve_data_location
    data_location = resolve_data_location()
    if migration_in_progress(data_location.anchor):
        sys.exit(0)
    instance_lock, continue_launch = instance_for_launch(data_location.directory, sys.argv)
    if (migration_in_progress(data_location.anchor)
            or resolve_data_location().directory != data_location.directory):
        sys.exit(0)
    if not continue_launch or ('--cli-host' in sys.argv and instance_lock is None):
        sys.exit(0)
    if instance_lock is None and not any(arg in sys.argv for arg in (
            "--smoke", "--remote-environments-smoke", "--remote-workdir-smoke")):
        # If a terminal start already owns this profile, reveal that desktop.
        from app.terminal_client import TerminalClient
        from PySide6.QtCore import QCoreApplication
        try:
            peer = TerminalClient(start=False)
            peer.call("show")
        except (OSError, ValueError):
            core = QCoreApplication.instance()
            if core is not None:
                core.shutdown()
        else:
            peer.close()
            sys.exit(0)
    try:
        if sys.platform == 'win32':
            from app.windows_job import ensure_managed_job
            ensure_managed_job()
        app, engine, controller = create_application(data_location, owns_profile_lock=instance_lock is not None)
        if _startup is not None:
            _startup.attach(app, controller)
    except Exception as exc:
        if _startup is not None:
            _startup.finished.set()
        import traceback
        details = traceback.format_exc()
        diagnostic(details)
        log_path = None
        try:
            data_location.directory.mkdir(parents=True, exist_ok=True)
            log_path = data_location.directory / "startup-error.log"
            log_path.write_text(details, encoding="utf-8")
        except OSError:
            log_path = None
        if not remote_smoke and not workdir_smoke and "--smoke" not in sys.argv and os.name == "nt":
            import ctypes
            body = "应用启动失败。请检查本机设置或从源码启动查看诊断。"
            if log_path is not None:
                body += f"\n\n诊断日志：{log_path}"
            ctypes.windll.user32.MessageBoxW(None, body, "Umeko", 0x10)
        sys.exit(1)
    if instance_lock is not None and not any(arg in sys.argv for arg in (
            "--smoke", "--remote-environments-smoke", "--remote-workdir-smoke")):
        from app.terminal_host import TerminalHost
        try:
            terminal_host = TerminalHost(controller)
            app.aboutToQuit.connect(terminal_host.close)
        except OSError as error:
            diagnostic(f"Terminal host unavailable: {error}")
    diagnostic("QML_READY")
    record_startup_phase("qml_ready")
    preview_url=os.environ.get('UMEKO_WEB_PREVIEW_URL') if '--demo' in sys.argv else ''
    if preview_url: QTimer.singleShot(800, lambda: controller.webRequested.emit(preview_url,'Preview'))
    if remote_smoke:
        from app.remote_environments_smoke import start
        start(app, engine, controller, Path(sys.argv[sys.argv.index('--remote-environments-smoke') + 1]))
    elif workdir_smoke:
        from app.remote_workdir_smoke import start
        start(app, engine, controller, Path(sys.argv[sys.argv.index('--remote-workdir-smoke') + 1]))
    elif "--smoke" not in sys.argv:
        scheduler = controller._startup_scheduler
        scheduler.schedule(3, 'auto_update_check', controller.appAbout.startAutomaticChecks)
        if instance_lock is not None and '--cli-host' not in sys.argv:
            scheduler.schedule(2, 'automatic_local_assets', controller.localCapabilities.start_automatic_assets)
    if "--smoke" in sys.argv:
        notifications = controller._task_notifications.native
        diagnostic("NATIVE_NOTIFICATIONS_READY:" + str(int(notifications.library is not None or notifications.desktop is not None)))
        if sys.platform.startswith('linux'):
            from PySide6.QtCore import QLibraryInfo, QPluginLoader
            plugin = Path(QLibraryInfo.path(QLibraryInfo.PluginsPath)) / 'platforminputcontexts/libfcitx5platforminputcontextplugin.so'
            owned = Path(__file__).resolve().parent / 'build/input-method/plugins/platforminputcontexts/libfcitx5platforminputcontextplugin.so'
            if not getattr(sys, 'frozen', False) and owned.is_file(): plugin = owned
            loader = QPluginLoader(str(plugin))
            diagnostic('IME_PLUGIN_READY:' + str(int(loader.load())))
        from app.pi_runtime import node_executable
        diagnostic("NODE_EXECUTABLE:" + node_executable())
        if hasattr(controller, "_system_tray"):
            diagnostic("TRAY_ICON_READY:" + str(int(not controller._system_tray.tray.icon().pixmap(32,32).isNull())))
    smoke_finish = os.environ.get('UMEKO_SMOKE_FINISH_FILE', '') if preview_url and '--smoke' in sys.argv else ''
    if "--snapshot" in sys.argv and not smoke_finish:
        output = sys.argv[sys.argv.index("--snapshot") + 1]
        QTimer.singleShot(4000 if preview_url else 650, lambda: engine.rootObjects()[0].grabWindow().save(output))
    if "--smoke" in sys.argv:
        if smoke_finish:
            from app.smoke_lifecycle import watch_smoke_finish
            # Match the native preview test: let WebView2 render in an active
            # window rather than leave requestAnimationFrame occluded by CI.
            engine.rootObjects()[0].raise_()
            engine.rootObjects()[0].requestActivate()
            snapshot = sys.argv[sys.argv.index('--snapshot') + 1] if '--snapshot' in sys.argv else ''
            _smoke_finish_timer = watch_smoke_finish(app, engine.rootObjects()[0], smoke_finish, snapshot)
        elif os.environ.get("UMEKO_SHELL_SMOKE_DIRECTORY"):
            from app.shell_smoke import attach
            attach(app, controller, Path(os.environ["UMEKO_SHELL_SMOKE_DIRECTORY"]), engine.rootObjects()[0])
        else:
            QTimer.singleShot(5500 if preview_url else 1500, app.quit)
    result = app.exec()
    diagnostic("EXIT:" + str(result))
    import shiboken6
    shiboken6.delete(engine)
    sys.exit(result)
