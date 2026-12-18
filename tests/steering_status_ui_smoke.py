"""Real Pi + gated local SSE provider -> backend actions -> actual QML task footer.

The gates, bridge events and provider requests decide when actions occur. Timeouts
only bound a failed test; elapsed time never decides whether a status is correct.
No user input, native notices, external credentials or user's profile are used.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from socketserver import TCPServer
import sys
import tempfile
import threading
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QUICK_BACKEND'] = 'software'
os.environ['UMEKO_LANGUAGE'] = 'en'


class GatedProvider:
    """Each request starts a real SSE draft, then waits for its explicit gate."""
    def __init__(self):
        self.requests = []
        self.errors = []
        self.closed = threading.Event()
        self.scenario = ''
        owner = self

        class Server(ThreadingHTTPServer):
            daemon_threads = True

            def server_bind(self):
                TCPServer.server_bind(self)
                self.server_name = 'localhost'
                self.server_port = self.server_address[1]

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                request = {'scenario': owner.scenario, 'body': body,
                           'release': threading.Event(), 'streamed': threading.Event(),
                           'finished': threading.Event()}
                owner.requests.append(request)
                try:
                    # Error response waits until the test has observed the real
                    # resumed user_start, rather than racing its HTTP response.
                    if owner.scenario == 'error' and len(owner.current()) == 2:
                        request['streamed'].set()
                        if not request['release'].wait(45):
                            raise AssertionError('Error response gate was not released')
                        raw = json.dumps({'error': {'message': 'STEERING_FIXTURE_ERROR',
                                                   'type': 'BadRequestError', 'code': 400}}).encode()
                        self.send_response(400)
                        self.send_header('Content-Type', 'application/json')
                        self.send_header('Content-Length', str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                        return
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/event-stream')
                    self.end_headers()

                    def emit(delta, finish=None):
                        chunk = {'id': 'steering-fixture', 'object': 'chat.completion.chunk',
                                 'created': 1, 'model': 'test-model', 'choices': [
                                     {'index': 0, 'delta': delta, 'finish_reason': finish}]}
                        self.wfile.write(('data: ' + json.dumps(chunk) + '\n\n').encode())
                        self.wfile.flush()

                    emit({'role': 'assistant'})
                    if owner.scenario.startswith('tool-args') and len(owner.current()) == 1:
                        calls = [('read', '{"path":"fixture', '.txt"}')]
                        if owner.scenario == 'tool-args-parallel':
                            calls = [
                                ('edit', '{"path":"fixture.txt","edits":[{"oldText":"TOOL_ARGUMENTS_FIXTURE_READ_ONCE","newText":"PARALLEL', '_EDIT_DONE"}]}'),
                                ('bash', '{"command":"printf', ' PARALLEL_BASH_DONE"}'),
                            ]
                        emit({'tool_calls': [{'index': index, 'id': 'call_fixture_' + name, 'type': 'function',
                              'function': {'name': name, 'arguments': initial}}
                              for index, (name, initial, _) in enumerate(calls)]})
                        for index in reversed(range(len(calls))):
                            emit({'tool_calls': [{'index': index, 'function': {'arguments': calls[index][2][:1]}}]})
                        request['streamed'].set()
                        if not request['release'].wait(45):
                            raise AssertionError('Tool-argument gate was not released')
                        if owner.closed.is_set() or owner.scenario == 'tool-args-stop':
                            return
                        emit({'tool_calls': [{'index': index, 'function': {'arguments': rest[1:]}}
                              for index, (_, _, rest) in enumerate(calls)]})
                        emit({}, 'tool_calls')
                        self.wfile.write(b'data: [DONE]\n\n')
                        self.wfile.flush()
                        return
                    emit({'content': 'STREAMING_' + owner.scenario + '_' + str(len(owner.current()))})
                    request['streamed'].set()
                    if not request['release'].wait(45):
                        raise AssertionError('SSE completion gate was not released')
                    if owner.closed.is_set():
                        return
                    emit({'content': ' FIXTURE_COMPLETE'})
                    emit({}, 'stop')
                    self.wfile.write(b'data: [DONE]\n\n')
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    # Native Pi intentionally disconnects interrupted requests.
                    pass
                except Exception as error:
                    owner.errors.append(repr(error))
                finally:
                    request['finished'].set()

        self.server = Server(('127.0.0.1', 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def current(self):
        return [request for request in self.requests if request['scenario'] == self.scenario]

    def close(self):
        self.closed.set()
        for request in self.requests:
            request['release'].set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--record', type=Path)
    scenarios = ['normal', 'queued', 'stop', 'error', 'consecutive', 'tool-args', 'tool-args-stop', 'tool-args-parallel']
    parser.add_argument('--scenario', action='append', choices=scenarios)
    parser.add_argument('--tool-args-screenshot', type=Path)
    args = parser.parse_args()
    from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal, Slot

    class QuietTray(QObject):
        quitRequested = Signal()
        notificationRequested = Signal(str)
        remindersRequested = Signal()

        def __init__(self, window, icon, parent):
            super().__init__(parent)
            self.tray = None

        def set_language(self, *_): pass
        def restore(self): pass

    class QuietNotifications(QObject):
        activated = Signal(str)
        reminderActivated = Signal(str)
        morningActivated = Signal()

        def post(self, *args):
            pass

        def reminders_due(self, items):
            pass

        def __init__(self, window, tray, root, parent): super().__init__(parent)

        @Slot(str, str, bool, bool)
        def task_finished(self, *_): pass

    provider = GatedProvider()
    samples, results, violations = [], {}, []
    app = engine = backend = window = None
    active = {'scenario': ''}
    with tempfile.TemporaryDirectory(prefix='umeko-steering-status-') as sandbox, ExitStack() as mocks:
        sandbox = Path(sandbox)
        os.environ['UMEKO_DATA_DIR'] = str(sandbox / 'profile')
        os.environ['PI_CODING_AGENT_DIR'] = str(sandbox / 'agent')
        from app.storage import Store
        from main import create_application
        import app.pi_sessions as pi_sessions
        import app.pi_runtime as pi_runtime
        seed = Store()
        seed.data['desktop']['composerSuggestions'] = False
        seed.data['agent']['agentDir'] = str(sandbox / 'agent')
        seed.data['agent']['safeMode'] = True
        seed.data['workspace'] = str(sandbox / 'workspace')
        (sandbox / 'workspace').mkdir()
        (sandbox / 'workspace' / 'fixture.txt').write_text('TOOL_ARGUMENTS_FIXTURE_READ_ONCE\n', encoding='utf-8')
        seed.data['providers'] = [{'id': 'test-provider', 'name': 'Test provider', 'api': 'openai',
            'baseUrl': f'http://127.0.0.1:{provider.server.server_port}/v1', 'key': 'fixture-only-key',
            'proxy': {'mode': 'direct'}, 'models': [{'upstream': 'test-model', 'alias': 'test-model'}]}]
        seed.data['selectedProvider'], seed.data['selectedModel'] = 'test-provider', 'test-model'
        seed.save()
        mocks.enter_context(patch('app.tray.TrayController', QuietTray))
        mocks.enter_context(patch('app.notifications.TaskNotifications', QuietNotifications))
        mocks.enter_context(patch('app.controller.Controller.loadNativeIndex', lambda self: None))
        mocks.enter_context(patch('app.desktop_plugins.DesktopPlugins.start', lambda *_: None))
        observer = sandbox / 'observe-pi.mjs'
        release = ROOT / 'runtime/releases' / pi_runtime.RELEASE_NAME
        native_module = release / 'node_modules/@earendil-works/pi-coding-agent/dist/core/agent-session.js'
        writer_module = release / 'desktop-output.mjs'
        observer.write_text('''const {AgentSession} = await import(''' + json.dumps(native_module.as_uri()) + ''');
const {desktopEventWriter} = await import(''' + json.dumps(writer_module.as_uri()) + ''');
const emit = desktopEventWriter();
const original = AgentSession.prototype._emit;
AgentSession.prototype._emit = function(event) {
  if (['agent_start','turn_start','turn_end','message_start','message_end','agent_end'].includes(event.type))
    emit({type:'pi_event', event:event.type,
      role:event.message?.role, stopReason:event.message?.stopReason});
  return original.call(this, event);
};
''', encoding='utf-8')
        original_overrides = pi_sessions.npm_overrides
        node_options = os.environ.get('NODE_OPTIONS', '') + ' --import=' + observer.as_uri()
        mocks.enter_context(patch.object(pi_sessions, 'npm_overrides',
            lambda agent: {**original_overrides(agent), 'NODE_OPTIONS': node_options}))
        # The Windows task runner supplies a preload that hides Node's own child
        # processes. Preserve it in this fixture's Pi child after the normal
        # production environment scrub, without changing the product adapter.
        if os.name == 'nt' and os.environ.get('NODE_OPTIONS'):
            options = os.environ['NODE_OPTIONS']
            original_environment = pi_runtime.node_environment
            mocks.enter_context(patch.object(pi_runtime, 'node_environment',
                lambda values=None: {**original_environment(values), 'NODE_OPTIONS': options}))
        try:
            app, engine, backend = create_application()
            assert engine.rootObjects(), 'Actual Main.qml did not load'
            window = engine.rootObjects()[0]
            window.setProperty('page', 'chat')
            warnings = []
            engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))

            def find(name, root=None):
                pending = [root or window.contentItem()]
                while pending:
                    item = pending.pop()
                    if item.objectName() == name and item.isVisible():
                        return item
                    pending.extend(item.childItems())
                return None

            preparing_events = []
            handoff_counts = []

            def snapshot(source, event=None):
                # This is the conversation footer TaskStatus and its rendered
                # Text child, not backend.turnStatus or a fixture-created item.
                status = find('turnStatus')
                text = find('taskStatusText', status) if status is not None else None
                composer = find('composerTaskStatus')
                composer_text = find('taskStatusText', composer) if composer is not None else None
                row = {'index': len(samples), 'scenario': active['scenario'], 'source': source,
                       'footerState': status.property('state') if status is not None else None,
                       'footerText': text.property('text') if text is not None else None,
                       'footerVisible': status.isVisible() if status is not None else False,
                       'composerState': composer.property('state') if composer is not None else None,
                       'composerText': composer_text.property('text') if composer_text is not None else None,
                       'composerVisible': composer.isVisible() if composer is not None else False,
                       'phase': backend._view.phase, 'cancelled': backend._view.cancelled}
                if event is not None:
                    row['event'] = {key: event[key] for key in ('type', 'event', 'role', 'stopReason', 'text', 'error') if key in event}
                samples.append(row)
                return row

            def on_event(record, event):
                if record is backend._view:
                    snapshot('pi' if event.get('type') == 'pi_event' else 'bridge', event)
                    if event.get('type') == 'tool_args_preparing':
                        preparing_events.append(dict(event))
                    if event.get('type') == 'tool' and event.get('state') == 'running' and active['scenario'] == 'tool-args-parallel':
                        batch = next((step['tools'] for row in reversed(backend.messageModel.rows)
                                      for step in row.get('activity', ()) if step['kind'] == 'tools'
                                      and any(tool.get('id') == event['id'] for tool in step['tools'])), ())
                        settled = sum(tool.get('state') != 'preparing' for tool in batch)
                        pending = next((tool for tool in batch if tool.get('state') == 'preparing'), {})
                        handoff_counts.append((settled, len(pending.get('calls', ())), pending.get('handoff')))

            backend._pool.event.connect(on_event)
            loop = QEventLoop()

            def until(predicate, label, seconds=45):
                deadline = time.monotonic() + seconds
                while not predicate():
                    assert time.monotonic() < deadline, (label, samples[-8:], provider.errors)
                    assert not provider.errors, provider.errors
                    # Event-loop pumping is not a timing assertion or a release
                    # condition. Every transition below waits on a real event.
                    QTimer.singleShot(10, loop.quit)
                    loop.exec()

            def event_seen(kind, **fields):
                return any(row['scenario'] == active['scenario'] and row.get('event', {}).get('type') == kind
                           and all(row['event'].get(key) == value for key, value in fields.items()) for row in samples)

            def streamed(number):
                return len(provider.current()) >= number and provider.current()[number - 1]['streamed'].is_set()

            def release(number):
                snapshot('release-request-' + str(number))
                provider.current()[number - 1]['release'].set()

            def check_labels(row, state, label):
                for prefix in ('footer', 'composer'):
                    if (not row[prefix + 'Visible'] or row[prefix + 'State'] != state
                            or label not in str(row[prefix + 'Text'])):
                        violations.append(active['scenario'] + ': ' + prefix + ' label ' + str(row))

            for scenario in args.scenario or scenarios:
                active['scenario'] = provider.scenario = scenario
                backend.newSession()
                if scenario.startswith('tool-args'):
                    preparing_events.clear()
                    handoff_counts.clear()
                assert backend.send('INITIAL_' + scenario), 'Initial backend.send was rejected'
                snapshot('action-send')
                if scenario.startswith('tool-args'):
                    labels = ('Preparing 2 actions · Edit, Bash',) if scenario.endswith('parallel') else ('Preparing to read',)

                    def summary_contains(parts):
                        item = find('toolHistorySummary')
                        return item is not None and all(part in item.property('text') for part in parts)

                    until(lambda: streamed(1) and summary_contains(labels), 'Named preparation reaches the chat timeline')
                    assert not summary_contains(('Preparing to edit', 'Preparing to use Bash')), 'Multiple tools share one batch summary'
                    check_labels(snapshot('partial-tool-arguments'), 'running', 'Running')
                    assert all(set(call) == {'id', 'name'} for event in preparing_events for call in event['tools'])
                    assert not find('toolHistoryArrow'), 'Preparing tools are not expandable'
                    assert not any(row.get('tools') for row in backend._view.messages), 'No preparation is stored as a tool call'
                    assert len(provider.current()) == 1
                    assert not event_seen('tool'), 'Incomplete arguments must not start a tool'
                    if scenario != 'tool-args-stop':
                        if args.tool_args_screenshot:
                            args.tool_args_screenshot.parent.mkdir(parents=True, exist_ok=True)
                            assert window.grabWindow().save(str(args.tool_args_screenshot))
                        release(1)
                        count = 2 if scenario.endswith('parallel') else 1
                        until(lambda: streamed(2) and not backend.turnStatus.get('toolArgsPreparing')
                              and summary_contains((f'Executed {count} actions',)), 'Actual tool history replaces preparation')
                        assert find('toolHistoryArrow') and not any(summary_contains((label,)) for label in labels)
                        replies = [message for message in provider.current()[1]['body']['messages']
                                   if message.get('role') == 'tool']
                        assert len(replies) == count, replies
                        if scenario.endswith('parallel'):
                            assert handoff_counts[:2] == [(1, 1, True), (2, 0, None)], handoff_counts
                            assert (sandbox / 'workspace' / 'fixture.txt').read_text(encoding='utf-8').strip() == 'PARALLEL_EDIT_DONE'
                            assert 'PARALLEL_BASH_DONE' in str(replies)
                        else:
                            assert 'TOOL_ARGUMENTS_FIXTURE_READ_ONCE' in str(replies[0]), replies
                        release(2)
                        until(lambda: event_seen('done') and not backend.busy, 'Tool turn completes')
                        check_labels(snapshot('tool-turn-terminal'), 'finished', 'Done')
                    else:
                        backend.stop()
                        assert not backend.turnStatus.get('toolArgsPreparing'), 'Stop must hide preparation immediately'
                        until(lambda: not summary_contains(labels), 'Stopped preparation disappears from the timeline')
                        release(1)
                        until(lambda: event_seen('done') and not backend.busy, 'Stopped tool draft terminates')
                        assert len(provider.current()) == 1 and not event_seen('tool')
                    results[scenario] = {'providerRequests': len(provider.current()), 'phaseEvents': preparing_events.copy()}
                    print('TOOL_ARGUMENTS_STATUS_RESULT ' + json.dumps({scenario: results[scenario]}), flush=True)
                    continue
                until(lambda: streamed(1) and event_seen('delta') and backend._view.phase == 'running'
                      and find('turnStatus') is not None, 'Initial real streaming draft')
                check_labels(snapshot('initial-stream-ready'), 'running', 'Running')
                if scenario == 'queued':
                    # Composer.handleEnter -> sendMessage() -> backend.send(),
                    # which sends a native follow-up while the desktop is busy.
                    queued_text = 'QUEUED_' + scenario
                    assert backend.send(queued_text), 'Busy backend.send was rejected'
                    snapshot('action-queue')
                    until(lambda: any(item.get('text') == queued_text and item.get('mode') == 'followUp'
                                      for item in backend._view.queue), 'Enter message entered follow-up queue')
                    check_labels(snapshot('queued-waiting'), 'running', 'Running')
                    assert len(provider.current()) == 1, 'Queued request started before the first stream was released'
                    assert not event_seen('user_start', text=queued_text), 'Queued user turn started before completion'
                    release(1)
                    until(lambda: event_seen('user_start', text=queued_text) and streamed(2)
                          and any(row['scenario'] == scenario and row.get('event', {}).get('type') == 'delta'
                                  and 'STREAMING_queued_2' in row['event'].get('text', '') for row in samples),
                          'Queued message started its own native turn')
                    check_labels(snapshot('queued-turn-streaming'), 'running', 'Running')
                    current = [row for row in samples if row['scenario'] == scenario]
                    first_end = next(row for row in current if row.get('event', {}).get('type') == 'message'
                                     and row['event'].get('role') == 'assistant' and row['event'].get('stopReason') == 'stop')
                    queued_start = next(row for row in current if row.get('event', {}).get('type') == 'user_start'
                                        and row['event'].get('text') == queued_text)
                    first_turn_end = next(row for row in current if row.get('event', {}).get('type') == 'pi_event'
                                          and row['event'].get('event') == 'turn_end')
                    assert first_end['index'] < first_turn_end['index'] < queued_start['index'], 'Queue overtook the first completed turn'
                    check_labels(first_end, 'running', 'Running')
                    release(2)
                    until(lambda: event_seen('done') and not backend.busy, 'Queued turn normal completion')
                    expected, label = 'finished', 'Done'
                elif scenario == 'stop':
                    backend.stop()
                    row = snapshot('action-stop')
                    if row['footerState'] != 'stopping' or 'Stopping' not in str(row['footerText']):
                        violations.append('stop action did not show Stopping: ' + str(row))
                    if row['composerState'] != 'stopping' or 'Stopping' not in str(row['composerText']):
                        violations.append('stop action composer did not show Stopping: ' + str(row))
                    until(lambda: event_seen('done') and not backend.busy, 'Explicit stop terminal')
                    release(1)
                    expected, label = 'stopped', 'Stopped'
                else:
                    assert backend.steer('STEER_ONE_' + scenario), 'backend.steer was rejected'
                    snapshot('action-steer-one')
                    until(lambda: event_seen('message', role='assistant', stopReason='aborted')
                          and event_seen('user_start', text='STEER_ONE_' + scenario) and streamed(2),
                          'Steering interrupted stream and resumed native Pi')
                    snapshot('first-steer-resumed')
                    release(1)
                    if scenario == 'consecutive':
                        until(lambda: any(row['scenario'] == scenario and row.get('event', {}).get('type') == 'delta'
                                          and 'STREAMING_consecutive_2' in row['event'].get('text', '') for row in samples),
                              'Second draft reached actual bridge')
                        assert backend.steer('STEER_TWO_' + scenario), 'Second backend.steer was rejected'
                        snapshot('action-steer-two')
                        until(lambda: event_seen('user_start', text='STEER_TWO_' + scenario) and streamed(3),
                              'Consecutive steering resumed native Pi')
                        snapshot('second-steer-resumed')
                        release(2)
                        release(3)
                    else:
                        release(2)
                    until(lambda: event_seen('done') and not backend.busy, 'Steering terminal')
                    expected, label = ('failed', 'Failed') if scenario == 'error' else ('finished', 'Done')
                terminal = snapshot('terminal')
                check_labels(terminal, expected, label)
                scenario_rows = [row for row in samples if row['scenario'] == scenario]
                states = list(dict.fromkeys(row['footerState'] for row in scenario_rows))
                composer_states = list(dict.fromkeys(row['composerState'] for row in scenario_rows))
                results[scenario] = {'expected': expected, 'actual': terminal['footerState'],
                                     'footerText': terminal['footerText'], 'states': states,
                                     'composerState': terminal['composerState'], 'composerText': terminal['composerText'],
                                     'composerStates': composer_states,
                                     'providerRequests': len(provider.current())}
                if scenario != 'stop' and any(state in ('stopping', 'stopped') for state in states):
                    violations.append(scenario + ': steering displayed cancellation ' + str(states))
                if scenario != 'stop' and any(state in ('stopping', 'stopped') for state in composer_states):
                    violations.append(scenario + ': composer displayed cancellation ' + str(composer_states))
                if not event_seen('pi_event', event='agent_end'):
                    violations.append(scenario + ': native Pi agent_end was not captured')
                if scenario != 'queued' and not event_seen('pi_event', event='message_end', role='assistant', stopReason='aborted'):
                    violations.append(scenario + ': native Pi aborted assistant was not captured')
                if scenario == 'queued':
                    completions = [row for row in scenario_rows if row['source'] == 'bridge'
                                   and row.get('event', {}).get('type') == 'message' and row['event'].get('role') == 'assistant']
                    turn_ends = [row for row in scenario_rows if row.get('event', {}).get('type') == 'pi_event'
                                 and row['event'].get('event') == 'turn_end']
                    turn_starts = [row for row in scenario_rows if row.get('event', {}).get('type') == 'pi_event'
                                   and row['event'].get('event') == 'turn_start']
                    assert [row['event'].get('stopReason') for row in completions] == ['stop', 'stop'], 'Both queued-path replies must finish normally'
                    assert len(turn_starts) == len(turn_ends) == 2, 'Queued message did not execute as a separate Pi turn'
                    assert len(provider.current()) == 2, 'Expected one provider request per queued-path turn'
                    assert not any(row.get('event', {}).get('stopReason') == 'aborted' for row in scenario_rows), 'Enter queue unexpectedly aborted a reply'
                    results[scenario]['normalCompletions'] = len(completions)
                    results[scenario]['nativeTurns'] = len(turn_ends)
                if scenario == 'error' and not event_seen('message', role='assistant', stopReason='error'):
                    violations.append('error: real provider failure was not propagated')
                if scenario == 'consecutive':
                    aborted = [row for row in scenario_rows if row['source'] == 'bridge'
                               and row.get('event', {}).get('stopReason') == 'aborted']
                    if len(aborted) != 2:
                        violations.append('consecutive: expected two actual interrupted assistant streams')
                print('STEERING_STATUS_RESULT ' + json.dumps({scenario: results[scenario]}), flush=True)
            assert not provider.errors, provider.errors
            assert not warnings, '\n'.join(warnings)
        finally:
            if args.record:
                args.record.parent.mkdir(parents=True, exist_ok=True)
                args.record.write_text(json.dumps({'results': results, 'violations': violations, 'events': samples}, indent=2), encoding='utf-8')
            provider.close()
            if backend is not None:
                backend.close()
            if window is not None:
                window.hide()
            if engine is not None:
                import shiboken6
                shiboken6.delete(engine)
            if app is not None:
                app.processEvents()
    assert not violations, '\n'.join(violations)
    print('STEERING_STATUS_UI_OK: real Pi + QML scenarios ' + ', '.join(results), flush=True)


if __name__ == '__main__':
    main()
