"""Resolve summarization controls for the actual route without changing chat settings."""
import json
import re

from .model_reasoning import reconcile_effort
from .thinking_formats import format_parameters, valid_format


def capability_scope(provider, row):
    """Process-local identity only. Never hold accounts, URLs or raw probe records."""
    route = tuple(provider.get(key) for key in ("api", "wireApi", "baseUrl", "pluginId", "pluginVersion"))
    controls = tuple(row.get(key) for key in (
        "upstream", "reasoningLevels", "reasoningLevelsAuto", "reasoningFormat",
        "reasoningFormatAuto", "reasoningDetection", "reasoningFormatDetection"))
    return id(provider), id(row), hash(repr((route, controls)))


def valid_preference(value):
    # Same vocabulary as the Pi bridge. A pinned summary model has no chat preference.
    return isinstance(value, str) and (value == "" or bool(re.fullmatch(r"[^\s\x00-\x1f\x7f]{1,64}", value)))


def _controls(row, preference):
    detection = row.get("reasoningFormatDetection", {})
    if detection.get("state") != "known":
        detection = {}
    manual = row.get("reasoningFormatAuto") is False
    style = row.get("reasoningFormat", "openai")
    if not manual and valid_format(detection.get("format")):
        style = detection["format"]
    mandatory = detection.get("status") == "cannot-disable" or (
        detection.get("offSupported") is False and detection.get("onObserved") is True)
    if preference in ("", "off") and not mandatory:
        if preference == "off":
            if manual:
                return format_parameters(style, "off")
            if detection.get("offVerified") and valid_format(detection.get("offFormat")):
                return format_parameters(detection["offFormat"], "off")
        return {}

    # The generic menu and unverified fallback names are not capability evidence.
    evidence = row.get("reasoningDetection", {})
    known = evidence.get("state") == "known"
    observed = detection.get("onEffort")
    if not row.get("reasoningLevelsAuto", "reasoningLevels" not in row):
        levels = row.get("reasoningLevels", [])
    elif known and (evidence.get("verified") is True or evidence.get("source") == "metadata"):
        levels = evidence.get("levels", row.get("reasoningLevels", []))
        aliases = evidence.get("aliases")
        if isinstance(aliases, dict) and aliases.get(preference) in levels:
            preference = aliases[preference]
    elif (known and mandatory and evidence.get("source") == "effect"
          and detection.get("onObserved") and observed in evidence.get("levels", [])):
        # A working "on" request does not require a verified ordering of all grades.
        levels = [observed]
    else:
        levels = []
    levels = [level for level in levels if level not in evidence.get("rejected", ())
              and (not mandatory or level != "none")]
    effort = reconcile_effort(preference, levels)
    if effort == "off" and mandatory:
        effort = observed if observed in levels else next(iter(levels), "off")
    if effort != "off":
        return format_parameters(style, effort)

    # A proven or explicitly selected boolean control needs no invented grade.
    if manual or mandatory or detection.get("onObserved"):
        return format_parameters(style, None)
    return {}


def compaction_parameters(row, parameters, *, require_true=False):
    """Discard the serializer's model-specific controls, keeping unrelated options."""
    result = {k: v for k, v in parameters.items() if k not in (
        "_umeko_reasoning_effort", "reasoning_effort", "enable_thinking",
        "enable_reasoning", "thinking", "reasoning")}
    controls = {"enable_thinking": True} if require_true else _controls(row, parameters["_umeko_compaction"])
    if require_true and "_umeko_auto_parameters" in result:
        # Required switches must survive the shared optional-parameter compatibility filter.
        result["_umeko_auto_parameters"] = [k for k in result["_umeko_auto_parameters"] if k != "enable_thinking"]
    kwargs = result.get("chat_template_kwargs")
    if isinstance(kwargs, dict):
        result.pop("chat_template_kwargs")
        other = {k: v for k, v in kwargs.items() if k not in ("thinking", "enable_thinking", "reasoning_effort")}
        if other:
            controls["chat_template_kwargs"] = {**other, **controls.get("chat_template_kwargs", {})}
    result.update(controls)
    return result


def requires_thinking(error, records):
    """Only a specific validation refusal is safe to correct, never a generic outage."""
    record = records[-1] if records else {}
    response = record.get("response") or {}
    status = response.get("status")
    if status not in (None, 200, 400, 422, 502):
        return False
    # OpenAI normalization can buffer partial text. Count the raw events too.
    if status == 200 and (record.get("timing") or {}).get("sseEvents") != 1:
        return False
    detail = response.get("body") or str(error)
    if not isinstance(detail, str):
        detail = json.dumps(detail, ensure_ascii=False, default=str)
    return bool(re.search(r"\binvalid_parameter_error\b", detail, re.I)
                and re.search(r"\benable_thinking\s+parameter\s+is\s+restricted\s+to\s+true\b"
                              r"(?!\s*(?:,|/|\bor\b|\band\b))", detail, re.I))
