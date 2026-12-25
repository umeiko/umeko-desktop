"""Widget market jobs; installation remains owned by DesktopPlugins.importZip."""
from __future__ import annotations

import uuid
from pathlib import PurePosixPath
from urllib.parse import quote
from PySide6.QtCore import QObject, QUrl, Slot
from PySide6.QtGui import QDesktopServices

from .widget_market import MarketCatalog, OFFICIAL_SOURCE_ID, is_newer


class MarketJobs(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host, self.m, self.b = host, host.m, host.b
        self.catalog = MarketCatalog(self.b.store.directory, root=self.b.root)
        self.prepared = {}
        self.active = None
        self.imports = {}
        self.b.jobDone.connect(self._finished)
        self.m.managed.connect(self._imported)

    def _tr(self, zh, en):
        return en if getattr(self.b, 'language', 'zh').startswith('en') else zh

    def _owned(self, request, token):
        item = self.prepared.get(token)
        if not item or item['worker'] is not request['worker'] or item['session'] != request['session']['token']:
            raise ValueError('Download confirmation expired; select the Widget again')
        return item

    def confirmation(self, request):
        operation, args = request['operation'], request['arguments']
        if operation == 'market.install':
            item = self._owned(request, args['token'])
            manifest = item['package']['manifest']
            verified = item['package']['digestVerified']
            source_kind = item['package'].get('sourceKind', 'official')
            source_name = item['package'].get('sourceName') or 'umeko-desktop-widgets'
            source_url = item['package'].get('sourceUrl', '')
            commit = item['package'].get('commit', '')
            if source_kind == 'git':
                source_line = self._tr('来源：', 'Source: ') + source_name + (f' ({source_url})' if source_url else '')
                digest = self._tr('Git 提交：', 'Git commit: ') + (commit[:12] if commit else '—')
            else:
                source_line = self._tr('来源：', 'Source: ') + source_name
                digest = self._tr('已核对 GitHub 校验值', 'GitHub checksum verified') if verified else self._tr(
                    'GitHub 未提供校验值', 'GitHub provides no checksum')
            permissions = ', '.join(manifest.get('permissions', [])) or self._tr('无', 'None')
            return {'title': self._tr('安装 Widget', 'Install Widget'), 'detail': '\n\n'.join((
                manifest['name'] + ' · ' + manifest['version'],
                source_line,
                self._tr('权限：', 'Permissions: ') + permissions, digest,
                self._tr('此 Widget 包含 Python 和 QML 代码，请只安装信任的来源。',
                         'This Widget contains Python and QML code. Install only sources you trust.')))}
        identifier = args['id']
        entry = self.m.entries.get(identifier, {})
        if not entry or entry.get('builtin'):
            raise ValueError('Only an installed external Widget can be uninstalled')
        return {'title': self._tr('卸载插件', 'Uninstall plugin'), 'detail': entry['name'] + ' · ' + entry['version']}

    def discard(self, request):
        token = request['arguments']['token']
        item = self._owned(request, token)
        self.prepared.pop(token)
        self.catalog.cleanup(item['package'])

    def declined(self, request):
        if request['operation'] == 'market.install':
            token = request['arguments'].get('token')
            try:
                item = self._owned(request, token)
            except ValueError:
                return
            self.prepared.pop(token)
            self.catalog.cleanup(item['package'])

    def stop(self, identifier):
        for token, item in list(self.prepared.items()):
            if item['widget'] == identifier:
                self.prepared.pop(token)
                self.catalog.cleanup(item['package'])

    def start(self, request):
        operation, args = request['operation'], request['arguments']
        if operation=='market.importLocal':
            self.host._reply(request, {'ok': True})
            self.m.importRequested.emit()
            return
        if operation=='market.importGit':
            self.host._reply(request, {'ok': True})
            self.m.gitImportRequested.emit()
            return
        if operation=='market.sources':
            self.host._reply(request, {'ok': True, 'result': {'sources': self.catalog.sources()}})
            return
        if operation=='market.removeSource':
            sources = self.catalog.remove_source(args['id'])
            self.host._reply(request, {'ok': True, 'result': {'removed': args['id'], 'sources': sources}})
            return
        if operation=='market.browse':
            source_id = args.get('sourceId') or OFFICIAL_SOURCE_ID
            url = 'https://github.com/umeiko/umeko-desktop-widgets'
            if args['target']=='readme':
                row = self.catalog._find_row(args['id'], source_id if args.get('sourceId') else None)
                if not row:
                    raise ValueError('Refresh the Widget list before opening its README')
                if row.get('sourceKind') == 'git':
                    source_url = str(row.get('sourceUrl', '')).split('#', 1)[0]
                    if not source_url.startswith('https://'):
                        raise ValueError(self._tr('自定义 SSH 仓库不支持直接打开网页。', 'Cannot open a browser link for an SSH repository.'))
                    url = source_url[:-4] if source_url.endswith('.git') else source_url
                else:
                    readme = row.get('readme','README.md')
                    if not isinstance(readme,str) or not readme or '\\' in readme or ':' in readme or PurePosixPath(readme).is_absolute() or any(part in ('','..','.') for part in readme.split('/')):
                        raise ValueError('The Widget README path is invalid')
                    url += '/blob/'+quote(row['tag'],safe='')+'/widgets/'+row['id']+'/'+quote(readme,safe='/')
            elif source_id != OFFICIAL_SOURCE_ID:
                source = self.catalog.get_source(source_id)
                if not source:
                    raise ValueError('Widget repository source not found')
                source_url = str(source.get('displayUrl', '')).split('#', 1)[0]
                if not source_url.startswith('https://'):
                    raise ValueError(self._tr('自定义 SSH 仓库不支持直接打开网页。', 'Cannot open a browser link for an SSH repository.'))
                url = source_url[:-4] if source_url.endswith('.git') else source_url
            if not QDesktopServices.openUrl(QUrl(url)):
                raise ValueError(self._tr('无法打开链接，请稍后重试。','Could not open the link. Please retry.'))
            self.host._reply(request, {'ok':True})
            return
        if operation in ('market.enable','market.open'):
            identifier = args['id']
            entry = self.m.entries.get(identifier,{})
            if not entry or entry.get('builtin'):
                raise ValueError('Install this Widget before enabling or opening it')
            if operation=='market.enable':
                if self.m.busy:
                    raise ValueError('Plugin management is busy; please retry')
                self.m.setSessionEnabled(identifier,True)
                if not self.m.enabled(identifier) or not self.m.session_enabled(identifier):
                    raise ValueError(self._tr('未能启用，请检查 Agent > Widgets 中的开关。','Could not enable the Widget. Check its switches in Agent > Widgets.'))
                self.host._reply(request,{'ok':True,'result':{'enabled':identifier}})
                return
            if not entry.get('page') or not self.m.enabled(identifier) or not self.m.session_enabled(identifier):
                raise ValueError(self._tr('请先启用此 Widget。','Enable this Widget first.'))
            # Deliver to the requesting page before openPage retires its worker.
            self.host._reply(request,{'ok':True,'result':{'opened':identifier}})
            self.m.openPage(identifier)
            return
        if operation == 'market.discard':
            self.discard(request)
            self.host._reply(request, {'ok': True})
            return
        if operation == 'market.install':
            if self.m.busy:
                raise ValueError('Plugin management is busy; please retry')
            item = self._owned(request, args['token'])
            key = self.m.importZip(QUrl.fromLocalFile(str(item['package']['path'])).toString())
            if not key:
                self.declined(request)
                raise ValueError(self.m.status or 'Could not start ZIP import')
            self.prepared.pop(args['token'])
            self.imports[key] = (request, item['package'])
            return
        if operation == 'market.uninstall':
            self.confirmation(request)
            if not self.m.uninstall(args['id']):
                raise ValueError(self.m.status or 'Could not uninstall Widget')
            self.host._reply(request, {'ok': True, 'result': {'uninstalled': args['id']}})
            return
        if self.active:
            raise ValueError('The market is busy; please retry')
        # Only a visible, enabled market Widget may initiate a GET job.
        name = 'widget-market:' + uuid.uuid4().hex
        self.active = (name, request)
        def work():
            try:
                if operation == 'market.list':
                    source_id = args.get('sourceId') or None
                    result = self.catalog.refresh(force=args.get('force', False), source_id=source_id) if source_id else self.catalog.refresh(force=args.get('force', False))
                elif operation == 'market.addSource':
                    source, discovered = self.catalog.add_source(args['url'], args.get('name', ''))
                    result = {'source': source, 'count': len(discovered), 'sources': self.catalog.sources()}
                else:
                    source_id = args.get('sourceId') or None
                    result = self.catalog.prepare(args['id'], source_id=source_id) if source_id else self.catalog.prepare(args['id'])
            except (ValueError, OSError) as error:
                # Keep English failures useful even when an existing ZIP validator
                # reports Chinese; preserve its original reason in Chinese UI.
                messages = {
                    'digest': 'The asset digest is invalid or the SHA-256 does not match. Installation was refused.',
                    'identity': 'The ZIP manifest ID or version does not match its release asset name.',
                    'archive': 'The ZIP failed the existing import validation (manifest, paths or size).',
                    'source': 'Invalid or disallowed Widget repository source.',
                    'missing': 'The Widget is no longer in the cached catalog. Refresh the list.',
                    'rate-limit': 'GitHub is rate limiting requests. Retry later or import a local ZIP.',
                    'response': 'GitHub could not provide the asset. Retry or import a local ZIP.',
                    'network': 'Repository source is unreachable. Retry or import a local ZIP.',
                }
                code = getattr(error, 'code', 'archive')
                return {'marketError': self._tr(str(error), messages.get(code, messages['archive']))}
            if self.m.closed and operation == 'market.prepare':
                self.catalog.cleanup(result)
                return None
            return result
        self.b._job(name, work)

    @Slot(str, object)
    def _finished(self, name, result):
        if not self.active or self.active[0] != name:
            return
        _, request = self.active
        self.active = None
        value = result.get('value')
        try:
            self.host._owner(request)
            if not result.get('ok'):
                raise ValueError(str(value))
            if value and 'marketError' in value:
                raise ValueError(value['marketError'])
            if request['operation'] == 'market.prepare':
                token = uuid.uuid4().hex
                self.prepared[token] = {'package': value, 'widget': request['widget'],
                                        'worker': request['worker'], 'session': request['session']['token']}
                value = {'token': token, 'digestVerified': value['digestVerified']}
            elif request['operation'] == 'market.addSource':
                value = dict(value)
            else:
                value = dict(value)
                rows = []
                for row in value['rows']:
                    entry = self.m.entries.get(row['id'], {})
                    installed = entry.get('version', '')
                    newer = bool(installed and is_newer(row['version'], installed))
                    icon = row.get('icon','puzzle')
                    glyph = next((item['glyph'] for item in self.m._icons if item['id']==icon),'puzzle') if isinstance(icon,str) else 'puzzle'
                    rows.append({**row, 'installedVersion': installed,
                                 'state': 'update-available' if newer else 'installed' if installed else 'not-installed',
                                 'enabled': bool(installed and self.m.enabled(row['id']) and self.m.session_enabled(row['id'])),
                                 'sessionEnabled': bool(installed and self.m.session_enabled(row['id'])),
                                 'running': bool(self.m.workers.get(row['id'],{}).get('ready')),
                                 **(self.m.icon_for(row['id']) if installed else {'iconGlyph':glyph,'iconSource':''}),
                                 'builtin': bool(entry.get('builtin'))})
                value['rows'] = rows
            self.host._reply(request, {'ok': True, 'result': value})
        except (ValueError, TypeError, KeyError) as error:
            if request['operation'] == 'market.prepare' and result.get('ok') and result.get('value') and 'path' in result['value']:
                self.catalog.cleanup(result['value'])
            self.host._reply(request, {'ok': False, 'error': str(error)})

    def _imported(self, key, result):
        pending = self.imports.pop(key, None)
        if not pending:
            return
        request, package = pending
        self.catalog.cleanup(package)
        value = {'ok': True, 'result': {'installed': package['manifest']['id']}} if result.get('ok') else result
        self.host._reply(request, value)
