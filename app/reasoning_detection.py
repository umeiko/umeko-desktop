"""Reasoning metadata parsing, error classification, and manual 1-2 call test helper.

No background auto-probing. Network calls only occur when the user explicitly
invokes the manual configuration test.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping

from .reasoning_catalog import resolve_capability
from .thinking_formats import valid_format


EFFORT_CANDIDATES = ("none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra")
OPENROUTER_EFFORTS = EFFORT_CANDIDATES[:-1]
_RANK = {value: index for index, value in enumerate(EFFORT_CANDIDATES)}
_RANK["ultra"] = _RANK["max"]  # DeepSeek's documented alias.
_EFFORT = re.compile(r"\beffort\b|reasoning[_. -]*effort", re.I)
_REJECTION = re.compile(
    r"invalid|unsupported|not supported|unknown|unrecognized|unexpected|not permitted|"
    r"not allowed|must be|should be|permitted|allowed|expected|extra.forbidden|enum|literal_error", re.I)
_UNRELATED = re.compile(
    r"unauthori[sz]ed|\bforbidden\b|invalid.api.key|authentication|rate.limit|too many requests|"
    r"timed?\s*out|timeout|connection|network|quota|insufficient.{0,12}(?:credit|balance)|"
    r"max[_ ](?:output[_ ]|completion[_ ])?tokens|maximum.{0,15}tokens|context.length", re.I)

TEST_PROMPT = "Reply OK."
DEFAULT_TEST_MAX_TOKENS = 128


def normalize_levels(raw: object) -> list[str]:
    """Validate a configured ordered list; 'off' is a separate UI action."""
    if not isinstance(raw, list):
        raise ValueError("推理等级必须为字符串列表")
    result = []
    for value in raw:
        if not isinstance(value, str) or not value.strip() or any(ord(c) < 32 for c in value):
            raise ValueError("推理等级必须为非空字符串")
        value = value.strip()
        if value != "off" and value not in result:
            result.append(value)
    return result


def _canonical_levels(raw: object) -> list[str]:
    levels = normalize_levels(raw)
    return sorted(levels, key=lambda value: _RANK.get(value, len(_RANK)))


def metadata_levels(row: object) -> list[str] | None:
    """Read documented server capability fields and the explicit plugin contract.

    None means no usable declaration, whereas [] explicitly declares no levels.
    Malformed optional remote metadata is ignored rather than guessing support.
    """
    if not isinstance(row, Mapping):
        return None
    if "reasoningLevels" in row:
        try:
            return _canonical_levels(row["reasoningLevels"])
        except ValueError:
            return None
    capabilities = row.get("capabilities")
    if isinstance(capabilities, Mapping):
        effort = capabilities.get("effort")
        if isinstance(effort, Mapping):
            if effort.get("supported") is False:
                return []
            if isinstance(effort.get("levels"), list):
                try:
                    return _canonical_levels(effort["levels"])
                except ValueError:
                    return None
            declared = [value for value in ("minimal", "low", "medium", "high", "xhigh", "max")
                        if isinstance(effort.get(value), Mapping)
                        and isinstance(effort[value].get("supported"), bool)]
            if declared:
                return [value for value in declared if effort[value].get("supported") is True]
        thinking = capabilities.get("thinking")
        if isinstance(thinking, Mapping) and thinking.get("supported") is False:
            return []
    effort = row.get("effort")
    if isinstance(effort, Mapping):
        if isinstance(effort.get("supported_levels"), list):
            try:
                return _canonical_levels(effort["supported_levels"])
            except ValueError:
                return None
    reasoning = row.get("reasoning")
    if isinstance(reasoning, Mapping) and "supported_efforts" in reasoning:
        values = reasoning["supported_efforts"]
        if values is None:
            return list(OPENROUTER_EFFORTS)
        try:
            return _canonical_levels(values)
        except ValueError:
            return None
    supported_params = row.get("supported_parameters")
    if isinstance(supported_params, list) and supported_params and all(isinstance(p, str) for p in supported_params):
        param_set = {p.strip().lower() for p in supported_params}
        if not (param_set & {"reasoning", "include_reasoning", "reasoning_effort"}):
            return []
        model_id = row.get("id") or row.get("name") or ""
        if isinstance(model_id, str) and model_id:
            cap = resolve_capability(model_id)
            if cap["state"] == "known" and cap["levels"]:
                return list(cap["levels"])
        return ["low", "medium", "high"]
    return None


def _error_text(error: object) -> str:
    if isinstance(error, (Mapping, list)):
        return json.dumps(error, ensure_ascii=False, default=str)
    return str(error)


def is_effort_rejection(error: object) -> bool:
    """Distinguish effort validation from auth, transport, and token-cap failures."""
    status = getattr(error, "status_code", None)
    if status in (401, 403, 408, 429) or (isinstance(status, int) and status >= 500):
        return False
    text = _error_text(error)
    return bool(_EFFORT.search(text) and _REJECTION.search(text) and not _UNRELATED.search(text))


def _field_is_effort(value: object) -> bool:
    if isinstance(value, (list, tuple)):
        return any(_field_is_effort(part) for part in value)
    return isinstance(value, str) and bool(_EFFORT.search(value))


def _structured_allowed(value: object, effort_context: bool = False) -> list[str] | None:
    if isinstance(value, Mapping):
        context = effort_context or any(_field_is_effort(value.get(key))
                                       for key in ("param", "parameter", "field", "loc", "path"))
        for key in ("allowed", "allowed_values", "enum", "permitted", "expected"):
            candidate = value.get(key)
            if context and isinstance(candidate, list):
                try:
                    return _canonical_levels(candidate)
                except ValueError:
                    pass
        for key, child in value.items():
            found = _structured_allowed(child, context or _field_is_effort(key))
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _structured_allowed(child, effort_context)
            if found is not None:
                return found
    return None


def _validation_messages(value: object) -> list[str]:
    if isinstance(value, Mapping):
        scopes = [value[key] for key in ("param", "parameter", "field", "loc", "path") if key in value]
        messages = []
        effort_scoped = any(_field_is_effort(scope) for scope in scopes)
        if not scopes or effort_scoped:
            messages.extend(("reasoning_effort: " if effort_scoped else "") + value[key]
                            for key in ("message", "msg", "detail")
                            if isinstance(value.get(key), str))
        for child in value.values():
            if isinstance(child, (Mapping, list)):
                messages.extend(_validation_messages(child))
        return messages
    if isinstance(value, list):
        return [message for child in value for message in _validation_messages(child)]
    return []


def allowed_levels(error: object) -> list[str] | None:
    """Extract an explicit effort enum, never a generic list elsewhere in an error."""
    if not is_effort_rejection(error):
        return None
    structured = error
    text = _error_text(error)
    if not isinstance(error, (Mapping, list)):
        try:
            structured = json.loads(text)
        except (ValueError, TypeError):
            structured = None
    found = _structured_allowed(structured)
    if found is not None:
        return found
    if isinstance(structured, (Mapping, list)):
        text = "\n".join(_validation_messages(structured))
    # Common OpenAI-compatible and Python/Pydantic enum validation messages.
    # Only inspect an alternatives clause near the explicitly named parameter.
    for mention in _EFFORT.finditer(text):
        clause = text[max(0, mention.start() - 60):mention.end() + 450]
        match = re.search(r"(?:supported values|allowed(?: values)?|permitted(?: values)?|"
                          r"expected(?: (?:one of|values?))?|should be|must be(?: one of)?|"
                          r"one of|valid values)\s*(?:are|is)?\s*[:=]?\s*(.+)", clause, re.I)
        if match:
            alternatives = re.split(r"[\n;}]", match.group(1), maxsplit=1)[0]
            sequence = re.match(r"\s*\[?\s*(['\"][A-Za-z][A-Za-z0-9_.-]*['\"]"
                                r"(?:(?:\s*,\s*(?:(?:or|and)\s+)?|\s+(?:or|and)\s+)"
                                r"['\"][A-Za-z][A-Za-z0-9_.-]*['\"])*)(?:\s*\])?", alternatives)
            values = re.findall(r"['\"]([A-Za-z][A-Za-z0-9_.-]*)['\"]", sequence.group(1)) if sequence else []
            if values:
                return _canonical_levels(values)
    return None


_PARAM_NAME = (
    r"(?:reasoning_effort|effort|thinking|enable_thinking|enable_reasoning|"
    r"reasoning|output_config|chat_template_kwargs|extra_body)"
)


def _parameter_unsupported(error: object) -> bool:
    status = getattr(error, "status_code", None)
    if status in (401, 403, 408, 429) or (isinstance(status, int) and status >= 500):
        return False
    text = _error_text(error)
    if _UNRELATED.search(text):
        return False
    if allowed_levels(error) is not None:
        return False
    if re.search(r"literal_error|should be|must be one of|expected one of", text, re.I):
        return False
    return bool(re.search(
        rf"(?:unsupported|unknown|unrecognized|unexpected)\s+(?:request\s+)?(?:parameter|argument|field)s?"
        rf"[^\n]{{0,90}}{_PARAM_NAME}|{_PARAM_NAME}[^\n]{{0,90}}"
        rf"(?:parameter (?:is )?(?:unsupported|not supported)|is not supported|does not support)|"
        rf"extra inputs are not permitted|extra_forbidden", text, re.I))


is_parameter_unsupported = _parameter_unsupported


def _format_thinking_detail(obs: Mapping) -> str:
    tokens = obs.get("reasoningTokens")
    chars = obs.get("thinkingChars") or 0
    parts = []
    if isinstance(tokens, int) and not isinstance(tokens, bool) and tokens > 0:
        parts.append(f"{tokens} tokens")
    if isinstance(chars, (int, float)) and not isinstance(chars, bool) and chars > 0:
        parts.append(f"{int(chars)} chars")
    return f" ({' / '.join(parts)})" if parts else ""


def test_reasoning_config(
    request: Callable[[str, str, int], object],
    *,
    effort: str = "high",
    format: str = "openai",
    test_off: bool = True,
    max_tokens: int = DEFAULT_TEST_MAX_TOKENS,
) -> dict:
    """Strictly manual, bounded 1-2 call diagnostic test for the active config.

    Never persists anything. Returns a concise ephemeral summary for UI display.
    """
    if not valid_format(format):
        raise ValueError("Unknown thinking format")
    if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or max_tokens < 1:
        max_tokens = DEFAULT_TEST_MAX_TOKENS
    effort = (effort or "off").strip()
    calls = 0

    def run_once(level: str) -> dict:
        nonlocal calls
        calls += 1
        try:
            obs = request(level, format, max_tokens)
            if not isinstance(obs, Mapping):
                obs = {}
            return {
                "ok": True,
                "status": int(obs.get("status") or 200),
                "thinking": bool(obs.get("thinking")),
                "content": bool(obs.get("content")),
                "reasoningTokens": obs.get("reasoningTokens"),
                "thinkingChars": int(obs.get("thinkingChars") or 0),
                "answer": obs.get("answer", ""),
                "finishReason": obs.get("finishReason"),
                "error": "",
            }
        except Exception as exc:
            if type(exc).__name__ == "RequestCancelled":
                raise
            status = getattr(exc, "status_code", None)
            err_text = _error_text(exc).strip()[:400]
            return {
                "ok": False,
                "status": int(status) if isinstance(status, int) else 0,
                "thinking": False,
                "content": False,
                "reasoningTokens": None,
                "thinkingChars": 0,
                "error": err_text,
                "allowedLevels": allowed_levels(exc),
            }

    try:
        first = run_once(effort)
        second = None
        if first["ok"] and test_off and effort != "off":
            second = run_once("off")
    except Exception as exc:
        if type(exc).__name__ == "RequestCancelled":
            return {
                "ok": False,
                "cancelled": True,
                "status": 0,
                "format": format,
                "effort": effort,
                "requestCount": calls,
                "on": None,
                "off": None,
                "allowedLevels": None,
                "summaryKey": "已取消测试",
                "summary": "已取消测试",
            }
        raise

    status = first["status"]
    if not first["ok"]:
        prefix = f"HTTP {status}" if status else "请求失败"
        summary = f"{prefix} · {first['error']}" if first["error"] else prefix
        return {
            "ok": False,
            "cancelled": False,
            "status": status,
            "format": format,
            "effort": effort,
            "requestCount": calls,
            "on": first,
            "off": None,
            "allowedLevels": first.get("allowedLevels"),
            "summaryKey": "请求失败",
            "detail": "",
            "error": first["error"],
            "summary": summary,
        }

    detail = _format_thinking_detail(first)
    off_key = ""
    off_status = 0
    if effort == "off":
        if first["thinking"]:
            summary_key = "关闭档仍检测到思考内容"
            summary = f"HTTP {status} · 关闭档仍检测到思考内容{detail}"
        else:
            summary_key = "关闭档正常返回（无思考内容）"
            summary = f"HTTP {status} · 关闭档正常返回（无思考内容）"
    else:
        if first["thinking"]:
            summary_key = "检测到思考内容"
            summary = f"HTTP {status} · 检测到思考内容{detail}"
        else:
            summary_key = "请求成功，但未检测到思考内容"
            summary = f"HTTP {status} · 请求成功，但未检测到思考内容"
        if second is not None:
            if not second["ok"]:
                off_status = second["status"]
                off_key = "关闭档失败"
                off_prefix = f"HTTP {off_status}" if off_status else "失败"
                summary += f"；关闭档 {off_prefix}"
            elif second["thinking"]:
                off_key = "关闭档仍输出思考"
                summary += "；关闭档仍输出思考"
            else:
                off_key = "关闭档已无思考"
                summary += "；关闭档已无思考"

    return {
        "ok": True,
        "cancelled": False,
        "status": status,
        "format": format,
        "effort": effort,
        "requestCount": calls,
        "on": first,
        "off": second,
        "allowedLevels": None,
        "summaryKey": summary_key,
        "offSummaryKey": off_key,
        "offStatus": off_status,
        "detail": detail,
        "error": "",
        "summary": summary,
    }
