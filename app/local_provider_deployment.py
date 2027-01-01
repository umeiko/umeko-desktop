"""Bind versioned local assets to desktop Provider accounts and model settings."""
import json
from pathlib import Path
from typing import NamedTuple

from . import irodori, qwen_bangdream as bangdream
from .bundled_providers import _version
from .local_generation_assets import ASR, IMAGE, IMAGE_BF16, TTS
from .multimodal_settings import (
    IRODORI_CAPABILITY, IRODORI_DEFAULT_MODEL, IRODORI_MODELS, IRODORI_SERVICE, IRODORI_TTS,
    QWEN_TTS, QWEN_CUSTOM, QWEN_BASE, QWEN_VOICES, is_irodori_provider, provider_models, speech_voices,
)
from .voice_models import QWEN_DEFAULT_ASSET, QWEN_DEFAULT_VOICE, QWEN_VOICE_PREFIX


class ProviderSpec(NamedTuple):
    plugin: str
    kind: str
    model: str
    title: str
    package: str = ''


PROVIDERS = {
    'speech-input': ProviderSpec(ASR, 'transcription', 'haidass-asr-zh-en', 'Haidass ASR'),
    'speech-irodori': ProviderSpec(IRODORI_TTS, 'speech', irodori.MODEL, 'Haidass Irodori-TTS v5', 'irodori-engine'),
    'speech-output': ProviderSpec(TTS, 'speech', 'umeko-local-tts', 'Umeko Local TTS', 'provider-tts'),
    'speech-qwen3': ProviderSpec(QWEN_TTS, 'speech', QWEN_BASE, 'Haidass Qwen3-TTS', 'qwen3-tts-engine'),
    IRODORI_CAPABILITY: ProviderSpec(IRODORI_SERVICE, 'speech', IRODORI_DEFAULT_MODEL, 'Irodori-TTS'),
    'image-q8': ProviderSpec(IMAGE, 'image', 'haidass-image-q8', 'Haidass 生图 0.2.0 · 轻量版', 'provider-image-q8'),
    'image-bf16': ProviderSpec(IMAGE_BF16, 'image', 'haidass-image-bf16', 'Haidass 生图 0.2.0 · BF16', 'provider-image-bf16'),
}
DEFAULT_VOICE = 'tts-narrator-female'
# GPT-SoVITS first-launch automatic download is disabled; Irodori-TTS is the recommended local TTS engine.
STARTUP_SPEECH = {
    'speech-input': ('asr-engine', 'asr-weights'),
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
        if capability == IRODORI_CAPABILITY:
            return next((record for record in self.b.store.data['providers'] if is_irodori_provider(record)), None)
        return next((record for record in self.b.store.data['providers'] if
                     record.get('localCapability') == capability and record.get('pluginId') == spec.plugin), None)

    def legacy_account(self, capability, managed):
        spec = PROVIDERS[capability]
        # Independent Irodori accounts may use custom checkpoint paths.
        # Never claim one as the library's managed installation.
        if spec.plugin == IRODORI_TTS or (spec.kind in ('image', 'speech') and managed):
            return None
        active = self.b.store.data['multimodal'][spec.kind]['providerId']
        accounts = [row for row in self.b.store.data['providers']
                    if row.get('pluginId') == spec.plugin and not row.get('localCapability')]
        selected = next((row for row in accounts if row['id'] == active), None)
        if selected is None and not managed:
            selected = next((row for row in accounts if row.get('accountLabel')), None)
        return selected

    def affected_accounts(self, capability, asset_id=None, operation=None):
        """Return every configured account that may resolve a managed asset path.

        Account records intentionally contain no secret values.  A matching
        local plugin is therefore conservatively included unless its declared
        capability is unrelated.  This covers managed, legacy and currently
        unselected accounts without keyring or filesystem access.
        """
        spec = PROVIDERS.get(capability)
        if spec is None:
            return []
        kind = spec.kind
        result = []
        for record in self.b.store.data.get('providers', ()):
            if capability == IRODORI_CAPABILITY and is_irodori_provider(record):
                # Migrated speech accounts may predate the pluginId field.
                result.append(record['id'])
                continue
            if record.get('pluginId') != spec.plugin:
                continue
            declared = set(record.get('generationCapabilities') or ())
            if declared and kind not in declared and capability not in declared:
                continue
            if not record.get('localCapability') and operation not in ('removeLegacy', 'migrate', 'installProvider', 'deploy'):
                # Only explicit, public path overrides prove independence. Missing
                # credentials can fall back to the library on every invocation.
                paths = record.get('credentials') or record.get('localPaths') or {}
                fields = ('engine_path', 'model_directory') if spec.plugin in (ASR, TTS) else ()
                if spec.plugin in (IMAGE, IMAGE_BF16):
                    fields = ('archive_dir',)
                if fields and all(self._external(paths.get(field)) for field in fields):
                    continue
            result.append(record['id'])
        return list(dict.fromkeys(result))

    def _external(self, raw):
        if not raw:
            return False
        path = Path(raw)
        return path.is_absolute() and '..' not in path.parts and not path.is_relative_to(self.manager._root)

    @staticmethod
    def can_upgrade(capability, account, version):
        if capability not in ('image-q8', 'image-bf16', 'speech-output', 'speech-qwen3', 'speech-irodori') or not account or not version:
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
            if capability == IRODORI_CAPABILITY:
                iro_service = getattr(self.b, 'irodoriTts', None)
                managed = self.account(capability)
                active = settings['speech']
                enabled = bool(managed and active['providerId'] == managed['id']
                               and active['model'] in IRODORI_MODELS and active['toolEnabled'])
                ready = bool(managed and iro_service is not None and iro_service.is_ready())
                state = 'enabled' if enabled and ready else 'installed' if (managed and ready) else 'missing'
                output.append({'id': capability, 'capability': capability, 'kind': 'providers',
                               'names': ['Irodori-TTS 外部服务', 'Irodori-TTS (External Service)'],
                               'version': '5.0.0', 'state': state,
                               'recommended': False,
                               'removable': bool(managed), 'available': bool(ready),
                               'providerId': managed['id'] if managed else '',
                               'accountName': (managed or {}).get('name', ''), 'downloadBytes': 0})
                continue
            package = rows.get(spec.package) or {}
            bundled = self.bundled_source(spec.plugin) if rows and not spec.package else None
            active = settings[spec.kind]
            managed = self.account(capability)
            legacy = self.legacy_account(capability, managed)
            record = legacy or managed
            upgrade = self.can_upgrade(capability, record, package.get('version'))
            models = (QWEN_CUSTOM, QWEN_BASE, bangdream.MODEL) if spec.plugin == QWEN_TTS else (spec.model,)
            enabled = bool(record and active['providerId'] == record['id']
                           and active['model'] in models and active['toolEnabled']
                           and (spec.kind != 'transcription' or active['voiceInputEnabled']))
            supported = bool(package or bundled) and not any(
                row['capability'] == capability and row['state'] == 'unsupported' for row in rows.values())
            required = [row for row in rows.values() if row['capability'] == capability and not self.optional(row)
                        and row['id'] != DEFAULT_VOICE]
            # An existing preset or band installation can still run independently
            # of the Base assets that a new installation downloads by default.
            enabled = enabled and all(row['state'] == 'installed' for row in required
                                      if row['id'] not in ('qwen3-tts-base', QWEN_DEFAULT_ASSET))
            if capability == 'image-bf16':
                enabled = enabled and bool(rows.get('image-bf16-part2', {}).get('paths', {}).get('model'))
            if spec.plugin == QWEN_TTS and enabled and active['model'] == QWEN_BASE:
                voice = active.get('voice', '')
                enabled = (rows.get('qwen3-tts-base', {}).get('state') == 'installed'
                           and (voice.startswith('clone_') or
                                rows.get(QWEN_VOICE_PREFIX + voice, {}).get('state') == 'installed'))
            if spec.plugin == QWEN_TTS and enabled and active['model'] == bangdream.MODEL:
                enabled = (rows.get(bangdream.ASSET, {}).get('state') == 'installed'
                           and active.get('voice') in bangdream.VOICES)
            if spec.plugin == QWEN_TTS and enabled and active['model'] == QWEN_CUSTOM:
                enabled = rows.get('qwen3-tts-custom', {}).get('state') == 'installed'
            if spec.plugin == TTS and enabled:
                voice = active.get('voice') or 'narrator_female'
                enabled = (voice.startswith('clone_') or any(row['capability'] == capability and self.is_voice(row) and row['state'] == 'installed' and
                              self.voice_entry(row)['id'] == voice for row in rows.values()))
            if package and package not in required:
                required.append(package)
            if spec.plugin == TTS and DEFAULT_VOICE in rows:
                required.append(rows[DEFAULT_VOICE])
            missing_bytes = sum(row.get('source', {}).get('bytes', 0) for row in required
                                if row['state'] in ('missing', 'incomplete'))
            output.append({'id': capability, 'capability': capability, 'kind': 'providers',
                           'recommended': capability == 'speech-irodori',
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
        return row['kind'] == 'weights' and (
            (row['capability'] == 'speech-output' and row['id'].startswith('tts-') and row['id'] != 'tts-shared')
            or (row['capability'] == 'speech-qwen3' and row['id'].startswith(QWEN_VOICE_PREFIX)))

    @classmethod
    def optional(cls, row):
        if row['id'] in ('qwen3-tts-base', QWEN_DEFAULT_ASSET):
            return False
        return row['id'] in ('irodori-ja', irodori.SAKIKO, 'sovits-clone', 'qwen3-tts-custom', bangdream.ASSET) or (
            cls.is_voice(row) and row['id'] != DEFAULT_VOICE)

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
        if weight_id == 'sovits-clone':
            assets.prepare(weight_id, root, publish=False, **options)
        if spec.plugin == QWEN_TTS:
            voice = QWEN_DEFAULT_VOICE
            if weight_id in (bangdream.ASSET, 'qwen3-tts-custom'):
                assets.prepare(weight_id, root, publish=False, **options)
                voice = bangdream.DEFAULT_VOICE if weight_id == bangdream.ASSET else 'vivian'
            elif weight_id.startswith(QWEN_VOICE_PREFIX) and weight_id != QWEN_DEFAULT_ASSET:
                voice_row = assets.prepare(weight_id, root, publish=False, **options)['assets'][0]
                voice = self.voice_entry(voice_row)['id']
        elif spec.plugin == IRODORI_TTS:
            if weight_id == irodori.SAKIKO:
                assets.prepare(weight_id, root, publish=False, **options)
                assets._request(root, 'verify', id=weight_id)
                voice = weight_id
            elif weight_id == 'irodori-ja':
                assets.prepare(weight_id, root, publish=False, **options)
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

    def upgrade(self, capability, identifier, package, *, owner=None):
        # Updating an installed package must not sign in again, switch the active
        # model, reset the chosen speaker or turn a disabled tool back on.
        account = self.account(capability)
        spec = PROVIDERS[capability]
        if (not account or account['id'] != identifier or spec.package != package['id']
                or not self.can_upgrade(capability, account, package['version'])):
            raise ValueError('本地能力版本已变化，请重新检查更新')
        if not self.plugins._import_zip(
                Path(package['paths']['package']).as_uri(), spec.kind, expected=(spec.plugin, package['version']),
                local_capability=capability, upgrade_account=identifier, background=True, owner=owner):
            raise ValueError(self.plugins.importError.get('message') or '本地供应商安装失败')

    def begin(self, deployment, *, automatic=False):
        capability = deployment['capability']
        spec = PROVIDERS[capability]
        blocker = self.manager.operation_blocker('deploy', capability)
        if blocker['blocked']:
            raise ValueError(blocker['message'])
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

    def _qwen_voices(self, account, requested):
        # generationModelLists is the last user-visible subset. A newly deployed
        # model must be checked against the Provider's full list instead.
        configured = provider_models(account, 'speech')
        offered = account.get('generationModels', configured)
        previous = speech_voices(account)
        default = self.manager._rows.get(QWEN_DEFAULT_ASSET, {})
        if (QWEN_BASE not in offered or not self.manager.paths('qwen3-tts-base').get('talker')
                or default.get('state') != 'installed'):
            raise ValueError('请先安装 Qwen3-TTS Base 和默认音色八奈见杏菜（普通话）')
        base = {QWEN_DEFAULT_VOICE: self.voice_entry(default)}
        for entry in previous.get(QWEN_BASE, []):
            base.setdefault(entry['id'], entry)
        selected = QWEN_BASE
        if requested in QWEN_VOICES:
            selected = QWEN_CUSTOM
        elif requested in bangdream.VOICES:
            selected = bangdream.MODEL
        elif requested != QWEN_DEFAULT_VOICE:
            row = self.manager._rows.get(QWEN_VOICE_PREFIX + requested, {})
            if row.get('state') != 'installed':
                raise ValueError('请先部署所选 Qwen3-TTS 音色')
            base[requested] = self.voice_entry(row)

        lists = {QWEN_BASE: list(base.values())}
        for model, asset in ((QWEN_CUSTOM, 'qwen3-tts-custom'), (bangdream.MODEL, bangdream.ASSET)):
            if model != selected and (model not in configured or not previous.get(model)):
                continue
            if model not in offered or not self.manager.paths(asset).get('talker'):
                if model == selected:
                    raise ValueError('请先安装对应的 Qwen3-TTS 权重和供应商：' + asset)
                continue
            if model == QWEN_CUSTOM:
                lists[model] = [{'id': key, 'name': key.replace('_', ' ').title()} for key in QWEN_VOICES]
            else:
                lists[model] = [{'id': key, 'name': name, 'nameZh': zh}
                                for key, (name, zh) in bangdream.VOICES.items()]
        return selected, lists

    def finish(self, identifier, deployment, *, automatic=False):
        capability = deployment['capability']
        spec = PROVIDERS[capability]
        account = self.plugins._record(identifier)
        models = list(provider_models(account, spec.kind))
        if spec.plugin != QWEN_TTS and spec.model not in models:
            raise ValueError('本地供应商未返回预期的模型 ID')
        current = self.b.store.data['multimodal'][spec.kind]
        settings = {'providerId': identifier, 'model': spec.model, 'toolEnabled': True}
        if spec.kind == 'transcription':
            settings['voiceInputEnabled'] = True
        if spec.plugin == IRODORI_TTS:
            irodori.bind_library(self.plugins, identifier, self.manager)
            voices = speech_voices(account).get(spec.model, [])
            settings.update(format='wav', voice=current['voice'] if current['providerId'] == identifier else '')
            if deployment.get('voice') == irodori.SAKIKO:
                path = self.manager.paths(irodori.SAKIKO).get('reference')
                if not path:
                    raise ValueError('请先安装丰川祥子参考音色')
                irodori.set_reference(self.plugins, identifier, irodori.SAKIKO, path)
                voices = [v for v in voices if v['id'] != irodori.SAKIKO] + [irodori.SAKIKO_VOICE]
                choices = {'models': models, 'speechVoiceLists': {spec.model: voices}}
                if not self.plugins.saveGenerationModels(identifier, 'speech', json.dumps(choices), background=automatic):
                    raise ValueError('无法登记已部署音色')
                if not settings['voice']:
                    settings['voice'] = irodori.SAKIKO
        elif spec.kind == 'speech':
            requested = deployment['voice']
            if spec.plugin == QWEN_TTS:
                requested_model, lists = self._qwen_voices(account, requested)
                models = list(lists)
                voices = [v for group in lists.values() for v in group]
            else:
                requested_model = spec.model
                voices = [self.voice_entry(row) for row in self.manager.rows
                          if row['capability'] == capability and self.is_voice(row) and row['state'] == 'installed']
                if not any(row['id'] == requested for row in voices):
                    raise ValueError('请选择已部署的音色')
                entries = {voice['id']: voice for voice in voices}
                entries.update({voice['id']: voice for voice in speech_voices(account).get(spec.model, [])
                                if automatic or voice['id'].startswith('clone_')})
                voices = list(entries.values())
                lists = {**account.get('speechVoiceLists', {}), spec.model: voices}
            choices = {'models': models, 'speechVoiceLists': lists}
            if not self.plugins.saveGenerationModels(identifier, spec.kind, json.dumps(choices), background=automatic):
                raise ValueError('无法登记已部署音色')
            settings.update(format='wav', model=requested_model, voice=requested)
            active_model = current.get('model') or spec.model
            if (current['providerId'] == identifier
                    and any(v['id'] == current['voice'] for v in lists.get(active_model, []))):
                settings.update(model=active_model, voice=current['voice'])
        if (not automatic or not current['providerId']) and not self.b.saveMultimodalSettings(
                json.dumps({spec.kind: settings}), background=automatic):
            raise ValueError('无法启用本地供应商，请在当前任务结束后重新安装')
        return {'providerId': identifier, 'capability': capability, 'model': settings['model'],
                **({'voice': settings['voice'], 'registeredVoices': [row['id'] for row in voices]} if spec.kind == 'speech' else {})}

    def uninstall(self, capability, *, owner=None):
        if capability == IRODORI_CAPABILITY:
            account = self.account(capability)
            iro_service = getattr(self.b, 'irodoriTts', None)
            if iro_service is not None:
                iro_service.stopServer()
            if not account:
                return {'capability': capability}
            identifier = account['id']
            from .generation import generation_config
            from .multimodal_settings import clear_selections
            old_gen_cfg = generation_config(self.b.store.data)
            self.b.store.data['providers'] = [p for p in self.b.store.data['providers'] if p.get('id') != identifier]
            self.b.store.data['multimodal'] = clear_selections(self.b.store.data['multimodal'], {identifier})
            self.b.store.save()
            if generation_config(self.b.store.data) != old_gen_cfg:
                if iro_service is not None and hasattr(iro_service, '_restart_pi_or_defer'):
                    iro_service._restart_pi_or_defer()
                elif hasattr(self.b, '_restart_pi'):
                    self.b._restart_pi()
            if hasattr(self.manager, 'refresh_irodori_rows'):
                self.manager.refresh_irodori_rows()
            self.b.changed.emit()
            if iro_service is not None:
                iro_service.changed.emit()
            return {'capability': capability, 'providerId': identifier}
        spec = PROVIDERS[capability]
        account = self.account(capability)
        if not account:
            return {'capability': capability}
        identifier = account['id']
        # A manually created account may share the same ZIP. Keep its package.
        if len(self.plugins._accounts(spec.plugin, account['pluginVersion'])) > 1:
            self.plugins.remove(identifier, owner=owner)
        else:
            self.plugins.uninstall(spec.plugin, account['pluginVersion'], owner=owner)
        if self.account(capability) is not None:
            raise ValueError('卸载失败，请检查供应商是否仍有任务运行')
        return {'capability': capability, 'providerId': identifier}

    def unregister_removed_voice(self, row, *, owner=None):
        removed_model = {bangdream.ASSET: bangdream.MODEL, 'qwen3-tts-custom': QWEN_CUSTOM}.get(row['id'])
        if row.get('legacyPaths') or (not removed_model and not self.is_voice(row) and row['id'] != irodori.SAKIKO):
            return
        capability = row['capability']
        account = self.account(capability)
        if not account:
            return
        selected = self.b.store.data['multimodal']['speech']
        models = list(provider_models(account, 'speech'))
        if removed_model:
            model = removed_model
            if model not in models:
                return
            # Dropping the model also drops its entire managed voice list.
            models.remove(model)
            settings = {'models': models}
            need_fallback = True
        else:
            if row['id'] == irodori.SAKIKO:
                if not irodori.set_reference(self.plugins, account['id'], irodori.SAKIKO, None):
                    return
                voice, model = irodori.SAKIKO, PROVIDERS[capability].model
            elif capability == 'speech-qwen3':
                voice = row['id'].removeprefix(QWEN_VOICE_PREFIX)
                model = QWEN_BASE
            else:
                voice = row['id'].removeprefix('tts-').replace('-', '_')
                model = PROVIDERS[capability].model
            registered = speech_voices(account).get(model, [])
            remaining = [entry for entry in registered if entry['id'] != voice]
            if len(remaining) == len(registered):
                return
            settings = {'models': models, 'speechVoiceLists': {model: remaining}}
            need_fallback = model == QWEN_BASE and not remaining and selected.get('voice') == voice
        if not self.plugins.saveGenerationModels(account['id'], 'speech', json.dumps(settings), owner=owner):
            raise ValueError('组件已删除，但供应商的音色列表未能更新')
        if need_fallback and selected.get('providerId') == account['id'] and selected.get('model') == model:
            if (model != QWEN_BASE and QWEN_BASE in models and self.manager.paths('qwen3-tts-base')
                    and self.manager.paths(QWEN_DEFAULT_ASSET)):
                fallback = {**selected, 'model': QWEN_BASE, 'voice': QWEN_DEFAULT_VOICE}
            elif QWEN_CUSTOM in models and self.manager.paths('qwen3-tts-custom'):
                fallback = {**selected, 'model': QWEN_CUSTOM, 'voice': 'vivian'}
            else:
                return
            if not self.b.saveMultimodalSettings(json.dumps({'speech': fallback})):
                raise ValueError('音色已删除，请重新选择语音合成模型和音色')

    def weight_deployed(self, row):
        capability = row['capability']
        if row['state'] != 'installed' or capability not in PROVIDERS:
            return False
        account = self.account(capability)
        if not account or not account.get('accountLabel'):
            return False
        package = self.manager._rows.get(PROVIDERS[capability].package, {})
        # Qwen3 updates only replace the engine ZIP. Existing speakers remain
        # deployed with the old engine until the user accepts the update.
        if capability != 'speech-qwen3' and self.can_upgrade(capability, account, package.get('version')):
            return False
        if row['id'] == irodori.SAKIKO:
            return any(v['id'] == irodori.SAKIKO for v in speech_voices(account).get(PROVIDERS[capability].model, ()))
        if row['id'] == bangdream.ASSET:
            return (bangdream.MODEL in provider_models(account, 'speech')
                    and {v['id'] for v in speech_voices(account).get(bangdream.MODEL, [])} == bangdream.VOICES.keys())
        if row['id'] == 'qwen3-tts-custom':
            return (QWEN_CUSTOM in provider_models(account, 'speech')
                    and bool(speech_voices(account).get(QWEN_CUSTOM)))
        if self.is_voice(row):
            model = QWEN_BASE if capability == 'speech-qwen3' else PROVIDERS[capability].model
            if model == QWEN_BASE and not self.manager.paths('qwen3-tts-base'):
                return False
            voice = self.voice_entry(row)['id']
            return any(entry['id'] == voice for entry in speech_voices(account).get(model, ()))
        configured = self.b.store.data['multimodal'][PROVIDERS[capability].kind]
        return configured['providerId'] == account['id'] and configured['toolEnabled']
