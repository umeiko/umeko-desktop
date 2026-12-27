"""Check ownership while the transcript reader is blocked waiting for its next line."""
from concurrent.futures import ThreadPoolExecutor
import gc
import json
from pathlib import Path
from queue import Queue
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weakref

from app import transcript_worker
from app.transcript_index import Cancelled


class _Line(bytearray):
    """Weak-referenceable input accepted by json.loads."""


class _Object(dict):
    """Weak-referenceable decoded JSON object."""


class _Pipe:
    def __init__(self):
        self.lines = Queue()
        self.waiting = threading.Event()

    def __iter__(self):
        return self

    def __next__(self):
        self.waiting.set()
        line = self.lines.get()
        if line is None:
            raise StopIteration
        return line

    def close(self):
        self.lines.put(None)


class TranscriptReaderTests(unittest.TestCase):
    def setUp(self):
        self.decoded = []

        def loads(raw):
            message = json.loads(raw, object_hook=_Object)
            if isinstance(message, dict) and 'result' in message:
                self.decoded.append(weakref.ref(message['result']))
            return message

        # A Mock recording call arguments would itself keep the input alive.
        codec = SimpleNamespace(loads=loads, dumps=json.dumps)
        decoder = patch.object(transcript_worker, 'json', codec)
        decoder.start()
        self.addCleanup(decoder.stop)
        self.worker = transcript_worker.TranscriptWorker(Path('unused'))
        self.sent = Queue()

        def send(payload, **kwargs):
            self.sent.put(payload)
            return True

        self.worker._send = send
        self.pipe = _Pipe()
        self.proc = SimpleNamespace(stdout=self.pipe, poll=lambda: None)
        self.worker._process = self.proc
        self.reader = threading.Thread(target=self.worker._read_loop, args=(self.proc,), daemon=True)
        self.reader.start()
        self.addCleanup(self.stop_reader)
        self.assertTrue(self.pipe.waiting.wait(3))

    def stop_reader(self):
        self.pipe.close()
        self.reader.join(3)
        self.assertFalse(self.reader.is_alive())

    def feed(self, data):
        line = _Line(data)
        ref = weakref.ref(line)
        self.pipe.waiting.clear()
        self.pipe.lines.put(line)
        del line
        # No ping, EOF or second response to overwrite the reader's locals.
        self.assertTrue(self.pipe.waiting.wait(3))
        gc.collect()
        self.assertTrue(ref() is None, 'reader retained raw input')

    def reply(self, request_id, marker):
        data = {'id': request_id, 'ok': True, 'result': {'text': marker * (1024 * 1024)}}
        count = len(self.decoded)
        self.feed(json.dumps(data).encode() + b'\n')
        self.assertEqual(len(self.decoded), count + 1)
        return self.decoded[-1]

    def assert_discarded(self, request_id):
        result = self.reply(request_id, 's')
        self.assertTrue(result() is None, 'reader retained a discarded result')

    def test_delayed_consumer_owns_reply_until_it_releases_box(self):
        event, box = threading.Event(), []
        event_ref = weakref.ref(event)
        self.worker._pending[1] = (event, box)
        result = self.reply(1, 'a')
        self.assertTrue(event.is_set())
        self.assertIs(result(), box[0]['result'])
        self.assertEqual(box[0]['result']['text'], 'a' * (1024 * 1024))
        del event, box
        gc.collect()
        self.assertIsNone(event_ref())
        self.assertIsNone(result())

    def test_cancelled_request_releases_callback_and_late_reply(self):
        flag = threading.Event()
        owner = weakref.ref(flag)
        with ThreadPoolExecutor(1) as pool:
            job = pool.submit(self.worker.scan_entries, 'old', cancelled=flag.is_set)
            request = self.sent.get(timeout=3)
            flag.set()
            with self.assertRaises(Cancelled):
                job.result(timeout=3)
        self.assertEqual(self.sent.get(timeout=3)['target'], request['id'])
        del job, flag
        gc.collect()
        self.assertIsNone(owner())
        self.assert_discarded(request['id'])

    def test_timeout_discards_late_reply_without_exposing_transcript_in_diagnostics(self):
        sentinel = 'private-transcript-marker'
        with patch.object(transcript_worker.native_diagnostics, 'record_fallback') as report:
            self.assertIsNone(self.worker.scan_entries(sentinel, timeout=0.05))
            request = self.sent.get(timeout=3)
            self.assertEqual(self.sent.get(timeout=3)['target'], request['id'])
            self.assert_discarded(request['id'])
            report.assert_called_once()
            self.assertNotIn(sentinel, str(report.call_args))

    def test_rapid_switches_discard_stale_replies_and_preserve_active_requests(self):
        with ThreadPoolExecutor(5) as pool:
            flags = [threading.Event() for _ in range(3)]
            old = [pool.submit(self.worker.scan_entries, str(i), cancelled=flag.is_set)
                   for i, flag in enumerate(flags)]
            ids = [self.sent.get(timeout=3)['id'] for _ in old]
            latest = pool.submit(self.worker.scan_entries, 'latest')
            latest_id = self.sent.get(timeout=3)['id']
            other = pool.submit(self.worker.scan_entries, 'other')
            other_id = self.sent.get(timeout=3)['id']
            for flag in flags:
                flag.set()
            for job in old:
                with self.assertRaises(Cancelled):
                    job.result(timeout=3)
            other_ref = self.reply(other_id, 'b')
            for req_id in reversed(ids):
                self.assert_discarded(req_id)
            latest_ref = self.reply(latest_id, 'l')
            self.assertEqual(latest.result(timeout=3)['text'], 'l' * (1024 * 1024))
            self.assertEqual(other.result(timeout=3)['text'], 'b' * (1024 * 1024))
        del latest, other
        gc.collect()
        self.assertIsNone(latest_ref())
        self.assertIsNone(other_ref())

    def test_malformed_lines_do_not_consume_pending_request(self):
        event, box = threading.Event(), []
        self.worker._pending[1] = (event, box)
        self.feed(b'{"text":"' + b'x' * (1024 * 1024))
        self.feed(b'[]\n')
        self.assert_discarded('1')
        self.assert_discarded(True)
        self.assertFalse(event.is_set())
        self.reply(1, 'v')
        self.assertTrue(event.is_set())
        self.assertEqual(len(box), 1)

    def test_replaced_process_cannot_deliver_or_wake_replacement_on_eof(self):
        replacement = object()
        event, box = threading.Event(), []
        with self.worker._lock:
            self.worker._process = replacement
            self.worker._pending[1] = (event, box)
        self.assert_discarded(1)
        self.pipe.close()
        self.reader.join(3)
        self.assertIs(self.worker._process, replacement)
        self.assertFalse(event.is_set())
        self.assertEqual(box, [])

    def test_current_eof_wakes_waiter_without_a_result(self):
        with patch.object(transcript_worker.native_diagnostics, 'record_fallback'):
            with ThreadPoolExecutor(1) as pool:
                job = pool.submit(self.worker.scan_entries, 'active')
                self.sent.get(timeout=3)
                self.pipe.close()
                self.assertIsNone(job.result(timeout=3))
        self.assertFalse(self.worker._pending)
        self.assertIsNone(self.worker._process)
