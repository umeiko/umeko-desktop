"""Exercise self-management using real Pi, a temporary profile and an offline provider."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix='umeko-coordinator-self-')
base = Path(work.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'), PI_CODING_AGENT_DIR=str(base/'agent'),
                  UMEKO_LANGUAGE='zh', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtTest import QTest
from app.storage import Store
from app.integration import Completion
from main import create_application

store = Store(base/'profile')
store.data.update(selectedProvider='internal', selectedModel='fixture', providers=[
    {'id':'internal', 'name':'Fixture', 'api':'internal', 'baseUrl':'', 'key':'',
     'models':[{'upstream':'fixture', 'alias':'fixture'}]}])
store.data['agent']['agentDir'] = str(base/'agent')
store.save()
app, engine, backend = create_application()
# Keep scheduled pet greetings out of the fixture's model requests.
backend.desktopPlugins.pet.configure({'soulHooksEnabled': False}, persist=False)
agents = backend.desktopPlugins.global_agents
skill_id = 'imported:demo-digest'
skill = agents.root/'agent/skills/demo-digest/SKILL.md'


class Fixture:
    ready = True

    def __init__(self):
        self.calls = []
        self.summaries = 0
        self.steps = [
            ('super_agent', dict(action='self_status')),
            ('super_agent', dict(action='create_skill', name='demo-digest', description='Organize into lists',
                                 content='Always include SKILL_OK.')),
            ('read', dict(path=str(skill))),
            ('super_agent', dict(action='mount', tools=['ls', 'read'], skills=['builtin:humanizer'])),
            ('ls', dict(path='.')),
            ('read', dict(path='proof.txt')),
            ('super_agent', dict(action='unmount', tools=['read', 'ls'], skills=['builtin:humanizer'])),
            ('read', dict(path='proof.txt')),
            ('super_agent', dict(action='unmount', skills=[skill_id])),
            ('super_agent', dict(action='reload')),
            ('super_agent', dict(action='mount', skills=[skill_id])),
            ('super_agent', dict(action='compact', instructions='Keep the goal')),
            ('super_agent', dict(action='self_status')),
        ]

    def complete(self, model, messages, tools, max_tokens):
        if not tools:
            self.summaries += 1
            return Completion('Goal: verify tool updates. Continue the test.')
        if 'seed-baseline' in str(messages[-1]):
            return Completion('Remember PREVIOUS_OK.')
        index = len(self.calls)
        names = {t.get('name', t.get('function', {}).get('name')) for t in tools}
        self.calls.append((messages[-1]['content'], names, 'demo-digest' in str(messages[0])))
        if index >= len(self.steps):
            return Completion('SELF_OK')
        name, args = self.steps[index]
        if args.get('path') == 'proof.txt':
            args = {'path': str(proof)}
        return Completion(tool_calls=[{'id':f'self-test-{index}', 'name':name, 'arguments':args}])


def chat(text):
    agents.start_direct_turn(record, text)
    deadline = time.monotonic() + 45
    while record.busy and time.monotonic() < deadline:
        QTest.qWait(50)
    assert not record.busy and not record.failed


try:
    backend.adapter = backend.gateway.adapter = fixture = Fixture()
    QTest.qWait(500)
    agent = agents.handle('create', {'name':'Self', 'model':'fixture', 'tools':[]})['id']
    record = agents.ensure(agent)
    proof = Path(record.workspace)/'proof.txt'
    proof.write_text('WORKSPACE_OK', encoding='utf-8')
    chat('seed-baseline')
    original = record.file
    # Go beyond Pi's recent-token window to force real compaction.
    chat('Verify self-management.' + ' sample context for token count'*3500)
    calls = fixture.calls
    assert len(calls) == len(fixture.steps) + 1 and record.messages[-1]['text'] == 'SELF_OK'
    assert 'builtin:humanizer' in calls[1][0] and not calls[1][2]
    assert calls[2][2] and 'SKILL_OK' in calls[3][0]
    assert 'ls' in calls[4][1] and 'proof.txt' in calls[5][0] and 'WORKSPACE_OK' in calls[6][0]
    assert 'ls' not in calls[7][1] and '只能读取' in calls[8][0]
    assert 'read' not in calls[9][1] and not calls[9][2]
    assert 'read' not in calls[10][1] and 'read' in calls[11][1]
    assert fixture.summaries and record.file == original
    entries = [json.loads(line) for line in Path(record.file).read_text(encoding='utf-8').splitlines()]
    assert any(e['type'] == 'compaction' for e in entries)
    reports = [e['details'] for e in entries if e.get('customType') == 'umeko-coordinator-results']
    assert len(reports) == 7 and all(report.get('reload', report.get('compact'))['ok'] for report in reports)
    assert reports[-1]['compact']['tokensBefore'] > 0 and not record.coordinator_reload_pending
    assert json.loads(calls[13][0])['loadedSkills'] == [skill_id]
    assert agents.agents[agent]['skills'] == [skill_id] and agents.agents[agent]['tools'] == []
    print('PASS: live Skill creation, native tool scope, reload, compaction and same-session continuation')
finally:
    backend.close()
    engine.rootObjects()[0].close()
    engine.deleteLater()
    QTest.qWait(200)
    work.cleanup()
