"""Persisted desktop presentation, appearance and provider transport settings."""
import copy
import json
import logging
import math
import sys
import urllib.parse
from pathlib import Path
from PySide6.QtCore import QObject, Property, QProcess, Slot, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from .gateway import (
    validate_base_url,
    validate_request_max_retries,
    validate_stream_idle_timeout_seconds,
    validate_stream_max_retries,
)
from umeko_provider_sdk.network import validate_ca_file


class PreferencesMixin:
    @Property('QVariantMap', constant=True)
    def dataLocation(self):
        location = self.store.location
        return {'directory': str(location.directory), 'defaultDirectory': str(location.anchor),
                'fallback': location.unavailable is not None, 'unavailableDirectory': location.unavailable or ''}

    @Slot(QObject)
    def chooseDataDirectory(self, window):
        from PySide6.QtWidgets import QFileDialog
        from .native_folder_dialog import linux_folder_command
        from .update import update_environment
        if getattr(self, '_data_directory_dialog', None) is not None:
            return
        title = ('Choose Umeko data directory' if self.language == 'en' else '选择 Umeko 数据目录')
        current = self.store.location.directory
        x11_window = int(window.winId()) if window and QGuiApplication.platformName() == 'xcb' else 0
        command = linux_folder_command(current, title, x11_window=x11_window)

        def qt_dialog():
            selected = QFileDialog.getExistingDirectory(None, title, str(current), QFileDialog.ShowDirsOnly)
            if selected:
                self.dataDirectoryPicked.emit(selected)

        if not command:
            qt_dialog()
            return
        picker = QProcess(self)
        self._data_directory_dialog = picker
        picker.setProcessEnvironment(update_environment())

        def finished(code, status):
            selected = bytes(picker.readAllStandardOutput()).decode('utf-8', errors='replace').rstrip('\r\n')
            self._data_directory_dialog = None
            picker.deleteLater()
            if code == 0 and status == QProcess.NormalExit and selected:
                self.dataDirectoryPicked.emit(selected)

        def failed(error):
            if error == QProcess.FailedToStart:
                self._data_directory_dialog = None
                picker.deleteLater()
                qt_dialog()

        picker.finished.connect(finished)
        picker.errorOccurred.connect(failed)
        picker.start(command[0], command[1:])

    @Slot(str, result='QVariantMap')
    def inspectDataDirectory(self, path):
        try:
            if not path.strip() or '\0' in path:
                raise ValueError('请输入有效的绝对目录路径。')
            target = Path(path).expanduser()
            if not target.is_absolute():
                raise ValueError('请输入有效的绝对目录路径。')
            target = target.resolve()
            if target.exists() and not target.is_dir():
                raise ValueError('该路径指向文件。请选择或输入目录。')
            return {'directory': str(target), 'missing': not target.is_dir()}
        except (OSError, ValueError, RuntimeError) as error:
            self.toast.emit(str(error))
            return {}

    @Slot(str, bool, result=bool)
    def moveDataLocation(self, path, create_missing):
        if not self._owns_profile_lock:
            self.toast.emit('请在主 Umeko 窗口中迁移数据目录。')
            return False
        if not Path(path).is_absolute():
            return False
        if self.appAbout.busy or self.appAbout.preview.busy:
            self.toast.emit('请等当前应用更新操作结束后再迁移。')
            return False
        return self.appAbout.updater.migrate(Path(path), create_missing=create_missing)

    @Slot(str, result=int)
    def checkGitBash(self, path):
        if sys.platform != 'win32':
            return 0
        from .git_for_windows import probe_git_bash
        serial = getattr(self, '_git_bash_check_serial', 0) + 1
        self._git_bash_check_serial = serial
        self._job(f'desktop-git-bash-check:{serial}', lambda: probe_git_bash(path.strip()))
        return serial

    @Slot()
    def configureCliPath(self):
        from .cli_path import configure_path, packaged_cli
        try:
            launcher = packaged_cli()
            if launcher is None:
                raise ValueError('packaged CLI launcher unavailable')
            configure_path(launcher)
        except (OSError, ValueError, KeyError) as error:
            logging.getLogger(__name__).warning('Could not configure CLI PATH: %s', error)
            self.toast.emit('无法配置 CLI 到 PATH，请参照 Umeko CLI 与 ACP 文档手动设置。')
        else:
            self.toast.emit('已配置 CLI 到 PATH，请关闭并重新打开终端。')

    @Slot(str, result=bool)
    def saveRequestHeaders(self, raw):
        from .request_headers import validate
        old = self.store.data.get('requestHeaders')
        snapshots = []
        try:
            value = validate(json.loads(raw))
            if value == old:
                return True
            self.store.data['requestHeaders'] = value
            from .model_context import reset_route
            snapshots = [(p, copy.deepcopy(p)) for p in self.store.data.get('providers', [])
                         if p.get('api') in ('openai', 'anthropic')]
            for p, _ in snapshots:
                reset_route(p)
            self.store.save()
        except (ValueError, OSError, RuntimeError) as error:
            for p, snapshot in snapshots:
                p.clear()
                p.update(snapshot)
            if old is None:
                self.store.data.pop('requestHeaders', None)
            else:
                self.store.data['requestHeaders'] = old
            self.toast.emit(str(error))
            return False
        if hasattr(self, '_context_discovery'):
            for p, _ in snapshots:
                self._context_discovery.invalidate(p, p['models'])
            self._context_discovery.changed.emit()
        self.changed.emit()
        self.toast.emit('请求头已保存，将用于后续模型请求')
        return True

    @Slot(int, result=bool)
    def setSessionCacheSize(self, size):
        if type(size) is not int or not 0 <= size <= 2147483647:
            return False
        ui = self.store.data['ui']
        previous = ui['sessionCacheSize']
        if previous == size:
            return True
        ui['sessionCacheSize'] = size
        try:
            self.store.save()
        except (OSError, RuntimeError) as error:
            ui['sessionCacheSize'] = previous
            self.toast.emit(str(error))
            return False
        self._pool.limit = size
        self._pool.trim()
        self.browserSessions.trim()
        self.changed.emit()
        return True

    def configure_speech_voice(self, config, generation_context_id=None):
        from .generation import selection
        from .multimodal_settings import is_irodori_provider, speech_voices

        if not isinstance(config, dict) or set(config) - {'voice'}:
            raise ValueError('语音配置仅支持 voice / Speech config only supports voice')
        contexts = getattr(self.gateway, 'generation_contexts', None)
        snapshot = bool(generation_context_id and contexts is not None)
        if snapshot:
            # request_data validates revocation and reconstructs the provider
            # from the task's immutable selection plus current credentials.
            provider, model, speech = selection(
                contexts.request_data(generation_context_id, 'speech'), 'speech')
        else:
            provider, model, speech = selection(self.store.data, 'speech')
        if not speech['toolEnabled']:
            raise ValueError('语音生成工具已关闭 / Speech generation is disabled')
        voices = list(speech_voices(provider).get(model, []))
        current = speech['voice']
        if current and not any(row['id'] == current for row in voices):
            voices.append({'id': current, 'name': current})
        provider_default = provider.get('api') == 'plugin' or is_irodori_provider(provider)
        if 'voice' in config:
            voice = config['voice']
            if not isinstance(voice, str) or not (any(row['id'] == voice for row in voices) or (voice == '' and provider_default)):
                raise ValueError('请选择当前模型的音色 ID / Select a voice ID for the current model')
            if voice != current:
                # Only save the voice so this can take effect during a running tool turn.
                live = self.store.data['multimodal']['speech']
                if not snapshot or (live.get('providerId') == provider['id'] and live.get('model') == model):
                    previous = self.store.data['multimodal']
                    self.store.data['multimodal'] = {**previous, 'speech': {**previous['speech'], 'voice': voice}}
                    try:
                        self.store.save()
                    except (OSError, ValueError, RuntimeError):
                        self.store.data['multimodal'] = previous
                        raise
                    self.changed.emit()
                current = voice
            if snapshot:
                contexts.override_speech_voice(generation_context_id, voice, provider_id=provider['id'])
        return {'provider': provider['name'], 'model': model, 'voice': current,
                'voices': voices, 'providerDefaultAvailable': provider_default}

    def _notify_deferred_apply(self, deferred):
        if isinstance(deferred, int) and deferred > 0:
            self.toast.emit('配置已保存，运行中的任务结束后将使用新设置。')

    @Slot(str, result=bool)
    def saveMultimodalSettings(self, raw, *, background=False):
        from .multimodal_settings import DEFAULTS, default_speech_voice, is_gemini_chat_provider, is_irodori_provider, normalize, provider_models, speech_options, validate
        from .generation import capabilities, generation_config, multimodal_tools_config
        old = self.store.data['multimodal']
        try:
            patch = validate(json.loads(raw))
            value = normalize({kind: {**row, **patch.get(kind, {})} for kind, row in old.items()})
            for kind in patch:
                row = value[kind]
                selection_changed = (row['providerId'], row['model']) != (old[kind]['providerId'], old[kind]['model'])
                if kind == 'transcription':
                    correction = (row['correctionProviderId'], row['correctionModel'])
                    if not correction[0]:
                        row['correctionModel'] = ''
                    elif not any((model['providerId'], model['model']) == correction
                                 for model in self.transcriptionCorrectionModels):
                        raise ValueError('请选择已配置的聊天模型用于文本纠错')
                if not row['providerId']:
                    row['model'] = ''
                    if kind == 'transcription':
                        if row.get('voiceInputEnabled') and 'voiceInputEnabled' in patch.get('transcription', {}):
                            raise ValueError('请先选择语音转写模型后再开启语音输入')
                        row['voiceInputEnabled'] = False
                    if kind == 'speech':
                        row['voice'] = ''
                    continue
                if kind == 'audioUnderstanding':
                    if not any((m['providerId'], m['model']) == (row['providerId'], row['model'])
                               for m in self.auxiliaryAudioModels):
                        raise ValueError('请选择已配置且支持音频输入的模型')
                    continue
                provider = self.gateway.provider(row['providerId'])
                if not provider or kind not in capabilities(provider):
                    raise ValueError('请选择支持语音转写的供应商' if kind == 'transcription' else '请选择支持该生成功能的供应商')
                if not row['model']:
                    raise ValueError('请输入模型 ID')
                if kind == 'transcription' and row['model'] not in provider_models(provider, kind):
                    raise ValueError('请选择已配置的语音转写模型')
                if kind == 'image' and (provider.get('api') == 'image' or is_gemini_chat_provider(provider)):
                    from .image_providers import parameters
                    try:
                        parameters(provider, row['model'], row)
                    except ValueError:
                        if not selection_changed or {'size', 'quality', 'count', 'format'} & patch[kind].keys():
                            raise
                        row.update({key: DEFAULTS['image'][key] for key in ('size', 'quality', 'count', 'format')})
                        parameters(provider, row['model'], row)
                if kind == 'speech':
                    if (is_irodori_provider(provider) and (selection_changed or (
                            row['toolEnabled'] and not old[kind]['toolEnabled'])) and not self.irodoriTts.is_ready()):
                        from .irodori_tts import IRODORI_NOT_READY
                        raise ValueError(IRODORI_NOT_READY)
                    if selection_changed and 'voice' not in patch[kind]:
                        row['voice'] = default_speech_voice(provider, row['model'])
                    value[kind] = speech_options(provider, row)
            if value == old:
                return True
            tools = (generation_config(self.store.data), multimodal_tools_config(self.store.data))
            self.store.data['multimodal'] = value
            self.store.save()
        except (ValueError, OSError, RuntimeError) as error:
            self.store.data['multimodal'] = old
            if background:
                raise
            self.toast.emit(str(error))
            return False
        if (old['speech']['providerId'] != value['speech']['providerId']
                and is_irodori_provider(self.gateway.provider(old['speech']['providerId']))):
            if self.irodoriTts.server.running:
                self.irodoriTts.server.stop()
            self.localCapabilities.refresh_irodori_rows()
            self.irodoriTts.changed.emit()
        if (generation_config(self.store.data), multimodal_tools_config(self.store.data)) != tools:
            self._notify_deferred_apply(self._restart_pi())
        elif (any(old[kind] != row for kind, row in value.items() if kind != 'transcription')
              or (tools[0].get('transcription') and
                  old['transcription']['providerId'] != value['transcription']['providerId'])):
            # Mic capture and correction take their own snapshot per recording.
            # A chat only has a pending ASR change if its tool was configured.
            self._notify_deferred_apply(sum(1 for r in self._pool.records.values() if self._pool.protected(r)))
        self.changed.emit()
        return True

    @Slot(str, result=bool)
    def saveDesktopSettings(self, raw):
        from .desktop_preferences import validate_patch
        try:
            patch = validate_patch(json.loads(raw))
        except ValueError as error:
            self.toast.emit(str(error))
            return False
        return self._save_desktop_settings(patch)

    def _save_desktop_settings(self, patch):
        from .desktop_preferences import normalize
        from .webview import configuration
        old = self.store.data['desktop']
        patch = dict(patch)
        policy = patch.pop('agent', {}).get('compaction')
        agent = self.store.data.get('agent', {})
        previous = agent.get('compaction')
        revoked = []
        try:
            value = normalize({**old, **patch})
            if sys.platform == 'win32' and value['preferGitBash'] and {'preferGitBash', 'gitBashPath'} & patch.keys():
                from .git_for_windows import find_git_bash
                if not find_git_bash(value['gitBashPath']):
                    raise ValueError('找不到 Git for Windows 的 bash.exe。请将 Git Bash 加入 PATH，或填写 bash.exe 的完整路径。')
            if policy is not None:
                from .compaction_policy import DEFAULTS
                agent['compaction'] = {**DEFAULTS, **(previous or {}), **policy}
            if value == old and previous == agent.get('compaction'): return True
            self.store.data['desktop'] = value
            if (old.get('browserUseEnabled') and not value['browserUseEnabled']
                    or old['webDisplay'] != value['webDisplay'] and value['webDisplay'] == 'external'):
                for meta in self.store.data.get('sessionMeta', {}).values():
                    if 'browserUseSession' in meta:
                        revoked.append((meta, meta.pop('browserUseSession')))
            self.store.save()
        except (ValueError, OSError, RuntimeError) as error:
            for meta, grant in revoked:
                meta['browserUseSession'] = grant
            self.store.data['desktop'] = old
            if previous is None:
                agent.pop('compaction', None)
            else:
                agent['compaction'] = previous
            self.toast.emit(str(error)); return False
        if policy is not None and (pool := getattr(self, '_pool', None)):
            for record in tuple(pool.records.values()):
                if record.process:
                    pool.write(record, {'type':'compaction_settings', 'settings':agent['compaction']})
        web_changed = any(value[key] != old[key] for key in ('autoOpenSubmissions', 'webDisplay'))
        if web_changed:
            self.documentPreview.refreshWebPolicy()
        if web_changed or any(value[key] != old.get(key) for key in ('browserUseEnabled', 'browserUseReadOnly')):
            self._publish_web_policy()
        if old['remoteWorkspaceEnabled'] != value['remoteWorkspaceEnabled']:
            self._remote_workspace_tools_changed()
            self.localCapabilities.remote_workspace_changed(value['remoteWorkspaceEnabled'])
        if (old.get('externalPiEnabled') != value.get('externalPiEnabled')
                or old.get('externalPiPath') != value.get('externalPiPath')):
            if hasattr(self, 'refreshExternalPi') and (
                    old.get('externalPiPath') != value.get('externalPiPath') or value.get('externalPiEnabled')):
                self.refreshExternalPi()
            elif hasattr(self, 'externalPiChanged'):
                self.externalPiChanged.emit()
        if (old.get('taskCompletionSoundEnabled') and not value['taskCompletionSoundEnabled']
                and (sound := getattr(self, '_task_completion_sound', None)) is not None and not sound.selecting):
            sound.stop()
        if old.get('soundVolume', 70) != value.get('soundVolume', 70):
            vol = value.get('soundVolume', 70) / 100.0
            if (sound := getattr(self, '_task_completion_sound', None)) is not None:
                sound.set_volume(vol)
            if (plugins := getattr(self, 'desktopPlugins', None)) is not None and getattr(plugins, 'pet', None) is not None:
                plugins.pet._voice.set_volume(vol)
                if bridge := getattr(plugins.pet, 'external_bridge', None):
                    bridge.refresh()
        if sys.platform == 'win32':
            power_shell_changed = value['powerShellEnabled'] != old.get('powerShellEnabled', True)
            if power_shell_changed or any(value[key] != old[key] for key in ('preferGitBash', 'gitBashPath')):
                self.windowsSandbox.publish()
            if power_shell_changed:
                self._restart_pi()
        if old.get('autoTitleEnabled', True) and not value['autoTitleEnabled']:
            titles = getattr(self, '_titles', None)
            if titles is not None:
                titles.cancel_all()
        if old.get('autoCollapseProjectSessions', True) != value['autoCollapseProjectSessions']:
            # Reset temporary "show all" choices, leaving manually folded folders alone.
            self._expanded_projects.clear()
            self._refresh_sidebar()
        if (pool := getattr(self, '_pool', None)):
            limit = self.desktopSettings['subagentConcurrency']
            if pool.subagent_admission.limit != limit:
                pool.subagent_admission.set_limit(limit)
        self.desktopSettingsChanged.emit()
        if old['webDisplay'] != value['webDisplay'] and value['webDisplay'] == 'embedded' and configuration().get('disabled'):
            self.toast.emit('重启 Umeko 后可使用内置网页预览')
        return True

    def _publish_web_policy(self):
        from .webview import configuration
        if pool := getattr(self, '_pool', None):
            self.agentResourcesChanged.emit()
            policy = configuration(self.store.data['desktop'])
            for record in tuple(pool.records.values()):
                if record.process:
                    pool.write(record, {'type':'desktop_settings', 'webview':policy})

    def _remote_network_settings_changed(self):
        from .remote_environments import network_config
        self.remoteEnvironmentsChanged.emit()
        payload = {'type': 'desktop_settings', 'remoteNetwork': network_config(self.store)}
        self._remote_service.refresh_network()
        for record in tuple(self._pool.records.values()):
            if record.process:
                self._pool.write(record, payload)

    def _save_remote_network_setting(self, name, value):
        old = self.store.data.get(name)
        if old == value:
            return True
        self.store.data[name] = value
        try:
            self.store.save()
        except (OSError, RuntimeError) as error:
            if old is None:
                self.store.data.pop(name, None)
            else:
                self.store.data[name] = old
            self.toast.emit(str(error))
            return False
        self._remote_network_settings_changed()
        return True

    @Slot(bool, result=bool)
    def setRemoteNetworkEnabled(self, enabled):
        return self._save_remote_network_setting('remoteNetworkEnabled', enabled)

    @Slot(str, result=bool)
    def setRemoteNetworkProxy(self, address):
        address = address.strip()
        if address:
            try:
                value = urllib.parse.urlsplit(address)
                valid = (value.scheme in ('http', 'https', 'socks5', 'socks5h') and value.hostname
                         and value.port != 0 and not value.username and not value.password
                         and value.path in ('', '/') and not value.query and not value.fragment)
            except ValueError:
                valid = False
            if not valid:
                self.toast.emit('请输入不含凭据的 HTTP、HTTPS 或 SOCKS5 代理地址')
                return False
        return self._save_remote_network_setting('remoteNetworkProxy', address)

    def _open_browser(self, url):
        try:
            if QDesktopServices.openUrl(url): return True
        except OSError: pass
        self.toast.emit('无法打开系统默认浏览器')
        return False

    @Slot(str, str, result=bool)
    def openWebPreview(self, raw, title):
        url = self.normalizeWebUrl(raw)
        if not url: return False
        if self.store.data['desktop']['webDisplay'] == 'external':
            return self._open_browser(QUrl(url))
        if not self.webviewAvailable:
            self.toast.emit('网页预览组件尚未安装或无法加载'); return False
        self.webRequested.emit(url, title)
        return True

    @Slot(str, result=bool)
    def openExternalHtml(self, raw):
        path = Path(raw)
        if self.store.data['desktop']['webDisplay'] != 'external' or path.suffix.lower() not in ('.html', '.htm'):
            return False
        if path.is_absolute() and path.is_file():
            self._open_browser(QUrl.fromLocalFile(str(path)))
        else:
            self.toast.emit('文件已移动或不存在')
        return True

    @Slot(str)
    def setLanguage(self, language):
        if language not in ('zh', 'en') or language == self.language:
            return
        self.store.data['ui']['language'] = language
        self.store.save()
        # Pi's extension UI language is read in its startup payload.
        self._restart_pi()
        self.appearanceChanged.emit()

    @Slot(float)
    def setFontScale(self, scale):
        if not math.isfinite(scale):
            return
        scale = round(max(.3, min(2., scale)), 2)
        if scale == self.fontScale:
            return
        self.store.data['ui']['fontScale'] = scale
        self.appearanceChanged.emit()
        self._appearance_save.start()

    @Slot(str)
    def setLineSpacing(self, spacing):
        if spacing not in ('compact', 'standard', 'relaxed') or spacing == self.lineSpacing:
            return
        self.store.data['ui']['lineSpacing'] = spacing
        self.appearanceChanged.emit()
        self._appearance_save.start()

    @Slot(str)
    def setIconStyle(self, style):
        if style not in ('color', 'line', 'full') or style == self.iconStyle:
            return
        self.store.data['ui']['iconStyle'] = style
        self.appearanceChanged.emit()
        self._appearance_save.start()

    @Slot(str, str, str, result=bool)
    def setProviderProxy(self, identifier, mode, address):
        provider = self.gateway.provider(identifier) or {}
        return self.setProviderNetwork(identifier, mode, address, provider.get('proxy', {}).get('caFile', ''))

    @Slot(str, str, result=bool)
    def setProviderCertificate(self, identifier, ca_file):
        proxy = (self.gateway.provider(identifier) or {}).get('proxy', {})
        return self.setProviderNetwork(identifier, proxy.get('mode', 'system'), proxy.get('url', ''), ca_file)

    @Slot(str, str, str, str, result=bool)
    def setProviderNetwork(self, identifier, mode, address, ca_file):
        return self._save_provider_network(identifier, mode, address, ca_file, update_timeout=False)

    @Slot(str, str, str, str, str, result=bool)
    def setProviderNetworkWithTimeout(self, identifier, mode, address, ca_file, stream_idle_timeout_sec):
        return self._save_provider_network(identifier, mode, address, ca_file,
                                           stream_idle_timeout_sec=stream_idle_timeout_sec, update_timeout=True)

    @Slot(str, str, str, str, str, str, str, result=bool)
    def setProviderNetworkConfig(self, identifier, mode, address, ca_file,
                                 stream_idle_timeout_sec, stream_max_retries, request_max_retries):
        return self._save_provider_network(
            identifier, mode, address, ca_file,
            stream_idle_timeout_sec=stream_idle_timeout_sec,
            stream_max_retries=stream_max_retries,
            request_max_retries=request_max_retries,
            update_timeout=True,
            update_retries=True,
        )

    @Slot(str, result="QVariantMap")
    def providerNetworkConfig(self, identifier):
        provider = self.gateway.provider(identifier) or {}
        return {key: provider[key] for key in ("name", "proxy", "streamIdleTimeoutMs",
                "streamMaxRetries", "requestMaxRetries") if key in provider}

    @Slot(str, str, str, str, result=bool)
    def setProviderTimeouts(self, identifier, stream_idle_timeout_sec, stream_max_retries, request_max_retries):
        proxy = (self.gateway.provider(identifier) or {}).get('proxy', {})
        return self._save_provider_network(
            identifier,
            proxy.get('mode', 'system'),
            proxy.get('url', ''),
            proxy.get('caFile', ''),
            stream_idle_timeout_sec=stream_idle_timeout_sec,
            stream_max_retries=stream_max_retries,
            request_max_retries=request_max_retries,
            update_timeout=True,
            update_retries=True,
        )

    def _save_provider_network(self, identifier, mode, address, ca_file,
                               stream_idle_timeout_sec='', stream_max_retries='', request_max_retries='',
                               *, update_timeout=False, update_retries=False):
        try:
            provider = self.gateway.provider(identifier)
            if not provider or mode not in ('system', 'direct', 'custom'):
                raise ValueError('代理设置无效')
            if self._models_busy(identifier):
                raise ValueError('该供应商仍有任务运行')
            if provider['api'] == 'plugin':
                self._provider_plugins._idle(identifier)
            url = validate_base_url(address) if mode == 'custom' else ''
            if url and urllib.parse.urlsplit(url).path not in ('', '/'):
                raise ValueError('请输入有效的 HTTP / HTTPS 代理地址')
            if url:
                port = urllib.parse.urlsplit(url).port
                if port is not None and not 1 <= port <= 65535:
                    raise ValueError('请输入有效的 HTTP / HTTPS 代理地址')
            ca_file = validate_ca_file(ca_file)
            timeout_ms = validate_stream_idle_timeout_seconds(stream_idle_timeout_sec) if update_timeout else None
            stream_retries = validate_stream_max_retries(stream_max_retries) if update_retries else None
            request_retries = validate_request_max_retries(request_max_retries) if update_retries else None
            proxy = {'mode': mode, 'url': url, **({'caFile': ca_file} if ca_file else {})}
            if proxy != provider.get('proxy'):
                from .model_context import reset_route
                reset_route(provider)
            provider['proxy'] = proxy
            if update_timeout:
                if timeout_ms is None:
                    provider.pop('streamIdleTimeoutMs', None)
                else:
                    provider['streamIdleTimeoutMs'] = timeout_ms
            if update_retries:
                if stream_retries is None:
                    provider.pop('streamMaxRetries', None)
                else:
                    provider['streamMaxRetries'] = stream_retries
                if request_retries is None:
                    provider.pop('requestMaxRetries', None)
                else:
                    provider['requestMaxRetries'] = request_retries
            if provider['api'] == 'plugin':
                self._provider_plugins._invalidate(identifier)
            self.store.save()
            self._restart_pi()
            self.changed.emit()
            return True
        except (ValueError, RuntimeError) as error:
            self.toast.emit(str(error))
            return False

    @Slot(str, result=str)
    def requestReport(self, identifier):
        return self.gateway.diagnostics.read(identifier)

    @Slot(str)
    def showRequestDetails(self, identifier):
        self.requestDetailsRequested.emit(identifier)
