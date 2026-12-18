"""No live provider or personal chat history is required for these checks."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from app import morning, morning_editor, morning_recap


class EditorTests(unittest.TestCase):
    def setUp(self):
        self.gateway = Mock()
        self.cfg = morning.settings(dict(ai=True, commentary=True, focus='open source'))
        self.ctx = dict(model='alias', provider='test-provider', gateway=self.gateway,
                        voice={'name': 'Nova', 'style': 'lighthearted'}, cancel=Event())
        self.issue = {'news': [dict(title=str(i), source='example.org', summary='news',
                                   url='https://example.org/'+str(i), published='2026-10-24')
                               for i in range(18)],
                      'recap': [{'title': 'private project'}], 'todos': ['sensitive']}
        self.valid = dict(id=14, comment='Look here first', reason='Related to open source',
                          url='https://fabricated.example.org', title='replacement')

    def choose(self, data):
        self.gateway.complete.return_value = SimpleNamespace(text=json.dumps(data))
        morning_editor.curate(self.issue, self.cfg, True, self.ctx)
        return self.issue['news']

    def test_select_reorder_and_ground(self):
        rows = self.choose({'picks':[self.valid, self.valid, dict(self.valid,id=0),
                                     dict(self.valid,id=-1),dict(self.valid,id=True)]})
        self.assertEqual([row['title'] for row in rows], ['14','0'])
        self.assertEqual(rows[0]['url'], 'https://example.org/14')
        self.assertEqual(rows[0]['byline'], 'Nova')
        self.assertEqual(rows[0]['comment'], 'Look here first')
        self.assertEqual(self.issue['selection'], 'ai')
        args, options = self.gateway.complete.call_args
        self.assertEqual(options['tools'], [])
        self.assertEqual(options['provider_id'], 'test-provider')
        prompt = args[1][1]['content']
        self.assertIn('lighthearted', prompt)
        for forbidden in ('sensitive','private project','https://'):
            self.assertNotIn(forbidden, prompt)

    def test_model_error_or_invalid_ids_falls_back(self):
        self.assertEqual(len(self.choose({'picks':[{'id':99}]})),12)
        self.assertEqual(self.issue['selection'], 'fallback')
        self.gateway.complete.side_effect = TimeoutError('secret token')
        self.choose({})
        self.assertNotIn('secret token',str(self.issue))

    def test_empty_selection_uses_local_fallback(self):
        self.issue['model'] = 'stale'
        self.assertEqual([row['title'] for row in self.choose({'picks': []})],
                         [str(i) for i in range(12)])
        self.assertEqual(self.issue['selection'], 'fallback')
        self.assertEqual(self.issue['candidateCount'], 18)
        self.assertNotIn('model', self.issue)

    def test_truly_empty_edition_does_not_invoke_model(self):
        self.issue['news'] = []
        self.assertEqual(self.choose({'picks': []}), [])
        self.assertEqual(self.issue['selection'], 'local')
        self.gateway.complete.assert_not_called()

    def test_default_priority_retains_umeko_even_if_ai_omits_it(self):
        self.cfg['focus'] = ''
        for index, priority, topic in [(0, 2, 'huawei'), (5, 1, 'industry-ai'),
                                       (14, 0, 'umeko')]:
            self.issue['news'][index].update(editorialPriority=priority, editorialTopic=topic)
        result = self.choose({'picks': [dict(self.valid, id=i) for i in [0, 1, 2, 3, 5]]})
        self.assertEqual([item['title'] for item in result], ['14', '5', '0', '1', '2'])
        self.assertNotIn('reason', result[0])
        self.assertIn('reason', result[1])
        packet = json.loads(self.gateway.complete.call_args.args[1][1]['content'])
        self.assertEqual(packet['items'][14]['editorialTopic'], 'umeko')
        self.assertEqual(packet['items'][14]['editorialPriority'], 0)
        self.assertNotIn('editorialPriority', packet['items'][1])

    def test_no_ai_no_comment(self):
        self.cfg['ai']=False
        self.choose({})
        self.gateway.complete.assert_not_called()
        self.cfg.update(ai=True,commentary=False)
        result=self.choose({'picks':[self.valid]})
        self.assertNotIn('comment',result[0])
        self.assertNotIn('lighthearted',str(self.gateway.complete.call_args))

    def test_voice_is_not_private_persona_memory(self):
        pet=SimpleNamespace(config={'appearance':'my-zip','personas':{'my-zip':'confidential'}},
                            appearances=[{'name':'Nova','id':'my-zip'}])
        self.assertEqual(morning_editor.voice(pet),dict(name='Nova',style=''))
        pet.config.update(soulEnabled=True,soulPersona='komari')
        self.assertEqual(morning_editor.voice(pet)['name'],'小鞠知花')
        self.assertNotIn('confidential',str(morning_editor.voice(pet)))

    def test_switching_back_to_local_clears_old_comment(self):
        previous=[dict(self.valid,subscription='Feed')]
        result,_=morning.select_news(['Feed'],{},previous,[])
        self.assertNotIn('comment',result[0])
        self.assertNotIn('reason',result[0])


class RecapTests(unittest.TestCase):
    def test_yesterday_only_with_newer_messages_and_private_tools(self):
        with TemporaryDirectory() as td:
            now=datetime.now().astimezone()
            yesterday=now-timedelta(days=1)
            path=Path(td)/'sample.jsonl'
            rows=[]
            for role, stamp, value in [
                ('user', yesterday, 'user prompt'),
                ('assistant', yesterday, [{'type':'thinking','text':'secret'},{'type':'text','text':'Completed'}]),
                ('toolResult',yesterday,'secret tool event'),
                ('assistant',now,'today')]:
                rows.append(json.dumps(dict(type='message',timestamp=stamp.astimezone(timezone.utc).isoformat(),
                                            message={'role':role,'content':value})))
            path.write_text('\n'.join(rows)+'\n{invalid',encoding='utf-8')
            sessions=[dict(id=k,title=k,file=str(path),cowork='a') for k in ['kept','archived','plugin']]
            meta={'archived':{'archived':True},'plugin':{'pluginSession':True}}
            source=SimpleNamespace(_sessions=sessions,store=SimpleNamespace(data={'sessionMeta':meta}))
            index=morning_recap.snapshot(source)
            report=morning_recap.review(index,now,Event())
            self.assertEqual([row['id'] for row in report],['kept'])
            self.assertTrue(report[0]['cowork'])
            self.assertEqual(report[0]['turns'],1)
            self.assertEqual(report[0]['excerpt'],'Completed')
            self.assertNotIn('secret',str(report))
            cancel=Event()
            cancel.set()
            self.assertEqual(morning_recap.review(index,now,cancel),[])
