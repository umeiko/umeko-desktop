"""Summary requests through the loopback gateway and real SDK HTTP transport."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from app.compaction_reasoning import compaction_parameters, requires_thinking
from app.gateway import Gateway, LocalServer
from app.model_groups import GROUP_MODEL
from app.integration import UnconfiguredAdapter
from app.protocols import response_events
from tests.test_gateway_compat import MESSAGES, OK, Service
from umeko_provider_sdk import ProviderError
from umeko_provider_sdk.http import HttpSession


REFUSAL = {"error_code": "gateway.502", "error_msg": "data: " + json.dumps({
    "error": {"type": "invalid_parameter_error",
              "message": "The value of the enable_thinking parameter is restricted to True."}}, indent=2) + "\n\n"}


class SDKRoute:
    def __init__(self, base):
        self.http = HttpSession([base], environment_proxy=False)
        self.url = base + "/chat/completions"

    def events(self, provider, model, messages, tools, max_tokens, parameters):
        data = {**parameters, "model": model, "messages": messages, "max_tokens": max_tokens}
        with self.http.request(self.url, method="POST", data=data) as response:
            yield from response_events(response)


class CompactionReasoningTests(unittest.TestCase):
    def setUp(self):
        self.refuse = False
        self.failure = None
        self.reject = None
        self.corrected_reply = None
        self.replies = []

        def respond(body, count):
            if self.replies:
                return self.replies.pop(0)
            if self.reject and self.reject[0] in body:
                return self.reject[1]
            if self.failure:
                return self.failure
            if self.refuse and body.get("enable_thinking") is not True:
                return 502, REFUSAL, {}
            if self.corrected_reply:
                return self.corrected_reply
            return 200, OK, {}

        service = Service(respond)
        self.addCleanup(service.close)
        self.requests = service.requests
        profile = TemporaryDirectory()
        self.addCleanup(profile.cleanup)
        self.row = {"alias": "chat", "upstream": "actual"}
        self.provider = {"id": "account", "api": "openai", "name": "Account", "models": [self.row],
                         "baseUrl": service.base, "key": "fixture", "proxy": {"mode": "direct"}}
        store = SimpleNamespace(directory=Path(profile.name), data={"providers": [self.provider]})
        self.gateway = Gateway(store, UnconfiguredAdapter(), plugins=SDKRoute(service.base))
        self.addCleanup(self.gateway.close)
        self.server = LocalServer(self.gateway, 0, "fixture", private=True)
        self.addCleanup(self.server.close)

    def send(self, server=None, **options):
        payload = {"messages": MESSAGES, "model": "chat", **options}
        request = Request(f"http://127.0.0.1:{(server or self.server).port}/v1/chat/completions",
                          headers={"Authorization": "Bearer fixture", "Content-Type": "application/json"},
                          data=json.dumps(payload).encode())
        with urlopen(request, timeout=10) as response:
            return response.read()

    def test_last_resort_keeps_summary_input_and_reuses_only_successful_generation_settings(self):
        for api in ("openai", "plugin"):
            with self.subTest(api=api):
                self.provider["api"] = api
                self.row.update(reasoningFormat="qwen", reasoningFormatAuto=False)
                self.send(_umeko_reasoning_effort="low")
                self.send(_umeko_reasoning_effort="high", temperature=0.4, top_p=0.9, max_tokens=7000,
                          metadata={"secret": "private"}, user="private", messages=[{"role": "user", "content": "private"}],
                          tools=[{"type": "function", "function": {"name": "private", "parameters": {}}}])
                chat = self.requests[-1]
                self.send(_umeko_reasoning_effort="off", _umeko_auxiliary=True)
                self.assertNotIn("private", repr(self.gateway._chat_profiles))
                self.replies = [(502, REFUSAL, {}),
                                (422, {"error": {"message": "reasoning_effort is required"}}, {})]
                result = self.send(_umeko_compaction="off", max_tokens=1000, temperature=0.1, seed=22)
                self.assertIn(b"OK", result)
                first, corrected, final = self.requests[-3:]
                self.assertIs(first["enable_thinking"], False)
                self.assertIs(corrected["enable_thinking"], True)
                self.assertEqual(final, {**{k: v for k, v in chat.items() if k not in ("metadata", "user", "tools")},
                                         "messages": MESSAGES})
                self.assertEqual(final["reasoning_effort"], "high")
                self.send(_umeko_compaction="off")
                self.assertIs(self.requests[-1]["enable_thinking"], False)

    def test_opaque_502_uses_actual_chat_fields_after_http_adaptation_only_once(self):
        self.replies = [(400, {"error": {"message": "unsupported parameter: temperature"}}, {})]
        self.send(_umeko_reasoning_effort="high", temperature=0.5, _umeko_auto_parameters=["temperature"])
        original, chat = self.requests
        self.assertIn("temperature", original)
        self.assertNotIn("temperature", chat)
        self.failure = (502, {"error": {"message": "Bad gateway"}}, {})
        with self.assertRaises(HTTPError) as error:
            self.send(_umeko_compaction="", temperature=0.2)
        error.exception.close()
        self.assertEqual(len(self.requests), 4)
        self.assertEqual(self.requests[-1], chat)
        self.failure = None
        self.send(_umeko_compaction="")
        self.assertNotIn("reasoning_effort", self.requests[-1])

    def test_native_wire_settings_survive_replay_without_overwriting_summary_content(self):
        text = {"type": "text", "text": "OK"}
        for api, wire, response, expected in (
            ("openai", "responses", {"object": "response", "status": "completed",
                                     "output": [{"type": "message", "content": [text]}]},
             {"reasoning": {"effort": "high"}, "max_output_tokens": 6500}),
            ("anthropic", "", {"content": [text], "stop_reason": "end_turn"},
             {"output_config": {"effort": "high"}, "max_tokens": 6500}),
        ):
            with self.subTest(api=api):
                self.provider.update(api=api, wireApi=wire)
                self.replies = [(200, response, {}), (502, {"error": "Bad gateway"}, {}), (200, response, {})]
                self.send(_umeko_reasoning_effort="high", max_tokens=6500)
                self.send(_umeko_compaction="", messages=[{"role": "user", "content": "Summarize"}])
                chat, first, final = self.requests[-3:]
                for key, value in expected.items():
                    self.assertEqual(chat[key], value)
                    self.assertEqual(final[key], value)
                field = "input" if wire else "messages"
                self.assertEqual(first[field], final[field])
                self.assertNotEqual(chat[field], final[field])
                self.assertNotIn("reasoning_effort", final)

    def test_no_cross_route_or_duplicate_replay_or_replacement_by_failed_chat(self):
        self.send(_umeko_reasoning_effort="high")
        self.failure = (502, {"error": {"message": "Bad gateway"}}, {})
        self.provider["models"].append({"alias": "other", "upstream": "other-engine"})
        for options in [dict(_umeko_reasoning_effort="low"), dict(_umeko_compaction="", model="other"),
                        dict(_umeko_compaction="", _umeko_gateway_continuation=True)]:
            count = len(self.requests)
            with self.assertRaises(HTTPError) as error:
                self.send(**options)
            error.exception.close()
            self.assertEqual(len(self.requests), count + 1)
        self.failure = None
        self.replies = [(502, {"error": {"message": "Bad gateway"}}, {})]
        self.send(_umeko_compaction="")
        self.assertEqual(self.requests[-1]["reasoning_effort"], "high")
        self.send(_umeko_reasoning_effort="off")
        self.failure = (502, {"error": {"message": "Bad gateway"}}, {})
        for suffix in ("", "/other"):
            self.provider["baseUrl"] += suffix
            count = len(self.requests)
            with self.assertRaises(HTTPError) as error:
                self.send(_umeko_compaction="", **({"temperature": 0.1} if suffix else {}))
            error.exception.close()
            self.assertEqual(len(self.requests), count + 1)

    def test_no_replay_on_partial_stream_or_non_parameter_failure_with_good_chat(self):
        self.provider["requestMaxRetries"] = 0  # Isolate profile retries from normal 429 backoff.
        self.send(_umeko_reasoning_effort="high")
        partial = b'data: {"choices":[{"delta":{"content":"<thi"}}]}\n\n'
        for status, body in [(401, REFUSAL), (429, REFUSAL), (400, {"error": "context_length_exceeded"}),
                             (200, partial + b"data: " + json.dumps({"error": REFUSAL}).encode() + b"\n\n")]:
            self.failure = (status, body, {})
            count = len(self.requests)
            try:
                result = self.send(_umeko_compaction="", stream=True)
            except HTTPError as error:
                error.close()
            else:
                self.assertIn(b'"error"', result)
            self.assertEqual(len(self.requests), count + 1)

    def test_wrapped_502_corrects_false_or_missing_once_on_http_and_sdk(self):
        self.refuse = True
        self.row.update(reasoningFormat="qwen-switch", reasoningFormatAuto=False)
        for api in ("openai", "plugin"):
            self.provider["api"] = api
            for preference in ("off", ""):
                with self.subTest(api=api, preference=preference):
                    self.row = dict(self.row)
                    self.provider["models"][0] = self.row
                    before = len(self.requests)
                    result = self.send(_umeko_compaction=preference, stream=True, temperature=0.3)
                    self.assertIn(b"data: [DONE]", result)
                    original, fixed = self.requests[before:]
                    if preference:
                        self.assertIs(original["enable_thinking"], False)
                    else:
                        self.assertNotIn("enable_thinking", original)
                    self.assertEqual(fixed, {**original, "enable_thinking": True})
                    self.assertEqual(fixed["temperature"], 0.3)
                    self.assertNotIn("reasoning_effort", fixed)
                    self.assertFalse(any(k.startswith("_umeko_") for k in fixed))
                    self.send(_umeko_compaction=preference)
                    self.assertEqual(len(self.requests) - before, 3)
                    self.assertIs(self.requests[-1]["enable_thinking"], True)

    def test_summaries_omit_chat_grades_even_after_discovery_or_prefix_replay(self):
        self.row.update(reasoningLevels=["low", "high"], reasoningLevelsAuto=True)
        for source, verified in (("metadata", False), ("probe", True)):
            self.row["reasoningDetection"] = dict(state="known", source=source, verified=verified,
                                                   levels=["low", "high"])
            self.send(_umeko_reasoning_effort="high")
            self.assertEqual(self.requests[-1]["reasoning_effort"], "high")
            self.reject = "reasoning_effort", (502, {"error": {"message": "Bad gateway"}}, {})
            before = len(self.requests)
            self.send(_umeko_compaction="high", reasoning_effort="low", _umeko_reasoning_effort="low",
                      thinking={"type": "enabled"}, reasoning={"effort": "high"},
                      chat_template_kwargs={"reasoning_effort": "old", "custom": 3})
            self.assertEqual(len(self.requests), before + 1)
            body = self.requests[-1]
            self.assertFalse({"reasoning_effort", "thinking", "reasoning", "enable_thinking"} & body.keys())
            self.assertEqual(body["chat_template_kwargs"], {"custom": 3})
            self.reject = None

    def test_uses_chat_compatibility_memory_without_writing_back(self):
        self.row.update(reasoningFormatAuto=False, reasoningFormat="qwen-switch")
        self.reject = "enable_thinking", (400, {"error": {"message": "unsupported parameter: enable_thinking"}}, {})
        self.send(_umeko_reasoning_effort="high")
        self.assertEqual([r.get("enable_thinking") for r in self.requests], [True, None])
        self.reject = "enable_thinking", (502, {"error": {"message": "Bad gateway"}}, {})
        self.send(_umeko_compaction="high")
        self.assertEqual(len(self.requests), 3)
        self.assertNotIn("enable_thinking", self.requests[-1])
        self.gateway.compatibility.clear_all()
        self.reject = None
        self.send(_umeko_compaction="high")
        self.assertIs(self.requests[-1]["enable_thinking"], True)

    def test_summary_only_switch_rejection_is_recovered_and_scoped(self):
        for api in ("openai", "plugin"):
            for status in (400, 422, 502):
                with self.subTest(api=api, status=status):
                    self.provider["api"] = api
                    self.row = dict(self.row, reasoningFormat="qwen", reasoningFormatAuto=False)
                    self.provider["models"][0] = self.row
                    error = {"error": {"type": "invalid_parameter_error", "param": "enable_thinking",
                                       "message": "Unsupported parameter: enable_thinking"}}
                    if status == 502:
                        error["error"]["message"] = "Parameter rejected"
                        error = {"error_code": "gateway.502", "error_msg": "data: " + json.dumps(error)}
                    self.reject = "enable_thinking", (status, error, {})
                    before = len(self.requests)
                    self.send(_umeko_compaction="high", stream=True, temperature=0.2,
                              _umeko_auto_parameters=["enable_thinking"])
                    original, fixed = self.requests[before:]
                    self.assertNotIn("enable_thinking", fixed)
                    self.assertNotIn("reasoning_effort", original)
                    self.assertEqual(original, {**fixed, "enable_thinking": True})
                    self.reject = None
                    self.send(_umeko_compaction="high")
                    self.assertNotIn("enable_thinking", self.requests[-1])
                    self.send(_umeko_reasoning_effort="high")
                    self.assertIs(self.requests[-1]["enable_thinking"], True)

    def test_effort_only_endpoint_rejects_an_obsolete_observation(self):
        self.row.update(reasoningDetection=dict(state="known", source="effect", levels=["small"]),
                        reasoningFormatDetection=dict(state="known", status="cannot-disable",
                                                      format="openai", onEffort="small", onObserved=True))
        self.reject = "reasoning_effort", (502, {"error": {"message": "Unsupported parameter: reasoning_effort"}}, {})
        self.send(_umeko_compaction="high")
        first, retry = self.requests
        self.assertEqual(first["reasoning_effort"], "small")
        self.assertNotIn("reasoning_effort", retry)
        self.send(_umeko_compaction="high")
        self.assertEqual(len(self.requests), 3)
        self.assertNotIn("reasoning_effort", self.requests[-1])
        self.row["reasoningFormatDetection"]["format"] = "qwen"
        self.send(_umeko_compaction="high")
        self.assertIs(self.requests[-1]["enable_thinking"], True)
        self.assertNotIn("reasoning_effort", self.requests[-1])

    def test_omit_retry_keeps_unrelated_template_options_and_requires_a_complete_summary(self):
        self.row.update(reasoningFormatAuto=False, reasoningFormat="chat-template")
        error = {"error": {"param": "chat_template_kwargs.enable_thinking",
                           "message": "unsupported parameter"}}
        self.failure = (422, error, {})
        with self.assertRaises(HTTPError) as result:
            self.send(_umeko_compaction="off", chat_template_kwargs={"custom": "keep"})
        result.exception.close()
        first, retry = self.requests
        self.assertEqual(first["chat_template_kwargs"], {"custom": "keep", "enable_thinking": False})
        self.assertEqual(retry["chat_template_kwargs"], {"custom": "keep"})
        self.failure = None
        self.send(_umeko_compaction="off")
        self.assertIs(self.requests[-1]["chat_template_kwargs"]["enable_thinking"], False)

    def test_no_omit_retry_for_outages_unrelated_rejections_continuations_or_partial_output(self):
        self.row.update(reasoningFormatAuto=False, reasoningFormat="qwen-switch")
        unsupported = {"error": {"message": "unsupported parameter: enable_thinking"}}
        partial = b'data: {"choices":[{"delta":{"content":"<thi"}}]}\n\n'
        for status, error, options in (
                (502, {"error": {"message": "Bad gateway"}}, {}),
                (502, {"error": {"message": "unsupported parameter: temperature"}}, {}),
                (403, unsupported, {}),
                (502, unsupported, {"_umeko_gateway_continuation": True}),
                (200, partial + b"data: " + json.dumps(unsupported).encode() + b"\n\n", {"stream": True})):
            before = len(self.requests)
            self.failure = (status, error, {})
            try:
                data = self.send(_umeko_compaction="high", **options)
            except HTTPError as exc:
                exc.close()
            else:
                self.assertIn(b'"error"', data)
            self.assertEqual(len(self.requests), before + 1)

    def test_learning_is_scoped_to_route_and_capabilities_not_chat_or_other_members(self):
        self.refuse = True
        self.send(_umeko_compaction="")
        self.assertEqual(len(self.requests), 2)
        self.refuse = False
        self.send(_umeko_reasoning_effort="off")
        self.assertNotIn("enable_thinking", self.requests[-1])
        self.gateway.complete("chat", MESSAGES, parameters={"_umeko_reasoning_format": "qwen-switch",
                                                          "_umeko_reasoning_effort": "off"})
        self.assertIs(self.requests[-1]["enable_thinking"], False)
        self.provider["models"].append({"alias": "other", "upstream": self.row["upstream"]})
        members = [{"provider": "account", "model": name} for name in ("other", "chat")]
        self.gateway.store.data["modelGroup"] = {"enabled": True, "routing": "round-robin", "members": members}
        self.send(model=GROUP_MODEL, _umeko_compaction="")
        self.assertNotIn("enable_thinking", self.requests[-1])
        self.send(model=GROUP_MODEL, _umeko_compaction="")
        self.assertIs(self.requests[-1]["enable_thinking"], True)
        self.row.update(reasoningFormatDetection={"state": "known", "offVerified": True, "offFormat": "qwen"})
        self.send(_umeko_compaction="off")
        self.assertIs(self.requests[-1]["enable_thinking"], False)
        self.refuse = True
        self.send(_umeko_compaction="off")
        self.refuse = False
        self.provider["baseUrl"] += "/new-endpoint"
        self.send(_umeko_compaction="off")
        self.assertIs(self.requests[-1]["enable_thinking"], False)
        self.provider["baseUrl"] = self.provider["baseUrl"].removesuffix("/new-endpoint")
        self.send(_umeko_compaction="off")
        self.assertIs(self.requests[-1]["enable_thinking"], False)

    def test_failed_truncated_or_interrupted_correction_is_not_learned(self):
        self.refuse = True
        partial = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        for reply in ((502, REFUSAL, {}), (200, partial, {}),
                      (200, {"choices": [{"message": {"content": "cut"}, "finish_reason": "length"}]}, {})):
            self.corrected_reply = reply
            before = len(self.requests)
            if reply[0] == 502 or reply[1] == partial:
                with self.assertRaises(HTTPError) as error:
                    self.send(_umeko_compaction="")
                error.exception.close()
            else:
                self.assertEqual(json.loads(self.send(_umeko_compaction=""))["choices"][0]["finish_reason"], "length")
            original, fixed = self.requests[before:]
            self.assertNotIn("enable_thinking", original)
            self.assertIs(fixed["enable_thinking"], True)
        self.refuse = False
        self.corrected_reply = None
        self.send(_umeko_compaction="")
        self.assertNotIn("enable_thinking", self.requests[-1])

    def test_independent_alias_uses_observed_on_effort_even_without_verified_order(self):
        summary = {"alias": "summary", "upstream": "summary-engine", "reasoningLevelsAuto": True,
                   "reasoningDetection": {"state": "known", "source": "effect", "verified": False,
                                          "levels": ["small", "large"]},
                   "reasoningFormatDetection": {"state": "known", "status": "cannot-disable",
                                                "format": "openai", "onEffort": "small", "onObserved": True}}
        self.provider["models"].append(summary)
        self.send(model="summary", _umeko_compaction="", reasoning_effort="high",
                  _umeko_reasoning_effort="off", thinking={"type": "disabled"})
        body = self.requests[-1]
        self.assertEqual(body["model"], "summary-engine")
        self.assertEqual(body["reasoning_effort"], "small")
        self.assertNotIn("thinking", body)

    def test_group_uses_member_instead_of_chat_preference_on_each_route(self):
        members = [{"provider": "account", "model": "chat", "effort": "vendor-tier"},
                   {"provider": "account", "model": "other", "effort": "off"}]
        self.gateway.store.data["modelGroup"] = {"enabled": True, "routing": "round-robin", "members": members}
        self.row.update(reasoningLevels=["vendor-tier"], reasoningLevelsAuto=False)
        self.provider["models"].append({"alias": "other", "upstream": "other-engine",
                                        "reasoningFormatDetection": {"state": "known", "format": "qwen-switch",
                                                                     "status": "cannot-disable"}})
        for _ in members:
            self.send(model=GROUP_MODEL, _umeko_compaction="high", reasoning_effort="high")
        first, second = self.requests
        self.assertEqual(first["model"], "actual")
        self.assertNotIn("reasoning_effort", first)
        self.assertNotIn("enable_thinking", first)
        self.assertEqual(second["model"], "other-engine")
        self.assertIs(second["enable_thinking"], True)
        self.assertNotIn("reasoning_effort", second)

    def test_first_sse_error_is_corrected_but_buffered_text_prevents_resubmission(self):
        first_error = b"data: " + json.dumps({"error": REFUSAL}).encode() + b"\n\n"
        self.failure = (200, first_error, {})
        for api in ("openai", "plugin"):
            self.provider["api"] = api
            before = len(self.requests)
            with self.assertRaises(HTTPError) as error:
                self.send(_umeko_compaction="", stream=True)
            error.exception.close()
            original, corrected = self.requests[before:]
            self.assertEqual(corrected, {**original, "enable_thinking": True})
        self.provider["api"] = "openai"
        before = len(self.requests)
        self.failure = (200, b'data: {"choices":[{"delta":{"content":"<thi"}}]}\n\n' + first_error, {})
        try:
            result = self.send(_umeko_compaction="", stream=True)
        except HTTPError as error:
            error.close()
        else:
            self.assertIn(b'"error"', result)
        self.assertEqual(len(self.requests) - before, 1)

    def test_no_retry_after_first_event_or_on_other_failures(self):
        self.failure = (502, REFUSAL, {})
        self.provider["api"] = "plugin"
        self.row.update(reasoningFormat="qwen-switch", reasoningFormatAuto=False)
        for options, expected in (({}, 1), ({"_umeko_compaction": "high"}, 1),
                                  ({"_umeko_compaction": "", "_umeko_gateway_continuation": True}, 1),
                                  ({"_umeko_compaction": ""}, 2)):
            before = len(self.requests)
            with self.assertRaises(HTTPError) as error:
                self.send(**options)
            with error.exception as response:
                self.assertEqual(response.code, 422)
                self.assertEqual(json.load(response)["error"]["type"], "integration_required")
            self.assertEqual(len(self.requests) - before, expected)
        self.failure = (502, {"error": {"message": "Bad gateway"}}, {})
        before = len(self.requests)
        with self.assertRaises(HTTPError) as error:
            self.send(_umeko_compaction="")
        error.exception.close()
        self.assertEqual(len(self.requests) - before, 1)
        self.provider["api"] = "openai"
        event = b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        self.failure = (200, event + b"data: " + json.dumps({"error": REFUSAL}).encode() + b"\n\n", {})
        result = self.send(_umeko_compaction="", stream=True)
        self.assertIn(b"partial", result)
        self.assertIn(b'"error"', result)
        self.assertEqual(len(self.requests) - before, 2)

    def test_public_metadata_ignored_private_validated_and_no_chat_or_probe_changes(self):
        public = LocalServer(self.gateway, 0, "fixture")
        self.addCleanup(public.close)
        self.row.update(reasoningFormatAuto=False, reasoningFormat="qwen-switch")
        self.send(public, _umeko_compaction="high")
        self.assertNotIn("enable_thinking", self.requests[-1])
        self.assertNotIn("_umeko_compaction", self.requests[-1])
        for invalid in (True, {}, "two words", "x" * 65, "\n", None):
            with self.assertRaises(HTTPError) as error:
                self.send(_umeko_compaction=invalid)
            self.assertEqual(error.exception.code, 400)
            error.exception.close()
        self.assertEqual(len(self.requests), 1)
        self.send(_umeko_reasoning_effort="off")
        self.assertIs(self.requests[-1]["enable_thinking"], False)
        self.gateway.complete("chat", MESSAGES, parameters={"_umeko_reasoning_format": "deepseek-switch",
                              "_umeko_reasoning_effort": "off", "_umeko_compaction": "high"})
        self.assertEqual(self.requests[-1]["thinking"], {"type": "disabled"})


class CapabilityTests(unittest.TestCase):
    def test_verified_off_manual_style_and_no_unverified_fallback_grades(self):
        row = {"reasoningFormatDetection": {"state": "known", "offFormat": "qwen-switch",
                                             "offVerified": True, "format": "openai"}}
        self.assertIs(compaction_parameters(row, {"_umeko_compaction": "off"})["enable_thinking"], False)
        row.update(reasoningFormatAuto=False, reasoningFormat="chat-template",
                   reasoningLevelsAuto=True, reasoningLevels=["high"],
                   reasoningDetection={"state": "known", "source": "fallback", "verified": False})
        params = {"_umeko_compaction": "high", "chat_template_kwargs": {"custom": "keep", "reasoning_effort": "old"}}
        self.assertEqual(compaction_parameters(row, params)["chat_template_kwargs"],
                         {"custom": "keep", "enable_thinking": True})
        row["reasoningDetection"].update(source="metadata", levels=["high"], aliases=["old"])
        self.assertEqual(compaction_parameters(row, params)["chat_template_kwargs"],
                         {"custom": "keep", "enable_thinking": True})

    def test_no_synthetic_effort_for_off_or_unverified_mandatory_routes(self):
        row = dict(reasoningFormatAuto=False, reasoningFormat="openai-none")
        self.assertNotIn("reasoning_effort", compaction_parameters(row, {"_umeko_compaction": "off"}))
        row.update(reasoningDetection=dict(state="known", source="metadata", levels=["high"]),
                   reasoningFormatDetection=dict(state="known", status="cannot-disable",
                                                 format="openai-none", onEffort="high", onObserved=True))
        self.assertNotIn("reasoning_effort", compaction_parameters(row, {"_umeko_compaction": "high"}))

    def test_no_record_and_structured_error(self):
        error = ProviderError("HTTP 502 " + json.dumps(REFUSAL, indent=2))
        for response in ({}, {"status": 502, "body": REFUSAL}, {"status": 502, "body": ""}):
            self.assertTrue(requires_thinking(error, [{"response": response}]))
        self.assertFalse(requires_thinking(error, [{"response": {"status": 403}}]))
        self.assertFalse(requires_thinking(ProviderError("HTTP 502 invalid_parameter_error"), []))
