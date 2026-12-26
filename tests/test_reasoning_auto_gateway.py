"""Isolated HTTP evidence for reasoning wire formats, bounded manual test, passive observation & compatibility."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from app.gateway import Gateway, LocalServer
from app.integration import UnconfiguredAdapter
from app.provider_models import fetch_model_windows
from app.request_diagnostics import RequestFailure
from umeko_provider_sdk.network import RequestCancellation


MESSAGES = [{"role": "user", "content": "Reply OK."}]


class ReasoningGatewayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.calls, self.mode, self.rejections, self.observed = [], "answer", [], []
        owner = self

        class Upstream(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, payload, status=200, sse=False):
                raw = (("data: " + json.dumps(payload) + "\n\n") if sse else json.dumps(payload)).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                owner.calls.append((self.path, None))
                self.send({"data": [{"id": "actual", "contextWindow": 8192,
                                     "reasoningLevels": ["level3", "level1"]}], "has_more": False})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                owner.calls.append((self.path, body))
                effort = body.get("reasoning_effort")
                nested = body.get("chat_template_kwargs", {})
                mode = owner.mode
                if mode == "enum" and effort is not None and effort not in ("low", "high"):
                    return self.send({"error": {"param": "reasoning_effort", "message": "invalid reasoning_effort value",
                                                "allowed": ["low", "high"]}}, 400)
                if mode in ("reject-http", "reject-sse"):
                    error = {"error": {"message": "invalid chat_template_kwargs.reasoning_effort; expected one of 'low', 'high'",
                                       "param": "chat_template_kwargs.reasoning_effort", "allowed": ["low", "high"]}}
                    return self.send(error, 200 if mode == "reject-sse" else 400, mode == "reject-sse")
                if mode == "auth":
                    return self.send({"error": {"message": "invalid API key for reasoning_effort"}}, 401)
                if mode == "auth-effort":
                    return self.send({"error": {"message": "invalid reasoning_effort", "allowed": ["low", "high"],
                                               "param": "reasoning_effort"}}, 401)
                if mode in ("anthropic-effort-reject-http", "anthropic-effort-reject-sse"):
                    return self.send({"type": "error", "error": {"type": "invalid_request_error",
                                      "param": "output_config.effort", "message": "invalid effort",
                                      "allowed": ["low", "high"]}},
                                     400 if mode.endswith("http") else 200, mode.endswith("sse"))
                if mode == "anthropic":
                    return self.send({"content": [{"type": "text", "text": "OK"}], "stop_reason": "end_turn"})
                if mode == "responses":
                    return self.send({"object": "response", "status": "completed", "output": [
                        {"type": "message", "content": [{"type": "output_text", "text": "OK"}]}]})
                thinking = (mode == "chat-template" and nested.get("enable_thinking") is True) or (
                    mode == "qwen" and body.get("enable_thinking") is True) or (
                    mode == "always-thinking")
                delta = {"content": "OK"}
                if thinking:
                    delta["reasoning_content"] = "visible reasoning"
                if mode == "split-think":
                    raw = "".join("data: " + json.dumps({"choices": [{"delta": {"content": value}}]}) + "\n\n"
                                  for value in ("<thi", "nk>hidden", "</think>", "OK"))
                    raw = raw.encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    return self.wfile.write(raw)
                self.send({"choices": [{"message": delta, "finish_reason": "stop"}]})

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
        self.thread = threading.Thread(target=lambda: self.upstream.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        self.model = {"alias": "friendly", "upstream": "actual", "reasoningLevels": ["low", "high"],
                      "reasoningLevelsAuto": False, "reasoningFormat": "openai", "reasoningFormatAuto": False}
        self.provider = {"id": "fixture", "name": "Fixture", "api": "openai", "key": "synthetic-key",
                         "baseUrl": f"http://127.0.0.1:{self.upstream.server_port}/v1", "models": [self.model]}
        self.store = SimpleNamespace(directory=Path(self.temp.name), data={"providers": [self.provider]})
        self.gateway = Gateway(
            self.store,
            UnconfiguredAdapter(),
            reasoning_rejected=lambda *args: self.rejections.append(args),
            reasoning_observed=lambda *args: self.observed.append(args),
        )

    def tearDown(self):
        self.upstream.shutdown()
        self.upstream.server_close()
        self.thread.join(timeout=2)
        self.temp.cleanup()

    def complete(self, parameters, max_tokens=512):
        return self.gateway.complete("friendly", MESSAGES, max_tokens=max_tokens, parameters=parameters)

    def test_manual_test_reasoning_sends_bounded_1_to_2_calls_without_error_artifacts(self):
        self.mode = "chat-template"
        res = self.gateway.test_reasoning("friendly", effort="high", format="chat-template", test_off=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["requestCount"], 2)
        self.assertTrue(res["on"]["thinking"])
        self.assertFalse(res["off"]["thinking"])
        self.assertEqual(self.calls[0][1]["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "high"})
        self.assertEqual(self.calls[1][1]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertFalse((self.store.directory / "request-errors").exists())
        self.assertFalse(self.rejections)

    def test_manual_test_reasoning_honors_cancellation_and_auth_errors(self):
        cancel = RequestCancellation()
        cancel.set()
        res = self.gateway.test_reasoning("friendly", effort="high", format="openai", cancelled=cancel)
        self.assertFalse(res["ok"])
        self.assertTrue(res["cancelled"])
        self.assertEqual(self.calls, [])

        self.mode = "auth-effort"
        res_auth = self.gateway.test_reasoning("friendly", effort="high", format="openai")
        self.assertFalse(res_auth["ok"])
        self.assertEqual(res_auth["status"], 401)
        self.assertEqual(res_auth["requestCount"], 1)
        self.assertFalse((self.store.directory / "request-errors").exists())

    def test_split_think_markers_are_assembled_in_manual_test(self):
        self.mode = "split-think"
        res = self.gateway.test_reasoning("friendly", effort="high", format="openai", test_off=False)
        self.assertTrue(res["ok"])
        self.assertTrue(res["on"]["thinking"])
        self.assertEqual(res["on"]["thinkingChars"], 6)
        self.assertEqual(res["on"]["answer"], "OK")
        self.assertTrue(all(not any(key.startswith("_umeko_") for key in body) for _, body in self.calls))

    def test_forwarding_uses_mapper_once_and_off_is_explicit(self):
        self.model["reasoningFormat"] = "chat-template"
        self.complete({"_umeko_reasoning_effort": "high", "reasoning_effort": "high"})
        body = self.calls[-1][1]
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": True, "reasoning_effort": "high"})
        self.assertNotIn("reasoning_effort", body)
        self.complete({"_umeko_reasoning_effort": "off"})
        self.assertEqual(self.calls[-1][1]["chat_template_kwargs"], {"enable_thinking": False})

    def test_new_wire_formats_anthropic_budget_openrouter_and_gemini(self):
        # anthropic-budget ensures max_tokens > budget_tokens
        self.provider["api"] = "anthropic"
        self.mode = "anthropic"
        self.model["reasoningFormat"] = "anthropic-budget"
        self.complete({"_umeko_reasoning_effort": "high"}, max_tokens=512)
        body = self.calls[-1][1]
        self.assertEqual(body["thinking"]["type"], "enabled")
        self.assertGreater(body["thinking"]["budget_tokens"], 0)
        self.assertGreater(body["max_tokens"], body["thinking"]["budget_tokens"])
        self.complete({"_umeko_reasoning_effort": "off"}, max_tokens=512)
        self.assertEqual(self.calls[-1][1]["thinking"], {"type": "disabled"})

        # openrouter format
        self.provider["api"] = "openai"
        self.mode = "answer"
        self.model["reasoningFormat"] = "openrouter"
        self.complete({"_umeko_reasoning_effort": "medium"})
        self.assertEqual(self.calls[-1][1]["reasoning"], {"effort": "medium"})
        self.complete({"_umeko_reasoning_effort": "off"})
        self.assertEqual(self.calls[-1][1]["reasoning"], {"enabled": False})

        # gemini unified format (including explicit off -> thinking_budget: 0)
        self.model["reasoningFormat"] = "gemini"
        self.model["upstream"] = "gemini-4-neon"
        self.complete({"_umeko_reasoning_effort": "high"})
        self.assertEqual(self.calls[-1][1]["extra_body"], {
            "google": {"thinking_config": {"thinking_level": "high", "include_thoughts": True}}})
        self.complete({"_umeko_reasoning_effort": "off"})
        self.assertEqual(self.calls[-1][1]["extra_body"], {
            "google": {"thinking_config": {"thinking_budget": 0}}})

    def test_openai_responses_omits_summary_for_non_official_hosts_and_clamps_max_output_tokens(self):
        self.provider["wireApi"] = "responses"
        self.mode = "responses"
        self.model["reasoningFormat"] = "openai"
        self.complete({"_umeko_reasoning_effort": "high"}, max_tokens=4)
        body = self.calls[-1][1]
        self.assertEqual(body["reasoning"], {"effort": "high"})
        self.assertNotIn("summary", body["reasoning"])
        self.assertGreaterEqual(body["max_output_tokens"], 16)

        from app.openai_responses import responses_request
        official = responses_request(MESSAGES, None, 10, {"reasoning_effort": "high"}, official_openai=True)
        self.assertEqual(official["reasoning"], {"effort": "high", "summary": "auto"})
        self.assertEqual(official["max_output_tokens"], 16)

    def test_passive_observation_fires_on_real_chat_stream_with_thinking(self):
        self.model.update(reasoningLevelsAuto=True, reasoningDetection={"state": "unknown"})
        self.mode = "always-thinking"
        self.complete({"_umeko_reasoning_effort": "off"})
        self.assertEqual(len(self.observed), 1)
        self.assertEqual(self.observed[0][:2], ("fixture", "actual"))
        self.assertTrue(self.observed[0][2]["observedThinking"])

    def test_passive_observation_matches_sibling_alias_independently(self):
        # First alias on same upstream is manual; second alias is auto/unknown and must observe.
        self.model.update(alias="known-alias", upstream="shared-up", reasoningLevels=["high"], reasoningLevelsAuto=False)
        sibling = {"alias": "unknown-alias", "upstream": "shared-up", "reasoningLevelsAuto": True,
                   "reasoningDetection": {"state": "unknown"}, "reasoningFormat": "openai", "reasoningFormatAuto": True}
        self.provider["models"].append(sibling)
        self.mode = "always-thinking"
        self.gateway.complete("unknown-alias", MESSAGES, parameters={"_umeko_reasoning_effort": "off"})
        self.assertEqual(len(self.observed), 1)
        self.assertEqual(self.observed[0][:2], ("fixture", "shared-up"))

    def test_local_server_preserves_configured_fields_and_restricts_private_intent(self):
        for private in (False, True):
            server = LocalServer(self.gateway, 0, "fixture", private=private)
            try:
                body = {"model": "friendly", "messages": MESSAGES, "enable_thinking": False,
                        "chat_template_kwargs": {"enable_thinking": False}, "thinking": {"type": "disabled"},
                        "reasoning": {"enabled": False}, "unexpected_key": "configured extension",
                        "_umeko_reasoning_effort": "high", "_umeko_reasoning_format": "qwen"}
                request = urllib.request.Request(f"http://127.0.0.1:{server.port}/v1/chat/completions",
                                                 data=json.dumps(body).encode(),
                                                 headers={"Content-Type": "application/json", "Authorization": "Bearer fixture"})
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as response:
                    response.read()
                forwarded = self.calls[-1][1]
                self.assertEqual(forwarded['unexpected_key'], body['unexpected_key'])
                self.assertFalse(any(key.startswith("_umeko_") for key in forwarded))
                if private:
                    self.assertEqual(forwarded["reasoning_effort"], "high")
                else:
                    self.assertNotIn("reasoning_effort", forwarded)
                for key in ("enable_thinking", "chat_template_kwargs", "thinking", "reasoning"):
                    self.assertEqual(forwarded[key], body[key])
            finally:
                server.close()

    def test_anthropic_compatible_switch_fields_reach_upstream_for_every_format(self):
        self.provider["api"] = "anthropic"
        self.mode = "anthropic"
        expected = {
            "anthropic": ({"output_config": {"effort": "high"}}, {}),
            "deepseek": ({"thinking": {"type": "enabled"}, "output_config": {"effort": "high"}},
                         {"thinking": {"type": "disabled"}}),
            "anthropic-adaptive": ({"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}},
                                   {"thinking": {"type": "disabled"}}),
            "qwen": ({"enable_thinking": True, "output_config": {"effort": "high"}}, {"enable_thinking": False}),
            "chat-template": ({"chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "high"}},
                              {"chat_template_kwargs": {"enable_thinking": False}}),
            "openai-none": ({"output_config": {"effort": "high"}}, {"output_config": {"effort": "none"}}),
        }
        for fmt, cases in expected.items():
            for effort, fields in zip(("high", "off"), cases):
                with self.subTest(format=fmt, effort=effort):
                    self.complete({"_umeko_reasoning_effort": effort, "_umeko_reasoning_format": fmt})
                    path, body = self.calls[-1]
                    self.assertEqual(path, "/v1/messages")
                    observed = {key: body[key] for key in
                                ("output_config", "thinking", "enable_thinking", "chat_template_kwargs", "reasoning", "reasoning_effort")
                                if key in body}
                    self.assertEqual(observed, fields)
                    self.assertFalse(any(key.startswith("_umeko_") for key in body))

    def test_anthropic_compatible_effort_rejection_notifies_without_retry(self):
        self.provider["api"] = "anthropic"
        for mode in ("anthropic-effort-reject-http", "anthropic-effort-reject-sse"):
            with self.subTest(mode=mode):
                self.mode = mode
                before, notifications = len(self.calls), len(self.rejections)
                with self.assertRaises(RequestFailure) as error:
                    self.complete({"_umeko_reasoning_effort": "max", "_umeko_reasoning_format": "qwen"})
                self.assertFalse(error.exception.retryable)
                self.assertEqual(self.calls[-1][1]["output_config"], {"effort": "max"})
                self.assertEqual(len(self.calls), before + 1)
                self.assertEqual(len(self.rejections), notifications + 1)
                self.assertEqual(self.rejections[-1], ("fixture", "actual", "max", ["low", "high"]))

    def test_http_and_sse_other_format_rejections_notify_once(self):
        self.model["reasoningFormat"] = "chat-template"
        for mode in ("reject-http", "reject-sse"):
            with self.subTest(mode=mode):
                self.mode = mode
                before = len(self.calls)
                notifications = len(self.rejections)
                with self.assertRaises(RequestFailure) as error:
                    self.complete({"_umeko_reasoning_effort": "max"})
                self.assertFalse(error.exception.retryable)
                self.assertIn("off, low, high", str(error.exception))
                self.assertEqual(len(self.calls), before + 1)
                self.assertEqual(self.calls[-1][1]["chat_template_kwargs"]["reasoning_effort"], "max")
                self.assertEqual(len(self.rejections), notifications + 1)
                self.assertEqual(self.rejections[-1], ("fixture", "actual", "max", ["low", "high"]))
                self.assertEqual(self.gateway.compatibility.rejections, {})
        self.assertFalse((self.store.directory / "request-errors").exists())

    def test_auth_failure_does_not_change_effort_capabilities(self):
        self.mode = "auth"
        with self.assertRaises(RequestFailure):
            self.complete({"_umeko_reasoning_effort": "high"})
        self.assertFalse(self.rejections)

    def test_catalog_shares_one_request_and_preserves_dict_interface(self):
        windows = fetch_model_windows(self.provider)
        self.assertIsInstance(windows, dict)
        self.assertEqual(windows.reasoning, {"actual": ["level3", "level1"]})
        self.assertEqual(len(self.calls), 1)
        row = self.gateway.models()[0]
        self.assertEqual(row["providerID"], "fixture")
        self.assertEqual(row["reasoningLevels"], ["low", "high"])
        self.assertEqual(row["reasoningFormat"], "openai")


if __name__ == "__main__":
    unittest.main()
