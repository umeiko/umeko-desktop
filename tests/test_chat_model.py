import copy
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from app.chat_model import ChatModel
from app.transcript_index import FRAGMENT_CHARS, TranscriptRepository


class ChatModelTests(unittest.TestCase):
    def test_incremental_tool_turn_keeps_one_avatar_across_group_splits(self):
        model = ChatModel()
        messages = [{'role': 'user', 'text': 'task'}]

        def check():
            rows = [row for row in model.rows if row['role'] == 'assistant']
            self.assertEqual(sum(not row.get('continuation') for row in rows), 1)
            self.assertTrue(all(row.get('_chain_tools') for row in rows[1:]))
            self.assertEqual([row.get('segmentLast', True) for row in rows],
                             [False] * (len(rows) - 1) + [True])

        for turn in range(38):
            with self.subTest(turn=turn):
                messages.append({'role': 'assistant', 'tools': [{'id': str(turn), 'state': 'running'}]})
                model.update(messages, dirty_from=len(messages) - 1)
                check()
                messages[-1]['tools'][0]['state'] = 'done'
                model.update(messages, dirty_from=len(messages) - 1)
                check()
                messages[-1]['text'] = 'tool result received'
                model.update(messages, dirty_from=len(messages) - 2)
                check()
                if turn == 33:
                    messages[1]['tools'][0]['result'] = 'late result'
                    model.update(messages, dirty_from=1)
                    check()

        messages.append({'role': 'assistant', 'text': 'finished'})
        with patch.object(model, 'project', wraps=model.project) as project:
            model.update(messages, dirty_from=len(messages) - 1)
            self.assertEqual(len(project.call_args.args[0]), len(messages) - 33)
        check()
        model.update(messages)
        check()

    def test_incremental_group_respects_user_error_and_compaction_boundaries(self):
        for boundary in (
            {'role': 'user', 'text': 'next task'},
            {'role': 'assistant', 'text': 'failed', 'error': True},
            {'role': 'assistant', 'customType': 'umeko-compaction', 'text': 'compacted'},
        ):
            with self.subTest(boundary=boundary):
                model = ChatModel()
                messages = [{'role': 'assistant', 'tools': [{'id': 'first'}]}, boundary,
                            {'role': 'assistant', 'tools': [{'id': 'next'}]}]
                model.update(messages)
                messages[-1]['text'] = 'new answer'
                model.update(messages, dirty_from=2)
                self.assertEqual(len(model.rows), 3)
                self.assertFalse(model.rows[1].get('continuation'))
                self.assertFalse(model.rows[2].get('continuation'))

    def test_live_tail_continues_tools_from_paged_checkpoint_without_loading_rows(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'conversation.jsonl'
            entries = [
                {'type': 'session', 'id': 'fixture'},
                {'type': 'message', 'id': 'user', 'message': {'role': 'user', 'content': 'task'}},
                {'type': 'message', 'id': 'tool', 'parentId': 'user', 'message': {
                    'role': 'assistant', 'content': [
                        {'type': 'toolCall', 'id': 'read', 'name': 'read', 'arguments': {}}]}},
                {'type': 'message', 'id': 'text', 'parentId': 'tool', 'message': {
                    'role': 'assistant', 'content': 'x' * (FRAGMENT_CHARS + 1)}},
            ]
            path.write_text(''.join(json.dumps(entry) + '\n' for entry in entries), encoding='utf-8')
            snapshot = TranscriptRepository(Path(directory) / 'index').open(path)
            last = snapshot.count - 1
            archived_row = snapshot.row(last)
            self.assertFalse(archived_row['tools'])

            for partial in (False, True):
                with self.subTest(partial=partial):
                    model = ChatModel()
                    self.addCleanup(model.close)
                    with patch.object(model, 'requestRange'):
                        model.set_snapshot(replace(snapshot, partial=partial))
                    messages = [{'role': 'assistant', 'text': 'tool follow-up'}]
                    with patch('app.transcript_index.connect', side_effect=AssertionError('unexpected index I/O')):
                        model.update(messages)
                        self.assertTrue(model.rows[0]['continuation'])
                        self.assertTrue(model.rows[0]['_chain_tools'])
                        model._prepared[last] = archived_row
                        self.assertFalse(model.message(last)['segmentLast'])
                        messages[0]['tools'] = [{'id': 'live'}]
                        model.update(messages, dirty_from=0)
                        self.assertTrue(model.rows[0]['continuation'])
                        model.update([{'role': 'user', 'text': 'next task'}])
                        self.assertTrue(model.message(last)['segmentLast'])
                    self.assertTrue(archived_row['segmentLast'])

    def test_chunked_group_keeps_nonfinal_fragments_and_continues_without_local_tools(self):
        model = ChatModel()
        messages = [{'role': 'assistant', 'tools': [{'id': 'read'}]}]
        messages.extend({'role': 'assistant', 'text': 'step'} for _ in range(14))
        messages.append({'role': 'assistant', 'text': 'x' * FRAGMENT_CHARS})
        messages.append({'role': 'assistant', 'text': 'continued'})
        model.update(messages)
        self.assertGreater(len(model.rows), 2)
        self.assertTrue(all(row['_chunked'] and not row['segmentLast'] for row in model.rows[:-1]))
        self.assertFalse(model.rows[-2]['tools'])
        messages[-1]['text'] += ' stream'
        model.update(messages, dirty_from=16)
        self.assertTrue(model.rows[-1]['continuation'])
        self.assertTrue(model.rows[-1]['_chain_tools'])
        self.assertTrue(model.rows[-1].get('segmentLast', True))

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
