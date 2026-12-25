"""Background release checks and verified downloads of public application updates."""
from __future__ import annotations

import json
import threading
import subprocess
import re
import ssl
import urllib.error
import urllib.request
from datetime import datetime

from pathlib import Path
from PySide6.QtCore import QObject, Property, Signal, Slot, Qt, QUrl, QTimer, QStandardPaths
from PySide6.QtGui import QDesktopServices, QGuiApplication
from umeko_provider_sdk.network import system_tls_context

from . import native_diagnostics
from .project_info import VERSION, PROJECT_URL, AUTHOR_URL, RELEASES_URL, RELEASE_API, project_info
from .update_channel import normalize_custom_channel_url, resolve_custom_download_url, url_origin
from .update_download import platform_target, select_asset, download_asset
from .update import AppUpdater
from .update_proxy import system_proxy


def version_key(value):
    match = re.fullmatch(r"[vV]?(0|[1-9]\d*)\.(0|[1-9]\d*)(?:\.(0|[1-9]\d*))?(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", str(value), re.ASCII)
    if not match:
        return None
    major, minor, patch, pre = match.groups()
    prerelease = tuple((0, int(part)) if part.isdigit() else (1, part) for part in pre.split(".")) if pre else ()
    return int(major), int(minor), int(patch or 0), 0 if pre else 1, prerelease


class UpdateNetworkError(ValueError):
    pass


def _release_metadata(proxy):
    request = urllib.request.Request(RELEASE_API, headers={
        "Accept": "application/vnd.github+json", "User-Agent": "Umeko/" + VERSION,
        "X-GitHub-Api-Version": "2026-03-10",
    })
    if proxy.startswith(('socks5:', 'socks5h:', 'https:')):
        from .pi_runtime import node_executable, node_environment, CREATE_NO_WINDOW
        from .windows_job import run_managed
        environment = node_environment(); environment['UMEKO_UPDATE_PROXY'] = proxy
        response = run_managed([node_executable(), str(Path(__file__).resolve().parents[1]/'runtime/update-engine.mjs'), 'metadata', RELEASE_API],
            env=environment, capture_output=True, text=True, timeout=70, creationflags=CREATE_NO_WINDOW)
        value = json.loads(response.stdout)
        if value.get('state') == 'error': raise UpdateNetworkError(value.get('message') or '更新网络连接失败')
        if value.get('code') != 200: raise urllib.error.HTTPError(RELEASE_API, value.get('code', 0), '', {}, None)
        return value['body'].encode('utf-8')
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({'https':proxy} if proxy else {}),
                                         urllib.request.HTTPSHandler(context=system_tls_context()))
    with opener.open(request, timeout=20) as response:
        return response.read(2 * 1024 * 1024 + 1)


def _custom_release_metadata(manifest_url, proxy):
    headers = {
        "Accept": "application/json",
        "User-Agent": "Umeko/" + VERSION,
        "X-Umeko-Version": VERSION,
        "X-Umeko-Platform": platform_target(),
    }
    request = urllib.request.Request(manifest_url, headers=headers)
    if proxy.startswith(('socks5:', 'socks5h:', 'https:')):
        from .pi_runtime import node_executable, node_environment, CREATE_NO_WINDOW
        from .windows_job import run_managed
        environment = node_environment(); environment['UMEKO_UPDATE_PROXY'] = proxy
        response = run_managed(
            [node_executable(), str(Path(__file__).resolve().parents[1] / 'runtime/update-engine.mjs'),
             'metadata', manifest_url, '--custom'],
            env=environment, capture_output=True, text=True, timeout=70, creationflags=CREATE_NO_WINDOW,
        )
        value = json.loads(response.stdout)
        if value.get('state') == 'error': raise UpdateNetworkError(value.get('message') or '更新网络连接失败')
        if value.get('code') != 200: raise urllib.error.HTTPError(manifest_url, value.get('code', 0), '', {}, None)
        return value['body'].encode('utf-8')
    handlers = [urllib.request.HTTPSHandler(context=system_tls_context())]
    if proxy:
        handlers.insert(0, urllib.request.ProxyHandler({'http': proxy, 'https': proxy}))
    else:
        handlers.insert(0, urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    with opener.open(request, timeout=20) as response:
        return response.read(2 * 1024 * 1024 + 1)


def fetch_custom_release(custom_url):
    try:
        normalized_url, manifest_url, allowed_origin = normalize_custom_channel_url(custom_url)
    except ValueError as error:
        return {"state": "error", "message": str(error), "source": "custom"}
    try:
        proxy = system_proxy(manifest_url)
        try:
            raw = _custom_release_metadata(manifest_url, proxy)
        except (OSError, subprocess.TimeoutExpired) as error:
            if not proxy or isinstance(error, urllib.error.HTTPError):
                raise
            try:
                raw = _custom_release_metadata(manifest_url, '')
            except OSError:
                if isinstance(getattr(error, 'reason', error), ssl.SSLCertVerificationError):
                    raise error
                raise
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Oversized release metadata")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("Invalid release metadata")
        target = platform_target()
        asset = select_asset(data, PROJECT_URL, target, custom_channel_url=normalized_url)
        tag = str((asset.get("version") if asset else "") or data.get("tag_name") or data.get("version") or "").strip()
        if tag and not tag.startswith(("v", "V")):
            tag = "v" + tag
        if not tag:
            return {"state": "unpublished", "message": "第三方更新通道暂未发布可用版本。", "url": normalized_url, "source": "custom"}
        latest = version_key(tag)
        raw_html = str(data.get("html_url") or "")
        page_url = resolve_custom_download_url(raw_html, normalized_url) if raw_html else normalized_url
        if not page_url or url_origin(page_url) != allowed_origin:
            page_url = normalized_url
        if latest is None:
            state, message = "unknown", "发现第三方通道版本 " + tag + "，请确认版本信息。"
        elif latest > version_key(VERSION):
            state, message = "available", "发现新版本 " + tag
        elif latest == version_key(VERSION):
            state, message = "current", "当前已是第三方通道最新版本。"
        else:
            state, message = "ahead", "当前构建版本高于第三方通道最新版本（" + tag + "）。"
        return {
            "state": state, "message": message, "version": tag, "url": page_url,
            "notes": str(data.get("body") or ""), "asset": asset, "source": "custom",
        }
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return {"state": "unpublished", "message": "第三方更新通道暂未发布版本或地址不存在（HTTP 404）。", "url": normalized_url, "source": "custom"}
        if error.code in (401, 403):
            return {"state": "error", "message": f"第三方更新通道拒绝访问（HTTP {error.code}），请检查网关配置。", "url": normalized_url, "source": "custom"}
        return {"state": "error", "message": f"第三方更新通道返回异常（HTTP {error.code}），请稍后重试。", "url": normalized_url, "source": "custom"}
    except UpdateNetworkError as error:
        return {"state": "error", "message": str(error), "url": normalized_url, "source": "custom"}
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        cause = getattr(error, 'reason', error)
        if isinstance(cause, ssl.SSLCertVerificationError):
            return {'state': 'error', 'message': '无法验证第三方更新服务器证书（已使用系统信任证书），请检查系统时间或安装内网根证书。', 'url': normalized_url, 'source': 'custom'}
        return {"state": "error", "message": "检查第三方更新通道失败，请检查网址与网络连接后重试。", "url": normalized_url, "source": "custom"}


def fetch_latest_release():
    try:
        proxy = system_proxy(RELEASE_API)
        try:
            raw = _release_metadata(proxy)
        except (OSError, subprocess.TimeoutExpired) as error:
            if not proxy or isinstance(error, urllib.error.HTTPError):
                raise
            try:
                raw = _release_metadata('')
            except OSError:
                if isinstance(getattr(error, 'reason', error), ssl.SSLCertVerificationError):
                    raise error
                raise
        if len(raw) > 2 * 1024 * 1024:
            raise ValueError("Oversized release metadata")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
            raise ValueError("Expected a published stable release")
        tag = str(data.get("tag_name", ""))
        latest = version_key(tag)
        if not tag:
            raise ValueError("Missing release tag")
        url = str(data.get("html_url", ""))
        if not url.startswith(PROJECT_URL + "/releases/tag/"):
            url = RELEASES_URL
        if latest is None:
            state, message = "unknown", "发现发布版本 " + tag + "，请前往发布页确认。"
        elif latest > version_key(VERSION):
            state, message = "available", "发现新版本 " + tag
        elif latest == version_key(VERSION):
            state, message = "current", "当前已是最新正式版本。"
        else:
            state, message = "ahead", "当前构建版本高于最新正式版（" + tag + "）。"
        return {"state": state, "message": message, "version": tag, "url": url, "notes": str(data.get("body") or ""),
                "asset": select_asset(data, PROJECT_URL, platform_target())}
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return {"state": "unpublished", "message": "项目暂未发布正式版本，可前往 GitHub 发布页查看。"}
        if error.code in (403, 429):
            return {"state": "error", "message": "GitHub 请求受限，请稍后重试。"}
        return {"state": "error", "message": "GitHub 暂时无法提供版本信息，请稍后重试。"}
    except UpdateNetworkError as error:
        return {'state':'error', 'message':str(error)}
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        cause = getattr(error, 'reason', error)
        if isinstance(cause, ssl.SSLCertVerificationError):
            return {'state':'error', 'message':'无法验证更新服务器证书（已使用系统信任证书），请检查系统时间，并确认内网根证书已安装到系统受信任的根证书颁发机构。'}
        return {"state": "error", "message": "检查失败，请检查网络后重试，或直接查看 GitHub 发布页。"}


class AppAbout(QObject):
    changed = Signal()
    downloadProgress = Signal(object)
    nativeDiagnosticsChanged = Signal()
    _nativeDirty = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self._preview = None
        self._info = None
        self._busy, self._release, self._checked_at = False, {}, ""
        self._download = {}
        self._download_running = False
        self._installation = {}
        self._custom_channel_error = ""
        self._download_cancel = threading.Event()
        self.updater = AppUpdater(controller)
        self.updater.changed.connect(self._install_changed)
        self._automatic = QTimer(self)
        self._automatic.setInterval(6*60*60*1000)
        self._automatic.timeout.connect(self.checkUpdates)
        self.downloadProgress.connect(self._progress)
        self._nativeDirty.connect(self._emit_native_diagnostics, Qt.QueuedConnection)
        self._native_listener = self._on_native_diagnostics_updated
        native_diagnostics.subscribe(self._native_listener)
        self.destroyed.connect(self._unsubscribe_native_diagnostics)
        controller.jobDone.connect(self._finished)

    def _on_native_diagnostics_updated(self):
        try:
            self._nativeDirty.emit()
        except RuntimeError:
            pass

    def _unsubscribe_native_diagnostics(self):
        native_diagnostics.unsubscribe(self._native_listener)

    @Slot()
    def _emit_native_diagnostics(self):
        if not getattr(self.controller, '_closing', False):
            self.nativeDiagnosticsChanged.emit()

    @Property("QVariantList", notify=nativeDiagnosticsChanged)
    def nativeFallbacks(self):
        return native_diagnostics.fallbacks(self.controller.root, probe=True)

    @Property(bool, notify=nativeDiagnosticsChanged)
    def hasNativeFallbacks(self):
        return bool(self.nativeFallbacks)

    @Property(str, notify=nativeDiagnosticsChanged)
    def nativeDebugReport(self):
        return native_diagnostics.debug_report(self.info, self.controller.root, probe=True)

    @Slot()
    def refreshNativeDiagnostics(self):
        native_diagnostics.probe_all(self.controller.root)
        self.nativeDiagnosticsChanged.emit()

    @Slot()
    def copyNativeDiagnostics(self):
        QGuiApplication.clipboard().setText(self.nativeDebugReport)
        self.controller.toast.emit("已复制原生模块调试信息")

    @Property("QVariantMap", constant=True)
    def info(self):
        if self._info is None:
            self._info = project_info(self.controller.root)
        return self._info

    @Property(QObject, constant=True)
    def preview(self):
        if self._preview is None:
            from .preview_channel import PreviewChannel
            self._preview = PreviewChannel(self.controller)
        return self._preview

    @Property(bool, notify=changed)
    def busy(self): return self._busy

    @Property("QVariantMap", notify=changed)
    def release(self): return self._release

    @Property(str, notify=changed)
    def checkedAt(self): return self._checked_at

    @Property('QVariantMap', notify=changed)
    def download(self): return self._download

    @Property('QVariantMap', notify=changed)
    def installation(self): return self._installation

    def _update_config(self):
        cfg = self.controller.store.data.setdefault('update', {'channel': 'release', 'customUrl': ''})
        if cfg.get('channel') not in ('release', 'custom'):
            cfg['channel'] = 'release'
        if not isinstance(cfg.get('customUrl'), str):
            cfg['customUrl'] = ''
        return cfg

    @Property(bool, constant=True)
    def customChannelSupported(self): return True

    @Property(str, notify=changed)
    def updateChannel(self):
        return self._update_config().get('channel', 'release')

    @Property(str, notify=changed)
    def customChannelUrl(self):
        return self._update_config().get('customUrl', '')

    @Property(str, notify=changed)
    def customManifestUrl(self):
        raw = self.customChannelUrl
        if not raw:
            return ''
        try:
            return normalize_custom_channel_url(raw)[1]
        except ValueError:
            return ''

    @Property(str, notify=changed)
    def customChannelError(self):
        return self._custom_channel_error

    @Slot(str)
    def setUpdateChannel(self, channel):
        target = 'custom' if channel == 'custom' else 'release'
        cfg = self._update_config()
        if cfg.get('channel') == target:
            return
        cfg['channel'] = target
        self._custom_channel_error = ''
        self._release = {}
        self._download = {}
        self._checked_at = ''
        self.controller.store.save()
        self.changed.emit()

    @Slot(str, result=bool)
    def setCustomChannelUrl(self, url):
        raw = str(url or '').strip()
        cfg = self._update_config()
        if not raw:
            cfg['customUrl'] = ''
            self._custom_channel_error = ''
            self._release = {}
            self._download = {}
            self._checked_at = ''
            self.controller.store.save()
            self.changed.emit()
            return True
        try:
            normalized, _, _ = normalize_custom_channel_url(raw)
        except ValueError as error:
            self._custom_channel_error = str(error)
            self.changed.emit()
            return False
        cfg['customUrl'] = normalized
        cfg['channel'] = 'custom'
        self._custom_channel_error = ''
        self._release = {}
        self._download = {}
        self._checked_at = ''
        self.controller.store.save()
        self.changed.emit()
        self.controller.toast.emit('已保存第三方更新通道地址')
        return True

    def _install_changed(self, value):
        value = dict(value)
        if 'busy' in value: self._busy = value.pop('busy')
        self._installation.update(value); self.changed.emit()

    @Slot()
    def installUpdate(self):
        if not self._busy and self._download.get('state') == 'ready':
            self.updater.install(self._release, self._download)

    @Slot()
    def cancelUpdate(self):
        if self._download.get('state') in ('downloading', 'verifying'): self._download_cancel.set()

    @Slot()
    def startAutomaticChecks(self):
        if self._automatic.isActive(): return
        self.preview
        self._automatic.start()
        QTimer.singleShot(5000, self, self.checkUpdates)

    @Slot()
    def checkUpdates(self):
        if self._preview and self._preview.channel == 'preview':
            self._preview.checkUpdates()
            return
        if self._preview and self._preview.busy: return
        if self._busy or self._download_running: return
        channel = self.updateChannel
        if channel == 'custom':
            custom_url = self.customChannelUrl
            if not custom_url:
                self._release = {"state": "error", "message": "请先在上方填写并保存第三方更新通道网址。", "source": "custom"}
                self.changed.emit()
                return
            self._busy = True
            if self._release.get('state') != 'available':
                self._release = {"state": "checking", "message": "正在检查第三方更新通道最新版本…", "source": "custom"}
            self.changed.emit()
            self.controller._job("app-update-check", lambda: fetch_custom_release(custom_url))
            return
        self._busy = True
        if self._release.get('state') != 'available':
            self._release = {"state": "checking", "message": "正在检查 GitHub 最新正式版本…"}
        self.changed.emit()
        self.controller._job("app-update-check", fetch_latest_release)

    def _finished(self, name, result):
        if name == 'app-update-download':
            self._download_running = False
            if self.controller._closing: return
            self._download = ({'state':'ready', 'path':result['value'], 'progress':100,
                               'sha256':self._download_asset['sha256'], 'name':self._download_asset['name'], 'version':self._download_version,
                               'message':'SHA-256 校验通过，可以安装。'}
                              if result['ok'] else {**self._download, 'state':'error', 'message':result['value']})
            if self._download_cancel.is_set() and not result['ok']:
                self._download.update(state='paused', message='下载已暂停，进度已保存', speed=0, eta=-1)
            self.changed.emit()
            self.controller.toast.emit(self._download['message'])
            return
        if name != "app-update-check" or self.controller._closing: return
        self._busy = False
        incoming = result["value"] if result["ok"] else {"state": "error", "message": "检查失败，请稍后重试。"}
        if incoming.get('state') != 'error' and incoming.get('asset', {}).get('name') != self._release.get('asset', {}).get('name'):
            self._download = {}
        if incoming.get('state') != 'error' or self._release.get('state') != 'available': self._release = incoming
        self._checked_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M")
        self.changed.emit()

    @Slot(object)
    def _progress(self, value):
        if self.controller._closing: return
        if isinstance(value, dict):
            value = {**value, 'progress':max(0, min(100, round(value.get('progress', 0)*100)))}
            self._download = {**self._download, **value}
            if 'archive' in value: self._download['path'] = value['archive']
        else:
            self._download = {**self._download, 'progress':value}
        self.changed.emit()

    @Slot()
    def downloadUpdate(self):
        if self._busy or self._download_running: return
        asset = self._release.get('asset')
        if not asset:
            self.controller.toast.emit('该版本没有适合当前平台的更新包，请查看发布页')
            return
        self._download_running = True
        self._download_asset = dict(asset)
        self._download_version = self._release['version']
        self._download_cancel = token = threading.Event()
        self._download = {'state':'downloading', 'progress':0, 'name':asset['name'], 'message':'正在下载更新包…'}
        self.changed.emit()
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or Path.home()/'Downloads')/'Umeko'
        self.controller._job('app-update-download', lambda: download_asset(asset, directory, self.downloadProgress.emit, lambda:self.controller._closing or token.is_set()))

    @Slot()
    def showDownloadedUpdate(self):
        if self._download.get('state') == 'ready':
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self._download['path']).parent)))

    @Slot()
    def openProject(self): QDesktopServices.openUrl(QUrl(PROJECT_URL))

    @Slot()
    def openAuthor(self): QDesktopServices.openUrl(QUrl(AUTHOR_URL))

    @Slot()
    def openReleases(self):
        target = self._release.get("url") or (self.customChannelUrl if self.updateChannel == "custom" else RELEASES_URL)
        QDesktopServices.openUrl(QUrl(target or RELEASES_URL))

    @Slot()
    def copyInfo(self):
        info = self.info
        lines = [
            info["name"] + " v" + info["version"], "作者：" + info["author"], info["projectUrl"],
            "构建平台：" + info["buildPlatform"], "构建类型：" + info["buildType"],
            "构建时间：" + info["builtAt"], "提交：" + info["commit"] + ("（含未提交修改）" if info["dirty"] else ""),
        ]
        fallbacks = self.nativeFallbacks
        if fallbacks:
            lines.append("原生模块回退：" + ", ".join(f"{row['id']}({row.get('stage') or 'fallback'})" for row in fallbacks))
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.controller.toast.emit("已复制项目信息")
