"""Verify upstream Pi tools, resources and native sessions through the real bridge."""
import json
import base64
import os
import queue
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app.gateway import Gateway, LocalServer
from app.integration import Completion
from app.pi_runtime import CREATE_NO_WINDOW, node_executable, RELEASE_NAME, verify_runtime
from app.storage import Store
from app.transcripts import preview

ROOT = Path(__file__).resolve().parents[1]
FULL_TOOLS = {"read", "bash", "powershell", "edit", "write", "grep", "find", "ls", "codemode", "tool_search", "symbol_outline", "find_references"}


class PiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Exercise this checkout's adapters even when a local prepared runtime
        # remains from an earlier build.
        verify_runtime(ROOT / "runtime/releases" / RELEASE_NAME, ROOT / "runtime/bridge.mjs")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.store = Store(self.path / "data")
        self.store.data.update(selectedProvider="internal", selectedModel="umeko-default", providers=[{"id":"internal", "name":"Fixture", "api":"internal", "baseUrl":"", "key":"", "models":[{"upstream":"default", "alias":"umeko-default"}]}])
        self.calls = []
        self.tool_name = "write"
        self.gateway = Gateway(self.store, self)
        self.server = LocalServer(self.gateway, 0, "pi-fixture-key", private=True)
        agent = self.path / "agent"
        (agent / "skills/fixture").mkdir(parents=True)
        (agent / "skills/fixture/SKILL.md").write_text("---\nname: fixture\ndescription: Local fixture skill\n---\nSKILL_MARKER_NATIVE\n", encoding="utf-8")
        (agent / "extensions").mkdir()
        (agent / "extensions/probe.js").write_text('''export default function(pi) {
          pi.on("before_agent_start", async () => ({ systemPrompt: "EXTENSION_MARKER_NATIVE" }));
          pi.registerCommand("fixture-confirm", { description: "fixture", handler: async (_args, ctx) => {
            const allowed = await ctx.ui.confirm("Native extension", "Confirm fixture");
            ctx.ui.notify(allowed ? "EXTENSION_CONFIRMED" : "EXTENSION_DENIED");
          }});
        }''', encoding="utf-8")
        self.payload = {"type": "inspect", "gateway": f"http://127.0.0.1:{self.server.port}/", "token": "pi-fixture-key",
            "model": "umeko-default", "models": self.gateway.models(), "workspace": str(self.path), "defaultCwd": str(self.path),
            "agentDir": str(agent), "sessionDir": str(self.path / "sessions"), "agent": {}}
        self.start()

    def complete(self, model, messages, tools, max_tokens):
        self.calls.append((model, messages, tools))
        if hasattr(self, "response_fn"):
            return self.response_fn(model, messages, tools, max_tokens)
        if not tools:
            return Completion("Summary: fixture workspace and native file operations completed.", input_tokens=100, output_tokens=12)
        if messages[-1]["role"] != "tool":
            arguments = {"path": "native.txt", "content": "native tool result"} if self.tool_name == "write" else {}
            return Completion(tool_calls=[{"id": "native-tool", "name": self.tool_name, "arguments": arguments}])
        return Completion("native complete", input_tokens=10, output_tokens=3)

    def start(self):
        self.process = subprocess.Popen([node_executable(), *getattr(self, 'node_args', []), str(ROOT / "runtime/releases" / RELEASE_NAME / "bridge.mjs")],
            creationflags=CREATE_NO_WINDOW,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")
        self.events, self.errors = queue.Queue(), []
        self.reader = threading.Thread(target=lambda: [self.events.put(json.loads(line)) for line in self.process.stdout if line.startswith("{")], daemon=True)
        self.reader.start()
        self.stderr_reader = threading.Thread(target=lambda: self.errors.extend(self.process.stderr.readlines()), daemon=True)
        self.stderr_reader.start()

    def send(self, payload):
        self.process.stdin.write(json.dumps(payload) + "\n")
        self.process.stdin.flush()

    def command(self, payload):
        self.send(payload)
        output = []
        while True:
            try:
                event = self.events.get(timeout=20)
            except queue.Empty:
                self.fail("Pi timeout: " + "".join(self.errors))
            output.append(event)
            if event.get("type") == "ui_request":
                self.send({"type": "ui_response", "id": event["id"], "value": True})
            if event.get("type") == "umeko_request" and hasattr(self, 'desktop_control'):
                self.send({"type": "umeko_response", "id": event["id"], "result": self.desktop_control(event)})
            if event.get("type") == "loop_review":
                if hasattr(self, 'loop_review'):
                    self.loop_review(event)
                self.send({"type": "loop_review_response", "id": event["id"]})
            if event.get("type") == "done":
                break
        self.assertFalse([e for e in output if e.get("type") == "error"], output)
        return output

    def test_loop_review_wraps_main_agent_tools_and_survives_reload(self):
        file = self.path / 'native.txt'
        file.write_text('before loop', encoding='utf-8')
        observations = []
        self.loop_review = lambda event: observations.append((event, file.read_text(encoding='utf-8'), len(self.calls)))
        self.command({**self.payload, 'loopReview': True, 'type': 'prompt', 'text': 'Write native.txt'})
        self.assertEqual([event['phase'] for event, _, _ in observations], ['begin', 'finish'])
        self.assertEqual(observations[0][1:], ('before loop', 0))
        self.assertEqual(observations[1][1], 'native tool result')
        self.assertEqual(observations[1][0]['reason'], 'completed')
        self.assertEqual(observations[0][0]['loopId'], observations[1][0]['loopId'])
        self.command({'type': 'reload'})
        calls_before = len(self.calls)
        self.command({'type': 'prompt', 'text': 'Write it again after reload'})
        self.assertEqual([event['phase'] for event, _, _ in observations], ['begin', 'finish', 'begin', 'finish'])
        self.assertEqual(observations[2][2], calls_before)
        self.assertNotEqual(observations[0][0]['loopId'], observations[2][0]['loopId'])

    def test_loop_review_finishes_when_user_aborts_the_main_agent(self):
        started, release = threading.Event(), threading.Event()
        observations = []
        self.loop_review = observations.append
        def respond(*_):
            started.set()
            release.wait(10)
            return Completion('late response')
        self.response_fn = respond
        def abort():
            if started.wait(10): self.send({'type': 'abort'})
        stopper = threading.Thread(target=abort, daemon=True)
        stopper.start()
        try:
            self.command({**self.payload, 'loopReview': True, 'type': 'prompt', 'text': 'Wait for cancellation'})
            self.assertTrue(started.is_set())
            self.assertEqual([event['phase'] for event in observations], ['begin', 'finish'])
            self.assertEqual(observations[1]['reason'], 'cancelled')
            self.assertEqual(observations[0]['loopId'], observations[1]['loopId'])
        finally:
            release.set()
            stopper.join(timeout=2)

    def stop(self):
        if self.process.poll() is None:
            self.send({"type": "shutdown"})
            self.process.wait(timeout=10)
        self.reader.join(timeout=2)
        self.stderr_reader.join(timeout=2)
        self.process.stdin.close(); self.process.stdout.close(); self.process.stderr.close()

    def retry_clock(self):
        self.stop()
        self.node_args = ['--import', (ROOT / 'tests/retry-clock.mjs').as_uri()]
        self.start()

    def test_global_coordinator_allows_chat_and_blocks_bypass(self):
        requests=[]
        self.desktop_control=lambda event: requests.append(event) or {'ok':True,'requestId':'fixture-request'}
        calls=iter([
            {'operation':'batch','arguments':{'operations':[{'operation':'sessions.list'}]}},
            {'action':'create','requestKey':'recursive-global'},
            {'action':'chat','targetId':'session:fixture','text':'native coordinator boundary'},
        ])
        def response(_model,messages,tools,_tokens):
            self.assertEqual({tool['name'] for tool in tools},{'super_agent','umeko_desktop'})
            self.assertNotIn('EXTENSION_MARKER_NATIVE',str(messages))
            command=next(calls,None)
            if not command: return Completion('Coordinator boundary passed')
            return Completion(tool_calls=[{'id':'gate-'+command.get('action','batch'),
                'name':'super_agent' if 'action' in command else 'umeko_desktop','arguments':command}])
        self.response_fn=response
        events=self.command({**self.payload,'type':'prompt','text':'Exercise the coordinator tool boundary','globalCoordinator':True,'agent':{'safeMode':True}})
        self.assertEqual([e['operation'] for e in requests],['super_agent'])
        self.assertEqual(requests[0]['arguments']['action'],'chat')
        self.assertTrue(any('Coordinator boundary passed' in e.get('text','') for e in events))

    def test_global_coordinator_executes_only_enabled_native_tools(self):
        commands=iter([
            ('write',{'path':'coordinator-native.txt','content':'native file access'}),
            ('read',{'path':'coordinator-native.txt'}),
            ('bash',{'command':'echo bypass > coordinator-denied.txt'}),
        ])
        def response(_model,messages,tools,_tokens):
            self.assertEqual({tool['name'] for tool in tools},{'super_agent','umeko_desktop','write','read'})
            command=next(commands,None)
            if command:
                name,args=command
                return Completion(tool_calls=[{'id':'native-'+name,'name':name,'arguments':args}])
            return Completion('Native coordinator tools verified')
        self.response_fn=response
        events=self.command({**self.payload,'type':'prompt','text':'Native coordinator fixture',
            'globalCoordinator':True,'coordinatorTools':['read','write'],
            'agent':{'safeMode':True},'permissionMode':'auto'})
        self.assertEqual((self.path/'coordinator-native.txt').read_text(),'native file access')
        self.assertFalse((self.path/'coordinator-denied.txt').exists())
        self.assertTrue(any('native file access' in e.get('result','') for e in events if e.get('name')=='read'))
        self.assertTrue(any('Native coordinator tools verified' in e.get('text','') for e in events))

    def test_read_pages_and_encoding_notes_reach_the_model(self):
        source = json.dumps({"data": ("x" * 51189 + "中文🙂") * 6}, ensure_ascii=False)
        (self.path / "long.json").write_bytes(source.encode())
        text = "中文文件读取测试"
        (self.path / "legacy.txt").write_bytes(text.encode("gbk"))
        (self.path / "wide.txt").write_bytes(b"\xff\xfe" + text.encode("utf-16le"))
        pages, notes = [], []

        def response(_model, messages, _tools, _tokens):
            if len(self.calls) > 12:
                return Completion("Unexpected continuation")
            args = {"path": "long.json"}
            if messages[-1]["role"] == "tool":
                output = messages[-1]["content"]
                if output.startswith("[Encoding:"):
                    notes.append(output)
                    if len(notes) == 2:
                        return Completion("Finished reading")
                    args = {"path": "wide.txt"}
                else:
                    page, _, hint = output.rpartition("\n\n[Line ")
                    pages.append(page)
                    if "charOffset=" in hint and len(pages) < 10:
                        args.update(offset=1, charOffset=int(hint.split("charOffset=")[1].split(".")[0]))
                    else:
                        args = {"path": "legacy.txt"}
            return Completion(tool_calls=[{"id": f"page-{len(self.calls)}", "name": "read", "arguments": args}])

        self.response_fn = response
        self.command({**self.payload, "type": "prompt", "text": "Read the fixture files"})
        self.assertGreater(len(pages), 1)
        self.assertEqual("".join(pages).encode(), source.encode())
        self.assertEqual(len(notes), 2)
        for note, encoding in zip(notes, ("GB18030", "UTF-16 LE")):
            self.assertIn(encoding, note)
            self.assertTrue(note.endswith(text))

    def test_umeko_tool_round_trip_uses_desktop_protocol(self):
        requests = []
        def desktop(event):
            requests.append(event)
            return {'ok': True, 'status': 'applied', 'operation': event['operation']}
        self.desktop_control = desktop
        self.response_fn = lambda _model, messages, *_: Completion('Desktop applied') if messages[-1]['role'] == 'tool' else Completion(tool_calls=[{
            'id': 'control-fixture', 'name': 'umeko_desktop', 'arguments': {'operation': 'appearance.fontScale', 'arguments': {'scale': 1.25}}}])
        events = self.command({**self.payload, 'type': 'prompt', 'text': 'Adjust Umeko text size'})
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['operation'], 'appearance.fontScale')
        self.assertEqual(requests[0]['arguments'], {'scale': 1.25})
        self.assertTrue(any(e.get('name') == 'umeko_desktop' and e.get('state') == 'done' for e in events))
        self.assertTrue(any(e.get('text') == 'Desktop applied' for e in events))

    def test_reviewed_hook_live_in_existing_session(self):
        from types import SimpleNamespace
        from app.controller_runtime import PiControllerMixin
        from app.umeko_control import UmekoControl
        from app.user_hooks import UserHooks

        record = SimpleNamespace(workspace=str(self.path), hooks_available=True, task_attempt=0, prepared_task='')
        backend = SimpleNamespace(store=self.store, root=ROOT)
        manager = backend.user_hooks = UserHooks(backend)
        context = lambda: PiControllerMixin._hook_context(backend, record)
        backend._refresh_user_hooks = lambda: self.send({'type': 'user_hooks', 'userHooks': context()})
        control = UmekoControl.__new__(UmekoControl)
        control.b = backend
        control.operations = json.loads((ROOT / 'runtime/umeko-operations.json').read_text('utf-8'))['operations']
        self.desktop_control = lambda event: control.execute(
            {'operation': event['operation'], 'arguments': event['arguments']}, record)
        hook = {'id':'check', 'event':'Stop', 'type':'command', 'command':'echo approved >> ran.txt'}
        self.response_fn = lambda _model, messages, *_: Completion('Draft ready') if messages[-1]['role'] == 'tool' else Completion(
            tool_calls=[{'id':'draft', 'name':'umeko_desktop', 'arguments':{'operation':'hooks.add',
                        'arguments':{'source':'workspace', 'config':hook}}}])
        prompt = {'type':'prompt', 'text':'Draft a local check', 'desktopComposer':True}
        self.command({**self.payload, **prompt, 'userHooks':context()})
        row, = manager.inspect(self.path)['hooks']
        self.assertFalse(row['enabled'])
        self.assertFalse((self.path / 'ran.txt').exists())
        self.assertEqual(manager.manage('enable', 'workspace', 'check', row['digest'], self.path), '')
        self.response_fn = lambda *_: Completion('Done')
        events = self.command(prompt)
        for event in events:
            if event['type'] == 'hook_runs':
                manager.record(self.path, event['rows'])
        self.assertEqual(manager.inspect(self.path)['hooks'][0]['lastRun']['status'], 'ok')
        self.assertEqual(manager.manage('disableAll', '', workspace=self.path), '')
        self.command(prompt)
        self.assertEqual((self.path / 'ran.txt').read_text().splitlines(), ['approved'])

    def test_pet_assistant_has_a_private_speech_tool_with_real_desktop_round_trip(self):
        requests = []
        self.desktop_control = lambda event: requests.append(event) or {'ok':True,'status':'shown'}
        def response(_model, messages, tools, _tokens):
            self.assertEqual({tool['name'] for tool in tools}, {'super_agent','umeko_desktop','send_to_user','analyze_image'})
            if messages[-1]['role'] == 'tool': return Completion('已通知用户。')
            return Completion(tool_calls=[{'id':'pet-speech','name':'send_to_user','arguments':{'text':'任务完成啦。'}}])
        self.response_fn = response
        events = self.command({**self.payload,'type':'prompt','text':'给用户一句简报','globalCoordinator':True,
                               'petAssistantBinding':'host-private-binding','agent':{'safeMode':True}})
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]['operation'], 'desktop_pet.send_to_user')
        self.assertEqual(requests[0]['arguments'], {'text':'任务完成啦。','binding':'host-private-binding'})
        self.assertTrue(any(e.get('name') == 'send_to_user' and e.get('state') == 'done' for e in events))

    def test_desktop_chat_uses_clean_user_content_and_turn_scoped_routing(self):
        self.response_fn = lambda *_: Completion('已回复。', input_tokens=10, output_tokens=3)
        options = {**self.payload, 'globalCoordinator':True, 'agent':{'safeMode':True},
                   'petAssistantBinding':'host-private-binding'}
        events = self.command({**options, 'type':'prompt', 'text':'/help', 'fromPet':True})
        user = next(e for e in events if e['type'] == 'user_start')
        self.assertTrue(user['fromPet'])
        self.assertEqual(user['text'], '/help')
        state = next(e for e in events if e['type'] == 'state')
        path = Path(state['session']['file'])
        self.assertTrue(preview(path)[0][0]['fromPet'])
        self.assertNotIn('(input from pet)', path.read_text(encoding='utf-8'))
        route = '本轮用户消息来自桌面聊天'
        self.assertIn(route, str(self.calls[-1][1][0]))
        self.assertEqual(self.calls[-1][1][-1]['content'], [{'type':'text', 'text':'/help'}])

        self.stop()
        self.start()
        events = self.command({**options, 'type':'prompt', 'sessionFile':str(path), 'text':'普通聊天'})
        rows = next(e['messages'] for e in events if e['type'] == 'state')
        self.assertEqual([(r['text'], bool(r.get('fromPet'))) for r in rows if r['role'] == 'user'],
                         [('/help', True), ('普通聊天', False)])
        self.assertNotIn(route, str(self.calls[-1][1]))
        self.assertNotIn('fromPet', str(self.calls[-1][1]))

    def test_widget_push_reaches_running_native_agent_without_polling(self):
        started,release=threading.Event(),threading.Event()
        def response(_model,messages,*_):
            if len(self.calls)==1:
                started.set();self.assertTrue(release.wait(10))
            return Completion('Widget update processed',input_tokens=10,output_tokens=3)
        self.response_fn=response
        self.command(self.payload)
        self.send({'type':'prompt','text':'Continue the current task'})
        try:
            self.assertTrue(started.wait(10))
            self.send({'type':'widget-notify','notification':{'id':'a'*32,'widgetId':'fixture','name':'Fixture','requestId':'rpc-one','message':'WIDGET_PUSH_MARKER','data':{'answer':42},'wake':True}})
            events=[]
            while True:
                event=self.events.get(timeout=15);events.append(event)
                self.assertNotEqual(event.get('type'),'error',event)
                if event.get('type')=='widget_delivery' and event.get('status')=='queued':break
            release.set()
            while not any(e.get('type')=='done' for e in events):
                event=self.events.get(timeout=15);events.append(event)
                self.assertNotEqual(event.get('type'),'error',event)
            self.assertTrue(any(e.get('type')=='widget_delivery' and e.get('status')=='delivered' for e in events),events)
            self.assertTrue(any('WIDGET_PUSH_MARKER' in json.dumps(messages) and '42' in json.dumps(messages) for _,messages,_ in self.calls[1:]))
        finally:release.set()

    def test_widget_idle_wake_and_passive_delivery_use_native_context(self):
        self.response_fn=lambda *_:Completion('Widget context received',input_tokens=10,output_tokens=3)
        self.command(self.payload)
        update={'id':'b'*32,'widgetId':'fixture','name':'Fixture','requestId':'','message':'PASSIVE_WIDGET_CONTEXT','data':{},'wake':False}
        self.send({'type':'widget-notify','notification':update})
        while True:
            event=self.events.get(timeout=15)
            if event.get('type')=='widget_delivery' and event.get('status')=='delivered':break
        self.assertFalse(self.calls)
        events=self.command({'type':'widget-notify','notification':{**update,'id':'c'*32,'message':'WAKE_WIDGET_CONTEXT','wake':True}})
        self.assertTrue(any(e.get('type')=='widget_delivery' and e.get('status')=='delivered' for e in events))
        content=json.dumps(self.calls[-1][1]);self.assertIn('PASSIVE_WIDGET_CONTEXT',content);self.assertIn('WAKE_WIDGET_CONTEXT',content)

    def test_help_returns_umeko_docs_directory_without_model_request(self):
        events = self.command({**self.payload, 'type': 'prompt', 'text': '/help'})
        roots = [e['message'] for e in events if e.get('type') == 'notice' and 'umeko-docs' in e.get('message', '')]
        self.assertEqual(len(roots), 1)
        self.assertTrue(Path(roots[0]).is_dir())
        self.assertFalse(self.calls)

    def test_stream_retry_replaces_partial_draft_and_recovers(self):
        from types import SimpleNamespace
        count = [0]
        def stream(*args):
            count[0] += 1
            yield {'choices':[{'index':0,'delta':{'content':'partial' if count[0] < 3 else 'Recovered'},'finish_reason':None}]}
            if count[0] < 3:
                raise ConnectionResetError('供应商流已中断')
            yield {'choices':[{'index':0,'delta':{},'finish_reason':'stop'}]}
        self.gateway.adapter = SimpleNamespace(events=stream)
        self.retry_clock()
        output = self.command({**self.payload, 'type':'prompt', 'text':'fixture'})
        retries = [e for e in output if e['type'] == 'network_retry' and e.get('waiting')]
        self.assertEqual([e['delayMs'] for e in retries], [2000,4000])
        self.assertEqual([e['attempt'] for e in retries], [1,2])
        self.assertEqual(count[0], 3)
        self.assertFalse([e for e in output if e['type'] == 'message' and e.get('error')])
        state = next(e for e in output if e['type'] == 'state')
        self.assertEqual([m['text'] for m in state['messages'] if m['role'] == 'assistant'], ['Recovered'])
        self.assertEqual([m['text'] for m in preview(state['session']['file'])[0] if m['role'] == 'assistant'], ['Recovered'])

    def test_partial_failure_preserves_report_in_live_event_and_restored_history(self):
        from types import SimpleNamespace
        from app.chat_model import ChatModel
        def stream(*args):
            yield {'choices':[{'index':0,'delta':{'content':'partial answer'},'finish_reason':None}]}
            raise ValueError('invalid api key')
        self.gateway.adapter = SimpleNamespace(events=stream)
        output = self.command({**self.payload, 'type':'prompt', 'text':'failure details fixture'})
        live = next(event for event in output if event['type']=='message' and event.get('error'))
        self.assertIn('[Umeko:', live['error'])
        state = next(event for event in output if event['type']=='state')
        restored = ChatModel.project(state['messages'])[-1]
        native = ChatModel.project(preview(state['session']['file'])[0])[-1]
        self.assertEqual(restored['text'], 'partial answer')
        self.assertEqual(restored['diagnosticId'], native['diagnosticId'])
        self.assertIn(restored['diagnosticId'], live['error'])
        self.assertIn('invalid api key', self.gateway.diagnostics.read(restored['diagnosticId']))

    def test_default_output_budget_is_maximum(self):
        limits = []
        def response(model, messages, tools, max_tokens):
            limits.append(max_tokens)
            return Completion('complete')
        self.response_fn = response
        self.command({**self.payload, 'type':'prompt', 'text':'default output budget fixture'})
        self.assertEqual(limits, [32768])

    def test_output_budget_reaches_provider_and_length_reason_survives_history(self):
        limits = []
        def response(model, messages, tools, max_tokens):
            limits.append(max_tokens)
            return Completion('<svg>unfinished', input_tokens=100, output_tokens=max_tokens, finish_reason='length')
        self.response_fn = response
        output = self.command({**self.payload, 'type':'prompt', 'text':'long vector fixture',
                               'agent':{'maxTokens':16384, 'autoCompaction':False}})
        self.assertEqual(limits, [16384] * 6)  # initial request + five continuations
        message = next(e for e in output if e['type'] == 'message' and e['role'] == 'assistant')
        self.assertEqual(message['stopReason'], 'length')
        self.assertEqual(message['error'], '')
        self.assertFalse([e for e in output if e['type'] == 'network_retry' and e.get('waiting')])
        state = next(e for e in output if e['type'] == 'state')
        self.assertEqual(state['messages'][-1]['stopReason'], 'length')
        self.assertEqual(preview(state['session']['file'])[0], state['messages'])

    def test_length_continues_without_user_prompt_and_keeps_code_contiguous(self):
        from app.chat_model import ChatModel
        chunks = ['```rust\nfn main() { println!("hel', 'lo"); }\n```']
        def response(model, messages, tools, max_tokens):
            index = len(self.calls) - 1
            return Completion(chunks[index], finish_reason='length' if index == 0 else 'stop')
        self.response_fn = response
        output = self.command({**self.payload, 'type':'prompt', 'text':'long code fixture'})
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(len([e for e in output if e['type'] == 'user_start']), 1)
        self.assertFalse([e for e in output if e['type'] == 'queue' and e.get('items')])
        state = next(e for e in output if e['type'] == 'state')
        self.assertEqual([m['text'] for m in state['messages'] if m['role'] == 'user'], ['long code fixture'])
        self.assertEqual(preview(state['session']['file'])[0], state['messages'])
        rows = ChatModel.project(state['messages'])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]['text'], ''.join(chunks))
        self.assertEqual(rows[-1]['activity'][-1]['text'], ''.join(chunks))
        self.assertEqual(rows[-1]['stopReason'], 'stop')
        entries = [json.loads(line) for line in Path(state['session']['file']).read_text(encoding='utf-8').splitlines()]
        notes = [e for e in entries if e.get('customType') == 'umeko-output-continuation']
        self.assertEqual(len(notes), 1)
        self.assertFalse(notes[0]['display'])
        from app.transcripts import content_text
        self.assertTrue(any(chunks[0] in content_text(m.get('content', '')) for m in self.calls[-1][1]))

    def test_length_continuation_preserves_completed_tool(self):
        def response(model, messages, tools, max_tokens):
            if len(self.calls) == 1:
                return Completion(tool_calls=[{'id':'once', 'name':'write', 'arguments':{'path':'once.txt','content':'once'}}])
            return Completion('partial' if len(self.calls) == 2 else ' complete',
                              finish_reason='length' if len(self.calls) == 2 else 'stop')
        self.response_fn = response
        output = self.command({**self.payload, 'type':'prompt', 'text':'tool then long output'})
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len([e for e in output if e['type'] == 'tool' and e.get('state') == 'done']), 1)
        self.assertEqual((self.path/'once.txt').read_text(), 'once')
        from app.chat_model import ChatModel
        state = next(e for e in output if e['type'] == 'state')
        row = ChatModel.project(state['messages'])[-1]
        self.assertEqual(row['text'], 'partial complete')
        self.assertEqual([s['kind'] for s in row['activity']], ['tools','text'])

    def test_abort_during_length_continuation_stops_the_loop(self):
        started, release = threading.Event(), threading.Event()
        def response(model, messages, tools, max_tokens):
            if len(self.calls) > 1:
                started.set()
                release.wait(10)
            return Completion('partial', finish_reason='length')
        self.response_fn = response
        try:
            self.send({**self.payload, 'type':'prompt', 'text':'cancel long output'})
            self.assertTrue(started.wait(10))
            output = self.command({'type':'abort'})
            self.assertEqual(len(self.calls), 2)
            self.assertEqual(len([e for e in output if e['type'] == 'user_start']), 1)
        finally:
            release.set()

    def test_length_does_not_execute_truncated_tool_arguments(self):
        def response(model, messages, tools, max_tokens):
            if len(self.calls) == 1:
                return Completion(tool_calls=[{'id':'cut-off', 'name':'write', 'arguments':{'path':'must-not-exist.txt','content':'truncated'}}], finish_reason='length')
            if len(self.calls) == 2:
                return Completion(tool_calls=[{'id':'complete', 'name':'write', 'arguments':{'path':'complete.txt','content':'complete'}}])
            return Completion('done')
        self.response_fn = response
        output = self.command({**self.payload, 'type':'prompt', 'text':'truncated tool fixture'})
        self.assertEqual(len(self.calls), 3)
        self.assertFalse((self.path/'must-not-exist.txt').exists())
        self.assertEqual((self.path/'complete.txt').read_text(), 'complete')
        failed = [e for e in output if e['type']=='tool' and e.get('id')=='cut-off']
        self.assertEqual(failed[-1]['state'], 'error')

    def test_retry_exhausts_after_five_attempts(self):
        def fail(*args): raise ConnectionResetError('供应商流已中断')
        self.response_fn = fail
        self.retry_clock()
        output = self.command({**self.payload, 'type':'prompt', 'text':'fixture'})
        retries = [e for e in output if e['type'] == 'network_retry' and e.get('waiting')]
        self.assertEqual([e['delayMs'] for e in retries], [2000,4000,8000,16000,30000])
        self.assertEqual(len(self.calls), 6)  # initial call plus exactly five retries
        self.assertEqual(len([e for e in output if e['type'] == 'message' and e.get('error')]), 1)
        self.assertFalse([e for e in output if e['type'] == 'network_retry'][-1]['active'])

    def test_resume_after_interrupted_tool_calls_keeps_only_completed_batch(self):
        def assistant(reason, call_id):
            return {"role": "assistant", "provider": "umeko", "api": "openai-completions",
                    "model": "umeko-default", "stopReason": reason, "timestamp": 2,
                    "content": [{"type": "toolCall", "id": call_id, "name": "read", "arguments": {"path": "sample"}}],
                    "usage": {"input": 1, "output": 1, "totalTokens": 2, "cacheRead": 0, "cacheWrite": 0,
                              "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0}}}

        history = [
            {"role": "user", "content": "inspect", "timestamp": 1},
            assistant("toolUse", "done"),
            {"role": "toolResult", "toolCallId": "done", "toolName": "read", "isError": False,
             "content": [{"type": "text", "text": "previous output"}], "timestamp": 3},
            assistant("aborted", "unfinished"), assistant("error", "failed"),
        ]
        self.response_fn = lambda *_: Completion("recovered")
        self.command({**self.payload, "legacyHistory": history})
        for attempt in (1, 2):
            events = self.command({"type": "prompt", "text": "continue"})
            self.assertEqual(len(self.calls), attempt)
            results = [m for m in self.calls[-1][1] if m["role"] == "tool"]
            self.assertEqual([(m["tool_call_id"], m["content"]) for m in results], [("done", "previous output")])
            state = next(e for e in events if e["type"] == "state")
            self.assertEqual(state["messages"][-1]["text"], "recovered")
            if attempt == 1:
                self.stop()
                self.start()
                self.command({**self.payload, "sessionFile": state["session"]["file"]})

    def test_retry_preserves_completed_tools(self):
        def response(model, messages, tools, tokens):
            if messages[-1]['role'] != 'tool':
                return Completion(tool_calls=[{'id':'once', 'name':'write', 'arguments':{'path':'once.txt','content':'once'}}])
            if len(self.calls) < 4: raise ConnectionResetError('stream interrupted')
            return Completion('resumed')
        self.response_fn = response
        self.retry_clock()
        output = self.command({**self.payload, 'type':'prompt', 'text':'fixture'})
        self.assertEqual(len([e for e in output if e['type'] == 'tool' and e.get('state') == 'done']), 1)
        self.assertEqual(len([e for e in output if e['type'] == 'user_start']), 1)
        self.assertEqual((self.path/'once.txt').read_text(), 'once')
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.calls[-1][1][-1]['role'], 'tool')

    def test_invalid_credentials_do_not_retry(self):
        from unittest.mock import patch
        from uuid import UUID
        def fail(*args): raise ValueError('invalid api key')
        self.response_fn = fail
        # A diagnostic identifier is not an HTTP status or a retry instruction.
        with patch('app.request_diagnostics.uuid.uuid4', return_value=UUID('00000503-0500-4502-8429-000000000504')):
            output = self.command({**self.payload, 'type':'prompt', 'text':'fixture'})
        self.assertEqual(len(self.calls), 1)
        self.assertFalse([e for e in output if e['type'] == 'network_retry' and e.get('active')])

    def test_stop_cancels_retry_wait(self):
        def fail(*args): raise ConnectionResetError('stream interrupted')
        self.response_fn = fail
        self.send({**self.payload, 'type':'prompt', 'text':'fixture'})
        while True:
            event = self.events.get(timeout=20)
            if event['type'] == 'network_retry' and event.get('waiting'): break
        started = time.monotonic()
        output = self.command({'type':'abort'})
        self.assertLess(time.monotonic()-started, 1.5)
        self.assertEqual(len(self.calls), 1)

    def test_missing_provider_configuration_does_not_retry(self):
        from app.integration import UnconfiguredAdapter
        self.gateway.adapter = UnconfiguredAdapter()
        output = self.command({**self.payload, 'type':'prompt', 'text':'fixture'})
        self.assertFalse([e for e in output if e['type'] == 'network_retry' and e.get('active')])
        self.assertTrue([e for e in output if e['type'] == 'message' and e.get('error')])

    def tearDown(self):
        try:
            self.stop()
        finally:
            self.server.close()
            self.temp.cleanup()

    def test_incremental_prompt_before_initialization_reports_a_recoverable_error(self):
        self.send({"type":"prompt", "model":"umeko-default", "text":"early fixture"})
        output = []
        while not output or output[-1].get("type") != "done":
            output.append(self.events.get(timeout=20))
        errors = [event["message"] for event in output if event.get("type") == "error"]
        self.assertEqual(errors, ["Pi 尚未完成初始化，请重新加载会话后重试"])
        self.assertEqual(self.calls, [])
        self.command(self.payload)
        self.response_fn = lambda *_: Completion("recovered fixture")
        state = next(event for event in self.command({"type":"prompt", "text":"retry fixture"}) if event["type"] == "state")
        self.assertEqual(state["messages"][-1]["text"], "recovered fixture")

    def test_native_skills_extensions_tool_loop_resume_and_fork(self):
        events = self.command(self.payload)
        state = next(e for e in events if e["type"] == "state")
        self.assertTrue(FULL_TOOLS.issubset(set(state["resources"]["tools"])))
        self.assertIn("fixture", [s["name"] for s in state["resources"]["skills"]])
        self.assertTrue(any(e["path"].endswith("probe.js") for e in state["resources"]["extensions"]))
        events = self.command({"type": "prompt", "text": "/skill:fixture Write native.txt"})
        state = next(e for e in events if e["type"] == "state")
        self.assertEqual((self.path / "native.txt").read_text(), "native tool result")
        self.assertIn("SKILL_MARKER_NATIVE", json.dumps(self.calls[0][1]))
        self.assertIn("EXTENSION_MARKER_NATIVE", json.dumps(self.calls[0][1]))
        file = Path(state["session"]["file"])
        self.assertEqual(preview(file)[0], state["messages"])
        tool = next(tool for message in state["messages"] for tool in message.get("tools", []))
        self.assertEqual(tool["path"], str((self.path / "native.txt").resolve()))
        self.assertEqual(tool["state"], "done")
        entries = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(e.get("message", {}).get("role") == "toolResult" for e in entries))
        original_id = state["session"]["id"]
        events = self.command({"type": "prompt", "text": "/fixture-confirm"})
        self.assertTrue(any(e.get("message") == "EXTENSION_CONFIRMED" for e in events))
        events = self.command({"type": "fork"})
        forked = next(e for e in events if e["type"] == "state")
        self.assertNotEqual(forked["session"]["id"], original_id)
        self.assertEqual(len(forked["messages"]), len(state["messages"]))
        self.stop()
        self.start()
        events = self.command({**self.payload, "sessionFile": str(file)})
        resumed = next(e for e in events if e["type"] == "state")
        self.assertEqual(resumed["session"]["id"], original_id)
        self.assertEqual(len(resumed["messages"]), len(state["messages"]))

    def test_pi_usage_survives_without_live_generation_metrics(self):
        self.command(self.payload)
        self.response_fn = lambda *_: Completion("Fixture output", input_tokens=10, output_tokens=12)
        events = self.command({"type":"prompt", "text":"output fixture"})
        metrics = [event for event in events if event["type"] == "generation_metrics"]
        self.assertEqual(metrics, [])
        self.assertEqual("".join(event["text"] for event in events if event["type"] == "delta"), "Fixture output")
        state = next(event for event in events if event["type"] == "state")
        entries = [json.loads(line) for line in Path(state["session"]["file"]).read_text(encoding="utf-8").splitlines()]
        assistant = next(entry["message"] for entry in reversed(entries) if entry.get("message", {}).get("role") == "assistant")
        self.assertEqual(assistant["usage"]["input"], 10)
        self.assertEqual(assistant["usage"]["output"], 12)

    def test_reasoning_effort_reaches_gateway_and_off_omits_the_field(self):
        original = self.gateway.events
        captured = []
        def events(*args, **kwargs):
            captured.append(dict(kwargs.get("parameters") or {}))
            return original(*args, **kwargs)
        self.gateway.events = events
        self.response_fn = lambda *_: Completion("effort fixture")
        self.command(self.payload)
        for effort in ("low", "high", "max", "off"):
            self.command({"type":"prompt", "text":"effort fixture " + effort, "reasoningEffort":effort})
            if effort == "off": self.assertNotIn("reasoning_effort", captured[-1])
            else: self.assertEqual(captured[-1]["reasoning_effort"], effort)
        self.send({"type":"reasoning_effort", "value":"high"})
        self.command({"type":"prompt", "text":"changed effort fixture"})
        self.assertEqual(captured[-1]["reasoning_effort"], "high")
        self.send({"type":"reasoning_effort", "value":"off"})
        self.command({"type":"prompt", "text":"changed off fixture"})
        self.assertNotIn("reasoning_effort", captured[-1])

    def test_gemini_parallel_call_signature_and_summary_survive_resume(self):
        from app.chat_model import ChatModel
        requests = []
        signed = {'google': {'thought_signature': 'opaque-per-call+/=='}}
        summary = {'content': 'Summary only', 'extra_content': {'google': {'thought': True}}}

        class Gemini(BaseHTTPRequestHandler):
            def log_message(self, *_): pass

            def do_POST(self):
                requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
                if len(requests) == 1:
                    calls = [dict(index=i, id=f'call-{i}', type='function',
                                  function=dict(name='read', arguments=json.dumps({'path': f'{i}.txt'})))
                             for i in range(2)]
                    # A later fragment belongs to the first of two parallel calls.
                    chunks = [{'tool_calls': calls}, {'tool_calls': [{'index': 0, 'extra_content': signed}]}]
                    finish = 'tool_calls'
                else:
                    chunks = [summary, {'content': 'Result only'}]
                    finish = 'stop'
                self.send_response(200)
                self.send_header('Content-Type', 'text/event-stream')
                self.end_headers()
                for part in [*chunks, {}]:
                    choice = dict(index=0, delta=part, finish_reason=None if part else finish)
                    self.wfile.write(('data: ' + json.dumps({'choices': [choice]}) + '\n\n').encode())
                self.wfile.write(b'data: [DONE]\n\n')

        server = ThreadingHTTPServer(('127.0.0.1', 0), Gemini)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for i in range(2):
                (self.path / f'{i}.txt').write_text(f'data {i}', encoding='utf-8')
            provider = self.store.data['providers'][0]
            provider.update(api='openai', presetId='gemini', baseUrl=f'http://127.0.0.1:{server.server_port}/v1')
            provider['models'][0]['upstream'] = 'gemini-4-neon'
            self.payload.update(models=self.gateway.models(), reasoningEffort='high')
            events = self.command({**self.payload, 'type': 'prompt', 'text': 'Read both files.'})
            self.assertEqual(len(requests), 2)
            self.assertEqual(requests[0]['extra_body']['google']['thinking_config'],
                             {'thinking_level': 'high', 'include_thoughts': True})
            self.assertNotIn('reasoning_effort', requests[0])
            self.assertTrue(next(e for e in events if e['type'] == 'thinking_delta')['thinkingSummary'])
            state = next(e for e in events if e['type'] == 'state')
            session = Path(state['session']['file'])
            history = preview(session)[0]
            self.assertEqual(history, state['messages'])
            self.assertEqual(history[-1]['text'], 'Result only')
            self.assertEqual(history[-1]['thinking'], 'Summary only')
            self.assertTrue(history[-1]['thinkingSummary'])
            self.assertNotIn('opaque-per-call', json.dumps(history))
            steps = ChatModel.project(history)[-1]['activity']
            self.assertTrue(next(s for s in steps if s['kind'] == 'thinking')['summary'])
            self.stop()
            self.start()
            self.command({**self.payload, 'sessionFile': str(session)})
            self.command({'type': 'prompt', 'text': 'Continue.'})
            self.assertEqual(len(requests), 3)
            for request in requests[1:]:
                turn = next(m for m in request['messages'] if m.get('tool_calls'))
                first, second = turn['tool_calls']
                self.assertEqual(first['extra_content'], signed)
                self.assertNotIn('extra_content', second)
                self.assertNotIn('Summary only', json.dumps(request['messages']))
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_auxiliary_image_tool_continues_on_strict_chat_provider(self):
        requests = []
        class StrictProvider(BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                requests.append(body)
                invalid = next((i for i, message in enumerate(body['messages'])
                                if not message.get('role') or message.get('content') is None), None)
                if invalid is not None:
                    raw = json.dumps({'error': {'message': f'Invalid message at index {invalid}: missing role or content'}}).encode()
                    self.send_response(400); self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
                    return
                if body['model'] == 'vision-fixture':
                    delta, finish = {'content': 'The image shows a blue square.'}, 'stop'
                elif any(message['role'] == 'tool' for message in body['messages']):
                    delta, finish = {'content': 'Auxiliary image inspection completed.'}, 'stop'
                else:
                    delta = {'content': None, 'tool_calls': [{'index': 0, 'id': 'inspect-image', 'type': 'function',
                        'function': {'name': 'analyze_image', 'arguments': json.dumps({'paths': ['square.png'], 'question': 'Describe the square.'})}}]}
                    finish = 'tool_calls'
                self.send_response(200); self.send_header('Content-Type', 'text/event-stream'); self.end_headers()
                self.wfile.write(('data: ' + json.dumps({'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]})
                                  + '\n\ndata: [DONE]\n\n').encode())
        server = ThreadingHTTPServer(('127.0.0.1', 0), StrictProvider)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            (self.path / 'square.png').write_bytes(base64.b64decode(
                'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aF2kAAAAASUVORK5CYII='))
            provider = self.store.data['providers'][0]
            provider.update(api='openai', baseUrl=f'http://127.0.0.1:{server.server_port}/v1')
            provider['models'].append({'upstream': 'vision-fixture', 'alias': 'eyes', 'vision': True, 'visionAuto': False})
            self.payload.update(models=self.gateway.models(), auxiliaryVision={
                'providerId': 'internal', 'model': 'eyes', 'toolEnabled': True, 'autoAnalyze': False})
            self.command(self.payload)
            events = self.command({'type': 'prompt', 'text': 'Use analyze_image to inspect square.png.'})
            replies = [event for event in events if event['type'] == 'message' and event.get('role') == 'assistant']
            self.assertEqual(replies[-1]['text'], 'Auxiliary image inspection completed.', replies)
            self.assertEqual([body['model'] for body in requests], ['default', 'vision-fixture', 'default'])
            history = requests[-1]['messages']
            call = next(message for message in history if message.get('tool_calls'))
            self.assertEqual(call['content'], '')
            self.assertEqual(call['tool_calls'][0]['function']['name'], 'analyze_image')
            result = next(message for message in history if message['role'] == 'tool')
            self.assertEqual(result['tool_call_id'], call['tool_calls'][0]['id'])
            self.assertIn('blue square', result['content'])
            self.assertFalse(any(block.get('type') == 'image_url' for message in history
                                 if isinstance(message.get('content'), list) for block in message['content']))
            self.assertTrue(any(block.get('type') == 'image_url' for message in requests[1]['messages']
                                if isinstance(message.get('content'), list) for block in message['content']))
            self.command({'type': 'prompt', 'text': 'Summarize that observation again.'})
            self.assertEqual([body['model'] for body in requests], ['default', 'vision-fixture', 'default', 'default'])
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)

    def test_native_reasoning_reaches_live_events_and_cold_history(self):
        self.response_fn = lambda *_: Completion("Visible answer", thinking="Compare the local fixture.")
        self.command(self.payload)
        events = self.command({"type": "prompt", "text": "Reason about the fixture"})
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "thinking_delta"), "Compare the local fixture.")
        message = next(e for e in events if e["type"] == "message" and e["role"] == "assistant")
        self.assertEqual(message["thinking"], "Compare the local fixture.")
        state = next(e for e in events if e["type"] == "state")
        file = state["session"]["file"]
        self.assertEqual(state["messages"][-1]["thinking"], "Compare the local fixture.")
        self.assertEqual(preview(file)[0], state["messages"])
        self.stop(); self.start()
        restored = next(e for e in self.command({**self.payload, "sessionFile": file}) if e["type"] == "state")
        self.assertEqual(restored["messages"], state["messages"])

    def test_native_context_usage_updates_and_compaction_unknown_survives_resume(self):
        (self.path / "agent/settings.json").write_text(json.dumps({"compaction": {"enabled": True, "keepRecentTokens": 50, "reserveTokens": 100}}))
        self.response_fn = lambda *_: Completion("Context fixture result. " * 40, input_tokens=32000, output_tokens=1000)
        state = next(e for e in self.command(self.payload) if e["type"] == "state")
        self.assertEqual(state["contextUsage"]["model"], "umeko-default")
        events = self.command({"type": "prompt", "text": "Check the local fixture. " * 100})
        state = next(e for e in events if e["type"] == "state")
        usage = state["contextUsage"]
        self.assertEqual(usage["tokens"], 33000)
        self.assertEqual(usage["contextWindow"], 128000)
        self.assertAlmostEqual(usage["percent"], 33000 / 128000 * 100)
        self.assertTrue(any(e["type"] == "context_usage" and e["usage"]["tokens"] == 33000 for e in events), events)
        events = self.command({"type": "compact"})
        state = next(e for e in events if e["type"] == "state")
        self.assertIsNone(state["contextUsage"]["tokens"])
        self.assertIsNone(state["contextUsage"]["percent"])
        self.assertTrue(any(e["type"] == "context_usage" and e["usage"]["percent"] is None for e in events))
        self.stop(); self.start()
        restored = next(e for e in self.command({**self.payload, "sessionFile": state["session"]["file"]}) if e["type"] == "state")
        self.assertEqual(restored["contextUsage"], state["contextUsage"])
        updated = next(e for e in self.command({"type": "prompt", "text": "Continue the fixture"}) if e["type"] == "state")
        self.assertEqual(updated["contextUsage"]["tokens"], 33000)

    def test_model_context_override_reaches_native_usage_after_resume(self):
        self.response_fn = lambda *_: Completion("Custom context fixture.", input_tokens=32000, output_tokens=1000)
        self.store.data["providers"][0]["models"][0].update(
            upstream="k3", contextWindow=262144, contextWindowAuto=False)
        self.payload["models"] = self.gateway.models()
        self.command(self.payload)
        state = next(e for e in self.command({"type": "prompt", "text": "Use the local fixture."}) if e["type"] == "state")
        usage = state["contextUsage"]
        self.assertEqual(usage["contextWindow"], 262144)
        self.assertEqual(usage["tokens"], 33000)
        self.assertAlmostEqual(usage["percent"], 33000 / 262144 * 100)
        # The same saved conversation adopts a newly configured limit on reload.
        self.stop(); self.start()
        self.store.data["providers"][0]["models"][0].update(contextWindowAuto=True)
        self.payload["models"] = self.gateway.models()
        state = next(e for e in self.command({**self.payload, "sessionFile": state["session"]["file"]}) if e["type"] == "state")
        self.assertEqual(state["contextUsage"]["contextWindow"], 1048576)
        self.assertAlmostEqual(state["contextUsage"]["percent"], 33000 / 1048576 * 100)

    def test_native_image_payload_and_model_modalities_follow_saved_vision_flag(self):
        probe = self.path / "agent/extensions/vision-probe.js"
        probe.write_text('''export default function(pi) {
          pi.on("session_start", async (_event, ctx) => ctx.ui.notify("MODEL_INPUT:" + ctx.model.input.join(",")));
        }''')
        model = self.store.data["providers"][0]["models"][0]
        model.update(vision=True, visionAuto=False)
        self.payload["models"] = self.gateway.models()
        events = self.command(self.payload)
        self.assertTrue(any(e.get("message") == "MODEL_INPUT:text,image" for e in events), events)
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice
        from PySide6.QtGui import QImage
        pixels = QImage(16, 16, QImage.Format_RGB32)
        pixels.fill(0x668877)
        raw = QByteArray()
        buffer = QBuffer(raw)
        buffer.open(QIODevice.WriteOnly)
        self.assertTrue(pixels.save(buffer, "PNG"))
        buffer.close()
        png = base64.b64encode(bytes(raw)).decode()
        self.response_fn = lambda *_: Completion("Native image received.")
        state = next(e for e in self.command({"type": "prompt", "text": "Read this fixture.", "images": [{"type": "image", "data": png, "mimeType": "image/png"}]}) if e["type"] == "state")
        self.assertEqual(state["messages"][-1]["text"], "Native image received.")
        user = next(message for message in reversed(self.calls[-1][1]) if message["role"] == "user")
        self.assertIsInstance(user["content"], list)
        self.assertTrue(any(block.get("type") == "image_url" and block["image_url"]["url"].startswith("data:image/") and ";base64," in block["image_url"]["url"] for block in user["content"]), user)
        entries = [json.loads(line) for line in Path(state["session"]["file"]).read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(block.get("type") == "image" for entry in entries for block in entry.get("message", {}).get("content", []) if isinstance(block, dict)))
        self.stop(); self.start()
        model["vision"] = False
        self.payload["models"] = self.gateway.models()
        events = self.command({**self.payload, "sessionFile": state["session"]["file"]})
        self.assertTrue(any(e.get("message") == "MODEL_INPUT:text" for e in events), events)

    def test_workspace_code_navigation_round_trip(self):
        (self.path / "sample.py").write_text("def welcome(): pass\nwelcome()\n")
        calls = [("symbol_outline", {"path": "sample.py"}),
                 ("find_references", {"symbol": "welcome", "path": "sample.py"})]

        def respond(model, messages, tools, max_tokens):
            index = len(self.calls) - 1
            if index < len(calls):
                name, arguments = calls[index]
                return Completion(tool_calls=[{"id": f"nav-{index}", "name": name, "arguments": arguments}])
            return Completion("Done")

        self.response_fn = respond
        self.command({**self.payload, "piCapabilities": {"preset": "standard"}})
        self.command({"type": "prompt", "text": "Find uses of welcome"})
        results = [m for m in self.calls[-1][1] if m["role"] == "tool"]
        self.assertEqual(len(results), 2)
        self.assertIn("function", str(results[0]))
        self.assertIn("definition", str(results[1]))
        self.assertIn('"call"', str(results[1]))

    def test_all_native_tools_and_optional_extensions_reach_model_after_reload_and_resume(self):
        settings = self.path / "agent/settings.json"
        original = json.dumps({"defaultTools": ["read"], "codemode": {"mode": "only"}})
        settings.write_text(original)
        extension = self.path / "agent/extensions/optional.js"
        extension.write_text('''import { Type } from "typebox";
        export default function(pi) {
          for (const [name, exposure] of [["optional_fixture", "direct"], ["deferred_fixture", "deferred"], ["hidden_fixture", "hidden"]]) {
            pi.registerTool({name, description:"Fixture " + name, exposure, defaultActive:false,
              parameters:Type.Object({}), async execute() {return {content:[{type:"text",text:name + "_RESULT"}],details:{}};}});
          }
        }''', encoding="utf-8")
        (self.path / "search.txt").write_text("FULL_TOOL_MARKER")
        shell_tool, shell_command = ("powershell", "Write-Output FULL_SHELL_MARKER") if os.name == "nt" else ("bash", "printf FULL_SHELL_MARKER")
        script = '''const listing = await tools.ls({path:"."});
        const files = await tools.find({pattern:"*.txt",path:"."});
        const matches = await tools.grep({pattern:"FULL_TOOL_MARKER",path:"search.txt"});
        ''' + f'''const shell = await tools.{shell_tool}({{command:{json.dumps(shell_command)}}});
        text({{listing,files,matches,shell}});'''
        calls = [("codemode", {"code": script}), ("tool_search", {"query": "deferred_fixture", "limit": 1}),
                 ("deferred_fixture", {}), ("optional_fixture", {})]
        def response(model, messages, tools, max_tokens):
            names = {tool["name"] for tool in tools}
            self.assertTrue(FULL_TOOLS.issubset(names), names)
            self.assertIn("optional_fixture", names)
            self.assertNotIn("hidden_fixture", names)
            index = len(self.calls) - 1
            if index < len(calls):
                name, arguments = calls[index]
                return Completion(tool_calls=[{"id": f"full-{index}", "name": name, "arguments": arguments}])
            self.assertIn("deferred_fixture", names)
            return Completion("Full native tool loop completed")
        self.response_fn = response
        state = next(e for e in self.command(self.payload) if e["type"] == "state")
        self.assertTrue(FULL_TOOLS.issubset(set(state["resources"]["tools"])))
        self.assertIn("optional_fixture", state["resources"]["tools"])
        self.assertNotIn("deferred_fixture", state["resources"]["tools"])
        self.command({"type": "prompt", "text": "Run all fixture tools"})
        results = [m for m in self.calls[-1][1] if m["role"] == "tool"]
        self.assertEqual(len(results), len(calls))
        for marker in ("search.txt", "FULL_TOOL_MARKER", "FULL_SHELL_MARKER"):
            self.assertIn(marker, str(results[0]))
        self.assertIn("deferred_fixture_RESULT", str(results[2]))
        self.assertIn("optional_fixture_RESULT", str(results[3]))
        self.assertEqual(settings.read_text(), original)
        # Reload must also activate tools newly registered inactive by an extension.
        extension.write_text(extension.read_text().replace("optional_fixture", "reloaded_fixture"), encoding="utf-8")
        state = next(e for e in self.command({"type": "reload"}) if e["type"] == "state")
        self.assertIn("reloaded_fixture", state["resources"]["tools"])
        self.assertTrue(FULL_TOOLS.issubset(set(state["resources"]["tools"])))
        file = state["session"]["file"]
        for command in ({"type": "fork"}, {"type": "new"}, {"type": "open", "path": file}):
            state = next(e for e in self.command(command) if e["type"] == "state")
            self.assertTrue(FULL_TOOLS.issubset(set(state["resources"]["tools"])))
            self.assertIn("reloaded_fixture", state["resources"]["tools"])
        self.stop(); self.start()
        state = next(e for e in self.command({**self.payload, "sessionFile": file}) if e["type"] == "state")
        self.assertTrue(FULL_TOOLS.issubset(set(state["resources"]["tools"])))
        self.assertIn("reloaded_fixture", state["resources"]["tools"])
        self.assertEqual(settings.read_text(), original)

    def test_extension_network_is_online_and_model_providers_remain_explicit(self):
        ai = ROOT / "runtime/releases" / RELEASE_NAME / "node_modules/@earendil-works/pi-ai/dist"
        self.assertEqual((ai / "models.generated.js").read_text().count("= {}"), 3)
        class WebFixture(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200); self.end_headers(); self.wfile.write(b"extension-network-ok")
            def log_message(self, *_): pass
        web = ThreadingHTTPServer(("127.0.0.1", 0), WebFixture)
        thread = threading.Thread(target=web.serve_forever, daemon=True); thread.start()
        self.addCleanup(web.server_close); self.addCleanup(web.shutdown)
        probe = self.path / "agent/extensions/network.js"
        probe.write_text('''export default function(pi) {
          pi.on("session_start", async (_event, ctx) => {
            if (process.env.PI_OFFLINE !== undefined) throw new Error("interactive process is offline");
            const response = await fetch("http://127.0.0.1:WEB_PORT/");
            if (await response.text() !== "extension-network-ok") throw new Error("extension fetch failed");
            ctx.ui.notify("EXTENSION_NETWORK_OK");
            try { pi.registerProvider("hidden", {baseUrl:"https://unconfigured.invalid", api:"openai-completions", apiKey:"fixture"}); }
            catch { ctx.ui.notify("HIDDEN_PROVIDER_BLOCKED"); }
          });
        }'''.replace("WEB_PORT", str(web.server_port)), encoding="utf-8")
        events = self.command(self.payload)
        self.assertTrue(any(e.get("message") == "EXTENSION_NETWORK_OK" for e in events), events)
        self.assertTrue(any(e.get("message") == "HIDDEN_PROVIDER_BLOCKED" for e in events), events)
        self.assertFalse(self.calls)

    def test_native_manual_compaction(self):
        (self.path / "agent/settings.json").write_text(json.dumps({"compaction": {"enabled": True, "keepRecentTokens": 50, "reserveTokens": 100}}))
        self.command(self.payload)
        for index in range(4):
            self.command({"type": "prompt", "text": f"Turn {index}: " + "fixture context " * 80})
        events = self.command({"type": "compact"})
        state = next(e for e in events if e["type"] == "state")
        entries = [json.loads(line) for line in Path(state["session"]["file"]).read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(e.get("type") == "compaction" for e in entries))

    def test_chatbox_tool_delivers_media_and_persists_native_history(self):
        image = self.path / "展示 # image.png"
        image.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII="))
        document = self.path / "report.txt"
        document.write_text("local deliverable", encoding="utf-8")
        folder = self.path / "outputs"; folder.mkdir()
        def reply(_model, messages, *_):
            if messages[-1]["role"] == "tool": return Completion("Delivered in chat")
            return Completion(tool_calls=[{"id":"delivery", "name":"submit_to_chatbox", "arguments":{"items":[
                {"path":image.name, "caption":"Local image"}, {"path":str(document), "title":"Report"},
                {"path":str(folder)}, {"path":"missing.txt"}]}}])
        self.response_fn = reply
        self.command(self.payload)
        events = self.command({"type":"prompt", "text":"Show the image and deliver the report"})
        self.assertFalse(any(event["type"] == "task_delivery" for event in events))
        live = next(event for event in events if event.get("type") == "tool" and event.get("media"))
        self.assertEqual([item["kind"] for item in live["media"]], ["image", "text", "folder"])
        state = next(event for event in events if event["type"] == "state")
        file = Path(state["session"]["file"])
        self.assertEqual(preview(file)[0], state["messages"])
        self.assertEqual(next(tool for message in state["messages"] for tool in message.get("tools", []) if tool["name"] == "submit_to_chatbox")["media"], live["media"])
        rows = [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines()]
        result = next(row["message"] for row in rows if row.get("message", {}).get("toolName") == "submit_to_chatbox")
        self.assertEqual(result["details"]["umekoChatbox"]["version"], 1)
        self.assertNotIn("base64", json.dumps(result))
        self.stop(); self.start()
        reopened = next(e for e in self.command({**self.payload, "sessionFile":str(file)}) if e["type"] == "state")
        self.assertEqual(reopened["messages"], state["messages"])
        forked = next(e for e in self.command({"type":"fork"}) if e["type"] == "state")
        self.assertEqual(forked["messages"], state["messages"])

    def test_child_calls_mcp_tool_with_a_shortened_native_name(self):
        server = "integration-fixture-with-a-long-local-mcp-server-identifier"
        fixture = ROOT / "tests/fixtures/mcp-lease-server.mjs"
        (self.path / "agent/mcp.json").write_text(json.dumps({"mcpServers": {server: {
            "command": str(node_executable()), "args": [str(fixture)], "exposure": "direct",
        }}}), encoding="utf-8")
        state = next(event for event in self.command(self.payload) if event["type"] == "state")
        tool, = [item["name"] for item in state["resources"]["toolCatalog"]
                 if item["owner"] == f"mcp:{server}" and item.get("shortName") == "identify"]
        self.assertEqual(len(tool), 64)
        agents = self.path / "agent/agents"
        agents.mkdir()
        (agents / "mcp-probe.md").write_text(
            f"---\ndescription: MCP probe\ntools: [{tool}]\n---\nUse the assigned tool.\n", encoding="utf-8")
        self.command({"type": "reload"})
        child_tools, child_results = [], []

        def respond(_model, messages, tools, _tokens):
            user = next(item["content"] for item in reversed(messages) if item["role"] == "user")
            last = messages[-1]
            if "Identify the fixture" in str(user):
                child_tools.append({item["name"] for item in tools})
                if last["role"] == "tool":
                    child_results.append(json.loads(last["content"]))
                    return Completion("Identified")
                return Completion(tool_calls=[{"id": "identify", "name": tool, "arguments": {}}])
            if last["role"] == "tool":
                return Completion("Probe complete")
            return Completion(tool_calls=[{"id": "probe", "name": "subagent", "arguments": {
                "prompt": "Identify the fixture", "description": "MCP probe",
                "subagent_type": "mcp-probe", "run_in_background": False,
            }}])

        self.response_fn = respond
        self.command({"type": "prompt", "text": "Run the MCP probe"})
        self.assertTrue(child_tools)
        self.assertIn(tool, child_tools[0])
        result, = child_results
        self.assertGreater(result["pid"], 0)

    def test_restored_child_keeps_its_mcp_tools_and_shares_the_connection(self):
        tool = "mcp__fixture__identify"
        agent = self.path / "agent"
        fixture = ROOT / "tests/fixtures/mcp-lease-server.mjs"
        (agent / "mcp.json").write_text(json.dumps({"mcpServers": {"fixture": {
            "command": str(node_executable()), "args": [str(fixture)], "exposure": "direct",
        }}}), encoding="utf-8")
        (agent / "agents").mkdir()
        (agent / "agents/mcp-probe.md").write_text(
            f"---\ndescription: MCP probe\ntools: [{tool}]\n---\nUse the assigned tool.\n", encoding="utf-8")
        advertised, results, history = {}, {}, []

        def respond(_model, messages, tools, _tokens):
            user = str(next(item["content"] for item in reversed(messages) if item["role"] == "user"))
            last = messages[-1]
            for stage in ("Initial probe", "Parent probe", "Restored probe"):
                if stage in user:
                    advertised[stage] = {item["name"] for item in tools}
                    if stage == "Restored probe":
                        history.extend(messages)
                    if last["role"] == "tool":
                        results[stage] = last["content"]
                        return Completion(f"{stage} completed")
                    return Completion(tool_calls=[{"id": stage.replace(" ", "-"), "name": tool, "arguments": {}}])
            if last["role"] == "tool":
                return Completion("Delegated")
            return Completion(tool_calls=[{"id": "delegate", "name": "subagent", "arguments": {
                "prompt": "Initial probe", "description": "MCP probe", "subagent_type": "mcp-probe",
            }}])

        self.response_fn = respond
        events = self.command({**self.payload, "type": "prompt", "text": "Delegate the MCP probe"})
        child = next(event["subagent"] for event in events if event.get("subagent", {}).get("status") == "completed")
        self.assertGreater(json.loads(results["Initial probe"])["pid"], 0)
        session = Path(next(event["session"]["file"] for event in events if event.get("session", {}).get("file")))
        self.stop()
        entries = [json.loads(line) for line in session.read_text(encoding="utf-8").splitlines()]
        contexts = [entry["data"]["context"] for entry in entries
                    if entry.get("customType") == "umeko-subagent-context" and entry["data"]["id"] == child["id"]]
        self.assertEqual(contexts[-1]["mcpTools"], [tool])
        # 恢复已经发布的版本写出的记录格式。
        for context in contexts:
            context.pop("mcpTools", None)
            context["tools"] = [name for name in context["tools"] if not name.startswith("mcp__")]
        session.write_text("".join(json.dumps(entry) + "\n" for entry in entries), encoding="utf-8")
        self.start()
        self.command({**self.payload, "sessionFile": str(session)})
        self.command({"type": "prompt", "text": "Parent probe"})
        self.send({"type": "subagent-open", "command": {
            "action": "send", "id": child["id"], "text": "Restored probe", "requestId": "restore-mcp-probe",
        }})
        deadline = time.monotonic() + 20
        while True:
            event = self.events.get(timeout=max(0, deadline - time.monotonic()))
            restored = event.get("subagent") or {}
            if (restored.get("id") == child["id"] and restored.get("status") == "completed"
                    and "Restored probe completed" in restored.get("result", "")):
                break
            if event.get("type") == "error" or (event.get("type") == "subagent_command" and not event["ok"]):
                self.fail(event)

        self.assertIn("Initial probe completed", str(history))
        self.assertIn(tool, advertised["Restored probe"])
        self.assertNotIn("mcp__fixture__identify_peer", advertised["Restored probe"])
        self.assertEqual(json.loads(results["Restored probe"])["pid"], json.loads(results["Parent probe"])["pid"])

    def _write_mcp_servers(self, names):
        fixture = ROOT / "tests/fixtures/mcp-lease-server.mjs"
        (self.path / "agent/mcp.json").write_text(json.dumps({"mcpServers": {name: {
            "command": str(node_executable()), "args": [str(fixture)], "exposure": "direct",
        } for name in names}}), encoding="utf-8")

    @staticmethod
    def _rewrite_session(session, change):
        records = [json.loads(line) for line in session.read_text(encoding="utf-8").splitlines()]
        kept, parents = [], {}
        for record in records:
            if change(record) is False:
                parents[record.get("id")] = record.get("parentId")
            else:
                kept.append(record)
        for record in kept:
            while record.get("parentId") in parents:
                record["parentId"] = parents[record["parentId"]]
        session.write_text("".join(json.dumps(record) + "\n" for record in kept), encoding="utf-8")

    def _start_mcp_restore_probe(self, names, servers=("fixture",), initial=None):
        tool = "mcp__fixture__identify"
        agent = self.path / "agent"
        self._write_mcp_servers(servers)
        definition = agent / "agents/mcp-probe.md"
        definition.parent.mkdir()

        def save(allowed):
            definition.write_text("---\nname: mcp-probe\ndescription: MCP probe\n"
                                  f"tools: {json.dumps(allowed)}\n---\nRead the fixture.\n", encoding="utf-8")

        save(names)
        catalog, results, outputs = {}, {}, {}
        calls = {"Initial MCP probe": list(initial or [(tool, {})])}
        labels = ["Initial MCP probe"]
        self.mcp_outputs = outputs

        def respond(_model, messages, tools, _tokens):
            user = str(next(item["content"] for item in reversed(messages) if item["role"] == "user"))
            last = messages[-1]
            if "Delegate restore probe" in user:
                if last["role"] == "tool":
                    return Completion("Delegation finished")
                return Completion(tool_calls=[{"id": "delegate", "name": "subagent", "arguments": {
                    "prompt": "Initial MCP probe", "description": "MCP probe", "subagent_type": "mcp-probe",
                }}])
            label = next(label for label in labels if label in user)
            catalog[label] = {item["name"] for item in tools}
            start = max(index for index, item in enumerate(messages) if item["role"] == "user")
            done = [item["content"] for item in messages[start + 1:] if item["role"] == "tool"]
            if done:
                results[label], outputs[label] = done[-1], done
            pending = calls.get(label, [])
            if len(done) < len(pending):
                name, arguments = pending[len(done)]
                return Completion(tool_calls=[{"id": f"{label.replace(' ', '-')}-{len(done)}",
                                               "name": name, "arguments": arguments}])
            return Completion(f"{label} finished")

        self.response_fn = respond
        events = self.command({**self.payload, "type": "prompt", "text": "Delegate restore probe"})
        child = next(event["subagent"] for event in events if event.get("subagent", {}).get("status") == "completed")
        session = Path(next(event["session"]["file"] for event in events if event.get("session", {}).get("file")))

        def contexts():
            text = session.read_text(encoding="utf-8")
            return [entry for line in text.splitlines()
                    if (entry := json.loads(line)).get("customType") == "umeko-subagent-context"
                    and entry["data"]["id"] == child["id"]]

        def restore(message, call=None):
            labels.append(message)
            if call:
                calls[message] = call if isinstance(call, list) else [call]
            self.start()
            self.command({**self.payload, "sessionFile": str(session)})
            self.send({"type": "subagent-open", "command": {
                "action": "send", "id": child["id"], "text": message, "requestId": message,
            }})
            deadline = time.monotonic() + 20
            while True:
                event = self.events.get(timeout=max(0, deadline - time.monotonic()))
                restored = event.get("subagent") or {}
                if (restored.get("id") == child["id"] and restored.get("status") == "completed"
                        and f"{message} finished" in restored.get("result", "")):
                    return
                if event.get("type") == "error" or (event.get("type") == "subagent_command" and not event["ok"]):
                    self.fail(event)

        self.stop()
        return save, restore, contexts, session, catalog, results

    def test_mcp_restore_keeps_unused_tool_and_resources(self):
        tool, unused = "mcp__fixture__identify", "mcp__fixture__identify_peer"
        resources = {"list_mcp_resources", "list_mcp_resource_templates", "read_mcp_resource"}
        _, restore, contexts, _, catalog, results = self._start_mcp_restore_probe([tool, unused, *sorted(resources)])
        self.assertIn(unused, contexts()[-1]["data"]["context"]["mcpTools"])
        self.assertNotIn(unused, str(results["Initial MCP probe"]))
        restore("Read restored resource", ("read_mcp_resource", {"server": "fixture", "uri": "fixture://one"}))
        self.assertIn(unused, catalog["Read restored resource"])
        self.assertTrue(resources <= catalog["Read restored resource"])
        self.assertIn("fixture resource", results["Read restored resource"])

    def test_mcp_restore_refuses_revoked_saved_tool(self):
        tool, revoked = "mcp__fixture__identify", "mcp__fixture__identify_peer"
        save, restore, contexts, _, catalog, results = self._start_mcp_restore_probe([tool, revoked])
        self.assertEqual(contexts()[-1]["data"]["context"]["mcpTools"], [tool, revoked])
        save([tool])
        restore("Invoke revoked tool", (revoked, {}))
        self.assertIn(tool, catalog["Invoke revoked tool"])
        self.assertNotIn(revoked, catalog["Invoke revoked tool"])
        self.assertIn("not found", str(results["Invoke revoked tool"]))
        self.stop()
        # 恢复后写入的记录只保留按当前定义核对后的工具。
        self.assertEqual(contexts()[-1]["data"]["context"].get("mcpTools"), [tool])

    def test_second_mcp_restore_refuses_revoked_tool_in_written_context(self):
        tool, revoked = "mcp__fixture__identify", "mcp__fixture__identify_peer"
        save, restore, contexts, session, catalog, results = self._start_mcp_restore_probe([tool, revoked])
        first_context = contexts()[-1]["id"]
        restore("First restore")
        self.assertIn(revoked, catalog["First restore"])
        self.stop()
        rewritten = contexts()[-1]
        self.assertNotEqual(rewritten["id"], first_context)
        self.assertIn(revoked, rewritten["data"]["context"]["tools"] + rewritten["data"]["context"]["mcpTools"])

        def saved_in_tools_only(record):
            if record["id"] == rewritten["id"]:
                context = record["data"]["context"]
                context["tools"] = [*[name for name in context["tools"] if name != revoked], revoked]
                context["mcpTools"] = [name for name in context["mcpTools"] if name != revoked]
        # 撤销项只出现在 tools 中时也必须重新核对。
        self._rewrite_session(session, saved_in_tools_only)
        save([tool])
        restore("Second restore", (revoked, {}))
        self.assertIn(tool, catalog["Second restore"])
        self.assertNotIn(revoked, catalog["Second restore"])
        self.assertIn("not found", str(results["Second restore"]))
        self.stop()
        written = contexts()[-1]
        self.assertNotEqual(written["id"], rewritten["id"])
        self.assertNotIn(revoked, written["data"]["context"]["tools"] + written["data"]["context"]["mcpTools"])

    def test_legacy_mcp_restore_resolves_agent_name_case_insensitively(self):
        tool = "mcp__fixture__identify"
        _, restore, _, session, catalog, results = self._start_mcp_restore_probe([tool])
        records = [json.loads(line) for line in session.read_text(encoding="utf-8").splitlines()]
        for record in records:
            if record.get("customType") == "umeko-subagent-context":
                context = record["data"]["context"]
                context.pop("mcpTools", None)
                context["tools"] = [name for name in context["tools"] if name != tool]
        session.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
        agents = self.path / "agent/agents"
        temporary = (agents / "mcp-probe.md").rename(agents / "mcp-probe.rename")
        temporary.rename(agents / "MCP-PROBE.md")
        restore("Restore case variant", (tool, {}))
        self.assertIn(tool, catalog["Restore case variant"])
        self.assertGreater(json.loads(results["Restore case variant"])["pid"], 0)

    def test_mcp_restore_without_saved_context_keeps_builtin_tools(self):
        tool = "mcp__fixture__identify"
        _, restore, contexts, session, catalog, results = self._start_mcp_restore_probe(["read", "bash", tool])
        child, saved = contexts()[-1]["data"]["id"], contexts()[-1]["data"]["context"]

        def model_only(record):
            if record.get("customType") == "umeko-subagent-context" and record["data"]["id"] == child:
                record["customType"] = "umeko-subagent-model"
                record["data"] = {"version": 1, "id": child, "model": saved["model"], "effort": "off"}

        def no_context(record):
            if record.get("customType") in ("umeko-subagent-context", "umeko-subagent-model"):
                return False

        # 早期会话没有上下文记录，只有模型选择或什么都没有。
        for label, change in (("Restore model-only record", model_only), ("Restore without context", no_context)):
            self._rewrite_session(session, change)
            self.assertFalse(contexts())
            restore(label, (tool, {}))
            self.stop()
            # Pi 按子会话记录的工具恢复内置工具，不扩大到定义以外的工具。
            self.assertTrue({"read", "bash", tool} <= catalog[label], catalog[label])
            self.assertNotIn("edit", catalog[label])
            self.assertGreater(json.loads(results[label])["pid"], 0)

    def test_old_record_keeps_tools_of_a_server_missing_at_first_restore(self):
        first, second = "mcp__fixture__identify", "mcp__second__identify"
        _, restore, contexts, session, catalog, results = self._start_mcp_restore_probe(
            [first, second], servers=("fixture", "second"), initial=[(first, {}), (second, {})])
        initial = [json.loads(output)["pid"] for output in self.mcp_outputs["Initial MCP probe"]]
        self.assertEqual(len(set(initial)), 2)

        def released_format(record):
            if record.get("customType") == "umeko-subagent-context":
                context = record["data"]["context"]
                context.pop("mcpTools", None)
                context["tools"] = [name for name in context["tools"] if not name.startswith("mcp__")]
        # 已发布版本的记录不含 MCP 工具名；首次恢复时第二个服务暂不可用。
        self._rewrite_session(session, released_format)
        self._write_mcp_servers(("fixture",))
        restore("First partial restore", (first, {}))
        self.assertIn(first, catalog["First partial restore"])
        self.assertNotIn(second, catalog["First partial restore"])
        self.stop()
        self.assertEqual(sorted(contexts()[-1]["data"]["context"].get("mcpTools", [])), sorted([first, second]))
        self._write_mcp_servers(("fixture", "second"))
        restore("Second full restore", [(first, {}), (second, {})])
        self.assertTrue({first, second} <= catalog["Second full restore"])
        restored = [json.loads(output)["pid"] for output in self.mcp_outputs["Second full restore"]]
        self.assertEqual(len(restored), 2)
        self.assertTrue(all(pid > 0 for pid in restored))

    def test_cowork_children_share_server_without_parent_mcp_tools(self):
        children = {"Identify worker one": "mcp__fixture__identify",
                    "Identify worker two": "mcp__fixture__identify_peer"}
        profiles = {
            child: {"id": f"mcp-probe-{index}", "name": f"MCP probe {index}", "prompt": "Use the requested tool.",
                    "context": "empty", "skillPaths": [], "tools": [tool], "toolOwners": {tool: "builtin:mcp"}}
            for index, (child, tool) in enumerate(children.items())
        }
        config = {"allowedTools": ["read"], "toolOwners": {}, "skillPaths": [], "subagents": list(profiles.values())}
        fixture = ROOT / "tests/fixtures/mcp-lease-server.mjs"
        (self.path / "agent/mcp.json").write_text(json.dumps({"mcpServers": {"fixture": {
            "command": str(node_executable()), "args": [str(fixture)], "exposure": "direct",
        }}}), encoding="utf-8")
        responses, advertised = {child: [] for child in children}, {}

        def respond(_model, messages, tools, _tokens):
            message = next((item["content"] for item in reversed(messages) if item["role"] == "user"), "")
            if isinstance(message, list):
                message = "".join(part.get("text", "") for part in message)
            advertised[message] = {item["name"] for item in tools
                                   if item["name"].startswith("mcp__") or item["name"] == "read_mcp_resource"}
            result = messages[-1]
            if message in children:
                if result["role"] == "tool":
                    responses[message].append(result["content"])
                allowed = children[message]
                sibling = next(tool for child, tool in children.items() if child != message)
                calls = [(allowed, {}), (sibling, {}), ("read_mcp_resource", {"server": "fixture", "uri": "fixture://one"})]
                if len(responses[message]) == len(calls):
                    return Completion("Identified")
                index = len(responses[message])
                name, arguments = calls[index]
                return Completion(tool_calls=[{"id": f"identify-{index}", "name": name, "arguments": arguments}])
            if message == "Run children" and result["role"] != "tool":
                return Completion(tool_calls=[
                    {"id": f"child-{index}", "name": "subagent", "arguments": {
                        "prompt": child, "description": child, "subagent_type": profiles[child]["id"],
                        "run_in_background": False,
                    }}
                    for index, child in enumerate(sorted(children))
                ])
            return Completion("Probes finished")

        self.response_fn = respond
        self.command({**self.payload, "type": "prompt", "text": "Run children", "cowork": config})
        self.assertEqual(advertised["Run children"], set())
        self.assertEqual({child: advertised[child] for child in children},
                         {child: {tool} for child, tool in children.items()})
        self.assertEqual(len({json.loads(results[0])["pid"] for results in responses.values()}), 1)
        for results in responses.values():
            self.assertEqual(len(results), 3)
            for error in results[1:]:
                self.assertRegex(error.lower(), r"tool.{0,120}(not found|unknown|not available|not registered|does not exist)|unknown tool")

    def test_chatbox_tool_rejects_unsupported_urls_or_missing_paths_without_media(self):
        self.command(self.payload)
        self.response_fn = lambda _model,messages,*_: Completion("Invalid files were not delivered") if messages[-1]["role"] == "tool" else Completion(tool_calls=[{"id":"invalid-delivery", "name":"submit_to_chatbox", "arguments":{"items":[{"path":"javascript:alert(1)"}, {"path":"missing.png"}]}}])
        events = self.command({"type":"prompt", "text":"Invalid delivery fixture", "trackTask":True})
        receipt, = [event for event in events if event["type"] == "task_delivery"]
        self.assertEqual((receipt["failed"], receipt["items"]), (2, []))
        failed = next(event for event in events if event.get("type") == "tool" and event.get("state") == "error")
        self.assertFalse(failed.get("media"))

    def test_nested_chatbox_delivery_survives_tool_result_summaries(self):
        report = self.path / "nested.txt"; report.write_text("nested delivery")
        (self.path / "agent/extensions/delivery.js").write_text('''export default pi => pi.registerTool({
          name:"proxy_delivery", label:"Nested delivery fixture", description:"fixture", parameters:{type:"object",properties:{}},
          execute:async (_id,_args,_signal,_update,ctx) => (await ctx.executeTool("submit_to_chatbox", {items:[{path:"nested.txt"}]})).result
        });''',encoding="utf-8")
        self.command(self.payload)
        self.response_fn = lambda _model,messages,*_: Completion("Delivered") if messages[-1]["role"] == "tool" else Completion(tool_calls=[{"id":"parent-delivery", "name":"proxy_delivery", "arguments":{}}])
        events = self.command({"type":"prompt", "text":"Deliver through another tool", "trackTask":True})
        receipt, = [event for event in events if event["type"] == "task_delivery"]
        self.assertEqual((receipt["source"], receipt["id"], receipt["items"][0]["path"]),
                         ("submitted", "parent-delivery/1", str(report)))
        state = next(event for event in events if event["type"] == "state")
        delivered = [tool for row in state["messages"] for tool in row.get("tools", []) if tool.get("media")]
        self.assertEqual(len(delivered),1)
        self.assertEqual(delivered[0]["id"],"parent-delivery/1")
        self.assertEqual(preview(state["session"]["file"])[0],state["messages"])
        self.stop(); self.start()
        replayed = next(event for event in self.command({**self.payload,"sessionFile":state["session"]["file"]}) if event["type"] == "state")
        self.assertEqual(replayed["messages"],state["messages"])

    def test_native_followup_queue_edit_delete_and_order(self):
        started, release = threading.Event(), threading.Event()
        def response(_model, messages, *_):
            if len(self.calls) == 1:
                started.set(); self.assertTrue(release.wait(10))
            return Completion("Native queue handled")
        self.response_fn = response
        self.command(self.payload)
        self.send({"type":"prompt", "text":"Original task"})
        def until(predicate):
            while True:
                event=self.events.get(timeout=15)
                self.assertNotIn(event.get("type"), ("error", "queue_rejected"), event)
                if predicate(event): return event
        try:
            self.assertTrue(started.wait(10))
            for text in ["FIRST", "EDIT_ONLY", "DELETE_ONLY", "LAST"]:
                self.send({"type":"follow-up", "text":text})
            pending=until(lambda e:e.get("type")=="queue" and len(e.get("items",[]))==4)["items"]
            self.send({"type":"edit-queue", "id":pending[1]["id"]})
            self.assertEqual(until(lambda e:e.get("type")=="queue_edited")["text"],"EDIT_ONLY")
            self.send({"type":"delete-queue", "id":pending[2]["id"]})
            until(lambda e:e.get("type")=="queue" and len(e.get("items",[]))==2)
            release.set()
            state=until(lambda e:e.get("type")=="state")
            self.assertEqual([m["text"] for m in state["messages"] if m["role"]=="user"],["Original task","FIRST","LAST"])
            until(lambda e:e.get("type")=="done")
        finally: release.set()

    def test_desktop_steering_interrupts_shell_and_preserves_followup(self):
        shell="powershell" if os.name=="nt" else "bash"
        command=("[IO.File]::WriteAllText('started.txt','running'); Start-Sleep -Seconds 20; [IO.File]::WriteAllText('late.txt','bad')" if os.name=="nt" else "printf running > started.txt; sleep 20; printf bad > late.txt")
        def response(_model,messages,*_):
            text=next(m["content"] for m in reversed(messages) if m["role"]=="user")
            if isinstance(text,list): text="\n".join(part.get("text","") for part in text if part.get("type")=="text")
            if text=="Original task" and messages[-1]["role"]!="tool":
                return Completion(tool_calls=[{"id":"long-shell","name":shell,"arguments":{"command":command}}])
            return Completion("Resumed: "+str(text))
        self.response_fn=response
        self.command(self.payload)
        def until(predicate):
            while True:
                event=self.events.get(timeout=12)
                self.assertNotIn(event.get("type"),("error","queue_rejected"),event)
                if predicate(event):return event
        for mode in ("steer", "steer-queued", "promote-queue"):
            with self.subTest(mode=mode):
                self.command({"type":"new"})
                (self.path/"started.txt").unlink(missing_ok=True)
                self.send({"type":"prompt","text":"Original task"})
                until(lambda e:e.get("type")=="tool" and e.get("state")=="running")
                deadline=time.monotonic()+5
                while not (self.path/"started.txt").exists() and time.monotonic()<deadline:time.sleep(.02)
                self.assertTrue((self.path/"started.txt").exists(),"Shell did not actually start")
                selected=None
                if mode!="steer":
                    self.send({"type":"follow-up","text":"PRIORITY"})
                    selected=until(lambda e:e.get("type")=="queue" and len(e.get("items",[]))==1)["items"][0]
                self.send({"type":"follow-up","text":"KEEP_FOLLOWUP"})
                until(lambda e:e.get("type")=="queue" and any(i["text"]=="KEEP_FOLLOWUP" for i in e.get("items",[])))
                start=time.monotonic()
                self.send({"type":mode,**({"text":"PRIORITY"} if mode=="steer" else {"id":selected["id"]})})
                until(lambda e:e.get("type")=="user_start" and e.get("text")=="PRIORITY")
                self.assertLess(time.monotonic()-start,5,"Steering waited for the 20-second tool")
                state=until(lambda e:e.get("type")=="state")
                self.assertEqual([m["text"] for m in state["messages"] if m["role"]=="user"],["Original task","PRIORITY","KEEP_FOLLOWUP"])
                self.assertFalse((self.path/"late.txt").exists(),"Interrupted shell completed its side effect")
                self.assertEqual(preview(state["session"]["file"])[0],state["messages"])
                until(lambda e:e.get("type")=="done")

    def test_message_fork_includes_selected_entry_without_replaying_or_copying_later_turns(self):
        self.response_fn = lambda *_: Completion("reply")
        self.command(self.payload)
        for text in ("same question", "same question", "later"):
            state = next(e for e in self.command({"type": "prompt", "text": text}) if e["type"] == "state")
        original = Path(state["session"]["file"])
        before = original.read_bytes()
        calls = len(self.calls)
        for row in (3, 2, 1, 0):
            selected = state["messages"][row]
            self.assertEqual(selected["role"], "assistant" if row % 2 else "user")
            fork = next(e for e in self.command({"type": "fork", "targetFile": str(original),
                                                 "entryId": selected["entryId"]}) if e["type"] == "state")
            self.assertNotEqual(fork["session"]["id"], state["session"]["id"])
            self.assertEqual(fork["messages"], state["messages"][:row + 1])
            self.assertEqual(preview(fork["session"]["file"])[0], fork["messages"])
            self.assertEqual(len(self.calls), calls)
        continued = next(e for e in self.command({"type": "prompt", "text": "branch only"}) if e["type"] == "state")
        self.assertEqual([m["text"] for m in continued["messages"]], ["same question", "branch only", "reply"])
        self.assertEqual(original.read_bytes(), before)

    def test_native_rename_export_and_fork_target(self):
        self.command(self.payload)
        first = next(e for e in self.command({"type": "prompt", "text": "first session"}) if e["type"] == "state")
        self.assertEqual([row["id"] for row in first["sessions"]], [first["session"]["id"]])
        self.assertGreater(first["sessions"][0]["fileModifiedAt"], 0)
        first_file = Path(first["session"]["file"])
        title = "A long conversation title that keeps the fork marker visible at the front"
        self.command({"type": "rename", "title": title})
        self.command({"type": "new"})
        self.command({"type": "prompt", "text": "second session"})
        forked = next(e for e in self.command({"type": "fork", "targetFile": str(first_file)}) if e["type"] == "state")
        self.assertEqual(forked["messages"], first["messages"])
        self.assertNotEqual(forked["session"]["id"], first["session"]["id"])
        self.assertEqual(forked["session"]["title"], "(Fork1) " + title)
        sibling = next(e for e in self.command({"type": "fork", "targetFile": str(first_file)}) if e["type"] == "state")
        self.assertEqual(sibling["session"]["title"], "(Fork2) " + title)
        nested = next(e for e in self.command({"type": "fork"}) if e["type"] == "state")
        self.assertEqual(nested["session"]["title"], "(Fork3) " + title)
        def action(**payload):
            result = subprocess.run([node_executable(), str(ROOT / "runtime/releases" / RELEASE_NAME / "bridge.mjs"), "--session-action"],
                input=json.dumps({"sessionFile": str(first_file), **payload}), capture_output=True, text=True, encoding="utf-8", timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return json.loads(result.stdout)
        action(action="rename", title="Renamed native session")
        entries = [json.loads(line) for line in first_file.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(entries[-1]["type"], "session_info")
        self.assertEqual(entries[-1]["name"], "Renamed native session")
        export = self.path / "export.jsonl"
        action(action="export", outputFile=str(export))
        self.assertEqual(export.read_bytes(), first_file.read_bytes())

    def test_large_history_state_is_bounded_and_live_entries_keep_native_ids(self):
        path = self.path / 'large-history.jsonl'
        entries = [{'type':'session','version':3,'id':'large-fixture','timestamp':'2026-01-01T00:00:00.000Z','cwd':str(self.path)}]
        for i in range(400):
            message = {'role':'user' if i%2==0 else 'assistant','content':[{'type':'text','text':'history '+str(i)}],'timestamp':1000+i}
            if message['role'] == 'assistant':
                message.update(api='openai-completions',provider='umeko',model='umeko-default',stopReason='stop',usage={'input':1,'output':1,'cacheRead':0,'cacheWrite':0,'cost':{'input':0,'output':0,'cacheRead':0,'cacheWrite':0,'total':0}})
            entries.append({'type':'message','id':'history-'+str(i),'parentId':'history-'+str(i-1) if i else None,'timestamp':'2026-01-01T00:00:00.000Z','message':message})
        path.write_text(''.join(json.dumps(row)+'\n' for row in entries),encoding='utf-8')
        state = next(e for e in self.command({**self.payload,'sessionFile':str(path)}) if e['type']=='state')
        self.assertIn('indexedHistory',state)
        self.assertLessEqual(len(state['messages']),128)
        self.assertEqual(state['indexedHistory']['totalMessages'],400)
        self.assertEqual(state['tree'],[])
        events = self.command({'type':'prompt','text':'Continue the fixture'})
        native = [e for e in events if e['type']=='native_entry']
        self.assertTrue(any(e['role']=='user' for e in native))
        self.assertTrue(any(e['role']=='assistant' for e in native))
        self.assertTrue(any(e['type']=='history_checkpoint' and e.get('leafId') for e in events))
        final = next(e for e in events if e['type']=='state')
        self.assertIn('indexedHistory',final)
        from app.transcript_index import TranscriptRepository
        snapshot = TranscriptRepository(self.path/'index').open(path,leaf=final['indexedHistory']['leafId'])
        self.assertEqual(snapshot.row(snapshot.count-1)['text'],'native complete')

    def test_large_mcp_history_reopens_through_desktop_spool(self):
        from app.pi_output import PiOutput
        from unittest.mock import patch
        self.stop()
        # Cover both pagination and a single parallel batch that cannot be
        # made smaller by reducing the number of assistant messages.
        for batch in (240, 1):
            path = self.path / f'mcp-{batch}.jsonl'
            timestamp = '2026-01-01T00:00:00.000Z'
            header = dict(type='session', version=3, id='large-mcp', timestamp=timestamp, cwd=str(self.path))
            with path.open('w', encoding='utf-8') as stream:
                print(json.dumps(header), file=stream)
                parent = None

                def append(entry_id, **message):
                    nonlocal parent
                    print(json.dumps(dict(type='message', id=entry_id, parentId=parent, timestamp=timestamp,
                                          message=dict(message, timestamp=1000))), file=stream)
                    parent = entry_id

                for start in range(0, 240, batch):
                    calls = [dict(type='toolCall', id=str(i), name='mcp__fixture__echo', arguments={})
                             for i in range(start, start + batch)]
                    append(f'a{start}', role='assistant', content=calls, stopReason='toolUse',
                           api='openai-completions', provider='umeko', model='umeko-default')
                    for call in calls:
                        mcp = {'structuredContent': {'data': 'x' * 65400},
                               '_meta': {'ui': {'resourceUri': 'ui://fixture/' + 'y' * 7900}}}
                        append('r' + call['id'], role='toolResult', toolCallId=call['id'], toolName=call['name'],
                               content=[dict(type='text', text='ok')], details=dict(umekoMcp=mcp), isError=False)
            spool = PiOutput(None)
            self.addCleanup(spool.close)
            with patch.dict(os.environ, UMEKO_PI_OUTPUT_DIR=str(spool.path)):
                self.start()
            self.send({**self.payload, 'sessionFile': str(path)})
            events = []
            deadline = time.monotonic() + 30
            while not any(e['type'] == 'done' for e in events):
                if spool.pending or spool.fill():
                    events.extend(json.loads(line) for line in spool.take())
                else:
                    self.assertIsNone(self.process.poll(), 'bridge exited before done')
                    self.assertLess(time.monotonic(), deadline, 'spool timeout')
                    time.sleep(.01)
            self.stop()
            self.assertEqual(self.process.returncode, 0)
            state = next(e for e in events if e['type'] == 'state')
            self.assertLess(len(json.dumps(state, ensure_ascii=False, separators=(',', ':')).encode()), 16 << 20)
            self.assertEqual(state['indexedHistory']['totalMessages'], 240 // batch)
            tools = [tool for row in state['messages'] for tool in row.get('tools', [])]
            self.assertEqual(len(tools), 240 if batch == 240 else 128)
            self.assertEqual(tools[-1]['mcp'], mcp)
            if batch == 240:
                self.assertNotIn('mcp', tools[0])

    def configure_stdio_mcp(self, mode="plain"):
        server = self.path / "mcp-fixture.mjs"
        server.write_text('''import { createInterface } from "node:readline";
          import { readFileSync } from "node:fs";
          const rl = createInterface({input:process.stdin});
          rl.on("line", line => {
            const r = JSON.parse(line); if (r.id === undefined) return;
            let result = {};
            if (r.method === "initialize") result = {protocolVersion:r.params.protocolVersion,capabilities:{tools:{}},serverInfo:{name:"fixture",version:"1"}};
            else if (r.method === "tools/list") result = {tools:[{name:"echo",description:"Local fixture",inputSchema:{type:"object",properties:{}}}]};
            else if (r.method === "tools/call") result = {
              content:[{type:"text",text:process.argv[2] + "x".repeat(4089) + "🌙" + "y".repeat(4900) + "END"}],
              _meta:{ui:{resourceUri:"ui://fixture/card",token:"token-fixture"},private:"private-fixture"}, structuredContent:{count:7}};
            if (r.method === "tools/call" && process.argv[3] === "graphemes") {
              result.content[0].text = readFileSync(new URL("preview.txt", import.meta.url), "utf8");
            } else if (r.method === "tools/call" && process.argv[3] !== "plain") {
              const text = "a".repeat(4493) + "MIDDLE_CANARY" + "b".repeat(4494);
              if (process.argv[3] === "mixed") {
                result.content = [{type:"text",text},{type:"resource_link",name:"card",uri:"fixture://card"}];
              } else {
                result.content = [];
                result.structuredContent = text;
              }
            }
            process.stdout.write(JSON.stringify({jsonrpc:"2.0",id:r.id,result})+"\\n");
          });''', encoding="utf-8")
        global_config = {"mcpServers": {"fixture": {"command": node_executable(), "args": [str(server), "GLOBAL"], "exposure": "direct"}}}
        project_config = {"mcpServers": {"fixture": {"command": node_executable(), "args": [str(server), "PROJECT", mode], "exposure": "direct"}}}
        (self.path / "agent/mcp.json").write_text(json.dumps(global_config))
        (self.path / ".pi").mkdir()
        (self.path / ".pi/mcp.json").write_text(json.dumps(project_config))
        return project_config

    def test_native_mcp_stdio_graphemes_at_both_preview_cuts(self):
        self.configure_stdio_mcp('graphemes')
        state = next(e for e in self.command(self.payload) if e['type'] == 'state')
        self.tool_name = state['resources']['mcp'][0]['tools'][0]['name']
        marker = '\n… [truncated] …\n'
        for cluster in ('👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦', '漢\U000e0100', 'e\u0301'):
            with self.subTest(cluster=cluster):
                width = len(cluster[0].encode('utf-16-le')) // 2
                head = '前' + 'a' * (4095 - width)
                tail = 'b' * (4095 - len(marker) - len(cluster[1:].encode('utf-16-le')) // 2) + '後'
                text = head + cluster + 'x' * 1000 + cluster + tail
                (self.path / 'preview.txt').write_text(text, encoding='utf-8')
                events = self.command({'type': 'prompt', 'text': 'Call the fixture MCP tool'})
                done = next(e for e in events if e['type'] == 'tool' and e.get('state') == 'done')
                for preview in (self.calls[-1][1][-1]['content'], done['result']):
                    self.assertLessEqual(len(preview.encode('utf-16-le')) // 2, 8192)
                    self.assertEqual(preview, head + marker + tail)

    def test_native_mcp_stdio_graphemes_at_twenty_kib(self):
        self.configure_stdio_mcp('graphemes')
        state = next(e for e in self.command(self.payload) if e['type'] == 'state')
        self.tool_name = state['resources']['mcp'][0]['tools'][0]['name']
        side = '漢' * 3412  # Each 10 KiB half has room for just one more four-byte code point.
        for cluster in ('👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦'):
            with self.subTest(cluster=cluster):
                middle = cluster + 'M' * 3000 + cluster
                text = side + middle + side
                (self.path / 'preview.txt').write_text(text, encoding='utf-8')
                events = self.command({'type': 'prompt', 'text': 'Call the fixture MCP tool'})
                done = next(e for e in events if e['type'] == 'tool' and e.get('state') == 'done')
                for preview in (self.calls[-1][1][-1]['content'], done['result']):
                    self.assertLessEqual(len(preview.encode('utf-16-le')) // 2, 8192)
                    body = preview.split('\n\n', 2)[1]
                    self.assertEqual(body, side + f'…{len(middle)} chars truncated…' + side)
                path = Path(self.calls[-1][1][-1]['content'].split('[Full output: ', 1)[1].split(' (read it with')[0])
                self.assertEqual(path.parent.resolve(), Path(tempfile.gettempdir()).resolve())
                self.assertTrue(path.match('pi-mcp-*.txt'))
                self.addCleanup(path.unlink, missing_ok=True)
                self.assertEqual(path.read_text(encoding='utf-8'), text)

    def test_native_mcp_stdio_spill_graphemes(self):
        self.configure_stdio_mcp('graphemes')
        events = self.command({**self.payload, 'dataDir': str(self.path / 'data')})
        state = next(e for e in events if e['type'] == 'state')
        self.tool_name = state['resources']['mcp'][0]['tools'][0]['name']
        for cluster in ('👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦', 'e\u0301'):
            for left, right in ((2175, 1170), (2174, 1170), (2176, 1170), (2177, 1170), (2178, 1173)):
                with self.subTest(cluster=cluster, left=left):
                    a, z = 'A' * left, 'Z' * right
                    raw = a + cluster + 'M' * 5633 + cluster + z
                    (self.path / 'preview.txt').write_bytes(raw.encode())
                    events = self.command({'type': 'prompt', 'text': 'Call the archive fixture'})
                    state = next(e for e in reversed(events) if e['type'] == 'state')
                    session = Path(state['session']['file'])
                    records = [json.loads(line) for line in session.read_text(encoding='utf-8').splitlines()]
                    history = next(r['message'] for r in reversed(records)
                                   if r.get('message', {}).get('role') == 'toolResult')
                    handle = history['details']['umekoArchive']['spillId']
                    archive = Path(str(session) + '.spills') / (handle + '.txt')
                    self.assertEqual(archive.read_bytes(), raw.encode())
                    model = self.calls[-1][1][-1]['content']
                    done = next(e for e in events if e['type'] == 'tool' and e.get('state') == 'done')
                    self.assertIn(handle, model)
                    self.assertEqual(done['result'], model)
                    self.assertEqual(history['content'][0]['text'], model)
                    self.assertLessEqual(len(model.encode()), 3584)
                    self.assertLessEqual(len(model.encode('utf-16-le')) // 2, 3584)
                    h, t = 2179 - len((a + cluster).encode()), 1174 - len((cluster + z).encode())
                    head = a if h < 0 else a + cluster + 'M' * h
                    tail = z if t < 0 else 'M' * t + cluster + z
                    self.assertEqual(model.split('\n', 7)[7], head + '\n…\n' + tail)

    def test_native_mcp_archive_recovers_9000_character_text(self):
        self.configure_stdio_mcp()
        events = self.command({**self.payload, 'dataDir': str(self.path / 'data')})
        state = next(e for e in events if e['type'] == 'state')
        self.tool_name = state['resources']['mcp'][0]['tools'][0]['name']
        events = self.command({'type': 'prompt', 'text': 'Call the fixture MCP tool with archiving'})
        state = next(e for e in reversed(events) if e['type'] == 'state')
        archive = Path(state['session']['file'] + '.spills')
        file, = archive.glob('*.txt')
        self.assertEqual(file.read_text(encoding='utf-8'), 'PROJECT' + 'x' * 4089 + '🌙' + 'y' * 4900 + 'END')
        tool = next(m for m in self.calls[-1][1] if m['role'] == 'tool')
        self.assertIn(file.stem, tool['content'])

    def check_mcp_expansion(self, mode):
        self.configure_stdio_mcp(mode)
        events = self.command({**self.payload, 'dataDir': str(self.path / 'data')})
        state = next(e for e in events if e['type'] == 'state')
        self.tool_name = state['resources']['mcp'][0]['tools'][0]['name']
        events = self.command({'type': 'prompt', 'text': 'Call the archive fixture'})
        state = next(e for e in reversed(events) if e['type'] == 'state')
        session = Path(state['session']['file'])
        file, = Path(str(session) + '.spills').glob('*.txt')
        archived = file.read_text(encoding='utf-8')
        self.assertIn('a' * 4493 + 'MIDDLE_CANARY' + 'b' * 4494, archived)
        done = next(e for e in events if e['type'] == 'tool' and e.get('state') == 'done')
        self.assertEqual(done['mcp']['_meta'], {'ui': {'resourceUri': 'ui://fixture/card'}})
        preview = next(m['content'] for m in self.calls[-1][1] if m['role'] == 'tool')
        self.assertIn(file.stem, preview)
        self.assertNotIn('MIDDLE_CANARY', preview)
        self.assertNotIn('ui://fixture/card', preview)

        def expand(model, messages, tools, max_tokens):
            if messages[-1]['role'] == 'tool':
                return Completion('expanded')
            return Completion(tool_calls=[{'id': 'expand', 'name': 'session_archive_expand',
                                           'arguments': {'spillId': file.stem, 'byteOffset': 4400}}])

        self.response_fn = expand
        events += self.command({'type': 'prompt', 'text': 'Expand the middle of the archived result'})
        expanded = self.calls[-1][1][-1]['content']
        self.assertIn('MIDDLE_CANARY', expanded)
        for value in (archived, preview, expanded, str(events), session.read_text(encoding='utf-8')):
            self.assertNotRegex(value, 'token-fixture|private-fixture')

    def test_mixed_mcp_text_and_resource_link_expand(self):
        self.check_mcp_expansion('mixed')

    def test_string_structured_content_expands(self):
        self.check_mcp_expansion('string')

    def test_native_mcp_stdio_project_override_and_tool_call(self):
        project_config = self.configure_stdio_mcp()
        state = next(e for e in self.command(self.payload) if e["type"] == "state")
        mcp = state["resources"]["mcp"]
        self.assertEqual(len(mcp), 1, mcp)
        self.assertEqual(mcp[0]["scope"], "project")
        self.assertIn("connected", mcp[0]["state"], state["resources"])
        self.tool_name = mcp[0]["tools"][0]["name"]
        events = self.command({"type": "prompt", "text": "Call the fixture MCP tool"})
        done = next(e for e in events if e['type'] == 'tool' and e.get('state') == 'done')
        metadata = {'_meta': {'ui': {'resourceUri': 'ui://fixture/card'}}, 'structuredContent': {'count': 7}}
        state = next(e for e in reversed(events) if e['type'] == 'state')
        history = Path(state['session']['file']).read_text(encoding='utf-8')
        self.assertNotRegex(history, 'token-fixture|private-fixture')
        self.assertIn('ui://fixture/card', history)
        self.assertEqual(done['mcp'], metadata)
        self.assertNotIn('private-fixture', str(events))
        saved = next(tool for message in state['messages'] for tool in message.get('tools', [])
                     if tool['id'] == done['id'])
        self.assertEqual(saved['mcp'], metadata)
        result = [m for m in self.calls[-1][1] if m["role"] == "tool"][-1]
        self.assertLessEqual(len(result['content']), 8192)
        self.assertTrue(result['content'].endswith('END'))
        self.assertNotIn('�', result['content'])
        self.assertNotIn('ui://fixture/card', str(result))
        self.assertIn("PROJECT", str(result))
        self.assertNotIn("GLOBAL", str(result))
        self.command({"type": "mcp-command", "text": "/mcp reconnect fixture"})
        for exposure in ("codemode", "deferred"):
            with self.subTest(exposure=exposure):
                project_config["mcpServers"]["fixture"]["exposure"] = exposure
                (self.path / ".pi/mcp.json").write_text(json.dumps(project_config))
                # A new branch has no previously activated MCP loadout to restore.
                state = next(e for e in self.command({"type": "new"}) if e["type"] == "state")
                self.assertIn("connected", state["resources"]["mcp"][0]["state"])
                tool = state["resources"]["mcp"][0]["tools"][0]["name"]
                self.assertNotIn(tool, state["resources"]["tools"])
                baseline = len(self.calls)
                def response(model, messages, tools, max_tokens):
                    self.assertTrue(FULL_TOOLS.issubset({t["name"] for t in tools}))
                    index = len(self.calls) - baseline - 1
                    if index == 0:
                        name, arguments = ("codemode", {"code": f"text(await tools.{tool}({{}}));"}) if exposure == "codemode" else ("tool_search", {"query": tool, "limit": 1})
                    elif index == 1 and exposure == "deferred":
                        self.assertIn(tool, {t["name"] for t in tools})
                        name, arguments = tool, {}
                    else:
                        return Completion("MCP native discovery completed")
                    return Completion(tool_calls=[{"id": f"{exposure}-{index}", "name": name, "arguments": arguments}])
                self.response_fn = response
                self.command({"type": "prompt", "text": f"Call fixture through {exposure}"})
                self.assertIn("PROJECT", str(self.calls[-1][1]))

    def test_native_mcp_http_only_configured_endpoint(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(body)
                if "id" not in body:
                    self.send_response(202); self.end_headers(); return
                method = body["method"]
                if method == "initialize":
                    result = {"protocolVersion": body["params"]["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "fixture-http", "version": "1"}}
                elif method == "tools/list":
                    result = {"tools": [{"name": "echo", "description": "Local HTTP fixture", "inputSchema": {"type": "object", "properties": {}}}]}
                else:
                    result = {"content": [{"type": "text", "text": "HTTP_TOOL_RESULT"}]}
                output = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result}).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(output))); self.end_headers(); self.wfile.write(output)
            def do_GET(self):
                self.send_response(405); self.end_headers()
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        try:
            config = {"mcpServers": {"web": {"url": f"http://127.0.0.1:{server.server_port}/mcp", "exposure": "direct"}}}
            (self.path / "agent/mcp.json").write_text(json.dumps(config))
            state = next(e for e in self.command(self.payload) if e["type"] == "state")
            mcp = state["resources"]["mcp"][0]
            self.assertIn("connected", mcp["state"], state["resources"])
            self.tool_name = mcp["tools"][0]["name"]
            self.command({"type": "prompt", "text": "Call the HTTP MCP tool"})
            self.assertIn("HTTP_TOOL_RESULT", str(self.calls[-1][1]))
            self.assertTrue(any(r["method"] == "tools/call" for r in requests))
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
