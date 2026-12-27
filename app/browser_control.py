"""Route approved Pi actions to the one visible, in-process Qt browser."""
import json
import re

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

_WRITES = {'click', 'fill', 'press', 'select'}
_ACTIONS = _WRITES | {'tabs', 'open', 'switch', 'back', 'forward', 'reload', 'snapshot', 'scroll'}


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
    scroll = result.get('scroll')
    return (isinstance(scroll, dict) and scroll.keys() <= {'x', 'y', 'width', 'height', 'viewportWidth', 'viewportHeight'}
            and all(type(v) in (int, float) and abs(v) < 1e12 for v in scroll.values()))


class BrowserControl(QObject):
    request = Signal(str, 'QVariantMap')
    cancelled = Signal(str)
    activeChanged = Signal()

    def __init__(self, backend):
        super().__init__(backend)
        self._backend = backend
        self._owner = None
        self._turn = ''
        self._pending = ''
        self._action = ''
        self._timer = QTimer(self, singleShot=True, interval=16000)
        self._timer.timeout.connect(self._timeout)
        backend.viewAboutToChange.connect(self.stop)
        backend.desktopSettingsChanged.connect(self.check_policy)

    @Property(bool, notify=activeChanged)
    def active(self):
        return self._owner is not None

    def available(self, record):
        b = self._backend
        return (b.webviewAvailable and b.desktopSettings.get('browserUseEnabled', True)
                and not b.windowsSandbox.state['enabled'] and not b.store.data['agent'].get('safeMode')
                and not (record.terminal_owned or record.global_agent or record.im_channel or record.cowork
                         or record.cowork_builder or record.external_pi or getattr(record, '_plugin_policy', None))
                and not b._remote_project_for_workspace(record.workspace))

    def _allowed(self, record, action):
        return (record is self._backend._view and record.phase == 'running' and not record.cancelled
                and self.available(record)
                and not (action in _WRITES and self._backend.desktopSettings.get('browserUseReadOnly')))

    def _respond(self, record, key, result):
        self._backend._write_pi({'type': 'browser_response', 'id': key, 'result': result}, record)

    def handle(self, record, event):
        key, params, turn = event.get('id'), event.get('params'), event.get('turn')
        if not isinstance(key, str) or not key or len(key) > 64:
            return
        action = params.get('action') if isinstance(params, dict) else None
        if (not isinstance(turn, str) or not turn or len(turn) > 64
                or turn == getattr(record, '_stopped_browser_turn', None)
                or not isinstance(action, str) or action not in _ACTIONS or not self._allowed(record, action)
                or self._pending or (self.active and (self._owner is not record or self._turn != turn))):
            self._respond(record, key, _error('Browser unavailable, busy or access revoked.'))
            return
        new = not self.active
        self._owner, self._pending, self._action, self._turn = record, key, action, turn
        self._timer.start()
        if new:
            self.activeChanged.emit()
        if self._pending == key:
            self.request.emit(key, params)

    @Slot(str, str)
    def reply(self, key, raw):
        if not self.active or not key or self._pending != key:
            return
        if not self._allowed(self._owner, self._action):
            self.stop()
            return
        self._timer.stop()
        self._pending = ''
        try:
            result = json.loads(raw) if len(raw) <= 262144 else None
            if not isinstance(result, dict) or type(result.get('ok')) is not bool:
                raise ValueError()
            if result['ok'] and self._action == 'snapshot' and not _validate_snapshot(result):
                raise ValueError()
        except (ValueError, RecursionError):
            result = _error('Invalid browser response.')
        self._respond(self._owner, key, result)

    def check_policy(self):
        if self.active and not self._allowed(self._owner, self._action):
            self.stop()

    def _timeout(self):
        if self._pending:
            self._respond(self._owner, self._pending, _error('Browser timed out. Inspect the tab before retrying.'))
            self.stop()

    @Slot()
    def stop(self):
        if self.active:
            # Another request may already be buffered on Pi's stdout.
            self._owner._stopped_browser_turn = self._turn
            self._backend._write_pi({'type': 'browser_revoke'}, self._owner)
            self.finish()

    def finish(self, record=None):
        if not self.active or (record is not None and record is not self._owner):
            return
        pending = self._pending
        self._timer.stop()
        self._owner, self._pending, self._action, self._turn = None, '', '', ''
        if pending:
            self.cancelled.emit(pending)
        self.activeChanged.emit()
