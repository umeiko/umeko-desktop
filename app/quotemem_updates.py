"""Check the official QuoteMem release separately from the desktop catalog."""
from PySide6.QtCore import QTimer

from .bundled_providers import _version
from .local_capability_updates import available
from .quotemem_service import SERVICE
from .update_proxy import system_proxy


HOUR = 60 * 60 * 1000
CHECK_FAILED = '无法检查 QuoteMem 官方发布，请稍后重试'


class QuoteMemUpdates:
    def __init__(self, manager):
        self.manager = manager
        self.latest = self.error = ''
        self.timer = QTimer(manager, singleShot=True)
        self.timer.timeout.connect(self._tick)
        self.cleanup_timer = QTimer(manager, singleShot=True)
        self.cleanup_timer.timeout.connect(self._cleanup)
        self.ready = None
        self.deferred = False
        self.retried = False
        manager.assetsChanged.connect(self.schedule)

    @property
    def enabled(self):
        return SERVICE not in self.manager._disabled_startup

    @property
    def installed(self):
        row = self.manager._rows.get(SERVICE, {})
        if row.get('state') == 'installed':
            return row['version']
        return max(row.get('previousPaths', {}), key=_version, default='')

    def plan(self):
        row = self.manager._rows.get(SERVICE)
        return available({SERVICE: row}, [], self.manager._online).get('quotemem', {}) if row else {}

    def state(self):
        manager = self.manager
        row = manager._rows.get(SERVICE, {})
        plan = self.plan().get(SERVICE, {})
        current = self.installed
        version = plan.get('version', '')
        return dict(enabled=self.enabled, installed=current, version=current or row.get('version', ''),
                    latest=self.latest, available=version, error=self.error, cleanupDeferred=self.deferred,
                    manual=bool(version and _version(current)[:2] != _version(version)[:2]),
                    checking=manager.activeOperation in ('checkUpdates', 'checkQuoteMem'),
                    updating=manager.activeOperation == 'update' and manager.activeAsset in (SERVICE, 'quotemem'))

    def schedule(self):
        if not (self.manager._startup_enabled and self.enabled and self.installed):
            self.timer.stop()
        elif not self.timer.isActive():
            self.timer.start(12_000)

    def _tick(self):
        manager = self.manager
        if manager.b._closing or not (manager._startup_enabled and self.enabled and self.installed):
            return
        if manager.busy or manager._migration.get('state') == 'waiting':
            self.timer.start(30_000)
            return
        self.check(automatic=True)

    def fetch(self, root):
        proxy = system_proxy('https://api.github.com/')
        return self.manager._request(root, 'check-quotemem', systemProxy=proxy, timeout=32)

    def check(self, automatic=False):
        manager = self.manager
        if manager.busy or manager.b._closing:
            return
        self.error = ''
        manager._start('', lambda root: {'quoteRelease': self.fetch(root)},
                       operation='checkQuoteMem', automatic=automatic)

    def receive(self, release):
        self.latest = release['latest']
        self.error = ''
        self.manager._online.pop(SERVICE, None)
        if pin := release['updates'].get(SERVICE):
            self.manager._online[SERVICE] = pin

    def finished(self, operation, active, automatic, error):
        if operation == 'checkQuoteMem':
            if error:
                self.error = CHECK_FAILED
            if automatic and self.enabled and self.installed:
                self.timer.start(HOUR if error else 24 * HOUR)
                if not error:
                    # The next job must run after the check's completion signal and
                    # after user-queued work, especially removal and migration.
                    QTimer.singleShot(0, self._install)
        elif operation == 'update' and active in (SERVICE, 'quotemem'):
            self.error = error
            if automatic and error and self.enabled:
                self.timer.start(HOUR)

    def _install(self):
        manager = self.manager
        if manager.b._closing or not (manager._startup_enabled and self.enabled and self.installed):
            return
        if manager.busy or manager._migration.get('state') == 'waiting':
            self.timer.start(30_000)
            return
        state = self.state()
        # A new minor series may require manual migration of the memory store.
        if state['available'] and not state['manual'] and state['available'] == self.latest:
            try:
                manager.enqueue('update', SERVICE, automatic=True)
            except (OSError, ValueError, RuntimeError) as exc:
                self.error = str(exc)
                self.timer.start(HOUR)
                manager.changed.emit()

    def service_ready(self, paths, stop):
        # Only the readiness event from the actual service can authorize cleanup.
        # An old process may finish starting after an upgrade was downloaded.
        row = self.manager._rows.get(SERVICE, {})
        if row.get('state') != 'installed' or row.get('paths') != paths:
            return
        self.ready = (self.manager._root, row['version'], paths['engine'], stop)
        self.retried = False
        self.cleanup_timer.start(1000)

    def _cleanup(self):
        manager = self.manager
        root, version, engine, stop = self.ready
        if (manager.b._closing or stop.is_set() or root != manager._root or version != self.installed
                or manager.paths(SERVICE).get('engine') != engine):
            return
        pool = manager.b._pool
        if (manager.busy or manager._migration.get('state') == 'waiting'
                or any(pool.protected(record) for record in pool.records.values())):
            self.cleanup_timer.start(5000)
            return

        def cleanup(folder):
            with manager._lock:
                if stop.is_set():
                    return {'snapshot': None}
                result = manager._request(folder, 'cleanup-quotemem', installedVersion=version, path=engine)
                if not result.get('removedVersions'):
                    result['snapshot'] = None
                return result

        manager._start('', cleanup, operation='cleanupQuoteMem', automatic=True)

    def cleanup_finished(self, value, error):
        self.deferred = bool(error or value.get('deferredVersions'))
        if self.deferred and not self.retried:
            self.retried = True
            self.cleanup_timer.start(60_000)
