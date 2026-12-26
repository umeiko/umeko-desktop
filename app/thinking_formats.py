"""Explicit request formats, independent of provider names and effort vocabulary.

Adapted from earendil-works/pi v1.3.0,
packages/ai/src/api/openai-completions.ts (compatibility mapping and
resolveChatTemplateKwargs). Copyright (c) 2025 Mario Zechner, MIT.
Only documented fields needed by Umeko are retained; no host/model heuristics.
Native protocol adapters retain responsibility for their existing mappings.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""
from __future__ import annotations

import re

FORMAT_OPTIONS = [
    {"value": "openai", "label": "OpenAI (off: omit effort)"},
    {"value": "openai-none", "label": "OpenAI (off: none)"},
    {"value": "chat-template", "label": "Chat template kwargs"},
    {"value": "qwen", "label": "enable_thinking"},
    {"value": "deepseek", "label": "thinking.type enabled/disabled"},
    {"value": "qwen-switch", "label": "enable_thinking only"},
    {"value": "reasoning-switch", "label": "enable_reasoning only"},
    {"value": "deepseek-switch", "label": "thinking.type only"},
    {"value": "template-thinking", "label": "chat_template_kwargs.thinking only"},
    {"value": "openrouter", "label": "OpenRouter (reasoning.effort)"},
    {"value": "gemini", "label": "Gemini (thinking_config)"},
    {"value": "anthropic-adaptive", "label": "Anthropic adaptive/disabled"},
    {"value": "anthropic-budget", "label": "Anthropic budget_tokens"},
]
ANTHROPIC_ONLY_FORMATS = ("anthropic-adaptive", "anthropic-budget")
OPENAI_FORMATS = tuple(option["value"] for option in FORMAT_OPTIONS
                       if option["value"] not in ANTHROPIC_ONLY_FORMATS)
_FORMATS = {*OPENAI_FORMATS, *ANTHROPIC_ONLY_FORMATS, "anthropic", "responses"}

ANTHROPIC_BUDGETS = {
    "minimal": 1024,
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "xhigh": 24576,
    "max": 32768,
    "ultra": 32768,
}

GEMINI_25_BUDGETS = {
    "none": 0,
    "minimal": 1024,
    "low": 1024,
    "medium": 8192,
    "high": 24576,
    "xhigh": 24576,
    "max": 24576,
    "ultra": 24576,
}


def valid_format(value: object) -> bool:
    return isinstance(value, str) and value in _FORMATS


validformat = valid_format


def anthropic_budget_tokens(effort: str) -> int:
    return ANTHROPIC_BUDGETS.get(effort, 8192)


def gemini_thinking_config(model: str, effort: str) -> dict:
    """Build Google OpenAI-compat extra_body.google.thinking_config."""
    bare = str(model or "").strip().rsplit("/", 1)[-1].lower()
    if effort == "off":
        return {"thinking_budget": 0}
    if bare.startswith("gemini-2.5-"):
        if effort == "none":
            return {"thinking_budget": 0}
        budget = GEMINI_25_BUDGETS.get(effort, 8192)
        return {"thinking_budget": budget, "include_thoughts": True}
    if effort == "none":
        return {"thinking_budget": 0}
    if not bare or re.match(r"^gemini-(?:[34](?:[.-]|$)|helium(?:[.-]|$))", bare):
        level = "high" if effort == "ultra" else effort
        return {"thinking_level": level, "include_thoughts": True}
    budget = GEMINI_25_BUDGETS.get(effort, 8192)
    return {"thinking_budget": budget, "include_thoughts": True}


def format_parameters(format: str, effort: str, *, model: str = "") -> dict:
    """Map the exact effort string; off is a separate action, not a rank."""
    if not valid_format(format):
        raise ValueError("Unknown thinking format")
    on = effort != "off"
    if format == "qwen-switch":
        return {"enable_thinking": on}
    if format == "reasoning-switch":
        return {"enable_reasoning": on}
    if format == "deepseek-switch":
        return {"thinking": {"type": "enabled" if on else "disabled"}}
    if format == "template-thinking":
        return {"chat_template_kwargs": {"thinking": on}}
    if format == "openai-none":
        return {"reasoning_effort": effort if on else "none"}
    if format in ("openai", "anthropic", "responses"):
        return {"reasoning_effort": effort} if on else {}
    if format == "openrouter":
        return {"reasoning": {"effort": effort}} if on else {"reasoning": {"enabled": False}}
    if format == "gemini":
        return {"extra_body": {"google": {"thinking_config": gemini_thinking_config(model, effort)}}}
    if format == "anthropic-budget":
        if not on or effort == "none":
            return {"thinking": {"type": "disabled"}}
        return {"thinking": {"type": "enabled", "budget_tokens": anthropic_budget_tokens(effort)}}
    if format == "chat-template":
        values = {"enable_thinking": on}
        if on:
            values["reasoning_effort"] = effort
        return {"chat_template_kwargs": values}
    if format == "qwen":
        values = {"enable_thinking": on}
    else:
        values = {"thinking": {"type": ("adaptive" if format == "anthropic-adaptive"
                                          else "enabled") if on else "disabled"}}
    if on:
        values["reasoning_effort"] = effort
    return values
