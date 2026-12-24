"""Session-scoped Agent interface to the host-owned Database widget."""
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QTimer

from .database import TABLE_SUFFIXES
from .database_knowledge import DOCUMENT_SUFFIXES, DESCRIPTION_SUFFIXES, RULE_SUFFIXES


def request(manager, raw, session, timeout_ms):
    if not session or len(raw) > 65536:
        return ''
    try:
        args = json.loads(raw)
    except ValueError:
        return ''
    if not isinstance(args, dict):
        return ''
    token = uuid4().hex
    record = manager.b._view
    timer = QTimer(manager)
    timer.setSingleShot(True)

    def allowed():
        return (record is manager.b._view and session.get('token') == record.key
                and session.get('workspace') == record.workspace
                and manager.b.database.enabled_for(record)
                and any(t['widget'] == 'database' and t['name'] == 'widget_database'
                        for t in manager.widget_tools.active(record)))

    finished = False

    def reply(result=None, error=None):
        nonlocal finished
        if finished:
            return
        finished = True
        timer.stop()
        timer.deleteLater()
        if not allowed():
            error = 'Database is disabled or the active chat has changed.'
        value = {'ok': False, 'error': str(error)} if error else {'ok': True, 'result': result}
        if len(json.dumps(value, ensure_ascii=False).encode('utf8')) > 524288:
            value = {'ok': False, 'error': 'Result exceeds 512 KiB. Reduce limit or inspect a single item.'}
        manager.response.emit(token, value)

    def invoke():
        if not allowed():
            reply(error='Chat changed')
            return
        try:
            execute(manager, args, reply, active=lambda: not finished and allowed())
        except (ValueError, OSError, RuntimeError, TypeError, KeyError) as exc:
            reply(error=exc)

    # The tool and widgets.call register their response handlers after call_for returns.
    timer.timeout.connect(lambda: reply(error='Timed out. Check state before retrying a write.'))
    timer.start(timeout_ms)
    QTimer.singleShot(0, manager, invoke)
    return token


def _page(rows, args):
    offset, limit = args.get('offset', 0), args.get('limit', 30)
    if type(offset) is not int or type(limit) is not int or offset < 0 or not 1 <= limit <= 100:
        raise ValueError('Expected offset >= 0 and limit between 1 and 100.')
    return dict(total=len(rows), offset=offset, items=rows[offset:offset + limit])


def _file(db, value, extensions):
    if not isinstance(value, str) or not value:
        raise ValueError('Provide a file in the current workspace.')
    root, _ = db._knowledge_workspace()
    path = (root / value).resolve(strict=True)
    if (not path.is_relative_to(root) or path.is_relative_to(db.private_root.resolve())
            or path.suffix.lower() not in extensions or not path.is_file()):
        raise ValueError('Expected a supported source file in the current workspace.')
    return str(path)


def _library(db, scopes, args):
    items, pending = [], []
    for scope, key in scopes.items():
        if not key:
            continue
        groups = {'table': db.sourcesFor(scope, key)}
        if db.supportsDocuments:
            groups['document'] = db.documentsFor(scope, key)
        if db.supportsKnowledge:
            groups['rule'] = db.rulesFor(scope, key)
            groups['description'] = db.descriptionsFor(scope, key, '')
        if (scope, key) in db._pending or (scope, key) in db._knowledge_pending:
            pending.append(scope)
        for kind, rows in groups.items():
            if args.get('kind') and args['kind'] != kind:
                continue
            for row in rows:
                uid = row.get('source_id') if kind == 'table' else row.get('id') or row.get('document_id') or row.get('doc_id')
                if args.get('id') and args['id'] != uid:
                    continue
                item = dict(scope=scope, kind=kind, id=uid)
                fields = ('name', 'filename', 'display_name', 'title', 'state', 'progress', 'pending_rebuild',
                          'enabled', 'logical_source_id', 'table_name', 'column_name', 'rule_key')
                if kind in ('description', 'rule'):
                    fields += ('content', 'triggers')
                if args.get('id'):
                    fields += ('tables', 'warnings')
                item.update({k: row[k] for k in fields if k in row})
                items.append(item)
    return dict(_page(items, args), loading=pending)


def execute(manager, args, reply, *, active=lambda: True):
    """Always resolve scope IDs from the active chat, never from model input."""
    db = manager.b.database
    record = manager.b._view
    if set(args) - {'action', 'id', 'scope', 'kind', 'path', 'section', 'confirm', 'payload', 'offset', 'limit'}:
        raise ValueError('Unexpected Database parameter.')
    action = args['action']
    scope = args.get('scope', 'session')
    keys = {'session': db.sessionId, 'project': db.workspaceScopeId, 'global': 'global'}
    if scope not in keys or (scope == 'project' and not keys[scope]):
        raise ValueError('Unsupported Database scope.')
    key = keys[scope]
    uid = args.get('id', '')
    kind = args.get('kind', '')
    if not isinstance(uid, str) or uid in ('.', '..') or '/' in uid or '\\' in uid:
        raise ValueError('Invalid resource id.')
    if action == 'status':
        return reply(dict(status=db.status, documents=db.supportsDocuments, knowledge=db.supportsKnowledge,
                          preview=db.supportsKnowledgePreview, needs_restart=db.engineVersionMismatch))
    if action == 'show':
        section = args.get('section', 'library')
        if section not in ('library', 'history', 'settings') or not manager.openPage('database'):
            raise ValueError('Cannot open the Database panel.')
        db.viewRequested.emit(section, uid)
        return reply(dict(section=section))
    if action in ('library', 'refresh'):
        scopes = {scope: key} if 'scope' in args else keys
        if action == 'refresh':
            for name, owner in scopes.items():
                if owner:
                    db.refreshSources(name, owner)
        return reply(_library(db, scopes, args))
    export_action = action in ('copy_sql', 'open_csv', 'reveal_csv')
    if (export_action or action in ('history', 'clear_history', 'dismiss')) and scope != 'session':
        raise ValueError('History is scoped to the current chat.')
    if action == 'history' or export_action:
        if export_action and not uid:
            raise ValueError('Supply the run_id of a query.')
        path = db._trace_path(record)
        epoch = getattr(record, 'database_history_epoch', 0)

        def read():
            rows = db._reconcile(db._traces(path), db._read_history(key))
            if uid:
                rows = [row for row in rows if row.get('run_id') == uid]
            else:
                rows = [{k: row[k] for k in ('run_id', 'question', 'timestamp', 'status', 'row_count',
                                             'duration_ms', 'mode', 'proposal_state') if k in row} for row in rows]
            return _page(rows, args)

        def read_done(result, error):
            if epoch != getattr(record, 'database_history_epoch', 0):
                return reply(error='History was cleared.')
            if error or not export_action:
                return reply(result, error)
            if not active() or not result['items']:
                return reply(error='Query unavailable in the current chat.')
            row = result['items'][0]
            if action == 'copy_sql':
                if not row.get('sql'):
                    return reply(error='This query has no SQL.')
                db.copySql(row['sql'])
                return reply(dict(copied=True))
            try:
                workspace = Path(record.workspace or db.b.store.default_workspace).resolve()
                csv = Path(row.get('csv_path') or row.get('csv') or '').resolve(strict=True)
                if (not key or not csv.is_file() or csv.suffix.lower() != '.csv'
                        or not csv.is_relative_to(workspace / 'exports' / key)):
                    return reply(error='No CSV export found for this query.')
                if action == 'reveal_csv':
                    from .plugin_file_actions import reveal_file
                    if not reveal_file(csv):
                        return reply(error='Unable to reveal the CSV file.')
                elif manager.openPage('database'):
                    db.viewRequested.emit('csv', str(csv))
                else:
                    return reply(error='Cannot open the Database panel.')
            except (ValueError, OSError, RuntimeError, TypeError) as exc:
                return reply(error=exc)
            reply(dict(opened=True))
        return db._submit(read, read_done)
    if action == 'reveal':
        if not uid or not db.revealSource(scope, key, kind, uid):
            raise ValueError('Original file unavailable.')
        return reply(dict(revealed=True))
    if action in ('delete', 'replace', 'clear_history', 'commit', 'accept', 'update') and args.get('confirm') is not True:
        raise ValueError('Obtain user approval first, then set confirm=true.')
    if action == 'clear_history':
        if not db.clearHistory():
            raise ValueError('Could not clear query history.')
        return reply(dict(cleared=True))
    if db.engineVersionMismatch:
        raise ValueError('Restart Umeko to use the updated engine.')
    payload = args.get('payload', {})
    if not isinstance(payload, dict):
        raise ValueError('payload must be an object.')
    if action in ('preview', 'preview_status', 'commit', 'cancel'):
        if not db.supportsKnowledgePreview:
            raise ValueError('Knowledge import requires an updated Database engine.')
        state = db.knowledgePreview
        if action == 'preview':
            if kind not in ('rule', 'description') or state.get('visible'):
                raise ValueError('Specify rule or description and close any active preview first.')
            path = _file(db, args.get('path'), RULE_SUFFIXES if kind == 'rule' else DESCRIPTION_SUFFIXES)
            db.startKnowledgePreview(kind + 's', scope, key, path, payload.get('logical_source_id'),
                                     payload.get('force_model_conversion') is True)
        elif not key or state.get('scope') != scope or state.get('scope_id') != key:
            raise ValueError('No preview in this scope.')
        elif action != 'preview_status':
            if (not state.get('visible') or state.get('submitting') or not uid
                    or uid != (state.get('preview_id') or state.get('preview_token'))):
                raise ValueError('Preview ID is no longer active.')
            if action == 'cancel':
                db.cancelKnowledgePreview(scope, key, state.get('preview_id') or '')
            else:
                items = payload.get('items', state.get('items'))
                if (state.get('status') != 'ready' or not state.get('preview_id')
                        or not isinstance(items, list) or not items or not all(isinstance(item, dict) for item in items)):
                    raise ValueError('Preview must be ready and contain items.')
                if state.get('kind') == 'descriptions' and any(not i.get('logical_source_id') for i in items):
                    raise ValueError('Specify a logical_source_id for every description.')
                db.commitKnowledgePreview(scope, key, uid, items, state.get('commit_id') or '')
        state = db.knowledgePreview
        return reply({k: state[k] for k in ('preview_id', 'preview_token', 'status', 'kind', 'items',
                                           'error', 'warnings', 'submitting') if k in state})

    def completed(result):
        if action == 'accept':
            db._set_proposal_state(record, uid, kind, 'accepted')
        reply(result or dict(applied=True))

    if action in ('accept', 'dismiss'):
        row = db._proposal_trace(uid)
        proposal = row.get(kind + '_proposal')
        if (kind not in ('rule', 'description') or not uid or not proposal
                or (row.get('proposal_state') or {}).get(kind)):
            raise ValueError('No pending proposal for this run.')
        if action == 'dismiss':
            db.dismissProposal(uid, kind)
            return reply(dict(dismissed=True))
        payload = {**proposal, **payload}
        if kind == 'description':
            payload.update(logical_source_id=db.proposalSource(uid, payload, row),
                           table_name=payload.get('table_name') or payload.get('table'),
                           column_name='' if payload.get('kind') == 'table' else payload.get('column_name') or payload.get('column') or '')
        payload['content'] = payload.get('content') or payload.get('desc') or payload.get('description')
    if action not in ('add', 'rebuild', 'update', 'replace', 'delete', 'accept'):
        raise ValueError('Unknown Database action.')
    if action not in ('add', 'accept') and (not uid or not key):
        raise ValueError('Provide an existing item id and its scope.')
    if kind == 'table' and action in ('add', 'rebuild', 'delete'):
        value = _file(db, args.get('path'), TABLE_SUFFIXES) if action == 'add' else uid
        return db.mutate(action, scope, key, value, completion=reply)
    if kind == 'document' and action in ('add', 'replace', 'delete') and db.supportsDocuments:
        if action != 'delete':
            path = _file(db, args.get('path'), DOCUMENT_SUFFIXES)
            payload = {'path': path, 'logical_source_id': payload.get('logical_source_id')}
    elif kind in ('rule', 'description') and action in ('add', 'accept', 'update', 'delete') and db.supportsKnowledge:
        if 'items' in payload:
            raise ValueError('Use preview and commit to import multiple items.')
        if action != 'delete' and (not str(payload.get('content') or '').strip()
                or (kind == 'rule' and not str(payload.get('title') or '').strip())):
            raise ValueError('Provide content and a title for rules.')
    else:
        raise ValueError('Unsupported action or engine capability. Check status and widgets.docs.')
    db.write_material(scope, key, kind, '' if action in ('add', 'accept') else uid,
                      None if action == 'delete' else payload, completed, lambda e: reply(error=e))
