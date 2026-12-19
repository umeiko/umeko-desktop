import copy
import json
import unittest

from app.chat_model import ChatModel


class ChatModelTests(unittest.TestCase):
    def test_group_reply_receipt_renders_once_without_mutating_native_rows(self):
        receipt = {'ok': True, 'operation': 'agent_bus.reply_to_groupchat',
                   'showInConversation': True, 'messageId': 42}
        posted = {'name': 'reply_to_groupchat', 'id': 'a', 'state': 'done',
                  'arguments': {'text': '  定向回复正文  '}, 'result': json.dumps(receipt)}
        rejected = {**posted, 'id': 'b', 'state': 'error'}
        broadcast = {**posted, 'id': 'c', 'result': json.dumps({**receipt, 'showInConversation': False})}
        ordinary = {'role': 'assistant', 'text': '保留正常回复'}
        launch = {'name': 'subagent', 'id': 'launch', 'state': 'done', 'subagent': {'id': 'child'}}
        resumes = [{**launch, 'id': f'resume-{number}',
                    'subagent': {'id': 'child', 'resumeCall': True},
                    'arguments': {'resume': 'child', 'prompt': f'Follow-up {number}'},
                    'result': 'Continued work'} for number in (1, 2)]
        native = [{'role': 'assistant', 'tools': [rejected, launch, posted, resumes[0],
                                                 posted, broadcast, resumes[1]]}, ordinary]
        original = copy.deepcopy(native)
        row, = ChatModel.project(native)
        replies = [step for step in row['activity'] if step.get('groupReply')]
        self.assertEqual([step['text'] for step in replies], ['定向回复正文'])
        self.assertEqual([child['id'] for step in row['activity'] if step['kind'] == 'subagents'
                          for child in step['agents']], ['child'])
        self.assertEqual([tool for step in row['activity'] if step['kind'] == 'tools'
                          for tool in step['tools'] if tool['id'].startswith('resume-')], resumes)
        self.assertEqual(row['activity'][-1]['text'], ordinary['text'])
        self.assertEqual(native, original)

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
