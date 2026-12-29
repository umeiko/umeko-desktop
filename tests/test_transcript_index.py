import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.chat_model import ChatModel, fork_entry_id
from app.pi_sessions import PiSessionPool, SessionState
from app import transcript_index
from app.transcript_index import TranscriptRepository, WeightedLRU, FRAGMENT_CHARS, StaleIndex, Cancelled
from app.transcripts import preview


class TranscriptIndexTests(unittest.TestCase):
    def test_text_limits_and_pages_keep_graphemes(self):
        from app.text_limits import clip_text, text_chunks

        for cluster in ('👩‍💻', '👍🏽', '🇯🇵', '👨‍👩‍👧‍👦', 'e\u0301'):
            with self.subTest(cluster=cluster):
                text = '🌙a' + cluster + 'z🌙'
                self.assertEqual(clip_text(text, 3), '🌙a')
                self.assertEqual(clip_text(text, 3, tail=True), 'z🌙')
                self.assertEqual(list(text_chunks(text, 2)), ['🌙a', cluster, 'z🌙'])
                self.assertEqual(''.join(transcript_index.text_fragments(text, 3)), text)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.file = self.path / 'conversation.jsonl'
        self.repo = TranscriptRepository(self.path / 'cache', cache_bytes=96 * 1024)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, entries):
        self.file.write_text(''.join(json.dumps(entry, ensure_ascii=False) + '\n' for entry in [{'type':'session', 'id':'fixture', 'cwd':str(self.path)}, *entries]), encoding='utf-8')

    def message(self, id, parent, role, text, **values):
        return {'type':'message', 'id':id, 'parentId':parent, 'message':{'role':role, 'content':text, **values}}

    def test_rebuild_version_14_cache_without_subagent_table(self):
        self.write([self.message('u', None, 'user', 'hello')])
        snapshot = self.repo.open(self.file)
        with transcript_index.connect(snapshot.database) as db:
            db.execute('DROP TABLE subagents')
            db.execute("UPDATE meta SET value='14' WHERE key='schema'")
        refreshed = TranscriptRepository(self.path / 'cache').open(self.file)
        self.assertGreater(refreshed.revision, snapshot.revision)
        self.assertEqual(refreshed.subagent_rows, ())
        self.assertEqual(refreshed.row(0)['text'], 'hello')

    def test_legacy_tool_preview_replaces_lone_surrogates_before_clipping(self):
        from app.text_limits import clip_text, text_chunks

        prefix = 'a' * 8191
        entries = [{'type': 'session', 'id': 'fixture', 'cwd': str(self.path)},
                   self.message('a', None, 'assistant', [dict(type='toolCall', id='c', name='read', arguments={})]),
                   self.message('b', 'a', 'toolResult', prefix + '\ud800!', toolCallId='c')]
        raw = ''.join(json.dumps(entry) + '\n' for entry in entries).encode()
        self.file.write_bytes(raw)
        self.assertEqual(preview(self.file)[0][0]['tools'][0]['result'], prefix + '�')
        self.assertEqual(self.file.read_bytes(), raw)
        self.assertEqual(clip_text('x\udfff', 8), 'x�')
        self.assertEqual(list(text_chunks('a\ud800b', 2)), ['a�', 'b'])

    def test_mcp_history_filters_private_ui_and_repairs_surrogates(self):
        metadata = {'_meta': {'ui': {'resourceUri': 'ui://fixture/card', 'token': 'hidden'}, 'private': 'hidden'},
                    'structuredContent': {'bad\ud800': ['a\udfffb', 10**20, 10**20 + 1, '🌙']}}
        entries = [{'type': 'session', 'id': 'fixture', 'cwd': str(self.path)},
                   self.message('a', None, 'assistant', [dict(type='toolCall', id='c', name='mcp__test__list')]),
                   self.message('b', 'a', 'toolResult', 'ok', toolCallId='c', details={'umekoMcp': metadata})]
        self.file.write_text(''.join(json.dumps(e) + '\n' for e in entries), encoding='utf-8')
        tool = self.repo.open(self.file).row(0)['tools'][0]
        self.assertEqual(tool['mcp'], {'_meta': {'ui': {'resourceUri': 'ui://fixture/card'}},
                                       'structuredContent': {'bad�': ['a�b', str(10**20), str(10**20 + 1), '🌙']}})

    def test_batch_snapshots_join_their_own_tool_call_on_reopen(self):
        entries = [self.message("launch", None, "assistant", [
            dict(type="toolCall", id="plan", name="batch_plan", arguments={})])]
        for i, text in enumerate(("initial snapshot", "merged | interrupted | saved branch")):
            entries.append(dict(type="custom", id=str(i), parentId=entries[-1]["id"], customType="umeko-batch",
                                data=dict(id="batch", toolCallId="plan", text=text)))
        self.write(entries)
        rows = self.rows(self.repo.open(self.file))
        self.assertIn("merged | interrupted | saved branch", str(rows))
        self.assertNotIn("initial snapshot", str(rows))

    def append_metadata(self, snapshot):
        entry = dict(type='thinking_level_change', id=f'meta{snapshot.revision}',
                     parentId=snapshot.leaf, thinkingLevel='off')
        with self.file.open('a', encoding='utf-8') as out:
            print(json.dumps(entry), file=out)
        return self.repo.open(self.file)

    def can_restore(self, previous, current):
        from app.controller import _can_restore_viewport
        record = SessionState(transcript=current, scroll_index=1, scroll_y=12.5, follow_tail=False)
        return _can_restore_viewport(record, SimpleNamespace(snapshot=previous, rows=[]))

    def test_reading_anchor_survives_one_and_two_metadata_updates(self):
        self.write([self.message(str(i), str(i-1) if i else None, 'user', str(i)) for i in range(120)])
        original = self.repo.open(self.file)
        first = self.append_metadata(original)
        second = self.append_metadata(first)
        self.assertEqual([s.revision for s in (original, first, second)], [1, 2, 3])
        self.assertEqual(second.count, 120)
        self.assertTrue(self.can_restore(original, first))
        self.assertTrue(self.can_restore(original, second))

    def test_reading_anchor_survives_metadata_after_fragmented_reply(self):
        self.write([self.message('q', None, 'user', 'question'),
                    self.message('a', 'q', 'assistant', 'x' * 60000)])
        original = self.repo.open(self.file)
        self.assertGreaterEqual(original.count, 4)
        updated = self.append_metadata(original)
        self.assertTrue(self.can_restore(original, updated))
        self.assertEqual(updated.prefix_rows, original.count)

    def test_reading_anchor_rejected_after_body_changes(self):
        entries = [self.message(str(i), str(i-1) if i else None, 'user', str(i)) for i in range(4)]
        self.write(entries)
        original = self.repo.open(self.file)
        with self.file.open('a', encoding='utf-8') as out:
            print(json.dumps(self.message('4', '3', 'assistant', 'reply')), file=out)
        appended = self.repo.open(self.file)
        self.assertEqual(appended.count, original.count + 1)
        self.assertFalse(self.can_restore(original, appended))
        self.write(entries + [self.message('4', '3', 'assistant', 'edit')])
        edited = self.repo.open(self.file)
        self.assertEqual(edited.count, appended.count)
        self.assertEqual(edited.row(4)['text'], 'edit')
        self.assertFalse(self.can_restore(appended, edited))
        self.assertFalse(self.can_restore(appended, self.append_metadata(edited)))
        self.write(entries)
        truncated = self.repo.open(self.file)
        self.assertEqual(truncated.count, original.count)
        self.assertFalse(self.can_restore(edited, truncated))
        self.assertFalse(self.can_restore(original, truncated))

    def test_global_agent_bubbles_survive_reopening_and_indexing(self):
        tasks = [
            dict(requestId='a',source='agent:a',target='session:s',task='Write a poem',status='queued', sender='Kimi'),
            dict(requestId='b',source='agent:a',target='session:s',task='Legacy request',status='queued'),
            dict(requestId='c',source='session:s',target='agent:a',task='Request',status='completed',result='Done',senderName='Kimi'),
            dict(source='session:s',target='agent:a',task='Hidden',status='queued'),
            dict(source='agent:a',target='session:s',task='Hidden',status='completed',result='Internal'),
            dict(source='agent:a',target='session:s',task='Hidden',status='queued',groupChat=True)]
        entries = [dict(type='custom_message', customType='umeko-widget-update', id=str(i),
                        parentId=str(i-1) if i else None,
                        content='Metadata\nIncoming message from Legacy. Read data.task.',
                        details={'widgetId':'global-agents', 'data':data}) for i, data in enumerate(tasks)]
        self.write(entries)
        expected = [('Kimi', 'Write a poem'), ('Legacy', 'Legacy request'), ('Kimi', 'Done')]
        snapshot = self.repo.open(self.file)
        for messages in (preview(self.file)[0], self.rows(snapshot)):
            self.assertEqual([(row['origin']['name'], row['text']) for row in messages], expected)
        self.assertEqual(snapshot.copy_text(0), 'Write a poem')

    def test_indexed_weixin_messages_keep_source_and_hide_envelope(self):
        text = '【IMBot · 微信私聊】\n' + json.dumps({'message': 'From Weixin'})
        self.file = self.path / 'global-agents' / 'sessions' / 'demo' / 'pi.jsonl'
        self.file.parent.mkdir(parents=True)
        self.write([self.message('a', None, 'user', text)])
        snapshot = self.repo.open(self.file)
        self.assertEqual(snapshot.row(0)['imSource'], 'IM_weixin')
        self.assertEqual(snapshot.row(0)['text'], 'From Weixin')

    def test_desktop_chat_source_in_cached_super_agent_history(self):
        marker = '(input from pet)\n'
        entries = [self.message('u', None, 'user', marker + '第一行\n第二行'),
                   self.message('a', 'u', 'assistant', marker + 'quoted'),
                   self.message('q', 'a', 'user', 'quoted ' + marker)]
        self.write(entries)
        self.assertEqual(self.repo.open(self.file).row(0)['text'], marker + '第一行\n第二行')
        self.file = self.path / 'global-agents' / 'sessions' / 'pet' / 'pi.jsonl'
        self.file.parent.mkdir(parents=True)
        self.write(entries)
        original = self.file.read_bytes()
        first = self.repo.open(self.file)
        with transcript_index.connect(first.database) as db:
            db.execute("UPDATE meta SET value=? WHERE key='schema'", (str(transcript_index.SCHEMA),))
        self.assertFalse(self.repo.current(self.file))
        snapshot = self.repo.open(self.file)
        self.assertTrue(self.repo.current(self.file))
        self.assertTrue(snapshot.row(0)['fromPet'])
        self.assertEqual(snapshot.copy_text(0), '第一行\n第二行')
        self.assertEqual(snapshot.question(0)['title'], '第一行 第二行')
        self.assertEqual(snapshot.row(1)['text'], marker + 'quoted')
        self.assertNotIn('fromPet', snapshot.row(2))
        self.assertEqual(self.file.read_bytes(), original)

    def test_desktop_chat_source_metadata_survives_reopen_and_literal_quotes(self):
        self.file = self.path / 'global-agents' / 'sessions' / 'pet' / 'pi.jsonl'
        self.file.parent.mkdir(parents=True)
        quote = '(input from pet)\n用户引用的原文'
        self.write([self.message('a', None, 'user', '你好', fromPet=True),
                    self.message('b', 'a', 'user', quote, fromPet=False),
                    self.message('c', 'b', 'user', quote, fromPet=True)])
        snapshot = self.repo.open(self.file)
        for i, (body, source) in enumerate([('你好', True), (quote, False), (quote, True)]):
            self.assertEqual(snapshot.row(i)['text'], body)
            self.assertEqual(bool(snapshot.row(i).get('fromPet')), source)
            self.assertEqual(snapshot.copy_text(i), body)

    def test_desktop_chat_source_on_first_open_of_long_history(self):
        self.file = self.path / 'global-agents' / 'sessions' / 'pet' / 'pi.jsonl'
        self.file.parent.mkdir(parents=True)
        self.write([self.message('old', None, 'user', 'x' * 4096),
                    self.message('u', 'old', 'user', '(input from pet)\n查看进度'),
                    self.message('a', 'u', 'assistant', '已完成')])
        recent = self.repo.open_recent(self.file, messages=2, chunk=1024)
        self.assertTrue(recent.partial)
        self.assertTrue(recent.row(0)['fromPet'])
        self.assertEqual(recent.row(0)['text'], '查看进度')
        self.assertEqual(recent.copy_text(0), '查看进度')

    def rows(self, snapshot):
        result = []
        for i in range(snapshot.count):
            row = dict(snapshot.row(i))
            for key in ('_logical', 'continuation', 'segmentLast'):
                row.pop(key, None)
            result.append(row)
        return result

    def test_incoming_widget_questions_survive_both_history_readers(self):
        def update(identifier, parent, widget, **data):
            return {'id': identifier, 'type': 'custom_message', 'customType': 'umeko-widget-update',
                    'parentId': parent, 'content': 'hidden transport instructions',
                    'details': {'widgetId': widget, 'data': data}}
        self.write([
            self.message('user', None, 'user', '原始问题'),
            update('a', 'user', 'session-group', groupChat=True, text='群里的问题', sender='测试',
                   files=[{'name':'参考.txt','path':'private'}]),
            update('b', 'a', 'global-agents', source='agent:one', target='session:two',
                   bridgeRequestId='x', status='queued', task='检查文档'),
            update('c', 'b', 'session-message', source='other', sender='同事', text='报告进度'),
            update('d', 'c', 'sample', text='不展示', groupChat=True),
            update('e', 'd', 'global-agents', source='session:two', target='agent:one',
                   requestId='y', status='completed', task='校对', result='已校对', sender='校对助手'),
        ])
        snapshot = self.repo.open(self.file)
        for rows in (self.rows(snapshot), preview(self.file)[0]):
            self.assertEqual([r['text'] for r in rows], ['原始问题','群里的问题\n参考.txt','检查文档','报告进度','已校对'])
            self.assertEqual([r['origin']['kind'] for r in rows[1:]], ['group','agent','session','agent'])
            self.assertEqual(rows[-2]['origin']['name'], '同事')
            self.assertEqual(rows[-1]['origin'], {'kind':'agent', 'id':'agent:one', 'name':'校对助手'})
        self.assertEqual([r['text'] for r in snapshot.composer_messages(10, users_only=True)], ['原始问题'])

    def test_composer_history_restores_full_user_text_from_the_selected_branch(self):
        from app.message_attachments import attachment_prompt

        multiline = '第一行\n' + '长文本' * FRAGMENT_CHARS + '\n最后一行'
        self.write([
            self.message('u1', None, 'user', '第一条提问'),
            self.message('old', 'u1', 'user', '另一分支'),
            self.message('a1', 'u1', 'assistant', '回答'),
            self.message('u2', 'a1', 'user', attachment_prompt(multiline, [
                {'kind': 'file', 'path': str(self.path / 'private.txt')},
            ])),
        ])
        snapshot = self.repo.open(self.file, leaf='u2')
        self.assertEqual([row['text'] for row in snapshot.composer_messages(2, users_only=True)],
                         ['第一条提问', multiline])
        self.assertEqual(snapshot.composer_messages(1, users_only=True)[0]['text'], multiline)

    def test_automatic_image_operations_survive_cold_history_and_index_rebuild(self):
        tool = {'id':'auto-vision-fixture','name':'analyze_image','arguments':{'model':'Vision / eyes','automatic':True,'imageCount':1},
                'state':'done','result':'The image says ERROR 123.'}
        receipt = {'type':'custom','id':'vision','parentId':'u','customType':'umeko-auto-vision',
                   'data':{'version':1,'startedAt':123,'target':{'model':'eyes','providerId':'p','label':'Vision / eyes'},'imageKeys':['image-key'],'tool':tool}}
        entries = [self.message('u',None,'user','What error is shown?'),receipt,self.message('answer','vision','assistant','ERROR 123')]
        self.write(entries)
        before = self.file.read_bytes()
        expected = ChatModel.project(preview(self.file)[0])
        snapshot = self.repo.open(self.file)
        self.assertEqual(self.rows(snapshot),expected)
        operations = [item for row in self.rows(snapshot) for block in row.get('activity',[]) for item in block.get('tools',[])]
        self.assertEqual([(item['name'],item['state']) for item in operations],[('analyze_image','done')])
        reopened = TranscriptRepository(self.path/'cache').open(self.file)
        self.assertEqual(self.rows(reopened),expected)
        receipt['data']['tool'].update(state='error',result='Vision connection failed')
        self.write([self.message('u',None,'user','What error is shown?'),receipt])
        failed = self.repo.open(self.file)
        self.assertEqual(self.rows(failed),ChatModel.project(preview(self.file)[0]))
        self.assertIn('Vision connection failed',json.dumps(self.rows(failed)))
        self.assertNotEqual(self.file.read_bytes(),before)

    def test_partial_failed_response_recovers_report_from_native_history_and_old_cache(self):
        from app.transcript_index import connect
        identifier = '12345678-1234-1234-1234-123456789abc'
        failure = 'Provider failed [Umeko:' + identifier + ']'
        self.write([self.message('u', None, 'user', 'task'),
                    self.message('a', 'u', 'assistant', 'partial answer',
                                 errorMessage=failure, stopReason='error')])
        before = self.file.read_bytes()
        preview_row = ChatModel.project(preview(self.file)[0])[-1]
        snapshot = self.repo.open(self.file)
        self.assertEqual(snapshot.row(snapshot.count-1)['diagnosticId'], identifier)
        self.assertEqual(snapshot.row(snapshot.count-1)['activity'], preview_row['activity'])
        with connect(snapshot.database) as db:
            db.execute("UPDATE meta SET value='3' WHERE key='schema'")
        refreshed = self.repo.open(self.file)
        self.assertGreater(refreshed.revision, snapshot.revision)
        row = refreshed.row(refreshed.count-1)
        self.assertEqual(row['diagnosticId'], identifier)
        self.assertEqual(row['text'], 'partial answer')
        self.assertEqual(row['activity'][-1]['error'], True)
        self.assertEqual(self.file.read_bytes(), before)

    def test_hidden_outputs_stay_together_on_append_and_reload(self):
        entries = [self.message('u', None, 'user', 'inspect')]
        for i in range(144):
            call = f'call{i}'
            name = 'analyze_image' if i % 4 == 3 else 'bash'
            entries.append(self.message(f'a{i}', entries[-1]['id'], 'assistant', [
                {'type':'thinking', 'thinking':f'Step {i} ' + 'x' * 4000},
                {'type':'toolCall', 'id':call, 'name':name, 'arguments':{}}], stopReason='toolUse'))
            entries.append(self.message(f'r{i}', f'a{i}', 'toolResult', [
                {'type':'text', 'text':f'Output {i} ' + 'y' * 2200}], toolCallId=call))
        self.write(entries[:15])
        self.assertEqual(self.repo.open(self.file).count, 2)
        entries.append(self.message('f', 'r143', 'assistant', 'Verified', stopReason='stop'))
        with self.file.open('a', encoding='utf-8') as stream:
            for entry in entries[15:]:
                stream.write(json.dumps(entry) + '\n')
        before = self.file.read_bytes()
        for repo in (self.repo, TranscriptRepository(self.path/'cache'), TranscriptRepository(self.path/'fresh')):
            snap = repo.open(self.file)
            self.assertEqual(snap.count, 2)
            reply = snap.row(1)
            self.assertEqual(len(reply['tools']), 144)
            self.assertEqual(reply['tools'][-1]['name'], 'analyze_image')
            self.assertTrue(reply['tools'][-1]['result'].startswith('Output 143 '))
            self.assertEqual(snap.copy_text(1), 'Verified')
            self.assertEqual(fork_entry_id(reply), 'f')
        self.assertEqual(self.file.read_bytes(), before)

    def test_background_results_keep_the_assistant_chain_on_append_and_reload(self):
        entries = [self.message('u', None, 'user', 'check'),
                   self.message('a', 'u', 'assistant', [
                       {'type':'thinking', 'thinking':'compare'},
                       {'type':'toolCall', 'id':'call', 'name':'bash', 'arguments':{'command':'echo one'}}],
                       stopReason='toolUse')]
        self.write(entries)
        self.repo.open(self.file)
        with self.file.open('a', encoding='utf-8') as stream:
            for i, state in enumerate(('killed', 'completed', 'failed')):
                job = {'id':str(i), 'command':'echo one', 'status':state, 'output':{'stdout':'out'}}
                entry = dict(type='custom_message', customType='umeko-background-job-result', id=str(i),
                             parentId=str(i-1) if i else 'a', details={'version':1, 'jobs':[job]})
                if state == 'killed':
                    entry.update(type='custom', data=entry.pop('details'))
                stream.write(json.dumps(entry) + '\n')
            stream.write(json.dumps(self.message('f', '2', 'assistant', 'All done', stopReason='stop')) + '\n')
        before = self.file.read_bytes()
        for snapshot in (self.repo.open(self.file), self.repo.open(self.file)):
            self.assertEqual(snapshot.count, 2)
            self.assertEqual(self.rows(snapshot), ChatModel.project(preview(self.file)[0]))
            reply = snapshot.row(1)
            self.assertEqual(fork_entry_id(reply), 'f')
            self.assertEqual(reply['_entries'], ['a', '0', '1', '2', 'f'])
            self.assertEqual(snapshot.copy_text(1), 'All done')
        self.assertEqual(self.file.read_bytes(), before)

    def test_active_branch_tools_deliveries_and_original_file_are_preserved(self):
        entries = [self.message('u', None, 'user', 'task'),
                   self.message('old', 'u', 'assistant', 'unselected branch'),
                   self.message('a', 'u', 'assistant', [{'type':'thinking','thinking':'plan'}, {'type':'text','text':'inspect'}, {'type':'toolCall','id':'call','name':'read','arguments':{'path':'report.txt'}}]),
                   self.message('r', 'a', 'toolResult', [{'type':'text','text':'result'}], toolCallId='call'),
                   {'type':'custom','id':'delivery','parentId':'r','customType':'umeko-chatbox','data':{'version':1,'toolCallId':'call/nested','items':[{'kind':'file','path':str(self.path/'report.txt'),'title':'Report'}]}},
                   self.message('final', 'delivery', 'assistant', 'finished')]
        self.write(entries)
        before = hashlib.sha256(self.file.read_bytes()).hexdigest()
        snapshot = self.repo.open(self.file)
        self.assertEqual(self.rows(snapshot), ChatModel.project(preview(self.file)[0]))
        self.assertEqual(snapshot.question(0), {'row':0,'title':'task'})
        reply = dict(snapshot.row(1))
        self.assertEqual(fork_entry_id(reply), 'final')
        reply.pop('_lastEntryId', None)  # Existing index from before reply forking.
        self.assertEqual(fork_entry_id(reply), 'final')
        self.assertEqual(hashlib.sha256(self.file.read_bytes()).hexdigest(), before)

    def test_append_only_parses_new_entries_and_warm_open_reuses_index(self):
        self.write([self.message('u',None,'user','first'), self.message('a','u','assistant','answer')])
        first = self.repo.open(self.file)
        warm = self.repo.open(self.file)
        self.assertEqual(warm.parsed_entries, 0)
        self.assertEqual(warm.revision, first.revision)
        with self.file.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(self.message('next','a','user','next question')) + '\n')
        second = self.repo.open(self.file)
        self.assertEqual(second.parsed_entries, 1)
        self.assertEqual(second.native_count, 3)
        self.assertEqual(second.question_count, 2)
        self.assertEqual(second.question(1), {'row':2,'title':'next question'})

    def test_question_titles_load_once_per_revision(self):
        self.write([self.message('u1',None,'user','first'), self.message('a1','u1','assistant','one'),
                    self.message('u2','a1','user','second'), self.message('a2','u2','assistant','two')])
        snapshot = self.repo.open(self.file)
        with patch('app.transcript_index.connect', wraps=transcript_index.connect) as opened:
            titles = [snapshot.question(i)['title'] for i in range(snapshot.question_count)]
            positions = [snapshot.question_index(row) for row in range(snapshot.count)]
        self.assertEqual(titles, ['first', 'second'])
        self.assertEqual(positions, [0, 0, 1, 1])
        self.assertEqual(opened.call_count, 1)
        with self.file.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(self.message('u3','a2','user','third')) + '\n')
        newer = self.repo.open(self.file)
        self.assertEqual(newer.question(2), {'row':4, 'title':'third'})
        self.assertEqual(snapshot.question(1)['title'], 'second')

    def test_replaced_and_same_size_modified_files_never_reuse_old_rows(self):
        self.write([self.message('u',None,'user','first')])
        first = self.repo.open(self.file)
        self.assertEqual(first.row(0)['text'], 'first')
        self.write([self.message('u',None,'user','other')])
        second = self.repo.open(self.file)
        self.assertGreater(second.revision, first.revision)
        self.assertEqual(second.row(0)['text'], 'other')
        replacement = self.path/'replacement.jsonl'
        replacement.write_text(self.file.read_text(encoding='utf-8').replace('other','third'),encoding='utf-8')
        replacement.replace(self.file)
        third = self.repo.open(self.file)
        self.assertEqual(third.row(0)['text'], 'third')

    def test_partial_append_and_explicit_branch_jump(self):
        self.write([self.message('u',None,'user','first'), self.message('a','u','assistant','old')])
        with self.file.open('a',encoding='utf-8') as stream:
            stream.write('{"type":"message",')
        first = self.repo.open(self.file)
        self.assertEqual(first.count, 2)
        with self.file.open('a',encoding='utf-8') as stream:
            stream.write('"id":"b","parentId":"u","message":{"role":"assistant","content":"new"}}\n')
        second = self.repo.open(self.file)
        self.assertEqual(second.row(1)['text'], 'new')
        old = self.repo.open(self.file, leaf='a')
        self.assertEqual(old.row(1)['text'], 'old')

    def test_context_edit_omits_recovery_error_from_selected_branch(self):
        self.write([self.message('u',None,'user','first'), self.message('a','u','assistant','failed',stopReason='error',errorMessage='failed'),
                    {'type':'context_edit','id':'edit','parentId':'a','targetId':'a','replacement':None},
                    self.message('ok','edit','assistant','recovered')])
        snapshot = self.repo.open(self.file)
        self.assertEqual(self.rows(snapshot), ChatModel.project(preview(self.file)[0]))

    def test_unresolved_context_edit_visible_only_until_recovery(self):
        entries = [self.message('u', None, 'user', 'first'),
                   self.message('a', 'u', 'assistant', '', stopReason='error', errorMessage='context_length_exceeded'),
                   {'type': 'context_edit', 'id': 'edit', 'parentId': 'a', 'targetId': 'a', 'replacement': None}]
        self.write(entries)
        rows = self.rows(self.repo.open(self.file))
        self.assertEqual(rows, ChatModel.project(preview(self.file)[0]))
        self.assertTrue(rows[-1]['error'])
        with self.file.open('a', encoding='utf-8') as output:
            output.write(json.dumps(self.message('ok', 'edit', 'assistant', 'recovered')) + '\n')
        rows = self.rows(self.repo.open(self.file))
        self.assertEqual(rows, ChatModel.project(preview(self.file)[0]))
        self.assertEqual([m['text'] for m in rows], ['first', 'recovered'])

    def test_dense_code_pages_preserve_stream_order_and_indexed_copy(self):
        limit = transcript_index.FRAGMENT_FENCES
        example = '## 中文𠮷\n\n|a|b|\n|---|---|\n|1|2|\n\n$$x^2$$\n\n~~~~python\n~~~\n~~~~\n'
        text = example * (2 * limit) + '~~~python\nlast'
        messages = [self.message('a', None, 'assistant', text)]
        model = ChatModel()
        self.addCleanup(model.close)
        source = [messages[0]['message'].copy()]
        source[0]['text'] = source[0].pop('content')
        model.update(source)
        self.assertEqual(model.rowCount(), 3)
        first, second, tail = model.rows
        self.assertEqual(tail['text'], '~~~python\nlast')
        source[0]['text'] += '\n~~~'
        model.update(source, dirty_from=0)
        self.assertIs(model.rows[0], first)
        self.assertIs(model.rows[1], second)
        self.assertEqual('\n'.join(row['text'] for row in model.rows), source[0]['text'])

        self.write(messages)
        snapshot = self.repo.open(self.file)
        self.assertEqual(snapshot.count, 3)
        for index in range(snapshot.count):
            row = snapshot.row(index)
            self.assertEqual(row['continuation'], index > 0)
            self.assertEqual(row['segmentLast'], index == 2)
            self.assertEqual(snapshot.copy_text(index), text)

    def test_stream_crossing_character_limit_keeps_code_pages_bounded(self):
        block = '~~~js\n' + 'x' * 110 + '\n~~~\n'
        for length in (FRAGMENT_CHARS - 1, FRAGMENT_CHARS + 1, 2 * FRAGMENT_CHARS):
            text = (block * (length // len(block) + 1))[:length]
            rows = list(transcript_index.display_fragments({'activity': [dict(kind='text', text=text)]}))
            for row in rows:
                self.assertLessEqual(row['text'].count('~~~js'), transcript_index.FRAGMENT_FENCES)
            self.assertEqual(sum(row['text'].count('x') for row in rows), text.count('x'))

    def test_code_budget_spans_tool_steps_without_splitting_nested_or_error_text(self):
        example = '~~~js\nvalue\n~~~\n'
        model = ChatModel()
        self.addCleanup(model.close)
        model.update([{'role': 'assistant', 'text': example * 3,
                       'tools': [{'id': str(i), 'name': 'read', 'state': 'done'}]} for i in range(5)])
        self.assertGreater(model.rowCount(), 1)
        self.assertEqual([tool['id'] for row in model.rows for tool in row['tools']], list('01234'))
        for row in model.rows:
            self.assertLessEqual(row['text'].count('~~~js'), transcript_index.FRAGMENT_FENCES)
        for prefix, error in [('> ~~~~\n', False), ('', True), ('```invalid`info\n', False)]:
            text = prefix + example * 20
            step = dict(kind='text', text=text, error=error)
            row, = transcript_index.display_fragments({'activity': [step]})
            self.assertEqual(row['activity'], [step])

    def test_large_single_reply_is_bounded_and_copy_recovers_original_markdown(self):
        text = '```rust\n' + 'println!("a long code line");\n' * 4000 + '```\n\n| key | value |\n| --- | --- |\n' + '| item | data |\n' * 3000
        self.write([self.message('u',None,'user','code'),self.message('a','u','assistant',text)])
        snapshot = self.repo.open(self.file)
        self.assertGreater(snapshot.count, 4)
        for i in range(1, snapshot.count):
            row = snapshot.row(i)
            self.assertLess(len(row['text']), FRAGMENT_CHARS + 200)
            self.assertEqual(row['continuation'], i > 1)
            self.assertEqual(fork_entry_id(row), 'a' if i == snapshot.count - 1 else '')
        self.assertEqual(snapshot.copy_text(1), text)
        self.assertEqual(snapshot.question_count, 1)

    def test_page_eviction_reload_and_cancellation(self):
        entries, parent = [], None
        for i in range(250):
            id = str(i)
            entries.append(self.message(id,parent,'user' if i%2==0 else 'assistant', 'Body '+str(i)+' '+('fixture '*100)))
            parent = id
        self.write(entries)
        snapshot = self.repo.open(self.file)
        for i in range(snapshot.count):
            self.assertTrue(snapshot.row(i)['text'].startswith('Body '+str(i)))
        self.assertLessEqual(self.repo.cache.weight, self.repo.cache.limit)
        self.assertIsNone(snapshot.cached(0))
        self.assertTrue(snapshot.row(0)['text'].startswith('Body 0'))
        other = TranscriptRepository(self.path/'cancelled')
        with self.assertRaises(Cancelled):
            other.open(self.file,cancelled=lambda:True)
        self.assertEqual(other.open(self.file).count, 250)

    def test_discard_removes_derived_database_and_memory_only(self):
        self.write([self.message('u', None, 'user', 'private fixture')])
        snapshot = self.repo.open(self.file)
        self.assertIsNotNone(snapshot.cached(0))
        self.repo.discard(self.file)
        self.assertFalse(Path(snapshot.database).exists())
        self.assertIsNone(snapshot.cached(0))
        self.assertTrue(self.file.exists())
        self.assertEqual(self.repo.open(self.file).row(0)['text'], 'private fixture')

    def test_indexed_reply_replaces_live_rows_without_reset_or_synchronous_reads(self):
        self.write([self.message(str(i), str(i - 1) if i else None, 'user', f'Question {i}') for i in range(80)])
        before = self.repo.open(self.file)
        with self.file.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(self.message('q', '79', 'user', 'Last question')) + '\n')
            stream.write(json.dumps(self.message('a', 'q', 'assistant', 'Answer')) + '\n')
        after = self.repo.open(self.file)
        self.assertGreater(after.prefix_rows, 0)
        for live_count in (1, 2, 3):
            with self.subTest(live_count=live_count):
                model = ChatModel()
                self.addCleanup(model.close)
                model.suspend(True)
                model.set_snapshot(before)
                model.recordHeight(0, 321)
                model.update([{'role': 'user', 'text': str(i)} for i in range(live_count)])
                events = []
                model.modelReset.connect(lambda: events.append('reset'))
                model.rowsInserted.connect(lambda _, start, end: events.append(('insert', start, end)))
                model.rowsRemoved.connect(lambda _, start, end: events.append(('remove', start, end)))
                with patch('app.transcript_index._open_connection', side_effect=AssertionError('GUI index read')):
                    self.assertTrue(model.reconcile_snapshot(after, after.prefix_rows, consume_live=True))
                    self.assertEqual(model.estimatedHeight(0), 321)
                self.assertEqual(events, {1: [('insert', 81, 81)], 2: [], 3: [('remove', 82, 82)]}[live_count])
                self.assertEqual(model.rowCount(), after.count)
                self.assertEqual(model.questionCount, 81)
                self.assertEqual(model.message(81, synchronous=True)['text'], 'Answer')
                model.update([{'role': 'user', 'text': 'Next'}], dirty_from=0)
                self.assertEqual(model.question(81), {'row': 82, 'title': 'Next'})

    def test_streaming_reprojects_only_tail_and_keeps_native_messages_unchanged(self):
        messages = [{'role':'user' if i%2==0 else 'assistant','text':'message '+str(i)} for i in range(4000)]
        model = ChatModel()
        model.update(messages)
        seen = []
        project = ChatModel.project
        def observe(values, **kwargs):
            seen.append(len(values))
            return project(values, **kwargs)
        with patch.object(ChatModel,'project',side_effect=observe):
            messages[-1]['text'] += ' delta'
            before = copy.deepcopy(messages)
            model.update(messages, dirty_from=len(messages)-1)
            self.assertEqual(messages, before)
        self.assertEqual(seen,[1])
        self.assertEqual(model.rows[-1]['text'], messages[-1]['text'])
        model.close()

    def test_idle_body_lru_preserves_active_tasks_drafts_and_restore_metadata(self):
        pool = PiSessionPool(body_limit=10000)
        active = SessionState(file='active.jsonl',messages=[{'text':'a'*10000}],draft='keep')
        pool.touch(active,current=True)
        oldest = SessionState(id='older',file='older.jsonl',messages=[{'text':'b'*10000}],draft='draft',scroll_index=42)
        pool.touch(oldest)
        running = SessionState(file='running.jsonl',messages=[{'text':'c'*10000}],phase='running')
        pool.touch(running)
        self.assertFalse(oldest.loaded)
        self.assertEqual(oldest.messages,[])
        self.assertEqual((oldest.draft,oldest.scroll_index),('draft',42))
        self.assertTrue(active.loaded)
        self.assertTrue(running.loaded)
        pool.close()

    def test_open_warms_only_the_saved_range_and_metadata_needs_no_gui_io(self):
        from app.transcript_index import Snapshot, PAGE_ROWS
        entries = [self.message(str(i),str(i-1) if i else None,'user' if i%2==0 else 'assistant',f'Body {i} '+('text '*30)) for i in range(200)]
        self.write(entries)
        before=self.file.read_bytes()
        pages=[];warm=Snapshot.warm
        def read(snapshot,number):
            pages.append(number);return warm(snapshot,number)
        with patch.object(Snapshot,'warm',read):
            snapshot=self.repo.open(self.file,focus=100)
        self.assertEqual(snapshot.focus_row,100)
        self.assertEqual(pages,[100//PAGE_ROWS])
        self.assertIsNone(snapshot.cached(0))
        with patch('app.transcript_index.connect',side_effect=AssertionError('GUI must not open SQLite for row metadata')):
            self.assertEqual(snapshot.metadata(100)['role'],'user')
            self.assertEqual(snapshot.metadata(101)['role'],'assistant')
        self.assertEqual(self.file.read_bytes(),before)

    def test_saved_viewport_validates_data(self):
        from app.pi_sessions import saved_viewport
        self.assertEqual(saved_viewport({}),(-1,-1,True))
        self.assertEqual(saved_viewport({'viewport':{'row':100,'offset':20,'follow':False}}),(100,20.0,False))
        for value in (None,[],{'row':True},{'row':-2},{'row':1<<80},{'row':2,'offset':float('nan')},{'row':2,'offset':-1},{'row':2,'follow':'false'}):
            self.assertEqual(saved_viewport({'viewport':value}),(-1,-1,True))


if __name__ == '__main__':
    unittest.main()
