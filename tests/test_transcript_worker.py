"""Verify parity, cancellation, and prefetch of the async Rust transcript worker."""
import json
import os
from contextlib import contextmanager
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.transcript_index import Cancelled, TranscriptRepository
from app import transcript_worker
from app.transcript_worker import TranscriptWorker, find_executable


@contextmanager
def repository_worker(enabled):
    """Give a test a fresh worker lookup with its own environment."""
    with patch.dict(os.environ), patch.multiple(transcript_worker, _SHARED_WORKER=None, _SHARED_CHECKED=False):
        if enabled:
            os.environ.pop('UMEKO_DISABLE_TRANSCRIPT_WORKER', None)
        else:
            os.environ['UMEKO_DISABLE_TRANSCRIPT_WORKER'] = '1'
        worker = transcript_worker.shared_worker()
        try:
            yield worker
        finally:
            if worker is not None:
                worker.close()


class TranscriptWorkerTests(unittest.TestCase):
    def setUp(self):
        self.exe = find_executable()
        if self.exe is None:
            self.skipTest('umeko-transcript-worker binary not built')

    def _make_transcript(self, path: Path, turns: int = 80):
        lines = [json.dumps({'type': 'session', 'cwd': str(path.parent)})]
        parent = None
        for i in range(turns):
            uid = f'u{i}'
            aid = f'a{i}'
            tid = f't{i}'
            lines.append(json.dumps({
                'type': 'message', 'id': uid, 'parentId': parent,
                'message': {'role': 'user', 'content': [{'type': 'text', 'text': f'Question number {i} ' + ('x' * 120)}]},
            }))
            lines.append(json.dumps({
                'type': 'message', 'id': aid, 'parentId': uid,
                'message': {
                    'role': 'assistant',
                    'content': [
                        {'type': 'thinking', 'thinking': f'Thought {i}'},
                        {'type': 'text', 'text': f'Answer {i}\n\n```python\nprint({i})\n```'},
                        {'type': 'toolCall', 'id': f'call_{i}', 'name': 'read', 'arguments': {'path': 'a.py'}},
                    ],
                },
            }))
            lines.append(json.dumps({
                'type': 'message', 'id': tid, 'parentId': aid,
                'message': {
                    'role': 'toolResult', 'toolCallId': f'call_{i}',
                    'content': [
                        {'type': 'text', 'text': 'ok ' + ('z' * (9000 if i == 0 else 10))},
                        {'type': 'image', 'mimeType': 'image/png', 'data': 'A' * (20000 if i < 3 else 64)},
                    ],
                },
            }))
            parent = tid
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def test_rust_and_python_produce_identical_index_and_tail(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            jsonl = base / 'sample.jsonl'
            self._make_transcript(jsonl, turns=80)
            with jsonl.open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({
                    'type': 'custom', 'customType': 'umeko-background-job-result',
                    'id': 'audit', 'parentId': 't79',
                    'data': {'version': 1, 'jobs': [{'id': 'job', 'command': 'echo', 'status': 'killed'}]},
                }) + '\n')

            with repository_worker(True) as worker:
                self.assertIsNotNone(worker)
                with patch.object(worker, 'scan_entries', wraps=worker.scan_entries) as scan, \
                     patch.object(worker, 'scan_tail', wraps=worker.scan_tail) as tail, \
                     patch.object(worker, 'read_compact', wraps=worker.read_compact) as compact:
                    rust_repo = TranscriptRepository(base / 'rust-cache')
                    rust_snap = rust_repo.open(jsonl)
                    rust_recent = rust_repo.open_recent(jsonl, messages=12, chunk=2048)
                rust_capped_repo = TranscriptRepository(base / 'rust-cache-capped')
                rust_capped = rust_capped_repo.open_recent(jsonl, messages=200, chunk=2048, max_bytes=32768, min_messages=8)
                scan.assert_called()
                tail.assert_called()
                compact.assert_called()

            with repository_worker(False) as worker:
                self.assertIsNone(worker)
                py_repo = TranscriptRepository(base / 'py-cache')
                py_snap = py_repo.open(jsonl)
                py_recent = py_repo.open_recent(jsonl, messages=12, chunk=2048)
                py_capped_repo = TranscriptRepository(base / 'py-cache-capped')
                py_capped = py_capped_repo.open_recent(jsonl, messages=200, chunk=2048, max_bytes=32768, min_messages=8)

            self.assertEqual(rust_snap.count, py_snap.count)
            self.assertEqual(rust_snap.native_count, py_snap.native_count)
            self.assertEqual(rust_snap.question_count, py_snap.question_count)
            self.assertEqual(rust_snap.leaf, py_snap.leaf)
            self.assertEqual(rust_snap.row_metadata, py_snap.row_metadata)
            self.assertEqual(rust_snap.page(0), py_snap.page(0))
            self.assertIsNotNone(rust_recent)
            self.assertIsNotNone(py_recent)
            self.assertEqual(rust_recent.count, py_recent.count)
            self.assertEqual(rust_recent.page(0), py_recent.page(0))
            self.assertTrue(TranscriptRepository.same_tail(rust_recent, rust_snap))
            self.assertTrue(TranscriptRepository.same_tail(py_recent, py_snap))
            self.assertIsNotNone(rust_capped)
            self.assertIsNotNone(py_capped)
            self.assertEqual(rust_capped.count, py_capped.count)
            self.assertEqual(rust_capped.page(0), py_capped.page(0))
            self.assertTrue(TranscriptRepository.same_tail(rust_capped, rust_snap))
            self.assertTrue(TranscriptRepository.same_tail(py_capped, py_snap))

    def test_worker_cancellation_and_prefetch(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            jsonl = base / 'sample.jsonl'
            self._make_transcript(jsonl, turns=40)
            worker = TranscriptWorker(self.exe)
            try:
                self.assertTrue(worker.prefetch([str(jsonl)], messages=10))
                res = worker.scan_entries(str(jsonl))
                self.assertIsNotNone(res)
                self.assertEqual(res['parsed'], 121)
                with self.assertRaises(Cancelled):
                    worker.scan_entries(str(jsonl), cancelled=lambda: True)
                # Verify incremental append path with expected_size and expected_mtime_ns
                stat = jsonl.stat()
                with jsonl.open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps({
                        'type': 'message', 'id': 'u_inc', 'parentId': 't39',
                        'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'Incremental follow-up'}]},
                    }) + '\n')
                inc = worker.scan_entries(
                    str(jsonl),
                    offset=res['offset'],
                    tail_hash=res['tail'],
                    expected_size=stat.st_size,
                    expected_mtime_ns=stat.st_mtime_ns,
                    initial_cwd=res['cwd'],
                    initial_latest=res['latest'],
                )
                self.assertIsNotNone(inc)
                self.assertFalse(inc['reset'])
                self.assertEqual(inc['parsed'], 1)
                self.assertEqual(inc['latest'], 'u_inc')
            finally:
                worker.close()


if __name__ == '__main__':
    unittest.main()
