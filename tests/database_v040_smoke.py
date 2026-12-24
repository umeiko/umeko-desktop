"""Opt-in Windows integration. Set RUBIK_V040_EXE and RUBIK_WEIGHTS."""
import base64
import json
import os
import re
import secrets
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer
from app.database import DatabaseManager, DatabaseRequestError
from app.local_capabilities import request_assets
from functools import partial
from test_database import DatabaseManagerTests


def fixtures(root):
    with zipfile.ZipFile(root / 'travel.docx', 'w') as z:
        z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   '<w:body><w:p><w:r><w:t>Travel allowance approved for employees in 2026 is 1200 dollars.</w:t>'
                   '</w:r></w:p></w:body></w:document>')
    for name, stream in [('guide', 'BT /F1 16 Tf 30 500 Td (Travel reimbursement guide 2026) Tj ET'),
                         ('scan', '0 0 50 50 re f')]:
        pdf = b'%PDF-1.4\n'
        offsets = []
        for obj in ['<< /Type /Catalog /Pages 2 0 R >>', '<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
                    '<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
                    '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
                    f'<< /Length {len(stream)} >>\nstream\n{stream}\nendstream']:
            offsets.append(len(pdf))
            pdf += f'{len(offsets)} 0 obj\n{obj}\nendobj\n'.encode()
        pos = len(pdf)
        pdf += b'xref\n0 6\n0000000000 65535 f \n'
        for offset in offsets:
            pdf += f'{offset:010d} 00000 n \n'.encode()
        pdf += f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{pos}\n%%EOF\n'.encode()
        (root / (name + '.pdf')).write_bytes(pdf)
    (root / 'rules.json').write_text(json.dumps([dict(title='travel', content='Include travel allowance')]))


class Chat(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        self.server.calls += 1
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if getattr(self.server, 'convert', False):
            rules = [dict(title='limit', display_title='Allowance', desc='The maximum is 1200 dollars.',
                          tags=[], triggers=[], scope='global', example='')]
            delta = dict(role='assistant', content=json.dumps(rules))
            event = dict(id='chatcmpl-preview', model='offline', object='chat.completion.chunk',
                         choices=[dict(index=0, delta=delta, finish_reason='stop')])
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            self.wfile.write(f'data: {json.dumps(event)}\n\ndata: [DONE]\n\n'.encode())
            return
        msgs = req['messages']
        count = sum(len(m.get('tool_calls', [])) for m in msgs)
        if any(t['function']['name'] == 'ping' for t in req.get('tools', [])):
            name, args = 'ping', dict(ok=True)
        elif count == 0:
            name, args = 'search_documents', dict(query='travel allowance')
        elif count == 1:
            name, args = 'read_document', dict(doc_id=self.server.doc)
        else:
            chunk = re.search(r'"chunk_id"\s*:\s*"([^"]+)"', msgs[-1]['content'])
            name, args = 'finish', dict(answer_markdown='1200 dollars [1]', referenced_rule_ids=[self.server.rule],
                                        citations=[dict(number=1, doc_id=self.server.doc,
                                                        chunk_id=chunk[1] if chunk else '', quote='1200 dollars')])
        tool = dict(index=0, id=f'call_{count}', type='function', function=dict(name=name, arguments=json.dumps(args)))
        self.send_response(200)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        for delta, reason in [(dict(role='assistant', tool_calls=[tool]), None), ({}, 'tool_calls')]:
            event = dict(id='chatcmpl-test', model='offline', object='chat.completion.chunk',
                         choices=[dict(index=0, delta=delta, finish_reason=reason)])
            self.wfile.write(f'data: {json.dumps(event)}\n\n'.encode())
        self.wfile.write(b'data: [DONE]\n\n')


def exercise(db, root, chat, key, workdir, workspace):
    daemon = db.daemon
    assert db.supportsDocuments and not daemon.live()
    assert key not in daemon.active_tokens
    base = '/admin/sessions/' + key

    def admin(method, suffix, **body):
        return db._admin_work('session', key, method, base + suffix, body, timeout=180, workdir=workdir, workspace=workspace)

    uploaded = db.upload_documents_for_turn(key, [
        dict(path=str(root / 'travel.docx'), databaseUsage='library'),
        dict(path=str(root / 'guide.pdf'), databaseUsage='turn_ref')], workdir, workspace)
    names = [name for _, name in uploaded]
    assert names == ['travel.docx', 'guide.pdf']
    assert db.supportsKnowledgePreview and not db.engineVersionMismatch, daemon.health_info
    preview = admin('POST', '/knowledge/convert-preview', path=str(root / 'rules.json'), kind='rules')
    assert preview['status'] == 'ready' and preview['items'] and chat.calls == 0
    admin('DELETE', '/knowledge/previews/' + preview['preview_id'])
    assert key not in daemon.active_tokens
    print('cold + live handshake, fresh session upload + preview before activation OK')
    token = secrets.token_urlsafe(32)
    exports = root / 'exports'
    exports.mkdir(exist_ok=True)
    daemon.activate(*db._engine_paths(), key, ('test', token, exports, []))
    library = admin('GET', '/library')['documents']
    chat.doc = next(doc['id'] for doc in library if doc['display_name'] == names[0])
    pdf = next(doc['id'] for doc in library if doc['display_name'] == names[1])
    assert [doc_id for doc_id, _ in uploaded] == [chat.doc, pdf]
    assert (key, pdf) in daemon.ephemeral
    try:
        admin('POST', '/documents', path=str(root / 'scan.pdf'))
    except DatabaseRequestError as e:
        assert e.code == 'pdf_no_extractable_text', e.payload
    else:
        raise AssertionError('image-only PDF accepted')
    print('DOCX + PDF + pdf_no_extractable_text OK')
    chat.rule = admin('POST', '/rules', title='currency', content='Include amount')['id']
    rule = '/rules/' + chat.rule
    admin('PUT', rule, title='currency', content='Include amount in dollars')
    assert any(r['id'] == chat.rule for r in admin('GET', '/rules')['rules'])
    assert chat.calls == 0
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/json, text/event-stream',
               'MCP-Protocol-Version': '2025-03-26', 'X-Rubik-Call-Id': uuid4().hex}
    for k, v in dict(URL=f'http://127.0.0.1:{chat.server_port}/v1', KEY='offline', MODEL='offline').items():
        headers['X-Rubik-' + k] = base64.b64encode(v.encode()).decode()
    result = daemon.request('POST', '/mcp', dict(jsonrpc='2.0', id=1, method='tools/call',
                            params=dict(name='ask', arguments=dict(question='What is the travel allowance?'))),
                            timeout=180, headers=headers)
    history = admin('GET', '/history?limit=50&offset=0')['items']
    assert history, str(result)[:600]
    row = history[0]
    assert row['mode'] == 'documents' and row['citations'][0]['verbatim'] and row['applied_rules'], row
    admin('DELETE', rule)
    daemon.cleanup_documents(key)
    assert [d['id'] for d in admin('GET', '/library')['documents']] == [chat.doc]
    print('rule CRUD + real ask + history v2 + ephemeral cleanup OK')
    return row


def host_preview(db, root, chat):
    loop = QEventLoop()
    def wait(signal, predicate):
        def changed():
            if predicate():
                loop.quit()
        signal.connect(changed)
        try:
            QTimer.singleShot(15000, loop.quit)
            if not predicate():
                loop.exec()
            assert predicate(), (db.knowledgePreview, db.b.toast.emit.call_args)
        finally:
            signal.disconnect(changed)

    count = chat.calls
    db.startKnowledgePreview('rules', 'session', db.sessionId, str(root / 'rules.json'))
    wait(db.knowledgePreviewChanged, lambda: db.knowledgePreview.get('status') == 'ready')
    preview = db.knowledgePreview
    assert not db._preview_grants
    db.commitKnowledgePreview('session', db.sessionId, preview['preview_id'], preview['items'], preview['commit_id'])
    wait(db.knowledgeChanged, lambda: any(rule['title'] == 'travel' for rule in db.rulesFor('session', db.sessionId)))
    assert count == chat.calls
    print('Qt host standard preview + commit + refresh without model OK')
    db.b.private_server.port = chat.server_port
    db.b._view.model, db.b._view.provider = 'offline', 'loopback'
    chat.convert = True
    path = root / 'nonstandard.json'
    path.write_text(json.dumps(dict(note='The maximum is 1200 dollars.')))
    db.startKnowledgePreview('rules', 'session', db.sessionId, str(path))
    wait(db.knowledgePreviewChanged, lambda: db.knowledgePreview.get('status') == 'needs_model_conversion')
    assert db.knowledgePreview['can_convert_with_model'] and count == chat.calls
    db.startKnowledgePreview('rules', 'session', db.sessionId, str(path), None, True)
    wait(db.knowledgePreviewChanged, lambda: db.knowledgePreview.get('status') in ('ready', 'failed'))
    assert db.knowledgePreview.get('items') and chat.calls > count, db.knowledgePreview
    assert not db._preview_grants and not db._build_grants
    db.cancelKnowledgePreview('session', db.sessionId, db.knowledgePreview['preview_id'])
    print('confirmed conversion via loopback + grant release OK')


if __name__ == '__main__':
    app = QCoreApplication([])
    with tempfile.TemporaryDirectory() as directory, ThreadingHTTPServer(('127.0.0.1', 0), Chat) as chat:
        root = Path(directory)
        fixtures(root)
        chat.calls = 0
        threading.Thread(target=chat.serve_forever, daemon=True).start()
        case = DatabaseManagerTests()
        backend = case.make_backend(root)
        backend.localCapabilities.paths.side_effect = lambda _: dict(engine=os.environ['RUBIK_V040_EXE'],
                                                                      weights=os.environ.get('UMEKO_BGE_WEIGHTS') or os.environ['RUBIK_WEIGHTS'])
        backend.localCapabilities._request = partial(request_assets, Path(__file__).resolve().parents[1])
        db = DatabaseManager(backend)
        try:
            backend._view.workspace = str(root / 'workspace')
            key = db._key(backend._view, True)
            row = db.daemon.worker.submit(exercise, db, root, chat, key, *db._knowledge_workspace(backend._view)).result()
            host_preview(db, root, chat)
            db.retire_daemon()
            assert not db.daemon.live()
            db._capture(backend._view, dict(id='call_docs', result=row, args=dict(question=row['question'])))
            assert db._traces(db._trace_path(backend._view))[0]['citations'] == row['citations']
            assert len(db.documentsFor('session', db.sessionId)) == 1
            print('retirement + desktop trace + cold library OK')
        finally:
            db.close()
            chat.shutdown()
            case.doCleanups()
