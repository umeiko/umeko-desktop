"""The Agent's allowlisted desktop API. All mutations use live UI controllers."""
from __future__ import annotations

import copy
import json
import math
import re
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, QUrl
from .app_changelog import read_version_and_changelog
from .chat_wallpaper import validate_options
from .model_groups import GROUP_MODEL, GROUP_PROVIDER, model_choices
from .session_requests import SessionRequests
from .system_snapshot import request_snapshot
from .themes import BASES


def redacted(value):
    if isinstance(value, list):
        return [redacted(item) for item in value]
    if isinstance(value, dict):
        def sensitive(key, item):
            name = re.sub(r'[^a-z]', '', key.lower())
            return isinstance(item, (str, dict, list)) and bool(item) and not name.startswith('has') and (
                name in ('key', 'token', 'credentials', 'authorization') or name.endswith(('password', 'secret', 'apikey', 'accesstoken', 'refreshtoken', 'bearertoken')))
        output = {}
        for key, item in value.items():
            if key == 'requestHeaders' and isinstance(item, list):
                output[key] = [{**row, 'value': '[redacted]'} for row in item if isinstance(row, dict)]
            elif key == 'fields' and isinstance(item, list):
                output[key] = [{name: ('[redacted]' if field.get('secret') and name == 'value' and datum else
                                      copy.deepcopy(datum) if name in ('key', 'type', 'secret') else redacted(datum))
                                for name, datum in field.items()} if isinstance(field, dict) else redacted(field)
                               for field in item]
            else:
                output[key] = '[redacted]' if sensitive(key, item) else redacted(item)
        return output
    return value


class UmekoControl(QObject):
    def __init__(self, backend):
        super().__init__(backend)
        self.b = backend
        self.operations = json.loads((backend.root/'runtime/umeko-operations.json').read_text(encoding='utf-8'))['operations']
        self.operations = {
            name: {**spec, **({'_local_action': name.split('.', 1)[1]} if spec.get('target') == 'local-capabilities' else {})}
            for name, spec in self.operations.items()
            if 'python' in spec.get('editions', ['python'])
        }
        self.jobs = {}
        self.session_requests = SessionRequests(backend)
        self._dispatching = None
        self._workers = {}
        self._native = {}
        self._plugins = {}
        backend.jobStarted.connect(self._job_started)
        backend.jobDone.connect(self._job_finished)
        backend.localCapabilities.operationFinished.connect(self._worker_finished)
        backend.piCommandStarted.connect(self._native_started)
        backend._pool.event.connect(self._native_event)
        backend.providerPlugins.finished.connect(self._plugin_finished)
        backend.piManagement.operationFinished.connect(self._management_finished)
        backend.appAbout.updater.changed.connect(self._installation_changed)
        self.timer = QTimer(self)
        self.timer.setInterval(150)
        self.timer.timeout.connect(self._drain)

    def _sessions(self):
        rows = []
        for source in self.b._sessions:
            row = {key: source.get(key, '') for key in ('id', 'title', 'file', 'workspace', 'model', 'provider')}
            row.update(self.b.store.data.get('sessionMeta', {}).get(row['id'], {}))
            record = self.b._pool.find(row['id'])
            row['running'] = bool(record and record.busy)
            rows.append(row)
        return rows

    def _caller(self, key):
        return self.b._pool.records.get(key)

    def _local_capability_blocker(self, spec, args):
        """Use the LocalCapabilities occupancy predicate for Agent mutations.

        Agent requests and the QML controller must see the same structured
        blocker.  Read-only catalog requests have no occupancy side effects
        and therefore bypass the predicate.
        """
        if spec.get('target') != 'local-capabilities':
            return {}
        action = spec.get('_local_action') or ''
        if not action:
            return {}
        if action in ('list', 'get'):
            return {}
        return self.b.localCapabilities.operation_blocker(action, args.get('id'))

    def _blocked(self, spec, args, caller):
        local_blocker = self._local_capability_blocker(spec, args)
        if local_blocker.get('blocked'):
            return True
        records = list(self.b._pool.records.values())
        mode = spec.get('idle')
        if mode == 'target':
            record = self.b._pool.find(args['sessionId']) if args.get('sessionId') else caller or self.b._view
            return bool(record and record.busy)
        if spec.get('target') == 'management' and (self.b.piManagement.busy or self.b.kernelBusy): return True
        if spec.get('method') == 'checkKernel' and (self.b._view.busy or self.b.kernelBusy): return True
        if mode == 'all' and (any(r.busy for r in records) or self.b.piManagement.busy or self.b.kernelBusy): return True
        if mode == 'view' and (self.b._view.busy or caller and caller.busy): return True
        if mode == 'provider' and args.get('id'):
            return self.b._models_busy(args['id']) or args['id'] in self.b.providerPlugins.busy
        if mode == 'models':
            return self.b._models_busy()
        if mode == 'session':
            record = self.b._pool.find(args['id'])
            return bool(record and record.busy or args['id'] in self.b._management_jobs)
        if spec.get('method') in ('renameSession', 'forkSessionById') and args.get('id'):
            return args['id'] in self.b._management_jobs or args['id'] in self.b._session_files.pending
        return False

    def allows_ocr_asset_request(self, caller, request):
        from .local_capabilities import OCR_CAPABILITIES
        args = request.get('arguments')
        if not isinstance(args, dict):
            return False
        operation = request.get('operation')
        if operation in ('localCapabilities.get', 'localCapabilities.download'):
            selector = args.get('id')
            return isinstance(selector, str) and selector in OCR_CAPABILITIES and self.b.cowork.allows_ocr_assets(caller, selector)
        if operation == 'jobs.get' and isinstance(args.get('id'), str):
            job = self.jobs.get(args['id'], {})
            selector = job.get('assetSelector')
            return (job.get('assetCaller') == caller.key and selector in OCR_CAPABILITIES
                    and self.b.cowork.allows_ocr_assets(caller, selector))
        return False

    def allows_runtime_lease_request(self, caller, request):
        """Allow only the runtime's narrow, session-owned lease operations.

        The caller record is authoritative for ownership.  A Pi process cannot
        select another session's owner key or lease an unrelated capability.
        """
        if not getattr(caller, 'key', '') or not isinstance(request, dict):
            return False
        pool = getattr(self.b, '_pool', None)
        if pool is not None and (pool.records.get(caller.key) is not caller or caller.process is None):
            return False
        operation = request.get('operation')
        args = request.get('arguments')
        if not isinstance(args, dict):
            return False
        if operation == 'localCapabilities.acquireRuntimeLease':
            from .local_capabilities import OCR_CAPABILITIES, REMOTE_ENGINE_IDS
            if set(args) - {'capability', 'assetId'}:
                return False
            capability = args.get('capability')
            asset_id = args.get('assetId', '')
            if not isinstance(capability, str) or not isinstance(asset_id, str):
                return False
            if capability in OCR_CAPABILITIES:
                return not asset_id and (not caller.cowork or self.b.cowork.allows_ocr_assets(caller, capability))
            if capability == 'remote-engine':
                return asset_id in REMOTE_ENGINE_IDS
            return False
        if operation == 'localCapabilities.releaseRuntimeLease':
            return set(args) == {'leaseId'} and isinstance(args['leaseId'], str) and 1 <= len(args['leaseId']) <= 128
        return False

    def _new_job(self, operation, status):
        while len(self.jobs) >= 128:
            completed = next((key for key, job in self.jobs.items() if job['status'] in ('done', 'failed')), None)
            if completed is None: break
            del self.jobs[completed]
        identifier = uuid.uuid4().hex
        self.jobs[identifier] = {'operation': operation, 'created': time.monotonic(), 'status': status, 'pending': set()}
        return identifier

    def _queue(self, operation, args, caller):
        if sum(job['status'] == 'queued' for job in self.jobs.values()) >= 32:
            raise ValueError('Too many pending Umeko changes; wait for existing jobs')
        identifier = self._new_job(operation, 'queued')
        self.jobs[identifier].update(arguments=copy.deepcopy(args), caller=caller.key if caller else '',
                                     cowork=bool(getattr(caller, 'cowork', '')))
        self.timer.start()
        return {'ok': True, 'status': 'queued', 'jobId': identifier,
                'message': '等待相关任务结束后应用；使用 jobs.get 查看结果。'}

    def _drain(self):
        if self.b._closing:
            self.timer.stop(); return
        for identifier, job in list(self.jobs.items()):
            if job['status'] != 'queued': continue
            caller = self._caller(job['caller'])
            if job['cowork'] and (caller is None or not self.b.cowork.allows_desktop_control(caller)):
                self._finish(identifier, {'ok': False, 'error': 'This Cowork role has not enabled umeko_desktop'})
                continue
            if time.monotonic() - job['created'] > 600:
                self._finish(identifier, {'ok': False, 'error': 'Timed out waiting for an idle desktop task'})
                continue
            spec = self.operations.get(job['operation'], {'idle': 'all'})
            if self._blocked(spec, job['arguments'], caller): break
            job['status'] = 'running'
            result = self.execute({'operation': job['operation'], 'arguments': job['arguments']}, caller, queue=False, _job_id=identifier)
            job.pop('arguments', None)
            if not result['ok'] or result.get('status') != 'accepted': self._finish(identifier, result)
            self.b.toast.emit(('Umeko 配置任务已开始' if job['status'] == 'running' else 'Umeko 配置任务已应用') if result['ok'] else 'Umeko 配置任务失败：' + result.get('error', ''))
        if not any(job['status'] == 'queued' for job in self.jobs.values()): self.timer.stop()

    def _finish(self, identifier, result):
        job = self.jobs[identifier]
        job.update(status='done' if result.get('ok') else 'failed', result=redacted(result))
        job.pop('arguments', None)
        job['pending'].clear()

    def _observe(self, identifier, token):
        self.jobs[identifier]['pending'].add(token)

    def _completed(self, identifier, token, result):
        job = self.jobs.get(identifier)
        if not job or job['status'] != 'running': return
        job['pending'].discard(token)
        if not result.get('ok') or not job['pending']: self._finish(identifier, result)

    def _job_started(self, name):
        if self._dispatching is None: return
        identifier = self._dispatching
        self._workers.setdefault(name, []).append(identifier)
        self._observe(identifier, ('worker', name))

    def _job_finished(self, name, result):
        if name.startswith(('pi-admin:', 'local-capabilities:', 'cowork-mcp:', 'cowork-skills:', 'irodori-tts:')):
            return  # Wait until the owning controller applies the result.
        self._worker_finished(name, result)

    def _worker_finished(self, name, result):
        identifiers = self._workers.get(name, [])
        if not identifiers: return
        identifier = identifiers.pop(0)
        if not identifiers: self._workers.pop(name, None)
        value = result.get('value')
        ok = bool(result.get('ok')) and not (isinstance(value, dict) and value.get('state') == 'error')
        final = {'ok': ok, 'value': value} if ok else {'ok': False, 'error': str(value.get('message', value) if isinstance(value, dict) else value)}
        self._completed(identifier, ('worker', name), final)

    def _management_finished(self, name, result):
        self._worker_finished(name, result)

    def _native_started(self, record, action):
        if self._dispatching is None: return
        identifier = self._dispatching
        self._native[record.key] = (identifier, action)
        self._observe(identifier, ('native', record.key))

    def _native_event(self, record, event):
        pending = self._native.get(record.key)
        if pending is None: return
        identifier, action = pending
        job = self.jobs[identifier]
        kind = event.get('type')
        if kind in ('resources', 'state') and 'resources' in event:
            resources = dict(event['resources'])
            if 'allTools' in resources:
                resources['allTools'] = [tool for tool in resources['allTools']
                    if tool.get('visible', True) and tool.get('exposure') != 'hidden']
            job['resources'] = redacted(resources)
        if kind not in ('done', 'exit', 'error'): return
        self._native.pop(record.key, None)
        ok = kind == 'done' and not record.failed and not record.cancelled
        result = {'ok': ok, 'action': action}
        if 'resources' in job: result['resources'] = job.pop('resources')
        if not ok: result['error'] = event.get('message') or ('Pi operation was cancelled' if record.cancelled else 'Pi operation failed or exited before completion')
        self._completed(identifier, ('native', record.key), result)

    def _plugin_finished(self, provider_id, payload):
        identifier = self._plugins.pop(provider_id, None)
        if identifier is None: return
        result = {'ok': False, 'error': payload['error']} if 'error' in payload else {'ok': True, 'value': payload.get('result')}
        self._completed(identifier, ('plugin', provider_id), result)

    def _installation_changed(self, value):
        identifier = self._dispatching
        if identifier is None:
            identifier = next((key for key, job in self.jobs.items() if job['status'] == 'running' and job['operation'] == 'updates.install'), None)
        if identifier is None or self.jobs[identifier]['operation'] != 'updates.install': return
        self._observe(identifier, ('installation', 'update'))
        if value.get('state') == 'error' or value.get('busy') is False:
            self._completed(identifier, ('installation', 'update'), {'ok': value.get('state') != 'error', 'value': value, **({'error': value.get('message', 'Update installation failed')} if value.get('state') == 'error' else {})})

    def _wallpaper(self, operation, args, job_id):
        service = self.b.chatWallpaper
        if operation == 'wallpaper.get':
            return {'wallpaper': service.settings, 'defaults': service.defaults,
                    'maximumOpacity': service.maximumOpacity, 'theme': self.b.config['theme']}

        service.require_idle()
        reset = operation == 'wallpaper.reset'
        patch = args.get('config', {})
        validate_options(patch)
        options = service.defaults if reset else {**service.settings, **patch}
        source = args.get('path', '')
        if not source:
            if not reset and not patch:
                raise ValueError('请提供图片路径或至少一项背景设置')
            if not service.apply(reset, options):
                raise ValueError(service.draft['error'])
            return {'status': 'applied', 'wallpaper': service.settings}

        path = Path(source).expanduser()
        if not path.is_absolute() or path.drive.startswith('\\\\'):
            raise ValueError('请提供 Umeko 所在设备上的本地图片绝对路径')
        return self._appearance_job(
            operation, job_id, lambda completed: service.replace_image(path, options, completed),
        )

    def _appearance_job(self, operation, job_id, start):
        identifier = job_id or self._new_job(operation, 'running')
        token = ('appearance', identifier)

        def completed(error):
            result = {'ok': False, 'error': error} if error else {
                'ok': True, 'theme': self.b.config['theme'], 'wallpaper': self.b.chatWallpaper.settings,
            }
            self._completed(identifier, token, result)

        try:
            start(completed)
        except (RuntimeError, ValueError) as error:
            self._finish(identifier, {'ok': False, 'error': str(error)})
            raise
        self._observe(identifier, token)
        return {'status': 'accepted', 'jobId': identifier}

    def execute(self, request, caller=None, queue=True, _job_id=None, *, reply=None):
        return self._dispatch(request, caller, queue, _job_id, reply=reply)

    def _confirmed_widget_install(self, arguments, caller):
        # Only the in-process Widget host calls this after native confirmation.
        # No JSON field, operation name or caller-supplied flag enables it.
        return self._dispatch({'operation':'extensions.install','arguments':arguments},
                              caller, False, _widget_install=True)

    def _dispatch(self, request, caller=None, queue=True, _job_id=None, *, _widget_install=False, reply=None):
        try:
            if not isinstance(request, dict) or set(request) - {'operation', 'arguments'}: raise ValueError('Expected operation and arguments')
            operation = request.get('operation')
            args = request.get('arguments', {})
            if not isinstance(operation, str) or not isinstance(args, dict): raise ValueError('Invalid desktop request')
            if len(json.dumps(args)) > 2 * 1024 * 1024: raise ValueError('Desktop arguments exceed 2 MiB')
            im_channel = getattr(getattr(getattr(self.b, 'desktopPlugins', None), 'global_agents', None), 'im_channel', None)
            if im_channel and getattr(im_channel, 'is_external', None) and im_channel.is_external(caller):
                raise ValueError('外部 IM 回合不可调用桌面管理能力。')
            if operation.startswith('workbenches.'):
                result = self.b.workbenches.manage(caller, operation, args,
                    (lambda value: reply({'operation': operation, **value})) if reply else None)
                if result is None:
                    return None
            elif operation == 'group_chat.reply' and reply is not None:
                result = self.b.desktopPlugins.global_agents.execute(
                    operation, args, caller, reply=lambda value: reply({'operation': operation, **value}))
                if result is None:
                    return None
            elif operation == 'session_group.submit':
                result = self.b.sessionGroup.report(caller, args,
                    reply=(lambda value: reply({'operation': operation, **value})) if reply else None)
                if result is None:
                    return None
            elif operation in ('sessions.send', 'sessions.reply', 'sessions.status', 'sessions.result', 'sessions.recover'):
                result = self.session_requests.execute(operation, args, caller, reply)
                if result is None:
                    return None
            elif operation == 'system.get':
                if reply is None or not caller or not caller.process:
                    raise ValueError('system.get 必须在会话中单独调用')
                if args:
                    raise ValueError('system.get 无需参数')
                result = request_snapshot(self.b, caller, lambda value: reply({'operation': operation, **value}), self)
                if result is None:
                    return None
            else:
                widget_reply = None
                if operation == 'widgets.call' and reply is not None:
                    widget_reply = lambda value: reply({'ok': True, 'operation': operation, **value})
                result = self._execute(operation, args, caller, queue, _job_id,
                                       _widget_install=_widget_install, widget_reply=widget_reply)
                if result is None:
                    return None
            return {'ok': True, 'operation': operation, **result}
        except Exception as error:
            result = {'ok': False, 'status': 'failed', 'operation': request.get('operation', '') if isinstance(request, dict) else '', 'error': str(error)}
            if _job_id is not None:
                self._finish(_job_id, result)
                result['jobId'] = _job_id
            return result

    def _execute(self, operation, args, caller, queue, job_id=None, *, _widget_install=False, widget_reply=None):
        b = self.b
        # These two operations are private runtime bridges. They deliberately
        # live outside the published operation catalog so ordinary agents
        # cannot discover or batch them. The Pi session record is the sole
        # owner identity used by the capability manager.
        if operation in ('localCapabilities.acquireRuntimeLease', 'localCapabilities.releaseRuntimeLease'):
            if not caller or not self.allows_runtime_lease_request(caller, {'operation': operation, 'arguments': args}):
                raise ValueError('Runtime lease is not allowed for this caller')
            if operation.endswith('acquireRuntimeLease'):
                return b.localCapabilities.acquire_runtime_lease(
                    args['capability'], args.get('assetId', ''), owner=caller.key)
            if not b.localCapabilities.release_runtime_lease(args['leaseId'], owner=caller.key):
                raise ValueError('Runtime lease does not belong to this session')
            return {'released': True}
        if operation == 'vision.configure' and caller:
            if caller.cowork and b.cowork.image_paths_only(caller):
                raise ValueError('Quick OCR cannot change global vision settings')
            if (b.store.data['ui'].get('visionSetupDeclined') or b._vision_setup.waiting) and (
                    {'model', 'providerId', 'toolEnabled'}.intersection(args.get('config', {}))):
                raise ValueError('Only the user can enable auxiliary vision in Settings after a setup request.')
        if operation in ('reminders.manage', 'desktop_pet.reminder'):
            return b.desktopPlugins.reminders.call(caller,args)
        if operation == 'desktop_pet.send_to_user':
            return b.desktopPlugins.pet.assistant.send(caller, args)
        if operation == 'desktop_pet.soul_note':
            return b.desktopPlugins.pet.assistant.record_soul_note(caller, args)
        if operation == 'group_chat.reply':
            return b.desktopPlugins.global_agents.execute(operation,args,caller)
        if caller and getattr(caller,'global_agent','') and operation not in ('help','models.list') and not b.desktopPlugins.pet.assistant.allows_timer(caller, operation, args):
            raise ValueError('请通过 super_agent 联系其他智能体或会话')
        if operation.startswith('remote-environments.'):
            spec = self.operations.get(operation)
            fields = tuple(field[0] for field in spec['args']) if spec else ()
            if not spec or set(fields) != set(args) or not all(isinstance(args[field], str) for field in fields):
                raise ValueError('Invalid remote environment operation or arguments')
            registry = b._remote_environments
            if operation == 'remote-environments.list':
                return {'environments': registry.rows()}
            if operation == 'remote-environments.add':
                return {'environment': registry.add(args['name'], args['host'], args['platform'])}
            if operation == 'remote-environments.remove':
                registry.remove(args['name'])
                return {'name': args['name'], 'status': 'removed'}
            raise ValueError('Run the connection test from the Pi desktop tool.')
        if operation == 'extensions.install' and not _widget_install:
            raise ValueError('Agent package installation must use umeko_desktop with pi.run; confirmed Widget installs use the private host entry')
        if operation == 'help':
            docs = b.store.directory/'agent-docs'
            if not (docs/'README.md').is_file(): docs = b._release/'umeko-docs'
            topics={'plugins':'plugins.md','provider':'provider-plugins.md','speech':'speech-engine.md','generation':'generation-providers.md',
                    'settings':'settings.md','themes':'themes.md','widget':'widget-plugins.md',
                    'agents':'global-agents.md','sessions':'sessions.md','troubleshooting':'sessions.md','command_rules':'command-rules.md','hooks':'hooks.md',
                    'local-capabilities':'local-capabilities.md', 'computer-use':'computer-use.md', 'database':'database.md', 'cowork':'cowork.md'}
            topic=args.get('topic','')
            topic={'排查':'troubleshooting','诊断':'troubleshooting','插件':'plugins','provider插件':'provider','widget插件':'widget','供应商':'provider', '数据库':'database','语音':'speech'}.get(str(topic).lower(),str(topic).lower())
            if topic and topic not in topics:raise ValueError('topic 请选择 ' + '、'.join(topics))
            if topic and not (docs/topics[topic]).is_file():
                docs = b._release/'umeko-docs'
            result={'docsRoot':str(docs),'entry':str(docs/(topics[topic] if topic else 'README.md')),'topics':{key:str(docs/value) for key,value in topics.items()}}
            # Keep these guides available on demand even without file tools.
            if topic in ('agents','sessions','troubleshooting','generation','settings','themes','local-capabilities','computer-use','database','cowork','hooks'):result['document']=(docs/topics[topic]).read_text(encoding='utf-8')[:65536]
            if topic in ('widget','plugins'):result['activeWidgets']=b.desktopPlugins.bridge.list(True,caller)
            return result
        if operation.startswith('widgets.'):
            spec=self.operations.get(operation)
            if not spec or set(args)-{field[0] for field in spec['args']}:raise ValueError('未知 Widget 操作或参数')
            values={}
            for field in spec['args']:
                name,kind=field[:2]
                if name not in args and len(field)<3:raise ValueError('Missing argument: '+name)
                value=args.get(name,copy.deepcopy(field[2]) if len(field)>2 else None)
                if not {'string':isinstance(value,str),'boolean':type(value) is bool,'integer':type(value) is int,'json':isinstance(value,dict)}[kind]:raise ValueError(name+' must be '+kind)
                values[name]=value
            sandbox = getattr(b, 'windowsSandbox', None)
            if sandbox is not None and sandbox.state['enabled']:
                if operation == 'widgets.import':
                    raise ValueError('Importing custom Widgets is disabled while the Windows sandbox is enabled.')
                if operation == 'widgets.hotReload' and values['enabled']:
                    raise ValueError('Enabling Widget hot-reload is disabled while the Windows sandbox is enabled.')
            starts_widget_code = operation in ('widgets.call', 'widgets.config', 'widgets.open', 'widgets.reload') or (
                operation in ('widgets.enable', 'widgets.activate') and values['enabled'])
            if sandbox is not None and sandbox.state['enabled'] and starts_widget_code:
                identifier = values['id']
                plugin = b.desktopPlugins.entries.get(identifier, {})
                perms = set(plugin.get('permissions', []))
                if operation == 'widgets.reload' and identifier in b.desktopPlugins.entries and not b.desktopPlugins.is_builtin(identifier):
                    try:
                        disk_manifest = json.loads((b.desktopPlugins.path(identifier) / 'manifest.json').read_text(encoding='utf-8-sig'))
                        if isinstance(disk_manifest, dict) and isinstance(disk_manifest.get('permissions'), list):
                            perms.update(p for p in disk_manifest['permissions'] if isinstance(p, str))
                    except (OSError, ValueError):
                        pass
                terminal_read = (identifier == 'terminal' and operation == 'widgets.call'
                                 and values['method'] in ('list', 'read', 'interrupt'))
                if 'process.execute' in perms and not terminal_read:
                    raise ValueError('This Widget starts processes outside the Windows sandbox. Use bash, powershell or background_job to run the command in the sandbox.')
            return b.desktopPlugins.bridge.execute(operation,values,caller,self,reply=widget_reply)
        if operation.startswith('hooks.'):
            if not getattr(caller, 'hooks_available', False) or caller.task_attempt or caller.prepared_task:
                raise ValueError('Hooks require a local desktop session')
            spec = self.operations.get(operation)
            if not spec or set(args) - {field[0] for field in spec['args']}:
                raise ValueError('Unknown hook operation or argument')
            for name, kind, *default in spec['args']:
                if name not in args and default:
                    continue
                if not isinstance(args.get(name), {'string': str, 'boolean': bool, 'json': dict}[kind]):
                    raise ValueError('Missing or invalid hook argument: ' + name)
            workspace = caller.workspace or b.store.default_workspace
            if args.get('workspace') and Path(args['workspace']).resolve() != Path(workspace).resolve():
                raise ValueError('Hooks can only target the active session workspace')
            return b.user_hooks.operation(operation, args, workspace)
        if operation == 'operations.list':
            prefix = args.get('prefix', '')
            return {'operations': {name: spec for name, spec in self.operations.items() if name.startswith(prefix)},
                    'reads': ['settings.get', 'providers.list', 'models.list', 'characters.list', 'characters.get', 'characters.config', 'plugins.list', 'plugins.getConfig', 'themes.list', 'projects.list', 'sessions.list', 'sessions.get', 'mcp.get', 'status.get', 'jobs.get', 'system.get', *[name for name,spec in self.operations.items() if spec.get('read')]]}
        if operation == 'batch':
            operations = args.get('operations')
            if not isinstance(operations, list) or not 1 <= len(operations) <= 32: raise ValueError('batch needs 1-32 operations')
            if any(item.get('operation') == 'batch' for item in operations if isinstance(item, dict)): raise ValueError('Nested batches are not supported')
            if any(str(item.get('operation')).startswith('hooks.') for item in operations if isinstance(item, dict)):
                raise ValueError('Call hook operations individually')
            results = [self.execute(item, caller, queue) for item in operations]
            return {'ok': all(item['ok'] for item in results), 'results': results}
        if operation == 'settings.get':
            settings = b.config
            settings.pop('sessionMeta', None)
            return {'config': redacted(settings), 'activeSession': b.activeSession, 'callerSession': caller.id if caller else '',
                    'loginStartup': redacted(getattr(getattr(b, 'loginStartup', None), 'state', {}))}
        if operation == 'generation.get':
            if args: raise ValueError('generation.get takes no arguments')
            from .generation import generation_config
            voice_input = b.voiceInput
            irodori = getattr(b, 'irodoriTts', None)
            return {
                'config': b.multimodalPreferences,
                'providers': [{key: value for key, value in row.items() if key != 'baseUrl'}
                              for row in b.multimodalProviders],
                'toolSelections': generation_config(b.store.data),
                'correctionModels': b.transcriptionCorrectionModels,
                'voiceInput': {'configured': voice_input.configured, 'enabled': voice_input.enabled,
                               'microphones': voice_input.audioInputDevices},
                **({'irodori': redacted(irodori.snapshot())} if irodori is not None else {}),
            }
        if operation == 'generation.speechVoice':
            if set(args) - {'config', 'generationContextId'} or 'config' not in args:
                raise ValueError('Speech voice configuration expects a config object')
            return b.configure_speech_voice(args['config'], args.get('generationContextId') or None)
        if operation == 'settings.windowsSandbox':
            if args: raise ValueError('settings.windowsSandbox takes no arguments')
            return b.windowsSandbox.tool_state()
        if operation == 'providers.list': return {'providers': redacted(b.config['providers']), 'presets': b.commonProviders}
        if operation == 'models.list':
            return {'models': [dict(model='umeko/'+row['id'], id=row['id'], provider='umeko', displayProvider=row.get('owned_by', 'Umeko'), contextWindow=row['contextWindow'], vision='image' in row['input'],
                                    label=row['label'], group=row['id'] == GROUP_MODEL)
                               for row in model_choices(b.gateway)]}
        if operation == 'characters.list': return {'selected': b.characterStyle['id'], 'characters': b.characterPacks}
        if operation == 'characters.get': return {'character': b.characterStyle}
        if operation == 'characters.config': return {'path':str(b.store.directory/'character-config.json'), 'config':copy.deepcopy(b._character_config), 'overrides':copy.deepcopy(b._character_options)}
        if operation == 'plugins.list': return {'accounts': redacted(b.providerPlugins.rows), 'packages': b.providerPlugins.packages}
        if operation == 'plugins.resource':
            kind = args.get('kind')
            if kind not in ('sdk', 'develop'): raise ValueError('kind must be sdk or develop')
            name = 'umeko-provider-sdk-0.2.1.zip' if kind == 'sdk' else 'develop-umeko-provider.zip'
            path = next((folder/name for folder in (b.root/'provider-resources', b.root/'build/provider-resources') if (folder/name).is_file()), None)
            if path is None: raise ValueError('Bundled provider development resource is missing')
            return {'path': str(path.resolve())}
        if operation == 'plugins.getConfig':
            b.providerPlugins._record(args.get('id'))
            return {'config': redacted(json.loads(b.providerPlugins.configJson(args['id'])))}
        if operation == 'themes.list': return {'selected': b.config['theme'], 'themes': b.customThemes, 'builtins': list(BASES)}
        if operation == 'themes.prompt': return {'prompt': (b.root/'app/theme-prompt.txt').read_text(encoding='utf-8')}
        if operation == 'appearance.fonts': return {'fonts': b.availableFonts}
        if operation == 'projects.list': return {'projects': copy.deepcopy(b.store.data['projects'])}
        if operation == 'sessions.list':
            offset, limit = int(args.get('offset', 0)), int(args.get('limit', 100))
            if offset < 0 or not 1 <= limit <= 200: raise ValueError('offset >= 0; limit 1-200')
            rows = self._sessions()
            if args.get('workspace'): rows = [r for r in rows if r['workspace'] == args['workspace']]
            return {'sessions': rows[offset:offset+limit], 'total': len(rows)}
        if operation == 'sessions.get':
            identifier = args.get('id') or (caller.id if caller else b.activeSession)
            row = next((row for row in self._sessions() if row['id'] == identifier), None)
            if row is None: raise ValueError('Session ID does not exist')
            return {'session': row}
        if operation == 'mcp.get': return {'path': b.mcpConfigPath(args.get('scope', 'global')), 'config': redacted(json.loads(b.readMcp(args.get('scope', 'global'))))}
        if operation == 'status.get':
            return {'lastSendError': b.lastSendError,
                    'kernel': {'busy': b.kernelBusy, 'status': b.kernelStatus, 'version': b.kernelVersion},
                    'management': {'busy': b.piManagement.busy, 'status': b.piManagement.status, 'extensions': b.piManagement.extensions,
                    'npm': redacted(b.piManagement.npmConfig), 'npmStatus': b.piManagement.npmStatus},
                    'plugins': redacted(b.providerPlugins.rows), 'widgets':b.desktopPlugins.bridge.list(caller=caller), 'updates': {'busy': b.appAbout.busy, 'release': b.appAbout.release,
                    'download': b.appAbout.download, 'installation': b.appAbout.installation}, 'serverRunning': b.serverRunning, 'keys': b.proxyKeys}
        if operation == 'jobs.get':
            target=caller or b._view;token=target.key
            visible_jobs={key:job for key,job in self.jobs.items() if not job.get('widgetSession') or job['widgetSession']==token or
                          (job.get('widgetSessionId') and not job['widgetSessionId'].startswith('pending-') and job['widgetSessionId']==target.id and Path(job['widgetWorkspace']).resolve()==Path(target.workspace).resolve())}
            if args.get('id') and args['id'] not in visible_jobs: raise ValueError('Job ID does not exist in this session')
            return {'jobs': redacted([{'id': key, **{k: v for k, v in job.items() if k in ('operation', 'status', 'result')}}
                                     for key, job in visible_jobs.items() if not args.get('id') or key == args['id']])}
        spec = self.operations.get(operation)
        if spec and spec.get('target') == 'bridge':
            raise ValueError('Call this operation directly from a Pi session.')
        if spec is None: raise ValueError('Unknown Umeko operation; read the documentation or use operations.list')
        fields = spec['args']
        if set(args) - {field[0] for field in fields}: raise ValueError('Unknown argument for ' + operation)
        values = []
        for field in fields:
            name, kind = field[:2]
            if name not in args and len(field) < 3: raise ValueError('Missing argument: ' + name)
            value = args.get(name, field[2] if len(field) > 2 else None)
            valid = {'string': isinstance(value, str), 'number': type(value) in (int, float) and math.isfinite(value),
                     'integer': type(value) is int, 'boolean': type(value) is bool,
                     'json': isinstance(value, dict if name in ('config', 'fields') else list)}[kind]
            if not valid: raise ValueError(name + ' must be ' + kind)
            values.append(value)
        if operation == 'system.changelog':
            version, limit, include_notes, max_chars = values
            return read_version_and_changelog(
                b.root,
                kernel_version=getattr(b, 'kernelVersion', ''),
                version=version,
                limit=limit,
                include_notes=include_notes,
                max_chars=max_chars,
            )
        if spec.get('target') == 'cowork':
            from .cowork_builder import manage
            if not spec.get('async'):
                return manage(b.cowork, operation, args, caller)
            identifier = self._new_job(operation, 'running')
            previous, self._dispatching = self._dispatching, identifier
            try:
                result = manage(b.cowork, operation, args, caller)
                if self.jobs[identifier]['pending']:
                    return {'status': 'accepted', 'jobId': identifier}
                self._finish(identifier, {'ok': True, **result})
                return result
            except Exception as error:
                self._finish(identifier, {'ok': False, 'error': str(error)})
                raise
            finally:
                self._dispatching = previous
        if spec.get('target') == 'irodori':
            service = getattr(b, 'irodoriTts', None)
            if service is None:
                raise ValueError('Irodori-TTS service is unavailable')
            action = operation.split('.', 1)[1]
            if action == 'status':
                return {'irodori': redacted(service.snapshot())}
            if action == 'voices':
                snap = service.snapshot()
                return {'defaultVoice': snap['voice'], 'voices': redacted(snap['voices'])}
            sandbox = getattr(b, 'windowsSandbox', None)
            sandbox_enabled = bool(sandbox is not None and sandbox.state.get('enabled'))
            if action == 'configure':
                cfg_patch = values[0]
                if sandbox_enabled and isinstance(cfg_patch, dict):
                    effective_mode = cfg_patch.get('deployMode') or service.snapshot().get('deployMode', 'managed')
                    touches_host_exec = (
                        'binaryPath' in cfg_patch
                        or 'modelDir' in cfg_patch
                        or cfg_patch.get('deployMode') == 'managed'
                        or (effective_mode == 'managed' and (cfg_patch.get('activate') is True or cfg_patch.get('toolEnabled') is True))
                    )
                    if touches_host_exec:
                        raise ValueError(
                            'Windows Sandbox 已启用，禁止通过桌面控制配置本地可执行文件/模型目录或启动宿主机 Irodori-TTS 进程；'
                            '请在宿主机设置页面配置，或改用已有 HTTP 服务地址。'
                        )
                return {'status': 'applied', 'irodori': redacted(service.configure_dict(cfg_patch))}
            if action == 'addVoice':
                voice_cfg = values[0]
                will_pack = service.will_spawn_pack_speaker(voice_cfg)
                if sandbox_enabled and will_pack:
                    raise ValueError(
                        'Windows Sandbox 已启用，禁止通过桌面控制在宿主机执行 iro pack-speaker 进程；'
                        '请使用 voice_caption、已打包的 .irospk 文件，或在宿主机设置页面中导入 WAV。'
                    )
                if will_pack:
                    identifier = job_id or self._new_job(operation, 'running')
                    token = ('irodori', identifier)
                    self._observe(identifier, token)
                    try:
                        service.start_add_voice_job(
                            voice_cfg,
                            lambda res: self._completed(identifier, token, redacted(res)),
                        )
                    except Exception as error:
                        self._finish(identifier, {'ok': False, 'error': str(error)})
                        raise
                    return {'status': 'accepted', 'jobId': identifier}
                return {'status': 'applied', **redacted(service.add_voice_dict(voice_cfg))}
            if action == 'deleteVoice':
                return {'status': 'applied', **redacted(service.delete_voice(values[0]))}
            if action == 'test':
                if sandbox_enabled:
                    raise ValueError(
                        'Windows Sandbox 已启用，禁止通过桌面控制触发宿主机 Irodori-TTS 连通性测试或进程启动。'
                    )
                identifier = job_id or self._new_job(operation, 'running')
                token = ('irodori', identifier)
                self._observe(identifier, token)
                try:
                    service.start_test_job(
                        values[0],
                        lambda res: self._completed(identifier, token, redacted(res)),
                    )
                except Exception as error:
                    self._finish(identifier, {'ok': False, 'error': str(error)})
                    raise
                return {'status': 'accepted', 'jobId': identifier}
            raise ValueError('Unknown Irodori-TTS operation: ' + operation)
        if spec.get('target') == 'local-capabilities':
            manager = b.localCapabilities
            action = operation.split('.', 1)[1]
            if action in ('list', 'get'):
                return manager.snapshot(*values)
            local_blocker = self._local_capability_blocker(spec, args)
            if local_blocker.get('blocked'):
                # Destructive requests must never be replayed against a replacement asset.
                raise ValueError(local_blocker['message'])
            identifier = job_id or self._new_job(operation, 'running')
            if action == 'download' and caller:
                self.jobs[identifier].update(assetCaller=caller.key, assetSelector=values[0])
            previous = self._dispatching
            self._dispatching = identifier
            try:
                if action == 'setRoot':
                    manager.change_root(values[0])
                else:
                    manager.enqueue(action, *values)
            except Exception as error:
                self._finish(identifier, {'ok': False, 'error': str(error)})
                raise
            finally:
                self._dispatching = previous
            return {'status': 'accepted', 'jobId': identifier}
        if spec.get('target') == 'wallpaper':
            return self._wallpaper(operation, dict(zip((field[0] for field in fields), values)), job_id)
        if spec.get('target') == 'theme-marketplace':
            marketplace = b.themeMarketplace
            if operation == 'themes.catalog':
                return {
                    'selected': b.config['theme'],
                    'items': marketplace.catalog.list_catalog_items(b.customThemes, b.config['theme'], values[0]),
                }
            if operation == 'themes.repos':
                return {'repositories': marketplace.catalog.repositories()}
            if operation == 'themes.installFromCatalog':
                theme_id, repo_id = values[0], values[1] or 'official'
                return self._appearance_job(
                    operation, job_id, lambda completed: marketplace.start_install(repo_id, theme_id, completed),
                )
        if operation == 'desktop.importCompletionSound':
            path = Path(values[0]).expanduser()
            if not path.is_absolute():
                raise ValueError('请提供 Umeko 所在设备上的本地音频绝对路径。')
            identifier = job_id or self._new_job(operation, 'running')

            def completed(state):
                result = {'ok': False, 'error': state['error']} if state['error'] else {
                    'ok': True, 'name': state['name'], 'sound': 'custom',
                }
                self._finish(identifier, result)

            try:
                b.start_completion_sound_import(QUrl.fromLocalFile(str(path)), completed)
            except ValueError as error:
                self._finish(identifier, {'ok': False, 'error': str(error)})
                raise
            return {'status': 'accepted', 'jobId': identifier}
        if operation == 'themes.import':
            path = Path(values[0]).expanduser()
            if path.suffix.lower() == '.zip':
                return self._appearance_job(
                    operation, job_id, lambda completed: b.import_theme_package(path.resolve(), completed),
                )
        if operation in ('models.select', 'sessions.reasoning'):
            target = b._pool.find(args.get('sessionId', '')) if args.get('sessionId') else caller or b._view
            if not target: raise ValueError('Session is no longer loaded')
            if target.busy and queue: return self._queue(operation, {**args, 'sessionId': target.id}, caller)
            if target.busy: raise ValueError('Session is still busy')
            if operation == 'models.select':
                b.gateway.resolve(args['model'], args['provider'])
                if target.provider == GROUP_PROVIDER and target.process:
                    if target.subagents_active:
                        raise ValueError("Session still has active subagents")
                    target.stale = True
                target.provider, target.model = args['provider'], args['model']
                database = getattr(b, 'database', None)
                if database is not None:
                    database.reset(target)
                b._reconcile_reasoning(target)
                target.context_usage = {}
                if target is b._view:
                    b._remember_model_selection(target.provider, target.model)
            else:
                if args.get('value') != 'off' and args.get('value') not in b._reasoning_levels(target): raise ValueError('Reasoning must be off or one of the configured model levels')
                target.reasoning_effort = args['value']
                if target.id: b.store.data['sessionMeta'].setdefault(target.id, {})['reasoningEffort'] = args['value']
                if target is b._view: b.store.data['ui']['reasoningEffort'] = args['value']
                b._write_pi({'type': 'reasoning_effort', 'value': args['value']}, target)
            b.store.save(); b.changed.emit(); b.reasoningChanged.emit(); b.contextUsageChanged.emit()
            return {'status': 'applied', 'sessionId': target.id}
        exists = spec.get('exists')
        if spec['target'] == 'plugins' and exists == 'provider': b.providerPlugins._record(args.get('id'))
        if operation in ('plugins.addAccount', 'plugins.uninstall'):
            b.providerPlugins.require_package(args['plugin'], args['version'])
        source = {'provider': b.config['providers'], 'project': b.store.data['projects'], 'session': self._sessions()}.get(exists)
        if source is not None and not any(item['id'] == args.get('id') for item in source): raise ValueError(exists + ' ID does not exist')
        if operation == 'appearance.language' and args['language'] not in ('zh', 'en'): raise ValueError('language must be zh or en')
        if operation == 'appearance.fontScale' and not .3 <= args['scale'] <= 2: raise ValueError('scale must be 0.3-2')
        if operation == 'appearance.lineSpacing' and args['spacing'] not in ('compact', 'standard', 'relaxed'): raise ValueError('Invalid line spacing')
        if operation == 'sessions.cache' and not 0 <= args['size'] <= 2147483647: raise ValueError('size must be an integer from 0 to 2147483647')
        if operation == 'desktop.startup' and not b.loginStartup.state.get('available'): raise ValueError(b.loginStartup.state.get('reason') or 'Login startup settings are unavailable')
        if operation == 'documents.previewMode' and (args['fileType'] not in ('markdown', 'html') or args['mode'] not in ('source', 'rendered')): raise ValueError('Invalid document preview mode')
        if operation == 'desktop.configure':
            from .desktop_preferences import validate_patch
            validate_patch(values[0])
            if values[0].get("computerUseAutoApprove") is True:
                raise ValueError("Enable automatic computer control in Desktop settings.")
            if values[0].get("browserUseEnabled") is True or values[0].get("browserUseReadOnly") is False:
                raise ValueError("Enable browser control or turn off read-only mode in Desktop settings.")
        if operation == 'themes.select' and args['id'] not in [*BASES, *[t['id'] for t in b.customThemes]]: raise ValueError('Theme ID does not exist')
        if operation == 'themes.remove' and args['id'] not in [t['id'] for t in b.customThemes]: raise ValueError('Custom theme ID does not exist')
        if operation == 'themes.export':
            from .theme_packages import _check_export_destination
            valid_ids = {*BASES, *[t['id'] for t in b.customThemes], *[t['id'][len('custom:'):] for t in b.customThemes if t['id'].startswith('custom:')]}
            if args['id'] not in valid_ids:
                raise ValueError('Theme ID does not exist')
            export_path = Path(args['path']).expanduser()
            if not export_path.is_absolute():
                raise ValueError('请提供 Umeko 所在设备上的本地绝对路径')
            _check_export_destination(export_path)
            messages = []
            capture = lambda message: messages.append(message)
            b.toast.connect(capture)
            try:
                ok = b.exportTheme(args['id'], str(export_path))
            finally:
                b.toast.disconnect(capture)
            if not ok:
                raise ValueError(messages[-1] if messages else '主题导出失败')
            return {'status': 'applied', 'path': str(export_path), 'messages': messages}
        if operation == 'items.pin':
            items = b.store.data['projects'] if args['kind'] == 'project' else self._sessions() if args['kind'] == 'session' else []
            if not any(item['id'] == args['id'] for item in items): raise ValueError('Pin target does not exist')
        if operation == 'projects.add' and (not values[0] or any(not isinstance(path, str) or not Path(path).expanduser().is_dir() for path in values[0])): raise ValueError('paths must contain existing directories')
        if operation == 'workspace.set' and not Path(args['path']).expanduser().is_dir(): raise ValueError('Workspace directory does not exist')
        if operation == 'extensions.activation' and args['mode'] not in ('global','session','disabled'): raise ValueError('Invalid extension activation mode')
        if operation == 'agent.save':
            patch = values[0]
            allowed = {'maxTokens', 'instructions', 'autoCompaction', 'agentDir', 'skillPaths', 'extensionPaths', 'maxContextImages'}
            if set(patch) - allowed: raise ValueError('Unknown Agent setting')
            if 'maxTokens' in patch and (type(patch['maxTokens']) is not int or not 256 <= patch['maxTokens'] <= 32768): raise ValueError('maxTokens must be an integer from 256 to 32768')
            if 'autoCompaction' in patch and type(patch['autoCompaction']) is not bool: raise ValueError('autoCompaction must be boolean')
            if 'maxContextImages' in patch and (type(patch['maxContextImages']) is not int or patch['maxContextImages'] < 1): raise ValueError('maxContextImages must be a positive integer')
            for key in ('instructions', 'agentDir'):
                if key in patch and not isinstance(patch[key], str): raise ValueError(key + ' must be a string')
            if len(patch.get('instructions', '')) > 16000: raise ValueError('instructions exceeds 16000 characters')
            for key in ('skillPaths', 'extensionPaths'):
                if key in patch and (not isinstance(patch[key], list) or any(not isinstance(path, str) for path in patch[key])): raise ValueError(key + ' must be an array of paths')
        if operation == 'network.npm':
            if set(values[0]) - {'npmRegistry', 'npmUserconfig', 'npmCafile'}: raise ValueError('Unknown npm setting')
            values[0] = {**b.piManagement.npmConfig, **values[0]}
        if queue and self._blocked(spec, args, caller): return self._queue(operation, args, caller)
        if self._blocked(spec, args, caller): raise ValueError('The relevant task is still busy')
        if operation == 'agent.save': values[0] = {**b.store.data['agent'], **values[0]}
        if operation == 'settings.setWindowsSandbox':
            return b.windowsSandbox.configure(*values)
        if operation == 'projects.add':
            values[0] = [QUrl.fromLocalFile(str(Path(path).expanduser().resolve())).toString() for path in values[0]]
        for index, field in enumerate(fields):
            if field[0] == 'path': values[index] = QUrl.fromLocalFile(str(Path(values[index]).expanduser().resolve())).toString()
            if field[1] == 'json': values[index] = json.dumps(values[index], ensure_ascii=False)
        target = b if spec['target'] == 'backend' else getattr(b, {
            'plugins': 'providerPlugins', 'management': 'piManagement', 'about': 'appAbout',
            'startup': 'loginStartup', 'documents': 'documentPreview'}[spec['target']])
        messages = []
        capture = lambda message: messages.append(message)
        before = {p['id'] for p in b.config['providers']}
        if spec.get('async') and job_id is None: job_id = self._new_job(operation, 'running')
        previous_dispatch = self._dispatching
        self._dispatching = job_id
        b.toast.connect(capture)
        try:
            result = getattr(target, spec['method'])(*values)
            if operation == 'desktop.startup': result = b.loginStartup.state
        except Exception as error:
            if job_id is not None: self._finish(job_id, {'ok': False, 'error': str(error)})
            raise
        finally:
            self._dispatching = previous_dispatch
            b.toast.disconnect(capture)
        if spec.get('async') and spec['target'] == 'plugins' and args['id'] in b.providerPlugins.busy:
            self._plugins[args['id']] = job_id
            self._observe(job_id, ('plugin', args['id']))
        if operation in ('extensions.install', 'mcp.add') and b.piManagement.installState == 'failed':
            if job_id is not None: self._finish(job_id, {'ok': False, 'error': b.piManagement.installMessage})
            raise ValueError(b.piManagement.installMessage)
        if result is False or any(re.search(r'无效|失败|请先|请等待|不能|不存在|请选择|无法|不支持|错误|不能为空', message) for message in messages):
            if job_id is not None: self._finish(job_id, {'ok': False, 'error': messages[-1] if messages else 'Umeko rejected the operation'})
            raise ValueError(messages[-1] if messages else 'Umeko rejected the operation')
        created = [p['id'] for p in b.config['providers'] if p['id'] not in before]
        output = {'status': 'accepted' if spec.get('async') else 'applied'}
        if result is not None: output['result'] = redacted(result)
        if created: output['createdProviderIds'] = created
        if messages: output['messages'] = messages
        if job_id is not None:
            output['jobId'] = job_id
            if self.jobs[job_id]['status'] == 'failed':
                return {'status': 'failed', **self.jobs[job_id]['result'], 'jobId': job_id}
            if not self.jobs[job_id]['pending'] and self.jobs[job_id]['status'] == 'running':
                if result is None and not messages: output['message'] = 'Operation finished without starting background work'
                self._finish(job_id, {'ok': True, **output})
        return output
