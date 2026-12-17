"""Keep Anthropic cache breakpoints and account for reads and writes end to end."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from urllib.request import Request, urlopen

from app.gateway import Gateway, LocalServer
from app.integration import UnconfiguredAdapter
from app.protocols import openai_events_to_anthropic
from test_gateway_compat import Service
from umeko_provider_sdk.compatibility import rejected_parameters


CACHE = {"type": "ephemeral"}
START = {"input_tokens": 6, "cache_read_input_tokens": 30, "cache_creation_input_tokens": 4, "output_tokens": 1}
FINAL = {**START, "output_tokens": 9}
OPENAI_USAGE = {"prompt_tokens": 40, "completion_tokens": 9, "total_tokens": 49,
                "prompt_tokens_details": {"cached_tokens": 30, "cache_write_tokens": 4}}


class AnthropicCacheTests(unittest.TestCase):
    def setUp(self):
        self.marker_rejection = None
        self.reject_inline_image = False
        self.delta_usage = {"output_tokens": 9}
        service = Service(self.reply)
        self.upstream = service.requests
        self.addCleanup(service.close)
        profile = tempfile.TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        provider = {"id": "fixture", "name": "Fixture", "api": "anthropic", "baseUrl": service.base,
                    "key": "", "proxy": {"mode": "direct"},
                    "models": [{"alias": "fixture", "upstream": "fixture", "vision": True}]}
        store = SimpleNamespace(directory=Path(profile.name), data={"providers": [provider]})
        gateway = Gateway(store, UnconfiguredAdapter())
        self.server = LocalServer(gateway, 0, "test", private=True)
        self.addCleanup(self.server.close)

    def reply(self, body, _):
        if self.marker_rejection and "cache_control" in body:
            return 400, self.marker_rejection, {}
        if self.reject_inline_image and any(isinstance(message["content"], list) and
                any(block["type"] == "image" for block in message["content"]) for message in body["messages"]):
            return 413, {"error": {"message": "Request too large"}}, {}
        if not body["stream"]:
            return 200, {"content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn", "usage": FINAL}, {}
        events = [
            {"type": "message_start", "message": {"usage": START}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": self.delta_usage},
            {"type": "message_stop"},
        ]
        return 200, "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode(), {}

    def request(self, path="chat/completions", **body):
        url = f"http://127.0.0.1:{self.server.port}/v1/{path}"
        payload = {"model": "fixture", "messages": [{"role": "user", "content": "ok"}], **body}
        request = Request(url, json.dumps(payload).encode(), {"Authorization": "Bearer test", "Content-Type": "application/json"})
        with urlopen(request, timeout=4) as response:
            if not body.get("stream"):
                return json.load(response)
            return [json.loads(line[6:]) for line in response.read().decode().splitlines()
                    if line.startswith("data: ") and line != "data: [DONE]"]

    def test_openai_and_anthropic_usage_round_trip(self):
        events = self.request(stream=True)
        self.assertEqual([event["usage"] for event in events if "usage" in event], [OPENAI_USAGE])
        self.assertIn("ok", [choice["delta"].get("content") for event in events for choice in event["choices"]])
        self.assertEqual(self.request(stream=False)["usage"], OPENAI_USAGE)
        events = self.request("messages", stream=True)
        self.assertEqual([event["usage"] for event in events if event["type"] == "message_delta"], [FINAL])
        self.assertEqual(self.request("messages", stream=False)["usage"], FINAL)

    def test_count_and_ttl_preserve_caller_breakpoints(self):
        tool = {"name": "fixture", "input_schema": {"type": "object"}, "cache_control": CACHE}
        system = [{"type": "text", "text": "system", "cache_control": CACHE}]
        messages = [{"role": "user", "content": [
            {"type": "text", "text": "marked", "cache_control": CACHE},
            {"type": "text", "text": "tail"},
        ]}]
        self.request("messages", system=system, tools=[tool], messages=messages)
        first = self.upstream[-1]
        self.assertEqual(first["cache_control"], CACHE)
        self.assertEqual(first["system"], system)
        self.assertEqual(first["tools"], [tool])
        self.assertEqual(first["messages"], messages)
        for expected_marker in (CACHE, {**CACHE, "ttl": "1h"}):
            messages[0]["content"][-1]["cache_control"] = expected_marker
            self.request("messages", system=system, tools=[tool], messages=messages)
            self.assertNotIn("cache_control", self.upstream[-1])
            self.assertEqual(self.upstream[-1]["messages"], messages)
        self.request("messages", messages=messages)
        self.assertNotIn("cache_control", self.upstream[-1])
        self.assertEqual(self.upstream[-1]["messages"], messages)

    def test_rejected_automatic_marker_is_removed_once_and_remembered(self):
        self.marker_rejection = {"detail": [{"loc": ["body", "cache_control"], "type": "extra_forbidden"}]}
        self.assertEqual(self.request()["usage"], OPENAI_USAGE)
        self.assertEqual(self.request()["usage"], OPENAI_USAGE)
        self.assertEqual([body.get("cache_control") for body in self.upstream], [CACHE, None, None])

    def test_null_error_envelope_preserves_extra_field_location(self):
        self.marker_rejection = {"error": None, "detail": [{"loc": ["body", "cache_control"], "type": "extra_forbidden"}]}
        self.assertEqual(self.request()["usage"], OPENAI_USAGE)
        self.assertEqual(self.request()["usage"], OPENAI_USAGE)
        self.assertEqual([body.get("cache_control") for body in self.upstream], [CACHE, None, None])

    def test_null_error_envelope_uses_the_located_field_only(self):
        payload = {"error": None, "message": "See temperature for comparison", "detail": [
            {"loc": ["body", "cache_control"], "type": "extra_forbidden"},
        ]}
        self.assertEqual(rejected_parameters(400, payload, {"cache_control", "temperature"}), {"cache_control"})

    def test_invalid_automatic_parameter_named_in_message_retries_without_memory(self):
        self.marker_rejection = {"error": {
            "code": "1214", "message": 'Parameter "cache_control" is invalid. Please check the documentation.',
        }}
        self.assertEqual(self.request()["usage"], OPENAI_USAGE)
        self.assertEqual(self.request()["usage"], OPENAI_USAGE)
        self.assertEqual([body.get("cache_control") for body in self.upstream], [CACHE, None, CACHE, None])

    def check_cache_rejection_is_not_remembered(self, message):
        self.marker_rejection = {"error": {"param": "cache_control", "message": message}}
        self.request()
        self.marker_rejection = None
        self.request()
        self.assertEqual([body.get("cache_control") for body in self.upstream], [CACHE, None, CACHE])

    def test_breakpoint_limit_rejection_is_not_remembered(self):
        self.check_cache_rejection_is_not_remembered("cache_control: at most 4 cache breakpoints are allowed")

    def test_ttl_order_rejection_is_not_remembered(self):
        self.check_cache_rejection_is_not_remembered("cache_control: unsupported TTL order for these cache breakpoints")

    def test_unknown_top_level_marker_is_remembered(self):
        self.marker_rejection = {"error": {"message": "Unknown field: cache_control"}}
        self.request()
        self.request()
        self.assertEqual([body.get("cache_control") for body in self.upstream], [CACHE, None, None])

    def test_image_size_recovery_keeps_projection_and_caller_markers(self):
        self.reject_inline_image = True
        image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
        text = {"type": "text", "text": "fixture", "cache_control": CACHE}
        messages = [{"role": "user", "content": [image, text]}]
        try:
            self.request("messages", messages=messages, _umeko_image_session="fixture")
        finally:
            self.assertEqual(len(self.upstream), 2)
            self.assertEqual(self.upstream[0]["messages"], messages)
            self.assertEqual(self.upstream[1]["messages"][0]["content"][0]["type"], "text")
        self.request("messages", messages=messages, _umeko_image_session="fixture")
        self.assertEqual(len(self.upstream), 3)
        for body in self.upstream[1:]:
            projected = body["messages"][0]["content"]
            self.assertIn("Image omitted", projected[0]["text"])
            self.assertEqual(projected[1:], [text])

    def test_stream_usage_preserves_and_advances_cumulative_counters(self):
        self.delta_usage = {"input_tokens": 0, "cache_read_input_tokens": 0,
                            "cache_creation_input_tokens": 7, "output_tokens": 9}
        expected = {"prompt_tokens": 43, "completion_tokens": 9, "total_tokens": 52,
                    "prompt_tokens_details": {"cached_tokens": 30, "cache_write_tokens": 7}}
        events = self.request(stream=True)
        self.assertEqual([event["usage"] for event in events if "usage" in event], [expected])

    def test_reverse_stream_keeps_earlier_cache_details(self):
        events = [{"choices": [{"delta": {"content": "ok"}}], "usage": OPENAI_USAGE},
                  {"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {
                      "prompt_tokens": 40, "completion_tokens": 9, "prompt_tokens_details": {}}},
                  {"usage": {"prompt_tokens_details": {"cached_tokens": 0}}}]
        result = list(openai_events_to_anthropic(events, "fixture", "id"))
        self.assertEqual([event["usage"] for event in result if event["type"] == "message_delta"], [FINAL])

    def test_nested_tool_result_markers_count_toward_four(self):
        tools = [{"name": "fixture", "input_schema": {"type": "object"}, "cache_control": CACHE}]
        system = [{"type": "text", "text": "system", "cache_control": CACHE}]
        messages = [
            {"role": "assistant", "content": [{"type": "tool_use", "id": "call", "name": "fixture", "input": {}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call", "content": [
                {"type": "text", "text": "first result", "cache_control": CACHE},
                {"type": "text", "text": "second result", "cache_control": CACHE},
            ]}, {"type": "text", "text": "tail"}]},
        ]
        self.request("messages", messages=messages, tools=tools, system=system)
        self.assertEqual(self.upstream[-1]["messages"], messages)
        self.assertNotIn("cache_control", self.upstream[-1])

    def test_pi_style_markers_on_system_tools_and_tool_result(self):
        function = {"name": "fixture", "parameters": {"type": "object"}}
        messages = [
            {"role": "system", "content": [{"type": "text", "text": "system", "cache_control": CACHE}]},
            {"role": "assistant", "tool_calls": [{"id": "call", "function": {"name": "fixture", "arguments": "{}"}}]},
            {"role": "tool", "tool_call_id": "call",
             "content": [{"type": "text", "text": "result", "cache_control": CACHE}]},
        ]
        self.request(messages=messages, tools=[{"type": "function", "function": function, "cache_control": CACHE}])
        body = self.upstream[-1]
        self.assertEqual(body["tools"][0]["cache_control"], CACHE)
        self.assertEqual(body["system"], messages[0]["content"])
        self.assertEqual(body["messages"][-1]["content"], [
            {"type": "tool_result", "tool_use_id": "call", "content": [{"type": "text", "text": "result"}],
             "cache_control": CACHE}])
