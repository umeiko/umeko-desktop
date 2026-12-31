"""Native extension administration and recoverable factory restoration."""
import copy
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import uuid
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl, QTimer
from PySide6.QtGui import QDesktopServices
from .pi_runtime import CREATE_NO_WINDOW, RELEASE_NAME, installed_version, node_executable, verify_runtime
from .pi_terminal import console_runtime, prepare_terminal, launch_terminal
from .pi_install import parse_install_command, install_package, remove_package
from .npm_config import validate_npm_config, probe_npm, npm_environment
from .mcp_import import issue_text, public_mcp_check, public_mcp_probe
from .storage import DEFAULTS
from .filesystem_paths import filesystem_path, ordinary_path


def resource_command(release, cwd, agent_dir, agent, **action):
    environment = npm_environment(agent)
    environment["PI_OFFLINE"] = "1"
    environment.pop("NODE_OPTIONS", None)
    environment.pop("NODE_PATH", None)
    from .windows_job import run_managed
    result = run_managed([node_executable(), str(release / "resources.mjs")],
        input=json.dumps({"cwd": str(cwd), "agentDir": str(agent_dir), "agent": agent, **action}),
        capture_output=True, text=True, encoding="utf-8", timeout=45, env=environment, creationflags=CREATE_NO_WINDOW)
    try:
        payload = json.loads(result.stdout)
    except ValueError:
        raise RuntimeError("Pi 配置管理暂不可用，可尝试恢复出厂内核") from None
    if result.returncode or not payload.get("ok"):
        raise RuntimeError(payload.get("error", "Pi 配置读取失败"))
    return payload["details"] if action.get("action") == "details" else payload["update"] if action.get("action") == "check-update" else payload["extensions"]


def prepare_factory(root, directory, agent, workspace):
    root, directory = filesystem_path(root), filesystem_path(directory)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
    backup = directory / "pi-backups" / stamp
    backup.mkdir(parents=True)
    old_dir = filesystem_path(agent.get("agentDir") or Path.home() / ".pi/agent")
    (backup / "restore.json").write_text(json.dumps({"agent": agent, "workspace": str(workspace)}, ensure_ascii=False, indent=2), encoding="utf-8")
    for source, name in ((old_dir / "settings.json", "personal-settings.json"),
                         (filesystem_path(workspace) / ".pi/settings.json", "project-settings.json"),
                         (directory / "kernels/active.json", "active.json")):
        if source.is_file(): shutil.copy2(source, backup / name)
    release = directory / "kernels" / ("factory-" + stamp)
    shutil.copytree(root / "runtime/releases" / RELEASE_NAME, release)
    verify_runtime(release, root / "runtime/bridge.mjs")
    fresh = directory / "pi-profiles" / stamp
    fresh.mkdir(parents=True)
    # Keep all original Pi directories, extension files and native sessions intact.
    return {"backup": str(ordinary_path(backup)), "release": str(ordinary_path(release)), "agentDir": str(ordinary_path(fresh))}


class PiManagement(QObject):
    changed = Signal()
    operationFinished = Signal(str, object)
    installProgress = Signal(str)
    mcpProgress = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self._busy, self._extensions, self._status, self._backup = False, [], "", ""
        self._install_state, self._install_message = "idle", ""
        self._npm_status = ""
        self._extension_update = {}
        self._install_cancel = None
        self._mcp_callback = None
        self._mcp_progress = None
        self._mcp_cancel = None
        self._mcp_name_prompt = {}
        self.installProgress.connect(self._progress_install)
        self.mcpProgress.connect(self._progress_mcp)
        self._extension_details = {}
        self._global_target = None
        self._extensions_context = None
        self._job_release_pending = False
        backups = controller.store.directory / "pi-backups"
        if backups.is_dir():
            saved = sorted(p for p in backups.iterdir() if p.is_dir() and (p / "restore.json").is_file())
            if saved: self._backup = str(saved[-1])
        controller.jobDone.connect(self._finished)
        controller.viewChanged.connect(self.changed)

    @Property(bool, notify=changed)
    def busy(self): return self._busy

    @Property("QVariantList", notify=changed)
    def extensions(self): return self._extensions

    @Property("QVariantMap", notify=changed)
    def extensionDetails(self): return self._extension_details

    @Property("QVariantMap", notify=changed)
    def extensionModes(self): return self.controller._view.extension_modes

    @Slot(str)
    def loadExtensionDetails(self, extension_id):
        if self._busy: return
        _, cwd, agent_dir, agent = self._context()
        self._extension_details = {"id":extension_id, "busy":True}
        self._start("details", "正在读取扩展说明…", lambda: resource_command(self.controller._release, cwd, agent_dir, agent, action="details", id=extension_id),
                    catalog=('extension-details', {'extensionId': extension_id}))

    @Slot(str, str)
    def setExtensionMode(self, extension_id, mode):
        if self._busy or self.controller.kernelBusy or mode not in ("global", "session", "disabled"): return
        row = next((row for row in self._extensions if row.get("id") == extension_id), None)
        if not row or not self.extensionsCurrent:
            self.controller.toast.emit("请刷新当前对话的插件列表"); return
        if self.controller.store.data["agent"].get("safeMode"): return
        record = self.controller._view
        if mode == "global":
            self._global_target = (record, row["path"])
            _, cwd, agent_dir, agent = self._context()
            self._start("enable-global", "正在保存扩展配置…", lambda: resource_command(self.controller._release, cwd, agent_dir, agent, action="enable-global", id=extension_id))
            return
        record.extension_modes[row["path"]] = mode
        self._save_modes(record)

    def _save_modes(self, record):
        c=self.controller
        if record.id:
            c.store.data["sessionMeta"].setdefault(record.id,{})["extensionModes"] = dict(record.extension_modes)
            c.store.data["sessionMeta"][record.id]["piCapabilities"] = record.pi_capabilities
            c.store.data["sessionMeta"][record.id]["blockedTools"] = record.blocked_tools
            c.store.save()
        record.stale = True
        if not record.busy and not record.subagents_active: c._pool.retire(record)
        self.changed.emit(); c.chatChanged.emit()
    def set_tool_visible(self, name, visible):
        # Compatibility entry point for the cloud Widget Host API.
        self.configure_capabilities('pi.tool', {'name':name,'enabled':visible})

    def capability_profile(self):
        from .pi_capabilities import normalize,from_legacy
        record=self.controller._view
        if getattr(record, 'cowork', ''):
            return {'preset': 'custom', 'readOnly': True}
        return normalize(from_legacy(record.pi_capabilities,record.blocked_tools))

    def inventory_current(self, record):
        return (bool(record.resources.get('allTools'))
                and record.resources.get('remoteWorkspaceEnabled', False)
                == self.controller.store.data['desktop']['remoteWorkspaceEnabled'])

    def _capability_catalog(self, record):
        from .pi_capabilities import catalog
        owner = 'builtin:widget-tools'
        registered = [tool for tool in catalog(record.resources) if tool['owner'] != owner
                      and not (tool['name'] == 'browser_use' and tool['owner'] == 'builtin:umeko-control'
                               and not self.controller.browserControl.available(record))]
        # Widget declarations remain configurable while Pi excludes the tool.
        widgets = [{"name": tool["name"], "description": tool["description"], "owner": owner,
                    "source": owner, "exposure": "direct"}
                   for tool in self.controller.desktopPlugins.widget_tools.configurable(record)]
        return list({tool['name']: tool for tool in [*registered, *widgets]}.values())

    def capability_extensions(self):
        from .pi_capabilities import plugin_enabled,tool_enabled
        record=self.controller._view;profile=self.capability_profile()
        if getattr(record, 'cowork', ''):
            return self._cowork_capabilities(record)
        tools=self._capability_catalog(record)
        rows=[{'id':'builtin:pi-tools','path':'native','name':'Pi 原生工具','source':'native','scope':'session','enabled':True,
               'info':{'icon':'code','origin':'pi','bundled':True,'description':'read · bash · powershell · edit · write · grep · find · ls'}},*copy.deepcopy(self._extensions)]
        total = next((i for i, row in enumerate(rows) if row['path'] == 'builtin:mcp'), None)
        if total is not None:
            for index, server in enumerate(record.resources.get('mcp', []), total + 1):
                source = 'mcp:' + server['name']
                rows.insert(index, {'id': source, 'path': source, 'name': 'mcp: ' + server['name'],
                                    'source': 'mcp', 'scope': server.get('scope', ''), 'enabled': True,
                                    'mcpState': server.get('state', ''), 'info': {'icon': 'package'}})
        for row in rows:
            source=row['path'];fallback=record.extension_modes.get(source,'session' if row.get('enabled') else 'disabled')=='session'
            row['sessionEnabled']=plugin_enabled(profile,source,fallback)
            if total is not None and source.startswith('mcp:'):
                row['sessionEnabled'] = rows[total]['sessionEnabled'] and row['sessionEnabled']
            owned=[t for t in tools if t['owner']==source]
            row['tools']=[{'name':t['name'],'description':str(t.get('description',''))[:1024],'visible':tool_enabled(profile,t,fallback) and t.get('exposure')!='hidden','editable':row['sessionEnabled'] and t.get('exposure')!='hidden'} for t in owned]
            row['toolCount']=len(owned);row['enabledToolCount']=sum(t['visible'] for t in row['tools'])
        return rows

    def _cowork_capabilities(self, record):
        from hashlib import sha256
        from .pi_capabilities import NATIVE_ID
        groups = {}
        for tool in self.controller.cowork.capability_tools(record):
            groups.setdefault(tool['owner'], []).append(tool)
        rows = []
        for owner, tools in groups.items():
            native = owner == 'native'
            identifier = NATIVE_ID if native else 'cowork:' + sha256(owner.encode()).hexdigest()[:24]
            name = 'Pi 原生工具' if native else 'Umeko Cowork' if owner == 'builtin:cowork-tools' else Path(owner).stem.removeprefix('builtin:')
            if owner.startswith(('cowork:mcp:', 'mcp:')):
                name = 'mcp: ' + owner.removeprefix('cowork:').removeprefix('mcp:')
            active = sum(tool['enabled'] for tool in tools)
            rows.append({'id': identifier, 'path': owner, 'name': name, 'source': 'builtin' if native or owner.startswith('builtin:') else 'local',
                         'scope': 'session', 'sessionEnabled': bool(active), 'enabled': bool(active),
                         'toolCount': len(tools), 'enabledToolCount': active, 'tools': tools,
                         'info': {'icon': 'code' if native else 'package', 'description': ''}})
        return rows

    def capability_tools(self,identifier,query='',offset=0,limit=100):
        from .pi_capabilities import plugin_enabled,tool_enabled
        row=next((r for r in self.capability_extensions() if r['id']==('builtin:pi-tools' if identifier=='native' else identifier)),None)
        if row is None:raise ValueError('Refresh the current extension catalog first')
        record=self.controller._view;profile=self.capability_profile();source=row['path'];fallback=row['sessionEnabled']
        if query.casefold() in (str(row.get('name',''))+' '+source+' '+str(row.get('info',{}).get('description',''))).casefold():query=''
        if profile.get('readOnly'):
            tools = [tool for tool in row['tools'] if not query or query.casefold() in (tool['name'] + ' ' + tool['description']).casefold()]
            return {'tools': tools[offset:offset+limit], 'total': len(tools), 'hasMore': offset+limit<len(tools),
                    'profile': profile, 'loading': False, 'sessionEnabled': row['sessionEnabled']}
        prefix = 'mcp__' + source.removeprefix('mcp:').replace('-', '_') + '__' if source.startswith('mcp:') else ''
        tools=[{'name':t['name'][:256],'label':t.get('shortName') or t['name'].removeprefix(prefix),'description':t.get('description','')[:1024],'enabled':tool_enabled(profile,t,fallback) and t.get('exposure')!='hidden','visible':tool_enabled(profile,t,fallback) and t.get('exposure')!='hidden','editable':row['sessionEnabled'] and t.get('exposure')!='hidden','owner':source}
            for t in self._capability_catalog(record) if t['owner']==source and (not query or query.casefold() in (t['name']+' '+t.get('description','')).casefold())]
        return {'tools':tools[offset:offset+limit],'total':len(tools),'hasMore':offset+limit<len(tools),'profile':profile,
                'loading':record.busy and record.action=='inspect','sessionEnabled':plugin_enabled(profile,source,fallback)}

    def configure_capabilities(self,action,args):
        from .pi_capabilities import change,tool_enabled
        c=self.controller;record=c._view
        if record.busy or record.subagents_active or self._busy or c.kernelBusy:raise ValueError('当前会话正在运行，请在任务结束后调整工具')
        if record.global_agent:raise ValueError('当前会话的运行边界不允许修改工具配置')
        if getattr(record, 'cowork', ''):raise ValueError('请在 Coworker 编辑器中调整角色工具')
        previous=copy.deepcopy((record.pi_capabilities,record.blocked_tools,record.resources,c.store.data['sessionMeta'].get(record.id,{})))
        try:
            definitions=self._capability_catalog(record)
            record.pi_capabilities=change(self.capability_profile(),action,args,self.capability_extensions(),{'toolCatalog':definitions})
            record.blocked_tools=[t['name'] for t in definitions if not tool_enabled(record.pi_capabilities,t)]
            for t in record.resources.get('allTools',[]):
                t['visible']=tool_enabled(record.pi_capabilities,next((d for d in definitions if d['name']==t['name']),t)) and t.get('exposure')!='hidden'
                if not t['visible']:t['active']=False
            record.resources['tools']=[name for name in record.resources.get('tools',[]) if name not in record.blocked_tools]
            self._save_modes(record)
        except (OSError,RuntimeError) as error:
            record.pi_capabilities,record.blocked_tools,record.resources,metadata=previous
            if record.id:c.store.data['sessionMeta'][record.id]=metadata
            raise ValueError('工具配置保存失败：'+str(error)) from error
        c.agentResourcesChanged.emit()
        QTimer.singleShot(0,self,lambda:c._command_pi('inspect',record) if c._view is record and not record.busy and record.model else None)
        return {'profile':self.capability_profile()}
    @Property(bool, notify=changed)
    def extensionsCurrent(self):
        return self._extensions_context == self._resource_key()

    @Property(str, notify=changed)
    def status(self): return self._status

    @Property(str, notify=changed)
    def backupPath(self): return self._backup

    @Property(str, notify=changed)
    def installState(self): return self._install_state

    @Property(str, notify=changed)
    def installMessage(self): return self._install_message

    @Property('QVariantMap', notify=changed)
    def mcpNamePrompt(self): return self._mcp_name_prompt

    @Property(bool, notify=changed)
    def installCancellable(self): return self._install_state=='installing' and self._install_cancel is not None and not self._install_cancel.is_set()

    @Slot()
    def cancelInstall(self):
        if self.installCancellable:
            self._install_cancel.set(); self._install_message='正在取消安装…'; self.changed.emit()

    @Slot(str)
    def _progress_install(self, message):
        if self._install_state=='installing' and self._install_cancel is not None and not self._install_cancel.is_set():
            self._install_message=message;self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def npmConfig(self):
        agent = self.controller.store.data["agent"]
        return {key: agent.get(key, "") for key in ("npmRegistry", "npmUserconfig", "npmCafile")}

    @Property(str, notify=changed)
    def npmStatus(self): return self._npm_status

    @Property("QVariantMap", notify=changed)
    def extensionUpdate(self): return self._extension_update

    @Slot(str)
    def checkExtensionUpdate(self, extension_id):
        if self._busy or self.controller.kernelBusy: return
        _, cwd, agent_dir, agent = self._context()
        self._extension_update = {"id": extension_id, "status": "checking", "message": "正在检查扩展更新…"}
        self._start("extension-check", "正在检查扩展更新…", lambda: resource_command(self.controller._release, cwd, agent_dir, agent, action="check-update", id=extension_id))

    @Slot(str, result=bool)
    def saveNpmConfig(self, raw):
        if self._busy or self.controller.kernelBusy: return False
        previous = copy.deepcopy(self.controller.store.data["agent"])
        try:
            values = validate_npm_config(json.loads(raw))
            self.controller.store.data["agent"].update(values)
            self.controller.store.save()
        except (ValueError, OSError, TypeError) as exc:
            self.controller.store.data["agent"] = previous
            self.controller.toast.emit(str(exc)); return False
        self._npm_status = "npm 配置已保存；新启动的 Pi、扩展安装和内核更新将使用此配置"
        self.controller._restart_pi()
        self.controller.changed.emit(); self.changed.emit()
        return True

    @Slot()
    def testNpmConfig(self):
        if self._busy or self.controller.kernelBusy: return
        _, cwd, _, agent = self._context()
        self._npm_status = "正在检测 npm 源…"
        self._start("npm", self._npm_status, lambda: probe_npm(agent, cwd))

    def _context(self):
        c = self.controller
        agent = copy.deepcopy(c.store.data["agent"])
        cwd = Path(c._view.workspace or c.store.data["workspace"] or c.store.directory / "workspace")
        if not cwd.is_dir():
            cwd = c.store.directory / "workspace"
            cwd.mkdir(parents=True, exist_ok=True)
        agent_dir = Path(agent.get("agentDir") or Path.home() / ".pi/agent")
        return c._release, cwd, agent_dir, agent

    def _start(self, name, status, work, catalog=None):
        if self._busy or self.controller.kernelBusy: return
        self._job_context = self._resource_key()
        self._job_release_pending = getattr(self.controller, '_pending_kernel_candidate', None) is not None
        self._busy, self._status = True, status
        self.changed.emit()
        if catalog:
            kind, arguments = catalog
            if self.controller._pool.query_catalog(self.controller._view, kind,
                    lambda result: self._finished('pi-admin:' + name, result), **arguments):
                return
        def guarded():
            wait_kernel = getattr(self.controller, '_wait_for_startup_kernel_verification', None)
            if callable(wait_kernel):
                wait_kernel()
            return work()
        self.controller._job("pi-admin:" + name, guarded)

    def _resource_key(self):
        c = self.controller
        return (c._view.workspace or c.store.data["workspace"], str(c._release), json.dumps(c.store.data["agent"], sort_keys=True))

    def _scan(self, apply=False):
        if self._busy or self.controller.kernelBusy: return
        _, cwd, agent_dir, agent = self._context()
        self._start("reload" if apply else "scan", "正在读取 Pi 扩展…", lambda: resource_command(self.controller._release, cwd, agent_dir, agent, action="scan"),
                    catalog=('extensions', {}) if not apply else None)

    @Slot()
    def scan(self):
        self._scan()

    @Slot()
    def refresh(self):
        self._scan(apply=True)

    @Slot(str, bool)
    def setExtensionEnabled(self, extension_id, enabled):
        if self._busy or self.controller.kernelBusy: return
        _, cwd, agent_dir, agent = self._context()
        self._start("toggle", "正在保存扩展配置…", lambda: resource_command(self.controller._release, cwd, agent_dir, agent, action="toggle", id=extension_id, enabled=enabled))

    @Slot(str)
    def uninstallPackage(self, extension_id):
        if self._busy or self.controller.kernelBusy: return
        if not self.extensionsCurrent:
            raise ValueError('Refresh the current workspace before removing a package')
        row = next((item for item in self._extensions if item.get('id') == extension_id), None)
        if not row or row.get('source') in ('', 'builtin', 'local', None):
            raise ValueError('Only a registered third-party package can be removed')
        _, cwd, agent_dir, agent = self._context()
        if agent.get('safeMode'): raise ValueError('Leave recovery mode before removing a package')
        source, local = row['source'], row.get('scope') == 'project'
        if not Path(source).is_absolute() and not re.match(r'^(npm:|git:|https?:|ssh:|git@)', source):
            source = os.path.abspath((cwd / '.pi' if local else agent_dir) / source)
        def uninstall():
            release = self.controller._release
            remove_package(release, cwd, agent_dir, source, local, npm_config=agent)
            return resource_command(release, cwd, agent_dir, agent, action='scan')
        self._start('remove', '正在卸载 Pi 扩展包…', uninstall)

    @Slot()
    def openCatalog(self):
        QDesktopServices.openUrl(QUrl("https://pi.dev/packages"))

    @Slot()
    def resetInstall(self):
        if self._install_state == "installing": return
        self._install_state, self._install_message = "idle", ""
        self._mcp_name_prompt = {}
        self.changed.emit()

    @Slot(str, bool)
    def installExtension(self, command, local):
        if self._busy or self.controller.kernelBusy: return
        try:
            source, local = parse_install_command(command, local)
        except (ValueError, OSError) as exc:
            self._install_state, self._install_message = "failed", str(exc)
            self.changed.emit()
            return
        self.installPackage(source, local)

    @Slot(str, bool)
    def installPackage(self, source, local):
        """Structured host/Agent operations pass one literal source, not a command."""
        if self._busy or self.controller.kernelBusy: return
        try:
            if not source.strip() or len(source) > 4096 or source.startswith('-') or any(c in source for c in '\r\n\x00'):
                raise ValueError('请提供一个有效的扩展来源')
            context = self._context()
        except (ValueError, OSError) as exc:
            self._install_state, self._install_message = "failed", str(exc)
            self.changed.emit()
            return
        _, cwd, agent_dir, agent = context
        target = "项目 " + str(cwd) if local else "全局 " + str(agent_dir)
        self._install_cancel=threading.Event()
        cancel=self._install_cancel
        def install():
            release = self.controller._release
            install_package(release, cwd, agent_dir, source, local, npm_config=agent,
                progress=self.installProgress.emit,cancelled=cancel.is_set)
            # Installation has succeeded even if a separate damaged config prevents scanning.
            try:
                rows = resource_command(release, cwd, agent_dir, agent, action="scan")
                warning = ""
            except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
                rows, warning = [], "\n列表读取失败：" + str(exc)[:250]
            recovery = "\n恢复模式已开启，关闭后可加载新扩展。" if agent.get("safeMode") else ""
            return {"extensions": rows, "message": "安装成功 · " + target + recovery + warning}
        self._install_state, self._install_message = "installing", "正在安装到" + target + "…"
        self._start("install", self._install_message, install)

    def mcp_text(self, code, **values):
        return issue_text({'code': code, **values}, self.controller.language == 'en')

    def mcp_context(self, local):
        c = self.controller
        release, cwd, agent_dir, agent = self._context()
        if agent.get('safeMode'):
            raise ValueError(self.mcp_text('recovery'))
        workspace = c._view.workspace
        if local and (not workspace or not Path(workspace).is_dir()):
            raise ValueError(self.mcp_text('workspace'))
        # A remote project's MCP configuration is the server's .pi/mcp.json.
        from .remote_project_config import remote_project
        remote = remote_project(c, c._view) if local else None
        return {'release': release, 'cwd': cwd, 'agentDir': agent_dir, 'agent': agent,
                'record': c._view, 'workspace': workspace, 'local': local, 'remote': remote}

    @Slot(object)
    def _progress_mcp(self, rows):
        if (self._mcp_progress and not self.controller._closing
                and not (self._mcp_cancel and self._mcp_cancel.is_set())):
            self._mcp_progress(rows)

    def cancel_mcp_test(self):
        if self._mcp_cancel:
            self._mcp_cancel.set()

    def discard_mcp(self, prepared):
        stage = prepared.get('stage')
        if stage:
            threading.Thread(target=shutil.rmtree, args=(stage,), kwargs={'ignore_errors': True}, daemon=True).start()

    def _read_mcp_progress(self, command, payload, options, timeout, cancelled):
        from .windows_job import assign_subprocess
        with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=os.name != 'nt', **options) as process:
            assign_subprocess(process)
            expired = threading.Event()
            stopped = threading.Event()
            finished = threading.Event()
            def terminate():
                try:
                    if os.name == 'nt':
                        taskkill = Path(os.environ.get('SystemRoot', 'C:/Windows')) / 'System32/taskkill.exe'
                        try:
                            subprocess.run([str(taskkill), '/PID', str(process.pid), '/T', '/F'],
                                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                           timeout=3, creationflags=CREATE_NO_WINDOW)
                        finally:
                            if process.poll() is None:
                                process.kill()
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            def timed_out():
                expired.set()
                terminate()
            deadline = threading.Timer(timeout, timed_out)
            deadline.start()
            def watch_cancel():
                while not finished.wait(.05):
                    if cancelled.is_set():
                        stopped.set()
                        try:
                            process.stdin.write('cancel\n')
                            process.stdin.flush()
                        except (OSError, ValueError):
                            pass
                        if not finished.wait(4) and process.poll() is None:
                            terminate()
                        break
            watcher = threading.Thread(target=watch_cancel, daemon=True) if cancelled else None
            try:
                process.stdin.write(payload + '\n')
                if watcher:
                    process.stdin.flush()
                    watcher.start()
                else:
                    process.stdin.close()
                for line in process.stdout:
                    event = json.loads(line)
                    if 'progress' not in event:
                        process.wait()
                        return event
                    self.mcpProgress.emit(event['progress'])
                if expired.is_set():
                    raise subprocess.TimeoutExpired(command, timeout)
                if stopped.is_set():
                    return {'ok': False, 'issue': {'code': 'cancelled'}}
                raise ValueError('Missing MCP result')
            except BaseException:
                terminate()
                raise
            finally:
                deadline.cancel()
                finished.set()
                if watcher and watcher.ident is not None:
                    watcher.join()

    def _mcp_job(self, context, action, values, callback, progress=None, *, managed=False, prepared_stage=None):
        if self._busy or self.controller.kernelBusy:
            raise ValueError(self.mcp_text('busy'))
        checking = action == 'mcp-check'
        if context.get('remote'):
            # Never test-start or prepare a server project's MCP server on this computer.
            values = {**values, 'probe': False, 'remoteProject': True}
        testing = checking and values.get('probe', True)
        cancelled = threading.Event() if testing else None
        payload = {'cwd': str(context['cwd']), 'agentDir': str(context['agentDir']),
                   'workspace': bool(context['workspace']), 'local': context['local'], **values}
        sandbox = self.controller.windowsSandbox
        payload['windowsSandbox'] = sandbox.policy() if sandbox else {'enabled': False}
        payload['progress'] = progress is not None
        references = re.findall(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\{env:([A-Za-z_][A-Za-z0-9_]*)\}|--bearer-token-env-var[ =]["\']?([A-Za-z_][A-Za-z0-9_]*)', values.get('text', ''))
        payload['env'] = {name: os.environ[name] for match in references for name in match if name and name in os.environ}
        remote = context.get('remote')
        def run():
            if remote:
                from .remote_mcp import run_on_server_copy
                return run_on_server_copy(self.controller, context, remote, action, lambda staged: run_local(staged))
            return run_local(None)
        def run_local(staged):
            from .windows_job import run_managed
            flag = {'mcp-check': '--mcp-check-add', 'mcp-add': '--mcp-commit-add', 'mcp-remove': '--mcp-remove'}[action]
            active_release = self.controller._release
            command = [node_executable(), str(active_release / 'bridge.mjs'), flag]
            if cancelled:
                command.append('--mcp-cancel-stdin')
            options = dict(text=True, encoding='utf-8', env=npm_environment(context['agent']), creationflags=CREATE_NO_WINDOW)
            stage = prepared_stage
            keep = False
            try:
                if (managed or testing) and not stage:
                    cache = context['agentDir'] / 'mcp-uvx'
                    cache.mkdir(parents=True, exist_ok=True, mode=0o700)
                    stage = tempfile.mkdtemp(prefix='batch-', dir=cache)
                data = json.dumps({**payload, **({'cwd': str(staged)} if staged else {}), **({'stage': stage} if stage else {})})
                timeout = 175 if managed else 45 if checking else 25
                if progress is not None or stage:
                    result = self._read_mcp_progress(command, data, options, timeout, cancelled)
                else:
                    process = run_managed(command, input=data, capture_output=True, timeout=timeout, **options)
                    result = json.loads(process.stdout)
                if cancelled and (cancelled.is_set() or self.controller._closing):
                    return {'ok': False, 'issue': {'code': 'cancelled'}}
                keep = result.get('ok') is True and (managed or testing and bool(result.get('uvReady')))
                if keep and testing:
                    result['stage'] = stage
                return result
            except subprocess.TimeoutExpired:
                return {'ok': False, 'issue': {'code': 'timeout' if checking else 'add-timeout', 'name': 'MCP'}}
            except (OSError, ValueError):
                return {'ok': False, 'issue': {'code': 'unavailable'}}
            finally:
                if stage and not keep:
                    shutil.rmtree(stage, ignore_errors=True)
        self._mcp_callback = callback
        self._mcp_progress = progress
        self._mcp_cancel = cancelled
        self._start(action, self.mcp_text('connecting') if checking else '', run)

    def check_mcp(self, args, callback, progress=None):
        local = args.get('project', False)
        context = self.mcp_context(local)
        english = self.controller.language == 'en'
        def checked(result):
            if not result.get('ok'):
                issue = result.get('issue') or {'code': 'unavailable'}
                callback(None, {'error': self.mcp_text(issue['code'], **{key: value for key, value in issue.items() if key != 'code'}),
                                'code': issue['code'], 'suggestion': issue.get('suggestion', '')})
                return
            preview = public_mcp_check(result, local, english)
            entries = {row['name']: row['config'] for row in result['entries']}
            prepared = {'context': context, 'text': json.dumps({'mcpServers': entries}),
                        'snapshot': result['snapshot'], 'replace': args.get('replace', False), 'managed': result.get('managed', False) and not context['remote'],
                        'stage': result.get('stage'), 'uvReady': result.get('uvReady', []),
                        'loading': [{'name': row['name'], 'scope': row['scope'],
                                     **({'state': 'remote', 'remote': True} if context['remote'] and row['scope'] == 'project' else
                                        {'state': 'disabled' if row['config'].get('enabled') is False else 'starting'})}
                                    for row in result['entries']]}
            callback(prepared, preview)
        def report(rows):
            progress([public_mcp_probe(row, english) for row in rows])
        self._mcp_job(context, 'mcp-check', {key: args[key] for key in ('text', 'name', 'replace', 'probe') if key in args},
                      checked, report if progress is not None else None)

    def _check_mcp_context(self, context):
        current = self.mcp_context(context['local'])
        if current['record'] is not context['record'] or any(current[key] != context[key] for key in ('release', 'cwd', 'agentDir', 'workspace')):
            raise ValueError(self.mcp_text('changed'))

    def commit_mcp(self, prepared, callback, progress=None):
        context = prepared['context']
        self._check_mcp_context(context)
        def finished(result):
            if result.get('ok'):
                c = self.controller
                scope = 'project' if context['local'] else 'global'
                deferred = c._pool.protected(context['record'])
                if context['remote']:
                    # Server project entries never connect here: update the list, keep Pi running.
                    c.remoteProjectConfig.apply_saved_mcp(context['workspace'], result.get('remoteText'))
                else:
                    c._reload_mcp_scope(scope, context['workspace'], prepared['loading'])
                callback({'ok': True, 'result': {'deferred': deferred}})
            else:
                issue = result.get('issue') or {'code': 'unavailable'}
                callback({'ok': False, 'error': self.mcp_text(issue['code'], **{key: value for key, value in issue.items() if key != 'code'})})
        def report(rows):
            progress([public_mcp_probe(row, self.controller.language == 'en') for row in rows])
        self._mcp_job(context, 'mcp-add', {key: prepared[key] for key in ('text', 'name', 'snapshot', 'replace', 'uvReady') if key in prepared},
                      finished, report if progress is not None else None, managed=prepared.get('managed', False),
                      prepared_stage=prepared.get('stage'))

    def prepare_mcp_removal(self, identifier):
        record = self.controller._view
        name = identifier.removeprefix('mcp:')
        scope = next((row['scope'] for row in record.resources.get('mcp', []) if row['name'] == name), '')
        if not identifier.startswith('mcp:') or scope not in ('global', 'project') or record.cowork or record.global_agent:
            raise ValueError(self.mcp_text('changed'))
        context = self.mcp_context(scope == 'project')
        if context['remote']:
            # Checked against the server file when the removal runs (remote_mcp.run_on_server_copy).
            path = self.controller.remoteProjectConfig.mcp_display(context['remote'])
            return {'context': context, 'scope': scope, 'name': name, 'path': path, 'modified': None}
        path = context['cwd'] / '.pi/mcp.json' if scope == 'project' else context['agentDir'] / 'mcp.json'
        try:
            modified = path.stat()
        except OSError:
            raise ValueError(self.mcp_text('changed')) from None
        return {'context': context, 'scope': scope, 'name': name, 'path': path, 'modified': modified.st_mtime_ns}

    def remove_mcp(self, prepared, callback):
        context = prepared['context']
        self._check_mcp_context(context)
        try:
            unchanged = context['remote'] is not None or prepared['path'].stat().st_mtime_ns == prepared['modified']
        except OSError:
            unchanged = False
        if not unchanged:
            raise ValueError(self.mcp_text('changed'))
        def finished(result):
            if result.get('ok'):
                c = self.controller
                deferred = c._pool.protected(context['record'])
                if context['remote']:
                    c.remoteProjectConfig.apply_saved_mcp(context['workspace'], result.get('remoteText'))
                else:
                    c._reload_mcp_scope(prepared['scope'], context['workspace'], removed=prepared['name'])
                callback({'ok': True, 'result': {'deferred': deferred}})
            else:
                issue = result.get('issue') or {'code': 'unavailable'}
                callback({'ok': False, 'error': issue_text(issue, self.controller.language == 'en')})
        self._mcp_job(context, 'mcp-remove', {'name': prepared['name']}, finished)

    @Slot(str, bool)
    @Slot(str, bool, str)
    def addMcp(self, text, local, name=''):
        if self._busy or self.controller.kernelBusy:
            return
        def finished(result):
            self._mcp_name_prompt = result.get('namePrompt', {})
            self._install_state = 'succeeded' if result['ok'] else 'failed'
            self._install_message = result.get('error', '')
            self.changed.emit()
        try:
            self._install_state, self._install_message = 'installing', self.mcp_text('connecting')
            def checked(prepared, preview):
                if not prepared:
                    finished({'ok': False, 'error': preview['error'], 'namePrompt': preview if preview['code'] == 'name-required' else {}})
                    return
                if preview['conflicts']:
                    finished({'ok': False, 'error': preview['conflicts'][0]['message']})
                    return
                try:
                    self.commit_mcp(prepared, finished)
                except ValueError as error:
                    finished({'ok': False, 'error': str(error)})
            self.check_mcp({'text': text, 'project': local, 'name': name, 'probe': False}, checked)
        except ValueError as error:
            finished({'ok': False, 'error': str(error)})

    @Slot()
    def openTerminal(self):
        if self._busy or self.controller.kernelBusy: return
        _, cwd, agent_dir, agent = self._context()
        directory, root = self.controller.store.directory, self.controller.root
        def prepare():
            release = self.controller._release
            try:
                resource_command(release, cwd, agent_dir, agent, action="scan")
            except RuntimeError:
                pass  # A damaged settings file must not block its repair terminal.
            runtime = console_runtime(release, directory, agent_dir, root / "runtime/bridge.mjs")
            if agent.get("safeMode"):
                cwd_safe = directory / "pi-console/safe-workspace"
                cwd_safe.mkdir(parents=True, exist_ok=True)
            else:
                cwd_safe = cwd
            return prepare_terminal(runtime, directory, agent_dir, cwd_safe, directory / "pi/sessions", npm_config=agent)
        self._start("terminal", "正在准备内嵌 Pi 终端…", prepare)

    @Slot(bool)
    def setRecoveryMode(self, enabled):
        c = self.controller
        if self._busy or c.kernelBusy: return
        old = c.store.data["agent"].get("safeMode", False)
        try:
            from .database import release
            for record in c._pool.records.values():
                release(record)
            c.store.data["agent"]["safeMode"] = enabled
            c.store.save()
        except (OSError, RuntimeError):
            c.store.data["agent"]["safeMode"] = old
            return c.toast.emit("恢复模式设置保存失败")
        c._restart_pi(); c.changed.emit()
        c.database.changed.emit()
        self.scan()

    @Slot()
    def restoreFactory(self):
        c = self.controller
        if getattr(c, '_pending_kernel_candidate', None) is not None:
            c._begin_startup_kernel_verification()
            return c.toast.emit("请等待当前任务结束")
        if self._busy or c.kernelBusy: return
        if any(record.busy for record in c._pool.records.values()):
            return c.toast.emit("请等待所有任务结束后恢复 Pi 内核")
        _, cwd, _, agent = self._context()
        self._start("factory", "正在备份配置并恢复出厂内核…", lambda: prepare_factory(c.root, c.store.directory, agent, cwd))
        c._kernel_busy = True; c.changed.emit()

    @Slot()
    def openBackup(self):
        if self._backup: QDesktopServices.openUrl(QUrl.fromLocalFile(self._backup))

    def _apply_factory(self, value):
        c = self.controller
        pointer = c.store.directory / "kernels/active.json"
        old_pointer = pointer.read_bytes() if pointer.exists() else None
        old_agent = c.store.data["agent"]
        new_agent = {**copy.deepcopy(DEFAULTS["agent"]), "agentDir": value["agentDir"], "safeMode": True,
                     "toolPermissionMode": old_agent.get("toolPermissionMode", "auto")}
        try:
            c.store.data["agent"] = new_agent
            c.store.save()
            temp = pointer.with_suffix(".tmp")
            release = Path(value["release"])
            temp.write_text(json.dumps({"version": installed_version(release), "directory": release.name}), encoding="utf-8")
            temp.replace(pointer)
        except (OSError, RuntimeError):
            c.store.data["agent"] = old_agent
            c.store.save()
            if old_pointer is not None: pointer.write_bytes(old_pointer)
            raise
        c._release = Path(value["release"])
        c._restart_pi()
        self._backup = value["backup"]
        self._extensions = []
        c._view.resources = {"tools": [], "skills": [], "extensions": [], "diagnostics": []}
        c.agentResourcesChanged.emit()
        c._kernel_status = "已恢复出厂内核（恢复模式）"

    def _finished(self, name, result):
        if not name.startswith("pi-admin:") or self.controller._closing: return
        if name in ('pi-admin:mcp-check', 'pi-admin:mcp-add', 'pi-admin:mcp-remove'):
            callback, self._mcp_callback = self._mcp_callback, None
            self._mcp_progress = None
            self._mcp_cancel = None
            self._busy, self._status = False, ''
            if callback:
                callback(result['value'] if result['ok'] else {'ok': False, 'issue': {'code': 'unavailable'}})
            self.changed.emit()
            return
        outcome = dict(result)
        self._apply_finished(name, outcome)
        self.operationFinished.emit(name, outcome)

    def _apply_finished(self, name, result):
        action, c = name.split(":", 1)[1], self.controller
        self._busy = False
        release_pending, self._job_release_pending = self._job_release_pending, False
        if release_pending and self._job_context is not None:
            current_key = self._resource_key()
            if self._job_context[0] == current_key[0] and self._job_context[2] == current_key[2]:
                self._job_context = current_key
        if action == "details":
            self._extension_details = ({**result["value"], "busy":False} if result["ok"] else {**self._extension_details,"busy":False,"error":str(result["value"])}) if self._job_context == self._resource_key() else {}
            self._status = self._extension_details.get("error", "")
            self.changed.emit(); return
        if action == "enable-global":
            target,self._global_target = self._global_target,None
            if result["ok"] and target:
                record,path=target
                record.extension_modes.pop(path,None)
                self._save_modes(record)
                c._restart_pi()
        if action == "extension-check":
            if self._job_context != self._resource_key():
                self._extension_update = {}
            elif result["ok"]:
                self._extension_update = result["value"]
            else:
                self._extension_update = {**self._extension_update, "status": "error", "message": str(result["value"])}
            self._status = self._extension_update.get("message", "")
            self.changed.emit()
            return
        if action == "factory": c._kernel_busy = False
        if not result["ok"]:
            self._status = str(result["value"])
            if action == "npm": self._npm_status = self._status
            if action == "install":
                self._install_state, self._install_message = "cancelled" if action=="install" and self._install_cancel and self._install_cancel.is_set() else "failed", self._status
                if action=="install":self._install_cancel=None
            c.toast.emit(self._status); self.changed.emit()
            if action == "factory": c.changed.emit()
            return
        try:
            value = result["value"]
            if action == "npm":
                self._npm_status = str(value); self.changed.emit(); return
            if action == "install":
                self._install_state, self._install_message = "succeeded", value["message"]
                if action=="install":self._install_cancel=None
                c._restart_pi()
                self._status = value["message"]
                c.toast.emit("扩展安装成功；运行中的任务完成后应用")
                self._extensions = value["extensions"] if self._job_context == self._resource_key() else []
                self._extensions_context = self._job_context if self._job_context == self._resource_key() else None
                self.changed.emit()
                if self._job_context != self._resource_key(): self.scan()
                return
            if action in ("scan", "toggle", "reload", "enable-global", "remove"):
                if action in ("toggle", "reload", "remove"):
                    c._restart_pi()
                if self._job_context != self._resource_key():
                    self._extensions = []
                    self._extensions_context = None
                    self.changed.emit()
                    self.scan()
                    return
                self._extensions = value
                self._extensions_context = self._job_context
                self._status = "已启用 " + str(sum(row["enabled"] for row in value)) + " / " + str(len(value)) + " 个扩展"
                if action in ("toggle", "reload", "remove"):
                    c.toast.emit("已保存；运行中的任务完成后应用扩展设置")
            elif action == "terminal":
                launch_terminal(value)
                self._status = "Pi 管理终端已打开，返回后可刷新扩展列表"
            elif action == "factory":
                self._apply_factory(value)
                self._status = "已恢复出厂内核；原配置已备份，项目和聊天记录已保留"
                c.toast.emit(self._status)
            self.changed.emit()
            if action == "factory":
                c.changed.emit()
                self.scan()
        except (OSError, RuntimeError, ValueError) as exc:
            result.update(ok=False, value=str(exc))
            self._status = str(exc); self.changed.emit(); c.toast.emit(self._status)
            if action == "factory": c.changed.emit()
