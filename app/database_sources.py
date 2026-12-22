"""Database Admin operations. Only the daemon worker makes network calls."""
import base64
import secrets
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

from PySide6.QtCore import QUrl

from .model_groups import GROUP_MODEL


class SourceOperations:
    def preflight(self, record, files):
        if self.b.store.data['agent'].get('safeMode'):
            raise ValueError('安全模式下 Database 暂停使用。关闭安全模式后即可继续。')
        self._engine_paths()
        self.manager._request(self.manager._root, 'table-check', path=str(self.daemon.home),
                              paths=[str(item['path']) for item in files])

    def _grant_headers(self, scope, key):
        record = self._current()
        model = record.model if record else ''
        provider = record.provider if record else ''
        if not model or not provider and model != GROUP_MODEL:
            return {}, None
        if model != GROUP_MODEL:
            try:
                self.b.gateway.resolve(model, provider)
            except (KeyError, ValueError):
                return {}, None
        server = self.b.private_server
        grant = 'build-' + uuid4().hex
        token = server.data_grants.issue(grant, provider, model)
        self._build_grants[grant] = (scope, key, None)
        values = {'URL': f'http://127.0.0.1:{server.port}/v1', 'KEY': token, 'MODEL': model}
        return {'X-Rubik-' + k: base64.b64encode(v.encode()).decode() for k, v in values.items()}, grant

    def _release_build(self, grant):
        if self._build_grants.pop(grant, None):
            self.b.private_server.data_grants.revoke(grant)

    def mutate(self, action, scope, scope_id, value):
        try:
            engine, weights = self._engine_paths()
            key = self._scope_key(scope, scope_id, create=True)
            if not key:
                raise ValueError('Database 服务请求失败')
            path = '/admin/' + ('sessions' if scope == 'session' else 'scopes') + '/' + key + '/sources'
            method, body = 'POST', {}
            if action == 'add':
                local = QUrl(value).toLocalFile() if value.startswith('file:') else value
                self.preflight(self._current(), [{'path': local}])
                body = {'path': local}
            else:
                path += '/' + quote(value, safe='')
                if action == 'delete':
                    method, body = 'DELETE', None
                    path += '?force=false'
                else:
                    path += '/rebuild'
            headers, grant = self._grant_headers(scope, key) if method == 'POST' else ({}, None)
            workdir = Path(getattr(self._current(), 'workspace', '') or self.b.store.default_workspace).resolve()
            workspace = self.scope_id(workdir)
        except (ValueError, OSError, RuntimeError) as exc:
            self.b.toast.emit(str(exc))
            return

        self._writes += 1
        self.changed.emit()

        def work():
            self.daemon.ensure(engine, weights)
            if scope == 'session':
                scopes = [dict(id='global', kind='global'), dict(id=workspace, kind='project')]
                active = self.daemon.active_tokens.get(key)
                temporary = active is None
                if active:
                    generation, token, exports = active[:3]
                else:
                    generation, token = 'admin-' + uuid4().hex, secrets.token_urlsafe(32)
                    exports = workdir / 'exports' / key
                self.daemon.register(key, (generation, token, exports, scopes))
                try:
                    return self.daemon.request(method, path, body, timeout=30, headers=headers)
                finally:
                    if temporary:
                        self.daemon.revoke(key, generation)
            return self.daemon.request(method, path, body, timeout=30, headers=headers)

        def done(result, error):
            self._writes -= 1
            if error:
                self._release_build(grant)
                self.changed.emit()
                code = getattr(error, 'payload', {}).get('error')
                messages = {
                    'source_in_use': '数据源正在被查询，请等待当前查询结束或停止后再删除。',
                    'duplicate_source': '这个表格文件已存在于当前数据源列表中，无需重复添加；如需更新请使用「刷新重建」。',
                }
                self.b.toast.emit(messages.get(code, 'Database 服务请求失败'))
                return
            if grant:
                self._build_grants[grant] = (scope, key, result.get('source_id') or value)
            self._rows.setdefault((scope, key), [])
            self._refresh(scope, key)
            self.timer.start()
            self.changed.emit()
        self._submit(work, done)

    def finish_builds(self, scope, key, rows):
        active = {row['source_id'] for row in rows if row.get('pending_rebuild') or row.get('state') not in ('ready', 'failed', 'paused')}
        for grant, (kind, target, source) in tuple(self._build_grants.items()):
            if (kind, target) == (scope, key) and source and source not in active:
                self._release_build(grant)

    def close_builds(self):
        for grant in tuple(self._build_grants):
            self._release_build(grant)
