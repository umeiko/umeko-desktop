import json
from types import SimpleNamespace
import unittest

from app.chat_model import ChatModel
from app.context_diagnosis import failure_evidence, repair_prompt, report_evidence
from app.controller import Controller


class RepairTests(unittest.TestCase):
    source = SimpleNamespace(id='original', model='demo', provider='fixture', context_usage={'contextWindow': 64000})

    def test_arbitrary_failure_goes_to_normal_agent_without_canned_opinion(self):
        for error in ('[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol',
                      '上下文过长 32,768 tokens / 50000 tokens [code=context_length_exceeded]',
                      'HTTP 429', 'Something went wrong [E013]', 'X7Ω: 提交失败，未知原因'):
            row = ChatModel.project([
                {'role':'assistant', 'entryId':'tools', 'tools':[{'id':'id', 'name':'read'}]},
                {'role':'assistant', 'entryId':'a1', 'text':'Private partial output',
                 'stopReason':'error', 'errorMessage':error}])[-1]
            key, info = failure_evidence(row)
            self.assertTrue(key)
            prompt = repair_prompt(self.source, info)
            for value in ('original', 'demo', 'a1', error):
                self.assertIn(value, prompt)
            for value in ('类别', '本地初步判断', 'sessions.recover', 'Private partial output'):
                self.assertNotIn(value, prompt)

    def test_report_is_bounded_and_does_not_include_headers_or_request_body(self):
        report = {'request':{'messages':['private conversation']},
                  'http':[{'response':{'status':502, 'headers':{'x-test':'private header'}, 'body':'private page'}}],
                  'summary':'upstream rejected alias. Bearer private-token',
                  'error':{'name':'URLError', 'message':'custom-secret', 'cause':{'message':'SSL peer vanished'}},
                  'streamDiagnostics':{'phase':'waiting_headers', 'durationMs':23, 'raw':'private timing'}}
        result = report_evidence(json.dumps(report))
        prompt = repair_prompt(self.source, {'报错':'API_KEY=abcxyz'}, result, ['custom-secret'])
        for value in ('502', 'upstream rejected alias', 'URLError', 'SSL peer vanished', 'waiting_headers', '23'):
            self.assertIn(value, prompt)
        for value in ('private', 'custom-secret', 'abcxyz'):
            self.assertNotIn(value, prompt)
        for raw in ('', '[]', '{"http":[null]}', 'not a report'):
            self.assertFalse(report_evidence(raw))
        self.assertLess(len(repair_prompt(self.source, {}, report_evidence(json.dumps({'summary':'x'*50000})))), 2500)

    def test_cancelled_and_successful_messages_are_ignored(self):
        for reason in ('aborted', 'stop'):
            row = ChatModel.project([dict(role='assistant', text='error', stopReason=reason)])[-1]
            self.assertFalse(failure_evidence(row)[0])

    def test_replaced_error_cannot_start_a_new_chat(self):
        controller = SimpleNamespace(_view=object(), _repair_source=lambda *args: ('new', {}),
                                     toast=SimpleNamespace(emit=lambda _: None))
        self.assertFalse(Controller.attemptRepair(controller, 'old-view', 2, 'old'))
        self.assertFalse(Controller._start_repair(controller, ('old-view',2,'old'), {}))
