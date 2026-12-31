"""Official application-lifetime Widget: activity companion and local reminders.

Animation sampling never scans transcripts or invokes a model. Long-task briefs
use the separately bounded, application-owned global assistant.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import random
import re
import threading
import time
import tempfile
import uuid
import shutil
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError
from contextlib import suppress
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QObject, QPoint, Property, QTimer, QUrl, Qt, Signal, Slot, QTextBoundaryFinder
from PySide6.QtGui import QWindow

from .pet_input import PetInputMask
from threading import Event
from .characters import BUILTINS as BUILTIN_CHARACTERS
from .pet_catalog import Catalog, safe_reason
from .pet_packs import BUILTIN_APPEARANCES, STATES, import_pack, read_pack, relative
from .pet_soul import DEFAULT_SOUL_PERSONA, persona_preset_ids, persona_presets_meta
from .pet_soul_hooks import validate_hhmm
from .pet_voice import PetVoice, envelope_reveal_times, prepare_wav_for_sink
from .pet_speech_plugins import SpeechPlugins, BUILTINS, LOCAL_SPEECH, QWEN_SAMPLES, is_speech_provider, _sniff_audio_ext
from .multimodal_settings import IRODORI_CAPABILITY, IRODORI_TTS, QWEN_TTS, is_irodori_provider, provider_models, speech_voices
from .pet_voice_events import PetVoiceEventBridge
from .pet_voice_pack import VoicePack

from .git_install import cleanup as cleanup_git_staging, _is_link_or_junction

ID = 'desktop-pet'
DEFAULTS = {'visible': True, 'appearance': 'yanami', 'size': 192, 'alwaysOnTop': True,
            'paused': False, 'performanceMode': 'balanced', 'sampleIntervalMs': 1500, 'minimumStateMs': 3000,
            'reminderNotificationsEnabled': True, 'speechSoundEnabled': True, 'speechPitch': 0,
            'speechIntervalMs': 95, 'speechVoice': 'fish', 'speechEngine': 'bibibobo', 'speechVoiceMode': 'follow_pack',
            'speechLanguage': '', 'speechInstruct': '',
            'soulEnabled': True, 'soulPersona': DEFAULT_SOUL_PERSONA, 'soulDnd': False,
            'soulHooksEnabled': True, 'soulSleepEnabled': True, 'soulSleepTime': '03:00',
            'personas': {}}


class PetMotion:
    """Monotonic clock, latest-wins transitions, and bounded interaction holds."""
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.state = 'idle'
        self.since = clock()
        self.target = 'idle'
        self.interaction = ''
        self.until = 0

    def request(self, state):
        self.target = state if state in STATES else 'idle'

    def interact(self, state, minimum):
        self.interaction = state
        self.until = max(self.clock(), self.since + minimum) + minimum

    def step(self, minimum=3, paused=False):
        now = self.clock()
        if self.interaction and now >= self.until:
            self.interaction = ''
        wanted = self.interaction or self.target
        if not paused and wanted != self.state and now - self.since >= minimum:
            self.state, self.since = wanted, now
            return True
        return False


class DesktopPet(QObject):
    AUTO_SPEECH_COOLDOWN_SEC = 20.0
    HOVER_COOLDOWN_SEC = 15.0
    TAP_COOLDOWN_SEC = 1.5
    DRAG_RETURN_COOLDOWN_SEC = 5.0
    changed = Signal()
    reaction = Signal(str)
    assistantSpeech = Signal(str)
    assistantSpeechPrepared = Signal(str, 'QVariantList', 'QVariantList', int, bool)
    speechAudioFinished = Signal(bool)
    speechPlaybackAborted = Signal()
    speechClipStarted = Signal(str, int)
    assistantModelUnavailable = Signal(bool)
    restoreRequested = Signal()
    settingsRequested = Signal()
    assistantSettingsRequested = Signal()
    remindersRequested = Signal()
    personaManagerRequested = Signal()
    skinCatalogRequested = Signal(str)
    skinCatalogChanged = Signal()
    soulChanged = Signal()
    resetPositionRequested = Signal()
    catalogFinished = Signal(object)
    catalogUpdated = Signal(object)
    catalogProgressUpdated = Signal()
    repoOpFinished = Signal(object)
    imported = Signal(str, object)
    _speechDone = Signal(int, object, str)
    speechReady = Signal(int)
    reminderCardChanged = Signal()
    reminderPresented = Signal(object)
    taskAttachmentsChanged = Signal()
    # Hosted Live2D companion state is deliberately separate from ``visible``.
    # The native QML window remains loaded while this flag only controls which
    # renderer is shown.
    externalActiveChanged = Signal()
    externalAnchorChanged = Signal()
    externalComposerRequested = Signal()
    externalCaptionSync = Signal(object)

    def __init__(self, manager):
        super().__init__(manager)
        self.manager = manager
        self.assistant = None
        self.b = manager.b
        self._waiting_for_desktop = getattr(self.b, 'cli_host', False)
        self.motion = PetMotion()
        self.running = False
        self._assistant_caption_active = False
        self._rare_idle = False
        self.closed = False
        self._removing = False
        self._cleanup = QTimer(self, singleShot=True, interval=250)
        self._cleanup.timeout.connect(self._clean_removed)
        self.importing = False
        self.last_import_id = self.last_imported_id = ''
        self._voice_packs = {}
        self._external_voice_pack = None
        self._external_active = False
        self._external_anchor = {}
        self.import_id = ''
        self.import_progress = ''
        self.import_result = {}
        self.last_error = ''
        self._packs = {}
        self._movie_links = set()
        self._config = dict(DEFAULTS)
        self._voice = PetVoice(self)
        self._sync_voice_volume()
        self._voice.aborted.connect(self.speechPlaybackAborted)
        self._auto_clip_pending = False
        self._emitting_clip_caption = False
        self._voice.aborted.connect(self._forget_auto_clip)
        self._voice.started.connect(self._clip_started)
        self._voice.finished.connect(self._on_voice_finished)
        self._activity = {'state': 'idle', 'activeChats': 0, 'activeSubagents': 0}
        self._observed = {}
        self._terminal = None
        self._last_interaction = -10.0
        self._last_interaction_kind = ''
        self._interaction_times = {}
        self._last_auto_speech_at = None
        self._last_play_event_reason = ''
        self._event_beep = False
        self._presentation_seq = 0
        self._presentation_active = None
        self._presentation_timer = QTimer(self)
        self._presentation_timer.setInterval(250)
        self._presentation_timer.timeout.connect(self._sync_external_presentation)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pet-import')
        self._input_mask = PetInputMask(self)
        self._future = None
        self._git_cancel = None
        self.directory = manager.root / 'state' / ID
        self._engines = SpeechPlugins(self.directory / 'voices', self.b)
        self._speechDone.connect(self._finish_speech, Qt.QueuedConnection)
        self._speech_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pet-voice')
        self._speech_queue = deque()
        self._speech_next_id = 0
        self._speech_synth_active = None
        self._speech_playing = None
        self._speech_audio_done = False
        self._speech_advance_timer = QTimer(self, singleShot=True)
        self._speech_advance_timer.timeout.connect(self._advance_speech_queue)
        self._git_staging_parent = self.directory / 'git-staging'
        self._sweep_git_staging()
        self._reminder_card = []
        self._reminder_selection = {'id': '', 'create': False, 'serial': 0}
        self._task_attachments = []
        self.reminders = manager.reminders
        self.reminders.changed.connect(self._reminders_changed)
        self.reminders.due.connect(self._present_reminders)
        self.pack_directory = self.directory / 'appearances'
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.CoarseTimer)
        self.timer.timeout.connect(self.sample)
        self.catalog = Catalog(self.b.root, manager.root.parent, self.directory)
        self._catalog_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pet-catalog')
        self._catalog_progress_lock = threading.Lock()
        self._catalog_progress_pending = None
        self._catalog_progress_cancel = None
        self._refresh_cancel = Event()
        self._install_cancel = Event()
        self._repo_cancel = Event()
        self._entries = {}
        self._character_entries = {}
        self._preview_requests = set()
        self.recommendedCatalog = []
        self.recommendedCharacters = []
        self.recommendedCategories = []
        self.recommendedCollections = []
        self.recommendedPreviews = {}
        self.recommendedLoading = False
        self.recommendedError = ''
        self.recommendedInstallingId = ''
        self.recommendedInstallingKind = ''
        self.recommendedImportId = ''
        self.recommendedStatus = ''
        self.recommendedProgressText = ''
        self.recommendedProgressPercent = -1
        self._repo_busy = False
        self._repo_error = ''
        self.catalogFinished.connect(self._catalog_finished)
        self.catalogUpdated.connect(self._catalog_updated)
        self.catalogProgressUpdated.connect(self._catalog_progress_flushed, Qt.QueuedConnection)
        self.repoOpFinished.connect(self._repo_op_finished)
        self.imported.connect(self.finish_import)
        self.changed.connect(self.skinCatalogChanged)
        if hasattr(self.b, 'characterCatalogChanged'):
            self.b.characterCatalogChanged.connect(self.skinCatalogChanged)
        self.load_packs()
        stored = manager.settings.get('config', {}).get(ID, {})
        if isinstance(stored, dict):
            stored = dict(stored)
            if stored.get('speechEngine') not in self._engines.names:
                stored.pop('speechEngine', None)
            stored.pop('taskCompletionSoundEnabled', None)
            stored.pop('taskCompletionSoundPath', None)
        else:
            stored = {}
        migrated_appearance = False
        if stored.get('appearance') == 'doubao' and 'doubao' not in self._packs:
            stored['appearance'] = DEFAULTS['appearance']
            migrated_appearance = True
        from .external_pet_bridge import ExternalPetBridge
        self.external_bridge = ExternalPetBridge(self)
        try:
            self.configure(stored, persist=migrated_appearance)
        except ValueError:
            self.last_error = '桌宠配置或形象不可用，已恢复默认设置'
            # An unavailable skin must not undo a saved persona opt-out.
            self.configure({**DEFAULTS, 'soulEnabled': stored.get('soulEnabled') is not False}, persist=False)

        self.voice_bridge = PetVoiceEventBridge(self)
        self._external_tracking = False
        self.changed.connect(self.external_bridge.refresh)
        self.soulChanged.connect(self.external_bridge.refresh)
        self.reminderCardChanged.connect(self.external_bridge.refresh)
        self._voice.aborted.connect(self._cancel_external_presentation)

    @Slot(bool)
    def setExternalTracking(self, enabled):
        self._external_tracking = enabled
        self.external_bridge.refresh()

    def register_pet_voice_pack(self, appearance_id, folder, spec):
        self._voice_packs[appearance_id] = VoicePack(folder, spec)

    def register_external_voice_pack(self, root):
        """Load the trusted Sakiko studio manifest without making it an appearance.

        The root comes from the host-only companion configuration and is never
        accepted through the Widget Agent ``configure`` RPC.
        """
        root = Path(root).expanduser().resolve()
        manifest = root / 'bundled_assets' / 'voice_pack' / 'sakiko_studio' / 'manifest.json'
        if not manifest.is_file():
            raise ValueError('external companion voice manifest is missing')
        spec = {
            'format': 'umeko-pet-voice', 'version': 1, 'fallback': 'default',
            'manifest': 'bundled_assets/voice_pack/sakiko_studio/manifest.json',
        }
        self._external_voice_pack = VoicePack(root, spec)
        return self._external_voice_pack

    def clear_external_voice_pack(self):
        self._external_voice_pack = None

    def event_voice_pack(self):
        if self._external_active:
            if self.visible and self._config['speechSoundEnabled'] and self._config['speechVoiceMode'] == 'follow_pack':
                return self._external_voice_pack
            return None
        return self.active_voice_pack()

    def assistant_voice_engine(self):
        """Return the free-form assistant route, independent of event clips."""
        if not self.visible or not self._config['speechSoundEnabled'] or self._config['speechVoiceMode'] == 'off':
            return None
        if self.externalActive and self._config['speechVoiceMode'] == 'default_beep':
            return 'bibibobo'
        return self._config['speechEngine']

    @Property(bool, notify=externalActiveChanged)
    def externalActive(self):
        return self._external_active

    @Property('QVariantMap', notify=externalAnchorChanged)
    def externalAnchor(self):
        return dict(self._external_anchor)

    @Slot(bool)
    def _set_external_active(self, active):
        active = bool(active)
        if active == self._external_active:
            return
        self._external_active = active
        if not active:
            self._presentation_timer.stop()
            self._presentation_active = None
        elif self._voice.current_presentation()['active']:
            self._project_audio()
        self.externalActiveChanged.emit()
        self.changed.emit()

    @Slot('QVariantMap')
    def _set_external_anchor(self, anchor):
        value = dict(anchor) if isinstance(anchor, dict) else {}
        if value == self._external_anchor:
            return
        self._external_anchor = value
        self.externalAnchorChanged.emit()

    def external_snapshot(self):
        """Stable JSON-friendly state payload for the hosted companion."""
        state_map = {
            'idle': 'auto', 'thinking': 'thinking', 'working': 'working',
            'waiting': 'waiting', 'done': 'done', 'error': 'error',
        }
        return {
            'action': state_map.get(self.motion.state, 'auto'),
            'activity': copy.deepcopy(self._activity),
            'paused': bool(self._config['paused']),
            'alwaysOnTop': bool(self._config['alwaysOnTop']),
            'visible': bool(self.visible),
            'soundEnabled': bool(self._config['speechSoundEnabled']),
            'voiceMode': self._config['speechVoiceMode'],
            'volumePercent': int(round(getattr(self._voice, '_volume', 0.7) * 100)),
            'soulEnabled': self._config['soulEnabled'],
            'soulPersona': str(self._config.get('soulPersona', DEFAULT_SOUL_PERSONA)),
            'soulExpressionEnabled': bool(self.external_bridge.config.get('soulExpressionEnabled', True)),
            'remindersDue': len(self.reminderCard),
            'volume': getattr(self._voice, '_volume', 0.7),
            'assistantBound': bool(self.assistantStatus.get('bound')),
            'trackGeometry': self._external_tracking or bool(self.reminderCard),
            'soul': self.soulState.get('state', {}),
            'remindersSummary': self.reminders.summary(),
            'width': self._external_anchor.get('width', 420),
        }

    def audition_clip(self, item_id):
        pack = self.event_voice_pack()
        if pack is None:
            return False
        item = pack.select(item_id=str(item_id))
        if item is None:
            return False
        return self.play_event(item['id'], caption=True)

    def unregister_pet_voice_pack(self, appearance_id):
        if self._voice_packs.pop(appearance_id, None) and appearance_id == self._config['appearance']:
            self._voice.stop()

    def list_pet_voice_packs(self):
        return {key: str(pack.manifest) for key, pack in self._voice_packs.items()}

    def active_voice_pack(self):
        if self.visible and self._config['speechSoundEnabled'] and self._config['speechVoiceMode'] == 'follow_pack':
            return self._voice_packs.get(self._config['appearance'])

    @Slot(bool)
    def setAssistantCaptionActive(self, active):
        self._assistant_caption_active = active

    def _forget_auto_clip(self):
        self._auto_clip_pending = False

    def _clip_started(self, text, duration):
        if self._voice.item_id:
            self.speechClipStarted.emit(text, duration)
        if self._auto_clip_pending:
            self._last_auto_speech_at = time.monotonic()
            self._auto_clip_pending = False
        if self.externalActive:
            self._project_audio()

    def _project_audio(self):
        info = self._voice.current_presentation()
        item_id = info['itemId']
        if item_id:
            source = 'studio'
        elif self._voice.source == 'bibibobo':
            source = 'bibibobo'
        else:
            source = 'tts'
        item = self._external_voice_pack.items.get(item_id, {}) if item_id and self._external_voice_pack else {}
        self._begin_presentation(source, info['text'], info['durationMs'],
                                 assistant=not item_id and not self._event_beep,
                                 positionMs=info['positionMs'], itemId=item_id,
                                 expression=item.get('expression', ''),
                                 **({} if item_id else dict(envelope=info['envelope'], hopMs=info['hopMs'])))
        self._presentation_timer.start()

    def _begin_presentation(self, source, text, duration, **details):
        self._cancel_external_presentation()
        self._presentation_seq += 1
        self._presentation_active = self._presentation_seq
        self._presentation_source = source
        self._send_external_presentation('start', utteranceId=self._presentation_active,
                                         text=text, source=source, durationMs=duration, **details)

    def _sync_external_presentation(self):
        if self.externalActive and self._presentation_active is not None:
            self._send_external_presentation('sync', utteranceId=self._presentation_active,
                                             positionMs=self._voice.elapsed())

    def _send_external_presentation(self, phase, **fields):
        self.externalCaptionSync.emit(dict(phase=phase, **fields))
        self.external_bridge.send('presentation', phase=phase, **fields)

    @Slot(str, 'QVariantMap')
    def project_external_caption(self, phase, payload):
        """QML owns silent captions. Audio is projected by PetVoice callbacks."""
        if not self.externalActive:
            return
        if phase == 'start':
            if not self._voice.is_busy():
                self._begin_presentation('silent', payload['text'], payload['durationMs'],
                                         assistant=payload['assistant'], positionMs=0)
        elif self._presentation_active is not None and self._presentation_source == 'silent':
            self._finish_presentation(phase)

    def _finish_presentation(self, phase):
        if self._presentation_active is not None:
            self._presentation_timer.stop()
            identifier, self._presentation_active = self._presentation_active, None
            self._send_external_presentation(phase, utteranceId=identifier,
                                             positionMs=self._voice.elapsed())

    def _cancel_external_presentation(self):
        self._finish_presentation('cancel')

    @Slot(result=bool)
    def isClipReaction(self):
        return self._emitting_clip_caption

    def play_event(self, name, caption=False, *, interrupt=True, auto=False):
        # QML owns the bubble lifetime, including decoding and the reading pause.
        self._last_play_event_reason = ''
        if ((not caption or self.externalActive) and (self._assistant_caption_active or self.awaitingSpeech()
                or (self.externalActive and self._speech_playing is not None))):
            self._last_play_event_reason = 'assistant'
            return False
        if auto:
            # These guards must happen before reaction.emit(). QML clears an existing
            # caption and stops its audio when it receives a new reaction.
            if self._assistant_caption_active or self.awaitingSpeech():
                self._last_play_event_reason = 'assistant'
                return False
            if self._voice.is_busy():
                self._last_play_event_reason = 'busy'
                return False
            now = time.monotonic()
            if (self._last_auto_speech_at is not None
                    and now - self._last_auto_speech_at < self.AUTO_SPEECH_COOLDOWN_SEC):
                self._last_play_event_reason = 'cooldown'
                return False
        elif not interrupt and self._voice.is_busy():
            self._last_play_event_reason = 'busy'
            return False
        # Fixed interaction/state events use Sakiko's studio pack in hosted
        # mode.  Free-form assistant replies are routed separately below.
        pack = self.event_voice_pack()
        if not pack:
            if (self._external_active and self._config['speechVoiceMode'] == 'default_beep'
                    and self._config['speechSoundEnabled'] and self.visible):
                self._sync_voice_volume()
                item = self._external_voice_pack.select(category=name) if self._external_voice_pack else None
                if not item:
                    return False
                text = item['cn']
                self._event_beep = True
                try:
                    self._voice.gen_voice(text, {
                        'voice': self._config['speechVoice'],
                        'pitch': self._config['speechPitch'],
                        'intervalMs': self._config['speechIntervalMs'],
                    }, self.speechBoundaries(text))
                finally:
                    self._event_beep = False
                if auto:
                    self._last_auto_speech_at = time.monotonic()
                self._last_play_event_reason = 'played'
                return True
            self._last_play_event_reason = 'no_pack'
            return False
        item = pack.select(category=name)
        if not item and name == 'boot':
            item = next(iter(pack.items.values()))
        if not item:
            self._last_play_event_reason = 'no_item'
            return False
        self._sync_voice_volume()
        scheduled = self._voice.play_clip(item, item['cn'], [])
        if scheduled is None:
            self._last_play_event_reason = 'unscheduled'
            return False
        # Only a successful decoder completion starts the cooldown. Aborting
        # a queued clip (including a failed decode) clears its pending marker.
        self._auto_clip_pending = auto
        if caption or name in (*STATES, 'rareIdle', 'tap', 'hover', 'drag',
                               'waiting_approval', 'waiting_network_retry', 'subagent_working'):
            self._emitting_clip_caption = True
            try:
                if caption:
                    self.reaction.emit('')
                self.reaction.emit(item['cn'])
            finally:
                self._emitting_clip_caption = False
        self._last_play_event_reason = 'played'
        return True

    def _resolve_live_bundle(self, pack_dir: Path, pack_data: dict, builtin_yanami: bool = False):
        """Load data-only 2.0 Live2D/2.5D rig metadata for either built-in Yanami or an imported 2.0 pack."""
        live = pack_data.get('live') if isinstance(pack_data.get('live'), dict) else None
        try:
            if live:
                rig_path = pack_dir / relative(live['rig'])
                atlas_path = pack_dir / relative(live['atlas'])
                hit_path = (pack_dir / relative(live['hit'])) if live.get('hit') else None
                faces_path = (pack_dir / relative(live['faces'])) if live.get('faces') else None
            elif builtin_yanami:
                live_dir = pack_dir / 'live'
                rig_path = live_dir / 'rig.json'
                atlas_path = live_dir / 'atlas.png'
                hit_path = live_dir / 'hit.png'
                faces_path = live_dir / 'faces.png'
            else:
                return None
            if not (rig_path.is_file() and atlas_path.is_file()):
                return None
            rig_text = rig_path.read_text(encoding='utf-8-sig')
            rig_obj = json.loads(rig_text)
            if not isinstance(rig_obj, dict) or rig_obj.get('format') != 'umeko-live25d':
                return None
            top = rig_obj.get('contentTop', 0.072)
            top = top if type(top) in (int, float) and 0 <= top <= 1 else 0.072
            return {
                'rig_text': rig_text,
                'dir_url': QUrl.fromLocalFile(str(rig_path.parent)).toString() + '/',
                'atlas_url': QUrl.fromLocalFile(str(atlas_path)).toString(),
                'hit_url': QUrl.fromLocalFile(str(hit_path)).toString() if hit_path and hit_path.is_file() else '',
                'faces_url': QUrl.fromLocalFile(str(faces_path)).toString() if faces_path and faces_path.is_file() else '',
                'content_top': top,
            }
        except (OSError, UnicodeError, ValueError, TypeError):
            return None

    def _current_pack(self):
        return self._packs.get(self._config['appearance']) or self._packs.get('yanami', {})

    def _current_live(self):
        return self._current_pack().get('_live') or {}

    def _clean_removed(self, retries=0):
        pending = False
        # QMovie can keep a released stream open until deferred deletion.
        # Also collect links left behind by an interrupted shutdown.
        for path in self.directory.glob('.movie-*'):
            if path in self._movie_links or not re.fullmatch(r'\.movie-[0-9a-f]{32}\.(gif|webp|png)', path.name, re.I):
                continue
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pending = True
        for path in self.pack_directory.glob('.removing-*'):
            if not re.fullmatch(r'\.removing-.+-[0-9a-f]{32}', path.name):
                continue
            try:
                shutil.rmtree(path)
            except OSError:
                pending = True
        if retries:
            self._cleanup_retries = retries
        if pending and not self.closed and getattr(self, '_cleanup_retries', 0):
            self._cleanup_retries -= 1
            self._cleanup.start()

    def _detach_pack(self, folder):
        # Keep the original pack intact until its name can be released atomically.
        target = folder.with_name(f'.removing-{folder.name}-{uuid.uuid4().hex}')
        for attempt in range(5):
            QCoreApplication.processEvents(QEventLoop.ExcludeUserInputEvents)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            try:
                folder.rename(target)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                loop = QEventLoop()
                QTimer.singleShot(25, loop.quit)
                loop.exec(QEventLoop.ExcludeUserInputEvents)

    def load_packs(self, changed_id=None):
        self._clean_removed(8)
        self._input_mask.clear()
        previous = self._packs
        assets = self.b.root / 'umeko-plugins' / ID / 'assets'
        # Shaders are ALWAYS loaded from the host's trusted built-in bundle, never from imported ZIPs.
        shaders_dir = assets / 'yanami' / 'live' / 'shaders'
        self._shader_directory = QUrl.fromLocalFile(str(shaders_dir)).toString() + '/' if shaders_dir.is_dir() else ''
        self._skeleton = self._spine_directory = ''
        self._packs = {}
        for path, builtin_flag in [*((assets / name, True) for name in BUILTIN_APPEARANCES), *((p, False) for p in self.pack_directory.glob('*') if p.is_dir() and not p.name.startswith('.'))]:
            try:
                pack = read_pack(path, include_voice=False)
                if not builtin_flag and pack['id'] in BUILTIN_APPEARANCES:
                    continue
                live_bundle = self._resolve_live_bundle(path, pack, builtin_yanami=(builtin_flag and pack['id'] == 'yanami'))
                if builtin_flag and pack['id'] == 'yanami' and live_bundle:
                    self._skeleton = live_bundle['rig_text']
                    self._spine_directory = live_bundle['dir_url']
                if 'voice' in pack:
                    try:
                        self.register_pet_voice_pack(pack['id'], path, pack['voice'])
                    except (OSError, ValueError, TypeError):
                        self.unregister_pet_voice_pack(pack['id'])
                # A targeted install must not restart another pack's movie.
                # An explicit rescan invalidates even same-path replacements.
                old = previous.get(pack['id'])
                if old and changed_id is not None and changed_id != pack['id']:
                    revision = old['_image_revision']
                else:
                    revision = '' if builtin_flag and not old else uuid.uuid4().hex
                self._packs[pack['id']] = {**pack, 'directory': path, 'builtin': builtin_flag,
                                           '_live': live_bundle, '_image_revision': revision}
            except (OSError, ValueError, TypeError):
                continue

        for identifier in list(self._voice_packs):
            if 'voice' not in self._packs.get(identifier, {}):
                self.unregister_pet_voice_pack(identifier)

    @Property('QVariantMap', notify=changed)
    def config(self):
        return copy.deepcopy(self._config)

    @Slot(result=str)
    def petSkeleton(self):
        return self._current_live().get('rig_text', '')

    @Slot(result=str)
    def acquireMovieSource(self):
        state = self.state
        url = state['source']
        if not url or not state['animated']:
            return url
        # Qt Quick keys movie frames by local filename, size and frame number,
        # dropping the URL revision even with cache disabled. A unique filename
        # also lets Windows replace a pack while QMovie holds its input open.
        path = Path(QUrl(url).toLocalFile())
        link = self.directory / ('.movie-' + uuid.uuid4().hex + path.suffix)
        try:
            os.link(path, link)
        except OSError:
            try:
                shutil.copyfile(path, link)
            except OSError:
                with suppress(OSError):
                    link.unlink(missing_ok=True)
                return url
        self._movie_links.add(link)
        return QUrl.fromLocalFile(str(link)).toString()

    @Slot(str)
    def releaseMovieSource(self, source):
        link = Path(QUrl(source).toLocalFile())
        if link in self._movie_links:
            self._movie_links.remove(link)
            self._cleanup_retries = 8
            if not self._cleanup.isActive():
                self._cleanup.start()

    @Property(bool, notify=changed)
    def visible(self):
        return self.running and self._config['visible'] and not self.closed and not self._waiting_for_desktop

    @Property(QObject, constant=True)
    def inputMask(self):
        return self._input_mask

    @Property('QVariantMap', notify=changed)
    def assistantStatus(self):
        return self.assistant.status() if self.assistant else {}

    @Property('QVariantList', notify=taskAttachmentsChanged)
    def taskAttachments(self):
        return [{k: item[k] for k in ('id', 'name', 'path', 'kind', 'preview', 'url') if k in item}
                for item in self._task_attachments]

    def _normalize_attachment_url(self, value):
        if isinstance(value, QUrl):
            return value.toString() if value.isLocalFile() else ''
        if not isinstance(value, str):
            return ''
        text = value.strip()
        if not text:
            return ''
        parsed = QUrl(text)
        if parsed.isLocalFile():
            return parsed.toString()
        if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
            text = text[1:-1].strip()
        if not text:
            return ''
        try:
            candidate = Path(text).expanduser()
            if candidate.is_absolute() and (candidate.is_file() or candidate.is_dir()):
                return QUrl.fromLocalFile(str(candidate.resolve())).toString()
        except OSError:
            pass
        return ''

    @Slot('QVariantList', result=bool)
    def addTaskAttachments(self, raw_urls):
        accepted = False
        if not isinstance(raw_urls, (list, tuple)):
            return False
        for raw in raw_urls:
            url = self._normalize_attachment_url(raw)
            if not url:
                continue
            try:
                item = self.b._file_attachment(url, encode_image=False)
            except (ValueError, OSError):
                continue
            if item is None:
                continue
            if any(existing['path'] == item['path'] for existing in self._task_attachments):
                accepted = True
                continue
            if len(self._task_attachments) >= 20:
                self.b.toast.emit('一次最多添加 20 个附件')
                break
            self._task_attachments.append({**item, 'url': url})
            accepted = True
        if accepted:
            self.taskAttachmentsChanged.emit()
            self.voice_bridge.notify_file_drop()
        return accepted

    @Slot(result=bool)
    def pasteTaskAttachments(self):
        if self.b._paste_attachments(
            lambda urls: self.addTaskAttachments(urls),
            lambda: self.b.store.directory / 'attachments',
        ):
            return True
        from PySide6.QtGui import QGuiApplication
        mime = QGuiApplication.clipboard().mimeData()
        if mime is None or not mime.hasText():
            return False
        lines = [line.strip() for line in mime.text().replace('\r\n', '\n').split('\n') if line.strip()]
        if not lines or len(lines) > 20:
            return False
        urls = [self._normalize_attachment_url(line) for line in lines]
        if all(urls):
            return self.addTaskAttachments(urls)
        return False

    @Slot(str)
    def removeTaskAttachment(self, attachment_id):
        before = len(self._task_attachments)
        self._task_attachments = [item for item in self._task_attachments if item.get('id') != attachment_id]
        if len(self._task_attachments) != before:
            self.taskAttachmentsChanged.emit()

    @Slot()
    def clearTaskAttachments(self):
        if self._task_attachments:
            self._task_attachments = []
            self.taskAttachmentsChanged.emit()

    @Slot(str, str, result='QVariantMap')
    def sendTask(self, text, identifier):
        if not self.assistant:
            return {'ok': False, 'status': 'unavailable', 'error': '桌宠未绑定全局智能体'}
        urls = [item['url'] for item in self._task_attachments]
        # Interrupt any stale speech from a previous turn when the user starts a new request.
        self.stopSpeechSound()
        result = self.assistant.submit(text, identifier, attachments=urls)
        if result.get('ok') and self._task_attachments:
            self._task_attachments = []
            self.taskAttachmentsChanged.emit()
        return result

    @Slot(str, result=int)
    def speechDuration(self, text):
        finder=QTextBoundaryFinder(QTextBoundaryFinder.Grapheme,text);graphemes=0
        while finder.toNextBoundary()!=-1:graphemes+=1
        latin=len(re.findall(r'[A-Za-z0-9]',text));words=len(re.findall(r'[A-Za-z0-9]+',text))
        spaces=sum(char.isspace() for char in text)
        minor=sum(char in ',，;；' for char in text);major=sum(char in '.!?。！？' for char in text)
        other=max(0,graphemes-latin-spaces-minor-major)
        duration = 1000 + latin*18 + words*160 + other*140 + minor*180 + major*300
        nominal = min(14000, max(1800, duration, 900 + graphemes*(self._config['speechIntervalMs'] + 16)))
        return max(nominal, self._voice.reading_ms(text))

    @Slot(str, result='QVariantList')
    def speechBoundaries(self, text):
        finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, text)
        boundaries = []
        while (offset := finder.toNextBoundary()) != -1:
            boundaries.append(offset)
        return boundaries

    def _uses_async_tts(self):
        return (self.assistant_voice_engine() not in (None, 'bibibobo')
                and (self.externalActive or self.active_voice_pack() is None))

    @Slot(result=bool)
    def usesAsyncTts(self):
        return self._uses_async_tts()

    @staticmethod
    def _cleanup_audio_payload(audio):
        if isinstance(audio, tuple) and audio and audio[0] == 'wav' and audio[1] is not None:
            with suppress(Exception):
                audio[1].cleanup()

    @Slot(str, result=str)
    def enqueue_assistant_speech(self, text):
        if not text:
            has_assistant = bool(
                self._speech_playing is not None
                or self._speech_queue
                or self._speech_synth_active is not None
                or self._assistant_caption_active
            )
            if has_assistant or not self._voice.is_busy():
                self.stopSpeechSound()
                self.assistantSpeech.emit('')
            else:
                self.clear_speech_queue()
            return 'shown'
        return self.enqueue_assistant_bubbles([text])

    def enqueue_assistant_bubbles(self, texts, preview=None):
        # Accept a whole tool call or none of it. Never evict already acknowledged speech.
        if len(self._speech_queue) + len(texts) > 12:
            return 'queue_full'
        async_tts = self._uses_async_tts()
        for text in texts:
            self._speech_next_id += 1
            self._speech_queue.append({
                'id': self._speech_next_id, 'text': text[:1024], 'preview': preview,
                'status': 'pending' if async_tts else 'sync',
                'audio': None, 'error': '', 'token': threading.Event(), 'future': None,
            })
        self._pump_speech_pipeline()
        return 'queued' if async_tts or self._speech_queue else 'shown'

    def _start_synthesis(self, item):
        cfg = self._config
        options = dict(engine=self.assistant_voice_engine(), voice=cfg['speechVoice'], pitch=cfg['speechPitch'],
                       intervalMs=cfg['speechIntervalMs'])
        if options['engine'] == 'umeko':
            settings = item['preview'] or cfg
            options.update(language=settings['speechLanguage'], instruct=settings['speechInstruct'])
        # Only PCM conversion needs the sink format. Let the provider start
        # while Qt discovers/opens the output device on the GUI thread.
        target_format = Future()
        item['status'] = 'synthesizing'
        self._speech_synth_active = item
        token = item['token']
        item_id = item['id']
        text = item['text']

        def render():
            if token.is_set() or self.closed:
                return
            audio = None
            error = ''
            try:
                wav, length, envelope = self._engines.gen_voice(text, options, token)
                if not token.is_set():
                    pcm, trimmed_ms, trimmed_env = prepare_wav_for_sink(wav, target_format.result())
                    if pcm:
                        audio = ('pcm', pcm, trimmed_ms, trimmed_env)
                    else:
                        ext = _sniff_audio_ext(wav) or 'wav'
                        filename = f'reply.{ext}'
                        folder = tempfile.TemporaryDirectory(prefix='umeko-pet-play-', ignore_cleanup_errors=True)
                        (Path(folder.name) / filename).write_bytes(wav)
                        audio = ('wav', folder, length, envelope, filename)
            except Exception as exc:
                error = str(exc)[:240]
            if not token.is_set() and not self.closed:
                try:
                    self._speechDone.emit(item_id, audio, error)
                except RuntimeError:
                    self._cleanup_audio_payload(audio)
            else:
                self._cleanup_audio_payload(audio)

        item['future'] = self._speech_pool.submit(render)
        try:
            target_format.set_result(self._voice.target_format())
        except Exception:
            # Keep the WAV playback fallback available if the sink cannot open.
            target_format.set_result(None)

    def _pump_speech_pipeline(self):
        if self.closed:
            return
        ready = None
        # Consumer: show the next ready utterance as soon as nothing is actively speaking
        # (including replacing a finished bubble still idling in its reading tail).
        if ((self._speech_playing is None or self._speech_audio_done)
                and not self._speech_advance_timer.isActive()
                and self._speech_queue):
            head = self._speech_queue[0]
            if head['status'] == 'sync':
                self._speech_queue.popleft()
                self.assistantSpeech.emit(head['text'])
                # Read duration is available after QML has started the clip or chirps.
                self._time_caption(head['text'])
                return
            if head['status'] in ('ready', 'failed'):
                ready = self._speech_queue.popleft()
        # Start the next synthesis before the sink starts and QML lays out
        # this caption. Keep at most three utterances ahead of playback.
        if self._speech_synth_active is None:
            ready_count = sum(1 for row in self._speech_queue if row['status'] in ('ready', 'failed'))
            if ready_count < 3:
                nxt = next((row for row in self._speech_queue if row['status'] == 'pending'), None)
                if nxt is not None:
                    self._start_synthesis(nxt)
        if ready is not None:
            self._present_synthesized_utterance(ready)

    def _present_synthesized_utterance(self, item):
        text = item['text']
        audio = item['audio']
        error = item['error']
        item['audio'] = None
        boundaries = self.speechBoundaries(text)
        can_play = (bool(audio) and self.visible
                    and bool(self._config['speechSoundEnabled'])
                    and self._config['speechVoiceMode'] != 'off')
        if error:
            self.last_error = error
            self.changed.emit()
            self.b.toast.emit(error)
        if can_play:
            try:
                self._sync_voice_volume()
                kind = audio[0]
                if kind == 'pcm':
                    _, pcm, duration_ms, envelope = audio
                    started = self._voice.play_pcm(text, pcm, duration_ms, envelope)
                    if not started:
                        raise RuntimeError('Audio output unavailable')
                else:
                    _, folder, duration_ms, envelope = audio[:4]
                    filename = audio[4] if len(audio) > 4 else 'reply.wav'
                    self._voice.play_wav(text, (folder, duration_ms, envelope), filename=filename)
                    audio = None  # Ownership transferred to PetVoice.
                timeline = envelope_reveal_times(text, boundaries, duration_ms, envelope)
                self._speech_playing = {'id': item['id'], 'text': text, 'duration_ms': duration_ms}
                self._speech_audio_done = False
                self.assistantSpeechPrepared.emit(text, boundaries, timeline, duration_ms, True)
                self.speechReady.emit(duration_ms)
                return
            except Exception as exc:
                self._cleanup_audio_payload(audio)
                error = str(exc)[:240]
                self.last_error = error
                self.changed.emit()
                self.b.toast.emit(error)
        else:
            self._cleanup_audio_payload(audio)
        fallback_ms = self.speechDuration(text)
        self._time_caption(text)
        self.assistantSpeechPrepared.emit(text, boundaries, [], fallback_ms, False)
        self.speechReady.emit(0)

    def _time_caption(self, text):
        self._speech_playing = {'text': text, 'timed': True}
        self._speech_audio_done = False
        self._speech_advance_timer.start(self.speechDuration(text))

    def _on_voice_finished(self):
        self._finish_presentation('end')
        if self._speech_playing is None or self._speech_playing.get('timed'):
            return
        self._speech_audio_done = True
        has_more = bool(self._speech_queue)
        self.speechAudioFinished.emit(has_more)
        if has_more:
            self._speech_advance_timer.start(120)

    def _advance_speech_queue(self):
        self._speech_playing = None
        self._speech_audio_done = False
        self._pump_speech_pipeline()

    def clear_speech_queue(self):
        self._speech_advance_timer.stop()
        if self._speech_synth_active is not None:
            self._speech_synth_active['token'].set()
            fut = self._speech_synth_active.get('future')
            if fut is not None:
                fut.cancel()
            self._cleanup_audio_payload(self._speech_synth_active.get('audio'))
            self._speech_synth_active = None
        while self._speech_queue:
            row = self._speech_queue.popleft()
            row['token'].set()
            self._cleanup_audio_payload(row.get('audio'))
        self._speech_playing = None
        self._speech_audio_done = False

    @Slot(str, 'QVariantList', result='QVariantList')
    def speakReply(self, text, boundaries):
        if self.visible and self._config['speechSoundEnabled'] and self._config['speechVoiceMode'] != 'off':
            self._cancel_external_presentation()
            self._voice.stop()
            # A studio event pack must never hijack an assistant reply.  The
            # assistant always uses the configured TTS or Bibibobo engine.
            pack = None if self._external_active else self.active_voice_pack()
            if pack:
                self._sync_voice_volume()
                item = pack.select(text) or pack.select(category='done') or next(iter(pack.items.values()))
                timeline = self._voice.play_clip(item, text, boundaries)
                return timeline if timeline is not None else []
            cfg = self._config
            options = dict(engine=self.assistant_voice_engine(), voice=cfg['speechVoice'], pitch=cfg['speechPitch'],
                           intervalMs=cfg['speechIntervalMs'])
            if options['engine'] == 'bibibobo':
                self._sync_voice_volume()
                return self._voice.gen_voice(text, options, boundaries)
            # Async engine triggered via direct assistantSpeech.emit: enqueue cleanly.
            self.enqueue_assistant_speech(text)
        return []

    @Slot(int, object, str)
    def _finish_speech(self, item_id, audio, error):
        active = self._speech_synth_active
        if active is None or active['id'] != item_id:
            self._cleanup_audio_payload(audio)
            return
        self._speech_synth_active = None
        if active['token'].is_set() or active not in self._speech_queue:
            self._cleanup_audio_payload(audio)
            self._pump_speech_pipeline()
            return
        active['audio'] = audio
        active['error'] = error
        active['status'] = 'ready' if audio else 'failed'
        self._pump_speech_pipeline()

    @Slot(result=bool)
    def awaitingSpeech(self):
        return self._speech_synth_active is not None or bool(self._speech_queue)

    @Slot(result=bool)
    def hasQueuedSpeech(self):
        return bool(self._speech_queue)

    @Slot()
    def notifyCaptionFinished(self):
        self._speech_advance_timer.stop()
        self._speech_playing = None
        self._speech_audio_done = True
        self._pump_speech_pipeline()

    def _sync_voice_volume(self):
        desktop = getattr(getattr(self.b, 'store', None), 'data', {}).get('desktop', {})
        vol = desktop.get('soundVolume', 70) if isinstance(desktop, dict) else 70
        self._voice.set_volume((vol if isinstance(vol, (int, float)) else 70) / 100.0)

    @Slot(result=int)
    def speechElapsedMs(self):
        return self._voice.elapsed()

    @Slot(result=float)
    def speechAmplitude(self):
        return self._voice.amplitude()

    @Slot()
    def stopSpeechSound(self):
        self.clear_speech_queue()
        self._cancel_external_presentation()
        self._voice.stop()

    @Property('QVariantList', notify=changed)
    def appearances(self):
        return [{'id': p['id'], 'name': p['name'], 'builtin': p['builtin'],
                 'live': bool(p.get('_live')), 'version': 2 if p.get('_live') else 1}
                for p in self._packs.values()]

    @Property('QVariantMap', notify=changed)
    def state(self):
        pack = self._current_pack()
        live = pack.get('_live')
        use_live = bool(live and self._shader_directory)
        rare_active = bool(self._rare_idle and not use_live and 'rareIdle' in pack)
        asset = pack.get('states', {}).get(self.motion.state) or pack.get('states', {}).get('idle', '')
        if rare_active:
            asset = pack['rareIdle']['image']
        source = QUrl.fromLocalFile(str(pack['directory'] / asset)).toString() if asset else ''
        top = live['content_top'] if use_live else pack.get('images', {}).get(asset, {}).get('contentTop', 0)
        top = top if type(top) in (int, float) and 0 <= top <= 1 else 0
        return {'action': self.motion.state, 'source': source, 'animated': pack.get('images', {}).get(asset, {}).get('animated', not rare_active),
                'rareIdle': rare_active,
                'imageRevision': pack.get('_image_revision', ''),
                'liveVersion': 2 if use_live else 1,
                'spineDirectory': live['dir_url'] if use_live else '',
                'shaderDirectory': self._shader_directory if use_live else '',
                'liveAtlas': live['atlas_url'] if use_live else '',
                'liveHit': live['hit_url'] if use_live else '',
                'liveFaces': live['faces_url'] if use_live else '',
                'contentTop': top,
                'appearance': pack.get('id', 'yanami'), 'name': pack.get('name', ''), 'running': self.running,
                'activity': copy.deepcopy(self._activity), 'importing': self.importing,
                'lastImportId': self.last_import_id, 'lastImportedId': self.last_imported_id,
                'importId': self.import_id, 'importStatus': self.import_progress,
                'gitImporting': self.importing and self._git_cancel is not None,
                'importResult': copy.deepcopy(self.import_result),
                'error': self.last_error}

    def start(self):
        if self.running or self.closed:
            return
        self.running = True
        self.timer.start(self._config['sampleIntervalMs'])
        self.sample()
        self._start_presentation()

    def desktop_opened(self):
        if self._waiting_for_desktop:
            self._waiting_for_desktop = False
            if self.visible:
                self._start_presentation()

    def _start_presentation(self):
        if self.visible:
            self.external_bridge.start()
        self._reminders_changed()
        self.changed.emit()
        if self.assistant: self.assistant.reconcile()

    def stop(self):
        self.running = False
        if not self.closed:
            self.external_bridge.close()
        self.stopSpeechSound()
        self._rare_idle = False
        self.reaction.emit('')
        self.dismissReminders()
        self.timer.stop()
        self.changed.emit()
        if self.assistant: self.assistant.reconcile()

    def close(self):
        self.closed = True
        self.external_bridge.close()
        if self._git_cancel is not None:
            self._git_cancel.set()
        future = self._future
        if future is not None and not future.done():
            try:
                future.result(timeout=5)
            except TimeoutError:
                pass
            except Exception:
                # Cancellation is cooperative.  The worker's finally block
                # still owns staging cleanup if a child takes longer to exit.
                pass
        self._sweep_git_staging()
        self.stop()
        self._refresh_cancel.set()
        self._install_cancel.set()
        self._repo_cancel.set()
        self._catalog_worker.shutdown(wait=False, cancel_futures=True)
        if self.recommendedImportId:
            self._future.add_done_callback(lambda _: self.catalog.sweep())
        else:
            self.catalog.sweep()
        if self.assistant: self.assistant.close()
        self._input_mask.close()
        self.clear_speech_queue()
        self._voice.close()
        self._cleanup.stop()
        self._clean_removed()
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._speech_pool.shutdown(wait=False, cancel_futures=True)

    def _sweep_git_staging(self):
        """Remove abandoned Git import directories from an earlier run."""
        parent = self._git_staging_parent
        if not parent.exists() or _is_link_or_junction(parent):
            return
        try:
            children = list(parent.iterdir())
        except OSError:
            return
        for child in children:
            cleanup_git_staging(child)
        try:
            parent.rmdir()
        except OSError:
            pass

    @staticmethod
    def _speech_settings(value):
        language, hint = value.get('speechLanguage', ''), value.get('speechInstruct', '')
        if not isinstance(language, str) or (language not in ('', 'auto') and language not in QWEN_SAMPLES):
            raise ValueError('不支持的 Qwen3 语音语言')
        if not isinstance(hint, str) or len(hint) > 200 or '\x00' in hint:
            raise ValueError('语气提示最多 200 个字符')
        return {'speechLanguage': language, 'speechInstruct': hint.strip()}

    def configure(self, patch, persist=True):
        if not isinstance(patch, dict) or patch.keys() - DEFAULTS.keys():
            raise ValueError('未知的桌宠配置项')
        value = {**self._config, **patch}
        value.update(self._speech_settings(value))
        for name in ('visible', 'alwaysOnTop', 'paused', 'reminderNotificationsEnabled', 'speechSoundEnabled',
                     'soulEnabled', 'soulDnd', 'soulHooksEnabled', 'soulSleepEnabled'):
            if type(value[name]) is not bool:
                raise ValueError(name + ' 必须是布尔值')
        value['soulSleepTime'] = validate_hhmm(value['soulSleepTime'])
        for name, low, high in (('size', 96, 320), ('sampleIntervalMs', 1000, 2000),
                                ('minimumStateMs', 3000, 30000), ('speechPitch', -12, 12), ('speechIntervalMs', 50, 140)):
            if type(value[name]) is not int or not low <= value[name] <= high:
                raise ValueError(f'{name} 必须是 {low}–{high} 的整数')
        if value['performanceMode'] not in ('high', 'balanced', 'low'):
            raise ValueError('所选性能模式不可用。')
        if not isinstance(value['speechEngine'], str) or value['speechEngine'] not in self._engines.names:
            raise ValueError('所选语音引擎不可用')
        if value['speechVoiceMode'] not in ('follow_pack', 'default_beep', 'off'):
            raise ValueError('所选语音模式不可用。')
        if value['speechVoice'] not in ('fish', 'lumo'):
            raise ValueError('所选声线不可用。')
        if value['soulPersona'] not in persona_preset_ids():
            raise ValueError('所选人格预设不可用。')
        if not isinstance(value['appearance'], str) or value['appearance'] not in self._packs:
            raise ValueError('形象不存在，请先导入并通过 appearances 查询可用 id')
        if (not isinstance(value['personas'], dict) or len(value['personas']) > 128
                or any(not isinstance(k, str) or len(k) > 48 or not isinstance(v, str) or len(v) > 1000
                       for k, v in value['personas'].items())):
            raise ValueError('人物设定最多 1000 字符，每个形象单独保存')
        if persist:
            old = copy.deepcopy(self.manager.settings)
            self.manager.settings.setdefault('config', {})[ID] = value
            if not self.manager.save():
                self.manager.settings = old
                raise ValueError('桌宠设置保存失败')
        if value['appearance'] != self._config['appearance'] or not value['visible']:
            if self._rare_idle:
                self.reaction.emit('')
            self._rare_idle = False
        switched = value['appearance'] != self._config['appearance']
        if (switched or value['speechVoiceMode'] != self._config['speechVoiceMode']
                or value['speechEngine'] != self._config['speechEngine']
                or not value['visible'] or value['speechSoundEnabled'] != self._config['speechSoundEnabled']):
            self.stopSpeechSound()
        became_visible = value['visible'] and not self._config['visible']
        previous_soul_persona = self._config.get('soulPersona', DEFAULT_SOUL_PERSONA)
        self._config = value
        if not value['visible']:
            self._external_tracking = False
        elif became_visible and self.visible:
            self.external_bridge.start()
        if (self.assistant and 'soulPersona' in patch
                and value['soulPersona'] != previous_soul_persona):
            self.assistant.apply_soul_persona(value['soulPersona'], previous_persona=previous_soul_persona)
        if not self.visible or not value['reminderNotificationsEnabled']:
            self.dismissReminders()
        self._reminders_changed()
        self.timer.setInterval(value['sampleIntervalMs'])
        self.changed.emit()
        self.soulChanged.emit()
        self.manager.changed.emit()
        if self.assistant: self.assistant.reconcile()
        if switched:
            self.play_event('boot', caption=True)
        return self.status()

    def sample(self):
        if not self.running:
            return
        pool = getattr(getattr(self.b, '_pool', None), 'records', {})
        records = list(pool.values()) or [self.b._view]
        live = []
        subagents = 0
        for record in records:
            busy = bool(getattr(record, 'busy', False))
            key = record.key
            previous = self._observed.get(key)
            if previous is True and not busy and not getattr(record, 'cancelled', False):
                self._terminal = ('error' if getattr(record, 'failed', False) else 'done', time.monotonic() + 6)
            self._observed[key] = busy
            if busy:
                live.append(record)
            subagents += sum(row.get('status') in ('running','starting','queued','waiting') for row in getattr(record, 'subagents', {}).values())
        self._observed = {r.key: self._observed[r.key] for r in records}
        if any(getattr(r, 'approval', None) or getattr(r, 'network_retry', None) for r in live):
            target = 'waiting'
        elif live:
            # A tiny event-fed enum, never parse message text or a localized label.
            target = 'working' if any(getattr(r, 'pet_activity', '') == 'working' for r in live) else 'thinking'
        elif subagents:
            target = 'working'
        elif self._terminal and time.monotonic() < self._terminal[1]:
            target = self._terminal[0]
        else:
            target = 'idle'
        activity = {'state': target, 'activeChats': len(live), 'activeSubagents': subagents}
        announce = target in ('done', 'error') and self._activity['state'] != target
        changed = activity != self._activity
        self._activity = activity
        self.motion.request(target)
        if target != 'idle' and self._rare_idle:
            self._rare_idle = False
            if not self._assistant_caption_active:
                self.reaction.emit('')
            changed = True
        changed = self.motion.step(self._config['minimumStateMs'] / 1000, self._config['paused']) or changed
        if announce and not self.externalActive and not self.active_voice_pack():
            self._speak(target)
        if changed:
            self.changed.emit()

    def _umeko_speech_info(self):
        data = getattr(getattr(self.b, 'store', None), 'data', {})
        if not isinstance(data, dict):
            return {'ready': False, 'configured': False, 'capability': '', 'providerId': '', 'model': '', 'voice': '', 'voices': []}
        speech = data.get('multimodal', {}).get('speech') or {}
        provider_id = speech.get('providerId') or ''
        providers = data.get('providers') or []
        provider = next(
            (p for p in providers if p.get('id') == provider_id and is_speech_provider(p)),
            None,
        )
        if not provider:
            provider = next((p for p in providers if is_speech_provider(p)), None)
        if not provider:
            return {'ready': False, 'configured': False, 'capability': '', 'providerId': '', 'model': '', 'voice': '', 'voices': []}

        capability = provider.get('localCapability') or ''
        active_selected = (provider.get('id') == provider_id and bool(speech.get('toolEnabled')))
        if active_selected and is_irodori_provider(provider):
            iro_service = getattr(self.b, 'irodoriTts', None)
            active_selected = iro_service is not None and iro_service.is_ready()
        current_model = speech.get('model') or ''
        current_voice = speech.get('voice') or ''
        models = list(provider_models(provider, 'speech'))
        if current_model not in models and models:
            current_model = models[0]

        lc = getattr(self.b, 'localCapabilities', None)
        lc_rows = {row.get('id'): row for row in (getattr(lc, 'rows', None) or [])}

        voices = []
        seen = set()

        def add_voice(vid, name, name_zh, model, *, installed=True, asset_id=''):
            key = (model, vid)
            if not vid or key in seen:
                return
            seen.add(key)
            voices.append({
                'id': vid,
                'name': name or vid,
                'nameZh': name_zh or name or vid,
                'model': model,
                'installed': bool(installed),
                'assetId': asset_id,
            })

        if capability == 'speech-output':
            model = current_model or 'umeko-local-tts'
            installed_list = (provider.get('speechVoiceLists') or {}).get(model) or []
            catalog_list = (provider.get('speechVoices') or {}).get(model) or []
            for row in installed_list:
                vid = row.get('id', '')
                if not vid:
                    continue
                asset_id = '' if vid.startswith('clone_') else 'tts-' + vid.replace('_', '-')
                is_ready = vid.startswith('clone_') or not lc_rows or lc_rows.get(asset_id, {}).get('state') in ('installed', 'bundled')
                add_voice(vid, row.get('name', vid), row.get('nameZh', row.get('name', vid)), model,
                          installed=is_ready, asset_id='' if is_ready else asset_id)
            for row in catalog_list:
                vid = row.get('id', '')
                if not vid:
                    continue
                asset_id = '' if vid.startswith('clone_') else 'tts-' + vid.replace('_', '-')
                is_ready = vid.startswith('clone_') or (bool(lc_rows) and lc_rows.get(asset_id, {}).get('state') in ('installed', 'bundled'))
                add_voice(vid, row.get('name', vid), row.get('nameZh', row.get('name', vid)), model,
                          installed=is_ready, asset_id='' if is_ready else asset_id)
            for aid, arow in lc_rows.items():
                if arow.get('capability') == 'speech-output' and arow.get('kind') == 'weights' and aid.startswith('tts-') and aid != 'tts-shared':
                    vid = aid.removeprefix('tts-').replace('-', '_')
                    names = arow.get('names') or [vid, vid]
                    is_ready = arow.get('state') in ('installed', 'bundled')
                    add_voice(vid, names[1] if len(names) > 1 else names[0], names[0], model,
                              installed=is_ready, asset_id='' if is_ready else aid)
        elif capability == 'speech-qwen3':
            all_voices = speech_voices(provider)
            custom_ready = not lc_rows or lc_rows.get('qwen3-tts-custom', {}).get('state') in ('installed', 'bundled')
            for row in all_voices.get('qwen3-tts-0.6b-customvoice', []):
                add_voice(row.get('id', ''), row.get('name', ''), row.get('nameZh', ''),
                          'qwen3-tts-0.6b-customvoice', installed=custom_ready,
                          asset_id='' if custom_ready else 'qwen3-tts-custom')
            base_ready = not lc_rows or lc_rows.get('qwen3-tts-base', {}).get('state') in ('installed', 'bundled')
            for row in all_voices.get('qwen3-tts-0.6b-base', []):
                add_voice(row.get('id', ''), row.get('name', ''), row.get('nameZh', ''),
                          'qwen3-tts-0.6b-base', installed=base_ready,
                          asset_id='' if base_ready else 'qwen3-tts-base')
        elif capability == IRODORI_CAPABILITY or is_irodori_provider(provider):
            all_voices = speech_voices(provider)
            target_models = [current_model] if current_model else list(all_voices)
            for m in target_models:
                for row in all_voices.get(m, []):
                    add_voice(row.get('id', ''), row.get('name', ''), row.get('nameZh', ''), m, installed=True)
            if current_voice:
                add_voice(current_voice, current_voice, current_voice, current_model, installed=True)
            if not voices:
                add_voice('default', 'Default voice', '默认音色', current_model, installed=True)
        else:
            # Any third-party speech Provider plugin or OpenAI-compatible speech API provider.
            all_voices = speech_voices(provider)
            target_models = [current_model] if current_model else list(all_voices)
            for m in target_models:
                for row in all_voices.get(m, []):
                    add_voice(row.get('id', ''), row.get('name', ''), row.get('nameZh', ''), m, installed=True)
            if provider.get('pluginId') == IRODORI_TTS:
                add_voice('default', 'Provider default', '供应商默认', current_model)
            if current_voice:
                add_voice(current_voice, current_voice, current_voice, current_model, installed=True)

        voices = [v for v in voices if v['installed']]
        return {
            'ready': active_selected and bool(voices),
            'irodori': is_irodori_provider(provider) and active_selected,
            'qwen3': provider.get('pluginId') == QWEN_TTS and provider.get('api') == 'plugin' and active_selected,
            'configured': bool(provider),
            'capability': capability,
            'providerId': provider.get('id', ''),
            'model': current_model,
            'voice': current_voice,
            'voices': voices,
        }

    def status(self):
        return {**self.recommendations(),
                'externalCompanion': self.external_bridge.status(),
                'speechEngines': [{'id': k, 'name': v, 'builtin': k in BUILTINS} for k, v in self._engines.names.items()],
                'umekoSpeech': self._umeko_speech_info(),
                'speechPending': self._speech_synth_active is not None,
                'config': self.config, 'state': self.state, 'appearances': self.appearances, 'visible': self.visible,
                'persona': self._config['personas'].get(self._config['appearance'], self._packs.get(self._config['appearance'], {}).get('persona', '')),
                'soulPresets': persona_presets_meta(),
                'assistant': self.assistant.status() if self.assistant else {},
                'reminders': self.reminders.summary(), 'reminderSelection': self.reminderSelection,
                **self.reminders.time_info()}

    @Property('QVariantList', notify=changed)
    def reminderItems(self):
        try:
            return self.reminders.handle('listItems', {})['items']
        except (ValueError, OSError):
            return []

    @Property('QVariantList', notify=reminderCardChanged)
    def reminderCard(self):
        return copy.deepcopy(self._reminder_card)

    @Property('QVariantMap', notify=changed)
    def reminderSelection(self):
        return dict(self._reminder_selection)

    def _reminders_changed(self):
        card=self.reminders.unread_alerts() if self.visible and self._config['reminderNotificationsEnabled'] else []
        if card != self._reminder_card:
            self._reminder_card=card;self.reminderCardChanged.emit()
        self.changed.emit()

    def _present_reminders(self, items):
        if not self.visible or not self._config['reminderNotificationsEnabled']:
            return
        current = {item['id']: item for item in self._reminder_card}
        current.update({item['id']: item for item in items})
        self._reminder_card = list(current.values())
        self.reminderCardChanged.emit()
        self.reminderPresented.emit(copy.deepcopy(items))

    @Slot()
    def openPersonaManager(self):
        self.personaManagerRequested.emit()

    @Property('QVariantMap', notify=soulChanged)
    def soulState(self):
        return self.assistant.soul_snapshot() if self.assistant else {'enabled': False, 'degraded': True, 'state': {}, 'memories': [], 'thoughts': [], 'diary': []}

    @Slot(str, 'QVariantMap', result='QVariantMap')
    def soulAction(self, action, arguments):
        if not self.assistant:
            return {'ok': False, 'error': '桌宠助手尚未就绪'}
        try:
            args = dict(arguments) if isinstance(arguments, dict) else {}
            if action == 'snapshot':
                return {'ok': True, 'result': self.assistant.soul_snapshot()}
            if action == 'update':
                return {'ok': True, 'result': self.assistant.soul_update(args)}
            if action == 'reset':
                return {'ok': True, 'result': self.assistant.soul_update({'reset_all': True, 'keep_soul_on_reset': bool(args.get('keepSoul', True))})}
            if action == 'save_hook':
                return {'ok': True, 'result': self.assistant.save_time_hook(args)}
            if action == 'toggle_hook':
                return {'ok': True, 'result': self.assistant.toggle_time_hook(str(args.get('id', '')), bool(args.get('enabled', True)))}
            if action == 'delete_hook':
                return {'ok': True, 'result': self.assistant.delete_time_hook(str(args.get('id', '')))}
            if action == 'reset_hooks':
                return {'ok': True, 'result': self.assistant.reset_time_hooks()}
            if action == 'test_hook':
                return self.assistant.test_time_hook(str(args.get('id', '')))
            if action == 'run_sleep':
                return self.assistant.trigger_sleep_consolidation(manual=True)
            return {'ok': False, 'error': '未知的人格管理操作'}
        except (ValueError, OSError) as error:
            return {'ok': False, 'error': str(error)}

    @Slot(str, bool)
    def openReminders(self, identifier, create):
        if not create:self.reminders.mark_viewed(identifier)
        self._reminder_selection = {'id': identifier, 'create': create,
                                    'serial': self._reminder_selection['serial'] + 1}
        self.changed.emit()
        self.remindersRequested.emit()

    @Slot()
    def dismissReminders(self):
        if self._reminder_card:
            self._reminder_card = []
            self.reminderCardChanged.emit()

    @Slot(str, int)
    def completeReminder(self, identifier, revision):
        try:
            item = self.reminders.handle('getItem', {'id': identifier})['item']
            if item['revision'] == revision:
                self.reminders.handle('completeItem', {'id': identifier})
            else:
                self._reminders_changed()
        except (ValueError, OSError) as error:
            self.last_error = str(error)
            self.changed.emit()

    @Slot(str)
    def interact(self, kind):
        now = time.monotonic()
        if not self.running:
            return
        pack = self.externalActive or self.active_voice_pack()
        if pack:
            cooldowns = {
                'hover': self.HOVER_COOLDOWN_SEC,
                'tap': self.TAP_COOLDOWN_SEC,
                'drag': .4,
            }
            cooldown = cooldowns.get(kind, .4)
            if now - self._interaction_times.get(kind, -float('inf')) < cooldown:
                return
            self._interaction_times[kind] = now
        elif kind == self._last_interaction_kind and now - self._last_interaction < .4:
            return
        self._last_interaction = now
        self._last_interaction_kind = kind
        if kind in ('tap', 'drag') and getattr(self, 'assistant', None) is not None:
            self.assistant.mark_user_activity()
        if self._rare_idle:
            self._rare_idle = False
            self.changed.emit()
        if not pack:
            self._speak(kind)
            if kind in ('tap', 'hover', 'drag'):
                self.voice_bridge.event(kind)
        elif kind == 'hover':
            # Hover voice is ambient and must not snap the motion state to waiting.
            self.play_event(kind, auto=True)
            return
        elif kind == 'tap':
            self.play_event(kind, interrupt=True)
        elif kind == 'drag':
            # Drag return is announced once from notifyDragReturn after a clean drop.
            pass
        if kind in ('tap', 'drag') or (not pack and kind == 'hover' and self.motion.target == 'idle'):
            self.motion.interact('done' if kind == 'tap' else 'waiting', self._config['minimumStateMs'] / 1000)
            if self.motion.step(self._config['minimumStateMs'] / 1000, self._config['paused']):
                self.changed.emit()

    @Slot()
    def notifyDragReturn(self):
        pack = self.event_voice_pack()
        if not pack and not self.externalActive:
            self.voice_bridge.notify_drag_return()
            return
        now = time.monotonic()
        if now - self._interaction_times.get('drag_return', -float('inf')) < self.DRAG_RETURN_COOLDOWN_SEC:
            return
        self._interaction_times['drag_return'] = now
        self.play_event('interact_drag_return', interrupt=True)

    @Slot()
    def idleCycle(self):
        if self._config.get('appearance') == 'yanami' and self._skeleton:
            return
        rare = self._packs.get(self._config['appearance'], {}).get('rareIdle')
        if (not self.visible or self._config['paused'] or self.motion.state != 'idle'
                or self.motion.target != 'idle' or self.motion.interaction or not rare):
            return
        previous = self._rare_idle
        self._rare_idle = random.random() < .005
        if previous or self._rare_idle:
            if not self.active_voice_pack():
                self.reaction.emit(rare['line'] if self._rare_idle else '')
            self.changed.emit()

    def _speak(self, kind):
        if kind in ('tap', 'hover', 'drag') and self._config.get('appearance') == 'yanami' and self._skeleton:
            return
        if kind in ('tap', 'hover', 'drag') and self.assistant.soul_enabled:
            st = (self.assistant.soul_snapshot().get('state') or {})
            if ((st.get('disgust_turns') or 0) > 0 or (st.get('upset_turns') or 0) > 0
                    or (st.get('mood') if isinstance(st.get('mood'), (int, float)) else 76) <= 48
                    or st.get('last_emotion') in ('disgust', 'pout', 'worry')):
                return
        pack = self._packs.get(self._config['appearance'], {})
        lines = pack.get('dialogue', {}).get(kind, [])
        if lines:
            self.reaction.emit(random.choice(lines))

    @Slot(str, 'QVariantMap', result='QVariantMap')
    def ui(self, method, arguments):
        try:
            return {'ok': True, 'result': self.handle(method, arguments)}
        except (ValueError, OSError) as error:
            self.last_error = str(error)
            self.changed.emit()
            return {'ok': False, 'error': str(error)}

    def configure_external_companion(self, args):
        self.external_bridge.configure_ui(args)
        return self.status()

    def handle(self, method, args):
        if method == 'configureExternalCompanion':
            return self.configure_external_companion(args)
        if method=='resolveReminderTime':return self.reminders.resolve_local_time(args)
        if method=='clearCompleted':return self.reminders.handle(method,args)
        if method == 'installSpeechPlugin':
            url = QUrl(args.get('path', ''))
            if not url.isLocalFile() or args.get('trusted') is not True:
                raise ValueError('请确认信任此本地语音插件')
            key = self._engines.install(Path(url.toLocalFile()))
            return self.configure({'speechEngine': key})
        if method == 'removeSpeechPlugin':
            key = self._config['speechEngine']
            if key not in BUILTINS:
                self.configure({'speechEngine': 'bibibobo'})
                self._engines.remove(key)
            return self.status()
        if method == 'selectUmekoVoice':
            info = self._umeko_speech_info()
            voice_id = str((args or {}).get('voice') or '').strip()
            model_id = str((args or {}).get('model') or info.get('model') or '').strip()
            chosen = next((v for v in info['voices'] if v['id'] == voice_id and (not model_id or v['model'] == model_id)), None)
            if not chosen:
                raise ValueError('所选音色不可用')
            if not self.b.saveMultimodalSettings(json.dumps({'speech': {
                'providerId': info['providerId'],
                'model': chosen['model'],
                'voice': chosen['id'],
                'toolEnabled': True,
            }})):
                raise ValueError('音色切换失败')
            if self._config.get('speechVoiceMode') == 'off':
                self.configure({'speechVoiceMode': 'default_beep'})
            return self.status()
        if method == 'previewSpeech':
            if args:
                settings = self._speech_settings(args)
                if not self._umeko_speech_info().get('qwen3') or self._config['speechEngine'] != 'umeko':
                    raise ValueError('请先启用 Qwen3 语音合成')
                if not self._uses_async_tts():
                    raise ValueError('请先显示桌宠并启用合成语音')
                if self.awaitingSpeech() or (self._speech_playing and not self._speech_audio_done):
                    raise ValueError('正在说话，请稍后再试听')
                sample = QWEN_SAMPLES.get(settings['speechLanguage'], QWEN_SAMPLES['chinese'])
                self.enqueue_assistant_bubbles([sample], preview=settings)
                return self.status()
            if self.event_voice_pack():
                self.play_event('boot', caption=True)
            elif self.visible and self._config['speechSoundEnabled'] and self._config['speechVoiceMode'] != 'off':
                self.enqueue_assistant_speech('你好，我是桌面伴侣。')
            return self.status()
        if method == 'exportPetSkill':
            return self.export_pet_skill(args.get('path', ''))
        specification=self.manager.entries[ID].get('agent',{}).get('methods',{}).get(method)
        if not specification or not isinstance(args,dict):
            raise ValueError('未知的桌宠方法或无效参数，请读取 widgets.docs')
        if method in ('listItems', 'getItem', 'createItem', 'updateItem', 'completeItem', 'deleteItem'):
            return self.reminders.handle(method, args)
        schema=specification['parameters']
        if args.keys()-schema.get('properties',{}).keys() or any(key not in args for key in schema.get('required',[])):
            raise ValueError('桌宠方法参数缺失或包含未知字段')
        for key,value in args.items():
            spec=schema['properties'][key]
            if spec['type']=='string' and (not isinstance(value,str) or len(value)>spec.get('maxLength',65536)) or 'enum' in spec and value not in spec['enum']:
                raise ValueError('桌宠方法参数无效：'+key)
        if method in ('status', 'appearances'):
            return self.status() if method == 'status' else {'appearances': self.appearances}
        if method == 'configure':
            return self.configure(args)
        if method == 'setPersona':
            identifier = args.get('id')
            if identifier not in self._packs: raise ValueError('形象不存在')
            if 'reset' in args and type(args['reset']) is not bool: raise ValueError('reset 必须是布尔值')
            personas = dict(self._config['personas'])
            if args.get('reset'): personas.pop(identifier, None)
            else: personas[identifier] = args.get('persona', '').strip()
            return self.configure({'personas': personas})
        if method == 'show':
            return self.configure({'visible': True})
        if method == 'hide':
            return self.configure({'visible': False})
        if method == 'interact':
            self.interact(args.get('kind', 'tap'))
            return self.status()
        if method == 'openSkinCatalog':
            self.openSkinCatalog(args.get('scope', 'pet'))
            return self.status()
        if method == 'recommendedAppearances':
            identifier = args.get('previewId')
            if (identifier in self._entries and identifier not in self._preview_requests
                    and not self.closed and not self.recommendedLoading):
                self._preview_requests.add(identifier)
                self._catalog_worker.submit(self._load_preview, self._entries[identifier], self._refresh_cancel)
            return self.recommendations()
        if method == 'refreshRecommendedAppearances':
            self.refreshSkinCatalog()
            return self.status()
        if method == 'cancelRecommendedInstall':
            self.cancelSkinInstall()
            return self.status()
        if method == 'installRecommendedAppearance':
            self.installSkin('pet', args['id'])
            return self.status()
        if method == 'importAppearance':
            return self.begin_import(args.get('path', ''))
        if method == 'selectAppearance':
            return self.configure({'appearance': args.get('id')})
        if method == 'removeAppearance':
            identifier = args.get('id')
            if self._removing or self.importing or identifier not in self._packs or self._packs[identifier]['builtin']:
                raise ValueError('不能删除内置形象，或形象正在导入')
            patch = {}
            if identifier in self._config['personas']:
                patch['personas'] = {k:v for k,v in self._config['personas'].items() if k != identifier}
            if self._config['appearance'] == identifier: patch['appearance'] = 'yanami'
            folder = self._packs[identifier]['directory']
            self._removing = True
            try:
                if patch:
                    self.configure(patch)
                self._detach_pack(folder)
                self.load_packs(identifier)
            finally:
                self._removing = False
            self.changed.emit()
            return self.status()
        if method == 'resetPosition':
            self.resetPositionRequested.emit()
            self.savePosition(-1, -1)
            return self.status()
        if method == 'openPersonaManager':
            self.personaManagerRequested.emit()
            return self.status()
        raise ValueError('未知的桌宠方法，请读取 widgets.docs')

    def export_pet_skill(self, source_url: str):
        from PySide6.QtCore import QIODevice, QSaveFile
        import zipfile
        name = 'create-umeko-pet.zip'
        url = QUrl(source_url)
        target = url.toLocalFile() if url.isLocalFile() else source_url
        if not isinstance(target, str) or not target.strip():
            raise ValueError('请选择本机保存位置')
        prebuilt = next((folder / name for folder in (self.b.root / 'provider-resources', self.b.root / 'build/provider-resources') if (folder / name).is_file()), None)
        skill_dir = self.b.root / 'character_dev' / 'skills' / 'create-umeko-pet'
        if prebuilt is not None:
            data = prebuilt.read_bytes()
        elif skill_dir.is_dir():
            import io
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, 'w', zipfile.ZIP_DEFLATED) as zf:
                for p in sorted(skill_dir.rglob('*')):
                    if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc':
                        zf.write(p, (Path('create-umeko-pet') / p.relative_to(skill_dir)).as_posix())
            data = buf.getvalue()
        else:
            raise ValueError('伴侣制作 Skill 不可用，请重新构建开发资源')
        output = QSaveFile(target)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly) or output.write(data) != len(data) or not output.commit():
            raise OSError('无法导出伴侣制作 Skill')
        self.b.toast.emit('伴侣制作 Skill 已导出')
        return {'ok': True, 'path': target}

    def _installed_character_ids(self):
        packs_fn = getattr(self.b, '_characterPacks', None)
        if not callable(packs_fn):
            return set()
        try:
            return {row['id'] for row in packs_fn(False) if isinstance(row, dict) and row.get('id')}
        except Exception:
            return set()

    def _active_character_id(self):
        data = getattr(getattr(self.b, 'store', None), 'data', None)
        return data.get('character', 'yanami') if isinstance(data, dict) else 'yanami'

    @Property('QVariantMap', notify=skinCatalogChanged)
    def skinCatalogState(self):
        active_repo = self.catalog.active_repository()
        active_pet_id = self._config.get('appearance', 'yanami')
        installed_chars = self._installed_character_ids()
        active_char_id = self._active_character_id()
        pets = [
            {**row, 'installed': row['id'] in self._packs, 'active': row['id'] == active_pet_id}
            for row in self.recommendedCatalog
        ]
        chars = [
            {**row, 'installed': row['id'] in installed_chars, 'active': row['id'] == active_char_id}
            for row in self.recommendedCharacters
        ]
        return {
            'repositories': self.catalog.repositories(),
            'activeRepoId': active_repo['id'],
            'activeRepo': active_repo,
            'loading': self.recommendedLoading,
            'error': self.recommendedError,
            'status': self.recommendedStatus,
            'progressText': self.recommendedProgressText,
            'progressPercent': self.recommendedProgressPercent,
            'repoBusy': self._repo_busy,
            'repoError': self._repo_error,
            'categories': list(self.recommendedCategories),
            'collections': list(self.recommendedCollections),
            'pets': pets,
            'mainCharacters': chars,
            'previews': dict(self.recommendedPreviews),
            'installingId': self.recommendedInstallingId,
            'installingKind': self.recommendedInstallingKind,
            'installingKey': f'{self.recommendedInstallingKind}:{self.recommendedInstallingId}' if self.recommendedInstallingId else '',
            'importing': self.importing,
        }

    def recommendations(self):
        active_repo = self.catalog.active_repository()
        return dict(recommendedCategories=self.recommendedCategories,
                    recommendedCollections=self.recommendedCollections,
                    recommendedPreviews=self.recommendedPreviews,
                    recommendedCatalog=self.recommendedCatalog,
                    recommendedCharacters=self.recommendedCharacters,
                    recommendedLoading=self.recommendedLoading,
                    recommendedError=self.recommendedError,
                    recommendedInstallingId=self.recommendedInstallingId,
                    recommendedInstallingKind=self.recommendedInstallingKind,
                    recommendedImportId=self.recommendedImportId,
                    recommendedStatus=self.recommendedStatus,
                    recommendedProgressText=self.recommendedProgressText,
                    recommendedProgressPercent=self.recommendedProgressPercent,
                    activeSkinRepository=active_repo,
                    skinRepositories=self.catalog.repositories())

    @Slot(str)
    def openSkinCatalog(self, scope='pet'):
        clean = 'character' if scope == 'character' else 'pet'
        self.skinCatalogRequested.emit(clean)

    @Slot()
    def refreshSkinCatalog(self):
        if self.recommendedLoading or self.closed or self.recommendedInstallingId:
            return
        self._refresh_cancel.set()
        self._refresh_cancel = Event()
        self.recommendedLoading = True
        self.recommendedStatus = ''
        self.recommendedError = ''
        self.recommendedProgressText = ''
        self.recommendedProgressPercent = -1
        self._catalog_progress_cancel = self._refresh_cancel
        self.skinCatalogChanged.emit()
        repo = self.catalog.active_repository()
        self._catalog_worker.submit(self._refresh_catalog, self._refresh_cancel, repo['id'])

    @Slot(str, str)
    def installSkin(self, kind, identifier):
        kind = 'character' if kind == 'character' else 'pet'
        if self.closed or self.importing:
            raise ValueError('无法安装该形象')
        if kind == 'pet':
            if identifier not in self._entries:
                raise ValueError('无法安装该形象')
            target = self.pack_directory / identifier
            if identifier in BUILTIN_APPEARANCES or identifier in self._packs or target.exists() or target.is_symlink():
                raise ValueError('已安装')
            row = self._entries[identifier]
            repo_id = self.catalog.active_repository()['id']
            self._install_cancel = Event()
            self.recommendedInstallingId = identifier
            self.recommendedInstallingKind = 'pet'
            self.recommendedImportId = uuid.uuid4().hex
            self.recommendedStatus = '正在安装 ' + row.get('name', identifier) + '…'
            self.recommendedProgressText = self.recommendedStatus
            self.recommendedProgressPercent = -1
            self._catalog_progress_cancel = self._install_cancel
            self.importing = True
            report = self._catalog_progress_report(self._install_cancel)
            self._future = self._executor.submit(
                self.catalog.install, row, self._install_cancel, repo_id,
                report, report)
            self._future.add_done_callback(self._install_done)
            self.changed.emit()
            return
        if identifier not in self._character_entries:
            raise ValueError('无法安装该形象')
        installed = self._installed_character_ids()
        characters_dir = self.b.store.directory / 'characters'
        target = characters_dir / identifier
        if identifier in BUILTIN_CHARACTERS or identifier in installed or target.exists() or target.is_symlink():
            raise ValueError('已安装')
        row = self._character_entries[identifier]
        repo_id = self.catalog.active_repository()['id']
        self._install_cancel = Event()
        self.recommendedInstallingId = identifier
        self.recommendedInstallingKind = 'character'
        self.recommendedImportId = uuid.uuid4().hex
        self.recommendedStatus = '正在安装 ' + row.get('name', identifier) + '…'
        self.recommendedProgressText = self.recommendedStatus
        self.recommendedProgressPercent = -1
        self._catalog_progress_cancel = self._install_cancel
        self.importing = True
        report = self._catalog_progress_report(self._install_cancel)
        self._future = self._executor.submit(
            self.catalog.stage_character, row, self._install_cancel, characters_dir, repo_id,
            report, report
        )
        self._future.add_done_callback(self._install_done)
        self.changed.emit()

    @Slot()
    def cancelSkinInstall(self):
        if self.recommendedInstallingId and not self._install_cancel.is_set():
            self._install_cancel.set()
            self._future.add_done_callback(self._cancel_done)

    @Slot(str, str, result=bool)
    def activateSkin(self, kind, identifier):
        if kind == 'character':
            select_fn = getattr(self.b, 'selectCharacter', None)
            ok = bool(select_fn(identifier)) if callable(select_fn) else False
            if ok:
                self.skinCatalogChanged.emit()
            return ok
        if identifier not in self._packs:
            return False
        self.configure({'appearance': identifier})
        self.skinCatalogChanged.emit()
        return True

    @Slot(str)
    def selectSkinRepository(self, repo_id):
        if self.closed or self.recommendedInstallingId or self._repo_busy:
            return
        try:
            self.catalog.select_repository(repo_id)
        except ValueError as exc:
            self._repo_error = str(exc)
            self.skinCatalogChanged.emit()
            return
        self._repo_error = ''
        self._refresh_cancel.set()
        self._refresh_cancel = Event()
        self.recommendedCatalog = []
        self.recommendedCharacters = []
        self.recommendedCategories = []
        self.recommendedCollections = []
        self.recommendedPreviews = {}
        self._entries = {}
        self._character_entries = {}
        self.recommendedLoading = True
        self.recommendedStatus = ''
        self.recommendedError = ''
        self.recommendedProgressText = ''
        self.recommendedProgressPercent = -1
        self._catalog_progress_cancel = self._refresh_cancel
        self.skinCatalogChanged.emit()
        self._catalog_worker.submit(self._refresh_catalog, self._refresh_cancel, repo_id)

    @Slot(str, str)
    def addSkinRepository(self, name, url):
        if self.closed or self._repo_busy or self.recommendedInstallingId:
            return
        self._repo_busy = True
        self._repo_error = ''
        self._repo_cancel.set()
        self._repo_cancel = Event()
        cancel = self._repo_cancel
        self._catalog_progress_cancel = cancel
        self.recommendedProgressText = ''
        self.recommendedProgressPercent = -1
        self.skinCatalogChanged.emit()

        def worker():
            try:
                report = self._catalog_progress_report(cancel)
                spec, parsed = self.catalog.add_repository(
                    url, name, cancel, progress=report, progress_detail=report)
                return ('add', cancel, spec, parsed, '')
            except Exception as exc:
                return ('add', cancel, None, None, str(exc) or '皮肤仓库校验失败')

        future = self._catalog_worker.submit(worker)

        def done(fut):
            if self.closed or cancel.is_set():
                return
            try:
                payload = fut.result()
            except Exception as exc:
                payload = ('add', cancel, None, None, str(exc) or '皮肤仓库校验失败')
            with suppress(RuntimeError):
                self.repoOpFinished.emit(payload)

        future.add_done_callback(done)

    @Slot(str)
    def removeSkinRepository(self, repo_id):
        if self.closed or self._repo_busy or self.recommendedInstallingId:
            return
        try:
            active = self.catalog.remove_repository(repo_id)
        except ValueError as exc:
            self._repo_error = str(exc)
            self.skinCatalogChanged.emit()
            return
        self._repo_error = ''
        self.selectSkinRepository(active['id'])

    @Slot()
    def clearSkinRepoError(self):
        if self._repo_error:
            self._repo_error = ''
            self.skinCatalogChanged.emit()

    def _repo_op_finished(self, payload):
        _, cancel, spec, parsed, err = payload
        if self.closed or cancel.is_set():
            return
        self._repo_busy = False
        if self._catalog_progress_cancel is cancel:
            self.recommendedProgressText = ''
            self.recommendedProgressPercent = -1
            self._catalog_progress_cancel = None
        if err or not spec or not parsed:
            self._repo_error = err or '皮肤仓库校验失败'
            self.skinCatalogChanged.emit()
            return
        self._repo_error = ''
        self._refresh_cancel.set()
        self._refresh_cancel = Event()
        self._catalog_progress_cancel = self._refresh_cancel
        self._apply_catalog_payload(self._refresh_cancel, parsed, False, spec)

    def _catalog_progress_report(self, cancel):
        def report(text='', percent=-1):
            if isinstance(text, dict):
                percent = text.get('percent', -1)
                text = text.get('stage_text', '')
            try:
                percent = int(percent)
            except (TypeError, ValueError):
                percent = -1
            self._queue_catalog_progress(cancel, str(text), percent)
        return report

    def _queue_catalog_progress(self, cancel, text, percent=-1):
        with self._catalog_progress_lock:
            notify = self._catalog_progress_pending is None
            self._catalog_progress_pending = (cancel, text, percent)
        if notify:
            try:
                self.catalogProgressUpdated.emit()
            except RuntimeError:
                pass

    def _catalog_progress_flushed(self):
        with self._catalog_progress_lock:
            payload = self._catalog_progress_pending
            self._catalog_progress_pending = None
        if not payload:
            return
        cancel, text, percent = payload
        if self.closed or cancel is not self._catalog_progress_cancel or cancel.is_set():
            return
        self.recommendedProgressText = str(text)
        self.recommendedProgressPercent = max(-1, min(100, int(percent)))
        self.skinCatalogChanged.emit()

    def _refresh_catalog(self, cancel, repo_id=None):
        report = self._catalog_progress_report(cancel)
        try:
            if hasattr(self.catalog, 'refresh_unified'):
                parsed, offline, repo = self.catalog.refresh_unified(
                    cancel, repo_id, progress=report, progress_detail=report)
                payload = (cancel, parsed, offline, repo)
            else:
                rows, categories, offline = self.catalog.refresh(
                    cancel, progress=report, progress_detail=report)
                payload = (cancel, {'pets': rows, 'mainCharacters': [], 'categories': categories, 'collections': []}, offline, None)
        except Exception:
            payload = (cancel, None, False, None)
        if self.closed or cancel.is_set():
            return
        try:
            self.catalogUpdated.emit(payload)
        except RuntimeError:
            pass

    def _load_preview(self, row, cancel, repo_id=None):
        if self.closed or cancel.is_set():
            return
        try:
            report = self._catalog_progress_report(cancel)
            url = self.catalog.preview(row, cancel, repo_id, progress=report,
                                       progress_detail=report) if repo_id else self.catalog.preview(
                                           row, cancel, progress=report,
                                           progress_detail=report)
        except (ValueError, OSError, RuntimeError):
            return
        finally:
            self._queue_catalog_progress(cancel, '', -1)
        if self.closed or cancel.is_set():
            return
        try:
            key = f"{row.get('kind', 'pet')}:{row['id']}"
            self.catalogUpdated.emit((cancel, key, row['id'], url))
        except RuntimeError:
            pass

    def _load_previews_batch(self, rows, cancel, repo_id):
        if self.closed or cancel.is_set():
            return
        try:
            report = self._catalog_progress_report(cancel)
            urls = self.catalog.fetch_previews_batch(
                rows, cancel, repo_id, progress=report, progress_detail=report)
        except Exception:
            return
        finally:
            self._queue_catalog_progress(cancel, '', -1)
        if self.closed or cancel.is_set():
            return
        for key, url in urls.items():
            bare = key.split(':', 1)[1] if ':' in key else key
            try:
                self.catalogUpdated.emit((cancel, key, bare, url))
            except RuntimeError:
                break

    def _apply_catalog_payload(self, cancel, parsed, offline, repo):
        self.recommendedLoading = False
        if self._catalog_progress_cancel is cancel:
            self.recommendedProgressText = ''
            self.recommendedProgressPercent = -1
        if parsed is None:
            self.recommendedError = '推荐目录加载失败'
            self.skinCatalogChanged.emit()
            return
        self.recommendedError = '无法更新，正在显示缓存目录' if offline else ''
        self.recommendedCategories = list(parsed.get('categories', []))
        self.recommendedCollections = list(parsed.get('collections', []))
        self.recommendedPreviews = {}
        pet_rows = list(parsed.get('pets', []))
        char_rows = list(parsed.get('mainCharacters', []))
        self._entries = {r['id']: r for r in pet_rows}
        self._character_entries = {r['id']: r for r in char_rows}
        fields = ('id', 'kind', 'name', 'englishName', 'category', 'collection', 'skinFormat', 'format', 'tags', 'description', 'version', 'bytes')
        self.recommendedCatalog = [{k: r.get(k, [] if k == 'tags' else '') for k in fields} for r in pet_rows]
        self.recommendedCharacters = [{k: r.get(k, [] if k == 'tags' else '') for k in fields} for r in char_rows]
        self._preview_requests = set(self._entries)
        self.skinCatalogChanged.emit()
        all_rows = [*pet_rows, *char_rows]
        repo_id = repo['id'] if isinstance(repo, dict) else self.catalog.active_repository()['id']
        if isinstance(repo, dict) and repo.get('transport') == 'git':
            self._catalog_worker.submit(self._load_previews_batch, all_rows, cancel, repo_id)
        else:
            for row in all_rows:
                self._catalog_worker.submit(self._load_preview, row, cancel, repo_id)

    def _catalog_updated(self, update):
        cancel, first, second, third = update
        if self.closed or cancel.is_set():
            return
        if isinstance(first, str):
            self.recommendedPreviews[first] = third
            if first.startswith('pet:') and second:
                self.recommendedPreviews[second] = third
            self.skinCatalogChanged.emit()
            return
        self._apply_catalog_payload(cancel, first, second, third)

    def _install_done(self, future):
        if self.closed or self._install_cancel.is_set():
            return
        try:
            self.catalogFinished.emit(future)
        except RuntimeError:
            pass

    def _cancel_done(self, future):
        # Cancellation suppresses the worker signal. Finish on the GUI thread
        # after the worker has released its files, including a late commit.
        if not self.closed:
            try:
                QTimer.singleShot(0, self, lambda: self._catalog_finished(future))
            except RuntimeError:
                pass

    def _catalog_finished(self, future):
        if self.closed or self._future is not future or not self.recommendedInstallingId:
            return
        exc = None if future.cancelled() else future.exception()
        success = not future.cancelled() and exc is None
        kind = self.recommendedInstallingKind or 'pet'
        if kind == 'character' and success:
            staged_zip = None
            try:
                staged_zip = future.result()
                install_fn = getattr(self.b, 'installVerifiedCharacter', None)
                if callable(install_fn):
                    success = bool(install_fn(str(staged_zip), select=False))
                else:
                    success = bool(self.b.importCharacter(str(staged_zip)))
                if not success:
                    exc = OSError('Commit failed')
            except Exception as commit_exc:
                success = False
                exc = commit_exc
            finally:
                if staged_zip is not None:
                    shutil.rmtree(Path(staged_zip).parent, ignore_errors=True)
        if not success and not self._install_cancel.is_set():
            failed_id = self.recommendedInstallingId
            if not re.fullmatch('[a-z][a-z0-9-]{0,47}', failed_id):
                failed_id = 'unknown'
            err_kind = type(exc).__name__ if exc is not None else 'CancelledError'
            if not re.fullmatch('[A-Za-z_][A-Za-z_0-9]{0,63}', err_kind):
                err_kind = 'Exception'
            reason = f'{err_kind}: {safe_reason(exc)}'[:200]
            logging.getLogger(__name__).warning('Recommended pet install failed (%s): %s', failed_id, reason)
            diagnostics = os.environ.get('UMEKO_DIAGNOSTICS')
            if diagnostics:
                with suppress(OSError, ValueError):
                    with open(diagnostics, 'a', encoding='utf8') as stream:
                        stream.write(f'RECOMMENDED_PET_INSTALL_FAILED:{failed_id}:{reason}\n')
        installed_id = self.recommendedInstallingId
        self.importing = False
        self.recommendedInstallingId = self.recommendedInstallingKind = self.recommendedImportId = ''
        self.recommendedStatus = ('安装成功' if success else
                                  '已取消' if self._install_cancel.is_set() else '下载或校验失败')
        self.recommendedProgressText = ''
        self.recommendedProgressPercent = -1
        self._catalog_progress_cancel = None
        if not self.closed:
            if success and kind == 'pet':
                self.load_packs(installed_id)
                if installed_id in self._voice_packs:
                    try:
                        self.configure({'appearance': installed_id})
                    except ValueError as exc:
                        self.last_error = str(exc)
            self.changed.emit()
            self.skinCatalogChanged.emit()

    def begin_import(self, source):
        if self._removing or self.importing or self.closed:
            raise ValueError('正在导入形象，请稍候')
        url = QUrl(source)
        path = url.toLocalFile() if url.isLocalFile() else source
        if not isinstance(path, str) or not Path(path).expanduser().is_absolute():
            raise ValueError('path 必须是本机绝对路径')
        return self._submit_import(lambda: {'appearance': import_pack(path, self.pack_directory)})

    def _submit_import(self, worker, cancel=None, *, token=None):
        self.importing = True
        self.last_error = ''
        token = self.import_id = token or uuid.uuid4().hex
        self._git_cancel = cancel
        self.import_progress = '准备从 Git 获取形象…' if cancel else ''
        self.import_result = {}
        self._future = self._executor.submit(worker)

        def finish(future):
            try:
                result = {'ok': True, **future.result()}
            except Exception as error:
                result = {'ok': False, 'error': str(error)}
            if self.closed:
                return
            try:self.imported.emit(token, result)
            except RuntimeError:pass  # The application may have exited during validation.
        self._future.add_done_callback(finish)
        self.changed.emit()
        return {'status': 'importing', 'importId': token}

    def finish_import(self, token, result):
        if token != self.import_id:
            return
        self.importing = False
        self.import_id = ''
        self.import_progress = ''
        self.import_result = {'importId': token, **result}
        self._git_cancel = None
        if not self.closed:
            self.last_import_id = token
            self.last_imported_id = result['appearance']['id'] if result['ok'] else ''
            self.last_error = '' if result['ok'] else result['error']
            if result['ok']:
                self.load_packs(self.last_imported_id)
            self.changed.emit()

    @Slot(QWindow, QWindow)
    def prepareWindows(self, pet, composer):
        # Resizing a D3D11 swap chain on a DPI switch can block Qt's GUI
        # thread for a second. Avoid this wait only for the two moving windows.
        from PySide6.QtQuick import QQuickWindow, QSGRendererInterface
        if QQuickWindow.graphicsApi() != QSGRendererInterface.GraphicsApi.Direct3D11:
            return
        for window in (pet, composer):
            surface = window.requestedFormat()
            surface.setSwapInterval(0)
            window.setFormat(surface)

    @Slot(result='QVariantMap')
    def cursorPosition(self):
        # Use screen coordinates: native popup forwarding can remap local
        # mouse events while the pet itself is moving.
        from PySide6.QtGui import QCursor
        point = QCursor.pos()
        return {'x': point.x(), 'y': point.y()}

    @Slot(int, int)
    def savePosition(self, x, y):
        if self.closed:
            return
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            target = self.directory / 'position.json'
            temporary = target.with_suffix('.tmp')
            temporary.write_text(json.dumps({'x': x, 'y': y}), encoding='utf-8')
            temporary.replace(target)
        except OSError:
            self.b.toast.emit('桌宠位置保存失败')

    @Slot(result='QVariantMap')
    def position(self):
        try:
            value = json.loads((self.directory / 'position.json').read_text(encoding='utf-8'))
            if type(value['x']) is int and type(value['y']) is int:
                return value
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {'x': -1, 'y': -1}

    @Slot(int, int, result='QVariantMap')
    def screenBounds(self, x, y):
        from PySide6.QtGui import QGuiApplication
        screens = QGuiApplication.screens()
        if not screens:
            return {'x':0,'y':0,'width':1920,'height':1080}
        def distance(screen):
            area=screen.availableGeometry()
            dx=max(area.left()-x,0,x-area.right())
            dy=max(area.top()-y,0,y-area.bottom())
            return dx*dx+dy*dy
        screen=QGuiApplication.screenAt(QPoint(x,y)) or min(screens,key=distance)
        area=screen.availableGeometry()
        return {'x':area.x(),'y':area.y(),'width':area.width(),'height':area.height()}
