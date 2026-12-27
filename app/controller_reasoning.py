"""Offline-first reasoning capability coordinator, /models refresh, and manual 1-2 call test."""
import copy
import threading
import uuid

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from .credentials import cached_provider_key
from .model_capabilities import normalize_model
from .model_reasoning import apply_offline_resolution, normalize_reasoning, strip_reasoning_bloat
from .plugin_sessions import apply_session_policy
from .provider_models import fetch_model_windows
from .thinking_formats import valid_format
from umeko_provider_sdk.network import RequestCancellation, RequestCancelled


class ReasoningDiscovery(QObject):
    catalogFinished = Signal(object)
    testFinished = Signal(str, object)
    rejected = Signal(str, str, str, object)
    observed = Signal(str, str, object)

    def __init__(self, controller):
        super().__init__(controller)
        self.c, self.closed = controller, False
        self.jobs, self.sequence = {}, 0
        self._active_test = None  # (token, RequestCancellation)
        self._save_discovery = QTimer(self)
        self._save_discovery.setSingleShot(True)
        self._save_discovery.setInterval(250)
        self._save_discovery.timeout.connect(self._persist)
        self.catalogFinished.connect(self._catalog_finished)
        self.testFinished.connect(self._test_finished)
        self.rejected.connect(self._rejected)
        self.observed.connect(self._observed)
        self.c.gateway.reasoning_rejected = self.rejected.emit
        self.c.gateway.reasoning_observed = self.observed.emit
        for provider in self.c.store.data['providers']:
            if not isinstance(provider, dict) or not isinstance(provider.get('models'), list):
                continue
            for row in provider['models']:
                row.update(normalize_reasoning(row, provider=provider))
                for key in ('reasoningDetection', 'reasoningFormatDetection'):
                    if row[key]['state'] == 'probing':
                        row[key]['state'] = 'unknown'
                apply_offline_resolution(row, row.get('upstream', ''), provider=provider)

    @staticmethod
    def connection(provider):
        """Only invalidate cached discovery when endpoint/protocol actually changes."""
        return {key: provider.get(key) for key in ('api', 'baseUrl', 'wireApi', 'pluginId', 'pluginVersion')}

    def model(self, provider_id, alias):
        provider = self.c.gateway.provider(provider_id)
        return next((row for row in provider['models'] if row['alias'] == alias), None) if provider else None

    def current(self):
        return self.model(self.c.store.data['selectedProvider'], self.c.store.data['selectedModel'])

    @staticmethod
    def state(row, kind):
        prefix = 'reasoningLevels' if kind == 'levels' else 'reasoningFormat'
        cache = 'reasoningDetection' if kind == 'levels' else 'reasoningFormatDetection'
        return 'manual' if row.get(prefix + 'Auto') is False else row.get(cache, {}).get('state', 'unknown')

    def states(self, row=None):
        row = self.current() if row is None else row
        return {kind: self.state(row or {}, kind) for kind in ('levels', 'format')}

    def notify(self, save=False, *, providers_changed=False):
        reconciled = []
        for record in self.c._pool.records.values():
            if self._plugin_owned(record):
                if not record.busy:
                    try:
                        apply_session_policy(self.c, record)
                    except (OSError, ValueError):
                        pass
                continue
            previous = record.reasoning_effort
            self.c._reconcile_reasoning(record)
            if record.reasoning_effort != previous:
                reconciled.append(record)
        if save:
            self._persist()
        for record in reconciled:
            self.send(record)
        if providers_changed and hasattr(self.c, 'providersChanged'):
            self.c.providersChanged.emit()
        self.c.reasoningDetectionChanged.emit()
        self.c.reasoningChanged.emit()

    @Slot()
    def _persist(self):
        self._save_discovery.stop()
        self.c.store.save()

    def _discovery_updated(self, *, providers_changed=False):
        if not self._save_discovery.isActive():
            self._save_discovery.start()
        self.notify(providers_changed=providers_changed)

    def _plugin_owned(self, record):
        return bool(self.c.store.data.get('sessionMeta', {}).get(record.id, {}).get('pluginSession'))

    def resolve_provider(self, provider_id, only=None, *, reset_failed=False):
        """Synchronously resolve unknown automatic fields offline in O(1)."""
        provider = self.c.gateway.provider(provider_id)
        if self.closed or not provider:
            return False
        changed = False
        for row in provider['models']:
            if only is not None and row['upstream'] != only:
                continue
            before = (
                list(row.get('reasoningLevels', ())) if 'reasoningLevels' in row else None,
                row.get('reasoningFormat'),
                row.get('reasoningDetection', {}).get('state'),
                row.get('reasoningFormatDetection', {}).get('state'),
            )
            row.update(normalize_reasoning(row, provider=provider))
            if reset_failed:
                if row.get('reasoningLevelsAuto', True) and row['reasoningDetection'].get('state') == 'failed':
                    row['reasoningDetection'] = {'state': 'unknown'}
                    row.pop('reasoningLevels', None)
                if row.get('reasoningFormatAuto', True) and row['reasoningFormatDetection'].get('state') == 'failed':
                    row['reasoningFormatDetection'] = {'state': 'unknown'}
                    row['reasoningFormat'] = 'openai'
            apply_offline_resolution(row, row.get('upstream', ''), provider=provider)
            after = (
                list(row.get('reasoningLevels', ())) if 'reasoningLevels' in row else None,
                row.get('reasoningFormat'),
                row.get('reasoningDetection', {}).get('state'),
                row.get('reasoningFormatDetection', {}).get('state'),
            )
            changed |= before != after
        if changed:
            self._discovery_updated(providers_changed=True)
        return True

    def ensure(self, provider_id, alias):
        """Offline O(1) resolution only. Never triggers network probes."""
        row = self.model(provider_id, alias)
        if row is None:
            return False
        if 'unknown' in self.states(row).values():
            return self.resolve_provider(provider_id, only=row['upstream'])
        return True

    def refresh(self, provider_id, only=None, force=False):
        """When force=True on API providers, fetch /models metadata only (no chat probes).

        When force=False (default), perform synchronous O(1) offline resolution with zero network calls.
        """
        provider = self.c.gateway.provider(provider_id)
        if self.closed or not provider:
            return False
        if not force:
            return self.resolve_provider(provider_id, only=only, reset_failed=True)
        if provider['api'] not in ('openai', 'anthropic'):
            return self.resolve_provider(provider_id, only=only)
        targets = [row['upstream'] for row in provider['models'] if only is None or row['upstream'] == only]
        if not targets:
            return True
        key = ('catalog', provider_id, '')
        if key in self.jobs:
            self.jobs[key][1].update(targets)
            return True
        self.sequence += 1
        token = self.sequence
        self.jobs[key] = (token, set(targets))
        snapshot = copy.deepcopy(provider)
        headers = copy.deepcopy(self.c.store.data.get('requestHeaders'))

        def worker():
            try:
                windows = fetch_model_windows(snapshot, headers)
                payload = {'ok': True, 'windows': windows}
            except Exception as error:
                message = str(error).replace(cached_provider_key(snapshot) or '\0', '[redacted]')[:500]
                payload = {'ok': False, 'error': message}
            if not self.closed:
                self.catalogFinished.emit((snapshot, token, payload))

        threading.Thread(target=worker, daemon=True).start()
        return True

    @Slot(object)
    def _catalog_finished(self, item):
        snapshot, token, result = item
        provider = self.c.gateway.provider(snapshot['id'])
        key = ('catalog', snapshot['id'], '')
        job = self.jobs.get(key)
        if self.closed or not job or job[0] != token:
            return
        self.jobs.pop(key)
        if not provider:
            return
        if self.connection(provider) != self.connection(snapshot):
            self.resolve_provider(provider['id'])
            return
        if not result.get('ok'):
            self.c.toast.emit(result.get('error') or '获取供应商模型信息失败')
            return
        windows = result.get('windows', {})
        levels = getattr(windows, 'reasoning', {})
        context_changed = False
        for row in provider['models']:
            if row['upstream'] not in job[1]:
                continue
            row.update(normalize_reasoning(row, provider=provider))
            old_context = (row.get('contextWindow'), row.get('providerContextWindow'))
            if row['upstream'] in windows:
                row.pop('providerContextWindow', None)
                if windows[row['upstream']] is not None:
                    row['providerContextWindow'] = windows[row['upstream']]
            row.update(normalize_model(row, provider=provider))
            context_changed |= old_context != (row.get('contextWindow'), row.get('providerContextWindow'))
            if row['upstream'] in levels:
                found = list(levels[row['upstream']])
                row['reasoningDetection'] = {'state': 'known', 'source': 'metadata', 'levels': found}
                if row['reasoningLevelsAuto']:
                    row['reasoningLevels'] = list(found)
            apply_offline_resolution(row, row['upstream'], provider=provider)
        if context_changed:
            self.notify(save=True, providers_changed=True)
            self.c._restart_pi()
            self.c.changed.emit()
        else:
            self._discovery_updated(providers_changed=True)

    def test_config(self, provider_id, alias, effort='high', fmt=None, *, test_off=True):
        """Manual, cancellable 1-2 call diagnostic. Ephemeral result, never saved."""
        row = self.model(provider_id, alias)
        if self.closed or row is None:
            return ''
        self.cancel_test()
        token = 'reasoning-test:' + uuid.uuid4().hex
        cancel = RequestCancellation()
        self._active_test = (token, cancel)
        selected_format = fmt if valid_format(fmt) else row.get('reasoningFormat', 'openai')
        selected_effort = (effort or 'off').strip()

        def worker():
            try:
                result = self.c.gateway.test_reasoning(
                    alias,
                    provider_id,
                    effort=selected_effort,
                    format=selected_format,
                    test_off=test_off,
                    timeout=15.0,
                    cancelled=cancel,
                )
            except RequestCancelled:
                result = {'ok': False, 'cancelled': True, 'status': 0, 'requestCount': 0, 'summary': '已取消测试'}
            except Exception as exc:
                result = {'ok': False, 'cancelled': False, 'status': 0, 'requestCount': 0,
                          'summary': str(exc)[:300]}
            if not self.closed:
                self.testFinished.emit(token, result)

        threading.Thread(target=worker, daemon=True).start()
        return token

    def cancel_test(self):
        active, self._active_test = self._active_test, None
        if active is not None:
            _, cancel = active
            cancel.set()
            cancel.close()

    @Slot(str, object)
    def _test_finished(self, token, result):
        if self._active_test is not None and self._active_test[0] == token:
            _, cancel = self._active_test
            self._active_test = None
            cancel.close()
        if not self.closed and hasattr(self.c, 'reasoningTestFinished'):
            self.c.reasoningTestFinished.emit(token, result if isinstance(result, dict) else {})

    @Slot(str, str, str, object)
    def _rejected(self, provider_id, upstream, effort, allowed):
        """Passive learning from a real chat 400 rejection. Never starts background probes."""
        provider = self.c.gateway.provider(provider_id)
        if self.closed or not provider:
            return
        rows = [row for row in provider['models'] if row['upstream'] == upstream]
        if not rows:
            return
        if effort == 'off':
            for row in rows:
                old = strip_reasoning_bloat(row.get('reasoningFormatDetection'))
                row['reasoningFormatDetection'] = {**old, 'offVerified': False, 'offSupported': False}
            self.notify(save=True)
            return
        for row in rows:
            old = strip_reasoning_bloat(row.get('reasoningDetection'))
            rejected = list(dict.fromkeys([*old.get('rejected', []), effort]))
            if allowed is not None and row.get('reasoningLevelsAuto', True):
                levels = [level for level in allowed if level not in rejected]
                row['reasoningLevels'] = levels
                row['reasoningDetection'] = {
                    'state': 'known',
                    'source': 'error',
                    'levels': list(levels),
                    'rejected': rejected,
                }
            else:
                levels = [level for level in row.get('reasoningLevels', []) if level not in rejected]
                if row.get('reasoningLevelsAuto', True):
                    row['reasoningLevels'] = levels
                row['reasoningDetection'] = {
                    **old,
                    'levels': list(levels),
                    'rejected': rejected,
                }
        self.notify(save=True)

    @Slot(str, str, object)
    def _observed(self, provider_id, upstream, info):
        """Zero-cost passive observation on real chat streams for unknown models.

        Records an observedThinking hint without fabricating unverified effort levels
        or changing state from 'unknown', keeping unknown models safe pass-through
        until explicitly configured via Quick Presets or manual settings.
        """
        provider = self.c.gateway.provider(provider_id)
        if self.closed or not provider:
            return
        updated = False
        for row in provider['models']:
            if row['upstream'] != upstream:
                continue
            if row.get('reasoningLevelsAuto', 'reasoningLevels' not in row) is not True:
                continue
            det = row.get('reasoningDetection') or {'state': 'unknown'}
            if det.get('state', 'unknown') != 'unknown':
                continue
            if det.get('observedThinking') is True:
                continue
            row['reasoningDetection'] = {
                **det,
                'state': 'unknown',
                'observedThinking': True,
            }
            updated = True
        if updated:
            self._discovery_updated(providers_changed=False)

    def send(self, record):
        self.c._write_pi({'type': 'reasoning_effort', 'value': record.reasoning_effort}, record)

    def settings(self, provider_id, alias):
        """Return a lightweight shallow dict with zero deepcopy overhead."""
        row = self.model(provider_id, alias)
        if row is None:
            return {}
        levels_auto = row.get('reasoningLevelsAuto', 'reasoningLevels' not in row)
        format_auto = row.get('reasoningFormatAuto', True)
        det = row.get('reasoningDetection')
        fdet = row.get('reasoningFormatDetection')
        det_copy = dict(det) if isinstance(det, dict) else {'state': 'unknown'}
        if isinstance(det_copy.get('levels'), list):
            det_copy['levels'] = list(det_copy['levels'])
        if isinstance(det_copy.get('rejected'), list):
            det_copy['rejected'] = list(det_copy['rejected'])
        fdet_copy = dict(fdet) if isinstance(fdet, dict) else {'state': 'unknown'}
        result = {
            'reasoningLevelsAuto': levels_auto,
            'reasoningFormat': row.get('reasoningFormat', 'openai'),
            'reasoningFormatAuto': format_auto,
            'reasoningDetection': det_copy,
            'reasoningFormatDetection': fdet_copy,
            'states': self.states(row),
        }
        if 'reasoningLevels' in row:
            result['reasoningLevels'] = list(row['reasoningLevels'])
        return result

    def set_levels(self, provider_id, alias, levels, automatic):
        provider = self.c.gateway.provider(provider_id)
        row = self.model(provider_id, alias)
        if row is None or type(automatic) is not bool:
            return False
        change = normalize_reasoning({**row, 'reasoningLevels': levels, 'reasoningLevelsAuto': automatic},
                                     provider=provider)
        row.update(change)
        if automatic:
            cached = row['reasoningDetection']
            if cached['state'] == 'known':
                row['reasoningLevels'] = list(cached.get('levels', []))
            else:
                cached['state'] = 'unknown'
                row.pop('reasoningLevels', None)
                apply_offline_resolution(row, row.get('upstream', ''), provider=provider)
        self.notify(save=True, providers_changed=True)
        self.c.changed.emit()
        return True

    def set_format(self, provider_id, alias, value, automatic):
        provider = self.c.gateway.provider(provider_id)
        row = self.model(provider_id, alias)
        if row is None or type(automatic) is not bool or not valid_format(value):
            return False
        row['reasoningFormat'], row['reasoningFormatAuto'] = value, automatic
        if automatic:
            cached = row['reasoningFormatDetection']
            if cached['state'] == 'known' and valid_format(cached.get('format')):
                row['reasoningFormat'] = cached['format']
            else:
                cached['state'] = 'unknown'
                apply_offline_resolution(row, row.get('upstream', ''), provider=provider)
        self.notify(save=True, providers_changed=True)
        self.c.changed.emit()
        return True

    def close(self):
        if self._save_discovery.isActive():
            self._persist()
        self.closed = True
        self.cancel_test()
        self.c.gateway.reasoning_rejected = None
        self.c.gateway.reasoning_observed = None
        self.jobs.clear()
