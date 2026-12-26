"""Pure reasoning format, metadata parser, rejection parser, and bounded manual test fixtures."""
import unittest

from app.reasoning_detection import (
    EFFORT_CANDIDATES,
    allowed_levels,
    is_effort_rejection,
    is_parameter_unsupported,
    metadata_levels,
    test_reasoning_config,
)
from app.thinking_formats import (
    ANTHROPIC_BUDGETS,
    anthropic_budget_tokens,
    format_parameters,
    gemini_thinking_config,
    valid_format,
)


def enum_error(levels):
    return ValueError("reasoning_effort: expected one of " + ", ".join(repr(x) for x in levels))


class ThinkingFormatTests(unittest.TestCase):
    def test_exact_raw_effort_and_unified_wire_formats(self):
        self.assertEqual(format_parameters("openai", "off"), {})
        self.assertEqual(format_parameters("openai-none", "off"), {"reasoning_effort": "none"})
        self.assertEqual(format_parameters("chat-template", "vendor-custom"), {
            "chat_template_kwargs": {"enable_thinking": True, "reasoning_effort": "vendor-custom"}})
        self.assertEqual(format_parameters("chat-template", "off"), {
            "chat_template_kwargs": {"enable_thinking": False}})
        self.assertEqual(format_parameters("qwen", "off"), {"enable_thinking": False})
        self.assertEqual(format_parameters("deepseek", "none"), {
            "thinking": {"type": "enabled"}, "reasoning_effort": "none"})
        self.assertEqual(format_parameters("deepseek", "off"), {"thinking": {"type": "disabled"}})
        self.assertEqual(format_parameters("anthropic-adaptive", "high"), {
            "thinking": {"type": "adaptive"}, "reasoning_effort": "high"})
        self.assertEqual(format_parameters("anthropic-adaptive", "off"), {
            "thinking": {"type": "disabled"}})
        self.assertEqual(format_parameters("anthropic-budget", "high"), {
            "thinking": {"type": "enabled", "budget_tokens": ANTHROPIC_BUDGETS["high"]}})
        self.assertEqual(format_parameters("anthropic-budget", "off"), {
            "thinking": {"type": "disabled"}})
        self.assertEqual(anthropic_budget_tokens("low"), ANTHROPIC_BUDGETS["low"])
        self.assertEqual(format_parameters("openrouter", "high"), {
            "reasoning": {"effort": "high"}})
        self.assertEqual(format_parameters("openrouter", "off"), {
            "reasoning": {"enabled": False}})
        self.assertEqual(format_parameters("gemini", "high", model="gemini-4-neon"), {
            "extra_body": {"google": {"thinking_config": {"thinking_level": "high", "include_thoughts": True}}}})
        self.assertEqual(format_parameters("gemini", "off", model="gemini-4-neon"), {
            "extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}})
        self.assertEqual(format_parameters("gemini", "none", model="gemini-4-neon"), {
            "extra_body": {"google": {"thinking_config": {"thinking_budget": 0}}}})
        self.assertEqual(format_parameters("gemini", "max", model="gemini-4-neon"), {
            "extra_body": {"google": {"thinking_config": {"thinking_level": "max", "include_thoughts": True}}}})
        self.assertEqual(gemini_thinking_config("gemini-2.5-flash", "low"), {
            "thinking_budget": 1024, "include_thoughts": True})
        for protocol in ("anthropic", "responses"):
            self.assertEqual(format_parameters(protocol, "custom"), {"reasoning_effort": "custom"})
        self.assertFalse(valid_format("guessed-provider"))
        with self.assertRaises(ValueError):
            format_parameters("guessed-provider", "low")


class ReasoningDetectionHelperTests(unittest.TestCase):
    def test_parser_reuses_only_effort_scoped_enum(self):
        self.assertEqual(allowed_levels(enum_error(["high", "low"])), ["low", "high"])
        self.assertEqual(allowed_levels({"error": {"loc": ["body", "reasoning_effort"],
            "msg": "Input should be 'low', 'medium' or 'high'"}}), ["low", "medium", "high"])
        self.assertIsNone(allowed_levels({"error": {"param": "model", "allowed": ["a", "b"],
            "message": "invalid reasoning_effort"}}))
        for text in ("invalid API key reasoning_effort", "reasoning_effort timeout",
                     "reasoning_effort invalid max_tokens", "network error"):
            self.assertFalse(is_effort_rejection(ValueError(text)))

    def test_metadata_levels_parses_openrouter_anthropic_and_plugin_sdk(self):
        self.assertEqual(metadata_levels({"reasoning": {"supported_efforts": None}}),
                         list(EFFORT_CANDIDATES[:-1]))
        self.assertEqual(metadata_levels({"reasoning": {"supported_efforts": ["high", "low"]}}),
                         ["low", "high"])
        self.assertEqual(metadata_levels({"supported_parameters": ["reasoning", "include_reasoning"]}),
                         ["low", "medium", "high"])
        self.assertEqual(metadata_levels({"capabilities": {"effort": {"supported": True, "levels": ["low", "medium", "high", "max"]}}}),
                         ["low", "medium", "high", "max"])
        self.assertEqual(metadata_levels({"capabilities": {"thinking": {"supported": False}}}), [])
        self.assertEqual(metadata_levels({"reasoningLevels": ["vendor-b", "vendor-a"]}), ["vendor-b", "vendor-a"])
        self.assertIsNone(metadata_levels({"id": "plain-model"}))

    def test_parameter_unsupported_distinguishes_param_errors_from_enum_errors(self):
        self.assertTrue(is_parameter_unsupported(ValueError("Unknown parameter: 'thinking'")))
        self.assertTrue(is_parameter_unsupported(ValueError("extra_forbidden: enable_thinking")))
        self.assertFalse(is_parameter_unsupported(ValueError("reasoning_effort: Input should be 'low' or 'high'")))

    def test_bounded_manual_test_makes_at_most_two_requests(self):
        calls = []
        def request(effort, fmt, cap):
            calls.append((effort, fmt, cap))
            return {"thinking": effort != "off", "thinkingChars": 120 if effort != "off" else 0,
                    "reasoningTokens": 42 if effort != "off" else 0, "answer": "OK", "content": True}
        res = test_reasoning_config(request, effort="high", format="deepseek", test_off=True)
        self.assertTrue(res["ok"])
        self.assertEqual(res["requestCount"], 2)
        self.assertEqual(calls, [("high", "deepseek", 128), ("off", "deepseek", 128)])
        self.assertIn("42 tokens", res["summary"])
        self.assertIn("关闭档已无思考", res["summary"])

        calls.clear()
        res_off_only = test_reasoning_config(request, effort="off", format="deepseek", test_off=True)
        self.assertTrue(res_off_only["ok"])
        self.assertEqual(res_off_only["requestCount"], 1)
        self.assertEqual(calls, [("off", "deepseek", 128)])

        def failing(effort, fmt, cap):
            err = ValueError("HTTP 400: unsupported thinking")
            err.status_code = 400
            raise err
        res_err = test_reasoning_config(failing, effort="high", format="deepseek", test_off=True)
        self.assertFalse(res_err["ok"])
        self.assertEqual(res_err["status"], 400)
        self.assertEqual(res_err["requestCount"], 1)
        self.assertIn("HTTP 400", res_err["summary"])


if __name__ == "__main__":
    unittest.main()
