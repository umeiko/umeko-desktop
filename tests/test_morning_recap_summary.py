import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
import unittest

from app.morning_recap import review, snapshot


class RecapSummaryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = datetime.now().astimezone().replace(hour=12, minute=0)
        self.yesterday = self.now - timedelta(days=1)

    def session(self, sid, records, cowork=False):
        path = self.root / (sid + '.jsonl')
        rows = []
        for offset, role, payload, stop in records:
            when = self.yesterday + timedelta(hours=offset)
            rows.append(json.dumps(dict(type='message', timestamp=when.isoformat(),
                message=dict(role=role, content=payload, stopReason=stop)), ensure_ascii=False))
        path.write_text('\n'.join(rows), encoding='utf-8')
        return dict(id=sid, title=sid, file=str(path), cowork=cowork)

    def run_recap(self, sessions, meta=None):
        backend = SimpleNamespace(_sessions=sessions, store=SimpleNamespace(
            data={'sessionMeta': meta or {}}))
        return review(snapshot(backend), self.now, Event())

    def test_extract_summary_and_followups_with_resume_id(self):
        coding = self.session('coding', [
            (0, 'user', 'Fix duplicate notices', None),
            (1, 'assistant', '## 已完成\n- 修复重复提醒。\n## 待跟进\n- 用系统休眠场景复测。', 'stop'),
        ])
        cowork = self.session('cowork', [
            (3, 'assistant', [{'type':'text','text':'**Completed:** Drafted a summary.'},
                              {'type':'text','text':'**Next steps:** Check original citations.'},
                              {'type':'toolCall','text':'Next steps: not user-facing'}], 'stop'),
        ], cowork=True)
        rows = self.run_recap([coding,cowork])
        self.assertEqual([r['id'] for r in rows], ['cowork', 'coding'])
        self.assertTrue(rows[0]['cowork'])
        self.assertEqual(rows[0]['outcomes'], ['Drafted a summary.'])
        self.assertEqual(rows[0]['followUps'], ['Check original citations.'])
        self.assertEqual(rows[1]['outcomes'], ['修复重复提醒。'])
        self.assertEqual(rows[1]['followUps'], ['用系统休眠场景复测。'])

    def test_missing_result_does_not_invent_status(self):
        work = self.session('work', [
            (0, 'user', '已完成：故意伪装用户文本', None),
            (1, 'assistant', '> 已完成：引用不是结果\n```\n**待跟进**：代码示例\n```\n'
                             '**待跟进**：暂无\n**下一步**：是否发布？\n建议之后确认。', 'stop'),
            (2, 'assistant', '完成情况：中断内容', 'aborted'),
            (3, 'toolResult', '已完成：仅工具输出', None),
            (24, 'assistant', '完成情况：今天的内容', 'stop'),
        ])
        row, = self.run_recap([work])
        self.assertEqual(row['outcomes'], [])
        self.assertEqual(row['followUps'], [])

    def test_later_exact_outcome_supersedes_pending_and_deduplicates(self):
        work = self.session('work', [
            (0, 'assistant', '待跟进：复测夜间恢复。', 'stop'),
            (1, 'assistant', '已完成：复测夜间恢复。', 'stop'),
            (2, 'assistant', '已完成：复测夜间恢复。\n待跟进：验证日志轮转。', 'stop'),
        ])
        row, = self.run_recap([work])
        self.assertEqual(row['outcomes'], ['复测夜间恢复。'])
        self.assertEqual(row['followUps'], ['验证日志轮转。'])

    def test_private_archived_and_plugin_sessions_are_excluded(self):
        sessions = [self.session(sid, [(0, 'assistant', '已完成：工作。', 'stop')])
                    for sid in ('visible','global','archived','plugin')]
        sessions[1]['globalAgent'] = True
        rows = self.run_recap(sessions, {'archived': {'archived':True}, 'plugin': {'pluginSession':True}})
        self.assertEqual([row['id'] for row in rows], ['visible'])


if __name__ == '__main__':
    unittest.main()
