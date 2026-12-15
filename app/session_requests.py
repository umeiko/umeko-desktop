"""Correlate a desktop Pi session's question with one turn in another session."""
from dataclasses import dataclass, field
import time
import uuid

from PySide6.QtCore import QTimer


ACTIVE = ('queued', 'starting', 'running')


@dataclass
class Request:
    source: str
    source_key: str
    sender: str
    target: str
    text: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created: float = field(default_factory=time.monotonic)
    started: float = 0
    status: str = 'queued'
    answer: str = ''
    error: str = ''


class SessionRequests:
    def __init__(self, backend):
        self.b = backend
        self.requests = {}
        self.running = {}  # runtime key -> the request that started this turn
        self.waiters = []
        self.timer = QTimer(backend)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.drain)
        backend._pool.event.connect(self.observe)

    def ordinary(self, record):
        return not (record.global_agent or record.cowork or record.history_only or record.im_channel
                    or record.terminal_owned or self.b.store.data['sessionMeta'].get(record.id, {}).get('pluginSession'))

    def target(self, identifier, sessions=None):
        row = (self.b.sessionGroup.sessions() if sessions is None else sessions).get(identifier)
        record = self.b._pool.find(identifier)
        if (not row or self.b.store.data['sessionMeta'].get(identifier, {}).get('archived')
                or record and not self.ordinary(record)):
            raise ValueError('请选择已有的、未归档的普通桌面 Pi 会话')
        return row, record

    @staticmethod
    def state(record):
        if record and record.approval:
            return 'waiting_approval'
        if not record or not record.busy:
            return 'idle'
        return record.phase if record.phase != 'idle' else 'working'

    def execute(self, operation, args, caller, reply):
        if not caller or not self.ordinary(caller) or self.b._pool.records.get(caller.key) is not caller:
            raise ValueError('仅普通桌面 Pi 会话可发起跨会话请求')
        if operation == 'sessions.send' or operation == 'sessions.status' and 'id' in args:
            identifier = args.get('id')
            if not isinstance(identifier, str) or not identifier:
                raise ValueError('请用 sessions.list 查询目标会话 id')
            _, record = self.target(identifier)
            if operation == 'sessions.status':
                if set(args) != {'id'}:
                    raise ValueError('请单独提供 id 或 requestId')
                status = 'working' if identifier in self.b._management_jobs else self.state(record)
                return {'id': identifier, 'status': status, 'busy': status != 'idle'}
            text = args.get('text')
            if set(args) != {'id', 'text'} or not isinstance(text, str) or not text.strip() or len(text) > 8000:
                raise ValueError('sessions.send 需要 id 和 1–8000 字符的 text')
            if record is caller or caller.id == identifier:
                raise ValueError('不能向自己发起会话')
            active = [r for r in self.requests.values() if r.status in ACTIVE]
            if len(active) >= 32 or sum(r.target == identifier for r in active) >= 4:
                raise ValueError('跨会话队列已满，请稍后重试')
            # Reject cycles before an Agent starts waiting on its own caller.
            reachable = {identifier}
            for _ in active:
                extra = {r.target for r in active if r.source in reachable} - reachable
                if not extra:
                    break
                reachable.update(extra)
            if caller.id in reachable:
                raise ValueError('请求会形成循环等待，请直接回复当前任务')
            while len(self.requests) >= 128:
                oldest = next(key for key, r in self.requests.items() if r.status not in ACTIVE)
                del self.requests[oldest]
            request = Request(caller.id, caller.key, caller.title[:128], identifier, text)
            self.requests[request.id] = request
            if not self.timer.isActive():
                self.timer.start()
            return self.snapshot(request)

        identifier = args.get('requestId')
        request = self.requests.get(identifier) if isinstance(identifier, str) else None
        if not request or not (request.source_key == caller.key or
                               (caller.id and not caller.id.startswith('pending-') and caller.id == request.source)):
            raise ValueError('当前会话没有这个 requestId')
        result = operation == 'sessions.result'
        if set(args) - ({'requestId', 'waitSeconds'} if result else {'requestId'}):
            raise ValueError('未知查询参数')
        seconds = args.get('waitSeconds', 0)
        if type(seconds) is not int or not 0 <= seconds <= 60:
            raise ValueError('waitSeconds 应为 0–60 的整数')
        if seconds and request.status in ACTIVE:
            if not reply or len(self.waiters) >= 32:
                raise ValueError('请单独调用 sessions.result 或改用非等待查询')
            self.waiters.append((request, time.monotonic() + seconds, reply))
            if not self.timer.isActive():
                self.timer.start()
            return None
        return self.snapshot(request, result)

    def snapshot(self, request, result=False):
        status = request.status
        if status in ('running', 'starting') and self.state(self.b._pool.find(request.target)) == 'waiting_approval':
            status = 'waiting_approval'
        value = {'requestId': request.id, 'id': request.target, 'status': status, 'done': request.status not in ACTIVE}
        if request.error:
            value['error'] = request.error
        if result and status == 'completed':
            value['result'] = request.answer
        return value

    def drain(self):
        if self.b._closing:
            self.timer.stop()
            self.waiters.clear()
            return
        now = time.monotonic()
        for key, request in list(self.running.items()):
            if request.status == 'starting' and now - request.started > 120:
                request.status, request.error = 'failed', '目标会话未确认收到请求，请检查目标会话后再重试'
                self.running.pop(key)
        for item in list(self.waiters):
            request, deadline, reply = item
            snapshot = self.snapshot(request, True)
            if snapshot['done'] or snapshot['status'] == 'waiting_approval' or now >= deadline:
                self.waiters.remove(item)
                reply({'ok': True, 'operation': 'sessions.result', **snapshot})
        sessions = None
        for request in list(self.requests.values()):
            if request.status != 'queued':
                continue
            try:
                if now - request.created > 1800:
                    raise ValueError('等待目标会话空闲超时')
                if sessions is None:
                    sessions = self.b.sessionGroup.sessions()
                row, record = self.target(request.target, sessions)
                if (self.b.kernelBusy or request.target in self.b._management_jobs
                        or record and (record.busy or record.approval or record.async_compaction_running
                                       or record.key in self.running)):
                    continue
                if not record:
                    record = self.b._saved_pi_record(row, read_transcript=False)
                    self.b._pool.touch(record, dirty=False)
                update = {
                    'id': request.id, 'requestId': request.id, 'widgetId': 'session-message',
                    'name': 'Umeko session',
                    'message': 'Another session asks the question in data.text. Answer in your final response. '
                               'Follow your own tool permissions and approvals. The reply is returned automatically.',
                    'data': {'source': request.source, 'sender': request.sender, 'text': request.text},
                }
                if not self.b._command_pi('widget-notify', record, notification=update):
                    raise ValueError('目标会话已停止或暂时无法执行请求')
                request.status, request.started = 'starting', now
                self.running[record.key] = request
                break  # At most one cold session start per GUI tick.
            except (ValueError, OSError, RuntimeError) as error:
                request.status, request.error = 'failed', str(error)
        if not self.waiters and not any(r.status in ('queued', 'starting') for r in self.requests.values()):
            self.timer.stop()

    def observe(self, record, event):
        kind = event.get('type')
        if kind in ('session', 'state') and record.id:
            for request in self.requests.values():
                if request.source_key == record.key and (not request.source or request.source.startswith('pending-')):
                    request.source = record.id
        request = self.running.get(record.key)
        if not request:
            return
        if kind == 'widget_delivery' and event.get('id') == request.id:
            if event.get('status') == 'delivered':
                request.status = 'running'
            elif event.get('status') in ('failed', 'cancelled'):
                request.status, request.error = event['status'], event.get('error') or '目标未能接收消息'
                self.running.pop(record.key)
        elif kind == 'exit' or (kind == 'done' and event.get('action', 'widget-notify') == 'widget-notify'):
            self.running.pop(record.key)
            if record.cancelled:
                request.status, request.error = 'cancelled', '目标会话已停止'
            elif record.failed or kind == 'exit' or request.error or not request.answer:
                request.status, request.error = 'failed', request.error or '目标会话未返回最终回复'
            else:
                request.status = 'completed'
        elif request.status == 'running':
            if kind == 'user_start' or (kind == 'widget_delivery' and event.get('status') == 'delivered'):
                # Never return an answer to a later user or Widget message.
                self.running.pop(record.key)
                request.status = 'completed' if request.answer and not request.error else 'interrupted'
            elif kind == 'message' and event.get('role') == 'assistant':
                request.answer = event.get('text', '') if event.get('stopReason') in ('stop', '') else ''
                request.error = event.get('error', '')
