"""Session-owned timers, delivered through the existing Widget and super_agent APIs."""
from collections import defaultdict, deque
from datetime import datetime
import json
from pathlib import Path
from queue import Empty, Queue
import sqlite3
from threading import Thread
from time import time
from zoneinfo import ZoneInfoNotFoundError

from PySide6.QtCore import QLockFile, QTimeZone
from umeko_plugin_sdk import Plugin, PluginError
from umeko_plugin_sdk.packages import validate_config
from .scheduled_tasks import Schedule, ScheduledTasks

POLL_SECONDS = 1
MAX_POLL_GAP_SECONDS = 10
DIRECT_ACTIONS = frozenset(('targets', 'list', 'create', 'enable', 'disable', 'delete', 'history'))
METHODS = json.loads((Path(__file__).resolve().parents[1] /
                      'manifest.json').read_text(encoding='utf-8'))['agent']['methods']


def next_label(due):
    return datetime.fromtimestamp(due).astimezone().strftime('%Y-%m-%d %H:%M:%S %Z') if due is not None else ''


def system_time_zone(session=None):
    zone = (session or {}).get('timerTimeZone') or ''
    if isinstance(zone, str) and zone.strip():
        return zone.strip()
    return bytes(QTimeZone.systemTimeZoneId()).decode() or 'UTC'


class ScheduledTasksPlugin(Plugin):
    def __init__(self, context):
        super().__init__(context)
        self.lock = QLockFile(str(context.state_dir / 'scheduler.lock'))
        self.lock.setStaleLockTime(0)
        if not self.lock.tryLock(0):
            raise PluginError('此配置的定时任务已在另一 Umeko 实例运行 / Scheduled Tasks is running in another instance')
        self.commands, self.waiting = Queue(), deque()
        self._published_sessions = set()
        self._published_session_details = {}
        self._next_paused_expiry = None
        self.store = ScheduledTasks(context.state_dir / 'schedules.sqlite3',
                                    on_schedule_change=lambda: self.commands.put(('badges', None)))
        self.active, self.pending = {}, {}
        self.started_at = self.last_scan = self.now()
        self.store.recover(self.started_at)
        self.global_targets = None
        self._targets(session=context.session)
        self.commands.put(('badges', None))
        self.thread = Thread(target=self._run, name='scheduled-tasks', daemon=True)
        self.thread.start()

    @staticmethod
    def now():return int(time())

    def _targets(self, *, session=None, targets=None):
        if targets is None:
            if session is None or 'timerGlobalTargets' not in session:return
            targets = session['timerGlobalTargets']
        current = {row['id']: row['name'] for row in targets}
        if self.global_targets is None or current.keys() != self.global_targets.keys():
            self.store.reconcile_global_targets(current)
        self.global_targets = current

    def handle(self, method, args):
        try:return self._handle(method, args)
        except (KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as error:
            raise PluginError(str(error)) from error

    def _handle(self, method, args):
        if method == 'manage':
            action = args.get('action')
            if not isinstance(action, str) or action not in DIRECT_ACTIONS:
                raise ValueError('Unknown scheduled task action')
            args = {key: value for key, value in args.items() if key != 'action'}
            validate_config(args, METHODS[action]['parameters'])
            method = action
        session = self.context.request_session or self.context.session
        owner, source = self.store.bind_session(session)
        self._targets(session=session)
        targets = session.get('timerTargets', [])
        global_targets = self.global_targets if self.global_targets is not None else {row['id']:row['name'] for row in targets if row['id'].startswith('agent:')}
        allowed = {row['id'] for row in targets}
        scope = session.get('timerOwnerTarget', '')
        scoped_tasks = [row for row in self.store.tasks(owner=owner) if not scope or row['target'] == scope]
        task_id = args.get('task_id')
        if scope and task_id and not any(row['id'] == task_id for row in scoped_tasks):
            raise ValueError('悬浮小助手只能管理自己的全局计时器 / Pet assistant can only manage its own global timers')
        if method == 'targets':return {'targets': targets}
        if method == 'list':
            tasks = scoped_tasks
            for task in tasks:
                due = task['next_at']
                task['next_label'] = next_label(due)
                task['global'] = task['target'].startswith('agent:')
                task['target_missing'] = task['global'] and task['target'] not in global_targets
                task['target_name'] = global_targets.get(task['target'], '无 / None') if task['global'] else next((row['name'] for row in targets if row['id'] == task['target']), '')
            return {'tasks': tasks, 'limit': 5, 'time_zone': system_time_zone(session)}
        task_id = args.get('task_id')
        if method == 'history':return {'runs': self.store.history(task_id, limit=20, owner=owner)}
        if method in ('create', 'save'):
            if set(args) - {'task_id', 'name', 'message', 'schedule', 'enabled', 'target'}:
                raise ValueError('Unknown timer fields')
            if method == 'create' and task_id is not None:raise ValueError('Create cannot overwrite a timer')
            name, message, target = args['name'], args['message'], args.get('target', scope or 'main')
            if not all(isinstance(value, str) for value in (name, message, target)):
                raise ValueError('Name, message and target must be text')
            if len(name) > 120 or len(message) > 8000 or len(json.dumps(message)) > 12000:
                raise ValueError('Name or message is too long')
            if args['schedule'].get('frequency') not in ('once', 'interval', 'daily', 'weekly', 'monthly'):
                raise ValueError('Only once, interval, daily, weekly and monthly timers can be created')
            now = self.now()
            tz = system_time_zone(session)
            schedule = Schedule.from_dict(args['schedule'], now=now, system_zone=tz)
            enabled = args.get('enabled', True)
            if type(enabled) is not bool:raise ValueError('Enabled must be true or false')
            previous = next((row for row in self.store.tasks(owner=owner) if row['id'] == task_id), None) if task_id else None
            shared = previous and previous['target'].startswith('agent:') and previous['target'] == target
            if target not in allowed and not (shared and (target in global_targets or not enabled)):
                raise ValueError('目标智能体不可用 / Target is unavailable')
            if scope and target != scope:
                raise ValueError('悬浮小助手只能为自己设置计时器 / Pet timer target must be itself')
            if shared:
                owner, source = previous['owner'], previous['source']
            identifier = self.store.save(task_id=task_id, name=name, message=message,
                schedule=schedule, enabled=enabled, now=now, owner=owner, source=source, target=target,
                model_oneshot=method == 'create' and schedule.frequency == 'once' and enabled)
            due = schedule.next_after(now) if enabled else None
            return {'task_id': identifier, 'next_at': due, 'next_label': next_label(due),
                    'time_zone': tz}
        if method in ('enable', 'disable', 'set_enabled'):
            enabled = args.get('enabled') if method == 'set_enabled' else method == 'enable'
            if type(enabled) is not bool:raise ValueError('Enabled must be true or false')
            if enabled:
                task = next((row for row in self.store.tasks(owner=owner) if row['id'] == task_id), None)
                if not task:raise ValueError('Timer does not belong to this conversation')
                if task['target'] not in allowed and not (task['target'].startswith('agent:') and task['target'] in global_targets):raise ValueError('Target is unavailable')
            self.store.set_enabled(task_id, enabled, self.now(), owner=owner)
            return {'task_id': task_id, 'enabled': enabled}
        if method == 'delete':
            self.store.delete(task_id, owner=owner)
            return {'task_id': task_id, 'deleted': True}
        if method == 'run':
            task = next((row for row in self.store.tasks(owner=owner) if row['id'] == task_id), None)
            if task and task['target'].startswith('agent:') and task['target'] not in global_targets:
                raise ValueError('目标已删除，请先重新绑定 / Target was deleted; select another Agent first')
            run = self.store.claim_manual(task_id, self.now(), owner=owner)
            self.commands.put(('start', run))
            return {'run_id': run['id']}
        raise ValueError('Unknown scheduled tasks operation')

    def on_event(self, name, data):
        if name == 'host.response':self.commands.put(('host', data))
        elif name == 'session.changed' and data.get('token'):
            self.store.bind_session(data)
            self._targets(session=data)
        elif name == 'scheduledTasks.targetsChanged':
            self._targets(targets=data['global_targets'])

    def _run(self):
        while not self.context.cancelled.is_set():
            try:
                self._poll()
                self._pump()
                kind, value = self.commands.get(timeout=POLL_SECONDS)
                if kind == 'start':self._enqueue(value)
                elif kind == 'host':self._host_response(value)
                elif kind == 'badges':self._publish_sessions()
            except Empty:pass
            except (OSError, sqlite3.Error, PluginError, ValueError) as error:
                if not self.context.cancelled.is_set():
                    print(f'Scheduled tasks: {error}', flush=True)
                    self.context.cancelled.wait(POLL_SECONDS)

    def _publish_sessions(self):
        # Serialize all changes here, including expiry while the Widget is closed.
        current = self.store.scheduled_sessions()
        for enabled, ids in ((False, self._published_sessions - current), (True, current - self._published_sessions)):
            changed = sorted(ids)
            for i in range(0, len(changed), 256):
                self.context.publish('scheduledTasks.sessions', {'enabled': enabled, 'ids': changed[i:i+256]})
        self._published_sessions = current
        details, self._next_paused_expiry = self.store.scheduled_session_details(
            self.now(), include_paused_expiry=True)
        updated = {sid: info for sid, info in details.items() if self._published_session_details.get(sid) != info}
        removed = sorted(set(self._published_session_details) - set(details))
        if updated or removed:
            updated_keys = sorted(updated)
            for i in range(0, max(len(updated_keys), 1), 128):
                chunk_keys = updated_keys[i:i+128]
                chunk_removed = removed if i == 0 else []
                if not chunk_keys and not chunk_removed:
                    break
                self.context.publish('scheduledTasks.sessionDetails', {
                    'updated': {sid: updated[sid] for sid in chunk_keys},
                    'removed': chunk_removed,
                })
        self._published_session_details = details

    def _enqueue(self, run):
        if len(self.active) + len(self.waiting) >= 32:
            self.store.finish(run['id'], 'failed', self.now(), detail='Timer delivery queue is full')
        else:self.waiting.append(run)

    def _poll(self):
        now = self.now()
        if now == self.last_scan:return
        previous = self.last_scan
        earliest = max(self.started_at, previous) if 0 < now - previous <= MAX_POLL_GAP_SECONDS else now
        for run in self.store.claim_due(now, eligible_since=earliest):self._enqueue(run)
        if self._next_paused_expiry is not None and now >= self._next_paused_expiry:
            self._publish_sessions()
        self.last_scan = now
        # The host returns delivery receipts, never fabricated model results.
        polling = {key for kind, keys in self.pending.values() if kind == 'status' for key in keys}
        groups = defaultdict(list)
        for key, source in self.active.items():
            if key not in polling:groups[json.dumps(source, sort_keys=True)].append(key)
        for source, ids in groups.items():
            if len(self.pending) >= 4:break
            request = self.context.request_host('scheduledTasks.status', {'run_ids': ids}, session=json.loads(source))
            self.pending[request] = ('status', ids)

    def _pump(self):
        while self.waiting and len(self.pending) < 4:
            run = self.waiting.popleft()
            snapshot = run['snapshot']
            try:
                request = self.context.request_host('scheduledTasks.trigger', {'run_id': run['id'],
                    'target': snapshot['target'], 'text': snapshot['message']}, session=snapshot['source'])
            except (PluginError, ValueError) as error:
                self.store.finish(run['id'], 'failed', self.now(), detail=str(error)[:1000])
                continue
            self.active[run['id']] = snapshot['source']
            self.pending[request] = ('trigger', [run['id']])

    def _host_response(self, data):
        request = self.pending.pop(data.get('requestId'), None)
        if not request:return
        kind, ids = request
        if not data.get('ok'):
            for key in ids:
                self.store.finish(key, 'failed', self.now(), detail=str(data.get('error', 'Host request failed'))[:1000])
                self.active.pop(key, None)
        elif kind == 'trigger':
            source = data.get('result', {}).get('source')
            if source:
                self.store.bind_session(source)
                self.active[ids[0]] = source
        else:
            for row in data.get('result', {}).get('runs', []):
                if row['id'] not in ids:continue
                if row.get('session_id'):self.store.set_session(row['id'], row['session_id'])
                if row['state'] in ('delivered', 'failed', 'cancelled'):
                    self.store.finish(row['id'], row['state'], self.now(), detail=row.get('detail', ''))
                    self.active.pop(row['id'], None)

    def close(self):
        super().close()
        self.commands.put(('stop', None))
        self.thread.join(timeout=2)
        if not self.thread.is_alive():self.lock.unlock()


def create_plugin(context):return ScheduledTasksPlugin(context)
