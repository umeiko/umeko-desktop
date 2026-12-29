"""Task-scoped multimodal settings. Only the random handle is sent to the bridge."""
from copy import deepcopy
from dataclasses import dataclass, field
import secrets
import threading

from .multimodal_settings import normalize

SNAPSHOT_PROVIDER_REMOVED = '当前任务使用的本地能力或供应商已移除，请重新安装或在下一次任务中使用新配置。'
_IDENTITY = ('api', 'baseUrl', 'pluginId')
_METADATA = _IDENTITY + ('models', 'generationModelLists', 'imageProtocol', 'presetId', 'imagePromptInstructions',
                         'generationCapabilities', 'generationModels', 'imageModels', 'speechVoices', 'speechVoiceLists')


@dataclass
class _Task:
    record_key: str
    settings: dict
    auxiliary: dict
    metadata: dict
    explicit: dict
    revoked: set = field(default_factory=set)
    voice: str | None = None


class GenerationContextRegistry:
    def __init__(self, store):
        self.store = store
        self._lock = threading.RLock()
        self._tasks = {}

    def create(self, record_key, settings):
        data = self.store.data
        aux = deepcopy(data.get('auxiliaryVision') or {})
        rows = normalize(settings)
        ids = {row.get('providerId') for row in rows.values()}
        ids.add(aux.get('videoProviderId') or aux.get('providerId'))
        metadata = {p['id']: {k: deepcopy(p[k]) for k in _METADATA if k in p}
                    for p in data.get('providers', []) if p.get('id') in ids}
        token = secrets.token_urlsafe(18)
        with self._lock:
            explicit = {kind: frozenset(row) for kind, row in (settings or {}).items() if isinstance(row, dict)}
            self._tasks[token] = _Task(record_key, rows, aux, metadata, explicit)
        return token

    def _task(self, token):
        if not isinstance(token, str) or token not in self._tasks:
            raise ValueError('任务配置已失效')
        return self._tasks[token]

    def resolve(self, context_id, kind):
        row, _ = self._resolve(context_id, kind)
        return row

    def _resolve(self, context_id, kind):
        if context_id is None or context_id == '':
            return None, None
        with self._lock:
            task = self._task(context_id)
            if kind == 'videoUnderstanding':
                row = deepcopy(task.auxiliary)
                pid = row.get('videoProviderId') or row.get('providerId')
            else:
                row = deepcopy(task.settings['audioUnderstanding' if kind == 'understanding' else kind])
                pid = row.get('providerId')
            provider = self._provider(task, pid) if pid else None
            if kind == 'speech' and task.voice is not None:
                row['voice'] = task.voice
            return row, provider

    def _provider(self, task, pid):
        live = next((p for p in self.store.data.get('providers', []) if p.get('id') == pid), None)
        meta = task.metadata.get(pid)
        if (pid in task.revoked or not live or meta is None
                or any(live.get(k) != meta.get(k) for k in _IDENTITY)):
            raise ValueError(SNAPSHOT_PROVIDER_REMOVED)
        # Credentials and network policy come only from this live account.
        return {**{k: v for k, v in live.items() if k not in _METADATA}, **deepcopy(meta)}

    def request_data(self, context_id, kind):
        """Build a single-provider view for existing selection and validation routines."""
        with self._lock:
            row, provider = self._resolve(context_id, kind)
            if row is None:
                return self.store.data
            task = self._task(context_id)
            return {'providers': [provider] if provider else [],
                    'multimodal': {kind: row}, 'auxiliaryVision': row,
                    'explicitFields': task.explicit.get(kind, frozenset())}

    def override_speech_voice(self, context_id_or_record_key, voice_id, provider_id=None):
        with self._lock:
            token = context_id_or_record_key
            if token not in self._tasks:
                matches = [k for k, t in self._tasks.items() if t.record_key == token]
                if len(matches) != 1:
                    raise ValueError('任务配置已失效')
                token = matches[0]
            speech = self.resolve(token, 'speech')
            if provider_id is not None and provider_id != speech['providerId']:
                raise ValueError(SNAPSHOT_PROVIDER_REMOVED)
            self._tasks[token].voice = voice_id

    def revoke_provider(self, provider_id):
        with self._lock:
            for task in self._tasks.values():
                if provider_id in task.metadata:
                    task.revoked.add(provider_id)

    def release(self, context_id):
        with self._lock:
            self._tasks.pop(context_id, None)

    def release_session(self, record_key):
        with self._lock:
            for token, task in list(self._tasks.items()):
                if task.record_key == record_key:
                    del self._tasks[token]
