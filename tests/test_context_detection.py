"""Exercise context evidence using the real chat transport and isolated providers."""
import copy
import json
import os
import re
import tempfile
import threading
import time
import unittest
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PySide6.QtCore import QObject
from PySide6.QtGui import QGuiApplication
from app.context_detection import refusal_limits
from app.controller_context import ContextDiscovery
from app.gateway import Gateway
from app.integration import UnconfiguredAdapter
from app.model_context import (context_caps, normalize_context, provider_limits,
                               record_limits, reset_route, runtime_caps)
from app.provider_models import catalog_limits, fetch_available_models, fetch_context_limits
from app.provider_plugins import ProviderPlugins
from app.request_diagnostics import RequestFailure


class ContextTests(unittest.TestCase):
    def test_corpus_and_structured_errors(self):
        for message, key, limit in json.loads(Path(__file__).with_name("context-limit-cases.json").read_text()):
            self.assertEqual(refusal_limits(message), {key: limit} if limit else {}, message)
        error = {"code": "context_length_exceeded", "max_input_tokens": 8192, "requested": 90000}
        self.assertEqual(refusal_limits("", {"status": 400, "body": {"error": error}}), {"input": 8192})
        for code in (401, 403, 413, 429, 502):
            self.assertFalse(refusal_limits("", {"status": code, "body": {"error": error}}))

    def test_conflicts_manual_edits_and_reset(self):
        row = {"upstream": "m"}
        record_limits(row, {"window": 262144, "input": 96000}, "catalog")
        record_limits(row, {"window": 65536}, "observed")
        record_limits(row, {"window": 131072}, "observed")
        record_limits(row, {"window": 262144, "input": 96000}, "catalog")
        record_limits(row, {"input": 30000}, "verified")
        self.assertTrue(row["contextDetection"]["conflict"])
        self.assertEqual(row["contextWindow"], 65536)
        self.assertEqual(runtime_caps(row), {"contextInputLimit": 96000, "contextTotalLimit": 65536})
        self.assertEqual(normalize_context({"upstream": "m", "alias": "renamed"}, row)["contextWindow"], 65536)
        self.assertEqual(normalize_context({"upstream": "different"}, row)["contextWindow"], 128000)
        self.assertNotIn("contextDetection", normalize_context(row, {}))
        row.update(contextWindowAuto=False, contextWindow=200000)
        record_limits(row, {"window": 32768}, "observed")
        self.assertEqual(row["contextWindow"], 200000)
        self.assertFalse(runtime_caps(row))
        reset_route({"models": [row]})
        self.assertFalse(context_caps(row))
        self.assertEqual(row["contextWindow"], 200000)

    def test_plugin_detail_legacy_and_model_prefix(self):
        legacy = SimpleNamespace(list_models=lambda refresh: [{"id": "a", "contextWindow": 64000}])
        plugin = SimpleNamespace(_lease=lambda pid: nullcontext(legacy))
        self.assertEqual(ProviderPlugins.context_limits(plugin, "p", "a"), {"window": 64000})
        legacy.context_limits = lambda model: {"inputTokenLimit": 32768, "max_tokens": 400}
        self.assertEqual(ProviderPlugins.context_limits(plugin, "p", "a"), {"input": 32768})
        self.assertEqual(catalog_limits({"models/a": 64000}, "a"), {"window": 64000})
        self.assertEqual(catalog_limits({"models/a": 64000, "a": 32000}, "a"), {"window": 32000})
        self.assertFalse(catalog_limits({"other/a": 64000}, "a"))
        self.assertFalse(provider_limits({"max_output_tokens": 8192, "max_tokens": 8192}))


class TransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        owner = self
        self.calls = []
        self.gate = threading.Event()
        self.mode = "ok"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, payload, status=200, stream=False):
                raw = json.dumps(payload).encode()
                if stream:
                    raw = b"data: " + raw + b"\n\ndata: [DONE]\n\n"
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                try:
                    self.wfile.write(raw)
                except OSError:
                    pass

            def do_GET(self):
                if self.headers.get("Authorization") != "Bearer synthetic":
                    return self.send({}, 401)
                if owner.mode == "failed":
                    return self.send({}, 403)
                if self.path == "/v1/models":
                    if owner.mode == "detail":
                        return self.send({}, 404)
                    return self.send({"data": [{"id": "actual", "max_tokens": 4096},
                                               {"id": "known", "max_model_len": 131072}]})
                self.send({"id": "actual", "inputTokenLimit": 64000})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls.append(body)
                if owner.mode == "block":
                    owner.gate.wait(4)
                if owner.mode in ("433", "stream", "429"):
                    error = {"error": {"code": "context_length_exceeded",
                                       "message": "The maximum context length is 65536 tokens."}}
                    return self.send(error, 200 if owner.mode == "stream" else int(owner.mode), owner.mode == "stream")
                markers = re.findall(r"(?:START|END)=([a-f0-9]{10})", body["messages"][-1]["content"])
                if owner.mode == "truncate":
                    markers = markers[-1:]
                self.send({"choices": [{"message": {"role": "assistant", "content": " ".join(markers)},
                                         "finish_reason": "stop"}],
                           "usage": {"prompt_tokens": 0 if owner.mode == "uncounted" else 8181}})

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=lambda: server.serve_forever(.01), daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.gate.set)
        self.row = {"alias": "friendly", "upstream": "actual", "contextWindowAuto": True}
        self.provider = {"id": "fixture", "name": "Fixture", "api": "openai", "key": "synthetic",
                         "baseUrl": f"http://127.0.0.1:{server.server_port}/v1", "models": [self.row],
                         "proxy": {"mode": "direct"}}
        self.other = copy.deepcopy(self.provider)
        self.other["id"] = "other"
        self.other["models"][0]["alias"] = "second"
        c = self.controller = QObject()
        c.store = SimpleNamespace(directory=Path(self.temp.name), save=Mock(),
                                  data={"providers": [self.provider, self.other], "selectedProvider": "fixture",
                                        "selectedModel": "friendly"})
        c.gateway = Gateway(c.store, UnconfiguredAdapter())
        self.addCleanup(c.gateway.close)
        c._models_busy = lambda _: False
        c._pool = SimpleNamespace(records={}, protected=lambda r: r.busy, retire=Mock())
        c.contextUsageChanged = Mock()
        self.discovery = ContextDiscovery(c)
        self.addCleanup(self.discovery.close)

    def wait(self, predicate=None):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.app.processEvents()
            if (predicate() if predicate else not self.discovery.jobs):
                return
            time.sleep(.005)
        self.fail("context probe timed out")

    def test_catalog_and_on_demand(self):
        rows = {row["upstream"]: row for row in fetch_available_models(self.provider)}
        self.assertTrue(all(r["contextWindowAuto"] for r in rows.values()))
        self.assertNotIn("providerContextWindow", rows["actual"])
        self.assertEqual(rows["known"]["providerContextWindow"], 131072)
        self.mode = "detail"
        self.assertEqual(fetch_context_limits(self.provider, "actual", None), ({"input": 64000}, "detail"))
        self.discovery.refresh("fixture", "actual")
        self.wait()
        self.mode = "failed"
        self.discovery.refresh("fixture", "actual")
        self.wait()
        self.assertEqual(self.discovery.info("fixture", "actual")["status"], "failed")
        self.assertEqual(self.row["contextWindow"], 64000)
        self.assertFalse(self.calls)

    def test_plugin_uses_same_discovery_and_preserves_manual_setting(self):
        self.provider.update(api="plugin", pluginId="test")
        self.row.update(contextWindow=131072, contextWindowAuto=False)
        self.controller.gateway.plugins = Mock()
        self.controller.gateway.plugins.context_limits.return_value = {"input": 32768}
        self.discovery.refresh("fixture", "actual")
        self.wait()
        self.controller.gateway.plugins.context_limits.assert_called_once_with("fixture", "actual")
        self.assertEqual(self.row["contextWindow"], 131072)
        info = self.discovery.info("fixture", "actual")
        self.assertEqual((info["automatic"], info["source"]), (32768, "plugin"))
        self.assertFalse(self.calls)

    def test_ordinary_refusal_and_stream_only_update_routed_model(self):
        c = self.controller
        busy = SimpleNamespace(provider="fixture", model="friendly", busy=True, stale=False)
        other = SimpleNamespace(provider="other", model="second", busy=False, stale=False)
        c._pool.records = {"active": busy, "unrelated": other}
        c.store.data["modelGroup"] = {"enabled": True, "members": [{"provider": "fixture", "model": "friendly"}]}
        for self.mode in ("433", "stream"):
            record_limits(self.row, {"window": 262144}, "catalog")
            with self.assertRaises(RequestFailure):
                list(c.gateway.group_events([{"role": "user", "content": "ok"}]))
            self.wait()
            self.assertEqual(self.row["contextWindow"], 65536)
            self.assertEqual(c.gateway.model_group_descriptor()["contextWindow"], 65536)
            self.assertNotIn("contextDetection", self.other["models"][0])
            self.assertTrue(busy.stale)
            c._pool.retire.assert_not_called()
            self.discovery.clear("fixture", "actual")
        self.assertEqual(len(self.calls), 2)

    def test_deep_probe_uncertain_success_and_failure(self):
        for self.mode, expected in (("truncate", "uncertain"), ("uncounted", "uncounted"), ("429", "failed"),
                                    ("ok", "verified"), ("433", "observed")):
            self.discovery.probe("fixture", "actual", 8192)
            self.wait()
            self.assertEqual(self.discovery.info("fixture", "actual")["status"], expected)
            self.assertEqual(self.row.get("contextWindow", 128000), 65536 if self.mode == "433" else 128000)
        self.assertEqual(self.row["contextDetection"]["verified"], 8181)
        self.assertEqual(len(self.calls), 5)
        for body in self.calls:
            self.assertEqual(len(body["messages"]), 1)
            self.assertNotIn("tools", body)
            self.assertEqual(body["max_tokens"], 64)
        self.assertNotIn("START=", json.dumps(self.row))

    def test_cancel_or_change_route_while_in_flight(self):
        self.mode = "block"
        for i in (1, 2):
            self.gate.clear()
            self.discovery.probe("fixture", "actual", 8192)
            self.wait(lambda: len(self.calls) == i)
            self.discovery.probe("fixture", "actual", 8192)
            if i == 1:
                self.discovery.cancel("fixture", "actual")
            else:
                self.provider["key"] = "changed"
            self.gate.set()
            self.wait()
            self.assertNotIn("contextDetection", self.row)
        self.assertEqual(len(self.calls), 2)

    def test_timeout_drops_late_plugin_result(self):
        self.provider.update(api="plugin", pluginId="test")
        self.controller.gateway.plugins = Mock()
        def slow(*_):
            self.gate.wait(4)
            return {"window": 32768}
        self.controller.gateway.plugins.context_limits.side_effect = slow
        self.discovery.refresh("fixture", "actual")
        self.discovery.timeout.start(10)
        self.wait()
        self.assertEqual(self.discovery.info("fixture", "actual")["status"], "timeout")
        self.gate.set()
        self.wait(lambda: not self.discovery.draining)
        self.assertNotIn("contextDetection", self.row)
