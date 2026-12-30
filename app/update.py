"""Detached installer host; all file replacement runs in the shared Node engine."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import signal
import subprocess
import stat
import sys
import tempfile
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, Property, QProcess, QProcessEnvironment, QStandardPaths, QThread, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from .filesystem_paths import filesystem_path, ordinary_path
from .pi_runtime import node_executable
from .plugin_file_actions import reveal_file
from .startup_scheduler import DEFAULT_PHASE3_DELAY_MS, env_delay_ms, record_startup_phase
from .windows_job import (DedicatedJob, detach_subprocess, IDLE_PRIORITY_CLASS, manage_low_priority_qprocess,
                          manage_qprocess, set_process_priority)


_popen_type = subprocess.Popen


def _managed_processes(controller):
    """Snapshot only owned process objects, never arbitrary children of the desktop."""
    from .windows_job import managed_children

    def values(owner, name):
        mapping = getattr(owner, name, None)
        return list(mapping.values()) if isinstance(mapping, dict) else []

    def items(owner, name):
        collection = getattr(owner, name, None)
        return list(collection) if isinstance(collection, (set, list, tuple, dict)) else []

    pool = getattr(controller, '_pool', None)
    desktop = getattr(controller, '_desktop_plugins', None)
    transcript = getattr(sys.modules.get(__package__ + '.transcript_worker'), '_SHARED_WORKER', None)
    children = managed_children() + items(pool, 'retiring') + items(desktop, '_retiring_workers')
    children += items(QGuiApplication.instance(), '_update_cleanup_workers') + items(transcript, '_recycling')
    children.append(getattr(pool, '_command_host', None))
    children.extend(w.get('process') for w in values(desktop, 'workers') if isinstance(w, dict))
    owners = values(pool, 'records') + values(getattr(controller, '_provider_plugins', None), 'clients')
    owners.extend([transcript, getattr(pool, '_standby', None), getattr(controller, '_local_capabilities', None),
                   getattr(controller, '_side_chat', None), getattr(controller, '_subagents', None)])
    for owner in owners:
        for key in ('process', '_process', 'retiring_process'):
            try:
                children.append(getattr(owner, key, None))
            except (RuntimeError, OSError):
                continue

    def pid_of(child):
        if isinstance(child, _popen_type):
            return child.pid if child.poll() is None else None
        method = getattr(child, 'processId', None)
        return method() if callable(method) else None

    api = None
    if sys.platform == 'win32':
        from .update_windows import WindowsAPI
        api = WindowsAPI()
    candidates = {}
    for child in children:
        try:
            pid = pid_of(child)
            if type(pid) is int and pid > 1 and pid != os.getpid():
                candidates.setdefault(pid, child)
        except (OSError, RuntimeError, TypeError):
            continue

    records = {}
    if candidates and not api and not sys.platform.startswith('linux'):
        try:
            output = subprocess.check_output(
                ['/bin/ps', '-ww', '-p', ','.join(map(str, candidates)), '-o', 'pid=,lstart=,comm='],
                env={**os.environ, 'LC_ALL': 'C'}, text=True, errors='replace', timeout=0.25)
        except (OSError, subprocess.SubprocessError):
            return []
        for line in output.splitlines():
            fields = line.split(None, 1)
            if len(fields) == 2 and fields[0].isdecimal() and len(fields[1]) > 24:
                records[int(fields[0])] = fields[1]

    result = {}
    for pid, child in candidates.items():
        try:
            if api:
                handle = api.open_parent(pid)
                if not handle:
                    continue
                try:
                    start, image = str(api._created(handle)), api._image_path(handle)
                finally:
                    api.close(handle)
            elif sys.platform.startswith('linux'):
                base = Path('/proc') / str(pid)
                start = (base / 'stat').read_text(errors='replace').rsplit(')', 1)[1].split()[19]
                image = os.path.realpath(os.readlink(base / 'exe'))
            else:
                record = records.get(pid, '')
                start, image = record[:24], record[24:].strip()
                if os.path.isabs(image):
                    image = os.path.realpath(image)
            if start and image and pid_of(child) == pid:
                result[pid] = dict(pid=pid, start=start, image=image)
        except (OSError, RuntimeError, TypeError, ValueError, IndexError, subprocess.SubprocessError):
            continue  # The worker may have exited during handoff.
    return list(result.values())


def _installer_alive(proc, ready_pid):
    if type(ready_pid) is not int or ready_pid <= 0 or proc.poll() is not None:
        return False
    if ready_pid == proc.pid:
        return True  # poll() already checked the actual installer handle.
    if os.name != 'nt' or ready_pid > 0xffffffff:
        return False

    # Windows venv launchers wait for a separate Python process to exit.
    from .update_windows import WindowsAPI
    try:
        api = WindowsAPI()
        handle = api.open_parent(ready_pid)
        try:
            return (handle is not None
                    and any(pid == ready_pid and parent == proc.pid
                            for pid, parent, _ in api._process_records())
                    and api.wait(handle, 0) == 'timeout'
                    and proc.poll() is None)
        finally:
            api.close(handle)
    except OSError:
        return False


def is_msi_install():
    """Only the MSI installs this marker next to the executable."""
    return (sys.platform == 'win32' and getattr(sys, 'frozen', False)
            and Path(sys.executable).with_name('umeko-msi.txt').is_file())


def update_environment():
    env = QProcessEnvironment.systemEnvironment()
    env.remove('NODE_OPTIONS'); env.remove('NODE_PATH')
    env.insert('PYINSTALLER_RESET_ENVIRONMENT', '1')
    if getattr(sys, 'frozen', False):
        for key in ('QT_PLUGIN_PATH', 'QML2_IMPORT_PATH', 'QML_IMPORT_PATH'):
            env.remove(key)
        if env.contains('LD_LIBRARY_PATH_ORIG'):
            env.insert('LD_LIBRARY_PATH', env.value('LD_LIBRARY_PATH_ORIG'))
        else:
            env.remove('LD_LIBRARY_PATH')
    return env


def save_job(file, job):
    stream = tempfile.NamedTemporaryFile('w', dir=file.parent, encoding='utf-8', delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(job, stream)
        temp.replace(file)
    finally:
        temp.unlink(missing_ok=True)


def _read_delete_package_preference(profile, default=True):
    if profile:
        path = Path(profile) / 'settings.json'
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
                update = data.get('update') if isinstance(data, dict) else None
                if isinstance(update, dict) and isinstance(update.get('deletePackageAfterInstall'), bool):
                    return update['deletePackageAfterInstall']
            except (OSError, ValueError):
                pass
    return bool(default)


def default_update_cleanup_delay_ms():
    return env_delay_ms(('UMEKO_UPDATE_CLEANUP_DELAY_MS',), DEFAULT_PHASE3_DELAY_MS)


def stop_update_cleanup(app=None, *, wait_ms=1500, scheduler=None):
    """Cancel pending deferred cleanup scheduling and politely abort active workers."""
    if scheduler is not None:
        cancel = getattr(scheduler, 'cancel', None)
        if callable(cancel):
            cancel('update_cleanup')
    app = app if app is not None else QGuiApplication.instance()
    if app is None:
        return
    workers = getattr(app, '_update_cleanup_workers', None)
    if not workers:
        return
    for process in list(workers):
        try:
            if process.state() == QProcess.NotRunning:
                continue
            try:
                process.write(b'abort\n')
                process.closeWriteChannel()
            except RuntimeError:
                pass
            if wait_ms == 0:
                continue
            if not process.waitForFinished(max(50, int(wait_ms))):
                if sys.platform == 'win32':
                    process.kill()
                    process.waitForFinished(400)
                else:
                    process.terminate()
                    if not process.waitForFinished(400):
                        process.kill()
                        process.waitForFinished(400)
        except RuntimeError:
            pass


def start_update_cleanup(root, profile, *, low_priority=True):
    """Best-effort cleanup after the packaged application's UI has started."""
    if not getattr(sys, 'frozen', False) or is_msi_install(): return None
    try:
        root = Path(root).resolve()
        directory = Path(sys.executable).resolve().parent
        if sys.platform == 'darwin': directory = directory.parent.parent
        cache = Path(QStandardPaths.writableLocation(QStandardPaths.CacheLocation))
        downloads = Path(QStandardPaths.writableLocation(QStandardPaths.DownloadLocation) or Path.home() / 'Downloads') / 'Umeko'
        info = json.loads((Path(root) / 'build-info.json').read_text(encoding='utf-8'))
        cache.mkdir(parents=True, exist_ok=True)
        delete_package = _read_delete_package_preference(profile, default=True)
        job_file = cache / ('cleanup-' + uuid.uuid4().hex + '.json')
        save_job(job_file, dict(installDir=str(directory), executable=sys.executable,
            resourceRelative=os.path.relpath(root, directory), profileDir=str(profile),
            version=info['version'], updatesDir=str(cache / 'updates'), downloadsDir=str(downloads),
            tempDir=tempfile.gettempdir(), keepDownloadedArchives=not delete_package))
        app = QGuiApplication.instance()
        process = (manage_low_priority_qprocess(QProcess(app), priority_class=IDLE_PRIORITY_CLASS)
                   if low_priority else manage_qprocess(QProcess(app)))
        # Retain the worker until it exits. It never feeds the updater UI or toast.
        workers = getattr(app, '_update_cleanup_workers', None)
        if workers is None: app._update_cleanup_workers = workers = []
        workers.append(process)
        process.setProcessEnvironment(update_environment())
        process.setStandardErrorFile(str(cache / 'update-cleanup.log'), QProcess.Append)
        started_at = time.monotonic()
        cleaned = [False]
        def finished(*args):
            if cleaned[0]:
                return
            cleaned[0] = True
            code = args[0] if args else -1
            record_startup_phase('update_cleanup_done',
                                 duration_ms=(time.monotonic() - started_at) * 1000.0,
                                 exit_code=code)
            try: job_file.unlink(missing_ok=True)
            except OSError: logging.exception('Unable to remove update cleanup job')
            if process in workers: workers.remove(process)
            process.deleteLater()
        process.finished.connect(finished)
        def failed(error):
            logging.warning('Update cleanup worker: %s', process.errorString())
            if error == QProcess.FailedToStart: finished(-1)
        process.errorOccurred.connect(failed)
        record_startup_phase('update_cleanup_start', low_priority=int(bool(low_priority)))
        process.start(node_executable(), [str(Path(root) / 'runtime/update-engine.mjs'), 'cleanup-startup', str(job_file)])
        return process
    except (OSError, ValueError, KeyError, RuntimeError):
        logging.exception('Update cleanup will be retried on the next start')
        return None


def _runtime_sizes(directory):
    # Scandir supplies sizes on Windows without opening each DLL. Never descend
    # into junctions or symlinks, even if a recorded file still has the right size.
    def visit(folder, prefix):
        with os.scandir(folder) as entries:
            for entry in entries:
                info = entry.stat(follow_symlinks=False)
                if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError('Unexpected runtime link')
                name = os.path.join(prefix, entry.name)
                if stat.S_ISDIR(info.st_mode):
                    yield from visit(entry.path, name)
                elif stat.S_ISREG(info.st_mode):
                    yield name, info.st_size
                else:
                    raise ValueError('Unexpected runtime entry')

    return dict(visit(directory, ''))


class AppUpdater(QObject):
    stagingFinished = Signal(bool)
    stagingCancelled = Signal()
    migrationBusyChanged = Signal()
    changed = Signal(object)

    def __init__(self, controller):
        super().__init__(controller)
        self.controller = controller
        self.process = None
        self.job = {}
        self.job_file = None
        self.state = ''
        self._silent = False
        self.migration_busy = False
        self._probe = None
        self._pending_install = None
        self._staged = None
        self._obsolete = False
        self._next_stage = None
        self._installer = None
        self._handoff_payload = dict(confirmed=True)
        self._reaping = None
        self._deferred_after_reap = None
        self.buffer = b''

    def publish(self, **value):
        self.state = value.get('state', self.state)
        if self.state == 'error' and 'message' in value: self._error = value['message']
        if self._silent:
            return
        if self.job.get('operation') == 'data-migration':
            if 'busy' in value and self.migration_busy != value['busy']:
                self.migration_busy = value['busy']
                self.migrationBusyChanged.emit()
            if self.state == 'error':
                self.controller.toast.emit(value.get('message', '数据目录迁移失败。'))
        else:
            self.changed.emit(value)
            if value.get('state') == 'error' and hasattr(self.controller, 'toast'):
                self.controller.toast.emit(value.get('message', self.last_error))

    def handoff_active(self):
        return (self._deferred_after_reap is not None or self.migration_busy or self._installer is not None
                or (hasattr(self, 'timer') and self.timer.isActive()))

    def migrate(self, target, *, create_missing=False):
        if self._silent and not self._pending_install:
            self.invalidate_staging()
            child = self.process
            if self._probe:
                self._probe = None
                self._silent = False
                cancel, self._cancel_probe = self._cancel_probe, None
                cancel()
            elif child:
                # Let the existing finished handler discard the obsolete job.
                child.kill()
                child.waitForFinished(250)
            self.stagingCancelled.emit()
        if self.process or self._silent or self.handoff_active():
            self.controller.toast.emit('正在后台准备应用更新，请稍后再试。' if self._silent
                                       else '请等当前应用更新操作结束后再迁移。')
            return False
        if self._reaping is not None and self._reaping.poll() is None:
            self._deferred_after_reap = lambda: self._start_migration(target, create_missing)
            self.job = {'operation': 'data-migration'}
            self.publish(state='preparing', busy=True)
            return True
        return self._start_migration(target, create_missing)

    def _start_migration(self, target, create_missing):
        from .data_location import validate_destination
        location = self.controller.store.location
        executable = Path(sys.executable)
        frozen = getattr(sys, 'frozen', False)
        root = self.controller.root.resolve()
        install = executable.resolve().parent if frozen else root
        if frozen and sys.platform == 'darwin':
            install = install.parent.parent
        self.job = {'operation': 'data-migration'}
        self.state = 'preparing'
        try:
            target = target.resolve()
            if install.is_relative_to(location.directory) or executable.resolve().is_relative_to(location.directory):
                raise ValueError('Umeko 正从数据目录内运行。请先退出预览源码，从正式版启动后迁移。')
            validate_destination(location.directory, target, location.anchor, install, create_missing=create_missing)
            job_parent = Path(tempfile.gettempdir()).resolve()
            if any(job_parent.is_relative_to(path) for path in (location.directory, location.anchor, target)):
                job_parent = location.anchor.parent
            launch_args = [] if frozen else [str(root / 'main.py')]
            self.job.update(
                anchor=str(location.anchor), source=str(location.directory), target=str(target),
                createMissing=create_missing,
                helperExe=str(executable), helperArgs=launch_args, executable=str(executable),
                restartArgs=launch_args, installDir=str(install), parentPid=os.getpid(),
                profileOverride=os.environ.get('UMEKO_DATA_DIR'), language=self.controller.language,
            )
            folder = Path(tempfile.mkdtemp(prefix='umeko-data-migration-', dir=job_parent))
            self.job_file = folder / 'job.json'
            save_job(self.job_file, self.job)
            return self.launch_installer()
        except (OSError, ValueError, RuntimeError) as error:
            self.publish(state='error', message=str(error), busy=False)
            return False

    @staticmethod
    def _discard(job_file):
        if job_file:
            directory = job_file.parent
            QThreadPool.globalInstance().start(lambda: shutil.rmtree(directory, ignore_errors=True))

    def invalidate_staging(self):
        self._next_stage = None
        if self._staged:
            self._discard(self._staged[1])
            self._staged = None
        if self._silent:
            self._obsolete = True
            self._pending_install = None

    def prestage(self, release, download):
        if self._reaping is not None:
            return False
        self.invalidate_staging()
        if sys.platform != 'win32' or not getattr(sys, 'frozen', False) or is_msi_install():
            return False
        if self._silent:
            self._next_stage = (dict(release), dict(download))
            return True
        if self.process or self.handoff_active():
            return False
        self._silent = True
        self._obsolete = False
        self.job_file = None
        self._prepare(release, download, True)
        return True

    def install(self, release, download, *, auto_launch=True, confirmed=True):
        if self.handoff_active() or (self.process and not self._silent):
            return
        if self._reaping is not None and self._reaping.poll() is None:
            args = (dict(release), dict(download), auto_launch, confirmed)
            self._deferred_after_reap = lambda: self._prepare(*args)
            self.job = {}
            self.publish(state='preparing', message='正在准备更新…', busy=True, progress=-1)
            return
        if self._silent:
            # A click during the copy joins it. Never start competing writers.
            self._pending_install = (dict(release), dict(download), auto_launch, confirmed)
            self.changed.emit(dict(state='preparing', message='正在准备更新…', busy=True, progress=-1))
            return
        self._prepare(release, download, auto_launch, confirmed)

    def _finish_staging(self, success, *, checked=False, tree_exited=True):
        if success and not checked and not self._pending_install and not self._obsolete:
            self._preflight_installer()
            return
        self._silent = False
        if success and not self._obsolete:
            try:
                # Keep the original receipt so editing or shortening the manifest
                # cannot remove files from the click-time check.
                receipt = self.job_file.with_suffix('.json.prepared').read_bytes()
                prepared = json.loads(self.job_file.read_text(encoding='utf-8'))
                self._staged = (self.job, self.job_file, receipt, prepared, archive_identity(Path(self.job['archive'])))
            except (OSError, ValueError, KeyError):
                self._discard(self.job_file)
                success = False
        elif tree_exited:
            self._discard(self.job_file)
        pending, self._pending_install = self._pending_install, None
        following, self._next_stage = self._next_stage, None
        if not self._obsolete:
            self.stagingFinished.emit(success)
        if pending:
            self._prepare(*pending)
        elif following:
            self.prestage(*following)

    def _preflight_installer(self):
        exe = self.job_file.parent / 'installer-runtime' / Path(sys.executable).name
        file = self.job_file
        probe = QProcess(self)
        args = ['--check-installer', str(file)]
        try:
            tree = DedicatedJob()
        except OSError:
            probe.deleteLater()
            self._finish_staging(False, checked=True)
            return
        if os.name == 'nt':
            args.append('--wait-for-job')
        else:
            try:
                probe.setUnixProcessParameters(QProcess.UnixProcessFlag.CreateNewSession)
            except (AttributeError, TypeError):
                # Without a private group we cannot safely stop probe descendants.
                probe.deleteLater()
                self._finish_staging(False, checked=True)
                return
        self._probe = probe
        probe.setWorkingDirectory(str(exe.parent))
        probe.setProcessEnvironment(update_environment())
        timeout = QTimer(probe)
        timeout.setSingleShot(True)
        cancelled = False
        completed = False
        stop_failed = False
        pid = 0

        def stop_tree():
            if os.name == 'nt':
                tree.terminate()
            elif pid:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass

        def tree_active():
            if os.name == 'nt':
                return tree.active()
            if pid:
                try:
                    os.killpg(pid, 0)
                    return True
                except ProcessLookupError:
                    pass
            return False

        def cancel():
            nonlocal cancelled, stop_failed
            if completed:
                return
            cancelled = True
            try:
                stop_tree()
            except OSError:
                stop_failed = True
            finally:
                probe.kill()  # Also covers cancellation before started.

        def started():
            nonlocal pid
            pid = probe.processId()
            set_process_priority(pid)
            if cancelled:
                cancel()
            elif os.name == 'nt':
                try:
                    if not tree.assign_pid(pid):
                        return cancel()
                    Path(str(file) + '.probe').touch()
                except OSError:
                    cancel()

        def complete(success, tree_exited):
            nonlocal completed
            if completed:
                return
            completed = True
            try:
                tree.close()
            finally:
                probe.deleteLater()
                if self._probe is probe:
                    self._probe = self._cancel_probe = None
                    self._finish_staging(success, checked=True, tree_exited=tree_exited)
                elif tree_exited:
                    self._discard(file)

        def checked(code, status):
            if completed:
                return
            timeout.stop()
            drain_deadline = time.monotonic() + 2.0
            # TerminateJobObject can return before the last file handle closes.
            def drained(first=False):
                if completed:
                    return
                try:
                    if tree_active():
                        if stop_failed or time.monotonic() >= drain_deadline:
                            return complete(False, False)
                        if first and not cancelled:
                            stop_tree()
                        QTimer.singleShot(20, probe, drained)
                        return
                except OSError:
                    probe.kill()
                    return complete(False, False)
                complete(not cancelled and code == 0 and status == QProcess.NormalExit, True)

            drained(True)

        self._cancel_probe = cancel
        probe.destroyed.connect(tree.close)
        timeout.timeout.connect(cancel)
        probe.started.connect(started)
        probe.finished.connect(checked)
        probe.errorOccurred.connect(lambda error: checked(-1, None) if error == QProcess.FailedToStart else None)
        timeout.start(30000)
        probe.start(str(exe), args)

    def _reuse_stage(self, staged):
        if len(staged) != 5:
            return False
        original, file, receipt, prepared, archive = staged
        identity = ('installDir', 'executable', 'resourceRelative', 'version', 'archive', 'sha256')
        if any(self.job[key] != original.get(key) for key in identity):
            return False
        try:
            cache = file.parent.resolve(strict=True)
            runtime = cache / 'installer-runtime'
            exe = Path(self.job['executable']).name
            if (not isinstance(prepared, dict) or runtime.resolve(strict=True) != runtime or not runtime.is_dir()
                    or archive_identity(Path(self.job['archive'])) != archive
                    or file.with_suffix('.json.prepared').read_bytes() != receipt
                    or json.loads(file.read_text(encoding='utf-8')) != prepared
                    or Path(prepared['helperExe']) != runtime / exe
                    or any(prepared.get(k) != original[k] for k in ('version', 'archive', 'sha256', 'resourceRelative'))
                    or any(Path(prepared[k]) != Path(original[k]).resolve(strict=True) for k in ('installDir', 'executable'))):
                return False
            saved = json.loads(receipt)
            if type(saved['archiveSize']) is not int or saved['archiveSize'] != archive[2]:
                return False
            sizes = _runtime_sizes(runtime)
            manifest = saved['manifest']
            if (not isinstance(manifest, list) or not manifest
                    or not all(type(size) is int and sizes.get(name) == size for name, size in manifest)
                    or exe not in dict(manifest)):
                return False
            for key, root in [('source', Path(self.job['installDir'])), ('runtime', runtime)]:
                install, version, digest, package, stamps = json.loads(saved[key])
                if (Path(install) != Path(self.job['installDir']) or version != self.job['version']
                        or digest != self.job['sha256'] or package != self.job['archive'] or not stamps):
                    return False
                for name, size, modified, inode in stamps:
                    if name not in sizes:
                        return False
                    info = (root / name).lstat()
                    if (not stat.S_ISREG(info.st_mode) or info.st_size != size
                            or abs(info.st_mtime_ns / 1e6 - modified) > 0.001 or float(info.st_ino) != float(inode)):
                        return False
            refreshed = {**prepared, **self.job, 'cache': str(file.parent)}
            save_job(file, refreshed)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError):
            return False
        self.job_file, self.job = file, refreshed
        return True

    def _prepare(self, release, download, auto_launch, confirmed=True):
        if self.process or self.handoff_active(): return
        self.job = {}
        if is_msi_install():
            self.publish(state='error', message='请使用新版 MSI 安装包升级 Umeko。', busy=False)
            return
        stop_update_cleanup(wait_ms=0, scheduler=getattr(self.controller, '_startup_scheduler', None))
        if not getattr(sys, 'frozen', False):
            self.publish(state='error', message='仅打包版支持安装更新；源码版本请使用 Git 更新。', busy=False)
            return
        cache = Path(QStandardPaths.writableLocation(QStandardPaths.CacheLocation)) / 'updates' / uuid.uuid4().hex
        try:
            directory = Path(sys.executable).resolve().parent
            if sys.platform == 'darwin': directory = directory.parent.parent
            delete_package = bool(self.controller.store.data.get('update', {}).get('deletePackageAfterInstall', True))
            self.job = dict(repo='umeko-desktop', version=download.get('version', release['version']),
                archive=download['path'], archiveName=download.get('name', Path(download['path']).name), sha256=download['sha256'], cache=str(cache),
                installDir=str(directory), executable=sys.executable,
                silentPrestage=self._silent, confirmed=confirmed,
                resourceRelative=os.path.relpath(self.controller.root.resolve(), directory),
                payloadRelative='Umeko.app' if sys.platform == 'darwin' else 'Umeko', parentPid=os.getpid(),
                restartArgs=[], profileDir=str(self.controller.store.directory),
                profileOverride=os.environ.get('UMEKO_DATA_DIR'), language=self.controller.language,
                deleteArchiveOnExit=delete_package, autoLaunch=bool(auto_launch))
            staged, self._staged = self._staged, None
            if staged:
                if self._reuse_stage(staged):
                    self.publish(state='prepared', busy=True)
                    self.launch_installer()
                    return
                self._discard(staged[1])
            cache.mkdir(parents=True, mode=0o700, exist_ok=True)
            self.job_file = cache / 'job.json'
            save_job(self.job_file, self.job)
            self.run('prepare')
        except (OSError, KeyError, ValueError) as error:
            if self._silent:
                self._finish_staging(False)
                return
            self.publish(state='error', message=str(error), busy=False)

    def run(self, mode):
        self.publish(state='downloading' if mode == 'download' else 'preparing', message='正在准备下载…' if mode == 'download' else '正在准备独立安装器…', busy=True, progress=-1)
        self.buffer = b''
        p = manage_qprocess(QProcess(self)); self.process = p
        p.setProcessEnvironment(update_environment())
        p.readyReadStandardOutput.connect(lambda: self.consume(p))
        p.errorOccurred.connect(lambda error: self.process_error(p, error))
        p.finished.connect(lambda code, status: self.finished(p, mode, code, status))
        try:
            p.start(node_executable(), [str(self.controller.root / 'runtime/update-engine.mjs'), mode, str(self.job_file)])
        except RuntimeError as error:
            self.process = None; p.deleteLater()
            self.publish(state='error', message=str(error), busy=False)
            if self._silent:
                self._finish_staging(False)

    def process_error(self, p, error):
        self.publish(state='error', message='更新引擎运行失败：' + p.errorString(), busy=False)
        if error == QProcess.FailedToStart:
            self.process = None; p.deleteLater()
            if self._silent:
                self._finish_staging(False)

    def consume(self, p):
        self.buffer += bytes(p.readAllStandardOutput())
        while b'\n' in self.buffer:
            line, self.buffer = self.buffer.split(b'\n', 1)
            try:
                value = json.loads(line)
                if value.get('state') == 'ready':
                    self.job.update(archive=value['archive'], sha256=value['sha256'])
                    save_job(self.job_file, self.job)
                self.publish(**value)
            except (ValueError, OSError, KeyError) as error:
                self.publish(state='error', message='无法保存安装任务：' + str(error))

    def finished(self, p, mode, code, status):
        self.consume(p)
        self.process = None; p.deleteLater()
        if self._silent:
            self._finish_staging(not code and status == QProcess.NormalExit and self.state == 'prepared')
            return
        if code or status != QProcess.NormalExit:
            if self.state == 'error':
                self.publish(busy=False)
            else:
                self.publish(state='error', message='更新操作失败，请重试。', busy=False)
        elif mode == 'prepare' and self.state == 'prepared':
            self.launch_installer()
        else:
            self.publish(busy=False)

    @property
    def last_error(self):
        return getattr(self, '_error', '更新操作失败，请重试。')

    def cancel(self):
        if not self.process or self.state not in ('downloading', 'verifying'): return
        p = self.process
        p.readyReadStandardOutput.disconnect(); p.errorOccurred.disconnect(); p.finished.disconnect()
        p.kill(); p.waitForFinished(1000); p.deleteLater(); self.process = None
        shutil.rmtree(self.job_file.parent, ignore_errors=True)
        self.publish(state='available', message='下载已取消，可以重新下载。', busy=False)

    def launch_installer(self):
        stop_update_cleanup(wait_ms=0, scheduler=getattr(self.controller, '_startup_scheduler', None))
        self.publish(state='starting', message='正在启动安装器…', busy=True)
        try:
            job = json.loads(self.job_file.read_text(encoding='utf-8'))
            environment = update_environment()
            self._handoff_payload = dict(confirmed=True)
            if self.job.get('operation') != 'data-migration':
                self._handoff_payload['managedProcesses'] = _managed_processes(self.controller)
            self._installer = subprocess.Popen(
                [job['helperExe'], *job.get('helperArgs', []), '--install-update', str(self.job_file)],
                cwd=Path(job['helperExe']).parent,
                env={key: environment.value(key) for key in environment.keys()},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                start_new_session=os.name != 'nt')
            self._ready_since = None
            self.deadline = time.monotonic() + 30
            if not hasattr(self, 'timer'):
                self.timer = QTimer(self)
                self.timer.timeout.connect(self.wait_ready)
            self.timer.start(15)
            return True
        except (OSError, ValueError, KeyError):
            self.publish(state='error', message='独立安装器启动失败，当前程序保持运行。', busy=False)
            return False

    def _abort_handoff(self, message):
        self.timer.stop()
        try:
            save_job(Path(str(self.job_file) + '.cancel'), dict(cancelled=True))
        except (OSError, RuntimeError):
            logging.warning('Could not cancel installer handoff')
        child, self._installer = self._installer, None
        if child and child.poll() is None:
            self._reaping = child
            deadline = time.monotonic() + 2
            terminating = False
            reaper = QTimer(self)

            def reap():
                nonlocal deadline, terminating
                exited = child.poll() is not None
                if not exited:
                    if time.monotonic() < deadline:
                        return
                    if not terminating:
                        try:
                            child.terminate()
                            terminating = True
                            deadline = time.monotonic() + 2
                            return  # Termination is asynchronous on Windows.
                        except OSError:
                            exited = child.poll() is not None
                    if not exited:
                        logging.warning('Could not confirm installer exit')
                        detach_subprocess(child)
                reaper.stop()
                reaper.deleteLater()
                if self._reaping is child:
                    self._reaping = None
                    retry, self._deferred_after_reap = self._deferred_after_reap, None
                    if retry and exited:
                        retry()
                    elif retry:
                        self.publish(state='error', message='安装器仍在退出，请稍后重试。', busy=False)

            reaper.timeout.connect(reap)
            reaper.start(50)
        if message is None:
            self.publish(state='ready', message='', busy=False)
            self.controller.appAbout.confirmationRequired.emit()
        else:
            self.publish(state='error', message=message, busy=False)

    def _handoff_failure(self):
        try:
            return json.loads(Path(str(self.job_file) + '.failed').read_text(encoding='utf-8'))['message']
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def wait_ready(self):
        child = self._installer
        if child is None:
            return
        failed = '安装器未能就绪，当前程序保持运行。请重新下载后重试。'
        if self.job.get('operation') == 'data-migration':
            failed = '迁移窗口未能就绪，Umeko 保持运行。'
        now = time.monotonic()
        exited = child.poll() is not None
        message = self._handoff_failure()
        if message:
            return self._abort_handoff(message)
        if exited or now > self.deadline:
            return self._abort_handoff(failed)
        try:
            pid = json.loads(Path(str(self.job_file) + '.ready').read_text(encoding='utf-8'))['pid']
        except (OSError, ValueError, KeyError, TypeError):
            return  # The child may still be writing the marker.
        if not _installer_alive(child, pid):
            return self._abort_handoff(failed)
        # Let an immediately exiting child report its status without blocking Qt.
        if self._ready_since is None:
            self._ready_since = now
        if now - self._ready_since < 0.025:
            return
        self.timer.stop()
        if (self.job.get('operation') != 'data-migration' and not self.job.get('confirmed', True)
                and self.controller.appAbout.hasActiveTasks):
            return self._abort_handoff(None)
        try:
            if self.job.get('operation') == 'data-migration':
                self.controller.store.save()
            self.controller.persist_shutdown_recovery('update_restart')
        except (OSError, RuntimeError):
            return self._abort_handoff('无法保存任务恢复记录，当前程序保持运行。')
        message = self._handoff_failure()
        if message:
            return self._abort_handoff(message)
        commit = Path(str(self.job_file) + '.commit')
        if not _installer_alive(child, pid):
            return self._abort_handoff(failed)
        try:
            save_job(commit, self._handoff_payload)
        except (OSError, RuntimeError):
            return self._abort_handoff('无法确认安装交接，当前程序保持运行。')
        # Ownership has transferred. A disappearing window cannot undo commit.
        self._installer = None
        detach_subprocess(child)
        try:
            self.controller.hideForUpdate()
        except (OSError, RuntimeError):
            logging.warning('Could not hide all windows during update')
        self.controller._update_recovery_saved = True
        self.publish(message='正在停止所有 Agent 并保存工作记录…')
        from .task_recovery import close_controller_with_reason
        close_controller_with_reason(self.controller, reason='update_restart')
        QGuiApplication.instance().quit()


class DataMigrationWorker(QThread):
    progress = Signal(object)

    def __init__(self, job, job_file, parent):
        super().__init__(parent)
        self.job, self.job_file = job, job_file
        self.outcome = {}

    def run(self):
        from .data_location import data_anchor, migration_lock_path, move_data, resolve_data_location
        from .login_session import acquire_instance, try_profile_lock
        from .preview_launch import wait_for_previous_process
        transaction_lock = source_lock = None
        try:
            anchor = data_anchor()
            if anchor != Path(self.job['anchor']):
                raise ValueError('数据迁移任务的默认位置与当前配置不一致。')
            transaction_lock = try_profile_lock(migration_lock_path(anchor))
            if transaction_lock is None:
                raise OSError('已有数据迁移正在进行。')
            self.progress.emit({'state': 'waiting', 'progress': -1})
            marker = Path(str(self.job_file) + '.cancel')

            def cancelled():
                return self.isInterruptionRequested() or marker.is_file()

            wait_for_previous_process(self.job['parentPid'], cancelled=cancelled)
            if cancelled():
                self.outcome = {'state': 'cancelled'}
                return
            if not Path(str(self.job_file) + '.commit').is_file():
                raise OSError('Umeko 未确认迁移，现有数据已保留。')
            location = resolve_data_location(anchor)
            if location.directory != Path(self.job['source']):
                raise OSError('当前数据位置已变化，现有数据已保留。')
            source_lock = acquire_instance(location.directory)
            if source_lock is None:
                raise OSError('其他 Umeko 实例仍在使用当前数据目录。')
            target = Path(self.job['target'])
            if target.resolve() != target:
                raise OSError('目标数据位置已变化，现有数据已保留。')
            cleaned = move_data(location, target, Path(self.job['installDir']),
                                lambda state, progress: self.progress.emit({'state': state, 'progress': progress}),
                                create_missing=self.job.get('createMissing') is True)
            self.outcome = {'state': 'complete', 'progress': 1, 'cleanupIncomplete': not cleaned}
        except Exception as error:
            self.outcome = {'state': 'error', 'message': str(error)}
        finally:
            if source_lock is not None:
                source_lock.unlock()
            if transaction_lock is not None:
                transaction_lock.unlock()


def archive_identity(file):
    info = filesystem_path(file).lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('The update package is not a regular file.')
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class UpdateInstaller(QObject):
    changed = Signal()

    def __init__(self, root, job_file):
        super().__init__()
        self.root, self.job_file = root, Path(job_file)
        self._status = dict(state='preparing', message='正在准备更新…', progress=-1)
        self.buffer = b''
        # Set the language before the first QML frame.
        try:
            self.job = json.loads(self.job_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            self.job = {}
        self.terminal_status = None
        self.closing = False
        self.archive = None
        self.archive_snapshot = None
        self.delete_archive_on_exit = True
        self._auto_launch = False
        self._auto_launch_timer = QTimer(self)
        self._auto_launch_timer.setSingleShot(True)
        self._auto_launch_timer.timeout.connect(self._auto_launch_timeout)
        self.process = manage_qprocess(QProcess(self))
        self.process.setProcessEnvironment(update_environment())
        self._window_rendered = self._ready_sent = False
        self._engine_waiting = False
        self.process.readyReadStandardError.connect(self.log_stderr)
        self.process.readyReadStandardOutput.connect(self.consume)
        self.process.errorOccurred.connect(lambda _: self.set_error('安装引擎启动失败：' + self.process.errorString()))
        self.process.finished.connect(self.finished)

    @Property('QVariantMap', notify=changed)
    def status(self): return self._status

    @Property(str, notify=changed)
    def language(self): return self.job.get('language', 'zh')

    @Property(bool, notify=changed)
    def migration(self): return self.job.get('operation') == 'data-migration'

    @Property(bool, notify=changed)
    def autoLaunching(self): return self._auto_launch_timer.isActive()

    def _cancel_auto_launch(self):
        self._auto_launch = False
        if self._auto_launch_timer.isActive():
            self._auto_launch_timer.stop()
            self.changed.emit()

    def _auto_launch_timeout(self):
        if self._status.get('state') == 'complete' and not self._status.get('launched'):
            self.finish()

    def set_error(self, message):
        self._cancel_auto_launch()
        self._status = dict(state='error', message=message)
        self.changed.emit()
        if self.migration or self.closing or (self._ready_sent and Path(str(self.job_file) + '.commit').exists()):
            return
        self.closing = True
        try:
            save_job(Path(str(self.job_file) + '.failed'), dict(message=message))
        except (OSError, RuntimeError):
            logging.warning('Could not publish installer failure')
        QTimer.singleShot(0, self, QGuiApplication.instance().quit)

    def begin(self):
        try:
            if not self.job:
                self.job = json.loads(self.job_file.read_text(encoding='utf-8'))
            self.delete_archive_on_exit = self._load_delete_archive_preference()
            self._auto_launch = (not self.migration) and (self.job.get('autoLaunch', True) is not False)
            self.changed.emit()
            if self.migration:
                self.worker = DataMigrationWorker(self.job, self.job_file, self)
                self.worker.progress.connect(self.migration_progress)
                self.worker.finished.connect(self.migration_finished)
                self.worker.start()
                return
            self.remember_archive()
            self.job["installerPid"] = os.getpid()
            save_job(self.job_file, self.job)
            self.process.start(node_executable(), [str(self.root / 'runtime/update-engine.mjs'),
                                                   'install', str(self.job_file), '--interactive', '--hold-for-launch'])
        except (OSError, ValueError, RuntimeError) as error:
            self.set_error(str(error))

    @Slot()
    def windowRendered(self):
        if not self.migration and not self._window_rendered:
            self._window_rendered = True
            self.ready()

    @Slot()
    def ready(self):
        if self._ready_sent or self.closing or self.terminal_status or self._status['state'] == 'error':
            return
        if self.migration and self._status['state'] != 'waiting':
            return
        if not self.migration and (not self._window_rendered or not self._engine_waiting
                                   or self.process.state() != QProcess.Running):
            return
        try:
            if not self.migration and os.name == 'nt':
                # QProcess can still say Running before Qt dispatches a queued exit.
                from .update_windows import WindowsAPI
                api = WindowsAPI()
                handle = api.open_parent(self.process.processId())
                try:
                    if api.wait(handle, 0) != 'timeout':
                        return
                finally:
                    api.close(handle)
            save_job(Path(str(self.job_file) + '.ready'), dict(pid=os.getpid()))
            self._ready_sent = True
        except (OSError, RuntimeError) as error:
            if self.migration:
                self.worker.requestInterruption()
            else:
                self.process.kill()
            self.set_error('无法创建安装器启动信号：' + str(error))

    def migration_progress(self, status):
        self._status = status
        if status['state'] == 'waiting':
            self.ready()
        self.changed.emit()

    def migration_finished(self):
        self._status = self.worker.outcome
        self.changed.emit()
        if self._status['state'] == 'cancelled':
            QGuiApplication.instance().quit()
        elif self._status['state'] == 'complete':
            QTimer.singleShot(450, self, self.finish)

    @Property(bool, notify=changed)
    def canReturn(self):
        return self.migration and Path(str(self.job_file) + '.commit').is_file()

    def remember_archive(self):
        value = self.job.get('archive')
        if not isinstance(value, str):
            return
        path = Path(value)
        original_name = self.job.get('archiveName') or path.name
        tar_download = (path.suffix.lower() == '.gz' and isinstance(original_name, str)
                        and original_name.lower().endswith('.tar.gz'))
        if not path.is_absolute() or (path.suffix.lower() != '.zip' and not tar_download):
            return
        try:
            path = ordinary_path(filesystem_path(path.parent).resolve(strict=True)) / path.name
            # The worker verifies the archive. Compare metadata to avoid hashing it again in the UI.
            self.archive_snapshot = archive_identity(path)
            self.archive = path
        except (OSError, ValueError):
            # Installation still validates the input independently.
            return

    @Property(bool, notify=changed)
    def hasArchive(self):
        return self._status['state'] == 'complete' and not self.migration and self.archive is not None

    def archive_unchanged(self):
        if archive_identity(self.archive) != self.archive_snapshot:
            raise ValueError('The update package changed after installation.')

    @Slot()
    def revealArchive(self):
        if not self.hasArchive:
            return
        self._cancel_auto_launch()
        try:
            self.archive_unchanged()
            if not reveal_file(self.archive):
                raise OSError('Could not open the file manager.')
        except (OSError, ValueError):
            self._status['archiveError'] = ('Could not show the installer package.' if self.language == 'en'
                                           else '无法在文件管理器中显示安装包。')
        else:
            if self._status.get('launched'):
                return
            self._status.pop('archiveError', None)
        self.changed.emit()

    def remove_archive(self):
        try:
            self.archive_unchanged()
            filesystem_path(self.archive).unlink(missing_ok=True)
        except FileNotFoundError:
            pass

    @Property(bool, notify=changed)
    def deleteArchiveOnExit(self):
        return self.delete_archive_on_exit

    def _settings_path(self):
        profile = self.job.get('profileOverride') or self.job.get('profileDir')
        if not isinstance(profile, str) or not profile.strip():
            return None
        path = Path(profile)
        return path / 'settings.json' if path.is_absolute() else None

    def _load_delete_archive_preference(self):
        path = self._settings_path()
        profile = path.parent if path is not None else None
        return _read_delete_package_preference(profile, default=self.job.get('deleteArchiveOnExit', True))

    def _save_delete_archive_preference(self, selected):
        path = self._settings_path()
        if path is None:
            return
        try:
            data = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
            if not isinstance(data, dict):
                return
            update = data.get('update')
            if not isinstance(update, dict):
                update = {}
                data['update'] = update
            if update.get('deletePackageAfterInstall') is selected and update.get('deletePackageDefaultVersion') == 1:
                return
            update['deletePackageAfterInstall'] = selected
            update['deletePackageDefaultVersion'] = 1
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
            os.replace(tmp, path)
        except (OSError, ValueError):
            logging.warning('Could not save installer package deletion preference to %s', path)

    @Slot(bool)
    def setDeleteArchiveOnExit(self, selected):
        if self._auto_launch_timer.isActive():
            self._cancel_auto_launch()
        selected = bool(selected)
        self.delete_archive_on_exit = selected
        self._save_delete_archive_preference(selected)
        self.changed.emit()

    @Slot(result=bool)
    def prepareClose(self):
        if self._auto_launch_timer.isActive():
            self._auto_launch_timer.stop()
        if not self.delete_archive_on_exit or not self.hasArchive:
            return True
        try:
            self.remove_archive()
        except (OSError, ValueError):
            if self._status.get('launched'):
                message = ('Umeko opened, but the installer package could not be deleted.' if self.language == 'en'
                           else 'Umeko 已打开，未能删除安装包。')
            else:
                message = ('Could not delete the installer package.' if self.language == 'en'
                           else '未能删除安装包。')
            self._status['archiveError'] = message
            self.changed.emit()
            return False
        self.delete_archive_on_exit = False
        return True

    @Slot()
    def cleanupOnQuit(self):
        if self.process.state() == QProcess.Running:
            self.process.closeWriteChannel()
            self.process.waitForFinished(1000)
        if not self.prepareClose():
            logging.warning('Could not delete the installer package on exit: %s', self.archive)

    def log_stderr(self):
        detail = bytes(self.process.readAllStandardError()).decode('utf-8', 'replace').strip()
        if detail:
            detail = re.sub(r'(?i)https?://\S+|(?:bearer|basic)\s+\S+|'
                            r'(?:token|password|secret|api[_-]?key)\s*[:=]\s*\S+', '[redacted]', detail)
            logging.warning('Installer stderr: %s', detail[:4096])

    def consume(self):
        self.buffer += bytes(self.process.readAllStandardOutput())
        while b'\n' in self.buffer:
            line, self.buffer = self.buffer.split(b'\n', 1)
            try:
                self._status = json.loads(line)
                state = self._status['state']
            except (ValueError, TypeError, KeyError):
                self.set_error('安装状态信息无效')
                return
            if self._status.get('discoveryIncomplete') or self._status.get('inaccessibleCount'):
                logging.warning('Installer discoveryIncomplete=%s inaccessibleCount=%s discoveryFailed=%s',
                                self._status.get('discoveryIncomplete'), self._status.get('inaccessibleCount'),
                                self._status.get('discoveryFailed'))
            if state == 'waiting':
                self._engine_waiting = True
            elif state == 'error':
                self.terminal_status = self._status
                self.set_error(self._status.get('message') or '安装中断。')
                return
            elif state == 'complete':
                if not self._ready_sent:
                    self.set_error('安装引擎在交接前提前结束。')
                    return
                self.terminal_status = self._status
                self._schedule_launch()
            self.changed.emit()
        if self._engine_waiting:
            self.ready()

    def finished(self, code, exit_status):
        self.consume()
        if self.closing:
            QGuiApplication.instance().quit()
            return
        if self.terminal_status:
            self._status = self.terminal_status
            self.changed.emit()
        if (code or exit_status != QProcess.NormalExit or not self.terminal_status) and self._status['state'] != 'error':
            self.set_error('安装中断。旧版本备份和安装日志已保留。')
        elif not self._auto_launch_timer.isActive():
            self._schedule_launch()

    def _schedule_launch(self):
        if (not self.migration and self._status.get('state') == 'complete'
                and self._auto_launch and not self._status.get('launched')
                and not self._status.get('launchError') and not self._status.get('archiveError')):
            delay = self.job.get('autoLaunchDelayMs', 650)
            if isinstance(delay, bool) or not isinstance(delay, int) or delay < 0:
                delay = 650
            self._auto_launch_timer.start(delay)
            self.changed.emit()

    @Slot()
    def retry(self):
        if self._status['state'] != 'blocked' or self.process.state() != QProcess.Running:
            return
        self._status = dict(state='installing', progress=0.9)
        self.changed.emit()
        if self.process.write(b'retry\n') < 0:
            self.process.closeWriteChannel()

    @Slot()
    def stopBlockers(self):
        if self._status['state'] != 'blocked' or self.process.state() != QProcess.Running:
            return
        self._status = dict(
            state='stopping',
            message='Stopping programs using the installation folder…' if self.language == 'en' else '正在停止占用安装目录的程序…',
            progress=-1,
        )
        self.changed.emit()
        if self.process.write(b'stop-blockers\n') < 0:
            self.process.closeWriteChannel()

    @Slot()
    def finish(self):
        if self._auto_launch_timer.isActive():
            self._auto_launch_timer.stop()
            self.changed.emit()
        state = self._status['state']
        if self._status.get('launched'):
            if self.prepareClose():
                QGuiApplication.instance().quit()
            return
        if state == 'blocked':
            self.closing = True
            self._status = dict(state='finishing', progress=-1)
            self.changed.emit()
            self.process.closeWriteChannel()
            return
        if state == 'error' and not self.canReturn:
            QGuiApplication.instance().quit(); return
        if state not in ('complete', 'error'): return
        p = QProcess(self)
        p.setProgram(self.job['executable']); p.setArguments(self.job.get('restartArgs', []))
        p.setWorkingDirectory(self.job['installDir'])
        environment = update_environment()
        if 'profileOverride' in self.job:
            if self.job['profileOverride']:
                environment.insert('UMEKO_DATA_DIR', self.job['profileOverride'])
            else:
                environment.remove('UMEKO_DATA_DIR')
        elif self.job.get('profileDir'):
            environment.insert('UMEKO_DATA_DIR', self.job['profileDir'])
        if self.migration and self._status.get('cleanupIncomplete'):
            environment.insert('UMEKO_DATA_MOVE_CLEANUP', self.job['source'])
        p.setProcessEnvironment(environment)
        ok = p.startDetached(); p.deleteLater()
        if ok:
            self._status['launched'] = True
            if not self.prepareClose():
                return
            if self.migration and self.job_file.parent.name.startswith('umeko-data-migration-'):
                for suffix in ('', '.ready', '.commit', '.cancel'):
                    try: Path(str(self.job_file) + suffix).unlink(missing_ok=True)
                    except OSError: pass
                try: self.job_file.parent.rmdir()
                except OSError: pass
            QGuiApplication.instance().quit()
        else:
            self._auto_launch = False
            self._status['launchError'] = ('Launch failed. Retry or open: ' if self.language == 'en' else '启动失败，请重试或从安装目录手动启动：') + self.job['executable']
            self.changed.emit()
