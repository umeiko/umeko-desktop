"""Route approved Pi actions to the requesting session's embedded Qt browser."""
import json
import re
from urllib.parse import urlsplit

from PySide6.QtCore import QObject, Property, QTimer, QUrl, Signal, Slot

_WRITES = {'click', 'fill', 'press', 'select', 'type'}
_ACTIONS = _WRITES | {'tabs', 'open', 'switch', 'back', 'forward', 'reload', 'snapshot', 'scroll', 'resize', 'diagnostics', 'screenshot', 'text'}


def _error(message):
    return {'ok': False, 'error': message}


def _validate_snapshot(result):
    """The JS world is shared with the page. Reject oversized or forged structures."""
    elements = result.get('elements')
    if not isinstance(elements, list) or len(elements) > 100:
        return False
    for row in elements:
        if not isinstance(row, dict) or row.keys() - {'ref', 'name', 'role', 'context', 'href', 'checked', 'selected', 'options'}:
            return False
        if any(not isinstance(row.get(k), str) for k in ('ref', 'name', 'role')):
            return False
        if not re.fullmatch(r'b[0-9a-f]{16}_\d{1,3}', row['ref']):
            return False
        if 'context' in row and (not isinstance(row['context'], str) or len(row['context']) > 100):
            return False
        if 'href' in row and (not isinstance(row['href'], str) or not row['href'].startswith(('https://', 'http://'))):
            return False
        if any(type(row.get(k, False)) is not bool for k in ('checked', 'selected')):
            return False
        options = row.get('options', [])
        if not isinstance(options, list) or len(options) > 32:
            return False
        for option in options:
            if not isinstance(option, dict) or option.keys() - {'label', 'value', 'disabled', 'selected'}:
                return False
            if any(not isinstance(option.get(k), str) for k in ('label', 'value')):
                return False
            if any(type(option.get(k, False)) is not bool for k in ('disabled', 'selected')):
                return False
    return _valid_scroll(result.get('scroll'))


def _valid_scroll(scroll):
    return (isinstance(scroll, dict) and scroll.keys() <= {'x', 'y', 'width', 'height', 'viewportWidth', 'viewportHeight', 'maxX', 'maxY'}
            and all(type(v) in (int, float) and abs(v) < 1e12 for v in scroll.values()))


_DIAGNOSTIC_TYPES = {
    'console': {'debug', 'info', 'log', 'warn', 'error', 'assert'},
    'errors': {'exception', 'unhandledrejection', 'resourceerror'},
    'network': {'fetch', 'xhr', 'resource'},
}
_DIAGNOSTIC_TIMINGS = {'domContentLoadedMs', 'loadMs', 'firstPaintMs', 'firstContentfulPaintMs', 'resourceCount'}
_DIAGNOSTIC_FIELDS = {'seq', 'time', 'kind', 'type', 'message', 'url', 'method', 'status', 'durationMs',
                      'initiator', 'line', 'column'}


def _valid_diagnostic_request(params):
    mode = params.get('mode')
    if mode not in ('start', 'read', 'clear', 'stop'):
        return False
    if not isinstance(params.get('tabId'), str) or not re.fullmatch(r't[1-9][0-9]{0,18}', params['tabId']):
        return False
    keys = {'action', 'tabId', 'mode'}
    if mode == 'start':
        url = params.get('url')
        return params.keys() == keys | {'url'} and isinstance(url, str) and 0 < len(url) <= 8192
    if mode != 'read':
        return params.keys() == keys
    limit = params.get('limit', 20)
    return (params.keys() <= keys | {'kind', 'limit'} and type(limit) is int and 1 <= limit <= 50
            and params.get('kind', 'all') in ('all', *_DIAGNOSTIC_TYPES))


def _validate_diagnostics(result, params):
    """Only bounded, plain diagnostic records may cross the WebView boundary."""
    def integer(number):
        return type(number) is int and 0 <= number < 2 ** 53

    if (result.keys() - {'ok', 'tabId', 'active', 'entries', 'truncated', 'performance'}
            or result.get('tabId') != params['tabId'] or type(result.get('active')) is not bool
            or type(result.get('truncated')) is not bool):
        return False
    entries = result.get('entries')
    if not isinstance(entries, list) or len(entries) > params.get('limit', 20):
        return False
    if entries and (params['mode'] != 'read' or not result['active']):
        return False
    timing = result.get('performance', {})
    if not isinstance(timing, dict) or timing.keys() - _DIAGNOSTIC_TIMINGS or not all(map(integer, timing.values())):
        return False
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() - _DIAGNOSTIC_FIELDS:
            return False
        kind = entry.get('kind')
        if (not isinstance(kind, str) or not isinstance(entry.get('type'), str)
                or entry['type'] not in _DIAGNOSTIC_TYPES.get(kind, ())
                or params.get('kind', 'all') not in (kind, 'all')):
            return False
        if not integer(entry.get('time')) or not integer(entry.get('seq')):
            return False
        for key in ('status', 'durationMs', 'line', 'column'):
            if key in entry and not integer(entry[key]):
                return False
        if entry.get('status', 0) > 599:
            return False
        for key, limit in (('message', 500), ('url', 512), ('initiator', 32), ('method', 16)):
            text = entry.get(key, '')
            if not isinstance(text, str) or len(text) > limit:
                return False
        if 'method' in entry and not re.fullmatch('[A-Z]+', entry['method']):
            return False
        if 'url' in entry:
            url = urlsplit(entry['url'])
            if url.scheme not in ('http', 'https') or not url.hostname or url.username is not None or url.query or url.fragment:
                return False
    return True


class BrowserSessions(QObject):
    """One channel per desktop record. Pi request, turn and tab IDs are local to it."""
    hostRequested = Signal(QObject)
    released = Signal(str)

    def __init__(self, backend):
        super().__init__(backend)
        self._backend = backend
        self._channels = {}
        backend.viewChanged.connect(self.trim)
        backend.desktopSettingsChanged.connect(self.check_policy)

    def channel(self, record):
        key = record.key
        if key not in self._channels:
            self._channels[key] = BrowserControl(self, record)
        return self._channels[key]

    def has_open_browser(self, record):
        channel = self._channels.get(record.key)
        return channel is not None and channel.opened

    def handle(self, record, event):
        if self._backend._pool.records.get(record.key) is not record:
            return
        channel = self.channel(record)
        if event.get('type') == 'browser_granted':
            # Pi sends this after the desktop confirmation. The user may have
            # already switched chats by the time its acknowledgement arrives.
            if record.phase == 'running' and not record.cancelled and channel.available(record):
                channel.set_granted(record, True)
            return
        channel.handle(record, event)

    def finish(self, record=None):
        if record is None:
            for channel in tuple(self._channels.values()):
                channel.finish()
        elif channel := self._channels.get(record.key):
            channel.finish(record)
            self.trim()

    def check_policy(self):
        for channel in tuple(self._channels.values()):
            channel.check_policy()

    def release(self, key):
        channel = self._channels.pop(key, None)
        if channel is not None:
            channel.stop()
            self.released.emit(key)
            channel.deleteLater()

    def trim(self):
        # Keep recent pages even when the idle Pi process is recycled. Never
        # evict a running chat between two tool calls or during an approval.
        pool = self._backend._pool
        current = self._backend._view.key
        if current in self._channels:
            self._channels[current] = self._channels.pop(current)
        idle = [key for key, channel in self._channels.items()
                if not channel.active and not pool.protected(channel.record)]
        for key in idle[:max(0, len(idle) - pool.limit)]:
            if key != current:
                self.release(key)


class BrowserControl(QObject):
    request = Signal(str, 'QVariantMap')
    cancelled = Signal(str)
    tileReady = Signal(str, 'QVariantMap')
    activeChanged = Signal()
    _saved = Signal(str, object)

    def __init__(self, sessions, record):
        super().__init__(sessions)
        self._backend = sessions._backend
        self.record = record
        self.opened = False
        self._capture = None
        self._saved.connect(self._capture_done)
        self._owner = None
        self._turn = ''
        self._pending = ''
        self._params = {}
        self._timer = QTimer(self, singleShot=True, interval=16000)
        self._timer.timeout.connect(self._timeout)

    @Property(str, constant=True)
    def sessionKey(self):
        return self.record.key

    @Slot(bool)
    def setOpened(self, opened):
        self.opened = opened

    @Property(bool, notify=activeChanged)
    def active(self):
        return self._owner is not None

    @Slot(QUrl, result=str)
    def encodedUrl(self, url):
        # String(WebView.url) pretty-decodes %20. That form is for display
        # only and is not a valid input for the strict URL validator.
        return url.toString(QUrl.FullyEncoded)

    def available(self, record):
        b = self._backend
        return (b.webviewAvailable and b.desktopSettings.get('browserUseEnabled', True)
                and not b.windowsSandbox.state['enabled'] and not b.store.data['agent'].get('safeMode')
                and (not getattr(record, "terminal_owned", False) or (getattr(record, 'acp_session', False) and (record is b._view or record is self._owner)))
                and not (record.global_agent or record.im_channel or record.cowork
                         or record.cowork_builder or record.external_pi or getattr(record, '_plugin_policy', None))
                and not b._remote_project_for_workspace(record.workspace))

    def _allowed(self, record, params):
        write = params.get('action') in _WRITES or (params.get('action') == 'diagnostics' and params.get('mode') == 'start')
        b = self._backend
        if record is not self.record or b._pool.records.get(record.key) is not record:
            return False
        if record is not b._view:
            meta = b.store.data.get('sessionMeta', {}).get(record.id, {})
            if not record.id or meta.get('browserUseSession') != record.id:
                return False
        return (record.phase == 'running' and not record.cancelled
                and self.available(record)
                and not (write and self._backend.desktopSettings.get('browserUseReadOnly')))

    def _respond(self, record, key, result):
        self._backend._write_pi({'type': 'browser_response', 'id': key, 'result': result}, record)

    def handle(self, record, event):
        key, params, turn = event.get('id'), event.get('params'), event.get('turn')
        if not isinstance(key, str) or not key or len(key) > 64:
            return
        action = params.get('action') if isinstance(params, dict) else None
        if (not isinstance(turn, str) or not turn or len(turn) > 64
                or turn == getattr(record, '_stopped_browser_turn', None)
                or not isinstance(action, str) or action not in _ACTIONS or not self._allowed(record, params)
                or (action == 'diagnostics' and not _valid_diagnostic_request(params))
                or self._pending or (self.active and (self._owner is not record or self._turn != turn))):
            self._respond(record, key, _error('Browser unavailable, busy or access revoked.'))
            return
        new = not self.active
        self._owner, self._pending, self._turn = record, key, turn
        # Do not retain typed text, form values or page URLs.
        self._params = {k: params[k] for k in ('action', 'mode', 'kind', 'limit', 'tabId') if k in params}
        # Leave room for BrowserControl's bounded navigation/observation wait.
        self._timer.start(64000 if action in ('open', 'switch', 'snapshot', 'text', 'screenshot') else 16000)
        if new:
            self.parent().hostRequested.emit(self)
            self.activeChanged.emit()
        if self._pending == key:
            self.request.emit(key, params)

    @Slot(str, QObject, 'QVariantMap', result='QVariantMap')
    def viewportInput(self, key, view, params):
        if (not key or key != self._pending or self._params.get('action') not in ('click', 'type', 'press')
                or params.get('action') != self._params['action'] or 'ref' in params
                or params.get('tabId') != self._params.get('tabId') or not self._allowed(self._owner, self._params)):
            return _error('Browser input unavailable.')
        from .browser_input import send_input
        try:
            return dict(ok=True, point=send_input(view, params))
        except ValueError as error:
            return _error(str(error))
        except (OSError, RuntimeError, TypeError):
            return _error('Browser input unavailable.')

    @Slot(str, QObject, 'QVariantMap')
    def captureTile(self, key, view, spec):
        if (not self.active or not key or key != self._pending or self._params.get('action') != 'screenshot'
                or not self._allowed(self._owner, self._params)):
            self.tileReady.emit(key, _error('Browser capture cancelled.'))
            return

        def ready(capture, image):
            if capture is not self._capture or key != self._pending:
                return
            if not self._allowed(self._owner, self._params):
                self.stop()
                return
            try:
                if (not view.isVisible() or view.property('loading') or view.property('documentEpoch') != epoch
                        or view.size() != size):
                    raise ValueError('Page changed during capture.')
                if image.isNull():
                    raise ValueError('Empty browser capture.')
                more = capture.append(image, spec)
                if not more:
                    capture.save(self._backend.store.directory, lambda result: self._saved_result(key, result))
                self.tileReady.emit(key, dict(ok=True, saving=not more, **more))
            except (ValueError, OSError, RuntimeError, TypeError) as exc:
                self.tileReady.emit(key, _error(str(exc)[:200]))

        try:
            from .browser_capture import PageCapture
            if self._capture is None:
                self._capture = PageCapture()
            epoch, size = view.property('documentEpoch'), view.size()
            self._capture.grab(view, ready)
        except (ValueError, OSError, RuntimeError, TypeError, AttributeError) as exc:
            self.tileReady.emit(key, _error(str(exc)[:200]))

    def _saved_result(self, key, result):
        # An idle host can be evicted while the encoder is finishing.
        try:
            self._saved.emit(key, result)
        except RuntimeError:
            if result.get('ok'):
                from pathlib import Path
                Path(result['path']).unlink(missing_ok=True)

    @Slot(str, object)
    def _capture_done(self, key, result):
        if key == self._pending and self.active and self._allowed(self._owner, self._params):
            self._timer.stop()
            self._pending = ''
            self._capture = None
            result['tabId'] = self._params['tabId']
            self._params = {}
            self._respond(self._owner, key, result)
        elif result.get('ok'):
            from pathlib import Path
            Path(result['path']).unlink(missing_ok=True)

    @Slot(str, str)
    def reply(self, key, raw):
        if not self.active or not key or self._pending != key:
            return
        if not self._allowed(self._owner, self._params):
            self.stop()
            return
        self._timer.stop()
        self._capture = None
        self._pending = ''
        try:
            result = json.loads(raw) if len(raw) <= 262144 else None
            if not isinstance(result, dict) or type(result.get('ok')) is not bool:
                raise ValueError()
            if result['ok'] and self._params.get('action') in ('text', 'snapshot'):
                # WebView2 sometimes assumes GBK for an unlabelled JSON document. Only
                # undo a lossless misdecode; never guess or repair damaged characters.
                if (isinstance(result.get('contentType'), str) and isinstance(result.get('charset'), str)
                        and result['contentType'].split(';')[0].endswith(('json', 'text/plain'))
                        and result.get('charset', '').lower() in ('gbk', 'gb2312', 'gb18030', 'windows-1252')
                        and isinstance(result.get('text'), str)):
                    try:
                        result['text'] = result['text'].encode(result['charset']).decode('utf-8', 'strict')
                    except UnicodeError:
                        pass
            if result['ok'] and self._params.get('action') == 'screenshot':
                raise ValueError()  # Only native capture can supply a saved path.
            if result['ok'] and self._params.get('action') == 'snapshot' and not _validate_snapshot(result):
                raise ValueError()
            if result['ok'] and self._params.get('action') in ('scroll', 'resize') and not _valid_scroll(result.get('scroll')):
                raise ValueError()
            if result['ok'] and self._params.get('action') == 'diagnostics' and not _validate_diagnostics(result, self._params):
                raise ValueError()
        except (ValueError, RecursionError):
            result = _error('Invalid browser response.')
        self._params = {}
        self._respond(self._owner, key, result)

    def check_policy(self):
        if self.active and not self._allowed(self._owner, self._params):
            self.stop()

    def _timeout(self):
        if self._pending:
            self._respond(self._owner, self._pending, _error('Browser timed out. Inspect the tab before retrying.'))
            self.stop()

    def set_granted(self, record, granted):
        if not record.id:
            return
        store = self._backend.store
        meta = store.data['sessionMeta'].setdefault(record.id, {})
        if granted:
            meta['browserUseSession'] = record.id
        elif not meta.pop('browserUseSession', None):
            return
        try:
            store.save()
        except OSError as error:
            self._backend.toast.emit(str(error))

    @Slot()
    def revoke(self):
        if self.active:
            self.set_granted(self._owner, False)
            self.stop(keep_session=False)

    @Slot()
    def stop(self, *, keep_session=True):
        if self.active:
            # Another request may already be buffered on Pi's stdout.
            self._owner._stopped_browser_turn = self._turn
            self._backend._write_pi({'type': 'browser_revoke', 'keepSession': keep_session}, self._owner)
            self.finish()

    def finish(self, record=None):
        if not self.active or (record is not None and record is not self._owner):
            return
        self._capture = None
        pending = self._pending
        self._timer.stop()
        self._owner, self._pending, self._params, self._turn = None, '', {}, ''
        if pending:
            self.cancelled.emit(pending)
        self.activeChanged.emit()
