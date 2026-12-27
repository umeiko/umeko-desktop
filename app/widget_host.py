"""Small asynchronous, allow-listed host API for portable Widget pages/workers.

Native Pi administration owns the work. A Widget never receives the application
backend, provider settings, credentials, or permission-setting operations.
"""
from __future__ import annotations

import copy
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from .tool_visibility import catalog, NATIVE_ID
from .plugin_sessions import OPERATIONS as SESSION_OPERATIONS, PluginSessions
from .workflow_chats import OPERATIONS as WORKFLOW_OPERATIONS, WorkflowChats
from .im_widget_channel import DIRECT_WIDGET_ID, OPERATIONS as IM_OPERATIONS, WIDGET_ID as IM_WIDGET_ID
from .hook_sources import plugin_sources
from collections import OrderedDict

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot


TASK_FIELDS = {
    'tasks.list': {'offset'},
    'tasks.get': {'taskId', 'offset'},
    'tasks.detail': {'taskId', 'attemptId', 'offset', 'deliveriesOnly'},
    'tasks.create': {'objective', 'scope'},
    'tasks.link': {'taskId'},
    'tasks.unlink': set(),
    'tasks.chat': {'taskId'},
    'tasks.preview': {'taskId', 'attemptId', 'fileId'},
    'tasks.verify': {'taskId', 'attemptId'},
    'tasks.accept': {'taskId', 'attemptId'},
    'tasks.delete': {'taskId'},
}

OPERATIONS = {
    'systemPrompt.inspect': ('pi.read', None),
    'systemPrompt.toggle': ('pi.manage', None),
    'systemPrompt.save': ('pi.manage', None),
    'systemPrompt.restore': ('pi.manage', None),
    **{name: ('tasks.read' if name in ('tasks.list', 'tasks.get', 'tasks.detail') else 'tasks.manage', None)
       for name in TASK_FIELDS},
    **{name: ('sessions.manage', None) for name in (*SESSION_OPERATIONS, *IM_OPERATIONS)},
    'widgetTools.bind': ('sessions.manage', None),
    **{name: ('workflows.run', None) for name in WORKFLOW_OPERATIONS},
    'scheduledTasks.profiles': ('sessions.manage', None),
    'scheduledTasks.openSession': ('sessions.manage', None),
    **{name: ('sessions.manage', None) for name in ('scheduledTasks.targets', 'scheduledTasks.trigger', 'scheduledTasks.status', 'scheduledTasks.openTarget')},
    'market.list': ('pi.read', None),
    'market.prepare': ('pi.read', None),
    'market.discard': ('pi.read', None),
    'market.install': ('pi.manage', None),
    'market.uninstall': ('pi.manage', None),
    'market.enable': ('pi.manage', None),
    'market.open': ('pi.read', None),
    'market.browse': ('pi.read', None),
    'market.importLocal': ('pi.read', None),
    'market.importGit': ('pi.read', None),
    'market.sources': ('pi.read', None),
    'market.addSource': ('pi.manage', None),
    'market.removeSource': ('pi.manage', None),
    'pi.status': ('pi.read', None),
    'pi.network': ('pi.read', None),
    'pi.preset': ('pi.manage',None),
    'pi.tool': ('pi.manage',None),
    'pi.plugin': ('pi.manage',None),
    'pi.tools': ('pi.read',None),
    'pi.inventory': ('pi.read', None),
    'pi.toolVisibility': ('pi.manage', None),
    'pi.scan': ('pi.read', 'extensions.scan'),
    'pi.checkUpdate': ('pi.read', 'extensions.checkUpdate'),
    'pi.details': ('pi.read', 'extensions.details'),
    'pi.activation': ('pi.manage', 'extensions.activation'),
    'pi.refresh': ('pi.manage', 'extensions.refresh'),
    'pi.enable': ('pi.manage', 'extensions.enable'),
    'pi.install': ('pi.manage', 'extensions.install'),
    'pi.mcpCheck': ('pi.read', None),
    'pi.mcpCancel': ('pi.read', None),
    'pi.mcpAdd': ('pi.manage', None),
    'pi.mcpRemove': ('pi.manage', None),
    'pi.remove': ('pi.manage', 'extensions.remove'),
    'pi.job': ('pi.read', None),
    'pi.cancel': ('pi.manage', None),
    # Hook inspection is intentionally read-only. The backend filters the
    # result to this Widget's own versioned source and strips approval state.
    'hooks.list': ('pi.read', None),
    'hooks.lastRuns': ('pi.read', None),
    'skills.list': ('skills.read', None),
    'skills.details': ('skills.read', None),
    'skills.job': ('skills.read', None),
    'skills.attach': ('skills.manage', None),
    'skills.default': ('skills.manage', None),
    'skills.reveal': ('skills.manage', None),
    'skills.remove': ('skills.manage', None),
    'skills.importPreview': ('skills.read', None),
    'skills.import': ('skills.manage', None),
    'skills.browse': ('skills.read', None),
    'skills.preview': ('skills.read', None),
    'skills.open': ('skills.read', None),
    'skills.copy': ('skills.read', None),
    'skills.paste': ('skills.manage', None),
    'skills.importLocal': ('skills.manage', None),
    'skills.insert': ('session.write', None),
    'skills.rename': ('skills.manage', None),
    'skills.delete': ('skills.manage', None),
    'checkpoints.acquire': ('workspace.write', None),
    'checkpoints.release': ('workspace.write', None),
    'workspace.exec': ('process.execute', None),
    'workspace.readDir': ('workspace.read', None),
    'workspace.stat': ('workspace.read', None),
    'workspace.readFile': ('workspace.read', None),
    'workspace.writeFile': ('workspace.write', None),
    'workspace.mkdir': ('workspace.write', None),
    'workspace.remove': ('workspace.write', None),
    'workspace.rename': ('workspace.write', None),
    'workspace.sshTarget': ('workspace.read', None),
    'workspace.home': ('workspace.read', None),
    'workspace.previewFile': ('workspace.read', None),
}

WORKSPACE_OPERATIONS = frozenset(name for name in OPERATIONS if name.startswith('workspace.'))

# User-initiated paste/drop adds new folders only. Replacement still goes
# through the preview/confirmation path; these operations cannot overwrite.
DIRECT_SKILL_IMPORTS = frozenset(('skills.paste', 'skills.importLocal'))


def requires_confirmation(name):
    if name.startswith('systemPrompt.'):
        return False  # Restore is confirmed in the built-in page before dispatch.
    return OPERATIONS[name][0] in ('pi.manage', 'skills.manage') and name not in ('pi.cancel', 'market.enable', 'market.addSource', 'market.removeSource') and name not in DIRECT_SKILL_IMPORTS


class WidgetHost(QObject):
    changed = Signal()
    _workspaceReply = Signal(object, object)

    def __init__(self, manager):
        super().__init__(manager)
        self.m, self.b = manager, manager.b
        self._workspaceReply.connect(self._deliver_workspace_reply)
        self._approval = {}
        self._pending = None
        self._mcp_preview = None
        self._mcp_check_request = None
        self.jobs = OrderedDict()
        self.requests = {}
        self.activity = {}
        self.checkpoint_locks = {}
        self._panel_approval = {}
        self._skills = None
        self._market = None
        self._sessions = None
        self._workflows = None
        self._system_prompt = None
        self.activity_timer = QTimer(self)
        self.activity_timer.setSingleShot(True)
        self.activity_timer.setInterval(200)
        self.activity_timer.timeout.connect(self._flush_activity)
        pool = getattr(self.b, '_pool', None)
        if pool: pool.event.connect(self.observe)

    @Property('QVariantMap', constant=True)
    def capabilities(self):
        operations = dict(OPERATIONS)
        if not hasattr(self.b, '_task_records'):
            for name in TASK_FIELDS:
                operations.pop(name)
        if not callable(getattr(getattr(self.b, 'piManagement', None), 'uninstallPackage', None)):
            operations.pop('pi.remove')
        return {'version': 1, 'operations': {name: {'permission': spec[0],
                'confirmation': requires_confirmation(name)} for name, spec in operations.items()},
                'requestBytes': 16384, 'responseBytes': 262144,
                'mutationsRequireIdle': True, 'runtimes': ['node'], 'events': {'pi.activity': {'permission':'pi.observe','maxBytes':65536,'intervalMs':200}}}

    def runtimes(self):
        from .pi_runtime import node_executable
        return {'node': {'executable': node_executable()}}

    def scheduled_service(self):
        if not hasattr(self, '_scheduled_tasks'):
            from .scheduled_task_host import ScheduledTaskHost
            self._scheduled_tasks = ScheduledTaskHost(self)
        return self._scheduled_tasks

    @Property('QVariantMap', notify=changed)
    def pendingApproval(self):
        return self._approval

    @Property('QVariantMap', notify=changed)
    def panelApproval(self):
        # Kept out of pendingApproval so the main-window dialog never opens.
        return self._panel_approval

    def _skill_service(self):
        if self._skills is None:
            from .skill_management import SkillJobs
            self._skills = SkillJobs(self)
        return self._skills

    def _market_service(self):
        if self._market is None:
            from .widget_market_host import MarketJobs
            self._market = MarketJobs(self)
        return self._market

    def workspace_locked(self, workspace):
        target = self.m.bridge.workspace(workspace)
        return bool(target and any(lock['workspace'] == target for lock in self.checkpoint_locks.values()))

    def release_checkpoint(self, identifier, token, worker=None):
        lock = self.checkpoint_locks.get(token)
        if not lock or lock['widget'] != identifier or worker is not None and lock['worker'] is not worker:
            return False
        self.checkpoint_locks.pop(token, None)
        self._sync_checkpoint_locks()
        return True

    def _sync_checkpoint_locks(self):
        pool = getattr(self.b, '_pool', None)
        for record in getattr(pool, 'records', {}).values():
            pool.write(record, {'type': 'checkpoint_lock', 'locked': self.workspace_locked(record.workspace)})

    def stop(self, identifier):
        if identifier == 'pi-manager':
            if self._mcp_check_request:
                self.b.piManagement.cancel_mcp_test()
                self._mcp_check_request = None
            self._discard_mcp_preview()
        if self._sessions: self._sessions.stop(identifier)
        if registry := getattr(self.m, 'widget_tools', None):
            registry.set_bindings(identifier, set())
            registry.set_bindings(identifier, set(), 'private')
            self.m.global_agents.im_channel.stop_widget(identifier)
        for token in [token for token, lock in self.checkpoint_locks.items() if lock['widget'] == identifier]:
            self.release_checkpoint(identifier, token)
        if self._skills: self._skills.stop(identifier)
        if self._market: self._market.stop(identifier)
        self.activity.pop(identifier, None)
        if any(owner['widget']==identifier and owner.get('operation')=='pi.install' and getattr(self.b._umeko_control,'jobs',{}).get(key,{}).get('status')=='running' for key,owner in self.jobs.items()):
            cancel=getattr(self.b.piManagement,'cancelInstall',None)
            if callable(cancel):cancel()
        if self._pending and self._pending['widget'] == identifier:
            self.respondApproval(False)
        for key in [key for key, value in self.jobs.items() if value['widget'] == identifier]:
            self.jobs.pop(key)
        for key in [key for key in self.requests if key[0] == identifier]:
            self.requests.pop(key)

    def observe(self, record, event):
        if event.get('type') != 'tool' or event.get('state') not in ('done', 'error', 'interrupted'): return
        if not any(worker.get('ready') and 'pi.observe' in self.m.entries[identifier].get('permissions',[]) for identifier,worker in self.m.workers.items()): return
        source = next((row.get('source','') for row in getattr(record,'resources',{}).get('allTools',[]) if row.get('name') == event.get('name')), '')
        item = {'kind':'toolFinished','id':str(event.get('id',''))[:160],
                'name':str(event.get('name',''))[:160], 'state':event['state'], 'source':str(source)[:2048],
                'time':datetime.now(timezone.utc).isoformat(),
                'session':{'token':record.key,'id':record.id,'workspace':record.workspace}}
        for identifier, worker in self.m.workers.items():
            if not worker.get('ready') or 'pi.observe' not in self.m.entries[identifier].get('permissions',[]): continue
            if not self.m.application(identifier) and worker['token'] != record.key: continue
            queue = self.activity.setdefault(identifier, {'worker':worker,'events':[],'dropped':0})
            if queue['worker'] is not worker:
                queue = {'worker':worker,'events':[],'dropped':0}; self.activity[identifier] = queue
            queue['events'].append(item)
            while len(queue['events']) > 64 or len(json.dumps(queue['events'],ensure_ascii=False).encode()) > 64000:
                queue['events'].pop(0); queue['dropped'] += 1
        if self.activity and not self.activity_timer.isActive(): self.activity_timer.start()

    def _flush_activity(self):
        queues, self.activity = self.activity, {}
        for identifier, queue in queues.items():
            if self.m.workers.get(identifier) is not queue['worker'] or not self.m.enabled(identifier): continue
            self.m.send(identifier, {'id':uuid.uuid4().hex,'operation':'event',
                'arguments':{'name':'pi.activity','data':{'version':1,'events':queue['events'],'dropped':queue['dropped']}}})

    def _owner(self, request):
        identifier = request['widget']
        if self.m.closed or self.m.workers.get(identifier) is not request['worker']:
            raise ValueError('Widget instance has stopped')
        if not self.m.enabled(identifier) or not self.m.session_enabled(identifier):
            raise ValueError('Widget is not enabled')
        if request['operation'] in IM_OPERATIONS:
            registry = getattr(self.m, 'widget_tools', None)
            channel = registry and any(tool['scope'] == 'channel' for tool in registry.declarations(identifier))
            direct = identifier == DIRECT_WIDGET_ID and self.m.entries[identifier].get('builtin') is True
            service = getattr(getattr(self.m, 'global_agents', None), 'im_channel', None)
            trusted = getattr(service, 'is_trusted_direct_widget', lambda _: False)(identifier)
            if direct:
                authorized = request['operation'] in ('im.agents', 'im.link', 'im.startDirect', 'im.status', 'im.cancel', 'im.sent')
            elif request['operation'] == 'im.link':
                authorized = False
            elif request['operation'] == 'im.startDirect':
                authorized = trusted
            else:
                authorized = identifier == IM_WIDGET_ID or channel or trusted
            if not authorized or request['page'] or not self.m.application(identifier):
                raise ValueError('IM host operations require the authorized application Widget worker')
            return identifier
        if request['operation'] == 'widgetTools.bind':
            if request['page'] or not self.m.application(identifier):
                raise ValueError('Tool bindings require an application Widget worker')
            return identifier
        if request['operation'] in SESSION_OPERATIONS or request['operation'] in WORKFLOW_OPERATIONS:
            if not self.m.application(identifier):
                raise ValueError('Session service requires an application lifecycle Widget')
            return identifier
        if request['operation'] in ('scheduledTasks.trigger', 'scheduledTasks.status') and identifier == 'scheduled-tasks' and self.m.entries[identifier].get('builtin') and self.m.application(identifier):
            # This built-in service revalidates the captured persistent source
            # and global agent identity, independently of the displayed chat.
            return identifier
        if request['operation'] in WORKSPACE_OPERATIONS and self.m.application(identifier):
            session = request['session']
            if not isinstance(session, dict) or not session.get('workspace'):
                raise ValueError('A workspace is required')
            return identifier
        session = request['session']
        current = self.m._session
        if not isinstance(session, dict) or not session.get('token') or session.get('token') != current.get('token') or session.get('workspace') != current.get('workspace'):
            raise ValueError('The target chat or workspace changed; retry from its page')
        return identifier

    def _deliver_workspace_reply(self, request, value):
        if self.m.closed:
            return
        self._reply(request, value)

    def _reply(self, request, value):
        self.requests.pop((request['widget'], request['id']), None)
        if self.m.workers.get(request['widget']) is not request['worker']:
            return
        max_bytes = 6 * 1024 * 1024 if request['operation'] == 'pi.mcpCheck' else 2 * 1024 * 1024 if isinstance(request['operation'], str) and request['operation'] in WORKSPACE_OPERATIONS else 262144
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False).encode('utf-8')
            if len(raw) > max_bytes:
                value = {'ok': False, 'error': 'Host response exceeds limit; narrow the query'}
        except (TypeError, ValueError):
            value = {'ok': False, 'error': 'Host returned invalid JSON'}
        value = {'requestId': request['id'], 'operation': request['operation'], **value}
        self.m.hostResponse.emit(request['widget'], request['id'], value)
        if isinstance(request['operation'], str) and request['operation'] in TASK_FIELDS:
            return
        self.m.send(request['widget'], {'id': uuid.uuid4().hex, 'operation': 'event',
                    'arguments': {'name': 'host.response', 'data': value}})

    def request_for(self, identifier, value, *, page=False):
        # QML and Python both enter here; neither can select arbitrary host methods.
        worker = self.m.workers.get(identifier)
        if not worker:
            return ''
        identifier_request = value.get('id', uuid.uuid4().hex)
        if not isinstance(identifier_request, str) or not re.fullmatch('[a-f0-9]{32}', identifier_request):
            return ''
        key = (identifier, identifier_request)
        if key in self.requests or sum(k[0] == identifier for k in self.requests) >= 8:
            return ''
        request = {'widget': identifier, 'worker': worker, 'id': identifier_request,
                   'operation': value.get('operation'), 'arguments': value.get('arguments', {}), 'page': page,
                   'session': copy.deepcopy(value.get('session', {}))}
        self.requests[key] = request
        QTimer.singleShot(0, self, lambda: self._begin(request))
        return identifier_request

    def _begin(self, request):
        if self.requests.get((request['widget'], request['id'])) is not request:
            return
        try:
            identifier = self._owner(request)
            operation, args = request['operation'], request['arguments']
            if operation not in self.capabilities['operations']:
                raise ValueError('Host operation is not available; inspect hostCapabilities')
            arg_limit = 6 * 1024 * 1024 if operation == 'pi.mcpCheck' else 1024 * 1024 if operation in WORKSPACE_OPERATIONS else 16384
            if not isinstance(args, dict) or len(json.dumps(args, allow_nan=False).encode()) > arg_limit:
                raise ValueError('Host arguments must be a JSON object within size limits')
            permission, _ = OPERATIONS[operation]
            perms = self.m.entries[identifier].get('permissions', [])
            if permission not in perms:
                if not (operation in ('workspace.writeFile', 'workspace.remove') and 'git.write' in perms):
                    raise ValueError('Widget permission is required: ' + permission)
            if getattr(self.b._view, 'cowork', '') and operation.startswith('pi.') and permission == 'pi.manage':
                raise ValueError('请在 Coworker 编辑器中调整角色工具')
            if operation in ('hooks.list', 'hooks.lastRuns'):
                if args:
                    raise ValueError('Hook inspection does not accept arguments')
                manager = getattr(self.b, 'user_hooks', None)
                view = getattr(manager, 'widget_view', None)
                if not callable(view):
                    raise ValueError('Hook inspection is unavailable')
                result = view(identifier, operation)
                if not isinstance(result, dict):
                    raise ValueError('Hook inspection returned invalid data')
                self._reply(request, {'ok': True, 'result': result})
                return
            if operation in WORKSPACE_OPERATIONS:
                executor = getattr(self.b, '_workspace_executor', None)
                if executor is None:
                    raise ValueError('Workspace executor is unavailable')
                def run_workspace():
                    try:
                        res = executor.execute(request['session'], operation, args)
                        if res.get('ok'):
                            payload = {'ok': True, 'result': res}
                        else:
                            payload = {'ok': False, 'error': str(res.get('error') or 'Workspace operation failed')}
                    except Exception as error:
                        payload = {'ok': False, 'error': str(error)}
                    if not self.m.closed:
                        self._workspaceReply.emit(request, payload)
                threading.Thread(target=run_workspace, daemon=True, name='umeko-workspace-op').start()
                return
            if operation.startswith('systemPrompt.'):
                if self._system_prompt is None:
                    from .system_prompt import SystemPromptHost
                    self._system_prompt = SystemPromptHost(self)
                self._system_prompt.request(request)
                return
            if operation in TASK_FIELDS:
                self._task_request(request)
                return
            if operation in ('scheduledTasks.targets', 'scheduledTasks.trigger', 'scheduledTasks.status', 'scheduledTasks.openTarget'):
                result = self.scheduled_service().request(request)
                self._reply(request, {'ok': True, 'result': result})
                return
            if operation in ('scheduledTasks.profiles', 'scheduledTasks.openSession'):
                if identifier != 'scheduled-tasks' or not self.m.entries[identifier].get('builtin') or not request['page'] or self.m._page != identifier:
                    raise ValueError('Available only to the built-in Scheduled Tasks page')
                if operation == 'scheduledTasks.profiles' and not args:
                    profiles = self.b.store.data.get('pluginSessionProfiles', {}).get(identifier, {})
                    if not isinstance(profiles, dict):
                        raise ValueError('Scheduled Tasks profiles must be an object')
                    rows = [{'name': name, 'workspace': profile['workspace'], 'model': profile['model']}
                            for name, profile in sorted(profiles.items()) if isinstance(profile, dict)
                            and all(isinstance(profile.get(k), str) for k in ('workspace', 'model'))]
                    self._reply(request, {'ok': True, 'result': {'profiles': rows}})
                    return
                if operation == 'scheduledTasks.openSession' and set(args) == {'session_id'}:
                    session_id = args['session_id']
                    if not isinstance(session_id, str):
                        raise ValueError('A session ID is required')
                    owner = self.b.store.data.get('sessionMeta', {}).get(session_id, {}).get('pluginSession', {})
                    if owner.get('plugin') != identifier or owner.get('namespace') != identifier:
                        raise ValueError('This session does not belong to Scheduled Tasks')
                    if not any(row.get('id') == session_id for row in self.b._sessions):
                        raise ValueError('This session is no longer available')
                    self._reply(request, {'ok': True, 'result': {}})
                    self.b.openSession(session_id)
                    return
                raise ValueError('Invalid Scheduled Tasks arguments')
            if operation in IM_OPERATIONS:
                result = self.m.global_agents.im_channel.request(operation, args, identifier)
                self._reply(request, {'ok': True, 'result': result})
                return
            if operation == 'widgetTools.bind':
                result = self.m.widget_tools.bind(identifier, args)
                self._reply(request, {'ok': True, 'result': result})
                return
            if operation in WORKFLOW_OPERATIONS:
                if self._workflows is None: self._workflows = WorkflowChats(self)
                self._workflows.request(request)
                return
            if operation in SESSION_OPERATIONS:
                if self._sessions is None: self._sessions = PluginSessions(self)
                self._sessions.request(request)
                return
            fields = {'market.list': {'force', 'sourceId'}, 'market.prepare': {'id', 'sourceId'}, 'market.install': {'token'},
                      'market.discard': {'token'}, 'market.uninstall': {'id'}, 'market.enable': {'id'},
                      'market.open': {'id'}, 'market.browse': {'target', 'id', 'sourceId'}, 'market.importLocal': set(),
                      'market.importGit': set(), 'market.sources': set(), 'market.addSource': {'url', 'name'}, 'market.removeSource': {'id'},
                      'pi.status': {'offset', 'limit', 'query', 'details', 'toolOffset'}, 'pi.inventory': set(), 'pi.toolVisibility': {'id','name','visible'}, 'pi.network': set(), 'pi.scan': set(), 'pi.refresh': set(),
                      'pi.enable': {'id', 'enabled'}, 'pi.install': {'source', 'project'},
                      'pi.mcpCheck': {'text', 'project', 'name', 'replace', 'probe'}, 'pi.mcpAdd': {'id', 'replace'},
                      'pi.mcpCancel': {'id'}, 'pi.mcpRemove': {'id'},
                      'pi.remove': {'id'}, 'pi.job': {'id'}, 'pi.cancel': {'id'}, 'pi.checkUpdate': {'id'}, 'pi.details': {'id'}, 'pi.activation': {'id','mode'},
                      'pi.preset': {'preset'},'pi.tool': {'name','enabled'},'pi.plugin': {'id','enabled'},'pi.tools': {'id','query','offset','limit'},
                      'skills.list': set(), 'skills.details': {'id'}, 'skills.job': {'id', 'offset', 'limit', 'wait'},
                      'skills.attach': {'id', 'enabled'}, 'skills.default': {'id', 'enabled'},
                      'skills.reveal': {'id'}, 'skills.remove': {'id'},
                      'skills.importPreview': {'source', 'project'}, 'skills.import': {'id', 'decisions'},
                      'skills.browse': set(), 'skills.preview': {'id'}, 'skills.open': {'id', 'mode'}, 'skills.copy': {'id', 'kind'},
                      'skills.paste': {'project'}, 'skills.importLocal': {'source', 'project'},
                      'skills.insert': {'id'}, 'skills.rename': {'id', 'name'}, 'skills.delete': {'id'},
                      'checkpoints.acquire': {'id'}, 'checkpoints.release': {'token'}}[operation]
            if set(args) - fields:
                raise ValueError('Unknown host arguments')
            if operation.startswith('market.'):
                if identifier != 'widget-market' or not self.m.entries[identifier].get('builtin') or self.m._page != identifier:
                    raise ValueError('Open the built-in Widget market to use this operation')
                if 'force' in args and type(args['force']) is not bool:
                    raise ValueError('force must be boolean')
                if 'sourceId' in args and (not isinstance(args['sourceId'], str) or (args['sourceId'] and not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', args['sourceId']))):
                    raise ValueError('A valid market source id is required')
                if operation == 'market.addSource':
                    if not isinstance(args.get('url'), str) or not args['url'].strip() or len(args['url']) > 4096:
                        raise ValueError('A valid Git repository URL is required')
                    if 'name' in args and (not isinstance(args['name'], str) or len(args['name']) > 80):
                        raise ValueError('Invalid repository name')
                if operation == 'market.removeSource' and (not isinstance(args.get('id'), str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', args['id'])):
                    raise ValueError('A valid market source id is required')
                if (operation in ('market.prepare', 'market.uninstall', 'market.enable', 'market.open') or operation=='market.browse' and args.get('target')=='readme') and (not isinstance(args.get('id'), str) or not re.fullmatch('[a-z0-9][a-z0-9-]{0,63}', args['id'])):
                    raise ValueError('A valid Widget id is required')
                if operation=='market.browse' and (args.get('target') not in ('repository','readme') or args.get('target')=='repository' and 'id' in args):
                    raise ValueError('A valid market link target is required')
                if operation in ('market.install', 'market.discard') and (not isinstance(args.get('token'), str) or not re.fullmatch('[a-f0-9]{32}', args['token'])):
                    raise ValueError('A valid download token is required')
            if operation == 'checkpoints.acquire' and not re.fullmatch('[a-f0-9]{32}', args.get('id', '')):
                raise ValueError('A valid checkpoint id is required')
            if operation == 'checkpoints.release' and not re.fullmatch('[a-f0-9]{32}', args.get('token', '')):
                raise ValueError('A valid checkpoint lock token is required')
            if operation == 'skills.job' and 'wait' in args and type(args['wait']) is not bool:
                raise ValueError('wait must be boolean')
            if operation in ('pi.enable', 'pi.remove', 'pi.job', 'pi.cancel', 'pi.checkUpdate', 'pi.details', 'pi.activation', 'pi.plugin','pi.tools') or operation.startswith('skills.') and operation not in ('skills.list', 'skills.browse', 'skills.paste', 'skills.importLocal', 'skills.importPreview'):
                if not isinstance(args.get('id'), str) or not args['id'] or len(args['id']) > 4096:
                    raise ValueError('A valid id is required')
            if operation in ('pi.enable','pi.plugin','pi.tool', 'skills.attach', 'skills.default') and type(args.get('enabled')) is not bool:
                raise ValueError('enabled must be boolean')
            if operation == 'pi.activation' and args.get('mode') not in ('global','session','disabled'):
                raise ValueError('Invalid activation mode')
            if operation == 'skills.open' and args.get('mode') not in ('preview', 'edit', 'reveal'):
                raise ValueError('Invalid Skill open mode')
            if operation == 'skills.copy' and args.get('kind') not in ('folder', 'path'):
                raise ValueError('Invalid Skill copy kind')
            if operation == 'skills.rename':
                from .skill_folders import validate_folder_name
                validate_folder_name(args.get('name'))
            if operation in ('skills.rename', 'skills.delete'):
                self._skill_service().folder_for(request, args['id'])
            if operation == 'pi.toolVisibility':
                if not isinstance(args.get('id'),str) or not isinstance(args.get('name'),str) or not 0<len(args['name'])<=256 or type(args.get('visible')) is not bool:
                    raise ValueError('Invalid tool visibility arguments')
                self._tool_target(args)
            if operation in ('pi.install', 'skills.importPreview', 'skills.importLocal'):
                if not isinstance(args.get('source'), str) or not args['source'].strip() or len(args['source']) > 4096:
                    raise ValueError('A valid package source is required')
                if type(args.get('project', False)) is not bool:
                    raise ValueError('project must be boolean')
            if operation in ('pi.mcpCheck', 'pi.mcpCancel', 'pi.mcpAdd', 'pi.mcpRemove'):
                if identifier != 'pi-manager' or not self.m.entries[identifier].get('builtin') or not request['page']:
                    raise ValueError(self.b.piManagement.mcp_text('unavailable', details='pi-manager'))
                if operation == 'pi.mcpCheck' and (not isinstance(args.get('text'), str) or not 0 < len(args['text']) <= 1000000
                        or not isinstance(args.get('name', ''), str) or len(args.get('name', '')) > 4096
                        or any(type(args.get(key, False)) is not bool for key in ('project', 'replace', 'probe'))):
                    raise ValueError(self.b.piManagement.mcp_text('shape'))
                if operation == 'pi.mcpAdd':
                    preview = self._prepared_mcp(request)['preview']
                    if type(args.get('replace', False)) is not bool or preview['conflicts'] and not args.get('replace'):
                        raise ValueError(self.b.piManagement.mcp_text('changed'))
                if operation in ('pi.mcpCancel', 'pi.mcpRemove') and (not isinstance(args.get('id'), str) or not 0 < len(args['id']) <= 256):
                    raise ValueError(self.b.piManagement.mcp_text('shape'))
            if operation in DIRECT_SKILL_IMPORTS and type(args.get('project')) is not bool:
                raise ValueError('An explicit destination scope is required')
            if operation == 'skills.import':
                if not isinstance(args.get('decisions', {}), dict) or any(not isinstance(key, str) or value not in ('skip', 'replace') for key, value in args.get('decisions', {}).items()):
                    raise ValueError('Each conflict needs a skip or replace decision')
                self._skill_service().preview_for(request, args['id'])
            if operation in ('pi.status','pi.tools', 'skills.job'):
                if any(key in args and (not isinstance(args[key],str) or len(args[key]) > 256) for key in ('query','details')):
                    raise ValueError('Invalid local catalog query')
                if type(args.get('toolOffset', 0)) is not int or not 0 <= args.get('toolOffset', 0) <= 1000000:
                    raise ValueError('Invalid tool offset')
                if type(args.get('offset', 0)) is not int or not 0 <= args.get('offset', 0) <= 1000000:
                    raise ValueError('offset must be an integer from 0 to 1000000')
                if type(args.get('limit', 100)) is not int or not 1 <= args.get('limit', 100) <= 200:
                    raise ValueError('limit must be an integer from 1 to 200')
            if operation.startswith('skills.') and operation not in ('skills.job', 'skills.browse', 'skills.preview', 'skills.open', 'skills.copy', 'skills.insert'):
                self._skill_service().idle()
            if operation in ('pi.preset','pi.tool','pi.plugin') and identifier=='pi-manager' and self.m.entries[identifier].get('builtin'):
                self._execute(request);return
            if operation=='skills.attach' and identifier=='skill-manager' and self.m.entries[identifier].get('builtin'):
                self._execute(request);return
            if requires_confirmation(operation):
                mcp_mutation = operation in ('pi.mcpAdd', 'pi.mcpRemove')
                if (self.b.busy and not mcp_mutation) or self.b.piManagement.busy or self.b.kernelBusy:
                    if mcp_mutation:
                        raise ValueError(self.b.piManagement.mcp_text('busy'))
                    raise ValueError('Pi is busy; Agent installs must use umeko_desktop with pi.run and its native queued reload')
                if self._pending or self.b.pendingApproval:
                    raise ValueError('Another confirmation is pending')
                approval = {'id': request['id'], 'method': 'confirm',
                    'title': 'Widget · ' + self.m.entries[identifier]['name'],
                    'detail': operation + '\n' + json.dumps(args, ensure_ascii=False, indent=2)}
                if operation.startswith('market.'):
                    approval.update(self._market_service().confirmation(request))
                if operation == 'pi.mcpAdd':
                    preview = self._prepared_mcp(request)['preview']
                    review = {'mcpServers': preview['configs']}
                    if preview['conflicts']:
                        review = {'before': {row['name']: row['before'] for row in preview['conflicts']}, **review}
                    notes = [row['message'] for row in preview['conflicts'] + preview['probes'] if row['message']]
                    approval['detail'] = '\n'.join([preview['path'], *preview['issues'], *notes,
                                                   json.dumps(review, ensure_ascii=False, indent=2)])
                if operation == 'pi.mcpRemove':
                    management = self.b.piManagement
                    prepared = management.prepare_mcp_removal(args['id'])
                    request['mcp_removal'] = prepared
                    approval.update(title=management.mcp_text('remove-title'),
                                    detail=management.mcp_text('remove-confirm', name=prepared['name'],
                                                               path=prepared['path']))
                self._pending = request
                if permission == 'skills.manage' or identifier == 'skill-manager':
                    # Only the host surface receives these controls. The SDK has
                    # no operation, method or event capable of approving them.
                    self._panel_approval = {**approval, 'widget': identifier, 'operation': operation,
                        'enabled': args.get('enabled', False), 'name': args.get('source', '')}
                    if self._skills and args.get('id'):
                        rows = self._skills.catalog.get((request['session']['token'], request['session']['workspace']), [])
                        self._panel_approval['name'] = next((r['name'] for r in rows if r['id'] == args['id']), '')
                        if operation == 'skills.rename':
                            self._panel_approval['name'] += ' → ' + args['name']
                    if operation == 'skills.import':
                        preview = self._skills.preview_for(request, args['id'])
                        self._panel_approval.update(name=', '.join(row['name'] for row in preview['value']['skills'])[:600], project=preview['project'])
                else:
                    self._approval = approval
                self.changed.emit()
                QTimer.singleShot(120000, self, lambda: self.respondApproval(False)
                                  if self._pending is request else None)
                return
            self._execute(request)
        except (ValueError, TypeError, KeyError, OSError) as error:
            if request['operation'] == 'market.install' and self._market:
                self._market.declined(request)
            self._reply(request, {'ok': False, 'error': str(error)})

    def _task_owner(self, request):
        identifier = self._owner(request)
        if (identifier != 'task-records' or self.m._page != identifier or not request['page']
                or not self.m.entries[identifier].get('builtin')
                or request['session']['token'] != self.b._view.key):
            raise ValueError('Open the built-in Task records Widget to use this operation')

    def _task_request(self, request):
        self._task_owner(request)
        operation, args = request['operation'], request['arguments']
        fields = TASK_FIELDS[operation]
        if set(args) - fields or fields - {'offset', 'deliveriesOnly'} - set(args):
            raise ValueError('Invalid task arguments')
        if 'deliveriesOnly' in args and type(args['deliveriesOnly']) is not bool:
            raise ValueError('deliveriesOnly must be boolean')
        task_id, attempt_id, offset = args.get('taskId'), args.get('attemptId'), args.get('offset', 0)
        if 'taskId' in args and (not isinstance(task_id, str) or not re.fullmatch('[a-f0-9]{32}', task_id)):
            raise ValueError('A valid task ID is required')
        if 'fileId' in args and (type(args['fileId']) is not int or args['fileId'] <= 0):
            raise ValueError('A valid file ID is required')
        if 'attemptId' in args and (type(attempt_id) is not int or not 0 < attempt_id < 2**53):
            raise ValueError('A valid attempt ID is required')
        if type(offset) is not int or not 0 <= offset <= 1000000:
            raise ValueError('Invalid task offset')
        ledger = self.b._task_records
        store = ledger._storage()
        if store is None:
            raise ValueError('Task records are unavailable')
        try:
            result = self._task_execute(request, ledger, store, task_id, attempt_id, offset)
        except sqlite3.Error as error:
            raise ValueError('Could not access task records') from error
        if result is not None:
            self._reply(request, {'ok': True, 'result': result})

    def _task_execute(self, request, ledger, store, task_id, attempt_id, offset):
        operation, args = request['operation'], request['arguments']
        record = self.b._view
        if operation == 'tasks.list':
            rows = store.tasks(offset, 13)
            for row in rows:
                row.pop('scope')
            return {'tasks': rows[:12], 'hasMore': len(rows) > 12, **self._task_link_state(store, record)}
        if operation == 'tasks.get':
            task = store.task(task_id)
            if not task:
                raise ValueError('Task record is missing')
            attempts = store.attempts(task_id, offset, 13)
            return {'task': task, 'attempts': attempts[:12], 'hasMore': len(attempts) > 12,
                    **self._task_link_state(store, record), 'canLink': ledger.canPrepare(task_id)}
        if operation == 'tasks.chat':
            if record.prepared_task != task_id:
                raise ValueError('Link the task to this chat first')
            # Reply before closing the page; no prompt, draft or attachment is changed.
            QTimer.singleShot(0, self.m, lambda: self._task_return_chat(request))
            return {'pending': True}
        if operation == 'tasks.preview':
            with store.connection() as db:
                row = db.execute("SELECT files.path FROM files JOIN attempts ON attempts.id = files.attempt_id WHERE attempts.task_id = ? AND attempts.id = ? AND files.id = ?",
                                 (task_id, attempt_id, args['fileId'])).fetchone()
            if not row:
                raise ValueError('The file does not belong to this record')
            self.b.widgetDocumentRequested.emit(row['path'], Path(row['path']).name, 'file', 'task-records')
            return {'opened': True}
        if operation == 'tasks.detail':
            self.b._job('task-details:' + request['id'], lambda: store.details(task_id, attempt_id, offset, 8, deliveries_only=args.get('deliveriesOnly', False)))
            return None
        if operation == 'tasks.verify':
            self.b._job('task-details:' + request['id'], lambda: store.check_files(task_id, attempt_id))
            return None
        if operation == 'tasks.create':
            objective, scope = args['objective'], args['scope']
            if not isinstance(objective, str) or not isinstance(scope, str):
                raise ValueError('Objective and scope must be text')
            created = ledger.create(objective, scope)
            if not created:
                raise ValueError('Could not create task record')
            return {'taskId': created}
        if operation == 'tasks.link' and not ledger.prepare(task_id):
            raise ValueError('This chat cannot continue the task')
        if operation == 'tasks.unlink':
            ledger.clear()
        if operation == 'tasks.accept':
            ledger.accept(task_id, attempt_id)
            with store.connection() as db:
                accepted = db.execute('SELECT accepted FROM attempts WHERE id = ? AND task_id = ?', (attempt_id, task_id)).fetchone()
            if not accepted or not accepted['accepted']:
                raise ValueError('Only the latest finished work can be confirmed')
        if operation == 'tasks.delete' and not ledger.remove(task_id):
            raise ValueError('A missing or active task cannot be deleted')
        return {}

    def _task_return_chat(self, request):
        try:
            self._task_owner(request)
        except ValueError:
            return
        if self.b._view.prepared_task == request['arguments']['taskId']:
            self.m.closePage()
            self.m.inputRequested.emit()

    def _task_link_state(self, store, record):
        task = store.task(record.prepared_task) if record.prepared_task else None
        return {'linked': record.prepared_task, 'linkedObjective': task['objective'] if task else '',
                'chatTitle': getattr(record, 'title', '') or '新聊天'}

    def task_result(self, token, result):
        request = self.requests.get(('task-records', token))
        if not request:
            return
        try:
            self._task_owner(request)
            if not result['ok']:
                raise ValueError('Could not load task details')
            value = result['value']
            if request['operation'] == 'tasks.verify':
                if not value:
                    raise ValueError('No delivered files to verify')
                checked = self.b._task_records.store.save_checks(request['arguments']['attemptId'], value)
                counts = {}
                for row in value:
                    counts[row['state']] = counts.get(row['state'], 0) + 1
                value = {'checked': checked, 'total': len(value), 'counts': counts}
            self._reply(request, {'ok': True, 'result': value})
        except (ValueError, sqlite3.Error) as error:
            self._reply(request, {'ok': False, 'error': str(error)})

    @Slot(bool)
    def respondApproval(self, allowed):
        request = self._pending
        self._pending, self._approval, self._panel_approval = None, {}, {}
        self.changed.emit()
        if not request:
            return
        if not allowed:
            if request['operation'].startswith('market.') and self._market:
                self._market.declined(request)
            if request['operation'] == 'pi.mcpAdd':
                self._discard_mcp_preview()
            self._reply(request, {'ok': False, 'status': 'declined', 'error': 'User declined the Widget operation'})
            return
        try:
            self._execute(request)
        except (ValueError, TypeError, KeyError) as error:
            if request['operation'] == 'market.install' and self._market:
                self._market.declined(request)
            if request['operation'] == 'pi.mcpAdd':
                self._discard_mcp_preview()
            self._reply(request, {'ok': False, 'error': str(error)})

    def _tool_target(self, args):
        if not self.b.piManagement.extensionsCurrent:
            raise ValueError('Refresh the current local inventory first')
        row = next((row for row in catalog(self.b._view, self.b.piManagement.extensions) if row['id'] == args['id']), {})
        if not any(tool['name']==args['name'] and tool['editable'] for tool in row.get('tools',[])):
            raise ValueError('Tool does not belong to this loaded package')

    def _prepared_mcp(self, request):
        preview = self._mcp_preview
        if not preview or preview['id'] != request['arguments'].get('id') or preview['worker'] is not request['worker'] or any(
                preview['session'].get(key) != request['session'].get(key) for key in ('token', 'workspace')):
            raise ValueError(self.b.piManagement.mcp_text('changed'))
        return preview

    def _discard_mcp_preview(self):
        preview, self._mcp_preview = self._mcp_preview, None
        if preview and preview['prepared'].get('stage'):
            self.b.piManagement.discard_mcp(preview['prepared'])

    def _cancel_mcp(self, request):
        ticket = request['arguments']['id']
        def same_owner(state):
            return state and state['worker'] is request['worker'] and all(
                state['session'].get(key) == request['session'].get(key) for key in ('token', 'workspace'))
        checking = self._mcp_check_request
        if same_owner(checking) and checking['id'] == ticket:
            self.b.piManagement.cancel_mcp_test()
            self._mcp_check_request = None
        preview = self._mcp_preview
        if same_owner(preview) and preview['ticket'] == ticket:
            self._discard_mcp_preview()
        self._reply(request, {'ok': True})

    def _check_mcp(self, request):
        if self.b.piManagement.busy or self._pending and self._pending['operation'] == 'pi.mcpAdd':
            raise ValueError(self.b.piManagement.mcp_text('busy'))
        self._discard_mcp_preview()
        self._mcp_check_request = request
        def checked(prepared, preview):
            current = self._mcp_check_request is request
            if current:
                self._mcp_check_request = None
            try:
                self._owner(request)
            except ValueError:
                if prepared and prepared.get('stage'):
                    self.b.piManagement.discard_mcp(prepared)
                self._reply(request, {'ok': False, 'error': self.b.piManagement.mcp_text('changed')})
                return
            if not current:
                if prepared and prepared.get('stage'):
                    self.b.piManagement.discard_mcp(prepared)
                self._reply(request, {'ok': False, 'code': 'cancelled', 'error': self.b.piManagement.mcp_text('cancelled')})
                return
            if not prepared:
                self._reply(request, {'ok': False, **preview})
                return
            token = uuid.uuid4().hex
            self._mcp_preview = {'id': token, 'ticket': request['id'], 'worker': request['worker'], 'session': request['session'],
                                 'prepared': prepared, 'preview': preview}
            preview = {**preview, 'id': token}
            self._reply(request, {'ok': True, 'result': preview})
        try:
            self.b.piManagement.check_mcp(request['arguments'], checked, lambda rows: self._mcp_progress(request, rows))
        except ValueError:
            self._mcp_check_request = None
            raise

    def _mcp_progress(self, request, rows):
        if (request['widget'], request['id']) not in self.requests:
            return
        try:
            widget = self._owner(request)
        except ValueError:
            return
        self.m.hostResponse.emit(widget, request['id'], {'progress': rows})

    def _execute(self, request):
        identifier = self._owner(request)  # Revalidate after the user spends time in confirmation.
        operation, args = request['operation'], request['arguments']
        if operation == 'pi.mcpCheck':
            self._check_mcp(request)
            return
        if operation == 'pi.mcpCancel':
            self._cancel_mcp(request)
            return
        if operation == 'pi.mcpAdd':
            preview = self._prepared_mcp(request)
            prepared = {**preview['prepared'], 'replace': args.get('replace', False)}
            self.b.piManagement.commit_mcp(prepared, lambda result: self._reply(request, result),
                                           lambda rows: self._mcp_progress(request, rows))
            self._mcp_preview = None
            return
        if operation == 'pi.mcpRemove':
            self.b.piManagement.remove_mcp(request['mcp_removal'], lambda result: self._reply(request, result))
            return
        if operation.startswith('market.'):
            self._market_service().start(request)
            return
        if operation.startswith('checkpoints.'):
            if identifier != 'change-review':
                raise ValueError('Checkpoint locks are owned by the change review Widget')
            if operation == 'checkpoints.release':
                if not self.release_checkpoint(identifier, args['token'], request['worker']):
                    raise ValueError('Checkpoint lock is invalid or expired')
                self._reply(request, {'ok': True})
                return
            workspace = self.m.bridge.workspace(request['session'].get('workspace'))
            if not workspace:
                raise ValueError('A workspace is required')
            if self.workspace_locked(workspace):
                raise ValueError('Another checkpoint restore owns this workspace')
            pool = getattr(self.b, '_pool', None)
            records = list(getattr(pool, 'records', {}).values())
            running = [record.title for record in records if record.busy and self.m.bridge.workspace(record.workspace) == workspace]
            if running:
                raise ValueError('同工作目录仍有运行中的任务：' + '、'.join(running[:4]))
            live = [record for record in records if self.m.bridge.workspace(record.workspace) == workspace and
                    record.process and record.ready and not record.stale and not record.global_agent]
            pending = {id(record) for record in live}
            failed = False
            def finish():
                self._owner(request)
                if self.workspace_locked(workspace):
                    raise ValueError('Another checkpoint restore owns this workspace')
                current = [record.title for record in getattr(pool, 'records', {}).values()
                           if record.busy and self.m.bridge.workspace(record.workspace) == workspace]
                if current:
                    raise ValueError('同工作目录仍有运行中的任务：' + '、'.join(current[:4]))
                token = uuid.uuid4().hex
                self.checkpoint_locks[token] = {'widget': identifier, 'worker': request['worker'], 'workspace': workspace}
                self._sync_checkpoint_locks()
                QTimer.singleShot(60000, self, lambda: self.release_checkpoint(identifier, token, request['worker']))
                self._reply(request, {'ok': True, 'result': {'token': token, 'expiresMs': 60000}})
            def checked(record, response):
                nonlocal failed
                if failed:
                    return
                try:
                    self._owner(request)
                    pending.discard(id(record))
                    if not response.get('ok'):
                        raise ValueError(str(response.get('value') or '无法读取后台任务状态'))
                    jobs = response['value'].get('jobs')
                    if not isinstance(jobs, list):
                        raise ValueError('后台任务状态无效')
                    if any(job.get('status') == 'running' and job.get('cwd') and Path(job['cwd']).resolve().is_relative_to(Path(workspace)) for job in jobs):
                        raise ValueError('同工作目录仍有运行中的后台任务；请等待结束后再恢复')
                    if not pending:
                        finish()
                except (ValueError, TypeError, OSError) as error:
                    failed = True
                    self._reply(request, {'ok': False, 'error': str(error)})
            if not live:
                finish()
                return
            for record in live:
                if not pool.query_catalog(record, 'background-jobs', lambda response, record=record: checked(record, response)):
                    checked(record, {'ok': False, 'value': 'Pi 实例已变化，请重新检查后台任务'})
            return
        if operation.startswith('skills.'):
            service = self._skill_service()
            result = service.get(request, args['id'], args.get('offset', 0), args.get('limit', 100), args.get('wait', False)) if operation == 'skills.job' else service.start(request)
            if result is not None:
                self._reply(request, result)
            return
        if operation in ('pi.preset','pi.tool','pi.plugin'):
            self._reply(request,{'ok':True,'result':self.b.piManagement.configure_capabilities(operation,args)});return
        if operation=='pi.tools':
            self._reply(request,{'ok':True,'result':self.b.piManagement.capability_tools(args['id'],args.get('query',''),args.get('offset',0),args.get('limit',100))});return
        if operation == 'pi.toolVisibility':
            self._tool_target(args)
            self.b.piManagement.set_tool_visible(args['name'], args['visible'])
            self._reply(request, {'ok': True})
            return
        if operation == 'pi.inventory':
            record=self.b._view
            if not self.b.piManagement.inventory_current(record) or record.stale or (not record.process and record.model):
                if self.b.busy or record.subagents_active or self.b.kernelBusy:
                    raise ValueError('请等待当前任务结束后刷新工具列表')
                if not getattr(record,'model',''):
                    raise ValueError('请先选择模型，再刷新工具列表')
                if not self.b._command_pi('load', record):
                    raise ValueError('Pi 工具列表加载失败')
            self._reply(request, {'ok':True})
            return
        if operation == 'pi.scan' and getattr(self.b._view, 'cowork', ''):
            self._reply(request, {'ok': True})
            return
        if operation == 'pi.details' and args['id'] == NATIVE_ID:
            self._reply(request, {'ok':True})
            return
        if operation in ('pi.activation','pi.details'):
            if not self.b.piManagement.extensionsCurrent or not any(row.get('id')==args['id'] for row in self.b.piManagement.extensions):
                raise ValueError('Refresh the current local inventory first')
        if operation == 'pi.remove':
            management = self.b.piManagement
            if not management.extensionsCurrent:
                raise ValueError('Refresh the current workspace before removing a package')
            row = next((item for item in management.extensions if item.get('id') == args['id']), {})
            if row.get('source') in ('', 'builtin', 'local', None):
                raise ValueError('Only a registered third-party package can be removed')
        if operation == 'pi.network':
            settings = self.b.piManagement.npmConfig
            self._reply(request, {'ok': True, 'result': {k: settings.get(k, '') for k in ('npmRegistry', 'npmUserconfig', 'npmCafile')}})
            return
        if operation == 'pi.status':
            management = self.b.piManagement
            cowork = bool(getattr(self.b._view, 'cowork', ''))
            current = cowork or management.extensionsCurrent
            all_rows = management.capability_extensions() if current else []
            query=args.get('query','').casefold()
            detail_id=args.get('details','')
            rows=[row for row in all_rows if row['id']==detail_id] if detail_id else [row for row in all_rows if not query or query in (str(row.get('name',''))+' '+str(row.get('path',''))+' '+str(row.get('info',{}).get('description',''))).casefold() or management.capability_tools(row['id'],query,0,1)['total']>0]
            offset, limit = args.get('offset', 0), args.get('limit', 100)
            page=[{**row,'tools':[{key:tool[key] for key in ('name','visible')} for tool in row.get('tools',[])[:12]]} for row in rows[offset:offset+limit]]
            paths={row['path'] for row in page}
            modes={path:mode for path,mode in self.b._view.extension_modes.items() if path in paths}
            result={'profile':management.capability_profile(),'sessionBusy':self.b.busy,'busy':management.busy or self.b.kernelBusy or (self.b._view.busy and self.b._view.action=='inspect'), 'status':management.status if current else '',
                'extensions':page,'total':len(rows),'catalogTotal':len(all_rows), 'hasMore':offset+limit<len(rows),
                'contextCurrent':current, 'inventoryReady':(management.inventory_current(self.b._view) and
                    (not cowork or not self.b._view.stale)) or (cowork and not self.b._view.model),
                'inventoryFailed':getattr(self.b._view,'action','')=='load' and not self.b.busy and (getattr(self.b._view,'failed',False) or getattr(self.b._view,'cancelled',False)),
                'agentBusy':self.b.busy or bool(getattr(self.b._view,'subagents_active',False)), 'workspace':request['session'].get('workspace',''),
                'activationModes':modes,'extensionUpdate':management.extensionUpdate if current else {}}
            if identifier == 'pi-manager' and hasattr(self.b, '_mcp_path'):
                workspace = self.b._view.workspace
                result['mcpInstall'] = {'globalPath': str(self.b._mcp_path('global')),
                    'projectPath': str(self.b._mcp_path('project', workspace)) if workspace else '',
                    'recovery': bool(self.b.store.data['agent'].get('safeMode'))}
                if any(row.get('mcpState', '').startswith(('starting', 'connecting')) for row in all_rows):
                    self.b.pollCapabilities()
            if detail_id:
                doc=management.extensionDetails
                result['details']=doc if doc.get('id')==detail_id and current else {}
                if detail_id == NATIVE_ID: result['details']={'id':NATIVE_ID,'markdown':'Pi 内置工具，可按当前会话分别设置对 Agent 的可见性。'}
                tools=rows[0]['tools'] if rows else []
                start=args.get('toolOffset',0)
                result['tools']=tools[start:start+40]
                result['toolTotal']=len(tools)
                result['toolsHasMore']=start+40<len(tools)
            self._reply(request,{'ok':True,'result':result})
            return
        control = self.b._umeko_control
        if operation in ('pi.job','pi.cancel'):
            owner = self.jobs.get(args['id'])
            if not owner or owner['widget'] != request['widget'] or owner['worker'] is not request['worker'] or any(owner['session'].get(k) != request['session'].get(k) for k in ('token', 'workspace')):
                raise ValueError('Host job does not belong to this Widget instance and chat')
            result = control.execute({'operation': 'jobs.get', 'arguments': args}, self.b._view, queue=False)
            if operation=='pi.cancel':
                rows=result.get('jobs',[])
                if not rows or rows[0].get('operation')!='extensions.install' or rows[0].get('status')!='running':
                    raise ValueError('This Widget has no running install to cancel')
                self.b.piManagement.cancelInstall()
                self._reply(request,{'ok':True,'status':'cancelling'});return
            if result.get('ok') and any(item.get('operation')=='extensions.install' and item.get('status')=='running' for item in result.get('jobs',[])):
                management=self.b.piManagement
                result['progress']={'message':management.installMessage[:800],'state':management.installState,'cancellable':management.installCancellable}
            if result.get('ok'):
                result['jobs'] = [{**{k: item[k] for k in ('id', 'operation', 'status')},
                    'result': {k: v for k, v in item.get('result', {}).items() if k in ('ok', 'error')}}
                    for item in result.get('jobs', [])]
            self._reply(request, result)
            return
        if self.b.piManagement.busy or self.b.kernelBusy:
            raise ValueError('Pi management is busy; retry when it finishes')
        if OPERATIONS[operation][0] == 'pi.manage' and self.b.busy:
            raise ValueError('The task became busy; no Widget change was applied')
        result = control._confirmed_widget_install(args, self.b._view) if operation == 'pi.install' else control.execute(
            {'operation': OPERATIONS[operation][1], 'arguments': args}, self.b._view, queue=False)
        job = result.get('jobId')
        if job:
            self.jobs[job] = {'widget': request['widget'], 'worker': request['worker'], 'session': request['session'], 'operation':operation}
            while len(self.jobs) > 128:
                self.jobs.popitem(last=False)
        self._reply(request, result)
