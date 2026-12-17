"""Official application-lifetime Widget: activity companion and local reminders.

Animation sampling never scans transcripts or invokes a model. Long-task briefs
use the separately bounded, application-owned global assistant.
"""
from __future__ import annotations

import copy
import json
import random
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, Property, QTimer, QUrl, Qt, Signal, Slot, QTextBoundaryFinder
from PySide6.QtGui import QWindow

from .pet_atlas import PetAtlas
from .pet_idle_cues import IdleCues
from .pet_input import PetInputMask
from .pet_packs import BUILTIN_APPEARANCES, STATES, import_pack, read_pack
from .pet_soul import DEFAULT_SOUL_PERSONA, persona_preset_ids, persona_presets_meta
from .pet_soul_hooks import validate_hhmm
from .pet_voice import PetVoice

ID = 'desktop-pet'
DEFAULTS = {'visible': True, 'appearance': 'yanami', 'size': 192, 'alwaysOnTop': True,
            'paused': False, 'sampleIntervalMs': 1500, 'minimumStateMs': 3000,
            'reminderNotificationsEnabled': True, 'speechSoundEnabled': True, 'speechPitch': 0,
            'speechIntervalMs': 95, 'speechVoice': 'fish',
            'soulEnabled': False, 'soulPersona': DEFAULT_SOUL_PERSONA, 'soulDnd': False,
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
    changed = Signal()
    reaction = Signal(str)
    idleCueChanged = Signal()
    assistantSpeech = Signal(str)
    assistantModelUnavailable = Signal(bool)
    restoreRequested = Signal()
    settingsRequested = Signal()
    assistantSettingsRequested = Signal()
    remindersRequested = Signal()
    personaManagerRequested = Signal()
    soulChanged = Signal()
    resetPositionRequested = Signal()
    imported = Signal(str, object)
    reminderCardChanged = Signal()
    reminderPresented = Signal(object)
    taskAttachmentsChanged = Signal()

    def __init__(self, manager):
        super().__init__(manager)
        self.manager = manager
        self.assistant = None
        self.b = manager.b
        self.motion = PetMotion()
        self.running = False
        self._rare_idle = False
        self.closed = False
        self.importing = False
        self.last_error = ''
        self._packs = {}
        self._config = dict(DEFAULTS)
        self._voice = PetVoice(self)
        self.atlas = PetAtlas()
        self._idle = IdleCues()
        self._idle_blocked = False
        self._idle_voice = None
        self._pending_voice = ''
        self._last_voice = ''
        self._activity = {'state': 'idle', 'activeChats': 0, 'activeSubagents': 0}
        self._observed = {}
        self._terminal = None
        self._last_interaction = -10.0
        self._last_interaction_kind = ''
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pet-import')
        self._input_mask = PetInputMask(self, self.atlas)
        self._future = None
        self.directory = manager.root / 'state' / ID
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
        self.imported.connect(self.finish_import)
        self.load_packs()
        stored = manager.settings.get('config', {}).get(ID, {})
        if isinstance(stored, dict):
            stored = dict(stored)
            stored.pop('taskCompletionSoundEnabled', None)
            stored.pop('taskCompletionSoundPath', None)
        else:
            stored = {}
        is_new_user = not (
            bool(stored)
            or manager.registry.is_file()
            or (self.b.store.directory / 'global-agents' / 'state.json').is_file()
            or bool(getattr(self.b.store, 'data', {}).get('providers'))
            or bool(getattr(self.b.store, 'data', {}).get('projects'))
        )
        effective_appearance = stored.get('appearance', DEFAULTS['appearance'])
        auto_enable_soul = is_new_user and effective_appearance == 'yanami' and 'soulEnabled' not in stored
        if auto_enable_soul:
            stored['soulEnabled'] = True
        try:
            self.configure(stored, persist=auto_enable_soul)
        except ValueError:
            self.last_error = '桌宠配置或形象不可用，已恢复默认设置'
            self.configure(DEFAULTS, persist=False)

    def load_packs(self):
        self._input_mask.clear()
        assets = self.b.root / 'umeko-plugins' / ID / 'assets'
        # Only the bundled puppet is trusted. Imported ZIPs keep the data-only
        # image contract, including when their metadata has extra fields.
        live_folder = assets / 'yanami' / 'live'
        self._skeleton = self._spine_directory = ''
        try:
            if (live_folder / 'rig.json').is_file() and (live_folder / 'atlas.png').is_file() and (live_folder / 'hit.png').is_file():
                self._skeleton = (live_folder / 'rig.json').read_text(encoding='utf-8')
                self._spine_directory = QUrl.fromLocalFile(str(live_folder)).toString() + '/'
        except (OSError, UnicodeError):
            pass  # Older / incomplete installations can still play the GIFs.
        self._packs = {}
        for path, builtin_flag in [*((assets / name, True) for name in BUILTIN_APPEARANCES), *((p, False) for p in self.pack_directory.glob('*') if p.is_dir() and not p.name.startswith('.'))]:
            try:
                pack = read_pack(path)
                if not builtin_flag and pack['id'] in BUILTIN_APPEARANCES:
                    continue
                self._packs[pack['id']] = {**pack, 'directory': path, 'builtin': builtin_flag}
            except (OSError, ValueError, TypeError):
                continue
        self.atlas.replace(self._active_pack())

    @Property('QVariantMap', notify=changed)
    def config(self):
        return copy.deepcopy(self._config)

    @Slot(result=str)
    def petSkeleton(self):
        return self._skeleton

    @Property(bool, notify=changed)
    def visible(self):
        return self.running and self._config['visible'] and not self.closed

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
        return min(16000, max(nominal, self._voice.reading_ms(text)))

    @Slot(str, result='QVariantList')
    def speechBoundaries(self, text):
        finder = QTextBoundaryFinder(QTextBoundaryFinder.Grapheme, text)
        boundaries = []
        while (offset := finder.toNextBoundary()) != -1:
            boundaries.append(offset)
        return boundaries

    @Slot(str, 'QVariantList', result='QVariantList')
    def speakReply(self, text, boundaries):
        if self.visible and self._config['speechSoundEnabled']:
            return self._voice.play(text, boundaries, self._config['speechVoice'],
                                    self._config['speechPitch'], self._config['speechIntervalMs'])
        return []

    @Slot(result=int)
    def speechElapsedMs(self):
        return self._voice.elapsed()

    @Slot(result=float)
    def speechAmplitude(self):
        return self._voice.amplitude()

    @Slot()
    def stopSpeechSound(self):
        self._voice.stop()

    @Property('QVariantList', notify=changed)
    def appearances(self):
        return [{'id': p['id'], 'name': p['name'], 'builtin': p['builtin']} for p in self._packs.values()]

    def _active_pack(self):
        return self._packs.get(self._config['appearance']) or self._packs.get('yanami', {})

    def _idle_eligible(self):
        if not (self.visible and self.running and not self._idle_blocked and not self._config['paused']
                and not self._config['soulDnd'] and not self._reminder_card and not self._rare_idle
                and self.motion.state == self.motion.target == self._activity['state'] == 'idle'
                and not self.motion.interaction):
            return False
        pool = getattr(getattr(self.b, '_pool', None), 'records', {})
        return not any(getattr(v, 'busy', False) or getattr(v, 'approval', None)
                       for v in (list(pool.values()) or [getattr(self.b, '_view', None)]))

    def _stop_idle_audio(self):
        self._pending_voice = ''
        if self._idle_voice is not None:
            self._idle_voice.stop()

    def _interrupt_idle(self):
        self._stop_idle_audio()
        if self._idle.interrupt():
            self.idleCueChanged.emit()
            self.changed.emit()

    @Property('QVariantMap', notify=idleCueChanged)
    def idleCue(self):
        item = self._idle.cue
        return {} if item is None else {'text':item['text'],'token':item['token'],'actionable':item['kind']=='invite'}

    @Slot(bool)
    def setIdleBlocked(self, blocked):
        if self._idle_blocked != blocked:
            self._idle_blocked = blocked
            if blocked:
                self._interrupt_idle()

    @Slot(str)
    def playIdleVoice(self, token):
        item = self._idle.cue
        if (not item or item['token'] != token or self._last_voice == token
                or not self._idle_eligible() or not self._config['speechSoundEnabled']):
            return
        self._last_voice = token
        if self._idle_voice is None:
            try:
                from PySide6.QtMultimedia import QSoundEffect
                self._idle_voice = QSoundEffect(self)
                self._idle_voice.statusChanged.connect(self._idle_audio_ready)
            except (ImportError, OSError):
                return
        self._stop_idle_audio()
        self._pending_voice = token
        self._idle_voice.setSource(QUrl.fromLocalFile(str(self._active_pack()['directory']/item['audio'])))
        self._idle_audio_ready()

    def _idle_audio_ready(self):
        if not self._pending_voice or self._idle_voice.status() != type(self._idle_voice).Status.Ready:
            return
        item = self._idle.cue or self._idle.action
        if (item and item['token'] == self._pending_voice and item['until'] > time.monotonic()
                and self._idle_eligible() and self._config['speechSoundEnabled']):
            self._idle_voice.play()
        self._pending_voice = ''

    @Slot(str)
    def acceptIdleCue(self, token):
        if self._idle_eligible() and self._idle.accept(token):
            self.idleCueChanged.emit()
            self.changed.emit()

    @Property('QVariantMap', notify=changed)
    def state(self):
        pack = self._packs.get(self._config['appearance']) or self._packs.get('yanami', {})
        use_live_yanami = bool(pack.get('builtin') and pack.get('id') == 'yanami' and self._skeleton)
        rare_active = bool(self._rare_idle and not use_live_yanami and 'rareIdle' in pack)
        asset = pack.get('states', {}).get(self.motion.state) or pack.get('states', {}).get('idle', '')
        if rare_active:
            asset = pack['rareIdle']['image']
        idle_action = self._idle.action if pack.get('idleCues') and self.motion.state == 'idle' else None
        if idle_action is not None:
            asset = idle_action['image']
        source = QUrl.fromLocalFile(str(pack['directory'] / asset)).toString() if asset else ''
        top = pack.get('images', {}).get(asset, {}).get('contentTop', 0)
        top = top if type(top) in (int, float) and 0 <= top <= 1 else 0
        return {'action': self.motion.state, 'source': source, 'animated': pack.get('images', {}).get(asset, {}).get('animated', not rare_active),
                'rareIdle': rare_active, 'idleCueAction': idle_action is not None,
                'spineDirectory': self._spine_directory if use_live_yanami else '',
                'dragAtlas': 'base' in self.atlas.images and 'vertical' in self.atlas.images,
                'eyeAtlas': 'eyes' in self.atlas.images, 'moodAtlas': 'moods' in self.atlas.images,
                'atlasRevision': self.atlas.revision, 'atlasSpecs': self.atlas.specs,
                'contentTop': top,
                'appearance': pack.get('id', 'yanami'), 'name': pack.get('name', ''), 'running': self.running,
                'activity': copy.deepcopy(self._activity), 'importing': self.importing, 'error': self.last_error}

    def start(self):
        if self.running or self.closed:
            return
        self.running = True
        self.timer.start(self._config['sampleIntervalMs'])
        self.sample()
        self._reminders_changed()
        self.changed.emit()
        if self.assistant: self.assistant.reconcile()

    def stop(self):
        self.running = False
        self._interrupt_idle()
        self._voice.stop()
        self._rare_idle = False
        self.reaction.emit('')
        self.dismissReminders()
        self.timer.stop()
        self.changed.emit()
        if self.assistant: self.assistant.reconcile()

    def close(self):
        self.closed = True
        self.stop()
        if self.assistant: self.assistant.close()
        self._input_mask.close()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def configure(self, patch, persist=True):
        if not isinstance(patch, dict) or patch.keys() - DEFAULTS.keys():
            raise ValueError('未知的桌宠配置项')
        value = {**self._config, **patch}
        for name in ('visible', 'alwaysOnTop', 'paused', 'reminderNotificationsEnabled', 'speechSoundEnabled',
                     'soulEnabled', 'soulDnd', 'soulHooksEnabled', 'soulSleepEnabled'):
            if type(value[name]) is not bool:
                raise ValueError(name + ' 必须是布尔值')
        value['soulSleepTime'] = validate_hhmm(value['soulSleepTime'])
        for name, low, high in (('size', 96, 320), ('sampleIntervalMs', 1000, 2000),
                                ('minimumStateMs', 3000, 30000), ('speechPitch', -12, 12), ('speechIntervalMs', 50, 140)):
            if type(value[name]) is not int or not low <= value[name] <= high:
                raise ValueError(f'{name} 必须是 {low}–{high} 的整数')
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
        appearance_changed = value['appearance'] != self._config['appearance']
        if appearance_changed or not value['visible']:
            if self._rare_idle:
                self.reaction.emit('')
            self._rare_idle = False
        if not value['visible'] or not value['speechSoundEnabled']:
            self._voice.stop()
            self._stop_idle_audio()
        if not value['visible'] or value['paused'] or value['soulDnd'] or appearance_changed:
            self._interrupt_idle()
        if appearance_changed:
            self._idle.last_id = None
        previous_soul_persona = self._config.get('soulPersona', DEFAULT_SOUL_PERSONA)
        self._config = value
        if appearance_changed:
            self.atlas.replace(self._active_pack())
            self._input_mask.clear()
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
            self.reaction.emit('')
            changed = True
        changed = self.motion.step(self._config['minimumStateMs'] / 1000, self._config['paused']) or changed
        cues = self._active_pack().get('idleCues')
        if cues and self._idle.step(cues, self._idle_eligible()):
            if not self._idle.cue and not self._idle.action:
                self._stop_idle_audio()
            self.idleCueChanged.emit()
            changed = True
        if announce:
            self._speak(target)
        if changed:
            self.changed.emit()

    def status(self):
        return {'config': self.config, 'state': self.state, 'appearances': self.appearances, 'visible': self.visible,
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
        self._interrupt_idle()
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
        if kind in ('hover', 'tap', 'drag') and self._active_pack().get('idleCues'):
            if kind != 'hover':
                self._interrupt_idle()
            return
        now = time.monotonic()
        if not self.running or kind == self._last_interaction_kind and now - self._last_interaction < .4:
            return
        self._last_interaction = now
        self._last_interaction_kind = kind
        if self._rare_idle:
            self._rare_idle = False
            self.changed.emit()
        self._speak(kind)
        if kind in ('tap', 'hover', 'drag'):
            if kind != 'hover' or self.motion.target == 'idle':
                self.motion.interact('done' if kind == 'tap' else 'waiting', self._config['minimumStateMs'] / 1000)
                if self.motion.step(self._config['minimumStateMs'] / 1000, self._config['paused']):
                    self.changed.emit()

    @Slot()
    def idleCycle(self):
        if ((self._config.get('appearance') == 'yanami' and self._skeleton)
                or self._active_pack().get('idleCues')):
            return
        rare = self._packs.get(self._config['appearance'], {}).get('rareIdle')
        if (not self.visible or self._config['paused'] or self.motion.state != 'idle'
                or self.motion.target != 'idle' or self.motion.interaction or not rare):
            return
        previous = self._rare_idle
        self._rare_idle = random.random() < .005
        if previous or self._rare_idle:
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

    def handle(self, method, args):
        if method=='resolveReminderTime':return self.reminders.resolve_local_time(args)
        if method=='clearCompleted':return self.reminders.handle(method,args)
        if method == 'previewSpeech':
            if self.visible and self._config['speechSoundEnabled']:
                self.assistantSpeech.emit('你好，我是桌面伴侣。')
            return self.status()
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
        if method == 'importAppearance':
            return self.begin_import(args.get('path', ''))
        if method == 'selectAppearance':
            return self.configure({'appearance': args.get('id')})
        if method == 'removeAppearance':
            identifier = args.get('id')
            if self.importing or identifier not in self._packs or self._packs[identifier]['builtin']:
                raise ValueError('不能删除内置形象，或形象正在导入')
            patch = {}
            if identifier in self._config['personas']:
                patch['personas'] = {k:v for k,v in self._config['personas'].items() if k != identifier}
            if self._config['appearance'] == identifier: patch['appearance'] = 'yanami'
            if patch: self.configure(patch)
            import shutil
            shutil.rmtree(self._packs[identifier]['directory'])
            self.load_packs()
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

    def begin_import(self, source):
        if self.importing or self.closed:
            raise ValueError('正在导入形象，请稍候')
        url = QUrl(source)
        path = url.toLocalFile() if url.isLocalFile() else source
        if not isinstance(path, str) or not Path(path).expanduser().is_absolute():
            raise ValueError('path 必须是本机绝对路径')
        self.importing = True
        self.last_error = ''
        token = uuid.uuid4().hex
        self._future = self._executor.submit(import_pack, path, self.pack_directory)
        def finish(future):
            try:
                result = {'ok': True, 'appearance': future.result()}
            except Exception as error:
                result = {'ok': False, 'error': str(error)}
            try:self.imported.emit(token, result)
            except RuntimeError:pass  # The application may have exited during validation.
        self._future.add_done_callback(finish)
        self.changed.emit()
        return {'status': 'importing', 'importId': token}

    def finish_import(self, token, result):
        self.importing = False
        if not self.closed:
            self.last_error = '' if result['ok'] else result['error']
            self.load_packs()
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
