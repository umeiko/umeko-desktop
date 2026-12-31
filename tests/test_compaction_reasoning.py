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
        self.corrected_reply = None

        def respond(body, count):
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
        self.assertEqual(first["reasoning_effort"], "vendor-tier")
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
                         {"custom": "keep", "enable_thinking": True, "reasoning_effort": "high"})

    def test_no_record_and_structured_error(self):
        error = ProviderError("HTTP 502 " + json.dumps(REFUSAL, indent=2))
        for response in ({}, {"status": 502, "body": REFUSAL}, {"status": 502, "body": ""}):
            self.assertTrue(requires_thinking(error, [{"response": response}]))
        self.assertFalse(requires_thinking(error, [{"response": {"status": 403}}]))
        self.assertFalse(requires_thinking(ProviderError("HTTP 502 invalid_parameter_error"), []))
