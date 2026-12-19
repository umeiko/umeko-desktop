"""Bind versioned local assets to desktop Provider accounts and model settings."""
import json
from pathlib import Path
from typing import NamedTuple

from .bundled_providers import _version
from .local_generation_assets import ASR, IMAGE, IMAGE_BF16, TTS
from .multimodal_settings import QWEN_TTS, QWEN_CUSTOM, QWEN_BASE, QWEN_VOICES, provider_models, speech_voices


class ProviderSpec(NamedTuple):
    plugin: str
    kind: str
    model: str
    title: str
    package: str = ''


PROVIDERS = {
    'speech-input': ProviderSpec(ASR, 'transcription', 'haidass-asr-zh-en', 'Haidass ASR'),
    'speech-output': ProviderSpec(TTS, 'speech', 'umeko-local-tts', 'Umeko Local TTS', 'provider-tts'),
    'speech-qwen3': ProviderSpec(QWEN_TTS, 'speech', QWEN_CUSTOM, 'Haidass Qwen3-TTS', 'qwen3-tts-engine'),
    'image-q8': ProviderSpec(IMAGE, 'image', 'haidass-image-q8', 'Haidass 生图 0.2.0 · 轻量版', 'provider-image-q8'),
    'image-bf16': ProviderSpec(IMAGE_BF16, 'image', 'haidass-image-bf16', 'Haidass 生图 0.2.0 · BF16', 'provider-image-bf16'),
}
DEFAULT_VOICE = 'tts-narrator-female'
STARTUP_SPEECH = {
    'speech-input': ('asr-engine', 'asr-weights'),
    'speech-output': ('tts-engine', 'tts-shared', DEFAULT_VOICE),
}


class LocalProviderDeployment:
    def __init__(self, manager):
        self.manager = manager
        self.b = manager.b

    @property
    def plugins(self):
        return self.b.providerPlugins

    def account(self, capability):
        spec = PROVIDERS[capability]
        return next((record for record in self.b.store.data['providers'] if
                     record.get('localCapability') == capability and record.get('pluginId') == spec.plugin), None)

    def legacy_account(self, capability, managed):
        spec = PROVIDERS[capability]
        if spec.kind in ('image', 'speech') and managed:
            return None
        active = self.b.store.data['multimodal'][spec.kind]['providerId']
        accounts = [row for row in self.b.store.data['providers']
                    if row.get('pluginId') == spec.plugin and not row.get('localCapability')]
        selected = next((row for row in accounts if row['id'] == active), None)
        if selected is None and not managed:
            selected = next((row for row in accounts if row.get('accountLabel')), None)
        return selected

    @staticmethod
    def can_upgrade(capability, account, version):
        if capability not in ('image-q8', 'image-bf16', 'speech-output') or not account or not version:
            return False
        try:
            return _version(account.get('pluginVersion')) < _version(version)
        except RuntimeError:
            return False

    def bundled_source(self, plugin):
        bundles = self.plugins.bundled
        bundles._load()
        entry = bundles.catalog.get(plugin)
        if not entry or bundles.index is None:
            return None
        path = bundles.index.parent / entry['archive']
        if path.is_symlink() or not path.is_file():
            return None
        return entry['version'], path

    def startup_source(self, capability):
        spec = PROVIDERS[capability]
        rows = self.manager._rows
        required = [rows.get(asset, {}) for asset in STARTUP_SPEECH[capability]]
        if any(row.get('state') not in ('installed', 'missing', 'incomplete') for row in required):
            return None
        account = self.account(capability)
        if not account and self.legacy_account(capability, None):
            return None
        selected = self.b.store.data['multimodal'][spec.kind]['providerId']
        if (selected and account and account.get('accountLabel') and spec.model in provider_models(account, spec.kind)
                and all(row['state'] == 'installed' for row in required)
                and (spec.kind != 'speech' or self.weight_deployed(rows[DEFAULT_VOICE]))):
            return None
        if spec.package:
            return () if spec.package in rows else None
        return self.bundled_source(spec.plugin)

    def startup_assets_ready(self, capability, deployment):
        spec = PROVIDERS[capability]
        if not all(self.manager.paths(asset) for asset in STARTUP_SPEECH[capability]):
            return False
        if spec.package:
            return self.manager.paths(spec.package).get('package') == deployment['packagePath']
        return Path(deployment['packagePath']).is_file()

    def provider_rows(self, rows):
        output = []
        settings = self.b.store.data['multimodal']
        for capability, spec in PROVIDERS.items():
            package = rows.get(spec.package) or {}
            bundled = self.bundled_source(spec.plugin) if rows and not spec.package else None
            active = settings[spec.kind]
            managed = self.account(capability)
            legacy = self.legacy_account(capability, managed)
            record = legacy or managed
            upgrade = self.can_upgrade(capability, record, package.get('version'))
            models = (QWEN_CUSTOM, QWEN_BASE) if spec.plugin == QWEN_TTS else (spec.model,)
            enabled = bool(record and active['providerId'] == record['id']
                           and active['model'] in models and active['toolEnabled']
                           and (spec.kind != 'transcription' or active['voiceInputEnabled']))
            supported = bool(package or bundled) and not any(
                row['capability'] == capability and row['state'] == 'unsupported' for row in rows.values())
            required = [row for row in rows.values() if row['capability'] == capability and not self.optional(row)
                        and row['id'] != DEFAULT_VOICE]
            enabled = enabled and all(row['state'] == 'installed' for row in required)
            if capability == 'image-bf16':
                enabled = enabled and bool(rows.get('image-bf16-part2', {}).get('paths', {}).get('model'))
            if spec.plugin == QWEN_TTS and enabled and active['model'] == QWEN_BASE:
                enabled = rows.get('qwen3-tts-base', {}).get('state') == 'installed' and bool(active.get('voice'))
            if spec.plugin == TTS and enabled:
                voice = active.get('voice') or 'narrator_female'
                enabled = (voice.startswith('clone_') or any(self.is_voice(row) and row['state'] == 'installed' and
                              self.voice_entry(row)['id'] == voice for row in rows.values()))
            if package and package not in required:
                required.append(package)
            if spec.plugin == TTS and DEFAULT_VOICE in rows:
                required.append(rows[DEFAULT_VOICE])
            missing_bytes = sum(row.get('source', {}).get('bytes', 0) for row in required
                                if row['state'] in ('missing', 'incomplete'))
            output.append({'id': capability, 'capability': capability, 'kind': 'providers',
                           'names': [spec.title, spec.title], 'version': (record or {}).get('pluginVersion')
                           or package.get('version') or (bundled[0] if bundled else ''),
                           'state': 'upgrade' if upgrade else 'legacy' if legacy else 'enabled' if enabled else 'installed' if managed
                           else 'missing' if supported else 'unsupported',
                           'removable': bool(managed and not legacy), 'available': supported,
                           'providerId': record['id'] if record else '',
                           'accountName': (record or {}).get('name', ''), 'downloadBytes': missing_bytes})
        return output

    @staticmethod
    def is_voice(row):
        return row['capability'] == 'speech-output' and row['kind'] == 'weights' and row['id'].startswith('tts-') and row['id'] != 'tts-shared'

    @classmethod
    def optional(cls, row):
        return row['id'] in ('sovits-clone', 'qwen3-tts-base') or (cls.is_voice(row) and row['id'] != DEFAULT_VOICE)

    @staticmethod
    def voice_entry(row):
        voice = Path(row['paths']['voice']).stem
        return {'id': voice, 'name': row['names'][1], 'nameZh': row['names'][0]}

    def prepare(self, capability, root, *, weight_id='', bundled=None, report=None):
        spec = PROVIDERS[capability]
        assets = self.manager
        options = {'report': report} if report else {}
        prepared = assets.prepare(capability, root, publish=False, **options)['assets']
        voice = ''
        if capability == 'image-bf16' and not any(row.get('paths', {}).get('model')
                                                  for row in prepared if row['id'] == 'image-bf16-part2'):
            if report:
                report({'image-bf16-part2': {'state': 'assembling'}})
            assets._request(root, 'image-bf16-view')
            if report:
                report({'image-bf16-part2': {'state': 'done'}})
        if weight_id in ('sovits-clone', 'qwen3-tts-base'):
            assets.prepare(weight_id, root, publish=False, **options)
        if spec.plugin == QWEN_TTS:
            voice = 'vivian'
        elif spec.kind == 'speech':
            if weight_id == 'sovits-clone':
                weight_id = ''
            if weight_id and weight_id not in ('tts-shared', DEFAULT_VOICE):
                voice_row = assets.prepare(weight_id, root, publish=False, **options)['assets'][0]
            else:
                voice_row = next(row for row in prepared if row['id'] == DEFAULT_VOICE)
            voice = self.voice_entry(voice_row)['id']
            assets._request(root, 'tts-view', id=voice_row['id'])
        if spec.package:
            package = next((row for row in prepared if row['id'] == spec.package), None)
            if not package:
                package = assets.prepare(spec.package, root, publish=False, **options)['assets'][0]
            version, path = package['version'], package['paths']['package']
        else:
            version, path = bundled
        return {'deployment': {'capability': capability, 'version': version, 'packagePath': str(path), 'voice': voice}}

    def begin(self, deployment, *, automatic=False):
        capability = deployment['capability']
        spec = PROVIDERS[capability]
        if self.b._models_busy():
            raise ValueError('请等待当前任务结束后启用供应商')
        account = self.account(capability)
        previous = account or (self.legacy_account(capability, None) if spec.kind in ('image', 'speech') else None)
        upgrade = self.can_upgrade(capability, previous, deployment['version'])
        if upgrade or not account:
            identifier = self.plugins._import_zip(
                Path(deployment['packagePath']).as_uri(), spec.kind,
                expected=(spec.plugin, deployment['version']), local_capability=capability,
                display_name=spec.title if spec.kind == 'image' else '', background=automatic,
                **({'upgrade_account': previous['id']} if upgrade else {}))
            if not identifier:
                raise ValueError(self.plugins.importError.get('message') or '本地供应商安装失败')
        else:
            identifier = account['id']
        existing = previous if upgrade else account
        if spec.kind == 'image' and existing and existing.get('accountLabel'):
            started = self.plugins.refreshModels(identifier)
        else:
            credentials = (self.plugins._secrets(identifier).get('credentials', {})
                           if existing and (spec.kind == 'image' or automatic) else {})
            started = self.plugins.login(identifier, json.dumps(credentials), background=automatic)
        if not started:
            raise ValueError('本地供应商登录或模型刷新无法启动')
        return identifier

    def finish(self, identifier, deployment, *, automatic=False):
        capability = deployment['capability']
        spec = PROVIDERS[capability]
        account = self.plugins._record(identifier)
        models = list(provider_models(account, spec.kind))
        if spec.plugin == QWEN_TTS:
            models = [model for model in models if model in (QWEN_CUSTOM, QWEN_BASE)]
        if spec.model not in models:
            raise ValueError('本地供应商未返回预期的模型 ID')
        current = self.b.store.data['multimodal'][spec.kind]
        settings = {'providerId': identifier, 'model': spec.model, 'toolEnabled': True}
        if spec.kind == 'transcription':
            settings['voiceInputEnabled'] = True
        if spec.kind == 'speech':
            voices = ([{'id': key, 'name': key.replace('_', ' ').title()} for key in QWEN_VOICES]
                      if spec.plugin == QWEN_TTS else [self.voice_entry(row) for row in self.manager.rows
                      if self.is_voice(row) and row['state'] == 'installed'])
            if not any(row['id'] == deployment['voice'] for row in voices):
                raise ValueError('请选择已部署的音色')
            entries = {voice['id']: voice for voice in voices}
            entries.update({voice['id']: voice for voice in speech_voices(account).get(spec.model, [])
                            if automatic or voice['id'].startswith('clone_')})
            voices = list(entries.values())
            choices = {'models': models, 'speechVoiceLists': {**account.get('speechVoiceLists', {}), spec.model: voices}}
            if not self.plugins.saveGenerationModels(identifier, spec.kind, json.dumps(choices), background=automatic):
                raise ValueError('无法登记已部署音色')
            selected = current['voice'] if current['providerId'] == identifier else ''
            settings.update(format='wav', voice=selected if selected in {row['id'] for row in voices} else deployment['voice'])
            if spec.plugin == QWEN_TTS and selected.startswith('clone_') and self.manager.paths('qwen3-tts-base'):
                settings.update(model=QWEN_BASE, voice=selected)
        if (not automatic or not current['providerId']) and not self.b.saveMultimodalSettings(
                json.dumps({spec.kind: settings}), background=automatic):
            raise ValueError('无法启用本地供应商，请在当前任务结束后重新安装')
        return {'providerId': identifier, 'capability': capability, 'model': spec.model,
                **({'voice': settings['voice'], 'registeredVoices': [row['id'] for row in voices]} if spec.kind == 'speech' else {})}

    def uninstall(self, capability):
        spec = PROVIDERS[capability]
        account = self.account(capability)
        if not account:
            return {'capability': capability}
        identifier = account['id']
        # A manually created account may share the same ZIP. Keep its package.
        if len(self.plugins._accounts(spec.plugin, account['pluginVersion'])) > 1:
            self.plugins.remove(identifier)
        else:
            self.plugins.uninstall(spec.plugin, account['pluginVersion'])
        if self.account(capability) is not None:
            raise ValueError('卸载失败，请检查供应商是否仍有任务运行')
        return {'capability': capability, 'providerId': identifier}

    def unregister_removed_voice(self, row):
        if not self.is_voice(row) or row.get('legacyPaths'):
            return
        account = self.account('speech-output')
        if not account:
            return
        voice = row['id'].removeprefix('tts-').replace('-', '_')
        model = PROVIDERS['speech-output'].model
        registered = speech_voices(account).get(model, [])
        remaining = [entry for entry in registered if entry['id'] != voice]
        if len(remaining) == len(registered):
            return
        settings = {'models': list(provider_models(account, 'speech')), 'speechVoiceLists': {model: remaining}}
        if not self.plugins.saveGenerationModels(account['id'], 'speech', json.dumps(settings)):
            raise ValueError('组件已删除，但供应商的音色列表未能更新')

    def weight_deployed(self, row):
        capability = row['capability']
        if row['state'] != 'installed' or capability not in PROVIDERS:
            return False
        account = self.account(capability)
        if not account or not account.get('accountLabel'):
            return False
        package = self.manager._rows.get(PROVIDERS[capability].package, {})
        if self.can_upgrade(capability, account, package.get('version')):
            return False
        if self.is_voice(row):
            model = PROVIDERS[capability].model
            voice = self.voice_entry(row)['id']
            return any(entry['id'] == voice for entry in speech_voices(account).get(model, ()))
        configured = self.b.store.data['multimodal'][PROVIDERS[capability].kind]
        return configured['providerId'] == account['id'] and configured['toolEnabled']
