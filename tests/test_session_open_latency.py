"""Regression tests and reproducible latency benchmark for session-open tail latency (Issue #539)."""
from __future__ import annotations

import gc
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
os.environ.setdefault('UMEKO_PET_TEST_MUTE', '1')

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication

from app.chat_presentation import HistoryPresentation
from app.controller import Controller
from app.math_render import MathRenderer
from app.session_diagnostics import SessionOpenTrace, diagnostics_enabled
from app.storage import Store
from app.transcript_index import (
    Cancelled,
    LARGE_FILE,
    RECENT_MAX_BYTES,
    SYNC_PREVIEW_MAX_BYTES,
    StaleIndex,
    TranscriptRepository,
    connect,
)
from app.transcript_worker import TranscriptWorker
from tests.test_preview_channel import qt_application


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(len(ordered) - 1, lo + 1)
    frac = idx - lo
    return ordered[lo] * (1.0 - frac) + ordered[hi] * frac


class _HeartbeatMonitor:
    """Measure maximum Qt main-thread event-loop stall using a 10ms QTimer."""

    def __init__(self, interval_ms: int = 10):
        self.timer = QTimer()
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self._tick)
        self._last = None
        self.max_gap_ms = 0.0

    def start(self):
        self._last = time.perf_counter()
        self.max_gap_ms = 0.0
        self.timer.start()

    def _tick(self):
        now = time.perf_counter()
        if self._last is not None:
            gap = (now - self._last) * 1000.0
            if gap > self.max_gap_ms:
                self.max_gap_ms = gap
        self._last = now

    def stop(self) -> float:
        now = time.perf_counter()
        if self._last is not None:
            gap = (now - self._last) * 1000.0
            if gap > self.max_gap_ms:
                self.max_gap_ms = gap
        self.timer.stop()
        return self.max_gap_ms


def _write_heavy_under_256k(path: Path, cwd: str, tag: str) -> int:
    """Create a ~190 KB transcript (<256 KB) packed with code blocks, tables, tool output, and image data."""
    lines = [json.dumps({'type': 'session', 'id': tag, 'cwd': cwd})]
    parent = None
    code = (
        '```python\n'
        + '\n'.join(f'def compute_{k}(a: int, b: int) -> int:\n    return (a * {k + 1} + b) ^ 0xFF' for k in range(16))
        + '\n```\n\n'
        + '| col_a | col_b | col_c |\n| --- | --- | --- |\n'
        + '\n'.join(f'| val_{k} | metric_{k * 3} | ok |' for k in range(10))
    )
    for i in range(12):
        u, a, t, f = f'{tag}-u{i}', f'{tag}-a{i}', f'{tag}-t{i}', f'{tag}-f{i}'
        lines.append(json.dumps({
            'type': 'message', 'id': u, 'parentId': parent,
            'message': {'role': 'user', 'content': [{'type': 'text', 'text': f'Inspect {tag} item {i}'}]},
        }))
        lines.append(json.dumps({
            'type': 'message', 'id': a, 'parentId': u,
            'message': {
                'role': 'assistant',
                'content': [
                    {'type': 'thinking', 'thinking': f'Analyzing {i}. ' * 30},
                    {'type': 'text', 'text': f'Step {i}:\n\n{code}'},
                    {'type': 'toolCall', 'id': f'call-{tag}-{i}', 'name': 'read', 'arguments': {'path': f'src/mod_{i}.py'}},
                ],
            },
        }))
        lines.append(json.dumps({
            'type': 'message', 'id': t, 'parentId': a,
            'message': {
                'role': 'toolResult', 'toolCallId': f'call-{tag}-{i}',
                'content': [
                    {'type': 'text', 'text': ('line_out ' + ('x' * 64) + '\n') * 90},
                    {'type': 'image', 'mimeType': 'image/png', 'data': 'A' * 3072},
                ],
            },
        }))
        lines.append(json.dumps({
            'type': 'message', 'id': f, 'parentId': t,
            'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': f'Final {tag} #{i}\n\n{code}'}]},
        }))
        parent = f
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    size = path.stat().st_size
    assert SYNC_PREVIEW_MAX_BYTES < size < LARGE_FILE, size
    return size


def _write_large(path: Path, cwd: str, tag: str, *, turns: int = 260, tool_bytes: int = 6000) -> int:
    lines = [json.dumps({'type': 'session', 'id': tag, 'cwd': cwd})]
    parent = None
    for i in range(turns):
        u, a, t, f = f'{tag}-u{i}', f'{tag}-a{i}', f'{tag}-t{i}', f'{tag}-f{i}'
        lines.append(json.dumps({
            'type': 'message', 'id': u, 'parentId': parent,
            'message': {'role': 'user', 'content': f'Large question {tag} #{i} ' + ('detail ' * 12)},
        }))
        lines.append(json.dumps({
            'type': 'message', 'id': a, 'parentId': u,
            'message': {
                'role': 'assistant',
                'content': [
                    {'type': 'text', 'text': f'Checking {i}'},
                    {'type': 'toolCall', 'id': f'c-{tag}-{i}', 'name': 'bash', 'arguments': {'command': f'echo {i}'}},
                ],
            },
        }))
        lines.append(json.dumps({
            'type': 'message', 'id': t, 'parentId': a,
            'message': {
                'role': 'toolResult', 'toolCallId': f'c-{tag}-{i}',
                'content': [{'type': 'text', 'text': ('z' * 100 + '\n') * max(1, tool_bytes // 101)}],
            },
        }))
        lines.append(json.dumps({
            'type': 'message', 'id': f, 'parentId': t,
            'message': {'role': 'assistant', 'content': f'Answer {tag} #{i}\n\n```python\nval = {i}\n```\n' + ('prose ' * 25)},
        }))
        parent = f
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return path.stat().st_size


class SessionOpenLatencyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = qt_application()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='umeko-open-latency-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.ws = self.root / 'workspace'
        self.ws.mkdir()
        self.env = patch.dict(os.environ, {'UMEKO_DATA_DIR': str(self.root / 'profile')})
        self.env.start()
        self.addCleanup(self.env.stop)
        Store().save()
        self.controller = Controller(ROOT)
        self.addCleanup(self.controller.close)
        self._tok = 100

    def _next_token(self) -> int:
        self._tok += 1
        return self._tok

    def _wait(self, predicate, label: str = 'condition', timeout: float = 10.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.002)
        self.fail(f'Timed out waiting for {label}')

    def _open_via_preview(self, session_id: str, *, recent: bool = True) -> float:
        c = self.controller
        token = self._next_token()
        done = []

        def on_ready(tok, ok):
            if tok == token:
                done.append(ok)

        c.sessionPreview.ready.connect(on_ready)
        try:
            t0 = time.perf_counter()
            c.sessionPreview.prepare(session_id, token, recent=recent)
            self._wait(lambda: bool(done), f'prepare({session_id})')
            self.assertTrue(done[0], f'prepare failed for {session_id}')
            self.assertTrue(c.sessionPreview.activate(token))
            return (time.perf_counter() - t0) * 1000.0
        finally:
            c.sessionPreview.ready.disconnect(on_ready)

    def test_cold_under_256kb_opens_async_paged_and_preserves_metadata(self):
        c = self.controller
        path = self.root / 'heavy_200k.jsonl'
        size = _write_heavy_under_256k(path, str(self.ws), 'heavy200k')
        self.assertGreater(size, SYNC_PREVIEW_MAX_BYTES)
        self.assertLess(size, LARGE_FILE)
        c.store.data['sessionMeta']['heavy200k'] = {
            'runtime': 'external-pi',
            'databaseEnabled': True,
            'dataQaId': 'qa-session-539',
        }
        c._sessions = [{'id': 'heavy200k', 'title': 'Heavy 200K', 'file': str(path), 'workspace': str(self.ws)}]

        with patch('app.controller.preview', side_effect=AssertionError('Cold >16KB session parsed synchronously on GUI thread')):
            mon = _HeartbeatMonitor(10)
            mon.start()
            c.openSession('heavy200k')
            # Must not have synchronously activated before the worker finishes.
            self.assertNotEqual(c.activeSession, 'heavy200k')
            self._wait(lambda: c.activeSession == 'heavy200k' and c.messageModel.paged, 'cold <256KB open')
            stall = mon.stop()

        self.assertTrue(c.messageModel.paged)
        self.assertTrue(c._view.external_pi)
        self.assertTrue(c._view.database_enabled)
        self.assertEqual(c._view.data_qa_id, 'qa-session-539')
        self.assertIn('Final heavy200k #11', c.displayMessage(c.messageCount - 1)['text'])
        self.assertLess(stall, 250.0)

        # Evict body via budget and reopen: still async and paged with zero sync fallback.
        record = c._view
        c._pool.body_limit = 1
        c.newSession()
        c._pool.trim_bodies()
        self.assertFalse(record.loaded)
        c._pool.body_limit = 32 * 1024 * 1024
        with patch('app.controller.preview', side_effect=AssertionError('Evicted <256KB session parsed synchronously')):
            c.openSession('heavy200k')
            self._wait(lambda: c.activeSession == 'heavy200k' and c.messageModel.paged, 'evicted reopen')
        self.assertIn('Final heavy200k #11', c.displayMessage(c.messageCount - 1)['text'])

    def test_cold_large_unindexed_few_huge_messages_uses_bounded_tail_snapshot(self):
        c = self.controller
        path = self.root / 'few_huge.jsonl'
        # 28 turns * 4 entries = 112 messages (> 2.5 MB) with large tool outputs.
        size = _write_large(path, str(self.ws), 'fewhuge', turns=28, tool_bytes=92000)
        self.assertGreater(size, 2 * 1024 * 1024)
        c._sessions = [{'id': 'fewhuge', 'title': 'Few Huge', 'file': str(path), 'workspace': str(self.ws)}]

        elapsed_ms = self._open_via_preview('fewhuge')
        self.assertEqual(c.activeSession, 'fewhuge')
        self.assertTrue(c.messageModel.partialHistory, 'Large few-message file fell back to full-file index')
        self.assertIn('Answer fewhuge #27', c.displayMessage(c.messageCount - 1)['text'])
        self.assertLess(elapsed_ms, 1000.0)

        # Background RecentHistory completes the full index asynchronously without resetting content.
        self._wait(lambda: not c.messageModel.partialHistory, 'background full index', timeout=15.0)
        self.assertEqual(c.messageModel.questionCount, 28)
        self.assertIn('Answer fewhuge #27', c.displayMessage(c.messageCount - 1)['text'])

    def test_foreground_click_preempts_slow_hover_prefetch_immediately(self):
        c = self.controller
        hover_file = self.root / 'hover_slow.jsonl'
        click_file = self.root / 'click_fast.jsonl'
        _write_large(hover_file, str(self.ws), 'hoverslow', turns=60, tool_bytes=4000)
        _write_heavy_under_256k(click_file, str(self.ws), 'clickfast')
        c._sessions = [
            {'id': 'hoverslow', 'title': 'Hover Slow', 'file': str(hover_file), 'workspace': str(self.ws)},
            {'id': 'clickfast', 'title': 'Click Fast', 'file': str(click_file), 'workspace': str(self.ws)},
        ]
        c.sessionPreview.busy_until = 0.0
        hover_entered = threading.Event()
        hover_release = threading.Event()
        real_open_recent = c.transcripts.open_recent
        real_open = c.transcripts.open

        def slow_hover(file, **kwargs):
            if Path(file).name == 'hover_slow.jsonl':
                hover_entered.set()
                # Simulate a wedged/non-cancellable 2s hover read on the background lane.
                hover_release.wait(2.0)
            return real_open_recent(file, **kwargs)

        def slow_hover_open(file, **kwargs):
            if Path(file).name == 'hover_slow.jsonl':
                hover_entered.set()
                hover_release.wait(2.0)
            return real_open(file, **kwargs)

        try:
            with patch.object(c.transcripts, 'open_recent', side_effect=slow_hover), \
                    patch.object(c.transcripts, 'open', side_effect=slow_hover_open):
                c.sessionPreview.prefetch('hoverslow')
                self.assertTrue(hover_entered.wait(3.0), 'Hover prefetch never started')
                elapsed_ms = self._open_via_preview('clickfast')
                # Foreground must finish long before the 2.0s hover prefetch finishes!
                self.assertEqual(c.activeSession, 'clickfast')
                self.assertLess(elapsed_ms, 500.0, f'Foreground queued behind hover prefetch: {elapsed_ms:.1f}ms')
        finally:
            hover_release.set()

    def test_inflight_prefetch_of_same_session_is_promoted_without_duplicate_read(self):
        c = self.controller
        path = self.root / 'promote_me.jsonl'
        _write_heavy_under_256k(path, str(self.ws), 'promote')
        c._sessions = [{'id': 'promote', 'title': 'Promote', 'file': str(path), 'workspace': str(self.ws)}]
        c.sessionPreview.busy_until = 0.0
        entered = threading.Event()
        release = threading.Event()
        calls = []
        real_open = c.transcripts.open

        def gated_open(file, **kwargs):
            calls.append(Path(file).name)
            entered.set()
            release.wait(5.0)
            return real_open(file, **kwargs)

        try:
            with patch.object(c.transcripts, 'open', side_effect=gated_open):
                c.sessionPreview.prefetch('promote')
                self.assertTrue(entered.wait(3.0), 'Prefetch did not start')
                token = self._next_token()
                done = []
                c.sessionPreview.ready.connect(lambda tok, ok: done.append(ok) if tok == token else None)
                c.sessionPreview.prepare('promote', token)
                self.assertTrue(c.sessionPreview._fg_reading)
                self.assertFalse(c.sessionPreview._bg_reading)
                release.set()
                self._wait(lambda: bool(done), 'promoted completion')
                self.assertTrue(done[0])
                self.assertEqual(calls, ['promote_me.jsonl'])
                self.assertTrue(c.sessionPreview.activate(token))
                self.assertEqual(c.activeSession, 'promote')
        finally:
            release.set()

    def test_foreground_bypasses_sqlite_write_lock_without_stalling(self):
        c = self.controller
        path = self.root / 'locked_session.jsonl'
        _write_heavy_under_256k(path, str(self.ws), 'locked')
        c._sessions = [{'id': 'locked', 'title': 'Locked', 'file': str(path), 'workspace': str(self.ws)}]

        # Build initial canonical DB, then append a new latest message so DB is stale.
        initial = c.transcripts.open(path)
        with path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps({
                'type': 'message', 'id': 'locked-tail-new', 'parentId': 'locked-f11',
                'message': {'role': 'user', 'content': 'FRESH_APPENDED_MESSAGE_539'},
            }) + '\n')

        locked = threading.Event()
        release = threading.Event()

        def hold_writer():
            conn = sqlite3.connect(initial.database, isolation_level=None, timeout=15)
            try:
                conn.execute('BEGIN IMMEDIATE')
                locked.set()
                release.wait(2.5)
                conn.execute('ROLLBACK')
            finally:
                conn.close()

        writer = threading.Thread(target=hold_writer, daemon=True)
        writer.start()
        self.assertTrue(locked.wait(3.0))
        try:
            elapsed_ms = self._open_via_preview('locked')
            self.assertEqual(c.activeSession, 'locked')
            self.assertEqual(c.displayMessage(c.messageCount - 1)['text'], 'FRESH_APPENDED_MESSAGE_539')
            # Must bypass the 2.5s writer lock via lock-free scratch fallback!
            self.assertLess(elapsed_ms, 800.0, f'Foreground stalled behind SQLite write lock: {elapsed_ms:.1f}ms')
        finally:
            release.set()
            writer.join(timeout=3.0)

    def test_recent_history_yields_and_releases_lock_immediately_on_foreground_open(self):
        c = self.controller
        path_a = self.root / 'rh_a.jsonl'
        path_b = self.root / 'rh_b.jsonl'
        _write_large(path_a, str(self.ws), 'rha', turns=240, tool_bytes=4500)
        _write_heavy_under_256k(path_b, str(self.ws), 'rhb')
        c._sessions = [
            {'id': 'rha', 'title': 'RH A', 'file': str(path_a), 'workspace': str(self.ws)},
            {'id': 'rhb', 'title': 'RH B', 'file': str(path_b), 'workspace': str(self.ws)},
        ]
        self._open_via_preview('rha')
        self.assertTrue(c.messageModel.partialHistory)

        # Wait until RecentHistory starts running its background build on rha.
        rh_started = threading.Event()
        rh_cancelled = threading.Event()
        real_open = c.transcripts.open

        def tracked_open(file, **kwargs):
            if threading.current_thread().name.startswith('transcript-history'):
                rh_started.set()
                cancelled = kwargs.get('cancelled', lambda: False)
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if cancelled():
                        rh_cancelled.set()
                        from app.transcript_index import Cancelled
                        raise Cancelled()
                    time.sleep(0.005)
            return real_open(file, **kwargs)

        with patch.object(c.transcripts, 'open', side_effect=tracked_open):
            # Let opening quiet window expire so RecentHistory enters open().
            c.sessionPreview.busy_until = 0.0
            c._recent_history.complete(c._view)
            self._wait(rh_started.is_set, 'RecentHistory start', timeout=5.0)
            elapsed_ms = self._open_via_preview('rhb')
            self.assertEqual(c.activeSession, 'rhb')
            self.assertTrue(rh_cancelled.wait(1.0), 'RecentHistory slept instead of cancelling on foreground switch')
            self.assertLess(elapsed_ms, 500.0)

    def test_math_wait_table_cancels_promptly_on_session_switch(self):
        renderer = MathRenderer()
        self.addCleanup(renderer.close)
        cancel_flag = threading.Event()
        # Stub ensure() so the formula never completes on its own (simulating a hung MathJax child).
        with patch.object(renderer, 'ensure', return_value=None):
            threading.Timer(0.05, cancel_flag.set).start()
            t0 = time.perf_counter()
            table, complete = renderer.wait_table(
                [{'tex': 'x^2 + y^2', 'display': False}],
                4.0,
                cancelled=cancel_flag.is_set,
            )
            elapsed = time.perf_counter() - t0
        self.assertEqual(table, {})
        self.assertFalse(complete)
        self.assertLess(elapsed, 0.5, f'wait_table ignored cancellation and blocked {elapsed:.2f}s')

    def test_transcript_worker_timeout_falls_back_and_recycles_wedged_process(self):
        # First spawn wedges (never replies); second spawn replies cleanly to verify B1 recovery.
        wedged_stub = self.root / 'wedged_worker.py'
        wedged_stub.write_text('import sys, time\nfor _ in sys.stdin:\n    time.sleep(10)\n', encoding='utf-8')
        healthy_stub = self.root / 'healthy_worker.py'
        healthy_stub.write_text(
            'import json, sys\n'
            'for line in sys.stdin:\n'
            '    msg = json.loads(line)\n'
            '    op = msg.get("op")\n'
            '    if op == "shutdown":\n'
            '        print(json.dumps({"id": msg["id"], "ok": True}), flush=True)\n'
            '        break\n'
            '    if op == "scan_tail":\n'
            '        print(json.dumps({"id": msg["id"], "ok": True, "result": {"full": True, "start": 0, "size": 1, "mtime_ns": 1}}), flush=True)\n',
            encoding='utf-8',
        )
        worker = TranscriptWorker(wedged_stub)
        self.addCleanup(worker.close)
        real_popen = subprocess.Popen
        spawns = []

        def fake_popen(cmd, **kwargs):
            spawns.append(len(spawns) + 1)
            target = wedged_stub if len(spawns) == 1 else healthy_stub
            return real_popen([sys.executable, '-u', str(target)], **kwargs)

        with patch('app.transcript_worker.subprocess.Popen', side_effect=fake_popen):
            t0 = time.perf_counter()
            res1 = worker.scan_tail(str(wedged_stub), messages=10, chunk=1024, timeout=0.10)
            dt1 = time.perf_counter() - t0
            self.assertIsNone(res1)
            self.assertLess(dt1, 0.8)
            res2 = worker.scan_tail(str(wedged_stub), messages=10, chunk=1024, timeout=0.10)
            self.assertIsNone(res2)
            # After 2 consecutive timeouts, wedged proc_1 is detached & recycled without permanently disabling worker.
            self.assertIsNone(worker._process)
            self.assertEqual(worker._recycles, 1)
            self.assertEqual(worker._consecutive_failures, 0)
            # Next request spawns healthy proc_2 and succeeds even while proc_1 exits asynchronously!
            res3 = worker.scan_tail(str(healthy_stub), messages=10, chunk=1024, timeout=1.0)
            self.assertIsNotNone(res3)
            self.assertTrue(res3['full'])
            self.assertEqual(len(spawns), 2)
            self.assertEqual(worker._consecutive_failures, 0)
            self.assertEqual(worker._recycles, 0)

    def test_transcript_worker_concurrent_send_recycle_and_close_safe(self):
        stub = self.root / 'echo_worker.py'
        stub.write_text('import sys, time\nfor _ in sys.stdin:\n    time.sleep(0.05)\n', encoding='utf-8')
        worker = TranscriptWorker(stub)
        self.addCleanup(worker.close)
        real_popen = subprocess.Popen

        def fake_popen(cmd, **kwargs):
            return real_popen([sys.executable, '-u', str(stub)], **kwargs)

        errors = []
        stop_sending = threading.Event()
        with patch('app.transcript_worker.subprocess.Popen', side_effect=fake_popen):
            self.assertTrue(worker._ensure_started())

            def spammer():
                while not stop_sending.is_set():
                    try:
                        worker.cancel_prefetch()
                        worker._send({'id': 0, 'op': 'ping'})
                    except Exception as exc:
                        errors.append(exc)

            threads = [threading.Thread(target=spammer, daemon=True) for _ in range(4)]
            for t in threads:
                t.start()
            time.sleep(0.03)
            worker._recycle_wedged(worker._process)
            time.sleep(0.03)
            worker.close()
            stop_sending.set()
            for t in threads:
                t.join(timeout=2.0)
        self.assertEqual(errors, [], f'Concurrent send/close raised: {errors}')

    def test_timed_out_formula_omits_static_html_and_skips_cache_for_live_upgrade(self):
        pres = HistoryPresentation()
        fake_renderer = unittest.mock.Mock()
        fake_renderer.style.return_value = {'px': 13, 'color': '#111111'}
        fake_renderer.retag.side_effect = lambda h: h
        row = {'role': 'assistant', 'text': 'Formula $E=mc^2$ here.'}

        # Real QGuiApplication context + timed-out math wait_table (complete=False).
        self.assertIsInstance(QGuiApplication.instance(), QGuiApplication)
        fake_renderer.wait_table.return_value = ({}, False)
        with patch('app.math_render.shared', return_value=fake_renderer):
            prepared = pres.prepare({0: row}, formula_wait=0.05)
            blocks = prepared[0]['_rendered']
            self.assertTrue(blocks)
            self.assertNotIn('html', blocks[0], 'Timed-out formula block must not bake static HTML')
            self.assertEqual(len(pres.cache.items), 0, 'Incomplete formula body must not poison cache')

            # Once MathJax finishes (complete=True with rendered entry), HTML is built and cached.
            fake_renderer.wait_table.return_value = (
                {'IE=mc^2': {'src': 'image://umath/abc', 'w': 20, 'h': 12, 'f': 10}},
                True,
            )
            prepared_ok = pres.prepare({0: row}, formula_wait=0.05)
            blocks_ok = prepared_ok[0]['_rendered']
            self.assertIn('html', blocks_ok[0])
            self.assertGreater(len(pres.cache.items), 0)

    def test_cancel_before_prepare_blocks_stale_promotion_and_promoted_cancel_retries(self):
        c = self.controller
        path = self.root / 'promote_race.jsonl'
        _write_heavy_under_256k(path, str(self.ws), 'prace')
        c._sessions = [{'id': 'prace', 'title': 'Promote Race', 'file': str(path), 'workspace': str(self.ws)}]
        c.sessionPreview.busy_until = 0.0
        toasts = []
        c.toast.connect(toasts.append)

        # Part 1: prefetch -> cancel() -> prepare() must NOT promote stale bg job.
        entered = threading.Event()
        release = threading.Event()
        real_open = c.transcripts.open
        calls = []

        def gated_open(file, **kwargs):
            calls.append(len(calls) + 1)
            if len(calls) == 1:
                entered.set()
                release.wait(3.0)
                if kwargs.get('cancelled', lambda: False)():
                    raise Cancelled()
            return real_open(file, **kwargs)

        try:
            with patch.object(c.transcripts, 'open', side_effect=gated_open):
                c.sessionPreview.prefetch('prace')
                self.assertTrue(entered.wait(3.0))
                c.sessionPreview.cancel()
                token = self._next_token()
                done = []
                c.sessionPreview.ready.connect(lambda tok, ok: done.append(ok) if tok == token else None)
                c.sessionPreview.prepare('prace', token)
                # Fresh foreground job must launch separately instead of promoting the cancelled bg job.
                self._wait(lambda: bool(done), 'fresh fg after cancel')
                self.assertTrue(done[0])
                self.assertEqual(toasts, [])
                release.set()
                self._wait(lambda: not c.sessionPreview._bg_reading, 'bg drain')
        finally:
            release.set()

        # Part 2: if a promoted bg job raises Cancelled right at the boundary, SessionPreview retries cleanly.
        c.sessionPreview.warm.clear()
        c.sessionPreview.last_prefetch.clear()
        c.sessionPreview.busy_until = 0.0
        entered2 = threading.Event()
        release2 = threading.Event()
        calls2 = []

        def cancel_once_open(file, **kwargs):
            calls2.append(len(calls2) + 1)
            if len(calls2) == 1:
                entered2.set()
                release2.wait(3.0)
                raise Cancelled()
            return real_open(file, **kwargs)

        try:
            with patch.object(c.transcripts, 'open', side_effect=cancel_once_open):
                c.sessionPreview.prefetch('prace')
                self.assertTrue(entered2.wait(3.0))
                token2 = self._next_token()
                done2 = []
                c.sessionPreview.ready.connect(lambda tok, ok: done2.append(ok) if tok == token2 else None)
                c.sessionPreview.prepare('prace', token2)
                self.assertTrue(c.sessionPreview._fg_reading)
                release2.set()
                self._wait(lambda: bool(done2), 'retried promoted fg')
                self.assertTrue(done2[0])
                self.assertEqual(calls2, [1, 2])
                self.assertEqual(toasts, [], 'Cancelled promoted job must never emit error toast')
        finally:
            release2.set()

    def test_promoted_bg_lock_wait_switches_to_80ms_foreground_deadline(self):
        repo = TranscriptRepository(self.root / 'promo-lock-cache')
        path = self.root / 'promo_lock.jsonl'
        _write_heavy_under_256k(path, str(self.ws), 'plock')
        key = hashlib.sha256(str(path.resolve()).encode()).hexdigest()
        with repo._lock:
            lock = repo._locks.setdefault(key, threading.Lock())
        lock.acquire()
        promoted = threading.Event()
        try:
            threading.Timer(0.03, promoted.set).start()
            t0 = time.perf_counter()
            snap = repo.open(path, foreground=promoted.is_set)
            dt = time.perf_counter() - t0
            self.assertGreater(snap.count, 0)
            self.assertIn('-fg-', snap.database)
            self.assertLess(dt, 0.5, f'Promoted lock wait did not switch to 80ms deadline: {dt:.2f}s')
        finally:
            lock.release()

    def test_lock_free_scratch_no_ghost_db_live_survival_and_cleanup(self):
        cache_dir = self.root / 'scratch-cache'
        cache_dir.mkdir()
        orphan = cache_dir / 'deadbeef-fg-orphan.sqlite'
        orphan.write_text('stale', encoding='utf-8')
        # B5: readonly connect on missing path must raise without creating a 0-byte ghost file.
        missing = cache_dir / 'does-not-exist.sqlite'
        with self.assertRaises(sqlite3.OperationalError):
            connect(missing, readonly=True)
        self.assertFalse(missing.exists(), 'readonly connect created a 0-byte ghost DB')

        repo = TranscriptRepository(cache_dir)
        self.assertFalse(orphan.exists(), 'TranscriptRepository.__init__ must sweep orphaned -fg- files')

        path = self.root / 'scratch_live.jsonl'
        _write_heavy_under_256k(path, str(self.ws), 'slive')
        canon = repo.open(path)
        with path.open('a', encoding='utf-8') as fh:
            fh.write(json.dumps({'type': 'message', 'id': 'sl-extra', 'parentId': 'slive-f11', 'message': {'role': 'user', 'content': 'extra1'}}) + '\n')

        locked = threading.Event()
        release = threading.Event()

        def hold():
            conn = sqlite3.connect(canon.database, isolation_level=None, timeout=15)
            try:
                conn.execute('BEGIN IMMEDIATE')
                locked.set()
                release.wait(3.0)
                conn.execute('ROLLBACK')
            finally:
                conn.close()

        tw = threading.Thread(target=hold, daemon=True)
        tw.start()
        self.assertTrue(locked.wait(3.0))
        try:
            snap1 = repo.open(path, foreground=True)
            db1 = Path(snap1.database)
            self.assertIn('-fg-', db1.name)
            self.assertTrue(db1.is_file())
            self.assertFalse(Path(str(db1) + '-wal').exists(), 'Ephemeral scratch DB must not create -wal sidecar')
            # Second fallback while snap1 is still live must NOT delete snap1's backing DB!
            snap2 = repo.open(path, foreground=True)
            db2 = Path(snap2.database)
            self.assertNotEqual(db1, db2)
            self.assertTrue(db1.is_file(), 'Second fallback destroyed live snap1 backing DB')
            self.assertTrue(snap1.page(0), 'Live snap1 became unreadable')
        finally:
            release.set()
            tw.join(timeout=3.0)

        # Canonical open succeeds while snap1 is still alive -> snap1 survives, dropped snap2 gets swept.
        del snap2
        gc.collect()
        canon2 = repo.open(path, foreground=True)
        self.assertNotIn('-fg-', Path(canon2.database).name)
        self.assertTrue(db1.is_file(), 'Canonical open deleted still-live snap1 scratch DB')
        self.assertFalse(db2.exists(), 'Dropped snap2 scratch DB leaked on disk')
        del snap1
        gc.collect()
        self.assertFalse(db1.exists(), 'Released snap1 scratch DB was not cleaned up')

    def test_fast_readonly_recovers_from_stale_index_and_handles_malformed_jsonl_and_stubs(self):
        # B6: StaleIndex during fast.page() must fall through cleanly instead of propagating.
        repo = TranscriptRepository(self.root / 'stale-cache')
        path = self.root / 'stale_test.jsonl'
        _write_heavy_under_256k(path, str(self.ws), 'stale')
        repo.open(path)
        from app.transcript_index import Snapshot
        real_page = Snapshot.page
        raised = []

        def flaky_page(snap, page_no):
            if not raised:
                raised.append(1)
                raise StaleIndex('concurrent writer refreshed revision')
            return real_page(snap, page_no)

        with patch.object(Snapshot, 'page', flaky_page):
            snap = repo.open(path, foreground=True)
        self.assertEqual(len(raised), 1)
        self.assertGreater(snap.count, 0)

        # I6: Malformed JSONL entries in Python open_recent must not crash.
        malformed = self.root / 'malformed_big.jsonl'
        lines = [json.dumps({'type': 'session', 'cwd': str(self.ws)})]
        parent = None
        for i in range(40):
            uid, aid = f'u{i}', f'a{i}'
            lines.append(json.dumps({'type': 'message', 'id': uid, 'parentId': parent, 'message': {'role': 'user', 'content': 'Q ' + 'x' * 8000}}))
            lines.append(json.dumps({'type': 'message', 'id': 12345, 'parentId': uid, 'message': ['bad']}))
            lines.append(json.dumps({'type': 'message', 'id': aid, 'parentId': uid, 'message': {'role': 'assistant', 'content': 'A ' + 'y' * 8000}}))
            parent = aid
        malformed.write_text('\n'.join(lines) + '\n', encoding='utf-8')
        with patch('app.transcript_worker.shared_worker', return_value=None):
            partial = repo.open_recent(malformed, messages=200, chunk=16384, max_bytes=128 * 1024, min_messages=6)
        self.assertIsNotNone(partial)
        self.assertTrue(partial.partial)
        self.assertGreater(partial.count, 0)

        # I4: Controller.__new__ stub compatibility for _ensure_project without __init__.
        stub = Controller.__new__(Controller)
        stub.store = Store(self.root / 'stub-store')
        proj = stub._ensure_project(str(self.ws), reopen=True)
        self.assertIsNotNone(proj)
        self.assertEqual(Path(proj['path']).resolve(), self.ws.resolve())

        # I9: diagnostics_enabled treats false/no/off/0 as disabled.
        for disabled_val in ('', '0', 'false', 'FALSE', 'no', 'off'):
            with patch.dict(os.environ, {'UMEKO_DIAGNOSTICS': disabled_val}):
                self.assertFalse(diagnostics_enabled(), disabled_val)

        # I7: wait_table with timeout=0 still collects already-completed cached formulas.
        renderer = MathRenderer()
        self.addCleanup(renderer.close)
        style = renderer.style()
        key = renderer._entry('x', False, style)[0]
        renderer.cache.put(key, {'src': 'image://umath/' + key, 'w': 10, 'h': 10, 'f': 8, 'bytes': 32})
        with patch.object(renderer, 'ensure', side_effect=lambda tex, disp, st, done=None: done(renderer.cache.get(key)) if done else renderer.cache.get(key)):
            table, complete = renderer.wait_table([{'tex': 'x', 'display': False}], 0.0, style)
        self.assertTrue(complete)
        self.assertIn('Ix', table)

    def test_rapid_consecutive_switching_12_sessions_zero_bleed_or_dropped_tail(self):
        c = self.controller
        sessions = []
        for i in range(12):
            path = self.root / f'rapid_{i}.jsonl'
            if i % 3 == 0:
                _write_large(path, str(self.ws), f'rapid{i}', turns=70, tool_bytes=4500)
                tail_marker = f'Answer rapid{i} #69'
            else:
                _write_heavy_under_256k(path, str(self.ws), f'rapid{i}')
                tail_marker = f'Final rapid{i} #11'
            sessions.append({'id': f'rapid{i}', 'title': f'Rapid {i}', 'file': str(path), 'workspace': str(self.ws), '_tail': tail_marker})
        c._sessions = [{k: v for k, v in row.items() if k != '_tail'} for row in sessions]

        # Fire 12 rapid consecutive sidebar-style prepares without waiting between clicks.
        last_token = 0
        delivered = []
        c.sessionPreview.ready.connect(lambda tok, ok: delivered.append((tok, ok)))
        for row in sessions:
            last_token = self._next_token()
            c.sessionPreview.prepare(row['id'], last_token)
            self.app.processEvents()
        self._wait(lambda: any(tok == last_token for tok, _ in delivered), 'final rapid prepare')
        self.assertEqual([tok for tok, _ in delivered], [last_token], f'Stale ready leaked: {delivered}')
        self.assertTrue(delivered[0][1])
        self.assertTrue(c.sessionPreview.activate(last_token))
        self.assertEqual(c.activeSession, 'rapid11')
        self.assertIn('Final rapid11 #11', c.displayMessage(c.messageCount - 1)['text'])
        self.assertTrue(c._view.follow_tail)

        # Also test rapid direct openSession() across all 12 sessions in reverse ending on rapid0 (large).
        for row in reversed(sessions):
            c.openSession(row['id'])
            self.app.processEvents()
        self._wait(lambda: c.activeSession == 'rapid0' and c.messageCount > 0, 'final rapid openSession')
        self.assertIn('Answer rapid0 #69', c.displayMessage(c.messageCount - 1)['text'])
        self.assertTrue(c._view.follow_tail)

    def test_structured_diagnostics_logging_and_zero_overhead_when_unset(self):
        c = self.controller
        diag_file = self.root / 'session_diag.log'

        # Zero overhead when UMEKO_DIAGNOSTICS is unset.
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('UMEKO_DIAGNOSTICS', None)
            self.assertFalse(diagnostics_enabled())
            self.assertIsNone(SessionOpenTrace.begin('s1'))

        small_file = self.root / 'diag_small.jsonl'
        large_file = self.root / 'diag_large.jsonl'
        _write_heavy_under_256k(small_file, str(self.ws), 'dsmall')
        _write_large(large_file, str(self.ws), 'dlarge', turns=120, tool_bytes=4500)
        c._sessions = [
            {'id': 'dsmall', 'title': 'Diag Small', 'file': str(small_file), 'workspace': str(self.ws)},
            {'id': 'dlarge', 'title': 'Diag Large', 'file': str(large_file), 'workspace': str(self.ws)},
        ]

        with patch.dict(os.environ, {'UMEKO_DIAGNOSTICS': str(diag_file)}):
            # 1) Cold <256KB async
            self._open_via_preview('dsmall')
            # 2) Cold >256KB partial
            self._open_via_preview('dlarge')
            # 3) Hot cached switch back to dsmall
            self._open_via_preview('dsmall')
            # 4) Contended SQLite write lock fallback
            lock_f = self.root / 'diag_locked.jsonl'
            _write_heavy_under_256k(lock_f, str(self.ws), 'dlocked')
            c._sessions.append({'id': 'dlocked', 'title': 'Diag Locked', 'file': str(lock_f), 'workspace': str(self.ws)})
            snap_init = c.transcripts.open(lock_f)
            with lock_f.open('a', encoding='utf-8') as fh:
                fh.write(json.dumps({'type': 'message', 'id': 'dl-tail', 'parentId': 'dlocked-f11', 'message': {'role': 'user', 'content': 'diag tail'}}) + '\n')
            acq, rel = threading.Event(), threading.Event()
            def hold():
                conn = sqlite3.connect(snap_init.database, isolation_level=None, timeout=15)
                try:
                    conn.execute('BEGIN IMMEDIATE')
                    acq.set()
                    rel.wait(2.0)
                    conn.execute('ROLLBACK')
                finally:
                    conn.close()
            t_hold = threading.Thread(target=hold, daemon=True)
            t_hold.start()
            self.assertTrue(acq.wait(3.0))
            try:
                self._open_via_preview('dlocked')
            finally:
                rel.set()
                t_hold.join(timeout=3.0)

        lines = [ln for ln in diag_file.read_text(encoding='utf-8').splitlines() if ln.startswith('SESSION_OPEN_PHASE ')]
        self.assertGreaterEqual(len(lines), 4, lines)
        required = ('id=', 'total_ms=', 'io_ms=', 'parse_ms=', 'lock_wait_ms=', 'model_ms=', 'mode=', 'size_bytes=')
        for line in lines:
            for field in required:
                self.assertIn(field, line, line)
            self.assertIsNotNone(re.search(r'total_ms=\d+\.\d{2}', line), line)
        modes = [re.search(r'mode=(\S+)', ln).group(1) for ln in lines]
        self.assertIn('cold_small_async', modes)
        self.assertIn('cold_large_partial', modes)
        self.assertIn('hot_cache', modes)
        self.assertIn('cold_lock_fallback', modes)
        self.assertTrue(any('contended=1' in ln for ln in lines), lines)


def run_latency_benchmark() -> dict:
    """Run a reproducible multi-scenario session-open latency benchmark and return JSON metrics."""
    app = qt_application()
    with tempfile.TemporaryDirectory(prefix='umeko-539-bench-cli-') as td:
        root = Path(td)
        ws = root / 'ws'
        ws.mkdir()
        with patch.dict(os.environ, {'UMEKO_DATA_DIR': str(root / 'profile')}):
            Store().save()
            c = Controller(ROOT)
            try:
                sessions = []
                for i in range(6):
                    f = root / f'small_{i}.jsonl'
                    _write_heavy_under_256k(f, str(ws), f'small_{i}')
                    sessions.append({'id': f'small_{i}', 'title': f'Small {i}', 'file': str(f), 'workspace': str(ws)})
                for i in range(4):
                    f = root / f'large_{i}.jsonl'
                    _write_large(f, str(ws), f'large_{i}', turns=300, tool_bytes=6000)
                    sessions.append({'id': f'large_{i}', 'title': f'Large {i}', 'file': str(f), 'workspace': str(ws)})
                hover_f = root / 'hover_big.jsonl'
                _write_large(hover_f, str(ws), 'hover_big', turns=300, tool_bytes=6000)
                sessions.append({'id': 'hover_big', 'title': 'Hover', 'file': str(hover_f), 'workspace': str(ws)})
                c._sessions = sessions

                tok = 0

                def open_preview(sid):
                    nonlocal tok
                    tok += 1
                    t = tok
                    done = []
                    cb = lambda tk, ok: done.append(ok) if tk == t else None
                    c.sessionPreview.ready.connect(cb)
                    try:
                        mon = _HeartbeatMonitor(10)
                        mon.start()
                        t0 = time.perf_counter()
                        c.sessionPreview.prepare(sid, t)
                        deadline = time.monotonic() + 15.0
                        while not done and time.monotonic() < deadline:
                            app.processEvents()
                            time.sleep(0.002)
                        assert done and done[0]
                        assert c.sessionPreview.activate(t)
                        dt = (time.perf_counter() - t0) * 1000.0
                        stall = mon.stop()
                        return dt, stall
                    finally:
                        c.sessionPreview.ready.disconnect(cb)

                def stats(pairs):
                    lats = [p[0] for p in pairs]
                    stalls = [p[1] for p in pairs]
                    return {
                        'n': len(lats),
                        'p50_ms': round(_percentile(lats, 50), 2),
                        'p95_ms': round(_percentile(lats, 95), 2),
                        'p99_ms': round(_percentile(lats, 99), 2),
                        'max_ms': round(max(lats), 2),
                        'ui_max_stall_ms': round(max(stalls), 2),
                    }

                cold_small = [open_preview(f'small_{i}') for i in range(6)]
                hot_cache = [open_preview(f'small_{i % 6}') for i in range(12)]
                cold_large = [open_preview(f'large_{i}') for i in range(4)]

                # Contended: hover prefetch + SQLite write lock simultaneously
                cont_pairs = []
                for k in range(3):
                    cf = root / f'cont_{k}.jsonl'
                    _write_heavy_under_256k(cf, str(ws), f'cont_{k}')
                    c._sessions.append({'id': f'cont_{k}', 'title': f'Cont {k}', 'file': str(cf), 'workspace': str(ws)})
                    init_snap = c.transcripts.open(cf)
                    with cf.open('a', encoding='utf-8') as fh:
                        fh.write(json.dumps({'type': 'message', 'id': f'app-{k}', 'parentId': f'cont_{k}-f11', 'message': {'role': 'user', 'content': f'tail {k}'}}) + '\n')
                    c.sessionPreview.busy_until = 0.0
                    c.sessionPreview.last_prefetch.clear()
                    h_enter, h_rel = threading.Event(), threading.Event()
                    l_acq, l_rel = threading.Event(), threading.Event()
                    real_or, real_op = c.transcripts.open_recent, c.transcripts.open

                    def slow_h(file, **kw):
                        if Path(file).name == 'hover_big.jsonl':
                            h_enter.set()
                            h_rel.wait(2.0)
                        return real_or(file, **kw)

                    def slow_ho(file, **kw):
                        if Path(file).name == 'hover_big.jsonl':
                            h_enter.set()
                            h_rel.wait(2.0)
                        return real_op(file, **kw)

                    def hold_db():
                        conn = sqlite3.connect(init_snap.database, isolation_level=None, timeout=15)
                        try:
                            conn.execute('BEGIN IMMEDIATE')
                            l_acq.set()
                            l_rel.wait(2.0)
                            conn.execute('ROLLBACK')
                        finally:
                            conn.close()

                    tw = threading.Thread(target=hold_db, daemon=True)
                    tw.start()
                    assert l_acq.wait(3.0)
                    try:
                        with patch.object(c.transcripts, 'open_recent', side_effect=slow_h), \
                                patch.object(c.transcripts, 'open', side_effect=slow_ho):
                            c.sessionPreview.prefetch('hover_big')
                            assert h_enter.wait(3.0)
                            cont_pairs.append(open_preview(f'cont_{k}'))
                    finally:
                        h_rel.set()
                        l_rel.set()
                        tw.join(timeout=3.0)
                        drain = time.monotonic() + 3.0
                        while c.sessionPreview._bg_reading and time.monotonic() < drain:
                            app.processEvents()
                            time.sleep(0.002)

                return {
                    'hot_cached': stats(hot_cache),
                    'cold_under_256kb': stats(cold_small),
                    'cold_over_256kb_unindexed': stats(cold_large),
                    'contended_hover_and_sqlite_lock': stats(cont_pairs),
                }
            finally:
                c.close()


if __name__ == '__main__':
    if '--benchmark' in sys.argv:
        print(json.dumps(run_latency_benchmark(), indent=2))
    else:
        unittest.main(verbosity=2)
