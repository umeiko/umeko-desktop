from __future__ import annotations

import copy
import base64
import hashlib
import heapq
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from tempfile import TemporaryDirectory
import urllib.request
import uuid
from collections import deque
from pathlib import Path
from dataclasses import replace

from PySide6.QtCore import QObject, Property, QProcess, QProcessEnvironment, Qt, QTimer, QUrl, Signal, Slot, QBuffer, QIODevice, QMimeData
from PySide6.QtGui import QGuiApplication, QDesktopServices, QFont, QFontDatabase, QImageReader, QWindow

from .credentials import StoredSecret, cached_provider_key, provider_key
from .gateway import Gateway, LocalServer, validate_base_url
from .integration import load_adapter, UnconfiguredAdapter
from .pi_runtime import PACKAGE, RELEASE_NAME, CREATE_NO_WINDOW, install_kernel_update, installed_version, is_runtime_verified, node_executable, npm_command, verify_runtime
from .startup_scheduler import StartupScheduler, record_startup_phase
from .npm_config import npm_environment
from .storage import Store
from .platform_support import conversation_workspace
from .pi_sessions import PiSessionPool, SessionState, clean_extension_modes, clean_skill_modes, clean_blocked_tools
from .controller_runtime import PiControllerMixin, RECOVERABLE_ACTIONS, SESSION_ACTIVITY
from .task_recovery import TaskRecoveryStore, build_resume_prompt, is_valid_session_file, MAX_CONCURRENT_RESUMES
from .remote_environments import RemoteEnvironments, ssh_address_error, valid_ssh_target
from .remote_service import RemoteServiceClient
from .workspace_executor import WorkspaceExecutor
from . import remote_projects
from .legacy_history import is_history_only
from .transcripts import apply_child_counts, counted_child, preview, resolve_cached, subagent_status
from .chat_model import ChatModel, fork_entry_id
from .sidebar_model import SidebarModel, SidebarPickerModel
from .chat_wallpaper import ChatWallpaper
from .transcript_index import TranscriptRepository
from .model_context import context_suggestion
from .model_groups import (GROUP_MODEL, GROUP_PROVIDER, GROUP_ROUTING, GROUP_SELECTION, MAX_MEMBERS,
                           configured_members, member_key, settings as group_settings)
from .model_reasoning import reasoning_levels, reconcile_effort
from .controller_reasoning import ReasoningDiscovery
from .controller_context import ContextDiscovery
from .model_context import forget_limits
from .thinking_formats import FORMAT_OPTIONS
from .model_capabilities import (
    audio_input_suggestion, normalize_audio_input, normalize_model, normalize_video_input,
    video_input_suggestion, vision_suggestion,
)
from .provider_plugins import ProviderPlugins
from .api_keys import KeyCatalog, generate_key, key_summary, lan_addresses, make_key
from .pi_management import PiManagement
from .message_attachments import split_attachments
from .database import TABLE_SUFFIXES, check_tables

from .database_knowledge import DOCUMENT_SUFFIXES
from .app_about import AppAbout
from .themes import BASES, BASE_PALETTES, LIMIT as THEME_LIMIT, theme_library, read_theme
from .theme_packages import export_theme_package, unpack_theme_package
from .session_diagnostics import SessionOpenTrace, sanitize_token
from .session_preview import SessionPreview, SyncPreview, current_body
from .chat_state import ScopeKey, capture, resolve_viewport
from .chat_state_store import ChatStateRepository, RECOVERY_PREFIX
from .session_files import SessionFiles
from .session_timestamps import extract_jsonl_last_run_ms, extract_messages_last_run_ms, normalize_epoch_ms
from .document_preview import DocumentPreview
from .preferences import PreferencesMixin
from .common_providers import CommonProvidersMixin
from .request_headers import key_issue
from .image_providers import (
    ImageProvidersMixin, PRESETS as IMAGE_PROVIDER_PRESETS, CUSTOM_PRESET as CUSTOM_IMAGE_PROVIDER,
    DECISION_PRESETS, DECISION_CUSTOM_PRESET, EMBEDDING_PRESETS, EMBEDDING_CUSTOM_PRESET,
)
from .chatbox import media_view
from .subagents import Subagents
from .characters import CharactersMixin
from .auxiliary_vision import AuxiliaryVisionMixin, VisionSetup
from .multimodal_settings import MULTIMODAL_APIS, is_embedding_plugin, is_generation_plugin
from .user_hooks import UserHooks


PROJECT_SESSION_LIMIT = 5
RECENT_SESSION_LIMIT = 50


GREETINGS = (
    "来啦？今天想先做点什么？",
    "先把今天的难题解决掉，再去吃点好吃的吧。",
    "我已经准备好了，就等你开口啦。",
    "零食先放一边，陪你把这件事做完。",
    "有点棘手？没关系，我们慢慢拆开看。",
    "今天的计划是什么？我来搭把手。",
    "又见面啦，把想做的事告诉我吧。",
    "先从一小步开始，做完再奖励自己。",
    "这次想写点什么？我已经好奇起来了。",
    "忙了一天了吧？这道难题我们一起看。",
    "工作可以认真，休息和好吃的也不能少。",
    "好啦，开工吧。今天也请多关照。",
)


def _stable_display_prefix(previous, snapshot):
    if (previous is not None and snapshot is not None
            and snapshot.database == previous.database
            and snapshot.row_offset == previous.row_offset
            and snapshot.active_compactions == previous.active_compactions):
        # Several metadata refreshes may have occurred while the pane was hidden.
        if snapshot.body_revision >= 0 and snapshot.body_revision == previous.body_revision:
            return min(previous.count, snapshot.count)
        if snapshot.prefix_revision == previous.revision:
            return snapshot.prefix_rows
    return 0


def _indexed_viewport_body(snapshot, index):
    # A session can outlive its model. Keep only the identity of the displayed
    # index, never the snapshot, decoded pages or unindexed live rows.
    if snapshot is None or snapshot.body_revision < 0 or not 0 <= index < snapshot.count:
        return None
    return (snapshot.database, snapshot.row_offset, snapshot.active_compactions,
            snapshot.count, snapshot.body_revision)


def _can_restore_viewport(record, cached):
    snapshot = record.transcript
    if (record.follow_tail or record.scroll_index < 0 or snapshot is None
            or record.projection_dirty_from is not None):
        return False
    if cached is None:
        return (record.scroll_body is not None
                and record.scroll_body == _indexed_viewport_body(snapshot, record.scroll_index))
    previous = cached.snapshot
    if previous is snapshot:
        return True
    # Pi warmup can append metadata without changing any displayed row.
    # A refreshed index only proves stability for indexed rows, not live ones.
    return (previous is not None and not cached.rows and not record.messages
            and record.scroll_index < snapshot.count and snapshot.count == previous.count
            and _stable_display_prefix(previous, snapshot) == snapshot.count)


class Controller(ImageProvidersMixin, AuxiliaryVisionMixin, CharactersMixin, CommonProvidersMixin, PreferencesMixin, PiControllerMixin, QObject):
    changed = Signal()
    providerCompatibilityChanged = Signal()
    availableFontsChanged = Signal()
    workspaceChanged = Signal()
    agentResourcesChanged = Signal()
    appearanceChanged = Signal()
    characterCatalogChanged = Signal()
    desktopSettingsChanged = Signal()
    computerUsePermissionsChecked = Signal('QVariantMap')
    taskCompletionSoundChanged = Signal()
    dataDirectoryPicked = Signal(str)
    remoteEnvironmentsChanged = Signal()
    remoteHostsChanged = Signal()
    remoteBrowseFinished = Signal(str, 'QVariantMap')
    remoteMkdirFinished = Signal(str, 'QVariantMap')
    remoteHomeFinished = Signal(str, 'QVariantMap')
    remoteTestFinished = Signal(str, 'QVariantMap')
    remoteAddHostFinished = Signal(str, 'QVariantMap')
    _remoteStateArrived = Signal(object)
    _remoteOpCompleted = Signal(str, str, object)
    auxiliaryVisionSettingsChanged = Signal()
    modelSelectionChanged = Signal()
    compactionModelChanged = Signal()
    externalPiChanged = Signal()
    startupPhase1ReadyChanged = Signal()
    startupPhase2ReadyChanged = Signal()

    @Property('QVariantList', constant=True)
    def imageProviderPresets(self):
        return copy.deepcopy([*IMAGE_PROVIDER_PRESETS, CUSTOM_IMAGE_PROVIDER])

    @Property('QVariantList', constant=True)
    def decisionProviderPresets(self):
        return copy.deepcopy([*DECISION_PRESETS, DECISION_CUSTOM_PRESET])

    @Property('QVariantList', constant=True)
    def embeddingProviderPresets(self):
        return copy.deepcopy([*EMBEDDING_PRESETS, EMBEDDING_CUSTOM_PRESET])

    @Property('QVariantList', notify=changed)
    def imageProviders(self):
        return self._image_provider_rows()

    @Property('QVariantList', notify=changed)
    def multimodalProviders(self):
        return self._multimodal_provider_rows()

    @Property('QVariantMap', notify=changed)
    def multimodalPreferences(self):
        from .multimodal_settings import speech_options
        settings = copy.deepcopy(self.store.data['multimodal'])
        speech = settings['speech']
        provider = self.gateway.provider(speech['providerId']) if speech['providerId'] else None
        if provider:
            settings['speech'] = speech_options(provider, speech)
        return settings

    @Property('QVariantList', notify=changed)
    def transcriptionCorrectionModels(self):
        return [{'providerId': row['providerID'], 'model': row['id'],
                 'label': row['owned_by'] + ' / ' + row['id']} for row in self.gateway.models()]

    @Property(QObject, constant=True)
    def quoteMem(self):
        return self._quote_mem

    @Property(QObject, constant=True)
    def localCapabilities(self):
        return self._local_capabilities

    @Property(QObject, constant=True)
    def database(self):
        """The session-scoped Database service owned by Controller.

        Database deliberately lives beside LocalCapabilities instead of under
        Cowork. This keeps the private data root stable for Windows Sandbox and
        lets ordinary chats use the same service without enabling Cowork.
        """
        return self._database

    @Property(QObject, constant=True)
    def voiceCloning(self):
        if self._voice_cloning is None:
            from .voice_cloning import VoiceCloning
            self._voice_cloning = VoiceCloning(self)
            self._voice_cloning.changed.connect(self._local_activity_changed)
            self._voice_cloning.changed.connect(self._provider_plugins._drain_pending_refresh)
        return self._voice_cloning

    @Property(QObject, constant=True)
    def irodoriTts(self):
        return self._irodori_tts

    @Property(QObject, constant=True)
    def voiceInput(self):
        return self._voice_input

    @Property('QVariantMap', notify=desktopSettingsChanged)
    def desktopSettings(self):
        return dict(self.store.data['desktop'])

    @property
    def runningInputDelivery(self):
        """What Enter does while a task runs; read on every send so running sessions follow it."""
        return self.store.data['desktop'].get('runningInputDelivery', 'afterTask')

    @Property('QVariantMap', notify=taskCompletionSoundChanged)
    def taskCompletionSoundState(self):
        value = self.store.data['desktop']['taskCompletionSoundFile']
        sound = self._task_completion_sound
        return {'name': Path(value).name, 'selecting': sound.selecting or self._completion_sound_importing,
                'error': sound.error}

    @Slot(QUrl)
    def selectTaskCompletionSound(self, url):
        if url.isLocalFile() and not self.taskCompletionSoundState['selecting']:
            self.start_completion_sound_import(url)

    def start_completion_sound_import(self, url, completed=None):
        if self.taskCompletionSoundState['selecting']:
            raise ValueError('已有提示音正在导入。')
        self._completion_sound_import_callback = completed
        self._task_completion_sound.select(url.toString())

    def _completion_sound_changed(self):
        if self._task_completion_sound.error and self._completion_sound_import_callback is not None:
            self._complete_completion_sound_import()
        self.taskCompletionSoundChanged.emit()

    def _complete_completion_sound_import(self):
        completed = self._completion_sound_import_callback
        self._completion_sound_import_callback = None
        if completed is not None:
            completed(self.taskCompletionSoundState)

    def _import_completion_sound(self, source):
        source = Path(source)
        folder = self.store.directory / 'task-completion-sound'
        self._completion_sound_importing = True
        self.taskCompletionSoundChanged.emit()

        def copy_clip():
            folder.mkdir(parents=True, exist_ok=True)
            staging = TemporaryDirectory(prefix='import-', dir=folder, ignore_cleanup_errors=True)
            shutil.copyfile(source, Path(staging.name) / source.name)
            return staging, source.name

        self._job('import-completion-sound', copy_clip)

    def _finish_completion_sound_import(self, result):
        self._completion_sound_importing = False
        sound = self._task_completion_sound
        if not result['ok']:
            sound.error = '无法保存提示音。'
            self._complete_completion_sound_import()
            self.taskCompletionSoundChanged.emit()
            return
        staging, name = result['value']
        folder = Path(staging.name).parent
        relative = f'{uuid.uuid4().hex}/{name}'
        target = folder / relative
        old = self.store.data['desktop']['taskCompletionSoundFile']
        try:
            Path(staging.name).rename(target.parent)
            if not self._save_desktop_settings({'taskCompletionSound': 'custom', 'taskCompletionSoundFile': relative}):
                target.unlink(missing_ok=True)
                target.parent.rmdir()
                sound.error = '无法保存提示音。'
            elif old:
                previous = folder / old
                try:
                    previous.unlink(missing_ok=True)
                    previous.parent.rmdir()
                except OSError:
                    pass  # The new clip is already saved.
        except OSError:
            sound.error = '无法保存提示音。'
        finally:
            staging.cleanup()
        self._complete_completion_sound_import()
        self.taskCompletionSoundChanged.emit()

    def _play_desktop_completion_sound(self, *, preview=False):
        settings = self.store.data['desktop']
        if not (preview or settings['taskCompletionSoundEnabled']):
            return
        preset = settings['taskCompletionSound']
        if preset == 'custom':
            relative = settings['taskCompletionSoundFile']
            if not relative:
                return
            path = self.store.directory / 'task-completion-sound' / relative
        else:
            path = self.root / 'app/qml/sounds' / (preset + '.wav')
        self._task_completion_sound.set_volume(settings.get('soundVolume', 70) / 100.0)
        self._task_completion_sound.play(str(path), restart=preview)

    @Slot()
    def previewTaskCompletionSound(self):
        self._play_desktop_completion_sound(preview=True)

    @Property(bool, constant=True)
    def packagedCliAvailable(self):
        from .cli_path import packaged_cli
        return packaged_cli() is not None

    @Property(QObject, constant=True)
    def chatWallpaper(self):
        return self._chat_wallpaper

    @Property('QVariantList', notify=remoteEnvironmentsChanged)
    def remoteEnvironments(self):
        return self._remote_environments.rows()

    @Property(bool, notify=remoteEnvironmentsChanged)
    def remoteNetworkEnabled(self):
        return self.store.data.get('remoteNetworkEnabled') is not False

    @Property('QVariantList', notify=remoteHostsChanged)
    def sshConfigHosts(self):
        return list(self._ssh_config_hosts)

    @Property(QObject, constant=True)
    def cowork(self):
        return self._cowork

    @Property('QVariantMap', notify=auxiliaryVisionSettingsChanged)
    def auxiliaryVisionSettings(self):
        return dict(self.store.data['auxiliaryVision'])

    @Property('QVariantList', notify=characterCatalogChanged)
    def characterPacks(self):
        return self._characterPacks()

    @Property('QVariantList', notify=characterCatalogChanged)
    def subagentCharacterPacks(self):
        return self._characterPacks(True)

    @Property('QVariantMap', notify=changed)
    def characterStyle(self):
        return self._characterStyle()

    @Property('QStringList', notify=changed)
    def characterNames(self):
        return self._characterNames()

    @Property(str, notify=appearanceChanged)
    def language(self):
        return self.store.data['ui']['language']

    @Property(float, notify=appearanceChanged)
    def fontScale(self):
        return self.store.data['ui']['fontScale']

    @Property(str, notify=appearanceChanged)
    def lineSpacing(self):
        return self.store.data['ui']['lineSpacing']

    @Property(str, notify=appearanceChanged)
    def iconStyle(self):
        return self.store.data['ui']['iconStyle']

    @Property(QObject, constant=True)
    def iconPacks(self):
        return self._icon_packs

    @Property(bool, notify=desktopSettingsChanged)
    def webviewAvailable(self):
        from .webview import configuration
        return configuration(self.store.data.get('desktop'))['available']

    @Slot(QWindow, QObject, result=QObject)
    def installWebBackdrop(self, window, view):
        from .webview import WebBackdrop
        if sys.platform == 'win32' and window and view:
            return WebBackdrop(window, view)

    @Slot(str, result=str)
    def normalizeWebUrl(self, raw):
        raw=raw.strip()
        if '://' not in raw: raw='https://'+raw
        url=QUrl(raw,QUrl.StrictMode)
        return url.toString(QUrl.FullyEncoded) if url.isValid() and url.scheme() in ('http','https') and url.host() and not url.userInfo() else ''

    @Property(str, constant=True)
    def userDataDirectory(self):
        return str(self.store.directory)

    def _hooks_workspace(self):
        view = getattr(self, '_view', None)
        if getattr(view, 'workspace', None):
            return view.workspace
        self.store.default_workspace.mkdir(exist_ok=True)
        return str(self.store.default_workspace)

    @Slot(result='QVariantMap')
    def hooksView(self):
        return {**self.user_hooks.inspect(self._hooks_workspace()),
                'hasApprovals': self.user_hooks.has_approvals}

    @Slot(str, 'QVariantMap', result=str)
    def createHook(self, source, config):
        """Save a draft through the same validation path as assistant proposals."""
        try:
            self.user_hooks.operation('hooks.add', {'source': source, 'config': config},
                                      self._hooks_workspace())
            return ''
        except (OSError, RuntimeError, ValueError, TypeError) as error:
            return str(error)

    @Slot(str, str, str, str, result=str)
    def manageHook(self, action, source, identifier, digest):
        workspace = self._hooks_workspace()
        if action == 'open':
            try:
                path = self.user_hooks.file_to_open(source, workspace)
                if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                    return 'Cannot open hook configuration'
                return ''
            except (OSError, ValueError) as error:
                return str(error)
        return self.user_hooks.manage(action, source, identifier, digest, workspace)

    chatChanged = Signal()
    messageCountChanged = Signal()
    readingPositionReady = Signal(str, int)
    transcriptChanged = Signal()
    viewChanged = Signal()
    viewAboutToChange = Signal()
    messageModelChanged = Signal()
    conversationEvicted = Signal(str)
    conversationViewsClosing = Signal()
    sidebarChanged = Signal()
    layoutChanged = Signal()
    toast = Signal(str)
    # Takes back a toast that no longer applies; Main.qml clears it only while it still shows that text.
    toastWithdrawn = Signal(str)
    requestDetailsRequested = Signal(str)
    webRequested = Signal(str, str)
    documentRequested = Signal(str, str, str)
    widgetDocumentRequested = Signal(str, str, str, str)
    taskFinished = Signal(str, str, bool, bool)
    jobDone = Signal(str, object)
    commonCatalogPreviewReady = Signal(str, 'QVariantMap')
    gitBashChecked = Signal(int, "QVariantMap")
    jobStarted = Signal(str)
    piCommandStarted = Signal(object, str)
    approvalRequested = Signal(object)
    approvalChanged = Signal()
    openVisionSettingsRequested = Signal()
    attachmentsChanged = Signal()
    contextUsageChanged = Signal()
    backgroundJobsChanged = Signal()
    backgroundJobOutputReceived = Signal("QVariantMap")
    reasoningChanged = Signal()
    reasoningDetectionChanged = Signal()
    retryChanged = Signal()

    @Property("QVariantMap", notify=retryChanged)
    def networkRetry(self):
        return self._view.network_retry

    @Property('QVariantList', notify=changed)
    def auxiliaryVisionModels(self):
        return self._auxiliaryVisionModels()

    @Property('QVariantList', notify=changed)
    def auxiliaryVideoModels(self):
        return self._auxiliaryVideoModels()

    @Property('QVariantList', notify=changed)
    def auxiliaryAudioModels(self):
        return self._auxiliaryAudioModels()

    @Property('QVariantList', notify=changed)
    def pluginSessionProfiles(self):
        from .plugin_sessions import profile_rows
        return profile_rows(self)

    @Property('QVariantList', notify=reasoningDetectionChanged)
    def pluginSessionModels(self):
        return [{'providerId': row['providerID'], 'model': row['id'], 'label': row['owned_by'] + ' / ' + row['id'],
                 'reasoningLevels': row['reasoningLevels']}
                for row in self.gateway.models()]

    @Slot(str, str, str, str, result=bool)
    @Slot(str, str, str, str, str, result=bool)
    def savePluginSessionModel(self, plugin, profile, model='', provider='', reasoningEffort=''):
        from .plugin_sessions import set_profile_model
        try:
            set_profile_model(self, plugin, profile, model, provider, reasoningEffort)
        except (ValueError, OSError, RuntimeError) as error:
            self.toast.emit(str(error))
            return False
        self.changed.emit()
        self.toast.emit('插件会话模型已更新，下一次输入时生效')
        return True

    @Slot(str, result=bool)
    def setDefaultReasoningEffort(self, value):
        """Set the effort inherited by new desktop sessions."""
        if value != 'off' and value not in self._reasoning_levels():
            self.toast.emit('请选择当前桌面模型支持的思考档位')
            return False
        ui = self.store.data['ui']
        previous = dict(ui)
        ui['reasoningEffort'] = value
        try:
            self.store.save()
        except (OSError, RuntimeError) as error:
            ui.clear()
            ui.update(previous)
            self.toast.emit(str(error))
            return False
        self.changed.emit()
        return True

    def _refresh_direct_im(self):
        bus = self._desktop_plugins.global_agents
        for record in bus.records.values():
            record.stale = True
        channel = bus.im_channel
        for run in tuple(channel.active.values()):
            if run.direct and not channel.is_trusted_direct_widget(run.widget):
                channel.cancel_run(run)

    @Slot(str, bool, result=bool)
    def setTrustedDirectImWidget(self, widgetId, enabled):
        trusted = self.store.data.setdefault('trustedDirectImWidgets', [])
        if enabled:
            entry = self._desktop_plugins.entries.get(widgetId, {})
            if (entry.get('builtin') or entry.get('lifecycle') != 'application'
                    or 'sessions.manage' not in entry.get('permissions', ())):
                return False
            if widgetId in trusted:
                return True
            trusted.append(widgetId)
        elif widgetId in trusted:
            trusted.remove(widgetId)
        else:
            return False
        self.store.save()
        self._refresh_direct_im()
        self.changed.emit()
        return True

    def _settings_changed_externally(self, keys, invalid):
        # Store.save() already merged the external values into memory.
        self.toast.emit('settings.json 无法解析，已另存为 settings.external-invalid.json' if invalid and not keys
                        else 'settings.json 在 Umeko 外被修改，已读入这些修改')
        if 'trustedDirectImWidgets' in keys:
            self._refresh_direct_im()
        if 'desktop' in keys and (pool := getattr(self, '_pool', None)):
            pool.subagent_admission.set_limit(self.desktopSettings['subagentConcurrency'])
            self._publish_web_policy()
        self.changed.emit()
        if 'chatWallpaper' in keys:
            self._chat_wallpaper.changed.emit()
        if 'remoteEnvironments' in keys:
            self.remoteEnvironmentsChanged.emit()
        if {'remoteNetworkEnabled', 'remoteNetworkProxy'}.intersection(keys):
            self._remote_network_settings_changed()
    proxyKeysChanged = Signal()
    editorText = Signal(str)
    composerChanged = Signal()
    childDraftScopeChanged = Signal()
    cancelComposerRequested = Signal()

    _draftImagesReady = Signal(object, object, object)
    _startupKernelVerifyFinished = Signal(object)

    def __init__(self, root: Path, parent=None, *, data_location=None, owns_profile_lock=False):
        super().__init__(parent)
        self.root = root
        self._startup_scheduler = StartupScheduler(self)
        self._startup_scheduler.phase1ReadyChanged.connect(self.startupPhase1ReadyChanged)
        self._startup_scheduler.phase2ReadyChanged.connect(self.startupPhase2ReadyChanged)
        self._app_about = AppAbout(self)
        self.store = Store(location=data_location)
        from .icon_packs import IconPacks
        self._icon_packs = IconPacks(self)
        self.user_hooks = UserHooks(self)
        self._imported_fonts = []
        if isinstance(QGuiApplication.instance(), QGuiApplication):
            from .interface_fonts import restore_fonts
            self._imported_fonts = restore_fonts(self.store.directory)
        self._owns_profile_lock = owns_profile_lock
        self._chat_wallpaper = ChatWallpaper(self.store, self)
        self._theme_marketplace = None
        self.store.external_change = self._settings_changed_externally
        self._remote_environments = RemoteEnvironments(self.store, self.remoteEnvironmentsChanged.emit)
        self._remote_service = RemoteServiceClient(self)
        self._remote_service.set_state_handler(self._remoteStateArrived.emit)
        self._remoteStateArrived.connect(lambda event: self._remote_environments.observe('desktop', event) if not self._closing else None)
        self._remoteOpCompleted.connect(self._on_remote_op_completed)
        self._workspace_executor = WorkspaceExecutor(self)
        self._ssh_config_hosts = []
        # Provider changes and externally merged settings still refresh these
        # small views. A local switch only emits its own section's notification.
        self.changed.connect(self.desktopSettingsChanged)
        self.changed.connect(self.auxiliaryVisionSettingsChanged)
        self.changed.connect(self.workspaceChanged)
        self.changed.connect(self.modelSelectionChanged)
        self.viewChanged.connect(self.compactionModelChanged)
        from .login_session import LoginStartupSettings
        # Main.qml reads the launch policy while constructing the window.
        self.cli_host = '--cli-host' in sys.argv
        self._login_startup = LoginStartupSettings(
            self, background=self.cli_host or '--login-startup' in sys.argv)
        self._init_characters()
        self.transcripts = TranscriptRepository(self.store.directory / 'cache/chat-index')
        self.store.data["themes"] = theme_library(self.store.data.get("themes"))
        if self.store.data["theme"] not in BASES and not any("custom:" + row["id"] == self.store.data["theme"] for row in self.store.data["themes"]):
            self.store.data["theme"] = "dark" if self.store.data["dark"] else "white"
        self._proxy_keys = KeyCatalog(self.store.data["server"]["keys"])
        self._created_proxy_key = {}
        self._proxy_usage_timer = QTimer(self)
        self._proxy_usage_timer.setInterval(2000)
        self._proxy_usage_timer.timeout.connect(self._sync_proxy_usage)
        self._proxy_usage_timer.start()
        self._appearance_save = QTimer(self)
        self._appearance_save.setSingleShot(True)
        self._appearance_save.setInterval(250)
        self._appearance_save.timeout.connect(self.store.save)
        self._viewport_save = QTimer(self)
        self._viewport_save.setSingleShot(True)
        self._viewport_save.setInterval(800)
        self._viewport_save.timeout.connect(self.store.save)
        self.adapter = load_adapter(self.store.directory)
        from .local_capabilities import LocalCapabilities
        self._local_capabilities = LocalCapabilities(self)
        # Keep the old on-disk location for compatibility with the sandbox
        # deny-read rule and existing installations. DatabaseManager derives
        # this path from Controller.store, never from a Cowork profile.
        from .database import DatabaseManager
        self._database = DatabaseManager(self)
        self._provider_plugins = ProviderPlugins(self)
        self._local_capabilities.connect_providers(self._provider_plugins)
        self.chatChanged.connect(self._provider_plugins.packageActivityChanged)
        self.changed.connect(self._provider_plugins.packageActivityChanged)
        self.gateway = Gateway(self.store, self.adapter, self._provider_plugins)
        self._provider_compatibility = {}
        self.gateway.diagnostics.changed.connect(self._refresh_provider_compatibility)
        self.appearanceChanged.connect(self._refresh_provider_compatibility)
        from .irodori_tts import IrodoriTtsService
        self._irodori_tts = IrodoriTtsService(self)
        self.gateway.irodori_tts = self._irodori_tts
        from .quotemem import QuoteMem
        self._quote_mem = QuoteMem(self)
        self.private_token = secrets.token_urlsafe(40)
        self.private_server = LocalServer(self.gateway, 0, self.private_token, private=True)
        self.public_server = None
        self._sessions = self.store.load_sessions()
        portrait_manifest = root / 'app/icons/portraits/manifest.json'
        self._welcome_portrait_count = json.loads(
            portrait_manifest.read_text(encoding='utf-8')
        )['count']
        self._welcome_greetings, self._welcome_portraits = [], []
        self._pool = PiSessionPool(self, limit=self.store.data['ui']['sessionCacheSize'],
                                   command_log_profile=self.store.directory)
        if self._owns_profile_lock:
            self._startup_scheduler.schedule(1, 'command_host', self._pool.start_command_host)
        self._pool.subagent_admission.set_limit(self.desktopSettings['subagentConcurrency'])
        self._background_job_output = None
        self._view = self._new_view()
        from .voice_input import VoiceInputController
        self._voice_input = VoiceInputController(self)
        self._voice_cloning = None
        from .completion_sound import CompletionSound
        self._task_completion_sound = CompletionSound(self)
        self._completion_sound_importing = False
        self._completion_sound_import_callback = None
        self._task_completion_sound.changed.connect(self._completion_sound_changed)
        self._task_completion_sound.selected.connect(self._import_completion_sound)
        self.desktopSettingsChanged.connect(self.taskCompletionSoundChanged)
        from .controller_tasks import TaskRecords
        self._task_records = TaskRecords(self)
        self._pool.touch(self._view, current=True)
        self._vision_setup = VisionSetup(self)
        self._pool.event.connect(self._handle_pi_event)
        from .conversation_views import ConversationViews
        self._chat_state = ChatStateRepository(self.store.directory, self)
        self._conversation_views = ConversationViews(self, capacity=5)
        self._conversation_views.evicted.connect(self.conversationEvicted)
        self._pool.idleViewExpired.connect(self._discard_idle_view)
        self._view_open_generation = 0
        self._stage_first_frame = False
        self._chat_model = self._conversation_views.select(self._view.key)
        self._streaming_timer = QTimer(self)
        self._streaming_timer.setSingleShot(True)
        self._streaming_timer.setInterval(50)
        self._streaming_timer.timeout.connect(self._publish_stream)
        self._pi_warmup = QTimer(self)
        self._pi_warmup.setSingleShot(True)
        self._pi_warmup.setInterval(350)
        self._pi_warmup.timeout.connect(self._warm_active_pi)
        self._last_sidebar_rows = None
        self._sidebar_inputs = None
        self._project_model = SidebarModel(self)
        self._sidebar_picker = SidebarPickerModel(self)
        self._project_workspace_keys = {}
        self._session_run_times = {}
        self._session_run_time_queue = {}
        self._session_run_time_running = False
        self._run_time_backfill_timer = QTimer(self)
        self._run_time_backfill_timer.setSingleShot(True)
        self._run_time_backfill_timer.setInterval(0)
        self._run_time_backfill_timer.timeout.connect(self._flush_run_time_backfill)
        self._session_lookup = None
        self._stream_projection = False
        self.chatChanged.connect(self._update_chat_model)
        self.chatChanged.connect(self._refresh_sidebar)
        from .draft_coordinator import DraftCoordinator
        self._draft_cache = DraftCoordinator(self._chat_state, self)
        self._draft_cache.failed.connect(self._draft_save_failed)
        self._draftImagesReady.connect(self._finish_image_submission)
        self._composer_generation = 1
        self._promoted_binding = None
        self._composing = set()
        self._pending_navigation = None
        self._project_drafts = {self._view.workspace: self._view}
        self._load_workspace_draft(self._view)
        self.attachmentsChanged.connect(self._draft_attachments_changed)
        self.editorText.connect(self._draft_text_changed)
        if QGuiApplication.instance():
            QGuiApplication.instance().aboutToQuit.connect(self._finish_drafts)
        self._chat_visible = True
        self._management_jobs = set()
        self._mcp_jobs = {}
        self._closing = False
        self._checking_cua_permissions = False
        self._transcript_warmup = None
        self._copy_request = 0
        self._side_selection_jobs = deque()
        self._selection_attachment = None
        self._selection_epoch = 0
        self.viewChanged.connect(self._invalidate_chat_selection)
        self._session_preview = SessionPreview(self)
        self._pool.bodyDiscarded.connect(self._on_body_discarded)
        self._pool.trim_prefetch = self._session_preview.trim_warm
        self._active_open_trace = None
        from .transcript_history import RecentHistory
        self._recent_history = RecentHistory(self)
        from .conversation_search import ConversationSearch
        self._chat_search = ConversationSearch(self)
        self._chat_search.jumpReady.connect(self._reveal_search_session)
        self._session_files = SessionFiles(self)
        from .session_group import SessionGroup
        self._session_group = SessionGroup(self)
        from .browser_control import BrowserSessions
        self._browser_sessions = BrowserSessions(self)
        self._document_preview = DocumentPreview(self, store=self.store)
        self._briefing_playback = None
        self._subagents = Subagents(self)
        self._pool.has_pending_input = self._subagents.has_pending_input
        from .side_chat import SideChat
        self._side_chat = SideChat(self)
        self._side_chat.changed.connect(self._recent_history.resumeRefresh)
        self.backgroundJobsChanged.connect(self._recent_history.resumeRefresh)
        self.chatChanged.connect(self._recent_history.resumeRefresh)
        self.changed.connect(self._recent_history.resumeRefresh)
        self._view.id = ""
        self._view.messages = []
        self._view.history = []
        self._view.busy = False
        self._view.process = None
        self._view.buffer = b""
        self._view.tool_status = ""
        self._view.resources = {"tools": [], "skills": [], "extensions": [], "diagnostics": []}
        self._view.file = ""
        self._view.tree = []
        self._collapsed_projects = set()
        self._expanded_projects = set()
        self._project_session_ids = {}
        self._show_archived = False
        for session in self._sessions:
            if not isinstance(session, dict):
                continue
            workspace = session.get("workspace")
            if isinstance(workspace, str) and workspace and not session.get("cowork"):
                self._ensure_project(workspace)
        self._kernel_busy = False
        self._last_send_error = ""
        self._latest = ""
        self._kernel_status = "就绪"
        self._external_pi_status = {
            "installed": False, "healthy": False, "path": "", "version": "", "customPath": "",
            "agentDir": "", "authExists": False, "error": "", "checking": False,
        }
        self._external_pi_check_serial = 0
        if self.store.data.get("desktop", {}).get("externalPiEnabled"):
            self._startup_scheduler.schedule(2, 'external_pi_refresh', self.refreshExternalPi)
        self._view.approval = {}
        self._release = root / "runtime/releases" / RELEASE_NAME
        from .windows_sandbox import WindowsSandbox
        self._windows_sandbox = WindowsSandbox(self)
        self._windows_sandbox.changed.connect(self._browser_sessions.check_policy)
        self._kernel_verify_lock = threading.Lock()
        self._kernel_verify_started = False
        self._kernel_verify_thread = None
        self._kernel_verify_event = threading.Event()
        self._kernel_verify_event.set()
        self._pending_kernel_candidate = None
        self._pending_pi_starts = []
        self._bundled_skills_thread = None
        self._startupKernelVerifyFinished.connect(
            self._finish_startup_kernel_verification, Qt.QueuedConnection
        )
        active = self.store.directory / "kernels/active.json"
        if active.exists():
            try:
                saved = json.loads(active.read_text(encoding="utf-8"))
                version = saved["version"]
                name = saved.get("directory", "coding-" + version)
                kernels = self.store.directory / "kernels"
                candidate = kernels / name
                if (not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", version)
                        or not re.fullmatch(r"(?:coding|factory)-[\w.-]+", name)
                        or candidate.resolve().parent != kernels.resolve()
                        or not (candidate / "manifest.json").is_file()):
                    raise ValueError("内核路径无效")
                if is_runtime_verified(candidate, self.root / "runtime/bridge.mjs"):
                    self._release = candidate
                    record_startup_phase("kernel_verify_done", status="cached")
                else:
                    self._pending_kernel_candidate = candidate
                    self._kernel_verify_event.clear()
                    self._kernel_status = "正在后台验证 Pi 内核…"
                    self._startup_scheduler.schedule(1, 'kernel_verify', self._begin_startup_kernel_verification)
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
                self._kernel_status = "已使用内置内核，可在此恢复配置"
        self.jobDone.connect(self._on_job_done)
        self._pi_management = PiManagement(self)
        from .umeko_control import UmekoControl
        self._umeko_control = UmekoControl(self)
        from .desktop_plugins import DesktopPlugins
        self._desktop_plugins = DesktopPlugins(self)
        self._pool.recordRetiring.connect(self._desktop_plugins.bridge.discard_call_replies)
        self._desktop_plugins.changed.connect(self._side_chat.changed)
        self.reasoningChanged.connect(self._side_chat.changed)
        self.reasoningDetectionChanged.connect(self._side_chat.changed)
        from .slash_commands import SlashCommands
        self._slash_commands = SlashCommands(self)
        self._reasoning_discovery = ReasoningDiscovery(self)
        self._context_discovery = ContextDiscovery(self)
        self._start_catalog_timer()
        from .cowork import Cowork
        self._cowork = Cowork(self)
        from .workbench import Workbenches
        self._workbenches = Workbenches(self)
        self._local_occupancy = None
        self._voice_input.stateChanged.connect(self._local_activity_changed)
        for source in (self._side_chat, self._database, self._quote_mem, self._cowork.study):
            source.changed.connect(self._local_activity_changed)
        self._cowork.resourceJobFinished.connect(self._umeko_control._worker_finished)
        from .composer_assist import ComposerAssist
        self._composer_assist = ComposerAssist(self)
        from .conversation_titles import ConversationTitles
        self._titles = ConversationTitles(self)
        self._task_recovery = TaskRecoveryStore(self.store.directory)
        self._auto_resume_done = False
        self._auto_resume_notified = False
        self._auto_resume_queue = deque()
        self._auto_resume_timer = QTimer(self)
        self._auto_resume_timer.setSingleShot(True)
        self._auto_resume_timer.timeout.connect(self._run_auto_resume)
        self._auto_resume_drain_timer = QTimer(self)
        self._auto_resume_drain_timer.setSingleShot(True)
        self._auto_resume_drain_timer.timeout.connect(self._drain_auto_resume_queue)
        if self._task_recovery.has_pending() and not any(
            flag in sys.argv for flag in ('--smoke', '--remote-environments-smoke', '--remote-workdir-smoke', '--install-update')
        ):
            self._auto_resume_timer.start(50)
        self._startup_scheduler.schedule(1, 'pi_warmup', self._pi_warmup.start)
        self._startup_scheduler.arm_fallback()

    @Property(bool, notify=startupPhase1ReadyChanged)
    def startupPhase1Ready(self):
        return self._startup_scheduler.phase1Ready

    @Property(bool, notify=startupPhase2ReadyChanged)
    def startupPhase2Ready(self):
        return self._startup_scheduler.phase2Ready

    @Slot()
    def notifyFirstFrameRendered(self):
        self._startup_scheduler.notify_first_frame(source='frame_swapped')

    @Slot()
    def ensureSettingsDependenciesReady(self):
        """Wake deferred warmups immediately when the user opens Settings early."""
        self._startup_scheduler.run_now('local_capabilities_refresh')
        self._startup_scheduler.run_now('windows_sandbox_status')

    @Slot()
    def checkComputerUsePermissions(self):
        if self._closing or self._checking_cua_permissions:
            return
        from .computer_use_permissions import check_permissions
        self._checking_cua_permissions = True
        self._job('computer-use-permissions', check_permissions)

    @Slot(str, result=bool)
    def openComputerUsePermission(self, permission):
        from .computer_use_permissions import open_settings
        return open_settings(permission)

    def _schedule_bundled_skills(self, source: Path):
        def run_install():
            if self._closing:
                return
            agent_dir = Path(
                self.store.data['agent'].get('agentDir')
                or os.environ.get('PI_CODING_AGENT_DIR')
                or Path.home() / '.pi/agent'
            )
            def work():
                from . import bundled_skills
                try:
                    try:
                        bundled_skills.install_bundled(source, agent_dir, cancelled=lambda: self._closing)
                    except TypeError:
                        # Tests may monkeypatch install_bundled with a 2-arg stub.
                        bundled_skills.install_bundled(source, agent_dir)
                except (OSError, ValueError) as error:
                    print('Bundled Skills could not be installed:', error, file=sys.stderr)
            thread = threading.Thread(target=work, name='umeko-bundled-skills', daemon=True)
            self._bundled_skills_thread = thread
            thread.start()
        self._startup_scheduler.schedule(1, 'bundled_skills', run_install)

    def _begin_startup_kernel_verification(self):
        lock = getattr(self, "_kernel_verify_lock", None)
        if lock is None:
            return
        with lock:
            candidate = getattr(self, "_pending_kernel_candidate", None)
            if candidate is None or getattr(self, "_kernel_verify_started", False) or getattr(self, "_closing", False):
                return
            self._kernel_verify_started = True
        import time as _time
        started = _time.monotonic()
        record_startup_phase("kernel_verify_start")

        def verify():
            outcome = {"ok": False, "value": None}
            try:
                if getattr(self, "_closing", False):
                    return
                verify_runtime(candidate, self.root / "runtime/bridge.mjs", skip_if_verified=True)
                with lock:
                    if not getattr(self, "_closing", False) and getattr(self, "_pending_kernel_candidate", None) == candidate:
                        self._release = candidate
                record_startup_phase(
                    "kernel_verify_done",
                    duration_ms=(_time.monotonic() - started) * 1000.0,
                    status="ok",
                )
                outcome = {"ok": True, "value": str(candidate)}
            except Exception as error:
                record_startup_phase(
                    "kernel_verify_done",
                    duration_ms=(_time.monotonic() - started) * 1000.0,
                    status="fallback",
                )
                outcome = {"ok": False, "value": str(error)}
            finally:
                event = getattr(self, "_kernel_verify_event", None)
                if event is not None:
                    event.set()
            if not getattr(self, "_closing", False):
                try:
                    self._startupKernelVerifyFinished.emit(outcome)
                except RuntimeError:
                    pass

        thread = threading.Thread(target=verify, name="umeko-kernel-verify", daemon=True)
        self._kernel_verify_thread = thread
        thread.start()

    def _wait_for_startup_kernel_verification(self):
        """Block a background worker thread until startup kernel verification settles."""
        event = getattr(self, "_kernel_verify_event", None)
        if getattr(self, "_pending_kernel_candidate", None) is None or event is None or event.is_set():
            return
        if threading.current_thread() is threading.main_thread():
            self._begin_startup_kernel_verification()
            return
        self._begin_startup_kernel_verification()
        while not getattr(self, "_closing", False) and not event.wait(0.05):
            pass

    @Slot(object)
    def _finish_startup_kernel_verification(self, result):
        if getattr(self, "_closing", False):
            return
        lock = getattr(self, "_kernel_verify_lock", None)
        if lock is not None:
            with lock:
                candidate = getattr(self, "_pending_kernel_candidate", None)
                self._pending_kernel_candidate = None
                event = getattr(self, "_kernel_verify_event", None)
                if event is not None:
                    event.set()
                if result.get("ok") and result.get("value"):
                    self._release = Path(result["value"])
                    self._kernel_status = "就绪"
                elif candidate is not None:
                    self._kernel_status = "已使用内置内核，可在此恢复配置"
        pending_list = getattr(self, "_pending_pi_starts", None)
        pending = list(pending_list) if pending_list else []
        if pending_list is not None:
            pending_list.clear()
        self.changed.emit()
        for item in pending:
            self._resume_pi_start(*item)
        warmup = getattr(self, "_pi_warmup", None)
        view = getattr(self, "_view", None)
        if (warmup is not None and view is not None and not self._closing
                and not view.process and not view.busy and not pending):
            warmup.start()

    def _resume_pi_start(self, record, payload, plugin_policy):
        session_files = getattr(self, "_session_files", None)
        pending_ids = getattr(session_files, "pending", ()) if session_files is not None else ()
        deleted_ids = getattr(session_files, "deleted", ()) if session_files is not None else ()
        if (self._closing or record.cancelled or record.process is not None
                or record.phase != "loading"
                or record.id in pending_ids or record.id in deleted_ids):
            return
        record.tool_status = "正在加载 Pi"
        try:
            self._start_pi(record, payload, plugin_policy)
        except (RuntimeError, OSError) as error:
            self._pi_start_failed(record, error, plugin_policy)

    @Property(QObject, constant=True)
    def composerAssist(self):
        return self._composer_assist

    @Property(QObject, constant=True)
    def remoteFiles(self):
        return self._remote_chat_files()

    def _remote_chat_files(self):
        # Created on first use (QML reads it when a chat with file rows loads).
        files = getattr(self, '_remote_files', None)
        if files is None:
            from .remote_chat_files import RemoteChatFiles
            files = self._remote_files = RemoteChatFiles(self)
        return files

    @Property(QObject, constant=True)
    def loginStartup(self):
        return self._login_startup

    @Property(QObject, constant=True)
    def windowsSandbox(self):
        return self._windows_sandbox

    @Property(QObject, constant=True)
    def slashCommands(self):
        return self._slash_commands

    @Property(QObject, constant=True)
    def remoteProjectConfig(self):
        return self._remote_project_config_service()

    def _remote_project_config_service(self):
        """Server-side project configuration of remote projects, created on first use."""
        config = getattr(self, '_remote_project_config', None)
        if config is None:
            from .remote_project_config import RemoteProjectConfig
            config = self._remote_project_config = RemoteProjectConfig(self)
        return config

    @Property(QObject, constant=True)
    def piManagement(self):
        return self._pi_management

    @Property(bool, notify=chatChanged)
    def historyOnly(self):
        return self._view.history_only

    @Property(QObject, constant=True)
    def sessionPreview(self):
        return self._session_preview

    @Property(QObject, constant=True)
    def recentHistory(self):
        return self._recent_history

    @Property(QObject, constant=True)
    def chatSearch(self):
        return self._chat_search

    @Property(QObject, constant=True)
    def browserSessions(self):
        return self._browser_sessions

    @Property(QObject, notify=viewChanged)
    def browserControl(self):
        return self._browser_sessions.channel(self._view)

    @Property(QObject, constant=True)
    def documentPreview(self):
        return self._document_preview

    @Property(QObject, constant=True)
    def briefingPlayback(self):
        if self._briefing_playback is None:
            from .briefing_playback import BriefingPlayback
            self._briefing_playback = BriefingPlayback(self)
        return self._briefing_playback

    @Property(QObject, constant=True)
    def subagents(self):
        return self._subagents

    @Property(QObject, constant=True)
    def sideChat(self):
        return self._side_chat

    @Property(QObject, constant=True)
    def providerPlugins(self):
        return self._provider_plugins

    @Property(QObject, constant=True)
    def desktopPlugins(self):
        return self._desktop_plugins

    @Property(QObject, constant=True)
    def sessionGroup(self):
        return self._session_group

    @Property(QObject, constant=True)
    def workbenches(self):
        return self._workbenches

    def _new_view(self, workspace=None):
        if not self._welcome_greetings:
            self._welcome_greetings = list(GREETINGS)
            secrets.SystemRandom().shuffle(self._welcome_greetings)
        if not self._welcome_portraits:
            self._welcome_portraits = list(range(self._welcome_portrait_count))
            secrets.SystemRandom().shuffle(self._welcome_portraits)
        provider, model = self.store.data["selectedProvider"], self.store.data["selectedModel"]
        if self.store.data.get("selectedModelGroup") and self.modelGroupReady:
            provider, model = GROUP_SELECTION
        return SessionState(workspace=self.store.data["workspace"] if workspace is None else workspace,
            reasoning_effort=reconcile_effort(self.store.data["ui"].get("reasoningEffort", "off"), self._reasoning_levels()),
            model=model, provider=provider, greeting=self._welcome_greetings.pop(), portrait=self._welcome_portraits.pop(),
            database_enabled=None)

    def _on_body_discarded(self, key, epoch):
        record = self._pool.records.get(key)
        if record is not None and record.body_epoch == epoch:
            record.sync_preview = None
        self._session_preview.invalidate_record(key, epoch)
        if key != self._view.key:
            self._conversation_views.discard(key)

    def _discard_idle_view(self, record):
        # Keep the snapshot, draft and live tail. Only the decoded pages and
        # presentation model are disposable; reopening can page the same index.
        views = self._conversation_views
        if record is self._view or record.key == views.current:
            return

        def databases(snapshot):
            if snapshot is not None:
                yield snapshot.database
                if snapshot.extends is not None:
                    yield snapshot.extends.database

        # A complete index can extend a separate, recently displayed tail.
        # Keep both page sets warm if another session shares the same index.
        unused = set(databases(record.transcript))
        for other in self._pool.records.values():
            if other is not record:
                unused.difference_update(databases(other.transcript))
        views.trim()
        if record.key in views.models:
            if record.key in list(views.models)[-3:]:
                return
            views.models[record.key].trimRetainedHistory()
        for database in unused:
            self.transcripts.cache.discard(database)

    def _activate(self, record, *, existing_project=False):
        if record.draft_deleted or self._defer_composer_navigation(
                lambda: self._activate(record, existing_project=existing_project)):
            return
        trace = getattr(self, '_active_open_trace', None)
        self._active_open_trace = None
        if trace is not None and record.id and trace.session_id != sanitize_token(record.id):
            trace = None
        t_model = time.monotonic() if trace is not None else 0.0
        self._session_preview.cancel()
        previous = self._view
        if previous is not record and self.deferredApproval:
            self.deferredApproval.pop('reviewing', None)
        if previous is not record and previous.speculative and not self._pool.protected(previous):
            self._pool.retire(previous)
        self._streaming_timer.stop()
        voice = getattr(self, '_voice_input', None)
        if previous is not record and voice is not None and voice.destination != 'global':
            voice.cancel()
        self.viewAboutToChange.emit()
        draft_cache = getattr(self, "_draft_cache", None)
        if draft_cache is not None:
            self._save_draft(previous)
            draft_cache.flush()
        if previous is not record and not previous.cowork:
            for attachment in previous.attachments:
                if attachment.get('localFile') and attachment.get('kind') == 'image':
                    attachment.pop('data', None)
        if draft_cache is not None:
            self._load_draft(record)
            self._composer_generation += 1
            self._promoted_binding = None
        self._chat_state.submit()
        previous_approval = self._dangerous_allowed(self._view)
        settings = self.store.data
        model_keys = ("selectedProvider", "selectedModel", "selectedModelGroup")
        previous_model = tuple(settings.get(key) for key in model_keys)
        previous_workspace = (settings["workspace"], settings["activeProject"])
        previous_projects = (len(settings["projects"]), len(settings["removedProjects"]))
        if previous is not record and self.blankConversation():
            self._conversation_views.discard(previous.key)
        self._view = record
        cached = self._conversation_views.models.get(record.key)
        scope = ScopeKey.session(record)
        # Legacy settings contain unversioned row numbers. Start at the
        # tail once when migrating them, then use only scoped positions.
        meta = settings['sessionMeta'].get(record.id, {})
        legacy = meta.pop('viewport', None)
        saved_position = self._chat_state.get(scope) if legacy is None else None
        record.pending_viewport = None
        live = (record.loaded and record.transcript is None and record.scroll_source == id(record.messages)
                and record.scroll_revision == record.live_revision
                and 0 <= record.scroll_native < len(record.messages)
                and id(record.messages[record.scroll_native]) == record.scroll_message
                and (record.projection_dirty_from is None or record.projection_dirty_from > record.scroll_native))
        if live and not saved_position and not record.follow_tail:
            from .chat_state import ViewportState
            saved_position = ViewportState(False, record.scroll_entry, record.scroll_segment,
                                           record.scroll_index, record.scroll_y)
        # A dirty indexed projection must not be revived from a persisted row.
        if record.transcript is not None and record.projection_dirty_from is not None:
            saved_position = None
        restore = not _can_restore_viewport(record, cached)
        if restore:
            record.scroll_index, record.scroll_y, record.follow_tail = -1, 0.0, True
            record.scroll_body = None
        self._view_open_generation += 1
        model = self._conversation_views.select(record.key, self._view_open_generation,
                                                staged=self._stage_first_frame and record.follow_tail)
        if model is not self._chat_model:
            self._chat_model = model
            self.messageModelChanged.emit()
            self.messageCountChanged.emit()
        self._pool.touch(record, current=True, dirty=False)
        if draft_cache is not None and previous is not record and not previous.id and not previous.cowork:
            self._trim_workspace_slots()
        # The Cowork landing page has no instance or folder. Visiting it
        # must not clear the active coding project (or persist an empty one).
        if not self._cowork.active:
            if record.workspace:
                project = self._ensure_project(record.workspace, reopen=True)
                self.store.data.update(workspace=project["path"], activeProject=project["id"])
            else:
                self.store.data.update(workspace="", activeProject="")
        # The index can name a deleted supplier or a retired pre-plugin model.
        # Keep a valid historical selection; otherwise use the current selection.
        if not record.external_pi:
            available = [(p["id"], m["alias"]) for p in self.store.data["providers"]
                         if p["api"] not in MULTIMODAL_APIS and (p["api"] != "internal" or getattr(self.gateway.adapter, "ready", True))
                         for m in p["models"] if m.get("hidden") is not True]
            if self.modelGroupReady:
                available.append(GROUP_SELECTION)
            historical = record.pending_selection or (record.provider, record.model)
            current = (self.store.data["selectedProvider"], self.store.data["selectedModel"])
            selected = historical if historical in available else current if current in available else next(iter(available), ("", ""))
            if not record.busy and historical != selected:
                if record.process and historical == GROUP_SELECTION:
                    record.stale = True
                record.provider, record.model = selected
                record.context_usage = {}
            if record.pending_selection and record.pending_selection != selected:
                record.pending_selection = selected if selected != (record.provider, record.model) else None
            self._remember_model_selection(*selected)
            self._reconcile_reasoning(record)
            self._reasoning_discovery.sync_active()
        self._mark_read(record)
        self._viewport_save.start()
        self._cowork.view_changed(previous)
        # Switching between existing projects only changes the active workspace.
        workspace_changed = previous_workspace != (settings["workspace"], settings["activeProject"])
        projects_changed = previous_projects != (len(settings["projects"]), len(settings["removedProjects"]))
        model_changed = previous_model != tuple(settings.get(key) for key in model_keys)
        cowork_changed = previous.cowork != record.cowork or (
            record.cowork and previous.workspace != record.workspace)
        # An existing project's draft has no session id. It needs the same
        # workspace notification as an existing saved session.
        if (model_changed or projects_changed
                or (workspace_changed and (not record.workspace or (not record.id and not existing_project)))
                or previous_approval != self._dangerous_allowed(record)):
            self.changed.emit()
        elif workspace_changed or cowork_changed:
            self.workspaceChanged.emit()
        self.chatChanged.emit()
        if restore and saved_position:
            live = live and model.native_row(saved_position.row) == record.scroll_native
            decision = resolve_viewport(saved_position, model, live=live, located=record.located_entry)
            record.located_entry = None
            if decision.mode == 'await_history':
                record.pending_viewport = saved_position
                record.history_wanted = True
            elif decision.row >= 0:
                self.saveViewport(decision.row, saved_position.offset, False)
        self.attachmentsChanged.emit()
        self.approvalChanged.emit()
        self.editorText.emit(record.draft)
        self.contextUsageChanged.emit()
        self.reasoningChanged.emit()
        self.retryChanged.emit()
        self.backgroundJobsChanged.emit()
        self.viewChanged.emit()
        # Database UI derives session scope and enablement from the selected
        # record. Notify it directly when the selected chat changes. The
        # signal must not be wired back to Controller.changed, which would
        # create a notification loop during ordinary settings updates.
        self.database.changed.emit()
        self.agentResourcesChanged.emit()
        if previous.external_pi != record.external_pi or record.external_pi:
            self.externalPiChanged.emit()
            self.modelSelectionChanged.emit()
            self.reasoningDetectionChanged.emit()
        if record.transcript is not None and record.transcript.partial:
            self._recent_history.complete(record)

        if trace is not None:
            trace.model_ms += (time.monotonic() - t_model) * 1000.0
            if record.transcript is not None:
                trace.partial = bool(record.transcript.partial)
            trace.emit()

        # Reopening a crashed cached kernel uses the existing recovery command.
        if record.crashed and not self._pool.protected(record):
            self._command_pi('inspect', record=record)
        elif not record.process:
            self._pi_warmup.start()

    def _sidebar_records(self):
        # Match PiSessionPool.find's first match, including during ID promotion.
        records = {}
        for record in self._pool.records.values():
            if record.id:
                records.setdefault(record.id, record)
        return records

    def _sidebar_stream_inputs(self, rows, *, snapshot):
        """Compare live inputs directly with the last full projection's snapshot."""
        # Prime the comparison on the running notification, not during idle
        # navigation. An unexpected stream without a snapshot rebuilds once.
        if self._closing or (not self._stream_projection and self._view.phase != "running"):
            return None
        data = self.store.data
        metadata = data.get("sessionMeta")
        if not isinstance(metadata, dict):
            return None
        projects = data["projects"]
        sessions = self._sessions
        # Visibility changes invalidate the structural snapshot below. Reading
        # hidden flags can otherwise enqueue transcript scans for collapsed rows.
        visible = {row["id"] for row in rows if row["kind"] == "session"}
        records = self._sidebar_records()
        flags = {}
        for session in sessions:
            if not isinstance(session, dict) or not isinstance(session.get("id"), str):
                return None
            sid = session["id"]
            # Background records can finish while the current view streams.
            # Legacy inline histories also supply mutable activity timestamps.
            if sid in visible and (sid in records or session.get("messages") or session.get("history")):
                flags[sid] = self._session_row_flags(sid, session, records.get(sid))
            elif sid in records and records[sid].prompt_started_at:
                # A background turn can bring a hidden session into the visible list.
                flags[sid] = (records[sid].phase, records[sid].prompt_started_at)
        # Lists and their entries are edited in place. Copy only on a full
        # refresh, never per text delta. lastTurn is itself a mutable mapping.
        if snapshot:
            if not all(isinstance(p, dict) for p in projects):
                return None
            projects = [p.copy() for p in projects]
            sessions = [s.copy() for s in sessions]
            saved = {}
            for sid, meta in metadata.items():
                if not isinstance(meta, dict):
                    return None
                saved[sid] = meta.copy()
                if isinstance(meta.get("lastTurn"), dict):
                    saved[sid]["lastTurn"] = meta["lastTurn"].copy()
            metadata = saved
        state = (self._collapsed_projects, self._expanded_projects, data["removedProjects"], self._management_jobs,
                 self._session_files.pending, self._session_run_times)
        return (
            self._view.key, self._view.id, self._show_archived, data["activeProject"],
            data["desktop"]["autoCollapseProjectSessions"],
            projects, sessions, metadata, flags,
            tuple(value.copy() for value in state) if snapshot else state,
        )

    def _refresh_sidebar(self):
        if self._cowork.active:
            self._sidebar_inputs = None
            self._cowork.refresh_rows()
            return
        if (self._stream_projection and self._last_sidebar_rows is not None
                and self._sidebar_inputs is not None
                and self._sidebar_stream_inputs(self._last_sidebar_rows, snapshot=False) == self._sidebar_inputs):
            return
        rows = self._project_rows()
        self._sidebar_inputs = self._sidebar_stream_inputs(rows, snapshot=True)
        if rows != self._last_sidebar_rows:
            self._last_sidebar_rows = rows
            self._project_model.update(rows)
            self.sidebarChanged.emit()
        self._sidebar_picker.refresh()

    @Property(QObject, notify=messageModelChanged)
    def messageModel(self):
        return self._chat_model

    def _update_chat_model(self):
        count = self._chat_model.rowCount()
        active = frozenset({self._view.compaction_event_id}) if self._view.process and self._view.compaction_running else frozenset()
        live = frozenset(identifier for identifier, row in self._view.subagents.items()
                         if row.get("status") in ("queued", "running")) if self._view.process else frozenset()
        if self._view.transcript and self._view.transcript.active_compactions != active:
            self._view.transcript = replace(self._view.transcript, active_compactions=active)
        old_snapshot, snapshot = self._chat_model.snapshot, self._view.transcript
        stable = _stable_display_prefix(old_snapshot, snapshot)
        if not stable or not self._chat_model.reconcile_snapshot(
                snapshot, stable, consume_live=not self._view.messages):
            self._chat_model.set_snapshot(snapshot)
        # Live children are view state: only the rows of the current snapshot
        # that store them are re-read.
        self._chat_model.set_live_subagents(live)
        dirty = self._view.projection_dirty_from
        if dirty is None and self._stream_projection:
            dirty = max(0, len(self._view.messages) - 1)
        self._chat_model.update(self._view.messages, dirty_from=dirty, preparing_tools=self._view.preparing_tools)
        self._view.projection_dirty_from = None
        if count != self._chat_model.rowCount():
            self.messageCountChanged.emit()

    @Property(int, notify=messageCountChanged)
    def messageCount(self):
        return self._chat_model.rowCount()

    @Property(float, notify=viewChanged)
    def scrollPosition(self):
        return self._view.scroll_y

    @Property(int, notify=viewChanged)
    def scrollAnchor(self):
        return self._view.scroll_index

    @Property(bool, notify=viewChanged)
    def followTail(self):
        return self._view.follow_tail

    @Slot(int, float, bool)
    def saveViewport(self, index, position, follow):
        if index < 0:
            return
        # Keep a row and its offset, since estimated heights can change offscreen.
        self._view.scroll_index, self._view.scroll_y, self._view.follow_tail = index, position, follow
        record = self._view
        record.scroll_body = None if follow else _indexed_viewport_body(self._chat_model.snapshot, index)
        record.scroll_source = id(record.messages)
        record.scroll_revision = record.live_revision
        record.scroll_native = self._chat_model.native_row(index)
        record.scroll_message = (id(record.messages[record.scroll_native])
                                 if 0 <= record.scroll_native < len(record.messages) else 0)
        if record.pending_viewport:
            if follow:
                return
            record.pending_viewport = None
        state = capture(self._chat_model, index, position, follow)
        record.scroll_entry, record.scroll_segment = state.anchor_entry_id, state.anchor_segment
        if record.id not in self._session_files.deleted:
            self._chat_state.put(ScopeKey.session(record), state)

    @Slot(str, float)
    def recordConversationImages(self, key, size):
        self._conversation_views.set_images(key, max(0, int(size)))

    @Slot(result=float)
    def conversationCacheBytes(self):
        return self._conversation_views.retained_bytes()

    @Slot()
    def enableFirstFrameStaging(self):
        self._stage_first_frame = True

    def _mark_read(self, record):
        if record.id and self._chat_visible:
            self.store.data["sessionMeta"].setdefault(record.id, {})["unread"] = False

    @Slot(bool)
    def setConversationVisible(self, visible):
        self._chat_visible = visible
        if visible:
            self._mark_read(self._view)
            self.store.save()
            self.chatChanged.emit()

    @Slot(QObject)
    def watchDraftComposition(self, editor):
        from .input_method import DraftComposition
        guard = editor.findChild(DraftComposition)
        if guard is None:
            guard = DraftComposition(editor, self)
        guard.watch()

    @Slot()
    def cancelDraftComposition(self):
        self.cancelComposerRequested.emit()

    @Slot(str, int, bool)
    def setComposerComposing(self, scope, generation, composing):
        if generation == self._composer_generation and scope in (
                self._draft_scope(self._view).encode(), self._promoted_binding):
            self.setPaneComposing('main', composing)

    @Slot(str, bool)
    def setPaneComposing(self, token, composing):
        if composing:
            self._composing.add(token)
        else:
            self._composing.discard(token)
            if not self._composing and self._pending_navigation:
                # The final textChanged can follow composingChanged in the same event.
                QTimer.singleShot(0, self, self._resume_navigation)

    @Slot(result=bool)
    def deferPaneDismiss(self):
        composing = getattr(self, "_composing", None)
        if not composing or not composing.intersection({'side', 'subagent', 'global_agent'}):
            return False
        return self._defer_composer_navigation(self.paneDismissReady.emit)

    paneDismissReady = Signal()

    def _resume_navigation(self):
        if not self._closing and not self._composing and self._pending_navigation:
            navigate, self._pending_navigation = self._pending_navigation, None
            navigate()

    def _defer_composer_navigation(self, navigate):
        if not getattr(self, "_composing", None):
            self._pending_navigation = None
            return False
        self._pending_navigation = navigate
        self.cancelDraftComposition()
        return True

    def _draft_save_failed(self, reason):
        if reason == 'conflict':
            self.toast.emit('草稿已在其他窗口更改，本次修改未保存，请重新打开会话')
            return
        if reason == 'read':
            self.toast.emit('草稿读取失败，请重新打开会话重试')
            return
        self.toast.emit('草稿保存失败，请检查存储空间或清理旧草稿')

    def _finish_drafts(self):
        draft_cache = getattr(self, "_draft_cache", None)
        if draft_cache is not None:
            draft_cache.close()

    def _draft_scope(self, record, kind='session', child=''):
        stable = ScopeKey.session(record, kind, child)
        if stable:
            return stable
        if record.draft_scope is None:
            record.draft_scope = ScopeKey.for_workspace(
                self, record.workspace, uuid.uuid4().hex,
                'external_pi' if record.external_pi else 'builtin')
        scope = record.draft_scope
        return scope if kind == 'session' else ScopeKey(kind, scope.encode(), child, scope.runtime)

    def _migrate_draft(self, record, old_scope):
        target = ScopeKey.session(record)
        if not target or not old_scope or old_scope.kind != 'workspace_draft' or record.draft_deleted:
            return
        draft_cache = getattr(self, "_draft_cache", None)
        if draft_cache is None:
            return
        if not draft_cache.migrate(old_scope, target):
            # A conflicting UUID already owns its input. Leave the unsent
            # workspace draft accessible and bind the existing session snapshot.
            self._draft_save_failed('migration')
            record.draft_loaded = False
            record.draft, record.attachments = '', []
            from .remote_attachments import cancel_removed
            cancel_removed(self)
            self._load_draft(record)
        if pending := getattr(record, '_composer_submission', None):
            from dataclasses import replace
            if pending.scope == old_scope:
                record._composer_submission = replace(pending, scope=target)
        record.draft_scope = None
        for key, slot in list(self._project_drafts.items()):
            if slot is record:
                del self._project_drafts[key]
        if record is self._view:
            self.childDraftScopeChanged.emit()
            if 'main' in self._composing:
                # Keep the editor's pre-promotion binding until the final IME event.
                self._promoted_binding = old_scope.encode()
            else:
                self._composer_generation += 1
                self.composerChanged.emit()

    def _load_workspace_draft(self, record):
        scope = self._draft_scope(record)
        drafts = self._draft_cache.list_workspace(scope.owner, scope.runtime)
        if drafts:
            record.draft_scope = drafts[0]
        self._load_draft(record)

    def _load_draft(self, record):
        if record.draft_loaded or record.cowork or record.draft_deleted:
            return
        if not record.draft_read_failed and (record.draft or record.attachments):
            record.draft_loaded = True
            return
        scope = self._draft_scope(record)
        if scope.kind == 'workspace_draft':
            # Blank conversations have no native roster after restart. Recover
            # the child identities once, without loading unrelated payloads.
            for child in self._draft_cache.repository.workspace_scopes():
                if child.kind == 'subagent' and child.child and child.workspace_parent() == scope:
                    record.subagents.setdefault(child.child, dict(
                        id=child.child, type=child.child, task=child.child,
                        status='stopped', recoveredDraft=True))
        state = self._draft_cache.get(scope)
        record.draft_read_failed = bool(state.get('loadFailed'))
        if record.draft_read_failed:
            return
        record.draft_loaded = True
        if state:
            from .draft_attachments import report_removed, restore_attachments
            record.draft = state['text']
            valid, missing = restore_attachments(state['attachments'])
            record.attachments = valid
            for item in valid:
                if item.get('source') == 'local' and item.get('localFile'):
                    item.pop('source', None)
            for item in valid:
                if item.get('kind') == 'image' and item.get('localFile'):
                    item['preview'] = QUrl.fromLocalFile(item['path']).toString()
            if missing or any(item.get("unavailable") for item in valid):
                self._draft_cache.update(scope, attachments=valid, immediate=True)
            if missing:
                report_removed(self, missing)
            if any(item.get('restoredLocal') and item.get('sha256') for item in valid):
                from .remote_attachments import service
                service(self).verify_restored(lambda: record.attachments,
                                              lambda: self._attachment_upload_changed(record))

    def _save_draft(self, record, **positions):
        if record.cowork or record.draft_deleted or not record.draft_loaded:
            return 0
        scope = self._draft_scope(record)
        revision = self._draft_cache.update(scope, text=record.draft,
                                            attachments=record.attachments, **positions)
        if not revision and scope.kind == 'workspace_draft' and scope.child.startswith(RECOVERY_PREFIX):
            record.draft = self._draft_cache.get(scope)['text']
            if record is self._view:
                self.editorText.emit(record.draft)
        return revision

    def _attachment_upload_changed(self, record):
        if record is self._view:
            self.attachmentsChanged.emit()
        else:
            self._save_draft(record)

    def _draft_attachments_changed(self):
        self._save_draft(self._view)

    def _draft_text_changed(self, text):
        self._save_draft(self._view)
        self.composerChanged.emit()

    @Slot(result='QVariantMap')
    def composerSnapshot(self):
        record = self._view
        scope = self._draft_scope(record)
        state = {} if record.draft_read_failed else self._draft_cache.get(scope)
        end = len(record.draft.encode('utf-16-le')) // 2
        return dict(scopeKey=scope.encode(), promotedFrom=self._promoted_binding or '',
                    generation=self._composer_generation, loadFailed=record.draft_read_failed,
                    text=record.draft, cursor=state.get('cursor', end),
                    anchor=state.get('anchor', end), scrollY=state.get('scrollY', 0.0))

    @Slot(str, int, str, int, int, float)
    def updateComposer(self, scope, generation, text, cursor, anchor, scroll):
        if (generation != self._composer_generation or self._view.draft_deleted
                or scope not in (self._draft_scope(self._view).encode(), self._promoted_binding)):
            return
        self._edit_draft(text)
        self._save_draft(self._view, cursor=cursor, anchor=anchor, scrollY=scroll)

    @Slot()
    def flushComposerRestore(self):
        self._draft_cache.flush()

    @Slot(str)
    def setDraft(self, text):
        self._edit_draft(text)
        self._save_draft(self._view)

    def _edit_draft(self, text):
        if self._view.draft_read_failed:
            return
        self._view.draft = text
        target = getattr(self._view, 'staged_starter', None)
        if target:
            question = target[0]
            if not text.strip() or text.strip() != str(question).strip():
                self._view.staged_starter = None

    @Property(str, notify=chatChanged)
    def greeting(self):
        return self._view.greeting

    @Property(int, notify=chatChanged)
    def portrait(self):
        return self._view.portrait

    @Property("QVariantList", notify=chatChanged)
    def queuedMessages(self):
        result = []
        for row in self._view.queue:
            text, attachments = split_attachments(row["text"])
            result.append({**row, "text": text, "attachments": attachments})
        for row in getattr(self._view, "pending_prompts", ()):
            display = row.get("displayText") or row.get("text", "")
            text, attachments = split_attachments(display)
            if not attachments and row.get("attachments"):
                attachments = list(row["attachments"])
            result.append({
                "id": row["id"],
                "text": text,
                "attachments": attachments,
                "mode": row.get("mode", "followUp"),
                "deferred": True,
                "pendingLocal": True,
            })
        return result

    @Property(bool, notify=chatChanged)
    def loading(self):
        return self._view.busy and self._view.phase != "running"

    @Property(bool, notify=chatChanged)
    def running(self):
        return self._view.phase == "running" or (self._view.busy and self._view.action in ('prompt', 'widget-notify', 'resume-model', 'staged-continue') and self._view.prompt_started is not None)

    @Property("QVariantMap", notify=chatChanged)
    def turnStatus(self):
        return self._turn_status(self._view)

    @Property(int, notify=chatChanged)
    def runningCount(self):
        return sum(record.phase == "running" for record in self._pool.records.values())

    def _queue_run_time_backfill(self, session_id, file_path):
        if not session_id or not file_path or getattr(self, "_closing", False):
            return
        queue = getattr(self, "_session_run_time_queue", None)
        timer = getattr(self, "_run_time_backfill_timer", None)
        if queue is None or timer is None:
            return
        queue[session_id] = file_path
        if not getattr(self, "_session_run_time_running", False) and not timer.isActive():
            timer.start()

    def _invalidate_session_run_time(self, session_id, file_path="", *, drop_cached=False):
        if not session_id:
            return
        if drop_cached:
            run_times = getattr(self, "_session_run_times", None)
            if isinstance(run_times, dict):
                run_times.pop(session_id, None)
            queue = getattr(self, "_session_run_time_queue", None)
            if isinstance(queue, dict):
                queue.pop(session_id, None)
        if file_path:
            self._queue_run_time_backfill(session_id, file_path)

    def _flush_run_time_backfill(self):
        if getattr(self, "_closing", False) or getattr(self, "_session_run_time_running", False):
            return
        queue = getattr(self, "_session_run_time_queue", None)
        if not queue:
            return
        batch = dict(queue)
        queue.clear()
        run_times = getattr(self, "_session_run_times", None)
        existing = {sid: run_times.get(sid) for sid in batch} if isinstance(run_times, dict) else {}
        self._session_run_time_running = True

        def scan():
            results = {}
            for sid, file_path in batch.items():
                if getattr(self, "_closing", False):
                    break
                try:
                    info = Path(file_path).stat()
                    mtime_ns = getattr(info, "st_mtime_ns", 0)
                    size = info.st_size
                except OSError:
                    results[sid] = (file_path, -1, -1, 0)
                    continue
                prev = existing.get(sid)
                if prev is not None and len(prev) == 4 and prev[0] == file_path and prev[1] == mtime_ns and prev[2] == size:
                    results[sid] = prev
                    continue
                # Keep undated turns distinct from both empty files and real
                # timestamps. The cache already contains mtime for the label.
                ts = extract_jsonl_last_run_ms(file_path, fallback_to_mtime=False)
                results[sid] = (file_path, mtime_ns, size, ts)
            return results

        self._job("session-run-times", scan)

    def _session_activity(self, session_id, *, session=None, record=None, meta=None, queue_backfill=True):
        """Return (conversation time, file time fallback). Only the first determines order."""
        if not session_id:
            return 0, 0
        if meta is None:
            store = getattr(self, "store", None)
            data = getattr(store, "data", {}) if store is not None else {}
            raw_meta = data.get("sessionMeta", {}).get(session_id) if isinstance(data, dict) else None
            meta = raw_meta if isinstance(raw_meta, dict) else {}
        ts = normalize_epoch_ms(meta.get("lastRunAt"))
        if ts > 0:
            return ts, 0
        last_turn = meta.get("lastTurn")
        if isinstance(last_turn, dict):
            ts = normalize_epoch_ms(last_turn.get("finishedAt"))
            if ts > 0:
                return ts, 0
        if isinstance(session, dict):
            ts = normalize_epoch_ms(session.get("lastRunAt"))
            if ts > 0:
                return ts, 0
        if record is not None:
            ts = extract_messages_last_run_ms(getattr(record, "messages", None))
            if ts > 0:
                return ts, 0
        if isinstance(session, dict):
            ts = extract_messages_last_run_ms(session.get("messages")) or extract_messages_last_run_ms(session.get("history"))
            if ts > 0:
                return ts, 0
        file_path = ""
        if record is not None and getattr(record, "file", ""):
            file_path = record.file
        elif isinstance(session, dict) and isinstance(session.get("file"), str):
            file_path = session["file"]
        if file_path:
            run_times = getattr(self, "_session_run_times", None)
            if isinstance(run_times, dict):
                cached = run_times.get(session_id)
                if cached is not None and len(cached) == 4 and cached[0] == file_path:
                    if cached[3] is None:
                        return 0, cached[1] // 1_000_000
                    if cached[3] > 0:
                        return cached[3], 0
                    if cached[1] >= 0:
                        return 0, 0
                else:
                    if queue_backfill:
                        self._queue_run_time_backfill(session_id, file_path)
                    return 0, 0
        if isinstance(session, dict):
            for key in ("fileModifiedAt", "modifiedAt", "updatedAt"):
                ts = normalize_epoch_ms(session.get(key))
                if ts > 0:
                    return 0, ts
        return 0, 0

    def _session_last_run_at(self, session_id, **kwargs):
        timestamp, fallback = self._session_activity(session_id, **kwargs)
        return timestamp or fallback

    def _session_flags(self, session_id):
        pool = getattr(self, "_pool", None)
        record = pool.find(session_id) if pool is not None else None
        lookup = getattr(self, "_session_lookup", None)
        sessions_list = getattr(self, "_sessions", ())
        session_row = (lookup.get(session_id) if isinstance(lookup, dict)
                       else next((s for s in sessions_list if isinstance(s, dict) and s.get('id') == session_id), None))
        return self._session_row_flags(session_id, session_row, record)

    def _session_row_flags(self, session_id, session_row, record, *, activity=None):
        store = getattr(self, "store", None)
        store_data = getattr(store, "data", {}) if store is not None else {}
        meta = store_data.get("sessionMeta", {}).get(session_id, {}) if isinstance(store_data, dict) else {}
        status = self._turn_status(record) if record else meta.get('lastTurn')
        if not isinstance(status, dict):
            status = {}
        running = bool(record and (record.phase == "running" or status.get('state') in ('running', 'stopping')))
        waiting = bool(record and record.approval)
        waiting_subagent = bool(running and status.get('waitingSubagent'))
        started_at = 0
        if running and record is not None:
            if getattr(record, 'prompt_started_at', 0) > 0:
                started_at = int(record.prompt_started_at)
            elif isinstance(status.get('startedAt'), (int, float)) and status['startedAt'] > 0:
                started_at = int(round(status['startedAt']))
                record.prompt_started_at = started_at
        if activity is None:
            activity = self._session_activity(session_id, session=session_row, record=record, meta=meta)
        last_run_at, fallback = activity
        mgmt_jobs = getattr(self, "_management_jobs", ())
        session_files = getattr(self, "_session_files", None)
        pending_files = getattr(session_files, "pending", ()) if session_files is not None else ()
        session_file = (
            (session_row.get("file") if isinstance(session_row, dict) else "")
            or (record.file if record is not None else "")
        )
        is_history = bool(
            (isinstance(session_row, dict) and is_history_only(session_row))
            or (record is not None and getattr(record, "history_only", False))
        )
        is_external = bool(
            (isinstance(session_row, dict) and session_row.get("runtime") == "external-pi")
            or meta.get("runtime") == "external-pi"
            or (record is not None and getattr(record, "external_pi", False))
        )
        is_pending = isinstance(session_id, str) and session_id.startswith("pending-")
        has_legacy_history = bool(isinstance(session_row, dict) and session_row.get("history"))
        record_busy = bool(record and record.busy)
        can_fork = (
            session_id not in mgmt_jobs
            and session_id not in pending_files
            and not is_history
            and not is_external
            and (bool(session_file) or (not record_busy and not is_pending and has_legacy_history))
        )
        flags = {
            "running": running,
            "loading": bool(record and record.phase in ("loading", "working")),
            "waiting": waiting,
            "waitingSubagent": waiting_subagent,
            "unread": bool(meta.get("unread")),
            "outcome": status.get('state', '') or ('unread' if meta.get('unread') else ''),
            "busy": record_busy or session_id in mgmt_jobs or session_id in pending_files,
            "canFork": can_fork,
            "lastRunAt": last_run_at or fallback,
        }
        if fallback:
            flags["estimatedLastRunAt"] = True
        if started_at > 0:
            flags["startedAt"] = started_at
        if not running and isinstance(status.get('elapsed'), (int, float)):
            flags["lastElapsed"] = max(0, int(round(status['elapsed'])))
        return flags

    @Slot()
    def _local_activity_changed(self):
        from .quotemem_service import SERVICE, ENGINE, WEIGHTS
        from .database import data_occupancy
        snapshot = (data_occupancy(self._pool, self._database), self._local_capabilities._tasks(),
                    self._database.building, self._voice_input.active_provider,
                    *(self._quote_mem.occupancy_reason(key) for key in (SERVICE, ENGINE, WEIGHTS)),
                    *(self._voice_cloning is not None and self._voice_cloning.occupies(key) for key in ('speech-output', 'speech-qwen3')),
                    *(self._cowork.study.occupies(key) for key in ('presentation-video', 'pdf-translate')))
        if snapshot != self._local_occupancy:
            self._local_occupancy = snapshot
            self._local_capabilities.activityChanged.emit()

    def _any_model_task_busy(self):
        """Whether any chat/model turn currently owns a session."""
        return any(record.busy or record.async_compaction_running
                   or (record.provider == GROUP_PROVIDER and record.subagents_active)
                   for record in self._pool.records.values())

    def _chat_provider_busy(self, provider_id):
        """Whether a live or protected chat session depends on ``provider_id``."""
        group_providers = {member.get("provider") for member in self.store.data.get("modelGroup", {}).get("members", ())}
        for record in self._pool.records.values():
            active = (record.busy or record.async_compaction_running
                      or (record.provider == GROUP_PROVIDER and record.subagents_active)
                      or self._pool.protected(record))
            if not active:
                continue
            if (record.provider == provider_id
                    or self._compaction_model(record).get("provider") == provider_id
                    or (record.provider == GROUP_PROVIDER and provider_id in group_providers)
                    or (record.pending_selection and record.pending_selection[0] == provider_id)):
                return True
        return False

    def _models_busy(self, provider_id=None):
        """Compatibility entry point for chat and migration callers.

        Plugin leases are checked separately by the plugin manager.
        """
        if provider_id is None:
            return self._any_model_task_busy()
        gateway = getattr(self, 'gateway', None)
        return self._chat_provider_busy(provider_id) or (
            gateway is not None and gateway.provider_in_flight(provider_id))

    @Property("QVariantList", notify=changed)
    def requestHeaders(self):
        from .request_headers import validate
        try:
            return validate(self.store.data.get('requestHeaders', []))
        except ValueError:
            return validate([])

    @Property("QVariantMap", notify=changed)
    def interfaceSettings(self):
        """Small, credential-free settings shared by ordinary QML controls."""
        data = self.store.data
        return {key: copy.deepcopy(data[key]) for key in ('agent', 'ui', 'fontFamily', 'theme')} | {
            'server': {k: v for k, v in data['server'].items() if k != 'keys'}}

    @Property("QVariantList", notify=changed)
    def modelPickerProviders(self):
        hide_internal = isinstance(self.adapter, UnconfiguredAdapter)
        return [{'id': p['id'], 'name': p['name'], 'api': p['api'],
                 'generationOnly': bool(p.get('generationOnly')),
                 'models': [{'upstream': m.get('upstream', ''), 'alias': m['alias']}
                            for m in p['models'] if m.get('hidden') is not True]}
                for p in self.store.data['providers'] if not (hide_internal and p['api'] == 'internal')]

    @Property("QVariantMap", notify=changed)
    def config(self):
        # Per-session metadata belongs to the backend. Copying and converting
        # it for every QML binding makes settings clicks scale with all history.
        data = copy.deepcopy({key: value for key, value in self.store.data.items()
                              if key != 'sessionMeta'})
        if self._view.cowork:
            data["workspace"] = self._view.workspace
        data["hasPassword"] = bool(data.pop("password"))
        data.pop("employeeId", None)
        if isinstance(self.adapter, UnconfiguredAdapter):
            data["providers"] = [p for p in data["providers"] if p["api"] != "internal"]
            if data["selectedProvider"] == "internal":
                data.update(selectedProvider="", selectedModel="")
        data["server"].pop("keys", None)
        for provider in data["providers"]:
            self._public_provider_settings(provider)
        return data

    def _public_provider_settings(self, provider):
        provider["hasKey"] = bool(provider.pop("key", ""))
        provider["embeddingOnly"] = is_embedding_plugin(provider)
        for model in provider["models"]:
            model.update(normalize_model(model))
            model.update(normalize_audio_input(model))
            model.update(normalize_video_input(model))
        return provider

    @Slot()
    def _refresh_provider_compatibility(self):
        if self._closing:
            return
        notices = self.gateway.diagnostics.compatibility_notices(self.language)
        if notices != self._provider_compatibility:
            self._provider_compatibility = notices
            self.providerCompatibilityChanged.emit()

    @Property("QVariantMap", notify=providerCompatibilityChanged)
    def providerCompatibility(self):
        return self._provider_compatibility

    @Property("QVariantList", notify=changed)
    def apiProviderSettings(self):
        return [self._public_provider_settings(copy.deepcopy(provider)) for provider in self.store.data["providers"]
                if provider["api"] in ("openai", "anthropic")]

    @Property(bool, notify=changed)
    def providerSetupPending(self):
        if self.store.data["ui"].get("providerWelcomeDismissed"):
            return False
        adapter_available = not isinstance(self.adapter, UnconfiguredAdapter)
        return not any(
            adapter_available if p["api"] == "internal"
            else p["api"] != "plugin" or p["models"] or is_generation_plugin(p)
            for p in self.store.data["providers"]
        )

    @Slot(result=str)
    def pendingWelcomeProviderId(self):
        if not self.providerSetupPending:
            return ""
        return next((p["id"] for p in reversed(self.store.data["providers"]) if p["api"] == "plugin"), "")

    @Slot(result=bool)
    def dismissProviderWelcome(self):
        ui = self.store.data["ui"]
        if ui.get("providerWelcomeDismissed"):
            return True
        ui["providerWelcomeDismissed"] = True
        try:
            self.store.save()
        except (OSError, RuntimeError):
            ui.pop("providerWelcomeDismissed")
            self.toast.emit("无法保存欢迎指引设置")
            return False
        self.changed.emit()
        return True

    @Property(int, notify=layoutChanged)
    def sidebarWidth(self):
        return self.store.data["ui"]["sidebarWidth"]

    @Property(bool, notify=layoutChanged)
    def sidebarCollapsed(self):
        return self.store.data["ui"]["sidebarCollapsed"]

    @Slot(int, bool, result=bool)
    def saveSidebarLayout(self, width, collapsed):
        old = self.store.data["ui"]
        new = {**old, "sidebarWidth": max(200, min(480, width)), "sidebarCollapsed": collapsed}
        if old == new:
            return True
        self.store.data["ui"] = new
        try:
            self.store.save()
        except (OSError, RuntimeError):
            self.store.data["ui"] = old
            self.toast.emit("侧栏布局保存失败，请检查本机设置存储")
            return False
        self.layoutChanged.emit()
        return True

    @Property(QObject, constant=True)
    def contextDiscovery(self):
        return self._context_discovery

    @Slot(str, result="QVariantMap")
    def contextWindowSuggestion(self, model_name):
        return context_suggestion(model_name)

    @Slot(str, result="QVariantMap")
    def visionSuggestion(self, model_name):
        return vision_suggestion(model_name)

    @Slot(str, result="QVariantMap")
    def audioInputSuggestion(self, model_name):
        return audio_input_suggestion(model_name)

    @Slot(str, result="QVariantMap")
    def videoInputSuggestion(self, model_name):
        return video_input_suggestion(model_name)

    @Slot(str, str, str, str, result=str)
    @Slot(str, str, str, str, str, result=str)
    def fetchProviderModels(self, provider_id, api, base_url, api_key, kind="chat"):
        from .provider_models import fetch_available_models
        try:
            existing = self.gateway.provider(provider_id) if provider_id else None
            key = (api_key or "").strip() or provider_key(existing)
            if not key:
                raise ValueError("请先填写或保存 API Key")
            url = (base_url or "").strip() or (existing or {}).get("baseUrl", "")
            if not url:
                raise ValueError("请先填写 Base URL")
            protocol = (api or "").strip() or (existing or {}).get("api", "openai")
            if protocol not in ("openai", "anthropic"):
                protocol = "openai"
            temp_provider = {
                "api": protocol,
                "baseUrl": url,
                "key": key,
                "proxy": (existing or {}).get("proxy", {"mode": "system", "url": ""}),
            }
            models = fetch_available_models(
                temp_provider,
                kind=kind or "chat",
                request_headers=self.store.data.get("requestHeaders"),
                timeout=12,
            )
            return json.dumps({"ok": True, "models": models}, ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"ok": False, "models": [], "error": str(exc)}, ensure_ascii=False)

    @Property("QVariantList", notify=chatChanged)
    def messages(self):
        return self._view.messages

    @Property("QVariantList", notify=chatChanged)
    def displayMessages(self):
        return self._chat_model.rows

    @Slot(int, result='QVariantMap')
    def displayMessage(self, row):
        return self._chat_model.message(row, synchronous=True)

    @Slot(int)
    def copyDisplayMessage(self, row):
        model = self._chat_model
        if model.snapshot and row < model.base_count:
            snapshot = model.snapshot
            self._copy_chat(lambda: snapshot.copy_text(row))
            return
        message = model.message(row)
        if message.get('_chunked'):
            index = row - model.base_count
            first = model._source_starts[index]
            end = next((value for value in model._source_starts[index + 1:] if value > first), len(model._source))
            parts = ChatModel.project(model._source[first:end])
        else:
            parts = [message]
        pieces = []
        for value in parts:
            prose = '\n\n'.join(step['text'] for step in value.get('activity', []) if step['kind'] == 'text')
            pieces.extend([prose or value.get('text', ''), *(item.get('name', '') for item in value.get('attachments', []))])
        self.copy('\n'.join(piece for piece in pieces if piece))

    def _chat_selection_reader(self, selection, *, preserve_loaded=False):
        from .chat_copy import selected_text
        model = self._chat_model
        snapshot, overlay = model.snapshot, list(model.rows)
        loaded = {}
        if preserve_loaded and snapshot:
            first, last = sorted((selection['anchor']['row'], selection['cursor']['row']))
            for row in range(max(0, first), min(last + 1, snapshot.count)):
                message = model._prepared.get(row) or snapshot.cached(row, None)
                if message:
                    loaded[row] = message
        script_path = self.root / 'app/qml/markdown.js'

        def read():
            return selected_text(script_path.read_text(encoding='utf-8'), snapshot, overlay,
                                 selection['anchor'], selection['cursor'], selection.get('expanded', {}), loaded)

        return read

    @Slot(str)
    def copyChatSelection(self, raw):
        self._copy_chat(self._chat_selection_reader(json.loads(raw)))

    @Slot(str)
    def attachSideChatSelection(self, raw):
        if not self._side_chat.available(self._view):
            return
        try:
            selection = json.loads(raw)
            anchor, cursor = selection['anchor'], selection['cursor']
            for point in (anchor, cursor):
                if not all(isinstance(point[key], int) for key in ('row', 'block', 'offset')):
                    return
            if abs(anchor['row'] - cursor['row']) > 100:
                return
        except (ValueError, KeyError, TypeError):
            return

        from .remote_attachments import service as remote_attachments
        workspace = self._view.workspace or self.store.data['workspace']
        read = self._chat_selection_reader(selection, preserve_loaded=True)
        write = remote_attachments(self).selection_writer(workspace, self._view)

        # Keep attachments in click order even when the selection spans paged history.
        self._side_selection_jobs.append(lambda: write(read()))
        if len(self._side_selection_jobs) == 1:
            self._job(f'attach-side-selection:{self._selection_epoch}', self._side_selection_jobs[0])

    def _invalidate_chat_selection(self):
        self._selection_epoch += 1
        self._side_selection_jobs.clear()

    @Property(bool, notify=attachmentsChanged)
    def selectionAttachmentBusy(self):
        return self._selection_attachment is not None

    @Slot(str)
    def attachChatSelection(self, raw):
        if self._selection_attachment is not None:
            return
        try:
            selection = json.loads(raw)
            for point in (selection['anchor'], selection['cursor']):
                if not all(isinstance(point[key], int) for key in ('row', 'block', 'offset')):
                    return
        except (ValueError, KeyError, TypeError):
            return
        from .chat_copy import selected_text
        model = self._chat_model
        snapshot, overlay = model.snapshot, copy.deepcopy(model.rows)
        generation = model._generation
        script_path = self.root / 'app/qml/markdown.js'

        def read():
            return selected_text(script_path.read_text(encoding='utf-8'), snapshot, overlay,
                                 selection['anchor'], selection['cursor'], selection.get('expanded', {}))

        def current():
            return (model is self._chat_model and generation == model._generation
                    and snapshot is model.snapshot and overlay == model.rows)

        self._attach_selection(read, current)

    @Slot(str, result=bool)
    def attachPreviewSelection(self, text):
        if not text.strip() or len(text) > 262144 or self.historyOnly or (self._cowork.active and not self._view.cowork):
            return False
        return self._attach_selection(lambda: text)

    @Slot(str, result="QVariantMap")
    def attachedSessionTarget(self, identifier):
        # Resolve against the live catalog even if the session moved or is hidden in the sidebar.
        if (not identifier or self._cowork.active or identifier in self._session_files.pending
                or identifier in self._session_files.deleted):
            return {}
        session = next((s for s in self._sessions if s.get("id") == identifier), None)
        if not session or session.get("cowork"):
            return {}
        return {"kind": "session", "id": identifier, "title": session.get("title") or "",
                "selected": identifier == self._view.id}

    @Slot(str, result=bool)
    def attachSession(self, identifier):
        if not identifier or self.historyOnly or self._cowork.active:
            return False
        if identifier == self._view.id:
            self.toast.emit("不能将会话附加到自身")
            return False
        session = next((s for s in self._sessions if s.get("id") == identifier), None)
        if not session or session.get("cowork") or not session.get("file"):
            self.toast.emit("会话尚未保存或已移除")
            return False
        if any(item.get("sessionId") == identifier for item in self._view.attachments):
            self.toast.emit("此会话已添加")
            return False
        if self.selectionAttachmentBusy:
            self.toast.emit("正在准备附件，请稍后再试")
            return False
        from .selection_attachment import session_markdown
        title = " ".join((session.get("title") or "").split())[:256] or "未命名会话"
        file = session["file"]
        repository = self.transcripts
        return self._attach_selection(lambda: session_markdown(repository.open(file), title),
                                      session_ref={"kind": "session", "name": title, "sessionId": identifier})

    def _attach_selection(self, read, current=None, *, session_ref=None):
        record = self._view
        if self._selection_attachment is not None:
            return False
        if len(record.attachments) >= 20:
            self.toast.emit("一次最多添加 20 个附件")
            return False
        if record.busy and record.phase != "running":
            self.toast.emit("Pi 加载完成后可添加附件")
            return False
        from .remote_attachments import service as remote_attachments
        self._selection_attachment = (record, self._selection_epoch, current)
        self.attachmentsChanged.emit()
        workspace = record.workspace or self.store.data['workspace'] or self.store.default_workspace
        name = "会话 - " + session_ref["name"] if session_ref else ""
        write = remote_attachments(self).selection_writer(workspace, record, name)

        def prepare():
            item = write(read())
            if item and session_ref:
                item.update(session_ref)
            return item

        self._job('attach-chat-selection', prepare)
        return True

    def _selection_attachment_ready(self, result):
        context, self._selection_attachment = self._selection_attachment, None
        item = result['value'] if result['ok'] else None
        if context is None:
            return
        record, epoch, current = context
        valid = (record is self._view and epoch == self._selection_epoch and (current is None or current()))
        if item and valid and len(record.attachments) < 20 and (not record.busy or record.phase == 'running'):
            item['id'] = uuid.uuid4().hex
            record.attachments.append(item)
        elif item:
            from .remote_attachments import service as remote_attachments
            self._job('discard-selection-attachment', lambda: remote_attachments(self).discard(item))
            if valid:
                self.toast.emit('一次最多添加 20 个附件' if len(record.attachments) >= 20 else 'Pi 加载完成后可添加附件')
        elif not result['ok'] and valid:
            self.toast.emit('无法附加所选内容：' + result['value'])
        self.attachmentsChanged.emit()

    def _copy_chat(self, job):
        self._copy_request += 1
        self._job(f'copy-chat:{self._copy_request}', job)

    @Slot()
    def openChatDirectory(self):
        workspace = self._view.workspace or self.store.data["workspace"]
        remote = self._remote_project_for_workspace(workspace)
        if remote:
            if not self._desktop_plugins.openPage('file-tree'):
                self.toast.emit(f"远程目录：{remote['host']}:{remote['remotePath']}")
            return
        path = Path(workspace)
        if path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.resolve())))
        else:
            self.toast.emit("当前会话目录不存在")

    @Slot(str)
    def openConversationUrl(self, raw):
        from .conversation_links import web_url
        url = web_url(raw)
        if url:
            self.openWebPreview(url, "")

    @Property(str, notify=chatChanged)
    def replyFileWorkspace(self):
        return "" if self.activeRemoteWorkspace else str(self._view.workspace or "")

    @Slot(str, result="QVariantMap")
    def openConversationFile(self, raw):
        """Return only in-app preview items. Never launch a reply's file."""
        from .document_preview import document_kind
        from .plugin_file_actions import reveal_file
        from .remote_previews import is_image_name
        from .reply_files import workspace_file
        try:
            path = None if self.activeRemoteWorkspace else workspace_file(self._view.workspace, raw)
            if path is None:
                self.toast.emit("只能预览当前工作目录中的本地文件")
                return {}
            suffix = path.suffix.lower()
            kind = document_kind(path, {".pdf": "pdf", ".xlsx": "xlsx", ".vbs": "code"}.get(suffix, "file"))
            if kind:
                return {"path": str(path), "kind": kind, "name": path.name, "replyFile": True,
                        "replyWorkspace": str(self._view.workspace)}
            if is_image_name(path):
                items = media_view([{"path": str(path), "kind": "image"}])
                if items and items[0]["preview"]:
                    return items[0]
            if not reveal_file(path):
                self.toast.emit("无法打开文件或文件夹")
        except (OSError, ValueError):
            self.toast.emit("文件已移动或不存在")
        return {}

    @Slot(str, bool, int, result=str)
    def renderMarkdownHtml(self, text, dark, base_px):
        from . import native_core
        html = native_core.render_markdown_html(text, bool(dark), int(base_px))
        return html or ""

    @Slot(str, bool)
    def openChatboxPath(self, raw, reveal):
        from .remote_open import act_on_copy
        if act_on_copy(self, raw, "reveal" if reveal else "open"):
            return
        path = Path(raw)
        if not path.is_absolute() or not path.exists():
            self.toast.emit("文件已移动或不存在")
            return
        try:
            if reveal and path.is_file():
                from .plugin_file_actions import reveal_file
                opened = reveal_file(path)
            else:
                opened = QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            if not opened:
                self.toast.emit("无法打开，请检查文件关联")
        except OSError:
            self.toast.emit("无法打开文件或文件夹")

    @Slot(str, result="QVariantMap")
    def chatboxFileInfo(self, raw):
        path = Path(raw)
        if not path.is_absolute() or not path.exists():
            return {}
        kind = "folder" if path.is_dir() else "image" if QImageReader(str(path)).canRead() else "file"
        items = media_view([{"path": str(path), "kind": kind}])
        from .remote_previews import chatbox_fields
        return {**items[0], **chatbox_fields(path, kind)} if items else {}

    @Slot(str)
    def attachChatboxFile(self, raw):
        from .remote_open import act_on_copy
        if act_on_copy(self, raw, "attach"):
            return
        path = Path(raw)
        if not path.is_absolute() or not path.exists():
            self.toast.emit("文件已移动或不存在")
            return
        self.addAttachments(json.dumps([QUrl.fromLocalFile(str(path)).toString()]))

    @Slot(str)
    def attachChatboxUrl(self, raw):
        if self._view.busy and self._view.phase != "running":
            return self.toast.emit("Pi 加载完成后可添加附件")
        attachment = self._web_attachment(raw)
        if not attachment or any(item["path"] == attachment["path"] for item in self._view.attachments):
            return
        if len(self._view.attachments) >= 20:
            return self.toast.emit("一次最多添加 20 个附件")
        self._view.attachments.append(attachment)
        self.attachmentsChanged.emit()

    def _web_attachment(self, raw):
        url = self.normalizeWebUrl(raw)
        if url:
            return {"id": uuid.uuid4().hex, "name": QUrl(url).host(), "kind": "web", "path": url, "url": url}

    def hideForUpdate(self):
        for window in QGuiApplication.topLevelWindows():
            try:
                name = window.objectName()
                if (name == "mainWindow" or name.startswith("desktopPet")) and window.isVisible():
                    window.hide()
            except RuntimeError:
                # A companion window can disappear during shutdown.
                continue

    @Slot()
    def activateChatWindow(self):
        window = next((w for w in QGuiApplication.topLevelWindows() if w.objectName() == "mainWindow"), None)
        if window is None:
            return
        if window.visibility() == QWindow.Minimized:
            window.showNormal()
        window.raise_()
        window.requestActivate()
        if sys.platform == "win32" and QGuiApplication.platformName() == "windows":
            import ctypes
            handle = ctypes.c_void_p(int(window.winId()))
            ctypes.windll.user32.BringWindowToTop(handle)
            ctypes.windll.user32.SetForegroundWindow(handle)
            ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
            foreground = ctypes.windll.user32.GetForegroundWindow()
            if foreground and foreground != handle.value:
                # Explorer can retain the input queue after an OLE drop. Join
                # it only for activation, then immediately detach again.
                thread = ctypes.windll.kernel32.GetCurrentThreadId()
                other = ctypes.windll.user32.GetWindowThreadProcessId(ctypes.c_void_p(foreground), None)
                attached = other != thread and ctypes.windll.user32.AttachThreadInput(thread, other, True)
                try:
                    if attached:
                        ctypes.windll.user32.BringWindowToTop(handle)
                        ctypes.windll.user32.SetForegroundWindow(handle)
                finally:
                    if attached: ctypes.windll.user32.AttachThreadInput(thread, other, False)

    @Slot(str)
    def copyChatboxFile(self, raw):
        path = Path(raw)
        if not path.is_absolute() or not path.exists():
            self.toast.emit("文件已移动或不存在")
            return
        url = QUrl.fromLocalFile(str(path))
        mime = QMimeData()
        mime.setUrls([url])
        mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"', b'\x01\x00\x00\x00')
        mime.setData('x-special/gnome-copied-files', b'copy\n' + bytes(url.toEncoded()))
        mime.setData('application/x-kde-cutselection', b'0')
        QGuiApplication.clipboard().setMimeData(mime)
        self.toast.emit("文件已复制")

    @Property("QVariantList", notify=chatChanged)
    def sessions(self):
        return [{"id": s["id"], "title": s.get("title", "")} for s in self._sessions if isinstance(s, dict) and s.get("id")]

    def _ensure_project(self, path, reopen=False):
        if isinstance(path, os.PathLike):
            path = os.fspath(path)
        if not isinstance(path, str) or not path or "\0" in path:
            return None
        cache = getattr(self, '_project_workspace_keys', None)
        if cache is None:
            cache = self._project_workspace_keys = {}
        cached_key = cache.get(path)
        if cached_key is not None:
            project_id = hashlib.sha256(cached_key.encode("utf-8", errors="replace")).hexdigest()[:16]
            if project_id in self.store.data["removedProjects"]:
                if not reopen:
                    return None
                self.store.data["removedProjects"].remove(project_id)
            project = next(
                (p for p in self.store.data["projects"]
                 if isinstance(p, dict) and isinstance(p.get("path"), str) and os.path.normcase(p["path"]) == cached_key),
                None,
            )
            if project is not None:
                return project
        try:
            resolved = str(Path(path).expanduser().resolve())
        except (OSError, ValueError, RuntimeError):
            resolved = path
        key = os.path.normcase(resolved)
        cache[path] = key
        cache[resolved] = key
        project_id = hashlib.sha256(key.encode("utf-8", errors="replace")).hexdigest()[:16]
        if project_id in self.store.data["removedProjects"]:
            if not reopen:
                return None
            self.store.data["removedProjects"].remove(project_id)
        project = next(
            (p for p in self.store.data["projects"]
             if isinstance(p, dict) and isinstance(p.get("path"), str) and os.path.normcase(p["path"]) == key),
            None,
        )
        if not project:
            project = {"id": project_id, "name": Path(resolved).name or resolved, "path": resolved}
            self.store.data["projects"].append(project)
        return project

    @Property("QVariantList", notify=sidebarChanged)
    def projectRows(self):
        # QML reads this from the selection and drag bindings. A read
        # must not repeat filesystem canonicalization or rebuild the catalog.
        self._ensure_project_rows()
        return self._last_sidebar_rows

    def _ensure_project_rows(self):
        if self._last_sidebar_rows is None:
            self._last_sidebar_rows = self._project_rows()
            self._sidebar_inputs = self._sidebar_stream_inputs(self._last_sidebar_rows, snapshot=True)
            self._project_model.update(self._last_sidebar_rows)

    @Property(QObject, constant=True)
    def projectModel(self):
        self._ensure_project_rows()
        return self._project_model

    @Property(QObject, constant=True)
    def sidebarPicker(self):
        return self._sidebar_picker

    def _sidebar_activity(self, sid, session, record, meta):
        if record and record.prompt_started_at and (record.phase == "running" or record.prompt_started is not None):
            return record.prompt_started_at, 0
        return self._session_activity(sid, session=session, record=record, meta=meta, queue_backfill=False)

    def _sidebar_picker_rows(self, project_id):
        """Use the same filtered catalog and ordering as the tree, never read transcripts here."""
        if self._cowork.active or (not project_id and self._show_archived):
            return []
        records = self._sidebar_records()
        metadata = self.store.data["sessionMeta"]
        projects = {p["id"]: p for p in self.projectRows if p["kind"] == "project"}
        if project_id:
            membership = dict.fromkeys(self._project_session_ids.get(project_id, ()), project_id)
        else:
            membership = {sid: pid for pid, ids in self._project_session_ids.items() for sid in ids}
            membership.update((r["id"], "") for r in self.projectRows
                              if r["kind"] == "session" and not r["projectId"])
        # Work only from the catalog. Resolve ties in catalog order for Recents,
        # and retain the exact project order (including drag ranks) otherwise.
        sessions = {s["id"]: s for s in self._sessions
                    if isinstance(s, dict) and isinstance(s.get("id"), str)
                    and s["id"] in membership and not s.get("cowork")}

        def timed(ids):
            for sid in ids:
                if sid in sessions:
                    timestamp, fallback = self._sidebar_activity(sid, sessions[sid], records.get(sid), metadata.get(sid, {}))
                    # The fallback can label an undated row, never promote it in Recents.
                    yield sid, timestamp, timestamp or fallback

        # Don't build or retain thousands of off-screen row maps for Recents.
        ordered = (timed(membership) if project_id else
                   heapq.nlargest(RECENT_SESSION_LIMIT, timed(sessions), key=lambda pair: pair[1]))
        rows = []
        for sid, _, timestamp in ordered:
            pid = membership[sid]
            meta = metadata.get(sid, {})
            project = projects.get(pid, {})
            rows.append({"id": sid, "kind": "session", "title": sessions[sid].get("title") or "",
                         "projectId": pid, "projectName": project.get("displayTitle") or project.get("title", ""),
                         "selected": self._view.id == sid, "pinned": bool(meta.get("pinned")),
                         "draggable": bool(sessions[sid].get("file") and sessions[sid].get("backend", "pi") in ("pi", "")),
                         "unread": bool(meta.get("unread")), "lastRunAt": timestamp})
        return rows

    def _project_workspace_key(self, path):
        if isinstance(path, os.PathLike):
            path = os.fspath(path)
        if not isinstance(path, str) or not path:
            return ''
        cache = getattr(self, '_project_workspace_keys', None)
        if cache is None:
            cache = self._project_workspace_keys = {}
        key = cache.get(path)
        if key is None:
            try:
                resolved = str(Path(path).expanduser().resolve())
            except (OSError, ValueError, RuntimeError):
                resolved = path
            key = os.path.normcase(resolved)
            if len(cache) >= 1024:
                cache.clear()
            cache[path] = key
        return key

    def _project_rows(self):
        rows, grouped = [], set()
        project_session_ids = {}
        raw_metadata = self.store.data.get("sessionMeta")
        metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
        visible_sessions = []
        active_session = None
        by_workspace = {}
        valid_projects = [p for p in self.store.data.get("projects", []) if isinstance(p, dict) and isinstance(p.get("path"), str) and p["path"]]
        projects_by_key = {os.path.normcase(p['path']): p for p in valid_projects}
        # An explicit expansion survives catalog reloads and temporary changes
        # in child count, but a removed project must not retain it.
        if self._expanded_projects:
            project_ids = {p["id"] for p in valid_projects}
            self._expanded_projects = {key for key in self._expanded_projects if key[0] in project_ids}
        for session in self._sessions:
            if not isinstance(session, dict) or not isinstance(session.get("id"), str) or not session["id"]:
                continue
            if session.get("cowork"):
                continue
            workspace = session.get("workspace", "")
            if isinstance(workspace, str) and workspace:
                key = self._project_workspace_key(workspace)
            else:
                workspace = ''
                key = ''
            raw_meta = metadata.get(session["id"])
            meta = raw_meta if isinstance(raw_meta, dict) else {}
            project = projects_by_key.get(key, {})
            removed = bool(key and hashlib.sha256(key.encode("utf-8", errors="replace")).hexdigest()[:16] in self.store.data['removedProjects'])
            archived = bool(meta.get('archived') or project.get('archived') or removed)
            if archived == self._show_archived:
                rank = meta.get("sidebarOrder")
                item = {**session, "pinned": bool(meta.get("pinned")), "archived": archived, 'projectId': project.get('id', ''),
                        "manualRank": rank if type(rank) in (int, float) and rank >= 0 else -1}
                visible_sessions.append(item)
                if item["id"] == self._view.id:
                    active_session = item
                if workspace:
                    by_workspace.setdefault(key, []).append(item)
        records = self._sidebar_records()
        known_times = {}

        def recent_key(session):
            if session["pinned"]:
                return (0, session["manualRank"])
            sid = session["id"]
            record = records.get(sid)
            # A sent prompt already has a stable start time while Pi is loading.
            # Opening a transcript or editing a draft must not promote the row.
            timestamp, fallback = self._sidebar_activity(sid, session, record, metadata.get(sid, {}))
            if timestamp or fallback:
                known_times[sid] = (timestamp, fallback)
            return (1, -timestamp)

        def _remote_display_title(project):
            raw_path = str(project.get("remotePath") or "").strip()
            if not raw_path:
                return project["name"]
            trimmed = raw_path.rstrip("/\\")
            if not trimmed:
                return "/"
            if len(trimmed) == 2 and trimmed[1] == ":" and trimmed[0].isalpha():
                return trimmed + "\\"
            parts = [part for part in re.split(r"[\\/]+", trimmed) if part]
            return parts[-1] if parts else raw_path

        def session_row(session, project_id):
            sid = session["id"]
            return {
                "id": sid, "title": session["title"], "historyOnly": is_history_only(session),
                "draggable": bool(session.get("file") and session.get("backend", "pi") in ("pi", "")),
                "kind": "session", "projectId": project_id, "pinned": session["pinned"],
                "archived": session["archived"], "selected": self._view.id == sid,
                "externalPi": session.get("runtime") == "external-pi" or metadata.get(sid, {}).get("runtime") == "external-pi",
                **self._session_row_flags(sid, session, records.get(sid), activity=known_times.get(sid)),
            }

        auto_collapse = self.store.data["desktop"]["autoCollapseProjectSessions"]

        def _append_project_group(group_projects):
            for project in sorted(group_projects, key=lambda p: not p.get("pinned", False)):
                if project.get('archived') and not self._show_archived:
                    continue
                children = by_workspace.get(os.path.normcase(project["path"]), [])
                if self._show_archived and not children and not project.get('archived'):
                    continue
                collapsed = project["id"] in self._collapsed_projects
                manual = any(not s["pinned"] and s["manualRank"] >= 0 for s in children)
                if not collapsed and manual:
                    # Keep new, unranked sessions above the saved order within each pin group.
                    children.sort(key=lambda s: (not s["pinned"], s["manualRank"]))
                elif not collapsed:
                    children.sort(key=recent_key)
                is_remote = bool(project.get("environment") and project.get("remotePath"))
                row = {**project, "kind": "project", "title": project["name"], "collapsed": collapsed, "pinned": bool(project.get("pinned")),
                       "manualSessionOrder": manual,
                       "isRemote": is_remote,
                       "remoteHost": project.get("remoteHost", ""),
                       "remotePath": project.get("remotePath", ""),
                       "remoteEnvironment": project.get("environment", ""),
                       "remotePlatform": project.get("remotePlatform", ""),
                       "selected": project["id"] == self.store.data["activeProject"]}
                if is_remote:
                    row["displayTitle"] = _remote_display_title(project)
                row["hasSessions"] = bool(children)
                row["hasMoreSessions"] = auto_collapse and len(children) > PROJECT_SESSION_LIMIT
                row["expandedSessions"] = (project["id"], self._show_archived) in self._expanded_projects
                rows.append(row)
                # Keep the full sorted membership for reordering and search, but
                # only compute status (including timestamp scans) for visible rows.
                pid = project["id"]
                project_session_ids[pid] = [session["id"] for session in children]
                grouped.update(project_session_ids[pid])
                if collapsed:
                    continue
                limited = row["hasMoreSessions"] and not row["expandedSessions"]
                visible = children[:PROJECT_SESSION_LIMIT] if limited else children
                # Keep the current conversation visible without reordering saved siblings.
                if (limited and active_session and active_session["projectId"] == pid
                        and active_session["id"] not in project_session_ids[pid][:PROJECT_SESSION_LIMIT]):
                    visible[-1] = active_session
                rows.extend(session_row(session, pid) for session in visible)
                if len(visible) < len(children):
                    # A projectId would make this a session transfer target.
                    rows.append({"kind": "projectMore", "id": "project-more:" + pid,
                                 "ownerId": pid, "title": row.get("displayTitle") or row["title"],
                                 "count": len(children), "selected": False})
        local_projects = [p for p in valid_projects if not (p.get("environment") and p.get("remotePath"))]
        remote_projects = [p for p in valid_projects if p.get("environment") and p.get("remotePath")]
        _append_project_group(local_projects)
        remote_rows_start = len(rows)
        if remote_projects:
            rows.append({"id": "remote-projects", "kind": "label", "title": "远程项目", "selected": False})
            _append_project_group(remote_projects)
            if len(rows) == remote_rows_start + 1:
                rows.pop()
        ungrouped = [s for s in visible_sessions if s["id"] not in grouped]
        if ungrouped:
            ungrouped.sort(key=recent_key)
            rows.append({"id": "ungrouped", "kind": "label", "title": "其他会话", "selected": False})
            rows.extend(session_row(s, s["projectId"]) for s in ungrouped)
        self._project_session_ids = project_session_ids
        return rows

    @Slot(str)
    def showMoreProjectSessions(self, project_id):
        if self._cowork.active or project_id in self._collapsed_projects:
            return
        if len(self._project_session_ids.get(project_id, ())) <= PROJECT_SESSION_LIMIT:
            return
        self._expanded_projects.add((project_id, self._show_archived))
        self._refresh_sidebar()

    @Slot(str)
    def limitProjectSessions(self, project_id):
        self._expanded_projects.discard((project_id, self._show_archived))
        self._refresh_sidebar()

    def _reveal_search_session(self, row, _entry_id):
        if row >= 0:
            self.revealActiveSession()

    @Slot()
    def revealActiveSession(self):
        if self._cowork.active:
            return
        data, sid = self.store.data, self._view.id
        pid = data["activeProject"]
        project = next((p for p in data["projects"] if p["id"] == pid), None)
        if not project:
            return
        # Search and conversation references can cross the active/archived boundary.
        archived = bool(project.get("archived") or data["sessionMeta"].get(sid, {}).get("archived"))
        if archived != self._show_archived:
            self.toggleArchived()
        if any(item["kind"] == "session" and item["selected"] for item in self.projectRows):
            return
        ids = self._project_session_ids.get(pid, ())
        if sid not in ids:
            return
        self._collapsed_projects.discard(pid)
        self._refresh_sidebar()

    @Property(bool, notify=chatChanged)
    def showArchived(self):
        return self._show_archived

    @Slot()
    def toggleArchived(self):
        self._show_archived = not self._show_archived
        self.chatChanged.emit()

    @Slot(str, str)
    def togglePinned(self, kind, item_id):
        item = next((p for p in self.store.data["projects"] if p["id"] == item_id), None) if kind == "project" else self.store.data["sessionMeta"].setdefault(item_id, {})
        if item is not None:
            item["pinned"] = not item.get("pinned", False)
            if kind == "session":
                # Drag ranks belong to a single pin group.
                item.pop("sidebarOrder", None)
            self.store.save()
            self.chatChanged.emit()

    def _clear_current(self):
        if self._view.cowork:
            self._cowork.requestTask(self._view.cowork)
            return
        self._open_workspace_slot(self.store.data['workspace'], fresh=True)

    def _trim_workspace_slots(self):
        # Closed, idle editors can be reconstructed from the lightweight store.
        # Keep the most recent blank for each location and protect live resources.
        blank = set()
        occupied = self._draft_cache.occupied_workspaces()
        count = size = 0
        for slot in reversed(list(self._pool.records.values())):
            scope = slot.draft_scope
            if not scope or slot.id or slot.cowork or slot.messages or slot.draft_deleted:
                continue
            # Parked tabs belong to this conversation even with an empty composer.
            if self._browser_sessions.has_open_browser(slot):
                continue
            key = (scope.owner, scope.runtime)
            if not slot.draft and not slot.attachments and scope not in occupied:
                if key not in blank:
                    blank.add(key)
                    continue
            else:
                count += 1
                size += len(slot.draft.encode('utf-8'))
                if count <= 32 and size <= 2 * 1024 * 1024:
                    continue
                if self._draft_cache.pending(scope):
                    continue
            if (slot is self._view or self._pool.protected(slot) or slot.process or slot.queue
                    or slot.pending_prompts or slot.subagents or slot.side_running or slot.approval
                    or any(item.get('uploading') for item in slot.attachments)):
                continue
            self._pool.records.pop(slot.key, None)
            self._conversation_views.discard(slot.key)
            for location, active in list(self._project_drafts.items()):
                if active is slot:
                    del self._project_drafts[location]

    def _open_workspace_slot(self, path, runtime='builtin', fresh=False, existing=False, selected=None):
        if self._defer_composer_navigation(
                lambda: self._open_workspace_slot(path, runtime, fresh, existing, selected)):
            return True
        external = runtime == 'external_pi'
        key = (path, runtime) if external else path
        scope = ScopeKey.for_workspace(self, path, '', runtime)
        explicit_draft = selected is not None
        draft_cache = getattr(self, "_draft_cache", None)
        if draft_cache is None and explicit_draft:
            return False
        if draft_cache is not None and not fresh and not selected:
            rows = draft_cache.list_workspace(scope.owner, runtime)
            selected = rows[0] if rows else None
        candidates = [r for r in reversed(self._pool.records.values())
                      if not r.cowork and not r.draft_deleted
                      and r.external_pi == external
                      and r.draft_scope and r.draft_scope.owner == scope.owner]
        if selected:
            record = next((r for r in candidates if r.draft_scope == selected), None)
        elif draft_cache is None:
            record = None
        else:
            occupied = draft_cache.occupied_workspaces()
            record = next((r for r in candidates if not r.id and not r.messages
                           and r.transcript is None and not r.extension_modes and not r.pi_capabilities
                           and r.workspace == path and not r.draft and not r.attachments
                           and r.draft_scope not in occupied and not self._pool.protected(r)
                           and not self._browser_sessions.has_open_browser(r)), None)
        if record is None:
            record = self._new_view(path)
            record.draft_scope = selected
            if external:
                record.external_pi = True
                record.provider = record.model = ''
                record.reasoning_effort = 'off'
        elif fresh:
            welcome = self._new_view(path)
            record.greeting, record.portrait = welcome.greeting, welcome.portrait
            record.staged_starter = None
        self._project_drafts[key] = record
        self._activate(record, existing_project=existing)
        if explicit_draft and not record.draft and not record.attachments:
            # A stopped child has no transcript card in a blank conversation.
            # Open its editor directly when the user chooses the saved draft.
            for agent_id, row in record.subagents.items():
                if row.get('recoveredDraft'):
                    child = draft_cache.get(self._draft_scope(record, 'subagent', agent_id))
                    if child.get('text') or child.get('attachments'):
                        self.subagents.open(agent_id)
                        break
        if external and not record.process and not record.busy:
            self._command_pi('warm', record=record)
        return True

    @Slot(str, result='QVariantList')
    def workspaceDrafts(self, path):
        owner = ScopeKey.for_workspace(self, path, '').owner
        rows = []
        for runtime in ('builtin', 'external_pi'):
            for scope, (value, _) in self._draft_cache.workspace_entries(owner, runtime):
                title = value['text'].strip()[:40].splitlines()
                rows.append(dict(id=scope.child, runtime=runtime,
                                 title=title[0] if title else (value['attachments'] or [{}])[0].get('name', '…')))
        return rows

    @Slot(str, str, str, result=bool)
    def openDraft(self, path, identifier, runtime):
        if runtime == 'external_pi' and not self.desktopSettings['externalPiEnabled']:
            return False
        scope = ScopeKey.for_workspace(self, path, identifier, runtime)
        if scope not in self._draft_cache.list_workspace(scope.owner, runtime):
            return False
        return self._open_workspace_slot(path, runtime, selected=scope)

    def _discard_inactive_conversation(self, record):
        # A running kernel can outlive its cached pane. Keep its session state
        # and never detach the model currently displayed by the controller.
        if record is not self._view:
            self._conversation_views.discard(record.key)

    def _clear_archived_drafts(self, session_id, record):
        cache = getattr(self, "_draft_cache", None)
        if cache is not None:
            cache.delete_owner(session_id, drafts_only=True)
        if record is None:
            return
        record.draft, record.attachments = '', []
        record.draft_loaded = record.draft_read_failed = False
        side = getattr(self, "_side_chat", None)
        if side is not None:
            side.clear_draft(record.key)
        agents = getattr(self, "_subagents", None)
        if agents is not None:
            agents.clear_drafts(record.key)

    @Slot(str, bool)
    def archiveSession(self, session_id, archived):
        if session_id in self._session_files.pending:
            return
        session = next((s for s in self._sessions if s['id'] == session_id), None)
        if not session:
            return
        self.store.data["sessionMeta"].setdefault(session_id, {})["archived"] = archived
        if not archived and session.get('workspace') and not session.get('cowork'):
            project = self._ensure_project(session['workspace'], reopen=True)
            project['archived'] = False
        if archived:
            self._clear_dangerous_approval(session_id)
            if getattr(self, '_task_recovery', None) is not None:
                self._task_recovery.clear_session(session_id)
        if archived and self._view.id == session_id:
            self._clear_current()
        record = self._pool.find(session_id)
        if archived:
            self._clear_archived_drafts(session_id, record)
        if archived and record:
            self._discard_inactive_conversation(record)
            if not self._pool.protected(record):
                self._pool._clear_body(record)
        self.store.save()
        self.chatChanged.emit()

    @Slot(str, bool)
    def archiveProject(self, project_id, archived):
        project = next((p for p in self.store.data["projects"] if p["id"] == project_id), None)
        if not project or self._session_files.busy:
            return
        project['archived'] = archived
        project_key = self._project_workspace_key(project["path"])
        ids = [s["id"] for s in self._sessions if not s.get("cowork") and s.get("workspace") and self._project_workspace_key(s["workspace"]) == project_key]
        for session_id in ids:
            self.store.data["sessionMeta"].setdefault(session_id, {})["archived"] = archived
            if archived:
                self._clear_dangerous_approval(session_id)
        if archived and ids and getattr(self, '_task_recovery', None) is not None:
            self._task_recovery.clear_sessions(ids)
        if archived and not self._view.cowork and (self._view.id in ids or self._project_workspace_key(self._view.workspace) == self._project_workspace_key(project['path'])):
            self.store.data.update(activeProject='', workspace='')
            self._clear_current()
        if archived:
            records = {record.id: record for record in self._pool.records.values()}
            for session_id in ids:
                record = records.get(session_id)
                self._clear_archived_drafts(session_id, record)
                if record is not None:
                    self._discard_inactive_conversation(record)
                    if not self._pool.protected(record):
                        self._pool._clear_body(record)
        self.store.save()
        self.chatChanged.emit()

    @Property(QObject, constant=True)
    def sessionFiles(self):
        return self._session_files

    @Slot(str)
    def removeProject(self, project_id):
        self._session_files.deleteProject(project_id)

    @Slot(str)
    def revealProject(self, project_id):
        project = next((p for p in self.store.data["projects"] if p["id"] == project_id), None)
        if not project:
            return
        if remote_projects.is_remote_project(project):
            remote_projects.reveal_in_file_tree(self, project)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(project["path"]))

    @Slot(str)
    def copyRemoteProjectPath(self, project_id):
        project = next((p for p in self.store.data["projects"] if p["id"] == project_id), None)
        if remote_projects.is_remote_project(project):
            self.copy(remote_projects.remote_label(project))

    @Slot(str, str)
    def renameProject(self, project_id, title):
        title = title.strip()
        if not title or len(title) > 120:
            return self.toast.emit("项目名称需为 1–120 个字符")
        project = next((p for p in self.store.data["projects"] if p["id"] == project_id), None)
        if project:
            project["name"] = title
            self.store.save()
            self.changed.emit()
            self.chatChanged.emit()

    _DISALLOWED_TITLE_CTRL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')

    @classmethod
    def _clean_session_title(cls, raw):
        if not isinstance(raw, str):
            return ""
        if cls._DISALLOWED_TITLE_CTRL.search(raw):
            return ""
        collapsed = " ".join(raw.split())
        if not collapsed or len(collapsed) > 120:
            return ""
        return collapsed

    @Slot(str, str, result=bool)
    def renameSession(self, session_id, title):
        title = self._clean_session_title(title)
        if not title:
            self.toast.emit("会话名称需为 1–120 个字符，且不能包含控制字符")
            return False
        if session_id in self._session_files.pending:
            self.toast.emit("会话数据正在删除，请稍后再试")
            return False
        if session_id in self._management_jobs:
            self.toast.emit("会话操作正在进行，请稍后再试")
            return False
        session = next((s for s in self._sessions if s["id"] == session_id), None)
        record = self._pool.find(session_id)
        if (session and is_history_only(session)) or (record and (
                getattr(record, "history_only", False)
                or getattr(record, "cowork_builder", "")
                or getattr(record, "global_agent", ""))):
            return False
        if not session and not record:
            return False
        live_process = False
        if record and record.process is not None:
            if hasattr(record.process, "state") and record.process.state() == QProcess.NotRunning:
                self._pool.retire(record)
            else:
                live_process = True
        if not live_process and record and record.busy:
            self.toast.emit("请等待当前会话就绪后再重命名")
            return False
        if record:
            self._titles.cancel(record)
        if live_process:
            meta = self.store.data["sessionMeta"].setdefault(session_id, {})
            meta["titleManual"] = True
            meta.pop("titleFallback", None)
            self.store.save()
            if not record.pending_manual_title:
                record.previous_manual_title = record.title
            record.title = title
            record.pending_manual_title = title
            if record.home_fallback or record.initial_title:
                record.initial_title = title
            self._index_record(record)
            self._save_session()
            self._write_pi({
                "type": "rename",
                "id": "" if record.id.startswith("pending-") else record.id,
                "key": record.key,
                "title": title,
                "nonBlocking": True,
            }, record)
            self.chatChanged.emit()
            return True
        if not self._session_action("rename", session_id, title=title):
            return False
        meta = self.store.data["sessionMeta"].setdefault(session_id, {})
        meta["titleManual"] = True
        meta.pop("titleFallback", None)
        self.store.save()
        return True

    @Slot(str, str)
    def exportSession(self, session_id, url):
        if QUrl(url).isLocalFile():
            self._session_action("export", session_id, outputFile=QUrl(url).toLocalFile())

    @Slot(str, result=bool)
    def forkSessionById(self, session_id):
        return self._fork_session(session_id)

    @Slot(str, int, str)
    def forkAtMessage(self, view_key, row, entry_id):
        # Cached panes and virtualized rows may have changed since the press.
        # Never let a stale or empty entry ID fall back to forking the leaf.
        view = self._view
        if view.key != view_key or not view.id or view.history_only or not entry_id:
            return
        message = self._chat_model.message(row)
        if fork_entry_id(message) != entry_id:
            return
        self._fork_session(view.id, entry_id)

    def _fork_session(self, session_id, entry_id=None):
        if session_id in self._session_files.pending:
            self.toast.emit("会话数据正在处理中，暂时无法创建分支，请稍后再试")
            return False
        if session_id in self._management_jobs:
            self.toast.emit("当前会话正在执行管理操作，请等待完成后再创建分支")
            return False
        source = self._pool.find(session_id)
        session = next((s for s in self._sessions if s["id"] == session_id), None)
        if not session or is_history_only(session) or (source and getattr(source, "history_only", False)):
            return False
        meta = self.store.data.get("sessionMeta", {}).get(session_id, {})
        is_external = (
            session.get("runtime") == "external-pi"
            or meta.get("runtime") == "external-pi"
            or bool(source and getattr(source, "external_pi", False))
        )
        if is_external:
            self.toast.emit("外部 Pi 会话暂不支持创建分支")
            return False
        target_file = session.get("file") or (source.file if source else "")
        if not target_file and (bool(source and source.busy) or session_id.startswith("pending-") or not session.get("history")):
            self.toast.emit("首条消息尚未落盘，请等待落盘后再创建分支")
            return False
        record = self._new_view(session.get("workspace") or self.store.data["workspace"])
        record.cowork = session.get("cowork", "")
        if "workbench" in meta:
            record.workbench = self._workbenches.restore(meta)
        record.workbench_starter = meta.get("workbenchStarter", "")
        record.history = [] if target_file else copy.deepcopy(session.get("history", []))
        record.model = session.get("model") or record.model
        record.provider = session.get("provider") or record.provider
        self._apply_session_settings(record, meta)
        record.fork_source_id = session_id
        self._activate(record)
        target = {"targetFile": target_file}
        if entry_id is not None:
            target["entryId"] = entry_id
        started = bool(self._command_pi("fork", **target))
        if not started:
            record.fork_source_id = ""
        return started

    def _session_action(self, action, session_id, **values):
        session = next((s for s in self._sessions if s["id"] == session_id), None)
        if not session or is_history_only(session):
            return False
        payload = {"action": action, "sessionFile": session.get("file"), "history": session.get("history", []),
            "cwd": session.get("workspace") or self.store.data["workspace"] or str(self.store.directory),
            "sessionDir": str(self._cowork.session_directory(session["cowork"]) if session.get("cowork")
                              else self.store.directory / "pi/sessions"), **values}
        if session_id in self._management_jobs or session_id in self._session_files.pending:
            return False
        self._management_jobs.add(session_id)
        self.chatChanged.emit()
        def execute():
            self._wait_for_startup_kernel_verification()
            if self._closing:
                raise RuntimeError("应用正在退出")
            from .windows_job import run_managed
            result = run_managed([node_executable(), str(self._release / "bridge.mjs"), "--session-action"],
                input=json.dumps(payload), capture_output=True, text=True, encoding="utf-8", timeout=30, creationflags=CREATE_NO_WINDOW)
            output = json.loads(result.stdout)
            if result.returncode or not output.get("ok"):
                raise RuntimeError(output.get("error", "会话操作失败"))
            return {"oldId": session_id, "action": action, "session": output["session"]}
        self._job("session-action:" + session_id, execute)
        return True

    @Property("QVariantList", notify=attachmentsChanged)
    def attachments(self):
        items = [{k: v for k, v in item.items() if k != "data"} for item in self._view.attachments]
        if getattr(self._view, '_database_upload_lock', False):
            for item in items:
                if item.get('databaseUsage') in ('turn_ref', 'library'):
                    item['indexing'] = True
        return items

    @Slot(str, result=bool)
    def sortProjectByRecent(self, project_id):
        project = next((p for p in self.store.data["projects"] if p["id"] == project_id), None)
        if not project or self._show_archived or project.get("archived"):
            return False
        key = os.path.normcase(project["path"])
        metadata = self.store.data["sessionMeta"]
        changed = False
        for session in self._sessions:
            if not isinstance(session, dict) or session.get("cowork"):
                continue
            meta = metadata.get(session.get("id"))
            if (not isinstance(meta, dict) or meta.get("archived") or meta.get("pinned")
                    or "sidebarOrder" not in meta or self._project_workspace_key(session.get("workspace")) != key):
                continue
            del meta["sidebarOrder"]
            changed = True
        if changed:
            self.store.save()
            self.chatChanged.emit()
        return changed

    @Slot(str, str, str, bool, result=bool)
    def reorderProjectSession(self, project_id, session_id, target_id, after):
        if not project_id or self._show_archived or session_id == target_id:
            return False
        siblings = [row for row in self.projectRows
                    if row["kind"] == "session" and row["projectId"] == project_id]
        # A dragged item or its target may only be visible in the open picker.
        siblings.extend(self._sidebar_picker.project_rows(project_id))
        target = next((row for row in siblings if row["id"] == target_id), None)
        if target is None:
            return False
        if not any(row["id"] == session_id and row["pinned"] == target["pinned"] for row in siblings):
            return False
        from .sidebar_model import insert_session
        if not insert_session(self.store.data["sessionMeta"], self._project_session_ids[project_id],
                              session_id, target_id, after):
            return False
        self.store.save()
        self.chatChanged.emit()
        return True

    @Slot(str, str, result=bool)
    def moveProject(self, project_id, before_id=""):
        """Reorder the sidebar project folders, keeping pinned ones grouped on top."""
        projects = self.store.data["projects"]
        source = next((p for p in projects if p.get("id") == project_id), None)
        if source is None or before_id == project_id:
            return False
        target = next((p for p in projects if p.get("id") == before_id), None) if before_id else None
        source_remote = bool(source.get("environment") and source.get("remotePath"))
        target_remote = bool(target.get("environment") and target.get("remotePath")) if target is not None else source_remote
        if (before_id and target is None) or (target is not None and (bool(target.get("pinned")) != bool(source.get("pinned")) or target_remote != source_remote)):
            return False
        ordered = [p for p in projects if p is not source]
        ordered.insert(next((i for i, p in enumerate(ordered) if p is target), len(ordered)) if target is not None else len(ordered), source)
        if ordered == projects:
            return False
        projects[:] = ordered
        self.store.save()
        self.chatChanged.emit()
        return True

    @Slot(str)
    def toggleProject(self, project_id):
        if project_id in self._collapsed_projects:
            self._collapsed_projects.remove(project_id)
        else:
            self._collapsed_projects.add(project_id)
            self._expanded_projects.discard((project_id, self._show_archived))
        self.chatChanged.emit()

    @Slot(str, result=bool)
    @Slot(str, bool, result=bool)
    def openProject(self, project_id, fresh=False, *, rebuild=False):
        project = next((p for p in self.store.data['projects'] if p['id'] == project_id), None)
        if not project or self._cowork.active or self._view.cowork:
            return False
        path = Path(project['path'])
        is_remote = bool(project.get('environment') and project.get('remotePath'))
        try:
            if not path.is_absolute():
                return False
            if is_remote or rebuild:
                path.mkdir(parents=True, exist_ok=True)
            resolved = path.resolve(strict=True)
            if not resolved.is_dir():
                return False
        except (OSError, ValueError, RuntimeError):
            return False
        if (not fresh and not self._view.id and not self._view.external_pi
                and (self._view.draft or self._view.attachments)
                and self.store.data['activeProject'] == project_id and str(resolved) == self._view.workspace):
            if is_remote:
                remote_projects.check_folder(self, project)
            return True
        project = self._use_project(str(resolved), fresh=fresh)
        if is_remote:
            remote_projects.check_folder(self, project)
        return True

    @Slot(str, bool, result=bool)
    def rebuildProject(self, project_id, fresh):
        return self.openProject(project_id, fresh, rebuild=True)

    @Slot(str, result=bool)
    @Slot(str, str, result=bool)
    def dropProjects(self, raw, project_id=''):
        try:
            urls = json.loads(raw)
        except (ValueError, TypeError):
            return False
        files = []
        opened_folder = False
        for value in urls:
            url = QUrl(value)
            if not url.isLocalFile():
                files.append(value)
            elif Path(url.toLocalFile()).is_dir():
                if self.setWorkspace(value):
                    opened_folder = True
            else:
                files.append(value)
        if files:
            self._session_files.importFiles(json.dumps(files), project_id)
        return opened_folder

    @Slot(str, result=bool)
    def addAttachments(self, raw):
        if self._view.busy and self._view.phase != "running":
            self.toast.emit("Pi 加载完成后可添加附件")
            return False
        accepted = False
        added = []
        encode_image = not self._cowork.image_paths_only(self._view)
        try:
            for url in json.loads(raw):
                parsed = QUrl(url)
                if not parsed.isLocalFile():
                    continue
                item = self._file_attachment(url, encode_image=encode_image)
                if item is None: continue
                if any(existing["path"] == item["path"] for existing in self._view.attachments):
                    accepted = True
                    continue
                if len(self._view.attachments) >= 20:
                    self.toast.emit("一次最多添加 20 个附件")
                    break
                self._view.attachments.append(item)
                added.append(item)
                accepted = True
        except (ValueError, OSError):
            self.toast.emit("无法读取附件")
        database = getattr(self, 'database', None)
        if added and database is not None and database.enabled_for(self._view):
            tables = [item for item in added if item.get('kind') == 'file'
                      and Path(item.get('path', '')).suffix.lower() in TABLE_SUFFIXES]
            rejected, errors = check_tables(database, self._view, tables)
            for item in rejected:
                self._view.attachments.remove(item)
                added.remove(item)
            for message in errors:
                self.toast.emit(message)
            for item in tables:
                if item not in rejected:
                    item['databaseUsage'] = 'database'
            # Reuse registered documents without uploading them again. Other
            # files remain ordinary until the user chooses to index them.
            if (getattr(database, 'installed', False)
                    and getattr(database, 'sessionEnabled', False)
                    and getattr(database, 'supportsDocuments', False)):
                for item in added:
                    if (item.get('kind') == 'file'
                            and Path(item.get('path', '')).suffix.lower() in DOCUMENT_SUFFIXES):
                        if getattr(database, 'existing_document', lambda _: False)(item['path']) is True:
                            item.update(databaseSource=True, databaseUsage='existing')
                        else:
                            item['databaseUsage'] = 'ordinary'
        if accepted:
            # Remote project: upload the new local files to the server in the background.
            from .remote_attachments import service as remote_attachments
            record = self._view
            remote_attachments(self).stage(record, lambda: record.attachments,
                                           lambda: Controller._attachment_upload_changed(self, record),
                                           persist=(lambda: self._save_draft(record))
                                           if callable(getattr(self, "_save_draft", None)) else None)
        self.attachmentsChanged.emit()
        return accepted

    def _file_attachment(self, url, *, encode_image=True, include_web=False):
        parsed = QUrl(url)
        if include_web and parsed.scheme().lower() in ("http", "https"):
            return self._web_attachment(url)
        if not parsed.isLocalFile(): return None
        path = Path(parsed.toLocalFile()).resolve(strict=True)
        if not path.is_file() and not path.is_dir(): return None
        kind = "folder" if path.is_dir() else "file"
        image = None
        if path.is_file() and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
            if path.stat().st_size > 20 * 1024 * 1024:
                self.toast.emit("图片不能超过 20 MB")
                return None
            reader = QImageReader(str(path))
            size = reader.size()
            if size.isValid() and size.width() * size.height() > 40_000_000:
                self.toast.emit("图片尺寸过大")
                return None
            image = reader.read()
            if image.isNull():
                return None
        # localFile marks entries read from this computer; remote projects upload them.
        item = {"id": uuid.uuid4().hex, "name": path.name, "path": str(path), "kind": kind, "localFile": True}
        if image is not None:
            item.update(kind="image", preview=QUrl.fromLocalFile(str(path)).toString())
            if encode_image:
                item.update(data=self._image_data(image), mime="image/png")
        from .draft_attachments import capture_attachment_metadata
        return capture_attachment_metadata(item)

    @staticmethod
    def _image_data(image):
        if max(image.width(), image.height()) > 2560:
            from PySide6.QtCore import Qt
            image = image.scaled(2560, 2560, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        image.save(buffer, "PNG")
        return base64.b64encode(bytes(buffer.data())).decode()

    @Slot(result=bool)
    def hasClipboardAttachments(self):
        mime = QGuiApplication.clipboard().mimeData()
        return mime is not None and (mime.hasImage() or any(url.isLocalFile() for url in mime.urls()))

    @Slot(result=bool)
    def pasteAttachments(self):
        return self._paste_attachments(
            lambda urls: self.addAttachments(json.dumps(urls)), lambda: self.store.directory / "attachments")

    @Slot(result="QVariantMap")
    def pastePaneAttachments(self):
        urls = []

        def collect(items):
            urls.extend(items)
            return True

        handled = self._paste_attachments(collect, lambda: self.store.directory / "attachments")
        return {"handled": handled, "urls": urls}

    def _paste_attachments(self, accept, clipboard_folder):
        mime = QGuiApplication.clipboard().mimeData()
        if mime is None:
            return False
        urls = [url for url in mime.urls() if url.isLocalFile()]
        # IDEs can advertise URI/image formats alongside code. Only a text
        # representation of the copied files themselves should prefer files.
        file_texts = {
            "\n".join(url.toString() for url in urls),
            "\n".join(url.toLocalFile() for url in urls),
            "\n".join(os.path.normpath(url.toLocalFile()) for url in urls),
        }
        clipboard_text = mime.text()
        if clipboard_text and (not urls or clipboard_text.replace("\r\n", "\n").rstrip("\n") not in file_texts):
            if len(clipboard_text) < 2000 and clipboard_text.count("\n") < 79:
                return False
            # Keep the original line endings. Pi receives the path just like any other file.
            created = False
            try:
                folder = clipboard_folder()
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / ("clipboard-" + uuid.uuid4().hex[:12] + ".txt")
                with path.open("x", encoding="utf-8", newline="") as stream:
                    created = True
                    stream.write(clipboard_text)
                if accept([QUrl.fromLocalFile(str(path)).toString()]):
                    created = False
            except (OSError, UnicodeError):
                self.toast.emit("无法保存粘贴的文本，请检查磁盘空间和目录权限")
            finally:
                if created:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        self.toast.emit("无法清理未添加的文本附件")
            # A rejected attachment must not fall through to a huge inline paste.
            return True
        if urls and accept([url.toString() for url in urls]):
            return True
        if mime.hasImage():
            image = QGuiApplication.clipboard().image()
            if image.isNull() or image.width() * image.height() > 40_000_000:
                return False
            folder = clipboard_folder()
            folder.mkdir(exist_ok=True)
            path = folder / ("clipboard-" + uuid.uuid4().hex[:12] + ".png")
            if image.save(str(path)):
                if accept([QUrl.fromLocalFile(str(path)).toString()]):
                    return True
                path.unlink(missing_ok=True)
        return False

    @Slot(str)
    def removeAttachment(self, attachment_id):
        self._view.attachments = [item for item in self._view.attachments if item["id"] != attachment_id]
        from .remote_attachments import cancel_removed
        cancel_removed(self)
        self.attachmentsChanged.emit()

    @Slot(str, str, result=bool)
    def setAttachmentDatabaseUsage(self, attachment_id, usage):
        """Switch a spreadsheet or reference document's Database usage."""
        if usage not in ('database', 'ordinary', 'turn_ref', 'library', 'existing'):
            return False
        item = next((row for row in self._view.attachments if row.get('id') == attachment_id), None)
        if not item or item.get('kind') != 'file':
            return False
        suffix = Path(item.get('path', '')).suffix.lower()
        is_table = suffix in TABLE_SUFFIXES
        is_document = suffix in DOCUMENT_SUFFIXES
        if not is_table and not is_document:
            return False
        if usage == 'existing' and not (is_document and item.get('databaseSource')
                                        and self.database.sessionEnabled and self.database.existing_document(item['path'])):
            return False
        if (is_document and usage == 'database') or (is_table and usage in ('turn_ref', 'library')):
            return False
        if is_document and usage in ('turn_ref', 'library'):
            database = getattr(self, 'database', None)
            if (database is None or not getattr(database, 'installed', False)
                    or not getattr(database, 'sessionEnabled', False)
                    or not getattr(database, 'supportsDocuments', False)
                    or getattr(database, 'engineVersionMismatch', False)):
                return False
            try:
                database._knowledge_preflight('document-check', str(item.get('path', '')))
            except (OSError, RuntimeError, ValueError) as error:
                item['databaseUsage'] = 'ordinary'
                self.attachmentsChanged.emit()
                self.toast.emit(f"{item.get('name', Path(item.get('path', '')).name)}：{error}")
                return False
        if usage == 'database':
            database = getattr(self, 'database', None)
            if database is None or not database.sessionEnabled:
                return False
            if item.get('databaseUsage') != 'database':
                try:
                    database.preflight(self._view, [item])
                except ValueError as error:
                    self.toast.emit(f"{item.get('name', Path(item.get('path', '')).name)}：{error}")
                    return False
        item['databaseUsage'] = usage
        self.attachmentsChanged.emit()
        return True

    @Property(str, notify=chatChanged)
    def activeSession(self):
        return self._view.id

    @Property('QVariantMap', notify=chatChanged)
    def activeRemoteWorkspace(self):
        return self._remote_project_for_workspace(self._view.workspace) or {}

    @Property(str, notify=viewChanged)
    def conversationToken(self):
        return self._view.key

    @Slot(str, result=QObject)
    def cachedConversationModel(self, key):
        return self._conversation_views.models.get(key)

    @Slot(str, result=int)
    def conversationBodyEpoch(self, key):
        record = self._pool.records.get(key)
        return record.body_epoch if record and record.loaded else -1

    @Slot(result=bool)
    def blankConversation(self):
        record = self._view
        return not (self._cowork.active or record.cowork or record.id or record.file or record.transcript or record.messages or record.busy
                    or self.messageCount or self.loading)

    @Slot(str, result=str)
    def cachedConversationToken(self, session_id):
        record = self._pool.find(session_id)
        if (record and record.loaded and record.key in self._conversation_views.models
                and (record.busy or not record.transcript or record.transcript.matches_source())):
            return record.key
        return ''

    @Property(str, notify=chatChanged)
    def sessionTitle(self):
        if getattr(self._view, 'cowork_builder', ''):
            return self._view.title
        return next((s["title"] for s in self._sessions if s["id"] == self._view.id), self._view.initial_title or "")

    @Property(bool, notify=chatChanged)
    def busy(self):
        return self._view.busy

    @Property(str, notify=chatChanged)
    def toolStatus(self):
        if self._view.operation:
            return "正在保存 MCP 配置"
        return self._view.tool_status

    @Property("QVariantMap", notify=chatChanged)
    def composerActivity(self):
        """Describe only the current operation, never a previous turn or its arguments."""
        record = self._view
        if record.operation:
            return {'hint': '正在验证并保存 MCP 服务配置。'}
        if self.compacting:
            return {'hint': '正在整理历史消息，为后续对话腾出上下文空间。'}
        if not record.busy or record.cancelled:
            return {}
        if record.action in SESSION_ACTIVITY:
            return {'hint': SESSION_ACTIVITY[record.action][1]}
        if record.phase == 'loading':
            return {'hint': '正在启动会话运行环境。'}
        if record.approval:
            return {'hint': '等待你的确认'}
        if record.network_retry:
            return {'hint': '正在重试模型请求。'}
        if record.preparing_tools:
            return {'hint': '正在准备工具调用', 'tools': [t['name'] for t in record.preparing_tools if t.get('name')][:3]}
        if record.active_tool_ids:
            row = next((m for m in reversed(record.messages) if m.get('role') == 'assistant'), {})
            names = [t['name'] for t in row.get('tools', ()) if t.get('state') == 'running' and t.get('name')]
            return {'hint': '正在运行工具', 'tools': list(dict.fromkeys(names))[:3]}
        if record.action == 'widget-notify':
            return {'hint': '正在响应组件或其他会话发来的消息。'}
        if record.action == 'staged-continue':
            return {'hint': '正在分阶段继续'}
        if record.action == 'resume-model':
            return {'hint': '正在恢复模型生成。'}
        return {'hint': '正在生成回复。' if record.phase == 'running' else '正在等待会话操作完成。'}

    @Property(bool, notify=chatChanged)
    def compactionAvailable(self):
        return bool(self._view.id and self._view.file and self._view.model and not self._kernel_busy)

    @Property(bool, notify=chatChanged)
    def compacting(self):
        return self._view.compaction_running or (self._view.busy and self._view.action == "compact")

    @Property(bool, notify=chatChanged)
    def asyncCompacting(self):
        return self._view.async_compaction_running

    def _reasoning_levels(self, record=None):
        if record and record.provider == GROUP_PROVIDER:
            return []
        if record and record.provider and record.model:
            provider_id, alias = record.provider, record.model
        else:
            provider_id, alias = self.store.data["selectedProvider"], self.store.data["selectedModel"]
        provider = next((p for p in self.store.data["providers"] if p["id"] == provider_id), {})
        model = next((m for m in provider.get("models", []) if m["alias"] == alias), {})
        return reasoning_levels(model)

    def _reconcile_reasoning(self, record):
        if record.provider == GROUP_PROVIDER: return
        value = reconcile_effort(record.reasoning_effort, self._reasoning_levels(record))
        if value != record.reasoning_effort:
            record.reasoning_effort = value
            if record.id:
                self.store.data["sessionMeta"].setdefault(record.id, {})["reasoningEffort"] = value
            if record is self._view:
                self.store.data["ui"]["reasoningEffort"] = value
                self.reasoningChanged.emit()

    @Property("QStringList", notify=reasoningDetectionChanged)
    def reasoningLevels(self):
        if self._view.external_pi:
            levels = self._view.external_thinking_levels or ["minimal", "low", "medium", "high"]
            return [level for level in levels if level != "off"]
        return self._reasoning_levels(self._view)

    @Property(str, notify=reasoningChanged)
    def reasoningEffort(self):
        return self._view.reasoning_effort

    @Property(str, notify=reasoningDetectionChanged)
    def reasoningLevelsState(self):
        return self._reasoning_discovery.states()['levels']

    @Property(str, notify=reasoningDetectionChanged)
    def reasoningFormatState(self):
        return self._reasoning_discovery.states()['format']

    @Property(str, notify=reasoningDetectionChanged)
    def reasoningDetectionState(self):
        states = list(self._reasoning_discovery.states().values())
        return next((state for state in ('probing', 'failed', 'unknown') if state in states),
                    'manual' if all(state == 'manual' for state in states) else 'known')

    @Property(str, notify=reasoningDetectionChanged)
    def reasoningFormat(self):
        return (self._reasoning_discovery.current() or {}).get('reasoningFormat', 'openai')

    @Property('QVariantMap', notify=reasoningDetectionChanged)
    def reasoningSettings(self):
        return self.modelReasoningSettings(self.store.data['selectedProvider'], self.store.data['selectedModel'])

    @Property(bool, notify=reasoningDetectionChanged)
    def reasoningLevelsAuto(self):
        return self.reasoningSettings.get('reasoningLevelsAuto', True)

    @Property(bool, notify=reasoningDetectionChanged)
    def reasoningFormatAuto(self):
        return self.reasoningSettings.get('reasoningFormatAuto', True)

    @Property('QVariant', notify=reasoningDetectionChanged)
    def reasoningOffSupported(self):
        if not self.reasoningFormatAuto:
            return None
        return self.reasoningSettings.get('reasoningFormatDetection', {}).get('offSupported')

    @Property(str, notify=reasoningDetectionChanged)
    def reasoningSwitchStatus(self):
        if not self.reasoningFormatAuto:
            return 'manual'
        return self.reasoningSettings.get('reasoningFormatDetection', {}).get('status', 'unknown')

    @Property('QVariantList', constant=True)
    def reasoningFormatOptions(self):
        return FORMAT_OPTIONS

    @Slot(str, str, result='QVariantMap')
    def modelReasoningSettings(self, provider, alias):
        return self._reasoning_discovery.settings(provider, alias)

    @Slot(str, str, 'QVariantList', bool, result=bool)
    def setModelReasoningLevels(self, provider, alias, levels, automatic):
        try:
            return self._reasoning_discovery.set_levels(provider, alias, levels, automatic)
        except (ValueError, OSError, RuntimeError) as error:
            self.toast.emit(str(error))
            return False

    @Slot(str, str, str, bool, result=bool)
    def setModelReasoningFormat(self, provider, alias, value, automatic):
        try:
            return self._reasoning_discovery.set_format(provider, alias, value, automatic)
        except (ValueError, OSError, RuntimeError) as error:
            self.toast.emit(str(error))
            return False

    @Slot(str, str, result=bool)
    def redetectModelReasoning(self, provider, alias):
        row = self._reasoning_discovery.model(provider, alias)
        if row:
            self.gateway.compatibility.clear_provider(provider)
        return self._reasoning_discovery.refresh(provider, only=row['upstream']) if row else False

    @Slot(result=bool)
    def redetectReasoning(self):
        return self.redetectModelReasoning(self.store.data['selectedProvider'], self.store.data['selectedModel'])

    @Slot(str, str, result=bool)
    def ensureModelReasoningDetection(self, provider, alias):
        return self._reasoning_discovery.ensure(provider, alias)

    @Slot(result=bool)
    def ensureReasoningDetection(self):
        if self.modelGroupSelected:
            return False
        return self.ensureModelReasoningDetection(self.store.data['selectedProvider'], self.store.data['selectedModel'])

    @Slot(str, result=bool)
    def setReasoningEffort(self, value):
        if self.modelGroupSelected:
            return False
        if value != "off" and value not in self.reasoningLevels: return False
        record = self._view
        record.reasoning_effort = value
        if not record.external_pi:
            self.store.data["ui"]["reasoningEffort"] = value
        if record.id:
            self.store.data["sessionMeta"].setdefault(record.id, {})["reasoningEffort"] = value
        self.store.save()
        if record.external_pi:
            if record.process:
                self._pool.write(record, {"type": "set_reasoning", "level": value})
        else:
            self._pool.write(record, {"type": "reasoning_effort", "value": value})
        self.reasoningChanged.emit()
        return True

    @Property(bool, notify=changed)
    def serverRunning(self):
        return self.public_server is not None

    @Property("QVariantList", notify=proxyKeysChanged)
    def proxyKeys(self):
        return [key_summary(row) for row in self.store.data["server"]["keys"]]

    @Property("QStringList", notify=changed)
    def proxyAddresses(self):
        return ["127.0.0.1"] + (lan_addresses() if self.store.data["server"]["lan"] else [])

    @Slot()
    def refreshProxyAddresses(self):
        self.changed.emit()

    @Slot(result=str)
    def generateProxyKey(self):
        return generate_key()

    @Slot(result="QVariantMap")
    def takeCreatedProxyKey(self):
        value, self._created_proxy_key = self._created_proxy_key, {}
        return value

    def _sync_proxy_usage(self):
        usage, updated = self._proxy_keys.usage(), False
        for row in self.store.data["server"]["keys"]:
            value = usage.get(row["id"], row.get("lastUsedAt", ""))
            if value != row.get("lastUsedAt", ""):
                row["lastUsedAt"], updated = value, True
        if updated:
            self.proxyKeysChanged.emit()

    def _commit_proxy_keys(self, rows):
        old = self.store.data["server"]["keys"]
        self.store.data["server"]["keys"] = rows
        try:
            self.store.save()
        except (OSError, RuntimeError) as exc:
            self.store.data["server"]["keys"] = old
            self.toast.emit("Key 保存失败：" + str(exc))
            return False
        self._proxy_keys.update(rows)
        self.proxyKeysChanged.emit()
        self.changed.emit()
        return True

    @Slot(str, str, str, result=bool)
    def saveProxyKey(self, key_id, name, value):
        self._created_proxy_key = {}
        try:
            self._sync_proxy_usage()
            rows = copy.deepcopy(self.store.data["server"]["keys"])
            existing = next((row for row in rows if row["id"] == key_id), None)
            if key_id and existing is None:
                raise ValueError("Key 已不存在")
            if not existing and len(rows) >= 100:
                raise ValueError("最多保存 100 个 Key")
            fresh = value.strip() or (generate_key() if existing is None else "")
            row = make_key(name, fresh) if fresh else {**existing, "name": name.strip()}
            if not row["name"] or len(row["name"]) > 80 or any(ord(c) < 32 for c in row["name"]):
                raise ValueError("Key 名称需为 1–80 个字符")
            if any(item["id"] != key_id and (item["digest"] == row["digest"] or item["name"] == row["name"]) for item in rows):
                raise ValueError("Key 名称和 Key 值不能与现有条目重复")
            if existing:
                existing.update(name=row["name"], digest=row["digest"], hint=row["hint"])
            else:
                rows.append(row)
            if self._commit_proxy_keys(rows):
                if fresh:
                    self._created_proxy_key = {"id": existing["id"] if existing else row["id"], "key": fresh}
                self.toast.emit("Key 已保存，对新请求生效")
                return True
        except ValueError as exc:
            self.toast.emit(str(exc))
        return False

    @Slot(str, bool)
    def setProxyKeyEnabled(self, key_id, enabled):
        self._sync_proxy_usage()
        rows = copy.deepcopy(self.store.data["server"]["keys"])
        row = next((row for row in rows if row["id"] == key_id), None)
        if row is None:
            return self.toast.emit("Key 已不存在")
        row["enabled"] = enabled
        if self._commit_proxy_keys(rows):
            self.toast.emit("Key 已启用" if enabled else "Key 已停用")

    @Slot(str)
    def revokeProxyKey(self, key_id):
        self._sync_proxy_usage()
        rows = [row for row in self.store.data["server"]["keys"] if row["id"] != key_id]
        if self._commit_proxy_keys(rows):
            self.toast.emit("Key 已撤销，对新请求生效")

    @Property(str, notify=changed)
    def kernelVersion(self):
        try:
            return installed_version(self._release)
        except (FileNotFoundError, KeyError):
            return "未安装"

    @Property(QObject, constant=True)
    def appAbout(self): return self._app_about

    @Property(bool, notify=changed)
    def kernelBusy(self):
        return self._kernel_busy

    @Property(str, notify=changed)
    def lastSendError(self):
        return self._last_send_error

    @Property(str, notify=changed)
    def kernelStatus(self):
        return self._kernel_status

    @Property(str, notify=changed)
    def latestVersion(self):
        return self._latest

    @Property(str, notify=workspaceChanged)
    def workspacePath(self):
        return self._view.workspace if self._view.cowork else self.store.data["workspace"]

    @Property(str, notify=workspaceChanged)
    def workspaceName(self):
        if self._view.cowork:
            return Path(self._view.workspace).name or self._view.workspace
        project = next((p for p in self.store.data["projects"] if p["id"] == self.store.data["activeProject"]), None)
        return project["name"] if project else Path(self.store.data["workspace"]).name if self.store.data["workspace"] else "选择工作目录"

    @Property("QVariantMap", notify=approvalChanged)
    def pendingApproval(self):
        item = self.deferredApproval
        return self._view.approval or self._vision_setup.pending or (item if item.get('reviewing') else {})

    @Property("QVariantMap", notify=approvalChanged)
    def deferredApproval(self):
        return next((item for item in getattr(self._view, 'deferred_approvals', ()) if not item.get('hidden')), {})

    @Slot(str, bool)
    def reviewDeferredApproval(self, request_id, review):
        item = self.deferredApproval
        if item.get('id') != request_id:
            return
        if not review:
            if item.get('visionSetup'):
                item['hidden'] = True
            else:
                self._view.deferred_approvals.remove(item)
        elif item.get('visionSetup'):
            self.openVisionSettingsRequested.emit()
            return
        else:
            item['reviewing'] = True
        self.approvalChanged.emit()

    def _dangerous_allowed(self, record):
        if record.history_only: return False
        meta = self.store.data["sessionMeta"].get(record.id, {})
        if (not record.id or record.global_agent or record.cowork and not self._cowork.uses_main_tools(record)
                or meta.get("archived") or meta.get('pluginSession')):
            return False
        return meta.get("dangerousAllowed") is True

    def _sync_dangerous_approval(self, record):
        if record.process is not None:
            self._pool.write(record, {"type": "dangerous_approval", "allowed": self._dangerous_allowed(record)})
        self.changed.emit()

    def _clear_dangerous_approval(self, session_id):
        self.store.data["sessionMeta"].get(session_id, {}).pop("dangerousAllowed", None)
        record = self._pool.find(session_id)
        if record:
            self._sync_dangerous_approval(record)

    @Property(bool, notify=changed)
    def dangerousAllowed(self):
        return self._dangerous_allowed(self._view)

    @Property(bool, notify=approvalChanged)
    def canGrantDangerousApproval(self):
        category = self._view.approval.get("dangerCategory")
        meta = self.store.data["sessionMeta"].get(self._view.id, {})
        return bool(self._view.id and not self._view.global_agent and not meta.get("archived") and not meta.get('pluginSession')
                    and (not self._view.cowork or self._cowork.uses_main_tools(self._view))
                    and self._view.approval.get("method") == "confirm"
                    and type(category) is int and 1 <= category <= 7)

    @Slot()
    def grantDangerousApproval(self):
        if not self.canGrantDangerousApproval:
            return
        record = self._view
        meta = self.store.data["sessionMeta"].setdefault(record.id, {})
        previous = meta.get("dangerousAllowed")
        meta["dangerousAllowed"] = True
        try:
            self.store.save()
        except (OSError, RuntimeError):
            if previous is None:
                meta.pop("dangerousAllowed", None)
            else:
                meta["dangerousAllowed"] = previous
            return self.toast.emit("会话授权保存失败")
        self._sync_dangerous_approval(record)
        self.respondApproval(True)

    @Slot()
    def revokeDangerousApproval(self):
        record = self._view
        meta = self.store.data["sessionMeta"].get(record.id, {})
        previous = meta.pop("dangerousAllowed", None)
        try:
            self.store.save()
        except (OSError, RuntimeError):
            if previous is not None:
                meta["dangerousAllowed"] = previous
            return self.toast.emit("会话授权保存失败")
        self._sync_dangerous_approval(record)

    @Property("QVariantMap", notify=agentResourcesChanged)
    def agentResources(self):
        return self._view.resources

    @Property("QVariantMap", notify=contextUsageChanged)
    def contextUsage(self):
        usage = self._view.context_usage
        return usage if usage.get("model") == self._view.model else {}

    @Property("QVariantList", notify=backgroundJobsChanged)
    def backgroundJobs(self):
        return self._view.background_jobs

    @Slot(str, result=bool)
    def openBackgroundJobOutput(self, job_id):
        record = self._view
        if not (record.ready and record.process and record.background_jobs_session
                and any(job['id'] == job_id for job in record.background_jobs)):
            return False
        self._background_job_output = (record, record.process, record.background_jobs_session, job_id)
        return True

    @Slot()
    def closeBackgroundJobOutput(self):
        self._background_job_output = None

    @Slot("QVariantMap", result=bool)
    def pollBackgroundJobOutput(self, offsets):
        selection = self._background_job_output
        if not selection:
            return False
        record, process, session_id, job_id = selection
        if record is not self._view or process is not record.process:
            return False

        def receive(result):
            if self._background_job_output is selection and record is self._view:
                self.backgroundJobOutputReceived.emit(result)

        return self._pool.query_job_output(record, session_id, job_id, offsets, receive)

    @Slot(str)
    def stopBackgroundJob(self, job_id):
        record = self._view
        if record.ready and record.process and any(
            job["id"] == job_id and not job.get("stopping") for job in record.background_jobs
        ):
            self._write_pi({"type": "stop-background-job", "sessionId": record.background_jobs_session, "id": job_id}, record)

    @Property("QVariantList", notify=chatChanged)
    def sessionTree(self):
        return self._view.tree

    @Slot(bool)
    def respondApproval(self, allowed):
        if self.pendingApproval.get('deferred'):
            item = self.deferredApproval
            self._view.deferred_approvals.remove(item)
            if allowed:
                self._restore_approval(self._view, item)
            self.approvalChanged.emit()
            return
        if self.pendingApproval.get('visionSetup'):
            self._vision_setup.answer(allowed)
            return
        value = allowed if self._view.approval.get("method") == "confirm" else None
        host = getattr(getattr(self, '_desktop_plugins', None), '_host_services', None)
        service = getattr(host, '_sessions', None)
        if service and service.desktop_answer(self._view, self._view.approval.get('id'), value):
            self.chatChanged.emit()
            return
        self._write_pi({"type": "ui_response", "id": self._view.approval.get("id"), "value": value})
        self._clear_pi_approval(self._view)
        self.chatChanged.emit()

    @Slot(str)
    def respondPiDialog(self, value):
        self._write_pi({"type": "ui_response", "id": self._view.approval.get("id"), "value": value})
        self._clear_pi_approval(self._view)
        self.chatChanged.emit()

    @Slot(str)
    def setToolPermissionMode(self, mode):
        """Apply the user's tool permission choice without interrupting sessions."""
        if mode not in ("auto", "ask"):
            return self.toast.emit("工具执行权限模式无效")
        agent = self.store.data["agent"]
        previous = agent.get("toolPermissionMode", "auto")
        if mode == previous:
            return
        agent["toolPermissionMode"] = mode
        try:
            self.store.save()
        except (OSError, RuntimeError) as exc:
            agent["toolPermissionMode"] = previous
            return self.toast.emit("工具执行权限保存失败：" + str(exc))
        self.changed.emit()
        payload = {"type": "tool_permission_mode", "mode": mode,
                   "language": self.language, "dataDir": str(self.store.directory)}
        for record in self._pool.records.values():
            if record.process is not None:
                self._pool.write(record, payload)

    @Property("QVariantMap", notify=compactionModelChanged)
    def compactionModel(self):
        record = self._view
        meta = self.store.data["sessionMeta"].get(record.id, {})
        supported = not (record.history_only or record.external_pi or record.global_agent or meta.get("pluginSession"))
        return {"supported": supported, "provider": "", "alias": "", **self._compaction_model(record)}

    @Slot(str, str, result=bool)
    def setCompactionModel(self, provider, alias):
        """Pin only this session's summaries. Two empty strings restore inheritance."""
        record = self._view
        if not self.compactionModel["supported"]:
            return False
        selection = {}
        if provider or alias:
            if not any(m["id"] == alias and m["providerID"] == provider for m in self.gateway.models()):
                self.toast.emit("请选择已配置的模型")
                return False
            if self.gateway.resolve(alias)[0]["id"] != provider:
                self.toast.emit("该模型别名在多个供应商中重复，请使用唯一的模型别名")
                return False
            selection = {"provider": provider, "alias": alias}
        previous = self._compaction_model(record)
        if selection == previous:
            return True
        if not record.id or record.id.startswith("pending-"):
            record.draft_compaction_model = selection
        else:
            meta = self.store.data["sessionMeta"].setdefault(record.id, {})
            if selection:
                meta["compactionModel"] = selection
            else:
                meta.pop("compactionModel", None)
            try:
                self.store.save()
            except (OSError, RuntimeError) as exc:
                if previous:
                    meta["compactionModel"] = previous
                else:
                    meta.pop("compactionModel", None)
                self.toast.emit("压缩模型设置保存失败：" + str(exc))
                return False
        if record.process is not None:
            self._pool.write(record, {"type": "compaction_model", "selection": selection or None})
        self.compactionModelChanged.emit()
        return True

    @Slot(bool, result=bool)
    def setAsyncAutoCompaction(self, enabled):
        """Toggle experimental background auto-compaction without restarting Pi."""
        enabled = bool(enabled)
        agent = self.store.data["agent"]
        previous = agent.get("asyncAutoCompaction", False) is True
        if enabled == previous:
            return True
        agent["asyncAutoCompaction"] = enabled
        try:
            self.store.save()
        except (OSError, RuntimeError) as exc:
            agent["asyncAutoCompaction"] = previous
            self.toast.emit("异步自动压缩设置保存失败：" + str(exc))
            return False
        self.changed.emit()
        payload = {"type": "async_auto_compaction", "enabled": enabled}
        for record in self._pool.records.values():
            if record.process is not None:
                self._pool.write(record, payload)
        return True

    @Slot(str)
    def saveAgent(self, raw):
        try:
            values = json.loads(raw)
            for key, low, high in (("maxTokens", 256, 32768),):
                if not low <= int(values[key]) <= high:
                    raise ValueError(f"{key} 范围为 {low}–{high}")
                values[key] = int(values[key])
            if len(values["instructions"]) > 16000:
                raise ValueError("自定义指令不能超过 16000 字符")
            images = values.get('maxContextImages', self.store.data['agent'].get('maxContextImages', 3))
            if type(images) is not int or images < 1:
                raise ValueError('maxContextImages 必须是正整数')
            values["agentDir"] = str(Path(values.get("agentDir") or Path.home() / ".pi/agent").expanduser().resolve())
            for key in ("skillPaths", "extensionPaths"):
                values[key] = [str(Path(p.strip()).expanduser().resolve()) for p in values.get(key, []) if p.strip()]
            previous = dict(self.store.data['agent'])
            self.store.data["agent"].update({k: values[k] for k in ("maxTokens", "instructions", "autoCompaction", "agentDir", "skillPaths", "extensionPaths")})
            self.store.data['agent']['maxContextImages'] = images
            if self.store.data['agent'] == previous:
                return self.toast.emit("Pi 设置已保存，下次加载生效")
            try:
                self.store.save()
            except (OSError, RuntimeError):
                self.store.data['agent'].clear()
                self.store.data['agent'].update(previous)
                raise
            # Each Pi instance keeps its startup settings until its own work is done.
            deferred = self._restart_pi()
            self.changed.emit()
            if deferred:
                self._notify_deferred_apply(deferred)
            else:
                self.toast.emit("Pi 设置已保存，下次加载生效")
        except (ValueError, KeyError, TypeError) as exc:
            self.toast.emit(str(exc))

    @Slot(bool, result=bool)
    def setAutomaticWorktrees(self, enabled):
        agent = self.store.data['agent']
        previous = agent.get('automaticWorktrees', False)
        agent['automaticWorktrees'] = enabled
        try:
            self.store.save()
        except (OSError, RuntimeError) as error:
            agent['automaticWorktrees'] = previous
            self.toast.emit(str(error))
            return False
        if enabled != previous:
            self._skills_widget_changed()
        self.changed.emit()
        return True

    @Slot(str)
    def openPiFolder(self, kind):
        base = Path(self.store.data["agent"].get("agentDir") or Path.home() / ".pi/agent")
        path = base / kind if kind in ("skills", "extensions") else base
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    @Slot()
    def openPiGithub(self):
        QDesktopServices.openUrl(QUrl("https://github.com/earendil-works/pi"))

    def _mcp_path(self, scope, workspace=None):
        if scope == "global":
            return Path(self.store.data["agent"].get("agentDir") or Path.home() / ".pi/agent") / "mcp.json"
        workspace = self._view.workspace if workspace is None else workspace
        if scope == "project" and workspace:
            return Path(workspace) / ".pi/mcp.json"
        raise ValueError("请先打开项目目录")

    @Slot(str, result=str)
    def readMcp(self, scope):
        remote = self._remote_project_config_service().remote_for() if scope == "project" else None
        if remote:
            # Never block on the server here; the panel loads it with remoteProjectConfig.loadMcp().
            return self._remote_project_config_service().cached_mcp_text(remote)
        try:
            path = self._mcp_path(scope)
            return path.read_text(encoding="utf-8") if path.exists() else '{\n  "mcpServers": {}\n}'
        except (ValueError, OSError) as error:
            self.toast.emit(str(error))
            return '{\n  "mcpServers": {}\n}'

    @Slot(str, result=str)
    @Slot(str, str, result=str)
    def mcpConfigPath(self, scope, workspace=None):
        remote = self._remote_project_for_workspace(self._view.workspace if workspace is None else workspace) if scope == "project" else None
        if remote:
            return self._remote_project_config_service().mcp_display(remote)
        try:
            return str(self._mcp_path(scope, workspace))
        except ValueError:
            return "请先打开项目"

    @Property(bool, notify=chatChanged)
    def mcpSaving(self):
        return self._view.operation or bool(self._mcp_jobs)

    @Slot(str, str)
    def saveMcp(self, scope, raw):
        if self.mcpSaving:
            return self.toast.emit("正在保存 MCP 配置")
        try:
            path = self._mcp_path(scope)
            data = json.loads(raw)
            if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
                raise ValueError('请粘贴包含 "mcpServers" 对象的 JSON')
            if len(raw) > 1_000_000:
                raise ValueError("MCP 配置过大")
        except (ValueError, OSError) as error:
            return self.toast.emit(str(error))
        record = self._view
        if scope == "project" and self._remote_project_config_service().remote_for(record):
            record.operation = True
            self.chatChanged.emit()
            self._remote_project_config_service().save_mcp(record, data)
            return
        # Validation has its own job. Do not take over an active turn's status.
        record.operation = not record.busy
        job_name = "mcp-save:" + record.key
        self._mcp_jobs[job_name] = (record, scope, record.workspace)
        self.chatChanged.emit()
        global_raw = raw if scope == "global" else self.readMcp("global")
        project_raw = raw if scope == "project" else self.readMcp("project") if record.workspace and not self._remote_project_config_service().remote_for(record) else '{"mcpServers":{}}'
        def save():
            self._wait_for_startup_kernel_verification()
            if self._closing:
                raise RuntimeError("应用正在退出")
            from .windows_job import run_managed
            result = run_managed([node_executable(), str(self._release / "bridge.mjs"), "--check-mcp"],
                input=json.dumps({"global": global_raw, "project": project_raw}), capture_output=True,
                text=True, encoding="utf-8", timeout=25, creationflags=CREATE_NO_WINDOW)
            checked = json.loads(result.stdout)
            if not checked.get("ok"):
                raise ValueError(checked.get("error", "Pi 未接受此 MCP 配置"))
            path.parent.mkdir(parents=True, exist_ok=True)
            target = path.with_suffix(".json.tmp")
            target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            target.replace(path)
            return scope
        self._job(job_name, save)

    def _mcp_environment(self, workspace=None, extra=(), ordinary=True):
        names = set()
        paths = list(extra)
        for scope in ("global", "project") if ordinary else ():
            try:
                paths.append(self._mcp_path(scope, workspace))
            except ValueError:
                pass
        for path in paths:
            try:
                if path.is_file():
                    names.update(re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}", path.read_text(encoding="utf-8")))
            except (ValueError, OSError):
                pass
        return {name: os.environ[name] for name in names if name in os.environ}

    def _reload_mcp_scope(self, scope, workspace, loading=(), *, removed=''):
        record = self._view
        deferred = 0
        records = list(self._pool.records.values())
        if all(current is not record for current in records):
            records.append(record)
        for record in records:
            if scope != 'global' and record.workspace != workspace:
                continue
            if self._pool.protected(record):
                record.stale = record.mcp_reload_pending = True
                deferred += 1
            else:
                self._pool.retire(record)
            if removed and not record.cowork:
                record.resources['mcp'] = [server for server in record.resources.get('mcp', [])
                                           if server['name'] != removed or server.get('scope') != scope]
            if loading and not record.cowork:
                servers = {server['name']: server for server in record.resources.get('mcp', [])}
                for server in loading:
                    if scope != 'global' or servers.get(server['name'], {}).get('scope') != 'project':
                        servers[server['name']] = server
                record.resources['mcp'] = list(servers.values())
        record = self._view
        if (scope == 'global' or record.workspace == workspace) and record.model and not self._pool.protected(record):
            self._command_pi('inspect', record=record)
        self.chatChanged.emit()
        return deferred

    @Slot()
    def pollCapabilities(self):
        if self._view.process and self._view.ready and not self._view.busy:
            self._write_pi({"type": "resources"})

    @Slot()
    def loadCapabilities(self):
        if not self._view.busy:
            if self._view.process and self._view.ready:
                self.pollCapabilities()
            else:
                self._command_pi("inspect")

    @Slot(str)
    def reconnectMcp(self, name):
        if self._remote_project_config_service().reconnect_refused(self._view, name):
            return
        if re.fullmatch(r"[A-Za-z0-9_-]+", name) and not self._view.busy:
            self._command_pi("mcp-command", text="/mcp reconnect " + name)

    @Slot()
    def refreshAgent(self):
        if not self._view.busy:
            if self._view.background_jobs_active or self._view.subagents_active:
                self._view.stale = True
                return self._command_pi("inspect")
            self._pool.retire(self._view)
            return self._command_pi("inspect")
        return False

    @Slot(str)
    def copy(self, value):
        self._copy_request += 1
        QGuiApplication.clipboard().setText(value)
        self.toast.emit("已复制到剪贴板")

    @Slot(result=str)
    def defaultWorkspace(self):
        active = next((p for p in self.store.data['projects']
                       if p['id'] == self.store.data.get('activeProject') and not p.get('archived') and not remote_projects.is_remote_project(p)), None)
        if active and active.get('path') and Path(active['path']).is_dir():
            return active['path']
        path = conversation_workspace(self.store.default_workspace)
        return str(path) if path else ''

    @Slot(result=str)
    def projectPickerDefaultPath(self):
        active = next((row for row in self.store.data['projects']
                       if row['id'] == self.store.data.get('activeProject')
                       and not row.get('archived') and not remote_projects.is_remote_project(row)), None)
        if active and active.get('path') and Path(active['path']).is_dir():
            return active['path']
        return str(self.store.default_workspace)

    @Slot(str, bool, bool, result=str)
    @Slot(str, bool, bool, str, result=str)
    def selectLocalProjectDirectory(self, raw, create, recursive, runtime='builtin'):
        from stat import S_ISDIR

        if self._cowork.active or self._view.cowork:
            return 'unavailable'
        raw = raw.strip()
        if not raw or '\x00' in raw:
            return 'invalid'
        address = QUrl(raw)
        if address.scheme().lower() == 'file' and (not address.isValid() or not address.isLocalFile()):
            return 'invalid'
        value = address.toLocalFile() if address.isLocalFile() else raw
        if not value or '\x00' in value:
            return 'invalid'
        path = Path(value)
        if not path.is_absolute():
            return 'invalid'
        try:
            try:
                mode = path.stat().st_mode
            except FileNotFoundError:
                if path.is_symlink():
                    return 'not_directory'
                for parent in path.parents if recursive else (path.parent,):
                    try:
                        parent_mode = parent.stat().st_mode
                    except FileNotFoundError:
                        if not recursive or parent.is_symlink():
                            return 'missing_parent'
                        continue
                    except NotADirectoryError:
                        return 'not_directory' if recursive else 'missing_parent'
                    if not S_ISDIR(parent_mode):
                        return 'not_directory' if recursive else 'missing_parent'
                    break
                else:
                    return 'missing_parent'
                if not create:
                    return 'missing'
                try:
                    path.mkdir(parents=recursive)
                except FileExistsError:
                    return 'changed'
                mode = path.stat().st_mode
            if not S_ISDIR(mode):
                return 'not_directory'
            return 'selected' if self.openWorkspaceConversation(str(path), runtime, recursive) else 'changed'
        except PermissionError:
            return 'permission'
        except NotADirectoryError:
            return 'not_directory'
        except (OSError, ValueError, RuntimeError):
            return 'unusable'

    @Slot(str, result=bool)
    def setWorkspace(self, url):
        return self.openWorkspaceConversation(url, 'builtin', False)

    @Slot(str, str, bool, result=bool)
    def openWorkspaceConversation(self, url, runtime, fresh):
        if runtime not in ('external_pi', 'builtin'):
            return False
        if runtime == 'external_pi' and not self.store.data.get('desktop', {}).get('externalPiEnabled'):
            self.toast.emit("请先在「设置 → 本地能力与环境」中开启外部 Pi 运行时（实验性）")
            return False
        if not url and runtime == 'external_pi':
            return self._open_workspace_slot('', runtime, fresh)
        if self._cowork.active and not self._view.cowork:
            self._cowork.requestCreate('', url)
            return False
        if self._view.cowork:
            self._cowork.newTask(self._view.cowork, url)
            return False
        address = QUrl(url)
        path = Path(address.toLocalFile() if address.isLocalFile() else url)
        if not path.is_absolute() or not path.is_dir():
            self.toast.emit('工作目录不存在')
            return False
        self._use_project(str(path), fresh=fresh, runtime=runtime)
        return True

    def _use_project(self, path, *, fresh=False, runtime='builtin'):
        # _ensure_project may register a new project or restore a removed one
        # before _activate can take its own snapshot.
        data = self.store.data
        previous = (len(data['projects']), len(data['removedProjects']))
        project = self._ensure_project(path, reopen=True)
        existing = previous == (len(data['projects']), len(data['removedProjects']))
        self._collapsed_projects.discard(project["id"])
        self._open_workspace_slot(project["path"], runtime, fresh, existing)
        return project

    @staticmethod
    def _normalize_remote_workspace_path(remote_path: str, platform: str) -> str:
        raw = str(remote_path or '').strip()
        if not raw:
            raise ValueError('请输入远程工作目录路径')
        if platform == 'windows':
            if re.match(r'^/[A-Za-z]:(?:[\\/]|$)', raw):
                raw = raw[1:]
            raw = raw.replace('/', '\\')
            if re.fullmatch(r'[A-Za-z]:', raw):
                raw = raw.upper() + '\\'
            elif re.match(r'^[A-Za-z]:\\', raw):
                raw = raw[0].upper() + raw[1:]
                while len(raw) > 3 and raw.endswith('\\'):
                    raw = raw[:-1]
            return raw
        raw = raw.replace('\\', '/')
        if not raw.startswith('/') and not raw.startswith('~'):
            raw = '/' + raw
        while len(raw) > 1 and raw.endswith('/'):
            raw = raw[:-1]
        return raw

    def _remote_mirror_dir(self, environment: str, remote_path: str) -> Path:
        safe_env = re.sub(r'[^A-Za-z0-9._-]+', '_', environment).strip('._-') or 'remote'
        trimmed = remote_path.rstrip('/\\')
        base = re.split(r'[/\\]', trimmed)[-1] if trimmed else 'workspace'
        if not base or re.fullmatch(r'[A-Za-z]:', base):
            base = 'workspace'
        safe_base = re.sub(r'[^A-Za-z0-9._-]+', '_', base).strip('._-')[:40] or 'workspace'
        digest = hashlib.sha256(f"{environment}:{remote_path}".encode('utf-8')).hexdigest()[:8]
        return (self.store.directory / 'remote-workspaces' / safe_env / f"{safe_base}-{digest}").resolve()

    def _remote_project_for_workspace(self, workspace_path: str) -> dict | None:
        if not workspace_path:
            return None
        try:
            key = self._project_workspace_key(workspace_path)
        except OSError:
            return None
        project = next((p for p in self.store.data['projects'] if os.path.normcase(p['path']) == key), None)
        if not project or not project.get('environment') or not project.get('remotePath'):
            return None
        env = next((row for row in self._remote_environments.configured() if row['name'] == project['environment']), None)
        return {
            'environment': project['environment'],
            'host': (env or {}).get('host') or project.get('remoteHost') or project['environment'],
            'platform': (env or {}).get('platform') or project.get('remotePlatform') or 'linux',
            'remotePath': project['remotePath'],
        }

    def _unique_remote_env_name(self, host: str) -> str:
        base = re.sub(r'[^A-Za-z0-9._-]+', '-', str(host or '').strip()).strip('._-')[:56] or 'remote'
        existing = {row['name'] for row in self._remote_environments.configured()}
        if base not in existing:
            return base
        for index in range(2, 1000):
            candidate = f"{base}-{index}"
            if candidate not in existing:
                return candidate
        return f"{base}-{uuid.uuid4().hex[:6]}"

    @Slot(str, str, result=bool)
    @Slot(str, str, bool, result=bool)
    def setRemoteWorkspace(self, environment, remote_path, fresh=False):
        env = next((row for row in self._remote_environments.configured() if row['name'] == environment), None)
        if not env:
            self.toast.emit('远程环境不存在，请先添加')
            return False
        try:
            normalized = self._normalize_remote_workspace_path(remote_path, env['platform'])
            mirror = self._remote_mirror_dir(env['name'], normalized)
            mirror.mkdir(parents=True, exist_ok=True)
        except (ValueError, OSError) as error:
            self.toast.emit(str(error))
            return False
        resolved = str(mirror)
        project = self._ensure_project(resolved, reopen=True)
        default_title = f"{env['host']}:{normalized}"
        if not project.get('remotePath') or project.get('name') == Path(resolved).name:
            project['name'] = default_title
        project.update(
            environment=env['name'],
            remotePath=normalized,
            remoteHost=env['host'],
            remotePlatform=env['platform'],
        )
        self.store.data['workspace'] = resolved
        self.store.data['activeProject'] = project['id']
        self._collapsed_projects.discard(project['id'])
        self.store.save()
        self._open_workspace_slot(project['path'], fresh=fresh)
        self.changed.emit()
        self._refresh_sidebar()
        return True

    def _start_remote_op(self, kind: str, fn) -> str:
        req_id = uuid.uuid4().hex
        def run():
            try:
                result = fn()
            except Exception as error:
                result = {'ok': False, 'error': str(error)}
            if not self._closing:
                self._remoteOpCompleted.emit(kind, req_id, result)
        threading.Thread(target=run, daemon=True, name=f'umeko-remote-{kind}').start()
        return req_id

    def _on_remote_op_completed(self, kind: str, req_id: str, result):
        if self._closing:
            return
        payload = dict(result) if isinstance(result, dict) else {'ok': False, 'error': str(result)}
        if kind == 'sshHosts':
            if payload.get('ok') and isinstance(payload.get('hosts'), list):
                self._ssh_config_hosts = payload['hosts']
                self.remoteHostsChanged.emit()
            return
        if kind == 'ensureHost':
            if payload.get('ok') and payload.get('_pendingAdd'):
                host = payload['host']
                platform = payload['platform']
                requested_name = payload.get('requestedName') or ''
                identity_file = str(payload.get('identityFile') or '').strip()
                key_installed = bool(payload.get('keyInstalled'))
                existing = next((row for row in self._remote_environments.configured() if row['host'] == host), None)
                try:
                    env_name = existing['name'] if existing else requested_name or self._unique_remote_env_name(host)
                    added = self._remote_environments.add(
                        env_name, host, existing['platform'] if existing else platform,
                        identity_file=identity_file, password=payload.pop('_password', None))
                    payload = {'ok': True, 'environment': added, 'keyInstalled': key_installed}
                except ValueError as error:
                    payload = {'ok': False, 'error': str(error)}
            self.remoteAddHostFinished.emit(req_id, payload)
            return
        if kind == 'browse':
            self.remoteBrowseFinished.emit(req_id, payload)
        elif kind == 'mkdir':
            self.remoteMkdirFinished.emit(req_id, payload)
        elif kind == 'home':
            self.remoteHomeFinished.emit(req_id, payload)
        elif kind == 'test':
            self.remoteTestFinished.emit(req_id, payload)

    @Slot()
    def refreshSshConfigHosts(self):
        self._start_remote_op('sshHosts', lambda: self._remote_service.call('sshHosts', {}, timeout=15.0))

    @Slot(str, result=str)
    @Slot(str, str, result=str)
    def ensureRemoteHost(self, host, platform=''):
        host = str(host or '').strip()
        platform = str(platform or '').strip().lower()
        existing = next((row for row in self._remote_environments.configured()
                         if row['name'] == host or row['host'] == host), None)
        if existing:
            req_id = uuid.uuid4().hex
            QTimer.singleShot(0, self, lambda: self.remoteAddHostFinished.emit(req_id, {'ok': True, 'environment': existing}))
            return req_id
        if platform in ('linux', 'windows'):
            req_id = uuid.uuid4().hex
            try:
                added = self._remote_environments.add(self._unique_remote_env_name(host), host, platform)
                result = {'ok': True, 'environment': added}
            except ValueError as error:
                result = {'ok': False, 'error': str(error)}
            QTimer.singleShot(0, self, lambda r=result: self.remoteAddHostFinished.emit(req_id, r))
            return req_id
        def probe():
            res = self._remote_service.call('detectPlatform', {'host': host, 'acceptNewHostKey': True}, timeout=30.0)
            if not res.get('ok'):
                return res
            return {'ok': True, '_pendingAdd': True, 'host': host, 'platform': res['platform'], 'identityFile': res.get('identityFile', '')}
        return self._start_remote_op('ensureHost', probe)

    @Slot(str, result=str)
    def sshAddressError(self, address):
        return ssh_address_error(address)

    def _add_remote_environment_impl(self, name, host, platform='', auth=None):
        name = str(name or '').strip()
        host = str(host or '').strip()
        platform = str(platform or '').strip().lower()
        if hasattr(auth, 'toVariant'):
            auth = auth.toVariant()
        auth_dict = None
        if isinstance(auth, dict) and auth.get('mode') in ('password', 'installKey', 'key'):
            auth_dict = {
                'mode': str(auth.get('mode')),
                'password': str(auth.get('password') or ''),
                'keyPath': str(auth.get('keyPath') or ''),
                'passphrase': str(auth.get('passphrase') or ''),
            }
        # The workspace picker appends the separate port field before submission.
        address = host.partition(':')[0]
        address_error = ssh_address_error(address).replace('%1', address)
        if address_error or not valid_ssh_target(host):
            req_id = uuid.uuid4().hex
            message = address_error or '请输入 1 到 65535 之间的整数端口号'
            QTimer.singleShot(0, self, lambda: self.remoteAddHostFinished.emit(req_id, {'ok': False, 'error': message}))
            return req_id
        if platform in ('linux', 'windows') and not auth_dict:
            req_id = uuid.uuid4().hex
            try:
                added = self._remote_environments.add(name or self._unique_remote_env_name(host), host, platform)
                result = {'ok': True, 'environment': added}
            except ValueError as error:
                result = {'ok': False, 'error': str(error)}
            QTimer.singleShot(0, self, lambda r=result: self.remoteAddHostFinished.emit(req_id, r))
            return req_id
        key_store_dir = str(self.store.directory / 'ssh-keys')
        def probe():
            params = {'host': host, 'acceptNewHostKey': True, 'keyStoreDir': key_store_dir}
            if auth_dict:
                params['auth'] = auth_dict
            res = self._remote_service.call('detectPlatform', params, timeout=45.0)
            if not res.get('ok'):
                return res
            resolved_platform = platform if platform in ('linux', 'windows') else res['platform']
            return {
                '_password': auth_dict['password'] if auth_dict and auth_dict['mode'] == 'password' else None,
                'ok': True,
                '_pendingAdd': True,
                'host': host,
                'requestedName': name,
                'platform': resolved_platform,
                'identityFile': res.get('identityFile', ''),
                'keyInstalled': bool(res.get('keyInstalled')),
            }
        return self._start_remote_op('ensureHost', probe)

    @Slot(str, str, str, result=str)
    def addRemoteEnvironment(self, name, host, platform=''):
        return self._add_remote_environment_impl(name, host, platform, auth=None)

    @Slot(str, str, str, 'QVariant', result=str)
    def addRemoteEnvironmentWithAuth(self, name, host, platform='', auth=None):
        return self._add_remote_environment_impl(name, host, platform, auth=auth)

    @Slot(str, result=str)
    def testRemoteEnvironment(self, name):
        env_name = str(name or '').strip()
        return self._start_remote_op('test', lambda: self._remote_service.call('test', {'name': env_name}, timeout=240.0))

    @Slot(str, str, str, QUrl, result=bool)
    def setRemoteLocalAccess(self, name, host, mode, folder):
        try:
            self._remote_environments.set_local_access(name, host, mode, folder.toLocalFile())
            return True
        except (OSError, ValueError) as error:
            self.toast.emit(str(error))
            return False

    @Slot(str, result=bool)
    def removeRemoteEnvironment(self, name):
        try:
            self._remote_service.close_environment(name)
            self._remote_environments.remove(name)
            return True
        except ValueError as error:
            self.toast.emit(str(error))
            return False

    @Slot(str, str, result=str)
    def browseRemoteDirectory(self, environment, remote_path=''):
        env_name = str(environment or '').strip()
        target = str(remote_path or '')
        return self._start_remote_op('browse', lambda: self._remote_service.call('browse', {'name': env_name, 'path': target}, timeout=120.0))

    @Slot(str, str, result=str)
    def createRemoteDirectory(self, environment, remote_path):
        env_name = str(environment or '').strip()
        target = str(remote_path or '')
        return self._start_remote_op('mkdir', lambda: self._remote_service.call('mkdir', {'name': env_name, 'path': target}, timeout=60.0))

    @Slot(str, result=str)
    def fetchRemoteHome(self, environment):
        env_name = str(environment or '').strip()
        return self._start_remote_op('home', lambda: self._remote_service.call('home', {'name': env_name}, timeout=120.0))

    @Slot(bool)
    def setDark(self, value):
        self.setTheme("dark" if value else "white")

    def _effective_dark(self, theme_id, custom=None, *, variant=None):
        if custom is None:
            custom = next((row for row in self.customThemes if row["id"] == theme_id), None)
        if custom:
            variants = custom.get("variants") if isinstance(custom.get("variants"), dict) else {}
            active_variant = self.store.data.get("themeVariant", "") if variant is None else variant
            if active_variant in ("light", "dark") and active_variant in variants:
                return active_variant == "dark"
            return custom["base"] == "dark"
        return theme_id == "dark"

    def _has_paired_variants(self, row):
        variants = row.get("variants") if (row and isinstance(row.get("variants"), dict)) else {}
        return bool(variants.get("light") and variants.get("dark"))

    @Slot(str)
    def setTheme(self, value):
        custom = next((row for row in self.customThemes if row["id"] == value), None)
        if value not in BASES and not custom:
            return
        previous_theme = self.store.data.get("theme", "white")
        # Reset variant when switching to a different theme so one skin's light/dark choice never leaks to another.
        if value == previous_theme and self._has_paired_variants(custom):
            variant = self.store.data.get("themeVariant", "")
            if variant not in ("light", "dark"):
                variant = ""
        else:
            variant = ""
        self.store.data.update(
            theme=value,
            themeVariant=variant,
            dark=self._effective_dark(value, custom, variant=variant),
        )
        self.store.save()
        self.changed.emit()
        self.themeMarketplace.sync_state()

    @Slot(str)
    def setThemeVariant(self, variant):
        if variant not in ("", "light", "dark"):
            return
        custom = next((row for row in self.customThemes if row["id"] == self.store.data.get("theme")), None)
        if variant and not self._has_paired_variants(custom):
            return
        self.store.data.update(
            themeVariant=variant,
            dark=self._effective_dark(self.store.data.get("theme", "white"), custom, variant=variant),
        )
        self.store.save()
        self.changed.emit()
        self.themeMarketplace.sync_state()

    @Property(QObject, constant=True)
    def themeMarketplace(self):
        if self._theme_marketplace is None:
            from .theme_catalog import ThemeMarketplace
            self._theme_marketplace = ThemeMarketplace(self)
        return self._theme_marketplace

    @Slot(str)
    def setFontFamily(self, name):
        self.store.data["fontFamily"] = "" if name == "系统默认" else name
        self.store.save()
        app = QGuiApplication.instance()
        family = self.store.data["fontFamily"]
        if isinstance(app, QGuiApplication):
            if family:
                font = app.font()
                font.setFamily(family)
            else:
                font = QFont("Microsoft YaHei UI", 10) if os.name == "nt" else QFontDatabase.systemFont(QFontDatabase.GeneralFont)
            app.setFont(font)
        self.changed.emit()

    @Slot(QUrl, result=bool)
    def loadInterfaceFont(self, url):
        from .interface_fonts import import_font
        try:
            names = import_font(self.store.directory, url)
        except (OSError, ValueError) as error:
            self.toast.emit(str(error) if isinstance(error, ValueError) else '无法读取或保存字体文件')
            return False
        self._imported_fonts = list(dict.fromkeys(names + self._imported_fonts))
        self.availableFontsChanged.emit()
        self.setFontFamily(names[0])
        return True

    @Property(str, constant=True)
    def systemFontFamily(self):
        if not isinstance(QGuiApplication.instance(), QGuiApplication):
            return ""
        return "Microsoft YaHei UI" if os.name == "nt" else QFontDatabase.systemFont(QFontDatabase.GeneralFont).family()

    @Property('QVariantList', notify=availableFontsChanged)
    def availableFonts(self):
        if not isinstance(QGuiApplication.instance(), QGuiApplication):
            return ["系统默认"]
        installed = sorted(QFontDatabase.families(), key=str.casefold)
        return list(dict.fromkeys(["系统默认", *self._imported_fonts, "sans-serif", "serif", *installed]))

    @Property('QVariantList', notify=changed)
    def customThemes(self):
        rows = []
        catalog = self.themeMarketplace if self.store.data.get('themes') else None
        for row in theme_library(self.store.data.get('themes')):
            item = dict(row, id='custom:' + row['id'])
            variants = row.get('variants') if isinstance(row.get('variants'), dict) else {}
            item['hasVariants'] = bool(variants.get('light') and variants.get('dark'))
            if catalog is not None:
                assets = catalog.catalog.theme_asset_info(row['id'])
                if assets['previewUrl']:
                    item['previewUrl'] = assets['previewUrl']
            rows.append(item)
        return rows

    @Property('QVariantMap', notify=changed)
    def themeStyle(self):
        selected = self.store.data.get('theme', 'white')
        if not isinstance(selected, str) or not selected.startswith('custom:'):
            return {}
        raw_id = selected[len('custom:'):]
        current = next((row for row in theme_library(self.store.data.get('themes')) if row['id'] == raw_id), None)
        if not current:
            return {}
        style = dict(current, id=selected)
        has_pair = self._has_paired_variants(style)
        style['hasVariants'] = has_pair
        preferred = self.store.data.get('themeVariant', '')
        if has_pair and preferred in ('light', 'dark'):
            style['activeVariant'] = preferred
        return style

    def _theme_config(self, item):
        rows = theme_library(self.store.data.get('themes'))
        if not any(row['id'] == item['id'] for row in rows) and len(rows) >= THEME_LIMIT:
            raise ValueError('最多保存 32 个自定义主题，请先删除不需要的主题')
        target_id = 'custom:' + item['id']
        # Only preserve themeVariant when updating the currently active theme and it still provides paired variants.
        if self.store.data.get('theme') == target_id and self._has_paired_variants(item):
            variant = self.store.data.get('themeVariant', '')
            if variant not in ('light', 'dark'):
                variant = ''
        else:
            variant = ''
        dark = (variant == 'dark') if variant else (item['base'] == 'dark')
        return {'themes': [row for row in rows if row['id'] != item['id']] + [item],
                'theme': target_id, 'themeVariant': variant, 'dark': dark}

    def import_theme_package(self, path, completed):
        staged = {'preview': None, 'theme_id': '', 'has_wallpaper': False, 'wallpaper_config': None}

        def finish(error):
            preview = staged.pop('preview', None)
            try:
                if error:
                    self.toast.emit('主题导入失败：' + error)
                else:
                    tid = staged.get('theme_id', '')
                    if tid:
                        wp_source = None
                        if staged.get('has_wallpaper'):
                            stored_wp = self.chatWallpaper._stored()
                            if stored_wp.get('asset'):
                                cand = self.chatWallpaper._directory / stored_wp['asset']
                                if cand.is_file():
                                    wp_source = cand
                        self.themeMarketplace.catalog.save_theme_assets(
                            tid,
                            preview_source=preview[1] if preview is not None else None,
                            wallpaper_source=wp_source,
                            wallpaper_config=staged.get('wallpaper_config') if wp_source is not None else None,
                            replace=True,
                        )
                        self.themeMarketplace.catalog.forget_installed(tid)
                    self.changed.emit()
                    self.themeMarketplace.sync_state()
                    self.toast.emit('主题和聊天背景已导入' if staged.get('has_wallpaper') else '主题包已导入并应用')
                completed(error)
            finally:
                if preview is not None:
                    preview[0].cleanup()

        def prepare(directory):
            unpacked = unpack_theme_package(path, directory)
            staged['preview'] = unpacked['preview']
            staged['theme_id'] = unpacked['theme']['id']
            staged['has_wallpaper'] = unpacked['wallpaper'] is not None
            staged['wallpaper_config'] = unpacked['wallpaper_config']
            return unpacked['wallpaper'], unpacked['wallpaper_config'], unpacked['theme']

        self.chatWallpaper.prepare_replacement(prepare, finish, self._theme_config)

    @Slot(str, result=bool)
    def importTheme(self, url):
        previous = dict(self.store.data)
        try:
            path = Path(QUrl(url).toLocalFile() or url)
            if path.suffix.lower() == '.zip':
                self.import_theme_package(path, lambda error: None)
                return True
            item = read_theme(path)
            self.store.data.update(self._theme_config(item))
            self.store.save()
        except (OSError, ValueError, RuntimeError) as error:
            self.store.data = previous
            self.toast.emit('主题导入失败：' + str(error))
            return False
        self.themeMarketplace.catalog.remove_theme_assets(item['id'])
        self.themeMarketplace.catalog.forget_installed(item['id'])
        self.changed.emit()
        self.themeMarketplace.sync_state()
        self.toast.emit('主题已导入并应用')
        return True

    @Slot(str, str, result=bool)
    def exportTheme(self, theme_id, destination_url):
        try:
            dest_text = QUrl(destination_url).toLocalFile() or str(destination_url or '').strip()
            if not dest_text:
                raise ValueError('请指定导出文件路径')
            dest = Path(dest_text).expanduser()
            raw_id = theme_id[len('custom:'):] if isinstance(theme_id, str) and theme_id.startswith('custom:') else str(theme_id or '')
            theme = next((row for row in theme_library(self.store.data.get('themes')) if row['id'] == raw_id), None)
            if theme is None:
                if raw_id in BASES:
                    theme = {
                        'format': 'umeko-theme', 'version': 1, 'id': raw_id + '-copy',
                        'name': raw_id, 'base': raw_id, 'colors': dict(BASE_PALETTES[raw_id]),
                    }
                else:
                    raise ValueError('未找到要导出的自定义主题')
            assets = self.themeMarketplace.catalog.theme_asset_info(theme['id'])
            export_theme_package(
                theme,
                dest,
                preview_path=assets['previewPath'],
                wallpaper_path=assets['wallpaperPath'],
                wallpaper_config=assets['wallpaperConfig'],
            )
        except (OSError, ValueError, RuntimeError) as error:
            self.toast.emit('主题导出失败：' + str(error))
            return False
        self.toast.emit('主题已导出：' + dest.name)
        return True

    @Slot(str)
    def removeTheme(self, theme_id):
        item = next((row for row in self.customThemes if row['id'] == theme_id), None)
        if not item:
            return
        previous = dict(self.store.data)
        raw_id = theme_id[len('custom:'):] if theme_id.startswith('custom:') else theme_id
        self.store.data['themes'] = [row for row in theme_library(self.store.data.get('themes')) if 'custom:' + row['id'] != theme_id]
        if self.store.data['theme'] == theme_id:
            self.store.data.update(theme=item['base'], themeVariant='', dark=item['base'] == 'dark')
        try:
            self.store.save()
        except (OSError, RuntimeError):
            self.store.data = previous
            return self.toast.emit('无法保存主题设置')
        self.themeMarketplace.catalog.remove_theme_assets(raw_id)
        self.themeMarketplace.catalog.forget_installed(raw_id)
        self.changed.emit()
        self.themeMarketplace.sync_state()

    @Slot()
    def copyThemePrompt(self):
        self.copy((self.root / 'app/theme-prompt.txt').read_text(encoding='utf-8'))

    @Property('QVariantMap', notify=changed)
    def modelGroup(self):
        return group_settings(self.store.data, internal_ready=getattr(self.adapter, "ready", True))

    @Property(bool, notify=changed)
    def modelGroupReady(self):
        return bool(self.store.data.get("modelGroup", {}).get("enabled") and any(
            model for _, _, model in configured_members(self.store.data, internal_ready=getattr(self.adapter, "ready", True))))

    @Property(bool, notify=modelSelectionChanged)
    def modelGroupSelected(self):
        if self._view.external_pi:
            return False
        return self._view.provider == GROUP_PROVIDER

    @Property("QVariantMap", notify=modelSelectionChanged)
    def modelSelection(self):
        """The composer's provider and model, as `config` exposes them.

        A model switch notifies only this view: re-reading `config` copies and
        normalizes every provider and model once per QML binding."""
        if self._view.external_pi:
            provider, model = self._view.pending_selection or (self._view.provider, self._view.model)
            return {"provider": provider, "model": model}
        provider, model = self.store.data["selectedProvider"], self.store.data["selectedModel"]
        if provider == "internal" and isinstance(self.adapter, UnconfiguredAdapter):
            provider = model = ""
        return {"provider": provider, "model": model}

    @Property("QVariantMap", notify=externalPiChanged)
    def externalPiStatus(self):
        return dict(self._external_pi_status)

    @Property(bool, notify=externalPiChanged)
    def externalPiReady(self):
        return bool(self.store.data.get("desktop", {}).get("externalPiEnabled")) and bool(self._external_pi_status.get("healthy"))

    @Property(bool, notify=chatChanged)
    def activeExternalPi(self):
        return bool(self._view.external_pi)

    @Property(str, notify=externalPiChanged)
    def activeExternalPiVersion(self):
        return self._view.external_version or self._external_pi_status.get("version", "")

    @Property("QVariantList", notify=externalPiChanged)
    def activeExternalPiModels(self):
        grouped = {}
        for item in self._view.external_models:
            provider = str(item.get("provider") or "external-pi")
            model_id = str(item.get("id") or "")
            if not model_id:
                continue
            bucket = grouped.setdefault(provider, {"id": provider, "name": provider, "models": []})
            bucket["models"].append({
                "alias": model_id,
                "upstream": str(item.get("name") or model_id),
                "contextWindow": int(item.get("contextWindow") or 0),
                "vision": "image" in (item.get("input") or []),
            })
        return list(grouped.values())

    @Slot()
    def refreshExternalPi(self):
        from .external_pi import detect_external_pi
        custom_path = self.store.data.get("desktop", {}).get("externalPiPath", "")
        self._external_pi_check_serial += 1
        serial = self._external_pi_check_serial
        self._external_pi_status = {**self._external_pi_status, "customPath": custom_path, "checking": True}
        self.externalPiChanged.emit()
        self._job(f"external-pi-check:{serial}", lambda: detect_external_pi(custom_path))

    @Slot()
    def openExternalPiLogin(self):
        from .external_pi import detect_external_pi, open_external_pi_login
        custom_path = self.store.data.get("desktop", {}).get("externalPiPath", "")
        status = self._external_pi_status
        if not status.get("installed") or status.get("customPath", "") != custom_path:
            status = detect_external_pi(custom_path)
            self._external_pi_status = {**status, "checking": False}
            self.externalPiChanged.emit()
        ok, message = open_external_pi_login(status.get("path", ""))
        self.toast.emit(message)
        if ok and self._view.external_pi and self._view.process:
            QTimer.singleShot(1500, self.refreshActiveExternalPiModels)

    @Slot()
    def refreshActiveExternalPiModels(self):
        record = self._view
        if not record.external_pi:
            return
        if record.process and record.ready:
            self._pool.write(record, {"type": "refresh_external_models"})
        elif not record.process and not record.busy:
            self._command_pi("warm", record=record)

    @Slot(result=bool)
    def newExternalPiSession(self):
        return self.newExternalPiSessionIn(self._view.workspace or self.store.data.get("workspace", ""))

    @Slot(str, result=bool)
    def newExternalPiSessionIn(self, workspace):
        return self.openWorkspaceConversation(workspace, 'external_pi', True)

    @Property("QVariantMap", notify=changed)
    def providerNames(self):
        """Provider display names by id, read without copying the configuration."""
        hide_internal = isinstance(self.adapter, UnconfiguredAdapter)
        return {provider["id"]: provider["name"] for provider in self.store.data["providers"]
                if not (hide_internal and provider["api"] == "internal")}

    def _remember_model_selection(self, provider, model):
        group = provider == GROUP_PROVIDER
        self.store.data["selectedModelGroup"] = group
        if not group:
            self.store.data.update(selectedProvider=provider, selectedModel=model)

    def _repair_model_group_selection(self, record):
        if record.provider != GROUP_PROVIDER or record.busy or self.modelGroupReady:
            return False
        record.provider, record.model = self.store.data["selectedProvider"], self.store.data["selectedModel"]
        record.context_usage = {}
        if record.process:
            record.stale = True
        if record is self._view:
            self.store.data["selectedModelGroup"] = False
        return True

    @Slot(result=bool)
    def selectModelGroup(self):
        if not self.modelGroupReady:
            return False
        self.selectModel(*GROUP_SELECTION)
        return self.modelGroupSelected

    @Slot(bool, str, result=bool)
    @Slot(bool, str, str, result=bool)
    def saveModelGroup(self, enabled, raw, routing=None):
        if any(record.provider == GROUP_PROVIDER
               and (record.busy or record.subagents_active)
               for record in self._pool.records.values()):
            self.toast.emit("请等待模型组任务结束后再修改")
            return False
        try:
            requested = json.loads(raw)
            if not isinstance(requested, list) or len(requested) > MAX_MEMBERS:
                return False
            settings = self.modelGroup
            routing = settings["routing"] if routing is None else routing
            if routing not in GROUP_ROUTING:
                return False
            allowed = {member_key(row): {"off", *row["levels"]} for row in settings["choices"]}
            allowed.update((member_key(row), {"off", *row["levels"]} if row["available"] else {row["effort"]})
                           for row in settings["members"])
            seen, members = set(), []
            for row in requested:
                if not isinstance(row, dict) or any(not isinstance(row.get(key), str) for key in ("provider", "model", "effort")):
                    return False
                key = member_key(row)
                if key in seen or row["effort"] not in allowed.get(key, ()):
                    return False
                seen.add(key)
                members.append({"provider": key[0], "model": key[1], "effort": row["effort"]})
        except (ValueError, KeyError, TypeError):
            return False
        previous = self.store.data["modelGroup"]
        updated = {"enabled": enabled, "members": members, "routing": routing}
        if previous == updated:
            return True
        descriptor = self.gateway.model_group_descriptor()
        self.store.data["modelGroup"] = updated
        try:
            self.store.save()
        except (OSError, RuntimeError):
            self.store.data["modelGroup"] = previous
            self.toast.emit("模型组保存失败")
            return False
        self.gateway.reset_model_group()
        if descriptor != self.gateway.model_group_descriptor():
            for record in self._pool.records.values():
                if record.provider == GROUP_PROVIDER or record.global_agent:
                    if record.process:
                        record.stale = True
                    record.context_usage = {}
        if self._repair_model_group_selection(self._view):
            if self._view.id:
                self._index_record(self._view)
                self.store.save_sessions(self._sessions)
            self._viewport_save.start()
        self.changed.emit()
        self.contextUsageChanged.emit()
        self.reasoningChanged.emit()
        return True

    @Slot(str, str)
    def selectModel(self, provider, model):
        record = self._view
        if record.external_pi:
            if record.busy:
                record.pending_selection = (provider, model) if (provider, model) != (record.provider, record.model) else None
            else:
                if (model, provider) != (record.model, record.provider):
                    record.context_usage = {}
                record.provider, record.model = provider, model
                record.pending_selection = None
                if record.process:
                    self._pool.write(record, {"type": "set_external_model", "provider": provider, "modelId": model})
                if record.id:
                    self._index_record(record)
                    self.store.save_sessions(self._sessions)
            self.externalPiChanged.emit()
            self.modelSelectionChanged.emit()
            self.chatChanged.emit()
            self.contextUsageChanged.emit()
            return
        group = provider == GROUP_PROVIDER
        changes_group = group != self.modelGroupSelected
        if changes_group and (record.busy or record.subagents_active):
            return self.toast.emit("请等待当前任务结束后切换模型")
        if group:
            if model != GROUP_MODEL or not self.modelGroupReady:
                return
        else:
            self.gateway.resolve(model, provider)
        self._remember_model_selection(provider, model)
        if record.busy:
            record.pending_selection = (provider, model) if (provider, model) != (record.provider, record.model) else None
            record.pending_reasoning_effort = None
        else:
            if (model, provider) != (record.model, record.provider):
                record.context_usage = {}
            model_changed = (model, provider) != (record.model, record.provider)
            record.model, record.provider = model, provider
            record.pending_selection = None
            if model_changed:
                database = getattr(self, '_database', None)
                if database is not None:
                    database.reset(record)
            if changes_group and record.process:
                record.stale = True
            if changes_group and record.id:
                self._index_record(record)
                self.store.save_sessions(self._sessions)
            self._reconcile_reasoning(record)
        # The last choice is kept in memory at once and written with the
        # viewport debounce; quitting the app (tray quit included) saves it.
        self._viewport_save.start()
        self.reasoningDetectionChanged.emit()
        self.modelSelectionChanged.emit()
        self.chatChanged.emit()
        self.contextUsageChanged.emit()

    @Property(bool, notify=chatChanged)
    def modelSelectionPending(self):
        return self._view.busy and self._view.pending_selection is not None

    def _apply_pending_selection(self, record):
        """Commit this session's next choice at the completed request boundary."""
        if record.pending_selection is None and record.pending_reasoning_effort is None:
            return
        if record.pending_selection is not None:
            model_changed = record.pending_selection != (record.provider, record.model)
            record.provider, record.model = record.pending_selection
            record.pending_selection = None
            record.context_usage = {}
            if model_changed:
                database = getattr(self, '_database', None)
                if database is not None:
                    database.reset(record)
        if record.pending_reasoning_effort is not None:
            record.reasoning_effort, record.pending_reasoning_effort = record.pending_reasoning_effort, None
            if record.id:
                self.store.data["sessionMeta"].setdefault(record.id, {})["reasoningEffort"] = record.reasoning_effort
            if record is self._view:
                self.reasoningChanged.emit()
        self._reconcile_reasoning(record)
        if record.id:
            self._index_record(record)
            self.store.save_sessions(self._sessions)
        if record is self._view:
            self._remember_model_selection(record.provider, record.model)
            self.reasoningDetectionChanged.emit()
            self.modelSelectionChanged.emit()
            self.contextUsageChanged.emit()
        # As with a switch while idle, the committed choice is written with
        # the viewport debounce instead of a synchronous save on the UI thread.
        self._viewport_save.start()

    def _validate_model_mappings(self, rows, previous_models, taken, *, plugin=False):
        """Share the mapping editor's alias rules with the provider editor."""
        if not isinstance(rows, list):
            raise ValueError("模型映射必须是数组")
        by_upstream = {model["upstream"]: model for model in previous_models}
        by_alias = {model["alias"]: model for model in previous_models}
        models = []
        for row in rows:
            upstream = row["upstream"].strip()
            requested_alias = row.get("alias", "").strip()
            previous = by_alias.get(requested_alias) or by_upstream.get(upstream)
            alias = requested_alias or (previous or {}).get("alias", upstream)
            if not upstream or not alias or alias in taken or any(c.isspace() for c in alias):
                raise ValueError("模型 ID 不能为空；别名不能重复或包含空白")
            taken.add(alias)
            settings = self._provider_plugins.modelSettings(row, previous) if plugin else normalize_model(row, previous or {})
            models.append({"upstream": upstream, "alias": alias, **settings})
        return models

    @Slot(str, str, str, str, str, str, result=bool)
    def saveProvider(self, provider_id, name, api, base_url, key, model_names):
        try:
            if provider_id and self._models_busy(provider_id):
                raise ValueError("该供应商仍有会话运行，结束后可修改连接")
            base_url = validate_base_url(base_url)
            rows = json.loads(model_names) if model_names.strip().startswith("[") else [{"upstream": m.strip(), "alias": ""} for m in re.split(r"[,，\n]", model_names) if m.strip()]
            names = [r["upstream"].strip() for r in rows]
            if not name.strip() or not names or api not in ("openai", "anthropic"):
                raise ValueError("请完整填写名称、协议和至少一个模型名")
            existing = self.gateway.provider(provider_id) if provider_id else None
            if existing and existing["api"] not in ("openai", "anthropic"):
                raise ValueError("请在对应供应商卡片中配置")
            kept_key = key.strip() if key else (existing or {}).get("key", "")
            if not kept_key:
                raise ValueError("请输入 API Key")
            if not isinstance(kept_key, StoredSecret) and (issue := key_issue(kept_key)):
                raise ValueError(issue)
            provider_id = provider_id or uuid.uuid4().hex[:12]
            taken = {m["alias"] for p in self.store.data["providers"] if p["id"] != provider_id for m in p["models"]}
            models = self._validate_model_mappings(rows, (existing or {}).get("models", []), taken)
            provider = {**(existing or {}), "id": provider_id, "name": name.strip(), "api": api, "baseUrl": base_url, "key": kept_key, "models": models,
                        "proxy": (existing or {}).get('proxy', {'mode':'system', 'url':''})}
            if existing and ReasoningDiscovery.connection(existing) != ReasoningDiscovery.connection(provider):
                for model in models:
                    forget_limits(model)
                    if model['reasoningLevelsAuto']:
                        model.pop('reasoningLevels', None)
                        model['reasoningDetection'] = {'state': 'unknown'}
                    if model['reasoningFormatAuto']:
                        model.update(reasoningFormat='openai', reasoningFormatDetection={'state': 'unknown'})
            self.store.data["providers"] = [provider if p["id"] == provider_id else p for p in self.store.data["providers"]]
            if not existing:
                self.store.data["providers"].append(provider)
            if self.store.data["selectedProvider"] == provider_id:
                current = self.store.data["selectedModel"]
                self.store.data["selectedModel"] = current if current in [m["alias"] for m in models] else models[0]["alias"]
            self._provider_plugins.repair_selection(provider_id)
            self.store.save()
            self.gateway.compatibility.clear_provider(provider_id)
            self._restart_pi()
            self.changed.emit()
            self.toast.emit("供应商配置已保存")
            QTimer.singleShot(0, lambda: self._reasoning_discovery.refresh(provider_id, force=False, context=True))
            return True
        except (ValueError, KeyError, TypeError) as exc:
            self.toast.emit(str(exc))
            return False

    @Slot(str)
    def refreshProviderModels(self, provider_id):
        provider = self.gateway.provider(provider_id)
        if not provider or provider["api"] not in ("openai", "anthropic"):
            return self.toast.emit("请在账号页刷新插件模型 / Refresh plugin models on the account page")
        self.toast.emit("正在获取供应商模型信息 / Fetching provider model information")
        self.gateway.compatibility.clear_provider(provider_id)
        self._reasoning_discovery.refresh(provider_id)

    @Slot(str)
    def removeProvider(self, provider_id):
        provider = self.gateway.provider(provider_id)
        if provider and provider['api'] in MULTIMODAL_APIS:
            return self.removeMultimodalProvider(provider_id)
        if provider and provider["api"] == "plugin":
            return self._provider_plugins.remove(provider_id)
        if self._models_busy(provider_id):
            return self.toast.emit("该供应商仍有会话运行，结束后可移除")
        self.store.data["providers"] = [p for p in self.store.data["providers"] if p["id"] != provider_id]
        self._provider_plugins.repair_selection()
        self.store.save()
        contexts = getattr(self.gateway, 'generation_contexts', None)
        if contexts is not None:
            contexts.revoke_provider(provider_id)
        self._restart_pi()
        self.changed.emit()

    def setModelApplyPatch(self, provider_id, alias, enabled):
        provider = self.gateway.provider(provider_id)
        model = next((row for row in (provider or {}).get('models', []) if row['alias'] == alias), None)
        if model is None or provider['api'] in MULTIMODAL_APIS:
            raise ValueError('找不到指定的聊天模型')
        if type(enabled) is not bool:
            raise ValueError('applyPatch 必须为 true 或 false')
        if model.get('applyPatch') is not enabled:
            model['applyPatch'] = enabled
            self.store.save()
            self._restart_pi()
            self.changed.emit()
        return {'provider': provider_id, 'model': alias, 'enabled': enabled}

    @Slot(str, result=bool)
    def saveMappings(self, raw, provider_ids=None):
        try:
            if (any(self._models_busy(identifier) for identifier in provider_ids)
                    if provider_ids is not None else self._models_busy()):
                raise ValueError("会话正在使用模型映射，结束后可修改")
            rows = json.loads(raw)
            providers = self.store.data["providers"]
            targets = [p for p in providers if provider_ids is None or p["id"] in provider_ids]
            if not targets:
                return False
            seen = set()
            if provider_ids is not None:
                seen.update(m["alias"] for p in providers if p["id"] not in provider_ids for m in p["models"])
            updated = {}
            for p in targets:
                if p["api"] == "internal" and isinstance(self.adapter, UnconfiguredAdapter):
                    continue
                if p["api"] == "plugin":
                    self._provider_plugins._idle(p["id"])
                models = self._validate_model_mappings([row for row in rows if row["provider"] == p["id"]],
                    p["models"], seen, plugin=p["api"] == "plugin")
                if not models and p["models"]:
                    raise ValueError("已有模型的供应商至少需要一个模型映射")
                if p["api"] == "plugin" and {m["upstream"] for m in models} != {m["upstream"] for m in p["models"]}:
                    raise ValueError("插件的模型 ID 请在账号页通过刷新获取")
                if models != p["models"]:
                    updated[p["id"]] = {**p, "models": models}
            self.store.data["providers"] = [updated.get(p["id"], p) for p in providers]
            self._provider_plugins.repair_selection()
            self.store.save()
            for identifier in updated:
                self.gateway.compatibility.clear_provider(identifier)
            self._restart_pi()
            self.changed.emit()
            self.toast.emit("模型映射已保存")
            for provider in updated.values():
                if not is_embedding_plugin(provider):
                    self._reasoning_discovery.refresh(provider['id'], force=False, context=True)
            return True
        except (ValueError, KeyError, TypeError, StopIteration) as exc:
            self.toast.emit(str(exc))
            return False

    @Slot(str, result=bool)
    def saveMappingDrafts(self, raw):
        try:
            drafts = json.loads(raw)
            if not isinstance(drafts, dict) or not drafts or not all(isinstance(rows, list) for rows in drafts.values()):
                return False
            rows = [{**row, "provider": identifier} for identifier, models in drafts.items() for row in models]
            return self.saveMappings(json.dumps(rows), set(drafts))
        except (ValueError, TypeError):
            return False

    def _new_proxy_listener(self, settings):
        return LocalServer(self.gateway, settings["port"], host="0.0.0.0" if settings["lan"] else "127.0.0.1",
                           protocols={"openai": settings["openai"], "anthropic": settings["anthropic"]},
                           authenticator=self._proxy_keys.authorized)

    def _replace_proxy_listener(self, settings):
        old = self.public_server
        if old is None:
            return
        host = "0.0.0.0" if settings["lan"] else "127.0.0.1"
        if old.host == host and old.port == settings["port"]:
            old.protocols = {"openai": settings["openai"], "anthropic": settings["anthropic"]}
            return
        if old.port != settings["port"]:
            new = self._new_proxy_listener(settings)
            old.close()
            self.public_server = new
            return
        # Switching a wildcard/loopback listener on the same port requires closing
        # the old socket first. Restore its exact binding if the replacement fails.
        restore = {"port": old.port, "lan": old.host == "0.0.0.0", **old.protocols}
        old.close()
        self.public_server = None
        try:
            self.public_server = self._new_proxy_listener(settings)
        except OSError:
            try:
                self.public_server = self._new_proxy_listener(restore)
            except OSError:
                pass
            raise

    @Slot(int, bool, bool, result=bool)
    @Slot(int, bool, bool, bool, result=bool)
    def saveServer(self, port, openai, anthropic, lan=False):
        if not 1024 <= port <= 65535 or not (openai or anthropic):
            self.toast.emit("端口范围为 1024–65535，至少启用一种协议")
            return False
        old = self.store.data["server"]
        new = {**old, "port": port, "openai": openai, "anthropic": anthropic, "lan": lan}
        try:
            self.store.data["server"] = new
            self.store.save()
        except (OSError, RuntimeError) as exc:
            self.store.data["server"] = old
            self.toast.emit("代理设置保存失败：" + str(exc))
            return False
        try:
            self._replace_proxy_listener(new)
        except OSError:
            self.store.data["server"] = old
            try:
                self.store.save()
            except (OSError, RuntimeError):
                self.toast.emit("监听失败且设置无法恢复保存，请检查本机凭据存储")
            self.changed.emit()
            self.toast.emit("监听失败，请检查端口或网络权限；原服务已恢复" if self.public_server else "监听失败，请检查端口或网络权限后重新启动")
            return False
        self.changed.emit()
        self.toast.emit("API 代理服务设置已保存")
        return True

    @Slot()
    def toggleServer(self):
        try:
            if self.public_server:
                self.public_server.close()
                self.public_server = None
            else:
                server = self.store.data["server"]
                if not any(row["enabled"] for row in server["keys"]):
                    return self.toast.emit("请先创建并启用至少一个 API Key")
                self.public_server = self._new_proxy_listener(server)
            self.changed.emit()
        except OSError:
            self.toast.emit("无法启动代理，请检查端口占用和网络权限")

    @Slot()
    def newSession(self):
        self._clear_current()

    @Slot(str)
    def openSession(self, session_id):
        if self._defer_composer_navigation(lambda: self.openSession(session_id)):
            return
        pending_trace = getattr(self, '_active_open_trace', None)
        self._active_open_trace = None
        if session_id in self._session_files.pending or session_id in self._session_files.deleted:
            return
        session = next((s for s in self._sessions if s["id"] == session_id), None)
        if not session:
            return
        trace = pending_trace if (pending_trace is not None and pending_trace.session_id == sanitize_token(session_id)) else None
        created_trace = False
        if trace is None:
            size_bytes = 0
            file_path = session.get("file")
            if file_path:
                try:
                    size_bytes = Path(file_path).stat().st_size
                except OSError:
                    size_bytes = 0
            trace = SessionOpenTrace.begin(session_id, size_bytes=size_bytes)
            created_trace = trace is not None
        record = self._pool.find(session_id)
        if is_history_only(session) and (record is None or not record.loaded):
            self._session_preview.open_direct(session_id, _trace=trace)
            return
        stale = record and not current_body(record)
        if (record and (not record.loaded or stale)) or (record is None and session.get('file') and
                (session.get('cowork') or self.transcripts.needs_async_open(session['file']))):
            self._session_preview.open_direct(session_id, _trace=trace)
            return
        if record is None:
            t_sync = time.monotonic() if trace is not None else 0.0
            record = self._saved_pi_record(session)
            if trace is not None:
                trace.parse_ms += (time.monotonic() - t_sync) * 1000.0
                trace.mode = 'sync_tiny' if session.get('file') else 'in_memory'
        elif created_trace and trace is not None:
            trace.mode = 'hot_cache'
        if trace is not None:
            self._active_open_trace = trace
        self._activate(record)

    @staticmethod
    def _apply_session_settings(record, metadata, *, fresh=True):
        record.extension_modes = clean_extension_modes(metadata.get("extensionModes"))
        record.skill_modes = clean_skill_modes(metadata.get("skillModes"))
        record.blocked_tools = clean_blocked_tools(metadata.get("blockedTools"))
        record.pi_capabilities = copy.deepcopy(metadata.get("piCapabilities") or {})
        if fresh:
            record.reasoning_effort = metadata.get("reasoningEffort", record.reasoning_effort)

    def _apply_saved_session_meta(self, record, session, *, fresh=True):
        session_id = session["id"]
        metadata = self.store.data["sessionMeta"].get(session_id, {})
        record.cowork = session.get("cowork", "")
        if "workbench" in metadata:
            record.workbench = self._workbenches.restore(metadata)
        record.workbench_starter = metadata.get("workbenchStarter", "")
        record.external_pi = (
            session.get("runtime") == "external-pi"
            or metadata.get("runtime") == "external-pi"
        )
        record.history_only = is_history_only(session)
        record.id, record.file, record.title = session_id, session.get("file", ""), session["title"]
        self._apply_session_settings(record, metadata, fresh=fresh)
        if type(metadata.get("databaseEnabled")) is bool:
            record.database_enabled = metadata["databaseEnabled"]
        if isinstance(metadata.get("dataQaId"), str):
            record.data_qa_id = metadata["dataQaId"]
        record.history = copy.deepcopy(session.get("history", []))
        record.model = session.get("model") or record.model
        record.provider = session.get("provider") or record.provider

    def _saved_pi_record(self, session, *, read_transcript=True):
        record = self._new_view(session.get("workspace", ""))
        self._apply_saved_session_meta(record, session, fresh=True)
        record.messages = copy.deepcopy(session.get("messages", []))
        if record.file and read_transcript:
            try:
                stat = Path(record.file).stat()
                raw, record.tree = preview(record.file, live_subagents=None)
            except OSError:
                self.toast.emit("原生会话文件暂时无法读取")
            else:
                record.messages = self._resolve_children(record, raw, lambda row, counts: subagent_status(row, (), counts))
                record.sync_preview = SyncPreview.capture(record, stat)
        elif record.file and not read_transcript:
            record.loaded = False
        return record

    def _resolve_children(self, record, rows, resolve):
        """Resolve unfinished children without reading their transcripts on this thread.

        Missing counts are read on a worker thread and then applied to the
        record's rows as they are at that time.
        """
        messages, files = resolve_cached(rows, resolve)
        if not files or self._closing:
            return messages
        if getattr(self, '_child_counts', None) is None:
            from .child_counts import ChildCounts
            self._child_counts = ChildCounts(self, self._children_counted)
        self._child_counts.read(files, record)
        return messages

    def _children_counted(self, record, counts):
        if self._closing:
            return
        # Tool and message events change rows in place and a state event
        # replaces the list, so the counts go to the rows as they are now.
        live = {identifier for identifier, row in record.subagents.items()
                if row.get("status") in ("queued", "running")} if record.process else set()
        first = None
        for index, row in enumerate(record.messages):
            value = apply_child_counts(row, counts, live)
            if value is not row:
                record.messages[index] = value
                first = index if first is None else first
        for child in record.subagents.values():
            updated = counted_child(child, counts, live)
            if updated is not None:
                self._subagents.merge(record, updated)
        if first is None:
            return
        record.projection_dirty_from = first if record.projection_dirty_from is None else min(first, record.projection_dirty_from)
        if record is self._view:
            self.chatChanged.emit()

    @Slot(str)
    def deleteSession(self, session_id):
        self._session_files.deleteSession(session_id)

    @Slot()
    def forkSession(self):
        if self._view.id:
            self.forkSessionById(self._view.id)

    @Slot()
    def compactSession(self):
        self._request_compaction()

    @Slot(str)
    def navigateSession(self, entry_id):
        if not self._view.busy:
            self._command_pi("navigate", entryId=entry_id)

    def _save_session(self):
        # UI index only. Native Pi JSONL stores active transcripts and trees.
        self.store.save_sessions(self._sessions)

    def _schedule_transcript_warmup(self):
        if self._transcript_warmup is not None:
            return
        from . import transcript_warmup
        self._transcript_warmup = 'scheduled'
        QTimer.singleShot(transcript_warmup.WARM_DELAY_MS, self._start_transcript_warmup)

    def _start_transcript_warmup(self):
        from . import transcript_warmup
        if self._closing:
            return
        files = transcript_warmup.recent_transcripts(self._sessions)
        self._transcript_warmup = transcript_warmup.start(
            self.transcripts, files, cancelled=lambda: self._closing,
            paused=lambda: self._session_preview.foreground_busy or self._session_preview.reading or self._session_preview.wheel_scrolling)

    def loadNativeIndex(self):
        self._session_files.load_native_index()

    def _send_composer(self, text, **options):
        from PySide6.QtCore import QThreadPool
        from .chat_state import DraftSubmission
        from .draft_attachments import prepare_attachments_for_send

        record = self._view
        if self._selection_attachment and self._selection_attachment[0] is record:
            self.toast.emit("正在准备附件，请稍后再试")
            return False
        from .remote_attachments import fingerprints_ready
        if not fingerprints_ready(self, record.attachments, current=lambda: self._view.attachments,
                                  scope=lambda: self._draft_scope(self._view)) or self._view is not record:
            return False
        if getattr(self, "_composing", None) or getattr(record, '_image_submission', None):
            return False
        items = [dict(item) for item in record.attachments]
        if not any(item.get('kind') == 'image' and item.get('localFile') and not item.get('data')
                   for item in items) or self._remote_project_for_workspace(record.workspace):
            return self._send(text, **options)
        revision = self._save_draft(record)
        self._draft_cache.flush()
        request = DraftSubmission(self._draft_scope(record), revision, uuid.uuid4().hex,
                                  tuple(item['id'] for item in items))
        record._image_submission = request
        context = (record, request, self._composer_generation, text, options)

        def prepare():
            _, pixels, error = prepare_attachments_for_send(items)
            if not error:
                images = iter(pixels)
                for item in items:
                    if item['kind'] == 'image' and (item.get('localFile') or item.get('data')):
                        image = next(images)
                        item.update(data=image['data'], mime=image['mimeType'])
            if not self._closing:
                self._draftImagesReady.emit(context, items, error)

        QThreadPool.globalInstance().start(prepare)
        return True

    def _finish_image_submission(self, context, items, error):
        record, request, generation, text, options = context
        if record._image_submission != request:
            return
        record._image_submission = None
        if (record is not self._view or self._closing or record.draft_deleted or self._composing
                or self._composer_generation != generation or self._draft_scope(record) != request.scope
                or self._draft_cache.get(request.scope).get('revision') != request.revision
                or tuple(item['id'] for item in record.attachments) != request.attachment_ids):
            return
        if error:
            self.toast.emit(error)
            return
        self._send(text, _attachments=items, **options)

    @Slot(str, result=bool)
    def send(self, text):
        delivery = self.runningInputDelivery
        if delivery == "sendNow":
            return self._send_composer(text, steering=True)
        if delivery == "afterTools":
            return self._send_composer(text, native_steer=True)
        return self._send_composer(text)

    @Slot(str, result=bool)
    def steer(self, text):
        if not text.strip() and not self._view.attachments:
            if self._view.phase == "running" and self._view.queue:
                self._write_pi({"type": "promote-queue"})
                return True
            pending = getattr(self._view, "pending_prompts", None)
            if pending:
                self.steerQueued(pending[0]["id"])
                return True
            return False
        return self._send_composer(text, steering=True)

    @Slot(str)
    def editQueued(self, item_id):
        pending = getattr(self._view, "pending_prompts", None)
        if pending:
            index = next((i for i, row in enumerate(pending) if row.get("id") == item_id), None)
            if index is not None:
                entry = pending.pop(index)
                self._sync_legacy_prompt_after_stop(self._view)
                record = self._view
                empty = not record.draft and not record.attachments
                self._restore_pending_prompts(record, [entry])
                draft_cache = getattr(self, "_draft_cache", None)
                if empty and record.draft == entry.get("text") and draft_cache is not None:
                    from .chat_state import DraftSubmission
                    scope = self._draft_scope(record)
                    record._queued_edit = DraftSubmission(
                        scope, draft_cache.get(scope).get("revision"), item_id, text=record.draft)
                self.chatChanged.emit()
                return
        if any(row.get("id") == item_id for row in self._view.queue):
            self._write_pi({"type": "edit-queue", "id": item_id})

    @Slot(str)
    def steerQueued(self, item_id):
        pending = getattr(self._view, "pending_prompts", None)
        if pending:
            index = next((i for i, row in enumerate(pending) if row.get("id") == item_id), None)
            if index is not None:
                entry = pending.pop(index)
                entry["steering"] = True
                entry["mode"] = "steering"
                pending.insert(0, entry)
                self._sync_legacy_prompt_after_stop(self._view)
                if self._view.phase == "running" and self._view.ready and not getattr(self._view, "stop_token", ""):
                    self._flush_pending_prompts(self._view)
                else:
                    self.chatChanged.emit()
                return
        if any(row.get("id") == item_id for row in self._view.queue):
            self._write_pi({"type": "steer-queued", "id": item_id})

    @Slot(str)
    def removeQueued(self, item_id):
        pending = getattr(self._view, "pending_prompts", None)
        if pending:
            index = next((i for i, row in enumerate(pending) if row.get("id") == item_id), None)
            if index is not None:
                pending.pop(index)
                self._sync_legacy_prompt_after_stop(self._view)
                self.chatChanged.emit()
                return
        if any(row.get("id") == item_id for row in self._view.queue):
            self._write_pi({"type": "delete-queue", "id": item_id})

    @Slot()
    def stop(self):
        self._stop()

    @Slot(result=bool)
    def continueInStages(self):
        record = self._view
        if record.history_only or record.busy or (record.approval and not record.approval.get("subagent")) or self._kernel_busy:
            return False
        if not record.messages and not record.file:
            return False
        return self._command_pi("staged-continue", record=record)

    def _repair_source(self, view_key, row):
        from .context_diagnosis import failure_evidence
        source = self._view
        if (source.key != view_key or not source.id or source.id.startswith('pending-')
                or source.external_pi or source.agent_task_read_only or self._cowork.active
                or not self._umeko_control.session_requests.ordinary(source)):
            return '', None
        return failure_evidence(self._chat_model.message(row))

    @Slot(str, int, result=str)
    def repairFailureKey(self, view_key, row):
        return self._repair_source(view_key, row)[0]

    @Slot(str, int, str, result=bool)
    def attemptRepair(self, view_key, row, expected):
        key, info = self._repair_source(view_key, row)
        if not key or expected != key:
            self.toast.emit('会话或报错已变化，请重新选择。')
            return False
        if getattr(self, '_pending_repair', None):
            return False
        source = self._view
        if source.busy or source.approval or source.async_compaction_running or self._kernel_busy:
            self.toast.emit('请等待当前任务结束后再尝试修复。')
            return False
        request = (view_key, row, expected)
        identifier = info.get('诊断记录 ID')
        if identifier:
            from .context_diagnosis import report_evidence
            self._pending_repair = request
            diagnostics = self.gateway.diagnostics
            self._job('repair-evidence', lambda: report_evidence(diagnostics.read(identifier)))
            return True
        return self._start_repair(request, {})

    def _start_repair(self, request, report):
        from .context_diagnosis import repair_prompt
        view_key, row, expected = request
        key, info = self._repair_source(view_key, row)
        source = self._view
        if (not key or key != expected or source.busy or source.approval
                or source.async_compaction_running or self._kernel_busy):
            self.toast.emit('会话或报错已变化，请重新选择。')
            return False
        secrets = [cached_provider_key(p) for p in self.store.data['providers']]
        prompt = repair_prompt(source, info, report, secrets)
        # Use normal new-chat defaults, including the selected model and tool profile.
        target = self._new_view(source.workspace)
        self._activate(target)
        if self._send(prompt, use_composer=False):
            return True
        self._activate(source)
        self.toast.emit(self._last_send_error or '无法启动修复会话，请稍后重试。')
        return False

    def _job(self, name, fn):
        self.jobStarted.emit(name)
        def run():
            try:
                result = {"ok": True, "value": fn()}
            except Exception as exc:
                result = {"ok": False, "value": str(exc)[:1200 if name.startswith('model-windows:') else 250]}
            if name.startswith('local-capabilities:'):
                self._local_capabilities.deliver_job_result(name, result)
            else:
                self.jobDone.emit(name, result)
        threading.Thread(target=run, daemon=True).start()

    def _on_job_done(self, name, result):
        if self._closing:
            return
        if name == 'computer-use-permissions':
            self._checking_cua_permissions = False
            self.computerUsePermissionsChecked.emit(result['value'] if result['ok'] else {})
            return
        if name == 'repair-evidence':
            request, self._pending_repair = self._pending_repair, None
            self._start_repair(request, result['value'] if result['ok'] else {})
            return
        if name.startswith('common-catalog:'):
            return self._finish_catalog(name.split(':', 1)[1], result)
        if name.startswith('common-preview:'):
            preview = result['value'] if result['ok'] else {'error': '获取模型列表失败，请检查网络和供应商设置。'}
            self.commonCatalogPreviewReady.emit(name, preview)
            return
        if name == 'import-completion-sound':
            return self._finish_completion_sound_import(result)
        if name.startswith(('composer-history:', 'composer-suggestion:', 'local-capabilities:', 'briefing-video:', 'irodori-tts:')):
            return
        if name.startswith('desktop-git-bash-check:'):
            result_map = result['value'] if result['ok'] else {'status': 'unusable'}
            self.gitBashChecked.emit(int(name.rsplit(':', 1)[1]), result_map)
            return
        if name.startswith('external-pi-check:'):
            serial = int(name.rsplit(':', 1)[1])
            if serial == self._external_pi_check_serial:
                if result['ok'] and isinstance(result['value'], dict):
                    self._external_pi_status = {**result['value'], 'checking': False}
                else:
                    self._external_pi_status = {**self._external_pi_status, 'installed': False, 'healthy': False, 'error': str(result.get('value', '')), 'checking': False}
                self.externalPiChanged.emit()
            return
        if name.startswith('group-chat:'):
            # GroupChat delivers its own results without changing desktop settings.
            return
        if name == 'session-files':
            self._session_files.complete(result)
            return
        if name == 'session-run-times':
            self._session_run_time_running = False
            if result.get('ok') and isinstance(result.get('value'), dict):
                run_times = getattr(self, '_session_run_times', None)
                if isinstance(run_times, dict):
                    session_files = getattr(self, '_session_files', None)
                    deleted = getattr(session_files, 'deleted', ()) if session_files is not None else ()
                    pending = getattr(session_files, 'pending', ()) if session_files is not None else ()
                    changed = False
                    for sid, entry in result['value'].items():
                        if sid in deleted or sid in pending:
                            continue
                        if run_times.get(sid) != entry:
                            run_times[sid] = entry
                            changed = True
                    if changed:
                        self._refresh_sidebar()
            queue = getattr(self, '_session_run_time_queue', None)
            timer = getattr(self, '_run_time_backfill_timer', None)
            if queue and timer is not None and not timer.isActive():
                timer.start()
            return
        if name.startswith("task-details:"):
            self._desktop_plugins.hostServices.task_result(name.split(":", 1)[1], result)
            return
        if name == 'attach-chat-selection':
            return self._selection_attachment_ready(result)
        if name == 'discard-selection-attachment':
            return
        if name.startswith('attach-side-selection:'):
            epoch = int(name.split(':', 1)[1])
            current = epoch == self._selection_epoch and bool(self._side_selection_jobs)
            if current:
                self._side_selection_jobs.popleft()
            if result['ok']:
                item = result['value']
                if item and not (current and self._side_chat.stage_selection(item)):
                    from .remote_attachments import service as remote_attachments
                    self._job('discard-selection-attachment', lambda: remote_attachments(self).discard(item))
            elif current and self._side_chat.available(self._view):
                self.toast.emit('无法附加所选内容：' + result['value'])
            if epoch == self._selection_epoch and self._side_selection_jobs:
                self._job(name, self._side_selection_jobs[0])
            return
        if name.startswith('copy-chat:'):
            if int(name.split(':', 1)[1]) != self._copy_request:
                return
            if result['ok']:
                self.copy(result['value'])
            else:
                self.toast.emit('暂时无法复制所选内容，请重新选择后再试')
            return
        if name.startswith('transcript:'):
            key = name.split(':', 1)[1]
            record = self._pool.records.get(key)
            if not record:
                return
            record.index_running = False
            if result['ok'] and result['value']['request'] == record.index_request and result['value']['file'] == record.file:
                value = result['value']
                snapshot, captured = value['snapshot'], value['captured']
                self._chat_model.viewportAboutToChange.emit() if record is self._view else None
                record.transcript = snapshot
                if (not record.follow_tail and value.get('anchor_row', -1) >= 0
                        and value['anchor'] == record.scroll_entry):
                    row = value['anchor_row'] + record.scroll_segment
                    if row < snapshot.count:
                        record.scroll_index = row
                        record.scroll_body = _indexed_viewport_body(snapshot, row)
                        record.located_entry = (value['anchor'], value['anchor_row'])
                record.messages = [message for message in record.messages if id(message) not in captured]
                record.history, record.tree, record.loaded = [], [], True
                record.tail_characters = sum(len(message.get('text', '')) + len(message.get('thinking', '')) for message in record.messages)
                record.body_dirty = True
                if record is self._view:
                    self.chatChanged.emit()
                    self._chat_model.viewportChanged.emit()
                self._pool.trim_bodies()
            elif not result['ok'] and not self._closing:
                self.toast.emit('聊天索引暂时无法更新，当前内容仍可继续浏览')
            pending, record.index_pending = record.index_pending, None
            if pending:
                self._queue_transcript_index(record, *pending)
            return
        elif name.startswith("pi-admin:"):
            return
        if name.startswith("mcp-save:"):
            record, scope, workspace = self._mcp_jobs.pop(name)
            record.operation = False
            if result["ok"]:
                deferred = self._reload_mcp_scope(scope, workspace)
                if deferred:
                    self._notify_deferred_apply(deferred)
                else:
                    self.toast.emit("MCP 配置已保存，正在由 Pi 重新加载")
            else:
                self.toast.emit(str(result["value"]))
            if not record.busy and getattr(record, "pending_prompts", None):
                self._schedule_pending_prompts(record)
            self.chatChanged.emit()
        elif name.startswith("session-action:"):
            self._management_jobs.discard(name.split(":", 1)[1])
            if result["ok"]:
                value = result["value"]
                old_id, session = value["oldId"], value["session"]
                previous = next((s for s in self._sessions if s["id"] == old_id), {})
                session = {**previous, **session}
                self._sessions = [session] + [s for s in self._sessions if s["id"] not in (old_id, session["id"])]
                if old_id != session["id"]:
                    meta = self.store.data["sessionMeta"].pop(old_id, {})
                    meta.pop("dangerousAllowed", None)
                    self.store.data["sessionMeta"][session["id"]] = meta
                    self._invalidate_session_run_time(old_id, drop_cached=True)
                if session.get("file"):
                    self._invalidate_session_run_time(session["id"], session["file"])
                if value["action"] == "rename":
                    meta = self.store.data["sessionMeta"].setdefault(session["id"], {})
                    meta["titleManual"] = True
                    meta.pop("titleFallback", None)
                cached = self._pool.find(old_id)
                if cached:
                    if value["action"] == "rename":
                        self._discard_inactive_conversation(cached)
                    cached.id, cached.file, cached.title = session["id"], session.get("file", ""), session["title"]
                self.store.save()
                self._save_session()
                self.toast.emit("会话已导出" if value["action"] == "export" else "会话已重命名")
            else:
                self.toast.emit(str(result["value"]))
            self.chatChanged.emit()
        elif name == "index":
            projects_before = len(self.store.data["projects"])
            if self._session_files.complete_native_index(result):
                self.chatChanged.emit()
            if len(self.store.data["projects"]) != projects_before:
                self.changed.emit()
            self._schedule_transcript_warmup()
            return
        elif name == "check":
            self._kernel_busy = False
            if result["ok"]:
                self._latest = result["value"]
                self._kernel_status = "已是最新版本" if self._latest == self.kernelVersion else "发现可用版本 " + self._latest
            else:
                self._kernel_status = "检查失败，当前内核可继续使用"
                self.toast.emit("无法访问 npm 软件源，请检查网络")
        elif name == "update":
            self._kernel_busy = False
            if result["ok"]:
                self._restart_pi()
                self._release = Path(result["value"])
                self._kernel_status = "内核更新完成，兼容性验证通过"
            else:
                self._kernel_status = "更新失败，原有内核保持可用"
                self.toast.emit(str(result["value"]))
        self.changed.emit()

    @Slot()
    def checkKernel(self):
        if getattr(self, "_pending_kernel_candidate", None) is not None:
            self._begin_startup_kernel_verification()
            return self.toast.emit("请等待当前任务结束")
        if self._kernel_busy or self._view.busy:
            return self.toast.emit("请等待当前任务结束")
        self._kernel_busy, self._kernel_status = True, "正在检查 Pi 内核版本…"
        self.changed.emit()
        def check():
            from .windows_job import run_managed
            result = run_managed([*npm_command(), "view", PACKAGE, "version", "--json"],
                env=npm_environment(self.store.data["agent"]), cwd=self._view.workspace or self.store.directory,
                capture_output=True, text=True, encoding="utf-8", timeout=45, creationflags=CREATE_NO_WINDOW)
            if result.returncode: raise RuntimeError("无法访问 npm 软件源，请检查 Pi 的 npm 配置")
            version = json.loads(result.stdout)
            if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", version):
                raise RuntimeError("npm 返回的 Pi 版本无效")
            return version
        self._job("check", check)

    @Slot()
    def updateKernel(self):
        if getattr(self, "_pending_kernel_candidate", None) is not None:
            self._begin_startup_kernel_verification()
            return self.toast.emit("请等待当前任务结束")
        if self._kernel_busy or self._view.busy:
            return self.toast.emit("请等待当前任务结束")
        if not self._latest:
            return self.checkKernel()
        if self._latest == self.kernelVersion:
            return self.toast.emit("当前 Pi 内核已是最新版本")
        if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[\w.-]+)?", self._latest):
            return self.toast.emit("版本号无效")
        version = self._latest
        self._kernel_busy, self._kernel_status = True, "下载并验证内核，完成后切换…"
        self.changed.emit()
        def update():
            return str(install_kernel_update(self.root / "runtime", self.store.directory / "kernels",
                                             version, npm_environment(self.store.data["agent"])))
        self._job("update", update)

    def _is_plugin_session_entry(self, sid: str, session_file: str) -> bool:
        meta = self.store.data.get('sessionMeta', {}).get(sid, {})
        if meta.get('pluginSession'):
            return True
        plugin_sessions = self.store.data.get('pluginSessions')
        if not isinstance(plugin_sessions, dict) or not plugin_sessions:
            return False
        resolved_target = None
        if session_file:
            try:
                resolved_target = Path(session_file).resolve()
            except (OSError, RuntimeError, ValueError):
                resolved_target = None
        for binding in plugin_sessions.values():
            if isinstance(binding, dict):
                if binding.get('sessionId') == sid:
                    return True
                raw_path = binding.get('file', '')
            elif isinstance(binding, str):
                raw_path = binding
            else:
                continue
            if resolved_target is not None and isinstance(raw_path, str) and raw_path:
                try:
                    if Path(raw_path).resolve() == resolved_target:
                        return True
                except (OSError, RuntimeError, ValueError):
                    continue
        return False

    def _is_valid_recovery_workspace(self, workspace: str) -> bool:
        if not workspace:
            return True
        if not isinstance(workspace, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in workspace):
            return False
        remote = self._remote_project_for_workspace(workspace)
        if remote is not None:
            if not self.store.data['desktop'].get('remoteWorkspaceEnabled', True):
                return False
            if not any(row['name'] == remote['environment'] for row in self._remote_environments.configured()):
                return False
            try:
                key = self._project_workspace_key(workspace)
            except OSError:
                return False
            project = next((p for p in self.store.data['projects'] if os.path.normcase(p['path']) == key), None)
            if project is not None and project.get('archived'):
                return False
            return True
        try:
            path = Path(workspace)
            if not path.is_absolute() or not path.is_dir():
                return False
            resolved = path.resolve()
            remote_mirrors = (self.store.directory / 'remote-workspaces').resolve()
            if resolved.is_relative_to(remote_mirrors):
                return False
            key = self._project_workspace_key(workspace)
        except (OSError, RuntimeError, ValueError):
            return False
        removed = set(self.store.data.get('removedProjects') or ())
        if key:
            project_id = hashlib.sha256(key.encode('utf-8', errors='replace')).hexdigest()[:16]
            if project_id in removed or workspace in removed or key in removed:
                return False
            project = next((p for p in self.store.data['projects'] if os.path.normcase(p['path']) == key), None)
            if project is not None and project.get('archived'):
                return False
        return True

    def _is_recovery_entry_eligible(self, entry) -> tuple[bool, bool]:
        """Return (eligible, should_clear) before mutating sessions/projects/UI."""
        sid = entry.get('sessionId', '')
        sfile = entry.get('sessionFile', '')
        if not sid or sid in self._session_files.deleted or sid in self._session_files.pending:
            return False, True
        meta = self.store.data.get('sessionMeta', {}).get(sid, {})
        existing_row = next((s for s in self._sessions if s.get('id') == sid), None)
        if (meta.get('archived') or meta.get('runtime') == 'external-pi'
                or self._is_plugin_session_entry(sid, sfile)):
            return False, True
        if existing_row and (
            is_history_only(existing_row)
            or existing_row.get('cowork')
            or existing_row.get('runtime') == 'external-pi'
        ):
            return False, True
        if not is_valid_session_file(self.store.directory, sfile, expected_session_id=sid):
            return False, True
        existing = self._pool.find(sid)
        if existing is not None:
            if not self._is_recoverable_record(existing):
                return False, True
            if existing.busy or existing.cancelled or existing.approval:
                return False, False
        workspace = (existing_row.get('workspace') if existing_row else '') or entry.get('workspace', '')
        if not self._is_valid_recovery_workspace(workspace):
            return False, True
        return True, False

    def _open_recovery_foreground_record(self, sid: str, session: dict, existing):
        if existing is not None and not existing.loaded:
            self._activate(existing)
            self._session_preview.open_direct(sid)
            return existing
        # openSession returns before the record is registered for async opens.
        # Register it first so recovery can start while its transcript loads.
        if existing is None and session.get('file') and self.transcripts.needs_async_open(session['file']):
            record = self._saved_pi_record(session, read_transcript=False)
            self._activate(record)
            self._session_preview.open_direct(sid)
            return record
        self.openSession(sid)
        return self._pool.find(sid)

    def _emit_auto_resumed_toast(self):
        if self._auto_resume_notified:
            return
        self._auto_resume_notified = True
        message = (
            'Automatically resumed interrupted task'
            if self.language == 'en'
            else '已自动续接上次中断的任务'
        )
        self.toast.emit(message)

    def _ensure_recovery_session_row(self, entry):
        sid = entry['sessionId']
        row = next((s for s in self._sessions if s.get('id') == sid), None)
        workspace = entry.get('workspace', '')
        if row is None:
            row = {
                'id': sid,
                'file': entry.get('sessionFile', ''),
                'workspace': workspace,
                'title': entry.get('title') or '新会话',
                'model': entry.get('model', ''),
                'provider': entry.get('provider', ''),
            }
            self._sessions.insert(0, row)
            if workspace:
                self._ensure_project(workspace)
            self._save_session()
        else:
            changed = False
            if not row.get('file') and entry.get('sessionFile'):
                row['file'] = entry['sessionFile']
                changed = True
            if not row.get('workspace') and workspace:
                row['workspace'] = workspace
                self._ensure_project(workspace)
                changed = True
            if not row.get('model') and entry.get('model'):
                row['model'] = entry['model']
                changed = True
            if not row.get('provider') and entry.get('provider'):
                row['provider'] = entry['provider']
                changed = True
            if changed:
                self._save_session()
        return row

    def _resolve_recovery_model(self, entry, existing_record=None, existing_row=None):
        available = [(m['providerID'], m['id']) for m in self.gateway.models()]
        if self.modelGroupReady:
            available.append(GROUP_SELECTION)
        candidates = [(entry.get('provider', ''), entry.get('model', ''))]
        if existing_record is not None:
            candidates.append((existing_record.provider, existing_record.model))
        elif existing_row is not None:
            candidates.append((existing_row.get('provider', ''), existing_row.get('model', '')))
        if self.store.data.get('selectedModelGroup') and self.modelGroupReady:
            candidates.append(GROUP_SELECTION)
        candidates.append((self.store.data.get('selectedProvider', ''), self.store.data.get('selectedModel', '')))
        for pair in candidates:
            if pair[0] and pair[1] and pair in available:
                return pair
        return next(iter(available), ('', ''))

    def _recovery_prompt_committed(self, entry, record):
        saved_prompt = (entry.get('userPrompt') or '').strip()
        if not saved_prompt:
            return True
        messages = record.messages
        if not messages and record.file:
            try:
                messages, _ = preview(record.file, tail_bytes=65536)
            except OSError:
                messages = []
        last_user = next(
            (row.get('text', '').strip() for row in reversed(messages) if row.get('role') == 'user'),
            '',
        )
        return last_user == saved_prompt

    def _resume_interrupted_entry(self, entry, *, foreground: bool) -> bool:
        if self._closing:
            return False
        sid = entry['sessionId']
        eligible, should_clear = self._is_recovery_entry_eligible(entry)
        if not eligible:
            if should_clear:
                self._task_recovery.clear_session(sid, session_key=entry.get('sessionKey', ''))
            return False
        existing = self._pool.find(sid)
        existing_row = next((s for s in self._sessions if s.get('id') == sid), None)
        provider, model = self._resolve_recovery_model(entry, existing_record=existing, existing_row=existing_row)
        if not provider or not model:
            self._task_recovery.clear_session(sid, session_key=entry.get('sessionKey', ''))
            return False
        session = self._ensure_recovery_session_row({**entry, 'provider': provider, 'model': model})
        session['provider'], session['model'] = provider, model
        if existing is not None:
            existing.provider, existing.model = provider, model
        if foreground:
            record = self._open_recovery_foreground_record(sid, session, existing)
        else:
            record = existing or self._saved_pi_record(session, read_transcript=False)
            self._pool.touch(record, dirty=False)
        if record is None or not self._is_recoverable_record(record):
            self._task_recovery.clear_session(sid, session_key=entry.get('sessionKey', ''))
            return False
        record.provider, record.model = provider, model
        prompt_committed = self._recovery_prompt_committed(entry, record)
        # Increment resumeAttempts atomically before launching Pi to prevent crash-restart loops.
        updated = self._task_recovery.mark_resume_attempt(sid)
        if updated is None:
            return False
        queued = list(updated.get('queuedInputs') or [])
        record.resume_queued_inputs = list(queued)
        record.resume_inflight_queue = {}
        record.resume_followup_after_done = []
        resume_prompt = build_resume_prompt(entry, prompt_committed=prompt_committed, language=self.language)
        if not self._send(resume_prompt, workflow_record=record, use_composer=False, _auto_resume=True):
            record.resume_queued_inputs.clear()
            if queued:
                self._restore_queued(record, queued)
            self._task_recovery.clear_session(sid, session_key=getattr(record, 'key', ''))
            return False
        return True

    def _drain_auto_resume_queue(self):
        if self._closing or not self._auto_resume_queue:
            return
        if not self.store.data['desktop'].get('autoResumeInterruptedTasks', True):
            self._auto_resume_queue.clear()
            return
        entry = self._auto_resume_queue.popleft()
        if self._resume_interrupted_entry(entry, foreground=False):
            self._emit_auto_resumed_toast()
        if self._auto_resume_queue and not self._closing:
            self._auto_resume_drain_timer.start(50)

    @Slot()
    def resumeInterruptedTasks(self):
        """Deferred startup entry point to safely restore or auto-resume interrupted tasks."""
        self._auto_resume_timer.stop()
        self._run_auto_resume()

    def _run_auto_resume(self):
        if self._closing or self._auto_resume_done:
            return
        if not self.store.data['desktop'].get('autoResumeInterruptedTasks', True):
            self._auto_resume_done = True
            return
        self._auto_resume_done = True
        entries = self._task_recovery.load_actionable(prune=True)
        if not entries:
            return
        eligible = []
        for entry in entries:
            ok, should_clear = self._is_recovery_entry_eligible(entry)
            if not ok:
                if should_clear:
                    self._task_recovery.clear_session(entry['sessionId'], session_key=entry.get('sessionKey', ''))
                continue
            eligible.append(entry)
        if not eligible:
            return
        if len(eligible) > MAX_CONCURRENT_RESUMES:
            for dropped in eligible[MAX_CONCURRENT_RESUMES:]:
                self._task_recovery.clear_session(dropped['sessionId'], session_key=dropped.get('sessionKey', ''))
            eligible = eligible[:MAX_CONCURRENT_RESUMES]

        user_active = bool(
            self._view.id or self._view.busy or self._view.draft
            or self._view.attachments or self._cowork.active
        )
        primary, others = eligible[0], eligible[1:]
        primary_resumed = False
        if primary.get('awaitingApproval'):
            sid = primary['sessionId']
            existing = self._pool.find(sid)
            if existing is None or not (existing.busy or existing.cancelled or existing.approval):
                self._task_recovery.clear_session(sid, session_key=primary.get('sessionKey', ''))
                if not user_active:
                    session = self._ensure_recovery_session_row(primary)
                    record = self._open_recovery_foreground_record(sid, session, existing)
                    if primary.get('queuedInputs') and record is not None:
                        self._restore_queued(record, primary['queuedInputs'])
                    message = (
                        'The previous task was interrupted while waiting for tool approval. Your conversation has been opened so you can review and continue.'
                        if self.language == 'en'
                        else '上次任务在等待工具确认时中断，已为你打开原会话，可确认后继续。'
                    )
                    self.toast.emit(message)
                else:
                    if primary.get('queuedInputs') and existing is not None:
                        self._restore_queued(existing, primary['queuedInputs'])
                    message = (
                        'The previous task was interrupted while waiting for tool approval. Open that conversation from the sidebar to review and continue.'
                        if self.language == 'en'
                        else '上次任务在等待工具确认时中断，请在侧栏打开原会话确认后继续。'
                    )
                    self.toast.emit(message)
        else:
            primary_resumed = self._resume_interrupted_entry(primary, foreground=not user_active)

        background_to_resume = []
        for entry in others:
            if entry.get('awaitingApproval'):
                # Never auto-approve or re-execute unapproved tools in background sessions.
                existing = self._pool.find(entry['sessionId'])
                if existing is None or not (existing.busy or existing.cancelled or existing.approval):
                    self._task_recovery.clear_session(entry['sessionId'], session_key=entry.get('sessionKey', ''))
                continue
            background_to_resume.append(entry)

        if primary_resumed:
            self._emit_auto_resumed_toast()

        if background_to_resume:
            self._auto_resume_queue.extend(background_to_resume)
            self._auto_resume_drain_timer.start(50)

    def persist_shutdown_recovery(self, reason):
        active_snapshots = [
            self._recovery_record_snapshot(record)
            for record in self._pool.records.values()
            if record.busy
            and record.action in RECOVERABLE_ACTIONS
            and not record.cancelled
            and self._is_recoverable_record(record)
        ]
        if active_snapshots:
            self._task_recovery.mark_shutdown(active_snapshots, reason=reason)

    def close(self, *, reason="app_exit"):
        if self._closing:
            return
        if reason != "update_restart" or not getattr(self, "_update_recovery_saved", False):
            try:
                self.persist_shutdown_recovery(reason)
            except OSError:
                if reason == "update_restart":
                    raise
        if self._app_about._preview is not None:
            self._app_about._preview.cancel()
        self._chat_search.close()
        self.piManagement.cancelInstall()
        self.piManagement.cancel_mcp_test()
        self._auto_resume_timer.stop()
        self._auto_resume_drain_timer.stop()
        self._auto_resume_queue.clear()
        self._closing = True
        self._local_capabilities.close()
        self._sidebar_inputs = None
        if self._briefing_playback is not None:
            self._briefing_playback.close()
        scheduler = getattr(self, '_startup_scheduler', None)
        if scheduler is not None:
            scheduler.close()
        pending_pi = getattr(self, '_pending_pi_starts', None)
        if pending_pi is not None:
            pending_pi.clear()
        verify_event = getattr(self, '_kernel_verify_event', None)
        if verify_event is not None:
            verify_event.set()
        bundled_thread = getattr(self, '_bundled_skills_thread', None)
        if bundled_thread is not None and bundled_thread.is_alive():
            bundled_thread.join(timeout=5.0)
        from .update import stop_update_cleanup
        stop_update_cleanup(scheduler=scheduler)
        self._titles.close()
        if self._voice_cloning is not None:
            self._voice_cloning.close()
        if getattr(self, '_irodori_tts', None) is not None:
            self._irodori_tts.close()
        self._voice_input.close()
        self._task_completion_sound.stop()
        self._chat_wallpaper.close()
        if self._theme_marketplace is not None:
            self._theme_marketplace.close()
        self._cancel_pi_warmup()
        self._context_discovery.close()
        self._reasoning_discovery.close()
        self._desktop_plugins.close()
        database = getattr(self, '_database', None)
        if database is not None and hasattr(database, 'close'):
            database.close()
        self._cowork.close()
        self._appearance_save.stop()
        self._viewport_save.stop()
        self._streaming_timer.stop()
        self._session_preview.cancel()
        self._recent_history.close()
        self.conversationViewsClosing.emit()
        if (attachments := getattr(self, '_remote_attachment_service', None)) is not None:
            attachments.close()
        self._finish_drafts()
        self._chat_state.close()
        self._conversation_views.close()
        self._browser_sessions.finish()
        self._document_preview.close()
        self._subagents.close()
        if (child_counts := getattr(self, '_child_counts', None)) is not None:
            child_counts.close()
        self._side_chat.close()
        self._proxy_usage_timer.stop()
        self._pool.close()
        self._quote_mem.close()
        if getattr(self, '_remote_project_config', None) is not None:
            self._remote_project_config.close()
        self._remote_service.close()
        self._task_records.close()
        if self.public_server:
            self.public_server.close()
        self._sync_proxy_usage()
        try:
            self.store.save()
        except (OSError, RuntimeError):
            pass  # Closing must still release the private listener and adapters.
        self._created_proxy_key = {}
        self.private_server.close()
        self._provider_plugins.close()
        if hasattr(self.adapter, "close"):
            self.adapter.close()
        try:
            from .math_render import close_shared
            close_shared()
        except Exception:
            pass
