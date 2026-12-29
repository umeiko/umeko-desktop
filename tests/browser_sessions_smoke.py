"""Switch real chat views mid-action while two embedded browsers use the same IDs."""
import itertools
import os
from pathlib import Path
import tempfile
import threading
from http.server import ThreadingHTTPServer
from time import monotonic
from unittest.mock import patch

from browser_control_ui_smoke import Fixture, create_application
from PySide6.QtCore import QCoreApplication, QEvent, QObject
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest


def smoke(url):
    app, engine, backend = create_application()
    window = engine.rootObjects()[0]
    window.resize(1250, 780)
    backend.dismissProviderWelcome()
    warnings = []
    engine.warnings.connect(lambda errors: warnings.extend(str(error) for error in errors))
    pane = window.findChild(QObject, 'webPane')
    first = backend._view
    first.id = 'session-a'
    second = backend._new_view(first.workspace)
    second.id = 'session-b'
    first.phase = second.phase = 'running'
    results = {}
    counts = {r.key: itertools.count() for r in [first, second]}

    def write(payload, owner=None):
        if payload['type'] == 'browser_response':
            key = (owner.key, payload['id'])
            assert key not in results
            results[key] = payload['result']
        else:
            assert payload['type'] != 'browser_revoke', payload
        return True

    def send(record, action, **params):
        key = str(next(counts[record.key]))
        backend._handle_pi_event(record, dict(type='browser_request', id=key, turn='same',
                                               params=dict(action=action, **params)))
        return record.key, key

    def read(key):
        deadline = monotonic() + 12
        while key not in results:
            assert monotonic() < deadline, (key, warnings)
            QTest.qWait(20)
        reply = results[key]
        assert reply['ok'], (key, reply)
        return reply

    def run(record, action, **params):
        return read(send(record, action, **params))

    def controls(record):
        data = run(record, 'snapshot', tabId='t1')
        return {row['name']: row['ref'] for row in data['elements']}

    try:
        with patch.object(backend, '_write_pi', side_effect=write):
            assert backend.webviewAvailable
            backend._handle_pi_event(first, {'type':'browser_granted'})
            assert run(first, 'open', url=url + '/')['tabId'] == 't1'
            first_host = pane.property('browser')
            first_view = first_host.property('current').property('item')
            refs = controls(first)
            # Go to B before the queued locate callback has dispatched the edit.
            edit = send(first, 'fill', tabId='t1', ref=refs['Search'], url=url+'/', text='Alpha')
            backend._activate(second)
            assert not pane.property('opened')
            backend._handle_pi_event(second, {'type':'browser_granted'})
            opening = send(second, 'open', url=url + '/next')
            read(edit)
            assert read(opening)['tabId'] == 't1'
            second_host = pane.property('browser')
            assert second_host is not first_host and not first_host.property('presented')
            assert first_view.mapToScene(first_view.boundingRect().topLeft()).x() >= window.width()
            other = controls(second)
            run(second, 'fill', tabId='t1', ref=other['Search'], url=url+'/next', text='Beta')
            a = send(first, 'click', tabId='t1', ref=refs['Apply'], url=url+'/')
            b = send(second, 'click', tabId='t1', ref=other['Apply'], url=url+'/next')
            assert a[1] == b[1]
            read(a)
            read(b)
            assert run(first, 'text', tabId='t1', selector='h1')['text'] == 'Alpha'
            assert run(second, 'text', tabId='t1', selector='h1')['text'] == 'Beta'
            prompt = window.findChild(QObject, 'promptInput')
            prompt.forceActiveFocus()
            image = QImage(run(first, 'screenshot', tabId='t1', selector='#swatch')['path'])
            assert not image.isNull() and image.pixelColor(5, 5).red() > 190 and image.pixelColor(5, 5).green() < 100
            width = pane.width()
            run(first, 'resize', tabId='t1', width='max')
            assert pane.width() == width and pane.property('pageUrl') == url + '/next'
            assert run(first, 'open', url=url+'/other')['tabId'] == 't2'
            assert second_host.property('count') == 1
            run(first, 'switch', tabId='t1')
            assert prompt.hasActiveFocus()
            for record, host, title in [(first, first_host, 'Alpha'), (second, second_host, 'Beta'),
                                        (first, first_host, 'Alpha')]:
                backend._activate(record)
                assert pane.property('opened') and pane.property('browser') is host
                assert run(record, 'text', tabId='t1', selector='h1')['text'] == title
            assert first_host.property('current').property('item') is first_view
            backend._handle_pi_event(first, {'type':'browser_end'})
            assert not first_host.property('controlActive') and second_host.property('controlActive')
            assert run(second, 'text', tabId='t1', selector='h1')['text'] == 'Beta'
            backend._handle_pi_event(second, {'type':'browser_end'})
            # A previously approved chat can also make its first request
            # while in the background, without opening the selected panel.
            backend.browserSessions.release(second.key)
            assert run(second, 'open', url=url+'/next')['title'] == 'Second'
            assert pane.property('browser') is first_host and pane.property('pageUrl') == url + '/'
            backend._handle_pi_event(second, {'type':'browser_end'})
            first.phase = second.phase = 'idle'
            assert backend.setSessionCacheSize(0)
            assert second.key not in backend.browserSessions._channels
            assert pane.property('browser') is first_host
            QTest.qWait(200)
            assert not warnings, warnings
            print('PASS concurrent WebView sessions, in-flight edit, background capture, focus, resize and restore')
    finally:
        first.phase = second.phase = 'idle'
        backend.close()
        engine.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='umeko-browser-sessions-') as base:
        os.environ.update(UMEKO_DATA_DIR=base, PI_CODING_AGENT_DIR=str(Path(base) / 'agent'))
        with ThreadingHTTPServer(('127.0.0.1', 0), Fixture) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                smoke(f'http://127.0.0.1:{server.server_port}')
            finally:
                server.shutdown()
