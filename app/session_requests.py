"""Correlate a desktop Pi question with a dedicated turn or an in-turn reply."""
from dataclasses import dataclass, field
import time
import uuid

from .pi_sessions import can_receive_during_turn, is_stopping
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
    recovery: bool = False
    inserted_key: str = ""
    accepted: bool = False
    model_update: tuple | None = None


class SessionRequests:
    def __init__(self, backend):
        self.b = backend
        self.requests = {}
        self.running = {}  # runtime key -> the request that started this turn
        self.waiters = []
        self.pending_limits = {}
        self.timer = QTimer(backend)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.drain)
        backend._pool.event.connect(self.observe)

    def ordinary(self, record):
        return not (record.global_agent or record.cowork or record.history_only or record.im_channel
                    or getattr(record, "terminal_owned", False) or self.b.store.data['sessionMeta'].get(record.id, {}).get('pluginSession'))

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
        if operation in ('sessions.send', 'sessions.recover') or operation == 'sessions.status' and 'id' in args:
            identifier = args.get('id')
            if not isinstance(identifier, str) or not identifier:
                raise ValueError('请用 sessions.list 查询目标会话 id')
            row, record = self.target(identifier)
            if operation == 'sessions.status':
                if set(args) != {'id'}:
                    raise ValueError('请单独提供 id 或 requestId')
                status = 'working' if identifier in self.b._management_jobs else self.state(record)
                return {'id': identifier, 'status': status, 'busy': status != 'idle'}
            recovery = operation == 'sessions.recover'
            text = args.get('text', '')
            if recovery:
                if caller.external_pi or caller.agent_task_read_only:
                    raise ValueError('当前会话无恢复权限')
                if set(args) - {'id', 'contextWindow', 'saveAutomaticLimit'}:
                    raise ValueError('sessions.recover 只接受 id、contextWindow 和 saveAutomaticLimit')
                window = args.get('contextWindow', 0)
                if type(window) is not int or (window != 0 and not 1024 <= window <= 16777216):
                    raise ValueError('contextWindow 应为 1024–16777216 之间的整数')
                save_limit = args.get('saveAutomaticLimit', False)
                if type(save_limit) is not bool or (save_limit and not window):
                    raise ValueError('saveAutomaticLimit 需要布尔值，启用时必须指定 contextWindow')
                if not record:
                    record = self.b._saved_pi_record(row, read_transcript=False)
                    self.b._pool.touch(record, dirty=False)
                if (not self.ordinary(record) or record.external_pi or record.agent_task_read_only
                        or record.busy or record.approval or record.async_compaction_running
                        or record.key in self.running or identifier in self.b._management_jobs
                        or any(r.target == identifier and r.status in ACTIVE for r in self.requests.values())):
                    raise ValueError('请选择空闲的普通桌面会话，等待当前任务结束后再恢复。')
            elif set(args) != {'id', 'text'} or not isinstance(text, str) or not text.strip() or len(text) > 8000:
                raise ValueError('sessions.send 需要 id 和 1–8000 字符的 text')
            if record is caller or caller.id == identifier:
                raise ValueError('不能向自己发起会话')
            # Bound retained history, not the number of messages awaiting delivery.
            if len(self.requests) >= 128:
                for key, old in list(self.requests.items()):
                    if old.status not in ACTIVE:
                        del self.requests[key]
                    if len(self.requests) < 128:
                        break
            request = Request(caller.id, caller.key, caller.title[:128], identifier, text, recovery=recovery)
            if recovery:
                if save_limit:
                    request.model_update = self._automatic_model(record, window)
                if not self.b._command_pi('compact', record, recovery={
                        'id': identifier, 'window': window}):
                    raise ValueError('无法启动会话恢复。')
                request.status, request.started = 'running', time.monotonic()
                self.running[record.key] = request
            self.requests[request.id] = request
            self.timer.start(0)
            return self.snapshot(request)

        identifier = args.get('requestId')
        request = self.requests.get(identifier) if isinstance(identifier, str) else None
        if operation == 'sessions.reply':
            # A turn that was already in progress belongs to its original
            # caller. Only an explicit, correlated reply goes to this sender.
            if (not request or request.inserted_key != caller.key or request.target != caller.id
                    or request.status != 'running'):
                raise ValueError('只能答复已送达当前会话且尚未回复的插入消息')
            answer = args.get('result')
            if set(args) != {'requestId', 'result'} or not isinstance(answer, str) or not answer.strip() or len(answer) > 8000:
                raise ValueError('sessions.reply 需要 requestId 和 1–8000 字符的 result')
            request.answer, request.status = answer, 'completed'
            return {'requestId': request.id, 'status': request.status}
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
            # A reverse send is valid even if the original request is still in
            # flight. Only actual blocking waits can deadlock the two callers.
            if self._would_wait_on_self(request):
                return {**self.snapshot(request, True),
                        'next': 'The other session is waiting for you. Finish your turn before checking again.'}
            self.waiters.append((request, time.monotonic() + seconds, reply))
            if not self.timer.isActive():
                self.timer.start()
            return None
        return self.snapshot(request, result)

    def _would_wait_on_self(self, request):
        now = time.monotonic()
        reachable = {request.target}
        for _ in self.waiters:
            extra = {r.target for r, deadline, _reply in self.waiters
                     if r.source in reachable and r.status in ACTIVE and deadline > now} - reachable
            if not extra:
                break
            reachable.update(extra)
        return request.source in reachable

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

    def _automatic_model(self, record, limit):
        for provider in self.b.store.data['providers']:
            if provider['id'] != record.provider:
                continue
            for model in provider['models']:
                if (model['alias'] == record.model
                        and model.get('contextWindowAuto', 'contextWindow' not in model)
                        and limit < model.get('contextWindow', 128000)):
                    return (provider['id'], record.model, provider.get('baseUrl'), dict(model), limit)
        return None

    def _save_limits(self):
        for key, (pid, alias, url, previous, limit) in list(self.pending_limits.items()):
            if self.b._models_busy(pid):
                continue
            self.pending_limits.pop(key)
            # Never overwrite edits made while the agent was running.
            model = next((m for p in self.b.store.data['providers'] if p['id'] == pid
                          and p.get('baseUrl') == url for m in p['models'] if m == previous), None)
            if model is None:
                continue
            from .model_context import record_limits
            record_limits(model, {"window": limit}, "observed")
            try:
                self.b.store.save()
            except (OSError, ValueError, RuntimeError):
                model.clear()
                model.update(previous)
                self.b.toast.emit('自动上限未保存，已保留当前会话的恢复记录。')
                continue
            for record in self.b._pool.records.values():
                if record.provider == pid and record.model == alias:
                    record.stale = True
            self.b.changed.emit()

    def drain(self):
        if self.timer.interval() == 0:
            self.timer.setInterval(250)
        if self.b._closing:
            self.timer.stop()
            self.waiters.clear()
            return
        if self.pending_limits:
            self._save_limits()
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
            if (request.inserted_key and request.status == 'starting'
                    and not request.accepted and now - request.started > 120):
                request.status, request.error = 'failed', '目标会话未确认收到请求，请检查目标会话后再重试'
            if request.status != 'queued':
                continue
            try:
                if now - request.created > 1800:
                    raise ValueError('等待目标会话空闲超时')
                if sessions is None:
                    sessions = self.b.sessionGroup.sessions()
                row, record = self.target(request.target, sessions)
                live = record is not None and can_receive_during_turn(record)
                if not live and (self.b.kernelBusy or request.target in self.b._management_jobs
                                 or record and (record.busy or is_stopping(record) or record.approval
                                                or record.async_compaction_running or record.key in self.running)):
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
                if live:
                    update['afterTools'] = True
                    update['message'] = (
                        'Another session asks the question in data.text during your current task. '
                        'Answer it separately via umeko_desktop operation sessions.reply with arguments '
                        f'{{"requestId":"{request.id}","result":"your answer"}}. Continue your original task. '
                        'Your final response stays with the original task.')
                    request.inserted_key = record.key
                    request.status, request.started = 'starting', now
                    self.b._pool.write(record, {'type': 'widget-notify', 'notification': update})
                    continue
                if not self.b._command_pi('widget-notify', record, notification=update):
                    raise ValueError('目标会话暂时无法启动，请检查模型与内核状态')
                request.status, request.started = 'starting', now
                self.running[record.key] = request
                break  # At most one cold session start per GUI tick.
            except (ValueError, OSError, RuntimeError) as error:
                request.status, request.error = 'failed', str(error)
        if not self.pending_limits and not self.waiters and not any(
                r.status in ('queued', 'starting') and not r.accepted for r in self.requests.values()):
            self.timer.stop()

    def observe(self, record, event):
        kind = event.get('type')
        if kind in ('session', 'state') and record.id:
            for request in self.requests.values():
                if request.source_key == record.key and (not request.source or request.source.startswith('pending-')):
                    request.source = record.id
        if kind in ('done', 'exit') and (record.cancelled or event.get('stopped')):
            # A stopped caller is no longer waiting, even if its peer is still working.
            self.waiters = [item for item in self.waiters if item[0].source_key != record.key]
        if kind == 'widget_delivery':
            inserted = self.requests.get(event.get('id'))
            if inserted and inserted.inserted_key == record.key:
                if inserted.status != 'starting':
                    return
                status = event.get('status')
                if status == 'queued':
                    inserted.accepted = True
                elif status == 'delivered':
                    inserted.status = 'running'
                elif status in ('failed', 'cancelled'):
                    inserted.status, inserted.error = status, event.get('error') or '目标未能接收消息'
                return
        elif kind in ('done', 'exit'):
            for inserted in self.requests.values():
                if inserted.inserted_key != record.key or inserted.status not in ACTIVE:
                    continue
                if record.cancelled or event.get('stopped'):
                    inserted.status, inserted.error = 'cancelled', '目标会话已停止'
                elif kind == 'exit' or record.failed:
                    inserted.status, inserted.error = 'failed', '目标会话执行失败'
                elif inserted.status == 'running' or inserted.accepted:
                    inserted.status, inserted.error = 'interrupted', '目标会话未单独答复此请求'
        request = self.running.get(record.key)
        if not request:
            return
        if request.recovery:
            if kind == 'compaction_event' and event.get('state') == 'success' and event.get('verified'):
                window = event.get('window')
                request.answer = f"原会话已恢复，已通过原模型验证。上下文预算 {window} tokens，未重发原任务。"
                if request.model_update and (not event.get('confirmedLimit') or window != request.model_update[-1]):
                    request.model_update = None
            elif kind == 'error' or (kind == 'compaction_event' and event.get('state') == 'failure'):
                # Pass back only a locally defined explanation, never raw server text.
                request.error = request.error or {
                    'empty': '原会话没有可恢复的历史。',
                    'changed': '原会话或模型已变化，请重新检查最新报错。',
                    'budget': '分段摘要仍然超限，请检查上限或选用更大窗口的模型。',
                    'verify': '原模型验证未通过，未写入恢复摘要。请检查模型连接、系统提示词和工具占用。',
                }.get(event.get('recoveryError'), '恢复失败，请查看原会话的压缩记录。')
            elif kind == 'exit' or kind == 'done' and event.get('action') == 'compact':
                self.running.pop(record.key)
                if record.cancelled:
                    request.status, request.error = 'cancelled', '已停止恢复。'
                elif kind == 'exit' or record.failed or request.error or not request.answer:
                    request.status, request.error = 'failed', request.error or '未确认原会话恢复成功。'
                else:
                    request.status = 'completed'
                    if request.model_update:
                        self.pending_limits[request.model_update[:2]] = request.model_update
                        request.answer += ' 该模型的自动上限将在空闲时更新。'
                        self.timer.start()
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
