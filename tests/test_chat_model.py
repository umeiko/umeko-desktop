import copy
import json
import unittest

from app.chat_model import ChatModel
from app.transcript_index import GROUP_MESSAGES, FRAGMENT_CHARS, FOLDED_CHARS, estimated_height


class ChatModelTests(unittest.TestCase):
    def test_mcp_json_null_in_inline_and_deferred_qt_activity(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtQml import QJSEngine
        app = QCoreApplication.instance() or QCoreApplication([])
        model = ChatModel()
        self.addCleanup(model.close)
        values = [None, {'k': None, 'b': [None, 1]}, [None, 1], False, 0, 'text', 10**20, 'x\ud800']
        tools = [{'id': str(i), 'name': 'mcp__test__read', 'mcp': {'structuredContent': value}}
                 for i, value in enumerate(values)]
        model.update([{'role': 'assistant', 'tools': tools}])
        engine = QJSEngine()
        engine.globalObject().setProperty('chat', engine.newQObject(model))
        engine.globalObject().setProperty('role', int(model.MessageRole))
        for source in ('chat.activityDetail(0, 0)', 'chat.data(chat.index(0, 0), role).activity[0]',
                       'chat.data(chat.index(0, 0), role)'):
            with self.subTest(source=source):
                result = engine.evaluate(f'var v = {source}.tools.map(t => t.mcp.structuredContent);'
                                         'JSON.stringify([v[0] === null, v[1].k === null, v[2][0] === null, v])')
                self.assertFalse(result.isError(), result.toString())
                self.assertEqual(json.loads(result.toString()), [True, True, True, [*values[:6], str(10**20), 'x�']])
        self.assertEqual(model.rows[0]['tools'][0]['mcp'], {'structuredContent': None})

    def test_mcp_activity_detail_is_safe_for_qt_javascript(self):
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtQml import QJSEngine
        app = QCoreApplication.instance() or QCoreApplication([])
        model = ChatModel()
        self.addCleanup(model.close)
        model.update([{'role': 'assistant', 'tools': [{'id': 'id', 'name': 'mcp__test__read',
                      'mcp': {'structuredContent': [10**20, -(2**53), 2**53 - 1, False]}}]}])
        engine = QJSEngine()
        engine.globalObject().setProperty('chat', engine.newQObject(model))
        result = engine.evaluate('JSON.stringify(chat.activityDetail(0,0).tools[0].mcp.structuredContent)')
        self.assertEqual(result.toString(), '["100000000000000000000","-9007199254740992",9007199254740991,false]')

    def test_continuous_work_uses_one_header_despite_hidden_text_or_step_count(self):
        for name, count, reasoning, result in (
                ('bash', 10, 800, 3000), ('analyze_image', 13, 1350, 4700),
                ('bash', 10, 3000, 0), ('bash', 40, 10, 10)):
            with self.subTest(name=name, calls=count, reasoning=reasoning):
                messages = [{'role':'assistant', 'thinking':'x' * reasoning, 'stopReason':'toolUse',
                             'tools':[{'id':str(i), 'name':name if i % 4 == 3 else 'bash',
                                       'state':'done', 'result':'y' * result}]} for i in range(count)]
                model = ChatModel()
                model.update(messages)
                row, = model.rows
                self.assertEqual([s['kind'] for s in row['activity']], ['thinking', 'tools'] * count)
                self.assertEqual([t['id'] for t in row['tools']], list(map(str, range(count))))
                self.assertEqual(estimated_height(row), estimated_height({'activity':row['activity'][:4]}))
                self.assertEqual(row['tools'][-1]['result'], 'y' * result)
                model.close()

    def test_long_reasoning_and_prose_have_independent_limits(self):
        model = ChatModel()
        thought = 'a' * (FRAGMENT_CHARS * 2 + 1)
        messages = [{'role':'assistant', 'thinking':thought, 'tools':[{'name':'read', 'id':'t'}]},
                    {'role':'assistant', 'text':'b' * (FRAGMENT_CHARS + 1)}]
        model.update(messages)
        steps = [step for row in model.rows for step in row['activity']]
        self.assertTrue(all(len(s.get('text', '')) <= FRAGMENT_CHARS for s in steps))
        self.assertEqual(''.join(s['text'] for s in model.rows[0]['activity'] if s['kind'] == 'thinking'), thought)
        self.assertEqual(model.rows[0]['tools'], messages[0]['tools'])
        self.assertEqual(''.join(row['text'] for row in model.rows), messages[-1]['text'])
        messages[0]['thinking'] = 'a' * (FOLDED_CHARS * 2)
        model.update(messages)
        self.assertGreater(len(model.rows), 2)
        self.assertTrue(all(len(row.get('thinking', '')) <= FOLDED_CHARS for row in model.rows))
        model.close()

    def test_long_process_defers_payload_and_stops_at_visible_media(self):
        model = ChatModel()
        messages = []
        for i in range(142):
            messages.append({'role':'assistant', 'thinking':'checking ' * 100,
                             'tools':[{'name':'analyze_image' if i % 4 == 3 else 'bash',
                                       'id':str(i), 'state':'done', 'result':'private detail ' * 230}]})
            if i % 8 == 7:
                messages.append({'role':'notice', 'customType':'umeko-background-job-result',
                                 'backgroundJobs':[{'id':str(i), 'status':'completed', 'command':'run'}]})
        model.update(messages)
        row, = model.rows
        data = model.data(model.index(0), model.MessageRole)
        self.assertEqual(len(row['tools']), 142)
        self.assertEqual(sum(len(s.get('jobs', [])) for s in data['activity']), 17)
        self.assertNotIn('private detail', repr(data))
        self.assertEqual(model.activityDetail(0, len(row['activity']) - 1)['tools'][0]['result'],
                         messages[-1]['tools'][0]['result'])
        messages.append({'role':'assistant', 'tools':[{'name':'submit_to_chatbox', 'id':'file',
                         'media':[{'kind':'file', 'path':'report.html', 'title':'Report'}]}]})
        messages.append({'role':'assistant', 'thinking':'next', 'tools':[{'name':'read', 'id':'last'}]})
        model.update(messages, dirty_from=len(messages) - 2)
        self.assertEqual(model.rows[0]['activity'][-1]['kind'], 'media')
        self.assertEqual(model.rows[1]['activity'][0]['kind'], 'thinking')
        model.close()

    def test_incremental_background_receipts_preserve_bounded_chain_headers(self):
        model = ChatModel()
        messages = []
        for i in range(GROUP_MESSAGES * 2 + 7):
            if i and i % 4 == 0:
                row = {'role':'notice', 'customType':'umeko-background-job-result',
                       'backgroundJobs':[{'id':str(i), 'status':'completed', 'command':'echo ok'}]}
            else:
                row = {'role':'assistant', 'thinking':'checking', 'stopReason':'toolUse',
                       'tools':[{'id':str(i), 'name':'bash'}]}
            messages.append(row)
            model.update(messages, dirty_from=i)
            self.assertEqual(sum(not msg.get('continuation') for msg in model.rows), 1, i)
            self.assertEqual(sum(msg.get('segmentLast', True) for msg in model.rows), 1, i)
        messages.append({'role':'assistant', 'text':'finished', 'stopReason':'stop'})
        model.update(messages, dirty_from=len(messages)-1)
        fresh = ChatModel()
        fresh.update(messages)
        self.assertEqual(model.rows, fresh.rows)
        self.assertEqual(model.rows[-1]['text'], 'finished')
        self.assertNotIn('continuation', messages[GROUP_MESSAGES])

    def test_background_results_are_ordered_steps_not_extra_tool_calls(self):
        jobs = [{'id': state, 'command': 'echo hello', 'status': state, 'output': {'stdout': 'hello'}}
                for state in ('completed', 'killed', 'failed')]
        receipt = {'role': 'notice', 'entryId': 'r', 'customType': 'umeko-background-job-result',
                   'backgroundJobs': jobs, 'text': ''}
        start = {'role': 'assistant', 'entryId': 'a', 'text': 'Checking', 'thinking': 'prepare',
                 'tools': [{'id': 't', 'name': 'bash'}], 'stopReason': 'toolUse'}
        messages = [start, receipt, {'role': 'assistant', 'text': 'Done', 'entryId': 'end', 'stopReason': 'stop'}]
        original = copy.deepcopy(messages)
        model = ChatModel()
        source = messages[:1]
        model.update(source)
        source.append(receipt)
        model.update(source, dirty_from=1)
        self.assertEqual(model.rows[0]['text'], 'Checking')
        source.append(messages[-1])
        model.update(source, dirty_from=2)
        row, = model.rows
        self.assertEqual(row['_entries'], ['a', 'r', 'end'])
        self.assertEqual([step['kind'] for step in row['activity']], ['thinking', 'text', 'tools', 'backgroundJobs', 'text'])
        self.assertEqual(row['activity'][3]['jobs'], jobs)
        self.assertEqual(row['tools'], start['tools'])
        self.assertEqual(row['text'], 'Done')
        self.assertEqual(model.row_for_entry('r'), 0)
        self.assertEqual(messages, original)

        for boundary in ({'role': 'user', 'text': 'next'}, messages[-1],
                         {'role': 'assistant', 'error': True, 'text': 'failure'},
                         {'role': 'assistant', 'customType': 'umeko-compaction'}):
            rows = ChatModel.project([boundary, receipt])
            self.assertEqual([r['role'] for r in rows], [boundary['role'], 'notice'])
        chunks = ChatModel.project([start, receipt, messages[-1]], max_group=1)
        self.assertTrue(all(row.get('continuation') for row in chunks[1:]))
        self.assertEqual(chunks[-1]['text'], 'Done')

    def test_auth_error_is_actionable_and_survives_repeated_formatting(self):
        from app.provider_errors import diagnostic_notice, AUTH_FAILURE, OLD_KEY_FAILURE
        marker = ' [Umeko:12345678-1234-1234-1234-123456789abc]'
        for message, expected in [('供应商返回 HTTP 401：invalid key echoed-secret', AUTH_FAILURE),
                                  ('展开密钥后的请求头值无效或超过 4096 字符', OLD_KEY_FAILURE)]:
            for detail in [message, diagnostic_notice(message)]:
                row = ChatModel.project([{'role':'assistant', 'text':'', 'error':True,
                                          'errorMessage': detail + marker}])[0]
                self.assertEqual(row['activity'][0]['text'], expected)
                self.assertNotIn('echoed-secret', row['activity'][0]['text'])
                self.assertFalse(row.get('stagedContinueAvailable'))

    def test_partial_response_keeps_failure_separate_and_request_details_discoverable(self):
        identifier = '12345678-1234-1234-1234-123456789abc'
        failure = 'Provider failed [Umeko:' + identifier + ']'
        messages = [{'role':'assistant', 'text':'```rust\nfn main() {}\n```',
                     'thinking':'plan', 'error':True, 'errorMessage':failure, 'stopReason':'error'}]
        original = copy.deepcopy(messages)
        row = ChatModel.project(messages)[0]
        self.assertEqual(row['diagnosticId'], identifier)
        self.assertEqual(row['text'], messages[0]['text'])
        self.assertEqual([step['kind'] for step in row['activity']], ['thinking','text','text'])
        self.assertFalse(row['activity'][1]['error'])
        self.assertTrue(row['activity'][2]['error'])
        self.assertEqual(row['activity'][2]['text'], '供应商请求失败，请查看请求详情')
        self.assertEqual(messages, original)
        legacy = ChatModel.project([{'role':'assistant','text':failure,'error':True}])[0]
        self.assertEqual(legacy['diagnosticId'], identifier)
        self.assertEqual(len(legacy['activity']), 1)
        empty = ChatModel.project([{'role':'assistant','text':'','error':True,'errorMessage':failure}])[0]
        self.assertEqual(empty['diagnosticId'], identifier)
        self.assertTrue(empty['activity'][0]['error'])

    def test_plain_failures_and_report_markers_in_successful_text_are_not_confused(self):
        row = ChatModel.project([{'role':'assistant','text':'partial', 'error':True,
                                 'errorMessage':'Connection timeout'}])[0]
        self.assertEqual([(step['text'], step['error']) for step in row['activity']],
                         [('partial',False),('Connection timeout',True)])
        text = 'Example [Umeko:12345678-1234-1234-1234-123456789abc]'
        row = ChatModel.project([{'role':'assistant','text':text}])[0]
        self.assertNotIn('diagnosticId', row)
        self.assertEqual(row['text'], text)

    def test_length_continuations_keep_markdown_and_completed_tools_intact(self):
        messages = [
            {'role':'assistant', 'text':'Inspect', 'tools':[{'id':'one'}]},
            {'role':'assistant', 'thinking':'plan', 'text':'```rust\nfn ma', 'stopReason':'length'},
            {'role':'assistant', 'thinking':'check', 'text':'in() {}\n```', 'stopReason':'stop'},
        ]
        original = copy.deepcopy(messages)
        row = ChatModel.project(messages)[0]
        self.assertEqual(row['text'], '```rust\nfn main() {}\n```')
        self.assertEqual([s['kind'] for s in row['activity']], ['text','tools','thinking','text'])
        self.assertEqual(row['activity'][-1]['text'], row['text'])
        self.assertEqual(row['activity'][-2]['text'], 'plancheck')
        self.assertEqual(messages, original)
        self.assertEqual(len(ChatModel.project([
            {'role':'assistant','text':'partial','stopReason':'length'},
            {'role':'user','text':'different task'},
            {'role':'assistant','text':'new answer'}])), 3)

    def test_questions_use_display_rows_and_do_not_refresh_during_streaming(self):
        from app.message_attachments import attachment_prompt
        model = ChatModel()
        changes = []
        model.questionsChanged.connect(lambda: changes.append(1))
        messages = [
            {'role':'user','text':'  First\nquestion  '},
            {'role':'assistant','text':'inspect','tools':[{'id':'read'}]},
            {'role':'assistant','text':'answer'},
            {'role':'user','text':attachment_prompt('', [{'kind':'file','path':'/tmp/report.pdf'}])},
            {'role':'assistant','text':''},
        ]
        model.update(messages)
        self.assertEqual(model.questions, [{'row':0,'title':'First question'}, {'row':2,'title':'report.pdf'}])
        for i in range(50):
            messages[-1]['text'] += ' streamed'
            model.update(messages)
        self.assertEqual(len(changes), 1)
        messages[0]['text'] = 'Edited question'
        model.update(messages)
        self.assertEqual(model.questions[0]['title'], 'Edited question')
        model.update([])
        self.assertEqual(model.questions, [])

    def test_attachment_tags_project_old_history_without_altering_native_prompt(self):
        from app.message_attachments import attachment_prompt
        raw = attachment_prompt("Describe these files", [{"kind":"file", "path":r"D:\fixture\Kimi Code.lnk"}, {"kind":"folder", "path":"/tmp/example folder"}])
        rows = ChatModel.project([{"role":"user", "text":raw}])
        self.assertEqual(rows[0]["text"], "Describe these files")
        self.assertEqual([a["name"] for a in rows[0]["attachments"]], ["Kimi Code.lnk", "example folder"])
        self.assertEqual(rows[0]["attachments"][0]["path"], r"D:\fixture\Kimi Code.lnk")
        self.assertIn("附件（用户提供的路径", raw)
        only = ChatModel.project([{"role":"user", "text":attachment_prompt("", [{"kind":"image", "path":"/tmp/picture.png"}])}])[0]
        self.assertEqual(only["text"], "")
        self.assertEqual(only["attachments"][0]["name"], "picture.png")
        malformed = raw + "\nThis extra paragraph must remain visible."
        self.assertEqual(ChatModel.project([{"role":"user", "text":malformed}])[0]["text"], malformed)
        self.assertEqual(ChatModel.project([{"role":"assistant", "text":raw}])[0]["text"], raw)

    def test_terminal_attachment_round_trip_with_regular_files_and_invalid_references(self):
        from app.message_attachments import attachment_prompt, split_attachments, terminal_attachment
        ref = terminal_attachment({"terminalId": "terminal-ID-abcdef123456", "name": 'build "x"\nline',
                                   "initialFolder": "阅读页"})
        self.assertEqual(ref["name"], 'build "x" line')
        doc = {"kind": "file", "name": "notes.md", "path": "/tmp/notes.md"}
        for question, items in [("", [ref]), ("Please read", [ref, doc]), ("Check", [doc, ref])]:
            prompt = attachment_prompt(question, items)
            self.assertIn('"terminalId": "terminal-ID-abcdef123456"', prompt)
            self.assertEqual(split_attachments(prompt), (question, items))
            row = ChatModel.project([{"role": "user", "text": prompt}])[0]
            self.assertEqual((row["text"], row["attachments"]), (question, items))
            malformed = prompt.replace(ref["path"], "../notes")
            self.assertEqual(split_attachments(malformed), (malformed, []))
            malformed = prompt + "\nMore text"
            self.assertEqual(split_attachments(malformed), (malformed, []))

    def test_tool_sequence_is_one_display_row_without_changing_native_messages(self):
        messages = [
            {"role": "user", "text": "task"},
            {"role": "assistant", "text": "Inspecting files", "tools": [{"id": "one", "name": "read", "state": "done"}]},
            {"role": "assistant", "text": "Updating file", "tools": [{"id": "two", "name": "write", "state": "running"}]},
            {"role": "assistant", "text": "Completed"},
            {"role": "user", "text": "next task"},
        ]
        original = copy.deepcopy(messages)
        model = ChatModel()
        model.update(messages)
        self.assertEqual(len(model.rows), 3)
        self.assertEqual(model.rows[1]["text"], "Completed")
        activity = model.rows[1]["activity"]
        self.assertEqual([step["kind"] for step in activity], ["text", "tools", "text", "tools", "text"])
        self.assertEqual([step["text"] for step in activity if step["kind"] == "text"], ["Inspecting files", "Updating file", "Completed"])
        self.assertEqual(messages, original)
        messages[2]["tools"][0]["state"] = "done"
        model.update(messages)
        self.assertEqual(len(model.rows), 3)
        self.assertEqual(model.rows[1]["tools"][1]["state"], "done")

    def test_web_attachments_keep_full_url_and_restore_as_cards(self):
        from app.message_attachments import attachment_prompt, split_attachments
        url = "https://example.com/page?q=1#section"
        prompt = attachment_prompt("Compare this", [{"kind":"web", "path":url}, {"kind":"file", "path":"/tmp/report.txt"}])
        text, items = split_attachments(prompt)
        self.assertEqual(text, "Compare this")
        self.assertEqual(items[0], {"kind":"web", "path":url, "url":url, "name":"example.com"})
        self.assertEqual(len(items), 2)
        invalid = attachment_prompt("Keep visible", [{"kind":"web", "path":"javascript:alert(1)"}])
        self.assertEqual(split_attachments(invalid), (invalid, []))

    def test_reasoning_and_adjacent_tools_preserve_order_and_stable_offsets(self):
        messages = [
            {"role": "assistant", "thinking": "Check fixtures", "text": "I will run the checks.", "tools": [{"id": "a", "state": "running"}]},
            {"role": "assistant", "text": "", "tools": [{"id": "b", "state": "error"}]},
            {"role": "assistant", "thinking": "Compare the output", "text": "Fixed."},
        ]
        model = ChatModel()
        model.update(messages)
        self.assertEqual(len(model.rows), 1)
        activity = model.rows[0]["activity"]
        self.assertEqual([s["kind"] for s in activity], ["thinking", "text", "tools", "thinking", "text"])
        self.assertEqual([t["id"] for t in activity[2]["tools"]], ["a", "b"])
        self.assertEqual([s["blockOffset"] for s in activity], [0, 10000, 20000, 30000, 40000])
        messages[2]["text"] += " More output."
        model.update(messages)
        self.assertEqual([s["blockOffset"] for s in model.rows[0]["activity"]], [s["blockOffset"] for s in activity])
        self.assertEqual(model.rows[0]["activity"][-1]["text"], "Fixed. More output.")

    def test_reasoning_only_and_no_reasoning_are_distinct(self):
        rows = ChatModel.project([{"role": "assistant", "text": "", "thinking": "Native reasoning"}, {"role": "user", "text": "next"}, {"role": "assistant", "text": "Answer"}])
        self.assertEqual(rows[0]["activity"][0]["kind"], "thinking")
        self.assertEqual(rows[2]["activity"], [{"kind": "text", "text": "Answer", "error": False, "blockOffset": 0}])
