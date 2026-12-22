"""Curated Key-only accounts; user names never change upstream model IDs."""
import copy
import json
import os
import re
import threading
import uuid
from PySide6.QtCore import Property, QTimer, Slot

from .provider_models import fetch_available_models


def _resolve_synced_models(preset, temp_provider, request_headers):
    preset_models = copy.deepcopy(preset['models'])
    try:
        discovered = fetch_available_models(
            temp_provider,
            kind='chat',
            request_headers=request_headers,
            timeout=6,
        )
    except Exception:
        return preset_models
    if not discovered:
        return preset_models
    remote_by_id = {m['upstream']: m for m in discovered if isinstance(m, dict) and m.get('upstream')}
    if not remote_by_id:
        return preset_models
    preset_by_id = {m['upstream']: m for m in preset_models}
    merged = [preset_by_id[m['upstream']] for m in preset_models if m['upstream'] in remote_by_id]
    for model in discovered:
        upstream = model.get('upstream') if isinstance(model, dict) else None
        if upstream and upstream not in preset_by_id:
            merged.append(copy.deepcopy(model))
    return merged[:40] if merged else preset_models


class CommonProvidersMixin:
    @Property('QVariantList', constant=True)
    def commonProviders(self):
        return json.loads((self.root / 'app/provider-presets.json').read_text(encoding='utf-8'))

    @Slot(str, str, str, result=bool)
    @Slot(str, str, str, str, result=bool)
    @Slot(str, str, str, str, bool, result=bool)
    def addCommonProvider(self, preset_id, key, alias, region='cn', sync_models=False):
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
            taken = {m['alias'] for p in providers for m in p['models']}
            if sync_models:
                temp_provider = {
                    'api': preset['api'],
                    'baseUrl': preset['baseUrl'],
                    'key': key,
                    'proxy': self.store.data.get('proxy'),
                }
                models = _resolve_synced_models(preset, temp_provider, self.store.data.get('requestHeaders'))
            else:
                models = copy.deepcopy(preset['models'])
            for model in models:
                model['alias'] = model['upstream']
                index = 2
                while model['alias'] in taken:
                    model['alias'] = model['upstream'] + '-' + str(index)
                    index += 1
                taken.add(model['alias'])
            identifier = uuid.uuid4().hex[:12]
            if not self.saveProvider(identifier, name, preset['api'], preset['baseUrl'], key, json.dumps(models)):
                return False
            provider = self.gateway.provider(identifier)
            provider.update(presetId=preset_id, presetRegion=region, accountAlias=alias)
            if preset.get('wireApi'): provider['wireApi'] = preset['wireApi']
            self.store.save()
            self.changed.emit()
            if not self.busy: self.selectModel(identifier, models[0]['alias'])
            return True
        except (ValueError, OSError, KeyError) as error:
            self.toast.emit(str(error))
            return False

    @Slot(str)
    def syncCommonProviderModelsAsync(self, provider_id):
        if os.environ.get('QT_QPA_PLATFORM') == 'offscreen' and not os.environ.get('UMEKO_FORCE_MODEL_SYNC'):
            return
        provider = self.gateway.provider(provider_id)
        if not provider or provider.get('api') not in ('openai', 'anthropic') or not provider.get('key'):
            return
        preset_id = provider.get('presetId', '')
        region = provider.get('presetRegion', 'cn')
        preset = next((p for p in self.commonProviders if p['id'] == preset_id), None)
        if not preset:
            return
        if region == 'international' and preset.get('international'):
            preset = {**preset, **preset['international']}
        temp_provider = {
            'api': provider['api'],
            'baseUrl': provider['baseUrl'],
            'key': provider['key'],
            'proxy': provider.get('proxy') or self.store.data.get('proxy'),
        }
        request_headers = copy.deepcopy(self.store.data.get('requestHeaders'))

        def worker():
            try:
                discovered = fetch_available_models(
                    temp_provider,
                    kind='chat',
                    request_headers=request_headers,
                    timeout=6,
                )
            except Exception:
                return
            if not discovered:
                return
            preset_models = copy.deepcopy(preset['models'])
            remote_by_id = {m['upstream']: m for m in discovered if isinstance(m, dict) and m.get('upstream')}
            if not remote_by_id:
                return
            preset_by_id = {m['upstream']: m for m in preset_models}
            merged = [preset_by_id[m['upstream']] for m in preset_models if m['upstream'] in remote_by_id]
            for model in discovered:
                upstream = model.get('upstream') if isinstance(model, dict) else None
                if upstream and upstream not in preset_by_id:
                    merged.append(copy.deepcopy(model))
            merged = merged[:40]
            if not merged:
                return

            def apply_synced():
                current = self.gateway.provider(provider_id)
                if not current or self._models_busy(provider_id):
                    return
                existing_upstreams = [m['upstream'] for m in current.get('models', [])]
                next_upstreams = [m['upstream'] for m in merged]
                if existing_upstreams == next_upstreams:
                    return
                taken = {m['alias'] for p in self.store.data['providers'] if p['id'] != provider_id for m in p['models']}
                rows = copy.deepcopy(merged)
                for model in rows:
                    model['alias'] = model['upstream']
                    index = 2
                    while model['alias'] in taken:
                        model['alias'] = model['upstream'] + '-' + str(index)
                        index += 1
                    taken.add(model['alias'])
                if self.saveProvider(provider_id, current['name'], current['api'], current['baseUrl'], '', json.dumps(rows)):
                    self.toast.emit(f"已从官方接口同步 {len(rows)} 个可用模型")

            QTimer.singleShot(0, apply_synced)

        threading.Thread(target=worker, daemon=True).start()
