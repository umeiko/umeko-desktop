"""Close the main window into the system tray without stopping its agents."""
import sys

from PySide6.QtCore import QObject, QEvent, Qt, QTimer, Signal, Slot, QUrl
from PySide6.QtGui import QAction, QGuiApplication, QWindow, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


class TrayController(QObject):
    quitRequested = Signal()
    notificationRequested = Signal(str)
    remindersRequested = Signal()

    def __init__(self, window, icon, parent=None):
        super().__init__(parent)
        self.window = window
        self.quitting = False
        self._closed_to_tray = False
        self.english = False
        self.personality_enabled = True
        self.default_icon = icon
        self.previous_visibility = QWindow.Windowed
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setObjectName('umekoTrayIcon')
        self.tray.setToolTip('Umeko')
        self.menu = QMenu()
        self.menu.setObjectName('umekoTrayMenu')
        self.open_action = self.menu.addAction('打开 Umeko')
        self.open_action.setObjectName('trayShowAction')
        self.reminders_action = self.menu.addAction('提醒与待办')
        self.reminders_action.setObjectName('trayRemindersAction')
        self.reminders_action.triggered.connect(self.remindersRequested)
        self.menu.addSeparator()
        self.quit_action = self.menu.addAction('退出')
        self.quit_action.setObjectName('trayQuitAction')
        # Keep the action in the status-item menu on macOS.
        self.quit_action.setMenuRole(QAction.NoRole)
        self.tray.setContextMenu(self.menu)
        self.open_action.triggered.connect(self.restore)
        self.quit_action.triggered.connect(self.requestQuit)
        self.tray.activated.connect(self.activated)
        self.tray.messageClicked.connect(self.restore)
        self.app = QGuiApplication.instance()
        self.default_application_icon = self.app.windowIcon()
        if parent is not None and hasattr(parent, 'characterCatalogChanged'):
            parent.characterCatalogChanged.connect(self.sync_character)
            self.sync_character()
        self.app.setQuitOnLastWindowClosed(False)
        self.app.aboutToQuit.connect(self.mark_quitting)
        if sys.platform == 'darwin':
            # Qt's Cocoa backend emits this even when a Dock reopen keeps the app active.
            self.app.applicationStateChanged.connect(self.restore_on_activation)
        window.destroyed.connect(self.window_destroyed)
        # Keep Python away from transient Chromium objects seen by global app filters.
        window.installEventFilter(self)
        self.availability = QTimer(self)
        self.availability.setInterval(2000)
        self.availability.timeout.connect(self.refresh)
        if not self.refresh(): self.availability.start()

    def window_destroyed(self):
        self.window = None
        self.availability.stop()
        self.tray.hide()

    def tray_available(self):
        return QSystemTrayIcon.isSystemTrayAvailable()

    def set_language(self, language):
        self.english = language == 'en'
        self.open_action.setText('Open Umeko' if self.english else '打开 Umeko')
        self.reminders_action.setText('Reminders & To-dos' if self.english else '提醒与待办')
        self.quit_action.setText('Quit' if self.english else '退出')

    def sync_character(self):
        style = self.parent().characterStyle
        self.personality_enabled = style['id'] != 'system'
        icon = self.default_icon if self.personality_enabled else QIcon(QUrl(style['assets']['avatarSmile']).toLocalFile())
        self.tray.setIcon(icon)
        application_icon = self.default_application_icon if self.personality_enabled else icon
        self.app.setWindowIcon(application_icon)
        if self.window is not None: self.window.setIcon(application_icon)

    def refresh(self):
        if self.tray_available() and not self.tray.icon().isNull() and not self.quitting:
            self.tray.show(); self.availability.stop(); return True
        return False

    def eventFilter(self, watched, event):
        if watched is self.window and event.type() == QEvent.Close and not self.quitting:
            event.ignore()
            self.minimize_to_tray()
            self._closed_to_tray = True
            return True
        return super().eventFilter(watched, event)

    def minimize_to_tray(self, notify=True):
        if self.window is None: return
        if self.window.visibility() not in (QWindow.Minimized, QWindow.Hidden):
            self.previous_visibility = self.window.visibility()
        if self.tray_available() and not self.tray.icon().isNull():
            self.tray.show()
            self.window.hide()
            message = "I'll keep working here! To quit completely, right-click the icon in the system tray~" if self.english else '我在这里继续执行任务！需要完全退出你可以右键点击任务栏中的图标~'
            if not self.personality_enabled:
                message = 'Running in the background. Right-click the system tray icon to quit.' if self.english else '应用正在后台运行。右键点击系统托盘图标可退出。'
            if notify:
                self.notificationRequested.emit(message)
                self.tray.showMessage('Umeko', message, self.tray.icon(), 4000)
        else:
            self.window.showMinimized()
            if notify:
                message = "The system tray is unavailable, so I'm minimized to the taskbar. I'll keep working here." if self.english else '系统托盘不可用，已最小化到任务栏。我会在这里继续执行任务。'
                if not self.personality_enabled:
                    message = 'System tray unavailable. Minimized to the taskbar; tasks are still running.' if self.english else '系统托盘不可用，已最小化到任务栏。任务仍在运行。'
                self.notificationRequested.emit(message)

    def activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick): self.restore()

    def restore_on_activation(self, state):
        if state == Qt.ApplicationActive and self._closed_to_tray:
            self.restore()

    @Slot()
    def restore(self):
        if self.window is None or self.quitting: return
        self._closed_to_tray = False
        if not self.window.isVisible() or self.window.visibility() == QWindow.Minimized:
            if self.previous_visibility == QWindow.Maximized: self.window.showMaximized()
            elif self.previous_visibility == QWindow.FullScreen: self.window.showFullScreen()
            else: self.window.showNormal()
        self.window.raise_(); self.window.requestActivate()

    def mark_quitting(self):
        self.quitting = True; self.availability.stop(); self.tray.hide()

    @Slot()
    def requestQuit(self):
        if self.quitting: return
        self.mark_quitting()
        self.quitRequested.emit()
