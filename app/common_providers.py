"""Curated Key-only accounts; user names never change upstream model IDs."""
import copy
import json
import os
import re
import time
import uuid
from PySide6.QtCore import Property, QTimer, Slot

from .credentials import StoredSecret, cached_provider_key, provider_key
from .provider_errors import AUTH_FAILURE
from .provider_models import fetch_available_models
from .request_headers import key_issue

KIMI_ENDPOINT = 'https://api.kimi.com/coding/v1'


def _kimi_subscription(provider):
    return (provider.get('presetId') == 'kimi' and provider.get('api') == 'openai'
            and provider.get('baseUrl', '').rstrip('/') == KIMI_ENDPOINT)


def _catalog(provider, request_headers):
    try:
        provider = {**provider, 'key': provider_key(provider)}
        discovered = fetch_available_models(provider, kind='chat', request_headers=request_headers, timeout=8)
    except Exception as error:
        # Never expose an arbitrary response or credential fragments to the form.
        if re.search(r'HTTP 401\b', str(error)):
            return {'error': AUTH_FAILURE}
        return {'error': '获取模型列表失败，请检查网络和供应商设置。'}
    rows = [m for m in discovered if isinstance(m, dict) and isinstance(m.get('upstream'), str)
            and re.fullmatch(r'[^\s\x00-\x1f\x7f]{1,256}', m['upstream'])
            and provider['key'] != m['upstream']
            and (len(provider['key']) < 8 or provider['key'] not in m['upstream'])]
    return {'rows': rows[:40]} if rows else {'error': '供应商没有返回可用的聊天模型。'}


def _merge_models(preset, discovered):
    preset_models = preset['models']
    by_id = {m['upstream']: m for m in discovered if isinstance(m, dict) and m.get('upstream')}
    # Preserve the preset's order and curated metadata when the catalog lists the same ID.
    matched = [model for model in preset_models if by_id.pop(model['upstream'], None)]
    return copy.deepcopy((matched + list(by_id.values()) or preset_models)[:40])


def _assign_aliases(models, providers):
    taken = {m['alias'] for p in providers for m in p['models']}
    for model in models:
        alias = model['upstream']
        number = 2
        while alias in taken:
            alias = model['upstream'] + '-' + str(number)
            number += 1
        model['alias'] = alias
        taken.add(alias)


class CommonProvidersMixin:
    @Slot(str, str, result=str)
    def providerKeyIssue(self, identifier, key):
        if not key and identifier:
            return key_issue(cached_provider_key(self.gateway.provider(identifier)))
        return key_issue(key.strip())

    @Slot(str, result=str)
    def previewKimiModels(self, key):
        key = key.strip()
        if not key or key_issue(key):
            return ''
        token = 'common-preview:' + uuid.uuid4().hex
        provider = dict(api='openai', baseUrl=KIMI_ENDPOINT, key=key,
                        proxy=copy.deepcopy(self.store.data.get('proxy')))
        headers = copy.deepcopy(self.store.data.get('requestHeaders'))
        self._job(token, lambda: _catalog(provider, headers))
        return token

    @Slot(str, str, str, str, bool, 'QVariantList', result=bool)
    def addCommonProviderFromForm(self, preset_id, key, alias, region, sync, preview):
        return self._add_common(preset_id, key, alias, region, sync, preview=preview, background=True)

    @Property('QVariantList', constant=True)
    def commonProviders(self):
        return json.loads((self.root / 'app/provider-presets.json').read_text(encoding='utf-8'))

    @Slot(str, str, str, result=bool)
    @Slot(str, str, str, str, result=bool)
    @Slot(str, str, str, str, bool, result=bool)
    def addCommonProvider(self, preset_id, key, alias, region='cn', sync_models=False):
        return self._add_common(preset_id, key, alias, region, sync_models)

    def _add_common(self, preset_id, key, alias, region, sync_models, *, preview=None, background=False):
        try:
            preset = next((p for p in self.commonProviders if p['id'] == preset_id), None)
            if not preset:
                raise ValueError('请选择常见供应商')
            if region not in ('cn', 'international'):
                raise ValueError('请选择有效的供应商站点')
            if region == 'international':
                if not preset.get('international'):
                    raise ValueError('该供应商没有国际站配置')
                preset = {**preset, **preset['international']}
            key, alias = key.strip(), alias.strip()
            if not key:
                raise ValueError('请输入 API Key')
            if issue := key_issue(key):
                raise ValueError(issue)
            if len(alias) > 60 or re.search(r'[\x00-\x1f\x7f]', alias):
                raise ValueError('别名最多 60 个字符，不能包含换行或控制字符')
            providers = self.store.data['providers']
            names = {p['name'] for p in providers}
            count = sum(p.get('presetId') == preset_id and p.get('presetRegion', 'cn') == region for p in providers)
            name = preset['name'] + ('(' + alias + ')' if alias else '')
            if alias and name in names:
                raise ValueError('该供应商别名已存在，请换一个别名')
            number = max(2, count + 1)
            if not alias and (count or name in names):
                name = preset['name'] + '(' + str(number) + ')'
                while name in names:
                    number += 1
                    name = preset['name'] + '(' + str(number) + ')'
            discovered = preview if preset_id == 'kimi' else None
            if sync_models and not background:
                temp_provider = {
                    'api': preset['api'],
                    'baseUrl': preset['baseUrl'],
                    'key': key,
                    'proxy': self.store.data.get('proxy'),
                }
                discovered = _catalog(temp_provider, self.store.data.get('requestHeaders')).get('rows')
            models = _merge_models(preset, discovered or [])
            _assign_aliases(models, providers)
            identifier = uuid.uuid4().hex[:12]
            if not self.saveProvider(identifier, name, preset['api'], preset['baseUrl'], key, json.dumps(models)):
                return False
            provider = self.gateway.provider(identifier)
            provider.update(presetId=preset_id, presetRegion=region, accountAlias=alias)
            if preset_id == 'kimi' and background:
                provider['dailyModelSync'] = sync_models
                if discovered:
                    provider['modelCatalogCheckedAt'] = int(time.time())
                    provider['knownModelIds'] = [m['upstream'] for m in models]
            if preset.get('wireApi'):
                provider['wireApi'] = preset['wireApi']
                if hasattr(self, '_reasoning_discovery'):
                    self._reasoning_discovery.resolve_provider(identifier)
            self.store.save()
            self.changed.emit()
            if not self.busy: self.selectModel(identifier, models[0]['alias'])
            if background and sync_models and not discovered:
                self._sync_catalog(identifier, 'add')
            return True
        except (ValueError, OSError, KeyError) as error:
            self.toast.emit(str(error))
            return False

    def _start_catalog_timer(self):
        self._catalog_editing = False
        self._catalog_jobs = {}
        self._catalog_retry = {}
        self._catalog_timer = QTimer(self)
        self._catalog_timer.setInterval(60 * 60 * 1000)
        self._catalog_timer.timeout.connect(self._daily_catalogs)
        self._catalog_timer.start()
        QTimer.singleShot(30_000, self, self._daily_catalogs)

    @Slot(bool)
    def setCatalogEditing(self, editing):
        self._catalog_editing = editing

    def _daily_catalogs(self):
        if self._closing or self._catalog_editing or self._models_busy():
            return
        now = time.time()
        for provider in self.store.data['providers']:
            if not _kimi_subscription(provider) or not provider.get('dailyModelSync', True):
                continue
            last = provider.get('modelCatalogCheckedAt')
            if isinstance(last, (float, int)) and 0 <= now - last < 86400:
                continue
            if self._catalog_retry.get(provider['id'], 0) > now:
                continue
            self._sync_catalog(provider['id'], 'daily')

    @Slot(str, bool)
    def setDailyModelSync(self, identifier, enabled):
        provider = self.gateway.provider(identifier)
        if provider and _kimi_subscription(provider):
            provider['dailyModelSync'] = enabled
            self.store.save()
            self.changed.emit()
            if enabled:
                self._daily_catalogs()

    @Slot(str)
    def syncCommonProviderModelsAsync(self, provider_id):
        self._sync_catalog(provider_id, 'manual')

    def _sync_catalog(self, identifier, mode):
        if mode != 'manual' and os.environ.get('QT_QPA_PLATFORM') == 'offscreen' and not os.environ.get('UMEKO_FORCE_MODEL_SYNC'):
            return
        provider = self.gateway.provider(identifier)
        if identifier in self._catalog_jobs:
            return
        if not provider or not provider.get('presetId'):
            return
        if provider.get('api') not in ('openai', 'anthropic') or not provider.get('key'):
            return
        key = provider['key']
        if mode == 'daily' and isinstance(key, StoredSecret) and key.token.startswith('keyring:'):
            # A legacy account may need a separate password prompt. Wait for
            # the first interactive use before enabling background requests.
            return
        if issue := key_issue(cached_provider_key(provider)):
            if mode == 'manual':
                self.toast.emit(issue)
            return
        snapshot = {k: copy.deepcopy(provider.get(k)) for k in ('api', 'baseUrl', 'key', 'proxy', 'presetId', 'presetRegion')}
        headers = copy.deepcopy(self.store.data.get('requestHeaders'))
        self._catalog_jobs[identifier] = (mode, snapshot)
        connection = {**snapshot, 'proxy': snapshot['proxy'] or copy.deepcopy(self.store.data.get('proxy'))}
        self._job('common-catalog:' + identifier, lambda: _catalog(connection, headers))

    def _finish_catalog(self, identifier, result):
        job = self._catalog_jobs.pop(identifier, None)
        current = self.gateway.provider(identifier)
        if not current or not job:
            return
        mode, snapshot = job
        if any(current.get(k) != v for k, v in snapshot.items()):
            return
        if mode == 'daily' and (self._catalog_editing or not current.get('dailyModelSync', True)):
            return
        data = result['value'] if result['ok'] else {}
        rows = data.get('rows')
        if not rows:
            self._catalog_retry[identifier] = time.time() + 3600
            if mode == 'manual' or (mode == 'add' and _kimi_subscription(current)):
                self.toast.emit(data.get('error') or '获取模型列表失败，请检查网络和供应商设置。')
            return
        preset = next((p for p in self.commonProviders if p['id'] == current['presetId']), None)
        if not preset or self._models_busy(None if mode == 'daily' else identifier) or self._catalog_editing:
            if mode == 'manual':
                self.toast.emit('请在当前会话结束并保存模型设置后重试。')
            return
        if current.get('presetRegion') == 'international':
            preset = {**preset, **preset.get('international', {})}
        # Keep manual mappings and never silently restore a previously removed ID.
        existing = {m['upstream'] for m in current['models']}
        seen = set(current.get('knownModelIds', ())) if mode == 'daily' else set()
        pending = [m for m in _merge_models(preset, rows) if m['upstream'] not in existing | seen]
        _assign_aliases(pending, self.store.data['providers'])
        try:
            added = self._validate_model_mappings(pending, [], set(), provider=current)
        except (ValueError, KeyError, TypeError):
            return
        current['models'].extend(added)
        if _kimi_subscription(current):
            current['modelCatalogCheckedAt'] = int(time.time())
            current['knownModelIds'] = sorted(set(current.get('knownModelIds', ())) | {m['upstream'] for m in rows})
        elif not added:
            return
        self._catalog_retry.pop(identifier, None)
        self.store.save()
        if added:
            self._restart_pi()
            self.changed.emit()
        if mode == 'manual':
            self.toast.emit('模型 ID 已刷新')
